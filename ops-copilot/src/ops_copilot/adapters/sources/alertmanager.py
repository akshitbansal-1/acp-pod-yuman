import json
from datetime import UTC, datetime

from pydantic import ValidationError

from ...models import AlertEvent, Event
from ..base import AdapterError

SEVERITIES = {"critical", "warning", "info"}


class AlertmanagerSource:
    """Alertmanager webhook v4 payload: {"alerts": [{status, labels, annotations, ...}]}."""

    def __init__(self, cfg: dict, ctx):
        self.name = cfg["name"]

    def parse(self, headers: dict[str, str], body: bytes) -> list[Event]:
        try:
            alerts = json.loads(body)["alerts"]
        except (ValueError, KeyError, TypeError) as e:
            raise AdapterError(f"invalid alertmanager payload: {e}") from e
        events: list[Event] = []
        for a in alerts:
            labels = a.get("labels", {})
            sev = labels.get("severity", "warning")
            try:
                events.append(AlertEvent(
                    source=self.name,
                    status=a["status"],
                    name=labels["alertname"],
                    severity=sev if sev in SEVERITIES else "warning",
                    service=labels.get("service"),
                    labels=labels,
                    annotations=a.get("annotations", {}),
                    fingerprint=a["fingerprint"],
                    starts_at=a.get("startsAt") or datetime.now(UTC),
                    raw=a))
            except KeyError as e:
                raise AdapterError(f"missing field {e}") from e
            except ValidationError as e:
                raise AdapterError(str(e)) from e
        return events
