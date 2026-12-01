import json
from datetime import UTC, datetime
from types import SimpleNamespace as NS

import httpx
import pytest
import respx
from conftest import ROOT

from ops_copilot.checks.base import RunContext
from ops_copilot.config import Config
from ops_copilot.connectors.gitea import GiteaConnector
from ops_copilot.investigator.anthropic_llm import REPORT_SCHEMA, AnthropicLLM
from ops_copilot.investigator.fake_llm import FakeLLM
from ops_copilot.investigator.llm import Budget, InvestigationContext, InvestigationError
from ops_copilot.investigator.render import render_report
from ops_copilot.investigator.tools import TOOLS, ToolBox
from ops_copilot.models import CheckResult, Evidence, Hypothesis, InvestigationReport


@pytest.fixture(scope="module")
def config():
    return Config(str(ROOT / "config"), local=True)


def make_ctx(config, results=None, connectors=None, budget=None, store=None, deploy_2h=False):
    results = results or []
    rc = RunContext(event=NS(labels={}), service=config.resolved["dummy-adserver"],
                    connectors=connectors or {}, run_id="r1", links={})
    registry = {}
    for r in results:
        for e in r.evidence:
            registry[e.id] = e
            rc._n = max(rc._n, int(e.id[2:]))
    return InvestigationContext(
        run_id="r1", trigger="alert X", service="dummy-adserver", service_summary="svc",
        results=results, registry=registry, rc=rc, store=store, config=config,
        recent_deploy_2h=deploy_2h, budget=budget or Budget())


def ev(i, kind="promql", summary="s"):
    return Evidence(id=f"ev{i}", kind=kind, summary=summary)


# ---- fake llm + render ----------------------------------------------------------------
async def test_fake_llm_one_hypothesis_per_bad_check_and_cites_recent_change(config):
    results = [
        CheckResult(check="recent_changes", status="pass", summary="1 deploy",
                    evidence=[ev(1, "change", "dummy-adserver pilot v2")],
                    data={"deploys": [{"service": "dummy-adserver", "age_h": 0.1,
                                       "evidence_id": "ev1"},
                                      {"service": "other", "age_h": 0.1, "evidence_id": "ev9"}]}),
        CheckResult(check="k8s_snapshot", status="warn", summary="restarts",
                    evidence=[ev(2, "k8s")]),
        CheckResult(check="error_templates", status="pass", summary="ok", evidence=[ev(3)]),
        CheckResult(check="pilot_vs_master", status="fail", summary="no evidence")]
    r = await FakeLLM().investigate(make_ctx(config, results, deploy_2h=True))
    assert [h.confidence for h in r.hypotheses] == ["high"]   # failing check w/o evidence skipped
    assert r.hypotheses[0].evidence_ids == ["ev2", "ev1"]
    r = await FakeLLM().investigate(make_ctx(config, results, deploy_2h=False))
    assert r.hypotheses[0].confidence == "medium"


def test_render_drops_unknown_ids_and_unsupported_hypotheses():
    registry = {"ev1": Evidence(id="ev1", kind="k8s", summary="pod restarted", link="http://l",
                                command="kubectl x")}
    report = InvestigationReport(
        summary="Pod crashes.",
        hypotheses=[Hypothesis(title="bad deploy", confidence="high",
                               evidence_ids=["ev1", "ev99"]),
                    Hypothesis(title="invented", confidence="high", evidence_ids=["ev98"])],
        next_steps=["roll back"], unknowns=["root cause"])
    md, n = render_report(report, registry, [])
    assert n == 1 and "bad deploy" in md and "invented" not in md and "ev99" not in md
    assert "**ev1** pod restarted" in md and "[explore](http://l)" in md and "`kubectl x`" in md
    assert "roll back" in md and "root cause" in md


