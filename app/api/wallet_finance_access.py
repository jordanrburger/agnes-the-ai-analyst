from __future__ import annotations

import asyncio
import csv
import functools
import io
import logging
from dataclasses import replace
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import JSONResponse

from app.api.wallet_access import AccessIdPath, _call_error, _error
from app.api.wallet_access_models import (
    AccessCallError,
    AccessCallResponse,
    AccessTestCallBody,
    AccessToolResult,
    AccessUsageList,
    AccessUsageRow,
    AccessView,
    FinanceAccessList,
    FinanceSharingBody,
    FinanceUsageGroupBy,
    ReasonBody,
    RevocationBody,
)
from app.api.wallet_caller import WalletCaller, resolve_wallet_caller
from app.api.wallet_finance import _csv_cell
from app.api.wallet_purchases import WalletError
from app.auth.access import WALLET_READ_IDS, require_any_resource_access, require_resource_access
from app.auth.dependencies import require_human_credential
from app.cursor import MAX_OFFSET
from app.resource_types import ResourceType
from src.audit_helpers import log_safe
from src.repositories import RequiresPostgresBackend, wallet_access_repo
from src.wallet.access import ReprovisionFailed, access_view, finance_views, reprovision
from src.wallet.access_adapters import adapter_for, adapter_tool
from src.wallet.access_executor import execute
from src.wallet.access_policy import finance_narrow, finance_revoke, finance_unlock, parse_sharing
from src.wallet.control_audit import ControlAudit, ControlAuditFailed
from src.wallet.refusals import Refusal, WalletRefused

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/wallet/finance", tags=["wallet-finance"])

_wallet_reader = require_any_resource_access(ResourceType.WALLET, WALLET_READ_IDS)

AccessStatusFilter = Literal["provisioning", "active", "provisioning_failed", "failed", "expired", "revoked"]
_USAGE_COLUMNS = ("key", "total", "started", "ok", "denied", "upstream_error", "timeout", "cancelled", "unknown")
_GROUP_NOTE = (
    "A call allowed through several shared groups counts once in each of them, so group totals overlap"
    " and do not add up to the number of calls."
)
_STATUS = {
    Refusal.access_not_found: 404,
    Refusal.invalid_sharing: 422,
    Refusal.access_adapter_unknown: 422,
    Refusal.access_revoked: 409,
    Refusal.renewal_in_flight: 409,
    Refusal.nothing_to_reprovision: 409,
}
_NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"model": WalletError, "description": "No such Purchased Access."}}
_CONFLICT: dict[int | str, dict[str, Any]] = {
    409: {"model": WalletError, "description": "The access's state does not allow it; `error` says why."}
}


def _refused(exc: WalletRefused) -> JSONResponse:
    return _error(_STATUS.get(exc.code, 403), exc.code.value, exc.detail or None)


async def _audit(actor: dict, action: str, access_id: str, params: dict[str, Any]) -> None:
    await asyncio.to_thread(
        log_safe,
        user_id=actor["id"],
        action=action,
        resource=f"purchased_access:{access_id}",
        params={"access_id": access_id, **params},
    )


def _finance_list(
    caller: WalletCaller,
    status: str | None,
    adapter: str | None,
    funding_user_id: str | None,
    limit: int,
    offset: int,
    q: str | None = None,
) -> FinanceAccessList:
    repo = wallet_access_repo()
    key = adapter_for(adapter).key if adapter else None
    rows = repo.list_accesses(
        adapter=key,
        statuses={status} if status else None,
        funding_user_id=funding_user_id,
        newest_first=True,
        limit=limit + 1,
        offset=offset,
        q=q,
        search_people=True,
    )
    page = rows[:limit]
    next_offset = offset + limit if len(rows) > limit else None
    ids = [access["id"] for access in page]
    usage = {row["key"]: row for row in repo.usage_summary(group_by="access", access_ids=ids)} if ids else {}
    return FinanceAccessList(accesses=finance_views(page, caller, usage), next_offset=next_offset)


