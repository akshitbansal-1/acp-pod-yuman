import logging
from dataclasses import dataclass, field
from typing import Any

from . import registry
from .config import Config
from .investigator.anthropic_llm import AnthropicLLM
from .investigator.fake_llm import FakeLLM
from .settings import Settings
from .store import Store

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


def build_context(settings: Settings) -> AppContext:
    config = Config(settings.config_dir, local=settings.local)
    ctx = AppContext(settings=settings, config=config, store=Store(settings.db_path))
    adapters = config.adapters
    for name, cfg in adapters.get("connectors", {}).items():
        if name in registry.CONNECTORS:
            ctx.connectors[name] = registry.CONNECTORS[name](cfg)
        else:
            log.warning("connector %s not implemented yet; skipped", name)
    ip, nt = adapters["incident_platform"], adapters["notifier"]
    ctx.incidents = registry.INCIDENT_PLATFORMS[ip["type"]](ip)
    ctx.notifier = registry.NOTIFIERS[nt["type"]](nt)
    for s in adapters.get("sources", []):
        ctx.sources[s["name"]] = registry.SOURCES[s["type"]](s, ctx)
    ctx.llm = _build_llm(settings, config)
    return ctx


def _build_llm(settings: Settings, config: Config):
    if settings.llm_mode == "fake":
        return FakeLLM()
    if settings.llm_mode == "anthropic":
        return AnthropicLLM(settings.llm_model, settings.llm_effort,
                            config.out_dir / "llm-traces")
    if settings.llm_mode != "off":
        raise ValueError(f"OPS_LLM_MODE must be anthropic, fake or off, got {settings.llm_mode!r}")
    return None
