import httpx


class PrometheusConnector:
    def __init__(self, cfg: dict):
        self.url = cfg["url"].rstrip("/")

    async def _get(self, path: str, params: dict | None = None) -> dict:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(f"{self.url}{path}", params=params)
            r.raise_for_status()
            return r.json()

    async def query(self, promql: str) -> list[dict]:
        """Instant query; returns Prometheus result vector."""
        body = await self._get("/api/v1/query", {"query": promql})
        if body.get("status") != "success":
            raise RuntimeError(f"prometheus query failed: {body}")
        return body["data"]["result"]

    async def query_range(self, promql: str, start: float, end: float, step: int) -> list[dict]:
        body = await self._get("/api/v1/query_range",
                               {"query": promql, "start": start, "end": end, "step": step})
        if body.get("status") != "success":
            raise RuntimeError(f"prometheus query failed: {body}")
        return body["data"]["result"]

    async def healthcheck(self) -> tuple[bool, str]:
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                r = await c.get(f"{self.url}/-/ready")
            return r.status_code == 200, f"HTTP {r.status_code}"
        except Exception as e:
            return False, str(e)
