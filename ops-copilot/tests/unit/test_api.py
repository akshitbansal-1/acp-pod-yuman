import asyncio
import time

import pytest
import pytest_asyncio
from conftest import payload, read_jsonl
from httpx import ASGITransport, AsyncClient

from ops_copilot.bus.memory import MemoryBus
from ops_copilot.capture.app import create_app as create_capture_app
from ops_copilot.main import create_app
from ops_copilot.settings import Settings


@pytest_asyncio.fixture
async def client(config_dir, database_url, monkeypatch):
    monkeypatch.setenv("OPS_DATABASE_URL", database_url)
    monkeypatch.setenv("OPS_CONFIG_DIR", str(config_dir))
    settings = Settings(database_url=database_url, config_dir=str(config_dir),
                        local=True, dev=True, tick_s=3600)
    bus = MemoryBus()
    app = create_app(settings, bus=bus)
    capture = create_capture_app(settings, bus=bus)
    async with app.router.lifespan_context(app), capture.router.lifespan_context(capture):
        async with (
            AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c,
            AsyncClient(transport=ASGITransport(app=capture), base_url="http://capture") as hooks,
        ):
            c.app = app
            c.hooks = hooks
            yield c


async def wait_for(fn, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = fn()
        if asyncio.iscoroutine(value):
            value = await value
        if value:
            return value
        await asyncio.sleep(0.05)
    raise AssertionError("condition not met")


async def post(c, src, rel):
    r = await c.hooks.post(f"/hooks/{src}", content=payload(rel))
    assert r.status_code == 202, r.text
    ids = r.json()["event_ids"]

    async def consumed():
        rows = await c.get("/api/events")
        return set(ids).issubset({e["id"] for e in rows.json()})

    await wait_for(consumed)
    return ids


@pytest.mark.asyncio
async def test_health_and_unknown_source(client):
    assert (await client.get("/healthz")).json() == {"ok": True}
    assert (await client.get("/readyz")).status_code == 200
    assert (await client.post("/hooks/nope", content=b"{}")).status_code == 404
    assert (await client.post("/hooks/alertmanager", content=b"{}")).status_code == 404
    assert (await client.hooks.post("/hooks/nope", content=b"{}")).status_code == 404
    assert (await client.hooks.post("/hooks/alertmanager", content=b"garbage")).status_code == 422


@pytest.mark.asyncio
async def test_deploy_event_recorded(client, out_dir):
    assert len(await post(client, "cdevents", "cdevents/service_deployed.json")) == 1
    ev = (await client.get("/api/events", params={"kind": "deploy"})).json()
    assert ev[0]["service"] == "dummy-adserver-b" and ev[0]["track"] == "pilot"
    path = out_dir / "changes/changes.jsonl"
    await wait_for(lambda: path.exists() and path.stat().st_size)
    assert read_jsonl(path)[0]["version"] == "v2"


@pytest.mark.asyncio
async def test_alert_opens_incident_once_and_resolves(client, out_dir):
    await post(client, "alertmanager", "alertmanager/firing.json")
    inc_md = out_dir / "incidents/INC-0001/incident.md"
    await wait_for(lambda: inc_md.exists() and "AI investigation" in inc_md.read_text())
    await post(client, "alertmanager", "alertmanager/firing.json")
    await post(client, "alertmanager", "alertmanager/resolved.json")

    async def resolved():
        return (await client.get("/api/incidents", params={"status": "resolved"})).json()

    await wait_for(resolved)
    incs = (await client.get("/api/incidents")).json()
    assert [i["id"] for i in incs] == ["INC-0001"]
    text = inc_md.read_text()
    assert "## Context" in text and "recent_changes" in text and "Placeholder" not in text
    await wait_for(lambda: len(read_jsonl(out_dir / "notifications/notifications.jsonl")) == 3)
    [run] = (await client.get("/api/runs", params={"playbook": "triage_alert"})).json()
    assert run["status"] == "done"


@pytest.mark.asyncio
async def test_watchdog_never_opens_incident(client, out_dir):
    await post(client, "alertmanager", "alertmanager/watchdog.json")
    await asyncio.sleep(0.5)
    assert (await client.get("/api/incidents")).json() == []


@pytest.mark.asyncio
async def test_service_resolved_from_namespace_match(client):
    await post(client, "alertmanager", "alertmanager/no_service_label.json")
    ev = (await client.get("/api/events", params={"kind": "alert"})).json()
    assert ev[0]["service"] == "dummy-adserver"


@pytest.mark.asyncio
async def test_feedback_and_runs(client):
    assert (await client.get("/api/runs/zzz")).status_code == 404
    response = await client.post("/api/feedback", json={"run_id": "zzz", "rating": "up"})
    assert response.status_code == 404
    rid = await client.app.state.ctx.store.create_run("deploy_verify", "s")
    assert (await client.get(f"/api/runs/{rid}")).json()["status"] == "running"
    response = await client.post("/api/feedback", json={"run_id": rid, "rating": "up"})
    assert response.status_code == 201
    response = await client.post("/api/feedback", json={"run_id": rid, "rating": "meh"})
    assert response.status_code == 422
    assert (await client.post("/api/dev/tick")).status_code == 202
