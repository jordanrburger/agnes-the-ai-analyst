from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from src.issue_answer_hold import OUTCOME_REPORTER_RESOLVED
from src.issue_connectors import SCREENSHOT_WAIT_SECONDS
from src.repositories.issue_triage_pg import ANSWER_HELD_SQL, AUTOMATED_COMMENT_SQL

_SETTABLE = frozenset(
    {
        "name",
        "enabled",
        "opens_threads",
        "match_email_domains",
        "filing_cap_per_min",
        "comment_cap_per_min",
        "answers_first",
        "answer_timeout_minutes",
        "shares_people",
    }
)

_SELECT = (
    "SELECT c.id, c.name, c.service_account_id, u.email AS service_account_email, "
    "COALESCE(u.active, false) AS service_account_active, c.enabled, c.opens_threads, c.match_email_domains, "
    "c.filing_cap_per_min, c.comment_cap_per_min, c.answers_first, c.answer_timeout_minutes, c.shares_people, c.filing_paused_at, c.filing_paused_reason, c.cursor_epoch, "
    "c.last_feed_read_at, c.last_feed_position, c.created_at, c.created_by, c.updated_at "
    "FROM issue_connectors c LEFT JOIN users u ON u.id = c.service_account_id"
)


class ConnectorNameTaken(Exception):
    pass


class AnswersFirstTaken(Exception):
    pass