@router.get(
    "/access",
    dependencies=[Depends(_wallet_reader)],
    response_model=FinanceAccessList,
    responses={422: {"model": WalletError, "description": "Unknown Access Adapter."}},
)
async def list_finance_access(
    status: AccessStatusFilter | None = Query(None, description="Only accesses in this status"),
    adapter: str | None = Query(None, max_length=64, description="Only this Access Adapter, e.g. apify"),
    funding_user_id: str | None = Query(
        None, max_length=64, description="Only accesses this Funding User paid for in any generation"
    ),
    limit: int = Query(100, ge=1, le=500, description="Most accesses returned, newest first"),
    offset: int = Query(0, ge=0, le=MAX_OFFSET, description="Accesses to skip; pass the previous page's next_offset"),
    q: str | None = Query(
        None,
        max_length=200,
        description="Only accesses whose service, buying agent or Funding User holds every word, ignoring case and accents",
    ),
    caller: WalletCaller = Depends(resolve_wallet_caller),
):
    """Every Purchased Access across all users, newest first, for finance (an Admin, a holder of the
    Agent Wallet grant, or a Finance Reader). Each carries the safe metadata, the finance lock and revocation,
    its Access Usage counted per outcome, every credential generation (`outcome` labels a failed one as `failed_unpaid`,
    `failed_paid` or `paid_lost_activation` — paid, but a newer generation became active first), and
    `reprovisionable` when finance can re-run provisioning. A balance that could not be read is `unknown`,
    never zero. Never a credential. Not gated by the `wallet` switch. Reached by `wallet_access_overview`
    and `agnes admin wallet access list`."""
    try:
        return await asyncio.to_thread(_finance_list, caller, status, adapter, funding_user_id, limit, offset, q)
    except WalletRefused as exc:
        return _refused(exc)


def _usage_csv(rows: list[dict[str, Any]], note: str | None) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    if note:
        writer.writerow(["note", note])
    writer.writerow(_USAGE_COLUMNS)
    for row in rows:
        writer.writerow([_csv_cell(row[column]) for column in _USAGE_COLUMNS])
    return out.getvalue()


@router.get(
    "/access/usage",
    dependencies=[Depends(_wallet_reader)],
    response_model=AccessUsageList,
)
async def get_finance_access_usage(
    since: datetime | None = Query(None, description="Only calls started at or after this time"),
    until: datetime | None = Query(None, description="Only calls started before this time"),
    group_by: FinanceUsageGroupBy = Query("user", description="user, agent, group, access or tool"),
    format: Literal["json", "csv"] = Query("json", description="json, or csv for a spreadsheet"),
    _caller: WalletCaller = Depends(resolve_wallet_caller),
):
    """Access Usage across every Purchased Access, counted per outcome and grouped by calling person,
    agent, group, access or tool, as JSON or CSV. For finance, including Finance Readers. A call allowed through several groups
    counts in each of them, so `group` totals overlap; the response's `note` (the CSV's first row) says
    so. Never carries arguments, results or credentials. Reached by `wallet_access_overview` and
    `agnes admin wallet access usage`."""
    rows = await asyncio.to_thread(wallet_access_repo().usage_summary, since=since, until=until, group_by=group_by)
    note = _GROUP_NOTE if group_by == "group" else None
    if format == "csv":
        return Response(
            content=_usage_csv(rows, note),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="access-usage.csv"'},
        )
    return AccessUsageList(
        access_id=None,
        group_by=group_by,
        since=since,
        until=until,
        note=note,
        rows=[AccessUsageRow(**row) for row in rows],
    )


def _untestable(tool: str, caller: WalletCaller) -> str | None:
    if caller.agent_id is not None or not caller.human:
        return Refusal.caller_unresolved.value
    found = adapter_tool(tool)
    if found is not None and found[1].mutating:
        return Refusal.access_tool_not_testable.value
    return None


def _exists(access_id: str) -> bool:
    return wallet_access_repo().get_access(access_id) is not None


@router.put(
    "/access/{access_id}/revocation",
    dependencies=[Depends(require_resource_access(ResourceType.WALLET, "default"))],
    response_model=AccessView,
    responses=_NOT_FOUND,
)
async def put_access_revocation(
    access_id: AccessIdPath,
    body: RevocationBody,
    actor: dict = Depends(require_human_credential),
    caller: WalletCaller = Depends(resolve_wallet_caller),
):
    """Revoke a Purchased Access for good: the next call is refused (`access_revoked`), its MCP source is
    disabled, and no later sharing change or renewal undoes it. Revoking again changes nothing. The audit
    record carries who revoked it, the reason and the state before and after. Human credential required. Reached by
    `agnes admin wallet access revoke`."""
    reason = body.reason.strip()
    if not reason:
        await _audit(actor, "wallet.access.revoke", access_id, {"refusal": "reason_required"})
        return _error(422, "reason_required")
    if not await asyncio.to_thread(_exists, access_id):
        await _audit(actor, "wallet.access.revoke", access_id, {"refusal": Refusal.access_not_found.value})
        return _error(404, Refusal.access_not_found.value)
    audit = ControlAudit(
        actor["id"], "wallet.access.revoke", "access", reason, resource=f"purchased_access:{access_id}"
    )
    try:
        await asyncio.to_thread(functools.partial(finance_revoke, access_id, actor["id"], reason, audit=audit))
    except ControlAuditFailed:
        return _error(503, "control_audit_failed")
    return await asyncio.to_thread(access_view, access_id, caller)


