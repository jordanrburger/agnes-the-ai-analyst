from __future__ import annotations

import re
from dataclasses import dataclass

from app.chat.sources import extract_block, normalize_origin

CARD_KINDS = ("kpi", "period", "compare", "filter")
_LINE_RE = re.compile(r"^\s*(?:[-*+•]\s+|\d+[.)]\s+)?(kpi|period|compare|filter)\s*:", re.IGNORECASE)
_ORIGIN_RE = re.compile(r"^\s*origin\s*:", re.IGNORECASE)


@dataclass(frozen=True)
class CardFilter:
    text: str
    origin: str | None = None


@dataclass(frozen=True)
class AnswerCard:
    label: str
    value: str
    change: str | None
    period: str
    compare: str | None = None
    filters: tuple[CardFilter, ...] = ()


def _clean(text: str) -> str:
    return text.strip().strip("`").strip()


def card_lines(block_body: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {kind: [] for kind in CARD_KINDS}
    for line in block_body.splitlines():
        match = _LINE_RE.match(line)
        if match:
            value = _clean(line[match.end() :])
            if value:
                found[match.group(1).lower()].append(value)
    return found


def _filter(raw: str) -> CardFilter:
    head, *segments = raw.split("|")
    origins = [seg for seg in segments if _ORIGIN_RE.match(seg)]
    origin = normalize_origin(origins[0].split(":", 1)[1]) if origins else None
    return CardFilter(text=_clean(head), origin=origin)


def parse_card(content: str) -> AnswerCard | None:
    body = extract_block(content or "")
    if body is None:
        return None
    lines = card_lines(body)
    if not lines["kpi"] or not lines["period"]:
        return None
    label, value, *rest = [*(_clean(part) for part in lines["kpi"][0].split("|")), ""]
    if not label or not value:
        return None
    filters = tuple(f for f in (_filter(raw) for raw in lines["filter"]) if f.text)
    return AnswerCard(
        label=label,
        value=value,
        change=" | ".join(part for part in rest if part) or None,
        period=lines["period"][0],
        compare=lines["compare"][0] if lines["compare"] else None,
        filters=filters,
    )
