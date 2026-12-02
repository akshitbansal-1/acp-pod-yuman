import asyncio
import hashlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS

import httpx
import respx

from ops_copilot.bus.memory import MemoryBus
from ops_copilot.checks import dag_checks
from ops_copilot.checks.base import RunContext
from ops_copilot.checks.k8s_snapshot import K8sSnapshot, cpu_millis
from ops_copilot.config import Config
from ops_copilot.connectors.airflow import AirflowConnector
from ops_copilot.db.jobs import Jobs
from ops_copilot.models import AlertEvent, TickEvent
from ops_copilot.playbooks.watch_dags import CAPACITY, WatchDags, build_alerts

NOW = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
CFG = {"stuck_min": 3, "slow_min": 2, "slow_factor": 3, "group_min_tasks": 3,
       "group_min_dags": 2, "dedup_min": 60}


def ts(minutes_ago: float) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).isoformat()


def ti(dag, state, task="extract", queued=None, start=None, end=None, duration=None,
       pool="default_pool"):
    return {"dag_id": dag, "task_id": task, "state": state, "queued_when": queued and ts(queued),
            "start_date": start and ts(start), "end_date": end and ts(end), "duration": duration,
            "pool": pool, "queue": "default"}


class FakeAirflow:
    def __init__(self, tis):
        self.tis = tis

    async def task_instances(self, state=None, **filters):
        out = [t for t in self.tis if not state or t["state"] in state]
        if "dag_ids" in filters:
            out = [t for t in out if t["dag_id"] in filters["dag_ids"]]
        if "task_ids" in filters:
            out = [t for t in out if t["task_id"] in filters["task_ids"]]
        if "end_date_gte" in filters:
            out = [t for t in out if t["end_date"] and t["end_date"] >= filters[
                "end_date_gte"].isoformat()]
        return out


# ---- connector ----------------------------------------------------------------------------
@respx.mock
async def test_connector_posts_filters_with_basic_auth_and_pages(monkeypatch):
    monkeypatch.setenv("AIRFLOW_USER", "u")
    monkeypatch.setenv("AIRFLOW_PASSWORD", "p")
    route = respx.post("http://af:8080/api/v1/dags/~/dagRuns/~/taskInstances/list").mock(
        return_value=httpx.Response(200, json={"total_entries": 1, "task_instances": [
            {**ti("report_00", "queued", queued=5), "extra": "dropped"}]}))
    c = AirflowConnector({"url": "http://af:8080", "user_env": "AIRFLOW_USER",
                          "password_env": "AIRFLOW_PASSWORD"})
    out = await c.task_instances(["queued"], end_date_gte=NOW)
    sent = route.calls[0].request
    assert sent.headers["authorization"].startswith("Basic ")
    body = sent.content.decode()
    assert '"state":["queued"]' in body.replace(" ", "") and NOW.isoformat() in body
    assert out[0]["dag_id"] == "report_00" and "extra" not in out[0]


@respx.mock
async def test_connector_health():
    respx.get("http://af:8080/health").mock(return_value=httpx.Response(200, json={
        "scheduler": {"status": "healthy"}, "metadatabase": {"status": "healthy"}}))
    assert (await AirflowConnector({"url": "http://af:8080"}).healthcheck())[0] is True


# ---- detectors ----------------------------------------------------------------------------
async def test_stuck_only_old_queued():
    af = FakeAirflow([ti("a", "queued", queued=5), ti("b", "queued", queued=1),
                      ti("c", "running", start=30)])
    out = await dag_checks.stuck(af, NOW, 3 * 60)
    assert [a.dag_id for a in out] == ["a"] and out[0].detector == "stuck"


async def test_slow_needs_factor_and_minimum_time():
    hist = [ti("a", "success", end=i + 10, duration=30) for i in range(5)]
    af = FakeAirflow(hist + [ti("a", "running", start=5),            # 300s > 3x30 and > 120s
                             ti("b", "running", start=1),           # below the minimum time
                             ti("c", "running", start=10)])         # no history: cannot judge
    out = await dag_checks.slow(af, NOW, 2 * 60, 3)
    assert [a.dag_id for a in out] == ["a"] and "median 30s" in out[0].detail


