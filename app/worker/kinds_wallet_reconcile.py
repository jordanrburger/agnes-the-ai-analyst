from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from src.wallet.chain import chain_client

logger = logging.getLogger(__name__)


def _access_part(now: datetime) -> dict[str, Any]:
    from src.wallet import access_reconcile

    try:
        report = asyncio.run(access_reconcile.reconcile_access(now))
    except Exception as exc:  # noqa: BLE001
        logger.warning("wallet-reconcile: purchased access reconciliation failed (%s)", type(exc).__name__)
        return {"error": type(exc).__name__}
    if report.errors:
        logger.warning("wallet-reconcile: %d purchased access step(s) failed", report.errors)
    return asdict(report)


def run_wallet_reconcile(payload: dict) -> dict[str, Any]:
    from src.repositories import use_pg
    from src.wallet import reconcile

    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    now = datetime.now(UTC)
    try:
        report = reconcile.reconcile_once(now, chain_client)
    except Exception:
        _access_part(now)
        raise
    if report.failures:
        logger.warning("wallet-reconcile: %d wallet(s) not reconciled", len(report.failures))
    return {"status": "ok", **asdict(report), "access": _access_part(now)}
