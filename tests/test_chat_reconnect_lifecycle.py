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
        "const turnFlags = [];\n"
        "const setTurnInFlight = (on) => turnFlags.push(!!on);\n"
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


def test_nothing_is_shown_while_a_retry_is_pending():
    res = _node(
        """
        _scheduleWsReconnect('c1');
        process.stdout.write(JSON.stringify({ statuses, pending: scheduled.length }));
        """
    )
    assert res["pending"] == 1
    assert res["statuses"] == [], "a recovery in flight must be invisible"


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
    assert "await loadAndRenderHistory(chatId);" in body
    assert body.index("lastSeenSeqByChat.delete(chatId);") < body.index("await loadAndRenderHistory(chatId);"), (
        "drop the watermark before the reload, not after"
    )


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
    assert res["opened"] == [["c1", "/ws?ticket=fresh", {"reconnecting": True, "turnInFlight": True}]]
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


def test_only_the_active_socket_acts_on_its_own_close():
    body = _onclose_body()
    guard = body.index("if (ws !== sock) return;")
    for later in ("resetServerReady(", "setStatus(", "_scheduleWsReconnect("):
        assert guard < body.index(later), f"{later} must sit behind the active-socket guard"


def test_a_rejection_close_skips_the_retries_and_a_clean_close_says_nothing():
    body = _onclose_body()
    assert "if (WS_CLOSE_REJECTED.has(ev.code)) {" in body
    assert body.index("WS_CLOSE_REJECTED.has(ev.code)") < body.index("_scheduleWsReconnect(")
    assert 'setStatus(WS_RECONNECT_FAILED_COPY, "error");' in body
    # A clean close is neither retried nor reported.
    assert "if (ev.code === 1000) return;" in body
    assert body.index("if (ev.code === 1000) return;") < body.index("_scheduleWsReconnect(")


def test_the_rejection_set_holds_only_codes_a_browser_can_see():
    """4401/4503 are sent BEFORE ws.accept() — a handshake rejection, which
    reaches the browser as an abnormal 1006 and never as the code itself. A
    branch on them would never fire; the ticket HTTP status is where those
    failures are legible, and WS_MINT_FATAL_STATUS is that branch."""
    block = _reconnect_block()
    assert "const WS_CLOSE_REJECTED = new Set([4404]);" in block
    assert "const WS_MINT_FATAL_STATUS = new Set([401, 403, 404]);" in block


def test_an_unexpected_close_still_recovers():
    body = _onclose_body()
    assert "_scheduleWsReconnect(chatId);" in body, "an ordinary drop must reconnect, not merely go quiet"


# --------------------------------------------------------------------------
# What refills the budget, and what must not
# --------------------------------------------------------------------------


def test_a_completed_answer_refills_the_budget_and_a_bare_socket_does_not():
    js = _read()
    frames = js[js.index("function handleFrame(frame)") :]
    assistant = frames.index('case "assistant_message":')
    assert "_wsReconnectAttempts = 0;" in frames[assistant : assistant + 700]
    # The `ready` / `runner_ready` arm must NOT refill it: a socket that
    # merely opened proves nothing, and a flapping connection would then
    # retry forever.
    ready = frames[frames.index('case "ready":') : frames.index('case "token":')]
    assert "_wsReconnectAttempts" not in ready
    assert "_resetWsReconnect" not in ready


def test_sending_a_message_refills_the_budget_before_the_socket_wait():
    js = _read()
    submit = js[js.index("async function submitUserMessage(") :]
    reset = submit.index("_resetWsReconnect();")
    # Matched on the CALL, not its argument list: `ensureWsReady` grew a
    # parameter and pinned text like "await ensureWsReady();" silently stopped
    # matching, which fails as a missing substring rather than as the ordering
    # claim this test is about.
    assert reset < submit.index("await ensureWsReady("), "the refill must precede the reconnect it enables"


def test_switching_conversations_starts_with_its_own_budget():
    body = _open_session_body()
    assert "if (_switchingSession) _resetWsReconnect();" in body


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
    start = js.index("async function submitUserMessage(text, { echo = true } = {}) {")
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
# row is persisted, a nack for a refusal, `delivery_failed` for a failure —
# and only those, matched by the submit's client_msg_id, end its tracking. A
# submit still outstanding when the socket is lost is settled against the
# server's own tail after the reload, or restored once the reconnect budget
# is spent. `_pendingUndeliveredSubmits` and its recovery functions are what
# tell "delivered" from "never arrived" and put the text back when it is the
# latter.


