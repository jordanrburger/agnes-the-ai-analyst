from __future__ import annotations

import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

JOB_KIND = "route-compare"
WORKLOAD = "session_analysis"
SESSION_FACETS = "session_facets"
SHADOW_PURPOSE = "shadow_compare"
COMPARABLE_PURPOSES = (SESSION_FACETS,)
MAX_SAMPLE = 500
DEFAULT_SAMPLE = 50
ESTIMATE_WINDOW = timedelta(days=30)
CALL_TIMEOUT_S = 120.0
MAX_WORKERS = 4
COMPARED_FIELDS = (
    ("task_category", "task category"),
    ("outcome_type", "outcome"),
    ("task_completed", "task completed, the model's own verdict"),
    ("task_succeeded", "success verdict, reconciled (rules can force agreement)"),
)
SKIP_PROBE = "probe conversation, no model call to compare"
SKIP_PROMPT = "stored row from an unknown prompt version"
SKIP_GONE = "conversation no longer available"
SKIP_CHANGED = "conversation changed after it was analysed"
SKIP_FAILED = "extraction failed on the other model"


class PurposeRefused(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class _Compared:
    thread_id: str
    stored_model: str | None
    differing: tuple[str, ...]


@dataclass(frozen=True)
class _Skipped:
    reason: str


def check_purpose(purpose: str) -> None:
    if purpose in COMPARABLE_PURPOSES:
        return
    raise PurposeRefused(
        "unknown_purpose",
        f"{purpose!r} cannot be compared; the comparable purposes are {', '.join(COMPARABLE_PURPOSES)}",
    )


def check_sample(sample: int) -> None:
    if not 1 <= sample <= MAX_SAMPLE:
        raise ValueError(f"sample must be between 1 and {MAX_SAMPLE}")


def idempotency_key(purpose: str, model: str, sample: int) -> str:
    return f"{JOB_KIND}:{purpose}:{model}:{sample}"


def _stored_rows(sample: int) -> list[dict[str, Any]]:
    from src.repositories import session_facets_repo

    rows = session_facets_repo().list_facets(source="chat", category=None, succeeded=None, limit=sample, offset=0)
    return [row for row in rows if not row.get("mirrored_from")]


def _prompt_flags(version: Any) -> tuple[bool, bool] | None:
    from src.session_analysis.record import facets_prompt_version

    for knowledge_signals, personal_signals in ((False, False), (True, False), (True, True)):
        if facets_prompt_version(knowledge_signals=knowledge_signals, personal_signals=personal_signals) == version:
            return knowledge_signals, personal_signals
    return None


def _unreplayable(row: dict[str, Any]) -> str | None:
    if row.get("is_probe"):
        return SKIP_PROBE
    if _prompt_flags(row.get("prompt_version")) is None:
        return SKIP_PROMPT
    return None


def _recorded_30d() -> dict[str, Any]:
    from src.repositories import llm_calls_repo

    since = datetime.now(UTC) - ESTIMATE_WINDOW
    rows = llm_calls_repo().cost_summary(since=since, by="purpose", workload=WORKLOAD)
    return next((row for row in rows if row["key"] == SESSION_FACETS), None) or {}


def _per_call(recorded: dict[str, Any], model: str | None) -> float | None:
    calls = recorded.get("calls") or 0
    if not calls:
        return None
    if model is None:
        return float(recorded["cost_usd"]) / calls
    from src.llm_pricing import call_cost_usd

    return call_cost_usd(
        model=model,
        input_tokens=recorded["input_tokens"] / calls,
        output_tokens=recorded["output_tokens"] / calls,
        cache_read_tokens=recorded["cache_read_tokens"] / calls,
        cache_creation_tokens=recorded["cache_creation_tokens"] / calls,
        external_rates=True,
    )


def _rounded(value: float | None, digits: int = 6) -> float | None:
    return None if value is None else round(value, digits)


def estimate(purpose: str, model: str, sample: int) -> dict[str, Any]:
    check_purpose(purpose)
    check_sample(sample)
    from src.llm_pricing import resolve_price_key

    rows = _stored_rows(sample)
    skipped = Counter(reason for row in rows if (reason := _unreplayable(row)))
    comparable = len(rows) - sum(skipped.values())
    recorded = _recorded_30d()
    per_call = _per_call(recorded, model)
    unpriced = resolve_price_key(model, external_rates=True) is None
    notes = [
        (
            f"An estimate: the last 30 days' average tokens per completed {purpose} call priced at {model}'s "
            "rates. A model that writes longer or shorter answers moves the real cost, which the run measures."
        ),
        (
            f"A real run makes one call per compared conversation on {model} and none on the model that gave "
            "the stored answer. Conversations that changed since they were analysed, or can no longer be read, "
            "are skipped, which lowers the cost."
        ),
    ]
    if per_call is None:
        notes.append(f"No {purpose} calls were recorded in the last 30 days, so there is nothing to price it on.")
    if unpriced:
        notes.append(
            f"{model} has no price, so the estimate uses the default price of the most expensive general model; "
            "add it to ai.prices."
        )
    if not comparable:
        notes.append(f"No stored {purpose} answer can be compared yet.")
    return {
        "purpose": purpose,
        "model": model,
        "approach": "replay",
        "billed_models": [model],
        "requested": sample,
        "stored": len(rows),
        "comparable": comparable,
        "skipped": dict(skipped),
        "recorded_calls_30d": int(recorded.get("calls") or 0),
        "recorded_cost_30d_usd": _rounded(float(recorded.get("cost_usd") or 0.0)) or 0.0,
        "recorded_per_call_usd": _rounded(_per_call(recorded, None)),
        "estimated_per_call_usd": _rounded(per_call),
        "estimated_cost_usd": _rounded(None if per_call is None else per_call * comparable),
        "unpriced": unpriced,
        "notes": notes,
    }


def _extractor(model: str) -> Any:
    from connectors.llm import create_routed_extractor
    from src.corporate_memory.llm_client import ai_block

    return create_routed_extractor(WORKLOAD, purpose=SHADOW_PURPOSE, agent_model=model, ai_config=ai_block() or {})


def _conversation_records(thread_ids: list[str]) -> dict[str, Any]:
    from app.worker.kinds_session_facets import _chat_records, record_from_conversation

    records = (record_from_conversation(conv) for conv in _chat_records(thread_ids))
    return {record.thread_id: record for record in records}


def _workers(sample: int) -> int:
    from app.instance_config import SESSION_ANALYSIS_BOUNDS, get_session_analysis_config

    configured = get_session_analysis_config()
    limit = configured["max_concurrent"] if configured else SESSION_ANALYSIS_BOUNDS["max_concurrent"][0]
    return max(1, min(limit, MAX_WORKERS, sample))


def _replay(
    rows: list[dict[str, Any]], records: dict[str, Any], extractor: Any, model: str, run_id: str
) -> list[_Compared | _Skipped | None]:
    from src.observability.llm_context import llm_context
    from src.session_analysis.extract import FacetExtractionError, extract_facets, provider_refusal

    refusals: list[Exception] = []

    def one(row: dict[str, Any]) -> _Compared | _Skipped | None:
        if refusals:
            return None
        record = records.get(row["thread_id"])
        if record is None:
            return _Skipped(SKIP_GONE)
        if record.conversation_end != row.get("conversation_end"):
            return _Skipped(SKIP_CHANGED)
        knowledge_signals, personal_signals = _prompt_flags(row.get("prompt_version")) or (False, False)
        try:
            with llm_context(job_id=run_id, workload=WORKLOAD, purpose=SHADOW_PURPOSE):
                facets = extract_facets(
                    record,
                    extractor,
                    model=model,
                    timeout_s=CALL_TIMEOUT_S,
                    knowledge_signals=knowledge_signals,
                    personal_signals=personal_signals,
                )
        except FacetExtractionError as exc:
            refusal = provider_refusal(exc, model)
            if refusal is None:
                return _Skipped(SKIP_FAILED)
            refusals.append(refusal)
            return None
        if facets.is_probe:
            return _Skipped(SKIP_PROBE)
        fresh = facets.to_row()
        differing = tuple(name for name, _label in COMPARED_FIELDS if row.get(name) != fresh.get(name))
        return _Compared(str(row["thread_id"]), row.get("model"), differing)

    with ThreadPoolExecutor(max_workers=_workers(len(rows))) as pool:
        outcomes = list(pool.map(one, rows))
    if refusals:
        raise refusals[0] from getattr(refusals[0], "cause", None)
    return outcomes


def _field_agreement(compared: list[_Compared]) -> list[dict[str, Any]]:
    fields = []
    for name, label in COMPARED_FIELDS:
        agreed = sum(name not in outcome.differing for outcome in compared)
        agreement = _rounded(agreed / len(compared), 4) if compared else None
        fields.append(
            {"field": name, "label": label, "agreed": agreed, "compared": len(compared), "agreement": agreement}
        )
    return fields


def run(purpose: str, model: str, sample: int) -> dict[str, Any]:
    check_purpose(purpose)
    check_sample(sample)
    from src.observability.llm_context import current_llm_context
    from src.repositories import llm_calls_repo

    started = datetime.now(UTC)
    run_id = current_llm_context().job_id or f"{JOB_KIND}:{uuid.uuid4().hex}"
    extractor = _extractor(model)
    stored = _stored_rows(sample)
    skipped: Counter[str] = Counter()
    replayable: list[dict[str, Any]] = []
    for row in stored:
        reason = _unreplayable(row)
        if reason is None:
            replayable.append(row)
        else:
            skipped[reason] += 1
    records = _conversation_records([str(row["thread_id"]) for row in replayable]) if replayable else {}
    outcomes = _replay(replayable, records, extractor, model, run_id) if replayable else []
    compared = [outcome for outcome in outcomes if isinstance(outcome, _Compared)]
    skipped.update(outcome.reason for outcome in outcomes if isinstance(outcome, _Skipped))
    spent = llm_calls_repo().run_totals(run_id=run_id, workload=WORKLOAD, purpose=SHADOW_PURPOSE, since=started)
    recorded = _recorded_30d()
    recorded_per_call = _per_call(recorded, None)
    candidate_per_conversation = spent["cost_usd"] / len(compared) if compared else None
    recorded_calls = int(recorded.get("calls") or 0)
    disagreeing = [outcome for outcome in compared if outcome.differing]
    notes = []
    if compared and spent["calls"] < len(compared):
        notes.append("The ledger recorded fewer calls than conversations were compared, so the cost is understated.")
    return {
        "purpose": purpose,
        "workload": WORKLOAD,
        "model": model,
        "approach": "replay",
        "requested": sample,
        "stored": len(stored),
        "compared": len(compared),
        "skipped": dict(skipped),
        "stored_models": dict(Counter(outcome.stored_model or "unknown" for outcome in compared)),
        "fields": _field_agreement(compared),
        "disagreements": {
            "count": len(disagreeing),
            "records": [{"id": outcome.thread_id, "fields": list(outcome.differing)} for outcome in disagreeing],
        },
        "cost": {
            "candidate": {
                "model": model,
                "calls": spent["calls"],
                "cost_usd": _rounded(spent["cost_usd"]),
                "per_conversation_usd": _rounded(candidate_per_conversation),
            },
            "recorded": {
                "models": list(recorded.get("priced_models") or []),
                "calls_30d": recorded_calls,
                "cost_usd_30d": _rounded(float(recorded.get("cost_usd") or 0.0)) or 0.0,
                "per_call_usd": _rounded(recorded_per_call),
            },
            "projected_30d_usd": _rounded(
                None if candidate_per_conversation is None else candidate_per_conversation * recorded_calls
            ),
        },
        "notes": notes,
        "started_at": started.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
    }
