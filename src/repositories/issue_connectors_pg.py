from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

_SETTABLE = frozenset(
    {"name", "enabled", "opens_threads", "match_email_domains", "filing_cap_per_min", "comment_cap_per_min"}
)

_SELECT = (
    "SELECT c.id, c.name, c.service_account_id, u.email AS service_account_email, "
    "COALESCE(u.active, false) AS service_account_active, c.enabled, c.opens_threads, c.match_email_domains, "
    "c.filing_cap_per_min, c.comment_cap_per_min, c.filing_paused_at, c.filing_paused_reason, c.cursor_epoch, "
    "c.last_feed_read_at, c.last_feed_position, c.created_at, c.created_by, c.updated_at "
    "FROM issue_connectors c LEFT JOIN users u ON u.id = c.service_account_id"
)


class ConnectorNameTaken(Exception):
    pass


@contextmanager
def _name_guard(name: object) -> Iterator[None]:
    try:
        yield
    except IntegrityError as exc:
        if "uq_issue_connectors_name" in str(exc.orig):
            raise ConnectorNameTaken(str(name)) from None
        raise


def _fetch(conn: Connection, where: str, params: dict[str, Any]) -> dict[str, Any] | None:
    row = conn.execute(sa.text(f"{_SELECT} WHERE {where}"), params).mappings().first()
    return dict(row) if row else None


def _fetch_by_id(conn: Connection, connector_id: str) -> dict[str, Any] | None:
    return _fetch(conn, "c.id = :id", {"id": connector_id})


class IssueConnectorsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def get(self, connector_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _fetch_by_id(conn, connector_id)

    def get_by_service_account(self, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _fetch(conn, "c.service_account_id = :user_id", {"user_id": user_id})

    def name_taken(self, name: str) -> bool:
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.text("SELECT 1 FROM issue_connectors WHERE lower(name) = lower(:name)"), {"name": name}
            ).first()
        return found is not None

    def list_all(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(f"{_SELECT} ORDER BY lower(c.name)")).mappings().all()
        return [dict(row) for row in rows]

    def create(
        self,
        *,
        id: str,
        name: str,
        service_account_id: str,
        created_by: str | None,
        opens_threads: bool,
        match_email_domains: list[str],
        filing_cap_per_min: int,
        comment_cap_per_min: int,
    ) -> dict[str, Any]:
        with _name_guard(name), self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO issue_connectors (id, name, service_account_id, opens_threads, match_email_domains, "
                    "filing_cap_per_min, comment_cap_per_min, created_by) VALUES (:id, :name, :service_account_id, "
                    ":opens_threads, CAST(:domains AS text[]), :filing_cap, :comment_cap, :created_by)"
                ),
                {
                    "id": id,
                    "name": name,
                    "service_account_id": service_account_id,
                    "opens_threads": opens_threads,
                    "domains": match_email_domains,
                    "filing_cap": filing_cap_per_min,
                    "comment_cap": comment_cap_per_min,
                    "created_by": created_by,
                },
            )
            row = _fetch_by_id(conn, id)
        assert row is not None
        return row

    def update(
        self, connector_id: str, changes: dict[str, Any], *, resume_filing: bool = False
    ) -> dict[str, Any] | None:
        unknown = set(changes) - _SETTABLE
        if unknown:
            raise ValueError(f"not settable: {sorted(unknown)}")
        sets = [
            f"{column} = CAST(:{column} AS text[])" if column == "match_email_domains" else f"{column} = :{column}"
            for column in sorted(changes)
        ]
        if resume_filing:
            sets += ["filing_paused_at = NULL", "filing_paused_reason = NULL"]
        sets.append("updated_at = now()")
        with _name_guard(changes.get("name")), self._engine.begin() as conn:
            updated = conn.execute(
                sa.text(f"UPDATE issue_connectors SET {', '.join(sets)} WHERE id = :id RETURNING service_account_id"),
                {**changes, "id": connector_id},
            ).first()
            if updated is None:
                return None
            if "name" in changes:
                conn.execute(
                    sa.text("UPDATE users SET name = :name, updated_at = now() WHERE id = :user_id"),
                    {"name": changes["name"], "user_id": updated[0]},
                )
            return _fetch_by_id(conn, connector_id)

    @contextmanager
    def rotation_lock(self, connector_id: str) -> Iterator[bool]:
        with self._engine.begin() as conn:
            found = conn.execute(
                sa.text("SELECT 1 FROM issue_connectors WHERE id = :id FOR UPDATE"), {"id": connector_id}
            ).first()
            yield found is not None

    def bump_cursor_epoch(self, connector_id: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            updated = conn.execute(
                sa.text(
                    "UPDATE issue_connectors SET cursor_epoch = cursor_epoch + 1, updated_at = now() WHERE id = :id"
                ),
                {"id": connector_id},
            ).rowcount
            return _fetch_by_id(conn, connector_id) if updated else None
