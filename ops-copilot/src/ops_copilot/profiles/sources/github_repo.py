"""Read profiles through GitHub's read-only tree and contents endpoints.

https://docs.github.com/en/rest/git/trees#get-a-tree
https://docs.github.com/en/rest/repos/contents#get-repository-content
"""

from ops_copilot.connectors.github import GitHubConnector
from ops_copilot.profiles.sources.base import ProfileDoc, matches_path


class GitHubRepoSource:
    def __init__(self, cfg: dict, connector: GitHubConnector | None = None):
        self.name = cfg["name"]
        self.repo = cfg["repo"]
        self.branch = cfg.get("branch", "main")
        self.paths = cfg["paths"]
        self.connector = connector or GitHubConnector(cfg)

    async def list_all(self) -> list[ProfileDoc]:
        ref = await self.connector.resolve_ref(self.repo, self.branch)
        if ref is None:
            raise RuntimeError("GitHub profile branch not found")
        paths = await self.connector.list_tree(self.repo, ref)
        docs = []
        for path in sorted(paths):
            if matches_path(path, self.paths):
                content = await self.connector.file_at(self.repo, path, ref)
                if content is None:
                    raise RuntimeError("GitHub profile disappeared at immutable commit")
                docs.append(ProfileDoc(self.name, path, ref, content))
        return docs

    async def read_at(self, path: str, ref: str) -> ProfileDoc | None:
        sha = await self.connector.resolve_ref(self.repo, ref)
        if sha is None:
            return None
        content = await self.connector.file_at(self.repo, path, sha)
        return ProfileDoc(self.name, path, sha, content) if content is not None else None

    async def healthcheck(self) -> tuple[bool, str]:
        return await self.connector.healthcheck()
