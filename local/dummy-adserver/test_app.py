import random
from collections import Counter

import app

N = 20000


def run(fault, seed=1):
    rnd = random.Random(seed)
    return [app.decide(fault, rnd) for _ in range(N)]


def frac(xs, pred):
    return sum(1 for x in xs if pred(x)) / len(xs)


def test_none_baseline():
    r = run("none")
    assert 0.57 < frac(r, lambda o: o.bid) < 0.63
    assert frac(r, lambda o: o.timeout) < 0.01
    assert frac(r, lambda o: o.code >= 500) < 0.003
    msgs = [m for o in r for _, m in o.logs]
    assert all(m.startswith("client closed request id=") for m in msgs)


def test_latency():
    base = sorted(o.delay for o in run("none"))
    slow = sorted(o.delay for o in run("latency"))
    assert slow[int(N * 0.99)] - base[int(N * 0.99)] > 0.05
    assert abs(slow[N // 2] - base[N // 2]) < 0.01  # median barely moves


def test_errors():
    r = run("errors")
    assert 0.02 < frac(r, lambda o: o.code >= 500) < 0.04
    assert any(m == "upstream pricing failed status=503" for o in r for _, m in o.logs)


def test_nobid():
    r = run("nobid")
    assert 0.48 < frac(r, lambda o: o.bid) < 0.54


def test_newlog_metrics_unchanged():
    r, b = run("newlog"), run("none")
    c = Counter(m.split("=")[0] for o in r for _, m in o.logs)
    assert c["feature cache miss segment"] > 100
    assert abs(frac(r, lambda o: o.bid) - frac(b, lambda o: o.bid)) < 0.02
    assert frac(r, lambda o: o.code >= 500) < 0.003


def test_crash_starts_thread(monkeypatch):
    started = []
    monkeypatch.setattr(app, "FAULT", "crash")
    monkeypatch.setattr(app.threading, "Thread",
                        lambda target, daemon: type("T", (), {"start": lambda s: started.append(target)})())
    app._startup()
    assert started == [app._crash_later]


def test_endpoints():
    from fastapi.testclient import TestClient
    c = TestClient(app.app)
    assert c.get("/healthz").status_code == 200
    assert c.post("/bid").status_code in (200, 500)
    assert b"adserver_requests_total" in c.get("/metrics").content
