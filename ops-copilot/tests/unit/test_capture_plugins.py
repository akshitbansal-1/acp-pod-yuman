import json
from types import SimpleNamespace

import pytest
from conftest import payload

from ops_copilot.capture.base import CaptureError, route
from ops_copilot.capture.plugins.alertmanager import AlertmanagerPlugin
from ops_copilot.capture.plugins.argocd import ArgoCDPlugin
from ops_copilot.capture.plugins.cdevents import CDEventsPlugin
from ops_copilot.capture.plugins.generic import GenericPlugin
from ops_copilot.capture.registry import PLUGINS


class FakeK8s:
    def __init__(self):
        self.selectors = []

    def list_all_deployments(self, selector=""):
        self.selectors.append(selector)
        return [SimpleNamespace(metadata=SimpleNamespace(labels={"version": "v2"}))]


def test_argocd_fixture_and_selector():
    k8s = FakeK8s()
    plugin = ArgoCDPlugin({"name": "argocd"}, SimpleNamespace(kubernetes=k8s))
    body = payload("argocd/pilot_deployed.json")
    [event] = plugin.parse({}, body)
    assert event.id == plugin.parse({}, body)[0].id
    assert event.source == "capture/argocd"
    assert (event.data["service"], event.data["track"], event.data["version"]) == (
        "dummy-adserver", "pilot", "v2"
    )
    assert event.data["source"] == "argocd"
    assert k8s.selectors == ["ops.service=dummy-adserver,track=pilot"] * 2
    assert route(event) == ("ops.changes", "dummy-adserver")
    assert plugin.parse({}, payload("argocd/base_deployed.json")) == []


@pytest.mark.asyncio
async def test_argocd_healthcheck():
    k8s = FakeK8s()
    plugin = ArgoCDPlugin({"name": "argocd"}, SimpleNamespace(kubernetes=k8s))
    assert await plugin.healthcheck() == (True, "ok")
    assert k8s.selectors == [""]
    assert not (await ArgoCDPlugin({"name": "argo"}).healthcheck())[0]


def test_alertmanager_fixture_and_stable_missing_timestamp():
    plugin = AlertmanagerPlugin({"name": "alertmanager"})
    [event] = plugin.parse({}, payload("alertmanager/firing.json"))
    assert (event.data["name"], event.data["severity"], event.subject) == (
        "AdserverPodRestarting", "critical", "aaaa1111"
    )
    assert route(event) == ("ops.alerts", "aaaa1111")
    doc = json.loads(payload("alertmanager/firing.json"))
    doc["alerts"][0].pop("startsAt", None)
    body = json.dumps(doc).encode()
    assert plugin.parse({}, body)[0].id == plugin.parse({}, body)[0].id
    assert plugin.parse({}, payload("alertmanager/resolved.json"))[0].id != event.id


def test_cdevents_fixture_and_missing_id():
    plugin = CDEventsPlugin({"name": "cdevents"})
    body = payload("cdevents/service_deployed.json")
    [event] = plugin.parse({}, body)
    assert event.id == plugin.parse({}, body)[0].id
    assert (event.data["service"], event.data["track"], event.data["version"]) == (
        "dummy-adserver-b", "pilot", "v2"
    )
    assert plugin.parse({}, payload("cdevents/other_type.json")) == []
    doc = json.loads(body)
    del doc["context"]["id"]
    with pytest.raises(CaptureError, match="context field id"):
        plugin.parse({}, json.dumps(doc).encode())


def test_generic_fixture_and_canonical_identity():
    cfg = {
        "name": "grafana", "kind": "alert", "items": "$.alerts[*]",
        "map": {
            "name": "$.labels.alertname", "status": "$.status",
            "severity": "$.labels.severity", "service": "$.labels.service",
            "fingerprint": "$.fingerprint", "starts_at": "$.startsAt",
            "labels": "$.labels", "annotations": "$.annotations",
        },
    }
    plugin = GenericPlugin(cfg)
    doc = json.loads(payload("grafana/alerts.json"))
    events = plugin.parse({}, json.dumps(doc).encode())
    assert [event.data["name"] for event in events] == ["AdserverBErrorRate", "Other"]
    assert events[0].data["source"] == "grafana"
    assert [e.id for e in events] == [
        e.id for e in plugin.parse({}, json.dumps(doc, sort_keys=True).encode())
    ]
    cfg["name"] = "other"
    assert GenericPlugin(cfg).parse({}, json.dumps(doc).encode())[0].id != events[0].id


def test_errors_do_not_include_input_values():
    plugin = AlertmanagerPlugin({"name": "alerts"})
    body = b'{"alerts":[{"status":"private-value","fingerprint":"f","labels":{"alertname":"a"}}]}'
    with pytest.raises(CaptureError) as exc:
        plugin.parse({}, body)
    assert "private-value" not in str(exc.value)
    assert "status" in str(exc.value)
    assert set(PLUGINS) == {
        "argocd_webhook", "alertmanager_webhook", "cdevents_webhook", "generic_webhook"
    }


def test_argocd_stable_missing_timestamp_and_fallback():
    plugin = ArgoCDPlugin({"name": "argo"})
    doc = json.loads(payload("argocd/pilot_deployed.json"))
    doc.pop("finishedAt", None)
    body = json.dumps(doc).encode()
    [event] = plugin.parse({}, body)
    assert event.id == plugin.parse({}, body)[0].id
    assert event.data["version"] == "1.0.0"
