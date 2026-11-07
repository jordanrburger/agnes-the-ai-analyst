from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from app.chat.sources import extract_block, normalize_origin

CARD_KINDS = ("kpi", "period", "compare", "filter")
_LINE_RE = re.compile(r"^\s*(?:[-*+•]\s+|\d+[.)]\s+)?(kpi|period|compare|filter)\s*:", re.IGNORECASE)
_ORIGIN_RE = re.compile(r"^\s*origin\s*:", re.IGNORECASE)
logger = logging.getLogger(__name__)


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


def card_to_dict(card: AnswerCard) -> dict[str, Any]:
    return {
        "label": card.label,
        "value": card.value,
        "change": card.change,
        "period": card.period,
        "compare": card.compare,
        "filters": [{"text": f.text, "origin": f.origin} for f in card.filters],
    }


def data_as_of(table_ids: list[str]) -> str | None:
    import duckdb
    from sqlalchemy.exc import SQLAlchemyError

    from src.repositories import sync_state_repo

    try:
        repo = sync_state_repo()
        synced = [at for at in (repo.get_last_sync(table_id) for table_id in table_ids) if at is not None]
    except (SQLAlchemyError, duckdb.Error):
        logger.warning("answer card: last sync lookup failed", exc_info=True)
        return None
    return min(synced).isoformat() if synced else None


def attach_card(sources: dict[str, Any], content: str) -> None:
    from app.switches import switch_value

    if not switch_value("answer_card"):
        return
    card = parse_card(content)
    if card is None:
        return
    tables = [c["ref"] for c in sources.get("claims", []) if c.get("kind") == "table" and c.get("verified") is True]
    sources["card"] = {**card_to_dict(card), "data_as_of": data_as_of(tables) if tables else None}
