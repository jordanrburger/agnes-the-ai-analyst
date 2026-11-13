from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from src.knowledge_repository import lease, service, settings, storage
from src.knowledge_repository.reader import RepositoryReader

logger = logging.getLogger(__name__)

SWITCH = "scout_runtime"
SESSION_NOT_FOUND = "ticket_session_not_found"
CO_SESSION = "knowledge_repository_not_available_to_co_session"
NOT_OWN_AGENT = "knowledge_repository_not_your_agent"
PRIVATE_NOTES_EXCLUDED = "knowledge_repository_private_notes_excluded"


class SandboxRefusal(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class SandboxOwner:
    user_id: str
    session_id: str
    agent_id: str


def enabled() -> bool:
    from app.switches import switch_value

    return settings.feature_enabled() and bool(switch_value(SWITCH))


def resolve_owner(session: Any) -> SandboxOwner:
    from src.repositories import agents_repo, users_repo

    if session is None:
        raise SandboxRefusal(401, SESSION_NOT_FOUND)
    if getattr(session, "is_co_session", False):
        raise SandboxRefusal(403, CO_SESSION)
    agent_id = getattr(session, "agent_id", None)
    agent = agents_repo().get_by_id(agent_id) if agent_id else None
    if agent is None or agent.get("deleted_at") is not None:
        raise SandboxRefusal(403, NOT_OWN_AGENT)
    user = users_repo().get_by_email(getattr(session, "user_email", None) or "")
    if user is None or str(agent.get("owner_user_id")) != str(user["id"]):
        raise SandboxRefusal(403, NOT_OWN_AGENT)
    user_id = str(user["id"])
    from src.source_access.session_audience import repository_reads_private_notes
    from src.source_access.session_origin import effective_origin

    if not repository_reads_private_notes(str(session.id)):
        excluded = effective_origin(session) in ("slack_dm", "teams_dm")
        raise SandboxRefusal(403, PRIVATE_NOTES_EXCLUDED if excluded else "session_not_private")
    if service.own(user_id) is None or not storage.exists(user_id):
        raise SandboxRefusal(404, lease.REPOSITORY_NOT_FOUND)
    return SandboxOwner(user_id=user_id, session_id=str(session.id), agent_id=str(agent_id))


def offered(session: Any) -> bool:
    try:
        if not enabled():
            return False
        resolve_owner(session)
        return True
    except SandboxRefusal:
        return False
    except Exception:
        logger.warning("could not decide whether to offer the sandbox repository route", exc_info=True)
        return False


def _holders(session_id: str) -> tuple[str, str, frozenset[str]]:
    from src.repositories import agent_runs_repo

    session_ref = f"{lease.SERVER_HOLDER_PREFIX}{session_id}"
    run_id = agent_runs_repo().live_run_id_for_session(session_id)
    if run_id:
        run_ref = f"{lease.SERVER_HOLDER_PREFIX}{run_id}"
        return run_ref, f"Agnes run {run_id}", frozenset({run_ref, session_ref})
    return session_ref, "Agnes conversation", frozenset({session_ref})


def _own_holder(owner: SandboxOwner) -> tuple[str, str, str | None]:
    primary, label, mine = _holders(owner.session_id)
    current = lease.status(owner.user_id)
    held = current.get("holder_ref") if current.get("held") else None
    return primary, label, held if held in mine else None


def _held_ref(owner: SandboxOwner) -> str | None:
    return _own_holder(owner)[2]


def hold(owner: SandboxOwner) -> bool:
    primary, label, held = _own_holder(owner)
    if held is not None and held != primary and lease.move_server_hold(
        owner.user_id, from_ref=held, to_ref=primary, holder_label=label
    ):
        held = primary
    state = lease.hold_for_server(owner.user_id, holder_ref=held or primary, holder_label=label)
    if held is None:
        _audit(owner.user_id, "knowledge_repository.lease_acquired", {"generation": state["generation"]})
    return held is None


def push_refusal(owner: SandboxOwner) -> str | None:
    held = _held_ref(owner)
    if held is None:
        return lease.LEASE_LOST
    return lease.server_push_refusal(owner.user_id, held)


def release(owner: SandboxOwner) -> bool:
    held = _held_ref(owner)
    if held is None or not lease.release_for_server(owner.user_id, holder_ref=held):
        return False
    _audit(owner.user_id, "knowledge_repository.lease_released", {"reason": "released"})
    return True


def status(owner: SandboxOwner) -> dict[str, Any]:
    held = _held_ref(owner)
    state = lease.status(owner.user_id)
    return {
        "held_here": held is not None,
        "held": state["held"],
        "holder_kind": state["holder_kind"],
        "holder_label": state["holder_label"],
        "expires_at": state["expires_at"],
        "generation": state["generation"],
    }


def _owner_of_session(session_id: str) -> SandboxOwner | None:
    from src.repositories import chat_session_repo

    try:
        return resolve_owner(chat_session_repo().get_session(session_id))
    except SandboxRefusal:
        return None


def ends_on_crash(session_id: str) -> bool:
    try:
        if not enabled():
            return False
        owner = _owner_of_session(session_id)
        if owner is None:
            return False
        primary, _label, held = _own_holder(owner)
        return held is not None and primary.startswith(f"{lease.SERVER_HOLDER_PREFIX}run_")
    except Exception:
        logger.warning("could not read the repository lease of session %s after a crash", session_id, exc_info=True)
        return False


def release_after_crash(session_id: str) -> None:
    try:
        owner = _owner_of_session(session_id)
        if owner is not None and release(owner):
            logger.info("session %s: released its repository lease after a sandbox crash", session_id)
    except Exception:
        logger.warning("could not release the repository lease of session %s", session_id, exc_info=True)


def keep_alive(session_ids: list[str]) -> None:
    from src.repositories import knowledge_repository_leases_repo, use_pg

    if not use_pg() or not enabled():
        return
    keeper = RepositoryReader.lease_keeper()
    leases = knowledge_repository_leases_repo()
    leases.extend_server_held(sorted(set(session_ids)), datetime.now(UTC) + settings.lease_ttl(), reader=keeper)
    for user_id in leases.clear_ended_runs(reader=keeper):
        _audit(user_id, "knowledge_repository.lease_released", {"reason": "run_ended"})


def _audit(user_id: str, action: str, params: dict[str, Any]) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        user_id=user_id,
        action=action,
        resource=f"knowledge_repository:{user_id}",
        params={**params, "holder_kind": "agnes"},
        result="success",
        client_kind="broker",
    )
