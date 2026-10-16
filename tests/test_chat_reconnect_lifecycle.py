"""A dropped chat socket recovers on its own, and says nothing while it does.

Connection state is not reported to the reader: while the sandbox is alive,
losing the stream and getting it back is backend bookkeeping. So `ws.onclose`
re-opens the same conversation itself — three attempts, exponential backoff,
silent — and only a recovery that ran out of attempts puts a line on screen.
The schedule and the "stay quiet" rule are mirrored from the Keboola UI chat
(`keboola/ui`, `packages/kai-chat`).

Guards below pin the parts that are easy to break from a distance:

  - the attempt budget and the 1 s / 2 s / 4 s schedule;
  - what refills the budget (an answer that COMPLETED, a submit, a switch to
    another conversation) and what deliberately does not (a socket that merely
    opened, i.e. the `ready` frame — refilling there lets a flapping
    connection retry forever);
  - the close-code branches: a superseded socket does nothing at all, 4404 is
    a rejection that skips the retries, a clean 1000 is nobody's problem, and
    everything else recovers;
  - a recovery already awaiting its ticket, superseded by a submit, must not
    close the replacement socket or spend the budget the submit just reset.

Static-source + node-executed guards against app/web/static/js/chat.js, the
same contract style as tests/test_chat_scroll_follow_ui.py — there is no
headless browser in CI.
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


def _reconnect_block() -> str:
    """The reconnect helpers alone: the two constants sets, the budget, the
    generation, `_resetWsReconnect` and `_scheduleWsReconnect`."""
    js = _read()
    return js[js.index("const WS_RECONNECT_MAX_ATTEMPTS") : js.index("// --- capability empty-state panel")]


def _undelivered_submit_block() -> str:
    """The undelivered-submit tracker and its recovery functions —
    `_pendingUndeliveredSubmits`, `_restoreUndeliveredSubmits`,
    `_settlePendingSubmit`, `_reconcilePendingSubmitsAfterReload` (TEAG-126: "submitted prompts
    silently disappear"). Lives far from `_reconnect_block()` in the source,
    so callers that need both concatenate the two explicitly."""
    js = _read()
    start = js.index("const _pendingUndeliveredSubmits = new Map();")
    end = js.index("/** The turn's running/stopped state,")
    return js[start:end]


def _session_readonly_block() -> str:
    js = _read()
    start = js.index("const _sessionReadOnlyNotices = new Map();")
    return js[start:js.index("function _wsStallDeadline", start)]


def _onclose_body() -> str:
    """`sock.onclose`'s body, from the active-socket guard to its close."""
    js = _read()
    start = js.index("  sock.onclose = (ev) => {")
    return js[start : js.index("\n  };", start)]


def _open_session_body() -> str:
    js = _read()
    return js[js.index("async function openSession(") : js.index("function handleFrame(frame)")]


def _node(script: str) -> dict:
    """Run `script` with the reconnect block in scope and return its JSON."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    harness = (
        # Fake clock: every scheduled retry is recorded and fired on demand.
        "const scheduled = [];\n"
        "const setTimeout = (fn, delay) => { scheduled.push({ fn, delay }); return scheduled.length; };\n"
        "const clearTimeout = (id) => { if (id) scheduled[id - 1].cleared = true; };\n"
        "const statuses = [];\n"
        "const setStatus = (text, kind) => statuses.push({ text, kind });\n"
        # #2156: a spent budget also stops the turn reading as running, since
        # no frame — terminal or otherwise — can arrive on a socket we have
        # given up re-opening. Recorded so the guard below can assert it.
        "const _stopTurnWatcher = () => {};\n"
        "const _turnWatcher = { trackedIds: () => [] };\n"
        "const turnFlags = [];\n"
        "const setTurnInFlight = (on) => turnFlags.push(!!on);\n"
        # Round 13: the fatal exit ends the onboarding turn too.
        "const onboardingNoteTurnEnded = () => {};\n"
        "const opened = [];\n"
        "let currentChatId = 'c1';\n"
        "let ws = null;\n"
        "const lastSeenSeqByChat = new Map();\n"
        "const console = { error: () => {} };\n"
        "let mint = async () => ({ ws_url: '/ws?ticket=t', turn_in_flight: false });\n"
        "const api = (path, init) => mint(path, init);\n"
        "const openSession = async (...args) => { opened.push(args); };\n"
        "const fire = async (i) => { const s = scheduled[i]; if (!s.cleared) await s.fn(); };\n"
        # TEAG-126: `_scheduleWsReconnect`'s exhausted branch now calls the
        # real `_restoreUndeliveredSubmit` — undefined here would break every
        # existing test in this module, so the real implementation (not a
        # stub) rides along. It is a no-op unless a test sets
        # `_pendingUndeliveredSubmit` itself, which none of the tests above
        # this one do.
        "const notes = [];\n"
        "function renderSystemNote(text, tone) { notes.push({ text, tone }); }\n"
        "const _composer = { value: '' };\n"
        "const $ = (id) => (id === 'chat-input' ? _composer : null);\n"
        "function _setComposerText(ta, value) { ta.value = value; }\n"
        "function autosizeComposer() {}\n"
        "const SAY = { undeliveredSubmit: 'UNDELIVERED_SENTINEL' };\n"
        + _reconnect_block()
        + _undelivered_submit_block()
    )
    out = subprocess.run([node, "-e", harness + script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


# --------------------------------------------------------------------------
# The schedule and the budget
# --------------------------------------------------------------------------


def test_three_attempts_on_an_exponential_schedule_then_one_line():
    """1 s, 2 s, 4 s — and the fourth close is the reader's business."""
    res = _node(
        """
        // Four consecutive drops: each scheduled attempt fails to mint.
        mint = async () => { const e = new Error('offline'); throw e; };
        _scheduleWsReconnect('c1');
        await fire(0);
        await fire(1);
        await fire(2);
        process.stdout.write(JSON.stringify({
          delays: scheduled.map(s => s.delay),
          statuses,
          turnFlags,
        }));
        """
    )
    assert res["delays"] == [1000, 2000, 4000], "schedule must be 2^n x 1000 ms, three attempts"
    # The abandoned turn stops reading as running at the same moment (#2156):
    # no terminal frame can reach a socket nobody is re-opening any more.
    assert res["turnFlags"] == [False], "a spent budget must take the activity indicator and Stop button down"
    # Nothing said while retrying; exactly one line once the budget is spent.
    assert res["statuses"] == [
        {
            "text": "Could not get back to this conversation. Send your message again, or reload the page.",
            "kind": "error",
        }
    ]


def test_a_reset_refills_the_budget():
    res = _node(
        """
        mint = async () => { throw new Error('offline'); };
        _scheduleWsReconnect('c1');
        await fire(0);
        await fire(1);
        await fire(2);              // budget spent, error shown
        _resetWsReconnect();        // the reader sends a message
        _scheduleWsReconnect('c1'); // ...and a drop can recover again
        process.stdout.write(JSON.stringify({ delays: scheduled.map(s => s.delay) }));
        """
    )
    assert res["delays"] == [1000, 2000, 4000, 1000], "a reset must restore the first-attempt delay"


def test_open_session_drops_the_replay_watermark_for_every_caller():
    """History and replay are one source or the other, never both.

    `openSession` always reloads the transcript, and a REST row carries no seq
    to advance the watermark with — so a leftover `last_seq` asks the server to
    replay a turn that COMPLETED while we were away, and those frames stream
    into a new bubble on top of the reloaded copy. The reconnect path used to
    drop the watermark for itself; the callers that did not (`ensureWsReady`
    after a drop, switching chats and back) are where the duplicated answer
    came from, so the drop belongs to `openSession`.
    """
    body = _open_session_body()
    assert "lastSeenSeqByChat.delete(chatId);" in body
    # Only correct BECAUSE the reload below it is unconditional.
    assert "await loadAndRenderHistory(chatId, { switching: _switchingSession });" in body
    assert body.index("lastSeenSeqByChat.delete(chatId);") < body.index(
        "await loadAndRenderHistory(chatId, { switching: _switchingSession });"
    ), "drop the watermark before the reload, not after"


def test_a_successful_attempt_reopens_the_same_conversation_with_the_ticket():
    res = _node(
        """
        mint = async () => ({ ws_url: '/ws?ticket=fresh', turn_in_flight: true });
        _scheduleWsReconnect('c1');
        lastSeenSeqByChat.set('c1', 42);
        await fire(0);
        process.stdout.write(JSON.stringify({
          opened,
          statuses,
        }));
        """
    )
    assert res["opened"] == [["c1", "/ws?ticket=fresh", {"reconnecting": True, "turnInFlight": True, "turnStatus": None}]]
    assert res["statuses"] == [], "a recovery that worked says nothing"
    # The replay watermark is not checked here any more: `openSession` is
    # stubbed in this harness, and dropping the watermark is now its job rather
    # than this caller's — see the test below. Asserting it here only ever
    # proved what the stub did.


def test_a_mint_the_server_refuses_outright_fails_fast():
    """404/403/401 on the ticket: no fourth try changes that."""
    res = _node(
        """
        mint = async () => { const e = new Error('404'); e.status = 404; throw e; };
        _scheduleWsReconnect('c1');
        await fire(0);
        process.stdout.write(JSON.stringify({ delays: scheduled.map(s => s.delay), statuses }));
        """
    )
    assert res["delays"] == [1000], "a fatal mint must not schedule another attempt"
    assert res["statuses"][0]["kind"] == "error"


def test_a_transient_mint_failure_keeps_retrying():
    res = _node(
        """
        mint = async () => { const e = new Error('503'); e.status = 503; throw e; };
        _scheduleWsReconnect('c1');
        await fire(0);
        process.stdout.write(JSON.stringify({ delays: scheduled.map(s => s.delay), statuses }));
        """
    )
    assert res["delays"] == [1000, 2000]
    assert res["statuses"] == []


# --------------------------------------------------------------------------
# A recovery superseded mid-flight
# --------------------------------------------------------------------------


def test_a_retry_awaiting_its_ticket_is_invalidated_by_a_submit():
    """The reader submits while the ticket POST is in flight.

    `_resetWsReconnect` cannot cancel that request, and `currentChatId` still
    matches — only the generation tells the stale callback it is stale.
    """
    res = _node(
        """
        let release;
        mint = () => new Promise((r) => { release = () => r({ ws_url: '/ws?stale', turn_in_flight: false }); });
        _scheduleWsReconnect('c1');
        const pending = fire(0);          // starts the mint, then awaits it
        _resetWsReconnect();              // submitUserMessage's refill
        release();
        await pending;
        process.stdout.write(JSON.stringify({
          opened,
          statuses,
          delays: scheduled.map(s => s.delay),
        }));
        """
    )
    assert res["opened"] == [], "a superseded recovery must not re-open (it would close the live socket)"
    assert res["statuses"] == []
    assert res["delays"] == [1000], "and must not spend the budget the submit just reset"


def test_a_superseded_failing_retry_does_not_reschedule():
    res = _node(
        """
        let fail;
        mint = () => new Promise((_, rej) => { fail = () => rej(new Error('offline')); });
        _scheduleWsReconnect('c1');
        const pending = fire(0);
        _resetWsReconnect();
        fail();
        await pending;
        process.stdout.write(JSON.stringify({ delays: scheduled.map(s => s.delay), statuses }));
        """
    )
    assert res["delays"] == [1000]
    assert res["statuses"] == []


def test_a_retry_for_a_conversation_the_reader_left_is_dropped():
    res = _node(
        """
        _scheduleWsReconnect('c1');
        currentChatId = 'c2';
        await fire(0);
        process.stdout.write(JSON.stringify({ opened, statuses }));
        """
    )
    assert res["opened"] == []
    assert res["statuses"] == []


def test_a_socket_that_came_back_by_itself_is_left_alone():
    res = _node(
        """
        _scheduleWsReconnect('c1');
        ws = { readyState: 1 };   // a submit's ensureWsReady got there first
        await fire(0);
        process.stdout.write(JSON.stringify({ opened }));
        """
    )
    assert res["opened"] == []


# --------------------------------------------------------------------------
# The close handler's branches
# --------------------------------------------------------------------------


def test_the_rejection_set_holds_only_codes_a_browser_can_see():
    """4401/4503 are sent BEFORE ws.accept() — a handshake rejection, which
    reaches the browser as an abnormal 1006 and never as the code itself. A
    branch on them would never fire; the ticket HTTP status is where those
    failures are legible, and WS_MINT_FATAL_STATUS is that branch.

    4404 and 4409 (an artifact companion refused at attach/resume,
    app/api/chat.py's ``_close_companion_refused``) are both sent AFTER
    ``ws.accept()`` — the browser sees them as themselves, so a branch on
    them fires."""
    block = _reconnect_block()
    assert "const WS_CLOSE_REJECTED = new Set([4404, 4409]);" in block
    assert "const WS_MINT_FATAL_STATUS = new Set([401, 403, 404]);" in block


# --------------------------------------------------------------------------
# What refills the budget, and what must not
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# Readiness waiters survive a same-session reconnect
# --------------------------------------------------------------------------


def test_an_unresolved_ready_gate_is_bridged_across_a_reconnect():
    """A submit already awaiting `serverReadyPromise` when the socket drops
    must be released by the reconnect's `ready` frame, not left to time out."""
    js = _read()
    fn = js[js.index("function resetServerReady(chatId = null) {") :]
    fn = fn[: fn.index("\n}")]
    assert "!_serverReadySettled" in fn and "chatId === _serverReadyChatId" in fn
    # Both re-arms name the conversation, or there is nothing to compare.
    assert "resetServerReady(chatId);" in _onclose_body()
    assert "resetServerReady(chatId);" in _open_session_body()


def test_a_conversation_switch_never_bridges():
    """Session B's `ready` must not release a submit aimed at session A."""
    js = _read()
    fn = js[js.index("function resetServerReady(chatId = null) {") :]
    fn = fn[: fn.index("\n}")]
    assert "chatId !== null" in fn, "a call that names no conversation must always re-arm"


def test_the_ready_frame_marks_the_gate_settled():
    js = _read()
    frames = js[js.index("function handleFrame(frame)") :]
    ready = frames[frames.index('case "ready":') : frames.index('case "token":')]
    assert "_serverReadySettled = true;" in ready
    assert ready.index("_serverReadySettled = true;") < ready.index("if (resolveServerReady) resolveServerReady();")


# --------------------------------------------------------------------------
# The REST-fetch-to-attach reconciliation
# --------------------------------------------------------------------------
#
# `openSession` always reloads history from REST BEFORE the replacement
# socket attaches, and `last_seq`-based replay is unconditionally dropped for
# every open (see TestOpenSessionDropsTheReplayWatermark above) — so a turn
# that completes and persists in exactly that gap is invisible to both
# recovery paths: the REST snapshot already ran, and there is no replay to
# recover it (a turn STILL in flight at attach time is covered separately, by
# `_seat_sink`'s unconditional turn-buffer resend). `_historyRecheckPending`
# closes that gap: armed on every open, consumed by the very first
# `ready`/`runner_ready` that follows, and — only when that frame says
# nothing is running any more — one more REST fetch (`reconcileHistory`,
# redrawn only if it differs from what is on screen) to pick up whatever
# quietly finished in the gap.


def _ready_case_block() -> str:
    """The same `ready`/`runner_ready` case body
    `test_the_ready_frame_marks_the_gate_settled` reads statically, executed
    here instead — real switch-case labels, so `switch (frame.type) { … }`
    dispatches into it unmodified."""
    js = _read()
    start = js.index('    case "ready":')
    end = js.index('    case "token":', start)
    return js[start:end]


def _run_ready_case(
    frame: dict,
    *,
    history_recheck_pending: bool,
    reattach_guessed_turn: bool = False,
    turn_in_flight_before: bool = False,
    local_submit_pending: bool = False,
    current_chat_id: str | None = "c1",
) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    harness = f"""
    "use strict";
    const historyReloads = [];
    function reconcileHistory(chatId) {{ historyReloads.push(chatId); return Promise.resolve(); }}
    function setStatus() {{}}
    function _stopTurnWatcher() {{}}
    const _turnWatcher = {{ trackedIds: () => [] }};
    let _turnInFlight = {json.dumps(turn_in_flight_before)};
    function setTurnInFlight(on) {{ _turnInFlight = !!on; }}
    let _reattachGuessedTurn = {json.dumps(reattach_guessed_turn)};
    let _historyRecheckPending = {json.dumps(history_recheck_pending)};
    let _localSubmitPending = {json.dumps(local_submit_pending)};
    let _historyRecheckInFlight = null;
    let currentChatId = {json.dumps(current_chat_id)};
    let _serverReadySettled = false;
    let resolveServerReady = null;
    const frame = {json.dumps(frame)};
    (async () => {{
      switch (frame.type) {{
{_ready_case_block()}
      }}
      const wasInFlight = !!_historyRecheckInFlight;
      // Let the reconciliation's own `.finally()` run before we report state.
      await Promise.resolve();
      await Promise.resolve();
      process.stdout.write(JSON.stringify({{
        historyReloads, _historyRecheckPending, _turnInFlight, wasInFlight,
        historyRecheckInFlightAfter: !!_historyRecheckInFlight,
      }}));
    }})();
    """
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_a_turn_that_quietly_finished_in_the_gap_is_reconciled():
    """The attach's own verdict says nothing is running — exactly the state a
    turn leaves behind when it completed and persisted between the REST fetch
    and this socket's attach. That answer is recovered by one more reload."""
    res = _run_ready_case(
        {"type": "ready", "turn_in_flight": False},
        history_recheck_pending=True,
    )
    assert res["historyReloads"] == ["c1"]
    assert res["_historyRecheckPending"] is False


def test_the_reconciliation_records_itself_as_in_flight_then_clears():
    """A submit reaching its own render point while this reload is still
    running has to be able to see it (and wait) — recorded, not just fired.
    Cleared again once the reload settles, so a later submit never waits on
    a reconciliation that has long since finished."""
    res = _run_ready_case(
        {"type": "ready", "turn_in_flight": False},
        history_recheck_pending=True,
    )
    assert res["wasInFlight"] is True
    assert res["historyRecheckInFlightAfter"] is False


def test_a_fresh_submits_own_bubble_is_not_wiped_by_the_recheck():
    """A brand-new chat's first `submitUserMessage` opens the socket, then
    renders the user's bubble and sets `_turnInFlight` true — all synchronously,
    before this `ready` can arrive (`ensureWsReady` only waits for the socket
    to reach OPEN, never for `ready`). The server has not received that
    submit's message yet either way, so its own `ready` genuinely says
    `turn_in_flight: false` — that must not read as "nothing to protect"."""
    res = _run_ready_case(
        {"type": "ready", "turn_in_flight": False},
        history_recheck_pending=True,
        turn_in_flight_before=True,
    )
    assert res["historyReloads"] == []
    # Still consumed — this `ready` was still the one `_historyRecheckPending`
    # was armed for; only the reload it would have triggered is suppressed.
    assert res["_historyRecheckPending"] is False


def test_a_fresh_submit_still_settling_attachments_is_not_wiped_either():
    """`_turnInFlight` doesn't go true until AFTER `submitUserMessage` settles
    any attachments and runs the (network round-trip) onboarding check, both
    AFTER the optimistic bubble is drawn —
    so a `ready` landing in that window saw `_turnInFlight` still false and
    the earlier guard alone still wiped it. `_localSubmitPending`, armed
    before `ensureWsReady()` can even open the socket, covers exactly this
    gap."""
    res = _run_ready_case(
        {"type": "ready", "turn_in_flight": False},
        history_recheck_pending=True,
        turn_in_flight_before=False,
        local_submit_pending=True,
    )
    assert res["historyReloads"] == []
    assert res["_historyRecheckPending"] is False


def test_a_wrongly_guessed_reattach_still_gets_reconciled():
    """The ticket's pre-socket guess set `_turnInFlight` true for a turn this
    `ready` now proves already finished — the reattach-guess correction above
    clears it before this check runs, so a real gap is still recovered
    instead of being mistaken for a fresh submit's own bubble."""
    res = _run_ready_case(
        {"type": "ready", "turn_in_flight": False},
        history_recheck_pending=True,
        reattach_guessed_turn=True,
        turn_in_flight_before=True,
    )
    assert res["historyReloads"] == ["c1"]
    assert res["_turnInFlight"] is False


def test_a_turn_still_running_at_attach_is_left_to_the_turn_buffer():
    """`turn_in_flight: true` means `_seat_sink` already queued the whole
    in-flight turn buffer into this socket — reloading now would wipe the
    streaming bubble that buffer just started painting."""
    res = _run_ready_case(
        {"type": "ready", "turn_in_flight": True},
        history_recheck_pending=True,
    )
    assert res["historyReloads"] == []
    # Consumed either way — a later, unrelated `ready` (a resume-from-pause
    # broadcast, e.g.) must not retrigger this reconciliation.
    assert res["_historyRecheckPending"] is False


def test_the_recheck_fires_only_once_per_open():
    """A second `ready` this tab was never gated for — the flag was already
    consumed by the first — must not reload history again."""
    res = _run_ready_case(
        {"type": "ready", "turn_in_flight": False},
        history_recheck_pending=False,
    )
    assert res["historyReloads"] == []


def test_the_recheck_never_fires_for_no_current_chat():
    """`currentChatId` cleared out from under the reply (e.g. a restore
    failure tore the session down) must not reload a chat nobody is on."""
    res = _run_ready_case(
        {"type": "ready", "turn_in_flight": False},
        history_recheck_pending=True,
        current_chat_id=None,
    )
    assert res["historyReloads"] == []


def test_open_session_arms_the_recheck_for_every_open():
    body = _open_session_body()
    assert "_historyRecheckPending = true;" in body
    # Armed alongside the same-purpose reattach guess, before the socket is
    # created — so it is in place before any `ready` frame can possibly beat
    # it there.
    assert body.index("_historyRecheckPending = true;") < body.index("ws = new WebSocket(")


def _submit_user_message_head() -> str:
    """`submitUserMessage`, from its signature to the real turn-start —
    covers both `_localSubmitPending` writes and everything that can
    possibly run between them (the connection-failure return, attachment
    settlement, the onboarding await)."""
    js = _read()
    start = js.index("async function submitUserMessage(text, {")
    end = js.index("onboardingNoteTurnStarted();", start)
    return js[start:end]


def test_submit_arms_local_submit_pending_right_before_the_bubble_it_protects():
    """Arming the flag any earlier — before `ensureWsReady()`, during
    attachment settlement — has nothing of THIS submit on screen yet to
    protect, and wrongly suppresses the reconciliation for a genuinely
    disconnected chat's own reconnect (a turn that finished while it was
    away, which that `ready` exists to recover)."""
    head = _submit_user_message_head()
    assert "_localSubmitPending = true;" in head
    arm_pos = head.index("_localSubmitPending = true;")
    # After the socket is confirmed ready and any attachments are settled —
    render_pos = head.index('if (echo) renderMessage({ role: "user", content: text });')
    assert head.index("await ensureWsReady(") < arm_pos
    if "await ChatAttachments.settle(pendingAttachments);" in head:
        assert head.index("await ChatAttachments.settle(pendingAttachments);") < arm_pos
    # — and immediately before the render it exists to protect, not later.
    assert arm_pos < render_pos
    assert render_pos - arm_pos < 400  # the render is the very next statement


def test_submit_waits_for_an_in_flight_reconciliation_before_rendering():
    """The reverse race: the reconciliation reload can already be running —
    it wipes `#chat-messages` synchronously, the instant it starts — when a
    submit reaches its own render point. Awaiting it first (scoped to the
    SAME chat) is what keeps the bubble from landing in that empty container
    ahead of the reconciled history."""
    head = _submit_user_message_head()
    assert "await _historyRecheckInFlight.promise;" in head
    wait_pos = head.index("await _historyRecheckInFlight.promise;")
    arm_pos = head.index("_localSubmitPending = true;")
    assert wait_pos < arm_pos
    # Scoped to this chat — a reconciliation for a conversation the reader
    # has switched away from is not this submit's to wait on.
    assert "_historyRecheckInFlight.chatId === currentChatId" in head


def test_submit_re_hides_capabilities_after_an_awaited_reconciliation():
    """An empty reconciliation result calls `showCapabilities()` — step 1 of
    this same submit already hid it, but that was before the wait above, and
    rendering the bubble below doesn't hide it again on its own."""
    head = _submit_user_message_head()
    wait_block = head[
        head.index("if (_historyRecheckInFlight && _historyRecheckInFlight.chatId === currentChatId) {") : head.index(
            "_localSubmitPending = true;"
        )
    ]
    assert "await _historyRecheckInFlight.promise;" in wait_block
    assert "hideCapabilities();" in wait_block
    assert wait_block.index("await _historyRecheckInFlight.promise;") < wait_block.index("hideCapabilities();")


def test_submit_does_not_touch_it_on_a_connection_failure():
    """Nothing was ever drawn on this path, so the flag has nothing to
    protect — and must stay untouched, so the reconciliation stays free to
    recover an unrelated turn that finished while this reconnect attempt was
    still in flight."""
    head = _submit_user_message_head()
    catch_start = head.index("} catch (err) {")
    catch_end = head.index("return;", catch_start)
    assert "_localSubmitPending" not in head[catch_start:catch_end]


def test_submit_clears_it_once_the_turn_is_genuinely_tracked():
    # The very next statement after the real `setTurnInFlight(true, ...)` —
    # `_turnInFlight` itself is the guard from this point on (see the `ready`
    # case), so this is the last place the flag needs to still be true.
    assert (
        "setTurnInFlight(true, { immediate: true });\n"
        "  // `_turnInFlight` now stands in for it on the reconciliation guard above.\n"
        "  _localSubmitPending = false;"
    ) in _submit_user_message_head()


# --------------------------------------------------------------------------
# A submit already on the wire (TEAG-126: "submitted prompts silently
# disappear")
# --------------------------------------------------------------------------
#
# `submitUserMessage` clears the composer synchronously and draws the user
# bubble before `ws.send`. The server answers every submit — an ack once the
# row is persisted, a nack for a refusal, an error frame naming it for a
# failure — and only those, matched by the submit's client_msg_id, end its
# tracking. A submit still outstanding when the socket is lost is settled
# against the server's own rows after the reload, or — once the reconnect
# budget is spent — shown as NOT SENT: its bubble stays, with a Resend that
# keeps the original id and a Discard. The composer is never touched (Devin
# Review on #2701, round 6: text put back there merged with the next draft
# and lost the id that makes a resend safe). `_pendingUndeliveredSubmits`
# and its helpers are what tell "delivered" from "never arrived".

# A minimal DOM: enough for `_markUnsent` (createElement, classList, a
# class-selector querySelector, append/appendChild, remove) and for the
# `#chat-messages` lookups the echo and the re-render use.
_DOM_STUB = (
    "function _mkEl(tag) {\n"
    "  const el = { tag, className: '', textContent: '', isConnected: true, parent: null, children: [], handlers: {}, disabled: false, dataset: {} };\n"
    "  const has = (n, cls) => String(n.className || '').split(' ').includes(cls);\n"
    "  el.classList = {\n"
    "    add(c) { if (!has(el, c)) el.className = (el.className + ' ' + c).trim(); },\n"
    "    remove(c) { el.className = el.className.split(' ').filter((x) => x !== c).join(' '); },\n"
    "    contains(c) { return has(el, c); },\n"
    "  };\n"
    "  el.appendChild = (c) => { el.children.push(c); c.parent = el; return c; };\n"
    "  el.append = (...cs) => cs.forEach((c) => el.appendChild(c));\n"
    "  const walk = (n, cls, out) => { for (const c of n.children) { if (has(c, cls)) out.push(c); walk(c, cls, out); } return out; };\n"
    '  const attr = (sel) => { const m = /^\\[data-message-id="(.*)"\\]$/.exec(sel); return m ? m[1] : null; };\n'
    "  el.querySelector = (sel) => { const id = attr(sel); if (id !== null) return el.children.find((c) => c.dataset.messageId === id) || null; return walk(el, sel.replace(/^\\./, ''), [])[0] || null; };\n"
    "  el.querySelectorAll = (sel) => { const classes = sel.split('.').filter(Boolean); return el.children.filter((c) => classes.every((k) => has(c, k))); };\n"
    "  el.addEventListener = (evt, fn) => { el.handlers[evt] = fn; };\n"
    "  el.click = () => el.handlers.click && el.handlers.click();\n"
    "  el.remove = () => { el.isConnected = false; if (el.parent) el.parent.children = el.parent.children.filter((c) => c !== el); };\n"
    "  return el;\n"
    "}\n"
    "const document = { createElement: _mkEl };\n"
    "const messages = _mkEl('div');\n"
    "const composer = { value: '' };\n"
    "const $ = (id) => (id === 'chat-input' ? composer : id === 'chat-messages' ? messages : null);\n"
    "function _bubble(text, id) {\n"
    "  const el = _mkEl('article'); el.className = 'msg msg-user'; el.text = text;\n"
    "  if (id) el.dataset.messageId = id;\n"
    "  const b = _mkEl('div'); b.className = 'msg-bubble'; el.appendChild(b);\n"
    "  messages.appendChild(el); return el;\n"
    "}\n"
    # Like the real one: one persisted row, one bubble — a row already on
    # screen is not drawn twice.
    'function renderMessage(m) { if (m.id && messages.querySelector(`[data-message-id="${m.id}"]`)) return; _bubble(m.content, m.id); }\n'
    "const _attrValue = (v) => String(v);\n"
    "function _setComposerText(ta, value) { ta.value = value; }\n"
    "function autosizeComposer() {}\n"
    "const notes = [];\n"
    "function renderSystemNote(text, tone) { notes.push({ text, tone }); }\n"
    "const SAY = { undeliveredSubmit: 'UNDELIVERED_SENTINEL' };\n"
    # #2951: the extracted frame and submit paths start, tag and cancel web
    # journey timers. Their measurement is web/gates/chat-journeys.spec.ts's
    # job, so here they are inert.
    "function _journeyStart() {}\n"
    "function _journeyTag() {}\n"
    "function _journeyCancel() {}\n"
    "function _journeyMark() {}\n"
    "function _journeyEndAfterPaint() {}\n"
    # What a test reads back: the transcript in order (text, marked not sent,
    # carrying the Resend/Discard row) and which submits are flagged unsent.
    "const screen = () => messages.children.map((c) => ({ text: c.text, unsent: c.classList.contains('is-unsent'), row: !!c.querySelector('.msg-unsent'), id: c.dataset.messageId || null }));\n"
    "const unsent = () => [..._pendingUndeliveredSubmits.entries()].filter(([, p]) => p.unsent).map(([id]) => id);\n"
    "const button = (i, which) => messages.children[i].querySelector(`.msg-unsent__${which}`);\n"
)

_REPORT = (
    "{ composerValue: composer.value, notes, pending: [..._pendingUndeliveredSubmits.keys()], fetched,"
    " unsent: unsent(), screen: screen() }"
)


def _run_undelivered(
    script: str,
    *,
    initial_pending: dict | None,
    fetch_rows=None,
    fetch_fails: bool = False,
    fetch_status: int | None = None,
    bubbles: bool = False,
) -> dict:
    """`initial_pending` maps client_msg_id -> entry; with `bubbles` each entry
    with text also gets its optimistic bubble on screen (without, the entries
    are what a transcript wipe leaves: tracked, no element). `fetch_rows` is
    what the stubbed `api("…/messages?after_id=")` answers (a list of rows);
    `fetch_fails` makes it throw, `fetch_status` makes it throw the way
    `api()` does for that HTTP status. The URL of every lookup is recorded in
    `fetched`; `sessionStorage` is an in-memory stub (`storage`), and
    `handleExpiredSession` records what it was handed (`expired`)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    pending_lines = "".join(
        f"_pendingUndeliveredSubmits.set({json.dumps(k)}, {{ ...{json.dumps(v)}, "
        + (f"el: _bubble({json.dumps(v.get('text', ''))}) " if bubbles and v.get("text") else "")
        + "});\n"
        for k, v in (initial_pending or {}).items()
    )
    if fetch_status is not None:
        fetch_stub = (
            f"async function api(url) {{ fetched.push(url); const e = new Error('{fetch_status} nope');"
            f" e.status = {fetch_status}; throw e; }}\n"
        )
    elif fetch_fails:
        fetch_stub = "async function api(url) { fetched.push(url); throw new Error('offline'); }\n"
    else:
        fetch_stub = f"async function api(url) {{ fetched.push(url); return {json.dumps(fetch_rows or [])}; }}\n"
    harness = (
        '"use strict";\n'
        "let currentChatId = 'c1';\n"
        "const currentUserEmail = 'alice@x';\n" + _DOM_STUB + "const storage = new Map();\n"
        "const sessionStorage = { getItem: (k) => (storage.has(k) ? storage.get(k) : null),"
        " setItem: (k, v) => storage.set(k, String(v)), removeItem: (k) => storage.delete(k) };\n"
        "const expired = [];\n"
        "function handleExpiredSession(err) { expired.push(err && err.status); return true; }\n"
        "const fetched = [];\n" + fetch_stub + _undelivered_submit_block() + pending_lines + script
    )
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


_RECONCILE = (
    "(async () => {\n"
    "  await _reconcilePendingSubmitsAfterReload(CHAT);\n"
    f"  process.stdout.write(JSON.stringify({_REPORT}));\n"
    "})();\n"
)


def test_an_undelivered_submit_survives_a_reconnect_shown_as_not_sent_with_a_note():
    """`openSession` calls `_reconcilePendingSubmitsAfterReload` right after
    the history reload; the server's rows after the last message this tab
    had seen do NOT contain the submit — it never landed. The reload wiped
    its bubble, so it is drawn again, marked, with Resend and Discard; the
    entry stays tracked (flagged) and the composer is untouched."""
    res = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "did this ever send?", "afterMessageId": "m9"}},
        fetch_rows=[
            {"role": "user", "content": "an older, already-answered message"},
            {"role": "assistant", "content": "…"},
        ],
    )
    assert res["screen"] == [{"text": "did this ever send?", "unsent": True, "row": True, "id": None}]
    assert res["unsent"] == ["s1"]
    assert res["pending"] == ["s1"]
    assert res["composerValue"] == ""
    assert res["notes"] == [{"text": "UNDELIVERED_SENTINEL", "tone": "warn"}]
    assert res["fetched"] == ["/api/chat/sessions/c1/messages?after_id=m9"]


def test_a_delivered_submit_is_settled_after_a_reconnect():
    """The rows after the tab's last known message DO contain the submit —
    it landed. Settled, no note; and since the transcript on screen (drawn
    from an earlier snapshot) does not show the row, the row is drawn."""
    res = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "did this ever send?", "afterMessageId": "m9"}},
        fetch_rows=[{"id": "m10", "role": "user", "content": "did this ever send?"}],
    )
    assert res["screen"] == [{"text": "did this ever send?", "unsent": False, "row": False, "id": "m10"}]
    assert res["notes"] == []
    assert res["pending"] == []


def test_a_row_that_landed_between_the_history_load_and_the_lookup_stays_visible():
    """Devin Review on #2701, round 8: the reconnect's transcript comes from
    an EARLIER snapshot than the lookup; a row persisted between the two
    was settled — bubble gone — but never drawn, and no frame draws a user
    row, so the message vanished until the next reload. The optimistic
    bubble still on screen becomes the row (unmarked, stamped with its id);
    a bubble the reload wiped is replaced by drawing the row; a row the
    transcript already shows is drawn no second time."""
    row = {"id": "m10", "role": "user", "content": "hello", "sender_email": "alice@x", "client_msg_id": "s1"}
    bubble_kept = _run_undelivered(
        "_restoreUndeliveredSubmits('c1');\n" + _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "hello", "afterMessageId": "m9"}},
        bubbles=True,
        fetch_rows=[row],
    )
    assert bubble_kept["pending"] == []
    assert bubble_kept["screen"] == [{"text": "hello", "unsent": False, "row": False, "id": "m10"}]
    wiped = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "hello", "afterMessageId": "m9"}},
        fetch_rows=[row],
    )
    assert wiped["screen"] == [{"text": "hello", "unsent": False, "row": False, "id": "m10"}]
    already_shown = _run_undelivered(
        "renderMessage({ id: 'm10', role: 'user', content: 'hello' });\n"  # the reload drew it
        + _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "hello", "afterMessageId": "m9"}},
        fetch_rows=[row],
    )
    assert already_shown["pending"] == []
    assert already_shown["screen"] == [{"text": "hello", "unsent": False, "row": False, "id": "m10"}]
    # …and a leftover not-sent bubble for a row the reload drew comes down.
    leftover = _run_undelivered(
        "_restoreUndeliveredSubmits('c1');\n"
        "renderMessage({ id: 'm10', role: 'user', content: 'hello' });\n" + _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "hello", "afterMessageId": "m9"}},
        bubbles=True,
        fetch_rows=[row],
    )
    assert leftover["screen"] == [{"text": "hello", "unsent": False, "row": False, "id": "m10"}]


def test_a_repeated_prompt_is_judged_by_the_rows_after_the_tabs_last_message():
    """Devin Review on #2701: the transcript's tail reads "continue" because
    an OLDER "continue" is there, and past 500 rows the page's tail is not
    even the conversation's. The lookup is keyed by `after_id` — only rows
    persisted after the last message this tab had seen count."""
    lost = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "continue", "afterMessageId": "m500"}},
        fetch_rows=[],  # nothing after m500 — the older "continue" is before it
    )
    assert lost["unsent"] == ["s1"]
    assert lost["fetched"] == ["/api/chat/sessions/c1/messages?after_id=m500"]
    landed = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "continue", "afterMessageId": "m500"}},
        fetch_rows=[{"id": "m501", "role": "user", "content": "continue"}],
    )
    assert landed["pending"] == []
    assert landed["screen"] == [{"text": "continue", "unsent": False, "row": False, "id": "m501"}]


def test_several_outstanding_submits_are_settled_in_send_order():
    """Devin Review on #2701: a single variable could only ever restore the
    newest submit. Two on the wire, one landed: the landed one is done, the
    other is shown as not sent."""
    res = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={
            "sA": {"chatId": "c1", "text": "A", "afterMessageId": "m1"},
            "sB": {"chatId": "c1", "text": "B", "afterMessageId": "m1"},
        },
        fetch_rows=[{"id": "m2", "role": "user", "content": "A"}, {"role": "assistant", "content": "…"}],
    )
    assert res["unsent"] == ["sB"]
    assert res["pending"] == ["sB"]
    assert res["screen"] == [
        {"text": "A", "unsent": False, "row": False, "id": "m2"},
        {"text": "B", "unsent": True, "row": True, "id": None},
    ]
    assert res["notes"] == [{"text": "UNDELIVERED_SENTINEL", "tone": "warn"}]


def test_a_failed_lookup_shows_everything_as_not_sent_rather_than_losing_it():
    res = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "did this ever send?", "afterMessageId": None}},
        fetch_fails=True,
    )
    assert res["unsent"] == ["s1"]
    assert res["screen"] == [{"text": "did this ever send?", "unsent": True, "row": True, "id": None}]
    assert res["fetched"] == ["/api/chat/sessions/c1/messages"]


def test_recover_after_reload_ignores_a_pending_submit_for_another_chat():
    """A reconnect for chat B must not resurrect chat A's stale submit — the
    reader may already be looking at a different conversation. The entry
    stays for chat A's next open."""
    res = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c2'"),
        initial_pending={"s1": {"chatId": "c1", "text": "chat A's own draft", "afterMessageId": None}},
        fetch_rows=[],
    )
    assert res["screen"] == []
    assert res["notes"] == []
    assert res["pending"] == ["s1"]
    assert res["unsent"] == []
    assert res["fetched"] == []


