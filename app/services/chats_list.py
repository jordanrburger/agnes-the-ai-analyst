from __future__ import annotations

import logging
import re
from typing import Any, Literal
from urllib.parse import quote

from pydantic import BaseModel

from app.chat.history_list import curate_history, default_agent_ids, read_heads
from app.instance_config import get_instance_brand_short
from src.source_access import session_audience

logger = logging.getLogger(__name__)

SURFACE_LABELS = {
    "web": "Web",
    "slack_dm": "Slack DM",
    "slack_thread": "Slack thread",
    "teams_dm": "Teams DM",
    "api": "CLI / API",
}


class ChatRow(BaseModel):
    id: str
    title: str
    href: str
    agent_id: str | None = None
    agent_label: str
    agent_key: str
    agent_initials: str
    agent_kind: Literal["default", "named", "gone", "none"]
    surface: str
    surface_label: str
    unattended: bool
    updated_iso: str
    pinned: bool
    archived: bool
    shared: bool
    owned: bool
    status: str
    search: str
    last_message_preview: str = ""


PREVIEW_CHARS = 140

_FENCED_CODE = re.compile(r"```.*?(```|$)", re.DOTALL)
_ATTACHMENT = re.compile(r"\[Attached file:[^\]]*\]")
_TABLE_RULE = re.compile(r"^[\s|:-]*-{3,}[\s|:-]*$", re.MULTILINE)
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_LINE_MARKS = re.compile(r"^\s{0,3}(#{1,6}\s+|>\s?|[-*+]\s+|\d+[.)]\s+|\|)", re.MULTILINE)
_INLINE_MARKS = re.compile(r"(\*\*|__|~~|`|\*|\|)")
_HTML_TAG = re.compile(r"<[^>]+>")


def plain_preview(text: str, limit: int = PREVIEW_CHARS) -> str:
    plain = _FENCED_CODE.sub(" ", text or "")
    plain = _ATTACHMENT.sub(" ", plain)
    plain = _TABLE_RULE.sub(" ", plain)
    plain = _IMAGE.sub(r"\1", plain)
    plain = _LINK.sub(r"\1", plain)
    plain = _HTML_TAG.sub(" ", plain)
    plain = _LINE_MARKS.sub("", plain)
    plain = _INLINE_MARKS.sub("", plain)
    plain = " ".join(plain.split())
    if len(plain) <= limit:
        return plain
    return plain[: limit - 1].rstrip() + "…"


def _message_heads(repo: Any, session_ids: list[str]) -> dict[str, str]:
    reader = getattr(repo, "latest_message_heads", None)
    if reader is None or not session_ids:
        return {}
    try:
        return reader(session_ids)
    except Exception:
        logger.exception("/chats: reading the latest messages failed")
        return {}


class ChatCounts(BaseModel):
    all: int = 0
    active: int = 0
    archived: int = 0
    pinned: int = 0
    shared: int = 0


class ChatFacetOption(BaseModel):
    key: str
    label: str
    n: int


class ChatsList(BaseModel):
    rows: list[ChatRow]
    counts: ChatCounts
    agent_options: list[ChatFacetOption]
    surface_options: list[ChatFacetOption]


def _agent_identity(shown: Any, brand_short: str) -> tuple[str, str, str]:
    if shown is not None and not shown.name and not shown.is_default:
        return "Agent unavailable", "", "none"
    if shown is None or shown.is_default:
        return brand_short, "", "default"
    if shown.deleted:
        return f"{shown.name} · removed", shown.initials, "gone"
    return shown.name, shown.initials, "named"


