"""Postgres repository for ``chat_uploads`` — per-chat upload visibility.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline").
There is deliberately no ``src/repositories/chat_uploads.py`` DuckDB sibling:
the table is registered ``PG``-only in :data:`src.repositories._REGISTRY`, and
resolving it on a DuckDB-backed instance raises
:class:`src.repositories.RequiresPostgresBackend` (translated to a typed
``501`` by ``app/main.py``). See ``docs/migrations.md`` -> "Adding a PG-only
feature (post-A3)".

Every user has ONE ``uploads/`` directory on disk
(``app/chat/workdir.py::user_uploads_dir``). A row's ``storage`` says where
its bytes sit in it: ``by_id`` is ``uploads/.objects/<id>/<filename>`` (every
upload since per-chat names, so two chats can each hold their own
``data.csv``), ``flat`` is the legacy ``uploads/<filename>``. The physical
file is never duplicated per chat. This table is the ONLY thing that scopes a
file to the chat(s) it should be visible in: ``owner_chat_id`` is the chat the
file was uploaded into, and ``visible_chat_ids`` is the (possibly larger) set
of chats allowed to see it — grown only by an explicit "attach an existing
upload" action, never automatically. A row absent from this table (a legacy upload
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

    def record_upload(
        self,
        *,
        owner_email: str,
        chat_id: str,
        filename: str,
        upload_id: str | None = None,
        storage: str = "flat",
    ) -> dict[str, Any]:
        """Record one file's owning chat, replacing the same chat's same-named file.

        The unit of replacement is ``(owner_email, chat_id, filename)``: a
        second upload of ``filename`` INTO THE SAME CHAT is a newer version of
        the same file and supersedes it (new id, visibility reset to that chat
        alone). The same name uploaded in ANOTHER chat is a different file and
        gets its own row; it never touches the first chat's row or bytes.

        The returned row carries ``superseded``: the row this call replaced,
        or ``None``. The caller owns deleting that row's bytes.
        """
        new_id = upload_id or f"cup_{uuid4().hex[:16]}"
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                {"key": f"chat_uploads:{owner_email}:{chat_id}:{filename}"},
            )
            previous = (
                conn.execute(
                    sa.text(
                        """
                        SELECT * FROM chat_uploads
                         WHERE owner_email = :owner_email
                           AND owner_chat_id = :owner_chat_id
                           AND filename = :filename
                           FOR UPDATE
                        """
                    ),
                    {"owner_email": owner_email, "owner_chat_id": chat_id, "filename": filename},
                )
                .mappings()
                .first()
            )
            conn.execute(
                sa.text(
                    """
                    INSERT INTO chat_uploads
                      (id, owner_email, owner_chat_id, filename, visible_chat_ids, storage, created_at)
                    VALUES
                      (:id, :owner_email, :owner_chat_id, :filename, :visible_chat_ids, :storage, current_timestamp)
                    ON CONFLICT (owner_email, owner_chat_id, filename) DO UPDATE SET
                      id = EXCLUDED.id,
                      visible_chat_ids = EXCLUDED.visible_chat_ids,
                      storage = EXCLUDED.storage,
                      created_at = current_timestamp
                    """
                ),
                {
                    "id": new_id,
                    "owner_email": owner_email,
                    "owner_chat_id": chat_id,
                    "filename": filename,
                    "visible_chat_ids": json.dumps([chat_id]),
                    "storage": storage,
                },
            )
        row = self.get(new_id)
        assert row is not None
        row["superseded"] = _row_to_dict(previous) if previous else None
        return row

    def get_by_filename(self, owner_email: str, filename: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT * FROM chat_uploads WHERE owner_email = :owner_email AND filename = :filename {_ORDER} LIMIT 1"
                    ),
                    {"owner_email": owner_email, "filename": filename},
                )
                .mappings()
                .first()
            )
        return _row_to_dict(row) if row else None

    def delete_by_filename(self, owner_email: str, filename: str) -> None:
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

    def delete(self, *, owner_email: str, upload_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM chat_uploads WHERE id = :id AND owner_email = :owner_email"),
                {"id": upload_id, "owner_email": owner_email},
            )

    def owned_by_chat(self, chat_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(f"SELECT * FROM chat_uploads WHERE owner_chat_id = :chat_id {_ORDER}"), {"chat_id": chat_id}
                )
                .mappings()
                .all()
            )
        return [_row_to_dict(r) for r in rows]

    def visible_uploads(self, owner_email: str, chat_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"""
                        SELECT * FROM chat_uploads
                         WHERE owner_email = :owner_email
                           AND visible_chat_ids @> :chat_id_json
                         {_ORDER}
                        """
                    ),
                    {"owner_email": owner_email, "chat_id_json": json.dumps([chat_id])},
                )
                .mappings()
                .all()
            )
        return [_row_to_dict(r) for r in rows]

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

        Inserts only when no row at all answers to ``(owner_email, filename)``,
        never an update: a row already there is either a LIVE one
        ``record_upload`` wrote for a file in that name, or one THIS script
        already wrote on a previous run, and a reconstruction from message
        history only ever describes the past, never which upload currently
        answers to that filename (#2869: a reused filename's replacement
        bytes leaked to every old chat the earlier file was ever attached
        in). A stale existing BACKFILL row is not corrected by re-running
        this script either, but that is the safe side of the same tradeoff:
        nothing here can tell an already-live row from an already-backfilled
        one apart, so refusing to touch either is the one rule that protects
        both.
        """
        upload_id = f"cup_{uuid4().hex[:16]}"
        owner_chat_id = chat_ids[0] if chat_ids else None
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO chat_uploads
                      (id, owner_email, owner_chat_id, filename, visible_chat_ids, created_at)
                    SELECT
                      CAST(:id AS text), CAST(:owner_email AS text), CAST(:owner_chat_id AS text),
                      CAST(:filename AS text), CAST(:visible_chat_ids AS jsonb), current_timestamp
                     WHERE NOT EXISTS (
                       SELECT 1 FROM chat_uploads
                        WHERE owner_email = CAST(:owner_email AS text) AND filename = CAST(:filename AS text)
                     )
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
