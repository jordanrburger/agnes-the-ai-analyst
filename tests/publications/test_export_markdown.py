"""Tests for src.publications.export_markdown: single-version Markdown export
and the HTML->Markdown conversion it falls back to.

Ported from KBC Artifact Hub v0.20 (padak/kbc_ai_artifact)
tests/test_export.py -- the ``head_source``/``markdown_of_html``/``slugify``
subset only (vault-export tests are Hub-specific storage plumbing and are out
of scope for Task 4; ``head_source`` is also rewritten to keyword args
against a bare ``(title, html, markdown_source)`` triple, since this port has
no ``Envelope`` record to read them off of).
"""

import pytest

from src.publications.export_markdown import head_source, markdown_of_html, slugify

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
    """An HTML publication published with markdown_source exports that verbatim."""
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
    monkeypatch.setattr("src.publications.export_markdown._converter", _boom, raising=True)
    filename, content_type, body, kind = head_source(title="Raw HTML doc", html=V3_HTML, markdown_source=None)
    assert filename == "raw-html-doc.html"
    assert content_type == "text/html; charset=utf-8"
    assert body == V3_HTML
    assert kind == "none"


def test_head_source_falls_back_to_a_fallback_for_empty_title():
    filename, _, _, _ = head_source(title="", html="", markdown_source=V2_MD)
    assert filename == f"{slugify('', 'publication')}.md"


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
    monkeypatch.setattr("src.publications.export_markdown._converter", _boom, raising=True)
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
        ("", "", "publication"),
        ("---", "", "publication"),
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
