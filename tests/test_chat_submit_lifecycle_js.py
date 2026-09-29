"""One lifecycle test that runs the REAL `submitUserMessage` under node
(Devin on #3028, round 6): the send-path pins in
`tests/test_chat_artifact_attachment_wiring_js.py` stop at helper
boundaries — they stub `submitUserMessage` and check its wiring as source
text — so nothing exercised a socket wait, a chat switch and a redraw
together. Here the function is lifted out of chat.js verbatim and driven
against a scripted `ensureWsReady` and a fake socket; everything it touches
that is not under test is a recording stub.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.test_chat_artifact_attachment_wiring_js import _HARNESS, _PICKER, _PICKER_JS, _compose_text_fn, _helpers_block, _read
from tests.test_chat_reconnect_lifecycle import _undelivered_submit_block


def _submit_fn() -> str:
    js = _read()
    start = js.index("async function submitUserMessage(")
    return js[start : js.index("\n}\n", start) + 3]


_STUBS = r"""
// --- what submitUserMessage touches and this test does not exercise --------
const noop = () => {};
for (const name of ["_journeyStart", "_journeyTag", "_takeComposerSeed", "hideCapabilities", "_pendingPickChangesAgent",
  "_markConversationStarted", "onboardingNoteComposerSubmitted", "_resetWsReconnect", "_resetStreamingState", "_clearNextActions",
  "resumeFollowingStream", "onboardingNoteTurnStarted", "onboardingNoteTurnEnded", "setTurnInFlight", "setStatus",
  "_recordNextActionAccept", "_holdComposer", "_releaseComposer", "_saveComposerDraft"]) globalThis[name] = noop;
