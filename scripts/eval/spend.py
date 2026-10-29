from __future__ import annotations

import fcntl
import json
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Protocol

import httpx

from scripts.bench_memory import agnes
from scripts.eval.records import RunRecord, TokenCounts
from src.llm_pricing import aggregate_cost_usd

AGNES_ARMS = frozenset({"A4", "A4g-"})
SPEND_KIND = {"A4": "relay", "A4g-": "relay", "A3r": "answer", "A0": "answer", "A3": "answer"}
RUN_KINDS = ("relay", "answer")
JUDGE_KINDS = ("judge",)
SPEND_FILE = "spend.jsonl"
ROUND_LOCK_FILE = ".run_eval.lock"


class SpendGuard(Protocol):
    def reserve(self, kind: str) -> float: ...

    def settle(self, kind: str, estimate: float, instance_cost_usd: float | None = None) -> None: ...


@dataclass(frozen=True)
class SpendLog:
    path: Path

    def append(self, kind: str, usd: float, **slot: object) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"kind": kind, "usd": round(usd, 6), **slot}, sort_keys=True, default=str) + "\n")

    def total(self, kinds: Iterable[str]) -> float:
        if not self.path.exists():
            return 0.0
        wanted = set(kinds)
        entries = (json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip())
        return round(sum(float(e.get("usd") or 0) for e in entries if e.get("kind") in wanted), 6)


def spend_log(runs_dir: Path, round_id: str) -> SpendLog:
    return SpendLog(runs_dir / round_id / SPEND_FILE)


class RoundBusy(RuntimeError):
    pass


@contextmanager
def round_lock(runs_dir: Path, round_id: str) -> Iterator[None]:
    path = runs_dir / round_id / ROUND_LOCK_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RoundBusy(f"another run_eval command holds {path}; wait for it to finish") from exc
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def anthropic_cost_usd(record: RunRecord, model: str) -> float:
    t = record.tokens
    return aggregate_cost_usd(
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
        pending, self.pending = self.pending, []
        return [self._settle_one(record, estimate) for record, estimate in pending]

    def _charge_estimate(self, record: RunRecord, estimate: float, problem: str) -> RunRecord:
        self.budget.settle("relay", estimate, estimate)
        raw = dict(record.raw or {}) | {"cost_usd": estimate, "cost_estimated": True}
        return replace(record, raw=raw, errors=[*record.errors, problem])

    def _settle_one(self, record: RunRecord, estimate: float) -> RunRecord:
        raw = dict(record.raw or {})
        session_id = raw.get("session_id")
        if not session_id:
            return self._charge_estimate(record, estimate, "no session_id; the answer model cannot be verified")
        try:
            rows = self.admin.session_rows(str(session_id))
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise ValueError(f"llm_calls rows are {type(rows).__name__}, not a list of objects")
            spent = round(sum(float(r.get("cost_usd") or 0) for r in rows), 6)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            return self._charge_estimate(record, estimate, f"cannot read llm_calls for {session_id}: {exc}")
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
