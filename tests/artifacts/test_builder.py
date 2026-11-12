"""Tests for src.artifacts.builder: HTML/Markdown document building.

Ported from KBC Artifact Hub v0.20 (padak/kbc_ai_artifact) tests/test_builder.py
-- only the ``TestBuildFromHtml`` / ``TestBuildFromMarkdown`` classes (the
Hub's ``build_from_git`` and its git/CDN-pinning machinery are out of scope
for Artifacts, see docs/superpowers/plans/2026-09-15-publications.md
Task 4). The CDN-pinning assertions are replaced by a local-static-only
check: the Markdown page template must never reach a CDN.
"""

import random
import re
import time

import pytest

from src.artifacts.builder import (
    DEFAULT_TITLE,
    _strip_tags,
    _title_from_front_matter,
    _title_from_markdown,
    build_from_html,
    build_from_markdown,
)
from src.artifacts.slides import author_slide_count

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

    @pytest.mark.parametrize("width", ["10", "50", "100"])
    def test_image_width_after_an_image_becomes_a_percent_style(self, width):
        result = build_from_markdown(f"![a](x.png){{width={width}%}} tail\n", sized_images=True)
        assert f'style="width:{width}%"' in result.html
        assert "{width=" not in result.html

    @pytest.mark.parametrize("attr", ["{width=9%}", "{width=101%}", "{width=abc}", "{width=50px}", "{width=050%}"])
    def test_invalid_image_width_is_left_as_text(self, attr):
        result = build_from_markdown(f"![a](x.png){attr}\n", sized_images=True)
        assert "style=" not in result.html
        assert attr in result.html

    def test_image_attribute_cannot_inject_anything_else(self):
        result = build_from_markdown(
            '![a](x.png){width=50% style="x" .cls #id onerror=alert(1)}\n![b](y.png){width=50%}{.cls}\n',
            sized_images=True,
        )
        images = re.findall(r"<img[^>]*>", result.html)
        assert images == [
            '<img src="x.png" alt="a" />',
            '<img src="y.png" alt="b" style="width:50%" />',
        ]
        assert "{width=50% style=" in result.html
        assert "{.cls}" in result.html

    def test_width_attribute_outside_an_image_stays_text(self):
        result = build_from_markdown("Some text {width=50%} and [link](u){width=50%}\n", sized_images=True)
        assert "style=" not in result.html
        assert result.html.count("{width=50%}") == 2

    def test_escaped_width_after_an_image_stays_text_and_other_image_forms_are_sized(self):
        result = build_from_markdown(
            "![a](x.png)\\{width=40%}\n\n![b](y.png 't'){width=50%}\n\n![c [d] e](<z w.png>){width=60%}\n",
            sized_images=True,
        )
        assert "{width=40%}" in result.html
        assert result.html.count('style="width:') == 2
        assert 'style="width:50%"' in result.html
        assert 'style="width:60%"' in result.html

    def test_image_width_stays_literal_text_while_the_switch_is_off(self):
        result = build_from_markdown("![a](x.png){width=50%}\n")
        assert "style=" not in result.html
        assert "{width=50%}" in result.html

    def test_embed_suffix_marks_inline_titled_and_reference_links_and_is_removed(self):
        result = build_from_markdown(
            "[Demo](https://youtu.be/dQw4w9WgXcQ){embed} tail\n\n"
            '[Titled](https://youtu.be/dQw4w9WgXcQ "x"){embed}\n\n'
            "[Ref][r]{embed}\n\n[r]: https://vimeo.com/76979871\n"
        )
        assert '<a href="https://youtu.be/dQw4w9WgXcQ" data-agnes-embed="">Demo</a> tail' in result.html
        assert '<a href="https://youtu.be/dQw4w9WgXcQ" title="x" data-agnes-embed="">Titled</a>' in result.html
        assert '<a href="https://vimeo.com/76979871" data-agnes-embed="">Ref</a>' in result.html
        assert "{embed}" not in result.html

    @pytest.mark.parametrize(
        "source",
        [
            "[t](https://youtu.be/dQw4w9WgXcQ)\\{embed}",
            "[t](https://youtu.be/dQw4w9WgXcQ)&#123;embed}",
            "<https://youtu.be/dQw4w9WgXcQ>{embed}",
            "![a](x.png){embed}",
            "plain {embed}",
            "`[t](https://youtu.be/dQw4w9WgXcQ){embed}`",
            "[t](https://youtu.be/dQw4w9WgXcQ) {embed}",
        ],
    )
    def test_embed_suffix_stays_literal_text_where_it_does_not_follow_a_link(self, source):
        result = build_from_markdown(source + "\n")
        assert "data-agnes-embed" not in result.html
        assert "{embed}" in result.html

    def test_embed_suffix_on_page_and_media_links_is_removed_without_a_marker(self):
        from src.artifacts.builder import _render_fragment

        media = "agnes-asset:" + "a" * 64
        other = "agnes-asset:" + "b" * 64
        html, _ = _render_fragment(
            f"[P](agnes-page:home){{embed}} [M]({media}){{embed}} [F]({other}){{embed}} [X](mailto:a@b.test){{embed}}\n",
            page_links="n0nce",
            media=lambda hashes: {found: "video" for found in hashes if found == "a" * 64},
        )
        assert "agnes-media-player" in html
        assert f'href="{other}"' in html
        assert "data-agnes-embed" not in html
        assert "{embed}" not in html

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


