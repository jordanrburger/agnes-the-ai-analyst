r"""``static_scan`` strips Jinja-style ``{{...}}`` placeholders in linear time.

The stripper used to be one call, ``_TEMPLATE_RE.sub("", raw_line)``, with
``_TEMPLATE_RE = re.compile(r"\{\{[^}]*\}\}")`` — run on every LINE of every
non-skipped file in an uploaded bundle, up to ``_MAX_FILE_BYTES`` (256 KiB)
each. ``[^}]*`` alone has no internal ambiguity (it can only stop at the
first ``}``, deterministically), but ``.sub()`` retries the whole thing at
EVERY ``{{`` it finds — and a line dense with unclosed ``{{`` runs supplies
plenty of them, each retry costing up to the remaining line length: a real
256 KiB line built from repeated ``{{a`` measured at just over 7 seconds on
this repo's own hardware.
"""

from __future__ import annotations

import random
import re
import time

# ── linear time ──────────────────────────────────────────────────────────────

#: Real cap enforced by `static_scan.scan_dir` before a file ever reaches the
#: stripper (`_MAX_FILE_BYTES`). The hostile shape is not a single long run —
#: `[^}]*` alone has no backtracking ambiguity — but many separate `{{`
#: openers on one line, none ever closed, each triggering `.sub()`'s retry.
_FILE_CAP = 256 * 1024


class TestStripTemplatePlaceholdersIsLinear:
    """This runs per line, with no per-line size cap beyond the per-FILE one
    — a file can be a single 256 KiB line. ``re`` holds the GIL for the whole
    call, so a worker thread does not help."""

    def test_many_unclosed_openers_at_the_real_file_cap_stay_linear(self):
        from src.store_guardrails.static_scan import _strip_template_placeholders

        hostile = ("{{a" * (_FILE_CAP // 3))[:_FILE_CAP]

        started = time.monotonic()
        out = _strip_template_placeholders(hostile)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert out == hostile, "nothing should be stripped — none of the openers ever close"

    def test_a_single_huge_unclosed_run_stays_linear(self):
        from src.store_guardrails.static_scan import _strip_template_placeholders

        hostile = "{{" + "a" * _FILE_CAP

        started = time.monotonic()
        out = _strip_template_placeholders(hostile)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert out == hostile

    def test_many_real_placeholders_still_strip_correctly_and_fast(self):
        from src.store_guardrails.static_scan import _strip_template_placeholders

        repeats = _FILE_CAP // 6
        line = "{{a}} " * repeats

        started = time.monotonic()
        out = _strip_template_placeholders(line)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert out == " " * repeats, "only the separating spaces should survive"


# ── the replacement reads a line exactly as the regex did ───────────────────

_OLD_TEMPLATE_RE = re.compile(r"\{\{[^}]*\}\}")


def _old_strip_template_placeholders(line: str) -> str:
    """Kept HERE, as the oracle the replacement is compared with — never
    imported from the module under test."""
    return _OLD_TEMPLATE_RE.sub("", line)


_STRIP_EDGE_CASES = [
    "",
    "{",
    "{{",
    "{{}}",
    "{{x}}",
    "{{x}yz}}",
    "{{{x}}",
    "{{{{x}}",
    "{{x}}{{y}}",
    "a{{b}}c{{d}}e",
    "{{a}{{b}}",
    "{{a}}{{",
    "text no braces",
    "}}{{",
    "{{" + "a" * 50 + "}}",
    "{{" + "a" * 50 + "}yz}}",
    "{{}}{{}}{{}}",
    "x{{}}y{{}}z",
]


class TestStripTemplatePlaceholdersReadsExactlyAsTheRegexDid:
    """Replacing the regex was a change of algorithm, not of behaviour, so the
    OLD pattern is the oracle: the edge cases above plus seeded random lines
    over the characters that matter — ``{``, ``}``, a letter and a space."""

    def test_strip_agrees_with_the_regex(self):
        from src.store_guardrails.static_scan import _strip_template_placeholders

        rng = random.Random(20260929)
        alphabet = ["{", "}", "a", " ", "\t"]
        fuzz = ["".join(rng.choice(alphabet) for _ in range(rng.randint(0, 40))) for _ in range(20_000)]

        changed = 0
        for case in _STRIP_EDGE_CASES + fuzz:
            expected = _old_strip_template_placeholders(case)
            changed += expected != case
            assert _strip_template_placeholders(case) == expected, repr(case)
        assert changed > 500, "the generator stopped producing real strips; the comparison proves little"


class TestScanDirStillStripsBeforeMatching:
    """The stripped line, not the raw one, is what every ``_RULES`` pattern
    sees — pinned at the source level so a refactor of ``scan_dir`` cannot
    silently go back to scanning raw lines and re-flagging
    ``{{ASANA_PROJECT}}``-shaped config as a finding."""

    def test_scan_dir_calls_the_replacement_stripper(self):
        import inspect

        from src.store_guardrails import static_scan

        src = inspect.getsource(static_scan.scan_dir)
        assert "_strip_template_placeholders(" in src
        assert "_TEMPLATE_RE" not in src


class TestStripTemplatePlaceholdersDoesNotAddPerCharacterMemory:
    """An earlier draft (same finding as the sibling fix in
    content_check.py) precomputed one lookup-array entry per character — an
    EXTRA O(n) allocation on top of the O(n) the output string itself
    already needs. The replacement adds none: the total stays close to what
    building the output alone costs, not roughly double it."""

    def test_a_huge_brace_free_line_does_not_double_the_expected_allocation(self):
        import tracemalloc

        from src.store_guardrails.static_scan import _strip_template_placeholders

        hostile = "{{" + "a" * 5_000_000  # 5 MB, no closing brace anywhere

        tracemalloc.start()
        try:
            out = _strip_template_placeholders(hostile)
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        assert out == hostile  # nothing to strip — unclosed opener
        # A per-character array (8 bytes/entry) would add ~40 MB on top of
        # the ~5 MB the unchanged-output copy alone costs. Bounding well
        # under that catches the array coming back without pinning an exact
        # byte count to Python's own string/list bookkeeping.
        assert peak < 20_000_000, f"peak extra memory was {peak} bytes — looks like a per-character array is back"


def test_findings_never_carry_the_secret(tmp_path):
    from src.store_guardrails.static_scan import scan_dir

    aws = "AKIA" + "IOSFODNN7EXAMPLE"
    tokens = [
        aws,
        "ASIA" + "IOSFODNN7EXAMPLE",
        "ghp_" + "Zq7" * 12,
        "ghs_" + "Rt5" * 12,
        "github_pat_" + "1A" * 11 + "_" + "b" * 59,
        "sk-" + "Ab1" * 12,
        "xoxb-" + "Qw2" * 5,
    ]
    lines = [f'KEY = "{token}"' for token in tokens]
    lines += [f'KEY = "x{tokens[1]}"', f'KEY = "9{tokens[3]}"', f'eval(x) or "{aws}"', "AKIA{{x}}IOSFODNN7EXAMPLE"]
    (tmp_path / "creds.py").write_text("\n".join(lines) + "\n")

    findings = scan_dir(tmp_path)["findings"]

    assert {(f["line"], f["category"]) for f in findings} >= {(n, "secret_leak") for n in range(1, len(lines) + 1)}
    dumped = repr(findings)
    for token in tokens:
        assert token not in dumped
        assert token[4:] not in dumped
    assert all("<secret>" in f["snippet"] for f in findings)
