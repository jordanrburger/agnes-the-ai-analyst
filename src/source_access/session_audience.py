from __future__ import annotations

import logging
from collections.abc import Sequence

from src.source_access.principal import PassthroughHuman
from src.source_access.refusals import SourceAccessRefusal
from src.source_access.session_origin import (
    _LEGACY_SLACK,
    AGENT_EXCHANGE_ORIGIN,
    ALLOWED_ORIGINS,
    LEGACY_SURFACE_ORIGINS,
)

logger = logging.getLogger(__name__)


REPOSITORY_FULL_ORIGINS: frozenset[str] = frozenset({"session", "user_pat", "schedule"})
REPOSITORY_ORIGINS: frozenset[str] = REPOSITORY_FULL_ORIGINS | {"slack_dm", "teams_dm"}
AGENT_TO_AGENT_ORIGINS: frozenset[str] = frozenset({"cos_thread", "cos_helper", AGENT_EXCHANGE_ORIGIN})
REPOSITORY_HINT = (
    "Your Personal Knowledge Repository is read only in a conversation that is yours alone, with no agent "
    "or with an agent you own (in a Slack direct message, private notes are left out). Ask in a conversation "
    "of your own."
)


SHARED_READ_HINT = (
    "Notes other people share with you are read only in a conversation that is yours alone, with no agent or "
    "with an agent you own. They are not read in a Slack direct message, a shared conversation or a channel. "
    "Ask in a conversation of your own."
)


def _legacy_allowed_surfaces() -> list[str]:
    return sorted(surface for surface, origin in LEGACY_SURFACE_ORIGINS.items() if origin in ALLOWED_ORIGINS)


def _audit_claimed(user_id: str, newly: list[str], reason: str | None) -> None:
    if not newly:
        return
    from src.audit_helpers import log_safe

    for private_id in newly:
        params = {"session_id": private_id}
        if reason:
            params["reason"] = reason
        log_safe(
            user_id=user_id,
            action="source_access.session_private",
            resource=f"chat_session:{private_id}",
            params=params,
        )


def _scrub_shadow_runs(session_ids: list[str]) -> None:
    from src.repositories import agent_run_shadows_repo

    agent_run_shadows_repo().scrub_private(session_ids)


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
    _audit_claimed(person.user_id, newly, None)
    _scrub_shadow_runs([session_id, *newly])


def repository_origins() -> list[str]:
    return sorted(REPOSITORY_ORIGINS - AGENT_TO_AGENT_ORIGINS)


def _repository_legacy_surfaces() -> list[str]:
    allowed = set(repository_origins())
    return sorted(surface for surface, origin in LEGACY_SURFACE_ORIGINS.items() if origin in allowed)


def claim_private_for_repository(session_id: str, user_id: str) -> None:
    from src.repositories import chat_session_repo

    newly = chat_session_repo().claim_private(
        session_id,
        user_id,
        allowed_origins=repository_origins(),
        legacy_surfaces=_repository_legacy_surfaces(),
        legacy_slack=_LEGACY_SLACK,
        refused_origins=sorted(AGENT_TO_AGENT_ORIGINS),
        mark_repository=True,
    )
    if newly is None:
        raise SourceAccessRefusal(
            "session_not_private",
            connection="knowledge_repository",
            hint=REPOSITORY_HINT,
            user_id=user_id,
            session_id=session_id,
        )
    _audit_claimed(user_id, newly, "knowledge_repository")
    _scrub_shadow_runs([session_id, *newly])


def may_read_repository(session_id: str, user_id: str) -> bool:
    from src.repositories import chat_session_repo

    return bool(
        chat_session_repo().may_claim_private(
            session_id,
            user_id,
            allowed_origins=repository_origins(),
            legacy_surfaces=_repository_legacy_surfaces(),
            legacy_slack=_LEGACY_SLACK,
            refused_origins=sorted(AGENT_TO_AGENT_ORIGINS),
        )
    )


def shared_read_origins() -> list[str]:
    return sorted(REPOSITORY_FULL_ORIGINS - AGENT_TO_AGENT_ORIGINS)


def _shared_read_legacy_surfaces() -> list[str]:
    allowed = set(shared_read_origins())
    return sorted(surface for surface, origin in LEGACY_SURFACE_ORIGINS.items() if origin in allowed)


def session_not_private_for_shared_read(session_id: str, user_id: str | None) -> SourceAccessRefusal:
    return SourceAccessRefusal(
        "session_not_private",
        connection="knowledge_repository_shared",
        hint=SHARED_READ_HINT,
        user_id=user_id,
        session_id=session_id,
    )


