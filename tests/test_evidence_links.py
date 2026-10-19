from __future__ import annotations

from src.corporate_memory.evidence_links import chat_thread_ids, conversation_url

CHAT = {"source": "chat", "thread_id": "c1", "user_id": "u1"}


def _url(row, *, viewer="u2", admin=False, existing=("c1",)):
    return conversation_url(row, viewer_id=viewer, viewer_is_admin=admin, existing_chats=existing)


def test_owner_gets_the_chat_and_admin_the_transcript():
    assert _url(CHAT, viewer="u1") == "/chat?session=c1"
    assert _url(CHAT, admin=True) == "/admin/sessions/u1/chat-c1.jsonl"
    assert _url(CHAT, viewer="u1", admin=True) == "/chat?session=c1"


def test_anyone_else_gets_no_link():
    assert _url(CHAT) is None


def test_a_withdrawn_deleted_or_ownerless_chat_has_no_link():
    assert _url({**CHAT, "withdrawn_at": "2026-10-01"}, admin=True) is None
    assert _url(CHAT, admin=True, existing=()) is None
    assert _url({**CHAT, "user_id": None}, admin=True) is None


def test_other_source_kinds_have_no_link():
    assert _url({**CHAT, "source": "analyst"}, admin=True) is None
    assert _url({**CHAT, "source": None}, admin=True) is None


def test_ids_are_escaped_into_the_path():
    row = {**CHAT, "thread_id": "a/b?c", "user_id": "u 1"}
    assert _url(row, admin=True, existing=("a/b?c",)) == "/admin/sessions/u%201/chat-a%2Fb%3Fc.jsonl"


def test_only_live_chat_threads_are_looked_up():
    rows = [CHAT, {**CHAT, "thread_id": "c2", "withdrawn_at": "x"}, {**CHAT, "source": "analyst"}]
    assert chat_thread_ids(rows) == ["c1"]
