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


def test_the_browser_is_no_longer_the_only_writer():
    """The client-side write may stay — it is the fast path that ticks the row
    without waiting for a reload — but it must not be the ONLY one, which is
    what made the milestone surface-dependent."""
    from app.services import journey

    assert hasattr(journey, "mark_journey_by_email")


def test_mark_journey_by_email_never_raises_into_the_caller(monkeypatch):
    """It runs inside the chat persist. A bookkeeping failure there must cost an
    onboarding tick, never the message the user actually sent."""
    from app.services import journey

    def boom():
        raise RuntimeError("repo down")

    monkeypatch.setattr("src.repositories.users_repo", boom, raising=False)
    journey.mark_journey_by_email("someone@example.com", first_asked=True)  # must not raise


def test_mark_journey_by_email_is_a_no_op_without_an_email():
    from app.services import journey

    journey.mark_journey_by_email(None, first_asked=True)
    journey.mark_journey_by_email("", first_asked=True)


# --- 2. dismissing is not completing ----------------------------------------


def test_skip_writes_no_milestones():
    """The whole point. `Skip` sets a per-browser display flag and touches the
    journey record not at all, so `user_journey_state` can still tell a
    dismissal from a completion."""
    js = _js()
    handler = js.split("[data-journey-finish-all]", 1)[1].split("});", 1)[0]
    assert "patchJourney" not in handler, "skip must not write milestones"
    assert "SKIP_KEY" in handler
    assert "data-journey-skipped" in handler


def test_the_dismissal_is_a_browser_preference_with_a_pre_paint_guard():
    """Same shelf and same shape as the admin chain's own dismissal, including
    the synchronous stamp before first paint — this card sits in the rail foot,
    whose height positions every row above it, so a flash would drag the whole
    bottom zone with it."""
    rail = (ROOT / "app" / "web" / "templates" / "_app_rail.html").read_text(encoding="utf-8")
    assert 'localStorage.getItem("agnes.journey.skipped")' in rail
    assert 'setAttribute("data-journey-skipped", "1")' in rail
    css = (ROOT / "app" / "web" / "static" / "css" / "rail.css").read_text(encoding="utf-8")
    assert '[data-journey-skipped="1"] .rail-getstarted' in css


def test_start_over_clears_the_dismissal_as_well_as_the_progress():
    """One entry has to be the way back from BOTH states the card can be absent
    in — retired because it was finished, hidden because it was dismissed."""
    body = _js().split("function restartJourney() {", 1)[1].split("\n}", 1)[0]
    assert "removeItem(SKIP_KEY)" in body
    assert 'removeAttribute("data-journey-skipped")' in body


# --- 3. the steps are finishable, and independent ----------------------------


def test_the_checklist_is_three_steps():
    """Six, with "Create your first agent" last, meant most analysts read
    "5 of 6" forever — and a meter that cannot reach the end is why people want
    the card gone rather than finished."""
    from app.services.journey import JOURNEY_STEP_KEYS

    assert len(JOURNEY_STEP_KEYS) == 3
    assert "agent_created" not in JOURNEY_STEP_KEYS


def test_no_two_steps_share_a_destination():
    """The step-2/step-3 bug, closed by construction rather than by patching the
    detection: three of the old six pointed at `/library`, and arriving there set
    `explored_stack`, so opening one step silently completed another."""
    from app.services.journey import JOURNEY_STEP_KEYS

    js = _js()
    meta = js.split("const STEP_META", 1)[1]
    # A step may point somewhere else under the named-browse layout
    # (`href: NAMED ? "/a" : "/b"`); the property has to hold in BOTH layouts,
    # so both destinations are collected and each set is checked on its own.
    plain, named = {}, {}
    for key in JOURNEY_STEP_KEYS:
        block = meta.split(f"{key}: {{", 1)[1].split("},", 1)[0]
        m = re.search(r'href:\s*(?:NAMED \? "([^"]+)" : )?"([^"]+)"', block)
        assert m, f"{key} has no href"
        plain[key] = m.group(2).split("#")[0]
        named[key] = (m.group(1) or m.group(2)).split("#")[0]
    assert len(set(plain.values())) == len(plain), f"steps share a destination: {plain}"
    assert len(set(named.values())) == len(named), f"steps share a destination (named layout): {named}"


def test_retired_flags_are_still_written_just_not_counted():
    """Nothing was migrated and no history was lost — the cut is to what is
    COUNTED. That is what makes restoring a step a one-line change, and it is
    why the retired keys keep their STEP_META entries."""
    from app.services.journey import JOURNEY_STEP_KEYS

    js = _js()
    for retired in ("explored_stack", "catalog_discovered", "agent_created"):
        assert retired not in JOURNEY_STEP_KEYS
        assert f"{retired}: {{" in js, f"{retired} lost its STEP_META entry"
    # …and their server-side writers are untouched.
    assert "agent_created=True" in (ROOT / "app" / "api" / "agents_admin.py").read_text(encoding="utf-8")
