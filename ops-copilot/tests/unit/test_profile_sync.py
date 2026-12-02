"""Profile versioning, deploy selection and durable sync against real Postgres."""
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
import respx
import yaml

from ops_copilot.config import Config
from ops_copilot.connectors.prometheus import PrometheusConnector
from ops_copilot.context import build_context
from ops_copilot.db.jobs import Jobs
from ops_copilot.db.profiles import Profiles
from ops_copilot.models import CheckResult, DeployEvent
from ops_copilot.profiles.sources.base import ProfileDoc
from ops_copilot.profiles.sync import ProfileSync
from ops_copilot.settings import Settings

PATH = "apps/example/ops-profile.yaml"


def document(delay=300):
    return {
        "apiVersion": "ops-copilot.io/v1", "kind": "ServiceProfile",
        "metadata": {"name": "example", "owner": "serving"},
        "spec": {
            "extends": "rtb_serving", "match": {"namespace": "example", "app": "example"},
            "vars": {
                "selector": 'namespace="example",app="example"', "window": "5m",
                "requests_metric": "requests_total", "latency_metric": "duration_seconds",
                "bids_metric": "bids_total", "bid_requests_metric": "bid_requests_total",
                "timeouts_metric": "timeouts_total",
            },
            "verification": {"initialDelaySeconds": delay},
        },
    }


def doc(data=None, ref="commit-1"):
    return ProfileDoc("gitops", PATH, ref, yaml.safe_dump(document() if data is None else data))


class FakeSource:
    name = "gitops"

    def __init__(self, docs):
        self.docs = docs
        self.error = None
        self.at = None
        self.reads = []

    async def list_all(self):
        if self.error:
            raise self.error
        return self.docs

    async def read_at(self, path, ref):
        self.reads.append((path, ref))
        if isinstance(self.at, Exception):
            raise self.at
        return self.at


@pytest.fixture
def sync_context(config_dir, pg_store):
    prom = SimpleNamespace(query=AsyncMock(return_value=[{"metric": {"track": "pilot"}}]))
    return SimpleNamespace(config=Config(str(config_dir)), store=pg_store,
                           jobs=Jobs(pg_store), connectors={"prometheus": prom})


@pytest_asyncio.fixture
async def deploy_context(config_dir, database_url):
    ctx = await build_context(Settings(config_dir=str(config_dir), database_url=database_url,
                                       local=False, dev=False, tick_s=3600))
    try:
        yield ctx
    finally:
        await ctx.store.pool.close()


def event(revision=None):
    return DeployEvent(source="argocd", service="example", track="pilot", version="v2",
                       revision=revision, started_at=datetime.now(UTC))


async def test_sync_new_changed_unchanged_deleted(sync_context):
    source = FakeSource([doc()])
    sync = ProfileSync(sync_context, {"gitops": source})
    assert await sync.sync_once() == []
    [first] = await Profiles(sync_context.store).latest()
    assert first["valid"] and first["ref"] == "commit-1"
    assert sync_context.config.resolve_service({"namespace": "example", "app": "example"})
    queries = sync_context.connectors["prometheus"].query.call_count
    source.docs = [doc(ref="commit-2")]
    await sync.sync_once()
    assert sync_context.connectors["prometheus"].query.call_count == queries
    [unchanged] = await Profiles(sync_context.store).latest()
    assert unchanged["id"] == first["id"]
    assert unchanged["ref"] == "commit-2"
    source.docs = [doc(document(17), "commit-3")]
    await sync.sync_once()
    [changed] = await Profiles(sync_context.store).latest()
    assert changed["id"] != first["id"]
    assert sync_context.config.resolved["example"].verify["warmup_s"] == 17
    [count] = await sync_context.store._exec("SELECT count(*) AS n FROM profiles")
    assert count["n"] == 2
    source.docs = []
    await sync.sync_once()
    assert await Profiles(sync_context.store).latest() == []
    assert "example" not in sync_context.config.resolved
    assert sync_context.config.resolve_service({"namespace": "example", "app": "example"}) is None
    assert await sync.for_deploy(event()) == (None, None, [])