def build_chat_rows(app: Any, user: dict) -> list[dict]:
    repo = getattr(app.state, "chat_repo", None)
    if repo is None:
        return []

    email = user.get("email") or ""
    try:
        own = repo.list_sessions(email, include_archived=True, hide_agent_threads=("topic",))
    except Exception:
        logger.exception("/chats: listing own sessions failed")
        own = []
    try:
        shared_with_me = [s for s in repo.list_sessions_for_participant(email) if s.user_email != email]
    except Exception:
        logger.exception("/chats: listing shared sessions failed")
        shared_with_me = []

    from app.chat.agent_display import (
        hidden_session_agent_ids,
        resolve_agent_display,
        unattended_session_ids,
    )

    unattended = unattended_session_ids([s.id for s in own] + [s.id for s in shared_with_me])
    hidden = hidden_session_agent_ids(
        user.get("id") or "",
        [s.agent_id for s in own] + [s.agent_id for s in shared_with_me],
    )
    if hidden:
        own = [s for s in own if s.agent_id not in hidden]
        shared_with_me = [s for s in shared_with_me if s.agent_id not in hidden]
    from app.chat.agent_conversations import conversations_enabled, is_main_conversation, is_topic

    own = [s for s in own if not is_topic(s)]
    if conversations_enabled():
        own = [s for s in own if not is_main_conversation(s)]
    own = [s for s in own if not session_audience.hidden_under_view_as(s, user)]
    own = curate_history(own, read_heads(repo, own), plain_agents=default_agent_ids(user.get("id")))
    shared_with_me = [s for s in shared_with_me if not session_audience.hidden_under_view_as(s, user)]

    agent_display = resolve_agent_display(
        user.get("id") or "",
        [s.agent_id for s in own] + [s.agent_id for s in shared_with_me],
    )
    brand_short = get_instance_brand_short()

    heads = _message_heads(repo, [s.id for s in own] + [s.id for s in shared_with_me])
    rows: list[dict] = []
    seen: set[str] = set()
    for s, owned in [(s, True) for s in own] + [(s, False) for s in shared_with_me]:
        if s.id in seen:
            continue
        seen.add(s.id)
        archived = bool(s.archived)
        pinned = owned and s.pinned_at is not None and not archived
        shared = bool(s.is_co_session) or not owned
        status = ["all", "archived" if archived else "active"]
        if s.agent_id and s.agent_id not in agent_display:
            continue
        agent_label, agent_initials, agent_kind = _agent_identity(agent_display.get(s.agent_id or ""), brand_short)
        if agent_kind != "default":
            continue
        updated = s.last_message_at or s.started_at
        title = (s.title or "").strip() or "Untitled chat"
        surface_label = SURFACE_LABELS.get(s.surface.value, "Web")
        preview = plain_preview(heads.get(s.id, ""))
        rows.append(
            {
                "id": s.id,
                "title": title,
                "href": f"/chat?session={quote(s.id, safe='')}",
                "agent_id": s.agent_id if agent_kind in ("named", "gone") else None,
                "agent_label": agent_label,
                "agent_key": agent_label.lower(),
                "agent_initials": agent_initials,
                "agent_kind": agent_kind,
                "surface": s.surface.value,
                "surface_label": surface_label,
                "unattended": s.id in unattended,
                "updated_iso": updated.isoformat() if updated else "",
                "pinned": pinned,
                "archived": archived,
                "shared": shared,
                "owned": owned,
                "status": "|".join(status),
                "search": " ".join([title, agent_label, SURFACE_LABELS.get(s.surface.value, ""), preview]).lower(),
                "last_message_preview": preview,
            }
        )

    rows.sort(key=lambda r: (r["pinned"], r["updated_iso"] or ""), reverse=True)
    return rows


def chat_counts(rows: list[dict]) -> dict[str, int]:
    return {
        "all": len(rows),
        "active": sum(1 for r in rows if not r["archived"]),
        "archived": sum(1 for r in rows if r["archived"]),
        "pinned": sum(1 for r in rows if r["pinned"]),
        "shared": sum(1 for r in rows if r["shared"]),
    }


def chat_agent_options(rows: list[dict]) -> list[tuple[str, str, int]]:
    tally: dict[str, int] = {}
    for r in rows:
        tally[r["agent_label"]] = tally.get(r["agent_label"], 0) + 1
    return [(label.lower(), label, n) for label, n in sorted(tally.items())]


def chat_surface_options(rows: list[dict]) -> list[tuple[str, str, int]]:
    tally: dict[str, tuple[str, int]] = {}
    for r in rows:
        label, n = tally.get(r["surface"], (r["surface_label"], 0))
        tally[r["surface"]] = (label, n + 1)
    options = [(k, label, n) for k, (label, n) in sorted(tally.items())]
    return options if len(options) > 1 else []


def build_chats_context(app: Any, user: dict) -> dict:
    rows = build_chat_rows(app, user)
    return {
        "chat_rows": rows,
        "chat_bucket_counts": chat_counts(rows),
        "chat_agent_options": chat_agent_options(rows),
        "chat_surface_options": chat_surface_options(rows),
    }


def build_chats_list(app: Any, user: dict) -> ChatsList:
    rows = build_chat_rows(app, user)
    return ChatsList(
        rows=[ChatRow(**r) for r in rows],
        counts=ChatCounts(**chat_counts(rows)),
        agent_options=[ChatFacetOption(key=k, label=label, n=n) for k, label, n in chat_agent_options(rows)],
        surface_options=[ChatFacetOption(key=k, label=label, n=n) for k, label, n in chat_surface_options(rows)],
    )
