"""`builder_preview.js` driven under node with a scripted socket.

The service is the session/socket/stream half of both builder pages, and
the review of #2699 found the two ways it could strand a page: a turn
stopped before its first token ended with `done` alone (no handler → the
composer stayed locked), and a socket that died before `onopen` never
settled the pending `send` (no fallback, and the dead socket sat under the
session key looking reusable). Both are frame-ordering facts a browser test
would have to race to reproduce; here the socket is scripted.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PREVIEW = ROOT / "app" / "web" / "static" / "js" / "components" / "builder_preview.js"


def _node(script: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


_HARNESS = r"""
global.window = global;
global.location = { protocol: 'https:', host: 'agnes.test' };
global.document = { addEventListener() {}, querySelector: () => null };
const SOCKETS = [];
class FakeSocket {
  constructor(url) { this.url = url; this.readyState = 0; this.sent = []; SOCKETS.push(this); }
  send(s) { this.sent.push(JSON.parse(s)); }
  close() { this.readyState = 3; }
  open() { this.readyState = 1; this.onopen && this.onopen(); }
  frame(f) { this.onmessage && this.onmessage({ data: JSON.stringify(f) }); }
}
FakeSocket.OPEN = 1;
global.WebSocket = FakeSocket;
global.fetch = async () => ({ ok: true, status: 201, json: async () => ({ id: 's1', ws_url: '/api/chat/sessions/s1/stream?ticket=t' }) });
const tick = () => new Promise((r) => setTimeout(r, 0));
"""


def _run(body: str) -> dict:
    return _node(_HARNESS + PREVIEW.read_text(encoding="utf-8") + "\n" + body)


def test_a_turn_stopped_before_its_first_token_unlocks_the_pane():
    out = _run(
        r"""
(async () => {
  const p = BuilderPreview({ resolveSlug: () => '', sessionExtras: () => ({ profile: 'agent-builder' }) });
  const sent = p.send('hello');
  await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  const busyAfterSend = p.state.busy;
  p.cancel();
  ws.frame({ type: 'done' });
  console.log(JSON.stringify({ busyAfterSend, busyAfterDone: p.state.busy,
    cancelSent: ws.sent.some((f) => f.type === 'cancel'), userMsgSent: ws.sent.some((f) => f.type === 'user_msg') }));
})();
"""
    )
    assert out["userMsgSent"] and out["cancelSent"]
    assert out["busyAfterSend"] is True
    assert out["busyAfterDone"] is False, "done alone must unlock the composer"


def test_done_does_not_unlock_under_a_reply_still_being_processed():
    out = _run(
        r"""
(async () => {
  let finish;
  const p = BuilderPreview({ resolveSlug: () => '', onAssistant: () => new Promise((r) => { finish = r; }) });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'assistant_message', content: 'raw reply' });
  ws.frame({ type: 'done' });
  const busyWhileProcessing = p.state.busy;
  finish('shown'); await tick(); await tick();
  console.log(JSON.stringify({ busyWhileProcessing, busyAfter: p.state.busy, shown: p.state.msgs.map((m) => m.text) }));
})();
"""
    )
    assert out["busyWhileProcessing"] is True, "done must not end a turn whose reply is still in flight"
    assert out["busyAfter"] is False
    assert out["shown"] == ["hello", "shown"]


def test_a_socket_that_dies_before_opening_fails_the_send_and_clears_the_session():
    out = _run(
        r"""
(async () => {
  const p = BuilderPreview({ resolveSlug: () => '', noun: 'The assistant' });
  let rejected = null;
  const sent = p.send('hello').catch((e) => { rejected = { message: e.message, kind: e.kind }; });
  await tick(); await tick();
  const ws = SOCKETS[0]; ws.onerror(); ws.onclose();
  await sent; await tick();
  console.log(JSON.stringify({ rejected, socketCleared: p.state.socket === null, keyCleared: p.state.key === null,
    busy: p.state.busy, err: p.state.err }));
})();
"""
    )
    assert out["rejected"] and out["rejected"]["kind"] == "socket"
    assert out["socketCleared"] and out["keyCleared"], "a dead socket must not sit under the session key"
    assert out["busy"] is False
    assert out["err"].startswith("The assistant")


def test_tool_call_and_question_frames_reach_the_page():
    out = _run(
        r"""
