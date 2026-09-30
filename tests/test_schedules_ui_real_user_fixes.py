"""UI bugs found by walking the Schedules tab as a person would (2026-09-29).

Source-level pins, in the style of test_agents_schedules_panel.py: each names
the bug it guards so a regression reads as the bug, not as a string diff.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLBAR = (ROOT / "app/web/static/js/filter_toolbar.js").read_text(encoding="utf-8")
SCHED_JS = (ROOT / "app/web/static/js/agent_schedules.js").read_text(encoding="utf-8")
SCHED_CSS = (ROOT / "app/web/static/css/agent_schedules.css").read_text(encoding="utf-8")
SCHED_TPL = (ROOT / "app/web/templates/agents_schedules.html").read_text(encoding="utf-8")


class TestFilterSubmenus:
    def test_a_mouse_click_on_a_hover_opened_category_keeps_it_open(self):
        """Hover opened the submenu and the click that followed toggled it shut
        under the cursor — the "jumping" dropdown."""
        click = TOOLBAR[TOOLBAR.index("on(btn, 'click', function (e) {") :]
        click = click[: click.index("var willOpen")]
        assert "e.detail > 0 && byMouse && pop && !pop.hidden" in click
        assert "e.pointerType === 'mouse'" in click, "touch must still fold an open category"

    def test_only_keyboard_focus_holds_a_category_open(self):
        """A mouse click focuses the category button; treating that as keyboard
        focus left the submenu open after the pointer moved away."""
        close = TOOLBAR[TOOLBAR.index("function scheduleClose(cat)") :]
        close = close[: close.index("}, 140);")]
        assert "isKeyboardFocus(a)" in close
        assert "if (cat.contains(document.activeElement)) return;" not in close
        assert ":focus-visible" in TOOLBAR


class TestRunHistoryRows:
    def test_the_message_wraps_instead_of_running_under_the_actions(self):
        rule = re.search(r"\.act-run-sum \{([^}]*)\}", SCHED_CSS)
        assert rule and "white-space: normal" in rule.group(1)

    def test_on_a_phone_the_actions_get_their_own_line_and_stay_on_screen(self):
        phone = SCHED_CSS[SCHED_CSS.index("@media (max-width: 720px) {\n    .act-run {") :]
        phone = phone[: phone.index("\n}\n")]
        assert ".act-run-tail {" in phone and "grid-column: 1 / -1;" in phone
        assert "position: sticky;" in phone and "100cqw" in phone and "--dtw-fade-right" in phone

    def test_a_cleared_run_offers_no_try_again(self):
        """"Try again" beside "Cleared by a later run" offered to redo what had
        already worked."""
        assert '} else if (run.asks_owner && fix && fix.kind !== "conversation"' in SCHED_JS

    def test_the_history_button_is_the_verb_alone(self):
        assert 'again.textContent = fix.label.split(" — ")[0];' in SCHED_JS


def test_the_running_filter_names_queued_too():
    """"Running" matched a row whose badge read Queued."""
    assert "('running', 'Running or queued', _st_running | length)" in SCHED_TPL
    assert "['running', 'queued']" in SCHED_TPL


class TestEveryNextStepLeadsSomewhere:
    def test_newest_problem_first(self):
        assert "sort(attribute='attention_summary.last_at', reverse=True)" in SCHED_TPL

    def test_edit_the_prompt_focuses_the_prompt_and_shows_the_question(self):
        page = (ROOT / "app/web/templates/agents.html").read_text(encoding="utf-8")
        assert "params.get('focus')" in page and "params.delete('focus')" in page
        assert "focusScheduleForm(field)" in page and "field === 'prompt'" in page
        asked = page[page.index("function askedHtml(editing)") :]
        asked = asked[: asked.index("\n  }\n")]
        assert "last.status !== 'needs_input'" in asked and "last.acknowledged_at" in asked

    def test_a_named_section_is_brought_back_into_view_after_late_sections_draw(self):
        page = (ROOT / "app/web/templates/agents.html").read_text(encoding="utf-8")
        assert "[600, 1500].forEach(function (ms) { setTimeout(function () { bring(false); }, ms); });" in page
        assert "if (moved) return;" in page, "never pull the page away from a reader who scrolled"


class TestTheRefusedToolAndTheChat:
    def test_the_builder_opens_the_approvals_list_on_the_refused_tool(self):
        page = (ROOT / "app/web/templates/agents.html").read_text(encoding="utf-8")
        assert "params.get('tool')" in page and "params.delete('tool')" in page
        assert "focusTool: opts && opts.tool" in page
        aut = (ROOT / "app/web/static/js/agents_autonomy.js").read_text(encoding="utf-8")
        focus = aut[aut.index("function applyFocusTool()") :]
        focus = focus[: focus.index("\n  }\n")]
        assert "split('__').pop()" in focus, "the engine's prefixed name must match the list's bare label"
        assert "S.appr.focusMissing = want" in focus, "a tool not in the list is said, not an empty search"
        assert "isn’t in this list" in aut

    def test_a_scheduled_conversation_invites_a_reply(self):
        chat = (ROOT / "app/web/static/js/chat.js").read_text(encoding="utf-8")
        sync = chat[chat.index("function _syncComposerForRun(meta)") :]
        sync = sync[: sync.index("\n}\n")]
        assert "meta.unattended" in sync and "Reply to ${meta.agent_name}…" in sync
        assert "runPlaceholderSaved" in sync, "every other chat gets its own placeholder back"
        assert "_syncComposerForRun(meta);" in chat and "_syncComposerForRun(null);" in chat


class TestWhichSaveSavesWhat:
    def test_the_disabled_header_save_says_why(self):
        """After Save approvals the header Save stays disabled (nothing of its
        own is dirty); without a word that read as "your change was lost"."""
        page = (ROOT / "app/web/templates/agents.html").read_text(encoding="utf-8")
        assert "Schedules, Unattended approvals, Credentials and Execution save with their own buttons." in page

    def test_the_approval_note_confirms_once_saved(self):
        aut = (ROOT / "app/web/static/js/agents_autonomy.js").read_text(encoding="utf-8")
        assert "(p.data.approvals || []).indexOf(fi && fi.key) >= 0" in aut
        assert "can now run without asking in unattended runs" in aut


def test_saving_a_schedule_keeps_how_its_runs_went():
    """A PATCH answers without `last_run`; replacing the row with it made a
    schedule that had run say "Hasn't run yet" until the next reload."""
    page = (ROOT / "app/web/templates/agents.html").read_text(encoding="utf-8")
    assert "function withOutcome(updated, prev)" in page
    assert page.count("return s.id === id ? withOutcome(updated, s) : s;") == 2
    assert "return s.id === id ? updated : s;" not in page


def test_a_run_that_asks_settles_the_follow_loops():
    """`needs_input` is a settled state: polling it as Running for ten minutes
    hid the question (Devin Review on #3066)."""
    js = (ROOT / "app/web/static/js/agent_schedules.js").read_text(encoding="utf-8")
    assert "needs_input: 1" in js[js.index("var TERMINAL = {") :][:200]
    page = (ROOT / "app/web/templates/agents.html").read_text(encoding="utf-8")
    assert "['succeeded', 'failed', 'needs_attention', 'needs_input', 'cancelled', 'expired']" in page


def test_a_scheduled_chat_opened_from_a_link_still_invites_a_reply():
    """A deep link restores before the list loads; the resync applies the
    reply placeholder once the row arrives (Devin Review on #3066)."""
    chat = (ROOT / "app/web/static/js/chat.js").read_text(encoding="utf-8")
    body = chat[chat.index("function _resyncOpenSessionMeta()") :]
    body = body[: body.index("\n}\n")]
    assert "if (_sessionHasTurns) _syncComposerForRun(meta);" in body


def test_a_whole_schedule_dismiss_clears_the_row():
    js = (ROOT / "app/web/static/js/agent_schedules.js").read_text(encoding="utf-8")
    settle = js[js.index("function settleRowDismissed(row)") :]
    settle = settle[: settle.index("\n  }\n")]
    assert "row.dataset.attentionCount = String(askingIds(row).length);" in settle


class TestDevinRound3:
    def test_a_listing_s_fix_is_built_from_the_full_run(self):
        """`_run` narrows the wire shape but builds `fix` from the row it was
        given, so the builder link keeps its agent and refused tool."""
        from app.services.agent_activity import _run

        out = _run({"id": "r1", "status": "needs_attention", "agent_id": "a1", "attention_tool": "write_file",
                    "trigger_kind": "schedule", "acknowledged_at": None})
        assert out["fix"]["href"] == "/agents?open=a1&section=approvals&tool=write_file"
        assert "attention_tool" not in out and "agent_id" not in out

    def test_local_time_is_converted_for_the_next_run_date(self):
        import os
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            import pytest

            pytest.skip("node is not installed")
        js = ROOT / "app/web/static/js/components/cadence_time.js"
        script = (
            "global.window={}; require(%r);"
            "console.log(window.cadenceLocal('Mondays at 06:00 UTC','2027-03-22T06:00:00Z'));"
            "console.log(window.cadenceLocal('Mondays at 06:00 UTC','2027-03-29T06:00:00Z'));"
        ) % str(js)
        out = subprocess.run([node, "-e", script], capture_output=True, text=True,
                             env={**os.environ, "TZ": "Europe/Prague"}, check=True).stdout.splitlines()
        assert "07:00" in out[0], out  # before the spring change: UTC+1
        assert "08:00" in out[1], out  # after it: UTC+2
        # A clock-change day where the next run is at offset zero but an
        # earlier slot is not (Europe/London, 2027-10-31): the local times stay.
        london = (
            "global.window={}; require(%r);"
            "console.log(window.cadenceLocal('Every day at 00:30 and 02:30 UTC','2027-10-31T02:30:00Z'));"
        ) % str(js)
        both = subprocess.run([node, "-e", london], capture_output=True, text=True,
                              env={**os.environ, "TZ": "Europe/London"}, check=True).stdout.strip()
        assert "01:30" in both and "your time" in both, both

    def test_the_builder_offers_run_now_only_where_runs_are_recorded(self):
        page = (ROOT / "app/web/templates/agents.html").read_text(encoding="utf-8")
        assert "schedRunsAvailable = d.runs_available !== false;" in page
        assert """(schedRunsAvailable ? '<button type="button" class="ag-edit" data-ag-sch-run=""" in page
