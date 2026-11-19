from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.api.wallet_finance import control_audit_failed
from app.api.wallet_refs import AgentRef, ExposureView, PersonRef, agent_ref, exposure_view, person_ref
from app.auth.access import (
    WALLET_READ_IDS,
    has_resource_access,
    require_any_resource_access,
    require_resource_access,
    require_wallet_spending_enabled,
)
from app.auth.dependencies import require_human_credential
from app.auth.group_sources import group_labels
from app.instance_config import get_compact_agent_panel_enabled, get_value
from app.resource_types import ResourceType
from src.audit_helpers import log_safe
from src.repositories import users_repo, wallet_finance_repo, wallet_repo
from src.repositories.wallet_finance_pg import MAX_PAGE, InvalidFinanceQuery, MandateFilter
from src.repositories.wallet_pg import AllowanceChanged, FreezeReasonRequired
from src.wallet.control_audit import ControlAudit, ControlAuditFailed, control_state
from src.wallet.cursor import InvalidCursor, decode_cursor, encode_cursor, filters_hash
from src.wallet.mandates import (
    MAX_TASK_LENGTH,
    MandateRefused,
    MandateSpec,
    create_mandate_for,
    effective_status,
    mandate_view,
    parse_usd,
    update_mandate_for,
)
from src.wallet.settings import authorization_ceiling_view
from src.wallet.units import atomic_to_usd, usd_to_atomic

router = APIRouter(prefix="/api/v1/wallet", tags=["wallet-mandates"])

_wallet_manager = require_resource_access(ResourceType.WALLET, "default")
_wallet_reader = require_any_resource_access(ResourceType.WALLET, WALLET_READ_IDS)

_MIN_QUERY = 2


class AllowanceBody(BaseModel):
    daily_usd: str
    monthly_usd: str
    frozen: bool = False
    frozen_reason: str | None = Field(None, max_length=500)
    expected_updated_at: datetime | None = None


class AllowanceFreezeBody(BaseModel):
    frozen: bool
    reason: str | None = Field(None, max_length=500)


class AllowanceState(BaseModel):
    user: PersonRef
    daily_usd: str
    monthly_usd: str
    frozen: bool
    frozen_reason: str | None
    frozen_by: PersonRef | None
    frozen_at: datetime | None
    set_by: PersonRef
    updated_at: datetime


class AllowanceView(AllowanceState):
    used_today_usd: str
    pending_today_usd: str
    used_month_usd: str
    pending_month_usd: str
    period_basis: Literal["reservation_date"]
    timezone: Literal["UTC"]


class AllowanceControlResult(BaseModel):
    before: AllowanceState | None
    after: AllowanceState
    exposure_before: ExposureView
    exposure: ExposureView
    after_is_current: bool


class SpenderRef(BaseModel):
    type: Literal["user", "group"]
    id: str = Field(min_length=1, max_length=200, description="A group id, or a user id or email.")


class SpenderView(BaseModel):
    type: Literal["user", "group"]
    id: str
    name: str | None
    email: str | None = None
    added_by: str
    added_at: datetime


class MandateCreateBody(MandateSpec):
    agent_id: str
    session_id: str | None = None
    period: Literal["none", "monthly"] = "none"
    expires_at: datetime
    spenders: list[SpenderRef] = Field(
        default_factory=list,
        max_length=50,
        description="People and groups allowed to spend from this standing mandate; agent owner only.",
    )


class MandateUpdateBody(BaseModel):
    expected_revision: int = Field(ge=1)
    task: str | None = Field(None, max_length=MAX_TASK_LENGTH)
    amount_usd: str | None = None
    per_purchase_cap_usd: str | None = None
    expires_at: datetime | None = None
    expires_in_days: int | None = Field(None, ge=1, le=3650)
    spenders: list[SpenderRef] | None = Field(
        None,
        max_length=50,
        description="The full list of allowed spenders; omitted keeps it, an empty list removes everyone.",
    )


USAGE_FIELDS = frozenset({"settled_usd", "pending_usd", "remaining_usd"})


class MandateView(BaseModel):
    id: str
    funding_user_id: str
    agent_id: str
    session_id: str | None
    task: str
    amount_usd: str
    period: str
    per_purchase_cap_usd: str | None
    expires_at: datetime
    status: str
    revoked_by: str | None
    created_at: datetime
    revision: int
    spenders: list[SpenderView] | None = Field(
        None, description="Allowed spenders; present only for the funding person and the Agent Wallet manager."
    )
    settled_usd: str | None = Field(
        None,
        description="Paid from this mandate in its usage window (the current UTC month for a monthly one); with `usage=true`.",
    )
    pending_usd: str | None = Field(None, description="On its way to being paid from this mandate; with `usage=true`.")
    remaining_usd: str | None = Field(
        None, description="The mandate's own headroom while it is active, `null` otherwise; with `usage=true`."
    )
    authorization_ceiling_seconds: int | None = Field(
        None,
        description=(
            "Payment window for newly signed payments: the longest time, in seconds, a merchant can collect a payment"
            " the wallet signs from now on. The wallet uses the merchant's `maxTimeoutSeconds` (60 if unset), up to"
            " this value. Payments signed earlier keep their own window. `null` when the instance setting is invalid."
        ),
    )
    authorization_ceiling_error: str | None = Field(
        None,
        description="Why the payment window is unavailable: the instance setting is invalid and nothing is signed.",
    )