# --------------------------------------------------------------------------
# Title extraction is linear (ReDoS hardening)
# --------------------------------------------------------------------------
#
# `_TITLE_TAG_RE`/`_H1_TAG_RE` (`<tag[^>]*>(.*?)</tag>`, DOTALL), `_TAG_RE`
# (`<[^>]+>`) and `_MD_H1_RE`'s tail (`(.+?)[ \t]*#*[ \t]*$`) all went
# unbounded on ordinary author content -- a title tag an author never closed,
# or a run of whitespace inside one. `ArtifactsService._build` derives the
# title from `html`/`markdown` BEFORE the 30 MiB size cap is checked, and
# every publish path (POST /api/artifacts, MCP `artifact_create`, chat
# publish, collection-file publish) goes through it. `re` holds the GIL for
# the whole match, so a worker thread does not help.

_N = 100_000


class TestTitleExtractionIsLinear:
    def test_title_tag_never_closed_stays_linear(self):
        started = time.monotonic()
        result = build_from_html("<title" * _N)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result.title == DEFAULT_TITLE

    def test_h1_tag_never_closed_stays_linear(self):
        started = time.monotonic()
        result = build_from_html("<h1" * _N)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result.title == DEFAULT_TITLE

    def test_strip_tags_survives_an_unclosed_run_of_open_brackets(self):
        hostile = "<a" * (2 * _N)
        started = time.monotonic()
        result = _strip_tags(hostile)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == hostile

    def test_front_matter_title_with_a_long_run_of_spaces_stays_linear(self):
        md = "---\ntitle: a" + " " * _N + "b\n---\n"
        started = time.monotonic()
        result = _title_from_front_matter(md)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == "a b"

    def test_markdown_h1_with_a_long_run_of_spaces_stays_linear(self):
        md = "# a" + " " * _N + "b"
        started = time.monotonic()
        result = _title_from_markdown(md)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == "a b"

    def test_markdown_h1_with_spaces_then_hashes_then_more_text_stays_linear(self):
        # A trailing "z" that the [ \t]*#*[ \t]* tail can never absorb forces
        # the lazy body to try every length before finally growing to cover
        # the whole line -- exercising both the lazy body AND the trailing
        # decoration's backtracking at once (a bare spaces+hashes run with
        # nothing after it is NOT hostile: the tail absorbs it on the first,
        # shortest try).
        md = "# a" + " " * _N + "#" * _N + "z"
        started = time.monotonic()
        result = _title_from_markdown(md)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        # The whole run of spaces collapses to one (_clean splits on whitespace);
        # the hashes and trailing "z" are not whitespace, so they stay attached.
        assert result == "a " + "#" * _N + "z"


