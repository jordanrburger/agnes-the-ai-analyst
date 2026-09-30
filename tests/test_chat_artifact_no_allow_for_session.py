"""An approval card in a conversation about an artifact offers no "Allow
for session" (#2983): the server honours that decision as a one-off allow
there (``ChatManager.deliver_approval_decision``), so the button would
promise something that does not happen.

Static-source guards in the style of tests/test_chat_artifact_subject_line.py —
there is no headless browser in CI. The server half is
tests/test_chat_artifact_bound_discuss.py.
"""

from __future__ import annotations

from pathlib import Path

CHAT_JS = Path("app/web/static/js/chat.js")


def _chat() -> str:
    return CHAT_JS.read_text(encoding="utf-8")


def _slice(src: str, start: str, end: str) -> str:
    i = src.index(start)
    return src[i : src.index(end, i)]


def test_the_allow_for_session_button_is_skipped_for_an_artifact_conversation():
    src = _chat()
    i = src.index('mkBtn("Allow for session", "allow_session", "is-allow")')
    guard = src[src.rindex("\n", 0, src.rindex("\n", 0, i)) : i]
    # The frame's own flag first — always present, however the session was
    # opened (a deep-linked companion has no listing row) — the row second.
    assert "if (frame.allow_session !== false && !_isArtifactConversation())" in guard


def test_an_artifact_conversation_is_read_from_the_session_row():
    """The row projects ``artifact_chat`` for both artifact profiles
    (``artifact-discuss``, ``artifact-companion``) and nothing else."""
    body = _slice(_chat(), "function _isArtifactConversation(", "\n}\n")
    assert "_sessionsCache.find(" in body and "currentChatId" in body
    assert ".artifact_chat" in body


def test_a_created_session_keeps_its_artifact_chat_in_the_cache():
    body = _slice(_chat(), "async function newChat(", "\n}\n")
    assert "artifact_chat: created.artifact_chat || null" in body