class UsageWindow(BaseModel):
    kind: Literal["monthly", "lifetime"]
    start: datetime | None
    end: datetime | None


class EffectiveLimits(BaseModel):
    allowance_remaining_today_usd: str | None
    allowance_remaining_month_usd: str | None
    allowance_frozen: bool
    per_purchase_cap_usd: str | None
    wallet_max_purchase_usd: str
    merchant_limits_apply: Literal[True]
    wallet_available_usd: str | None
    wallet_status: str | None


class FinanceMandateView(BaseModel):
    id: str
    funding_user: PersonRef
    agent: AgentRef
    session_id: str | None
    task: str
    amount_usd: str
    period: str
    per_purchase_cap_usd: str | None
    usage_window: UsageWindow
    settled_usd: str
    pending_usd: str
    mandate_remaining_usd: str | None
    effective_limits: EffectiveLimits
    expires_at: datetime
    status: Literal["active", "revoked", "expired"]
    revoked_by: PersonRef | None
    revoked_at: datetime | None
    revoke_reason: str | None
    created_at: datetime
    spenders: list[SpenderView]
    authorization_ceiling_seconds: int | None = Field(
        None,
        description=(
            "Payment window for newly signed payments: the longest time, in seconds, a merchant can collect a payment"
            " the wallet signs from now on. The wallet uses the merchant's `maxTimeoutSeconds` (60 if unset), up to"
            " this value. Payments signed earlier keep their own window. `null` when the instance setting is invalid."
        ),
    )
    authorization_ceiling_error: str | None = Field(
        None,
        description="Why the payment window is unavailable: the instance setting is invalid and nothing is signed.",
    )


class FinanceMandatePage(BaseModel):
    mandates: list[FinanceMandateView]
    next_cursor: str | None
    last_page: bool
    total: int
    as_of: datetime


class RevocationBody(BaseModel):
    reason: str = Field("", max_length=500)


class MandateState(BaseModel):
    id: str
    status: str
    revoked_by: PersonRef | None
    revoked_at: datetime | None
    revoke_reason: str | None


class MandateControlResult(BaseModel):
    before: MandateState
    after: MandateState
    exposure_before: ExposureView
    exposure: ExposureView
    after_is_current: bool


def _is_current(kind: str, current: dict | None, after: dict) -> bool:
    return current is not None and control_state(kind, current) == control_state(kind, after)


def _refusal(exc: MandateRefused) -> HTTPException:
    detail: dict = {"code": exc.code, "message": str(exc)}
    if exc.mandate is not None:
        detail["mandate"] = MandateView(**mandate_view(exc.mandate)).model_dump(mode="json")
    return HTTPException(status_code=exc.status, detail=detail)


def _spender_names(rows: list[dict]) -> dict[tuple[str, str], tuple[str | None, str | None]]:
    from src.repositories import user_groups_repo

    user_ids = sorted({r["principal_id"] for r in rows if r["principal_type"] == "user"})
    people = users_repo().get_info_by_ids(user_ids) if user_ids else {}
    names: dict[tuple[str, str], tuple[str | None, str | None]] = {}
    for r in rows:
        key = (r["principal_type"], r["principal_id"])
        if r["principal_type"] == "user":
            person = people.get(r["principal_id"]) or {}
            names[key] = (person.get("name") or person.get("email"), person.get("email"))
        else:
            group = user_groups_repo().get(r["principal_id"])
            names[key] = (group_labels.group_label(group) if group else None, None)
    return names


def with_spenders(views: list[dict]) -> list[dict]:
    if not views:
        return views
    grouped = wallet_repo().spenders_for([v["id"] for v in views])
    names = _spender_names([row for rows in grouped.values() for row in rows])
    out = []
    for view in views:
        rows = grouped.get(view["id"], [])
        spenders = [
            SpenderView(
                type=r["principal_type"],
                id=r["principal_id"],
                name=names.get((r["principal_type"], r["principal_id"]), (None, None))[0],
                email=names.get((r["principal_type"], r["principal_id"]), (None, None))[1],
                added_by=r["added_by"],
                added_at=r["added_at"],
            ).model_dump()
            for r in rows
        ]
        out.append({**view, "spenders": spenders})
    return out


