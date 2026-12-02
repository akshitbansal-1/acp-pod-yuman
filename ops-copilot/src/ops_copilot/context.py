import logging
from dataclasses import dataclass, field
from typing import Any

from . import registry
from .config import Config
from .db.incidents import IncidentStore
from .db.jobs import Jobs
from .db.notifications import NotificationStore
from .db.pool import open_pool
from .db.store import Store
from .investigator.anthropic_llm import AnthropicLLM
from .investigator.fake_llm import FakeLLM
from .profiles.sync import ProfileSync
from .settings import Settings
from .worker.app import configure_worker

log = logging.getLogger(__name__)


@dataclass
class AppContext:
    settings: Settings
    config: Config
    store: Store
    connectors: dict[str, Any] = field(default_factory=dict)
    sources: dict[str, Any] = field(default_factory=dict)
    incidents: Any = None
    notifier: Any = None
    queue: Any = None
    deploy_verify: Any = None
    triage: Any = None
    watch_dags: Any = None
    llm: Any = None
    jobs: Any = None
    runner: Any = None
    profiles: Any = None


async def build_context(settings: Settings) -> AppContext:
    config = Config(settings.config_dir, local=settings.local)
    pool = await open_pool(settings.database_url)
    try:
        ctx = AppContext(settings=settings, config=config, store=Store(pool))
        adapters = config.adapters
        for name, cfg in adapters.get("connectors", {}).items():
            if name in registry.CONNECTORS:
                ctx.connectors[name] = registry.CONNECTORS[name](cfg)
            else:
                log.warning("connector %s not implemented yet; skipped", name)
        ip, nt = adapters["incident_platform"], adapters["notifier"]
        ctx.incidents = IncidentStore(ctx.store, registry.INCIDENT_PLATFORMS[ip["type"]](ip))
        ctx.notifier = NotificationStore(ctx.store, registry.NOTIFIERS[nt["type"]](nt))
        ctx.jobs = Jobs(ctx.store)
        for s in adapters.get("sources", []):
            ctx.sources[s["name"]] = registry.SOURCES[s["type"]](s, ctx)
        profile_sources = {}
        for cfg in adapters.get("profile_sources", []):
            connector = ctx.connectors.get(cfg["type"].removesuffix("_repo"))
            profile_sources[cfg["name"]] = registry.PROFILE_SOURCES[cfg["type"]](cfg, connector)
        if profile_sources:
            ctx.profiles = ProfileSync(ctx, profile_sources)
            await ctx.profiles.sync_once()
        ctx.llm = _build_llm(settings, config)
        configure_worker(ctx)
        return ctx
    except BaseException:
        await pool.close()
        raise


def _build_llm(settings: Settings, config: Config):
    if settings.llm_mode == "fake":
        return FakeLLM()
    if settings.llm_mode == "anthropic":
        return AnthropicLLM(settings.llm_model, settings.llm_effort,
                            config.out_dir / "llm-traces")
    if settings.llm_mode != "off":
        raise ValueError(f"OPS_LLM_MODE must be anthropic, fake or off, got {settings.llm_mode!r}")
    return None
