"""The chat.js wiring around attached artifacts ("+ → Artifact", #2983 PR D),
run under node as BEHAVIOUR: the undelivered-submit tracker slice (the same
block `tests/test_chat_reconnect_lifecycle.py` runs) plus the artifact
helpers that sit right after `submitUserMessage`. What is pinned: a refused
submit comes back without overwriting a draft the reader has typed since
(an affordance restores it); the tracker persists and rehydrates the
artifacts a submit carried, so a Resend after a refresh still sends them;
the transcript chips are text only; a split row keeps its original text
reachable. `submitUserMessage` itself is not node-runnable (it drives the
socket, the onboarding and the dashboard), so its one frame-shape pin stays
in `tests/test_chat_artifact_picker_js.py`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_chat_reconnect_lifecycle import _read, _undelivered_submit_block


def _helpers_block() -> str:
    js = _read()
    start = js.index("/** Artifacts a resend hands back to `submitUserMessage`")
    end = js.index("/** Publish the composer's REAL height")
    return js[start:end]


_HARNESS = r"""
"use strict";
class El {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.className = ''; this.textContent = ''; this.listeners = {}; this.attrs = {}; this.isConnected = true; this.parentNode = null; }
  get classList() { const self = this; return { add(c) { if (!self.className.split(/\s+/).includes(c)) self.className = (self.className + ' ' + c).trim(); }, remove(c) { self.className = self.className.split(/\s+/).filter((x) => x && x !== c).join(' '); }, contains(c) { return self.className.split(/\s+/).includes(c); } }; }
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
  append(...cs) { cs.forEach((c) => this.appendChild(c)); }
  insertBefore(c, ref) { c.parentNode = this; const i = this.children.indexOf(ref); if (i < 0) this.children.push(c); else this.children.splice(i, 0, c); return c; }
  get firstChild() { return this.children[0] || null; }
  remove() { this.isConnected = false; if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((c) => c !== this); }
  addEventListener(n, f) { (this.listeners[n] ||= []).push(f); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  all() { return this.children.flatMap((c) => [c, ...c.all()]); }
  querySelector(sel) { const cls = sel.replace(/^\./, ''); return this.all().find((e) => e.className.split(/\s+/).includes(cls)) || null; }
  text() { return this.children.length ? this.children.map((c) => c.text()).join('') : this.textContent; }
}
const document = { createElement: (t) => new El(t) };
const iconEl = (name, cls) => { const e = new El('svg'); e.className = cls || ''; e.attrs.icon = name; return e; };
const window = { ChatArtifactPicker: null, GroundedSelection: null };
let store = {};
const sessionStorage = { getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); }, removeItem: (k) => { delete store[k]; } };
const notes = [];
function renderSystemNote(text, tone, opts) { notes.push({ text, tone, action: opts && opts.action ? opts.action.label : null, onClick: opts && opts.action ? opts.action.onClick : null }); }
const _composer = { value: '' };
const messages = new El('div');
messages.querySelectorAll = (sel) => messages.children.filter((c) => c.className.split(/\s+/).includes('msg-user'));
const $ = (id) => (id === 'chat-input' ? _composer : id === 'chat-messages' ? messages : null);
const drawn = [];
function autosizeComposer() {}
function _setComposerText(ta, value) { ta.value = value; }
let currentChatId = 'c1';
// I4: the empty-state/thread chrome a restore may switch; a thread with turns by default.
let _sessionHasTurns = true;
function hideCapabilities() {}
function _markConversationStarted() {}
const toasts = [];
function showToast(text, kind, opts) { toasts.push([text, kind]); }
const ChatAttachments = {
  _items: [], MAX: 8,
  count() { return this._items.length; },
  canAdd(n) { return this._items.length + n <= this.MAX; },
  addUploaded(f) { if (!this.canAdd(1)) return false; this._items.push({ ...f, status: 'ready' }); return true; },
  stripLines: (text, files) => stripLines(text, files),
};
const _sessionsCache = [{ id: 'c1', title: 'Quarterly numbers' }, { id: 'c2', title: 'Other' }];
const currentUserEmail = 'me@example.com';
const lastSeenSeqByChat = new Map();
const console = { error: () => {}, warn: () => {}, log: (s) => process.stdout.write(String(s) + "\n") };
const SAY = { undeliveredSubmit: 'UNDELIVERED' };
function renderMessage(m) { const b = new El('article'); b.className = 'msg msg-user'; messages.appendChild(b); drawn.push({ ...m, el: b }); }
let api = async () => [];
function _stashDraftForSignIn() {}
function handleExpiredSession() { return false; }
const _bubble = () => new El('article');
"""

_PICKER_JS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "chat_artifact_picker.js"

# The REAL picker (its staged list, cap and all-or-nothing `restore`), with
# `restore` wrapped to log what it actually staged.
_PICKER = r"""
const restored = [];
{
  const real = window.ChatArtifactPicker;
  const _restore = real.restore;
  real.restore = (items) => { const ok = _restore(items); if (ok && items.length) restored.push(items.map((i) => i.ref)); return ok; };
}
"""


def _compose_text_fn() -> str:
    """`ChatAttachments.composeText`, the pure line builder, out of its IIFE."""
    js = _read()
    start = js.index("  function _lineFor(f) {")
    end = js.index("  function stripLines(text, files) {", start)
    end = js.index("\n  }\n", end) + len("\n  }\n")
    return js[start:end]


def _run(body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = _HARNESS + _PICKER_JS.read_text() + "\n" + _undelivered_submit_block() + _helpers_block() + _compose_text_fn() + _PICKER + body
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


ARTS = [{"ref": "art1", "id": "art1", "title": "Q3", "version": 2}]
FIVE = [{"ref": f"old{i}", "id": f"old{i}", "title": f"O{i}", "version": i} for i in range(1, 6)]


def test_a_refused_submit_is_kept_as_not_sent_even_over_an_empty_composer():
    """Round 3 (one rule instead of one patch per path): a not-sent row OWNS
    its text and chips, and nothing moves them into the composer on its
    own — not a refusal, whatever the composer holds. The row offers
    Restore and Discard; Restore is the only way in."""
    out = _run(
        f"""
