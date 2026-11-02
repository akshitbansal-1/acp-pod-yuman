import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS

import httpx
import pytest
import respx
import yaml
from conftest import ROOT

from ops_copilot.checks.base import RunContext
from ops_copilot.checks.firing_alerts import FiringAlerts
from ops_copilot.checks.k8s_snapshot import K8sSnapshot
from ops_copilot.checks.recent_changes import RecentChanges
from ops_copilot.config import Config
from ops_copilot.connectors.gitea import GiteaConnector
from ops_copilot.context import build_context
from ops_copilot.investigator.llm import InvestigationError
from ops_copilot.models import AlertEvent, CheckResult, DeployEvent
from ops_copilot.playbooks.deploy_verify import DeployVerify
from ops_copilot.playbooks.triage_alert import TriageAlert
from ops_copilot.settings import Settings
from ops_copilot.store import Store


@pytest.fixture(scope="module")
def svc():
    return Config(str(ROOT / "config"), local=True).resolved["dummy-adserver"]


def alert(status="firing", fp="fp1", name="AdserverPodRestarting"):
    return AlertEvent(source="t", status=status, name=name, severity="critical",
                      service="dummy-adserver",
                      labels={"namespace": "adserver", "service": "dummy-adserver"},
                      annotations={"summary": "restarting"}, fingerprint=fp,
                      starts_at=datetime.now(UTC))


def deploy(version="v2", track="pilot", minutes_ago=5, service="dummy-adserver"):
    return DeployEvent(source="t", service=service, track=track, version=version,
                       revision="abc12345", started_at=datetime.now(UTC) - timedelta(
                           minutes=minutes_ago))


# ---- checks -------------------------------------------------------------------------------
async def test_recent_changes_orders_same_service_first(svc, tmp_path):
    store = Store(str(tmp_path / "s.db"))
    store.save_event(deploy("v9", service="other-svc"))
    store.save_event(deploy("v2"))
    store.save_event(deploy("v0", minutes_ago=60 * 7))          # older than 6 h: excluded
    rc = RunContext(event=alert(), service=svc, connectors={}, run_id="r", store=store)
    r = await RecentChanges().run(rc)
    assert r.status == "pass" and [d["version"] for d in r.data["deploys"]] == ["v2", "v9"]
    assert r.evidence[0].kind == "change" and "dummy-adserver pilot v2" in r.evidence[0].summary
    assert r.data["deploys"][0]["evidence_id"] == r.evidence[0].id


async def test_firing_alerts_skips_ignored_and_has_one_evidence_each():
    class Am:
        async def active_alerts(self):
            return [{"labels": {"alertname": "Watchdog"}},
                    {"labels": {"alertname": "HighLatency", "severity": "warning",
                                "service": "dummy-adserver"},
                     "annotations": {"summary": "p99 high"}}]
    rc = RunContext(event=alert(), service=None, connectors={"alertmanager": Am()}, run_id="r",
                    ignore_alerts=frozenset({"Watchdog"}))
    r = await FiringAlerts().run(rc)
    assert r.status == "pass" and len(r.evidence) == 1 and r.evidence[0].kind == "alert"
    assert "HighLatency" in r.evidence[0].summary and "p99 high" in r.evidence[0].summary
    assert (await FiringAlerts().run(RunContext(event=None, service=None, connectors={},
                                                run_id="r"))).status == "skip"


def pod(name, phase="Running", ready=True, restarts=0, last=None, waiting=None, msg=None):
    cs = NS(restart_count=restarts, ready=ready,
            state=NS(waiting=NS(reason=waiting) if waiting else None),
            last_state=NS(terminated=NS(reason=last) if last else None))
    conds = [NS(type="Ready", status="True" if ready else "False", last_transition_time=None)]
    if msg:
        conds.append(NS(type="PodScheduled", status="False", message=msg))
    return NS(metadata=NS(name=name), status=NS(phase=phase, container_statuses=[cs],
                                                conditions=conds))


def k8s_event(reason, obj, minutes_ago=5, type_="Warning", count=3, msg="m"):
    return NS(type=type_, reason=reason, count=count, message=msg,
              last_timestamp=datetime.now(UTC) - timedelta(minutes=minutes_ago),
              event_time=None, metadata=NS(creation_timestamp=None),
              involved_object=NS(kind="Pod", name=obj))


class FakeK8s:
    def __init__(self, pods, events):
        self.pods, self.events = pods, events

    def list_pods(self, ns, sel=""):
        return self.pods

    def list_events(self, ns):
        return self.events


