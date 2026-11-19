from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from fastapi.responses import JSONResponse

from app.api import wallet_purchases
from app.api.wallet_access_models import (
    AccessCallBody,
    AccessCallError,
    AccessCallResponse,
    AccessList,
    AccessToolResult,
    AccessUsageList,
    AccessUsageRow,
    AccessView,
    BuyAccessBody,
    SharingBody,
    UsageGroupBy,
)
from app.api.wallet_caller import WalletCaller, resolve_wallet_caller
from app.api.wallet_purchases import PurchaseQuoteView, WalletError
from app.auth.access import WALLET_READ_IDS, has_resource_access, require_wallet_spending_enabled
from app.auth.critical_actions import ASK_IN_WEB_UI, SHARE_WITH_EVERYONE, require_person_ok
from app.auth.dependencies import get_current_user
from app.cursor import MAX_OFFSET
from app.resource_types import ResourceType
from src.audit_helpers import log_safe
from src.repositories import RequiresPostgresBackend, wallet_access_repo
from src.wallet.access import BuyAccessRequest, access_view, access_views, buy_access
from src.wallet.access_adapters import adapter_for
from src.wallet.access_executor import AccessCallResult, execute
from src.wallet.access_policy import (
    SharingSpec,
    is_manager,
    parse_sharing,
    reachable_accesses,
    set_sharing,
    within_reach,
)
from src.wallet.chain import ChainUnavailable
from src.wallet.refusals import Refusal, WalletRefused
from src.wallet.service import MerchantUnreachable, PurchaseQuote
from src.wallet.signer import SignerMismatch

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/wallet", tags=["wallet-access"])

_TRANSPORT = re.compile(r"[A-Za-z0-9._-]{1,64}")
_CALL_STATUS = {
    "access_tool_unknown": 404,
    "no_purchased_access": 404,
    "access_not_found": 404,
    "invalid_arguments": 422,
    "rate_limited": 429,
    "credential_unavailable": 503,
    "upstream_error": 502,
    "destination_refused": 502,
    "response_too_large": 502,
    "timeout": 504,
}
AccessIdPath = Annotated[str, Path(max_length=64)]
_NOT_FOUND = {Refusal.access_not_found}
_UNPROCESSABLE = {Refusal.invalid_sharing, Refusal.access_adapter_unknown}


def _error(status: int, code: str, detail: str | None = None) -> JSONResponse:
    content: dict[str, Any] = {"error": code}
    if detail:
        content["detail"] = detail
    return JSONResponse(status_code=status, content=content)


def _refusal_status(code: Refusal) -> int:
    if code in _NOT_FOUND:
        return 404
    if code in _UNPROCESSABLE:
        return 422
    return 403


def _quote(quote: PurchaseQuote) -> PurchaseQuoteView:
    return PurchaseQuoteView(
        quoted=True,
        amount_usd=quote.amount_usd,
        merchant=quote.merchant,
        pay_to=quote.pay_to,
        network=quote.network,
        asset=quote.asset,
        resource=quote.resource,
        funding=quote.funding,
    )


async def _audit(caller: WalletCaller, action: str, resource: str, params: dict[str, Any]) -> None:
    await asyncio.to_thread(
        log_safe,
        user_id=caller.user_id,
        action=action,
        resource=resource,
        params={
            "agent_id": caller.agent_id,
            "spender_user_id": caller.spender_user_id,
            "session_id": caller.session_id,
            "credential_kind": caller.credential_kind,
            **params,
        },
    )


def _reachable(access_id: str, caller: WalletCaller) -> tuple[dict | None, bool]:
    access = wallet_access_repo().get_access(access_id)
    if access is None:
        return None, False
    if is_manager(access, caller):
        return access, True
    if within_reach(access, caller):
        return access, False
    return None, False


def _visible(caller: WalletCaller, adapter: str | None, limit: int, offset: int, q: str | None = None) -> AccessList:
    key = adapter_for(adapter).key if adapter else None
    rows = wallet_access_repo().list_accesses(adapter=key, q=q)
    rows.sort(key=lambda access: (access["created_at"], access["id"]), reverse=True)
    kept = [access for access, _managed in reachable_accesses(rows, caller)]
    page = kept[offset : offset + limit]
    next_offset = offset + limit if len(kept) > offset + limit else None
    return AccessList(accesses=access_views(page, caller), next_offset=next_offset)


