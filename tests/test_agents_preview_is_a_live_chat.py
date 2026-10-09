"""The agent builder's Preview is a real session, and says so honestly.

This file replaces ``test_agents_preview_is_not_a_chat.py``, whose whole
premise — "the builder page cannot run a turn" — this surface removed. That
file existed because the old Preview rendered a pill styled exactly like the
app's composer with no input behind it: people clicked it, typed, and watched
the text vanish. Its fix was to stop the mock *claiming* to be interactive.

The mock is gone. Preview now opens a chat session bound to the agent's own
slug and streams the answer back, so the honest thing is the opposite of what
that file asserted: it must be a REAL composer, and it must not promise a
turn it cannot run.

What is pinned here:

- the composer is a real control, wired to a send path;
- it is disabled, with an explanatory placeholder, while the agent has no
  name — there is nothing to preview yet, and a live-looking box that
  silently does nothing is the exact regression the old file was written for;
- the draft is flushed to the server before the session spawns, or the agent
  answers as the persona from before the owner's last edit;
- an engine failure is translated, not pasted — ``kai_integration_not_
  configured`` in a chat bubble reads as a broken page rather than as
  "an admin has not set this up";
- model output reaches the DOM only through the app's one markdown
  sanitizer (``AgnesMarkdown.render``), and the owner's own words only
  through ``esc`` (see the security playbook on ``innerHTML``);
- Stop on the Preview stops the preview, Restart starts it over, and the
  stale banner compares exactly the fields that reach the persona.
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


@pytest.fixture(scope="module")
def preview_js() -> str:
    """The preview SERVICE. A session, a socket and a stream of tokens is
    genuinely stateful, so it sits beside the pure shell rather than in it —
    but it is one implementation, shared by both builders."""
    return (
        Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "components" / "builder_preview.js"
    ).read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def shell_js() -> str:
    """The builder shell's markup, extracted so a second builder page renders
    the same thing. Assertions about what the SHELL emits read this; the
    page's own script is still `markup`."""
    return (
        Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "components" / "builder_shell.js"
    ).read_text(encoding="utf-8")


class TestPreviewRunsARealTurn:
    def test_the_preview_composer_is_a_real_control(self, shell_js):
        """The inverse of the old assertion, and the reason this file exists."""
        assert 'data-ag-comp="' in shell_js
        assert "<textarea" in shell_js
        assert 'data-ag-send="' in shell_js

    def test_it_opens_a_session_bound_to_this_agent(self, markup, preview_js):
        """Bound by slug — a preview against the default agent would answer as
        something other than the thing on screen. The session plumbing moved
        into the shared service; WHICH slug is still this page's decision, and
        that is the half worth pinning here."""
        assert "/api/chat/sessions" in preview_js
        assert "agent_slug: slug" in preview_js
        block = re.search(r"resolveSlug: function \(\) \{(.*?)\n    \},", markup, re.DOTALL)
        assert block, "agents.html does not tell the preview which agent to run"
        assert "a.slug" in block.group(1)

    def test_it_streams_over_the_websocket_contract(self, preview_js):
        for frame in ("'token'", "'assistant_message'", "'error'"):
            assert frame in preview_js, f"preview does not handle the {frame} frame"

    def test_the_frame_it_sends_is_the_web_chat_protocols(self, preview_js):
        """Not this module's invention. Getting this wrong sends a message the
        engine silently ignores, which looks exactly like a hung preview."""
        assert "'user_msg'" in preview_js and "text: text" in preview_js

    def test_the_draft_is_saved_before_the_session_spawns(self, markup):
        """The agent runs SERVER-SIDE, so it can only answer as a configuration
        the server has. Previewing therefore commits the working copy — the
        same write Save does — rather than spawning a session against the
        previous edit's persona."""
        assert re.search(r"saveAgent\(\)\.then", markup), "openPreviewSession does not commit the working copy first"