async def test_k8s_snapshot_warns_on_abnormal_pods_and_recent_warning_events(svc):
    k8s = FakeK8s(
        [pod("ok"),
         pod("crashy", ready=False, restarts=4, last="Error", waiting="CrashLoopBackOff"),
         pod("stuck", phase="Pending", ready=False,
             msg="0/3 nodes: Insufficient cpu on 10.0.0.1")],
        [k8s_event("BackOff", "crashy"), k8s_event("OldNews", "crashy", minutes_ago=90),
         k8s_event("Pulled", "ok", type_="Normal")])
    rc = RunContext(event=alert(), service=svc, connectors={"kubernetes": k8s}, run_id="r")
    r = await K8sSnapshot().run(rc)
    assert r.status == "warn" and r.data["namespace"] == "adserver"
    text = " | ".join(e.summary for e in r.evidence)
    assert "crashy: Running, CrashLoopBackOff, last exit Error, restarted 4x" in text
    assert "stuck: Pending: 0/3 nodes: Insufficient cpu on <ip>" in text
    assert "3x Warning BackOff on Pod/crashy" in text
    assert "OldNews" not in text and "Pulled" not in text and "ok:" not in text


async def test_k8s_snapshot_pass_and_skip(svc):
    rc = RunContext(event=alert(), service=svc, run_id="r",
                    connectors={"kubernetes": FakeK8s([pod("a")], [])})
    assert (await K8sSnapshot().run(rc)).status == "pass"
    assert (await K8sSnapshot().run(RunContext(event=NS(labels={}), service=None, run_id="r",
                                               connectors={"kubernetes": FakeK8s([], [])})
                                    )).status == "skip"


# ---- triage playbook ------------------------------------------------------------------------
class Scripted:
    def __init__(self, name, status="pass", evidence=()):
        self.name, self.status, self.evidence = name, status, list(evidence)

    async def run(self, ctx):
        evs = [ctx.evidence(k, s) for k, s in self.evidence]
        return CheckResult(check=self.name, status=self.status,
                           summary=f"{self.name} {self.status}", evidence=evs)


def triage_checks(**over):
    names = ("recent_changes", "firing_alerts", "k8s_snapshot", "pilot_vs_master",
             "error_templates")
    base = {n: Scripted(n) for n in names}
    base["k8s_snapshot"] = Scripted("k8s_snapshot", "warn", [("k8s", "pod crashy restarted 4x")])
    return {**base, **over}


def make_ctx(config_dir, tmp_path, mode="fake", cap=50, local_llm=None):
    ctx = build_context(Settings(config_dir=str(config_dir), db_path=str(tmp_path / "t.db"),
                                 local=True, dev=False, tick_s=3600, llm_mode=mode,
                                 llm_max_runs_per_day=cap))
    if local_llm is not None:
        ctx.llm = local_llm
    return ctx


def notes(tmp_path, iid="INC-0001"):
    return (tmp_path / "out" / "incidents" / iid / "incident.md").read_text()


async def test_firing_posts_context_note_then_ai_note(config_dir, tmp_path):
    ctx = make_ctx(config_dir, tmp_path)
    ctx.store.save_event(deploy())
    await TriageAlert(ctx, triage_checks()).handle(alert())
    text = notes(tmp_path)
    assert text.count("## Note") == 2 and text.index("## Context") < text.index("AI investigation")
    assert "recent_changes" in text and "pod crashy restarted 4x" in text
    [run] = ctx.store.list_runs(playbook="triage_alert")
    assert run["status"] == "done" and run["service"] == "dummy-adserver"
    assert run["data"]["ai"] == {"hypotheses": 1} and run["data"]["incident"] == "INC-0001"
    assert ctx.store.llm_runs_today() == 1


async def test_dedup_and_resolve(config_dir, tmp_path):
    ctx = make_ctx(config_dir, tmp_path)
    t = TriageAlert(ctx, triage_checks())
    await t.handle(alert())
    await t.handle(alert())                     # same fingerprint: nothing added
    assert len(ctx.store.list_runs(playbook="triage_alert")) == 1
    await t.handle(alert("resolved"))
    assert ctx.incidents.list_incidents("resolved")[0]["id"] == "INC-0001"
    await t.handle(alert("resolved", fp="never-seen"))   # unknown resolved: ignored
    assert len(ctx.incidents.list_incidents()) == 1


class Failing:
    async def investigate(self, ictx):
        raise InvestigationError("boom")


async def test_llm_failure_keeps_the_deterministic_note(config_dir, tmp_path):
    ctx = make_ctx(config_dir, tmp_path, local_llm=Failing())
    await TriageAlert(ctx, triage_checks()).handle(alert())
    text = notes(tmp_path)
    assert text.count("## Note") == 1 and "AI investigation" not in text
    assert ctx.store.list_runs(playbook="triage_alert")[0]["status"] == "done"


