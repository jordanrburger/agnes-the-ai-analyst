from __future__ import annotations

import logging

from src.directory.sync import (
    GRANT_PROVEN_CODES,
    LABELS,
    ListingError,
    Permission,
    group_permission,
    people_permission,
    source_for,
)

logger = logging.getLogger(__name__)


def google_identity() -> tuple[str | None, str | None]:
    from app.auth.group_sources import google_config

    key = google_config.service_account_key() if google_config.load().managed else None
    if key:
        return str(key["client_email"]), (str(key["client_id"]) if key.get("client_id") else None)
    return google_config.load().sa_email or None, None


def okta_group_mode() -> bool:
    from app.auth.group_sources import okta_config

    return okta_config.load().group_centric


def okta_reads_mirrored_groups() -> bool:
    from src.directory.sync import source_settings

    return okta_group_mode() and not source_settings("okta").base_url


def people_permission_for(provider: str, name: str | None = None, *, mirrored: bool | None = None) -> Permission:
    if provider == "google":
        service_account, client_id = google_identity()
        return people_permission(provider, name, service_account=service_account, client_id=client_id)
    reads_mirrored = okta_reads_mirrored_groups() if mirrored is None else mirrored
    return people_permission(provider, name, group_mode=provider == "okta" and reads_mirrored)


def group_permission_for(provider: str, code: str) -> Permission | None:
    if provider == "google":
        from app.auth.group_sources import google_config

        service_account, client_id = google_identity()
        return group_permission(
            provider,
            code,
            service_account=service_account,
            client_id=client_id,
            subject=google_config.load().subject or None,
        )
    return group_permission(provider, code, group_mode=provider == "okta" and okta_group_mode())


def _audit(action: str, provider: str, permission: str, replaces: str | None = None) -> None:
    from src.audit_helpers import log_safe

    params = {"provider": provider, "permission": permission}
    if replaces is not None:
        params["replaces"] = replaces
    log_safe(
        user_id=None,
        action=action,
        resource=f"directory:sync:{provider}",
        params=params,
        result="success",
        client_kind="system",
    )


def note_missing_permission(provider: str, permission: str | None, *, proves_previous: bool = False) -> None:
    try:
        from src.repositories import directory_repo

        changed, previous = directory_repo().set_missing_permission(source_for(provider), permission)
        if not changed:
            return
        proven = previous is not None and (permission is None or proves_previous)
        if proven and previous is not None:
            logger.info("%s granted the permission directory sync needs again: %s", LABELS[provider], previous)
            _audit("directory.permission_granted", provider, previous)
        if permission is not None:
            logger.warning("%s refused the permission directory sync needs: %s", LABELS[provider], permission)
            _audit("directory.permission_missing", provider, permission, None if proven else previous)
    except Exception:
        logger.debug("recording the %s permission failed", provider, exc_info=True)


def note_refusal(provider: str, error: ListingError) -> None:
    proven = error.code in GRANT_PROVEN_CODES[provider]
    if error.missing_scope:
        note_missing_permission(provider, error.missing_scope, proves_previous=proven)
    elif proven:
        note_missing_permission(provider, None)


def note_person_error(provider: str, code: str | None, detail: str | None = None, *, warn: bool = True) -> None:
    try:
        from src.repositories import directory_repo

        changed = directory_repo().record_person_error(source_for(provider), code=code, detail=detail)
        if changed and warn and code is not None:
            logger.warning("%s: reading one person failed: %s", LABELS[provider], code)
    except Exception:
        logger.debug("recording the %s person error failed", provider, exc_info=True)


def note_person_read_error(provider: str, error: ListingError) -> None:
    note_refusal(provider, error)
    note_person_error(provider, error.code, error.detail, warn=not error.missing_scope)


def note_person_read_ok(provider: str, *, proves_permission: bool = True) -> None:
    note_person_error(provider, None)
    if proves_permission:
        note_missing_permission(provider, None)
