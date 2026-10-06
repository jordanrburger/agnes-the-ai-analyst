from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import anyio

from src.repositories import system_secrets_repo, wallet_access_repo, wallet_repo
from src.repositories.wallet_access_pg import credential_secret_name
from src.wallet.access_adapters import ACCESS_SETTING_DEFAULTS, access_setting, adapter_for
from src.wallet.access_network import credential_scope, pinned_get
from src.wallet.access_provision import resume, sync_projection
from src.wallet.notice_recovery import resolve_recovered, sweep_recovered
from src.wallet.notices import GRANT_RECIPIENTS
from src.wallet.units import usd_to_atomic

logger = logging.getLogger(__name__)


@dataclass
class AccessReconcileReport:
    resumed: int = 0
    failed_operations: int = 0
    expired: int = 0
    notices: int = 0
    balances: int = 0
    stale_usage: int = 0
    cleaned: int = 0
    errors: int = 0


def _failed(report: AccessReconcileReport, step: str, exc: BaseException) -> None:
    report.errors += 1
    logger.warning("access-reconcile: %s failed (%s)", step, type(exc).__name__)


def _notify(dedupe_key: str, kind: str, recipients: dict[str, Any], payload: dict[str, Any]) -> bool:
    return bool(wallet_repo().enqueue_notice(dedupe_key, kind, recipients, payload))


async def _each(
    report: AccessReconcileReport, step: str, items: list[Any], handle: Callable[[Any], Awaitable[None]]
) -> None:
    for item in items:
        try:
            await handle(item)
        except Exception as exc:  # noqa: BLE001
            _failed(report, step, exc)


async def _resume_operations(now: datetime, inner: Any, report: AccessReconcileReport) -> None:
    stale = await asyncio.to_thread(wallet_access_repo().stale_operations, now)

    async def handle(credential: dict[str, Any]) -> None:
        report.resumed += 1
        result = await resume(credential["id"], inner=inner)
        if result.status == "failed":
            report.failed_operations += 1

    await _each(report, "resume", stale, handle)


async def _sync_projections(report: AccessReconcileReport) -> None:
    repo = wallet_access_repo()
    pending = await asyncio.to_thread(repo.projection_pending)
    drifted = await asyncio.to_thread(repo.stale_projections)
    access_ids = list(dict.fromkeys([c["access_id"] for c in pending] + drifted))

    async def handle(access_id: str) -> None:
        await asyncio.to_thread(sync_projection, access_id)

    await _each(report, "projection", access_ids, handle)


async def _expire(now: datetime, report: AccessReconcileReport) -> None:
    repo = wallet_access_repo()
    expired = await asyncio.to_thread(repo.expire_due, now)
    report.expired += len(expired)

    async def disable(access: dict[str, Any]) -> None:
        await asyncio.to_thread(sync_projection, access["id"])

    await _each(report, "expiry projection", expired, disable)
    window = timedelta(hours=int(access_setting("access_expiry_notice_hours")))
    unnotified = await asyncio.to_thread(repo.recently_expired, now - window)

    async def notify(access: dict[str, Any]) -> None:
        expires_at = _iso(access["expires_at"])
        payload = {"access_id": access["id"], "adapter": access["adapter"], "expires_at": expires_at}
        if await asyncio.to_thread(
            _notify,
            f"access.expired:{access['id']}:{expires_at}",
            "access.expired",
            {"user_id": access["funding_user_id"]},
            payload,
        ):
            report.notices += 1

    await _each(report, "expiry notice", unnotified, notify)


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


async def _expiring(now: datetime, report: AccessReconcileReport) -> None:
    repo = wallet_access_repo()
    window = timedelta(hours=int(access_setting("access_expiry_notice_hours")))
    accesses = await asyncio.to_thread(repo.expiring_between, now, now + window)

    async def handle(access: dict[str, Any]) -> None:
        credential = await asyncio.to_thread(repo.active_credential, access["id"])
        if credential is None:
            return
        payload = {
            "access_id": access["id"],
            "adapter": access["adapter"],
            "credential_id": credential["id"],
            "expires_at": _iso(access["expires_at"]),
        }
        if await asyncio.to_thread(
            _notify,
            f"access.expiring:{credential['id']}",
            "access.expiring",
            {"user_id": access["funding_user_id"]},
            payload,
        ):
            report.notices += 1

    await _each(report, "expiring", accesses, handle)


async def _stale_usage(now: datetime, report: AccessReconcileReport) -> None:
    after = int(access_setting("access_call_timeout_seconds")) + int(
        access_setting("access_usage_unknown_after_seconds")
    )
    report.stale_usage += await asyncio.to_thread(
        wallet_access_repo().mark_stale_usage_unknown, now - timedelta(seconds=after)
    )