const el = _bubble();
_pendingUndeliveredSubmits.set('s1', {{ chatId: 'c1', text: 'compare these', el, afterMessageId: null }});
_attachSubmitArtifacts('s1', {json.dumps(ARTS)});
const took = _takeBackRefusedArtifacts('c1', 's1');
const p = _pendingUndeliveredSubmits.get('s1');
const before = {{ took, composer: _composer.value, restored: restored.slice(), staged: window.ChatArtifactPicker.count(), kept: el.isConnected, tracked: _pendingUndeliveredSubmits.size,
  refused: !!(p && p.refused), buttons: {_unsent_buttons()}, notes: notes.length }};
{_click("el", "Restore")};
console.log(JSON.stringify({{ before, composer: _composer.value, restored, staged: window.ChatArtifactPicker.list().map((i) => i.ref), removed: !el.isConnected, tracked: _pendingUndeliveredSubmits.size }}));
"""
    )
    assert out["before"] == {
        "took": True,
        "composer": "",
        "restored": [],
        "staged": 0,
        "kept": True,
        "tracked": 1,
        "refused": True,
        "buttons": ["Restore", "Discard"],
        "notes": 0,
    }
    assert out == {
        **out,
        "composer": "compare these",
        "restored": [["art1"]],
        "staged": ["art1"],
        "removed": True,
        "tracked": 0,
    }


def test_restore_is_all_or_nothing_when_the_rows_chips_would_not_fit_beside_the_staged_ones():
    """Devin (round 3, red): restoring five refused chips over a newer pick
    silently evicted the pick. Restore now refuses to restore partially: the
    row stays, its button is usable again and a short note on the row says
    what to do; the composer and the staged chips are untouched. Once the
    reader makes room, Restore goes through whole."""
    out = _run(
        f"""
const el = _bubble();
_pendingUndeliveredSubmits.set('s1', {{ chatId: 'c1', text: 'five docs', el, afterMessageId: null }});
_attachSubmitArtifacts('s1', {json.dumps(FIVE)});
_takeBackRefusedArtifacts('c1', 's1');
window.ChatArtifactPicker.stage({{ ref: 'new1', id: 'new1', title: 'N', version: 1 }});
_composer.value = 'next question';
{_click("el", "Restore")};
const row = el.querySelector('msg-unsent');
const btn = row.children.find((c) => c.textContent === 'Restore');
const note = row.querySelector('msg-unsent__note');
const blocked = {{ composer: _composer.value, staged: window.ChatArtifactPicker.list().map((i) => i.ref), tracked: _pendingUndeliveredSubmits.size, kept: el.isConnected,
  usable: btn.disabled === false, note: note ? note.textContent : null, restored: restored.slice() }};
window.ChatArtifactPicker.unstage('new1');
btn.listeners.click[0]();
console.log(JSON.stringify({{ blocked, composer: _composer.value, staged: window.ChatArtifactPicker.list().map((i) => i.ref), tracked: _pendingUndeliveredSubmits.size, removed: !el.isConnected }}));
"""
    )
    assert out["blocked"] == {
        "composer": "next question",
        "staged": ["new1"],
        "tracked": 1,
        "kept": True,
        "usable": True,
        "note": "Remove some attached artifacts first.",
        "restored": [],
    }
    assert out["composer"] == "next question\n\nfive docs"
    assert out["staged"] == ["old1", "old2", "old3", "old4", "old5"] and out["tracked"] == 0 and out["removed"] is True


def _unsent_buttons(var: str = "el") -> str:
    return f"(({var}.querySelector('msg-unsent') || {{ children: [] }}).children.filter((c) => c.tagName === 'BUTTON').map((b) => b.textContent))"


def _click(var: str, label: str) -> str:
    return f"{var}.querySelector('msg-unsent').children.find((c) => c.textContent === '{label}').listeners.click[0]()"


def test_a_refused_submit_does_not_overwrite_a_draft_typed_since_and_stays_recoverable_until_restored():
    """Review P2 (round 1): the text was restored only when the composer was
    empty, so a reader already typing their next message lost the refused
    question. Devin (round 2, red): the one-time note action that offered it
    back was retired by the NEXT user bubble, and with the tracker entry
    already deleted the message and its chips were gone for good. The draft
    stays; the refused submit stays in the tracker, flagged, drawn as "Not
    sent" with Restore and Discard — no note action to retire — and neither
    the nack that follows the error frame nor a newer message settles it.
    Restore appends it after the draft, with its chips, and only then lets
    it go."""
    out = _run(
        f"""
