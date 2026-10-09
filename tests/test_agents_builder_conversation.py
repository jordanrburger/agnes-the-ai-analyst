"""The builder's left pane writes the right pane — and never replaces it.

The two-pane builder makes a conversation the primary way an agent gets
configured. That is only safe if the configuration stays the source of truth:
the panel is always hand-editable, nothing the assistant says can navigate
around the owner's own controls, and no edit — typed or spoken — reaches the
server until the owner presses Save.

These are markup-level contracts on ``agents.html`` (the page is a single
inline script, as the rest of this page's suites already assume). The
server-side half — what a turn is allowed to write — is
``tests/test_agent_builder_turns.py``.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "agents.html"
BUILDER_CSS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "css" / "builder.css"
SHELL_JS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "components" / "builder_shell.js"


@pytest.fixture(scope="module")
def markup() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def builder_css() -> str:
    """The builder shell's rules, extracted out of the page's inline <style>
    so a second builder can load the same sheet. Assertions about LAYOUT read
    this; assertions about behaviour still read the page's script."""
    return BUILDER_CSS.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def shell_js() -> str:
    """The builder shell's markup, extracted so a second builder page renders
    the same thing. Assertions about what the SHELL emits read this; the
    page's own script is still `markup`."""
    return SHELL_JS.read_text(encoding="utf-8")


