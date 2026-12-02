"""Easter eggs (docs/ARCHITECTURE-V2.md section 8). The only place that holds egg strings.

Rules: eggs appear on calm paths only (pass, low-traffic warn, quick resolve, startup), are one
extra line, never change verdicts, evidence or run data, and are off when OPS_EASTER_EGGS=0.
"""
import hashlib
import os
from datetime import datetime

PASS_FOOTERS = (
    "Pilot and master agree. Rare, like a meeting that really needed to be a meeting.",
    "Zero breached signals. The graphs are boring, which is the point.",
    "Verified. The pilot may now be called a captain.",
    "Every signal within thresholds. Nothing to see here, in the best way.",
)
STREAK_MILESTONES = (10, 25, 50, 100)
STREAK_LINE = "{n} clean deploys in a row. Someone check the pilot is actually getting traffic."
FRIDAY_LINE = "Deployed on a Friday afternoon and it passed. Bold. Respected."
NIGHT_LINE = "Deployed at {hhmm}. ops-copilot was awake too. Not by choice."
LOW_TRAFFIC_LINE = "The pilot got less traffic than a team wiki page."
QUICK_RESOLVE_LINE = "Resolved in {minutes} min. Faster than the coffee machine."
STARTUP_LINE = "ops-copilot {component} online. Read-only, as promised."
TEAPOT_DETAIL = "I'm a teapot. I verify tea, not deploys."

ALL_LINES = (*PASS_FOOTERS, STREAK_LINE, FRIDAY_LINE, NIGHT_LINE, LOW_TRAFFIC_LINE,
             QUICK_RESOLVE_LINE, STARTUP_LINE, TEAPOT_DETAIL)


def enabled() -> bool:
    return os.environ.get("OPS_EASTER_EGGS", "1") != "0"


def _pick(pool: tuple[str, ...], key: str) -> str:
    # Stable across processes (unlike hash()), so re-renders and tests agree.
    return pool[int(hashlib.sha256(key.encode()).hexdigest(), 16) % len(pool)]


def verdict_line(run_id: str, verdict: str, deployed_at: datetime, pass_streak: int,
                 low_traffic: bool) -> str | None:
    """One footer line for a verdict, or None. Only `pass` and the low-traffic `warn`."""
    if not enabled():
        return None
    if verdict == "warn":
        return LOW_TRAFFIC_LINE if low_traffic else None
    if verdict != "pass":
        return None
    if pass_streak in STREAK_MILESTONES:
        return STREAK_LINE.format(n=pass_streak)
    if deployed_at.weekday() == 4 and deployed_at.hour >= 16:
        return FRIDAY_LINE
    if deployed_at.hour < 5:
        return NIGHT_LINE.format(hhmm=deployed_at.strftime("%H:%M"))
    return _pick(PASS_FOOTERS, run_id)


def resolve_line(opened_at: datetime, resolved_at: datetime) -> str | None:
    if not enabled():
        return None
    minutes = (resolved_at - opened_at).total_seconds() / 60
    if minutes > 5:
        return None
    return QUICK_RESOLVE_LINE.format(minutes=max(1, round(minutes)))


def startup_line(component: str) -> str | None:
    return STARTUP_LINE.format(component=component) if enabled() else None


def mood(open_incidents: int) -> str:
    if open_incidents == 0:
        return "calm"
    return "busy" if open_incidents <= 2 else "concerned"
