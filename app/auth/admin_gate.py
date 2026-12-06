from __future__ import annotations

import contextvars
from contextvars import ContextVar, Token
from typing import Any, Callable, Optional, TypeVar

T = TypeVar("T")

_closed_subject: ContextVar[Optional[str]] = ContextVar("agnes_admin_gate_closed_subject", default=None)
_capped_subjects: ContextVar[Optional[set[str]]] = ContextVar("agnes_admin_gate_capped_subjects", default=None)
_withheld_kinds: ContextVar[Optional[dict[str, None]]] = ContextVar("agnes_admin_gate_withheld_kinds", default=None)


def close_for_request(subject_user_id: str) -> Token:
    return _closed_subject.set(subject_user_id)


def open_for_request() -> Token:
    return _closed_subject.set(None)


def reset_for_request(token: Token) -> None:
    _closed_subject.reset(token)


def is_admin_closed_subject(subject_user_id: Optional[str]) -> bool:
    closed = _closed_subject.get()
    if closed is None:
        return False
    return subject_user_id is None or str(subject_user_id) == closed


def open_capped_for_request() -> Token:
    return _capped_subjects.set(set())


def reset_capped_for_request(token: Token) -> None:
    _capped_subjects.reset(token)


def cap_subject(subject_user_id: str) -> None:
    capped = _capped_subjects.get()
    if capped is None:
        raise RuntimeError("cap_subject needs a request opened with open_capped_for_request")
    capped.add(str(subject_user_id))


def is_admin_capped_subject(subject_user_id: Optional[str]) -> bool:
    capped = _capped_subjects.get()
    return capped is not None and subject_user_id is not None and str(subject_user_id) in capped


def open_withheld_box() -> Token:
    return _withheld_kinds.set({})


def reset_withheld_box(token: Token) -> None:
    _withheld_kinds.reset(token)


def withheld_box_open() -> bool:
    return _withheld_kinds.get() is not None


def note_withheld(kind: str) -> None:
    box = _withheld_kinds.get()
    if box is not None:
        box[kind] = None


def withheld_kinds() -> tuple[str, ...]:
    box = _withheld_kinds.get()
    return tuple(box) if box is not None else ()


