"""Durable claims and fenced result transactions shared by all worker processes."""
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from psycopg.types.json import Jsonb

from .store import Store

BACKOFF_S = (30, 120, 300)


class Jobs:
    def __init__(self, store: Store):
        self.store = store

    async def enqueue(self, kind: str, run_id: str | None = None, payload: dict | None = None,
                      due_at: datetime | None = None, unique_key: str | None = None,
                      max_attempts: int = 3) -> str:
        jid = uuid.uuid4().hex
        rows = await self.store._exec(
            "INSERT INTO jobs(id,kind,run_id,payload,due_at,unique_key,max_attempts) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id",
            (jid, kind, run_id, Jsonb(payload or {}), due_at or datetime.now(UTC),
             unique_key, max_attempts))
        if rows:
            return rows[0]["id"]
        [existing] = await self.store._exec(
            "SELECT id FROM jobs WHERE unique_key=%s", (unique_key,))
        return existing["id"]

    async def claim(self, owner: str, limit: int, lease_s: int = 180) -> list[dict]:
        async with self.store.connection() as conn:
            bound = Store(self.store.pool, conn)
            exhausted = await bound._exec(
                "SELECT * FROM jobs WHERE status='leased' AND lease_until<now() "
                "AND attempts>=max_attempts FOR UPDATE SKIP LOCKED")
            for job in exhausted:
                await Jobs(bound)._fail(job, "Lease expired after maximum attempts")
            await bound._exec(
                "UPDATE jobs SET status='cancelled',lease_owner=NULL,lease_until=NULL "
                "WHERE run_id IN (SELECT id FROM runs WHERE status='superseded') "
                "AND (status='queued' OR (status='leased' AND lease_until<now()))")
            return await bound._exec(
                "UPDATE jobs SET status='leased',lease_owner=%s,"
                "lease_until=now()+%s*interval '1 second',attempts=attempts+1 "
                "WHERE id IN (SELECT candidate.id FROM jobs candidate "
                "LEFT JOIN events ce ON ce.id=(candidate.payload->>'event_id') "
                "WHERE candidate.attempts<candidate.max_attempts AND "
                "((candidate.status='queued' AND candidate.due_at<=now()) OR "
                "(candidate.status='leased' AND candidate.lease_until<now())) "
                "AND (candidate.kind!='triage' OR NOT EXISTS ("
                "SELECT 1 FROM jobs earlier JOIN events ee "
                "ON ee.id=(earlier.payload->>'event_id') "
                "WHERE earlier.kind='triage' AND earlier.status IN ('queued','leased') "
                "AND earlier.payload->'alert'->>'fingerprint'="
                "candidate.payload->'alert'->>'fingerprint' AND ee.seq<ce.seq)) "
                "ORDER BY candidate.due_at FOR UPDATE OF candidate SKIP LOCKED LIMIT %s) "
                "RETURNING *",
                (owner, lease_s, limit))

    async def renew(self, job: dict, owner: str, lease_s: int = 180) -> bool:
        rows = await self.store._exec(
            "UPDATE jobs SET lease_until=now()+%s*interval '1 second' "
            "WHERE id=%s AND status='leased' AND lease_owner=%s AND attempts=%s "
            "AND lease_until>now() RETURNING id",
            (lease_s, job["id"], owner, job["attempts"]))
        return bool(rows)

    @asynccontextmanager
    async def transaction(self, job: dict, owner: str, complete: bool = False):
        """Fence every result write under the live lease and the run's row lock."""
        async with self.store.pool.connection() as conn:
            bound = Store(self.store.pool, conn)
            rows = await bound._exec(
                "SELECT * FROM jobs WHERE id=%s AND status='leased' AND lease_owner=%s "
                "AND attempts=%s AND lease_until>now() FOR UPDATE",
                (job["id"], owner, job["attempts"]))
            if not rows:
                yield None
                return
            current = rows[0]
            if current["run_id"]:
                [run] = await bound._exec(
                    "SELECT status FROM runs WHERE id=%s FOR UPDATE", (current["run_id"],))
                if run["status"] == "superseded":
                    await bound._exec("UPDATE jobs SET status='cancelled',lease_owner=NULL,"
                                      "lease_until=NULL WHERE id=%s", (job["id"],))
                    yield None
                    return
            yield bound
            if complete:
                await bound._exec(
                    "UPDATE jobs SET status='done',lease_owner=NULL,lease_until=NULL "
                    "WHERE id=%s AND status='leased' AND lease_owner=%s AND attempts=%s",
                    (job["id"], owner, job["attempts"]))

    async def mark_done(self, job: dict, owner: str) -> None:
        async with self.transaction(job, owner, complete=True):
            pass

    async def retry(self, job: dict, owner: str, error: str) -> None:
        async with self.transaction(job, owner) as bound:
            if bound is None:
                return
            if job["attempts"] >= job["max_attempts"]:
                await Jobs(bound)._fail(job, error)
            else:
                delay = BACKOFF_S[min(job["attempts"] - 1, len(BACKOFF_S) - 1)]
                await bound._exec(
                    "UPDATE jobs SET status='queued',due_at=now()+%s*interval '1 second',"
                    "lease_owner=NULL,lease_until=NULL,last_error=%s WHERE id=%s",
                    (delay, error, job["id"]))

    async def _fail(self, job: dict, error: str) -> None:
        await self.store._exec(
            "UPDATE jobs SET status='failed',lease_owner=NULL,lease_until=NULL,last_error=%s "
            "WHERE id=%s", (error, job["id"]))
        if job["run_id"]:
            await self.store._exec(
                "UPDATE runs SET status='error',finished_at=now(),data=data || %s "
                "WHERE id=%s AND status!='superseded'",
                (Jsonb({"error": error}), job["run_id"]))

    async def reschedule(self, job: dict, seconds: int, payload: dict) -> None:
        """Reuse the recurring job row so its unique key can never queue a second copy."""
        await self.store._exec(
            "UPDATE jobs SET status='queued',attempts=0,due_at=%s,payload=%s,"
            "lease_owner=NULL,lease_until=NULL WHERE id=%s",
            (datetime.now(UTC) + timedelta(seconds=seconds), Jsonb(payload), job["id"]))