def test_a_not_sent_submit_leaves_the_composer_and_the_newer_draft_alone():
    """Devin Review on #2701, round 6: the reader had started typing the next
    message while the first was still on the wire. Putting the lost text
    back in FRONT of that draft (round 3's answer) merged the two into one
    send that matched no restored unit — a new id, so a late landing of the
    original made a second row. The lost submit now stays where it was, as
    a not-sent bubble with its own Resend; the draft is never touched."""
    res = _run_undelivered(
        "composer.value = 'also compare regions';\n"
        "_restoreUndeliveredSubmits('c1');\n"
        f"process.stdout.write(JSON.stringify({_REPORT}));\n",
        initial_pending={"s1": {"chatId": "c1", "text": "summarize the quarterly report", "afterMessageId": None}},
        bubbles=True,
    )
    assert res["composerValue"] == "also compare regions"
    assert res["screen"] == [{"text": "summarize the quarterly report", "unsent": True, "row": True, "id": None}]
    assert res["unsent"] == ["s1"]
    assert res["notes"] == [{"text": "UNDELIVERED_SENTINEL", "tone": "warn"}]
    # Said once: a second give-up on the same submits (a further reconnect
    # that fails again) re-marks silently.
    again = _run_undelivered(
        "_restoreUndeliveredSubmits('c1');\n"
        "_restoreUndeliveredSubmits('c1');\n"
        f"process.stdout.write(JSON.stringify({_REPORT}));\n",
        initial_pending={"s1": {"chatId": "c1", "text": "hello", "afterMessageId": None}},
        bubbles=True,
    )
    assert again["notes"] == [{"text": "UNDELIVERED_SENTINEL", "tone": "warn"}]
    assert again["screen"] == [{"text": "hello", "unsent": True, "row": True, "id": None}]


