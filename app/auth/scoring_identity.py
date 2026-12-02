from __future__ import annotations

import logging
import re
from collections.abc import Callable
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any, TypeVar

from app.auth.system_users import BRAIN_SCORE_RUNNER_USER_EMAIL

T = TypeVar("T")

logger = logging.getLogger(__name__)

SCORING_CLAIM = "brain_score"
SCORING_VIA = "brain_score"
SCORING_ORIGIN = "brain_score"
REFUSAL_CODE = "brain_score_read_only"
REFUSAL_DETAIL = "This conversation is a Brain Score attempt and is read-only."


@dataclass(frozen=True)
class ScoringBinding:
    run_id: str
    attempt_id: str
    initiator_user_id: str
    acting_user_id: str


class ScoringAuthorityLost(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def binding_from_claims(claims: dict) -> ScoringBinding | None:
    carried = claims.get(SCORING_CLAIM) if isinstance(claims, dict) else None
    if not isinstance(carried, dict):
        return None
    run_id = _text(carried.get("run"))
    attempt_id = _text(carried.get("attempt"))
    initiator = _text(carried.get("initiator"))
    persona = _text(claims.get("sub"))
    if run_id is None or attempt_id is None or initiator is None or persona is None:
        return None
    return ScoringBinding(run_id, attempt_id, initiator, persona)


def binding_claims(binding: ScoringBinding) -> dict:
    return {
        SCORING_CLAIM: {
            "run": binding.run_id,
            "attempt": binding.attempt_id,
            "initiator": binding.initiator_user_id,
        }
    }


def binding_of_session(session: Any) -> ScoringBinding | None:
    persona = getattr(session, "acting_user_id", None)
    if persona is None:
        return None
    return ScoringBinding(
        run_id=session.brain_score_run_id,
        attempt_id=session.brain_score_attempt_id,
        initiator_user_id=session.initiator_user_id,
        acting_user_id=persona,
    )


def session_columns(binding: ScoringBinding | None) -> dict[str, Any]:
    if binding is None:
        return {}
    return {
        "acting_user_id": binding.acting_user_id,
        "brain_score_run_id": binding.run_id,
        "brain_score_attempt_id": binding.attempt_id,
        "initiator_user_id": binding.initiator_user_id,
    }


def run_as_persona(session: Any, fn: Callable[..., T], *args: Any) -> T:
    binding = binding_of_session(session)
    if binding is None:
        return fn(*args)
    from app.auth.admin_gate import run_with_gate_state

    return run_with_gate_state(binding.acting_user_id, fn, *args)


def _is_active(row: dict | None) -> bool:
    return row is not None and row.get("active") is not False and row.get("deactivated_at") is None


def _check_authority(binding: ScoringBinding) -> None:
    from app.auth.access import is_user_admin
    from app.auth.view_as import viewer_still_permitted
    from src.repositories import users_repo
    from src.service_accounts import is_person

    users = users_repo()
    if not _is_active(users.get_by_id(binding.initiator_user_id)):
        raise ScoringAuthorityLost("initiator_inactive")
    if not is_user_admin(binding.initiator_user_id):
        raise ScoringAuthorityLost("initiator_not_admin")
    if not viewer_still_permitted(binding.initiator_user_id, binding.acting_user_id):
        raise ScoringAuthorityLost("viewer_not_permitted")
    persona = users.get_by_id(binding.acting_user_id)
    if persona is None or not is_person(persona):
        raise ScoringAuthorityLost("persona_missing")
    if not _is_active(persona):
        raise ScoringAuthorityLost("persona_inactive")


def revalidate(binding: ScoringBinding) -> None:
    from app.auth.admin_gate import run_with_gate_state
    from src.audit_helpers import log_safe
    from src.request_memo import memoized

    key = ("brain_score_revalidate", binding.attempt_id, binding.initiator_user_id, binding.acting_user_id)
    try:
        memoized(key, lambda: run_with_gate_state(None, _check_authority, binding))
    except ScoringAuthorityLost as lost:
        log_safe(
            action="brain_score.authority_lost",
            user_id=binding.initiator_user_id,
            params={
                "run": binding.run_id,
                "attempt": binding.attempt_id,
                "persona": binding.acting_user_id,
                "reason": lost.reason,
            },
            result="denied",
        )
        raise


def _owned_by_runner(session: Any) -> bool:
    if session.user_email != BRAIN_SCORE_RUNNER_USER_EMAIL:
        return False
    from src.repositories import users_repo
    from src.service_accounts import SYSTEM_IDENTITY_KIND

    owner = users_repo().get_by_email(BRAIN_SCORE_RUNNER_USER_EMAIL)
    return (
        owner is not None
        and owner.get("email") == BRAIN_SCORE_RUNNER_USER_EMAIL
        and owner.get("kind") == SYSTEM_IDENTITY_KIND
    )


def checked_binding(session: Any, claims_binding: ScoringBinding | None) -> ScoringBinding:
    if session is None or session.archived:
        raise ScoringAuthorityLost("session_closed")
    binding = binding_of_session(session)
    if binding is None or not _owned_by_runner(session):
        raise ScoringAuthorityLost("binding_mismatch")
    if claims_binding is not None and binding != claims_binding:
        raise ScoringAuthorityLost("binding_mismatch")
    revalidate(binding)
    return binding


def _persona_row(binding: ScoringBinding) -> dict:
    from src.repositories import users_repo

    persona = users_repo().get_by_id(binding.acting_user_id)
    if persona is None:
        raise ScoringAuthorityLost("persona_missing")
    return persona


def persona_email(binding: ScoringBinding) -> str:
    email = _text(_persona_row(binding).get("email"))
    if email is None:
        raise ScoringAuthorityLost("persona_missing")
    return email


def session_is_scoring(session: Any) -> bool:
    return (
        binding_of_session(session) is not None
        or is_scoring_runner(getattr(session, "user_email", None))
        or getattr(session, "origin", None) == SCORING_ORIGIN
    )


def session_id_is_scoring(session_id: str | None) -> bool:
    if not session_id:
        return False
    from src.repositories import chat_session_repo

    try:
        return session_is_scoring(chat_session_repo().get_session(session_id))
    except Exception:
        return True


def refuse_scoring_parent(session_id: str) -> None:
    from src.repositories import chat_session_repo

    try:
        parent = chat_session_repo().get_session(session_id)
    except Exception as exc:
        logger.warning("the parent %s of a delegated session could not be read", session_id)
        raise ValueError("delegation_parent_unreadable") from exc
    if session_is_scoring(parent):
        raise ValueError("scoring_session_cannot_delegate")


def scoring_mint_identity(session: Any) -> tuple[dict, dict] | None:
    if not session_is_scoring(session):
        return None
    from fastapi import HTTPException

    from app.auth.pat_resolver import ADMIN_GATE_CLOSED_CLAIM
    from src.agent_action_policy import is_action_mode_session
    from src.agent_scope_intersection import agent_is_passthrough
    from src.repositories import agents_repo

    try:
        binding = checked_binding(session, None)
        persona = _persona_row(binding)
    except ScoringAuthorityLost:
        raise HTTPException(status_code=401, detail="scoring_authority_lost") from None
    agent_id = getattr(session, "agent_id", None)
    if agent_id:
        agent = agents_repo().get_by_id(agent_id, include_managed=True)
        if (
            agent is None
            or agent.get("deleted_at") is not None
            or is_action_mode_session(session)
            or not agent_is_passthrough(agent)
            or str(agent.get("owner_user_id")) != binding.acting_user_id
        ):
            raise HTTPException(status_code=401, detail="scoring_agent_not_passthrough")
    claims = {
        "scope": "chat",
        "chat_session_id": session.id,
        ADMIN_GATE_CLOSED_CLAIM: True,
        **binding_claims(binding),
    }
    return persona, claims


def scoring_persona(binding: ScoringBinding) -> dict:
    from src.source_access.principal import with_read_actor

    return with_read_actor(_persona_row(binding), actor_user_id=binding.initiator_user_id, via=SCORING_VIA)


def runner_user_id() -> str | None:
    from src.repositories import users_repo
    from src.request_memo import memoized

    runner = memoized(("brain_score_runner",), lambda: users_repo().get_by_email(BRAIN_SCORE_RUNNER_USER_EMAIL))
    return str(runner["id"]) if runner else None


def is_scoring_runner(email: str | None) -> bool:
    return (email or "").strip().lower() == BRAIN_SCORE_RUNNER_USER_EMAIL


def is_scoring_caller(user: object) -> bool:
    from src.source_access.principal import read_actor

    actor = read_actor(user)
    return actor is not None and actor.via == SCORING_VIA


_active_binding: ContextVar[ScoringBinding | None] = ContextVar("brain_score_active_binding", default=None)


def set_active_binding(binding: ScoringBinding | None) -> Token[ScoringBinding | None]:
    return _active_binding.set(binding)


def reset_active_binding(token: Token[ScoringBinding | None]) -> None:
    _active_binding.reset(token)


def active_binding() -> ScoringBinding | None:
    return _active_binding.get()


_SCOPE_STATE_KEY = "brain_score_binding"


def stash_on_scope(scope: dict, binding: ScoringBinding) -> None:
    scope.setdefault("state", {})[_SCOPE_STATE_KEY] = binding


def binding_from_scope(scope: dict) -> ScoringBinding | None:
    value = (scope.get("state") or {}).get(_SCOPE_STATE_KEY)
    return value if isinstance(value, ScoringBinding) else None


SCORING_READ_POSTS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^/api/query$"),
    re.compile(r"^/api/certified-queries/[^/]+/run$"),
    re.compile(r"^/api/semantic-models/validate-query$"),
    re.compile(r"^/api/(graph|facts)/(search|neighbors|edges|aggregate)$"),
    re.compile(r"^/api/mcp/http/?$"),
    re.compile(r"^/api/collections/[^/]+/document-counts$"),
)

