from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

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
    is_manager: bool