_BUY_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {"model": AccessView | PurchaseQuoteView, "description": "A replay of the same key, or a quote."},
    402: {"model": WalletError, "description": "The purchase was refused; `error` names the reason."},
    404: {"description": "The `wallet` switch is off."},
    502: {"model": WalletError, "description": "The Merchant could not be reached."},
    503: {"model": WalletError, "description": "The chain or the signer is unavailable, or the purchase failed."},
}


@router.post(
    "/access",
    status_code=201,
    response_model=AccessView | PurchaseQuoteView,
    responses=_BUY_RESPONSES,
    dependencies=[Depends(require_wallet_spending_enabled)],
)
async def create_access(
    body: BuyAccessBody,
    response: Response,
    http_request: Request,
    caller: WalletCaller = Depends(resolve_wallet_caller),
    user: dict = Depends(get_current_user),
):
    """Buy a Purchased Access for the calling agent from a reviewed Access Adapter (release one: `apify`),
    paid from the Agent Wallet under the agent's Spending Mandate. The credential goes to the vault and is
    never returned. `sharing` takes `self`, `everyone` or `group:<id>` (groups the Funding User belongs to).
    `renew_access_id` buys the next generation of an access the caller manages. `201` for a new purchase,
    `200` for a replay of the same `idempotency_key`; `quote_only` returns the Merchant's terms without
    paying. A refusal is a `402` whose `error` names the reason. Only an agent can buy; gated by the
    `wallet` switch. Reached by `wallet_buy_access` and `agnes wallet access buy`."""
    wallet_access_repo()
    if not caller.agent_id or not caller.spender_user_id:
        raise wallet_purchases._refuse("wallet_requires_agent")
    request = BuyAccessRequest(
        adapter=body.adapter,
        amount_usd=body.amount_usd,
        purpose=body.purpose,
        sharing=list(body.sharing),
        renew_access_id=body.renew_access_id,
        idempotency_key=body.idempotency_key,
        quote_only=body.quote_only,
    )
    resource = f"agent:{caller.agent_id}"
    if not body.quote_only and await asyncio.to_thread(_buys_for_everyone, body.sharing):
        await asyncio.to_thread(
            require_person_ok, http_request, user, what=SHARE_WITH_EVERYONE, resource=resource, hint=_WIDEN_IN_WEB_UI
        )
    base = {"adapter": body.adapter, "amount_usd": body.amount_usd, "renew_access_id": body.renew_access_id}
    try:
        outcome = await buy_access(caller, request, service=wallet_purchases.wallet_service())
    except WalletRefused as exc:
        await _audit(caller, "wallet.access.buy", resource, {**base, "refusal": exc.code.value})
        return _error(402, exc.code.value, exc.detail or None)
    except MerchantUnreachable:
        await _audit(caller, "wallet.access.buy", resource, {**base, "refusal": "merchant_unreachable"})
        return _error(502, "merchant_unreachable")
    except ChainUnavailable:
        await _audit(caller, "wallet.access.buy", resource, {**base, "refusal": "chain_unavailable"})
        return _error(503, "chain_unavailable")
    except SignerMismatch:
        await _audit(caller, "wallet.access.buy", resource, {**base, "refusal": "signing_unavailable"})
        return _error(503, "signing_unavailable")
    except RequiresPostgresBackend:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("purchased access buy failed (%s)", type(exc).__name__)
        await _audit(caller, "wallet.access.buy", resource, {**base, "refusal": "purchase_failed"})
        return _error(503, "purchase_failed")
    if isinstance(outcome, PurchaseQuote):
        response.status_code = 200
        return _quote(outcome)
    view, created = outcome
    response.status_code = 201 if created else 200
    await _audit(
        caller,
        "wallet.access.buy",
        f"purchased_access:{view.access_id}",
        {
            **base,
            "access_id": view.access_id,
            "created": created,
            "status": view.status,
            "purchase_id": view.purchase_id,
        },
    )
    return view


