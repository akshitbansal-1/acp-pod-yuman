import logging

from ..config import ResolvedService
from .llm import InvestigationContext
from .render import render_report

log = logging.getLogger(__name__)


def service_summary(svc: ResolvedService | None) -> str:
    if svc is None:
        return "unknown service"
    return (f"{svc.name} (owner {svc.owner_team}); namespace {svc.match.get('namespace')}, "
            f"app {svc.match.get('app')}; signals: {', '.join(svc.signals)}")


async def run_investigation(app, ictx: InvestigationContext) -> tuple[str, int] | None:
    """The AI step. Returns (markdown note, supported hypotheses) or None when it is
    disabled, over the daily cap or failed. Never raises: the deterministic note stands."""
    if app.llm is None:
        return None
    if app.store.llm_runs_today() >= app.settings.llm_max_runs_per_day:
        log.warning("llm daily cap reached; skipping AI note for %s", ictx.run_id)
        return None
    app.store.record_llm_run(ictx.run_id)
    try:
        report = await app.llm.investigate(ictx)
        return render_report(report, ictx.registry, ictx.results)
    except Exception as e:
        log.warning("investigation %s failed: %s: %s", ictx.run_id, type(e).__name__, e)
        return None
