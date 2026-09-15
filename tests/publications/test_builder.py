"""Tests for src.publications.builder: HTML/Markdown document building.

Ported from KBC Artifact Hub v0.20 (padak/kbc_ai_artifact) tests/test_builder.py
-- only the ``TestBuildFromHtml`` / ``TestBuildFromMarkdown`` classes (the
Hub's ``build_from_git`` and its git/CDN-pinning machinery are out of scope
for Publications, see docs/superpowers/plans/2026-09-15-publications.md
Task 4). The CDN-pinning assertions are replaced by a local-static-only
check: the Markdown page template must never reach a CDN.
"""

from src.publications.builder import DEFAULT_TITLE, build_from_html, build_from_markdown

# --------------------------------------------------------------------------
# build_from_html
# --------------------------------------------------------------------------


class TestBuildFromHtml:
    def test_title_tag_wins_over_h1(self):
        html = "<html><head><title>From Title</title></head><body><h1>From H1</h1></body></html>"
        result = build_from_html(html)
        assert result.title == "From Title"
        assert result.source_type == "html"
        assert result.html == html

    def test_h1_used_when_no_title_tag(self):
        html = "<body><h1>From H1</h1></body>"
        result = build_from_html(html)
        assert result.title == "From H1"

    def test_explicit_title_wins_over_everything(self):
        html = "<html><head><title>From Title</title></head><body><h1>From H1</h1></body></html>"
        result = build_from_html(html, title="Explicit Title")
        assert result.title == "Explicit Title"

    def test_fallback_default_title(self):
        html = "<body><p>no headings here</p></body>"
        result = build_from_html(html)
        assert result.title == DEFAULT_TITLE


# --------------------------------------------------------------------------
# build_from_markdown
# --------------------------------------------------------------------------


class TestBuildFromMarkdown:
    def test_table_renders(self):
        md = "| a | b |\n| --- | --- |\n| 1 | 2 |\n"
        result = build_from_markdown(md)
        assert "<table>" in result.html
        assert "<th>a</th>" in result.html
        assert "<td>1</td>" in result.html

    def test_mermaid_fence_becomes_pre_mermaid(self):
        md = "```mermaid\ngraph TD;\nA-->B;\n```\n"
        result = build_from_markdown(md)
        assert '<pre class="mermaid">' in result.html
        assert "graph TD" in result.html

    def test_python_fence_gets_language_class(self):
        md = "```python\nprint('hi')\n```\n"
        result = build_from_markdown(md)
        assert "language-python" in result.html

    def test_front_matter_title(self):
        md = '---\ntitle: "From Front Matter"\n---\n\n# A Heading\n'
        result = build_from_markdown(md)
        assert result.title == "From Front Matter"

    def test_h1_title_fallback_when_no_front_matter(self):
        md = "# My Heading\n\nSome body text.\n"
        result = build_from_markdown(md)
        assert result.title == "My Heading"

    def test_fallback_default_title(self):
        md = "Just a paragraph, no heading at all.\n"
        result = build_from_markdown(md)
        assert result.title == DEFAULT_TITLE

    def test_full_page_with_dark_mode_media_query(self):
        md = "# Title\n\nBody text.\n"
        result = build_from_markdown(md)
        lowered = result.html.lower()
        assert "<!doctype html" in lowered
        assert "<html" in lowered
        assert "prefers-color-scheme: dark" in result.html
        assert result.source_type == "markdown"

    def test_raw_html_in_markdown_is_preserved_by_design(self):
        # html:True is intentional; the sandbox iframe is the boundary, so raw
        # HTML must pass through here rather than being stripped/escaped.
        md = 'Before\n\n<div class="marker">raw</div>\n\nAfter\n'
        page = build_from_markdown(md).html
        assert '<div class="marker">raw</div>' in page


# --------------------------------------------------------------------------
# Local-static-only page template (no CDN, ever — spec Task 4)
# --------------------------------------------------------------------------


def test_markdown_page_references_only_local_static():
    doc = build_from_markdown("# Hi\n\n```mermaid\ngraph TD; a-->b\n```")
    assert "cdn.jsdelivr.net" not in doc.html and "/_static/mermaid.min.js" in doc.html
    assert "/_static/highlight.min.js" in doc.html and '<pre class="mermaid">' in doc.html


def test_markdown_page_honours_a_custom_static_base():
    doc = build_from_markdown("# Hi", static_base="/pub/_static")
    assert "/pub/_static/highlight.min.js" in doc.html
    assert "/pub/_static/highlight.min.css" in doc.html
    assert "/pub/_static/mermaid.min.js" in doc.html
    assert "cdn.jsdelivr.net" not in doc.html


def test_markdown_page_mermaid_is_umd_not_esm():
    doc = build_from_markdown("# Hi")
    # UMD global usage, never an ESM `import mermaid from ...` (that needs a
    # CDN-hosted .mjs module in the Hub's original template).
    assert "import mermaid" not in doc.html
    assert "mermaid.initialize({startOnLoad: true})" in doc.html
