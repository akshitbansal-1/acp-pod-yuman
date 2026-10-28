import asyncio
from datetime import UTC, datetime

from ..models import CheckResult
from .base import RunContext

NOT_READY_AFTER_S = 120


class PodHealth:
    """Pilot pods of the deployed version: crash loops, OOM kills, long not-Ready, restarts."""
    name = "pod_health"

    async def run(self, ctx: RunContext) -> CheckResult:
        k8s, m = ctx.connectors["kubernetes"], ctx.service.match
        selector = f"app={m['app']},track=pilot"
        pods = await asyncio.to_thread(k8s.list_pods, m["namespace"], selector)
        version = getattr(ctx.event, "version", None)
        current = [p for p in pods if (p.metadata.labels or {}).get("version") == version]
        pods = current or pods
        if not pods:
            return CheckResult(check=self.name, status="skip", summary="no pilot pods found")
        problems, evidence = [], []
        for p in pods:
            for why in self._problems(p):
                msg = f"{p.metadata.name}: {why}"
                problems.append(msg)
                evidence.append(ctx.evidence(
                    "k8s", msg,
                    command=f"kubectl -n {m['namespace']} describe pod {p.metadata.name}"))
        if problems:
            return CheckResult(check=self.name, status="fail", summary="; ".join(problems),
                               evidence=evidence, data={"pods": len(pods)})
        return CheckResult(check=self.name, status="pass",
                           summary=f"{len(pods)} pilot pod(s) healthy", data={"pods": len(pods)})

    @staticmethod
    def _problems(pod) -> list[str]:
        out = []
        for cs in pod.status.container_statuses or []:
            waiting = cs.state.waiting if cs.state else None
            if waiting and waiting.reason == "CrashLoopBackOff":
                out.append("CrashLoopBackOff")
            last = cs.last_state.terminated if cs.last_state else None
            if last and last.reason == "OOMKilled":
                out.append("OOMKilled")
            if cs.restart_count > 0:
                out.append(f"restarted {cs.restart_count}x")
        for c in pod.status.conditions or []:
            if c.type == "Ready" and c.status != "True" and c.last_transition_time:
                age = (datetime.now(UTC) - c.last_transition_time).total_seconds()
                if age > NOT_READY_AFTER_S:
                    out.append(f"not Ready for {int(age)}s")
        return list(dict.fromkeys(out))