# --------------------------------------------------------------------------
# The replacement reads every title exactly as the old regex did
# --------------------------------------------------------------------------

_OLD_TITLE_TAG_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_OLD_H1_TAG_RE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.IGNORECASE | re.DOTALL)
_OLD_TAG_RE = re.compile(r"<[^>]+>")
_OLD_FRONT_MATTER_TITLE_RE = re.compile(r"^[ \t]*title[ \t]*:[ \t]*(.+?)[ \t]*$", re.IGNORECASE | re.MULTILINE)
_OLD_MD_H1_RE = re.compile(r"^[ \t]{0,3}#[ \t]+(.+?)[ \t]*#*[ \t]*$", re.MULTILINE)


def _old_clean(value):
    if value is None:
        return None
    collapsed = " ".join(value.split())
    return collapsed or None


def _old_strip_tags(value):
    import html as html_lib

    return html_lib.unescape(_OLD_TAG_RE.sub("", value))


def _old_title_from_html(html):
    import html as html_lib

    match = _OLD_TITLE_TAG_RE.search(html)
    if match:
        found = _old_clean(html_lib.unescape(match.group(1)))
        if found:
            return found
    match = _OLD_H1_TAG_RE.search(html)
    if match:
        return _old_clean(_old_strip_tags(match.group(1)))
    return None


def _old_title_from_front_matter(md_text):
    from src.artifacts.builder import _front_matter_block  # unchanged by this fix

    block = _front_matter_block(md_text)
    if block is None:
        return None
    match = _OLD_FRONT_MATTER_TITLE_RE.search(block)
    if not match:
        return None
    raw = match.group(1).strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        raw = raw[1:-1]
    return _old_clean(raw)


def _old_title_from_markdown(md_text):
    from src.artifacts.builder import _FRONT_MATTER_RE, _front_matter_block  # unchanged by this fix

    front_matter = _old_title_from_front_matter(md_text)
    if front_matter:
        return front_matter
    body = md_text
    block = _front_matter_block(md_text)
    if block is not None:
        match = _FRONT_MATTER_RE.match(md_text)
        body = md_text[match.end() :]
    match = _OLD_MD_H1_RE.search(body)
    if match:
        return _old_clean(_old_strip_tags(match.group(1)))
    return None


_TITLE_EDGE_CASES = [
    "",
    "<title></title>",
    "<title>x</title>",
    "<title>  x  </title>",
    "<title>x</TITLE>",
    "<TITLE>x</title>",
    "<title >x</title>",
    "<title attr='a'>x</title>",
    "<title",
    "<title>",
    "<title>x",
    "</title>",
    "<titlefoo>x</title>",
    "<title>x</titlefoo></title>",
    "<title>a & b</title>",
    "<title>a &amp; b</title>",
    "<title>\n  multi\n  line \n</title>",
    "<h1>y</h1>",
    "<title></title><h1>y</h1>",
    "<title>   </title><h1>y</h1>",
    "<h1></h1>",
    "<h1>x</h1>",
    "<h1 class='a'>x</h1>",
    "<h1>x<b>bold</b></h1>",
    "<h1>x</h1><h1>z</h1>",
    "<h1",
    "<h1>",
    "no tags at all",
    "<TİTLE>x</TİTLE>",  # re.IGNORECASE reads İ/ı as i; str.casefold does not
    "<tıtle>x</tıtle>",
    "<Title>x</Title>",
    "<title><h1>x</h1></title>",
    "<>x</>",
    "< title>x</title>",
    "<title>x</title >",
    "<title>x</ title>",
]


_TAG_NAMES = ["title", "TITLE", "Title", "tıtle", "tİtle", "h1", "H1", "h2"]
_TAG_CONTENT = ["a", "b", "  ", "&amp;", "<b>", "</b>", "<h1>", "İ", "ſ", ""]


