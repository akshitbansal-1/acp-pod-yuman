"""Easter eggs in verdict files, notifications and resolve notes: calm paths only."""
# ruff: noqa: F811  (pytest fixtures imported from sibling test modules)
import json
import re

from test_deploy_verify import Scripted, ev, finished, make, verdict_files  # noqa: F401
from test_triage import alert, dispatch, make_ctx, notes, triage_checks  # noqa: F401

from ops_copilot.util import eggs

FRAGMENTS = [max(re.split(r"\{\w+\}", s), key=len) for s in eggs.ALL_LINES]


def egg_in(text: str) -> bool:
    return any(f in text for f in FRAGMENTS)


def checks(pvm):
    return {"pilot_vs_master": Scripted("pilot_vs_master", pvm, ["p99_latency"]),
            "new_error_logs": Scripted("new_error_logs", ["pass"]),
            "pod_health": Scripted("pod_health", ["pass"])}


def all_notifications(tmp_path) -> str:
    return "".join(p.read_text() for p in (tmp_path / "out/notifications").glob("*.md"))


async def test_pass_gets_one_footer_and_run_data_stays_clean(make, tmp_path, monkeypatch):
    monkeypatch.delenv("OPS_EASTER_EGGS", raising=False)
    ctx = await make(checks=checks(["pass"]))
    await ctx.deploy_verify.on_deploy(ev())
    run = await finished(ctx)
    md = verdict_files(tmp_path)[0].read_text()
    assert run["status"] == "pass" and egg_in(md) and egg_in(all_notifications(tmp_path))
    body, footer = md.rstrip("\n").rsplit("\n", 1)
    assert egg_in(footer) and not egg_in(body)          # exactly one extra line, at the end
    assert not egg_in(json.dumps(run["data"]))


async def test_eggs_off_gives_plain_verdict(make, tmp_path, monkeypatch):
    monkeypatch.setenv("OPS_EASTER_EGGS", "0")
    ctx = await make(checks=checks(["pass"]))
    await ctx.deploy_verify.on_deploy(ev())
    await finished(ctx)
    md = verdict_files(tmp_path)[0].read_text()
    assert not egg_in(md) and not egg_in(all_notifications(tmp_path))


async def test_fail_never_gets_an_egg(make, tmp_path, monkeypatch):
    monkeypatch.delenv("OPS_EASTER_EGGS", raising=False)
    ctx = await make(rounds=5, checks=checks(["pass", "fail"]))
    await ctx.deploy_verify.on_deploy(ev())
    assert (await finished(ctx))["status"] == "fail"
    assert not egg_in(verdict_files(tmp_path)[0].read_text())
    assert not egg_in(all_notifications(tmp_path))
    assert not egg_in((tmp_path / "out/incidents/INC-0001/incident.md").read_text())


async def test_low_traffic_warn_line(make, tmp_path, monkeypatch):
    monkeypatch.delenv("OPS_EASTER_EGGS", raising=False)
    ctx = await make(checks=checks(["skip"]))
    await ctx.deploy_verify.on_deploy(ev())
    assert (await finished(ctx))["status"] == "warn"
    assert eggs.LOW_TRAFFIC_LINE in verdict_files(tmp_path)[0].read_text()


async def test_quick_resolve_line_and_no_egg_on_open_incident(make_ctx, tmp_path, monkeypatch):
    monkeypatch.delenv("OPS_EASTER_EGGS", raising=False)
    ctx = await make_ctx()
    await dispatch(ctx, alert(), triage_checks())
    assert not egg_in(notes(tmp_path))                  # context + AI notes stay plain
    await dispatch(ctx, alert("resolved"))
    assert eggs.QUICK_RESOLVE_LINE.format(minutes=1) in notes(tmp_path)
