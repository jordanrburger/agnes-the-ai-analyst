"""``contains_code`` stays linear-time over hostile transcript text (#3043).

``_contains_code`` runs for EVERY conversation whenever ``session_analysis.enabled``,
over chat / analyst transcript text a caller steers (security playbook, section 5).
Two of its patterns were super-linear:

* ``\\bSELECT\\b.+?\\bFROM\\b`` (DOTALL): every ``SELECT`` with no ``FROM`` after it
  rescans to the end of the string -- ``"SELECT " * 16_000`` (112 KB) took 5-15 s.
* ``^\\s*(?:import|from)\\s+\\w+`` (MULTILINE): ``\\s*`` spans newlines, so every line
  start of a blank-line run rescans the rest of the run -- ``"\\n" * 112_000`` takes
  minutes.

The replacements are a first-``SELECT`` then ``FROM`` search and a
keyword search with a bounded backward look at the leading whitespace. The ORIGINAL
patterns live here, and only here, as the oracle the new code must agree with on
every input.
"""

from __future__ import annotations

import random
import re
import time
from datetime import UTC, datetime

import pytest

from src.session_analysis.deterministic import _contains_code, compute_deterministic
from src.session_analysis.record import ConversationRecord, Message

_ORACLE_PATTERNS = (
    re.compile(r"\bdef\s+\w+\s*\(", re.IGNORECASE),
    re.compile(r"\bSELECT\b.+?\bFROM\b", re.IGNORECASE | re.DOTALL),
    re.compile(r"^\s*(?:import|from)\s+\w+", re.IGNORECASE | re.MULTILINE),
    re.compile(r"\bfunction\s+\w+\s*\("),
    re.compile(r"`{3}"),
)
_ORACLE_SELECT = _ORACLE_PATTERNS[1]
_ORACLE_IMPORT = _ORACLE_PATTERNS[2]


def _oracle(text: str) -> bool:
    return any(p.search(text) for p in _ORACLE_PATTERNS)


def _record(transcript: str) -> ConversationRecord:
    return ConversationRecord(
        source="chat",
        thread_id="t1",
        conversation_start=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        conversation_end=datetime(2026, 9, 1, 10, 5, tzinfo=UTC),
        transcript=transcript,
        messages=(Message("user", "hi"), Message("assistant", "hello.")),
        turn_count=1,
        message_count=2,
        tool_call_count=0,
        tool_names=(),
        tool_error_count=0,
        last_run_status="ok",
        error_types=(),
        explicit_feedback_rating=None,
        total_tokens=1,
        total_cost=0.0,
        primary_model="m",
    )


_SIZE = 112_000
_BOUND = 1.0

