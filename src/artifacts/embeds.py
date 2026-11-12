from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urlencode

MAX_URL_LENGTH = 2048
MAX_TITLE_LENGTH = 200
MAX_MARKERS = 50
MAX_GOOGLE_FRAMES = 10
MAX_SCAN_BYTES = 8_000_000

EXTERNAL = "external"
INLINE = "inline"

_ID_YOUTUBE = re.compile(r"[A-Za-z0-9_-]{11}")
_ID_VIMEO = re.compile(r"[0-9]{1,12}")
_HASH_VIMEO = re.compile(r"[0-9a-f]{6,20}")
_ID_LOOM = re.compile(r"[0-9a-f]{32}")
_SLUG_LOOM = re.compile(r"(?:[A-Za-z0-9._~%-]{0,200}-)?([0-9a-f]{32})")
_KEY_FIGMA = re.compile(r"[A-Za-z0-9]{10,64}")
_SLUG_FIGMA = re.compile(r"[A-Za-z0-9._~%+-]{1,200}")
_NODE_RAW = re.compile(r"([0-9]{1,20})(?:-|:|%3[Aa])([0-9]{1,20})")
_NODE = re.compile(r"[0-9]{1,20}-[0-9]{1,20}")
_ID_GOOGLE = re.compile(r"[A-Za-z0-9_-]{20,100}")
_GID = re.compile(r"[0-9]{1,12}")
_RESOURCE_KEY = re.compile(r"[A-Za-z0-9_-]{1,64}")
_FIGMA_KINDS = {"file": "design", "design": "design", "proto": "proto", "board": "board"}
_FIGMA_PLAYER_KINDS = ("design", "proto", "board")

_PERCENT = re.compile(r"%([0-9a-fA-F]{2})")
_UNSAFE_CHARS = re.compile(r"[^\x21-\x7e]|\\")
_ENCODED_SEPARATORS = re.compile(r"%2f|%5c", re.IGNORECASE)
_URL_SPLIT = re.compile(r"https://([^/?#]*)(/[^?#]*)?(?:\?([^#]*))?(?:#(.*))?", re.IGNORECASE)


@dataclass(frozen=True)
class Provider:
    key: str
    name: str
    kind: str
    hosts: tuple[str, ...]
    player_origin: str = ""
    allow: str = ""
    extra_frame_origins: tuple[str, ...] = ()

    @property
    def frame_origins(self) -> tuple[str, ...]:
        return (self.player_origin, *self.extra_frame_origins) if self.player_origin else ()


PROVIDERS: dict[str, Provider] = {
    "youtube": Provider(
        "youtube",
        "YouTube",
        EXTERNAL,
        ("www.youtube.com", "youtube.com", "m.youtube.com", "youtu.be"),
        "https://www.youtube-nocookie.com",
        "autoplay; encrypted-media; picture-in-picture; fullscreen",
    ),
    "vimeo": Provider(
        "vimeo",
        "Vimeo",
        EXTERNAL,
        ("vimeo.com", "www.vimeo.com", "player.vimeo.com"),
        "https://player.vimeo.com",
        "autoplay; fullscreen; picture-in-picture",
    ),
    "loom": Provider("loom", "Loom", EXTERNAL, ("www.loom.com", "loom.com"), "https://www.loom.com", "fullscreen"),
    "figma": Provider(
        "figma",
        "Figma",
        EXTERNAL,
        ("www.figma.com", "figma.com"),
        "https://embed.figma.com",
        "fullscreen",
        ("https://www.figma.com",),
    ),
    "google_sheets": Provider("google_sheets", "Google Sheets", INLINE, ("docs.google.com",)),
    "google_docs": Provider("google_docs", "Google Docs", INLINE, ("docs.google.com",)),
}

EXTERNAL_PROVIDERS = tuple(key for key, provider in PROVIDERS.items() if provider.kind == EXTERNAL)
GOOGLE_PROVIDERS = tuple(key for key, provider in PROVIDERS.items() if provider.kind == INLINE)

