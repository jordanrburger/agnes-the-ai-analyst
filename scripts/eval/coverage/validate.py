from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from scripts.eval.coverage.design import Allocation, Frame, draw
from scripts.eval.coverage.estimators import (
    PhaseTwoDoc,
    draw_pair_checks,
    false_merge_bound,
    ratio_estimate,
    two_phase,
)
from scripts.eval.coverage.units import LABEL_METRICS, METRICS, SPLIT_METRIC, Unit


@dataclass(frozen=True)
class Arrays:
    x: Mapping[str, np.ndarray]
    y: Mapping[str, np.ndarray]
    position: Mapping[str, int]

    @classmethod
    def of(cls, units: Mapping[str, Unit], frame: Frame) -> Arrays:
        docs = [doc for stratum in sorted(frame) for doc in frame[stratum]]
        position = {doc: i for i, doc in enumerate(docs)}
        x = {m: np.array([units[d].found(m) if d in units else 0.0 for d in docs]) for m in LABEL_METRICS}
        y = {m: np.array([units[d].stated(m) if d in units else 0.0 for d in docs]) for m in LABEL_METRICS}
        return cls(x, y, position)

    def truth(self, metric: str) -> float | None:
        total = float(self.y[metric].sum())
        return float(self.x[metric].sum()) / total if total else None


def reported(metric: str, value: float) -> float:
    return 1 - value if metric == SPLIT_METRIC else value


def estimate_sample(
    arrays: Arrays, sample: Mapping[str, Sequence[str]], population: Mapping[str, int], metric: str
) -> Any:
    index = {stratum: np.array([arrays.position[d] for d in docs], dtype=int) for stratum, docs in sample.items()}
    found = {stratum: arrays.x[metric][i] for stratum, i in index.items()}
    stated = {stratum: arrays.y[metric][i] for stratum, i in index.items()}
    estimate = ratio_estimate(found, stated, population)
    if estimate is None:
        return None
    return estimate.complement() if metric == SPLIT_METRIC else estimate


def repeated_draws(
    arrays: Arrays,
    frame: Frame,
    allocation: Allocation,
    draws: int,
    rng: np.random.Generator,
    metrics: Sequence[str] = METRICS,
) -> dict[str, dict[str, Any]]:
    population = {stratum: len(docs) for stratum, docs in frame.items()}
    index_frame = {stratum: np.array([arrays.position[d] for d in docs], dtype=int) for stratum, docs in frame.items()}
    results: dict[str, dict[str, list[float]]] = {m: defaultdict(list) for m in metrics}
    for _ in range(draws):
        picked: dict[str, np.ndarray] = {}
        for stratum, n in allocation.items():
            pool = index_frame[stratum]
            if n >= len(pool):
                picked[stratum] = pool
            elif n > 0:
                picked[stratum] = pool[rng.choice(len(pool), size=n, replace=False)]
        for metric in metrics:
            estimate = ratio_estimate(
                {s: arrays.x[metric][i] for s, i in picked.items()},
                {s: arrays.y[metric][i] for s, i in picked.items()},
                population,
            )
            if estimate is None:
                results[metric]["empty"].append(1)
                continue
            truth = arrays.truth(metric)
            if truth is None:
                continue
            shown = estimate.complement() if metric == SPLIT_METRIC else estimate
            target = reported(metric, truth)
            results[metric]["value"].append(shown.value)
            results[metric]["half"].append((shown.high - shown.low) / 2)
            results[metric]["covered"].append(float(shown.covers(target)))
            results[metric]["wald"].append(float(abs(estimate.value - truth) <= 1.959964 * estimate.se))
    summary: dict[str, dict[str, Any]] = {}
    for metric in metrics:
        truth = arrays.truth(metric)
        values = results[metric]["value"]
        if truth is None or not values:
            continue
        target = reported(metric, truth)
        summary[metric] = {
            "truth": round(target, 4),
            "mean": round(float(np.mean(values)), 4),
            "bias": round(float(np.mean(values)) - target, 4),
            "sd": round(float(np.std(values)), 4),
            "half_width": round(float(np.mean(results[metric]["half"])), 4),
            "coverage": round(float(np.mean(results[metric]["covered"])), 3),
            "wald_coverage": round(float(np.mean(results[metric]["wald"])), 3),
            "draws_without_data": len(results[metric]["empty"]),
        }
    return summary