def claim_private_for_shared_read(session_id: str, user_id: str) -> None:
    from src.repositories import chat_session_repo

    newly = chat_session_repo().claim_private(
        session_id,
        user_id,
        allowed_origins=shared_read_origins(),
        legacy_surfaces=_shared_read_legacy_surfaces(),
        legacy_slack="",
        refused_origins=sorted(AGENT_TO_AGENT_ORIGINS),
        mark_repository=True,
    )
    if newly is None:
        raise session_not_private_for_shared_read(session_id, user_id)
    _audit_claimed(user_id, newly, "knowledge_repository_shared")
    _scrub_shadow_runs([session_id, *newly])


def may_read_shared(session_id: str, user_id: str) -> bool:
    from src.repositories import chat_session_repo

    return bool(
        chat_session_repo().may_claim_private(
            session_id,
            user_id,
            allowed_origins=shared_read_origins(),
            legacy_surfaces=_shared_read_legacy_surfaces(),
            legacy_slack="",
            refused_origins=sorted(AGENT_TO_AGENT_ORIGINS),
        )
    )


def repository_reads_private_notes(session_id: str) -> bool:
    from src.repositories import chat_session_repo
    from src.source_access.session_origin import effective_origin

    try:
        session = chat_session_repo().get_session(session_id)
    except Exception:  # noqa: BLE001
        logger.warning("session audience: session %s unreadable; reading normal notes only", session_id)
        return False
    return session is not None and effective_origin(session) in REPOSITORY_FULL_ORIGINS


def repository_touched(session_id: str | None) -> bool:
    if not session_id:
        return False
    from src.repositories import chat_session_repo, use_pg

    if not use_pg():
        return False
    try:
        session = chat_session_repo().get_session(session_id)
    except Exception:  # noqa: BLE001
        logger.warning("session audience: session %s unreadable; treating it as repository-touched", session_id)
        return True
    return session is not None and getattr(session, "knowledge_repository_touched_at", None) is not None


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


def _same_person(a: str | None, b: str | None) -> bool:
    return bool(a and b and a.strip().lower() == b.strip().lower())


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
    if session is None:
        return False
    from app.auth.scoring_identity import session_is_scoring
    from src.source_access.principal import is_view_as

    if session_is_scoring(session):
        return True
    chat_id = str(getattr(session, "id", "") or "")
    if chat_id:
        from src.sharepoint_access.manifest import unreadable_managed_sessions

        if unreadable_managed_sessions(user, [chat_id]):
            return True
    if not is_view_as(user):
        return False
    if getattr(session, "private_since", None) is not None:
        return True
    if not chat_id or not isinstance(user, dict):
        return False
    from app.auth.session_sensitivity import sensitivity_on, visibility

    return sensitivity_on() and visibility(user, "chat", chat_id, via="view_as").kind != "full"


def hidden_ids_under_view_as(sessions: Sequence[object], user: object) -> set[str]:
    from src.source_access.principal import is_view_as

    listed = [session for session in sessions if session is not None and getattr(session, "id", None)]
    if not listed:
        return set()
    from src.sharepoint_access.manifest import unreadable_managed_sessions

    hidden = unreadable_managed_sessions(user, (str(getattr(session, "id")) for session in listed))
    if not is_view_as(user):
        return hidden
    hidden.update(
        str(getattr(session, "id")) for session in listed if getattr(session, "private_since", None) is not None
    )
    rest = [session for session in listed if str(getattr(session, "id")) not in hidden]
    if rest and isinstance(user, dict):
        from app.auth.session_sensitivity import chats_hidden_from, sensitivity_on

        if sensitivity_on():
            hidden |= chats_hidden_from(user, rest)
    return hidden


def repository_touched_ids(session_ids: list[str]) -> set[str]:
    wanted = [sid for sid in dict.fromkeys(session_ids) if sid]
    if not wanted:
        return set()
    from src.repositories import chat_session_repo, use_pg

    if not use_pg():
        return set()
    try:
        return set(chat_session_repo().repository_touched_ids(wanted))
    except Exception:  # noqa: BLE001
        logger.warning("session audience: could not read which sessions read a Personal Knowledge Repository")
        return set(wanted)


def private_ids(session_ids: list[str]) -> set[str]:
    wanted = [sid for sid in dict.fromkeys(session_ids) if sid]
    if not wanted:
        return set()
    from src.repositories import chat_session_repo, use_pg

    if not use_pg():
        return set()
    try:
        return set(chat_session_repo().private_ids(wanted))
    except Exception:  # noqa: BLE001
        logger.warning("session audience: could not read which sessions are private")
        return set(wanted)


def withheld_from_admins_ids(session_ids: list[str]) -> set[str]:
    return repository_touched_ids(session_ids) | private_ids(session_ids)


def withheld_from_admins(session_id: str | None) -> bool:
    return repository_touched(session_id) or is_private(session_id)


def mark_repository_touched(session_ids: list[str]) -> None:
    wanted = [sid for sid in dict.fromkeys(session_ids) if sid]
    if not wanted:
        return
    from src.repositories import chat_session_repo, use_pg

    if use_pg():
        chat_session_repo().mark_repository_touched(wanted)
        _scrub_shadow_runs(wanted)
