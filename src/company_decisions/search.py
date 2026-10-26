from __future__ import annotations

from typing import Any

from src.company_decisions.delivery import active_in_audience
from src.corporate_memory.retrieval import MIN_LEXICAL_SCORE, tokens

SNIPPET_CHARS = 280


def _hit(entry: dict, score: float) -> dict:
    return {
        "type": "decision",
        "id": entry["id"],
        "title": entry["title"],
        "snippet": str(entry["statement"] or "")[:SNIPPET_CHARS],
        "domain_id": entry["domain_id"],
        "domain": entry["domain"],
        "decided_by": entry["decided_by_name"],
        "decided_at": entry["decided_at"],
        "status": "active",
        "score": score,
    }


def search_decisions(subject: Any, query: str, *, k: int) -> list[dict]:
    wanted = tokens(query or "")
    if not wanted:
        return []
    scored = []
    for entry in active_in_audience(subject):
        overlap = len(wanted & tokens(f"{entry['title'] or ''} {entry['statement'] or ''}"))
        score = overlap / len(wanted)
        if overlap and score >= MIN_LEXICAL_SCORE:
            scored.append((score, entry))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    return [_hit(entry, score) for score, entry in scored[:k]]
