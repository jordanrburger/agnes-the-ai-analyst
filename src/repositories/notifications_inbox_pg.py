from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.inbox_roll_up import QUEUE_KIND, roll_up_sql
from src.push.inbox_signal import CLOSED, PENDING, request_drain, request_drain_on_commit
from src.push.statuses import (
    CAPABILITY_STRUCTURED,
    INBOX_EXCLUDED_KINDS,
    INBOX_PUSH_DONE,
    INBOX_PUSH_PENDING,
    INBOX_QUIET_HOURS,
)

_COLUMNS = "id, kind, title, body, url, target_type, target_id, event_key, created_at, read_at, resolved_at, resolution, resolved_by, expires_at"

_ACTIVITY_AT = "COALESCE(resolved_at, created_at)"
_SHOWN = (
    "(visible_after IS NULL OR visible_after <= COALESCE(resolved_at, now())) "
    "AND (expires_at IS NULL OR expires_at > COALESCE(resolved_at, now()))"
)
_NEEDS_YOU = "(kind = ANY(CAST(:nyk AS text[])) AND resolved_at IS NULL)"
_OFF_INBOX = (
    "kind NOT IN ('agent_schedule_attention') AND NOT (target_type = 'artifact' AND target_id IS NOT NULL "
    "AND EXISTS (SELECT 1 FROM artifacts hidden WHERE hidden.id = notifications.target_id "
    f"AND hidden.import_state IS NOT NULL)) AND {_SHOWN}"
)


def _off_inbox() -> str:
    from src.artifacts.lifecycle import hidden_inbox_kinds

    hidden = hidden_inbox_kinds()
    if not hidden:
        return _OFF_INBOX
    return _OFF_INBOX + " AND kind NOT IN (" + ", ".join(f"'{kind}'" for kind in hidden) + ")"


def _off_inbox_now() -> str:
    return _off_inbox().replace("now()", "clock_timestamp()")


_PUSHED = "NOT (CAST(:kind AS text) = ANY(CAST(:xk AS text[])))"
_PUSH_ON_INSERT = f"CASE WHEN {_PUSHED} THEN '{INBOX_PUSH_PENDING}' END, CASE WHEN {_PUSHED} THEN 1 ELSE 0 END"
_PUSH_PARAMS = {"xk": sorted(INBOX_EXCLUDED_KINDS)}


def _push_on_change(alertable: str) -> str:
    occurred = f"({_PUSHED} AND ({alertable}))"
    return (
        f"push_state = CASE WHEN {occurred} THEN '{INBOX_PUSH_PENDING}' ELSE notifications.push_state END, "
        f"push_generation = notifications.push_generation + CASE WHEN {occurred} THEN 1 ELSE 0 END"
    )


def push_on_reopen() -> str:
    excluded = ", ".join(f"'{kind}'" for kind in sorted(INBOX_EXCLUDED_KINDS))
    pushed = f"notifications.kind NOT IN ({excluded})"
    return (
        f"push_state = CASE WHEN {pushed} THEN '{INBOX_PUSH_PENDING}' ELSE notifications.push_state END, "
        f"push_generation = notifications.push_generation + CASE WHEN {pushed} THEN 1 ELSE 0 END"
    )


_HAS_CAPABLE_PHONE = (
    "EXISTS (SELECT 1 FROM push_devices pd WHERE pd.user_id = u.id AND pd.disabled_at IS NULL "
    f"AND '{CAPABILITY_STRUCTURED}' = ANY(pd.capabilities))"
)
_BULK_PUSHED = f"({_PUSHED} AND {_HAS_CAPABLE_PHONE})"
_BULK_PUSH_ON_INSERT = (
    f"CASE WHEN {_BULK_PUSHED} THEN '{INBOX_PUSH_PENDING}' END, CASE WHEN {_BULK_PUSHED} THEN 1 ELSE 0 END"
)