def _spender_pairs(refs: list[SpenderRef] | None) -> list[tuple[str, str]] | None:
    return None if refs is None else [(ref.type, ref.id) for ref in refs]


def _reason_required() -> HTTPException:
    return HTTPException(status_code=422, detail={"code": "reason_required"})


def _person(user_id: str | None) -> PersonRef | None:
    if not user_id:
        return None
    found = users_repo().get_by_id(user_id)
    return person_ref(
        user_id,
        name=found.get("name") if found else None,
        email=found.get("email") if found else None,
        exists=found is not None,
    )


def _allowance_state(row: dict, user: PersonRef) -> AllowanceState:
    set_by = _person(row["set_by"])
    assert set_by is not None
    return AllowanceState(
        user=user,
        daily_usd=atomic_to_usd(row["daily_atomic"]),
        monthly_usd=atomic_to_usd(row["monthly_atomic"]),
        frozen=row["frozen"],
        frozen_reason=row.get("frozen_reason"),
        frozen_by=_person(row.get("frozen_by")),
        frozen_at=row.get("frozen_at"),
        set_by=set_by,
        updated_at=row["updated_at"],
    )


def _allowance_view(row: dict, usage: dict[str, int]) -> AllowanceView:
    def ref(prefix: str) -> PersonRef | None:
        return person_ref(
            row.get(prefix),
            name=row.get(f"{prefix}_name"),
            email=row.get(f"{prefix}_email"),
            exists=row.get(f"{prefix}_exists"),
        )

    user = person_ref(row["user_id"], name=row.get("name"), email=row.get("email"), exists=row.get("user_exists"))
    set_by = ref("set_by")
    assert user is not None and set_by is not None
    return AllowanceView(
        user=user,
        daily_usd=atomic_to_usd(row["daily_atomic"]),
        monthly_usd=atomic_to_usd(row["monthly_atomic"]),
        frozen=row["frozen"],
        frozen_reason=row.get("frozen_reason"),
        frozen_by=ref("frozen_by"),
        frozen_at=row.get("frozen_at"),
        set_by=set_by,
        updated_at=row["updated_at"],
        used_today_usd=atomic_to_usd(usage.get("today_settled", 0)),
        pending_today_usd=atomic_to_usd(usage.get("today_pending", 0)),
        used_month_usd=atomic_to_usd(usage.get("month_settled", 0)),
        pending_month_usd=atomic_to_usd(usage.get("month_pending", 0)),
        period_basis="reservation_date",
        timezone="UTC",
    )


def _exposure(scope: Literal["user", "mandate"], scope_id: str) -> ExposureView:
    figures = wallet_finance_repo().exposure(scope, scope_id)
    return exposure_view(scope, scope_id, figures, as_of=figures["as_of"])


def _resolve_user(ref: str) -> dict:
    users = users_repo()
    found = users.get_by_email_ci(ref) if "@" in ref else users.get_by_id(ref)
    if found is None:
        raise HTTPException(status_code=404, detail={"code": "user_not_found"})
    return found


@router.put("/allowances/{user_id}", response_model=AllowanceControlResult)
def set_allowance(
    user_id: str,
    body: AllowanceBody,
    _human: dict = Depends(require_human_credential),
    actor: dict = Depends(_wallet_manager),
):
    """Set a user's Spending Allowance: daily and monthly USD ceilings and the freeze flag.

    `user_id` is a user id or an email; an unknown one answers `404 user_not_found`. Freezing a
    person who is not frozen needs `frozen_reason` (`422 reason_required`). Pass the `updated_at` you
    edited as `expected_updated_at`: when the allowance changed since (or does not exist yet), the
    write is refused with `409 allowance_changed` so a stale edit cannot revert someone else's. Answers
    the allowance before and after the change and the person's Remaining Exposure before and after it,
    each with its own `as_of`. To freeze or unfreeze without touching the limits, use
    `PUT /allowances/{user_id}/freeze`.
    """
    repo = wallet_repo()
    wallet_finance_repo()
    try:
        daily = parse_usd(body.daily_usd, "daily_usd", allow_zero=True)
        monthly = parse_usd(body.monthly_usd, "monthly_usd", allow_zero=True)
    except MandateRefused as exc:
        raise _refusal(exc) from None
    target = _resolve_user(user_id)
    reason = (body.frozen_reason or "").strip() or None
    exposure_before = _exposure("user", target["id"])
    try:
        before, row = repo.upsert_allowance(
            target["id"],
            daily,
            monthly,
            body.frozen,
            actor["id"],
            frozen_reason=reason if body.frozen else None,
            require_freeze_reason=True,
            expected_updated_at=body.expected_updated_at,
            audit=ControlAudit(
                actor["id"], "wallet.allowance.set", "allowance", reason, resource=f"user:{target['id']}"
            ),
        )
    except FreezeReasonRequired:
        raise _reason_required() from None
    except AllowanceChanged:
        raise HTTPException(status_code=409, detail={"code": "allowance_changed"}) from None
    except ControlAuditFailed:
        raise control_audit_failed() from None
    user = person_ref(target["id"], name=target.get("name"), email=target.get("email"), exists=True)
    assert user is not None
    return AllowanceControlResult(
        before=_allowance_state(before, user) if before else None,
        after=_allowance_state(row, user),
        exposure_before=exposure_before,
        exposure=_exposure("user", target["id"]),
        after_is_current=_is_current("allowance", repo.get_allowance(target["id"]), row),
    )