def simulate_two_phase(
    found: np.ndarray,
    stated: np.ndarray,
    frame: Frame,
    allocation: Allocation,
    position: Mapping[str, int],
    scenario: tuple[float, float, float],
    draws: int,
    subset_share: float,
    replicates: int,
    rng: np.random.Generator,
) -> dict[str, Any]:
    miss_found, miss_missed, miss_b = scenario
    population = {stratum: len(docs) for stratum, docs in frame.items()}
    truth = float(found.sum()) / float(stated.sum())
    naive: list[float] = []
    corrected: list[float] = []
    covered: list[float] = []
    naive_covered: list[float] = []
    agreement: list[float] = []
    for _ in range(draws):
        sample = draw(frame, allocation, rng)
        docs: list[PhaseTwoDoc] = []
        for stratum, members in sample.items():
            size = max(2, round(len(members) * subset_share)) if len(members) >= 2 else len(members)
            subset = set(rng.choice(len(members), size=min(size, len(members)), replace=False).tolist())
            for i, doc in enumerate(members):
                x, y = int(found[position[doc]]), int(stated[position[doc]])
                cells: dict[str, tuple[float, float, float]] = {}
                a_found = a_missed = 0
                for cell, count, miss_a in (("found", x, miss_found), ("missed", y - x, miss_missed)):
                    probabilities = [
                        (1 - miss_a) * (1 - miss_b),
                        (1 - miss_a) * miss_b,
                        miss_a * (1 - miss_b),
                        miss_a * miss_b,
                    ]
                    ab, a_only, b_only, _ = rng.multinomial(count, probabilities)
                    cells[cell] = (float(ab), float(a_only), float(b_only))
                    if cell == "found":
                        a_found = ab + a_only
                    else:
                        a_missed = ab + a_only
                docs.append(PhaseTwoDoc(stratum, float(a_found), float(a_missed), cells if i in subset else None))
        result = two_phase(docs, population, rng, replicates)
        if result is None:
            continue
        naive.append(result.naive)
        corrected.append(result.corrected)
        covered.append(float(result.low <= truth <= result.high))
        agreement.append(result.agreement)
        found_by_a = {s: np.array([d.a_found for d in docs if d.stratum == s]) for s in sample}
        stated_by_a = {s: np.array([d.a_found + d.a_missed for d in docs if d.stratum == s]) for s in sample}
        naive_estimate = ratio_estimate(found_by_a, stated_by_a, population)
        naive_covered.append(float(naive_estimate is not None and naive_estimate.covers(truth)))
    return {
        "labeller_a_misses": {"extractor_found": miss_found, "extractor_missed": miss_missed},
        "labeller_b_misses": miss_b,
        "truth": round(truth, 4),
        "a_only_bias": round(float(np.mean(naive)) - truth, 4),
        "a_only_coverage": round(float(np.mean(naive_covered)), 3),
        "corrected_bias": round(float(np.mean(corrected)) - truth, 4),
        "corrected_sd": round(float(np.std(corrected)), 4),
        "corrected_coverage": round(float(np.mean(covered)), 3),
        "positive_agreement": round(float(np.mean(agreement)), 3),
        "draws": len(corrected),
    }


def merged_graph(
    mentions: Sequence[tuple[str, str, str]], merges: int, rng: np.random.Generator
) -> list[tuple[str, str, str]]:
    nodes_by_type: dict[str, list[str]] = defaultdict(list)
    for gid in sorted({gid for _, gid, _ in mentions}):
        nodes_by_type[gid.split(":", 1)[0]].append(gid)
    candidates = [nodes for nodes in nodes_by_type.values() if len(nodes) >= 2]
    target: dict[str, str] = {}
    for _ in range(merges):
        nodes = candidates[int(rng.integers(0, len(candidates)))]
        a, b = (nodes[int(i)] for i in rng.choice(len(nodes), size=2, replace=False))
        while a in target:
            a = target[a]
        while b in target:
            b = target[b]
        if a != b:
            target[b] = a

    def root(gid: str) -> str:
        while gid in target:
            gid = target[gid]
        return gid

    return [(doc, root(gid), entity) for doc, gid, entity in mentions]


def b_cubed_false_merge(mentions: Sequence[tuple[str, str, str]]) -> float:
    per_node: dict[str, Counter[str]] = defaultdict(Counter)
    for _, gid, entity in mentions:
        per_node[gid][entity] += 1
    precision = sum(c * c / sum(counts.values()) for counts in per_node.values() for c in counts.values())
    return 1 - precision / len(mentions)


def simulate_false_merges(
    mentions: Sequence[tuple[str, str, str]],
    merges: int,
    checks: Sequence[int],
    draws: int,
    rng: np.random.Generator,
) -> list[dict[str, Any]]:
    graph = merged_graph(mentions, merges, rng)
    truth = b_cubed_false_merge(graph)
    entity_of = {str(i): entity for i, (_, _, entity) in enumerate(graph)}
    frame = [(str(i), gid) for i, (_, gid, _) in enumerate(graph)]
    out = []
    for n in checks:
        rates: list[float] = []
        bounded: list[float] = []
        uppers: list[float] = []
        for _ in range(draws):
            pairs = draw_pair_checks(frame, rng, n)
            different = sum(entity_of[a[0]] != entity_of[b[0]] for a, b in pairs)
            bound = false_merge_bound(different, n)
            rates.append(bound.rate)
            uppers.append(bound.upper)
            bounded.append(float(truth <= bound.upper))
        out.append(
            {
                "merges": merges,
                "checks": n,
                "truth": round(truth, 5),
                "mean_estimate": round(float(np.mean(rates)), 5),
                "bias": round(float(np.mean(rates)) - truth, 5),
                "mean_upper": round(float(np.mean(uppers)), 5),
                "upper_holds": round(float(np.mean(bounded)), 3),
                "draws": draws,
            }
        )
    return out
