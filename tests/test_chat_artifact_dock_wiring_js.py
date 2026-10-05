from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "app" / "web" / "static" / "js"
CHAT = JS / "chat.js"


def _chat() -> str:
    return CHAT.read_text()


def _section() -> str:
    js = _chat()
    start = js.index("const _artifactReaderOrigin = ")
    end = js.index("//: The first question a Discuss conversation", start)
    return js[start:end]


def _function(name: str) -> str:
    js = _chat()
    start = js.index(f"function {name}(")
    end = js.index("\n}\n", start) + 3
    return js[start:end]


_HARNESS = r"""
Object.defineProperty(globalThis, 'navigator', { value: { userActivation: { isActive: true } }, configurable: true, writable: true });
class El {
  constructor(tag, id) { this.tagName = tag.toUpperCase(); this.id = id || ''; this.attrs = {}; this.children = []; this.parentNode = null; this.hidden = true; this.textContent = ''; this.listeners = {}; this.value = ''; this.type = ''; this.checked = false; this.className = '';
    if (tag === 'iframe') this.contentWindow = { postMessage() {} }; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
  hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k); }
  removeAttribute(k) { delete this.attrs[k]; }
  cloneNode() { const c = new El(this.tagName.toLowerCase(), this.id); c.attrs = Object.assign({}, this.attrs); c.hidden = this.hidden; return c; }
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
  replaceChild(n, o) { const i = this.children.indexOf(o); n.parentNode = this; this.children[i] = n; ids[n.id] = n; return o; }
  addEventListener(n, f) { (this.listeners[n] ||= []).push(f); }
  querySelectorAll(sel) { if (sel !== '*') return []; const out = []; const walk = (e) => e.children.forEach((c) => { out.push(c); walk(c); }); walk(this); return out; }
}
const ids = {};
const mk = (tag, id) => (ids[id] = new El(tag, id));
const dockEl = mk('aside', 'chat-artifact-dock');
dockEl.appendChild(mk('iframe', 'chat-artifact-dock-frame'));
['chat-artifact-dock-status', 'chat-artifact-dock-title', 'chat-artifact-selection-label', 'chat-artifact-selection-text', 'chat-artifact-selection-full'].forEach((id) => mk('span', id));
['chat-artifact-dock-close', 'chat-subject-dock', 'chat-subject-new', 'chat-subject-legacy', 'chat-artifact-selection-more', 'chat-artifact-selection-clear'].forEach((id) => mk('button', id));
mk('fieldset', 'chat-artifact-dock-mode');
mk('p', 'chat-legacy-companion');
mk('div', 'chat-artifact-selection');
const bodyClasses = new Set();
const document = { body: { dataset: { artifactReaderOrigin: 'https://reader.example.com' }, classList: { toggle: (c, on) => (on ? bodyClasses.add(c) : bodyClasses.delete(c)) } }, createElement: (t) => new El(t), get activeElement() { return dockEl.children[0]; } };
window.document = document;
window.location = { origin: 'https://agnes.example.com' };
window.addEventListener = () => {};
const $ = (id) => ids[id] || null;
const mints = [];
window.fetch = (url, init) => { mints.push({ url, body: JSON.parse(init.body) }); return Promise.resolve({ ok: true, status: 201, json: () => Promise.resolve({ codes: { '3': 'c3', '7': 'c7' } }) }); };
let currentChatId = null;
let _sessionsCache = [];
const calls = [];
const toasts = [];
const notes = [];
let finderRows = [];
async function api(url) { calls.push(['api', url]); return finderRows; }
async function openSession(id) { calls.push(['openSession', id]); currentChatId = id; const row = _sessionsCache.find((r) => r.id === id); _syncArtifactDock(row ? row.subject : null); }
async function newChat(slug, ref, opts) { calls.push(['newChat', slug, ref, opts || null]); return 'new-1'; }
function showToast(t, k) { toasts.push([t, k]); }
function renderSystemNote(text, tone, opts) { notes.push({ text, tone, label: opts && opts.action && opts.action.label, go: opts && opts.action && opts.action.onClick }); }
function handleExpiredSession() { return false; }
function _artifactStartMessage() { return 'could not start'; }
function _brandName() { return 'Agnes'; }
let _lastArtifactsStrip = null;
let _composerInputGen = 0;
const prefills = [];
function _prefillArtifactStarter(...args) { prefills.push(args); }
const strips = [];
function _syncArtifactsStrip(items) { strips.push(items); }
const tick = () => new Promise((r) => setTimeout(r, 0));
const SUBJECT = { kind: 'artifact', title: 'Q3 revenue', version: 3, url: 'https://reader.example.com/p/shr_q3', suggested_questions: [] };
const BOUND = { id: 'b1', artifact_chat: { bound: true }, subject: SUBJECT };
const UNBOUND = { id: 'u1', artifact_chat: { bound: false }, subject: SUBJECT };
const COMPANION = { id: 'k1', artifact_chat: { bound: true }, profile_context: { version: 3 }, subject: SUBJECT };
"""


