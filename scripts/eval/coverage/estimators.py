from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

Z95 = 1.959964


@dataclass(frozen=True)
class Estimate:
    value: float
    se: float
    n_eff: float
    low: float
    high: float
    stated: float

    def complement(self) -> Estimate:
        return Estimate(1 - self.value, self.se, self.n_eff, 1 - self.high, 1 - self.low, self.stated)

    def covers(self, truth: float) -> bool:
        return self.low <= truth <= self.high

    def as_dict(self) -> dict[str, float]:
        return {
            "value": round(self.value, 5),
            "se": round(self.se, 5),
            "n_eff": round(self.n_eff, 1),
            "low": round(self.low, 5),
            "high": round(self.high, 5),
            "stated": round(self.stated, 1),
        }


def _beta_fraction(a: float, b: float, x: float) -> float:
    tiny = 1e-300
    c, d = 1.0, 1 - (a + b) * x / (a + 1)
    d = 1 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 500):
        for numerator in (
            m * (b - m) * x / ((a - 1 + 2 * m) * (a + 2 * m)),
            -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 1 + 2 * m)),
        ):
            d = 1 + numerator * d
            d = 1 / (d if abs(d) > tiny else tiny)
            c = 1 + numerator / c
            c = c if abs(c) > tiny else tiny
            h *= d * c
        if abs(d * c - 1) < 1e-10:
            break
    return h


def beta_cdf(x: float, a: float, b: float) -> float:
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1) / (a + b + 2):
        return front * _beta_fraction(a, b, x) / a
    return 1 - front * _beta_fraction(b, a, 1 - x) / b


def beta_quantile(p: float, a: float, b: float) -> float:
    low, high = 0.0, 1.0
    for _ in range(50):
        mid = (low + high) / 2
        if beta_cdf(mid, a, b) < p:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def korn_graubard(p: float, n: float, alpha: float = 0.05) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 1.0
    x = p * n
    low = 0.0 if x <= 0 else beta_quantile(alpha / 2, x, n - x + 1)
    high = 1.0 if x >= n else beta_quantile(1 - alpha / 2, x + 1, n - x)
    return low, high


def ratio_estimate(
    x: Mapping[str, np.ndarray], y: Mapping[str, np.ndarray], population: Mapping[str, int], z: float = Z95
) -> Estimate | None:
    num = den = 0.0
    for stratum, ys in y.items():
        n = len(ys)
        if n == 0:
            continue
        weight = population[stratum] / n
        num += weight * float(x[stratum].sum())
        den += weight * float(ys.sum())
    if den <= 0:
        return None
    ratio = num / den
    variance = 0.0
    stated = 0.0
    for stratum, ys in y.items():
        n = len(ys)
        stated += float(ys.sum())
        if n < 2:
            continue
        big_n = population[stratum]
        residual = x[stratum] - ratio * ys
        variance += big_n * big_n * (1 - n / big_n) * float(residual.var(ddof=1)) / n
    se = math.sqrt(variance) / den
    n_eff = ratio * (1 - ratio) / (se * se) if se > 0 else stated
    n_eff = min(max(n_eff, 1.0), stated)
    low, high = korn_graubard(ratio, n_eff)
    return Estimate(ratio, se, n_eff, low, high, stated)


def _log_pmf(i: int, n: int, p: float) -> float:
    if p <= 0:
        return 0.0 if i == 0 else -math.inf
    if p >= 1:
        return 0.0 if i == n else -math.inf
    return math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * math.log(p) + (n - i) * math.log1p(-p)


def binomial_cdf(x: int, n: int, p: float) -> float:
    return min(1.0, sum(math.exp(_log_pmf(i, n, p)) for i in range(x + 1)))


def clopper_pearson_upper(x: int, n: int, alpha: float = 0.05) -> float:
    if n <= 0:
        return 1.0
    if x >= n:
        return 1.0
    low, high = x / n, 1.0
    for _ in range(80):
        mid = (low + high) / 2
        if binomial_cdf(x, n, mid) > alpha:
            low = mid
        else:
            high = mid
    return high


@dataclass(frozen=True)
class MergeBound:
    checks: int
    different: int
    rate: float
    upper: float

    def as_dict(self) -> dict[str, float | int]:
        return {
            "checks": self.checks,
            "different": self.different,
            "rate": round(self.rate, 5),
            "upper": round(self.upper, 5),
        }


def false_merge_bound(different: int, checks: int, alpha: float = 0.05) -> MergeBound:
    rate = different / checks if checks else 0.0
    return MergeBound(checks, different, rate, clopper_pearson_upper(different, checks, alpha))


