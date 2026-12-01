import asyncio
from datetime import UTC, datetime

import pytest

from ops_copilot.db.jobs import Jobs
from ops_copilot.models import AlertEvent
from ops_copilot.worker.runner import Runner


async def row(store, jid):
    return (await store._exec("SELECT * FROM jobs WHERE id=%s", (jid,)))[0]


@pytest.mark.asyncio
async def test_two_runners_execute_once(pg_store):
    jobs = Jobs(pg_store)
    rid = await pg_store.create_run("test", "app")
    jid = await jobs.enqueue("test", run_id=rid, due_at=datetime(2000, 1, 1, tzinfo=UTC))
    calls = []

    def handler(owner):
        async def run(job):
            calls.append(owner)
            async with jobs.transaction(job, owner, complete=True) as bound:
                assert bound is not None
                await bound.update_run(rid, data={"result": owner})
        return run

    runners = [Runner(pg_store, {"test": handler(owner)}, owner) for owner in ("a", "b")]
    assert sum(await asyncio.gather(*(runner.run_once() for runner in runners))) == 1
    assert len(calls) == 1
    assert (await row(pg_store, jid))["status"] == "done"
    assert (await pg_store.get_run(rid))["data"] == {"result": calls[0]}


@pytest.mark.asyncio
async def test_reclaimed_lease_fences_old_owner(pg_store):
    jobs = Jobs(pg_store)
    rid = await pg_store.create_run("test", "app")
    jid = await jobs.enqueue("test", run_id=rid, due_at=datetime(2000, 1, 1, tzinfo=UTC))
    [old] = await jobs.claim("old", 1)
    await pg_store._exec("UPDATE jobs SET lease_until=now()-interval '1 second' WHERE id=%s",
                         (jid,))
    [new] = await jobs.claim("new", 1)
    assert new["attempts"] == 2
    async with jobs.transaction(old, "old", complete=True) as bound:
        assert bound is None
    await jobs.mark_done(old, "old")
    assert (await row(pg_store, jid))["lease_owner"] == "new"
    assert (await pg_store.get_run(rid))["data"] == {}
    async with jobs.transaction(new, "new", complete=True) as bound:
        await bound.update_run(rid, data={"result": "new"})
    assert (await pg_store.get_run(rid))["data"] == {"result": "new"}


@pytest.mark.asyncio
async def test_superseded_run_cancels_leased_job(pg_store):
    jobs = Jobs(pg_store)
    rid = await pg_store.create_run("test", "app")
    jid = await jobs.enqueue("test", run_id=rid, due_at=datetime(2000, 1, 1, tzinfo=UTC))
    [job] = await jobs.claim("worker", 1)
    await pg_store.update_run(rid, status="superseded", data={"keep": True})
    async with jobs.transaction(job, "worker", complete=True) as bound:
        assert bound is None
    assert (await row(pg_store, jid))["status"] == "cancelled"
    run = await pg_store.get_run(rid)
    assert run["status"] == "superseded" and run["data"] == {"keep": True}


@pytest.mark.asyncio
async def test_retry_backoff_and_terminal_failure(pg_store):
    jobs = Jobs(pg_store)
    rid = await pg_store.create_run("test", "app")
    jid = await jobs.enqueue("test", run_id=rid, due_at=datetime(2000, 1, 1, tzinfo=UTC))
    for attempt, delay in ((1, 30), (2, 120), (3, None)):
        [job] = await jobs.claim("worker", 1)
        assert job["attempts"] == attempt
        before = datetime.now(UTC)
        await jobs.retry(job, "worker", "failure")
        current = await row(pg_store, jid)
        if delay is not None:
            assert current["status"] == "queued"
            assert delay - 1 <= (current["due_at"] - before).total_seconds() <= delay + 1
            await pg_store._exec("UPDATE jobs SET due_at=now() WHERE id=%s", (jid,))
        else:
            assert current["status"] == "failed"
            assert (await pg_store.get_run(rid))["status"] == "error"

    jid = await jobs.enqueue("test", max_attempts=4, due_at=datetime(2000, 1, 1, tzinfo=UTC))
    for delay in (30, 120, 300):
        [job] = await jobs.claim("worker", 1)
        before = datetime.now(UTC)
        await jobs.retry(job, "worker", "failure")
        remaining = ((await row(pg_store, jid))["due_at"] - before).total_seconds()
        assert delay - 1 <= remaining <= delay + 1
        await pg_store._exec("UPDATE jobs SET due_at=now() WHERE id=%s", (jid,))


