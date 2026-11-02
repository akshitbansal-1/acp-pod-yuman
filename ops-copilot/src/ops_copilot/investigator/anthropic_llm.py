import asyncio
import json
import logging
import time
from datetime import UTC, datetime
from pathlib import Path

import anthropic
from pydantic import ValidationError

from ..models import InvestigationReport
from ..util.redact import redact
from .llm import InvestigationContext, InvestigationError
from .prompts import SYSTEM, user_message
from .tools import TOOLS, ToolBox

log = logging.getLogger(__name__)
BUDGET_MSG = "Tool budget exhausted. Write the final report now."
CALL_TIMEOUT_S = 120

_STR_LIST = {"type": "array", "items": {"type": "string"}}
REPORT_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "hypotheses": {"type": "array", "items": {
            "type": "object",
            "properties": {"title": {"type": "string"},
                           "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
                           "evidence_ids": _STR_LIST},
            "required": ["title", "confidence", "evidence_ids"],
            "additionalProperties": False}},
        "next_steps": _STR_LIST,
        "unknowns": _STR_LIST},
    "required": ["summary", "hypotheses", "next_steps", "unknowns"],
    "additionalProperties": False}


class AnthropicLLM:
    """Manual tool-use loop so ops-copilot owns the budget. No `thinking`, `temperature` or
    forced `tool_choice` (claude-sonnet-5-5 rejects the last; thinking is adaptive by default)."""

    def __init__(self, model: str, effort: str, trace_dir: Path | None = None):
        self.model, self.effort, self.trace_dir = model, effort, trace_dir
        self._client = None

    async def investigate(self, ictx: InvestigationContext):
        try:
            return await self._loop(ictx)
        except InvestigationError:
            raise
        except anthropic.RateLimitError as e:
            raise InvestigationError(f"rate limited: {e}") from e
        except anthropic.APIStatusError as e:
            raise InvestigationError(f"API error {e.status_code}: {e}") from e
        except anthropic.APIConnectionError as e:
            raise InvestigationError(f"cannot reach the API: {e}") from e
        except (ValidationError, ValueError) as e:
            raise InvestigationError(f"unparseable report: {e}") from e

    def _call(self, messages: list, max_tokens: int, timeout: float):
        if self._client is None:
            self._client = anthropic.Anthropic()
        return self._client.beta.messages.create(
            model=self.model, max_tokens=max_tokens, system=SYSTEM, messages=messages,
            tools=TOOLS, timeout=timeout,
            output_config={"effort": self.effort,
                           "format": {"type": "json_schema", "schema": REPORT_SCHEMA}},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default")

    def _trace(self, run_id: str, turn: int, sent, response) -> None:
        if self.trace_dir is None:
            return
        line = json.dumps({"ts": datetime.now(UTC).isoformat(), "turn": turn, "sent": sent,
                           "response": response.model_dump(mode="json")}, default=str)
        try:
            self.trace_dir.mkdir(parents=True, exist_ok=True)
            with open(self.trace_dir / f"{run_id}.jsonl", "a") as f:
                f.write(redact(line) + "\n")
        except OSError:
            log.warning("could not write llm trace for %s", run_id)

    async def _loop(self, ictx: InvestigationContext):
        b, box = ictx.budget, ToolBox(ictx)
        messages: list = [{"role": "user", "content": user_message(ictx)}]
        sent, calls, deadline = messages[0], 0, time.monotonic() + b.wall_clock_s
        for turn in range(b.max_turns):
            left = deadline - time.monotonic()
            if left < 5:
                raise InvestigationError("wall-clock budget exhausted")
            resp = await asyncio.to_thread(self._call, messages, b.max_tokens,
                                           min(left, CALL_TIMEOUT_S))
            self._trace(ictx.run_id, turn, sent, resp)
            if resp.stop_reason == "refusal":
                raise InvestigationError("model refused the request")
            if resp.stop_reason == "end_turn":
                text = next((blk.text for blk in resp.content if blk.type == "text"), "")
                return InvestigationReport.model_validate_json(_json_object(text))
            if resp.stop_reason != "tool_use":
                raise InvestigationError(f"stopped with {resp.stop_reason}")
            uses = [blk for blk in resp.content if blk.type == "tool_use"]
            allowed = max(b.max_tool_calls - calls, 0)
            calls += min(len(uses), allowed)
            outs = await asyncio.gather(*[
                box.run(u.name, u.input) if i < allowed else _spent()
                for i, u in enumerate(uses)])
            sent = {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": u.id, "content": text, "is_error": err}
                for u, (text, err) in zip(uses, outs, strict=True)]}
            messages += [{"role": "assistant", "content": resp.content}, sent]
        raise InvestigationError("turn budget exhausted")


def _json_object(text: str) -> str:
    """The JSON object in the reply. A gateway may not enforce the output schema, so tolerate
    code fences or a sentence around it."""
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if 0 <= start < end else text


async def _spent() -> tuple[str, bool]:
    return BUDGET_MSG, True
