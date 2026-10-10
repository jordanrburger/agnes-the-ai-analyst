from __future__ import annotations

import asyncio
import base64
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from src import mcp_source_health
from src.repositories import mcp_sources_repo, system_secrets_repo, wallet_access_repo, wallet_repo
from src.repositories.wallet_access_pg import OperationLost, recovery_secret_name
from src.wallet.access_adapters import (
    AccessAdapter,
    AccessExtractionFailed,
    ExtractedCredential,
    access_setting,
    adapter_for,
)
from src.wallet.access_network import PinnedConnection, credential_scope
from src.wallet.notice_recovery import resolve_recovered
from src.wallet.notices import GRANT_RECIPIENTS
from src.wallet.refusals import Refusal, WalletRefused

logger = logging.getLogger(__name__)

ProvisionStatus = Literal["active", "failed", "lost_race", "waiting"]
ResumeStatus = Literal["active", "failed", "lost_race", "waiting", "in_progress", "revoked"]


@dataclass(frozen=True)
class ProvisionResult:
    status: ProvisionStatus
    reason: str | None = None


@dataclass(frozen=True)
class ResumeResult:
    status: ResumeStatus
    reason: str | None = None


@dataclass(frozen=True)
class RecoveryCapture:
    credential_id: str
    operation_token: str

    def capture(self, purchase_id: str, status: int | None, body: bytes | None) -> None:
        if status is None or body is None:
            return
        try:
            wallet_access_repo().store_recovery(self.credential_id, self.operation_token, status, body)
        except OperationLost:
            raise WalletRefused(Refusal.access_operation_lost) from None


PAID_PURCHASE_STATES = frozenset({"signed", "settled"})


def _is_2xx(status: int | None) -> bool:
    return status is not None and 200 <= status <= 299


def _read_recovery(credential_id: str) -> tuple[int, bytes] | None:
    raw = system_secrets_repo().get(recovery_secret_name(credential_id))
    if raw is None:
        return None
    copy = json.loads(raw)
    return int(copy["status"]), base64.b64decode(copy["body_b64"])


def _notify(
    kind: str,
    credential: dict[str, Any],
    access: dict[str, Any],
    purchase: dict[str, Any],
    detail: str | None = None,
) -> None:
    payload: dict[str, Any] = {
        "access_id": access["id"],
        "adapter": access["adapter"],
        "credential_id": credential["id"],
        "amount_atomic": credential["amount_atomic"],
        "purchase_id": purchase["id"],
        "tx_hash": purchase.get("tx_hash"),
    }
    if detail is not None:
        payload["reason"] = detail
    wallet_repo().enqueue_notice(f"{kind}:{credential['id']}", kind, GRANT_RECIPIENTS, payload)


async def _validate(adapter: AccessAdapter, token: str, inner: Any) -> bool:
    from connectors.mcp.client import list_tools_async

    timeout_s = float(access_setting("access_provision_timeout_seconds"))
    pinned = PinnedConnection(adapter.mcp_endpoint, token, timeout_s, int(access_setting("access_max_receive_bytes")))
    try:
        tools = await asyncio.wait_for(list_tools_async({}, pinned=pinned, inner=inner), timeout=timeout_s)
    except Exception as exc:  # noqa: BLE001
        logger.warning("purchased access validation failed (%s)", type(exc).__name__)
        return False
    return adapter.required_upstream_names <= {tool.name for tool in tools}


async def _fail(
    credential: dict[str, Any],
    access: dict[str, Any],
    purchase: dict[str, Any],
    operation_token: str,
    reason: str,
    detail: str | None,
) -> ProvisionResult:
    repo = wallet_access_repo()
    if not await asyncio.to_thread(repo.fail_credential, credential["id"], operation_token, reason):
        return ProvisionResult("lost_race")
    await asyncio.to_thread(_notify, "access.provisioning_failed", credential, access, purchase, detail)
    return ProvisionResult("failed", reason)


async def _store(credential_id: str, operation_token: str, token: str) -> bool:
    repo = wallet_access_repo()
    if await asyncio.to_thread(repo.store_credential, credential_id, operation_token, token):
        return True
    current = await asyncio.to_thread(repo.credential, credential_id)
    return (
        current is not None
        and current["status"] == "pending"
        and current["operation_token"] == operation_token
        and bool(current["credential_stored"])
    )


