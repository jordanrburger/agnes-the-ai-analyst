from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

from src.models.wallet_access import UNPAID_FAILURE_REASONS
from src.repositories import wallet_access_repo, wallet_repo
from src.repositories.wallet_access_pg import (
    AccessNotFound,
    AccessRevokedError,
    OperationConflict,
    RenewalInFlight,
)
from src.wallet.access_adapters import AccessAdapter, access_setting, adapter_for
from src.wallet.access_policy import SharingSpec, check_reach, is_manager, parse_sharing, within_reach
from src.wallet.access_provision import (
    PAID_PURCHASE_STATES,
    RecoveryCapture,
    late_delivery,
    provision,
    resume,
    sync_projection,
)
from src.wallet.funding import FundingDecision, resolve_funding
from src.wallet.refusals import NO_BUDGET_DETAIL, Refusal, WalletRefused
from src.wallet.service import (
    SWITCHED_NOTICE,
    PurchaseQuote,
    PurchaseRequest,
    Spender,
    access_fingerprint,
    funding_view,
    stored_funding_view,
)
from src.wallet.units import atomic_to_usd, usd_to_atomic

if TYPE_CHECKING:
    from app.api.wallet_access_models import AccessGenerationView, AccessView, FinanceAccessView, GenerationOutcome
    from app.api.wallet_caller import WalletCaller
    from src.wallet.control_audit import ControlAudit

logger = logging.getLogger(__name__)

_UNPAID_PURCHASE_STATES = frozenset({"refused", "released"})
_USAGE_COUNTS = ("total", "started", "ok", "denied", "upstream_error", "timeout", "cancelled", "unknown")


@dataclass(frozen=True)
class BuyAccessRequest:
    adapter: str
    amount_usd: str
    purpose: str
    sharing: list[str]
    renew_access_id: str | None
    idempotency_key: str
    quote_only: bool = False


def _spender(caller: WalletCaller) -> Spender:
    if not caller.spender_user_id:
        raise WalletRefused(Refusal.caller_unresolved)
    if not caller.agent_id:
        raise WalletRefused(Refusal.no_active_mandate)
    return Spender(agent_id=caller.agent_id, session_id=caller.session_id, spender_user_id=caller.spender_user_id)


def _amount(amount_usd: str) -> int:
    try:
        return usd_to_atomic(amount_usd)
    except (ValueError, TypeError):
        raise WalletRefused(Refusal.invalid_access_amount) from None


def _check_network(adapter: AccessAdapter) -> None:
    wallet = wallet_repo().get_active_wallet()
    if wallet is None:
        raise WalletRefused(Refusal.wallet_not_configured)
    if wallet["network"] != adapter.network_key:
        raise WalletRefused(Refusal.access_network_unavailable)


def _sharing(values: list[str], renewal: bool) -> SharingSpec:
    try:
        spec = parse_sharing(values)
    except ValueError:
        raise WalletRefused(Refusal.invalid_sharing, "sharing values are self, everyone or group:<id>") from None
    if renewal and (spec.everyone or spec.group_ids):
        raise WalletRefused(Refusal.invalid_sharing, "a renewal keeps the access's sharing; change it separately")
    return spec


def _check_spending(spender: Spender, key: str, enabled: bool) -> FundingDecision | None:
    if wallet_access_repo().credential_by_key(spender.spender_user_id, key) is not None:
        return None
    if not enabled:
        raise WalletRefused(Refusal.wallet_disabled)
    repo = wallet_repo()
    wallet = repo.get_active_wallet()
    if wallet["status"] != "active":
        raise WalletRefused(Refusal.wallet_frozen)
    if wallet["scan_halted_reason"]:
        raise WalletRefused(Refusal.wallet_halted)
    decision = resolve_funding(
        repo, spender.agent_id, spender.session_id, spender.spender_user_id, datetime.now(UTC)
    )
    if decision.mandate is None:
        raise WalletRefused(Refusal.no_active_mandate, NO_BUDGET_DETAIL)
    return decision


def _check_renewal(access_id: str, adapter: AccessAdapter, caller: WalletCaller) -> None:
    access = wallet_access_repo().get_access(access_id)
    if access is None or access["adapter"] != adapter.key:
        raise WalletRefused(Refusal.access_not_found)
    if is_manager(access, caller):
        return
    if not within_reach(access, caller):
        raise WalletRefused(Refusal.access_not_found)
    raise WalletRefused(Refusal.not_access_manager)