globalThis._readComposerDraft = () => "";
// `_sessionHasTurns` is the harness's own (`let`, a thread with turns by default):
// a scenario sets it false to model the EMPTY existing session — a chat with
// turns whose socket is down HOLDS the composer instead (TEAG-205) and files
// no row by design, which is main's own feature and test.
globalThis._sessionEmptyConfirmed = false;
globalThis.lastUserText = "";
globalThis._promptHistory = [];
globalThis._historyPos = 0;
globalThis._historyDraft = "";
globalThis._historyBrowsing = false;
globalThis._localSubmitPending = false;
globalThis._reattachGuessedTurn = false;
globalThis._historyRecheckInFlight = null;
globalThis._composerHeld = false;
globalThis.serverReadyPromise = Promise.resolve();
let _ids = 0;
globalThis._newSubmitId = () => "s-" + (++_ids);
globalThis._lastPersistedMessageId = () => null;
globalThis.onboardingOnUserMessage = async () => false;
globalThis._submitFailureNotice = () => ({ message: "Agnes couldn't be reached just now. It is kept above as Not sent — Resend sends it again.", tone: "error", items: [] });
globalThis._noticeSentence = (n) => n.message;
Object.assign(ChatAttachments, { take() { const t = this._items; this._items = []; return t; }, settle: async (items) => ({ ready: items.filter((i) => i.status === "ready"), failed: [] }), composeText });
// --- the scripted wait and the fake socket ---------------------------------
const gate = { resolve: null, reject: null, create: null };
const fakeWs = { readyState: 1, sent: [], send(s) { this.sent.push(JSON.parse(s)); } };
globalThis.ws = null;
globalThis.ensureWsReady = (swap, rel, out) => new Promise((res, rej) => {
  gate.resolve = () => { if (gate.create && out) { out.chatId = gate.create; currentChatId = gate.create; } globalThis.ws = fakeWs; res(); };
  // A session created by this wait is reported through the holder even when
  // the socket then fails (`newChat` sets it before `openSession`).
  gate.reject = (e) => { if (gate.rejectCreated && out) out.chatId = gate.rejectCreated; gate.rejectCreated = null; rej(e); };
});
const tick = () => new Promise((r) => setTimeout(r, 0));
"""


def _run(body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        _HARNESS + _PICKER_JS.read_text() + "\n" + _undelivered_submit_block() + _helpers_block() + _compose_text_fn()
        + _PICKER + _STUBS + _submit_fn() + body
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_a_submit_that_fails_during_the_wait_after_a_chat_switch_is_kept_in_its_own_chat_and_resent_under_its_id():
    """submit in c1 → wait → the reader types the next draft, stages another
    chip and opens c2 → the wait fails: nothing is drawn in c2, a toast names
    c1, the composer and the picker hold exactly the reader's next message.
    Back in c1 the row is redrawn from the store with Resend; Resend sends the
    ORIGINAL id with the row's own chip, once, and the composer is untouched."""
    out = _run(
        r"""
(async () => {
  currentChatId = 'c1'; _sessionHasTurns = false;
  _composer.value = 'summarize A';
  window.ChatArtifactPicker.stage({ ref: 'art1', id: 'art1', title: 'A', version: 1 });
  const p1 = submitUserMessage('summarize A');
  await tick();
  const cleared = { composer: _composer.value, staged: window.ChatArtifactPicker.count() };
  _composer.value = 'next draft';
  window.ChatArtifactPicker.stage({ ref: 'artB', id: 'artB', title: 'B', version: 1 });
  currentChatId = 'c2';
  gate.reject(new Error('WebSocket did not open within 6 s'));
  await p1;
  const failed = { composer: _composer.value, staged: window.ChatArtifactPicker.list().map((i) => i.ref), drawn: drawn.length, notes: notes.length, toasts,
    tracked: [..._pendingUndeliveredSubmits.entries()].map(([id, p]) => [id, p.chatId, p.text, (p.artifacts || []).map((a) => a.ref)]), stored: Object.keys(store) };
  currentChatId = 'c1';
  _pendingUndeliveredSubmits.clear();
  _rehydratePendingSubmits('c1');
  _restoreUndeliveredSubmits('c1', { note: false });
  const p = _pendingUndeliveredSubmits.get('s-1');
  const back = { drawn: drawn.map((m) => [m.content, (m.attached_artifacts || []).map((a) => a.ref)]), unsent: p.unsent,
    buttons: ((p.el.querySelector('msg-unsent') || { children: [] }).children.filter((c) => c.tagName === 'BUTTON').map((b) => b.textContent)) };
  const p2 = _resendUnsentSubmit('s-1');
  await tick();
  gate.resolve();
  await p2;
  console.log(JSON.stringify({ cleared, failed, back, resent: { sent: fakeWs.sent, composer: _composer.value, staged: window.ChatArtifactPicker.list().map((i) => i.ref),
    tracked: [..._pendingUndeliveredSubmits.entries()].map(([id, r]) => [id, r.chatId, !!r.unsent]), drawnAgain: drawn.length } }));
  process.exit(0);
})();
"""
    )
    assert out["cleared"] == {"composer": "", "staged": 0}
    assert out["failed"] == {
        "composer": "next draft",
        "staged": ["artB"],
        "drawn": 0,
        "notes": 0,
        "toasts": [['Your message in "Quarterly numbers" was not sent — it is kept there as Not sent.', "error"]],
        "tracked": [["s-1", "c1", "summarize A", ["art1"]]],
        "stored": ["agnes-chat-pending:c1"],
    }
    assert out["back"] == {"drawn": [["summarize A", ["art1"]]], "unsent": True, "buttons": ["Resend", "Discard"]}
    assert out["resent"]["sent"] == [{"type": "user_msg", "text": "summarize A", "client_msg_id": "s-1", "artifacts": [{"ref": "art1"}]}]
    assert out["resent"]["composer"] == "next draft" and out["resent"]["staged"] == ["artB"]
    assert out["resent"]["tracked"] == [["s-1", "c1", False]] and out["resent"]["drawnAgain"] == 1


# ---------------------------------------------------------------------------
# The scenario matrix (round 7): every mode × failure × next step × content,
# asserting the tracker's invariants I1–I6 (the comment block above
# `_pendingUndeliveredSubmits` in chat.js) after each step.
# ---------------------------------------------------------------------------

