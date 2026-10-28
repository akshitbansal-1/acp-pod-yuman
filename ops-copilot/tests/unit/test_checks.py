from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS

import pytest
from conftest import ROOT

from ops_copilot.checks.base import RunContext, run_check
from ops_copilot.checks.pilot_vs_master import PilotVsMaster, breached
from ops_copilot.checks.pod_health import PodHealth
from ops_copilot.config import Config


@pytest.fixture(scope="module")
def svc():
    return Config(str(ROOT / "config"), local=True).resolved["dummy-adserver"]


class FakeProm:
    """values: {signal_name: {track: value}}; the traffic signal is `request_rate`."""

    def __init__(self, svc, values):
        self.by_query = {svc.traffic_query: values.get("request_rate", {})}
        for n, s in svc.signals.items():
            self.by_query[s["query"]] = values.get(n, {})

    async def query(self, q):
        return [{"metric": {"track": t}, "value": [0, str(v)]}
                for t, v in self.by_query[q].items()]


BASE = {"request_rate": {"pilot": 40, "master": 160},
        "error_rate": {"pilot": 0.001, "master": 0.001},
        "p99_latency": {"pilot": 0.044, "master": 0.043},
        "bid_rate": {"pilot": 0.60, "master": 0.60},
        "timeout_rate": {"pilot": 0.005, "master": 0.005}}


def ctx_for(svc, **overrides):
    values = {**BASE, **overrides}
    return RunContext(event=NS(version="v2"), service=svc, run_id="r1",
                      connectors={"prometheus": FakeProm(svc, values)})


def test_breached_needs_direction_relative_and_absolute():
    assert breached("up", 0.13, 0.044, 0.15, 0.005) == (True, pytest.approx(1.95, rel=0.01))
    assert not breached("up", 0.04, 0.044, 0.15, 0.005)[0]           # wrong direction
    assert not breached("up", 0.046, 0.044, 0.15, 0.005)[0]          # rel too small
    assert not breached("up", 0.0030, 0.0010, 0.5, 0.002)[0]         # abs too small
    assert breached("down", 0.5, 0.6, 0.03, 0.01)[0]
    assert breached("either", 0.5, 0.6, 0.03, 0.01)[0]


async def test_pass_when_equal(svc):
    r = await PilotVsMaster().run(ctx_for(svc))
    assert r.status == "pass" and r.evidence == []
    assert r.data["pilot_rps"] == 40 and set(r.data["signals"]) == set(svc.signals)


async def test_latency_regression_fails_with_evidence(svc):
    r = await PilotVsMaster().run(ctx_for(svc, p99_latency={"pilot": 0.133, "master": 0.044}))
    assert r.status == "fail"
    assert r.data["signals"]["p99_latency"]["breached"]
    assert [e.id for e in r.evidence] == ["ev1"] and "p99_latency" in r.evidence[0].summary
    assert r.evidence[0].link.startswith("http://localhost:3000/explore")


async def test_bid_rate_drop_fails(svc):
    r = await PilotVsMaster().run(ctx_for(svc, bid_rate={"pilot": 0.51, "master": 0.60}))
    assert r.status == "fail" and r.data["signals"]["bid_rate"]["breached"]


async def test_noncritical_breach_only_warns(svc):
    r = await PilotVsMaster().run(ctx_for(svc, timeout_rate={"pilot": 0.02, "master": 0.005}))
    assert r.status == "warn"


async def test_low_pilot_traffic_skips(svc):
    r = await PilotVsMaster().run(ctx_for(svc, request_rate={"pilot": 2, "master": 160}))
    assert r.status == "skip" and "insufficient" in r.summary


async def test_missing_track_skips_that_signal_only(svc):
    r = await PilotVsMaster().run(ctx_for(svc, error_rate={"master": 0.001}))
    assert r.status == "pass" and "skipped" in r.data["signals"]["error_rate"]


async def test_run_check_converts_exception_to_error(svc):
    class Boom:
        name = "boom"

        async def run(self, ctx):
            raise RuntimeError("kaboom")

    r = await run_check(Boom(), ctx_for(svc))
    assert r.status == "error" and "kaboom" in r.summary


def pod(name="p1", version="v2", ready=True, restarts=0, waiting=None, last=None, ready_age=0):
    cs = NS(restart_count=restarts, state=NS(waiting=NS(reason=waiting) if waiting else None),
            last_state=NS(terminated=NS(reason=last) if last else None))
    cond = NS(type="Ready", status="True" if ready else "False",
              last_transition_time=datetime.now(UTC) - timedelta(seconds=ready_age))
    return NS(metadata=NS(name=name, labels={"version": version}),
              status=NS(container_statuses=[cs], conditions=[cond]))


class FakeK8s:
    def __init__(self, pods):
        self.pods = pods

    def list_pods(self, ns, selector):
        assert ns == "adserver" and selector == "app=dummy-adserver,track=pilot"
        return self.pods


async def run_pods(svc, pods):
    ctx = RunContext(event=NS(version="v2"), service=svc, run_id="r",
                     connectors={"kubernetes": FakeK8s(pods)})
    return await PodHealth().run(ctx)


async def test_pod_health_pass_and_skip(svc):
    assert (await run_pods(svc, [pod()])).status == "pass"
    assert (await run_pods(svc, [])).status == "skip"


@pytest.mark.parametrize("kw,text", [
    ({"waiting": "CrashLoopBackOff", "restarts": 3}, "CrashLoopBackOff"),
    ({"last": "OOMKilled"}, "OOMKilled"),
    ({"restarts": 1}, "restarted 1x"),
    ({"ready": False, "ready_age": 300}, "not Ready"),
])
async def test_pod_health_failures(svc, kw, text):
    r = await run_pods(svc, [pod(**kw)])
    assert r.status == "fail" and text in r.summary and r.evidence[0].kind == "k8s"


async def test_pod_health_briefly_unready_is_fine_and_old_version_ignored(svc):
    assert (await run_pods(svc, [pod(ready=False, ready_age=30)])).status == "pass"
    r = await run_pods(svc, [pod("old", version="v1", restarts=9), pod("new")])
    assert r.status == "pass"
