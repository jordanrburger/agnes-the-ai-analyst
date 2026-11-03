from __future__ import annotations

import html
import itertools
import re
import secrets
import uuid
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


INLINE_BUDGET_CHARS = 512_000


def extract_bounded(
    markdown: str, *, math: bool | None = None, limit: int | None = None, budget: int = INLINE_BUDGET_CHARS
) -> tuple[list[str], bool]:
    from markdown_it.rules_core import StateCore

    from app.switches import switch_value
    from src.artifacts.builder import make_markdown

    if math is None:
        math = bool(switch_value("artifact_web_editor"))
    md = make_markdown(math=math)
    state = StateCore(markdown, md, {})
    for rule in md.core.ruler.getRules(""):
        if rule.__name__ in ("normalize", "block"):
            rule(state)
    found: list[str] = []
    seen: set[str] = set()
    spent = 0
    for token in state.tokens:
        if token.type != "inline":
            continue
        content = token.content
        if spent + len(content) > budget:
            return found, True
        spent += len(content)
        children: list = []
        md.inline.parse(content, md, state.env, children)
        for child in children:
            if child.type == "link_open":
                target = parse_target(str(child.attrGet("href") or ""))
                if target and target not in seen:
                    seen.add(target)
                    found.append(target)
                    if limit is not None and len(found) >= limit:
                        return found, False
    return found, False


def extract_targets(markdown: str, *, math: bool | None = None) -> list[str]:
    return extract_bounded(markdown, math=math, budget=len(markdown) + 1)[0]


_TITLE = (
    r"(?:\s+(?:\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'|\((?:[^()\\\n]|\\.)*\)))?"
)
_INLINE = re.compile(r"\[((?:[^\[\]\\]|\\.)*)\]\(agnes-page:(" + TARGET + ")(" + _TITLE + r")\)")
_DEFINITION = re.compile(r"^ {0,3}\[[^\]\n]*\]:[ \t]*<?agnes-page:(" + TARGET + r")(?=>|[ \t]|$)", re.M)
_AUTOLINK = re.compile(r"(?<!\]\()<agnes-page:(" + TARGET + ")>")
_SCHEME = len("agnes-page:")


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


class Rewrite:
    def __init__(self, text: str, rewritten: list[str], left: list[str]) -> None:
        self.text = text
        self.rewritten = rewritten
        self.left = left


