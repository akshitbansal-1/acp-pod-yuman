import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

from ..models import CheckResult, Evidence

log = logging.getLogger(__name__)
CHECK_TIMEOUT_S = 20


@dataclass
class RunContext:
    event: Any
    service: Any            # ResolvedService | None
    connectors: dict
    run_id: str
    links: dict = field(default_factory=dict)
    store: Any = None
    ignore_alerts: frozenset = frozenset()
    _n: int = 0

    @property
    def namespace(self) -> str | None:
        """Namespace under investigation: the alert's own label, else the service's."""
        ns = getattr(self.event, "labels", {}).get("namespace")
        return ns or (self.service.match.get("namespace") if self.service else None)

    def evidence(self, kind: str, summary: str, link: str | None = None,
                 command: str | None = None) -> Evidence:
        self._n += 1
        return Evidence(id=f"ev{self._n}", kind=kind, summary=summary, link=link, command=command)


class Check(Protocol):
    name: str

    async def run(self, ctx: RunContext) -> CheckResult: ...


async def run_check(check: Check, ctx: RunContext) -> CheckResult:
    """Enforce the timeout; a timeout or exception becomes status=error, never a crash."""
    try:
        return await asyncio.wait_for(check.run(ctx), CHECK_TIMEOUT_S)
    except TimeoutError:
        return CheckResult(check=check.name, status="error",
                           summary=f"timed out after {CHECK_TIMEOUT_S}s")
    except Exception as e:
        log.exception("check %s failed", check.name)
        return CheckResult(check=check.name, status="error", summary=f"{type(e).__name__}: {e}")