const el = _bubble();
_composer.value = 'a new draft';
_pendingUndeliveredSubmits.set('s1', {{ chatId: 'c1', text: 'compare these', el, afterMessageId: null }});
_attachSubmitArtifacts('s1', {json.dumps(ARTS)});
_takeBackRefusedArtifacts('c1', 's1');
_settlePendingSubmit('c1', 's1');
renderMessage({{ role: 'user', content: 'a new draft' }});
const p = _pendingUndeliveredSubmits.get('s1');
const before = {{ composer: _composer.value, restored: restored.slice(), notes: notes.length, tracked: [..._pendingUndeliveredSubmits.keys()],
  refused: !!(p && p.refused), unsent: !!(p && p.unsent), kept: el.isConnected && el.classList.contains('is-unsent'), buttons: {_unsent_buttons()},
  persisted: JSON.parse(store['agnes-chat-pending:c1']).map((r) => [r.id, r.unsent, r.refused, (r.artifacts || []).map((a) => a.ref)]) }};
{_click("el", "Restore")};
console.log(JSON.stringify({{ before, composer: _composer.value, restored, tracked: _pendingUndeliveredSubmits.size, removed: !el.isConnected, store: store['agnes-chat-pending:c1'] || null }}));
"""
    )
    assert out["before"] == {
        "composer": "a new draft",
        "restored": [],
        "notes": 0,
        "tracked": ["s1"],
        "refused": True,
        "unsent": True,
        "kept": True,
        "buttons": ["Restore", "Discard"],
        "persisted": [["s1", True, True, ["art1"]]],
    }
    assert out["composer"] == "a new draft\n\ncompare these" and out["restored"] == [["art1"]]
    assert out == {**out, "tracked": 0, "removed": True, "store": None}


def test_a_kept_refused_submit_survives_a_reload_with_restore_and_can_be_discarded():
    """The flag rides the tracker's sessionStorage row: after a reload the
    entry is drawn afresh with its chips and a Restore (not a Resend, which
    would carry the same unreadable reference again); Resend on such an
    entry restores too; Discard drops it without touching the composer."""
    out = _run(
        f"""
(async () => {{
store['agnes-chat-pending:c1'] = JSON.stringify([
  {{ id: 's1', text: 'compare these', afterMessageId: null, unsent: true, refused: true, artifacts: {json.dumps(ARTS)} }},
  {{ id: 's2', text: '', afterMessageId: null, unsent: true, refused: true, artifacts: {json.dumps(ARTS)} }},
  {{ id: 's3', text: 'plain retry', afterMessageId: null, unsent: true }},
]);
_rehydratePendingSubmits('c1');
for (const [id, p] of _pendingSubmitsFor('c1')) _markUnsent(id, p);
const [p1, p2, p3] = ['s1', 's2', 's3'].map((id) => _pendingUndeliveredSubmits.get(id));
const buttons = [p1, p2, p3].map((p) => {_unsent_buttons("p.el")});
_composer.value = 'typing';
await _resendUnsentSubmit('s1');
const afterResend = {{ composer: _composer.value, restored: restored.slice(), tracked: [..._pendingUndeliveredSubmits.keys()] }};
_discardUnsentSubmit('s2');
console.log(JSON.stringify({{ buttons, drawn: drawn.map((m) => [m.content, (m.attached_artifacts || []).map((a) => a.ref)]), afterResend,
  afterDiscard: {{ composer: _composer.value, restored, tracked: [..._pendingUndeliveredSubmits.keys()], removed: !p2.el.isConnected }} }}));
}})();
"""
    )
    assert out["buttons"] == [["Restore", "Discard"], ["Restore", "Discard"], ["Resend", "Discard"]]
    assert out["drawn"] == [["compare these", ["art1"]], ["", ["art1"]], ["plain retry", []]]
    assert out["afterResend"] == {
        "composer": "typing\n\ncompare these",
        "restored": [["art1"]],
        "tracked": ["s2", "s3"],
    }
    assert out["afterDiscard"] == {
        "composer": "typing\n\ncompare these",
        "restored": [["art1"]],
        "tracked": ["s3"],
        "removed": True,
    }


def test_the_tracker_persists_and_rehydrates_the_artifacts_a_submit_carried():
    """Review P2: `_persistPendingSubmits` / `_rehydratePendingSubmits` did not
    carry `artifacts`, so a Resend after a refresh dropped them (an
    artifact-only message vanished). Saved when attached, back after a
    rehydrate, absent when there were none."""
    out = _run(
        f"""
_pendingUndeliveredSubmits.set('s1', {{ chatId: 'c1', text: 'compare these', el: null, afterMessageId: 'm1' }});
_persistPendingSubmits('c1');
_attachSubmitArtifacts('s1', {json.dumps(ARTS)});
_pendingUndeliveredSubmits.set('s2', {{ chatId: 'c1', text: 'plain', el: null, afterMessageId: 'm2' }});
_persistPendingSubmits('c1');
const saved = JSON.parse(store['agnes-chat-pending-submits:c1'] || store[Object.keys(store)[0]]);
_pendingUndeliveredSubmits.clear();
_rehydratePendingSubmits('c1');
const back = [...(_pendingUndeliveredSubmits.entries())].map(([id, p]) => [id, p.text, p.artifacts || null]);
console.log(JSON.stringify({{ saved: saved.map((r) => [r.id, r.artifacts || null]), back }}));
"""
    )
    assert out["saved"] == [["s1", ARTS], ["s2", None]]
    assert out["back"] == [["s1", "compare these", ARTS], ["s2", "plain", None]]


def test_the_transcript_chips_are_text_only_and_a_split_row_keeps_its_original_text():
    out = _run(
        """
const chips = _artifactChipsNode([{ ref: 'a', title: '<b>bold</b>', version: 1 }, { ref: 'shr_b', title: '', version: null }]);
const disclosure = _originalTextDisclosure('Attached artifacts — raw block <script>');
console.log(JSON.stringify({ chipClass: chips.className, labels: chips.children.map((c) => c.text()), icons: chips.children.map((c) => c.children[0].attrs.icon),
  disclosure: { tag: disclosure.tagName, cls: disclosure.className, summary: disclosure.children[0].text(), body: disclosure.children[1].text() } }));