GOOGLE_FRAME_SOURCES = ("https://docs.google.com/spreadsheets/", "https://docs.google.com/document/")


@dataclass(frozen=True)
class EmbedRef:
    provider: str
    fields: dict[str, str] = field(default_factory=dict)


class _Reject(Exception):
    pass


def _decode_key(name: str) -> str:
    def one(match: re.Match[str]) -> str:
        code = int(match.group(1), 16)
        return chr(code) if code < 128 else match.group(0)

    return _PERCENT.sub(one, name)


def _param(query: str, key: str) -> str | None:
    found: list[str] = []
    for part in query.split("&"):
        if not part:
            continue
        name, _, value = part.partition("=")
        if _decode_key(name) == key:
            found.append(value)
    if len(found) > 1:
        raise _Reject
    return found[0] if found else None


def _require(pattern: re.Pattern[str], value: str | None) -> str:
    if value is None or not pattern.fullmatch(value):
        raise _Reject
    return value


def _node(query: str) -> str | None:
    raw = _param(query, "node-id")
    if raw is None:
        return None
    match = _NODE_RAW.fullmatch(raw)
    if not match:
        raise _Reject
    return f"{match.group(1)}-{match.group(2)}"


def _youtube(host: str, segments: list[str], query: str) -> EmbedRef:
    if host == "youtu.be":
        if len(segments) != 1:
            raise _Reject
        video = segments[0]
    elif segments == ["watch"]:
        video = _param(query, "v") or ""
    elif len(segments) == 2 and segments[0] in ("shorts", "embed", "live"):
        video = segments[1]
    else:
        raise _Reject
    return EmbedRef("youtube", {"id": _require(_ID_YOUTUBE, video)})


def _vimeo(host: str, segments: list[str], query: str) -> EmbedRef:
    path_hash: str | None = None
    if host == "player.vimeo.com":
        if len(segments) != 2 or segments[0] != "video":
            raise _Reject
        video = segments[1]
    elif len(segments) == 1:
        video = segments[0]
    elif len(segments) == 2:
        video, path_hash = segments
    else:
        raise _Reject
    fields = {"id": _require(_ID_VIMEO, video)}
    query_hash = _param(query, "h")
    if path_hash is not None:
        _require(_HASH_VIMEO, path_hash)
        if query_hash is not None and query_hash != path_hash:
            raise _Reject
        fields["h"] = path_hash
    elif query_hash is not None:
        fields["h"] = _require(_HASH_VIMEO, query_hash)
    return EmbedRef("vimeo", fields)


def _loom(host: str, segments: list[str], query: str) -> EmbedRef:
    if len(segments) != 2:
        raise _Reject
    if segments[0] == "embed":
        return EmbedRef("loom", {"id": _require(_ID_LOOM, segments[1])})
    if segments[0] == "share":
        match = _SLUG_LOOM.fullmatch(segments[1])
        if not match:
            raise _Reject
        return EmbedRef("loom", {"id": match.group(1)})
    raise _Reject


def _figma(host: str, segments: list[str], query: str) -> EmbedRef:
    if len(segments) not in (2, 3) or segments[0] not in _FIGMA_KINDS:
        raise _Reject
    if len(segments) == 3:
        _require(_SLUG_FIGMA, segments[2])
    fields = {"id": _require(_KEY_FIGMA, segments[1]), "k": _FIGMA_KINDS[segments[0]]}
    node = _node(query)
    if node is not None:
        fields["n"] = node
    return EmbedRef("figma", fields)


