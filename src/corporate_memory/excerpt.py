from __future__ import annotations

import re
from collections.abc import Sequence

from src.session_analysis.prompt import clip_transcript
from src.session_analysis.record import Message

EXCERPT_WINDOW = 2

MAX_EXCERPT_CHARS = 4000

_DELIMITER = re.compile(r"(BEGIN|END)\s+EXCERPT", re.IGNORECASE)


def neutralise_delimiters(text: str) -> str:
    return _DELIMITER.sub(lambda match: f"{match.group(1).lower()} excerpt", text)


def excerpt_indices(turn_ids: Sequence[int], message_count: int, window: int = EXCERPT_WINDOW) -> tuple[int, ...]:
    picked = {
        index for turn in turn_ids for index in range(turn - window, turn + window + 1) if 0 <= index < message_count
    }
    return tuple(sorted(picked))


def build_excerpt(messages: Sequence[Message], turn_ids: Sequence[int], window: int = EXCERPT_WINDOW) -> str:
    lines: list[str] = []
    previous: int | None = None
    for index in excerpt_indices(turn_ids, len(messages), window):
        message = messages[index]
        if not message.content:
            continue
        if previous is not None and index != previous + 1:
            lines.append("[...]")
        lines.append(f"[t{index}] {message.role}: {message.content}")
        previous = index
    return clip_transcript("\n".join(lines), MAX_EXCERPT_CHARS)
