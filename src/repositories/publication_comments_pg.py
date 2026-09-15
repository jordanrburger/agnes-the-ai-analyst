"""Publication inline comments — POSTGRES-ONLY repository (A3 ratchet).

PG-ONLY, same posture as :mod:`src.repositories.publications_pg`: no DuckDB
sibling, registered ``PG``-only, typed ``501`` on a DuckDB-backed instance.
Schema: migration ``0122_publications``; spec
``docs/superpowers/specs/2026-09-15-publications-design.md`` §11.

A thread anchors to a W3C ``TextQuoteSelector`` (``exact``/``prefix``/
``suffix``) captured against ONE version number — the anchor is text, not a
DOM path, which is what lets the same comment re-anchor onto a later version
whose markup changed.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine


def _thread(mapping: Any) -> dict[str, Any]:
    row = dict(mapping)
    selector = row.get("selector")
    if isinstance(selector, str):
        row["selector"] = json.loads(selector)
    row.setdefault("replies", [])
    return row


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
        selector: dict[str, Any],
        body: str,
        author_user_id: str | None = None,
        author_guest_id: str | None = None,
    ) -> dict[str, Any]:
        thread_id = f"pct_{uuid4().hex[:16]}"
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO publication_comment_threads
                          (id, publication_id, version_number, selector, body, author_user_id, author_guest_id)
                        VALUES (:id, :pid, :n, CAST(:sel AS jsonb), :body, :uid, :gid)
                        RETURNING *
                        """
                    ),
                    {
                        "id": thread_id,
                        "pid": publication_id,
                        "n": version_number,
                        "sel": json.dumps(selector),
                        "body": body,
                        "uid": author_user_id,
                        "gid": author_guest_id,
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

    def list_threads(self, publication_id: str, *, version_number: int | None = None) -> list[dict[str, Any]]:
        """Threads with their replies embedded.

        The replies come back in ONE query keyed on ``thread_id = ANY(:ids)``
        rather than a query per thread: a reader page renders every thread at
        once, and the per-thread version is a textbook N+1.
        """
        where = "publication_id = :pid"
        params: dict[str, Any] = {"pid": publication_id}
        if version_number is not None:
            where += " AND version_number = :n"
            params["n"] = version_number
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

    def set_resolved(self, thread_id: str, *, resolved: bool, by: str | None) -> dict[str, Any]:
        """Resolve or reopen. Reopening clears ``resolved_by``/``resolved_at``
        so a reopened thread never reads as "resolved by someone, some time"."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    UPDATE publication_comment_threads
                       SET resolved = :resolved,
                           resolved_by = CASE WHEN :resolved THEN :by ELSE NULL END,
                           resolved_at = CASE WHEN :resolved THEN current_timestamp ELSE NULL END
                     WHERE id = :id
                    """
                ),
                {"resolved": resolved, "by": by, "id": thread_id},
            )
        thread = self.get_thread(thread_id)
        if thread is None:
            raise KeyError(thread_id)
        return thread

    def delete_thread(self, thread_id: str) -> bool:
        with self._engine.begin() as conn:
            deleted = conn.execute(
                sa.text("DELETE FROM publication_comment_threads WHERE id = :id"), {"id": thread_id}
            ).rowcount
        return bool(deleted)

    def count_threads_referencing(self, publication_id: str, version_number: int, *, open_only: bool = True) -> int:
        """How many threads still anchor to this version — the retention guard.

        Retention must never evict a version an OPEN thread points at, which
        is why ``open_only`` defaults to True: a resolved thread has stopped
        holding its version hostage.
        """
        where = "publication_id = :pid AND version_number = :n"
        if open_only:
            where += " AND resolved = false"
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
        author_guest_id: str | None = None,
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
        return dict(row)

    def thread_bytes(self, thread_id: str) -> int:
        """Bytes of a thread's body plus every reply — the per-thread size cap."""
        with self._engine.connect() as conn:
            total = conn.execute(
                sa.text(
                    """
                    SELECT COALESCE(octet_length(t.body), 0)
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
