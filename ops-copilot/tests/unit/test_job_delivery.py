from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from test_dag_watch import NOW, Ctx, ti
from test_triage import alert, triage_checks

from ops_copilot.context import build_context
from ops_copilot.models import TickEvent
from ops_copilot.playbooks.watch_dags import WatchDags
from ops_copilot.settings import Settings


@pytest_asyncio.fixture
async def ctx(config_dir, database_url):
    context = await build_context(Settings(config_dir=str(config_dir), database_url=database_url,
                                           local=True, dev=False, tick_s=3600, llm_mode="fake"))
    context.triage.checks = triage_checks()
    try:
        yield context
    finally:
        await context.runner.stop()
        await context.store.pool.close()


async def test_notification_failure_retries_before_ai(ctx, tmp_path):
    class BrokenMirror:
        def mirror(self, rows):
            raise OSError("disk unavailable")

    adapter = ctx.notifier.adapter
    ctx.notifier.adapter = BrokenMirror()
    await ctx.triage.handle(alert())
    assert await ctx.runner.run_once() == 1
    [job] = await ctx.store._exec("SELECT * FROM jobs WHERE kind='triage'")
    assert job["status"] == "queued"
    [notification] = await ctx.store._exec("SELECT * FROM notifications")
    assert notification["delivery_error"] == "OSError" and notification["delivered_at"] is None
    assert await ctx.store._exec("SELECT * FROM jobs WHERE kind='ai_note'") == []
    [run] = await ctx.store.list_runs(playbook="triage_alert")
    assert run["status"] != "done"

    ctx.notifier.adapter = adapter
    await ctx.store._exec("UPDATE jobs SET due_at=now()-interval '1 second' WHERE id=%s",
                          (job["id"],))
    assert await ctx.runner.run_once() == 1
    assert await ctx.runner.run_once() == 1
    notes = await ctx.store._exec("SELECT kind FROM incident_notes ORDER BY id")
    assert [note["kind"] for note in notes] == ["context", "ai"]
    notifications = await ctx.store._exec("SELECT * FROM notifications")
    assert len(notifications) == 2 and all(n["delivered_at"] for n in notifications)
    lines = (tmp_path / "out/notifications/notifications.jsonl").read_text().splitlines()
    assert len(lines) == 2
    assert await ctx.store.llm_runs_today() == 1


async def test_reserved_ai_attempt_does_not_call_model_again(ctx, tmp_path):
    class CountingLLM:
        calls = 0

        async def investigate(self, ictx):
            self.calls += 1
            raise AssertionError("reserved attempt must not call model")

    await ctx.triage.handle(alert())
    assert await ctx.runner.run_once() == 1
    [run] = await ctx.store.list_runs(playbook="triage_alert")
    assert run["status"] == "done"
    await ctx.store.record_llm_run(run["id"])
    llm = CountingLLM()
    ctx.llm = llm
    assert await ctx.runner.run_once() == 1
    run = await ctx.store.get_run(run["id"])
    assert llm.calls == 0 and await ctx.store.llm_runs_today() == 1
    assert run["status"] == "done" and run["data"]["ai"] is None
    text = (tmp_path / "out/incidents/INC-0001/incident.md").read_text()
    assert "## Context" in text


async def test_dag_alert_publish_failure_retries_saved_intent(pg_store):
    ctx = Ctx(pg_store, [ti("a", "queued", queued=5), ti("b", "queued", queued=6),
                         ti("c", "queued", queued=7)])
    watch = WatchDags(ctx)
    await watch.on_tick(TickEvent(at=NOW))
    [job] = await ctx.jobs.claim("test", 1)
    attempted = []

    async def fail_publish(topic, key, envelope):
        attempted.append((topic, key, envelope))
        raise RuntimeError("broker unavailable")

    publish = ctx.bus.publish
    ctx.bus.publish = fail_publish
    with pytest.raises(RuntimeError, match="broker unavailable"):
        await watch.run_tick(job)

    [tick] = await pg_store._exec("SELECT * FROM jobs WHERE unique_key='dag_watch_tick'")
    pending = tick["payload"]["pending_alerts"]
    assert pending[0]["envelope"]["id"] == attempted[0][2].id
    assert await pg_store.dag_alerts_active() == []

    await ctx.jobs.retry(job, "test", "RuntimeError")
    await pg_store._exec("UPDATE jobs SET due_at=now()-interval '1 second' WHERE id=%s",
                         (job["id"],))
    [retry] = await ctx.jobs.claim("test", 1)
    calls = []

    async def detector_must_not_rerun(*args, **kwargs):
        calls.append(True)
        raise AssertionError("pending alert retry reran detectors")

    ctx.connectors["airflow"].task_instances = detector_must_not_rerun
    ctx.bus.publish = publish
    await watch.run_tick(retry)

    assert calls == []
    [event] = [record[2] for record in ctx.bus.records]
    assert event.id == pending[0]["envelope"]["id"]
    assert len(await pg_store.dag_alerts_active()) == 1
    [tick] = await pg_store._exec("SELECT * FROM jobs WHERE unique_key='dag_watch_tick'")
    assert tick["status"] == "queued" and tick["payload"] == {"last_at": NOW.isoformat()}


async def test_dag_alert_ack_crash_replays_same_id_before_state_apply(pg_store):
    ctx = Ctx(pg_store, [ti("a", "queued", queued=5), ti("b", "queued", queued=6),
                         ti("c", "queued", queued=7)])
    watch = WatchDags(ctx)
    await watch.on_tick(TickEvent(at=NOW))
    [job] = await ctx.jobs.claim("test", 1)
    transaction = ctx.jobs.transaction
    calls = 0

    @asynccontextmanager
    async def lose_final_transaction(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            yield None
        else:
            async with transaction(*args, **kwargs) as tx:
                yield tx

    ctx.jobs.transaction = lose_final_transaction
    await watch.run_tick(job)
    ctx.jobs.transaction = transaction
    assert len(ctx.bus.records) == 1
    assert await pg_store.dag_alerts_active() == []
    [tick] = await pg_store._exec("SELECT * FROM jobs WHERE id=%s", (job["id"],))
    pending = tick["payload"]["pending_alerts"]
    assert pending[0]["envelope"]["id"] == ctx.bus.records[0][2].id

    await pg_store._exec("UPDATE jobs SET lease_until=now()-interval '1 second' WHERE id=%s",
                         (job["id"],))
    [retry] = await ctx.jobs.claim("test", 1)
    detector_calls = []

    async def detector_must_not_rerun(*args, **kwargs):
        detector_calls.append(True)
        raise AssertionError("pending alert recovery reran detectors")

    ctx.connectors["airflow"].task_instances = detector_must_not_rerun
    await watch.run_tick(retry)

    assert detector_calls == []
    assert [record[2].id for record in ctx.bus.records] == [
        pending[0]["envelope"]["id"], pending[0]["envelope"]["id"]]
    assert len(await pg_store.dag_alerts_active()) == 1
    [tick] = await pg_store._exec("SELECT * FROM jobs WHERE id=%s", (job["id"],))
    assert tick["status"] == "queued" and tick["payload"] == {"last_at": NOW.isoformat()}
