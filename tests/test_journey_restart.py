"""Static-source guard for the journey panel's "Start over" action (#1038).

Once every step is done, "Finish onboarding" disappeared with nothing to
replace it — the panel's only other action, "↻", only relaunches the Stack
coach-mark tour and never resets the checklist itself, so there was no way
back to the start.

No headless browser in CI — this asserts the source contract the way
test_chat_surface_badge.py and test_design_system_contract.py do. The
backend side (PUT /api/chat/journey accepting explicit `false`, which this
button relies on rather than needing a new endpoint) is covered by
tests/test_chat_api.py::test_put_journey_can_reset_explicit_false.
"""

from pathlib import Path

ONBOARDING_JS = Path("app/web/static/js/chat_onboarding.js")


def _js() -> str:
    return ONBOARDING_JS.read_text(encoding="utf-8")


def test_complete_state_renders_a_restart_button():
    js = _js()
    assert 'complete ? "data-journey-restart" : "data-journey-finish-all"' in js
    # The incomplete-state label reads "Skip onboarding". It was "Finish", which
    # on the panel's only button-shaped control invited the click it should have
    # discouraged — back when the action really did tick every flag without
    # doing any of the work. It no longer writes anything (see the test below),
    # but the LABEL stays: from the reader's side the intent is still "skip
    # this", and whether that is recorded as progress is ours to get right, not
    # theirs to read about. The complete-state half is unchanged.
    assert '${complete ? "Start over" : "Skip onboarding"}' in js


def test_skip_writes_no_flags_at_all():
    """Inverted, deliberately — this guard used to require the opposite.

    "Skip" wrote every milestone `true`, which made a dismissal and a completion
    the same record in `user_journey_state`. That table is the product's own
    account of what each person has done — the journey API, the rail's first
    paint and the connect page read it back — so once written, giving up and
    finishing could never be told apart, by the product or by anyone measuring
    it. The button now hides the card and leaves the record alone; the
    dismissal is a per-browser preference.
    """
    js = _js()
    handler = js.split('const finishAllBtn = el.querySelector("[data-journey-finish-all]");', 1)[1].split(
        "});\n  }", 1
    )[0]
    assert "patchJourney" not in handler, "skipping must not write milestones"
    for field in (
        "first_asked",
        "stack_setup_done",
        "explored_stack",
        "catalog_discovered",
        "use_anywhere",
        "agent_created",
    ):
        assert f"{field}: true" not in handler
    # …and it does the one thing it should.
    assert "SKIP_KEY" in handler


def test_restart_button_resets_all_six_flags_to_false():
    js = _js()
    handler = js.split('el.querySelector("[data-journey-restart]")', 1)[1].split("});\n  }", 1)[0]
    for field in (
        "first_asked",
        "stack_setup_done",
        "explored_stack",
        "catalog_discovered",
        "use_anywhere",
        "agent_created",
    ):
        assert f"{field}: false" in handler


def test_restart_also_re_arms_the_greeting():
    """#1110 — "Start over" must clear `onboarded` too, otherwise the
    "Hi, I'm Agnes 👋" greeting (gated on `journey.onboarded`) never
    replays alongside the freshly-unchecked checklist."""
    js = _js()
    handler = js.split('el.querySelector("[data-journey-restart]")', 1)[1].split("});\n  }", 1)[0]
    assert "onboarded: false" in handler


def test_restart_reuses_the_existing_patch_journey_helper():
    """No bespoke fetch call — it goes through the same optimistic
    merge-then-PUT path every other journey action uses, so the panel
    re-renders immediately without a page reload."""
    js = _js()
    handler = js.split('el.querySelector("[data-journey-restart]")', 1)[1].split("});\n  }", 1)[0]
    assert "patchJourney({" in handler


def test_restart_with_no_card_on_screen_says_when_it_will_appear():
    """The Help menu's "Start over onboarding" is present for an admin whose
    setup still holds the slot, so there is no Getting started card for the
    reset to open. The record is reset all the same (that is the request), and
    the feedback names the moment the re-armed checklist will show up, instead
    of announcing a restart with nothing on screen to prove it."""
    js = _js()
    handler = js.split("function wireRestartOnboardingMenuItem()", 1)[1].split("\n}\n", 1)[0]
    assert "restartJourney();" in handler
    assert "Getting started will appear once setup is finished" in handler
    # The plain confirmation stays for the case with a card to open.
    assert '"Onboarding restarted"' in handler