@router.put("/allowances/{user_id}/freeze", response_model=AllowanceControlResult)
def set_allowance_frozen(
    user_id: str,
    body: AllowanceFreezeBody,
    _human: dict = Depends(require_human_credential),
    actor: dict = Depends(_wallet_manager),
):
    """Freeze or unfreeze a person's spending without touching their limits.

    `user_id` is a user id or an email (`404 user_not_found`); a person without a Spending Allowance answers
    `404 allowance_not_found`. Freezing a person who is not frozen needs `reason` (`422 reason_required`);
    unfreezing takes an optional one. Only the freeze changes, under the same lock as every allowance write, so
    limits someone else just set are kept. Answers the allowance before and after and the person's Remaining
    Exposure before and after, each with its own `as_of`.
    """
    repo = wallet_repo()
    target = _resolve_user(user_id)
    reason = (body.reason or "").strip() or None
    exposure_before = _exposure("user", target["id"])
    try:
        changed = repo.set_allowance_frozen(
            target["id"],
            body.frozen,
            actor["id"],
            reason=reason if body.frozen else None,
            audit=ControlAudit(
                actor["id"], "wallet.allowance.freeze", "allowance", reason, resource=f"user:{target['id']}"
            ),
        )
    except FreezeReasonRequired:
        raise _reason_required() from None
    except ControlAuditFailed:
        raise control_audit_failed() from None
    if changed is None:
        raise HTTPException(status_code=404, detail={"code": "allowance_not_found"})
    before, row = changed
    user = person_ref(target["id"], name=target.get("name"), email=target.get("email"), exists=True)
    assert user is not None
    return AllowanceControlResult(
        before=_allowance_state(before, user),
        after=_allowance_state(row, user),
        exposure_before=exposure_before,
        exposure=_exposure("user", target["id"]),
        after_is_current=_is_current("allowance", repo.get_allowance(target["id"]), row),
    )


@router.get("/allowances", response_model=list[AllowanceView])
def list_allowances(_actor: dict = Depends(_wallet_reader)):
    """Every user's Spending Allowance with usage this UTC day and month by reservation date."""
    usage = wallet_finance_repo().allowance_usage(datetime.now(UTC))
    return [_allowance_view(r, usage.get(r["user_id"], {})) for r in wallet_repo().list_allowances()]


@router.post(
    "/mandates",
    response_model=MandateView,
    status_code=201,
    dependencies=[Depends(require_wallet_spending_enabled)],
)
def create_mandate(body: MandateCreateBody, user: dict = Depends(require_human_credential)):
    """Create a Spending Mandate: the caller authorizes one agent to spend up to an amount on a task."""
    wallet_repo()
    try:
        row = create_mandate_for(
            user,
            MandateSpec(amount_usd=body.amount_usd, task=body.task, per_purchase_cap_usd=body.per_purchase_cap_usd),
            body.agent_id,
            body.session_id,
            period=body.period,
            expires_at=body.expires_at,
            spenders=_spender_pairs(body.spenders),
        )
    except MandateRefused as exc:
        raise _refusal(exc) from None
    view = with_spenders([mandate_view(row)])[0]
    log_safe(
        user_id=user["id"],
        action="wallet.mandate.create",
        resource=f"mandate:{row['id']}",
        params={
            "mandate_id": row["id"],
            "agent_id": row["agent_id"],
            "session_id": row["session_id"],
            "amount_usd": view["amount_usd"],
            "period": row["period"],
            "expires_at": row["expires_at"].isoformat(),
            "per_purchase_cap_usd": view["per_purchase_cap_usd"],
            "spenders": sorted(f"{x['type']}:{x['id']}" for x in view["spenders"]),
        },
    )
    return view


