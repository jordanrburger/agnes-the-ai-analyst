"""The ONLY numpy/sklearn surface in this package (design 2026-09-16).

Both imports live inside function bodies, so ``import src.session_analysis``
still succeeds on an instance without the ``embeddings`` extra — the package's
purity contract is about I/O, but its IMPORTABILITY has to survive a default
image too.

Why plain KMeans is correct rather than an approximation: ``src.ingest.
embeddings.embed_texts`` returns L2-normalized vectors
(``normalize_embeddings=True``), and Euclidean KMeans over unit vectors IS
spherical/cosine clustering. Nothing here is compensating for a mismatch
between the metric we want and the metric we run.
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass

MAX_SEED_CANDIDATES = 200


def clustering_available() -> bool:
    """True when scikit-learn is importable, without importing it.

    Mirrors ``src.ingest.embeddings.embedding_capability``'s discipline: a
    labeling path must be able to ask "could we cluster" without paying an
    import that drags scipy and numpy into a process that will never use them.
    """
    return importlib.util.find_spec("sklearn") is not None


@dataclass(frozen=True)
class KMeansResult:
    labels: list[int]
    centroids: list[list[float]]
    distances: list[float]


def kmeans_fit(
    vectors: list[list[float]],
    k: int,
    *,
    seed: int,
    n_init: int = 10,
    init: list[list[float]] | None = None,
) -> KMeansResult:
    """Cluster ``vectors`` into ``k`` groups; returns labels, centroids, distances.

    ``distances`` is each point's Euclidean distance to its OWN centroid. It is
    stored per assignment because it is the only thing that later tells an
    operator whether a conversation landed somewhere sensible or merely
    somewhere least-wrong.
    """
    if not vectors:
        raise ValueError("kmeans_fit needs at least one vector")
    if k > len(vectors):
        raise ValueError(f"k={k} exceeds n={len(vectors)}")
    if init is not None and len(init) != k:
        raise ValueError(f"init has {len(init)} centres, k={k}")

    import numpy as np
    from sklearn.cluster import KMeans  # type: ignore

    matrix = np.asarray(vectors, dtype=np.float32)
    model = KMeans(
        n_clusters=k,
        init="k-means++" if init is None else np.asarray(init, dtype=np.float32),
        n_init=n_init if init is None else 1,
        random_state=seed,
    ).fit(matrix)

    centroids = model.cluster_centers_
    labels = model.labels_
    distances = np.linalg.norm(matrix - centroids[labels], axis=1)

    return KMeansResult(
        labels=[int(x) for x in labels],
        centroids=[[float(x) for x in row] for row in centroids],
        distances=[float(x) for x in distances],
    )


def warm_start_centres(
    previous: list[list[float]],
    vectors: list[list[float]],
    k: int,
) -> list[list[float]]:
    if k <= 0:
        raise ValueError(f"warm_start_centres needs k >= 1, got k={k}")
    if k <= len(previous):
        return [list(c) for c in previous[:k]]
    if not vectors:
        raise ValueError("warm_start_centres needs vectors to seed extra centres")

    import numpy as np

    matrix = np.asarray(vectors, dtype=np.float32)
    centres = [np.asarray(c, dtype=np.float32) for c in previous]
    nearest = np.full(len(matrix), np.inf, dtype=np.float32)
    for centre in centres:
        nearest = np.minimum(nearest, np.linalg.norm(matrix - centre, axis=1))
    while len(centres) < k:
        index = int(np.argmax(nearest))
        centres.append(matrix[index])
        nearest = np.minimum(nearest, np.linalg.norm(matrix - matrix[index], axis=1))
    return [[float(x) for x in c] for c in centres]


def split_start_centres(
    previous: list[list[float]],
    vectors: list[list[float]],
    k: int,
) -> list[list[float]]:
    if k <= len(previous):
        return warm_start_centres(previous, vectors, k)
    if not vectors:
        raise ValueError("split_start_centres needs vectors to seed extra centres")

    import numpy as np

    matrix = np.asarray(vectors, dtype=np.float32)
    step = max(1, (len(matrix) + MAX_SEED_CANDIDATES - 1) // MAX_SEED_CANDIDATES)
    candidates = matrix[::step]
    to_candidate = np.sum(matrix**2, axis=1, keepdims=True) + np.sum(candidates**2, axis=1) - 2 * matrix @ candidates.T
    centres = [np.asarray(c, dtype=np.float32) for c in previous]
    nearest = np.full(len(matrix), np.inf, dtype=np.float32)
    for centre in centres:
        nearest = np.minimum(nearest, np.sum((matrix - centre) ** 2, axis=1))
    while len(centres) < k:
        gain = np.maximum(nearest[:, None] - to_candidate, 0.0).sum(axis=0)
        best = int(np.argmax(gain))
        centres.append(candidates[best])
        nearest = np.minimum(nearest, to_candidate[:, best])
    return [[float(x) for x in c] for c in centres]


def cosine_matrix(rows: list[list[float]], cols: list[list[float]]) -> list[list[float]]:
    if not rows or not cols:
        return [[] for _ in rows]

    import numpy as np

    a = np.asarray(rows, dtype=np.float64)
    b = np.asarray(cols, dtype=np.float64)
    a = a / np.maximum(np.linalg.norm(a, axis=1, keepdims=True), 1e-12)
    b = b / np.maximum(np.linalg.norm(b, axis=1, keepdims=True), 1e-12)
    return [[float(x) for x in row] for row in a @ b.T]


def max_weight_assignment(weights: list[list[float]]) -> list[tuple[int, int]]:
    if not weights or not weights[0]:
        return []

    import numpy as np

    w = np.asarray(weights, dtype=np.float64)
    n_rows, n_cols = w.shape
    size = max(n_rows, n_cols)
    cost = np.zeros((size + 1, size + 1), dtype=np.float64)
    cost[1 : n_rows + 1, 1 : n_cols + 1] = -w
    u = np.zeros(size + 1, dtype=np.float64)
    v = np.zeros(size + 1, dtype=np.float64)
    owner = np.zeros(size + 1, dtype=np.int64)
    way = np.zeros(size + 1, dtype=np.int64)
    for row in range(1, size + 1):
        owner[0] = row
        col = 0
        min_slack = np.full(size + 1, np.inf, dtype=np.float64)
        used = np.zeros(size + 1, dtype=bool)
        while True:
            used[col] = True
            current_row = owner[col]
            free = ~used
            slack = cost[current_row] - u[current_row] - v
            better = free & (slack < min_slack)
            min_slack[better] = slack[better]
            way[better] = col
            candidates = np.where(free, min_slack, np.inf)
            next_col = int(np.argmin(candidates))
            delta = candidates[next_col]
            u[owner[used]] += delta
            v[used] -= delta
            min_slack[free] -= delta
            col = next_col
            if owner[col] == 0:
                break
        while col:
            previous = way[col]
            owner[col] = owner[previous]
            col = previous
    return sorted(
        (int(owner[c]) - 1, c - 1) for c in range(1, size + 1) if 0 < owner[c] <= n_rows and c <= n_cols
    )


def nearest_centroid(vector: list[float], centroids: list[list[float]]) -> tuple[int, float]:
    """Index of the closest centroid and the distance to it.

    This is the whole of the incremental assign step: one conversation against
    k centroids, no model refit and no LLM call.
    """
    if not centroids:
        raise ValueError("nearest_centroid needs at least one centroid")

    import numpy as np

    distances = np.linalg.norm(
        np.asarray(centroids, dtype=np.float32) - np.asarray(vector, dtype=np.float32),
        axis=1,
    )
    index = int(np.argmin(distances))
    return index, float(distances[index])