def test_settling_without_an_id_spares_a_submit_waiting_on_the_reader():
    """An unnamed answer (an older server) takes every submit still in
    flight as answered — but one already shown as not sent is waiting on
    the reader's Resend, not on the server, and keeps its bubble."""
    res = _run_undelivered(
        "_restoreUndeliveredSubmits('c1', { only: 'sA' });\n"
        "_settlePendingSubmit('c1');\n"
        f"process.stdout.write(JSON.stringify({_REPORT}));\n",
        initial_pending={
            "sA": {"chatId": "c1", "text": "A", "afterMessageId": None},
            "sB": {"chatId": "c1", "text": "B", "afterMessageId": None},
        },
        bubbles=True,
    )
    assert res["pending"] == ["sA"]
    assert res["unsent"] == ["sA"]


def test_a_collaborators_identical_prompt_does_not_settle_this_tabs_submit():
    """Devin Review on #2701, round 4: shared-session rows carry
    sender_email; only this reader's own rows can be this tab's submits."""
    bobs = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "continue", "afterMessageId": "m9"}},
        fetch_rows=[{"role": "user", "content": "continue", "sender_email": "bob@x"}],
    )
    assert bobs["unsent"] == ["s1"], "Bob's row is not Alice's submit"
    mine = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "continue", "afterMessageId": "m9"}},
        fetch_rows=[{"role": "user", "content": "continue", "sender_email": "alice@x"}],
    )
    assert mine["pending"] == []


