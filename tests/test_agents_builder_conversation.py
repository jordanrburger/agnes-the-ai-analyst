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


@pytest.fixture(scope="module")
def markup() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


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

    def test_saving_reflects_the_servers_row(self, markup):
        """Save is the only writer, and what comes back is what the agent
        actually is — including the slug a rename re-derives server-side."""
        block = re.search(r"function saveAgent\((?:saveOpts)?\) \{(.*?)\n  \}", markup, re.DOTALL)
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

    def test_an_agent_switch_archives_the_preview_but_keeps_the_conversation(self, markup):
        """The preview session is never picked up again, so it is restarted
        (archived — its concurrency slot freed); the builder conversation is
        re-adopted when the agent is reopened, so it is only reset."""
        block = re.search(r"function resetBuilderPanes\(\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert block, "resetBuilderPanes not found"
        body = block.group(1)
        assert "preview.restart();" in body and "preview.reset()" not in body
        assert "builderEngine.reset();" in body and "builderEngine.restart" not in body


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


class TestTheHeaderVerbsFollowTheAgentsLife:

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
