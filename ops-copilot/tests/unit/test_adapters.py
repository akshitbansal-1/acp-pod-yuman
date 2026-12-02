import json
from types import SimpleNamespace

import pytest
from conftest import payload

from ops_copilot.capture.base import CaptureError
from ops_copilot.capture.plugins.alertmanager import AlertmanagerPlugin
from ops_copilot.capture.plugins.argocd import ArgoCDPlugin
from ops_copilot.capture.plugins.cdevents import CDEventsPlugin
from ops_copilot.capture.plugins.generic import GenericPlugin
from ops_copilot.models import AlertEvent, DeployEvent


class FakeK8s:
    def __init__(self, version):
        self.version = version

    def list_all_deployments(self, selector):
        assert selector == "ops.service=dummy-adserver,track=pilot"
        return [SimpleNamespace(metadata=SimpleNamespace(labels={"version": self.version}))]


def ctx(k8s=None):
    return SimpleNamespace(kubernetes=k8s)


def normalized(envelopes):
    return [
        (DeployEvent if event.type == "ops.deploy.v1" else AlertEvent).model_validate(event.data)
        for event in envelopes
    ]


def test_argocd_version_from_deployment_label():
    [e] = normalized(ArgoCDPlugin({"name": "argocd"}, ctx(FakeK8s("v2"))).parse(
        {}, payload("argocd/pilot_deployed.json")))
    assert (e.service, e.track, e.version, e.source) == ("dummy-adserver", "pilot", "v2", "argocd")
    assert e.revision.startswith("66a033")


def test_argocd_falls_back_to_image_tag():
    [e] = normalized(ArgoCDPlugin({"name": "argocd"}, ctx()).parse(
        {}, payload("argocd/pilot_deployed.json")))
    assert e.version == "1.0.0"


def test_argocd_ignores_base_app_and_rejects_missing_service():
    src = ArgoCDPlugin({"name": "argocd"}, ctx())
    assert src.parse({}, payload("argocd/base_deployed.json")) == []
    with pytest.raises(CaptureError, match="service"):
        src.parse({}, b'{"track": "pilot"}')


def test_alertmanager_firing_and_resolved():
    src = AlertmanagerPlugin({"name": "alertmanager"}, None)
    [f] = normalized(src.parse({}, payload("alertmanager/firing.json")))
    assert (f.name, f.status, f.severity, f.service) == (
        "AdserverPodRestarting", "firing", "critical", "dummy-adserver")
    assert f.fingerprint == "aaaa1111"
    [r] = normalized(src.parse({}, payload("alertmanager/resolved.json")))
    assert r.status == "resolved"


def test_alertmanager_unknown_severity_becomes_warning_and_bad_payload_errors():
    src = AlertmanagerPlugin({"name": "alertmanager"}, None)
    [w] = normalized(src.parse({}, payload("alertmanager/watchdog.json")))
    assert w.severity == "warning" and w.service is None
    with pytest.raises(CaptureError):
        src.parse({}, b'{"nope": 1}')


def test_cdevents_deployed_and_ignored_type():
    src = CDEventsPlugin({"name": "cdevents"}, None)
    [e] = normalized(src.parse({}, payload("cdevents/service_deployed.json")))
    assert (e.service, e.track, e.version, e.source) == (
        "dummy-adserver-b", "pilot", "v2", "cdevents")
    assert src.parse({}, payload("cdevents/other_type.json")) == []


GRAFANA = {
    "name": "grafana", "type": "generic", "kind": "alert", "items": "$.alerts[*]",
    "map": {"name": "$.labels.alertname", "status": "$.status", "severity": "$.labels.severity",
            "service": "$.labels.service", "fingerprint": "$.fingerprint",
            "starts_at": "$.startsAt", "labels": "$.labels", "annotations": "$.annotations"},
}


def test_generic_splits_items_and_maps_fields():
    evs = normalized(GenericPlugin(GRAFANA).parse({}, payload("grafana/alerts.json")))
    assert [e.name for e in evs] == ["AdserverBErrorRate", "Other"]
    assert evs[0].service == "dummy-adserver-b" and evs[1].service is None
    assert evs[0].source == "grafana"


def test_generic_missing_required_field_names_it():
    body = json.dumps({"alerts": [
        {"status": "firing", "labels": {}, "startsAt": "2026-10-09T10:00:00Z"}]})
    with pytest.raises(CaptureError, match="name.*fingerprint|fingerprint.*name"):
        GenericPlugin(GRAFANA).parse({}, body.encode())


def test_generic_deploy_kind():
    cfg = {"name": "d", "kind": "deploy",
           "map": {"service": "$.svc", "track": "$.t", "version": "$.v", "started_at": "$.at"}}
    body = b'{"svc":"a","t":"pilot","v":"v9","at":"2026-10-09T10:00:00Z"}'
    [e] = normalized(GenericPlugin(cfg).parse({}, body))
    assert (e.service, e.track, e.version) == ("a", "pilot", "v9")
