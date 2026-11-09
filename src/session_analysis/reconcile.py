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
* **An external outcome is second.** A ``chat_message_feedback`` row with
  ``source='external_outcome'`` records what happened to the work AFTER the
  conversation — its pull request merged, closed, reverted — reported by the
  agent-runs outcome endpoint. That is fact about whether the work landed,
  so it outranks every signal read off the conversation itself (a recorded
  error the run recovered from, the model's opinion). It never outranks a
  person's thumb: a human who rated the answer is still the authority.

The ladder: explicit feedback -> external outcome -> recorded error ->
run end -> abrupt termination -> long engaged -> llm verdict.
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
#: assistant handling the request badly. Rules 3 and 4 already know their
#: own verdicts are technical; this set is what lets rule 6 classify the
#: model's verdict instead of assuming. Without it a conversation the model
#: itself labelled `tool_error` was filed as "behavioral", and the admin
#: page's technical-vs-behavioral split — which exists to separate "our
#: plumbing broke" from "we answered badly" — was wrong for every failure
#: neither rule 3 nor rule 4 caught. On the analyst corpus, where nothing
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

_STOPPED_RUN_TO_FAILURE = {
    "timed_out": "abrupt_termination",
    "budget_exhausted": "rate_limit_error",
    "max_turns": "abrupt_termination",
    "context_exhausted": "context_overflow",
    "error": "technical_error",
    "interrupted": "abrupt_termination",
    "output_truncated": "abrupt_termination",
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


def reconcile_explicit_feedback(
    rating: int,
    llm_failure_type: str,
    llm_failure_detail: str,
) -> Reconciled:
    """Rule 1 on its own: the verdict when the user has rated the answer.

    Split out of :func:`reconcile` so the rule has ONE definition. The
    late-feedback sweep (``app/worker/kinds_session_facets.py``) re-decides a
    stored verdict when a thumb lands after extraction, and it has neither a
    transcript nor an LLM call — so it cannot build the ``ConversationRecord``
    and ``DeterministicFacets`` :func:`reconcile` requires. Handing it
    stand-ins built from defaults would work only for as long as Rule 1 stays
    first: the moment a rule were inserted above it, the sweep would start
    deciding real verdicts from dummy inputs, silently and only for swept
    conversations. Calling this directly cannot do that, and
    ``tests/session_analysis/test_reconcile.py`` pins the two paths to the
    same answer.

    Only ``failure_type`` and ``failure_detail`` are taken from the model,
    and only on the negative branch — which is precisely why the sweep needs
    no re-extraction: a thumb changes at most these two fields plus the
    verdict, and both are already stored on the row.

    A positive rating clears the failure fields rather than carrying them
    forward. A row that reads ``task_succeeded=True`` while still labelled
    ``capability_gap`` is self-contradictory, and the admin page groups on
    exactly that column.
    """
    if rating > 0:
        return _succeeded("explicit_feedback")
    return Reconciled(
        task_succeeded=False,
        # Deliberately NOT derived from the failure type, unlike Rule 6's
        # ``_TECHNICAL_FAILURE_TYPES`` classification. A thumbs-down is a
        # statement about the ANSWER, and this hardcoding predates the
        # sweep — see docs/session-analysis.md -> Known limitations.
        failure_category="behavioral",
        is_technical_failure=False,
        failure_type=llm_failure_type or "quality_issue",
        failure_detail=llm_failure_detail or "User rated the answer negatively.",
        success_signal_source="explicit_feedback",
    )


def reconcile_external_outcome(
    rating: int,
    llm_failure_type: str,
    llm_failure_detail: str,
) -> Reconciled:
    """Rule 2 on its own: the verdict when the work's external outcome is known.

    Same shape as :func:`reconcile_explicit_feedback`, and split out for the
    same reason — the late-feedback sweep re-decides a stored verdict from a
    feedback snapshot and the two stored model fields, with no transcript
    and no LLM call.

    A negative outcome is ``behavioral``: a closed-unmerged or reverted pull
    request says the WORK was wrong, not that the machinery broke.
    """
    if rating > 0:
        return _succeeded("external_outcome")
    return Reconciled(
        task_succeeded=False,
        failure_category="behavioral",
        is_technical_failure=False,
        failure_type=llm_failure_type or "quality_issue",
        failure_detail=llm_failure_detail or "The work's external outcome was a failure (e.g. closed or reverted).",
        success_signal_source="external_outcome",
    )


def reconcile_recorded_feedback(
    explicit_rating: int | None,
    external_rating: int | None,
    llm_failure_type: str,
    llm_failure_detail: str,
) -> Reconciled | None:
    """Rules 1 and 2 together — every verdict a ``chat_message_feedback``
    row can decide, in ladder order. ``None`` when neither applies.

    The ONE definition both :func:`reconcile` and the late-feedback sweep
    call, so the sweep can never order the two rungs differently from a
    fresh extraction.
    """
    if explicit_rating is not None:
        return reconcile_explicit_feedback(explicit_rating, llm_failure_type, llm_failure_detail)
    if external_rating is not None:
        return reconcile_external_outcome(external_rating, llm_failure_type, llm_failure_detail)
    return None


def reconcile(
    record: ConversationRecord,
    deterministic: DeterministicFacets,
    llm: LlmFacets,
) -> Reconciled:
    """Final success verdict for one conversation. First matching rule wins."""

    # Rule 1 — the user told us. Nothing outranks that.
    # Rule 2 — the world told us: the work's external outcome is known.
    recorded = reconcile_recorded_feedback(
        record.explicit_feedback_rating,
        record.external_outcome_rating,
        llm.failure_type,
        llm.failure_detail,
    )
    if recorded is not None:
        return recorded

    # Rule 3 — the platform recorded an error.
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

    stopped_as = _STOPPED_RUN_TO_FAILURE.get(record.run_end_reason or "")
    if stopped_as:
        detail = llm.failure_detail or f"The platform recorded that the run stopped: {record.run_end_reason}."
        return _technical(stopped_as, detail, "run_end")

    # Rule 4 — died mid-flight after a tool call.
    if not deterministic.assistant_responded_after_last_tool:
        return _technical(
            "abrupt_termination",
            "Conversation ended on a tool result with no assistant reply after it.",
            "abrupt_termination",
        )

    # Rule 5 — long, engaged, not frustrated. People do not stay 15 turns in a
    # conversation that is going nowhere.
    if (
        record.turn_count >= _LONG_ENGAGED_TURNS
        and llm.task_success_confidence >= _LONG_ENGAGED_MIN_CONFIDENCE
        and llm.user_sentiment != "frustrated"
        and llm.task_succeeded is not False
    ):
        return _succeeded("long_engaged")

    # Rule 6 — the model's verdict. A missing verdict is NOT a success.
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
