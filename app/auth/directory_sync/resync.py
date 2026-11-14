from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from src.directory.sync import (
    PROVIDERS,
    OrgProfile,
    ProfileGone,
    ProfileUnavailable,
    ReadResult,
    clock_source,
    directory_sync_enabled,
    missing_scope_outcomes,
    not_configured_message,
    source_for,
)

logger = logging.getLogger(__name__)

RUN_BUDGET_SECONDS = 45.0
RUN_LIMIT_MAX = 500
RESYNC_WINDOW_MINUTES = 15


def apply_read(provider: str, user_id: str, email: str, result: ReadResult) -> str:
    from src.audit_helpers import log_safe
    from src.repositories import directory_repo
    from src.user_identity import normalize_email

    source = source_for(provider)
    address = normalize_email(email)
    if isinstance(result, OrgProfile):
        fields = directory_repo().record_sync_profile(source, email=address, user_id=user_id, profile=result)
        if not fields:
            return "unchanged"
        log_safe(
            user_id=user_id,
            action="directory.sync_apply",
            resource=f"user:{user_id}",
            params={"source": source, "fields": fields},
            result="success",
            client_kind="system",
        )
        return "applied"
    if isinstance(result, ProfileGone):
        directory_repo().mark_sync_stale(source, address)
        return "user_gone"
    if isinstance(result, ProfileUnavailable):
        directory_repo().record_sync_error(source, code=result.code, missing_scope=result.missing_scope)
        return f"unavailable:{result.code}"
    raise TypeError(f"unexpected directory sync read result {type(result).__name__}")


def _entra_configured() -> bool:
    from app.auth.group_sources import entra

    return entra.configured()


def _okta_configured() -> bool:
    from app.auth.group_sources import okta

    return okta.configured()


def _google_configured() -> bool:
    from app.auth.group_resync import google_sync_configured

    return google_sync_configured()


def _entra_eligible(user_id: str, _state: dict | None) -> bool:
    from app.auth.group_sources import entra
    from src.repositories import group_sync_state_repo

    return entra._eligible(user_id, group_sync_state_repo().get(user_id, entra.SOURCE))


def _okta_eligible(user_id: str, _state: dict | None) -> bool:
    from app.auth.group_sources import okta

    return okta._eligible(user_id, None)


def _google_eligible(user_id: str, _state: dict | None) -> bool:
    from app.auth.group_resync import account_syncs_from_google

    return account_syncs_from_google(user_id)


def _entra_read(user_id: str, email: str) -> ReadResult:
    from app.auth.directory_sync import entra

    return entra.read(user_id, email)


def _okta_read(user_id: str, email: str) -> ReadResult:
    from app.auth.directory_sync import okta

    return okta.read(user_id, email)


def _google_read(user_id: str, email: str) -> ReadResult:
    from app.auth.directory_sync import google

    return google.read(user_id, email)


_PROVIDER_CONFIGURED: dict[str, Callable[[], bool]] = {
    "entra": _entra_configured,
    "okta": _okta_configured,
    "google": _google_configured,
}
_PROVIDER_ELIGIBLE: dict[str, Callable[[str, dict | None], bool]] = {
    "entra": _entra_eligible,
    "okta": _okta_eligible,
    "google": _google_eligible,
}
_PROVIDER_READ: dict[str, Callable[[str, str], ReadResult]] = {
    "entra": _entra_read,
    "okta": _okta_read,
    "google": _google_read,
}


def provider_configured(provider: str) -> bool:
    return _PROVIDER_CONFIGURED[provider]()


def configured(provider: str) -> bool:
    return directory_sync_enabled() and provider_configured(provider)


def _state(provider: str) -> Any:
    from src.repositories import group_sync_state_repo
    from src.repositories.group_sync_state_pg import BoundGroupSyncState

    return BoundGroupSyncState(group_sync_state_repo(), clock_source(provider))


def _apply(provider: str, user_id: str, email: str) -> str:
    outcome = apply_read(provider, user_id, email, _PROVIDER_READ[provider](user_id, email))
    try:
        _state(provider).record(user_id, outcome, applied=not outcome.startswith("unavailable:"))
    except Exception:
        logger.warning("%s directory sync: could not record the read of user %s", provider, user_id, exc_info=True)
    return outcome


