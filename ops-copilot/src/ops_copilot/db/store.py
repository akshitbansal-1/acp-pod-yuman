"""Async PostgreSQL repository for events, runs, and alert state."""

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from psycopg.types.json import Jsonb

from ..models import AlertEvent, Event


class Store:
    def __init__(self, pool, connection=None):
        self.pool = pool
        self._connection = connection

    @asynccontextmanager
    async def connection(self):
        if self._connection is not None:
            yield self._connection
        else:
            async with self.pool.connection() as connection:
                yield connection

    async def _exec(self, sql: str, args: tuple = ()) -> list[dict]:
        async with self.connection() as connection:
            async with connection.cursor() as cursor:
                await cursor.execute(sql, args)
                return await cursor.fetchall() if cursor.description else []

    async def save_event(self, e: Event, service: str | None = None) -> str:
        eid = uuid.uuid4().hex[:12]
        ts = getattr(e, "started_at", None) or getattr(e, "starts_at", None) or datetime.now(UTC)
        svc = service or getattr(e, "service", None)
        await self._exec(
            "INSERT INTO events (id, type, source, subject, service, time, envelope) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (eid, e.kind, getattr(e, "source", ""), getattr(e, "subject", None), svc,
             ts.astimezone(UTC), Jsonb(e.model_dump(mode="json"))),
        )
        return eid

    async def list_events(self, kind: str | None = None, service: str | None = None,
                          limit: int = 50):
        q, args = "SELECT id, service, envelope FROM events WHERE 1=1", []
        if kind:
            q += " AND (type=%s OR type=%s)"
            args.extend((kind, f"ops.{kind}.v1"))
        if service:
            q += " AND service=%s"
            args.append(service)
        q += " ORDER BY seq DESC LIMIT %s"
        args.append(limit)
        rows = await self._exec(q, tuple(args))
        return [{**r["envelope"].get("data", r["envelope"]),
                 "id": r["id"], "service": r["service"]} for r in rows]

    async def recent_deploys(self, hours: int = 6) -> list[dict]:
        cutoff = datetime.now(UTC) - timedelta(hours=hours)
        rows = await self._exec(
            "SELECT e.envelope FROM changes c JOIN events e ON c.event_id=e.id "
            "WHERE c.kind='deploy' AND c.at >= %s ORDER BY c.at DESC", (cutoff,),
        )
        return [r["envelope"].get("data", r["envelope"]) for r in rows]

    async def create_run(self, playbook: str, service: str | None, status: str = "running",
                         data: dict | None = None, trigger_event_id: str | None = None,
                         profile_snapshot: dict | None = None,
                         profile_ref: dict | None = None) -> str:
        rid = uuid.uuid4().hex[:12]
        await self._exec(
            "INSERT INTO runs (id, playbook, service, status, started_at, data, "
            "trigger_event_id, profile_snapshot, profile_ref) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (rid, playbook, service, status, datetime.now(UTC), Jsonb(data or {}),
             trigger_event_id, Jsonb(profile_snapshot) if profile_snapshot is not None else None,
             Jsonb(profile_ref) if profile_ref is not None else None),
        )
        return rid

    async def update_run(self, rid: str, status: str | None = None, data: dict | None = None,
                         finished: bool = False, evidence_seq: int | None = None) -> None:
        fields, args = [], []
        if status:
            fields.append("status=%s")
            args.append(status)
        if data is not None:
            fields.extend(("data=%s", "verdict=%s"))
            args.extend((Jsonb(data), data.get("verdict")))
        if finished:
            fields.append("finished_at=%s")
            args.append(datetime.now(UTC))
        if evidence_seq is not None:
            fields.append("evidence_seq=%s")
            args.append(evidence_seq)
        if fields:
            args.append(rid)
            await self._exec(f"UPDATE runs SET {', '.join(fields)} WHERE id=%s", tuple(args))

    @staticmethod
    def _run(row: dict) -> dict:
        return {key: value.isoformat() if isinstance(value, datetime) else value
                for key, value in row.items() if key != "seq"}

    async def get_run(self, rid: str) -> dict | None:
        rows = await self._exec("SELECT * FROM runs WHERE id=%s", (rid,))
        return self._run(rows[0]) if rows else None

    async def list_runs(self, playbook=None, service=None, status=None,
                        limit: int = 50) -> list[dict]:
        q, args = "SELECT * FROM runs WHERE 1=1", []
        for col, val in (("playbook", playbook), ("service", service), ("status", status)):
            if val:
                q += f" AND {col}=%s"
                args.append(val)
        q += " ORDER BY seq DESC LIMIT %s"
        args.append(limit)
        return [self._run(r) for r in await self._exec(q, tuple(args))]

    async def add_feedback(self, run_id: str, rating: str, comment: str = "") -> None:
        await self._exec("INSERT INTO feedback (run_id, rating, comment, created_at) "
                         "VALUES (%s, %s, %s, %s)", (run_id, rating, comment, datetime.now(UTC)))

    async def record_llm_run(self, run_id: str) -> bool:
        rows = await self._exec(
            "INSERT INTO llm_usage(run_id,created_at) VALUES (%s,%s) "
            "ON CONFLICT(run_id) DO NOTHING RETURNING id", (run_id, datetime.now(UTC)))
        return bool(rows)

    async def llm_runs_today(self) -> int:
        midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        rows = await self._exec("SELECT COUNT(*) AS n FROM llm_usage WHERE created_at >= %s",
                                (midnight,))
        return rows[0]["n"]

    async def dag_alert_emitted_at(self, fingerprint: str) -> datetime | None:
        rows = await self._exec("SELECT emitted_at FROM dag_alerts WHERE fingerprint=%s",
                                (fingerprint,))
        return rows[0]["emitted_at"] if rows else None

    async def dag_alert_save(self, alert: AlertEvent, at: datetime) -> None:
        await self._exec(
            "INSERT INTO dag_alerts (fingerprint, emitted_at, active, payload) "
            "VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (fingerprint) DO UPDATE SET emitted_at=EXCLUDED.emitted_at, "
            "active=EXCLUDED.active, payload=EXCLUDED.payload",
            (alert.fingerprint, at, True, Jsonb(alert.model_dump(mode="json"))),
        )

    async def dag_alerts_active(self) -> list[AlertEvent]:
        rows = await self._exec("SELECT payload FROM dag_alerts WHERE active=true")
        return [AlertEvent.model_validate(r["payload"]) for r in rows]

    async def dag_alert_clear(self, fingerprint: str) -> None:
        await self._exec("UPDATE dag_alerts SET active=false WHERE fingerprint=%s", (fingerprint,))
