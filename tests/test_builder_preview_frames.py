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
import re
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
// A window that records its listeners, so a test can see how many were
// registered and dispatch an event to them.
const LISTENERS = {};
global.addEventListener = (type, fn) => { (LISTENERS[type] = LISTENERS[type] || []).push(fn); };
const dispatch = (type) => (LISTENERS[type] || []).forEach((fn) => fn({ type }));
global.fetch = async () => ({ ok: true, status: 201, json: async () => ({ id: 's1', ws_url: '/api/chat/sessions/s1/stream?ticket=t' }) });
const tick = () => new Promise((r) => setTimeout(r, 0));
// The two options every caller must pass; a test that cares overrides them.
const P = (o) => BuilderPreview(Object.assign({ resolveLabel: 'Resolving…', onHandBack: () => {} }, o));
"""


def _run(body: str) -> dict:
    return _node(_HARNESS + PREVIEW.read_text(encoding="utf-8") + "\n" + body)


def test_a_turn_stopped_before_its_first_token_unlocks_the_pane():
    out = _run(
        r"""
(async () => {
  const p = P({ resolveSlug: () => '', sessionExtras: () => ({ profile: 'agent-builder' }) });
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
  const p = P({ resolveSlug: () => '', onAssistant: () => new Promise((r) => { finish = r; }) });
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


def test_streamed_text_stays_on_screen_while_the_reply_is_processed():
    """Spec §2: streamed text is never hidden to make room for a label, and
    the busy row stays through `processing`. The stream was cleared before
    the page post-processed the reply (the engine-reply POST on /agents), so
    the busy row fell back to "Thinking…" and the streamed list vanished
    until the final row landed."""
    out = _run(
        r"""
(async () => {
  let finish;
  const p = P({ resolveSlug: () => '', onAssistant: () => new Promise((r) => { finish = r; }) });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'ready' });
  ws.frame({ type: 'token', text: '1. **First**' });
  ws.frame({ type: 'assistant_message', content: '1. **First**' });
  const during = { phase: p.state.phase.kind, busy: p.state.busy, stream: p.state.stream, msgs: p.state.msgs.length };
  finish('1. **First**'); await tick(); await tick();
  console.log(JSON.stringify({ during, after: { busy: p.state.busy, stream: p.state.stream,
    shown: p.state.msgs.filter((m) => m.role === 'assistant').map((m) => m.text) } }));
})();
"""
    )
    assert out["during"] == {"phase": "processing", "busy": True, "stream": "1. **First**", "msgs": 1}
    assert out["after"] == {"busy": False, "stream": "", "shown": ["1. **First**"]}, "the reply appears once"


def test_without_a_processor_the_stream_clears_with_the_reply():
    out = _run(
        r"""
(async () => {
  const p = P({ resolveSlug: () => '' });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'token', text: 'Hi' });
  ws.frame({ type: 'assistant_message', content: 'Hi' });
  console.log(JSON.stringify({ busy: p.state.busy, stream: p.state.stream, msgs: p.state.msgs.map((m) => m.text) }));
})();
"""
    )
    assert out == {"busy": False, "stream": "", "msgs": ["hello", "Hi"]}


def test_a_socket_that_dies_before_opening_fails_the_send_and_clears_the_session():
    out = _run(
        r"""
(async () => {
  const p = P({ resolveSlug: () => '', noun: 'The assistant' });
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
  const p = P({ resolveSlug: () => '', onToolCall: (f) => calls.push(f.tool) });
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
  const p = P({ resolveSlug: () => '', noun: 'The assistant' });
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
  const p = P({ resolveSlug: () => '', onAssistant: () => new Promise((r) => { finish = r; }), onUpdate: () => { updates++; } });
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
  const p = P({ resolveSlug: () => '', onAssistant: () => new Promise((r) => { finish = r; }) });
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
    forever when the builder is reset underneath it. A reset mid-turn stops
    the turn first (spec §5), and before a socket is open that fails the
    pending open as `stopped` — the author's own doing, not an error."""
    out = _run(
        r"""
(async () => {
  const p = P({ resolveSlug: () => '' });
  let settled = null;
  const sent = p.send('hello').then(() => { settled = 'resolved'; }, (e) => { settled = e.kind; });
  await tick(); await tick();            // session created, socket connecting (never opened)
  p.reset();
  await sent; await tick();
  console.log(JSON.stringify({ settled, newBusy: p.state.busy }));
})();
"""
    )
    assert out["settled"] == "stopped"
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
  const p = P({ resolveSlug: () => '' });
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
    assert out["settled"] == "stopped"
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
  const p = P({ resolveSlug: () => '' });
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
  const p = P({ resolveSlug: () => '' });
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
  const p = P({ resolveSlug: () => '' });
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
  const p = P({ resolveSlug: () => '' });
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
const p = P({ resolveSlug: () => '', onRefused: (text, extra) => REFUSED.push([text, extra || null]) });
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
  const p = P({ resolveSlug: () => '', noun: 'The companion' });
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
  const p = P({ resolveSlug: () => '', sessionKey: () => 'k' });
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
  const p = P({ resolveSlug: () => '', sessionKey: () => 'k' });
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
  const p = P({ resolveSlug: () => '' });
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
  const p = P({ resolveSlug: () => '', sessionExtras: () => ({ profile: 'artifact-companion' }) });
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
  const p = P({ resolveSlug: () => '', onRefused: (t) => REFUSED.push(t) });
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
  const p = P({ resolveSlug: () => '', sessionExtras: () => ({ profile: 'agent-builder' }) });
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


# ── Phases (spec §2) ──────────────────────────────────────────────────────
# `phase` is the one "something is happening" field; these pin the table in
# the spec row by row, because each row is a sentence the author reads while
# waiting and a regression here is the "I thought it was broken" report.

_TRACE = r"""
const kinds = [];
const trace = (p) => () => {
  const k = p.state.phase ? p.state.phase.kind : null;
  if (kinds[kinds.length - 1] !== k) kinds.push(k);
};
"""


def test_a_fresh_session_walks_every_phase_in_order():
    out = _run(
        _TRACE
        + r"""
(async () => {
  let p; p = P({ resolveSlug: () => '', onUpdate: () => trace(p)() });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0];
  const pendingBeforeOpen = p.state.msgs.map((m) => [m.text, !!m.pending]);
  ws.open(); await sent; await tick();
  const sentOnOpen = ws.sent.some((f) => f.type === 'user_msg');
  const pendingAfterOpen = p.state.msgs[0].pending;
  const labelWhileStarting = BuilderPreview.phaseLabel(p.state.phase);
  ws.frame({ type: 'ready' });
  ws.frame({ type: 'token', text: 'Hi' });
  ws.frame({ type: 'assistant_message', content: 'Hi there' });
  ws.frame({ type: 'done' });
  console.log(JSON.stringify({ kinds, pendingBeforeOpen, sentOnOpen, pendingAfterOpen, labelWhileStarting,
    busy: p.state.busy, msgs: p.state.msgs.map((m) => m.text) }));
})();
"""
    )
    assert out["kinds"] == ["resolving", "opening", "starting", "thinking", None]
    assert out["pendingBeforeOpen"] == [["hello", True]], "the message shows the moment Send is pressed"
    assert out["sentOnOpen"] and out["pendingAfterOpen"] is False, "on the socket = no longer pending"
    assert out["labelWhileStarting"] == "Getting the agent ready…"
    assert out["busy"] is False and out["msgs"] == ["hello", "Hi there"]


def test_a_reused_session_goes_straight_to_thinking():
    out = _run(
        _TRACE
        + r"""
(async () => {
  let p; p = P({ resolveSlug: () => '', onUpdate: () => trace(p)() });
  const sent = p.send('one'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'ready' }); ws.frame({ type: 'done' });
  kinds.length = 0;
  const sent2 = p.send('two'); await tick(); await tick(); await sent2;
  console.log(JSON.stringify({ kinds, sockets: SOCKETS.length }));
})();
"""
    )
    assert out["kinds"] == ["resolving", "thinking"], "nothing to open or start on a live socket"
    assert out["sockets"] == 1


def test_an_error_mid_phase_ends_the_phase_and_names_the_reason():
    out = _run(
        r"""
(async () => {
  const p = P({ resolveSlug: () => '' });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  const before = p.state.phase.kind;
  ws.frame({ type: 'error', kind: 'runner_not_ready', message: '' });
  console.log(JSON.stringify({ before, phase: p.state.phase, busy: p.state.busy, err: p.state.err }));
})();
"""
    )
    assert out["before"] == "starting"
    assert out["phase"] is None and out["busy"] is False
    assert "did not start in time" in out["err"]


def test_a_second_ready_during_a_tool_does_not_regress_it():
    """The manager broadcasts `ready` again after a mid-turn re-spawn. `ready`
    ends `starting` and nothing else."""
    out = _run(
        r"""
(async () => {
  const p = P({ resolveSlug: () => '' });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'ready' });
  ws.frame({ type: 'tool_call', tool: 'mcp__agnes__agnes_query' });
  ws.frame({ type: 'ready' });
  const during = { kind: p.state.phase.kind, label: BuilderPreview.phaseLabel(p.state.phase) };
  ws.frame({ type: 'tool_result' });
  const after = p.state.phase.kind;
  ws.frame({ type: 'tool_call', tool: 'Bash' });
  const second = BuilderPreview.phaseLabel(p.state.phase);
  ws.frame({ type: 'token', text: 'x' });
  console.log(JSON.stringify({ during, after, second, afterToken: p.state.phase.kind }));
})();
"""
    )
    assert out["during"] == {"kind": "tool", "label": "Running agnes_query…"}
    assert out["after"] == "thinking"
    assert out["second"] == "Running Bash…", "the label follows the tool that is running now"
    assert out["afterToken"] == "thinking", "the next token also ends a tool"


def test_ready_while_starting_keeps_starting():
    out = _run(
        _TRACE
        + r"""
(async () => {
  let p; p = P({ resolveSlug: () => '', onUpdate: () => trace(p)() });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'ready' });
  const afterReady = p.state.phase.kind;
  ws.frame({ type: 'activity', kind: 'starting' });
  ws.frame({ type: 'activity', kind: 'thinking' });
  console.log(JSON.stringify({ afterReady, kinds }));
})();
"""
    )
    assert out["afterReady"] == "starting"
    assert out["kinds"] == ["resolving", "opening", "starting", "thinking"], (
        "activity starting after ready is no regression"
    )


def test_runner_ready_ends_starting():
    out = _run(
        r"""
(async () => {
  const p = P({ resolveSlug: () => '' });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'ready' });
  ws.frame({ type: 'runner_ready' });
  console.log(JSON.stringify({ kind: p.state.phase.kind }));
})();
"""
    )
    assert out["kind"] == "thinking"


def test_activity_frames_set_the_phase_one_to_one():
    out = _run(
        r"""
(async () => {
  const p = P({ resolveSlug: () => '' });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'ready' });
  const seen = [];
  const look = () => seen.push([p.state.phase.kind, BuilderPreview.phaseLabel(p.state.phase)]);
  ws.frame({ type: 'activity', kind: 'starting' }); look();
  ws.frame({ type: 'activity', kind: 'thinking' }); look();
  ws.frame({ type: 'activity', kind: 'tool_input', tool: 'mcp__agnes__agnes_query' }); look();
  ws.frame({ type: 'tool_call', tool: 'mcp__agnes__agnes_query' }); look();
  ws.frame({ type: 'tool_result' }); look();
  ws.frame({ type: 'activity', kind: 'tool_input', tool: 'Bash' }); look();
  ws.frame({ type: 'token', text: 'x' }); look();
  console.log(JSON.stringify({ seen }));
})();
"""
    )
    assert out["seen"] == [
        ["starting", "Getting the agent ready…"],
        ["thinking", "Thinking…"],
        ["tool_input", "Running agnes_query…"],
        ["tool", "Running agnes_query…"],
        ["thinking", "Thinking…"],
        ["tool_input", "Running Bash…"],
        ["thinking", "Thinking…"],
    ]


def test_a_tool_input_phase_without_a_tool_still_reads_as_a_sentence():
    out = _run("console.log(JSON.stringify({ label: BuilderPreview.phaseLabel({ kind: 'tool_input' }) }));")
    assert out["label"] == "Running a tool…"


def test_the_resolving_label_is_the_pages_and_is_required():
    out = _run(
        r"""
(async () => {
  let threw = null;
  try { BuilderPreview({ resolveSlug: () => '', onHandBack: () => {} }); } catch (e) { threw = e.message; }
  let threwHandBack = null;
  try { BuilderPreview({ resolveSlug: () => '', resolveLabel: 'x' }); } catch (e) { threwHandBack = e.message; }
  const p = BuilderPreview({ resolveSlug: () => new Promise(() => {}), resolveLabel: 'Saving configuration…', onHandBack: () => {} });
  p.send('hello');
  console.log(JSON.stringify({ threw, threwHandBack, label: BuilderPreview.phaseLabel(p.state.phase),
    labels: ['opening', 'starting', 'thinking'].map((k) => BuilderPreview.phaseLabel({ kind: k })),
    idle: BuilderPreview.phaseLabel(null) }));
})();
"""
    )
    assert out["threw"] and "resolveLabel" in out["threw"]
    assert out["threwHandBack"] and "onHandBack" in out["threwHandBack"]
    assert out["label"] == "Saving configuration…"
    assert out["labels"] == ["Opening a session…", "Getting the agent ready…", "Thinking…"]
    assert out["idle"] == ""


def test_an_open_that_fails_removes_the_pending_row_and_hands_the_text_back():
    out = _run(
        r"""
(async () => {
  global.fetch = async () => ({ ok: false, status: 500, json: async () => ({ detail: { hint: 'engine down' } }) });
  const handed = [];
  const p = P({ resolveSlug: () => '', onHandBack: (t) => handed.push(t) });
  let rejected = null;
  await p.send('hello').catch((e) => { rejected = e.message; });
  await tick();
  console.log(JSON.stringify({ handed, rejected, msgs: p.state.msgs, busy: p.state.busy, err: p.state.err }));
})();
"""
    )
    assert out["handed"] == ["hello"]
    assert out["msgs"] == [], "a message that never got there must not sit above the error"
    assert out["rejected"] == "engine down" and out["err"] == "engine down"
    assert out["busy"] is False


def test_stop_while_opening_fails_the_send_and_hands_the_text_back():
    """A slow first start is the complaint this pane was built around, and it
    is exactly when there is no socket to send `cancel` on."""
    out = _run(
        r"""
(async () => {
  let resolveFetch;
  global.fetch = () => new Promise((r) => { resolveFetch = r; });
  const handed = [];
  const p = P({ resolveSlug: () => '', onHandBack: (t) => handed.push(t) });
  let settled = null;
  const sent = p.send('hello').then(() => { settled = 'resolved'; }, (e) => { settled = e.kind; });
  await tick(); await tick();
  const phase = p.state.phase.kind;
  const stopped = p.cancel();
  resolveFetch({ ok: true, status: 201, json: async () => ({ id: 's1', ws_url: '/late' }) });
  await sent; await tick(); await tick();
  console.log(JSON.stringify({ phase, stopped, settled, handed, msgs: p.state.msgs, busy: p.state.busy,
    err: p.state.err, sockets: SOCKETS.length }));
})();
"""
    )
    assert out["phase"] == "opening"
    assert out["stopped"] is True and out["settled"] == "stopped"
    assert out["handed"] == ["hello"] and out["msgs"] == []
    assert out["busy"] is False and out["err"] is None, "a deliberate stop is not an error"
    assert out["sockets"] == 0, "the stopped open must not connect late"


def test_reset_mid_turn_sends_cancel_before_it_closes():
    """The server does not cancel a turn when its last socket detaches — it
    lingers, then pauses — so a Restart that only closed would leave the old
    turn running with nobody watching."""
    out = _run(
        r"""
(async () => {
  const p = P({ resolveSlug: () => '' });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0];
  ws.close = function () { this.closedAfter = this.sent.map((f) => f.type); this.readyState = 3; };
  ws.open(); await sent; await tick();
  ws.frame({ type: 'ready' });
  p.reset();
  console.log(JSON.stringify({ closedAfter: ws.closedAfter, busy: p.state.busy, msgs: p.state.msgs }));
})();
"""
    )
    assert out["closedAfter"] == ["user_msg", "cancel"], "the cancel frame must go out before the close"
    assert out["busy"] is False and out["msgs"] == []


def test_reset_when_idle_sends_no_cancel():
    out = _run(
        r"""
(async () => {
  const p = P({ resolveSlug: () => '' });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'ready' }); ws.frame({ type: 'done' });
  p.reset();
  console.log(JSON.stringify({ sent: ws.sent.map((f) => f.type) }));
})();
"""
    )
    assert out["sent"] == ["user_msg"]


def test_on_session_says_whether_the_session_is_fresh():
    """/agents snapshots the configuration a preview started with only when a
    session is actually opened — a re-ticketed one keeps its snapshot, and a
    reconnect that finds its session gone opens a fresh one like any other."""
    out = _run(
        r"""
(async () => {
  let n = 0, ticketOk = true;
  global.fetch = async (url) => {
    if (/\/ticket$/.test(url)) {
      return ticketOk ? { ok: true, status: 201, json: async () => ({ ws_url: '/api/chat/sessions/s1/stream?ticket=t2' }) }
                      : { ok: false, status: 404, json: async () => ({}) };
    }
    n += 1; return { ok: true, status: 201, json: async () => ({ id: 's' + n, ws_url: '/api/chat/sessions/s' + n + '/stream?ticket=t' }) };
  };
  const seen = [];
  const p = P({ resolveSlug: () => '', onSession: (s, o) => seen.push([s.id, o.fresh]) });
  const s1 = p.send('a'); await tick(); await tick(); SOCKETS[0].open(); await s1;
  SOCKETS[0].frame({ type: 'done' }); SOCKETS[0].onclose();
  const s2 = p.send('b'); await tick(); await tick(); await tick(); SOCKETS[1].open(); await s2;
  SOCKETS[1].frame({ type: 'done' }); SOCKETS[1].onclose(); ticketOk = false;
  const s3 = p.send('c'); await tick(); await tick(); await tick(); await tick(); SOCKETS[2].open(); await s3;
  console.log(JSON.stringify({ seen }));
})();
"""
    )
    assert out["seen"] == [["s1", True], ["s1", False], ["s2", True]]


# ── Restart archives; reset does not ──────────────────────────────────────
# A restarted preview left live held a slot in the per-user concurrency cap
# until its idle timeout, and the fourth start in half an hour was refused.

_FETCH_LOG = r"""
const CALLS = [];
global.fetch = async (url, init) => {
  CALLS.push(((init && init.method) || 'GET') + ' ' + url);
  if (init && init.method === 'DELETE') return { ok: true, status: 200, json: async () => ({}) };
  return { ok: true, status: 201, json: async () => ({ id: 's1', ws_url: '/api/chat/sessions/s1/stream?ticket=t' }) };
};
"""


def test_restart_stops_the_turn_closes_and_archives_the_old_session():
    out = _run(
        _FETCH_LOG
        + r"""
(async () => {
  let updates = 0;
  const p = P({ resolveSlug: () => '', onUpdate: () => { updates++; } });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0];
  ws.close = function () { this.closedAfter = this.sent.map((f) => f.type); this.readyState = 3; };
  ws.open(); await sent; await tick();
  ws.frame({ type: 'ready' });
  const before = updates;
  p.restart(); await tick();
  console.log(JSON.stringify({ closedAfter: ws.closedAfter, calls: CALLS, repainted: updates > before,
    session: p.state.session, msgs: p.state.msgs, busy: p.state.busy }));
})();
"""
    )
    assert out["closedAfter"] == ["user_msg", "cancel"], "the turn is stopped before the socket goes"
    assert out["calls"][-1] == "DELETE /api/chat/sessions/s1"
    assert out["repainted"] and out["session"] is None and out["msgs"] == [] and out["busy"] is False


def test_restart_with_no_session_archives_nothing():
    out = _run(
        _FETCH_LOG
        + r"""
(async () => {
  const p = P({ resolveSlug: () => '' });
  p.restart(); await tick();
  console.log(JSON.stringify({ calls: CALLS }));
})();
"""
    )
    assert out["calls"] == []


def test_a_failed_archive_does_not_block_the_restart():
    out = _run(
        r"""
(async () => {
  global.fetch = async (url, init) => {
    if (init && init.method === 'DELETE') throw new TypeError('Failed to fetch');
    return { ok: true, status: 201, json: async () => ({ id: 's1', ws_url: '/x' }) };
  };
  const warned = []; console.warn = (...a) => warned.push(a[0]);
  const p = P({ resolveSlug: () => '' });
  const sent = p.send('hello'); await tick(); await tick(); SOCKETS[0].open(); await sent;
  SOCKETS[0].frame({ type: 'done' });
  p.restart(); await tick(); await tick();
  console.log(JSON.stringify({ warned: warned.length, session: p.state.session }));
})();
"""
    )
    assert out["warned"] == 1 and out["session"] is None


# A session the server created AFTER its open was stopped or superseded is
# one nobody will ever hold the id of: `restart()` only knows the session in
# `state`, so it stayed live and held a concurrency slot until the idle
# timeout — repeated Stop-during-start filled the cap with no preview open.

_LATE_POST = r"""
const CALLS = [];
let resolvePost;
global.fetch = (url, init) => {
  CALLS.push(((init && init.method) || 'GET') + ' ' + url);
  if (init && init.method === 'DELETE') return Promise.resolve({ ok: true, status: 200 });
  return new Promise((r) => { resolvePost = r; });
};
"""


@pytest.mark.parametrize("interrupt", ["p.cancel()", "p.restart()", "p.reset()"])
def test_a_session_created_after_its_open_was_abandoned_is_archived(interrupt):
    out = _run(
        _LATE_POST
        + r"""
(async () => {
  const p = P({ resolveSlug: () => '' });
  const sent = p.send('hello').catch(() => {});
  await tick(); await tick();            // resolveSlug done, session POST pending
  INTERRUPT;
  resolvePost({ ok: true, status: 201, json: async () => ({ id: 'late', ws_url: '/late' }) });
  await sent; await tick(); await tick();
  console.log(JSON.stringify({ calls: CALLS, sockets: SOCKETS.length, session: p.state.session }));
})();
""".replace("INTERRUPT", interrupt)
    )
    assert out["calls"] == ["POST /api/chat/sessions", "DELETE /api/chat/sessions/late"]
    assert out["sockets"] == 0 and out["session"] is None


def test_an_abandoned_open_whose_post_failed_archives_nothing():
    out = _run(
        _LATE_POST
        + r"""
(async () => {
  const p = P({ resolveSlug: () => '' });
  const sent = p.send('hello').catch(() => {});
  await tick(); await tick();
  p.cancel();
  resolvePost({ ok: false, status: 503, json: async () => ({}) });
  await sent; await tick(); await tick();
  console.log(JSON.stringify({ calls: CALLS }));
})();
"""
    )
    assert out["calls"] == ["POST /api/chat/sessions"]


# ── The agent builder's preview key ───────────────────────────────────────
# /agents keys its preview by agent id (`sessionKey`). A draft rename
# re-derives the slug; keyed by slug, the next send opened a second session
# under the first one's transcript and the first was never archived.

_RENAME = r"""
const CALLS = [];
let n = 0;
global.fetch = async (url, init) => {
  const m = (init && init.method) || 'GET';
  CALLS.push(m + ' ' + url);
  if (m === 'DELETE') return { ok: true, status: 200 };
  n++;
  return { ok: true, status: 201, json: async () => ({ id: 's' + n, ws_url: '/s' + n }) };
};
(async () => {
  let slug = 'draft-a';
  const p = P(Object.assign({ resolveSlug: () => slug }, KEYOPT));
  const s1 = p.send('one'); await tick(); await tick(); SOCKETS[0].open(); await s1;
  SOCKETS[0].frame({ type: 'done' });
  slug = 'draft-b';
  const s2 = p.send('two'); await tick(); await tick(); await tick();
  if (SOCKETS.length > 1) SOCKETS[SOCKETS.length - 1].open();
  await s2; SOCKETS[SOCKETS.length - 1].frame({ type: 'done' });
  p.restart(); await tick();
  console.log(JSON.stringify({ posts: CALLS.filter((c) => c === 'POST /api/chat/sessions').length,
    sockets: SOCKETS.length, deletes: CALLS.filter((c) => c.startsWith('DELETE')) }));
})();
"""


def test_an_id_keyed_preview_keeps_its_session_across_a_rename():
    out = _run(_RENAME.replace("KEYOPT", "{ sessionKey: () => 'agent-1' }"))
    assert out == {"posts": 1, "sockets": 1, "deletes": ["DELETE /api/chat/sessions/s1"]}


def test_a_slug_keyed_preview_would_split_the_session():
    """The contrast that makes the key worth having on /agents: two sessions,
    and Restart archives only the second."""
    out = _run(_RENAME.replace("KEYOPT", "{}"))
    assert out == {"posts": 2, "sockets": 2, "deletes": ["DELETE /api/chat/sessions/s2"]}


AGENTS = ROOT / "app" / "web" / "templates" / "agents.html"


def _agents_resolve_slug() -> str:
    m = re.search(
        r"    resolveSlug: (function \(\) \{\n      var a = current\(\); if \(!a\) return null;.*?\n    \}),\n",
        AGENTS.read_text(encoding="utf-8"),
        re.DOTALL,
    )
    assert m, "the preview's resolveSlug not found in agents.html"
    return m.group(1)


def test_a_failing_save_does_not_silence_a_live_preview():
    """/agents saves before every send. A failed save refuses a FRESH open
    (the server would run the previous configuration under the new one's
    snapshot), but a session that is already running keeps taking messages:
    the stale banner already says the edits are not in it."""
    out = _run(
        r"""
let saveOk = true, pendingConfigKey = null, preview;
const a = { id: 'agent-1', slug: 'sales', name: 'Sales' };
const current = () => a;
const deepCopy = (v) => JSON.parse(JSON.stringify(v));
const runtimeFingerprint = (x) => JSON.stringify(x);
const saveAgent = () => Promise.resolve(saveOk ? { slug: a.slug } : null);
const mayEdit = () => true;
let lastSaveError = null;
const agentsResolve = RESOLVE;
(async () => {
  preview = P({ resolveSlug: agentsResolve, sessionKey: () => a.id });
  const s1 = preview.send('one'); await tick(); await tick(); await tick(); SOCKETS[0].open(); await s1;
  SOCKETS[0].frame({ type: 'done' });
  saveOk = false;
  const s2 = preview.send('two'); await tick(); await tick(); await tick(); await s2;
  const live = { sockets: SOCKETS.length, sent: SOCKETS[0].sent.filter((f) => f.type === 'user_msg').map((f) => f.text) };
  preview.restart(); await tick();
  let refused = null;
  const s3 = preview.send('three').catch((e) => { refused = e.message; });
  await tick(); await tick(); await tick(); await s3;
  console.log(JSON.stringify({ live, refused, sockets: SOCKETS.length }));
})();
""".replace("RESOLVE", _agents_resolve_slug())
    )
    assert out["live"] == {"sockets": 1, "sent": ["one", "two"]}, "the live session takes the message"
    assert out["refused"] and "could not be saved" in out["refused"]
    assert out["sockets"] == 1, "a failed save opens nothing fresh"


def test_a_failing_save_on_a_dropped_socket_opens_nothing():
    """The session is kept when its socket drops, so a failed save used to
    pass the live-session check — and a failed reticket then fell through to
    a FRESH session on the previous configuration. With no open socket a
    failed save now refuses before any request, and the message comes back."""
    out = _run(
        r"""
const CALLS = [];
global.fetch = async (url, init) => {
  CALLS.push(((init && init.method) || 'GET') + ' ' + url);
  if (/\/ticket$/.test(url)) return { ok: false, status: 404, json: async () => ({}) };
  return { ok: true, status: 201, json: async () => ({ id: 's1', ws_url: '/s1' }) };
};
let saveOk = true, pendingConfigKey = null, preview;
const a = { id: 'agent-1', slug: 'sales', name: 'Sales' };
const current = () => a;
const deepCopy = (v) => JSON.parse(JSON.stringify(v));
const runtimeFingerprint = (x) => JSON.stringify(x);
const saveAgent = () => Promise.resolve(saveOk ? { slug: a.slug } : null);
const mayEdit = () => true;
let lastSaveError = null;
const agentsResolve = RESOLVE;
(async () => {
  const handed = [];
  preview = P({ resolveSlug: agentsResolve, sessionKey: () => a.id, onHandBack: (t) => handed.push(t) });
  const s1 = preview.send('one'); await tick(); await tick(); await tick(); SOCKETS[0].open(); await s1;
  SOCKETS[0].frame({ type: 'done' });
  SOCKETS[0].onclose();                    // the socket drops; the session is kept
  const kept = !!preview.state.session;
  CALLS.length = 0;
  saveOk = false;
  let refused = null;
  const s2 = preview.send('two').catch((e) => { refused = e.message; });
  await tick(); await tick(); await tick(); await s2;
  console.log(JSON.stringify({ kept, refused, calls: CALLS, sockets: SOCKETS.length, handed }));
})();
""".replace("RESOLVE", _agents_resolve_slug())
    )
    assert out["kept"] is True
    assert out["refused"] and "could not be saved" in out["refused"]
    assert out["calls"] == [], "no reticket and no fresh session"
    assert out["sockets"] == 1 and out["handed"] == ["two"]


def test_reset_never_archives():
    """The builder conversation resets on an agent switch and re-adopts its
    session later — archiving there would throw away a conversation."""
    out = _run(
        _FETCH_LOG
        + r"""
(async () => {
  const p = P({ resolveSlug: () => '' });
  const sent = p.send('hello'); await tick(); await tick();
  SOCKETS[0].open(); await sent; await tick();
  p.reset(); await tick();
  console.log(JSON.stringify({ calls: CALLS }));
})();
"""
    )
    assert not any(c.startswith("DELETE") for c in out["calls"])


# ── Leaving the page archives a preview ───────────────────────────────────
# Only Restart archived: a reload or a navigation left the preview live, and
# on a concurrency cap of 2 the third page load was refused (429).

_FETCH_INIT_LOG = r"""
const DELETES = [];
global.fetch = async (url, init) => {
  if (init && init.method === 'DELETE') { DELETES.push({ url, keepalive: init.keepalive === true }); return { ok: true, status: 200 }; }
  const id = 's' + (SOCKETS.length + 1);
  return { ok: true, status: 201, json: async () => ({ id, ws_url: '/api/chat/sessions/' + id + '/stream?ticket=t' }) };
};
"""


def _live_preview(options: str) -> str:
    return (
        _FETCH_INIT_LOG
        + "(async () => {\n  const p = P(Object.assign({ resolveSlug: () => '' }, "
        + options
        + "));\n  const sent = p.send('hello'); await tick(); await tick();\n"
        + "  SOCKETS[0].open(); await sent; await tick();\n"
    )


def test_leaving_the_page_archives_the_live_preview_with_keepalive():
    out = _run(
        _live_preview("{ archiveOnLeave: true }")
        + r"""
  dispatch('pagehide'); await tick();
  console.log(JSON.stringify({ deletes: DELETES, session: p.state.session, msgs: p.state.msgs,
    socket: p.state.socket, busy: p.state.busy }));
})();
"""
    )
    assert out["deletes"] == [{"url": "/api/chat/sessions/s1", "keepalive": True}]
    # Blanked like a restart: a back/forward-cache restore shows an empty
    # preview, not a transcript over an archived session.
    assert out["session"] is None and out["msgs"] == [] and out["socket"] is None and out["busy"] is False


def test_leaving_the_page_with_no_live_session_archives_nothing():
    out = _run(
        _live_preview("{ archiveOnLeave: true }")
        + r"""
  p.restart(); await tick();
  const afterRestart = DELETES.length;
  dispatch('pagehide'); await tick();
  console.log(JSON.stringify({ afterRestart, total: DELETES.length }));
})();
"""
    )
    assert out["afterRestart"] == 1, "Restart archives the session it replaces"
    assert out["total"] == 1, "nothing is live when the page leaves — nothing more to archive"


def test_without_the_option_leaving_the_page_archives_nothing():
    """The builder conversation is re-adopted later — it must outlive the page."""
    out = _run(
        _live_preview("{}")
        + r"""
  dispatch('pagehide'); await tick();
  console.log(JSON.stringify({ deletes: DELETES, listeners: (LISTENERS.pagehide || []).length }));
})();
"""
    )
    assert out["deletes"] == [] and out["listeners"] == 0


def test_the_leave_listener_is_registered_once_and_archives_the_current_session():
    out = _run(
        _live_preview("{ archiveOnLeave: true }")
        + r"""
  p.restart(); await tick();
  const sent2 = p.send('again'); await tick(); await tick(); SOCKETS[1].open(); await sent2; await tick();
  p.restart(); await tick();
  const sent3 = p.send('third'); await tick(); await tick(); SOCKETS[2].open(); await sent3; await tick();
  DELETES.length = 0;
  dispatch('pagehide'); await tick();
  console.log(JSON.stringify({ listeners: LISTENERS.pagehide.length, deletes: DELETES.map((d) => d.url) }));
})();
"""
    )
    assert out["listeners"] == 1
    assert out["deletes"] == ["/api/chat/sessions/s3"]


def test_a_concurrency_refusal_reads_as_a_sentence_not_the_log_line():
    """The cap's `hint` is written for a log and names the user by email."""
    out = _run(
        r"""
(async () => {
  global.fetch = async () => ({ ok: false, status: 429, json: async () => ({ detail: {
    kind: 'concurrency_cap', hint: 'user a@example.com has 3 active sessions; cap = 3', open: 3, cap: 3, sessions: ['x'] } }) });
  const p = P({ resolveSlug: () => '' });
  let rejected = null;
  await p.send('hello').catch((e) => { rejected = { message: e.message, kind: e.kind, status: e.status }; });
  console.log(JSON.stringify({ rejected, err: p.state.err }));
})();
"""
    )
    assert out["err"] == (
        "Too many conversations are open right now (3 of 3). Close one in chat, or try the preview again in a moment."
    )
    assert "@" not in out["err"] and "example.com" not in out["rejected"]["message"]
    assert out["rejected"]["kind"] == "concurrency_cap" and out["rejected"]["status"] == 429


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
  const p = P({ resolveSlug: () => '', onRefused: (t) => REFUSED.push(t) });
  const sent = p.send('read this'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  const id = ws.sent[0].client_msg_id;
  ws.frame({ type: 'error', kind: 'artifact_not_found', persisted: false, client_msg_id: id, message: 'One attached artifact could not be read — remove it and send again.' });
  const afterError = { err: p.state.err, kind: p.state.errKind, busy: p.state.busy };
  ws.frame({ type: 'user_message_nack', reason: 'artifact_not_found', client_msg_id: id });
  const afterNack = { err: p.state.err, kind: p.state.errKind, busy: p.state.busy, pending: !!p.state.pending, refused: REFUSED.slice() };
  const sent2 = p.send('again'); await sent2; await tick();
  ws.frame({ type: 'user_message_nack', reason: 'artifact_not_found', client_msg_id: ws.sent[1].client_msg_id, message: 'A richer nack.' });
  console.log(JSON.stringify({ afterError, afterNack, richer: p.state.err, generic: (() => { const q = P({ resolveSlug: () => '' }); return q.state.err; })() }));
})();
"""
    )
    sentence = "One attached artifact could not be read — remove it and send again."
    assert out["afterError"] == {"err": sentence, "kind": "artifact_not_found", "busy": False}
    assert out["afterNack"] == {
        "err": sentence,
        "kind": "artifact_not_found",
        "busy": False,
        "pending": False,
        "refused": ["read this"],
    }
    assert out["richer"] == "A richer nack.", "a nack that carries its own sentence still wins"


def test_the_turn_keeps_a_trail_of_the_tools_it_ran_until_the_next_turn():
    out = _run(
        r"""
(async () => {
  const p = P({ resolveSlug: () => '' });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'ready' });
  const trail = () => BuilderPreview.activityTrail(p.state.ran);
  const seen = [];
  ws.frame({ type: 'activity', kind: 'tool_input', tool: 'mcp__agnes__agnes_catalog' }); seen.push(trail());
  ws.frame({ type: 'tool_call', tool: 'mcp__agnes__agnes_catalog' }); seen.push(trail());
  ws.frame({ type: 'tool_result', tool_use_id: 't1', tool: 'mcp__agnes__agnes_catalog' }); seen.push(trail());
  ws.frame({ type: 'tool_call', tool: 'mcp__agnes__agnes_schema' });
  ws.frame({ type: 'tool_result', tool_use_id: 't2', tool: 'mcp__agnes__agnes_schema' });
  ws.frame({ type: 'tool_call', tool: 'mcp__agnes__agnes_schema' });
  ws.frame({ type: 'tool_result', tool_use_id: 't3', tool: 'mcp__agnes__agnes_schema' }); seen.push(trail());
  ws.frame({ type: 'token', text: 'x' }); seen.push(trail());
  ws.frame({ type: 'assistant_message', content: 'x' });
  ws.frame({ type: 'done' });
  const afterTurn = trail();
  const sent2 = p.send('again'); await tick(); await tick(); await sent2;
  console.log(JSON.stringify({ seen, afterTurn, nextTurn: trail() }));
})();
"""
    )
    assert out["seen"] == [
        "",
        "",
        "ran agnes_catalog",
        "ran agnes_catalog, agnes_schema ×2",
        "ran agnes_catalog, agnes_schema ×2",
    ]
    assert out["afterTurn"] == "ran agnes_catalog, agnes_schema ×2"
    assert out["nextTurn"] == "", "a new turn starts with an empty trail"


def test_a_tool_result_repaints_the_pane_even_when_the_phase_stays():
    out = _run(
        r"""
