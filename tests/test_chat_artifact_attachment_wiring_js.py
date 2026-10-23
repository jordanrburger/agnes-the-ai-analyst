"""The chat.js wiring around attached artifacts ("+ → Artifact", #2983 PR D),
run under node as BEHAVIOUR: the undelivered-submit tracker slice (the same
block `tests/test_chat_reconnect_lifecycle.py` runs) plus the artifact
helpers that sit right after `submitUserMessage`. What is pinned: a refused
submit comes back without overwriting a draft the reader has typed since
(an affordance restores it); the tracker persists and rehydrates the
artifacts a submit carried, so a Resend after a refresh still sends them;
the transcript chips are text only; a split row keeps its original text
reachable; a refused row owns its files too and Restore hands them back as
chips, all or nothing. `submitUserMessage` itself is not node-runnable (it
drives the socket, the onboarding and the dashboard), so its pins here are
source assertions.
"""

from __future__ import annotations

import json
import re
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
let _lookIsNext = false;
const _lookNext = () => _lookIsNext;
"""

_PICKER_JS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "chat_artifact_picker.js"

# The REAL picker (its staged list, cap and all-or-nothing `restore`), with
# `restore` wrapped to log what it actually staged.
_PICKER = r"""
const restored = [];
{
  const real = window.ChatArtifactPicker;
  const _restore = real.restore;
  real.restore = (items, opts) => { const ok = _restore(items, opts); if (ok && items.length) restored.push(items.map((i) => i.ref)); return ok; };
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
    """restoring five refused chips over a newer pick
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
_lookIsNext = true;
const nextSummary = _originalTextDisclosure('x').children[0].text();
console.log(JSON.stringify({ chipClass: chips.className, labels: chips.children.map((c) => c.text()), icons: chips.children.map((c) => c.children[0].attrs.icon),
  disclosure: { tag: disclosure.tagName, cls: disclosure.className, summary: disclosure.children[0].text(), body: disclosure.children[1].text() }, nextSummary }));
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
    assert out["nextSummary"] == "Show the message as sent"


def test_an_artifact_only_submit_survives_a_reload_as_not_sent_with_its_chips():
    """`_markUnsent` dropped a pending entry whose text is empty,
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



def test_restore_of_a_refused_submit_returns_its_files_as_chips_and_strips_their_lines_all_or_nothing():
    """Restore put back the text and the artifact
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


def test_a_refused_row_owns_its_ready_files_across_a_reload():
    """`_attachSubmitAttachments` puts the files a submit carried on its
    tracker entry (the ones that did not fail to upload); the ready ones
    persist with the row and come back ready, so Restore after a refresh can
    still hand them to the strip as chips."""
    out = _run(
        f"""
_pendingUndeliveredSubmits.set('s9', {{ chatId: 'c1', text: 'q', el: null, afterMessageId: 'm1' }});
_attachSubmitAttachments('s9', {json.dumps(UPLOAD)}.concat([{{ uploadName: 'lost.pdf', path: null, kind: 'file', status: 'failed' }}]));
_attachSubmitAttachments('s9', []);
const p = _pendingUndeliveredSubmits.get('s9');
const live = {{ files: p.attachments.map((a) => a.uploadName), persisted: JSON.parse(store['agnes-chat-pending:c1']).map((x) => [x.id, (x.attachments || []).map((a) => [a.uploadName, a.path])]) }};
_pendingUndeliveredSubmits.clear();
_rehydratePendingSubmits('c1');
const q = _pendingUndeliveredSubmits.get('s9');
console.log(JSON.stringify({{ live, reload: q.attachments.map((a) => [a.uploadName, a.path, a.status]) }}));
"""
    )
    assert out["live"] == {"files": ["a.png"], "persisted": [["s9", [["a.png", "/uploads/a.png"]]]]}
    assert out["reload"] == [["a.png", "/uploads/a.png", "ready"]]


def test_a_never_started_submit_puts_its_chips_back_only_where_main_puts_its_files_back():
    """Source pins: a Resend that failed before
    the socket used to put its chips into the shared composer, so the next
    unrelated message carried them too. The chips follow exactly the path
    the attached FILES take on the same branches — restored when an ordinary
    submit's are, never for a resend (its row keeps them) — and whole or not
    at all: the picker's `restore` never evicts newer picks under the cap."""
    js = _read()
    body = js[js.index("async function submitUserMessage(") :]
    body = body[: body.index("\n}\n")]
    closure = body[body.index("const _restoreArtifacts = () => {") :]
    closure = closure[: closure.index("\n  };\n")]
    assert "if (keepComposer || !picker || !pendingArtifacts.length) return;" in closure
    # Never dropped: over the cap if need be — the strip then says so and
    # the send is blocked until the reader is back under it.
    assert "picker.restore(pendingArtifacts, { overCap: true });" in closure
    assert "could not be put back" not in closure
    guard = "if (!keepComposer && _refuseOverCapArtifacts(picker)) return;"
    assert guard in body and body.index(guard) < body.index("ChatAttachments.take()")
    # Wherever main puts the files back, the chips go back through the closure.
    for line in re.findall(r"^\s*ChatAttachments\.restore\(pendingAttachments\);\n(.*)$", body, re.M):
        assert "_restoreArtifacts();" in line, "a path restores the files but not the chips"
    assert body.count("ChatAttachments.restore(pendingAttachments);") == body.count("_restoreArtifacts();") >= 1


def test_a_send_over_the_artifact_cap_is_refused_client_side_and_says_what_to_remove():
    """The other half of the over-cap restore: `_refuseOverCapArtifacts`
    blocks the send while the picker holds more than the cap, telling the
    reader with the strip's own sentence; under the cap it lets the send
    through. (The server's cap stays the backstop.)"""
    out = _run(
        """
const P = window.ChatArtifactPicker;
const six = [1, 2, 3, 4, 5, 6].map((i) => ({ ref: 'a' + i, id: 'a' + i, title: '', version: null }));
P.restore(six, { overCap: true });
const blocked = _refuseOverCapArtifacts(P);
const afterBlock = { toasts: toasts.slice(), count: P.count() };
P.unstage('a6');
const allowed = _refuseOverCapArtifacts(P);
console.log(JSON.stringify({ blocked, afterBlock, allowed, none: _refuseOverCapArtifacts(null), toasts }));
"""
    )
    assert out["blocked"] is True and out["afterBlock"] == {"toasts": [["6 of 5 — remove one to send", "warn"]], "count": 6}
    assert out["allowed"] is False and out["none"] is False and len(out["toasts"]) == 1


def test_a_resend_hands_the_rows_files_in_beside_its_chips_and_composes_their_lines_once():
    """a resend took no files (`keepComposer`), so
    the replacement tracker entry lost the row's files and a later refusal
    could restore only raw path lines. `_resendUnsentSubmit` hands the row's
    files in through `_resendAttachments` exactly as it hands its chips
    through `_resendArtifacts`; `composeText` never doubles a line the
    composed text already carries."""
    out = _run(
        f"""
(async () => {{
const calls = [];
globalThis.submitUserMessage = async (text, opts) => {{ calls.push([text, opts.submitId, opts.keepComposer, (_resendArtifacts.get(opts.submitId) || []).map((a) => a.ref), (_resendAttachments.get(opts.submitId) || []).map((a) => a.uploadName)]); }};
const composed = 'q\\n\\n[Attached image: /uploads/a.png — open it with the Read tool before answering.]';
_pendingUndeliveredSubmits.set('s1', {{ chatId: 'c1', text: composed, el: null, afterMessageId: null, unsent: true }});
_attachSubmitArtifacts('s1', {json.dumps(ARTS)});
_attachSubmitAttachments('s1', {json.dumps(UPLOAD)});
await _resendUnsentSubmit('s1');
console.log(JSON.stringify({{ calls, compose: [composeText(composed, {json.dumps(UPLOAD)}), composeText('q', {json.dumps(UPLOAD)})] }}));
}})();
"""
    )
    composed = "q\n\n[Attached image: /uploads/a.png — open it with the Read tool before answering.]"
    assert out["calls"] == [[composed, "s1", True, ["art1"], ["a.png"]]]
    assert out["compose"] == [composed, composed], "a line already in the text is not added twice"
    js = _read()
    body = js[js.index("async function submitUserMessage(") :]
    body = body[: body.index("\n}\n")]
    assert "const pendingAttachments = _resendAttachments.get(submitId) || (!keepComposer && ChatAttachments.count() ? ChatAttachments.take() : []);" in body
    assert "_resendAttachments.delete(submitId);" in body


def _submit_fn() -> str:
    js = _read()
    start = js.index("async function submitUserMessage(")
    return js[start : js.index("\n}\n", start) + 3]


def _free_identifiers(src: str) -> list[str]:
    """Every identifier `submitUserMessage` reaches for outside itself — the
    harness defines the ones under test and stubs the rest as no-ops."""
    code = re.sub(r"//.*", "", src)
    code = re.sub(r"`(?:[^`\\]|\\.)*`", "``", code)
    code = re.sub(r'"(?:[^"\\]|\\.)*"', '""', code)
    code = re.sub(r"'(?:[^'\\]|\\.)*'", "''", code)
    ids = set(re.findall(r"(?<![\w$.])([A-Za-z_$][\w$]*)\b", code))
    kw = set("async function await const let var if else return try catch for of new true false null undefined typeof void this throw while break continue in instanceof switch case default class finally".split())
    return sorted(i for i in ids - kw if not i.isdigit())


_SUBMIT_STUBS = r"""
const _snapshots = { drop() {} };
// Values the function reads as such (a no-op function would be truthy).
let _composerHeld = false, _sessionEmptyConfirmed = false, _localSubmitPending = false, _reattachGuessedTurn = false;
_sessionHasTurns = false; // the harness's own: an empty existing session, so the composer is cleared, not held
let _historyRecheckInFlight = null, _historyPos = 0, _historyDraft = '', _historyBrowsing = false, lastUserText = '';
const _promptHistory = [];
let serverReadyPromise = Promise.resolve();
let _ids = 0;
function _newSubmitId() { return 's-' + (++_ids); }
const _runCards = { currentReply: () => null, clearReply() {}, decorateEcho() {} };
function _lastPersistedMessageId() { return null; }
function _readComposerDraft() { return ''; }
async function onboardingOnUserMessage() { return false; }
function _submitFailureNotice() { return { message: 'x', tone: 'error', items: [] }; }
Object.assign(ChatAttachments, {
  take() { const t = this._items; this._items = []; return t; },
  restore(items) { this._items = (items || []).concat(this._items); },
  settle: async (items) => ({ ready: items.filter((i) => i.status === 'ready'), failed: [] }),
  composeText,
});
const fakeWs = { readyState: 1, sent: [], send(s) { this.sent.push(JSON.parse(s)); } };
let ws = null;
const gate = { fail: true };
async function ensureWsReady() { await new Promise((r) => setTimeout(r, 0)); if (gate.fail) throw new Error('WebSocket did not open within 6 s'); ws = fakeWs; }
"""


def _run_submit(body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    fn = _submit_fn()
    head = _HARNESS + _PICKER_JS.read_text() + "\n" + _undelivered_submit_block() + _helpers_block() + _compose_text_fn() + _PICKER + _SUBMIT_STUBS
    noop = "".join(f'if (typeof {n} === "undefined") globalThis.{n} = () => {{}};\n' for n in _free_identifiers(fn))
    script = head + noop + fn + body
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_a_resend_that_never_started_leaves_the_strip_alone_and_its_row_keeps_its_files():
    """Introduced by the files handoff: a Resend whose connection wait failed
    reached the catch, whose `ChatAttachments.restore(pendingAttachments)`
    ran for the ROW's files (handed in through `_resendAttachments`) — they
    landed on the shared strip and rode the next, unrelated message while
    the row still owned them. Only what was TAKEN from the composer goes
    back: for a resend nothing is (the row keeps files and chips, strip and
    picker untouched); for an ordinary submit the strip gets its file and
    the picker its chip back, as before. The real `submitUserMessage` runs
    here against a wait that fails."""
    out = _run_submit(
        f"""
(async () => {{
  const composed = 'q\\n\\n[Attached image: /uploads/a.png — open it with the Read tool before answering.]';
  _pendingUndeliveredSubmits.set('s1', {{ chatId: 'c1', text: composed, el: null, afterMessageId: null, unsent: true }});
  _attachSubmitArtifacts('s1', {json.dumps(ARTS)});
  _attachSubmitAttachments('s1', {json.dumps(UPLOAD)});
  _composer.value = 'my next question';
  await _resendUnsentSubmit('s1');
  const p = _pendingUndeliveredSubmits.get('s1');
  const resend = {{ strip: ChatAttachments._items.map((f) => f.uploadName), picker: window.ChatArtifactPicker.count(), composer: _composer.value,
    row: {{ files: p.attachments.map((f) => f.uploadName), chips: p.artifacts.map((a) => a.ref), unsent: !!p.unsent }}, handoffs: [_resendAttachments.size, _resendArtifacts.size] }};
  ChatAttachments._items = [{{ uploadName: 'b.pdf', path: '/uploads/b.pdf', kind: 'file', status: 'ready' }}];
  window.ChatArtifactPicker.stage({{ ref: 'artB', id: 'artB', title: 'B', version: 1 }});
  _composer.value = 'hello';
  await submitUserMessage('hello');
  console.log(JSON.stringify({{ resend, ordinary: {{ strip: ChatAttachments._items.map((f) => f.uploadName), picker: window.ChatArtifactPicker.list().map((i) => i.ref), composer: _composer.value }} }}));
  process.exit(0);
}})();
"""
    )
    assert out["resend"] == {
        "strip": [], "picker": 0, "composer": "my next question",
        "row": {"files": ["a.png"], "chips": ["art1"], "unsent": True}, "handoffs": [0, 0],
    }
    assert out["ordinary"] == {"strip": ["b.pdf"], "picker": ["artB"], "composer": "hello"}
    body = _submit_fn()
    sites = re.findall(r"^\s*(.*ChatAttachments\.restore\(pendingAttachments\);)$", body, re.M)
    assert sites and all(line.startswith("if (!keepComposer) ") for line in sites), sites
