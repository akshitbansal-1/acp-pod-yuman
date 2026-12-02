"""Read-only GitHub profile access; credentials stay in Authorization headers.

https://docs.github.com/en/rest/commits/commits#get-a-commit
https://docs.github.com/en/rest/git/trees#get-a-tree
https://docs.github.com/en/rest/repos/contents#get-repository-content
"""

import base64
import logging
import os
from urllib.parse import quote

import httpx

log = logging.getLogger(__name__)


class GitHubConnector:
    def __init__(self, cfg: dict):
        self.url = cfg.get("url", "https://api.github.com").rstrip("/")
        url = httpx.URL(self.url)
        if url.username or url.password or url.query:
            raise ValueError("GitHub API URL must not contain credentials or query parameters")
        self._token = os.getenv("GITHUB_TOKEN", "")

    async def _get(self, path: str, params: dict | None = None) -> dict | None:
        headers = {"Accept": "application/vnd.github+json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        try:
            async with httpx.AsyncClient(timeout=10, headers=headers) as client:
                response = await client.get(self.url + path, params=params)
            remaining = response.headers.get("x-ratelimit-remaining")
            if remaining is not None and remaining.isdigit():
                log.info("GitHub rate limit remaining=%s", remaining)
            if response.status_code == 404:
                return None
            if response.status_code != 200:
                raise RuntimeError(f"GitHub read failed: HTTP {response.status_code}")
            return response.json()
        except (httpx.HTTPError, ValueError):
            # Neither transport exceptions nor response text are safe to log.
            raise RuntimeError("GitHub read failed") from None

    async def resolve_ref(self, repo: str, ref: str) -> str | None:
        data = await self._get(f"/repos/{quote(repo, safe='/')}/commits/{quote(ref, safe='')}")
        return data["sha"] if data is not None else None

    async def list_tree(self, repo: str, ref: str) -> list[str]:
        root = f"/repos/{quote(repo, safe='/')}/git/trees/"
        data = await self._get(root + quote(ref, safe=""), {"recursive": "1"})
        if data is None:
            raise RuntimeError("GitHub profile tree not found")
        if not data.get("truncated"):
            return [entry["path"] for entry in data["tree"] if entry["type"] == "blob"]
        # GitHub truncates large recursive trees; walk complete subtrees instead.
        paths = []
        pending = [(ref, "")]
        while pending:
            sha, prefix = pending.pop()
            tree = await self._get(root + quote(sha, safe=""))
            if tree is None or tree.get("truncated"):
                raise RuntimeError("GitHub profile tree incomplete")
            for entry in tree["tree"]:
                path = prefix + entry["path"]
                if entry["type"] == "tree":
                    pending.append((entry["sha"], path + "/"))
                elif entry["type"] == "blob":
                    paths.append(path)
        return paths

    async def file_at(self, repo: str, path: str, ref: str) -> str | None:
        data = await self._get(
            f"/repos/{quote(repo, safe='/')}/contents/{quote(path, safe='/')}", {"ref": ref})
        if data is None:
            return None
        if not isinstance(data, dict) or data.get("encoding") != "base64":
            raise RuntimeError("GitHub profile content is not a supported file")
        try:
            return base64.b64decode(data["content"]).decode("utf-8")
        except (ValueError, UnicodeError):
            raise RuntimeError("GitHub profile content is not UTF-8") from None

    async def healthcheck(self) -> tuple[bool, str]:
        try:
            data = await self._get("/rate_limit")
            if data is None:
                return False, "GitHub API not found"
            return True, "GitHub API reachable"
        except RuntimeError as exc:
            return False, str(exc)