def _purchase_request(adapter: AccessAdapter, amount_atomic: int, req: BuyAccessRequest) -> PurchaseRequest:
    return PurchaseRequest(
        url=adapter.purchase_url(amount_atomic),
        method="GET",
        body=None,
        headers={"accept": "application/json"},
        max_amount_usd=atomic_to_usd(amount_atomic),
        purpose=req.purpose,
        expected_deliverable=f"{adapter.display_name} Purchased Access",
        idempotency_key=req.idempotency_key,
        kind="access",
    )


def _open(
    adapter: AccessAdapter,
    spender: Spender,
    req: BuyAccessRequest,
    spec: SharingSpec,
    amount_atomic: int,
    fingerprint: str,
    payer_user_id: str,
    mandate_id: str | None,
) -> tuple[dict[str, Any], bool]:
    try:
        return wallet_access_repo().open_operation(
            adapter=adapter.key,
            buying_agent_id=spender.agent_id,
            manager_user_id=spender.spender_user_id,
            payer_user_id=payer_user_id,
            mandate_id=mandate_id,
            spent_by_user_id=spender.spender_user_id,
            idempotency_key=req.idempotency_key,
            fingerprint=fingerprint,
            amount_atomic=amount_atomic,
            share_everyone=spec.everyone,
            group_ids=spec.group_ids,
            renew_access_id=req.renew_access_id,
            lease_s=int(access_setting("access_operation_lease_seconds")),
            lifetime=adapter.max_lifetime,
        )
    except OperationConflict:
        raise WalletRefused(Refusal.idempotency_conflict) from None
    except RenewalInFlight:
        raise WalletRefused(Refusal.renewal_in_flight) from None
    except AccessRevokedError:
        raise WalletRefused(Refusal.access_revoked) from None
    except AccessNotFound:
        raise WalletRefused(Refusal.access_not_found) from None


def access_view(access_id: str, caller: WalletCaller) -> AccessView:
    return _view(access_id, None, caller)


def _view(access_id: str, credential_id: str | None, caller: WalletCaller) -> AccessView:
    repo = wallet_access_repo()
    access = repo.get_access(access_id)
    active = repo.active_credential(access_id)
    credentials = repo.credentials(access_id)
    current = active or (credentials[-1] if credentials else None)
    if credential_id is None:
        credential_id = current["id"] if current else None
    purchase = wallet_repo().purchase_for_credential(credential_id) if credential_id else None
    return _build_view(access, active, purchase, caller, current)


def access_views(accesses: list[dict[str, Any]], caller: WalletCaller) -> list[AccessView]:
    if not accesses:
        return []
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for credential in wallet_access_repo().credentials_for([access["id"] for access in accesses]):
        grouped[credential["access_id"]].append(credential)
    picks: dict[str, tuple[dict[str, Any] | None, dict[str, Any] | None]] = {}
    for access in accesses:
        credentials = grouped.get(access["id"], [])
        active = next((c for c in credentials if c["status"] == "active"), None)
        chosen = active or (credentials[-1] if credentials else None)
        picks[access["id"]] = (active, chosen)
    purchases = wallet_repo().purchases_for_credentials(c["id"] for _active, c in picks.values() if c)
    views = []
    for access in accesses:
        active, chosen = picks[access["id"]]
        purchase = purchases.get(chosen["id"]) if chosen else None
        views.append(_build_view(access, active, purchase, caller, chosen))
    return views


def _build_view(
    access: dict[str, Any],
    active: dict[str, Any] | None,
    purchase: dict[str, Any] | None,
    caller: WalletCaller,
    current: dict[str, Any] | None,
) -> AccessView:
    from app.api.wallet_access_models import AccessSharing, AccessView

    balance = active["balance_atomic"] if active else None
    adapter = adapter_for(access["adapter"])
    return AccessView(
        access_id=access["id"],
        mcp_source_id=access["mcp_source_id"],
        adapter=access["adapter"],
        status=access["status"],
        expires_at=access["expires_at"],
        balance_usd=atomic_to_usd(balance) if balance is not None else None,
        balance_status="ok" if active and active["balance_status"] == "ok" else "unknown",
        balance_observed_at=active["balance_observed_at"] if active else None,
        sharing=AccessSharing(
            everyone=bool(access["share_everyone"]),
            group_ids=list(access["group_ids"]),
            locked=access["sharing_locked_by"] is not None,
        ),
        buying_agent_id=access["buying_agent_id"],
        funding_user_id=current["payer_user_id"] if current else access["manager_user_id"],
        manager_user_id=access["manager_user_id"],
        purchase_id=purchase["id"] if purchase else None,
        purchase_state=purchase["state"] if purchase else None,
        tools=[tool.exposed_name for tool in adapter.tools],
        mutating_tools=[tool.exposed_name for tool in adapter.tools if tool.mutating],
        is_manager=is_manager(access, caller),
        funding=None,
    )


