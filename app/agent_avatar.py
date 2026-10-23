from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterable

AGENT_COLORS: tuple[str, ...] = (
    "lime",
    "green",
    "teal",
    "sky",
    "slate",
    "violet",
    "orchid",
    "pink",
    "peach",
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


_FROM_EIGHT: tuple[str, ...] = ("green", "teal", "sky", "slate", "pink", "violet", "orchid", "amber")
_EXTRA: tuple[str, ...] = ("lime", "peach")


BUILTIN_AGENT_COLORS: dict[str, str] = {
    "builtin:account-brief": "amber",
    "builtin:anomaly-watcher": "teal",
    "builtin:board-metrics-pack": "violet",
    "builtin:churn-early-warning": "peach",
    "builtin:cohort-retention": "green",
    "builtin:data-freshness-monitor": "slate",
    "builtin:metric-explainer": "pink",
    "builtin:month-end-close-check": "lime",
    "builtin:pipeline-hygiene-review": "sky",
    "builtin:sql-helper": "orchid",
    "builtin:support-ticket-triage": "amber",
    "builtin:weekly-kpi-digest": "teal",
}


def avatar_colour(seed: str) -> str:
    if seed in BUILTIN_AGENT_COLORS:
        return BUILTIN_AGENT_COLORS[seed]
    h = avatar_hash(seed)
    if (h >> 3) % 5 == 0:
        return _EXTRA[(h >> 6) % 2]
    return _FROM_EIGHT[h % 8]


def new_agent_id(own_ids: Iterable[str], other_ids: Iterable[str] = (), *, attempts: int = 200) -> str:
    counts = [Counter(avatar_colour(i) for i in ids) for ids in (own_ids, other_ids)]

    def score(colour: str) -> tuple[int, ...]:
        return tuple(c[colour] for c in counts)

    candidates = [str(uuid.uuid4()) for _ in range(attempts)]
    return min(candidates, key=lambda c: score(avatar_colour(c)))
