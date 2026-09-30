"""Suggested-question chips (issue #2983) — the shared client component
``app/web/static/js/suggested_questions.js`` and the two places it is used:
the Ask Agnes page (js/artifact_ask.js) and the web chat's Discuss
conversation (js/chat.js).

The component is executed under node against a minimal DOM stub (no
headless browser in CI); the hook points are static-source guards in the
style of tests/test_chat_artifact_subject_line.py.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

COMPONENT = Path("app/web/static/js/suggested_questions.js")
CSS = Path("app/web/static/css/suggested_questions.css")
ASK_JS = Path("app/web/static/js/artifact_ask.js")
ASK_HTML = Path("app/web/templates/artifact_ask.html")
CHAT_JS = Path("app/web/static/js/chat.js")
CHAT_HTML = Path("app/web/templates/chat.html")


def _slice(src: str, start: str, end: str) -> str:
    i = src.index(start)
    return src[i : src.index(end, i)]


# ---------------------------------------------------------------------------
# the component, executed
# ---------------------------------------------------------------------------

_DOM_STUB = """
"use strict";
class El {
  constructor(tag) { this.tagName = tag; this.children = []; this.hidden = false; this._text = ""; this._listeners = {}; this.className = ""; }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v); this.children = []; }
  set innerHTML(v) { throw new Error("innerHTML used"); }
  replaceChildren(...nodes) { this.children = nodes; }
  appendChild(n) { this.children.push(n); return n; }
  addEventListener(type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); }
  click() { (this._listeners.click || []).forEach((fn) => fn({})); }
}
globalThis.window = globalThis;
globalThis.document = { createElement: (tag) => new El(tag) };
"""


def _run(script: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    harness = _DOM_STUB + COMPONENT.read_text(encoding="utf-8") + "\n" + script
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_render_builds_one_button_per_question_with_text_only():
    """Author text: a chip is a <button> whose label is set with textContent —
    the stub throws on innerHTML — so markup in a question stays literal."""
    got = _run(
        """
        const box = new El("div"); box.hidden = true;
        const n = window.suggestedQuestionChips.render(box, ["Why <b>this</b>?", "How much?"], () => {});
        process.stdout.write(JSON.stringify({
          n, hidden: box.hidden,
          chips: box.children.map((c) => ({ tag: c.tagName, type: c.type, cls: c.className, text: c.textContent })),
        }));
        """
    )
    assert got["n"] == 2 and got["hidden"] is False
    assert got["chips"] == [
        {"tag": "button", "type": "button", "cls": "sq-chip", "text": "Why <b>this</b>?"},
        {"tag": "button", "type": "button", "cls": "sq-chip", "text": "How much?"},
    ]


def test_a_click_hands_the_chip_text_to_on_pick():
    got = _run(
        """
        const box = new El("div");
        const picked = [];
        window.suggestedQuestionChips.render(box, ["Why?", "How much?"], (t) => picked.push(t));
        box.children[1].click();
        process.stdout.write(JSON.stringify({ picked }));
        """
    )
    assert got["picked"] == ["How much?"]


@pytest.mark.parametrize("questions", ["[]", "null", '["", "   "]', '[3, null, {"q": "x"}]', '"Why?"'])
def test_nothing_usable_empties_and_hides_the_container(questions):
    got = _run(
        f"""
        const box = new El("div"); box.hidden = false; box.children = [new El("button")];
        const n = window.suggestedQuestionChips.render(box, {questions}, () => {{}});
        process.stdout.write(JSON.stringify({{ n, hidden: box.hidden, count: box.children.length }}));
        """
    )
    assert got == {"n": 0, "hidden": True, "count": 0}


def test_clear_empties_and_hides_after_a_render():
    """The page calls this once the conversation has its first message."""
    got = _run(
        """
        const box = new El("div");
        window.suggestedQuestionChips.render(box, ["Why?"], () => {});
        const before = { hidden: box.hidden, count: box.children.length };
        window.suggestedQuestionChips.clear(box);
        process.stdout.write(JSON.stringify({ before, hidden: box.hidden, count: box.children.length }));
        """
    )
    assert got == {"before": {"hidden": False, "count": 1}, "hidden": True, "count": 0}


def test_a_missing_container_is_a_no_op():
    got = _run(
        """
        const n = window.suggestedQuestionChips.render(null, ["Why?"], () => {});
        window.suggestedQuestionChips.clear(null);
        process.stdout.write(JSON.stringify({ n }));
        """
    )
    assert got == {"n": 0}


def test_the_component_never_touches_inner_html():
    code = re.sub(r"/\*.*?\*/", "", COMPONENT.read_text(encoding="utf-8"), flags=re.DOTALL)  # comments say the word
    assert "innerHTML" not in code and "insertAdjacentHTML" not in code
    assert ".textContent = " in code


# ---------------------------------------------------------------------------
# the Ask Agnes page
# ---------------------------------------------------------------------------


def test_the_ask_page_reads_the_json_and_shows_chips_only_while_empty():
    src = ASK_JS.read_text(encoding="utf-8")
    assert "page.dataset.suggestedQuestions" in src
    assert "JSON.parse(" in _slice(src, "var suggested = [];", "function pickSuggested(")
    render = _slice(src, "  function render() {", "\n  }\n")
    # One condition decides both the empty-state note and the chips.
    assert "var conversationEmpty = !restored.length && !st.msgs.length && !st.stream && !st.busy;" in render
    assert "syncSuggested(conversationEmpty);" in render
    sync = _slice(src, "function syncSuggested(", "\n  }\n")
    assert "window.suggestedQuestionChips.render(suggestedBox, suggested, pickSuggested)" in sync
    assert "window.suggestedQuestionChips.clear(suggestedBox)" in sync


def _run_ask_pick(*, busy: bool = False) -> dict:
    """`pickSuggested` from js/artifact_ask.js, executed against stubs."""
    src = ASK_JS.read_text(encoding="utf-8")
    pick = _slice(src, "  function pickSuggested(", "\n  }\n") + "\n  }\n"
    return _run(
        f"""
        const composer = new El("textarea"); composer.value = "";
        composer.focus = function () {{ this.focused = true; }};
        composer.setSelectionRange = function (a, b) {{ this.sel = [a, b]; }};
        let submits = 0;
        const form = {{ requestSubmit() {{ submits += 1; }} }};
        const preview = {{ state: {{ busy: {json.dumps(busy)} }} }};
        const sends = [];
        {pick}
        pickSuggested("Why did it drop?");
        process.stdout.write(JSON.stringify({{ value: composer.value, focused: !!composer.focused, sel: composer.sel || null, submits }}));
        """
    )


def test_an_ask_page_chip_prefills_the_composer_and_never_sends():
    """Review round: a chip PUTS the question in the box — the reader sees
    and edits it before it costs a turn, and presses Send themselves."""
    got = _run_ask_pick()
    assert got["value"] == "Why did it drop?"
    assert got["focused"] is True
    assert got["sel"] == [len("Why did it drop?")] * 2  # caret at the end, nothing selected
    assert got["submits"] == 0


def test_an_ask_page_chip_is_inert_while_a_turn_is_in_flight():
    got = _run_ask_pick(busy=True)
    assert got["value"] == "" and got["submits"] == 0


def test_the_ask_template_carries_the_container_component_and_styles():
    html = ASK_HTML.read_text(encoding="utf-8")
    # SINGLE-quoted: `tojson` escapes ' but not " (tests/test_artifacts_ask_page.py).
    assert "data-suggested-questions='{{ (pub.chat_suggested_questions or []) | tojson }}'" in html
    assert 'data-suggested-questions="' not in html
    container = _slice(html, 'id="ask-suggested"', ">")
    assert "sq-chips" in container and "hidden" in container
    # Above the composer: the container precedes the form in the markup.
    assert html.index('id="ask-suggested"') < html.index('id="ask-form"')
    assert "js/suggested_questions.js" in html and "css/suggested_questions.css" in html
    # The component loads before the page script that calls it.
    scripts = _slice(html, "{% block scripts %}", "{% endblock %}")
    assert scripts.index("js/suggested_questions.js") < scripts.index("js/artifact_ask.js")


# ---------------------------------------------------------------------------
# the web chat's Discuss conversation
# ---------------------------------------------------------------------------


def _chat() -> str:
    return CHAT_JS.read_text(encoding="utf-8")


def _fn(name: str) -> str:
    return _slice(_chat(), f"function {name}(", "\n}\n")


def test_chat_renders_the_subjects_questions_for_an_unstarted_session():
    body = _fn("_syncArtifactStarterChips")
    assert "subject.suggested_questions" in body
    assert 'subject.kind === "artifact"' in body
    # Decided by actual turns, never by the title: a session can be renamed
    # while still empty (rename_session), and a renamed empty discussion
    # must keep its chips.
    assert "_sessionHasTurns" in body
    assert "meta.title" not in body and ".title" not in body
    assert "chips.render(box, questions," in body
    assert "innerHTML" not in body


_CHAT_STUBS = """
const els = {};
for (const id of ["chat-artifact-questions", "chat-input", "chat-subject", "chat-subject-link", "chat-subject-version"]) els[id] = new El(id);
els["chat-artifact-questions"].hidden = true;
els["chat-input"].value = "";
els["chat-subject-link"].removeAttribute = function () {};
const $ = (id) => els[id] || null;
let _sessionHasTurns = false;
let currentChatId = "c1";
// The history for the open conversation has loaded (and, in these tests,
// shown no turns) unless a test says otherwise.
let _historyLoadedFor = "c1";
let _sessionsCache = [];
let _turnInFlight = false;
function loadFoldCommentPrefill() { return Promise.resolve(null); }
function _syncFoldCommentNote() {}
// The docked artifact (#2983) follows the subject too; not under test here.
function _syncArtifactDock() {}
let _composerSeed = { text: "stale dashboard chip", turnId: "t1" };
const fills = [];
const sends = [];
function fillComposer(text) { fills.push(text); els["chat-input"].value = text; }
async function submitUserMessage(text) { sends.push(text); }
function _setComposerText(ta, value) { ta.value = value; _composerSeed = null; }
function autosizeComposer() {}
const SUBJECT_TITLE_MAX = 120;
let _composerInputGen = 0;
let _starterPrefillGen = null;
els["chat-input"].focus = function () {};
"""


def _run_chat(script: str) -> dict:
    src = _chat()
    starter = _slice(src, "const ARTIFACT_STARTER_PROMPT = ", "\n") + "\n"
    fns = "\n".join(
        _fn(name) + "\n}\n" for name in ("_syncArtifactStarterChips", "_artifactStarterChipsShown", "_syncSubjectLine")
    )
    return _run(_CHAT_STUBS + starter + fns + "\n" + script)


_META = {
    "id": "c1",
    "title": None,
    "subject": {"kind": "artifact", "title": "Q3", "suggested_questions": ["Why?", "How much?"]},
}


def test_a_chat_chip_prefills_the_composer_and_never_sends():
    """Review round: same rule as `fillComposer`'s — externally supplied
    composer text is prefilled, the reader presses Send. The chips stay
    (another one can be picked) until the conversation has a turn, and a
    stale suggestion seed never survives the prefill."""
    got = _run_chat(
        f"""
        const n = _syncArtifactStarterChips({json.dumps(_META)});
        els["chat-artifact-questions"].children[1].click();
        process.stdout.write(JSON.stringify({{
          n, fills, sends, value: els["chat-input"].value, shown: _artifactStarterChipsShown(),
          count: els["chat-artifact-questions"].children.length, seed: _composerSeed,
        }}));
        """
    )
    assert got["n"] == 2
    assert got["fills"] == ["How much?"] and got["value"] == "How much?"
    assert got["sends"] == []
    assert got["shown"] is True and got["count"] == 2
    assert got["seed"] is None


@pytest.mark.parametrize(
    "meta",
    [
        None,
        {"id": "c1", "title": None, "subject": {"kind": "artifact", "title": "Q3", "suggested_questions": []}},
        {"id": "c1", "title": None, "subject": None},
    ],
)
def test_chat_shows_no_chips_for_a_question_less_session(meta):
    got = _run_chat(
        f"""
        _syncArtifactStarterChips({json.dumps(_META)});  // showing first
        const n = _syncArtifactStarterChips({json.dumps(meta)});
        process.stdout.write(JSON.stringify({{ n, shown: _artifactStarterChipsShown(), count: els["chat-artifact-questions"].children.length }}));
        """
    )
    assert got == {"n": 0, "shown": False, "count": 0}


def test_a_renamed_but_empty_discussion_keeps_its_chips():
    """Review round: a session can be renamed while it has no messages
    (rename_session), so a title is not proof of a turn. The chips follow
    the history, not the title."""
    renamed = {**_META, "title": "Renamed while empty"}
    got = _run_chat(
        f"""
        const n = _syncArtifactStarterChips({json.dumps(renamed)});
        process.stdout.write(JSON.stringify({{ n, shown: _artifactStarterChipsShown(), count: els["chat-artifact-questions"].children.length }}));
        """
    )
    assert got == {"n": 2, "shown": True, "count": 2}


def test_a_failed_first_send_hands_the_chips_back():
    """Review round: `submitUserMessage` calls `_markConversationStarted`
    before the send (chips cleared) and, when the turn never started,
    `_markConversationNotStarted`. The empty state it hands back must
    include the chips, redrawn from the sidebar row."""
    got = _run_chat(
        f"""
        currentChatId = "c1";
        _sessionsCache = [{json.dumps(_META)}];
        function _syncAgentIdentity() {{}}
        function _syncComposerForRun() {{}}
        function setThreadTitle() {{}}
        function _syncSessionUrl() {{}}
        let _sessionEmptyConfirmed = false;
        {_fn("_markConversationStarted")}
        }}
        {_fn("_markConversationNotStarted")}
        }}
        _syncArtifactStarterChips({json.dumps(_META)});
        _markConversationStarted();
        const cleared = _artifactStarterChipsShown();
        _markConversationNotStarted();
        process.stdout.write(JSON.stringify({{ cleared, shown: _artifactStarterChipsShown(), count: els["chat-artifact-questions"].children.length, turns: _sessionHasTurns }}));
        """
    )
    assert got == {"cleared": False, "shown": True, "count": 2, "turns": False}


def test_no_chips_before_the_sessions_history_has_loaded():
    """Review round: the sidebar can resolve before the history fetch, and
    `_sessionHasTurns` starts out false for a switch — so the resync drew
    chips for a conversation that turned out to have turns. Chips need the
    history for THAT session to have loaded and shown zero turns."""
    got = _run_chat(
        f"""
        _sessionsCache = [{json.dumps(_META)}];
        let _currentAgentId = null;
        function _syncAgentIdentity() {{}}
        function _syncComposerForRun() {{}}
        function setThreadTitle() {{}}
        function _syncSessionUrl() {{}}
        let _sessionEmptyConfirmed = false;
        {_fn("_resyncOpenSessionMeta")}
        }}
        {_fn("_markConversationStarted")}
        }}
        _historyLoadedFor = null;              // history still loading
        _resyncOpenSessionMeta();              // sidebar resolved first
        const early = _artifactStarterChipsShown();
        _historyLoadedFor = "c1";
        _markConversationStarted();            // …and the history had turns
        const withTurns = _artifactStarterChipsShown();
        _historyLoadedFor = "other";           // a different session's history
        _sessionHasTurns = false;
        const n = _syncArtifactStarterChips({json.dumps(_META)});
        process.stdout.write(JSON.stringify({{ early, withTurns, n, other: _artifactStarterChipsShown() }}));
        """
    )
    assert got == {"early": False, "withTurns": False, "n": 0, "other": False}
    src = _chat()
    history = _slice(src, "async function loadAndRenderHistory(", "\n}\n")
    assert "_historyLoadedFor = null;" in history
    assert "_historyLoadedFor = chatId;" in _slice(
        history, "_renderedHistory = { chatId, fingerprint:", "if (history.length === 0) {"
    )
    assert "_historyLoadedFor !== currentChatId" in _fn("_syncArtifactStarterChips")


def test_chat_clears_the_chips_once_the_session_has_turns():
    got = _run_chat(
        f"""
        _syncArtifactStarterChips({json.dumps(_META)});
        _sessionHasTurns = true;
        const n = _syncArtifactStarterChips({json.dumps(_META)});
        process.stdout.write(JSON.stringify({{ n, shown: _artifactStarterChipsShown() }}));
        """
    )
    assert got == {"n": 0, "shown": False}


def test_resetting_the_subject_clears_the_chips_and_their_callbacks():
    """Review round: a failed `startNewChatFromGesture` or a
    `_clearInaccessibleRestore` resets the subject line with
    `_syncSubjectLine(null)`; the chips must go with it, or a click would
    put an artifact question into a context-less chat."""
    got = _run_chat(
        f"""
        _syncArtifactStarterChips({json.dumps(_META)});
        const before = _artifactStarterChipsShown();
        _syncSubjectLine(null);
        process.stdout.write(JSON.stringify({{ before, shown: _artifactStarterChipsShown(), count: els["chat-artifact-questions"].children.length, line: els["chat-subject"].hidden }}));
        """
    )
    assert got == {"before": True, "shown": False, "count": 0, "line": True}


def test_every_session_reset_path_resets_the_subject():
    src = _chat()
    for fn in ("_clearInaccessibleRestore", "startNewChatFromGesture"):
        body = _slice(src, f"function {fn}(", "\n}\n")
        assert "_syncSubjectLine(null);" in body, fn
    # ...and the subject reset is what clears the chips (test above).
    assert "_syncArtifactStarterChips(null);" in _fn("_syncSubjectLine")


def test_chat_draws_chips_on_open_and_clears_them_once_started():
    """A switch into another conversation cannot know yet whether it has
    turns, so `openSession` draws the chips only for a re-open whose state
    it already holds; a switch leaves them to the history fetch — its empty
    branch draws them, `_markConversationStarted` clears them."""
    src = _chat()
    open_body = _slice(src, "async function openSession(", "\n}\n")
    assert "_syncArtifactStarterChips(_switchingSession ? null : meta);" in open_body
    history = _slice(src, "async function loadAndRenderHistory(", "\n}\n")
    empty_branch = _slice(history, "if (history.length === 0) {", "} else {")
    assert "_syncArtifactStarterChips(_sessionsCache.find(s => s.id === chatId) || null);" in empty_branch
    assert "_syncArtifactStarterChips(null);" in _fn("_markConversationStarted")


def _run_chat_with_starter(script: str) -> dict:
    return _run_chat(
        _fn("_prefillArtifactStarter") + "\n}\n" + _fn("_sessionCarriesSuggestedQuestions") + "\n}\n" + script
    )


def test_chips_arriving_after_the_generic_starter_replace_it():
    """Review round: `newChat` resolves after the sidebar fetch, not after
    the history fetch that draws the chips, so on a slow history the deep
    link had already put the generic starter in the composer when the
    Editor's questions arrived — and it stayed. Chips drawn for a session
    clear a composer that still holds exactly that starter, untouched."""
    got = _run_chat_with_starter(
        f"""
        _prefillArtifactStarter("a1", null, "c1", _composerInputGen);
        const before = els["chat-input"].value;
        const n = _syncArtifactStarterChips({json.dumps(_META)});
        process.stdout.write(JSON.stringify({{ before, n, value: els["chat-input"].value, shown: _artifactStarterChipsShown() }}));
        """
    )
    assert got["before"] == "Summarize this artifact and its key numbers."
    assert got == {"before": got["before"], "n": 2, "value": "", "shown": True}


@pytest.mark.parametrize(
    "edit",
    [
        'els["chat-input"].value += " Focus on Q3."; _composerInputGen += 1;',  # typed on
        "_composerInputGen += 1;",  # typed and put the same text back
    ],
)
def test_a_starter_the_reader_has_typed_into_is_kept_when_chips_arrive(edit):
    got = _run_chat_with_starter(
        f"""
        _prefillArtifactStarter("a1", null, "c1", _composerInputGen);
        {edit}
        const value = els["chat-input"].value;
        const n = _syncArtifactStarterChips({json.dumps(_META)});
        process.stdout.write(JSON.stringify({{ n, kept: els["chat-input"].value === value, shown: _artifactStarterChipsShown() }}));
        """
    )
    assert got == {"n": 2, "kept": True, "shown": True}


def test_no_generic_starter_when_the_session_row_already_carries_questions():
    """The deep link does not insert the generic starter at all when the
    created row already says the Editor wrote questions — the chips are on
    their way with the history fetch."""
    got = _run_chat_with_starter(
        f"""
        currentChatId = "c1";
        _sessionsCache = [{json.dumps(_META)}];
        const withQuestions = _sessionCarriesSuggestedQuestions();
        _sessionsCache = [{{ ...{json.dumps(_META)}, subject: {{ kind: "artifact", title: "Q3", suggested_questions: [] }} }}];
        const without = _sessionCarriesSuggestedQuestions();
        _sessionsCache = [];
        const unknown = _sessionCarriesSuggestedQuestions();
        process.stdout.write(JSON.stringify({{ withQuestions, without, unknown }}));
        """
    )
    assert got == {"withQuestions": True, "without": False, "unknown": False}
    src = _chat()
    # The decision lives in `_prefillArtifactStarter` itself (the deep link's
    # `.then` is the fold-comment flow's, tests/test_artifacts_fold_comment.py);
    # a fold request is the person's explicit ask and is never stood down.
    assert "if (!commentId && (_artifactStarterChipsShown() || _sessionCarriesSuggestedQuestions())) return;" in _fn(
        "_prefillArtifactStarter"
    )
    assert "_starterPrefillGen = commentId ? null : _composerInputGen;" in _fn("_prefillArtifactStarter")
    # The composer's input listener is what advances the generation.
    listener = _slice(src, '$("chat-input").addEventListener("input", () => {', "\n});\n")
    assert "_composerInputGen += 1;" in listener


def test_the_fixed_starter_prefill_stays_the_fallback():
    """With no questions, `/chat?artifact=` keeps today's behaviour: the
    fixed starter is pre-filled — never sent."""
    src = _chat()
    deep_link = _slice(src, "const _artifactId = _takeArtifactIdFromUrl();", "initChatOnboarding(")
    assert (
        "if (_artifactId && sessionId) _prefillArtifactStarter(_artifactId, _foldCommentId, sessionId, _composerGenAtStart);"
        in deep_link
    )
    assert "Summarize this artifact and its key numbers." in src
    assert "!box.hidden" in _fn("_artifactStarterChipsShown")


def test_the_chat_template_carries_the_container_and_loads_the_component_first():
    html = CHAT_HTML.read_text(encoding="utf-8")
    container = _slice(html, 'id="chat-artifact-questions"', ">")
    assert "sq-chips" in container and "hidden" in container
    # Its own element, not the dashboard's: the rail layout rules keyed on
    # `.cloud-chat-suggested` (column flex, `order`) would re-lay the chips.
    assert "cloud-chat-suggested" not in container
    # Under the "Discussing" line.
    assert html.index('id="chat-subject"') < html.index('id="chat-artifact-questions"')
    assert "css/suggested_questions.css" in html
    assert html.index("js/suggested_questions.js") < html.index("js/chat.js")


def test_the_chat_template_ids_are_unique_and_the_dashboard_keeps_its_starters():
    """Review round: the chips container first shipped as a second
    `id="chat-suggested"` — the id of the dashboard's conversation-starter
    block. `getElementById` returned the new, empty one, and the ordinary
    starters vanished from every /chat visit."""
    html = CHAT_HTML.read_text(encoding="utf-8")
    ids = re.findall(r'\sid="([^"]+)"', html)
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    assert not dupes, f"duplicate element ids in chat.html: {dupes}"
    dashboard = _slice(html, 'id="chat-suggested"', 'id="chat-empty-extras"')
    assert 'id="rdb-actions"' in dashboard, "the dashboard's starters no longer live under #chat-suggested"
    assert 'id="chat-artifact-questions"' not in dashboard


def test_reopening_an_empty_discuss_session_redraws_the_chips_from_the_sidebar_cache():
    """Review round: a `?session=` deep link restores BEFORE the sidebar
    cache is populated, so `openSession` had no subject to draw chips from.
    `_resyncOpenSessionMeta` re-reads the cached row once it exists and
    restores the subject line — the chips must come back with it."""
    got = _run_chat(
        f"""
        currentChatId = "c1";
        _sessionsCache = [{json.dumps(_META)}];
        let _currentAgentId = null;
        function _syncAgentIdentity() {{}}
        function _syncComposerForRun() {{}}
        function setThreadTitle() {{}}
        {_fn("_resyncOpenSessionMeta")}
        }}
        _resyncOpenSessionMeta();
        const after = {{ shown: _artifactStarterChipsShown(), count: els["chat-artifact-questions"].children.length, line: els["chat-subject"].hidden }};
        _sessionHasTurns = true;
        _resyncOpenSessionMeta();
        process.stdout.write(JSON.stringify({{ after, started: _artifactStarterChipsShown() }}));
        """
    )
    assert got == {"after": {"shown": True, "count": 2, "line": False}, "started": False}


# ---------------------------------------------------------------------------
# the user guide shipped with the instance (app/user_docs, served at
# /documentation) — the feature is described in the same change
# ---------------------------------------------------------------------------

USER_DOCS_ARTIFACTS = Path("app/user_docs/artifacts.md")
USER_DOCS_CHATS = Path("app/user_docs/chats.md")


def _flat(text: str) -> str:
    """Prose wrapped at 80 columns, compared as one line."""
    return " ".join(text.split())


def test_the_user_guide_describes_suggested_questions_as_implemented():
    from src.artifacts.service import CHAT_QUESTION_MAX_CHARS, CHAT_QUESTIONS_MAX

    assert (CHAT_QUESTIONS_MAX, CHAT_QUESTION_MAX_CHARS) == (5, 200), "update the guide's limits with the code"
    artifacts = USER_DOCS_ARTIFACTS.read_text(encoding="utf-8")
    section = _flat(_slice(artifacts, "## Suggested questions", "## Best practices"))
    assert "up to **five suggested questions**" in section
    assert "at most **200 characters**" in section
    assert "one question per line" in section
    # The two reader surfaces, and the one rule about a click.
    assert "**Ask {{ brand }}** page" in section and "**Discuss in {{ brand }}** conversation" in section
    assert "nothing is sent until the reader presses Send" in section
    assert "disappear once the conversation has its first message" in section
    # The Editor's surfaces: the detail page's field and the CLI.
    assert "**Suggested questions** field in its **Ask {{ brand }}** section" in section
    cli = _slice(artifacts, "## For technical users: CLI", "Wherever a command takes")
    assert "agnes artifact settings <id> --chat-question" in cli
    assert "agnes artifact settings <id> --no-chat-questions" in cli

    chats = USER_DOCS_CHATS.read_text(encoding="utf-8")
    bullet = _flat(_slice(chats, "- **Discussing an artifact.**", "- **Choosing an agent.**"))
    assert "fills the question into the message box" in bullet
    assert "nothing is sent on its own" in bullet
    assert "go away once the conversation has its first message" in bullet
    assert "(/documentation/artifacts#suggested-questions)" in bullet


# ---------------------------------------------------------------------------
# design system
# ---------------------------------------------------------------------------


def test_chat_chips_take_the_suggestions_slot_next_to_the_composer():
    """Review round: with flex `order` 0 the chips sat above the intro, far
    from the composer. They take the same slot as the dashboard's starters
    (`#chat-suggested`), which is the page's convention for "suggestions
    for the input", and the same column width in the empty state as the
    subject line they belong under."""
    css = Path("app/web/static/css/chat.css").read_text(encoding="utf-8")
    dashboard = re.search(r'html\[data-ui-layout="rail"\] \.cloud-chat-main > #chat-suggested \{ order: (\d+); \}', css)
    chips = re.search(
        r'html\[data-ui-layout="rail"\] \.cloud-chat-main > \.cloud-chat-artifact-questions \{ order: (\d+); \}', css
    )
    assert dashboard and chips, "the two suggestion slots are no longer ordered side by side"
    assert chips.group(1) == dashboard.group(1)
    empty_state = 'html[data-ui-layout="rail"] .cloud-chat-main:has(#chat-capabilities:not([hidden])) > .cloud-chat-artifact-questions {'
    assert empty_state in css
    assert "width: var(--rdb-col);" in _slice(css, empty_state, "}")


def test_css_uses_design_tokens_only():
    css = CSS.read_text(encoding="utf-8")
    assert "var(--ds-" in css
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css), "raw hex colour"
    assert "var(--primary)" not in css
    # Class selectors only — no bare tag rule leaks app-wide.
    assert not re.search(r"^(button|div|p|a)\s*[{,]", css, flags=re.MULTILINE)
