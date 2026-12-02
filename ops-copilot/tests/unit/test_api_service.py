"""API service (ops_copilot.api): every endpoint, pagination, 404s, feedback, easter eggs."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from conftest import seed_profile
from httpx import ASGITransport, AsyncClient
from psycopg.types.json import Jsonb

from ops_copilot.api.app import create_app
from ops_copilot.settings import Settings

T0 = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)


@pytest_asyncio.fixture
async def api(config_dir, database_url, monkeypatch):
    monkeypatch.delenv("OPS_EASTER_EGGS", raising=False)
    settings = Settings(database_url=database_url, config_dir=str(config_dir), local=True,
                        dev=False, tick_s=3600)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            c.db = app.state.store._exec
            yield c


async def add_profile(db, valid=True, errors=()):
    await db("INSERT INTO profiles(kind,name,source,path,ref,content_hash,spec,valid,errors) "
             "VALUES('ServiceProfile','dummy-adserver','gitops',"
             "'apps/dummy-adserver/ops-profile.yaml','sha1',%s,%s,%s,%s)",
             (uuid.uuid4().hex, Jsonb(seed_profile()), valid, Jsonb(list(errors))))


async def add_change(db, version, at, service="dummy-adserver", kind="deploy"):
    rows = await db("INSERT INTO changes(kind,service,track,version,at) "
                    "VALUES(%s,%s,'pilot',%s,%s) RETURNING id", (kind, service, version, at))
    return rows[0]["id"]


async def add_run(db, status, service="dummy-adserver", playbook="deploy_verify", data=None):
    rid = uuid.uuid4().hex[:12]
    await db("INSERT INTO runs(id,playbook,service,status,verdict,data) "
             "VALUES(%s,%s,%s,%s,%s,%s)",
             (rid, playbook, service, status, status if status in ("pass", "warn", "fail")
              else None, Jsonb(data or {"rounds": [], "verdict": status})))
    return rid


async def add_incident(db, n, status="open", opened_at=T0, service="dummy-adserver"):
    iid = f"INC-{n:04d}"
    await db("INSERT INTO incidents(id,name,fingerprint,severity,service,status,opened_at,alert) "
             "VALUES(%s,'DeployVerificationFailed',%s,'critical',%s,%s,%s,%s)",
             (iid, f"fp{n}", service, status, opened_at, Jsonb({"source": "deploy_verify"})))
    return iid


@pytest.mark.asyncio
async def test_health_ready_and_openapi(api):
    assert (await api.get("/healthz")).json() == {"ok": True}
    assert (await api.get("/readyz")).json() == {"ok": True}
    paths = (await api.get("/openapi.json")).json()["paths"]
    assert "/api/runs/{run_id}" in paths and "/api/teapot" not in paths


@pytest.mark.asyncio
async def test_openapi_needs_no_database():
    schema = create_app().openapi()
    assert "RunDetail" in schema["components"]["schemas"]


@pytest.mark.asyncio
async def test_services_list_and_detail(api):
    assert (await api.get("/api/services")).json() == []
    await add_profile(api.db)
    await add_change(api.db, "v2", T0)
    rid = await add_run(api.db, "fail")
    await add_incident(api.db, 1)
    [svc] = (await api.get("/api/services")).json()
    assert svc["name"] == "dummy-adserver" and svc["owner"] == "serving"
    assert (svc["last_version"], svc["last_run_id"], svc["last_run_status"],
            svc["open_incidents"]) == ("v2", rid, "fail", 1)

    detail = (await api.get("/api/services/dummy-adserver")).json()
    assert detail["valid"] and detail["resolve_error"] is None
    assert detail["resolved"]["verify"]["warmup_s"] == 120          # lab override applied
    assert "p99_latency" in detail["resolved"]["signals"]
    assert [r["id"] for r in detail["runs"]] == [rid]
    assert len(detail["history"]) == 1 and detail["history"][0]["is_latest"]
    assert (await api.get("/api/services/nope")).status_code == 404


@pytest.mark.asyncio
async def test_invalid_profile_shows_errors_without_resolving(api):
    await add_profile(api.db, valid=False, errors=["spec.foo: extra field"])
    detail = (await api.get("/api/services/dummy-adserver")).json()
    assert detail["errors"] == ["spec.foo: extra field"] and detail["resolved"] is None


@pytest.mark.asyncio
async def test_changes_filter_and_pagination(api):
    ids = [await add_change(api.db, f"v{i}", T0 + timedelta(minutes=i)) for i in range(5)]
    await add_change(api.db, "x", T0, service="other")
    page = (await api.get("/api/changes?service=dummy-adserver&limit=2")).json()
    assert [c["id"] for c in page] == [ids[4], ids[3]]
    nxt = (await api.get(f"/api/changes?service=dummy-adserver&limit=2&before={ids[3]}")).json()
    assert [c["id"] for c in nxt] == [ids[2], ids[1]]
    since = (T0 + timedelta(minutes=3)).isoformat().replace("+00:00", "Z")
    assert len((await api.get("/api/changes", params={"since": since})).json()) == 2


@pytest.mark.asyncio
async def test_runs_list_keeps_v1_fields_and_paginates(api):
    ids = [await add_run(api.db, "pass") for _ in range(3)]
    runs = (await api.get("/api/runs?playbook=deploy_verify&service=dummy-adserver")).json()
    assert [r["id"] for r in runs] == ids[::-1]
    assert {"status", "started_at", "data", "playbook", "service"} <= runs[0].keys()
    assert runs[0]["data"]["verdict"] == "pass"
    nxt = (await api.get(f"/api/runs?before={ids[2]}&limit=1")).json()
    assert [r["id"] for r in nxt] == [ids[1]]
    assert (await api.get("/api/runs?status=error")).json() == []


@pytest.mark.asyncio
async def test_run_detail_rounds_notes_feedback_streak(api):
    await add_run(api.db, "fail")
    passes = [await add_run(api.db, "pass") for _ in range(3)]
    rid = passes[-1]
    await api.db("INSERT INTO verify_rounds(run_id,n,at,status,results) VALUES (%s,1,%s,'pass',%s)",
                 (rid, T0, Jsonb([{"check": "pilot_vs_master", "status": "pass",
                                   "data": {"signals": {"p99_latency": {"pilot": 0.1,
                                                                         "master": 0.1}}}}])))
    iid = await add_incident(api.db, 7)
    await api.db("INSERT INTO incident_notes(incident_id,kind,run_id,markdown) "
                 "VALUES(%s,'ai',%s,'## AI investigation')", (iid, rid))
    assert (await api.post("/api/feedback", json={"run_id": rid, "rating": "up",
                                                  "comment": "nice"})).status_code == 201
    run = (await api.get(f"/api/runs/{rid}")).json()
    assert [r["n"] for r in run["rounds"]] == [1]
    assert run["rounds"][0]["results"][0]["data"]["signals"]["p99_latency"]["pilot"] == 0.1
    assert run["notes"][0]["incident_id"] == iid and run["notes"][0]["kind"] == "ai"
    assert run["feedback"][0]["rating"] == "up"
    assert run["pass_streak"] == 3
    assert (await api.get("/api/runs/nope")).status_code == 404


@pytest.mark.asyncio
async def test_run_detail_falls_back_to_data_rounds(api):
    rid = await add_run(api.db, "done", playbook="triage_alert",
                        data={"rounds": [{"n": 1, "at": "t", "status": "pass", "results": []}]})
    run = (await api.get(f"/api/runs/{rid}")).json()
    assert run["rounds"][0]["n"] == 1 and run["pass_streak"] == 0


@pytest.mark.asyncio
async def test_feedback_validation(api):
    rid = await add_run(api.db, "pass")
    bad = await api.post("/api/feedback", json={"run_id": rid, "rating": "meh"})
    assert bad.status_code == 422
    missing = await api.post("/api/feedback", json={"run_id": "nope", "rating": "up"})
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_incidents_list_detail_and_pagination(api):
    ids = [await add_incident(api.db, n, opened_at=T0 + timedelta(minutes=n)) for n in (1, 2, 3)]
    await api.db("INSERT INTO incident_notes(incident_id,kind,markdown) VALUES (%s,'context','a'),"
                 "(%s,'resolve','b')", (ids[0], ids[0]))
    listed = (await api.get("/api/incidents")).json()
    assert [i["id"] for i in listed] == ids[::-1]
    assert {"name", "status", "opened_at"} <= listed[0].keys()          # run.py reads these
    nxt = (await api.get(f"/api/incidents?before={ids[2]}&limit=1")).json()
    assert [i["id"] for i in nxt] == [ids[1]]
    detail = (await api.get(f"/api/incidents/{ids[0]}")).json()
    assert [n["kind"] for n in detail["notes"]] == ["context", "resolve"]
    assert detail["alert"]["source"] == "deploy_verify"
    assert (await api.get("/api/incidents/INC-9999")).status_code == 404


@pytest.mark.asyncio
async def test_notifications_and_events(api):
    for n in range(3):
        await api.db("INSERT INTO notifications(id,title,severity,markdown,created_at) "
                     "VALUES(%s,%s,'info','m',%s)", (f"n{n}", f"t{n}", T0 + timedelta(minutes=n)))
    page = (await api.get("/api/notifications?limit=2")).json()
    assert [n["id"] for n in page] == ["n2", "n1"]
    assert [n["id"] for n in (await api.get("/api/notifications?before=n1")).json()] == ["n0"]
    await api.db("INSERT INTO events(id,type,source,service,time,envelope) "
                 "VALUES('e1','deploy','argocd','dummy-adserver',%s,%s)",
                 (T0, Jsonb({"kind": "deploy", "version": "v2"})))
    [event] = (await api.get("/api/events?kind=deploy")).json()
    assert event["id"] == "e1" and event["version"] == "v2"


@pytest.mark.asyncio
async def test_events_include_capture_envelopes_and_legacy_rows(api):
    legacy = {"kind": "deploy", "version": "v1", "id": "wrong", "service": "wrong"}
    captured = {
        "id": "envelope-id", "type": "ops.deploy.v1",
        "data": {"kind": "deploy", "version": "v2", "id": "wrong", "service": "wrong"},
    }
    for event_id, kind, service, body in (
        ("old", "deploy", "dummy-adserver", legacy),
        ("new", "ops.deploy.v1", "dummy-adserver", captured),
        ("other", "ops.deploy.v1", "another-service", captured),
        ("alert", "ops.alert.v1", "dummy-adserver", {"data": {"kind": "alert"}}),
    ):
        await api.db("INSERT INTO events(id,type,source,service,time,envelope) "
                     "VALUES(%s,%s,'capture',%s,%s,%s)",
                     (event_id, kind, service, T0, Jsonb(body)))
    url = "/api/events?kind=deploy&service=dummy-adserver"
    page = (await api.get(url + "&limit=1")).json()
    assert page == [{"kind": "deploy", "version": "v2", "id": "new",
                     "service": "dummy-adserver"}]
    page = (await api.get(url + "&before=new")).json()
    assert page == [{"kind": "deploy", "version": "v1", "id": "old",
                     "service": "dummy-adserver"}]


@pytest.mark.asyncio
async def test_system(api):
    await api.db("INSERT INTO jobs(id,kind,due_at) VALUES('j1','verify_round',"
                 "now() - interval '1 minute'),('j2','verify_round',now() + interval '1 hour')")
    system = (await api.get("/api/system")).json()
    assert system["jobs"] == [{"kind": "verify_round", "status": "queued", "n": 2}]
    assert system["oldest_due_job_age_s"] > 0
    assert system["llm_mode"] == "fake" and system["llm_runs_today"] == 0
    assert system["easter_eggs"] is True
    assert system["capture"] is None and system["consumer_lag"] is None


@pytest.mark.asyncio
async def test_teapot_and_mood_header(api):
    r = await api.get("/api/teapot")
    assert r.status_code == 418 and "teapot" in r.json()["detail"]
    assert (await api.get("/healthz")).headers["X-Ops-Copilot-Mood"] == "calm"


@pytest.mark.asyncio
async def test_mood_reflects_open_incidents(api):
    for n in range(3):
        await add_incident(api.db, n + 1)
    assert (await api.get("/healthz")).headers["X-Ops-Copilot-Mood"] == "concerned"


@pytest.mark.asyncio
async def test_eggs_off_removes_api_eggs(api, monkeypatch):
    monkeypatch.setenv("OPS_EASTER_EGGS", "0")
    assert (await api.get("/api/teapot")).status_code == 404
    r = await api.get("/api/system")
    assert r.json()["easter_eggs"] is False and "X-Ops-Copilot-Mood" not in r.headers
