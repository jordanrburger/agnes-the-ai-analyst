"""`response_format: json_schema` — server-side structured output (V1b Task 7).

`app.chat.structured_output.validate`/`schema_directive` are pure-function
unit tests; the API section drives `POST /api/v1/agents/{slug}/responses`
with a fake `run_one_shot` (same seam `test_agent_responses_api.py` uses)
returning a canned answer, to exercise the 200-with-`parsed` and
422-`schema_validation_failed` wiring end to end — including that the 422 is
stored under an `Idempotency-Key` and replayed verbatim (no re-run) like any
other terminal response (C13)."""

from __future__ import annotations

import http.server
import json
import threading
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token
from app.chat import structured_output
from app.chat.structured_output import response_format_error, schema_directive, validate
from src import schema_evaluation

# ---------------------------------------------------------------------------
# structured_output.validate / schema_directive — pure unit tests
# ---------------------------------------------------------------------------

_SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}, "age": {"type": "integer"}},
    "required": ["name", "age"],
}
_RESPONSE_FORMAT = {"type": "json_schema", "schema": _SCHEMA}


def test_validate_valid_json_matching_schema():
    ok, parsed, err = validate('{"name": "Ada", "age": 30}', _RESPONSE_FORMAT)
    assert ok is True
    assert parsed == {"name": "Ada", "age": 30}
    assert err is None


def test_validate_tolerates_fenced_json_block():
    answer = '```json\n{"name": "Ada", "age": 30}\n```'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True
    assert parsed == {"name": "Ada", "age": 30}
    assert err is None


def test_validate_tolerates_fenced_block_without_json_tag():
    answer = '```\n{"name": "Ada", "age": 30}\n```'
    ok, parsed, _err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True
    assert parsed == {"name": "Ada", "age": 30}


def test_validate_unfenced_json_with_embedded_fence_in_string_value():
    """A correct, unfenced top-level JSON answer whose string value happens
    to contain an embedded ```-fenced snippet must parse as-is — not get
    mangled by a fence fallback scanning for ANY triple-backtick pair in the
    whole answer and returning only the substring between them."""
    schema = {"type": "object"}
    answer = '{"snippet": "here is code: ```python\\nprint(1)\\n``` end"}'
    ok, parsed, err = validate(answer, {"type": "json_schema", "schema": schema})
    assert ok is True
    assert parsed == {"snippet": "here is code: ```python\nprint(1)\n``` end"}
    assert err is None


def test_validate_malformed_json_returns_error():
    ok, parsed, err = validate("not json at all {", _RESPONSE_FORMAT)
    assert ok is False
    assert parsed is None
    assert err
    assert "json" in err.lower()


def test_validate_schema_violation_returns_error():
    ok, parsed, err = validate('{"name": "Ada"}', _RESPONSE_FORMAT)  # missing "age"
    assert ok is False
    assert parsed is None
    assert err


def test_validate_non_json_schema_response_format_is_ignored():
    ok, parsed, err = validate("literally anything, not even json", {"type": "text"})
    assert ok is True
    assert parsed is None
    assert err is None


def test_validate_none_response_format_is_ignored():
    ok, parsed, err = validate("anything", None)
    assert ok is True
    assert parsed is None
    assert err is None


def test_schema_directive_mentions_json_and_embeds_schema():
    directive = schema_directive(_RESPONSE_FORMAT)
    assert "JSON" in directive
    assert "name" in directive
    assert "age" in directive


def test_schema_directive_defaults_to_the_json_being_the_whole_response():
    directive = schema_directive(_RESPONSE_FORMAT)
    assert "Respond ONLY" in directive
    assert "```json" not in directive


def test_schema_directive_keep_prose_asks_for_the_json_last_in_a_fence():
    """A scheduled run's conversation is read by a person afterwards: the answer
    stays an answer and the JSON closes it. Asked for JSON alone, the same chat
    reads as a wall of markdown escaped inside a JSON string."""
    directive = schema_directive(_RESPONSE_FORMAT, keep_prose=True)
    assert "Respond ONLY" not in directive
    assert "```json" in directive
    assert "very last thing" in directive
    assert '"age"' in directive  # the schema rides along


# ---------------------------------------------------------------------------
# prose before the JSON
#
# The answer of a tool-using turn is ALL the text the turn produced, so the
# sentence a model writes before its first tool call arrives glued to the JSON it
# ends with. A strict parse rejected two paid runs of a scheduled briefing on the
# first day it was set up, for one such sentence each.
# ---------------------------------------------------------------------------

_PERSON = {"name": "Ada", "age": 30}


def test_validate_takes_the_json_that_ends_an_answer_written_after_prose():
    answer = 'I\'ll start by checking the previous run state.\n\n{"name": "Ada", "age": 30}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True and err is None
    assert parsed == _PERSON


def test_validate_takes_the_outermost_value_when_nested_objects_open_their_own_lines():
    """Models write a long value with one item per line, so nested objects open
    lines of their own. Only the outermost runs to the end of the answer from a
    line start with nothing left over."""
    schema = {"type": "object", "required": ["items"], "properties": {"items": {"type": "array"}}}
    answer = 'Working on it.\n\n{"items": [\n{"id": 1},\n{"id": 2}\n]}'
    ok, parsed, err = validate(answer, {"type": "json_schema", "schema": schema})
    assert ok is True, err
    assert parsed == {"items": [{"id": 1}, {"id": 2}]}


