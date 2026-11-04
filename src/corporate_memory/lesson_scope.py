from __future__ import annotations

import logging
from collections.abc import Collection, Mapping
from dataclasses import dataclass

from src.corporate_memory.scope import ALL

logger = logging.getLogger(__name__)

SWITCH = "memory_group_scoped_lessons"


@dataclass(frozen=True)
class LessonGroups:
    ids: Mapping[str, str]
    unresolved: tuple[str, ...] = ()


@dataclass(frozen=True)
class AuthorScope:
    scope: str = ALL
    group: str | None = None
    held_reason: str = ""

    def receives(self, scope: str) -> bool:
        return scope in (ALL, self.scope)


def lesson_groups_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def _listed_names() -> list[str]:
    from app.instance_config import get_value

    raw = get_value("corporate_memory_v2", "lesson_groups", default=None)
    if not isinstance(raw, (list, tuple)):
        return []
    return list(dict.fromkeys(name.strip() for name in raw if isinstance(name, str) and name.strip()))


def load_lesson_groups() -> LessonGroups | None:
    if not lesson_groups_on():
        return None
    names = _listed_names()
    if not names:
        return None
    from src.repositories import user_groups_repo

    known = {group["name"]: group["id"] for group in user_groups_repo().list_all()}
    unresolved = tuple(name for name in names if name not in known)
    if unresolved:
        logger.warning("memory-improvement: listed lesson groups do not exist: %s", ", ".join(unresolved))
    return LessonGroups({name: known[name] for name in names if name in known}, unresolved)


def author_scope(author_groups: Collection[str], listed: LessonGroups) -> AuthorScope:
    mine = sorted(set(author_groups) & set(listed.ids))
    if len(mine) == 1:
        return AuthorScope(scope=f"group:{listed.ids[mine[0]]}", group=mine[0])
    if mine:
        return AuthorScope(
            held_reason=f"The author is in several groups that keep their own lessons ({', '.join(mine)}), "
            "so a person chooses who receives this."
        )
    if listed.unresolved:
        return AuthorScope(
            held_reason=f"A group listed as keeping its own lessons does not exist ({', '.join(listed.unresolved)}), "
            "so a person chooses who receives this."
        )
    return AuthorScope()
