from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, cast

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.models.sharepoint_access import (
    SpMembershipSnapshot,
    SpMembershipSnapshotMember,
    SpSiteGroupSnapshot,
    SpSiteGroupSnapshotMember,
    SpSitePolicy,
)
from src.sharepoint_access.store_types import Principal


def _now() -> datetime:
    return datetime.now(UTC)


_LINKED_IDENTITIES = (
    "FROM user_external_identities i "
    "LEFT JOIN sp_membership_snapshots s ON s.user_id = i.user_id "
    "AND lower(s.tenant_id) = lower(i.tenant_id) AND s.object_id = lower(i.subject) "
    "WHERE i.provider_type = :pt AND lower(i.tenant_id) = lower(:tid)"
)
_UNATTEMPTED = "s.refresh_requested_at > COALESCE(s.attempt_started_at, '-infinity'::timestamptz)"
_FAILED_UNSATISFIED = (
    "(:retry_requested AND s.last_attempt_status = 'failed' AND s.last_attempt_at < :retry_req "
    "AND s.refresh_requested_at > COALESCE(s.completed_at, '-infinity'::timestamptz))"
)
_REQUESTED = f"(s.refresh_requested_at <= :now AND ({_UNATTEMPTED} OR {_FAILED_UNSATISFIED}))"
_SCHEDULED = (
    "((s.completed_at IS NULL OR s.completed_at < :older) "
    "AND (s.last_attempt_at IS NULL OR s.last_attempt_at < :older OR s.completed_at IS NULL "
    "OR (s.last_attempt_status = 'failed' AND s.last_attempt_at < :retry)))"
)


def mark_due_statement(tenant_id: str, user_ids: list[str] | None, at: datetime) -> sa.Update:
    s = cast(sa.Table, SpMembershipSnapshot.__table__)
    requested = sa.func.greatest(
        sa.func.coalesce(s.c.refresh_requested_at, sa.literal_column("'-infinity'::timestamptz")), at
    )
    stmt = sa.update(s).where(sa.func.lower(s.c.tenant_id) == tenant_id.lower()).values(refresh_requested_at=requested)
    return stmt if user_ids is None else stmt.where(s.c.user_id.in_(user_ids))


def _retry_requested_params(before: datetime | None) -> dict[str, Any]:
    return {"retry_requested": before is not None, "retry_req": before or _now()}


class SharePointMembershipsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._snapshots = cast(sa.Table, SpMembershipSnapshot.__table__)
        self._members = cast(sa.Table, SpMembershipSnapshotMember.__table__)
        self._groups = cast(sa.Table, SpSiteGroupSnapshot.__table__)
        self._group_members = cast(sa.Table, SpSiteGroupSnapshotMember.__table__)
        self._policies = cast(sa.Table, SpSitePolicy.__table__)

    def replace_user_snapshot(
        self,
        user_id: str,
        *,
        tenant_id: str,
        object_id: str,
        account_enabled: bool,
        user_type: str | None,
        members: Iterable[Principal],
    ) -> int:
        s, m = self._snapshots, self._members
        now = _now()
        with self._engine.begin() as conn:
            current = conn.execute(
                sa.select(s.c.generation, s.c.object_id).where(s.c.user_id == user_id).with_for_update()
            ).one_or_none()
            if current is None:
                generation = 1
                conn.execute(
                    sa.insert(s).values(
                        user_id=user_id,
                        tenant_id=tenant_id,
                        object_id=object_id,
                        generation=generation,
                        completed_at=now,
                        account_enabled=account_enabled,
                        user_type=user_type,
                        last_attempt_at=now,
                        last_attempt_status="ok",
                    )
                )
            else:
                generation = int(current.generation) + 1
                conn.execute(
                    sa.update(s)
                    .where(s.c.user_id == user_id)
                    .values(
                        tenant_id=tenant_id,
                        object_id=object_id,
                        generation=generation,
                        completed_at=now,
                        account_enabled=account_enabled,
                        user_type=user_type,
                        last_attempt_at=now,
                        last_attempt_status="ok",
                        last_error=None,
                    )
                )
            rows = [
                {"user_id": user_id, "generation": generation, "principal_kind": p.kind, "principal_ref": p.ref}
                for p in sorted(set(members))
            ]
            if rows:
                conn.execute(sa.insert(m), rows)
            conn.execute(sa.delete(m).where(m.c.user_id == user_id, m.c.generation < generation))
        return generation

    def record_user_attempt_failed(self, user_id: str, *, tenant_id: str, object_id: str, error: str) -> None:
        s = self._snapshots
        now = _now()
        stmt = pg_insert(s).values(
            user_id=user_id,
            tenant_id=tenant_id,
            object_id=object_id,
            last_attempt_at=now,
            last_attempt_status="failed",
            last_error=error[:2000],
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["user_id"],
            set_={"last_attempt_at": now, "last_attempt_status": "failed", "last_error": error[:2000]},
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def start_user_attempt(self, user_id: str, *, tenant_id: str, object_id: str) -> None:
        s = self._snapshots
        now = _now()
        stmt = pg_insert(s).values(user_id=user_id, tenant_id=tenant_id, object_id=object_id, attempt_started_at=now)
        stmt = stmt.on_conflict_do_update(index_elements=["user_id"], set_={"attempt_started_at": now})
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def mark_due(self, tenant_id: str, user_ids: Iterable[str] | None = None, *, at: datetime | None = None) -> int:
        ids = None if user_ids is None else sorted(set(user_ids))
        if ids == []:
            return 0
        with self._engine.begin() as conn:
            return int(conn.execute(mark_due_statement(tenant_id, ids, at or _now())).rowcount or 0)

    def linked_user_ids(self, tenant_id: str, object_ids: Iterable[str], *, provider_type: str) -> set[str]:
        oids = sorted({o.lower() for o in object_ids})
        if not oids:
            return set()
        sql = sa.text(
            "SELECT user_id FROM user_external_identities "
            "WHERE provider_type = :pt AND lower(tenant_id) = lower(:tid) AND lower(subject) IN :oids"
        ).bindparams(sa.bindparam("oids", expanding=True))
        with self._engine.connect() as conn:
            rows = conn.execute(sql, {"pt": provider_type, "tid": tenant_id, "oids": oids}).scalars()
            return {str(r) for r in rows}

    def users_holding(self, tenant_id: str, principals: Iterable[Principal]) -> set[str]:
        wanted = sorted(set(principals))
        if not wanted:
            return set()
        s, m = self._snapshots, self._members
        stmt = (
            sa.select(m.c.user_id)
            .distinct()
            .join(s, sa.and_(s.c.user_id == m.c.user_id, s.c.generation == m.c.generation))
            .where(
                sa.func.lower(s.c.tenant_id) == tenant_id.lower(),
                sa.tuple_(m.c.principal_kind, m.c.principal_ref).in_([(p.kind, p.ref) for p in wanted]),
            )
        )
        with self._engine.connect() as conn:
            return {str(r) for r in conn.execute(stmt).scalars()}

    def mark_due_if_stale(
        self,
        user_id: str,
        tenant_id: str,
        older_than: datetime,
        *,
        provider_type: str,
        retry_failed_before: datetime,
    ) -> bool:
        sql = sa.text(
            f"SELECT s.user_id AS snapshot_user {_LINKED_IDENTITIES} AND i.user_id = :uid AND {_SCHEDULED} "
            "AND NOT (s.last_attempt_status IS NOT DISTINCT FROM 'failed' AND s.last_attempt_at >= :retry)"
        )
        params = {
            "pt": provider_type,
            "tid": tenant_id,
            "uid": user_id,
            "older": older_than,
            "retry": retry_failed_before,
        }
        with self._engine.begin() as conn:
            row = conn.execute(sql, params).mappings().one_or_none()
            if row is None:
                return False
            if row["snapshot_user"] is not None:
                conn.execute(mark_due_statement(tenant_id, [user_id], _now()))
        return True

    def drop_user_snapshot(self, user_id: str) -> bool:
        s = self._snapshots
        with self._engine.begin() as conn:
            return bool(conn.execute(sa.delete(s).where(s.c.user_id == user_id)).rowcount)

    def next_due_user(
        self,
        tenant_id: str,
        older_than: datetime,
        *,
        provider_type: str,
        retry_failed_before: datetime,
        pass_started_at: datetime,
        retry_requested_before: datetime | None = None,
    ) -> dict[str, Any] | None:
        sql = sa.text(
            "SELECT i.user_id, i.tenant_id, i.subject AS object_id "
            f"{_LINKED_IDENTITIES} "
            f"AND ({_REQUESTED} OR ({_SCHEDULED} AND (s.attempt_started_at IS NULL OR s.attempt_started_at < :pass))) "
            f"ORDER BY CASE WHEN {_REQUESTED} THEN s.refresh_requested_at END DESC NULLS LAST, "
            "s.completed_at NULLS FIRST, i.user_id LIMIT 1"
        )
        params = {
            "pt": provider_type,
            "tid": tenant_id,
            "now": _now(),
            "older": older_than,
            "retry": retry_failed_before,
            "pass": pass_started_at,
            **_retry_requested_params(retry_requested_before),
        }
        with self._engine.connect() as conn:
            row = conn.execute(sql, params).mappings().one_or_none()
        return dict(row) if row else None

    def next_request_due_at(
        self, tenant_id: str, *, provider_type: str, retry_requested_before: datetime
    ) -> datetime | None:
        sql = sa.text(
            f"SELECT min(CASE WHEN {_UNATTEMPTED} THEN s.refresh_requested_at "
            f"WHEN {_FAILED_UNSATISFIED} THEN :now END) {_LINKED_IDENTITIES} AND s.refresh_requested_at IS NOT NULL"
        )
        params = {"pt": provider_type, "tid": tenant_id, "now": _now(), **_retry_requested_params(retry_requested_before)}
        with self._engine.connect() as conn:
            value = conn.execute(sql, params).scalar_one_or_none()
        return cast(datetime | None, value)

    def a_linked_object_id(self, tenant_id: str, *, provider_type: str) -> str | None:
        sql = sa.text(
            "SELECT lower(subject) FROM user_external_identities "
            "WHERE provider_type = :pt AND lower(tenant_id) = lower(:tid) ORDER BY linked_at LIMIT 1"
        )
        with self._engine.connect() as conn:
            value = conn.execute(sql, {"pt": provider_type, "tid": tenant_id}).scalar_one_or_none()
        return str(value) if value else None

    def user_snapshot(self, user_id: str) -> dict[str, Any] | None:
        s, m = self._snapshots, self._members
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(s).where(s.c.user_id == user_id)).mappings().one_or_none()
            if row is None:
                return None
            members = [
                Principal(kind, ref)
                for kind, ref in conn.execute(
                    sa.select(m.c.principal_kind, m.c.principal_ref).where(
                        m.c.user_id == user_id, m.c.generation == row["generation"]
                    )
                )
            ]
        return {**dict(row), "members": sorted(members)}

    def snapshot_counts(self, tenant_id: str, stale_before: datetime) -> dict[str, int]:
        s = self._snapshots
        stmt = sa.select(
            sa.func.count().filter(s.c.completed_at.is_not(None)).label("complete"),
            sa.func.count().filter(s.c.completed_at.is_(None)).label("never_complete"),
            sa.func.count().filter(s.c.last_attempt_status == "failed").label("last_attempt_failed"),
            sa.func.count().filter(s.c.completed_at < stale_before).label("stale"),
            sa.func.count().filter(s.c.account_enabled.is_(False)).label("disabled"),
        ).where(sa.func.lower(s.c.tenant_id) == tenant_id.lower())
        with self._engine.connect() as conn:
            row = conn.execute(stmt).mappings().one()
        return {k: int(v or 0) for k, v in row.items()}

    def replace_site_group_snapshot(
        self,
        connection_id: str,
        site_id: str,
        group_id: str,
        *,
        title: str | None,
        status: str,
        members: Iterable[Principal],
    ) -> str | None:
        g, m = self._groups, self._group_members
        now = _now()
        key = {"connection_id": connection_id, "site_id": site_id, "group_id": group_id}
        with self._engine.begin() as conn:
            current = conn.execute(
                sa.select(g.c.generation, g.c.status)
                .where(g.c.connection_id == connection_id, g.c.site_id == site_id, g.c.group_id == group_id)
                .with_for_update()
            ).one_or_none()
            generation = 1 if current is None else int(current.generation) + 1
            values = {
                "title": title,
                "generation": generation,
                "status": status,
                "completed_at": now,
                "last_attempt_at": now,
                "last_attempt_status": "ok",
                "last_error": None,
            }
            if current is None:
                conn.execute(sa.insert(g).values(**key, **values))
            else:
                conn.execute(
                    sa.update(g)
                    .where(g.c.connection_id == connection_id, g.c.site_id == site_id, g.c.group_id == group_id)
                    .values(**values)
                )
            rows = [
                {**key, "generation": generation, "principal_kind": p.kind, "principal_ref": p.ref}
                for p in sorted(set(members))
            ]
            if rows:
                conn.execute(sa.insert(m), rows)
            conn.execute(
                sa.delete(m).where(
                    m.c.connection_id == connection_id,
                    m.c.site_id == site_id,
                    m.c.group_id == group_id,
                    m.c.generation < generation,
                )
            )
        return None if current is None else str(current.status)

    def record_site_group_attempt_failed(
        self, connection_id: str, site_id: str, group_id: str, *, title: str | None, error: str
    ) -> None:
        g = self._groups
        now = _now()
        stmt = pg_insert(g).values(
            connection_id=connection_id,
            site_id=site_id,
            group_id=group_id,
            title=title,
            status="error",
            last_attempt_at=now,
            last_attempt_status="failed",
            last_error=error[:2000],
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["connection_id", "site_id", "group_id"],
            set_={"last_attempt_at": now, "last_attempt_status": "failed", "last_error": error[:2000]},
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def record_site_attempt_failed(self, connection_id: str, site_id: str, error: str) -> int:
        g = self._groups
        stmt = (
            sa.update(g)
            .where(g.c.connection_id == connection_id, g.c.site_id == site_id)
            .values(last_attempt_at=_now(), last_attempt_status="failed", last_error=error[:2000])
        )
        with self._engine.begin() as conn:
            return int(conn.execute(stmt).rowcount or 0)

    def site_group_members(self, connection_id: str, site_id: str, group_id: str) -> list[Principal]:
        g, m = self._groups, self._group_members
        stmt = (
            sa.select(m.c.principal_kind, m.c.principal_ref)
            .join(
                g,
                sa.and_(
                    g.c.connection_id == m.c.connection_id,
                    g.c.site_id == m.c.site_id,
                    g.c.group_id == m.c.group_id,
                    g.c.generation == m.c.generation,
                ),
            )
            .where(m.c.connection_id == connection_id, m.c.site_id == site_id, m.c.group_id == group_id)
        )
        with self._engine.connect() as conn:
            return sorted(Principal(k, r) for k, r in conn.execute(stmt))

    def forbidden_site_groups(self, connection_id: str, site_id: str) -> set[str]:
        g = self._groups
        stmt = sa.select(g.c.group_id).where(
            g.c.connection_id == connection_id, g.c.site_id == site_id, g.c.status == "forbidden"
        )
        with self._engine.connect() as conn:
            return {str(r) for r in conn.execute(stmt).scalars()}

    def site_group_status(self, connection_id: str) -> dict[str, int]:
        g = self._groups
        stmt = sa.select(g.c.status, sa.func.count()).where(g.c.connection_id == connection_id).group_by(g.c.status)
        failed = sa.select(sa.func.count()).where(
            g.c.connection_id == connection_id, g.c.last_attempt_status == "failed"
        )
        with self._engine.connect() as conn:
            counts = {status: int(n) for status, n in conn.execute(stmt)}
            counts["last_attempt_failed"] = int(conn.execute(failed).scalar_one())
        return counts

    def upsert_site_policy(
        self,
        connection_id: str,
        site_id: str,
        *,
        web_url: str,
        status: str,
        role_definitions_status: str,
        levels_without_open_items: list[str] | None,
    ) -> None:
        p = self._policies
        values = {
            "web_url": web_url,
            "status": status,
            "fetched_at": _now(),
            "role_definitions_status": role_definitions_status,
            "levels_without_open_items": levels_without_open_items,
        }
        stmt = pg_insert(p).values(connection_id=connection_id, site_id=site_id, **values)
        stmt = stmt.on_conflict_do_update(index_elements=["connection_id", "site_id"], set_=values)
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def site_policies(self, connection_id: str) -> list[dict[str, Any]]:
        p = self._policies
        with self._engine.connect() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    sa.select(
                        p.c.site_id,
                        p.c.web_url,
                        p.c.status,
                        p.c.fetched_at,
                        p.c.role_definitions_status,
                        p.c.levels_without_open_items,
                    ).where(p.c.connection_id == connection_id)
                ).mappings()
            ]
