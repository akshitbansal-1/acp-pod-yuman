"""Read-only tools the investigator may call. Every result is JSON text carrying an
`evidence_id` registered in the run's evidence registry; free text is redacted."""
import asyncio
import json
import math
import re
from collections import Counter
from datetime import UTC, datetime, timedelta

from ..checks.k8s_snapshot import pod_problem
from ..util.links import discover_link, grafana_explore
from ..util.logtemplate import count_templates
from ..util.redact import redact
from .llm import InvestigationContext

TOOL_TIMEOUT_S = 20
MAX_RESULT_CHARS = 8000
MAX_DIFF_LINES = 300


def _tool(name: str, description: str, **params: str) -> dict:
    """params: name -> JSON type ("string" or "integer"); all required, strict."""
    return {"name": name, "description": description, "strict": True,
            "input_schema": {"type": "object",
                             "properties": {k: {"type": t} for k, t in params.items()},
                             "required": list(params), "additionalProperties": False}}


TOOLS = [
    _tool("query_metrics",
          "Run a PromQL query over the last N minutes. Returns min/max/last per label set "
          "(at most 20 series).", promql="string", minutes_back="integer"),
    _tool("search_logs",
          "Search logs of a service. `text` is a phrase to match in the message and `level` a "
          "level such as ERROR; use an empty string to not filter. Returns top message "
          "templates with counts and 5 redacted samples.",
          service="string", text="string", level="string", minutes_back="integer"),
    _tool("k8s_pods", "List pods of a namespace: phase, ready, restarts, last state reason. "
          "label_selector may be an empty string.", namespace="string", label_selector="string"),
    _tool("k8s_events", "Warning events of a namespace in the last N minutes, grouped by "
          "reason and object.", namespace="string", minutes_back="integer"),
    _tool("recent_changes", "Deploys recorded in the last N hours (service, track, version, "
          "time, revision).", hours_back="integer"),
    _tool("deploy_diff", "Unified diff of one gitops commit (revision is a commit sha), at "
          "most 300 lines.", service="string", revision="string"),
    _tool("airflow_tasks", "Airflow task instances in a state (e.g. queued, failed) in the "
          "last N minutes, summarized by DAG and pool.", state="string", minutes_back="integer"),
]
TOOL_NAMES = [t["name"] for t in TOOLS]


def _clamp(n: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(n)))