"""
    )
    assert out["chipClass"] == "msg-artifact-chips"
    assert out["labels"] == ["<b>bold</b> · v1", "Artifact shr_b"] and out["icons"] == ["file-text", "file-text"]
    assert out["disclosure"] == {
        "tag": "DETAILS",
        "cls": "msg-artifact-original",
        "summary": "Show original text",
        "body": "Attached artifacts — raw block <script>",
    }


def test_an_artifact_only_submit_survives_a_reload_as_not_sent_with_its_chips():
    """Devin (red): `_markUnsent` dropped a pending entry whose text is empty,
    so an artifact-only message vanished after a reconnect/reload with no
    Resend. An entry that carries artifacts is kept and drawn with its
    chips; one with neither text nor artifacts is still dropped."""
    out = _run(
        f"""
_pendingUndeliveredSubmits.set('s1', {{ chatId: 'c1', text: '', el: null, afterMessageId: null, artifacts: {json.dumps(ARTS)} }});
_pendingUndeliveredSubmits.set('s2', {{ chatId: 'c1', text: '', el: null, afterMessageId: null }});
_markUnsent('s1', _pendingUndeliveredSubmits.get('s1'));
_markUnsent('s2', _pendingUndeliveredSubmits.get('s2'));
const p = _pendingUndeliveredSubmits.get('s1');
console.log(JSON.stringify({{ kept: [..._pendingUndeliveredSubmits.keys()], unsent: p && p.unsent, drawn: drawn.map((m) => [m.content, m.attached_artifacts]),
  bubble: !!(p && p.el), marked: !!(p && p.el && p.el.querySelector('msg-unsent')), persisted: JSON.parse(Object.values(store)[0]).map((r) => [r.id, r.unsent, r.artifacts || null]) }}));
"""
    )
    assert out["kept"] == ["s1"] and out["unsent"] is True
    assert out["drawn"] == [["", ARTS]]
    assert out["bubble"] is True and out["marked"] is True
    assert out["persisted"] == [["s1", True, ARTS]]


def test_the_sign_in_stash_carries_the_staged_artifacts():
    """Devin: a 401 mid-submit stashed the text and the uploaded files but
    not the artifact chips. They ride in the stash and merge with an
    earlier one."""
    out = _run(
        f"""