def test_validate_takes_an_indented_value_after_prose():
    ok, parsed, err = validate('Working.\n\n    {"name": "Ada", "age": 30}\n', _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_takes_the_last_json_value_when_the_answer_holds_two():
    answer = 'Draft:\n{"name": "Draft", "age": 1}\nOn reflection:\n{"name": "Ada", "age": 30}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_takes_a_fenced_value_that_closes_an_answer():
    answer = 'The briefing is above.\n\n```json\n{"name": "Ada", "age": 30}\n```'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_takes_a_fenced_value_with_prose_after_it():
    answer = 'Here it is:\n```json\n{"name": "Ada", "age": 30}\n```\nHope this helps!'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_takes_the_last_fenced_value_not_an_earlier_example_the_prose_quoted():
    answer = (
        "Run this first:\n```bash\nls -la\n```\n"
        'The config says:\n```json\n{"unrelated": true}\n```\n'
        'Outcome:\n```json\n{"name": "Ada", "age": 30}\n```'
    )
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_takes_a_fenced_value_whose_own_strings_hold_a_fence():
    """The fence markers inside the value are string content, not the end of the
    block. Parsing the value from where it opens gets that right; pairing up the
    ``` markers would not."""
    answer = 'Notes.\n```json\n{"name": "Ada", "age": 30, "code": "```py\\npass\\n```"}\n```'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == {**_PERSON, "code": "```py\npass\n```"}


def test_validate_does_not_read_a_value_written_on_the_fence_line_as_fenced():
    """```json {...} ``` on one line is a paragraph with inline code (in CommonMark a
    fence's info string holds no backtick), not a fenced block. Reading it as one needs a
    special case for a closing marker in the middle of a line, and that special case let
    whatever came after the marker, inside the block, become part of the outcome."""
    ok, parsed, err = validate('Done.\n```json {"name": "Ada", "age": 30} ```\nBye.', _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_does_not_treat_a_fence_in_the_middle_of_a_line_as_a_fence():
    """A fence opens a line (CommonMark's rule). That is also why a ``` inside a
    string of a JSON value is never mistaken for one."""
    ok, parsed, err = validate('Done. ```json {"name": "Ada", "age": 30} ``` Bye.', _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_takes_a_fenced_value_with_backticks_in_its_strings_and_prose_after_it():
    """The value is parsed from its opening fence, so a ``` inside one of its strings
    does not end it; pairing up the ``` markers would cut the value in half."""
    answer = 'Notes.\n```json\n{"name": "Ada", "age": 30, "code": "```py\\npass\\n```"}\n```\nHope this helps!'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == {**_PERSON, "code": "```py\npass\n```"}


def test_validate_takes_the_last_json_block_when_prose_follows_it():
    answer = (
        'Example:\n```json\n{"name": "Draft", "age": 1}\n```\n'
        'Outcome:\n```json\n{"name": "Ada", "age": 30}\n```\nHope this helps!'
    )
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_does_not_fall_back_to_an_earlier_example_when_the_last_json_block_is_malformed():
    """The example matches the schema; the outcome after it was cut off. Recording the
    example as the run's outcome would report a success the run never had."""
    answer = 'Example:\n```json\n{"name": "Draft", "age": 1}\n```\nOutcome:\n```json\n{"name": "Ada",\n```'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_refuses_a_last_json_block_that_its_fence_does_not_close():
    answer = 'Working.\n```json\n{"name": "Ada", "age": 30} and then some prose\n'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_takes_an_untagged_fenced_value_with_prose_after_it():
    answer = 'Here:\n```\n{"name": "Ada", "age": 30}\n```\nBye.'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_is_not_thrown_by_json_looking_prose_after_the_closing_fence():
    """A closing fence followed by a line that opens with a bracket is not another
    fenced block to be judged."""
    answer = 'Done.\n```json\n{"name": "Ada", "age": 30}\n```\n[1] see the linked review'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


@pytest.mark.parametrize(
    "answer",
    [
        # The answer was cut off inside an outer value; the last complete child sits at
        # the end and matches the schema, but recording it would report a success the
        # run never had.
        'Working.\n```json\n{\n"pending": [\n{"name": "Ada", "age": 30}',
        'Working.\n{\n"pending": [\n{"name": "Ada", "age": 30}',
        'Working.\n{\n"pending": [\n{"name": "Ada", "age": 30},\n{"name": "Bob", "age": 4',
    ],
)
def test_validate_does_not_record_the_last_complete_child_of_a_truncated_value(answer):
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_does_not_record_the_last_line_of_a_truncated_value_as_a_scalar():
    ok, parsed, err = validate('Working.\n{\n"a": [\n1,\n2', {"type": "json_schema", "schema": {"type": "integer"}})
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_is_not_blocked_by_decoy_lines_that_fail_at_once():
    """A prose line that merely begins with a brace fails where it stands; it says
    nothing about what comes after it."""
    answer = 'Working.\n{TODO}\n[see below\n\n{"name": "Ada", "age": 30}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_takes_a_bare_final_block_over_an_earlier_json_example():
    answer = (
        'Example:\n```json\n{"name": "Draft", "age": 1}\n```\nOutcome:\n```\n{"name": "Ada", "age": 30}\n```\nThanks'
    )
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_takes_a_json_final_block_over_an_earlier_bare_example():
    answer = (
        'Example:\n```\n{"name": "Draft", "age": 1}\n```\nOutcome:\n```json\n{"name": "Ada", "age": 30}\n```\nThanks'
    )
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_does_not_fall_back_past_a_malformed_bare_final_block():
    answer = 'Example:\n```json\n{"name": "Draft", "age": 1}\n```\nOutcome:\n```\n{"name": "Ada",\n```\nThanks'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_skips_a_snippet_in_another_language_after_the_outcome():
    answer = 'Outcome:\n```json\n{"name": "Ada", "age": 30}\n```\nTo reproduce:\n```bash\nls -la\n```'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


@pytest.mark.parametrize(
    "answer",
    [
        # The outer value opened MID-LINE and was cut off after a complete child: the scan
        # does not look for openers there, but the child continues the line before it.
        'Result: {\n"pending": [\n{"name": "Ada", "age": 30}',
        'Result: {"pending": [\n{"name": "Ada", "age": 30}',
        'Result: {"pending": [{"name": "Bob", "age": 4},\n{"name": "Ada", "age": 30}',
        "Result: [\n1,\n2",
    ],
)
def test_validate_does_not_record_a_child_of_a_cut_off_value_that_opened_mid_line(answer):
    ok, parsed, err = validate(answer, {"type": "json_schema", "schema": {}})
    assert ok is False and parsed is None
    assert "not valid JSON" in err


@pytest.mark.parametrize(
    "lead_in",
    ["Here it is.", "Outcome:", "Done", "(see above)", "", "Checking the previous state,", "First,", "Working, then,"],
)
def test_validate_takes_a_value_that_follows_a_line_that_does_not_continue_a_structure(lead_in):
    ok, parsed, err = validate(f'Working.\n{lead_in}\n{{"name": "Ada", "age": 30}}', _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_takes_a_fenced_value_from_an_answer_with_windows_line_endings():
    answer = 'Working.\r\n```json\r\n{"name": "Ada", "age": 30}\r\n```\r\nBye.'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_takes_the_outcome_not_json_quoted_in_a_snippet_in_another_language():
    """A shell snippet the prose quoted can hold JSON (`curl -d ...`), and it is the last
    thing in the answer. It is not the outcome; the json block before it is."""
    answer = 'Outcome:\n```json\n{"name": "Ada", "age": 30}\n```\nTo reproduce:\n```bash\n{"foo": 1}\n```'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


@pytest.mark.parametrize("language", ["bash", "python", "yaml", "javascript"])
def test_validate_does_not_take_json_from_an_unclosed_snippet_in_another_language(language):
    ok, parsed, err = validate(f'Working.\n```{language}\n{{"name": "Ada", "age": 30}}', _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


@pytest.mark.parametrize("example", ['{"x": NaN}', '{"x": 1e999}', "[Infinity]"])
def test_validate_is_not_blocked_by_an_earlier_example_that_holds_a_non_json_number(example):
    """The example fails on its content, not its syntax: it ends where the syntax says,
    and the outcome after it is still found."""
    answer = f'For instance:\n{example}\n\nOutcome:\n{{"name": "Ada", "age": 30}}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


@pytest.mark.parametrize("closer", ["```extra", "```json", "```{}", "```}"])
def test_validate_refuses_a_fenced_value_whose_closing_fence_carries_text(closer):
    """A closing fence carries nothing but whitespace. What follows the value here is
    not a closing fence, so the block is not closed and the answer is malformed."""
    answer = f'Working.\n```json\n{{"name": "Ada", "age": 30}}\n{closer}\nBye.'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_takes_a_fenced_value_whose_closing_fence_has_trailing_spaces():
    answer = 'Working.\n```json\n{"name": "Ada", "age": 30}\n```   \nBye.'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


@pytest.mark.parametrize(
    ("schema", "tail", "expected"),
    [
        ({"type": "integer"}, "42", 42),
        ({"type": "number"}, "-1.5e3", -1500.0),
        ({"type": "boolean"}, "true", True),
        ({"type": "string"}, '"done"', "done"),
        ({"type": "array"}, "[1, 2]", [1, 2]),
    ],
)
def test_validate_takes_a_value_that_is_the_last_line_after_prose(schema, tail, expected):
    """A scalar cannot open a line the scan would find in prose, but a schema may ask
    for one and it can BE the last line."""
    ok, parsed, err = validate(f"Checking the prior run.\n\n{tail}", {"type": "json_schema", "schema": schema})
    assert ok is True, err
    assert parsed == expected


def test_validate_takes_a_fenced_scalar_after_prose():
    ok, parsed, err = validate(
        "Checking.\n\n```json\n42\n```\n", {"type": "json_schema", "schema": {"type": "integer"}}
    )
    assert ok is True, err
    assert parsed == 42


@pytest.mark.parametrize(
    "last_line",
    ["1. **the first item**", "2026-09-25 was a Friday", "true story: nothing changed", "- 42", "Done."],
)
def test_validate_does_not_mistake_a_prose_last_line_for_a_scalar(last_line):
    ok, parsed, err = validate(f"Checking.\n{last_line}", {"type": "json_schema", "schema": {}})
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_survives_prose_json_and_the_trailers():
    answer = (
        'Checking.\n\n{"name": "Ada", "age": 30}\n\n```next_actions\n- Chart it\n```\n\n```sources\ntable: orders\n```'
    )
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_survives_prose_a_fenced_value_and_the_trailer():
    answer = 'A readable answer.\n\n```json\n{"name": "Ada", "age": 30}\n```\n\n```next_actions\n- Go on\n```'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_still_refuses_prose_after_an_unfenced_value():
    """What the scan accepts is a value that ENDS the answer. Text after a bare
    value means it was not the answer's last word."""
    ok, parsed, err = validate('{"name": "Ada", "age": 30}\n\nHope this helps!', _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_still_refuses_a_value_that_starts_in_the_middle_of_a_sentence():
    ok, parsed, err = validate('The result is {"name": "Ada", "age": 30}', _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_still_checks_the_schema_of_a_value_found_after_prose():
    ok, parsed, err = validate('Working.\n\n{"name": "Ada"}', _RESPONSE_FORMAT)  # missing "age"
    assert ok is False and parsed is None
    assert "does not match schema" in err


@pytest.mark.parametrize("tail", ['{"n": NaN}', "[1, Infinity]", '{"n": 1e999}'])
def test_validate_refuses_the_non_json_numbers_after_prose_too(tail):
    ok, parsed, err = validate(f"Working.\n\n{tail}", {"type": "json_schema", "schema": {}})
    assert ok is False and parsed is None
    assert "not valid JSON" in err


@pytest.mark.parametrize("depth", [101, 5000, 100_000])
def test_validate_refuses_a_too_deeply_nested_value_after_prose(depth):
    """The same limit as for a bare answer, and the scan for a value must not
    crash on hostile nesting: the recursion error a deep value raises is a verdict."""
    ok, parsed, err = validate("Working.\n\n" + "[" * depth + "]" * depth, {"type": "json_schema", "schema": {}})
    assert ok is False and parsed is None
    assert "not valid JSON" in err


@pytest.mark.parametrize("decoys", [70, 1500])
def test_validate_is_not_starved_by_decoy_lines_before_the_outcome(decoys):
    """Log-like lines that open with a bracket fail where they stand and cost nothing;
    they must not use up what the outcome after them needs. (A bound on the FIRST few
    brace-led lines used to starve exactly the outermost value.)"""
    person = '{\n"name": "Ada",\n"age": 30\n}'
    answer = "".join(f"[ ] item {n}\n" for n in range(decoys)) + "Result:\n" + person
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_gives_up_after_a_bounded_number_of_candidates():
    """The parsing work is linear however many candidates there are (see the test after
    this one); what the bound caps is the per-candidate overhead on hostile text."""
    from app.chat.structured_output import _MAX_TRAILING_JSON_ATTEMPTS

    person = '{\n"name": "Ada",\n"age": 30\n}'
    within = "[ ] x\n" * (_MAX_TRAILING_JSON_ATTEMPTS - 5) + person
    ok, parsed, err = validate(within, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON

    beyond = "[ ] x\n" * (_MAX_TRAILING_JSON_ATTEMPTS + 5) + person
    ok, parsed, err = validate(beyond, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_parses_each_region_of_the_answer_once(monkeypatch):
    """A value that was read and did not end the answer covers every candidate inside it:
    a pretty-printed example with hundreds of nested objects is one parse, not hundreds."""
    import json

    import app.chat.structured_output as so

    calls = []
    real = so._decode_at

    def counting(text, position):
        calls.append(position)
        return real(text, position)

    monkeypatch.setattr(so, "_decode_at", counting)
    example = json.dumps({"items": [{"i": n} for n in range(500)]}, indent=2)
    answer = f'For instance:\n{example}\n\nOutcome:\n{{"name": "Ada", "age": 30}}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON
    assert len(calls) <= 4


def test_validate_takes_the_value_that_ends_the_answer_over_a_fenced_block_before_it():
    answer = 'Example:\n```json\n{"name": "Draft", "age": 1}\n```\nOutcome:\n{"name": "Ada", "age": 30}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_takes_the_value_that_ends_the_answer_even_after_a_fenced_outcome():
    """The rule is positional: the value that ENDS the answer is the one taken. A value
    the prose adds after a fenced outcome therefore wins over it (the directive asks for
    the fenced block to be the last thing, so this is an answer that broke it)."""
    answer = 'Outcome:\n```json\n{"name": "Ada", "age": 30}\n```\nFor reference:\n{"name": "Template", "age": 0}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == {"name": "Template", "age": 0}


def test_validate_does_not_record_the_child_of_a_cut_off_value_that_was_refused_for_its_content():
    """The outer value holds a constant that is not JSON, and was cut off after a complete
    child. Where its syntax reads to is where the scan skips to."""
    answer = 'Result:\n{\n"n": NaN,\n"list": [\n{"name": "Ada", "age": 30}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


@pytest.mark.parametrize(
    "tail",
    [
        "Report.\n{",
        'Report.\n{\n"name": "Ada",',
        'Report.\n```json\n{\n"name": "Ada", "age": 30,',
        'Report.\n{"name": "Ada", "age": 30, "note": "cut off inside a str',
    ],
)
def test_validate_refuses_an_answer_cut_off_where_the_outcome_was_even_after_a_quoted_example(tail):
    """The quoted example matches the schema, the outcome after it was cut off. Taking
    the example would record something the run never produced (for a schedule, its own
    previous outcome echoed back) as a success."""
    answer = 'Previous outcome:\n```json\n{"name": "Draft", "age": 1}\n```\n' + tail
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "never finished" in err


def test_validate_does_not_fall_back_to_a_quoted_example_when_the_last_value_is_not_json():
    answer = 'Example:\n```json\n{"name": "Draft", "age": 1}\n```\nOutcome:\n{"n": NaN}'
    ok, parsed, err = validate(answer, {"type": "json_schema", "schema": {}})
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_takes_a_json_variant_block_over_an_earlier_example():
    answer = 'Previous:\n```json\n{"name": "Draft", "age": 1}\n```\nReport.\n```jsonc\n{"name": "Ada", "age": 30}\n```'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_does_not_skip_a_malformed_json_variant_block_for_an_earlier_example():
    answer = (
        'Previous:\n```json\n{"name": "Draft", "age": 1}\n```\n'
        'Report.\n```jsonc\n{"name": "Ada", "age": 30} // a comment\n```\nBye.'
    )
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


@pytest.mark.parametrize("stray", ["```", "```   "])
def test_validate_ignores_a_stray_fence_line_after_the_outcome(stray):
    answer = f'Outcome:\n```json\n{{"name": "Ada", "age": 30}}\n```\n{stray}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


@pytest.mark.parametrize(
    "final",
    ['{"name": "New",}', "{'name': 'New'}", '{"name": "New" "age": 1}', "[1, 2,]"],
)
def test_validate_does_not_fall_back_to_a_quoted_example_when_the_final_value_is_malformed(final):
    """The example matches the schema; the outcome after it does not parse. Recording the
    example would report a success the run never had."""
    answer = f'Example:\n```json\n{{"name": "Old", "age": 1}}\n```\nOutcome:\n{final}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "malformed" in err


def test_validate_does_not_fall_back_to_a_quoted_example_when_the_final_value_holds_a_non_json_constant():
    answer = 'Example:\n```json\n{"name": "Old", "age": 1}\n```\nOutcome:\n{"name": "New", "age": NaN}\nBye.'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "malformed" in err


def test_validate_takes_the_outcome_that_follows_a_malformed_example():
    """Last wins: what breaks is the example, and a complete value after it is the outcome."""
    answer = 'For instance:\n{"a": 1,}\n\nOutcome:\n{"name": "Ada", "age": 30}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_does_not_let_more_block_content_follow_a_marker_on_the_value_line():
    """The marker after the first value is not a closing fence (it is not on a line of its
    own), so the block goes on, and what it holds is more than one value."""
    answer = 'Here:\n```json\n{"name": "Old", "age": 1} ```\n{"name": "New", "age": 2}\n```\nThanks'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_takes_a_fenced_value_whose_info_string_has_more_words():
    answer = 'Outcome:\n```json title=out\n{"name": "Ada", "age": 30}\n```\nBye.'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_does_not_mistake_a_line_of_inline_code_for_a_fence():
    answer = 'I ran ```foo``` earlier.\n```json\n{"name": "Ada", "age": 30}\n```\nBye.'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_is_not_thrown_by_a_stray_bracket_in_the_prose_before_the_outcome():
    """An opening bracket that never closes is only a structure if what follows it reads
    as JSON up to the value; here it reads as prose."""
    answer = 'I checked the notes [see the second one, and the log {TODO\n\n{"name": "Ada", "age": 30}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_refuses_a_value_inside_a_structure_that_never_ended_even_after_a_quoted_example():
    """A structure opened mid-line, where the scan looks for no openers, and cut off after a
    complete child: the child is not the outcome, and neither is the example before it."""
    answer = 'Example:\n```json\n{"name": "Old", "age": 1}\n```\nResult: {"pending": [\n{"name": "Ada", "age": 30}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


@pytest.mark.parametrize(
    "tail",
    ["[nul", "[tru", "[fals", "[-", "[1.", "[1e", "[1e+", '{"a": nul', '{"a": "abc\\u12', '["a\\'],
)
def test_validate_refuses_an_answer_cut_off_inside_a_token_even_after_a_quoted_example(tail):
    """The scanner reports a value cut off inside a literal, a number or an escape where
    the token starts, not at the end of the text, so the end of the text is not enough to
    tell it was cut off."""
    answer = 'Example:\n```json\n{"name": "Old", "age": 1}\n```\nReport.\n\n' + tail
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "never finished" in err


@pytest.mark.parametrize(
    "answer",
    [
        # Devin's example: the opener is far behind the child, with nothing but whitespace between
        'Result: {"items": [\n' + " " * 1100 + '\n{"name": "Ada", "age": 30}',
        # ...and with a lot of valid filler between
        "Result: [\n" + "1,\n" * 800 + '{"name": "Ada", "age": 30}',
    ],
)
def test_validate_refuses_a_child_of_a_structure_that_opened_mid_line_however_far_back(answer):
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_is_not_thrown_by_a_stray_bracket_far_above_the_outcome():
    answer = "[see the notes\n" + "a line of prose\n" * 200 + '\n{"name": "Ada", "age": 30}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_takes_the_outcome_after_a_complete_value_that_opened_mid_line():
    answer = 'Result: {"a": 1}\n\nOutcome:\n{"name": "Ada", "age": 30}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


@pytest.mark.parametrize("tag", ["json", ""])
def test_validate_refuses_a_fenced_block_that_holds_two_values(tag):
    """The second value closes the answer, but the block is not one JSON value, so neither
    is an outcome — and the first (a draft, say) is not taken either."""
    answer = f'Briefing.\n```{tag}\n{{"name": "Draft", "age": 1}}\n{{"name": "Ada", "age": 30}}\n```'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "exactly one JSON value" in err


@pytest.mark.parametrize(
    "answer",
    [
        'Progress [1\n{"name": "Ada", "age": 30}',
        'Progress [1 of 3 items done\n{"name": "Ada", "age": 30}',
        'See note [1, 2\n{"name": "Ada", "age": 30}',
        'Result: {"items": [ x,\n{"name": "Ada", "age": 30}',
    ],
)
def test_validate_takes_a_complete_outcome_after_a_bracket_that_is_only_prose(answer):
    """A structure that is not waiting for a value where the outcome opens is not one the
    outcome sits in: the bracket in the prose is not a JSON array, however far its text got
    before the parser gave up."""
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_refuses_an_outcome_inside_an_array_that_was_opened_and_never_closed():
    """`[` and then a value: the array is waiting for exactly this, and never ends."""
    ok, parsed, err = validate('Notes [\n{"name": "Ada", "age": 30}', _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "never finished" in err


@pytest.mark.parametrize("language", ["bash", "python", "yaml"])
def test_validate_takes_the_outcome_when_a_snippet_in_another_language_ends_the_answer_unfinished(language):
    """A quoted snippet that stops with something JSON-looking is not an unfinished
    outcome: the block is a snippet, and the outcome is the json block before it."""
    answer = f'Outcome:\n```json\n{{"name": "Ada", "age": 30}}\n```\nExample:\n```{language}\n[1'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_takes_the_outcome_from_a_json_block_that_a_stray_fence_swallowed():
    """A ```bash that was never closed swallows the json block after it — which is why a
    block with a json fence line inside it is judged like any other, not skipped."""
    answer = (
        'Previous:\n```json\n{"name": "Draft", "age": 1}\n```\n'
        'Run:\n```bash\nls\nReport.\n```json\n{"name": "Ada", "age": 30}\n```'
    )
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_refuses_a_cut_off_outcome_inside_a_block_that_a_stray_fence_swallowed():
    answer = (
        'Previous:\n```json\n{"name": "Draft", "age": 1}\n```\n'
        'Run:\n```bash\nls\nReport.\n```json\n{\n"name": "Ada",\n"age": 3'
    )
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "never finished" in err


@pytest.mark.parametrize(
    "last_block",
    ["```json\n```", "```json\n   \n```", "```json", "```json\n\n", "```\n```", "```jsonc\n```"],
)
def test_validate_refuses_an_empty_final_outcome_block_even_after_a_quoted_example(last_block):
    """An outcome block that was started and holds nothing is still the outcome block: it
    holds no JSON value, and the example before it is not what the run produced. (Only a
    stray bare fence line — one that opens a block that never closes — is not a block.)"""
    answer = 'Previous:\n```json\n{"name": "Old", "age": 1}\n```\nOutcome:\n' + last_block
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_refuses_an_outcome_block_that_was_started_after_a_complete_outcome():
    """The answer stops where a second json block starts: it was cut off there."""
    answer = 'Outcome:\n```json\n{"name": "Ada", "age": 30}\n```\n```json'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


@pytest.mark.parametrize("tag", ["json", ""])
@pytest.mark.parametrize("junk", ["{malformed", "// the draft", "[1", "prose that opens the block", "]"])
def test_validate_refuses_a_fenced_block_with_anything_before_its_value(tag, junk):
    """The value closes the answer, but the block is not one JSON value: what is written
    before it in there is not JSON, and the block is the outcome or it is nothing."""
    answer = f'Briefing.\n```{tag}\n{junk}\n{{"name": "Ada", "age": 30}}\n```'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "exactly one JSON value" in err


@pytest.mark.parametrize(
    "answer",
    [
        # the block never closes
        'Briefing.\n```json\n{malformed\n{"name": "Ada", "age": 30}',
        # ...after a quoted example that would fit the schema
        'Old:\n```json\n{"name": "Old", "age": 1}\n```\nNew:\n```json\n{malformed\n{"name": "Ada", "age": 30}\n```',
        # a stray fence swallowed the json block: the block it swallowed is still one
        'Run:\n```bash\nls\nReport.\n```json\n{malformed\n{"name": "Ada", "age": 30}\n```',
        'Run:\n```\nReport.\n```json\n{"name": "Draft", "age": 1}\n{"name": "Ada", "age": 30}\n```',
    ],
)
def test_validate_refuses_a_value_that_follows_junk_in_its_block_wherever_the_block_sits(answer):
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "exactly one JSON value" in err


@pytest.mark.parametrize(
    "answer",
    [
        'Briefing.\n```json\n\n   {"name": "Ada", "age": 30}\n\n```',
        'Briefing.\n```\n\n{"name": "Ada", "age": 30}\n```',
        # the prose a stray fence swallowed comes BEFORE the block's own fence, not inside it
        'Run:\n```\nReport.\nMore.\n```json\n\n{"name": "Ada", "age": 30}\n```',
    ],
)
def test_validate_takes_a_fenced_value_with_only_blank_space_before_it(answer):
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_takes_a_swallowed_outcome_over_an_earlier_example_even_with_trailing_prose():
    """A stray, never-closed fence can swallow a real json block; when prose follows the
    swallowed block's own close, `_trailing_json` cannot take it (prose follows outside the
    outer block), but `_fenced_json` must: the outer block is still the LAST eligible one, and
    its value is read from where the swallowed fence begins, not from the outer block's own
    start (prose the stray fence quoted, not part of the value). Devin round 10."""
    answer = (
        'Previous:\n```json\n{"name": "Draft", "age": 1}\n```\n'
        'Run:\n```bash\nReport.\n```json\n{"name": "Ada", "age": 30}\n```\nThanks'
    )
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_takes_a_swallowed_outcome_when_it_is_the_only_json_and_prose_follows():
    """No earlier example at all -- just confirms the swallowed value alone is found."""
    answer = 'Run:\n```bash\nReport.\n```json\n{"name": "Ada", "age": 30}\n```\nThanks'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_refuses_a_final_bare_value_with_trailing_prose_even_after_an_example():
    """A COMPLETE bare value followed by real prose is invalid -- prose after a bare value is
    never tolerated -- and, like any other bad ending, it must not fall back to an earlier
    quoted example. Devin round 11."""
    answer = 'Previous:\n```json\n{"name": "Draft", "age": 1}\n```\nOutcome:\n{"name": "Ada", "age": 30}\nThanks'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_refuses_a_final_bare_value_with_trailing_prose_with_no_example_either():
    answer = 'Outcome:\n{"name": "Ada", "age": 30}\nThanks'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_still_takes_the_last_fenced_block_over_an_earlier_one_with_prose_between_them():
    """The trailing-prose invalidity is for a BARE value; a fenced one that fills its own
    block still defers to `_fenced_json`, which is what actually picks the LAST eligible
    block -- unaffected by an earlier bare value's own trailing junk."""
    answer = (
        'Notes: {"scratch": true} more notes\n\n'
        'Old:\n```json\n{"name": "Draft", "age": 1}\n```\n'
        'New:\n```json\n{"name": "Ada", "age": 30}\n```\nThanks'
    )
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


@pytest.mark.parametrize(
    "tail",
    [
        "[1] see the linked review",
        "[2738](https://example.invalid/9) - merge",
        "1. **next step** - check the logs",
        "42 items remain",
    ],
)
def test_validate_is_not_thrown_by_a_trailing_array_or_scalar_that_looks_like_json(tail):
    """A footnote, a numbered list item, or a bare number in prose can decode as a complete
    JSON array or as a PREFIX-matching scalar -- none of that is an attempt at JSON, unlike a
    bare OBJECT (`{"key": ...}` is not a shape prose produces by accident). The real outcome,
    fenced before it, must still be found. Devin round 11 (this guards the fix's own edges)."""
    answer = f'Done.\n```json\n{{"name": "Ada", "age": 30}}\n```\n{tail}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_does_not_fall_back_to_an_earlier_example_when_the_candidate_budget_runs_out():
    """The budget (`test_validate_gives_up_after_a_bounded_number_of_candidates`, above) stops
    the SCAN, not a verdict on the answer: exhausting it before ever reaching the real, later
    outcome must not read as "nothing found, try a fenced example" -- an early example is not
    what the run produced, whatever is unread after the budget runs out. Devin round 12."""
    from app.chat.structured_output import _MAX_TRAILING_JSON_ATTEMPTS

    example = 'Example:\n```json\n{"name": "Old", "age": 1}\n```\n'
    decoys = "[ ] x\n" * (_MAX_TRAILING_JSON_ATTEMPTS + 5)
    answer = example + decoys + '{"name": "Ada", "age": 30}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_refuses_a_bare_value_followed_by_stray_backticks_with_no_real_fence():
    """`{"name": "Ada", "age": 30} \\`\\`\\`` on one line: the backticks are inline text, not a
    closing fence -- a fence has to open its OWN line (see `_fence_blocks`) -- so nothing closes
    here and the bare value is followed by real text. Devin round 12."""
    answer = 'Working.\n{"name": "Ada", "age": 30} ```'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_refuses_stray_backticks_after_a_bare_value_even_after_an_example():
    """The same shape, with an earlier real fenced example ahead of it -- the stray backticks
    must not let this bare value short-circuit straight to a `return`, bypassing the "bare
    OBJECT with real text after it is invalid" rule entirely."""
    answer = 'Example:\n```json\n{"name": "Old", "age": 1}\n```\n{"name": "Ada", "age": 30} ```'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_still_takes_a_value_that_truly_ends_the_answer_with_nothing_after_it():
    """Not a regression check on the two tests above: plain "nothing follows" still accepts."""
    ok, parsed, err = validate('Working.\n{"name": "Ada", "age": 30}', _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


@pytest.mark.parametrize("tail", ["1e", "1.", "1e+", "1e-", "1E", "-1.", "0.", "2.5e", "2.5E-"])
def test_validate_refuses_a_truncated_trailing_number_even_after_a_quoted_example(tail):
    """A NUMBER is regex-matched with optional trailing groups, so `raw_decode` does not fail
    on `1e` or `1.` -- it returns the valid prefix (`1`) and stops, leaving the dangling
    `.`/`e`/`e+` unconsumed with no exception for the ordinary cut-off check to see. Read as
    "a scalar with trailing junk" (the {TODO} tolerance) it silently falls back to an earlier
    example instead of failing; a dangling `.`/`e` right where the answer stops is that
    value's own cut-off, not a coincidence. Devin round 13."""
    answer = f"Previous:\n```json\n42\n```\nOutcome:\n{tail}"
    ok, parsed, err = validate(answer, {"type": "json_schema", "schema": {}})
    assert ok is False and parsed is None
    assert "never finished" in err


def test_validate_refuses_a_truncated_trailing_number_with_no_example_either():
    ok, parsed, err = validate("Outcome:\n1e", {"type": "json_schema", "schema": {}})
    assert ok is False and parsed is None
    assert "never finished" in err


def test_validate_still_takes_a_complete_trailing_number():
    """Not a regression check on the tests above: a NUMBER that truly is the whole answer,
    nothing dangling after it, still validates -- including one that looks similar mid-token
    (`1e5`, not `1e`)."""
    ok, parsed, err = validate("Outcome:\n42", {"type": "json_schema", "schema": {}})
    assert ok is True, err
    assert parsed == 42
    ok, parsed, err = validate("Outcome:\n1e5", {"type": "json_schema", "schema": {}})
    assert ok is True, err
    assert parsed == 1e5


def test_validate_does_not_flag_a_number_followed_by_unrelated_trailing_text():
    """`1e5x` is not cut off -- the number is complete (`1e5`), and what follows is unrelated
    text, the same ambiguity as any other scalar-plus-trailing-junk (this stays the existing,
    deliberate tolerance, not the new cut-off check)."""
    ok, parsed, err = validate(
        'Previous:\n```json\n{"name": "Ada", "age": 30}\n```\nOutcome:\n1e5x',
        _RESPONSE_FORMAT,
    )
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_refuses_a_later_child_when_an_earlier_value_broke_mid_string():
    """A raw, unescaped newline inside what was meant to be a JSON string is not the answer
    running out (`_runs_out`'s job) -- there is plenty of text left, including a complete,
    schema-matching object on a later line. Taking THAT as the outcome would be validating an
    answer whose actual first attempt at JSON never finished. Devin round 14 (the exact
    example, expressed with `_PERSON`)."""
    answer = 'Working.\n{"note": "unfinished\nOutcome:\n{"name": "Ada", "age": 30}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "invalid content" in err


def test_validate_refuses_a_later_child_after_a_broken_string_even_with_an_earlier_example():
    answer = (
        'Example:\n```json\n{"name": "Old", "age": 1}\n```\n'
        'Working.\n{"note": "unfinished\nOutcome:\n{"name": "Ada", "age": 30}'
    )
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "invalid content" in err


@pytest.mark.parametrize(
    "broken_prefix",
    [
        'Working.\n{"note": "unfinished\n',  # a raw control character (the newline itself)
        'Working.\n{"note": "bad \\q escape\n',  # an escape json does not recognise
        'Working.\n{"note": "bad \\uZZZZ escape\n',  # \\u present but not hex -- not truncated
    ],
)
def test_validate_refuses_a_later_child_for_every_broken_string_shape(broken_prefix):
    answer = broken_prefix + 'Outcome:\n{"name": "Ada", "age": 30}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "invalid content" in err


def test_validate_still_takes_a_complete_outcome_after_a_bracket_that_is_only_prose_unbroken():
    """Not a regression check on the tests above: an opener whose forward parse fails on the
    very FIRST thing after it (a structural mismatch, not string content) stays the existing
    "prose bracket" tolerance -- this is `test_validate_takes_a_complete_outcome_after_a_
    bracket_that_is_only_prose`'s own case, re-asserted here next to its new sibling so the
    two stay next to each other."""
    answer = "Progress [1 of 3 items done\n" + '{"name": "Ada", "age": 30}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


@pytest.mark.parametrize(
    "answer",
    [
        # Devin's own example: an outer object, on its own lines, whose array holds an
        # invalid entry -- neither the object nor the array ever closes.
        'Working.\n{\n"pending": [\nBAD,\n{"name": "Ada", "age": 30}',
        # a valid element before the invalid one -- the array is not empty when it breaks.
        'Working.\n{\n"pending": [\n{"id": 1},\nBAD,\n{"name": "Ada", "age": 30}',
        # behind a quoted example that would itself fit the schema.
        (
            'Example:\n```json\n{"name": "Old", "age": 1}\n```\n'
            'Working.\n{\n"pending": [\nBAD,\n{"name": "Ada", "age": 30}'
        ),
        # the mid-line counterpart: `_trailing_json`'s own scan never looks for openers
        # mid-line, so this is `_OpenStructures`'s question, not the top-level loop's --
        # still not released, unlike the deliberately tolerated `Result: {"items": [ x,`
        # two tests down, because THIS opener puts nothing else on its own line.
        'Result: {\n"pending": [\nBAD,\n{"name": "Ada", "age": 30}',
    ],
)
def test_validate_refuses_a_later_child_when_an_earlier_value_opened_a_line_and_broke(answer):
    """Devin round 15: a malformed but never-closed value whose opener put nothing else on
    its own line -- a real, one-key-per-line JSON attempt, not a decorative prose bracket
    (those keep content on the SAME line, see the tolerated cases two tests down) -- is not
    released just because the parser gave up before reaching a later, independent-looking,
    schema-matching child. `BAD` fails on the token itself (`Expecting value`), not on a
    missing or extra delimiter (`test_validate_takes_the_outcome_that_follows_a_malformed_
    example`, `test_validate_refuses_a_fenced_block_with_anything_before_its_value` stay
    untouched, see the two tests below)."""
    ok, parsed, _err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None


@pytest.mark.parametrize(
    "answer",
    [
        # packed onto one line instead of one-key-per-line -- indistinguishable, by this
        # signal, from `Result: {"items": [ x,` above: everything meaningful sits on the
        # opener's own line, not spread over several the way a real multi-line JSON
        # attempt would be. A known, deliberate residual, not an oversight.
        'Working.\n{"pending": [BAD]}\n{"name": "Ada", "age": 30}',
        # same, one level shallower: no array at all, just a single broken key.
        'Working.\n{"key": BAD}\n{"name": "Ada", "age": 30}',
    ],
)
def test_validate_still_takes_a_later_value_after_a_single_line_broken_opener(answer):
    """Not a gap round 15 claims to close: an opener that never puts anything on a line of
    its own gets the SAME tolerance as the mid-line `Result: {"items": [ x,` shape above,
    regardless of what broke inside it or how deep -- `_opener_ends_its_line` is what tells
    a deliberate, multi-line JSON attempt from prose that merely opens with a bracket, and a
    single packed line never trips it, on purpose."""
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_still_takes_the_outcome_after_a_malformed_example_missing_only_punctuation():
    """Not a regression: `test_validate_takes_the_outcome_that_follows_a_malformed_example`'s
    own case, re-asserted here next to round 15's fix. `{"a": 1,}` fails on a trailing comma
    (`Expecting property name...`), not on an invalid value token -- the object is otherwise
    complete, and "last wins" stays true for it."""
    answer = 'For instance:\n{"a": 1,}\n\nOutcome:\n{"name": "Ada", "age": 30}'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is True, err
    assert parsed == _PERSON


def test_validate_still_refuses_a_fenced_block_with_an_unclosed_array_before_its_value():
    """Not a regression: `test_validate_refuses_a_fenced_block_with_anything_before_its_value`'s
    own `[1` case, re-asserted here next to round 15's fix. The array fails on a missing
    delimiter, not an invalid value token, so it is `_fenced_json`'s "not exactly one value"
    that refuses this, same as before -- round 15 must not pre-empt it with a different,
    less specific reason."""
    answer = 'Briefing.\n```json\n[1\n{"name": "Ada", "age": 30}\n```'
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
    assert ok is False and parsed is None
    assert "exactly one JSON value" in err


# ---------------------------------------------------------------------------
# API wiring: POST /api/v1/agents/{slug}/responses
# ---------------------------------------------------------------------------


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")

    from src.db import SYSTEM_EVERYONE_GROUP, get_system_db
    from src.repositories import agents_repo, resource_grants_repo, user_group_members_repo, user_groups_repo
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    conn.close()

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    user_group_members_repo().add_member("owner1", everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")

    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id="owner1",
        name="Support Bot",
        slug="support-bot",
    )

    client = TestClient(shared_app)
    return {
        "client": client,
        "owner_token": create_access_token("owner1", "owner@test.com"),
        "agent_id": agent_id,
    }


def _patch_run_one_shot(
    monkeypatch, *, chat_id="chat-1", answer="hi there", timed_out=False, calls=None, turn_ended=None
):
    async def _fake_run_one_shot(manager, *, user_email, agent_id, prompt, timeout_s, **_kwargs):
        if calls is not None:
            calls.append({"user_email": user_email, "agent_id": agent_id, "prompt": prompt, "timeout_s": timeout_s})
        result = {"chat_id": chat_id, "answer": answer, "timed_out": timed_out}
        if turn_ended is not None:
            result["turn_ended"] = turn_ended
        return result

    from app.api import agent_runtime

    monkeypatch.setattr(agent_runtime, "run_one_shot", _fake_run_one_shot)
    monkeypatch.setattr(agent_runtime, "get_current_chat_manager", lambda: object())
    return _fake_run_one_shot


def test_responses_without_response_format_unchanged(env, monkeypatch):
    calls = []
    _patch_run_one_shot(monkeypatch, answer="plain text answer", calls=calls)
    r = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] == "plain text answer"
    assert "parsed" not in body
    # No directive appended when response_format is absent.
    assert calls[0]["prompt"] == "hi"


def test_responses_matching_schema_returns_200_with_parsed(env, monkeypatch):
    calls = []
    _patch_run_one_shot(monkeypatch, answer='{"name": "Ada", "age": 30}', calls=calls)
    r = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "give me a person", "response_format": _RESPONSE_FORMAT},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] == '{"name": "Ada", "age": 30}'
    assert body["parsed"] == {"name": "Ada", "age": 30}
    # The schema directive was appended to the prompt sent to run_one_shot.
    assert "give me a person" in calls[0]["prompt"]
    assert "JSON" in calls[0]["prompt"]


class _FakeAgentRunsRepo:
    """Stands in for `agent_runs_repo()` — `agent_runs` is Postgres-only
    (A3 ratchet) and `env` below is DuckDB-backed, so the real factory would
    raise `RequiresPostgresBackend`. `open_run` just needs to not raise;
    `close_run`'s kwargs (incl. `outcome`) are what these tests assert on."""

    def __init__(self):
        self.closed: list[dict] = []

    def open_run(self, **kw):
        return None

    def attach_job(self, run_id, job_id):
        return True

    def close_run(self, run_id, status, **kw):
        self.closed.append({"id": run_id, "status": status, **kw})
        return True


def test_responses_matching_schema_persists_the_outcome(env, monkeypatch):
    """The point of `response_format` on a schedule (Part A,
    tests/test_agent_schedules_api.py) is a durable outcome a LATER
    scheduled run can read back — this is the direct/synchronous half of
    that: the validated `parsed` object must reach `agent_runs.outcome_json`
    via `close_run(outcome=...)`."""
    import app.api.agent_runtime as runtime

    fake_repo = _FakeAgentRunsRepo()
    monkeypatch.setattr(runtime, "agent_runs_repo", lambda: fake_repo)
    _patch_run_one_shot(monkeypatch, answer='{"name": "Ada", "age": 30}')

    r = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "give me a person", "response_format": _RESPONSE_FORMAT},
        headers=_auth(env["owner_token"]),
    )

    assert r.status_code == 200
    assert len(fake_repo.closed) == 1
    assert fake_repo.closed[0]["status"] == "succeeded"
    assert fake_repo.closed[0]["outcome"] == {"name": "Ada", "age": 30}


def test_responses_timed_out_partial_answer_waits_for_the_turn_instead(env, monkeypatch):
    import app.api.agent_runtime as runtime
    from src.repositories import jobs_repo

    fake_repo = _FakeAgentRunsRepo()
    monkeypatch.setattr(runtime, "agent_runs_repo", lambda: fake_repo)
    _patch_run_one_shot(monkeypatch, answer='{"name": "Ad', timed_out=True, turn_ended=False)

    r = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "give me a person", "response_format": _RESPONSE_FORMAT},
        headers=_auth(env["owner_token"]),
    )

    assert r.status_code == 202, r.text
    assert r.json()["job_id"] and r.json()["run_id"]
    assert fake_repo.closed == []
    assert jobs_repo().get(r.json()["job_id"])["payload_json"]["mode"] == "continue"


def test_responses_timed_out_after_the_turn_ended_serves_it_without_an_outcome(env, monkeypatch):
    import app.api.agent_runtime as runtime

    fake_repo = _FakeAgentRunsRepo()
    monkeypatch.setattr(runtime, "agent_runs_repo", lambda: fake_repo)
    _patch_run_one_shot(monkeypatch, answer='{"name": "Ada", "age": 30}', timed_out=True, turn_ended=True)

    r = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "give me a person", "response_format": _RESPONSE_FORMAT},
        headers=_auth(env["owner_token"]),
    )

    assert r.status_code == 200
    assert r.json()["parsed"] == {"name": "Ada", "age": 30}
    assert len(fake_repo.closed) == 1
    assert fake_repo.closed[0]["outcome"] is None


def test_an_origin_lookup_that_fails_closes_the_opened_run(env, monkeypatch):
    import app.api.agent_runtime as runtime

    fake_repo = _FakeAgentRunsRepo()
    monkeypatch.setattr(runtime, "agent_runs_repo", lambda: fake_repo)
    calls: list[dict] = []
    _patch_run_one_shot(monkeypatch, calls=calls)

    def _boom(request, user):
        raise RuntimeError("session store unavailable")

    monkeypatch.setattr(runtime, "origin_for_request", _boom)
    with pytest.raises(RuntimeError, match="session store unavailable"):
        env["client"].post(
            "/api/v1/agents/support-bot/responses",
            json={"input": "hi"},
            headers=_auth(env["owner_token"]),
        )
    assert calls == []
    assert [(c["status"], c["error_code"]) for c in fake_repo.closed] == [("cancelled", "dispatch_failed")]


@pytest.mark.parametrize("background", [False, True])
def test_a_run_that_cannot_be_recorded_starts_nothing(env, monkeypatch, background):
    import app.api.agent_runtime as runtime
    from src.repositories import jobs_repo

    class _Down(_FakeAgentRunsRepo):
        def open_run(self, **kw):
            raise RuntimeError("database unavailable")

    monkeypatch.setattr(runtime, "agent_runs_repo", lambda: _Down())
    calls: list[dict] = []
    _patch_run_one_shot(monkeypatch, calls=calls)

    r = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "hi", "background": background},
        headers=_auth(env["owner_token"]),
    )

    assert r.status_code == 503, r.text
    assert r.json()["detail"]["code"] == "run_record_unavailable"
    assert calls == []
    assert jobs_repo().list(kind="agent_response") == []


