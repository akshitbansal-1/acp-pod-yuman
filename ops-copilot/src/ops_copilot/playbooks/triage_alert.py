import asyncio
import logging

from ..checks import CHECKS
from ..checks.base import RunContext, run_check
from ..investigator.llm import InvestigationContext
from ..investigator.render import render_findings
from ..investigator.run import run_investigation, service_summary
from ..models import AlertEvent, CheckResult

log = logging.getLogger(__name__)
CONTEXT_CHECKS = ("recent_changes", "firing_alerts", "k8s_snapshot", "pilot_vs_master",
                  "error_templates")


class TriageAlert:
    """Alert -> incident -> deterministic context note right away -> AI note if enabled."""

    def __init__(self, ctx, checks: dict | None = None):
        self.ctx = ctx
        self.checks = CHECKS if checks is None else checks

    async def handle(self, a: AlertEvent) -> None:
        inc, notifier = self.ctx.incidents, self.ctx.notifier
        existing = await asyncio.to_thread(inc.find_open, a.fingerprint)
        if a.status == "resolved":
            if existing:
                await asyncio.to_thread(inc.resolve, existing, f"Alert `{a.name}` resolved.")
                notifier.send(f"{a.name} resolved ({a.service or 'unknown service'})",
                              f"Incident {existing} resolved.", "info")
            return
        if existing:
            return  # same fingerprint already tracked
        iid = await asyncio.to_thread(inc.open_or_get, a)
        run_id = self.ctx.store.create_run(
            "triage_alert", a.service, "running",
            {"alert": a.model_dump(mode="json", exclude={"raw"}), "incident": iid})
        try:
            await self._triage(a, iid, run_id)
            self.ctx.store.update_run(run_id, status="done", finished=True)
        except Exception as e:
            log.exception("triage_alert %s crashed", run_id)
            self.ctx.store.update_run(run_id, status="error", finished=True,
                                      data={**self.ctx.store.get_run(run_id)["data"],
                                            "error": f"{type(e).__name__}: {e}"})

    async def _triage(self, a: AlertEvent, iid: str, run_id: str) -> None:
        cfg, store = self.ctx.config, self.ctx.store
        svc = cfg.resolved.get(a.service) if a.service else None
        rc = RunContext(event=a, service=svc, connectors=self.ctx.connectors, run_id=run_id,
                        links=cfg.links, store=store,
                        ignore_alerts=frozenset(cfg.ignore_alerts))
        names = [c for c in CONTEXT_CHECKS
                 if c != "pilot_vs_master" or await self._has_pilot(rc)]
        results = list(await asyncio.gather(*[run_check(self.checks[c], rc) for c in names]))
        title = f"{a.name} · {a.service or 'unknown service'} · {iid}"
        body = self._first_note(a, results)
        await asyncio.to_thread(self.ctx.incidents.post_note, iid, body)
        self.ctx.notifier.send(title, body, a.severity)
        registry = {e.id: e for r in results for e in r.evidence}
        ictx = InvestigationContext(
            run_id=run_id, service=a.service, service_summary=service_summary(svc),
            trigger=(f"Alert {a.name} ({a.severity}) firing on "
                     f"{a.service or 'an unknown service'}. labels={a.labels} "
                     f"annotations={a.annotations}"),
            results=results, registry=registry, rc=rc, store=store, config=cfg,
            recent_deploy_2h=_deployed_within(results, a.service, 2))
        ai = await run_investigation(self.ctx, ictx)
        data = {**store.get_run(run_id)["data"], "results": [r.model_dump(mode="json")
                                                              for r in results],
                "ai": None}
        if ai:
            note, kept = ai
            await asyncio.to_thread(self.ctx.incidents.post_note, iid, note)
            self.ctx.notifier.send(f"AI note · {title}", note, a.severity)
            data["ai"] = {"hypotheses": kept}
        store.update_run(run_id, data=data)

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