def _html_candidate(rng: random.Random) -> str:
    """Mostly-well-formed `<tag ...>content</tag>` with the opener, closer or
    content occasionally dropped/corrupted, so most draws still contain a
    real tag for the comparison to exercise -- pure random soup rarely does."""
    tag = rng.choice(_TAG_NAMES)
    attrs = rng.choice(["", " ", " class='x'"])
    opener = f"<{tag}{attrs}>"
    if rng.random() < 0.1:
        opener = opener[:-1]  # drop the '>': unclosed opener
    content = "".join(rng.choice(_TAG_CONTENT) for _ in range(rng.randint(0, 4)))
    closer = f"</{tag}>"
    if rng.random() < 0.15:
        closer = ""  # never closed
    elif rng.random() < 0.1:
        closer = f"</{tag}"  # closer missing its '>' too (not a match either)
    padding = lambda: "".join(rng.choice(["<", ">", "x", " ", "\n"]) for _ in range(rng.randint(0, 3)))
    return padding() + opener + content + closer + padding()


class TestTitleFromHtmlMatchesTheOldRegex:
    """Removing the unbounded `(.*?)` bodies was a change of algorithm, not of
    behaviour, so the OLD pattern is the oracle: the edge cases above, plus
    10,000 mostly-well-formed documents (real tags, sometimes left unclosed
    or corrupted) and 4,000 pure-soup ones over the characters that matter
    (angle brackets, the tag names and their `IGNORECASE` look-alikes,
    entities, whitespace)."""

    def test_title_from_html_matches_the_old_regex(self):
        from src.artifacts import builder

        rng = random.Random(19022)
        structured = [_html_candidate(rng) for _ in range(10_000)]
        soup_alphabet = ["<", ">", "title", "h1", "/", " ", "\n", "a", "&amp;", "İ", "ı", "ſ"]
        soup = ["".join(rng.choice(soup_alphabet) for _ in range(rng.randint(0, 20))) for _ in range(4_000)]

        with_title = 0
        for html in _TITLE_EDGE_CASES + structured + soup:
            expected = _old_title_from_html(html)
            with_title += expected is not None
            assert builder._title_from_html(html) == expected, repr(html)
        assert with_title > 500, "the generator stopped producing titles; the comparison proves little"


_STRIP_TAGS_EDGE_CASES = [
    "",
    "<",
    ">",
    "<>",
    "<a>",
    "<a",
    "a>",
    "<a><b>",
    "<a>x</a>",
    "<a x='<'>y</a>",
    "text <b>bold</b> text",
    "<<a>>",
    "<a<b>c>",
    "&amp;",
    "a &amp; b",
    "<a>&amp;</a>",
    "no tags",
]


class TestStripTagsMatchesTheOldRegex:
    def test_strip_tags_matches_the_old_regex(self):
        rng = random.Random(19023)
        alphabet = ["<", ">", "a", "b", "&amp;", "&", ";", " ", "\n"]
        fuzz = ["".join(rng.choice(alphabet) for _ in range(rng.randint(0, 20))) for _ in range(10_000)]
        for value in _STRIP_TAGS_EDGE_CASES + fuzz:
            assert _strip_tags(value) == _old_strip_tags(value), repr(value)


_FRONT_MATTER_EDGE_CASES = [
    "",
    "---\n---\n",
    "---\ntitle: a\n---\n",
    "---\r\ntitle: a\r\n---\r\n",
    "---\nTITLE: a\n---\n",
    "---\ntitle:a\n---\n",
    "---\ntitle : a\n---\n",
    "---\ntitle:\n---\n",
    "---\ntitle: \n---\n",
    "---\ntitle:\t\n---\n",
    "---\ntitle:   \n---\n",
    "---\ntitle: 'a'\n---\n",
    '---\ntitle: "a"\n---\n',
    "---\ntitle: a b\n---\n",
    "---\ntitle: a  b  \n---\n",
    "---\nfoo: bar\ntitle: a\n---\n",
    "---\ntitle:\ntitle: a\n---\n",
    "---\n  title: a\n---\n",
    "---\n\ttitle: a\n---\n",
    "no front matter at all",
    "---\ntitle: a",
    "title: a\n---\n",
    "---\ntitle: tİtle\n---\n",
    "---\ntıtle: a\n---\n",
]


