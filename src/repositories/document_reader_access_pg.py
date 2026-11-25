from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine


@dataclass(frozen=True)
class DocumentReaderRefresh:
    connection_id: str
    user_id: str
    collection_id: str
    subject: str
    refresh_id: UUID
    cursor: str | None


class DocumentReaderAccessPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def reserve_collection(self, connection_id: str, collection_id: str) -> bool:
        params = {"connection": connection_id, "collection": collection_id}
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    sa.text(
                        """
                    INSERT INTO document_source_collections (connection_id, collection_id)
                    SELECT :connection, collection.id
                    FROM file_corpora collection
                    WHERE collection.id = :collection AND collection.deleted_at IS NULL
                      AND NOT EXISTS (SELECT 1 FROM corpus_files WHERE corpus_id = collection.id)
                    ON CONFLICT DO NOTHING
                    """
                    ),
                    params,
                ).rowcount
                == 1
            )

    def is_reserved(self, collection_id: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text("SELECT 1 FROM document_source_collections WHERE collection_id = :collection"),
                    {"collection": collection_id},
                ).first()
                is not None
            )

    def bind(self, connection_id: str, user_id: str, collection_id: str, subject: str) -> bool:
        if not subject.strip():
            raise ValueError("A document reader requires a verified source subject")
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    sa.text(
                        """
                    INSERT INTO document_reader_access (connection_id, user_id, collection_id, subject)
                    VALUES (:connection, :user, :collection, :subject)
                    ON CONFLICT (connection_id, user_id) DO NOTHING
                    """
                    ),
                    {"connection": connection_id, "user": user_id, "collection": collection_id, "subject": subject},
                ).rowcount
                == 1
            )

    def begin_refresh(self, connection_id: str, user_id: str, subject: str) -> DocumentReaderRefresh | None:
        refresh_id = uuid4()
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    """
                    UPDATE document_reader_access
                    SET refresh_id = :refresh_id, verified_until = NULL
                    WHERE connection_id = :connection AND user_id = :user AND subject = :subject
                    RETURNING collection_id, cursor
                    """
                ),
                {"connection": connection_id, "user": user_id, "subject": subject, "refresh_id": refresh_id},
            ).first()
        if row is None:
            return None
        return DocumentReaderRefresh(connection_id, user_id, row.collection_id, subject, refresh_id, row.cursor)

    def revoke(self, connection_id: str, user_id: str) -> None:
        with self._engine.begin() as conn:
            params = {"connection": connection_id, "user": user_id}
            conn.execute(
                sa.text(
                    """
                    UPDATE document_reader_access
                    SET refresh_id = NULL, verified_until = NULL, cursor = NULL
                    WHERE connection_id = :connection AND user_id = :user
                    """
                ),
                params,
            )
            conn.execute(
                sa.text("DELETE FROM document_reader_files WHERE connection_id = :connection AND user_id = :user"),
                params,
            )

    def publish(
        self,
        refresh: DocumentReaderRefresh,
        revisions: Mapping[str, str],
        cursor: str | None,
        *,
        verified_at: datetime,
        lifetime: timedelta,
    ) -> bool:
        if verified_at.utcoffset() is None or lifetime <= timedelta(0):
            raise ValueError("A document reader requires a time-zone-aware, finite access interval")
        params = {
            "connection": refresh.connection_id,
            "user": refresh.user_id,
            "collection": refresh.collection_id,
            "subject": refresh.subject,
            "refresh_id": refresh.refresh_id,
            "cursor": cursor,
            "verified_at": verified_at,
            "until": verified_at + lifetime,
            "files": list(revisions),
            "revisions": list(revisions.values()),
        }
        with self._engine.begin() as conn:
            authorized = (
                conn.execute(
                    sa.text(
                        """
                    UPDATE document_reader_access
                    SET refresh_id = NULL, verified_until = :until, cursor = :cursor
                    WHERE connection_id = :connection AND user_id = :user
                      AND subject = :subject AND collection_id = :collection AND refresh_id = :refresh_id
                      AND statement_timestamp() BETWEEN :verified_at AND :until
                    """
                    ),
                    params,
                ).rowcount
                == 1
            )
            if not authorized:
                return False
            conn.execute(
                sa.text("DELETE FROM document_reader_files WHERE connection_id = :connection AND user_id = :user"),
                params,
            )
            inserted = conn.execute(
                sa.text(
                    """
                    INSERT INTO document_reader_files (connection_id, user_id, file_id, file_sha256)
                    SELECT :connection, :user, file.id, file.sha256
                    FROM unnest(CAST(:files AS text[]), CAST(:revisions AS text[])) AS expected(id, sha256)
                    JOIN corpus_files file ON (file.id, file.sha256) = (expected.id, expected.sha256)
                    WHERE file.corpus_id = :collection AND file.processing_status = 'indexed'
                    """
                ),
                params,
            ).rowcount
            if inserted != len(params["files"]):
                raise ValueError("The reader snapshot contains unavailable documents")
        return True

    def visible_file_ids(self, connection_id: str, user_id: str) -> frozenset[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """
                    SELECT access_file.file_id
                    FROM document_reader_files access_file
                    JOIN document_reader_access access USING (connection_id, user_id)
                    JOIN users person ON person.id = access.user_id AND person.active
                    JOIN corpus_files file ON (file.id, file.sha256) = (access_file.file_id, access_file.file_sha256)
                    WHERE access.connection_id = :connection AND access.user_id = :user
                      AND access.verified_until > statement_timestamp()
                      AND file.corpus_id = access.collection_id AND file.processing_status = 'indexed'
                    """
                ),
                {"connection": connection_id, "user": user_id},
            ).scalars()
            return frozenset(rows)
