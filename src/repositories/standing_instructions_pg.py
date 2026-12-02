from __future__ import annotations

from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine


class InstructionRefusal(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


_VIEW = (
    "SELECT i.id, i.agent_id, i.person_user_id, i.status, i.current_revision_id, i.shared_revision_id, "
    "i.created_at, i.updated_at, r.text AS text, r.source AS source, r.source_session_id, r.source_message_id, "
    "sr.text AS shared_text "
    "FROM standing_instructions i "
    "LEFT JOIN standing_instruction_revisions r ON r.id = i.current_revision_id "
    "LEFT JOIN standing_instruction_revisions sr ON sr.id = i.shared_revision_id "
)


def _view(row: Any) -> dict[str, Any]:
    out = dict(row)
    out["shared"] = out["shared_revision_id"] is not None
    out["shared_outdated"] = (
        out["shared_revision_id"] is not None and out["shared_revision_id"] != out["current_revision_id"]
    )
    return out


class StandingInstructionsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def _lock(self, conn: Connection, agent_id: str, person_user_id: str) -> None:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext('standing_instructions:' || CAST(:key AS TEXT)))"),
            {"key": f"{agent_id}:{person_user_id}"},
        )

    def _active_in(self, conn: Connection, agent_id: str, person_user_id: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            sa.text(
                _VIEW + "WHERE i.agent_id = :agent AND i.person_user_id = :person AND i.status = 'active' "
                "ORDER BY i.created_at, i.id"
            ),
            {"agent": agent_id, "person": person_user_id},
        ).mappings()
        return [_view(row) for row in rows]

    def _one_in(
        self, conn: Connection, agent_id: str, person_user_id: str, instruction_id: str
    ) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(_VIEW + "WHERE i.id = :id AND i.agent_id = :agent AND i.person_user_id = :person"),
                {"id": instruction_id, "agent": agent_id, "person": person_user_id},
            )
            .mappings()
            .first()
        )
        return _view(row) if row else None

    def _check_limits(
        self,
        active: list[dict[str, Any]],
        *,
        new_total: int,
        new_count: int,
        max_count: int,
        max_chars: int,
    ) -> None:
        old_total = sum(len(item["text"] or "") for item in active)
        if new_count > max_count and new_count > len(active):
            raise InstructionRefusal("too_many_instructions")
        if new_total > max_chars and new_total > old_total:
            raise InstructionRefusal("instructions_too_long")

    def _insert_revision(
        self,
        conn: Connection,
        *,
        instruction_id: str,
        previous_revision_id: str | None,
        action: str,
        text: str,
        source: str,
        created_by_user_id: str | None,
        source_session_id: str | None = None,
        source_message_id: str | None = None,
        span_start: int | None = None,
        span_end: int | None = None,
        legacy_rule_id: str | None = None,
    ) -> str:
        revision_id = f"sir_{uuid4().hex}"
        conn.execute(
            sa.text(
                "INSERT INTO standing_instruction_revisions "
                "(id, instruction_id, previous_revision_id, action, text, source, source_session_id, "
                "source_message_id, span_start, span_end, legacy_rule_id, created_by_user_id) "
                "VALUES (:id, :instruction, :previous, :action, :text, :source, :session, :message, :start, "
                ":end, :legacy, :by)"
            ),
            {
                "id": revision_id,
                "instruction": instruction_id,
                "previous": previous_revision_id,
                "action": action,
                "text": text,
                "source": source,
                "session": source_session_id,
                "message": source_message_id,
                "start": span_start,
                "end": span_end,
                "legacy": legacy_rule_id,
                "by": created_by_user_id,
            },
        )
        return revision_id

    def list_active(self, agent_id: str, person_user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return self._active_in(conn, agent_id, person_user_id)

    def get(self, agent_id: str, person_user_id: str, instruction_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return self._one_in(conn, agent_id, person_user_id, instruction_id)

    def shared_by_owner(self, agent_id: str, owner_user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT i.id, sr.id AS revision_id, sr.text AS text FROM standing_instructions i "
                    "JOIN standing_instruction_revisions sr ON sr.id = i.shared_revision_id "
                    "WHERE i.agent_id = :agent AND i.person_user_id = :owner AND i.status = 'active' "
                    "ORDER BY i.created_at, i.id"
                ),
                {"agent": agent_id, "owner": owner_user_id},
            ).mappings()
            return [dict(row) for row in rows]

    def add(
        self,
        *,
        agent_id: str,
        person_user_id: str,
        text: str,
        source: str,
        created_by_user_id: str | None,
        max_count: int,
        max_chars: int,
        source_session_id: str | None = None,
        source_message_id: str | None = None,
        span_start: int | None = None,
        span_end: int | None = None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            self._lock(conn, agent_id, person_user_id)
            active = self._active_in(conn, agent_id, person_user_id)
            total = sum(len(item["text"] or "") for item in active) + len(text)
            self._check_limits(
                active, new_total=total, new_count=len(active) + 1, max_count=max_count, max_chars=max_chars
            )
            instruction_id = f"si_{uuid4().hex}"
            conn.execute(
                sa.text(
                    "INSERT INTO standing_instructions (id, agent_id, person_user_id, status) "
                    "VALUES (:id, :agent, :person, 'active')"
                ),
                {"id": instruction_id, "agent": agent_id, "person": person_user_id},
            )
            revision_id = self._insert_revision(
                conn,
                instruction_id=instruction_id,
                previous_revision_id=None,
                action="add",
                text=text,
                source=source,
                created_by_user_id=created_by_user_id,
                source_session_id=source_session_id,
                source_message_id=source_message_id,
                span_start=span_start,
                span_end=span_end,
            )
            conn.execute(
                sa.text("UPDATE standing_instructions SET current_revision_id = :rev WHERE id = :id"),
                {"rev": revision_id, "id": instruction_id},
            )
            found = self._one_in(conn, agent_id, person_user_id, instruction_id)
        assert found is not None
        found["revision_id"] = revision_id
        return found

    def add_moved_on(self, conn: Connection, *, agent_id: str, person_user_id: str, text: str) -> str:
        self._lock(conn, agent_id, person_user_id)
        instruction_id = f"si_{uuid4().hex}"
        conn.execute(
            sa.text(
                "INSERT INTO standing_instructions (id, agent_id, person_user_id, status) "
                "VALUES (:id, :agent, :person, 'active')"
            ),
            {"id": instruction_id, "agent": agent_id, "person": person_user_id},
        )
        revision_id = self._insert_revision(
            conn,
            instruction_id=instruction_id,
            previous_revision_id=None,
            action="add",
            text=text,
            source="migration",
            created_by_user_id=person_user_id,
        )
        conn.execute(
            sa.text("UPDATE standing_instructions SET current_revision_id = :rev WHERE id = :id"),
            {"rev": revision_id, "id": instruction_id},
        )
        return instruction_id

    def update(
        self,
        *,
        agent_id: str,
        person_user_id: str,
        instruction_id: str,
        text: str,
        source: str,
        created_by_user_id: str | None,
        max_count: int,
        max_chars: int,
        source_session_id: str | None = None,
        source_message_id: str | None = None,
        span_start: int | None = None,
        span_end: int | None = None,
        expected_revision_id: str | None = None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            self._lock(conn, agent_id, person_user_id)
            active = self._active_in(conn, agent_id, person_user_id)
            current = next((item for item in active if item["id"] == instruction_id), None)
            if current is None:
                raise InstructionRefusal("instruction_not_found")
            if expected_revision_id is not None and current["current_revision_id"] != expected_revision_id:
                raise InstructionRefusal("revision_superseded")
            if current["text"] == text:
                current["revision_id"] = None
                return current
            total = sum(len(item["text"] or "") for item in active) - len(current["text"] or "") + len(text)
            self._check_limits(active, new_total=total, new_count=len(active), max_count=max_count, max_chars=max_chars)
            revision_id = self._insert_revision(
                conn,
                instruction_id=instruction_id,
                previous_revision_id=current["current_revision_id"],
                action="update",
                text=text,
                source=source,
                created_by_user_id=created_by_user_id,
                source_session_id=source_session_id,
                source_message_id=source_message_id,
                span_start=span_start,
                span_end=span_end,
            )
            conn.execute(
                sa.text(
                    "UPDATE standing_instructions SET current_revision_id = :rev, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id"
                ),
                {"rev": revision_id, "id": instruction_id},
            )
            found = self._one_in(conn, agent_id, person_user_id, instruction_id)
        assert found is not None
        found["revision_id"] = revision_id
        return found

    def remove(
        self,
        *,
        agent_id: str,
        person_user_id: str,
        instruction_id: str,
        source: str,
        created_by_user_id: str | None,
        source_session_id: str | None = None,
        source_message_id: str | None = None,
        span_start: int | None = None,
        span_end: int | None = None,
        legacy_rule_id: str | None = None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            self._lock(conn, agent_id, person_user_id)
            current = self._one_in(conn, agent_id, person_user_id, instruction_id)
            if current is None or current["status"] != "active":
                raise InstructionRefusal("instruction_not_found")
            revision_id = self._insert_revision(
                conn,
                instruction_id=instruction_id,
                previous_revision_id=current["current_revision_id"],
                action="remove",
                text=current["text"] or "",
                source=source,
                created_by_user_id=created_by_user_id,
                source_session_id=source_session_id,
                source_message_id=source_message_id,
                span_start=span_start,
                span_end=span_end,
                legacy_rule_id=legacy_rule_id,
            )
            conn.execute(
                sa.text(
                    "UPDATE standing_instructions SET status = 'removed', current_revision_id = :rev, "
                    "shared_revision_id = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"rev": revision_id, "id": instruction_id},
            )
        return {"instruction_id": instruction_id, "revision_id": revision_id, "text": current["text"]}

    def undo(
        self, *, agent_id: str, person_user_id: str, revision_id: str, max_count: int, max_chars: int
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            self._lock(conn, agent_id, person_user_id)
            revision = (
                conn.execute(
                    sa.text(
                        "SELECT r.id, r.instruction_id, r.previous_revision_id, r.action, r.source, r.undone_at "
                        "FROM standing_instruction_revisions r JOIN standing_instructions i "
                        "ON i.id = r.instruction_id "
                        "WHERE r.id = :id AND i.agent_id = :agent AND i.person_user_id = :person"
                    ),
                    {"id": revision_id, "agent": agent_id, "person": person_user_id},
                )
                .mappings()
                .first()
            )
            if revision is None:
                raise InstructionRefusal("revision_not_found")
            if revision["undone_at"] is not None:
                raise InstructionRefusal("already_undone")
            instruction = self._one_in(conn, agent_id, person_user_id, revision["instruction_id"])
            assert instruction is not None
            if instruction["current_revision_id"] != revision["id"]:
                raise InstructionRefusal("undo_superseded")
            previous = revision["previous_revision_id"]
            if revision["action"] == "remove":
                active = self._active_in(conn, agent_id, person_user_id)
                restored = (
                    conn.execute(
                        sa.text("SELECT text FROM standing_instruction_revisions WHERE id = :id"), {"id": previous}
                    ).scalar_one()
                    if previous
                    else ""
                )
                total = sum(len(item["text"] or "") for item in active) + len(restored)
                self._check_limits(
                    active, new_total=total, new_count=len(active) + 1, max_count=max_count, max_chars=max_chars
                )
                conn.execute(
                    sa.text(
                        "UPDATE standing_instructions SET status = 'active', current_revision_id = :prev, "
                        "updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                    ),
                    {"prev": previous, "id": instruction["id"]},
                )
            elif revision["action"] == "add":
                conn.execute(
                    sa.text(
                        "UPDATE standing_instructions SET status = 'removed', current_revision_id = NULL, "
                        "shared_revision_id = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                    ),
                    {"id": instruction["id"]},
                )
            else:
                active = self._active_in(conn, agent_id, person_user_id)
                restored = conn.execute(
                    sa.text("SELECT text FROM standing_instruction_revisions WHERE id = :id"), {"id": previous}
                ).scalar_one()
                total = sum(len(item["text"] or "") for item in active) - len(instruction["text"] or "") + len(restored)
                self._check_limits(
                    active, new_total=total, new_count=len(active), max_count=max_count, max_chars=max_chars
                )
                conn.execute(
                    sa.text(
                        "UPDATE standing_instructions SET current_revision_id = :prev, "
                        "shared_revision_id = CASE WHEN shared_revision_id = :rev THEN NULL ELSE shared_revision_id END, "
                        "updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                    ),
                    {"prev": previous, "rev": revision["id"], "id": instruction["id"]},
                )
            if revision["action"] == "remove" and revision["source"] == "migration":
                conn.execute(
                    sa.text("UPDATE standing_instructions SET legacy_rule_id = NULL WHERE id = :id"),
                    {"id": instruction["id"]},
                )
            conn.execute(
                sa.text("UPDATE standing_instruction_revisions SET undone_at = CURRENT_TIMESTAMP WHERE id = :id"),
                {"id": revision["id"]},
            )
            found = self._one_in(conn, agent_id, person_user_id, instruction["id"])
        assert found is not None
        return found

    def set_sharing(self, *, agent_id: str, person_user_id: str, instruction_id: str, shared: bool) -> dict[str, Any]:
        with self._engine.begin() as conn:
            self._lock(conn, agent_id, person_user_id)
            current = self._one_in(conn, agent_id, person_user_id, instruction_id)
            if current is None or current["status"] != "active":
                raise InstructionRefusal("instruction_not_found")
            conn.execute(
                sa.text(
                    "UPDATE standing_instructions SET shared_revision_id = :rev, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id"
                ),
                {"rev": current["current_revision_id"] if shared else None, "id": instruction_id},
            )
            found = self._one_in(conn, agent_id, person_user_id, instruction_id)
        assert found is not None
        return found

    def events_for_session(self, session_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT r.id AS revision_id, r.instruction_id, r.action, r.text, r.source_message_id, "
                    "r.created_at, r.undone_at, i.status, i.current_revision_id "
                    "FROM standing_instruction_revisions r JOIN standing_instructions i ON i.id = r.instruction_id "
                    "WHERE r.source_session_id = :session AND r.source_message_id IS NOT NULL "
                    "ORDER BY r.created_at, r.id"
                ),
                {"session": session_id},
            ).mappings()
            return [dict(row) for row in rows]

    def captured_in_message(self, session_id: str, message_id: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text(
                        "SELECT 1 FROM standing_instruction_revisions "
                        "WHERE source_session_id = :session AND source_message_id = :message LIMIT 1"
                    ),
                    {"session": session_id, "message": message_id},
                ).first()
                is not None
            )

    def _lineage_instruction(self, conn: Connection, person_user_id: str, rule_id: str | None) -> str | None:
        if not rule_id:
            return None
        row = conn.execute(
            sa.text(
                "SELECT i.id FROM standing_instructions i WHERE i.person_user_id = :person AND i.legacy_rule_id = :rule "
                "UNION SELECT r.instruction_id FROM standing_instruction_revisions r "
                "JOIN standing_instructions i2 ON i2.id = r.instruction_id "
                "WHERE i2.person_user_id = :person AND r.legacy_rule_id = :rule LIMIT 1"
            ),
            {"person": person_user_id, "rule": rule_id},
        ).first()
        return str(row[0]) if row else None

    def sync_legacy(self, *, agent_id: str, person_user_id: str, live_rules: list[dict[str, Any]]) -> dict[str, int]:
        added = updated = removed = 0
        live_ids = {str(rule["id"]) for rule in live_rules}
        with self._engine.begin() as conn:
            self._lock(conn, agent_id, person_user_id)
            for rule in sorted(live_rules, key=lambda item: int(item.get("version") or 0)):
                rule_id = str(rule["id"])
                if self._lineage_instruction(conn, person_user_id, rule_id) is not None:
                    continue
                text = str(rule["text"])
                replaces = str(rule["replaces_id"]) if rule.get("replaces_id") else None
                target_id = self._lineage_instruction(conn, person_user_id, replaces)
                if target_id is not None:
                    target = self._one_in(conn, agent_id, person_user_id, target_id)
                    if target is None or target["status"] != "active":
                        continue
                    current = (
                        conn.execute(
                            sa.text(
                                "SELECT legacy_rule_id, created_at FROM standing_instruction_revisions WHERE id = :id"
                            ),
                            {"id": target["current_revision_id"]},
                        )
                        .mappings()
                        .one()
                    )
                    decided = rule.get("decided_at") or rule.get("created_at")
                    legacy_is_newer = current["legacy_rule_id"] is not None or (
                        decided is not None and decided > current["created_at"]
                    )
                    if legacy_is_newer:
                        revision_id = self._insert_revision(
                            conn,
                            instruction_id=target_id,
                            previous_revision_id=target["current_revision_id"],
                            action="update",
                            text=text,
                            source="migration",
                            created_by_user_id=None,
                            legacy_rule_id=rule_id,
                        )
                        conn.execute(
                            sa.text(
                                "UPDATE standing_instructions SET current_revision_id = :rev, legacy_rule_id = :rule, "
                                "updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                            ),
                            {"rev": revision_id, "rule": rule_id, "id": target_id},
                        )
                        updated += 1
                    else:
                        conn.execute(
                            sa.text("UPDATE standing_instructions SET legacy_rule_id = :rule WHERE id = :id"),
                            {"rule": rule_id, "id": target_id},
                        )
                    continue
                instruction_id = f"si_{uuid4().hex}"
                conn.execute(
                    sa.text(
                        "INSERT INTO standing_instructions (id, agent_id, person_user_id, status, legacy_rule_id) "
                        "VALUES (:id, :agent, :person, 'active', :rule)"
                    ),
                    {"id": instruction_id, "agent": agent_id, "person": person_user_id, "rule": rule_id},
                )
                revision_id = self._insert_revision(
                    conn,
                    instruction_id=instruction_id,
                    previous_revision_id=None,
                    action="add",
                    text=text,
                    source="migration",
                    created_by_user_id=None,
                    legacy_rule_id=rule_id,
                )
                conn.execute(
                    sa.text("UPDATE standing_instructions SET current_revision_id = :rev WHERE id = :id"),
                    {"rev": revision_id, "id": instruction_id},
                )
                added += 1
            for item in self._active_in(conn, agent_id, person_user_id):
                tracked = conn.execute(
                    sa.text("SELECT legacy_rule_id FROM standing_instructions WHERE id = :id"), {"id": item["id"]}
                ).scalar_one()
                if tracked is None or tracked in live_ids:
                    continue
                current = (
                    conn.execute(
                        sa.text(
                            "SELECT legacy_rule_id, created_at FROM standing_instruction_revisions WHERE id = :id"
                        ),
                        {"id": item["current_revision_id"]},
                    )
                    .mappings()
                    .one()
                )
                superseded = conn.execute(
                    sa.text("SELECT superseded_at FROM personal_agent_rules WHERE id = :id"), {"id": tracked}
                ).scalar_one_or_none()
                legacy_is_newer = current["legacy_rule_id"] is not None or (
                    superseded is not None and superseded > current["created_at"]
                )
                if not legacy_is_newer:
                    conn.execute(
                        sa.text("UPDATE standing_instructions SET legacy_rule_id = NULL WHERE id = :id"),
                        {"id": item["id"]},
                    )
                    continue
                revision_id = self._insert_revision(
                    conn,
                    instruction_id=item["id"],
                    previous_revision_id=item["current_revision_id"],
                    action="remove",
                    text=item["text"] or "",
                    source="migration",
                    created_by_user_id=None,
                )
                conn.execute(
                    sa.text(
                        "UPDATE standing_instructions SET status = 'removed', current_revision_id = :rev, "
                        "shared_revision_id = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                    ),
                    {"rev": revision_id, "id": item["id"]},
                )
                removed += 1
        return {"added": added, "updated": updated, "removed": removed}
