"""The history-loading skeleton (TEAG-158) — behavior, not just source shape.

`loadAndRenderHistory`'s ``switching`` flag decides whether a click that
opens a DIFFERENT conversation paints a loading skeleton before the fetch
and clears it afterward — as opposed to a silent background resync of the
conversation already on screen (`full_refresh`, `reconcileHistory`, a
same-session reconnect), which must never flash one.

Devin Review on PR #2814 flagged that the guards added alongside the
skeleton pinned the new function signature and call sites, not what the
skeleton actually does across completion, failure and a superseded switch.
These run the real `loadAndRenderHistory` body in Node with its collaborators
stubbed as spies (`_paintHistoryLoading` / `_clearHistoryLoading` /
`hideCapabilities` / `showCapabilities` push onto one shared `events` log),
the same "stub the DOM-touching collaborators, execute the real control
flow" shape `test_chat_reconnect_lifecycle.py` uses for `_scheduleWsReconnect`
— there is no headless browser in CI, and the file-level function is coupled
to too many chat.js globals to run under a real DOM cheaply.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path("app/web/static/js/chat.js")


def _read() -> str:
    return CHAT_JS.read_text(encoding="utf-8")


def _load_and_render_history_body() -> str:
    js = _read()
    start = js.index("async function loadAndRenderHistory(")
    end = js.index("/** Put the newest message in view.")
    return js[start:end]


def _real_transcript_reset() -> str:
    js = _read()
    start = js.index("function _markRevalidating(")
    end = js.index("function _dropProvisionalPaint(")
    return js[start:end]


def _real_upload_line_splitter() -> str:
    js = _read()
    start = js.index("  const _UPLOAD_LINE =")
    end = js.index("  function _announceUpload()")
    return js[start:end] + "\nconst ChatAttachments = { splitUploadLines };\n"


def _node(script: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    harness = (
        "const events = [];\n"
        "const _chatMessages = { innerHTML: '', classList: { toggle() {} }, removeAttribute() {}, setAttribute() {} };\n"
        # The redraw announces itself so the file chips can come back on it.
        "const dispatched = [];\nconst document = { documentElement: { dataset: {} }, dispatchEvent: (e) => { dispatched.push(e.type); return true; } };\n"
        "const _afterNextPaint = () => {};\n"
        "const $ = (id) => (id === 'chat-messages' ? _chatMessages : null);\n"
        "const window = {};\n"
        "const _endToolGroup = () => {};\n"
        "const clearThinkingPlaceholder = () => {};\n"
        "const _resetUserNoteIndex = () => {};\n"
        "let _provisional = null;\n"
        "let _progressive = null;\n"
        "const _takeInlineHistory = () => null;\n"
        "const _snapshotsEligible = () => false;\n"
        "const _snapshots = { put: () => null };\n"
        "const _snapshotFailed = () => {};\n"
        "const _cancelProgressiveRender = () => {};\n"
        "const _scheduleProgressive = () => {};\n"
        "const _acceptHistoryEnvelope = (id, data) => data;\n"
        "const _sharedGet = (...args) => api(...args);\n"
        "const _newestPagePath = (id) => id;\n"
        "const _renderHistoryTail = (el, h) => { h.forEach((m) => renderMessage(m)); return 0; };\n"
        "let _openGeneration = 1;\n"
        "let _renderedHistory = { chatId: null, fingerprint: null };\n"
        "const inFlightToolCalls = new Map();\n"
        "let _currentTurnToolCards = [];\n"
        "let _liveNoteAction = null;\n"
        "let _promptHistory = [];\n"
        "let _historyPos = 0;\n"
        "let _historyDraft = '';\n"
        "let _historyBrowsing = false;\n"
        "let apiImpl = async () => [];\n"
        "const api = (...args) => apiImpl(...args);\n"
        "const _historyFingerprint = (h) => JSON.stringify(h);\n"
        "const handleExpiredSession = () => false;\n"
        "const HISTORY_LOAD_STATUS = \"Couldn't refresh this conversation. Nothing is lost.\";\n"
        "const statuses = [];\n"
        "const setStatus = (text, kind) => statuses.push({ text, kind });\n"
        "let _sessionEmptyConfirmed = false;\n"
        "const _adoptSessionMemoryChoice = () => {};\n"
        "const _flushUserNoteDismissals = () => {};\n"
        "const _clearTranscriptItems = () => {};\n"
        "let _agentsLoaded = Promise.resolve();\n"
        "async function _agentForGreeting(id) { await _agentsLoaded; return _agentById(id); }\n"
        "let _agentByIdImpl = () => null;\n"
        "const _agentById = (...args) => _agentByIdImpl(...args);\n"
        "let _currentAgentId = null;\n"
        "const hideCapabilities = () => events.push('hideCapabilities');\n"
        "const showCapabilities = () => events.push('showCapabilities');\n"
        "const _paintHistoryLoading = () => events.push('paint');\n"
        "const _clearHistoryLoading = () => events.push('clear');\n"
        "const _markConversationStarted = () => events.push('markStarted');\n"
        "const _unsentChats = new Set();\n"
        "const _claimComposerDraft = () => {};\n"
        # The empty branch offers an artifact discussion's suggested questions
        # (issue #2983) from the sidebar row; no row here, and the chips are
        # tests/test_suggested_questions_chips.py's concern.
        "let _sessionsCache = [];\n"
        "function _isTopicMeta(meta) { return !!meta && meta.agent_thread === 'topic'; }\n"
        "const _syncArtifactStarterChips = () => 0;\n"
        "let lastAssistantArticle = null;\n"
        "let lastUserText = '';\n"
        + _real_upload_line_splitter()
        + "\n"
        "const renderedMessages = [];\n"
        "const renderMessage = (m) => renderedMessages.push(m);\n"
        "const currentUserEmail = 'u@x';\n"
        "const pendingApprovalFrames = new Map();\n"
        "const pendingQuestionFrames = new Map();\n"
        "const renderApprovalRequest = () => {};\n"
        "const renderQuestionRequest = () => {};\n"
        "const scrollToLatestMessage = () => events.push('scroll');\n"
        # The artifacts strip (#2983) is fed from the same payload; its
        # rendering has its own harness in tests/test_chat_sources_ui.py.
        "const _artifactsFromHistory = () => [];\n"
        "const _syncArtifactsStrip = () => {};\n" + _real_transcript_reset() + _load_and_render_history_body()
    )
    out = subprocess.run([node, "-e", harness + script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


# --------------------------------------------------------------------------
# A silent resync (switching: false, or omitted) never touches the skeleton
# --------------------------------------------------------------------------


def test_a_non_switching_call_never_paints_or_clears():
    """`full_refresh`, `reconcileHistory`'s redraw, and a same-session
    reconnect all call this with `switching` false (or omitted) — the whole
    point of the flag is that these stay silent."""
    res = _node(
        """
        apiImpl = async () => [{ role: 'user', content: 'hi' }];
        loadAndRenderHistory('c1').then((result) => {
          process.stdout.write(JSON.stringify({ events, result }));
        });
        """
    )
    assert "paint" not in res["events"]
    assert "clear" not in res["events"]
    assert res["result"]["ok"] is True


def test_a_prefetched_switch_still_paints_and_clears_even_with_no_await():
    """`reconcileHistory` never sets `switching` today, but the mechanism has
    to stay correct if a future caller passes both: the prefetched path has
    no `await` between paint and clear, so a real browser never paints a
    frame — proven here by the calls still happening in the right order,
    not by timing."""
    res = _node(
        """
        loadAndRenderHistory('c1', { prefetched: [{ role: 'user', content: 'hi' }], switching: true })
          .then((result) => process.stdout.write(JSON.stringify({ events, result })));
        """
    )
    assert res["events"] == ["hideCapabilities", "paint", "clear", "hideCapabilities", "markStarted", "scroll"]


# --------------------------------------------------------------------------
# A switch: paint before the fetch, clear once it settles
# --------------------------------------------------------------------------


def test_switching_to_a_started_conversation_paints_then_clears_then_renders():
    res = _node(
        """
        apiImpl = async () => [{ role: 'user', content: 'hi' }, { role: 'assistant', content: 'hey' }];
        loadAndRenderHistory('c1', { switching: true }).then((result) => {
          process.stdout.write(JSON.stringify({ events, result, rendered: renderedMessages.length }));
        });
        """
    )
    assert res["events"] == ["hideCapabilities", "paint", "clear", "hideCapabilities", "markStarted", "scroll"]
    assert res["rendered"] == 2
    assert res["result"] == {"ok": True, "error": None, "count": 2, "lastUserContent": "hi"}


def test_switching_to_an_empty_conversation_keeps_the_skeleton_through_agents_loaded():
    """Devin Review on #2814: clearing before `await _agentsLoaded` exposed a
    blank panel for however long that took. The skeleton must stay up across
    the await and clear only once the greeting/capabilities decision is
    about to render."""
    res = _node(
        """
        apiImpl = async () => [];
        let resolveAgents;
        _agentsLoaded = new Promise((r) => { resolveAgents = r; });
        const p = loadAndRenderHistory('c1', { switching: true }).then((result) => {
          process.stdout.write(JSON.stringify({ events, result }));
        });
        // The fetch (a resolved promise) and the paint have already run by
        // here; _agentsLoaded is still pending, so clear must not have.
        setTimeout(() => {
          if (events.includes('clear')) {
            process.stdout.write(JSON.stringify({ error: 'cleared before _agentsLoaded resolved' }));
            process.exit(1);
          }
          resolveAgents();
        }, 10);
        """
    )
    assert res["events"] == ["hideCapabilities", "paint", "clear", "showCapabilities"]
    assert res["result"]["ok"] is True


def test_an_empty_conversation_with_a_greeting_hides_capabilities_instead():
    res = _node(
        """
        apiImpl = async () => [];
        _agentByIdImpl = () => ({ greeting: 'Hi, I can help with pricing.' });
        loadAndRenderHistory('c1', { switching: true }).then((result) => {
          process.stdout.write(JSON.stringify({ events, result, rendered: renderedMessages }));
        });
        """
    )
    assert res["events"] == ["hideCapabilities", "paint", "clear", "hideCapabilities"]
    assert res["rendered"] == [{"role": "assistant", "content": "Hi, I can help with pricing."}]


# --------------------------------------------------------------------------
# A switch that fails: clear the promise, don't leave a blank panel
# --------------------------------------------------------------------------


def test_a_failed_switch_clears_the_skeleton_and_shows_capabilities():
    """Devin Review on #2814: clearing alone left the reader on a blank
    panel behind the status warning. showCapabilities() is the same
    fallback `_clearInaccessibleRestore` uses for a restore failure."""
    res = _node(
        """
        apiImpl = async () => { throw new Error('503 Service Unavailable'); };
        _unsentChats.add('c1');
        loadAndRenderHistory('c1', { switching: true }).then((result) => {
          process.stdout.write(JSON.stringify({ events, result, statuses }));
        });
        """
    )
    assert res["events"] == ["hideCapabilities", "paint", "clear", "showCapabilities"]
    assert res["result"]["ok"] is False
    assert res["statuses"] == [{"text": "Couldn't refresh this conversation. Nothing is lost.", "kind": "warn"}]


def test_a_failed_non_switching_call_stays_silent_as_before():
    """The pre-skeleton behavior for a `full_refresh`/reconnect failure: no
    paint was ever shown, so there is nothing to clear and no fallback to
    paint over whatever the reader was already looking at."""
    res = _node(
        """
        apiImpl = async () => { throw new Error('offline'); };
        loadAndRenderHistory('c1').then((result) => {
          process.stdout.write(JSON.stringify({ events, result }));
        });
        """
    )
    assert res["events"] == []
    assert res["result"]["ok"] is False


# --------------------------------------------------------------------------
# A switch superseded by a newer one while its fetch was in flight
# --------------------------------------------------------------------------


def test_a_superseded_switch_never_clears_or_renders_over_the_newer_screen():
    """Clicking a second conversation while the first is still loading bumps
    `_openGeneration`. The stale response must not clear ITS skeleton (the
    newer call already wiped and repainted #chat-messages at its own entry)
    or render its content on top of what the reader switched to."""
    res = _node(
        """
        apiImpl = async () => {
          _openGeneration += 1; // a second open started before this fetch resolved
          return [{ role: 'user', content: 'stale' }];
        };
        loadAndRenderHistory('c1', { switching: true }).then((result) => {
          process.stdout.write(JSON.stringify({ events, result, rendered: renderedMessages.length }));
        });
        """
    )
    assert res["events"] == ["hideCapabilities", "paint"], "paint from the first call, nothing after the gen check"
    assert res["rendered"] == 0
    assert res["result"] == {"ok": True, "error": None, "count": 0, "superseded": True}


def test_a_superseded_empty_switch_does_not_clear_after_agents_loaded_either():
    """Same race, but landing in the empty-history branch's own `await
    _agentsLoaded` — the second generation check Devin Review asked for."""
    res = _node(
        """
        apiImpl = async () => [];
        let resolveAgents;
        _agentsLoaded = new Promise((r) => { resolveAgents = r; });
        const p = loadAndRenderHistory('c1', { switching: true }).then((result) => {
          process.stdout.write(JSON.stringify({ events, result }));
        });
        setTimeout(() => {
          _openGeneration += 1; // a second open takes over while we wait on agents
          resolveAgents();
        }, 10);
        """
    )
    assert res["events"] == ["hideCapabilities", "paint"], "must not clear/render onto the newer conversation"
    assert res["result"] == {"ok": True, "error": None, "count": 0, "superseded": True}


def test_a_reloaded_attachment_only_turn_keeps_its_text_for_ask_again_and_skips_recall():
    res = _node(
        """
        const raw = '[Attached file: uploads/deck.pptx \u2014 read it from your working directory before answering.]';
        loadAndRenderHistory('c1', { prefetched: [{ role: 'user', content: raw }] })
          .then(() => process.stdout.write(JSON.stringify({ lastUserText, _promptHistory })));
        """
    )
    assert res["lastUserText"].startswith("[Attached file: uploads/deck.pptx")
    assert res["_promptHistory"] == []


def test_a_reloaded_turn_with_text_and_file_recalls_only_the_typed_text():
    res = _node(
        """
        const raw = 'Summarize this\\n\\n[Attached file: uploads/deck.pptx \u2014 read it from your working directory before answering.]';
        loadAndRenderHistory('c1', { prefetched: [{ role: 'user', content: raw }] })
          .then(() => process.stdout.write(JSON.stringify({ lastUserText, _promptHistory })));
        """
    )
    assert "[Attached file" in res["lastUserText"]
    assert res["_promptHistory"] == ["Summarize this"]
