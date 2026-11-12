from __future__ import annotations

import re
from typing import Any

from app.chat.sources import extract_block

_LINE_RE = re.compile(r"^\s*(?:[-*+•]\s+|\d+[.)]\s+)?cant_help\s*:", re.IGNORECASE)
MAX_REASON = 300


def parse_cant_help(content: str) -> str | None:
    body = extract_block(content or "")
    if body is None:
        return None
    for line in body.splitlines():
        match = _LINE_RE.match(line)
        if match:
            reason = " ".join(line[match.end() :].strip().strip("`").split())
            if reason:
                return (reason[0].upper() + reason[1:])[:MAX_REASON]
    return None


def attach_cant_help(sources: dict[str, Any], content: str) -> None:
    from app.switches import switch_value

    if not switch_value("quick_choices"):
        return
    reason = parse_cant_help(content)
    if reason is not None:
        sources["cant_help"] = {"reason": reason}
