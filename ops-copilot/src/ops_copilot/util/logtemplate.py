"""Collapse the variable parts of a log message so equal events share one template."""
import re
from collections import Counter

_RULES = [
    (re.compile(r'"[^"]*"|\'[^\']*\''), "<*>"),
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"),
     "<*>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "<*>"),
    (re.compile(r"\b(?=[0-9a-fA-F]*\d)[0-9a-fA-F]{8,}\b"), "<*>"),   # hex ids, need a digit
    (re.compile(r"(?<![A-Za-z_])\d+(?:\.\d+)?"), "<*>"),   # not inside words like v2
]
_PLACEHOLDERS = re.compile(r"<(?:ip|id|num|email)>")


def template(msg: str) -> str:
    msg = _PLACEHOLDERS.sub("<*>", msg)      # already-redacted tokens
    for pattern, repl in _RULES:
        msg = pattern.sub(repl, msg)
    return msg.strip()


def count_templates(msgs: list[str]) -> Counter:
    return Counter(template(m) for m in msgs)
