from __future__ import annotations

from typing import Any

MOBILE = "mobile"

MOBILE_RAILS = (
    "[This message was sent from a phone. Answer this message for a phone screen; "
    "later messages without this note follow your usual style.]\n"
    "- Answer first: the number or the verdict in at most two sentences.\n"
    "- At most one chart. A table only as its top three rows.\n"
    "- At most three suggested actions, with one main action.\n"
    "- Always name the source and how old the data is.\n"
    '- When you need a choice, ask with two or three options plus "something else".\n'
    "- When the full answer is long, put it in an artifact and reply with a short summary and the link.\n"
    "- When you do not know, say so.\n"
)


def parse(raw: Any) -> str | None:
    return MOBILE if raw == MOBILE else None


def turn_note(presentation: str | None) -> str:
    return MOBILE_RAILS if presentation == MOBILE else ""
