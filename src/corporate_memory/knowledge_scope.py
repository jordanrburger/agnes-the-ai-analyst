from __future__ import annotations

import logging
from collections.abc import Collection, Mapping
from dataclasses import dataclass

from src.corporate_memory.scope import ALL

logger = logging.getLogger(__name__)

SWITCH = "memory_group_scoped_knowledge"
TEAM_SWITCH = "memory_team_hint_scope"
GROUP_CHECKS_SWITCH = "memory_group_checks"
TEAM_HINT = "team"
TEAM_HINT_GROUP_KEY = "team_hint_group"
TEAM_HINT_CHOICES_KEY = "team_hint_choices"
OUTSIDE_LISTED_REASON = (
    "The author is in none of the groups that keep their own knowledge, so this can reach everyone. Add them to a "
    "group if that is wrong."
)


@dataclass(frozen=True)
class KnowledgeGroups:
    ids: Mapping[str, str]
    unresolved: tuple[str, ...] = ()


@dataclass(frozen=True)
class AuthorScope:
    scope: str = ALL
    group: str | None = None
    held_reason: str = ""
    outside_listed: bool = False
    team_hint: bool = False
    choices: tuple[tuple[str, str], ...] = ()

    def receives(self, scope: str) -> bool:
        return scope in (ALL, self.scope)


def knowledge_groups_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def team_hint_scope_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(TEAM_SWITCH))


def group_checks_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(GROUP_CHECKS_SWITCH))


def team_scope(groups: Mapping[str, str]) -> AuthorScope:
    names = sorted(groups)
    if len(names) == 1:
        return AuthorScope(scope=f"group:{groups[names[0]]}", group=names[0], team_hint=True)
    if names:
        return AuthorScope(
            held_reason=f"It was hinted as one team's knowledge and the author is in several groups "
            f"({', '.join(names)}), so a person chooses who receives it.",
            team_hint=True,
            choices=tuple((groups[name], name) for name in names),
        )
    return AuthorScope()


def team_scope_reason(group: str) -> str:
    return f"It was hinted as one team's knowledge, so it reaches only {group}. Only a person can widen it."


def outside_team_reason(group: str) -> str:
    return (
        f"Evidence now also comes from someone outside {group}, the team it was kept to, so a person decides "
        "who receives it."
    )


def _listed_names() -> list[str]:
    from app.instance_config import get_value

    raw = get_value("corporate_memory_v2", "knowledge_groups", default=None)
    if not isinstance(raw, (list, tuple)):
        return []
    return list(dict.fromkeys(name.strip() for name in raw if isinstance(name, str) and name.strip()))


def listed_group_names() -> frozenset[str]:
    return frozenset(_listed_names())


def load_knowledge_groups() -> KnowledgeGroups | None:
    if not knowledge_groups_on():
        return None
    names = _listed_names()
    if not names:
        return None
    from src.repositories import user_groups_repo

    known = {group["name"]: group["id"] for group in user_groups_repo().list_all()}
    unresolved = tuple(name for name in names if name not in known)
    if unresolved:
        logger.warning("memory-improvement: listed knowledge groups do not exist: %s", ", ".join(unresolved))
    return KnowledgeGroups({name: known[name] for name in names if name in known}, unresolved)


def author_scope(author_groups: Collection[str], listed: KnowledgeGroups) -> AuthorScope:
    mine = sorted(set(author_groups) & set(listed.ids))
    if len(mine) == 1:
        return AuthorScope(scope=f"group:{listed.ids[mine[0]]}", group=mine[0])
    if mine:
        return AuthorScope(
            held_reason=f"The author is in several groups that keep their own knowledge ({', '.join(mine)}), "
            "so a person chooses who receives this."
        )
    if listed.unresolved:
        return AuthorScope(
            held_reason=f"A group listed as keeping its own knowledge does not exist "
            f"({', '.join(listed.unresolved)}), so a person chooses who receives this."
        )
    return AuthorScope(outside_listed=True)
