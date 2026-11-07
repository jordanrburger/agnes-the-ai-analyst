from __future__ import annotations

import logging
import re
import unicodedata
from typing import Any

from app.chat import approval_level

logger = logging.getLogger(__name__)

SWITCH = "chat_artifact_sharing"
GRANT_KEY = "requested_share"
TOOLS = frozenset({"artifact_share", "artifact_unshare"})
MIN_TOKEN = 3
PREFIX = 4

_WORD = re.compile(r"[a-z0-9]+")


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def folded(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def words(text: str) -> list[str]:
    return _WORD.findall(folded(text))


def _same_word(said: str, name: str) -> bool:
    if said == name:
        return True
    stem = max(PREFIX, len(name) - 2)
    return len(said) >= stem and len(name) >= PREFIX and said[:stem] == name[:stem]


def named_in(message: str, labels: list[str]) -> bool:
    text = folded(message)
    said = words(message)
    for label in labels:
        if "@" in label and folded(label) in text:
            return True
        name_words = [w for w in words(label.split("@", 1)[0]) if len(w) >= MIN_TOKEN]
        if any(_same_word(s, n) for n in name_words for s in said):
            return True
    return False


def _group_labels(ref: str) -> list[str]:
    from src.repositories import user_groups_repo

    repo = user_groups_repo()
    group = repo.get(ref) or repo.get_by_name(ref)
    return [ref, str(group["name"])] if group and group.get("name") else [ref]


def _user_labels(email: str) -> list[str]:
    from src.repositories import users_repo

    row = users_repo().get_by_email_ci(email)
    name = str(row.get("name") or "") if row else ""
    return [email, name] if name else [email]


def recipients(arguments: dict) -> list[list[str]] | None:
    group = arguments.get("group_id")
    users = arguments.get("users") or []
    if group is not None and not isinstance(group, str):
        return None
    if not isinstance(users, list) or not all(isinstance(u, str) and u.strip() for u in users):
        return None
    found = ([_group_labels(group.strip())] if group and group.strip() else []) + [
        _user_labels(u.strip()) for u in users
    ]
    return found or None


def _turn_text(actor_email: str, session_id: str, agent_id: str | None) -> str | None:
    from src.human_turn import HUMAN_CHAT_SURFACES, HumanTurnRefused, verified_human_turn_text
    from src.repositories import users_repo

    user = users_repo().get_by_email(actor_email)
    if user is None:
        return None
    try:
        return verified_human_turn_text(dict(user), session_id, agent_id or "", HUMAN_CHAT_SURFACES)
    except HumanTurnRefused:
        return None


def grant(
    tool: Any, arguments: dict | None, actor_email: str | None, session_id: str, agent_id: str | None
) -> str | None:
    if not enabled() or not actor_email or approval_level.first_party_name(tool) not in TOOLS:
        return None
    if not isinstance(arguments, dict) or approval_level.is_critical(tool, arguments):
        return None
    try:
        wanted = recipients(arguments)
        if wanted is None:
            return None
        message = _turn_text(actor_email, session_id, agent_id)
    except Exception:
        logger.warning("requested share check failed for session %s; asking", session_id, exc_info=True)
        return None
    if message is None or not all(named_in(message, labels) for labels in wanted):
        return None
    return GRANT_KEY


__all__ = ["GRANT_KEY", "SWITCH", "TOOLS", "enabled", "grant", "named_in", "recipients"]
