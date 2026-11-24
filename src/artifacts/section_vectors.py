from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import sqlalchemy as sa

from src.artifacts.search_models import memory_max_sections

log = logging.getLogger(__name__)

LOAD_CHUNK = 200
STATEMENT_TIMEOUT_MS = 60000
WARM_INTERVAL_SECONDS = 1.0
WARM_BACKOFF_SECONDS = 30.0
SIM_KEYS = ("v_artifact", "v_page", "v_ordinal", "v_version", "v_generation", "v_sim", "v_near", "v_truncated")
SECTIONS_PER_ARTIFACT = 4


class Unavailable(Exception):
    pass


class Timeout(Unavailable):
    pass


class TooLarge(Unavailable):
    pass


def _empty_ids() -> np.ndarray:
    return np.empty(0, dtype=object)


def _empty_ints() -> np.ndarray:
    return np.empty(0, dtype=np.int64)


@dataclass(frozen=True)
class Snapshot:
    key: tuple
    generations: dict[str, Any] = field(default_factory=dict)
    ids: np.ndarray = field(default_factory=_empty_ids)
    pages: np.ndarray = field(default_factory=_empty_ids)
    ordinals: np.ndarray = field(default_factory=_empty_ints)
    versions: np.ndarray = field(default_factory=_empty_ints)
    section_generations: np.ndarray = field(default_factory=_empty_ints)
    names: np.ndarray = field(default_factory=_empty_ids)
    codes: np.ndarray = field(default_factory=_empty_ints)
    matrix: np.ndarray = field(default_factory=lambda: np.empty((0, 0), dtype=np.float32))
    templates: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=bool))

    def template_mask(self) -> np.ndarray:
        if len(self.templates) == len(self.ids):
            return self.templates
        return np.zeros(len(self.ids), dtype=bool)

    def scorer(self, query: Sequence[float]) -> Scorer:
        return Scorer(self, query)


class Scorer:
    def __init__(self, snapshot: Snapshot, query: Sequence[float]):
        self.snapshot = snapshot
        self.usable = bool(len(snapshot.ids))
        if self.usable:
            q = np.asarray(query, dtype=np.float32).reshape(1, -1)
            self.usable = q.shape[1] == snapshot.matrix.shape[1]
        if not self.usable:
            return
        self.sims = snapshot.matrix @ _normalise(q)[0]
        self.best = np.full(len(snapshot.names), -np.inf, dtype=np.float32)
        np.maximum.at(self.best, snapshot.codes, self.sims)
        self.order = np.argsort(-self.best, kind="stable")

    def sections_for(
        self, include_ids: Collection[str], *, home_only: bool = False, per_artifact: int = SECTIONS_PER_ARTIFACT
    ) -> Callable[[int, bool], dict[str, Any]]:
        extra = np.empty(0, dtype=np.int64)
        if self.usable:
            lookup = {name: i for i, name in enumerate(self.snapshot.names.tolist())}
            extra = np.asarray([lookup[a] for a in include_ids if a in lookup], dtype=np.int64)

        def pooled(pool: int, full: bool = False) -> dict[str, Any]:
            return self._select(pool, extra, home_only, full, max(1, int(per_artifact)))

        return pooled

    def _best_sections(
        self, chosen: np.ndarray, per_artifact: int = SECTIONS_PER_ARTIFACT
    ) -> tuple[np.ndarray, list[str]]:
        if not len(chosen):
            return chosen, []
        codes = self.snapshot.codes[chosen]
        order = np.lexsort((-self.sims[chosen], codes))
        ranked_codes = codes[order]
        ranked_sims = self.sims[chosen[order]]
        starts = np.flatnonzero(np.r_[True, ranked_codes[1:] != ranked_codes[:-1]])
        sizes = np.diff(np.r_[starts, len(order)])
        cutoffs = ranked_sims[starts + np.minimum(sizes, per_artifact) - 1]
        kept = ranked_sims >= np.repeat(cutoffs, sizes)
        cut = np.add.reduceat(kept.astype(np.int64), starts) < sizes
        return chosen[order[kept]], self.snapshot.names[ranked_codes[starts[cut]]].tolist()

    def _select(
        self,
        pool: int,
        extra: np.ndarray,
        home_only: bool = False,
        full: bool = False,
        per_artifact: int = SECTIONS_PER_ARTIFACT,
    ) -> dict[str, Any]:
        out: dict[str, Any] = {key: [] for key in SIM_KEYS}
        out["exhausted"] = True
        out["next_best"] = float("-inf")
        if not self.usable:
            return out
        snap = self.snapshot
        top = self.order[: max(1, int(pool))]
        out["exhausted"] = len(top) >= len(snap.names)
        if not out["exhausted"]:
            out["next_best"] = float(self.best[self.order[len(top)]])
        chosen = np.flatnonzero(np.isin(snap.codes, np.concatenate([top, extra])))
        if home_only:
            chosen = chosen[snap.pages[chosen] == ""]
        if not full:
            chosen, out["v_truncated"] = self._best_sections(chosen, per_artifact)
        out["v_artifact"] = snap.ids[chosen].tolist()
        out["v_page"] = snap.pages[chosen].tolist()
        out["v_ordinal"] = snap.ordinals[chosen].tolist()
        out["v_version"] = snap.versions[chosen].tolist()
        out["v_generation"] = snap.section_generations[chosen].tolist()
        out["v_sim"] = self.sims[chosen].astype(float).tolist()
        out["v_near"] = np.isin(snap.codes[chosen], top).tolist()
        return out


