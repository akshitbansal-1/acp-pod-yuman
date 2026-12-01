from datetime import UTC, datetime

import pytest
from conftest import read_jsonl

from ops_copilot.adapters.sinks.file_incidents import FileIncidents
from ops_copilot.adapters.sinks.file_notifier import FileNotifier
from ops_copilot.db.incidents import IncidentStore
from ops_copilot.db.notifications import NotificationStore
from ops_copilot.models import AlertEvent, DeployEvent


def alert(fp="f1", status="firing"):
    return AlertEvent(source="t", status=status, name="A", fingerprint=fp,
                      starts_at=datetime.now(UTC), service="svc")


@pytest.mark.asyncio
async def test_incidents_open_dedup_note_resolve(pg_store, out_dir):
    p = IncidentStore(pg_store, FileIncidents({"dir": str(out_dir / "incidents")}))
    assert await p.find_open("f1") is None
    i1 = await p.open_or_get(alert())
    assert i1 == "INC-0001" and await p.open_or_get(alert()) == i1
    i2 = await p.open_or_get(alert("f2"))
    assert i2 != i1
    await p.post_note(i1, "hello note")
    assert "hello note" in (out_dir / "incidents" / i1 / "incident.md").read_text()
    await p.resolve(i1, "done")
    assert await p.find_open("f1") is None
    assert [i["id"] for i in await p.list_incidents("open")] == [i2]
    assert await p.open_or_get(alert()) not in (i1, i2)


@pytest.mark.asyncio
async def test_record_change_appends_jsonl(pg_store, out_dir):
    p = IncidentStore(pg_store, FileIncidents({"dir": str(out_dir / "incidents")}))
    await p.record_change(DeployEvent(source="t", service="s", track="pilot", version="v2",
                                     started_at=datetime.now(UTC)))
    rows = read_jsonl(out_dir / "changes" / "changes.jsonl")
    assert rows[0]["service"] == "s" and rows[0]["version"] == "v2"


@pytest.mark.asyncio
async def test_notifier_writes_md_and_jsonl(pg_store, out_dir):
    n = NotificationStore(pg_store, FileNotifier({"dir": str(out_dir / "notifications")}))
    await n.send("title one", "body one", "critical")
    await n.send("title two", "body two", "info")
    md = next((out_dir / "notifications").glob("*.md")).read_text()
    assert "· CRITICAL · title one" in md and md.index("title one") < md.index("title two")
    assert [r["title"] for r in read_jsonl(out_dir / "notifications/notifications.jsonl")] == [
        "title one", "title two"]


@pytest.mark.asyncio
async def test_store_events_runs_feedback(pg_store):
    s = pg_store
    e = DeployEvent(source="t", service="s", track="pilot", version="v2",
                    started_at=datetime.now(UTC))
    await IncidentStore(s).record_change(e)
    await s.save_event(alert())
    assert [x["kind"] for x in await s.list_events()] == ["alert", "deploy"]
    assert len(await s.list_events(kind="deploy", service="s")) == 1
    assert len(await s.recent_deploys(1)) == 1
    rid = await s.create_run("deploy_verify", "s")
    await s.update_run(rid, status="pass", data={"k": 1}, finished=True)
    r = await s.get_run(rid)
    assert r["status"] == "pass" and r["data"] == {"k": 1} and r["finished_at"]
    assert (await s.list_runs(status="pass"))[0]["id"] == rid
    await s.add_feedback(rid, "up", "nice")
