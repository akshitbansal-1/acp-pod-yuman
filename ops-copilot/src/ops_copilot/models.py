import hashlib
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel


class DeployEvent(BaseModel):
    kind: Literal["deploy"] = "deploy"
    source: str
    service: str
    track: Literal["master", "pilot"]
    version: str
    revision: str | None = None
    started_at: datetime
    raw: dict[str, Any] = {}


class AlertEvent(BaseModel):
    kind: Literal["alert"] = "alert"
    source: str
    status: Literal["firing", "resolved"]
    name: str
    severity: Literal["critical", "warning", "info"] = "warning"
    service: str | None = None
    labels: dict[str, str] = {}
    annotations: dict[str, str] = {}
    fingerprint: str
    starts_at: datetime
    raw: dict[str, Any] = {}


class TickEvent(BaseModel):
    kind: Literal["tick"] = "tick"
    at: datetime


Event = DeployEvent | AlertEvent | TickEvent


class Evidence(BaseModel):
    id: str
    kind: Literal["promql", "logs", "k8s", "change", "airflow", "alert", "diff"]
    summary: str
    link: str | None = None
    command: str | None = None


class CheckResult(BaseModel):
    check: str
    status: Literal["pass", "warn", "fail", "skip", "error"]
    summary: str
    evidence: list[Evidence] = []
    data: dict[str, Any] = {}


class Hypothesis(BaseModel):
    title: str
    confidence: Literal["low", "medium", "high"]
    evidence_ids: list[str]          # must reference Evidence.id values from this run


class InvestigationReport(BaseModel):
    summary: str                     # 1-3 sentences
    hypotheses: list[Hypothesis]
    next_steps: list[str] = []
    unknowns: list[str] = []


def deterministic_id(natural_key: str) -> str:
    return hashlib.sha256(natural_key.encode()).hexdigest()[:32]


class Envelope(BaseModel):
    specversion: Literal["1.0"] = "1.0"
    id: str
    source: str
    type: str
    subject: str
    time: datetime
    datacontenttype: Literal["application/json"] = "application/json"
    data: dict[str, Any]

    def to_kafka(self) -> bytes:
        return self.model_dump_json().encode()

    @classmethod
    def from_kafka(cls, value: bytes) -> "Envelope":
        return cls.model_validate_json(value)
