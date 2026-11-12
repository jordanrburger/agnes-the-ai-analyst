from __future__ import annotations

import heapq
import random
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from scripts.eval.corpus_gen import load_company
from scripts.eval.wide_company.documents import Rendered
from scripts.eval.wide_company.shapes import LIST_CAP, SHAPES, SLICE_1_SHAPES, Result
from scripts.eval.wide_company.world import EVERYONE, View, World

TIERS: dict[str, tuple[int, int]] = {"narrow": (1, 2), "medium": (5, 20), "wide": (50, 5000)}
QUOTA: dict[str, tuple[int, ...]] = {
    "narrow": (1, 2, 3, 4, 5, 6, 7, 9, 10, 16),
    "medium": (2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16),
    "wide": (1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16),
}


@dataclass(frozen=True)
class Evidence:
    case_id: str
    required_facts: tuple[str, ...]
    source_docs: tuple[str, ...]

    def to_row(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "required_facts": list(self.required_facts),
            "source_docs": list(self.source_docs),
        }


def readable_by(user: Mapping[str, Any]) -> frozenset[str]:
    return frozenset({EVERYONE, *(user.get("groups") or [])})


def all_audiences() -> frozenset[str]:
    groups = {g["name"] for g in load_company()["groups"]}
    return frozenset({EVERYONE, *groups})


def fact_documents(documents: Iterable[Rendered]) -> dict[str, list[Rendered]]:
    out: dict[str, list[Rendered]] = defaultdict(list)
    for document in documents:
        for fact_id in document.states:
            out[fact_id].append(document)
    return out


def cover(
    fact_ids: Sequence[str], statements: Mapping[str, Sequence[Rendered]], readable: frozenset[str]
) -> list[str] | None:
    doc_facts: dict[str, set[str]] = defaultdict(set)
    for fact_id in fact_ids:
        readable_docs = [d for d in statements.get(fact_id, ()) if d.audience in readable and d.status != "draft"]
        if not readable_docs:
            return None
        for document in readable_docs:
            doc_facts[document.id].add(fact_id)
    remaining = set(fact_ids)
    heap = [(-len(facts), doc_id) for doc_id, facts in doc_facts.items()]
    heapq.heapify(heap)
    chosen: list[str] = []
    while remaining and heap:
        size, doc_id = heapq.heappop(heap)
        live = len(doc_facts[doc_id] & remaining)
        if live == 0:
            continue
        if live < -size:
            heapq.heappush(heap, (-live, doc_id))
            continue
        chosen.append(doc_id)
        remaining -= doc_facts[doc_id]
    return sorted(chosen)


class Selector:
    def __init__(self, world: World, documents: Sequence[Rendered]) -> None:
        self.world = world
        self.statements = fact_documents(documents)
        self.users = sorted(load_company()["users"], key=lambda u: u["email"])
        self.views: dict[frozenset[str], View] = {}
        self.company = self.view(all_audiences())

    def view(self, readable: frozenset[str]) -> View:
        if readable not in self.views:
            self.views[readable] = View(self.world, readable)
        return self.views[readable]

    def pool(self, must_read: Sequence[str], rng: random.Random) -> list[dict[str, Any]]:
        pool = [u for u in self.users if set(must_read) <= set(u.get("groups") or [])]
        rng.shuffle(pool)
        return pool

    def fits(self, result: Result | None, tier: str, readable: frozenset[str]) -> tuple[Result, list[str]] | None:
        if result is None:
            return None
        items = result.answer.get("items")
        if items is not None and len(items) > LIST_CAP:
            return None
        docs = cover([f.id for f in result.facts], self.statements, readable)
        low, high = TIERS[tier]
        if docs is None or not low <= len(docs) <= high:
            return None
        return result, docs

    def select(self, shape_number: int, tier: str, used: set[str], seed: int) -> tuple[dict[str, Any], Evidence]:
        shape = SHAPES[shape_number]
        rng = random.Random(f"wide-cases:{seed}:{shape_number}:{tier}")
        candidates = shape.candidates(self.world)
        rng.shuffle(candidates)
        for params in candidates:
            key = f"{shape_number}:{params}"
            if key in used:
                continue
            for user in self.pool(shape.must_read, rng):
                readable = readable_by(user)
                fit = self.fits(shape.compute(self.view(readable), params), tier, readable)
                if fit is None:
                    continue
                used.add(key)
                return self._case(shape_number, tier, params, user, fit)
        raise ValueError(f"no case fits shape {shape_number} in tier {tier}")

    def _case(
        self, shape_number: int, tier: str, params: list[Any], user: dict[str, Any], fit: tuple[Result, list[str]]
    ) -> tuple[dict[str, Any], Evidence]:
        shape = SHAPES[shape_number]
        result, docs = fit
        case_id = f"wide/{shape_number:02d}-{shape.name}/{tier}"
        company = shape.compute(self.company, params)
        case: dict[str, Any] = {
            "id": case_id,
            "shape": shape_number,
            "shape_name": shape.name,
            "covered_by_slice_1": shape_number in SLICE_1_SHAPES,
            "tier": tier,
            "documents_needed": len(docs),
            "asker": user["email"],
            "question": result.question,
            "params": params,
            "answer": result.answer,
        }
        if company is not None and company.answer != result.answer:
            case["company_answer"] = company.answer
        return case, Evidence(case_id, tuple(f.id for f in result.facts), tuple(docs))


def select_cases(world: World, documents: Sequence[Rendered], seed: int) -> tuple[list[dict[str, Any]], list[Evidence]]:
    selector = Selector(world, documents)
    used: set[str] = set()
    cases: list[dict[str, Any]] = []
    evidence: list[Evidence] = []
    for tier, shapes in QUOTA.items():
        for shape_number in shapes:
            case, proof = selector.select(shape_number, tier, used, seed)
            cases.append(case)
            evidence.append(proof)
    return cases, evidence