def test_responses_flagged_needs_attention_still_persists_the_validated_outcome(env, monkeypatch):
    """An unattended turn that auto-denied a tool call closes `needs_attention`:
    it COMPLETED with an answer, and the validated answer is real, so it is
    recorded alongside the attention flag."""
    import app.api.agent_runtime as runtime

    fake_repo = _FakeAgentRunsRepo()
    monkeypatch.setattr(runtime, "agent_runs_repo", lambda: fake_repo)

    async def _denied_run(manager, **_kwargs):
        return {
            "chat_id": "chat-1",
            "answer": '{"name": "Ada", "age": 30}',
            "timed_out": False,
            "unattended_denials": 1,
            "unattended_denied_tool": "Bash",
        }

    monkeypatch.setattr(runtime, "run_one_shot", _denied_run)
    monkeypatch.setattr(runtime, "get_current_chat_manager", lambda: object())

    r = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "give me a person", "response_format": _RESPONSE_FORMAT},
        headers=_auth(env["owner_token"]),
    )

    assert r.status_code == 200
    assert fake_repo.closed[0]["status"] == "needs_attention"
    assert fake_repo.closed[0]["attention_reason"]
    assert fake_repo.closed[0]["outcome"] == {"name": "Ada", "age": 30}


def test_responses_an_outcome_the_store_refuses_still_closes_the_run(env, monkeypatch):
    """The outcome is the one column written from model output. If the store
    refuses it, the run must still close — without it — and the caller must
    still get their answer."""
    import app.api.agent_runtime as runtime

    class _RefusingRepo(_FakeAgentRunsRepo):
        def close_run(self, run_id, status, **kw):
            if kw.get("outcome") is not None:
                raise RuntimeError("cannot store this value")
            return super().close_run(run_id, status, **kw)

    fake_repo = _RefusingRepo()
    monkeypatch.setattr(runtime, "agent_runs_repo", lambda: fake_repo)
    _patch_run_one_shot(monkeypatch, answer='{"name": "Ada", "age": 30}')

    r = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "give me a person", "response_format": _RESPONSE_FORMAT},
        headers=_auth(env["owner_token"]),
    )

    assert r.status_code == 200
    assert r.json()["parsed"] == {"name": "Ada", "age": 30}
    assert len(fake_repo.closed) == 1
    assert fake_repo.closed[0]["status"] == "succeeded"
    assert fake_repo.closed[0]["outcome"] is None