async def test_invalid_latest_keeps_valid_alert_match_and_rejects_deploy(sync_context):
    source = FakeSource([doc()])
    sync = ProfileSync(sync_context, {"gitops": source})
    await sync.sync_once()
    invalid = document()
    invalid["spec"]["unknownField"] = True
    source.docs = [doc(invalid, "bad-commit")]
    await sync.sync_once()
    [latest] = await Profiles(sync_context.store).latest()
    assert not latest["valid"]
    assert "unknownField" in " ".join(latest["errors"])
    assert sync_context.config.resolve_service({"namespace": "example", "app": "example"})
    assert sync_context.config.resolved["example"].verify["warmup_s"] == 300
    service, ref, errors = await sync.for_deploy(event())
    assert service is None and ref["ref"] == "bad-commit"
    assert "unknownField" in " ".join(errors)


@respx.mock
async def test_invalid_promql_stored_as_validation_error(sync_context):
    sync_context.connectors["prometheus"] = PrometheusConnector({"url": "http://prom"})
    route = respx.get("http://prom/api/v1/query").mock(return_value=httpx.Response(
        422, json={"status": "error", "error": "invalid expression"}))
    sync = ProfileSync(sync_context, {"gitops": FakeSource([doc()])})
    assert await sync.sync_once() == []
    [latest] = await Profiles(sync_context.store).latest()
    assert route.called and not latest["valid"]
    assert all("query failed" in error for error in latest["errors"])
    assert "example" not in sync_context.config.resolved
    service, _, errors = await sync.for_deploy(event())
    assert service is None and errors


async def test_exact_revision_wins_without_changing_latest(sync_context):
    source = FakeSource([doc()])
    sync = ProfileSync(sync_context, {"gitops": source})
    await sync.sync_once()
    source.at = doc(document(17), "deploy-sha")
    service, ref, errors = await sync.for_deploy(event("deploy-sha"))
    assert not errors and service.verify["warmup_s"] == 17
    assert ref == {"source": "gitops", "path": PATH, "ref": "deploy-sha"}
    assert source.reads == [(PATH, "deploy-sha")]
    assert sync_context.config.resolved["example"].verify["warmup_s"] == 300
    [latest] = await Profiles(sync_context.store).latest()
    assert latest["ref"] == "commit-1"


@pytest.mark.parametrize("read_result", [None, RuntimeError("revision unavailable")])
async def test_revision_fallback_records_note(sync_context, read_result):
    source = FakeSource([doc()])
    source.at = read_result
    sync = ProfileSync(sync_context, {"gitops": source})
    await sync.sync_once()
    service, ref, errors = await sync.for_deploy(event("other-repo-sha"))
    assert not errors and service.verify["warmup_s"] == 300
    assert ref["ref"] == "commit-1" and "latest synced profile" in ref["note"]


async def test_source_outage_keeps_profiles_usable_and_recovers(sync_context, caplog):
    source = FakeSource([doc()])
    sync = ProfileSync(sync_context, {"gitops": source})
    await sync.sync_once()
    source.error = RuntimeError("Gitea unavailable")
    errors = await sync.sync_once()
    assert errors == ["gitops: RuntimeError"]
    assert "profile_sync failed" in caplog.text and "retry" in caplog.text
    assert "example" in sync_context.config.resolved
    service, ref, errors = await sync.for_deploy(event())
    assert service and not errors and ref["ref"] == "commit-1"
    source.error = None
    source.docs = [doc(document(23), "recovered")]
    assert await sync.sync_once() == []
    [latest] = await Profiles(sync_context.store).latest()
    assert latest["ref"] == "recovered"
    assert sync_context.config.resolved["example"].verify["warmup_s"] == 23


@pytest.mark.parametrize("outage", [False, True])
async def test_recurring_job_reschedules_unique_row(sync_context, outage):
    source = FakeSource([doc()])
    if outage:
        source.error = RuntimeError("down")
    sync = ProfileSync(sync_context, {"gitops": source})
    jid = await sync_context.jobs.enqueue("profile_sync", unique_key="profile_sync")
    [job] = await sync_context.jobs.claim("worker", 1)
    before = datetime.now(UTC)
    await sync.run(job, "worker")
    after = datetime.now(UTC)
    [row] = await sync_context.store._exec("SELECT * FROM jobs WHERE id=%s", (jid,))
    assert row["status"] == "queued" and row["attempts"] == 0
    assert row["lease_owner"] is None and row["lease_until"] is None
    assert before + timedelta(seconds=120) <= row["due_at"] <= after + timedelta(seconds=120)
    assert row["payload"]["errors"] == (["gitops: RuntimeError"] if outage else [])
    assert await sync_context.jobs.enqueue("profile_sync", unique_key="profile_sync") == jid
    [count] = await sync_context.store._exec("SELECT count(*) AS n FROM jobs")
    assert count["n"] == 1


