"""Artifact comments — POSTGRES-ONLY repository (A3 ratchet).

PG-ONLY, same posture as :mod:`src.repositories.publications_pg`: no DuckDB
sibling, registered ``PG``-only, typed ``501`` on a DuckDB-backed instance.
Schema: migrations ``0122_publications`` and ``0130_artifact_comments_unified``.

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
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine

#: The thread lifecycle (``src.models.publications.COMMENT_STATUSES``).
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
    publication_id: str,
    *,
    version_number: int | None = None,
    status: str | None = None,
    kind: str | None = None,
    author_user_id: str | None = None,
) -> tuple[str, dict[str, Any]]:
    where = ["publication_id = :pid"]
    params: dict[str, Any] = {"pid": publication_id}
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
    # "Own threads only".
    if author_user_id is not None:
        where.append("author_user_id = :uid")
        params["uid"] = author_user_id
    return " AND ".join(where), params


class PublicationCommentsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    # -- threads --------------------------------------------------------
    def create_thread(
        self,
        *,
        publication_id: str,
        version_number: int,
        selector: dict[str, Any] | None,
        body: str,
        title: str | None = None,
        author_user_id: str | None = None,
    ) -> dict[str, Any]:
        """``selector=None`` makes a document comment."""
        thread_id = f"pct_{uuid4().hex[:16]}"
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO publication_comment_threads
                          (id, publication_id, version_number, selector, title, body, author_user_id)
                        VALUES (:id, :pid, :n, CAST(:sel AS jsonb), :title, :body, :uid)
                        RETURNING *
                        """
                    ),
                    {
                        "id": thread_id,
                        "pid": publication_id,
                        "n": version_number,
                        "sel": json.dumps(selector) if selector else None,
                        "title": title,
                        "body": body,
                        "uid": author_user_id,
                    },
                )
                .mappings()
                .one()
            )
        return _thread(row)

    def get_thread(self, thread_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM publication_comment_threads WHERE id = :id"), {"id": thread_id})
                .mappings()
                .first()
            )
            if row is None:
                return None
            thread = _thread(row)
            thread["replies"] = self._replies(conn, [thread_id]).get(thread_id, [])
        return thread

    def list_threads(
        self,
        publication_id: str,
        *,
        version_number: int | None = None,
        status: str | None = None,
        kind: str | None = None,
        author_user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Threads with their replies embedded, oldest first.

        The replies come back in ONE query keyed on ``thread_id = ANY(:ids)``
        rather than a query per thread: a reader page renders every thread at
        once, and the per-thread version is a textbook N+1. Passing an author
        narrows to that author's own threads (the "comments are visible to
        everyone" setting switched off).
        """
        where, params = _filters(
            publication_id,
            version_number=version_number,
            status=status,
            kind=kind,
            author_user_id=author_user_id,
        )
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(f"SELECT * FROM publication_comment_threads WHERE {where} ORDER BY created_at, id"),
                    params,
                )
                .mappings()
                .all()
            )
            threads = [_thread(r) for r in rows]
            replies = self._replies(conn, [t["id"] for t in threads])
        for thread in threads:
            thread["replies"] = replies.get(thread["id"], [])
        return threads

    def counts(self, publication_id: str, *, author_user_id: str | None = None) -> dict[str, int]:
        """``{"open": n, "addressed": n, "dismissed": n}`` — the list's filter."""
        where, params = _filters(publication_id, author_user_id=author_user_id)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT status, COUNT(*) AS n FROM publication_comment_threads WHERE {where} GROUP BY status"),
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
            changed = conn.execute(
                sa.text(
                    f"""
                    UPDATE publication_comment_threads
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
        if not changed:
            return None
        return self.get_thread(thread_id)

    def delete_thread(self, thread_id: str) -> bool:
        with self._engine.begin() as conn:
            deleted = conn.execute(
                sa.text("DELETE FROM publication_comment_threads WHERE id = :id"), {"id": thread_id}
            ).rowcount
        return bool(deleted)

    def count_threads_referencing(self, publication_id: str, version_number: int, *, open_only: bool = True) -> int:
        """How many passage threads still quote this version — the retention
        guard.

        Retention must never evict a version an OPEN passage comment quotes,
        which is why ``open_only`` defaults to True: an addressed or dismissed
        thread has stopped holding its version hostage. A document comment
        quotes nothing, so it never pins a version.
        """
        where = "publication_id = :pid AND version_number = :n AND selector IS NOT NULL"
        if open_only:
            where += " AND status = 'open'"
        with self._engine.connect() as conn:
            count = conn.execute(
                sa.text(f"SELECT COUNT(*) FROM publication_comment_threads WHERE {where}"),
                {"pid": publication_id, "n": version_number},
            ).scalar()
        return int(count or 0)

    # -- replies --------------------------------------------------------
    def add_reply(
        self,
        thread_id: str,
        *,
        body: str,
        author_user_id: str | None = None,
    ) -> dict[str, Any]:
        reply_id = f"pcr_{uuid4().hex[:16]}"
        with self._engine.begin() as conn:
            exists = conn.execute(
                sa.text("SELECT 1 FROM publication_comment_threads WHERE id = :id"), {"id": thread_id}
            ).scalar()
            if exists is None:
                raise KeyError(thread_id)
            row = (
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO publication_comment_replies
                          (id, thread_id, body, author_user_id)
                        VALUES (:id, :tid, :body, :uid)
                        RETURNING *
                        """
                    ),
                    {
                        "id": reply_id,
                        "tid": thread_id,
                        "body": body,
                        "uid": author_user_id,
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def thread_bytes(self, thread_id: str) -> int:
        """Bytes of a passage thread's body plus every reply — the per-thread
        size cap. A document comment's own body has its own (larger) bound,
        so only its replies count here."""
        with self._engine.connect() as conn:
            total = conn.execute(
                sa.text(
                    """
                    SELECT CASE WHEN t.selector IS NULL THEN 0 ELSE COALESCE(octet_length(t.body), 0) END
                           + COALESCE((SELECT SUM(octet_length(r.body)) FROM publication_comment_replies r
                                        WHERE r.thread_id = t.id), 0)
                      FROM publication_comment_threads t
                     WHERE t.id = :id
                    """
                ),
                {"id": thread_id},
            ).scalar()
        return int(total or 0)

    # -- helpers --------------------------------------------------------
    def _replies(self, conn: Any, thread_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        if not thread_ids:
            return {}
        rows = (
            conn.execute(
                sa.text(
                    "SELECT * FROM publication_comment_replies WHERE thread_id = ANY(:ids) ORDER BY created_at, id"
                ),
                {"ids": thread_ids},
            )
            .mappings()
            .all()
        )
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            grouped.setdefault(row["thread_id"], []).append(dict(row))
        return grouped
