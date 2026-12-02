"""Strict schemas for the documents described in ARCHITECTURE-V2 section 3."""
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Metadata(StrictModel):
    name: str
    owner: str | None = None


class CodeSource(StrictModel):
    repo: str
    ref: str


class Verification(StrictModel):
    initialDelaySeconds: float | None = Field(default=None, ge=0)
    periodSeconds: float | None = Field(default=None, ge=0)
    rounds: int | None = Field(default=None, ge=1)
    failureThreshold: int | None = Field(default=None, ge=1)
    minCanaryRps: float | None = Field(default=None, ge=0)
    checks: list[str] | None = None


class Signal(StrictModel):
    query: str | None = None
    bad: Literal["up", "down"] | None = None
    maxRelChange: float | None = Field(default=None, ge=0)
    minAbsChange: float | None = Field(default=None, ge=0)
    severity: str | None = None


class ServiceSpec(StrictModel):
    extends: str | None = None
    match: dict[str, str] = Field(default_factory=dict)
    source: CodeSource | None = None
    vars: dict[str, str | float | int] = Field(default_factory=dict)
    signalsFile: str | None = None
    trafficSignal: str | None = None
    verification: Verification = Field(default_factory=Verification)
    signals: dict[str, Signal] = Field(default_factory=dict)


class ServiceProfile(StrictModel):
    apiVersion: Literal["ops-copilot.io/v1"]
    kind: Literal["ServiceProfile"]
    metadata: Metadata
    spec: ServiceSpec


class Archetype(StrictModel):
    apiVersion: Literal["ops-copilot.io/v1"]
    kind: Literal["Archetype"]
    metadata: Metadata
    spec: ServiceSpec


class DagThresholds(StrictModel):
    durationFactor: float | None = Field(default=None, gt=0)


class DagRuntime(StrictModel):
    stuckMinutes: float = Field(gt=0)
    slowMinutes: float = Field(gt=0)
    slowFactor: float = Field(gt=0)


class DagDefaultsSpec(StrictModel):
    verification: Verification
    thresholds: DagThresholds
    runtime: DagRuntime


class DagDefaults(StrictModel):
    apiVersion: Literal["ops-copilot.io/v1"]
    kind: Literal["DagDefaults"]
    spec: DagDefaultsSpec


class DagEntry(StrictModel):
    id: str
    owner: str | None = None
    thresholds: DagThresholds = Field(default_factory=DagThresholds)


class DagWatchSpec(StrictModel):
    dags: list[DagEntry]


class DagWatchList(StrictModel):
    apiVersion: Literal["ops-copilot.io/v1"]
    kind: Literal["DagWatchList"]
    spec: DagWatchSpec


def parse_document(content: str) -> ServiceProfile | Archetype | DagDefaults | DagWatchList:
    data = yaml.safe_load(content)
    models = {m.__name__: m for m in (ServiceProfile, Archetype, DagDefaults, DagWatchList)}
    if not isinstance(data, dict) or data.get("kind") not in models:
        raise ValueError("unknown profile kind")
    return models[data["kind"]].model_validate(data)
