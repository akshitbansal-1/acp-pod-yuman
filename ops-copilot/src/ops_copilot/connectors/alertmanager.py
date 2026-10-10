import httpx


class AlertmanagerConnector:
    def __init__(self, cfg: dict):
        self.url = cfg["url"].rstrip("/")

    async def active_alerts(self) -> list[dict]:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(f"{self.url}/api/v2/alerts",
                            params={"active": "true", "silenced": "false", "inhibited": "false"})
            r.raise_for_status()
            return r.json()

    async def healthcheck(self) -> tuple[bool, str]:
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                r = await c.get(f"{self.url}/-/ready")
            return r.status_code == 200, f"HTTP {r.status_code}"
        except Exception as e:
            return False, str(e)