def test_a_row_is_matched_by_its_submit_id_first_and_by_text_only_without_one():
    """Devin Review on #2701, round 6: two tabs of one reader, same
    conversation, same words after the same last row — tab A's row settled
    tab B's lost submit, which was never shown as not sent. The server now
    keeps the submit id on the row (`client_msg_id`, migration 0133): a row
    naming another id is another tab's whatever its text; a row naming THIS
    id is this submit; a row with no id (an older server, the frozen DuckDB
    backend) is judged by text as before."""
    other_tab = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"sB": {"chatId": "c1", "text": "continue", "afterMessageId": "m9"}},
        fetch_rows=[{"role": "user", "content": "continue", "sender_email": "alice@x", "client_msg_id": "sA"}],
    )
    assert other_tab["unsent"] == ["sB"], "tab A's identical prompt is not tab B's submit"
    by_id = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"sB": {"chatId": "c1", "text": "continue", "afterMessageId": "m9"}},
        fetch_rows=[{"role": "user", "content": "continue", "sender_email": "alice@x", "client_msg_id": "sB"}],
    )
    assert by_id["pending"] == []
    unnamed_row = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"sB": {"chatId": "c1", "text": "continue", "afterMessageId": "m9"}},
        fetch_rows=[
            {"role": "user", "content": "continue", "sender_email": "alice@x", "client_msg_id": "sA"},
            {"role": "user", "content": "continue", "sender_email": "alice@x", "client_msg_id": None},
        ],
    )
    assert unnamed_row["pending"] == [], "the row without an id still counts by text"
    # The server hands the id out for the caller's own rows only.
    api_src = Path("app/api/chat.py").read_text(encoding="utf-8")
    assert '"client_msg_id": _own_client_msg_id(m, user),' in api_src


