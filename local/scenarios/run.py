#!/usr/bin/env python3
"""Acceptance scenarios (plan section 17). Stdlib only.

Usage: python3 local/scenarios/run.py S1 [S2 ...]     (needs `make ui` port-forwards)
Each scenario: reset -> wait for traffic -> action -> poll for expectation -> reset.
Writes local/out/scenario-report.md for the scenarios run in this invocation.
"""
import json
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
OPS, PROM = "http://localhost:8080", "http://localhost:9090"
SERVICE = "dummy-adserver"
OUT = ROOT / "local" / "out"


def get(url: str):
    with urllib.request.urlopen(url, timeout=60) as r:
        return json.load(r)


def sh(*cmd: str) -> str:
    return subprocess.run(cmd, cwd=ROOT, check=True, capture_output=True, text=True).stdout


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


def wait_for(fn, timeout: float, every: float = 10, what: str = "condition"):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(every)
    raise TimeoutError(f"timed out waiting for {what}")


def both_tracks_have_traffic() -> bool:
    q = urllib.parse.quote("sum by (track)(rate(adserver_requests_total[1m]))")
    res = get(f"{PROM}/api/v1/query?query={q}")["data"]["result"]
    rates = {r["metric"]["track"]: float(r["value"][1]) for r in res}
    return rates.get("pilot", 0) > 5 and rates.get("master", 0) > 20


def settled(version: str = "v1") -> bool:
    items = json.loads(sh("kubectl", "--context", "kind-ops-lab", "-n", "adserver", "get", "deploy", "-o", "json"))["items"]
    return len(items) == 2 and all(
        d["metadata"]["labels"]["version"] == version
        and d["status"].get("updatedReplicas") == d["spec"]["replicas"]
        == d["status"].get("readyReplicas") == d["status"].get("replicas")
        for d in items)


def reset() -> None:
    sh("local/scripts/reset.sh")
    wait_for(settled, 300, 5, "reset rollout")
    wait_for(both_tracks_have_traffic, 300, 10, "traffic on both tracks")


def fresh_version() -> str:
    return f"v{uuid4().hex[:16]}"


def deploy(version: str, fault: str) -> datetime:
    t0 = datetime.now(UTC)
    sh("local/scripts/deploy_pilot.sh", version, fault)
    log(f"deployed pilot {version} fault={fault}")
    return t0


def find_run(version: str, since: datetime) -> dict | None:
    runs = get(f"{OPS}/api/runs?playbook=deploy_verify&service={SERVICE}&limit=50")
    for r in runs:
        if r["data"]["event"]["version"] == version and \
                datetime.fromisoformat(r["started_at"]) >= since:
            return r
    return None


def wait_run_done(version: str, since: datetime, timeout: float) -> dict:
    def done():
        r = find_run(version, since)
        return r if r and r["status"] not in ("pending", "running") else None
    return wait_for(done, timeout, 15, f"verify run for {version} to finish")


def incident_for(run_id: str) -> dict | None:
    for i in get(f"{OPS}/api/incidents"):
        if i["name"] == "DeployVerificationFailed" and i["status"] == "open":
            if run_id in (OUT / "incidents" / i["id"] / "incident.md").read_text():
                return i
    return None


def expect_fail(fault: str, signal: str, timeout: float):
    def scenario(res: dict):
        version = fresh_version()
        since = deploy(version, fault)
        run = wait_run_done(version, since, timeout)
        res["run"] = run["id"]
        ok = run["status"] == "fail" and signal in run["data"].get("failing_signals", [])
        verdict_file = OUT / "deploys" / SERVICE / f"{run['id']}.md"
        ok = ok and verdict_file.exists() and incident_for(run["id"]) is not None
        res["notes"] = f"status={run['status']} failing={run['data'].get('failing_signals')}"
        return ok
    return scenario


def s1(res: dict):
    version = fresh_version()
    since = deploy(version, "none")
    run = wait_run_done(version, since, 15 * 60)
    res["run"] = run["id"]
    res["notes"] = f"status={run['status']} rounds={[r['status'] for r in run['data']['rounds']]}"
    return run["status"] == "pass"


def s4(res: dict):
    """Logs-only regression: metrics unchanged, new ERROR template on the pilot."""
    version = fresh_version()
    since = deploy(version, "newlog")
    run = wait_run_done(version, since, 10 * 60)
    res["run"] = run["id"]
    results = [x for r in run["data"]["rounds"] for x in r["results"]]
    pvm = [x["status"] for x in results if x["check"] == "pilot_vs_master"]
    nel = [x["status"] for x in results if x["check"] == "new_error_logs"]
    res["notes"] = f"status={run['status']} pilot_vs_master={pvm} new_error_logs={nel}"
    return (run["status"] == "fail" and pvm and set(pvm) == {"pass"} and nel[-1] == "fail"
            and (OUT / "deploys" / SERVICE / f"{run['id']}.md").exists()
            and incident_for(run["id"]) is not None)


