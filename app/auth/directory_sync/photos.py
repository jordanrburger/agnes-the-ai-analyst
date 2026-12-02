from __future__ import annotations

import hashlib
import logging
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime

from app.auth.directory_sync.sweep import _module
from src.directory.sync import PHOTO_MISSING_SECONDS, ListingError

logger = logging.getLogger(__name__)

MAX_BYTES = 512_000
STORE_SECONDS = 6 * 3600
MISSING_SECONDS = PHOTO_MISSING_SECONDS
BACKOFF_SECONDS = 60
VENDOR_TIMEOUT = 5.0
MAX_FETCHES = 4
IMAGE_TYPES = ("image/jpeg", "image/png", "image/gif", "image/webp")
PHOTO_PROVIDERS = ("entra", "google")


@dataclass(frozen=True)
class Photo:
    content: bytes
    content_type: str
    etag: str


class Unavailable(Exception):
    pass


_lock = threading.Lock()
_slots = threading.BoundedSemaphore(MAX_FETCHES)
_backoff: dict[tuple[str, str], float] = {}


def etag_of(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()[:32]


def _backed_off(person_id: str, provider: str) -> bool:
    with _lock:
        until = _backoff.get((person_id, provider))
        if until is None:
            return False
        if time.monotonic() >= until:
            del _backoff[(person_id, provider)]
            return False
        return True


def _back_off(person_id: str, provider: str) -> None:
    with _lock:
        if len(_backoff) > 4096:
            _backoff.clear()
        _backoff[(person_id, provider)] = time.monotonic() + BACKOFF_SECONDS


def forget_all() -> None:
    from src.repositories import directory_repo

    with _lock:
        _backoff.clear()
    directory_repo().photo_cache_clear()


def _checked(content: bytes, content_type: str) -> Photo | None:
    kind = content_type.lower().split(";")[0].strip()
    if kind not in IMAGE_TYPES or not content or len(content) > MAX_BYTES:
        return None
    return Photo(content, kind, etag_of(content))


def fetch(provider: str, external_id: str, email: str) -> Photo | None:
    try:
        return _module(provider).read_photo(external_id, email)
    except ListingError as exc:
        raise Unavailable(exc.code) from exc
    except Exception as exc:
        logger.debug("%s photo read failed", provider, exc_info=True)
        raise Unavailable("error") from exc


def _age(fetched_at: datetime) -> float:
    return (datetime.now(UTC) - fetched_at).total_seconds()


def load(person_id: str, sources: list[dict]) -> Photo | None:
    from src.repositories import directory_repo

    repo = directory_repo()
    stored = repo.photo_cache(person_id)
    stale: Photo | None = None
    unsettled = False
    for source in sources:
        provider = str(source["source"]).removeprefix("sync:")
        if provider not in PHOTO_PROVIDERS:
            continue
        row = stored.get(provider)
        held_here: Photo | None = None
        if row is not None:
            age = _age(row["fetched_at"])
            if row["content"] is not None:
                held = Photo(row["content"], row["content_type"], row["etag"])
                if age < STORE_SECONDS:
                    return held
                held_here = held
                stale = stale or held
            elif age < MISSING_SECONDS:
                continue
        if _backed_off(person_id, provider) or not _slots.acquire(blocking=False):
            unsettled = True
            continue
        try:
            photo = fetch(provider, str(source["external_id"]), str(source["email"]))
        except Unavailable:
            _back_off(person_id, provider)
            unsettled = True
            continue
        finally:
            _slots.release()
        if photo is None:
            repo.photo_store(person_id, provider, etag=None, content_type=None, content=None)
            if held_here is not None and stale is held_here:
                stale = None
            continue
        if photo.etag != source.get("photo_etag"):
            repo.set_photo_etag(source["source"], str(source["external_id"]), photo.etag)
        repo.photo_store(person_id, provider, etag=photo.etag, content_type=photo.content_type, content=photo.content)
        return photo
    if stale is not None:
        return stale
    if unsettled:
        raise Unavailable("unsettled")
    return None
