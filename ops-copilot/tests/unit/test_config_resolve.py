import shutil

import pytest
from conftest import ROOT, seed_profile, service_config

from ops_copilot.config import ConfigError


def test_resolves_queries_and_local_overrides():
    svc = service_config(ROOT / "config", local=True).resolved["dummy-adserver"]
    assert "[2m]" in svc.traffic_query                      # vars_override window=2m
    assert 'app="dummy-adserver"' in svc.signals["p99_latency"]["query"]
    assert svc.verify == {"warmup_s": 120, "interval_s": 60, "rounds": 10,
                          "fail_after_consecutive": 2}
    prod = service_config(ROOT / "config", local=False).resolved["dummy-adserver"]
    assert "[5m]" in prod.traffic_query and prod.verify["rounds"] == 15


def test_service_overrides_and_extra_signals(tmp_path):
    d = tmp_path / "c"
    shutil.copytree(ROOT / "config", d)
    s = seed_profile()
    s["spec"]["signals"] = {
        "p99_latency": {"maxRelChange": 0.10},
        "x": {"query": "up{${selector}}", "bad": "up", "maxRelChange": 1, "minAbsChange": 1},
    }
    svc = service_config(d, profile=s).resolved["dummy-adserver"]
    assert svc.signals["p99_latency"]["max_rel_change"] == 0.10
    assert svc.signals["p99_latency"]["min_abs_change"] == 0.005
    assert "x" in svc.signals


def test_undefined_variable_and_unknown_archetype_are_errors(tmp_path):
    d = tmp_path / "c"
    shutil.copytree(ROOT / "config", d)
    s = seed_profile()
    del s["spec"]["vars"]["bids_metric"]
    with pytest.raises(ConfigError, match="bids_metric"):
        service_config(d, profile=s)
    s["spec"]["vars"]["bids_metric"] = "x"
    s["spec"]["extends"] = "nope"
    with pytest.raises(ConfigError, match="unknown archetype"):
        service_config(d, profile=s)