def _run_undelivered(
    script: str,
    *,
    initial_pending: dict | None,
    fetch_rows=None,
    fetch_fails: bool = False,
    fetch_status: int | None = None,
) -> dict:
    """`initial_pending` maps client_msg_id -> entry. `fetch_rows` is what the
    stubbed `api("…/messages?after_id=")` answers (a list of rows);
    `fetch_fails` makes it throw, `fetch_status` makes it throw the way
    `api()` does for that HTTP status. The URL of every lookup is recorded in
    `fetched`; `sessionStorage` is an in-memory stub (`storage`), and
    `handleExpiredSession` records what it was handed (`expired`)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    pending_lines = "".join(
        f"_pendingUndeliveredSubmits.set({json.dumps(k)}, {json.dumps(v)});\n"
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
        "const currentUserEmail = 'alice@x';\n"
        "const composer = { value: '' };\n"
        "const $ = (id) => (id === 'chat-input' ? composer : null);\n"
        "function _setComposerText(ta, value) { ta.value = value; }\n"
        "function autosizeComposer() {}\n"
        "const notes = [];\n"
        "function renderSystemNote(text, tone) { notes.push({ text, tone }); }\n"
        "const SAY = { undeliveredSubmit: 'UNDELIVERED_SENTINEL' };\n"
        "const storage = new Map();\n"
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
    "  process.stdout.write(JSON.stringify({"
    " composerValue: composer.value, notes, pending: [..._pendingUndeliveredSubmits.keys()], fetched"
    " }));\n"
    "})();\n"
)


def test_an_undelivered_submit_survives_a_reconnect_composer_refilled_note_rendered():
    """`openSession` calls `_reconcilePendingSubmitsAfterReload` right after
    the history reload; the server's rows after the last message this tab
    had seen do NOT contain the submit — it never landed."""
    res = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "did this ever send?", "afterMessageId": "m9"}},
        fetch_rows=[
            {"role": "user", "content": "an older, already-answered message"},
            {"role": "assistant", "content": "…"},
        ],
    )
    assert res["composerValue"] == "did this ever send?"
    assert res["notes"] == [{"text": "UNDELIVERED_SENTINEL", "tone": "warn"}]
    assert res["pending"] == []
    assert res["fetched"] == ["/api/chat/sessions/c1/messages?after_id=m9"]


def test_a_delivered_submit_is_not_refilled_after_a_reconnect():
    """The rows after the tab's last known message DO contain the submit —
    it landed, and the reload already shows it. Nothing to restore."""
    res = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "did this ever send?", "afterMessageId": "m9"}},
        fetch_rows=[{"role": "user", "content": "did this ever send?"}],
    )
    assert res["composerValue"] == ""
    assert res["notes"] == []
    assert res["pending"] == []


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
    assert lost["composerValue"] == "continue"
    assert lost["fetched"] == ["/api/chat/sessions/c1/messages?after_id=m500"]
    landed = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "continue", "afterMessageId": "m500"}},
        fetch_rows=[{"role": "user", "content": "continue"}],
    )
    assert landed["composerValue"] == ""
    assert landed["pending"] == []


def test_several_outstanding_submits_are_settled_in_send_order():
    """Devin Review on #2701: a single variable could only ever restore the
    newest submit. Two on the wire, one landed: the landed one is done, the
    other comes back."""
    res = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={
            "sA": {"chatId": "c1", "text": "A", "afterMessageId": "m1"},
            "sB": {"chatId": "c1", "text": "B", "afterMessageId": "m1"},
        },
        fetch_rows=[{"role": "user", "content": "A"}, {"role": "assistant", "content": "…"}],
    )
    assert res["composerValue"] == "B"
    assert res["pending"] == []
    assert res["notes"] == [{"text": "UNDELIVERED_SENTINEL", "tone": "warn"}]


def test_a_failed_lookup_restores_everything_rather_than_losing_it():
    res = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "did this ever send?", "afterMessageId": None}},
        fetch_fails=True,
    )
    assert res["composerValue"] == "did this ever send?"
    assert res["fetched"] == ["/api/chat/sessions/c1/messages"]
    assert res["pending"] == []


def test_recover_after_reload_ignores_a_pending_submit_for_another_chat():
    """A reconnect for chat B must not resurrect chat A's stale draft — the
    reader may already be looking at a different conversation. The entry
    stays for chat A's next open."""
    res = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c2'"),
        initial_pending={"s1": {"chatId": "c1", "text": "chat A's own draft", "afterMessageId": None}},
        fetch_rows=[],
    )
    assert res["composerValue"] == ""
    assert res["notes"] == []
    assert res["pending"] == ["s1"]
    assert res["fetched"] == []


