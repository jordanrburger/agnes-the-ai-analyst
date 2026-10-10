from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.api.wallet_refs import FundingView

AccessStatus = Literal["provisioning", "active", "provisioning_failed", "failed", "expired", "revoked"]


class AccessSharing(BaseModel):
    everyone: bool
    group_ids: list[str]
    locked: bool


class AccessView(BaseModel):
    access_id: str
    mcp_source_id: str
    adapter: str
    status: AccessStatus
    expires_at: datetime | None
    balance_usd: str | None
    balance_status: Literal["ok", "unknown"]
    balance_observed_at: datetime | None
    sharing: AccessSharing
    buying_agent_id: str
    funding_user_id: str = Field(description="Payer of the access's current generation.")
    manager_user_id: str = Field(description="Owner who manages the access: sharing and renewal.")
    purchase_id: str | None
    purchase_state: str | None
    tools: list[str]
    mutating_tools: list[str]
    is_manager: bool
    funding: FundingView | None = Field(
        None, description="Whose budget paid this purchase; set on the purchase response only."
    )


class BuyAccessBody(BaseModel):
    adapter: str = Field(min_length=1, max_length=64)
    amount_usd: str = Field(min_length=1, max_length=32)
    purpose: str = Field(min_length=1, max_length=2000)
    sharing: list[str] = Field(default_factory=list, max_length=50)
    renew_access_id: str | None = Field(default=None, max_length=64)
    idempotency_key: str = Field(min_length=1, max_length=200)
    quote_only: bool = False


class AccessList(BaseModel):
    accesses: list[AccessView]
    next_offset: int | None = None


class SharingBody(BaseModel):
    sharing: list[str] = Field(max_length=50)


UsageGroupBy = Literal["user", "agent", "group", "tool"]
FinanceUsageGroupBy = Literal["user", "agent", "group", "access", "tool"]


class AccessUsageRow(BaseModel):
    key: str | None
    total: int
    started: int
    ok: int
    denied: int
    upstream_error: int
    timeout: int
    cancelled: int
    unknown: int


class AccessUsageList(BaseModel):
    access_id: str | None
    group_by: FinanceUsageGroupBy
    since: datetime | None
    until: datetime | None = None
    note: str | None = None
    rows: list[AccessUsageRow]


GenerationOutcome = Literal["active", "pending", "superseded", "failed_unpaid", "failed_paid", "paid_lost_activation"]


class AccessGenerationView(BaseModel):
    generation: int
    status: Literal["pending", "active", "superseded", "failed"]
    outcome: GenerationOutcome
    payer_user_id: str
    spent_by_user_id: str
    failure_reason: str | None
    paid: bool
    amount_usd: str
    purchase_id: str | None
    purchase_state: str | None
    expires_at: datetime | None
    activated_at: datetime | None
    created_at: datetime


class FinanceAccessView(AccessView):
    created_at: datetime
    sharing_locked_by: str | None
    sharing_locked_at: datetime | None
    revoked_by: str | None
    revoked_at: datetime | None
    revoked_reason: str | None
    usage: AccessUsageRow
    generations: list[AccessGenerationView]
    reprovisionable: bool
    merchant_name: str
    buying_agent_name: str | None
    funding_user_email: str | None
    funding_user_name: str | None
    manager_user_email: str | None
    manager_user_name: str | None
    group_names: dict[str, str]


class FinanceAccessList(BaseModel):
    accesses: list[FinanceAccessView]
    next_offset: int | None = None


class RevocationBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class FinanceSharingBody(SharingBody):
    reason: str | None = Field(None, max_length=500)


class ReasonBody(BaseModel):
    reason: str | None = Field(None, max_length=500)


class AccessTestCallBody(BaseModel):
    tool: str = Field(min_length=1, max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)


class AccessCallBody(BaseModel):
    arguments: dict[str, Any] = Field(default_factory=dict)
    access_id: str | None = Field(default=None, max_length=64)


class AccessToolResult(BaseModel):
    text: str
    data: Any = None


class AccessCallResponse(BaseModel):
    ok: bool
    access_id: str | None
    usage_id: str | None
    result: AccessToolResult
    truncated: bool


class AccessCallError(BaseModel):
    error: str
    detail: str | None = None
    access_id: str | None = None
    usage_id: str | None = None
    result: AccessToolResult | None = None
    truncated: bool = False
