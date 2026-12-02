import json
from datetime import UTC, datetime

from pydantic import ValidationError

from ops_copilot.capture.base import CaptureError, WebhookPlugin, envelope, validation_error
from ops_copilot.models import DeployEvent, Envelope

TYPE_PREFIX = "dev.cdevents.service.deployed"


class CDEventsPlugin(WebhookPlugin):
    def __init__(self, cfg: dict, ctx=None):
        self.name = cfg["name"]

    def parse(self, headers: dict[str, str], body: bytes) -> list[Envelope]:
        try:
            doc = json.loads(body)
            ctx = doc["context"]
        except (ValueError, KeyError, TypeError, UnicodeDecodeError) as e:
            raise CaptureError("invalid cdevent") from e
        if not isinstance(ctx, dict):
            raise CaptureError("invalid cdevent context")
        if not str(ctx.get("type", "")).startswith(TYPE_PREFIX):
            return []
        if not ctx.get("id"):
            raise CaptureError("missing context field id")
        cd = doc.get("customData") or {}
        if not isinstance(cd, dict):
            raise CaptureError("invalid customData")
        try:
            event = DeployEvent(
                source=self.name, service=cd["service"], track=cd["track"],
                version=cd["version"], revision=cd.get("revision"),
                started_at=ctx.get("timestamp") or datetime.now(UTC), raw=doc,
            )
        except KeyError as e:
            raise CaptureError(f"missing customData field {e.args[0]}") from e
        except ValidationError as e:
            raise validation_error(e) from e
        return [envelope(event, self.name, str(ctx["id"]))]