def draw_pair_checks(
    mentions: Sequence[tuple[str, str]], rng: np.random.Generator, n: int
) -> list[tuple[tuple[str, str], tuple[str, str]]]:
    by_node: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for mention in mentions:
        by_node[mention[1]].append(mention)
    pairs = []
    for i in rng.integers(0, len(mentions), size=n):
        first = mentions[int(i)]
        pool = by_node[first[1]]
        pairs.append((first, pool[int(rng.integers(0, len(pool)))]))
    return pairs


@dataclass(frozen=True)
class PhaseTwoDoc:
    stratum: str
    a_found: float
    a_missed: float
    joint: Mapping[str, tuple[float, float, float]] | None


def _two_phase_point(docs: Sequence[PhaseTwoDoc], population: Mapping[str, int]) -> float | None:
    phase_one: dict[str, int] = defaultdict(int)
    phase_two: dict[str, int] = defaultdict(int)
    for doc in docs:
        phase_one[doc.stratum] += 1
        phase_two[doc.stratum] += doc.joint is not None
    found = missed = 0.0
    both: dict[str, float] = defaultdict(float)
    b_only: dict[str, float] = defaultdict(float)
    for doc in docs:
        weight = population[doc.stratum] / phase_one[doc.stratum]
        found += weight * doc.a_found
        missed += weight * doc.a_missed
        if doc.joint is None:
            continue
        weight_two = population[doc.stratum] / phase_two[doc.stratum]
        for cell in ("found", "missed"):
            ab, _, b = doc.joint[cell]
            both[cell] += weight_two * ab
            b_only[cell] += weight_two * b
    capture = {cell: both[cell] / (both[cell] + b_only[cell]) if both[cell] + b_only[cell] else 1.0 for cell in both}
    capture_found, capture_missed = capture.get("found", 1.0), capture.get("missed", 1.0)
    if capture_found <= 0 or capture_missed <= 0:
        return None
    total_found = found / capture_found
    total = total_found + missed / capture_missed
    return total_found / total if total else None


@dataclass(frozen=True)
class TwoPhase:
    naive: float
    corrected: float
    low: float
    high: float
    capture_found: float
    capture_missed: float
    agreement: float

    def as_dict(self) -> dict[str, float]:
        return {key: round(value, 5) for key, value in self.__dict__.items()}


def two_phase(
    docs: Sequence[PhaseTwoDoc], population: Mapping[str, int], rng: np.random.Generator, replicates: int = 1000
) -> TwoPhase | None:
    point = _two_phase_point(docs, population)
    if point is None:
        return None
    phase_one: dict[str, int] = defaultdict(int)
    for doc in docs:
        phase_one[doc.stratum] += 1
    naive_found = sum(population[d.stratum] / phase_one[d.stratum] * d.a_found for d in docs)
    naive_all = sum(population[d.stratum] / phase_one[d.stratum] * (d.a_found + d.a_missed) for d in docs)
    cells = {cell: [0.0, 0.0, 0.0] for cell in ("found", "missed")}
    for doc in docs:
        for cell, values in (doc.joint or {}).items():
            for i, value in enumerate(values):
                cells[cell][i] += value
    capture = {
        cell: values[0] / (values[0] + values[2]) if values[0] + values[2] else 1.0 for cell, values in cells.items()
    }
    ab = sum(values[0] for values in cells.values())
    disagree = sum(values[1] + values[2] for values in cells.values())
    agreement = 2 * ab / (2 * ab + disagree) if ab + disagree else 1.0
    by_stratum: dict[str, list[PhaseTwoDoc]] = defaultdict(list)
    for doc in docs:
        by_stratum[doc.stratum].append(doc)
    replicate_values = []
    for _ in range(replicates):
        resampled: list[PhaseTwoDoc] = []
        for group in by_stratum.values():
            resampled.extend(group[int(i)] for i in rng.integers(0, len(group), size=len(group)))
        if not any(doc.joint is not None for doc in resampled):
            continue
        replicate = _two_phase_point(resampled, population)
        if replicate is not None:
            replicate_values.append(replicate)
    if not replicate_values:
        low = high = point
    else:
        low, high = (float(v) for v in np.percentile(replicate_values, [2.5, 97.5]))
    return TwoPhase(
        naive_found / naive_all if naive_all else 0.0,
        point,
        low,
        high,
        capture["found"],
        capture["missed"],
        agreement,
    )
