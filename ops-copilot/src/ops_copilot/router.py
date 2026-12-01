import asyncio
from collections import defaultdict

from .models import AlertEvent, DeployEvent, TickEvent


class Router:
    """Deploys are recorded, then handed to deploy_verify. Alerts go to triage_alert."""

    def __init__(self, ctx):
        self.ctx = ctx
        self._locks = defaultdict(asyncio.Lock)

    async def handle(self, event_id, event) -> None:
        key = (event.kind, event.fingerprint if isinstance(event, AlertEvent) else
               event.service if isinstance(event, DeployEvent) else "tick")
        async with self._locks[key]:
            if isinstance(event, DeployEvent):
                await self.ctx.incidents.record_change(event, event_id)
                await self.ctx.deploy_verify.on_deploy(event, event_id)
            elif isinstance(event, AlertEvent):
                if event.name not in self.ctx.config.ignore_alerts:
                    await self.ctx.triage.handle(event, event_id)
            elif isinstance(event, TickEvent):
                await self.ctx.watch_dags.on_tick(event)
