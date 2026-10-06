from __future__ import annotations

from collections.abc import Iterable, Mapping

import sqlalchemy as sa
from sqlalchemy.engine import Engine

EACH_PERSON = "each_person"
OWNER = "owner"
OWNER_ONLY = "owner_only"
SIGN_IN_MODES = frozenset({EACH_PERSON, OWNER, OWNER_ONLY})


class AgentConnectionSignInsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def modes_for_agent(self, agent_id: str) -> dict[str, str]:
        return self.modes_for_agents([agent_id]).get(agent_id, {})

    def modes_for_agents(self, agent_ids: Iterable[str]) -> dict[str, dict[str, str]]:
        ids = list(agent_ids)
        if not ids:
            return {}
        out: dict[str, dict[str, str]] = {}
        with self._engine.connect() as conn:
            for agent_id, source_id, mode in conn.execute(
                sa.text(
                    "SELECT agent_id, source_id, mode FROM agent_connection_sign_ins "
                    "WHERE agent_id = ANY(:ids) ORDER BY agent_id, source_id"
                ),
                {"ids": ids},
            ):
                out.setdefault(agent_id, {})[source_id] = mode
        return out

    def delete_for_agent(self, agent_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM agent_connection_sign_ins WHERE agent_id = :a"), {"a": agent_id})

    def replace(self, agent_id: str, modes: Mapping[str, str], set_by: str) -> None:
        wanted = {sid: mode for sid, mode in modes.items() if mode != EACH_PERSON}
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM agent_connection_sign_ins WHERE agent_id = :a AND NOT (source_id = ANY(:keep))"),
                {"a": agent_id, "keep": sorted(wanted)},
            )
            for source_id, mode in sorted(wanted.items()):
                conn.execute(
                    sa.text(
                        "INSERT INTO agent_connection_sign_ins (agent_id, source_id, mode, set_by) "
                        "VALUES (:a, :s, :m, :by) "
                        "ON CONFLICT (agent_id, source_id) DO UPDATE SET mode = EXCLUDED.mode, "
                        "set_by = EXCLUDED.set_by, set_at = CURRENT_TIMESTAMP "
                        "WHERE agent_connection_sign_ins.mode <> EXCLUDED.mode"
                    ),
                    {"a": agent_id, "s": source_id, "m": mode, "by": set_by},
                )
