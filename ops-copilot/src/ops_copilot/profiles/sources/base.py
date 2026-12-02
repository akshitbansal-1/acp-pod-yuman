from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Protocol


@dataclass(frozen=True)
class ProfileDoc:
    source: str
    path: str
    ref: str
    content: str


class ProfileSource(Protocol):
    name: str

    async def list_all(self) -> list[ProfileDoc]: ...
    async def read_at(self, path: str, ref: str) -> ProfileDoc | None: ...
    async def healthcheck(self) -> tuple[bool, str]: ...


def matches_path(path: str, patterns: list[str]) -> bool:
    def match(parts: list[str], pattern: list[str]) -> bool:
        if not pattern:
            return not parts
        if pattern[0] == "**":
            return match(parts, pattern[1:]) or bool(parts and match(parts[1:], pattern))
        return bool(parts and fnmatchcase(parts[0], pattern[0]) and match(parts[1:], pattern[1:]))

    return any(match(path.split("/"), pattern.split("/")) for pattern in patterns)