(async () => {
  const calls = [];
  const p = BuilderPreview({ resolveSlug: () => '', onToolCall: (f) => calls.push(f.tool) });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'tool_call', tool: 'MCP_HOST_AGENT_BUILDER_PROPOSE', args: { patch: { name: 'X' } } });
  ws.frame({ type: 'question_request', request_id: 'q1', questions: [{ question: 'Who?', options: [{ label: 'A' }] }] });
  const parked = !!p.state.question;
  const ok = p.answerQuestion('q1', { answers: { 'Who?': 'A' } });
  console.log(JSON.stringify({ calls, parked, ok, cleared: p.state.question === null,
    answer: ws.sent.find((f) => f.type === 'question_answer') }));
})();
"""
    )
    assert out["calls"] == ["MCP_HOST_AGENT_BUILDER_PROPOSE"]
    assert out["parked"] and out["ok"] and out["cleared"]
    assert out["answer"] == {"type": "question_answer", "request_id": "q1", "answers": {"Who?": "A"}}


def test_a_socket_dropped_under_a_parked_card_retires_the_card():
    out = _run(
        r"""
(async () => {
  const p = BuilderPreview({ resolveSlug: () => '', noun: 'The assistant' });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'question_request', request_id: 'q1', questions: [{ question: 'Who?', options: [{ label: 'A' }] }] });
  const parked = !!p.state.question;
  ws.onclose();
  console.log(JSON.stringify({ parked, cleared: p.state.question === null && p.state.approval === null,
    busy: p.state.busy, err: p.state.err, answerable: p.answerQuestion('q1', { answers: { 'Who?': 'A' } }) }));
})();
"""
    )
    assert out["parked"] and out["cleared"], "a card whose socket is gone can never be answered — retire it"
    assert out["busy"] is False and out["answerable"] is False
    assert "lost its connection" in out["err"]


def test_a_reply_still_processing_when_the_service_is_reset_touches_the_new_state_not_at_all():
    """`reset()` swaps the closure's state; the old reply's continuation must
    not push stale text into the next session or unlock its turn."""
    out = _run(
        r"""
(async () => {
  let finish; let updates = 0;
  const p = BuilderPreview({ resolveSlug: () => '', onAssistant: () => new Promise((r) => { finish = r; }), onUpdate: () => { updates++; } });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'assistant_message', content: 'old reply' });
  p.reset();
  const fresh = p.state; const updatesBefore = updates;
  // A new turn on the new session, still in flight when the old reply lands.
  const sent2 = p.send('next'); await tick(); await tick();
  SOCKETS[1].open(); await sent2; await tick();
  const busyBefore = p.state.busy;
  finish('shown late'); await tick(); await tick();
  console.log(JSON.stringify({ sameState: fresh === p.state, busyBefore, busyAfter: p.state.busy,
    msgs: p.state.msgs.map((m) => m.text), updatesDelta: updates - updatesBefore }));
})();
"""
    )
    assert out["sameState"] and out["busyBefore"] is True
    assert out["busyAfter"] is True, "the old reply must not unlock the new session's turn"
    assert out["msgs"] == ["next"], "the old reply must not land in the new session"


def test_a_queued_frame_from_the_old_socket_cannot_touch_the_new_state():
    """`reset()` swaps the state; a `done` the browser had already queued
    from the old socket must not unlock the new session's turn."""
    out = _run(
        r"""
(async () => {
  let finish;
  const p = BuilderPreview({ resolveSlug: () => '', onAssistant: () => new Promise((r) => { finish = r; }) });
  const sent = p.send('hello'); await tick(); await tick();
  const old = SOCKETS[0]; old.open(); await sent; await tick();
  old.frame({ type: 'assistant_message', content: 'old reply' });
  p.reset();
  const sent2 = p.send('next'); await tick(); await tick();
  SOCKETS[1].open(); await sent2; await tick();
  old.frame({ type: 'done' });          // queued before close, delivered after reset
  old.frame({ type: 'token', text: 'zzz' });
  const busy = p.state.busy, stream = p.state.stream;
  finish('late'); await tick(); await tick();
  console.log(JSON.stringify({ busy, stream, busyAfter: p.state.busy, msgs: p.state.msgs.map((m) => m.text) }));
})();
"""
    )
    assert out["busy"] is True and out["stream"] == "", "a stale done/token must not reach the new state"
    assert out["busyAfter"] is True and out["msgs"] == ["next"]


