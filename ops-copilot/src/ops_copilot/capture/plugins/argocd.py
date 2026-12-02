import asyncio
import json
from datetime import UTC, datetime

from pydantic import ValidationError

from ops_copilot.capture.base import CaptureError, WebhookPlugin, envelope, validation_error
from ops_copilot.models import DeployEvent, Envelope


class ArgoCDPlugin(WebhookPlugin):
    def __init__(self, cfg: dict, ctx=None):
        self.name = cfg["name"]
        self.ctx = ctx

    def _version(self, service: str, track: str, images: list[str]) -> str:
        k8s = getattr(self.ctx, "kubernetes", None)
        if k8s:
            try:
                for deployment in k8s.list_all_deployments(
                    f"ops.service={service},track={track}"
                ):
                    if version := (deployment.metadata.labels or {}).get("version"):
                        return version
            except Exception:
                pass
        if images and ":" in images[0]:
            return images[0].rsplit(":", 1)[1]
        return "unknown"

    async def healthcheck(self) -> tuple[bool, str]:
        k8s = getattr(self.ctx, "kubernetes", None)
        if k8s is None:
            return False, "kubernetes unavailable"
        try:
            await asyncio.to_thread(k8s.list_all_deployments, "")
        except Exception:
            return False, "kubernetes unavailable"
        return True, "ok"

    def parse(self, headers: dict[str, str], body: bytes) -> list[Envelope]:
        try:
            b = json.loads(body)
        except (ValueError, UnicodeDecodeError) as e:
            raise CaptureError("invalid json") from e
        if not isinstance(b, dict):
            raise CaptureError("invalid argocd payload")
        service, track = b.get("service"), b.get("track")
        if not service:
            raise CaptureError("missing field service (label ops.service on the Application)")
        if track not in ("master", "pilot"):
            return []
        try:
            event = DeployEvent(
                source=self.name, service=service, track=track,
                version=self._version(service, track, b.get("images") or []),
                revision=b.get("revision"),
                started_at=b.get("finishedAt") or datetime.now(UTC), raw=b,
            )
        except ValidationError as e:
            raise validation_error(e) from e
        key = "|".join(str(b.get(k) or "") for k in ("app", "revision", "finishedAt"))
        return [envelope(event, self.name, key)]
