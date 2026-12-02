"""Tests for src.artifacts.export_markdown: single-version Markdown export
and the HTML->Markdown conversion it falls back to.

Ported from KBC Artifact Hub v0.20 (padak/kbc_ai_artifact)
tests/test_export.py -- the ``head_source``/``markdown_of_html``/``slugify``
subset only (vault-export tests are Hub-specific storage plumbing and are out
of scope for Task 4; ``head_source`` is also rewritten to keyword args
against a bare ``(title, html, markdown_source)`` triple, since this port has
no ``Envelope`` record to read them off of).
"""

import random
import re
import time

import pytest

from src.artifacts.export_markdown import _tidy, head_source, markdown_of_html, slugify

TITLE = "Příliš: žluťoučký kůň"
ROOT = "prilis-zlutoucky-kun"

V2_MD = "# Intro\n\nSecond draft of the plan, tightened.\n\n- one\n- two\n"
V3_HTML = "<!doctype html><html><body><h1>Proposal</h1></body></html>"


# --------------------------------------------------------------- head_source


def test_head_source_markdown_branch_is_byte_identical_to_the_original():
    """The author's own Markdown is never touched -- not even re-wrapped."""
    filename, content_type, body, kind = head_source(title=TITLE, html="", markdown_source=V2_MD)
    assert filename == f"{ROOT}.md"
    assert content_type == "text/markdown; charset=utf-8"
    assert body == V2_MD
    assert kind == "original"


def test_head_source_of_supplied_markdown_source_is_original_too():
    """An HTML artifact published with markdown_source exports that verbatim."""
    filename, content_type, body, kind = head_source(title="Raw HTML doc", html=V3_HTML, markdown_source=V2_MD)
    assert filename == "raw-html-doc.md"
    assert content_type == "text/markdown; charset=utf-8"
    assert body == V2_MD
    assert kind == "original"


def test_head_source_html_branch_converts_to_markdown():
    filename, content_type, body, kind = head_source(title="Raw HTML doc", html=V3_HTML, markdown_source=None)
    assert filename == "raw-html-doc.md"
    assert content_type == "text/markdown; charset=utf-8"
    assert body == "# Proposal\n"
    assert kind == "converted"


def test_head_source_falls_back_to_html_when_conversion_fails(monkeypatch):
    """A converter failure degrades to the old behaviour, it never raises."""
    monkeypatch.setattr("src.artifacts.export_markdown._converter", _boom, raising=True)
    filename, content_type, body, kind = head_source(title="Raw HTML doc", html=V3_HTML, markdown_source=None)
    assert filename == "raw-html-doc.html"
    assert content_type == "text/html; charset=utf-8"
    assert body == V3_HTML
    assert kind == "none"


def test_head_source_falls_back_to_a_fallback_for_empty_title():
    filename, _, _, _ = head_source(title="", html="", markdown_source=V2_MD)
    assert filename == f"{slugify('', 'artifact')}.md"


# ------------------------------------------------------- markdown_of_html


def _boom(*args, **kwargs):
    raise RuntimeError("converter exploded")


RICH_HTML = """<!doctype html>
<html lang="en">
<head>
<title>Q3 review</title>
<style>body { color: #ff0000; font-family: "Secret Sans"; }</style>
<script>window.TRACKING_TOKEN = "leaky-value";</script>
</head>
<body>
<h1 id="q3-review">Q3 review</h1>
<p>See the <a href="https://example.com/runbook">runbook</a>.</p>
<h2>Numbers</h2>
<table>
<thead><tr><th>Metric</th><th>Q2</th><th>Q3</th></tr></thead>
<tbody>
<tr><td>Runs</td><td>120</td><td>184</td></tr>
<tr><td>Failures</td><td>9</td><td>3</td></tr>
</tbody>
</table>
<h2>Pipeline</h2>
<pre class="mermaid">flowchart LR
  A[Extract] --&gt; B[Load]</pre>
<pre><code class="language-python">settings = Settings(max_retries=3)
</code></pre>
<ul><li>first<ul><li>nested</li></ul></li><li>second</li></ul>
<canvas id="chart" aria-label="Revenue by quarter"></canvas>
<svg viewBox="0 0 4 4"><title>Architecture sketch</title><circle r="1"/></svg>
<img src="data:image/png;base64,AAAA" alt="Inlined logo">
</body>
</html>
"""


@pytest.fixture(scope="module")
def rich() -> str:
    converted = markdown_of_html(RICH_HTML)
    assert converted is not None
    return converted


