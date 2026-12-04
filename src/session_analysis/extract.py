"""``extract_facets`` — one conversation in, one storable row out.

The only place the three layers meet. Drivers call this and nothing else,
which is what keeps the analyst and chat paths from drifting apart — and
why the ``llm_context`` tagging lives here rather than in each driver.

Coercion policy: a model response is untrusted structure. Every field is
read defensively and coerced into the vocabularies, because a single
out-of-enum value must not poison an aggregate or fail a whole batch. An
unusable response raises :class:`FacetExtractionError`; the driver decides
whether that is a retry or a skip.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from collections.abc import Sequence
from typing import Any

from connectors.llm.base import StructuredExtractor
from connectors.llm.exceptions import LLMAuthError, LLMError, LLMModelNotFoundError, LLMQuotaExhaustedError
from src.observability.llm_context import llm_context
from src.session_analysis.brain_use import BrainDefinition, DefinitionUse, parse_uses, queries_after_lookup, render
from src.session_analysis.deterministic import DeterministicFacets, compute_deterministic, is_probe
from src.session_analysis.llm_model import extractor_model
from src.session_analysis.prompt import build_prompt, facet_schema, system_prompt
from src.session_analysis.reconcile import LlmFacets, Reconciled, reconcile
from src.session_analysis.record import (
    FAILURE_TYPES,
    NO_REACTION,
    OUTCOME_TYPES,
    PROMPT_VERSION,
    SENTIMENTS,
    TASK_CATEGORIES,
    ConversationRecord,
    facets_prompt_version,
)
from src.session_analysis.signals import PERSONAL_KIND, KnowledgeSignalRef, parse_knowledge_signals
from src.session_sensitivity.events import mask_secrets

MAX_RESPONSE_TOKENS = 8000
MIN_CALL_BUDGET_S = 30.0


class FacetExtractionError(RuntimeError):
    """The LLM call failed or returned nothing usable for this conversation."""


_REFUSAL_KINDS: tuple[tuple[type[LLMError], str], ...] = (
    (LLMModelNotFoundError, "model_not_found"),
    (LLMAuthError, "auth"),
    (LLMQuotaExhaustedError, "quota_exhausted"),
)

_REFUSAL_PATTERN = re.compile(r"provider_refused:(model_not_found|auth|quota_exhausted):([^\s]+?): (.*)", re.DOTALL)


class FacetsProviderRefused(RuntimeError):
    def __init__(self, kind: str, model: str, cause: BaseException):
        self.kind = kind
        self.model = model
        self.cause = cause
        super().__init__(f"provider_refused:{kind}:{model}: {cause}")


def provider_refusal(exc: BaseException, model: str) -> FacetsProviderRefused | None:
    cause = getattr(exc, "__cause__", None)
    for error_type, kind in _REFUSAL_KINDS:
        if isinstance(cause, error_type):
            return FacetsProviderRefused(kind, model, cause)
    return None


def parse_provider_refusal(error: str | None) -> dict | None:
    match = _REFUSAL_PATTERN.match(error or "")
    if match is None:
        return None
    return {"kind": match.group(1), "model": match.group(2), "detail": match.group(3)}


def _str(value: Any, default: str = "") -> str:
    return value if isinstance(value, str) else default


def _bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    # Providers occasionally hand back "true"/"false" as text.
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes"}:
            return True
        if lowered in {"false", "no"}:
            return False
    return default


def _enum(value: Any, allowed: tuple[str, ...], default: str) -> str:
    return value if isinstance(value, str) and value in allowed else default


def _clamp_float(value: Any, lo: float, hi: float, default: float) -> float:
    try:
        return max(lo, min(hi, float(value)))
    except (TypeError, ValueError):
        return default


def _parse_llm(payload: dict) -> LlmFacets:
    raw_success = payload.get("task_succeeded")
    return LlmFacets(
        task_summary=_str(payload.get("task_summary")),
        task_label=_str(payload.get("task_label")),
        task_category=_enum(payload.get("task_category"), TASK_CATEGORIES, "other"),
        outcome_type=_enum(payload.get("outcome_type"), OUTCOME_TYPES, "other"),
        # None is meaningful: "the model did not say", distinct from "no".
        task_succeeded=_bool(raw_success) if raw_success is not None else None,
        failure_type=_enum(payload.get("failure_type"), FAILURE_TYPES, ""),
        failure_detail=_str(payload.get("failure_detail")),
        improvement_suggestion=_str(payload.get("improvement_suggestion")),
        conversation_completed=_bool(payload.get("conversation_completed")),
        user_acknowledgment=_bool(payload.get("user_acknowledgment")),
        follow_up_question=_bool(payload.get("follow_up_question")),
        task_completed=_bool(payload.get("task_completed")),
        user_sentiment=_enum(payload.get("user_sentiment"), SENTIMENTS, NO_REACTION),
        task_success_confidence=_clamp_float(payload.get("task_success_confidence"), 0.0, 1.0, 0.0),
        explicit_feedback=_str(payload.get("explicit_feedback")),
    )


@dataclass(frozen=True)
class Facets:
    """Everything known about one conversation, ready to store."""

    record: ConversationRecord
    deterministic: DeterministicFacets
    llm: LlmFacets
    reconciled: Reconciled
    model: str
    extracted_at: datetime
    prompt_version: int = PROMPT_VERSION
    knowledge_signals: tuple[KnowledgeSignalRef, ...] = ()
    is_probe: bool = False
    brain_use: tuple[DefinitionUse, ...] | None = None

    def to_row(self) -> dict[str, Any]:
        """The flat storage shape. The single definition of the columns.

        ``tools_used`` is a list and ``tool_count_by_name`` a dict — both land
        in JSON columns, so they stay structured rather than being flattened
        to strings that a caller would have to re-parse.
        """
        rec, det, llm, rec_ = self.record, self.deterministic, self.llm, self.reconciled
        return {
            "source": rec.source,
            "thread_id": rec.thread_id,
            "user_id": rec.user_id,
            "agent_id": rec.agent_id,
            "conversation_start": rec.conversation_start,
            "conversation_end": rec.conversation_end,
            "extracted_at": self.extracted_at,
            "model": self.model,
            "prompt_version": self.prompt_version,
            "knowledge_signals": [
                signal.to_dict() for signal in self.knowledge_signals if signal.kind != PERSONAL_KIND
            ],
            # deterministic
            "conversation_language": det.conversation_language,
            "contains_code": det.contains_code,
            "tools_used": list(det.tools_used),
            "tool_count_by_name": dict(det.tool_count_by_name),
            "tool_error_count": det.tool_error_count,
            "tool_error_count_by_name": dict(det.tool_error_count_by_name),
            "failure_signatures": {code: list(tools) for code, tools in det.failure_signatures.items()},
            "last_message_role": det.last_message_role,
            "assistant_responded_after_last_tool": det.assistant_responded_after_last_tool,
            "final_assistant_message_complete": det.final_assistant_message_complete,
            "is_very_short_conversation": det.is_very_short_conversation,
            "is_very_long_conversation": det.is_very_long_conversation,
            "abandonment_risk_score": det.abandonment_risk_score,
            "is_probe": self.is_probe,
            # llm
            "task_summary": llm.task_summary,
            "task_label": llm.task_label,
            "task_category": None if self.is_probe else llm.task_category,
            "outcome_type": llm.outcome_type,
            "improvement_suggestion": llm.improvement_suggestion,
            "conversation_completed": llm.conversation_completed,
            "user_acknowledgment": llm.user_acknowledgment,
            "follow_up_question": llm.follow_up_question,
            "task_completed": llm.task_completed,
            "estimated_satisfaction": None,
            "user_sentiment": llm.user_sentiment,
            "task_success_confidence": llm.task_success_confidence,
            "explicit_feedback": llm.explicit_feedback,
            # The model's own failure verdict, kept beside the reconciled one
            # below rather than replaced by it: reconciliation overwrites
            # `failure_type`/`failure_detail` with whichever rule won, and the
            # late-feedback sweep re-applies Rule 1 to a stored row with no
            # LLM call, so it needs what the MODEL said preserved somewhere.
            "llm_failure_type": llm.failure_type,
            "llm_failure_detail": llm.failure_detail,
            # reconciled — these WIN over the llm's own fields of the same name
            "task_succeeded": rec_.task_succeeded,
            "failure_type": rec_.failure_type,
            "failure_detail": rec_.failure_detail,
            "failure_category": rec_.failure_category,
            "is_technical_failure": rec_.is_technical_failure,
            "success_signal_source": rec_.success_signal_source,
            # carried through for aggregation without a join
            "turn_count": rec.turn_count,
            "message_count": rec.message_count,
            "tool_call_count": rec.tool_call_count,
            "total_tokens": rec.total_tokens,
            "total_cost": rec.total_cost,
            "brain_definitions": None if self.brain_use is None else [use.to_dict() for use in self.brain_use],
        }


def rendered_prompt_hash(
    record: ConversationRecord,
    *,
    knowledge_signals: bool,
    model: str,
    owner_source: str | None,
    brain_definitions: Sequence[BrainDefinition] | None = None,
) -> str:
    definitions = tuple(brain_definitions or ())
    prompt = build_prompt(
        record,
        compute_deterministic(record),
        knowledge_signals=knowledge_signals,
        brain_definitions=render(definitions, queries_after_lookup(record)) if definitions else "",
    )
    return hashlib.sha256(f"{model}\n{owner_source or ''}\n{prompt}".encode()).hexdigest()[:32]


def _masked_record(record: ConversationRecord) -> ConversationRecord:
    return replace(
        record,
        transcript=mask_secrets(record.transcript or ""),
        messages=tuple(replace(m, content=mask_secrets(m.content or "")) for m in record.messages),
        delivered_result=mask_secrets(record.delivered_result) if record.delivered_result else record.delivered_result,
    )


def extract_facets(
    record: ConversationRecord,
    extractor: StructuredExtractor,
    *,
    model: str,
    timeout_s: float | None = None,
    knowledge_signals: bool = False,
    personal_signals: bool = False,
    brain_definitions: Sequence[BrainDefinition] | None = None,
) -> Facets:
    """Deterministic facets, then one LLM call, then reconciliation.

    Raises :class:`FacetExtractionError` when the LLM call fails or returns a
    non-dict. Deterministic facets are computed first so a future caller can
    choose to store them alone when the LLM is unavailable.

    ``timeout_s`` is forwarded to the extractor unchanged (see
    :class:`connectors.llm.base.StructuredExtractor`) — this module makes no
    decision about the budget itself, only relays what the driver computed.
    """
    deterministic = compute_deterministic(record)
    if is_probe(record):
        return _probe_facets(record, deterministic, knowledge_signals=knowledge_signals)
    definitions = tuple(brain_definitions or ())
    brain_use = bool(definitions)
    prompt = build_prompt(
        _masked_record(record),
        deterministic,
        knowledge_signals=knowledge_signals,
        personal_signals=personal_signals,
        brain_definitions=render(definitions, queries_after_lookup(record)) if brain_use else "",
    )

    # Tag the ledger row this call will produce. `llm_context` is a
    # contextvar, not a client — binding it here rather than in each driver
    # means neither driver can forget, and every facet call lands in
    # `llm_calls` under one workload/purpose that
    # `GET /api/admin/telemetry/llm-cost` already groups by.
    try:
        with llm_context(
            workload="session_analysis",
            purpose="session_facets",
            subject_id=f"{record.source}/{record.thread_id}",
        ):
            payload = extractor.extract_json(
                prompt=mask_secrets(prompt),
                max_tokens=MAX_RESPONSE_TOKENS,
                json_schema=facet_schema(
                    knowledge_signals=knowledge_signals, personal_signals=personal_signals, brain_use=brain_use
                ),
                schema_name="conversation_facets",
                system=system_prompt(
                    knowledge_signals=knowledge_signals, personal_signals=personal_signals, brain_use=brain_use
                ),
                timeout_s=timeout_s,
            )
    except LLMError as exc:
        raise FacetExtractionError(f"facet extraction failed for {record.source}/{record.thread_id}") from exc

    if not isinstance(payload, dict):
        raise FacetExtractionError(
            f"facet extraction returned {type(payload).__name__}, expected dict, for {record.source}/{record.thread_id}"
        )

    llm = _parse_llm(payload)
    return Facets(
        record=record,
        deterministic=deterministic,
        llm=llm,
        reconciled=reconcile(record, deterministic, llm),
        model=extractor_model(extractor) or model,
        extracted_at=datetime.now(UTC),
        prompt_version=facets_prompt_version(knowledge_signals=knowledge_signals, personal_signals=personal_signals),
        knowledge_signals=(
            parse_knowledge_signals(payload.get("knowledge_signals"), message_count=len(record.messages))
            if knowledge_signals
            else ()
        ),
        brain_use=_brain_use(payload, brain_definitions, definitions),
    )


def _brain_use(
    payload: dict, requested: Sequence[BrainDefinition] | None, definitions: tuple[BrainDefinition, ...]
) -> tuple[DefinitionUse, ...] | None:
    if requested is None:
        return None
    if not definitions:
        return ()
    return parse_uses(payload.get("brain_definitions"), definitions)


PROBE_MODEL = "deterministic"

_PROBE_LLM = LlmFacets(
    task_summary="",
    task_label="",
    task_category="",
    outcome_type="other",
    task_succeeded=None,
    failure_type="",
    failure_detail="",
    improvement_suggestion="",
    conversation_completed=False,
    user_acknowledgment=False,
    follow_up_question=False,
    task_completed=False,
    user_sentiment=NO_REACTION,
    task_success_confidence=0.0,
    explicit_feedback="",
)

_PROBE_RECONCILED = Reconciled(
    task_succeeded=False,
    failure_category=None,
    is_technical_failure=False,
    failure_type="",
    failure_detail="",
    success_signal_source="probe",
)


def _probe_facets(record: ConversationRecord, deterministic: DeterministicFacets, *, knowledge_signals: bool) -> Facets:
    return Facets(
        record=record,
        deterministic=deterministic,
        llm=_PROBE_LLM,
        reconciled=_PROBE_RECONCILED,
        model=PROBE_MODEL,
        extracted_at=datetime.now(UTC),
        prompt_version=facets_prompt_version(knowledge_signals=knowledge_signals),
        is_probe=True,
    )
