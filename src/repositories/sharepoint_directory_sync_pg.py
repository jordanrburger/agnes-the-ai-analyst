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

    def request_read(self, connection_id: str, resources: Iterable[str], now: datetime) -> list[str]:
        t = self._rows
        wanted = sorted(set(resources) & set(DIRECTORY_RESOURCES))
        if not wanted:
            return []
        ready = sa.or_(t.c.consent_denied_until.is_(None), t.c.consent_denied_until <= now)
        with self._engine.begin() as conn:
            conn.execute(
                pg_insert(t)
                .values([{"connection_id": connection_id, "resource": r} for r in wanted])
                .on_conflict_do_nothing(index_elements=["connection_id", "resource"])
            )
            bumped = conn.execute(
                sa.update(t)
                .where(t.c.connection_id == connection_id, t.c.resource.in_(wanted), ready)
                .values(
                    requested_gen=sa.func.greatest(t.c.requested_gen, t.c.completed_gen) + 1,
                    oldest_unprocessed_at=sa.func.coalesce(t.c.oldest_unprocessed_at, now),
                )
                .returning(t.c.resource)
            ).scalars()
            return sorted(str(r) for r in bumped)

    def subscription_resource(self, connection_id: str, subscription_id: str) -> str | None:
        t = self._rows
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.select(t.c.resource).where(
                    t.c.connection_id == connection_id, t.c.subscription_id == subscription_id
                )
            ).scalar_one_or_none()
        return str(found) if found is not None else None

    def request_renewal(self, connection_id: str, subscription_id: str, now: datetime) -> None:
        t = self._rows
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(t)
                .where(t.c.connection_id == connection_id, t.c.subscription_id == subscription_id)
                .values(subscription_expires_at=sa.func.least(t.c.subscription_expires_at, now))
            )

    def store_subscription(
        self, connection_id: str, resource: str, *, subscription_id: str, expires_at: datetime, client_state_fp: str
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(self._rows)
                .where(self._key(connection_id, resource))
                .values(
                    subscription_id=subscription_id,
                    subscription_expires_at=expires_at,
                    client_state_fp=client_state_fp,
                )
            )

    def clear_subscription(self, connection_id: str, resource: str, subscription_id: str | None = None) -> None:
        t = self._rows
        where = self._key(connection_id, resource)
        if subscription_id is not None:
            where = sa.and_(where, t.c.subscription_id == subscription_id)
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(t)
                .where(where)
                .values(subscription_id=None, subscription_expires_at=None, client_state_fp=None)
            )

    def connections_with_subscriptions(self) -> list[str]:
        t = self._rows
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.select(t.c.connection_id).where(t.c.subscription_id.is_not(None)).distinct()
            ).scalars()
        return sorted(str(r) for r in found)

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

    def escalate(self, connection_id: str, resources: Iterable[str], *, tenant_id: str, now: datetime) -> int | None:
        t = self._rows
        wanted = sorted(set(resources) & set(DIRECTORY_RESOURCES))
        if not wanted:
            return None
        with self._engine.begin() as conn:
            escalated = (
                conn.execute(
                    sa.update(t)
                    .where(
                        t.c.connection_id == connection_id,
                        t.c.resource.in_(wanted),
                        t.c.escalated_gen < t.c.requested_gen,
                    )
                    .values(escalated_gen=t.c.requested_gen)
                    .returning(t.c.resource)
                )
                .scalars()
                .all()
            )
            if not escalated:
                return None
            return int(conn.execute(mark_due_statement(tenant_id, None, now)).rowcount or 0)

    def end_consent_backoff(self, connection_id: str, resources: Iterable[str], now: datetime) -> list[str]:
        t = self._rows
        wanted = sorted(set(resources) & set(DIRECTORY_RESOURCES))
        if not wanted:
            return []
        with self._engine.begin() as conn:
            ended = conn.execute(
                sa.update(t)
                .where(t.c.connection_id == connection_id, t.c.resource.in_(wanted), t.c.consent_denied_until > now)
                .values(consent_denied_until=now)
                .returning(t.c.resource)
            ).scalars()
            return sorted(str(r) for r in ended)

    def delete_connection(self, connection_id: str) -> None:
        t = self._rows
        with self._engine.begin() as conn:
            conn.execute(sa.delete(t).where(t.c.connection_id == connection_id))
