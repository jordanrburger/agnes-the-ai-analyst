from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


def _row(row: Any) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


class SharingRulesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def policy_get(self, owner_user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text("SELECT * FROM agent_exchange_policies WHERE owner_user_id = :o"),
                    {"o": owner_user_id},
                )
                .mappings()
                .first()
            )

    def policy_set(
        self,
        *,
        owner_user_id: str,
        agent_id: str,
        accept_from: str,
        allowed_emails: list[str],
        consult_agent_ids: list[str],
        rules: str,
        updated_by: str,
        approval: str | None = None,
    ) -> dict[str, Any]:
        approval_column, approval_value, approval_set = (
            (", approval", ", :approval", ", approval = :approval") if approval else ("", "", "")
        )
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO agent_exchange_policies (owner_user_id, agent_id, accept_from, allowed_emails, "
                        f"consult_agent_ids, rules, updated_by{approval_column}) VALUES (:o, :a, :f, "
                        f"CAST(:e AS jsonb), CAST(:c AS jsonb), :r, :u{approval_value}) ON CONFLICT (owner_user_id) "
                        "DO UPDATE SET agent_id = :a, accept_from = :f, allowed_emails = CAST(:e AS jsonb), "
                        f"consult_agent_ids = CAST(:c AS jsonb), rules = :r, updated_by = :u{approval_set}, "
                        "updated_at = now() RETURNING *"
                    ),
                    {
                        "o": owner_user_id,
                        "a": agent_id,
                        "f": accept_from,
                        "e": json.dumps(allowed_emails),
                        "c": json.dumps(consult_agent_ids),
                        "r": rules,
                        "u": updated_by,
                        "approval": approval,
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def policy_delete(self, owner_user_id: str) -> bool:
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text("DELETE FROM agent_exchange_policies WHERE owner_user_id = :o"), {"o": owner_user_id}
            )
        return bool(res.rowcount)
