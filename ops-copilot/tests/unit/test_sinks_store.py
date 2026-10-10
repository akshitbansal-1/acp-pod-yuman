from datetime import UTC, datetime

from conftest import read_jsonl

from ops_copilot.adapters.sinks.file_incidents import FileIncidents
from ops_copilot.adapters.sinks.file_notifier import FileNotifier
from ops_copilot.models import AlertEvent, DeployEvent
from ops_copilot.store import Store


def alert(fp="f1", status="firing"):
    return AlertEvent(source="t", status=status, name="A", fingerprint=fp,
                      starts_at=datetime.now(UTC), service="svc")


def test_incidents_open_dedup_note_resolve(out_dir):
    p = FileIncidents({"dir": str(out_dir / "incidents")})
    assert p.find_open("f1") is None
    i1 = p.open_or_get(alert())
    assert i1 == "INC-0001" and p.open_or_get(alert()) == i1
    assert p.open_or_get(alert("f2")) == "INC-0002"
    p.post_note(i1, "hello note")
    assert "hello note" in (out_dir / "incidents/INC-0001/incident.md").read_text()
    p.resolve(i1, "done")
    assert p.find_open("f1") is None
    assert [i["id"] for i in p.list_incidents("open")] == ["INC-0002"]
    assert p.open_or_get(alert()) == "INC-0003"  # resolved fingerprint reopens as new incident


def test_record_change_appends_jsonl(out_dir):
    p = FileIncidents({"dir": str(out_dir / "incidents")})
    p.record_change(DeployEvent(source="t", service="s", track="pilot", version="v2",
                                started_at=datetime.now(UTC)))
    rows = read_jsonl(out_dir / "changes" / "changes.jsonl")
    assert rows[0]["service"] == "s" and rows[0]["version"] == "v2"


def test_notifier_writes_md_and_jsonl(out_dir):
    n = FileNotifier({"dir": str(out_dir / "notifications")})
    n.send("title one", "body one", "critical")
    n.send("title two", "body two", "info")
    md = next((out_dir / "notifications").glob("*.md")).read_text()
    assert "· CRITICAL · title one" in md and md.index("title one") < md.index("title two")
    assert [r["title"] for r in read_jsonl(out_dir / "notifications/notifications.jsonl")] == [
        "title one", "title two"]


def test_store_events_runs_feedback(tmp_path):
    s = Store(str(tmp_path / "t.db"))
    e = DeployEvent(source="t", service="s", track="pilot", version="v2",
                    started_at=datetime.now(UTC))
    s.save_event(e)
    s.save_event(alert())
    assert [x["kind"] for x in s.list_events()] == ["alert", "deploy"]
    assert len(s.list_events(kind="deploy", service="s")) == 1
    assert len(s.recent_deploys(1)) == 1
    rid = s.create_run("deploy_verify", "s")
    s.update_run(rid, status="pass", data={"k": 1}, finished=True)
    r = s.get_run(rid)
    assert r["status"] == "pass" and r["data"] == {"k": 1} and r["finished_at"]
    assert s.list_runs(status="pass")[0]["id"] == rid
    s.add_feedback(rid, "up", "nice")
