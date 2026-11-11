from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.directory.units import unit_path_of

_SOURCE_COLUMNS = "source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count"
_ATTRIBUTE_COLUMNS = "email, source, unit, unit_path, manager_email, title, updated_at"
ADMIN_SOURCE = "admin"


def _row(mapping: Any) -> dict[str, Any]:
    row = dict(mapping)
    path = row.get("unit_path")
    if isinstance(path, str):
        row["unit_path"] = json.loads(path)
    return row


class DirectoryPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def replace_source(
        self,
        *,
        source: str,
        generated_at: datetime,
        rows: list[dict[str, Any]],
        matched_count: int,
        unmatched_count: int,
        imported_by: str | None,
    ) -> dict[str, Any]:
        if source == ADMIN_SOURCE:
            raise ValueError(f"the source {ADMIN_SOURCE!r} is reserved for corrections an admin applies")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO org_sources
                         (source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count)
                       VALUES (:source, :generated_at, now(), :imported_by, :row_count, :matched_count, :unmatched_count)
                       ON CONFLICT (source) DO UPDATE SET
                         generated_at = EXCLUDED.generated_at,
                         imported_at = EXCLUDED.imported_at,
                         imported_by = EXCLUDED.imported_by,
                         row_count = EXCLUDED.row_count,
                         matched_count = EXCLUDED.matched_count,
                         unmatched_count = EXCLUDED.unmatched_count"""
                ),
                {
                    "source": source,
                    "generated_at": generated_at,
                    "imported_by": imported_by,
                    "row_count": len(rows),
                    "matched_count": matched_count,
                    "unmatched_count": unmatched_count,
                },
            )
            conn.execute(sa.text("DELETE FROM user_org_attributes WHERE source = :source"), {"source": source})
            if rows:
                conn.execute(
                    sa.text(
                        """INSERT INTO user_org_attributes
                             (email, source, unit, unit_path, manager_email, title, updated_at)
                           VALUES (:email, :source, :unit, CAST(:unit_path AS jsonb), :manager_email, :title, now())
                           ON CONFLICT (email) DO UPDATE SET
                             source = EXCLUDED.source,
                             unit = EXCLUDED.unit,
                             unit_path = EXCLUDED.unit_path,
                             manager_email = EXCLUDED.manager_email,
                             title = EXCLUDED.title,
                             updated_at = EXCLUDED.updated_at
                           WHERE user_org_attributes.source <> 'admin'"""
                    ),
                    [
                        {
                            "email": r["email"],
                            "source": source,
                            "unit": r.get("unit"),
                            "unit_path": json.dumps(r["unit_path"]) if r.get("unit_path") else None,
                            "manager_email": r.get("manager_email"),
                            "title": r.get("title"),
                        }
                        for r in sorted(rows, key=lambda r: r["email"])
                    ],
                )
            header = (
                conn.execute(
                    sa.text(f"SELECT {_SOURCE_COLUMNS} FROM org_sources WHERE source = :source"), {"source": source}
                )
                .mappings()
                .one()
            )
        return dict(header)

    def list_sources(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(f"SELECT {_SOURCE_COLUMNS} FROM org_sources ORDER BY source")).mappings().all()
        return [dict(r) for r in rows]

    def sources_with_attributes(self) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        with self._engine.connect() as conn:
            conn.execution_options(isolation_level="REPEATABLE READ")
            with conn.begin():
                sources = (
                    conn.execute(sa.text(f"SELECT {_SOURCE_COLUMNS} FROM org_sources ORDER BY source")).mappings().all()
                )
                attributes = (
                    conn.execute(sa.text(f"SELECT {_ATTRIBUTE_COLUMNS} FROM user_org_attributes")).mappings().all()
                )
        return [dict(r) for r in sources], {r["email"]: _row(r) for r in attributes}

    def has_any_source(self) -> bool:
        with self._engine.connect() as conn:
            return conn.execute(sa.text("SELECT 1 FROM org_sources LIMIT 1")).first() is not None

    def attributes_by_email(self, emails: list[str] | None = None) -> dict[str, dict[str, Any]]:
        with self._engine.connect() as conn:
            if emails is None:
                rows = conn.execute(sa.text(f"SELECT {_ATTRIBUTE_COLUMNS} FROM user_org_attributes")).mappings().all()
            elif not emails:
                return {}
            else:
                rows = (
                    conn.execute(
                        sa.text(f"SELECT {_ATTRIBUTE_COLUMNS} FROM user_org_attributes WHERE email = ANY(:emails)"),
                        {"emails": list(emails)},
                    )
                    .mappings()
                    .all()
                )
        return {r["email"]: _row(r) for r in rows}

    def get(self, email: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_ATTRIBUTE_COLUMNS} FROM user_org_attributes WHERE email = :email"),
                    {"email": email},
                )
                .mappings()
                .first()
            )
        return _row(row) if row is not None else None

    def members_of_unit(self, unit: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_ATTRIBUTE_COLUMNS} FROM user_org_attributes "
                        "WHERE unit = :unit OR unit_path @> CAST(:member AS jsonb) ORDER BY email"
                    ),
                    {"unit": unit, "member": json.dumps([unit])},
                )
                .mappings()
                .all()
            )
        return [_row(r) for r in rows]

    def reports_of(self, manager_email: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_ATTRIBUTE_COLUMNS} FROM user_org_attributes "
                        "WHERE manager_email = :manager_email ORDER BY email"
                    ),
                    {"manager_email": manager_email},
                )
                .mappings()
                .all()
            )
        return [_row(r) for r in rows]

    def unit_paths(self) -> list[list[str]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT unit, unit_path FROM user_org_attributes "
                    "WHERE unit_path IS NOT NULL OR (unit IS NOT NULL AND unit <> '')"
                )
            ).all()
        paths = {tuple(path) for unit, value in rows if (path := unit_path_of(unit, value))}
        return sorted(list(path) for path in paths)

    def unit_path_exists(self, path: list[str]) -> bool:
        if not path:
            return False
        wanted = list(path)
        return any(stored[: len(wanted)] == wanted for stored in self.unit_paths())

    def managers(self) -> set[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT DISTINCT manager_email FROM user_org_attributes WHERE manager_email IS NOT NULL")
            ).all()
        return {r[0] for r in rows}

    def upsert_admin(
        self,
        email: str,
        *,
        unit: str | None,
        unit_path: list[str] | None,
        manager_email: str | None,
        title: str | None,
        imported_by: str | None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO org_sources
                         (source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count)
                       VALUES (:source, now(), now(), :imported_by, 0, 0, 0)
                       ON CONFLICT (source) DO NOTHING"""
                ),
                {"source": ADMIN_SOURCE, "imported_by": imported_by},
            )
            row = (
                conn.execute(
                    sa.text(
                        f"""INSERT INTO user_org_attributes
                             (email, source, unit, unit_path, manager_email, title, updated_at)
                           VALUES (:email, :source, :unit, CAST(:unit_path AS jsonb), :manager_email, :title, now())
                           ON CONFLICT (email) DO UPDATE SET
                             source = :source,
                             unit = EXCLUDED.unit,
                             unit_path = EXCLUDED.unit_path,
                             manager_email = EXCLUDED.manager_email,
                             title = EXCLUDED.title,
                             updated_at = now()
                           RETURNING {_ATTRIBUTE_COLUMNS}"""
                    ),
                    {
                        "email": email,
                        "source": ADMIN_SOURCE,
                        "unit": unit,
                        "unit_path": json.dumps(unit_path) if unit_path else None,
                        "manager_email": manager_email,
                        "title": title,
                    },
                )
                .mappings()
                .one()
            )
            conn.execute(
                sa.text(
                    """UPDATE org_sources SET
                         imported_at = now(),
                         imported_by = :imported_by,
                         row_count = counts.total,
                         matched_count = counts.matched,
                         unmatched_count = counts.total - counts.matched
                       FROM (
                         SELECT count(*) AS total,
                                count(*) FILTER (
                                  WHERE EXISTS (
                                    SELECT 1 FROM users u WHERE lower(u.email) = a.email
                                  )
                                ) AS matched
                         FROM user_org_attributes a WHERE a.source = :source
                       ) AS counts
                       WHERE org_sources.source = :source"""
                ),
                {"source": ADMIN_SOURCE, "imported_by": imported_by},
            )
        return _row(row)
