from dataclasses import dataclass, field
from typing import Protocol

from ..checks.base import RunContext
from ..models import CheckResult, Evidence, InvestigationReport


class InvestigationError(Exception):
    """The AI step failed (API error, refusal, budget). The deterministic note stands."""


@dataclass(frozen=True)
class Budget:
    max_tool_calls: int = 4      # lab budget (user: keep inference small); plan said 12/8/180/16000
    max_turns: int = 4
    wall_clock_s: int = 90
    max_tokens: int = 4000


@dataclass
class InvestigationContext:
    run_id: str
    trigger: str                       # the alert or the failed deploy, in words
    service: str | None
    service_summary: str
    results: list[CheckResult]
    registry: dict[str, Evidence]      # every evidence id of this run (checks + tools)
    rc: RunContext                     # hands out new evidence ids for tool results
    store: object                      # Store: recent_changes tool
    config: object                     # Config: service -> log/metric selectors
    recent_deploy_2h: bool = False     # same service deployed in the last 2 h
    diff: str = ""                     # gitops commit diff of the failed deploy, capped
    budget: Budget = field(default_factory=Budget)


class LLMClient(Protocol):
    async def investigate(self, ctx: InvestigationContext) -> InvestigationReport: ...
