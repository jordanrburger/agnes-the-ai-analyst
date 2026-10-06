import pytest

from src.wallet.mandates import MAX_TASK_LENGTH, MandateRefused, validate_task


def test_task_is_trimmed():
    assert validate_task("  Buy weather data  ") == "Buy weather data"


def test_short_and_question_tasks_are_allowed():
    assert validate_task("Buy weather data") == "Buy weather data"
    assert validate_task("Can the agent buy the report?") == "Can the agent buy the report?"


@pytest.mark.parametrize("task", ["", "   ", "\n\t"])
def test_blank_task_is_required(task):
    with pytest.raises(MandateRefused) as exc:
        validate_task(task)
    assert (exc.value.code, exc.value.status) == ("task_required", 422)


@pytest.mark.parametrize(
    "task",
    [
        "What it is for",
        "what the money is for.",
        "  Describe what the budget is for.  ",
        "WHAT SHOULD THE AGENT BUY?",
        "Task",
    ],
)
def test_shipped_label_text_is_refused(task):
    with pytest.raises(MandateRefused) as exc:
        validate_task(task)
    assert (exc.value.code, exc.value.status) == ("task_is_placeholder", 422)


def test_shipped_example_is_refused_even_with_prefix():
    from src.wallet.mandates import TASK_EXAMPLE

    for text in (TASK_EXAMPLE, f"e.g. {TASK_EXAMPLE}"):
        with pytest.raises(MandateRefused) as exc:
            validate_task(text)
        assert exc.value.code == "task_is_placeholder"


def test_length_is_checked_after_trimming():
    assert validate_task(" " + "x" * MAX_TASK_LENGTH) == "x" * MAX_TASK_LENGTH
    with pytest.raises(MandateRefused) as exc:
        validate_task("x" * (MAX_TASK_LENGTH + 1))
    assert exc.value.code == "task_too_long"
