import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .adapters.base import AdapterError
from .context import build_context
from .lint_config import check_config
from .models import AlertEvent, TickEvent
from .playbooks.deploy_verify import DeployVerify
from .playbooks.triage_alert import TriageAlert
from .playbooks.watch_dags import WatchDags
from .queue import EventQueue
from .router import Router
from .scheduler import run_scheduler
from .settings import Settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


class Feedback(BaseModel):
    run_id: str
    rating: str  # "up" | "down"
    comment: str = ""


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        ctx = build_context(settings)
        stale = ctx.store.fail_stale_runs()
        if stale:
            logging.getLogger(__name__).warning("marked %d interrupted run(s) as error", stale)
        prom = ctx.connectors.get("prometheus")
        if prom and ctx.config.resolved:
            ok, _ = await prom.healthcheck()
            if ok:
                errors, warnings = await check_config(ctx.config, prom)
                for w in warnings:
                    logging.getLogger(__name__).warning("config: %s", w)
                if errors:
                    raise RuntimeError("config check failed: " + "; ".join(errors))
            else:
                logging.getLogger(__name__).warning("prometheus unreachable; skipped config check")
        ctx.deploy_verify = DeployVerify(ctx)
        ctx.triage = TriageAlert(ctx)
        ctx.watch_dags = WatchDags(ctx)
        ctx.queue = EventQueue(Router(ctx).handle, settings.workers)
        ctx.queue.start()
        sched = asyncio.create_task(run_scheduler(ctx.queue, settings.tick_s))
        app.state.ctx = ctx
        yield
        sched.cancel()
        await ctx.queue.stop()
        await ctx.deploy_verify.shutdown()

    app = FastAPI(title="ops-copilot", lifespan=lifespan)

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    @app.get("/readyz")
    async def readyz(request: Request):
        ctx = request.app.state.ctx
        results = {n: await c.healthcheck() for n, c in ctx.connectors.items()}
        body = {n: {"ok": ok, "detail": d} for n, (ok, d) in results.items()}
        ok = all(r[0] for r in results.values())
        return JSONResponse(body, status_code=200 if ok else 503)

    @app.post("/hooks/{source_name}", status_code=202)
    async def hook(source_name: str, request: Request):
        ctx = request.app.state.ctx
        adapter = ctx.sources.get(source_name)
        if adapter is None:
            raise HTTPException(404, f"unknown source {source_name}")
        body = await request.body()
        try:
            events = await asyncio.to_thread(adapter.parse, dict(request.headers), body)
        except AdapterError as e:
            raise HTTPException(422, str(e)) from e
        ids = []
        for e in events:
            if isinstance(e, AlertEvent) and e.service is None:
                e = e.model_copy(update={"service": ctx.config.resolve_service(e.labels)})
            eid = ctx.store.save_event(e)
            ctx.queue.put(eid, e)
            ids.append(eid)
        return {"event_ids": ids}

    @app.get("/api/events")
    async def events(request: Request, kind: str | None = None, service: str | None = None,
                     limit: int = 50):
        return request.app.state.ctx.store.list_events(kind, service, limit)

    @app.get("/api/runs")
    async def runs(request: Request, playbook: str | None = None, service: str | None = None,
                   status: str | None = None, limit: int = 50):
        return request.app.state.ctx.store.list_runs(playbook, service, status, limit)

    @app.get("/api/runs/{run_id}")
    async def run(request: Request, run_id: str):
        r = request.app.state.ctx.store.get_run(run_id)
        if r is None:
            raise HTTPException(404, "run not found")
        return r

    @app.get("/api/incidents")
    async def incidents(request: Request, status: str | None = None):
        return request.app.state.ctx.incidents.list_incidents(status)

    @app.post("/api/feedback", status_code=201)
    async def feedback(request: Request, fb: Feedback):
        if fb.rating not in ("up", "down"):
            raise HTTPException(422, "rating must be up or down")
        ctx = request.app.state.ctx
        if ctx.store.get_run(fb.run_id) is None:
            raise HTTPException(404, "run not found")
        ctx.store.add_feedback(fb.run_id, fb.rating, fb.comment)
        return {"ok": True}

    @app.post("/api/dev/tick", status_code=202)
    async def dev_tick(request: Request):
        if not settings.dev:
            raise HTTPException(404, "not found")
        request.app.state.ctx.queue.put(None, TickEvent(at=datetime.now(UTC)))
        return {"queued": True}

    return app
