from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from src.repositories.improvement_proposals_pg import STATUS_VERIFIED

REVIEW_PATH = "/admin/improvement"


@dataclass(frozen=True)
class DomainTally:
    ready: int = 0
    waiting: int = 0


def open_memory_proposals(*, include_admin_only: bool = False, own_only: bool = False) -> list[dict[str, Any]]:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo

    rows = improvement_proposals_repo().list(
        status="open", limit=None, include_admin_only=include_admin_only, reader=MemoryReader.organisation()
    )
    return [row for row in rows if not row.get("mirrored_from")] if own_only else rows


def decidable_domains(proposal: Mapping[str, Any], curated: frozenset[str]) -> list[str]:
    payload = proposal.get("payload") or {}
    if payload.get("admin_only") is True:
        return []
    named = [str(d) for d in payload.get("domain_ids") or []]
    return named if named and set(named) <= curated else []


def tally_by_domain(proposals: Iterable[Mapping[str, Any]], curated: frozenset[str]) -> dict[str, DomainTally]:
    tallies = {domain_id: DomainTally() for domain_id in curated}
    for proposal in proposals:
        ready = proposal.get("status") == STATUS_VERIFIED
        for domain_id in decidable_domains(proposal, curated):
            current = tallies[domain_id]
            tallies[domain_id] = DomainTally(current.ready + int(ready), current.waiting + 1)
    return tallies


def ready_count(proposals: Iterable[Mapping[str, Any]], curated: frozenset[str]) -> int:
    return sum(1 for p in proposals if p.get("status") == STATUS_VERIFIED and decidable_domains(p, curated))


def review_url(domain_name: str) -> str:
    return f"{REVIEW_PATH}?f=" + quote(json.dumps({"domain": [domain_name]}, separators=(",", ":")))