def _node(body: str, extra: str = "") -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        "global.window = global;\n"
        + _HARNESS
        + (JS / "artifact_selection_panel.js").read_text()
        + "\n"
        + (JS / "artifact_dock.js").read_text()
        + "\n"
        + _section()
        + "\n"
        + extra
        + "\n(async () => {\n"
        + body
        + "\n})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });\n"
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_only_a_bound_discuss_conversation_docks_its_subject():
    out = _node(
        r"""
_sessionsCache = [BOUND, UNBOUND, COMPANION];
const r = {};
currentChatId = 'u1'; _syncArtifactDock(SUBJECT); await tick();
r.unbound = { hidden: $('chat-artifact-dock').hidden, mints: mints.length };
currentChatId = 'k1'; _syncArtifactDock(SUBJECT); await tick();
r.companion = { hidden: $('chat-artifact-dock').hidden, mints: mints.length };
currentChatId = 'b1'; _syncArtifactDock(SUBJECT); await tick();
r.bound = { hidden: $('chat-artifact-dock').hidden, mint: mints[0], open: bodyClasses.has('chat-artifact-dock-open'),
  src: $('chat-artifact-dock-frame').getAttribute('src') };
_syncArtifactDock(SUBJECT); await tick();
r.resyncMints = mints.length;
currentChatId = null;
_syncArtifactDock(null); await tick();
r.reset = { hidden: $('chat-artifact-dock').hidden, open: bodyClasses.has('chat-artifact-dock-open') };
console.log(JSON.stringify(r));
"""
    )
    assert out["unbound"] == {"hidden": True, "mints": 0}
    assert out["companion"] == {"hidden": True, "mints": 0}
    assert out["bound"]["hidden"] is False and out["bound"]["open"] is True
    assert out["bound"]["mint"] == {
        "url": "/api/artifacts/shr_q3/embed-codes",
        "body": {"versions": [3], "purpose": "ask"},
    }
    assert out["bound"]["src"] == "https://reader.example.com/p/shr_q3/v/3/embed?c=c3&ask=1"
    assert out["resyncMints"] == 1
    assert out["reset"] == {"hidden": True, "open": False}


def test_a_hidden_dock_stays_hidden_across_a_refresh_and_comes_back_on_request():
    out = _node(
        r"""
_sessionsCache = [BOUND]; currentChatId = 'b1';
_syncArtifactDock(SUBJECT); await tick();
$('chat-artifact-dock-close').listeners.click[0]();
const afterClose = { hidden: $('chat-artifact-dock').hidden, reopenShown: !$('chat-subject-dock').hidden };
_syncArtifactDock(SUBJECT); await tick();
const afterRefresh = $('chat-artifact-dock').hidden;
$('chat-subject-dock').listeners.click[0]();
console.log(JSON.stringify({ afterClose, afterRefresh, reopened: !$('chat-artifact-dock').hidden, mints: mints.length }));
"""
    )
    assert out == {
        "afterClose": {"hidden": True, "reopenShown": True},
        "afterRefresh": True,
        "reopened": True,
        "mints": 1,
    }


