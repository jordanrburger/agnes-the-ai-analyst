from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.sql.elements import ColumnElement

ALL = "all"

KIND_ALL = "all"
KIND_GROUP = "group"
KIND_USER = "user"
KIND_AGENT = "agent"
KIND_AGENT_USER = "agent_user"
KIND_INVALID = "invalid"

ORGANISATIONAL_KINDS = frozenset({KIND_ALL, KIND_GROUP})

_ID = r"[^\s:/]{1,128}"

GROUP_SCOPE_SQL = r"^group:[^\s:/]{1,128}$"

_PATTERN = re.compile(
    rf"^(?:all|group:(?P<group>{_ID})|user:(?P<user>{_ID})|agent:(?P<agent>{_ID})(?:/user:(?P<agent_user>{_ID}))?)$"
)

AGENT_ROUTER_ORIGINS = ("agent_capture", "agent_decline")


@dataclass(frozen=True)
class Scope:
    kind: str
    group_id: str | None = None
    user_id: str | None = None
    agent_id: str | None = None

    @classmethod
    def parse(cls, value: str) -> Scope:
        match = _PATTERN.fullmatch(value or "")
        if match is None:
            raise ValueError(f"invalid memory scope: {value!r}")
        if match["group"]:
            return cls(KIND_GROUP, group_id=match["group"])
        if match["user"]:
            return cls(KIND_USER, user_id=match["user"])
        if match["agent_user"]:
            return cls(KIND_AGENT_USER, agent_id=match["agent"], user_id=match["agent_user"])
        if match["agent"]:
            return cls(KIND_AGENT, agent_id=match["agent"])
        return cls(KIND_ALL)

    def __str__(self) -> str:
        if self.kind == KIND_GROUP:
            return f"group:{self.group_id}"
        if self.kind == KIND_USER:
            return f"user:{self.user_id}"
        if self.kind == KIND_AGENT:
            return f"agent:{self.agent_id}"
        if self.kind == KIND_AGENT_USER:
            return f"agent:{self.agent_id}/user:{self.user_id}"
        return ALL

    @property
    def organisational(self) -> bool:
        return self.kind in ORGANISATIONAL_KINDS

    def columns(self) -> dict[str, str | None]:
        return {
            "scope_kind": self.kind,
            "scope_group_id": self.group_id,
            "scope_user_id": self.user_id,
            "scope_agent_id": self.agent_id,
        }


def _parse_or_none(value: str) -> Scope | None:
    try:
        return Scope.parse(value)
    except ValueError:
        return None


@dataclass(frozen=True)
class MemoryReader:
    everyone: bool
    group_ids: frozenset[str] = frozenset()
    all_groups: bool = False
    personal_signals_of: str | None = None
    agent_signals_of: str | None = None
    personal_dispatch: bool = False

    @classmethod
    def organisation(cls) -> MemoryReader:
        return cls(everyone=True, all_groups=True)

    @classmethod
    def member(cls, group_ids: Iterable[str]) -> MemoryReader:
        return cls(everyone=True, group_ids=frozenset(group_ids))

    @classmethod
    def personal_router(cls, owner_user_id: str) -> MemoryReader:
        return cls(everyone=False, personal_signals_of=owner_user_id)

    @classmethod
    def agent_router(cls, agent_id: str) -> MemoryReader:
        return cls(everyone=False, agent_signals_of=agent_id)

    @classmethod
    def personal_dispatcher(cls) -> MemoryReader:
        return cls(everyone=False, personal_dispatch=True)

    @property
    def is_organisation(self) -> bool:
        return self == MemoryReader.organisation()

    def require_organisation(self) -> None:
        if not self.is_organisation:
            raise ValueError("this memory read serves the organisation pipeline only")

    def require_personal(self, owner_user_id: str) -> None:
        if self.personal_signals_of is None or self.personal_signals_of != owner_user_id:
            raise ValueError("this memory read serves the owner's personal router only")

    def require_personal_dispatch(self) -> None:
        if self != MemoryReader.personal_dispatcher():
            raise ValueError("this memory read serves the personal router's dispatch only")

    def require_agent(self, agent_id: str) -> None:
        if self.agent_signals_of is None or self.agent_signals_of != agent_id:
            raise ValueError("this memory read serves the agent's router only")

    def admits(self, scope: str) -> bool:
        parsed = _parse_or_none(scope)
        if parsed is None:
            return False
        if parsed.kind == KIND_ALL:
            return self.everyone
        if parsed.kind == KIND_GROUP:
            return self.all_groups or parsed.group_id in self.group_ids
        return False

    def _string_clause(self, column: ColumnElement[str]) -> ColumnElement[bool]:
        clauses: list[ColumnElement[bool]] = []
        if self.everyone:
            clauses.append(column == ALL)
        if self.all_groups:
            clauses.append(column.op("~")(GROUP_SCOPE_SQL))
        elif self.group_ids:
            clauses.append(column.in_(sorted(f"group:{gid}" for gid in self.group_ids)))
        return sa.or_(*clauses) if clauses else sa.false()

    def item_clause(self, items: sa.Table) -> ColumnElement[bool]:
        clauses: list[ColumnElement[bool]] = []
        if self.everyone:
            clauses.append(items.c.scope_kind == KIND_ALL)
        if self.all_groups:
            clauses.append(sa.and_(items.c.scope_kind == KIND_GROUP, items.c.scope_group_id.isnot(None)))
        elif self.group_ids:
            clauses.append(
                sa.and_(items.c.scope_kind == KIND_GROUP, items.c.scope_group_id.in_(sorted(self.group_ids)))
            )
        return sa.or_(*clauses) if clauses else sa.false()

    def revision_clause(self, revisions: sa.Table) -> ColumnElement[bool]:
        return self._string_clause(revisions.c.scope)

    def proposal_clause(self, proposals: sa.Table) -> ColumnElement[bool]:
        return self._string_clause(proposals.c.payload["scope"].astext)

    def signal_clause(self, signals: sa.Table) -> ColumnElement[bool]:
        from src.repositories.memory_signals_pg import ROUTED_ORIGINS

        if self.personal_signals_of is not None:
            return signals.c.owner_user_id == self.personal_signals_of
        if self.agent_signals_of is not None:
            return sa.and_(signals.c.origin.in_(AGENT_ROUTER_ORIGINS), signals.c.agent_id == self.agent_signals_of)
        if not self.everyone:
            return sa.false()
        return sa.and_(signals.c.origin.notin_(ROUTED_ORIGINS), signals.c.owner_user_id.is_(None))
