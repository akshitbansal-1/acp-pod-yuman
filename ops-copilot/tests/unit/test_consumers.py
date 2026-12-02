import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
import pytest_asyncio

from ops_copilot.bus.memory import MemoryBus
from ops_copilot.context import build_context
from ops_copilot.models import AlertEvent, DeployEvent, Envelope
from ops_copilot.settings import Settings
from ops_copilot.worker.consumers import Consumers


@pytest_asyncio.fixture
async def ctx(config_dir, database_url):
    settings = Settings(str(config_dir), database_url, True, True, 3600)
    context = await build_context(settings)
    context.bus = MemoryBus()
    try:
        yield context
    finally:
        await context.store.pool.close()


def deploy(version="v2", source="capture/argocd", at=None):
    at = at or datetime.now(UTC)
    event = DeployEvent(source=source.split("/")[-1], service="dummy-adserver", track="pilot",
                        version=version, revision="commit", started_at=at)
    return Envelope(id=uuid.uuid4().hex, source=source, type="ops.deploy.v1",
                    subject=event.service, time=at, data=event.model_dump(mode="json"))


def alert(status="firing", service=None, name="Problem"):
    event = AlertEvent(source="alertmanager", fingerprint="fp", status=status, name=name,
                       service=service, labels={"namespace": "adserver", "app": "dummy-adserver"},
                       starts_at=datetime.now(UTC))
    return Envelope(id=uuid.uuid4().hex, source="capture/alertmanager", type="ops.alert.v1",
                    subject=event.fingerprint, time=event.starts_at,
                    data=event.model_dump(mode="json"))


@pytest.mark.asyncio
async def test_duplicate_envelope_is_one_transactional_run(ctx):
    handler = Consumers(ctx)
    message = deploy()
    await asyncio.gather(handler.handle(message), handler.handle(message))
    assert len(await ctx.store.list_events()) == 1
    assert len(await ctx.store.list_runs()) == 1
    assert (await ctx.store._exec("SELECT count(*) AS n FROM changes"))[0]["n"] == 1
    [job] = await ctx.store._exec("SELECT * FROM jobs")
    assert job["kind"] == "verify_round" and job["payload"] == {"n": 1}
    [run] = await ctx.store.list_runs()
    assert run["trigger_event_id"] == message.id and run["profile_ref"]["ref"] == "commit"
    [row] = await ctx.store._exec("SELECT envelope FROM events")
    assert row["envelope"]["specversion"] == "1.0"
    assert (await ctx.store.recent_deploys())[0]["version"] == "v2"


@pytest.mark.asyncio
async def test_cross_source_duplicate_records_no_new_run_or_supersede(ctx):
    handler = Consumers(ctx)
    await handler.handle(deploy())
    original = (await ctx.store.list_runs())[0]
    await handler.handle(deploy(source="capture/k8s_rollout_watch"))
    changes = await ctx.store._exec("SELECT * FROM changes ORDER BY id")
    assert len(changes) == 2 and changes[1]["duplicate_of"] == changes[0]["id"]
    runs = await ctx.store.list_runs()
    assert len(runs) == 1 and runs[0]["id"] == original["id"] and runs[0]["status"] == "pending"


@pytest.mark.asyncio
async def test_dedup_window_expiry_starts_a_new_run(ctx):
    handler = Consumers(ctx)
    await handler.handle(deploy(at=datetime.now(UTC) - timedelta(seconds=1801)))
    await handler.handle(deploy())
    assert len(await ctx.store.list_runs()) == 2
    changes = await ctx.store._exec("SELECT duplicate_of FROM changes ORDER BY id")
    assert changes == [{"duplicate_of": None}, {"duplicate_of": None}]


@pytest.mark.asyncio
async def test_new_deploy_supersedes_and_cancels_queued_rounds(ctx):
    handler = Consumers(ctx)
    await handler.handle(deploy("v2"))
    old = (await ctx.store.list_runs())[0]
    await handler.handle(deploy("v3"))
    assert (await ctx.store.get_run(old["id"]))["status"] == "superseded"
    jobs = await ctx.store._exec("SELECT status FROM jobs WHERE run_id=%s", (old["id"],))
    assert jobs == [{"status": "cancelled"}]


@pytest.mark.asyncio
async def test_enqueue_failure_rolls_back_event_change_and_run(ctx, monkeypatch):
    from ops_copilot.db.jobs import Jobs

    async def fail(*args, **kwargs):
        raise psycopg.OperationalError("temporary database failure")

    monkeypatch.setattr(Jobs, "enqueue", fail)
    with pytest.raises(psycopg.OperationalError):
        await Consumers(ctx).handle(deploy())
    for table in ("events", "changes", "runs", "jobs"):
        assert (await ctx.store._exec(f"SELECT count(*) AS n FROM {table}"))[0]["n"] == 0
    assert not ctx.bus.records


@pytest.mark.asyncio
async def test_alert_resolution_and_ordered_triage_work(ctx):
    handler = Consumers(ctx)
    firing, resolved = alert(), alert("resolved")
    await handler.handle(firing)
    await handler.handle(resolved)
    await handler.handle(firing)
    rows = await ctx.store._exec(
        "SELECT j.payload FROM jobs j JOIN events e ON e.id=j.payload->>'event_id' "
        "ORDER BY e.seq")
    assert [j["payload"]["alert"]["status"] for j in rows] == ["firing", "resolved"]
    assert all(j["payload"]["alert"]["service"] == "dummy-adserver" for j in rows)
    assert len(await ctx.store.list_events()) == 2


@pytest.mark.asyncio
async def test_ignored_alert_is_stored_without_triage(ctx):
    await Consumers(ctx).handle(alert(name="Watchdog"))
    assert len(await ctx.store.list_events()) == 1
    assert await ctx.store._exec("SELECT * FROM jobs") == []


@pytest.mark.asyncio
async def test_poison_envelope_goes_to_dlq_without_business_state(ctx):
    message = deploy().model_copy(update={"data": {"track": "invalid"}})
    await Consumers(ctx).handle(message)
    [(_, _, dead)] = ctx.bus.records
    assert dead.type == "ops.dlq.v1" and dead.data["envelope"]["id"] == message.id
    assert dead.data["error"] == "ValidationError"
    assert await ctx.store.list_events() == [] and await ctx.store.list_runs() == []


@pytest.mark.asyncio
async def test_commit_to_mirror_failure_replays_without_extra_work(ctx, monkeypatch):
    real = ctx.incidents.mirror_changes
    calls = 0

    async def flaky():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("temporary sink failure")
        await real()

    monkeypatch.setattr(ctx.incidents, "mirror_changes", flaky)
    message = deploy()
    handler = Consumers(ctx)
    with pytest.raises(OSError):
        await handler.handle(message)
    await handler.handle(message)
    assert len(await ctx.store.list_runs()) == 1 and len(await ctx.store.list_events()) == 1
    assert calls == 2