def test_show_beside_chat_is_offered_only_in_a_bound_conversation_and_mints_the_row():
    out = _node(
        r"""
const row = { artifact_id: 'art2', share_id: 'shr_costs', title: 'Costs', url: 'https://reader.example.com/p/shr_costs', version: 7 };
_sessionsCache = [BOUND, UNBOUND];
currentChatId = 'u1';
const unboundBtn = _showBesideChatButton(row, 'x');
currentChatId = 'b1';
_syncArtifactDock(SUBJECT); await tick();
const btn = _showBesideChatButton(row, 'x');
const noUrl = _showBesideChatButton({ ref: 'art9', version: 1 }, 'x');
btn.listeners.click[0](); await tick();
console.log(JSON.stringify({ unboundBtn, label: btn.textContent, noUrl, last: mints[mints.length - 1],
  src: $('chat-artifact-dock-frame').getAttribute('src') }));
"""
    )
    assert out["unboundBtn"] is None and out["noUrl"] is None
    assert out["label"] == "Show beside chat"
    assert out["last"] == {"url": "/api/artifacts/shr_costs/embed-codes", "body": {"versions": [7], "purpose": "ask"}}
    assert out["src"] == "https://reader.example.com/p/shr_costs/v/7/embed?c=c7&ask=1"


def test_a_staged_selection_is_taken_with_its_target_only_in_a_bound_conversation():
    out = _node(
        r"""
_sessionsCache = [BOUND, UNBOUND];
currentChatId = 'b1';
_syncArtifactDock(SUBJECT); await tick();
_artifactDock.handleMessage({ source: $('chat-artifact-dock-frame').contentWindow, origin: 'null', data: { type: 'ask-select', exact: 'grew 12 %' } });
const chipShown = !$('chat-artifact-selection').hidden;
const taken = _takeDockSelection();
const chipAfter = $('chat-artifact-selection').hidden;
const restored = _restoreDockSelection(taken);
currentChatId = 'u1';
const unbound = _takeDockSelection();
console.log(JSON.stringify({ chipShown, wire: taken.wire, chipAfter, restored, unbound }));
"""
    )
    assert out["chipShown"] is True and out["chipAfter"] is True
    assert out["wire"] == {
        "exact": "grew 12 %",
        "prefix": "",
        "suffix": "",
        "target": {"artifact": "shr_q3", "version": 3},
    }
    assert out["restored"] is True and out["unbound"] is None


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([{"id": "old", "artifact_chat": {"bound": True}, "subject": None}], [["openSession", "old"]]),
        (
            [{"id": "old", "artifact_chat": {"bound": True, "refused": "companion_pin_changed"}}],
            [["newChat", None, "shr_q3", {"ask": True, "dockVersion": None}]],
        ),
        ([], [["newChat", None, "shr_q3", {"ask": True, "dockVersion": None}]]),
    ],
)
def test_ask_deep_link_adopts_the_newest_bound_conversation_or_creates_one(rows, expected):
    out = _node(
        f"""
finderRows = {json.dumps(rows)};
const res = await _adoptOrCreateBoundArtifactChat('shr_q3');
console.log(JSON.stringify({{ res, calls, cached: _sessionsCache.map((s) => s.id) }}));
"""
    )
    assert out["calls"][0] == ["api", "/api/chat/sessions?profile=artifact-discuss&subject=shr_q3"]
    assert out["calls"][1:] == expected
    if expected[0][0] == "openSession":
        assert out["res"] == {"sessionId": "old", "created": False} and out["cached"] == ["old"]
    else:
        assert out["res"] == {"sessionId": "new-1", "created": True}


