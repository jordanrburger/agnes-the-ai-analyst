from __future__ import annotations

from dataclasses import dataclass

from app.auth.human_caller import resolve_human_caller
from app.auth.scoring_identity import SCORING_VIA
from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal
from src.source_access.refusals import SourceAccessRefusal

_DATA_APP_SCOPE_PREFIX = "data-app"
READ_ACTOR_KEY = "_passthrough_read_actor"
VIEW_AS_HINT = (
    "You are viewing Agnes as another person. Reads under their own source identity are not available "
    "in view-as; exit view-as and read as yourself, or ask them."
)


@dataclass(frozen=True)
class PassthroughHuman:
    user_id: str
    email: str


def _refuse(user_id: object, hint: str | None = None) -> SourceAccessRefusal:
    return SourceAccessRefusal(
        "principal_unresolvable", hint=hint, user_id=user_id if isinstance(user_id, str) and user_id else None
    )


@dataclass(frozen=True)
class ReadActor:
    actor_user_id: str | None
    subject_user_id: str | None
    via: str


def with_read_actor(user: dict, *, actor_user_id: str | None, via: str) -> dict:
    marked = dict(user)
    marked[READ_ACTOR_KEY] = {"actor_user_id": actor_user_id, "subject_user_id": user.get("id"), "via": via}
    return marked


def read_actor(user: object) -> ReadActor | None:
    if not isinstance(user, dict):
        return None
    carried = user.get(READ_ACTOR_KEY)
    if not isinstance(carried, dict):
        return None
    return ReadActor(
        actor_user_id=carried.get("actor_user_id"),
        subject_user_id=carried.get("subject_user_id"),
        via=str(carried.get("via") or ""),
    )


def is_view_as(user: object) -> bool:
    actor = read_actor(user)
    if actor is not None and (
        actor.via == SCORING_VIA or not actor.actor_user_id or actor.actor_user_id != actor.subject_user_id
    ):
        return True
    from app.auth.view_as import active_ticket

    return active_ticket() is not None


def refuse_view_as(user: object) -> SourceAccessRefusal:
    actor = read_actor(user)
    if actor is not None and actor.via == SCORING_VIA:
        from src.source_access.session_origin import BRAIN_SCORE_HINT

        return _refuse(actor.actor_user_id, BRAIN_SCORE_HINT)
    return _refuse(actor.actor_user_id if actor is not None else None, VIEW_AS_HINT)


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
    caller = resolve_human_caller(user)
    if isinstance(user, AgentPrincipal):
        if caller is None:
            raise _refuse(None)
        return _acting_person(caller.user_id, caller.email)
    if isinstance(user, DataAppViewerPrincipal):
        if user.chat_session_id:
            from src.source_access.session_origin import assert_session_id_reads_as_person

            assert_session_id_reads_as_person(user.chat_session_id, user)
        return _acting_person(user.viewer_user_id, user.viewer_email)
    if isinstance(user, dict):
        from app.auth.view_as import active_ticket

        ticket = active_ticket()
        if ticket is not None:
            raise _refuse(ticket.viewer_user_id, VIEW_AS_HINT)
        if is_view_as(user):
            raise refuse_view_as(user)
        if _is_service_credential(user) or not _is_person(user):
            raise _refuse(user.get("id"))
        if caller is None:
            raise _refuse(user.get("id"))
        return _human(caller.user_id, caller.email)
    raise _refuse(None)