def test_conversion_keeps_headings_links_and_nested_lists(rich):
    assert "# Q3 review" in rich
    assert "## Numbers" in rich
    assert "[runbook](https://example.com/runbook)" in rich
    assert "- first\n  - nested\n- second" in rich


def test_conversion_produces_a_gfm_pipe_table(rich):
    assert "| Metric | Q2 | Q3 |" in rich
    assert "| --- | --- | --- |" in rich
    assert "| Runs | 120 | 184 |" in rich


def test_conversion_restores_mermaid_and_language_fences(rich):
    assert "```mermaid\nflowchart LR\n  A[Extract] --> B[Load]\n```" in rich
    assert "```python\nsettings = Settings(max_retries=3)\n```" in rich


def test_conversion_never_leaks_script_or_style_content(rich):
    assert "leaky-value" not in rich
    assert "TRACKING_TOKEN" not in rich
    assert "Secret Sans" not in rich
    assert "#ff0000" not in rich


def test_conversion_degrades_canvas_svg_and_inlined_images_to_placeholders(rich):
    assert "_[chart: Revenue by quarter — not exportable to Markdown]_" in rich
    assert "_[image: Architecture sketch — not exportable to Markdown]_" in rich
    assert "_[image: Inlined logo — not exportable to Markdown]_" in rich
    # The base64 blob itself must never land in the Markdown.
    assert "base64" not in rich
    assert "<svg" not in rich and "<canvas" not in rich


def test_conversion_collapses_blank_line_runs(rich):
    assert "\n\n\n" not in rich
    assert rich.endswith("\n") and not rich.endswith("\n\n")
    assert not any(line != line.rstrip() for line in rich.splitlines())


def test_conversion_is_deterministic():
    assert markdown_of_html(RICH_HTML) == markdown_of_html(RICH_HTML)


def test_conversion_uses_the_document_title_when_the_body_has_no_h1():
    converted = markdown_of_html("<html><head><title>Notes</title></head><body><p>Hi</p></body></html>")
    assert converted == "# Notes\n\nHi\n"


def test_conversion_of_nothing_is_none():
    assert markdown_of_html("") is None
    assert markdown_of_html("   ") is None
    assert markdown_of_html("<html><body></body></html>") is None


def test_conversion_failure_is_swallowed_and_logged(monkeypatch, caplog):
    monkeypatch.setattr("src.artifacts.export_markdown._converter", _boom, raising=True)
    with caplog.at_level("ERROR"):
        assert markdown_of_html(RICH_HTML) is None
    assert "conversion failed" in caplog.text


# ------------------------------------------------------------------- slugify


@pytest.mark.parametrize(
    "text,fallback,expected",
    [
        ("Příliš: žluťoučký kůň", "", "prilis-zlutoucky-kun"),
        ("  Hello,   World!  ", "", "hello-world"),
        ("", "AbC123xyz", "abc123xyz"),
        ("", "", "artifact"),
        ("---", "", "artifact"),
        ("日本語だけ", "Fall_Back", "fall-back"),
        ("a" * 100, "", "a" * 60),
        ("Ünïcödé — dash", "", "unicode-dash"),
    ],
)
def test_slugify_edge_cases(text, fallback, expected):
    assert slugify(text, fallback) == expected


def test_slugify_never_ends_with_a_dash_after_capping():
    slug = slugify("x" * 59 + " tail")
    assert not slug.endswith("-")
    assert len(slug) <= 60


# --------------------------------------------------------------------------
# _tidy is linear (ReDoS hardening)
# --------------------------------------------------------------------------
#
# `_TRAILING_WS_RE` (`[ \t]+\n`) goes quadratic on a long run of trailing
# spaces/tabs not immediately followed by a newline: `.sub()` tries matching
# starting at EVERY position within the run (each one greedily consuming to
# the run's end, then backtracking looking for the "\n" that never comes at
# that offset either), so a single N-character run costs O(N^2). markdownify
# converts an author's WHOLE HTML document (up to 30 MiB) on every export
# with no ``markdown_source``, reachable anonymously on a public artifact
# (GET /p/{share_id}/export/markdown, rate-limited to 20/hour/artifact but
# not by size).

_N = 100_000