SCORE_CHUNK = 8


def _queries(snapshot: Snapshot, queries: Sequence[Sequence[float]]) -> np.ndarray | None:
    if not len(snapshot.ids) or not len(queries):
        return None
    block = np.asarray(queries, dtype=np.float32)
    if block.ndim != 2 or block.shape[1] != snapshot.matrix.shape[1]:
        return None
    return _normalise(block)


def nearest_rows(
    snapshot: Snapshot,
    queries: Sequence[Sequence[float]],
    k: int,
    allowed: np.ndarray,
    check: Callable[[], None] | None = None,
) -> list[tuple[np.ndarray, np.ndarray]]:
    block = _queries(snapshot, queries)
    if block is None:
        return [(_empty_ints(), np.empty(0, dtype=np.float32)) for _ in queries]
    take = max(0, min(int(k), int(np.count_nonzero(allowed))))
    out: list[tuple[np.ndarray, np.ndarray]] = []
    for start in range(0, len(block), SCORE_CHUNK):
        if check is not None:
            check()
        sims = snapshot.matrix @ block[start : start + SCORE_CHUNK].T
        sims[~allowed] = -np.inf
        for column in sims.T:
            if take == 0:
                out.append((_empty_ints(), np.empty(0, dtype=np.float32)))
                continue
            top = np.argpartition(-column, take - 1)[:take] if take < len(column) else np.arange(len(column))
            top = top[np.lexsort((top, -column[top]))]
            out.append((top, column[top]))
    if check is not None:
        check()
    return out


def template_flags(snapshot: Snapshot, minimum: int, similarity: float, chunk: int = 512) -> np.ndarray:
    count = len(snapshot.ids)
    flags = np.zeros(count, dtype=bool)
    for start in range(0, count, chunk):
        sims = snapshot.matrix @ snapshot.matrix[start : start + chunk].T
        for column in range(sims.shape[1]):
            own = snapshot.codes[start + column]
            copies = snapshot.codes[sims[:, column] >= similarity]
            flags[start + column] = len(np.unique(copies[copies != own])) >= int(minimum)
    return flags


