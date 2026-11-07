from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from scripts.eval.tool_chain import bare_name
from src.corporate_memory.check_scoring import ARM_BASELINE, ARM_CANDIDATE
from src.tool_call_capture import ToolCall

QUESTION_TOOL = "AskUserQuestion"
TAG_AMBIGUOUS = "ambiguous"
TAG_CLEAR = "clear"
ASK_TAGS = (TAG_AMBIGUOUS, TAG_CLEAR)
MAX_OPTIONS = 3
_RECOMMENDED = re.compile(r"\(recommended\)", re.IGNORECASE)


@dataclass(frozen=True)
class ChoiceAnswer:
    tag: str
    expected: str | None
    questions: tuple[Mapping[str, Any], ...]
    passed: bool | None
    failed: bool = False


def _plain(text: Any) -> str:
    return " ".join(_RECOMMENDED.sub("", str(text or "")).lower().split())


def options(question: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw = question.get("options")
    return [o for o in raw if isinstance(o, Mapping)] if isinstance(raw, list) else []


def offered_label(question: Mapping[str, Any], expected: str) -> str | None:
    wanted = _plain(expected)
    labels = [str(o.get("label") or "") for o in options(question)]
    exact = next((label for label in labels if _plain(label) == wanted), None)
    return exact or next((label for label in labels if wanted and wanted in _plain(label)), None)


def scripted_answers(questions: Sequence[Mapping[str, Any]], expected: str | None) -> dict[str, str] | None:
    if not expected:
        return None
    answers = {
        str(q["question"]): label
        for q in questions
        if isinstance(q.get("question"), str) and (label := offered_label(q, expected))
    }
    return answers or None


def asked_questions(calls: Iterable[ToolCall]) -> tuple[Mapping[str, Any], ...]:
    found: list[Mapping[str, Any]] = []
    for call in calls:
        if bare_name(call.name) != QUESTION_TOOL:
            continue
        raw = (call.arguments or {}).get("questions")
        found += [q for q in raw if isinstance(q, Mapping)] if isinstance(raw, list) else [{}]
    return tuple(found)


def _share(hits: int, total: int) -> float | None:
    return round(hits / total, 4) if total else None


def _well_formed(question: Mapping[str, Any]) -> tuple[bool, bool]:
    offered = options(question)
    described = bool(offered) and all(str(o.get("description") or "").strip() for o in offered)
    return 0 < len(offered) <= MAX_OPTIONS, described


def _pass_rate(answers: Sequence[ChoiceAnswer]) -> float | None:
    if any(a.failed or a.passed is None for a in answers):
        return None
    return _share(sum(1 for a in answers if a.passed), len(answers))


def arm_choices(answers: Iterable[ChoiceAnswer]) -> dict[str, Any]:
    answers = list(answers)
    done = [a for a in answers if not a.failed]
    asked = [a for a in done if a.questions]
    shapes = [[_well_formed(q) for q in a.questions] for a in asked]
    with_expected = [a for a in asked if a.expected]
    return {
        "runs": {tag: sum(1 for a in done if a.tag == tag) for tag in ASK_TAGS},
        "ask_rate": {
            tag: _share(sum(1 for a in asked if a.tag == tag), sum(1 for a in done if a.tag == tag)) for tag in ASK_TAGS
        },
        "asked": len(asked),
        "max_three": _share(sum(1 for s in shapes if all(ok for ok, _ in s)), len(asked)),
        "described": _share(sum(1 for s in shapes if all(d for _, d in s)), len(asked)),
        "expected_offered": _share(
            sum(1 for a in with_expected if any(offered_label(q, str(a.expected)) for q in a.questions)),
            len(with_expected),
        ),
        "failed": len(answers) - len(done),
        "pass_rate": _pass_rate(answers),
    }


def question_choices(baseline: Iterable[ChoiceAnswer], candidate: Iterable[ChoiceAnswer]) -> dict[str, Any]:
    return {ARM_BASELINE: arm_choices(baseline), ARM_CANDIDATE: arm_choices(candidate)}


def _pct(share: float | None) -> str:
    return "n/a" if share is None else f"{share:.0%}"


def choices_line(block: Mapping[str, Any]) -> str:
    off, on = block[ARM_BASELINE], block[ARM_CANDIDATE]
    rates = ", ".join(
        f"{tag} {_pct(off['ask_rate'][tag])} → {_pct(on['ask_rate'][tag])} over {on['runs'][tag]} runs"
        for tag in ASK_TAGS
    )
    return (
        f"- **Questions:** ask rate {rates}; of {on['asked']} candidate runs that asked, ≤{MAX_OPTIONS} options "
        f"{_pct(off['max_three'])} → {_pct(on['max_three'])}, every option described {_pct(off['described'])} → "
        f"{_pct(on['described'])}, expected reading offered {_pct(off['expected_offered'])} → "
        f"{_pct(on['expected_offered'])}; pass rate {_pct(off['pass_rate'])} → {_pct(on['pass_rate'])}; "
        f"{on['failed']} failed candidate runs"
    )