def _google(host: str, segments: list[str], query: str) -> EmbedRef:
    if len(segments) not in (3, 4) or segments[1] != "d":
        raise _Reject
    suffixes: tuple[str, ...]
    if segments[0] == "spreadsheets":
        provider = "google_sheets"
        suffixes = ("edit", "view", "htmlview", "preview")
    elif segments[0] == "document":
        provider = "google_docs"
        suffixes = ("edit", "view", "preview")
    else:
        raise _Reject
    if len(segments) == 4 and segments[3] not in suffixes:
        raise _Reject
    fields = {"id": _require(_ID_GOOGLE, segments[2])}
    if provider == "google_sheets":
        gid = _param(query, "gid")
        if gid is not None:
            fields["gid"] = _require(_GID, gid)
    key = _param(query, "resourcekey")
    if key is not None:
        fields["resourcekey"] = _require(_RESOURCE_KEY, key)
    return EmbedRef(provider, fields)


_PARSERS: dict[str, Callable[[str, list[str], str], EmbedRef]] = {
    "youtube.com": _youtube,
    "www.youtube.com": _youtube,
    "m.youtube.com": _youtube,
    "youtu.be": _youtube,
    "vimeo.com": _vimeo,
    "www.vimeo.com": _vimeo,
    "player.vimeo.com": _vimeo,
    "www.loom.com": _loom,
    "loom.com": _loom,
    "www.figma.com": _figma,
    "figma.com": _figma,
    "docs.google.com": _google,
}


def parse_embed_url(url: object) -> EmbedRef | None:
    if not isinstance(url, str) or not url or len(url) > MAX_URL_LENGTH:
        return None
    if _UNSAFE_CHARS.search(url):
        return None
    match = _URL_SPLIT.fullmatch(url)
    if not match:
        return None
    authority, path, query = match.group(1).lower(), match.group(2), match.group(3) or ""
    parser = _PARSERS.get(authority)
    if parser is None or path is None or _ENCODED_SEPARATORS.search(path):
        return None
    segments = path[1:].split("/")
    if segments and segments[-1] == "":
        segments.pop()
    try:
        if authority == "docs.google.com" and match.group(4):
            fragment_gid = _param(match.group(4), "gid")
            if fragment_gid is not None:
                query = f"{query}&gid={fragment_gid}" if query else f"gid={fragment_gid}"
        return parser(authority, segments, query)
    except _Reject:
        return None


def player_query_pairs(ref: EmbedRef) -> list[tuple[str, str]]:
    pairs = [("p", ref.provider), ("id", ref.fields["id"])]
    for key in ("h", "k", "n"):
        if key in ref.fields:
            pairs.append((key, ref.fields[key]))
    return pairs


def player_query(ref: EmbedRef) -> str:
    return urlencode(player_query_pairs(ref))


def parse_player_query(pairs: Iterable[tuple[str, str]]) -> EmbedRef | None:
    seen: dict[str, str] = {}
    for key, value in pairs:
        if key in seen or len(value) > 100:
            return None
        seen[key] = value
    provider = seen.pop("p", None)
    if provider not in EXTERNAL_PROVIDERS:
        return None
    allowed = {"youtube": {"id"}, "vimeo": {"id", "h"}, "loom": {"id"}, "figma": {"id", "k", "n"}}[provider]
    if "id" not in seen or not set(seen) <= allowed:
        return None
    try:
        if provider == "youtube":
            _require(_ID_YOUTUBE, seen["id"])
        elif provider == "vimeo":
            _require(_ID_VIMEO, seen["id"])
            if "h" in seen:
                _require(_HASH_VIMEO, seen["h"])
        elif provider == "loom":
            _require(_ID_LOOM, seen["id"])
        else:
            _require(_KEY_FIGMA, seen["id"])
            if seen.get("k") not in _FIGMA_PLAYER_KINDS:
                return None
            if "n" in seen:
                _require(_NODE, seen["n"])
    except _Reject:
        return None
    return EmbedRef(provider, dict(seen))