def _unpaid(credential_id: str) -> bool:
    purchase = wallet_repo().purchase_for_credential(credential_id)
    if purchase is None:
        return True
    return purchase["state"] in _UNPAID_PURCHASE_STATES and purchase["authorization"] is None


def _release_slot(credential: dict[str, Any]) -> None:
    if _unpaid(credential["id"]):
        wallet_access_repo().fail_credential(
            credential["id"], credential["operation_token"], "purchase_refused", discard_recovery=True
        )


def _check_replay_owner(credential: dict[str, Any], caller: WalletCaller) -> None:
    access = wallet_access_repo().get_access(credential["access_id"])
    if access is None or access["buying_agent_id"] != caller.agent_id:
        raise WalletRefused(Refusal.idempotency_conflict)


async def _replay(credential: dict[str, Any], caller: WalletCaller, service: Any, inner: Any) -> AccessView:
    await asyncio.to_thread(_check_replay_owner, credential, caller)
    if credential["status"] == "pending" or late_delivery(credential):
        await resume(credential["id"], inner=inner, service=service)
    view = await asyncio.to_thread(_view, credential["access_id"], credential["id"], caller)
    stored = await asyncio.to_thread(_replayed_funding, credential["id"])
    return view.model_copy(update={"funding": stored}) if stored is not None else view


def _replayed_funding(credential_id: str) -> Any:
    from app.api.wallet_refs import FundingView

    repo = wallet_repo()
    purchase = repo.purchase_for_credential(credential_id)
    return FundingView(**stored_funding_view(purchase, repo)) if purchase is not None else None


