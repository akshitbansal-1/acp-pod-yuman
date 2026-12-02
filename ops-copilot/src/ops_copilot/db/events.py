"""Atomic Kafka intake records and the bounded cross-source deployment dedup window."""
from datetime import UTC, datetime, timedelta

from psycopg.types.json import Jsonb


class EventStore:
    def __init__(self, store):
        self.store = store

    async def lock(self, key: str):
        await self.store._exec("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                               ("intake:" + key,))

    async def insert(self, envelope, service):
        rows = await self.store._exec(
            "INSERT INTO events(id,type,source,subject,service,time,envelope) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING RETURNING id",
            (envelope.id, envelope.type, envelope.source, envelope.subject, service,
             envelope.time, Jsonb(envelope.model_dump(mode="json"))))
        return bool(rows)

    async def record_deploy(self, event, event_id, window_s=1800):
        key = f"{event.service}|{event.track}|{event.version}"
        previous = await self.store._exec(
            "SELECT coalesce(duplicate_of,id) AS id FROM changes "
            "WHERE dedup_key=%s AND at>=%s ORDER BY id DESC LIMIT 1",
            (key, datetime.now(UTC) - timedelta(seconds=window_s)))
        duplicate_of = previous[0]["id"] if previous else None
        await self.store._exec(
            "INSERT INTO changes(event_id,kind,service,track,version,revision,at,"
            "dedup_key,duplicate_of) VALUES(%s,'deploy',%s,%s,%s,%s,%s,%s,%s)",
            (event_id, event.service, event.track, event.version, event.revision,
             event.started_at, key, duplicate_of))
        return duplicate_of is not None