def test_render_without_supported_hypothesis_lists_deterministic_findings():
    results = [CheckResult(check="k8s_snapshot", status="warn", summary="1 abnormal pod",
                           evidence=[ev(1, "k8s", "pod a: CrashLoopBackOff")])]
    report = InvestigationReport(
        summary="x", hypotheses=[Hypothesis(title="t", confidence="low", evidence_ids=["nope"])],
        next_steps=[], unknowns=[])
    md, n = render_report(report, {"ev1": results[0].evidence[0]}, results)
    assert n == 0 and "AI investigation found no supported hypothesis" in md
    assert "pod a: CrashLoopBackOff" in md


# ---- tools ------------------------------------------------------------------------------
def test_tool_definitions_are_strict_and_fully_required():
    assert len(TOOLS) == 7
    for t in TOOLS:
        s = t["input_schema"]
        assert t["strict"] is True and s["additionalProperties"] is False
        assert set(s["required"]) == set(s["properties"])


class FakeProm:
    async def query_range(self, q, start, end, step):
        return [{"metric": {"track": f"t{i}"}, "values": [[0, "1"], [1, "3"], [2, "NaN"]]}
                for i in range(25)]


class FakeStore:
    async def recent_deploys(self, hours):
        return [{"service": "dummy-adserver", "track": "pilot", "version": "v2",
                 "started_at": datetime.now(UTC).isoformat(), "revision": "abc"}]


async def test_query_metrics_summarizes_caps_series_and_registers_evidence(config):
    ctx = make_ctx(config, connectors={"prometheus": FakeProm()})
    text, err = await ToolBox(ctx).run("query_metrics", {"promql": "up", "minutes_back": 10})
    out = json.loads(text)
    assert not err and len(out["series"]) == 20 and "20 of 25" in out["note"]
    assert out["series"][0] == {"labels": {"track": "t0"}, "min": 1.0, "max": 3.0, "last": 3.0}
    assert ctx.registry[out["evidence_id"]].kind == "promql"


async def test_tool_errors_and_unknown_tools_are_reported_not_raised(config):
    box = ToolBox(make_ctx(config, connectors={}))
    text, err = await box.run("search_logs", {"service": "dummy-adserver", "text": "",
                                              "level": "ERROR", "minutes_back": 5})
    assert err and "opensearch connector not available" in text
    assert (await box.run("nope", {}))[1]
    text, err = await box.run("deploy_diff", {"service": "s", "revision": "main; rm"})
    assert err
    text, err = await box.run("airflow_tasks", {"state": "queued", "minutes_back": 5})
    assert not err and "airflow connector not available" in text


async def test_recent_changes_tool_and_result_redaction(config):
    ctx = make_ctx(config, store=FakeStore())
    text, err = await ToolBox(ctx).run("recent_changes", {"hours_back": 3})
    assert not err and json.loads(text)["deploys"][0]["version"] == "v2"

    class Ips:
        def list_pods(self, ns, sel):
            raise RuntimeError("connect to 10.1.2.3:443 failed")
    box = ToolBox(make_ctx(config, connectors={"kubernetes": Ips()}))
    text, err = await box.run("k8s_pods", {"namespace": "a", "label_selector": ""})
    assert err and "10.1.2.3" not in text and "<ip>" in text


@respx.mock
async def test_deploy_diff_tool_caps_lines(config):
    respx.get("http://gitea:3000/ops/gitops/commit/abcdef1.diff").mock(
        return_value=httpx.Response(200, text="\n".join(f"+line {i}" for i in range(500))))
    ctx = make_ctx(config, connectors={"gitea": GiteaConnector({"url": "http://gitea:3000"})})
    text, err = await ToolBox(ctx).run("deploy_diff", {"service": "dummy-adserver",
                                                       "revision": "abcdef1"})
    out = json.loads(text)
    assert not err and out["diff"].count("\n") == 299 and "300 of 500" in out["note"]


# ---- anthropic loop (fake client, no network) ----------------------------------------
def block(**kw):
    return NS(**kw)


def reply(stop, *content):
    return NS(stop_reason=stop, content=list(content),
              model_dump=lambda mode="json": {"stop_reason": stop, "n": len(content)})


def tool_use(i, name="recent_changes", **args):
    return block(type="tool_use", id=f"tu{i}", name=name, input=args or {"hours_back": 1})


def final(report: dict):
    return reply("end_turn", block(type="text", text=json.dumps(report)))


