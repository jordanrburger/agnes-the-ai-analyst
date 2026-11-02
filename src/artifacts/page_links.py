"""Links between the pages of one artifact.

Stored Markdown carries ``[label](agnes-page:home)`` or
``[label](agnes-page:ap_<id>)``. This module is the single parser and the
single resolver for that form. Reader HTML is rewritten at delivery time, after
authorization, so a share-link rotation or a trashed page is reflected on the
next read and no stored blob is ever touched. Source reads, ``/raw`` and the
Markdown export keep the canonical text verbatim and never reach this module.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable, Iterator
from html.parser import HTMLParser
from typing import Any

SCHEME = "agnes-page:"
HOME = "home"

_EXACT = re.compile(r"agnes-page:(home|ap_[0-9a-f]{32})")
_STRIPPED = re.compile(r"[\t\n\r]")
_LEADING = "".join(chr(c) for c in range(0x21))
_MARKERS = (b"agnes", b"&#", b"&colon", b"&hyphen")

Resolve = Callable[[str], "str | None"]


def parse_target(href: str | None) -> str | None:
    if not href:
        return None
    match = _EXACT.fullmatch(href)
    return match.group(1) if match else None


def is_page_link(href: str | None) -> bool:
    if not href:
        return False
    cleaned = _STRIPPED.sub("", href).lstrip(_LEADING)
    return cleaned.lower().startswith(SCHEME)


class PageLinkResolver:
    def __init__(self, artifact: dict | None, *, base_url: str | None) -> None:
        self._artifact = artifact
        self._base = (base_url or "").rstrip("/") or None
        self._seen: dict[str, str | None] = {}

    def __call__(self, target: str) -> str | None:
        if target not in self._seen:
            self._seen[target] = self._resolve(target)
        return self._seen[target]

    def _resolve(self, target: str) -> str | None:
        artifact = self._artifact
        if artifact is None or not self._base or not artifact.get("share_id"):
            return None
        if target == HOME:
            return self._base if artifact.get("head_version") is not None else None
        from src.artifacts.collections import reader_enabled

        if not reader_enabled():
            return None
        from src.repositories import artifact_pages_repo

        repo = artifact_pages_repo()
        page = repo.get(artifact["id"], target)
        if page is None or page.get("trashed_at") is not None or page.get("head_version") is None:
            return None
        version = repo.version(target, int(page["head_version"]))
        if version is None or version.get("state") != "live":
            return None
        return f"{self._base}/pages/{target}"


def resolver_for(artifact: dict | None, service: Any) -> PageLinkResolver:
    base = None
    if artifact is not None:
        base = service.reader_urls(artifact).get("url")
    return PageLinkResolver(artifact, base_url=base)


def feature_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_web_editor"))


class _Collector(HTMLParser):
    def __init__(self, text: str) -> None:
        super().__init__(convert_charrefs=True)
        self.text = text
        self.starts = [0]
        for index, char in enumerate(text):
            if char == "\n":
                self.starts.append(index + 1)
        self.edits: list[list[Any]] = []
        self._open: list[Any] | None = None

    def _offset(self) -> int:
        line, column = self.getpos()
        return self.starts[line - 1] + column

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, closed=True)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, closed=False)

    def _start(self, tag: str, attrs: list[tuple[str, str | None]], *, closed: bool) -> None:
        if tag == "a":
            self._open = None
        if tag not in ("a", "area"):
            return
        href = next((value for name, value in attrs if name == "href"), None)
        if not is_page_link(href):
            return
        raw = self.get_starttag_text() or ""
        edit: list[Any] = [tag, self._offset(), len(raw), attrs, href, None]
        self.edits.append(edit)
        if tag == "a" and not closed:
            self._open = edit

    def handle_endtag(self, tag: str) -> None:
        if tag != "a" or self._open is None:
            return
        offset = self._offset()
        end = self.text.find(">", offset)
        if end != -1:
            self._open[5] = (offset, end + 1 - offset)
        self._open = None


def _start_tag(tag: str, attrs: list[tuple[str, str | None]], url: str) -> str:
    parts = [f"<{tag}"]
    for name, value in attrs:
        if name == "href":
            value = url
        parts.append(f" {name}" if value is None else f' {name}="{html.escape(value, quote=True)}"')
    parts.append(">")
    return "".join(parts)


def rewrite(text: str, resolve: Resolve) -> str:
    collector = _Collector(text)
    collector.feed(text)
    collector.close()
    if not collector.edits:
        return text
    spans: list[tuple[int, int, str]] = []
    for tag, offset, length, attrs, href, end in collector.edits:
        target = parse_target(href)
        url = resolve(target) if target else None
        if tag == "area":
            spans.append((offset, length, _start_tag(tag, [a for a in attrs if a[0] != "href"], "")))
        elif url:
            spans.append((offset, length, _start_tag(tag, attrs, url)))
        else:
            spans.append((offset, length, ""))
            if end is not None:
                spans.append((end[0], end[1], ""))
    out: list[str] = []
    cursor = 0
    for offset, length, replacement in sorted(spans):
        out.append(text[cursor:offset])
        out.append(replacement)
        cursor = offset + length
    out.append(text[cursor:])
    return "".join(out)


def rewrite_bytes(data: bytes, resolve: Resolve) -> bytes:
    lowered = data.lower()
    if not any(marker in lowered for marker in _MARKERS):
        return data
    text = data.decode("utf-8", errors="surrogateescape")
    return rewrite(text, resolve).encode("utf-8", errors="surrogateescape")


def resolve_stream(iterator: Iterator[bytes], resolver: Resolve) -> Iterator[bytes]:
    def _gen() -> Iterator[bytes]:
        try:
            data = b"".join(iterator)
            yield rewrite_bytes(data, resolver)
        finally:
            close = getattr(iterator, "close", None)
            if callable(close):
                close()

    return _gen()
