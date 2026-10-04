from __future__ import annotations

from collections.abc import Callable
from typing import Any

from src.repositories import RequiresPostgresBackend, wallet_access_repo


class SourceClassificationUnavailable(Exception):
    def __init__(self) -> None:
        super().__init__("source_classification_unavailable")


class PurchasedSourceRequiresExecutor(Exception):
    def __init__(self) -> None:
        super().__init__("purchased_source_requires_executor")


def _classify[T](read: Callable[[Any], T], when_no_postgres: T) -> T:
    try:
        return read(wallet_access_repo())
    except RequiresPostgresBackend:
        return when_no_postgres
    except Exception as exc:
        raise SourceClassificationUnavailable() from exc


def purchased_source_ids() -> frozenset[str]:
    return _classify(lambda repo: frozenset(repo.purchased_source_ids()), frozenset())


def is_purchased_source(source_id: str | None) -> bool:
    if not source_id:
        return False
    return _classify(lambda repo: repo.access_for_source(source_id) is not None, False)


def refuse_purchased_source(source: dict[str, Any]) -> None:
    if is_purchased_source(source.get("id")):
        raise PurchasedSourceRequiresExecutor()