def test_responses_without_response_format_persists_no_outcome(env, monkeypatch):
    """No schema requested -> no outcome, ever — a bare text answer must
    never be manufactured into a structured outcome."""
    import app.api.agent_runtime as runtime

    fake_repo = _FakeAgentRunsRepo()
    monkeypatch.setattr(runtime, "agent_runs_repo", lambda: fake_repo)
    _patch_run_one_shot(monkeypatch, answer="plain text answer")

    r = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )

    assert r.status_code == 200
    assert len(fake_repo.closed) == 1
    assert fake_repo.closed[0]["outcome"] is None


def test_responses_violating_schema_returns_422_structured(env, monkeypatch):
    _patch_run_one_shot(monkeypatch, chat_id="chat-bad", answer='{"name": "Ada"}')
    r = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "give me a person", "response_format": _RESPONSE_FORMAT},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "schema_validation_failed"
    assert body["message"]
    assert body["session_id"] == "chat-bad"
    assert body["raw_answer"] == '{"name": "Ada"}'
    assert body["usage"] == {"input": 0, "output": 0, "cache_read": 0, "cache_creation": 0, "total": 0}


def test_responses_violating_schema_persists_no_outcome(env, monkeypatch):
    """A validation failure must never persist the raw/invalid answer as if
    it were a validated outcome — the run closes `failed`, `outcome=None`."""
    import app.api.agent_runtime as runtime

    fake_repo = _FakeAgentRunsRepo()
    monkeypatch.setattr(runtime, "agent_runs_repo", lambda: fake_repo)
    _patch_run_one_shot(monkeypatch, chat_id="chat-bad", answer='{"name": "Ada"}')

    r = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "give me a person", "response_format": _RESPONSE_FORMAT},
        headers=_auth(env["owner_token"]),
    )

    assert r.status_code == 422
    assert len(fake_repo.closed) == 1
    assert fake_repo.closed[0]["status"] == "failed"
    assert fake_repo.closed[0]["outcome"] is None


def test_responses_malformed_json_returns_422_structured(env, monkeypatch):
    _patch_run_one_shot(monkeypatch, chat_id="chat-malformed", answer="not json")
    r = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "give me a person", "response_format": _RESPONSE_FORMAT},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "schema_validation_failed"
    assert body["raw_answer"] == "not json"


def test_422_schema_validation_failure_is_idempotency_replayed_without_rerun(env, monkeypatch):
    """C13: a 422 schema_validation_failed must not orphan a paid run — it is
    stored under the Idempotency-Key like any other terminal response, so a
    retry replays the SAME 422 instead of re-running `run_one_shot`."""
    calls = []
    _patch_run_one_shot(monkeypatch, chat_id="chat-idem", answer='{"name": "Ada"}', calls=calls)

    headers = {**_auth(env["owner_token"]), "Idempotency-Key": "schema-fail-key"}
    body = {"input": "give me a person", "response_format": _RESPONSE_FORMAT}

    r1 = env["client"].post("/api/v1/agents/support-bot/responses", json=body, headers=headers)
    assert r1.status_code == 422
    assert len(calls) == 1

    r2 = env["client"].post("/api/v1/agents/support-bot/responses", json=body, headers=headers)
    assert r2.status_code == 422
    assert len(calls) == 1  # run_one_shot NOT called again — no re-run of the paid work
    assert r2.json() == r1.json()


