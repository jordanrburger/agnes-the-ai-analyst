from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from src.corporate_memory.delivery import DeliveryAudience, select_items

SNIPPET_CHARS = 280
_TOKEN = re.compile(r"[a-z0-9]+")


def _terms(text: str) -> set[str]:
    return set(_TOKEN.findall((text or "").lower()))


def _hit(item: Mapping, score: float) -> dict:
    return {
        "type": "knowledge",
        "id": item["id"],
        "revision": item["revision"],
        "title": item.get("title"),
        "snippet": str(item.get("statement") or "")[:SNIPPET_CHARS],
        "domain": None,
        "domain_ids": list(item.get("domain_ids") or []),
        "score": score,
    }


def rank_items(items: Sequence[Mapping], query: str, *, k: int) -> list[dict]:
    wanted = _terms(query)
    if not wanted:
        return []
    scored = []
    for item in items:
        overlap = len(wanted & _terms(f"{item.get('title') or ''} {item.get('statement') or ''}"))
        if overlap:
            scored.append((overlap / len(wanted), item))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    return [_hit(item, score) for score, item in scored[:k]]


def search_items(audience: DeliveryAudience, query: str, *, k: int) -> list[dict]:
    return rank_items(select_items(audience), query, k=k)
