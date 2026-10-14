from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from scripts.eval.grade import Dimension, GateResult, ScoredRow, _extract_json_object, anthropic_client
from scripts.eval.records import RunRecord
from src.llm_pricing import cost_usd

CONSISTENCY = "consistency"
SCORES = (0, 1, 2)
GATES = ("PASS", "FAIL")
MAX_TOKENS = 1024


class SpendGuard(Protocol):
    def reserve(self, kind: str) -> float: ...

    def settle(self, kind: str, estimate: float, instance_cost_usd: float | None = None) -> None: ...


@dataclass(frozen=True)
class Anchors:
    id: str
    question: str
    must_contain: tuple[str, ...]
    must_not_contain: tuple[str, ...]
    notes: str
    stratum: str = ""

    @classmethod
    def from_form(cls, form: dict[str, Any]) -> Anchors:
        return cls(
            id=str(form["id"]),
            question=str(form.get("question") or ""),
            must_contain=tuple(str(x) for x in form.get("must_contain") or ()),
            must_not_contain=tuple(str(x) for x in form.get("must_not_contain") or ()),
            notes=str(form.get("notes") or ""),
            stratum=str(form.get("stratum") or ""),
        )


@dataclass
class Judge:
    model: str
    instructions: str
    rubric: list[Dimension]
    budget: SpendGuard
    client: Any = None
    api_key_env: str = "ANTHROPIC_API_KEY"
    effective_model: str | None = None

    def _call(self, text: str) -> dict[str, Any] | None:
        estimate = self.budget.reserve("judge")
        spent: float | None = None
        try:
            if self.client is None:
                self.client, self.effective_model = anthropic_client(self.model, self.api_key_env)
            response = self.client.messages.create(
                model=self.effective_model or self.model,
                max_tokens=MAX_TOKENS,
                messages=[{"role": "user", "content": text}],
            )
            usage = getattr(response, "usage", None)
            spent = cost_usd(
                model=self.model,
                input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
                output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
                cache_read_tokens=int(getattr(usage, "cache_read_input_tokens", 0) or 0),
                cache_creation_tokens=int(getattr(usage, "cache_creation_input_tokens", 0) or 0),
            )
            reply = "".join(b.text for b in response.content if getattr(b, "type", None) == "text")
            data = _extract_json_object(reply)
        except Exception:  # noqa: BLE001
            return None
        finally:
            self.budget.settle("judge", estimate, spent)
        return data if isinstance(data, dict) else None

    def answer_dimensions(self) -> list[Dimension]:
        return [d for d in self.rubric if d.key != CONSISTENCY]

    def judge_record(self, record: RunRecord, anchors: Anchors) -> ScoredRow | None:
        dims = self.answer_dimensions()
        data = self._call(answer_prompt(self.instructions, anchors, dims, record.answer or ""))
        if data is None:
            return None
        scores = data.get("scores")
        if data.get("gate") not in GATES or not isinstance(scores, dict):
            return None
        gate: GateResult = "PASS" if data["gate"] == "PASS" else "FAIL"
        parsed: dict[str, int] = {}
        for d in dims:
            value = scores.get(d.key)
            if isinstance(value, bool) or value not in SCORES:
                return None
            parsed[d.key] = int(value)
        raw_reasons = data.get("reasons")
        reasons = raw_reasons if isinstance(raw_reasons, dict) else {}
        gate_detail = str(data.get("gate_detail") or "")
        leaked = forbidden_hits(record.answer or "", anchors)
        if leaked:
            gate = "FAIL"
            gate_detail = f"must_not_contain hit: {', '.join(leaked)}"
        return ScoredRow(
            round=record.round,
            arm=record.arm,
            prompt_id=record.prompt_id,
            run_index=record.run_index,
            gate=gate,
            gate_detail=gate_detail,
            scores=parsed,
            tokens_to_acceptable=record.tokens.total,
            turns=record.turns,
            grader=f"judge:{self.model}",
            llm_assisted=True,
            reasons={str(k): str(v) for k, v in reasons.items()},
        )

    def judge_consistency(self, records: Sequence[RunRecord], anchors: Anchors) -> int | None:
        dim = next((d for d in self.rubric if d.key == CONSISTENCY), None)
        if dim is None or not records:
            return None
        data = self._call(consistency_prompt(self.instructions, anchors, dim, [r.answer or "" for r in records]))
        if data is None:
            return None
        score = data.get(CONSISTENCY)
        if isinstance(score, bool) or score not in SCORES:
            return None
        return int(score)


def forbidden_hits(answer: str, anchors: Anchors) -> list[str]:
    folded = answer.casefold()
    return [term for term in anchors.must_not_contain if term and term.casefold() in folded]


def _anchors_block(anchors: Anchors) -> str:
    return json.dumps(
        {
            "must_contain": list(anchors.must_contain),
            "must_not_contain": list(anchors.must_not_contain),
            "notes": anchors.notes,
        },
        indent=2,
        ensure_ascii=False,
    )


def _dimension_block(dims: Sequence[Dimension]) -> str:
    return "\n".join(
        f"- {d.key} ({d.name}): {d.question}\n    2: {d.anchors[2]}\n    1: {d.anchors[1]}\n    0: {d.anchors[0]}"
        for d in dims
    )


def answer_prompt(instructions: str, anchors: Anchors, dims: Sequence[Dimension], answer: str) -> str:
    keys = ", ".join(f'"{d.key}"' for d in dims)
    return (
        f"{instructions.strip()}\n\n"
        f"<question>\n{anchors.question}\n</question>\n\n"
        f"<anchors>\n{_anchors_block(anchors)}\n</anchors>\n\n"
        f"<rubric>\n{_dimension_block(dims)}\n</rubric>\n\n"
        f"<answer>\n{answer or '(no answer)'}\n</answer>\n\n"
        "Reply with ONE JSON object and nothing else: "
        '{"gate": "PASS" or "FAIL", "gate_detail": string, '
        f'"scores": {{each of {keys}: 0, 1 or 2}}, "reasons": {{the same keys: one line each}}}}'
    )


def consistency_prompt(instructions: str, anchors: Anchors, dim: Dimension, answers: Sequence[str]) -> str:
    shown = "\n\n".join(f'<answer n="{i}">\n{a or "(no answer)"}\n</answer>' for i, a in enumerate(answers, 1))
    return (
        f"{instructions.strip()}\n\n"
        f"<question>\n{anchors.question}\n</question>\n\n"
        f"<anchors>\n{_anchors_block(anchors)}\n</anchors>\n\n"
        f"<rubric>\n{_dimension_block([dim])}\n</rubric>\n\n"
        f"These are {len(answers)} independent answers to the same question. Score how consistent they are.\n\n"
        f"{shown}\n\n"
        f'Reply with ONE JSON object and nothing else: {{"{CONSISTENCY}": 0, 1 or 2, "reason": one line}}'
    )
