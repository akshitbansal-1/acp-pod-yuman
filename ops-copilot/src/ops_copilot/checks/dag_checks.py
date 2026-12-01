"""Airflow DAG anomaly detectors used by watch_dags. Each returns a list of Anomaly."""
import asyncio
import statistics
from dataclasses import dataclass
from datetime import datetime

from ..connectors.airflow import parse_ts

HISTORY = 20


@dataclass(frozen=True)
class Anomaly:
    detector: str            # stuck | slow | failed
    dag_id: str
    task_id: str
    pool: str
    queue: str
    detail: str


def _anomaly(detector: str, ti: dict, detail: str) -> Anomaly:
    return Anomaly(detector, ti["dag_id"], ti["task_id"], ti["pool"] or "default_pool",
                   ti["queue"] or "default", detail)


async def stuck(af, now: datetime, older_than_s: float) -> list[Anomaly]:
    """queued/scheduled task instances waiting longer than older_than_s since queued_when."""
    out = []
    for ti in await af.task_instances(["queued", "scheduled"]):
        since = parse_ts(ti["queued_when"])
        if since and (now - since).total_seconds() > older_than_s:
            mins = (now - since).total_seconds() / 60
            out.append(_anomaly("stuck", ti, f"{ti['state']} for {mins:.0f} min"))
    return out


async def slow(af, now: datetime, min_s: float, factor: float = 3) -> list[Anomaly]:
    """Running longer than `factor` x the median of the task's last 20 successful runs and
    longer than min_s."""
    running = await af.task_instances(["running"])
    candidates = [ti for ti in running if ti["start_date"]
                  and (now - parse_ts(ti["start_date"])).total_seconds() > min_s]

    async def median(ti: dict) -> float | None:
        done = await af.task_instances(["success"], dag_ids=[ti["dag_id"]],
                                       task_ids=[ti["task_id"]])
        done.sort(key=lambda t: t["end_date"] or "")
        durs = [t["duration"] for t in done[-HISTORY:] if t["duration"]]
        return statistics.median(durs) if durs else None

    medians = await asyncio.gather(*[median(ti) for ti in candidates])
    out = []
    for ti, med in zip(candidates, medians, strict=True):
        elapsed = (now - parse_ts(ti["start_date"])).total_seconds()
        if med and elapsed > factor * med:
            out.append(_anomaly("slow", ti, f"running {elapsed:.0f}s, median {med:.0f}s"))
    return out


async def failed(af, since: datetime) -> list[Anomaly]:
    """Failed (retries exhausted) task instances that ended after `since`."""
    return [_anomaly("failed", ti, f"failed at {ti['end_date']}")
            for ti in await af.task_instances(["failed"], end_date_gte=since)]
