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
globalThis._sessionHasTurns = false;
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
  gate.reject = (e) => rej(e);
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
  currentChatId = 'c1';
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
