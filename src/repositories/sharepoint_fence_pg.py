from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from src.sharepoint_access.store_types import LeaseLost, Stream

EPOCH_COLUMNS = ("lease_epoch", "content_lease_epoch", "walk_epoch")


@dataclass(frozen=True)
class StreamColumns:
    cursor: str
    epoch: str
    completed: str
    read_at: str


STREAM_COLUMNS = {
    Stream.ACL: StreamColumns("acl_cursor", "lease_epoch", "completed_gen", "acl_read_at"),
    Stream.CONTENT: StreamColumns("content_cursor", "content_lease_epoch", "content_completed_gen", "content_read_at"),
}


def lock_fenced(
    conn: Connection,
    drives: sa.Table,
    connection_id: str,
    drive_id: str,
    epoch: int,
    column: str = "lease_epoch",
) -> dict[str, Any]:
    if column not in EPOCH_COLUMNS:
        raise ValueError(f"{column} is not a fence column")
    row = (
        conn.execute(
            sa.select(drives.c[column].label("epoch"), drives.c.binding_version)
            .where(drives.c.connection_id == connection_id, drives.c.drive_id == drive_id)
            .with_for_update()
        )
        .mappings()
        .one_or_none()
    )
    if row is None or int(row["epoch"]) != epoch:
        raise LeaseLost(f"{column} on drive {drive_id} moved past epoch {epoch}")
    return dict(row)


def write_stream_cursor(
    conn: Connection,
    drives: sa.Table,
    connection_id: str,
    drive_id: str,
    stream: Stream,
    epoch: int,
    cursor: str | None,
    *,
    extra: dict[str, Any] | None = None,
) -> None:
    cols = STREAM_COLUMNS[stream]
    lock_fenced(conn, drives, connection_id, drive_id, epoch, cols.epoch)
    conn.execute(
        sa.update(drives)
        .where(drives.c.connection_id == connection_id, drives.c.drive_id == drive_id)
        .values(**{cols.cursor: cursor}, **(extra or {}))
    )


def write_stream_round(
    conn: Connection,
    drives: sa.Table,
    connection_id: str,
    drive_id: str,
    stream: Stream,
    epoch: int,
    target_gen: int,
    now: datetime,
    *,
    renew_synced: bool,
) -> None:
    if renew_synced and stream is not Stream.ACL:
        raise ValueError("only the ACL stream renews delta_synced_at")
    cols = STREAM_COLUMNS[stream]
    lock_fenced(conn, drives, connection_id, drive_id, epoch, cols.epoch)
    values: dict[str, Any] = {
        cols.completed: sa.func.greatest(drives.c[cols.completed], target_gen),
        cols.read_at: now,
    }
    if renew_synced:
        values["delta_synced_at"] = now
    if stream is Stream.CONTENT:
        values["content_synced_at"] = now
    conn.execute(
        sa.update(drives).where(drives.c.connection_id == connection_id, drives.c.drive_id == drive_id).values(**values)
    )