def test_reset_while_connecting_settles_the_pending_send():
    """A send made while the socket was still connecting must not hang
    forever when the builder is reset underneath it."""
    out = _run(
        r"""
(async () => {
  const p = BuilderPreview({ resolveSlug: () => '' });
  let settled = null;
  const sent = p.send('hello').then(() => { settled = 'resolved'; }, (e) => { settled = e.kind; });
  await tick(); await tick();            // session created, socket connecting (never opened)
  p.reset();
  await sent; await tick();
  console.log(JSON.stringify({ settled, newBusy: p.state.busy }));
})();
"""
    )
    assert out["settled"] == "cancelled"
    assert out["newBusy"] is False


def test_reset_during_the_session_post_cancels_the_open_and_leaves_the_new_state_alone():
    """The phases BEFORE the socket exists (resolveSlug, the session POST)
    used to run against the mutable state: a reset during the POST let the
    late response install a socket into the replacement state and its reply
    reach the new pane. Every phase now belongs to the state it started on."""
    out = _run(
        r"""
(async () => {
  let resolveFetch;
  global.fetch = () => new Promise((r) => { resolveFetch = r; });
  const p = BuilderPreview({ resolveSlug: () => '' });
  let settled = null;
  const sent = p.send('hello').then(() => { settled = 'resolved'; }, (e) => { settled = e.kind; });
  await tick(); await tick();            // resolveSlug done, session POST pending
  p.reset();
  const fresh = p.state;
  resolveFetch({ ok: true, status: 201, json: async () => ({ id: 'late', ws_url: '/late' }) });
  await sent; await tick(); await tick();
  console.log(JSON.stringify({ settled, socketsOpened: SOCKETS.length, newSession: fresh.session, newSocket: fresh.socket, newBusy: fresh.busy, newErr: fresh.err }));
})();
"""
    )
    assert out["settled"] == "cancelled"
    assert out["socketsOpened"] == 0, "a late session response must not open a socket into the new state"
    assert out["newSession"] is None and out["newSocket"] is None
    assert out["newBusy"] is False and out["newErr"] is None


def test_a_dropped_socket_reconnects_the_same_session_with_a_fresh_ticket():
    """A post-open drop keeps the session: the next send mints a ticket for
    it (POST /sessions/{id}/ticket) instead of opening a new conversation
    under the same visible transcript."""
    out = _run(
        r"""
(async () => {
  const CALLS = [];
  global.fetch = async (url, init) => {
    CALLS.push((init && init.method) + ' ' + url);
    if (/\/ticket$/.test(url)) return { ok: true, status: 201, json: async () => ({ ticket: 't2', ws_url: '/api/chat/sessions/s1/stream?ticket=t2' }) };
    return { ok: true, status: 201, json: async () => ({ id: 's1', ws_url: '/api/chat/sessions/s1/stream?ticket=t1' }) };
  };
  const p = BuilderPreview({ resolveSlug: () => '' });
  const sent = p.send('hello'); await tick(); await tick();
  const ws1 = SOCKETS[0]; ws1.open(); await sent; await tick();
  ws1.onclose();                              // dropped after opening
  const kept = p.state.session && p.state.session.id;
  const sent2 = p.send('again'); await tick(); await tick(); await tick();
  const ws2 = SOCKETS[1]; ws2.open(); await sent2; await tick();
  console.log(JSON.stringify({ kept, calls: CALLS, sockets: SOCKETS.map((s) => s.url), sid: p.state.session.id,
    secondSent: ws2.sent.some((f) => f.type === 'user_msg' && f.text === 'again') }));
})();
"""
    )
    assert out["kept"] == "s1", "the session must survive the drop"
    assert out["calls"] == ["POST /api/chat/sessions", "POST /api/chat/sessions/s1/ticket"]
    assert out["sockets"][1].endswith("ticket=t2") and out["sid"] == "s1" and out["secondSent"]


