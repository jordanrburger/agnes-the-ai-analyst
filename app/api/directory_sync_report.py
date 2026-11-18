from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.directory.sync import (
    GROUP_PERMISSION_CODES,
    GROUP_PERMISSIONS,
    LABELS,
    SIGNING_NOT_GRANTED,
    Permission,
    directory_sync_enabled,
    not_configured_message,
    people_permission,
    signing_permission,
    source_for,
)

SyncState = Literal["ok", "partial", "missing_permission", "error", "off", "not_configured"]

SYNCING = "Syncing."
SIGNING_REFUSED = "Google Cloud refused to let the service account sign its own tokens. {}."
SYNC_REPORT_DESCRIPTION = (
    "Groups and people read from this provider, each in words: what works, what does not and, "
    "for a missing permission, which one to grant and where."
)
GOOGLE_NO_ANSWER = "Google answered with no groups, or the refresh could not be saved; people keep the groups they had"
_GROUP_ONLY_CODES = frozenset(
    {
        "too_many_groups",
        "group_forbidden",
        "group_listing_forbidden",
        "no_groups_found",
        "bad_prefix",
        "group_not_found",
        "too_many_members",
        "admin_group_not_read",
        "admin_group_skipped",
    }
)
_PEOPLE_REFUSALS = {
    "entra": {"permission_missing": "Microsoft Graph refused the read of people."},
    "google": {
        "delegation_denied": "Google refused to let the service account read people as the admin address.",
        "permission_missing": "The admin address may not read people; use a Workspace admin and check that the "
        "Admin SDK API is enabled for the project.",
        "forbidden": "Google refused the read of people; use a Workspace admin and check that the Admin SDK API "
        "is enabled for the project.",
    },
}


class SyncPart(BaseModel):
    state: SyncState = Field(
        description="`ok` when it works, `partial` when only part is read, `missing_permission` when the provider "
        "refused a permission, `error` when the last read failed, `off` when it is switched off, `not_configured` "
        "when it is not set up."
    )
    summary: str = Field(description="What works and what does not, in words.")
    missing_permission: str | None = Field(default=None, description="The permission to grant, when one is missing.")
    where_to_grant: str | None = Field(default=None, description="Where in the provider to grant the permission.")
    without_it: str | None = Field(default=None, description="What does not work until the permission is granted.")
    provider_message: str | None = Field(
        default=None, description="The provider's own words for the last failure, when it gave any."
    )


class SyncReport(BaseModel):
    groups: SyncPart = Field(description="How group memberships are read from the provider.")
    people: SyncPart = Field(description="How people's directory profiles are read from the provider.")


def _sentence(text: str) -> str:
    return text.rstrip().rstrip(".")


def _hint(provider: str, code: str) -> str | None:
    if provider == "entra":
        from app.api.admin_group_sources_entra import _HINTS as ENTRA_HINTS

        return ENTRA_HINTS.get(code)
    if provider == "okta":
        from app.api.admin_group_sources import _HINTS as OKTA_HINTS

        return OKTA_HINTS.get(code)
    from app.api.admin_group_sources_google import _HINTS as GOOGLE_HINTS

    return GOOGLE_HINTS.get(code)


def _google_identity() -> tuple[str | None, str | None]:
    from app.auth.group_sources import google_config

    key = google_config.service_account_key()
    if key:
        return str(key["client_email"]), (str(key["client_id"]) if key.get("client_id") else None)
    return google_config.load().sa_email or None, None


def blocking_permission(provider: str, code: str | None = None) -> Permission:
    if provider != "google":
        return people_permission(provider)
    service_account, client_id = _google_identity()
    if code == SIGNING_NOT_GRANTED:
        return signing_permission(service_account)
    return people_permission(provider, service_account=service_account, client_id=client_id)


def _people_hint(provider: str, code: str) -> str | None:
    refusal = _PEOPLE_REFUSALS.get(provider, {}).get(code)
    if refusal:
        permission = blocking_permission(provider)
        return f"{refusal} Grant {permission.name}: {permission.where_to_grant}."
    if code in _GROUP_ONLY_CODES:
        return None
    return _hint(provider, code)


def _missing(state: SyncState, summary: str, permission: Permission, message: str | None = None) -> SyncPart:
    return SyncPart(
        state=state,
        summary=summary,
        missing_permission=permission.name,
        where_to_grant=permission.where_to_grant,
        without_it=permission.without_it,
        provider_message=message,
    )


def _signing(provider: str, message: str | None = None) -> SyncPart:
    permission = blocking_permission(provider, SIGNING_NOT_GRANTED)
    return _missing("missing_permission", SIGNING_REFUSED.format(permission.without_it), permission, message)


def _later(moment: datetime | None, than: datetime | None) -> bool:
    return moment is None or than is None or moment > than


def _okta_group_mode() -> bool:
    from app.auth.group_sources import okta_config

    return okta_config.load().group_centric


