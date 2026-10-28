import asyncio
import hashlib
import logging
from datetime import UTC, datetime
from pathlib import Path

from ..checks import CHECKS
from ..checks.base import RunContext, run_check
from ..models import AlertEvent, DeployEvent

log = logging.getLogger(__name__)
ORDER = {"pass": 0, "skip": 0, "warn": 1, "error": 1, "fail": 2}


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
                        run_id=run_id, links=self.ctx.config.links)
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
            await asyncio.to_thread(self._publish, run_id, event, data)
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
    def _publish(self, run_id: str, event: DeployEvent, data: dict) -> None:
        verdict, rounds = data["verdict"], data["rounds"]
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
