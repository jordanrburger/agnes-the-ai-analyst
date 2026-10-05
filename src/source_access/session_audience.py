from __future__ import annotations

import logging

from src.source_access.principal import PassthroughHuman
from src.source_access.refusals import SourceAccessRefusal
from src.source_access.session_origin import (
    _LEGACY_SLACK,
    ALLOWED_ORIGINS,
    LEGACY_SURFACE_ORIGINS,
    REFUSED_ORIGINS,
)

logger = logging.getLogger(__name__)

SHARED_ORIGIN = "shared"


def _legacy_allowed_surfaces() -> list[str]:
    return sorted(surface for surface, origin in LEGACY_SURFACE_ORIGINS.items() if origin in ALLOWED_ORIGINS)


def claim_private(session_id: str | None, person: PassthroughHuman) -> None:
    if not session_id:
        return
    from src.repositories import chat_session_repo

    newly = chat_session_repo().claim_private(
        session_id,
        person.user_id,
        allowed_origins=sorted(ALLOWED_ORIGINS),
        legacy_surfaces=_legacy_allowed_surfaces(),
        legacy_slack=_LEGACY_SLACK,
    )
    if newly is None:
        raise SourceAccessRefusal("session_not_private", user_id=person.user_id, session_id=session_id)
    if newly:
        from src.audit_helpers import log_safe

        for private_id in newly:
            log_safe(
                user_id=person.user_id,
                action="source_access.session_private",
                resource=f"chat_session:{private_id}",
                params={"session_id": private_id},
            )


def is_private(session_id: str | None) -> bool:
    if not session_id:
        return False
    from src.repositories import chat_session_repo, use_pg

    if not use_pg():
        return False
    try:
        session = chat_session_repo().get_session(session_id)
    except Exception:  # noqa: BLE001
        logger.warning("session audience: session %s unreadable; treating it as private", session_id)
        return True
    return session is not None and getattr(session, "private_since", None) is not None


def session_private_refusal(user_id: str | None = None, session_id: str | None = None) -> SourceAccessRefusal:
    return SourceAccessRefusal("session_private", user_id=user_id, session_id=session_id)


def refuse_if_private(session_id: str, user_id: str | None = None) -> None:
    if is_private(session_id):
        raise session_private_refusal(user_id, session_id)


def mark_shared(session_id: str, user_id: str | None = None) -> None:
    from src.repositories import chat_session_repo

    if not chat_session_repo().mark_shared(session_id, SHARED_ORIGIN, keep=tuple(sorted(REFUSED_ORIGINS))):
        raise session_private_refusal(user_id, session_id)


def _same_person(a: str | None, b: str | None) -> bool:
    return bool(a) and bool(b) and a.strip().lower() == b.strip().lower()


def delegation_child_private(
    parent_id: str, *, caller_user_id: str, caller_email: str, target_owner_id: str | None
) -> bool:
    from src.repositories import chat_session_repo

    parent = chat_session_repo().get_session(parent_id)
    if parent is None or getattr(parent, "private_since", None) is None:
        return False
    if target_owner_id != caller_user_id or not _same_person(parent.user_email, caller_email):
        raise session_private_refusal(caller_user_id, parent_id)
    return True


def delegated_answer_may_return(parent_id: str, child_id: str) -> bool:
    from src.repositories import chat_session_repo

    repo = chat_session_repo()
    child = repo.get_session(child_id)
    if child is None or getattr(child, "private_since", None) is None:
        return True
    parent = repo.get_session(parent_id)
    return (
        parent is not None
        and getattr(parent, "private_since", None) is not None
        and _same_person(parent.user_email, child.user_email)
    )


def hidden_under_view_as(session: object, user: object) -> bool:
    if session is None or getattr(session, "private_since", None) is None:
        return False
    from src.source_access.principal import is_view_as

    return is_view_as(user)
