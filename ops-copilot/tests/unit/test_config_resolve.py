import shutil

import pytest
import yaml
from conftest import ROOT

from ops_copilot.config import Config, ConfigError


def test_resolves_queries_and_local_overrides():
    svc = Config(str(ROOT / "config"), local=True).resolved["dummy-adserver"]
    assert "[2m]" in svc.traffic_query                      # vars_override window=2m
    assert 'app="dummy-adserver"' in svc.signals["p99_latency"]["query"]
    assert svc.verify == {"warmup_s": 120, "interval_s": 60, "rounds": 10,
                          "fail_after_consecutive": 2}
    prod = Config(str(ROOT / "config"), local=False).resolved["dummy-adserver"]
    assert "[5m]" in prod.traffic_query and prod.verify["rounds"] == 15


def test_service_overrides_and_extra_signals(tmp_path):
    d = tmp_path / "c"
    shutil.copytree(ROOT / "config", d)
    p = d / "services" / "dummy-adserver.yaml"
    s = yaml.safe_load(p.read_text())
    s["overrides"] = {"p99_latency": {"max_rel_change": 0.10}}
    s["extra_signals"] = {"x": {"query": "up{${selector}}", "bad": "up",
                                "max_rel_change": 1, "min_abs_change": 1}}
    p.write_text(yaml.safe_dump(s))
    svc = Config(str(d)).resolved["dummy-adserver"]
    assert svc.signals["p99_latency"]["max_rel_change"] == 0.10
    assert svc.signals["p99_latency"]["min_abs_change"] == 0.005
    assert "x" in svc.signals


def test_undefined_variable_and_unknown_archetype_are_errors(tmp_path):
    d = tmp_path / "c"
    shutil.copytree(ROOT / "config", d)
    p = d / "services" / "dummy-adserver.yaml"
    s = yaml.safe_load(p.read_text())
    del s["vars"]["bids_metric"]
    p.write_text(yaml.safe_dump(s))
    with pytest.raises(ConfigError, match="bids_metric"):
        Config(str(d))
    s["vars"]["bids_metric"] = "x"
    s["archetype"] = "nope"
    p.write_text(yaml.safe_dump(s))
    with pytest.raises(ConfigError, match="unknown archetype"):
        Config(str(d))