def _low_balance_threshold() -> int:
    try:
        return usd_to_atomic(str(access_setting("access_low_balance_usd")))
    except ValueError:
        logger.warning("access-reconcile: access_low_balance_usd is not a valid amount; using the default")
        return usd_to_atomic(str(ACCESS_SETTING_DEFAULTS["access_low_balance_usd"]))


async def _observe_balance(credential: dict[str, Any], inner: Any) -> int | None:
    token = await asyncio.to_thread(system_secrets_repo().get, credential_secret_name(credential["id"]))
    if not token:
        return None
    adapter = adapter_for(credential["adapter"])
    timeout_s = float(access_setting("access_provision_timeout_seconds"))
    with credential_scope([token]):
        try:
            status, body = await pinned_get(
                adapter.balance_url,
                token,
                timeout_s=timeout_s,
                max_bytes=min(adapter.max_response_bytes, int(access_setting("access_max_receive_bytes"))),
                inner=inner,
                deadline_s=timeout_s,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("access-reconcile: balance poll failed (%s)", type(exc).__name__)
            return None
    if status != 200:
        logger.warning("access-reconcile: balance poll answered HTTP %d", status)
        return None
    try:
        return adapter.parse_balance(body)
    except Exception as exc:  # noqa: BLE001
        logger.warning("access-reconcile: balance unparseable (%s)", type(exc).__name__)
        return None


async def _balances(now: datetime, inner: Any, report: AccessReconcileReport) -> None:
    repo = wallet_access_repo()
    interval = timedelta(minutes=int(access_setting("access_balance_poll_minutes")))
    due = await asyncio.to_thread(repo.balance_poll_due, now - interval)
    threshold = _low_balance_threshold()

    async def handle(credential: dict[str, Any]) -> None:
        balance = await _observe_balance(credential, inner)
        await asyncio.to_thread(repo.record_balance, credential["id"], balance, now)
        report.balances += 1
        if balance is None:
            return
        if balance >= threshold:
            await asyncio.to_thread(
                resolve_recovered,
                wallet_repo(),
                "access.low_balance",
                {"credential_id": credential["id"]},
                "the Purchased Access balance recovered",
            )
            return
        payload = {
            "access_id": credential["access_id"],
            "adapter": credential["adapter"],
            "credential_id": credential["id"],
            "balance_atomic": balance,
            "threshold_atomic": threshold,
        }
        recipients = {**GRANT_RECIPIENTS, "user_id": credential["access_funding_user_id"]}
        if await asyncio.to_thread(
            _notify, f"access.low_balance:{credential['id']}:{now:%Y-%m-%d}", "access.low_balance", recipients, payload
        ):
            report.notices += 1

    await _each(report, "balance", due, handle)


def _clean_item(item: dict[str, Any], now: datetime) -> bool:
    repo = wallet_access_repo()
    if item["kind"] == "recovery":
        return bool(repo.clear_recovery(item["credential_id"]))
    return bool(repo.clean_credential(item["credential_id"], now))


async def _cleanup(now: datetime, report: AccessReconcileReport) -> None:
    repo = wallet_access_repo()
    due = await asyncio.to_thread(repo.cleanup_due, now)
    retention = timedelta(days=int(access_setting("access_recovery_retention_days")))
    orphans = await asyncio.to_thread(repo.orphan_secret_names, now - retention)

    async def handle_due(item: dict[str, Any]) -> None:
        if await asyncio.to_thread(_clean_item, item, now):
            report.cleaned += 1

    async def handle_orphan(name: str) -> None:
        if await asyncio.to_thread(repo.delete_orphan_secret, name, now - retention):
            report.cleaned += 1

    await _each(report, "cleanup", due, handle_due)
    await _each(report, "orphan cleanup", orphans, handle_orphan)


async def reconcile_access(now: datetime, *, inner: Any = None) -> AccessReconcileReport:
    report = AccessReconcileReport()
    steps: list[tuple[str, Callable[[], Awaitable[None]]]] = [
        ("projection", lambda: _sync_projections(report)),
        ("expiry", lambda: _expire(now, report)),
        ("expiring", lambda: _expiring(now, report)),
        ("usage", lambda: _stale_usage(now, report)),
        ("cleanup", lambda: _cleanup(now, report)),
        ("resume", lambda: _resume_operations(now, inner, report)),
        ("balance", lambda: _balances(now, inner, report)),
    ]
    budget = 2 * float(access_setting("access_provision_timeout_seconds"))
    with anyio.move_on_after(budget) as scope:
        for step, run in steps:
            try:
                await run()
            except Exception as exc:  # noqa: BLE001
                _failed(report, step, exc)
    await asyncio.to_thread(
        sweep_recovered, wallet_repo(), access_low_balance_atomic=_low_balance_threshold()
    )
    if scope.cancelled_caught:
        report.errors += 1
        logger.warning("access-reconcile: budget exhausted; the rest waits for the next run")
    return report
