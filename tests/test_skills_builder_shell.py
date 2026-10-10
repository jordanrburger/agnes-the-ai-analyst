"""/skills hosts the same builder shell as /agents.

Two builders that look and behave differently are two products. This page was
a step-wise form with a card preview beside it; it now renders the shared
shell — full-bleed two panes, a Preview tab on the left, the numbered
configuration on the right — from `builder_shell.js` and `builder.css`, the
same artifacts `/agents` renders from.

What this file guards is that it keeps DOING that: the value of a shared
shell is lost the moment one page quietly forks a copy.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "app" / "web" / "templates" / "skills.html"
AGENTS = ROOT / "app" / "web" / "templates" / "agents.html"


@pytest.fixture(scope="module")
def markup() -> str:
    return SKILLS.read_text(encoding="utf-8")


class TestItBehavesLikeTheOtherBuilder:

    def test_collapsing_a_section_does_not_rebuild_the_panel(self, markup):
        """Same bug /agents had: a rebuild throws away the panel's scroll
        position and the caret in whatever field has focus."""
        branch = re.search(r"t\.hasAttribute\('data-ag-toggle-sec'\)\) \{(.*?)\n    \}", markup, re.S)
        assert branch, "no data-ag-toggle-sec branch"
        assert "classList.toggle('collapsed'" in branch.group(1)

    def test_the_toggle_is_actually_wired_to_the_delegated_handler(self, markup):
        """A branch the selector never matches is dead code — exactly how the
        Save button shipped broken on /agents."""
        sel = re.search(r"var t = e\.target\.closest\((.*?)\);", markup, re.S)
        assert sel and "[data-ag-toggle-sec]" in sel.group(1)
        assert "[data-ag-back]" in sel.group(1)


class TestTheCreateConversation:
    """The Create tab writes the form beside it — and never replaces it."""

    def test_every_conversation_hook_is_wired_to_the_delegated_handler(self, markup):
        """A branch the selector never matches is dead code — how Save shipped
        broken on /agents."""
        sel = re.search(r"var t = e\.target\.closest\((.*?)\);", markup, re.S)
        assert sel
        for hook in ("[data-ag-tab]", "[data-ag-send]", "[data-ag-chip]"):
            assert hook in sel.group(1), f"{hook} is not matched by the click handler"

    def test_the_starters_belong_to_the_empty_state_alone(self, markup):
        """They shipped invisible, and the first fix was too narrow.

        The builder opens the conversation itself, and that turn's model
        suggestions were assigned over the curated starters — so a first-time
        author saw three invented scenarios ("Generate a monthly budget
        variance report") instead of three kinds of skill. Suppressing them on
        the OPENING turn fixed that screen and left the mirror image: any
        later turn yielding no usable suggestion put the starters back, so a
        nearly-finished draft could be offered "How to check a pipeline is
        healthy" — one click from a fresh brief landing on top of real work.

        The condition is the author, not the turn: starters until they have
        said something, never after.
        """
        chips = re.search(r"chips: (.*?),\n", markup, re.S)
        assert chips, "the chip selection moved — re-point this guard"
        assert "startersApply()" in chips.group(1), (
            "starters must be keyed on whether this is still a blank page"
        )
        body = markup
        assert "function startersApply() { return !authorHasSpoken() && isBlank(); }" in body, (
            "a RESUMED draft is not a blank page — the transcript is memory-only, so a reload "
            "makes work-in-progress look like a first visit to anything that asks the conversation"
        )
        assert "convStarters" in chips.group(1), "the curated starters are no longer reachable at all"


class TestTheLivePreview:
    """Preview means a real session with the thing you are building — for the
    one type where that is possible."""

    def test_a_template_and_a_skill_can_be_tried_live_but_not_a_plugin(self, markup):
        """Two types, two routes: a template BECOMES an agent (a scratch one
        pointed at the draft), a skill is added TO one (materialized into the
        session's own workspace).

        A plugin is neither, and that is the line: its contents are an
        uploaded archive, and unpacking an untrusted zip into a session
        workspace is a bigger question than a preview tab. Its Preview stays
        the card — which is a deliberate limit, not an oversight, so it is
        pinned rather than left to be "fixed" by someone who has not thought
        about the archive.
        """
        assert re.search(r"return type === 'agent' \|\| type === 'skill';", markup)
        block = re.search(r"sessionExtras: function \(\) \{(.*?)\n    \},", markup, re.S)
        assert block, "the draft is not handed to the session"
        assert "type !== 'skill'" in block.group(1), "a non-skill draft is being sent as a preview_skill"

    def test_a_preview_update_redraws_the_transcript_not_the_composer(self, markup):
        """A streamed token used to rebuild the whole pane — tab strip,
        transcript and the composer the author was typing in."""
        block = re.search(r"function renderPreviewUpdate\(\) \{(.*?)\n  \}", markup, re.S)
        assert block, "renderPreviewUpdate not found"
        body = block.group(1)
        assert "BuilderShell.renderTranscript(view, 'sk-pv-conv'," in body
        assert "BuilderShell.setComposerBusy(view, 'preview'," in body
        assert "onUpdate: function () { renderPreviewUpdate(); }," in markup

    def test_leaving_the_page_archives_the_preview(self, markup):
        """A reload or a navigation left the preview session live, holding a
        concurrency slot until its idle timeout."""
        block = re.search(r"var preview = BuilderPreview\(\{(.*?)\n  \}\);", markup, re.DOTALL)
        assert block and "archiveOnLeave: true," in block.group(1)


class TestTheRenderedPageKnowsWhereHomeIs:
    """`HOME` is read from `#sk-home` at boot, and `HOME.href` is the first
    thing the builder dereferences. The `set` behind it sat inside
    `{% block page_head %}` while the tag reading it sat in `page_surface` —
    Jinja block scope rendered it `null`, the script threw, and /skills
    painted nothing at all. Rendered, not grepped: the bug was in scoping."""

    @pytest.mark.parametrize("path", ["/skills", "/skills?type=skill"])
    def test_sk_home_is_an_object_with_a_destination(self, seeded_app, path):
        import json

        resp = seeded_app["client"].get(path, headers={"Authorization": f"Bearer {seeded_app['admin_token']}"})
        assert resp.status_code == 200, resp.text
        tag = re.search(r'<script type="application/json" id="sk-home">(.*?)</script>', resp.text, re.S)
        assert tag, "#sk-home is not rendered"
        home = json.loads(tag.group(1))
        assert isinstance(home, dict), f"#sk-home rendered {tag.group(1)!r}"
        assert home.get("href") and home.get("label")


@pytest.mark.parametrize("page", [SKILLS, AGENTS], ids=lambda p: p.name)
def test_every_preview_send_handles_its_rejection(page):
    """`send()` rejects when the session cannot be opened. The pane already
    shows why, so a render-only caller ignores it — but deliberately, with a
    catch, never as an unhandled rejection in the console on every failure."""
    text = page.read_text(encoding="utf-8")
    calls = [m.end() for m in re.finditer(r"\bpreview\.send\(", text)]
    assert calls, f"{page.name}: no preview.send( call — re-point this guard"
    for end in calls:
        rest = text[end : end + 200]
        assert re.match(r"[^;]*?\)\.catch\(function", rest), f"{page.name}: preview.send( without a .catch"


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
const view = { querySelector: (sel) => (sel.indexOf('data-ag-comp') >= 0 ? box : null) };
focusComposer();
box.disabled = true; focusComposer();
box = null; focusComposer();
console.log(JSON.stringify({ focused }));
"""
        out = subprocess.run([node, "-e", script], capture_output=True, text=True)
        assert out.returncode == 0, out.stderr
        assert json.loads(out.stdout.strip().splitlines()[-1]) == {"focused": ["box"]}

    def test_the_send_and_stop_clicks_refocus_the_box(self, markup):
        stop = re.search(r"else if \(t\.hasAttribute\('data-ag-stop'\)\) \{(.*?)\n    \}", markup, re.DOTALL)
        send = re.search(r"else if \(t\.hasAttribute\('data-ag-send'\)\) \{(.*?)\n    \}", markup, re.DOTALL)
        assert stop and "focusComposer(t.getAttribute('data-ag-stop'));" in stop.group(1)
        assert send and "focusComposer(builderTab);" in send.group(1)


class TestAStopIsNotAnError:
    """A Stop on the one-shot Create turn rejects with kind `stopped`
    (BuilderShell.turn). It was logged as "builder turn failed"; the author
    stopped it, so it is not an error — and the message still comes back."""

    @pytest.mark.parametrize("page, label", [(SKILLS, "skills"), (AGENTS, "agents")])
    def test_a_stopped_turn_logs_nothing_and_hands_the_text_back(self, page, label):
        text = page.read_text(encoding="utf-8")
        line = f"if (err.kind !== 'stopped') console.error('{label}: builder turn failed', err);"
        assert line in text
        catch = text[text.index(line):][:1600]
        assert "if (err.kind === 'stopped') convErr = null;" in catch
        assert "if (text" in catch, "the message is still handed back after a Stop"