def open_incidents(name: str) -> list[dict]:
    return [i for i in get(f"{OPS}/api/incidents") if i["name"] == name and i["status"] == "open"]


def s5(res: dict):
    """Crash fault: restarts alert -> incident whose triage note lists the pilot deploy as a
    recent change and whose AI note cites it."""
    wait_for(lambda: not open_incidents("AdserverPodRestarting"), 600, 15,
             "previous AdserverPodRestarting incident to resolve")
    version = fresh_version()
    t0 = deploy(version, "crash").strftime("%Y-%m-%dT%H:%M:%SZ")

    def incident():
        for i in open_incidents("AdserverPodRestarting"):
            if i["opened_at"] >= t0:
                return i
        return None
    inc = wait_for(incident, 10 * 60, 15, "AdserverPodRestarting incident")
    res["run"] = inc["id"]
    path = OUT / "incidents" / inc["id"] / "incident.md"
    wait_for(lambda: "## AI investigation" in path.read_text(), 8 * 60, 10, "AI note")
    text = path.read_text()
    triage, ai = text.split("## AI investigation", 1)
    recent = triage.split("### recent_changes", 1)[-1].split("###", 1)[0]
    deploy_text = f"pilot {version}"
    cites = [ln for ln in ai.splitlines() if deploy_text in ln and ln.startswith("- **ev")]
    res["notes"] = (f"incident={inc['id']} version={version} "
                    f"recent_changes_lists_deploy={deploy_text in recent} "
                    f"ai_cites_deploy={bool(cites)}")
    return deploy_text in recent and bool(cites)


def s6(res: dict):
    """Fill the airflow-workers pool: task pods stay Pending, DAG tasks stay queued, ONE capacity
    incident mentioning FailedScheduling and the pool; after freeing it tasks run again."""
    name = "DagCapacityOrSharedFailure"
    wait_for(lambda: not open_incidents(name), 600, 15, f"previous {name} incident to resolve")
    t0 = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def since_t0() -> list[dict]:
        return [i for i in get(f"{OPS}/api/incidents") if i["name"] == name and i["opened_at"] >= t0]
    try:
        log(sh("local/scripts/nodepool_full.sh").strip())
        inc = wait_for(lambda: since_t0()[:1] and since_t0()[0], 12 * 60, 15, f"{name} incident")
        res["run"] = inc["id"]
        path = OUT / "incidents" / inc["id"] / "incident.md"
        wait_for(lambda: "FailedScheduling" in path.read_text(), 3 * 60, 10, "FailedScheduling in note")
        text = path.read_text()
        noted = "FailedScheduling" in text and "airflow-workers" in text
    finally:
        log(sh("local/scripts/nodepool_free.sh").strip())

    def recovered() -> bool:
        pods = json.loads(sh("kubectl", "--context", "kind-ops-lab", "-n", "airflow", "get", "pods",
                             "-o", "json"))["items"]
        pending = [p for p in pods if p["status"]["phase"] == "Pending"]
        running = [p for p in pods if p["metadata"]["name"].startswith("report")
                   and p["status"]["phase"] in ("Running", "Succeeded")]
        return not pending and bool(running) and not open_incidents(name)
    wait_for(recovered, 8 * 60, 15, "tasks to run again and the incident to resolve")
    incidents = since_t0()
    res["notes"] = f"incidents={[i['id'] for i in incidents]} note_has_FailedScheduling_and_pool={noted}"
    return noted and len(incidents) == 1


def s8(res: dict):
    bad, runs = [], []
    try:
        for _ in range(5):
            version = fresh_version()
            since = deploy(version, "none")
            wait_for(lambda: find_run(version, since), 300, 5, "run to start")
            time.sleep(150)
            sh("make", "load", "RATE=400")
            log("load -> 400")
            time.sleep(180)
            sh("make", "load", "RATE=200")
            log("load -> 200")
            run = wait_run_done(version, since, 20 * 60)
            runs.append(f"{version}:{run['status']}")
            if run["status"] == "fail":
                bad.append(run["id"])
    finally:
        sh("make", "load", "RATE=200")
    res["notes"] = "runs " + " ".join(runs)
    res["run"] = ",".join(bad) or "-"
    return not bad


