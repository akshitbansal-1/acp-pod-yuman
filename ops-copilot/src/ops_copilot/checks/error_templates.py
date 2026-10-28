from datetime import UTC, datetime, timedelta

from ..models import CheckResult
from ..util.links import discover_link
from ..util.logtemplate import count_templates
from .base import RunContext


class ErrorTemplates:
    """Top 5 ERROR templates in the last 30 min vs the 30 min before. Context for triage."""
    name = "error_templates"

    async def run(self, ctx: RunContext) -> CheckResult:
        logs = ctx.connectors.get("opensearch")
        if logs is None or ctx.service is None:
            return CheckResult(check=self.name, status="skip",
                               summary="no log connector or unknown service")
        m, now = ctx.service.match, datetime.now(UTC)
        mid, start = now - timedelta(minutes=30), now - timedelta(minutes=60)
        recent, _ = await logs.error_docs(m, mid, size=2000)
        before, _ = await logs.error_docs(m, start, until=mid, size=2000)
        cur = count_templates([d["msg"] for d in recent])
        prev = count_templates([d["msg"] for d in before])
        top = cur.most_common(5)
        evidence = [ctx.evidence(
            "logs", f"{tpl!r}: {n} in last 30 min vs {prev.get(tpl, 0)} in the 30 min before",
            link=discover_link(ctx.links, "level:ERROR", 60)) for tpl, n in top]
        summary = (f"{len(recent)} ERROR logs in last 30 min across {len(cur)} template(s)"
                   if top else "no ERROR logs in the last 30 min")
        return CheckResult(check=self.name, status="pass", summary=summary, evidence=evidence,
                           data={"top": [{"template": t, "now": n, "before": prev.get(t, 0)}
                                         for t, n in top]})
