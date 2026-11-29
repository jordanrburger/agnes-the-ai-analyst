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
        "origin": "organisation",
        "origin_label": "organisation",
        **({"disputed": True} if item.get("disputed") else {}),
        **({"disputed_notes": list(item["disputed_notes"])} if item.get("disputed_notes") else {}),
    }


NOTE_TITLE_CHARS = 80


def _note_title(content: object) -> str:
    flat = " ".join(str(content or "").split())
    return flat if len(flat) <= NOTE_TITLE_CHARS else f"{flat[: NOTE_TITLE_CHARS - 1].rstrip()}…"


def _note_hit(note: Mapping, score: float, origin: str, label: str) -> dict:
    return {
        "type": "knowledge",
        "id": note["id"],
        "title": _note_title(note.get("content")),
        "snippet": str(note.get("content") or "")[:SNIPPET_CHARS],
        "domain": None,
        "domain_ids": [],
        "score": score,
        "origin": origin,
        "origin_label": label,
        **({"agent_id": note["agent_id"]} if origin == "agent" and note.get("agent_id") else {}),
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


def rank_notes(notes: Sequence[Mapping], query: str, *, k: int, origin: str, label: str) -> list[dict]:
    wanted = tokens(query or "")
    if not wanted:
        return []
    scored = []
    for note in notes:
        overlap = len(wanted & tokens(str(note.get("content") or "")))
        score = overlap / len(wanted)
        if overlap and score >= MIN_LEXICAL_SCORE:
            scored.append((score, note))
    scored.sort(key=lambda pair: (-pair[0], str(pair[1]["id"])))
    return [_note_hit(note, score, origin, label) for score, note in scored[:k]]


def search_items(
    audience: DeliveryAudience, query: str, *, k: int, overlay: CandidateOverlay | None = None
) -> list[dict]:
    return rank_items(select_items(audience, overlay=overlay, disputed=True), query, k=k)
