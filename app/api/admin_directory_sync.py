from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth.access import require_admin
from src.audit_helpers import log_safe
from src.directory.sync import (
    LABELS,
    MISSING_SCOPE,
    PROVIDERS,
    SYNC_LATER_MESSAGE,
    directory_sync_enabled,
    source_for,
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
                "error": "directory_sync_unavailable",
                "message": SYNC_LATER_MESSAGE,
            },
        )


class DirectorySyncCounts(BaseModel):
    people: int = Field(description="People this provider reported on its last read of them.")
    stale: int = Field(description="People this provider stopped reporting; their values stay.")
    owned: int = Field(description="People only this provider knows: no admin edit or import names them.")
    filled: int = Field(description="People of another source with at least one field filled from this provider.")
    shadowed: int = Field(description="People whose provider value differs from what an admin edit or import holds.")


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
        counts=DirectorySyncCounts(
            people=int(counts.get("people", 0)),
            stale=int(counts.get("stale", 0)),
            owned=int(counts.get("owned", 0)),
            filled=int(counts.get("filled", 0)),
            shadowed=int(counts.get("shadowed", 0)),
        ),
    )


@router.get("/sync", response_model=DirectorySyncStatus)
def directory_sync_status(
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory_sync),
) -> DirectorySyncStatus:
    """The state of directory sync per identity provider, always Microsoft Entra ID, Okta and Google Workspace in that order: whether its Group Source is configured, whether the read permission is granted (`scope`) and, when not, which one to grant (`missing_scope`, with a `hint`), when it last read (`last_run_at`, every attempt) and last read successfully (`last_success_at`), the last error code, and the counts: people it reported, people it stopped reporting (stale, values kept), people only it knows (owned), people of an import or admin edit it filled an empty field of (filled), and people whose provider value differs from what an admin edit or an import holds (shadowed). Sync fills only what an admin edit or an import leaves empty. While the People section is off it answers `409 people_disabled`, and until reading from an identity provider is released `409 directory_sync_unavailable`, whatever the instance configures."""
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
    """Read signed-in people's name, manager, title and unit from one identity provider (`provider`) or from every configured one now, at most `limit` people per provider (1 to 500, default 100) within about 45 seconds, only people who are due: never read, last read more than fifteen minutes ago, or whose last read failed. Each provider answers how many people it read, updated, left unchanged, no longer finds (gone), failed on and would not sync (not eligible), and `remaining`, how many are still due (not counting the blocked); run it again to continue. `timed_out` is true when the time ran out first. A provider that is not configured is `skipped`, and its `message` says to connect its group source and where. A person whose read failed on a missing permission is `blocked`, not `remaining`; `missing_scope` names the permission to grant. `recently_read` counts people skipped because they were read in the last fifteen minutes. `email` re-reads that one person now whatever their last read (`404 directory_sync_person_unknown` for an email no active account has); `message` says the next step. A read never overwrites what an admin edit or an import holds; it fills only empty fields. While the People section is off it answers `409 people_disabled`, and until reading from an identity provider is released `409 directory_sync_unavailable`, whatever the instance configures."""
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
