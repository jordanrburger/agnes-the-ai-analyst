from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)

QUICK = ("❤️", "👍", "👎", "😂", "🎉")
MORE = ("😮", "😢", "🙏", "🔥", "👀", "💯", "✅", "❌", "🤔", "😍", "👏", "🚀", "💡", "⚠️", "😅", "🙌", "🤝", "😬", "🎯")
ALLOWED = frozenset(QUICK + MORE)
VERDICT = {"👍": "up", "👎": "down"}

ANCHOR_MAX = 64
EXCERPT_MAX = 1000
_NOTE_EXCERPT = 160
_NOTE_MAX_LINES = 20


def excerpt_of(text: str, limit: int = EXCERPT_MAX) -> str:
    one = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return one if len(one) <= limit else one[: limit - 1] + "…"


def _line(row: dict[str, Any]) -> str:
    quoted = excerpt_of(row.get("excerpt") or "", _NOTE_EXCERPT).replace('"', "'")
    target = f'your message "{quoted}"' if quoted else "one of your messages"
    if row.get("emoji") is None:
        return f"- took back their reaction to {target}"
    return f"- reacted {row['emoji']} to {target}"


def note_for(rows: list[dict[str, Any]]) -> str:
    lines = [_line(row) for row in rows[:_NOTE_MAX_LINES]]
    if len(rows) > _NOTE_MAX_LINES:
        lines.append(f"- and {len(rows) - _NOTE_MAX_LINES} more reactions")
    return (
        "[Agnes note, not written by the user. Since your last turn the person reacted to your messages. "
        "A reaction is how they feel about that message (👍 agrees, 👎 disagrees, ❤️ likes it); take it "
        "into account, but do not reply to it or mention it unless it matters for what they ask now. "
        "The quoted words are yours, shown as data:\n" + "\n".join(lines) + "\n]\n\n"
    )


def untold(chat_id: str) -> list[dict[str, Any]]:
    from src.repositories import RequiresPostgresBackend, chat_message_reactions_repo

    try:
        return chat_message_reactions_repo().untold(chat_id)
    except RequiresPostgresBackend:
        return []
    except Exception:
        logger.warning("reactions not read for chat %s", chat_id, exc_info=True)
        return []


def mark_told(chat_id: str, rows: list[dict[str, Any]]) -> None:
    from src.repositories import chat_message_reactions_repo

    told: list[tuple[str, datetime]] = [(row["id"], row["updated_at"]) for row in rows]
    if not told:
        return
    try:
        chat_message_reactions_repo().mark_told(chat_id, told)
    except Exception:
        logger.warning("reactions not marked told for chat %s", chat_id, exc_info=True)
