from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

import httpx

from scripts.bench_memory import agnes
from scripts.eval.judge import SpendGuard
from scripts.eval.records import RunRecord, TokenCounts
from src.llm_pricing import cost_usd

AGNES_ARMS = frozenset({"A4", "A4g-"})
SPEND_KIND = {"A4": "relay", "A4g-": "relay", "A3r": "answer", "A0": "answer", "A3": "answer"}


def anthropic_cost_usd(record: RunRecord, model: str) -> float:
    t = record.tokens
    return cost_usd(
        model=model,
        input_tokens=t.input_tokens or 0,
        output_tokens=t.output_tokens or 0,
        cache_read_tokens=t.cache_read_tokens or 0,
        cache_creation_tokens=t.cache_creation_tokens or 0,
    )


def _sum(rows: Sequence[dict], key: str) -> int:
    return sum(int(r.get(key) or 0) for r in rows)


@dataclass
class AgnesLedger:
    admin: agnes.Admin
    answer_model: str
    budget: SpendGuard
    sleep: Callable[[float], None] = time.sleep
    pending: list[tuple[RunRecord, float]] = field(default_factory=list)
    finished_at: float = 0.0

    def hold(self, record: RunRecord, estimate: float) -> None:
        self.pending.append((record, estimate))
        self.finished_at = time.monotonic()

    def settle(self) -> list[RunRecord]:
        if not self.pending:
            return []
        if any((r.raw or {}).get("session_id") for r, _ in self.pending):
            self.sleep(max(0.0, agnes.LEDGER_FLUSH_S - (time.monotonic() - self.finished_at)))
        settled = [self._settle_one(record, estimate) for record, estimate in self.pending]
        self.pending = []
        return settled

    def _settle_one(self, record: RunRecord, estimate: float) -> RunRecord:
        raw = dict(record.raw or {})
        session_id = raw.get("session_id")
        if not session_id:
            self.budget.settle("relay", estimate)
            return record
        try:
            rows = self.admin.session_rows(str(session_id))
        except httpx.HTTPError as exc:
            self.budget.settle("relay", estimate, estimate)
            return replace(record, errors=[*record.errors, f"cannot read llm_calls for {session_id}: {exc}"])
        spent = round(sum(float(r.get("cost_usd") or 0) for r in rows), 6)
        self.budget.settle("relay", estimate, spent)
        calls = [r for r in rows if r.get("workload") not in agnes.SIDE_WORKLOADS]
        models = agnes.turn_models(calls)
        raw |= {"models": models, "cost_usd": spent}
        errors = list(record.errors)
        wrong = [m for m in models if not agnes.is_model(m, self.answer_model)]
        if wrong:
            errors.append(f"answered by {', '.join(wrong)}, not the locked answer model {self.answer_model}")
        elif not models:
            errors.append("no llm_calls rows for the session after the ledger's flush window; model unknown")
        failure = agnes.turn_failure(calls)
        if failure:
            errors.append(f"the session's last model call did not complete ({failure})")
        tokens = TokenCounts(
            input_tokens=_sum(calls, "input_tokens"),
            output_tokens=_sum(calls, "output_tokens"),
            cache_read_tokens=_sum(calls, "cache_read_tokens"),
            cache_creation_tokens=_sum(calls, "cache_creation_tokens"),
        )
        return replace(record, raw=raw, errors=errors, tokens=tokens)
