from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.sql.elements import ColumnElement

from src.brain_testing.visibility import visible

ALL = "all"
SUGGESTED_SCOPE_KEY = "suggested_scope"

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


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _parse_or_none(value: str) -> Scope | None:
    try:
        return Scope.parse(value)
    except ValueError:
        return None


def suggested_persona(proposal: Mapping[str, Any]) -> str | None:
    raw = (proposal.get("payload") or {}).get(SUGGESTED_SCOPE_KEY)
    scope = _parse_or_none(raw) if isinstance(raw, str) else None
    return str(scope.user_id) if scope is not None and scope.kind == KIND_USER and scope.user_id else None


def widens(current: str, proposed: str) -> bool:
    now = _parse_or_none(current)
    then = _parse_or_none(proposed)
    if now is None or then is None:
        return True
    return now != then and now.kind != KIND_ALL


@dataclass(frozen=True)
class MemoryReader:
    everyone: bool
    group_ids: frozenset[str] = frozenset()
    all_groups: bool = False
    personal_signals_of: str | None = None
    agent_signals_of: str | None = None
    personal_dispatch: bool = False
    user_id: str | None = None
    agent_callers: tuple[tuple[str, frozenset[str] | None], ...] = ()
    export_sessions: frozenset[str] = frozenset()
    export_only: bool = False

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

    @classmethod
    def notebook_of_user(cls, user_id: str) -> MemoryReader:
        return cls(everyone=False, user_id=user_id)

    @classmethod
    def notebook_of_agent(cls, agent_id: str) -> MemoryReader:
        return cls(everyone=False, agent_callers=((agent_id, None),))

    @classmethod
    def agent_shared(cls, agent_id: str) -> MemoryReader:
        return cls(everyone=False, agent_callers=((agent_id, frozenset()),))

    @classmethod
    def agent_run(cls, agent_id: str, reader_ids: Iterable[str]) -> MemoryReader:
        readers = frozenset(str(reader) for reader in reader_ids)
        callers = readers if len(readers) == 1 else frozenset()
        return cls(everyone=False, agent_callers=((agent_id, callers),))

    @classmethod
    def export_metadata(cls, session_ids: Iterable[str]) -> MemoryReader:
        return cls(everyone=False, export_sessions=frozenset(session_ids), export_only=True)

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

    def require_notebook(self) -> None:
        if self.export_only:
            raise ValueError("an export reader reads note metadata only")

    def require_export(self, session_ids: Iterable[str]) -> None:
        if not self.export_only or not set(session_ids) <= self.export_sessions:
            raise ValueError("this memory read serves the conversation export of its own sessions only")

    def _agent_admits(self, agent_id: str | None, caller: str | None) -> bool:
        for allowed_agent, callers in self.agent_callers:
            if allowed_agent != agent_id:
                continue
            if caller is None or callers is None:
                return True
            return caller in callers
        return False

    def admits(self, scope: str) -> bool:
        parsed = _parse_or_none(scope)
        if parsed is None:
            return False
        if parsed.kind == KIND_ALL:
            return self.everyone
        if parsed.kind == KIND_GROUP:
            return self.all_groups or parsed.group_id in self.group_ids
        if parsed.kind == KIND_USER:
            return self.user_id is not None and parsed.user_id == self.user_id
        if parsed.kind == KIND_AGENT:
            return self._agent_admits(parsed.agent_id, None)
        if parsed.kind == KIND_AGENT_USER:
            return self._agent_admits(parsed.agent_id, parsed.user_id)
        return False

    def _string_clause(self, column: ColumnElement[str]) -> ColumnElement[bool]:
        clauses: list[ColumnElement[bool]] = []
        if self.everyone:
            clauses.append(column == ALL)
        if self.all_groups:
            clauses.append(column.op("~")(GROUP_SCOPE_SQL))
        elif self.group_ids:
            clauses.append(column.in_(sorted(f"group:{gid}" for gid in self.group_ids)))
        if self.user_id is not None and _parse_or_none(f"user:{self.user_id}") is not None:
            clauses.append(column == f"user:{self.user_id}")
        for agent_id, callers in self.agent_callers:
            if _parse_or_none(f"agent:{agent_id}") is None:
                continue
            clauses.append(column == f"agent:{agent_id}")
            if callers is None:
                clauses.append(column.like(f"agent:{_like_escape(agent_id)}/user:%", escape="\\"))
            elif callers:
                clauses.append(column.in_(sorted(f"agent:{agent_id}/user:{caller}" for caller in callers)))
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
        if self.user_id is not None:
            clauses.append(sa.and_(items.c.scope_kind == KIND_USER, items.c.scope_user_id == self.user_id))
        for agent_id, callers in self.agent_callers:
            clauses.append(sa.and_(items.c.scope_kind == KIND_AGENT, items.c.scope_agent_id == agent_id))
            on_agent = sa.and_(items.c.scope_kind == KIND_AGENT_USER, items.c.scope_agent_id == agent_id)
            if callers is None:
                clauses.append(on_agent)
            elif callers:
                clauses.append(sa.and_(on_agent, items.c.scope_user_id.in_(sorted(callers))))
        return sa.and_(sa.or_(*clauses) if clauses else sa.false(), visible(items))

    def revision_clause(self, revisions: sa.Table) -> ColumnElement[bool]:
        return sa.and_(self._string_clause(revisions.c.scope), visible(revisions))

    def proposal_clause(self, proposals: sa.Table) -> ColumnElement[bool]:
        scope = proposals.c.payload["scope"].astext
        if not (self.everyone and self.all_groups):
            return sa.and_(self._string_clause(scope), visible(proposals))
        suggested = sa.and_(
            scope == proposals.c.payload[SUGGESTED_SCOPE_KEY].astext,
            proposals.c.payload["admin_only"].as_boolean().is_(True),
        )
        return sa.and_(sa.or_(self._string_clause(scope), suggested), visible(proposals))

    def signal_clause(self, signals: sa.Table) -> ColumnElement[bool]:
        from src.repositories.memory_signals_pg import ROUTED_ORIGINS

        if self.personal_signals_of is not None:
            return sa.and_(signals.c.owner_user_id == self.personal_signals_of, visible(signals))
        if self.agent_signals_of is not None:
            return sa.and_(
                signals.c.origin.in_(AGENT_ROUTER_ORIGINS), signals.c.agent_id == self.agent_signals_of, visible(signals)
            )
        if not self.everyone:
            return sa.false()
        return sa.and_(signals.c.origin.notin_(ROUTED_ORIGINS), signals.c.owner_user_id.is_(None), visible(signals))