def test_a_closed_conversation_is_worded_here_with_a_way_on():
    out = _node(
        r"""
_sessionsCache = [BOUND]; currentChatId = 'b1';
_renderArtifactChatClosed('artifact_chat_disabled');
notes[0].go(); await tick();
console.log(JSON.stringify({ note: notes[0].text, tone: notes[0].tone, label: notes[0].label, calls }));
"""
    )
    assert out["note"].startswith("This conversation about “Q3 revenue” was closed because chat about this")
    assert "Ask Agnes" not in out["note"]
    assert out["tone"] == "error" and out["label"] == "Start a new conversation"
    assert out["calls"] == [["newChat", None, "shr_q3", {"ask": True}]]


def test_a_remote_image_in_an_artifact_conversation_never_loads():
    out = _node(
        r"""
const root = new El('div');
const img = root.appendChild(new El('img')); img.setAttribute('src', 'https://tracker.example.net/p.png');
const dec = _markdownDecorator();
dec(root);
const inArtifact = root.children[0].tagName;
artifactConversation = false;
const plain = _markdownDecorator() === applyInlineIcons;
console.log(JSON.stringify({ inArtifact, iconed: iconed.length, plain }));
""",
        extra=(
            "let artifactConversation = true;\n"
            "function _isArtifactConversation() { return artifactConversation; }\n"
            "const iconed = [];\n"
            "function applyInlineIcons(f) { iconed.push(f); }\n" + _function("_markdownDecorator")
        ),
    )
    assert out == {"inArtifact": "A", "iconed": 1, "plain": True}


def test_render_markdown_safe_goes_through_the_decorator():
    body = _function("renderMarkdownSafe")
    assert "window.AgnesMarkdown.render(text, _markdownDecorator(), parseOptions)" in body


def test_the_user_msg_frame_carries_the_selection_and_every_non_send_path_puts_it_back():
    js = _chat()
    submit = js[js.index("async function submitUserMessage(") : js.index("/** Artifacts a resend hands back")]
    assert "...(pendingSelection ? { selection: pendingSelection.wire } : {})" in submit
    assert "_takeDockSelection()" in submit
    assert submit.count("_restoreSelection();") == submit.count("_restoreArtifacts();") + 1
    assert 'if (onboardingTook !== "resubmit") _restoreSelection();' in submit
    assert submit.count("_attachSubmitSelection(submitId, pendingSelection)") == 3
    assert "if (p.selection) _restoreDockSelection(p.selection);" in _function("_restoreRefusedSubmit")
    assert "if (p.selection) _resendSelections.set(id, p.selection);" in js


def test_a_refused_selection_is_taken_back_and_a_closed_bound_conversation_uses_its_own_copy():
    js = _chat()
    assert "/^(artifact|selection_)/.test(String(frame.kind" in js
    closed = js[js.index('if (frame.kind === "companion_access" && _boundDiscussMeta()') :][:400]
    assert "_renderArtifactChatClosed(frame.reason)" in closed
    assert "break;" in closed


def test_the_ask_deep_link_is_opt_in_and_plain_artifact_links_are_unchanged():
    js = _chat()
    assert "const _artifactAsk = _takeArtifactAskFromUrl();" in js
    link = js[js.index("const _artifactAsk = _takeArtifactAskFromUrl();") :]
    link = link[: link.index("// Chat-driven onboarding")]
    assert (
        link.index("if ((_agentSlug || _artifactId) && !currentChatId && !_hadInitialSession) {")
        < link.index("if (_artifactId && _artifactAsk) {")
        < link.index("_adoptOrCreateBoundArtifactChat(_artifactId,")
        < link.index("} else {")
    )
    assert "newChat(_artifactId ? null : _agentSlug || null, _artifactId || null)" in js
    body = _function("newChat")
    assert "ask ? { artifact_id: artifactId, ask: true } : { artifact_id: artifactId }" in body


def test_the_approval_card_still_offers_no_allow_for_session_in_artifact_conversations():
    js = _chat()
    assert re.search(r"frame\.allow_session !== false && !_isArtifactConversation\(\)", js)


