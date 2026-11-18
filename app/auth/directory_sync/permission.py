from __future__ import annotations

import logging

from src.directory.sync import LABELS, ListingError, source_for

logger = logging.getLogger(__name__)


def note_missing_permission(provider: str, permission: str | None) -> None:
    try:
        from src.audit_helpers import log_safe
        from src.repositories import directory_repo

        changed, previous = directory_repo().set_missing_permission(source_for(provider), permission)
        if not changed:
            return
        resource = f"directory:sync:{provider}"
        if permission is not None:
            logger.warning("%s refused the permission directory sync needs: %s", LABELS[provider], permission)
            log_safe(
                user_id=None,
                action="directory.permission_missing",
                resource=resource,
                params={"provider": provider, "permission": permission},
                result="success",
                client_kind="system",
            )
        else:
            logger.info("%s granted the permission directory sync needs again", LABELS[provider])
            log_safe(
                user_id=None,
                action="directory.permission_granted",
                resource=resource,
                params={"provider": provider, "permission": previous},
                result="success",
                client_kind="system",
            )
    except Exception:
        logger.debug("recording the %s permission failed", provider, exc_info=True)


def note_person_error(provider: str, code: str | None, detail: str | None = None) -> None:
    try:
        from src.repositories import directory_repo

        changed = directory_repo().record_person_error(source_for(provider), code=code, detail=detail)
        if changed and code is not None:
            logger.warning("%s: reading one person failed: %s", LABELS[provider], code)
    except Exception:
        logger.debug("recording the %s person error failed", provider, exc_info=True)


def note_person_read_error(provider: str, error: ListingError) -> None:
    if error.missing_scope:
        note_missing_permission(provider, error.missing_scope)
    else:
        note_person_error(provider, error.code, error.detail)


def note_person_read_ok(provider: str, *, proves_permission: bool = True) -> None:
    note_person_error(provider, None)
    if proves_permission:
        note_missing_permission(provider, None)