def test_a_submit_sent_during_the_lookup_is_left_to_its_own_ack():
    """Devin Review on #2701, round 4: the give-up after the lookup must
    cover only the entries the lookup snapshotted — a submit sent on the
    new socket meanwhile is live, its ack still coming."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    harness = (
        '"use strict";\n'
        "let currentChatId = 'c1';\n"
        "const currentUserEmail = 'alice@x';\n" + _DOM_STUB + "const fetched = [];\n"
        "async function api(url) {\n"
        "  fetched.push(url);\n"
        "  _pendingUndeliveredSubmits.set('sNew', { chatId: 'c1', text: 'sent meanwhile', el: _bubble('sent meanwhile'), afterMessageId: 'm9' });\n"
        "  return [];\n"
        "}\n"
        + _undelivered_submit_block()
        + "_pendingUndeliveredSubmits.set('sOld', { chatId: 'c1', text: 'lost one', afterMessageId: 'm9' });\n"
        + _RECONCILE.replace("CHAT", "'c1'")
    )
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout)
    assert res["unsent"] == ["sOld"]
    assert res["pending"] == ["sOld", "sNew"]
    assert res["screen"] == [
        {"text": "sent meanwhile", "unsent": False, "row": False, "id": None},
        {"text": "lost one", "unsent": True, "row": True, "id": None},
    ]


def test_a_lookup_that_returns_after_a_chat_switch_settles_nothing_on_screen():
    """Devin Review on #2701, round 10: settling draws into the transcript on
    screen, and the reader may have opened another conversation while the
    lookup was out. A stale answer changes nothing — the entries keep
    waiting for their own chat's next open — in the reconciliation and in
    the post-wipe redraw alike."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    for script in (
        "(async () => { await _reconcilePendingSubmitsAfterReload('c1'); "
        f"process.stdout.write(JSON.stringify({_REPORT})); }})();\n",
        "_restoreUndeliveredSubmits('c1', { only: 's1', note: false });\n"
        "messages.children.slice().forEach((c) => c.remove());\n"
        "(async () => { await _redrawUnsentSubmits('c1'); "
        f"process.stdout.write(JSON.stringify({_REPORT})); }})();\n",
    ):
        harness = (
            '"use strict";\n'
            "let currentChatId = 'c1';\n"
            "const currentUserEmail = 'alice@x';\n" + _DOM_STUB + "const fetched = [];\n"
            "async function api(url) {\n"
            "  fetched.push(url);\n"
            "  currentChatId = 'c2';\n"  # the reader switched while the lookup was out
            "  return [{ id: 'm10', role: 'user', content: 'lost one', sender_email: 'alice@x', client_msg_id: 's1' }];\n"
            "}\n"
            + _undelivered_submit_block()
            + "_pendingUndeliveredSubmits.set('s1', { chatId: 'c1', text: 'lost one', afterMessageId: 'm9' });\n"
            + script
        )
        out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
        assert out.returncode == 0, out.stderr
        res = json.loads(out.stdout)
        assert res["pending"] == ["s1"], script
        assert res["screen"] == [], "nothing of chat A is drawn into chat B"
        assert res["notes"] == []


def test_the_tracker_survives_a_page_refresh():
    """Devin Review on #2701, round 10: the tracker was memory-only, so a
    manual refresh lost every unresolved submit. Entries are mirrored per
    conversation into sessionStorage on every change and rehydrated on the
    next open of that conversation, ahead of the reconciliation — which then
    settles the ones that landed and marks the rest "Not sent" again under
    their original ids."""
    stored = _run_undelivered(
        "_restoreUndeliveredSubmits('c1', { only: 'sB' });\n"
        "const afterMark = storage.get('agnes-chat-pending:c1');\n"
        "_discardUnsentSubmit('sB');\n"
        "const afterDiscard = storage.get('agnes-chat-pending:c1');\n"
        "_settlePendingSubmit('c1', 'sA');\n"
        "process.stdout.write(JSON.stringify({ afterMark, afterDiscard, afterSettle: storage.get('agnes-chat-pending:c1') || null }));\n",
        initial_pending={
            "sA": {"chatId": "c1", "text": "A", "afterMessageId": "m9"},
            "sB": {"chatId": "c1", "text": "B", "afterMessageId": "m9"},
        },
        bubbles=True,
    )
    assert json.loads(stored["afterMark"]) == [
        {"id": "sA", "text": "A", "afterMessageId": "m9", "unsent": False},
        {"id": "sB", "text": "B", "afterMessageId": "m9", "unsent": True},
    ]
    assert json.loads(stored["afterDiscard"]) == [{"id": "sA", "text": "A", "afterMessageId": "m9", "unsent": False}]
    assert stored["afterSettle"] is None, "nothing left: the key goes"
    # The refresh: a fresh page, an empty tracker, the same sessionStorage.
    refreshed = _run_undelivered(
        "storage.set('agnes-chat-pending:c1', JSON.stringify(["
        " { id: 'sA', text: 'A', afterMessageId: 'm9', unsent: false },"
        " { id: 'sB', text: 'B', afterMessageId: 'm9', unsent: true },"
        " { id: 'sC', text: 'C', afterMessageId: 'm9', unsent: false } ]));\n"
        "_rehydratePendingSubmits('c1');\n"
        "const rehydrated = [..._pendingUndeliveredSubmits.entries()].map(([id, p]) => [id, p.chatId, p.text, p.afterMessageId, !!p.unsent, p.el]);\n"
        "(async () => {\n"
        "  await _reconcilePendingSubmitsAfterReload('c1');\n"
        f"  process.stdout.write(JSON.stringify({{ ...{_REPORT}, rehydrated, stored: storage.get('agnes-chat-pending:c1') }}));\n"
        "})();\n",
        initial_pending=None,
        fetch_rows=[{"id": "m10", "role": "user", "content": "A", "sender_email": "alice@x", "client_msg_id": "sA"}],
    )
    assert refreshed["rehydrated"] == [
        ["sA", "c1", "A", "m9", False, None],
        ["sB", "c1", "B", "m9", True, None],
        ["sC", "c1", "C", "m9", False, None],
    ]
    assert refreshed["fetched"] == ["/api/chat/sessions/c1/messages?after_id=m9"]
    assert refreshed["pending"] == ["sB", "sC"], "sA landed while the page was away"
    assert refreshed["screen"] == [
        {"text": "A", "unsent": False, "row": False, "id": "m10"},
        {"text": "B", "unsent": True, "row": True, "id": None},
        {"text": "C", "unsent": True, "row": True, "id": None},
    ]
    # One note, for sC (in flight when the page went away); sB was already
    # not sent and is redrawn silently.
    assert refreshed["notes"] == [{"text": "UNDELIVERED_SENTINEL", "tone": "warn"}]
    assert json.loads(refreshed["stored"]) == [
        {"id": "sB", "text": "B", "afterMessageId": "m9", "unsent": True},
        {"id": "sC", "text": "C", "afterMessageId": "m9", "unsent": True},
    ]
    js = _read()
    assert "  _rehydratePendingSubmits(chatId);\n  void _reconcilePendingSubmitsAfterReload(chatId);\n" in js
    submit = js[js.index("async function submitUserMessage(") :]
    # The in-flight entry after the send (the last `.set`; the first is the
    # never-left helper's) is mirrored at once.
    after_set = submit[submit.rindex("_pendingUndeliveredSubmits.set(submitId, {") :]
    assert "_persistPendingSubmits(submitChatId);" in after_set[:300]


def test_a_row_the_reconciliation_redrew_before_the_send_is_not_this_submit():
    """Round 17: the transcript ended at m10 when "continue" was submitted;
    while its attachment settled, the history reconciliation redrew an OLDER
    persisted "continue" as m11, and the send never happened. On a backend
    that keeps no message identity the recovery matches by text among the
    rows after the anchor — with the anchor left at m10 the older row
    settled the new submit; read again before the draw, the anchor is m11
    and the submit comes back for a Resend."""
    stale = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "continue", "afterMessageId": "m10"}},
        fetch_rows=[
            {"id": "m11", "role": "user", "content": "continue", "sender_email": "alice@x", "client_msg_id": None}
        ],
    )
    assert stale["pending"] == [], "the stale anchor lets the older row pass for this submit"
    refreshed = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "continue", "afterMessageId": "m11"}},
        fetch_rows=[],  # nothing after m11: the older "continue" is before the anchor
    )
    assert refreshed["unsent"] == ["s1"]
    assert refreshed["fetched"] == ["/api/chat/sessions/c1/messages?after_id=m11"]


def _resend_harness_script(submit_stub: str, after: str) -> str:
    return (
        "const sent = [];\n" + submit_stub + "composer.value = 'the next question';\n"
        "_restoreUndeliveredSubmits('c1');\n"
        "(async () => {\n"
        "  button(0, 'resend').click();\n"
        "  await new Promise((r) => setImmediate(r));\n"
        + after
        + f"  process.stdout.write(JSON.stringify({{ ...{_REPORT}, sent }}));\n"
        "})();\n"
    )


def test_resend_keeps_the_original_submit_id_and_leaves_the_composer_alone():
    """Devin Review on #2701, rounds 4-6: the lookup only proves the row was
    absent at that instant. The Resend on a not-sent bubble sends the same
    text under the ORIGINAL client_msg_id, so a late landing of the
    original makes it a dropped duplicate instead of a second row — and it
    hands the bubble over as the echo and leaves the composer, with whatever
    the reader typed since, alone."""
    stub = (
        # What the real one does after `ws.send`: a fresh entry under the id.
        "async function submitUserMessage(text, opts) {\n"
        "  sent.push({ text, submitId: opts.submitId, echo: opts.echo, keepComposer: opts.keepComposer, elIsBubble: opts.el === messages.children[0] });\n"
        "  _pendingUndeliveredSubmits.set(opts.submitId, { chatId: currentChatId, text, el: opts.el, afterMessageId: null });\n"
        "}\n"
    )
    res = _run_undelivered(
        _resend_harness_script(stub, ""),
        initial_pending={"s1": {"chatId": "c1", "text": "did this ever send?", "afterMessageId": None}},
        bubbles=True,
    )
    assert res["sent"] == [
        {"text": "did this ever send?", "submitId": "s1", "echo": False, "keepComposer": True, "elIsBubble": True}
    ]
    assert res["composerValue"] == "the next question"
    assert res["pending"] == ["s1"]
    assert res["unsent"] == [], "in flight again, not waiting on the reader"
    assert res["screen"] == [{"text": "did this ever send?", "unsent": False, "row": False, "id": None}]
    # The real submit path honours the three options: the given id is the
    # one sent, and neither the composer nor its attachments are taken.
    js = _read()
    submit = js[js.index("async function submitUserMessage(") :]
    assert submit.index("const submitId = givenId || _newSubmitId();") < submit.index(
        'ws.send(JSON.stringify({ type: "user_msg"'
    )
    assert 'if (ta && !keepComposer) {\n    ta.value = "";' in submit
    assert (
        "const pendingAttachments = _resendAttachments.get(submitId) || (!keepComposer && ChatAttachments.count() ? ChatAttachments.take() : []);" in submit
    )
    assert "const nextActionSeed = keepComposer ? null : _takeComposerSeed();" in submit
    assert "if (taFailed && !keepComposer && !taFailed.value) {" in submit
    assert 'querySelectorAll(".msg.msg-user")].pop() || null : givenEl;' in submit


