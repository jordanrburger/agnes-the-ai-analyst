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


class TestAlreadyExtracted:
    """The shared "is this conversation state already done" decision.

    It is what stops the repository's freshness guard from becoming a paid
    loop: if a driver re-offers a conversation whose stored row is AHEAD of
    it, every tick pays for an extraction whose write is then refused.
    """

    END = datetime(2026, 9, 1, 10, 5, tzinfo=UTC)

    def test_nothing_stored_is_not_extracted(self):
        from src.session_analysis.record import already_extracted

        assert already_extracted(None, self.END) is False

    def test_same_state_same_generation_is_done(self):
        from src.session_analysis.record import PROMPT_VERSION, already_extracted

        assert already_extracted((self.END, PROMPT_VERSION), self.END) is True

    def test_a_newer_stored_generation_is_ahead_of_us_not_stale(self):
        """The case exact-tuple equality got wrong.

        An old worker still running during a prompt rollout would re-extract
        every conversation the new generation had already done — paying for a
        call each time, and having each write refused by the repository guard.
        """
        from src.session_analysis.record import PROMPT_VERSION, already_extracted

        assert already_extracted((self.END, PROMPT_VERSION + 1), self.END) is True

    def test_an_older_stored_generation_must_be_reprocessed(self):
        """A PROMPT_VERSION bump reprocessing the backlog is the whole point
        of the bump; this is the case that must NOT be skipped."""
        from src.session_analysis.record import PROMPT_VERSION, already_extracted

        assert already_extracted((self.END, PROMPT_VERSION - 1), self.END) is False

    def test_a_different_conversation_state_is_never_done(self):
        from src.session_analysis.record import PROMPT_VERSION, already_extracted

        moved_on = datetime(2026, 9, 1, 10, 10, tzinfo=UTC)
        assert already_extracted((self.END, PROMPT_VERSION + 1), moved_on) is False

    def test_a_null_stored_version_is_older_than_anything(self):
        from src.session_analysis.record import already_extracted

        assert already_extracted((self.END, None), self.END) is False


def test_user_id_defaults_to_none():
    from datetime import UTC, datetime

    from src.session_analysis.record import ConversationRecord

    record = ConversationRecord(
        source="chat",
        thread_id="t",
        conversation_start=datetime(2026, 9, 1, tzinfo=UTC),
        conversation_end=datetime(2026, 9, 1, tzinfo=UTC),
        transcript="",
        messages=(),
        turn_count=0,
        message_count=0,
        tool_call_count=0,
        tool_names=(),
        tool_error_count=0,
        last_run_status=None,
        error_types=(),
        explicit_feedback_rating=None,
        total_tokens=None,
        total_cost=None,
        primary_model=None,
    )
    assert record.user_id is None
