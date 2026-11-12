from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, datetime
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

CLAIMED_DISPOSITIONS = ("messaged", "digest", "unimportant", "inaccessible")
COUNTED_DISPOSITIONS = ("unimportant", "inaccessible")


def _decode(row: Any) -> dict[str, Any]:
    out = dict(row)
    value = out.get("deps")
    if isinstance(value, str):
        out["deps"] = json.loads(value)
    return out


class PersonalAgentDigestsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def record_dispositions(self, conn: Connection, user_id: str, batch_id: str, dispositions: dict[int, str]) -> int:
        terminal = {int(p): v for p, v in dispositions.items() if v in CLAIMED_DISPOSITIONS}
        if not terminal:
            return 0
        known = {
            int(position): str(event_id)
            for position, event_id in conn.execute(
                sa.text("SELECT position, event_id FROM artifact_events WHERE position IN :positions").bindparams(
                    sa.bindparam("positions", expanding=True)
                ),
                {"positions": list(terminal)},
            )
        }
        written = 0
        for position, disposition in terminal.items():
            event_id = known.get(position)
            if event_id is None:
                event_id = f"gone:{batch_id}:{position}"
                disposition = "inaccessible"
            result = conn.execute(
                sa.text(
                    "INSERT INTO personal_agent_dispositions (id, user_id, batch_id, event_id, disposition) "
                    "VALUES (:id, :uid, :batch, :event, :disposition) ON CONFLICT (batch_id, event_id) DO NOTHING"
                ),
                {
                    "id": f"pds_{uuid4().hex}",
                    "uid": user_id,
                    "batch": batch_id,
                    "event": event_id,
                    "disposition": disposition,
                },
            )
            written += int(result.rowcount)
        return written

    def lock_user(self, conn: Connection, user_id: str) -> None:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext('personal_agent_digest:' || CAST(:uid AS TEXT)))"),
            {"uid": user_id},
        )

    def schedule_inputs(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT a.user_id, s.digest_local_time, s.timezone FROM personal_agents a "
                    "LEFT JOIN personal_agent_settings s ON s.user_id = a.user_id "
                    "WHERE a.state = 'active' ORDER BY a.user_id"
                )
            ).mappings()
            return [dict(row) for row in rows]

    def digested_since(self, since: date) -> set[tuple[str, date]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT user_id, local_date FROM personal_agent_digests WHERE local_date >= :since"),
                {"since": since},
            )
            return {(str(row[0]), row[1]) for row in rows}

    def get(self, digest_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM personal_agent_digests WHERE id = :id"), {"id": digest_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def get_for_day(self, user_id: str, local_date: date) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM personal_agent_digests WHERE user_id = :uid AND local_date = :d"),
                    {"uid": user_id, "d": local_date},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def recent(self, user_id: str, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM personal_agent_digests WHERE user_id = :uid AND state IN ('ready', 'delivered') "
                    "ORDER BY local_date DESC LIMIT :n"
                ),
                {"uid": user_id, "n": int(limit)},
            ).mappings()
            return [dict(row) for row in rows]

    def claim(
        self,
        *,
        digest_id: str,
        user_id: str,
        local_date: date,
        timezone: str,
        cutoff_at: datetime,
        claim_token: str,
        outbox_id: str,
        url: str,
        make_text: Callable[[int, dict[str, int]], str],
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            self.lock_user(conn, user_id)
            existing = (
                conn.execute(
                    sa.text("SELECT * FROM personal_agent_digests WHERE user_id = :uid AND local_date = :d"),
                    {"uid": user_id, "d": local_date},
                )
                .mappings()
                .first()
            )
            if existing is not None:
                return {"digest": dict(existing), "created": False}
            conn.execute(
                sa.text(
                    "INSERT INTO personal_agent_digests "
                    "(id, user_id, local_date, timezone, cutoff_at, state, claim_token) "
                    "VALUES (:id, :uid, :d, :tz, :cutoff, 'composing', :token)"
                ),
                {
                    "id": digest_id,
                    "uid": user_id,
                    "d": local_date,
                    "tz": timezone,
                    "cutoff": cutoff_at,
                    "token": claim_token,
                },
            )
            items = conn.execute(
                sa.text(
                    "UPDATE personal_agent_digest_items SET state = 'claimed', digest_id = :id "
                    "WHERE user_id = :uid AND state = 'pending' AND created_at <= :cutoff"
                ),
                {"id": digest_id, "uid": user_id, "cutoff": cutoff_at},
            ).rowcount
            counts: dict[str, int] = {}
            rows = conn.execute(
                sa.text(
                    "UPDATE personal_agent_dispositions SET digest_id = :id "
                    "WHERE user_id = :uid AND digest_id IS NULL AND recorded_at <= :cutoff RETURNING disposition"
                ),
                {"id": digest_id, "uid": user_id, "cutoff": cutoff_at},
            )
            for (disposition,) in rows:
                counts[str(disposition)] = counts.get(str(disposition), 0) + 1
            counted = sum(counts.get(name, 0) for name in COUNTED_DISPOSITIONS)
            if int(items) + counted == 0:
                conn.execute(
                    sa.text("UPDATE personal_agent_digests SET state = 'empty' WHERE id = :id"), {"id": digest_id}
                )
            else:
                conn.execute(
                    sa.text("UPDATE personal_agent_digests SET state = 'ready' WHERE id = :id"), {"id": digest_id}
                )
                conn.execute(
                    sa.text(
                        "INSERT INTO personal_agent_outbox (id, user_id, digest_id, text, url, importance) "
                        "VALUES (:id, :uid, :digest, :text, :url, 'normal')"
                    ),
                    {
                        "id": outbox_id,
                        "uid": user_id,
                        "digest": digest_id,
                        "text": make_text(int(items), counts),
                        "url": url,
                    },
                )
            row = (
                conn.execute(sa.text("SELECT * FROM personal_agent_digests WHERE id = :id"), {"id": digest_id})
                .mappings()
                .one()
            )
            return {"digest": dict(row), "created": True, "items": int(items), "counts": counts}

    def outbox_for_digest(self, digest_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM personal_agent_outbox WHERE digest_id = :id"), {"id": digest_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def mark_delivered(self, digest_id: str, now: datetime) -> None:
        with self._engine.begin() as conn:
            self.mark_delivered_on(conn, digest_id, now)

    def mark_delivered_on(self, conn: Connection, digest_id: str, now: datetime) -> None:
        conn.execute(
            sa.text(
                "UPDATE personal_agent_digest_items SET state = 'delivered' "
                "WHERE digest_id = :id AND state = 'claimed'"
            ),
            {"id": digest_id},
        )
        conn.execute(
            sa.text(
                "UPDATE personal_agent_digests SET state = 'delivered', delivered_at = :now "
                "WHERE id = :id AND state = 'ready'"
            ),
            {"id": digest_id, "now": now},
        )

    def release(self, digest_id: str) -> bool:
        with self._engine.begin() as conn:
            locked = conn.execute(
                sa.text("SELECT 1 FROM personal_agent_digests WHERE id = :id AND state = 'ready' FOR UPDATE"),
                {"id": digest_id},
            ).first()
            if locked is None:
                return False
            conn.execute(
                sa.text(
                    "UPDATE personal_agent_digest_items SET state = 'pending', digest_id = NULL "
                    "WHERE digest_id = :id AND state = 'claimed'"
                ),
                {"id": digest_id},
            )
            conn.execute(
                sa.text("UPDATE personal_agent_dispositions SET digest_id = NULL WHERE digest_id = :id"),
                {"id": digest_id},
            )
            conn.execute(sa.text("DELETE FROM personal_agent_digests WHERE id = :id"), {"id": digest_id})
        return True

    def items(self, digest_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT * FROM personal_agent_digest_items WHERE digest_id = :id ORDER BY created_at, id"),
                {"id": digest_id},
            ).mappings()
            return [_decode(row) for row in rows]

    def event_kinds(self, event_ids: list[str]) -> dict[str, str]:
        if not event_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT event_id, kind FROM artifact_events WHERE event_id IN :ids").bindparams(
                    sa.bindparam("ids", expanding=True)
                ),
                {"ids": list(event_ids)},
            )
            return {str(event_id): str(kind) for event_id, kind in rows}

    def pending_item_count(self, user_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "SELECT COUNT(*) FROM personal_agent_digest_items WHERE user_id = :uid AND state = 'pending'"
                    ),
                    {"uid": user_id},
                ).scalar_one()
            )

    def dispositions(self, digest_id: str, names: tuple[str, ...]) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT d.*, e.artifact_id, e.kind, e.thread_id, e.comment_id, e.created_at AS event_created_at "
                    "FROM personal_agent_dispositions d LEFT JOIN artifact_events e ON e.event_id = d.event_id "
                    "WHERE d.digest_id = :id AND d.disposition IN :names ORDER BY d.recorded_at, d.id"
                ).bindparams(sa.bindparam("names", expanding=True)),
                {"id": digest_id, "names": list(names)},
            ).mappings()
            return [dict(row) for row in rows]

    def has_disposition(self, user_id: str, event_id: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text("SELECT 1 FROM personal_agent_dispositions WHERE user_id = :uid AND event_id = :event"),
                    {"uid": user_id, "event": event_id},
                ).first()
                is not None
            )

    def disposed_event(self, user_id: str, event_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT d.event_id, e.artifact_id, e.kind, e.thread_id, e.comment_id "
                        "FROM personal_agent_dispositions d LEFT JOIN artifact_events e ON e.event_id = d.event_id "
                        "WHERE d.user_id = :uid AND d.event_id = :event LIMIT 1"
                    ),
                    {"uid": user_id, "event": event_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def report_missed(self, user_id: str, event_id: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            if (
                conn.execute(
                    sa.text("SELECT 1 FROM personal_agent_dispositions WHERE user_id = :uid AND event_id = :event"),
                    {"uid": user_id, "event": event_id},
                ).first()
                is None
            ):
                return None
            inserted = conn.execute(
                sa.text(
                    "INSERT INTO personal_agent_missed_reports (id, user_id, event_id) "
                    "VALUES (:id, :uid, :event) ON CONFLICT (user_id, event_id) DO NOTHING"
                ),
                {"id": f"pam_{uuid4().hex}", "uid": user_id, "event": event_id},
            ).rowcount
            row = (
                conn.execute(
                    sa.text("SELECT * FROM personal_agent_missed_reports WHERE user_id = :uid AND event_id = :event"),
                    {"uid": user_id, "event": event_id},
                )
                .mappings()
                .one()
            )
        return {**dict(row), "created": bool(inserted)}

    def reported_event_ids(self, user_id: str, event_ids: list[str]) -> set[str]:
        if not event_ids:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT event_id FROM personal_agent_missed_reports WHERE user_id = :uid AND event_id IN :ids"
                ).bindparams(sa.bindparam("ids", expanding=True)),
                {"uid": user_id, "ids": event_ids},
            )
            return {str(row[0]) for row in rows}

    def missed_count(self, user_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT COUNT(*) FROM personal_agent_missed_reports WHERE user_id = :uid"),
                    {"uid": user_id},
                ).scalar_one()
            )