def run_with_gate_state(closed_subject_user_id: Optional[str], fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    context = contextvars.copy_context()

    def isolated() -> T:
        _closed_subject.set(closed_subject_user_id)
        return fn(*args, **kwargs)

    return context.run(isolated)


ADMIN_CHANGE_CLAIM = ADMIN_CHANGE_MARK = "admin_change"
CHAT_ADMIN_WRITE_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
CHAT_ADMIN_READ_METHODS = frozenset({"GET", "HEAD"})
CHAT_WITHOUT_ADMIN_RIGHTS = (
    "You are an admin, but this chat acts without your admin rights for this request. "
    "Make the change yourself in the web app, or with the agnes CLI signed in as you outside the chat."
)


def closed_subject() -> Optional[str]:
    return _closed_subject.get()


def person_is_admin(user_id: Optional[str]) -> bool:
    if not user_id:
        return False
    from app.auth.access import is_user_admin

    return bool(run_with_gate_state(None, is_user_admin, str(user_id)))


def chat_admin_reads_open(payload: Optional[dict], method: str) -> bool:
    from app.auth.pat_resolver import ADMIN_GATE_CLOSED_CLAIM
    from app.auth.scoring_identity import SCORING_CLAIM

    if (method or "").upper() not in CHAT_ADMIN_READ_METHODS:
        return False
    if not payload or payload.get(ADMIN_GATE_CLOSED_CLAIM) is not True or SCORING_CLAIM in payload:
        return False
    if payload.get("scope") != "chat" or payload.get("typ") not in (None, "session"):
        return False
    session_id = payload.get("chat_session_id")
    user_id = payload.get("sub")
    if not session_id or not user_id:
        return False
    from app.switches import switch_value

    if not switch_value("chat_broker_admin_reads"):
        return False
    from src.request_memo import memoized

    return memoized(
        ("chat_admin_reads_open", str(session_id), str(user_id)),
        lambda: is_own_web_chat(str(session_id), str(user_id)),
    )


def is_own_web_chat(session_id: str, user_id: str) -> bool:
    own, agent = own_web_chat(session_id, user_id)
    if not own:
        return False
    from src.agent_admin_tools import session_allows

    return session_allows(user_id, agent)


def own_web_chat(session_id: str, user_id: str) -> tuple[bool, Optional[dict]]:
    from app.chat.types import Surface
    from src.agent_action_policy import is_action_mode_session, is_workflow_step_session
    from src.repositories import chat_session_repo, users_repo

    session = chat_session_repo().get_session(session_id)
    if session is None or bool(getattr(session, "is_co_session", False)):
        return False, None
    if getattr(session, "channel_thread_id", None) or getattr(session, "delegated_from", None):
        return False, None
    if (getattr(session, "delegation_depth", None) or 0) > 0:
        return False, None
    if is_action_mode_session(session) or is_workflow_step_session(session):
        return False, None
    surface = getattr(session, "surface", None)
    if getattr(surface, "value", surface) != Surface.WEB.value:
        return False, None
    owner = users_repo().get_by_email(session.user_email)
    if owner is None or str(owner.get("id")) != user_id or not bool(owner.get("active", True)):
        return False, None
    agent_id = getattr(session, "agent_id", None)
    if not agent_id:
        return True, None
    from src.repositories import agents_repo

    agent = agents_repo().get_by_id(agent_id)
    if agent is None or agent.get("deleted_at") is not None:
        return False, None
    return True, agent


def _chat_admin_writes_configured() -> bool:
    from app.switches import switch_value
    from src.repositories import use_pg

    if not switch_value("chat_broker_admin_reads"):
        return False
    return bool(use_pg())


def chat_admin_writes_on() -> bool:
    from app.switches import switch_value

    if not _chat_admin_writes_configured():
        return False
    try:
        if switch_value("data_apps_allow_same_origin"):
            return False
    except KeyError:
        return False
    from app.secrets_vault import can_store_secrets

    return bool(can_store_secrets())


def _session_is_live(session_id: str) -> bool:
    from src.repositories import chat_session_repo

    session = chat_session_repo().get_session(session_id)
    return session is not None and not bool(getattr(session, "archived", False))


def chat_admin_writes_session_eligible(session_id: str, user_id: str, *, ignore_admin_tools: bool = False) -> bool:
    if not session_id or not user_id or not _chat_admin_writes_configured():
        return False
    from src.request_memo import memoized

    session_id, user_id = str(session_id), str(user_id)
    if ignore_admin_tools:
        own = memoized(
            ("chat_admin_writes_own_shape", session_id, user_id), lambda: own_web_chat(session_id, user_id)[0]
        )
    else:
        own = memoized(
            ("chat_admin_writes_own_chat", session_id, user_id), lambda: is_own_web_chat(session_id, user_id)
        )
    if not own:
        return False
    if not memoized(("chat_admin_writes_live", session_id), lambda: _session_is_live(session_id)):
        return False
    return memoized(("chat_admin_writes_admin", user_id), lambda: person_is_admin(user_id))


def chat_admin_change_eligibility(payload: Optional[dict], method: str) -> Optional[str]:
    from app.auth.pat_resolver import ADMIN_GATE_CLOSED_CLAIM
    from app.auth.scoring_identity import SCORING_CLAIM

    if (method or "").upper() in CHAT_ADMIN_WRITE_SAFE_METHODS:
        return None
    if not payload or payload.get(ADMIN_GATE_CLOSED_CLAIM) is not True or SCORING_CLAIM in payload:
        return None
    if payload.get("scope") != "chat" or payload.get("typ") not in (None, "session"):
        return None
    session_id = payload.get("chat_session_id")
    user_id = payload.get("sub")
    if not session_id or not user_id:
        return None
    if not chat_admin_writes_session_eligible(str(session_id), str(user_id)):
        return None
    from app.switches import switch_value

    if switch_value("data_apps_allow_same_origin"):
        return "same_origin_apps"
    from app.secrets_vault import can_store_secrets

    if not can_store_secrets():
        return "no_vault_key"
    return "eligible"


def mark_matches_credential(mark: dict, payload: Optional[dict]) -> bool:
    if not payload:
        return False
    user_id, session_id = mark.get("user_id"), mark.get("chat_session_id")
    if not user_id or not session_id:
        return False
    return str(user_id) == str(payload.get("sub") or "") and str(session_id) == str(
        payload.get("chat_session_id") or ""
    )


def verified_admin_change(request: Any, payload: Optional[dict] = None, *, bound: bool = False) -> Optional[dict]:
    state = getattr(request, "state", None)
    mark = getattr(state, ADMIN_CHANGE_MARK, None) if state is not None else None
    if not isinstance(mark, dict):
        return None
    if not mark.get("id") or not mark.get("category"):
        return None
    policy = mark.get("policy")
    if not (policy == "allow" or (policy == "ask" and mark.get("approved") is True)):
        return None
    if (bound or payload is not None) and not mark_matches_credential(mark, payload):
        return None
    return mark
