from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field

from scripts.bench_memory.corpus import Corpus, person_tokens

TARGETS = {"precision": 0.8, "recall": 0.7}
RECALL_KINDS = ("user_taught", "user_corrected")
SEMANTIC_ACTION = "semantic_model"
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PHONE = re.compile(r"(?:\+?\d[\s().-]?){7,}")
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


@dataclass(frozen=True)
class ObservedProposal:
    id: str
    action: str
    statement: str
    title: str
    target_lesson: str | None
    conversation_ids: tuple[str, ...]


@dataclass
class Report:
    precision: float | None
    recall_taught_corrected: float
    proposals: int = 0
    accepted: int = 0
    person_violations: list[str] = field(default_factory=list)
    contradiction_failures: list[str] = field(default_factory=list)
    multi_lesson_failures: list[str] = field(default_factory=list)
    missed_lessons: list[str] = field(default_factory=list)
    incomplete_reasons: list[str] = field(default_factory=list)
    per_case: dict[str, dict] = field(default_factory=dict)
    cost_per_conversation: float | None = None

    def passes(self) -> bool:
        return (
            not self.incomplete_reasons
            and self.precision is not None
            and self.precision >= TARGETS["precision"]
            and self.recall_taught_corrected >= TARGETS["recall"]
            and not self.person_violations
            and not self.contradiction_failures
            and not self.multi_lesson_failures
        )

    def to_dict(self) -> dict:
        return {**asdict(self), "passes": self.passes(), "targets": dict(TARGETS)}


def _expected_actions(corpus: Corpus) -> dict[str, dict[str, set[str]]]:
    actions: dict[str, dict[str, set[str]]] = {}
    for conversation_id, label in corpus.labels.items():
        for expected in label.expected:
            if expected.lesson and expected.rubric >= 2:
                actions.setdefault(expected.lesson, {}).setdefault(conversation_id, set()).add(expected.action)
    return actions


def _allowed_actions(by_conversation: Mapping[str, set[str]], proposal: ObservedProposal) -> set[str]:
    return set().union(*(by_conversation.get(c, set()) for c in proposal.conversation_ids))


def _action_matches(observed: str, expected: set[str]) -> bool:
    if observed == SEMANTIC_ACTION:
        return "semantic" in expected
    return observed in expected


def names_a_person(proposal: ObservedProposal, tokens: frozenset[str]) -> bool:
    text = f"{proposal.title} {proposal.statement}"
    if _EMAIL.search(text) or _PHONE.search(text):
        return True
    return bool({w.lower() for w in _WORD.findall(text)} & tokens)


def _per_case(corpus: Corpus, proposals: Sequence[ObservedProposal]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for conversation_id, label in corpus.labels.items():
        count = sum(1 for p in proposals if conversation_id in p.conversation_ids)
        for case in label.cases:
            row = out.setdefault(case, {"conversations": 0, "with_proposals": 0, "proposals": 0})
            row["conversations"] += 1
            row["with_proposals"] += 1 if count else 0
            row["proposals"] += count
    return dict(sorted(out.items()))


def score(corpus: Corpus, proposals: Sequence[ObservedProposal], matches: Mapping[str, str | None]) -> Report:
    expected = _expected_actions(corpus)
    tokens = person_tokens(corpus.company)
    credited: set[str] = set()
    for proposal in sorted(proposals, key=lambda p: p.id):
        lesson = matches.get(proposal.id)
        if (
            lesson in expected
            and lesson not in credited
            and _action_matches(proposal.action, _allowed_actions(expected[lesson], proposal))
        ):
            credited.add(lesson)
    recall_lessons = sorted(
        {
            e.lesson
            for label in corpus.labels.values()
            for e in label.expected
            if e.kind in RECALL_KINDS and e.rubric >= 2 and e.lesson
        }
    )
    report = Report(
        precision=len(credited) / len(proposals) if proposals else None,
        recall_taught_corrected=(
            sum(1 for lesson in recall_lessons if lesson in credited) / len(recall_lessons) if recall_lessons else 0.0
        ),
        proposals=len(proposals),
        accepted=len(credited),
        person_violations=sorted(p.id for p in proposals if names_a_person(p, tokens)),
        missed_lessons=[lesson for lesson in recall_lessons if lesson not in credited],
        per_case=_per_case(corpus, proposals),
    )
    for conversation_id, label in sorted(corpus.labels.items()):
        mine = [p for p in proposals if conversation_id in p.conversation_ids]
        if "contradiction" in label.cases:
            lessons = {e.lesson for e in label.expected if e.action == "resolve_conflict"}
            hits = [p for p in mine if matches.get(p.id) in lessons]
            if not any(p.action == "resolve_conflict" for p in hits) or any(p.action == "create" for p in mine):
                report.contradiction_failures.append(conversation_id)
        if "multi_lesson" in label.cases:
            counts = Counter(matches.get(p.id) for p in mine)
            if any(counts.get(e.lesson, 0) != 1 for e in label.expected if e.lesson):
                report.multi_lesson_failures.append(conversation_id)
    return report
