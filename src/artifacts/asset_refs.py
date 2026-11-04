from __future__ import annotations

import codecs
import html as html_lib
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any

from src.artifacts.errors import UnknownAsset

PREFIX = "agnes-asset:"
HASH = re.compile(r"[0-9a-f]{64}")
POSITIONS = frozenset(
    {
        ("img", "src"),
        ("a", "href"),
        ("video", "src"),
        ("video", "poster"),
        ("audio", "src"),
        ("source", "src"),
    }
)
TAGS = frozenset(tag for tag, _ in POSITIONS)
_HINT = re.compile(r"asset|&", re.IGNORECASE)
MARKER_TEXT = re.compile(r"agnes-asset:([0-9a-f]{64})")
MAX_MARKERS = 200


@dataclass(frozen=True)
class Tag:
    start: int
    length: int
    name: str
    attrs: tuple[tuple[str, str | None], ...]
    selfclosing: bool


def hash_of(value: str | None, *, strict: bool = False) -> str | None:
    if value is None:
        return None
    text = value.strip()
    if text[: len(PREFIX)].lower() != PREFIX:
        return None
    rest = text[len(PREFIX) :]
    if text[: len(PREFIX)] == PREFIX and HASH.fullmatch(rest):
        return rest
    if strict:
        raise UnknownAsset(
            "an asset reference is not agnes-asset: followed by 64 lowercase hexadecimal characters",
            hint="copy the marker exactly as the upload returned it",
        )
    return None