def test_a_session_the_server_no_longer_has_is_replaced_by_a_fresh_one():
    out = _run(
        r"""
(async () => {
  let n = 0;
  global.fetch = async (url, init) => {
    if (/\/ticket$/.test(url)) return { ok: false, status: 404, json: async () => ({ detail: 'gone' }) };
    n += 1; return { ok: true, status: 201, json: async () => ({ id: 's' + n, ws_url: '/api/chat/sessions/s' + n + '/stream?ticket=t' }) };
  };
  const p = BuilderPreview({ resolveSlug: () => '' });
  const sent = p.send('hello'); await tick(); await tick();
  SOCKETS[0].open(); await sent; await tick();
  SOCKETS[0].onclose();
  const sent2 = p.send('again'); await tick(); await tick(); await tick(); await tick();
  SOCKETS[1].open(); await sent2; await tick();
  console.log(JSON.stringify({ sid: p.state.session.id, sockets: SOCKETS.length }));
})();
"""
    )
    assert out["sid"] == "s2" and out["sockets"] == 2


def test_send_without_extras_sends_the_frame_it_always_did_plus_a_submit_id():
    """`send(text, extra)` grew a second argument for the artifact companion
    page; a caller that passes none must put the same frame on the socket —
    plus `client_msg_id`, the opaque per-submit id the web chat sends too,
    which is what lets the server NAME its refusal of this submit (a
    sender-limit nack is sent only for a frame that carries one)."""
    out = _run(
        r"""
(async () => {
  const p = BuilderPreview({ resolveSlug: () => '' });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'assistant_message', content: 'hi' }); await tick();
  const again = p.send('again'); await again; await tick();
  console.log(JSON.stringify({ frame: ws.sent[0], keys: Object.keys(ws.sent[0]), second: ws.sent[1].client_msg_id }));
})();
"""
    )
    assert out["keys"] == ["type", "text", "client_msg_id"]
    cmid = out["frame"].pop("client_msg_id")
    assert isinstance(cmid, str) and 8 <= len(cmid) <= 128 and cmid != out["second"]
    assert out["frame"] == {"type": "user_msg", "text": "hello"}


def test_send_with_a_selection_puts_it_on_the_user_msg_frame():
    out = _run(
        r"""
(async () => {
  const p = BuilderPreview({ resolveSlug: () => '' });
  const sel = { exact: 'US revenue', prefix: 'the ', suffix: ' bar' };
  const sent = p.send('why so high?', { selection: sel }); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  console.log(JSON.stringify({ frame: ws.sent[0], shown: p.state.msgs.map((m) => m.text) }));
})();
"""
    )
    assert isinstance(out["frame"].pop("client_msg_id"), str)
    assert out["frame"] == {
        "type": "user_msg",
        "text": "why so high?",
        "selection": {"exact": "US revenue", "prefix": "the ", "suffix": " bar"},
    }
    assert out["shown"] == ["why so high?"]


# ---------------------------------------------------------------------------
# A submit the server refused BEFORE persisting it comes back to the page
# ---------------------------------------------------------------------------

