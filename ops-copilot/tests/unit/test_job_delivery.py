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


async def test_dag_alert_job_survives_queue_failure(pg_store):
    ctx = Ctx(pg_store, [ti("a", "queued", queued=5), ti("b", "queued", queued=6),
                         ti("c", "queued", queued=7)])
    watch = WatchDags(ctx)

    def fail_put(event_id, event):
        raise RuntimeError("queue interrupted")

    ctx.queue.put = fail_put
    await watch.on_tick(TickEvent(at=NOW))
    [job] = await ctx.jobs.claim("test", 1)
    with pytest.raises(RuntimeError, match="queue interrupted"):
        await watch.run_tick(job)
    [triage] = await pg_store._exec("SELECT * FROM jobs WHERE kind='triage'")
    assert triage["payload"]["alert"]["name"] == "DagCapacityOrSharedFailure"
    assert triage["unique_key"] == f"triage:{triage['payload']['event_id']}"
    [tick] = await pg_store._exec("SELECT * FROM jobs WHERE kind='dag_watch_tick'")
    assert tick["status"] == "queued" and tick["payload"]["last_at"] == NOW.isoformat()
