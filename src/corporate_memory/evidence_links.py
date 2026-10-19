from __future__ import annotations

from collections.abc import Callable, Collection
from typing import Any
from urllib.parse import quote

CHAT_SOURCE = "chat"


def _is_linkable_chat(row: dict[str, Any]) -> bool:
    return row.get("source") == CHAT_SOURCE and bool(row.get("thread_id")) and not row.get("withdrawn_at")


def chat_thread_ids(rows: Collection[dict[str, Any]]) -> list[str]:
    return sorted({str(row["thread_id"]) for row in rows if _is_linkable_chat(row)})


def existing_chat_ids(thread_ids: Collection[str], exists: Callable[[str], bool]) -> frozenset[str]:
    return frozenset(thread_id for thread_id in thread_ids if exists(thread_id))


def owner_url(chat_id: str) -> str:
    return f"/chat?session={quote(chat_id, safe='')}"


def admin_transcript_url(owner_id: str, chat_id: str) -> str:
    return f"/admin/sessions/{quote(owner_id, safe='')}/{quote(f'chat-{chat_id}.jsonl', safe='')}"


def conversation_url(
    row: dict[str, Any],
    *,
    viewer_id: str,
    viewer_is_admin: bool,
    existing_chats: Collection[str],
) -> str | None:
    if not _is_linkable_chat(row) or str(row["thread_id"]) not in existing_chats:
        return None
    chat_id = str(row["thread_id"])
    owner_id = row.get("user_id")
    if not owner_id:
        return None
    if str(owner_id) == viewer_id:
        return owner_url(chat_id)
    if viewer_is_admin:
        return admin_transcript_url(str(owner_id), chat_id)
    return None
