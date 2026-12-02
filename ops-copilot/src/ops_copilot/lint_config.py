"""Run every resolved signal query once against Prometheus.

Fails when a query errors or returns a vector without a `track` label. An empty vector only
warns (the metric may not have data yet). Usage: python -m ops_copilot.lint_config
"""
import asyncio
import os
import sys

from .checks import CHECKS
from .config import Config
from .connectors.prometheus import PrometheusConnector


async def check_config(config: Config, prom) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    for svc in config.resolved.values():
        service_errors, service_warnings = await check_service(svc, prom)
        errors.extend(service_errors)
        warnings.extend(service_warnings)
    return errors, warnings


async def check_service(svc, prom) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    for c in svc.deploy_checks:
        if c not in CHECKS:
            errors.append(f"{svc.name}: unknown deploy check {c!r}")
    queries = {svc.traffic_signal: svc.traffic_query,
               **{n: s["query"] for n, s in svc.signals.items()}}
    for name, q in queries.items():
        try:
            vec = await prom.query(q)
        except Exception as e:
            errors.append(f"{svc.name}.{name}: query failed: {e}")
            continue
        if not vec:
            warnings.append(f"{svc.name}.{name}: returned no series (no data yet?)")
        elif any("track" not in s["metric"] for s in vec):
            errors.append(f"{svc.name}.{name}: result lacks a `track` label")
    return errors, warnings


async def main() -> int:
    from . import registry
    from .connectors.gitea import GiteaConnector
    from .profiles.models import ServiceProfile, parse_document

    config = Config(os.environ.get("OPS_CONFIG_DIR", "ops-copilot/config"), local=True)
    prom = PrometheusConnector({"url": os.environ.get("PROM_URL", "http://localhost:9090")})
    load_errors = []
    for cfg in config.adapters.get("profile_sources", []):
        connector = GiteaConnector({"url": "http://localhost:3001"}) \
            if cfg["type"] == "gitea_repo" else None
        source = registry.PROFILE_SOURCES[cfg["type"]](cfg, connector)
        try:
            for doc in await source.list_all():
                profile = parse_document(doc.content)
                if isinstance(profile, ServiceProfile):
                    config.resolved[profile.metadata.name] = config._resolve(profile)
        except Exception as exc:
            load_errors.append(f"{cfg['name']}: profile load failed ({type(exc).__name__})")
    errors, warnings = await check_config(config, prom)
    errors = load_errors + errors
    for w in warnings:
        print("WARN ", w)
    for e in errors:
        print("ERROR", e)
    print(f"{len(config.resolved)} service(s): {len(errors)} error(s), {len(warnings)} warning(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
