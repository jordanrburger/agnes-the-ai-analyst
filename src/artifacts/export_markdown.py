"""Single-version Markdown export of an artifact.

Two renderings live here, both **pure functions of their inputs**:

- :func:`head_source` -- the served version's Markdown, used by
  ``GET /api/artifacts/{id}/export/markdown``: the author's own Markdown
  when the version has one (Markdown-authored, or HTML published with a
  ``markdown_source``), and otherwise a conversion of the built HTML.
- :func:`markdown_of_html` -- that conversion, on its own.

Ported from KBC Artifact Hub v0.20 (padak/kbc_ai_artifact) src/export.py,
keeping only the single-file Markdown export path (``SOURCE_*``,
``slugify``, ``_slug_core``, ``_tidy``, ``_build_converter``, ``_converter``,
``markdown_of_html``, ``head_source``). The Hub's Obsidian-vault export
(``build_vault`` and friends, ``CommentThread``-shaped input) is
Keboola-specific storage plumbing and out of scope for Artifacts (see the
plan's Task 4). ``head_source`` is rewritten from an ``Envelope``-shaped
argument to plain keyword arguments (``title``, ``html``, ``markdown_source``)
since this port carries no store-layer record.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from typing import Any, cast

logger = logging.getLogger(__name__)

__all__ = [
    "SOURCE_CONVERTED",
    "SOURCE_NONE",
    "SOURCE_ORIGINAL",
    "head_source",
    "markdown_of_html",
    "slugify",
]

#: Upper bound on a slug, in characters.
_SLUG_MAX_CHARS = 60
#: Slug used when neither the title nor the fallback yields anything usable.
_DEFAULT_SLUG = "artifact"

_MARKDOWN_CONTENT_TYPE = "text/markdown; charset=utf-8"
_HTML_CONTENT_TYPE = "text/html; charset=utf-8"

#: Values of the fourth element of a :func:`head_source` result.
#: The author's own Markdown, byte for byte.
SOURCE_ORIGINAL = "original"
#: Markdown reverse-engineered from the built HTML document.
SOURCE_CONVERTED = "converted"
#: Neither was possible -- the HTML document itself is being served.
SOURCE_NONE = "none"

#: Elements whose *text* must never reach the Markdown. Scripts and styles are
#: code, not prose; ``template`` and ``noscript`` hold markup that the page
#: never showed a reader either.
_DROP_ELEMENTS = ("script", "style", "noscript", "template")

#: Elements that carry no text at all and therefore degrade to a placeholder.
#: ``canvas`` is a chart drawn by script; ``svg`` is an illustration whose
#: markup would be pure noise in a Markdown file.
_PLACEHOLDER_ELEMENTS = {"canvas": "chart", "svg": "image"}

#: Attributes consulted, in order, for a human label of a placeholder element.
_LABEL_ATTRS = ("aria-label", "alt", "title", "data-label")

#: Three or more newlines (converters emit plenty) collapse to a blank line.
_BLANK_RUN_RE = re.compile(r"\n{3,}")
_LEADING_HASHES = re.compile(r"^([ \t]*)(#{1,6})(?=[ \t\n]|$)", re.MULTILINE)


# ---------------------------------------------------------------------------
# Small text helpers
# ---------------------------------------------------------------------------


def _slug_core(text: str) -> str:
    """Lowercase ASCII dash-slug of ``text``; "" when nothing survives."""
    normalized = unicodedata.normalize("NFKD", text or "")
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    chars = [ch if ch.isalnum() else "-" for ch in ascii_text]
    slug = "".join(chars)
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug.strip("-")[:_SLUG_MAX_CHARS].strip("-")


def slugify(text: str, fallback: str = "") -> str:
    """File-name-safe slug: lowercase, ASCII, dash-separated, capped.

    Falls back to ``fallback`` (usually the artifact id) and then to
    :data:`_DEFAULT_SLUG`, so the result is never empty.
    """
    return _slug_core(text) or _slug_core(fallback) or _DEFAULT_SLUG


def _element_label(element: Any) -> str:
    """Human label of an un-convertible element, from its accessible attributes.

    ``aria-label`` first (it is what a screen reader would announce), then the
    usual ``alt``/``title``. Empty when the element carries none of them, in
    which case the placeholder says only what kind of thing was there.
    """
    attrs = getattr(element, "attrs", None) or {}
    for name in _LABEL_ATTRS:
        value = attrs.get(name)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())
    # An <svg> names itself with a <title> child rather than an attribute.
    child = element.find("title") if hasattr(element, "find") else None
    if child is not None:
        text = " ".join(child.get_text().split())
        if text:
            return text
    return ""


def _placeholder(kind: str, label: str) -> str:
    """One honest line standing in for content Markdown cannot carry."""
    inside = f"{kind}: {label}" if label else kind
    return f"\n\n_[{inside} — not exportable to Markdown]_\n\n"


def _code_language(pre: Any) -> str:
    """Fence language for a ``<pre>``, round-tripping the builder's own rendering.

    ``src.artifacts.builder`` renders a ```` ```mermaid ```` fence as
    ``<pre class="mermaid">`` and every other fence as
    ``<pre><code class="language-X">``, so both come back as the fence they
    started life as instead of an anonymous blob.
    """
    classes = (getattr(pre, "attrs", None) or {}).get("class") or []
    if isinstance(classes, str):
        classes = classes.split()
    if "mermaid" in classes:
        return "mermaid"
    code = pre.find("code") if hasattr(pre, "find") else None
    code_classes = (getattr(code, "attrs", None) or {}).get("class") or []
    if isinstance(code_classes, str):
        code_classes = code_classes.split()
    for name in code_classes:
        if name.startswith("language-") and len(name) > len("language-"):
            return name[len("language-") :]
    return ""


def _build_converter() -> Any:
    """The project's :class:`markdownify.MarkdownConverter` subclass.

    Built lazily (and cached by :func:`_converter`) so importing this module
    stays cheap and a converter problem can never break exports at import
    time.
    """
    from markdownify import MarkdownConverter  # local import: see docstring

    class _ArtifactConverter(MarkdownConverter):  # type: ignore[misc]
        """Markdownify tuned to the documents Artifacts actually serves."""

        def convert_soup(self, soup: Any) -> str:
            # Scripts, styles and friends are dropped *before* conversion:
            # markdownify's own `strip=` option removes the tag but keeps its
            # text, which would spill a stylesheet into the Markdown.
            for element in soup.find_all(_DROP_ELEMENTS):
                element.decompose()
            title = ""
            head = soup.find("head")
            if head is not None:
                title_tag = head.find("title")
                if title_tag is not None:
                    title = " ".join(title_tag.get_text().split())
                head.decompose()
            body = soup.find("body") or soup
            text = super().convert_soup(body)
            # A document whose only title lived in <head> would otherwise lose
            # it; one that already opens with a heading keeps just that.
            if title and not body.find("h1"):
                text = f"\n\n# {title}\n\n{text}"
            return text

        def convert_img(self, el: Any, text: str, parent_tags: Any) -> str:
            # A data: URI is an inlined image: the base64 blob is worse than
            # useless in a text file.
            src = (getattr(el, "attrs", None) or {}).get("src") or ""
            if isinstance(src, str) and src.strip().lower().startswith("data:"):
                return _placeholder("image", _element_label(el))
            return super().convert_img(el, text, parent_tags)

        def escape(self, text: str, parent_tags: Any) -> str:
            return _LEADING_HASHES.sub(r"\1\\\2", cast(Any, MarkdownConverter).escape(self, text, parent_tags))

        def convert_input(self, el: Any, text: str, parent_tags: Any) -> str:
            # Task lists: markdown-it renders "- [ ] item" as a checkbox input,
            # so it converts back into the checkbox it came from.
            attrs = getattr(el, "attrs", None) or {}
            if str(attrs.get("type") or "").lower() != "checkbox":
                return ""
            # No trailing space: markdown-it leaves whitespace between the
            # checkbox and the label, and two spaces would read as ragged.
            return "[x]" if "checked" in attrs else "[ ]"

    for tag, kind in _PLACEHOLDER_ELEMENTS.items():

        def _convert(el: Any, text: str, parent_tags: Any, _kind: str = kind) -> str:
            return _placeholder(_kind, _element_label(el))

        setattr(_ArtifactConverter, f"convert_{tag}", staticmethod(_convert))

    return _ArtifactConverter(
        heading_style="atx",
        bullets="-",
        code_language_callback=_code_language,
        # A literal "*" in prose would otherwise come back as emphasis, so it
        # is escaped. Underscores are not: GFM does not emphasise intra-word
        # ones, and escaping them turns every snake_case identifier into
        # backslash soup. escape_misc (the rest of the punctuation) is off for
        # the same "must read as hand-written" reason.
        escape_asterisks=True,
        escape_underscores=False,
        escape_misc=False,
    )


_CONVERTER: Any = None


def _converter() -> Any:
    """The single, reused converter instance (it is stateless between calls)."""
    global _CONVERTER
    if _CONVERTER is None:
        _CONVERTER = _build_converter()
    return _CONVERTER


def _strip_trailing_ws_before_newlines(text: str) -> str:
    """``text`` with trailing spaces/tabs removed from every line that is
    followed by a newline (the last line, which is not, is left alone).

    Replaces the old ``[ \t]+\n`` sub: that pattern is quadratic on a long
    run of trailing spaces/tabs not immediately followed by ``\n`` (every
    position within the run is tried as a greedy-then-backtrack starting
    point before the whole match attempt fails), and `markdown_of_html`
    converts an author's WHOLE document (up to 30 MiB) on every export.
    ``str.rstrip`` per line is exact for the same shape and is linear:
    splitting is one pass, and every line's own trailing run is only ever
    scanned once, by its own ``rstrip``.
    """
    lines = text.split("\n")
    if len(lines) > 1:
        lines[:-1] = [line.rstrip(" \t") for line in lines[:-1]]
    return "\n".join(lines)


def _tidy(markdown: str) -> str:
    """Make converter output look hand-written: no ragged blank-line runs."""
    text = markdown.replace("\r\n", "\n").replace("\r", "\n")
    text = _strip_trailing_ws_before_newlines(text)
    text = _BLANK_RUN_RE.sub("\n\n", text)
    text = text.strip("\n")
    return text + "\n" if text else ""


def markdown_of_html(html: str) -> str | None:
    """Markdown for an HTML document, or ``None`` when that is not possible.

    Deterministic: the same HTML always produces byte-identical Markdown.

    A conversion is always second-best -- a ``<canvas>`` chart or an ``<svg>``
    illustration degrades to a one-line placeholder, and inlined images go the
    same way -- so an author who publishes HTML should hand over their own
    Markdown as ``markdown_source`` instead of relying on this.

    Never raises: any failure (a converter bug, unparsable markup, an empty
    result) is logged and answered with ``None``, and the caller then falls
    back to serving the HTML document itself.
    """
    if not html or not html.strip():
        return None
    try:
        converted = _tidy(_converter().convert(html))
    except Exception:
        logger.exception("HTML→Markdown conversion failed; falling back to HTML")
        return None
    return converted or None


# ---------------------------------------------------------------------------
# Head selection and single-file source export
# ---------------------------------------------------------------------------


def head_source(*, title: str, html: str, markdown_source: str | None) -> tuple[str, str, str, str]:
    """One version as a download: ``(filename, content_type, body, kind)``.

    ``kind`` is one of :data:`SOURCE_ORIGINAL`, :data:`SOURCE_CONVERTED` or
    :data:`SOURCE_NONE`, and is what the route reports in the export
    response header. In precedence order:

    1. the author's own Markdown -- Markdown-authored, or HTML published with
       ``markdown_source`` -- returned **verbatim**, byte for byte;
    2. otherwise Markdown converted from the built HTML;
    3. and only if that conversion fails, the HTML document itself.

    The filename is derived from ``title`` so a browser "Save as" lands on
    something readable.
    """
    stem = slugify(title, fallback=_DEFAULT_SLUG)
    if isinstance(markdown_source, str):
        return f"{stem}.md", _MARKDOWN_CONTENT_TYPE, markdown_source, SOURCE_ORIGINAL
    converted = markdown_of_html(html or "")
    if converted is not None:
        return f"{stem}.md", _MARKDOWN_CONTENT_TYPE, converted, SOURCE_CONVERTED
    return f"{stem}.html", _HTML_CONTENT_TYPE, html or "", SOURCE_NONE
