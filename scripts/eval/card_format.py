from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from app.chat.answer_card import parse_card
from src.corporate_memory.check_scoring import ARM_BASELINE, ARM_CANDIDATE

_TRAILER = re.compile(r"```(?:next_actions|sources)\b.*?(?:```|\Z)", re.DOTALL | re.IGNORECASE)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=\S)")
_HEADING = re.compile(r"^\s*#{1,6}\s")
_MARKDOWN = re.compile(r"[*_`>]")
_LINK = re.compile(r"\[([^\]\n]*)\]\((?:[^()\n]|\([^()\n]*\))*\)")
_LIST_MARKER = re.compile(r"^\s*(?:\d+[.)]|[-*+•])\s+")
_QUANTITY = re.compile(
    r"(?<![\w.,])([-+−]?)[$€£¥]?(\d[\d,]*(?:\.\d+)?)\s?(thousand|million|billion|bn|k|m|b)?\b", re.IGNORECASE
)
_SCALE = {"thousand": 1e3, "k": 1e3, "million": 1e6, "m": 1e6, "billion": 1e9, "bn": 1e9, "b": 1e9}


@dataclass(frozen=True)
class CardAnswer:
    figure: str | None
    answer: str
    passed: bool | None
    failed: bool = False


def first_sentence(answer: str) -> str:
    lines = _TRAILER.sub("", answer).splitlines()
    paragraph: list[str] = []
    for line in lines:
        if _HEADING.match(line):
            if paragraph:
                break
            continue
        if not line.strip():
            if paragraph:
                break
            continue
        paragraph.append(_LIST_MARKER.sub("", line).strip())
    prose = _MARKDOWN.sub("", _LINK.sub(r"\1", " ".join(paragraph)))
    return _SENTENCE_END.split(prose, maxsplit=1)[0]


def quantities(text: str) -> list[float]:
    found = []
    for sign, digits, scale in _QUANTITY.findall(text):
        value = float(digits.replace(",", "")) * _SCALE.get(scale.lower(), 1.0)
        found.append(-value if sign in ("-", "−") else value)
    return found


def _same(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


def figure_matches(value: str, figure: str) -> bool:
    expected, headline = quantities(figure), quantities(value)
    return bool(expected) and bool(headline) and _same(headline[0], expected[0])


def value_leads(value: str, answer: str) -> bool:
    headline = quantities(value)
    return bool(headline) and any(_same(found, headline[0]) for found in quantities(first_sentence(answer)))


def _share(hits: int, total: int) -> float | None:
    return round(hits / total, 4) if total else None


def _pass_rate(answers: list[CardAnswer]) -> float | None:
    if any(a.failed or a.passed is None for a in answers):
        return None
    return _share(sum(1 for a in answers if a.passed), len(answers))


def arm_card(answers: Iterable[CardAnswer]) -> dict[str, Any]:
    answers = list(answers)
    number = [(a, None if a.failed else parse_card(a.answer)) for a in answers if a.figure]
    other = [a for a in answers if not a.figure]
    compliant = sum(1 for a, card in number if card is not None and value_leads(card.value, a.answer))
    figure_ok = sum(1 for a, card in number if card is not None and a.figure and figure_matches(card.value, a.figure))
    wrong = sum(1 for a in other if not a.failed and parse_card(a.answer) is not None)
    return {
        "number_answers": len(number),
        "compliance": _share(compliant, len(number)),
        "figure_match": _share(figure_ok, len(number)),
        "other_answers": len(other),
        "wrong_card": _share(wrong, len(other)),
        "failed": sum(1 for a in answers if a.failed),
        "ungraded": sum(1 for a in answers if not a.failed and a.passed is None),
        "pass_rate": _pass_rate(answers),
        "number_pass_rate": _pass_rate([a for a, _ in number]),
    }


def card_format(baseline: Iterable[CardAnswer], candidate: Iterable[CardAnswer], *, drop_bar: float) -> dict[str, Any]:
    off, on = arm_card(baseline), arm_card(candidate)
    change = (
        round(on["pass_rate"] - off["pass_rate"], 4)
        if off["pass_rate"] is not None and on["pass_rate"] is not None
        else None
    )
    return {
        ARM_BASELINE: off,
        ARM_CANDIDATE: on,
        "pass_rate_change": change,
        "drop_bar": drop_bar,
        "correctness_kept": None if change is None else change >= -drop_bar,
    }


def _pct(share: float | None) -> str:
    return "n/a" if share is None else f"{share:.0%}"


def card_line(block: Mapping[str, Any]) -> str:
    off, on = block[ARM_BASELINE], block[ARM_CANDIDATE]
    kept = {True: "kept", False: "dropped", None: "unknown"}[block["correctness_kept"]]
    return (
        f"- **Answer card:** compliance {_pct(off['compliance'])} → {_pct(on['compliance'])} "
        f"over {on['number_answers']} number answers, figure match {_pct(off['figure_match'])} → "
        f"{_pct(on['figure_match'])}, wrong card {_pct(off['wrong_card'])} → {_pct(on['wrong_card'])} "
        f"over {on['other_answers']} other answers; pass rate {_pct(off['pass_rate'])} → {_pct(on['pass_rate'])} "
        f"({kept}, bar -{block['drop_bar']:.0%}); {on['failed']} failed and {on['ungraded']} ungraded candidate answers"
    )