def row_scores(
    snapshot: Snapshot,
    queries: Sequence[Sequence[float]],
    rows: np.ndarray,
    check: Callable[[], None] | None = None,
) -> np.ndarray:
    block = _queries(snapshot, queries)
    if block is None or not len(rows):
        return np.zeros((len(rows), len(queries)), dtype=np.float32)
    parts = []
    for start in range(0, len(block), SCORE_CHUNK):
        if check is not None:
            check()
        parts.append(snapshot.matrix[rows] @ block[start : start + SCORE_CHUNK].T)
    if check is not None:
        check()
    return np.concatenate(parts, axis=1)


def _normalise(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return matrix / norms


_BUILD = threading.Lock()
_STATE = threading.Lock()
_SNAPSHOT: Snapshot | None = None
_warned = False
_EPOCH = 0


def reset() -> None:
    global _SNAPSHOT, _TARGET, _EPOCH
    with _STATE:
        _SNAPSHOT = None
        _TARGET = None
        _EPOCH += 1


def _current(key: tuple) -> Snapshot:
    with _STATE:
        found = _SNAPSHOT
    return found if found is not None and found.key == key else Snapshot(key=key)


def _publish(snapshot: Snapshot, epoch: int) -> None:
    global _SNAPSHOT
    with _STATE:
        if epoch == _EPOCH:
            _SNAPSHOT = snapshot


def _diff(old: Snapshot, generations: dict[str, int]) -> tuple[list[str], list[str]]:
    changed = [a for a, g in generations.items() if old.generations.get(a) != g]
    gone = [a for a in old.generations if a not in generations]
    return changed, gone


def _too_large(ceiling: int) -> None:
    global _warned
    reset()
    if not _warned:
        _warned = True
        log.warning(
            "artifacts: the section vectors exceed search.memory_max_sections (%d); semantic search "
            "falls back to word matching",
            ceiling,
        )
    raise TooLarge("the section vectors exceed the memory ceiling")


def _published(key: tuple) -> Snapshot | None:
    with _STATE:
        found = _SNAPSHOT
    return found if found is not None and found.key == key else None


def current(sections: Any, fingerprint: str, dimensions: int) -> Snapshot:
    key = (sections.cache_key(), fingerprint, int(dimensions))
    signal(sections, fingerprint, int(dimensions))
    found = _published(key)
    if found is None:
        raise Timeout("the section vectors are still loading")
    ceiling = memory_max_sections()
    if len(found.ids) > ceiling:
        _too_large(ceiling)
    return found


def load(sections: Any, fingerprint: str, dimensions: int, epoch: int | None = None) -> Snapshot:
    key = (sections.cache_key(), fingerprint, int(dimensions))
    with _BUILD:
        if epoch is None:
            epoch = _EPOCH
        elif epoch != _EPOCH:
            return Snapshot(key=key)
        ceiling = memory_max_sections()
        published = _published(key)
        old = published if published is not None else Snapshot(key=key)
        if len(old.ids) > ceiling:
            _too_large(ceiling)
        generations = sections.generations(STATEMENT_TIMEOUT_MS)
        changed, gone = _diff(old, generations)
        if not changed and not gone:
            if published is None:
                _publish(old, epoch)
            return old
        return _build(sections, old, generations, changed, gone, fingerprint, int(dimensions), ceiling, epoch)


_WAKE = threading.Event()
_TARGET: tuple[Any, str, int] | None = None
_THREAD: threading.Thread | None = None


def signal(sections: Any, fingerprint: str, dimensions: int) -> None:
    global _TARGET, _THREAD
    with _STATE:
        _TARGET = (sections, fingerprint, dimensions)
        if _THREAD is None or not _THREAD.is_alive():
            _THREAD = threading.Thread(target=_warm, name="artifact-section-vectors", daemon=True)
            _THREAD.start()
    _WAKE.set()


def _still_wanted(sections: Any) -> bool:
    from app.switches import switch_value

    try:
        return bool(switch_value("better_search")) and not sections.vector_enabled(STATEMENT_TIMEOUT_MS)
    except sa.exc.SQLAlchemyError:
        return True


def _warm() -> None:
    last_error = ""
    while True:
        _WAKE.wait()
        _WAKE.clear()
        with _STATE:
            target = _TARGET
            epoch = _EPOCH
        if target is None:
            continue
        try:
            load(*target, epoch)
            last_error = ""
            time.sleep(WARM_INTERVAL_SECONDS)
        except TooLarge:
            time.sleep(WARM_INTERVAL_SECONDS)
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            if message != last_error:
                last_error = message
                log.exception("artifacts: loading the section vectors failed")
            time.sleep(WARM_BACKOFF_SECONDS)
            if _still_wanted(target[0]):
                _WAKE.set()
            else:
                reset()


def _build(
    sections: Any,
    old: Snapshot,
    generations: dict[str, int],
    changed: list[str],
    gone: list[str],
    fingerprint: str,
    dims: int,
    ceiling: int,
    epoch: int,
) -> Snapshot:
    global _warned
    if sections.count(fingerprint, dims, None, STATEMENT_TIMEOUT_MS) > ceiling:
        _too_large(ceiling)
    if len(old.ids):
        keep = np.flatnonzero(~np.isin(old.ids, changed + gone))
    else:
        keep = np.empty(0, dtype=np.int64)
    kept = len(keep)
    capacity = kept + sections.count(fingerprint, dims, changed, STATEMENT_TIMEOUT_MS)
    if capacity > ceiling:
        _too_large(ceiling)
    matrix = np.empty((capacity, dims), dtype=np.float32)
    if kept:
        np.take(old.matrix, keep, axis=0, out=matrix[:kept], mode="clip")
    new_ids: list[str] = []
    new_pages: list[str] = []
    new_ordinals: list[int] = []
    new_versions: list[int] = []
    new_generations: list[int] = []
    new_templates: list[bool] = []
    filled = kept
    for start in range(0, len(changed), LOAD_CHUNK):
        for batch in sections.vectors(
            changed[start : start + LOAD_CHUNK], fingerprint, dims, timeout_ms=STATEMENT_TIMEOUT_MS
        ):
            if filled + len(batch) > capacity:
                raise Unavailable("the section index changed while it was loading")
            block = np.array([r[5] for r in batch], dtype=np.float32)
            matrix[filled : filled + len(batch)] = _normalise(block)
            new_ids.extend(r[0] for r in batch)
            new_pages.extend(r[1] for r in batch)
            new_ordinals.extend(r[2] for r in batch)
            new_versions.extend(r[3] for r in batch)
            new_generations.extend(r[4] for r in batch)
            new_templates.extend(bool(r[6]) if len(r) > 6 else False for r in batch)
            filled += len(batch)
    if filled > memory_max_sections():
        _too_large(memory_max_sections())
    matrix = matrix[:filled].copy() if filled < capacity else matrix
    ids = np.concatenate([old.ids[keep], np.array(new_ids, dtype=object)])
    names, codes = np.unique(ids, return_inverse=True) if len(ids) else (_empty_ids(), _empty_ints())
    dropped = set(changed) | set(gone)
    snapshot = Snapshot(
        key=old.key,
        generations={a: g for a, g in old.generations.items() if a not in dropped}
        | {a: generations[a] for a in changed},
        ids=ids,
        pages=np.concatenate([old.pages[keep], np.array(new_pages, dtype=object)]),
        ordinals=np.concatenate([old.ordinals[keep], np.array(new_ordinals, dtype=np.int64)]),
        versions=np.concatenate([old.versions[keep], np.array(new_versions, dtype=np.int64)]),
        section_generations=np.concatenate([old.section_generations[keep], np.array(new_generations, dtype=np.int64)]),
        names=names,
        codes=codes.astype(np.int64),
        matrix=matrix,
        templates=np.concatenate([old.template_mask()[keep], np.array(new_templates, dtype=bool)]),
    )
    _publish(snapshot, epoch)
    _warned = False
    return snapshot