def _mandate_changes(body: MandateUpdateBody) -> dict:
    sent = body.model_fields_set
    changes: dict = {}
    for field in ("task", "amount_usd", "expires_at"):
        if field in sent:
            value = getattr(body, field)
            if value is None:
                raise HTTPException(status_code=422, detail={"code": "invalid_field", "field": field})
            changes[field] = value
    if "per_purchase_cap_usd" in sent:
        changes["per_purchase_cap_usd"] = body.per_purchase_cap_usd
    if "expires_in_days" in sent:
        if "expires_at" in sent or body.expires_in_days is None:
            raise HTTPException(status_code=422, detail={"code": "invalid_field", "field": "expires_in_days"})
        changes["expires_at"] = datetime.now(UTC) + timedelta(days=body.expires_in_days)
    return changes


@router.patch(
    "/mandates/{mandate_id}",
    response_model=MandateView,
    dependencies=[Depends(require_wallet_spending_enabled)],
)
def update_mandate(mandate_id: str, body: MandateUpdateBody, user: dict = Depends(require_human_credential)):
    """Edit your own active Spending Mandate: its task, amount, per-purchase cap or expiry.

    `expected_revision` is the `revision` you read; a mandate changed since answers `409
    mandate_revision_conflict`. Send only the fields to change: `per_purchase_cap_usd: null` removes the
    cap, an omitted field is kept, `expires_in_days` is an alternative to `expires_at`. The funding
    person, agent, session and period never change. Refused while a purchase on the mandate is being
    reserved (`409 purchase_in_flight`), when the mandate is not active (`409 mandate_not_active`), when
    `amount_usd` is below what the mandate already used or has outstanding (`409 amount_below_usage`),
    for a task that is interface text (`422 task_is_placeholder`) and for a request that changes nothing
    (`422 no_changes`). A task change, cap removal or increase, amount increase or later expiry re-checks
    your allowance like creation does. A purchase authorized before the edit is refused with
    `mandate_changed` and the agent retries it. A `409 mandate_revision_conflict` carries the current
    mandate as `detail.mandate`.

    `spenders` replaces the whole list of people and groups allowed to spend from the agent owner's standing
    mandate (`422 spenders_owner_only` for anyone else, `422 too_many_spenders` above 50,
    `422 spender_cannot_run_agent`, `422 spender_not_found`, `422 spender_group_not_found`). It is applied in
    the same transaction, revision and audit record as any term change. Removing spenders alone is allowed
    while a purchase is being reserved; the reserved purchase is then refused before it is signed. Adding a
    spender, or changing terms together with spenders, is refused during a reservation.
    """
    wallet_repo()
    try:
        row = update_mandate_for(
            user, mandate_id, body.expected_revision, _mandate_changes(body), _spender_pairs(body.spenders)
        )
    except MandateRefused as exc:
        raise _refusal(exc) from None
    except ControlAuditFailed:
        raise control_audit_failed() from None
    return with_spenders([mandate_view(row)])[0]


@router.get("/mandates", response_model=list[MandateView])
def list_mandates(
    all: bool = Query(False, description="Every user's mandates; needs the Agent Wallet grant"),
    agent_id: str | None = None,
    status: str | None = None,
    mandate_id: str | None = Query(None, description="Only this mandate"),
    limit: int = Query(50, ge=1, le=500),
    usage: bool = Query(
        False,
        description="Add `settled_usd`, `pending_usd` and `remaining_usd` to your own mandates; only while the `compact_agent_panel` switch is on",
    ),
    user: dict = Depends(require_human_credential),
):
    """The caller's Spending Mandates, newest first. `mandate_id` narrows to one mandate. `usage=true` adds what each of your own mandates has paid in its usage window, what is pending, and its remaining headroom."""
    repo = wallet_repo()
    filters: dict[str, str] = {}
    if all:
        if not has_resource_access(user, ResourceType.WALLET, "default"):
            raise HTTPException(status_code=403, detail={"code": "wallet_grant_required"})
    else:
        filters["funding_user_id"] = user["id"]
    if agent_id:
        filters["agent_id"] = agent_id
    if status:
        filters["status"] = status
    if mandate_id:
        filters["id"] = mandate_id
    views = with_spenders([mandate_view(r) for r in repo.list_mandates(**filters)[:limit]])
    if usage and get_compact_agent_panel_enabled():
        return _with_usage(views, user["id"])
    return JSONResponse([MandateView(**v).model_dump(mode="json", exclude=USAGE_FIELDS) for v in views])


def _usage_rows(user_id: str, wanted: set[str]) -> dict[str, dict]:
    finance = wallet_finance_repo()
    now = datetime.now(UTC)
    ids = sorted(wanted)
    found: dict[str, dict] = {}
    for start in range(0, len(ids), MAX_PAGE):
        chunk = tuple(ids[start : start + MAX_PAGE])
        page = finance.mandate_page(
            MandateFilter(user_id=user_id, mandate_ids=chunk), now=now, after=None, limit=len(chunk)
        )
        found.update({r["id"]: r for r in page.rows})
    return found


