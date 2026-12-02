import asyncio
import hashlib
import logging
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from psycopg.types.json import Jsonb

from ..checks import dag_checks
from ..db.jobs import Jobs
from ..models import AlertEvent, Envelope, TickEvent, deterministic_id

log = logging.getLogger(__name__)
NAMES = {"stuck": "DagTaskStuck", "slow": "DagTaskSlow", "failed": "DagTaskFailed"}
CAPACITY = "DagCapacityOrSharedFailure"
SAMPLE_LINES = 10


def _alert(name: str, severity: str, labels: dict, key: tuple, summary: str, details: list[str],
           now: datetime) -> AlertEvent:
    """Fingerprint = hash of the name and the sorted key labels."""
    basis = f"{name}|" + "|".join(f"{k}={labels[k]}" for k in sorted(key))
    return AlertEvent(
        source="watch_dags", status="firing", name=name, severity=severity,
        labels={**labels, "namespace": "airflow"},
        annotations={"summary": summary, "description": "\n".join(details[:SAMPLE_LINES])},
        fingerprint=hashlib.sha1(basis.encode()).hexdigest()[:16], starts_at=now)


def build_alerts(anomalies: list[dag_checks.Anomaly], cfg: dict, now: datetime) -> list[AlertEvent]:
    """Group by (detector, pool, queue). 3+ task instances over 2+ DAGs is one capacity or
    shared-failure alert, anything else one alert per DAG."""
    groups = defaultdict(list)
    for a in anomalies:
        groups[(a.detector, a.pool, a.queue)].append(a)
    alerts = []
    for (det, pool, queue), items in groups.items():
        dags = sorted({a.dag_id for a in items})
        details = [f"{a.dag_id}.{a.task_id}: {a.detail}" for a in items]
        if len(items) >= cfg["group_min_tasks"] and len(dags) >= cfg["group_min_dags"]:
            alerts.append(_alert(
                CAPACITY, "critical",
                {"detector": det, "pool": pool, "queue": queue, "dag_ids": ",".join(dags),
                 "count": str(len(items))}, ("detector", "pool", "queue"),
                f"{len(items)} {det} task instances across {len(dags)} DAGs "
                f"(pool {pool}, queue {queue})", details, now))
            continue
        for dag in dags:
            mine = [a for a in items if a.dag_id == dag]
            alerts.append(_alert(
                NAMES[det], "warning",
                {"detector": det, "dag_id": dag, "task_ids": ",".join(sorted({a.task_id
                                                                              for a in mine})),
                 "pool": pool, "queue": queue}, ("dag_id", "pool", "queue"),
                f"DAG {dag}: {len(mine)} {det} task instance(s)",
                [f"{a.task_id}: {a.detail}" for a in mine], now))
    return alerts


