"""Easter egg rules (docs/ARCHITECTURE-V2.md section 8)."""
from datetime import UTC, datetime, timedelta

import pytest

from ops_copilot.util import eggs

MONDAY_NOON = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
FRIDAY_LATE = datetime(2026, 12, 4, 17, 30, tzinfo=UTC)
NIGHT = datetime(2026, 12, 1, 3, 12, tzinfo=UTC)


@pytest.fixture(autouse=True)
def eggs_on(monkeypatch):
    monkeypatch.delenv("OPS_EASTER_EGGS", raising=False)


def test_pass_footer_is_deterministic_and_from_pool():
    line = eggs.verdict_line("run1", "pass", MONDAY_NOON, 1, False)
    assert line in eggs.PASS_FOOTERS
    assert all(eggs.verdict_line("run1", "pass", MONDAY_NOON, 1, False) == line
               for _ in range(5))
    picks = {eggs.verdict_line(f"r{i}", "pass", MONDAY_NOON, 1, False) for i in range(40)}
    assert len(picks) > 1


@pytest.mark.parametrize("streak", eggs.STREAK_MILESTONES)
def test_streak_milestones(streak):
    assert eggs.verdict_line("r", "pass", MONDAY_NOON, streak, False) == \
        eggs.STREAK_LINE.format(n=streak)


def test_friday_and_night_lines():
    assert eggs.verdict_line("r", "pass", FRIDAY_LATE, 1, False) == eggs.FRIDAY_LINE
    assert "03:12" in eggs.verdict_line("r", "pass", NIGHT, 1, False)


def test_low_traffic_warn_only():
    assert eggs.verdict_line("r", "warn", MONDAY_NOON, 0, True) == eggs.LOW_TRAFFIC_LINE
    assert eggs.verdict_line("r", "warn", MONDAY_NOON, 0, False) is None


@pytest.mark.parametrize("verdict", ["fail", "error", "superseded"])
def test_never_on_bad_news(verdict):
    for when in (MONDAY_NOON, FRIDAY_LATE, NIGHT):
        assert eggs.verdict_line("r", verdict, when, 10, True) is None


def test_quick_resolve_only_within_five_minutes():
    assert eggs.resolve_line(MONDAY_NOON, MONDAY_NOON + timedelta(minutes=4)) == \
        eggs.QUICK_RESOLVE_LINE.format(minutes=4)
    assert eggs.resolve_line(MONDAY_NOON, MONDAY_NOON + timedelta(seconds=20)) == \
        eggs.QUICK_RESOLVE_LINE.format(minutes=1)
    assert eggs.resolve_line(MONDAY_NOON, MONDAY_NOON + timedelta(minutes=6)) is None


def test_mood_thresholds():
    assert [eggs.mood(n) for n in (0, 1, 2, 3, 9)] == \
        ["calm", "busy", "busy", "concerned", "concerned"]


def test_switch_off_removes_everything(monkeypatch):
    monkeypatch.setenv("OPS_EASTER_EGGS", "0")
    assert eggs.verdict_line("r", "pass", MONDAY_NOON, 10, False) is None
    assert eggs.verdict_line("r", "warn", MONDAY_NOON, 0, True) is None
    assert eggs.resolve_line(MONDAY_NOON, MONDAY_NOON) is None
    assert eggs.startup_line("api") is None


def test_egg_strings_live_only_in_eggs_module():
    """Rule 6: no other source file holds egg text (so nothing else can leak it)."""
    import re
    from pathlib import Path
    src = Path(eggs.__file__).resolve().parents[1]
    # longest literal part of each line (between {placeholders})
    fixed = [max(re.split(r"\{\w+\}", s), key=len)[:30] for s in eggs.ALL_LINES]
    for path in src.rglob("*.py"):
        if path.name == "eggs.py":
            continue
        text = path.read_text()
        assert not [f for f in fixed if f in text], path