def test_a_resend_that_never_left_goes_back_to_not_sent():
    """No socket, a refused ticket: `submitUserMessage` returns without
    replacing the entry, and the bubble is marked again rather than left
    looking sent."""
    stub = "async function submitUserMessage(text, opts) { sent.push(opts.submitId); }\n"
    res = _run_undelivered(
        _resend_harness_script(stub, ""),
        initial_pending={"s1": {"chatId": "c1", "text": "hello", "afterMessageId": None}},
        bubbles=True,
    )
    assert res["sent"] == ["s1"]
    assert res["unsent"] == ["s1"]
    assert res["screen"] == [{"text": "hello", "unsent": True, "row": True, "id": None}]
    assert res["composerValue"] == "the next question"


_REDRAW = (
    "_restoreUndeliveredSubmits('c1', { only: ['sA', 'sC'] });\n"
    "messages.children.slice().forEach((c) => c.remove());\n"  # the reload's innerHTML = ''
    "(async () => {\n"
    "  await _redrawUnsentSubmits('c1');\n"
    f"  process.stdout.write(JSON.stringify({_REPORT}));\n"
    "})();\n"
)
_REDRAW_PENDING = {
    "sA": {"chatId": "c1", "text": "A", "afterMessageId": "m9"},
    "sB": {"chatId": "c1", "text": "B", "afterMessageId": "m9"},
    "sC": {"chatId": "c1", "text": "C", "afterMessageId": "m9"},
}


def test_a_transcript_wipe_redraws_only_the_submits_already_not_sent():
    """`full_refresh` reloads the history, which wipes the not-sent bubbles;
    `_redrawUnsentSubmits` draws them again — and only them: a submit still
    in flight (sB) is not given up on by a refresh."""
    res = _run_undelivered(_REDRAW, initial_pending=_REDRAW_PENDING, bubbles=True, fetch_rows=[])
    assert res["screen"] == [
        {"text": "A", "unsent": True, "row": True, "id": None},
        {"text": "C", "unsent": True, "row": True, "id": None},
    ]
    assert res["unsent"] == ["sA", "sC"]
    assert res["pending"] == ["sA", "sB", "sC"]
    assert res["fetched"] == ["/api/chat/sessions/c1/messages?after_id=m9"]
    js = _read()
    refresh = js[js.index('case "full_refresh":') :]
    refresh = refresh[: refresh.index("break;")]
    assert ".then(() => _redrawUnsentSubmits(refreshed))" in refresh


def test_a_transcript_wipe_settles_a_not_sent_submit_whose_row_landed_after_all():
    """Devin Review on #2701, round 7: the original the client gave up on
    can still commit — the reload then shows its row, and a blind redraw
    put a stale "Not sent" bubble under it. The redraw first asks what
    landed and settles those (by id, or by text for a row without one);
    only the ones still absent are drawn again."""
    res = _run_undelivered(
        _REDRAW,
        initial_pending=_REDRAW_PENDING,
        bubbles=True,
        fetch_rows=[
            {"id": "m10", "role": "user", "content": "A", "sender_email": "alice@x", "client_msg_id": "sA"},
            {"role": "assistant", "content": "…"},
        ],
    )
    assert res["pending"] == ["sB", "sC"], "sA landed: settled"
    # sA is shown as the row it landed as (the wipe took its bubble, so the
    # row is drawn), never as a stale not-sent bubble.
    assert res["screen"] == [
        {"text": "A", "unsent": False, "row": False, "id": "m10"},
        {"text": "C", "unsent": True, "row": True, "id": None},
    ]
    assert res["unsent"] == ["sC"]
    # A lookup that fails redraws them all: a bubble the reader can discard
    # beats a submit that vanished.
    failed = _run_undelivered(_REDRAW, initial_pending=_REDRAW_PENDING, bubbles=True, fetch_fails=True)
    assert failed["unsent"] == ["sA", "sC"]
    assert failed["screen"] == [
        {"text": "A", "unsent": True, "row": True, "id": None},
        {"text": "C", "unsent": True, "row": True, "id": None},
    ]
    js = _read()
    refresh = js[js.index('case "full_refresh":') :]
    refresh = refresh[: refresh.index("break;")]
    assert ".then(() => _redrawUnsentSubmits(refreshed))" in refresh


def test_a_401_during_the_reconciliation_stashes_the_lost_text_for_after_sign_in():
    """Devin Review on #2701, round 5: the lookup's 401 used to put the text
    back in memory only, while the ticket fetch beside it answered the same
    401 with a navigation to /login — the page, and the text, died. Now the
    texts go into the per-conversation stash the boot block recovers, the
    401 is handled here too (in case this lookup was the one to see it),
    and the give-up is silent: the expiry sentence is the note."""
    res = _run_undelivered(
        _RECONCILE.replace(
            " fetched,", " fetched, expired, stash: storage.get('agnes-chat-draft:c1') || null,"
        ).replace("CHAT", "'c1'"),
        initial_pending={
            "sA": {"chatId": "c1", "text": "first lost", "afterMessageId": "m9"},
            "sB": {"chatId": "c1", "text": "second lost", "afterMessageId": "m9"},
        },
        fetch_status=401,
    )
    assert json.loads(res["stash"]) == {"text": "first lost\n\nsecond lost", "attachments": []}
    assert res["expired"] == [401]
    assert res["unsent"] == ["sA", "sB"]
    assert res["notes"] == [], "no second note beside the expiry sentence"
    # Not for a 403 (the reader IS signed in; chat access was revoked): the
    # page stays, and the not-sent bubbles are all that is wanted.
    revoked = _run_undelivered(
        _RECONCILE.replace(
            " fetched,", " fetched, expired, stash: storage.get('agnes-chat-draft:c1') || null,"
        ).replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "lost", "afterMessageId": "m9"}},
        fetch_status=403,
    )
    assert revoked["stash"] is None
    assert revoked["expired"] == []
    assert revoked["unsent"] == ["s1"]
    assert revoked["notes"] == [{"text": "UNDELIVERED_SENTINEL", "tone": "warn"}]


def test_the_sign_in_stash_merges_in_send_order_and_keeps_attachments():
    """`_stashDraftForSignIn` is shared by the reconciliation's 401 and the
    submit path's: lost submits first, whatever was stashed already next, the
    message a 401 just refused last — and uploaded attachments accumulate."""
    res = _run_undelivered(
        "_stashDraftForSignIn('c1', { typed: 'refused now', attachments: [{ path: 'a.png' }] });\n"
        "_stashDraftForSignIn('c1', { lost: ['on the wire before'] });\n"
        "_stashDraftForSignIn('c1', { typed: 'and this', attachments: [{ path: 'b.png' }] });\n"
        "storage.set('agnes-chat-draft:c2', 'plain text from an older build');\n"
        "_stashDraftForSignIn('c2', { lost: ['lost'] });\n"
        "process.stdout.write(JSON.stringify({ c1: storage.get('agnes-chat-draft:c1'), c2: storage.get('agnes-chat-draft:c2') }));\n",
        initial_pending=None,
    )
    assert json.loads(res["c1"]) == {
        "text": "on the wire before\n\nrefused now\n\nand this",
        "attachments": [{"path": "a.png"}, {"path": "b.png"}],
    }
    assert json.loads(res["c2"]) == {"text": "lost\n\nplain text from an older build", "attachments": []}


def test_reconnect_budget_exhausted_marks_the_submit_not_sent_and_notes():
    """The OTHER exit from `_scheduleWsReconnect` — no more attempts left, so
    there will be no reload to check a tail against. Give up unconditionally."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    harness = (
        '"use strict";\n'
        "const scheduled = [];\n"
        "const setTimeout = (fn, delay) => { scheduled.push({ fn, delay }); return scheduled.length; };\n"
        "const clearTimeout = (id) => { if (id) scheduled[id - 1].cleared = true; };\n"
        "const statuses = [];\n"
        "const setStatus = (text, kind) => statuses.push({ text, kind });\n"
        "const _stopTurnWatcher = () => {};\n"
        "const _turnWatcher = { trackedIds: () => [] };\n"
        "const turnFlags = [];\n"
        "const setTurnInFlight = (on) => turnFlags.push(!!on);\n"
        "const opened = [];\n"
        "let currentChatId = 'c1';\n"
        "let ws = null;\n"
        "const lastSeenSeqByChat = new Map();\n"
        "const console = { error: () => {} };\n"
        "let mint = async () => { const e = new Error('offline'); throw e; };\n"
        "const api = (path, init) => mint(path, init);\n"
        "const openSession = async (...args) => { opened.push(args); };\n"
        "const fire = async (i) => { const s = scheduled[i]; if (!s.cleared) await s.fn(); };\n"
        + _DOM_STUB
        + _reconnect_block()
        + _undelivered_submit_block()
        + "_pendingUndeliveredSubmits.set('s1', { chatId: 'c1', text: 'hello there', el: _bubble('hello there') });\n"
        + (
            "(async () => {\n"
            "  _scheduleWsReconnect('c1');\n"
            "  await fire(0);\n"
            "  await fire(1);\n"
            "  await fire(2);\n"
            "  process.stdout.write(JSON.stringify({\n"
            "    composerValue: composer.value, notes, pending: [..._pendingUndeliveredSubmits.keys()], turnFlags, unsent: unsent(), screen: screen(),\n"
            "  }));\n"
            "})();\n"
        )
    )
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout)
    assert res["unsent"] == ["s1"]
    assert res["screen"] == [{"text": "hello there", "unsent": True, "row": True, "id": None}]
    assert res["composerValue"] == ""
    assert res["notes"] == [{"text": "UNDELIVERED_SENTINEL", "tone": "warn"}]
    # #2156's own guard, unaffected by the new call: still taken down.
    assert res["turnFlags"] == [False]


def test_a_fatal_reconnect_answer_gives_the_pending_submits_up_too():
    """Devin Review on #2701, round 12: the reconnect loop's OTHER terminal
    exit — a 401/403/404 on the ticket — returned without touching the
    tracker, so a submit on the wire when the socket dropped stayed a
    sent-looking bubble with no way to resend, and no socket would ever
    answer it. It is shown as not sent, like the spent budget."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    for status in (401, 403, 404):
        harness = (
            '"use strict";\n'
            "const scheduled = [];\n"
            "const setTimeout = (fn, delay) => { scheduled.push({ fn, delay }); return scheduled.length; };\n"
            "const clearTimeout = (id) => { if (id) scheduled[id - 1].cleared = true; };\n"
            "const statuses = [];\n"
            "const setStatus = (text, kind) => statuses.push({ text, kind });\n"
            "const _stopTurnWatcher = () => {};\n"
        "const _turnWatcher = { trackedIds: () => [] };\n"
        "const turnFlags = [];\n"
            "const setTurnInFlight = (on) => turnFlags.push(!!on);\n"
            "let turnEnded = 0;\n"
            "const onboardingNoteTurnEnded = () => { turnEnded += 1; };\n"
            "let currentChatId = 'c1';\n"
            "let ws = null;\n"
            "const lastSeenSeqByChat = new Map();\n"
            "const console = { error: () => {} };\n"
            f"const api = async () => {{ const e = new Error('{status}'); e.status = {status}; throw e; }};\n"
            "const openSession = async () => { throw new Error('never opened'); };\n"
            "const fire = async (i) => { const s = scheduled[i]; if (!s.cleared) await s.fn(); };\n"
            + _DOM_STUB
            + _reconnect_block()
            + _undelivered_submit_block()
            + "_pendingUndeliveredSubmits.set('s1', { chatId: 'c1', text: 'hello there', el: _bubble('hello there') });\n"
            + (
                "(async () => {\n"
                "  _scheduleWsReconnect('c1');\n"
                "  await fire(0);\n"
                "  process.stdout.write(JSON.stringify({ unsent: unsent(), screen: screen(), notes, attempts: scheduled.length, statuses, turnFlags, turnEnded }));\n"
                "})();\n"
            )
        )
        out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
        assert out.returncode == 0, out.stderr
        res = json.loads(out.stdout)
        assert res["unsent"] == ["s1"], status
        assert res["screen"] == [{"text": "hello there", "unsent": True, "row": True, "id": None}]
        assert res["notes"] == [{"text": "UNDELIVERED_SENTINEL", "tone": "warn"}]
        assert res["attempts"] == 1, "a fatal answer schedules no further attempt"
        assert res["statuses"] and res["statuses"][-1]["kind"] == "error"
        # Round 13: no socket will ever carry a terminal frame for the turn
        # this one was running — spinner, Stop button and long-run nudge
        # come down here, as on the spent budget.
        assert res["turnFlags"] == [False]
        assert res["turnEnded"] == 1


