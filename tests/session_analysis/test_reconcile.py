from datetime import UTC, datetime

import pytest

from src.session_analysis.deterministic import compute_deterministic
from src.session_analysis.reconcile import LlmFacets, reconcile
from src.session_analysis.record import ConversationRecord, Message


def _record(**overrides):
    base = {
        "source": "chat",
        "thread_id": "t1",
        "conversation_start": datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        "conversation_end": datetime(2026, 9, 1, 10, 5, tzinfo=UTC),
        "transcript": "user: hi\nassistant: done",
        "messages": (Message("user", "hi"), Message("assistant", "done.")),
        "turn_count": 4,
        "message_count": 8,
        "tool_call_count": 2,
        "tool_names": ("query",),
        "tool_error_count": 0,
        "last_run_status": "ok",
        "error_types": (),
        "explicit_feedback_rating": None,
        "total_tokens": 100,
        "total_cost": 0.001,
        "primary_model": "test-model",
    }
    base.update(overrides)
    return ConversationRecord(**base)


def _llm(**overrides):
    base = {
        "task_summary": "s",
        "task_label": "l",
        "task_category": "data-analysis",
        "outcome_type": "query-result",
        "task_succeeded": True,
        "failure_type": "",
        "failure_detail": "",
        "improvement_suggestion": "",
        "conversation_completed": True,
        "user_acknowledgment": False,
        "follow_up_question": False,
        "task_completed": True,
        "estimated_satisfaction": 4,
        "user_sentiment": "neutral",
        "task_success_confidence": 0.8,
        "explicit_feedback": "",
    }
    base.update(overrides)
    return LlmFacets(**base)


def _reconcile(record, llm):
    return reconcile(record, compute_deterministic(record), llm)


def test_positive_feedback_wins_over_llm_failure_verdict():
    out = _reconcile(_record(explicit_feedback_rating=1), _llm(task_succeeded=False))
    assert out.task_succeeded is True
    assert out.success_signal_source == "explicit_feedback"


def test_negative_feedback_wins_over_llm_success_verdict():
    out = _reconcile(_record(explicit_feedback_rating=-1), _llm(task_succeeded=True))
    assert out.task_succeeded is False
    assert out.success_signal_source == "explicit_feedback"
    assert out.failure_category == "behavioral"


def test_feedback_outranks_a_recorded_error():
    # Rule 1 must beat rule 2 — the user is the authority on their own outcome.
    rec = _record(explicit_feedback_rating=1, last_run_status="error", error_types=("tool_error",))
    out = _reconcile(rec, _llm(task_succeeded=False))
    assert out.task_succeeded is True
    assert out.success_signal_source == "explicit_feedback"


def test_recorded_error_overrides_llm_success():
    rec = _record(last_run_status="error", error_types=("tool_error",))
    out = _reconcile(rec, _llm(task_succeeded=True))
    assert out.task_succeeded is False
    assert out.success_signal_source == "recorded_error"
    assert out.is_technical_failure is True
    assert out.failure_category == "technical"


def test_terminal_error_type_is_a_technical_failure():
    rec = _record(error_types=("rate_limited",))
    out = _reconcile(rec, _llm(task_succeeded=True))
    assert out.task_succeeded is False
    assert out.failure_type == "rate_limit_error"


def test_abrupt_termination_after_tool():
    rec = _record(messages=(Message("user", "go"), Message("tool", "{}")))
    out = _reconcile(rec, _llm(task_succeeded=True))
    assert out.task_succeeded is False
    assert out.success_signal_source == "abrupt_termination"
    assert out.failure_type == "abrupt_termination"
    assert out.is_technical_failure is True


def test_recorded_error_outranks_abrupt_termination():
    rec = _record(last_run_status="error", messages=(Message("user", "go"), Message("tool", "{}")))
    out = _reconcile(rec, _llm(task_succeeded=True))
    assert out.success_signal_source == "recorded_error"


def test_long_engaged_conversation_counts_as_success():
    rec = _record(turn_count=16)
    out = _reconcile(rec, _llm(task_succeeded=None, task_success_confidence=0.6, user_sentiment="neutral"))
    assert out.task_succeeded is True
    assert out.success_signal_source == "long_engaged"


def test_long_but_frustrated_is_not_forced_to_success():
    rec = _record(turn_count=16)
    out = _reconcile(rec, _llm(task_succeeded=False, user_sentiment="frustrated"))
    assert out.task_succeeded is False
    assert out.success_signal_source == "llm_verdict"


