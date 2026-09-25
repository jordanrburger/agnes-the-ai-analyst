"""`response_format: json_schema` — server-side structured output (V1b Task 7).

`app.chat.structured_output.validate`/`schema_directive` are pure-function
unit tests; the API section drives `POST /api/v1/agents/{slug}/responses`
with a fake `run_one_shot` (same seam `test_agent_responses_api.py` uses)
returning a canned answer, to exercise the 200-with-`parsed` and
422-`schema_validation_failed` wiring end to end — including that the 422 is
stored under an `Idempotency-Key` and replayed verbatim (no re-run) like any
other terminal response (C13)."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token
from app.chat.structured_output import response_format_error, schema_directive, validate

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
    ok, parsed, err = validate(answer, _RESPONSE_FORMAT)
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


def _patch_run_one_shot(monkeypatch, *, chat_id="chat-1", answer="hi there", timed_out=False, calls=None):
    async def _fake_run_one_shot(manager, *, user_email, agent_id, prompt, timeout_s, **_kwargs):
        if calls is not None:
            calls.append({"user_email": user_email, "agent_id": agent_id, "prompt": prompt, "timeout_s": timeout_s})
        return {"chat_id": chat_id, "answer": answer, "timed_out": timed_out}

    import app.api.agent_runtime as agent_runtime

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


def test_responses_timed_out_partial_answer_persists_no_outcome(env, monkeypatch):
    """A wait that timed out with a parseable partial answer in hand is served,
    but the turn is still generating server-side: it is not the FINAL answer, so
    it must not become the run's outcome (the worker skips validation on
    timed-out legs for the same reason)."""
    import app.api.agent_runtime as runtime

    fake_repo = _FakeAgentRunsRepo()
    monkeypatch.setattr(runtime, "agent_runs_repo", lambda: fake_repo)
    _patch_run_one_shot(monkeypatch, answer='{"name": "Ada", "age": 30}', timed_out=True)

    r = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "give me a person", "response_format": _RESPONSE_FORMAT},
        headers=_auth(env["owner_token"]),
    )

    assert r.status_code == 200
    assert r.json()["parsed"] == {"name": "Ada", "age": 30}  # still served to the caller
    assert len(fake_repo.closed) == 1
    assert fake_repo.closed[0]["outcome"] is None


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

    import app.chat.headless as headless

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

    import app.chat.headless as headless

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

    import app.chat.headless as headless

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
    one cannot be proven linear-time, and `^(a+)+$` against a near-match pins the
    worker (security playbook: regexes over untrusted input must be linear-time),
    so a schema that runs unattended may not carry one."""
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
    ok, parsed, err = validate("[" * 100 + "]" * 100, {"type": "json_schema", "schema": {}})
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
