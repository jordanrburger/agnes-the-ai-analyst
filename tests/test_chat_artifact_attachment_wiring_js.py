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
const currentUserEmail = 'me@example.com';
const lastSeenSeqByChat = new Map();
const console = { error: () => {}, warn: () => {}, log: (s) => process.stdout.write(String(s) + "\n") };
const SAY = { undeliveredSubmit: 'UNDELIVERED' };
function renderMessage(m) { drawn.push(m); const b = new El('article'); b.className = 'msg msg-user'; messages.appendChild(b); }
const api = async () => [];
function _stashDraftForSignIn() {}
function handleExpiredSession() { return false; }
const _bubble = () => new El('article');
"""

_PICKER = r"""
const restored = [];
window.ChatArtifactPicker = {
  restore: (items) => restored.push(items.map((i) => i.ref)),
  chipLabel: (i) => (i.title || ('Artifact ' + i.ref)) + (Number.isInteger(i.version) ? ' · v' + i.version : ''),
};
"""


def _run(body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = _HARNESS + _undelivered_submit_block() + _helpers_block() + _PICKER + body
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


ARTS = [{"ref": "art1", "id": "art1", "title": "Q3", "version": 2}]


def test_a_refused_submit_returns_to_an_empty_composer_with_its_chips():
    out = _run(
        f"""
const el = _bubble();
_pendingUndeliveredSubmits.set('s1', {{ chatId: 'c1', text: 'compare these', el, afterMessageId: null }});
_attachSubmitArtifacts('s1', {json.dumps(ARTS)});
const took = _takeBackRefusedArtifacts('c1', 's1');
console.log(JSON.stringify({{ took, composer: _composer.value, restored, removed: !el.isConnected, tracked: _pendingUndeliveredSubmits.size, notes: notes.map((n) => n.action) }}));
"""
    )
    assert out == {
        "took": True,
        "composer": "compare these",
        "restored": [["art1"]],
        "removed": True,
        "tracked": 0,
        "notes": [],
    }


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