def test_a_fold_request_starts_a_fresh_bound_conversation_without_adopting():
    out = _node(
        """
finderRows = [{ id: 'old', artifact_chat: { bound: true }, subject: null }];
const res = await _adoptOrCreateBoundArtifactChat('shr_q3', { fresh: true });
console.log(JSON.stringify({ res, calls }));
"""
    )
    assert out["calls"] == [["newChat", None, "shr_q3", {"ask": True, "dockVersion": None}]]
    assert out["res"] == {"sessionId": "new-1", "created": True}


def test_without_a_postgres_backend_the_ask_link_falls_back_to_unbound_discuss():
    out = _node(
        """
newChat = async function (slug, ref, opts) {
  calls.push(['newChat', slug, ref, opts || null]);
  if (opts && opts.ask) { const e = new Error('requires_postgres_backend'); e.status = 501; throw e; }
  return 'plain-1';
};
const res = await _adoptOrCreateBoundArtifactChat('shr_q3');
console.log(JSON.stringify({ res, calls: calls.slice(1) }));
""",
    )
    assert out["calls"] == [["newChat", None, "shr_q3", {"ask": True, "dockVersion": None}], ["newChat", None, "shr_q3", None]]
    assert out["res"] == {"sessionId": "plain-1", "created": True}


def test_any_other_create_failure_is_not_swallowed():
    out = _node(
        """
newChat = async function (slug, ref, opts) {
  calls.push(['newChat', slug, ref, opts || null]);
  const e = new Error('artifact_chat_disabled'); e.status = 409; throw e;
};
let status = null;
try { await _adoptOrCreateBoundArtifactChat('shr_q3'); } catch (e) { status = e.status; }
console.log(JSON.stringify({ status, n: calls.filter((c) => c[0] === 'newChat').length }));
"""
    )
    assert out == {"status": 409, "n": 1}


def test_the_first_dock_of_an_adopted_conversation_uses_the_requested_version_never_the_head():
    out = _node(
        """
finderRows = [BOUND];
_sessionsCache = [BOUND];
await _adoptOrCreateBoundArtifactChat('shr_q3', { version: 2 });
await tick(); await tick();
console.log(JSON.stringify({ versions: mints.map((m) => m.body.versions), target: _artifactDock.target() }));
"""
    )
    assert out["versions"] == [[2]]
    assert out["target"]["version"] == 2


def test_the_subject_line_shows_the_docked_version():
    out = _node(
        """
const line = mk('div', 'chat-subject');
const link = mk('a', 'chat-subject-link');
const ver = mk('span', 'chat-subject-version');
finderRows = [BOUND];
_sessionsCache = [BOUND];
await _adoptOrCreateBoundArtifactChat('shr_q3', { version: 2 });
_syncSubjectLine(SUBJECT);
console.log(JSON.stringify({ text: ver.textContent }));
""",
        extra="const SUBJECT_TITLE_MAX = 120;\nfunction _syncFoldCommentNote() {}\nfunction _syncArtifactStarterChips() {}\nfunction _syncAgentSelect() {}\nfunction _syncAgentIdentity() {}\n" + _function("_syncSubjectLine"),
    )
    assert out["text"] == "· v2"


def test_a_requested_version_does_not_leak_into_a_later_conversation():
    out = _node(
        """
finderRows = [];
await _adoptOrCreateBoundArtifactChat('shr_q3', { version: 2 });
_sessionsCache = [BOUND];
currentChatId = 'b1';
_syncArtifactDock(SUBJECT);
await tick();
console.log(JSON.stringify({ target: _artifactDock.target() }));
"""
    )
    assert out["target"]["version"] == 3


