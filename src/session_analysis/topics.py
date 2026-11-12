"""Topic post-processing (design 2026-09-16) — pure and stdlib-only.

Everything here operates on plain lists of labels, distances and keys rather
than on vectors, which is deliberate: this is where a bug would be silent
(clusters that look "a bit off" is not a bug report anyone can act on), so it
is the part that must be testable without a model.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass

#: Reserved id for the miscellaneous bucket. Survivor topics are numbered
#: from 1, so 0 always means "collapsed sliver" and never a real topic.
MISC_TOPIC_ID = 0


def choose_k(n: int, *, target_topic_size: int, max_topics: int) -> int:
    """Pick k from the corpus size and a target topic size.

    Deliberately NOT a silhouette sweep. A sweep multiplies runtime by the
    candidate count for a score that is notoriously flat on cosine-normalized
    384-dim text embeddings, and the real constraint on k here is not a
    statistical optimum — it is how many topics a human can review and the
    naming increment can afford. Sizing k by target topic size states that
    constraint directly instead of laundering it through a metric that does
    not measure it.
    """
    if n <= 0:
        raise ValueError(f"choose_k needs a non-empty corpus, got n={n}")
    topic_size = max(target_topic_size, round(math.sqrt(n)))
    return max(min(2, n), min(max_topics, n, round(n / topic_size)))


def collapse_small_topics(labels: list[int], *, min_topic_size: int) -> list[int]:
    """Collapse under-sized clusters into MISC_TOPIC_ID, renumbering the rest.

    KMeans has no notion of an outlier and will happily emit two-member
    slivers. Those are worth neither a row on the page nor — in the naming
    increment — an LLM call each, so they go to one bucket.

    Survivors are renumbered from 1 in sorted order of their original label,
    so the same fit always produces the same topic ids.
    """
    counts = Counter(labels)
    survivors = sorted(label for label, count in counts.items() if count >= min_topic_size)
    remap = {label: index + 1 for index, label in enumerate(survivors)}
    return [remap.get(label, MISC_TOPIC_ID) for label in labels]


def carry_topic_ids(labels: list[int], previous_ids: list[int], *, min_topic_size: int) -> list[int]:
    counts = Counter(labels)
    survivors = sorted(label for label, count in counts.items() if count >= min_topic_size)
    next_id = max(previous_ids, default=MISC_TOPIC_ID) + 1
    remap: dict[int, int] = {}
    for label in survivors:
        if label < len(previous_ids):
            remap[label] = previous_ids[label]
        else:
            remap[label] = next_id
            next_id += 1
    return [remap.get(label, MISC_TOPIC_ID) for label in labels]


@dataclass(frozen=True)
class TopicSummary:
    topic_id: int
    size: int
    mean_distance: float
    medoid_key: tuple[str, str]
    is_misc: bool


def summarize_topics(
    topic_ids: list[int],
    distances: list[float],
    keys: list[tuple[str, str]],
) -> list[TopicSummary]:
    """Per-topic size, mean distance and medoid, ordered by topic id.

    The medoid is the member nearest the centroid; its ``task_label`` becomes
    the topic's provisional name. Ties break on the smaller key so a re-run
    over identical input yields an identical name.
    """
    if not (len(topic_ids) == len(distances) == len(keys)):
        raise ValueError(f"ragged input: {len(topic_ids)} topic_ids, {len(distances)} distances, {len(keys)} keys")

    grouped: dict[int, list[tuple[float, tuple[str, str]]]] = {}
    for topic_id, distance, key in zip(topic_ids, distances, keys):
        grouped.setdefault(topic_id, []).append((distance, key))

    summaries = []
    for topic_id in sorted(grouped):
        members = grouped[topic_id]
        _medoid_distance, medoid_key = min(members)
        summaries.append(
            TopicSummary(
                topic_id=topic_id,
                size=len(members),
                mean_distance=sum(d for d, _ in members) / len(members),
                medoid_key=medoid_key,
                is_misc=topic_id == MISC_TOPIC_ID,
            )
        )
    return summaries
