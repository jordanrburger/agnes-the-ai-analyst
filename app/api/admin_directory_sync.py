from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth.access import require_admin
from src.audit_helpers import log_safe
from src.directory.sync import (
    LABELS,
    MISSING_SCOPE,
    PROVIDERS,
    directory_sync_enabled,
    source_for,
    source_settings,
)
from src.people.switch import people_enabled
from src.repositories import RequiresPostgresBackend, directory_repo, use_pg

router = APIRouter(prefix="/api/admin/directory", tags=["admin-directory"])

RESOURCE = "directory"

ProviderKey = Literal["entra", "okta", "google"]
SyncSource = Literal["sync:entra", "sync:okta", "sync:google"]

_SCOPE_HINTS = {
    "entra": "Grant User.Read.All on the app registration and give admin consent.",
    "okta": "Grant okta.users.read on the app's Okta API Scopes tab.",
    "google": (
        "Add https://www.googleapis.com/auth/admin.directory.user.readonly to the domain-wide delegation "
        "entry of the service account."
    ),
}


def require_directory_sync() -> None:
    if not use_pg():
        raise RequiresPostgresBackend("directory_sync")
    if not people_enabled():
        raise HTTPException(
            status_code=409,
            detail={
                "error": "people_disabled",
                "message": "the People section is switched off on this instance",
            },
        )
    if not directory_sync_enabled():
        raise HTTPException(
            status_code=409,
            detail={
                "error": "directory_sync_off",
                "message": "Directory sync is switched off on this instance. Turn on directory.sync.enabled "
                "(Admin > Settings > Optional pages > Directory sync).",
            },
        )


class DirectorySyncCounts(BaseModel):
    people: int = Field(description="People this provider reported on its last read of them.")
    stale: int = Field(description="People this provider stopped reporting; their values stay.")
    owned: int = Field(description="People only this provider knows: no admin edit or import names them.")
    filled: int = Field(description="People of another source with at least one field filled from this provider.")
    shadowed: int = Field(description="People whose provider value differs from what an admin edit or import holds.")
    departures_pending: int = Field(
        default=0, description="People this provider reports as having left who are still inside the grace period."
    )
    unmatched: int = Field(
        default=0, description="People this provider lists that could not be paired with one person and wait for an admin."
    )


class DirectorySyncProvider(BaseModel):
    provider: ProviderKey
    source: SyncSource
    label: str
    configured: bool = Field(description="Whether the provider's Group Source is set up so a read can run.")
    scope: Literal["ok", "missing", "unknown"] = Field(
        description="`missing` when the provider refused the read permission, `ok` after a good read, else `unknown`."
    )
    missing_scope: str | None = Field(default=None, description="The permission to grant, while `scope` is `missing`.")
    hint: str | None = None
    last_run_at: datetime | None = None
    last_success_at: datetime | None = None
    last_error: str | None = None
    last_error_at: datetime | None = None
    last_error_message: str | None = Field(
        default=None, description="The last error in the provider's own words, when it gave any."
    )
    last_sweep_at: datetime | None = Field(
        default=None, description="When a sweep of this provider last finished without an error."
    )
    cursor_age_seconds: int | None = Field(
        default=None,
        description="Age of the stored change cursor (Entra delta link, Okta last-updated mark); null before the first sweep.",
    )
    interval_minutes: int = Field(default=60, description="Minutes between sweeps of this provider.")
    counts: DirectorySyncCounts


class DirectorySyncStatus(BaseModel):
    providers: list[DirectorySyncProvider]


class DirectorySyncRunIn(BaseModel):
    provider: ProviderKey | None = Field(default=None, description="One provider, or every one when empty.")
    limit: int = Field(default=100, ge=1, le=500, description="How many people to read per provider at most.")
    email: str | None = Field(
        default=None,
        max_length=320,
        description="Re-read this one person now, even when they were read in the last fifteen minutes.",
    )


class DirectorySyncRunProvider(BaseModel):
    provider: str
    skipped: bool
    read: int
    updated: int
    unchanged: int
    gone: int
    failed: int
    not_eligible: int
    remaining: int = Field(description="People still due, not counting the blocked ones.")
    blocked: int = Field(
        default=0, description="People whose read failed on a missing permission; grant `missing_scope` first."
    )
    recently_read: int = Field(default=0, description="People skipped because they were read in the last 15 minutes.")
    missing_scope: str | None = None
    message: str | None = Field(default=None, description="The next step, in words.")


class DirectorySyncRunResult(BaseModel):
    providers: list[DirectorySyncRunProvider]
    timed_out: bool


def _error_hint(provider: str, code: str) -> str | None:
    if provider == "entra":
        from app.api.admin_group_sources_entra import _HINTS as ENTRA_HINTS

        return ENTRA_HINTS.get(code)
    if provider == "okta":
        from app.api.admin_group_sources import _HINTS as OKTA_HINTS

        return OKTA_HINTS.get(code)
    return None


def _cursor_age(raw: object) -> int | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        stamp = json.loads(raw).get("at")
        moment = datetime.fromisoformat(stamp) if stamp else None
    except (ValueError, AttributeError, TypeError):
        return None
    if moment is None:
        return None
    return max(int((datetime.now(UTC) - moment).total_seconds()), 0)


