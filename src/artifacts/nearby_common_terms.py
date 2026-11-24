from __future__ import annotations

import logging
import os
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from src.artifacts.nearby_explanation import term_counts
from src.artifacts.search_sections import HEADING_SEPARATOR, section_body
from src.db_pg import bounded_statements

log = logging.getLogger(__name__)

COMMON_TERM_SHARE = 0.10
SAMPLE_SECTIONS = 3000
MIN_SAMPLE_SECTIONS = 50
REFRESH_SECONDS = 6 * 3600
RETRY_SECONDS = 600
SAMPLE_TIMEOUT_MS = 30000

_LOCK = threading.Lock()
_CACHE: dict[tuple[str, str], tuple[frozenset[str], float]] = {}
_RUNNING: set[tuple[str, str]] = set()


def background_allowed() -> bool:
    return os.environ.get("TESTING", "").lower() not in ("1", "true")


def sample_body(row: Mapping[str, Any]) -> str:
    page = (row.get("page_title") or "").strip() if row.get("page_id") else ""
    prefix = HEADING_SEPARATOR.join(part for part in ((row.get("title") or "").strip(), page) if part)
    return section_body(row.get("text") or "", row.get("heading_path") or "", prefix)


def common_terms_of(
    bodies: Iterable[str], share: float = COMMON_TERM_SHARE, min_sample: int = MIN_SAMPLE_SECTIONS
) -> frozenset[str]:
    frequency: Counter[str] = Counter()
    sampled = 0
    for body in bodies:
        sampled += 1
        frequency.update(term_counts([body]).keys())
    if sampled < max(1, int(min_sample)):
        return frozenset()
    floor = share * sampled
    return frozenset(term for term, count in frequency.items() if count > floor)


def reset() -> None:
    with _LOCK:
        _CACHE.clear()


def current(sections: Any, fingerprint: str) -> frozenset[str]:
    if not fingerprint or not background_allowed():
        return frozenset()
    key = (str(sections.cache_key()), fingerprint)
    with _LOCK:
        terms, next_at = _CACHE.get(key, (frozenset(), 0.0))
        if time.monotonic() < next_at or key in _RUNNING:
            return terms
        _RUNNING.add(key)
    try:
        threading.Thread(
            target=_refresh, args=(sections, key), name="artifact-nearby-common-terms", daemon=True
        ).start()
    except Exception:
        log.warning("nearby: the common-term refresh could not start", exc_info=True)
        with _LOCK:
            _RUNNING.discard(key)
    return terms


def sampled_rows(
    draw: Callable[[bool], list[dict[str, Any]]], minimum: int = MIN_SAMPLE_SECTIONS
) -> list[dict[str, Any]] | None:
    rows = draw(True)
    if len(rows) < minimum:
        rows = draw(False)
    return rows if len(rows) >= minimum else None


def _refresh(sections: Any, key: tuple[str, str]) -> None:
    try:

        def draw(tablesample: bool) -> list[dict[str, Any]]:
            with bounded_statements(SAMPLE_TIMEOUT_MS):
                return sections.sample_texts(key[1], SAMPLE_SECTIONS, SAMPLE_TIMEOUT_MS, tablesample=tablesample)

        rows = sampled_rows(draw)
        with _LOCK:
            if rows is None:
                previous = _CACHE.get(key, (frozenset(), 0.0))[0]
                _CACHE[key] = (previous, time.monotonic() + RETRY_SECONDS)
                return
        terms = common_terms_of(sample_body(row) for row in rows)
        with _LOCK:
            _CACHE[key] = (terms, time.monotonic() + REFRESH_SECONDS)
    except Exception:
        log.warning("nearby: the common-term sample failed; retrying later", exc_info=True)
        with _LOCK:
            previous = _CACHE.get(key, (frozenset(), 0.0))[0]
            _CACHE[key] = (previous, time.monotonic() + RETRY_SECONDS)
    finally:
        with _LOCK:
            _RUNNING.discard(key)
