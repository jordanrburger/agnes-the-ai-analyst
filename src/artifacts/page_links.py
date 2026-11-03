from __future__ import annotations

import html
import itertools
import re
import secrets
from collections.abc import Callable, Iterator
from typing import Any

HOME = "home"
TARGET = r"home|ap_[0-9a-f]{32}"

_EXACT = re.compile(r"agnes-page:(" + TARGET + ")")
_NONCE_META = re.compile(rb'<meta name="agnes-page-links" content="([0-9a-f]{16})">')
_HEAD_BYTES = 16384
_MAX_TITLE_CHARS = 200
_HOLD_BACK = 2048


def new_nonce(source: str) -> str:
    nonce = secrets.token_hex(8)
    while nonce in source:
        nonce = secrets.token_hex(8)
    return nonce


def start_marker(target: str, nonce: str, title: str | None = None) -> str:
    if title and len(title) > _MAX_TITLE_CHARS:
        title = title[: _MAX_TITLE_CHARS - 1] + "\u2026"
    escaped = html.escape(title, quote=True) if title else ""
    attr = f' title="{escaped}"' if escaped else ""
    return f'<a href="agnes-page:{target}" data-agnes-page="{target}" data-agnes-n="{nonce}"{attr}>'


def end_marker(nonce: str) -> str:
    return f"</a><!--/agnes-page:{nonce}-->"


def _marker_pattern(nonce: str) -> re.Pattern[bytes]:
    token = re.escape(nonce.encode("ascii"))
    return re.compile(
        rb'<a href="agnes-page:('
        + TARGET.encode()
        + rb')" data-agnes-page="\1" data-agnes-n="'
        + token
        + rb'"(?: title="([^"<>]*)")?>|</a><!--/agnes-page:'
        + token
        + rb"-->"
    )


Resolve = Callable[[str], "str | None"]


def parse_target(href: str | None) -> str | None:
    if not href:
        return None
    match = _EXACT.fullmatch(href)
    return match.group(1) if match else None


def extract_targets(markdown: str, *, math: bool | None = None) -> list[str]:
    from app.switches import switch_value
    from src.artifacts.builder import make_markdown

    if math is None:
        math = bool(switch_value("artifact_web_editor"))
    found: list[str] = []
    for block in make_markdown(math=math).parse(markdown):
        for child in block.children or ():
            if child.type == "link_open":
                target = parse_target(str(child.attrGet("href") or ""))
                if target and target not in found:
                    found.append(target)
    return found


_CANDIDATE = re.compile(r"(?<![\w:/.-])agnes-page:(" + TARGET + r")(?=[\s)>\]]|$)")
_MAX_CANDIDATES = 400


def _signature(md: Any, markdown: str) -> list[tuple]:
    out: list[tuple] = []

    def visit(token: Any) -> None:
        attrs = tuple(sorted((k, str(v)) for k, v in (token.attrs or {}).items() if k != "href"))
        href = str(token.attrGet("href") or "") if token.type == "link_open" else None
        content = "" if token.type == "inline" else token.content
        out.append((token.type, content, token.markup, attrs, href))
        for child in token.children or ():
            visit(child)

    for block in md.parse(markdown):
        visit(block)
    return out


def _only_page_hrefs_changed(before: list[tuple], after: list[tuple], md: Any, destinations: dict[str, str]) -> bool:
    if len(before) != len(after):
        return False
    changed = 0
    for old, new in zip(before, after):
        if old[:4] == new[:4] and old[4] == new[4]:
            continue
        if old[:4] != new[:4] or old[0] != "link_open":
            return False
        target = parse_target(old[4])
        if target is None or target not in destinations or new[4] != md.normalizeLink(destinations[target]):
            return False
        changed += 1
    return changed > 0


