from collections.abc import Awaitable, Callable
from typing import Protocol

from pydantic import ValidationError

from ops_copilot.models import AlertEvent, DeployEvent, Envelope, deterministic_id


class CaptureError(ValueError):
    pass


class CapturePluginProtocol(Protocol):
    name: str
    mode: str

    def parse(self, headers: dict[str, str], body: bytes) -> list[Envelope]: ...
    async def run(self, emit: Callable[[Envelope], Awaitable[None]]) -> None: ...
    async def healthcheck(self) -> tuple[bool, str]: ...


class WebhookPlugin:
    mode = "webhook"

    async def run(self, emit: Callable[[Envelope], Awaitable[None]]) -> None:
        pass

    async def healthcheck(self) -> tuple[bool, str]:
        return True, "ok"


def validation_error(error: ValidationError) -> CaptureError:
    details = [
        f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
        for item in error.errors(include_input=False)
    ]
    return CaptureError("; ".join(details))


def envelope(event: DeployEvent | AlertEvent, pluginname: str, natural_key: str) -> Envelope:
    deploy = isinstance(event, DeployEvent)
    return Envelope(
        id=deterministic_id(natural_key),
        source=f"capture/{pluginname}",
        type="ops.deploy.v1" if deploy else "ops.alert.v1",
        subject=event.service if deploy else event.fingerprint,
        time=event.started_at if deploy else event.starts_at,
        data=event.model_dump(mode="json"),
    )


def route(event: Envelope) -> tuple[str, str]:
    if event.type == "ops.deploy.v1":
        return "ops.changes", event.subject
    if event.type == "ops.alert.v1":
        return "ops.alerts", event.subject
    raise CaptureError("unsupported envelope type")