_REFUSAL_PAGE = r"""
const REFUSED = [];
const p = BuilderPreview({ resolveSlug: () => '', onRefused: (text, extra) => REFUSED.push([text, extra || null]) });
const sel = { exact: 'US revenue', prefix: '', suffix: '' };
const sent = p.send('why so high?', { selection: sel }); await tick(); await tick();
const ws = SOCKETS[0]; ws.open(); await sent; await tick();
const cmid = ws.sent[0].client_msg_id;
const shownAfterSend = p.state.msgs.map((m) => m.text);
"""


def test_a_sender_limit_nack_takes_the_undelivered_row_back_and_hands_the_draft_to_the_page():
    """The row pushed at send time stood for a message the server never
    persisted: after the nack it is gone from the transcript, the text is
    the pane's draft again and `onRefused` gets text + extra so the page can
    put the composer and its staged chip back. The composer is unlocked."""
    out = _run(
        "(async () => {"
        + _REFUSAL_PAGE
        + r"""
  ws.frame({ type: 'user_message_nack', client_msg_id: cmid, reason: 'sender_limit' });
  console.log(JSON.stringify({ shownAfterSend, shown: p.state.msgs.map((m) => m.text), draft: p.state.draft,
    refused: REFUSED, err: p.state.err, errKind: p.state.errKind, busy: p.state.busy }));
})();
"""
    )
    assert out["shownAfterSend"] == ["why so high?"] and out["shown"] == []
    assert out["draft"] == "why so high?"
    assert out["refused"] == [["why so high?", {"selection": {"exact": "US revenue", "prefix": "", "suffix": ""}}]]
    assert out["errKind"] == "sender_limit" and out["busy"] is False
    assert "limit" in out["err"].lower()


def test_the_specific_error_frame_is_not_overridden_by_the_generic_nack_that_follows():
    """A sender limit arrives as TWO frames: the manager's `error` naming the
    limit (`daily_budget`), then the route's nack naming only `sender_limit`.
    The sentence the reader keeps is the specific one; the row is taken back
    exactly once and the page told once."""
    out = _run(
        "(async () => {"
        + _REFUSAL_PAGE
        + r"""
  ws.frame({ type: 'error', kind: 'daily_budget', message: 'Daily spend cap of $10.00 reached. Try again tomorrow.' });
  const afterError = { shown: p.state.msgs.map((m) => m.text), err: p.state.err, refused: REFUSED.length };
  ws.frame({ type: 'user_message_nack', client_msg_id: cmid, reason: 'sender_limit' });
  console.log(JSON.stringify({ afterError, shown: p.state.msgs.map((m) => m.text), err: p.state.err,
    errKind: p.state.errKind, refused: REFUSED.length, draft: p.state.draft }));
})();
"""
    )
    assert out["afterError"]["shown"] == [] and out["afterError"]["refused"] == 1
    assert "Today's chat spending limit" in out["afterError"]["err"]
    assert out["err"] == out["afterError"]["err"] and out["errKind"] == "daily_budget"
    assert out["shown"] == [] and out["refused"] == 1 and out["draft"] == "why so high?"


def test_an_error_naming_the_submit_before_persist_takes_it_back_but_a_turn_error_does_not():
    """`persisted: false` + this submit's id (the artifact-attachment
    refusal, `delivery_failed` before the row) means the message never
    landed. An engine error mid-turn — no submit id, or the row persisted —
    is about the answer, and the question stays in the transcript."""
    out = _run(
        "(async () => {"
        + _REFUSAL_PAGE
        + r"""
  ws.frame({ type: 'error', kind: 'artifact_not_found', client_msg_id: cmid, persisted: false, message: 'One of the attached artifacts could not be found.' });
  const takenBack = { shown: p.state.msgs.map((m) => m.text), refused: REFUSED.length, err: p.state.err };
  const sent2 = p.send('second'); await sent2; await tick();
  ws.frame({ type: 'error', kind: 'engine_error', message: 'the model failed mid-answer' });
  const midTurn = { shown: p.state.msgs.map((m) => m.text), refused: REFUSED.length };
  const sent3 = p.send('third'); await sent3; await tick();
  ws.frame({ type: 'error', kind: 'delivery_failed', client_msg_id: ws.sent[2].client_msg_id, persisted: true, message: 'x' });
  const persisted = { shown: p.state.msgs.map((m) => m.text), refused: REFUSED.length };
  console.log(JSON.stringify({ takenBack, midTurn, persisted }));
})();
"""
    )
    assert out["takenBack"]["shown"] == [] and out["takenBack"]["refused"] == 1
    assert out["takenBack"]["err"] == "One of the attached artifacts could not be found."
    assert out["midTurn"]["shown"] == ["second"] and out["midTurn"]["refused"] == 1
    assert out["persisted"]["shown"] == ["second", "third"] and out["persisted"]["refused"] == 1


