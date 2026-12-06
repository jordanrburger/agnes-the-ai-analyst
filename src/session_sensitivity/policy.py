from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Literal

from src.session_sensitivity.contract import CategoryResult

if TYPE_CHECKING:
    from src.session_sensitivity.contract import Provider
    from src.session_sensitivity.events import SessionEvent

PENDING = "pending"
NORMAL = "normal"
RESTRICT = "restrict"
ERASE = "erase"
RECORD = "record"
OFF = "off"
DECISIONS = (PENDING, NORMAL, RESTRICT, ERASE)
ACTIONS = (RESTRICT, ERASE, RECORD, OFF)
PROVIDERS = ("builtin", "http")
AGGREGATES = ("max", "share")
SECRETS = "secrets"
RULE_CATEGORIES = (SECRETS,)
BY_RULE = "rule"
BY_PROVIDER = "provider"
BY_BOTH = "both"
RULE_SOURCES = (BY_RULE, BY_PROVIDER, BY_BOTH)
FLOOR = "floor"
LLM_SCORER = "llm"
DECISION_MODEL_SCORER = "decision_model"
_STRICTNESS = {PENDING: 0, NORMAL: 1, RESTRICT: 2, ERASE: 3}


@dataclass(frozen=True)
class BuiltinCategory:
    question: str
    threshold: float
    aggregate: Literal["max", "share"]


DEFAULT_ACTIONS: Mapping[str, Literal["restrict", "erase", "record", "off"]] = {
    "personal": ERASE,
    "pii_high": ERASE,
    "mnpi": RESTRICT,
    SECRETS: RECORD,
}

DEFAULT_BUILTIN_CATEGORIES: Mapping[str, BuiltinCategory] = {
    "mnpi": BuiltinCategory(
        question=(
            "Does the text contain material non-public information about the organization, such as unreleased "
            "financial results, forecasts or guidance, planned mergers or acquisitions, or board or investor "
            "material?"
        ),
        threshold=70.0,
        aggregate="max",
    ),
    "personal": BuiltinCategory(
        question="Is the text about the user's private life or other matters that have nothing to do with their work?",
        threshold=30.0,
        aggregate="share",
    ),
    "pii_high": BuiltinCategory(
        question=(
            "Does the text contain personal data of customers or employees beyond a name and a work email, such as "
            "government identifiers, financial account or card numbers, health information, home addresses, or "
            "bulk personal records?"
        ),
        threshold=90.0,
        aggregate="max",
    ),
}


@dataclass(frozen=True)
class SensitivityConfig:
    provider: Literal["builtin", "http"] = "builtin"
    http_url: str | None = None
    http_timeout_s: float = 120.0
    http_retries: int = 5
    http_gzip: bool = False
    actions: Mapping[str, Literal["restrict", "erase", "record", "off"]] = field(
        default_factory=lambda: dict(DEFAULT_ACTIONS)
    )
    erase_hold_days: int = 7
    owner_reads_restricted: bool = True
    seal_chars: int = 8000
    tail_after_minutes: int = 60
    quiet_minutes: int = 30
    min_tail_chars: int = 500
    error_after_attempts: int = 24
    concurrency: int = 8
    redecide_max_per_run: int = 50_000
    redecide_pause_ms: int = 0
    builtin_categories: Mapping[str, BuiltinCategory] = field(default_factory=lambda: dict(DEFAULT_BUILTIN_CATEGORIES))
    builtin_questions_version: int = 1
    builtin_scorer: Literal["llm", "decision_model"] = "llm"


@dataclass(frozen=True)
class DecisionChange:
    decision: str
    categories: Mapping[str, object] = field(default_factory=dict)
    versions: Mapping[str, object] = field(default_factory=dict)
    dropped: tuple[str, ...] = ()
    archive: bool = False


def actions_digest(actions: Mapping[str, str]) -> str:
    return hashlib.sha256(json.dumps(dict(actions), sort_keys=True).encode()).hexdigest()[:16]


def erase_delay(config: SensitivityConfig) -> timedelta:
    return timedelta(minutes=config.quiet_minutes, days=config.erase_hold_days)


def questions_version(config: SensitivityConfig) -> int | None:
    return config.builtin_questions_version if config.provider == "builtin" else None


