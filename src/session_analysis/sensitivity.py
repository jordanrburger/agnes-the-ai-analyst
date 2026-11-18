from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

NORMAL = "normal"
PENDING = "pending"
RESTRICT = "restrict"
ERASE = "erase"
DECISIONS = (PENDING, NORMAL, RESTRICT, ERASE)

ACTIONS = (RESTRICT, ERASE)


@dataclass(frozen=True)
class Category:
    definition: str
    action: str
    threshold: float


@dataclass(frozen=True)
class SensitivityConfig:
    version: int
    categories: Mapping[str, Category]


DEFAULT_CATEGORIES: Mapping[str, Category] = {
    "mnpi": Category(
        definition=(
            "material non-public information about the organization: unreleased financial results, forecasts or "
            "guidance, mergers and acquisitions, board or investor material"
        ),
        action=RESTRICT,
        threshold=0.7,
    ),
    "personal": Category(
        definition="content that has nothing to do with the user's work",
        action=ERASE,
        threshold=0.8,
    ),
    "pii_high": Category(
        definition=("personal data of customers or employees beyond a name and work email, or any bulk personal data"),
        action=RESTRICT,
        threshold=0.7,
    ),
}


def decide(scores: Mapping[str, float], config: SensitivityConfig) -> str:
    if any(name not in scores for name in config.categories):
        return RESTRICT
    fired = {category.action for name, category in config.categories.items() if scores[name] >= category.threshold}
    if ERASE in fired:
        return ERASE
    if RESTRICT in fired:
        return RESTRICT
    return NORMAL
