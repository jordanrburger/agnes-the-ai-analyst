from __future__ import annotations

import logging
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from src.wallet.chain import chain_client

logger = logging.getLogger(__name__)


def run_wallet_reconcile(payload: dict) -> dict[str, Any]:
    from src.repositories import use_pg

    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    from src.wallet.reconcile import reconcile_once

    report = reconcile_once(datetime.now(UTC), chain_client)
    if report.failures:
        logger.warning("wallet-reconcile: %d wallet(s) not reconciled", len(report.failures))
    return {"status": "ok", **asdict(report)}