_stashDraftForSignIn('c1', {{ typed: 'first', artifacts: {json.dumps(ARTS)} }});
_stashDraftForSignIn('c1', {{ lost: ['lost one'], artifacts: [{{ ref: 'art2', id: 'art2', title: 'Two', version: 1 }}] }});
_stashDraftForSignIn('c2', {{ typed: 'plain' }});
console.log(JSON.stringify({{ c1: JSON.parse(store['agnes-chat-draft:c1']), c2: JSON.parse(store['agnes-chat-draft:c2']) }}));
"""
    )
    assert out["c1"]["text"] == "lost one\n\nfirst"
    assert [a["ref"] for a in out["c1"]["artifacts"]] == ["art1", "art2"]
    assert out["c2"] == {"text": "plain", "attachments": []}, "no artifacts: the stash keeps its old shape"


UPLOAD = [{"uploadName": "a.png", "path": "/uploads/a.png", "kind": "image", "status": "ready"}]


def _snapshot(**over) -> str:
    snap = {"chatId": "c1", "submitId": "s1", "text": "summarize A", "artifacts": ARTS, "attachments": UPLOAD, "afterMessageId": "m9"}
    snap.update(over)
    return json.dumps(snap)


def test_a_failed_submit_becomes_a_not_sent_row_and_never_touches_the_draft_typed_since():
    """Devin (#3028, red): a send that failed after another draft was typed
    staged the failed message's chips beside that draft, so sending B
    carried A's artifacts. One rule: the submit's snapshot becomes a Not
    sent row that owns its text, chips and files; the composer and the
    picker are left exactly as the reader has them."""
    out = _run(
        f"""
_composer.value = 'summarize B';
window.ChatArtifactPicker.stage({{ ref: 'artB', id: 'artB', title: 'B', version: 1 }});
const outcome = _fileNeverStartedSubmit({_snapshot()});
const p = _pendingUndeliveredSubmits.get('s1');
console.log(JSON.stringify({{ outcome, composer: _composer.value, staged: window.ChatArtifactPicker.list().map((i) => i.ref), notes: notes.length,
  row: p && {{ chatId: p.chatId, text: p.text, unsent: p.unsent, arts: p.artifacts.map((a) => a.ref), files: p.attachments.map((a) => a.uploadName), after: p.afterMessageId, drawn: !!(p.el && p.el.isConnected) }},
  buttons: {_unsent_buttons("p.el")}, drawn: drawn.map((m) => [m.content, (m.attached_artifacts || []).map((a) => a.ref)]),
  persisted: JSON.parse(store['agnes-chat-pending:c1']).map((r) => [r.id, r.unsent, (r.artifacts || []).map((a) => a.ref), r.attachments || null]) }}));
"""
    )
    assert out["outcome"] == {"outcome": "shown", "chatId": "c1"}
    assert out["composer"] == "summarize B" and out["staged"] == ["artB"] and out["notes"] == 0
    assert out["row"] == {"chatId": "c1", "text": "summarize A", "unsent": True, "arts": ["art1"], "files": ["a.png"], "after": "m9", "drawn": True}
    # The redrawn bubble names the files it carries (round 5).
    assert out["buttons"] == ["Resend", "Discard"] and out["drawn"] == [["summarize A\n\n[Attached image: a.png]", ["art1"]]]
    assert out["persisted"] == [["s1", True, ["art1"], [{"uploadName": "a.png", "path": "/uploads/a.png", "kind": "image"}]]]


def test_a_failed_submit_is_filed_under_its_own_conversation_when_the_reader_has_switched():
    """Devin (#3028, red): the failure landed after a chat switch and the
    row was drawn in the newly opened chat. The snapshot names the
    conversation the submit belongs to: the row is persisted into THAT
    conversation's store only — not rendered here — and shows when the
    reader returns (the open rehydrates and reconciles)."""
    out = _run(
        f"""
currentChatId = 'c2';
const outcome = _fileNeverStartedSubmit({_snapshot()});
const away = {{ outcome, drawn: drawn.length, bubbles: messages.children.length, c1: JSON.parse(store['agnes-chat-pending:c1']).map((r) => r.id), c2: store['agnes-chat-pending:c2'] || null,
  tracked: [..._pendingUndeliveredSubmits.entries()].map(([id, p]) => [id, p.chatId, !!p.el]) }};
currentChatId = 'c1';
_pendingUndeliveredSubmits.clear();
_rehydratePendingSubmits('c1');
_restoreUndeliveredSubmits('c1', {{ note: false }});
const p = _pendingUndeliveredSubmits.get('s1');
console.log(JSON.stringify({{ away, back: {{ drawn: drawn.map((m) => m.content), buttons: {_unsent_buttons("p.el")}, files: p.attachments.map((a) => [a.uploadName, a.path, a.status]) }} }}));
"""
    )
    assert out["away"] == {"outcome": {"outcome": "stored", "chatId": "c1"}, "drawn": 0, "bubbles": 0, "c1": ["s1"], "c2": None, "tracked": [["s1", "c1", False]]}
    assert out["back"] == {"drawn": ["summarize A\n\n[Attached image: a.png]"], "buttons": ["Resend", "Discard"], "files": [["a.png", "/uploads/a.png", "ready"]]}


def test_resend_reuses_the_rows_id_and_hands_its_own_chips_and_files_back_in_and_a_failed_resend_stays_one_row():
    """Devin (#3028, red): the filed message still offered "Try again" under
    a fresh id, and restored its uploads into the composer. The row's own
    Resend is the retry: the ORIGINAL id, the row's chips and files handed
    to the submit, the composer untouched — and a resend that never
    started is the same row ("kept"), never a second one. A resend from a
    landing whose session the retry created adopts that session."""
    out = _run(
        f"""
(async () => {{
const calls = [];
globalThis.submitUserMessage = async (text, opts) => {{ calls.push([text, opts.submitId, opts.keepComposer, (_resendArtifacts.get(opts.submitId) || []).map((a) => a.ref), (_resendAttachments.get(opts.submitId) || []).map((a) => a.uploadName)]); }};
_fileNeverStartedSubmit({_snapshot()});
_composer.value = 'unrelated draft';
await _resendUnsentSubmit('s1');
const p = _pendingUndeliveredSubmits.get('s1');
const afterResend = {{ calls, composer: _composer.value, staged: window.ChatArtifactPicker.count(), tracked: [..._pendingUndeliveredSubmits.keys()] }};
const kept = _fileNeverStartedSubmit({_snapshot()}, {{ resend: true }});
const same = _pendingUndeliveredSubmits.get('s1') === p;
const keptTracked = [..._pendingUndeliveredSubmits.keys()];
_pendingUndeliveredSubmits.clear(); store = {{}};
currentChatId = null;
const landing = _fileNeverStartedSubmit({_snapshot(chatId=None, submitId="s2", afterMessageId=None)});
const q = _pendingUndeliveredSubmits.get('s2');
const inMemory = {{ landing, chatId: q.chatId, drawn: !!(q.el && q.el.isConnected), stored: Object.keys(store) }};
currentChatId = 'new1';
const adopted = _fileNeverStartedSubmit({_snapshot(chatId=None, submitId="s2", afterMessageId=None)}, {{ resend: true, createdChatId: 'new1' }});
console.log(JSON.stringify({{ afterResend, kept, same, tracked: keptTracked, inMemory, adopted, adoptedChat: q.chatId, stored: Object.keys(store) }}));
}})();
"""
    )
    assert out["afterResend"] == {
        "calls": [["summarize A", "s1", True, ["art1"], ["a.png"]]],
        "composer": "unrelated draft",
        "staged": 0,
        "tracked": ["s1"],
    }
    assert out["kept"] == {"outcome": "kept", "chatId": "c1"} and out["same"] is True and out["tracked"] == ["s1"]
    assert out["inMemory"] == {"landing": {"outcome": "shown", "chatId": None}, "chatId": None, "drawn": True, "stored": ["agnes-chat-pending:__landing__"]}
    # Adopted by the session the resend created: out of the landing key.
    assert out["adopted"] == {"outcome": "kept", "chatId": "new1"} and out["adoptedChat"] == "new1" and out["stored"] == ["agnes-chat-pending:new1"]


def test_submit_user_message_snapshots_before_the_wait_and_its_catch_files_the_snapshot_and_nothing_else():
    """Source pins — `submitUserMessage` is not node-runnable. The snapshot
    is taken before any await; the catch hands it to the one helper and
    touches neither the composer nor the picker nor the attachment strip,
    hands back no empty state, and offers no separate retry that would mint
    a second id — the failure sentence goes in the transcript beside the row."""
    js = _read()
    body = js[js.index("async function submitUserMessage(") :]
    body = body[: body.index("\n}\n")]
    snap = (
        "const snapshot = { chatId: currentChatId || null, submitId, text, artifacts: pendingArtifacts, "
        "attachments: pendingAttachments, afterMessageId: currentChatId ? _lastPersistedMessageId() : null };"
    )
    assert snap in body and body.index(snap) < body.index("await ensureWsReady(swapAgent, releaseLeaving, sessionOut);")
    catch = body[body.index("} catch (err) {") : body.index("// 3. Now ``#chat-messages`` is stable")]
    assert "const sessionOut = { chatId: null };" in body and body.index("const sessionOut = { chatId: null };") < body.index("await ensureWsReady(swapAgent, releaseLeaving, sessionOut);")
    assert "const filed = _fileNeverStartedSubmit(snapshot, { resend: keepComposer, createdChatId: sessionOut.chatId });" in catch
    assert "_announceNeverStarted(filed, { sentence: _noticeSentence(notice), tone: notice.tone });" in catch
    # A held composer (TEAG-205) still has the message on screen and says so
    # beside it; for a message that LEFT the composer the notice is placed by
    # the announcer — in the transcript only when the row is on screen.
    held = catch[catch.index("if (holdComposer) {") : catch.index("const filed = _fileNeverStartedSubmit(")]
    assert "_submitFailureNotice(err, { held: true })" in held and "renderSystemNote(" in held
    assert "renderSystemNote(" not in catch[catch.index("const filed = _fileNeverStartedSubmit(") :]
    assert "_sessionHasTurns" not in catch
    assert "_submitFailureNotice(err)" in catch
    for forbidden in ("taFailed", "ChatAttachments.restore(", "picker.restore(", "showSuggestionFailure(", "showCapabilities();", "_markConversationNotStarted();", "submitUserMessage(text)"):
        assert forbidden not in catch, forbidden
    assert "picker.restore(" not in body
    # A resend hands the row's files back in the way it hands its chips.
    assert "let pendingAttachments = _resendAttachments.get(submitId) || (takeNow && ChatAttachments.count() ? ChatAttachments.take() : []);" in body


def test_a_file_only_submit_that_failed_is_kept_with_resend_and_survives_a_reload():
    """Devin (#3028, round 5, red): `_markUnsent` dropped a detached entry
    with neither text nor chips — which is exactly what a screenshot sent
    with an empty box is once its connection failed (no optimistic bubble
    exists before the wait), and what it is again after a refresh. An
    entry is content when it has text OR chips OR files; the bubble names
    the files so the reader can tell which message it is. An entry with
    none of the three is still dropped."""
    out = _run(
        f"""
const r = _fileNeverStartedSubmit({_snapshot(text="", artifacts=[])});
const p = _pendingUndeliveredSubmits.get('s1');
const first = {{ r, buttons: {_unsent_buttons("p.el")}, drawn: drawn.map((m) => m.content), persisted: JSON.parse(store['agnes-chat-pending:c1']).map((x) => [x.id, x.text, (x.attachments || []).map((a) => a.uploadName)]) }};
_pendingUndeliveredSubmits.clear(); drawn.length = 0;
_rehydratePendingSubmits('c1');
_restoreUndeliveredSubmits('c1', {{ note: false }});
const q = _pendingUndeliveredSubmits.get('s1');
_pendingUndeliveredSubmits.set('empty', {{ chatId: 'c1', text: '', el: null, afterMessageId: null }});
_markUnsent('empty', _pendingUndeliveredSubmits.get('empty'));
console.log(JSON.stringify({{ first, reload: {{ buttons: {_unsent_buttons("q.el")}, drawn: drawn.map((m) => m.content), files: q.attachments.map((a) => a.status) }}, tracked: [..._pendingUndeliveredSubmits.keys()] }}));
"""
    )
    assert out["first"] == {"r": {"outcome": "shown", "chatId": "c1"}, "buttons": ["Resend", "Discard"], "drawn": ["[Attached image: a.png]"], "persisted": [["s1", "", ["a.png"]]]}
    assert out["reload"] == {"buttons": ["Resend", "Discard"], "drawn": ["[Attached image: a.png]"], "files": ["ready"]}
    assert out["tracked"] == ["s1"], "an entry with no text, no chips and no files is still dropped"


def test_a_sessionless_submit_is_owned_by_the_session_it_created_and_never_by_the_chat_on_screen():
    """Devin (#3028, round 5, red): a sessionless send that failed after the
    reader opened another EMPTY chat adopted that chat (the fallback read
    `currentChatId` at failure time). The owner comes from the submit
    alone — the session its own `ensureWsReady` created (`createdChatId`) —
    or the row stays in the in-memory landing tracker, shown only on the
    landing. Nothing ever appears in the chat that merely happens to be on
    screen."""
    out = _run(
        f"""
currentChatId = 'B';
const none = _fileNeverStartedSubmit({_snapshot(chatId=None, afterMessageId=None)}, {{ createdChatId: null }});
const inB = {{ none, drawn: drawn.length, bubbles: messages.children.length, stored: Object.keys(store), tracked: [..._pendingUndeliveredSubmits.entries()].map(([id, p]) => [id, p.chatId]) }};
_pendingUndeliveredSubmits.clear(); store = {{}};
const created = _fileNeverStartedSubmit({_snapshot(chatId=None, submitId="s2", afterMessageId=None)}, {{ createdChatId: 'A1' }});
const ownedByA1 = {{ created, drawn: drawn.length, stored: Object.keys(store), a1: JSON.parse(store['agnes-chat-pending:A1']).map((x) => x.id) }};
currentChatId = 'A1';
_pendingUndeliveredSubmits.clear();
_rehydratePendingSubmits('A1');
_restoreUndeliveredSubmits('A1', {{ note: false }});
const backInA1 = drawn.map((m) => m.content);
currentChatId = null; drawn.length = 0; _pendingUndeliveredSubmits.clear();
const landing = _fileNeverStartedSubmit({_snapshot(chatId=None, submitId="s3", afterMessageId=None)}, {{ createdChatId: null }});
console.log(JSON.stringify({{ inB, ownedByA1, backInA1, landing: {{ landing, drawn: drawn.map((m) => m.content) }} }}));
"""
    )
    assert out["inB"] == {"none": {"outcome": "stored", "chatId": None}, "drawn": 0, "bubbles": 0, "stored": ["agnes-chat-pending:__landing__"], "tracked": [["s1", None]]}
    assert out["ownedByA1"] == {"created": {"outcome": "stored", "chatId": "A1"}, "drawn": 0, "stored": ["agnes-chat-pending:A1"], "a1": ["s2"]}
    assert out["backInA1"] == ["summarize A\n\n[Attached image: a.png]"]
    assert out["landing"] == {"landing": {"outcome": "shown", "chatId": None}, "drawn": ["summarize A\n\n[Attached image: a.png]"]}


def test_the_failure_is_announced_where_the_row_is_a_note_beside_it_or_a_toast_naming_the_conversation():
    """Devin (#3028, round 5): the failure sentence was rendered in whatever
    chat was on screen, under a row that was not there. A note in the
    transcript only when the row is ("shown", or a resend's own row);
    otherwise a transient toast naming the conversation the message is
    kept in — or the new chat, for a landing row not on screen."""
    out = _run(
        r"""
const N = { sentence: "Agnes couldn't be reached just now. It is kept above as Not sent — Resend sends it again.", tone: 'error' };
_announceNeverStarted({ outcome: 'shown', chatId: 'c1' }, N);
_announceNeverStarted({ outcome: 'kept', chatId: 'c1' }, N);
_announceNeverStarted({ outcome: 'stored', chatId: 'c2' }, N);
_announceNeverStarted({ outcome: 'stored', chatId: 'zzz' }, { sentence: 'x', tone: 'warn' });
_announceNeverStarted({ outcome: 'stored', chatId: null }, N);
console.log(JSON.stringify({ notes: notes.map((n) => [n.text, n.tone]), toasts }));
"""
    )
    assert out["notes"] == [
        ["Agnes couldn't be reached just now. It is kept above as Not sent — Resend sends it again.", "error"],
        ["Agnes couldn't be reached just now. It is kept above as Not sent — Resend sends it again.", "error"],
    ]
    assert out["toasts"] == [
        ['Your message in "Other" was not sent — it is kept there as Not sent.', "error"],
        ["Your message in another conversation was not sent — it is kept there as Not sent.", "warn"],
        ["Your message on the new chat was not sent — it is kept there as Not sent.", "error"],
    ]


def test_uploads_ride_every_tracker_entry_including_the_post_send_window_and_a_reload():
    """Devin (#3028, round 5, analysis): the snapshot owned the files only in
    the pre-send window; `_neverLeft` and the post-send entry persisted text
    and chips without them. `_attachSubmitAttachments` puts the files on any
    entry (as `_attachSubmitArtifacts` does the chips), they persist and
    rehydrate as ready, and the bubble names only the files whose line the
    composed text does not already carry — a post-send entry's text has
    the lines, so a Resend must not double them: `composeText` skips a file
    whose line is already in the text."""
    out = _run(
        f"""
const composed = 'question\\n\\n[Attached image: /uploads/a.png — open it with the Read tool before answering.]';
_pendingUndeliveredSubmits.set('s9', {{ chatId: 'c1', text: composed, el: null, afterMessageId: 'm1' }});
_attachSubmitAttachments('s9', {json.dumps(UPLOAD)});
_attachSubmitAttachments('s9', []);
const p = _pendingUndeliveredSubmits.get('s9');
_markUnsent('s9', p);
const live = {{ files: p.attachments.map((a) => a.uploadName), drawn: drawn.map((m) => m.content), persisted: JSON.parse(store['agnes-chat-pending:c1']).map((x) => [x.id, (x.attachments || []).map((a) => a.path)]) }};
_pendingUndeliveredSubmits.clear(); drawn.length = 0;
_rehydratePendingSubmits('c1');
const q = _pendingUndeliveredSubmits.get('s9');
_markUnsent('s9', q);
console.log(JSON.stringify({{ live, reload: {{ files: q.attachments.map((a) => [a.uploadName, a.status]), drawn: drawn.map((m) => m.content), buttons: {_unsent_buttons("q.el")} }},
  compose: [composeText('question', {json.dumps(UPLOAD)}), composeText(composed, {json.dumps(UPLOAD)})] }}));
"""
    )
    assert out["live"] == {"files": ["a.png"], "drawn": ["question\n\n[Attached image: /uploads/a.png — open it with the Read tool before answering.]"], "persisted": [["s9", ["/uploads/a.png"]]]}
    assert out["reload"] == {"files": [["a.png", "ready"]], "drawn": ["question\n\n[Attached image: /uploads/a.png — open it with the Read tool before answering.]"], "buttons": ["Resend", "Discard"]}
    composed = "question\n\n[Attached image: /uploads/a.png — open it with the Read tool before answering.]"
    assert out["compose"] == [composed, composed], "a line already in the text is not added twice"


def test_source_pins_the_holder_and_the_post_send_entries_carry_uploads():
    js = _read()
    # The session THIS submit's readiness wait created is reported through a
    # holder — never inferred from the chat on screen.
    assert "async function ensureWsReady(swapAgent = false, releaseLeaving = false, sessionOut = null) {" in js
    ews = js[js.index("async function ensureWsReady(") :]
    ews = ews[: ews.index("\n}\n")]
    assert ews.count("await newChat(_pendingAgentSlug || undefined, undefined, sessionOut);") == 2
    assert "async function newChat(agentSlug, artifactId, sessionOut = null) {" in js
    nc = js[js.index("async function newChat(") :]
    nc = nc[: nc.index("\n}\n")]
    assert "if (sessionOut) sessionOut.chatId = created.id;" in nc and nc.index("if (sessionOut) sessionOut.chatId = created.id;") < nc.index("openSession(created.id, created.ws_url);")
    body = js[js.index("async function submitUserMessage(") :]
    body = body[: body.index("\n}\n")]
    never_left = body[body.index("const _neverLeft = () => {") :]
    never_left = never_left[: never_left.index("};")]
    assert "_attachSubmitAttachments(submitId, pendingAttachments);" in never_left
    post = body[body.index("_pendingUndeliveredSubmits.set(submitId, { chatId: submitChatId, text, el: echoedBubble, afterMessageId });") :]
    assert "_attachSubmitAttachments(submitId, pendingAttachments);" in post[:400]


def test_a_landing_row_survives_a_refresh_under_the_landing_key_and_moves_to_the_session_a_resend_creates():
    """Devin (#3028, round 6, red): a first message whose chat creation
    failed had no chat id, `_persistPendingSubmits` skipped it, and the
    composer was already cleared — a refresh lost the message for good.
    Landing rows persist under one fixed landing key, rehydrate on the
    landing with the same Resend/Discard, and leave the landing key only
    when a Resend creates the session (the post-send entry re-keys them)."""
    out = _run(
        f"""
currentChatId = null;
_fileNeverStartedSubmit({_snapshot(chatId=None, afterMessageId=None)}, {{ createdChatId: null }});
const stored = Object.keys(store);
_pendingUndeliveredSubmits.clear(); drawn.length = 0;
_rehydratePendingSubmits(null);
_restoreUndeliveredSubmits(null, {{ note: false }});
const p = _pendingUndeliveredSubmits.get('s1');
const back = {{ drawn: drawn.map((m) => m.content), buttons: {_unsent_buttons("p.el")}, chatId: p.chatId, arts: p.artifacts.map((a) => a.ref), files: p.attachments.map((a) => a.status) }};
_pendingUndeliveredSubmits.set('s1', {{ chatId: 'new1', text: p.text, el: p.el, afterMessageId: null, artifacts: p.artifacts, attachments: p.attachments }});
_persistPendingSubmits('new1');
_persistPendingSubmits(null);
console.log(JSON.stringify({{ stored, back, moved: Object.keys(store), keyed: JSON.parse(store['agnes-chat-pending:new1']).map((r) => r.id) }}));
"""
    )
    assert out["stored"] == ["agnes-chat-pending:__landing__"]
    assert out["back"] == {"drawn": ["summarize A\n\n[Attached image: a.png]"], "buttons": ["Resend", "Discard"], "chatId": None, "arts": ["art1"], "files": ["ready"]}
    assert out["moved"] == ["agnes-chat-pending:new1"] and out["keyed"] == ["s1"]
    js = _read()
    body = js[js.index("async function submitUserMessage(") :]
    body = body[: body.index("\n}\n")]
    post = body[body.index("_pendingUndeliveredSubmits.set(submitId, { chatId: submitChatId, text, el: echoedBubble, afterMessageId });") :]
    assert "if (givenId) _persistPendingSubmits(null);" in post[:600], "a resent landing row leaves the landing key"
    never_left = body[body.index("const _neverLeft = () => {") :]
    assert "if (givenId) _persistPendingSubmits(null);" in never_left[: never_left.index("};")]
    boot = js[js.index("// A first message whose chat creation failed") :][:900]
    assert "_rehydratePendingSubmits(null);" in boot and "_restoreUndeliveredSubmits(null, { note: false });" in boot
    assert "document.body.dataset.initialSession" in boot and "!currentChatId" in boot


def test_restore_of_a_refused_submit_returns_its_files_as_chips_and_strips_their_lines_all_or_nothing():
    """Devin (#3028, round 6): Restore put back the text and the artifact
    chips but not the FILE chips — the upload stayed as a raw path line in
    the text. Restore now strips the files' lines (the inverse of
    `composeText`) and re-adds them to the attachment strip as chips — all
    or nothing across chips AND files: a strip with no room keeps the row
    and says so."""
    out = _run(
        f"""
const composed = 'compare\\n\\n[Attached image: /uploads/a.png — open it with the Read tool before answering.]';
const el = _bubble();
_pendingUndeliveredSubmits.set('s1', {{ chatId: 'c1', text: composed, el, afterMessageId: null }});
_attachSubmitArtifacts('s1', {json.dumps(ARTS)});
_attachSubmitAttachments('s1', {json.dumps(UPLOAD)});
_takeBackRefusedArtifacts('c1', 's1');
for (let i = 0; i < 8; i++) ChatAttachments.addUploaded({{ uploadName: 'x' + i, path: '/u/x' + i, kind: 'file' }});
{_click("el", "Restore")};
const row = el.querySelector('msg-unsent');
const blocked = {{ tracked: _pendingUndeliveredSubmits.size, composer: _composer.value, note: row.querySelector('msg-unsent__note').textContent, strip: ChatAttachments.count(), staged: window.ChatArtifactPicker.count() }};
ChatAttachments._items = [];
row.children.find((c) => c.textContent === 'Restore').listeners.click[0]();
console.log(JSON.stringify({{ blocked, composer: _composer.value, strip: ChatAttachments._items.map((f) => [f.uploadName, f.path, f.kind, f.status]), staged: window.ChatArtifactPicker.list().map((i) => i.ref), tracked: _pendingUndeliveredSubmits.size, removed: !el.isConnected,
  strip2: [stripLines('a\\n\\n[Attached file: /u/b.pdf — read it from your working directory before answering.]\\n\\nmore', [{{ path: '/u/b.pdf', kind: 'file' }}]), stripLines('', [{{ path: '/u/b.pdf', kind: 'file' }}])] }}));
"""
    )
    assert out["blocked"] == {"tracked": 1, "composer": "", "note": "Remove some attached files first.", "strip": 8, "staged": 0}
    assert out["composer"] == "compare"
    assert out["strip"] == [["a.png", "/uploads/a.png", "image", "ready"]] and out["staged"] == ["art1"]
    assert out["tracked"] == 0 and out["removed"] is True
    assert out["strip2"] == ["a\n\nmore", ""]