def test_frustrated_sentiment_alone_blocks_long_engaged():
    # Isolates the sentiment guard: turn count and confidence both clear
    # their Rule 4 thresholds and the verdict is not an explicit False (it's
    # missing), so "frustrated" alone must be what disqualifies Rule 4.
    rec = _record(turn_count=16)
    out = _reconcile(
        rec,
        _llm(task_succeeded=None, user_sentiment="frustrated", task_success_confidence=0.8),
    )
    assert out.task_succeeded is False
    assert out.success_signal_source == "llm_verdict"


def test_explicit_false_verdict_alone_blocks_long_engaged():
    # Isolates the task_succeeded-is-not-False guard: turns and confidence
    # both clear and sentiment is neutral, so an explicit False verdict alone
    # must be what disqualifies Rule 4.
    rec = _record(turn_count=16)
    out = _reconcile(
        rec,
        _llm(task_succeeded=False, user_sentiment="neutral", task_success_confidence=0.8),
    )
    assert out.task_succeeded is False
    assert out.success_signal_source == "llm_verdict"


def test_low_confidence_alone_blocks_long_engaged():
    # Isolates the confidence guard: turns clear the threshold, sentiment is
    # neutral, and the verdict is missing (not an explicit False), so
    # confidence below 0.5 alone must be what disqualifies Rule 4.
    rec = _record(turn_count=16)
    out = _reconcile(
        rec,
        _llm(task_succeeded=None, user_sentiment="neutral", task_success_confidence=0.4),
    )
    assert out.task_succeeded is False
    assert out.success_signal_source == "llm_verdict"


def test_short_turn_count_alone_blocks_long_engaged():
    # Isolates the turn-count guard: confidence clears its threshold,
    # sentiment is neutral, and the verdict is missing (not an explicit
    # False), so turn_count below 15 alone must be what disqualifies Rule 4.
    rec = _record(turn_count=14)
    out = _reconcile(
        rec,
        _llm(task_succeeded=None, user_sentiment="neutral", task_success_confidence=0.8),
    )
    assert out.task_succeeded is False
    assert out.success_signal_source == "llm_verdict"


def test_llm_verdict_is_the_fallback():
    out = _reconcile(_record(), _llm(task_succeeded=False, failure_type="capability_gap"))
    assert out.task_succeeded is False
    assert out.success_signal_source == "llm_verdict"
    assert out.failure_category == "behavioral"
    assert out.failure_type == "capability_gap"


def test_missing_llm_verdict_defaults_to_failure_not_success():
    # A model that returned nothing usable must not be scored as a win.
    out = _reconcile(_record(turn_count=3), _llm(task_succeeded=None))
    assert out.task_succeeded is False


def test_success_has_no_failure_category():
    out = _reconcile(_record(), _llm(task_succeeded=True))
    assert out.failure_category is None
    assert out.is_technical_failure is False


@pytest.mark.parametrize("rating", [1, -1])
def test_feedback_records_its_own_signal_source(rating):
    out = _reconcile(_record(explicit_feedback_rating=rating), _llm())
    assert out.success_signal_source == "explicit_feedback"


@pytest.mark.parametrize(
    "failure_type,expected_category",
    [
        ("tool_error", "technical"),
        ("context_overflow", "technical"),
        ("rate_limit_error", "technical"),
        ("technical_error", "technical"),
        ("capability_gap", "behavioral"),
        ("misunderstanding", "behavioral"),
        ("quality_issue", "behavioral"),
        ("user_abandoned", "behavioral"),
        ("", "behavioral"),
    ],
)
def test_rule_5_classifies_from_the_failure_type(failure_type, expected_category):
    """The model's own verdict decides technical vs behavioral.

    Rule 5 used to hardcode "behavioral", which made `tool_error /
    behavioral` a reachable stored row and broke the admin page's
    technical-vs-behavioral split for every failure rules 2 and 3 did not
    catch. On the analyst corpus — where nothing sets `last_run_status` —
    that was almost all of them. Found by running the pipeline for real.
    """
    out = _reconcile(_record(), _llm(task_succeeded=False, failure_type=failure_type))
    assert out.success_signal_source == "llm_verdict"
    assert out.failure_category == expected_category
    assert out.is_technical_failure is (expected_category == "technical")
