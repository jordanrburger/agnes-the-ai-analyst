"""The web chat shows which artifact a Discuss conversation is about.

Before this, ``/chat?artifact=<share_id>`` created an ``artifact-discuss``
session that looked exactly like the empty chat home — users thought nothing
had happened. Now a compact "Discussing: <title> (vN)" line sits above the
thread (and in the empty state), the composer is pre-filled — never sent —
with a starter question, and the same line comes back when the conversation
is reopened from the rail.

Static-source guards in the style of tests/test_chat_open_renders_once.py —
there is no headless browser in CI. The server half (the ``subject`` object on
``POST``/``GET /api/chat/sessions``) is tests/test_chat_session_subject.py.
"""

from __future__ import annotations

import re
from pathlib import Path

CHAT_JS = Path("app/web/static/js/chat.js")
CHAT_HTML = Path("app/web/templates/chat.html")
CHAT_CSS = Path("app/web/static/css/chat.css")


def _chat() -> str:
    return CHAT_JS.read_text(encoding="utf-8")


def _slice(src: str, start: str, end: str) -> str:
    i = src.index(start)
    return src[i : src.index(end, i)]


def _fn(name: str) -> str:
    return _slice(_chat(), f"function {name}(", "\n}\n")


def test_the_template_carries_a_hidden_subject_line():
    html = CHAT_HTML.read_text(encoding="utf-8")
    line = _slice(html, 'id="chat-subject"', "</p>")
    assert "hidden" in line
    assert 'id="chat-subject-link"' in line
    assert 'rel="noopener"' in line
    assert "Discussing:" in line


def test_the_title_is_rendered_as_text_only():
    """Untrusted author text: textContent, never innerHTML, and truncated."""
    body = _fn("_syncSubjectLine")
    assert "innerHTML" not in body
    assert "insertAdjacentHTML" not in body
    assert ".textContent = " in body
    assert "SUBJECT_TITLE_MAX" in body
    assert re.search(r"const SUBJECT_TITLE_MAX = 120;", _chat())


def test_the_link_accepts_only_an_http_url():
    body = _fn("_syncSubjectLine")
    assert "/^https?:\\/\\//" in body
    assert 'removeAttribute("href")' in body


def test_opening_and_resyncing_a_session_both_draw_the_line():
    open_body = _slice(_chat(), "async function openSession(", "\n}\n")
    assert "_syncSubjectLine(meta && meta.subject)" in open_body
    assert "_syncSubjectLine(meta.subject)" in _fn("_resyncOpenSessionMeta")


def test_a_created_session_keeps_its_subject_in_the_cache():
    """`openSession` reads the line from the cached row, so the row `newChat`
    seeds must carry what `POST /api/chat/sessions` returned."""
    body = _slice(_chat(), "async function newChat(", "\n}\n")
    assert "subject: created.subject || null" in body


def test_leaving_a_conversation_clears_the_line():
    src = _chat()
    for fn in ("_clearInaccessibleRestore",):
        assert "_syncSubjectLine(null)" in _fn(fn)
    delete_body = _slice(src, "async function archiveSession(", "\n}\n")
    assert "_syncSubjectLine(null)" in delete_body


def test_the_deep_link_prefills_but_never_sends():
    prefill = _fn("_prefillArtifactStarter")
    assert "Summarize this artifact and its key numbers." in _chat()
    assert "_setComposerText(" in prefill
    assert ".focus()" in prefill
    # A GET never auto-sends: no submit, no send call.
    assert "submit" not in prefill.lower()
    assert "submitUserMessage" not in prefill
    # A recovered draft is never overwritten.
    assert "value.trim()" in prefill

    deep_link = _slice(_chat(), "const _artifactId = _takeArtifactIdFromUrl();", "initChatOnboarding(")
    assert "_prefillArtifactStarter(" in deep_link
    # (Whether the Editor's suggested questions stand in for the starter is
    # decided inside `_prefillArtifactStarter` — issue #2983,
    # tests/test_suggested_questions_chips.py.)
    # Only once a session actually exists: `newChat` can swallow a failure.
    # (The two arguments are the `&comment=` fold request's — see
    # tests/test_artifacts_fold_comment.py; without one the starter is as before.)
    # Pinned to the id `newChat` resolves with — the session it created —
    # not to whatever conversation is current once its awaits settle.
    assert (
        "if (_artifactId && sessionId) _prefillArtifactStarter(_artifactId, _foldCommentId, sessionId, _composerGenAtStart);"
        in deep_link
    )


def test_css_uses_design_tokens_only():
    css = CHAT_CSS.read_text(encoding="utf-8")
    block = _slice(css, ".cloud-chat-subject {", "/* end cloud-chat-subject */")
    assert "var(--ds-" in block
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", block), "raw hex colour"
    assert "var(--primary)" not in block


def test_the_version_reads_as_a_dot_separated_suffix():
    body = _fn("_syncSubjectLine")
    assert "`\\u00b7 v${subject.version}`" in body
    assert "(v${" not in body


def test_an_artifact_bound_conversation_hides_the_agent_picker_and_names_no_agent():
    chat = _chat()
    assert "if (_boundDiscussMeta()) return false;" in _fn("_pendingPickChangesAgent")
    select = _fn("_syncAgentSelect")
    assert "_boundDiscussMeta()" in select and "wrap.hidden = true" in select
    identity = _fn("_syncAgentIdentity")
    assert "ARTIFACT_BOUND_AGENT_LABEL" in identity
    assert 'const ARTIFACT_BOUND_AGENT_LABEL = "About this artifact";' in chat
    assert "_syncAgentSelect();" in _fn("_syncSubjectLine")
