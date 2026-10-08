"""The sklearn surface is one thin adapter, so its tests are correspondingly
thin: does it recover obvious structure, and is it deterministic."""

import math

import pytest

from src.session_analysis.fit import (
    KMeansResult,
    clustering_available,
    kmeans_fit,
    nearest_centroid,
)

pytestmark = pytest.mark.skipif(
    not clustering_available(),
    reason="clustering needs the agnes[embeddings] extra (scikit-learn)",
)


def _unit(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector))
    return [x / norm for x in vector]


def _three_blobs() -> list[list[float]]:
    """Three well-separated, L2-normalized blobs in 4-space, 12 points total."""
    centers = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]]
    points = []
    for index, center in enumerate(centers):
        for jitter in (0.0, 0.01, 0.02, 0.03):
            moved = list(center)
            moved[3] = jitter + index * 0.001
            points.append(_unit(moved))
    return points


def test_kmeans_recovers_three_separated_blobs():
    result = kmeans_fit(_three_blobs(), 3, seed=42)

    assert isinstance(result, KMeansResult)
    assert len(result.labels) == 12
    assert len(result.centroids) == 3
    assert len(result.distances) == 12
    # Each contiguous group of 4 must share one label, and the three groups
    # must use three different labels.
    groups = [set(result.labels[i : i + 4]) for i in (0, 4, 8)]
    assert all(len(group) == 1 for group in groups)
    assert len({next(iter(group)) for group in groups}) == 3


def test_kmeans_is_deterministic_for_a_fixed_seed():
    vectors = _three_blobs()
    first = kmeans_fit(vectors, 3, seed=42)
    second = kmeans_fit(vectors, 3, seed=42)
    assert first.labels == second.labels
    assert first.centroids == second.centroids


def test_kmeans_distances_are_non_negative_and_small_for_tight_blobs():
    result = kmeans_fit(_three_blobs(), 3, seed=42)
    assert all(d >= 0.0 for d in result.distances)
    assert max(result.distances) < 0.1


def test_kmeans_rejects_k_larger_than_n():
    with pytest.raises(ValueError):
        kmeans_fit(_three_blobs(), 99, seed=42)


def test_kmeans_rejects_empty_input():
    with pytest.raises(ValueError):
        kmeans_fit([], 2, seed=42)


def test_nearest_centroid_picks_the_closest_and_reports_distance():
    centroids = [[1.0, 0.0], [0.0, 1.0]]
    index, distance = nearest_centroid([0.9, 0.1], centroids)
    assert index == 0
    assert distance == pytest.approx(math.sqrt(0.01 + 0.01), abs=1e-6)


def test_nearest_centroid_rejects_empty_centroids():
    with pytest.raises(ValueError):
        nearest_centroid([1.0, 0.0], [])
