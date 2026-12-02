import asyncio
import json
from contextlib import asynccontextmanager

import pytest
import yaml
from conftest import payload
from httpx import ASGITransport, AsyncClient

from ops_copilot.bus.memory import MemoryBus
from ops_copilot.capture.app import create_app
from ops_copilot.settings import Settings


@asynccontextmanager
async def capture(config_dir, database_url, bus):
    (config_dir / "capture.yaml").write_text(yaml.safe_dump({
        "plugins": [{"name": "alerts", "type": "alertmanager_webhook"}]}))
    settings = Settings(str(config_dir), database_url, True, False, 3600)
    app = create_app(settings, bus=bus)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, app


@pytest.mark.asyncio
async def test_acknowledged_capture_writes_only_status(config_dir, database_url, pg_store):
    bus = MemoryBus()
    async with capture(config_dir, database_url, bus) as (client, _):
        assert (await client.get("/healthz")).status_code == 200
        assert (await client.get("/readyz")).status_code == 200
        response = await client.post("/hooks/alerts", content=payload("alertmanager/firing.json"))
        assert response.status_code == 202
        assert response.json()["event_ids"] == [bus.records[0][2].id]
        assert bus.records[0][0] == "ops.alerts"
        [row] = await pg_store._exec("SELECT * FROM capture_status")
        assert row["plugin"] == "alerts" and row["mode"] == "webhook"
        assert row["heartbeat_at"] and row["last_event_at"] and row["last_error"] is None
        for table in ("events", "changes", "runs", "jobs", "incidents", "notifications"):
            assert (await pg_store._exec(f"SELECT count(*) AS n FROM {table}"))[0]["n"] == 0
    assert not (await bus.healthcheck())[0]


@pytest.mark.asyncio
async def test_202_waits_for_acknowledgement(config_dir, database_url):
    started, release = asyncio.Event(), asyncio.Event()

    class DelayedBus(MemoryBus):
        async def publish(self, *args):
            started.set()
            await release.wait()
            await super().publish(*args)

    bus = DelayedBus()
    async with capture(config_dir, database_url, bus) as (client, _):
        request = asyncio.create_task(client.post(
            "/hooks/alerts", content=payload("alertmanager/firing.json")))
        await asyncio.wait_for(started.wait(), 2)
        assert not request.done()
        release.set()
        assert (await request).status_code == 202


@pytest.mark.asyncio
async def test_delivery_failure_records_safe_error_and_retry(config_dir, database_url, pg_store):
    class FailingBus(MemoryBus):
        fail = True

        async def publish(self, *args):
            if self.fail:
                raise RuntimeError("private upstream details")
            await super().publish(*args)

    bus = FailingBus()
    async with capture(config_dir, database_url, bus) as (client, _):
        response = await client.post("/hooks/alerts", content=payload("alertmanager/firing.json"))
        assert response.status_code == 503 and "private upstream" not in response.text
        assert not bus.records
        [row] = await pg_store._exec("SELECT last_error FROM capture_status")
        assert row["last_error"] == "RuntimeError"
        bus.fail = False
        assert (await client.post("/hooks/alerts", content=payload("alertmanager/firing.json"))
                ).status_code == 202
        [row] = await pg_store._exec("SELECT last_error FROM capture_status")
        assert row["last_error"] is None


@pytest.mark.asyncio
async def test_delivery_timeout_is_503(config_dir, database_url, pg_store):
    class StalledBus(MemoryBus):
        async def publish(self, *args):
            await asyncio.Event().wait()

    async with capture(config_dir, database_url, StalledBus()) as (client, _):
        response = await asyncio.wait_for(client.post(
            "/hooks/alerts", content=payload("alertmanager/firing.json")), 12)
        assert response.status_code == 503
        [row] = await pg_store._exec("SELECT last_error FROM capture_status")
        assert row["last_error"] == "TimeoutError"


@pytest.mark.asyncio
async def test_parse_failure_and_unknown_plugin(config_dir, database_url):
    bus = MemoryBus()
    async with capture(config_dir, database_url, bus) as (client, _):
        assert (await client.post("/hooks/missing", content=b"{}")).status_code == 404
        assert (await client.post("/hooks/alerts", content=b"not json")).status_code == 422
        assert not bus.records


@pytest.mark.asyncio
async def test_partial_batch_retry_retains_ids(config_dir, database_url):
    class PartialBus(MemoryBus):
        calls = 0

        async def publish(self, *args):
            self.calls += 1
            if self.calls == 2:
                raise RuntimeError("unavailable")
            await super().publish(*args)

    body = json.loads(payload("alertmanager/firing.json"))
    other = json.loads(json.dumps(body["alerts"][0]))
    other["fingerprint"] = "second-alert"
    body["alerts"].append(other)
    bus = PartialBus()
    async with capture(config_dir, database_url, bus) as (client, _):
        assert (await client.post("/hooks/alerts", json=body)).status_code == 503
        first_id = bus.records[0][2].id
        response = await client.post("/hooks/alerts", json=body)
        assert response.status_code == 202
        assert response.json()["event_ids"][0] == first_id == bus.records[1][2].id
        assert len(set(response.json()["event_ids"])) == 2


@pytest.mark.asyncio
async def test_heartbeat_preserves_delivery_state(config_dir, database_url, pg_store):
    async with capture(config_dir, database_url, MemoryBus()) as (_, app):
        await app.state.store.failed("alerts", "delivery failure")
        await app.state.store.heartbeat("alerts", "webhook")
        [row] = await pg_store._exec("SELECT last_error,last_event_at FROM capture_status")
        assert row == {"last_error": "delivery failure", "last_event_at": None}
