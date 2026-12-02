import json
from typing import Any

from jsonpath_ng import parse as jp
from pydantic import ValidationError

from ops_copilot.capture.base import CaptureError, WebhookPlugin, envelope, validation_error
from ops_copilot.models import AlertEvent, DeployEvent, Envelope


class GenericPlugin(WebhookPlugin):
    def __init__(self, cfg: dict, ctx=None):
        self.name = cfg["name"]
        self.model = {"alert": AlertEvent, "deploy": DeployEvent}[cfg["kind"]]
        self.items = jp(cfg["items"]) if cfg.get("items") else None
        self.map = {k: jp(v) for k, v in cfg["map"].items()}

    def parse(self, headers: dict[str, str], body: bytes) -> list[Envelope]:
        try:
            doc = json.loads(body)
        except (ValueError, UnicodeDecodeError) as e:
            raise CaptureError("invalid json") from e
        items = [m.value for m in self.items.find(doc)] if self.items else [doc]
        events: list[Envelope] = []
        for item in items:
            data: dict[str, Any] = {"source": self.name, "raw": item}
            for field, path in self.map.items():
                if found := path.find(item):
                    data[field] = found[0].value
            try:
                event = self.model.model_validate(data)
            except ValidationError as e:
                missing = [
                    str(err["loc"][0]) for err in e.errors(include_input=False)
                    if err["type"] == "missing"
                ]
                if missing:
                    raise CaptureError(f"missing required field(s): {', '.join(missing)}") from e
                raise validation_error(e) from e
            raw = json.dumps(item, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            events.append(envelope(event, self.name, self.name + raw))
        return events
