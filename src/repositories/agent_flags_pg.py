from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from collections.abc import Mapping, Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_COLUMNS = (
    "id, agent_id, flag_key, kind, title, body, link, document_number, report, line, report_label, documents, "
    "amounts, check_label, period, blocks_close, action_label, action_link, entity, entity_label, recipient_user_id, "
    "recipient_group_id, raised_for_user_id, run_id, session_id, created_at, updated_at, resolved_at, resolution, "
    "resolved_by_user_id, last_dismissal"
)
CONTENT_FIELDS = (
    "kind",
    "title",
    "body",
    "link",
    "document_number",
    "report",
    "line",
    "report_label",
    "documents",
    "amounts",
    "check_label",
    "period",
    "blocks_close",
    "action_label",
    "action_link",
    "entity",
    "entity_label",
    "recipient_user_id",
    "recipient_group_id",
)
STATES = ("open", "resolved", "all")


def _json(value: Any) -> str | None:
    return None if value is None else json.dumps(value)


class AgentFlagsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def get(self, flag_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return self.get_on(conn, flag_id)

    def get_on(self, conn: Connection, flag_id: str, *, lock: bool = False) -> dict[str, Any] | None:
        suffix = " FOR UPDATE" if lock else ""
        row = (
            conn.execute(sa.text(f"SELECT {_COLUMNS} FROM agent_flags WHERE id = :id{suffix}"), {"id": flag_id})
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def get_by_key(self, agent_id: str, flag_key: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return self.get_by_key_on(conn, agent_id, flag_key)

    def get_by_key_on(
        self, conn: Connection, agent_id: str, flag_key: str, *, lock: bool = False
    ) -> dict[str, Any] | None:
        suffix = " FOR UPDATE" if lock else ""
        row = (
            conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM agent_flags WHERE agent_id = :a AND flag_key = :k{suffix}"),
                {"a": agent_id, "k": flag_key},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def lock_key_on(self, conn: Connection, agent_id: str, flag_key: str) -> None:
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"agent_flags:{agent_id}:{flag_key}"})

    def raise_on(
        self,
        conn: Connection,
        *,
        before: Mapping[str, Any] | None,
        agent_id: str,
        flag_key: str,
        fields: Mapping[str, Any],
        raised_for_user_id: str,
        run_id: str | None,
        session_id: str | None,
    ) -> tuple[dict[str, Any], str]:
        params = {k: fields.get(k) for k in CONTENT_FIELDS}
        params["blocks_close"] = bool(params["blocks_close"])
        stored = {**params, "documents": _json(params["documents"]), "amounts": _json(params["amounts"])}
        run = {"u": raised_for_user_id, "r": run_id, "s": session_id}
        if before is None:
            flag_id = f"flag_{uuid.uuid4().hex[:20]}"
            conn.execute(
                sa.text(
                    "INSERT INTO agent_flags (id, agent_id, flag_key, kind, title, body, link, document_number, "
                    "report, line, report_label, documents, amounts, check_label, period, blocks_close, "
                    "action_label, action_link, entity, entity_label, recipient_user_id, recipient_group_id, "
                    "raised_for_user_id, run_id, session_id) "
                    "VALUES (:id, :a, :k, :kind, :title, :body, :link, :document_number, :report, :line, "
                    ":report_label, CAST(:documents AS jsonb), CAST(:amounts AS jsonb), :check_label, :period, "
                    ":blocks_close, :action_label, :action_link, :entity, :entity_label, :recipient_user_id, :recipient_group_id, "
                    ":u, :r, :s)"
                ),
                {"id": flag_id, "a": agent_id, "k": flag_key, **stored, **run},
            )
            outcome = "created"
        else:
            flag_id = str(before["id"])
            reopened = before["resolved_at"] is not None
            same = all(before[k] == params[k] for k in CONTENT_FIELDS)
            if not reopened and same:
                return dict(before), "unchanged"
            if reopened and same and before.get("resolved_by_user_id"):
                return dict(before), "kept_dismissed"
            conn.execute(
                sa.text(
                    "UPDATE agent_flags SET kind = :kind, title = :title, body = :body, link = :link, "
                    "document_number = :document_number, report = :report, line = :line, "
                    "report_label = :report_label, documents = CAST(:documents AS jsonb), "
                    "amounts = CAST(:amounts AS jsonb), check_label = :check_label, period = :period, "
                    "blocks_close = :blocks_close, action_label = :action_label, action_link = :action_link, "
                    "entity = :entity, entity_label = :entity_label, "
                    "recipient_user_id = :recipient_user_id, recipient_group_id = :recipient_group_id, "
                    "raised_for_user_id = :u, run_id = :r, session_id = :s, updated_at = now(), "
                    "resolved_at = NULL, resolution = NULL, resolved_by_user_id = NULL WHERE id = :id"
                ),
                {"id": flag_id, **stored, **run},
            )
            outcome = "reopened" if reopened else "updated"
        row = self.get_on(conn, flag_id)
        assert row is not None
        return row, outcome

    def resolve_on(
        self, conn: Connection, flag_id: str, resolution: str, by_user_id: str | None
    ) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    "UPDATE agent_flags SET resolved_at = now(), updated_at = now(), resolution = :res, "
                    "resolved_by_user_id = :by, last_dismissal = NULL "
                    f"WHERE id = :id AND resolved_at IS NULL RETURNING {_COLUMNS}"
                ),
                {"id": flag_id, "res": resolution, "by": by_user_id},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def dismiss_on(self, conn: Connection, flag_id: str, reason: str, by_user_id: str) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    "UPDATE agent_flags SET resolved_at = now(), updated_at = now(), resolution = :res, "
                    "resolved_by_user_id = :by, last_dismissal = CAST(:last AS jsonb) "
                    f"WHERE id = :id AND resolved_at IS NULL RETURNING {_COLUMNS}"
                ),
                {
                    "id": flag_id,
                    "res": reason,
                    "by": by_user_id,
                    "last": _json(
                        {"by": by_user_id, "reason": reason, "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}
                    ),
                },
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def clear_dismissal_on(self, conn: Connection, flag_id: str, resolution: str) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    "UPDATE agent_flags SET resolution = :res, resolved_by_user_id = NULL, last_dismissal = NULL, "
                    f"updated_at = now() WHERE id = :id AND resolved_at IS NOT NULL RETURNING {_COLUMNS}"
                ),
                {"id": flag_id, "res": resolution},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def undo_dismiss_on(self, conn: Connection, flag_id: str, by_user_id: str) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    "UPDATE agent_flags SET resolved_at = NULL, resolution = NULL, resolved_by_user_id = NULL, "
                    "last_dismissal = NULL, updated_at = now() "
                    f"WHERE id = :id AND resolved_at IS NOT NULL AND resolved_by_user_id = :by RETURNING {_COLUMNS}"
                ),
                {"id": flag_id, "by": by_user_id},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def resolve_open_on(
        self,
        conn: Connection,
        resolution: str,
        *,
        agent_id: str | None = None,
        recipient_group_id: str | None = None,
    ) -> list[str]:
        if agent_id is None and recipient_group_id is None:
            return []
        column, value = ("agent_id", agent_id) if agent_id is not None else ("recipient_group_id", recipient_group_id)
        rows = conn.execute(
            sa.text(
                "UPDATE agent_flags SET resolved_at = now(), updated_at = now(), resolution = :res "
                f"WHERE {column} = :v AND resolved_at IS NULL RETURNING id"
            ),
            {"v": value, "res": resolution},
        ).all()
        return [str(r[0]) for r in rows]

    def list_visible(
        self,
        *,
        user_id: str,
        group_ids: Sequence[str],
        owned_agent_ids: Sequence[str],
        agent_id: str | None = None,
        report: str | None = None,
        state: str = "open",
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        audience = ["recipient_user_id = :u", "raised_for_user_id = :u"]
        params: dict[str, Any] = {"u": user_id, "limit": limit, "offset": offset}
        if group_ids:
            audience.append("recipient_group_id IN :groups")
            params["groups"] = list(group_ids)
        if owned_agent_ids:
            audience.append("agent_id IN :owned")
            params["owned"] = list(owned_agent_ids)
        where = [f"({' OR '.join(audience)})"]
        if agent_id:
            where.append("agent_id = :agent")
            params["agent"] = agent_id
        if report:
            where.append("report = :report")
            params["report"] = report
        if state == "open":
            where.append("resolved_at IS NULL")
        elif state == "resolved":
            where.append("resolved_at IS NOT NULL")
        stmt = sa.text(
            f"SELECT {_COLUMNS} FROM agent_flags WHERE {' AND '.join(where)} "
            "ORDER BY (resolved_at IS NULL) DESC, updated_at DESC, id DESC LIMIT :limit OFFSET :offset"
        )
        if group_ids:
            stmt = stmt.bindparams(sa.bindparam("groups", expanding=True))
        if owned_agent_ids:
            stmt = stmt.bindparams(sa.bindparam("owned", expanding=True))
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt, params).mappings()]