def _with_usage(views: list[dict], user_id: str) -> list[dict]:
    wanted = {v["id"] for v in views if v["funding_user_id"] == user_id}
    if not wanted:
        return views
    usage = _usage_rows(user_id, wanted)
    return [
        {
            **v,
            "settled_usd": atomic_to_usd(usage[v["id"]]["settled_atomic"]),
            "pending_usd": atomic_to_usd(usage[v["id"]]["pending_atomic"]),
            "remaining_usd": _usd(usage[v["id"]].get("remaining_atomic")),
        }
        if v["id"] in usage and v["funding_user_id"] == user_id
        else v
        for v in views
    ]


@router.delete("/mandates/{mandate_id}", status_code=204)
def revoke_mandate(
    mandate_id: str,
    reason: str | None = Query(None, max_length=500, description="Why the mandate is revoked; kept in the audit"),
    user: dict = Depends(require_human_credential),
):
    """Revoke your own Spending Mandate as its Funding User; `reason` is optional.

    An Agent Wallet manager revoking another person's mandate uses
    `PUT /api/v1/wallet/finance/mandates/{mandate_id}/revocation`, which needs a reason; this route
    answers `403 finance_revocation_required` to them.
    """
    repo = wallet_repo()
    row = repo.get_mandate(mandate_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "mandate_not_found"})
    if row["funding_user_id"] != user["id"]:
        if has_resource_access(user, ResourceType.WALLET, "default"):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "finance_revocation_required",
                    "message": "Revoke another person's mandate with PUT "
                    f"/api/v1/wallet/finance/mandates/{mandate_id}/revocation and a reason.",
                },
            )
        raise HTTPException(status_code=403, detail={"code": "not_mandate_owner"})
    note = (reason or "").strip() or None
    try:
        revoked = repo.revoke_mandate(
            mandate_id, user["id"], note, audit=ControlAudit(user["id"], "wallet.mandate.revoke", "mandate", note)
        )
    except ControlAuditFailed:
        raise control_audit_failed() from None
    if revoked is None:
        current = repo.get_mandate(mandate_id)
        if current is None or current["status"] != "revoked":
            raise HTTPException(status_code=409, detail={"code": "mandate_not_active"})
    return Response(status_code=204)


def _usd(value: int | None) -> str | None:
    return None if value is None else atomic_to_usd(value)


def _remaining(limit: int, used: int, frozen: bool) -> int:
    return 0 if frozen else max(limit - used, 0)


def _effective_limits(
    row: dict, allowances: dict[str, dict], usage: dict[str, dict[str, int]], wallets: dict[str, dict], ceiling: str
) -> EffectiveLimits:
    allowance = allowances.get(row["funding_user_id"])
    used = usage.get(row["funding_user_id"], {})
    wallet = wallets.get(row["wallet_id"], {})
    frozen = bool(allowance and allowance["frozen"])
    today = month = None
    if allowance is not None:
        today = _remaining(
            allowance["daily_atomic"], used.get("today_settled", 0) + used.get("today_pending", 0), frozen
        )
        month = _remaining(
            allowance["monthly_atomic"], used.get("month_settled", 0) + used.get("month_pending", 0), frozen
        )
    return EffectiveLimits(
        allowance_remaining_today_usd=_usd(today),
        allowance_remaining_month_usd=_usd(month),
        allowance_frozen=frozen,
        per_purchase_cap_usd=_usd(row["per_purchase_cap_atomic"]),
        wallet_max_purchase_usd=ceiling,
        merchant_limits_apply=True,
        wallet_available_usd=_usd(wallet.get("available")),
        wallet_status=wallet.get("status"),
    )


def _finance_mandate_view(row: dict, limits: EffectiveLimits, spenders: list[dict]) -> FinanceMandateView:
    funding_user = person_ref(
        row["funding_user_id"],
        name=row.get("funding_user_name"),
        email=row.get("funding_user_email"),
        exists=row.get("funding_user_exists"),
    )
    agent = agent_ref(row["agent_id"], name=row.get("agent_name"), exists=row.get("agent_exists"))
    assert funding_user is not None and agent is not None
    return FinanceMandateView(
        id=row["id"],
        funding_user=funding_user,
        agent=agent,
        session_id=row.get("session_id"),
        task=row["task"],
        amount_usd=atomic_to_usd(row["amount_atomic"]),
        period=row["period"],
        per_purchase_cap_usd=_usd(row["per_purchase_cap_atomic"]),
        usage_window=UsageWindow(
            kind="monthly" if row["period"] == "monthly" else "lifetime",
            start=row.get("usage_window_start"),
            end=row.get("usage_window_end"),
        ),
        settled_usd=atomic_to_usd(row["settled_atomic"]),
        pending_usd=atomic_to_usd(row["pending_atomic"]),
        mandate_remaining_usd=_usd(row.get("remaining_atomic")),
        effective_limits=limits,
        expires_at=row["expires_at"],
        status=row["effective_status"],
        revoked_by=person_ref(
            row.get("revoked_by"),
            name=row.get("revoked_by_name"),
            email=row.get("revoked_by_email"),
            exists=row.get("revoked_by_exists"),
        ),
        revoked_at=row.get("revoked_at"),
        revoke_reason=row.get("revoke_reason"),
        created_at=row["created_at"],
        spenders=[SpenderView(**spender) for spender in spenders],
        **authorization_ceiling_view(),
    )


