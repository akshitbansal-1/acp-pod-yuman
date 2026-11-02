from ..models import Hypothesis, InvestigationReport
from .llm import InvestigationContext


class FakeLLM:
    """Deterministic, no network. One hypothesis per failed or warning check, citing that
    check's evidence plus any change evidence for the same service in the last 2 h."""

    async def investigate(self, ctx: InvestigationContext) -> InvestigationReport:
        recent = [d["evidence_id"] for r in ctx.results if r.check == "recent_changes"
                  for d in r.data.get("deploys", [])
                  if d["service"] == ctx.service and d["age_h"] <= 2]
        hypotheses = []
        for r in ctx.results:
            if r.status not in ("fail", "warn"):
                continue
            ids = [e.id for e in r.evidence]
            if not ids:
                continue
            ids += [i for i in recent if i not in ids]
            hypotheses.append(Hypothesis(
                title=f"{r.check}: {r.summary}",
                confidence="high" if ctx.recent_deploy_2h else "medium",
                evidence_ids=ids))
        return InvestigationReport(
            summary=(f"{len(hypotheses)} check(s) point at a problem"
                     + (" shortly after a deploy of this service." if ctx.recent_deploy_2h else ".")
                     if hypotheses else "No check found a problem."),
            hypotheses=hypotheses,
            next_steps=["Review the cited evidence."] if hypotheses else [],
            unknowns=["Fake investigator: no tools were used."])