async def test_failed_only_inside_window():
    af = FakeAirflow([ti("a", "failed", end=0.5), ti("b", "failed", end=10)])
    out = await dag_checks.failed(af, NOW - timedelta(minutes=1))
    assert [a.dag_id for a in out] == ["a"]


# ---- grouping -----------------------------------------------------------------------------
def anomalies(dags, det="stuck", pool="default_pool"):
    return [dag_checks.Anomaly(det, d, "extract", pool, "default", "x") for d in dags]


def test_three_tasks_over_two_dags_is_one_capacity_alert():
    alerts = build_alerts(anomalies(["a", "b", "b"]), CFG, NOW)
    assert len(alerts) == 1 and alerts[0].name == CAPACITY and alerts[0].severity == "critical"
    assert alerts[0].labels["count"] == "3" and alerts[0].labels["dag_ids"] == "a,b"
    assert alerts[0].labels["pool"] == "default_pool" and alerts[0].labels["namespace"] == "airflow"


def test_small_or_single_dag_groups_become_per_dag_alerts():
    two = build_alerts(anomalies(["a", "b"]), CFG, NOW)
    one_dag = build_alerts(anomalies(["a", "a", "a"], det="failed"), CFG, NOW)
    assert sorted(a.name for a in two) == ["DagTaskStuck", "DagTaskStuck"]
    assert [a.name for a in one_dag] == ["DagTaskFailed"] and one_dag[0].severity == "warning"


def test_groups_split_by_pool_and_fingerprint_ignores_counts():
    mixed = build_alerts(anomalies(["a", "b"]) + anomalies(["c"], pool="ml_pool"), CFG, NOW)
    assert len(mixed) == 3
    g1 = build_alerts(anomalies(["a", "b", "c"]), CFG, NOW)[0]
    g2 = build_alerts(anomalies(["a", "b", "c", "d"]), CFG, NOW)[0]
    assert g1.fingerprint == g2.fingerprint


# ---- watch_dags playbook ------------------------------------------------------------------
class Ctx:
    def __init__(self, store, tis):
        self.store = store
        self.jobs = Jobs(store)
        self.connectors = {"airflow": FakeAirflow(tis)}
        self.config = NS(dag_watch=CFG, ignore_alerts=set())
        self.settings = NS(tick_s=60, worker_id="test")
        self.bus = MemoryBus()


async def tick(w, at):
    await w.on_tick(TickEvent(at=at))
    for _ in range(100):
        claimed = await w.ctx.jobs.claim(w.ctx.settings.worker_id, 10)
        for job in claimed:
            if job["kind"] == "dag_watch_tick":
                await w.run_tick(job)
                return
            await w.ctx.jobs.mark_done(job, w.ctx.settings.worker_id)
        await asyncio.sleep(0.01)
    raise AssertionError("watch job did not become due")


def alerts(ctx):
    return [AlertEvent.model_validate(envelope.data)
            for topic, _, envelope in ctx.bus.records if topic == "ops.alerts"]


async def test_emits_once_dedups_and_resolves_when_cleared(pg_store):
    ctx = Ctx(pg_store, [ti("a", "queued", queued=5), ti("b", "queued", queued=6),
                         ti("c", "queued", queued=7)])
    w = WatchDags(ctx)
    await tick(w, NOW)
    sent = alerts(ctx)
    assert [(e.name, e.status) for e in sent] == [(CAPACITY, "firing")]
    [envelope] = [record[2] for record in ctx.bus.records]
    assert envelope.source == "dag_watch"
    assert envelope.type == "ops.alert.v1"
    assert envelope.id == hashlib.sha256(
        f"dag_watch|{sent[0].fingerprint}|firing|{NOW.isoformat()}".encode()).hexdigest()[:32]
    await tick(w, NOW + timedelta(minutes=1))
    assert len(alerts(ctx)) == 1                                  # deduped
    ctx.connectors["airflow"].tis = []                           # tasks run again
    await tick(w, NOW + timedelta(minutes=2))
    sent = alerts(ctx)
    assert [e.status for e in sent] == ["firing", "resolved"]
    assert sent[1].fingerprint == sent[0].fingerprint
    await tick(w, NOW + timedelta(minutes=3))
    assert len(alerts(ctx)) == 2  # resolved once only