async def _sync(access_id: str) -> None:
    try:
        await asyncio.to_thread(sync_projection, access_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("purchased access projection sync failed (%s)", type(exc).__name__)


async def buy_access(
    caller: WalletCaller, req: BuyAccessRequest, *, service: Any, inner: Any = None
) -> tuple[AccessView, bool] | PurchaseQuote:
    adapter = adapter_for(req.adapter)
    spender = _spender(caller)
    amount_atomic = _amount(req.amount_usd)
    purchase_req = _purchase_request(adapter, amount_atomic, req)
    spec = _sharing(req.sharing, req.renew_access_id is not None)
    await asyncio.to_thread(_check_network, adapter)
    await asyncio.to_thread(check_reach, spender.spender_user_id, spec)
    if req.quote_only:
        return await service.purchase(spender, replace(purchase_req, quote_only=True))
    if req.renew_access_id is not None:
        await asyncio.to_thread(_check_renewal, req.renew_access_id, adapter, caller)
    decision = await asyncio.to_thread(_check_spending, spender, req.idempotency_key, service.spending_enabled())
    fingerprint = access_fingerprint(
        adapter=adapter.key,
        amount_atomic=amount_atomic,
        renew_access_id=req.renew_access_id,
        share_everyone=spec.everyone,
        group_ids=spec.group_ids,
    )
    payer_user_id = decision.payer_user_id if decision is not None else spender.spender_user_id
    mandate_id = decision.mandate["id"] if decision is not None and decision.mandate else None
    credential, created = await asyncio.to_thread(
        _open, adapter, spender, req, spec, amount_atomic, fingerprint, str(payer_user_id), mandate_id
    )
    if decision is not None:
        spender = replace(spender, funding=decision)
    if not created:
        return await _replay(credential, caller, service, inner), False
    token = credential["operation_token"]
    linked = replace(
        purchase_req,
        access_fingerprint=fingerprint,
        access_credential_id=credential["id"],
        access_operation_token=token,
    )
    try:
        await service.purchase(spender, linked, capture=RecoveryCapture(credential["id"], token))
    except WalletRefused as exc:
        if exc.code is Refusal.access_operation_lost:
            return await asyncio.to_thread(_view, credential["access_id"], None, caller), False
        await asyncio.to_thread(_release_slot, credential)
        raise
    except Exception:
        await asyncio.to_thread(_release_slot, credential)
        raise
    await provision(credential["id"], token, inner=inner)
    await _sync(credential["access_id"])
    view = await asyncio.to_thread(_view, credential["access_id"], credential["id"], caller)
    if decision is not None:
        from app.api.wallet_refs import FundingView

        stored = await asyncio.to_thread(_stored_funding, credential["id"], decision)
        view = view.model_copy(update={"funding": FundingView(**stored)})
    return view, True


def _stored_funding(credential_id: str, decision: FundingDecision) -> dict[str, Any]:
    repo = wallet_repo()
    purchase = repo.purchase_for_credential(credential_id)
    if purchase is None:
        return funding_view(decision, repo)
    view = stored_funding_view(purchase, repo)
    if view["source"] == "shared" and decision.switched_from is not None:
        view["switched_from"] = decision.switched_from
        view["notice"] = SWITCHED_NOTICE.format(payer=view.get("payer_name") or "the agent owner")
    return view


def _copy_usable(credential: dict[str, Any], now: datetime) -> bool:
    status = credential["recovery_status"]
    until = credential["recovery_expires_at"]
    return status is not None and 200 <= status <= 299 and until is not None and until > now


def _newest(credential: dict[str, Any], active: dict[str, Any] | None) -> bool:
    return active is None or active["generation"] < credential["generation"]


def _reprovision_target(access_id: str) -> dict[str, Any]:
    repo = wallet_access_repo()
    access = repo.get_access(access_id)
    if access is None:
        raise WalletRefused(Refusal.access_not_found)
    if access["status"] == "revoked":
        raise WalletRefused(Refusal.access_revoked)
    credentials = repo.credentials(access_id)
    latest = credentials[-1] if credentials else None
    if latest is not None and latest["status"] == "pending":
        raise WalletRefused(Refusal.renewal_in_flight)
    purchase = wallet_repo().purchase_for_credential(latest["id"]) if latest is not None else None
    if latest is None or not reprovision_eligible(
        access, latest, repo.active_credential(access_id), purchase, datetime.now(UTC)
    ):
        raise WalletRefused(Refusal.nothing_to_reprovision)
    return latest


def reprovision_eligible(
    access: dict[str, Any],
    latest: dict[str, Any] | None,
    active: dict[str, Any] | None,
    purchase: dict[str, Any] | None,
    now: datetime,
) -> bool:
    return (
        access["status"] != "revoked"
        and latest is not None
        and latest["status"] == "failed"
        and latest["failure_reason"] not in UNPAID_FAILURE_REASONS
        and _copy_usable(latest, now)
        and _newest(latest, active)
        and purchase is not None
        and purchase["state"] in PAID_PURCHASE_STATES
    )


def _generation_outcome(credential: dict[str, Any], paid: bool) -> GenerationOutcome:
    status = credential["status"]
    if status in ("active", "pending", "superseded"):
        return cast("GenerationOutcome", status)
    if not paid or credential["failure_reason"] in UNPAID_FAILURE_REASONS:
        return "failed_unpaid"
    if credential["failure_reason"] == "operation_lost":
        return "paid_lost_activation"
    return "failed_paid"


def _generation(credential: dict[str, Any], purchase: dict[str, Any] | None) -> AccessGenerationView:
    from app.api.wallet_access_models import AccessGenerationView

    paid = purchase is not None and purchase["state"] in PAID_PURCHASE_STATES
    return AccessGenerationView(
        generation=credential["generation"],
        status=credential["status"],
        outcome=_generation_outcome(credential, paid),
        payer_user_id=credential["payer_user_id"],
        spent_by_user_id=credential["spent_by_user_id"],
        failure_reason=credential["failure_reason"],
        paid=paid,
        amount_usd=atomic_to_usd(credential["amount_atomic"]),
        purchase_id=purchase["id"] if purchase else None,
        purchase_state=purchase["state"] if purchase else None,
        expires_at=credential["expires_at"],
        activated_at=credential["activated_at"],
        created_at=credential["created_at"],
    )


def finance_views(
    accesses: list[dict[str, Any]], caller: WalletCaller, usage: dict[str, dict[str, Any]]
) -> list[FinanceAccessView]:
    from app.api.wallet_access_models import AccessUsageRow, FinanceAccessView

    if not accesses:
        return []
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for credential in wallet_access_repo().credentials_for([access["id"] for access in accesses]):
        grouped[credential["access_id"]].append(credential)
    purchases = wallet_repo().purchases_for_credentials(c["id"] for cs in grouped.values() for c in cs)
    now = datetime.now(UTC)
    agents, people, groups = _finance_names(accesses, [c for cs in grouped.values() for c in cs])
    views = []
    for access in accesses:
        credentials = grouped.get(access["id"], [])
        manager = people.get(access["manager_user_id"]) or {}
        active = next((c for c in credentials if c["status"] == "active"), None)
        latest = credentials[-1] if credentials else None
        chosen = active or latest
        base = _build_view(access, active, purchases.get(chosen["id"]) if chosen else None, caller, chosen)
        payer = people.get(base.funding_user_id) or {}
        counts = usage.get(access["id"]) or {"key": access["id"], **dict.fromkeys(_USAGE_COUNTS, 0)}
        views.append(
            FinanceAccessView(
                **base.model_dump(),
                created_at=access["created_at"],
                sharing_locked_by=access["sharing_locked_by"],
                sharing_locked_at=access["sharing_locked_at"],
                revoked_by=access["revoked_by"],
                revoked_at=access["revoked_at"],
                revoked_reason=access["revoked_reason"],
                usage=AccessUsageRow(**counts),
                generations=[_generation(c, purchases.get(c["id"])) for c in credentials],
                reprovisionable=latest is not None
                and latest["status"] != "pending"
                and reprovision_eligible(access, latest, active, purchases.get(latest["id"]), now),
                merchant_name=adapter_for(access["adapter"]).display_name,
                buying_agent_name=agents.get(access["buying_agent_id"]),
                funding_user_email=payer.get("email"),
                funding_user_name=payer.get("name"),
                manager_user_email=manager.get("email"),
                manager_user_name=manager.get("name"),
                group_names={gid: groups[gid] for gid in access["group_ids"] if gid in groups},
            )
        )
    return views


def _finance_names(
    accesses: list[dict[str, Any]], credentials: list[dict[str, Any]]
) -> tuple[dict[str, str], dict[str, dict[str, Any]], dict[str, str]]:
    from app.auth.group_sources import group_labels
    from src.repositories import agents_repo, user_groups_repo, users_repo

    agent_repo = agents_repo()
    agents = {}
    for agent_id in {access["buying_agent_id"] for access in accesses}:
        row = agent_repo.get_by_id(agent_id)
        if row and row.get("name"):
            agents[agent_id] = row["name"]
    person_ids = {access["manager_user_id"] for access in accesses} | {c["payer_user_id"] for c in credentials}
    people = users_repo().get_info_by_ids(sorted(person_ids))
    wanted = {gid for access in accesses for gid in access["group_ids"]}
    groups = (
        {g["id"]: group_labels.group_label(g) for g in user_groups_repo().list_all() if g["id"] in wanted}
        if wanted
        else {}
    )
    return agents, people, groups


def _claim_reprovision(access_id: str, audit: ControlAudit | None = None) -> tuple[dict[str, Any], str]:
    repo = wallet_access_repo()
    target = _reprovision_target(access_id)
    token = repo.claim_operation(target["id"], from_statuses={"failed"}, audit=audit)
    if token is None:
        access = repo.get_access(access_id)
        if access is not None and access["status"] == "revoked":
            raise WalletRefused(Refusal.access_revoked)
        raise WalletRefused(Refusal.renewal_in_flight)
    current = repo.credential(target["id"])
    if not _copy_usable(current, datetime.now(UTC)) or not _newest(current, repo.active_credential(access_id)):
        repo.fail_credential(target["id"], token, target["failure_reason"])
        raise WalletRefused(Refusal.nothing_to_reprovision)
    return target, token


class ReprovisionFailed(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


async def reprovision(
    access_id: str, by: WalletCaller, *, inner: Any = None, audit: ControlAudit | None = None
) -> AccessView:
    target, token = await asyncio.to_thread(_claim_reprovision, access_id, audit)
    result = await provision(target["id"], token, inner=inner)
    await _sync(access_id)
    if result.status != "active":
        access = await asyncio.to_thread(wallet_access_repo().get_access, access_id)
        if access is not None and access["status"] == "revoked":
            raise WalletRefused(Refusal.access_revoked)
        raise ReprovisionFailed(result.reason or result.status)
    return await asyncio.to_thread(_view, access_id, None, by)