class TestPreviewDoesNotPromiseWhatItCannotDo:
    def test_the_composer_is_disabled_until_the_agent_has_a_name(self, markup):
        """An un-named draft has no slug worth previewing. The composer is
        rendered LOCKED — disabled, with the reason as its placeholder — rather
        than accepting a message that would go nowhere."""
        block = re.search(r"function previewPaneParts\(a\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert block, "previewPaneParts not found"
        body = block.group(1)
        assert "(a.name || '').trim()" in body
        assert "{ text: 'Start by defining your agent.', placeholder: 'Start by defining your agent.' }" in body
        # ...and what `locked` actually draws: a disabled textarea, a disabled
        # Send, and no Stop showing (no `data-busy`).
        out = _shell_node(
            r"""
const parts = BuilderShell.previewPane({ pv: blankPv(), id: 'ag-pv-conv', icon: '', emptyText: 'x',
  greeting: 'Hi', noteText: 'n', stale: false, placeholder: 'Ask A…',
  locked: { text: 'Start by defining your agent.', placeholder: 'Start by defining your agent.' } });
console.log(JSON.stringify(parts));
"""
        )
        comp = out["composerHtml"]
        assert re.search(r'<textarea[^>]*placeholder="Start by defining your agent\."[^>]* disabled', comp)
        assert re.search(r'<button type="button" class="ag-send" data-ag-send="preview" disabled', comp)
        assert "data-busy" not in comp
        assert "Start by defining your agent." in out["transcriptHtml"]
        assert "Hi" not in out["transcriptHtml"], "no greeting from an agent that does not exist yet"

    def test_a_recognised_engine_error_is_translated_not_pasted(self, preview_js):
        """Internal kinds pasted verbatim read as a broken page and send the
        author hunting for a mistake in a configuration that is fine."""
        assert "function errorCopy(" in preview_js
        assert "not_configured" in preview_js
        assert "an admin sets one up" in preview_js
        assert "console.error" in preview_js

    def test_an_unrecognised_engine_error_still_names_itself(self, preview_js):
        """The fallback used to read "the details are in the browser console",
        which is worth nothing to anyone not holding devtools open — a preview
        failing on a deployed instance told its author, and whoever they
        reported it to, precisely nothing. Translating the errors we know is
        not a licence to withhold the ones we don't."""
        # The banned string is the one that reached the SCREEN, so match what
        # a return statement would carry rather than the word anywhere in the
        # file — a comment explaining this history must not fail the test.
        assert "in the browser console'" not in preview_js, (
            "the fallback sends the reader to devtools instead of telling them what happened"
        )
        # `who` is the pane's noun ("The preview" / "The assistant" — the
        # builder conversation shares the service); the engine's own words
        # still follow it.
        assert "who + ' could not answer: ' + detail" in preview_js, (
            "the unrecognised case must put the engine's own words on screen"
        )
        assert "errorCopy(frame.message, frame.kind, opts.noun, frame, isReadOnly())" in preview_js, (
            "several error frames carry the useful half in `kind` and an empty "
            "`message`, so both have to reach errorCopy"
        )

    def test_chat_being_off_is_not_explained_as_a_config_key(self, preview_js):
        """The server answers `chat_disabled` with an operator-facing hint that
        names a config key and a file. True, and addressed to someone who is
        not reading this pane — and /agents already says the same thing in the
        reader's own words at the top of the page. Preview is the tab a
        half-built agent is tried in, so this is the likeliest way to meet it."""
        assert "chat_disabled" in preview_js
        assert "an admin turns it on" in preview_js
        assert "instance.yaml" not in preview_js, "a config file path reached the screen"

    def test_missing_chat_access_names_who_can_grant_it(self, preview_js):
        """A dead end is only fair if it says who opens it."""
        assert "chat_access_denied" in preview_js
        assert "Ask an admin to add you to a group that has chat" in preview_js

    def test_a_slow_engine_start_reads_as_retryable(self, preview_js):
        """`runner_not_ready` ("Runner did not become ready within 30 s") is the
        one failure here that is usually nobody's mistake — the first session on
        an instance fetches the sandbox. It said nothing actionable before."""
        assert "runner_not_ready" in preview_js
        assert "did not start in time" in preview_js

    def test_model_output_is_escaped_into_the_dom(self, shell_js):
        """Assistant text reaches the DOM only through `AgnesMarkdown.render`
        — the app's one markdown sanitizer, shared with /chat — and the
        owner's own text only through `esc()`. Never raw.

        Follows the renderer into builder_shell.js. This is the assertion that
        must NOT be allowed to quietly stop testing anything: it is the reason
        a model reply cannot put script in the page."""
        block = re.search(r"function message\(m\) \{(.*?)\n  \}", shell_js, re.DOTALL)
        assert block, "BuilderShell.message not found"
        body = block.group(1)
        assert body.count("m.text") == body.count("esc(m.text)") + body.count("window.AgnesMarkdown.render(m.text)"), (
            "an m.text reaches the DOM through neither the escaper nor the sanitizer"
        )
        user = body[: body.index("var md")]
        assert "esc(m.text)" in user and "AgnesMarkdown" not in user, "the owner's rows are escaped text, always"
        assert "(md ? window.AgnesMarkdown.render(m.text) : esc(m.text))" in body
        # ...and executed: a user row flagged markdown is still escaped; an
        # assistant row reaches the DOM through the sanitizer and nothing else.
        out = _shell_node(
            r"""
console.log(JSON.stringify({
  user: BuilderShell.message({ role: 'user', text: '<img src=x onerror=alert(1)>', markdown: true }),
  md: BuilderShell.message({ role: 'assistant', text: '<b>x</b>', markdown: true }),
  plain: BuilderShell.message({ role: 'assistant', text: '<b>x</b>' }),
  calls: RENDERED,
}));
"""
        )
        assert "&lt;img" in out["user"] and "<img" not in out["user"]
        assert out["calls"] == ["<b>x</b>"], "only the markdown assistant row goes through the sanitizer"
        assert "SANITIZED(<b>x</b>)" in out["md"] and "msg-body" in out["md"]
        assert "&lt;b&gt;x&lt;/b&gt;" in out["plain"] and "msg-body" not in out["plain"]

    def test_the_shell_escaper_is_the_pages_escaper(self, markup):
        """One escaper across both builder pages — a page keeping its own copy
        is how one of them ends up weaker than the other."""
        assert "var esc = BuilderShell.esc;" in markup

    def test_the_shell_escaper_covers_every_dangerous_character(self, shell_js):
        for ch in ("&", "<", ">", '"', "'"):
            assert f"'{ch}':" in shell_js or f'"{ch}":' in shell_js, f"{ch!r} missing from the escape table"

    def test_the_pane_says_the_session_is_real(self, markup):
        """The old card had to disclaim being a chat. This one has the opposite
        duty: say that messages here are a real, billable session."""
        assert "A real session with this agent" in markup


# ── The builder behaviour spec (docs/superpowers/specs/2026-09-25-agent-
#    builder-preview-pane-design.md), pinned on this page ──

SHELL = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "components" / "builder_shell.js"
PREVIEW = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "components" / "builder_preview.js"

_SHELL_HARNESS = r"""
global.window = global;
global.document = { addEventListener() {} };
const RENDERED = [];
global.AgnesMarkdown = { render: (t) => { RENDERED.push(t); return 'SANITIZED(' + t + ')'; } };
const blankPv = () => ({ session: null, msgs: [], phase: null, busy: false, err: null, stream: '', draft: '' });
"""


def _shell_node(body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        _SHELL_HARNESS + SHELL.read_text(encoding="utf-8") + "\n" + PREVIEW.read_text(encoding="utf-8") + "\n" + body
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


class TestThePreviewIsTheSharedView:
    def test_the_page_renders_the_shells_preview_view(self, markup):
        """One preview view for /agents and /skills — the pane is not hand-rolled here."""
        assert "BuilderShell.previewPane({" in markup
        assert "function previewPaneHtml" not in markup

    def test_the_resolving_phase_says_the_configuration_is_being_saved(self, markup):
        block = re.search(r"var preview = BuilderPreview\(\{(.*?)\n  \}\);", markup, re.DOTALL)
        assert block and "resolveLabel: 'Saving configuration…'," in block.group(1)

    def test_a_message_that_never_got_there_comes_back(self, markup):
        block = re.search(r"var preview = BuilderPreview\(\{(.*?)\n  \}\);", markup, re.DOTALL)
        assert "onHandBack: function (text) { handBack('preview', text); }," in block.group(1)
        hb = re.search(r"function handBack\(kind, text\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert hb, "handBack not found"
        # Into an empty composer as is; ahead of what was typed since, otherwise.
        assert "var v = typed.trim() ? text + '\\n\\n' + typed : text;" in hb.group(1)


class TestStopAndRestart:
    def test_stop_on_the_preview_reaches_the_preview(self, markup):
        """It used to fall through to `BuilderShell.abortTurn()`, the one-shot
        fetch aborter, and do nothing at all."""
        table = re.search(r"function paneFor\(kind\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert table, "paneFor not found"
        assert "stop: function () { preview.cancel(); }," in table.group(1)
        assert "stop: stopBuilderTurn," in table.group(1)
        branch = re.search(r"t\.hasAttribute\('data-ag-stop'\)\) \{(.*?)\n    \}", markup, re.DOTALL)
        assert branch and "paneFor(stopKind).stop();" in branch.group(1)
        assert "BuilderShell.abortTurn()" not in branch.group(1)

    def test_enter_while_busy_does_nothing(self, markup):
        block = re.search(r"function submitComposer\(kind\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert block and "if (p.busy()) return;" in block.group(1)
        # Idle, a Create message may be a file alone; busy, nothing is sent.
        assert "if (!text && !(kind === 'create' && convFile)) return;" in block.group(1)

    def test_restart_is_wired_and_clears_the_snapshot(self, markup):
        sel = re.search(r"var t = e\.target\.closest\('([^']*)'\)", markup)
        assert sel and "[data-ag-restart]" in sel.group(1)
        block = re.search(r"function restartPreview\(\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert block, "restartPreview not found"
        body = block.group(1)
        assert "preview.restart();" in body and "previewConfigKey = null;" in body
        assert "confirm" not in body.lower(), "a preview conversation is disposable — no dialog"

    def test_leaving_the_page_archives_the_preview_but_not_the_conversation(self, markup):
        """A reload or a navigation left the preview session live, holding a
        concurrency slot until its idle timeout — the third page load on a cap
        of 2 was refused. The builder conversation is re-adopted when the
        agent is reopened, so it must survive the page leaving."""
        preview = re.search(r"var preview = BuilderPreview\(\{(.*?)\n  \}\);", markup, re.DOTALL)
        engine = re.search(r"var builderEngine = BuilderPreview\(\{(.*?)\n  \}\);", markup, re.DOTALL)
        assert preview and engine
        assert "archiveOnLeave: true," in preview.group(1)
        assert "archiveOnLeave" not in engine.group(1)


class TestTheStaleBanner:
    def test_the_fingerprint_is_the_fields_that_reach_the_persona(self, markup):
        block = re.search(r"function runtimeFingerprint\(a\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert block, "runtimeFingerprint not found"
        fields = set(re.findall(r"(\w+): a\.\w+", block.group(1)))
        # `name` is in because a READY agent keeps its slug on a rename, while
        # the agent-context skill materialized at spawn names the agent.
        assert fields == {"slug", "name", "instructions", "tone", "greeting", "knowledge", "plugins"}
        # `role` describes the agent to the people choosing it and never
        # reaches the model — by design, not by omission.
        assert "role" not in fields

    def test_the_snapshot_is_taken_when_a_session_opens_fresh(self, markup):
        block = re.search(r"var preview = BuilderPreview\(\{(.*?)\n  \}\);", markup, re.DOTALL)
        body = block.group(1)
        assert "pendingConfigKey = runtimeFingerprint(sent);" in body
        assert "onSession: function (session, o) { if (o.fresh) previewConfigKey = pendingConfigKey; }," in body
        reset = re.search(r"function resetBuilderPanes\(\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert "previewConfigKey = null;" in reset.group(1)

    def test_the_banner_holds_the_note_lines_slot(self):
        """Both sentences are always in the markup, so toggling the banner on
        a keystroke never shifts the transcript."""
        out = _shell_node(
            r"""
const pv = blankPv(); pv.session = { id: 's1' };
const o = { pv, id: 'ag-pv-conv', icon: '', emptyText: 'x', greeting: '', noteText: 'A real session.',
  placeholder: 'Ask…', locked: null };
console.log(JSON.stringify({
  fresh: BuilderShell.previewPane(Object.assign({ stale: false }, o)).noteHtml,
  stale: BuilderShell.previewPane(Object.assign({ stale: true }, o)).noteHtml,
}));
"""
        )
        for note in (out["fresh"], out["stale"]):
            assert "Configuration changed since this preview started." in note
            assert "A real session." in note and 'data-ag-restart="preview"' in note
            assert 'id="ag-pv-conv-note"' in note
        assert "data-stale" in out["stale"] and "data-stale" not in out["fresh"]
        assert "/chat?session=s1" in out["fresh"]
        # The stale sentence keeps the way to the session it is warning about.
        stale_half = out["stale"].split('class="ag-live-note-stale"')[1]
        assert "/chat?session=s1" in stale_half and "Open in full chat" in stale_half


class TestTheSnapshotIsWhatTheServerRuns:
    """The snapshot the banner compares against must be the configuration
    the session actually runs: not an unsaved one, not one edited while the
    save was in flight, and not a different session's after a rename."""

    @staticmethod
    def _preview_block(markup):
        block = re.search(r"var preview = BuilderPreview\(\{(.*?)\n  \}\);", markup, re.DOTALL)
        assert block
        return block.group(1)

    def test_a_failed_save_does_not_open_a_preview(self, markup):
        """`saveAgent` resolves null on failure. Opening anyway ran the
        previous configuration while the pane showed the new greeting and
        no banner; the open now fails and the message comes back."""
        body = self._preview_block(markup)
        assert "return saveAgent().then(function (saved) {" in body
        assert "if (!saved && !(preview.state.session && preview.state.socket)) {" in body

    def test_an_edit_during_the_save_stays_unsaved(self, markup):
        """`saveAgent` re-snapshotted the LIVE object on success, so a field
        typed while the PUT was in flight read as saved. The baseline is now
        what the request sent."""

        def fn(name):
            m = re.search(r"(  function " + name + r"\(.*?\n  \})", markup, re.DOTALL)
            assert m, name
            return m.group(1) + "\n"

        editable = re.search(r"var EDITABLE = (\[.*?\]);", markup).group(1)
        node = shutil.which("node")
        if not node:
            pytest.skip("node not available")
        script = (
            f"var EDITABLE = {editable};\n"
            "var baseline = null, saving = false, isNewAgent = false;\n"
            "const window = {};\n"
            "const a = { id: 'x', name: 'Sales', role: '', instructions: 'i', tone: 'concise', greeting: 'Hi',"
            " knowledge: [], plugins: [], surfaces: {}, status: 'draft', slug: 'sales' };\n"
            "const current = () => a; const syncHeaderState = () => {}; const agentPayload = (x) => x;\n"
            "let finish; global.fetch = () => new Promise((r) => { finish = r; });\n"
            + fn("snapshot")
            + fn("isDirty")
            + fn("saveAgent")
            + r"""
(async () => {
  baseline = snapshot(a);
  a.greeting = 'Hello';
  let p = saveAgent();
  a.greeting = 'Welcome';                        // typed while the PUT is pending
  finish({ ok: true, json: async () => ({ slug: 'sales-2' }) });
  await p;
  const dirtyAfterEdit = isDirty();
  p = saveAgent();
  finish({ ok: true, json: async () => ({ slug: 'sales-3' }) });
  await p;
  console.log(JSON.stringify({ dirtyAfterEdit, cleanAfterPlainSave: !isDirty(), slug: a.slug }));
})();
"""
        )
        out = subprocess.run([node, "-e", script], capture_output=True, text=True)
        assert out.returncode == 0, out.stderr
        got = json.loads(out.stdout.strip().splitlines()[-1])
        assert got == {"dirtyAfterEdit": True, "cleanAfterPlainSave": True, "slug": "sales-3"}

    def test_the_fingerprint_is_of_what_the_save_sent(self, markup):
        """An edit made while the PUT is in flight never reached the server,
        so it must read as a change rather than be folded into the snapshot."""
        body = self._preview_block(markup)
        sent = body.index("var sent = deepCopy(a);")
        assert sent < body.index("return saveAgent()")
        assert "sent.slug = a.slug;" in body
        assert "pendingConfigKey = runtimeFingerprint(sent);" in body


class TestAnOversizedMessageIsNotLost:
    def test_a_refused_send_leaves_the_text_in_the_box(self, markup):
        """`sendBuilderTurn` refuses an oversized message it cannot turn into
        an attachment (a file is already attached, or it is past the file
        ceiling). The box used to be cleared before that refusal, so the text
        was gone."""
        fn = re.search(r"(  function submitComposer\(kind\) \{.*?\n  \})", markup, re.DOTALL)
        assert fn
        node = shutil.which("node")
        if not node:
            pytest.skip("node not available")
        script = (
            fn.group(1)
            + r"""
const box = { value: '  long text  ', style: {} };
const builderView = { querySelector: () => box };
let convFile = null, draft = 'long text', accept = false;
const paneFor = () => ({ busy: () => false, send: () => accept, setDraft: (v) => { draft = v; } });
submitComposer('create');
const refused = { box: box.value, draft };
accept = true; submitComposer('create');
console.log(JSON.stringify({ refused, accepted: { box: box.value, draft } }));
"""
        )
        out = subprocess.run([node, "-e", script], capture_output=True, text=True)
        assert out.returncode == 0, out.stderr
        got = json.loads(out.stdout.strip().splitlines()[-1])
        assert got["refused"] == {"box": "  long text  ", "draft": "long text"}
        assert got["accepted"] == {"box": "", "draft": ""}

    def test_send_builder_turn_says_when_it_refused(self, markup):
        fn = re.search(r"function sendBuilderTurn\(text\) \{(.*?)\n  \}", markup, re.DOTALL)
        body = fn.group(1)
        assert "if (!longTextToFile(text)) return false;" in body
        assert "if (convBusy || !current()) return false;" in body
        assert "if (!text && !file) return false;" in body


class TestTheBusyRow:
    def test_a_tool_after_streamed_text_keeps_its_label(self):
        """A turn that writes a sentence and then runs a query must not look
        idle while the query runs: the label sits under the text, and the text
        is never hidden for it."""
        out = _shell_node(
            r"""
const pv = blankPv();
pv.session = { id: 's1' }; pv.busy = true; pv.stream = 'Let me **check**.';
pv.phase = { kind: 'tool', tool: 'mcp__agnes__agnes_query' };
const base = { id: 'c', icon: '', emptyText: 'x', greeting: '', noteText: 'n', stale: false, placeholder: 'p', locked: null };
const withText = BuilderShell.previewPane(Object.assign({ pv }, base)).transcriptHtml;
pv.phase = { kind: 'thinking' };
const thinking = BuilderShell.previewPane(Object.assign({ pv }, base)).transcriptHtml;
pv.stream = ''; pv.phase = { kind: 'tool', tool: 'Bash' };
const noText = BuilderShell.previewPane(Object.assign({ pv }, base)).transcriptHtml;
console.log(JSON.stringify({ withText, thinking, noText }));
"""
        )
        assert "SANITIZED(Let me **check**.)" in out["withText"]
        assert '<span class="ag-msg-phase">Running agnes_query…</span>' in out["withText"]
        assert "ag-msg-phase" not in out["thinking"], "only a running tool adds the status line"
        assert "Running Bash…" in out["noText"] and "ag-msg-phase" not in out["noText"], (
            "with nothing streamed yet the label is the row itself"
        )

    def test_a_tool_call_being_written_after_streamed_text_keeps_its_label(self):
        out = _shell_node(
            r"""
const pv = blankPv();
pv.session = { id: 's1' }; pv.busy = true; pv.stream = 'Let me check.';
pv.phase = { kind: 'tool_input', tool: 'mcp__agnes__agnes_query' };
const base = { id: 'c', icon: '', emptyText: 'x', greeting: '', noteText: 'n', stale: false, placeholder: 'p', locked: null };
console.log(JSON.stringify({ withText: BuilderShell.previewPane(Object.assign({ pv }, base)).transcriptHtml }));
"""
        )
        assert '<span class="ag-msg-phase">Running agnes_query…</span>' in out["withText"]

    def test_the_tools_the_turn_ran_follow_the_phase_label(self):
        out = _shell_node(
            r"""
const pv = blankPv();
pv.session = { id: 's1' }; pv.busy = true;
pv.ran = [{ id: 'a', tool: 'mcp__agnes__agnes_catalog' }, { id: 'b', tool: 'mcp__agnes__agnes_schema' }];
const base = { id: 'c', icon: '', emptyText: 'x', greeting: '', noteText: 'n', stale: false, placeholder: 'p', locked: null };
pv.phase = { kind: 'thinking' };
const thinking = BuilderShell.previewPane(Object.assign({ pv }, base)).transcriptHtml;
pv.phase = { kind: 'tool', tool: 'Bash' };
const running = BuilderShell.previewPane(Object.assign({ pv }, base)).transcriptHtml;
pv.stream = 'Here is the answer';
const streaming = BuilderShell.previewPane(Object.assign({ pv }, base)).transcriptHtml;
pv.phase = { kind: 'thinking' };
const streamingThinking = BuilderShell.previewPane(Object.assign({ pv }, base)).transcriptHtml;
console.log(JSON.stringify({ thinking, running, streaming, streamingThinking }));
"""
        )
        assert "Thinking… · ran agnes_catalog, agnes_schema" in out["thinking"]
        assert "Running Bash… · ran agnes_catalog, agnes_schema" in out["running"]
        assert (
            '<span class="ag-msg-phase">Running Bash… · ran agnes_catalog, agnes_schema</span>' in out["streaming"]
        )
        assert '<span class="ag-msg-phase">ran agnes_catalog, agnes_schema</span>' in out["streamingThinking"], (
            "the trail stays under streamed text until the answer lands"
        )


class TestTheGreeting:
    def test_an_empty_preview_shows_the_greeting_as_markdown(self):
        out = _shell_node(
            r"""
const base = { id: 'c', icon: '', emptyText: 'Talk to A.', noteText: 'n', stale: false, placeholder: 'p', locked: null };
console.log(JSON.stringify({
  greeted: BuilderShell.previewPane(Object.assign({ pv: blankPv(), greeting: 'Hi **there**' }, base)).transcriptHtml,
  blank: BuilderShell.previewPane(Object.assign({ pv: blankPv(), greeting: '  ' }, base)).transcriptHtml,
}));
"""
        )
        assert "SANITIZED(Hi **there**)" in out["greeted"]
        assert "Talk to A." in out["blank"] and "SANITIZED" not in out["blank"]

    def test_the_greeting_is_still_the_first_row_after_a_send(self):
        """A greeting that asks a question must stay on screen when the user
        answers it — otherwise "Nike" reads as a bare first turn, which is
        exactly what the model is told it is not."""
        out = _shell_node(
            r"""
const pv = blankPv();
pv.session = { id: 's1' };
pv.msgs = [{ role: 'user', text: 'Nike', pending: false }, { role: 'assistant', text: 'Got it.' }];
const html = BuilderShell.previewPane({ pv, id: 'c', icon: '', emptyText: 'x', greeting: "What's the customer?",
  noteText: 'n', stale: false, placeholder: 'p', locked: null }).transcriptHtml;
console.log(JSON.stringify({ html }));
"""
        )
        html = out["html"]
        first = html.index("SANITIZED(What's the customer?)")
        assert first < html.index("Nike") < html.index("SANITIZED(Got it.)")

    def test_the_greeting_follows_the_session_it_opened(self, markup):
        """The snapshot's greeting while a session is live, the field as it
        is typed otherwise — including after a socket that failed before it
        opened, which clears the session but not the snapshot."""
        fns = "".join(
            re.search(r"(  function " + name + r"\(a\) \{.*?\n  \})", markup, re.DOTALL).group(1) + "\n"
            for name in ("runtimeFingerprint", "previewGreeting")
        )
        node = shutil.which("node")
        if not node:
            pytest.skip("node not available")
        script = (
            "let pv = { session: null }; let previewConfigKey = null;\n"
            + fns
            + r"""
const a = { slug: 'sales', name: 'Sales', greeting: 'Hello' };
const before = previewGreeting(a);
pv = { session: { id: 's1' } }; previewConfigKey = runtimeFingerprint(a);
a.greeting = 'Welcome';
const live = previewGreeting(a);
pv = { session: null };                  // failOpen: session gone, snapshot kept
const failed = previewGreeting(a);
console.log(JSON.stringify({ before, live, failed }));
"""
        )
        out = subprocess.run([node, "-"], input=script, capture_output=True, text=True)
        assert out.returncode == 0, out.stderr
        got = json.loads(out.stdout.strip().splitlines()[-1])
        assert got == {"before": "Hello", "live": "Hello", "failed": "Welcome"}
        assert "greeting: previewGreeting(a)," in markup


class TestTheFormSaysWhichFieldsTheAgentSees:
    """Spec §8 — the same three sentences the builder assistant and the MCP
    tool carry (pinned across all three elsewhere)."""

    @pytest.mark.parametrize(
        "label",
        [
            "Role <em>— one line, for people choosing the agent; the agent never sees it</em>",
            "Tone <em>— how the agent speaks</em>",
            "Greeting <em>— its first line; the agent knows it opened with it</em>",
        ],
    )
    def test_the_label(self, markup, label):
        assert label in markup
