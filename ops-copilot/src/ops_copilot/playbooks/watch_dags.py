import asyncio
import hashlib
import logging
from collections import defaultdict
from datetime import datetime, timedelta

from ..checks import dag_checks
from ..models import AlertEvent, TickEvent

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
    """On every tick: run the stuck/slow/failed detectors, turn anomalies into AlertEvents on
    the same queue as external alerts, and resolve stuck/slow alerts that cleared."""

    def __init__(self, ctx):
        self.ctx = ctx
        self._lock = asyncio.Lock()
        self._last: datetime | None = None

    async def on_tick(self, tick: TickEvent) -> None:
        af = self.ctx.connectors.get("airflow")
        if af is None or self._lock.locked():
            return
        async with self._lock:
            try:
                await self._watch(af, tick.at)
            except Exception:
                log.exception("watch_dags tick failed")  # Airflow down: no alerts, no resolves

    async def _watch(self, af, now: datetime) -> None:
        cfg, store = self.ctx.config.dag_watch, self.ctx.store
        since = self._last or now - timedelta(seconds=self.ctx.settings.tick_s)
        found = await asyncio.gather(
            dag_checks.stuck(af, now, cfg["stuck_min"] * 60),
            dag_checks.slow(af, now, cfg["slow_min"] * 60, cfg["slow_factor"]),
            dag_checks.failed(af, since - timedelta(seconds=5)))
        self._last = now
        anomalies = [x for f in found for x in f]
        current = {a.fingerprint: a for a in build_alerts(anomalies, cfg, now)}
        active = store.dag_alerts_active()
        dedup = timedelta(minutes=cfg["dedup_min"])
        for fp, a in current.items():
            last = store.dag_alert_emitted_at(fp)
            if (last and now - last < dedup) or self._covered(a, active):
                continue
            store.dag_alert_save(a, now)
            self._emit(a)
            log.info("watch_dags: %s %s", a.name, a.labels)
        for old in active:
            if old.labels["detector"] != "failed" and not self._present(old, anomalies):
                store.dag_alert_clear(old.fingerprint)
                self._emit(old.model_copy(update={"status": "resolved", "starts_at": now}))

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

    def _emit(self, a: AlertEvent) -> None:
        self.ctx.queue.put(self.ctx.store.save_event(a), a)
