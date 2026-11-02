"""Links between the pages of one artifact.

Stored Markdown carries ``[label](agnes-page:home)`` or
``[label](agnes-page:ap_<id>)``. When a Markdown document is built with the web
editor on, the renderer turns such a link into one exact marker pair (see
:func:`start_marker` and :data:`END_MARKER`). Nothing else is ever parsed or
rewritten: raw HTML and HTML artifacts are delivered as stored.

At reader delivery, after authorization, a single streaming pass over exactly
that marker pattern resolves each marker against the current state of the same
artifact. A share-link rotation or a trashed page is therefore reflected on the
next read, no stored blob is touched, and an unresolved marker degrades to its
label text. Source reads, ``/raw`` and the Markdown export never reach this
module.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable, Iterator
from typing import Any

HOME = "home"
TARGET = r"home|ap_[0-9a-f]{32}"

_EXACT = re.compile(r"agnes-page:(" + TARGET + ")")
_MARKER = re.compile(
    rb'<a href="agnes-page:(' + TARGET.encode() + rb')" data-agnes-page="\1">|</a><!--/agnes-page-->'
)
END_MARKER = "</a><!--/agnes-page-->"
_HOLD_BACK = 128

Resolve = Callable[[str], "str | None"]


def parse_target(href: str | None) -> str | None:
    if not href:
        return None
    match = _EXACT.fullmatch(href)
    return match.group(1) if match else None


def start_marker(target: str) -> str:
    return f'<a href="agnes-page:{target}" data-agnes-page="{target}">'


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
        if artifact.get("head_version") is None:
            return None
        if target == HOME:
            return self._base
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


def rewrite_stream(iterator: Iterator[bytes], resolve: Resolve) -> Iterator[bytes]:
    def _gen() -> Iterator[bytes]:
        stack: list[bool] = []

        def swap(match: re.Match[bytes]) -> bytes:
            if match.group(1) is not None:
                url = resolve(match.group(1).decode("ascii"))
                stack.append(url is not None)
                if url is None:
                    return b"<span>"
                return b'<a href="' + html.escape(url, quote=True).encode("utf-8") + b'">'
            if not stack:
                return match.group(0)
            return b"</a>" if stack.pop() else b"</span>"

        carry = b""
        try:
            for chunk in iterator:
                data = carry + chunk
                cut = data.find(b"<", max(0, len(data) - _HOLD_BACK))
                if cut == -1:
                    cut = len(data)
                for straddling in _MARKER.finditer(data, max(0, cut - _HOLD_BACK)):
                    if straddling.start() < cut < straddling.end():
                        cut = straddling.start()
                        break
                carry = data[cut:]
                if cut:
                    yield _MARKER.sub(swap, data[:cut])
            if carry:
                yield _MARKER.sub(swap, carry)
        finally:
            close = getattr(iterator, "close", None)
            if callable(close):
                close()

    return _gen()


def rewrite_text(text: str, resolve: Resolve) -> str:
    return b"".join(rewrite_stream(iter([text.encode("utf-8")]), resolve)).decode("utf-8")
