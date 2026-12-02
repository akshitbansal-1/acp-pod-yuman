import json
from datetime import UTC, datetime

from pydantic import ValidationError

from ops_copilot.capture.base import CaptureError, WebhookPlugin, envelope, validation_error
from ops_copilot.models import AlertEvent, Envelope

SEVERITIES = {"critical", "warning", "info"}


class AlertmanagerPlugin(WebhookPlugin):
    def __init__(self, cfg: dict, ctx=None):
        self.name = cfg["name"]

    def parse(self, headers: dict[str, str], body: bytes) -> list[Envelope]:
        try:
            alerts = json.loads(body)["alerts"]
        except (ValueError, KeyError, TypeError, UnicodeDecodeError) as e:
            raise CaptureError("invalid alertmanager payload") from e
        if not isinstance(alerts, list):
            raise CaptureError("invalid alertmanager alerts")
        events: list[Envelope] = []
        for a in alerts:
            if not isinstance(a, dict) or not isinstance(a.get("labels", {}), dict):
                raise CaptureError("invalid alertmanager alert")
            labels = a.get("labels", {})
            sev = labels.get("severity", "warning")
            try:
                event = AlertEvent(
                    source=self.name, status=a["status"], name=labels["alertname"],
                    severity=sev if isinstance(sev, str) and sev in SEVERITIES else "warning",
                    service=labels.get("service"), labels=labels,
                    annotations=a.get("annotations", {}), fingerprint=a["fingerprint"],
                    starts_at=a.get("startsAt") or datetime.now(UTC), raw=a,
                )
            except KeyError as e:
                raise CaptureError(f"missing field {e.args[0]}") from e
            except ValidationError as e:
                raise validation_error(e) from e
            key = "|".join(str(a.get(k) or "") for k in ("fingerprint", "status", "startsAt"))
            events.append(envelope(event, self.name, key))
        return events