async def test_failed_alert_is_never_auto_resolved_and_retries_make_one(pg_store):
    ctx = Ctx(pg_store, [ti("report_03", "failed", end=0.2)])
    w = WatchDags(ctx)
    await tick(w, NOW)
    ctx.connectors["airflow"].tis = [ti("report_03", "failed", end=0.2),
                                     ti("report_03", "failed", task="load", end=0.1)]
    await tick(w, NOW + timedelta(minutes=1))
    ctx.connectors["airflow"].tis = []
    await tick(w, NOW + timedelta(minutes=2))
    assert [(e.name, e.status) for e in alerts(ctx)] == [("DagTaskFailed", "firing")]


async def test_per_dag_alert_suppressed_while_capacity_alert_active(pg_store):
    ctx = Ctx(pg_store, [ti("a", "queued", queued=5), ti("b", "queued", queued=6),
                         ti("c", "queued", queued=7)])
    w = WatchDags(ctx)
    await tick(w, NOW)
    ctx.connectors["airflow"].tis = [ti("a", "queued", queued=8), ti("b", "queued", queued=9)]
    await tick(w, NOW + timedelta(minutes=1))
    assert [e.name for e in alerts(ctx)] == [CAPACITY]


async def test_airflow_error_emits_and_resolves_nothing(pg_store):
    ctx = Ctx(pg_store, [ti("a", "queued", queued=5), ti("b", "queued", queued=6),
                         ti("c", "queued", queued=7)])
    w = WatchDags(ctx)
    await tick(w, NOW)

    async def boom(*a, **k):
        raise httpx.ConnectError("down")
    ctx.connectors["airflow"].task_instances = boom
    await tick(w, NOW + timedelta(minutes=1))
    assert len(alerts(ctx)) == 1
    [job] = await pg_store._exec("SELECT * FROM jobs WHERE unique_key='dag_watch_tick'")
    assert job["status"] == "queued" and job["payload"]["last_at"] == NOW.isoformat()


def test_dag_watch_config_local_override():
    from conftest import ROOT
    assert Config(str(ROOT / "config"), local=True).dag_watch["stuck_min"] == 3
    prod = Config(str(ROOT / "config"), local=False).dag_watch
    assert prod["stuck_min"] == 10 and prod["dedup_min"] == 60


# ---- k8s_snapshot: Airflow worker nodes --------------------------------------------------
def test_cpu_millis():
    assert (cpu_millis("500m"), cpu_millis("6"), cpu_millis("0.5"), cpu_millis(None)) == \
        (500, 6000, 500, 0)


async def test_k8s_snapshot_reports_pool_cpu_for_dag_alerts():
    def p(cpu, phase="Running"):
        return NS(status=NS(phase=phase), spec=NS(containers=[NS(resources=NS(
            requests={"cpu": cpu}))]))

    class K8s:
        def list_pods(self, ns, sel=""):
            return []

        def list_events(self, ns):
            return []

        def list_nodes(self, sel=""):
            assert sel == "pool=airflow-workers"
            return [NS(metadata=NS(name="w2"), status=NS(allocatable={"cpu": "6"}))]

        def list_pods_on_node(self, name):
            return [p("1"), p("1"), p("500m"), p("2", phase="Succeeded")]

    ev = AlertEvent(source="t", status="firing", name=CAPACITY, labels={"namespace": "airflow"},
                    fingerprint="f", starts_at=NOW)
    r = await K8sSnapshot().run(RunContext(event=ev, service=None, run_id="r",
                                           connectors={"kubernetes": K8s()}))
    assert r.data["nodes"] == ["node w2 (pool=airflow-workers): CPU requested 2500m of 6000m "
                               "allocatable"]
    assert any("pool=airflow-workers" in e.summary for e in r.evidence)