def test_a_companion_access_refusal_reads_as_a_closed_conversation():
    """The server re-checks a companion session's access on every turn and
    refuses with kind `companion_access` — as a nack before the turn runs,
    or as an error. Both unlock the composer and say what changed."""
    out = _run(
        r"""
(async () => {
  const p = BuilderPreview({ resolveSlug: () => '', noun: 'The companion' });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'user_message_nack', client_msg_id: null, reason: 'companion_access' });
  const afterNack = { busy: p.state.busy, err: p.state.err };
  const sent2 = p.send('again'); await tick(); await tick(); await sent2; await tick();
  ws.frame({ type: 'error', kind: 'companion_access', message: '' });
  console.log(JSON.stringify({ afterNack, afterError: { busy: p.state.busy, err: p.state.err } }));
})();
"""
    )
    closed = "This conversation is closed — you no longer have access, or chat was turned off."
    assert out["afterNack"] == {"busy": False, "err": closed}
    assert out["afterError"] == {"busy": False, "err": closed}


def test_a_seat_reporting_a_turn_in_flight_paints_the_working_state_until_the_answer_lands():
    """Review round on PR C: a page that adopted a session and reconnected
    mid-answer used to sit idle — `adopt()` restored only the id and no
    frame said an answer was being written. The seat's own `ready` frame
    carries `turn_in_flight`; the pane goes busy on it and the turn's own
    `assistant_message` clears it, with the answer in the transcript."""
    out = _run(
        r"""
(async () => {
  const p = BuilderPreview({ resolveSlug: () => '', sessionKey: () => 'k' });
  p.adopt({ id: 'old1' });
  global.fetch = async (url) => ({ ok: true, status: 201, json: async () => ({ ws_url: '/api/chat/sessions/old1/stream?ticket=t2' }) });
  const connected = p.connect();
  await tick(); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await connected; await tick();
  const afterOpen = { busy: p.state.busy, sent: ws.sent.length, url: ws.url };
  // The server's real order: the seat replays the turn's buffered tokens
  // BEFORE its `ready` — the prefix must survive the busy mark.
  ws.frame({ type: 'token', text: 'Beca' });
  ws.frame({ type: 'ready', turn_in_flight: true });
  const afterReady = { busy: p.state.busy, stream: p.state.stream };
  ws.frame({ type: 'token', text: 'use.' });
  ws.frame({ type: 'assistant_message', content: 'Because.' });
  ws.frame({ type: 'done' });
  console.log(JSON.stringify({ afterOpen, afterReady, after: { busy: p.state.busy, msgs: p.state.msgs, session: p.state.session.id } }));
})();
"""
    )
    # Reconnected to the ADOPTED session with a fresh ticket, and sent no turn.
    assert out["afterOpen"] == {
        "busy": False,
        "sent": 0,
        "url": "wss://agnes.test/api/chat/sessions/old1/stream?ticket=t2",
    }
    assert out["afterReady"] == {"busy": True, "stream": "Beca"}
    assert out["after"] == {"busy": False, "msgs": [{"role": "assistant", "text": "Because."}], "session": "old1"}


