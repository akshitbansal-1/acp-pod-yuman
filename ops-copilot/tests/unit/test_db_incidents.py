import asyncio
import json
from datetime import UTC, datetime

import pytest

from ops_copilot.adapters.sinks.file_incidents import FileIncidents
from ops_copilot.adapters.sinks.file_notifier import FileNotifier
from ops_copilot.db.incidents import IncidentStore
from ops_copilot.db.notifications import NotificationStore
from ops_copilot.db.store import Store
from ops_copilot.models import AlertEvent, DeployEvent


@pytest.fixture
def alert():
    return AlertEvent(source="test", status="firing", name="Alert", fingerprint="same",
                      service="app", starts_at=datetime.now(UTC))


@pytest.mark.asyncio
async def test_incident_dedup_resolution_and_mirror(pg_store, tmp_path, alert):
    adapter = FileIncidents({"dir": str(tmp_path / "incidents")})
    incidents = IncidentStore(pg_store, adapter)
    ids = await asyncio.gather(*(incidents.open_or_get(alert) for _ in range(10)))
    assert len(set(ids)) == 1
    iid = ids[0]
    assert len(await incidents.list_incidents("open")) == 1
    assert [p.name for p in adapter.dir.iterdir()] == [iid]

    run_id = await pg_store.create_run("triage_alert", "app")
    await incidents.post_note(iid, "context", run_id=run_id)
    await incidents.post_note(iid, "context", run_id=run_id)
    notes = await pg_store._exec("SELECT * FROM incident_notes WHERE incident_id=%s", (iid,))
    assert len(notes) == 1
    await incidents.resolve(iid, "fixed")
    assert (await incidents.list_incidents())[0]["status"] == "resolved"
    folder = adapter.dir / iid
    assert "## Resolved" in (folder / "incident.md").read_text()
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    await incidents.mirror(iid)
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before
    assert await incidents.open_or_get(alert) != iid


@pytest.mark.asyncio
async def test_record_change_and_repeated_mirror(pg_store, tmp_path):
    adapter = FileIncidents({"dir": str(tmp_path / "incidents")})
    incidents = IncidentStore(pg_store, adapter)
    event = DeployEvent(source="test", service="app", track="pilot", version="v2",
                        revision="abc", started_at=datetime.now(UTC))
    await incidents.record_change(event)
    assert await pg_store.recent_deploys() == [event.model_dump(mode="json")]
    before = adapter.changes.read_bytes()
    assert json.loads(before) == {"service": "app", "track": "pilot", "version": "v2",
                                  "revision": "abc", "source": "test",
                                  "started_at": event.started_at.isoformat()}
    await incidents.mirror_changes()
    assert adapter.changes.read_bytes() == before


@pytest.mark.asyncio
async def test_notification_delivery_and_error(pg_store, tmp_path):
    adapter = FileNotifier({"dir": str(tmp_path / "notifications")})
    notifications = NotificationStore(pg_store, adapter)
    for _ in range(2):
        assert await notifications.send("title", "body", "warning", "stable") == "stable"
    rows = await pg_store._exec("SELECT * FROM notifications")
    assert len(rows) == 1 and rows[0]["delivered_at"] is not None
    assert len((adapter.dir / "notifications.jsonl").read_text().splitlines()) == 1
    before = {p.name: p.read_bytes() for p in adapter.dir.iterdir()}
    await notifications.deliver("stable")
    assert {p.name: p.read_bytes() for p in adapter.dir.iterdir()} == before

    class BrokenMirror:
        def mirror(self, rows):
            raise OSError("failed")

    with pytest.raises(RuntimeError, match="notification mirror failed"):
        await NotificationStore(pg_store, BrokenMirror()).send("bad", "body", "warning", "bad")
    [failed] = await pg_store._exec("SELECT * FROM notifications WHERE id=%s", ("bad",))
    assert failed["delivered_at"] is None
    assert failed["delivery_error"] == "OSError"


@pytest.mark.asyncio
async def test_bound_transaction_rollback_has_no_mirrors(pg_store, tmp_path, alert):
    incident_adapter = FileIncidents({"dir": str(tmp_path / "incidents")})
    notification_adapter = FileNotifier({"dir": str(tmp_path / "notifications")})
    with pytest.raises(RuntimeError):
        async with pg_store.pool.connection() as conn:
            async with conn.transaction():
                bound = Store(pg_store.pool, conn)
                await IncidentStore(bound, incident_adapter).open_or_get(alert)
                await NotificationStore(bound, notification_adapter).send(
                    "title", "body", "warning", "rollback")
                raise RuntimeError("rollback")
    assert await pg_store._exec("SELECT * FROM incidents") == []
    assert await pg_store._exec("SELECT * FROM notifications") == []
    assert not incident_adapter.dir.exists()
    assert not notification_adapter.dir.exists()
