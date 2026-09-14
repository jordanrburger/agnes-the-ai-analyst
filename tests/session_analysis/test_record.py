from datetime import UTC, datetime

from src.session_analysis.record import (
    SOURCES,
    TASK_CATEGORIES,
    ConversationRecord,
    Message,
)


def _record(**overrides):
    base = dict(
        source="chat",
        thread_id="t1",
        conversation_start=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        conversation_end=datetime(2026, 9, 1, 10, 5, tzinfo=UTC),
        transcript="user: hi\nassistant: hello",
        messages=(Message("user", "hi"), Message("assistant", "hello")),
        turn_count=1,
        message_count=2,
        tool_call_count=0,
        tool_names=(),
        tool_error_count=0,
        last_run_status="ok",
        error_types=(),
        explicit_feedback_rating=None,
        total_tokens=100,
        total_cost=0.001,
        primary_model="test-model",
    )
    base.update(overrides)
    return ConversationRecord(**base)


def test_record_is_frozen():
    rec = _record()
    try:
        rec.thread_id = "other"  # type: ignore[misc]
    except Exception as exc:
        assert "frozen" in str(exc).lower() or exc.__class__.__name__ == "FrozenInstanceError"
    else:
        raise AssertionError("ConversationRecord must be immutable")


def test_has_error_false_when_clean():
    assert _record().has_error is False


def test_has_error_true_from_error_types():
    assert _record(error_types=("rate_limited",)).has_error is True


def test_has_error_true_from_run_status():
    assert _record(last_run_status="error").has_error is True


def test_vocabularies_are_closed_sets():
    assert "data-analysis" in TASK_CATEGORIES
    assert "other" in TASK_CATEGORIES
    assert set(SOURCES) == {"chat", "analyst"}
