"""Publication builder.

Turns publish inputs (raw HTML or Markdown) into one final, self-contained
HTML document.

Two entry points mirror the two publish input shapes Publications supports
(the Hub's third, ``build_from_git``, is Keboola-specific storage/clone
plumbing and is out of scope here — see the plan's Task 4):

* :func:`build_from_html` -- pass-through, only the title is derived.
* :func:`build_from_markdown` -- markdown-it-py rendering wrapped in
  :data:`PAGE_TEMPLATE` (tables, task lists, anchors, mermaid, highlight.js).

Every failure that is the caller's fault raises :class:`BuildError`; its
message is user-facing and is mapped to HTTP 422 by the API layer.

Security note on rendered Markdown/HTML: the Markdown renderer intentionally
keeps ``html: True`` so authors can embed rich raw HTML (and thus
``<script>``) in "markdown" publications, and HTML publications are served
verbatim. This is *by design* for rich content; the security boundary that
stops publication script from touching the hub origin is the sandboxed
iframe applied by the reader-host serving layer (Task 7), NOT sanitisation
here. Do not rely on this module to neutralise publication markup.

Ported from KBC Artifact Hub v0.20 (padak/kbc_ai_artifact) src/builder.py:
the Markdown/HTML paths only. The five CDN-hosted asset constants are
replaced by ``{static_base}``-relative paths to the vendored copies under
``app/web/static/vendor/`` (never a CDN — spec Task 4), and the ESM
``import mermaid from …`` is replaced by the UMD build already vendored
there, initialised with ``mermaid.initialize({startOnLoad: true})``.
"""

from __future__ import annotations

import html as html_lib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from markdown_it import MarkdownIt
from mdit_py_plugins.anchors import anchors_plugin
from mdit_py_plugins.front_matter import front_matter_plugin
from mdit_py_plugins.tasklists import tasklists_plugin

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_TITLE",
    "PAGE_TEMPLATE",
    "BuildError",
    "BuiltDocument",
    "build_from_html",
    "build_from_markdown",
]

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

DEFAULT_TITLE = "Untitled publication"

#: Anchors are generated for h1..h3 only -- deeper headings rarely need links.
ANCHOR_MAX_LEVEL = 3

#: Default location of the vendored, self-hosted static assets a rendered
#: Markdown page references. Never a CDN (spec Task 4) -- the files already
#: live under app/web/static/vendor/.
DEFAULT_STATIC_BASE = "/_static"

#: Placeholders substituted into PAGE_TEMPLATE (plain replace -- the template
#: contains CSS/JS braces, so str.format() is not usable here).
_TITLE_SLOT = "{{PUBLICATION_TITLE}}"
_BODY_SLOT = "{{PUBLICATION_BODY}}"
_STATIC_BASE_SLOT = "__STATIC_BASE__"

# --------------------------------------------------------------------------
# Regular expressions
# --------------------------------------------------------------------------

_TITLE_TAG_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_H1_TAG_RE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_FRONT_MATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_FRONT_MATTER_TITLE_RE = re.compile(r"^[ \t]*title[ \t]*:[ \t]*(.+?)[ \t]*$", re.IGNORECASE | re.MULTILINE)
_MD_H1_RE = re.compile(r"^[ \t]{0,3}#[ \t]+(.+?)[ \t]*#*[ \t]*$", re.MULTILINE)


class BuildError(Exception):
    """Raised when the supplied publish input cannot be built.

    The message is user-facing and is surfaced by the API as HTTP 422.
    """


@dataclass(frozen=True)
class BuiltDocument:
    """Result of a build: the final HTML plus provenance metadata."""

    html: str
    title: str
    source_type: str  # "html" | "markdown"


# --------------------------------------------------------------------------
# Page template
# --------------------------------------------------------------------------

PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{PUBLICATION_TITLE}}</title>
<link rel="stylesheet" href="__STATIC_BASE__/highlight.min.css">
<style>
:root {
  --bg: #ffffff;
  --fg: #1f2328;
  --muted: #656d76;
  --border: #d0d7de;
  --subtle-bg: #f6f8fa;
  --accent: #0969da;
  --quote-border: #d0d7de;
  --table-header-bg: #f6f8fa;
  --table-hover-bg: #f0f3f6;
  --shadow: rgba(31, 35, 40, 0.08);
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1117;
    --fg: #e6edf3;
    --muted: #9198a1;
    --border: #30363d;
    --subtle-bg: #161b22;
    --accent: #4493f8;
    --quote-border: #3d444d;
    --table-header-bg: #161b22;
    --table-hover-bg: #1c2128;
    --shadow: rgba(0, 0, 0, 0.4);
  }
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  padding: 2.5rem 1.25rem 5rem;
  background: var(--bg);
  color: var(--fg);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Helvetica Neue",
    Arial, "Noto Sans", sans-serif, "Apple Color Emoji", "Segoe UI Emoji";
  font-size: 17px;
  line-height: 1.7;
  -moz-osx-font-smoothing: grayscale;
  -webkit-font-smoothing: antialiased;
}
main {
  max-width: 52rem;
  margin: 0 auto;
}
h1, h2, h3, h4, h5, h6 {
  line-height: 1.25;
  margin: 2.2rem 0 1rem;
  font-weight: 600;
}
h1 { font-size: 2.1rem; letter-spacing: -0.02em; }
h2 {
  font-size: 1.55rem;
  padding-bottom: 0.3rem;
  border-bottom: 1px solid var(--border);
}
h3 { font-size: 1.25rem; }
h4 { font-size: 1.05rem; }
h5, h6 { font-size: 1rem; color: var(--muted); }
h1:first-child, h2:first-child, h3:first-child { margin-top: 0; }
p { margin: 0 0 1.1rem; }
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
h1 a.header-anchor, h2 a.header-anchor, h3 a.header-anchor {
  color: var(--muted);
  opacity: 0;
  font-weight: 400;
  text-decoration: none;
}
h1:hover a.header-anchor, h2:hover a.header-anchor, h3:hover a.header-anchor {
  opacity: 1;
}
ul, ol { padding-left: 1.6rem; margin: 0 0 1.1rem; }
li { margin: 0.25rem 0; }
li > p { margin-bottom: 0.4rem; }
hr {
  border: none;
  border-top: 1px solid var(--border);
  margin: 2.5rem 0;
}
blockquote {
  margin: 0 0 1.1rem;
  padding: 0.1rem 1.1rem;
  border-left: 4px solid var(--quote-border);
  color: var(--muted);
}
blockquote > :last-child { margin-bottom: 0; }
code, kbd, samp {
  font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas,
    "Liberation Mono", monospace;
  font-size: 0.88em;
}
:not(pre) > code {
  background: var(--subtle-bg);
  border: 1px solid var(--border);
  border-radius: 5px;
  padding: 0.12em 0.36em;
}
pre {
  background: var(--subtle-bg);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 0.9rem 1rem;
  margin: 0 0 1.3rem;
  overflow-x: auto;
  line-height: 1.55;
}
pre code {
  background: none;
  border: none;
  padding: 0;
  display: block;
}
pre.mermaid {
  background: none;
  border: none;
  padding: 0.5rem 0;
  text-align: center;
  overflow-x: auto;
}
table {
  border-collapse: collapse;
  width: 100%;
  margin: 0 0 1.4rem;
  display: block;
  overflow-x: auto;
  font-size: 0.95em;
}
th, td {
  border: 1px solid var(--border);
  padding: 0.5rem 0.75rem;
  text-align: left;
  vertical-align: top;
}
thead th { background: var(--table-header-bg); font-weight: 600; }
tbody tr:hover { background: var(--table-hover-bg); }
img { max-width: 100%; height: auto; }
figure { margin: 0 0 1.3rem; }
.contains-task-list, ul.contains-task-list { list-style: none; padding-left: 0.4rem; }
.task-list-item { list-style: none; }
.task-list-item input[type="checkbox"] {
  margin: 0 0.5rem 0 0;
  vertical-align: middle;
  width: 0.95em;
  height: 0.95em;
  accent-color: var(--accent);
}
.footnotes { font-size: 0.9em; color: var(--muted); }
</style>
</head>
<body>
<main>
{{PUBLICATION_BODY}}
</main>
<script src="__STATIC_BASE__/highlight.min.js"></script>
<script>
  if (window.hljs) { hljs.highlightAll(); }
</script>
<script src="__STATIC_BASE__/mermaid.min.js"></script>
<script>
  if (window.mermaid) { mermaid.initialize({startOnLoad: true}); }