class AckRefused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@contextmanager
def _name_guard(name: object) -> Iterator[None]:
    try:
        yield
    except IntegrityError as exc:
        if "uq_issue_connectors_name" in str(exc.orig):
            raise ConnectorNameTaken(str(name)) from None
        if "uq_issue_connectors_answers_first" in str(exc.orig):
            raise AnswersFirstTaken() from None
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

    def duplicate_originals(self, connector_id: str, issue_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not issue_ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT d.issue_id, d.marked_at, o.id, o.number, o.title, o.page_url, o.source_surface "
                        "FROM issue_duplicates d JOIN issue_reports o ON o.id = d.original_id "
                        "WHERE d.issue_id = ANY(:ids) AND EXISTS (SELECT 1 FROM issue_connector_links l "
                        "WHERE l.issue_id = o.id AND l.connector_id = :c)"
                    ),
                    {"ids": issue_ids, "c": connector_id},
                )
                .mappings()
                .all()
            )
        return {row["issue_id"]: dict(row) for row in rows}

    def thread_opener_names(self) -> list[str]:
        with self._engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text(f"SELECT c.name FROM issue_connectors c WHERE {_OPENS_THREADS} ORDER BY lower(c.name)")
                ).scalars()
            )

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
        shares_people: bool,
        match_email_domains: list[str],
        filing_cap_per_min: int,
        comment_cap_per_min: int,
    ) -> dict[str, Any]:
        with _name_guard(name), self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO issue_connectors (id, name, service_account_id, opens_threads, shares_people, "
                    "match_email_domains, filing_cap_per_min, comment_cap_per_min, created_by) VALUES (:id, :name, "
                    ":service_account_id, :opens_threads, :shares_people, CAST(:domains AS text[]), :filing_cap, "
                    ":comment_cap, :created_by)"
                ),
                {
                    "id": id,
                    "name": name,
                    "service_account_id": service_account_id,
                    "opens_threads": opens_threads,
                    "shares_people": shares_people,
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

    def inbound_comment_issue(self, connector_id: str, comment_id: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text(
                    "SELECT m.issue_id FROM issue_connector_messages m JOIN issue_connector_links l "
                    "ON l.connector_id = m.connector_id AND l.issue_id = m.issue_id "
                    "WHERE m.connector_id = :c AND m.comment_id = :k AND m.direction = 'in'"
                ),
                {"c": connector_id, "k": comment_id},
            ).scalar()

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
        thread_url: str | None,
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO issue_connector_links (id, issue_id, connector_id, role, thread_ref, "
                "reporter_external_user_id, thread_url) VALUES (:id, :i, :c, :r, :t, :u, :url)"
            ),
            {
                "id": link_id,
                "i": issue_id,
                "c": connector_id,
                "r": role,
                "t": thread_ref,
                "u": reporter_external_user_id,
                "url": thread_url,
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

    def request_answer(self, conn: Connection, issue_id: str, connector_id: str, answer_by: datetime) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO issue_connector_events (event_id, issue_id, connector_id, kind, data) "
                f"VALUES ({_NEW_EVENT_ID}, :i, :c, 'answer.requested', "
                "jsonb_build_object('answer_by', CAST(:answer_by AS timestamptz)))"
            ),
            {"i": issue_id, "c": connector_id, "answer_by": answer_by},
        )

    def assign_positions(self, limit: int) -> int:
        with self._engine.connect() as conn:
            waiting = conn.execute(
                sa.text(f"SELECT EXISTS (SELECT 1 {_SEQUENCEABLE})"), {"screenshot_wait": SCREENSHOT_WAIT_SECONDS}
            ).scalar()
        if not waiting:
            return 0
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": _SEQUENCER_LOCK})
            ids = (
                conn.execute(
                    sa.text(f"SELECT e.id {_SEQUENCEABLE} ORDER BY e.id LIMIT :n"),
                    {"n": int(limit), "screenshot_wait": SCREENSHOT_WAIT_SECONDS},
                )
                .scalars()
                .all()
            )
            if not ids:
                return 0
            positions = sorted(
                conn.execute(
                    sa.text("SELECT nextval('issue_connector_event_position_seq') FROM generate_series(1, :n)"),
                    {"n": len(ids)},
                )
                .scalars()
                .all()
            )
            conn.execute(
                sa.text(
                    "UPDATE issue_connector_events e SET position = v.position, positioned_at = clock_timestamp() "
                    "FROM unnest(CAST(:ids AS bigint[]), CAST(:positions AS bigint[])) AS v(id, position) "
                    "WHERE e.id = v.id"
                ),
                {"ids": list(ids), "positions": positions},
            )
            conn.execute(
                sa.text("UPDATE issue_connector_feed_state SET head_position = GREATEST(head_position, :p)"),
                {"p": positions[-1]},
            )
        return len(ids)

    def feed_bounds(self) -> tuple[int, int]:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT purged_through, GREATEST(purged_through, head_position) FROM issue_connector_feed_state"
                )
            ).first()
        return (int(row[0]), int(row[1])) if row else (0, 0)

    def feed_candidates(self, connector_id: str, *, after: int, scan: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT e.event_id, e.position, e.issue_id, e.kind, e.data, e.occurred_at, l.thread_ref, "
                    f"m.move {_visible_events(':c', _EVENT_MOVE)} AND e.position > :p "
                    "ORDER BY e.position LIMIT :scan"
                ),
                {"c": connector_id, "p": after, "scan": scan},
            ).mappings()
            return [dict(row) for row in rows]

    def record_feed_read(self, connector_id: str, position: int) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE issue_connectors SET last_feed_read_at = now(), last_feed_position = :p WHERE id = :c "
                    "AND (last_feed_position IS DISTINCT FROM :p OR last_feed_read_at IS NULL "
                    "OR last_feed_read_at < now() - interval '1 minute')"
                ),
                {"c": connector_id, "p": position},
            )

    def feed_reports(self, issue_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not issue_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT r.id, r.number, r.title, r.body, r.resolution_note, r.page_url, r.context_json, "
                    "r.screenshot_path, r.source_surface, r.created_by, r.created_at, "
                    f"r.created_by_email, {_REPORTER_NAME} AS reporter_name, {_REPORTER_ACCOUNT}, t.responder_id, "
                    "t.responder_kind, h.state AS hold_state, h.answer_by, r.status, r.resolved_by, "
                    "r.external_resolved_by, r.external_key, "
                    "CASE WHEN r.status = 'resolved' THEN (SELECT NULLIF(x.name, '') FROM users x "
                    "WHERE x.id = r.resolved_by OR x.email = r.resolved_by LIMIT 1) END AS resolver_name, "
                    "r.status = 'resolved' AND COALESCE(r.resolved_by = r.created_by OR lower(r.resolved_by) = lower(u.email), FALSE) "
                    "AS resolver_is_reporter, "
                    "CASE WHEN h.state = 'resolved' AND r.resolved_at <= h.ended_at THEN h.outcome END "
                    "AS hold_resolved_outcome, rc.author_kind AS reply_kind, rc.name AS reply_name "
                    "FROM issue_reports r "
                    "LEFT JOIN users u ON u.id = r.created_by LEFT JOIN issue_triage t ON t.issue_id = r.id "
                    f"LEFT JOIN issue_answer_holds h ON h.issue_id = r.id {_RESOLVING_REPLY} WHERE r.id = ANY(:ids)"
                ),
                {"ids": list(issue_ids), "reply_resolved": OUTCOME_REPORTER_RESOLVED},
            ).mappings()
            return {row["id"]: dict(row) for row in rows}

    def feed_comments(self, connector_id: str, comment_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not comment_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"{_COMMENT_SELECT} WHERE c.id = ANY(:ids)"), {"c": connector_id, "ids": list(comment_ids)}
            ).mappings()
            return {row["id"]: dict(row) for row in rows}

    def pending_comments(
        self, connector_id: str, issue_ids: list[str], *, limit: int
    ) -> dict[str, tuple[list[dict[str, Any]], bool]]:
        if not issue_ids:
            return {}
        with self._engine.connect() as conn:
            return _pending(conn, connector_id, issue_ids, limit)

    def visible_comment(self, connector_id: str, comment_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT c.issue_id, l.id AS link_id, r.page_url, r.source_surface FROM issue_comments c "
                        "JOIN issue_connector_links l ON l.issue_id = c.issue_id AND l.connector_id = :c "
                        "JOIN issue_reports r ON r.id = c.issue_id WHERE c.id = :k"
                    ),
                    {"c": connector_id, "k": comment_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def thread_state(self, issue_id: str) -> dict[str, Any]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT r.status, r.page_url, r.source_surface, r.created_by, r.created_by_email, t.responder_id, "
                        f"t.responder_kind, {ANSWER_HELD_SQL} AS held "
                        "FROM issue_reports r LEFT JOIN issue_triage t ON t.issue_id = r.id WHERE r.id = :i"
                    ),
                    {"i": issue_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else {"status": None, "responder_id": None, "responder_kind": None, "held": False}

    def visible_event(self, connector_id: str, event_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT e.event_id, e.issue_id, e.kind, e.data, l.id AS link_id, r.page_url, r.source_surface "
                        f"{_visible_events(':c', 'JOIN issue_reports r ON r.id = e.issue_id')} "
                        "AND e.event_id = :e AND e.position IS NOT NULL"
                    ),
                    {"c": connector_id, "e": event_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def ack(
        self,
        *,
        connector_id: str,
        target: dict[str, Any],
        message_id: str,
        thread_ref: str | None,
        new_link_id: str,
        pending_limit: int,
        thread_url: str | None,
    ) -> dict[str, Any]:
        issue_id, event_id, comment_id = target["issue_id"], target["event_id"], target["comment_id"]
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT 1 FROM issue_reports WHERE id = :i FOR UPDATE"), {"i": issue_id})
            acked = conn.execute(
                sa.text(
                    "SELECT external_message_id FROM issue_connector_messages WHERE connector_id = :c AND "
                    "(event_id = CAST(:e AS text) OR (comment_id = CAST(:k AS text) AND direction = 'out')) "
                    "ORDER BY created_at LIMIT 1"
                ),
                {"c": connector_id, "e": event_id, "k": comment_id},
            ).scalar()
            if acked is not None and acked != message_id:
                raise AckRefused("already_acked_differently")
            link_id = target["link_id"]
            if acked is None:
                if target["kind"] == "thread.requested":
                    if link_id is not None:
                        raise AckRefused("already_acked_differently")
                    link_id = new_link_id
                    conn.execute(
                        sa.text(
                            "INSERT INTO issue_connector_links (id, issue_id, connector_id, role, thread_ref, "
                            "thread_url, created_at) VALUES (:id, :i, :c, 'mirror', :t, :url, clock_timestamp())"
                        ),
                        {"id": link_id, "i": issue_id, "c": connector_id, "t": thread_ref, "url": thread_url},
                    )
                conn.execute(
                    sa.text(
                        "INSERT INTO issue_connector_messages (connector_id, external_message_id, issue_id, comment_id, "
                        "event_id, direction) VALUES (:c, :m, :i, (SELECT id FROM issue_comments WHERE id = :k), "
                        ":e, 'out')"
                    ),
                    {"c": connector_id, "m": message_id, "i": issue_id, "k": comment_id, "e": event_id},
                )
                if event_id is not None:
                    conn.execute(
                        sa.text(
                            "UPDATE issue_connector_links l SET last_acked_at = now(), last_acked_event_id = CASE "
                            "WHEN COALESCE((SELECT position FROM issue_connector_events WHERE event_id = "
                            "l.last_acked_event_id), 0) <= COALESCE((SELECT position FROM issue_connector_events "
                            "WHERE event_id = :e), 0) THEN :e ELSE l.last_acked_event_id END WHERE l.id = :id"
                        ),
                        {"e": event_id, "id": link_id},
                    )
            pending, more = (
                _pending(conn, connector_id, [issue_id], pending_limit).get(issue_id, ([], False))
                if target["kind"] == "thread.requested"
                else ([], False)
            )
        return {"link_id": link_id, "pending": pending, "pending_more": more}

    def links_page(
        self, connector_id: str, *, after: str | None, limit: int, resolved_within_days: int
    ) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT l.id, l.issue_id, l.thread_ref, l.role, r.number, r.title, r.status, r.page_url, "
                    "r.source_surface, r.created_by, r.created_by_email, t.responder_id, t.responder_kind, "
                    f"{ANSWER_HELD_SQL} AS held FROM issue_connector_links l "
                    "JOIN issue_reports r ON r.id = l.issue_id LEFT JOIN issue_triage t ON t.issue_id = l.issue_id "
                    "WHERE l.connector_id = :c AND l.id > :after AND (r.status <> 'resolved' "
                    "OR r.resolved_at > now() - make_interval(days => :days)) ORDER BY l.id LIMIT :n"
                ),
                {"c": connector_id, "after": after or "", "n": limit, "days": resolved_within_days},
            ).mappings()
            return [dict(row) for row in rows]

    def pending_thread_requests(
        self, connector_id: str, *, limit: int, resolved_within_days: int
    ) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT e.event_id, e.issue_id, r.id, e.occurred_at, r.number, r.title, r.body, r.status, "
                    "r.page_url, r.context_json, r.screenshot_path, "
                    f"r.source_surface, {_REPORTER_NAME} AS reporter_name, {_REPORTER_ACCOUNT} "
                    "FROM issue_connector_events e JOIN issue_reports r ON r.id = e.issue_id "
                    "LEFT JOIN users u ON u.id = r.created_by "
                    f"WHERE e.connector_id = :c AND e.position IS NOT NULL AND {_LIVE_REQUEST} "
                    "ORDER BY e.position LIMIT :n"
                ),
                {"c": connector_id, "n": limit, "days": resolved_within_days},
            ).mappings()
            return [dict(row) for row in rows]

    def pending_answer_requests(self, connector_id: str, *, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT h.issue_id, r.id, r.created_at, h.answer_by, r.number, r.title, r.body, r.page_url, "
                    "r.source_surface, r.created_by, "
                    f"r.created_by_email, {_REPORTER_NAME} AS reporter_name, {_REPORTER_ACCOUNT}, "
                    "t.responder_id, "
                    "t.responder_kind, l.thread_ref FROM issue_answer_holds h "
                    "JOIN issue_reports r ON r.id = h.issue_id LEFT JOIN users u ON u.id = r.created_by "
                    "LEFT JOIN issue_triage t ON t.issue_id = h.issue_id "
                    "LEFT JOIN issue_connector_links l ON l.issue_id = h.issue_id AND l.connector_id = :c "
                    "WHERE h.connector_id = :c AND h.state = 'answering' "
                    "AND NOT EXISTS (SELECT 1 FROM issue_connector_events t WHERE t.connector_id = h.connector_id "
                    "AND t.issue_id = h.issue_id AND t.kind = 'thread.requested' AND t.position IS NULL) "
                    "ORDER BY h.answer_by, h.issue_id LIMIT :n"
                ),
                {"c": connector_id, "n": limit},
            ).mappings()
            return [dict(row) for row in rows]

    def unacked_events(self, connector_ids: list[str]) -> dict[str, int]:
        if not connector_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT ids.c, (SELECT count(*) "
                    f"{_visible_events('ids.c')} AND e.kind <> 'answer.requested' "
                    "AND (e.kind <> 'comment.created' OR EXISTS (SELECT 1 FROM "
                    "issue_comments k WHERE k.id = e.data ->> 'comment_id')) "
                    "AND NOT EXISTS (SELECT 1 FROM issue_connector_messages m WHERE m.connector_id = ids.c "
                    "AND (m.event_id = e.event_id OR (e.kind = 'comment.created' "
                    "AND m.comment_id = e.data ->> 'comment_id')))) FROM unnest(CAST(:ids AS text[])) AS ids(c)"
                ),
                {"ids": list(connector_ids)},
            ).all()
        return {row[0]: int(row[1]) for row in rows}

    def purge_events(self, *, older_than_days: int) -> int:
        with self._engine.begin() as conn:
            through = conn.execute(
                sa.text(
                    "SELECT max(position) FROM issue_connector_events WHERE position IS NOT NULL "
                    "AND positioned_at < now() - make_interval(days => :days)"
                ),
                {"days": older_than_days},
            ).scalar()
            if through is None:
                return 0
            purged = conn.execute(
                sa.text(f"DELETE FROM issue_connector_events e WHERE e.position <= :p AND NOT ({_LIVE_REQUEST})"),
                {"p": through, "days": older_than_days},
            ).rowcount
            conn.execute(
                sa.text("UPDATE issue_connector_feed_state SET purged_through = GREATEST(purged_through, :p)"),
                {"p": through},
            )
        return int(purged)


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
                "l.thread_url, p.display_name AS reporter_name FROM issue_connector_links l "
                "JOIN issue_connectors c ON c.id = l.connector_id "
                "LEFT JOIN issue_connector_people p ON p.connector_id = l.connector_id "
                "AND p.external_user_id = l.reporter_external_user_id "
                "WHERE l.issue_id = ANY(:ids) AND l.role IN ('origin', 'mirror') "
                "ORDER BY l.issue_id, (l.role = 'origin') DESC, (l.thread_url IS NOT NULL) DESC, l.created_at"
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