def _spec(provider: str) -> Any:
    from app.auth.group_resync import SourceSpec

    return SourceSpec(
        name=clock_source(provider),
        label=f"{provider}-directory",
        configured=lambda: configured(provider),
        state=lambda: _state(provider),
        eligible=_PROVIDER_ELIGIBLE[provider],
        ineligible_outcome="not_eligible",
        apply=lambda user_id, email: _apply(provider, user_id, email),
        synced_names=lambda _user_id: set(),
        audited_outcomes=frozenset(),
        audit_params=lambda *_: {},
    )


def specs() -> dict[str, Any]:
    return {clock_source(provider): _spec(provider) for provider in PROVIDERS}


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


def _count(tally: dict[str, Any], outcome: str) -> None:
    if outcome == "applied":
        tally["updated"] += 1
    elif outcome in ("unchanged", "fresh"):
        tally["unchanged"] += 1
    elif outcome == "user_gone":
        tally["gone"] += 1
    elif outcome.startswith("unavailable:"):
        tally["failed"] += 1
    elif outcome == "not_eligible":
        tally["not_eligible"] += 1


class PersonNotFound(LookupError):
    pass


def _person(email: str) -> dict[str, Any]:
    from src.repositories import users_repo
    from src.user_identity import normalize_email

    row = users_repo().get_by_email(normalize_email(email))
    if not row or not row.get("active", True) or (row.get("kind") or "human") != "human":
        raise PersonNotFound(email)
    return {"id": row["id"], "email": row["email"]}


def stalled(tally: dict[str, Any]) -> bool:
    return bool(tally["blocked"]) and not (tally["updated"] or tally["unchanged"] or tally["gone"])


def _message(tally: dict[str, Any]) -> str | None:
    parts: list[str] = []
    if tally["blocked"]:
        permission = tally["missing_scope"] or "the read permission"
        parts.append(
            f"{tally['blocked']} could not be read until {permission} is granted in the provider; "
            "they are not counted as remaining."
        )
        if tally["remaining"] and stalled(tally):
            parts.append(f"Grant {permission} in the provider first: running it again reads nobody until then.")
    if tally["recently_read"]:
        parts.append(
            f"{tally['recently_read']} read in the last {RESYNC_WINDOW_MINUTES} minutes were skipped; "
            "re-read one person now with an email."
        )
    return " ".join(parts) or None


def run_now(
    provider: str | None = None,
    limit: int = 100,
    *,
    email: str | None = None,
    budget_seconds: float = RUN_BUDGET_SECONDS,
) -> dict[str, Any]:
    from app.auth.group_resync import RESYNC_INTERVAL_SECONDS, resync_user
    from src.repositories import directory_repo

    if provider is not None and provider not in PROVIDERS:
        raise ValueError(f"unknown directory sync provider {provider!r}")
    limit = max(1, min(int(limit), RUN_LIMIT_MAX))
    chosen = PROVIDERS if provider is None else (provider,)
    person = _person(email) if email else None
    deadline = time.monotonic() + budget_seconds
    enabled = directory_sync_enabled()
    timed_out = False
    tallies: list[dict[str, Any]] = []
    for name in chosen:
        if not (enabled and provider_configured(name)):
            skipped = _empty_tally(name, skipped=True)
            skipped["message"] = not_configured_message(name)
            tallies.append(skipped)
            continue
        tally = _empty_tally(name, skipped=False)
        tallies.append(tally)
        clock = clock_source(name)
        blocked_outcomes = missing_scope_outcomes()
        due = [person] if person else directory_repo().due_for_sync(clock, limit, RESYNC_INTERVAL_SECONDS)
        with directory_repo().batched_sync_headers():
            for row in due:
                if time.monotonic() >= deadline:
                    timed_out = True
                    break
                tally["read"] += 1
                try:
                    outcome = resync_user(row["id"], row["email"], min_age_seconds=0, trigger="manual", source=clock)
                except Exception:
                    logger.warning("%s directory sync: run failed for user %s", name, row["id"], exc_info=True)
                    outcome = "unavailable:error"
                _count(tally, outcome)
        tally["remaining"] = (
            0 if person else directory_repo().count_due(clock, RESYNC_INTERVAL_SECONDS, blocked_outcomes)
        )
        tally["blocked"] = directory_repo().count_blocked(clock, blocked_outcomes)
        tally["recently_read"] = 0 if person else directory_repo().count_recently_read(clock, RESYNC_INTERVAL_SECONDS)
    state = directory_repo().sync_state() if any(not t["skipped"] for t in tallies) else {}
    for tally in tallies:
        if not tally["skipped"]:
            tally["missing_scope"] = (state.get(source_for(tally["provider"])) or {}).get("missing_scope")
            tally["message"] = _message(tally)
    return {"providers": tallies, "timed_out": timed_out}
