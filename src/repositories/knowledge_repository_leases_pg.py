from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.knowledge_repository.reader import RepositoryReader

_LEASE_COLUMNS = "holder_kind, holder_ref, holder_label, token_hash, generation, acquired_at, expires_at"
_LOCK_TIMEOUT = "30s"


class LockedRepository:
    def __init__(self, conn: Connection, user_id: str, enforced_at: datetime | None, lease: dict | None) -> None:
        self._conn = conn
        self.user_id = user_id
        self.enforced_at = enforced_at
        self.lease = lease

    def write(
        self,
        *,
        holder_kind: str,
        holder_ref: str,
        holder_label: str,
        token_hash: str,
        generation: int,
        acquired_at: datetime,
        expires_at: datetime,
    ) -> None:
        self._conn.execute(
            sa.text(
                f"INSERT INTO knowledge_repository_leases (user_id, {_LEASE_COLUMNS}) "
                "VALUES (:u, :kind, :ref, :label, :hash, :gen, :acq, :exp) "
                "ON CONFLICT (user_id) DO UPDATE SET holder_kind = EXCLUDED.holder_kind, "
                "holder_ref = EXCLUDED.holder_ref, holder_label = EXCLUDED.holder_label, "
                "token_hash = EXCLUDED.token_hash, generation = EXCLUDED.generation, "
                "acquired_at = EXCLUDED.acquired_at, expires_at = EXCLUDED.expires_at"
            ),
            {
                "u": self.user_id,
                "kind": holder_kind,
                "ref": holder_ref,
                "label": holder_label,
                "hash": token_hash,
                "gen": generation,
                "acq": acquired_at,
                "exp": expires_at,
            },
        )

    def extend(self, expires_at: datetime) -> None:
        self._conn.execute(
            sa.text("UPDATE knowledge_repository_leases SET expires_at = :exp WHERE user_id = :u"),
            {"u": self.user_id, "exp": expires_at},
        )

    def clear(self, generation: int) -> None:
        self._conn.execute(
            sa.text(
                "UPDATE knowledge_repository_leases SET holder_kind = NULL, holder_ref = NULL, holder_label = NULL, "
                "token_hash = NULL, acquired_at = NULL, expires_at = NULL, generation = :gen WHERE user_id = :u"
            ),
            {"u": self.user_id, "gen": generation},
        )

    def enforce(self, now: datetime) -> None:
        self._conn.execute(
            sa.text(
                "UPDATE knowledge_repositories SET lease_enforced_at = COALESCE(lease_enforced_at, :t) "
                "WHERE user_id = :u"
            ),
            {"u": self.user_id, "t": now},
        )


class KnowledgeRepositoryLeasesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def locked(self, *, reader: RepositoryReader) -> Iterator[LockedRepository | None]:
        user_id = reader.require_owner()
        with self._engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
            row = (
                conn.execute(
                    sa.text("SELECT lease_enforced_at FROM knowledge_repositories WHERE user_id = :u FOR UPDATE"),
                    {"u": user_id},
                )
                .mappings()
                .first()
            )
            if row is None:
                yield None
                return
            lease = (
                conn.execute(
                    sa.text(f"SELECT {_LEASE_COLUMNS} FROM knowledge_repository_leases WHERE user_id = :u"),
                    {"u": user_id},
                )
                .mappings()
                .first()
            )
            yield LockedRepository(conn, user_id, row["lease_enforced_at"], dict(lease) if lease else None)

    def get(self, *, reader: RepositoryReader) -> dict[str, Any] | None:
        user_id = reader.require_owner()
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT r.lease_enforced_at, l.holder_kind, l.holder_ref, l.holder_label, "
                        "l.token_hash IS NOT NULL AS has_token, COALESCE(l.generation, 0) AS generation, "
                        "l.acquired_at, l.expires_at FROM knowledge_repositories r "
                        "LEFT JOIN knowledge_repository_leases l ON l.user_id = r.user_id WHERE r.user_id = :u"
                    ),
                    {"u": user_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None