def test_a_seat_reporting_no_turn_leaves_an_idle_pane_idle():
    out = _run(
        r"""
(async () => {
  const p = BuilderPreview({ resolveSlug: () => '', sessionKey: () => 'k' });
  p.adopt({ id: 'old1' });
  global.fetch = async () => ({ ok: true, status: 201, json: async () => ({ ws_url: '/api/chat/sessions/old1/stream?ticket=t2' }) });
  const connected = p.connect(); await tick(); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await connected; await tick();
  ws.frame({ type: 'ready', turn_in_flight: false });
  ws.frame({ type: 'approval_request', request_id: 'a1', tool: 'Bash' });
  console.log(JSON.stringify({ busy: p.state.busy, approval: p.state.approval && p.state.approval.request_id }));
})();
"""
    )
    assert out["busy"] is False
    # A card the server replays to the new seat is parked on the pane.
    assert out["approval"] == "a1"


def test_a_refusal_names_its_kind_beside_the_copy():
    """`errKind` is what a page uses to tell a companion's terminal refusal
    from a retryable failure (the companion page offers a fresh start on
    the former only). Cleared by the next send."""
    out = _run(
        r"""
(async () => {
  const p = BuilderPreview({ resolveSlug: () => '' });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'user_message_nack', reason: 'companion_access' });
  const nack = p.state.errKind;
  const sent2 = p.send('again'); await tick(); await sent2;
  const cleared = p.state.errKind;
  ws.frame({ type: 'error', kind: 'runner_not_ready', message: '' });
  console.log(JSON.stringify({ nack, cleared, error: p.state.errKind }));
})();
"""
    )
    assert out == {"nack": "companion_access", "cleared": None, "error": "runner_not_ready"}


def test_an_assistant_frame_keeps_its_sources_on_the_message():
    """#2983: the server stamps its provenance (`sources`) on the
    `assistant_message` frame; the message the pane keeps carries it, so a
    page that draws sources (the artifact companion) has them without a
    refetch — and a frame without one leaves the message exactly as before."""
    out = _run(
        r"""
(async () => {
  const p = BuilderPreview({ resolveSlug: () => '', sessionExtras: () => ({ profile: 'artifact-companion' }) });
  const sent = p.send('hello');
  await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'assistant_message', content: 'One.', sources: { declared: false, claims: [{ kind: 'artifact', ref: 'art1', title: 'T', url: 'https://hub.example.com/p/s' }] } });
  ws.frame({ type: 'done' });
  const again = p.send('more'); await tick(); await tick(); await again; await tick();
  ws.frame({ type: 'assistant_message', content: 'Two.' });
  ws.frame({ type: 'done' });
  console.log(JSON.stringify(p.state.msgs.filter((m) => m.role === 'assistant')));
})();
"""
    )
    assert out == [
        {
            "role": "assistant",
            "text": "One.",
            "sources": {
                "declared": False,
                "claims": [{"kind": "artifact", "ref": "art1", "title": "T", "url": "https://hub.example.com/p/s"}],
            },
        },
        {"role": "assistant", "text": "Two."},
    ]


def test_a_late_nack_for_an_earlier_submit_does_not_retract_the_current_one():
    """Devin: `takeBack` ignored the nack's `client_msg_id`, so a nack for
    submit A arriving after B was sent retracted B. A nack naming another
    submit is ignored; one naming the pending submit — or carrying no id
    (an older server) — takes it back."""
    out = _run(
        r"""
(async () => {
  const REFUSED = [];
  const p = BuilderPreview({ resolveSlug: () => '', onRefused: (t) => REFUSED.push(t) });
  const sent = p.send('first'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  const idA = ws.sent[0].client_msg_id;
  ws.frame({ type: 'assistant_message', content: 'ok' }); await tick();
  const sent2 = p.send('second'); await sent2; await tick();
  const idB = ws.sent[1].client_msg_id;
  ws.frame({ type: 'user_message_nack', client_msg_id: idA, reason: 'sender_limit' });
  const afterStale = { shown: p.state.msgs.map((m) => m.text), refused: REFUSED.slice(), pending: !!p.state.pending };
  ws.frame({ type: 'user_message_nack', client_msg_id: idB, reason: 'sender_limit' });
  const afterOwn = { shown: p.state.msgs.map((m) => m.text), refused: REFUSED.slice() };
  const sent3 = p.send('third'); await sent3; await tick();
  ws.frame({ type: 'user_message_nack', reason: 'companion_access' });
  console.log(JSON.stringify({ afterStale, afterOwn, noId: { shown: p.state.msgs.map((m) => m.text), refused: REFUSED } }));
})();
"""
    )
    assert out["afterStale"] == {"shown": ["first", "ok", "second"], "refused": [], "pending": True}
    assert out["afterOwn"] == {"shown": ["first", "ok"], "refused": ["second"]}
    assert out["noId"] == {"shown": ["first", "ok"], "refused": ["second", "third"]}