</script>
</body>
</html>
"""


# --------------------------------------------------------------------------
# Markdown rendering
# --------------------------------------------------------------------------


def _linkify_available() -> bool:
    """Whether markdown-it's optional ``linkify-it-py`` backend is installed.

    Enabling the ``linkify`` rule without it raises at render time, so the
    rule is only switched on when the package is importable. The absence is
    logged loudly rather than passing silently.
    """
    try:
        import linkify_it  # noqa: F401
    except ImportError:
        logger.warning(
            "linkify-it-py is not installed; bare URLs in Markdown will not be "
            "auto-linked. Install markdown-it-py[linkify] to enable it."
        )
        return False
    return True


def _make_markdown() -> MarkdownIt:
    """Build the configured MarkdownIt instance used for every render."""
    linkify = _linkify_available()
    md = MarkdownIt(
        "commonmark",
        {"html": True, "linkify": linkify, "typographer": True},
    ).enable(["table", "strikethrough"] + (["linkify"] if linkify else []))
    md.use(front_matter_plugin)
    md.use(tasklists_plugin, enabled=True)
    md.use(anchors_plugin, max_level=ANCHOR_MAX_LEVEL)
    _install_mermaid_fence(md)
    return md


def _install_mermaid_fence(md: MarkdownIt) -> None:
    """Render ```mermaid fences as ``<pre class="mermaid">`` blocks.

    Every other fence keeps markdown-it's default rendering so that
    highlight.js still sees ``<pre><code class="language-X">``.
    """
    default_fence: Callable[..., str] | None = md.renderer.rules.get("fence")

    def fence(tokens: Any, idx: int, options: Any, env: Any, *args: Any) -> str:
        token = tokens[idx]
        info = token.info.strip().split(maxsplit=1)[0].lower() if token.info else ""
        if info == "mermaid":
            return f'<pre class="mermaid">{html_lib.escape(token.content)}</pre>\n'
        if default_fence is not None:
            return default_fence(tokens, idx, options, env, *args)
        return md.renderer.renderToken(tokens, idx, options, env)

    md.renderer.rules["fence"] = fence


def _render_markdown_body(md_text: str) -> str:
    """Render Markdown source into an HTML fragment."""
    return _make_markdown().render(md_text)


def _render_page(body_html: str, title: str, *, static_base: str) -> str:
    """Wrap a rendered fragment in the full standalone HTML page."""
    return (
        PAGE_TEMPLATE.replace(_TITLE_SLOT, html_lib.escape(title))
        .replace(_BODY_SLOT, body_html)
        .replace(_STATIC_BASE_SLOT, static_base)
    )


# --------------------------------------------------------------------------
# Title extraction
# --------------------------------------------------------------------------


def _clean(value: str | None) -> str | None:
    """Collapse whitespace; return None for empty results."""
    if value is None:
        return None
    collapsed = " ".join(value.split())
    return collapsed or None


def _strip_tags(value: str) -> str:
    return html_lib.unescape(_TAG_RE.sub("", value))


def _title_from_html(html: str) -> str | None:
    match = _TITLE_TAG_RE.search(html)
    if match:
        found = _clean(html_lib.unescape(match.group(1)))
        if found:
            return found
    match = _H1_TAG_RE.search(html)
    if match:
        return _clean(_strip_tags(match.group(1)))
    return None


def _front_matter_block(md_text: str) -> str | None:
    match = _FRONT_MATTER_RE.match(md_text)
    return match.group(1) if match else None


def _title_from_front_matter(md_text: str) -> str | None:
    """Pull ``title:`` out of a leading YAML front-matter block.

    Deliberately a minimal regex parse -- the project does not carry a YAML
    dependency just to read one field.
    """
    block = _front_matter_block(md_text)
    if block is None:
        return None
    match = _FRONT_MATTER_TITLE_RE.search(block)
    if not match:
        return None
    raw = match.group(1).strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        raw = raw[1:-1]
    return _clean(raw)


def _title_from_markdown(md_text: str) -> str | None:
    front_matter = _title_from_front_matter(md_text)
    if front_matter:
        return front_matter
    body = md_text
    block = _front_matter_block(md_text)
    if block is not None:
        match = _FRONT_MATTER_RE.match(md_text)
        assert match is not None
        body = md_text[match.end() :]
    match = _MD_H1_RE.search(body)
    if match:
        return _clean(_strip_tags(match.group(1)))
    return None


# --------------------------------------------------------------------------
# Public builders: html / markdown
# --------------------------------------------------------------------------


def build_from_html(html: str, title: str | None = None) -> BuiltDocument:
    """Serve raw HTML as-is, deriving a title when none was supplied.

    Title precedence: explicit argument, ``<title>``, first ``<h1>``, then
    :data:`DEFAULT_TITLE`.
    """
    resolved = _clean(title) or _title_from_html(html) or DEFAULT_TITLE
    logger.debug("Built html publication (title=%r, %d bytes)", resolved, len(html))
    return BuiltDocument(html=html, title=resolved, source_type="html")


def build_from_markdown(md: str, title: str | None = None, *, static_base: str = DEFAULT_STATIC_BASE) -> BuiltDocument:
    """Render Markdown into a full standalone HTML page.

    Title precedence: explicit argument, front-matter ``title:``, first
    ``# heading``, then :data:`DEFAULT_TITLE`. The page references only
    ``{static_base}/highlight.min.js``, ``{static_base}/highlight.min.css``
    and ``{static_base}/mermaid.min.js`` (the vendored UMD build) -- never a
    CDN.
    """
    resolved = _clean(title) or _title_from_markdown(md) or DEFAULT_TITLE
    body = _render_markdown_body(md)
    page = _render_page(body, resolved, static_base=static_base)
    logger.debug("Built markdown publication (title=%r, %d bytes)", resolved, len(page))
    return BuiltDocument(html=page, title=resolved, source_type="markdown")
