from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.instance_config import get_company_decisions_bundle_token_budget, get_company_decisions_enabled
from src.corporate_memory.delivery import CHARS_PER_TOKEN, audience_for
from src.memory_rules import (
    decision_entry,
    decision_index_line,
    decisions_header,
    decisions_index_heading,
    decisions_unlisted_line,
)
from src.repositories import company_decision_usage_repo, company_decisions_repo, memory_domains_repo, use_pg
from src.repositories.company_decisions_pg import ACTIVE

PAGE_SIZE = 1000
RECENT_DAYS = 30


@dataclass(frozen=True)
class DecisionBundle:
    decisions: list[dict]
    index: list[dict]
    unlisted: int
    budget_tokens: int

    def ids(self) -> list[str]:
        return [d["id"] for d in self.decisions] + [d["id"] for d in self.index]

    def payload(self) -> dict:
        return {
            "decisions": self.decisions,
            "index": self.index,
            "unlisted": self.unlisted,
            "budget_tokens": self.budget_tokens,
        }


def _tokens(chars: int) -> int:
    return -(-chars // CHARS_PER_TOKEN)


def _part_chars(text: str) -> int:
    return len(text) + 1


def _unlisted_reserve(remaining: int) -> int:
    if remaining <= 0:
        return 0
    return _part_chars("") + _part_chars(decisions_unlisted_line(remaining))


def allocate(entries: Sequence[dict], *, budget_tokens: int, writer: str) -> DecisionBundle:
    total = len(entries)
    header_chars = max(
        _part_chars(decisions_header(0, writer=writer)),
        _part_chars(decisions_header(total, writer=writer)),
    )
    used = header_chars
    full: list[dict] = []
    index: list[dict] = []
    position = 0

    def fits(added: int, remaining: int) -> bool:
        return _tokens(used + added + _unlisted_reserve(remaining)) <= budget_tokens

    while position < total:
        entry = entries[position]
        added = _part_chars("") + _part_chars(decision_entry(entry))
        if not fits(added, total - position - 1):
            break
        full.append(entry)
        used += added
        position += 1

    heading_chars = _part_chars("") + _part_chars(decisions_index_heading())
    while position < total:
        entry = entries[position]
        added = _part_chars(decision_index_line(entry)) + (0 if index else heading_chars)
        if not fits(added, total - position - 1):
            break
        index.append({"id": entry["id"], "title": entry["title"]})
        used += added
        position += 1

    return DecisionBundle(decisions=full, index=index, unlisted=total - position, budget_tokens=budget_tokens)


def _decided_at(entry: Mapping[str, Any]) -> datetime:
    value = datetime.fromisoformat(str(entry["decided_at"]))
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def order_key(entry: dict, *, retrieved: Mapping[str, int], now: datetime) -> tuple:
    decided = _decided_at(entry)
    if decided >= now - timedelta(days=RECENT_DAYS):
        return (0, 0, -decided.timestamp(), entry["id"])
    return (1, -retrieved.get(entry["id"], 0), -decided.timestamp(), entry["id"])


def _entry_from_row(row: Mapping[str, Any], domain_names: Mapping[str, str | None], today: Any) -> dict:
    review_by = row.get("review_by")
    decided_at = row["decided_at"]
    return {
        "id": row["id"],
        "title": row["title"],
        "statement": row["statement"],
        "domain_id": row["domain_id"],
        "domain": domain_names.get(row["domain_id"]) if row["domain_id"] else None,
        "decided_by_name": row["decided_by_name"],
        "decided_at": decided_at.isoformat() if hasattr(decided_at, "isoformat") else str(decided_at),
        "review_overdue": review_by is not None and review_by < today,
    }


def delivery_active() -> bool:
    return get_company_decisions_enabled() and use_pg()


def active_in_audience(subject: Any, *, now: datetime | None = None) -> list[dict]:
    if not delivery_active():
        return []
    moment = now or datetime.now(UTC)
    audience = audience_for(subject)
    repo = company_decisions_repo()
    rows: list[dict] = []
    while True:
        page = repo.list_visible(
            statuses=[ACTIVE],
            domain_id=None,
            q=None,
            limit=PAGE_SIZE,
            offset=0,
            after=(rows[-1]["decided_at"], rows[-1]["id"]) if rows else None,
            admin=False,
            reach_domain_ids=audience.domain_ids,
            reach_domainless=not audience.restricted,
            owned_domain_ids=set(),
            party_user_id=None,
        )
        rows.extend(page)
        if len(page) < PAGE_SIZE:
            break
    domains = memory_domains_repo()
    domain_names: dict[str, str | None] = {}
    for domain_id in {row["domain_id"] for row in rows if row["domain_id"]}:
        domain = domains.get(domain_id)
        domain_names[domain_id] = domain["name"] if domain else None
    return [_entry_from_row(row, domain_names, moment.date()) for row in rows]


def bundle_for(subject: Any, *, now: datetime | None = None, writer: str) -> DecisionBundle:
    budget = get_company_decisions_bundle_token_budget()
    if not delivery_active():
        return DecisionBundle(decisions=[], index=[], unlisted=0, budget_tokens=budget)
    moment = now or datetime.now(UTC)
    entries = active_in_audience(subject, now=moment)
    retrieved = company_decision_usage_repo().retrieved_counts(
        [e["id"] for e in entries], since=moment - timedelta(days=RECENT_DAYS)
    )
    entries.sort(key=lambda e: order_key(e, retrieved=retrieved, now=moment))
    return allocate(entries, budget_tokens=budget, writer=writer)
