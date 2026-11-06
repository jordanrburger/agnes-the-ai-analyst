from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from statistics import median
from typing import Any

from src.corporate_memory.check_scoring import ARM_BASELINE, ARM_CANDIDATE

LONG_ANSWER_WORDS = 150
_TRAILER = re.compile(r"```(?:next_actions|sources)\b.*?(?:```|\Z)", re.DOTALL | re.IGNORECASE)
_WORD = re.compile(r"\S+")


def word_count(answer: str) -> int:
    return len(_WORD.findall(_TRAILER.sub("", answer)))


def _nearest_rank(sorted_values: list[int], share: float) -> int:
    return sorted_values[max(math.ceil(share * len(sorted_values)) - 1, 0)]


def arm_length(answers: Iterable[str]) -> dict[str, Any]:
    counts = sorted(word_count(a) for a in answers)
    if not counts:
        return {"answers": 0, "median_words": None, "p90_words": None, "share_long": None}
    return {
        "answers": len(counts),
        "median_words": median(counts),
        "p90_words": _nearest_rank(counts, 0.9),
        "share_long": round(sum(1 for c in counts if c > LONG_ANSWER_WORDS) / len(counts), 4),
    }


def answer_length(baseline: Iterable[str], candidate: Iterable[str]) -> dict[str, Any]:
    off, on = arm_length(baseline), arm_length(candidate)
    change = (
        round(on["median_words"] / off["median_words"] - 1, 4)
        if off["median_words"] and on["median_words"] is not None
        else None
    )
    return {ARM_BASELINE: off, ARM_CANDIDATE: on, "long_words": LONG_ANSWER_WORDS, "median_change": change}


def length_line(block: Mapping[str, Any]) -> str:
    off, on = block[ARM_BASELINE], block[ARM_CANDIDATE]
    change = "n/a" if block["median_change"] is None else f"{block['median_change']:+.0%}"
    return (
        f"- **Answer length (words, trailers excluded):** median {off['median_words']} → {on['median_words']} "
        f"({change}), p90 {off['p90_words']} → {on['p90_words']}, over {block['long_words']} words "
        f"{off['share_long']} → {on['share_long']}"
    )