_SEQUENCER_LOCK = "issue_connector_events:sequencer"


_SEQUENCEABLE = (
    "FROM issue_connector_events e WHERE e.position IS NULL "
    "AND NOT EXISTS (SELECT 1 FROM issue_connector_events t JOIN issue_reports s ON s.id = t.issue_id "
    "WHERE t.connector_id = e.connector_id AND t.issue_id = e.issue_id AND t.kind = 'thread.requested' "
    "AND t.position IS NULL AND s.screenshot_expected AND s.screenshot_path IS NULL "
    "AND s.created_at > now() - make_interval(secs => :screenshot_wait))"
)

_LIVE_REQUEST = (
    "e.kind = 'thread.requested' AND e.connector_id IS NOT NULL "
    "AND NOT EXISTS (SELECT 1 FROM issue_connector_messages m WHERE m.connector_id = e.connector_id "
    "AND m.event_id = e.event_id) "
    "AND NOT EXISTS (SELECT 1 FROM issue_connector_links k WHERE k.issue_id = e.issue_id "
    "AND k.connector_id = e.connector_id) "
    "AND EXISTS (SELECT 1 FROM issue_reports q WHERE q.id = e.issue_id AND (q.status <> 'resolved' "
    "OR q.resolved_at > now() - make_interval(days => :days)))"
)
_NEW_EVENT_ID = "'ice_' || replace(gen_random_uuid()::text, '-', '')"
_OPENS_THREADS = "c.enabled AND c.opens_threads"


