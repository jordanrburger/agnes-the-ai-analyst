from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.directory.sync import SYNC_FIELDS, SYNC_PREFIX, SYNC_SOURCES, OrgProfile
from src.directory.units import unit_path_of
from src.user_identity import normalize_email

_SOURCE_COLUMNS = (
    "source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count, "
    "kind, last_error, last_error_at, missing_scope, renamed_from"
)
_ATTRIBUTE_COLUMNS = "email, source, unit, unit_path, manager_email, title, name, updated_at"
ADMIN_SOURCE = "admin"


_SYNC_ROW_COLUMNS = (
    "source, email, user_id, external_id, unit, unit_path, manager_email, title, name, reported_at, stale_since"
)


def _row(mapping: Any) -> dict[str, Any]:
    row = dict(mapping)
    path = row.get("unit_path")
    if isinstance(path, str):
        row["unit_path"] = json.loads(path)
    filled = row.get("filled_from")
    if isinstance(filled, str):
        row["filled_from"] = json.loads(filled)
    return row


def _unit_value(row: dict[str, Any]) -> tuple[str, ...] | None:
    path = unit_path_of(row.get("unit"), row.get("unit_path"))
    return tuple(path) if path else None


def _field_value(row: dict[str, Any], field: str) -> Any:
    if field == "unit":
        return _unit_value(row)
    value = row.get(field)
    return value if value else None


def _precedence(row: dict[str, Any]) -> tuple[bool, int]:
    source = row["source"]
    rank = SYNC_SOURCES.index(source) if source in SYNC_SOURCES else len(SYNC_SOURCES)
    return (row.get("stale_since") is not None, rank)


def _ensure_sync_source(conn: sa.Connection, source: str) -> None:
    conn.execute(
        sa.text(
            """INSERT INTO org_sources
                 (source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count, kind)
               VALUES (:source, now(), now(), NULL, 0, 0, 0, 'sync')
               ON CONFLICT (source) DO NOTHING"""
        ),
        {"source": source},
    )


_DEFERRED_HEADERS: ContextVar[dict[str, bool] | None] = ContextVar("directory_deferred_sync_headers", default=None)


def _update_sync_header(conn: sa.Connection, source: str, *, succeeded: bool) -> None:
    deferred = _DEFERRED_HEADERS.get()
    if deferred is not None:
        deferred[source] = deferred.get(source, False) or succeeded
        return
    _write_sync_header(conn, source, succeeded=succeeded)


def _write_sync_header(conn: sa.Connection, source: str, *, succeeded: bool) -> None:
    success = ", last_error = NULL, missing_scope = NULL, generated_at = now()" if succeeded else ""
    conn.execute(
        sa.text(
            f"""UPDATE org_sources SET
                 imported_at = now(),
                 row_count = counts.total,
                 matched_count = counts.matched,
                 unmatched_count = counts.total - counts.matched{success}
               FROM (
                 SELECT count(*) AS total,
                        count(*) FILTER (
                          WHERE EXISTS (
                            SELECT 1 FROM users u WHERE lower(u.email) = r.email
                          )
                        ) AS matched
                 FROM directory_sync_rows r WHERE r.source = :source AND r.stale_since IS NULL
               ) AS counts
               WHERE org_sources.source = :source"""
        ),
        {"source": source},
    )


_SYNC_PEOPLE = """FROM users u
    LEFT JOIN group_sync_state s ON s.user_id = u.id AND s.source = :clock
    WHERE u.active AND u.deactivated_at IS NULL AND u.kind = 'human' AND u.email IS NOT NULL"""
_DUE_FOR_SYNC = (
    _SYNC_PEOPLE
    + """
      AND (s.attempted_at IS NULL
           OR s.attempted_at < now() - make_interval(secs => :older_than)
           OR s.last_outcome LIKE 'unavailable:%')"""
)


_MERGE_LOCK = "directory_merge"


def reserved_source_error(source: str) -> str | None:
    if source == ADMIN_SOURCE:
        return f"the source {ADMIN_SOURCE!r} is reserved for corrections an admin applies"
    if source.startswith(SYNC_PREFIX):
        return f"source names starting with {SYNC_PREFIX!r} are reserved for directory sync"
    return None


def _lock_all(conn: sa.Connection) -> None:
    conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": _MERGE_LOCK})


