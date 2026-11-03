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


_COLON = r"(?::|\\:|&#0*58;|&#[xX]0*3[aA];|&colon;)"
_CANDIDATE = re.compile(r"(?<![\w:/.-])agnes-page" + _COLON + "(" + TARGET + r")(?=[\s)>\]]|$)")
_MARKED = re.compile(r"agnes-page:m(\d+)")
_INLINE_TAIL = re.compile(
    r"""[>]?(?:\s+(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\((?:[^()\\]|\\.)*\)))?\s*\)"""
)


def _signature(md: Any, markdown: str) -> list[list[Any]]:
    out: list[list[Any]] = []

    def visit(token: Any) -> None:
        attrs = tuple(sorted((k, str(v)) for k, v in (token.attrs or {}).items() if k != "href"))
        href = str(token.attrGet("href") or "") if token.type == "link_open" else None
        content = "" if token.type == "inline" else token.content
        out.append([token.type, content, token.markup, attrs, href])
        for child in token.children or ():
            visit(child)

    for block in md.parse(markdown):
        visit(block)
    return out


def _coalesce(entries: list[list[Any]]) -> list[tuple]:
    merged: list[list[Any]] = []
    for entry in entries:
        if merged and entry[0] == "text" and merged[-1][0] == "text":
            merged[-1] = [*merged[-1][:1], merged[-1][1] + entry[1], *merged[-1][2:]]
        else:
            merged.append(list(entry))
    return [tuple(e) for e in merged]


def _expected(before: list[list[Any]], actions: dict[int, tuple], md: Any) -> list[tuple]:
    out: list[list[Any]] = []
    index = -1
    skipping = False
    drop_close = False
    for entry in before:
        if skipping:
            if entry[0] == "link_close":
                skipping = False
                out.append([entry[0], entry[1], "", entry[3], entry[4]])
            continue
        if entry[0] == "link_open":
            index += 1
            action = actions.get(index)
            if action is None:
                out.append(entry)
            elif action[0] == "href":
                out.append([*entry[:4], md.normalizeLink(action[1])])
            elif action[0] == "auto":
                out.append([entry[0], entry[1], "", entry[3], md.normalizeLink(action[1])])
                out.append(["text", action[2], "", (), None])
                skipping = True
            else:
                drop_close = True
            continue
        if entry[0] == "link_close" and drop_close:
            drop_close = False
            continue
        out.append(entry)
    return _coalesce(out)


def _link_start(text: str, close: int) -> int | None:
    depth = 1
    j = close - 1
    while j >= 0:
        ch = text[j]
        slashes = 0
        k = j - 1
        while k >= 0 and text[k] == "\\":
            slashes += 1
            k -= 1
        if slashes % 2 == 0:
            if ch == "]":
                depth += 1
            elif ch == "[":
                depth -= 1
                if depth == 0:
                    return j
        j -= 1
    return None


class Rewrite:
    def __init__(self, text: str, rewritten: list[str], left: list[str]) -> None:
        self.text = text
        self.rewritten = rewritten
        self.left = left