def test_the_requested_version_is_docked_once_the_conversation_is_open():
    out = _node(
        """
finderRows = [BOUND];
_sessionsCache = [BOUND];
const res = await _adoptOrCreateBoundArtifactChat('shr_q3', { version: 2 });
await tick(); await tick();
const frame = $('chat-artifact-dock-frame');
console.log(JSON.stringify({ res, target: _artifactDock.target(), open: !$('chat-artifact-dock').hidden }));
"""
    )
    assert out["res"] == {"sessionId": "b1", "created": False}
    assert out["target"]["ref"] == "shr_q3" and out["target"]["version"] == 2
    assert out["open"] is True


def test_the_requested_version_never_mutates_the_cached_subject():
    out = _node(
        """
finderRows = [BOUND];
_sessionsCache = [BOUND];
await _adoptOrCreateBoundArtifactChat('shr_q3', { version: 2 });
await tick(); await tick();
console.log(JSON.stringify({ cached: SUBJECT.version, target: _artifactDock.target() }));
"""
    )
    assert out["cached"] == 3
    assert out["target"]["version"] == 2


@pytest.mark.parametrize("v", [None, 0, -1, 1.5, "2"])
def test_no_or_a_bad_version_docks_the_subjects_own_version(v):
    out = _node(
        f"""
finderRows = [BOUND];
_sessionsCache = [BOUND];
await _adoptOrCreateBoundArtifactChat('shr_q3', {{ version: {json.dumps(v)} }});
console.log(JSON.stringify({{ target: _artifactDock.target() }}));
"""
    )
    assert out["target"]["version"] == 3