def _candidates(markdown: str) -> list[tuple[str, int, int, str, int, int, str]]:
    found: list[tuple[str, int, int, str, int, int, str]] = []
    for m in _DEFINITION.finditer(markdown):
        found.append(("definition", m.start(), m.end(), m.group(1), m.start(1) - _SCHEME, m.end(1), ""))
    for m in _INLINE.finditer(markdown):
        found.append(("inline", m.start(), m.end(), m.group(2), m.start(2) - _SCHEME, m.end(2), m.group(1)))
    for m in _AUTOLINK.finditer(markdown):
        found.append(("autolink", m.start(), m.end(), m.group(1), m.start(1) - _SCHEME, m.end(1), ""))
    found.sort(key=lambda c: (c[1], -c[2]))
    kept: list[tuple[str, int, int, str, int, int, str]] = []
    end = -1
    for item in found:
        if item[1] >= end:
            kept.append(item)
            end = item[2]
    return kept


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
    md = make_markdown(math=math)
    before = _signature(md, markdown)
    before_links = [e for e in before if e[0] == "link_open"]
    page_links = [parse_target(str(e[4])) for e in before_links]
    everything = sorted({t for t in page_links if t})
    candidates = _candidates(markdown) if everything else []
    if not candidates:
        return Rewrite(markdown, [], everything)
    nonce = uuid.uuid4().hex
    while nonce in markdown:
        nonce = uuid.uuid4().hex
    marker = re.compile(r"agnes-page:rw-" + nonce + r"-(\d+)")
    marked = []
    cursor = 0
    for k, (_kind, _s, _e, _t, ref_start, ref_end, _l) in enumerate(candidates):
        marked.append(markdown[cursor:ref_start])
        marked.append(f"agnes-page:rw-{nonce}-{k}")
        cursor = ref_end
    marked.append(markdown[cursor:])
    marker_links = [e for e in _signature(md, "".join(marked)) if e[0] == "link_open"]
    if len(marker_links) != len(before_links):
        return Rewrite(markdown, [], everything)

    cache: dict[str, str | None] = {}

    def dest_of(target: str) -> str | None:
        if target not in cache:
            cache[target] = destination(target)
        return cache[target]

    link_candidate: dict[int, int] = {}
    for i, entry in enumerate(marker_links):
        found = marker.fullmatch(str(entry[4]))
        if found and int(found.group(1)) < len(candidates):
            link_candidate[i] = int(found.group(1))

    edits: dict[int, tuple[int, int, str]] = {}
    strips: set[int] = set()
    autos: set[int] = set()
    for k in sorted(set(link_candidate.values())):
        kind, start, end, target, ref_start, ref_end, label = candidates[k]
        dest = dest_of(target)
        if dest is not None:
            if kind == "autolink":
                edits[k] = (start, end, f"[{dest}]({dest})")
                autos.add(k)
            else:
                edits[k] = (ref_start, ref_end, dest)
        elif strip_unresolved and kind == "inline":
            edits[k] = (start, end, label)
            strips.add(k)
        elif strip_unresolved and kind == "autolink":
            edits[k] = (start, end, markdown[ref_start:ref_end])
            strips.add(k)

    def attempt(use_strips: bool) -> Rewrite | None:
        use = {k: v for k, v in edits.items() if use_strips or k not in strips}
        out = []
        pos = 0
        for start, end, text in sorted(use.values()):
            if start < pos:
                return None
            out.append(markdown[pos:start])
            out.append(text)
            pos = end
        out.append(markdown[pos:])
        text = "".join(out)
        actions: dict[int, tuple] = {}
        for i, k in link_candidate.items():
            if k not in use:
                continue
            dest = dest_of(candidates[k][3])
            if k in strips:
                actions[i] = ("strip",)
            elif k in autos:
                actions[i] = ("auto", dest, dest)
            else:
                actions[i] = ("href", dest)
        if _coalesce(_signature(md, text)) != _expected(before, actions, md):
            return None
        done = sorted({page_links[i] for i, a in actions.items() if a[0] != "strip"})
        left = sorted({t for i, t in enumerate(page_links) if t and actions.get(i, ("strip",))[0] == "strip"})
        return Rewrite(text, done, left)

    result = attempt(True)
    if result is None and strips:
        result = attempt(False)
    return result or Rewrite(markdown, [], everything)


class PageLinkResolver:
    def __init__(self, artifact: dict | None, *, base_url: str | None, repo: Any = None) -> None:
        self._artifact = artifact
        self._repo = repo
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
        try:
            ref = resolve_page(artifact["id"], target, verify=False)
        except NotFound:
            return None
        if ref.is_home:
            return self._base
        from src.artifacts.spaces import reader_enabled

        if not reader_enabled():
            return None
        repo = self._repo
        if repo is None:
            from src.repositories import artifact_pages_repo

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


def resolver_for(artifact: dict | None, service: Any, repo: Any = None) -> PageLinkResolver:
    base = None
    if artifact is not None:
        base = service.reader_urls(artifact).get("url")
    return PageLinkResolver(artifact, base_url=base, repo=repo)


def too_large(markdown: str) -> bool:
    from app.instance_config import artifacts_limits

    return len(markdown.encode("utf-8")) > int(artifacts_limits()["max_link_rewrite_bytes"])


def rewrite_for_reader(markdown: str, artifact: dict | None, service: Any) -> str:
    from app.artifacts.knowledge import enabled

    if artifact is None or not enabled() or too_large(markdown):
        return markdown
    resolver = resolver_for(artifact, service)
    return rewrite_markdown(markdown, resolver, strip_unresolved=True).text


def describe_links(artifact: dict, service: Any, markdown: str, *, detailed: bool = False, repo: Any = None) -> list[dict[str, Any]]:
    from src.artifacts.errors import NotFound
    from src.artifacts.pages import resolve_page
    from src.repositories import artifact_pages_repo

    targets = extract_targets(markdown)
    if not targets:
        return []
    repo = repo if repo is not None else artifact_pages_repo()
    resolver = resolver_for(artifact, service, repo)
    described: list[dict[str, Any]] = []
    for target in targets:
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
