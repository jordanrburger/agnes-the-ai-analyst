"""Artifact builder.

Turns publish inputs (raw HTML or Markdown) into one final, self-contained
HTML document.

Two entry points mirror the two publish input shapes Artifacts supports
(the Hub's third, ``build_from_git``, is Keboola-specific storage/clone
plumbing and is out of scope here — see the plan's Task 4):

* :func:`build_from_html` -- pass-through, only the title is derived.
* :func:`build_from_markdown` -- markdown-it-py rendering wrapped in
  :data:`PAGE_TEMPLATE` (tables, task lists, anchors, mermaid, highlight.js).

Every failure that is the caller's fault raises :class:`BuildError`; its
message is user-facing and is mapped to HTTP 422 by the API layer.

Security note on rendered Markdown/HTML: the Markdown renderer intentionally
keeps ``html: True`` so authors can embed rich raw HTML (and thus
``<script>``) in "markdown" artifacts, and HTML artifacts are served
verbatim. This is *by design* for rich content; the security boundary that
stops artifact script from touching the hub origin is the sandboxed
iframe applied by the reader-host serving layer (Task 7), NOT sanitisation
here. Do not rely on this module to neutralise artifact markup.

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
from dataclasses import dataclass, field
from typing import Any

import yaml
from markdown_it import MarkdownIt
from mdit_py_plugins.anchors import anchors_plugin
from mdit_py_plugins.front_matter import front_matter_plugin
from mdit_py_plugins.tasklists import tasklists_plugin

from src.artifacts import math_markdown
from src.artifacts.asset_refs import MAX_MARKERS, MediaLookup, hash_of
from src.artifacts.errors import DesignSystemInvalid
from src.artifacts.page_settings import DESIGN_REF_RE, DesignHeader, PageSettings, from_agnes, page_css

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_TITLE",
    "PAGE_TEMPLATE",
    "BuildError",
    "BuiltDocument",
    "build_from_html",
    "build_from_markdown",
    "design_header_of",
    "page_settings_of",
    "derived_markdown_title",
    "render_markdown",
    "slides_mode",
]

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

DEFAULT_TITLE = "Untitled artifact"

#: Anchors are generated for h1..h3 only -- deeper headings rarely need links.
ANCHOR_MAX_LEVEL = 3

#: Default location of the vendored, self-hosted static assets a rendered
#: Markdown page references. Never a CDN (spec Task 4) -- the files already
#: live under app/web/static/vendor/.
DEFAULT_STATIC_BASE = "/_static"

#: Placeholders substituted into PAGE_TEMPLATE (plain replace -- the template
#: contains CSS/JS braces, so str.format() is not usable here).
_TITLE_SLOT = "{{ARTIFACT_TITLE}}"
_BODY_SLOT = "{{ARTIFACT_BODY}}"
_STATIC_BASE_SLOT = "__STATIC_BASE__"

# --------------------------------------------------------------------------
# Regular expressions
# --------------------------------------------------------------------------

#: Title/H1 openers, matched separately from their closers (see `_tag_body`)
#: instead of `<tag[^>]*>(.*?)</tag>` (DOTALL): that pattern is quadratic on a
#: tag an author never closes (a `<title>`/`<h1>` opener with no closing tag
#: anywhere in a large document), because every position of the run between
#: opener and end-of-document is tried as a possible body/closer split before
#: the whole match attempt fails, and `.search()` then retries the same scan
#: at the next occurrence of the opener. `ArtifactsService._build` derives
#: the title BEFORE the byte-size cap is checked, and every publish path
#: (POST /api/artifacts, MCP `artifact_create`, chat publish, collection-file
#: publish) runs it. `re` holds the GIL for the whole match, so a worker
#: thread does not help. Plain literal patterns (no unbounded quantifier) are
#: kept as regexes rather than lowered to `str.find`, so `IGNORECASE` keeps
#: folding `İ`/`ı` onto `i` -- `str.casefold()` does not.
_TITLE_OPEN_RE = re.compile(r"<title", re.IGNORECASE)
_TITLE_CLOSE_RE = re.compile(r"</title>", re.IGNORECASE)
_H1_OPEN_RE = re.compile(r"<h1", re.IGNORECASE)
_H1_CLOSE_RE = re.compile(r"</h1>", re.IGNORECASE)
#: `\A`-anchored, so `.match()` only ever tries ONE starting position -- the
#: quadratic-by-repetition shape above needs `.search()` retrying at many
#: occurrences of a literal opener, which cannot happen here. Left as a
#: regex.
_FRONT_MATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
#: The `title:` marker only -- matched once per candidate line by
#: `_front_matter_title_value`, which does the `(.+?)[ \t]*$` part (the tail
#: that used to be quadratic on a run of whitespace inside the value) as a
#: slice plus `str.strip()` instead.
_FRONT_MATTER_TITLE_HEAD_RE = re.compile(r"^[ \t]*title[ \t]*:", re.IGNORECASE | re.MULTILINE)
#: The `#` marker only, bounded to 0-3 leading `[ \t]`. `_title_from_markdown_h1`
#: does the rest: the required `[ \t]+` before content, and the trailing
#: `[ \t]*#*[ \t]*$` decoration that made the old pattern (`(.+?)[ \t]*#*[ \t]*$`)
#: CUBIC on a run of whitespace followed by a run of `#` -- the lazy body and
#: both trailing quantifiers each have their own backtracking freedom, and
#: they compound.
_MD_H1_MARK_RE = re.compile(r"^[ \t]{0,3}#", re.MULTILINE)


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
    workbook: bytes | None = field(default=None, repr=False, compare=False)


# --------------------------------------------------------------------------
# Page template
# --------------------------------------------------------------------------

PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ARTIFACT_TITLE}}</title>
<link rel="stylesheet" href="__STATIC_BASE__/highlight.min.css">
<style>
:root {
  color-scheme: light dark;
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
.agnes-diagram { margin: 1.6rem 0; }
.agnes-diagram figcaption { font-weight: 600; margin: 0 0 0.6rem; }
.agnes-diagram svg { display: block; width: 100%; max-width: 100%; height: auto; background: #ffffff; border-radius: 8px; }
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
{{ARTIFACT_BODY}}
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


def make_markdown(
    *,
    sized_images: bool = False,
    math: bool = False,
    page_links: str | None = None,
    media: MediaLookup | None = None,
) -> MarkdownIt:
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
    md.core.ruler.after("inline", "embed_links", _embed_link_rule)
    if math:
        math_markdown.install(md)
    if sized_images:
        md.core.ruler.after("inline", "image_width", _image_width_rule)
    if page_links:
        _install_page_links(md, page_links)
    if media is not None:
        _install_media_links(md, media)
    return md


_MEDIA_CLASSES = frozenset({"video", "audio"})
_MEDIA_LABEL_MAX = 200


def _link_label(children: list[Any]) -> str:
    text = "".join(c.content for c in children if c.type in ("text", "code_inline"))
    return " ".join(text.split())[:_MEDIA_LABEL_MAX]


def _install_media_links(md: MarkdownIt, lookup: MediaLookup) -> None:
    def mark(state: Any) -> None:
        pairs: list[tuple[Any, Any, str, str]] = []
        for block in state.tokens:
            if block.type != "inline" or not block.children:
                continue
            opened: tuple[Any, str, int] | None = None
            for index, child in enumerate(block.children):
                if child.type == "link_open":
                    found = hash_of(str(child.attrGet("href") or ""))
                    opened = (child, found, index) if found else None
                elif child.type == "link_close" and opened is not None:
                    pairs.append((opened[0], child, opened[1], _link_label(block.children[opened[2] + 1 : index])))
                    opened = None
        if not pairs:
            return
        hashes = list(dict.fromkeys(found for _, _, found, _ in pairs))[:MAX_MARKERS]
        classes = lookup(hashes)
        for open_token, close_token, found, label in pairs:
            kind = classes.get(found)
            if kind in _MEDIA_CLASSES:
                open_token.meta["agnes_media"] = {"kind": kind, "label": label}
                close_token.meta["agnes_media"] = {"kind": kind, "label": label}

    default_open = md.renderer.rules.get("link_open")
    default_close = md.renderer.rules.get("link_close")

    def link_open(tokens: Any, idx: int, options: Any, env: Any, *args: Any) -> str:
        player = tokens[idx].meta.get("agnes_media")
        if player is None:
            if default_open is not None:
                return default_open(tokens, idx, options, env, *args)
            return md.renderer.renderToken(tokens, idx, options, env)
        escape = md.utils.escapeHtml
        source = escape(str(tokens[idx].attrGet("href") or ""))
        label = escape(player["label"])
        width = "max-width:100%" if player["kind"] == "video" else "width:100%"
        return (
            '<span class="agnes-media" style="display:block;max-width:100%">'
            f'<{player["kind"]} class="agnes-media-player" controls preload="metadata" src="{source}" '
            f'aria-label="{label}" style="display:block;{width}"></{player["kind"]}>'
            '<span class="agnes-media-caption" style="display:block">'
        )

    def link_close(tokens: Any, idx: int, options: Any, env: Any, *args: Any) -> str:
        if tokens[idx].meta.get("agnes_media") is not None:
            return "</span></span>"
        if default_close is not None:
            return default_close(tokens, idx, options, env, *args)
        return md.renderer.renderToken(tokens, idx, options, env)

    md.core.ruler.after("inline", "agnes_media_links", mark)
    md.renderer.rules["link_open"] = link_open
    md.renderer.rules["link_close"] = link_close


def _install_page_links(md: MarkdownIt, nonce: str) -> None:
    from src.artifacts import page_links as links

    def mark(state: Any) -> None:
        for block in state.tokens:
            if block.type != "inline" or not block.children:
                continue
            open_token = None
            for child in block.children:
                if child.type == "link_open":
                    href = str(child.attrGet("href") or "")
                    target = links.parse_target(href)
                    open_token = None
                    if target:
                        child.meta["agnes_page"] = target
                        open_token = child
                    elif href.lower().startswith("agnes-page:"):
                        child.meta["agnes_page"] = ""
                        open_token = child
                elif child.type == "link_close" and open_token is not None:
                    child.meta["agnes_page"] = open_token.meta["agnes_page"]
                    open_token = None

    default_open = md.renderer.rules.get("link_open")
    default_close = md.renderer.rules.get("link_close")

    def link_open(tokens: Any, idx: int, options: Any, env: Any, *args: Any) -> str:
        target = tokens[idx].meta.get("agnes_page")
        if target is not None:
            title = tokens[idx].attrGet("title")
            return links.start_marker(target, nonce, str(title) if title else None) if target else "<span>"
        if default_open is not None:
            return default_open(tokens, idx, options, env, *args)
        return md.renderer.renderToken(tokens, idx, options, env)

    def link_close(tokens: Any, idx: int, options: Any, env: Any, *args: Any) -> str:
        target = tokens[idx].meta.get("agnes_page")
        if target is not None:
            return links.end_marker(nonce) if target else "</span>"
        if default_close is not None:
            return default_close(tokens, idx, options, env, *args)
        return md.renderer.renderToken(tokens, idx, options, env)

    md.core.ruler.after("inline", "agnes_page_links", mark)
    md.renderer.rules["link_open"] = link_open
    md.renderer.rules["link_close"] = link_close


_IMAGE_WIDTH_ATTR = re.compile(r"\{width=([1-9][0-9]|100)%\}")


def _image_width_rule(state: Any) -> None:
    for block in state.tokens:
        if block.type != "inline" or not block.children:
            continue
        children = block.children
        for idx in range(len(children) - 1):
            image = children[idx]
            following = children[idx + 1]
            if image.type != "image" or following.type != "text":
                continue
            match = _IMAGE_WIDTH_ATTR.match(following.content)
            if not match:
                continue
            image.attrSet("style", f"width:{int(match.group(1))}%")
            following.content = following.content[match.end() :]


EMBED_SUFFIX = "{embed}"


def _embed_link_rule(state: Any) -> None:
    for block in state.tokens:
        if block.type != "inline" or not block.children:
            continue
        children = block.children
        opened = None
        for idx, child in enumerate(children):
            if child.type == "link_open":
                opened = child
                continue
            if child.type != "link_close" or opened is None:
                continue
            link, opened = opened, None
            following = children[idx + 1] if idx + 1 < len(children) else None
            if link.info == "auto" or following is None or following.type != "text":
                continue
            if not following.content.startswith(EMBED_SUFFIX):
                continue
            following.content = following.content[len(EMBED_SUFFIX) :]
            if str(link.attrGet("href") or "").lower().startswith(("http://", "https://")):
                link.attrSet("data-agnes-embed", "")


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


def _render_fragment(
    md_text: str,
    *,
    sized_images: bool = False,
    math: bool = False,
    page_links: str | None = None,
    media: MediaLookup | None = None,
) -> tuple[str, bool]:
    md = make_markdown(sized_images=sized_images, math=math, page_links=page_links, media=media)
    env: dict[str, Any] = {}
    tokens = md.parse(md_text, env)
    return md.renderer.render(tokens, md.options, env), math and math_markdown.has_math(tokens)


def _render_markdown_body(md_text: str, *, sized_images: bool = False) -> str:
    """Render Markdown source into an HTML fragment."""
    return make_markdown(sized_images=sized_images).render(md_text)


_SLIDES_FRONT_MATTER_MAX_CHARS = 4096
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _has_anchor_or_alias(block: str) -> bool:
    for token in yaml.scan(block, Loader=yaml.SafeLoader):
        if isinstance(token, (yaml.AnchorToken, yaml.AliasToken)):
            return True
    return False


def _agnes_header(md_text: str) -> dict[str, Any] | None:
    block = _front_matter_block(md_text)
    if block is None or len(block) > _SLIDES_FRONT_MATTER_MAX_CHARS:
        return None
    try:
        if _has_anchor_or_alias(block):
            return None
        data = yaml.load(block, Loader=_YAML_LOADER)
    except (yaml.YAMLError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    agnes = data.get("agnes")
    return agnes if isinstance(agnes, dict) else None


_DESIGN_KEY_RE = re.compile(r"design_system[\"']?\s*:", re.IGNORECASE)


def design_header_of(md_text: str) -> DesignHeader:
    block = _front_matter_block(md_text)
    if block is None or _DESIGN_KEY_RE.search(block) is None:
        return DesignHeader()
    agnes = _agnes_header(md_text)
    if agnes is None:
        if _agnes_header_readable(block):
            return DesignHeader()
        raise DesignSystemInvalid(
            "the document header names a design system but cannot be read",
            hint="keep the header short, without anchors or aliases, and write agnes.design_system as ds_<id>@<n> or null",
        )
    if "design_system" not in agnes:
        return DesignHeader()
    value = agnes["design_system"]
    if value is None:
        return DesignHeader("clear")
    if isinstance(value, str) and DESIGN_REF_RE.fullmatch(value.strip()):
        return DesignHeader("replace", value.strip())
    raise DesignSystemInvalid(
        "agnes.design_system in the document header must be ds_<id>@<version> or null",
        hint="pick a design system in Page settings, or use its immutable id, not its slug",
    )


def _agnes_header_readable(block: str) -> bool:
    if len(block) > _SLIDES_FRONT_MATTER_MAX_CHARS:
        return False
    try:
        if _has_anchor_or_alias(block):
            return False
        data = yaml.load(block, Loader=_YAML_LOADER)
    except (yaml.YAMLError, RecursionError):
        return False
    return isinstance(data, dict) and not isinstance(data.get("agnes"), dict)


def slides_mode(md_text: str) -> bool:
    agnes = _agnes_header(md_text)
    return agnes is not None and agnes.get("mode") == "slides"


def page_settings_of(md_text: str) -> PageSettings:
    return from_agnes(_agnes_header(md_text))


def _render_slides_body(
    md_text: str,
    *,
    sized_images: bool = False,
    math: bool = False,
    page_links: str | None = None,
    media: MediaLookup | None = None,
) -> tuple[str, bool]:
    md = make_markdown(sized_images=sized_images, math=math, page_links=page_links, media=media)
    env: dict[str, Any] = {}
    tokens = md.parse(md_text, env)
    found_math = math and math_markdown.has_math(tokens)
    pages: list[list[Any]] = [[]]
    for token in tokens:
        if token.type == "front_matter":
            continue
        if token.type == "hr" and token.level == 0:
            pages.append([])
            continue
        pages[-1].append(token)
    sections = [
        '<section class="slide">\n' + md.renderer.render(page, md.options, env) + "</section>\n"
        for page in pages
        if page
    ]
    return "".join(sections), found_math


def _render_page(
    body_html: str,
    title: str,
    *,
    static_base: str,
    page_style: str = "",
    math: bool = False,
    page_links: str | None = None,
) -> str:
    """Wrap a rendered fragment in the full standalone HTML page."""
    base_template = PAGE_TEMPLATE
    if math:
        base_template = base_template.replace(
            '<link rel="stylesheet" href="__STATIC_BASE__/highlight.min.css">',
            '<link rel="stylesheet" href="__STATIC_BASE__/highlight.min.css">\n' + math_markdown.STYLE_LINK,
            1,
        ).replace("</body>", math_markdown.SCRIPT + "</body>", 1)
    if page_links:
        viewport = '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        base_template = base_template.replace(
            viewport, viewport + f'<meta name="agnes-page-links" content="{page_links}">\n', 1
        )
    template = (
        base_template.replace("</style>\n</head>", "</style>\n" + page_style + "\n</head>", 1)
        if page_style
        else base_template
    )
    return (
        template.replace(_TITLE_SLOT, html_lib.escape(title))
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
    """``value`` with every ``<...>`` tag removed.

    A tag is ``<`` plus the first ``>`` after it, with at least one character
    between (``<>`` is not a tag, same as the old ``<[^>]+>``): once a ``<``
    has no ``>`` anywhere after it, no LATER ``<`` can have one either (its
    search window is a subset), so the scan stops there instead of retrying
    -- the old pattern retried the same failed backtrack at every ``<``,
    quadratic on a long run of unclosed openers (``"<a" * 200_000`` took over
    20 seconds).
    """
    out = []
    pos = 0
    cursor = 0
    while True:
        lt = value.find("<", cursor)
        if lt == -1:
            break
        gt = value.find(">", lt + 1)
        if gt == -1:
            break
        if gt == lt + 1:
            # "<>": no character in between, so this one is not a tag -- keep
            # scanning for a later "<" rather than giving up entirely.
            cursor = lt + 1
            continue
        out.append(value[pos:lt])
        pos = gt + 1
        cursor = pos
    out.append(value[pos:])
    return html_lib.unescape("".join(out))


def _tag_body(html: str, open_re: re.Pattern[str], close_re: re.Pattern[str]) -> str | None:
    """First ``<tag ...>...</tag>`` body (case-insensitive), or ``None``.

    An opener is ``open_re`` plus the first ``>`` after it (so ``<titlefoo>``
    counts, same as the old ``<title[^>]*>``); if that has no ``>``, or the
    literal closer is never found after it, no LATER opener can do better
    either (their search windows are subsets of this one), so checking only
    the first occurrence is exact -- matching ``.search()``'s leftmost-first
    semantics without ever backtracking over an unclosed tag.
    """
    opener = open_re.search(html)
    if not opener:
        return None
    gt = html.find(">", opener.end())
    if gt == -1:
        return None
    closer = close_re.search(html, gt + 1)
    if not closer:
        return None
    return html[gt + 1 : closer.start()]


def _title_from_html(html: str) -> str | None:
    body = _tag_body(html, _TITLE_OPEN_RE, _TITLE_CLOSE_RE)
    if body is not None:
        found = _clean(html_lib.unescape(body))
        if found:
            return found
    body = _tag_body(html, _H1_OPEN_RE, _H1_CLOSE_RE)
    if body is not None:
        return _clean(_strip_tags(body))
    return None


def _front_matter_block(md_text: str) -> str | None:
    match = _FRONT_MATTER_RE.match(md_text)
    return match.group(1) if match else None


def _leading_ws_run(value: str) -> int:
    """Length of ``value``'s leading run of spaces/tabs."""
    return len(value) - len(value.lstrip(" \t"))