def test_a_daily_budget_refusal_tells_the_page_the_limit_is_spent():
    """The `/agents` Boundaries readout is a page-load snapshot; the gate's
    `daily_budget` frame is what tells the page to stop showing headroom
    (`agnes:daily-limit-reached`, Devin review on #3048). Other errors —
    including the per-conversation budget — must not."""
    out = _run(
        r"""
const EVENTS = [];
global.dispatchEvent = (e) => { EVENTS.push(e.type); return true; };
if (typeof CustomEvent === 'undefined') global.CustomEvent = class { constructor(t) { this.type = t; } };
(async () => {
  const p = BuilderPreview({ resolveSlug: () => '', sessionExtras: () => ({ profile: 'agent-builder' }) });
  const sent = p.send('hello');
  await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'error', kind: 'max_session_tokens', message: 'conversation budget' });
  const afterOther = EVENTS.slice();
  ws.frame({ type: 'error', kind: 'daily_budget', message: 'Daily spend cap of $7.50 reached.' });
  console.log(JSON.stringify({ afterOther, all: EVENTS }));
})();
"""
    )
    assert out["afterOther"] == []
    assert out["all"] == ["agnes:daily-limit-reached"]


def test_the_nack_after_an_artifact_refusal_keeps_the_error_frames_sentence():
    """a refused attachment arrives as an `error` frame
    carrying the authored sentence ("remove that attachment and send
    again") followed by a `user_message_nack` carrying only the reason; the
    nack overwrote the sentence with the generic "could not answer:
    artifact_not_found". A nack whose reason the error frame already named
    keeps that sentence (as the sender-limit nack already did) — and still
    unlocks the composer and takes the question back, once."""
    out = _run(
        r"""
(async () => {
  const REFUSED = [];
  const p = BuilderPreview({ resolveSlug: () => '', onRefused: (t) => REFUSED.push(t) });
  const sent = p.send('read this'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  const id = ws.sent[0].client_msg_id;
  ws.frame({ type: 'error', kind: 'artifact_not_found', persisted: false, client_msg_id: id, message: 'One attached artifact could not be read — remove it and send again.' });
  const afterError = { err: p.state.err, kind: p.state.errKind, busy: p.state.busy };
  ws.frame({ type: 'user_message_nack', reason: 'artifact_not_found', client_msg_id: id });
  const afterNack = { err: p.state.err, kind: p.state.errKind, busy: p.state.busy, pending: !!p.state.pending, refused: REFUSED.slice() };
  const sent2 = p.send('again'); await sent2; await tick();
  ws.frame({ type: 'user_message_nack', reason: 'artifact_not_found', client_msg_id: ws.sent[1].client_msg_id, message: 'A richer nack.' });
  console.log(JSON.stringify({ afterError, afterNack, richer: p.state.err, generic: (() => { const q = BuilderPreview({ resolveSlug: () => '' }); return q.state.err; })() }));
})();
"""
    )
    sentence = "One attached artifact could not be read — remove it and send again."
    assert out["afterError"] == {"err": sentence, "kind": "artifact_not_found", "busy": False}
    assert out["afterNack"] == {"err": sentence, "kind": "artifact_not_found", "busy": False, "pending": False, "refused": ["read this"]}
    assert out["richer"] == "A richer nack.", "a nack that carries its own sentence still wins"
