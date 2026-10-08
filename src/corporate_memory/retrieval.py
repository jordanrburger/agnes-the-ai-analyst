from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

MAX_CANDIDATES = 8
MIN_LEXICAL_SCORE = 0.1
MIN_EMBEDDING_SCORE = 0.35
_WORD = re.compile(r"[a-z0-9_]{3,}")
_STOP = frozenset(
    {
        "the",
        "and",
        "for",
        "are",
        "with",
        "that",
        "this",
        "from",
        "any",
        "all",
        "not",
        "has",
        "have",
        "its",
        "was",
        "were",
        "into",
        "than",
        "then",
        "when",
        "which",
        "who",
        "per",
        "our",
        "their",
    }
)

Embedder = Callable[[list[str]], "list[list[float]] | None"]


@dataclass(frozen=True)
class Candidate:
    kind: str
    id: str
    title: str
    statement: str
    domain_ids: tuple[str, ...] = ()

    @property
    def text(self) -> str:
        return f"{self.title}. {self.statement}"


def tokens(text: str) -> set[str]:
    return {word for word in _WORD.findall(text.lower()) if word not in _STOP}


def lexical_score(a: str, b: str) -> float:
    left, right = tokens(a), tokens(b)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=False))


class CandidateIndex:
    def __init__(self, candidates: Sequence[Candidate], *, embed: Embedder | None = None) -> None:
        self._candidates = list(candidates)
        self._embed = embed
        self._vectors: list[list[float]] | None = None
        if embed is not None:
            vectors = embed([c.text for c in self._candidates]) if self._candidates else []
            if vectors is not None and len(vectors) == len(self._candidates):
                self._vectors = [list(v) for v in vectors]
            else:
                self._embed = None

    @property
    def uses_embeddings(self) -> bool:
        return self._vectors is not None

    def get(self, kind: str, candidate_id: str) -> Candidate | None:
        return next((c for c in self._candidates if c.kind == kind and c.id == candidate_id), None)

    def add(self, candidate: Candidate) -> None:
        self._candidates.append(candidate)
        if self._vectors is None or self._embed is None:
            return
        vector = self._embed([candidate.text])
        if vector:
            self._vectors.append(list(vector[0]))
        else:
            self._vectors = None
            self._embed = None

    def rank(self, query: str, k: int = MAX_CANDIDATES) -> list[tuple[Candidate, float]]:
        if not self._candidates:
            return []
        scored: list[tuple[Candidate, float]] | None = None
        if self._vectors is not None and self._embed is not None:
            query_vector = self._embed([query])
            if query_vector:
                pairs = [(c, _dot(query_vector[0], v)) for c, v in zip(self._candidates, self._vectors, strict=False)]
                scored = [(c, s) for c, s in pairs if s >= MIN_EMBEDDING_SCORE]
        if scored is None:
            scored = [(c, lexical_score(query, c.text)) for c in self._candidates]
            scored = [(c, s) for c, s in scored if s >= MIN_LEXICAL_SCORE]
        scored.sort(key=lambda pair: (-pair[1], pair[0].id))
        return scored[:k]


def load_candidates() -> list[Candidate]:
    from src.repositories import improvement_proposals_repo, memory_items_repo
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES

    out = [
        Candidate("item", i["id"], i["title"], i["statement"], tuple(i["domain_ids"]))
        for i in memory_items_repo().list_items(status="active", limit=5000)
    ]
    for status in OPEN_STATUSES:
        for proposal in improvement_proposals_repo().list(status=status, limit=1000):
            payload = proposal.get("payload") or {}
            out.append(
                Candidate(
                    "proposal",
                    proposal["id"],
                    str(payload.get("title") or proposal["subject"]),
                    str(payload.get("statement") or ""),
                    tuple(payload.get("domain_ids") or []),
                )
            )
    return out


def default_embedder() -> Embedder | None:
    from src.ingest.embeddings import embed_texts, embedding_available

    return embed_texts if embedding_available() else None
