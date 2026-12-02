"""Resolve archetype, service profile and lab overrides into the existing check contract."""
from string import Template

from ops_copilot.config import ConfigError, ResolvedService, deep_merge
from ops_copilot.profiles.models import Archetype, ServiceProfile

FIELD_NAMES = {
    "initialDelaySeconds": "warmup_s",
    "periodSeconds": "interval_s",
    "failureThreshold": "fail_after_consecutive",
    "minCanaryRps": "min_pilot_rps",
    "maxRelChange": "max_rel_change",
    "minAbsChange": "min_abs_change",
}


def resolve(profile: ServiceProfile | dict, archetypes: dict, libraries: dict,
            local: dict | None = None) -> ResolvedService:
    profile = ServiceProfile.model_validate(profile)
    name, spec = profile.metadata.name, profile.spec
    base = {}
    if spec.extends:
        if spec.extends not in archetypes:
            raise ConfigError(f"service {name}: unknown archetype {spec.extends!r}")
        base = Archetype.model_validate(archetypes[spec.extends]).spec.model_dump(
            exclude_unset=True, exclude_none=True)
    merged = deep_merge(base, spec.model_dump(exclude_unset=True, exclude_none=True))
    local = local or {}
    variables = {**merged.get("vars", {}), **local.get("vars_override", {})}
    verification = merged.get("verification", {})
    verify = {FIELD_NAMES.get(k, k): v for k, v in verification.items()
              if k not in ("checks", "minCanaryRps")}
    verify.update(local.get("verify_override", {}))
    required = ("warmup_s", "interval_s", "rounds", "fail_after_consecutive")
    missing = [k for k in required if k not in verify]
    if missing:
        raise ConfigError(f"service {name}: missing verification settings {', '.join(missing)}")
    if not verification.get("checks"):
        raise ConfigError(f"service {name}: missing verification checks")
    library_name = merged.get("signalsFile")
    if library_name and library_name not in libraries:
        raise ConfigError(f"service {name}: unknown signalsFile {library_name!r}")
    library = libraries.get(library_name, {})
    overrides = merged.get("signals", {})

    def render(signal: str) -> dict:
        definition = {**library.get(signal, {}),
                      **{FIELD_NAMES.get(k, k): v for k, v in overrides.get(signal, {}).items()}}
        if not definition.get("query"):
            raise ConfigError(f"service {name}: unknown signal {signal!r} (missing query)")
        try:
            definition["query"] = Template(definition["query"]).substitute(variables).strip()
        except KeyError as e:
            raise ConfigError(f"service {name}: signal {signal}: undefined variable {e}") from e
        return definition

    traffic = merged.get("trafficSignal")
    if not traffic:
        raise ConfigError(f"service {name}: missing trafficSignal")
    return ResolvedService(
        name=name, owner_team=profile.metadata.owner, match=merged.get("match", {}),
        vars=variables, traffic_signal=traffic, min_pilot_rps=verification.get("minCanaryRps", 5),
        signals={n: render(n) for n in overrides if n != traffic},
        traffic_query=render(traffic)["query"], deploy_checks=verification["checks"], verify=verify)
