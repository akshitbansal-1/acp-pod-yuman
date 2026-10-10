import json
from types import SimpleNamespace

import pytest
from conftest import payload

from ops_copilot.adapters.base import AdapterError
from ops_copilot.adapters.sources.alertmanager import AlertmanagerSource
from ops_copilot.adapters.sources.argocd import ArgoCDSource
from ops_copilot.adapters.sources.cdevents import CDEventsSource
from ops_copilot.adapters.sources.generic import GenericSource


class FakeK8s:
    def __init__(self, version):
        self.version = version

    def list_deployments(self, ns, selector):
        assert ns == "adserver" and selector == "app=dummy-adserver,track=pilot"
        return [SimpleNamespace(metadata=SimpleNamespace(labels={"version": self.version}))]


def ctx(k8s=None):
    cfg = SimpleNamespace(services={"dummy-adserver": {"match": {"namespace": "adserver",
                                                                  "app": "dummy-adserver"}}})
    return SimpleNamespace(config=cfg, connectors={"kubernetes": k8s} if k8s else {})


def test_argocd_version_from_deployment_label():
    [e] = ArgoCDSource({"name": "argocd"}, ctx(FakeK8s("v2"))).parse(
        {}, payload("argocd/pilot_deployed.json"))
    assert (e.service, e.track, e.version, e.source) == ("dummy-adserver", "pilot", "v2", "argocd")
    assert e.revision.startswith("66a033")


def test_argocd_falls_back_to_image_tag():
    [e] = ArgoCDSource({"name": "argocd"}, ctx()).parse({}, payload("argocd/pilot_deployed.json"))
    assert e.version == "1.0.0"


def test_argocd_ignores_base_app_and_rejects_missing_service():
    src = ArgoCDSource({"name": "argocd"}, ctx())
    assert src.parse({}, payload("argocd/base_deployed.json")) == []
    with pytest.raises(AdapterError, match="service"):
        src.parse({}, b'{"track": "pilot"}')


def test_alertmanager_firing_and_resolved():
    src = AlertmanagerSource({"name": "alertmanager"}, None)
    [f] = src.parse({}, payload("alertmanager/firing.json"))
    assert (f.name, f.status, f.severity, f.service) == (
        "AdserverPodRestarting", "firing", "critical", "dummy-adserver")
    assert f.fingerprint == "aaaa1111"
    [r] = src.parse({}, payload("alertmanager/resolved.json"))
    assert r.status == "resolved"


def test_alertmanager_unknown_severity_becomes_warning_and_bad_payload_errors():
    src = AlertmanagerSource({"name": "alertmanager"}, None)
    [w] = src.parse({}, payload("alertmanager/watchdog.json"))
    assert w.severity == "warning" and w.service is None
    with pytest.raises(AdapterError):
        src.parse({}, b'{"nope": 1}')


def test_cdevents_deployed_and_ignored_type():
    src = CDEventsSource({"name": "cdevents"}, None)
    [e] = src.parse({}, payload("cdevents/service_deployed.json"))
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
    evs = GenericSource(GRAFANA).parse({}, payload("grafana/alerts.json"))
    assert [e.name for e in evs] == ["AdserverBErrorRate", "Other"]
    assert evs[0].service == "dummy-adserver-b" and evs[1].service is None
    assert evs[0].source == "grafana"


def test_generic_missing_required_field_names_it():
    body = json.dumps({"alerts": [
        {"status": "firing", "labels": {}, "startsAt": "2026-10-09T10:00:00Z"}]})
    with pytest.raises(AdapterError, match="name.*fingerprint|fingerprint.*name"):
        GenericSource(GRAFANA).parse({}, body.encode())


def test_generic_deploy_kind():
    cfg = {"name": "d", "kind": "deploy",
           "map": {"service": "$.svc", "track": "$.t", "version": "$.v", "started_at": "$.at"}}
    body = b'{"svc":"a","t":"pilot","v":"v9","at":"2026-10-09T10:00:00Z"}'
    [e] = GenericSource(cfg).parse({}, body)
    assert (e.service, e.track, e.version) == ("a", "pilot", "v9")
