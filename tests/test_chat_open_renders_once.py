"""Opening a conversation paints its transcript ONCE, and the history list
shows only conversations that have something in them.

`openSession` renders history from REST, then arms `_historyRecheckPending`
so the first `ready` frame can reconcile a turn that finished in the
fetch-to-attach gap. That reconciliation used to be a bare
`loadAndRenderHistory`, which wipes `#chat-messages` synchronously and
rebuilds every bubble — so every click on a conversation, and every "+ New
chat", painted the panel twice a few hundred milliseconds apart. That is the
flicker reported against the chat UI. `reconcileHistory` asks first: it
fetches again, compares a fingerprint with what `loadAndRenderHistory` last
drew, and redraws only on a difference.

The second half of the same report — history rows that appear, vanish and
reappear — is the empty session. A row exists the moment "+ New chat" is
clicked, and both renderers drew it as "Untitled chat": it vanished when the
next click archived it, outlived a reload as a ghost, and disappeared minutes
later when the server's empty-session sweep caught up. Both renderers now wait
for the first message (`_showsInRail`), and the row is drawn in when the title
frame or the turn's `done` says there is one.

Static-source + node-executed guards against app/web/static/js/chat.js and
rail_history.js, the same contract style as tests/test_chat_reconnect_lifecycle.py
— there is no headless browser in CI.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path("app/web/static/js/chat.js")
RAIL_JS = Path("app/web/static/js/rail_history.js")


def _chat() -> str:
    return CHAT_JS.read_text(encoding="utf-8")


def _rail() -> str:
    return RAIL_JS.read_text(encoding="utf-8")


def _slice(src: str, start: str, end: str) -> str:
    i = src.index(start)
    return src[i : src.index(end, i)]


def _ready_case() -> str:
    return _slice(_chat(), '    case "ready":', '    case "token":')


def _load_and_render_body() -> str:
    return _slice(
        _chat(), "async function loadAndRenderHistory(chatId, { prefetched = null, switching = false } = {}) {", "\n}\n"
    )


def _reconcile_block() -> str:
    """`_renderedHistory`, `_historyFingerprint` and `reconcileHistory` — the
    three declarations that sit directly above `loadAndRenderHistory`."""
    return _slice(_chat(), "let _renderedHistory = ", "/** Fetch persisted history for ``chatId``")


# --- One paint per open --------------------------------------------------------


def test_the_ready_frame_reconciles_instead_of_reloading():
    """The post-attach recheck must go through the comparing helper. A bare
    `loadAndRenderHistory` here is the double paint."""
    case = _ready_case()
    assert "reconcileHistory(chatId)" in case
    assert "loadAndRenderHistory(" not in case


def test_load_and_render_history_records_what_it_drew():
    """`reconcileHistory` can only skip a redraw against a fingerprint of the
    payload actually on screen — forgotten at the wipe (nothing trustworthy is
    up), recorded right after the fetch that succeeded, never on its error path."""
    body = _load_and_render_body()
    forget = body.index("_renderedHistory = { chatId: null, fingerprint: null };")
    fetch = body.index("await api(`/api/chat/sessions/${chatId}/messages`)")
    record = body.index("_renderedHistory = { chatId, fingerprint: _historyFingerprint(history) };")
    catch = body.index("} catch (err) {")
    assert forget < fetch < record < catch


def test_load_and_render_history_draws_a_payload_it_is_handed():
    """`reconcileHistory` already holds the newer transcript when it decides to
    redraw. Fetching a THIRD time after the wipe meant a transient failure left
    a blank panel where a good transcript had just been received — the payload
    in hand is drawn instead, and only a caller without one fetches."""
    body = _load_and_render_body()
    handed = body.index("history = prefetched;")
    fetched = body.index("history = await api(`/api/chat/sessions/${chatId}/messages`);")
    assert body.index("if (prefetched !== null) {") < handed < fetched
    assert "return loadAndRenderHistory(chatId, { prefetched: history });" in _reconcile_block()


def test_reconcile_helpers_are_declared_above_the_renderer():
    block = _reconcile_block()
    assert "function _historyFingerprint(history)" in block
    assert "async function reconcileHistory(chatId)" in block
    # The redraw it may still decide on is the one renderer, not a copy of it.
    assert "return loadAndRenderHistory(chatId, { prefetched: history });" in block
    # A failed recheck is not evidence against the transcript on screen.
    assert "handleExpiredSession(err);" in block
    assert 'innerHTML = ""' not in block


def _run_reconcile(
    *,
    rendered: dict,
    fetched,
    fetch_throws: bool = False,
    bump_generation_during_fetch: bool = False,
) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    harness = f"""
    "use strict";
    let _openGeneration = 7;
    let _submitCounter = 0;
    let _turnInFlight = false;
    let _localSubmitPending = false;
    const reconcileStillValid = (s) => s.genAtStart === s.genNow && s.markAtStart === s.markNow && !s.turnInFlight && !s.submitPending;
    const reloads = [];
    const handed = [];
    const expired = [];
    function loadAndRenderHistory(chatId, opts) {{
      reloads.push(chatId);
      handed.push(opts && opts.prefetched ? opts.prefetched : null);
      return Promise.resolve({{ ok: true, redrawn: true }});
    }}
    function handleExpiredSession(err) {{ expired.push(String(err && err.message)); return false; }}
    async function api(path) {{
      if ({json.dumps(bump_generation_during_fetch)}) _openGeneration += 1;
      if ({json.dumps(fetch_throws)}) throw new Error("503 Service Unavailable");
      return {json.dumps(fetched)};
    }}
    {_reconcile_block()}
    _renderedHistory = {json.dumps(rendered)};
    (async () => {{
      const res = await reconcileHistory("c1");
      process.stdout.write(JSON.stringify({{ res, reloads, handed, expired }}));
    }})();
    """
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


_TRANSCRIPT = [
    {"id": "m1", "role": "user", "content": "hello", "tool_calls": None},
    {"id": "m2", "role": "assistant", "content": "Hi there.", "tool_calls": [{"name": "x"}]},
]


def _fingerprint_of(history) -> str:
    """Mirror of `_historyFingerprint` — computed through node so the test
    never re-derives the format by hand."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    block = _slice(_chat(), "function _historyFingerprint(history)", "/** The reconciliation `openSession` arms")
    out = subprocess.run(
        [node, "-e", block + f"\nprocess.stdout.write(_historyFingerprint({json.dumps(history)}));"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 0, out.stderr
    return out.stdout


def test_an_unchanged_transcript_is_not_redrawn():
    res = _run_reconcile(
        rendered={"chatId": "c1", "fingerprint": _fingerprint_of(_TRANSCRIPT)},
        fetched=_TRANSCRIPT,
    )
    assert res["reloads"] == []
    assert res["res"]["ok"] is True
    assert res["res"]["unchanged"] is True
    assert res["res"]["count"] == 2


def test_a_turn_that_landed_in_the_gap_is_redrawn():
    grown = _TRANSCRIPT + [{"id": "m3", "role": "assistant", "content": "…and one more thing.", "tool_calls": None}]
    res = _run_reconcile(
        rendered={"chatId": "c1", "fingerprint": _fingerprint_of(_TRANSCRIPT)},
        fetched=grown,
    )
    assert res["reloads"] == ["c1"]
    assert res["res"]["redrawn"] is True
    # …from the payload the recheck already holds, not a third request.
    assert res["handed"] == [grown]


def test_a_message_that_finalized_in_the_gap_is_redrawn():
    """Same rows, longer body — the streamed answer was persisted after the
    REST snapshot caught it mid-way."""
    finalized = [dict(_TRANSCRIPT[0]), dict(_TRANSCRIPT[1], content="Hi there. Here is the full answer.")]
    res = _run_reconcile(
        rendered={"chatId": "c1", "fingerprint": _fingerprint_of(_TRANSCRIPT)},
        fetched=finalized,
    )
    assert res["reloads"] == ["c1"]


def test_a_same_length_rewrite_is_still_a_change():
    """The first cut fingerprinted body LENGTHS, so a replacement of exactly the
    same length was invisible. Bodies are digested now."""
    rewritten = [dict(_TRANSCRIPT[0]), dict(_TRANSCRIPT[1], content="Hi THERE.")]
    assert len(rewritten[1]["content"]) == len(_TRANSCRIPT[1]["content"])
    res = _run_reconcile(
        rendered={"chatId": "c1", "fingerprint": _fingerprint_of(_TRANSCRIPT)},
        fetched=rewritten,
    )
    assert res["reloads"] == ["c1"]


def test_nothing_on_screen_means_redraw():
    """A failed first load left no fingerprint; the recheck is then the load."""
    res = _run_reconcile(rendered={"chatId": None, "fingerprint": None}, fetched=_TRANSCRIPT)
    assert res["reloads"] == ["c1"]


def test_a_fingerprint_of_another_conversation_does_not_count():
    res = _run_reconcile(
        rendered={"chatId": "other", "fingerprint": _fingerprint_of(_TRANSCRIPT)},
        fetched=_TRANSCRIPT,
    )
    assert res["reloads"] == ["c1"]


def test_a_failed_recheck_leaves_the_transcript_alone():
    res = _run_reconcile(
        rendered={"chatId": "c1", "fingerprint": _fingerprint_of(_TRANSCRIPT)},
        fetched=None,
        fetch_throws=True,
    )
    assert res["reloads"] == []
    assert res["res"]["ok"] is False
    assert res["res"]["unchanged"] is True
    # …but an expired login still gets its redirect.
    assert res["expired"] == ["503 Service Unavailable"]


def test_a_superseded_recheck_touches_nothing():
    res = _run_reconcile(
        rendered={"chatId": "c1", "fingerprint": _fingerprint_of(_TRANSCRIPT)},
        fetched=_TRANSCRIPT + [{"id": "m3", "role": "user", "content": "x"}],
        bump_generation_during_fetch=True,
    )
    assert res["reloads"] == []
    assert res["res"]["superseded"] is True


# --- Only conversations with a message get a row ---------------------------------


def test_chat_sidebar_draws_only_conversations_with_messages():
    js = _chat()
    assert "function _showsInRail(s) {" in js
    assert "return s.message_count !== 0 && s.agent_is_default !== false;" in js
    body = _slice(js, "async function loadSidebar() {", "\n}\n")
    assert "const shown = list.filter(_showsInRail);" in body
    # Every rendered path reads the filtered list: pins, the capped rail feed,
    # the topnav date groups and the empty state.
    assert "shown.filter(s => s.pinned)" in body
    assert "shown.filter(s => !s.pinned && !_isBackgroundRun(s)).slice(0, RAIL_RECENT_LIMIT)" in body
    assert "_groupSessionsByDate(shown)" in body
    assert "empty.hidden = shown.length > 0;" in body
    assert 'document.addEventListener("agnes:open-chat"' in js
    # …while the cache keeps every row — titles and agent ids are looked up there.
    assert "_sessionsCache = list;" in body


def test_rail_history_applies_the_same_rule():
    js = _rail()
    body = _slice(js, "function render(sessions) {", "\n  }\n")
    assert "const shown = sessions.filter((s) => s.message_count !== 0 && s.agent_is_default !== false);" in body
    assert "shown.filter((s) => s.pinned)" in body
    assert "shown.filter((s) => !s.pinned)" in body
    assert "emptyEl.hidden = shown.length > 0;" in body
    assert "sessions.filter((s) => s.pinned)" not in body


def test_the_row_arrives_with_the_first_title_or_the_first_finished_turn():
    js = _chat()
    rename = _slice(js, "function applySessionRename(frame) {", "\n}\n")
    assert "if (!li && id === currentChatId) loadSidebar().catch(() => {});" in rename
    done = _slice(js, '    case "done":', '    case "session_participants":')
    assert "!_sidebarRows().some(li => li.dataset.id === currentChatId)" in done
    assert "loadSidebar().catch(() => {});" in done


# --- "+ New chat" lands on the landing, without a detour ------------------------


def test_the_new_chat_gesture_does_not_take_the_landing_down_first():
    """`startNewChatFromGesture` used to open with `hideCapabilities()`. From the
    landing that is the whole flicker: the hero vanished, the composer dropped
    to the foot of an empty panel for the create + sidebar + history round
    trips, then the hero came back. From a thread the call did nothing. The
    recovery path's `showCapabilities()` stays — it is what puts the landing
    back when the create is refused."""
    body = _slice(_chat(), "async function startNewChatFromGesture() {", '$("new-chat")?.addEventListener("click"')
    before_create = body[: body.index("await newChat();")]
    assert "hideCapabilities()" not in before_create
    assert "showCapabilities();" in body[body.index("} catch (err) {") :]


def _new_chat_body() -> str:
    return _slice(_chat(), "async function newChat(agentSlug, artifactId", "\n}\n")


def test_new_chat_draws_the_landing_as_soon_as_the_session_exists():
    """The created session is empty by construction, so its landing is known the
    moment the POST returns — not two round trips later, after
    `loadAndRenderHistory` has wiped the transcript ahead of its own fetch and
    left the composer alone at the bottom. Drawn right after the open is
    started, before the sidebar fetch; skipped for an agent with an authored
    greeting, which the history render shows in place of the hero."""
    body = _new_chat_body()
    create = body.index('await api("/api/chat/sessions"')
    title = body.index("setThreadTitle(null);")
    opened = body.index("openSession(created.id, created.ws_url);")
    show = body.index("showCapabilities();")
    sidebar = body.index("await loadSidebar();")
    assert create < title < opened < show < sidebar
    greeting_guard = body[body.rindex("_agentById(created.agent_id)") : show]
    assert "agent.greeting" in greeting_guard
    # Decided on settled agent data: the `/chat?agent=` deep link reaches this
    # while the agents fetch is still in flight, and an empty cache must not
    # paint the landing for an agent that greets.
    settle = body.index("await _agentsLoaded;")
    assert opened < settle < body.rindex("_agentById(created.agent_id)")


def test_new_chat_makes_the_created_session_current_before_any_further_wait():
    """`openSession`'s synchronous prefix claims `currentChatId` and closes the
    previous socket. It used to run after the sidebar fetch, so for that round
    trip a prompt typed into the new chat's composer was routed to the
    conversation being left. Nothing may be awaited between the create and
    the open — and the cache row the open reads its agent id from has to be
    there first."""
    body = _new_chat_body()
    create = body.index('await api("/api/chat/sessions"')
    create_end = body.index("});", create)
    opened = body.index("openSession(created.id, created.ws_url);")
    assert create_end < opened < body.index("await loadSidebar();")
    assert "await" not in body[create_end:opened]
    cache_row = body.index("_sessionsCache.unshift({")
    assert create_end < cache_row < opened
    assert "message_count: 0," in body[cache_row:opened]


# --- `?agent=` and `?artifact=` deep links spawn ONE session, not two -----------


def _deep_link_init_body() -> str:
    return _slice(
        _chat(),
        "const _agentSlug = _takeAgentSlugFromUrl();",
        "} else if (_dataAppSlug",
    )


def _data_app_deep_link_init_body() -> str:
    return _slice(
        _chat(),
        "} else if (_dataAppSlug",
        "// Chat-driven onboarding",
    )


def test_combined_agent_and_artifact_deep_link_makes_a_single_new_chat_call():
    """`?agent=<slug>&artifact=<id>` used to fire two separate `newChat` calls
    — one per param — both racing to claim `currentChatId` before either
    await landed, so an agent-scoped artifact discussion spawned two
    competing sessions. There is exactly one `newChat(...)` call in this
    block, carrying whichever of the two params is set."""
    body = _deep_link_init_body()
    assert body.count("newChat(") == 1
    call = body.index("newChat(")
    call_args = body[call : body.index(")", call)]
    assert "_agentSlug" in call_args
    assert "_artifactId" in call_args
    # Guarded by the SAME condition, not two independent `if`s.
    assert body.count("!currentChatId && !_hadInitialSession") == 1
    assert body.count("_agentSlug || _artifactId") == 1


def test_data_app_deep_link_makes_a_single_new_chat_call():
    """`?data_app=<slug>` is a separate, mutually exclusive branch (the
    `else if` above only runs when neither an agent nor an artifact param
    claimed the page first) — same one-call, one-guard shape as the
    combined agent/artifact branch, just for its own param."""
    body = _data_app_deep_link_init_body()
    assert body.count("newChat(") == 1
    call = body.index("newChat(")
    call_args = body[call : body.index(")", call)]
    assert "_dataAppSlug" in call_args
    assert body.count("!currentChatId && !_hadInitialSession") == 1


def test_new_chat_sidebar_refresh_failure_does_not_reject():
    """The session is already open (claimed by `openSession`, above) by the
    time `loadSidebar()` runs here. If that refresh rejects and `newChat`
    propagates it, the `/chat?artifact=` deep link's `.catch()` fires even
    though the conversation is live — it skips `_prefillArtifactStarter` and
    shows a failed-start toast for a session that actually opened. The
    sidebar call is wrapped so a refresh failure is swallowed (logged), not
    thrown."""
    body = _new_chat_body()
    opened = body.index("openSession(created.id, created.ws_url);")
    tail = body[opened:]
    assert "try {" in tail
    try_start = tail.index("try {")
    sidebar_call = tail.index("await loadSidebar();")
    catch_clause = tail.index("} catch (err) {", sidebar_call)
    assert try_start < sidebar_call < catch_clause
    assert "await loadSidebar();" not in tail[:try_start]
    assert "await loadSidebar();" not in tail[catch_clause:]


def test_combined_deep_link_drops_the_agent_slug_in_favour_of_the_artifact():
    """With both params, the artifact-discuss profile would replace the named
    agent's persona while keeping its id and scope — an incoherent session.
    The artifact wins and no agent slug is sent."""
    body = _deep_link_init_body()
    assert "newChat(_artifactId ? null : _agentSlug || null, _artifactId || null)" in body
