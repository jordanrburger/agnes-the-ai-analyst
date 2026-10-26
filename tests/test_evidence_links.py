from __future__ import annotations

from src.corporate_memory.evidence_links import ChatAccess, chat_thread_ids, chats_by_id, conversation_url

CHAT = {"source": "chat", "thread_id": "c1", "user_id": "guest"}
OWNED_BY_U1 = {"c1": ChatAccess(owner_email="u1@test.com", owner_id="u1", transcript_available=True)}


def _url(row, *, viewer="u2@test.com", admin=False, chats=OWNED_BY_U1):
    return conversation_url(row, viewer_email=viewer, viewer_reads_transcripts=admin, chats=chats)


def test_owner_gets_the_chat_and_admin_the_transcript_under_the_chat_owner():
    assert _url(CHAT, viewer="u1@test.com") == "/chat?session=c1"
    assert _url(CHAT, viewer="U1@test.com") is None
    assert _url(CHAT, admin=True) == "/admin/sessions/u1/chat-c1.jsonl"
    assert _url(CHAT, viewer="u1@test.com", admin=True) == "/chat?session=c1"


def test_a_credited_guest_is_not_the_owner_of_a_shared_chat():
    assert _url(CHAT, viewer="guest@test.com") is None


def test_anyone_else_gets_no_link():
    assert _url(CHAT) is None


def test_a_withdrawn_or_deleted_chat_has_no_link():
    assert _url({**CHAT, "withdrawn_at": "2026-10-01"}, admin=True) is None
    assert _url(CHAT, admin=True, chats={}) is None


def test_an_admin_gets_no_link_when_the_transcript_cannot_be_opened():
    gone = {"c1": ChatAccess(owner_email="u1@test.com", owner_id="u1", transcript_available=False)}
    assert _url(CHAT, admin=True, chats=gone) is None
    assert _url(CHAT, viewer="u1@test.com", chats=gone) == "/chat?session=c1"


def test_other_source_kinds_have_no_link():
    assert _url({**CHAT, "source": "analyst"}, admin=True) is None
    assert _url({**CHAT, "source": None}, admin=True) is None


def test_ids_are_escaped_into_the_path():
    chats = {"a/b?c": ChatAccess(owner_email="o@test.com", owner_id="u 1", transcript_available=True)}
    row = {**CHAT, "thread_id": "a/b?c"}
    assert _url(row, admin=True, chats=chats) == "/admin/sessions/u%201/chat-a%2Fb%3Fc.jsonl"


def test_only_live_chat_threads_are_looked_up():
    rows = [CHAT, {**CHAT, "thread_id": "c2", "withdrawn_at": "x"}, {**CHAT, "source": "analyst"}]
    assert chat_thread_ids(rows) == ["c1"]
    assert list(chats_by_id(["c1", "c9"], OWNED_BY_U1.get)) == ["c1"]
