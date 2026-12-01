import json
import threading
from datetime import UTC, datetime
from pathlib import Path


class FileIncidents:
    """Render Postgres incident and change records into the existing local files."""

    def __init__(self, cfg: dict):
        self.dir = Path(cfg["dir"])
        self.changes = self.dir.parent / "changes" / "changes.jsonl"
        self._lock = threading.Lock()


    def mirror(self, incident: dict, notes: list[dict]) -> None:
        def timestamp(value):
            if value is None:
                return None
            if isinstance(value, str):
                value = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

        opened = timestamp(incident["opened_at"])
        meta = {key: incident[key] for key in
                ("id", "fingerprint", "name", "severity", "service", "status")}
        meta.update(opened_at=opened, resolved_at=timestamp(incident["resolved_at"]),
                    source=incident["alert"]["source"])
        content = (f"# {meta['id']} · {meta['name']}\n\n- severity: {meta['severity']}\n"
                   f"- service: {meta['service']}\n- opened: {opened}\n"
                   f"- source: {meta['source']}\n")
        for note in notes:
            heading = "Resolved" if note["kind"] == "resolve" else "Note"
            content += f"\n## {heading} · {timestamp(note['created_at'])}\n\n{note['markdown']}\n"
        with self._lock:
            directory = self.dir / meta["id"]
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "incident.json").write_text(json.dumps(meta, indent=2))
            (directory / "incident.md").write_text(content)

    def mirror_changes(self, events: list[dict]) -> None:
        lines = []
        for event in events:
            started_at = event["started_at"]
            if isinstance(started_at, str):
                started_at = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
            started_at = started_at.isoformat()
            lines.append(json.dumps({
                "service": event["service"], "track": event["track"],
                "version": event["version"], "revision": event["revision"],
                "source": event["source"], "started_at": started_at,
            }) + "\n")
        with self._lock:
            self.changes.parent.mkdir(parents=True, exist_ok=True)
            self.changes.write_text("".join(lines))
