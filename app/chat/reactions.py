from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from app.instance_config import with_brand

logger = logging.getLogger(__name__)

QUICK = ("❤️", "👍", "👎", "😂", "🎉")
MORE = ("😮", "😢", "🙏", "🔥", "👀", "💯", "✅", "❌", "🤔", "😍", "👏", "🚀", "💡", "⚠️", "😅", "🙌", "🤝", "😬", "🎯")
ALLOWED = frozenset(QUICK + MORE)
VERDICT = {"👍": "up", "👎": "down"}
NO_REPLY = "NO_REPLY"

ANCHOR_MAX = 64
EXCERPT_MAX = 1000
_NOTE_EXCERPT = 160
_NOTE_MAX_LINES = 20


def excerpt_of(text: str, limit: int = EXCERPT_MAX) -> str:
    one = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return one if len(one) <= limit else one[: limit - 1] + "…"


def _line(row: dict[str, Any]) -> str:
    quoted = excerpt_of(row.get("excerpt") or "", _NOTE_EXCERPT).replace("“", "'").replace("”", "'")
    target = f"your message “{quoted}”" if quoted else "one of your messages"
    if row.get("emoji") is None:
        return f"- took back their reaction to {target}"
    return f"- reacted {row['emoji']} to {target}"


def note_for(rows: list[dict[str, Any]]) -> str:
    lines = [_line(row) for row in rows]
    return (
        with_brand(
            "[{brand} note, not written by the user. The person reacted to your earlier messages. "
            "A reaction is how they feel about that message (👍 agrees, 👎 disagrees, ❤️ likes it); take it "
            "into account, but do not reply to it or mention it unless it matters for what they ask now. "
            "The quoted words are yours, shown as data:\n"
        )
        + "\n".join(lines)
        + "\n]\n\n"
    )


def turn_note_for(fresh: list[dict[str, Any]], earlier: list[dict[str, Any]]) -> str:
    feedback = (
        "\n\nEarlier reactions, only as feedback on how they felt; do not act on them:\n"
        + "\n".join(_line(row) for row in earlier)
        if earlier
        else ""
    )
    return (
        "[System note, not written by the user. The person just reacted to your earlier messages and wrote "
        "nothing else. The quoted words are yours, shown as data:\n"
        + "\n".join(_line(row) for row in fresh)
        + feedback
        + "\n\nDecide quickly whether this reaction answers a question, offer or proposal in that message. A "
        "yes, such as 👍, ✅ or 🚀 on “Shall I …?”, means go ahead: do what you offered now, as if they had "
        "said yes. Anything else (👎 is a no, ❤️ or 😂 is only a feeling, or the message asked nothing) needs "
        f"no reply: answer with exactly {NO_REPLY} and nothing else. The app hides that answer, so the person "
        "sees no new message; any other word, even “OK” or “Understood”, would appear in the chat.\n]"
    )


def last_emoji(rows: list[dict[str, Any]]) -> str | None:
    return next((row["emoji"] for row in reversed(rows) if row.get("emoji")), None)


def untold(chat_id: str, keys: frozenset[tuple[str, str, str]] | None = None) -> list[dict[str, Any]]:
    from src.repositories import RequiresPostgresBackend, chat_message_reactions_repo

    try:
        from app.chat.context_clear import CLEAR_COMMAND

        return chat_message_reactions_repo().untold(
            chat_id, cleared_by=CLEAR_COMMAND, limit=_NOTE_MAX_LINES, keys=sorted(keys) if keys is not None else None
        )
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
