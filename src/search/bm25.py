from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence

_TOKEN = re.compile(r"\w+")


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def document_frequency(documents: Iterable[Sequence[str]]) -> Counter[str]:
    return Counter(term for document in documents for term in set(document))


def scores(
    documents: Sequence[Sequence[str]],
    query_terms: Iterable[str],
    *,
    total: int | None = None,
    frequency: Mapping[str, int] | None = None,
    average_length: float | None = None,
    k1: float = 1.5,
    b: float = 0.75,
) -> list[float]:
    if not documents:
        return []
    terms = set(query_terms)
    count = total if total is not None else len(documents)
    df = frequency if frequency is not None else document_frequency(documents)
    average = average_length or (sum(len(d) for d in documents) / len(documents)) or 1.0
    out: list[float] = []
    for document in documents:
        counts = Counter(document)
        score = 0.0
        for term in terms:
            tf = counts.get(term, 0)
            if not tf:
                continue
            n = df.get(term, 0)
            idf = math.log(1 + (count - n + 0.5) / (n + 0.5))
            score += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(document) / average))
        out.append(score)
    return out
