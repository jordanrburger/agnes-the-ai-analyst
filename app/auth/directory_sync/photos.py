from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

from app.auth.directory_sync.sweep import _module
from src.directory.sync import ListingError

logger = logging.getLogger(__name__)

MAX_BYTES = 2_000_000
CACHE_SECONDS = 3600
MISSING_SECONDS = 600
CACHE_ENTRIES = 512
IMAGE_TYPES = ("image/jpeg", "image/png", "image/gif", "image/webp")


@dataclass(frozen=True)
class Photo:
    content: bytes
    content_type: str
    etag: str


_lock = threading.Lock()
_cache: OrderedDict[str, tuple[float, Photo]] = OrderedDict()
_missing: OrderedDict[tuple[str, str], float] = OrderedDict()


def etag_of(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()[:32]


def remembered(person_id: str) -> Photo | None:
    with _lock:
        held = _cache.get(person_id)
        if held is None or time.monotonic() - held[0] > CACHE_SECONDS:
            _cache.pop(person_id, None)
            return None
        _cache.move_to_end(person_id)
        return held[1]


def remember(person_id: str, photo: Photo) -> None:
    with _lock:
        _cache[person_id] = (time.monotonic(), photo)
        _cache.move_to_end(person_id)
        while len(_cache) > CACHE_ENTRIES:
            _cache.popitem(last=False)


def known_missing(person_id: str, provider: str) -> bool:
    key = (person_id, provider)
    with _lock:
        since = _missing.get(key)
        if since is None:
            return False
        if time.monotonic() - since > MISSING_SECONDS:
            del _missing[key]
            return False
        return True


def remember_missing(person_id: str, provider: str) -> None:
    with _lock:
        _missing[(person_id, provider)] = time.monotonic()
        _missing.move_to_end((person_id, provider))
        while len(_missing) > CACHE_ENTRIES:
            _missing.popitem(last=False)


def forget_all() -> None:
    with _lock:
        _cache.clear()
        _missing.clear()


def _checked(content: bytes, content_type: str) -> Photo | None:
    kind = content_type.lower().split(";")[0].strip()
    if kind not in IMAGE_TYPES or not content or len(content) > MAX_BYTES:
        return None
    return Photo(content, kind, etag_of(content))


def fetch(provider: str, external_id: str, email: str) -> Photo | None:
    try:
        return _module(provider).read_photo(external_id, email)
    except ListingError:
        return None
    except Exception:
        logger.debug("%s photo read failed", provider, exc_info=True)
        return None


def load(person_id: str, sources: list[dict]) -> Photo | None:
    from src.repositories import directory_repo

    for source in sources:
        provider = str(source["source"]).removeprefix("sync:")
        if provider not in ("entra", "google"):
            continue
        if known_missing(person_id, provider):
            continue
        photo = fetch(provider, str(source["external_id"]), str(source["email"]))
        if photo is None:
            remember_missing(person_id, provider)
        else:
            if photo.etag != source.get("photo_etag"):
                directory_repo().set_photo_etag(source["source"], str(source["external_id"]), photo.etag)
            remember(person_id, photo)
            return photo
    return None
