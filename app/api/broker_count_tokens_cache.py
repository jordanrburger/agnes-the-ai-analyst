from __future__ import annotations

import collections
import hashlib
import time
from collections.abc import Mapping
from dataclasses import dataclass

_MAX_ENTRIES = 512
_TTL_SECONDS = 600.0
_MAX_CONTENT_BYTES = 64 * 1024
_RESULT_HEADERS = ("anthropic-beta", "anthropic-version", "content-type", "content-encoding")


@dataclass(frozen=True)
class CachedCountTokens:
    content: bytes
    media_type: str | None


_entries: collections.OrderedDict[str, tuple[float, CachedCountTokens]] = collections.OrderedDict()


def cache_key(upstream_base: str, path: str, query: str, body: bytes, headers: Mapping[str, str]) -> str:
    digest = hashlib.sha256()
    digest.update(upstream_base.encode())
    digest.update(b"\0" + path.encode())
    digest.update(b"\0" + query.encode())
    lowered = {k.lower(): v for k, v in headers.items()}
    for name in _RESULT_HEADERS:
        digest.update(b"\0" + name.encode() + b"=" + lowered.get(name, "").encode())
    digest.update(b"\0")
    digest.update(body)
    return digest.hexdigest()


def get(key: str) -> CachedCountTokens | None:
    entry = _entries.get(key)
    if entry is None:
        return None
    stored_at, value = entry
    if time.monotonic() - stored_at > _TTL_SECONDS:
        _entries.pop(key, None)
        return None
    _entries.move_to_end(key)
    return value


def put(key: str, status_code: int, content: bytes, media_type: str | None) -> None:
    if status_code != 200 or len(content) > _MAX_CONTENT_BYTES:
        return
    _entries[key] = (time.monotonic(), CachedCountTokens(content, media_type))
    _entries.move_to_end(key)
    while len(_entries) > _MAX_ENTRIES:
        _entries.popitem(last=False)


def clear() -> None:
    _entries.clear()
