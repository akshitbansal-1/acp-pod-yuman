from datetime import UTC, datetime

import pytest

from ops_copilot.db.migrate import migrate
from ops_copilot.models import AlertEvent, DeployEvent


@pytest.mark.asyncio
async def test_migrations_idempotent_and_test_schema_empty(pg_store, database_url):
    await migrate(database_url)
    assert await pg_store._exec("SELECT version FROM schema_migrations") == [
        {"version": "001_init.sql"}, {"version": "002_profiles.sql"},
        {"version": "003_capture.sql"}]
    assert await pg_store.list_events() == []
    assert await pg_store.list_runs() == []
    tables = await pg_store._exec(
        "SELECT tablename FROM pg_tables WHERE schemaname=current_schema()")
    assert {r["tablename"] for r in tables} == {
        "schema_migrations", "events", "changes", "runs", "verify_rounds", "jobs", "incidents",
        "incident_notes", "notifications", "feedback", "llm_usage", "dag_alerts", "profiles",
        "capture_cursors", "capture_status",
    }


@pytest.mark.asyncio
async def test_postgres_events_runs_usage_and_dag_alerts(pg_store):
    e = DeployEvent(source="argocd", service="s", track="pilot", version="v2",
                    started_at=datetime.now(UTC))
    eid = await pg_store.save_event(e)
    assert (await pg_store.list_events(kind="deploy", service="s"))[0]["id"] == eid
    assert await pg_store.recent_deploys() == []  # Only recorded changes belong in the timeline.
    await pg_store._exec(
        "INSERT INTO changes(event_id, kind, service, at) VALUES (%s,'deploy','s',%s)",
        (eid, e.started_at))
    assert (await pg_store.recent_deploys())[0]["version"] == "v2"
    rid = await pg_store.create_run("deploy_verify", "s", trigger_event_id=eid)
    await pg_store.update_run(rid, "pass", {"verdict": "pass"}, finished=True, evidence_seq=3)
    run = await pg_store.get_run(rid)
    assert run["status"] == run["verdict"] == "pass"
    assert run["evidence_seq"] == 3 and run["finished_at"] is not None
    await pg_store.add_feedback(rid, "up")
    await pg_store.record_llm_run(rid)
    assert await pg_store.llm_runs_today() == 1
    assert len(await pg_store.list_runs(playbook="deploy_verify", service="s", status="pass")) == 1
    alert = AlertEvent(source="dag_watch", status="firing", name="DagTaskStuck",
                       fingerprint="fp", starts_at=datetime.now(UTC))
    await pg_store.dag_alert_save(alert, alert.starts_at)
    assert await pg_store.dag_alert_emitted_at("fp") == alert.starts_at
    assert await pg_store.dag_alerts_active() == [alert]
    await pg_store.dag_alert_clear("fp")
    assert await pg_store.dag_alerts_active() == []


@pytest.mark.asyncio
async def test_lists_preserve_insertion_order_when_timestamps_move_back(pg_store):
    event = DeployEvent(source="t", service="s", track="pilot", version="v2",
                        started_at=datetime.now(UTC))
    await pg_store.save_event(event)
    latest = await pg_store.save_event(event)
    await pg_store._exec("UPDATE events SET received_at=now()-interval '1 day' WHERE id=%s",
                         (latest,))
    assert (await pg_store.list_events())[0]["id"] == latest
    await pg_store.create_run("deploy_verify", "s")
    newest_run = await pg_store.create_run("deploy_verify", "s")
    await pg_store._exec("UPDATE runs SET created_at=now()-interval '1 day' WHERE id=%s",
                         (newest_run,))
    assert (await pg_store.list_runs())[0]["id"] == newest_run
    assert "seq" not in await pg_store.get_run(newest_run)
