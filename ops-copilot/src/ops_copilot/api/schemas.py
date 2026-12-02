"""Response models: the OpenAPI contract the dashboard generates its TypeScript types from."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel


class Health(BaseModel):
    ok: bool


class ServiceSummary(BaseModel):
    name: str
    owner: str | None
    valid: bool
    errors: list[str]
    source: str
    path: str
    ref: str
    loaded_at: datetime
    last_version: str | None
    last_track: str | None
    last_deploy_at: datetime | None
    last_run_id: str | None
    last_run_status: str | None
    open_incidents: int


class ProfileVersion(BaseModel):
    id: int
    ref: str
    content_hash: str
    valid: bool
    errors: list[str]
    loaded_at: datetime
    is_latest: bool


class RunSummary(BaseModel):
    id: str
    playbook: str
    status: str
    verdict: str | None
    started_at: datetime
    finished_at: datetime | None


class ServiceDetail(BaseModel):
    name: str
    owner: str | None
    valid: bool
    errors: list[str]
    source: str
    path: str
    ref: str
    loaded_at: datetime
    profile: dict[str, Any]
    resolved: dict[str, Any] | None
    resolve_error: str | None
    history: list[ProfileVersion]
    runs: list[RunSummary]


class Change(BaseModel):
    id: int
    kind: str
    service: str | None
    track: str | None
    version: str | None
    revision: str | None
    dag_ids: list[str]
    at: datetime
    duplicate_of: int | None
    event_id: str | None


class Run(BaseModel):
    """Same fields as the v1 API (local/scenarios/run.py reads them)."""
    id: str
    playbook: str
    service: str | None
    status: str
    verdict: str | None
    trigger_event_id: str | None
    profile_ref: dict[str, Any] | None
    profile_snapshot: dict[str, Any] | None
    evidence_seq: int
    created_at: str
    started_at: str
    finished_at: str | None
    data: dict[str, Any]


class Round(BaseModel):
    n: int
    at: str
    status: str
    results: list[dict[str, Any]]


class RunNote(BaseModel):
    id: int
    incident_id: str
    kind: str
    markdown: str
    created_at: datetime


class Feedback(BaseModel):
    rating: str
    comment: str
    created_at: datetime


class RunDetail(Run):
    rounds: list[Round]
    notes: list[RunNote]
    feedback: list[Feedback]
    pass_streak: int


class Incident(BaseModel):
    id: str
    name: str
    fingerprint: str
    severity: str
    service: str | None
    status: str
    source: str
    opened_at: str
    resolved_at: str | None


class IncidentNote(BaseModel):
    id: int
    kind: str
    run_id: str | None
    markdown: str
    created_at: datetime


class IncidentDetail(Incident):
    alert: dict[str, Any]
    notes: list[IncidentNote]


class Notification(BaseModel):
    id: str
    title: str
    severity: str
    markdown: str
    created_at: datetime
    delivered_at: datetime | None
    delivery_error: str | None


class JobCount(BaseModel):
    kind: str
    status: str
    n: int


class System(BaseModel):
    jobs: list[JobCount]
    oldest_due_job_age_s: float | None
    llm_mode: str
    llm_runs_today: int
    llm_max_runs_per_day: int
    last_profile_sync: datetime | None
    easter_eggs: bool
    # Filled once the capture service and Kafka exist (PLAN-V2 P3); null until then.
    capture: list[dict[str, Any]] | None = None
    consumer_lag: dict[str, Any] | None = None


class FeedbackIn(BaseModel):
    run_id: str
    rating: str  # "up" | "down"
    comment: str = ""
