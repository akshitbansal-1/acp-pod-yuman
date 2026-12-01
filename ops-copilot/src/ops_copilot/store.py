import json
import sqlite3
import threading
import uuid
from datetime import UTC, datetime, timedelta

from .models import AlertEvent, Event

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY, kind TEXT, source TEXT, service TEXT, ts TEXT, payload TEXT);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, playbook TEXT, service TEXT, status TEXT,
  started_at TEXT, finished_at TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS feedback (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, rating TEXT, comment TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS llm_usage (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS dag_alerts (
  fingerprint TEXT PRIMARY KEY, emitted_at TEXT, active INTEGER, payload TEXT);
"""


def now() -> str:
    return datetime.now(UTC).isoformat()


class Store:
    """SQLite, WAL, one shared connection guarded by a lock (single writer)."""

    def __init__(self, path: str):
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(SCHEMA)

    def _exec(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            rows = self._db.execute(sql, args).fetchall()
            self._db.commit()
            return rows

    # events
    def save_event(self, e: Event, service: str | None = None) -> str:
        eid = uuid.uuid4().hex[:12]
        ts = getattr(e, "started_at", None) or getattr(e, "starts_at", None) or datetime.now(UTC)
        ts = ts.astimezone(UTC).isoformat()
        svc = service or getattr(e, "service", None)
        self._exec("INSERT INTO events VALUES (?,?,?,?,?,?)",
                   (eid, e.kind, getattr(e, "source", ""), svc, ts, e.model_dump_json()))
        return eid

    def list_events(self, kind: str | None = None, service: str | None = None, limit: int = 50):
        q, a = "SELECT * FROM events WHERE 1=1", []
        if kind:
            q += " AND kind=?"
            a.append(kind)
        if service:
            q += " AND service=?"
            a.append(service)
        q += " ORDER BY rowid DESC LIMIT ?"
        a.append(limit)
        return [{"id": r["id"], "service": r["service"], **json.loads(r["payload"])}
                for r in self._exec(q, tuple(a))]

    def recent_deploys(self, hours: int = 6) -> list[dict]:
        cutoff = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
        rows = self._exec("SELECT payload FROM events WHERE kind='deploy' AND ts>=? "
                          "ORDER BY rowid DESC", (cutoff,))
        return [json.loads(r["payload"]) for r in rows]

    # runs
    def create_run(self, playbook: str, service: str | None, status: str = "running",
                   data: dict | None = None) -> str:
        rid = uuid.uuid4().hex[:12]
        self._exec("INSERT INTO runs VALUES (?,?,?,?,?,?,?)",
                   (rid, playbook, service, status, now(), None, json.dumps(data or {})))
        return rid

    def update_run(self, rid: str, status: str | None = None, data: dict | None = None,
                   finished: bool = False) -> None:
        if status:
            self._exec("UPDATE runs SET status=? WHERE id=?", (status, rid))
        if data is not None:
            self._exec("UPDATE runs SET data=? WHERE id=?", (json.dumps(data), rid))
        if finished:
            self._exec("UPDATE runs SET finished_at=? WHERE id=?", (now(), rid))

    def fail_stale_runs(self) -> int:
        """Runs still `running` at startup belong to a previous process."""
        n = len(self._exec("SELECT id FROM runs WHERE status='running'"))
        self._exec("UPDATE runs SET status='error', finished_at=? WHERE status='running'",
                   (now(),))
        return n

    @staticmethod
    def _run(r: sqlite3.Row) -> dict:
        return {**dict(r), "data": json.loads(r["data"])}

    def get_run(self, rid: str) -> dict | None:
        rows = self._exec("SELECT * FROM runs WHERE id=?", (rid,))
        return self._run(rows[0]) if rows else None

    def list_runs(self, playbook=None, service=None, status=None, limit: int = 50) -> list[dict]:
        q, a = "SELECT * FROM runs WHERE 1=1", []
        for col, val in (("playbook", playbook), ("service", service), ("status", status)):
            if val:
                q += f" AND {col}=?"
                a.append(val)
        q += " ORDER BY rowid DESC LIMIT ?"
        a.append(limit)
        return [self._run(r) for r in self._exec(q, tuple(a))]

    # feedback
    def add_feedback(self, run_id: str, rating: str, comment: str = "") -> None:
        self._exec("INSERT INTO feedback (run_id,rating,comment,ts) VALUES (?,?,?,?)",
                   (run_id, rating, comment, now()))

    # llm usage (daily cap)
    def record_llm_run(self, run_id: str) -> None:
        self._exec("INSERT INTO llm_usage (run_id,ts) VALUES (?,?)", (run_id, now()))

    def llm_runs_today(self) -> int:
        midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        rows = self._exec("SELECT COUNT(*) AS n FROM llm_usage WHERE ts>=?",
                          (midnight.isoformat(),))
        return rows[0]["n"]

    # DAG watch: alerts emitted by watch_dags (dedup window and auto-resolve)
    def dag_alert_emitted_at(self, fingerprint: str) -> datetime | None:
        rows = self._exec("SELECT emitted_at FROM dag_alerts WHERE fingerprint=?", (fingerprint,))
        return datetime.fromisoformat(rows[0]["emitted_at"]) if rows else None

    def dag_alert_save(self, alert: AlertEvent, at: datetime) -> None:
        self._exec("INSERT OR REPLACE INTO dag_alerts VALUES (?,?,?,?)",
                   (alert.fingerprint, at.isoformat(), 1, alert.model_dump_json()))

    def dag_alerts_active(self) -> list[AlertEvent]:
        rows = self._exec("SELECT payload FROM dag_alerts WHERE active=1")
        return [AlertEvent.model_validate_json(r["payload"]) for r in rows]

    def dag_alert_clear(self, fingerprint: str) -> None:
        self._exec("UPDATE dag_alerts SET active=0 WHERE fingerprint=?", (fingerprint,))