def s9(res: dict):
    version = fresh_version()
    since = deploy(version, "latency")

    def first_round():
        run = find_run(version, since)
        if run and run["status"] in ("pending", "running") and len(run["data"]["rounds"]) == 1:
            return run
        return None

    run = wait_for(first_round, 8 * 60, 2, "first persisted round")
    rid = run["id"]
    res["run"] = rid
    restart = sh("bash", "local/scripts/restart_ops.sh").strip().splitlines()[-1]

    def finished():
        current = get(f"{OPS}/api/runs/{rid}")
        return current if current["status"] not in ("pending", "running") else None

    run = wait_for(finished, 8 * 60, 5, f"run {rid} to finish after restart")
    rounds = [round_["n"] for round_ in run["data"]["rounds"]]
    errors = get(f"{OPS}/api/runs?status=error&limit=1000")
    res["notes"] = f"run={rid} rounds={rounds} restart={restart} errors={len(errors)}"
    return (run["status"] == "fail" and len(rounds) >= 2
            and rounds == list(range(1, len(rounds) + 1))
            and "p99_latency" in run["data"].get("failing_signals", []) and not errors)


def s10(res: dict):
    """Run with only the lab initial-delay override removed before starting S10."""
    delay = 30
    version = fresh_version()
    since = datetime.now(UTC)
    try:
        revision = sh("bash", "local/scripts/set_profile.sh", str(delay), version, "latency").strip()
        run = wait_for(lambda: find_run(version, since), 5 * 60, 2, "profile-revision run")
        rid = run["id"]
        res["run"] = rid
        ref = run.get("profile_ref") or {}
        expected_due = datetime.fromisoformat(run["data"]["event"]["started_at"])
        due = datetime.fromisoformat(run["data"]["first_round_due_at"])
        actual_delay = (due - expected_due).total_seconds()
        snapshot_delay = run["profile_snapshot"]["verify"]["warmup_s"]
        if ref.get("ref") != revision or actual_delay != delay or snapshot_delay != delay:
            res["notes"] = (f"profile_ref={ref} expected_ref={revision} "
                            f"due_delay={actual_delay}s snapshot_delay={snapshot_delay}s")
            return False
        run = wait_run_done(version, since, 8 * 60)
        rounds = run["data"].get("rounds", [])
        first_at = datetime.fromisoformat(rounds[0]["at"]) if rounds else None
        res["notes"] = (f"profile_ref={revision} delay={actual_delay:.0f}s due={due.isoformat()} "
                        f"first_round={first_at} status={run['status']}")
        return bool(first_at and first_at >= due and run["status"] != "error")
    finally:
        sh("bash", "local/scripts/set_profile.sh", "300", "v1", "none")


SCENARIOS = {
    "S1": ("deploy-pilot FAULT=none -> run ends pass", s1),
    "S2": ("deploy-pilot FAULT=latency -> fail on p99_latency, verdict + incident",
           expect_fail("latency", "p99_latency", 8 * 60)),
    "S3": ("deploy-pilot FAULT=nobid -> fail on bid_rate",
           expect_fail("nobid", "bid_rate", 8 * 60)),
    "S4": ("deploy-pilot FAULT=newlog -> metrics pass, new_error_logs fails, run fail", s4),
    "S5": ("deploy-pilot FAULT=crash -> restarts incident, triage lists the deploy, AI note "
           "cites it", s5),
    "S6": ("nodepool_full -> one DagCapacityOrSharedFailure incident (FailedScheduling, "
           "airflow-workers); tasks run again after nodepool_free", s6),
    "S8": ("5x clean deploy with load spike -> no run ends fail", s8),
    "S9": ("restart after round 1 -> same run resumes and fails on p99_latency", s9),
    "S10": ("profile delay and pilot in one commit -> exact revision and first-round due time", s10),
}


def write_report(results: list[dict]) -> None:
    lines = [f"# Scenario report · {datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ}", "",
             "| scenario | result | duration | run | notes |", "|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['id']} {r['title']} | {r['result']} | {r['secs']:.0f}s "
                     f"| {r.get('run', '-')} | {r.get('notes', '')} |")
    (OUT / "scenario-report.md").write_text("\n".join(lines) + "\n")


def main(ids: list[str]) -> int:
    results = []
    for sid in ids:
        title, fn = SCENARIOS[sid]
        res = {"id": sid, "title": title}
        log(f"=== {sid}: {title}")
        t0 = time.time()
        try:
            reset()
            res["result"] = "PASS" if fn(res) else "FAIL"
        except Exception as e:  # timeout or API error is a failure, not a crash
            res["result"], res["notes"] = "FAIL", f"{type(e).__name__}: {e}"
        finally:
            try:
                reset()
            except Exception as e:
                log(f"final reset failed: {e}")
        res["secs"] = time.time() - t0
        log(f"{res['result']} {sid} run={res.get('run', '-')} {res.get('notes', '')}")
        results.append(res)
    write_report(results)
    return 0 if all(r["result"] == "PASS" for r in results) else 1


if __name__ == "__main__":
    ids = sys.argv[1:] or ["S1", "S2", "S3", "S8"]
    unknown = [i for i in ids if i not in SCENARIOS]
    if unknown:
        sys.exit(f"unknown scenario(s): {unknown}; known: {sorted(SCENARIOS)}")
    sys.exit(main(ids))