def _lock_emails(conn: sa.Connection, emails: Iterable[str]) -> None:
    wanted = sorted({e for e in emails if e})
    if not wanted:
        return
    conn.execute(sa.text("SELECT pg_advisory_xact_lock_shared(hashtext(:k))"), {"k": _MERGE_LOCK})
    for email in wanted:
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"{_MERGE_LOCK}:{email}"})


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
        reserved = reserved_source_error(source)
        if reserved:
            raise ValueError(reserved)
        with self._engine.begin() as conn:
            _lock_all(conn)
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
            previous_emails = {
                r[0]
                for r in conn.execute(
                    sa.text("SELECT email FROM user_org_attributes WHERE source = :source"), {"source": source}
                ).all()
            }
            conn.execute(
                sa.text(
                    "DELETE FROM user_org_attributes WHERE source = :source AND NOT (email = ANY(CAST(:emails AS text[])))"
                ),
                {"source": source, "emails": sorted({r["email"] for r in rows})},
            )
            if rows:
                conn.execute(
                    sa.text(
                        """INSERT INTO user_org_attributes
                             (email, source, unit, unit_path, manager_email, title, name, updated_at)
                           VALUES (:email, :source, :unit, CAST(:unit_path AS jsonb), :manager_email, :title, :name,
                                   now())
                           ON CONFLICT (email) DO UPDATE SET
                             source = EXCLUDED.source,
                             unit = CASE WHEN user_org_attributes.filled_from ->> 'unit' = 'admin'
                                         THEN user_org_attributes.unit ELSE EXCLUDED.unit END,
                             unit_path = CASE WHEN user_org_attributes.filled_from ->> 'unit' = 'admin'
                                              THEN user_org_attributes.unit_path ELSE EXCLUDED.unit_path END,
                             manager_email = CASE WHEN user_org_attributes.filled_from ->> 'manager_email' = 'admin'
                                                  THEN user_org_attributes.manager_email
                                                  ELSE EXCLUDED.manager_email END,
                             title = CASE WHEN user_org_attributes.filled_from ->> 'title' = 'admin'
                                          THEN user_org_attributes.title ELSE EXCLUDED.title END,
                             name = CASE WHEN user_org_attributes.filled_from ->> 'name' = 'admin'
                                         THEN user_org_attributes.name ELSE EXCLUDED.name END,
                             updated_at = EXCLUDED.updated_at,
                             filled_from = (
                               SELECT jsonb_object_agg(pinned.key, pinned.value)
                               FROM jsonb_each(user_org_attributes.filled_from) AS pinned
                               WHERE pinned.value = to_jsonb('admin'::text)
                             )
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
                            "name": r.get("name"),
                        }
                        for r in sorted(rows, key=lambda r: r["email"])
                    ],
                )
            self._merge(conn, sorted(previous_emails | {r["email"] for r in rows}), locked=True)
            header = (
                conn.execute(
                    sa.text(f"SELECT {_SOURCE_COLUMNS} FROM org_sources WHERE source = :source"), {"source": source}
                )
                .mappings()
                .one()
            )
        incoming = {r["email"] for r in rows}
        return {
            **dict(header),
            "removed_emails": sorted(previous_emails - incoming),
            "added_count": len(incoming - previous_emails),
            "kept_count": len(incoming & previous_emails),
        }

    def source_emails(self, source: str) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT email FROM user_org_attributes WHERE source = :source ORDER BY email"),
                {"source": source},
            ).all()
        return [r[0] for r in rows]

    def remove_source(self, source: str) -> dict[str, Any] | None:
        reserved = reserved_source_error(source)
        if reserved:
            raise ValueError(reserved)
        with self._engine.begin() as conn:
            _lock_all(conn)
            exists = conn.execute(
                sa.text("SELECT 1 FROM org_sources WHERE source = :source AND kind = 'import'"), {"source": source}
            ).first()
            if exists is None:
                return None
            previous_emails = sorted(
                r[0]
                for r in conn.execute(
                    sa.text("SELECT email FROM user_org_attributes WHERE source = :source"), {"source": source}
                ).all()
            )
            conn.execute(sa.text("DELETE FROM user_org_attributes WHERE source = :source"), {"source": source})
            conn.execute(sa.text("DELETE FROM org_sources WHERE source = :source"), {"source": source})
            self._merge(conn, previous_emails, locked=True)
        return {"source": source, "removed_emails": previous_emails}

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
                    conn.execute(sa.text(f"SELECT {_ATTRIBUTE_COLUMNS}, filled_from FROM user_org_attributes"))
                    .mappings()
                    .all()
                )
        return [dict(r) for r in sources], {r["email"]: _row(r) for r in attributes}

    def has_any_source(self) -> bool:
        with self._engine.connect() as conn:
            return conn.execute(sa.text("SELECT 1 FROM org_sources LIMIT 1")).first() is not None

    def attributes_by_email(self, emails: list[str] | None = None) -> dict[str, dict[str, Any]]:
        with self._engine.connect() as conn:
            if emails is None:
                rows = (
                    conn.execute(sa.text(f"SELECT {_ATTRIBUTE_COLUMNS}, filled_from FROM user_org_attributes"))
                    .mappings()
                    .all()
                )
            elif not emails:
                return {}
            else:
                rows = (
                    conn.execute(
                        sa.text(
                            f"SELECT {_ATTRIBUTE_COLUMNS}, filled_from FROM user_org_attributes WHERE email = ANY(:emails)"
                        ),
                        {"emails": list(emails)},
                    )
                    .mappings()
                    .all()
                )
        return {r["email"]: _row(r) for r in rows}

    def attributes_for_unit(self, leaf: str, path_less_units: list[str]) -> dict[str, dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_ATTRIBUTE_COLUMNS}, filled_from FROM user_org_attributes "
                        "WHERE jsonb_exists(unit_path, :leaf) "
                        "OR ((unit_path IS NULL OR unit_path = CAST('[]' AS jsonb)) AND unit = ANY(:units))"
                    ),
                    {"leaf": leaf, "units": list(path_less_units)},
                )
                .mappings()
                .all()
            )
        return {r["email"]: _row(r) for r in rows}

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

    def get(self, email: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_ATTRIBUTE_COLUMNS}, filled_from FROM user_org_attributes WHERE email = :email"),
                    {"email": email},
                )
                .mappings()
                .first()
            )
        return _row(row) if row is not None else None

    def reporting_edges(self) -> list[tuple[str, str | None, str | None]]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT email, manager_email, name FROM user_org_attributes")).all()
        return [(r[0], r[1], r[2]) for r in rows]

    def names_by_email(self, emails: list[str]) -> dict[str, str]:
        wanted = sorted({e for e in emails if e})
        if not wanted:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT email, name FROM user_org_attributes "
                    "WHERE email = ANY(:emails) AND name IS NOT NULL AND name <> ''"
                ),
                {"emails": wanted},
            ).all()
        return {r[0]: r[1] for r in rows}

    def reports_of(self, manager_email: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_ATTRIBUTE_COLUMNS}, filled_from FROM user_org_attributes "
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

    def branch_paths(self) -> list[list[str]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT DISTINCT unit_path FROM user_org_attributes WHERE unit_path IS NOT NULL")
            ).all()
        paths = {tuple(path) for (value,) in rows if (path := unit_path_of(None, value))}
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
        corrected: str | None = None,
        conn: sa.Connection | None = None,
        name: str | None = None,
    ) -> dict[str, Any]:
        values = {"unit": unit, "unit_path": unit_path, "manager_email": manager_email, "title": title, "name": name}
        if conn is not None:
            return self._upsert_admin(conn, email, lambda _held: values, imported_by=imported_by, corrected=corrected)
        with self._engine.begin() as own:
            return self._upsert_admin(own, email, lambda _held: values, imported_by=imported_by, corrected=corrected)

    def correct(
        self,
        conn: sa.Connection,
        email: str,
        values_from: Callable[[dict[str, Any] | None], dict[str, Any]],
        *,
        imported_by: str | None,
        corrected: str,
    ) -> dict[str, Any]:
        return self._upsert_admin(conn, email, values_from, imported_by=imported_by, corrected=corrected)

    def _upsert_admin(
        self,
        conn: sa.Connection,
        email: str,
        values_from: Callable[[dict[str, Any] | None], dict[str, Any]],
        *,
        imported_by: str | None,
        corrected: str | None,
    ) -> dict[str, Any]:
        _lock_emails(conn, [email])
        conn.execute(
            sa.text(
                """INSERT INTO org_sources
                     (source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count,
                      kind)
                   VALUES (:source, now(), now(), :imported_by, 0, 0, 0, 'admin')
                   ON CONFLICT (source) DO NOTHING"""
            ),
            {"source": ADMIN_SOURCE, "imported_by": imported_by},
        )
        previous = (
            conn.execute(
                sa.text(
                    f"SELECT {_ATTRIBUTE_COLUMNS}, filled_from FROM user_org_attributes WHERE email = :email FOR UPDATE"
                ),
                {"email": email},
            )
            .mappings()
            .first()
        )
        wanted_values = values_from(_row(previous) if previous is not None else None)
        unit_path = wanted_values["unit_path"]
        owner = ADMIN_SOURCE
        kept: dict[str, str] = {}
        if previous is not None:
            old_row = _row(previous)
            provenance = dict(old_row.get("filled_from") or {})
            if old_row["source"] != ADMIN_SOURCE:
                owner = str(old_row["source"])
                kept = provenance
                for field in SYNC_FIELDS:
                    if field == corrected or _field_value(old_row, field) != _field_value(wanted_values, field):
                        kept[field] = ADMIN_SOURCE
            else:
                for field, source in provenance.items():
                    if field == corrected:
                        continue
                    value = _field_value(old_row, field)
                    if value is not None and value == _field_value(wanted_values, field):
                        kept[field] = source
        row = (
            conn.execute(
                sa.text(
                    f"""INSERT INTO user_org_attributes
                         (email, source, unit, unit_path, manager_email, title, name, updated_at, filled_from)
                       VALUES (:email, :source, :unit, CAST(:unit_path AS jsonb), :manager_email, :title, :name,
                               now(), CAST(:filled_from AS jsonb))
                       ON CONFLICT (email) DO UPDATE SET
                         source = :source,
                         unit = EXCLUDED.unit,
                         unit_path = EXCLUDED.unit_path,
                         manager_email = EXCLUDED.manager_email,
                         title = EXCLUDED.title,
                         name = EXCLUDED.name,
                         updated_at = now(),
                         filled_from = EXCLUDED.filled_from
                       RETURNING {_ATTRIBUTE_COLUMNS}"""
                ),
                {
                    "email": email,
                    "source": owner,
                    "unit": wanted_values["unit"],
                    "unit_path": json.dumps(unit_path) if unit_path else None,
                    "manager_email": wanted_values["manager_email"],
                    "title": wanted_values["title"],
                    "name": wanted_values.get("name"),
                    "filled_from": json.dumps(kept) if kept else None,
                },
            )
            .mappings()
            .one()
        )
        self._merge(conn, [email])
        row = (
            conn.execute(
                sa.text(f"SELECT {_ATTRIBUTE_COLUMNS}, filled_from FROM user_org_attributes WHERE email = :email"),
                {"email": email},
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

    def _merge(self, conn: sa.Connection, emails: list[str], *, locked: bool = False) -> dict[str, list[str]]:
        wanted = sorted({e for e in emails if e})
        if not wanted:
            return {}
        if not locked:
            _lock_emails(conn, wanted)
        sync_rows = (
            conn.execute(
                sa.text(f"SELECT {_SYNC_ROW_COLUMNS} FROM directory_sync_rows WHERE email = ANY(:emails)"),
                {"emails": wanted},
            )
            .mappings()
            .all()
        )
        ranked: dict[str, list[dict[str, Any]]] = {}
        for raw in sync_rows:
            candidate = _row(raw)
            ranked.setdefault(candidate["email"], []).append(candidate)
        best: dict[str, dict[str, Any]] = {}
        picked: dict[str, dict[str, dict[str, Any]]] = {}
        for email, candidates in ranked.items():
            candidates.sort(key=_precedence)
            best[email] = candidates[0]
            picked[email] = {
                field: next((c for c in candidates if _field_value(c, field) is not None), candidates[0])
                for field in SYNC_FIELDS
            }
        if not best:
            return {}
        visible = {
            r["email"]: _row(r)
            for r in conn.execute(
                sa.text(
                    f"SELECT {_ATTRIBUTE_COLUMNS}, filled_from FROM user_org_attributes "
                    "WHERE email = ANY(:emails) ORDER BY email FOR UPDATE"
                ),
                {"emails": sorted(best)},
            )
            .mappings()
            .all()
        }
        changed: dict[str, list[str]] = {}
        for email in sorted(best):
            chosen = best[email]
            picks = picked[email]
            old = visible.get(email)
            pinned = [f for f, s in ((old or {}).get("filled_from") or {}).items() if s == ADMIN_SOURCE]
            if old is None or str(old["source"]).startswith(SYNC_PREFIX):
                new_values = {
                    "unit": picks["unit"].get("unit"),
                    "unit_path": picks["unit"].get("unit_path"),
                    "manager_email": picks["manager_email"].get("manager_email"),
                    "title": picks["title"].get("title"),
                    "name": picks["name"].get("name"),
                }
                new_source = chosen["source"]
                filled_picks = {
                    field: pick["source"]
                    for field, pick in picks.items()
                    if pick["source"] != new_source and _field_value(pick, field) is not None
                }
                for field in pinned:
                    for column in ("unit", "unit_path") if field == "unit" else (field,):
                        new_values[column] = (old or {}).get(column)
                    filled_picks[field] = ADMIN_SOURCE
                filled: dict[str, str] | None = filled_picks or None
            else:
                previous_filled = old.get("filled_from") or {}
                new_values = {f: old.get(f) for f in ("unit", "unit_path", "manager_email", "title", "name")}
                new_source = old["source"]
                filled_map: dict[str, str] = {field: ADMIN_SOURCE for field in pinned}
                for field in SYNC_FIELDS:
                    if field in pinned:
                        continue
                    if _field_value(old, field) is not None and field not in previous_filled:
                        continue
                    pick = picks[field]
                    if field == "unit":
                        new_values["unit"] = pick.get("unit")
                        new_values["unit_path"] = pick.get("unit_path")
                    else:
                        new_values[field] = pick.get(field)
                    if _field_value(pick, field) is not None:
                        filled_map[field] = pick["source"]
                filled = filled_map or None
            before = old or {}
            fields = [f for f in SYNC_FIELDS if _field_value(before, f) != _field_value(new_values, f)]
            unchanged = (
                old is not None
                and not fields
                and old["source"] == new_source
                and (old.get("filled_from") or None) == filled
            )
            if unchanged:
                continue
            conn.execute(
                sa.text(
                    """INSERT INTO user_org_attributes
                         (email, source, unit, unit_path, manager_email, title, name, updated_at, filled_from)
                       VALUES (:email, :source, :unit, CAST(:unit_path AS jsonb), :manager_email, :title, :name,
                               now(), CAST(:filled_from AS jsonb))
                       ON CONFLICT (email) DO UPDATE SET
                         source = EXCLUDED.source,
                         unit = EXCLUDED.unit,
                         unit_path = EXCLUDED.unit_path,
                         manager_email = EXCLUDED.manager_email,
                         title = EXCLUDED.title,
                         name = EXCLUDED.name,
                         filled_from = EXCLUDED.filled_from,
                         updated_at = CASE WHEN :touched THEN now() ELSE user_org_attributes.updated_at END"""
                ),
                {
                    "email": email,
                    "source": new_source,
                    "unit": new_values.get("unit"),
                    "unit_path": json.dumps(new_values["unit_path"]) if new_values.get("unit_path") else None,
                    "manager_email": new_values.get("manager_email"),
                    "title": new_values.get("title"),
                    "name": new_values.get("name"),
                    "filled_from": json.dumps(filled) if filled else None,
                    "touched": bool(fields) or old is None or old["source"] != new_source,
                },
            )
            if fields:
                changed[email] = fields
        return changed

    @contextmanager
    def batched_sync_headers(self) -> Iterator[None]:
        pending: dict[str, bool] = {}
        token = _DEFERRED_HEADERS.set(pending)
        try:
            yield
        finally:
            _DEFERRED_HEADERS.reset(token)
            if pending:
                with self._engine.begin() as conn:
                    for source, succeeded in pending.items():
                        _write_sync_header(conn, source, succeeded=succeeded)

    def record_sync_profile(self, source: str, *, email: str, user_id: str, profile: OrgProfile) -> list[str]:
        if source not in SYNC_SOURCES:
            raise ValueError(f"{source!r} is not a directory sync source")
        email = normalize_email(email)
        path = list(profile.unit_path) if profile.unit_path else None
        with self._engine.begin() as conn:
            _lock_emails(conn, [email])
            _ensure_sync_source(conn, source)
            conn.execute(
                sa.text(
                    """INSERT INTO directory_sync_rows
                         (source, email, user_id, external_id, unit, unit_path, manager_email, title, name,
                          reported_at, stale_since)
                       VALUES (:source, :email, :user_id, :external_id, :unit, CAST(:unit_path AS jsonb),
                               :manager_email, :title, :name, now(), NULL)
                       ON CONFLICT (source, email) DO UPDATE SET
                         user_id = EXCLUDED.user_id,
                         external_id = EXCLUDED.external_id,
                         unit = EXCLUDED.unit,
                         unit_path = EXCLUDED.unit_path,
                         manager_email = EXCLUDED.manager_email,
                         title = EXCLUDED.title,
                         name = EXCLUDED.name,
                         reported_at = now(),
                         stale_since = NULL"""
                ),
                {
                    "source": source,
                    "email": email,
                    "user_id": user_id,
                    "external_id": profile.external_id or None,
                    "unit": path[-1] if path else None,
                    "unit_path": json.dumps(path) if path else None,
                    "manager_email": profile.manager_email,
                    "title": profile.title,
                    "name": profile.name,
                },
            )
            changed = self._merge(conn, [email])
            _update_sync_header(conn, source, succeeded=True)
        return changed.get(email, [])

    def mark_sync_stale(self, source: str, email: str) -> bool:
        email = normalize_email(email)
        with self._engine.begin() as conn:
            _lock_emails(conn, [email])
            marked = (
                conn.execute(
                    sa.text(
                        "UPDATE directory_sync_rows SET stale_since = now() "
                        "WHERE source = :source AND email = :email AND stale_since IS NULL"
                    ),
                    {"source": source, "email": email},
                ).rowcount
                > 0
            )
            if marked:
                self._merge(conn, [email])
            _update_sync_header(conn, source, succeeded=False)
        return marked

    def not_reported(self, emails: list[str] | None = None) -> dict[str, dict[str, Any]]:
        if emails is not None and not emails:
            return {}
        scoped = "AND r.email = ANY(:emails)" if emails is not None else ""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT r.email, r.source, r.stale_since "
                    "FROM directory_sync_rows r JOIN user_org_attributes a ON a.email = r.email "
                    "WHERE a.source LIKE :prefix AND r.stale_since IS NOT NULL "
                    "AND NOT EXISTS (SELECT 1 FROM directory_sync_rows f "
                    "WHERE f.email = r.email AND f.stale_since IS NULL) "
                    f"{scoped}"
                ),
                {"prefix": SYNC_PREFIX + "%", **({"emails": sorted(set(emails))} if emails is not None else {})},
            ).all()
        found: dict[str, dict[str, Any]] = {}
        for email, source, since in sorted(rows, key=lambda r: (_precedence({"source": r[1]}), r[1])):
            found.setdefault(email, {"source": source, "since": since})
        return found

    def record_sync_error(self, source: str, *, code: str, missing_scope: str | None) -> None:
        if source not in SYNC_SOURCES:
            raise ValueError(f"{source!r} is not a directory sync source")
        with self._engine.begin() as conn:
            _ensure_sync_source(conn, source)
            conn.execute(
                sa.text(
                    """UPDATE org_sources SET
                         imported_at = now(),
                         last_error = :code,
                         last_error_at = now(),
                         missing_scope = :missing_scope
                       WHERE source = :source"""
                ),
                {"source": source, "code": code, "missing_scope": missing_scope},
            )

    def sync_state(self) -> dict[str, dict[str, Any]]:
        sources = list(SYNC_SOURCES)
        with self._engine.connect() as conn:
            conn.execution_options(isolation_level="REPEATABLE READ")
            with conn.begin():
                headers = (
                    conn.execute(
                        sa.text(f"SELECT {_SOURCE_COLUMNS} FROM org_sources WHERE source = ANY(:sources)"),
                        {"sources": sources},
                    )
                    .mappings()
                    .all()
                )
                if not headers:
                    return {}
                latest: dict[str, Any] = {
                    r[0]: r[1]
                    for r in conn.execute(
                        sa.text(
                            "SELECT source, max(reported_at) FROM directory_sync_rows "
                            "WHERE source = ANY(:sources) GROUP BY source"
                        ),
                        {"sources": sources},
                    ).all()
                }
                owned: dict[str, Any] = {
                    r[0]: r[1]
                    for r in conn.execute(
                        sa.text(
                            "SELECT source, count(*) FROM user_org_attributes "
                            "WHERE source = ANY(:sources) GROUP BY source"
                        ),
                        {"sources": sources},
                    ).all()
                }
                filled_rows = conn.execute(
                    sa.text("SELECT filled_from FROM user_org_attributes WHERE filled_from IS NOT NULL")
                ).all()
                pairs = (
                    conn.execute(
                        sa.text(
                            "SELECT r.source, r.email, r.unit, r.unit_path, r.manager_email, r.title, r.name, r.stale_since, "
                            "a.source AS visible_source, a.unit AS visible_unit, "
                            "a.unit_path AS visible_unit_path, a.manager_email AS visible_manager_email, "
                            "a.title AS visible_title, a.name AS visible_name, a.filled_from AS visible_filled_from "
                            "FROM directory_sync_rows r LEFT JOIN user_org_attributes a ON a.email = r.email "
                            "WHERE r.source = ANY(:sources)"
                        ),
                        {"sources": sources},
                    )
                    .mappings()
                    .all()
                )
        filled: dict[str, int] = {}
        for (value,) in filled_rows:
            mapping = json.loads(value) if isinstance(value, str) else value or {}
            for source in set(mapping.values()):
                filled[source] = filled.get(source, 0) + 1
        people: dict[str, int] = {}
        stale: dict[str, int] = {}
        shadowed: dict[str, int] = {}
        for pair in pairs:
            source = pair["source"]
            bucket = stale if pair["stale_since"] is not None else people
            bucket[source] = bucket.get(source, 0) + 1
            visible_source = pair["visible_source"]
            if visible_source is None:
                continue
            synced_row = str(visible_source).startswith(SYNC_PREFIX)
            reported = _row({f: pair[f] for f in ("unit", "unit_path", "manager_email", "title", "name")})
            shown = _row(
                {
                    "unit": pair["visible_unit"],
                    "unit_path": pair["visible_unit_path"],
                    "manager_email": pair["visible_manager_email"],
                    "title": pair["visible_title"],
                    "name": pair["visible_name"],
                    "filled_from": pair["visible_filled_from"],
                }
            )
            provenance = shown.get("filled_from") or {}
            if any(
                _field_value(reported, f) is not None
                and _field_value(reported, f) != _field_value(shown, f)
                and (provenance.get(f) == ADMIN_SOURCE or (f not in provenance and not synced_row))
                for f in SYNC_FIELDS
            ):
                shadowed[source] = shadowed.get(source, 0) + 1
        state: dict[str, dict[str, Any]] = {}
        for header in headers:
            source = header["source"]
            state[source] = {
                **dict(header),
                "last_success_at": latest.get(source),
                "counts": {
                    "people": people.get(source, 0),
                    "stale": stale.get(source, 0),
                    "owned": owned.get(source, 0),
                    "filled": filled.get(source, 0),
                    "shadowed": shadowed.get(source, 0),
                },
            }
        return {source: state[source] for source in SYNC_SOURCES if source in state}

    def due_for_sync(self, clock_source: str, limit: int, older_than_seconds: float) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT u.id, u.email {_DUE_FOR_SYNC} ORDER BY s.attempted_at NULLS FIRST, u.id LIMIT :limit"
                    ),
                    {"clock": clock_source, "older_than": float(older_than_seconds), "limit": limit},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def count_due(self, clock_source: str, older_than_seconds: float, exclude_outcomes: Iterable[str] = ()) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        f"SELECT count(*) {_DUE_FOR_SYNC} "
                        "AND COALESCE(s.last_outcome, '') <> ALL(CAST(:excluded AS text[]))"
                    ),
                    {
                        "clock": clock_source,
                        "older_than": float(older_than_seconds),
                        "excluded": sorted(set(exclude_outcomes)),
                    },
                ).scalar_one()
            )

    def count_blocked(self, clock_source: str, outcomes: Iterable[str]) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(f"SELECT count(*) {_SYNC_PEOPLE} AND s.last_outcome = ANY(CAST(:outcomes AS text[]))"),
                    {"clock": clock_source, "outcomes": sorted(set(outcomes))},
                ).scalar_one()
            )

    def count_recently_read(self, clock_source: str, older_than_seconds: float) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        f"SELECT count(*) {_SYNC_PEOPLE} "
                        "AND s.attempted_at >= now() - make_interval(secs => :older_than) "
                        "AND COALESCE(s.last_outcome, '') NOT LIKE 'unavailable:%' "
                        "AND COALESCE(s.last_outcome, '') <> 'not_eligible'"
                    ),
                    {"clock": clock_source, "older_than": float(older_than_seconds)},
                ).scalar_one()
            )