def test_a_restored_submit_goes_in_front_of_a_newer_draft_never_over_it():
    """Devin Review on #2701 (the one marked critical): the reader had
    started typing the next message while the first was still on the wire.
    Both survive — the lost prompt first, the newer draft after it."""
    res = _run_undelivered(
        "composer.value = 'also compare regions';\n"
        "_restoreUndeliveredSubmits('c1');\n"
        "process.stdout.write(JSON.stringify({ composerValue: composer.value, notes, pending: [..._pendingUndeliveredSubmits.keys()] }));\n",
        initial_pending={"s1": {"chatId": "c1", "text": "summarize the quarterly report", "afterMessageId": None}},
    )
    assert res["composerValue"] == "summarize the quarterly report\n\nalso compare regions"
    assert res["notes"] == [{"text": "UNDELIVERED_SENTINEL", "tone": "warn"}]
    assert res["pending"] == []


def test_settling_by_id_leaves_other_outstanding_submits_alone():
    res = _run_undelivered(
        "_settlePendingSubmit('c1', 'sA');\n"
        "process.stdout.write(JSON.stringify({ pending: [..._pendingUndeliveredSubmits.keys()], composerValue: composer.value, notes }));\n",
        initial_pending={
            "sA": {"chatId": "c1", "text": "A", "afterMessageId": None},
            "sB": {"chatId": "c1", "text": "B", "afterMessageId": None},
        },
    )
    assert res["pending"] == ["sB"]
    assert res["composerValue"] == ""
    assert res["notes"] == []


def test_a_collaborators_identical_prompt_does_not_settle_this_tabs_submit():
    """Devin Review on #2701, round 4: shared-session rows carry
    sender_email; only this reader's own rows can be this tab's submits."""
    bobs = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "continue", "afterMessageId": "m9"}},
        fetch_rows=[{"role": "user", "content": "continue", "sender_email": "bob@x"}],
    )
    assert bobs["composerValue"] == "continue", "Bob's row is not Alice's submit"
    mine = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'"),
        initial_pending={"s1": {"chatId": "c1", "text": "continue", "afterMessageId": "m9"}},
        fetch_rows=[{"role": "user", "content": "continue", "sender_email": "alice@x"}],
    )
    assert mine["composerValue"] == ""
    assert mine["pending"] == []


