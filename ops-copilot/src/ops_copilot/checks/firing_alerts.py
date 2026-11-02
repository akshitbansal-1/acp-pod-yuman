from ..models import CheckResult
from .base import RunContext


class FiringAlerts:
    """Alerts firing in Alertmanager right now, minus ignore_alerts. One evidence per alert."""
    name = "firing_alerts"

    async def run(self, ctx: RunContext) -> CheckResult:
        am = ctx.connectors.get("alertmanager")
        if am is None:
            return CheckResult(check=self.name, status="skip",
                               summary="alertmanager connector not configured")
        ignore = ctx.ignore_alerts
        alerts = [a for a in await am.active_alerts()
                  if a.get("labels", {}).get("alertname") not in ignore]
        evidence, rows = [], []
        for a in alerts[:20]:
            labels = a.get("labels", {})
            where = labels.get("service") or labels.get("namespace") or "-"
            summary = (a.get("annotations", {}).get("summary")
                       or labels.get("alertname", "alert"))
            evidence.append(ctx.evidence(
                "alert", f"{labels.get('alertname')} ({labels.get('severity', '-')}) on "
                         f"{where}: {summary}"))
            rows.append({"name": labels.get("alertname"), "service": where})
        summary = (f"{len(alerts)} alert(s) firing" if alerts else "no other alerts firing")
        return CheckResult(check=self.name, status="pass", summary=summary, evidence=evidence,
                           data={"alerts": rows})
