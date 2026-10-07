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


def test_task_of_exactly_the_limit_is_accepted():
    assert validate_task("x" * MAX_TASK_LENGTH) == "x" * MAX_TASK_LENGTH


def test_task_one_over_the_limit_is_refused():
    with pytest.raises(MandateRefused) as exc:
        validate_task("x" * (MAX_TASK_LENGTH + 1))
    assert (exc.value.code, exc.value.status) == ("task_too_long", 422)


@pytest.mark.parametrize("task", ["\u200b", "\u200b \u00a0\u200b", "\ufeff", "\u2060\u200d", " \u00a0 "])
def test_invisible_only_task_is_required(task):
    with pytest.raises(MandateRefused) as exc:
        validate_task(task)
    assert exc.value.code == "task_required"


def test_control_characters_are_stripped():
    assert validate_task("Buy\x00 weather\x07 data") == "Buy weather data"
    with pytest.raises(MandateRefused) as exc:
        validate_task("\x00\x01\x02")
    assert exc.value.code == "task_required"


def test_invisible_padding_does_not_count_toward_the_limit():
    assert validate_task("x" * MAX_TASK_LENGTH + "\u200b" * 50) == "x" * MAX_TASK_LENGTH


@pytest.mark.parametrize(
    "task",
    [
        "WHAT   IT   IS   FOR",
        "what\tit\nis for",
        "\u00a0 what it is for \u00a0",
        "what it is for...",
        "what it is for?!",
        "what it is for:",
        '"what it is for"',
        "wh\u200bat it is for",
        "wh\x00at it is for",
        "E.G.   buy market-data lookups for the weekly report",
        "e.g. Buy  Market-Data lookups for the  weekly report.",
        "Describe   what the budget is for;",
    ],
)
def test_placeholder_bypass_by_formatting_is_refused(task):
    with pytest.raises(MandateRefused) as exc:
        validate_task(task)
    assert exc.value.code == "task_is_placeholder"


def test_real_task_containing_a_placeholder_phrase_is_allowed():
    task = "Buy what the budget is for: weather data from weather.example"
    assert validate_task(task) == task