class WatchDags:
    """Run DAG detectors, publish alerts, and resolve cleared stuck/slow alerts."""

    def __init__(self, ctx):
        self.ctx = ctx

    async def on_tick(self, tick: TickEvent) -> None:
        await self.ctx.jobs.enqueue("dag_watch_tick", unique_key="dag_watch_tick")
        await self.ctx.store._exec(
            "UPDATE jobs SET due_at=now(),payload=jsonb_set(payload,'{at}',%s) "
            "WHERE unique_key='dag_watch_tick' AND status='queued'",
            (Jsonb(tick.at.isoformat()),))

    async def run_tick(self, job: dict) -> None:
        cfg = self.ctx.config.dag_watch
        payload = job["payload"]
        pending = payload.get("pending_alerts")
        if pending:
            intents = pending
            last_at = payload["pending_last_at"]
            async with self.ctx.jobs.transaction(job, self.ctx.settings.worker_id) as tx:
                if tx is None:
                    return
        else:
            af = self.ctx.connectors.get("airflow")
            now = datetime.fromisoformat(payload["at"]) if "at" in payload else datetime.now(UTC)
            since = (datetime.fromisoformat(payload["last_at"]) if payload.get("last_at") else
                     now - timedelta(seconds=self.ctx.settings.tick_s))
            anomalies = None
            if af is not None:
                try:
                    found = await asyncio.gather(
                        dag_checks.stuck(af, now, cfg["stuck_min"] * 60),
                        dag_checks.slow(af, now, cfg["slow_min"] * 60, cfg["slow_factor"]),
                        dag_checks.failed(af, since - timedelta(seconds=5)))
                    anomalies = [x for f in found for x in f]
                except Exception as exc:
                    log.warning("watch_dags tick failed: %s", type(exc).__name__)
            intents = []
            next_payload = {key: value for key, value in payload.items() if key == "last_at"}
            async with self.ctx.jobs.transaction(job, self.ctx.settings.worker_id) as tx:
                if tx is None:
                    return
                if anomalies is not None:
                    current = {a.fingerprint: a for a in build_alerts(anomalies, cfg, now)}
                    active = await tx.dag_alerts_active()
                    dedup = timedelta(minutes=cfg["dedup_min"])
                    for fp, alert in current.items():
                        last = await tx.dag_alert_emitted_at(fp)
                        if (last and now - last < dedup) or self._covered(alert, active):
                            continue
                        intents.append(self._intent(alert, "save", now))
                    for old in active:
                        if old.labels["detector"] != "failed" and not self._present(old, anomalies):
                            resolved = old.model_copy(
                                update={"status": "resolved", "starts_at": now})
                            intents.append(self._intent(resolved, "clear", now))
                    next_payload = {"last_at": now.isoformat()}
                if not intents:
                    await Jobs(tx).reschedule(job, self.ctx.settings.tick_s, next_payload)
                    return
                last_at = next_payload["last_at"]
                await tx._exec(
                    "UPDATE jobs SET payload=%s WHERE id=%s",
                    (Jsonb({"pending_alerts": intents, "pending_last_at": last_at}), job["id"]),
                )

        envelopes = []
        for intent in intents:
            envelope = Envelope.model_validate(intent["envelope"])
            async with asyncio.timeout(10):
                await self.ctx.bus.publish("ops.alerts", envelope.subject, envelope)
            envelopes.append(envelope)

        async with self.ctx.jobs.transaction(job, self.ctx.settings.worker_id) as tx:
            if tx is None:
                return
            for intent, envelope in zip(intents, envelopes, strict=True):
                alert = AlertEvent.model_validate(envelope.data)
                if intent["action"] == "save":
                    await tx.dag_alert_save(alert, datetime.fromisoformat(intent["saved_at"]))
                else:
                    await tx.dag_alert_clear(alert.fingerprint)
            await Jobs(tx).reschedule(job, self.ctx.settings.tick_s, {"last_at": last_at})

        for envelope in envelopes:
            log.info("watch_dags: %s %s", envelope.data["name"], envelope.data["labels"])

    @staticmethod
    def _intent(alert: AlertEvent, action: str, at: datetime) -> dict:
        envelope = Envelope(
            id=deterministic_id(
                f"dag_watch|{alert.fingerprint}|{alert.status}|{alert.starts_at.isoformat()}"),
            source="dag_watch", type="ops.alert.v1", subject=alert.fingerprint,
            time=alert.starts_at, data=alert.model_dump(mode="json", exclude={"raw"}),
        )
        return {
            "action": action,
            "saved_at": at.isoformat(),
            "envelope": envelope.model_dump(mode="json"),
        }

    @staticmethod
    def _present(a: AlertEvent, anomalies: list[dag_checks.Anomaly]) -> bool:
        """Does the condition behind an alert still exist? An alert can change shape (a capacity
        group dropping to 2 tasks) without the problem being over."""
        def same(x: dag_checks.Anomaly) -> bool:
            lb = a.labels
            if x.detector != lb["detector"] or (x.pool, x.queue) != (lb["pool"], lb["queue"]):
                return False
            return a.name == CAPACITY or x.dag_id == lb["dag_id"]
        return any(same(x) for x in anomalies)

    @staticmethod
    def _covered(a: AlertEvent, active: list[AlertEvent]) -> bool:
        """A per-DAG alert is redundant while a capacity alert covers its detector/pool/queue."""
        keys = ("detector", "pool", "queue")
        return a.name != CAPACITY and any(
            o.name == CAPACITY and all(o.labels[k] == a.labels[k] for k in keys) for o in active)
