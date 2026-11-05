from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any

from src.artifacts.errors import StoreUnavailable, UnknownAsset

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
    name: str
    raw: str
    attrs: tuple[tuple[str, str | None], ...]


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
        self.tags: list[Tag] = []

    def _take(self, name: str, attrs: list[tuple[str, str | None]]) -> None:
        if name not in TAGS:
            return
        if not any((name, key) in POSITIONS and value is not None and PREFIX in value.lower() for key, value in attrs):
            return
        self.tags.append(Tag(name, self.get_starttag_text() or "", tuple(attrs)))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._take(tag, attrs)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._take(tag, attrs)


_ATTRIBUTE = re.compile(r"([^\s\"'<>/=]+)(?:\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s\"'=<>`]+))?")


def raw_values(tag: Tag, key: str) -> list[str]:
    found: list[str] = []
    for match in _ATTRIBUTE.finditer(tag.raw, 1 + len(tag.name)):
        value = match.group(2)
        if match.group(1).lower() == key and value is not None:
            found.append(value[1:-1] if value[0] in "\"'" else value)
    return [v.strip() for v in found]


def scan(text: str) -> list[Tag]:
    if not _HINT.search(text):
        return []
    scanner = _Scanner()
    scanner.feed(text)
    scanner.close()
    return scanner.tags


def extract(html: str, *, strict: bool = True, limit: int | None = MAX_MARKERS) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for tag in scan(html):
        for key, value in tag.attrs:
            if (tag.name, key) not in POSITIONS:
                continue
            ref = hash_of(value, strict=strict)
            if ref is None:
                continue
            if strict and PREFIX + ref not in raw_values(tag, key):
                raise UnknownAsset(
                    "an asset marker must be spelled literally, not with character references",
                    hint="write agnes-asset:<hash> exactly as the upload returned it",
                )
            if ref not in seen:
                seen.add(ref)
                found.append(ref)
    if limit is not None and len(found) > limit:
        raise UnknownAsset(
            f"the content references more than {limit} distinct assets",
            hint="split the document into pages",
        )
    return found


_LITERAL = re.compile(rb"agnes-asset:([0-9a-f]{64})")
_MARKER_BYTES = len(PREFIX) + 64


def _substitute(data: bytes, limit: int, resolve: Callable[[str], str | None]) -> tuple[bytes, int]:
    out: list[bytes] = []
    position = 0
    for match in _LITERAL.finditer(data):
        if match.start() >= limit:
            break
        limit = max(limit, match.end())
        url = resolve(match.group(1).decode("ascii"))
        if url is None:
            continue
        out.append(data[position : match.start()])
        out.append(url.encode("ascii"))
        position = match.end()
    out.append(data[position:limit])
    return b"".join(out), limit


def rewrite_stream(chunks: Iterator[bytes], resolve: Callable[[str], str | None]) -> Iterator[bytes]:
    def generate() -> Iterator[bytes]:
        carry = b""
        try:
            for chunk in chunks:
                data = carry + chunk
                done, limit = _substitute(data, max(len(data) - (_MARKER_BYTES - 1), 0), resolve)
                carry = data[limit:]
                if done:
                    yield done
            done, _ = _substitute(carry, len(carry), resolve)
            if done:
                yield done
        finally:
            close = getattr(chunks, "close", None)
            if callable(close):
                close()

    return generate()


def _destinations(tokens: Any, pattern: re.Pattern[str]) -> set[int]:
    found: set[int] = set()
    for token in tokens:
        if token.type in ("link_open", "image") and token.markup != "autolink":
            value = token.attrGet("href" if token.type == "link_open" else "src")
            match = pattern.fullmatch(str(value or ""))
            if match:
                found.add(int(match.group(1)))
        if token.type in ("html_block", "html_inline"):
            for tag in scan(token.content):
                for key, value in tag.attrs:
                    match = pattern.fullmatch((value or "").strip()) if (tag.name, key) in POSITIONS else None
                    if match:
                        found.add(int(match.group(1)))
        if token.children:
            found |= _destinations(token.children, pattern)
    return found


def rewrite_markdown(text: str, resolve: Callable[[str], str | None]) -> str:
    if PREFIX not in text:
        return text
    import uuid

    from app.switches import switch_value
    from src.artifacts.builder import make_markdown

    matches = list(MARKER_TEXT.finditer(text))
    if not matches:
        return text
    nonce = uuid.uuid4().hex
    while nonce in text:
        nonce = uuid.uuid4().hex
    marked: list[str] = []
    cursor = 0
    for index, match in enumerate(matches):
        marked.append(text[cursor : match.start()])
        marked.append(f"{PREFIX}rw-{nonce}-{index}")
        cursor = match.end()
    marked.append(text[cursor:])
    pattern = re.compile(re.escape(f"{PREFIX}rw-{nonce}-") + r"(\d+)")
    real = _destinations(make_markdown(math=bool(switch_value("artifact_web_editor"))).parse("".join(marked)), pattern)
    out: list[str] = []
    cursor = 0
    for index, match in enumerate(matches):
        out.append(text[cursor : match.start()])
        url = resolve(match.group(1)) if index in real else None
        out.append(url or match.group(0))
        cursor = match.end()
    out.append(text[cursor:])
    return "".join(out)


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


MediaLookup = Callable[[Sequence[str]], Mapping[str, str]]


def media_lookup(artifact_id: str | None) -> MediaLookup | None:
    if not artifact_id or not switch_on():
        return None
    repo = assets_repo()
    if repo is None:
        return None

    def lookup(hashes: Sequence[str]) -> Mapping[str, str]:
        try:
            return repo.ready_media_classes(str(artifact_id), list(hashes))
        except Exception as exc:
            raise StoreUnavailable(
                "the media files of this artifact could not be checked, so nothing was published",
                hint="try again shortly",
            ) from exc

    return lookup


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