@router.put(
    "/access/{access_id}/sharing",
    dependencies=[Depends(require_resource_access(ResourceType.WALLET, "default"))],
    response_model=AccessView,
    responses={
        **_NOT_FOUND,
        **_CONFLICT,
        403: {"model": WalletError, "description": "The change would widen the sharing."},
        422: {"model": WalletError, "description": "A sharing value is malformed."},
    },
)
async def put_finance_access_sharing(
    access_id: AccessIdPath,
    body: FinanceSharingBody,
    actor: dict = Depends(require_human_credential),
    caller: WalletCaller = Depends(resolve_wallet_caller),
):
    """Narrow who may call a Purchased Access and lock it, in one step: `self`, `group:<id>` for groups it
    is already shared with, or `everyone` only when it already is, with a required `reason`
    (`422 reason_required`). Widening is refused (`finance_can_only_narrow`). While locked, managers may still
    narrow but not widen until finance unlocks it. The audit record carries the reason and the sharing before and
    after. Human credential required. Reached by `agnes admin wallet access narrow`."""
    reason = (body.reason or "").strip()
    if not reason:
        await _audit(actor, "wallet.access.narrow", access_id, {"refusal": "reason_required"})
        return _error(422, "reason_required")
    try:
        spec = parse_sharing(body.sharing)
    except ValueError:
        return _error(422, Refusal.invalid_sharing.value, "sharing values are self, everyone or group:<id>")
    params = {"everyone": spec.everyone, "group_ids": sorted(spec.group_ids)}
    audit = ControlAudit(
        actor["id"], "wallet.access.narrow", "access_sharing", reason, resource=f"purchased_access:{access_id}"
    )
    try:
        await asyncio.to_thread(functools.partial(finance_narrow, access_id, spec, actor["id"], audit=audit))
    except WalletRefused as exc:
        await _audit(actor, "wallet.access.narrow", access_id, {**params, "refusal": exc.code.value})
        return _refused(exc)
    except ControlAuditFailed:
        return _error(503, "control_audit_failed")
    return await asyncio.to_thread(access_view, access_id, caller)


@router.delete(
    "/access/{access_id}/sharing-lock",
    dependencies=[Depends(require_resource_access(ResourceType.WALLET, "default"))],
    status_code=204,
    responses={**_NOT_FOUND, **_CONFLICT},
)
async def delete_access_sharing_lock(
    access_id: AccessIdPath,
    reason: str | None = Query(None, max_length=500, description="Why the lock is lifted; kept in the audit"),
    actor: dict = Depends(require_human_credential),
    _caller: WalletCaller = Depends(resolve_wallet_caller),
):
    """Lift finance's lock on a Purchased Access's sharing, so its managers may widen it again; `reason` is
    required (`422 reason_required`). Unlocking an access that is not locked changes nothing. The audit record
    carries the reason and the sharing before and after. Human credential required. Reached by
    `agnes admin wallet access unlock`."""
    note = (reason or "").strip()
    if not note:
        await _audit(actor, "wallet.access.unlock", access_id, {"refusal": "reason_required"})
        return _error(422, "reason_required")
    access = await asyncio.to_thread(wallet_access_repo().get_access, access_id)
    refusal = None
    if access is None:
        refusal = Refusal.access_not_found
    elif access["status"] == "revoked":
        refusal = Refusal.access_revoked
    if refusal is not None:
        await _audit(actor, "wallet.access.unlock", access_id, {"refusal": refusal.value})
        return _error(_STATUS[refusal], refusal.value)
    audit = ControlAudit(
        actor["id"], "wallet.access.unlock", "access_sharing", note, resource=f"purchased_access:{access_id}"
    )
    try:
        await asyncio.to_thread(functools.partial(finance_unlock, access_id, audit=audit))
    except ControlAuditFailed:
        return _error(503, "control_audit_failed")
    return Response(status_code=204)


