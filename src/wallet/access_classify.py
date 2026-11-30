from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, TypeVar

from src.repositories import RequiresPostgresBackend, wallet_access_repo


class SourceClassificationUnavailable(Exception):
    def __init__(self) -> None:
        super().__init__("source_classification_unavailable")


class PurchasedSourceRequiresExecutor(Exception):
    def __init__(self) -> None:
        super().__init__("purchased_source_requires_executor")


_T = TypeVar("_T")


def _classify(read: Callable[[Any], _T], when_no_postgres: _T) -> _T:
    try:
        return read(wallet_access_repo())
    except RequiresPostgresBackend:
        return when_no_postgres
    except Exception as exc:
        raise SourceClassificationUnavailable() from exc


def purchased_source_ids() -> frozenset[str]:
    from src.refresh_auth_cache import refresh_cached
    from src.request_memo import memoized

    return memoized(
        ("purchased_source_ids",),
        lambda: refresh_cached(
            ("wallet_access.purchased_source_ids",),
            lambda: _classify(lambda repo: frozenset(repo.purchased_source_ids()), frozenset()),
        ),
    )


def purchased_access_by_source() -> dict[str, str]:
    return _classify(lambda repo: dict(repo.purchased_access_by_source()), {})


def without_purchased(rows: Iterable[dict[str, Any]], key: str = "id") -> list[dict[str, Any]]:
    rows = list(rows)
    if not rows:
        return rows
    purchased = purchased_source_ids()
    return [row for row in rows if row.get(key) not in purchased]


def is_purchased_source(source_id: str | None) -> bool:
    if not source_id:
        return False
    from src.refresh_auth_cache import refresh_cached

    return refresh_cached(
        ("wallet_access.is_source_purchased", source_id),
        lambda: _classify(lambda repo: repo.is_source_purchased(source_id), False),
    )


def refuse_purchased_source(source: dict[str, Any]) -> None:
    if is_purchased_source(source.get("id")):
        raise PurchasedSourceRequiresExecutor()
