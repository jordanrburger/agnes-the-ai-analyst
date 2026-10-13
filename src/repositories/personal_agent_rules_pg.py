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
                "SELECT * FROM personal_agent_rules WHERE user_id = :uid AND superseded_at IS NULL "
                "AND state = 'active' ORDER BY version"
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

    def proposed(self, user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM personal_agent_rules WHERE user_id = :uid AND state = 'proposed' ORDER BY version"
                ),
                {"uid": user_id},
            ).mappings()
            return [dict(row) for row in rows]

    def _lock(self, conn: Connection, user_id: str) -> None:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext('personal_agent_rules:' || CAST(:uid AS TEXT)))"),
            {"uid": user_id},
        )

    def _next_version(self, conn: Connection, user_id: str) -> int:
        return int(
            conn.execute(
                sa.text("SELECT COALESCE(MAX(version), 0) + 1 FROM personal_agent_rules WHERE user_id = :uid"),
                {"uid": user_id},
            ).scalar_one()
        )

    def _pending_count(self, conn: Connection, user_id: str) -> int:
        return int(
            conn.execute(
                sa.text("SELECT COUNT(*) FROM personal_agent_rules WHERE user_id = :uid AND state = 'proposed'"),
                {"uid": user_id},
            ).scalar_one()
        )

    def _insert_proposal(
        self,
        conn: Connection,
        *,
        rule_id: str,
        user_id: str,
        text: str,
        source_message_id: str,
        action: str,
        replaces: str | None,
        max_pending: int,
    ) -> dict[str, Any]:
        if self._pending_count(conn, user_id) >= max_pending:
            raise RuleRefusal("too_many_pending_rules")
        row = (
            conn.execute(
                sa.text(
                    "INSERT INTO personal_agent_rules "
                    "(id, user_id, version, text, source_message_id, state, action, replaces_id) "
                    "VALUES (:id, :uid, :version, :text, :source, 'proposed', :action, :replaces) RETURNING *"
                ),
                {
                    "id": rule_id,
                    "uid": user_id,
                    "version": self._next_version(conn, user_id),
                    "text": text,
                    "source": source_message_id,
                    "action": action,
                    "replaces": replaces,
                },
            )
            .mappings()
            .one()
        )
        return dict(row)

    def propose(
        self,
        *,
        rule_id: str,
        user_id: str,
        text: str,
        source_message_id: str,
        replaces: str | None,
        max_chars: int,
        max_pending: int,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            self._lock(conn, user_id)
            live = self._live_in(conn, user_id)
            if replaces is not None and not any(rule["id"] == replaces for rule in live):
                raise RuleRefusal("rule_not_found")
            kept = sum(len(rule["text"]) for rule in live if rule["id"] != replaces)
            if kept + len(text) > max_chars:
                raise RuleRefusal("rules_too_long")
            return self._insert_proposal(
                conn,
                rule_id=rule_id,
                user_id=user_id,
                text=text,
                source_message_id=source_message_id,
                action="set",
                replaces=replaces,
                max_pending=max_pending,
            )

    def propose_removal(
        self, *, rule_id: str, user_id: str, target_id: str, source_message_id: str, max_pending: int
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            self._lock(conn, user_id)
            target = next((rule for rule in self._live_in(conn, user_id) if rule["id"] == target_id), None)
            if target is None:
                raise RuleRefusal("rule_not_found")
            existing = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM personal_agent_rules WHERE user_id = :uid AND state = 'proposed' "
                        "AND action = 'remove' AND replaces_id = :target"
                    ),
                    {"uid": user_id, "target": target_id},
                )
                .mappings()
                .first()
            )
            if existing is not None:
                return dict(existing)
            return self._insert_proposal(
                conn,
                rule_id=rule_id,
                user_id=user_id,
                text=target["text"],
                source_message_id=source_message_id,
                action="remove",
                replaces=target_id,
                max_pending=max_pending,
            )

    def confirm(self, user_id: str, rule_id: str, max_chars: int) -> dict[str, Any]:
        with self._engine.begin() as conn:
            self._lock(conn, user_id)
            proposal = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM personal_agent_rules WHERE id = :id AND user_id = :uid AND state = 'proposed'"
                    ),
                    {"id": rule_id, "uid": user_id},
                )
                .mappings()
                .first()
            )
            if proposal is None:
                raise RuleRefusal("rule_not_found")
            live = self._live_in(conn, user_id)
            target = proposal["replaces_id"]
            if target is not None and not any(rule["id"] == target for rule in live):
                raise RuleRefusal("rule_not_found")
            if proposal["action"] == "set":
                kept = sum(len(rule["text"]) for rule in live if rule["id"] != target)
                if kept + len(proposal["text"]) > max_chars:
                    raise RuleRefusal("rules_too_long")
            if target is not None:
                conn.execute(
                    sa.text("UPDATE personal_agent_rules SET superseded_at = CURRENT_TIMESTAMP WHERE id = :id"),
                    {"id": target},
                )
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE personal_agent_rules SET state = :state, decided_at = CURRENT_TIMESTAMP "
                        "WHERE id = :id RETURNING *"
                    ),
                    {"id": rule_id, "state": "active" if proposal["action"] == "set" else "applied"},
                )
                .mappings()
                .one()
            )
        return dict(row)

    def reject(self, user_id: str, rule_id: str) -> bool:
        with self._engine.begin() as conn:
            self._lock(conn, user_id)
            result = conn.execute(
                sa.text(
                    "UPDATE personal_agent_rules SET state = 'rejected', decided_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id AND user_id = :uid AND state = 'proposed'"
                ),
                {"id": rule_id, "uid": user_id},
            )
        return bool(result.rowcount)
