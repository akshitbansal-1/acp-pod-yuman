import json
import threading
from datetime import UTC, datetime
from pathlib import Path


class FileNotifier:
    def __init__(self, cfg: dict):
        self.dir = Path(cfg["dir"])
        self._lock = threading.Lock()

    def send(self, title: str, markdown: str, severity: str) -> None:
        now = datetime.now(UTC)
        ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        header = f"## {ts} · {severity.upper()} · {title}"
        with self._lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            with open(self.dir / f"{now:%Y-%m-%d}.md", "a") as f:
                f.write(f"{header}\n\n{markdown}\n\n")
            with open(self.dir / "notifications.jsonl", "a") as f:
                f.write(json.dumps({"ts": ts, "severity": severity, "title": title,
                                    "markdown": markdown}) + "\n")