@router.get(
    "/access",
    response_model=AccessList,
    responses={422: {"model": WalletError, "description": "Unknown Access Adapter."}},
)
async def list_access(
    adapter: str | None = Query(None, max_length=64, description="Only this Access Adapter, e.g. apify"),
    limit: int = Query(50, ge=1, le=200, description="Most accesses returned, newest first"),
    offset: int = Query(0, ge=0, le=MAX_OFFSET, description="Accesses to skip; pass the previous page's next_offset"),
    q: str | None = Query(
        None,
        max_length=200,
        description="Only accesses whose service, buying agent or Funding User holds every word, ignoring case and accents",
    ),
    caller: WalletCaller = Depends(resolve_wallet_caller),
):
    """The Purchased Accesses the caller manages (its own owner pair, any status) or may call through
    sharing (a group it shares with the Funding User, or `everyone`). Safe metadata only: adapter, owner,
    status, expiry, balance, sharing, MCP source id and tool names, never a credential. Not gated by the
    `wallet` switch. Reached by `wallet_access_list` and `agnes wallet access list`; the agents page offers
    the active ones as connections."""
    try:
        return await asyncio.to_thread(_visible, caller, adapter, limit, offset, q)
    except WalletRefused as exc:
        return _error(_refusal_status(exc.code), exc.code.value, exc.detail or None)


@router.get(
    "/access/{access_id}",
    response_model=AccessView,
    responses={404: {"model": WalletError, "description": "No such access the caller manages or may use."}},
)
async def get_access(access_id: AccessIdPath, caller: WalletCaller = Depends(resolve_wallet_caller)):
    """One Purchased Access the caller manages or may call through sharing; `404 access_not_found`
    otherwise, whether or not it exists. Reached by `agnes wallet access show`."""
    access, _managed = await asyncio.to_thread(_reachable, access_id, caller)
    if access is None:
        return _error(404, Refusal.access_not_found.value)
    return await asyncio.to_thread(access_view, access_id, caller)


@router.put(
    "/access/{access_id}/sharing",
    response_model=AccessView,
    responses={
        403: {"model": WalletError, "description": "The caller does not manage the access, or the change is refused."},
        404: {"model": WalletError, "description": "No such access the caller manages or may use."},
        422: {"model": WalletError, "description": "A sharing value is malformed."},
    },
)
async def put_access_sharing(
    access_id: AccessIdPath,
    body: SharingBody,
    request: Request,
    caller: WalletCaller = Depends(resolve_wallet_caller),
    user: dict = Depends(get_current_user),
):
    """Replace who may call a Purchased Access: `self` (the owner pair only), `everyone`, and
    `group:<id>` for groups the Funding User belongs to. Only a manager may change it: the buying agent
    acting for its Funding User, or that Funding User signed in. Narrowing is always allowed; widening is
    refused while finance has locked the sharing (`sharing_locked`). Reached by `wallet_access_share` and
    `agnes wallet access share`."""
    resource = f"purchased_access:{access_id}"
    access, managed = await asyncio.to_thread(_reachable, access_id, caller)
    if access is None:
        return _error(404, Refusal.access_not_found.value)
    if not managed:
        return _error(403, Refusal.not_access_manager.value)
    try:
        spec = parse_sharing(body.sharing)
    except ValueError:
        return _error(422, Refusal.invalid_sharing.value, "sharing values are self, everyone or group:<id>")
    params = {"access_id": access_id, "everyone": spec.everyone, "group_ids": sorted(spec.group_ids)}
    if await asyncio.to_thread(_widens_to_everyone, spec, access):
        await asyncio.to_thread(
            require_person_ok, request, user, what=SHARE_WITH_EVERYONE, resource=resource, hint=_WIDEN_IN_WEB_UI
        )
    try:
        await asyncio.to_thread(set_sharing, access_id, spec, caller)
    except WalletRefused as exc:
        await _audit(caller, "wallet.access.share", resource, {**params, "refusal": exc.code.value})
        return _error(_refusal_status(exc.code), exc.code.value, exc.detail or None)
    await _audit(caller, "wallet.access.share", resource, params)
    return await asyncio.to_thread(access_view, access_id, caller)


_WIDEN_IN_WEB_UI = f"Share it with yourself or a group instead. {ASK_IN_WEB_UI}"


def _widens_to_everyone(spec: SharingSpec, access: dict) -> bool:
    from src.grant_scopes import carrier_group_id

    carrier = carrier_group_id()
    current = set(access.get("group_ids") or [])
    if access.get("share_everyone") or (carrier and carrier in current):
        return False
    return spec.everyone or (carrier is not None and carrier in spec.group_ids)


def _buys_for_everyone(sharing: list[str]) -> bool:
    try:
        spec = parse_sharing(sharing)
    except ValueError:
        return False
    return _widens_to_everyone(spec, {})


def _finance_reader(user: dict) -> bool:
    return any(has_resource_access(user, ResourceType.WALLET, rid) for rid in WALLET_READ_IDS)


def _usage(access_id: str, since: datetime | None, group_by: str) -> list[dict]:
    return wallet_access_repo().usage_summary(access_id=access_id, since=since, group_by=group_by)


