import json
import logging
from datetime import UTC, datetime

from pydantic import ValidationError

from ...models import DeployEvent, Event
from ..base import AdapterError

log = logging.getLogger(__name__)


class ArgoCDSource:
    """Body comes from the ArgoCD notifications template (app, service, track, revision, ...).

    version = `version` label on that track's Deployment (via the kubernetes connector),
    falling back to the image tag."""

    def __init__(self, cfg: dict, ctx):
        self.name = cfg["name"]
        self.ctx = ctx

    def _version(self, service: str, track: str, images: list[str]) -> str:
        svc = self.ctx.config.services.get(service)
        k8s = self.ctx.connectors.get("kubernetes")
        if svc and k8s:
            m = svc["match"]
            try:
                for d in k8s.list_deployments(m["namespace"], f"app={m['app']},track={track}"):
                    if v := (d.metadata.labels or {}).get("version"):
                        return v
            except Exception:
                log.exception("version lookup via kubernetes failed; using image tag")
        if images and ":" in images[0]:
            return images[0].rsplit(":", 1)[1]
        return "unknown"

    def parse(self, headers: dict[str, str], body: bytes) -> list[Event]:
        try:
            b = json.loads(body)
        except ValueError as e:
            raise AdapterError(f"invalid json: {e}") from e
        service, track = b.get("service"), b.get("track")
        if not service:
            raise AdapterError("missing field service (label ops.service on the Application)")
        if track not in ("master", "pilot"):
            return []  # e.g. the base app: not a deploy of a track
        try:
            return [DeployEvent(
                source=self.name, service=service, track=track,
                version=self._version(service, track, b.get("images") or []),
                revision=b.get("revision"),
                started_at=b.get("finishedAt") or datetime.now(UTC), raw=b)]
        except ValidationError as e:
            raise AdapterError(str(e)) from e
