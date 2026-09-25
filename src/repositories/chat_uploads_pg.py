"""Postgres repository for ``chat_uploads`` — per-chat upload visibility.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline").
There is deliberately no ``src/repositories/chat_uploads.py`` DuckDB sibling:
the table is registered ``PG``-only in :data:`src.repositories._REGISTRY`, and
resolving it on a DuckDB-backed instance raises
:class:`src.repositories.RequiresPostgresBackend` (translated to a typed
``501`` by ``app/main.py``). See ``docs/migrations.md`` -> "Adding a PG-only
feature (post-A3)".

Every user has ONE flat ``uploads/`` directory on disk
(``app/chat/workdir.py::user_uploads_dir``) — the physical file is never
duplicated per chat. This table is the ONLY thing that scopes a file to the
chat(s) it should be visible in: ``owner_chat_id`` is the chat the file was
uploaded into, and ``visible_chat_ids`` is the (possibly larger) set of chats
allowed to see it — grown only by an explicit "attach an existing upload"
action, never automatically. A row absent from this table (a legacy upload
that predates it) is invisible everywhere until the one-time backfill
(``scripts/backfill_chat_upload_visibility.py``) reconstructs its scope from
chat history.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_ORDER = "ORDER BY created_at DESC, id DESC"


def _row_to_dict(row: Any) -> dict[str, Any]:
    d = dict(row)
    raw = d.get("visible_chat_ids")
    if isinstance(raw, str):
        d["visible_chat_ids"] = json.loads(raw)
    return d


class ChatUploadsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def record_upload(self, *, owner_email: str, chat_id: str, filename: str) -> dict[str, Any]:
        """Record (or re-record, on re-upload) one file's owning chat.

        A filename is unique within a user's flat uploads directory, so a
        second upload of the same name supersedes the first — the on-disk
        file is a new one, and its visibility resets to just the chat it
        landed in. A file the user had explicitly attached elsewhere loses
        that attachment; re-attaching it is the same manual action as before.
        """
        upload_id = f"cup_{uuid4().hex[:16]}"
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO chat_uploads
                      (id, owner_email, owner_chat_id, filename, visible_chat_ids, created_at)
                    VALUES
                      (:id, :owner_email, :owner_chat_id, :filename, :visible_chat_ids, current_timestamp)
                    ON CONFLICT (owner_email, filename) DO UPDATE SET
                      id = EXCLUDED.id,
                      owner_chat_id = EXCLUDED.owner_chat_id,
                      visible_chat_ids = EXCLUDED.visible_chat_ids,
                      created_at = current_timestamp
                    """
                ),
                {
                    "id": upload_id,
                    "owner_email": owner_email,
                    "owner_chat_id": chat_id,
                    "filename": filename,
                    "visible_chat_ids": json.dumps([chat_id]),
                },
            )
        row = self.get_by_filename(owner_email, filename)
        assert row is not None  # just inserted/updated in the same engine
        return row

    def get_by_filename(self, owner_email: str, filename: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM chat_uploads WHERE owner_email = :owner_email AND filename = :filename"),
                    {"owner_email": owner_email, "filename": filename},
                )
                .mappings()
                .first()
            )
        return _row_to_dict(row) if row else None

    def delete_by_filename(self, owner_email: str, filename: str) -> None:
        """Remove a row entirely — the failure-cleanup path for a re-upload
        whose ``record_upload`` transaction did not commit (#2869, round 2):
        the physical file on disk has ALREADY been replaced with the new
        chat's bytes by the time that failure is caught, so a STALE row
        still pointing at the PREVIOUS chat(s) would keep authorizing
        delivery of the replacement's content to them. Deleting rather than
        re-guessing a correct visibility set is the same fail-closed choice
        as everywhere else here: nobody sees the file until a fresh upload
        or manual attach recreates a row, which is safer than any chat
        seeing bytes it never uploaded.
        """
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM chat_uploads WHERE owner_email = :owner_email AND filename = :filename"),
                {"owner_email": owner_email, "filename": filename},
            )

    def get(self, upload_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM chat_uploads WHERE id = :id"), {"id": upload_id}).mappings().first()
            )
        return _row_to_dict(row) if row else None

    def visible_filenames(self, owner_email: str, chat_id: str) -> set[str]:
        """Filenames of this user's uploads visible in ``chat_id``.

        Postgres's ``@>`` containment operator checks membership of a single
        scalar in the ``jsonb`` array without deserializing it app-side.
        """
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """
                    SELECT filename FROM chat_uploads
                    WHERE owner_email = :owner_email
                      AND visible_chat_ids @> :chat_id_json
                    """
                ),
                {"owner_email": owner_email, "chat_id_json": json.dumps([chat_id])},
            ).all()
        return {r[0] for r in rows}

    def list_for_user(self, owner_email: str) -> list[dict[str, Any]]:
        """Every upload this user owns, across every chat — the attach picker's
        candidate list. Never another user's files (RBAC lives in the caller
        scoping this to the authenticated principal's own email)."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(f"SELECT * FROM chat_uploads WHERE owner_email = :owner_email {_ORDER}"),
                    {"owner_email": owner_email},
                )
                .mappings()
                .all()
            )
        return [_row_to_dict(r) for r in rows]

    def attach(self, *, owner_email: str, upload_id: str, chat_id: str) -> dict[str, Any] | None:
        """Add ``chat_id`` to an upload's visibility set — no file copy.

        Returns the updated row, or ``None`` when no upload with ``upload_id``
        is owned by ``owner_email`` (the RBAC boundary: a user can only widen
        visibility of their OWN uploads). Idempotent — attaching a chat that
        is already visible is a no-op that still returns the row.

        The append is a single atomic ``UPDATE``, not a read-modify-write:
        two concurrent attaches used to both read the same starting array in
        one connection, compute their own replacement in Python, and write a
        complete replacement in a later transaction — the second writer's
        array silently overwrote the first's, both calls reporting success
        while only one addition survived (#2869). The
        JSONB ``||`` concatenation plus the ``NOT @>`` guard let Postgres's
        own row lock serialize concurrent attaches on the same upload
        instead.
        """
        row = self.get(upload_id)
        if row is None or row["owner_email"] != owner_email:
            return None
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    UPDATE chat_uploads
                       SET visible_chat_ids = visible_chat_ids || to_jsonb(CAST(:chat_id AS text))
                     WHERE id = :id
                       AND owner_email = :owner_email
                       AND NOT (visible_chat_ids @> to_jsonb(CAST(:chat_id AS text)))
                    """
                ),
                {"chat_id": chat_id, "id": upload_id, "owner_email": owner_email},
            )
        return self.get(upload_id)

    def backfill_visibility(self, *, owner_email: str, filename: str, chat_ids: list[str]) -> dict[str, Any]:
        """Write a legacy upload's reconstructed visibility (the one-time
        migration script's write path). ``owner_chat_id`` is the earliest
        chat id in ``chat_ids`` — the best available guess at where the file
        was first attached, since the pre-this-table history carries no
        explicit owner. ``chat_ids`` empty means "no reference found" —
        recorded with an empty ``visible_chat_ids`` (delivered nowhere, not
        deleted), never skipped, so a later manual attach still has a row to
        widen.

        ``ON CONFLICT ... DO NOTHING``, never ``DO UPDATE``: an
        ``(owner_email, filename)`` pair is only ever unique because a
        filename can be reused across re-uploads, and a row already sitting
        there is either a LIVE one ``record_upload`` wrote for the file that
        currently occupies that name, or one THIS script already wrote on a
        previous run. Overwriting either with a reconstruction from message
        history — which only ever describes the past, never which upload
        currently answers to that filename — handed the new file's chats to
        whichever old chats the history happened to mention (#2869: a reused
        filename's replacement bytes leaked to every old
        chat the earlier file was ever attached in). A stale existing
        BACKFILL row is not corrected by re-running this script either, but
        that is the safe side of the same tradeoff: nothing here can tell an
        already-live row from an already-backfilled one apart, so refusing to
        touch either is the one rule that protects both.
        """
        upload_id = f"cup_{uuid4().hex[:16]}"
        owner_chat_id = chat_ids[0] if chat_ids else None
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO chat_uploads
                      (id, owner_email, owner_chat_id, filename, visible_chat_ids, created_at)
                    VALUES
                      (:id, :owner_email, :owner_chat_id, :filename, :visible_chat_ids, current_timestamp)
                    ON CONFLICT (owner_email, filename) DO NOTHING
                    """
                ),
                {
                    "id": upload_id,
                    "owner_email": owner_email,
                    "owner_chat_id": owner_chat_id,
                    "filename": filename,
                    "visible_chat_ids": json.dumps(sorted(set(chat_ids))),
                },
            )
        row = self.get_by_filename(owner_email, filename)
        assert row is not None
        return row
