from __future__ import annotations

import pytest

from src.corporate_memory.check_expect import (
    EXPECT_KEYS,
    ExpectError,
    expect_to_json,
    normalise_text,
    parse_expect,
    to_benchmark_expect,
)

CBB_EXPECT_KEYS = {"must_contain", "must_not_contain", "tables", "metrics", "expected_source"}


def _raw(**overrides):
    base = {
        "must_contain": ["is_bench"],
        "must_not_contain": ["zero billable hours"],
        "tables": ["staffing.assignments"],
        "metrics": [],
        "expected_source": {"memory_item": "mi_1"},
    }
    return {**base, **overrides}


def test_the_stored_shape_is_the_benchmark_expect_block_plus_the_judged_claim():
    assert set(EXPECT_KEYS) == CBB_EXPECT_KEYS | {"must_state", "rubric"}
    assert set(expect_to_json(parse_expect(_raw()))) == CBB_EXPECT_KEYS
    claimed = parse_expect(_raw(must_contain=[], must_not_contain=[], must_state="Bench is the is_bench flag."))
    assert expect_to_json(claimed)["must_state"] == "Bench is the is_bench flag."
    assert to_benchmark_expect(claimed)["must_state"] == "Bench is the is_bench flag."


def test_promotion_into_the_benchmark_renames_only_the_source_key():
    block = to_benchmark_expect(parse_expect(_raw()), lesson_id="bench-is-the-flag")
    assert block == {
        "must_contain": ["is_bench"],
        "must_not_contain": ["zero billable hours"],
        "tables": ["staffing.assignments"],
        "metrics": [],
        "expected_source": {"memory_item_for": "bench-is-the-flag"},
    }


def test_an_annotation_source_passes_through_promotion():
    address = "keboola_metastore/conn/slug#dataset:orders/field:close_date/ai_context"
    block = to_benchmark_expect(parse_expect(_raw(expected_source={"annotation": address})))
    assert block["expected_source"] == {"annotation": address}


def test_a_check_needs_an_answer_side_expectation():
    with pytest.raises(ExpectError) as exc:
        parse_expect(_raw(must_contain=[], must_not_contain=[]))
    assert exc.value.code == "answer_expectation_required"
    assert parse_expect(_raw(must_contain=[], must_not_contain=[], must_state="Bench is is_bench.")).must_state


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"must_contain": [""]}, "empty_literal"),
        ({"must_contain": ["x" * 121]}, "literal_too_long"),
        ({"must_contain": ["a", "b", "c", "d", "e", "f"]}, "too_many_literals"),
        ({"tables": ["bad table; drop"]}, "invalid_id"),
        ({"expected_source": {"memory_item": "mi_1", "annotation": "x"}}, "invalid_expected_source"),
        ({"surprise": True}, "unknown_key"),
        ({"must_state": " "}, "empty_state"),
        ({"must_state": "x" * 301}, "state_too_long"),
        ({"must_state": ["a claim"]}, "invalid_state"),
    ],
)
def test_invalid_shapes_are_refused(overrides, code):
    with pytest.raises(ExpectError) as exc:
        parse_expect(_raw(**overrides))
    assert exc.value.code == code


def test_normalisation_is_case_width_and_space_insensitive():
    assert normalise_text("  Is_Bench  FLAG ") == "is_bench flag"
    assert normalise_text("ｉｓ＿ｂｅｎｃｈ") == "is_bench"


@pytest.mark.parametrize(
    ("field", "code"),
    [
        ("must_contain", "invalid_literal"),
        ("must_not_contain", "invalid_literal"),
        ("tables", "invalid_id"),
        ("metrics", "invalid_id"),
    ],
)
@pytest.mark.parametrize("bad", ["abc", {"a": "b"}, [None], [1], ["ok", 2]])
def test_a_field_must_be_a_list_of_strings(field, code, bad):
    with pytest.raises(ExpectError) as exc:
        parse_expect(_raw(**{field: bad}))
    assert exc.value.code == code


def test_a_null_field_means_empty():
    expect = parse_expect(_raw(must_not_contain=None, tables=None, metrics=None))
    assert expect.must_not_contain == () and expect.tables == () and expect.metrics == ()
