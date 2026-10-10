from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from src.wallet.attention import LiveCondition, notice_incident_key, notice_severity, notice_workflow
from src.wallet.units import atomic_to_usd

_SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class PersonRef(BaseModel):
    id: str
    name: str | None
    email: str | None
    deleted: bool


class FundingSwitched(BaseModel):
    mandate_id: str
    status: Literal["expired", "revoked"]


class FundingView(BaseModel):
    source: Literal["own", "shared", "none"] = Field(
        description="Whose Spending Mandate pays: your own, the agent owner's shared one, or none."
    )
    payer_name: str | None = Field(None, description="The agent owner paying, only for `shared`.")
    switched_from: FundingSwitched | None = Field(
        None, description="Your own mandate that lapsed, when this purchase moved to the shared budget."
    )
    notice: str | None = Field(None, description="Plain-language note for the caller when funding switched.")


class AgentRef(BaseModel):
    id: str
    name: str | None
    deleted: bool


class MerchantRef(BaseModel):
    id: str
    origin: str | None
    display_name: str | None


class RelatedRef(BaseModel):
    type: Literal["purchase", "merchant"]
    id: str
    href: str


class ExposureView(BaseModel):
    scope: Literal["wallet", "user", "mandate", "merchant"]
    id: str
    reserved_usd: str
    signed_usd: str
    count: int
    as_of: datetime


class LiveConditionView(BaseModel):
    source: Literal["live"]
    key: str
    incident_key: str
    kind: Literal[
        "low_balance",
        "reconciliation_halted",
        "reconciliation_stale",
        "unexplained_outflow",
        "overdue_settlement",
        "balance_shortfall",
    ]
    severity: Literal["urgent", "warning"]
    entity_type: str
    entity_id: str
    title: str
    detail: str
    action_label: str
    action_href: str
    since: datetime | None


class NoticeItemView(BaseModel):
    source: Literal["notice"]
    key: str
    incident_key: str
    notice_id: str
    kind: str
    severity: Literal["urgent", "warning", "info"]
    workflow: Literal["condition", "investigation", "activity"]
    status: Literal["open", "acknowledged", "resolved"]
    title: str
    message: str
    created_at: datetime
    acknowledged_by: PersonRef | None
    acknowledged_at: datetime | None
    resolved_by: PersonRef | None
    resolved_at: datetime | None
    resolved_automatically: bool
    related: RelatedRef | None


AttentionView = Annotated[LiveConditionView | NoticeItemView, Field(discriminator="source")]


def person_ref(user_id: str | None, *, name: str | None, email: str | None, exists: bool | None) -> PersonRef | None:
    if not user_id:
        return None
    return PersonRef(id=user_id, name=name, email=email, deleted=not exists)


def agent_ref(agent_id: str | None, *, name: str | None, exists: bool | None) -> AgentRef | None:
    if not agent_id:
        return None
    return AgentRef(id=agent_id, name=name, deleted=not exists)


def merchant_ref(merchant_id: str | None, *, origin: str | None, display_name: str | None) -> MerchantRef | None:
    if not merchant_id:
        return None
    return MerchantRef(id=merchant_id, origin=origin, display_name=display_name)


def exposure_view(scope: str, scope_id: str, exposure: dict[str, int], *, as_of: datetime) -> ExposureView:
    return ExposureView.model_validate(
        {
            "scope": scope,
            "id": scope_id,
            "reserved_usd": atomic_to_usd(int(exposure.get("reserved") or 0)),
            "signed_usd": atomic_to_usd(int(exposure.get("signed") or 0)),
            "count": int(exposure.get("count") or 0),
            "as_of": as_of,
        }
    )


def live_condition_view(condition: LiveCondition) -> LiveConditionView:
    return LiveConditionView(
        source="live",
        key=condition.key,
        incident_key=condition.incident_key,
        kind=condition.kind,
        severity=condition.severity,
        entity_type=condition.entity_type,
        entity_id=condition.entity_id,
        title=condition.title,
        detail=condition.detail,
        action_label=condition.action_label,
        action_href=condition.action_href,
        since=condition.since,
    )


def notice_related(payload: dict[str, Any]) -> RelatedRef | None:
    purchase_id = payload.get("purchase_id") if isinstance(payload, dict) else None
    if isinstance(purchase_id, str) and _SAFE_ID.fullmatch(purchase_id):
        return RelatedRef(type="purchase", id=purchase_id, href=f"/wallet/purchases/{purchase_id}")
    merchant_id = payload.get("merchant_id") if isinstance(payload, dict) else None
    if isinstance(merchant_id, str) and _SAFE_ID.fullmatch(merchant_id):
        return RelatedRef(type="merchant", id=merchant_id, href=f"/wallet/merchants/{merchant_id}")
    return None


def notice_item_view(
    *,
    notice_id: str,
    kind: str,
    payload: dict[str, Any] | None,
    title: str,
    message: str,
    created_at: datetime,
    wallet_id: str | None = None,
    status: Literal["open", "acknowledged", "resolved"] = "open",
    acknowledged_by: PersonRef | None = None,
    acknowledged_at: datetime | None = None,
    resolved_by: PersonRef | None = None,
    resolved_at: datetime | None = None,
) -> NoticeItemView:
    body = payload or {}
    key = f"notice:{notice_id}"
    return NoticeItemView(
        source="notice",
        key=key,
        incident_key=notice_incident_key(kind, body, wallet_id=wallet_id) or key,
        notice_id=notice_id,
        kind=kind,
        severity=notice_severity(kind),
        workflow=notice_workflow(kind),
        status=status,
        title=title,
        message=message,
        created_at=created_at,
        acknowledged_by=acknowledged_by,
        acknowledged_at=acknowledged_at,
        resolved_by=resolved_by,
        resolved_at=resolved_at,
        resolved_automatically=resolved_at is not None and resolved_by is None,
        related=notice_related(body),
    )


def notice_status(row: dict[str, Any]) -> Literal["open", "acknowledged", "resolved"]:
    if row.get("resolved_at") is not None:
        return "resolved"
    if row.get("acknowledged_at") is not None:
        return "acknowledged"
    return "open"
