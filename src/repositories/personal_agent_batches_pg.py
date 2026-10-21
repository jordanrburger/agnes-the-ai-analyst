from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

OPEN_STATES = ("claimed", "running", "deferred")


def _decode(row: Any) -> dict[str, Any]:
    out = dict(row)
    for key in ("event_positions", "dispositions", "read_deps", "payload", "deps"):
        value = out.get(key)
        if isinstance(value, str):
            out[key] = json.loads(value)
    return out


class PersonalAgentBatchesPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def get(self, batch_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM personal_agent_batches WHERE id = :id"), {"id": batch_id})
                .mappings()
                .first()
            )
        return _decode(row) if row else None

    def open_for_user(self, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM personal_agent_batches WHERE user_id = :uid AND state IN :states"
                    ).bindparams(sa.bindparam("states", expanding=True)),
                    {"uid": user_id, "states": list(OPEN_STATES)},
                )
                .mappings()
                .first()
            )
        return _decode(row) if row else None

    def recent_for_user(self, user_id: str, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT * FROM personal_agent_batches WHERE user_id = :uid ORDER BY created_at DESC LIMIT :n"),
                {"uid": user_id, "n": int(limit)},
            ).mappings()
            return [_decode(row) for row in rows]

    def claim(
        self,
        batch_id: str,
        user_id: str,
        from_position: int,
        to_position: int,
        positions: list[int],
        *,
        retry_at: datetime | None = None,
        defer_reason: str | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "INSERT INTO personal_agent_batches "
                    "(id, user_id, from_position, to_position, event_positions, state, retry_at, defer_reason) "
                    "VALUES (:id, :uid, :from_p, :to_p, CAST(:positions AS jsonb), :state, :retry, :reason) "
                    "ON CONFLICT (user_id) WHERE state IN ('claimed', 'running', 'deferred') DO NOTHING"
                ),
                {
                    "id": batch_id,
                    "uid": user_id,
                    "from_p": int(from_position),
                    "to_p": int(to_position),
                    "positions": json.dumps([int(p) for p in positions]),
                    "state": "deferred" if defer_reason else "claimed",
                    "retry": retry_at,
                    "reason": defer_reason,
                },
            )
        return bool(result.rowcount)

    def set_job(self, batch_id: str, job_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE personal_agent_batches SET job_id = :job WHERE id = :id AND state <> 'done'"),
                {"id": batch_id, "job": job_id},
            )

    def reopen(self, batch_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE personal_agent_batches SET state = 'claimed', retry_at = NULL, defer_reason = NULL "
                    "WHERE id = :id AND state = 'deferred'"
                ),
                {"id": batch_id},
            )
        return bool(result.rowcount)

    def postpone(self, batch_id: str, *, retry_at: datetime, reason: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE personal_agent_batches SET retry_at = :retry, defer_reason = :reason "
                    "WHERE id = :id AND state = 'deferred'"
                ),
                {"id": batch_id, "retry": retry_at, "reason": reason},
            )
        return bool(result.rowcount)

    def clamp_retry(self, reason: str, latest: datetime) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE personal_agent_batches SET retry_at = :latest "
                    "WHERE state = 'deferred' AND defer_reason = :reason AND retry_at > :latest"
                ),
                {"reason": reason, "latest": latest},
            )
        return int(result.rowcount or 0)

    def take_over(self, batch_id: str, token: str, job_id: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE personal_agent_batches SET state = 'running', claim_token = :token, job_id = :job "
                        "WHERE id = :id AND state IN ('claimed', 'running') RETURNING *"
                    ),
                    {"id": batch_id, "token": token, "job": job_id},
                )
                .mappings()
                .first()
            )
            if row is not None:
                conn.execute(
                    sa.text(
                        "UPDATE personal_agent_intents SET state = 'dropped' WHERE batch_id = :id AND state = 'staged'"
                    ),
                    {"id": batch_id},
                )
        return _decode(row) if row else None

    def holds(self, conn: Connection, batch_id: str, token: str) -> bool:
        found = conn.execute(
            sa.text(
                "SELECT 1 FROM personal_agent_batches WHERE id = :id AND claim_token = :token AND state = 'running' "
                "FOR UPDATE"
            ),
            {"id": batch_id, "token": token},
        ).first()
        return found is not None

    def still_holds(self, batch_id: str, token: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text(
                        "SELECT 1 FROM personal_agent_batches "
                        "WHERE id = :id AND claim_token = :token AND state = 'running'"
                    ),
                    {"id": batch_id, "token": token},
                ).first()
                is not None
            )

    def set_run(self, batch_id: str, token: str, run_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE personal_agent_batches SET run_id = :run WHERE id = :id AND claim_token = :token "
                    "AND state = 'running'"
                ),
                {"id": batch_id, "token": token, "run": run_id},
            )
        return bool(result.rowcount)

    def append_read_deps(self, batch_id: str, dep: dict[str, Any]) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE personal_agent_batches SET read_deps = read_deps || CAST(:dep AS jsonb) WHERE id = :id"
                ),
                {"id": batch_id, "dep": json.dumps([dep])},
            )

    def stage_intent(
        self,
        batch_id: str,
        token: str,
        *,
        intent_id: str,
        kind: str,
        semantic_key: str,
        payload: dict[str, Any],
        deps: list[dict[str, Any]],
    ) -> bool:
        with self._engine.begin() as conn:
            if not self.holds(conn, batch_id, token):
                return False
            conn.execute(
                sa.text(
                    "INSERT INTO personal_agent_intents (id, batch_id, kind, semantic_key, payload, deps) "
                    "VALUES (:id, :batch, :kind, :key, CAST(:payload AS jsonb), CAST(:deps AS jsonb)) "
                    "ON CONFLICT (batch_id, kind, semantic_key) DO UPDATE "
                    "SET payload = EXCLUDED.payload, deps = EXCLUDED.deps, state = 'staged' "
                    "WHERE personal_agent_intents.state IN ('staged', 'dropped')"
                ),
                {
                    "id": intent_id,
                    "batch": batch_id,
                    "kind": kind,
                    "key": semantic_key,
                    "payload": json.dumps(payload),
                    "deps": json.dumps(deps),
                },
            )
        return True

    def list_intents(self, batch_id: str, states: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM personal_agent_intents WHERE batch_id = :batch"
        params: dict[str, Any] = {"batch": batch_id}
        if states:
            sql += " AND state IN :states"
        sql += " ORDER BY created_at, id"
        stmt = sa.text(sql)
        if states:
            stmt = stmt.bindparams(sa.bindparam("states", expanding=True))
            params["states"] = list(states)
        with self._engine.connect() as conn:
            return [_decode(row) for row in conn.execute(stmt, params).mappings()]

    def set_intent_state(self, conn: Connection, intent_ids: list[str], state: str) -> None:
        if not intent_ids:
            return
        conn.execute(
            sa.text("UPDATE personal_agent_intents SET state = :state WHERE id IN :ids").bindparams(
                sa.bindparam("ids", expanding=True)
            ),
            {"state": state, "ids": intent_ids},
        )

    def insert_outbox(
        self,
        conn: Connection,
        *,
        outbox_id: str,
        user_id: str,
        intent_id: str,
        text: str,
        url: str | None,
        importance: str,
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO personal_agent_outbox (id, user_id, intent_id, text, url, importance) "
                "VALUES (:id, :uid, :intent, :text, :url, :importance) ON CONFLICT (intent_id) DO NOTHING"
            ),
            {"id": outbox_id, "uid": user_id, "intent": intent_id, "text": text, "url": url, "importance": importance},
        )

    def insert_digest_item(
        self,
        conn: Connection,
        *,
        item_id: str,
        user_id: str,
        intent_id: str,
        artifact_id: str,
        event_id: str | None,
        summary: str,
        deps: list[dict[str, Any]],
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO personal_agent_digest_items (id, user_id, intent_id, artifact_id, event_id, summary, deps) "
                "VALUES (:id, :uid, :intent, :artifact, :event, :summary, CAST(:deps AS jsonb)) "
                "ON CONFLICT (intent_id) DO NOTHING"
            ),
            {
                "id": item_id,
                "uid": user_id,
                "intent": intent_id,
                "artifact": artifact_id,
                "event": event_id,
                "summary": summary,
                "deps": json.dumps(deps),
            },
        )

    def insert_note(
        self, conn: Connection, *, note_id: str, user_id: str, intent_id: str, text: str, deps: list[dict[str, Any]]
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO personal_agent_notes (id, user_id, intent_id, text, deps) "
                "VALUES (:id, :uid, :intent, :text, CAST(:deps AS jsonb)) ON CONFLICT (intent_id) DO NOTHING"
            ),
            {"id": note_id, "uid": user_id, "intent": intent_id, "text": text, "deps": json.dumps(deps)},
        )

    def recent_notes(self, user_id: str, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT * FROM personal_agent_notes WHERE user_id = :uid ORDER BY created_at DESC LIMIT :n"),
                {"uid": user_id, "n": int(limit)},
            ).mappings()
            return [_decode(row) for row in rows]

    def recent_messages(self, user_id: str, since: datetime, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT o.text, o.created_at, i.payload, i.deps, a.title AS artifact_title "
                    "FROM personal_agent_outbox o JOIN personal_agent_intents i ON i.id = o.intent_id "
                    "LEFT JOIN artifacts a ON a.id = i.payload->>'artifact_id' "
                    "WHERE o.user_id = :uid AND o.created_at >= :since AND i.kind = 'message' "
                    "AND o.inbox_state = 'sent' ORDER BY o.created_at DESC, o.id DESC LIMIT :n"
                ),
                {"uid": user_id, "since": since, "n": int(limit)},
            ).mappings()
            return [_decode(row) for row in rows]

    def finish(
        self,
        conn: Connection,
        batch_id: str,
        *,
        state: str,
        dispositions: dict[str, Any],
        retry_at: datetime | None,
        defer_reason: str | None,
        now: datetime,
        undecided_wakes: int,
    ) -> None:
        conn.execute(
            sa.text(
                "UPDATE personal_agent_batches SET state = :state, dispositions = CAST(:disp AS jsonb), "
                "retry_at = :retry, defer_reason = :reason, finished_at = :now, undecided_wakes = :undecided "
                "WHERE id = :id"
            ),
            {
                "id": batch_id,
                "state": state,
                "disp": json.dumps(dispositions),
                "retry": retry_at,
                "reason": defer_reason,
                "now": now if state == "done" else None,
                "undecided": int(undecided_wakes),
            },
        )

    def advance_checkpoint(self, conn: Connection, user_id: str, position: int) -> None:
        conn.execute(
            sa.text(
                "UPDATE personal_agents SET checkpoint_position = GREATEST(checkpoint_position, :pos), "
                "updated_at = CURRENT_TIMESTAMP WHERE user_id = :uid"
            ),
            {"uid": user_id, "pos": int(position)},
        )

    def advance_checkpoint_direct(self, user_id: str, position: int) -> None:
        with self._engine.begin() as conn:
            self.advance_checkpoint(conn, user_id, position)

    def record_wake_start(self, user_id: str, batch_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("INSERT INTO personal_agent_wake_starts (id, user_id, batch_id) VALUES (:id, :uid, :batch)"),
                {"id": f"paw_{uuid4().hex}", "uid": user_id, "batch": batch_id},
            )

    def wake_starts_since(self, user_id: str, since: datetime) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "SELECT COUNT(*) FROM personal_agent_wake_starts WHERE user_id = :uid AND started_at >= :since"
                    ),
                    {"uid": user_id, "since": since},
                ).scalar_one()
            )

    def in_flight_count(self) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT COUNT(*) FROM personal_agent_batches WHERE state IN ('claimed', 'running')")
                ).scalar_one()
            )

    def deferred_ready(self, now: datetime, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM personal_agent_batches WHERE state = 'deferred' "
                    "AND (retry_at IS NULL OR retry_at <= :now) ORDER BY created_at LIMIT :n"
                ),
                {"now": now, "n": int(limit)},
            ).mappings()
            return [_decode(row) for row in rows]

    def stranded(self, older_than: datetime, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT b.* FROM personal_agent_batches b LEFT JOIN jobs j ON j.id = b.job_id "
                    "WHERE b.state IN ('claimed', 'running') AND b.created_at < :older "
                    "AND (j.id IS NULL OR j.status NOT IN ('queued', 'running')) ORDER BY b.created_at LIMIT :n"
                ),
                {"older": older_than, "n": int(limit)},
            ).mappings()
            return [_decode(row) for row in rows]

    def defer(self, batch_id: str, *, retry_at: datetime | None, reason: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE personal_agent_batches SET state = 'deferred', retry_at = :retry, defer_reason = :reason, "
                    "claim_token = NULL WHERE id = :id AND state IN ('claimed', 'running')"
                ),
                {"id": batch_id, "retry": retry_at, "reason": reason},
            )
        return bool(result.rowcount)

    def get_outbox(self, outbox_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM personal_agent_outbox WHERE id = :id"), {"id": outbox_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def outbox_intent(self, outbox_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT i.* FROM personal_agent_intents i JOIN personal_agent_outbox o ON o.intent_id = i.id "
                        "WHERE o.id = :id"
                    ),
                    {"id": outbox_id},
                )
                .mappings()
                .first()
            )
        return _decode(row) if row else None

    def pending_outbox_ids(self, limit: int) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id FROM personal_agent_outbox WHERE inbox_state IN ('pending', 'uncertain') "
                    "OR (inbox_state = 'sent' AND (slack_state = 'pending' OR telegram_state = 'pending')) "
                    "ORDER BY created_at LIMIT :n"
                ),
                {"n": int(limit)},
            )
            return [str(row[0]) for row in rows]

    def set_conversation_target(self, outbox_id: str, session_id: str, client_msg_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE personal_agent_outbox SET target_session_id = :sid, target_client_msg_id = :key "
                    "WHERE id = :id AND target_session_id IS NULL AND inbox_state = 'pending'"
                ),
                {"id": outbox_id, "sid": session_id, "key": client_msg_id},
            )
        return bool(result.rowcount)

    def claim_destination(self, outbox_id: str, destination: str, from_state: str, to_state: str) -> bool:
        column = {"inbox": "inbox_state", "slack": "slack_state", "telegram": "telegram_state"}[destination]
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(f"UPDATE personal_agent_outbox SET {column} = :to WHERE id = :id AND {column} = :from"),
                {"id": outbox_id, "to": to_state, "from": from_state},
            )
        return bool(result.rowcount)

    def claim_destination_on(
        self, conn: Connection, outbox_id: str, destination: str, from_state: str, to_state: str
    ) -> bool:
        column = {"inbox": "inbox_state", "slack": "slack_state", "telegram": "telegram_state"}[destination]
        result = conn.execute(
            sa.text(f"UPDATE personal_agent_outbox SET {column} = :to WHERE id = :id AND {column} = :from"),
            {"id": outbox_id, "to": to_state, "from": from_state},
        )
        return bool(result.rowcount)

    def set_destination_on(self, conn: Connection, outbox_id: str, destination: str, state: str) -> None:
        column = {"inbox": "inbox_state", "slack": "slack_state", "telegram": "telegram_state"}[destination]
        conn.execute(
            sa.text(f"UPDATE personal_agent_outbox SET {column} = :state WHERE id = :id"),
            {"id": outbox_id, "state": state},
        )

    def set_destination(self, outbox_id: str, destination: str, state: str) -> None:
        column = {"inbox": "inbox_state", "slack": "slack_state", "telegram": "telegram_state"}[destination]
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(f"UPDATE personal_agent_outbox SET {column} = :state WHERE id = :id"),
                {"id": outbox_id, "state": state},
            )

    def inbox_stored(self, user_id: str, event_key: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text("SELECT 1 FROM notifications WHERE user_id = :uid AND event_key = :key"),
                    {"uid": user_id, "key": event_key},
                ).first()
                is not None
            )