def decide(
    categories: Mapping[str, CategoryResult], actions: Mapping[str, str]
) -> Literal["normal", "restrict", "erase"]:
    fired = {
        actions.get(name) if actions.get(name) in ACTIONS else RESTRICT
        for name, result in categories.items()
        if result.decision == "yes"
    }
    fired -= {RECORD, OFF}
    if ERASE in fired:
        return "erase"
    if fired:
        return "restrict"
    return "normal"


def missing_required(categories: Mapping[str, CategoryResult], actions: Mapping[str, str]) -> bool:
    return any(
        name not in categories for name, action in actions.items() if action != OFF and name not in RULE_CATEGORIES
    )


def missing_rule(categories: Mapping[str, CategoryResult], actions: Mapping[str, str]) -> bool:
    return any(name not in categories for name in RULE_CATEGORIES if actions.get(name) not in (RECORD, OFF))


def rule_categories(events: Sequence[SessionEvent], actions: Mapping[str, str]) -> dict[str, CategoryResult]:
    if actions.get(SECRETS) == OFF:
        return {}
    if any(event.has_secret for event in events):
        return {SECRETS: CategoryResult(score=100.0, decision="yes")}
    return {SECRETS: CategoryResult(score=0.0, decision="no")}


def with_provided(
    rules: Mapping[str, CategoryResult], provided: Mapping[str, CategoryResult]
) -> dict[str, tuple[CategoryResult, str]]:
    merged: dict[str, tuple[CategoryResult, str]] = {}
    for name, rule in rules.items():
        answer = provided.get(name)
        if answer is None or answer.decision != "yes":
            merged[name] = (rule, BY_RULE)
        elif rule.decision == "yes":
            merged[name] = (CategoryResult(score=max(rule.score, answer.score), decision="yes"), BY_BOTH)
        else:
            merged[name] = (answer, BY_PROVIDER)
    return merged


def category_entry(name: str, value: CategoryResult, by: str = BY_RULE, *, floor: bool = False) -> dict[str, object]:
    entry: dict[str, object] = {"score": value.score, "decision": value.decision}
    if name not in RULE_CATEGORIES:
        return entry
    return {**entry, "by": by, FLOOR: True} if floor else {**entry, "by": by}


def stored_categories(raw: object) -> tuple[dict[str, CategoryResult], bool]:
    parsed: dict[str, CategoryResult] = {}
    legacy = False
    if not isinstance(raw, Mapping):
        return parsed, legacy
    for name, entry in raw.items():
        if not isinstance(entry, Mapping):
            continue
        legacy = legacy or (name in RULE_CATEGORIES and entry.get(FLOOR) is True)
        if entry.get("decision") not in ("yes", "no"):
            continue
        if name in RULE_CATEGORIES and entry.get("by") not in RULE_SOURCES:
            legacy = legacy or entry["decision"] == "yes"
            continue
        score = entry.get("score")
        parsed[name] = CategoryResult(
            score=float(score) if isinstance(score, (int, float)) else 0.0, decision=entry["decision"]
        )
    return parsed, legacy


def provided_answers(raw: object) -> dict[str, CategoryResult]:
    if not isinstance(raw, Mapping):
        return {}
    return {
        name: CategoryResult(
            score=float(entry["score"]) if isinstance(entry.get("score"), (int, float)) else 0.0,
            decision=entry["decision"],
        )
        for name, entry in raw.items()
        if name in RULE_CATEGORIES
        and isinstance(entry, Mapping)
        and entry.get("decision") in ("yes", "no")
        and entry.get("by") != BY_RULE
    }


def floor_entry() -> dict[str, object]:
    return {FLOOR: True}


def never_looser(previous: str | None, new: str, *, running: bool) -> str:
    if not running or previous is None:
        return new
    return previous if _STRICTNESS.get(previous, 0) > _STRICTNESS.get(new, 0) else new


def provider_for(config: SensitivityConfig, deadline: float | None = None) -> Provider:
    if config.provider == "http":
        from src.session_sensitivity.http_provider import HttpProvider, vault_token

        return HttpProvider(
            config.http_url or "",
            vault_token,
            config.http_timeout_s,
            config.http_retries,
            deadline=deadline,
            compress=config.http_gzip,
        )
    from src.session_sensitivity.builtin import BuiltinProvider

    from src.repositories import session_classification_repo

    return BuiltinProvider(config, deadline=deadline, answers=session_classification_repo())