def _provider_status(provider: str, state: dict[str, Any] | None) -> DirectorySyncProvider:
    from app.auth.directory_sync.resync import provider_configured

    state = state or {}
    missing = state.get("missing_scope") or None
    last_error = state.get("last_error") or None
    last_success_at = state.get("last_success_at")
    if missing:
        scope: Literal["ok", "missing", "unknown"] = "missing"
        hint: str | None = _SCOPE_HINTS[provider]
    else:
        scope = "ok" if last_success_at else "unknown"
        hint = _error_hint(provider, last_error) if last_error else None
    counts = state.get("counts") or {}
    cursor_age = _cursor_age(state.get("sync_cursor"))
    return DirectorySyncProvider(
        provider=cast(ProviderKey, provider),
        source=cast(SyncSource, source_for(provider)),
        label=LABELS[provider],
        configured=provider_configured(provider),
        scope=scope,
        missing_scope=MISSING_SCOPE[provider] if missing else None,
        hint=hint,
        last_run_at=state.get("imported_at"),
        last_success_at=last_success_at,
        last_error=last_error,
        last_error_at=state.get("last_error_at"),
        last_error_message=state.get("last_error_detail") or None,
        last_sweep_at=state.get("last_sweep_at"),
        cursor_age_seconds=cursor_age,
        interval_minutes=source_settings(provider).interval_minutes,
        counts=DirectorySyncCounts(
            people=int(counts.get("people", 0)),
            stale=int(counts.get("stale", 0)),
            owned=int(counts.get("owned", 0)),
            filled=int(counts.get("filled", 0)),
            shadowed=int(counts.get("shadowed", 0)),
            departures_pending=int(counts.get("departures_pending", 0)),
            unmatched=int(counts.get("unmatched", 0)),
        ),
    )


@router.get("/sync", response_model=DirectorySyncStatus)
def directory_sync_status(
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory_sync),
) -> DirectorySyncStatus:
    """The state of directory sync per identity provider, always Microsoft Entra ID, Okta and Google Workspace in that order: whether its Group Source is configured, whether the read permission is granted (`scope`) and, when not, which one to grant (`missing_scope`, with a `hint`), when it last read (`last_run_at`, every attempt) and when a sweep last finished without an error (`last_sweep_at`, with `interval_minutes` between sweeps and the age of the change cursor in `cursor_age_seconds`), the last error code and the provider's own words for it (`last_error`, `last_error_message`), and the counts: people it reported, people it stopped reporting (stale, values kept), people only it knows (owned), people of an import or admin edit it filled an empty field of (filled), people whose provider value differs from what an admin edit or an import holds (shadowed), people it reports as having left who are still inside the grace period (`departures_pending`) and people it lists that could not be paired with one person (`unmatched`). Sync fills only what an admin edit or an import leaves empty. While the People section is off it answers `409 people_disabled`, and while `directory.sync.enabled` is off `409 directory_sync_off`."""
    state = directory_repo().sync_state()
    return DirectorySyncStatus(
        providers=[_provider_status(provider, state.get(source_for(provider))) for provider in PROVIDERS]
    )


@router.post("/sync/run", response_model=DirectorySyncRunResult)
def run_directory_sync(
    body: DirectorySyncRunIn | None = None,
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory_sync),
) -> DirectorySyncRunResult:
    """Sweep one identity provider (`provider`) or every configured one now, outside the schedule: every person it lists is read, new people are added, renames and departures are followed and people are paired by the provider's own id, then email, then alias. `limit` is accepted for older callers and no longer limits anything. Each provider answers how many people it read, updated, left unchanged, no longer finds (gone) and failed on (`failed` is 1 when the sweep ended on an error, and `message` carries the provider's words). A provider that is not configured is `skipped`, and its `message` says to connect its group source and where. A sweep that failed on a missing permission is `blocked`; `missing_scope` names the permission to grant. `timed_out` is true when the time ran out first. `email` re-reads that one person now (`404 directory_sync_person_unknown` for an email that no active account and no directory person has); `message` says the next step. A read never overwrites what an admin edit or an import holds; it fills only empty fields. While the People section is off it answers `409 people_disabled`, and while `directory.sync.enabled` is off `409 directory_sync_off`."""
    from app.auth.directory_sync.resync import PersonNotFound, run_now

    request = body or DirectorySyncRunIn()
    try:
        result = run_now(request.provider, request.limit, email=(request.email or "").strip() or None)
    except PersonNotFound as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "error": "directory_sync_person_unknown",
                "message": f"No active account has the email {str(exc)!r}.",
            },
        ) from exc
    providers = [DirectorySyncRunProvider(**row) for row in result["providers"]]
    log_safe(
        user_id=user.get("id"),
        action="directory.sync_run",
        resource=RESOURCE,
        params={
            "provider": request.provider or "all",
            "read": sum(p.read for p in providers),
            "updated": sum(p.updated for p in providers),
            "timed_out": bool(result["timed_out"]),
            "single_person": bool(request.email),
        },
    )
    return DirectorySyncRunResult(providers=providers, timed_out=bool(result["timed_out"]))
