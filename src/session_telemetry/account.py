from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

NO_ORGANIZATION = ""
CLAUDE_CODE = "claude_code"

ENTERPRISE_ORG = "enterprise_org"
OTHER_ACCOUNT = "other_account"
NO_ACCOUNT = "no_account"
ACCOUNT_KINDS = (ENTERPRISE_ORG, OTHER_ACCOUNT, NO_ACCOUNT)


def merge_organization_id(current: str | None, new: str | None) -> str | None:
    return current or new or (current if current is not None else new)


_CACHE_SECONDS = 30.0
_cached: tuple[float, frozenset[str]] | None = None


def enterprise_organization_ids() -> frozenset[str]:
    global _cached
    now = time.monotonic()
    if _cached is not None and now - _cached[0] < _CACHE_SECONDS:
        return _cached[1]
    found = _read_enterprise_organization_ids()
    _cached = (now, found)
    return found


def _read_enterprise_organization_ids() -> frozenset[str]:
    from app.instance_config import get_value

    raw = get_value("session_telemetry", "enterprise_organization_ids", default=None)
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return frozenset()
    return frozenset(str(item).strip().lower() for item in raw if str(item).strip())


def account_kind(session: Mapping[str, Any]) -> str | None:
    organization_id = session.get("organization_id")
    if organization_id is None or session.get("client", CLAUDE_CODE) != CLAUDE_CODE:
        return None
    if organization_id == NO_ORGANIZATION:
        return NO_ACCOUNT
    enterprise = enterprise_organization_ids()
    if not enterprise:
        return None
    return ENTERPRISE_ORG if organization_id.strip().lower() in enterprise else OTHER_ACCOUNT
