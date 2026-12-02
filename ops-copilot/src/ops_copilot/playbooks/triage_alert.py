import asyncio
import logging
from dataclasses import asdict

from psycopg.types.json import Jsonb

from ..checks import CHECKS
from ..checks.base import RunContext, run_check
from ..config import ResolvedService
from ..db.incidents import IncidentStore
from ..db.jobs import Jobs
from ..db.notifications import NotificationStore
from ..investigator.render import render_findings
from ..models import AlertEvent, CheckResult
from ..util import eggs

log = logging.getLogger(__name__)
CONTEXT_CHECKS = ("recent_changes", "firing_alerts", "k8s_snapshot", "pilot_vs_master",
                  "error_templates")


class TriageAlert:
    """Alert -> incident -> deterministic context note right away -> AI note if enabled."""

    def __init__(self, ctx, checks: dict | None = None):
        self.ctx = ctx
        self.checks = CHECKS if checks is None else checks

    async def handle(self, a: AlertEvent, event_id: str | None = None) -> None:
        if event_id is None:
            event_id = await self.ctx.store.save_event(a)
        await self.ctx.jobs.enqueue(
            "triage", payload={"alert": a.model_dump(mode="json", exclude={"raw"}),
                               "event_id": event_id},
            unique_key=f"triage:{event_id}" if event_id else None)


    async def run(self, job: dict) -> None:
        a = AlertEvent.model_validate(job["payload"]["alert"])
        iid = job["payload"].get("incident")
        async with self.ctx.jobs.transaction(job, self.ctx.settings.worker_id) as tx:
            if tx is None:
                return
            await tx._exec("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                           ("triage:" + a.fingerprint,))
            inc = IncidentStore(tx)
            existing = await inc.find_open(a.fingerprint)
            if a.status == "resolved":
                if existing:
                    iid = existing
                    [opened] = await tx._exec("SELECT opened_at, now() AS now FROM incidents "
                                              "WHERE id=%s", (iid,))
                    egg = eggs.resolve_line(opened["opened_at"], opened["now"])
                    suffix = f"\n\n_{egg}_" if egg else ""
                    await inc.resolve(iid, f"Alert `{a.name}` resolved.{suffix}")
                    await NotificationStore(tx).send(
                        f"{a.name} resolved ({a.service or 'unknown service'})",
                        f"Incident {iid} resolved.{suffix}", "info", job["id"])
                    await tx._exec("UPDATE jobs SET payload=%s WHERE id=%s",
                                   (Jsonb({**job["payload"], "incident": iid}), job["id"]))
            elif job["run_id"] is None:
                if existing:
                    return
                iid = await inc.open_or_get(a)
                svc = self.ctx.config.resolved.get(a.service)
                rid = await tx.create_run(
                    "triage_alert", a.service, "running",
                    {"alert": a.model_dump(mode="json", exclude={"raw"}), "incident": iid},
                    trigger_event_id=job["payload"].get("event_id"),
                    profile_snapshot=asdict(svc) if svc else None)
                await tx._exec("UPDATE jobs SET run_id=%s WHERE id=%s", (rid, job["id"]))
                job["run_id"] = rid
            else:
                iid = (await tx.get_run(job["run_id"]))["data"]["incident"]
        if a.status == "resolved":
            if iid:
                await self.ctx.incidents.mirror(iid)
                await self.ctx.notifier.deliver(job["id"])
            return
        await self._triage(job, a, iid, job["run_id"])

    async def _triage(self, job: dict, a: AlertEvent, iid: str, run_id: str) -> None:
        cfg, store = self.ctx.config, self.ctx.store
        run = await store.get_run(run_id)
        if "results" not in run["data"]:
            svc = ResolvedService(**run["profile_snapshot"]) if run["profile_snapshot"] else None
            rc = RunContext(event=a, service=svc, connectors=self.ctx.connectors, run_id=run_id,
                            links=cfg.links, store=store, _n=run["evidence_seq"],
                            ignore_alerts=frozenset(cfg.ignore_alerts))
            names = [c for c in CONTEXT_CHECKS
                     if c != "pilot_vs_master" or await self._has_pilot(rc)]
            results = list(await asyncio.gather(*[run_check(self.checks[c], rc) for c in names]))
            title = f"{a.name} · {a.service or 'unknown service'} · {iid}"
            body = self._first_note(a, results)
            async with self.ctx.jobs.transaction(job, self.ctx.settings.worker_id) as tx:
                if tx is None:
                    return
                run = await tx.get_run(run_id)
                data = {**run["data"], "results": [r.model_dump(mode="json") for r in results]}
                await IncidentStore(tx).post_note(iid, body, "context", run_id)
                await NotificationStore(tx).send(title, body, a.severity, job["id"])
                await tx.update_run(run_id, data=data, evidence_seq=rc._n)
        await self.ctx.incidents.mirror(iid)
        await self.ctx.notifier.deliver(job["id"])
        async with self.ctx.jobs.transaction(job, self.ctx.settings.worker_id, complete=True) as tx:
            if tx is None:
                return
            await tx.update_run(run_id, status="done", finished=True)
            await Jobs(tx).enqueue("ai_note", run_id, unique_key=f"ai_note:{run_id}")

    async def _has_pilot(self, rc: RunContext) -> bool:
        """pilot_vs_master only when the service has a contract and pilot pods exist."""
        k8s = rc.connectors.get("kubernetes")
        if rc.service is None or k8s is None or "prometheus" not in rc.connectors:
            return False
        m = rc.service.match
        try:
            pods = await asyncio.to_thread(k8s.list_pods, m["namespace"],
                                           f"app={m['app']},track=pilot")
        except Exception:
            return False
        return bool(pods)

    @staticmethod
    def _first_note(a: AlertEvent, results: list[CheckResult]) -> str:
        head = (f"Alert `{a.name}` is **firing** (severity {a.severity}).\n\n"
                f"- service: {a.service or 'unknown'}\n- labels: `{a.labels}`\n"
                f"- annotations: `{a.annotations}`\n\n## Context\n\n")
        return head + render_findings(results)


def _deployed_within(results: list[CheckResult], service: str | None, hours: float) -> bool:
    return any(d["service"] == service and d["age_h"] <= hours
               for r in results if r.check == "recent_changes"
               for d in r.data.get("deploys", []))
