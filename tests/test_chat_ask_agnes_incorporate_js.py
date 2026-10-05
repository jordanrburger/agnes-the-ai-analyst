from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.test_chat_artifact_dock_wiring_js import CHAT, _node

def _function(name: str) -> str:
    js = CHAT.read_text()
    start = js.index(f"function {name}(")
    if js[max(0, start - 6) : start] == "async ":
        start -= 6
    end = js.index("\n}\n", start) + 3
    return js[start:end]


_PREFILL_FUNCTIONS = (
    "_sessionCarriesSuggestedQuestions",
    "_artifactStarterChipsShown",
    "_prefillArtifactStarter",
    "_startFreshBoundArtifactChat",
)

_PREFILL_HARNESS = r"""
global.window = global;
const ARTIFACT_STARTER_PROMPT = 'Summarize this artifact and its key numbers.';
let _starterPrefillGen = null;
let _composerInputGen = 0;
let _sessionHasTurns = false;
let _turnInFlight = false;
let currentChatId = 'c1';
let _sessionsCache = [];
let chipsShown = false;
const notes = [];
const ta = { value: '', focused: false, focus() { this.focused = true; } };
const els = { 'chat-input': ta, 'chat-artifact-questions': { get hidden() { return !chipsShown; } } };
const $ = (id) => els[id] || null;
function _setComposerText(el, v) { el.value = v; }
function autosizeComposer() {}
function _setFoldCommentNote(chat, label, text) { notes.push({ chat, label, text }); }
let fold = null;
async function loadFoldCommentPrefill() { return fold; }
let created = null;
async function newChat(a, ref, opts) { created = { ref, opts }; return 'c1'; }
const tick = () => new Promise((r) => setTimeout(r, 0));
"""