class ToolBox:
    def __init__(self, ctx: InvestigationContext):
        self.ctx, self.rc = ctx, ctx.rc

    def _evidence(self, kind: str, summary: str, link: str | None = None,
                  command: str | None = None) -> str:
        ev = self.rc.evidence(kind, summary, link=link, command=command)
        self.ctx.registry[ev.id] = ev
        return ev.id

    async def run(self, name: str, args: dict) -> tuple[str, bool]:
        """Returns (result text, is_error). Never raises."""
        fn = getattr(self, f"t_{name}", None)
        if fn is None:
            return f"unknown tool {name!r}", True
        try:
            result = await asyncio.wait_for(fn(**args), TOOL_TIMEOUT_S)
        except TimeoutError:
            return f"tool {name} timed out after {TOOL_TIMEOUT_S}s", True
        except Exception as e:
            return f"tool {name} failed: {type(e).__name__}: {redact(str(e))}", True
        text = redact(json.dumps(result, default=str))
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + '..."truncated": true'
        return text, False

    def _match(self, service: str) -> dict:
        svc = self.ctx.config.resolved.get(service)
        if svc is None:
            raise ValueError(f"unknown service {service!r}; known: "
                             f"{sorted(self.ctx.config.resolved)}")
        return svc.match

    # ---- tools ------------------------------------------------------------------------
    async def t_query_metrics(self, promql: str, minutes_back: int) -> dict:
        mins = _clamp(minutes_back, 1, 360)
        end = datetime.now(UTC).timestamp()
        step = max(15, mins * 60 // 120)
        series = await self.rc.connectors["prometheus"].query_range(
            promql, end - mins * 60, end, step)
        rows = []
        for s in series[:20]:
            vals = [float(v) for _, v in s["values"] if not math.isnan(float(v))]
            if vals:
                rows.append({"labels": s["metric"], "min": min(vals), "max": max(vals),
                             "last": vals[-1]})
        ev = self._evidence("promql", f"{promql} over {mins}m: {len(rows)} series",
                            link=grafana_explore(self.rc.links, promql, mins),
                            command=f"query_range {promql!r} last {mins}m")
        return {"evidence_id": ev, "series": rows,
                "note": f"showing {len(rows)} of {len(series)}" if len(series) > 20 else ""}

    async def t_search_logs(self, service: str, text: str, level: str, minutes_back: int) -> dict:
        logs = self.rc.connectors.get("opensearch")
        if logs is None:
            raise RuntimeError("opensearch connector not available")
        mins = _clamp(minutes_back, 1, 360)
        docs, total = await logs.search_docs(
            self._match(service), datetime.now(UTC) - timedelta(minutes=mins), text, level)
        tpl = count_templates([d["msg"] for d in docs])
        kuery = " and ".join(p for p in (f"level:{level.upper()}" if level else "",
                                         f'msg:"{text}"' if text else "") if p) or "*"
        ev = self._evidence(
            "logs", f"{service} logs last {mins}m (level={level or '*'}, text={text!r}): "
                    f"{total} hits, {len(tpl)} templates",
            link=discover_link(self.rc.links, kuery, mins))
        return {"evidence_id": ev, "total_hits": total,
                "templates": [{"template": t, "count": n} for t, n in tpl.most_common(10)],
                "samples": [d["msg"] for d in docs[:5]],
                "note": f"templates computed from the newest {len(docs)} of {total} hits"}

    async def t_k8s_pods(self, namespace: str, label_selector: str) -> dict:
        pods = await asyncio.to_thread(self.rc.connectors["kubernetes"].list_pods,
                                       namespace, label_selector)
        rows = []
        for p in pods[:30]:
            css = p.status.container_statuses or []
            last = next((c.last_state.terminated.reason for c in css
                         if c.last_state and c.last_state.terminated), None)
            rows.append({"pod": p.metadata.name, "phase": p.status.phase,
                         "ready": bool(css) and all(c.ready for c in css),
                         "restarts": sum(c.restart_count for c in css),
                         "last_state_reason": last, "problem": pod_problem(p)})
        ev = self._evidence("k8s", f"pods in {namespace} ({label_selector or 'all'}): "
                            f"{len(pods)} pods", command=f"kubectl -n {namespace} get pods")
        return {"evidence_id": ev, "pods": rows,
                "note": f"showing {len(rows)} of {len(pods)}" if len(pods) > 30 else ""}

    async def t_k8s_events(self, namespace: str, minutes_back: int) -> dict:
        mins = _clamp(minutes_back, 1, 360)
        events = await asyncio.to_thread(self.rc.connectors["kubernetes"].list_events, namespace)
        cutoff, groups, sample = datetime.now(UTC) - timedelta(minutes=mins), Counter(), {}
        for e in events:
            ts = e.last_timestamp or e.event_time or e.metadata.creation_timestamp
            if e.type == "Warning" and ts and ts >= cutoff:
                key = (e.reason, f"{e.involved_object.kind}/{e.involved_object.name}")
                groups[key] += e.count or 1
                sample[key] = e.message or ""
        rows = [{"reason": r, "object": o, "count": n, "message": sample[(r, o)][:300]}
                for (r, o), n in groups.most_common(20)]
        ev = self._evidence("k8s", f"Warning events in {namespace} last {mins}m: "
                            f"{len(groups)} groups", command=f"kubectl -n {namespace} get events")
        return {"evidence_id": ev, "events": rows,
                "note": f"showing {len(rows)} of {len(groups)}" if len(groups) > 20 else ""}

    async def t_recent_changes(self, hours_back: int) -> dict:
        hours = _clamp(hours_back, 1, 72)
        deploys = await asyncio.to_thread(self.ctx.store.recent_deploys, hours)
        rows = [{"service": d["service"], "track": d["track"], "version": d["version"],
                 "at": d["started_at"], "revision": d.get("revision")} for d in deploys[:30]]
        ev = self._evidence("change", f"{len(deploys)} deploy(s) in the last {hours}h")
        return {"evidence_id": ev, "deploys": rows,
                "note": f"showing {len(rows)} of {len(deploys)}" if len(deploys) > 30 else ""}

    async def t_deploy_diff(self, service: str, revision: str) -> dict:
        gitea = self.rc.connectors.get("gitea")
        if gitea is None:
            raise RuntimeError("gitea connector not available")
        if not re.fullmatch(r"[0-9a-fA-F]{7,40}", revision):
            raise ValueError("revision must be a commit sha")
        diff, shown = await gitea.commit_diff(revision), None
        lines = diff.splitlines()
        if len(lines) > MAX_DIFF_LINES:
            shown, lines = len(lines), lines[:MAX_DIFF_LINES]
        ev = self._evidence("diff", f"{service} gitops commit {revision[:8]}",
                            command=f"git show {revision[:8]}")
        return {"evidence_id": ev, "diff": "\n".join(lines),
                "note": f"showing {MAX_DIFF_LINES} of {shown} lines" if shown else ""}

    async def t_airflow_tasks(self, state: str, minutes_back: int) -> dict:
        af = self.rc.connectors.get("airflow")
        if af is None:
            return {"error": "airflow connector not available"}
        mins = _clamp(minutes_back, 1, 1440)
        since = datetime.now(UTC) - timedelta(minutes=mins)
        # queued/scheduled/running are current states; finished ones are cut by end time
        filters = {"end_date_gte": since} if state in ("failed", "success") else {}
        tis = await af.task_instances([state], **filters)
        groups = Counter((t["dag_id"], t["pool"], t["queue"]) for t in tis)
        rows = [{"dag_id": d, "pool": p, "queue": q, "count": n}
                for (d, p, q), n in groups.most_common(20)]
        ev = self._evidence("airflow", f"{len(tis)} Airflow task instance(s) {state} in the last "
                            f"{mins}m across {len(groups)} DAG/pool group(s)")
        return {"evidence_id": ev, "groups": rows,
                "note": f"showing {len(rows)} of {len(groups)}" if len(groups) > 20 else ""}