GOOD = {"summary": "s", "hypotheses": [{"title": "h", "confidence": "low",
                                         "evidence_ids": ["ev1"]}],
        "next_steps": [], "unknowns": []}


class Scripted(AnthropicLLM):
    def __init__(self, replies, trace_dir=None):
        super().__init__("claude-sonnet-5-5", "medium", trace_dir)
        self.replies, self.calls = list(replies), []

    def _call(self, messages, max_tokens, timeout):
        self.calls.append([dict(m) for m in messages])
        return self.replies.pop(0)


async def test_tool_loop_returns_all_results_in_one_user_message_and_traces(config, tmp_path):
    llm = Scripted([reply("tool_use", tool_use(1), tool_use(2)), final(GOOD)], tmp_path)
    ctx = make_ctx(config, store=FakeStore())
    r = await llm.investigate(ctx)
    assert r.hypotheses[0].evidence_ids == ["ev1"]
    last = llm.calls[1][-1]
    assert last["role"] == "user" and [b["tool_use_id"] for b in last["content"]] == ["tu1", "tu2"]
    assert llm.calls[1][-2]["role"] == "assistant"
    lines = (tmp_path / "r1.jsonl").read_text().splitlines()
    assert len(lines) == 2 and json.loads(lines[0])["turn"] == 0


async def test_report_tolerates_fences_and_missing_optional_lists(config):
    text = '```json\n{"summary": "s", "hypotheses": []}\n```'
    llm = Scripted([reply("end_turn", block(type="text", text=text))])
    r = await llm.investigate(make_ctx(config))
    assert r.next_steps == [] and r.unknowns == [] and r.hypotheses == []


async def test_tool_budget_exhausted_answers_with_error_results(config):
    llm = Scripted([reply("tool_use", tool_use(1), tool_use(2), tool_use(3)), final(GOOD)])
    await llm.investigate(make_ctx(config, store=FakeStore(), budget=Budget(max_tool_calls=1)))
    results = llm.calls[1][-1]["content"]
    assert [r["is_error"] for r in results] == [False, True, True]
    assert results[1]["content"] == "Tool budget exhausted. Write the final report now."


@pytest.mark.parametrize("replies,msg", [
    ([reply("refusal")], "refused"),
    ([reply("max_tokens")], "max_tokens"),
    ([reply("end_turn", block(type="text", text="not json"))], "unparseable"),
    ([reply("tool_use", tool_use(1))] * 2, "turn budget"),
])
async def test_failures_become_investigation_error(config, replies, msg):
    llm = Scripted(replies)
    with pytest.raises(InvestigationError, match=msg):
        await llm.investigate(make_ctx(config, store=FakeStore(), budget=Budget(max_turns=2)))


async def test_api_errors_are_mapped(config):
    import anthropic

    class Boom(AnthropicLLM):
        def _call(self, *a):
            raise anthropic.APIConnectionError(request=httpx.Request("POST", "http://x"))

    with pytest.raises(InvestigationError, match="cannot reach"):
        await Boom("m", "medium").investigate(make_ctx(config))


async def test_trace_has_no_raw_ip_addresses(config, tmp_path):
    ip_reply = NS(stop_reason="end_turn",
                  content=[block(type="text", text=json.dumps(GOOD))],
                  model_dump=lambda mode="json": {"text": "client 10.244.1.17 failed"})
    llm = Scripted([ip_reply], tmp_path)
    ctx = make_ctx(config)
    ctx.trigger = "pod on 192.168.5.4 restarting"
    await llm.investigate(ctx)
    text = (tmp_path / "r1.jsonl").read_text()
    assert "10.244.1.17" not in text and "192.168.5.4" not in text and "<ip>" in text


def test_report_schema_is_closed_and_matches_the_model():
    assert REPORT_SCHEMA["additionalProperties"] is False
    assert set(REPORT_SCHEMA["required"]) == set(InvestigationReport.model_fields)
    assert set(REPORT_SCHEMA["properties"]["hypotheses"]["items"]["required"]) == set(
        Hypothesis.model_fields)
