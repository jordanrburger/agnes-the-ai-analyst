"""Artifact feedback — POSTGRES-ONLY repository (A3 ratchet).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no DuckDB sibling; registered ``PG``-only in
:data:`src.repositories._REGISTRY`; resolving it on a DuckDB-backed instance
raises :class:`src.repositories.RequiresPostgresBackend` (a typed ``501`` at
the API). Schema: migration ``0127_artifact_feedback``, model
``src.models.publications.ArtifactFeedback``.

Storage only. WHO may submit, see or resolve feedback — and the bounds on
body and title — are decided by ``src/artifacts/service.py``, the single
caller; this layer trusts its arguments apart from the status vocabulary,
which the table's CHECK constraint also pins.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine

#: The feedback lifecycle (``src.models.publications.FEEDBACK_STATUSES``).
STATUSES: tuple[str, ...] = ("open", "addressed", "dismissed")


class ArtifactFeedbackPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def create(
        self,
        *,
        publication_id: str,
        version_number: int,
        body_markdown: str,
        author_label: str,
        title: str | None = None,
        author_user_id: str | None = None,
        author_guest_id: str | None = None,
    ) -> dict[str, Any]:
        if not author_user_id and not author_guest_id:
            raise ValueError("feedback needs an author (a user or a guest)")
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO artifact_feedback
                          (id, publication_id, version_number, author_user_id, author_guest_id,
                           author_label, title, body_markdown, status, created_at, updated_at)
                        VALUES (:id, :pid, :n, :uid, :gid, :label, :title, :body, 'open',
                                current_timestamp, current_timestamp)
                        RETURNING *
                        """
                    ),
                    {
                        "id": f"afb_{uuid4().hex[:16]}",
                        "pid": publication_id,
                        "n": int(version_number),
                        "uid": author_user_id,
                        "gid": author_guest_id,
                        "label": author_label,
                        "title": title,
                        "body": body_markdown,
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def get(self, publication_id: str, feedback_id: str) -> dict[str, Any] | None:
        """One feedback row, scoped to its artifact — a feedback id from
        another artifact is simply not found."""
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM artifact_feedback WHERE id = :id AND publication_id = :pid"),
                    {"id": feedback_id, "pid": publication_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list(
        self,
        publication_id: str,
        *,
        status: str | None = None,
        author_user_id: str | None = None,
        author_guest_id: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Newest first. ``author_user_id`` / ``author_guest_id`` narrow to one
        author's own rows (a non-manager reader sees only theirs); passing
        both matches either."""
        if status is not None and status not in STATUSES:
            raise ValueError(f"status must be one of {', '.join(STATUSES)}")
        where = ["publication_id = :pid"]
        params: dict[str, Any] = {"pid": publication_id, "limit": max(1, min(int(limit), 500))}
        if status is not None:
            where.append("status = :status")
            params["status"] = status
        mine = []
        if author_user_id:
            mine.append("author_user_id = :uid")
            params["uid"] = author_user_id
        if author_guest_id:
            mine.append("author_guest_id = :gid")
            params["gid"] = author_guest_id
        if mine:
            where.append("(" + " OR ".join(mine) + ")")
        sql = (
            "SELECT * FROM artifact_feedback WHERE "
            + " AND ".join(where)
            + " ORDER BY created_at DESC, id DESC LIMIT :limit"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return [dict(r) for r in rows]

    def counts(self, publication_id: str) -> dict[str, int]:
        """``{"open": n, "addressed": n, "dismissed": n}`` — every status present."""
        out = dict.fromkeys(STATUSES, 0)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT status, COUNT(*) FROM artifact_feedback WHERE publication_id = :pid GROUP BY status"),
                {"pid": publication_id},
            ).all()
        for status, n in rows:
            out[str(status)] = int(n)
        return out

    def set_status(
        self,
        publication_id: str,
        feedback_id: str,
        *,
        status: str,
        addressed_in_version: int | None = None,
        status_note: str | None = None,
        expected_status: str | None = None,
    ) -> dict[str, Any] | None:
        """Move one row to ``status``; ``None`` when it does not exist (or,
        with ``expected_status``, is no longer in that status — the guard that
        keeps a withdrawal from overwriting a manager's concurrent decision).

        ``addressed_in_version`` is stored only for ``addressed`` and cleared
        otherwise; the table's CHECK enforces the pairing either way.
        """
        if status not in STATUSES:
            raise ValueError(f"status must be one of {', '.join(STATUSES)}")
        params: dict[str, Any] = {
            "id": feedback_id,
            "pid": publication_id,
            "status": status,
            "addr": int(addressed_in_version) if status == "addressed" and addressed_in_version is not None else None,
            "note": status_note,
        }
        guard = ""
        if expected_status is not None:
            guard = " AND status = :expected"
            params["expected"] = expected_status
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE artifact_feedback SET status = :status, addressed_in_version = :addr, "
                        "status_note = :note, updated_at = current_timestamp "
                        "WHERE id = :id AND publication_id = :pid" + guard + " RETURNING *"
                    ),
                    params,
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None


__all__ = ["STATUSES", "ArtifactFeedbackPgRepository"]