def _release_outdated(credential: dict[str, Any], operation_token: str) -> None:
    repo = wallet_access_repo()
    active = repo.active_credential(credential["access_id"])
    if active is not None and active["generation"] >= credential["generation"]:
        repo.fail_credential(credential["id"], operation_token, "operation_lost")


async def provision(credential_id: str, operation_token: str, *, inner: Any = None) -> ProvisionResult:
    repo = wallet_access_repo()
    credential = await asyncio.to_thread(repo.credential, credential_id)
    if credential is None:
        return ProvisionResult("lost_race")
    access = await asyncio.to_thread(repo.get_access, credential["access_id"])
    adapter = adapter_for(access["adapter"])
    with credential_scope() as scope:
        copy = await asyncio.to_thread(_read_recovery, credential_id)
        purchase = await asyncio.to_thread(wallet_repo().purchase_for_credential, credential_id)
        if copy is None or not _is_2xx(copy[0]) or purchase is None or purchase["state"] not in PAID_PURCHASE_STATES:
            return ProvisionResult("waiting")
        status, body = copy
        try:
            extracted: ExtractedCredential = adapter.extract(
                status, body, purchased_at=purchase["reserved_at"], now=datetime.now(UTC)
            )
        except AccessExtractionFailed as exc:
            return await _fail(credential, access, purchase, operation_token, "extraction_failed", exc.reason)
        scope.add(extracted.token)
        if not await _store(credential_id, operation_token, extracted.token):
            return ProvisionResult("lost_race")
        if not await _validate(adapter, extracted.token, inner):
            return await _fail(credential, access, purchase, operation_token, "validation_failed", None)
        activated = await asyncio.to_thread(
            repo.activate_credential,
            credential_id,
            operation_token,
            extracted.expires_at,
            extracted.balance_atomic,
        )
        if not activated:
            await asyncio.to_thread(_release_outdated, credential, operation_token)
            return ProvisionResult("lost_race")
        try:
            await asyncio.to_thread(sync_projection, access["id"])
        except Exception as exc:  # noqa: BLE001
            logger.warning("purchased access projection sync failed (%s)", type(exc).__name__)
    return ProvisionResult("active")


def sync_projection(access_id: str) -> None:
    repo = wallet_access_repo()
    access = repo.get_access(access_id)
    if access is None:
        return
    adapter = adapter_for(access["adapter"])
    with repo.access_lock(access_id) as conn:
        active = repo.active_projection_target(access_id, conn=conn)
        enabled = repo.projection_state(access_id, conn=conn)
        mcp_sources_repo().upsert(
            id=access["mcp_source_id"],
            name=f"purchased-{adapter.key}-{access_id}",
            transport="http",
            url=adapter.mcp_endpoint,
            auth_method="bearer",
            scope="shared",
            enabled=enabled,
        )
        repo.set_projection_enabled(access_id, enabled, conn=conn)
    current = repo.active_credential(access_id)
    payer = current["payer_user_id"] if current else access.get("manager_user_id")
    mcp_source_health.record_creator(access["mcp_source_id"], "agent", access.get("buying_agent_id"), funded_by=payer)
    mcp_source_health.reset_for(access["mcp_source_id"])
    if active is None or active["projection_done"]:
        return
    if active["recovery_status"] is not None:
        repo.clear_recovery(active["id"])
    repo.mark_projection_done(active["id"])


def _service() -> Any:
    from src.wallet.service import WalletService

    return WalletService()


async def _settle_active(credential: dict[str, Any]) -> ResumeResult:
    if not credential["projection_done"]:
        try:
            await asyncio.to_thread(sync_projection, credential["access_id"])
        except Exception as exc:  # noqa: BLE001
            logger.warning("purchased access projection sync failed (%s)", type(exc).__name__)
    return ResumeResult("active")


def _as_resume(result: ProvisionResult) -> ResumeResult:
    return ResumeResult(result.status, result.reason)


async def _fail_resume(
    credential: dict[str, Any],
    purchase: dict[str, Any] | None,
    token: str,
    reason: str,
    *,
    discard: bool = False,
    notice: str | None = None,
) -> ResumeResult:
    repo = wallet_access_repo()
    failed = await asyncio.to_thread(
        lambda: repo.fail_credential(credential["id"], token, reason, discard_recovery=discard)
    )
    if not failed:
        return ResumeResult("lost_race")
    if notice is not None and purchase is not None:
        access = await asyncio.to_thread(repo.get_access, credential["access_id"])
        await asyncio.to_thread(_notify, notice, credential, access, purchase, None)
    return ResumeResult("failed", reason)