@pytest.mark.asyncio
async def test_expired_final_lease_fails(pg_store):
    jobs = Jobs(pg_store)
    rid = await pg_store.create_run("test", "app")
    jid = await jobs.enqueue("test", run_id=rid, max_attempts=1,
                             due_at=datetime(2000, 1, 1, tzinfo=UTC))
    await jobs.claim("old", 1)
    await pg_store._exec("UPDATE jobs SET lease_until=now()-interval '1 second' WHERE id=%s",
                         (jid,))
    assert await jobs.claim("new", 1) == []
    assert (await row(pg_store, jid))["status"] == "failed"
    assert (await pg_store.get_run(rid))["status"] == "error"


@pytest.mark.asyncio
async def test_unique_enqueue_and_recurring_reschedule(pg_store):
    jobs = Jobs(pg_store)
    ids = await asyncio.gather(*(jobs.enqueue("recurring", unique_key="one",
                                              due_at=datetime(2000, 1, 1, tzinfo=UTC))
                                 for _ in range(10)))
    assert len(set(ids)) == 1
    [job] = await jobs.claim("worker", 1)
    await jobs.reschedule(job, 60, {"next": True})
    current = await row(pg_store, ids[0])
    assert current["status"] == "queued" and current["attempts"] == 0
    assert current["payload"] == {"next": True}
    assert await jobs.enqueue("recurring", unique_key="one",
                              due_at=datetime(2000, 1, 1, tzinfo=UTC)) == ids[0]


@pytest.mark.asyncio
async def test_runner_renews_and_cancellation_preserves_lease(pg_store):
    jobs = Jobs(pg_store)
    jid = await jobs.enqueue("test", due_at=datetime(2000, 1, 1, tzinfo=UTC))
    entered, release = asyncio.Event(), asyncio.Event()

    async def handler(job):
        entered.set()
        await release.wait()

    runner = Runner(pg_store, {"test": handler}, "worker", lease_s=1)
    task = asyncio.create_task(runner.run_once())
    await asyncio.wait_for(entered.wait(), 5)
    await asyncio.sleep(1.5)
    assert await jobs.claim("other", 1, lease_s=1) == []
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    current = await row(pg_store, jid)
    assert current["status"] == "leased" and current["lease_owner"] == "worker"
    assert current["lease_until"] is not None


@pytest.mark.asyncio
async def test_triage_claims_preserve_fingerprint_event_order_across_retry(pg_store):
    jobs = Jobs(pg_store)
    firing = AlertEvent(source="t", name="Alert", status="firing", fingerprint="fp",
                        starts_at=datetime.now(UTC))
    first_event = await pg_store.save_event(firing)
    later = firing.model_copy(update={"status": "resolved"})
    last_event = await pg_store.save_event(later)
    # Even inverted job enqueue times cannot invert the persisted event order.
    last = await jobs.enqueue("triage", payload={
        "event_id": last_event, "alert": later.model_dump(mode="json")},
        due_at=datetime(2000, 1, 1, tzinfo=UTC))
    first = await jobs.enqueue("triage", payload={
        "event_id": first_event, "alert": firing.model_dump(mode="json")},
        due_at=datetime(2000, 1, 1, tzinfo=UTC))
    [claimed] = await jobs.claim("one", 4)
    assert claimed["id"] == first
    assert await jobs.claim("two", 4) == []
    await jobs.retry(claimed, "one", "retry")
    assert await jobs.claim("two", 4) == []  # Later resolution waits through backoff.
    await pg_store._exec("UPDATE jobs SET due_at=now()-interval '1 second' WHERE id=%s", (first,))
    [retried] = await jobs.claim("two", 4)
    assert retried["id"] == first
    await jobs.mark_done(retried, "two")
    [resolved] = await jobs.claim("one", 4)
    assert resolved["id"] == last
