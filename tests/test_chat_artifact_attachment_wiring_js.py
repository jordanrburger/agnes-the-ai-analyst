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
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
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
const $ = (id) => (id === 'chat-input' ? _composer : null);
function autosizeComposer() {}
function _setComposerText(ta, value) { ta.value = value; }
let currentChatId = 'c1';
const currentUserEmail = 'me@example.com';
const lastSeenSeqByChat = new Map();
const console = { error: () => {}, warn: () => {}, log: (s) => process.stdout.write(String(s) + "\n") };
const SAY = { undeliveredSubmit: 'UNDELIVERED' };
function renderMessage() {}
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


def test_a_refused_submit_does_not_overwrite_a_draft_typed_since_and_offers_to_restore_it():
    """Review P2: the text was restored only when the composer was empty, so
    a reader already typing their next message lost the refused question.
    The draft stays; a note offers the refused message back, appended after
    the draft, with its chips."""
    out = _run(
        f"""
const el = _bubble();
_composer.value = 'a new draft';
_pendingUndeliveredSubmits.set('s1', {{ chatId: 'c1', text: 'compare these', el, afterMessageId: null }});
_attachSubmitArtifacts('s1', {json.dumps(ARTS)});
_takeBackRefusedArtifacts('c1', 's1');
const before = {{ composer: _composer.value, restored: restored.slice(), notes: notes.map((n) => [n.text, n.tone, n.action]) }};
notes[0].onClick();
console.log(JSON.stringify({{ before, composer: _composer.value, restored }}));
"""
    )
    assert out["before"]["composer"] == "a new draft" and out["before"]["restored"] == []
    assert out["before"]["notes"] == [["Your last message was not sent.", "warn", "Restore it"]]
    assert out["composer"] == "a new draft\n\ncompare these" and out["restored"] == [["art1"]]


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
