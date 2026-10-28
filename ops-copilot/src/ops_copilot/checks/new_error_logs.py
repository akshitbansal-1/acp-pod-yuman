from datetime import UTC, datetime, timedelta

from ..models import CheckResult
from ..util.links import discover_link
from ..util.logtemplate import count_templates
from .base import RunContext
from .pilot_vs_master import by_track

MIN_PILOT_COUNT = 5
RATE_RATIO = 3.0
SIGMAS = 3.0   # a rate flag also needs the count ~3 Poisson std-devs above master's expectation


class NewErrorLogs:
    """ERROR templates on the pilot since the deploy that are new, or much more frequent per
    request than on master. Catches regressions that leave the metrics untouched."""
    name = "new_error_logs"

    async def run(self, ctx: RunContext) -> CheckResult:
        logs = ctx.connectors.get("opensearch")
        if logs is None:
            return CheckResult(check=self.name, status="skip",
                               summary="opensearch connector not configured")
        svc, m = ctx.service, ctx.service.match
        since = ctx.event.started_at
        elapsed = max((datetime.now(UTC) - since).total_seconds(), 1.0)
        pilot_docs, _ = await logs.error_docs(m, since, track="pilot", size=500)
        master_docs, _ = await logs.error_docs(m, since, track="master", size=500)
        baseline_docs, _ = await logs.error_docs(
            m, datetime.now(UTC) - timedelta(hours=24), track="master", size=10000)

        rps = by_track(await ctx.connectors["prometheus"].query(svc.traffic_query))
        pilot_req = max(rps.get("pilot", 0.0) * elapsed, 1.0)
        master_req = max(rps.get("master", 0.0) * elapsed, 1.0)

        pilot = count_templates([d["msg"] for d in pilot_docs])
        master = count_templates([d["msg"] for d in master_docs])
        baseline = count_templates([d["msg"] for d in baseline_docs])

        flagged, evidence = [], []
        for tpl, n in pilot.most_common():
            if n < MIN_PILOT_COUNT:
                continue
            is_new = tpl not in master and tpl not in baseline
            expected = max(master.get(tpl, 0), 1) / master_req * pilot_req
            ratio = n / expected
            elevated = ratio >= RATE_RATIO and (n - expected) > SIGMAS * expected ** 0.5
            if not (is_new or elevated):
                continue
            why = "new template" if is_new else f"{ratio:.1f}x master rate per request"
            flagged.append({"template": tpl, "pilot": n, "master": master.get(tpl, 0),
                            "why": why})
            evidence.append(ctx.evidence(
                "logs", f"{tpl!r}: {n} on pilot, {master.get(tpl, 0)} on master ({why})",
                link=discover_link(ctx.links, 'level:ERROR and kubernetes.labels.track:"pilot"'),
                command=f"kubectl -n {m['namespace']} logs -l app={m['app']},track=pilot "
                        f"--tail=200 | grep ERROR"))
        data = {"flagged": flagged, "pilot_templates": len(pilot), "pilot_errors": len(pilot_docs)}
        if flagged:
            return CheckResult(check=self.name, status="fail",
                               summary="; ".join(e.summary for e in evidence),
                               evidence=evidence, data=data)
        return CheckResult(check=self.name, status="pass",
                           summary=f"no new or elevated error templates ({len(pilot_docs)} errors "
                                   "on pilot)", data=data)
