from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterable

AGENT_COLORS: tuple[str, ...] = (
    "mint",
    "aqua",
    "sky",
    "cobalt",
    "navy",
    "violet",
    "orchid",
    "amber",
)

_MASK = 0xFFFFFFFF


def avatar_hash(seed: str) -> int:
    h = 2166136261
    data = seed.encode("utf-16-le", "surrogatepass")
    for i in range(0, len(data), 2):
        h ^= data[i] | (data[i + 1] << 8)
        h = (h * 16777619) & _MASK
    h ^= h >> 13
    h = (h * 0x5BD1E995) & _MASK
    h ^= h >> 15
    return h


def avatar_colour(seed: str) -> str:
    return AGENT_COLORS[avatar_hash(seed) % len(AGENT_COLORS)]


def new_agent_id(own_ids: Iterable[str], other_ids: Iterable[str] = (), *, attempts: int = 200) -> str:
    counts = [Counter(avatar_colour(i) for i in ids) for ids in (own_ids, other_ids)]

    def score(colour: str) -> tuple[int, ...]:
        return tuple(c[colour] for c in counts)

    candidates = [str(uuid.uuid4()) for _ in range(attempts)]
    return min(candidates, key=lambda c: score(avatar_colour(c)))
