"""`_extract_json_from_text` reads a model's fenced JSON in linear time.

The fence used to be found with ``` ```(?:json)?\\s*\\n?(.*?)\\n?\\s*``` ``` (DOTALL). Every
unbounded piece of that pattern can hand characters to its neighbour, so an opening fence
that is never closed, followed by a run of whitespace, is CUBIC: 800 spaces cost 0.12 s,
1,600 cost 0.9 s, 3,200 cost 7 s. The text is the model's, steered by whoever writes the
prompt, and `re` holds the GIL for the whole match, so a worker thread does not save the
caller (security playbook section 5). The fence is now found with two `str.find` calls.
"""

from __future__ import annotations

import json
import random
import re
import time

import pytest

from connectors.llm import openai_compat
from connectors.llm.exceptions import LLMFormatError
from connectors.llm.openai_compat import _extract_json_from_text

#: The pattern this module used before it stopped using a regex. Kept HERE, as the oracle the
#: replacement is compared with, never imported from the module under test.
_OLD_FENCE = re.compile(r"```(?:json)?\s*\n?(.*?)\n?\s*```", re.DOTALL)


def _old_fence_body(text: str) -> str | None:
    match = _OLD_FENCE.search(text)
    return match.group(1).strip() if match else None


def _old_extract_json_from_text(text: str):
    """`_extract_json_from_text` as it was, ending in the regex, as ("ok", value) or ("err",)."""
    stripped = text.strip()
    try:
        return ("ok", json.loads(stripped))
    except json.JSONDecodeError:
        pass
    fence_match = _OLD_FENCE.search(stripped)
    if fence_match:
        try:
            return ("ok", json.loads(fence_match.group(1).strip()))
        except json.JSONDecodeError:
            pass
    first_brace = stripped.find("{")
    last_brace = stripped.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        try:
            return ("ok", json.loads(stripped[first_brace : last_brace + 1]))
        except json.JSONDecodeError:
            pass
    return ("err",)


def _new_extract_json_from_text(text: str):
    try:
        return ("ok", _extract_json_from_text(text))
    except LLMFormatError:
        return ("err",)


# ── linear time ─────────────────────────────────────────────────────────────

_HUGE = 100_000


@pytest.mark.parametrize("fill", [" ", "\n", " \n", "\t"], ids=["spaces", "newlines", "mixed", "tabs"])
@pytest.mark.parametrize("tag", ["", "json"], ids=["bare", "json-tag"])
def test_an_unclosed_fence_followed_by_whitespace_stays_linear(tag, fill):
    """An opening fence with no closing one, then a hundred thousand characters of
    whitespace. The old pattern never finished this (it is cubic: the 3,200-space case
    alone took 7 s), so the failure it produced here was pytest's own timeout. The bound is
    generous for a linear scan, which takes microseconds."""
    hostile = "```" + tag + fill * _HUGE + "x"

    started = time.monotonic()
    with pytest.raises(LLMFormatError, match="Could not extract valid JSON"):
        _extract_json_from_text(hostile)

    assert time.monotonic() - started < 2.0


def test_a_closed_fence_around_a_huge_whitespace_run_stays_linear():
    started = time.monotonic()
    assert _extract_json_from_text("```json" + " " * _HUGE + '{"a": 1}' + " " * _HUGE + "```") == {"a": 1}
    assert time.monotonic() - started < 2.0


def test_json_fenced_in_prose_is_still_extracted():
    text = 'Sure, here you go:\n```json\n{"a": [1, 2]}\n```\nAnything else?'
    assert _extract_json_from_text(text) == {"a": [1, 2]}


# ── the replacement reads a fence exactly as the regex did ──────────────────

_FENCE_EDGE_CASES = [
    "",
    "```",
    "``````",
    "````",
    "`````",
    "``````` ",
    "```json```",
    "```jso```",
    "```jso```n",
    "```json",
    "```json\n```",
    "```jsonjson```",
    "```JSON\n{}\n```",  # no IGNORECASE on this pattern: `JSON` is body text, not a language tag
    "```Json {} ```",
    "```jſon\n{}```",  # nor is the long s read as an `s`
    "```\n{}\n```",
    "```\n\n{}\n\n```",
    "```  json {} ```",
    "```json\r\n{}\r\n```",
    "a ```x``` b ```y```",
    "```x",
    "x```",
    "``` ``` ```",
    "````x```",
    "``````json",
    'text```json\n{"a": 1}\n```tail',
    " ``` x ```",
    "```\x1c{}\x1c```",
    "```\xa0{}\xa0```",
    "```" + " " * 50 + "x```",
    "```" + " " * 50 + "x",
]

_FENCE_ALPHABET = [
    "`",
    "`",
    "`",
    "```",
    "json",
    "JSON",
    "Json",
    "j",
    "s",
    "ſ",
    " ",
    "\n",
    "\r",
    "\t",
    "a",
    "{",
    "}",
    " ",
    "\x1c",
    "\xa0",
]


def test_fenced_body_still_reads_a_fence_exactly_as_the_regex_did():
    """Two `str.find` calls replaced the regex, so the old behaviour is the oracle: the edge
    cases above, and 20,000 seeded strings over the characters that matter (the fence itself,
    the language tag in three cases and its look-alikes, and every kind of whitespace
    `\\s` and `str.strip` agree on)."""
    rng = random.Random(2892)
    fuzz = ["".join(rng.choice(_FENCE_ALPHABET) for _ in range(rng.randint(0, 12))) for _ in range(20_000)]
    for case in _FENCE_EDGE_CASES + fuzz:
        assert openai_compat._fenced_body(case) == _old_fence_body(case), repr(case)


_JSONISH_ALPHABET = [
    "```",
    "```",
    "`",
    "json",
    "JSON",
    " ",
    "\n",
    " ",
    '{"a": 1}',
    "{}",
    "[1, 2]",
    "1",
    "null",
    "x",
    "{",
    "}",
]


def test_extract_json_from_text_still_gives_the_answers_the_regex_did():
    """The same, one level up: what a caller sees. The alphabet is biased towards JSON
    fragments so that a real share of the cases parse, through the fence or around it."""
    rng = random.Random(2893)
    fuzz = ["".join(rng.choice(_JSONISH_ALPHABET) for _ in range(rng.randint(0, 10))) for _ in range(5_000)]
    parsed = 0
    for case in _FENCE_EDGE_CASES + fuzz:
        expected = _old_extract_json_from_text(case)
        parsed += expected[0] == "ok"
        assert _new_extract_json_from_text(case) == expected, repr(case)
    assert parsed > 500, "the fuzz alphabet no longer produces parseable answers; the comparison proves little"
