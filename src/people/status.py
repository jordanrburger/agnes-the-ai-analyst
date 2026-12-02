from __future__ import annotations

from datetime import datetime
from typing import Any

from src.directory.sync import LABELS, SYNC_PREFIX
from src.repositories import directory_repo

ACTIVE = "active"
DEACTIVATED = "deactivated"
NOT_REPORTED = "not_reported"


def account_deactivated(account: dict[str, Any] | None) -> bool:
    return account is not None and (account.get("deactivated_at") is not None or account.get("active") is False)


def not_reported_by_email(emails: list[str]) -> dict[str, dict[str, Any]]:
    wanted = sorted({e for e in emails if e})
    return directory_repo().not_reported(wanted) if wanted else {}


def provider_label(source: str) -> str:
    key = source[len(SYNC_PREFIX) :] if source.startswith(SYNC_PREFIX) else source
    return LABELS.get(key, key)


def status_fields(account: dict[str, Any] | None, stale: dict[str, Any] | None) -> dict[str, Any]:
    if account_deactivated(account):
        return {"status": DEACTIVATED, "not_reported_by": None, "not_reported_since": None}
    if stale:
        since: datetime | None = stale.get("since")
        return {
            "status": NOT_REPORTED,
            "not_reported_by": provider_label(str(stale["source"])),
            "not_reported_since": since,
        }
    return {"status": ACTIVE, "not_reported_by": None, "not_reported_since": None}