def test_a_submit_sent_during_the_lookup_is_left_to_its_own_ack():
    """Devin Review on #2701, round 4: the restore after the lookup must
    cover only the entries the lookup snapshotted — a submit sent on the
    new socket meanwhile is live, its ack still coming."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    harness = (
        '"use strict";\n'
        "let currentChatId = 'c1';\n"
        "const currentUserEmail = 'alice@x';\n"
        "const composer = { value: '' };\n"
        "const $ = (id) => (id === 'chat-input' ? composer : null);\n"
        "function _setComposerText(ta, value) { ta.value = value; }\n"
        "function autosizeComposer() {}\n"
        "const notes = [];\n"
        "function renderSystemNote(text, tone) { notes.push({ text, tone }); }\n"
        "const SAY = { undeliveredSubmit: 'UNDELIVERED_SENTINEL' };\n"
        "const fetched = [];\n"
        "const liveBubble = { isConnected: true, removed: false, remove() { this.removed = true; } };\n"
        "async function api(url) {\n"
        "  fetched.push(url);\n"
        "  _pendingUndeliveredSubmits.set('sNew', { chatId: 'c1', text: 'sent meanwhile', el: liveBubble, afterMessageId: 'm9' });\n"
        "  return [];\n"
        "}\n"
        + _undelivered_submit_block()
        + "_pendingUndeliveredSubmits.set('sOld', { chatId: 'c1', text: 'lost one', afterMessageId: 'm9' });\n"
        + _RECONCILE.replace("CHAT", "'c1'").replace(
            "pending: [..._pendingUndeliveredSubmits.keys()], fetched",
            "pending: [..._pendingUndeliveredSubmits.keys()], fetched, liveBubbleRemoved: liveBubble.removed",
        )
    )
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout)
    assert res["composerValue"] == "lost one"
    assert res["pending"] == ["sNew"]
    assert res["liveBubbleRemoved"] is False


def test_a_restored_draft_remembers_its_original_submit_id():
    """Devin Review on #2701, round 4: the lookup only proves the row was
    absent at that instant. A resend of the restored draft reuses the
    original client_msg_id, so a late landing of the original makes the
    resend a dropped duplicate instead of a second row."""
    res = _run_undelivered(
        "_restoreUndeliveredSubmits('c1');\n"
        "const first = _takeRestoredSubmitId('did this ever send?');\n"
        "process.stdout.write(JSON.stringify({ composerValue: composer.value, remembered: first,"
        " again: _takeRestoredSubmitId('did this ever send?') }));\n",
        initial_pending={"s1": {"chatId": "c1", "text": "did this ever send?", "afterMessageId": None}},
    )
    assert res["composerValue"] == "did this ever send?"
    assert res["remembered"] == "s1"
    assert res["again"] is None, "an id is spent by the resend that used it"
    js = _read()
    submit = js[js.index("async function submitUserMessage(") :]
    reuse = submit.index("const submitId = _takeRestoredSubmitId(text) || _newSubmitId();")
    assert reuse < submit.index('ws.send(JSON.stringify({ type: "user_msg"')


def test_a_restored_draft_edited_away_or_abandoned_gives_its_id_up():
    """Devin Review on #2701, round 5: the id was remembered by TEXT, page-wide,
    so a restored draft the reader deleted left its id behind for the next
    genuine message that happened to read the same — which the server then
    swallowed as a duplicate of a message that had landed. The binding is to
    the restored draft in the composer: cleared or edited past recognition,
    the id is gone; a resend of the draft as restored still reuses it."""
    cleared = _run_undelivered(
        "_restoreUndeliveredSubmits('c1');\n"
        "composer.value = '';\n"  # the reader deleted the restored draft…
        "_pruneRestoredSubmitIds();\n"  # …(the composer's input listener runs this)
        "process.stdout.write(JSON.stringify({ later: _takeRestoredSubmitId('hello') }));\n",
        initial_pending={"s1": {"chatId": "c1", "text": "hello", "afterMessageId": None}},
    )
    assert cleared["later"] is None, "a later 'hello' is a new message, not the old submit"
    edited = _run_undelivered(
        "_restoreUndeliveredSubmits('c1');\n"
        "composer.value = 'hell';\n"
        "_pruneRestoredSubmitIds();\n"
        "process.stdout.write(JSON.stringify({ later: _takeRestoredSubmitId('hello') }));\n",
        initial_pending={"s1": {"chatId": "c1", "text": "hello", "afterMessageId": None}},
    )
    assert edited["later"] is None
    appended = _run_undelivered(
        "_restoreUndeliveredSubmits('c1');\n"
        "composer.value = 'hello there';\n"  # still holds the draft as restored
        "_pruneRestoredSubmitIds();\n"
        "process.stdout.write(JSON.stringify({ edited: _takeRestoredSubmitId('hello there'), asRestored: _takeRestoredSubmitId('hello') }));\n",
        initial_pending={"s1": {"chatId": "c1", "text": "hello", "afterMessageId": None}},
    )
    assert appended["edited"] is None, "the edited message is a new one"
    assert appended["asRestored"] == "s1"
    other_chat = _run_undelivered(
        "_restoreUndeliveredSubmits('c1');\n"
        "currentChatId = 'c2';\n"
        "process.stdout.write(JSON.stringify({ elsewhere: _takeRestoredSubmitId('hello') }));\n",
        initial_pending={"s1": {"chatId": "c1", "text": "hello", "afterMessageId": None}},
    )
    assert other_chat["elsewhere"] is None, "the same words in another conversation are a new message"
    # Wired where the draft can change under the id: every composer edit, and
    # the submit path right after it empties the composer.
    js = _read()
    listener = js[js.index('$("chat-input").addEventListener("input", () => {') :]
    assert "_pruneRestoredSubmitIds();" in listener[: listener.index("});")]
    submit = js[js.index("async function submitUserMessage(") :]
    take = submit.index("const submitId = _takeRestoredSubmitId(text) || _newSubmitId();")
    clear = submit.index('ta.value = "";')
    prune = submit.index("_pruneRestoredSubmitIds();")
    assert take < clear < prune < submit.index('ws.send(JSON.stringify({ type: "user_msg"')


def test_a_401_during_the_reconciliation_stashes_the_lost_text_for_after_sign_in():
    """Devin Review on #2701, round 5: the lookup's 401 used to put the text
    back in memory only, while the ticket fetch beside it answered the same
    401 with a navigation to /login — the composer, and the text, died with
    the page. Now the texts go into the per-conversation stash the boot block
    recovers, the 401 is handled here too (in case this lookup was the one
    to see it), and the restore is silent: the expiry sentence is the note."""
    res = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'").replace(
            "pending: [..._pendingUndeliveredSubmits.keys()], fetched",
            "pending: [..._pendingUndeliveredSubmits.keys()], fetched, expired, stash: storage.get('agnes-chat-draft:c1') || null",
        ),
        initial_pending={
            "sA": {"chatId": "c1", "text": "first lost", "afterMessageId": "m9"},
            "sB": {"chatId": "c1", "text": "second lost", "afterMessageId": "m9"},
        },
        fetch_status=401,
    )
    assert json.loads(res["stash"]) == {"text": "first lost\n\nsecond lost", "attachments": []}
    assert res["expired"] == [401]
    assert res["composerValue"] == "first lost\n\nsecond lost"
    assert res["pending"] == []
    assert res["notes"] == [], "no second note beside the expiry sentence"
    # Not for a 403 (the reader IS signed in; chat access was revoked): the
    # page stays, and an in-memory restore is all that is wanted.
    revoked = _run_undelivered(
        _RECONCILE.replace("CHAT", "'c1'").replace(
            "pending: [..._pendingUndeliveredSubmits.keys()], fetched",
            "pending: [..._pendingUndeliveredSubmits.keys()], fetched, expired, stash: storage.get('agnes-chat-draft:c1') || null",
        ),
        initial_pending={"s1": {"chatId": "c1", "text": "lost", "afterMessageId": "m9"}},
        fetch_status=403,
    )
    assert revoked["stash"] is None
    assert revoked["expired"] == []
    assert revoked["composerValue"] == "lost"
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


def test_reconnect_budget_exhausted_refills_the_composer_and_notes():
    """The OTHER exit from `_scheduleWsReconnect` — no more attempts left, so
    there will be no reload to check a tail against. Restore unconditionally."""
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
        "const composer = { value: '' };\n"
        "const $ = (id) => (id === 'chat-input' ? composer : null);\n"
        "function _setComposerText(ta, value) { ta.value = value; }\n"
        "function autosizeComposer() {}\n"
        "const notes = [];\n"
        "function renderSystemNote(text, tone) { notes.push({ text, tone }); }\n"
        "const SAY = { undeliveredSubmit: 'UNDELIVERED_SENTINEL' };\n"
        + _reconnect_block()
        + _undelivered_submit_block()
        + "_pendingUndeliveredSubmits.set('s1', { chatId: 'c1', text: 'hello there' });\n"
        + (
            "(async () => {\n"
            "  _scheduleWsReconnect('c1');\n"
            "  await fire(0);\n"
            "  await fire(1);\n"
            "  await fire(2);\n"
            "  process.stdout.write(JSON.stringify({\n"
            "    composerValue: composer.value, notes, pending: [..._pendingUndeliveredSubmits.keys()], turnFlags,\n"
            "  }));\n"
            "})();\n"
        )
    )
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout)
    assert res["composerValue"] == "hello there"
    assert res["notes"] == [{"text": "UNDELIVERED_SENTINEL", "tone": "warn"}]
    assert res["pending"] == []
    # #2156's own guard, unaffected by the new call: still taken down.
    assert res["turnFlags"] == [False]


def _error_case_block() -> str:
    """The `case "error": { ... }` block alone, real switch-case labels so a
    caller's own `switch (frame.type) { … }` dispatches into it unmodified —
    same technique `_ready_case_block()` uses for the `ready` case."""
    js = _read()
    frames = js[js.index("function handleFrame(frame)") :]
    start = frames.index('case "error": {')
    end = frames.index('case "done":', start)
    return frames[start:end]


def test_delivery_failed_frame_notes_and_refills_without_scheduling_a_reconnect():
    """The server's own answer for gap B (app/api/chat.py's `ws_stream`): an
    exception between receiving this submit and persisting it, sent as a
    frame on the SAME socket instead of just closing it. One note (the
    server's copy via `chatErrorCopy`, not a second one from chat.js's own
    restore), the composer back, and nothing here ever touches the socket —
    unlike a reconnect, there is no "give up and reconnect" path to trigger."""
    block = _error_case_block()
    assert "_scheduleWsReconnect(" not in block, "delivery_failed must never itself schedule a reconnect"
    assert "ws.close(" not in block, "delivery_failed must leave the socket open"
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    harness = (
        '"use strict";\n'
        "let currentChatId = 'c1';\n"
        "const composer = { value: '' };\n"
        "const $ = (id) => (id === 'chat-input' ? composer : null);\n"
        "function _setComposerText(ta, value) { ta.value = value; }\n"
        "function autosizeComposer() {}\n"
        "const notes = [];\n"
        "function renderSystemNote(text, tone) { notes.push({ text, tone }); }\n"
        "const SAY = { undeliveredSubmit: 'UNDELIVERED_SENTINEL' };\n"
        + _undelivered_submit_block()
        + "const bubble = { isConnected: true, removed: false, remove() { this.removed = true; } };\n"
        + "_pendingUndeliveredSubmits.set('this-submit', { chatId: 'c1', text: 'hello there', el: bubble });\n"
        + (
            "function _flushStreamingTail() {}\n"
            "function chatErrorCopy(msg, kind) { return kind === 'delivery_failed' ? SAY.undeliveredSubmit : `copy:${kind}`; }\n"
            "function chatErrorTone() { return 'warn'; }\n"
            "const statuses = [];\n"
            "function setStatus(text, tone) { statuses.push({ text, tone }); }\n"
            "function setTurnInFlight() {}\n"
            "function onboardingNoteTurnEnded() {}\n"
            "function _collapseFinishedToolCalls() {}\n"
            "function submitUserMessage() {}\n"
            "const frame = { type: 'error', kind: 'delivery_failed', message: 'boom', client_msg_id: 'this-submit' };\n"
            "switch (frame.type) {\n" + block + "\n}\n"
            "process.stdout.write(JSON.stringify({"
            " composerValue: composer.value, notes, pending: [..._pendingUndeliveredSubmits.keys()], statuses, bubbleRemoved: bubble.removed"
            " }));\n"
        )
    )
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout)
    assert res["composerValue"] == "hello there"
    # Exactly one note — proof `_restoreUndeliveredSubmit({ note: false })`
    # did not render a second one alongside chatErrorCopy's.
    assert res["notes"] == [{"text": "UNDELIVERED_SENTINEL", "tone": "warn"}]
    assert res["pending"] == []
    # No raw `Error: delivery_failed (…)` pill: `done` never clears the status
    # line, so it would outlive the resend and every later turn (seen live).
    assert res["statuses"] == [], res["statuses"]
    # The optimistic bubble leaves with the text: a transcript showing the
    # message as sent beside a note saying it never arrived contradicts itself.
    assert res["bubbleRemoved"] is True


def test_a_persisted_delivery_failure_keeps_the_bubble_and_does_not_refill():
    """Devin Review on #2701: when the row was persisted and only the
    hand-off to the runner failed, a refill invites a resend that lands a
    second copy. `persisted: true` keeps the bubble, drops the tracker and
    renders the persisted sentence instead."""
    block = _error_case_block()
    assert "_scheduleWsReconnect(" not in block, "delivery_failed must never itself schedule a reconnect"
    assert "ws.close(" not in block, "delivery_failed must leave the socket open"
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    harness = (
        '"use strict";\n'
        "let currentChatId = 'c1';\n"
        "const composer = { value: '' };\n"
        "const $ = (id) => (id === 'chat-input' ? composer : null);\n"
        "function _setComposerText(ta, value) { ta.value = value; }\n"
        "function autosizeComposer() {}\n"
        "const notes = [];\n"
        "function renderSystemNote(text, tone) { notes.push({ text, tone }); }\n"
        "const SAY = { undeliveredSubmit: 'UNDELIVERED_SENTINEL' };\n"
        + _undelivered_submit_block()
        + "const bubble = { isConnected: true, removed: false, remove() { this.removed = true; } };\n"
        + "_pendingUndeliveredSubmits.set('this-submit', { chatId: 'c1', text: 'hello there', el: bubble });\n"
        + (
            "function _flushStreamingTail() {}\n"
            "function chatErrorCopy(msg, kind, opts) { return opts && opts.persisted ? 'PERSISTED_SENTINEL' : SAY.undeliveredSubmit; }\n"
            "function chatErrorTone() { return 'warn'; }\n"
            "const statuses = [];\n"
            "function setStatus(text, tone) { statuses.push({ text, tone }); }\n"
            "function setTurnInFlight() {}\n"
            "function onboardingNoteTurnEnded() {}\n"
            "function _collapseFinishedToolCalls() {}\n"
            "function submitUserMessage() {}\n"
            "const frame = { type: 'error', kind: 'delivery_failed', message: 'boom', persisted: true, client_msg_id: 'this-submit' };\n"
            "switch (frame.type) {\n" + block + "\n}\n"
            "process.stdout.write(JSON.stringify({"
            " composerValue: composer.value, notes, pending: [..._pendingUndeliveredSubmits.keys()], statuses, bubbleRemoved: bubble.removed"
            " }));\n"
        )
    )
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout)
    assert res["composerValue"] == "", "a persisted submit must not come back for a resend"
    # Exactly one note — proof `_restoreUndeliveredSubmit({ note: false })`
    # did not render a second one alongside chatErrorCopy's.
    assert res["notes"] == [{"text": "PERSISTED_SENTINEL", "tone": "warn"}]
    assert res["pending"] == []
    # No raw `Error: delivery_failed (…)` pill: `done` never clears the status
    # line, so it would outlive the resend and every later turn (seen live).
    assert res["statuses"] == [], res["statuses"]
    # The optimistic bubble leaves with the text: a transcript showing the
    # message as sent beside a note saying it never arrived contradicts itself.
    assert res["bubbleRemoved"] is False, "the persisted row is on screen for good"


def test_handle_frame_settles_a_submit_only_on_its_own_answer():
    """Devin Review on #2701: a late `runner_ready`, another turn's tokens, a
    co-driver's frame or a broadcast runner error used to clear the tracker
    on sight, so a failure that came later could not restore the draft. Only
    the server's `user_message_ack` / `user_message_nack` carrying THIS
    submit's client_msg_id — or a `delivery_failed` naming it — settle it."""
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
            "const composer = { value: '' };\n"
            "const $ = (id) => (id === 'chat-input' ? composer : null);\n"
            "function _setComposerText(ta, value) { ta.value = value; }\n"
            "function autosizeComposer() {}\n"
            "const notes = [];\n"
            "function renderSystemNote(text, tone) { notes.push({ text, tone }); }\n"
            "const SAY = { undeliveredSubmit: 'UNDELIVERED_SENTINEL' };\n"
            + _undelivered_submit_block()
            + "const bubble = { isConnected: true, removed: false, remove() { this.removed = true; } };\n"
            + "_pendingUndeliveredSubmits.set('this-submit', { chatId: 'c1', text: 'hello', el: bubble });\n"
            + f"const frame = {frame};\n"
            + "switch (frame.type) {\n"
            + ack_cases
            + "\n}\n"
            "process.stdout.write(JSON.stringify({ pending: [..._pendingUndeliveredSubmits.keys()], composerValue: composer.value, bubbleRemoved: bubble.removed }));\n"
        )
        out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
        assert out.returncode == 0, out.stderr
        res = json.loads(out.stdout)
        assert res["pending"] == expect_left, (frame, res)
        assert res["composerValue"] == "", "settling never puts text back"
        assert res["bubbleRemoved"] is expect_bubble_removed, (frame, res)
    # A broadcast runner error is not an answer to a submit: the error case
    # touches the tracker only for an answer that names one (or an older
    # server's unnamed `delivery_failed`), through the helpers.
    error_case = _error_case_block()
    assert "_settlePendingSubmit(currentChatId, frame.client_msg_id)" in error_case
    assert "_pendingUndeliveredSubmits" not in error_case
    assert 'frame.kind === "delivery_failed"' in error_case


