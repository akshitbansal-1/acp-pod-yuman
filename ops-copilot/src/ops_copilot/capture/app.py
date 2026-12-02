"""Webhook intake acknowledges only durable Kafka delivery; no playbooks or profiles."""
import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import yaml
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from ..bus.kafka import KafkaBus
from ..connectors.kubernetes import KubernetesConnector
from ..db.capture import CaptureStore
from ..db.pool import open_pool
from ..settings import Settings
from ..util import eggs
from .base import CaptureError, route
from .registry import PLUGINS

log = logging.getLogger(__name__)


async def heartbeat(store, plugins):
    while True:
        await asyncio.sleep(30)
        try:
            for plugin in plugins.values():
                await store.heartbeat(plugin.name, plugin.mode)
        except Exception as exc:
            log.error("capture heartbeat failed: %s", type(exc).__name__)


def create_app(settings: Settings | None = None, bus=None, kubernetes=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        s = settings or Settings.from_env()
        cfg = yaml.safe_load((Path(s.config_dir) / "capture.yaml").read_text()) or {}
        pool = await open_pool(s.database_url)
        client = bus if bus is not None else KafkaBus(s.kafka_bootstrap)
        task = None
        try:
            await client.start()
            store = CaptureStore(pool)
            connector = (kubernetes if kubernetes is not None else
                         KubernetesConnector(cfg.get("kubernetes", {"in_cluster": True})))
            ctx = SimpleNamespace(kubernetes=connector)
            plugins = {p["name"]: PLUGINS[p["type"]](p, ctx) for p in cfg.get("plugins", [])}
            app.state.bus, app.state.store, app.state.plugins = client, store, plugins
            for plugin in plugins.values():
                await store.heartbeat(plugin.name, plugin.mode)
            task = asyncio.create_task(heartbeat(store, plugins))
            if line := eggs.startup_line("capture"):
                log.info(line)
            yield
        finally:
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            await client.stop()
            await pool.close()

    app = FastAPI(title="ops-copilot capture", lifespan=lifespan)

    async def failed(store, name, error):
        try:
            await store.failed(name, error)
        except Exception as exc:
            log.error("capture status write failed: %s", type(exc).__name__)

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    @app.get("/readyz")
    async def readyz(request: Request):
        state = request.app.state
        results = {"database": await state.store.healthcheck(),
                   "kafka": await state.bus.healthcheck()}
        for name, plugin in state.plugins.items():
            results[name] = await plugin.healthcheck()
        body = {name: {"ok": ok, "detail": detail} for name, (ok, detail) in results.items()}
        return JSONResponse(body, status_code=200 if all(x[0] for x in results.values()) else 503)

    @app.post("/hooks/{name}", status_code=202)
    async def hook(name: str, request: Request):
        state = request.app.state
        plugin = state.plugins.get(name)
        if plugin is None:
            raise HTTPException(404, "unknown capture plugin")
        try:
            envelopes = await asyncio.to_thread(plugin.parse, dict(request.headers),
                                               await request.body())
        except CaptureError as exc:
            await failed(state.store, name, str(exc))
            raise HTTPException(422, str(exc)) from exc
        try:
            async with asyncio.timeout(10):
                for envelope in envelopes:
                    topic, key = route(envelope)
                    await state.bus.publish(topic, key, envelope)
            await state.store.received(name, datetime.now(UTC))
        except Exception as exc:
            await failed(state.store, name, type(exc).__name__)
            raise HTTPException(503, "event delivery unavailable") from exc
        return {"event_ids": [envelope.id for envelope in envelopes]}

    return app
