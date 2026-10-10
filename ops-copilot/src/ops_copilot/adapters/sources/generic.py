import json
from typing import Any

from jsonpath_ng import parse as jp
from pydantic import ValidationError

from ...models import AlertEvent, DeployEvent, Event
from ..base import AdapterError


class GenericSource:
    """Config-driven adapter: `items` (JSONPath) splits a payload, `map` (JSONPath per field)
    fills the event. Missing required fields -> AdapterError naming them (HTTP 422)."""

    def __init__(self, cfg: dict, ctx=None):
        self.name = cfg["name"]
        self.model = {"alert": AlertEvent, "deploy": DeployEvent}[cfg["kind"]]
        self.items = jp(cfg["items"]) if cfg.get("items") else None
        self.map = {k: jp(v) for k, v in cfg["map"].items()}

    def parse(self, headers: dict[str, str], body: bytes) -> list[Event]:
        try:
            doc = json.loads(body)
        except ValueError as e:
            raise AdapterError(f"invalid json: {e}") from e
        items = [m.value for m in self.items.find(doc)] if self.items else [doc]
        events: list[Event] = []
        for item in items:
            data: dict[str, Any] = {"source": self.name, "raw": item}
            for field, path in self.map.items():
                if found := path.find(item):
                    data[field] = found[0].value
            try:
                events.append(self.model.model_validate(data))
            except ValidationError as e:
                missing = [str(err["loc"][0]) for err in e.errors() if err["type"] == "missing"]
                if missing:
                    raise AdapterError(f"missing required field(s): {', '.join(missing)}") from e
                raise AdapterError(str(e)) from e
        return events
