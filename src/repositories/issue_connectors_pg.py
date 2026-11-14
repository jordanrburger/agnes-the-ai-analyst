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
            sets += ["filing_paused_at = NULL", "filing_paused_reason = NULL", "last_filing_overrun_at = NULL"]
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

    def record_filing_overrun(
        self, connector_id: str, *, episode_seconds: int, within_seconds: int, reason: str
    ) -> bool:
        earlier_episode = (
            "c.filing_paused_at IS NULL AND c.last_filing_overrun_at > now() - make_interval(secs => :within) "
            "AND c.last_filing_overrun_at <= now() - make_interval(secs => :episode)"
        )
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE issue_connectors c SET "
                    f"filing_paused_at = CASE WHEN {earlier_episode} THEN now() ELSE c.filing_paused_at END, "
                    f"filing_paused_reason = CASE WHEN {earlier_episode} THEN :reason ELSE c.filing_paused_reason END, "
                    "last_filing_overrun_at = CASE WHEN c.last_filing_overrun_at IS NULL OR c.last_filing_overrun_at "
                    "<= now() - make_interval(secs => :episode) THEN now() ELSE c.last_filing_overrun_at END, "
                    "updated_at = now() WHERE c.id = :id RETURNING (c.filing_paused_at = now()) AS paused_now"
                ),
                {"id": connector_id, "within": within_seconds, "episode": episode_seconds, "reason": reason},
            ).first()
        return bool(row and row[0])

    def recent_writes(self, connector_id: str, kind: str, *, window_seconds: int) -> tuple[int, float | None]:
        source = _RECENT[kind]
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT count(*), EXTRACT(EPOCH FROM (now() - min(created_at))) FROM "
                    f"{source} AND connector_id = :id AND created_at > now() - make_interval(secs => :window)"
                ),
                {"id": connector_id, "window": window_seconds},
            ).first()
        assert row is not None
        return int(row[0]), float(row[1]) if row[1] is not None else None

    def over_cap_locked(self, conn: Connection, connector_id: str, kind: str, *, cap: int, window_seconds: int) -> bool:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": f"issue_connector_cap:{kind}:{connector_id}"},
        )
        count = conn.execute(
            sa.text(
                f"SELECT count(*) FROM {_RECENT[kind]} AND connector_id = :id "
                "AND created_at > now() - make_interval(secs => :window)"
            ),
            {"id": connector_id, "window": window_seconds},
        ).scalar_one()
        return int(count) >= cap

    def link_by_thread(self, connector_id: str, thread_ref: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _link(conn, "l.connector_id = :c AND l.thread_ref = :t", {"c": connector_id, "t": thread_ref})

    def link_by_issue(self, connector_id: str, issue_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _link(conn, "l.connector_id = :c AND l.issue_id = :i", {"c": connector_id, "i": issue_id})

    def message(self, connector_id: str, message_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT connector_id, external_message_id, issue_id, comment_id, event_id, direction, "
                        "created_at FROM issue_connector_messages WHERE connector_id = :c AND external_message_id = :m"
                    ),
                    {"c": connector_id, "m": message_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def via_many(self, issue_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not issue_ids:
            return {}
        with self._engine.connect() as conn:
            return _via_links(conn, issue_ids)

    def via(self, issue_id: str, comment_ids: list[str]) -> dict[str, Any]:
        with self._engine.connect() as conn:
            link = _via_links(conn, [issue_id]).get(issue_id)
            comments = (
                conn.execute(
                    sa.text(
                        "SELECT m.comment_id, c.name FROM issue_connector_messages m "
                        "JOIN issue_connectors c ON c.id = m.connector_id "
                        "WHERE m.comment_id = ANY(:ids) AND m.issue_id = :i AND m.direction = 'in'"
                    ),
                    {"ids": list(comment_ids), "i": issue_id},
                ).all()
                if comment_ids
                else []
            )
        return {"link": link, "comments": {row[0]: row[1] for row in comments}}

    def upsert_person(
        self,
        conn: Connection,
        *,
        connector_id: str,
        external_user_id: str,
        display_name: str,
        email: str | None,
        matched_user_id: str | None,
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO issue_connector_people (connector_id, external_user_id, display_name, email, matched_user_id) "
                "VALUES (:c, :u, :n, :e, :m) ON CONFLICT (connector_id, external_user_id) DO UPDATE SET "
                "display_name = EXCLUDED.display_name, email = EXCLUDED.email, "
                "matched_user_id = EXCLUDED.matched_user_id, last_seen_at = now()"
            ),
            {"c": connector_id, "u": external_user_id, "n": display_name, "e": email, "m": matched_user_id},
        )

    def insert_link(
        self,
        conn: Connection,
        *,
        link_id: str,
        issue_id: str,
        connector_id: str,
        role: str,
        thread_ref: str,
        reporter_external_user_id: str | None,
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO issue_connector_links (id, issue_id, connector_id, role, thread_ref, "
                "reporter_external_user_id) VALUES (:id, :i, :c, :r, :t, :u)"
            ),
            {
                "id": link_id,
                "i": issue_id,
                "c": connector_id,
                "r": role,
                "t": thread_ref,
                "u": reporter_external_user_id,
            },
        )

    def insert_inbound_message(
        self, conn: Connection, *, connector_id: str, message_id: str, issue_id: str, comment_id: str | None
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO issue_connector_messages (connector_id, external_message_id, issue_id, comment_id, direction) "
                "VALUES (:c, :m, :i, :k, 'in')"
            ),
            {"c": connector_id, "m": message_id, "i": issue_id, "k": comment_id},
        )


_RECENT = {
    "filing": "issue_connector_links WHERE role = 'origin'",
    "comment": "issue_connector_messages WHERE direction = 'in' AND comment_id IS NOT NULL",
}

_LINK_SELECT = (
    "SELECT l.id, l.issue_id, l.connector_id, l.role, l.thread_ref, l.reporter_external_user_id, l.created_at, "
    "r.number, r.status, r.created_by FROM issue_connector_links l JOIN issue_reports r ON r.id = l.issue_id"
)


def _via_links(conn: Connection, issue_ids: list[str]) -> dict[str, dict[str, Any]]:
    rows = (
        conn.execute(
            sa.text(
                "SELECT DISTINCT ON (l.issue_id) l.issue_id, l.connector_id, c.name, c.service_account_id, "
                "p.display_name AS reporter_name FROM issue_connector_links l "
                "JOIN issue_connectors c ON c.id = l.connector_id "
                "LEFT JOIN issue_connector_people p ON p.connector_id = l.connector_id "
                "AND p.external_user_id = l.reporter_external_user_id "
                "WHERE l.issue_id = ANY(:ids) AND l.role IN ('origin', 'mirror') "
                "ORDER BY l.issue_id, (l.role = 'origin') DESC, l.created_at"
            ),
            {"ids": list(issue_ids)},
        )
        .mappings()
        .all()
    )
    return {row["issue_id"]: dict(row) for row in rows}


def _link(conn: Connection, where: str, params: dict[str, Any]) -> dict[str, Any] | None:
    row = conn.execute(sa.text(f"{_LINK_SELECT} WHERE {where}"), params).mappings().first()
    return dict(row) if row else None
