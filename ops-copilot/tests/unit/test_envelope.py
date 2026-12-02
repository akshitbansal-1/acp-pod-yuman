import hashlib
import json
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from ops_copilot.models import Envelope, deterministic_id


def test_envelope_roundtrip_preserves_structured_cloudevent():
    envelope = Envelope(id="event", source="capture/argocd", type="ops.deploy.v1",
                        subject="service", time=datetime.now(UTC), data={"version": "v2"})
    wire = envelope.to_kafka()
    assert isinstance(wire, bytes)
    assert json.loads(wire)["specversion"] == "1.0"
    assert json.loads(wire)["datacontenttype"] == "application/json"
    assert Envelope.from_kafka(wire) == envelope


@pytest.mark.parametrize("value", [b"not-json", b"{}", b'{"specversion":"0.3"}', None])
def test_malformed_envelopes_rejected(value):
    with pytest.raises(ValidationError):
        Envelope.from_kafka(value)


def test_deterministic_id_matches_natural_key_sha256():
    key = "app|revision|finishedAt"
    assert deterministic_id(key) == hashlib.sha256(key.encode()).hexdigest()[:32]
    assert deterministic_id(key) != deterministic_id(key + "new")
