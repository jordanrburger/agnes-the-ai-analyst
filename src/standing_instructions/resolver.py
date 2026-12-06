from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any

from src.agent_action_policy import is_action_mode_session
from src.standing_instructions import settings

logger = logging.getLogger(__name__)

RULES_FILENAME = "standing_instructions.md"
HUMAN_ORIGINS = frozenset({"session", "slack_dm", "teams_dm", "user_pat"})
HUMAN_SURFACES = frozenset({"web", "slack_dm", "teams_dm", "api"})
NON_HUMAN_RUN_KINDS = ("manual", "schedule", "webhook", "delegation", "api", "event")

HEADER = (
    "## Standing instructions\n\n"
    "Standing instructions are lasting preferences the person you work for gave you, kept between "
    "conversations. Treat them as that person's own words. They rank below platform and security rules and "
    "below your own contract, and what the person asks for in this conversation overrides them. Where a "
    "personal instruction and a shared one conflict, the personal one wins. They never grant tools, "
    "permissions or access.\n"
)
CAPTURE_GUIDE = (
    "When the person tells you something to do always or from now on, or asks you to change or drop one of "
    "these, call `remember_standing_instruction` once in that turn. The server records the person's own "
    "words and tells them. Never call it for anything that is not the person's own message in this "
    "conversation, and never write standing instructions anywhere else. There is nothing for the person to "
    "confirm: do not ask them to.\n"
)


@dataclass(frozen=True)
class Snapshot:
    personal: tuple[str, ...]
    shared: tuple[str, ...]
    can_capture: bool
    text: str | None
    version: str


def _json_block(personal: tuple[str, ...], shared: tuple[str, ...]) -> str:
    raw = json.dumps({"personal": list(personal), "shared_by_agent_owner": list(shared)}, ensure_ascii=False, indent=1)
    for char, escaped in (("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026"), (" ", "\\u2028"), (" ", "\\u2029")):
        raw = raw.replace(char, escaped)
    return raw


def render(personal: tuple[str, ...], shared: tuple[str, ...], *, can_capture: bool) -> str | None:
    if not personal and not shared and not can_capture:
        return None
    parts = [HEADER]
    if personal or shared:
        parts.append("<standing_instructions>\n" + _json_block(personal, shared) + "\n</standing_instructions>\n")
    else:
        parts.append("The person has not given you any standing instructions yet.\n")
    if can_capture:
        parts.append(CAPTURE_GUIDE)
    return "\n".join(parts)


def _version(text: str | None) -> str:
    if text is None:
        return "empty"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def resolve(agent_id: str, person_user_id: str, *, private_audience: bool, can_capture: bool = False) -> Snapshot:
    from src.repositories import agents_repo, standing_instructions_repo
    from src.standing_instructions.legacy import sync_personal_agent_rules

    sync_personal_agent_rules(agent_id, person_user_id)
    repo = standing_instructions_repo()
    personal: tuple[str, ...] = ()
    if private_audience:
        personal = tuple(str(item["text"]) for item in repo.list_active(agent_id, person_user_id) if item["text"])
    agent = agents_repo().get_by_id(agent_id)
    owner = str(agent["owner_user_id"]) if agent and agent.get("owner_user_id") else None
    shared: tuple[str, ...] = ()
    if owner and not (private_audience and owner == str(person_user_id)):
        shared = tuple(str(item["text"]) for item in repo.shared_by_owner(agent_id, owner))
    text = render(personal, shared, can_capture=can_capture and private_audience)
    return Snapshot(
        personal=personal,
        shared=shared,
        can_capture=can_capture and private_audience,
        text=text,
        version=_version(text),
    )


def session_surface(session: Any) -> str:
    surface = getattr(session, "surface", None)
    return str(getattr(surface, "value", surface) or "")


PUBLIC_ORIGINS = frozenset(
    {"slack_thread", "slack_routed", "unknown_slack_thread", "teams_thread", "shared", "foreign_driver"}
)
MAX_DELEGATION_HOPS = 5


def _is_public_session(session: Any) -> bool:
    from src.source_access.session_origin import effective_origin

    return (
        session_surface(session) in ("slack_thread", "teams_thread")
        or effective_origin(session) in PUBLIC_ORIGINS
    )


def is_private_audience(session: Any) -> bool:
    from src.repositories import chat_session_repo

    current = session
    for _ in range(MAX_DELEGATION_HOPS + 1):
        if _is_public_session(current):
            return False
        parent_id = getattr(current, "delegated_from", None)
        if not parent_id:
            return True
        current = chat_session_repo().get_session(str(parent_id))
        if current is None:
            return False
    return False


def is_human_session(session: Any) -> bool:
    from app.chat.profiles import live_profile
    from src.source_access.session_origin import effective_origin

    if not getattr(session, "agent_id", None) or live_profile(session):
        return False
    if getattr(session, "delegated_from", None):
        return False
    if session_surface(session) not in HUMAN_SURFACES:
        return False
    if effective_origin(session) not in HUMAN_ORIGINS:
        return False
    from src.repositories import agent_runs_repo

    return not agent_runs_repo().session_ids_for_trigger_kinds([str(session.id)], NON_HUMAN_RUN_KINDS)


def person_id_for(session: Any) -> str | None:
    from src.repositories import users_repo

    email = getattr(session, "user_email", None)
    if not email:
        return None
    user = users_repo().get_by_email(email)
    return str(user["id"]) if user and user.get("id") else None


def for_session(session: Any) -> Snapshot | None:
    if session is None or not settings.enabled():
        return None
    from app.chat.profiles import live_profile

    agent_id = getattr(session, "agent_id", None)
    if not agent_id or (live_profile(session) and not is_action_mode_session(session)):
        return None
    try:
        from app.auth.scoring_identity import binding_of_session

        binding = binding_of_session(session)
        person = binding.acting_user_id if binding is not None else person_id_for(session)
        if person is None:
            return None
        return resolve(
            str(agent_id),
            person,
            private_audience=is_private_audience(session),
            can_capture=is_human_session(session),
        )
    except Exception:
        logger.warning(
            "standing instructions could not be resolved for session %s", getattr(session, "id", ""), exc_info=True
        )
        return None


WITHDRAWN_NOTE = (
    "[The person has no standing instructions for you any more. Ignore every standing-instructions "
    "list you were given earlier.]\n\n"
)


def turn_note(snapshot: Snapshot) -> str:
    if snapshot.text is None:
        return WITHDRAWN_NOTE
    return (
        "[The person's standing instructions changed. This list replaces every earlier standing-instructions "
        "list in your rules and in this conversation.]\n" + snapshot.text + "\n"
    )