async def test_invalid_exact_revision_returns_errors_instead_of_latest(sync_context):
    source = FakeSource([doc()])
    sync = ProfileSync(sync_context, {"gitops": source})
    await sync.sync_once()
    invalid = document()
    invalid["spec"]["unexpectedAtRevision"] = True
    source.at = doc(invalid, "invalid-sha")
    service, ref, errors = await sync.for_deploy(event("invalid-sha"))
    assert service is None and ref["ref"] == "invalid-sha"
    assert "unexpectedAtRevision" in " ".join(errors)
    assert "note" not in ref
    assert sync_context.config.resolved["example"].verify["warmup_s"] == 300


async def test_sync_lost_lease_does_not_persist_or_reschedule(sync_context):
    sync = ProfileSync(sync_context, {"gitops": FakeSource([doc()])})
    jid = await sync_context.jobs.enqueue("profile_sync", unique_key="profile_sync")
    [old] = await sync_context.jobs.claim("old", 1)
    await sync_context.store._exec(
        "UPDATE jobs SET lease_until=now()-interval '1 second' WHERE id=%s", (jid,))
    [new] = await sync_context.jobs.claim("new", 1)
    await sync.run(old, "old")
    assert await Profiles(sync_context.store).latest() == []
    [current] = await sync_context.store._exec("SELECT * FROM jobs WHERE id=%s", (jid,))
    assert current["status"] == "leased" and current["lease_owner"] == "new"
    assert current["attempts"] == new["attempts"]


@pytest.mark.parametrize("invalid", ["unknown-latest", "unknown-revision", "kind", "name"])
async def test_invalid_profile_creates_error_run_without_escaping(deploy_context, invalid):
    ctx = deploy_context
    row = ctx.profiles.index["dummy-adserver"]
    data = deepcopy(row["spec"])
    expected = "unknownDeployField"
    if invalid == "kind":
        data = {"apiVersion": "ops-copilot.io/v1", "kind": "DagWatchList", "spec": {"dags": []}}
        expected = "kind/name"
    elif invalid == "name":
        data["metadata"]["name"] = "another-service"
        expected = "kind/name"
    else:
        data["spec"]["unknownDeployField"] = True
    invalid_doc = ProfileDoc("gitops", row["path"], "invalid-sha", yaml.safe_dump(data))
    source = ctx.profiles.sources["gitops"]
    source.read_at = AsyncMock(return_value=invalid_doc)
    revision = "invalid-sha"
    if invalid == "unknown-latest":
        source.list_all = AsyncMock(return_value=[invalid_doc])
        await ctx.profiles.sync_once()
        revision = None
    deploy = DeployEvent(source="argocd", service="dummy-adserver", track="pilot",
                         version="v2", revision=revision, started_at=datetime.now(UTC))
    eid = await ctx.store.save_event(deploy)
    await ctx.deploy_verify.on_deploy(deploy, eid)
    [run] = await ctx.store.list_runs(playbook="deploy_verify", service="dummy-adserver")
    assert run["status"] == "error" and expected in run["data"]["error"]
    assert run["finished_at"] is not None and run["data"]["rounds"] == []
    assert run["profile_ref"]["ref"] == "invalid-sha"
    assert await ctx.store._exec("SELECT * FROM jobs WHERE run_id=%s", (run["id"],)) == []


@pytest.mark.parametrize("shape,expected", [
    ("metadata", "metadata"), ("name", "name"),
    ("document", "unknown profile kind"), ("kind", "unhashable"),
])
async def test_malformed_latest_keeps_known_identity_and_creates_error_run(
        deploy_context, shape, expected):
    ctx = deploy_context
    original = ctx.profiles.index["dummy-adserver"]
    data = deepcopy(original["spec"])
    if shape == "metadata":
        data["metadata"] = "bad"
    elif shape == "name":
        data["metadata"]["name"] = ["bad"]
    elif shape == "kind":
        data["kind"] = ["bad"]
    else:
        data = ["bad"]
    malformed = ProfileDoc("gitops", original["path"], "malformed-sha", yaml.safe_dump(data))
    ctx.profiles.sources["gitops"].list_all = AsyncMock(return_value=[malformed])
    await ctx.profiles.sync_once()
    [latest] = await Profiles(ctx.store).latest()
    assert not latest["valid"] and expected in " ".join(latest["errors"])
    assert ctx.profiles.index["dummy-adserver"]["id"] == latest["id"]
    assert ctx.config.resolve_service({"namespace": "adserver", "app": "dummy-adserver"})
    deploy = DeployEvent(source="argocd", service="dummy-adserver", track="pilot",
                         version="v2", started_at=datetime.now(UTC))
    eid = await ctx.store.save_event(deploy)
    await ctx.deploy_verify.on_deploy(deploy, eid)
    [run] = await ctx.store.list_runs(playbook="deploy_verify", service="dummy-adserver")
    assert run["status"] == "error" and expected in run["data"]["error"]
    assert run["profile_ref"]["ref"] == "malformed-sha"
    assert await ctx.store._exec("SELECT * FROM jobs WHERE run_id=%s", (run["id"],)) == []