def rewrite_markdown(
    markdown: str,
    destination: Callable[[str], str | None],
    *,
    math: bool | None = None,
    strip_unresolved: bool = False,
) -> Rewrite:
    from app.switches import switch_value
    from src.artifacts.builder import make_markdown

    if math is None:
        math = bool(switch_value("artifact_web_editor"))
    candidates = list(_CANDIDATE.finditer(markdown))
    if not candidates:
        return Rewrite(markdown, [], [])
    md = make_markdown(math=math)
    before = _signature(md, markdown)
    before_links = [e for e in before if e[0] == "link_open"]
    page_links = [parse_target(str(e[4])) for e in before_links]
    everything = sorted({t for t in page_links if t})
    if not everything:
        return Rewrite(markdown, [], [])
    marked = []
    cursor = 0
    for k, m in enumerate(candidates):
        marked.append(markdown[cursor : m.start()])
        marked.append(f"agnes-page:m{k}")
        cursor = m.end()
    marked.append(markdown[cursor:])
    marker_links = [e for e in _signature(md, "".join(marked)) if e[0] == "link_open"]
    if len(marker_links) != len(before_links):
        return Rewrite(markdown, [], everything)

    cache: dict[str, str | None] = {}

    def dest_of(target: str) -> str | None:
        if target not in cache:
            cache[target] = destination(target)
        return cache[target]

    located: dict[int, int] = {}
    link_candidate: dict[int, int] = {}
    for i, entry in enumerate(marker_links):
        found = _MARKED.fullmatch(str(entry[4]))
        if found:
            k = int(found.group(1))
            link_candidate[i] = k
            located.setdefault(k, i)
        elif page_links[i] and dest_of(page_links[i]) is not None:
            return Rewrite(markdown, [], everything)

    edits: dict[int, tuple[int, int, str]] = {}
    strips: set[int] = set()
    autos: dict[int, str] = {}
    for k in located:
        m = candidates[k]
        target = m.group(1)
        dest = dest_of(target)
        before_two = markdown[max(0, m.start() - 2) : m.start()]
        before_three = markdown[max(0, m.start() - 3) : m.start()]
        inline = before_two == "](" or before_three == "](<"
        autolink = (not inline) and markdown[m.start() - 1 : m.start()] == "<" and markdown[m.end() : m.end() + 1] == ">"
        if dest is not None:
            if autolink:
                edits[k] = (m.start() - 1, m.end() + 1, f"[{dest}]({dest})")
                autos[k] = dest
            else:
                edits[k] = (m.start(), m.end(), dest)
        elif strip_unresolved and autolink:
            edits[k] = (m.start() - 1, m.end() + 1, markdown[m.start() : m.end()])
            strips.add(k)
        elif strip_unresolved and inline:
            close = m.start() - (2 if before_two == "](" else 3)
            start = _link_start(markdown, close)
            tail = _INLINE_TAIL.match(markdown, m.end())
            if start is not None and tail is not None:
                edits[k] = (start, tail.end(), markdown[start + 1 : close])
                strips.add(k)

    def build(use: dict[int, tuple[int, int, str]]) -> str | None:
        out = []
        pos = 0
        for start, end, text in sorted(use.values()):
            if start < pos:
                return None
            out.append(markdown[pos:start])
            out.append(text)
            pos = end
        out.append(markdown[pos:])
        return "".join(out)

    def attempt(use_strips: bool) -> Rewrite | None:
        use = {k: v for k, v in edits.items() if use_strips or k not in strips}
        text = build(use)
        if text is None:
            return None
        actions: dict[int, tuple] = {}
        for i, k in link_candidate.items():
            if k not in use:
                continue
            dest = dest_of(candidates[k].group(1))
            if k in strips:
                actions[i] = ("strip",)
            elif k in autos:
                actions[i] = ("auto", dest, dest)
            else:
                actions[i] = ("href", dest)
        if _coalesce(_signature(md, text)) != _expected(before, actions, md):
            return None
        done = sorted({page_links[i] for i in actions if actions[i][0] != "strip"})
        left = sorted(set(everything) - set(done))
        return Rewrite(text, done, left)

    result = attempt(True)
    if result is None and strips:
        result = attempt(False)
    return result or Rewrite(markdown, [], everything)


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
    return rewrite_markdown(markdown, resolver, strip_unresolved=True).text


def describe_links(artifact: dict, service: Any, markdown: str, *, detailed: bool = False) -> list[dict[str, Any]]:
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
        page = repo.get(artifact["id"], ref.canonical_id)
        if page is None:
            described.append(entry)
            continue
        if page.get("trashed_at") is not None:
            status = "trashed"
        else:
            version = repo.version(ref.canonical_id, int(page["head_version"])) if page.get("head_version") else None
            status = "resolved" if version is not None and version.get("state") == "live" else "unpublished"
        if status == "resolved":
            entry.update(resolved_page_id=ref.canonical_id, status="resolved", url=resolver(target))
        elif detailed:
            entry.update(resolved_page_id=ref.canonical_id, status=status)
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