# ---------------------------------------------------------------------------
# background job path: schema validation happens in the worker handler
# ---------------------------------------------------------------------------


def test_background_job_schema_violation_fails_job_with_structured_error(env, monkeypatch):
    import asyncio

    from app.chat import headless

    async def _fake_run_one_shot(manager, *, user_email, agent_id, prompt, timeout_s, **_kwargs):
        return {"chat_id": "chat-bg-bad", "answer": '{"name": "Ada"}', "timed_out": False}

    monkeypatch.setattr(headless, "run_one_shot", _fake_run_one_shot)

    from app.worker.kinds import _run_agent_response

    async def _drive():
        from app.chat.manager import set_current_chat_manager
        from src.repositories import jobs_repo

        set_current_chat_manager(object())
        try:
            job = jobs_repo().enqueue(
                "agent_response",
                {
                    "mode": "fresh",
                    "owner_user_id": "owner1",
                    "owner_email": "owner@test.com",
                    "agent_id": env["agent_id"],
                    "prompt": "give me a person",
                    "response_format": _RESPONSE_FORMAT,
                },
            )
            claimed = jobs_repo().claim_next(kinds=["agent_response"], worker_id="w1")
            assert claimed["id"] == job["id"]
            try:
                await asyncio.to_thread(_run_agent_response, claimed["payload_json"])
            except RuntimeError as exc:
                jobs_repo().fail(job["id"], "w1", claimed["lease_token"], str(exc), retry_in_seconds=None)
            return job["id"]
        finally:
            set_current_chat_manager(None)

    job_id = asyncio.run(_drive())

    # Read back through the public API — `_serialize_error`
    # (`app/api/agent_runtime.py`) is what turns the raw persisted error
    # string back into the structured `{"code": ..., ...}` shape.
    r = env["client"].get(f"/api/v1/jobs/{job_id}", headers=_auth(env["owner_token"]))
    assert r.status_code == 200
    finished = r.json()
    assert finished["status"] == "failed"
    assert finished["error"]["code"] == "schema_validation_failed"
    assert finished["error"]["session_id"] == "chat-bg-bad"
    assert finished["error"]["raw_answer"] == '{"name": "Ada"}'


def test_background_job_timed_out_answer_skips_schema_validation(env, monkeypatch):
    """Bounded-wait-leg contract: a timed-out leg's answer is empty/partial
    by definition — validating it would fail the job as
    schema_validation_failed and misreport a healthy long-running turn.
    The leg must COMPLETE with ``timed_out: true`` and no ``parsed``; only
    the final (non-timed-out) leg is schema-validated."""
    import asyncio

    from app.chat import headless

    async def _fake_run_one_shot(manager, *, user_email, agent_id, prompt, timeout_s, **_kwargs):
        return {"chat_id": "chat-bg-slow", "answer": "", "timed_out": True}

    monkeypatch.setattr(headless, "run_one_shot", _fake_run_one_shot)

    from app.worker.kinds import _run_agent_response

    async def _drive():
        from app.chat.manager import set_current_chat_manager
        from src.repositories import jobs_repo

        set_current_chat_manager(object())
        try:
            job = jobs_repo().enqueue(
                "agent_response",
                {
                    "mode": "fresh",
                    "owner_user_id": "owner1",
                    "owner_email": "owner@test.com",
                    "agent_id": env["agent_id"],
                    "prompt": "give me a person",
                    "response_format": _RESPONSE_FORMAT,
                },
            )
            claimed = jobs_repo().claim_next(kinds=["agent_response"], worker_id="w1")
            assert claimed["id"] == job["id"]
            result = await asyncio.to_thread(_run_agent_response, claimed["payload_json"])
            jobs_repo().complete(job["id"], "w1", claimed["lease_token"], result=result)
            return job["id"]
        finally:
            set_current_chat_manager(None)

    job_id = asyncio.run(_drive())

    r = env["client"].get(f"/api/v1/jobs/{job_id}", headers=_auth(env["owner_token"]))
    assert r.status_code == 200
    finished = r.json()
    assert finished["status"] == "completed"
    assert finished["result"]["timed_out"] is True
    assert finished["result"]["answer"] == ""
    assert "parsed" not in finished["result"]


def test_background_job_accepts_a_structured_answer_written_after_prose(env, monkeypatch):
    """The failure a scheduled briefing hit on prod: the turn's answer is all of
    its text, the model wrote a sentence before its first tool call, and the job
    failed `schema_validation_failed` on a run whose JSON was correct. The answer
    is served as written; `parsed` is the JSON that ends it."""
    import asyncio

    from app.chat import headless

    answer = 'I\'ll start by checking the previous run state.\n\n{"name": "Ada", "age": 30}'

    async def _fake_run_one_shot(manager, *, user_email, agent_id, prompt, timeout_s, **_kwargs):
        return {"chat_id": "chat-bg-prose", "answer": answer, "timed_out": False}

    monkeypatch.setattr(headless, "run_one_shot", _fake_run_one_shot)

    from app.worker.kinds import _run_agent_response

    async def _drive():
        from app.chat.manager import set_current_chat_manager
        from src.repositories import jobs_repo

        set_current_chat_manager(object())
        try:
            job = jobs_repo().enqueue(
                "agent_response",
                {
                    "mode": "fresh",
                    "owner_user_id": "owner1",
                    "owner_email": "owner@test.com",
                    "agent_id": env["agent_id"],
                    "prompt": "give me a person",
                    "response_format": _RESPONSE_FORMAT,
                },
            )
            claimed = jobs_repo().claim_next(kinds=["agent_response"], worker_id="w1")
            assert claimed["id"] == job["id"]
            result = await asyncio.to_thread(_run_agent_response, claimed["payload_json"])
            jobs_repo().complete(job["id"], "w1", claimed["lease_token"], result=result)
            return job["id"]
        finally:
            set_current_chat_manager(None)

    job_id = asyncio.run(_drive())

    r = env["client"].get(f"/api/v1/jobs/{job_id}", headers=_auth(env["owner_token"]))
    assert r.status_code == 200
    finished = r.json()
    assert finished["status"] == "completed"
    assert finished["result"]["answer"] == answer
    assert finished["result"]["parsed"] == {"name": "Ada", "age": 30}


# ---------------------------------------------------------------------------
# response_format_error — the up-front check for a format that is stored to run
# later (an agent schedule), where a paid turn per tick makes late failure dear
# ---------------------------------------------------------------------------


def test_response_format_error_accepts_no_format_and_a_valid_json_schema():
    assert response_format_error(None) is None
    assert response_format_error(_RESPONSE_FORMAT) is None
    # `{}` is a valid, match-anything JSON Schema, so it is a legitimate request.
    assert response_format_error({"type": "json_schema", "schema": {}}) is None


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"type": "json_object"},
        {"schema": _SCHEMA},
        {"type": "json_schema"},
        {"type": "json_schema", "schema": "not-an-object"},
        {"type": "json_schema", "schema": ["not", "an", "object"]},
    ],
)
def test_response_format_error_names_an_unusable_shape(bad):
    assert response_format_error(bad)


def test_response_format_error_rejects_a_schema_that_is_not_valid_json_schema():
    message = response_format_error({"type": "json_schema", "schema": {"type": "not-a-type"}})
    assert message and "not a valid JSON Schema" in message


def test_response_format_error_agrees_with_what_validate_can_enforce():
    """What the check lets through, `validate` reaches a verdict on the ANSWER
    for; what it refuses, `validate` would only have called out after a paid
    turn ("response_format schema is invalid")."""
    assert response_format_error(_RESPONSE_FORMAT) is None
    ok, _, err = validate('{"name": "Ada", "age": 30}', _RESPONSE_FORMAT)
    assert ok and err is None

    broken = {"type": "json_schema", "schema": {"type": "not-a-type"}}
    assert response_format_error(broken) is not None
    ok, _, err = validate('{"any": "thing"}', broken)
    assert not ok and "schema is invalid" in err


@pytest.mark.parametrize(
    "schema",
    [
        {"$defs": {"n": {"type": "integer"}}, "properties": {"x": {"$ref": "#/$defs/n"}}},  # a perfectly good one
        {"properties": {"x": {"$ref": "#/$defs/missing"}}},  # dangling
        {"properties": {"x": {"$ref": "https://example.com/schema.json"}}},  # remote
        {"properties": {"x": {"$ref": "other.json"}}},  # a relative file
        {"$defs": {"a": {"type": "integer"}}, "$ref": "#/$defs/a/type"},  # lands on a non-schema value
        {"properties": {"default": {"$ref": "#/$defs/missing"}}},  # a property NAMED like a data keyword
        {"properties": {"const": {"$ref": "#"}}},
        {"items": {"$ref": "#"}},
        {"allOf": [{"type": "object"}, {"$ref": "#/$defs/x"}]},
        {"properties": {"x": {"$dynamicRef": "#node"}}},
        {"$recursiveRef": "#"},
    ],
)
def test_response_format_error_refuses_a_schema_that_uses_a_reference(schema):
    message = response_format_error({"type": "json_schema", "schema": schema})
    assert message and "may not" in message


def test_response_format_error_does_not_mistake_names_or_data_for_references():
    """Property NAMES that are also keywords, and `$ref`-shaped values inside
    data keywords, are not references — refusing them would reject a schema that
    can never fail at validation time."""
    schema = {
        "type": "object",
        "properties": {
            "default": {"type": "string"},
            "const": {"type": "integer"},
            "enum": {"type": "boolean"},
            "$ref": {"type": "string"},  # a property literally called "$ref"
            "kind": {"const": {"$ref": "not-a-reference"}, "default": {"$ref": "x"}, "examples": [{"$ref": "y"}]},
            "pick": {"enum": [{"$ref": "z"}, 1]},
            # An extension keyword is opaque data: jsonschema never evaluates it.
            "note": {"type": "string", "x-doc": {"$ref": "elsewhere"}},
        },
        "x-example": {"$ref": "example-id", "pattern": "["},
    }
    assert response_format_error({"type": "json_schema", "schema": schema}) is None


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "string", "pattern": "^[a-z]+$"},  # an ordinary, harmless regex
        {"type": "string", "pattern": "^(a+)+$"},  # catastrophic backtracking
        {"properties": {"x": {"type": "string", "pattern": "^(a|aa)+$"}}},
        {"patternProperties": {"^x-": {"type": "string"}}},
        {"propertyNames": {"pattern": "^[a-z]+$"}},
        {"items": {"pattern": "^(a*)*$"}},
    ],
)
def test_response_format_error_refuses_a_regex_in_a_scheduled_schema(schema):
    """The regex is applied to the model's answer on every tick. A caller-supplied
    one cannot be proven linear-time, and `^(a+)+$` against a near-match only ends
    when `validate()` cuts it off (security playbook: regexes over untrusted input
    must be linear-time), so a schema that runs unattended may not carry one: it
    would spend a turn on a timed-out verdict at every tick."""
    message = response_format_error({"type": "json_schema", "schema": schema})
    assert message and "may not" in message


@pytest.mark.parametrize(
    "schema",
    [{"type": "string", "pattern": "["}, {"patternProperties": {"[": {"type": "string"}}}],
)
def test_response_format_error_refuses_a_malformed_regex_too(schema):
    assert response_format_error({"type": "json_schema", "schema": schema})


def test_response_format_error_accepts_properties_named_like_the_regex_keywords():
    schema = {
        "type": "object",
        "properties": {
            "code": {"type": "string", "minLength": 3, "maxLength": 12},
            "pattern": {"type": "string"},  # a property NAMED pattern is not the keyword
            "patternProperties": {"type": "integer"},
        },
    }
    assert response_format_error({"type": "json_schema", "schema": schema}) is None


def test_response_format_error_refuses_a_schema_too_large_to_repeat_in_every_prompt():
    big = {"type": "object", "properties": {f"p{i}": {"type": "string"} for i in range(2000)}}
    message = response_format_error({"type": "json_schema", "schema": big})
    assert message and "too large" in message


def test_validate_reports_an_unresolvable_ref_as_a_verdict_not_a_crash():
    """A schema that slipped past the save-time check (or a direct call, which is
    not checked up front) must not escape validate() as an exception — that would
    fail the whole job after the turn was paid for."""
    broken = {"type": "json_schema", "schema": {"$ref": "#/$defs/missing"}}
    ok, parsed, err = validate("123", broken)
    assert ok is False and parsed is None
    assert "could not be evaluated" in err


@pytest.mark.parametrize("answer", ["NaN", "Infinity", "-Infinity", '{"n": NaN}', "[1, Infinity]", "```json\nNaN\n```"])
@pytest.mark.parametrize("schema", [{"type": "number"}, {}])
def test_validate_refuses_the_non_standard_json_constants(answer, schema):
    """Python's json.loads accepts NaN and Infinity, but they are not JSON: a
    parsed value carrying one cannot be stored in a JSON column (Postgres rejects
    it) and would strand the finished run, so the answer is not valid JSON."""
    ok, parsed, err = validate(answer, {"type": "json_schema", "schema": schema})
    assert ok is False and parsed is None
    assert "not valid JSON" in err


@pytest.mark.parametrize("depth", [101, 5000, 100_000])
def test_validate_refuses_an_answer_nested_too_deeply_to_store(depth):
    """Whether a deeply nested answer parses depends on the interpreter's C
    recursion limit (3.12 raises RecursionError at a few thousand levels, 3.13
    goes further), and `json.dumps` — which the response and the run's outcome
    both go through — has a limit of its own. It is refused outright, the same
    way on every interpreter."""
    ok, parsed, err = validate("[" * depth + "]" * depth, {"type": "json_schema", "schema": {}})
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_accepts_an_answer_nested_up_to_the_limit():
    ok, _parsed, err = validate("[" * 100 + "]" * 100, {"type": "json_schema", "schema": {}})
    assert ok and err is None