def _run_error_case(frame_literal: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    harness = (
        '"use strict";\n'
        "let currentChatId = 'c1';\n"
        "const composer = { value: '' };\n"
        "const $ = (id) => (id === 'chat-input' ? composer : null);\n"
        "function _setComposerText(ta, value) { ta.value = value; }\n"
        "function autosizeComposer() {}\n"
        "const notes = [];\n"
        "function renderSystemNote(text, tone) { notes.push({ text, tone }); }\n"
        "const SAY = { undeliveredSubmit: 'UNDELIVERED_SENTINEL' };\n"
        + _undelivered_submit_block()
        + "const bubble = { isConnected: true, removed: false, remove() { this.removed = true; } };\n"
        + "_pendingUndeliveredSubmits.set('this-submit', { chatId: 'c1', text: 'hello there', el: bubble });\n"
        + (
            "function _flushStreamingTail() {}\n"
            "function chatErrorCopy(msg, kind) { return `copy:${kind}`; }\n"
            "function chatErrorTone() { return 'warn'; }\n"
            "const statuses = [];\n"
            "function setStatus(text, tone) { statuses.push({ text, tone }); }\n"
            "function setTurnInFlight() {}\n"
            "function onboardingNoteTurnEnded() {}\n"
            "function _collapseFinishedToolCalls() {}\n"
            "function submitUserMessage() {}\n"
            f"const frame = {frame_literal};\n"
            "switch (frame.type) {\n" + _error_case_block() + "\n}\n"
            "process.stdout.write(JSON.stringify({"
            " composerValue: composer.value, notes, pending: [..._pendingUndeliveredSubmits.keys()], statuses, bubbleRemoved: bubble.removed"
            " }));\n"
        )
    )
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_runner_not_ready_naming_the_submit_puts_its_text_back():
    """Devin Review on #2701, round 5: sixty misses waiting for the sandbox
    answered with a `runner_not_ready` that named no submit, so the tracker
    kept waiting for an answer that had already come — the composer empty,
    the text gone. Named (the server now sends `client_msg_id`), it is the
    same answer as an unpersisted `delivery_failed`: text back, one note (the
    server's copy), no raw pill to outlive the resend."""
    res = _run_error_case(
        "{ type: 'error', kind: 'runner_not_ready', message: 'Runner did not become ready within 30 s.',"
        " persisted: false, client_msg_id: 'this-submit' }"
    )
    assert res["composerValue"] == "hello there"
    assert res["pending"] == []
    assert res["bubbleRemoved"] is True
    assert res["notes"] == [{"text": "copy:runner_not_ready", "tone": "warn"}]
    assert res["statuses"] == [], res["statuses"]
    # An older server's unnamed one is still just a broadcast about the turn:
    # the tracker is left alone (the reconciliation settles it later) and the
    # raw pair stays on the status line as before.
    unnamed = _run_error_case(
        "{ type: 'error', kind: 'runner_not_ready', message: 'Runner did not become ready within 30 s.' }"
    )
    assert unnamed["composerValue"] == ""
    assert unnamed["pending"] == ["this-submit"]
    assert unnamed["bubbleRemoved"] is False
    assert len(unnamed["statuses"]) == 1


def test_submit_marks_the_pending_submit_only_after_it_actually_sent():
    """Set after `ws.send`, never before — every earlier return in this
    function (onboarding takeover, runner not ready, socket dropped) must
    leave nothing pending, since nothing left this tab."""
    js = _read()
    submit = js[js.index("async function submitUserMessage(text, { echo = true } = {}) {") :]
    send_idx = submit.index('ws.send(JSON.stringify({ type: "user_msg"')
    pending_idx = submit.index(
        "_pendingUndeliveredSubmits.set(submitId, { chatId: currentChatId, text, el: echoedBubble, afterMessageId });"
    )
    assert send_idx < pending_idx
