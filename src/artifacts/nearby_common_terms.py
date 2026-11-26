from __future__ import annotations

import logging
import os
import threading
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from src.artifacts.nearby_explanation import plain_text, term_counts
from src.artifacts.search_sections import HEADING_SEPARATOR, section_body
from src.db_pg import bounded_statements

log = logging.getLogger(__name__)

COMMON_TERM_SHARE = 0.10
SAMPLE_SECTIONS = 3000
MIN_SAMPLE_SECTIONS = 50
BOILERPLATE_MIN_ARTIFACTS = 5
BOILERPLATE_SHARE = 0.05
LINE_MIN_CHARS = 3
LINE_MAX_CHARS = 120
LINE_MIN_TERMS = 2
LABEL_MAX_CHARS = 60
REFRESH_SECONDS = 6 * 3600
RETRY_SECONDS = 600
SAMPLE_TIMEOUT_MS = 30000
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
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
    return common_terms_of_rows(((None, body) for body in bodies), share, min_sample)


def _line_key(text: str) -> str:
    folded = unicodedata.normalize("NFC", text).casefold()
    kept = "".join(" " if unicodedata.category(c)[0] in "PNSZC" else c for c in folded)
    return " ".join(kept.split())


def _unigrams(terms: Iterable[str]) -> int:
    return sum(1 for term in terms if " " not in term)


def boilerplate_lines(body: str) -> dict[str, frozenset[str]]:
    lines: dict[str, frozenset[str]] = {}

    def add(key: str, terms: frozenset[str]) -> None:
        lines[key] = lines.get(key, frozenset()) | terms

    for raw in body.splitlines():
        flat = plain_text(raw)
        pieces = _SENTENCE_END.split(flat) if len(flat) > LINE_MAX_CHARS else [flat]
        for piece in pieces:
            line = _line_key(piece)
            if LINE_MIN_CHARS <= len(line) <= LINE_MAX_CHARS:
                terms = frozenset(term_counts([piece], plain=True))
                if _unigrams(terms) >= LINE_MIN_TERMS:
                    add(line, terms)
            if ":" in piece:
                label = piece.split(":", 1)[0]
                key = _line_key(label)
                if LINE_MIN_CHARS <= len(key) <= LABEL_MAX_CHARS:
                    label_terms = frozenset(term_counts([label], plain=True))
                    if _unigrams(label_terms) >= LINE_MIN_TERMS:
                        add(key, label_terms)
    return lines


def common_terms_of_rows(
    rows: Iterable[tuple[str | None, str]],
    share: float = COMMON_TERM_SHARE,
    min_sample: int = MIN_SAMPLE_SECTIONS,
    line_share: float = BOILERPLATE_SHARE,
    line_min_artifacts: int = BOILERPLATE_MIN_ARTIFACTS,
) -> frozenset[str]:
    frequency: Counter[str] = Counter()
    line_artifacts: dict[str, set[str]] = {}
    line_terms: dict[str, frozenset[str]] = {}
    artifacts: set[str] = set()
    sampled = 0
    for artifact_id, body in rows:
        sampled += 1
        frequency.update(term_counts([body]).keys())
        if artifact_id:
            artifacts.add(artifact_id)
            for line, terms in boilerplate_lines(body).items():
                line_artifacts.setdefault(line, set()).add(artifact_id)
                line_terms[line] = line_terms.get(line, frozenset()) | terms
    if sampled < max(1, int(min_sample)):
        return frozenset()
    floor = share * sampled
    common = {term for term, count in frequency.items() if count > floor}
    line_floor = max(int(line_min_artifacts) - 1, line_share * len(artifacts))
    for line, owners in line_artifacts.items():
        if len(owners) > line_floor:
            common.update(line_terms[line])
    return frozenset(common)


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
        terms = common_terms_of_rows((row.get("artifact_id"), sample_body(row)) for row in rows)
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
