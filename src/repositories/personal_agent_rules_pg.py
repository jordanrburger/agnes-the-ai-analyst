from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine


class RuleRefusal(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class PersonalAgentRulesPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def _live_in(self, conn: Connection, user_id: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            sa.text(
                "SELECT * FROM personal_agent_rules WHERE user_id = :uid AND superseded_at IS NULL ORDER BY version"
            ),
            {"uid": user_id},
        ).mappings()
        return [dict(row) for row in rows]

    def live(self, user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return self._live_in(conn, user_id)

    def get(self, user_id: str, rule_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM personal_agent_rules WHERE user_id = :uid AND id = :id"),
                    {"uid": user_id, "id": rule_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def add(
        self,
        *,
        rule_id: str,
        user_id: str,
        text: str,
        source_message_id: str,
        replaces: str | None,
        max_chars: int,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext('personal_agent_rules:' || CAST(:uid AS TEXT)))"),
                {"uid": user_id},
            )
            live = self._live_in(conn, user_id)
            if replaces is not None and not any(rule["id"] == replaces for rule in live):
                raise RuleRefusal("rule_not_found")
            kept = sum(len(rule["text"]) for rule in live if rule["id"] != replaces)
            if kept + len(text) > max_chars:
                raise RuleRefusal("rules_too_long")
            version = int(
                conn.execute(
                    sa.text("SELECT COALESCE(MAX(version), 0) + 1 FROM personal_agent_rules WHERE user_id = :uid"),
                    {"uid": user_id},
                ).scalar_one()
            )
            if replaces is not None:
                conn.execute(
                    sa.text("UPDATE personal_agent_rules SET superseded_at = CURRENT_TIMESTAMP WHERE id = :id"),
                    {"id": replaces},
                )
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO personal_agent_rules (id, user_id, version, text, source_message_id) "
                        "VALUES (:id, :uid, :version, :text, :source) RETURNING *"
                    ),
                    {"id": rule_id, "uid": user_id, "version": version, "text": text, "source": source_message_id},
                )
                .mappings()
                .one()
            )
        return dict(row)

    def remove(self, user_id: str, rule_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE personal_agent_rules SET superseded_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id AND user_id = :uid AND superseded_at IS NULL"
                ),
                {"id": rule_id, "uid": user_id},
            )
        return bool(result.rowcount)
