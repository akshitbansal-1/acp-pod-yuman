"""Read-only SQL for the API service. The only write is feedback (via Store.add_feedback).

Cursor pagination: `before` is the id of the last item the client has; the next page starts
strictly after it in the listing order.
"""
from datetime import datetime

from ..db.store import Store

STREAK_STATUSES_DONE = ("pass", "warn", "fail", "error")


def _iso(value):
    return value.isoformat() if isinstance(value, datetime) else value


def _incident(row: dict) -> dict:
    # Same shape as IncidentStore.list_incidents, which local/scenarios/run.py reads.
    return {**{k: v for k, v in row.items() if k != "alert"},
            "source": row["alert"]["source"],
            "opened_at": row["opened_at"].strftime("%Y-%m-%dT%H:%M:%SZ"),
            "resolved_at": (row["resolved_at"].strftime("%Y-%m-%dT%H:%M:%SZ")
                            if row["resolved_at"] else None)}


class Queries:
    def __init__(self, store: Store):
        self.store = store
        self.q = store._exec

    async def ping(self) -> bool:
        return bool(await self.q("SELECT 1 AS ok"))

    # ---- services ------------------------------------------------------------------------
    async def services(self) -> list[dict]:
        return await self.q(
            "SELECT coalesce(p.name, p.path) AS name, p.valid, p.errors, p.source, p.path, p.ref, "
            "p.loaded_at, p.spec->'metadata'->>'owner' AS owner, "
            "d.version AS last_version, d.track AS last_track, d.at AS last_deploy_at, "
            "r.id AS last_run_id, r.status AS last_run_status, "
            "(SELECT count(*) FROM incidents i WHERE i.service=p.name AND i.status='open') "
            "AS open_incidents "
            "FROM profiles p "
            "LEFT JOIN LATERAL (SELECT version, track, at FROM changes c WHERE c.kind='deploy' "
            "AND c.service=p.name AND c.duplicate_of IS NULL ORDER BY c.at DESC LIMIT 1) d ON true "
            "LEFT JOIN LATERAL (SELECT id, status FROM runs WHERE playbook='deploy_verify' "
            "AND service=p.name ORDER BY seq DESC LIMIT 1) r ON true "
            "WHERE p.is_latest AND p.kind='ServiceProfile' ORDER BY 1")

    async def service_profile(self, name: str) -> dict | None:
        rows = await self.q(
            "SELECT * FROM profiles WHERE is_latest AND kind='ServiceProfile' "
            "AND coalesce(name, path)=%s", (name,))
        return rows[0] if rows else None

    async def profile_history(self, source: str, path: str, limit: int = 20) -> list[dict]:
        return await self.q(
            "SELECT id, ref, content_hash, valid, errors, loaded_at, is_latest FROM profiles "
            "WHERE source=%s AND path=%s ORDER BY loaded_at DESC, id DESC LIMIT %s",
            (source, path, limit))

    async def run_summaries(self, service: str, limit: int = 20) -> list[dict]:
        return await self.q(
            "SELECT id, playbook, status, verdict, started_at, finished_at FROM runs "
            "WHERE service=%s ORDER BY seq DESC LIMIT %s", (service, limit))

    # ---- changes and events --------------------------------------------------------------
    async def changes(self, service=None, kind=None, since=None, before=None,
                      limit: int = 50) -> list[dict]:
        sql, args = ("SELECT id, kind, service, track, version, revision, dag_ids, at, "
                     "duplicate_of, event_id FROM changes WHERE true"), []
        for clause, value in (("service=%s", service), ("kind=%s", kind), ("at>=%s", since)):
            if value is not None:
                sql += f" AND {clause}"
                args.append(value)
        if before is not None:
            sql += " AND (at, id) < (SELECT at, id FROM changes WHERE id=%s)"
            args.append(before)
        sql += " ORDER BY at DESC, id DESC LIMIT %s"
        return await self.q(sql, (*args, limit))

    async def events(self, kind=None, service=None, before=None, limit: int = 50) -> list[dict]:
        sql, args = "SELECT id, service, envelope FROM events WHERE true", []
        if kind is not None:
            sql += " AND (type=%s OR type=%s)"
            args.extend((kind, f"ops.{kind}.v1"))
        if service is not None:
            sql += " AND service=%s"
            args.append(service)
        if before is not None:
            sql += " AND seq < (SELECT seq FROM events WHERE id=%s)"
            args.append(before)
        sql += " ORDER BY seq DESC LIMIT %s"
        rows = await self.q(sql, (*args, limit))
        return [{**r["envelope"].get("data", r["envelope"]),
                 "id": r["id"], "service": r["service"]} for r in rows]

    # ---- runs ----------------------------------------------------------------------------
    async def runs(self, playbook=None, service=None, status=None, before=None,
                   limit: int = 50) -> list[dict]:
        sql, args = "SELECT * FROM runs WHERE true", []
        for col, value in (("playbook", playbook), ("service", service), ("status", status)):
            if value is not None:
                sql += f" AND {col}=%s"
                args.append(value)
        if before is not None:
            sql += " AND seq < (SELECT seq FROM runs WHERE id=%s)"
            args.append(before)
        sql += " ORDER BY seq DESC LIMIT %s"
        return [Store._run(r) for r in await self.q(sql, (*args, limit))]

    async def run(self, run_id: str) -> dict | None:
        rows = await self.q("SELECT * FROM runs WHERE id=%s", (run_id,))
        return rows[0] if rows else None

    async def rounds(self, run_id: str) -> list[dict]:
        rows = await self.q("SELECT n, at, status, results FROM verify_rounds WHERE run_id=%s "
                            "ORDER BY n", (run_id,))
        return [{**r, "at": _iso(r["at"])} for r in rows]

    async def run_notes(self, run_id: str) -> list[dict]:
        return await self.q("SELECT id, incident_id, kind, markdown, created_at FROM "
                            "incident_notes WHERE run_id=%s ORDER BY id", (run_id,))

    async def feedback(self, run_id: str) -> list[dict]:
        return await self.q("SELECT rating, comment, created_at FROM feedback WHERE run_id=%s "
                            "ORDER BY id", (run_id,))

    async def pass_streak(self, run: dict) -> int:
        """Consecutive `pass` deploy verifications of the run's service, ending at this run."""
        if run["playbook"] != "deploy_verify" or not run["service"]:
            return 0
        rows = await self.q(
            "SELECT status FROM runs WHERE playbook='deploy_verify' AND service=%s AND seq<=%s "
            "AND status = ANY(%s) ORDER BY seq DESC LIMIT 101",
            (run["service"], run["seq"], list(STREAK_STATUSES_DONE)))
        streak = 0
        for row in rows:
            if row["status"] != "pass":
                break
            streak += 1
        return streak

    # ---- incidents and notifications ------------------------------------------------------
    async def incidents(self, status=None, service=None, before=None,
                        limit: int = 200) -> list[dict]:
        sql, args = "SELECT * FROM incidents WHERE true", []
        for col, value in (("status", status), ("service", service)):
            if value is not None:
                sql += f" AND {col}=%s"
                args.append(value)
        if before is not None:
            sql += " AND (opened_at, id) < (SELECT opened_at, id FROM incidents WHERE id=%s)"
            args.append(before)
        sql += " ORDER BY opened_at DESC, id DESC LIMIT %s"
        return [_incident(r) for r in await self.q(sql, (*args, limit))]

    async def incident(self, incident_id: str) -> dict | None:
        rows = await self.q("SELECT * FROM incidents WHERE id=%s", (incident_id,))
        if not rows:
            return None
        notes = await self.q("SELECT id, kind, run_id, markdown, created_at FROM incident_notes "
                             "WHERE incident_id=%s ORDER BY id", (incident_id,))
        return {**_incident(rows[0]), "alert": rows[0]["alert"], "notes": notes}

    async def open_incident_count(self) -> int:
        return (await self.q("SELECT count(*) AS n FROM incidents WHERE status='open'"))[0]["n"]

    async def notifications(self, before=None, limit: int = 50) -> list[dict]:
        sql, args = ("SELECT id, title, severity, markdown, created_at, delivered_at, "
                     "delivery_error FROM notifications WHERE true"), []
        if before is not None:
            sql += (" AND (created_at, id) < "
                    "(SELECT created_at, id FROM notifications WHERE id=%s)")
            args.append(before)
        sql += " ORDER BY created_at DESC, id DESC LIMIT %s"
        return await self.q(sql, (*args, limit))

    # ---- system --------------------------------------------------------------------------
    async def job_counts(self) -> list[dict]:
        return await self.q("SELECT kind, status, count(*) AS n FROM jobs "
                            "GROUP BY kind, status ORDER BY kind, status")

    async def oldest_due_job_age_s(self) -> float | None:
        rows = await self.q("SELECT extract(epoch FROM now() - min(due_at)) AS age FROM jobs "
                            "WHERE status='queued' AND due_at<=now()")
        age = rows[0]["age"]
        return float(age) if age is not None else None

    async def last_profile_sync(self) -> datetime | None:
        return (await self.q("SELECT max(loaded_at) AS at FROM profiles"))[0]["at"]
