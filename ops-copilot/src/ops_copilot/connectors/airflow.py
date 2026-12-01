import os
from datetime import datetime

import httpx

FIELDS = ("dag_id", "task_id", "state", "queued_when", "start_date", "end_date", "duration",
          "pool", "queue")
PAGE = 1000
MAX_PAGES = 5


def parse_ts(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


class AirflowConnector:
    """Read-only. Airflow 2.x REST API v1 with basic auth (user/password from env)."""

    def __init__(self, cfg: dict):
        self.url = cfg["url"].rstrip("/")
        self.auth = (os.environ.get(cfg.get("user_env", "AIRFLOW_USER"), ""),
                     os.environ.get(cfg.get("password_env", "AIRFLOW_PASSWORD"), ""))

    async def task_instances(self, state: list[str] | None = None, **filters) -> list[dict]:
        """Task instances of all DAGs. filters are body fields of the list endpoint, e.g.
        end_date_gte, start_date_gte, dag_ids, task_ids, pool. Datetimes may be passed as
        datetime objects."""
        body = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in filters.items()}
        if state:
            body["state"] = state
        out: list[dict] = []
        async with httpx.AsyncClient(timeout=15, auth=self.auth) as c:
            for page in range(MAX_PAGES):
                r = await c.post(f"{self.url}/api/v1/dags/~/dagRuns/~/taskInstances/list",
                                 json={**body, "page_limit": PAGE, "page_offset": page * PAGE})
                r.raise_for_status()
                data = r.json()
                out += [{k: ti.get(k) for k in FIELDS} for ti in data["task_instances"]]
                if len(out) >= data["total_entries"]:
                    break
        return out

    async def healthcheck(self) -> tuple[bool, str]:
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                r = await c.get(f"{self.url}/health")
            h = r.json()
            ok = r.status_code == 200 and h["scheduler"]["status"] == "healthy" \
                and h["metadatabase"]["status"] == "healthy"
            return ok, f"scheduler {h['scheduler']['status']}, db {h['metadatabase']['status']}"
        except Exception as e:
            return False, str(e)
