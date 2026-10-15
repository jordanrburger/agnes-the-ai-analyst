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
