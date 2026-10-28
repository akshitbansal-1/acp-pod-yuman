from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS

import httpx
import pytest
import respx
from conftest import ROOT
from test_checks import FakeProm

from ops_copilot.checks.base import RunContext
from ops_copilot.checks.error_templates import ErrorTemplates
from ops_copilot.checks.new_error_logs import NewErrorLogs
from ops_copilot.config import Config
from ops_copilot.connectors.opensearch import OpenSearchConnector
from ops_copilot.util.logtemplate import template
from ops_copilot.util.redact import redact

OS = "http://os:9200"


@pytest.mark.parametrize("raw,expected", [
    ("from 10.1.2.3 and 192.168.0.1", "from <ip> and <ip>"),
    ("peer 2001:db8::1 ok", "peer <ip> ok"),
    ("peer fe80:0:0:0:abcd:1:2:3 ok", "peer <ip> ok"),
    ("mail bob.smith+x@example.co.uk now", "mail <email> now"),
    ("dev 20f1320f-643e-48fa-91ef-12f398358f40 x", "dev <id> x"),
    ("tok 0123456789abcdef0123 x", "tok <id> x"),
    ("n=123456789012 short=12345", "n=<num> short=12345"),
    ("at 10:08:07 done", "at 10:08:07 done"),          # timestamps are not IPv6
])
def test_redact_each_pattern(raw, expected):
    assert redact(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("client closed request id=4711", "client closed request id=<*>"),
    ("feature cache miss segment=42", "feature cache miss segment=<*>"),
    ("upstream pricing failed status=503", "upstream pricing failed status=<*>"),
    ('failed for "bob" and \'x y\'', "failed for <*> and <*>"),
    ("req 20f1320f-643e-48fa-91ef-12f398358f40 from 10.0.0.9", "req <*> from <*>"),
    ("trace deadbeef12 end", "trace <*> end"),
    ("plain words only", "plain words only"),
    ("took 1.5s", "took <*>s"),
    ("device <id> ip <ip>", "device <*> ip <*>"),              # already redacted
])
def test_template(raw, expected):
    assert template(raw) == expected


@respx.mock
async def test_connector_query_shape_and_redaction():
    route = respx.post(f"{OS}/logs-*/_search").mock(return_value=httpx.Response(200, json={
        "hits": {"total": {"value": 2}, "hits": [
            {"_source": {"@timestamp": "t1", "msg": "bad ip 10.1.2.3",
                         "kubernetes": {"labels": {"track": "pilot"}}}},
            {"_source": {"@timestamp": "t0", "msg": "x"}}]}}))
    c = OpenSearchConnector({"url": OS, "index": "logs-*"})
    docs, total = await c.error_docs({"namespace": "adserver", "app": "dummy-adserver"},
                                     datetime(2026, 10, 10, tzinfo=UTC), track="pilot")
    assert total == 2 and docs[0] == {"ts": "t1", "msg": "bad ip <ip>", "track": "pilot"}
    body = route.calls[0].request.content.decode().replace(": ", ":")
    for needle in ('"level":"ERROR"', '"kubernetes.labels.app":"dummy-adserver"',
                   '"kubernetes.labels.track":"pilot"', "2026-10-10T00:00:00.000Z"):
        assert needle in body


@respx.mock
async def test_connector_health():
    respx.get(f"{OS}/_cluster/health").mock(return_value=httpx.Response(200,
                                                                         json={"status": "yellow"}))
    assert (await OpenSearchConnector({"url": OS}).healthcheck())[0] is True
    respx.get(f"{OS}/_cluster/health").mock(return_value=httpx.Response(200,
                                                                         json={"status": "red"}))
    assert (await OpenSearchConnector({"url": OS}).healthcheck())[0] is False


@pytest.fixture(scope="module")
def svc():
    return Config(str(ROOT / "config"), local=True).resolved["dummy-adserver"]


class FakeLogs:
    """Returns canned docs by (track, window): pilot / master since deploy / master baseline."""

    def __init__(self, pilot, master, baseline):
        self.pilot, self.master, self.baseline = pilot, master, baseline

    async def error_docs(self, match, since, until=None, track=None, size=500):
        if track == "pilot":
            docs = self.pilot
        elif size == 10000:
            docs = self.baseline
        elif track == "master":
            docs = self.master
        else:
            docs = self.pilot + self.master
        return [{"ts": "t", "msg": m, "track": track} for m in docs], len(docs)


