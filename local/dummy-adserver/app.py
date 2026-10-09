import asyncio
import json
import math
import os
import random
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field

from fastapi import FastAPI, Response
from prometheus_client import (CONTENT_TYPE_LATEST, Counter, Histogram,
                               generate_latest)

VERSION = os.getenv("VERSION", "v1")
TRACK = os.getenv("TRACK", "master")
FAULT = os.getenv("FAULT", "none")

BASE_BID_PROB = 0.60
BASE_TIMEOUT_P = 0.005
BASE_5XX_P = 0.001
BASE_CLOSED_LOG_P = 0.0005
INFO_SAMPLE_P = 0.01
LAT_MU = math.log(0.015)
LAT_SIGMA = 0.3
TIMEOUT_S = 0.120

REQUESTS = Counter("adserver_requests_total", "requests", ["route", "code"])
DURATION = Histogram(
    "adserver_request_duration_seconds", "request duration", ["route"],
    buckets=(.005, .01, .02, .03, .05, .075, .1, .15, .2, .3, .5, 1.0))
BID_REQUESTS = Counter("adserver_bid_requests_total", "bid requests")
BIDS = Counter("adserver_bids_total", "bids returned")
TIMEOUTS = Counter("adserver_bid_timeouts_total", "bid timeouts")
PRICE = Histogram("adserver_bid_price", "bid price",
                  buckets=(.1, .25, .5, 1, 2, 5, 10))


@dataclass
class Outcome:
    code: int = 200
    delay: float = 0.0
    bid: bool = False
    price: float = 0.0
    timeout: bool = False
    logs: list = field(default_factory=list)  # (level, msg)


def decide(fault: str, rnd: random.Random) -> Outcome:
    """Pure decision for one /bid request; all randomness comes from rnd."""
    o = Outcome()
    o.delay = rnd.lognormvariate(LAT_MU, LAT_SIGMA)
    if fault == "latency" and rnd.random() < 0.30:
        o.delay += 0.080
    if rnd.random() < BASE_TIMEOUT_P:
        o.timeout = True
        o.delay = TIMEOUT_S
    if rnd.random() < BASE_5XX_P:
        o.code = 500
    if fault == "errors" and rnd.random() < 0.03:
        o.code = 503
        o.logs.append(("ERROR", "upstream pricing failed status=503"))
    if rnd.random() < BASE_CLOSED_LOG_P:
        o.logs.append(("ERROR", f"client closed request id={rnd.randint(1, 10**6)}"))
    if fault == "newlog" and rnd.random() < 0.01:
        o.logs.append(("ERROR", f"feature cache miss segment={rnd.randint(1, 500)}"))
    p = BASE_BID_PROB * (0.85 if fault == "nobid" else 1.0)
    if o.code == 200 and not o.timeout and rnd.random() < p:
        o.bid = True
        o.price = round(rnd.uniform(0.2, 3.0), 3)
    return o


def log(level: str, msg: str, **extra):
    print(json.dumps({
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "level": level, "msg": msg, "request_id": str(uuid.uuid4()),
        "device_id": str(uuid.uuid4()),
        "ip": f"10.{random.randint(0, 255)}.{random.randint(0, 255)}.{random.randint(1, 254)}",
        "track": TRACK, "version": VERSION, **extra}), file=sys.stdout, flush=True)


def _crash_later():
    time.sleep(20)
    log("ERROR", "fatal: crash fault triggered")
    os._exit(1)


app = FastAPI()
_rnd = random.Random()


@app.on_event("startup")
def _startup():
    if FAULT == "crash":
        threading.Thread(target=_crash_later, daemon=True).start()


@app.post("/bid")
async def bid(response: Response):
    start = time.perf_counter()
    o = decide(FAULT, _rnd)
    await asyncio.sleep(o.delay)
    BID_REQUESTS.inc()
    if o.timeout:
        TIMEOUTS.inc()
    if o.bid:
        BIDS.inc()
        PRICE.observe(o.price)
    for level, msg in o.logs:
        log(level, msg)
    if o.code >= 500:
        log("ERROR", f"internal error status={o.code}")
    elif _rnd.random() < INFO_SAMPLE_P:
        log("INFO", "bid handled")
    response.status_code = o.code
    REQUESTS.labels("/bid", str(o.code)).inc()
    DURATION.labels("/bid").observe(time.perf_counter() - start)
    return {"bid": o.bid, "price": o.price}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/healthz")
def healthz():
    return {"ok": True}