@pytest.mark.parametrize("answer", ["1e999", "-1e999", "1E999", '{"n": 1e999}', "[1, 2e400]", "```json\n1e999\n```"])
@pytest.mark.parametrize("schema", [{"type": "number"}, {}])
def test_validate_refuses_a_number_that_overflows_to_infinity(answer, schema):
    """`1e999` is spelled like a number but Python turns it into infinity — the
    same unstorable, unserialisable value as the literal `Infinity`."""
    ok, parsed, err = validate(answer, {"type": "json_schema", "schema": schema})
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_still_accepts_ordinary_floats():
    ok, parsed, err = validate("[1.5, 1e10, -2.25e-3, 0.0]", {"type": "json_schema", "schema": {}})
    assert ok and err is None
    assert parsed == [1.5, 1e10, -0.00225, 0.0]


# ---------------------------------------------------------------------------
# The schema is the CALLER's: evaluating it must not be able to hurt the server
# ---------------------------------------------------------------------------
#
# `response_format.schema` on a direct call is code in all but name. jsonschema
# applies its `pattern` regexes with Python's `re`, follows its `$ref`s (to a URL
# as well) and fans out over `anyOf`, so the owner of any agent could stall the
# API process, or make it fetch a URL, with one request. `re` doubles its work
# per extra character (Python 3.12, measured): `^(a+)+$` against N 'a's and a '!'
# takes ~6 s at N=28, ~25 s at 30, ~100 s at 32 and hours at 40. A worker thread
# does not help, because `re` holds the GIL for the whole match, so `validate()`
# evaluates the schema in a killable child process under a bound on its CPU time
# (a wall-clock bound would move with the host's load; the wall clock is a backstop).

_CATASTROPHIC_FORMAT = {
    "type": "json_schema",
    "schema": {"type": "string", "pattern": "^(a+)+$"},
}
_NEAR_MATCH = json.dumps("a" * 32 + "!")
#: What the tests shrink the evaluator's CPU bound to, and how long a bounded call may
#: then take in WALL time: two seconds of CPU are two seconds only on an idle host, so this
#: allows for a runner that gives the child a fraction of a core. Unbounded, every call
#: below runs for minutes.
_TEST_BOUND_S = 2
_TEST_BUDGET_S = 40


@pytest.fixture
def short_evaluation_bound(monkeypatch):
    monkeypatch.setattr(schema_evaluation, "EVALUATION_CPU_S", _TEST_BOUND_S)


def _fan_out_format(depth: int) -> dict:
    """`anyOf: [d(n-1), d(n-1)]` all the way down: 2**depth evaluations of a schema
    a kilobyte or two long, with no regex anywhere."""
    defs: dict = {"d0": {"type": "integer"}}
    for i in range(1, depth):
        ref = {"$ref": f"#/$defs/d{i - 1}"}
        defs[f"d{i}"] = {"anyOf": [ref, ref]}
    return {
        "type": "json_schema",
        "schema": {"$defs": defs, "$ref": f"#/$defs/d{depth - 1}"},
    }


def test_validate_gives_up_on_a_catastrophic_pattern_instead_of_stalling(
    short_evaluation_bound,
):
    started = time.monotonic()
    ok, parsed, err = validate(_NEAR_MATCH, _CATASTROPHIC_FORMAT)
    elapsed = time.monotonic() - started

    assert elapsed < _TEST_BUDGET_S
    assert ok is False and parsed is None
    assert "could not be evaluated" in err
    assert f"{_TEST_BOUND_S} seconds" in err


def test_validate_gives_up_on_a_reference_fan_out_instead_of_stalling(
    short_evaluation_bound,
):
    """No regex at all: thirty levels of two-way `anyOf` over `$ref` is 2**29
    evaluations from a schema of about a kilobyte and a half."""
    started = time.monotonic()
    ok, parsed, err = validate('"not-an-integer"', _fan_out_format(30))
    elapsed = time.monotonic() - started

    assert elapsed < _TEST_BUDGET_S
    assert ok is False and parsed is None
    # The bound specifically: an evaluator that crashes at start also "could not evaluate".
    assert f"did not finish within {_TEST_BOUND_S} seconds" in err


@pytest.mark.parametrize(
    ("answer", "expected_ok"),
    [('"ABC-123"', True), ('"abc-123"', False), ('"ABC-"', False)],
)
def test_validate_still_applies_an_ordinary_pattern(answer, expected_ok):
    """Isolating the evaluation must not change a verdict: the same library
    decides, in a child, and reports in the same words."""
    schema = {"type": "string", "pattern": r"^[A-Z]{3}-\d+$"}
    ok, parsed, err = validate(answer, {"type": "json_schema", "schema": schema})
    assert ok is expected_ok
    if expected_ok:
        assert parsed == json.loads(answer) and err is None
    else:
        assert parsed is None and err.startswith("answer does not match schema: ")


def test_validate_still_reports_a_pattern_that_is_not_a_regex_as_an_invalid_schema():
    ok, parsed, err = validate('"x"', {"type": "json_schema", "schema": {"type": "string", "pattern": "["}})
    assert not ok and parsed is None
    assert "response_format schema is invalid" in err


_LOCAL_REFS = {"n": {"type": "integer"}}


@pytest.mark.parametrize(
    ("schema", "answer", "expected_ok"),
    [
        (
            {"$defs": _LOCAL_REFS, "properties": {"x": {"$ref": "#/$defs/n"}}},
            '{"x": 1}',
            True,
        ),
        (
            {"$defs": _LOCAL_REFS, "properties": {"x": {"$ref": "#/$defs/n"}}},
            '{"x": "a"}',
            False,
        ),
        (
            {
                "$defs": {"n": {"$anchor": "num", "type": "integer"}},
                "properties": {"x": {"$ref": "#num"}},
            },
            '{"x": 1}',
            True,
        ),
        (
            {
                "$id": "https://example.test/root",
                "$defs": {"n": {"$id": "n", "type": "integer"}},
                "properties": {"x": {"$ref": "n"}},
            },
            '{"x": 1}',
            True,
        ),
        ({"type": "array", "items": {"$ref": "#"}}, "[[], [[]]]", True),
        ({"type": "array", "items": {"$ref": "#"}}, "[[], [1]]", False),
        (
            {
                "$schema": "http://json-schema.org/draft-07/schema#",
                "definitions": _LOCAL_REFS,
                "properties": {"x": {"$ref": "#/definitions/n"}},
            },
            '{"x": 1}',
            True,
        ),
    ],
)
def test_validate_still_resolves_references_inside_the_schema(schema, answer, expected_ok):
    """Only a reference that points OUTSIDE the schema is refused (below); the
    ordinary ways a schema reuses its own definitions keep working."""
    ok, _, err = validate(answer, {"type": "json_schema", "schema": schema})
    if expected_ok:
        assert ok and err is None
    else:
        assert not ok and "does not match schema" in err


def test_validate_never_fetches_a_reference_to_a_url():
    """jsonschema's default registry answers a `$ref` to a URL with a blocking
    HTTP GET (no timeout, a DeprecationWarning at most), so a caller could make
    the server request any address it can reach and stall a request behind a
    server that never answers. The reference is unresolvable instead."""
    hits: list[str] = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            body = b'{"type": "integer"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/schema.json"
        ok, parsed, err = validate("1", {"type": "json_schema", "schema": {"$ref": url}})
    finally:
        server.shutdown()
        server.server_close()

    assert hits == []
    assert ok is False and parsed is None
    assert "could not be evaluated" in err


@pytest.fixture
def no_retry_pause(monkeypatch):
    monkeypatch.setattr(schema_evaluation, "_EVALUATION_RETRY_PAUSE_S", 0)


def test_validate_raises_evaluator_unavailable_when_the_child_keeps_failing(monkeypatch, no_retry_pause):
    """The child exits abnormally, every time: the schema was never evaluated, so there is no
    verdict to give. Returning one (`schema_validation_failed`) would tell the caller their schema
    is wrong about an answer that was never checked, in a response replayed under an
    Idempotency-Key and for a job that is never retried. It raises, after trying the configured
    number of times, and the schema is never evaluated in the API process."""
    from src._subprocess_runner import SubprocessJobError

    attempts: list[int] = []

    def _boom(*args, **kwargs):
        attempts.append(1)
        raise SubprocessJobError("subprocess exited 1", exit_code=1)

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _boom)
    with pytest.raises(structured_output.EvaluatorUnavailable):
        validate('{"name": "Ada", "age": 30}', _RESPONSE_FORMAT)
    assert len(attempts) == schema_evaluation._EVALUATION_ATTEMPTS


def test_validate_retries_an_evaluator_that_fails_once(monkeypatch, no_retry_pause):
    """A fork that fails once under memory pressure usually works a moment later, and the answer
    is already in hand, so the CHECK is retried without touching the paid turn."""
    calls: list[int] = []

    def _flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise OSError(11, "Resource temporarily unavailable")
        return {"verdict": "ok", "message": ""}

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _flaky)
    ok, parsed, err = validate('{"name": "Ada", "age": 30}', _RESPONSE_FORMAT)
    assert ok and err is None and parsed == {"name": "Ada", "age": 30}
    assert len(calls) == 2


def test_validate_does_not_retry_a_child_killed_by_a_signal(monkeypatch, no_retry_pause):
    """Out of memory or out of CPU is the evaluation itself, and a retry would do it again."""
    from src._subprocess_runner import SubprocessJobError

    attempts: list[int] = []

    def _killed(*args, **kwargs):
        attempts.append(1)
        raise SubprocessJobError("subprocess exited -9", exit_code=-9)

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _killed)
    with pytest.raises(structured_output.EvaluatorUnavailable):
        validate('{"name": "Ada", "age": 30}', _RESPONSE_FORMAT)
    assert len(attempts) == 1


def test_validate_does_not_retry_a_timeout_and_it_stays_a_verdict(monkeypatch, no_retry_pause):
    """The schema ran too long: that is about the schema, so it is a verdict and never retried."""
    from src._subprocess_runner import SubprocessJobError

    attempts: list[int] = []

    def _slow(*args, **kwargs):
        attempts.append(1)
        raise SubprocessJobError("subprocess timed out after 5s", exit_code=None)

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _slow)
    ok, parsed, err = validate('{"name": "Ada", "age": 30}', _RESPONSE_FORMAT)
    assert ok is False and parsed is None and "did not finish within" in err
    assert len(attempts) == 1


def _nested_items_schema(depth: int) -> dict:
    schema: dict = {"type": "string"}
    for _ in range(depth):
        schema = {"items": schema}
    return schema


@pytest.mark.parametrize(
    ("answer", "schema", "expected_ok", "expected_in_err"),
    [
        ('"x"', {"const": float("nan")}, False, "does not match schema"),
        ("5", {"type": "number", "minimum": float("-inf")}, True, None),
        ('"\\ud800"', {"type": "string", "pattern": "^a$"}, False, "\\ud800"),
        ("1", True, True, None),
        ("[]", _nested_items_schema(3000), False, "could not be evaluated"),
    ],
    ids=["nan-in-schema", "infinity-in-schema", "lone-surrogate", "boolean-schema", "schema-too-deep-to-send"],
)
def test_validate_carries_awkward_json_across_the_process_boundary(answer, schema, expected_ok, expected_in_err):
    """The pair now travels as JSON to a child and the verdict comes back the same way:
    a `NaN` in the schema, a lone surrogate, a boolean schema, or one too deep to send
    must each still end in a verdict, never an exception."""
    ok, _, err = validate(answer, {"type": "json_schema", "schema": schema})
    assert ok is expected_ok
    if expected_in_err is None:
        assert err is None
    else:
        assert expected_in_err in err


def test_validate_raises_evaluator_unavailable_when_the_child_cannot_start(monkeypatch, no_retry_pause):
    def _cannot_fork(*args, **kwargs):
        raise OSError(11, "Resource temporarily unavailable")

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _cannot_fork)
    with pytest.raises(structured_output.EvaluatorUnavailable) as raised:
        validate('{"name": "Ada", "age": 30}', _RESPONSE_FORMAT)
    # The OS's own words can carry a server path; they stay in the log, not in what callers show.
    assert "Resource temporarily unavailable" not in str(raised.value)
    assert "could not be started" in str(raised.value)


@pytest.mark.parametrize("reply", [{"verdict": "shrug"}, {}, "ok", None, ["ok"]])
def test_validate_raises_evaluator_unavailable_on_a_reply_it_does_not_recognise(monkeypatch, reply):
    """Only an explicit `ok` lets an answer through, and a reply nobody wrote means the
    evaluator is broken: no verdict about the schema can be read out of it."""
    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", lambda *args, **kwargs: reply)
    with pytest.raises(structured_output.EvaluatorUnavailable):
        validate('{"name": "Ada", "age": 30}', _RESPONSE_FORMAT)


