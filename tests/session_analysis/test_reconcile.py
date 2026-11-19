from dataclasses import replace
from datetime import UTC, datetime

import pytest

from src.session_analysis.deterministic import compute_deterministic, is_probe
from src.session_analysis.reconcile import LlmFacets, reconcile, reconcile_explicit_feedback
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
        "user_sentiment": "neutral",
        "task_success_confidence": 0.8,
        "explicit_feedback": "",
    }
    base.update(overrides)
    return LlmFacets(**base)


def _reconcile(record, llm):
    return reconcile(record, compute_deterministic(record), llm)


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


def test_a_run_recorded_as_stopped_is_a_technical_failure():
    out = _reconcile(_record(run_end_reason="context_exhausted"), _llm(task_succeeded=True))
    assert (out.task_succeeded, out.failure_type, out.success_signal_source) == (False, "context_overflow", "run_end")
    assert out.is_technical_failure is True


def test_a_cancelled_run_leaves_the_verdict_to_the_model():
    out = _reconcile(_record(run_end_reason="cancelled"), _llm(task_succeeded=True))
    assert (out.task_succeeded, out.success_signal_source) == (True, "llm_verdict")


def test_a_stopped_run_is_not_a_probe():
    rec = _record(
        run_end_reason="timed_out",
        messages=(Message("user", "reply with exactly OK"), Message("assistant", "OK")),
        tool_names=(),
        tool_call_count=0,
        turn_count=1,
    )
    assert is_probe(rec) is False
    assert is_probe(replace(rec, run_end_reason=None)) is True


def test_a_thumb_outranks_a_recorded_stop():
    out = _reconcile(_record(run_end_reason="error", explicit_feedback_rating=1), _llm(task_succeeded=False))
    assert (out.task_succeeded, out.success_signal_source) == (True, "explicit_feedback")


def test_abrupt_termination_after_tool():
    rec = _record(messages=(Message("user", "go"), Message("tool", "{}")))
    out = _reconcile(rec, _llm(task_succeeded=True))
    assert out.task_succeeded is False
    assert out.success_signal_source == "abrupt_termination"
    assert out.failure_type == "abrupt_termination"
    assert out.is_technical_failure is True


def test_a_chat_turn_that_ran_tools_and_left_no_text_is_an_abrupt_ending():
    rec = _record(messages=(Message("user", "go"), Message("assistant", "")), last_turn_tool_names=("query",))
    out = _reconcile(rec, _llm(task_succeeded=True))
    assert (out.task_succeeded, out.success_signal_source) == (False, "abrupt_termination")
    assert out.is_technical_failure is True


@pytest.mark.parametrize(
    "overrides",
    [
        {"last_turn_tool_names": ("query", "AskUserQuestion")},
        {"last_turn_tool_names": ()},
        {"source": "analyst"},
        {"unattended": True},
        {"messages": (Message("user", "go"), Message("assistant", "Here it is."))},
        {"messages": (Message("user", "go"), Message("tool", "{}")), "run_yielded": True},
    ],
)
def test_other_endings_leave_the_verdict_to_the_model(overrides):
    base = {"messages": (Message("user", "go"), Message("assistant", "")), "last_turn_tool_names": ("query",)}
    rec = _record(**{**base, **overrides})
    out = _reconcile(rec, _llm(task_succeeded=True))
    assert (out.task_succeeded, out.success_signal_source) == (True, "llm_verdict")


def test_recorded_error_outranks_abrupt_termination():
    rec = _record(last_run_status="error", messages=(Message("user", "go"), Message("tool", "{}")))
    out = _reconcile(rec, _llm(task_succeeded=True))
    assert out.success_signal_source == "recorded_error"


def test_long_engaged_conversation_counts_as_success():
    rec = _record(turn_count=16)
    out = _reconcile(rec, _llm(task_succeeded=None, task_success_confidence=0.6, user_sentiment="neutral"))
    assert out.task_succeeded is True
    assert out.success_signal_source == "long_engaged"


