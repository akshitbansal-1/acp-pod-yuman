import json
from datetime import UTC, datetime

from pydantic import ValidationError

from ...models import DeployEvent, Event
from ..base import AdapterError

TYPE_PREFIX = "dev.cdevents.service.deployed"


class CDEventsSource:
    """CDEvents service.deployed; the spec version suffix is ignored.

    service/track/version come from `customData` (CDEvents has no pilot/master notion)."""

    def __init__(self, cfg: dict, ctx):
        self.name = cfg["name"]

    def parse(self, headers: dict[str, str], body: bytes) -> list[Event]:
        try:
            doc = json.loads(body)
            ctx = doc["context"]
        except (ValueError, KeyError, TypeError) as e:
            raise AdapterError(f"invalid cdevent: {e}") from e
        if not str(ctx.get("type", "")).startswith(TYPE_PREFIX):
            return []
        cd = doc.get("customData") or {}
        try:
            return [DeployEvent(
                source=self.name, service=cd["service"], track=cd["track"],
                version=cd["version"], revision=cd.get("revision"),
                started_at=ctx.get("timestamp") or datetime.now(UTC), raw=doc)]
        except KeyError as e:
            raise AdapterError(f"missing customData field {e}") from e
        except ValidationError as e:
            raise AdapterError(str(e)) from e
