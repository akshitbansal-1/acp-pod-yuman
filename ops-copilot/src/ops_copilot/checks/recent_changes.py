import asyncio
from datetime import UTC, datetime

from ..models import CheckResult
from .base import RunContext

HOURS = 6


class RecentChanges:
    """Deploys recorded in the last 6 h, same service first. Always pass: it only produces
    evidence (kind="change") for triage and for the investigator to cite."""
    name = "recent_changes"

    def __init__(self, hours: int = HOURS):
        self.hours = hours

    async def run(self, ctx: RunContext) -> CheckResult:
        store = ctx.store
        if store is None:
            return CheckResult(check=self.name, status="skip", summary="no store")
        svc = ctx.service.name if ctx.service else getattr(ctx.event, "service", None)
        deploys = await asyncio.to_thread(store.recent_deploys, self.hours)
        deploys.sort(key=lambda d: d["service"] != svc)   # stable: same service first
        now, evidence, rows = datetime.now(UTC), [], []
        for d in deploys[:15]:
            at = datetime.fromisoformat(d["started_at"])
            age_h = (now - at).total_seconds() / 3600
            summary = (f"{d['service']} {d['track']} {d['version']} deployed {age_h:.1f}h ago "
                       f"(revision {(d.get('revision') or '-')[:8]}, via {d['source']})")
            ev = ctx.evidence("change", summary)
            evidence.append(ev)
            rows.append({"service": d["service"], "track": d["track"], "version": d["version"],
                         "revision": d.get("revision"), "age_h": round(age_h, 2),
                         "evidence_id": ev.id})
        summary = (f"{len(rows)} deploy(s) in the last {self.hours}h" if rows
                   else f"no deploys in the last {self.hours}h")
        return CheckResult(check=self.name, status="pass", summary=summary, evidence=evidence,
                           data={"deploys": rows})