@pytest.mark.parametrize(
    ("turn_count", "task_succeeded", "user_sentiment", "confidence"),
    [
        pytest.param(16, None, "frustrated", 0.8, id="frustrated"),
        pytest.param(16, False, "neutral", 0.8, id="explicit_false"),
        pytest.param(16, None, "neutral", 0.4, id="low_confidence"),
        pytest.param(14, None, "neutral", 0.8, id="short_turns"),
    ],
)
def test_a_single_disqualifier_blocks_long_engaged(turn_count, task_succeeded, user_sentiment, confidence):
    rec = _record(turn_count=turn_count)
    out = _reconcile(
        rec,
        _llm(task_succeeded=task_succeeded, user_sentiment=user_sentiment, task_success_confidence=confidence),
    )
    assert out.task_succeeded is False
    assert out.success_signal_source == "llm_verdict"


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


# ---------------------------------------------------------------------------
# Rule 1, reachable on its own — the late-feedback sweep's entry point.
#
# The sweep (``app/worker/kinds_session_facets.py``) re-decides a stored
# verdict when feedback lands after extraction. It has no transcript and no
# LLM call, so it cannot build a ``ConversationRecord`` or
# ``DeterministicFacets`` to call :func:`reconcile` with — and inventing
# stand-ins for them would mean a future rule change silently decides the
# sweep's verdict from dummy data. It calls this instead, and
# :func:`reconcile`'s own Rule 1 calls the same function, so the rule has one
# definition rather than two that drift.
# ---------------------------------------------------------------------------


def test_explicit_feedback_positive_is_a_success():
    out = reconcile_explicit_feedback(1, "capability_gap", "detail that no longer applies")
    assert out.task_succeeded is True
    assert out.success_signal_source == "explicit_feedback"
    assert out.failure_category is None
    assert out.is_technical_failure is False
    # A thumbs-up clears the stored failure outright; carrying the old type
    # forward would leave a "successful" row still labelled with a failure.
    assert out.failure_type == ""
    assert out.failure_detail == ""


def test_explicit_feedback_negative_carries_the_model_failure_fields():
    out = reconcile_explicit_feedback(-1, "capability_gap", "Asked for X, got Y.")
    assert out.task_succeeded is False
    assert out.success_signal_source == "explicit_feedback"
    assert out.failure_category == "behavioral"
    assert out.is_technical_failure is False
    assert out.failure_type == "capability_gap"
    assert out.failure_detail == "Asked for X, got Y."


def test_explicit_feedback_negative_falls_back_when_the_model_said_nothing():
    out = reconcile_explicit_feedback(-1, "", "")
    assert out.task_succeeded is False
    assert out.failure_type == "quality_issue"
    assert out.failure_detail == "User rated the answer negatively."


@pytest.mark.parametrize("rating", [1, -1])
def test_reconcile_rule_1_delegates_to_reconcile_explicit_feedback(rating):
    """Rule 1 is the sweep's contract: whenever a rating exists, the full
    reconciliation must agree with the standalone function EXACTLY.

    This is what stops the sweep from drifting away from the walk. A new rule
    inserted above Rule 1 — or Rule 1 growing a condition the sweep cannot
    see — breaks here rather than silently giving a swept conversation a
    different verdict from a freshly extracted one.
    """
    rec = _record(
        explicit_feedback_rating=rating,
        # Everything else screams "technical failure": a recorded error,
        # terminal error types, and (via the messages below) a conversation
        # that died on a tool result. Rule 1 must still win.
        last_run_status="error",
        error_types=("rate_limited",),
        messages=(Message("user", "hi"), Message("tool", "{}")),
        turn_count=40,
    )
    llm = _llm(task_succeeded=False, failure_type="capability_gap", failure_detail="d")
    assert _reconcile(rec, llm) == reconcile_explicit_feedback(rating, "capability_gap", "d")
