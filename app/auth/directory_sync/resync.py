from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from src.directory.sync import (
    PROVIDERS,
    SIGNING_NOT_GRANTED,
    directory_sync_enabled,
    not_configured_message,
)

logger = logging.getLogger(__name__)

RUN_BUDGET_SECONDS = 80.0
RUN_LIMIT_MAX = 500


def _entra_configured() -> bool:
    from app.auth.group_sources import entra

    return entra.configured()


def _okta_configured() -> bool:
    from app.auth.group_sources import okta

    return okta.configured()


def _google_configured() -> bool:
    from app.auth.group_resync import google_sync_configured

    return google_sync_configured()


_PROVIDER_CONFIGURED: dict[str, Callable[[], bool]] = {
    "entra": _entra_configured,
    "okta": _okta_configured,
    "google": _google_configured,
}


def provider_configured(provider: str) -> bool:
    return _PROVIDER_CONFIGURED[provider]()


def configured(provider: str) -> bool:
    return directory_sync_enabled() and provider_configured(provider)


def _empty_tally(provider: str, *, skipped: bool) -> dict[str, Any]:
    return {
        "provider": provider,
        "skipped": skipped,
        "read": 0,
        "updated": 0,
        "unchanged": 0,
        "gone": 0,
        "failed": 0,
        "not_eligible": 0,
        "remaining": 0,
        "blocked": 0,
        "recently_read": 0,
        "missing_scope": None,
        "message": None,
    }


class PersonNotFound(LookupError):
    pass


def _known_person(email: str) -> str:
    from src.repositories import directory_repo, users_repo
    from src.user_identity import normalize_email

    address = normalize_email(email)
    row = users_repo().get_by_email(address)
    if row and row.get("active", True) and (row.get("kind") or "human") == "human":
        return address
    if "@" in address and directory_repo().resolve_person(address) is not None:
        return address
    raise PersonNotFound(email)


def stalled(tally: dict[str, Any]) -> bool:
    return bool(tally["blocked"]) and not (tally["updated"] or tally["unchanged"] or tally["gone"])


def _message(tally: dict[str, Any]) -> str | None:
    from app.api.directory_sync_report import blocking_permission

    code = tally.get("error")
    count = tally["blocked"] or (tally["failed"] if code == SIGNING_NOT_GRANTED else 0)
    if not count:
        return None
    permission = blocking_permission(tally["provider"], code)
    parts = [f"{count} could not be read until {permission.name} is granted: {permission.where_to_grant}."]
    if tally["remaining"] and stalled(tally):
        parts.append(f"Grant {permission.name} in the provider first: running it again reads nobody until then.")
    return " ".join(parts)


def run_now(
    provider: str | None = None,
    limit: int = 100,
    *,
    email: str | None = None,
    budget_seconds: float = RUN_BUDGET_SECONDS,
) -> dict[str, Any]:
    from app.auth.directory_sync import sweep

    if provider is not None and provider not in PROVIDERS:
        raise ValueError(f"unknown directory sync provider {provider!r}")
    chosen = PROVIDERS if provider is None else (provider,)
    address = _known_person(email) if email else None
    enabled = directory_sync_enabled()
    deadline = time.monotonic() + budget_seconds
    timed_out = False
    tallies: list[dict[str, Any]] = []
    for name in chosen:
        if not (enabled and provider_configured(name)):
            skipped = _empty_tally(name, skipped=True)
            skipped["message"] = not_configured_message(name)
            tallies.append(skipped)
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            tallies.append(_empty_tally(name, skipped=False))
            continue
        if address:
            tally = sweep.read_one(name, address)
        else:
            tally = sweep.sweep_provider(name, force_full=True, budget_seconds=remaining)
        timed_out = timed_out or bool(tally.pop("timed_out", False))
        tally["message"] = _message(tally) or tally.get("message")
        tallies.append({k: tally[k] for k in _empty_tally(name, skipped=False)})
    return {"providers": tallies, "timed_out": timed_out}
