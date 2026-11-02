import asyncio
import logging

from .models import AlertEvent, DeployEvent, TickEvent

log = logging.getLogger(__name__)


class Router:
    """Deploys are recorded, then handed to deploy_verify. Alerts go to triage_alert."""

    def __init__(self, ctx):
        self.ctx = ctx

    async def handle(self, event_id, event) -> None:
        if isinstance(event, DeployEvent):
            await asyncio.to_thread(self.ctx.incidents.record_change, event)
            await self.ctx.deploy_verify.on_deploy(event)
        elif isinstance(event, AlertEvent):
            if event.name not in self.ctx.config.ignore_alerts:
                await self.ctx.triage.handle(event)
        elif isinstance(event, TickEvent):
            log.debug("tick at %s", event.at)