def _front_matter_title_value(block: str) -> str | None:
    """The rest of the first ``title:`` line in ``block`` with a non-empty
    value, or ``None``.

    The gap between the colon and the value is ``[ \t]*`` -- optional, unlike
    the required ``[ \t]+`` gap in a Markdown H1 marker -- so the only
    requirement is at least one character after the colon. A candidate line
    with nothing at all after it (``(.+?)``'s one-character minimum has
    nothing to work with) is not a match, and the search continues to the
    NEXT ``title:`` line, same as ``.search()`` moving on past a failed
    starting position rather than stopping at the first line that merely
    starts with the word.
    """
    pos = 0
    while True:
        head = _FRONT_MATTER_TITLE_HEAD_RE.search(block, pos)
        if not head:
            return None
        line_end = block.find("\n", head.end())
        if line_end == -1:
            line_end = len(block)
        tail = block[head.end() : line_end]
        if len(tail) >= 1:
            # The old pattern's `[ \t]*` gap (greedy) consumes every leading
            # [ \t] it can, UNLESS that would leave nothing for `(.+?)`'s
            # one-character minimum -- in which case it gives back exactly
            # one.
            lead = _leading_ws_run(tail)
            ws_consumed = lead - 1 if lead == len(tail) else lead
            return tail[ws_consumed:]
        pos = head.end()