class _Scanner(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._starts = [0]
        self.fed = 0
        self.consumed = 0
        self.tags: list[Tag] = []

    def add(self, text: str) -> None:
        position = text.find("\n")
        while position != -1:
            self._starts.append(self.fed + position + 1)
            position = text.find("\n", position + 1)
        self.fed += len(text)
        self.feed(text)

    def _mark(self) -> None:
        line, column = self.getpos()
        if line - 1 < len(self._starts):
            self.consumed = self._starts[line - 1] + column

    def handle_data(self, data: str) -> None:
        self._mark()

    def handle_endtag(self, tag: str) -> None:
        self._mark()

    def handle_comment(self, data: str) -> None:
        self._mark()

    def handle_decl(self, decl: str) -> None:
        self._mark()

    def handle_pi(self, data: str) -> None:
        self._mark()

    def unknown_decl(self, data: str) -> None:
        self._mark()

    def _take(self, name: str, attrs: list[tuple[str, str | None]], selfclosing: bool) -> None:
        if name not in TAGS:
            return
        if not any((name, key) in POSITIONS and value is not None and PREFIX in value.lower() for key, value in attrs):
            return
        raw = self.get_starttag_text()
        line, column = self.getpos()
        if raw is None or line - 1 >= len(self._starts):
            return
        self.tags.append(Tag(self._starts[line - 1] + column, len(raw), name, tuple(attrs), selfclosing))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._mark()
        self._take(tag, attrs, False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._mark()
        self._take(tag, attrs, True)


def scan(text: str) -> list[Tag]:
    if not _HINT.search(text):
        return []
    scanner = _Scanner()
    scanner.add(text)
    scanner.close()
    return [tag for tag in scanner.tags if text.startswith("<", tag.start)]


def extract(html: str, *, strict: bool = True, limit: int | None = MAX_MARKERS) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for tag in scan(html):
        for key, value in tag.attrs:
            if (tag.name, key) not in POSITIONS:
                continue
            ref = hash_of(value, strict=strict)
            if ref is not None and ref not in seen:
                seen.add(ref)
                found.append(ref)
    if limit is not None and len(found) > limit:
        raise UnknownAsset(
            f"the content references more than {limit} distinct assets",
            hint="split the document into pages",
        )
    return found


def _render(tag: Tag, attrs: list[tuple[str, str | None]]) -> str:
    parts = [tag.name]
    for key, value in attrs:
        parts.append(key if value is None else f'{key}="{html_lib.escape(value, quote=True)}"')
    return "<" + " ".join(parts) + (" />" if tag.selfclosing else ">")


def _rewritten(tag: Tag, resolve: Callable[[str], str | None]) -> str | None:
    changed = False
    attrs: list[tuple[str, str | None]] = []
    for key, value in tag.attrs:
        if (tag.name, key) in POSITIONS:
            ref = hash_of(value)
            url = resolve(ref) if ref is not None else None
            if url is not None:
                value = url
                changed = True
        attrs.append((key, value))
    return _render(tag, attrs) if changed else None


class _Rewriter:
    def __init__(self, resolve: Callable[[str], str | None]) -> None:
        self._resolve = resolve
        self._scanner = _Scanner()
        self._buffer = ""
        self._base = 0

    def push(self, text: str) -> str:
        self._buffer += text
        self._scanner.add(text)
        return self._emit(self._scanner.consumed)

    def finish(self) -> str:
        self._scanner.close()
        return self._emit(self._scanner.fed)

    def _emit(self, limit: int) -> str:
        out: list[str] = []
        position = self._base
        kept: list[Tag] = []
        for tag in self._scanner.tags:
            if tag.start + tag.length > limit:
                kept.append(tag)
                continue
            replacement = _rewritten(tag, self._resolve)
            if replacement is None or tag.start < position:
                continue
            out.append(self._buffer[position - self._base : tag.start - self._base])
            out.append(replacement)
            position = tag.start + tag.length
        self._scanner.tags[:] = kept
        out.append(self._buffer[position - self._base : limit - self._base])
        self._buffer = self._buffer[limit - self._base :]
        self._base = limit
        return "".join(out)


def rewrite(html: str, resolve: Callable[[str], str | None]) -> str:
    rewriter = _Rewriter(resolve)
    return rewriter.push(html) + rewriter.finish()


def rewrite_stream(chunks: Iterator[bytes], resolve: Callable[[str], str | None]) -> Iterator[bytes]:
    def generate() -> Iterator[bytes]:
        decoder = codecs.getincrementaldecoder("utf-8")(errors="surrogateescape")
        rewriter = _Rewriter(resolve)
        try:
            for chunk in chunks:
                text = rewriter.push(decoder.decode(chunk))
                if text:
                    yield text.encode("utf-8", "surrogateescape")
            text = rewriter.push(decoder.decode(b"", final=True)) + rewriter.finish()
            if text:
                yield text.encode("utf-8", "surrogateescape")
        finally:
            close = getattr(chunks, "close", None)
            if callable(close):
                close()

    return generate()


def markers_in(text: str) -> list[str]:
    seen: dict[str, None] = {}
    for match in MARKER_TEXT.finditer(text):
        seen.setdefault(match.group(1), None)
        if len(seen) >= MAX_MARKERS:
            break
    return list(seen)


def switch_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_knowledge_spaces"))


def assets_repo() -> Any:
    from src.repositories import artifact_assets_repo
    from src.repository_errors import RequiresPostgresBackend

    try:
        return artifact_assets_repo()
    except RequiresPostgresBackend:
        return None


@dataclass(frozen=True)
class AssetRefs:
    hashes: tuple[str, ...]


def prepare(artifact_id: str, compiled_html: str | None) -> AssetRefs | None:
    if not switch_on():
        return None
    if not compiled_html:
        return AssetRefs(())
    hashes = extract(compiled_html)
    if hashes:
        repo = assets_repo()
        missing = repo.not_ready(artifact_id, hashes) if repo is not None else hashes
        if missing:
            raise UnknownAsset(
                f"the content references an asset that is not stored or not ready: {missing[0][:12]}",
                hint="upload the file first, then publish again",
            )
    return AssetRefs(tuple(hashes))


def record(conn: Any, artifact_id: str, page_id: str, revision: int, refs: AssetRefs | None) -> None:
    repo = assets_repo() if refs is not None else None
    if refs is None or repo is None:
        return
    repo.sync_holder(conn, artifact_id, "revision", page_id, revision, list(refs.hashes), strict=True)


def draft_hashes(markdown: str | None) -> list[str] | None:
    if markdown is None or not switch_on():
        return None
    if not _HINT.search(markdown):
        return []
    from src.artifacts.builder import make_markdown

    try:
        return extract(make_markdown(math=True).render(markdown), strict=False, limit=None)
    except RecursionError:
        return None


def sync_draft(conn: Any, artifact_id: str | None, working_copy_id: str, hashes: list[str] | None) -> None:
    repo = assets_repo() if artifact_id is not None and hashes is not None else None
    if repo is None or artifact_id is None or hashes is None:
        return
    repo.sync_holder(conn, artifact_id, "working_copy", working_copy_id, 0, hashes, strict=False)


def release_draft(conn: Any, artifact_id: str | None, working_copy_id: str) -> None:
    repo = assets_repo() if artifact_id is not None else None
    if repo is None or artifact_id is None:
        return
    repo.release_holder(conn, artifact_id, "working_copy", working_copy_id, None)
