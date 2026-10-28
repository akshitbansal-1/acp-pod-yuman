import asyncio
import logging

from .models import AlertEvent, DeployEvent, TickEvent

log = logging.getLogger(__name__)


class Router:
    """Deploys are recorded, then handed to deploy_verify. Alerts open an incident with a
    placeholder note (triage playbook arrives in a later milestone)."""

    def __init__(self, ctx):
        self.ctx = ctx

    async def handle(self, event_id, event) -> None:
        if isinstance(event, DeployEvent):
            await asyncio.to_thread(self.ctx.incidents.record_change, event)
            await self.ctx.deploy_verify.on_deploy(event)
        elif isinstance(event, AlertEvent):
            await asyncio.to_thread(self._alert, event)
        elif isinstance(event, TickEvent):
            log.debug("tick at %s", event.at)

    def _alert(self, a: AlertEvent) -> None:
        if a.name in self.ctx.config.ignore_alerts:
            return
        inc = self.ctx.incidents
        existing = inc.find_open(a.fingerprint)
        if a.status == "resolved":
            if existing:
                inc.resolve(existing, f"Alert `{a.name}` resolved.")
                self.ctx.notifier.send(f"{a.name} resolved ({a.service or 'unknown service'})",
                                       f"Incident {existing} resolved.", "info")
            return
        if existing:
            return  # same fingerprint already tracked
        iid = inc.open_or_get(a)
        body = (f"Alert `{a.name}` is **firing** (severity {a.severity}).\n\n"
                f"- service: {a.service or 'unknown'}\n"
                f"- labels: `{a.labels}`\n- annotations: `{a.annotations}`\n\n"
                "_Placeholder note: investigation playbooks arrive in a later milestone._")
        inc.post_note(iid, body)
        self.ctx.notifier.send(f"{a.name} · {a.service or 'unknown service'} · {iid}", body,
                               a.severity)
