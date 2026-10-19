from __future__ import annotations

from typing import Any

from src.corporate_memory.scope import MemoryReader, Scope


def _owner(agent: dict[str, Any]) -> str:
    return str(agent["owner_user_id"])


def notebook_scope(agent: dict[str, Any], caller_user_id: str) -> str:
    if agent.get("is_default"):
        return str(Scope.parse(f"user:{_owner(agent)}"))
    return str(Scope.parse(f"agent:{agent['id']}/user:{caller_user_id}"))


def notebook_reader(agent: dict[str, Any], caller_user_id: str, *, governance: bool = False) -> MemoryReader:
    caller = str(caller_user_id)
    if agent.get("is_default"):
        if caller == _owner(agent):
            return MemoryReader.notebook_of_user(caller)
        return MemoryReader(everyone=False)
    if caller == _owner(agent):
        return MemoryReader.notebook_of_agent(str(agent["id"]))
    if governance:
        return MemoryReader.agent_shared(str(agent["id"]))
    return MemoryReader.agent_run(str(agent["id"]), [caller])