def late_delivery(credential: dict[str, Any]) -> bool:
    return (
        credential["status"] == "failed"
        and credential["failure_reason"] == "delivery_unrecoverable"
        and _is_2xx(credential["recovery_status"])
    )


async def _recover_late_delivery(credential: dict[str, Any], inner: Any) -> ResumeResult:
    repo = wallet_access_repo()
    token = await asyncio.to_thread(lambda: repo.claim_operation(credential["id"], from_statuses={"failed"}))
    if token is None:
        return ResumeResult("in_progress")
    result = await provision(credential["id"], token, inner=inner)
    if result.status == "active":
        access = await asyncio.to_thread(repo.get_access, credential["access_id"])
        purchase = await asyncio.to_thread(wallet_repo().purchase_for_credential, credential["id"])
        await asyncio.to_thread(_notify, "access.delivery_recovered", credential, access, purchase, None)
        await asyncio.to_thread(
            resolve_recovered,
            wallet_repo(),
            "access.delivery_unrecoverable",
            {"credential_id": credential["id"]},
            "the Purchased Access was delivered after all",
        )
    return _as_resume(result)


async def resume(credential_id: str, *, inner: Any = None, service: Any = None) -> ResumeResult:
    repo = wallet_access_repo()
    credential = await asyncio.to_thread(repo.credential, credential_id)
    if credential is None:
        return ResumeResult("lost_race")
    if credential["status"] == "active":
        return await _settle_active(credential)
    if late_delivery(credential):
        return await _recover_late_delivery(credential, inner)
    if credential["status"] != "pending":
        return ResumeResult("failed", credential["failure_reason"])
    token = await asyncio.to_thread(lambda: repo.claim_operation(credential_id, from_statuses={"pending"}))
    if token is None:
        access = await asyncio.to_thread(repo.get_access, credential["access_id"])
        if access is not None and access["status"] == "revoked":
            return ResumeResult("revoked")
        return ResumeResult("in_progress")
    with credential_scope():
        return await _apply_transition(credential, token, inner, service)


async def _apply_transition(credential: dict[str, Any], token: str, inner: Any, service: Any) -> ResumeResult:
    repo = wallet_access_repo()
    credential_id = credential["id"]
    purchase = await asyncio.to_thread(wallet_repo().purchase_for_credential, credential_id)
    if purchase is None:
        return await _fail_resume(credential, None, token, "abandoned")
    state = purchase["state"]
    if state == "reserved":
        return ResumeResult("waiting")
    if state == "refused" or (state == "released" and purchase["authorization"] is None):
        return await _fail_resume(credential, purchase, token, "purchase_refused", discard=True)
    if state == "released":
        return await _fail_resume(credential, purchase, token, "purchase_released", discard=True)
    current = await asyncio.to_thread(repo.credential, credential_id)
    if _is_2xx(current["recovery_status"]):
        return _as_resume(await provision(credential_id, token, inner=inner))
    capture = RecoveryCapture(credential_id, token)
    wallet = service or _service()
    if state == "signed":
        valid_before = purchase["valid_before"]
        if valid_before is None or datetime.now(UTC) >= valid_before:
            return ResumeResult("waiting")
        try:
            outcome = await wallet.redeliver(purchase["id"], capture, operation_token=token)
        except WalletRefused as exc:
            if exc.code is Refusal.access_operation_lost:
                return ResumeResult("lost_race")
            raise
        if outcome.refusal is not None:
            return ResumeResult("waiting", str(outcome.refusal))
        return _as_resume(await provision(credential_id, token, inner=inner))
    adapter = adapter_for((await asyncio.to_thread(repo.get_access, credential["access_id"]))["adapter"])
    if adapter.settled_replay:
        try:
            await wallet.redeliver_settled(purchase["id"], capture, operation_token=token)
        except WalletRefused as exc:
            if exc.code is Refusal.access_operation_lost:
                return ResumeResult("lost_race")
            raise
        result = await provision(credential_id, token, inner=inner)
        if result.status != "waiting":
            return _as_resume(result)
    return await _fail_resume(
        credential, purchase, token, "delivery_unrecoverable", notice="access.delivery_unrecoverable"
    )