def test_responses_catastrophic_pattern_leaves_the_event_loop_turning(
    env, shared_app, short_evaluation_bound, monkeypatch
):
    """The synchronous branch of `/responses` validates the answer inside an
    `async def`. While `re` chews on a near-match the whole process makes no
    progress, so every other request waits. A heartbeat on the SAME loop shows
    whether the loop kept turning; the caller still gets its structured 422."""
    import asyncio

    import httpx

    _patch_run_one_shot(monkeypatch, chat_id="chat-redos", answer=_NEAR_MATCH)

    async def _drive():
        gaps: list[float] = []

        async def _heartbeat():
            last = time.monotonic()
            while True:
                await asyncio.sleep(0.02)
                now = time.monotonic()
                gaps.append(now - last)
                last = now

        transport = httpx.ASGITransport(app=shared_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # A first request through a cold app pays for lazy imports on the loop; do that
            # before the heartbeat starts, so the silence measured is the validation's alone.
            await client.post(
                "/api/v1/agents/support-bot/responses",
                json={"input": "warm up"},
                headers=_auth(env["owner_token"]),
            )
            beat = asyncio.create_task(_heartbeat())
            try:
                response = await client.post(
                    "/api/v1/agents/support-bot/responses",
                    json={"input": "anything", "response_format": _CATASTROPHIC_FORMAT},
                    headers=_auth(env["owner_token"]),
                )
            finally:
                beat.cancel()
        return response, max(gaps)

    response, longest_silence = asyncio.run(_drive())

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "schema_validation_failed"
    assert "could not be evaluated" in body["message"]
    assert body["raw_answer"] == _NEAR_MATCH
    assert longest_silence < 1.5


def test_background_job_catastrophic_pattern_fails_the_job_inside_the_bound(env, short_evaluation_bound, monkeypatch):
    import asyncio

    from app.chat import headless

    async def _fake_run_one_shot(manager, *, user_email, agent_id, prompt, timeout_s, **_kwargs):
        return {"chat_id": "chat-bg-redos", "answer": _NEAR_MATCH, "timed_out": False}

    monkeypatch.setattr(headless, "run_one_shot", _fake_run_one_shot)

    from app.worker.kinds import _run_agent_response

    async def _drive():
        from app.chat.manager import set_current_chat_manager
        from src.repositories import jobs_repo

        set_current_chat_manager(object())
        try:
            job = jobs_repo().enqueue(
                "agent_response",
                {
                    "mode": "fresh",
                    "owner_user_id": "owner1",
                    "owner_email": "owner@test.com",
                    "agent_id": env["agent_id"],
                    "prompt": "anything",
                    "response_format": _CATASTROPHIC_FORMAT,
                },
            )
            claimed = jobs_repo().claim_next(kinds=["agent_response"], worker_id="w1")
            assert claimed["id"] == job["id"]
            started = time.monotonic()
            with pytest.raises(RuntimeError) as failed:
                await asyncio.to_thread(_run_agent_response, claimed["payload_json"])
            return time.monotonic() - started, str(failed.value)
        finally:
            set_current_chat_manager(None)

    elapsed, error = asyncio.run(_drive())

    assert elapsed < _TEST_BUDGET_S
    assert "schema_validation_failed" in error
    assert "could not be evaluated" in error


def test_validate_does_not_go_quadratic_on_a_fence_that_is_never_closed():
    """An opening fence with no closing one, then tens of thousands of spaces: the old
    `(.*?)` fence regex took seconds (40,000 spaces: 3.6 s; it quadruples per doubling)
    in the API process, and `re` holds the GIL, so no thread saves the event loop. The
    text is the model's, steered by whoever writes the prompt. It stops at the parse, so
    no child is involved and the bound is generous for a linear scan."""
    started = time.monotonic()
    ok, parsed, err = validate("```" + " " * 100_000 + "x", _RESPONSE_FORMAT)
    elapsed = time.monotonic() - started

    assert elapsed < 2.0
    assert ok is False and parsed is None
    assert "not valid JSON" in err


def test_validate_does_not_go_quadratic_on_repeated_escaped_quotes():
    """Devin round 16: `_OpenStructures`'s own bracket/string scan used to be
    `"(?:[^"\\\\\n]|\\\\.)*"|[\\[\\]{}]` matched with `finditer` -- correct, but quadratic. An
    answer with many escaped quotes and no genuine closer makes every one of them its own
    failed match attempt, each rescanning the same remaining text: 32,000 pairs took 15+
    seconds pre-fix (measured), where the scan this replaced it with reads the same text
    once. The shape: a value that opens its own line (round 15's own signal) and then holds
    nothing but escaped quotes, never closing -- the scan still has to walk it looking for
    the genuine close that never comes."""
    answer = 'Working.\n{\n"pending": [\n' + ('a\\"' * 50_000)
    started = time.monotonic()
    ok, parsed, _ = validate(answer, _RESPONSE_FORMAT)
    elapsed = time.monotonic() - started

    assert elapsed < 2.0
    assert ok is False and parsed is None


@pytest.mark.parametrize(
    "answer",
    [
        "```" + " " * 100_000 + "x",
        " " * 100_000 + "```json",
        "```json\n" * 20_000,
        "`" * 100_000,
        ("```" + " " * 50 + "\n") * 5_000 + "{",
        "```\n" + "\t" * 100_000,
    ],
)
def test_validate_reads_hostile_fence_lines_in_linear_time(answer):
    """The fence is read by a line-anchored scan with no lazy quantifier, so text that made the
    old `(.*?)` regex quadratic — an unclosed fence, then tens of thousands of blanks — and the
    shapes that would do it to a scan (a very long line, very many fence lines) stay cheap. Like
    the test above, it stops at the parse, so no child is involved."""
    started = time.monotonic()
    ok, parsed, _ = validate(answer, _RESPONSE_FORMAT)
    elapsed = time.monotonic() - started

    assert elapsed < 2.0
    assert ok is False and parsed is None


def test_validate_async_keeps_off_the_shared_default_executor():
    """`/api/health` and the LLM broker share the loop's default executor. Schema
    evaluations park their threads for as long as a child runs, so they get a pool of
    their own: a caller who fills it must not be able to starve those."""
    import asyncio
    from concurrent.futures import ThreadPoolExecutor

    class _Forbidden(ThreadPoolExecutor):
        def submit(self, *args, **kwargs):
            raise AssertionError("schema evaluation must not run on the shared default executor")

    async def _drive():
        asyncio.get_running_loop().set_default_executor(_Forbidden(max_workers=1))
        return await structured_output.validate_async('{"name": "Ada", "age": 30}', _RESPONSE_FORMAT)

    ok, parsed, err = asyncio.run(_drive())
    assert ok and err is None and parsed == {"name": "Ada", "age": 30}


@pytest.mark.parametrize("response_format", [None, {}, {"type": "text"}, {"type": "json_object"}])
def test_validate_async_passes_a_request_without_a_schema_straight_through(monkeypatch, response_format):
    """A plain `/responses` call goes through here too. It must never queue behind an
    evaluation, so it never touches the pool at all."""
    import asyncio

    class _Poisoned:
        def submit(self, *args, **kwargs):
            raise AssertionError("no schema was asked for, so nothing may be submitted")

    monkeypatch.setattr(schema_evaluation, "_evaluation_pool", _Poisoned())
    assert asyncio.run(structured_output.validate_async("anything", response_format)) == (True, None, None)


def test_validate_async_carries_the_callers_context_into_the_pool(monkeypatch):
    """`asyncio.to_thread` copies context variables (the request id in the logs among
    them); `run_in_executor` does not, so `validate_async` does it itself."""
    import asyncio
    import contextvars

    marker = contextvars.ContextVar("marker", default="unset")
    monkeypatch.setattr(structured_output, "validate", lambda answer, response_format: (True, marker.get(), None))

    async def _drive():
        marker.set("from-the-request")
        return await structured_output.validate_async("x", _RESPONSE_FORMAT)

    assert asyncio.run(_drive()) == (True, "from-the-request", None)


def test_validate_async_never_runs_more_children_than_the_pool_allows(monkeypatch):
    """The pool is also what caps how many evaluations (one child, and its memory
    allowance, each) the API process runs at once. Counted, not timed."""
    import asyncio
    import threading

    lock = threading.Lock()
    running = peak = 0

    def _child(*args, **kwargs):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.2)
        with lock:
            running -= 1
        return {"verdict": "ok", "message": ""}

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _child)

    async def _drive():
        return await asyncio.gather(
            *(structured_output.validate_async('{"name": "Ada", "age": 30}', _RESPONSE_FORMAT) for _ in range(6))
        )

    results = asyncio.run(_drive())
    assert all(ok for ok, _, _ in results)
    # Two by design. The bounds let it be tuned, and keep the pool from quietly becoming
    # unbounded (or serial: 1 would mean the pool never overlaps a thing).
    assert 2 <= peak <= 4


def test_the_default_bounds_are_a_few_cpu_seconds_and_are_what_the_child_and_the_runner_are_given(monkeypatch):
    """Every other test shrinks the bound to 2 s, so none of them would notice the real one
    growing to an hour, or no longer reaching the child at all. The CPU seconds go to the worker
    in the payload (which is what holds the child to them); the runner gets the wall-clock backstop."""
    seen = {}

    def _runner(module, args, *, timeout_sec, **kwargs):
        seen["cpu_seconds"] = args["cpu_seconds"]
        seen["timeout_sec"] = timeout_sec
        return {"verdict": "ok", "message": ""}

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _runner)
    ok, _, _ = validate('{"name": "Ada", "age": 30}', _RESPONSE_FORMAT)

    assert ok
    assert seen["cpu_seconds"] == schema_evaluation.EVALUATION_CPU_S
    assert seen["timeout_sec"] == schema_evaluation.EVALUATION_WALL_CLOCK_S
    assert 1 <= schema_evaluation.EVALUATION_CPU_S <= 10


def test_the_workers_cpu_ceiling_admits_the_bound_the_parent_asks_for():
    """`RLIMIT_CPU` is what stops the child now, and what the worker holds itself to is what the
    parent asks for, up to a ceiling (which is also what an orphaned child is held to). A bound
    above the ceiling would be silently cut to it."""
    from src import _schema_eval_worker

    assert _schema_eval_worker._CPU_LIMIT_SECONDS >= schema_evaluation.EVALUATION_CPU_S


_DRAFT_3 = "http://json-schema.org/draft-03/schema#"


@pytest.mark.parametrize(
    "schema",
    [
        {"$schema": _DRAFT_3, "extends": {"type": "string", "pattern": "^(a+)+$"}},
        {"$schema": _DRAFT_3, "disallow": [{"type": "string", "pattern": "^(a+)+$"}]},
        {"$schema": _DRAFT_3, "type": [{"type": "string", "pattern": "^(a+)+$"}]},
        {"$schema": _DRAFT_3, "type": "string"},
    ],
    ids=["extends", "disallow", "schema-valued-type", "plain-draft-3"],
)
def test_response_format_error_refuses_draft_3_where_the_walk_cannot_see_into_it(schema):
    """A scheduled schema may not carry a regex or a reference, and `_schema_problem` finds
    them by reading the keywords that hold subschemas. Draft 3 has three more (`extends`,
    `disallow`, a schema-valued `type`) that it does not read, so a `pattern` could sit in
    one unseen: the same schema, minus the draft, is refused as a regex."""
    message = response_format_error({"type": "json_schema", "schema": schema})
    assert message and "draft 3" in message and "may not" in message


@pytest.mark.parametrize(
    "draft",
    [
        "http://json-schema.org/draft-04/schema#",
        "http://json-schema.org/draft-06/schema#",
        "http://json-schema.org/draft-07/schema#",
        "https://json-schema.org/draft/2019-09/schema",
        "https://json-schema.org/draft/2020-12/schema",
    ],
)
def test_response_format_error_still_accepts_the_other_drafts(draft):
    schema = {"$schema": draft, "type": "object", "properties": {"n": {"type": "integer"}}}
    assert response_format_error({"type": "json_schema", "schema": schema}) is None


def _draft_3_positions():
    """The draft-3 node under every keyword `_schema_problem` descends through, read from the
    walk's own tables, so a keyword added to them is covered without touching this test.
    `patternProperties` is left out: it is refused as a regex before the walk looks inside."""
    poison = {"$schema": _DRAFT_3, "extends": {"type": "string", "pattern": "^(a+)+$"}}
    for keyword in sorted(structured_output._SUBSCHEMA_KEYWORDS):
        yield pytest.param({keyword: dict(poison)}, id=keyword)
    for keyword in sorted(structured_output._SUBSCHEMA_LIST_KEYWORDS):
        yield pytest.param({keyword: [dict(poison)]}, id=f"{keyword}[0]")
    for keyword in sorted(structured_output._SUBSCHEMA_MAP_KEYWORDS - {"patternProperties"}):
        yield pytest.param({keyword: {"k": dict(poison)}}, id=f"{keyword}.k")


@pytest.mark.parametrize("schema", list(_draft_3_positions()))
def test_response_format_error_finds_a_draft_3_node_under_every_keyword_it_descends_through(schema):
    """jsonschema re-selects the dialect for every subschema from its own `$schema`, so a draft-3
    node (whose `extends` a `pattern` can hide in) is evaluated as draft 3 wherever it sits, under
    a root that is not draft 3 at all. Looking at the root's `$schema` alone misses it."""
    message = response_format_error({"type": "json_schema", "schema": schema})
    assert message and "draft 3" in message


def test_a_nested_draft_3_node_really_is_evaluated_as_draft_3():
    """The premise of the check above, pinned: under a 2020-12 root, `extends` is an unknown
    keyword and would be ignored. If jsonschema ever stops switching dialects mid-schema, this
    fails and the check can be reconsidered."""
    schema = {"type": "object", "properties": {"x": {"$schema": _DRAFT_3, "extends": {"type": "string"}}}}
    ok, _, err = validate('{"x": 1}', {"type": "json_schema", "schema": schema})
    assert not ok and "does not match schema" in err


@pytest.mark.parametrize(
    "draft",
    [
        "http://json-schema.org/draft-04/schema#",
        "http://json-schema.org/draft-07/schema#",
        "https://json-schema.org/draft/2019-09/schema",
        "https://json-schema.org/draft/2020-12/schema",
    ],
)
def test_response_format_error_still_accepts_a_nested_dialect_that_is_not_draft_3(draft):
    schema = {"type": "object", "properties": {"x": {"$schema": draft, "type": "string"}}}
    assert response_format_error({"type": "json_schema", "schema": schema}) is None


def test_validate_async_turns_a_burst_away_instead_of_queueing_without_bound(monkeypatch):
    """The pool bounds how many children run, not how many requests wait, and every waiter holds
    its answer and schema in memory. What is held (running plus waiting) is capped, and a burst
    beyond it is turned away at once, with the slot freed when the evaluation ENDS."""
    import asyncio
    import threading

    monkeypatch.setattr(schema_evaluation, "_EVALUATION_ADMISSION_LIMIT", 3)
    release = threading.Event()

    def _child(*args, **kwargs):
        release.wait(10)
        return {"verdict": "ok", "message": ""}

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _child)
    answer = '{"name": "Ada", "age": 30}'

    async def _drive():
        held = [asyncio.ensure_future(structured_output.validate_async(answer, _RESPONSE_FORMAT)) for _ in range(3)]
        try:
            await asyncio.sleep(0.2)  # two running, one waiting
            with pytest.raises(structured_output.EvaluatorUnavailable):
                await structured_output.validate_async(answer, _RESPONSE_FORMAT)
        finally:
            release.set()
        results = await asyncio.gather(*held)
        return results, await structured_output.validate_async(answer, _RESPONSE_FORMAT)

    results, after = asyncio.run(_drive())
    assert all(ok for ok, _, _ in results) and after[0]
    assert schema_evaluation._evaluations_held == 0


