"""Profile schema and resolution acceptance checks, independent of a Git host."""

import pytest
import yaml
from conftest import seed_profile
from pydantic import ValidationError

from ops_copilot.config import Config, ConfigError
from ops_copilot.profiles.models import DagDefaults, DagWatchList, ServiceProfile, parse_document
from ops_copilot.profiles.resolve import resolve


def test_profile_timing_and_local_precedence(config_dir):
    config = Config(str(config_dir))
    profile = seed_profile()
    profile["spec"]["verification"] = {
        "initialDelaySeconds": 17, "periodSeconds": 23,
        "rounds": 4, "failureThreshold": 3, "minCanaryRps": 7,
    }
    svc = resolve(profile, config.archetypes, config.signals)
    assert svc.verify == {
        "warmup_s": 17, "interval_s": 23, "rounds": 4, "fail_after_consecutive": 3,
    }
    assert svc.min_pilot_rps == 7
    assert svc.deploy_checks == ["pilot_vs_master", "new_error_logs", "pod_health"]
    lab = resolve(profile, config.archetypes, config.signals, {
        "verify_override": {"warmup_s": 9}, "vars_override": {"window": "1m"},
    })
    assert lab.verify["warmup_s"] == 9
    assert lab.verify["interval_s"] == 23
    assert "[1m]" in lab.traffic_query


@pytest.mark.parametrize("location", ["document", "metadata", "spec", "verification", "signal"])
def test_unknown_fields_rejected(config_dir, location):
    profile = seed_profile()
    locations = {
        "document": profile, "metadata": profile["metadata"], "spec": profile["spec"],
        "verification": profile["spec"].setdefault("verification", {}),
        "signal": profile["spec"]["signals"]["bid_rate"],
    }
    locations[location]["unexpected"] = 1
    with pytest.raises(ValidationError, match="unexpected"):
        parse_document(yaml.safe_dump(profile))


def test_standalone_profile_and_camelcase_signal_mapping():
    profile = {
        "apiVersion": "ops-copilot.io/v1", "kind": "ServiceProfile",
        "metadata": {"name": "standalone"}, "spec": {
            "trafficSignal": "rps", "verification": {
                "initialDelaySeconds": 1, "periodSeconds": 2, "rounds": 3,
                "failureThreshold": 2, "minCanaryRps": 4, "checks": ["pilot_vs_master"],
            }, "signals": {
                "rps": {"query": "sum by (track)(up)"},
                "errors": {"query": "up", "bad": "up", "maxRelChange": 0.2,
                           "minAbsChange": 0.01},
            },
        },
    }
    svc = resolve(profile, {}, {})
    assert svc.traffic_query == "sum by (track)(up)"
    assert svc.signals == {"errors": {
        "query": "up", "bad": "up", "max_rel_change": 0.2, "min_abs_change": 0.01,
    }}
    del profile["spec"]["verification"]
    with pytest.raises(ConfigError, match="missing verification"):
        resolve(profile, {}, {})


def test_dag_documents_use_strict_nested_schemas():
    defaults = parse_document("""
apiVersion: ops-copilot.io/v1
kind: DagDefaults
spec:
  verification:
    initialDelaySeconds: 60
    periodSeconds: 120
    rounds: 10
    failureThreshold: 1
    checks: [dag_import_errors, dag_run_status, dag_duration]
  thresholds: {durationFactor: 2.0}
  runtime: {stuckMinutes: 10, slowMinutes: 10, slowFactor: 3}
""")
    assert isinstance(defaults, DagDefaults)
    watch = parse_document("""
apiVersion: ops-copilot.io/v1
kind: DagWatchList
spec:
  dags:
    - id: report_03
    - id: train_*
      owner: ml
      thresholds: {durationFactor: 3.0}
""")
    assert isinstance(watch, DagWatchList)
    assert watch.spec.dags[1].thresholds.durationFactor == 3
    data = watch.model_dump()
    data["spec"]["dags"][0]["thresholds"]["oops"] = 1
    with pytest.raises(ValidationError, match="oops"):
        DagWatchList.model_validate(data)


def test_missing_archetype_and_wrong_version(config_dir):
    profile = seed_profile()
    profile["spec"]["extends"] = "missing"
    with pytest.raises(ConfigError, match="unknown archetype"):
        resolve(profile, {}, {})
    profile["apiVersion"] = "ops-copilot.io/v2"
    with pytest.raises(ValidationError, match="apiVersion"):
        ServiceProfile.model_validate(profile)
