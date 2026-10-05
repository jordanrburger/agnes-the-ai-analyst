from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.repositories.source_connections_pg import SourceConnectionsPgRepository
from src.repositories.table_registry_pg import TableRegistryPgRepository


@dataclass(frozen=True)
class EnforcementInputs:
    epoch: tuple[str, int] | None
    rows: list[dict[str, Any]]
    connections: list[dict[str, Any]]
    default: dict[str, Any] | None


class SourceEnforcementSnapshotPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def epoch(self) -> tuple[str, int] | None:
        with self._engine.connect() as conn:
            return _epoch(conn)

    @contextmanager
    def _snapshot(self) -> Iterator[Connection]:
        with self._engine.connect() as conn, conn.begin():
            conn.execute(sa.text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            yield conn

    def load(self, *, between: Callable[[str], None] | None = None) -> EnforcementInputs:
        step = between or (lambda _name: None)
        with self._snapshot() as conn:
            epoch = _epoch(conn)
            step("epoch")
            rows = [
                TableRegistryPgRepository._decode_row(dict(r))
                for r in conn.execute(
                    sa.text("SELECT * FROM table_registry WHERE source_type = 'bigquery' ORDER BY name")
                )
                .mappings()
                .all()
            ]
            step("registry")
            connections = [
                SourceConnectionsPgRepository._decode(dict(r))
                for r in conn.execute(
                    sa.text("SELECT * FROM source_connections WHERE source_type = 'bigquery' ORDER BY name")
                )
                .mappings()
                .all()
            ]
            step("connections")
            default = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM source_connections WHERE source_type = 'bigquery' AND is_default "
                        "ORDER BY created_at LIMIT 1"
                    )
                )
                .mappings()
                .fetchone()
            )
            step("default")
        return EnforcementInputs(
            epoch=epoch,
            rows=rows,
            connections=[c for c in connections if c is not None],
            default=SourceConnectionsPgRepository._decode(dict(default)) if default else None,
        )


def _epoch(conn: Connection) -> tuple[str, int] | None:
    row = conn.execute(
        sa.text(
            "SELECT token || ':' || 'bigquery_enforcement_epoch'::regclass::oid::text, epoch "
            "FROM bigquery_enforcement_epoch WHERE id = 1"
        )
    ).fetchone()
    return (str(row[0]), int(row[1])) if row else None
