import httpx


class GiteaConnector:
    """Read-only. Fetches commit diffs of the gitops repo."""

    def __init__(self, cfg: dict):
        self.url = cfg["url"].rstrip("/")
        self.repo = cfg.get("repo", "ops/gitops")

    async def commit_diff(self, sha: str) -> str:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(f"{self.url}/{self.repo}/commit/{sha}.diff")
            r.raise_for_status()
            return r.text

    async def healthcheck(self) -> tuple[bool, str]:
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                r = await c.get(f"{self.url}/api/v1/version")
            return r.status_code == 200, f"HTTP {r.status_code}"
        except Exception as e:
            return False, str(e)