def request_threads(conn: Connection, issue_id: str) -> int:
    return conn.execute(
        sa.text(
            "INSERT INTO issue_connector_events (event_id, issue_id, connector_id, kind) "
            f"SELECT {_NEW_EVENT_ID}, :i, c.id, 'thread.requested' FROM issue_connectors c "
            f"WHERE {_OPENS_THREADS} ORDER BY c.id"
        ),
        {"i": issue_id},
    ).rowcount


_POSTER_NAME = (
    "(SELECT NULLIF(p.display_name, '') FROM issue_connector_links pl "
    "JOIN issue_connectors pc ON pc.id = pl.connector_id AND pc.service_account_id = r.created_by "
    "JOIN issue_connector_people p ON p.connector_id = pl.connector_id "
    "AND p.external_user_id = pl.reporter_external_user_id "
    "WHERE pl.issue_id = r.id AND pl.role = 'origin' LIMIT 1)"
)
_RESOLVING_REPLY = (
    "LEFT JOIN LATERAL (SELECT c.author_kind, COALESCE(NULLIF(c.author_display_name, ''), "
    "(SELECT NULLIF(a.name, '') FROM users a WHERE a.id = c.author_id), c.author_email) AS name "
    "FROM issue_comments c WHERE h.state = 'resolved' AND h.outcome = :reply_resolved AND r.status = 'resolved' "
    "AND c.issue_id = r.id AND c.author_kind IN ('reporter', 'participant') "
    "AND c.created_at BETWEEN r.resolved_at AND h.ended_at ORDER BY c.created_at DESC LIMIT 1) rc ON TRUE"
)
_REPORTER_NAME = f"COALESCE({_POSTER_NAME}, NULLIF(u.name, ''), r.created_by_email)"
_REPORTER_ACCOUNT = "u.email AS reporter_email, u.kind AS reporter_kind"
_EVENT_MOVE = "LEFT JOIN issue_responder_moves m ON e.kind = 'responder.changed' AND m.id = e.data ->> 'move_id'"