def _delegated_entra_groups() -> bool:
    from app.switches import switch_value

    return bool(switch_value("microsoft_group_sync")) or bool(switch_value("sso_group_sync"))


def people_part(provider: str, header: dict[str, Any] | None) -> SyncPart:
    from app.auth.directory_sync.resync import provider_configured

    label = LABELS[provider]
    if not directory_sync_enabled():
        return SyncPart(state="off", summary=f"Directory sync is off, so nothing about people is read from {label}.")
    if not provider_configured(provider):
        if provider == "entra" and _delegated_entra_groups():
            return SyncPart(
                state="not_configured",
                summary="Not configured: add the Entra Group Source app credentials with User.Read.All.",
            )
        return SyncPart(state="not_configured", summary=not_configured_message(provider))
    header = header or {}
    last_error = header.get("last_error") or None
    pass_failed = bool(last_error) and _later(header.get("last_error_at"), header.get("last_sweep_at"))
    pass_message = header.get("last_error_detail") or None
    person_error = header.get("person_error") or None
    person_message = header.get("person_error_detail") or None
    if header.get("missing_scope"):
        permission = blocking_permission(provider)
        if provider == "okta" and _okta_group_mode():
            return _missing(
                "partial",
                "Okta refused the read of every user, so only people in the mirrored groups are read.",
                permission,
                pass_message,
            )
        return _missing(
            "missing_permission",
            f"{label} refused the read. Groups and imports keep working. {permission.without_it}.",
            permission,
            pass_message,
        )
    if pass_failed and last_error == SIGNING_NOT_GRANTED:
        return _signing(provider, pass_message)
    if person_error == SIGNING_NOT_GRANTED:
        return _signing(provider, person_message)
    if pass_failed and last_error:
        failed = _sentence(_people_hint(provider, last_error) or last_error)
        return SyncPart(
            state="error", summary=f"The last company-wide read failed: {failed}.", provider_message=pass_message
        )
    if person_error:
        failed = _sentence(_people_hint(provider, person_error) or person_error)
        return SyncPart(
            state="error",
            summary=f"The last profile read with a group refresh failed: {failed}.",
            provider_message=person_message,
        )
    return SyncPart(state="ok", summary=SYNCING)


def _group_settings(provider: str) -> tuple[bool, bool]:
    if provider == "okta":
        from app.auth.group_sources import okta_config

        okta_cfg = okta_config.load()
        return okta_cfg.complete and bool(okta_config.signing_key_pem()), okta_cfg.enabled
    if provider == "entra":
        from app.auth.group_sources import entra_config

        entra_cfg = entra_config.load()
        return entra_cfg.complete and entra_config.client_secret_present(), entra_cfg.enabled
    from app.auth.group_sources import google_config

    google_cfg = google_config.load()
    return google_config.switch_on() and bool(google_cfg.subject), google_cfg.enabled


def _group_stats(provider: str) -> dict[str, Any]:
    if provider == "google":
        from src.repositories import google_group_sync_state_repo

        return google_group_sync_state_repo().stats()
    from app.auth.group_sources import entra, okta
    from src.repositories import group_sync_state_repo

    return group_sync_state_repo().stats(okta.SOURCE if provider == "okta" else entra.SOURCE)


def groups_part(provider: str) -> SyncPart:
    label = LABELS[provider]
    complete, enabled = _group_settings(provider)
    if not complete:
        return SyncPart(state="not_configured", summary="Not set up.")
    if not enabled:
        return SyncPart(state="off", summary="Switched off.")
    stats = _group_stats(provider)
    failed_at = stats.get("last_failure_at")
    if failed_at is None or not _later(failed_at, stats.get("last_success_at")):
        return SyncPart(state="ok", summary=SYNCING)
    code = str(stats.get("last_failure_outcome") or "").removeprefix("unavailable:")
    if code == SIGNING_NOT_GRANTED:
        return _signing(provider)
    if code in GROUP_PERMISSION_CODES.get(provider, frozenset()):
        permission = GROUP_PERMISSIONS["okta_groups" if provider == "okta" and _okta_group_mode() else provider]
        return _missing("missing_permission", f"{label} refused the group read. {permission.without_it}.", permission)
    words = GOOGLE_NO_ANSWER if provider == "google" and code == "soft_failed" else _hint(provider, code)
    failed = _sentence(words or code)
    return SyncPart(state="error", summary=f"The last group refresh failed: {failed}.")


def sync_report(provider: str, header: dict[str, Any] | None) -> SyncReport:
    return SyncReport(groups=groups_part(provider), people=people_part(provider, header))


def load_sync_report(provider: str) -> SyncReport:
    header: dict[str, Any] | None = None
    if directory_sync_enabled():
        from src.repositories import RequiresPostgresBackend, directory_repo

        try:
            header = directory_repo().sync_header(source_for(provider))
        except RequiresPostgresBackend:
            header = None
    return sync_report(provider, header)
