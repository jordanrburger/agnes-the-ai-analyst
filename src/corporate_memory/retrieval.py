from __future__ import annotations

from src.corporate_memory.scope import ALL, MemoryReader

import re
import threading
from array import array
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass

MAX_CANDIDATES = 8
MIN_LEXICAL_SCORE = 0.1
MIN_EMBEDDING_SCORE = 0.35
SAME_LESSON_LEXICAL = 0.3
SAME_LESSON_EMBEDDING = 0.80
REJECTED_CANDIDATE_LIMIT = 1000
_WORD = re.compile(r"\w{3,}")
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
    scope: str = ALL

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

    def replace(self, candidate: Candidate) -> None:
        kept = [i for i, c in enumerate(self._candidates) if (c.kind, c.id) != (candidate.kind, candidate.id)]
        self._candidates = [self._candidates[i] for i in kept]
        if self._vectors is not None:
            self._vectors = [self._vectors[i] for i in kept]
        self.add(candidate)

    def _scores(self, query: str) -> tuple[list[tuple[Candidate, float]], bool]:
        if self._candidates and self._vectors is not None and self._embed is not None:
            query_vector = self._embed([query])
            if query_vector:
                vectors = zip(self._candidates, self._vectors, strict=False)
                return [(c, _dot(query_vector[0], v)) for c, v in vectors], True
        return [(c, lexical_score(query, c.text)) for c in self._candidates], False

    def rank_scored(
        self, query: str, k: int = MAX_CANDIDATES, *, admits: Callable[[Candidate], bool] | None = None
    ) -> tuple[list[tuple[Candidate, float]], bool]:
        pairs, embedded = self._scores(query)
        floor = MIN_EMBEDDING_SCORE if embedded else MIN_LEXICAL_SCORE
        kept = ((c, s) for c, s in pairs if s >= floor and (admits is None or admits(c)))
        scored = sorted(kept, key=lambda pair: (-pair[1], pair[0].id))
        return scored[:k], embedded

    def rank(self, query: str, k: int = MAX_CANDIDATES) -> list[tuple[Candidate, float]]:
        return self.rank_scored(query, k)[0]

    def same_lesson(
        self, query: str, *, admits: Callable[[Candidate], bool] | None = None
    ) -> tuple[Candidate, float, bool] | None:
        ranked, embedded = self.rank_scored(query, k=1, admits=admits)
        floor = SAME_LESSON_EMBEDDING if embedded else SAME_LESSON_LEXICAL
        return (*ranked[0], embedded) if ranked and ranked[0][1] >= floor else None


def _proposal_candidate(proposal: dict) -> Candidate:
    payload = proposal.get("payload") or {}
    return Candidate(
        "proposal",
        proposal["id"],
        str(payload.get("title") or proposal["subject"]),
        str(payload.get("statement") or ""),
        tuple(payload.get("domain_ids") or []),
        str(payload.get("scope") or ALL),
    )


def load_candidates() -> list[Candidate]:
    from src.repositories import improvement_proposals_repo, memory_items_repo
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES

    out = [
        Candidate("item", i["id"], i["title"], i["statement"], tuple(i["domain_ids"]), str(i.get("scope") or ALL))
        for i in memory_items_repo().list_items(status="active", limit=None, reader=MemoryReader.organisation())
    ]
    for status in OPEN_STATUSES:
        out.extend(
            _proposal_candidate(p)
            for p in improvement_proposals_repo().list(status=status, limit=None, reader=MemoryReader.organisation())
        )
    return out


def load_rejected_candidates(limit: int = REJECTED_CANDIDATE_LIMIT, *, target_kind: str = "memory") -> list[Candidate]:
    from src.repositories import improvement_proposals_repo

    rows = improvement_proposals_repo().rejected_lessons(
        limit=limit, target_kind=target_kind, reader=MemoryReader.organisation()
    )
    return [_proposal_candidate(p) for p in rows]


EMBEDDING_CACHE_SIZE = 10_000
_embedding_cache: OrderedDict[tuple[str, str], array] = OrderedDict()
_embedding_cache_lock = threading.Lock()


def _cached_builtin_embed(texts: list[str]) -> list[list[float]] | None:
    from src.ingest.embeddings import builtin_model_name, embed_builtin_texts

    model = builtin_model_name()
    keys = [(model, text) for text in texts]
    with _embedding_cache_lock:
        found = {key: _embedding_cache[key] for key in keys if key in _embedding_cache}
        for key in found:
            _embedding_cache.move_to_end(key)
    missing = list(dict.fromkeys(key for key in keys if key not in found))
    if missing:
        vectors = embed_builtin_texts([text for _model, text in missing])
        # A model switch saved while encoding: the vectors may come from either model, so use none of them.
        if vectors is None or len(vectors) != len(missing) or builtin_model_name() != model:
            return None
        fresh = {key: array("f", vector) for key, vector in zip(missing, vectors)}
        found.update(fresh)
        with _embedding_cache_lock:
            _embedding_cache.update(fresh)
            while len(_embedding_cache) > EMBEDDING_CACHE_SIZE:
                _embedding_cache.popitem(last=False)
    return [found[key].tolist() for key in keys]


def default_embedder() -> Embedder | None:
    from src.ingest.embeddings import builtin_available

    return _cached_builtin_embed if builtin_available() else None