def _visible_events(connector: str, join: str = "") -> str:
    return (
        "FROM issue_connector_events e LEFT JOIN issue_connector_links l "
        f"ON l.issue_id = e.issue_id AND l.connector_id = {connector} {join} "
        f"WHERE (e.connector_id = {connector} OR (e.connector_id IS NULL AND l.created_at <= e.occurred_at))"
    )


_COMMENT_SELECT = (
    "SELECT c.id, c.issue_id, c.body, c.author_kind, c.author_id, c.author_email, c.author_display_name, "
    "(SELECT NULLIF(a.name, '') FROM users a WHERE a.id = c.author_id) AS author_name, "
    f"c.created_at, {AUTOMATED_COMMENT_SQL} AS automated, "
    "(SELECT count(*) FROM issue_comment_uploads u WHERE u.comment_id = c.id "
    "AND u.removed_at IS NULL) AS files, EXISTS (SELECT 1 FROM issue_connector_messages m "
    "WHERE m.connector_id = :c AND m.comment_id = c.id) AS delivered FROM issue_comments c"
)


def _pending(
    conn: Connection, connector_id: str, issue_ids: list[str], limit: int
) -> dict[str, tuple[list[dict[str, Any]], bool]]:
    found: dict[str, list[dict[str, Any]]] = {issue_id: [] for issue_id in issue_ids}
    rows = conn.execute(
        sa.text(
            "SELECT * FROM (SELECT p.*, row_number() OVER (PARTITION BY p.issue_id ORDER BY p.created_at, p.id) AS n "
            f"FROM ({_COMMENT_SELECT} WHERE c.issue_id = ANY(:ids)) p WHERE NOT p.delivered) ranked "
            "WHERE ranked.n <= :n ORDER BY ranked.issue_id, ranked.n"
        ),
        {"c": connector_id, "ids": list(issue_ids), "n": limit + 1},
    ).mappings()
    for row in rows:
        found[row["issue_id"]].append(dict(row))
    return {issue_id: (comments[:limit], len(comments) > limit) for issue_id, comments in found.items()}
