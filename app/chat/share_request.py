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
PREFIX = 3
MAX_SUFFIX = 3
ROLE_STEMS = ("edit", "manag", "comment", "contribut", "writ", "uprav", "koment", "sprav", "zapis")
RAISED_LEVELS = frozenset({"contribute", "commenter", "manage", "editor"})

Principal = tuple[str, list[str]]

_WORD = re.compile(r"[a-z0-9]+")
_TOKEN = re.compile(r"[^\s,;:()<>\[\]\"'`]+")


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
    return stem <= len(said) <= len(name) + MAX_SUFFIX and len(name) >= PREFIX and said[:stem] == name[:stem]


def _name_words(labels: list[str]) -> list[str]:
    return [w for label in labels for w in words(label.split("@", 1)[0]) if len(w) >= MIN_TOKEN]


def _fits(said_words: list[str], labels: list[str]) -> bool:
    names = _name_words(labels)
    return all(any(_same_word(s, n) for n in names) for s in said_words)


def fits_name(ref: str, labels: list[str]) -> bool:
    said = [w for w in words(ref) if len(w) >= MIN_TOKEN]
    return bool(said) and _fits(said, labels)


def resolve_person(ref: str, people: list[Principal]) -> str | None:
    key = ref.strip().casefold()
    if "@" in key:
        return key if key in dict(people) else None
    found = [k for k, labels in people if fits_name(ref, labels)]
    return found[0] if len(found) == 1 else None


def named_in(message: str, key: str, labels: list[str], population: list[Principal]) -> bool:
    if folded(key) in {t.rstrip(".!?") for t in _TOKEN.findall(folded(message))}:
        return True
    names = _name_words(labels)
    matched = [s for s in dict.fromkeys(words(message)) if any(_same_word(s, n) for n in names)]
    if not matched:
        return False
    return [k for k, other in population if _fits(matched, other)] == [key]


def asks_for_role(message: str) -> bool:
    return any(w.startswith(stem) for w in words(message) for stem in ROLE_STEMS)


def _people() -> list[Principal]:
    from src.repositories import users_repo

    return [
        (str(u["email"]).casefold(), [str(u["email"]), str(u.get("name") or "")])
        for u in users_repo().list_all()
        if u.get("email") and u.get("active") is not False
    ]


def _groups() -> list[Principal]:
    from src.repositories import user_groups_repo

    return [(str(g["id"]), [str(g.get("name") or "")]) for g in user_groups_repo().list_all() if g.get("id")]


def _group_key(ref: str, groups: list[Principal]) -> str | None:
    for key, labels in groups:
        if ref == key or any(label and folded(ref) == folded(label) for label in labels):
            return key
    return None


def _group_named(ref: str, message: str) -> bool:
    groups = _groups()
    key = _group_key(ref, groups)
    return key is not None and named_in(message, key, dict(groups)[key], groups)


def _people_named(emails: list[str], message: str) -> bool:
    people = _people()
    by_key = dict(people)
    keys = [resolve_person(ref, people) for ref in emails]
    return all(key is not None and named_in(message, key, by_key[key], people) for key in keys)


def requested(arguments: dict, message: str) -> bool:
    group = arguments.get("group_id")
    users = arguments.get("users") or []
    if group is not None and not isinstance(group, str):
        return False
    if not isinstance(users, list) or not all(isinstance(u, str) and u.strip() for u in users):
        return False
    group = (group or "").strip()
    if not group and not users:
        return False
    if str(arguments.get("level") or "read").casefold() in RAISED_LEVELS and not asks_for_role(message):
        return False
    return (not group or _group_named(group, message)) and (not users or _people_named(users, message))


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
        message = _turn_text(actor_email, session_id, agent_id)
        allowed = message is not None and requested(arguments, message)
    except Exception:
        logger.warning("requested share check failed for session %s; asking", session_id, exc_info=True)
        return None
    return GRANT_KEY if allowed else None


__all__ = [
    "GRANT_KEY",
    "SWITCH",
    "TOOLS",
    "asks_for_role",
    "enabled",
    "fits_name",
    "grant",
    "named_in",
    "requested",
    "resolve_person",
]
