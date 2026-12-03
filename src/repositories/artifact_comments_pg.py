"""Artifact comments — POSTGRES-ONLY repository (A3 ratchet).

PG-ONLY, same posture as :mod:`src.repositories.artifacts_pg`: no DuckDB
sibling, registered ``PG``-only, typed ``501`` on a DuckDB-backed instance.
Schema: migrations ``0153_artifacts`` and ``0161_artifact_comments_unified``.

Two kinds of thread share the table. A **passage** comment anchors to a W3C
``TextQuoteSelector`` (``exact``/``prefix``/``suffix``) captured against ONE
version number — the anchor is text, not a DOM path, which is what lets the
same comment re-anchor onto a later version whose markup changed. A
**document** comment has no anchor (``selector`` is NULL), an optional title
and a long Markdown body. Both carry ``status`` (``open`` / ``addressed`` in
a version / ``dismissed``).

Storage only: who may write, see or move a thread is decided by
``src/artifacts/service.py``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from src.models.artifacts import COMMENT_REACTIONS

_FOREIGN_KEY_VIOLATION = "23503"

#: The thread lifecycle (``src.models.artifacts.COMMENT_STATUSES``).
STATUSES: tuple[str, ...] = ("open", "addressed", "dismissed")
KINDS: tuple[str, ...] = ("passage", "document")


def _thread(mapping: Any) -> dict[str, Any]:
    row = dict(mapping)
    selector = row.get("selector")
    if isinstance(selector, str):
        row["selector"] = json.loads(selector)
    row["kind"] = "passage" if row.get("selector") else "document"
    row.setdefault("replies", [])
    return row


def _filters(
    artifact_id: str,
    *,
    version_number: int | None = None,
    status: str | None = None,
    kind: str | None = None,
    author_user_id: str | None = None,
    origin: str | None = None,
    page_id: str | None = None,
    exclude_page_ids: Collection[str] = (),
    author_guest_id: str | None = None,
) -> tuple[str, dict[str, Any]]:
    where = ["artifact_id = :pid"]
    params: dict[str, Any] = {"pid": artifact_id}
    if exclude_page_ids:
        where.append("NOT (page_id = ANY(:excluded))")
        params["excluded"] = list(exclude_page_ids)
    if page_id is not None:
        where.append("page_id = :page")
        params["page"] = page_id
    if version_number is not None:
        where.append("version_number = :n")
        params["n"] = version_number
    if status is not None:
        where.append("status = :status")
        params["status"] = status
    if kind == "passage":
        where.append("selector IS NOT NULL")
    elif kind == "document":
        where.append("selector IS NULL")
    if origin is not None:
        where.append("origin = :origin")
        params["origin"] = origin
    # "Own threads only".
    if author_user_id is not None:
        where.append("author_user_id = :uid")
        params["uid"] = author_user_id
    if author_guest_id is not None:
        where.append("author_user_id IS NULL AND author_guest_id = :gid")
        params["gid"] = author_guest_id
    return " AND ".join(where), params


class ArtifactCommentsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    # -- threads --------------------------------------------------------
    def create_thread(
        self,
        *,
        artifact_id: str,
        page_id: str | None = None,
        version_number: int,
        selector: dict[str, Any] | None,
        body: str,
        title: str | None = None,
        author_user_id: str | None = None,
        mention_user_ids: list[str] | tuple[str, ...] = (),
        origin: str = "comment",
        events: list[dict[str, Any]] | None = None,
        before_insert: Callable[[Connection], None] | None = None,
        author_guest_id: str | None = None,
        in_transaction: Callable[[Connection], None] | None = None,
        link_assets: Callable[[Connection, str], None] | None = None,
        with_thread: Callable[[Connection, str], None] | None = None,
    ) -> dict[str, Any]:
        """``selector=None`` makes a document comment."""
        thread_id = f"pct_{uuid4().hex[:16]}"
        with self._engine.begin() as conn:
            if before_insert is not None:
                before_insert(conn)
            row = (
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO artifact_comment_threads
                          (id, artifact_id, page_id, version_number, selector, title, body, author_user_id,
                           author_guest_id, origin)
                        VALUES (:id, :pid, :page, :n, CAST(:sel AS jsonb), :title, :body, :uid, :gid, :origin)
                        RETURNING *
                        """
                    ),
                    {
                        "id": thread_id,
                        "pid": artifact_id,
                        "page": page_id,
                        "n": version_number,
                        "sel": json.dumps(selector) if selector else None,
                        "title": title,
                        "body": body,
                        "uid": author_user_id,
                        "gid": author_guest_id,
                        "origin": origin,
                    },
                )
                .mappings()
                .one()
            )
            mentions = self._insert_mentions(conn, thread_id, thread_id, mention_user_ids, author_user_id)
            self._write_events(conn, events, thread_id=thread_id, comment_id=thread_id, mentions=mentions)
            if in_transaction is not None:
                in_transaction(conn)
            if link_assets is not None:
                link_assets(conn, thread_id)
            if with_thread is not None:
                with_thread(conn, thread_id)
        thread = _thread(row)
        thread["mentions"] = mentions
        return thread

    def import_thread(
        self,
        conn: Connection,
        ctx: Any,
        *,
        artifact_id: str,
        page_id: str | None = None,
        version_number: int,
        selector: dict[str, Any] | None,
        title: str | None,
        body: str,
        origin: str,
        status: str,
        addressed_in_version: int | None,
        status_note: str | None,
        status_at: datetime | None,
        imported_author_name: str | None,
        imported_created_at: datetime | None,
        imported_original_id: str,
        imported_status_by_name: str | None,
        replies: list[dict[str, Any]],
    ) -> str:
        if ctx.artifact_id != artifact_id:
            raise ValueError("the import context belongs to another artifact")
        ctx.fence(conn)
        thread_id = f"pct_{uuid4().hex[:16]}"
        settled = status != "open"
        conn.execute(
            sa.text(
                "INSERT INTO artifact_comment_threads (id, artifact_id, page_id, version_number, selector, title, body, "
                "origin, author_user_id, status, addressed_in_version, status_note, status_by, status_at, "
                "imported_author_name, imported_created_at, imported_original_id, imported_status_by_name) "
                "VALUES (:id, :pid, :page, :n, CAST(:sel AS jsonb), :title, :body, :origin, :uid, :status, :addressed, "
                ":note, :by, :status_at, :iauthor, :icreated, :ioriginal, :istatus_by)"
            ),
            {
                "id": thread_id,
                "pid": artifact_id,
                "page": page_id,
                "n": version_number,
                "sel": json.dumps(selector) if selector else None,
                "title": title,
                "body": body,
                "origin": origin,
                "uid": ctx.owner_user_id,
                "status": status,
                "addressed": addressed_in_version if status == "addressed" else None,
                "note": status_note if settled else None,
                "by": ctx.owner_user_id if settled else None,
                "status_at": (status_at or datetime.now(UTC)) if settled else None,
                "iauthor": imported_author_name,
                "icreated": imported_created_at,
                "ioriginal": imported_original_id,
                "istatus_by": imported_status_by_name if settled else None,
            },
        )
        for reply in replies:
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_comment_replies (id, thread_id, body, author_user_id, "
                    "imported_author_name, imported_created_at, imported_original_id) "
                    "VALUES (:id, :tid, :body, :uid, :iauthor, :icreated, :ioriginal)"
                ),
                {
                    "id": f"pcr_{uuid4().hex[:16]}",
                    "tid": thread_id,
                    "body": reply["body"],
                    "uid": ctx.owner_user_id,
                    "iauthor": reply["author_name"],
                    "icreated": reply["created_at"],
                    "ioriginal": reply["original_id"],
                },
            )
        return thread_id

    def get_thread(self, thread_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM artifact_comment_threads WHERE id = :id"), {"id": thread_id})
                .mappings()
                .first()
            )
            if row is None:
                return None
            thread = _thread(row)
            thread["replies"] = self._replies(conn, [thread_id]).get(thread_id, [])
            self._attach_mentions(conn, [thread])
            self._attach_reactions(conn, [thread])
        return thread

    def list_threads(
        self,
        artifact_id: str,
        *,
        version_number: int | None = None,
        status: str | None = None,
        kind: str | None = None,
        author_user_id: str | None = None,
        origin: str | None = None,
        page_id: str | None = None,
        exclude_page_ids: Collection[str] = (),
        author_guest_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Threads with their replies embedded, oldest first.

        The replies come back in ONE query keyed on ``thread_id = ANY(:ids)``
        rather than a query per thread: a reader page renders every thread at
        once, and the per-thread version is a textbook N+1. Passing an author
        narrows to that author's own threads (the "comments are visible to
        everyone" setting switched off).
        """
        where, params = _filters(
            artifact_id,
            version_number=version_number,
            status=status,
            kind=kind,
            author_user_id=author_user_id,
            origin=origin,
            page_id=page_id,
            exclude_page_ids=exclude_page_ids,
            author_guest_id=author_guest_id,
        )
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(f"SELECT * FROM artifact_comment_threads WHERE {where} ORDER BY created_at, id"),
                    params,
                )
                .mappings()
                .all()
            )
            threads = [_thread(r) for r in rows]
            replies = self._replies(conn, [t["id"] for t in threads])
            for thread in threads:
                thread["replies"] = replies.get(thread["id"], [])
            self._attach_mentions(conn, threads)
            self._attach_reactions(conn, threads)
        return threads

    def counts(
        self,
        artifact_id: str,
        *,
        author_user_id: str | None = None,
        page_id: str | None = None,
        exclude_page_ids: Collection[str] = (),
        author_guest_id: str | None = None,
    ) -> dict[str, int]:
        """``{"open": n, "addressed": n, "dismissed": n}`` — the list's filter."""
        where, params = _filters(
            artifact_id,
            author_user_id=author_user_id,
            page_id=page_id,
            exclude_page_ids=exclude_page_ids,
            author_guest_id=author_guest_id,
        )
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT status, COUNT(*) AS n FROM artifact_comment_threads WHERE {where} GROUP BY status"),
                params,
            ).all()
        out = dict.fromkeys(STATUSES, 0)
        for status, n in rows:
            out[str(status)] = int(n)
        return out

    def set_status(
        self,
        thread_id: str,
        *,
        status: str,
        addressed_in_version: int | None = None,
        status_note: str | None = None,
        by: str | None = None,
        expected_status: str | None = None,
        events: list[dict[str, Any]] | None = None,
        before_update: Callable[[Connection], None] | None = None,
    ) -> dict[str, Any] | None:
        """Move a thread to ``status``.

        ``None`` when ``expected_status`` was given and no longer holds — the
        compare-and-set behind an author's withdrawal. Reopening clears the
        version, the note and who/when, so a reopened thread never reads as
        "addressed by someone, some time".
        """
        if status not in STATUSES:
            raise ValueError(f"unknown comment status: {status!r}")
        reopening = status == "open"
        where = "id = :id"
        params: dict[str, Any] = {
            "id": thread_id,
            "status": status,
            "n": addressed_in_version if status == "addressed" else None,
            "note": None if reopening else status_note,
            "by": None if reopening else by,
            "reopening": reopening,
        }
        if expected_status is not None:
            where += " AND status = :expected"
            params["expected"] = expected_status
        with self._engine.begin() as conn:
            if before_update is not None:
                before_update(conn)
            changed = conn.execute(
                sa.text(
                    f"""
                    UPDATE artifact_comment_threads
                       SET status = :status,
                           addressed_in_version = :n,
                           status_note = :note,
                           status_by = :by,
                           status_at = CASE WHEN :reopening THEN NULL ELSE current_timestamp END
                     WHERE {where}
                    """
                ),
                params,
            ).rowcount
            if changed:
                self._write_events(conn, events, thread_id=thread_id, comment_id=thread_id, mentions=[])
        if not changed:
            return None
        return self.get_thread(thread_id)

    def delete_thread(
        self,
        thread_id: str,
        *,
        events: list[dict[str, Any]] | None = None,
        before_delete: Callable[[Connection], None] | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            if before_delete is not None:
                before_delete(conn)
            deleted = conn.execute(
                sa.text("DELETE FROM artifact_comment_threads WHERE id = :id"), {"id": thread_id}
            ).rowcount
            if deleted:
                self._write_events(conn, events, thread_id=thread_id, comment_id=thread_id, mentions=[])
        return bool(deleted)

    def count_threads_referencing(
        self,
        artifact_id: str,
        version_number: int,
        *,
        open_only: bool = True,
        page_id: str | None = None,
        conn: Connection | None = None,
    ) -> int:
        """How many passage threads still quote this version — the retention
        guard.

        Retention must never evict a version an OPEN passage comment quotes,
        which is why ``open_only`` defaults to True: an addressed or dismissed
        thread has stopped holding its version hostage. A document comment
        quotes nothing, so it never pins a version.
        """
        if conn is None:
            with self._engine.connect() as opened:
                return self.count_threads_referencing(
                    artifact_id, version_number, open_only=open_only, page_id=page_id, conn=opened
                )
        where = "artifact_id = :pid AND version_number = :n AND selector IS NOT NULL"
        params: dict[str, Any] = {"pid": artifact_id, "n": version_number}
        if page_id is not None:
            where += " AND page_id = :page"
            params["page"] = page_id
        if open_only:
            where += " AND status = 'open'"
        count = conn.execute(sa.text(f"SELECT COUNT(*) FROM artifact_comment_threads WHERE {where}"), params).scalar()
        return int(count or 0)

    # -- replies --------------------------------------------------------
    def add_reply(
        self,
        thread_id: str,
        *,
        body: str,
        author_user_id: str | None = None,
        mention_user_ids: list[str] | tuple[str, ...] = (),
        events: list[dict[str, Any]] | None = None,
        in_transaction: Callable[[Connection], None] | None = None,
        link_assets: Callable[[Connection, str], None] | None = None,
        author_guest_id: str | None = None,
        before_insert: Callable[[Connection], None] | None = None,
    ) -> dict[str, Any]:
        reply_id = f"pcr_{uuid4().hex[:16]}"
        with self._engine.begin() as conn:
            if before_insert is not None:
                before_insert(conn)
            exists = conn.execute(
                sa.text("SELECT 1 FROM artifact_comment_threads WHERE id = :id"), {"id": thread_id}
            ).scalar()
            if exists is None:
                raise KeyError(thread_id)
            row = (
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO artifact_comment_replies
                          (id, thread_id, body, author_user_id, author_guest_id)
                        VALUES (:id, :tid, :body, :uid, :gid)
                        RETURNING *
                        """
                    ),
                    {
                        "id": reply_id,
                        "tid": thread_id,
                        "body": body,
                        "uid": author_user_id,
                        "gid": author_guest_id,
                    },
                )
                .mappings()
                .one()
            )
            mentions = self._insert_mentions(conn, thread_id, reply_id, mention_user_ids, author_user_id)
            self._write_events(conn, events, thread_id=thread_id, comment_id=reply_id, mentions=mentions)
            if in_transaction is not None:
                in_transaction(conn)
            if link_assets is not None:
                link_assets(conn, reply_id)
        reply = dict(row)
        reply["mentions"] = mentions
        return reply

    def set_reaction(self, *, thread_id: str, target_id: str, user_id: str, reaction: str | None) -> None:
        """Set ``user_id``'s one reaction on a thread's opening comment
        (``target_id == thread_id``) or on one of its replies; ``None`` takes
        it back. ``KeyError`` when the comment no longer exists."""
        if reaction is not None and reaction not in COMMENT_REACTIONS:
            raise ValueError(f"unknown reaction: {reaction!r}")
        params = {
            "target": target_id,
            "uid": user_id,
            "tid": thread_id,
            "rid": None if target_id == thread_id else target_id,
            "reaction": reaction,
        }
        try:
            with self._engine.begin() as conn:
                if reaction is None:
                    conn.execute(
                        sa.text("DELETE FROM artifact_comment_reactions WHERE target_id = :target AND user_id = :uid"),
                        params,
                    )
                    return
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO artifact_comment_reactions (target_id, user_id, thread_id, reply_id, reaction)
                        VALUES (:target, :uid, :tid, :rid, :reaction)
                        ON CONFLICT (target_id, user_id)
                        DO UPDATE SET reaction = EXCLUDED.reaction, created_at = current_timestamp
                        """
                    ),
                    params,
                )
        except IntegrityError as exc:
            if getattr(exc.orig, "sqlstate", None) != _FOREIGN_KEY_VIOLATION:
                raise
            raise KeyError(target_id) from exc

    def thread_bytes(self, thread_id: str) -> int:
        """Bytes of a passage thread's body plus every reply — the per-thread
        size cap. A document comment's own body has its own (larger) bound,
        so only its replies count here."""
        with self._engine.connect() as conn:
            total = conn.execute(
                sa.text(
                    """
                    SELECT CASE WHEN t.selector IS NULL THEN 0 ELSE COALESCE(octet_length(t.body), 0) END
                           + COALESCE((SELECT SUM(octet_length(r.body)) FROM artifact_comment_replies r
                                        WHERE r.thread_id = t.id), 0)
                      FROM artifact_comment_threads t
                     WHERE t.id = :id
                    """
                ),
                {"id": thread_id},
            ).scalar()
        return int(total or 0)

    def get_reply(self, reply_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM artifact_comment_replies WHERE id = :id"), {"id": reply_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def get_mention(self, mention_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM artifact_comment_mentions WHERE id = :id"), {"id": mention_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def mark_mention_delivered(self, mention_id: str, *, error: str | None = None) -> bool:
        with self._engine.begin() as conn:
            done = conn.execute(
                sa.text(
                    "UPDATE artifact_comment_mentions SET delivered_at = now(), last_error = :err "
                    "WHERE id = :id AND delivered_at IS NULL RETURNING 1"
                ),
                {"id": mention_id, "err": error},
            ).first()
        return done is not None

    def mark_mention_email_sent(self, mention_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE artifact_comment_mentions SET email_sent_at = now() WHERE id = :id"),
                {"id": mention_id},
            )

    def stale_pending_mention_ids(self, *, older_than_seconds: int, within_days: int = 7, limit: int = 50) -> list[str]:
        with self._engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text(
                        "SELECT id FROM artifact_comment_mentions WHERE delivered_at IS NULL "
                        "AND created_at < now() - make_interval(secs => :older) "
                        "AND created_at > now() - make_interval(days => :days) "
                        "ORDER BY created_at LIMIT :n"
                    ),
                    {"older": older_than_seconds, "days": within_days, "n": limit},
                ).scalars()
            )

    # -- helpers --------------------------------------------------------
    @staticmethod
    def _write_events(
        conn: Any,
        events: list[dict[str, Any]] | None,
        *,
        thread_id: str,
        comment_id: str,
        mentions: list[dict[str, Any]],
    ) -> None:
        if not events:
            return
        from src.personal_agent.notices import open_notice
        from src.repositories import artifact_events_repo

        repo = artifact_events_repo()
        for event in events:
            if event["kind"] == "mention":
                for mention in mentions:
                    event_id = repo.insert(
                        conn,
                        {
                            **event,
                            "target_user_id": mention["user_id"],
                            "source_ref": mention["id"],
                            "thread_id": thread_id,
                            "comment_id": comment_id,
                        },
                    )
                    open_notice(
                        conn,
                        user_id=mention["user_id"],
                        event_id=event_id,
                        kind="mention",
                        artifact_id=event["artifact_id"],
                        actor_user_id=event.get("actor_user_id"),
                        mention_id=mention["id"],
                    )
            else:
                repo.insert(conn, {**event, "thread_id": thread_id, "comment_id": comment_id})

    @staticmethod
    def _insert_mentions(
        conn: Any, thread_id: str, target_id: str, user_ids: Any, mentioned_by: str | None
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for user_id in dict.fromkeys(user_ids):
            mention_id = f"pcm_{uuid4().hex[:16]}"
            conn.execute(
                sa.text(
                    """
                    INSERT INTO artifact_comment_mentions
                      (id, thread_id, target_id, mentioned_user_id, mentioned_by_user_id)
                    VALUES (:id, :tid, :target, :uid, :by)
                    """
                ),
                {"id": mention_id, "tid": thread_id, "target": target_id, "uid": user_id, "by": mentioned_by},
            )
            out.append({"id": mention_id, "user_id": user_id})
        return out

    @staticmethod
    def _attach_mentions(conn: Any, threads: list[dict[str, Any]]) -> None:
        if not threads:
            return
        rows = (
            conn.execute(
                sa.text(
                    "SELECT id, target_id, mentioned_user_id FROM artifact_comment_mentions "
                    "WHERE thread_id = ANY(:ids) ORDER BY created_at, id"
                ),
                {"ids": [t["id"] for t in threads]},
            )
            .mappings()
            .all()
        )
        by_target: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            by_target.setdefault(row["target_id"], []).append({"id": row["id"], "user_id": row["mentioned_user_id"]})
        for thread in threads:
            thread["mentions"] = by_target.get(thread["id"], [])
            for reply in thread.get("replies") or []:
                reply["mentions"] = by_target.get(reply["id"], [])

    @staticmethod
    def _attach_reactions(conn: Any, threads: list[dict[str, Any]]) -> None:
        if not threads:
            return
        rows = conn.execute(
            sa.text(
                "SELECT target_id, user_id, reaction FROM artifact_comment_reactions "
                "WHERE thread_id = ANY(:ids) ORDER BY created_at, user_id"
            ),
            {"ids": [t["id"] for t in threads]},
        ).all()
        by_target: dict[str, dict[str, list[str]]] = {}
        for target_id, user_id, reaction in rows:
            by_target.setdefault(target_id, {}).setdefault(reaction, []).append(user_id)
        for thread in threads:
            thread["reactions"] = by_target.get(thread["id"], {})
            for reply in thread.get("replies") or []:
                reply["reactions"] = by_target.get(reply["id"], {})

    def _replies(self, conn: Any, thread_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        if not thread_ids:
            return {}
        rows = (
            conn.execute(
                sa.text("SELECT * FROM artifact_comment_replies WHERE thread_id = ANY(:ids) ORDER BY created_at, id"),
                {"ids": thread_ids},
            )
            .mappings()
            .all()
        )
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            grouped.setdefault(row["thread_id"], []).append(dict(row))
        return grouped

    def capability_evidence(
        self,
        *,
        since: datetime,
        limit: int,
        owner_user_id: str | None = None,
        agent_id: str | None = None,
        receiver_id: str | None = None,
    ) -> list[dict[str, Any]]:
        from src.repositories.capability_evidence_pg import live_person_sql

        clauses = [
            "a.trashed_at IS NULL",
            "c.author_user_id IS NOT NULL",
            "c.created_at >= :since",
            "c.author_user_id <> a.owner_user_id",
            live_person_sql("c.author_user_id"),
        ]
        params: dict[str, Any] = {"since": since, "limit": max(1, int(limit))}
        if owner_user_id is not None:
            clauses.append("a.owner_user_id = :owner")
            params["owner"] = owner_user_id
        if agent_id is not None:
            clauses.append("a.created_by_agent_id = :agent")
            params["agent"] = agent_id
        if receiver_id is not None:
            clauses.append("c.author_user_id = :receiver")
            params["receiver"] = receiver_id
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "WITH c AS ("
                        "SELECT t.artifact_id, t.author_user_id, t.created_at FROM artifact_comment_threads t "
                        "UNION ALL "
                        "SELECT t.artifact_id, r.author_user_id, r.created_at FROM artifact_comment_replies r "
                        "JOIN artifact_comment_threads t ON t.id = r.thread_id) "
                        "SELECT c.artifact_id AS ref, a.owner_user_id, a.created_by_agent_id, "
                        "c.author_user_id AS receiver_user_id, min(c.created_at) AS occurred_at "
                        "FROM c JOIN artifacts a ON a.id = c.artifact_id "
                        f"WHERE {' AND '.join(clauses)} "
                        "GROUP BY c.artifact_id, a.owner_user_id, a.created_by_agent_id, c.author_user_id "
                        "ORDER BY occurred_at DESC, c.artifact_id LIMIT :limit"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]
