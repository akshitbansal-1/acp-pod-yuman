"""Incident source of truth; file output is rendered only after the commit."""
import asyncio

from psycopg.types.json import Jsonb

from ..models import AlertEvent, DeployEvent
from .store import Store


class IncidentStore:
    def __init__(self, store: Store, mirror=None):
        self.store, self.adapter = store, mirror

    async def find_open(self, fingerprint: str) -> str | None:
        rows = await self.store._exec(
            "SELECT id FROM incidents WHERE fingerprint=%s AND status='open'", (fingerprint,))
        return rows[0]["id"] if rows else None

    async def open_or_get(self, alert: AlertEvent) -> str:
        [sequence] = await self.store._exec("SELECT nextval('incident_seq') AS n")
        iid = f"INC-{sequence['n']:04d}"
        [row] = await self.store._exec(
            "INSERT INTO incidents(id,name,fingerprint,severity,service,alert) "
            "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(fingerprint) WHERE status='open' "
            "DO UPDATE SET fingerprint=EXCLUDED.fingerprint RETURNING id",
            (iid, alert.name, alert.fingerprint, alert.severity, alert.service,
             Jsonb(alert.model_dump(mode="json"))),
        )
        await self._after_commit(row["id"])
        return row["id"]

    async def post_note(self, incident_id: str, markdown: str, kind: str = "context",
                        run_id: str | None = None) -> None:
        await self.store._exec(
            "INSERT INTO incident_notes(incident_id,kind,run_id,markdown) VALUES (%s,%s,%s,%s) "
            "ON CONFLICT(incident_id,kind,run_id) WHERE run_id IS NOT NULL DO NOTHING",
            (incident_id, kind, run_id, markdown),
        )
        await self._after_commit(incident_id)

    async def resolve(self, incident_id: str, markdown: str) -> None:
        async with self.store.connection() as conn:
            bound = Store(self.store.pool, conn)
            rows = await bound._exec(
                "UPDATE incidents SET status='resolved',resolved_at=now() "
                "WHERE id=%s AND status='open' RETURNING id", (incident_id,))
            if rows:
                await IncidentStore(bound).post_note(incident_id, markdown, "resolve")
        await self._after_commit(incident_id)

    async def list_incidents(self, status: str | None = None) -> list[dict]:
        rows = await self.store._exec(
            "SELECT * FROM incidents" + (" WHERE status=%s" if status else "") +
            " ORDER BY opened_at DESC,id DESC", (status,) if status else ())
        return [{**{key: value for key, value in row.items() if key != "alert"},
                 "source": row["alert"]["source"],
                 "opened_at": row["opened_at"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "resolved_at": (row["resolved_at"].strftime("%Y-%m-%dT%H:%M:%SZ")
                                 if row["resolved_at"] else None)} for row in rows]

    async def record_change(self, event: DeployEvent, event_id: str | None = None) -> None:
        async with self.store.connection() as conn:
            bound = Store(self.store.pool, conn)
            eid = event_id or await bound.save_event(event)
            await bound._exec(
                "INSERT INTO changes(event_id,kind,service,track,version,revision,at) "
                "VALUES (%s,'deploy',%s,%s,%s,%s,%s) "
                "ON CONFLICT(event_id) WHERE event_id IS NOT NULL DO NOTHING",
                (eid, event.service, event.track, event.version, event.revision, event.started_at))
        if self.store._connection is None:
            await self.mirror_changes()

    async def _after_commit(self, incident_id: str) -> None:
        if self.store._connection is None:
            await self.mirror(incident_id)

    async def mirror(self, incident_id: str) -> None:
        if self.adapter is None:
            return
        async with self.store.pool.connection() as conn:
            # Serialize read+render across workers so an older snapshot cannot win last.
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                               ("incident:" + incident_id,))
            bound = Store(self.store.pool, conn)
            [incident] = await bound._exec("SELECT * FROM incidents WHERE id=%s", (incident_id,))
            notes = await bound._exec(
                "SELECT * FROM incident_notes WHERE incident_id=%s ORDER BY id", (incident_id,))
            await asyncio.to_thread(self.adapter.mirror, incident, notes)

    async def mirror_changes(self) -> None:
        if self.adapter is None:
            return
        async with self.store.pool.connection() as conn:
            await conn.execute("SELECT pg_advisory_xact_lock(682741902)")
            rows = await Store(self.store.pool, conn)._exec(
                "SELECT e.envelope FROM changes c JOIN events e ON c.event_id=e.id ORDER BY c.id")
            await asyncio.to_thread(self.adapter.mirror_changes,
                                    [r["envelope"].get("data", r["envelope"]) for r in rows])