def _front_matter_line(rng: random.Random) -> str:
    """A mostly-well-formed `title: value` line, sometimes another key,
    corrupted spacing around the colon, or an empty value."""
    key = rng.choice(["title", "TITLE", "Title", "tıtle", "tİtle", "foo", "nottitle"])
    pad = lambda: rng.choice(["", " ", "  ", "\t"])
    value = rng.choice(["a", "a b", "a  b", "'a'", '"a"', "", " ", "tİtle", ""])
    return f"{pad()}{key}{pad()}:{pad()}{value}"


class TestFrontMatterTitleMatchesTheOldRegex:
    """The OLD `_FRONT_MATTER_TITLE_RE` is the oracle: the edge cases above,
    plus 10,000 mostly-well-formed front-matter blocks (a `title:`-shaped
    line among 0-3 others) and 4,000 pure-soup ones."""

    def test_title_from_front_matter_matches_the_old_regex(self):
        rng = random.Random(19024)
        structured = []
        for _ in range(10_000):
            lines = [_front_matter_line(rng) for _ in range(rng.randint(1, 4))]
            structured.append("---\n" + "\n".join(lines) + "\n---\n")
        soup_alphabet = ["title", ":", " ", "\t", "\n", "\r", "-", "a", "'", '"']
        soup = []
        for _ in range(4_000):
            body = "".join(rng.choice(soup_alphabet) for _ in range(rng.randint(0, 20)))
            soup.append(f"---\n{body}\n---\n")
        with_title = 0
        for md in _FRONT_MATTER_EDGE_CASES + structured + soup:
            expected = _old_title_from_front_matter(md)
            with_title += expected is not None
            assert _title_from_front_matter(md) == expected, repr(md)
        assert with_title > 500, "the generator stopped producing titles; the comparison proves little"


_MD_H1_EDGE_CASES = [
    "",
    "#",
    "# ",
    "#  ",
    "#a",
    "# a",
    "#\ta",
    "# a ",
    "# a #",
    "# a ##",
    "# a # b",
    "# a#",
    "# #",
    "# ##",
    "# ###",
    "#  a  #  ",
    "   # a",
    "    # a",  # 4 leading spaces: not a heading (max 3)
    "\t# a",
    "## a",
    "# a\n# b",
    "text\n# a",
    "# a\ntext",
    "---\ntitle: front\n---\n# a",
    "---\ntitle: front\n---\n",
    "# a\r\n",
    "#a#",
]


def _md_h1_line(rng: random.Random) -> str:
    """A mostly-well-formed `# heading` line: 0-4 leading spaces/tabs (only
    0-3 is valid), a run of 1-3 '#', the required gap, content, and
    sometimes trailing decoration (`#`, spaces) that must be stripped."""
    lead = rng.choice(["", " ", "  ", "   ", "    ", "\t"])
    hashes = rng.choice(["#", "##", "###"])
    gap = rng.choice(["", " ", "  ", "\t"])
    content = rng.choice(["a", "a b", "a  b", "a#", "a##", ""])
    trail = rng.choice(["", " ", "  ", "#", "##", " # ", "  ##  "])
    return f"{lead}{hashes}{gap}{content}{trail}"


class TestMarkdownH1MatchesTheOldRegex:
    """The OLD `_MD_H1_RE` is the oracle: the edge cases above, plus 10,000
    mostly-well-formed documents (1-3 `# heading`-shaped lines) and 4,000
    pure-soup ones over `#`, whitespace and front-matter markers."""

    def test_title_from_markdown_matches_the_old_regex(self):
        rng = random.Random(19025)
        structured = []
        for _ in range(10_000):
            lines = [_md_h1_line(rng) for _ in range(rng.randint(1, 3))]
            structured.append("\n".join(lines))
        soup_alphabet = ["#", " ", "\t", "\n", "\r", "-", "a", "b", "title", ":"]
        soup = ["".join(rng.choice(soup_alphabet) for _ in range(rng.randint(0, 20))) for _ in range(4_000)]
        with_title = 0
        for md in _MD_H1_EDGE_CASES + structured + soup:
            expected = _old_title_from_markdown(md)
            with_title += expected is not None
            assert _title_from_markdown(md) == expected, repr(md)
        assert with_title > 300, "the generator stopped producing titles; the comparison proves little"


