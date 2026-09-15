"""Deterministic overrides on the model's success verdict.

The model sees the transcript; the platform sees what actually happened.
Where they disagree, recorded fact wins. Rules are ordered and the first
match decides — the winning rule is stored in ``success_signal_source`` so a
surprising verdict is always traceable rather than a black box.

Two departures from the pattern this is ported from, both deliberate:

* **Recorded error status is a HARD override.** The original suppresses its
  own error flags because they came from a text heuristic that false-flagged
  the majority of the time. Agnes's ``last_run_status``/``error_types`` come
  from the ``llm_calls`` ledger — recorded, not inferred — so they are
  trusted here.
* **Explicit user feedback outranks everything.** ``chat_message_feedback``
  is a real thumb from a real user. No inference beats it, including a
  recorded error: a run can log an error, recover, and still leave the user
  satisfied, and the user is the authority on that.
"""

from __future__ import annotations

from dataclasses import dataclass

from src.session_analysis.deterministic import DeterministicFacets
from src.session_analysis.record import TERMINAL_ERROR_TYPES, ConversationRecord

#: Turn count above which an engaged, non-frustrated conversation is read as
#: a success even when the model would not commit to one.
_LONG_ENGAGED_TURNS = 15
_LONG_ENGAGED_MIN_CONFIDENCE = 0.5

#: Failure types that describe the MACHINERY breaking rather than the
#: assistant handling the request badly. Rules 2 and 3 already know their
#: own verdicts are technical; this set is what lets rule 5 classify the
#: model's verdict instead of assuming. Without it a conversation the model
#: itself labelled `tool_error` was filed as "behavioral", and the admin
#: page's technical-vs-behavioral split — which exists to separate "our
#: plumbing broke" from "we answered badly" — was wrong for every failure
#: neither rule 2 nor rule 3 caught. On the analyst corpus, where nothing
#: sets `last_run_status`, that was almost all of them.
_TECHNICAL_FAILURE_TYPES = frozenset(
    {
        "tool_error",
        "context_overflow",
        "rate_limit_error",
        "technical_error",
        "abrupt_termination",
    }
)

#: Recorded error category -> the failure_type it implies.
_ERROR_TYPE_TO_FAILURE = {
    "rate_limited": "rate_limit_error",
    "context_overflow": "context_overflow",
    "auth_error": "technical_error",
    "tool_error": "tool_error",
}


@dataclass(frozen=True)
class LlmFacets:
    """The model's answer, one field per ``FACET_SCHEMA`` property.

    ``task_succeeded`` is ``bool | None`` rather than ``bool``: a model that
    omitted the field, or whose response failed to parse, must be
    distinguishable from one that said "no".
    """

    task_summary: str
    task_label: str
    task_category: str
    outcome_type: str
    task_succeeded: bool | None
    failure_type: str
    failure_detail: str
    improvement_suggestion: str
    conversation_completed: bool
    user_acknowledgment: bool
    follow_up_question: bool
    task_completed: bool
    estimated_satisfaction: int
    user_sentiment: str
    task_success_confidence: float
    explicit_feedback: str


@dataclass(frozen=True)
class Reconciled:
    task_succeeded: bool
    failure_category: str | None
    is_technical_failure: bool
    failure_type: str
    failure_detail: str
    success_signal_source: str


def _technical(failure_type: str, detail: str, source: str) -> Reconciled:
    return Reconciled(
        task_succeeded=False,
        failure_category="technical",
        is_technical_failure=True,
        failure_type=failure_type,
        failure_detail=detail,
        success_signal_source=source,
    )


def _succeeded(source: str) -> Reconciled:
    return Reconciled(
        task_succeeded=True,
        failure_category=None,
        is_technical_failure=False,
        failure_type="",
        failure_detail="",
        success_signal_source=source,
    )


def reconcile(
    record: ConversationRecord,
    deterministic: DeterministicFacets,
    llm: LlmFacets,
) -> Reconciled:
    """Final success verdict for one conversation. First matching rule wins."""

    # Rule 1 — the user told us. Nothing outranks that.
    if record.explicit_feedback_rating is not None:
        if record.explicit_feedback_rating > 0:
            return _succeeded("explicit_feedback")
        return Reconciled(
            task_succeeded=False,
            failure_category="behavioral",
            is_technical_failure=False,
            failure_type=llm.failure_type or "quality_issue",
            failure_detail=llm.failure_detail or "User rated the answer negatively.",
            success_signal_source="explicit_feedback",
        )

    # Rule 2 — the platform recorded an error.
    if record.has_error:
        terminal = next((t for t in record.error_types if t in TERMINAL_ERROR_TYPES), None)
        failure_type = (
            _ERROR_TYPE_TO_FAILURE.get(terminal or "", "technical_error")
            if terminal
            else _ERROR_TYPE_TO_FAILURE.get(
                record.error_types[0] if record.error_types else "",
                "technical_error",
            )
        )
        detail = llm.failure_detail or (
            f"Recorded error (status={record.last_run_status or 'unknown'}, "
            f"types={', '.join(record.error_types) or 'unspecified'})."
        )
        return _technical(failure_type, detail, "recorded_error")

    # Rule 3 — died mid-flight after a tool call.
    if not deterministic.assistant_responded_after_last_tool:
        return _technical(
            "abrupt_termination",
            "Conversation ended on a tool result with no assistant reply after it.",
            "abrupt_termination",
        )

    # Rule 4 — long, engaged, not frustrated. People do not stay 15 turns in a
    # conversation that is going nowhere.
    if (
        record.turn_count >= _LONG_ENGAGED_TURNS
        and llm.task_success_confidence >= _LONG_ENGAGED_MIN_CONFIDENCE
        and llm.user_sentiment != "frustrated"
        and llm.task_succeeded is not False
    ):
        return _succeeded("long_engaged")

    # Rule 5 — the model's verdict. A missing verdict is NOT a success.
    if llm.task_succeeded:
        return _succeeded("llm_verdict")
    failure_type = llm.failure_type or "other"
    # Classify from the failure type the model actually returned. Hardcoding
    # "behavioral" here made `tool_error / behavioral` a reachable — and
    # self-contradictory — stored row.
    technical = failure_type in _TECHNICAL_FAILURE_TYPES
    return Reconciled(
        task_succeeded=False,
        failure_category="technical" if technical else "behavioral",
        is_technical_failure=technical,
        failure_type=failure_type,
        failure_detail=llm.failure_detail,
        success_signal_source="llm_verdict",
    )