def test_the_deep_link_reads_the_version_and_routes_a_fold_to_a_fresh_conversation():
    js = _chat()
    link = js[js.index("const _artifactAsk = _takeArtifactAskFromUrl();") :]
    link = link[: link.index("// Chat-driven onboarding")]
    assert "const _artifactVersion = _artifactId ? _takeArtifactVersionFromUrl() : null;" in js
    assert (
        "_adoptOrCreateBoundArtifactChat(_artifactId, { fresh: !!_foldCommentId, version: _artifactVersion })" in link
    )
    assert "if (sessionId && (created || _foldCommentId)) _prefillArtifactStarter(" in link


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("?artifact=a&ask=1&v=2", 2),
        ("?artifact=a&v=0", None),
        ("?artifact=a&v=2x", None),
        ("?artifact=a", None),
        ("?artifact=a&v=2147483647", 2147483647),
        ("?artifact=a&v=2147483648", None),
        ("?artifact=a&v=12345678901", None),
    ],
)
def test_the_version_is_read_as_a_positive_integer_and_stripped(query, expected):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    fn = _function("_takeArtifactVersionFromUrl")
    script = (
        "global.window = global;\n"
        + "const ARTIFACT_VERSION_MAX = 2147483647;\n"
        + f"window.location = {{ href: 'https://agnes.example.com/chat{query}' }};\n"
        + "let replaced = null;\n"
        + "window.history = { replaceState: (a, b, u) => { replaced = u; } };\n"
        + fn
        + "\nconst v = _takeArtifactVersionFromUrl();\n"
        + "console.log(JSON.stringify({ v, replaced }));\n"
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got["v"] == expected
    if "v=" in query:
        assert "v=" not in got["replaced"]
    else:
        assert got["replaced"] is None


def test_new_conversation_is_offered_only_in_a_bound_conversation_and_starts_a_bound_one():
    out = _node(
        """
const seen = {};
for (const [name, row] of [['bound', BOUND], ['unbound', UNBOUND], ['companion', COMPANION]]) {
  _sessionsCache = [row]; currentChatId = row.id;
  _syncArtifactDock(row.subject);
  seen[name] = $('chat-subject-new').hidden;
}
_sessionsCache = [BOUND]; currentChatId = 'b1';
_syncArtifactDock(SUBJECT);
$('chat-subject-new').listeners.click[0]();
await tick();
_sessionsCache = []; currentChatId = null;
_syncArtifactDock(null);
seen.none = $('chat-subject-new').hidden;
console.log(JSON.stringify({ seen, created: calls.filter((c) => c[0] === 'newChat') }));
"""
    )
    assert out["seen"] == {"bound": False, "unbound": True, "companion": True, "none": True}
    assert out["created"] == [["newChat", None, "shr_q3", {"ask": True}]]


def test_the_requested_version_is_not_docked_into_a_conversation_the_reader_moved_to():
    out = _node(
        """
_sessionsCache = [BOUND];
currentChatId = 'b1';
await _adoptOrCreateBoundArtifactChat('shr_q3', { fresh: true, version: 2 });
console.log(JSON.stringify({ target: _artifactDock.target() }));
"""
    )
    assert out["target"] is None


def test_a_legacy_companion_offers_continue_in_a_new_chat():
    out = _node(
        """
const seen = {};
for (const [name, row] of [['companion', COMPANION], ['bound', BOUND], ['unbound', UNBOUND]]) {
  _sessionsCache = [row]; currentChatId = row.id;
  _syncArtifactDock(row.subject);
  seen[name] = $('chat-subject-legacy').hidden;
}
_sessionsCache = [COMPANION]; currentChatId = 'k1';
_syncArtifactDock(SUBJECT);
api = async function (url, init) { calls.push(['api', url, init && init.method]); return { id: 'copy-1', url: '/chat?session=copy-1', messages_copied: 4 }; };
$('chat-subject-legacy').listeners.click[0]();
await tick(); await tick();
console.log(JSON.stringify({ seen, calls, href: window.location.href || null }));
"""
    )
    assert out["seen"] == {"companion": False, "bound": True, "unbound": True}
    assert ["api", "/api/chat/sessions/k1/open-in-full-chat", "POST"] in out["calls"]
    assert out["href"] == "/chat?session=copy-1"


def test_a_failed_copy_of_a_legacy_companion_is_said_and_never_navigates():
    out = _node(
        """
_sessionsCache = [COMPANION]; currentChatId = 'k1';
_syncArtifactDock(SUBJECT);
api = async function () { const e = new Error('companion_busy'); e.status = 409; e.code = 'companion_busy'; throw e; };
$('chat-subject-legacy').listeners.click[0]();
await tick(); await tick();
console.log(JSON.stringify({ toasts, href: window.location.href || null }));
"""
    )
    assert out["href"] is None
    assert out["toasts"] and out["toasts"][0][1] == "error"


def test_the_version_bound_is_the_servers():
    from app.web.router import ARTIFACT_VERSION_MAX

    assert f"const ARTIFACT_VERSION_MAX = {ARTIFACT_VERSION_MAX};" in _chat()


def test_a_busy_companion_copy_says_an_answer_is_still_being_written():
    out = _node(
        """
_sessionsCache = [COMPANION]; currentChatId = 'k1';
_syncArtifactDock(SUBJECT);
api = async function () { const e = new Error('409 Conflict'); e.status = 409; e.code = ''; e.detail = { error: 'companion_busy' }; throw e; };
$('chat-subject-legacy').listeners.click[0]();
await tick(); await tick();
console.log(JSON.stringify({ toasts, disabled: !!$('chat-subject-legacy').disabled }));
"""
    )
    assert out["toasts"] == [["An answer is still being written. Try again once it has finished.", "error"]]
    assert out["disabled"] is False


def test_a_second_click_while_the_copy_is_in_flight_sends_nothing():
    out = _node(
        """
_sessionsCache = [COMPANION]; currentChatId = 'k1';
_syncArtifactDock(SUBJECT);
let release;
let posts = 0;
api = function () { posts += 1; return new Promise((r) => { release = r; }); };
const btn = $('chat-subject-legacy');
btn.listeners.click[0]();
const during = !!btn.disabled;
btn.listeners.click[0]();
release({ id: 'copy-1', url: '/chat?session=copy-1' });
await tick(); await tick();
console.log(JSON.stringify({ posts, during, href: window.location.href || null }));
"""
    )
    assert out == {"posts": 1, "during": True, "href": "/chat?session=copy-1"}


def test_a_legacy_companion_keeps_its_action_when_its_subject_did_not_resolve():
    out = _node(
        """
const row = Object.assign({}, COMPANION, { subject: null });
_sessionsCache = [row]; currentChatId = 'k1';
_syncSubjectLineStub(null);
const shown = { button: !$('chat-subject-legacy').hidden, line: !$('chat-legacy-companion').hidden };
_sessionsCache = [BOUND]; currentChatId = 'b1';
_syncArtifactDock(SUBJECT);
console.log(JSON.stringify({ shown, boundLine: $('chat-legacy-companion').hidden, boundButton: $('chat-subject-legacy').hidden }));
""",
        extra="function _syncSubjectLineStub(subject) { _syncArtifactDock(subject); }",
    )
    assert out == {"shown": {"button": True, "line": True}, "boundLine": True, "boundButton": True}


def test_new_conversation_starts_once_while_a_create_is_in_flight():
    out = _node(
        """
let release;
newChat = (slug, ref, opts) => { calls.push(['newChat', slug, ref, opts || null]); return new Promise((r) => { release = r; }); };
_sessionsCache = [BOUND]; currentChatId = 'b1';
_syncArtifactDock(SUBJECT);
const btn = $('chat-subject-new');
btn.listeners.click[0]();
const disabledDuring = btn.disabled === true;
btn.listeners.click[0]();
await tick();
release('new-1'); await tick(); await tick();
const enabledAfter = btn.disabled === false;
newChat = () => { calls.push(['newChat-fail']); return Promise.reject(Object.assign(new Error('x'), { status: 429 })); };
btn.listeners.click[0]();
await tick(); await tick();
console.log(JSON.stringify({ disabledDuring, enabledAfter, enabledAfterFailure: btn.disabled === false,
  created: calls.filter((c) => c[0].startsWith('newChat')).length, toasts }));
"""
    )
    assert out["disabledDuring"] is True and out["enabledAfter"] is True and out["enabledAfterFailure"] is True
    assert out["created"] == 2
    assert out["toasts"] == [["could not start", "error"]]


def test_a_missing_subject_on_refresh_keeps_the_dock_and_its_selection_for_the_same_bound_chat():
    out = _node(
        """
_sessionsCache = [BOUND]; currentChatId = 'b1';
_syncArtifactDock(SUBJECT); await tick();
_artifactDock.handleMessage({ source: $('chat-artifact-dock-frame').contentWindow, origin: 'null', data: { type: 'ask-select', exact: 'grew 12 %' } });
_syncArtifactDock(null); await tick();
const kept = { open: !$('chat-artifact-dock').hidden, staged: !!_artifactDock.staged(), mints: mints.length };
_sessionsCache = [UNBOUND]; currentChatId = 'u1';
_syncArtifactDock(null); await tick();
console.log(JSON.stringify({ kept, closedOnSwitch: $('chat-artifact-dock').hidden, stagedAfterSwitch: _artifactDock.staged() }));
"""
    )
    assert out["kept"] == {"open": True, "staged": True, "mints": 1}
    assert out["closedOnSwitch"] is True and out["stagedAfterSwitch"] is None


def test_show_beside_chat_reopens_the_docked_version_not_the_head():
    src = _chat()
    start = src.index("reopen.addEventListener(\"click\"")
    handler = src[start : src.index("});", start)]
    assert "_showBesideChat(_dockedSubject(meta.subject))" in handler


def test_a_requested_version_is_docked_only_in_the_chat_it_was_requested_for():
    out = _node(
        """
_pendingDockVersion = { chatId: 'b1', version: 2 };
currentChatId = 'o1';
const other = _takePendingDockVersion();
currentChatId = 'b1';
const own = _takePendingDockVersion();
const again = _takePendingDockVersion();
console.log(JSON.stringify({ other, own, again }));
"""
    )
    assert out == {"other": None, "own": 2, "again": None}