class TestTidyIsLinear:
    def test_a_long_trailing_run_with_no_newline_at_all_stays_linear(self):
        hostile = "x" + " " * _N + "y"
        started = time.monotonic()
        result = _tidy(hostile)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == hostile + "\n"

    def test_a_long_trailing_run_before_prose_that_follows_a_real_newline_stays_linear(self):
        # Real newlines elsewhere in the document (the common case) plus one
        # long run that is not immediately followed by one.
        hostile = "line1\n" + "x" + " " * _N + "y" + "\nline3\n"
        started = time.monotonic()
        result = _tidy(hostile)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == hostile

    def test_many_separate_bounded_runs_are_correctly_left_untouched(self):
        # Not independently hostile in the old pattern either (splitting one
        # long run into many bounded ones only reduces its cost, it does not
        # compound), but a correctness check worth keeping: many runs whose
        # trailing spaces are followed by "b", not a newline, so nothing
        # should be stripped anywhere.
        unit = "a" + " " * 200 + "b\n"
        hostile = unit * (_N // 200)
        started = time.monotonic()
        result = _tidy(hostile)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == hostile


# --------------------------------------------------------------------------
# The replacement tidies every document exactly as the old regex did
# --------------------------------------------------------------------------

_OLD_BLANK_RUN_RE = re.compile(r"\n{3,}")
_OLD_TRAILING_WS_RE = re.compile(r"[ \t]+\n")


def _old_tidy(markdown: str) -> str:
    text = markdown.replace("\r\n", "\n").replace("\r", "\n")
    text = _OLD_TRAILING_WS_RE.sub("\n", text)
    text = _OLD_BLANK_RUN_RE.sub("\n\n", text)
    text = text.strip("\n")
    return text + "\n" if text else ""


_TIDY_EDGE_CASES = [
    "",
    "\n",
    "\n\n",
    "\n\n\n",
    "a",
    "a\n",
    "a ",
    "a \n",
    "a\t\n",
    "a  \t \n",
    "a\nb",
    "a \nb",
    "a\nb ",
    "a \n\n\nb",
    "a\r\nb",
    "a\rb",
    "a \r\n",
    "a\t\r\n",
    " \n",
    "\t\n",
    "  \n  \n",
    "a\n\n\n\n\nb",
    "a   b\n",
    "a\tb\n",
    "a\x0b\nb",  # vertical tab: whitespace per str.isspace(), but not in [ \t]
    "a\x0c\nb",  # form feed: same
    "a\xa0\nb",  # non-breaking space: same
    "a \nb",  # line separator: same
    "a\x0b\x0c\xa0\n",
]


class TestTidyMatchesTheOldRegex:
    """Replacing `[ \\t]+\\n` with a per-line `str.rstrip` was a change of
    algorithm, not of behaviour, so the OLD pattern is the oracle: the edge
    cases above, plus 10,000 mostly-well-formed multi-line documents (some
    lines with trailing whitespace, some without, mixed line endings) and
    4,000 pure-soup ones."""

    def test_tidy_matches_the_old_regex(self):
        rng = random.Random(90441)
        structured = [_tidy_candidate(rng) for _ in range(10_000)]
        soup_alphabet = [" ", "\t", "\n", "\r", "a", "b", "\x0b", "\x0c", "\xa0", " "]
        soup = ["".join(rng.choice(soup_alphabet) for _ in range(rng.randint(0, 25))) for _ in range(4_000)]

        for markdown in _TIDY_EDGE_CASES + structured + soup:
            assert _tidy(markdown) == _old_tidy(markdown), repr(markdown)


def _tidy_candidate(rng: random.Random) -> str:
    """A handful of lines, each with optional trailing whitespace, joined by
    a mix of line endings, plus an occasional run of blank lines."""
    lines = []
    for _ in range(rng.randint(0, 5)):
        content = "".join(rng.choice(["a", "b", " "]) for _ in range(rng.randint(0, 5)))
        trailing = rng.choice(["", " ", "\t", "  \t ", "\x0b", "\xa0", " \x0c\t"])
        lines.append(content + trailing)
    sep = rng.choice(["\n", "\r\n", "\r", "\n\n\n", "\n\n\n\n"])
    return sep.join(lines)


@pytest.mark.parametrize(
    ("html", "markdown"),
    [
        ("<h1>Users</h1><p># of users</p><p>12</p>", "# Users\n\n\\# of users\n\n12\n"),
        ("<ul><li># item</li></ul>", "- \\# item\n"),
        ("<p>a<br># b</p>", "a\n\\# b\n"),
        ("<p><code>first\n# second</code></p>", "`first\n# second`\n"),
        ("<pre><p># code</p></pre>", "```\n# code\n```\n"),
    ],
)
def test_a_leading_hash_in_text_is_escaped_and_code_is_left_alone(html, markdown):
    assert markdown_of_html(html) == markdown
