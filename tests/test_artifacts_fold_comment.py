""" "Incorporate into a new version" — an open comment, handed to the Discuss chat.

On the artifact detail page each OPEN comment offers an Editor one more
action: open the full "Discuss in Agnes" conversation about this artifact
with a PRE-FILLED, never sent, request to fold exactly that comment into a
new version and mark it addressed there. Nothing new is written by the
page: the agent's version submit and status change still go through the
existing approval cards.

What is pinned here:

- the template stamps the door (`data-fold-url`) only for an Editor who may
  start a chat, on an artifact that can still take a version (not final,
  not trashed);
- the comments panel renders the button only on an open comment, same tab,
  carrying nothing but the comment ID;
- the chat page builds the sentence itself, from a fixed template and the
  comment it fetches as the current user — no free text rides in the URL, so
  a crafted link cannot plant a message; an unknown or unreadable comment
  simply yields no fold prefill and no error;
- the discuss persona knows the flow.

The JS halves run under node from the shipped files (sliced or imported,
never copied), in the style of tests/test_chat_starter_click.py.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_artifacts_web import (  # noqa: F401 — pytest fixtures
    _make_pub,
    fake_comments_repo,
    fake_config,
    fake_repo,
    fake_service,
    owner_headers,
    viewer_headers,
    web_client,
)

REPO = Path(__file__).resolve().parents[1]
CHAT_JS = REPO / "app/web/static/js/chat.js"
FOLD_JS = REPO / "app/web/static/js/chat_fold_comment.js"


def _node(script: str) -> str:
    node = shutil.which("node")
    if not node:  # pragma: no cover - environment dependent
        pytest.skip("node is not available")
    out = subprocess.run(
        [node, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert out.returncode == 0, out.stderr
    return out.stdout


def _code_only(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return re.sub(r"^\s*//.*$", "", text, flags=re.MULTILINE)


# ── the template: who gets the door ─────────────────────────────────────────


def _comments_root(text: str) -> str:
    return text.split('id="pd-comments"', 1)[1].split(">", 1)[0]


@pytest.fixture
def may_chat(monkeypatch):
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: True)


def test_a_reader_gets_no_fold_door(web_client, viewer_headers, fake_service, may_chat):  # noqa: F811
    pub = _make_pub(fake_service, "Fold doc")
    text = web_client.get(f"/_legacy/artifacts/{pub['id']}", headers=viewer_headers).text
    assert "data-fold-url" not in _comments_root(text)


def test_no_door_without_a_chat_to_open(web_client, owner_headers, fake_service, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: False)
    pub = _make_pub(fake_service, "Fold doc")
    text = web_client.get(f"/_legacy/artifacts/{pub['id']}", headers=owner_headers).text
    assert "data-fold-url" not in _comments_root(text)


@pytest.mark.parametrize("status", ["final", "trashed"])
def test_no_door_on_final_or_trashed(web_client, owner_headers, fake_service, may_chat, status):  # noqa: F811
    pub = _make_pub(fake_service, "Fold doc")
    fake_service.repo.update_settings(pub["id"], status=status)
    text = web_client.get(f"/_legacy/artifacts/{pub['id']}", headers=owner_headers).text
    assert "data-fold-url" not in _comments_root(text)


# ── the comments panel: which rows get the button ───────────────────────────


# ── the chat page: the sentence is built here, from the comment ID only ─────


def _fold_module(script_body: str, fetch_calls: list[dict]) -> dict:
    """Import the shipped module and run `script_body` against it with a
    scripted fetch: `fetch_calls` is what each call, in order, answers."""
    script = "\n".join(
        [
            f"import * as m from {json.dumps(FOLD_JS.resolve().as_uri())};",
            f"const answers = {json.dumps(fetch_calls)};",
            "const urls = [];",
            "const fetchImpl = async (url, opts) => {",
            "  urls.push([url, (opts || {}).credentials || null]);",
            "  const a = answers.shift();",
            "  if (!a) throw new Error('unexpected fetch ' + url);",
            "  if (a.throw) throw new Error('network');",
            "  return { ok: a.ok, status: a.status || (a.ok ? 200 : 500), json: async () => a.body };",
            "};",
            script_body,
            "console.log(JSON.stringify({ result, urls }));",
        ]
    )
    return json.loads(_node(script))
















def _prefill_source() -> str:
    js = CHAT_JS.read_text(encoding="utf-8")
    fn = js[js.index("function _prefillArtifactStarter(") :]
    return fn[: fn.index("\n}\n") + 2]




def _run_prefill(
    *,
    switch_session: bool,
    fold: dict | None,
    typed: str | None = None,
    input_events: int = 0,
    current_at_call: str = "s1",
    has_turns: bool = False,
    in_flight: bool = False,
    gen_before_call: int = 0,
    gen_at_start: int = 0,
    turn_during_fetch: bool = False,
) -> dict:
    """Run the shipped `_prefillArtifactStarter` under node, asked for session
    `s1` (the id `newChat` created) while `current_at_call` is open: the
    comment fetch resolves only after `switch_session` / `typed` /
    `input_events` (textarea `input` events, as the listener counts them)
    have (or have not) happened, and the script reports what the composer
    holds and which session the note was pinned to."""
    script = "\n".join(
        [
            f"let currentChatId = {json.dumps(current_at_call)};",
            "const ta = { value: '', focus() {} };",
            "const $ = (id) => (id === 'chat-input' ? ta : null);",
            "const ARTIFACT_STARTER_PROMPT = 'Summarize this artifact and its key numbers.';",
            "function _setComposerText(el, v) { el.value = v; }",
            "function autosizeComposer() {}",
            f"let _composerInputGen = {int(gen_before_call)};",
            f"let _sessionHasTurns = {json.dumps(has_turns)};",
            f"let _turnInFlight = {json.dumps(in_flight)};",
            "let _starterPrefillGen = null;",
            "function _artifactStarterChipsShown() { return false; }",
            "function _composerFocusRaisesKeyboard() { return false; }",
            "function _sessionCarriesSuggestedQuestions() { return false; }",
            "let notes = [];",
            "function _setFoldCommentNote(chatId, label) { notes.push([chatId, label]); }",
            "let release;",
            "const gate = new Promise((r) => { release = r; });",
            f"function loadFoldCommentPrefill() {{ return gate.then(() => ({json.dumps(fold)})); }}",
            _prefill_source(),
            f"_prefillArtifactStarter('shr_1', 'pct_1', 's1', {int(gen_at_start)});",
            "const afterStarter = ta.value;",
            f"if ({json.dumps(switch_session)}) currentChatId = 's2';",
            f"if ({json.dumps(turn_during_fetch)}) {{ _turnInFlight = true; _sessionHasTurns = true; }}",
            f"if ({json.dumps(typed)} !== null) ta.value = {json.dumps(typed)};",
            f"_composerInputGen += {int(input_events)};",
            "release();",
            "await gate; await new Promise((r) => setTimeout(r, 0));",
            "console.log(JSON.stringify({ afterStarter, composer: ta.value, notes }));",
        ]
    )
    return json.loads(_node(script))
















# ── the persona knows the flow ──────────────────────────────────────────────


def test_the_discuss_persona_knows_which_source_it_is_editing():
    """`artifact_read(representation="source")` returns `source_html` for an
    HTML artifact, but for an HTML artifact published WITH a Markdown
    companion it returns the companion (`source_markdown`) — republishing
    that as Markdown would drop the page's layout and scripts. The persona
    reads the `representation` it got and the version's `source_type`, and
    stops to ask rather than silently downgrading the document."""
    from app.chat.profiles import get_profile

    p = get_profile("artifact-discuss")
    for text in (p.claude_md, p.skill_body):
        assert "source_html" in text and "source_markdown" in text
        assert "source_type" in text
        assert "html=" in text and "markdown=" in text
        assert "layout" in text


def test_the_discuss_persona_pages_the_source_and_carries_the_version_forward():
    from app.chat.profiles import get_profile

    p = get_profile("artifact-discuss")
    for text in (p.claude_md, p.skill_body):
        fold = text[text.index("Incorporat") :]
        # Paging, and a refusal when the whole source cannot be assembled.
        assert "next_offset" in fold and "truncated" in fold
        assert "complete" in fold and "refuse" in fold
        # Carry-forward, with the tool that exposes each piece; `queries` is
        # omitted, never rebuilt (see the next test).
        assert "queries" in fold and "carried forward" in fold
        assert "OMIT `design_system`" in fold or "Do NOT send `design_system`" in fold
        assert "head_summary" in fold and "keywords" in fold
        assert "artifact_update" in fold


def test_the_persona_publishes_the_fold_with_require_head_and_never_retries_blindly():
    """Another Editor may publish while the agent edits or waits for the
    approval card; `submit_version` accepts any existing base, so the fold
    would publish stale content over their change. The fold publishes with
    `require_head=True` — a base that is no longer the latest is refused
    (`409 base_not_head`, naming the head) — and on that refusal the persona
    re-reads the new head and re-applies the comment, never re-sending the
    same call."""
    from app.chat.profiles import get_profile

    p = get_profile("artifact-discuss")
    for text in (p.claude_md, p.skill_body):
        fold = text[text.index("Incorporat") :]
        assert "require_head=True" in fold
        assert "base_not_head" in fold
        assert "re-read" in fold or "reread" in fold
        assert "never" in fold and ("retry" in fold or "re-send" in fold or "resend" in fold)


def test_the_persona_pins_the_version_while_paging_the_source():
    """`artifact_read` without `version` reads the CURRENT head on every
    call; a head that moves mid-paging (a colleague publishes) would splice
    two versions' pages together. The tool takes `version`, so the persona
    pins every page after the first to the version the first page came
    back with — which is also the `base_version` it publishes against."""
    from app.chat.profiles import get_profile

    p = get_profile("artifact-discuss")
    for text in (p.claude_md, p.skill_body):
        fold = text[text.index("Incorporat") :]
        assert "version=<base_version>" in fold
        assert "every following page" in fold or "each following page" in fold


def test_the_persona_never_rebuilds_the_bundle_from_what_it_can_see():
    """`artifact_data` shows nothing while `data_mode` is `none`, so a bundle
    rebuilt from it would erase queries the agent cannot see. The server
    carries the base version's bundle forward when `queries` is omitted;
    the persona says so and tells the agent to omit it — and never to send
    `[]`, which is the explicit removal."""
    from app.chat.profiles import get_profile

    p = get_profile("artifact-discuss")
    for text in (p.claude_md, p.skill_body):
        assert "rebuild the bundle" not in text and "rebuild from `artifact_data`" not in text
        assert "rebuild the live-data" not in text
        assert "omit" in text.lower() and "queries" in text
        assert "carried forward" in text or "carries it forward" in text
        assert "queries=[]" in text or "`[]`" in text
        assert "queries=…" not in text


def test_the_persona_knows_a_pinned_head_keeps_the_link_on_the_old_version():
    """Publishing does not move a PINNED head: the stable link keeps serving
    the pinned version while the comment is marked addressed in a version
    nobody sees. The persona checks `head_mode` before publishing, says so
    plainly in its confirmation, and offers the pin move (`artifact_pin_head`,
    an approval card) only if the person asks for it."""
    from app.chat.profiles import get_profile

    p = get_profile("artifact-discuss")
    for text in (p.claude_md, p.skill_body):
        assert "head_mode" in text and "pinned" in text
        assert "artifact_pin_head" in text
        assert "still shows" in text or "still serves" in text
        assert "ask" in text.lower()
        # Never moved on the agent's own initiative.
        assert "do not move" in text.lower() or "never move" in text.lower() or "only if" in text.lower()


def test_the_generic_publish_guidance_has_the_same_carry_forward():
    """The gap is not specific to folding a comment: every "publish a new
    version" bullet in the persona must say a version is a complete
    publication."""
    from app.chat.profiles import get_profile

    p = get_profile("artifact-discuss")
    contribute = p.claude_md[p.claude_md.index("- To contribute") : p.claude_md.index("- Never change")]
    editor = p.skill_body[p.skill_body.index("- Editor:") : p.skill_body.index("- Reader:")]
    for text in (contribute, editor):
        assert "queries" in text and "design_system" in text and "summary" in text
        assert "artifact_get" in text
        # Queries are carried forward by the server when omitted — even while
        # `artifact_data` shows none — never rebuilt from what the agent sees.
        assert "carried forward" in text and "artifact_data" in text


REQUEST_TEXT = "Incorporate comment pct_1 into a new version of this document."


def _note_harness(steps: str) -> dict:
    """The shipped note functions + prefill under node, with a fake subject
    span; `steps` runs after the fold request has landed."""
    js = CHAT_JS.read_text(encoding="utf-8")

    def fn(name: str) -> str:
        src = js[js.index(f"function {name}(") :]
        return src[: src.index("\n}\n") + 2]

    script = "\n".join(
        [
            "let currentChatId = 's1';",
            "const ta = { value: '', focus() {} };",
            "const span = { textContent: '' };",
            "const $ = (id) => (id === 'chat-input' ? ta : id === 'chat-subject-comment' ? span : null);",
            "const ARTIFACT_STARTER_PROMPT = 'Summarize this artifact and its key numbers.';",
            "const SUBJECT_TITLE_MAX = 120;",
            "let _composerSeed = null;",
            "function autosizeComposer() {}",
            "let _foldCommentNote = null;",
            "let _composerInputGen = 0;",
            "let _sessionHasTurns = false;",
            "let _turnInFlight = false;",
            "let _starterPrefillGen = null;",
            "function _artifactStarterChipsShown() { return false; }",
            "function _composerFocusRaisesKeyboard() { return false; }",
            "function _sessionCarriesSuggestedQuestions() { return false; }",
            "let _composerHeld = false;",
            f"const REQUEST = {json.dumps(REQUEST_TEXT)};",
            "function loadFoldCommentPrefill() { return Promise.resolve({ text: REQUEST, label: 'Round 1' }); }",
            fn("_setComposerText"),
            fn("_setFoldCommentNote"),
            fn("_syncFoldCommentNote"),
            fn("_prefillArtifactStarter"),
            fn("fillComposer"),
            "_prefillArtifactStarter('shr_1', 'pct_1', 's1', 0);",
            "await new Promise((r) => setTimeout(r, 0));",
            "const landed = { composer: ta.value, note: span.textContent, pinned: !!_foldCommentNote };",
            steps,
            "console.log(JSON.stringify({ landed, composer: ta.value, note: span.textContent, pinned: !!_foldCommentNote }));",
        ]
    )
    return json.loads(_node(script))














# ── docs ────────────────────────────────────────────────────────────────────
