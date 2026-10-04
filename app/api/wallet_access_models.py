from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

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
    funding_user_id: str
    purchase_id: str | None
    purchase_state: str | None
    tools: list[str]
    mutating_tools: list[str]
    is_manager: bool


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
    access_id: str
    group_by: UsageGroupBy
    since: datetime | None
    rows: list[AccessUsageRow]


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
