"""What the `/agents` builder's Boundaries section says about the limits a turn runs within.

Written from a real report: a builder refused a turn with "This agent has used
its budget for the month" while this section read "Monthly tokens: No cap",
under a heading that said an admin managed it. The limit that had actually
fired was the per-person DAILY spend cap (`chat.daily_anthropic_spend_usd`),
which the section never mentioned — and an admin cannot change an agent's
model or monthly cap at all (those are the owner's, through the API).

These run the shipped `AgentBoundaries` under node rather than restating its
rules in Python, so a copy change that breaks what the reader is told fails
here.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

BOUNDARIES_JS = (
    Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "components" / "agent_boundaries.js"
)


def _call(fn: str, *args) -> object:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        "global.window = {};\n"
        + BOUNDARIES_JS.read_text(encoding="utf-8")
        + f"\nprocess.stdout.write(JSON.stringify(window.AgentBoundaries.{fn}("
        + ", ".join(json.dumps(a) for a in args)
        + ")));\n"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(out.stdout)


AGENT = {"model": None, "token_budget_monthly": None}

#: The page-load moment and "now" on the same UTC day, as epoch ms for `nowMs`.
AS_OF = "2026-09-29T10:00:00+00:00"
NOW = 1790683200000  # 2026-09-29T12:00:00Z
NEXT_DAY = NOW + 24 * 3600 * 1000


def _limits(cap, spent, reached):
    return {"daily_cap_usd": cap, "spent_today_usd": spent, "limit_reached": reached, "as_of": AS_OF}


def test_the_daily_limit_is_shown_with_what_the_viewer_has_used():
    body = _call("body", AGENT, _limits(7.5, 3.2, False), NOW)
    assert "Your daily AI spend" in body
    assert "$3.20 of $7.50 used today" in body
    assert "as of when you opened this page" in body
    assert _call("summary", AGENT, _limits(7.5, 3.2, False), NOW) == "$3.20 of $7.50 today"


def test_a_used_up_limit_says_so_and_when_it_comes_back():
    """The state the report was written from: the reader must learn it is the
    DAILY limit and that it resets tonight, not wait for next month."""
    limits = _limits(7.5, 7.5, True)
    body = _call("body", AGENT, limits, NOW)
    assert "Used up — resets at midnight UTC" in body
    assert _call("summary", AGENT, limits, NOW) == "Daily limit reached"


def test_cents_that_round_up_to_the_cap_are_not_used_up():
    """Only the server's unrounded verdict says "used up": $7.496 shows as
    $7.50 while the gate still admits a turn (Devin review on #3048)."""
    limits = _limits(7.5, 7.5, False)
    assert "$7.50 of $7.50 used today" in _call("body", AGENT, limits, NOW)
    assert _call("summary", AGENT, limits, NOW) == "$7.50 of $7.50 today"


def test_yesterdays_figure_is_dropped_after_midnight_utc():
    """A tab left open past midnight UTC: the counter has cleared, so neither
    yesterday's amount nor yesterday's "used up" is shown."""
    for limits in (_limits(7.5, 3.2, False), _limits(7.5, 7.5, True)):
        body = _call("body", AGENT, limits, NEXT_DAY)
        assert "$7.50 a day" in body
        assert "used today" not in body and "Used up" not in body
        assert _call("summary", AGENT, limits, NEXT_DAY) == "$7.50 a day"


def test_the_limit_is_named_as_the_admins_and_per_person():
    body = _call("body", AGENT, _limits(7.5, 0, False), NOW)
    assert "own daily AI spend limit of $7.50, set by your admin" in body


def test_an_unreadable_spend_still_names_the_limit():
    limits = {"daily_cap_usd": 7.5, "spent_today_usd": None, "limit_reached": None, "as_of": None}
    body = _call("body", AGENT, limits, NOW)
    assert "$7.50 a day" in body
    assert "as of when you opened" not in body
    assert _call("summary", AGENT, limits, NOW) == "$7.50 a day"


def test_a_disabled_daily_limit_reads_as_none():
    limits = {"daily_cap_usd": 0, "spent_today_usd": None, "limit_reached": False, "as_of": None}
    body = _call("body", AGENT, limits)
    assert "No daily limit" in body
    assert "set by your admin" not in body
    # Not "No caps": the gate still enforces the per-conversation token
    # budget and the hourly message rate (Devin review on #3048).
    assert _call("summary", AGENT, limits) == "No daily or monthly cap"


def test_no_chat_config_leaves_the_daily_row_out():
    body = _call("body", AGENT, None)
    assert "daily AI spend" not in body
    assert "Monthly tokens" in body
    assert _call("summary", AGENT, None) == "No monthly cap", "the daily cap is unknown, so it is not claimed"


def test_the_monthly_cap_is_this_agents_own_and_readable():
    agent = {"model": "claude-sonnet-5", "token_budget_monthly": 2000000}
    body = _call("body", agent, None)
    assert "2,000,000" in body
    assert _call("summary", agent, None) == "2,000,000 tokens a month"
    assert "No cap" in _call("body", AGENT, None)


def test_the_header_does_not_hand_the_agents_own_settings_to_the_admin():
    """An admin cannot change a person's agent model or monthly cap; saying
    "Guardrails managed by your workspace admin" sent people to ask one."""
    sub = _call("sub")
    assert "admin" in sub  # the daily limit IS the admin's …
    assert "this agent’s own settings" in sub  # … the model and monthly cap are not
    assert _call("note") != "set by admin"


def test_the_model_name_is_escaped():
    body = _call("body", {"model": "<img src=x onerror=alert(1)>", "token_budget_monthly": None}, None)
    assert "<img" not in body
    assert "&lt;img" in body
