from __future__ import annotations

from collections.abc import Mapping, Sequence

from src.corporate_memory.delivery import DeliveryAudience, select_items
from src.corporate_memory.overlay import CandidateOverlay
from src.corporate_memory.retrieval import MIN_LEXICAL_SCORE, tokens

SNIPPET_CHARS = 280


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
        **({"disputed": True} if item.get("disputed") else {}),
    }


def rank_items(items: Sequence[Mapping], query: str, *, k: int) -> list[dict]:
    wanted = tokens(query or "")
    if not wanted:
        return []
    scored = []
    for item in items:
        overlap = len(wanted & tokens(f"{item.get('title') or ''} {item.get('statement') or ''}"))
        score = overlap / len(wanted)
        if overlap and score >= MIN_LEXICAL_SCORE:
            scored.append((score, item))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    return [_hit(item, score) for score, item in scored[:k]]


def search_items(
    audience: DeliveryAudience, query: str, *, k: int, overlay: CandidateOverlay | None = None
) -> list[dict]:
    return rank_items(select_items(audience, overlay=overlay, disputed=True), query, k=k)
