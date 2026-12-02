"""Read-only Gitea diffs and profile files.

https://docs.gitea.com/api/1.27/operations/repo-get-single-commit/
https://docs.gitea.com/api/1.27/operations/get-tree/
https://docs.gitea.com/api/1.27/operations/repo-get-contents/
"""

import base64
from urllib.parse import quote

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

    async def _get(self, path: str, params: dict | None = None) -> dict | None:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(f"{self.url}/api/v1{path}", params=params)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()

    async def resolve_ref(self, repo: str, ref: str) -> str | None:
        data = await self._get(f"/repos/{quote(repo, safe='/')}/git/commits/{quote(ref, safe='')}")
        return data["sha"] if data is not None else None

    async def list_tree(self, repo: str, ref: str) -> list[str]:
        paths = []
        page = 1
        while True:
            data = await self._get(
                f"/repos/{quote(repo, safe='/')}/git/trees/{quote(ref, safe='')}",
                {"recursive": "true", "page": page, "per_page": 1000})
            if data is None:
                raise RuntimeError("Gitea profile tree not found")
            paths.extend(entry["path"] for entry in data["tree"] if entry["type"] == "blob")
            if not data.get("truncated"):
                return paths
            page += 1

    async def file_at(self, repo: str, path: str, ref: str) -> str | None:
        data = await self._get(
            f"/repos/{quote(repo, safe='/')}/contents/{quote(path, safe='/')}", {"ref": ref})
        if data is None:
            return None
        if not isinstance(data, dict) or data.get("encoding") != "base64":
            raise RuntimeError("Gitea profile content is not a supported file")
        return base64.b64decode(data["content"]).decode("utf-8")

    async def healthcheck(self) -> tuple[bool, str]:
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                r = await c.get(f"{self.url}/api/v1/version")
            return r.status_code == 200, f"HTTP {r.status_code}"
        except Exception as e:
            return False, str(e)
