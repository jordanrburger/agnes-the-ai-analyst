from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

CHAT_SOURCE = "chat"


@dataclass(frozen=True)
class ChatAccess:
    owner_email: str
    owner_id: str | None
    transcript_available: bool


def _is_linkable_chat(row: dict[str, Any]) -> bool:
    return row.get("source") == CHAT_SOURCE and bool(row.get("thread_id")) and not row.get("withdrawn_at")


def chat_thread_ids(rows: Collection[dict[str, Any]]) -> list[str]:
    return sorted({str(row["thread_id"]) for row in rows if _is_linkable_chat(row)})


def chats_by_id(thread_ids: Collection[str], lookup: Callable[[str], ChatAccess | None]) -> dict[str, ChatAccess]:
    found = {thread_id: lookup(thread_id) for thread_id in thread_ids}
    return {thread_id: access for thread_id, access in found.items() if access is not None}


def owner_url(chat_id: str) -> str:
    return f"/chat?session={quote(chat_id, safe='')}"


def admin_transcript_url(owner_id: str, chat_id: str) -> str:
    return f"/admin/sessions/{quote(owner_id, safe='')}/{quote(f'chat-{chat_id}.jsonl', safe='')}"


def _same_email(left: str, right: str) -> bool:
    return left.strip().casefold() == right.strip().casefold()


def conversation_url(
    row: dict[str, Any],
    *,
    viewer_email: str,
    viewer_is_admin: bool,
    chats: Mapping[str, ChatAccess],
) -> str | None:
    if not _is_linkable_chat(row):
        return None
    chat_id = str(row["thread_id"])
    access = chats.get(chat_id)
    if access is None:
        return None
    if _same_email(access.owner_email, viewer_email):
        return owner_url(chat_id)
    if viewer_is_admin and access.transcript_available and access.owner_id:
        return admin_transcript_url(access.owner_id, chat_id)
    return None
