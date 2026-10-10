"""Config loader.

Reads <config_dir>/adapters.yaml, signals/, archetypes/, services/ and (when local)
local.yaml merged last. A file whose name contains "__" is treated as living in a
subdirectory ("services__x.yaml" -> services/x.yaml), because a Kubernetes ConfigMap
cannot hold nested paths.
"""
from pathlib import Path
from typing import Any

import yaml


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


class Config:
    def __init__(self, config_dir: str, local: bool = False):
        files = _read_tree(Path(config_dir))
        self.adapters: dict = files.get("adapters.yaml", {})
        self.local: dict = files.get("local.yaml", {}) if local else {}
        self.signals = {Path(k).stem: v for k, v in files.items() if k.startswith("signals/")}
        self.archetypes = {Path(k).stem: v for k, v in files.items() if k.startswith("archetypes/")}
        self.services = {v["name"]: v for k, v in files.items() if k.startswith("services/")}

    @property
    def ignore_alerts(self) -> set[str]:
        return set(self.adapters.get("ignore_alerts", []))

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
