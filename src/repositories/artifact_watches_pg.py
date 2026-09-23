"""Artifact watches and watch channels — POSTGRES-ONLY repository (A3 ratchet).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no DuckDB sibling; registered ``PG``-only in
:data:`src.repositories._REGISTRY`; resolving it on a DuckDB-backed instance
raises :class:`src.repositories.RequiresPostgresBackend` (a typed ``501`` at
the API). Schema: migration ``0128_artifact_watches``, models
``src.models.publications.ArtifactWatchChannel`` / ``ArtifactWatch``.

Both tables belong to one USER. Every read here is either scoped to a
``user_id`` or used by the change fan-out and the delivery worker, which
never hand a row to anyone but its user. The URL channel's signing
key is stored (signing needs it) and never returned past creation — the
service strips it, exactly like ``artifact_webhooks``.

The digest window lives on the channel row (``pending_changes``):
:meth:`append_pending` adds one change under the row lock,
:meth:`take_pending` empties the window and returns what it held in one
transaction, so a change is delivered by exactly one digest job.
:meth:`restore_pending` puts a failed delivery's changes back for the retry.

Delivery bookkeeping: ``record_success`` resets ``failure_count``,
``record_failure`` bumps it (the worker disables the channel past the
threshold), ``record_skip`` records a delivery deliberately not made —
without counting it as a failure: that is the system working, not the
receiver failing.
"""

from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.artifacts.ids import prefixed

#: The most changes one channel's open window holds. Past it the oldest are
#: dropped: a digest of 200 artifacts is already more than any reader or
#: agent acts on, and the row must not grow without bound while a channel's
#: jobs cannot run.
MAX_PENDING_CHANGES = 200

_CHANNEL_UPDATABLE = frozenset({"name", "instruction", "deliver_to", "digest_minutes", "active"})


def _decode(row: dict[str, Any], *keys: str) -> dict[str, Any]:
    for key in keys:
        value = row.get(key)
        if isinstance(value, str):
            row[key] = json.loads(value)
    return row


def _channel(mapping: Any) -> dict[str, Any] | None:
    if mapping is None:
        return None
    row = _decode(dict(mapping), "pending_changes")
    # The open window is the worker's business, not a caller's.
    row["pending_count"] = len(row.pop("pending_changes", None) or [])
    return row


def _watch(mapping: Any) -> dict[str, Any] | None:
    if mapping is None:
        return None
    return _decode(dict(mapping), "events")


class ArtifactWatchesPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    # ------------------------------------------------------------------
    # channels
    # ------------------------------------------------------------------

    def create_channel(
        self,
        user_id: str,
        *,
        name: str,
        target_kind: str,
        url: str | None = None,
        signing_key: str | None = None,
        agent_id: str | None = None,
        agent_slug: str | None = None,
        instruction: str | None = None,
        deliver_to: str = "agnes",
        digest_minutes: int = 15,
        cap: int | None = None,
    ) -> dict[str, Any] | None:
        """Insert one channel; ``None`` when the user already has ``cap``.
        A duplicate name raises ``IntegrityError`` (the service answers 409).

        The count and the insert run under one per-user advisory lock, the
        same shape as ``ArtifactWebhooksPgRepository.create``."""
        channel_id = prefixed("awc")
        with self._engine.begin() as conn:
            if cap is not None:
                conn.execute(
                    sa.text("SELECT pg_advisory_xact_lock(hashtext('artifact_watch_channels:' || CAST(:uid AS TEXT)))"),
                    {"uid": user_id},
                )
                count = conn.execute(
                    sa.text("SELECT COUNT(*) FROM artifact_watch_channels WHERE user_id = :uid"), {"uid": user_id}
                ).scalar_one()
                if int(count) >= int(cap):
                    return None
            row = (
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO artifact_watch_channels
                          (id, user_id, name, target_kind, url, signing_key, agent_id, agent_slug,
                           instruction, deliver_to, digest_minutes)
                        VALUES (:id, :uid, :name, :kind, :url, :hash, :agent_id, :agent_slug,
                                :instruction, :deliver_to, :digest)
                        RETURNING *
                        """
                    ),
                    {
                        "id": channel_id,
                        "uid": user_id,
                        "name": name,
                        "kind": target_kind,
                        "url": url,
                        "hash": signing_key,
                        "agent_id": agent_id,
                        "agent_slug": agent_slug,
                        "instruction": instruction,
                        "deliver_to": deliver_to,
                        "digest": int(digest_minutes),
                    },
                )
                .mappings()
                .one()
            )
        return _channel(row)

    def get_channel(self, channel_id: str) -> dict[str, Any] | None:
        """One channel by id, unscoped — the delivery worker only has the id;
        every user-facing caller checks ``user_id`` itself."""
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM artifact_watch_channels WHERE id = :id"), {"id": channel_id})
                .mappings()
                .first()
            )
        return _channel(row)

    def find_channel(self, user_id: str, ref: str) -> dict[str, Any] | None:
        """This user's channel by id or by name — ``None`` for anyone else's."""
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM artifact_watch_channels WHERE user_id = :uid AND (id = :ref OR name = :ref) "
                        "ORDER BY (id = :ref) DESC LIMIT 1"
                    ),
                    {"uid": user_id, "ref": ref},
                )
                .mappings()
                .first()
            )
        return _channel(row)

    def list_channels(self, user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """
                        SELECT c.*, (SELECT COUNT(*) FROM artifact_watches w WHERE w.channel_id = c.id)
                               AS watch_count
                        FROM artifact_watch_channels c WHERE c.user_id = :uid ORDER BY c.created_at, c.id
                        """
                    ),
                    {"uid": user_id},
                )
                .mappings()
                .all()
            )
        return [r for r in (_channel(m) for m in rows) if r is not None]

    def update_channel(self, channel_id: str, user_id: str, **fields: Any) -> dict[str, Any] | None:
        """Update the whitelisted fields of this user's channel; ``None`` when
        it is not theirs. Re-activating a channel also clears its failure
        streak — the user is saying "try again"."""
        bad = set(fields) - _CHANNEL_UPDATABLE
        if bad:
            raise ValueError(f"cannot update field(s): {sorted(bad)}")
        sets = [f"{col} = :{col}" for col in fields]
        if fields.get("active") is True:
            sets.append("failure_count = 0")
        if not sets:
            return self.find_channel(user_id, channel_id)
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"UPDATE artifact_watch_channels SET {', '.join(sets)} "
                        "WHERE id = :id AND user_id = :uid RETURNING *"
                    ),
                    {**fields, "id": channel_id, "uid": user_id},
                )
                .mappings()
                .first()
            )
        return _channel(row)

    def set_default_channel(self, user_id: str, channel_id: str | None) -> None:
        """Make ``channel_id`` (this user's) the default — or none with
        ``None``. Off first, then on, in one transaction: a unique index is
        checked row by row, so a single swapping UPDATE could trip it."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE artifact_watch_channels SET is_default = FALSE WHERE user_id = :uid AND is_default"),
                {"uid": user_id},
            )
            if channel_id is not None:
                conn.execute(
                    sa.text("UPDATE artifact_watch_channels SET is_default = TRUE WHERE id = :cid AND user_id = :uid"),
                    {"uid": user_id, "cid": channel_id},
                )

    def default_channel(self, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM artifact_watch_channels WHERE user_id = :uid AND is_default LIMIT 1"),
                    {"uid": user_id},
                )
                .mappings()
                .first()
            )
        return _channel(row)

    def delete_channel(self, channel_id: str, user_id: str) -> bool:
        with self._engine.begin() as conn:
            deleted = conn.execute(
                sa.text("DELETE FROM artifact_watch_channels WHERE id = :id AND user_id = :uid"),
                {"id": channel_id, "uid": user_id},
            ).rowcount
        return bool(deleted)

    def record_success(self, channel_id: str, status: str) -> None:
        """``status`` is ``delivered`` (URL) or ``dispatched`` (agent run queued)."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE artifact_watch_channels SET failure_count = 0, last_status = :status, last_error = NULL, "
                    "last_delivery_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"id": channel_id, "status": status},
            )

    def record_failure(self, channel_id: str, error: str) -> int:
        """Bump and return the consecutive-failure counter; ``0`` for an id
        that no longer exists (the user deleted it mid-delivery)."""
        with self._engine.begin() as conn:
            value = conn.execute(
                sa.text(
                    "UPDATE artifact_watch_channels SET failure_count = failure_count + 1, last_status = 'failed', "
                    "last_error = :error, last_delivery_at = CURRENT_TIMESTAMP WHERE id = :id "
                    "RETURNING failure_count"
                ),
                {"id": channel_id, "error": error[:500]},
            ).scalar()
        return int(value or 0)

    def record_skip(self, channel_id: str, reason: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE artifact_watch_channels SET last_status = 'skipped', last_error = :reason, "
                    "last_delivery_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"id": channel_id, "reason": reason[:500]},
            )

    def disable_channel(self, channel_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE artifact_watch_channels SET active = FALSE WHERE id = :id"), {"id": channel_id}
            )

    def append_pending(self, channel_id: str, change: dict[str, Any]) -> None:
        """Add one change to the channel's open digest window (oldest dropped
        past :data:`MAX_PENDING_CHANGES`)."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    UPDATE artifact_watch_channels
                    SET pending_changes = (
                        SELECT COALESCE(jsonb_agg(e ORDER BY n), '[]'::jsonb)
                        FROM (
                            SELECT e, n FROM jsonb_array_elements(pending_changes || CAST(:change AS JSONB))
                                WITH ORDINALITY AS t(e, n)
                            ORDER BY n DESC LIMIT :cap
                        ) kept
                    )
                    WHERE id = :id
                    """
                ),
                {"id": channel_id, "change": json.dumps([change]), "cap": MAX_PENDING_CHANGES},
            )

    def take_pending(self, channel_id: str) -> list[dict[str, Any]]:
        """Empty the open window and return what it held — one transaction,
        under the row lock, so two digest jobs never deliver the same change."""
        with self._engine.begin() as conn:
            held = conn.execute(
                sa.text("SELECT pending_changes FROM artifact_watch_channels WHERE id = :id FOR UPDATE"),
                {"id": channel_id},
            ).scalar()
            if held is None:
                return []
            conn.execute(
                sa.text("UPDATE artifact_watch_channels SET pending_changes = '[]'::jsonb WHERE id = :id"),
                {"id": channel_id},
            )
        if isinstance(held, str):
            held = json.loads(held)
        return list(held or [])

    def restore_pending(self, channel_id: str, changes: list[dict[str, Any]]) -> None:
        """Put a failed delivery's changes back IN FRONT of anything that
        arrived meanwhile, for the job's retry."""
        if not changes:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE artifact_watch_channels SET pending_changes = CAST(:changes AS JSONB) || pending_changes "
                    "WHERE id = :id"
                ),
                {"id": channel_id, "changes": json.dumps(changes[-MAX_PENDING_CHANGES:])},
            )

    # ------------------------------------------------------------------
    # watches
    # ------------------------------------------------------------------

    def create_watch(self, publication_id: str, user_id: str, *, channel_id: str, events: list[str]) -> dict[str, Any]:
        """One watch; a second watch of the same artifact through the same
        channel raises ``IntegrityError`` (the service answers 409)."""
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO artifact_watches (id, publication_id, user_id, channel_id, events)
                        VALUES (:id, :pid, :uid, :cid, CAST(:events AS JSONB))
                        RETURNING *
                        """
                    ),
                    {
                        "id": prefixed("awt"),
                        "pid": publication_id,
                        "uid": user_id,
                        "cid": channel_id,
                        "events": json.dumps(list(events)),
                    },
                )
                .mappings()
                .one()
            )
        return _watch(row)  # type: ignore[return-value]

    def get_watch(self, watch_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM artifact_watches WHERE id = :id"), {"id": watch_id})
                .mappings()
                .first()
            )
        return _watch(row)

    _WATCH_JOIN = (
        "SELECT w.*, c.name AS channel_name, c.target_kind, c.active AS channel_active, c.digest_minutes, "
        "c.agent_slug, c.deliver_to, c.is_default AS channel_is_default, "
        "c.last_status AS channel_last_status, c.last_error AS channel_last_error, "
        "c.last_delivery_at AS channel_last_delivery_at "
        "FROM artifact_watches w JOIN artifact_watch_channels c ON c.id = w.channel_id"
    )

    def list_watches_for_user(self, user_id: str, *, publication_id: str | None = None) -> list[dict[str, Any]]:
        sql = f"{self._WATCH_JOIN} WHERE w.user_id = :uid"
        params: dict[str, Any] = {"uid": user_id}
        if publication_id is not None:
            sql += " AND w.publication_id = :pid"
            params["pid"] = publication_id
        sql += " ORDER BY w.created_at, w.id"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return [r for r in (_watch(m) for m in rows) if r is not None]

    def list_watches_for_publication(self, publication_id: str, *, active_only: bool = False) -> list[dict[str, Any]]:
        """Every user's watches on one artifact — for the change fan-out and
        an admin's support view, never for an owner or a manager."""
        sql = f"{self._WATCH_JOIN} WHERE w.publication_id = :pid"
        if active_only:
            sql += " AND c.active"
        sql += " ORDER BY w.created_at, w.id"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), {"pid": publication_id}).mappings().all()
        return [r for r in (_watch(m) for m in rows) if r is not None]

    def delete_watch(self, watch_id: str, *, user_id: str) -> bool:
        """Scoped to the watching user: nobody removes another user's watch
        by guessing its id."""
        with self._engine.begin() as conn:
            deleted = conn.execute(
                sa.text("DELETE FROM artifact_watches WHERE id = :id AND user_id = :uid"),
                {"id": watch_id, "uid": user_id},
            ).rowcount
        return bool(deleted)

    def record_watch_status(self, watch_id: str, status: str, error: str | None = None) -> None:
        """``delivered`` — in the channel's latest digest; ``skipped`` — held
        back (``error`` says why: access revoked, artifact trashed)."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE artifact_watches SET last_status = :status, last_error = :error, "
                    "last_event_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"id": watch_id, "status": status, "error": (error or None) and error[:500]},
            )
