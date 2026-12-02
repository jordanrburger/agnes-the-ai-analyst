from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

KINDS: tuple[str, ...] = ("number", "record", "list", "exact_list", "ranking", "claim", "missing_data", "refusal")
GRADER_VERSION: str = "2"

Outcome = Literal["answer", "refuse"]
AnswerGradeName = Literal["right", "wrong", "asked_back", "correctly_refused", "leak", "needs_review", "incomplete"]
PathGradeName = Literal["trusted", "sourced", "improvised", "none"]
PairAnswerGrade = AnswerGradeName | Literal["changed", "error", "skipped_budget", "cancelled", "skipped"]


@dataclass(frozen=True)
class ExpectedValue:
    label: str
    value: Decimal
    unit: str | None
    period: str | None
    tolerance: Decimal

    def to_json(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "value": str(self.value),
            "unit": self.unit,
            "period": self.period,
            "tolerance": str(self.tolerance),
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> ExpectedValue:
        return cls(
            label=str(data["label"]),
            value=Decimal(str(data["value"])),
            unit=data.get("unit"),
            period=data.get("period"),
            tolerance=Decimal(str(data.get("tolerance", "0"))),
        )


@dataclass(frozen=True)
class Checks:
    outcome: Outcome
    kind: str
    values: list[ExpectedValue] = field(default_factory=list)
    known_wrong: list[ExpectedValue] = field(default_factory=list)
    forbidden: list[str] = field(default_factory=list)
    statements: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "version": GRADER_VERSION,
            "outcome": self.outcome,
            "kind": self.kind,
            "values": [v.to_json() for v in self.values],
            "known_wrong": [v.to_json() for v in self.known_wrong],
            "forbidden": list(self.forbidden),
            "statements": list(self.statements),
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Checks:
        outcome = data.get("outcome")
        if outcome not in ("answer", "refuse"):
            raise ValueError(f"unknown outcome: {outcome!r}")
        kind = data.get("kind")
        if kind not in KINDS:
            raise ValueError(f"unknown kind: {kind!r}")
        return cls(
            outcome=outcome,
            kind=kind,
            values=[ExpectedValue.from_json(v) for v in data.get("values") or []],
            known_wrong=[ExpectedValue.from_json(v) for v in data.get("known_wrong") or []],
            forbidden=[str(x) for x in data.get("forbidden") or []],
            statements=[str(x) for x in data.get("statements") or []],
        )


@dataclass(frozen=True)
class DerivedChecks:
    checks: Checks
    summary: str


@dataclass(frozen=True)
class AnswerGrade:
    grade: AnswerGradeName
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PathGrade:
    grade: PathGradeName
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolResult:
    name: str
    args: dict[str, Any]
    ok: bool
    result_text: str
    ids: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Weights:
    trusted: float = 1.0
    sourced: float = 0.75
    improvised: float = 0.5
    wrong: float = 0.0

    @classmethod
    def from_mapping(cls, data: Mapping[str, object] | None) -> Weights:
        defaults = cls()
        if not data:
            return defaults
        values: dict[str, float] = {}
        for name in ("trusted", "sourced", "improvised", "wrong"):
            raw = data.get(name)
            values[name] = float(raw) if isinstance(raw, (int, float, str)) and raw != "" else getattr(defaults, name)
        return cls(**values)


@dataclass(frozen=True)
class PairResult:
    question_id: str
    persona_id: str
    outcome: Outcome
    points: float | None
    answer_grade: PairAnswerGrade
    path_grade: PathGradeName
    leak: bool
    steps: int
    cost_usd: Decimal


@dataclass(frozen=True)
class Breakdown:
    score: int | None
    complete: bool
    coverage: tuple[int, int]
    right: tuple[int, int]
    trusted: tuple[int, int]
    access: tuple[int, int]
    leaks: int
    median_steps: float | None
    cost_usd: Decimal
    cost_per_answer_usd: Decimal | None
    comparable_to: str | None
    change: int | None
    regressions: list[tuple[str, str]] = field(default_factory=list)
    fixes: list[tuple[str, str]] = field(default_factory=list)
