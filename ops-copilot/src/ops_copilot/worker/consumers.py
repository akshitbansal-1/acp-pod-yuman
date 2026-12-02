"""Short Kafka handlers commit all intake state before the bus commits its offset."""
import asyncio
import logging
from dataclasses import replace
from datetime import UTC, datetime

import psycopg

from ..db.events import EventStore
from ..db.jobs import Jobs
from ..db.store import Store
from ..models import AlertEvent, DeployEvent, Envelope, deterministic_id
from ..playbooks.deploy_verify import DeployVerify
from ..playbooks.triage_alert import TriageAlert

log = logging.getLogger(__name__)
TRANSIENT = (psycopg.OperationalError, psycopg.InterfaceError,
             psycopg.errors.SerializationFailure, psycopg.errors.DeadlockDetected, OSError)


class Consumers:
    def __init__(self, ctx):
        self.ctx = ctx

    async def handle(self, envelope: Envelope):
        try:
            await self.apply(envelope)
        except TRANSIENT:
            raise
        except Exception as exc:
            # Keep exception text out of logs/URLs: payload validation may contain arbitrary input.
            dead = Envelope(
                id=deterministic_id("dlq|" + envelope.source + "|" + envelope.id),
                source="worker/consumer", type="ops.dlq.v1", subject=envelope.subject,
                time=datetime.now(UTC), data={"envelope": envelope.model_dump(mode="json"),
                                             "error": type(exc).__name__})
            await self.ctx.bus.publish("ops.dlq", envelope.subject or "-", dead)
            log.error("consumer sent event to DLQ: %s", type(exc).__name__)

    async def apply(self, envelope: Envelope):
        if envelope.type == "ops.deploy.v1":
            event = DeployEvent.model_validate(envelope.data)
            key = event.service
        elif envelope.type == "ops.alert.v1":
            event = AlertEvent.model_validate(envelope.data)
            if self.ctx.profiles is not None:
                await self.ctx.profiles.refresh()
            if event.service is None:
                event = event.model_copy(update={
                    "service": self.ctx.config.resolve_service(event.labels)})
            key = event.fingerprint
        else:
            raise ValueError("unsupported event type")

        async with self.ctx.store.connection() as conn:
            store = Store(self.ctx.store.pool, conn)
            events = EventStore(store)
            await events.lock(key)
            if await events.insert(envelope, event.service):
                bound = replace(self.ctx, store=store, jobs=Jobs(store))
                if isinstance(event, DeployEvent):
                    if not await events.record_deploy(
                            event, envelope.id,
                            self.ctx.config.adapters.get("dedup_window_s", 1800)):
                        await DeployVerify(bound).on_deploy(event, envelope.id)
                elif event.name not in self.ctx.config.ignore_alerts:
                    await TriageAlert(bound).handle(event, envelope.id)
        # Replayed deploys repair the commit-to-file gap without creating any new database work.
        if isinstance(event, DeployEvent):
            await self.ctx.incidents.mirror_changes()


async def consume_topic(ctx, topic: str, group: str):
    handler = Consumers(ctx)
    while True:
        try:
            await ctx.bus.consume([topic], group, handler.handle)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.error("consumer will retry: %s", type(exc).__name__)
        await asyncio.sleep(1)