def _signalled(changed: int, mode: str) -> int:
    if changed:
        request_drain(mode)
    return changed


def _signalled_on(conn: Connection, changed: int, mode: str) -> int:
    if changed:
        request_drain_on_commit(conn, mode)
    return changed


KEPT_WHILE_OPEN_KINDS = ("agent_flag", "app_notice_needs_you")
_SECTIONS = {"needs_you": _NEEDS_YOU, "updates": f"NOT {_NEEDS_YOU}"}


def _section_clause(section: str) -> str:
    if section not in _SECTIONS:
        raise ValueError(f"unknown notification section: {section}")
    return _SECTIONS[section]


class NotificationsInboxPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def add(
        self,
        *,
        user_id: str,
        kind: str,
        title: str,
        event_key: str,
        body: str | None = None,
        url: str | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
        visible_after: datetime | None = None,
        expires_at: datetime | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            return self.add_on(
                conn,
                user_id=user_id,
                kind=kind,
                title=title,
                event_key=event_key,
                body=body,
                url=url,
                target_type=target_type,
                target_id=target_id,
                visible_after=visible_after,
                expires_at=expires_at,
            )

    def add_on(
        self,
        conn: Connection,
        *,
        user_id: str,
        kind: str,
        title: str,
        event_key: str,
        body: str | None = None,
        url: str | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
        visible_after: datetime | None = None,
        expires_at: datetime | None = None,
    ) -> bool:
        result = conn.execute(
            sa.text(
                "INSERT INTO notifications "
                "(id, user_id, kind, title, body, url, target_type, target_id, event_key, visible_after, expires_at, "
                "push_state, push_generation) "
                "SELECT CAST(:id AS text), CAST(:uid AS text), CAST(:kind AS text), CAST(:title AS text), "
                "CAST(:body AS text), CAST(:url AS text), CAST(:tt AS text), CAST(:tid AS text), CAST(:ek AS text), "
                f"CAST(:va AS timestamptz), CAST(:xa AS timestamptz), {_PUSH_ON_INSERT} "
                "WHERE EXISTS (SELECT 1 FROM users WHERE id = :uid) "
                "ON CONFLICT (user_id, event_key) DO NOTHING"
            ),
            {
                "id": uuid.uuid4().hex,
                "uid": user_id,
                "kind": kind,
                "title": title,
                "body": body,
                "url": url,
                "tt": target_type,
                "tid": target_id,
                "ek": event_key,
                "va": visible_after,
                "xa": expires_at,
                **_PUSH_PARAMS,
            },
        )
        return bool(_signalled_on(conn, int(result.rowcount or 0), PENDING))

    def upsert_rolling(
        self,
        *,
        user_id: str,
        kind: str,
        title: str,
        event_key: str,
        rearm: bool,
        body: str | None = None,
        url: str | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            return self.upsert_rolling_on(
                conn,
                user_id=user_id,
                kind=kind,
                title=title,
                event_key=event_key,
                rearm=rearm,
                body=body,
                url=url,
                target_type=target_type,
                target_id=target_id,
            )

    def upsert_rolling_on(
        self,
        conn: Connection,
        *,
        user_id: str,
        kind: str,
        title: str,
        event_key: str,
        rearm: bool,
        body: str | None = None,
        url: str | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
    ) -> bool:
        existing = conn.execute(
            sa.text("SELECT resolved_at FROM notifications WHERE user_id = :uid AND event_key = :ek FOR UPDATE"),
            {"uid": user_id, "ek": event_key},
        ).first()
        announce = bool(rearm) or (existing is not None and existing[0] is not None)
        row = conn.execute(
            sa.text(
                "INSERT INTO notifications "
                "(id, user_id, kind, title, body, url, target_type, target_id, event_key, push_state, push_generation) "
                "SELECT CAST(:id AS text), CAST(:uid AS text), CAST(:kind AS text), CAST(:title AS text), "
                "CAST(:body AS text), CAST(:url AS text), CAST(:tt AS text), CAST(:tid AS text), CAST(:ek AS text), "
                f"{_PUSH_ON_INSERT} "
                "WHERE EXISTS (SELECT 1 FROM users WHERE id = :uid) "
                "ON CONFLICT (user_id, event_key) DO UPDATE SET "
                "kind = EXCLUDED.kind, title = EXCLUDED.title, body = EXCLUDED.body, url = EXCLUDED.url, "
                "target_type = EXCLUDED.target_type, target_id = EXCLUDED.target_id, "
                "read_at = CASE WHEN :rearm THEN NULL ELSE notifications.read_at END, "
                "resolved_at = NULL, resolution = NULL, resolved_by = NULL, "
                "created_at = CASE WHEN :rearm THEN now() ELSE notifications.created_at END, "
                + _push_on_change(
                    "notifications.resolved_at IS NOT NULL "
                    "OR (CAST(:rearm AS boolean) AND notifications.read_at IS NOT NULL)"
                )
                + " "
                "RETURNING (xmax = 0) AS inserted"
            ),
            {
                "id": uuid.uuid4().hex,
                "uid": user_id,
                "kind": kind,
                "title": title,
                "body": body,
                "url": url,
                "tt": target_type,
                "tid": target_id,
                "ek": event_key,
                "rearm": announce,
                **_PUSH_PARAMS,
            },
        ).first()
        _signalled_on(conn, 1 if row is not None else 0, PENDING)
        return row is not None and (bool(row[0]) or announce)

    def upsert_rolling_many(
        self,
        *,
        user_ids: list[str],
        kind: str,
        title: str,
        event_key: str,
        body: str | None = None,
        url: str | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
    ) -> list[str]:
        with self._engine.begin() as conn:
            return self.upsert_rolling_many_on(
                conn,
                user_ids=user_ids,
                kind=kind,
                title=title,
                event_key=event_key,
                body=body,
                url=url,
                target_type=target_type,
                target_id=target_id,
            )

    def upsert_rolling_many_on(
        self,
        conn: Connection,
        *,
        user_ids: list[str],
        kind: str,
        title: str,
        event_key: str,
        body: str | None = None,
        url: str | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
    ) -> list[str]:
        rows = conn.execute(
            sa.text(
                "INSERT INTO notifications "
                "(id, user_id, kind, title, body, url, target_type, target_id, event_key, push_state, push_generation) "
                "SELECT replace(gen_random_uuid()::text, '-', ''), u.id, CAST(:kind AS text), "
                "CAST(:title AS text), CAST(:body AS text), CAST(:url AS text), CAST(:tt AS text), "
                f"CAST(:tid AS text), CAST(:ek AS text), {_BULK_PUSH_ON_INSERT} "
                "FROM users u WHERE u.id = ANY(CAST(:uids AS text[])) "
                "ON CONFLICT (user_id, event_key) DO UPDATE SET "
                "kind = EXCLUDED.kind, title = EXCLUDED.title, body = EXCLUDED.body, url = EXCLUDED.url, "
                "target_type = EXCLUDED.target_type, target_id = EXCLUDED.target_id, "
                "read_at = NULL, resolved_at = NULL, resolution = NULL, resolved_by = NULL, created_at = now(), "
                + _push_on_change(
                    "EXCLUDED.push_state IS NOT NULL "
                    "AND (notifications.resolved_at IS NOT NULL OR notifications.read_at IS NOT NULL)"
                )
                + " RETURNING user_id"
            ),
            {
                "uids": list(user_ids),
                "kind": kind,
                "title": title,
                "body": body,
                "url": url,
                "tt": target_type,
                "tid": target_id,
                "ek": event_key,
                **_PUSH_PARAMS,
            },
        ).all()
        _signalled_on(conn, len(rows), PENDING)
        return [str(r[0]) for r in rows]

    def resolve_except(self, event_key: str, keep_user_ids: list[str], resolution: str | None = None) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE notifications SET resolved_at = now(), resolution = CAST(:res AS text) "
                    "WHERE event_key = :ek AND resolved_at IS NULL AND NOT (user_id = ANY(CAST(:keep AS text[])))"
                ),
                {"ek": event_key, "keep": list(keep_user_ids), "res": resolution},
            )
            return _signalled(int(result.rowcount or 0), CLOSED)

    def show_open_by(self, kind: str, event_key: str, at: datetime) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE notifications SET visible_after = CAST(:at AS timestamptz) "
                    "WHERE kind = :kind AND event_key = :ek AND resolved_at IS NULL "
                    "AND visible_after > CAST(:at AS timestamptz)"
                ),
                {"kind": kind, "ek": event_key, "at": at},
            )
        return int(result.rowcount or 0)

    def open_target_pairs(
        self, kind: str, target_type: str, *, target_id: str | None = None, target_prefix: str | None = None
    ) -> list[tuple[str, str]]:
        with self._engine.connect() as conn:
            return self.open_target_pairs_on(conn, kind, target_type, target_id=target_id, target_prefix=target_prefix)

    def open_target_pairs_on(
        self,
        conn: Connection,
        kind: str,
        target_type: str,
        *,
        target_id: str | None = None,
        target_prefix: str | None = None,
    ) -> list[tuple[str, str]]:
        sql = (
            "SELECT user_id, target_id FROM notifications "
            "WHERE kind = :kind AND target_type = :tt AND target_id IS NOT NULL AND resolved_at IS NULL"
        )
        params: dict[str, Any] = {"kind": kind, "tt": target_type}
        if target_id is not None:
            sql += " AND target_id = :tid"
            params["tid"] = target_id
        if target_prefix is not None:
            sql += " AND starts_with(target_id, :tp)"
            params["tp"] = target_prefix
        rows = conn.execute(sa.text(sql), params).all()
        return [(str(user_id), str(target)) for user_id, target in rows]

    def open_by_event_prefix(self, kind: str, prefix: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT user_id, event_key, title, url, target_type, target_id FROM notifications "
                        "WHERE kind = :kind AND resolved_at IS NULL AND starts_with(event_key, :prefix) "
                        "ORDER BY created_at"
                    ),
                    {"kind": kind, "prefix": prefix},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def recipients_by_event_key(self, kind: str, event_keys: Sequence[str]) -> list[dict[str, Any]]:
        if not event_keys:
            return []
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT event_key, user_id, resolved_at IS NULL AS open, created_at FROM notifications "
                        "WHERE kind = :kind AND event_key = ANY(CAST(:keys AS text[]))"
                    ),
                    {"kind": kind, "keys": list(event_keys)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def open_by_event_suffix(self, kind: str, prefix: str, suffix: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT user_id, event_key, title, url, target_type, target_id FROM notifications "
                        "WHERE kind = :kind AND resolved_at IS NULL AND starts_with(event_key, :prefix) "
                        "AND right(event_key, char_length(CAST(:suffix AS text))) = :suffix ORDER BY created_at"
                    ),
                    {"kind": kind, "prefix": prefix, "suffix": suffix},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def open_for_target(self, user_id: str, kind: str, target_type: str, target_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, event_key, body, created_at FROM notifications "
                        "WHERE user_id = :uid AND kind = :kind AND target_type = :tt AND target_id = :ti "
                        "AND resolved_at IS NULL ORDER BY created_at DESC, id DESC"
                    ),
                    {"uid": user_id, "kind": kind, "tt": target_type, "ti": target_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def open_target_rows(self, kind: str, target_type: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT user_id, target_id, title, body, url FROM notifications "
                        "WHERE kind = :kind AND target_type = :tt AND target_id IS NOT NULL AND resolved_at IS NULL"
                    ),
                    {"kind": kind, "tt": target_type},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def update_open_text(
        self,
        kind: str,
        target_type: str,
        target_id: str,
        *,
        title: str,
        body: str | None,
        url: str | None,
    ) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE notifications SET title = :title, body = :body, url = :url "
                    "WHERE kind = :kind AND target_type = :tt AND target_id = :tid AND resolved_at IS NULL "
                    "AND (title IS DISTINCT FROM :title OR body IS DISTINCT FROM :body OR url IS DISTINCT FROM :url)"
                ),
                {"kind": kind, "tt": target_type, "tid": target_id, "title": title, "body": body, "url": url},
            )
            return int(result.rowcount or 0)

    def resolve_target_except_users(
        self, kind: str, target_type: str, keep_user_ids: list[str], resolution: str | None = None
    ) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE notifications SET resolved_at = now(), resolution = CAST(:res AS text) "
                    "WHERE kind = :kind AND target_type = :tt AND target_id IS NOT NULL AND resolved_at IS NULL "
                    "AND NOT (user_id = ANY(CAST(:keep AS text[])))"
                ),
                {"kind": kind, "tt": target_type, "keep": list(keep_user_ids), "res": resolution},
            )
            return _signalled(int(result.rowcount or 0), CLOSED)

    def list_for_user(
        self,
        user_id: str,
        *,
        unread_only: bool = False,
        limit: int = 50,
        before: tuple[datetime, str] | None = None,
        section: str | None = None,
        needs_you_kinds: Sequence[str] = (),
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = :uid", _off_inbox()]
        params: dict[str, Any] = {"uid": user_id, "limit": limit, "nyk": list(needs_you_kinds)}
        if unread_only:
            clauses.append("read_at IS NULL AND resolved_at IS NULL")
        if section is not None:
            clauses.append(_section_clause(section))
        if before is not None:
            clauses.append(f"({_ACTIVITY_AT}, id) < (:before_at, :before_id)")
            params["before_at"], params["before_id"] = before
        sql = (
            f"SELECT {_COLUMNS} FROM notifications WHERE {' AND '.join(clauses)} "
            f"ORDER BY {_ACTIVITY_AT} DESC, id DESC LIMIT :limit"
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(sa.text(sql), params).mappings().all()]

    def get_for_user(self, user_id: str, notification_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM notifications WHERE id = :id AND user_id = :uid AND {_off_inbox()}"
                    ),
                    {"id": notification_id, "uid": user_id},
                )
                .mappings()
                .first()
            )
        return None if row is None else dict(row)

    def push_view(self, user_id: str, notification_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return self.push_view_on(conn, user_id, notification_id)

    def push_view_on(self, conn: Connection, user_id: str, notification_id: str) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    f"SELECT {_COLUMNS}, push_generation, ({_off_inbox_now()}) AS shown FROM notifications "
                    "WHERE id = :id AND user_id = :uid"
                ),
                {"id": notification_id, "uid": user_id},
            )
            .mappings()
            .first()
        )
        return None if row is None else dict(row)

    def by_event_key(self, user_id: str, event_key: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT id, expires_at FROM notifications WHERE user_id = :uid AND event_key = :ek"),
                    {"uid": user_id, "ek": event_key},
                )
                .mappings()
                .first()
            )
        return None if row is None else dict(row)

    def claim_pending_push_on(self, conn: Connection, *, limit: int, max_age_minutes: int) -> list[dict[str, Any]]:
        rows = (
            conn.execute(
                sa.text(
                    "SELECT id, user_id, kind, event_key, target_type, target_id, push_generation, expires_at, "
                    f"(read_at IS NULL AND resolved_at IS NULL AND ({_off_inbox()}) "
                    "AND GREATEST(created_at, COALESCE(visible_after, created_at)) "
                    "> now() - make_interval(mins => :age) "
                    f"AND NOT ({roll_up_sql()} AND EXISTS (SELECT 1 FROM push_deliveries d "
                    "WHERE d.notification_id = notifications.id AND d.kind = 'inbox' "
                    "AND d.status IN ('queued', 'retry', 'sending', 'sent', 'suppressed_burst') "
                    "AND d.created_at > now() - make_interval(hours => :quiet)))) AS due "
                    f"FROM notifications WHERE push_state = '{INBOX_PUSH_PENDING}' "
                    "AND (visible_after IS NULL OR visible_after <= now()) "
                    "ORDER BY created_at, id LIMIT :limit FOR UPDATE OF notifications SKIP LOCKED"
                ),
                {"limit": limit, "age": max_age_minutes, "quiet": INBOX_QUIET_HOURS},
            )
            .mappings()
            .all()
        )
        return [dict(r) for r in rows]

    def suppress_pending_push(self, *, limit: int) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    f"UPDATE notifications SET push_state = '{INBOX_PUSH_DONE}' WHERE id IN ("
                    f"SELECT id FROM notifications WHERE push_state = '{INBOX_PUSH_PENDING}' "
                    "AND (visible_after IS NULL OR visible_after <= now()) "
                    "ORDER BY created_at, id LIMIT :limit FOR UPDATE SKIP LOCKED)"
                ),
                {"limit": limit},
            )
        return int(result.rowcount or 0)

    def mark_push_done_on(self, conn: Connection, notification_ids: Sequence[str]) -> int:
        result = conn.execute(
            sa.text(
                f"UPDATE notifications SET push_state = '{INBOX_PUSH_DONE}' "
                f"WHERE id = ANY(CAST(:ids AS text[])) AND push_state = '{INBOX_PUSH_PENDING}'"
            ),
            {"ids": list(notification_ids)},
        )
        return int(result.rowcount or 0)

    def unread_count(self, user_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "SELECT count(*) FROM notifications "
                        f"WHERE user_id = :uid AND {_off_inbox()} AND read_at IS NULL AND resolved_at IS NULL"
                    ),
                    {"uid": user_id},
                ).scalar()
                or 0
            )

    def counts(self, user_id: str, needs_you_kinds: Sequence[str], upkeep_kinds: Sequence[str] = ()) -> dict[str, int]:
        """The Inbox numbers, one per row: an item that rolls up many (a queue's backlog, a repeat) counts once.

        ``upkeep_kinds`` are the shared workspace upkeep kinds (admin queues, service problems): they stay
        listed in Needs you but leave the personal counts. ``needs_fixing`` counts them, one per queue.
        """
        personal = f"({_NEEDS_YOU} AND NOT (kind = ANY(CAST(:upk AS text[]))))"
        upkeep = f"({_NEEDS_YOU} AND kind = ANY(CAST(:upk AS text[])))"
        fresh = (
            f"{personal} AND COALESCE(visible_after, created_at) > "
            "COALESCE((SELECT seen_at FROM notification_inbox_seen WHERE user_id = :uid), 'epoch'::timestamptz)"
        )
        fixing_key = (
            f"CASE WHEN kind = '{QUEUE_KIND}' THEN 'queue:' || COALESCE("
            f"CASE WHEN target_type = '{QUEUE_KIND}' THEN target_id END, target_type, event_key) "
            "ELSE CAST(id AS text) END"
        )
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT "
                        f"count(*) FILTER (WHERE read_at IS NULL AND resolved_at IS NULL) AS unread, "
                        f"count(*) FILTER (WHERE {personal}) AS needs_you, "
                        f"count(*) FILTER (WHERE {fresh}) AS needs_you_new, "
                        f"count(*) FILTER (WHERE {fresh} AND NOT {roll_up_sql()}) AS needs_you_badge, "
                        f"count(DISTINCT {fixing_key}) FILTER (WHERE {upkeep}) AS needs_fixing, "
                        f"count(*) FILTER (WHERE NOT ({_NEEDS_YOU}) AND read_at IS NULL AND resolved_at IS NULL) "
                        f"AS updates_unread, "
                        f"CAST(floor(extract(epoch FROM statement_timestamp()) * 1000) AS bigint) "
                        f"AS needs_you_new_as_of "
                        f"FROM notifications WHERE user_id = :uid AND {_off_inbox()}"
                    ),
                    {"uid": user_id, "nyk": list(needs_you_kinds), "upk": list(upkeep_kinds)},
                )
                .mappings()
                .one()
            )
        return {
            key: int(row[key] or 0)
            for key in (
                "unread",
                "needs_you",
                "needs_you_new",
                "needs_you_badge",
                "needs_fixing",
                "updates_unread",
                "needs_you_new_as_of",
            )
        }

    def mark_read(self, user_id: str, notification_id: str) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE notifications SET read_at = COALESCE(read_at, now()) "
                    "WHERE id = :id AND user_id = :uid RETURNING id"
                ),
                {"id": notification_id, "uid": user_id},
            ).first()
            return bool(_signalled(1 if row is not None else 0, CLOSED))

    def mark_unread(self, user_id: str, notification_id: str) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text("UPDATE notifications SET read_at = NULL WHERE id = :id AND user_id = :uid RETURNING id"),
                {"id": notification_id, "uid": user_id},
            ).first()
            return row is not None

    def delete(self, user_id: str, notification_id: str, needs_you_kinds: Sequence[str]) -> str:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    f"DELETE FROM notifications WHERE id = :id AND user_id = :uid AND NOT {_NEEDS_YOU} RETURNING id"
                ),
                {"id": notification_id, "uid": user_id, "nyk": list(needs_you_kinds)},
            ).first()
            if row is not None:
                request_drain(CLOSED)
                return "deleted"
            exists = conn.execute(
                sa.text("SELECT 1 FROM notifications WHERE id = :id AND user_id = :uid"),
                {"id": notification_id, "uid": user_id},
            ).first()
            return "needs_you" if exists else "not_found"

    def delete_read_updates(self, user_id: str, needs_you_kinds: Sequence[str]) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    f"DELETE FROM notifications WHERE user_id = :uid AND {_off_inbox()} AND read_at IS NOT NULL AND NOT {_NEEDS_YOU}"
                ),
                {"uid": user_id, "nyk": list(needs_you_kinds)},
            )
            return _signalled(int(result.rowcount or 0), CLOSED)

    def mark_all_read(self, user_id: str, *, section: str | None = None, needs_you_kinds: Sequence[str] = ()) -> int:
        where = f"user_id = :uid AND {_off_inbox()} AND read_at IS NULL AND resolved_at IS NULL AND created_at <= now()"
        if section is not None:
            where += f" AND {_section_clause(section)}"
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(f"UPDATE notifications SET read_at = now() WHERE {where}"),
                {"uid": user_id, "nyk": list(needs_you_kinds)},
            )
            return _signalled(int(result.rowcount or 0), CLOSED)

    def resolve(self, event_key: str, resolution: str | None = None, by_user_id: str | None = None) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE notifications SET resolved_at = now(), resolution = CAST(:res AS text), "
                    "resolved_by = CAST(:by AS text) "
                    "WHERE event_key = :ek AND resolved_at IS NULL"
                ),
                {"ek": event_key, "res": resolution, "by": by_user_id},
            )
            return _signalled(int(result.rowcount or 0), CLOSED)

    def resolve_for_user(
        self, user_id: str, event_key: str, resolution: str | None = None, by_user_id: str | None = None
    ) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE notifications SET resolved_at = now(), resolution = CAST(:res AS text), "
                    "resolved_by = CAST(:by AS text) "
                    "WHERE user_id = :uid AND event_key = :ek AND resolved_at IS NULL"
                ),
                {"uid": user_id, "ek": event_key, "res": resolution, "by": by_user_id},
            )
            return _signalled(int(result.rowcount or 0), CLOSED)

    def reopen(self, event_key: str, resolution: str) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE notifications SET resolved_at = NULL, resolution = NULL, resolved_by = NULL, "
                    f"read_at = NULL, created_at = now(), {push_on_reopen()} "
                    "WHERE event_key = :ek AND resolved_at IS NOT NULL AND resolution = :res"
                ),
                {"ek": event_key, "res": resolution},
            )
            return _signalled(int(result.rowcount or 0), PENDING)

    def mark_seen(self, user_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO notification_inbox_seen (user_id, seen_at) VALUES (:uid, now()) "
                    "ON CONFLICT (user_id) DO UPDATE SET seen_at = now()"
                ),
                {"uid": user_id},
            )

    def resolve_targets_on(
        self, conn: Connection, kind: str, target_type: str, target_ids: list[str], resolution: str | None = None
    ) -> int:
        if not target_ids:
            return 0
        result = conn.execute(
            sa.text(
                "UPDATE notifications SET resolved_at = now(), resolution = CAST(:res AS text) "
                "WHERE kind = :kind AND target_type = :tt AND target_id = ANY(CAST(:tids AS text[])) "
                "AND resolved_at IS NULL"
            ),
            {"kind": kind, "tt": target_type, "tids": list(target_ids), "res": resolution},
        )
        return _signalled_on(conn, int(result.rowcount or 0), CLOSED)

    def resolve_target(
        self,
        kind: str,
        target_type: str,
        target_id: str | None = None,
        resolution: str | None = None,
        user_id: str | None = None,
        except_event_key: str | None = None,
        by_user_id: str | None = None,
        *,
        resolved_at: datetime | None = None,
    ) -> int:
        with self._engine.begin() as conn:
            return self.resolve_target_on(
                conn,
                kind,
                target_type,
                target_id,
                resolution,
                user_id,
                except_event_key,
                by_user_id,
                resolved_at=resolved_at,
            )

    def resolve_target_on(
        self,
        conn: Connection,
        kind: str,
        target_type: str,
        target_id: str | None = None,
        resolution: str | None = None,
        user_id: str | None = None,
        except_event_key: str | None = None,
        by_user_id: str | None = None,
        *,
        keep_user_ids: Sequence[str] = (),
        resolved_at: datetime | None = None,
    ) -> int:
        where = "kind = :kind AND target_type = :tt AND resolved_at IS NULL"
        if target_id is not None:
            where += " AND target_id = :tid"
        if user_id is not None:
            where += " AND user_id = :uid"
        if except_event_key is not None:
            where += " AND event_key <> :xek"
        if keep_user_ids:
            where += " AND NOT (user_id = ANY(CAST(:keep AS text[])))"
        result = conn.execute(
            sa.text(
                "UPDATE notifications SET resolved_at = COALESCE(CAST(:at AS timestamptz), now()), "
                f"resolution = CAST(:res AS text), resolved_by = CAST(:by AS text) WHERE {where}"
            ),
            {
                "kind": kind,
                "tt": target_type,
                "tid": target_id,
                "uid": user_id,
                "res": resolution,
                "xek": except_event_key,
                "by": by_user_id,
                "keep": list(keep_user_ids),
                "at": resolved_at,
            },
        )
        return _signalled_on(conn, int(result.rowcount or 0), CLOSED)

    def prune_older_than(self, days: int) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "DELETE FROM notifications WHERE created_at < now() - make_interval(days => :days) "
                    "AND NOT (kind = ANY(CAST(:kept AS text[])) "
                    "AND (resolved_at IS NULL OR resolved_at >= now() - make_interval(days => :days)))"
                ),
                {"days": int(days), "kept": list(KEPT_WHILE_OPEN_KINDS)},
            )
            return int(result.rowcount or 0)

    def count_since(self, user_id: str, kind: str, since: datetime) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "SELECT count(*) FROM notifications WHERE user_id = :uid AND kind = :kind "
                        "AND created_at >= :since"
                    ),
                    {"uid": user_id, "kind": kind, "since": since},
                ).scalar()
                or 0
            )
