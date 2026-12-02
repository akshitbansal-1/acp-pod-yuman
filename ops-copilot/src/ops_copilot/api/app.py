"""API service: read-only over Postgres, plus POST /api/feedback (docs/ARCHITECTURE-V2.md 5).

Run with `uvicorn ops_copilot.api.app:create_app --factory`. Needs OPS_DATABASE_URL; reads the
central config (OPS_CONFIG_DIR, OPS_LOCAL) only to show resolved service profiles.
"""
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from ..config import Config
from ..db.pool import open_pool
from ..db.store import Store
from ..profiles.resolve import resolve
from ..settings import Settings
from ..util import eggs
from . import schemas
from .queries import Queries

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger(__name__)
MOOD_CACHE_S = 10
Limit = Query(50, ge=1, le=1000)


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        s = settings or Settings.from_env()
        pool = await open_pool(s.database_url)
        app.state.settings = s
        app.state.config = Config(s.config_dir, local=s.local)
        app.state.store = Store(pool)
        app.state.q = Queries(app.state.store)
        app.state.mood = (0.0, "calm")
        if line := eggs.startup_line("api"):
            log.info(line)
        try:
            yield
        finally:
            await pool.close()

    app = FastAPI(title="ops-copilot API", lifespan=lifespan,
                  openapi_tags=[{"name": n} for n in
                                ("services", "changes", "runs", "incidents", "system")])

    def q(request: Request) -> Queries:
        return request.app.state.q

    @app.middleware("http")
    async def mood_header(request: Request, call_next):
        response = await call_next(request)
        state = request.app.state
        if eggs.enabled() and hasattr(state, "q"):
            at, mood = state.mood
            if time.monotonic() - at > MOOD_CACHE_S:
                try:
                    mood = eggs.mood(await state.q.open_incident_count())
                    state.mood = (time.monotonic(), mood)
                except Exception:  # a header must never fail a request
                    log.warning("mood header skipped", exc_info=True)
            response.headers["X-Ops-Copilot-Mood"] = mood
        return response

    @app.get("/healthz", response_model=schemas.Health)
    async def healthz():
        return {"ok": True}

    @app.get("/readyz", response_model=schemas.Health)
    async def readyz(request: Request):
        try:
            return {"ok": await q(request).ping()}
        except Exception as exc:
            return JSONResponse({"ok": False, "detail": type(exc).__name__}, status_code=503)

    # ---- services ------------------------------------------------------------------------
    @app.get("/api/services", response_model=list[schemas.ServiceSummary], tags=["services"])
    async def services(request: Request):
        return await q(request).services()

    @app.get("/api/services/{name}", response_model=schemas.ServiceDetail, tags=["services"])
    async def service(request: Request, name: str):
        queries = q(request)
        row = await queries.service_profile(name)
        if row is None:
            raise HTTPException(404, "service not found")
        resolved, error = None, None
        if row["valid"]:
            config = request.app.state.config
            try:
                resolved = asdict(resolve(row["spec"], config.archetypes, config.signals,
                                          config.local))
            except Exception as exc:  # shown to the user, never fatal
                error = f"{type(exc).__name__}: {exc}"
        return {"name": name, "owner": (row["spec"].get("metadata") or {}).get("owner"),
                "valid": row["valid"], "errors": row["errors"], "source": row["source"],
                "path": row["path"], "ref": row["ref"], "loaded_at": row["loaded_at"],
                "profile": row["spec"], "resolved": resolved, "resolve_error": error,
                "history": await queries.profile_history(row["source"], row["path"]),
                "runs": await queries.run_summaries(name)}

    # ---- changes and events --------------------------------------------------------------
    @app.get("/api/changes", response_model=list[schemas.Change], tags=["changes"])
    async def changes(request: Request, service: str | None = None, kind: str | None = None,
                      since: datetime | None = None, before: int | None = None,
                      limit: int = Limit):
        return await q(request).changes(service, kind, since, before, limit)

    @app.get("/api/events", tags=["changes"])
    async def events(request: Request, kind: str | None = None, service: str | None = None,
                     before: str | None = None, limit: int = Limit) -> list[dict]:
        return await q(request).events(kind, service, before, limit)

    # ---- runs ----------------------------------------------------------------------------
    @app.get("/api/runs", response_model=list[schemas.Run], tags=["runs"])
    async def runs(request: Request, playbook: str | None = None, service: str | None = None,
                   status: str | None = None, before: str | None = None, limit: int = Limit):
        return await q(request).runs(playbook, service, status, before, limit)

    @app.get("/api/runs/{run_id}", response_model=schemas.RunDetail, tags=["runs"])
    async def run(request: Request, run_id: str):
        queries = q(request)
        row = await queries.run(run_id)
        if row is None:
            raise HTTPException(404, "run not found")
        rounds = await queries.rounds(run_id) or row["data"].get("rounds", [])
        return {**Store._run(row), "rounds": rounds, "notes": await queries.run_notes(run_id),
                "feedback": await queries.feedback(run_id),
                "pass_streak": await queries.pass_streak(row)}

    @app.post("/api/feedback", status_code=201, tags=["runs"])
    async def feedback(request: Request, fb: schemas.FeedbackIn) -> dict:
        if fb.rating not in ("up", "down"):
            raise HTTPException(422, "rating must be up or down")
        store = request.app.state.store
        if await store.get_run(fb.run_id) is None:
            raise HTTPException(404, "run not found")
        await store.add_feedback(fb.run_id, fb.rating, fb.comment)
        return {"ok": True}

    # ---- incidents and notifications ------------------------------------------------------
    @app.get("/api/incidents", response_model=list[schemas.Incident], tags=["incidents"])
    async def incidents(request: Request, status: str | None = None, service: str | None = None,
                        before: str | None = None, limit: int = Query(200, ge=1, le=1000)):
        return await q(request).incidents(status, service, before, limit)

    @app.get("/api/incidents/{incident_id}", response_model=schemas.IncidentDetail,
             tags=["incidents"])
    async def incident(request: Request, incident_id: str):
        row = await q(request).incident(incident_id)
        if row is None:
            raise HTTPException(404, "incident not found")
        return row

    @app.get("/api/notifications", response_model=list[schemas.Notification],
             tags=["incidents"])
    async def notifications(request: Request, before: str | None = None, limit: int = Limit):
        return await q(request).notifications(before, limit)

    # ---- system --------------------------------------------------------------------------
    @app.get("/api/system", response_model=schemas.System, tags=["system"])
    async def system(request: Request):
        queries, s = q(request), request.app.state.settings
        return {"jobs": await queries.job_counts(),
                "oldest_due_job_age_s": await queries.oldest_due_job_age_s(),
                "llm_mode": s.llm_mode,
                "llm_runs_today": await request.app.state.store.llm_runs_today(),
                "llm_max_runs_per_day": s.llm_max_runs_per_day,
                "last_profile_sync": await queries.last_profile_sync(),
                "easter_eggs": eggs.enabled()}

    @app.get("/api/teapot", include_in_schema=False)
    async def teapot():
        if not eggs.enabled():
            raise HTTPException(404, "Not Found")
        return JSONResponse({"detail": eggs.TEAPOT_DETAIL}, status_code=418)

    return app
