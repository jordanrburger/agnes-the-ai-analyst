#!/usr/bin/env python3
"""Compare a purpose's stored verdicts with the same purpose on another model.

    python3 scripts/dev/route_shadow_compare.py --purpose session_facets --model claude-haiku-5-5 --sample 50 --dry-run
    python3 scripts/dev/route_shadow_compare.py --purpose session_facets --model claude-haiku-5-5 --sample 50 --yes

Run it before routing a purpose to a cheaper tier. It re-extracts the facets of
the N most recent stored chat conversations on --model, pinned regardless of
any route, and prints how often task category, outcome, the model's own
task-completed verdict and the reconciled success verdict agree with the stored
rows, plus what the calls cost. The re-extracted rows are discarded; the calls
it makes are recorded in the llm_calls ledger under workload session_analysis,
purpose shadow_compare. --dry-run prints the sample size and an estimated cost
from the last 30 days of session_facets calls, and makes no LLM call.

A real run spends money on the instance it points at (DATABASE_URL), so it
needs --yes; without it the script prints the estimate and exits 2. It needs
the Postgres backend.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SUPPORTED_PURPOSES = ("session_facets",)
WORKLOAD = "session_analysis"
SHADOW_PURPOSE = "shadow_compare"
ESTIMATE_WINDOW = timedelta(days=30)
MAX_SAMPLE = 500
CALL_TIMEOUT_S = 120.0
COMPARED_FIELDS = (
    ("task category", "task_category"),
    ("outcome", "outcome_type"),
    ("task completed, the model's own verdict", "task_completed"),
    ("success verdict, reconciled (rules can force agreement)", "task_succeeded"),
)


def _positive_sample(raw: str) -> int:
    value = int(raw)
    if not 1 <= value <= MAX_SAMPLE:
        raise argparse.ArgumentTypeError(f"--sample must be between 1 and {MAX_SAMPLE}")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--purpose", required=True, help=f"Purpose to compare; supported: {', '.join(SUPPORTED_PURPOSES)}."
    )
    parser.add_argument("--model", required=True, help="Model to re-run the purpose on, e.g. claude-haiku-5-5.")
    parser.add_argument("--sample", type=_positive_sample, default=50, help="Most recent conversations to compare.")
    parser.add_argument("--dry-run", action="store_true", help="Print the estimated cost and make no LLM call.")
    parser.add_argument("--yes", action="store_true", help="Confirm a real run, which spends money.")
    return parser


def estimate_cost(model: str, sample: int, comparable: int) -> dict[str, Any]:
    from src.llm_pricing import call_cost_usd
    from src.repositories import llm_calls_repo

    since = datetime.now(UTC) - ESTIMATE_WINDOW
    rows = llm_calls_repo().cost_summary(since=since, by="purpose", workload=WORKLOAD)
    row = next((r for r in rows if r["key"] == "session_facets"), None)
    if row is None or not row["calls"]:
        return {"calls": 0, "per_call_usd": None, "total_usd": None, "comparable": comparable}
    calls = row["calls"]
    per_call = call_cost_usd(
        model=model,
        input_tokens=row["input_tokens"] / calls,
        output_tokens=row["output_tokens"] / calls,
        cache_read_tokens=row["cache_read_tokens"] / calls,
        cache_creation_tokens=row["cache_creation_tokens"] / calls,
    )
    return {"calls": calls, "per_call_usd": per_call, "total_usd": per_call * comparable, "comparable": comparable}


def _flags_for(version: Any) -> tuple[bool, bool] | None:
    from src.session_analysis.record import facets_prompt_version

    for knowledge_signals, personal_signals in ((False, False), (True, False), (True, True)):
        if facets_prompt_version(knowledge_signals=knowledge_signals, personal_signals=personal_signals) == version:
            return knowledge_signals, personal_signals
    return None


def _stored_rows(sample: int) -> list[dict[str, Any]]:
    from src.repositories import session_facets_repo

    return session_facets_repo().list_facets(source="chat", category=None, succeeded=None, limit=sample, offset=0)


def _conversation_records(thread_ids: list[str]) -> dict[str, Any]:
    from app.worker.kinds_session_facets import _chat_records, record_from_conversation

    records = (record_from_conversation(conv) for conv in _chat_records(thread_ids))
    return {record.thread_id: record for record in records}


def _extractor(model: str) -> Any:
    from connectors.llm import create_routed_extractor
    from src.corporate_memory.llm_client import ai_block

    return create_routed_extractor(WORKLOAD, purpose=SHADOW_PURPOSE, agent_model=model, ai_config=ai_block() or {})


class _CostMeter:
    def __init__(self, record: Callable[[Any], None]) -> None:
        self._record = record
        self.cost_usd = 0.0
        self.calls = 0

    def __call__(self, record: Any) -> None:
        self.calls += 1
        self.cost_usd += float(record.cost_usd or 0.0)
        self._record(record)


def _compare(stored: dict[str, Any], fresh: dict[str, Any]) -> dict[str, bool]:
    return {label: stored.get(column) == fresh.get(column) for label, column in COMPARED_FIELDS}


def run_comparison(model: str, sample: int) -> dict[str, Any]:
    from unittest.mock import patch

    from src.observability import llm_tracing
    from src.observability.llm_context import llm_context
    from src.session_analysis.extract import FacetExtractionError, extract_facets

    stored_rows = _stored_rows(sample)
    records = _conversation_records([row["thread_id"] for row in stored_rows])
    extractor = _extractor(model)
    meter = _CostMeter(llm_tracing.record_call)
    agreed: Counter[str] = Counter()
    skipped: Counter[str] = Counter()
    compared = 0

    with patch.object(llm_tracing, "record_call", meter), llm_context(workload=WORKLOAD, purpose=SHADOW_PURPOSE):
        for stored in stored_rows:
            if stored.get("is_probe"):
                skipped["probe conversation, no model call to compare"] += 1
                continue
            record = records.get(stored["thread_id"])
            if record is None:
                skipped["conversation no longer available"] += 1
                continue
            flags = _flags_for(stored.get("prompt_version"))
            if flags is None:
                skipped["stored row from an unknown prompt version"] += 1
                continue
            try:
                facets = extract_facets(
                    record,
                    extractor,
                    model=model,
                    timeout_s=CALL_TIMEOUT_S,
                    knowledge_signals=flags[0],
                    personal_signals=flags[1],
                )
            except FacetExtractionError:
                skipped["extraction failed on the other model"] += 1
                continue
            compared += 1
            for label, same in _compare(stored, facets.to_row()).items():
                agreed[label] += int(same)

    return {
        "model": model,
        "requested": sample,
        "stored": len(stored_rows),
        "compared": compared,
        "agreed": agreed,
        "skipped": skipped,
        "calls": meter.calls,
        "cost_usd": meter.cost_usd,
    }


def _usd(value: float | None) -> str:
    return "n/a" if value is None else f"${value:.4f}"


def _print_dry_run(model: str, sample: int, estimate: dict[str, Any], probes_skipped: int) -> None:
    print("dry run: no LLM call is made, nothing is written")
    print(f"model: {model}")
    print(f"sample size: {sample}")
    if estimate["per_call_usd"] is None:
        print("estimated cost: n/a (no session_facets calls in the last 30 days)")
        return
    print(f"session_facets calls in the last 30 days: {estimate['calls']}")
    print(f"estimated cost per call on {model}: {_usd(estimate['per_call_usd'])}")
    print(f"estimated cost for {estimate['comparable']} comparable conversations ({probes_skipped} probes skipped)")
    print(f"estimated total cost: {_usd(estimate['total_usd'])}")


def _print_result(result: dict[str, Any]) -> None:
    compared = result["compared"]
    print(f"model: {result['model']}")
    print(f"conversations compared: {compared} of {result['stored']} stored (requested {result['requested']})")
    for label, _column in COMPARED_FIELDS:
        count = result["agreed"][label]
        percent = f"{100 * count / compared:.1f}%" if compared else "n/a"
        print(f"agreement on {label}: {count}/{compared} ({percent})")
    skipped_total = sum(result["skipped"].values())
    print(f"conversations skipped: {skipped_total}")
    for reason, count in sorted(result["skipped"].items()):
        print(f"  {count} x {reason}")
    print(f"cost of the {result['calls']} calls made: {_usd(result['cost_usd'])}")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.purpose not in SUPPORTED_PURPOSES:
        print(
            f"unsupported purpose {args.purpose!r}: only {', '.join(SUPPORTED_PURPOSES)} is supported in this slice",
            file=sys.stderr,
        )
        return 2
    from src.repository_errors import RequiresPostgresBackend

    try:
        if args.dry_run or not args.yes:
            stored = _stored_rows(args.sample)
            comparable = sum(1 for row in stored if not row.get("is_probe"))
            _print_dry_run(
                args.model,
                args.sample,
                estimate_cost(args.model, args.sample, comparable),
                len(stored) - comparable,
            )
            if args.dry_run:
                return 0
            print("a real run spends money; re-run with --yes to make the calls", file=sys.stderr)
            return 2
        _print_result(run_comparison(args.model, args.sample))
    except RequiresPostgresBackend:
        print("route_shadow_compare needs the Postgres backend", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
