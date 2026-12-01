import asyncio
from datetime import UTC, datetime

import pytest
import pytest_asyncio
import yaml
from conftest import read_jsonl

from ops_copilot.context import build_context
from ops_copilot.models import CheckResult, DeployEvent
from ops_copilot.playbooks.deploy_verify import DeployVerify
from ops_copilot.settings import Settings


class Scripted:
    """Check returning scripted statuses, one per round (last repeats)."""

    def __init__(self, name, statuses, signals=None):
        self.name, self.statuses, self.signals, self.i = name, statuses, signals or {}, 0

    async def run(self, ctx):
        st = self.statuses[min(self.i, len(self.statuses) - 1)]
        self.i += 1
        sigs = {s: {"breached": st in ("fail", "warn")} for s in self.signals}
        return CheckResult(check=self.name, status=st, summary=f"{self.name} {st}",
                           data={"signals": sigs}, evidence=[ctx.evidence("promql", self.name)])


@pytest_asyncio.fixture
async def make(config_dir, database_url):
    contexts = []

    async def create(warmup=0, rounds=3, checks=None):
        (config_dir / "local.yaml").write_text(yaml.safe_dump({
            "verify_override": {"warmup_s": warmup, "interval_s": 0, "rounds": rounds,
                                "fail_after_consecutive": 2}}))
        ctx = await build_context(Settings(config_dir=str(config_dir), database_url=database_url,
                                           local=True, dev=False, tick_s=3600))
        contexts.append(ctx)
        if checks is not None:
            ctx.deploy_verify.checks = checks
        ctx.runner.start()
        return ctx

    yield create
    for ctx in contexts:
        await ctx.runner.stop()
        await ctx.store.pool.close()


def ev(track="pilot", version="v2"):
    return DeployEvent(source="t", service="dummy-adserver", track=track, version=version,
                       revision="abc", started_at=datetime.now(UTC))


async def finished(ctx, timeout=3.0):
    for _ in range(int(timeout / 0.01)):
        runs = await ctx.store.list_runs()
        if runs and runs[0]["status"] not in ("pending", "running"):
            return runs[0]
        await asyncio.sleep(0.01)
    raise AssertionError("run did not finish")


def verdict_files(tmp_path):
    return list((tmp_path / "out" / "deploys" / "dummy-adserver").glob("*.md"))


async def test_all_pass(make, tmp_path):
    ctx = await make(checks={
        "pilot_vs_master": Scripted("pilot_vs_master", ["pass"]),
        "new_error_logs": Scripted("new_error_logs", ["pass"]),
        "pod_health": Scripted("pod_health", ["pass"])})
    await ctx.deploy_verify.on_deploy(ev())
    run = await finished(ctx)
    assert run["status"] == "pass" and len(run["data"]["rounds"]) == 3
    ids = [e["id"] for round_ in run["data"]["rounds"]
           for result in round_["results"] for e in result["evidence"]]
    assert len(ids) == len(set(ids)) == 9
    assert len(verdict_files(tmp_path)) == 1
    assert "· PASS ·" in (tmp_path / "out/notifications").glob("*.md").__next__().read_text()
    assert await ctx.incidents.list_incidents() == []


async def test_two_consecutive_fails_end_early_and_open_incident(make, tmp_path):
    ctx = await make(rounds=5, checks={
        "pilot_vs_master": Scripted("pilot_vs_master", ["pass", "fail"], ["p99_latency"]),
        "new_error_logs": Scripted("new_error_logs", ["pass"]),
        "pod_health": Scripted("pod_health", ["pass"])})
    await ctx.deploy_verify.on_deploy(ev())
    run = await finished(ctx)
    assert run["status"] == "fail" and len(run["data"]["rounds"]) == 3   # pass, fail, fail
    assert run["data"]["failing_signals"] == ["p99_latency"]
    [inc] = await ctx.incidents.list_incidents()
    assert inc["name"] == "DeployVerificationFailed" and inc["service"] == "dummy-adserver"
    md = verdict_files(tmp_path)[0].read_text()
    assert "FAIL" in md and "failing signals: p99_latency" in md and "| 2 |" in md
    notes = read_jsonl(tmp_path / "out/notifications/notifications.jsonl")
    assert notes[-1]["severity"] == "fail" and "INC-0001" in notes[-1]["markdown"]


async def test_non_consecutive_fails_give_warn_not_fail(make, tmp_path):
    ctx = await make(checks={
        "pilot_vs_master": Scripted("pilot_vs_master", ["fail", "pass", "fail"]),
        "new_error_logs": Scripted("new_error_logs", ["pass"]),
        "pod_health": Scripted("pod_health", ["pass"])})
    await ctx.deploy_verify.on_deploy(ev())
    run = await finished(ctx)
    assert run["status"] == "warn" and (await ctx.incidents.list_incidents()) == []


async def test_insufficient_traffic_everywhere_is_warn(make, tmp_path):
    ctx = await make(checks={
        "pilot_vs_master": Scripted("pilot_vs_master", ["skip"]),
        "new_error_logs": Scripted("new_error_logs", ["pass"]),
        "pod_health": Scripted("pod_health", ["pass"])})
    await ctx.deploy_verify.on_deploy(ev())
    assert (await finished(ctx))["status"] == "warn"


async def test_master_deploy_supersedes_open_run(make, tmp_path):
    ctx = await make(warmup=100)
    await ctx.deploy_verify.on_deploy(ev())
    assert (await ctx.store.list_runs())[0]["status"] == "pending"
    await ctx.deploy_verify.on_deploy(ev(track="master", version="v1"))
    run = (await ctx.store.list_runs())[0]
    assert run["status"] == "superseded" and run["finished_at"]
    assert len(await ctx.store.list_runs()) == 1 and verdict_files(tmp_path) == []


async def test_new_pilot_deploy_supersedes_previous(make, tmp_path):
    ctx = await make(warmup=100)
    await ctx.deploy_verify.on_deploy(ev(version="v2"))
    await ctx.deploy_verify.on_deploy(ev(version="v3"))
    new, old = await ctx.store.list_runs()
    assert (old["status"], new["status"]) == ("superseded", "pending"), [
        (r["data"]["event"]["version"], r["created_at"], r["started_at"], r["status"])
        for r in (new, old)]
    assert new["data"]["event"]["version"] == "v3"


async def test_unknown_service_is_ignored(make, tmp_path):
    ctx = await make()
    e = ev().model_copy(update={"service": "mystery"})
    await ctx.deploy_verify.on_deploy(e)
    assert await ctx.store.list_runs() == []


async def test_crashing_check_infrastructure_marks_run_error(make, tmp_path):
    ctx = await make(checks={})  # archetype names checks that are missing
    await ctx.deploy_verify.on_deploy(ev())
    for _ in range(500):
        await ctx.store._exec("UPDATE jobs SET due_at=now() WHERE status='queued'")
        runs = await ctx.store.list_runs()
        if runs[0]["status"] == "error":
            break
        await asyncio.sleep(0.01)
    assert runs[0]["status"] == "error" and "error" in runs[0]["data"]


@pytest.mark.parametrize("statuses,expected", [
    (["pass", "pass"], "pass"), (["pass", "warn"], "warn"), (["fail", "pass"], "warn")])
def test_verdict_rules(statuses, expected):
    rounds = [{"status": s, "results": [{"check": "pilot_vs_master", "status": "pass"}]}
              for s in statuses]
    assert DeployVerify._verdict(rounds, False) == expected
