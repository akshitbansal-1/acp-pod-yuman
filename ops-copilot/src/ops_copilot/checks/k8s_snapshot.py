import asyncio
from collections import Counter
from datetime import UTC, datetime, timedelta

from ..models import CheckResult
from ..util.redact import redact
from .base import RunContext

EVENT_WINDOW_MIN = 30
TOP_EVENTS = 20


def pod_problem(pod) -> str | None:
    """Why a pod is abnormal, or None when it is Running and Ready."""
    st = pod.status
    if st.phase == "Pending":
        sched = next((c for c in st.conditions or [] if c.type == "PodScheduled"
                      and c.status != "True"), None)
        return f"Pending: {redact(sched.message)}" if sched and sched.message else "Pending"
    if st.phase in ("Succeeded",):
        return None
    reasons = []
    for cs in st.container_statuses or []:
        waiting = cs.state.waiting if cs.state else None
        if waiting and waiting.reason:
            reasons.append(waiting.reason)
        last = cs.last_state.terminated if cs.last_state else None
        if last and last.reason:
            reasons.append(f"last exit {last.reason}")
        if cs.restart_count:
            reasons.append(f"restarted {cs.restart_count}x")
    ready = any(c.type == "Ready" and c.status == "True" for c in st.conditions or [])
    if st.phase != "Running" or reasons or not ready:
        return f"{st.phase}, " + (", ".join(dict.fromkeys(reasons)) or "not Ready")
    return None


class K8sSnapshot:
    """Pods that are not Running/Ready (Pending ones with the scheduling message) and the
    Warning events of the last 30 min in the alert's namespace. warn if anything is abnormal."""
    name = "k8s_snapshot"

    async def run(self, ctx: RunContext) -> CheckResult:
        k8s = ctx.connectors.get("kubernetes")
        ns = ctx.namespace
        if k8s is None or not ns:
            return CheckResult(check=self.name, status="skip",
                               summary="no kubernetes connector or namespace")
        pods, events = await asyncio.gather(asyncio.to_thread(k8s.list_pods, ns),
                                            asyncio.to_thread(k8s.list_events, ns))
        evidence, problems = [], []
        for p in pods:
            why = pod_problem(p)
            if why:
                msg = f"{p.metadata.name}: {why}"
                problems.append(msg)
                evidence.append(ctx.evidence(
                    "k8s", msg, command=f"kubectl -n {ns} describe pod {p.metadata.name}"))
        cutoff = datetime.now(UTC) - timedelta(minutes=EVENT_WINDOW_MIN)
        groups: Counter = Counter()
        sample: dict = {}
        for e in events:
            ts = e.last_timestamp or e.event_time or e.metadata.creation_timestamp
            if e.type != "Warning" or ts is None or ts < cutoff:
                continue
            key = (e.reason, e.involved_object.kind, e.involved_object.name)
            groups[key] += e.count or 1
            sample[key] = redact(e.message or "")
        for (reason, kind, name), n in groups.most_common(TOP_EVENTS):
            evidence.append(ctx.evidence(
                "k8s", f"{n}x Warning {reason} on {kind}/{name}: {sample[(reason, kind, name)]}",
                command=f"kubectl -n {ns} get events --field-selector type=Warning"))
        status = "warn" if problems or groups else "pass"
        summary = (f"{len(problems)} abnormal pod(s), {len(groups)} Warning event group(s) in "
                   f"{ns}" if status == "warn" else f"all pods healthy in {ns}, no Warning events")
        return CheckResult(check=self.name, status=status, summary=summary, evidence=evidence,
                           data={"namespace": ns, "abnormal_pods": problems,
                                 "warning_events": len(groups)})
