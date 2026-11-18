from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

NORMAL = "normal"
RESTRICTED = "restricted"
NOT_SAVED = "not_saved"
DECISIONS = (NORMAL, RESTRICTED, NOT_SAVED)

ACTIONS = (RESTRICTED, NOT_SAVED)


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
        action=RESTRICTED,
        threshold=0.7,
    ),
    "personal": Category(
        definition="content that has nothing to do with the user's work",
        action=NOT_SAVED,
        threshold=0.8,
    ),
    "pii_high": Category(
        definition=("personal data of customers or employees beyond a name and work email, or any bulk personal data"),
        action=RESTRICTED,
        threshold=0.7,
    ),
}


def decide(scores: Mapping[str, float], config: SensitivityConfig) -> str:
    if any(name not in scores for name in config.categories):
        return RESTRICTED
    fired = {category.action for name, category in config.categories.items() if scores[name] >= category.threshold}
    if NOT_SAVED in fired:
        return NOT_SAVED
    if RESTRICTED in fired:
        return RESTRICTED
    return NORMAL