_HOSTILE = {
    "select_no_from": "SELECT " * (_SIZE // 7),
    "select_no_from_newlines": "SELECT\n" * (_SIZE // 7),
    "select_then_from_before": "x " + "FROM " * (_SIZE // 5) + "SELECT " * 2,
    "blank_lines": "\n" * _SIZE,
    "space_newline_runs": " \n" * (_SIZE // 2),
    "import_after_blank_lines": "\n" * _SIZE + "import",
    "import_keyword_repeated": "import " * (_SIZE // 7),
    "from_spaces": "from" + " " * _SIZE,
    "def_spaces": "def" + " " * _SIZE,
    "def_repeated": "def a " * (_SIZE // 6),
    "function_repeated": "function a " * (_SIZE // 11),
}


@pytest.mark.parametrize("name", sorted(_HOSTILE))
def test_compute_deterministic_stays_linear_on_hostile_text(name):
    text = _HOSTILE[name]
    started = time.monotonic()
    facets = compute_deterministic(_record(text))
    elapsed = time.monotonic() - started
    assert elapsed < _BOUND, f"{name}: {elapsed:.2f}s"
    assert facets.contains_code is _oracle_small(name)


def _oracle_small(name: str) -> bool:
    """Verdicts for the hostile shapes, derived by hand (the oracle itself is
    the thing that does not terminate on them)."""
    return {
        "select_no_from": False,
        "select_no_from_newlines": False,
        "select_then_from_before": False,
        "blank_lines": False,
        "space_newline_runs": False,
        "import_after_blank_lines": False,
        "import_keyword_repeated": True,
        "from_spaces": False,
        "def_spaces": False,
        "def_repeated": False,
        "function_repeated": False,
    }[name]


def test_select_with_a_late_from_is_still_found_in_a_huge_transcript():
    text = "SELECT " * 16_000 + "x FROM t"
    started = time.monotonic()
    assert _contains_code(text) is True
    assert time.monotonic() - started < _BOUND


def test_import_after_a_huge_blank_run_is_still_found():
    text = "\n" * _SIZE + "import os"
    started = time.monotonic()
    assert _contains_code(text) is True
    assert time.monotonic() - started < _BOUND


_EDGE_CASES = [
    "SELECT a FROM t",
    "select a from t",
    "SeLeCt a FrOm t",
    "SELECT\nFROM",
    "SELECT FROM",
    "SELECTFROM",
    "SELECT",
    "FROM",
    "FROM x SELECT y",
    "FROM x SELECT y FROM z",
    "SELECTED a FROM t",
    "REselect a FROM t",
    "SELECT a FROMAGE",
    "SELECT a AFROM b",
    "SELECT a _FROM b",
    "SELECT_ a FROM b",
    "SELECT a FROM_ b",
    "SELECTé a FROM t",
    "éSELECT a FROM t",
    "SELECT a FROMé t",
    "SELECT — FROM t",
    "SELECT a FROM t",
    "SELECT a\rFROM t",
    "SELECT(a)FROM(t)",
    "SELECTſ a FROM t",
    "ſelect a FROM t",
    "SELECT a KROM t",
    "SELECT a FROM",
    "xSELECT a FROM t",
    "SELECT a FROM t SELECT b FROM u",
    "SELECT a SELECT b FROM u",
    "SELECT SELECT FROM",
    "import os",
    "from x import y",
    "  import os",
    "\timport os",
    "x\nimport os",
    "x\n\n  from a import b",
    "x import os",
    "x  import os",
    "x from y",
    "reimport os",
    "importos",
    "import",
    "import ",
    "import \n",
    "import !",
    "import é",
    "IMPORT os",
    "From os",
    "\nimport os",
    "\n\n\nimport os",
    "x from\nimport y",
    "x import\nimport y",
    "x\rimport y",
    "x import y",
    "x\u0085import y",
    "x\x0bimport y",
    "x\x0cimport y",
    "x\x1cimport y",
    "x\xa0import y",
    "x import y",
    "\xa0import y",
    "x \n import y",
    "x \r\n import y",
    "import y",
    "from\nx",
    "x from\nx",
    "import import",
    "x import import",
    "İmport os",
    "ımport os",
    "x\nİmport os",
    "def f(x):",
    "DEF f (x)",
    "def f",
    "xdef f(x)",
    "function f(x)",
    "FUNCTION f(x)",
    "a ``` b",
    "``",
    "",
    " ",
    "\n",
    "plain prose with no code at all",
]


@pytest.mark.parametrize("text", _EDGE_CASES)
def test_edge_cases_match_the_old_patterns(text):
    assert _contains_code(text) is _oracle(text)


def test_each_old_pattern_agrees_individually_on_the_edge_cases():
    """The aggregate verdict could hide two compensating errors, so also check
    the two rewritten patterns alone."""
    from src.session_analysis import deterministic as mod

    for text in _EDGE_CASES:
        assert mod._has_select_from(text) is bool(_ORACLE_SELECT.search(text)), text
        assert mod._has_line_leading_import(text) is bool(_ORACLE_IMPORT.search(text)), text


_ALPHABET = [
    "SELECT",
    "select",
    "SeLeCt",
    "SELECT",
    "FROM",
    "from",
    "FrOm",
    "FROM",
    "import",
    "IMPORT",
    "def",
    "function",
    "x",
    "a",
    "_",
    "1",
    "(",
    ")",
    "`",
    "é",
    "ſ",
    "K",
    "İ",
    "ı",
    " ",
    " ",
    "\n",
    "\n",
    "\r",
    "\t",
    " ",
    "\xa0",
    "\x0b",
    "\x1c",
    " ",
    "\u0085",
    ",",
    "!",
]

_SEED = 3043
_CASES = 8000


def _random_text(rng: random.Random) -> str:
    return "".join(rng.choice(_ALPHABET) for _ in range(rng.randint(0, 20)))


def test_seeded_fuzz_agrees_with_the_old_patterns():
    from src.session_analysis import deterministic as mod

    rng = random.Random(_SEED)
    positives = {"select": 0, "import": 0}
    for _ in range(_CASES):
        text = _random_text(rng)
        want_select = bool(_ORACLE_SELECT.search(text))
        want_import = bool(_ORACLE_IMPORT.search(text))
        assert mod._has_select_from(text) is want_select, repr(text)
        assert mod._has_line_leading_import(text) is want_import, repr(text)
        assert _contains_code(text) is _oracle(text), repr(text)
        positives["select"] += want_select
        positives["import"] += want_import
    assert positives["select"] > 100
    assert positives["import"] > 100
    assert _CASES - positives["select"] > 100
    assert _CASES - positives["import"] > 100
