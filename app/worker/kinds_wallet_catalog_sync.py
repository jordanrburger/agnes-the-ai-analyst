from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from src.repositories import wallet_repo


class WalletCatalogSyncFailed(RuntimeError):
    pass


def _wallet_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("wallet"))


def run_wallet_catalog_sync(payload: dict) -> dict[str, Any]:
    from src.repositories import use_pg

    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    if not _wallet_enabled():
        return {"status": "skipped", "reason": "wallet_disabled"}
    from src.wallet.catalog import sync_catalog

    report = sync_catalog(wallet_repo(), datetime.now(UTC))
    if report.status == "failed":
        raise WalletCatalogSyncFailed(report.error or "catalog sync failed")
    return asdict(report)