async def test_llm_off(config_dir, tmp_path):
    ctx = make_ctx(config_dir, tmp_path, mode="off")
    await TriageAlert(ctx, triage_checks()).handle(alert())
    assert "AI investigation" not in notes(tmp_path) and ctx.store.llm_runs_today() == 0


async def test_daily_cap_skips_the_ai_note(config_dir, tmp_path):
    ctx = make_ctx(config_dir, tmp_path, cap=1)
    t = TriageAlert(ctx, triage_checks())
    await t.handle(alert(fp="a"))
    await t.handle(alert(fp="b"))
    assert "AI investigation" in notes(tmp_path, "INC-0001")
    assert "AI investigation" not in notes(tmp_path, "INC-0002")


async def test_a_crashing_check_does_not_break_triage(config_dir, tmp_path):
    class Boom:
        name = "firing_alerts"

        async def run(self, ctx):
            raise RuntimeError("alertmanager down")
    ctx = make_ctx(config_dir, tmp_path)
    await TriageAlert(ctx, triage_checks(firing_alerts=Boom())).handle(alert())
    assert "alertmanager down" in notes(tmp_path)
    assert ctx.store.list_runs(playbook="triage_alert")[0]["status"] == "done"


async def test_pilot_vs_master_only_with_pilot_pods(config_dir, tmp_path):
    class Rec(Scripted):
        ran = False

        async def run(self, ctx):
            Rec.ran = True
            return await super().run(ctx)

    class K8s(FakeK8s):
        def list_pods(self, ns, sel=""):
            return self.pods if "track=pilot" in sel else []

    ctx = make_ctx(config_dir, tmp_path)
    t = TriageAlert(ctx, triage_checks(pilot_vs_master=Rec("pilot_vs_master")))

    async def go(pods, fp):
        ctx.connectors = {"kubernetes": K8s(pods, []), "prometheus": object()}
        Rec.ran = False
        await t.handle(alert(fp=fp))
        return Rec.ran
    assert await go([], "a") is False
    assert await go([pod("pilot-1")], "b") is True


# ---- deploy_verify failure path -------------------------------------------------------------
def dv_ctx(config_dir, tmp_path, llm=None, mode="fake"):
    (config_dir / "local.yaml").write_text(yaml.safe_dump({
        "verify_override": {"warmup_s": 0, "interval_s": 0, "rounds": 3,
                            "fail_after_consecutive": 2}}))
    ctx = make_ctx(config_dir, tmp_path, mode=mode, local_llm=llm)
    failing = Scripted("pilot_vs_master", "fail", [("promql", "p99_latency: pilot 0.133")])
    ctx.deploy_verify = DeployVerify(ctx, checks={
        "pilot_vs_master": failing, "new_error_logs": Scripted("new_error_logs"),
        "pod_health": Scripted("pod_health")})
    return ctx


async def finished(ctx):
    for _ in range(300):
        runs = ctx.store.list_runs(playbook="deploy_verify")
        if runs and runs[0]["status"] != "running" and ctx.deploy_verify.active == {}:
            await asyncio.sleep(0.05)       # let the AI note finish
            return runs[0]
        await asyncio.sleep(0.01)
    raise AssertionError("run did not finish")


@respx.mock
async def test_failed_deploy_gets_a_second_ai_note_citing_evidence_and_diff(config_dir, tmp_path):
    respx.get("http://gitea:3000/ops/gitops/commit/abc12345.diff").mock(
        return_value=httpx.Response(200, text="-image: v1\n+image: v2"))
    ctx = dv_ctx(config_dir, tmp_path)
    ctx.connectors["gitea"] = GiteaConnector({"url": "http://gitea:3000"})
    await ctx.deploy_verify.on_deploy(deploy())
    run = await finished(ctx)
    assert run["status"] == "fail"
    text = notes(tmp_path)
    assert text.count("## Note") == 2
    assert text.index("Deploy verification") < text.index("## AI investigation")
    assert "p99_latency: pilot 0.133" in text.split("## AI investigation")[1]
    assert list((tmp_path / "out" / "deploys" / "dummy-adserver").glob("*.md"))


async def test_ai_failure_never_changes_verdict_or_outputs(config_dir, tmp_path):
    ctx = dv_ctx(config_dir, tmp_path, llm=Failing())
    await ctx.deploy_verify.on_deploy(deploy())
    run = await finished(ctx)
    assert run["status"] == "fail" and "error" not in run["data"]
    assert notes(tmp_path).count("## Note") == 1
    assert list((tmp_path / "out" / "deploys" / "dummy-adserver").glob("*.md"))
