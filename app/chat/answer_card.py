from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.chat.sources import extract_block, normalize_origin

CARD_KINDS = ("headline", "kpi", "period", "compare", "filter")
_LINE_RE = re.compile(r"^\s*(?:[-*+•]\s+|\d+[.)]\s+)?(headline|kpi|period|compare|filter)\s*:", re.IGNORECASE)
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
    headline: str | None = None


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
        headline=lines["headline"][0] if lines["headline"] else None,
    )


def card_to_dict(card: AnswerCard) -> dict[str, Any]:
    return {
        "label": card.label,
        "value": card.value,
        "change": card.change,
        "period": card.period,
        "compare": card.compare,
        "filters": [{"text": f.text, "origin": f.origin} for f in card.filters],
        "headline": card.headline,
    }


def _utc(at: datetime | str | None) -> datetime | None:
    if isinstance(at, str):
        try:
            at = datetime.fromisoformat(at)
        except ValueError:
            return None
    if at is None:
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _last_sync(table_ref: str) -> datetime | str | None:
    from src.repositories import sync_state_repo, table_registry_repo
    from src.sync_state_key import fetch_sync_state_row_for_registry_row

    registry = table_registry_repo()
    row = registry.get(table_ref) or registry.get_by_name(table_ref)
    if row is None:
        return None
    state = fetch_sync_state_row_for_registry_row(row, sync_state_repo().get_table_state)
    return (state or {}).get("last_sync")


def data_as_of(table_refs: list[str], answered_at: datetime | str | None = None) -> str | None:
    import duckdb
    from sqlalchemy.exc import SQLAlchemyError

    try:
        synced = [_utc(_last_sync(ref)) for ref in table_refs]
    except (SQLAlchemyError, duckdb.Error):
        logger.warning("answer card: last sync lookup failed", exc_info=True)
        return None
    bound = _utc(answered_at)
    if not synced or any(at is None or (bound is not None and at > bound) for at in synced):
        return None
    return min(at for at in synced if at is not None).isoformat()


def attach_card(sources: dict[str, Any], content: str, answered_at: datetime | str | None = None) -> None:
    from app.switches import switch_value

    if not switch_value("answer_card"):
        return
    card = parse_card(content)
    if card is None:
        return
    tables = [c["ref"] for c in sources.get("claims", []) if c.get("kind") == "table" and c.get("verified") is True]
    sources["card"] = {**card_to_dict(card), "data_as_of": data_as_of(tables, answered_at) if tables else None}
