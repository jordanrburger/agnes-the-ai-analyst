from __future__ import annotations

import dataclasses
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.auth.directory_sync.permission import (
    group_permission_for,
    okta_group_mode,
    okta_reads_mirrored_groups,
    people_permission_for,
)
from app.instance_config import with_brand
from src.directory.sync import (
    LABELS,
    SHORT_LABELS,
    SIGNING_NOT_GRANTED,
    SIGNING_PERMISSION,
    TRANSIENT_CODES,
    Permission,
    directory_sync_enabled,
    listing_error,
    not_configured_message,
    shares_group_token,
    source_for,
)

SyncState = Literal["ok", "partial", "missing_permission", "error", "off", "not_configured"]

SYNCING = "Syncing."
SIGNING_REFUSED = "Google Cloud refused to let the service account sign its own tokens. {}."
SYNC_REPORT_DESCRIPTION = (
    "Groups and people read from this provider, each in words: what works, what does not and, "
    "for a missing permission, which one to grant and where. `people` is null while the People section is off."
)
ENTRA_SIGN_IN_GROUPS = (
    "Read at sign-in: each person's Entra groups are refreshed when they sign in with Microsoft. "
    "The Entra Group Source is not used."
)
PASS_FAILED = "The last company-wide read failed."
PERSON_FAILED = "The last profile read with a group refresh failed."
WRITE_FAILED = (
    "A profile read with a group refresh could not be saved to the directory. The server log has the details."
)
UNKNOWN_REASON = "{brand} has no words for this failure yet; the server log has the details"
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
_PEOPLE_HINTS = {
    "error": "{brand} hit an unexpected error while reading people; the server log has the details",
    "read_failed": "{brand} hit an unexpected error while reading the profile; the server log has the details",
    "bad_base_url": "The custom address for this provider is not an https:// address without credentials. "
    "Fix it under directory.sources, or remove it",
    "empty_listing": "The provider listed nobody, so the stored people were kept",
    "too_many_pages": "The provider returned more pages than one pass reads",
    "keyless_custom_address": "A custom address for Google needs a stored service-account key: without one, {brand} "
    "would send a Google access token to that address. Store the key, or remove the custom address",
}
_GOOGLE_PEOPLE_HINTS = {
    "forbidden": "Google refused the read of people although the token was issued, so the scope is granted. "
    "The admin address needs a Workspace admin role that may read users, and the Admin SDK API must be enabled "
    "for the project",
    "unauthorized": "Google rejected the access token {brand} sent. Check the service account, its key and the "
    "server clock",
    "page_token_expired": "Google let the page token expire twice in a row; the next pass starts over",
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
    people: SyncPart | None = Field(
        default=None,
        description="How people's directory profiles are read from the provider; null while the People section is off.",
    )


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


def _people_words(provider: str, code: str) -> str:
    words = _PEOPLE_HINTS.get(code) or (_GOOGLE_PEOPLE_HINTS.get(code) if provider == "google" else None)
    if words is None and code not in _GROUP_ONLY_CODES:
        words = _hint(provider, code)
    return _sentence(with_brand(words or UNKNOWN_REASON))


def _missing(state: SyncState, summary: str, permission: Permission, message: str | None = None) -> SyncPart:
    return SyncPart(
        state=state,
        summary=summary,
        missing_permission=permission.name,
        where_to_grant=permission.where_to_grant,
        without_it=permission.without_it,
        provider_message=message,
    )


def _signing(permission: Permission, message: str | None = None) -> SyncPart:
    return _missing("missing_permission", SIGNING_REFUSED.format(permission.without_it), permission, message)


def _later(moment: datetime | None, than: datetime | None) -> bool:
    return moment is None or than is None or moment > than


def _delegated_entra_groups() -> bool:
    from app.switches import switch_value

    return bool(switch_value("microsoft_group_sync")) or bool(switch_value("sso_group_sync"))


def _failed(provider: str, opening: str, code: str, message: str | None) -> SyncPart:
    own = code in _PEOPLE_HINTS
    return SyncPart(
        state="error",
        summary=f"{opening} {_people_words(provider, code)}.",
        provider_message=None if own else message,
    )


def _hard_failure(provider: str, code: str) -> bool:
    return code not in TRANSIENT_CODES and listing_error(provider, code).missing_scope is None


def _refusal_words(provider: str, stored: str, *said: tuple[str | None, str | None]) -> str | None:
    for code, message in said:
        if code and listing_error(provider, code).missing_scope == stored:
            return message
    return None


def _refused(provider: str, stored: str, groups: SyncPart, message: str | None, *, nobody_read: bool) -> SyncPart:
    label = LABELS[provider]
    group_mode = provider == "okta" and okta_group_mode()
    mirrored = group_mode and okta_reads_mirrored_groups() and not nobody_read
    permission = people_permission_for(provider, stored, mirrored=mirrored)
    if stored == SIGNING_PERMISSION:
        return _signing(permission, message)
    short = SHORT_LABELS[provider]
    if group_mode:
        works = (
            "Groups and imports keep working." if groups.state == "ok" and not nobody_read else "Imports keep working."
        )
        if mirrored:
            read = "so only people in the mirrored groups are read"
            return _missing("partial", f"Okta refused the read of every user, {read}. {works}", permission, message)
        return _missing(
            "missing_permission",
            f"Okta refused the read of every user, so nobody is read from Okta. {works} {permission.without_it}.",
            permission,
            message,
        )
    groups_refused = groups.state == "missing_permission" and stored in (groups.missing_permission or "")
    if shares_group_token(provider, stored) or groups_refused:
        permission = dataclasses.replace(
            permission,
            without_it=f"{permission.without_it}; group memberships from {short} are not refreshed either",
        )
        works = (
            f"Group sync needs the same permission, so group memberships from {short} stop refreshing too. "
            "Imports keep working."
        )
    elif groups.state == "ok":
        works = "Groups and imports keep working."
    else:
        works = "Imports keep working."
    return _missing(
        "missing_permission", f"{label} refused the read. {works} {permission.without_it}.", permission, message
    )


def people_part(provider: str, header: dict[str, Any] | None, groups: SyncPart | None = None) -> SyncPart:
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
    stored = header.get("missing_scope") or None
    if pass_failed and last_error and _hard_failure(provider, last_error):
        return _failed(provider, PASS_FAILED, last_error, pass_message)
    if stored:
        failed_code = last_error if pass_failed else None
        message = _refusal_words(provider, stored, (failed_code, pass_message), (person_error, person_message))
        nobody_read = bool(failed_code) and listing_error(provider, str(failed_code)).missing_scope == stored
        return _refused(provider, stored, groups or groups_part(provider), message, nobody_read=nobody_read)
    if pass_failed and last_error:
        return _failed(provider, PASS_FAILED, last_error, pass_message)
    if person_error == "write_failed":
        return SyncPart(state="error", summary=WRITE_FAILED)
    if person_error:
        return _failed(provider, PERSON_FAILED, person_error, person_message)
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
    return bool(google_cfg.subject) or (google_cfg.enabled and not google_cfg.managed), google_cfg.enabled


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
    if not (complete and enabled) and provider == "entra" and _delegated_entra_groups():
        return SyncPart(state="ok", summary=ENTRA_SIGN_IN_GROUPS)
    if not complete:
        return SyncPart(state="not_configured", summary="Not set up.")
    if not enabled:
        return SyncPart(state="off", summary="Switched off.")
    stats = _group_stats(provider)
    failed_at = stats.get("last_failure_at")
    if failed_at is None or not _later(failed_at, stats.get("last_success_at")):
        return SyncPart(state="ok", summary=SYNCING)
    code = str(stats.get("last_failure_outcome") or "").removeprefix("unavailable:")
    permission = group_permission_for(provider, code)
    if permission is not None and code == SIGNING_NOT_GRANTED:
        return _signing(permission)
    if permission is not None:
        return _missing("missing_permission", f"{label} refused the group read. {permission.without_it}.", permission)
    return SyncPart(
        state="error",
        summary=f"The last group refresh failed. {_sentence(with_brand(_hint(provider, code) or UNKNOWN_REASON))}.",
    )


def sync_report(provider: str, header: dict[str, Any] | None, *, people: bool = True) -> SyncReport:
    groups = groups_part(provider)
    return SyncReport(groups=groups, people=people_part(provider, header, groups) if people else None)


def load_sync_report(provider: str) -> SyncReport:
    from src.people.switch import people_enabled

    if not people_enabled():
        return sync_report(provider, None, people=False)
    header: dict[str, Any] | None = None
    if directory_sync_enabled():
        from src.repositories import RequiresPostgresBackend, directory_repo

        try:
            header = directory_repo().sync_header(source_for(provider))
        except RequiresPostgresBackend:
            header = None
    return sync_report(provider, header)
