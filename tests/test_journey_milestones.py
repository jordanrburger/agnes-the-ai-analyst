"""The journey records what happened, and only what happened.

Three defects motivated this file, all of them the same shape — the checklist
and reality disagreeing:

1. ``first_asked`` was written ONLY by the browser, so a question asked from
   Slack, the CLI, MCP or the agent API left the card saying "Ask your first
   question" forever. It was the one milestone that broke
   ``app/services/journey.py``'s own stated rule: record it at the endpoint that
   carries out the action, which is what makes it surface-agnostic.
2. "Skip onboarding" PUT every milestone ``true``, so a dismissal and a
   completion were the same record in ``user_journey_state`` — the table every
   adoption figure is read from. Nobody could measure whether onboarding worked.
3. Three of the six steps pointed at ``/library`` and merely arriving there set
   ``explored_stack``, so following one step silently ticked another.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ONBOARDING_JS = ROOT / "app" / "web" / "static" / "js" / "chat_onboarding.js"
MANAGER_PY = ROOT / "app" / "chat" / "manager.py"


def _js() -> str:
    return ONBOARDING_JS.read_text(encoding="utf-8")


# --- 1. "a question was asked" is recorded where the question lands ----------


def test_first_asked_is_marked_server_side_at_the_persist():
    """Both user-message persists mark it — the direct-owner path and the
    forwarded one. Both, or a role-split deployment records the step only when
    the session happens to be hosted in the process the message arrived at."""
    src = MANAGER_PY.read_text(encoding="utf-8")
    assert "from app.services.journey import mark_journey_by_email" in src
    calls = re.findall(r"mark_journey_by_email\([^)]*first_asked=True\)", src)
    assert len(calls) == 2, f"expected both persist paths to mark it, found {len(calls)}"


def test_mark_journey_by_email_never_raises_into_the_caller(monkeypatch):
    """It runs inside the chat persist. A bookkeeping failure there must cost an
    onboarding tick, never the message the user actually sent."""
    from app.services import journey

    lookups = []

    def boom():
        lookups.append("users_repo")
        raise RuntimeError("repo down")

    monkeypatch.setattr("src.repositories.users_repo", boom, raising=False)
    journey.mark_journey_by_email("someone@example.com", first_asked=True)
    assert lookups == ["users_repo"]


def test_mark_journey_by_email_is_a_no_op_without_an_email(monkeypatch):
    from app.services import journey

    lookups = []
    monkeypatch.setattr("src.repositories.users_repo", lambda: lookups.append("users_repo"), raising=False)
    journey.mark_journey_by_email(None, first_asked=True)
    journey.mark_journey_by_email("", first_asked=True)
    assert lookups == []


# --- 2. dismissing is not completing ----------------------------------------


# --- 3. the steps are finishable, and independent ----------------------------


def test_the_checklist_is_three_steps():
    """Six, with "Create your first agent" last, meant most analysts read
    "5 of 6" forever — and a meter that cannot reach the end is why people want
    the card gone rather than finished."""
    from app.services.journey import JOURNEY_STEP_KEYS

    assert len(JOURNEY_STEP_KEYS) == 3
    assert "agent_created" not in JOURNEY_STEP_KEYS