class TestTheConversationWritesTheConfiguration:
    def test_a_turn_posts_to_the_builder_endpoint_with_the_pickers_candidates(self, markup):
        fn = re.search(r"(  function sendOneShotTurn\(text, file\) \{.*?\n  \})\n", markup, re.DOTALL)
        assert fn, "sendOneShotTurn not found"
        node = shutil.which("node")
        if not node:
            pytest.skip("node not available")
        script = (
            r"""
var conv = [], convBusy = false, convErr = null, convDraft = '', EDITABLE = [];
var calls = [];
function current() { return { id: 'a/1' }; }
function visibleText(text) { return text; }
function deepCopy(v) { return v; }
function renderConvPane() {}
function agentPayload() { return { name: 'x' }; }
function pluginCandidates() { return ['p1', 'p2']; }
var BuilderShell = { turn: function (o) { calls.push(o); return new Promise(function () {}); } };
"""
            + fn.group(1)
            + r"""
sendOneShotTurn('hello', null);
console.log(JSON.stringify(calls));
"""
        )
        out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
        assert out.returncode == 0, out.stderr
        (call,) = json.loads(out.stdout.strip().splitlines()[-1])
        assert call["url"] == "/api/agents/a%2F1/builder/turn"
        assert call["body"]["plugin_candidates"] == ["p1", "p2"]
        assert call["body"]["apply"] is False
        assert call["body"]["history"] == []

    def test_a_turn_does_not_write_to_the_server(self, markup):
        """Editing is explicit: a turn returns its patch and the page merges it
        into the unsaved working copy, so "leave without saving" really does
        discard what the conversation said. Were the turn to apply, the
        conversation would be a back door around Save.

        This replaces an earlier contract ("re-render from the server's row,
        never the patch"), which existed so the panel could never show a scope
        the agent did not have. That guarantee is not lost, only moved: an
        unsaved patch grants nothing, and Save re-derives the enforced scope
        server-side — see test_saving_reflects_the_servers_row.
        """
        # `sendBuilderTurn` is the transport switch now; the one-shot body it
        # falls back to is `sendOneShotTurn`, and the engine transport is
        # pinned not to write by tests/test_agent_builder_engine_transport.py.
        block = re.search(r"function sendOneShotTurn\(text, file\) \{(.*?)\n  \}\n", markup, re.DOTALL)
        assert block, "sendOneShotTurn not found"
        body = block.group(1)
        assert "apply: false" in body, "the turn is writing to the server again"
        assert "config: agentPayload(a)" in body, (
            "the turn is not given the unsaved working copy, so it reasons "
            "about the last-saved configuration instead of the one on screen"
        )
        # The merge — and the dirty mark it sets — lives in `mergePatch`, shared
        # by both transports so they cannot disagree about whose field is whose.
        assert "mergePatch(" in body, "the one-shot turn no longer merges its patch through mergePatch"
        merge = re.search(r"function mergePatch\(a, patch, sent\) \{(.*?)\n  \}\n", markup, re.DOTALL)
        assert merge, "mergePatch not found"
        assert "touch();" in merge.group(1), "a conversation edit does not mark the agent dirty"

    def test_saving_reflects_the_servers_row(self, markup):
        """Save is the only writer, and what comes back is what the agent
        actually is — including the slug a rename re-derives server-side."""
        block = re.search(r"function saveAgent\(\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert block, "saveAgent not found"
        body = block.group(1)
        # PUT, not PATCH: the save re-pointed to `/api/v1/agents/{id}` when
        # this page's own `/api/agents` CRUD was deleted (Task C1.2).
        assert "method: 'PUT'" in body
        assert "/api/v1/agents/" in body
        assert "if (updated && updated.slug) a.slug = updated.slug;" in body
        # The baseline resets to what the request SENT, so an edit typed
        # during the PUT stays unsaved (behaviour pinned in
        # test_agents_preview_is_a_live_chat.py::test_an_edit_during_the_save_stays_unsaved).
        assert "var sentSnap = snapshot(a);" in body
        assert "if (current() === a) baseline = sentSnap;" in body, "a successful save does not reset the dirty baseline"

    def test_the_history_sent_excludes_the_message_being_answered(self, markup):
        """`conv` already has the new turn pushed onto it; sending it whole
        would show the model the same message twice."""
        assert "history: conv.slice(0, -1)" in markup

    def test_the_owner_can_still_edit_every_field_by_hand(self, markup):
        """The panel is never disabled while the assistant is talking — the
        conversation is an accelerator, not a gate."""
        # The claim, not the sentence carrying it: the panel must advertise
        # hand-editing. Pinning the full lede made a copy edit a test failure.
        assert "editable by hand" in markup
        cfg = re.search(r"function cfgBodyHtml\(a\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert cfg, "cfgBodyHtml not found"
        assert "disabled" not in cfg.group(1)


class TestPaneLifecycle:
    def test_switching_agents_resets_the_conversation_and_socket(self, markup):
        """A transcript or a live socket carried into the next builder would
        show one agent's conversation under another agent's name."""
        assert "function resetBuilderPanes(" in markup
        assert re.search(r"if \(currentId !== id\) resetBuilderPanes\(\);", markup)

    def test_leaving_the_builder_closes_the_preview_socket(self, markup):
        block = re.search(r"function closeBuilder\(opts\) \{(.*?)\}", markup, re.DOTALL)
        assert block and "resetBuilderPanes()" in block.group(1)

    def test_an_agent_switch_archives_the_preview_but_keeps_the_conversation(self, markup):
        """The preview session is never picked up again, so it is restarted
        (archived — its concurrency slot freed); the builder conversation is
        re-adopted when the agent is reopened, so it is only reset."""
        block = re.search(r"function resetBuilderPanes\(\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert block, "resetBuilderPanes not found"
        body = block.group(1)
        assert "preview.restart();" in body and "preview.reset()" not in body
        assert "builderEngine.reset();" in body and "builderEngine.restart" not in body

    def test_a_half_typed_message_survives_a_tab_switch(self, markup):
        # Through the one per-tab table, whose Create setter is `convDraft`.
        assert "if (live) paneFor(builderTab).setDraft(live.value);" in markup
        assert "setDraft: function (v) { convDraft = v; }," in markup

    def test_a_half_typed_message_survives_a_config_rerender(self, markup):
        """The config pane re-renders whenever a turn lands; a draft that only
        lived in the textarea would disappear mid-sentence."""
        assert re.search(r"data-ag-comp'\);\s*\n\s*if \(comp\) \{", markup)

    def test_only_the_changed_pane_rerenders(self, markup):
        """A full renderBuilder per streamed token would pull the caret out of
        whichever composer the owner is typing in."""
        block = re.search(
            r"(  var preview = BuilderPreview\(\{.*?\n  \}\);)\n  var pv = preview\.state;", markup, re.DOTALL
        )
        assert block, "preview service construction not found"
        node = shutil.which("node")
        if not node:
            pytest.skip("node not available")
        script = (
            r"""
var rendered = [], opts = null;
function BuilderPreview(o) { opts = o; return { state: {} }; }
function renderConvPane() { rendered.push('conv'); }
function renderCfgPane() { rendered.push('cfg'); }
function renderBuilder() { rendered.push('builder'); }
"""
            + block.group(1)
            + r"""
opts.onUpdate(); opts.onUpdate();
console.log(JSON.stringify(rendered));
"""
        )
        out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
        assert out.returncode == 0, out.stderr
        assert json.loads(out.stdout.strip().splitlines()[-1]) == ["conv", "conv"]


class TestThePanelShowsOnlyWhatIsConnected:
    """The configuration panel states what the agent IS, not what it could be.

    It used to render the caller's whole reachable pool — every data source,
    every plugin — as a toggle list, which made the panel a form to fill in
    and buried the three things actually attached among fifty that were not.
    The pool now lives behind a picker the "+" opens, so the conversation is
    the obvious way in and the by-hand path is still one click deep.
    """

    def test_the_panel_lists_attached_items_not_the_whole_pool(self, markup):
        for fn, field in (("knowledgeBody", "a.knowledge"), ("capabilitiesBody", "a.plugins")):
            block = re.search(r"function " + fn + r"\(a\) \{(.*?)\n  \}", markup, re.DOTALL)
            assert block, f"{fn} not found"
            body = block.group(1)
            assert f"{field}.indexOf" in body, (
                f"{fn} no longer filters the pool down to what is attached — "
                "the panel is showing the whole catalogue again"
            )

    def test_neither_section_renders_the_pool_search_inline(self, markup):
        """The search box belongs to the picker. Inline, it implied the panel
        was a place to go shopping."""
        for fn in ("knowledgeBody", "capabilitiesBody"):
            block = re.search(r"function " + fn + r"\(a\) \{(.*?)\n  \}", markup, re.DOTALL)
            assert "toolbar(" not in block.group(1), f"{fn} renders the pool toolbar inline"

    def test_each_pooled_section_offers_a_manual_add(self, markup):
        for key in ("knowledge", "capabilities"):
            assert f"section('{key}'" in markup
            assert "data-ag-add=\"' + addKey + '\"" in markup or f'data-ag-add="{key}"' in markup

    def test_the_picker_is_the_shared_modal_not_a_private_overlay(self, markup, shell_js):
        """The chrome moved into the shell; the page must still reach for it
        rather than rolling a private overlay of its own."""
        block = re.search(r"function picker\(o\) \{(.*?)\n  \}", shell_js, re.DOTALL)
        assert block, "BuilderShell.picker not found"
        assert "modal-backdrop" in block.group(1) and "modal-card" in block.group(1)
        assert "BuilderShell.picker({" in markup

    def test_selecting_in_the_picker_does_not_tear_the_picker_down(self, markup):
        """A full renderBuilder would rebuild #ag-picker under the pointer,
        closing the modal after every single pick.

        It does not even re-render the ROWS any more: FilterToolbar drives
        that list and captured those row elements when the picker opened, so
        a fresh set is a list it is no longer filtering. `syncPickerRow`
        updates the row that changed, in place — the same rule, one notch
        stricter.
        """
        block = re.search(r"function afterIngredientChange\(\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert block, "afterIngredientChange not found"
        body = block.group(1)
        assert "if (picker)" in body and "syncPickerRow()" in body
        assert "renderPickerRows()" not in body, (
            "the picker's rows are rebuilt again — the filter engine's row references go stale"
        )
        # ...and both toggles route through it rather than re-rendering directly.
        for attr in ("data-ag-kn", "data-ag-cap"):
            handler = re.search(r"t\.hasAttribute\('" + attr + r"'\) && a\) \{(.*?)\n    \}", markup, re.DOTALL)
            assert handler and "afterIngredientChange()" in handler.group(1), (
                f"the {attr} toggle does not go through afterIngredientChange"
            )

    def test_an_attached_id_the_caller_cannot_see_is_still_shown(self, markup):
        """A source granted at build time can leave the caller's scope later.
        Dropping it silently would make the panel disagree with the agent."""
        assert "function unknownRow(" in markup
        for fn in ("knowledgeBody", "capabilitiesBody"):
            block = re.search(r"function " + fn + r"\(a\) \{(.*?)\n  \}", markup, re.DOTALL)
            assert "unknownRow(" in block.group(1), f"{fn} drops unresolvable ids"

    def test_escape_closes_the_picker(self, markup):
        assert re.search(r"e\.key === 'Escape' && picker", markup)


class TestTheBuilderIsFullBleed:
    def test_the_builder_breaks_out_of_the_index_column(self, markup, builder_css):
        """The workspace is not a document: a card inside the shell's centred
        column spent most of a wide screen on gutters."""
        assert "body.ag-building .idx-band-inner" in builder_css
        # The rule is inert without the page toggling the class.
        assert re.search(r"classList\.toggle\('ag-building'", markup)

    def test_the_conversation_keeps_a_readable_measure(self, builder_css):
        """Full-bleed panes must not turn prose into 1200px-wide lines."""
        assert ".ag-conv-in" in builder_css and "max-width: 780px" in builder_css

    def test_the_two_panes_split_the_width_evenly(self, builder_css):
        """Conversation and configuration are equal partners — the panel is
        the source of truth, not a sidebar summarising the chat."""
        rule = re.search(r"\.ag-work \{([^}]*)\}", builder_css)
        assert rule, ".ag-work rule not found"
        assert "grid-template-columns: minmax(0, 1fr) minmax(0, 1fr)" in rule.group(1)


class TestCollapsingASectionKeepsYourPlace:
    def test_the_toggle_does_not_rebuild_the_panel(self, markup):
        """Every section's body is always in the DOM — `.ag-sec.collapsed`
        only hides it — so opening one never needed a re-render. Rebuilding
        threw away ag-cfg-body's scrollTop, snapping the panel back to the top
        every time you opened section 5.
        """
        branch = re.search(r"t\.hasAttribute\('data-ag-toggle-sec'\)\) \{(.*?)\n    \} else if", markup, re.DOTALL)
        assert branch, "the data-ag-toggle-sec branch moved"
        body = branch.group(1)
        assert "classList.toggle('collapsed'" in body, "the toggle no longer flips in place"
        # A renderBuilder() is allowed ONLY as the not-found fallback.
        assert re.search(r"\} else \{\s*\n\s*renderBuilder\(\);", body), (
            "renderBuilder is called outside the section-not-found fallback — "
            "the scroll position is being thrown away again"
        )

    def test_the_body_is_rendered_even_when_collapsed(self, builder_css, shell_js):
        """The in-place toggle is only correct because of this rule; if the
        body were conditionally rendered, opening a section would show nothing.
        """
        assert ".ag-sec.collapsed .ag-sec-body { display: none; }" in builder_css
        sec = re.search(r"function section\(o\) \{(.*?)\n  \}", shell_js, re.DOTALL)
        assert sec, "BuilderShell.section not found"
        assert "ag-sec-body" in sec.group(1), "the shell no longer always emits the body"


class TestEditingIsExplicit:
    """Nothing reaches the server until the owner says so.

    The builder used to debounce-PATCH every keystroke. That made "leave
    without saving" impossible to offer honestly — there was nothing unsaved
    to leave — and never gave the owner a moment at which they had decided the
    agent was as they wanted it.
    """

    def test_there_is_no_autosave(self, markup):
        assert "saveTimers" not in markup, "the debounced autosave is back"
        assert "function persist(" not in markup

    def test_a_field_edit_only_marks_dirty(self, markup):
        """Typing must not write, and must not re-render the panel it is being
        typed into — only the header's Save state changes."""
        block = re.search(r"function touch\(\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert block, "touch not found"
        body = block.group(1)
        assert "fetch(" not in body, "a keystroke is hitting the API"
        assert "syncHeaderState()" in body

    def test_dirtiness_is_measured_against_the_last_agreement_with_the_server(self, markup):
        assert "function setBaseline()" in markup
        assert re.search(r"function isDirty\(\) \{.*?snapshot\(a\) !== baseline", markup, re.DOTALL)
        # Opening an agent takes the snapshot everything is compared against.
        opened = re.search(r"function openBuilder\(id, opts\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert opened and "setBaseline();" in opened.group(1)


class TestLeavingTheBuilderAsksFirst:
    def test_a_new_agent_is_discarded_and_deleted(self, markup):
        """The placeholder row exists server-side because the conversation and
        the preview both address the agent by id — so abandoning the attempt
        has to remove it, or every false start litters the list."""
        block = re.search(r"function leaveBuilder\(opts\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert block, "leaveBuilder not found"
        body = block.group(1)
        assert "if (isNewAgent)" in body and "discardNewAgent(a, opts)" in body
        disc = re.search(r"function discardNewAgent\(a, opts\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert disc and "method: 'DELETE'" in disc.group(1)

    def test_a_failed_discard_puts_the_row_back(self, markup):
        """Otherwise the list denies the existence of an agent the server
        still has."""
        disc = re.search(r"function discardNewAgent\(a, opts\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert "agents.push(a); renderList();" in disc.group(1)

    def test_an_edited_existing_agent_is_rolled_back(self, markup):
        block = re.search(r"function leaveBuilder\(opts\) \{(.*?)\n  \}", markup, re.DOTALL)
        body = block.group(1)
        assert "revertToBaseline(a)" in body
        rev = re.search(r"function revertToBaseline\(a\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert rev and "JSON.parse(baseline)" in rev.group(1)

    def test_a_clean_agent_leaves_without_a_dialog(self, markup):
        """Confirming when there is nothing to lose trains people to click
        through the dialog that matters."""
        block = re.search(r"function leaveBuilder\(opts\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert "if (!isDirty()) { closeBuilder(opts); return Promise.resolve(true); }" in block.group(1)

    def test_the_dialog_is_the_shared_modal_not_a_native_confirm(self, markup):
        block = re.search(r"function leaveBuilder\(opts\) \{(.*?)\n  \}", markup, re.DOTALL)
        body = block.group(1)
        assert body.count("confirmModal(") == 2
        assert "window.confirm" not in body

    def test_closing_a_tab_mid_edit_still_warns(self, markup):
        """Our own dialog cannot intercept a nav click, a reload, or a closed
        tab; the browser's generic prompt is the only thing available there."""
        assert re.search(r"addEventListener\('beforeunload'", markup)
        assert "function hasPendingWork()" in markup
        # A never-saved agent counts as pending even before it is touched:
        # leaving throws the whole row away.
        assert re.search(r"function hasPendingWork\(\).*?isNewAgent \|\| isDirty\(\)", markup, re.DOTALL)


class TestTheHeaderVerbsFollowTheAgentsLife:
    def test_a_new_agent_has_no_delete(self, markup):
        """There is nothing yet to delete, and "← All agents" already
        discards. Two buttons for one outcome, one sounding permanent and the
        other harmless, is worse than one."""
        fn = re.search(r"function headActionsHtml\(a\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert fn, "headActionsHtml not found"
        new_branch = re.search(r"if \(isNewAgent\) \{(.*?)\n    \}", fn.group(1), re.DOTALL)
        assert new_branch, "no isNewAgent branch"
        assert "data-ag-del" not in new_branch.group(1)
        assert "Save as draft" in new_branch.group(1)

    def test_an_existing_agent_gets_save_status_and_delete(self, markup):
        fn = re.search(r"function headActionsHtml\(a\) \{(.*?)\n  \}", markup, re.DOTALL)
        existing = fn.group(1).rsplit("return statusPill(a) +", 1)[-1]
        for hook in ("data-ag-del", "data-ag-status", "data-ag-save"):
            assert hook in existing, f"{hook} missing from the existing-agent header"
        assert "Revert to draft" in existing

    def test_save_is_dead_until_there_is_something_to_save(self, markup):
        fn = re.search(r"function headActionsHtml\(a\) \{(.*?)\n  \}", markup, re.DOTALL)
        existing = fn.group(1).rsplit("return statusPill(a) +", 1)[-1]
        assert "saving || !dirty ? ' disabled' : ''" in existing

    def test_the_save_button_is_actually_wired_up(self, markup):
        """A branch in the click handler is useless if the delegated selector
        does not match the button — which is exactly how this shipped broken
        the first time."""
        sel = re.search(r"var t = e\.target\.closest\('([^']*)'\)", markup)
        assert sel and "[data-ag-save]" in sel.group(1)


class TestASendClickKeepsTheBoxFocused:
    """#2823 item 4: the text box lost focus while the agent was thinking. A
    click on Send or Stop focuses that button, which the busy toggle then
    hides (`data-busy`), so the focus fell to the page body. Enter never moved
    it; a click now hands it back to the composer."""

    def test_focus_composer_focuses_an_enabled_box_only(self, markup):
        fn = re.search(r"(  function focusComposer\(kind\) \{.*?\n  \})", markup, re.DOTALL)
        assert fn, "focusComposer not found"
        node = shutil.which("node")
        if not node:
            pytest.skip("node not available")
        script = fn.group(1) + r"""
const focused = [];
let box = { disabled: false, focus() { focused.push('box'); } };
const builderView = { querySelector: (sel) => (sel.indexOf('data-ag-comp') >= 0 ? box : null) };
focusComposer('create');
box.disabled = true; focusComposer('create');
box = null; focusComposer('create');
console.log(JSON.stringify({ focused }));
"""
        out = subprocess.run([node, "-e", script], capture_output=True, text=True)
        assert out.returncode == 0, out.stderr
        assert json.loads(out.stdout.strip().splitlines()[-1]) == {"focused": ["box"]}

    def test_the_send_and_stop_clicks_refocus_the_box(self, markup):
        stop = re.search(r"if \(t\.hasAttribute\('data-ag-stop'\)\) \{(.*?)\n    \}", markup, re.DOTALL)
        send = re.search(r"if \(t\.hasAttribute\('data-ag-send'\)\) \{(.*?)\n    \}", markup, re.DOTALL)
        assert stop and "focusComposer(stopKind);" in stop.group(1)
        assert send and "focusComposer(t.getAttribute('data-ag-send'));" in send.group(1)

    def test_a_landed_reply_ends_the_turn_before_the_merge_repaints(self, markup):
        """`mergePatch` → `touch()` can repaint the pane; the busy row must
        already be gone, or the kept stream and the final row both render."""
        fn = re.search(r"function engineReplyText\(a, raw\) \{(.*?)\n  \}", markup, re.DOTALL)
        ok = fn.group(1).split("}, function (err) {")[0]
        assert ok.index("convBusy = false;") < ok.index("mergePatch(a, body.patch || {}, sent);")