def player_url(ref: EmbedRef) -> str:
    fields = ref.fields
    if ref.provider == "youtube":
        return f"https://www.youtube-nocookie.com/embed/{fields['id']}"
    if ref.provider == "vimeo":
        base = f"https://player.vimeo.com/video/{fields['id']}"
        return base + ("?" + urlencode([("h", fields["h"])]) if "h" in fields else "")
    if ref.provider == "loom":
        return f"https://www.loom.com/embed/{fields['id']}"
    if ref.provider == "figma":
        query = [("embed-host", "agnes")]
        if "n" in fields:
            query.append(("node-id", fields["n"]))
        return f"https://embed.figma.com/{fields['k']}/{fields['id']}?" + urlencode(query)
    raise ValueError(ref.provider)


def public_url(ref: EmbedRef) -> str:
    fields = ref.fields
    if ref.provider == "youtube":
        return "https://www.youtube.com/watch?" + urlencode([("v", fields["id"])])
    if ref.provider == "vimeo":
        return f"https://vimeo.com/{fields['id']}" + (f"/{fields['h']}" if "h" in fields else "")
    if ref.provider == "loom":
        return f"https://www.loom.com/share/{fields['id']}"
    if ref.provider == "figma":
        base = f"https://www.figma.com/{fields['k']}/{fields['id']}"
        return base + ("?" + urlencode([("node-id", fields["n"])]) if "n" in fields else "")
    raise ValueError(ref.provider)


def frame_url(ref: EmbedRef) -> str:
    fields = ref.fields
    query = [(key, fields[key]) for key in ("gid", "resourcekey") if key in fields]
    suffix = "?" + urlencode(query) if query else ""
    if ref.provider == "google_sheets":
        return f"https://docs.google.com/spreadsheets/d/{fields['id']}/preview{suffix}"
    if ref.provider == "google_docs":
        return f"https://docs.google.com/document/d/{fields['id']}/preview{suffix}"
    raise ValueError(ref.provider)


def target_url(ref: EmbedRef) -> str:
    return frame_url(ref) if PROVIDERS[ref.provider].kind == INLINE else player_url(ref)


class _MarkerScanner(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.refs: list[EmbedRef] = []
        self.markers = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a" or self.markers >= MAX_MARKERS:
            return
        if "data-agnes-embed" not in {name for name, _ in attrs}:
            return
        self.markers += 1
        href = next((value for name, value in attrs if name == "href"), None)
        ref = parse_embed_url(href)
        if ref is not None:
            self.refs.append(ref)


def embed_refs(html: str) -> list[EmbedRef]:
    if not html:
        return []
    scanner = _MarkerScanner()
    try:
        scanner.feed(html[:MAX_SCAN_BYTES])
        scanner.close()
    except (AssertionError, ValueError, RecursionError):
        return scanner.refs
    return scanner.refs


def has_google_embed(html: str) -> bool:
    return any(PROVIDERS[ref.provider].kind == INLINE for ref in embed_refs(html))


GOOGLE_HIDDEN_NOTICE = {
    "code": "embeds_google_hidden",
    "message": (
        "Embedded Google Sheets or Docs are not shown on pages with live data or form responses; "
        "readers see a link instead."
    ),
}


GOOGLE_EMBED_FLAG = "google_embed"


def built_embed_flags(html: str | None) -> dict[str, bool]:
    from app.switches import switch_value

    if not html or not switch_value("artifact_embeds") or not has_google_embed(html):
        return {}
    return {GOOGLE_EMBED_FLAG: True}


def carried_embed_flags(*written: dict | None) -> dict[str, bool]:
    return {GOOGLE_EMBED_FLAG: True} if any((row or {}).get(GOOGLE_EMBED_FLAG) for row in written) else {}


def publish_notices(written: dict | None, artifact: dict | None) -> list[dict[str, str]]:
    from app.switches import switch_value

    if not carried_embed_flags(written) or not switch_value("artifact_embeds"):
        return []
    row = artifact or {}
    gated = (row.get("data_mode") or "none") != "none" or bool(row.get("form_responses"))
    return [dict(GOOGLE_HIDDEN_NOTICE)] if gated else []
