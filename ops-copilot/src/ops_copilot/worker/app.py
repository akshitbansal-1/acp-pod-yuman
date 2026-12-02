"""Worker lifecycle hosted in the single API pod during P1."""
import logging
from datetime import UTC, datetime, timedelta

from ..playbooks.deploy_verify import DeployVerify
from ..playbooks.triage_alert import TriageAlert
from ..playbooks.watch_dags import WatchDags
from ..util import eggs
from .jobs import handlers
from .runner import Runner


def configure_worker(ctx) -> None:
    ctx.deploy_verify = DeployVerify(ctx)
    ctx.triage = TriageAlert(ctx)
    ctx.watch_dags = WatchDags(ctx)
    ctx.runner = Runner(ctx.store, handlers(ctx), ctx.settings.worker_id,
                        ctx.settings.runner_concurrency, ctx.settings.lease_s)


async def start_worker(ctx) -> None:
    await ctx.jobs.enqueue(
        "dag_watch_tick", unique_key="dag_watch_tick",
        due_at=datetime.now(UTC) + timedelta(seconds=ctx.settings.tick_s))
    if ctx.profiles is not None:
        await ctx.jobs.enqueue("profile_sync", unique_key="profile_sync",
                               due_at=datetime.now(UTC) + timedelta(seconds=120))
    ctx.runner.start()
    if line := eggs.startup_line("worker"):
        logging.getLogger(__name__).info(line)