#: `existing` is an EMPTY existing session (an eager "+ New chat" row): a
#: conversation with turns whose socket is down holds the composer instead
#: (TEAG-205) and files nothing — main's feature, tested in
#: tests/test_chat_composer_hold_and_draft.py.
MODES = ["new-nosession", "new-created", "existing", "resend-chat", "resend-landing"]
FAILURES = ["before-socket", "refused"]
STEPS = ["stay", "switch", "refresh", "newchat"]
CONTENTS = ["text", "chips", "file-ready", "file-uploading"]

#: Combinations that cannot happen, and why. Kept as data so the matrix says
#: what it skips.
PRUNED: dict[tuple[str, str, str, str], str] = {}
for _m in MODES:
    for _c in CONTENTS:
        PRUNED[(_m, "refused", "switch", _c)] = (
            "a refusal arrives on the owning chat's socket, which a chat switch closes — "
            "it never reaches the page; the reconcile on return marks the row not sent"
        )
        if _m == "new-nosession":
            PRUNED[(_m, "refused", "stay", _c)] = "no session was created, so nothing was sent to be refused"
            PRUNED[(_m, "refused", "refresh", _c)] = PRUNED[(_m, "refused", "stay", _c)]
            PRUNED[(_m, "refused", "newchat", _c)] = PRUNED[(_m, "refused", "stay", _c)]
    for _s in STEPS:
        PRUNED[(_m, "refused", _s, "file-uploading")] = (
            "uploads settle before the message is sent, so a refused message never carries one still uploading"
        )

COMBOS = [(m, f, s_, c) for m in MODES for f in FAILURES for s_ in STEPS for c in CONTENTS if (m, f, s_, c) not in PRUNED]


