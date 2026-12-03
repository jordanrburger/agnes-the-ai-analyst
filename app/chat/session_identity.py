"""Whose authority does a session's DELIVERED CONTENT resolve against?

Not "who may call this endpoint" — the auth layer answers that. This answers
the narrower question every content-delivery seam has to ask before it writes
text into a sandbox: *for which identity* is this marketplace tree, this set of
corporate-memory rules, this catalog listing?

Two answers, and the difference between them is the whole point:

- a plain solo conversation → the session user themselves;
- a co-drive session → a ``SessionPrincipal`` carrying the live participants'
  grant INTERSECTION, because the stored owner's full stack must not ship
  into a guest-driven turn;
- an agent session that is not explicitly passthrough (or whose session user
  is not the agent's owner — a Slack channel binding, where the mentioner
  drives someone else's agent) → an ``AgentPrincipal`` carrying the agent's
  resolved authority.

That last case is the one that keeps being re-learned. A scoped agent's tool
seams enforce the narrower authority at call time, so it is tempting to treat
the static text a session STARTS with as harmless and ship the caller's whole
stack. It is not harmless: the text is the content, and an agent scoped to one
memory domain that begins its turn holding every rule its caller can reach has
been handed exactly what its scope was declared to withhold. The marketplace
overlay learned this first; corporate memory (#2293) is the same lesson one
directory over, and sharing this resolver is what stops a third surface from
learning it a third time.

**Fail-closed.** Any resolution failure — a deleted agent row, an unresolvable
owner — answers ``None``, which every
caller must read as "deliver nothing", never as "deliver the un-narrowed
caller's".
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def content_principal(session: Any, owner: dict[str, Any] | None) -> Any:
    """The identity this session's delivered content resolves for.

    Returns ``owner`` unchanged for a plain solo session, a restricted
    principal for a narrowing agent session, the persona viewed by the
    initiator for a Brain Score attempt (``owner`` ignored), or ``None`` when
    the identity cannot be resolved (deliver nothing).

    Mirrors ``_mint_identity_jwt``'s decision exactly, so the text a sandbox
    receives and the authority its tool calls run under cannot disagree about
    who the session is.
    """
    if session is None:
        return owner
    from app.auth.scoring_identity import session_is_scoring

    if session_is_scoring(session):
        return _scoring_principal(session)
    if owner is None:
        return owner
    from src.source_access.channel_reach import channel_principal, is_channel_session

    if is_channel_session(session):
        try:
            return channel_principal(session, owner)
        except Exception:
            logger.warning("session identity: channel narrowing failed — resolving to nothing", exc_info=True)
            return None
    agent_id = getattr(session, "agent_id", None)
    if not agent_id:
        return owner
    try:
        from app.auth.session_principal import AgentPrincipal
        from src.agent_action_policy import is_action_mode_session
        from src.agent_scope_intersection import resolve_caller_authority
        from src.repositories import agents_repo, users_repo

        agent = agents_repo().get_by_id(agent_id, include_managed=True)
        if agent is None or agent.get("deleted_at") is not None:
            return None
        action_mode = is_action_mode_session(session)
        if _rides_owner_identity(session, agent, owner):
            return owner
        agent_owner = users_repo().get_by_id(agent.get("owner_user_id") or "")
        if agent_owner is None:
            return None
        return AgentPrincipal(
            session_id=getattr(session, "id", ""),
            agent_id=agent_id,
            owner_user_id=agent_owner["id"],
            owner_email=agent_owner["email"],
            intersection=resolve_caller_authority(agent_id, owner.get("id")),
            caller_user_id=owner.get("id"),
            caller_email=owner.get("email"),
            action_mode=action_mode,
        )
    except Exception:
        logger.warning("session identity: agent narrowing failed — resolving to nothing", exc_info=True)
        return None


def _scoring_principal(session: Any) -> Any:
    try:
        from app.auth.scoring_identity import binding_of_session, scoring_mint_identity, scoring_persona

        binding = binding_of_session(session)
        if binding is None or scoring_mint_identity(session) is None:
            return None
        return scoring_persona(binding)
    except Exception:
        logger.warning("session identity: Brain Score persona unavailable — resolving to nothing", exc_info=True)
        return None


def _rides_owner_identity(session: Any, agent: dict[str, Any], owner: dict[str, Any]) -> bool:
    from src.agent_action_policy import is_action_mode_session
    from src.agent_scope_intersection import agent_is_passthrough

    return (
        not is_action_mode_session(session)
        and agent_is_passthrough(agent)
        and str(owner.get("id")) == str(agent.get("owner_user_id"))
    )


def session_narrows_the_caller(session: Any, owner: dict[str, Any] | None) -> bool:
    if session is None or owner is None:
        return False
    agent_id = getattr(session, "agent_id", None)
    if not agent_id:
        return False
    try:
        from src.repositories import agents_repo

        agent = agents_repo().get_by_id(agent_id, include_managed=True)
        if agent is None or agent.get("deleted_at") is not None:
            return True
        return not _rides_owner_identity(session, agent, owner)
    except Exception:
        logger.warning("session identity: agent narrowing failed — resolving to nothing", exc_info=True)
        return True


def narrows_the_caller(principal: Any, owner: dict[str, Any] | None) -> bool:
    """Does :func:`content_principal`'s answer restrict what ``owner`` holds?

    ``True`` for a restricted principal AND for an unresolvable identity — the
    fail-closed ``None`` is the most restrictive answer there is, and a caller
    that treated it as "nothing to narrow" would deliver the caller's whole
    stack on exactly the path that could not identify the session.
    """
    return principal is not owner


def narrowed_reader(session: Any) -> tuple[bool, Any]:
    import duckdb
    from sqlalchemy.exc import SQLAlchemyError

    from src.repositories import users_repo

    try:
        owner = users_repo().get_by_email(session.user_email)
    except (duckdb.Error, SQLAlchemyError):
        logger.warning("session identity: owner lookup failed — resolving to nothing", exc_info=True)
        return False, None
    principal = content_principal(session, owner)
    if not narrows_the_caller(principal, owner):
        return True, None
    return principal is not None, principal


def _account_active(user: Any) -> bool:
    return isinstance(user, dict) and user.get("active") is not False


def principal_owner_active(identity: Any) -> bool:
    from app.auth.session_principal import AgentPrincipal

    if not isinstance(identity, AgentPrincipal):
        return True
    from src.repositories import users_repo

    return _account_active(users_repo().get_by_id(identity.owner_user_id))


def principal_key(identity: Any) -> str | None:
    from app.auth.session_principal import AgentPrincipal

    if isinstance(identity, AgentPrincipal):
        return f"agent:{identity.agent_id}:{identity.owner_user_id}"
    if isinstance(identity, str):
        return f"user:{identity.casefold()}"
    if isinstance(identity, dict) and isinstance(identity.get("email"), str):
        return f"user:{identity['email'].casefold()}"
    return None


IDENTITY_CAUSES = (
    "conversation_user_unavailable",
    "agent_unavailable",
    "agent_owner_unavailable",
    "check_failed",
)


def unresolved_identity_cause(session: Any) -> str:
    try:
        from src.repositories import agents_repo, users_repo

        if not _account_active(users_repo().get_by_email(getattr(session, "user_email", "") or "")):
            return "conversation_user_unavailable"
        agent_id = getattr(session, "agent_id", None)
        if agent_id:
            agent = agents_repo().get_by_id(agent_id, include_managed=True)
            if agent is None or agent.get("deleted_at") is not None:
                return "agent_unavailable"
            if not _account_active(users_repo().get_by_id(agent.get("owner_user_id") or "")):
                return "agent_owner_unavailable"
    except Exception:
        logger.warning(
            "session identity: could not tell why %s has no identity", getattr(session, "id", ""), exc_info=True
        )
    return "check_failed"
