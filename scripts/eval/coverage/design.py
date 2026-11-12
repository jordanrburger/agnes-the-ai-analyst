from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

TAKE_ALL = "take-all"
DEFAULT_TAKE_ALL_ROWS = 10
MIN_PER_STRATUM = 2

Frame = Mapping[str, Sequence[str]]
Allocation = Mapping[str, int]
Sample = Mapping[str, Sequence[str]]


class DesignError(ValueError):
    pass


def table_rows(text: str) -> int:
    return sum(1 for line in text.splitlines() if line.startswith("|") and not set(line) <= set("|-: "))


@dataclass(frozen=True)
class TakeAllRule:
    min_table_rows: int = DEFAULT_TAKE_ALL_ROWS
    table_parts: bool = True

    def applies(self, text: str, parts: int) -> bool:
        return (self.table_parts and parts > 1) or (self.min_table_rows > 0 and table_rows(text) >= self.min_table_rows)

    def as_dict(self) -> dict[str, Any]:
        return {"min_table_rows": self.min_table_rows, "table_parts": self.table_parts}


@dataclass(frozen=True)
class Design:
    frame: Frame
    allocation: Allocation
    sample: Sample
    seed: int
    rule: Mapping[str, Any]

    def population(self) -> dict[str, int]:
        return {stratum: len(docs) for stratum, docs in self.frame.items()}

    def documents(self) -> list[str]:
        return [doc for stratum in sorted(self.sample) for doc in self.sample[stratum]]

    def stratum_of(self) -> dict[str, str]:
        return {doc: stratum for stratum, docs in self.frame.items() for doc in docs}


def build_frame(
    documents: Iterable[tuple[str, str, int]], kind: Callable[[str], str], rule: TakeAllRule
) -> dict[str, list[str]]:
    frame: dict[str, list[str]] = defaultdict(list)
    for doc_id, text, parts in documents:
        frame[TAKE_ALL if rule.applies(text, parts) else kind(doc_id)].append(doc_id)
    return {stratum: sorted(docs) for stratum, docs in sorted(frame.items())}


def proportional(frame: Frame, total: int, minimum: int = MIN_PER_STRATUM) -> dict[str, int]:
    sampled = {stratum: docs for stratum, docs in frame.items() if stratum != TAKE_ALL}
    size = sum(len(docs) for docs in sampled.values())
    if size == 0:
        raise DesignError("the frame holds no document outside the take-all stratum")
    allocation = {
        stratum: min(len(docs), max(minimum, round(total * len(docs) / size))) for stratum, docs in sampled.items()
    }
    if TAKE_ALL in frame:
        allocation[TAKE_ALL] = len(frame[TAKE_ALL])
    return allocation


def draw(frame: Frame, allocation: Allocation, rng: np.random.Generator) -> dict[str, list[str]]:
    sample: dict[str, list[str]] = {}
    for stratum, n in sorted(allocation.items()):
        docs = list(frame[stratum])
        if n > len(docs):
            raise DesignError(f"stratum {stratum} has {len(docs)} documents, the allocation asks for {n}")
        if n < 1:
            continue
        if n == len(docs):
            sample[stratum] = docs
            continue
        picked = rng.choice(len(docs), size=n, replace=False)
        sample[stratum] = sorted(docs[i] for i in picked)
    return sample


def make_design(frame: Frame, allocation: Allocation, seed: int, rule: TakeAllRule) -> Design:
    return Design(frame, dict(allocation), draw(frame, allocation, np.random.default_rng(seed)), seed, rule.as_dict())


def without_documents(design: Design, documents: Sequence[str]) -> Design:
    drop = set(documents)
    frame = {stratum: [d for d in docs if d not in drop] for stratum, docs in design.frame.items()}
    sample = {stratum: [d for d in docs if d not in drop] for stratum, docs in design.sample.items()}
    frame = {stratum: docs for stratum, docs in frame.items() if docs}
    sample = {stratum: docs for stratum, docs in sample.items() if docs}
    allocation = {stratum: len(docs) for stratum, docs in sample.items()}
    return Design(frame, allocation, sample, design.seed, design.rule)


def write_design(design: Design, path: Path, **identity: Any) -> None:
    body = {
        **identity,
        "seed": design.seed,
        "rule": dict(design.rule),
        "strata": {
            stratum: {
                "population": len(design.frame[stratum]),
                "sampled": len(design.sample.get(stratum, ())),
                "frame": list(design.frame[stratum]),
                "documents": list(design.sample.get(stratum, ())),
            }
            for stratum in sorted(design.frame)
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read_design(path: Path) -> tuple[Design, dict[str, Any]]:
    body = json.loads(path.read_text(encoding="utf-8"))
    strata = body.get("strata") or {}
    if not strata:
        raise DesignError(f"{path} holds no strata")
    frame = {stratum: list(row["frame"]) for stratum, row in strata.items()}
    sample = {stratum: list(row["documents"]) for stratum, row in strata.items() if row["documents"]}
    for stratum, docs in sample.items():
        stray = set(docs) - set(frame[stratum])
        if stray:
            raise DesignError(f"{path}: stratum {stratum} samples documents outside its frame: {sorted(stray)[:3]}")
    allocation = {stratum: len(docs) for stratum, docs in sample.items()}
    design = Design(frame, allocation, sample, int(body["seed"]), dict(body.get("rule") or {}))
    identity = {key: value for key, value in body.items() if key not in ("seed", "rule", "strata")}
    return design, identity
