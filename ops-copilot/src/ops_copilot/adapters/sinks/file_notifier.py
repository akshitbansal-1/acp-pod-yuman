import json
import threading
from datetime import UTC, datetime
from pathlib import Path


class FileNotifier:
    def __init__(self, cfg: dict):
        self.dir = Path(cfg["dir"])
        self._lock = threading.Lock()


    def mirror(self, rows: list[dict]) -> None:
        daily = {}
        records = []
        for row in rows:
            created = row["created_at"]
            if isinstance(created, str):
                created = datetime.fromisoformat(created.replace("Z", "+00:00"))
            created = created.astimezone(UTC)
            ts = created.strftime("%Y-%m-%dT%H:%M:%SZ")
            severity, title, markdown = row["severity"], row["title"], row["markdown"]
            day = created.strftime("%Y-%m-%d")
            daily.setdefault(day, []).append(
                f"## {ts} · {severity.upper()} · {title}\n\n{markdown}\n\n")
            records.append(json.dumps({"ts": ts, "severity": severity, "title": title,
                                       "markdown": markdown}) + "\n")
        with self._lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            (self.dir / "notifications.jsonl").write_text("".join(records))
            for day, entries in daily.items():
                (self.dir / f"{day}.md").write_text("".join(entries))