SCORING_REFUSED_GETS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^/api/v1/chat-connections/card$"),
    re.compile(r"^/api/v1/package-access/card$"),
    re.compile(r"^/api/v1/agent-settings-changes/secret-card$"),
    re.compile(r"^/api/workflows/[^/]+/run-card$"),
    re.compile(r"^/api/source-credentials/[^/]+/connect$"),
    re.compile(r"^/api/mcp/sources/[^/]+/oauth/authorize$"),
    re.compile(r"^/api/v1/sessions/[^/]+/artifacts/[^/]+$"),
    re.compile(r"^/artifacts/handoff$"),
    re.compile(r"^(/_pub)?/_handoff$"),
)

SCORING_REFUSED_READ_TOOLS: frozenset[str] = frozenset(
    {
        "agent_job_file_download",
        "agent_session_file_download",
        "agent_secret_offer",
        "agnes_data_app_credentials",
        "artifact_utm_link",
        "connection_offer",
        "my_secret_test",
        "package_access_offer",
        "workflow_run_offer",
    }
)

_READ_METHODS = frozenset({"GET", "HEAD"})


def request_allowed(method: str, path: str) -> bool:
    verb = (method or "").upper()
    if verb in _READ_METHODS:
        return not any(pattern.match(path) for pattern in SCORING_REFUSED_GETS)
    if verb == "POST":
        return any(pattern.match(path) for pattern in SCORING_READ_POSTS)
    return False


def passthrough_attested_read_only(row: dict) -> bool:
    if row.get("mutating") is not False:
        return False
    admin_class = row.get("admin_read_only")
    if admin_class is not None:
        return admin_class is True
    return row.get("read_only_hint") is True


def tool_allowed(name: str, read_only: bool) -> bool:
    return bool(read_only) and name.rsplit("__", 1)[-1] not in SCORING_REFUSED_READ_TOOLS
