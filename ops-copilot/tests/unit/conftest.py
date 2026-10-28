import json
import shutil
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
PAYLOADS = ROOT / "tests" / "fixtures" / "payloads"


def payload(rel: str) -> bytes:
    return (PAYLOADS / rel).read_bytes()


@pytest.fixture
def config_dir(tmp_path):
    """Copy of the real config with sink dirs redirected into tmp_path."""
    d = tmp_path / "config"
    shutil.copytree(ROOT / "config", d)
    a = yaml.safe_load((d / "adapters.yaml").read_text())
    a["incident_platform"]["dir"] = str(tmp_path / "out" / "incidents")
    a["notifier"]["dir"] = str(tmp_path / "out" / "notifications")
    a["out_dir"] = str(tmp_path / "out")
    a["connectors"] = {}
    (d / "adapters.yaml").write_text(yaml.safe_dump(a))
    return d


@pytest.fixture
def out_dir(tmp_path):
    return tmp_path / "out"


def read_jsonl(p: Path) -> list[dict]:
    return [json.loads(line) for line in p.read_text().splitlines()]