def _run(body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        _PREFILL_HARNESS
        + "\n".join(_function(name) for name in _PREFILL_FUNCTIONS)
        + "\n(async () => {\n"
        + body
        + "\n})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });\n"
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_a_readable_comment_request_wins_over_the_generic_starter():
    out = _run(
        """
fold = { text: 'Incorporate comment pct_1 into a new version', label: 'Fix the axis' };
_sessionsCache = [{ id: 'c1', subject: { kind: 'artifact', suggested_questions: [] } }];
_prefillArtifactStarter('shr_1', 'pct_1', 'c1', 0);
await tick();
console.log(JSON.stringify({ value: ta.value, notes }));
"""
    )
    assert out["value"].startswith("Incorporate comment pct_1")
    assert out["notes"][0]["label"] == "Fix the axis"


def test_a_readable_comment_request_wins_even_with_suggested_question_chips():
    out = _run(
        """
fold = { text: 'Incorporate comment pct_1 into a new version', label: 'x' };
_sessionsCache = [{ id: 'c1', subject: { kind: 'artifact', suggested_questions: ['a', 'b', 'c'] } }];
chipsShown = true;
_prefillArtifactStarter('shr_1', 'pct_1', 'c1', 0);
await tick();
console.log(JSON.stringify({ value: ta.value }));
"""
    )
    assert out["value"].startswith("Incorporate comment pct_1")


def test_an_unreadable_comment_with_chips_leaves_the_composer_empty():
    out = _run(
        """
fold = null;
_sessionsCache = [{ id: 'c1', subject: { kind: 'artifact', suggested_questions: ['a', 'b', 'c'] } }];
_prefillArtifactStarter('shr_1', 'NEEXISTUJE', 'c1', 0);
await tick();
console.log(JSON.stringify({ value: ta.value }));
"""
    )
    assert out["value"] == ""


def test_an_unreadable_comment_without_chips_falls_back_to_the_starter():
    out = _run(
        """
fold = null;
_sessionsCache = [{ id: 'c1', subject: { kind: 'artifact', suggested_questions: [] } }];
_prefillArtifactStarter('shr_1', 'NEEXISTUJE', 'c1', 0);
await tick();
console.log(JSON.stringify({ value: ta.value }));
"""
    )
    assert out["value"] == "Summarize this artifact and its key numbers."


def test_a_comment_request_is_not_written_over_text_typed_meanwhile():
    out = _run(
        """
fold = { text: 'Incorporate comment pct_1', label: 'x' };
_sessionsCache = [{ id: 'c1', subject: { kind: 'artifact', suggested_questions: [] } }];
_prefillArtifactStarter('shr_1', 'pct_1', 'c1', 0);
ta.value = 'my own question';
_composerInputGen += 1;
await tick();
console.log(JSON.stringify({ value: ta.value }));
"""
    )
    assert out["value"] == "my own question"


def test_new_conversation_without_suggested_questions_prefills_the_starter():
    out = _run(
        """
_sessionsCache = [{ id: 'c1', subject: { kind: 'artifact', suggested_questions: [] } }];
await _startFreshBoundArtifactChat('shr_1');
console.log(JSON.stringify({ value: ta.value, created }));
"""
    )
    assert out["value"] == "Summarize this artifact and its key numbers."
    assert out["created"] == {"ref": "shr_1", "opts": {"ask": True}}


def test_new_conversation_with_suggested_questions_leaves_the_composer_empty():
    out = _run(
        """
_sessionsCache = [{ id: 'c1', subject: { kind: 'artifact', suggested_questions: ['a'] } }];
await _startFreshBoundArtifactChat('shr_1');
console.log(JSON.stringify({ value: ta.value }));
"""
    )
    assert out["value"] == ""


_ADOPT_EXTRA = (
    "const subjectLines = [];\n"
    "function _syncSubjectLine(subject) { subjectLines.push(subject.version); _syncArtifactDock(subject); }\n"
    + _function("_adoptPublishedVersion")
)

_PUBLISHED = (
    "[{ artifact_id: 'art_q3', share_id: 'shr_q3', title: 'Q3 revenue', url: 'https://reader.example.com/p/shr_q3',"
    " version: 4, roles: ['new version'], new_version: 4, head_version: 4 }]"
)


def test_a_publish_of_the_bound_artifact_moves_the_subject_line_and_the_dock_to_the_new_head():
    out = _node(
        f"""
_sessionsCache = [BOUND]; currentChatId = 'b1';
_syncArtifactDock(SUBJECT); await tick();
_adoptPublishedVersion({_PUBLISHED}); await tick(); await tick(); await tick();
console.log(JSON.stringify({{ lines: subjectLines, version: BOUND.subject.version, src: $('chat-artifact-dock-frame').getAttribute('src'), minted: mints.map((m) => m.body.versions) }}));
""",
        _ADOPT_EXTRA,
    )
    assert out["lines"] == [4]
    assert out["version"] == 4
    assert out["minted"][-1] == [4]


def test_a_publish_leaves_a_deliberately_pinned_older_version_docked():
    out = _node(
        f"""
_sessionsCache = [BOUND]; currentChatId = 'b1';
_dockedVersion = {{ chatId: 'b1', version: 2 }};
_syncArtifactDock(SUBJECT); await tick();
const before = mints.length;
_adoptPublishedVersion({_PUBLISHED}); await tick(); await tick(); await tick();
console.log(JSON.stringify({{ version: BOUND.subject.version, remints: mints.length - before }}));
""",
        _ADOPT_EXTRA,
    )
    assert out["version"] == 4
    assert out["remints"] == 0


def test_a_publish_of_another_artifact_changes_nothing():
    out = _node(
        """
_sessionsCache = [BOUND]; currentChatId = 'b1';
_syncArtifactDock(SUBJECT); await tick();
_adoptPublishedVersion([{ artifact_id: 'other', share_id: 'shr_other', roles: ['new version'], new_version: 9 }]);
console.log(JSON.stringify({ lines: subjectLines, version: BOUND.subject.version }));
""",
        _ADOPT_EXTRA,
    )
    assert out["lines"] == []
    assert out["version"] == 3


def test_a_publish_that_leaves_the_head_pinned_does_not_move_the_subject():
    out = _node(
        """
_sessionsCache = [BOUND]; currentChatId = 'b1';
_syncArtifactDock(SUBJECT); await tick();
_adoptPublishedVersion([{ artifact_id: 'art_q3', share_id: 'shr_q3', roles: ['new version'], version: 3, new_version: 4, head_version: 3 }]);
console.log(JSON.stringify({ lines: subjectLines, version: BOUND.subject.version }));
""",
        _ADOPT_EXTRA,
    )
    assert out["lines"] == []
    assert out["version"] == 3