def _wallet_figures(wallet_ids: set[str], now: datetime) -> dict[str, dict]:
    figures: dict[str, dict] = {}
    for wallet_id in wallet_ids:
        snapshot = wallet_finance_repo().finance_snapshot(wallet_id, now)
        wallet = wallet_repo().get_wallet(wallet_id)
        figures[wallet_id] = {
            "available": snapshot.available if snapshot else None,
            "status": wallet["status"] if wallet else None,
        }
    return figures


@router.get("/finance/mandates", response_model=FinanceMandatePage)
def list_finance_mandates(
    status: Literal["active", "revoked", "expired"] | None = None,
    user_id: str | None = None,
    agent_id: str | None = None,
    mandate_id: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    cursor: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    _actor: dict = Depends(_wallet_reader),
):
    """Every Spending Mandate, or the one `mandate_id` names, with its usage in the enforcement window and the limits that bind it.

    A `monthly` mandate reports the current UTC month by reservation date, a lifetime one every
    purchase. `effective_limits` adds the Funding User's remaining allowance, the instance ceiling,
    the wallet's available balance, and notes that per-merchant limits apply at purchase time.
    `mandate_remaining_usd` is the mandate's own headroom, not guaranteed spending power: a
    purchase within it can still be refused by the allowance, a merchant limit, the per-purchase
    cap, the instance ceiling or the wallet's available balance. A malformed instance ceiling
    answers `422 invalid_wallet_setting`.
    `q` keeps the mandates whose task, agent or Funding User holds every word, ignoring case and accents.
    A cursor reused with other filters or another `q` answers `422 invalid_cursor`.
    """
    finance = wallet_finance_repo()
    now = datetime.now(UTC)
    search = " ".join((q or "").split()) or None
    bound = filters_hash(
        {"status": status, "user_id": user_id, "agent_id": agent_id, "mandate_id": mandate_id, "q": search}
    )
    after = None
    if cursor:
        try:
            after = decode_cursor(cursor, sort="created_at", order="desc", filters_hash=bound)
        except InvalidCursor:
            raise HTTPException(status_code=422, detail={"code": "invalid_cursor"}) from None
    try:
        page = finance.mandate_page(
            MandateFilter(status=status, user_id=user_id, agent_id=agent_id, mandate_id=mandate_id, q=search),
            now=now,
            after=after,
            limit=limit,
        )
    except InvalidFinanceQuery:
        raise HTTPException(status_code=422, detail={"code": "invalid_cursor"}) from None
    next_cursor = None
    if page.next_after is not None:
        next_cursor = encode_cursor("created_at", "desc", bound, page.next_after[0], page.next_after[1])
    return FinanceMandatePage(
        mandates=_finance_mandate_views(page.rows, now),
        next_cursor=next_cursor,
        last_page=next_cursor is None,
        total=page.total,
        as_of=page.as_of,
    )


def _finance_mandate_views(rows: list[dict], now: datetime) -> list[FinanceMandateView]:
    allowances = {a["user_id"]: a for a in wallet_repo().list_allowances()}
    usage = wallet_finance_repo().allowance_usage(now)
    wallets = _wallet_figures({r["wallet_id"] for r in rows}, now)
    ceiling = _ceiling_usd()
    spenders = {v["id"]: v["spenders"] for v in with_spenders([{"id": r["id"]} for r in rows])}
    return [
        _finance_mandate_view(r, _effective_limits(r, allowances, usage, wallets, ceiling), spenders.get(r["id"], []))
        for r in rows
    ]