def test_the_onboarding_resubmit_reuses_the_bubble_the_takeover_left_on_screen():
    """Devin Review on #2701, round 12: the gap-resolver's `resubmit` sent
    with `echo: false` and no element, so a `delivery_failed` on that send
    drew the text a second time as a not-sent bubble under the original.
    The takeover keeps the bubble it drew and the resubmit hands it in."""
    js = _read()
    submit = js[js.index("async function submitUserMessage(") :]
    # The bubble drawn on the first pass rides with the card (no shared slot:
    # two cards open at once each keep their own — round 13)…
    assert (
        "onboardingOnUserMessage(rawText, { composedText: text, bubble: echoedBubble, artifacts: pendingArtifacts, selection: pendingSelection })"
        in submit
    )
    assert "_onboardingTakeoverBubble" not in js
    # …and the card's CTA hands it back as the resend's echo.
    assert (
        "resubmit: (text, el, artifacts, selection) => submitUserMessage(text, { echo: false, el: el || null, submitId: _submitIdCarrying(artifacts, selection) }),"
        in js
    )
    onboarding = Path("app/web/static/js/chat_onboarding.js").read_text(encoding="utf-8")
    assert "hooks.resubmit(composedText, bubble, artifacts, selection);" in onboarding
    assert "maybeShowGapResolver(text, composedText, bubble, artifacts, selection)" in onboarding


def _error_case_block() -> str:
    """The `case "error": { ... }` block alone, real switch-case labels so a
    caller's own `switch (frame.type) { … }` dispatches into it unmodified —
    same technique `_ready_case_block()` uses for the `ready` case."""
    js = _read()
    frames = js[js.index("function handleFrame(frame)") :]
    start = frames.index('case "error": {')
    end = frames.index('case "done":', start)
    return frames[start:end]


def _run_error_case(frame_literal: str, *, copy_stub: str | None = None) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    harness = (
        '"use strict";\n'
        "let currentChatId = 'c1';\n"
        # The stopped-turn cases cancel the socket's first-token journey (#2951).
        "let ws = null;\n"
        + _session_readonly_block()
        + _DOM_STUB
        + _undelivered_submit_block()
        + "const bubble = _bubble('hello there');\n"
        + "_pendingUndeliveredSubmits.set('this-submit', { chatId: 'c1', text: 'hello there', el: bubble });\n"
        + (
            "function _flushStreamingTail() {}\n"
            + "const currentAssistantArticle = null;\n"
            + (copy_stub or "function chatErrorCopy(msg, kind) { return `copy:${kind}`; }\n")
            + "function chatErrorTone() { return 'warn'; }\n"
            + "function chatErrorDetail() { return ''; }\n"
            "const statuses = [];\n"
            "function setStatus(text, tone) { statuses.push({ text, tone }); }\n"
            "function setTurnInFlight() {}\n"
            "function onboardingNoteTurnEnded() {}\n"
            "function _collapseFinishedToolCalls() {}\n"
            "function submitUserMessage() {}\n"
            f"const frame = {frame_literal};\n"
            "switch (frame.type) {\n" + _error_case_block() + "\n}\n"
            "process.stdout.write(JSON.stringify({"
            " composerValue: composer.value, notes, pending: [..._pendingUndeliveredSubmits.keys()], statuses,"
            " unsent: unsent(), screen: screen(), bubbleRemoved: !bubble.isConnected"
            " }));\n"
        )
    )
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_delivery_failed_frame_notes_and_marks_not_sent_without_scheduling_a_reconnect():
    """The server's own answer for gap B (app/api/chat.py's `ws_stream`): an
    exception between receiving this submit and persisting it, sent as a
    frame on the SAME socket instead of just closing it. One note (the
    server's copy via `chatErrorCopy`, not a second one from chat.js's own
    give-up), the bubble marked not sent, and nothing here ever touches the
    socket — unlike a reconnect, there is no "give up and reconnect" path."""
    block = _error_case_block()
    assert "_scheduleWsReconnect(" not in block, "delivery_failed must never itself schedule a reconnect"
    assert "ws.close(" not in block, "delivery_failed must leave the socket open"
    res = _run_error_case(
        "{ type: 'error', kind: 'delivery_failed', message: 'boom', client_msg_id: 'this-submit' }",
        copy_stub="function chatErrorCopy(msg, kind) { return kind === 'delivery_failed' ? SAY.undeliveredSubmit : `copy:${kind}`; }\n",
    )
    assert res["screen"] == [{"text": "hello there", "unsent": True, "row": True, "id": None}]
    assert res["unsent"] == ["this-submit"]
    assert res["composerValue"] == ""
    # Exactly one note — proof `_restoreUndeliveredSubmits({ note: false })`
    # did not render a second one alongside chatErrorCopy's.
    assert res["notes"] == [{"text": "UNDELIVERED_SENTINEL", "tone": "warn"}]
    # No raw `Error: delivery_failed (…)` pill: `done` never clears the status
    # line, so it would outlive the resend and every later turn (seen live).
    assert res["statuses"] == [], res["statuses"]


def test_a_persisted_delivery_failure_keeps_the_bubble_as_sent():
    """Devin Review on #2701: when the row was persisted and only the
    hand-off to the runner failed, a resend lands a second copy.
    `persisted: true` keeps the bubble as it is, drops the tracker and
    renders the persisted sentence instead."""
    res = _run_error_case(
        "{ type: 'error', kind: 'delivery_failed', message: 'boom', persisted: true, client_msg_id: 'this-submit' }",
        copy_stub="function chatErrorCopy(msg, kind, opts) { return opts && opts.persisted ? 'PERSISTED_SENTINEL' : SAY.undeliveredSubmit; }\n",
    )
    assert res["screen"] == [{"text": "hello there", "unsent": False, "row": False, "id": None}], (
        "the persisted row is on screen for good"
    )
    assert res["notes"] == [{"text": "PERSISTED_SENTINEL", "tone": "warn"}]
    assert res["pending"] == []
    assert res["statuses"] == [], res["statuses"]
    assert res["bubbleRemoved"] is False


def test_handle_frame_settles_a_submit_only_on_its_own_answer():
    """Devin Review on #2701: a late `runner_ready`, another turn's tokens, a
    co-driver's frame or a broadcast runner error used to clear the tracker
    on sight, so a failure that came later could not restore the draft. Only
    the server's `user_message_ack` / `user_message_nack` carrying THIS
    submit's client_msg_id — or an error frame naming it — settle it."""
    js = _read()
    top = js[js.index("function handleFrame(frame) {") : js.index("switch (frame.type) {")]
    assert "_pendingUndeliveredSubmit" not in top, "no frame may touch the tracker before the switch"
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    frames = js[js.index("function handleFrame(frame)") :]
    ack_cases = frames[frames.index('    case "user_message_ack":') : frames.index('    case "token":')]
    for frame, expect_left, expect_bubble_removed in (
        ("{ type: 'user_message_ack', client_msg_id: 'other-submit' }", ["this-submit"], False),
        ("{ type: 'user_message_ack', client_msg_id: 'this-submit' }", [], False),
        # Round 5: the original that made this a duplicate landed after the
        # tab's last history load and no frame draws a late user row — the
        # resend's bubble is the only thing on screen for it, and stays.
        ("{ type: 'user_message_ack', client_msg_id: 'this-submit', duplicate: true }", [], False),
        ("{ type: 'user_message_nack', client_msg_id: 'this-submit', reason: 'sender_limit' }", [], False),
    ):
        harness = (
            '"use strict";\n'
            "let currentChatId = 'c1';\n"
            + _DOM_STUB
            + _undelivered_submit_block()
            + "const bubble = _bubble('hello');\n"
            + "_pendingUndeliveredSubmits.set('this-submit', { chatId: 'c1', text: 'hello', el: bubble });\n"
            + f"const frame = {frame};\n"
            + "switch (frame.type) {\n"
            + ack_cases
            + "\n}\n"
            "process.stdout.write(JSON.stringify({ pending: [..._pendingUndeliveredSubmits.keys()], composerValue: composer.value, bubbleRemoved: !bubble.isConnected, screen: screen() }));\n"
        )
        out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
        assert out.returncode == 0, out.stderr
        res = json.loads(out.stdout)
        assert res["pending"] == expect_left, (frame, res)
        assert res["composerValue"] == "", "settling never touches the composer"
        assert res["bubbleRemoved"] is expect_bubble_removed, (frame, res)
        assert res["screen"] == [{"text": "hello", "unsent": False, "row": False, "id": None}], (frame, res)
    # A broadcast runner error is not an answer to a submit: the error case
    # touches the tracker only for an answer that names one (or an older
    # server's unnamed `delivery_failed`), through the helpers.
    error_case = _error_case_block()
    assert "_settlePendingSubmit(currentChatId, frame.client_msg_id)" in error_case
    assert "_pendingUndeliveredSubmits" not in error_case
    assert 'frame.kind === "delivery_failed"' in error_case


def test_runner_not_ready_naming_the_submit_marks_it_not_sent():
    """Devin Review on #2701, round 5: sixty misses waiting for the sandbox
    answered with a `runner_not_ready` that named no submit, so the tracker
    kept waiting for an answer that had already come — the text gone. Named
    (the server now sends `client_msg_id`), it is the same answer as an
    unpersisted `delivery_failed`: the bubble marked not sent, one note (the
    server's copy), no raw pill to outlive the resend."""
    res = _run_error_case(
        "{ type: 'error', kind: 'runner_not_ready', message: 'Runner did not become ready within 30 s.',"
        " persisted: false, client_msg_id: 'this-submit' }"
    )
    assert res["unsent"] == ["this-submit"]
    assert res["screen"] == [{"text": "hello there", "unsent": True, "row": True, "id": None}]
    assert res["composerValue"] == ""
    assert res["notes"] == [{"text": "copy:runner_not_ready", "tone": "warn"}]
    assert res["statuses"] == [], res["statuses"]
    # An older server's unnamed one is still just a broadcast about the turn:
    # the tracker is left alone (the reconciliation settles it later) and the
    # raw pair stays on the status line as before.
    unnamed = _run_error_case(
        "{ type: 'error', kind: 'runner_not_ready', message: 'Runner did not become ready within 30 s.' }"
    )
    assert unnamed["pending"] == ["this-submit"]
    assert unnamed["unsent"] == []
    assert unnamed["screen"] == [{"text": "hello there", "unsent": False, "row": False, "id": None}]
    assert unnamed["statuses"] == []


