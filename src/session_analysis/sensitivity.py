from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

NORMAL = "normal"
RESTRICTED = "restricted"
NOT_SAVED = "not_saved"
DECISIONS = (NORMAL, RESTRICTED, NOT_SAVED)

ACTIONS = (RESTRICTED, NOT_SAVED)

MAX_REASON_CHARS = 160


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


@dataclass(frozen=True)
class Sensitivity:
    scores: Mapping[str, float]
    reasons: Mapping[str, str]


def sensitivity_section(config: SensitivityConfig) -> str:
    lines = "\n".join(f"- {name}: {category.definition}" for name, category in config.categories.items())
    return (
        "Also score how sensitive the conversation is. For each category below return a probability from 0 to 1 "
        "that the conversation belongs to it, and a reason of 12 words or fewer that quotes no content from the "
        "conversation:\n"
        f"{lines}\n"
        "Score the whole conversation, including tool results. When unsure, give the higher probability."
    )


def sensitivity_property(config: SensitivityConfig) -> dict:
    item = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "probability": {"type": "number", "description": "0.0 (certainly not) to 1.0 (certainly)."},
            "reason": {"type": "string"},
        },
        "required": ["probability", "reason"],
    }
    names = list(config.categories)
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {name: item for name in names},
        "required": names,
    }


def parse_sensitivity(payload: Any, config: SensitivityConfig) -> Sensitivity:
    block = payload if isinstance(payload, dict) else {}
    scores: dict[str, float] = {}
    reasons: dict[str, str] = {}
    for name in config.categories:
        entry = block.get(name)
        if not isinstance(entry, dict):
            continue
        raw = entry.get("probability")
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or math.isnan(raw):
            continue
        scores[name] = max(0.0, min(1.0, float(raw)))
        reason = entry.get("reason")
        reasons[name] = reason.strip()[:MAX_REASON_CHARS] if isinstance(reason, str) else ""
    return Sensitivity(scores=scores, reasons=reasons)


def decide(scores: Mapping[str, float], config: SensitivityConfig) -> str:
    if any(name not in scores for name in config.categories):
        return RESTRICTED
    fired = {category.action for name, category in config.categories.items() if scores[name] >= category.threshold}
    if NOT_SAVED in fired:
        return NOT_SAVED
    if RESTRICTED in fired:
        return RESTRICTED
    return NORMAL