def test_validate_async_frees_its_slot_when_the_awaiting_request_is_cancelled(monkeypatch):
    """A cancelled request leaves its child running, and that child still occupies the pool, so the
    slot is released when the evaluation ends, not when the awaiting task gives up."""
    import asyncio
    import threading

    release = threading.Event()
    started = threading.Event()

    def _child(*args, **kwargs):
        started.set()
        release.wait(10)
        return {"verdict": "ok", "message": ""}

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _child)

    async def _drive():
        task = asyncio.ensure_future(structured_output.validate_async('{"name": "Ada", "age": 30}', _RESPONSE_FORMAT))
        await asyncio.sleep(0.2)
        assert started.is_set()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        held_while_running = schema_evaluation._evaluations_held
        release.set()
        await asyncio.sleep(0.3)
        return held_while_running

    held_while_running = asyncio.run(_drive())
    assert held_while_running == 1
    assert schema_evaluation._evaluations_held == 0


def test_validate_async_drops_a_request_cancelled_before_its_evaluation_started(monkeypatch):
    """A request cancelled while it is still QUEUED behind the running evaluations never starts a
    child, and its slot is freed at once rather than leaking for the life of the process."""
    import asyncio
    import threading

    release = threading.Event()
    started: list[int] = []

    def _child(*args, **kwargs):
        started.append(1)
        release.wait(10)
        return {"verdict": "ok", "message": ""}

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _child)
    answer = '{"name": "Ada", "age": 30}'

    async def _drive():
        running = [
            asyncio.ensure_future(structured_output.validate_async(answer, _RESPONSE_FORMAT))
            for _ in range(schema_evaluation._EVALUATION_WORKERS)
        ]
        await asyncio.sleep(0.2)
        queued = asyncio.ensure_future(structured_output.validate_async(answer, _RESPONSE_FORMAT))
        await asyncio.sleep(0.1)
        held_before = schema_evaluation._evaluations_held
        queued.cancel()
        with pytest.raises(asyncio.CancelledError):
            await queued
        held_after = schema_evaluation._evaluations_held
        release.set()
        await asyncio.gather(*running)
        return held_before, held_after

    held_before, held_after = asyncio.run(_drive())
    assert held_before == schema_evaluation._EVALUATION_WORKERS + 1
    assert held_after == schema_evaluation._EVALUATION_WORKERS  # the queued one gave its slot back at once
    assert len(started) == schema_evaluation._EVALUATION_WORKERS  # and never started a child
    assert schema_evaluation._evaluations_held == 0


def test_responses_an_evaluator_that_fails_is_a_503_that_keeps_the_paid_answer(env, monkeypatch, no_retry_pause):
    """An evaluator outage says nothing about the caller's schema. It must not be a 422 that is
    cached under the Idempotency-Key for a day: it is a retryable 503 that keeps the paid answer,
    closes the run `failed` with its usage, and is replayed only briefly."""
    import app.api.agent_runtime as runtime
    from src._subprocess_runner import SubprocessJobError

    fake_repo = _FakeAgentRunsRepo()
    monkeypatch.setattr(runtime, "agent_runs_repo", lambda: fake_repo)
    calls: list[dict] = []
    _patch_run_one_shot(monkeypatch, chat_id="chat-outage", answer='{"name": "Ada", "age": 30}', calls=calls)

    def _down(*args, **kwargs):
        raise SubprocessJobError("subprocess exited 1", exit_code=1)

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _down)

    headers = {**_auth(env["owner_token"]), "Idempotency-Key": "evaluator-down"}
    payload = {"input": "give me a person", "response_format": _RESPONSE_FORMAT}
    r = env["client"].post("/api/v1/agents/support-bot/responses", json=payload, headers=headers)

    assert r.status_code == 503
    body = r.json()
    assert body["code"] == "evaluator_unavailable"
    assert body["message"] == "the answer could not be checked against the schema: the evaluator failed to answer"
    assert body["session_id"] == "chat-outage"
    assert body["raw_answer"] == '{"name": "Ada", "age": 30}'
    assert body["usage"] == {"input": 0, "output": 0, "cache_read": 0, "cache_creation": 0, "total": 0}
    assert r.headers["retry-after"] == str(runtime._EVALUATOR_RETRY_AFTER_S)
    # Kept for seconds, not for the day a real response is, and for less than the client was told to
    # wait: a client that waits as told must reach a working evaluator, not read the failure back.
    from datetime import UTC, datetime

    row = runtime.idempotency_repo().get("evaluator-down", "owner1", env["agent_id"])
    assert row is not None and row["status_code"] == 503
    expires_at = row["expires_at"]
    if isinstance(expires_at, str):
        expires_at = datetime.fromisoformat(expires_at)
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    assert 0 < (expires_at - datetime.now(UTC)).total_seconds() <= runtime._SERVICE_FAULT_REPLAY_TTL_S
    assert runtime._SERVICE_FAULT_REPLAY_TTL_S < runtime._EVALUATOR_RETRY_AFTER_S
    # The paid turn is recorded with what it spent, under its own code.
    assert len(fake_repo.closed) == 1
    assert fake_repo.closed[0]["status"] == "failed"
    assert fake_repo.closed[0]["error_code"] == "evaluator_unavailable"
    assert fake_repo.closed[0]["session_id"] == "chat-outage"
    # And within that window a retry replays it rather than re-running the (paid) turn.
    again = env["client"].post("/api/v1/agents/support-bot/responses", json=payload, headers=headers)
    assert again.status_code == 503 and len(calls) == 1
    assert again.json() == body
    assert again.headers["retry-after"] == str(runtime._EVALUATOR_RETRY_AFTER_S)


def test_responses_a_request_cancelled_while_its_answer_is_validated_still_records_the_run(
    env, monkeypatch, shared_app
):
    """The `await` after the paid turn is a new place a request can be cancelled. The dispatch
    guard alone would file that run `cancelled` with neither the session nor the usage the turn
    spent, so it is closed first, with both. A run keeps its FIRST terminal write, which the
    fake below reproduces (the real `close_run` is guarded on the row being non-terminal)."""
    import asyncio

    import httpx

    import app.api.agent_runtime as runtime

    class _FirstCloseWins(_FakeAgentRunsRepo):
        def close_run(self, run_id, status, **kw):
            if any(closed["id"] == run_id for closed in self.closed):
                return False
            return super().close_run(run_id, status, **kw)

    fake_repo = _FirstCloseWins()
    monkeypatch.setattr(runtime, "agent_runs_repo", lambda: fake_repo)
    _patch_run_one_shot(monkeypatch, chat_id="chat-cancelled", answer='{"name": "Ada", "age": 30}')

    async def _drive():
        validating = asyncio.Event()

        async def _hangs(answer, response_format):
            validating.set()
            await asyncio.sleep(30)

        monkeypatch.setattr(runtime, "validate_async", _hangs)
        transport = httpx.ASGITransport(app=shared_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            request = asyncio.ensure_future(
                client.post(
                    "/api/v1/agents/support-bot/responses",
                    json={"input": "give me a person", "response_format": _RESPONSE_FORMAT},
                    headers=_auth(env["owner_token"]),
                )
            )
            await asyncio.wait_for(validating.wait(), 10)
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request

    asyncio.run(_drive())

    assert len(fake_repo.closed) == 1
    closed = fake_repo.closed[0]
    assert closed["status"] == "cancelled"
    assert closed["error_code"] == "cancelled_during_validation"
    assert closed["session_id"] == "chat-cancelled"
    assert closed["tokens_input"] == 0 and closed["tokens_output"] == 0  # the usage rode along, not omitted


def test_background_job_evaluator_outage_fails_the_job_under_its_own_code_and_keeps_the_answer(
    env, monkeypatch, no_retry_pause
):
    """A job cannot be retried (that would re-run the paid turn), but a failure that is the
    service's own must not read as `schema_validation_failed`, and the answer must not be lost."""
    import asyncio

    from app.chat import headless
    from src._subprocess_runner import SubprocessJobError

    async def _fake_run_one_shot(manager, *, user_email, agent_id, prompt, timeout_s, **_kwargs):
        return {"chat_id": "chat-bg-down", "answer": '{"name": "Ada", "age": 30}', "timed_out": False}

    monkeypatch.setattr(headless, "run_one_shot", _fake_run_one_shot)

    def _down(*args, **kwargs):
        raise SubprocessJobError("subprocess exited 1", exit_code=1)

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _down)

    from app.worker.kinds import _run_agent_response

    async def _drive():
        from app.chat.manager import set_current_chat_manager
        from src.repositories import jobs_repo

        set_current_chat_manager(object())
        try:
            job = jobs_repo().enqueue(
                "agent_response",
                {
                    "mode": "fresh",
                    "owner_user_id": "owner1",
                    "owner_email": "owner@test.com",
                    "agent_id": env["agent_id"],
                    "prompt": "give me a person",
                    "response_format": _RESPONSE_FORMAT,
                },
            )
            claimed = jobs_repo().claim_next(kinds=["agent_response"], worker_id="w1")
            assert claimed["id"] == job["id"]
            try:
                await asyncio.to_thread(_run_agent_response, claimed["payload_json"])
            except RuntimeError as exc:
                jobs_repo().fail(job["id"], "w1", claimed["lease_token"], str(exc), retry_in_seconds=None)
            return job["id"]
        finally:
            set_current_chat_manager(None)

    job_id = asyncio.run(_drive())

    r = env["client"].get(f"/api/v1/jobs/{job_id}", headers=_auth(env["owner_token"]))
    assert r.status_code == 200
    finished = r.json()
    assert finished["status"] == "failed"
    assert finished["error"]["code"] == "evaluator_unavailable"
    assert finished["error"]["session_id"] == "chat-bg-down"
    assert finished["error"]["raw_answer"] == '{"name": "Ada", "age": 30}'


def test_the_api_and_the_worker_agree_on_every_job_error_prefix():
    """`agent_runtime` duplicates the worker's prefixes on purpose (it must not import the worker),
    so the contract is the string value. A drift would turn a structured job error back into an
    opaque string."""
    import app.api.agent_runtime as runtime
    from app.worker import kinds

    assert runtime._SCHEMA_VALIDATION_ERROR_PREFIX == kinds.SCHEMA_VALIDATION_ERROR_PREFIX
    assert runtime._TURN_FAILED_ERROR_PREFIX == kinds.TURN_FAILED_ERROR_PREFIX
    assert runtime._EVALUATOR_UNAVAILABLE_ERROR_PREFIX == kinds.EVALUATOR_UNAVAILABLE_ERROR_PREFIX
    body = {"code": "evaluator_unavailable", "message": "m", "session_id": "s", "usage": {}, "raw_answer": "a"}
    assert runtime._serialize_error(kinds.EVALUATOR_UNAVAILABLE_ERROR_PREFIX + json.dumps(body)) == body


class _CancellingAgentRunsRepo(_FakeAgentRunsRepo):
    def __init__(self, cancelled_by="u_owner"):
        super().__init__()
        self.cancelled_by = cancelled_by

    def get(self, run_id):
        if not any(c["id"] == run_id for c in self.closed):
            return {"id": run_id, "status": "running", "cancel_requested_at": None}
        return {
            "id": run_id,
            "status": "cancelled",
            "cancel_requested_at": "2026-10-08T00:00:00+00:00",
            "cancel_requested_by": self.cancelled_by,
        }


def _refusing_run_one_shot(monkeypatch, outcome, calls):
    import app.api.agent_runtime as runtime
    from src.repositories.agent_runs_pg import RunDispatchRefused

    async def _refused(manager, **kwargs):
        calls.append(kwargs.get("run_id"))
        raise RunDispatchRefused(outcome, kwargs.get("run_id"))

    monkeypatch.setattr(runtime, "run_one_shot", _refused)
    monkeypatch.setattr(runtime, "get_current_chat_manager", lambda: object())


def test_a_sync_run_cancelled_before_its_prompt_was_sent_answers_a_stored_409(env, monkeypatch):
    import app.api.agent_runtime as runtime

    fake_repo = _CancellingAgentRunsRepo()
    monkeypatch.setattr(runtime, "agent_runs_repo", lambda: fake_repo)
    calls: list = []
    _refusing_run_one_shot(monkeypatch, "cancelled", calls)
    headers = {**_auth(env["owner_token"]), "Idempotency-Key": "cancel-before-send"}

    first = env["client"].post("/api/v1/agents/support-bot/responses", json={"input": "hi"}, headers=headers)
    replay = env["client"].post("/api/v1/agents/support-bot/responses", json={"input": "hi"}, headers=headers)

    assert first.status_code == 409, first.text
    assert first.json()["code"] == "run_cancelled"
    assert first.json()["partial_answer"] is None
    assert replay.status_code == 409
    assert replay.json() == first.json()
    assert len(calls) == 1 and calls[0]
    assert [(c["status"], c["error_code"]) for c in fake_repo.closed] == [("cancelled", "run_cancelled")]


def test_any_other_refused_bind_is_still_a_503(env, monkeypatch):
    import app.api.agent_runtime as runtime

    monkeypatch.setattr(runtime, "agent_runs_repo", lambda: _CancellingAgentRunsRepo())
    _refusing_run_one_shot(monkeypatch, "conflict", [])

    r = env["client"].post(
        "/api/v1/agents/support-bot/responses", json={"input": "hi"}, headers=_auth(env["owner_token"])
    )

    assert r.status_code == 503, r.text
    assert r.json()["detail"]["code"] == "run_dispatch_refused"


def test_a_sync_turn_whose_session_was_purged_mid_turn_answers_409_with_the_partial_answer(env, monkeypatch):
    import app.api.agent_runtime as runtime

    fake_repo = _CancellingAgentRunsRepo(cancelled_by="system:session_purge")
    monkeypatch.setattr(runtime, "agent_runs_repo", lambda: fake_repo)
    _patch_run_one_shot(monkeypatch, answer="written so far")

    r = env["client"].post(
        "/api/v1/agents/support-bot/responses", json={"input": "hi"}, headers=_auth(env["owner_token"])
    )

    assert r.status_code == 409, r.text
    body = r.json()
    assert (body["code"], body["partial_answer"], body["session_id"]) == ("session_purged", "written so far", "chat-1")
    assert "answer" not in body
