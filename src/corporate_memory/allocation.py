from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

T = TypeVar("T")

ORGANISATION = "organisation"
PERSONAL = "personal"
AGENT = "agent"
REPOSITORY = "repository"
SCOPES: tuple[str, ...] = (ORGANISATION, PERSONAL, AGENT)

DEFAULT_TOTAL = 15_000
MAX_TOTAL = 200_000
DEFAULT_SHARES: Mapping[str, float] = {ORGANISATION: 0.4, PERSONAL: 0.4, AGENT: 0.2}
SETTING_KEYS: Mapping[str, str] = {
    ORGANISATION: "rules_share_organisation",
    PERSONAL: "rules_share_personal",
    AGENT: "rules_share_agent",
}
TOTAL_KEY = "rules_budget_tokens"
DEFAULT_REPOSITORY_SHARE = 0.5
REPOSITORY_SETTING_KEY = "rules_share_repository"


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


@dataclass(frozen=True)
class RulesBudget:
    total: int
    organisation: float
    personal: float
    agent: float
    repository: float = DEFAULT_REPOSITORY_SHARE

    @classmethod
    def default(cls) -> RulesBudget:
        return cls.from_settings({})

    @classmethod
    def from_settings(cls, raw: Mapping[str, Any] | None) -> RulesBudget:
        raw = raw if isinstance(raw, Mapping) else {}
        total = _number(raw.get(TOTAL_KEY))
        total_tokens = DEFAULT_TOTAL if total is None else int(min(max(total, 0), MAX_TOTAL))
        shares: dict[str, float] = {}
        for scope in SCOPES:
            share = _number(raw.get(SETTING_KEYS[scope]))
            shares[scope] = DEFAULT_SHARES[scope] if share is None else min(max(share, 0.0), 1.0)
        weight = sum(shares.values())
        if weight <= 0:
            shares, weight = dict(DEFAULT_SHARES), sum(DEFAULT_SHARES.values())
        repository = _number(raw.get(REPOSITORY_SETTING_KEY))
        return cls(
            total_tokens,
            *(shares[scope] / weight for scope in SCOPES),
            DEFAULT_REPOSITORY_SHARE if repository is None else min(max(repository, 0.0), 1.0),
        )

    def share(self, scope: str) -> float:
        if scope == REPOSITORY:
            return self.personal * self.repository
        return float(getattr(self, scope))


def tokens_for(text: str) -> int:
    return -(-len(text) // 4)


def greedy(  # noqa: UP047
    ranked: Sequence[T], cost: Callable[[T], int], limit: int
) -> list[T]:
    chosen: list[T] = []
    remaining = limit
    for entry in ranked:
        spend = cost(entry)
        if spend <= remaining:
            chosen.append(entry)
            remaining -= spend
    return chosen


def quota(budget: RulesBudget, scope: str) -> int:
    return int(budget.total * budget.share(scope))


def _spent(  # noqa: UP047
    entries: Sequence[T], cost: Callable[[T], int]
) -> int:
    return sum(cost(entry) for entry in entries)


def _shares(budget: RulesBudget, ranked: Mapping[str, Sequence[Any]]) -> dict[str, float]:
    shares = {scope: budget.share(scope) for scope in SCOPES}
    if ranked.get(REPOSITORY):
        shares[REPOSITORY] = budget.share(REPOSITORY)
        shares[PERSONAL] -= shares[REPOSITORY]
    return shares


def allocate(  # noqa: UP047
    budget: RulesBudget, ranked: Mapping[str, Sequence[T]], cost: Callable[[T], int]
) -> dict[str, list[T]]:
    shares = _shares(budget, ranked)
    lists = {scope: list(ranked.get(scope) or ()) for scope in shares}
    limits = {scope: int(budget.total * shares[scope]) for scope in shares}
    picks = {scope: greedy(lists[scope], cost, limits[scope]) for scope in shares}
    if REPOSITORY in shares:
        for taker, giver in ((PERSONAL, REPOSITORY), (REPOSITORY, PERSONAL)):
            unused = limits[giver] - _spent(picks[giver], cost)
            if unused > 0 and len(picks[taker]) < len(lists[taker]):
                limits[giver] -= unused
                limits[taker] += unused
                picks[taker] = greedy(lists[taker], cost, limits[taker])
    spare = budget.total - sum(_spent(picks[scope], cost) for scope in shares)
    hungry = [scope for scope in shares if len(picks[scope]) < len(lists[scope])]
    weight = sum(shares[scope] for scope in hungry)
    if spare > 0 and hungry:
        granted = 0
        for scope in hungry:
            extra = int(spare * shares[scope] / weight) if weight > 0 else 0
            limits[scope] = _spent(picks[scope], cost) + extra
            granted += extra
        leftover = spare - granted
        for scope in hungry:
            limits[scope] += leftover
            picks[scope] = greedy(lists[scope], cost, limits[scope])
            leftover = limits[scope] - _spent(picks[scope], cost)
            limits[scope] -= leftover
    return picks