(async () => {
  let updates = 0;
  const p = P({ resolveSlug: () => '', onUpdate: () => { updates += 1; } });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'ready' }); ws.frame({ type: 'runner_ready' });
  const before = updates;
  ws.frame({ type: 'tool_result', tool: 'Bash' });
  console.log(JSON.stringify({ repainted: updates > before, kind: p.state.phase.kind }));
})();
"""
    )
    assert out == {"repainted": True, "kind": "thinking"}


def test_a_result_replayed_after_a_reconnect_is_not_counted_twice():
    out = _run(
        r"""
(async () => {
  const p = P({ resolveSlug: () => '' });
  const sent = p.send('hello'); await tick(); await tick();
  const ws = SOCKETS[0]; ws.open(); await sent; await tick();
  ws.frame({ type: 'ready' });
  ws.frame({ type: 'tool_call', id: 't1', tool: 'Bash' });
  ws.frame({ type: 'tool_result', id: 't1', tool_use_id: 't1', tool: 'Bash' });
  ws.frame({ type: 'tool_call', id: 't1', tool: 'Bash' });
  ws.frame({ type: 'tool_result', id: 't1', tool_use_id: 't1', tool: 'Bash' });
  console.log(JSON.stringify({ trail: BuilderPreview.activityTrail(p.state.ran) }));
})();
"""
    )
    assert out["trail"] == "ran Bash"


def test_the_trail_tells_apart_tools_that_share_a_short_name_and_keeps_any_name():
    out = _run(
        r"""
console.log(JSON.stringify({
  clash: BuilderPreview.activityTrail([
    { id: '1', tool: 'mcp__billing__lookup' }, { id: '2', tool: 'mcp__crm__lookup' }, { id: '3', tool: 'Bash' },
  ]),
  inherited: BuilderPreview.activityTrail([
    { id: '1', tool: 'mcp__utilities__toString' }, { id: '2', tool: 'constructor' }, { id: '3', tool: 'hasOwnProperty' },
  ]),
  empty: BuilderPreview.activityTrail([]),
}));
"""
    )
    assert out["clash"] == "ran mcp__billing__lookup, mcp__crm__lookup, Bash"
    assert out["inherited"] == "ran toString, constructor, hasOwnProperty"
    assert out["empty"] == ""