def test_submit_tracks_in_flight_only_after_the_send_and_marks_earlier_exits_not_sent():
    """The IN-FLIGHT entry is set after `ws.send`, never before: a return
    ahead of the send has nothing on the wire to wait for. But every exit
    AFTER the bubble is on screen and the composer emptied — the readiness
    wait timing out, the socket gone before the send, the send itself
    throwing — tracks the submit under its own id and marks that bubble not
    sent at once (Devin Review on #2701, round 14: an ordinary-looking
    bubble over an empty composer implied it was sent). The onboarding
    takeover's return, ahead of all that, deliberately does not: its card
    resubmits."""
    js = _read()
    submit = js[js.index("async function submitUserMessage(text, {") :]
    send_idx = submit.index('ws.send(JSON.stringify({ type: "user_msg"')
    pending_idx = submit.index(
        "_pendingUndeliveredSubmits.set(submitId, { chatId: submitChatId, text, el: echoedBubble, afterMessageId });\n"
        "  _persistPendingSubmits(submitChatId);"
    )
    assert send_idx < pending_idx
    helper = submit.index("const _neverLeft = () => {")
    assert submit.index("const echoedBubble = ") < helper < send_idx
    assert "_restoreUndeliveredSubmits(submitChatId, { only: submitId, note: false });" in submit[helper:send_idx]
    before_send = submit[submit.index('setStatus(`Runner did not become ready: ${err.message}`, "error");') : send_idx]
    assert before_send.count("_neverLeft();") == 3, "readiness timeout, socket gone, and the reader switched away"
    # Round 15: the conversation is fixed once the socket is settled — the
    # awaits after that can outlive a chat switch, and the tracker entry,
    # the redraw and the send itself all follow the captured id, never
    # `currentChatId` at exit time.
    settled = submit.index("await ensureWsReady(swapAgent, releaseLeaving, pendingAttachments);")
    assert "submitChatId = currentChatId;" in submit[settled : settled + 200]
    assert "if (currentChatId !== submitChatId) {" in before_send
    assert "chatId: currentChatId" not in submit[helper:]
    # Round 16: the awaits before the bubble (attachments, the history
    # reconciliation) can outlive a chat switch too — the last persisted id
    # is read with the conversation, and the draw is refused for another
    # one: the submit is kept for its own conversation, waiting on the reader.
    assert "afterMessageId = _lastPersistedMessageId();" in submit[settled : settled + 400]
    draw = submit.index('if (echo) renderMessage({ role: "user", content: text });')
    recheck = submit[submit.index("await _historyRecheckInFlight.promise;") : draw]
    assert "if (currentChatId !== submitChatId) {" in recheck
    assert "{ chatId: submitChatId, text, el: null, afterMessageId, unsent: true }" in recheck
    assert "const afterMessageId" not in submit
    # Round 17: for the conversation still on screen the anchor is read
    # AGAIN after the awaits, from the transcript as it stands — a row the
    # history reconciliation redrew meanwhile must sit before the anchor,
    # or a backend without message identity matches the new submit against
    # it by text (see test_a_row_the_reconciliation_redrew_before_the_send_
    # is_not_this_submit).
    switched_exit = recheck.index("if (currentChatId !== submitChatId) {")
    refreshed = recheck.index("afterMessageId = _lastPersistedMessageId();")
    assert switched_exit < refreshed
    assert "_neverLeft();" in submit[send_idx:pending_idx], "a throwing send"
    takeover = submit[
        submit.index("const onboardingTook = await onboardingOnUserMessage(") : submit.index("_reattachGuessedTurn = false;")
    ]
    assert "_neverLeft" not in takeover


@pytest.mark.parametrize("kind", ["session_runtime_migration_required", "session_plugins_changed"])
@pytest.mark.parametrize("phase", ["before", "connecting", "ready", "sent_unpersisted", "sent_persisted"])
def test_migration_refusal_survives_close_and_send_without_replacing_the_conversation(kind, phase):
    from tests.test_chat_artifact_attachment_wiring_js import ARTS, UPLOAD, _run_submit

    js = _read()
    migration = _session_readonly_block()
    start = js.index("function _paintPausedComposer(")
    paint = js[start:js.index("\n}\n", start) + 3]
    start = js.index("const _PREWARM_MIN_GAP_MS")
    prewarm = js[start:js.index("\n}\n", start) + 3]
    start = js.index("  sock.onmessage = (ev) => {")
    onmessage = js[start:js.index("\n  };", start)] + "\n};\n"
    result = _run_submit(
        migration + paint + prewarm + f"var refusalKind = {json.dumps(kind)}, refusalPhase = {json.dumps(phase)}, arts = {json.dumps(ARTS)}, uploads = {json.dumps(UPLOAD)};\n" + """
const statuses = [];
const send = { disabled: false };
document.querySelector = () => send;
function _agentPaused() { return false; }
function _selectedAgent() { return null; }
function _stopTurnWatcher() {}
function _journeyCancel() {}
function _flushStreamingTail() {}
function _collapseFinishedToolCalls() {}
function setStatus(text, tone) { statuses.push({ text, tone }); }
function chatErrorCopy(message) { return message; }
function chatErrorTone() { return 'warn'; }
function chatErrorDetail() { return ''; }
function resetServerReady() {}
function wsCloseAction() { return 'rejected'; }
const WS_CLOSE_REJECTED = new Set([4404, 4409]);
const WS_CLOSE_SHUTTING_DOWN = new Set([4512]);
const QUIESCE_COPY = {};
const WS_RECONNECT_FAILED_COPY = 'generic resend';
let capabilities = 0, restarts = 0, prewarms = 0;
function showCapabilities() { capabilities++; }
function _markConversationNotStarted() { restarts++; }
const currentAssistantArticle = null;
let resolveServerReady = null;
let _serverReadyChatId = 'c1';
const history = new El('article'); history.textContent = 'Saved answer'; messages.appendChild(history);
_composer.value = 'Keep my draft';
_sessionHasTurns = true;
ws = fakeWs;
var sock = ws, chatId = 'c1';
function deliver(frame) { switch(frame.type) {
""" + _error_case_block() + """
} }
""" + _onclose_body() + """
};
const heartbeat = { heard() {} };
let idlePongs = 0;
function handleFrame(frame) { deliver(frame); }
""" + onmessage + """
(async () => {
  const refuse = (metadata = {}) => {
    deliver({type: 'error', kind: refusalKind, message: 'Authored migration guidance', ...metadata});
    sock.readyState = 3;
    sock.onclose({code: 4409, reason: refusalKind});
  };
  let submitted = null;
  if (refusalPhase.startsWith('sent_')) {
    gate.fail = false;
    window.ChatArtifactPicker.stage(arts[0]);
    ChatAttachments._items = uploads;
    await submitUserMessage('Keep my draft');
    const id = fakeWs.sent[0].client_msg_id;
    const el = _pendingUndeliveredSubmits.get(id).el;
    _composer.value = 'Newer draft';
    const persisted = refusalPhase === 'sent_persisted';
    refuse({ client_msg_id: id, persisted, ...(persisted ? { message_id: 42 } : {}) });
    const row = el.querySelector('msg-unsent');
    const buttons = row ? row.children.filter(c => c.tagName === 'BUTTON') : [];
    submitted = { persisted, buttons: buttons.map(b => b.textContent), draft: _composer.value,
      tracked: _pendingUndeliveredSubmits.size, kept: el.isConnected };
    const restore = buttons.find(b => b.textContent === 'Restore');
    if (restore) restore.listeners.click[0]();
    submitted.after = { draft: _composer.value, tracked: _pendingUndeliveredSubmits.size, kept: el.isConnected,
      artifacts: window.ChatArtifactPicker.list().map(a => a.ref),
      files: ChatAttachments._items.map(f => f.uploadName), readOnly: _composer.readOnly };
  } else if (refusalPhase === 'before') {
    refuse();
    await submitUserMessage('Keep my draft');
  } else if (refusalPhase === 'connecting') {
    const priorEnsure = ensureWsReady;
    ensureWsReady = async () => { await Promise.resolve(); refuse(); };
    await submitUserMessage('Keep my draft');
    ensureWsReady = priorEnsure;
  } else {
    gate.fail = false;
    serverReadyPromise = new Promise((resolve) => { resolveServerReady = resolve; });
    const pending = submitUserMessage('Keep my draft');
    await new Promise((resolve) => setTimeout(resolve, 5));
    refuse();
    await pending;
  }
  _paintPausedComposer(null);
  api = async () => { prewarms++; };
  prewarmSession('c1');
  const refused = { draft: _composer.value, readOnly: _composer.readOnly, disabled: !!_composer.disabled,
    sendDisabled: send.disabled, capabilities, restarts, prewarms, sent: fakeWs.sent.length,
    history: messages.children.includes(history), status: statuses.at(-1), notes: notes.map(n => n.text) };
  currentChatId = 'c2';
  _paintPausedComposer(null);
  const switched = { readOnly: !!_composer.readOnly, sendDisabled: send.disabled };
  gate.fail = false; fakeWs.readyState = 1;
  await submitUserMessage('New native question');
  ws = {readyState: 1};
  sock.onmessage({data: JSON.stringify({type: 'error', kind: refusalKind, message: 'Stale old chat'})});
  const staleIgnored = !_sessionReadOnlyNotice('c2');
  currentChatId = 'c1';
  _paintPausedComposer(null);
  console.log(JSON.stringify({refused, switched, submitted, sentAfterSwitch: fakeWs.sent.length, staleIgnored,
    back: {readOnly: _composer.readOnly, sendDisabled: send.disabled}}));
  process.exit(0);
})();
""")
    sent = phase.startswith("sent_")
    draft = "Newer draft" if phase == "sent_persisted" else "Newer draft\n\nKeep my draft" if sent else "Keep my draft"
    assert result["refused"] == {
        "draft": draft, "readOnly": True, "disabled": False, "sendDisabled": True,
        "capabilities": 0, "restarts": 0, "prewarms": 0, "sent": int(sent), "history": True,
        "status": {"text": "Authored migration guidance", "tone": "warn"},
        "notes": ["Authored migration guidance"],
    }
    assert result["switched"] == {"readOnly": False, "sendDisabled": False}
    assert result["sentAfterSwitch"] == 1 + int(sent)
    if sent:
        persisted = phase == "sent_persisted"
        assert result["submitted"] == {
            "persisted": persisted, "buttons": [] if persisted else ["Restore", "Discard"],
            "draft": "Newer draft", "tracked": 0 if persisted else 1, "kept": True,
            "after": {"draft": draft, "tracked": 0, "kept": persisted,
                      "artifacts": [] if persisted else ["art1"],
                      "files": [] if persisted else ["a.png"], "readOnly": True},
        }
    assert result["staleIgnored"] is True
    assert result["back"] == {"readOnly": True, "sendDisabled": True}
