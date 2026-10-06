from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from src.wallet.chain import chain_client

logger = logging.getLogger(__name__)


def _run_unjoined(coro: Coroutine[Any, Any, Any]) -> Any:
    loop = asyncio.new_event_loop()
    executor = ThreadPoolExecutor(thread_name_prefix="access-reconcile")
    loop.set_default_executor(executor)
    try:
        return loop.run_until_complete(coro)
    finally:
        for task in asyncio.all_tasks(loop):
            task.cancel()
        executor.shutdown(wait=False, cancel_futures=True)
        loop.close()


def _access_part(now: datetime) -> dict[str, Any]:
    from src.wallet import access_reconcile

    try:
        report = _run_unjoined(access_reconcile.reconcile_access(now))
    except Exception as exc:  # noqa: BLE001
        logger.warning("wallet-reconcile: purchased access reconciliation failed (%s)", type(exc).__name__)
        return {"error": type(exc).__name__}
    if report.errors:
        logger.warning("wallet-reconcile: %d purchased access step(s) failed", report.errors)
    return asdict(report)


def _deliver_access_notices() -> int:
    from src.repositories import wallet_repo
    from src.wallet.notices import deliver_pending

    try:
        delivered, _failed = deliver_pending(wallet_repo())
    except Exception:
        logger.exception("wallet-reconcile: purchased access notice delivery failed")
        return 0
    return delivered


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
        _deliver_access_notices()
        raise
    if report.failures:
        logger.warning("wallet-reconcile: %d wallet(s) not reconciled", len(report.failures))
    access = _access_part(now)
    report.notices_delivered += _deliver_access_notices()
    return {"status": "ok", **asdict(report), "access": access}
