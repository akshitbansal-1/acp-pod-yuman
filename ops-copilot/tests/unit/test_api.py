import time

import pytest
from conftest import payload, read_jsonl
from fastapi.testclient import TestClient

from ops_copilot.main import create_app
from ops_copilot.settings import Settings


@pytest.fixture
def client(config_dir, tmp_path):
    s = Settings(config_dir=str(config_dir), db_path=str(tmp_path / "t.db"),
                 local=True, dev=True, tick_s=3600)
    with TestClient(create_app(s)) as c:
        yield c


def wait_for(fn, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if v := fn():
            return v
        time.sleep(0.05)
    raise AssertionError("condition not met")


def post(c, src, rel):
    r = c.post(f"/hooks/{src}", content=payload(rel))
    assert r.status_code == 202, r.text
    return r.json()["event_ids"]


def test_health_and_unknown_source(client):
    assert client.get("/healthz").json() == {"ok": True}
    assert client.get("/readyz").status_code == 200  # no connectors configured in tests
    assert client.post("/hooks/nope", content=b"{}").status_code == 404
    assert client.post("/hooks/alertmanager", content=b"garbage").status_code == 422


def test_deploy_event_recorded(client, out_dir):
    assert len(post(client, "cdevents", "cdevents/service_deployed.json")) == 1
    ev = client.get("/api/events", params={"kind": "deploy"}).json()
    assert ev[0]["service"] == "dummy-adserver-b" and ev[0]["track"] == "pilot"
    wait_for(lambda: (out_dir / "changes/changes.jsonl").exists())
    assert read_jsonl(out_dir / "changes/changes.jsonl")[0]["version"] == "v2"


def test_alert_opens_incident_once_and_resolves(client, out_dir):
    post(client, "alertmanager", "alertmanager/firing.json")
    inc_md = out_dir / "incidents/INC-0001/incident.md"
    wait_for(lambda: inc_md.exists() and "AI investigation" in inc_md.read_text())
    post(client, "alertmanager", "alertmanager/firing.json")  # repeat notification
    post(client, "alertmanager", "alertmanager/resolved.json")
    wait_for(lambda: client.get("/api/incidents", params={"status": "resolved"}).json())
    incs = client.get("/api/incidents").json()
    assert [i["id"] for i in incs] == ["INC-0001"]
    text = inc_md.read_text()
    assert "## Context" in text and "recent_changes" in text and "Placeholder" not in text
    # context note, AI note, resolved
    assert len(read_jsonl(out_dir / "notifications/notifications.jsonl")) == 3
    [run] = client.get("/api/runs", params={"playbook": "triage_alert"}).json()
    assert run["status"] == "done"


def test_watchdog_never_opens_incident(client, out_dir):
    post(client, "alertmanager", "alertmanager/watchdog.json")
    time.sleep(0.5)
    assert client.get("/api/incidents").json() == []


def test_service_resolved_from_namespace_match(client):
    post(client, "alertmanager", "alertmanager/no_service_label.json")
    ev = client.get("/api/events", params={"kind": "alert"}).json()
    assert ev[0]["service"] == "dummy-adserver"


def test_feedback_and_runs(client):
    assert client.get("/api/runs/zzz").status_code == 404
    assert client.post("/api/feedback", json={"run_id": "zzz", "rating": "up"}).status_code == 404
    rid = client.app.state.ctx.store.create_run("deploy_verify", "s")
    assert client.get(f"/api/runs/{rid}").json()["status"] == "running"
    assert client.post("/api/feedback", json={"run_id": rid, "rating": "up"}).status_code == 201
    assert client.post("/api/feedback", json={"run_id": rid, "rating": "meh"}).status_code == 422
    assert client.post("/api/dev/tick").status_code == 202
