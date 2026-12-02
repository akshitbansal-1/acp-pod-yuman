import asyncio
import hashlib
import logging
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from psycopg.types.json import Jsonb

from ..checks import CHECKS
from ..checks.base import RunContext, run_check
from ..config import ResolvedService
from ..db.incidents import IncidentStore
from ..db.jobs import Jobs
from ..db.notifications import NotificationStore
from ..db.store import Store
from ..models import AlertEvent, DeployEvent
from ..util import eggs

log = logging.getLogger(__name__)
ORDER = {"pass": 0, "skip": 0, "warn": 1, "error": 1, "fail": 2}
MAX_DIFF_LINES = 300


def _ts() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def round_status(results: list[dict]) -> str:
    worst = max((ORDER[r["status"]] for r in results), default=0)
    return ["pass", "warn", "fail"][worst]


def breached_signals(results: list[dict]) -> list[str]:
    out = []
    for r in results:
        for name, s in r.get("data", {}).get("signals", {}).items():
            if s.get("breached"):
                out.append(name)
    return out


class DeployVerify:
    """Pilot deploy -> warm up -> compare pilot vs master every interval -> verdict.

    Checks decide pass/fail. `fail_after_consecutive` failing rounds end the run early."""

    def __init__(self, ctx, checks: dict | None = None):
        self.ctx = ctx
        self.checks = CHECKS if checks is None else checks

    async def on_deploy(self, event: DeployEvent, event_id: str | None = None) -> None:
        svc = self.ctx.config.resolved.get(event.service)
        profile_ref, errors = None, []
        if self.ctx.profiles is not None:
            svc, profile_ref, errors = await self.ctx.profiles.for_deploy(event)
        async with self.ctx.store.pool.connection() as conn:
            store = Store(self.ctx.store.pool, conn)
            await store._exec("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                              ("deploy:" + event.service,))
            await store._exec(
                "UPDATE runs SET status='superseded',finished_at=now() "
                "WHERE service=%s AND playbook='deploy_verify' AND status IN ('pending','running')",
                (event.service,))
            await store._exec(
                "UPDATE jobs SET status='cancelled' WHERE status='queued' AND run_id IN "
                "(SELECT id FROM runs WHERE service=%s AND status='superseded')", (event.service,))
            if event.track != "pilot":
                return
            if errors:
                rid = await store.create_run(
                    "deploy_verify", event.service, "error",
                    {"event": event.model_dump(mode="json", exclude={"raw"}),
                     "rounds": [], "error": "; ".join(errors)},
                    trigger_event_id=event_id, profile_ref=profile_ref)
                await store._exec("UPDATE runs SET finished_at=now() WHERE id=%s", (rid,))
                return
            if svc is None:
                return
            due_at = event.started_at + timedelta(seconds=svc.verify["warmup_s"])
            run_id = await store.create_run(
                "deploy_verify", event.service, "pending",
                {"event": event.model_dump(mode="json", exclude={"raw"}), "rounds": [],
                 "first_round_due_at": due_at.isoformat()},
                trigger_event_id=event_id, profile_snapshot=asdict(svc), profile_ref=profile_ref)
            await Jobs(store).enqueue(
                "verify_round", run_id, {"n": 1}, due_at=due_at,
                unique_key=f"verify_round:{run_id}:1")


    async def verify_round(self, job: dict) -> None:
        run = await self.ctx.store.get_run(job["run_id"])
        event = DeployEvent.model_validate(run["data"]["event"])
        svc = ResolvedService(**run["profile_snapshot"])
        rc = RunContext(event=event, service=svc, connectors=self.ctx.connectors,
                        run_id=run["id"], links=self.ctx.config.links, store=self.ctx.store,
                        ignore_alerts=frozenset(self.ctx.config.ignore_alerts),
                        _n=run["evidence_seq"])
        results = [(await run_check(self.checks[c], rc)).model_dump(mode="json")
                   for c in svc.deploy_checks]
        status, n = round_status(results), job["payload"]["n"]
        async with self.ctx.jobs.transaction(job, self.ctx.settings.worker_id, complete=True) as tx:
            if tx is None:
                return
            run = await tx.get_run(run["id"])
            data, cfg = run["data"], svc.verify
            if any(rd["n"] == n for rd in data["rounds"]):
                return
            rd = {"n": n, "at": _ts(), "status": status, "results": results}
            data["rounds"].append(rd)
            await tx._exec(
                "INSERT INTO verify_rounds(run_id,n,at,status,results) VALUES (%s,%s,%s,%s,%s)",
                (run["id"], n, datetime.now(UTC), status, Jsonb(results)))
            consecutive = 0
            for prior in reversed(data["rounds"]):
                if prior["status"] != "fail":
                    break
                consecutive += 1
            failed = consecutive >= cfg["fail_after_consecutive"]
            if failed or n >= cfg["rounds"]:
                data["verdict"] = self._verdict(data["rounds"], failed)
                data["failing_signals"] = (sorted(set(breached_signals(results))) if failed else [])
                await Jobs(tx).enqueue("verify_publish", run["id"],
                                       unique_key=f"verify_publish:{run['id']}")
            else:
                await Jobs(tx).enqueue(
                    "verify_round", run["id"], {"n": n + 1},
                    due_at=datetime.now(UTC) + timedelta(seconds=cfg["interval_s"]),
                    unique_key=f"verify_round:{run['id']}:{n + 1}")
            await tx.update_run(run["id"], status="running", data=data, evidence_seq=rc._n)
        log.info("verify_round run=%s n=%s status=%s", run["id"], n, status)

    @staticmethod
    def _compared(rounds: list[dict]) -> bool:
        return any(res["status"] != "skip" and res["check"] == "pilot_vs_master"
                   for r in rounds for res in r["results"])

    @classmethod
    def _verdict(cls, rounds: list[dict], failed: bool) -> str:
        if failed:
            return "fail"
        statuses = [r["status"] for r in rounds]
        if "warn" in statuses or "fail" in statuses or not cls._compared(rounds):
            return "warn"
        return "pass"

    @staticmethod
    async def _pass_streak(tx, service: str) -> int:
        """Passes in a row for the service including the run being published (eggs only)."""
        rows = await tx._exec(
            "SELECT status FROM runs WHERE playbook='deploy_verify' AND service=%s "
            "AND status IN ('pass','warn','fail','error') ORDER BY seq DESC LIMIT 100",
            (service,))
        streak = 1
        for row in rows:
            if row["status"] != "pass":
                break
            streak += 1
        return streak

    # ---- outputs -------------------------------------------------------------------------
    async def verify_publish(self, job: dict) -> None:
        async with self.ctx.jobs.transaction(job, self.ctx.settings.worker_id) as tx:
            if tx is None:
                return
            run = await tx.get_run(job["run_id"])
            data = run["data"]
            event = DeployEvent.model_validate(data["event"])
            verdict, iid = data["verdict"], data.get("incident")
            md = self._markdown(run["id"], event, data)
            if verdict in ("pass", "warn"):  # eggs never touch fail/error output
                egg = eggs.verdict_line(run["id"], verdict, event.started_at,
                                        await self._pass_streak(tx, event.service),
                                        not self._compared(data["rounds"]))
                md += f"\n_{egg}_\n" if egg else ""
            if verdict == "fail":
                if iid is None:
                    alert = AlertEvent(
                        source="deploy_verify", status="firing", name="DeployVerificationFailed",
                        severity="critical", service=event.service,
                        labels={"service": event.service, "track": event.track,
                                "version": event.version, "run_id": run["id"]},
                        annotations={"summary":
                                     f"{event.service} pilot {event.version} failed verification"},
                        fingerprint=hashlib.sha1(
                            f"dvf:{event.service}:{run['id']}".encode()).hexdigest()[:16],
                        starts_at=datetime.now(UTC))
                    iid = await IncidentStore(tx).open_or_get(alert)
                    data["incident"] = iid
                await IncidentStore(tx).post_note(iid, md, "verdict", run["id"])
            notification = f"Incident: {iid}\n\n{md}" if iid else md
            await NotificationStore(tx).send(
                f"{event.service} pilot {event.version}", notification, verdict, job["id"])
            await tx.update_run(run["id"], data=data)
        out = self.ctx.config.out_dir / "deploys" / event.service
        out.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread((out / f"{run['id']}.md").write_text, md)
        if iid:
            await self.ctx.incidents.mirror(iid)
        await self.ctx.notifier.deliver(job["id"])
        async with self.ctx.jobs.transaction(job, self.ctx.settings.worker_id, complete=True) as tx:
            if tx is None:
                return
            await tx.update_run(run["id"], status=verdict, finished=True)
            if iid:
                await Jobs(tx).enqueue("ai_note", run["id"], unique_key=f"ai_note:{run['id']}")
        log.info("deploy_verify %s verdict=%s rounds=%d", run["id"], verdict, len(data["rounds"]))


    async def _deploy_diff(self, rc: RunContext, event: DeployEvent, registry: dict) -> str:
        gitea = self.ctx.connectors.get("gitea")
        if gitea is None or not event.revision:
            return ""
        try:
            lines = (await gitea.commit_diff(event.revision)).splitlines()
        except Exception as e:
            log.warning("could not fetch deploy diff %s: %s", event.revision, e)
            return ""
        ev = rc.evidence("diff", f"gitops commit {event.revision[:8]} ({event.version} deploy)",
                         command=f"git show {event.revision[:8]}")
        registry[ev.id] = ev
        return f"[{ev.id}] gitops commit diff\n" + "\n".join(lines[:MAX_DIFF_LINES])

    @staticmethod
    def _markdown(run_id: str, event: DeployEvent, data: dict) -> str:
        verdict = data["verdict"]
        title = f"{event.service} pilot {event.version} · {verdict.upper()}"
        lines = [f"# Deploy verification · {title}",
                 "", f"- run: `{run_id}`", f"- revision: `{event.revision}`",
                 f"- deployed: {event.started_at:%Y-%m-%dT%H:%M:%SZ}"]
        if data.get("failing_signals"):
            lines.append(f"- failing signals: {', '.join(data['failing_signals'])}")
        lines += ["", "| round | time | status | findings |", "|---|---|---|---|"]
        evidence = []
        for r in data["rounds"]:
            found = "; ".join(f"{x['check']}: {x['summary']}" for x in r["results"]
                              if x["status"] not in ("pass",)) or "all checks pass"
            lines.append(f"| {r['n']} | {r['at']} | {r['status']} | {found} |")
            evidence += [e for x in r["results"] for e in x["evidence"]]
        if evidence:
            lines += ["", "## Evidence (latest first)"]
            for e in reversed(evidence[-10:]):
                bits = [f"**{e['id']}** {e['summary']}"]
                if e.get("link"):
                    bits.append(f"[explore]({e['link']})")
                if e.get("command"):
                    bits.append(f"`{e['command']}`")
                lines.append("- " + " · ".join(bits))
        return "\n".join(lines) + "\n"


def out_path(base: Path, service: str, run_id: str) -> Path:
    return base / "deploys" / service / f"{run_id}.md"