@router.get("/finance/mandates/{mandate_id}", response_model=FinanceMandateView)
def get_finance_mandate(mandate_id: str, _actor: dict = Depends(_wallet_reader)):
    """One Spending Mandate: its Funding User and agent, usage in the enforcement window, effective limits and lifecycle.

    `task` is untrusted text stated when the mandate was requested, possibly by the agent itself.
    A `monthly` mandate reports the current UTC month by reservation date (`usage_window` carries its
    bounds), a lifetime one every purchase. `effective_limits` adds the Funding User's remaining
    allowance, the instance ceiling, the wallet's available balance, and notes that per-merchant
    limits apply at purchase time; `mandate_remaining_usd` is headroom, not guaranteed spending power.
    A revoked mandate names who revoked it, when and why. Its purchases are paged by
    `GET /api/v1/wallet/finance/purchases?mandate_id=`. An unknown id answers `404 mandate_not_found`.
    """
    now = datetime.now(UTC)
    page = wallet_finance_repo().mandate_page(MandateFilter(mandate_id=mandate_id), now=now, after=None, limit=1)
    if not page.rows:
        raise HTTPException(status_code=404, detail={"code": "mandate_not_found"})
    return _finance_mandate_views(page.rows, now)[0]


def _ceiling_usd() -> str:
    try:
        return atomic_to_usd(usd_to_atomic(str(get_value("wallet", "max_purchase_usd", default="5"))))
    except ValueError:
        raise HTTPException(
            status_code=422, detail={"code": "invalid_wallet_setting", "setting": "max_purchase_usd"}
        ) from None


def _mandate_state(row: dict) -> MandateState:
    return MandateState(
        id=row["id"],
        status=effective_status(row),
        revoked_by=_person(row.get("revoked_by")),
        revoked_at=row.get("revoked_at"),
        revoke_reason=row.get("revoke_reason"),
    )


@router.put("/finance/mandates/{mandate_id}/revocation", response_model=MandateControlResult)
def revoke_finance_mandate(
    mandate_id: str,
    body: RevocationBody,
    _human: dict = Depends(require_human_credential),
    actor: dict = Depends(_wallet_manager),
):
    """Revoke an active Spending Mandate as an Agent Wallet manager; `reason` is required.

    Answers the mandate before and after and its Remaining Exposure before and after, each with its
    own `as_of`: purchases already reserved or signed under it still settle or release.
    `404 mandate_not_found`, `409 mandate_not_active`, `422 reason_required`.
    """
    repo = wallet_repo()
    wallet_finance_repo()
    reason = body.reason.strip()
    if not reason:
        raise _reason_required()
    current = repo.get_mandate(mandate_id)
    if current is None:
        raise HTTPException(status_code=404, detail={"code": "mandate_not_found"})
    if effective_status(current) != "active":
        raise _not_active(current)
    exposure_before = _exposure("mandate", mandate_id)
    try:
        revoked = repo.revoke_mandate(
            mandate_id, actor["id"], reason, audit=ControlAudit(actor["id"], "wallet.mandate.revoke", "mandate", reason)
        )
    except ControlAuditFailed:
        raise control_audit_failed() from None
    if revoked is None:
        latest = repo.get_mandate(mandate_id)
        raise _not_active(latest or current)
    before, after = revoked
    return MandateControlResult(
        before=_mandate_state(before),
        after=_mandate_state(after),
        exposure_before=exposure_before,
        exposure=_exposure("mandate", mandate_id),
        after_is_current=_is_current("mandate", repo.get_mandate(mandate_id), after),
    )


def _not_active(row: dict) -> HTTPException:
    return HTTPException(status_code=409, detail={"code": "mandate_not_active", "status": effective_status(row)})


def _search_term(q: str) -> str | None:
    term = q.strip()
    return term if len(term) >= _MIN_QUERY else None


@router.get("/people", response_model=list[PersonRef])
def search_people(
    q: str = Query("", max_length=200),
    limit: int = Query(10, ge=1, le=10),
    _human: dict = Depends(require_human_credential),
    _actor: dict = Depends(_wallet_manager),
):
    """Active people in the directory, the caller included, to assign a Spending Allowance to.

    Matches name or email; a query under two characters answers an empty list.
    """
    finance = wallet_finance_repo()
    term = _search_term(q)
    if term is None:
        return []
    return [
        PersonRef(id=r["id"], name=r.get("name"), email=r.get("email"), deleted=False)
        for r in finance.search_directory(term, limit)
    ]


@router.get("/finance/funding-users", response_model=list[PersonRef])
def search_funding_users(
    q: str = Query("", max_length=200),
    limit: int = Query(10, ge=1, le=10),
    _actor: dict = Depends(_wallet_reader),
):
    """People who hold a Spending Allowance or funded a purchase, to filter records by.

    Matches id, name or email; a deleted person keeps the id and shows `deleted: true`. A query
    under two characters answers an empty list.
    """
    finance = wallet_finance_repo()
    term = _search_term(q)
    if term is None:
        return []
    return [
        PersonRef(id=r["id"], name=r.get("name"), email=r.get("email"), deleted=not r.get("exists"))
        for r in finance.search_funding_users(term, limit)
    ]
