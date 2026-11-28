from __future__ import annotations

from dataclasses import dataclass
from typing import Any

MAX_CHAIN_SESSIONS = 12
NOBODY: frozenset[str] = frozenset()


@dataclass(frozen=True)
class SessionReaders:
    session_id: str


@dataclass(frozen=True)
class AgentOwner:
    agent_id: str


@dataclass(frozen=True)
class BrowserReader:
    user: dict[str, Any]


def agent_owners(agent_ids: set[str]) -> frozenset[str]:
    from src.repositories import agents_repo

    rows = agents_repo().get_by_ids(sorted(agent_ids), include_managed=True)
    owners = {str((rows.get(agent_id) or {}).get("owner_user_id") or "") for agent_id in agent_ids}
    return NOBODY if "" in owners else frozenset(owners)


def session_readers(session_id: str | None) -> frozenset[str]:
    from src.request_memo import memoized

    if not session_id:
        return NOBODY
    return memoized(("artifact_session_readers", session_id), lambda: _walk(str(session_id)))


def _walk(start: str) -> frozenset[str]:
    from src.repositories import chat_session_repo, users_repo

    people: set[str] = set()
    agents: set[str] = set()
    seen: set[str] = set()
    pending = [start]
    while pending:
        session_id = pending.pop()
        if session_id in seen:
            continue
        if len(seen) >= MAX_CHAIN_SESSIONS:
            return NOBODY
        seen.add(session_id)
        session = chat_session_repo().get_session(session_id)
        person = users_repo().get_by_email(session.user_email) if session is not None else None
        if session is None or person is None:
            return NOBODY
        people.add(str(person["id"]))
        if session.agent_id:
            agents.add(str(session.agent_id))
        if session.delegated_from:
            pending.append(str(session.delegated_from))
    owners = agent_owners(agents)
    if agents and not owners:
        return NOBODY
    return frozenset(people) | owners
