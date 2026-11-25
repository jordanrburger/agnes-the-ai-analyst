from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine


_READER_STATE = """
    SELECT dra.user_id, dru.name, dru.email, dru.active AND dru.deactivated_at IS NULL AS active,
           dra.refresh_id, dra.verified_until,
           dra.verified_until > statement_timestamp() AND sc.config = dra.connection_config
           AND (dra.credential_name IS NULL OR ss.updated_at = dra.credential_updated_at) AS valid
    FROM document_reader_access dra
    JOIN source_connections sc ON sc.id = dra.connection_id
    JOIN users dru ON dru.id = dra.user_id
    LEFT JOIN system_secrets ss ON ss.name = dra.credential_name
"""


def _reader_status(row: sa.Row | None) -> dict[str, str | datetime | None]:
    if row is None or not row.active:
        return {"status": "unconfigured", "verified_until": None}
    if row.valid:
        return {"status": "ready", "verified_until": row.verified_until}
    if row.refresh_id is not None:
        return {"status": "refreshing", "verified_until": None}
    return {"status": "expired" if row.verified_until else "awaiting_refresh", "verified_until": None}


@dataclass(frozen=True)
class DocumentReaderRefresh:
    connection_id: str
    user_id: str
    collection_id: str
    subject: str
    refresh_id: UUID
    cursor: str | None
    started_at: datetime


class DocumentReaderAccessPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def _advisory_lock(self, key: str, *, shared: bool = False) -> Iterator[bool]:
        suffix = "_shared" if shared else ""
        params = {"key": key}
        with self._engine.connect() as conn:
            acquired = bool(
                conn.execute(
                    sa.text(f"SELECT pg_try_advisory_lock{suffix}(hashtextextended(:key, 0))"), params
                ).scalar()
            )
            conn.commit()
            try:
                yield acquired
            finally:
                if acquired:
                    conn.execute(sa.text(f"SELECT pg_advisory_unlock{suffix}(hashtextextended(:key, 0))"), params)
                    conn.commit()

    def refresh_lock(self, connection_id: str, user_id: str):
        return self._advisory_lock(f"document-reader-refresh:{connection_id}:{user_id}")

    def collection_lock(self, collection_id: str, *, shared: bool):
        return self._advisory_lock(f"document-reader-collection:{collection_id}", shared=shared)

    def reserve_collection(self, connection_id: str, collection_id: str) -> bool:
        from src.collection_sources import connections_for_collection

        params = {"connection": connection_id, "collection": collection_id}
        with self.collection_lock(collection_id, shared=False) as acquired:
            if not acquired or connections_for_collection(collection_id):
                return False
            with self._engine.begin() as conn:
                return (
                    conn.execute(
                        sa.text(
                            """
                        INSERT INTO document_source_collections (connection_id, collection_id)
                        SELECT :connection, collection.id FROM file_corpora collection
                        WHERE collection.id = :collection AND collection.deleted_at IS NULL
                          AND NOT EXISTS (SELECT 1 FROM corpus_files WHERE corpus_id = collection.id)
                        ON CONFLICT DO NOTHING
                        """
                        ),
                        params,
                    ).rowcount
                    == 1
                )

    def reservation_for(self, collection_id: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT connection_id FROM document_source_collections WHERE collection_id = :collection"),
                {"collection": collection_id},
            ).scalar_one_or_none()

    def is_reserved(self, collection_id: str) -> bool:
        return self.reservation_for(collection_id) is not None

    def reserved_collection_ids(self) -> frozenset[str]:
        with self._engine.connect() as conn:
            return frozenset(conn.execute(sa.text("SELECT collection_id FROM document_source_collections")).scalars())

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

    def set_reader(self, connection_id: str, user_id: str, collection_id: str, subject: str) -> bool:
        params = {"connection": connection_id, "user": user_id, "collection": collection_id, "subject": subject}
        with self._engine.begin() as conn:
            changed = (
                conn.execute(
                    sa.text(
                        """
                    INSERT INTO document_reader_access (connection_id, user_id, collection_id, subject)
                    VALUES (:connection, :user, :collection, :subject)
                    ON CONFLICT (connection_id, user_id) DO UPDATE SET
                        subject = EXCLUDED.subject, refresh_id = NULL, verified_until = NULL, cursor = NULL
                    WHERE document_reader_access.collection_id = :collection
                    """
                    ),
                    params,
                ).rowcount
                == 1
            )
            if changed:
                conn.execute(
                    sa.text("DELETE FROM document_reader_files WHERE connection_id = :connection AND user_id = :user"),
                    params,
                )
        return bool(changed)

    def reader_status(self, connection_id: str, user_id: str) -> dict[str, str | datetime | None]:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(_READER_STATE + " WHERE dra.connection_id = :connection AND dra.user_id = :user"),
                {"connection": connection_id, "user": user_id},
            ).first()
        return _reader_status(row)

    def configured_readers(self, connection_id: str, after: str, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    _READER_STATE
                    + """
                    JOIN system_secrets configured
                      ON configured.name = 'document_sources/' || dra.connection_id || '/' || dra.user_id
                    WHERE dra.connection_id = :connection AND dra.user_id > :after
                    ORDER BY dra.user_id LIMIT :limit
                    """
                ),
                {"connection": connection_id, "after": after, "limit": limit},
            )
            return [
                {"id": row.user_id, "name": row.name, "email": row.email, "active": row.active, **_reader_status(row)}
                for row in rows
            ]

    def fail_refresh(self, refresh: DocumentReaderRefresh) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    UPDATE document_reader_access SET refresh_id = NULL
                    WHERE connection_id = :connection AND user_id = :user AND refresh_id = :refresh_id
                    """
                ),
                {"connection": refresh.connection_id, "user": refresh.user_id, "refresh_id": refresh.refresh_id},
            )

    def note_refresh_attempt(self, connection_id: str, user_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    UPDATE document_reader_access SET last_attempt_at = statement_timestamp()
                    WHERE connection_id = :connection AND user_id = :user
                    """
                ),
                {"connection": connection_id, "user": user_id},
            )

    def scheduled_readers(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            result = conn.execute(
                sa.text(
                    """
                    SELECT dra.connection_id, dra.user_id, dra.collection_id, dra.last_attempt_at
                    FROM document_reader_access dra
                    JOIN document_source_collections dsc USING (collection_id, connection_id)
                    JOIN file_corpora fc ON fc.id = dra.collection_id AND fc.deleted_at IS NULL
                    JOIN users u ON u.id = dra.user_id AND u.active
                    JOIN system_secrets ss ON ss.name = 'document_sources/' || dra.connection_id || '/' || dra.user_id
                    ORDER BY dra.connection_id, dra.user_id
                    """
                )
            ).mappings()
            return [dict(row) for row in result]

    def begin_refresh(
        self, connection_id: str, user_id: str, subject: str, *, credential_name: str | None = None
    ) -> DocumentReaderRefresh | None:
        refresh_id = uuid4()
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    """
                    UPDATE document_reader_access dra
                    SET refresh_id = :refresh_id, verified_until = NULL, connection_config = sc.config,
                        credential_name = :credential, credential_updated_at = ss.updated_at,
                        last_attempt_at = statement_timestamp()
                    FROM source_connections sc
                    LEFT JOIN system_secrets ss ON ss.name = :credential
                    WHERE dra.connection_id = sc.id AND sc.id = :connection
                      AND dra.user_id = :user AND dra.subject = :subject
                      AND (:credential IS NULL OR ss.name IS NOT NULL)
                    RETURNING dra.collection_id, dra.cursor, dra.last_attempt_at
                    """
                ),
                {
                    "connection": connection_id,
                    "user": user_id,
                    "subject": subject,
                    "refresh_id": refresh_id,
                    "credential": credential_name,
                },
            ).first()
        if row is None:
            return None
        return DocumentReaderRefresh(
            connection_id, user_id, row.collection_id, subject, refresh_id, row.cursor, row.last_attempt_at
        )

    def remove_reader(self, connection_id: str, user_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM document_reader_access WHERE connection_id = :connection AND user_id = :user"),
                {"connection": connection_id, "user": user_id},
            )

    def revoke_connection(self, connection_id: str) -> None:
        with self._engine.begin() as conn:
            params = {"connection": connection_id}
            conn.execute(
                sa.text(
                    """
                    UPDATE document_reader_access
                    SET refresh_id = NULL, verified_until = NULL, cursor = NULL
                    WHERE connection_id = :connection
                    """
                ),
                params,
            )
            conn.execute(sa.text("DELETE FROM document_reader_files WHERE connection_id = :connection"), params)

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
            "verified_count": len(revisions),
            "revisions": list(revisions.values()),
        }
        with self._engine.begin() as conn:
            authorized = (
                conn.execute(
                    sa.text(
                        """
                    UPDATE document_reader_access
                    SET refresh_id = NULL, verified_until = :until, verified_count = :verified_count, cursor = :cursor
                    WHERE connection_id = :connection AND user_id = :user
                      AND subject = :subject AND collection_id = :collection AND refresh_id = :refresh_id
                      AND statement_timestamp() BETWEEN :verified_at AND :until
                      AND EXISTS (
                          SELECT 1 FROM file_corpora fc WHERE fc.id = :collection AND fc.deleted_at IS NULL
                      )
                      AND EXISTS (
                          SELECT 1 FROM source_connections sc
                          WHERE sc.id = :connection AND sc.config = document_reader_access.connection_config
                      )
                      AND (credential_name IS NULL OR EXISTS (
                          SELECT 1 FROM system_secrets ss
                          WHERE ss.name = credential_name AND ss.updated_at = credential_updated_at
                      ))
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
            if inserted != len(revisions):
                raise ValueError("The reader snapshot contains unavailable documents")
        return True

    def file_hashes(self, file_ids: Iterable[str]) -> list[tuple[str, str]]:
        ids = sorted(set(file_ids))
        if not ids:
            return []
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """
                    SELECT f.id, f.sha256 FROM corpus_files f
                    JOIN document_source_collections dsc ON dsc.collection_id = f.corpus_id
                    WHERE f.id = ANY(:ids) AND f.sha256 IS NOT NULL
                    """
                ),
                {"ids": ids},
            )
            return [(row[0], row[1]) for row in rows]

    def visible_file_ids(self, connection_id: str, user_id: str) -> frozenset[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """
                    SELECT access_file.file_id
                    FROM document_reader_files access_file
                    JOIN document_reader_access access USING (connection_id, user_id)
                    JOIN users person ON person.id = access.user_id AND person.active
                    JOIN file_corpora fc ON fc.id = access.collection_id AND fc.deleted_at IS NULL
                    JOIN source_connections sc ON sc.id = access.connection_id AND sc.config = access.connection_config
                    JOIN corpus_files file ON (file.id, file.sha256) = (access_file.file_id, access_file.file_sha256)
                    WHERE access.connection_id = :connection AND access.user_id = :user
                      AND access.verified_until > statement_timestamp()
                      AND (access.credential_name IS NULL OR EXISTS (
                          SELECT 1 FROM system_secrets ss
                          WHERE ss.name = access.credential_name AND ss.updated_at = access.credential_updated_at
                      ))
                      AND file.corpus_id = access.collection_id AND file.processing_status = 'indexed'
                    """
                ),
                {"connection": connection_id, "user": user_id},
            ).scalars()
            return frozenset(rows)
