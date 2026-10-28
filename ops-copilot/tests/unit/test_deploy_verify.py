import asyncio
from datetime import UTC, datetime

import pytest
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
                           data={"signals": sigs})


def make(config_dir, tmp_path, warmup=0, rounds=3, checks=None):
    (config_dir / "local.yaml").write_text(yaml.safe_dump({
        "verify_override": {"warmup_s": warmup, "interval_s": 0, "rounds": rounds,
                            "fail_after_consecutive": 2}}))
    ctx = build_context(Settings(config_dir=str(config_dir), db_path=str(tmp_path / "t.db"),
                                 local=True, dev=False, tick_s=3600))
    ctx.deploy_verify = DeployVerify(ctx, checks=checks)
    return ctx


def ev(track="pilot", version="v2"):
    return DeployEvent(source="t", service="dummy-adserver", track=track, version=version,
                       revision="abc", started_at=datetime.now(UTC))


async def finished(ctx, timeout=3.0):
    for _ in range(int(timeout / 0.01)):
        runs = ctx.store.list_runs()
        if runs and runs[0]["status"] != "running":
            return runs[0]
        await asyncio.sleep(0.01)
    raise AssertionError("run did not finish")


def verdict_files(tmp_path):
    return list((tmp_path / "out" / "deploys" / "dummy-adserver").glob("*.md"))


async def test_all_pass(config_dir, tmp_path):
    ctx = make(config_dir, tmp_path, checks={
        "pilot_vs_master": Scripted("pilot_vs_master", ["pass"]),
        "new_error_logs": Scripted("new_error_logs", ["pass"]),
        "pod_health": Scripted("pod_health", ["pass"])})
    await ctx.deploy_verify.on_deploy(ev())
    run = await finished(ctx)
    assert run["status"] == "pass" and len(run["data"]["rounds"]) == 3
    assert len(verdict_files(tmp_path)) == 1
    assert "· PASS ·" in (tmp_path / "out/notifications").glob("*.md").__next__().read_text()
    assert ctx.incidents.list_incidents() == []


async def test_two_consecutive_fails_end_early_and_open_incident(config_dir, tmp_path):
    ctx = make(config_dir, tmp_path, rounds=5, checks={
        "pilot_vs_master": Scripted("pilot_vs_master", ["pass", "fail"], ["p99_latency"]),
        "new_error_logs": Scripted("new_error_logs", ["pass"]),
        "pod_health": Scripted("pod_health", ["pass"])})
    await ctx.deploy_verify.on_deploy(ev())
    run = await finished(ctx)
    assert run["status"] == "fail" and len(run["data"]["rounds"]) == 3   # pass, fail, fail
    assert run["data"]["failing_signals"] == ["p99_latency"]
    [inc] = ctx.incidents.list_incidents()
    assert inc["name"] == "DeployVerificationFailed" and inc["service"] == "dummy-adserver"
    md = verdict_files(tmp_path)[0].read_text()
    assert "FAIL" in md and "failing signals: p99_latency" in md and "| 2 |" in md
    notes = read_jsonl(tmp_path / "out/notifications/notifications.jsonl")
    assert notes[-1]["severity"] == "fail" and "INC-0001" in notes[-1]["markdown"]


async def test_non_consecutive_fails_give_warn_not_fail(config_dir, tmp_path):
    ctx = make(config_dir, tmp_path, checks={
        "pilot_vs_master": Scripted("pilot_vs_master", ["fail", "pass", "fail"]),
        "new_error_logs": Scripted("new_error_logs", ["pass"]),
        "pod_health": Scripted("pod_health", ["pass"])})
    await ctx.deploy_verify.on_deploy(ev())
    run = await finished(ctx)
    assert run["status"] == "warn" and ctx.incidents.list_incidents() == []


async def test_insufficient_traffic_everywhere_is_warn(config_dir, tmp_path):
    ctx = make(config_dir, tmp_path, checks={
        "pilot_vs_master": Scripted("pilot_vs_master", ["skip"]),
        "new_error_logs": Scripted("new_error_logs", ["pass"]),
        "pod_health": Scripted("pod_health", ["pass"])})
    await ctx.deploy_verify.on_deploy(ev())
    assert (await finished(ctx))["status"] == "warn"


async def test_master_deploy_supersedes_open_run(config_dir, tmp_path):
    ctx = make(config_dir, tmp_path, warmup=100)
    await ctx.deploy_verify.on_deploy(ev())
    assert ctx.store.list_runs()[0]["status"] == "running"
    await ctx.deploy_verify.on_deploy(ev(track="master", version="v1"))
    run = ctx.store.list_runs()[0]
    assert run["status"] == "superseded" and run["finished_at"]
    assert len(ctx.store.list_runs()) == 1 and verdict_files(tmp_path) == []


async def test_new_pilot_deploy_supersedes_previous(config_dir, tmp_path):
    ctx = make(config_dir, tmp_path, warmup=100)
    await ctx.deploy_verify.on_deploy(ev(version="v2"))
    await ctx.deploy_verify.on_deploy(ev(version="v3"))
    old, new = ctx.store.list_runs()[1], ctx.store.list_runs()[0]
    assert (old["status"], new["status"]) == ("superseded", "running")
    assert new["data"]["event"]["version"] == "v3"
    await ctx.deploy_verify.shutdown()


async def test_unknown_service_is_ignored(config_dir, tmp_path):
    ctx = make(config_dir, tmp_path)
    e = ev().model_copy(update={"service": "mystery"})
    await ctx.deploy_verify.on_deploy(e)
    assert ctx.store.list_runs() == []


async def test_crashing_check_infrastructure_marks_run_error(config_dir, tmp_path):
    ctx = make(config_dir, tmp_path, checks={})  # archetype names checks that are missing
    await ctx.deploy_verify.on_deploy(ev())
    run = await finished(ctx)
    assert run["status"] == "error" and "error" in run["data"]


def test_stale_running_runs_marked_error_on_startup(config_dir, tmp_path):
    ctx = make(config_dir, tmp_path)
    ctx.store.create_run("deploy_verify", "s")
    assert ctx.store.fail_stale_runs() == 1
    assert ctx.store.list_runs()[0]["status"] == "error"


@pytest.mark.parametrize("statuses,expected", [
    (["pass", "pass"], "pass"), (["pass", "warn"], "warn"), (["fail", "pass"], "warn")])
def test_verdict_rules(statuses, expected):
    rounds = [{"status": s, "results": [{"check": "pilot_vs_master", "status": "pass"}]}
              for s in statuses]
    assert DeployVerify._verdict(rounds, False) == expected