SLIDES_FRONT_MATTER = "---\ntitle: Deck\nagnes:\n  mode: slides\n---\n"


def _pages(html: str) -> int:
    return author_slide_count(html) or 0


def test_slides_front_matter_wraps_each_part_between_top_level_breaks():
    md = SLIDES_FRONT_MATTER + "# One\n\nfirst\n\n---\n\n# Two\n\nsecond\n\n***\n\nthird\n"
    html = build_from_markdown(md, slides=True).html
    assert author_slide_count(html) == 3
    assert "title: Deck" not in html


def test_slides_ignore_breaks_inside_fences_raw_html_lists_and_quotes():
    md = (
        SLIDES_FRONT_MATTER
        + "intro\n\n```\n---\n```\n\n<div>\n---\n</div>\n\n- item\n\n  ---\n\n> quote\n>\n> ---\n\n---\n\nlast\n"
    )
    html = build_from_markdown(md, slides=True).html
    assert author_slide_count(html) == 2
    assert "<pre><code>---" in html


def test_slides_need_the_opt_in_key_and_the_flag():
    plain = "# A\n\n---\n\n# B\n"
    assert _pages(build_from_markdown(plain, slides=True).html) == 0
    assert _pages(build_from_markdown(SLIDES_FRONT_MATTER + plain).html) == 0
    other = "---\nagnes:\n  mode: document\nmode: slides\n---\n# A\n\n---\n\n# B\n"
    assert _pages(build_from_markdown(other, slides=True).html) == 0


def test_a_one_page_deck_is_not_counted_as_a_deck_by_the_slide_contract():
    html = build_from_markdown(SLIDES_FRONT_MATTER + "# Only\n", slides=True).html
    assert author_slide_count(html) is None


def test_slides_front_matter_accepts_flow_style_and_ignores_unrelated_mode_keys():
    flow = "---\nagnes: {mode: slides}\n---\n# A\n\n---\n\n# B\n"
    assert author_slide_count(build_from_markdown(flow, slides=True).html) == 2
    for text in (
        "---\nother:\n  mode: slides\n---\n# A\n\n---\n\n# B\n",
        "---\nagnes:\n  nested:\n    mode: slides\n---\n# A\n\n---\n\n# B\n",
        "---\n- agnes\n---\n# A\n",
    ):
        assert _pages(build_from_markdown(text, slides=True).html) == 0


def test_slides_front_matter_that_would_blow_the_yaml_parser_is_not_slides():
    deep = "[" * 5000 + "]" * 5000
    within_cap = "[" * 2000 + "]" * 2000
    for text in (
        f"---\nagnes: {deep}\n---\n# A\n",
        f"---\nagnes: {within_cap}\n---\n# A\n",
        "---\nagnes:\n  mode: slides\n  pad: " + "x" * 5000 + "\n---\n# A\n",
    ):
        built = build_from_markdown(text, slides=True)
        assert _pages(built.html) == 0


def test_slides_front_matter_with_anchors_aliases_or_merge_keys_is_not_slides():
    bomb = "a0: &a0 {x: 1}\n" + "".join(f"a{i}: &a{i} {{<<: *a{i - 1}, k{i}: *a{i - 1}}}\n" for i in range(1, 20))
    for extra in (bomb, "base: &b {mode: slides}\nagnes:\n  <<: *b\n"):
        text = f"---\nagnes:\n  mode: slides\n{extra}---\n# A\n\n---\n\n# B\n"
        assert _pages(build_from_markdown(text, slides=True).html) == 0
    plain = "---\nagnes: {mode: slides}\n---\n# A\n\n---\n\n# B\n"
    assert author_slide_count(build_from_markdown(plain, slides=True).html) == 2
