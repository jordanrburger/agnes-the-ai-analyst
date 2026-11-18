from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any, cast

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.db_pg import bounded_statements, exceeded_statement_bound
from src.models.sharepoint_access import SpAclSet, SpDrive
from src.repositories.sharepoint_fence_pg import (
    STREAM_COLUMNS,
    write_stream_cursor,
    write_stream_round,
)
from src.sharepoint_access.settings import drive_lock_wait_ms
from src.sharepoint_access.store_types import Stream

logger = logging.getLogger(__name__)

_SYNC_COLUMNS = (
    "connection_id",
    "drive_id",
    "site_id",
    "delta_status",
    "delta_synced_at",
    "requested_gen",
    "completed_gen",
    "content_completed_gen",
    "acl_cursor",
    "content_cursor",
    "acl_read_at",
    "content_synced_at",
    "content_read_at",
    "acl_gap_since",
    "reconciled_at",
    "walk_started_at",
    "walk_finished_at",
    "walk_error",
)


def _now() -> datetime:
    return datetime.now(UTC)


class SharePointDriveSyncPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._drives = cast(sa.Table, SpDrive.__table__)

    def _managed(self) -> sa.ColumnElement[bool]:
        return self._drives.c.delta_synced_at.is_not(None)

    def _select_sync(self) -> sa.Select:
        d = self._drives
        return sa.select(*(d.c[name] for name in _SYNC_COLUMNS))

    def managed_drives(self, connection_id: str) -> list[dict[str, Any]]:
        d = self._drives
        with self._engine.connect() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    self._select_sync()
                    .where(d.c.connection_id == connection_id, self._managed())
                    .order_by(d.c.drive_id)
                ).mappings()
            ]

    def any_managed_drive(self) -> bool:
        stmt = sa.select(sa.literal(1)).select_from(self._drives).where(self._managed()).limit(1)
        with self._engine.connect() as conn:
            return conn.execute(stmt).first() is not None

    def sync_ages(self) -> list[dict[str, Any]]:
        d = self._drives
        stmt = sa.select(
            d.c.connection_id, d.c.drive_id, d.c.delta_synced_at, d.c.content_synced_at, d.c.acl_read_at
        ).where(self._managed())
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def drive_sync(self, connection_id: str, drive_id: str) -> dict[str, Any] | None:
        d = self._drives
        with self._engine.connect() as conn:
            row = (
                conn.execute(self._select_sync().where(d.c.connection_id == connection_id, d.c.drive_id == drive_id))
                .mappings()
                .one_or_none()
            )
        return dict(row) if row is not None else None

    def dispatch_rows(self, *, sets_due_before: datetime, retry_failed_before: datetime) -> list[dict[str, Any]]:
        d = self._drives
        s = cast(sa.Table, SpAclSet.__table__)
        running = sa.and_(
            d.c.walk_started_at.is_not(None),
            sa.or_(d.c.walk_finished_at.is_(None), d.c.walk_finished_at < d.c.walk_started_at),
        )
        sets_due = sa.exists().where(
            s.c.connection_id == d.c.connection_id,
            s.c.drive_id == d.c.drive_id,
            sa.or_(s.c.fetched_at.is_(None), s.c.fetched_at < sets_due_before),
            sa.or_(
                s.c.last_attempt_status.is_distinct_from("failed"),
                s.c.last_attempt_at.is_(None),
                s.c.last_attempt_at < retry_failed_before,
            ),
        )
        stmt = (
            self._select_sync()
            .add_columns(running.label("walk_running"), sets_due.label("sets_due"))
            .where(self._managed())
            .order_by(d.c.connection_id, d.c.drive_id)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def reset_content_stream(self, connection_id: str, drive_id: str) -> None:
        d = self._drives
        stmt = (
            sa.update(d)
            .where(d.c.connection_id == connection_id, d.c.drive_id == drive_id)
            .values(content_read_at=None)
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def prepare_first_listing(self, connection_id: str, drive_id: str, cursor: str) -> None:
        d = self._drives
        stmt = (
            sa.update(d)
            .where(
                d.c.connection_id == connection_id,
                d.c.drive_id == drive_id,
                d.c.delta_synced_at.is_(None),
                sa.or_(d.c.content_cursor.is_(None), d.c.content_read_at.is_(None)),
            )
            .values(
                content_cursor=sa.func.coalesce(d.c.content_cursor, cursor),
                content_read_at=sa.func.coalesce(d.c.content_read_at, _now()),
            )
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def request_delta(self, connection_id: str, drive_id: str) -> int | None:
        d = self._drives
        stmt = (
            sa.update(d)
            .where(d.c.connection_id == connection_id, d.c.drive_id == drive_id, self._managed())
            .values(requested_gen=d.c.requested_gen + 1)
            .returning(d.c.requested_gen)
        )
        try:
            with bounded_statements(drive_lock_wait_ms()), self._engine.begin() as conn:
                gen = conn.execute(stmt).scalar_one_or_none()
        except sa.exc.OperationalError as exc:
            if not exceeded_statement_bound(exc):
                raise
            logger.info(
                "sharepoint delta request for drive %s skipped: timed out or cancelled (sqlstate %s)",
                drive_id,
                getattr(getattr(exc, "orig", exc), "sqlstate", None),
            )
            return None
        return int(gen) if gen is not None else None

    def acquire_stream(self, connection_id: str, drive_id: str, stream: Stream) -> int:
        d = self._drives
        epoch_col = d.c[STREAM_COLUMNS[stream].epoch]
        stmt = (
            sa.update(d)
            .where(d.c.connection_id == connection_id, d.c.drive_id == drive_id)
            .values({epoch_col.key: epoch_col + 1})
            .returning(epoch_col)
        )
        with self._engine.begin() as conn:
            epoch = conn.execute(stmt).scalar_one_or_none()
        if epoch is None:
            raise LookupError(f"drive {drive_id} of connection {connection_id} is not registered")
        return int(epoch)

    def commit_stream_page(
        self,
        connection_id: str,
        drive_id: str,
        stream: Stream,
        epoch: int,
        cursor: str | None,
        conn: Connection,
    ) -> None:
        write_stream_cursor(conn, self._drives, connection_id, drive_id, stream, epoch, cursor)

    def advance_stream_cursor(
        self, connection_id: str, drive_id: str, stream: Stream, epoch: int, cursor: str | None
    ) -> None:
        with self._engine.begin() as conn:
            write_stream_cursor(conn, self._drives, connection_id, drive_id, stream, epoch, cursor)

    def commit_stream_round(
        self,
        connection_id: str,
        drive_id: str,
        stream: Stream,
        epoch: int,
        target_gen: int,
        *,
        renew_synced: bool = False,
    ) -> None:
        with self._engine.begin() as conn:
            write_stream_round(
                conn,
                self._drives,
                connection_id,
                drive_id,
                stream,
                epoch,
                target_gen,
                _now(),
                renew_synced=renew_synced,
            )

    def on_gone(self, connection_id: str, drive_id: str, stream: Stream, epoch: int, new_cursor: str | None) -> None:
        d = self._drives
        extra = {"acl_gap_since": sa.func.coalesce(d.c.acl_gap_since, _now())} if stream is Stream.ACL else None
        with self._engine.begin() as conn:
            write_stream_cursor(conn, d, connection_id, drive_id, stream, epoch, new_cursor, extra=extra)

    def close_acl_gap(self, connection_id: str, drive_id: str) -> None:
        d = self._drives
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(d)
                .where(d.c.connection_id == connection_id, d.c.drive_id == drive_id)
                .values(acl_gap_since=None)
            )

    def mark_reconciled(self, connection_id: str, drive_id: str) -> None:
        d = self._drives
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(d)
                .where(d.c.connection_id == connection_id, d.c.drive_id == drive_id)
                .values(reconciled_at=_now())
            )