async def test_run_snapshot_survives_profile_change_between_creation_and_round(deploy_context):
    ctx = deploy_context
    row = ctx.profiles.index["dummy-adserver"]
    original = deepcopy(row["spec"])
    original["spec"]["verification"] = {
        "initialDelaySeconds": 0, "periodSeconds": 45, "rounds": 3,
        "failureThreshold": 2, "minCanaryRps": 5,
        "checks": ["pilot_vs_master", "new_error_logs", "pod_health"],
    }
    source = ctx.profiles.sources["gitops"]
    source.read_at = AsyncMock(return_value=ProfileDoc(
        "gitops", row["path"], "deploy-sha", yaml.safe_dump(original)))
    deploy = DeployEvent(source="argocd", service="dummy-adserver", track="pilot",
                         version="v2", revision="deploy-sha", started_at=datetime.now(UTC))
    eid = await ctx.store.save_event(deploy)
    await ctx.deploy_verify.on_deploy(deploy, eid)
    [run] = await ctx.store.list_runs(playbook="deploy_verify", service="dummy-adserver")
    snapshot = deepcopy(run["profile_snapshot"])
    assert run["profile_ref"] == {"source": "gitops", "path": row["path"], "ref": "deploy-sha"}
    assert snapshot["verify"] == {
        "warmup_s": 0, "interval_s": 45, "rounds": 3, "fail_after_consecutive": 2,
    }
    changed = deepcopy(original)
    changed["spec"]["verification"].update({
        "initialDelaySeconds": 900, "periodSeconds": 999, "rounds": 1,
        "failureThreshold": 1, "checks": ["pod_health"],
    })
    source.list_all = AsyncMock(return_value=[ProfileDoc(
        "gitops", row["path"], "newer-sha", yaml.safe_dump(changed))])
    await ctx.profiles.sync_once()
    assert ctx.config.resolved["dummy-adserver"].verify["warmup_s"] == 900
    checks = {name: SimpleNamespace(name=name, run=AsyncMock(return_value=CheckResult(
        check=name, status="pass", summary="healthy"))) for name in snapshot["deploy_checks"]}
    ctx.deploy_verify.checks = checks
    [job] = await ctx.jobs.claim(ctx.settings.worker_id, 1)
    assert job["kind"] == "verify_round" and job["run_id"] == run["id"]
    before = datetime.now(UTC)
    await ctx.deploy_verify.verify_round(job)
    after = datetime.now(UTC)
    for check in checks.values():
        check.run.assert_awaited_once()
        assert check.run.call_args.args[0].service.verify == snapshot["verify"]
    updated = await ctx.store.get_run(run["id"])
    assert updated["profile_snapshot"] == snapshot and updated["profile_ref"] == run["profile_ref"]
    assert [round_["n"] for round_ in updated["data"]["rounds"]] == [1]
    [next_job] = await ctx.store._exec(
        "SELECT * FROM jobs WHERE run_id=%s AND status='queued'", (run["id"],))
    assert next_job["kind"] == "verify_round" and next_job["payload"] == {"n": 2}
    assert before + timedelta(seconds=45) <= next_job["due_at"] <= after + timedelta(seconds=45)


async def test_reverting_to_previous_content_restores_previous_valid_version(sync_context):
    original = document()
    source = FakeSource([doc(original)])
    sync = ProfileSync(sync_context, {"gitops": source})
    await sync.sync_once()
    changed = deepcopy(original)
    changed["spec"]["verification"]["initialDelaySeconds"] = 17
    source.docs = [doc(changed, "changed")]
    await sync.sync_once()
    source.docs = [doc(original, "revert")]
    await sync.sync_once()
    assert sync_context.config.resolved["example"].verify["warmup_s"] == 300
    [row] = await Profiles(sync_context.store).latest()
    assert row["ref"] == "revert"
    [count] = await sync_context.store._exec("SELECT count(*) AS n FROM profiles")
    assert count["n"] == 2
