from __future__ import annotations

from dataclasses import dataclass

from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal
from src.source_access.refusals import SourceAccessRefusal

_DATA_APP_SCOPE_PREFIX = "data-app"


@dataclass(frozen=True)
class PassthroughHuman:
    user_id: str
    email: str


def _refuse(user_id: object) -> SourceAccessRefusal:
    return SourceAccessRefusal(
        "principal_unresolvable", user_id=user_id if isinstance(user_id, str) and user_id else None
    )


def _human(user_id: object, email: object) -> PassthroughHuman:
    if isinstance(user_id, str) and user_id and isinstance(email, str) and email:
        return PassthroughHuman(user_id=user_id, email=email)
    raise _refuse(user_id)


_NON_INTERACTIVE_TOKEN_TYPES = frozenset({"agent_pat", "keboola_token"})


def _is_service_credential(user: dict) -> bool:
    if user.get("pat_kind") == "agent_pat" or user.get("token_type") in _NON_INTERACTIVE_TOKEN_TYPES:
        return True
    scope = user.get("pat_scope") or ""
    return isinstance(scope, str) and scope.startswith(_DATA_APP_SCOPE_PREFIX)


def _users_row(user_id: str) -> dict | None:
    from src.repositories import users_repo

    return users_repo().get_by_id(user_id)


def _is_person_id(user_id: object) -> bool:
    from src.service_accounts import is_person

    if not isinstance(user_id, str) or not user_id:
        return False
    row = _users_row(user_id)
    return row is not None and is_person(row)


def _is_person(user: dict) -> bool:
    from src.service_accounts import is_person

    if user.get("kind"):
        return is_person(user)
    return _is_person_id(user.get("id"))


def _acting_person(user_id: object, email: object) -> PassthroughHuman:
    if not _is_person_id(user_id):
        raise _refuse(user_id)
    return _human(user_id, email)


def resolve_passthrough_human(user) -> PassthroughHuman:
    if isinstance(user, AgentPrincipal):
        if not user.caller_user_id:
            raise _refuse(None)
        return _acting_person(user.caller_user_id, user.caller_email)
    if isinstance(user, DataAppViewerPrincipal):
        if user.chat_session_id:
            from src.source_access.session_origin import assert_session_id_reads_as_person

            assert_session_id_reads_as_person(user.chat_session_id, user)
        return _acting_person(user.viewer_user_id, user.viewer_email)
    if isinstance(user, dict):
        from app.auth.view_as import active_ticket

        ticket = active_ticket()
        if ticket is not None:
            raise _refuse(ticket.viewer_user_id)
        if _is_service_credential(user) or not _is_person(user):
            raise _refuse(user.get("id"))
        return _human(user.get("id"), user.get("email"))
    raise _refuse(None)
