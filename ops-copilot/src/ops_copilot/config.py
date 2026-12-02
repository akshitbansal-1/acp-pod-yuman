"""Config loader.

Reads central adapters, signals, archetypes and optional lab overrides.
Service profiles are loaded from their source into Postgres by ProfileSync.
A file name containing "__" maps back to a subdirectory in a flattened ConfigMap.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


class ConfigError(ValueError):
    pass


def deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _read_tree(root: Path) -> dict[str, Any]:
    files: dict[str, Any] = {}
    for p in sorted(root.rglob("*.yaml")):
        rel = p.relative_to(root).as_posix().replace("__", "/")
        files[rel] = yaml.safe_load(p.read_text()) or {}
    return files


@dataclass
class ResolvedService:
    name: str
    owner_team: str | None
    match: dict
    vars: dict
    traffic_signal: str
    min_pilot_rps: float
    signals: dict[str, dict]       # name -> {query, bad, max_rel_change, min_abs_change, severity}
    traffic_query: str
    deploy_checks: list[str]
    verify: dict


class Config:
    def __init__(self, config_dir: str, local: bool = False):
        files = _read_tree(Path(config_dir))
        self.adapters: dict = files.get("adapters.yaml", {})
        self.local: dict = files.get("local.yaml", {}) if local else {}
        self.signals = {Path(k).stem: v for k, v in files.items() if k.startswith("signals/")}
        self.archetypes = {Path(k).stem: v for k, v in files.items() if k.startswith("archetypes/")}
        self.profiles: dict = {}
        self.resolved: dict[str, ResolvedService] = {}
        self.services: dict = {}

    @property
    def ignore_alerts(self) -> set[str]:
        return set(self.adapters.get("ignore_alerts", []))

    @property
    def dag_watch(self) -> dict:
        """Thresholds of watch_dags: adapters.yaml `dag_watch`, local.yaml on top."""
        return deep_merge(self.adapters.get("dag_watch", {}), self.local.get("dag_watch", {}))

    @property
    def out_dir(self) -> Path:
        return Path(self.adapters.get("out_dir", "/ops-out"))

    @property
    def links(self) -> dict:
        return self.adapters.get("links", {})

    def _resolve(self, svc: dict) -> ResolvedService:
        from ops_copilot.profiles.resolve import resolve

        return resolve(svc, self.archetypes, self.signals, self.local)

    def resolve_service(self, labels: dict[str, str]) -> str | None:
        """Map alert labels to a service name using each service's `match` block."""
        if labels.get("service") in self.services:
            return labels["service"]
        for name, svc in self.services.items():
            m = svc.get("match", {})
            same_ns = labels.get("namespace") == m.get("namespace")
            if same_ns and labels.get("app", m.get("app")) == m.get("app"):
                return name
        return None