def run_ctx(svc, logs):
    ev = NS(started_at=datetime.now(UTC) - timedelta(seconds=600), version="v2")
    prom = FakeProm(svc, {"request_rate": {"pilot": 40, "master": 160}})
    return RunContext(event=ev, service=svc, run_id="r",
                      connectors={"opensearch": logs, "prometheus": prom})


CLOSED = "client closed request id={}"


async def test_new_template_on_pilot_fails(svc):
    logs = FakeLogs(pilot=["feature cache miss segment=%d" % i for i in range(30)]
                    + [CLOSED.format(i) for i in range(3)],
                    master=[CLOSED.format(i) for i in range(12)],
                    baseline=[CLOSED.format(i) for i in range(500)])
    r = await NewErrorLogs().run(run_ctx(svc, logs))
    assert r.status == "fail"
    assert r.data["flagged"][0]["template"] == "feature cache miss segment=<*>"
    assert r.data["flagged"][0]["why"] == "new template"
    assert r.evidence[0].kind == "logs" and "discover" in r.evidence[0].link


async def test_baseline_noise_with_equal_rate_passes(svc):
    # 12 on pilot (40 rps) vs 48 on master (160 rps): same per-request rate
    logs = FakeLogs(pilot=[CLOSED.format(i) for i in range(12)],
                    master=[CLOSED.format(i) for i in range(48)],
                    baseline=[CLOSED.format(i) for i in range(500)])
    assert (await NewErrorLogs().run(run_ctx(svc, logs))).status == "pass"


async def test_small_count_noise_above_3x_is_not_flagged(svc):
    # seen in S1: 5 on pilot vs 7 on master is 3.3x per request but within Poisson noise
    logs = FakeLogs(pilot=[CLOSED.format(i) for i in range(5)],
                    master=[CLOSED.format(i) for i in range(7)],
                    baseline=[CLOSED.format(i) for i in range(500)])
    assert (await NewErrorLogs().run(run_ctx(svc, logs))).status == "pass"


async def test_known_template_at_3x_rate_fails_and_few_occurrences_ignored(svc):
    logs = FakeLogs(pilot=[CLOSED.format(i) for i in range(40)] + ["rare thing %d" % i
                                                                  for i in range(4)],
                    master=[CLOSED.format(i) for i in range(10)],
                    baseline=[CLOSED.format(i) for i in range(500)])
    r = await NewErrorLogs().run(run_ctx(svc, logs))
    assert r.status == "fail"
    assert [f["template"] for f in r.data["flagged"]] == ["client closed request id=<*>"]
    assert "x master rate" in r.data["flagged"][0]["why"]


async def test_baseline_template_absent_from_master_window_is_elevated_not_new(svc):
    logs = FakeLogs(pilot=[CLOSED.format(i) for i in range(6)], master=[],
                    baseline=[CLOSED.format(i) for i in range(500)])
    r = await NewErrorLogs().run(run_ctx(svc, logs))
    assert r.status == "fail" and "master rate" in r.data["flagged"][0]["why"]


async def test_no_connector_skips(svc):
    ctx = RunContext(event=NS(started_at=datetime.now(UTC), version="v2"), service=svc,
                     run_id="r", connectors={})
    assert (await NewErrorLogs().run(ctx)).status == "skip"
    assert (await ErrorTemplates().run(ctx)).status == "skip"


async def test_error_templates_top_with_previous_counts(svc):
    class Windows:
        async def error_docs(self, match, since, until=None, track=None, size=500):
            msgs = (["a failed id=1"] * 5 + ["b broke"] * 2) if until is None else ["a failed id=2"]
            return [{"ts": "t", "msg": m, "track": None} for m in msgs], len(msgs)

    r = await ErrorTemplates().run(run_ctx(svc, Windows()))
    assert r.status == "pass"
    assert r.data["top"][0] == {"template": "a failed id=<*>", "now": 5, "before": 1}
    assert len(r.evidence) == 2
