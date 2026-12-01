from typing import Protocol

from ..models import AlertEvent, DeployEvent, Event


class AdapterError(ValueError):
    """Payload could not be turned into events (HTTP 422)."""


class SourceAdapter(Protocol):
    name: str

    def parse(self, headers: dict[str, str], body: bytes) -> list[Event]: ...


class IncidentPlatform(Protocol):
    async def record_change(self, e: DeployEvent, event_id: str | None = None) -> None: ...
    async def find_open(self, fingerprint: str) -> str | None: ...
    async def open_or_get(self, a: AlertEvent) -> str: ...
    async def post_note(self, incident_id: str, markdown: str, kind: str = "context",
                        run_id: str | None = None) -> None: ...
    async def resolve(self, incident_id: str, markdown: str) -> None: ...
    async def list_incidents(self, status: str | None = None) -> list[dict]: ...


class Notifier(Protocol):
    async def send(self, title: str, markdown: str, severity: str,
                   notification_id: str | None = None) -> str: ...
