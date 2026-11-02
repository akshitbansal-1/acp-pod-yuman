import asyncio
import hashlib
import logging
from datetime import UTC, datetime
from pathlib import Path

from ..checks import CHECKS
from ..checks.base import RunContext, run_check
from ..investigator.llm import InvestigationContext
from ..investigator.run import run_investigation, service_summary
from ..models import AlertEvent, CheckResult, DeployEvent, Evidence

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
        self.active: dict[str, tuple[str, asyncio.Task]] = {}

    async def on_deploy(self, event: DeployEvent) -> None:
        self._supersede(event.service)
        svc = self.ctx.config.resolved.get(event.service)
        if event.track != "pilot" or svc is None:
            return
        run_id = self.ctx.store.create_run(
            "deploy_verify", event.service, "running",
            {"event": event.model_dump(mode="json", exclude={"raw"}), "rounds": []})
        task = asyncio.create_task(self._run(run_id, event, svc))
        self.active[event.service] = (run_id, task)

    def _supersede(self, service: str) -> None:
        entry = self.active.pop(service, None)
        if entry:
            run_id, task = entry
            task.cancel()
            self.ctx.store.update_run(run_id, status="superseded", finished=True)

    async def shutdown(self) -> None:
        tasks = [t for _, t in self.active.values()]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self, run_id: str, event: DeployEvent, svc) -> None:
        store, cfg = self.ctx.store, svc.verify
        rc = RunContext(event=event, service=svc, connectors=self.ctx.connectors,
                        run_id=run_id, links=self.ctx.config.links, store=store,
                        ignore_alerts=frozenset(self.ctx.config.ignore_alerts))
        data = store.get_run(run_id)["data"]
        rounds, consecutive_fail = data["rounds"], 0
        try:
            await asyncio.sleep(cfg["warmup_s"])
            for n in range(1, cfg["rounds"] + 1):
                results = [(await run_check(self.checks[c], rc)).model_dump(mode="json")
                           for c in svc.deploy_checks]
                status = round_status(results)
                rounds.append({"n": n, "at": _ts(), "status": status, "results": results})
                store.update_run(run_id, data=data)
                consecutive_fail = consecutive_fail + 1 if status == "fail" else 0
                if consecutive_fail >= cfg["fail_after_consecutive"]:
                    break
                if n < cfg["rounds"]:
                    await asyncio.sleep(cfg["interval_s"])
            verdict = self._verdict(rounds, consecutive_fail >= cfg["fail_after_consecutive"])
            data["verdict"] = verdict
            data["failing_signals"] = (sorted(set(breached_signals(rounds[-1]["results"])))
                                       if verdict == "fail" else [])
            store.update_run(run_id, status=verdict, data=data, finished=True)
            self.active.pop(event.service, None)
            iid = await asyncio.to_thread(self._publish, run_id, event, data)
            if iid:
                await self._ai_note(rc, event, svc, data, iid)
        except asyncio.CancelledError:
            raise  # superseded: _supersede already recorded the status
        except Exception as e:
            log.exception("deploy_verify run %s crashed", run_id)
            data["error"] = f"{type(e).__name__}: {e}"
            store.update_run(run_id, status="error", data=data, finished=True)
            self.active.pop(event.service, None)

    @staticmethod
    def _verdict(rounds: list[dict], failed: bool) -> str:
        if failed:
            return "fail"
        statuses = [r["status"] for r in rounds]
        compared = any(res["status"] != "skip" and res["check"] == "pilot_vs_master"
                       for r in rounds for res in r["results"])
        if "warn" in statuses or "fail" in statuses or not compared:
            return "warn"
        return "pass"

    # ---- outputs -------------------------------------------------------------------------
    def _publish(self, run_id: str, event: DeployEvent, data: dict) -> str | None:
        """Verdict file, incident on fail, notification. Returns the incident id (fail only)."""
        verdict, rounds = data["verdict"], data["rounds"]
        iid = None
        md = self._markdown(run_id, event, data)
        out = self.ctx.config.out_dir / "deploys" / event.service
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{run_id}.md").write_text(md)
        if verdict == "fail":
            alert = AlertEvent(
                source="deploy_verify", status="firing", name="DeployVerificationFailed",
                severity="critical", service=event.service,
                labels={"service": event.service, "track": event.track,
                        "version": event.version, "run_id": run_id},
                annotations={
                    "summary": f"{event.service} pilot {event.version} failed verification"},
                fingerprint=hashlib.sha1(f"dvf:{event.service}:{run_id}".encode()).hexdigest()[:16],
                starts_at=datetime.now(UTC))
            iid = self.ctx.incidents.open_or_get(alert)
            self.ctx.incidents.post_note(iid, md)
            md = f"Incident: {iid}\n\n{md}"
        self.ctx.notifier.send(f"{event.service} pilot {event.version}", md, verdict)
        log.info("deploy_verify %s verdict=%s rounds=%d", run_id, verdict, len(rounds))
        return iid

    async def _ai_note(self, rc: RunContext, event: DeployEvent, svc, data: dict,
                       iid: str) -> None:
        """Second note on the incident: the investigator's report. Never changes the verdict."""
        try:
            rounds = data["rounds"]
            results = [CheckResult.model_validate(r) for r in rounds[-1]["results"]]
            registry = {e["id"]: Evidence(**e) for rd in rounds for r in rd["results"]
                        for e in r["evidence"]}
            diff = await self._deploy_diff(rc, event, registry)
            deploys = await asyncio.to_thread(self.ctx.store.recent_deploys, 2)
            ictx = InvestigationContext(
                run_id=rc.run_id, service=event.service, service_summary=service_summary(svc),
                trigger=(f"Pilot deploy of {event.service} {event.version} failed verification "
                         f"(failing signals: {', '.join(data.get('failing_signals', [])) or '-'}). "
                         "Checks decide pass/fail; explain why."),
                results=results, registry=registry, rc=rc, store=self.ctx.store,
                config=self.ctx.config, diff=diff,
                recent_deploy_2h=any(d["service"] == event.service for d in deploys))
            ai = await run_investigation(self.ctx, ictx)
            if ai:
                await asyncio.to_thread(self.ctx.incidents.post_note, iid, ai[0])
                self.ctx.notifier.send(f"{event.service} pilot {event.version} · AI note",
                                       f"Incident: {iid}\n\n{ai[0]}", "fail")
        except Exception:
            log.exception("AI note for %s failed", rc.run_id)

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