def _title_from_front_matter(md_text: str) -> str | None:
    """Pull ``title:`` out of a leading YAML front-matter block.

    Deliberately a minimal regex parse -- the project does not carry a YAML
    dependency just to read one field.
    """
    block = _front_matter_block(md_text)
    if block is None:
        return None
    raw = _front_matter_title_value(block)
    if raw is None:
        return None
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        raw = raw[1:-1]
    return _clean(raw)


def _md_h1_core(rest: str) -> str:
    """``rest`` stripped of trailing ``[ \t]* #* [ \t]*`` decoration.

    Never emptied out: the old pattern's capture group required at least one
    character, so a line that is nothing but decoration after the marker
    (``### ###``) keeps its first character rather than being reduced to "".
    """
    stripped = rest.rstrip(" \t").rstrip("#").rstrip(" \t")
    return stripped if stripped else rest[:1]


def _title_from_markdown_h1(body: str) -> str | None:
    """First Markdown ATX H1 (``# heading``) in ``body``, or ``None``.

    Same "empty value moves on to the next candidate line" rule as
    :func:`_front_matter_title_value` -- here the combined minimum is the
    required ``[ \t]+`` plus ``(.+?)``'s one character.
    """
    pos = 0
    while True:
        mark = _MD_H1_MARK_RE.search(body, pos)
        if not mark:
            return None
        line_end = body.find("\n", mark.end())
        if line_end == -1:
            line_end = len(body)
        tail = body[mark.end() : line_end]
        lead = _leading_ws_run(tail)
        if lead >= 1 and len(tail) >= 2:
            ws_consumed = lead - 1 if lead == len(tail) else lead
            return _md_h1_core(tail[ws_consumed:])
        pos = mark.end()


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
    core = _title_from_markdown_h1(body)
    if core is not None:
        return _clean(_strip_tags(core))
    return None


