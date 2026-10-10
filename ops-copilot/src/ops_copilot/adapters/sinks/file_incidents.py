import json
import threading
from datetime import UTC, datetime
from pathlib import Path

from ...models import AlertEvent, DeployEvent


def _ts() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class FileIncidents:
    """Local stand-in for an incident platform: one folder per incident."""

    def __init__(self, cfg: dict):
        self.dir = Path(cfg["dir"])
        self.changes = self.dir.parent / "changes" / "changes.jsonl"
        self._lock = threading.Lock()

    def record_change(self, e: DeployEvent) -> None:
        with self._lock:
            self.changes.parent.mkdir(parents=True, exist_ok=True)
            with open(self.changes, "a") as f:
                f.write(json.dumps({
                    "service": e.service, "track": e.track, "version": e.version,
                    "revision": e.revision, "source": e.source,
                    "started_at": e.started_at.isoformat()}) + "\n")

    def _load(self) -> list[dict]:
        out = []
        for p in sorted(self.dir.glob("INC-*/incident.json")):
            out.append(json.loads(p.read_text()))
        return out

    def find_open(self, fingerprint: str) -> str | None:
        with self._lock:
            for i in self._load():
                if i["fingerprint"] == fingerprint and i["status"] == "open":
                    return i["id"]
        return None

    def open_or_get(self, a: AlertEvent) -> str:
        with self._lock:
            for i in self._load():
                if i["fingerprint"] == a.fingerprint and i["status"] == "open":
                    return i["id"]
            self.dir.mkdir(parents=True, exist_ok=True)
            n = len(list(self.dir.glob("INC-*"))) + 1
            iid = f"INC-{n:04d}"
            d = self.dir / iid
            d.mkdir()
            meta = {"id": iid, "fingerprint": a.fingerprint, "name": a.name,
                    "severity": a.severity, "service": a.service, "status": "open",
                    "opened_at": _ts(), "resolved_at": None, "source": a.source}
            self._write_meta(d, meta)
            (d / "incident.md").write_text(
                f"# {iid} · {a.name}\n\n- severity: {a.severity}\n- service: {a.service}\n"
                f"- opened: {meta['opened_at']}\n- source: {a.source}\n")
            return iid

    @staticmethod
    def _write_meta(d: Path, meta: dict) -> None:
        (d / "incident.json").write_text(json.dumps(meta, indent=2))

    def post_note(self, incident_id: str, markdown: str) -> None:
        with self._lock, open(self.dir / incident_id / "incident.md", "a") as f:
            f.write(f"\n## Note · {_ts()}\n\n{markdown}\n")

    def resolve(self, incident_id: str, markdown: str) -> None:
        with self._lock:
            d = self.dir / incident_id
            meta = json.loads((d / "incident.json").read_text())
            meta.update(status="resolved", resolved_at=_ts())
            self._write_meta(d, meta)
            with open(d / "incident.md", "a") as f:
                f.write(f"\n## Resolved · {_ts()}\n\n{markdown}\n")

    def list_incidents(self, status: str | None = None) -> list[dict]:
        with self._lock:
            items = self._load()
        items = [i for i in items if not status or i["status"] == status]
        return list(reversed(items))
