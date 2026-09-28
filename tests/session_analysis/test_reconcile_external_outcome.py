"""The external-outcome rung of the reconcile ladder (autonomous-coding-agents
design §G).

New order: explicit human feedback -> external outcome -> recorded error ->
abrupt termination -> long engaged -> llm verdict. A PR merged / closed /
reverted is recorded fact about whether the work landed, so it outranks
everything the platform or the model inferred — but never a person's thumb.
"""

from __future__ import annotations

import pytest

from src.session_analysis.reconcile import (
    reconcile_external_outcome,
    reconcile_recorded_feedback,
)
from src.session_analysis.record import SUCCESS_SIGNAL_SOURCES, ConversationRecord
from tests.session_analysis.test_reconcile import _llm, _reconcile, _record


def test_signal_source_vocabulary_orders_external_outcome_second():
    assert SUCCESS_SIGNAL_SOURCES[:3] == ("explicit_feedback", "external_outcome", "recorded_error")


def test_the_record_defaults_to_no_external_outcome():
    """The analyst corpus has no external outcomes; a caller that does not
    know about the field must still build a valid record."""
    fields = ConversationRecord.__dataclass_fields__
    assert "external_outcome_rating" in fields
    assert _record().external_outcome_rating is None


def test_external_success_overrides_an_llm_failure_verdict():
    out = _reconcile(_record(external_outcome_rating=1), _llm(task_succeeded=False, failure_type="capability_gap"))
    assert out.task_succeeded is True
    assert out.success_signal_source == "external_outcome"
    assert out.failure_type == "" and out.failure_category is None


def test_external_failure_overrides_an_llm_success_verdict():
    out = _reconcile(_record(external_outcome_rating=-1), _llm(task_succeeded=True))
    assert out.task_succeeded is False
    assert out.success_signal_source == "external_outcome"
    assert out.failure_category == "behavioral"
    assert out.is_technical_failure is False
    assert out.failure_type == "quality_issue"
    assert out.failure_detail


def test_external_outcome_outranks_a_recorded_error():
    rec = _record(external_outcome_rating=1, last_run_status="error", error_types=("tool_error",))
    out = _reconcile(rec, _llm(task_succeeded=False))
    assert out.task_succeeded is True
    assert out.success_signal_source == "external_outcome"


def test_external_outcome_outranks_abrupt_termination():
    from src.session_analysis.record import Message

    rec = _record(
        external_outcome_rating=1,
        messages=(Message("user", "fix it"), Message("tool", "result")),
    )
    out = _reconcile(rec, _llm(task_succeeded=False))
    assert out.success_signal_source == "external_outcome"


def test_human_thumbs_down_beats_an_external_success():
    out = _reconcile(_record(explicit_feedback_rating=-1, external_outcome_rating=1), _llm(task_succeeded=True))
    assert out.task_succeeded is False
    assert out.success_signal_source == "explicit_feedback"


def test_human_thumbs_up_beats_an_external_failure():
    out = _reconcile(_record(explicit_feedback_rating=1, external_outcome_rating=-1), _llm(task_succeeded=False))
    assert out.task_succeeded is True
    assert out.success_signal_source == "explicit_feedback"


def test_negative_external_outcome_carries_the_model_failure_fields():
    out = reconcile_external_outcome(-1, "misunderstanding", "Fixed the wrong bug.")
    assert (out.failure_type, out.failure_detail) == ("misunderstanding", "Fixed the wrong bug.")


@pytest.mark.parametrize(
    ("explicit", "external", "expected"),
    [
        (None, None, None),
        (1, None, "explicit_feedback"),
        (-1, 1, "explicit_feedback"),
        (None, 1, "external_outcome"),
        (None, -1, "external_outcome"),
    ],
)
def test_recorded_feedback_is_the_one_definition_of_rules_1_and_2(explicit, external, expected):
    """The late-feedback sweep has no transcript; it decides through this
    function and must reach the same answer :func:`reconcile` does."""
    out = reconcile_recorded_feedback(explicit, external, "", "")
    if expected is None:
        assert out is None
        return
    assert out is not None and out.success_signal_source == expected
    full = _reconcile(
        _record(explicit_feedback_rating=explicit, external_outcome_rating=external), _llm(task_succeeded=None)
    )
    assert full == out