def derived_markdown_title(md_text: str) -> str | None:
    return _title_from_markdown(md_text)


# --------------------------------------------------------------------------
# Public builders: html / markdown
# --------------------------------------------------------------------------


def build_from_html(html: str, title: str | None = None) -> BuiltDocument:
    """Serve raw HTML as-is, deriving a title when none was supplied.

    Title precedence: explicit argument, ``<title>``, first ``<h1>``, then
    :data:`DEFAULT_TITLE`.
    """
    resolved = _clean(title) or _title_from_html(html) or DEFAULT_TITLE
    logger.debug("Built html artifact (title=%r, %d bytes)", resolved, len(html))
    return BuiltDocument(html=html, title=resolved, source_type="html")


def build_from_sheet(html: str, workbook: bytes, title: str | None = None) -> BuiltDocument:
    resolved = _clean(title) or _title_from_html(html) or DEFAULT_TITLE
    return BuiltDocument(html=html, title=resolved, source_type="sheet", workbook=workbook)


def build_from_markdown(
    md: str,
    title: str | None = None,
    *,
    static_base: str = DEFAULT_STATIC_BASE,
    slides: bool = False,
    sized_images: bool = False,
    page_settings: bool = False,
    design: Any = None,
    math: bool = False,
    page_links: bool = False,
    media: MediaLookup | None = None,
) -> BuiltDocument:
    """Render Markdown into a full standalone HTML page.

    Title precedence: explicit argument, front-matter ``title:``, first
    ``# heading``, then :data:`DEFAULT_TITLE`. The page references only
    ``{static_base}/highlight.min.js``, ``{static_base}/highlight.min.css``
    and ``{static_base}/mermaid.min.js`` (the vendored UMD build) -- never a
    CDN.
    """
    resolved = _clean(title) or _title_from_markdown(md) or DEFAULT_TITLE
    nonce = None
    if page_links:
        from src.artifacts import page_links as links

        nonce = links.new_nonce(md)
    body, found_math = (
        _render_slides_body(md, sized_images=sized_images, math=math, page_links=nonce, media=media)
        if slides and slides_mode(md)
        else _render_fragment(md, sized_images=sized_images, math=math, page_links=nonce, media=media)
    )
    page_style = ""
    if page_settings:
        page_style = page_css(page_settings_of(md), getattr(design, "fonts", None)) + (
            "\n" + design.style if design is not None and design.style else ""
        )
    page = _render_page(
        body,
        resolved,
        static_base=static_base,
        page_style=page_style,
        math=found_math,
        page_links=nonce if nonce and f'data-agnes-n="{nonce}"' in body else None,
    )
    logger.debug("Built markdown artifact (title=%r, %d bytes)", resolved, len(page))
    return BuiltDocument(html=page, title=resolved, source_type="markdown")


def render_markdown(
    md: str,
    title: str | None = None,
    *,
    web_editor: bool,
    static_base: str = DEFAULT_STATIC_BASE,
    design: Any = None,
    media: MediaLookup | None,
) -> BuiltDocument:
    """The one Markdown renderer for a published version and a working-copy preview."""
    return build_from_markdown(
        md,
        title,
        static_base=static_base,
        slides=web_editor,
        sized_images=web_editor,
        page_settings=web_editor,
        design=design,
        math=web_editor,
        page_links=web_editor,
        media=media,
    )