@router.post(
    "/access/{access_id}/provisioning",
    dependencies=[Depends(require_resource_access(ResourceType.WALLET, "default"))],
    response_model=AccessView,
    responses={**_NOT_FOUND, **_CONFLICT, 503: {"model": WalletError, "description": "Provisioning failed."}},
)
async def post_access_provisioning(
    access_id: AccessIdPath,
    body: ReasonBody | None = None,
    actor: dict = Depends(require_human_credential),
    caller: WalletCaller = Depends(resolve_wallet_caller),
):
    """Re-run provisioning of a paid Purchased Access whose newest generation failed after payment — the
    access itself failed, or a renewal failed while an older generation stays active. It reuses the
    Merchant's response already captured and moves no money. Refused with `nothing_to_reprovision` when
    nothing paid is waiting (an unpaid failure, an active access, or a captured response past
    retention). A retry that does not activate the access answers `503 reprovision_failed` naming the
    failure, and the access stays reprovisionable. A `reason` is required (`422 reason_required`); the audit
    record of the retry carries it with the state before and after. Human credential required. Reached by
    `agnes admin wallet access reprovision`."""
    reason = ((body.reason if body is not None else None) or "").strip()
    if not reason:
        await _audit(actor, "wallet.access.reprovision", access_id, {"refusal": "reason_required"})
        return _error(422, "reason_required")
    audit = ControlAudit(
        actor["id"],
        "wallet.access.reprovision",
        "access_provisioning",
        reason,
        resource=f"purchased_access:{access_id}",
    )
    try:
        view = await reprovision(access_id, caller, audit=audit)
    except ControlAuditFailed:
        return _error(503, "control_audit_failed")
    except WalletRefused as exc:
        await _audit(actor, "wallet.access.reprovision", access_id, {"refusal": exc.code.value})
        return _refused(exc)
    except ReprovisionFailed as exc:
        await _audit(
            actor, "wallet.access.reprovision", access_id, {"refusal": "reprovision_failed", "reason": exc.reason}
        )
        return _error(503, "reprovision_failed", f"The retry did not activate the access ({exc.reason}).")
    except RequiresPostgresBackend:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("purchased access reprovision failed (%s)", type(exc).__name__)
        await _audit(actor, "wallet.access.reprovision", access_id, {"refusal": "reprovision_failed"})
        return _error(503, "reprovision_failed")
    await _audit(actor, "wallet.access.reprovision", access_id, {"status": view.status})
    return view


@router.post(
    "/access/{access_id}/test-calls",
    dependencies=[Depends(require_resource_access(ResourceType.WALLET, "default"))],
    response_model=AccessCallResponse,
    responses={
        403: {"model": AccessCallError, "description": "The access cannot be called right now."},
        404: {"model": AccessCallError, "description": "Unknown tool or Purchased Access."},
        422: {"model": AccessCallError, "description": "The arguments do not match the tool's schema."},
        429: {"model": AccessCallError, "description": "Too many calls on this access; retry after a minute."},
        502: {"model": AccessCallError, "description": "The Merchant failed or answered with an error."},
        503: {"model": AccessCallError, "description": "The access's credential is unavailable."},
        504: {"model": AccessCallError, "description": "The Merchant did not answer in time."},
    },
)
async def post_access_test_call(
    access_id: AccessIdPath,
    body: AccessTestCallBody,
    actor: dict = Depends(require_human_credential),
    caller: WalletCaller = Depends(resolve_wallet_caller),
):
    """Call one tool of a Purchased Access as finance, to check it works. It runs through the same
    executor as every other call and is recorded as Access Usage under the finance person with the
    credential kind `admin_test`; a revoked or expired access is refused as for anyone. Only tools that
    spend nothing can be tested: a tool that runs a paid action at the Merchant (`apify_call_actor`) is
    refused with `access_tool_not_testable`. Human credential required. Reached by
    `agnes admin wallet access test`."""
    wallet_access_repo()
    refusal = _untestable(body.tool, caller)
    if refusal is not None:
        await _audit(
            actor,
            "wallet.access.test",
            access_id,
            {"tool": body.tool, "ok": False, "error": refusal, "refusal": refusal},
        )
        return _error(403, refusal)
    tester = replace(caller, credential_kind="admin_test")
    result = await execute(body.tool, body.arguments, tester, access_id=access_id, finance_test=True)
    await _audit(
        actor,
        "wallet.access.test",
        access_id,
        {"tool": body.tool, "usage_id": result.usage_id, "ok": result.ok, "error": result.error},
    )
    if not result.ok:
        return _call_error(result)
    return AccessCallResponse(
        ok=True,
        access_id=result.access_id,
        usage_id=result.usage_id,
        result=AccessToolResult(text=result.text, data=result.data),
        truncated=result.truncated,
    )
