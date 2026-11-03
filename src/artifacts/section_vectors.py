from __future__ import annotations

import threading
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

LOAD_CHUNK = 200


@dataclass(frozen=True)
class Snapshot:
    key: tuple
    generations: dict[str, int] = field(default_factory=dict)
    ids: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=object))
    pages: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=object))
    ordinals: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=np.int64))
    versions: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=np.int64))
    matrix: np.ndarray = field(default_factory=lambda: np.empty((0, 0), dtype=np.float32))

    def sections(self, query: Sequence[float], ann: int, include_ids: Collection[str]) -> dict[str, list]:
        empty: dict[str, list] = {k: [] for k in ("v_artifact", "v_page", "v_ordinal", "v_version", "v_sim", "v_near")}
        if not len(self.ids):
            return empty
        q = _normalise(np.asarray(query, dtype=np.float32).reshape(1, -1))[0]
        if q.shape[0] != self.matrix.shape[1]:
            return empty
        sims = self.matrix @ q
        count = min(max(1, int(ann)), len(sims))
        top = np.argpartition(-sims, count - 1)[:count] if count < len(sims) else np.arange(len(sims))
        near = set(self.ids[top].tolist())
        wanted = near | set(include_ids)
        chosen = np.flatnonzero(np.isin(self.ids, list(wanted)))
        return {
            "v_artifact": self.ids[chosen].tolist(),
            "v_page": self.pages[chosen].tolist(),
            "v_ordinal": self.ordinals[chosen].tolist(),
            "v_version": self.versions[chosen].tolist(),
            "v_sim": sims[chosen].astype(float).tolist(),
            "v_near": [a in near for a in self.ids[chosen].tolist()],
        }


def _normalise(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return matrix / norms


_LOCK = threading.Lock()
_SNAPSHOT: Snapshot | None = None


def reset() -> None:
    global _SNAPSHOT
    with _LOCK:
        _SNAPSHOT = None


def refresh(sections: Any, fingerprint: str, dimensions: int) -> Snapshot:
    global _SNAPSHOT
    key = (sections.cache_key(), fingerprint, int(dimensions))
    with _LOCK:
        old = _SNAPSHOT if _SNAPSHOT is not None and _SNAPSHOT.key == key else Snapshot(key=key)
        generations = sections.generations()
        changed = [a for a, g in generations.items() if old.generations.get(a) != g]
        gone = [a for a in old.generations if a not in generations]
        if not changed and not gone:
            _SNAPSHOT = old
            return old
        drop = np.isin(old.ids, changed + gone) if len(old.ids) else np.zeros(0, dtype=bool)
        keep = ~drop
        parts_ids, parts_pages, parts_ord, parts_ver, parts_mat = (
            [old.ids[keep]],
            [old.pages[keep]],
            [old.ordinals[keep]],
            [old.versions[keep]],
            [old.matrix[keep]] if len(old.ids) else [],
        )
        for start in range(0, len(changed), LOAD_CHUNK):
            rows = sections.vectors(changed[start : start + LOAD_CHUNK], fingerprint, dimensions)
            if not rows:
                continue
            parts_ids.append(np.array([r[0] for r in rows], dtype=object))
            parts_pages.append(np.array([r[1] for r in rows], dtype=object))
            parts_ord.append(np.array([r[2] for r in rows], dtype=np.int64))
            parts_ver.append(np.array([r[3] for r in rows], dtype=np.int64))
            parts_mat.append(_normalise(np.array([r[4] for r in rows], dtype=np.float32)))
        fresh = Snapshot(
            key=key,
            generations=generations,
            ids=np.concatenate(parts_ids),
            pages=np.concatenate(parts_pages),
            ordinals=np.concatenate(parts_ord),
            versions=np.concatenate(parts_ver),
            matrix=np.concatenate(parts_mat) if parts_mat else np.empty((0, int(dimensions)), dtype=np.float32),
        )
        _SNAPSHOT = fresh
        return fresh
