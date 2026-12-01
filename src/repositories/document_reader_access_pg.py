from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from threading import BoundedSemaphore, Lock, local
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4
from weakref import WeakKeyDictionary

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.sharepoint_access.managed_authority import managed_reader_authority_params, managed_reader_authority_sql

if TYPE_CHECKING:
    from src.sharepoint_access.scope import ReadScope


_READER_STATE = f"""
    SELECT dra.user_id, dru.name, dru.email, dru.active AND dru.deactivated_at IS NULL AS active,
           dra.refresh_id, dra.verified_until, dra.authority->>'original_collection_id' AS original_collection_id,
           dra.verified_until > statement_timestamp() AND sc.config = dra.connection_config
           AND (dra.credential_name IS NULL OR ss.updated_at = dra.credential_updated_at)
           AND {managed_reader_authority_sql("dra", "sc")} AS valid
    FROM document_reader_access dra
    JOIN source_connections sc ON sc.id = dra.connection_id
    JOIN users dru ON dru.id = dra.user_id
    LEFT JOIN system_secrets ss ON ss.name = dra.credential_name
"""


def _reader_status(row: sa.Row | None) -> dict[str, str | datetime | None]:
    if row is None or not row.active:
        return {"status": "unconfigured", "verified_until": None}
    if row.valid and _can_use_bound_original(row.user_id, row.original_collection_id):
        return {"status": "ready", "verified_until": row.verified_until}
    if row.refresh_id is not None:
        return {"status": "refreshing", "verified_until": None}
    return {"status": "expired" if row.verified_until else "awaiting_refresh", "verified_until": None}


def _can_use_bound_original(user_id: str, collection_id: str | None) -> bool:
    if collection_id is None:
        return True
    from app.auth.access import can_access_collection
    from src.request_memo import without_request_memo

    with without_request_memo():
        return can_access_collection(user_id, collection_id, admin_sees_all=False)


def document_reader_collection_lock_key(collection_id: str) -> str:
    return f"document-reader-collection:{collection_id}"


@dataclass(frozen=True)
class DocumentReaderRefresh:
    connection_id: str
    user_id: str
    collection_id: str
    subject: str
    refresh_id: UUID
    cursor: str | None
    started_at: datetime
    authority: dict[str, Any] | None = None


@dataclass
class _AdvisorySession:
    connection: Connection
    held: dict[str, bool]


class _AdvisorySessions:
    def __init__(self, engine: Engine) -> None:
        from src.db_pg import _LOOP_RESERVED_CONNECTIONS, _resolve_pool_settings, create_pg_engine

        size, overflow, timeout = _resolve_pool_settings()
        self._timeout = max(timeout, 0)
        self._slots = BoundedSemaphore(max(size + max(overflow, 0) - _LOOP_RESERVED_CONNECTIONS, 1))
        self._engine = create_pg_engine(
            engine.url,
            poolclass=sa.pool.NullPool,
            isolation_level="AUTOCOMMIT",
            connect_args={"connect_timeout": max(timeout, 1)},
        )
        self._local = local()

    @contextmanager
    def session(self) -> Iterator[_AdvisorySession]:
        from src.db_pg import statement_budget_ms

        existing = getattr(self._local, "session", None)
        if existing is not None:
            yield existing
            return
        budget = statement_budget_ms()
        timeout = self._timeout if budget is None else min(self._timeout, budget / 1000)
        if not self._slots.acquire(timeout=timeout):
            raise sa.exc.TimeoutError(f"No document reader lock connection was free after {timeout:g}s")
        try:
            with self._engine.connect() as connection:
                session = _AdvisorySession(connection, {})
                self._local.session = session
                try:
                    yield session
                finally:
                    del self._local.session
        finally:
            self._slots.release()


_ADVISORY_SESSIONS: WeakKeyDictionary[Engine, _AdvisorySessions] = WeakKeyDictionary()
_ADVISORY_SESSIONS_LOCK = Lock()


def _advisory_sessions(engine: Engine) -> _AdvisorySessions:
    with _ADVISORY_SESSIONS_LOCK:
        sessions = _ADVISORY_SESSIONS.get(engine)
        if sessions is None:
            sessions = _AdvisorySessions(engine)
            _ADVISORY_SESSIONS[engine] = sessions
        return sessions


class DocumentReaderAccessPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def _advisory_lock(self, key: str, *, shared: bool = False) -> Iterator[bool]:
        suffix = "_shared" if shared else ""
        params = {"key": key}
        with _advisory_sessions(self._engine).session() as session:
            held = session.held.get(key)
            if held is not None:
                yield shared and held
                return
            conn = session.connection
            acquired = conn.scalar(sa.text(f"SELECT pg_try_advisory_lock{suffix}(hashtextextended(:key, 0))"), params)
            if not acquired:
                yield False
                return
            session.held[key] = shared
            try:
                yield True
            finally:
                del session.held[key]
                conn.execute(sa.text(f"SELECT pg_advisory_unlock{suffix}(hashtextextended(:key, 0))"), params)

    def refresh_lock(self, connection_id: str, user_id: str):
        return self._advisory_lock(f"document-reader-refresh:{connection_id}:{user_id}")

    def collection_lock(self, collection_id: str, *, shared: bool):
        return self._advisory_lock(document_reader_collection_lock_key(collection_id), shared=shared)

    def connection_lock(self, connection_id: str, *, shared: bool):
        return self._advisory_lock(f"document-reader-connection:{connection_id}", shared=shared)

    @staticmethod
    def _release_empty_reservation(conn: Connection, collection_id: str, connection_id: str | None) -> None:
        conn.execute(
            sa.text(
                """
                DELETE FROM document_source_collections AS binding
                USING file_corpora AS collection
                WHERE binding.collection_id = :collection AND collection.id = binding.collection_id
                  AND binding.connection_id = COALESCE(:connection, binding.connection_id)
                  AND (collection.deleted_at IS NOT NULL OR NOT EXISTS (
                      SELECT 1 FROM source_connections sc WHERE sc.id = binding.connection_id
                  ))
                  AND NOT EXISTS (SELECT 1 FROM corpus_files f WHERE f.corpus_id = collection.id)
                  AND NOT EXISTS (SELECT 1 FROM corpus_file_sources s WHERE s.corpus_id = collection.id)
                  AND NOT EXISTS (SELECT 1 FROM corpus_chunks ch WHERE ch.corpus_id = collection.id)
                """
            ),
            {"collection": collection_id, "connection": connection_id},
        )

    def release_closed_collection(self, connection_id: str, collection_id: str) -> None:
        with self.collection_lock(collection_id, shared=False) as acquired:
            if acquired:
                with self._engine.begin() as conn:
                    self._release_empty_reservation(conn, collection_id, connection_id)

    def reserve_collection(self, connection_id: str, collection_id: str) -> bool:
        from src.collection_sources import connections_for_collection

        params = {"connection": connection_id, "collection": collection_id}
        with self.collection_lock(collection_id, shared=False) as acquired:
            if not acquired or connections_for_collection(collection_id):
                return False
            with self._engine.begin() as conn:
                self._release_empty_reservation(conn, collection_id, None)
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

    def reserved_collection_ids(self) -> frozenset[str]:
        with self._engine.connect() as conn:
            return frozenset(conn.execute(sa.text("SELECT collection_id FROM document_source_collections")).scalars())

    def collections_reserved_for_connections(self, connection_ids: Iterable[str]) -> frozenset[str]:
        params = {"connection_ids": list(connection_ids)}
        with self._engine.connect() as conn:
            return frozenset(
                conn.execute(
                    sa.text(
                        "SELECT collection_id FROM document_source_collections WHERE connection_id = ANY(:connection_ids)"
                    ),
                    params,
                ).scalars()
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

    def set_reader(
        self,
        connection_id: str,
        user_id: str,
        collection_id: str,
        subject: str,
        *,
        authority: Mapping[str, Any] | None = None,
    ) -> bool:
        params = {
            "connection": connection_id,
            "user": user_id,
            "collection": collection_id,
            "subject": subject,
            "authority": json.dumps(dict(authority)) if authority is not None else None,
        }
        with self._engine.begin() as conn:
            changed = (
                conn.execute(
                    sa.text(
                        """
                    INSERT INTO document_reader_access (connection_id, user_id, collection_id, subject, authority)
                    VALUES (:connection, :user, :collection, :subject, CAST(:authority AS jsonb))
                    ON CONFLICT (connection_id, user_id) DO UPDATE SET
                        subject = EXCLUDED.subject, authority = EXCLUDED.authority,
                        refresh_id = NULL, verified_until = NULL, cursor = NULL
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

    def configured_authority(self, connection_id: str, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text(
                    "SELECT authority FROM document_reader_access WHERE connection_id = :connection AND user_id = :user"
                ),
                {"connection": connection_id, "user": user_id},
            ).scalar_one_or_none()

    def reader_status(self, connection_id: str, user_id: str) -> dict[str, str | datetime | None]:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(_READER_STATE + " WHERE dra.connection_id = :connection AND dra.user_id = :user"),
                {"connection": connection_id, "user": user_id, **managed_reader_authority_params()},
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
                {"connection": connection_id, "after": after, "limit": limit, **managed_reader_authority_params()},
            ).all()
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

    def save_preparation_progress(self, refresh: DocumentReaderRefresh, checkpoint: str) -> bool:
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    sa.text(
                        f"""
                    UPDATE document_reader_access dra SET cursor = :checkpoint
                    FROM source_connections sc, file_corpora fc
                    WHERE dra.connection_id = :connection AND dra.user_id = :user
                      AND dra.collection_id = :collection AND dra.refresh_id = :refresh
                      AND dra.subject = :subject AND dra.verified_until IS NULL
                      AND sc.id = dra.connection_id AND sc.config = dra.connection_config
                      AND fc.id = dra.collection_id AND fc.deleted_at IS NULL
                      AND {managed_reader_authority_sql("dra", "sc")}
                      AND (dra.credential_name IS NULL OR EXISTS (
                          SELECT 1 FROM system_secrets ss
                          WHERE ss.name = dra.credential_name AND ss.updated_at = dra.credential_updated_at
                      ))
                    """
                    ),
                    {
                        "connection": refresh.connection_id,
                        "user": refresh.user_id,
                        "collection": refresh.collection_id,
                        "refresh": refresh.refresh_id,
                        "subject": refresh.subject,
                        "checkpoint": checkpoint,
                        **managed_reader_authority_params(),
                    },
                ).rowcount
                == 1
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
                    JOIN users u ON u.id = dra.user_id AND u.active AND u.deactivated_at IS NULL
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
                    f"""
                    UPDATE document_reader_access dra
                    SET refresh_id = :refresh_id, verified_until = NULL, connection_config = sc.config,
                        credential_name = :credential, credential_updated_at = ss.updated_at,
                        last_attempt_at = statement_timestamp()
                    FROM source_connections sc
                    LEFT JOIN system_secrets ss ON ss.name = :credential
                    WHERE dra.connection_id = sc.id AND sc.id = :connection
                      AND dra.user_id = :user AND dra.subject = :subject
                      AND (:credential IS NULL OR ss.name IS NOT NULL)
                      AND {managed_reader_authority_sql("dra", "sc")}
                    RETURNING dra.collection_id, dra.cursor, dra.last_attempt_at, dra.authority
                    """
                ),
                {
                    "connection": connection_id,
                    "user": user_id,
                    "subject": subject,
                    "refresh_id": refresh_id,
                    "credential": credential_name,
                    **managed_reader_authority_params(),
                },
            ).first()
        if row is None:
            return None
        return DocumentReaderRefresh(
            connection_id,
            user_id,
            row.collection_id,
            subject,
            refresh_id,
            row.cursor,
            row.last_attempt_at,
            row.authority,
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
            **managed_reader_authority_params(),
        }
        with self._engine.begin() as conn:
            authorized = (
                conn.execute(
                    sa.text(
                        f"""
                    UPDATE document_reader_access
                    SET refresh_id = NULL, verified_until = :until, evidence_verified_until = :until,
                        verified_count = :verified_count, cursor = :cursor
                    WHERE connection_id = :connection AND user_id = :user
                      AND subject = :subject AND collection_id = :collection AND refresh_id = :refresh_id
                      AND statement_timestamp() BETWEEN :verified_at AND :until
                      AND EXISTS (
                          SELECT 1 FROM file_corpora fc WHERE fc.id = :collection AND fc.deleted_at IS NULL
                      )
                      AND EXISTS (
                          SELECT 1 FROM source_connections sc
                          WHERE sc.id = :connection AND sc.config = document_reader_access.connection_config
                            AND {managed_reader_authority_sql("document_reader_access", "sc")}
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

    def set_workbook_evidence(
        self, connection_id: str, file_id: str, prepared_sha256: str, payload: str | None
    ) -> None:
        params = {"connection_id": connection_id, "file_id": file_id, "prepared_sha256": prepared_sha256}
        current_file = (
            "FROM corpus_files f JOIN document_source_collections dsc ON dsc.collection_id = f.corpus_id "
            "WHERE f.id = :file_id AND f.sha256 = :prepared_sha256 AND f.processing_status = 'indexed' "
            "AND dsc.connection_id = :connection_id"
        )
        with self._engine.begin() as conn:
            if payload is None:
                conn.execute(
                    sa.text(f"DELETE FROM document_reader_workbooks WHERE file_id IN (SELECT f.id {current_file})"),
                    params,
                )
                return
            written = conn.execute(
                sa.text(
                    "INSERT INTO document_reader_workbooks (file_id, prepared_sha256, evidence_sha256, payload) "
                    f"SELECT f.id, f.sha256, :evidence_sha256, :payload {current_file} "
                    "ON CONFLICT (file_id) DO UPDATE SET prepared_sha256 = EXCLUDED.prepared_sha256, "
                    "evidence_sha256 = EXCLUDED.evidence_sha256, payload = EXCLUDED.payload"
                ),
                {**params, "evidence_sha256": hashlib.sha256(payload.encode()).hexdigest(), "payload": payload},
            ).rowcount
            if written != 1:
                raise ValueError("The prepared workbook revision is no longer available")

    def evidence_manifest(self, scope: ReadScope, collection_ids: tuple[str, ...], limit: int) -> list[sa.Row[Any]]:
        return list(self.iter_evidence_manifest(scope, collection_ids, limit))

    def iter_evidence_manifest(
        self, scope: ReadScope, collection_ids: tuple[str, ...], limit: int | None = None
    ) -> Iterator[sa.Row[Any]]:
        from src.sharepoint_access.scope import merge_params

        readable = scope.readable_files("f")
        sources = scope.readable_file_sources("s")
        statement = sa.text(
            "SELECT c.id, f.id, f.sha256, f.processing_status, f.file_type, f.size_bytes, f.storage_path, "
            "s.source_url, w.evidence_sha256, COALESCE(octet_length(w.payload), 0), "
            "f.filename, f.path, s.source_stable_id, s.source_doc_id, s.source_sha256, s.source_modified_at::text, "
            "dsc.connection_id "
            f"FROM file_corpora c LEFT JOIN {readable.text} ON f.corpus_id = c.id "
            f"LEFT JOIN {sources.text} ON s.corpus_file_id = f.id AND s.corpus_id = c.id "
            "LEFT JOIN document_reader_workbooks w ON w.file_id = f.id AND w.prepared_sha256 = f.sha256 "
            "LEFT JOIN document_source_collections dsc ON dsc.collection_id = c.id "
            "WHERE c.id = ANY(:ex_ids) AND c.deleted_at IS NULL ORDER BY c.id, f.id LIMIT :ex_limit"
        )
        with self._engine.connect() as conn:
            with conn.execution_options(yield_per=256).execute(
                statement, {**merge_params(readable, sources), "ex_ids": list(collection_ids), "ex_limit": limit}
            ) as rows:
                yield from rows

    def workbook_evidence(
        self, scope: ReadScope, file_id: str, prepared_sha256: str, evidence_sha256: str
    ) -> str | None:
        files = scope.readable_files("f")
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text(
                    f"SELECT w.payload FROM {files.text} JOIN document_reader_workbooks w "
                    "ON w.file_id = f.id AND w.prepared_sha256 = f.sha256 "
                    "WHERE f.id = :w_file AND f.sha256 = :w_revision AND w.evidence_sha256 = :w_digest"
                ),
                {**files.params, "w_file": file_id, "w_revision": prepared_sha256, "w_digest": evidence_sha256},
            ).scalar_one_or_none()

    def visible_file_ids(self, connection_id: str, user_id: str) -> frozenset[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""
                    SELECT access_file.file_id, access.authority->>'original_collection_id' AS original_collection_id
                    FROM document_reader_files access_file
                    JOIN document_reader_access access USING (connection_id, user_id)
                    JOIN users person ON person.id = access.user_id AND person.active AND person.deactivated_at IS NULL
                    JOIN file_corpora fc ON fc.id = access.collection_id AND fc.deleted_at IS NULL
                    JOIN source_connections sc ON sc.id = access.connection_id AND sc.config = access.connection_config
                    JOIN corpus_files file ON (file.id, file.sha256) = (access_file.file_id, access_file.file_sha256)
                    WHERE access.connection_id = :connection AND access.user_id = :user
                      AND access.verified_until > statement_timestamp()
                      AND {managed_reader_authority_sql("access", "sc")}
                      AND (access.credential_name IS NULL OR EXISTS (
                          SELECT 1 FROM system_secrets ss
                          WHERE ss.name = access.credential_name AND ss.updated_at = access.credential_updated_at
                      ))
                      AND file.corpus_id = access.collection_id AND file.processing_status = 'indexed'
                    """
                ),
                {"connection": connection_id, "user": user_id, **managed_reader_authority_params()},
            ).all()
        if not rows or not _can_use_bound_original(user_id, rows[0].original_collection_id):
            return frozenset()
        return frozenset(row.file_id for row in rows)