def rewrite_markdown(
    markdown: str, destination: Callable[[str], str | None], *, math: bool | None = None
) -> tuple[str, list[str]]:
    from app.switches import switch_value
    from src.artifacts.builder import make_markdown

    if math is None:
        math = bool(switch_value("artifact_web_editor"))
    candidates = [m for m in _CANDIDATE.finditer(markdown)]
    if not candidates or len(candidates) > _MAX_CANDIDATES:
        return markdown, []
    md = make_markdown(math=math)
    destinations: dict[str, str] = {}
    for match in candidates:
        target = match.group(1)
        if target not in destinations:
            dest = destination(target)
            if dest is not None:
                destinations[target] = dest
    chosen = [m for m in candidates if m.group(1) in destinations]
    if not chosen:
        return markdown, []

    def apply(matches: list[re.Match[str]]) -> str:
        out = markdown
        for m in sorted(matches, key=lambda x: x.start(), reverse=True):
            out = out[: m.start()] + destinations[m.group(1)] + out[m.end() :]
        return out

    before = _signature(md, markdown)
    result = apply(chosen)
    if _only_page_hrefs_changed(before, _signature(md, result), md, destinations):
        return result, sorted({m.group(1) for m in chosen})
    accepted: list[re.Match[str]] = []
    for match in chosen:
        trial = apply([match])
        if _only_page_hrefs_changed(before, _signature(md, trial), md, destinations):
            accepted.append(match)
    if not accepted:
        return markdown, []
    result = apply(accepted)
    if not _only_page_hrefs_changed(before, _signature(md, result), md, destinations):
        return markdown, []
    return result, sorted({m.group(1) for m in accepted})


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
        from src.artifacts.errors import NotFound
        from src.artifacts.pages import resolve_page
        from src.repositories import artifact_pages_repo

        try:
            ref = resolve_page(artifact["id"], target, verify=False)
        except NotFound:
            return None
        if ref.is_home:
            return self._base
        from src.artifacts.spaces import reader_enabled

        if not reader_enabled():
            return None
        repo = artifact_pages_repo()
        try:
            ref = resolve_page(artifact["id"], target, repo=repo)
        except NotFound:
            return None
        if ref.is_home:
            return self._base
        target = ref.canonical_id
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


def rewrite_for_reader(markdown: str, artifact: dict | None, service: Any) -> str:
    from app.artifacts.knowledge import enabled

    if artifact is None or "agnes-page:" not in markdown or not enabled():
        return markdown
    resolver = resolver_for(artifact, service)
    return rewrite_markdown(markdown, resolver)[0]


def describe_links(artifact: dict, service: Any, markdown: str) -> list[dict[str, Any]]:
    from src.artifacts.errors import NotFound
    from src.artifacts.pages import resolve_page
    from src.repositories import artifact_pages_repo

    resolver = resolver_for(artifact, service)
    repo = artifact_pages_repo()
    described: list[dict[str, Any]] = []
    for target in extract_targets(markdown):
        entry: dict[str, Any] = {"target": target, "resolved_page_id": None, "url": None, "status": "unknown"}
        try:
            ref = resolve_page(artifact["id"], target, repo=repo)
        except NotFound:
            described.append(entry)
            continue
        if ref.is_home:
            entry.update(resolved_page_id="home", url=resolver(target), status="resolved")
            described.append(entry)
            continue
        entry["resolved_page_id"] = ref.canonical_id
        page = repo.get(artifact["id"], ref.canonical_id)
        if page is None:
            entry["resolved_page_id"] = None
        elif page.get("trashed_at") is not None:
            entry["status"] = "trashed"
        else:
            version = repo.version(ref.canonical_id, int(page["head_version"])) if page.get("head_version") else None
            if version is None or version.get("state") != "live":
                entry["status"] = "unpublished"
            else:
                entry.update(status="resolved", url=resolver(target))
        described.append(entry)
    return described


def rewrite_stream(iterator: Iterator[bytes], resolve: Resolve) -> Iterator[bytes]:
    def _gen() -> Iterator[bytes]:
        stack: list[bool] = []
        head: list[bytes] = []
        size = 0
        try:
            prefix = b""
            for chunk in iterator:
                head.append(chunk)
                size += len(chunk)
                prefix = b"".join(head)
                if size >= _HEAD_BYTES or b"</head>" in prefix.lower() or _NONCE_META.search(prefix):
                    break
            found = _NONCE_META.search(prefix[:_HEAD_BYTES])
            if found is None:
                if prefix:
                    yield prefix
                yield from iterator
                return
            marker = _marker_pattern(found.group(1).decode("ascii"))

            def swap(match: re.Match[bytes]) -> bytes:
                if match.group(1) is not None:
                    url = resolve(match.group(1).decode("ascii"))
                    stack.append(url is not None)
                    title = b"" if match.group(2) is None else b' title="' + match.group(2) + b'"'
                    if url is None:
                        return b"<span" + title + b">"
                    return b'<a href="' + html.escape(url, quote=True).encode("utf-8") + b'"' + title + b">"
                if not stack:
                    return match.group(0)
                return b"</a>" if stack.pop() else b"</span>"

            carry = b""
            for chunk in itertools.chain([prefix], iterator):
                data = carry + chunk
                cut = data.find(b"<", max(0, len(data) - _HOLD_BACK))
                if cut == -1:
                    cut = len(data)
                for straddling in marker.finditer(data, max(0, cut - _HOLD_BACK)):
                    if straddling.start() < cut < straddling.end():
                        cut = straddling.start()
                        break
                carry = data[cut:]
                if cut:
                    yield marker.sub(swap, data[:cut])
            if carry:
                yield marker.sub(swap, carry)
        finally:
            close = getattr(iterator, "close", None)
            if callable(close):
                close()

    return _gen()


def rewrite_text(text: str, resolve: Resolve) -> str:
    return b"".join(rewrite_stream(iter([text.encode("utf-8")]), resolve)).decode("utf-8")
