from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, cast

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.models.sharepoint_access import DIRECTORY_RESOURCES, SpDirectorySync
from src.repositories.sharepoint_memberships_pg import mark_due_statement


def _now() -> datetime:
    return datetime.now(UTC)


class SharePointDirectorySyncPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._rows = cast(sa.Table, SpDirectorySync.__table__)

    def _key(self, connection_id: str, resource: str) -> sa.ColumnElement[bool]:
        t = self._rows
        return sa.and_(t.c.connection_id == connection_id, t.c.resource == resource)

    def rows(self, connection_id: str) -> dict[str, dict[str, Any]]:
        t = self._rows
        with self._engine.connect() as conn:
            found = conn.execute(sa.select(t).where(t.c.connection_id == connection_id)).mappings().all()
        return {str(r["resource"]): dict(r) for r in found}

    def all_rows(self) -> list[dict[str, Any]]:
        t = self._rows
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(sa.select(t)).mappings().all()]

    def connection_ids(self) -> set[str]:
        t = self._rows
        with self._engine.connect() as conn:
            return {str(r) for r in conn.execute(sa.select(t.c.connection_id).distinct()).scalars()}

    def request_reads(self, connection_id: str, now: datetime) -> list[str]:
        t = self._rows
        ready = sa.or_(t.c.consent_denied_until.is_(None), t.c.consent_denied_until <= now)
        with self._engine.begin() as conn:
            conn.execute(
                pg_insert(t)
                .values([{"connection_id": connection_id, "resource": r} for r in DIRECTORY_RESOURCES])
                .on_conflict_do_nothing(index_elements=["connection_id", "resource"])
            )
            conn.execute(
                sa.update(t)
                .where(t.c.connection_id == connection_id, t.c.requested_gen <= t.c.completed_gen, ready)
                .values(
                    requested_gen=t.c.completed_gen + 1,
                    oldest_unprocessed_at=sa.func.coalesce(t.c.oldest_unprocessed_at, now),
                )
            )
            behind = conn.execute(
                sa.select(t.c.resource)
                .where(t.c.connection_id == connection_id, t.c.requested_gen > t.c.completed_gen, ready)
                .order_by(t.c.resource)
            ).scalars()
            return [str(r) for r in behind]

    def commit_page(
        self,
        connection_id: str,
        resource: str,
        *,
        next_link: str | None,
        delta_link: str | None,
        tenant_id: str,
        user_ids: Iterable[str],
        due_at: datetime,
    ) -> int:
        t = self._rows
        ids = sorted(set(user_ids))
        cursor: dict[str, Any] = {}
        if next_link:
            cursor = {"next_link": next_link}
        elif delta_link:
            cursor = {"next_link": None, "delta_link": delta_link}
        with self._engine.begin() as conn:
            marked = int(conn.execute(mark_due_statement(tenant_id, ids, due_at)).rowcount or 0) if ids else 0
            if cursor:
                conn.execute(sa.update(t).where(self._key(connection_id, resource)).values(**cursor))
        return marked

    def drop_next_link(self, connection_id: str, resource: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.update(self._rows).where(self._key(connection_id, resource)).values(next_link=None))

    def restart_from(
        self, connection_id: str, resource: str, delta_link: str, *, tenant_id: str, due_at: datetime
    ) -> int:
        with self._engine.begin() as conn:
            marked = int(conn.execute(mark_due_statement(tenant_id, None, due_at)).rowcount or 0)
            conn.execute(
                sa.update(self._rows)
                .where(self._key(connection_id, resource))
                .values(next_link=None, delta_link=delta_link)
            )
        return marked

    def commit_round(self, connection_id: str, resource: str, target_gen: int) -> None:
        t = self._rows
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(t)
                .where(self._key(connection_id, resource))
                .values(
                    completed_gen=sa.func.greatest(t.c.completed_gen, target_gen),
                    oldest_unprocessed_at=sa.case(
                        (t.c.requested_gen <= target_gen, sa.null()), else_=t.c.oldest_unprocessed_at
                    ),
                    last_ok_at=_now(),
                    last_error=None,
                    consent_denied_until=None,
                )
            )

    def record_failure(
        self, connection_id: str, resource: str, error: str, *, consent_denied_until: datetime | None = None
    ) -> None:
        values: dict[str, Any] = {"last_error": error[:2000]}
        if consent_denied_until is not None:
            values["consent_denied_until"] = consent_denied_until
        with self._engine.begin() as conn:
            conn.execute(sa.update(self._rows).where(self._key(connection_id, resource)).values(**values))

    def delete_connection(self, connection_id: str) -> None:
        t = self._rows
        with self._engine.begin() as conn:
            conn.execute(sa.delete(t).where(t.c.connection_id == connection_id))