_MATRIX = r"""
const apiCalls = [];
api = async (path, opts) => { apiCalls.push([path, (opts && opts.method) || 'GET']); return []; };
const decorated = [];
_decorateArtifactChips = (el, items) => { decorated.push((items || []).map((i) => i.ref)); const d = drawn.find((x) => x.el === el); if (d && !(d.attached_artifacts || []).length) d.attached_artifacts = (items || []).slice(); };
hideCapabilities = () => { globalThis.capabilitiesHidden = true; };
const P = window.ChatArtifactPicker;
const A = { ref: 'art1', id: 'art1', title: 'A', version: 1 };

function reset() {
  _pendingUndeliveredSubmits.clear(); _resendArtifacts.clear(); _resendAttachments.clear();
  store = {}; drawn.length = 0; notes.length = 0; toasts.length = 0; apiCalls.length = 0; decorated.length = 0;
  messages.children = []; P.clear(); ChatAttachments._items = []; fakeWs.sent = []; globalThis.ws = null;
  _composer.value = ''; _composerHeld = false; _sessionHasTurns = false; _sessionEmptyConfirmed = false;
  gate.create = null; globalThis.capabilitiesHidden = false;
}
function wipeTranscript() { for (const c of messages.children) c.isConnected = false; messages.children = []; }
function key(owner) { return 'agnes-chat-pending:' + (owner || '__landing__'); }
function rowsIn(k) { try { return JSON.parse(store[k] || '[]'); } catch (_) { return []; } }
function fileNames(list) { return (list || []).map((a) => [a.uploadName, a.status || null]); }

// The invariants, checked against the ONE tracked row `id` with owner `owner`.
function check(tag, id, owner, extra) {
  const v = [];
  const p = _pendingUndeliveredSubmits.get(id);
  if (!p) { v.push(tag + ': I1 the row is gone from the tracker'); return v; }
  if ((p.chatId || null) !== (owner || null)) v.push(tag + ': I1 owner ' + JSON.stringify(p.chatId) + ' != ' + JSON.stringify(owner));
  for (const k of Object.keys(store)) {
    if (!k.startsWith('agnes-chat-pending:')) continue;
    const has = rowsIn(k).some((r) => r.id === id);
    if (k === key(owner) && !has) v.push(tag + ': I1/I3 not persisted under ' + k);
    if (k !== key(owner) && has) v.push(tag + ': I1 also persisted under ' + k);
  }
  if (!store[key(owner)]) v.push(tag + ': I3 nothing persisted under ' + key(owner));
  const onScreen = (owner || null) === (currentChatId || null);
  const drawnHere = !!(p.el && p.el.isConnected && messages.children.includes(p.el));
  if (onScreen && !drawnHere && !(extra && extra.inFlight)) v.push(tag + ': I2 owner on screen but no bubble');
  if (!onScreen && drawnHere) v.push(tag + ': I2 drawn while the owner is not on screen');
  if (!onScreen && messages.children.length) v.push(tag + ': I2 a bubble sits in a chat that is not the owner');
  const saved = rowsIn(key(owner)).find((r) => r.id === id);
  if (saved) {
    if ((saved.text || '') !== (p.text || '')) v.push(tag + ': I3 text differs in store');
    const a1 = JSON.stringify((p.artifacts || []).map((a) => a.ref)), a2 = JSON.stringify((saved.artifacts || []).map((a) => a.ref));
    if (a1 !== a2) v.push(tag + ': I3 chips differ in store ' + a1 + ' vs ' + a2);
    const f1 = JSON.stringify((p.attachments || []).map((a) => a.uploadName)), f2 = JSON.stringify((saved.attachments || []).map((a) => a.uploadName));
    if (f1 !== f2) v.push(tag + ': I3 files differ in store ' + f1 + ' vs ' + f2);
  }
  if (drawnHere) {
    const m = drawn.find((d) => d.el === p.el) || drawn[drawn.length - 1];
    const want = JSON.stringify((p.artifacts || []).map((a) => a.ref));
    const got = JSON.stringify(((m && m.attached_artifacts) || []).map((a) => a.ref));
    if (want !== got && !(extra && extra.decorated)) v.push(tag + ': I5 bubble chips ' + got + ' != ' + want);
    for (const f of p.attachments || []) {
      if (!(f.path && (p.text || '').includes(f.path)) && !((m && m.content) || '').includes(f.uploadName)) v.push(tag + ': I5 bubble does not name ' + f.uploadName);
    }
  }
  return v;
}

async function scenario(mode, failure, step, content) {
  reset();
  const out = { violations: [], notes: [] };
  const landing = mode === 'new-nosession' || mode === 'new-created' || mode === 'resend-landing';
  currentChatId = landing ? null : 'c1';
  let text = content === 'text' ? 'hello there' : '';
  if (content === 'chips') text = '';
  let uploading = null;
  const stage = () => {
    if (content === 'chips') P.stage(A);
    if (content === 'file-ready') ChatAttachments._items.push({ uploadName: 'a.png', path: '/uploads/a.png', kind: 'image', status: 'ready' });
    if (content === 'file-uploading') {
      let done; uploading = { uploadName: 'b.png', path: null, kind: 'image', status: 'uploading', promise: new Promise((r) => { done = r; }) };
      uploading.finish = () => { uploading.status = 'ready'; uploading.path = '/uploads/b.png'; done(); };
      ChatAttachments._items.push(uploading);
    }
  };
  let id, owner, run;
  if (mode.startsWith('resend')) {
    // The row exists already: filed by an earlier failure, drawn on screen.
    stage();
    const snap = { chatId: currentChatId, submitId: 's-row', text, artifacts: content === 'chips' ? P.take() : [], attachments: ChatAttachments.take(), afterMessageId: null };
    _fileNeverStartedSubmit(snap, { createdChatId: null });
    id = 's-row'; owner = currentChatId;
    out.violations.push(...check('pre-filed', id, owner));
    run = _resendUnsentSubmit(id);
  } else {
    stage(); _composer.value = text;
    run = submitUserMessage(text);
    id = 's-' + _ids; owner = currentChatId;
  }
  await tick();
  if (step === 'switch') { currentChatId = 'B'; wipeTranscript(); }
  const creates = mode === 'new-created' || mode === 'resend-landing' || (mode === 'new-nosession' && failure === 'refused');
  if (creates) gate.create = 'A1';
  if (failure === 'before-socket') {
    if (creates) { // the session was created, then the socket failed
      const sw = currentChatId; gate.create = null;
      if (step !== 'switch') { currentChatId = 'A1'; wipeTranscript(); }
      run = run; // eslint-disable-line no-self-assign
      // report the created session through the holder the way ensureWsReady does
      gate.rejectCreated = 'A1';
    }
    gate.reject(new Error('WebSocket did not open within 6 s'));
  } else {
    if (creates && step !== 'switch') wipeTranscript();
    gate.resolve();
  }
  await run; await tick();
  if (mode === 'new-created' || mode === 'resend-landing') owner = 'A1';
  if (failure === 'refused') {
    if (fakeWs.sent.length !== 1) out.violations.push('refused: expected one user_msg, got ' + fakeWs.sent.length);
    else if (fakeWs.sent[0].client_msg_id !== id) out.violations.push('I6/resend: sent id ' + fakeWs.sent[0].client_msg_id + ' != ' + id);
    _takeBackRefusedArtifacts(currentChatId, id);
    _settlePendingSubmit(currentChatId, id);
  }
  out.violations.push(...check('after-failure', id, owner));
  if (uploading && step !== 'refresh') { uploading.finish(); await tick(); await tick(); out.violations.push(...check('upload-settled', id, owner)); }
  if (step === 'refresh') {
    _pendingUndeliveredSubmits.clear(); wipeTranscript(); drawn.length = 0;
    _rehydratePendingSubmits(owner);
    if ((owner || null) === (currentChatId || null)) _restoreUndeliveredSubmits(owner, { note: false });
    out.violations.push(...check('after-refresh', id, owner));
    const p = _pendingUndeliveredSubmits.get(id);
    if (p && uploading && !(p.attachments || []).some((a) => a.uploadName === 'b.png')) out.violations.push('after-refresh: I3 the uploading file is gone');
    if (p && failure === 'refused' && !p.refused) out.violations.push('after-refresh: the refused flag did not survive');
  }
  if (step === 'newchat') {
    // "+ New chat": the session being left must not be archived when it owns a row.
    currentChatId = owner; _sessionHasTurns = false; _sessionEmptyConfirmed = true;
    await _releaseEmptyCurrentSession();
    if (apiCalls.some(([p, m]) => m === 'PUT' && p.includes('/archived'))) out.violations.push('newchat: I4 the session owning the row was archived');
    currentChatId = 'N1'; wipeTranscript();
    out.violations.push(...check('after-newchat', id, owner));
  }
  return out;
}

(async () => {
  const combos = JSON.parse(process.argv[1] || '[]');
  const results = {};
  for (const [m, f, s, c] of combos) {
    try { results[[m, f, s, c].join('|')] = await scenario(m, f, s, c); }
    catch (e) { results[[m, f, s, c].join('|')] = { violations: ['threw: ' + (e && e.stack || e)] }; }
  }
  console.log(JSON.stringify(results));
  process.exit(0);
})();
"""


@pytest.fixture(scope="module")
def matrix() -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    js = _read()
    rel = js[js.index("async function _releaseEmptyCurrentSession() {") :]
    rel = rel[: rel.index("\n}\n") + 3]
    script = (
        _HARNESS + _PICKER_JS.read_text() + "\n" + _undelivered_submit_block() + _helpers_block() + _compose_text_fn()
        + _PICKER + _STUBS + _submit_fn() + rel + _MATRIX
    )
    out = subprocess.run([node, "-e", script, json.dumps(COMBOS)], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_the_matrix_prunes_only_what_it_explains():
    assert len(MODES) * len(FAILURES) * len(STEPS) * len(CONTENTS) == 160
    assert len(COMBOS) + len(set(PRUNED)) == 160
    assert all(PRUNED[k] for k in PRUNED)


@pytest.mark.parametrize("combo", COMBOS, ids=lambda c: "|".join(c))
def test_invariants_hold(matrix, combo):
    res = matrix["|".join(combo)]
    assert res["violations"] == [], res["violations"]