@router.get(
    "/access/{access_id}/usage",
    response_model=AccessUsageList,
    responses={
        403: {"model": WalletError, "description": "The caller may use the access but does not manage it."},
        404: {"model": WalletError, "description": "No such access the caller manages or may use."},
    },
)
async def get_access_usage(
    access_id: AccessIdPath,
    since: datetime | None = Query(None, description="Only calls started at or after this time"),
    group_by: UsageGroupBy = Query("user", description="user, agent, group or tool"),
    caller: WalletCaller = Depends(resolve_wallet_caller),
    user: dict = Depends(get_current_user),
):
    """Access Usage of one Purchased Access, counted per outcome and grouped by calling person, agent,
    group or tool. For its managers and for finance, including Finance Readers, with a human credential.
    Never carries arguments, results or credentials. Reached by `wallet_access_usage` and
    `agnes wallet access usage`."""
    finance = caller.agent_id is None and caller.human and await asyncio.to_thread(_finance_reader, user)
    access, managed = await asyncio.to_thread(_reachable, access_id, caller)
    if not finance and access is None:
        return _error(404, Refusal.access_not_found.value)
    if not finance and not managed:
        return _error(403, Refusal.not_access_manager.value)
    if finance and await asyncio.to_thread(wallet_access_repo().get_access, access_id) is None:
        return _error(404, Refusal.access_not_found.value)
    rows = await asyncio.to_thread(_usage, access_id, since, group_by)
    return AccessUsageList(
        access_id=access_id, group_by=group_by, since=since, rows=[AccessUsageRow(**row) for row in rows]
    )


def _call_error(result: AccessCallResult) -> JSONResponse:
    code = result.error or "upstream_error"
    payload = AccessCallError(
        error=code,
        detail=result.detail,
        access_id=result.access_id,
        usage_id=result.usage_id,
        result=AccessToolResult(text=result.text, data=result.data) if result.text or result.data is not None else None,
        truncated=result.truncated,
    )
    headers = {"Retry-After": "60"} if code == "rate_limited" else None
    return JSONResponse(
        status_code=_CALL_STATUS.get(code, 403),
        content=payload.model_dump(mode="json", exclude_none=True),
        headers=headers,
    )


@router.post(
    "/access/tools/{tool}/call",
    response_model=AccessCallResponse,
    responses={
        403: {"model": AccessCallError, "description": "The caller may not use the access right now."},
        404: {"model": AccessCallError, "description": "Unknown tool, or no Purchased Access the caller may use."},
        422: {"model": AccessCallError, "description": "The arguments do not match the tool's schema."},
        429: {"model": AccessCallError, "description": "Too many calls on this access; retry after a minute."},
        502: {"model": AccessCallError, "description": "The Merchant failed or answered with an error."},
        503: {"model": AccessCallError, "description": "The access's credential is unavailable."},
        504: {"model": AccessCallError, "description": "The Merchant did not answer in time."},
    },
)
async def call_access_tool(
    tool: Annotated[str, Path(max_length=64)],
    body: AccessCallBody,
    caller: WalletCaller = Depends(resolve_wallet_caller),
    x_agnes_transport: str | None = Header(None),
):
    """Call one tool of a Purchased Access (release one: `apify_search_actors`, `apify_fetch_actor_details`,
    `apify_call_actor`, `apify_get_actor_run`, `apify_get_dataset_items`). Without `access_id` the
    caller's own usable access of that adapter is used first, then the shared one expiring last. Arguments
    are checked against the tool's pinned schema; the access is re-checked right before the call; every
    call is recorded as Access Usage. The result is untrusted Merchant data, scrubbed of credentials and
    capped in size. Works while the `wallet` switch is off or the wallet is frozen. `X-Agnes-Transport`
    is stored as reported by the client. Reached by the `apify_*` agent tools and
    `agnes wallet access call`."""
    transport = x_agnes_transport if x_agnes_transport and _TRANSPORT.fullmatch(x_agnes_transport) else None
    result = await execute(tool, body.arguments, caller, access_id=body.access_id, reported_transport=transport)
    await _audit(
        caller,
        "wallet.access.call",
        f"purchased_access:{result.access_id}" if result.access_id else f"tool:{tool}",
        {
            "tool": tool,
            "access_id": result.access_id,
            "usage_id": result.usage_id,
            "ok": result.ok,
            "error": result.error,
            "reported_transport": transport,
        },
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
