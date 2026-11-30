from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.directory.derive import (
    ADMIN_SOURCE,
    EDIT_FIELDS,
    HIDDEN_FIELD,
    HOLDING_EDIT_SQL,
    IGNORED_FIELD,
    RELEASABLE_FIELDS,
    HELD_FIELD,
    derive,
    edit_value_of,
    ensure_admin_source,
    source_values,
)
from src.directory.departure import (
    ADMIN_HOLD,
    SYNC_KIND,
    current_main,
    deciding_holder,
    holding_order,
    load_holdings,
    purge_expired_removals,
)
from src.directory.derive import field_value as _field_value
from src.directory.derive import lock_all as _lock_all
from src.directory.derive import lock_emails as _lock_emails
from src.directory.derive import row_of as _row
from src.directory.derive import sync_precedence as _precedence
from src.directory.pairing import (
    Applied,
    _holder,
    add_identity,
    apply_user,
    email_holders,
    has_other_identity,
    listed_from_profile,
    people_referring_to,
    provider_of,
    recompute_departure,
)
from src.directory import review as _review
from src.directory.main_source import MainSourceError, apply_main_renames, plan_main_source
from src.directory.unmatched import provider_for
from src.repositories.directory_scim_pg import insert_in, update_in
from src.directory.hr_pairing import (
    IDENTITY_KIND,
    _merged,
    hr_row_from_profile,
    pair_person,
    resolve_manager,
    write_source_row,
)
from src.directory.sync import (
    SYNC_FIELDS,
    SYNC_PREFIX,
    SYNC_SOURCES,
    ListedUser,
    departure_grace_days,
)
from src.directory.units import unit_path_of
from src.user_identity import normalize_email

_SOURCE_COLUMNS = (
    "source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count, "
    "kind, last_error, last_error_at, missing_scope, renamed_from, rank, main, held_empty, version, columns, stale_after_hours, "
    "mass_removal_threshold"
)
_SYNC_SOURCE_COLUMNS = (
    _SOURCE_COLUMNS
    + ", sync_cursor, last_sweep_at, last_error_detail, person_error, person_error_detail, person_error_at"
)
_SYNC_HEADERS_SQL = f"SELECT {_SYNC_SOURCE_COLUMNS} FROM org_sources WHERE source = ANY(:sources)"
_ATTRIBUTE_COLUMNS = "email, source, unit, unit_path, manager_email, title, name, updated_at"
_PERSON_COLUMNS = "p.id, p.primary_email, p.user_id, p.status"
_RANKED_KINDS_SQL = "'import', 'scim'"
_SOURCE_ORDER_SQL = "main DESC, (kind = 'sync'), rank NULLS LAST, source"
_EDIT_BATCH = 500
_REDERIVE_CHUNK = 1000
_ACCOUNT_MATCH = "EXISTS (SELECT 1 FROM users u WHERE lower(u.email) = {email})"


def _departure_state(removed: bool, kind: str) -> str:
    if removed:
        return "removed"
    return "left" if kind == ADMIN_HOLD else "terminated"


def _ensure_sync_source(conn: sa.Connection, source: str) -> None:
    conn.execute(
        sa.text(
            """INSERT INTO org_sources
                 (source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count, kind, rank)
               VALUES (:source, now(), now(), NULL, 0, 0, 0, 'sync',
                       COALESCE((SELECT max(rank) FROM org_sources WHERE kind = 'sync'), 0) + 1)
               ON CONFLICT (source) DO NOTHING"""
        ),
        {"source": source},
    )


def _write_sync_header(conn: sa.Connection, source: str, *, succeeded: bool) -> None:
    success = ", last_error = NULL, last_error_detail = NULL, generated_at = now()" if succeeded else ""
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


def _write_import_counts(conn: sa.Connection, source: str) -> None:
    conn.execute(
        sa.text(
            f"""UPDATE org_sources SET
                 row_count = counts.total,
                 matched_count = counts.matched,
                 unmatched_count = counts.total - counts.matched
               FROM (
                 SELECT count(*) AS total,
                        count(*) FILTER (WHERE {_ACCOUNT_MATCH.format(email="r.email")}) AS matched
                 FROM directory_source_rows r WHERE r.source = :source AND r.removed_at IS NULL
               ) AS counts
               WHERE org_sources.source = :source"""
        ),
        {"source": source},
    )


def _has_visible_edit(conn: sa.Connection, person_id: str) -> bool:
    return (
        conn.execute(
            sa.text(f"SELECT 1 FROM directory_admin_edits WHERE person_id = :person AND {HOLDING_EDIT_SQL} LIMIT 1"),
            {"person": person_id},
        ).first()
        is not None
    )


def _write_admin_header(conn: sa.Connection, imported_by: str | None, person_id: str, *, had: bool) -> None:
    delta = int(_has_visible_edit(conn, person_id)) - int(had)
    conn.execute(
        sa.text(
            f"""UPDATE org_sources SET
                 imported_at = now(),
                 imported_by = COALESCE(:imported_by, org_sources.imported_by),
                 row_count = org_sources.row_count + :delta,
                 matched_count = org_sources.matched_count + :delta * m.matched,
                 unmatched_count = org_sources.unmatched_count + :delta * (1 - m.matched)
               FROM (
                 SELECT CASE WHEN {_ACCOUNT_MATCH.format(email="p.primary_email")} THEN 1 ELSE 0 END AS matched
                 FROM directory_people p WHERE p.id = :person
               ) AS m
               WHERE org_sources.source = :source"""
        ),
        {"source": ADMIN_SOURCE, "imported_by": imported_by, "person": person_id, "delta": delta},
    )


def _json_list(value: Any) -> list[dict[str, Any]]:
    loaded = json.loads(value) if isinstance(value, str) else value
    return loaded if isinstance(loaded, list) else []


def reserved_source_error(source: str) -> str | None:
    if source == ADMIN_SOURCE:
        return f"the source {ADMIN_SOURCE!r} is reserved for corrections an admin applies"
    if source.startswith(SYNC_PREFIX):
        return f"source names starting with {SYNC_PREFIX!r} are reserved for directory sync"
    return None


def _people_for_emails(
    conn: sa.Connection, emails: Iterable[str], user_ids: dict[str, str] | None = None
) -> dict[str, str]:
    wanted = sorted({e for e in emails if e})
    if not wanted:
        return {}

    def lookup(names: list[str]) -> dict[str, str]:
        found: dict[str, str] = {}
        for value, person_id in conn.execute(
            sa.text(
                "SELECT lower(value), person_id FROM directory_identities "
                "WHERE kind IN ('email', 'alias') AND lower(value) = ANY(:emails) ORDER BY (kind = 'email')"
            ),
            {"emails": names},
        ).all():
            found[value] = person_id
        return found

    found = lookup(wanted)
    missing = [e for e in wanted if e not in found]
    if missing:
        given = user_ids or {}
        created = [{"id": uuid.uuid4().hex, "email": e, "user_id": given.get(e)} for e in missing]
        conn.execute(
            sa.text(
                """INSERT INTO directory_people (id, primary_email, user_id)
                   VALUES (CAST(:id AS varchar), CAST(:email AS varchar), COALESCE(CAST(:user_id AS varchar), (
                     SELECT u.id FROM users u WHERE lower(u.email) = CAST(:email AS text) ORDER BY u.id LIMIT 1)))
                   ON CONFLICT DO NOTHING"""
            ),
            created,
        )
        conn.execute(
            sa.text(
                """INSERT INTO directory_identities (person_id, kind, value)
                   SELECT p.id, 'email', p.primary_email FROM directory_people p
                   WHERE lower(p.primary_email) = ANY(:emails)
                     AND NOT EXISTS (SELECT 1 FROM directory_identities i WHERE i.person_id = p.id)
                   ON CONFLICT DO NOTHING"""
            ),
            {"emails": missing},
        )
        found = lookup(wanted)
    for email, user_id in (user_ids or {}).items():
        if user_id and email in found:
            conn.execute(
                sa.text("UPDATE directory_people SET user_id = :user_id WHERE id = :id AND user_id IS NULL"),
                {"user_id": user_id, "id": found[email]},
            )
    conn.execute(
        sa.text(
            """UPDATE directory_people p SET user_id = u.id FROM users u
               WHERE p.id = ANY(:ids) AND p.user_id IS NULL
                 AND u.id = (SELECT min(v.id) FROM users v WHERE lower(v.email) = lower(p.primary_email))
                 AND NOT EXISTS (SELECT 1 FROM directory_people o WHERE o.user_id = u.id)"""
        ),
        {"ids": sorted(set(found.values()))},
    )
    from src.directory.unit_groups import sync_members

    sync_members(conn, found.values())
    return found


def _person_for_email(conn: sa.Connection, email: str, user_id: str | None = None) -> str:
    return _people_for_emails(conn, [email], {email: user_id} if user_id else None)[email]


def _derived_row(conn: sa.Connection, email: str) -> dict[str, Any] | None:
    found = (
        conn.execute(
            sa.text(f"SELECT {_ATTRIBUTE_COLUMNS}, filled_from FROM user_org_attributes WHERE email = :email"),
            {"email": email},
        )
        .mappings()
        .first()
    )
    return _row(found) if found is not None else None


def _person_email(conn: sa.Connection, person_id: str) -> str:
    return str(
        conn.execute(
            sa.text("SELECT lower(primary_email) FROM directory_people WHERE id = :id"), {"id": person_id}
        ).scalar_one()
    )


def _write_edits(
    conn: sa.Connection,
    person_id: str,
    edits: dict[str, Any],
    *,
    set_by: str | None,
    reason: str | None,
    report_id: str | None,
) -> None:
    for name, value in edits.items():
        if name == HIDDEN_FIELD and not value:
            conn.execute(
                sa.text("DELETE FROM directory_admin_edits WHERE person_id = :person AND field = :field"),
                {"person": person_id, "field": name},
            )
            continue
        conn.execute(
            sa.text(
                """INSERT INTO directory_admin_edits (person_id, field, value, set_by, set_at, reason, report_id)
                   VALUES (:person, :field, CAST(:value AS jsonb), :set_by, now(), :reason, :report_id)
                   ON CONFLICT (person_id, field) DO UPDATE SET
                     value = EXCLUDED.value,
                     set_by = EXCLUDED.set_by,
                     set_at = EXCLUDED.set_at,
                     reason = EXCLUDED.reason,
                     report_id = EXCLUDED.report_id"""
            ),
            {
                "person": person_id,
                "field": name,
                "value": json.dumps(True if name == HIDDEN_FIELD else value),
                "set_by": set_by,
                "reason": reason,
                "report_id": report_id,
            },
        )


def _display(name: str, value: Any) -> Any:
    if name == "unit":
        return unit_path_of((value or {}).get("unit"), (value or {}).get("unit_path")) if value else None
    return value if value else None


def _display_row(name: str, row: dict[str, Any]) -> Any:
    if name == "unit":
        return unit_path_of(row.get("unit"), row.get("unit_path"))
    return row.get(name) or None


def _renumber_imports(conn: sa.Connection, ordered: list[str]) -> None:
    if ordered:
        main = current_main(conn)
        conn.execute(
            sa.text(f"UPDATE org_sources SET rank = :rank WHERE source = :source AND kind IN ({_RANKED_KINDS_SQL})"),
            [{"source": s, "rank": i} for i, s in enumerate(sorted(ordered, key=lambda s: s != main), 1)],
        )


def _ranked_imports(conn: sa.Connection) -> list[str]:
    return [
        r[0]
        for r in conn.execute(
            sa.text(
                f"SELECT source FROM org_sources WHERE kind IN ({_RANKED_KINDS_SQL}) AND removed_at IS NULL "
                "ORDER BY rank NULLS LAST, source"
            )
        ).all()
    ]


def _ranked_providers(conn: sa.Connection) -> list[str]:
    return [
        r[0]
        for r in conn.execute(
            sa.text("SELECT source FROM org_sources WHERE kind = 'sync' ORDER BY rank NULLS LAST, source")
        ).all()
    ]


def _renumber_providers(conn: sa.Connection, ordered: list[str]) -> None:
    if ordered:
        conn.execute(
            sa.text("UPDATE org_sources SET rank = :rank WHERE source = :source AND kind = 'sync'"),
            [{"source": s, "rank": i} for i, s in enumerate(ordered, 1)],
        )


def _rederive_everyone(conn: sa.Connection, *, log_changes: bool = True) -> None:
    purge_expired_removals(conn)
    everyone = [r[0] for r in conn.execute(sa.text("SELECT id FROM directory_people ORDER BY id")).all()]
    for start in range(0, len(everyone), _REDERIVE_CHUNK):
        chunk = set(everyone[start : start + _REDERIVE_CHUNK])
        recompute_departure(conn, chunk)
        derive(conn, chunk, locked=True, log_changes=log_changes)


def drop_source(conn: sa.Connection, source: str) -> dict[str, Any] | None:
    was_main = conn.execute(
        sa.text("SELECT main FROM org_sources WHERE source = :source AND kind = 'import' AND removed_at IS NULL"),
        {"source": source},
    ).scalar()
    if was_main is None:
        return None
    removed = conn.execute(
        sa.text(
            "UPDATE directory_source_rows SET removed_at = now() WHERE source = :source AND removed_at IS NULL "
            "RETURNING email, person_id"
        ),
        {"source": source},
    ).all()
    people = {r[1] for r in removed}
    conn.execute(
        sa.text("UPDATE org_sources SET removed_at = now(), main = false, rank = NULL WHERE source = :source"),
        {"source": source},
    )
    _renumber_imports(conn, _ranked_imports(conn))
    if was_main:
        _rederive_everyone(conn, log_changes=False)
    else:
        recompute_departure(conn, people)
        derive(conn, people, locked=True)
    return {"removed_emails": sorted(r[0] for r in removed), "was_main": bool(was_main)}


def _due_for_derive(conn: sa.Connection, grace: int) -> set[str]:
    return {
        r[0]
        for r in conn.execute(
            sa.text(
                """SELECT p.id FROM directory_people p
                   WHERE p.status = 'departed' AND p.departed_at IS NOT NULL
                     AND ((p.departed_at + make_interval(days => :grace) <= now()
                           AND EXISTS (SELECT 1 FROM user_org_attributes a WHERE a.email = lower(p.primary_email)))
                       OR (p.departed_at + make_interval(days => :grace) > now()
                           AND NOT EXISTS (SELECT 1 FROM user_org_attributes a
                                           WHERE a.email = lower(p.primary_email))))"""
            ),
            {"grace": grace},
        ).all()
    }


def write_source_rows(
    conn: sa.Connection,
    *,
    source: str,
    generated_at: datetime | None,
    rows: list[dict[str, Any]],
    imported_by: str | None,
    replace: bool,
    removals: Iterable[str] = (),
) -> dict[str, Any]:
    conn.execute(
        sa.text(
            """UPDATE org_sources SET removed_at = NULL, kind = 'import', rank = NULL, version = 0, columns = NULL,
                 stale_after_hours = NULL, mass_removal_threshold = NULL, held_empty = '{}'::text[]
               WHERE source = :source AND removed_at IS NOT NULL"""
        ),
        {"source": source},
    )
    conn.execute(
        sa.text(
            f"""INSERT INTO org_sources
                 (source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count,
                  kind, rank, version)
               VALUES (:source, COALESCE(CAST(:generated_at AS timestamptz), now()), now(), :imported_by, 0, 0, 0, 'import',
                       COALESCE((SELECT max(rank) FROM org_sources WHERE kind IN ({_RANKED_KINDS_SQL})), 0) + 1, 1)
               ON CONFLICT (source) DO UPDATE SET
                 generated_at = COALESCE(CAST(:generated_at AS timestamptz), org_sources.generated_at),
                 imported_at = EXCLUDED.imported_at,
                 imported_by = EXCLUDED.imported_by,
                 rank = COALESCE(org_sources.rank, EXCLUDED.rank),
                 version = org_sources.version + 1"""
        ),
        {"source": source, "generated_at": generated_at, "imported_by": imported_by},
    )
    purged = purge_expired_removals(conn, source)
    held = {
        r[0]: r[1]
        for r in conn.execute(
            sa.text("SELECT email, person_id FROM directory_source_rows WHERE source = :source AND removed_at IS NULL"),
            {"source": source},
        ).all()
    }
    incoming_emails = sorted({r["email"] for r in rows})
    removal_emails = sorted({e for e in removals if e in held})
    people = _people_for_emails(conn, incoming_emails)
    kept_people = sorted({people[e] for e in incoming_emails})
    removal = "UPDATE directory_source_rows SET removed_at = now()"
    if replace:
        conn.execute(
            sa.text(
                f"{removal} WHERE source = :source AND removed_at IS NULL "
                "AND NOT (person_id = ANY(CAST(:people AS text[])))"
            ),
            {"source": source, "people": kept_people},
        )
    elif removal_emails:
        conn.execute(
            sa.text(
                f"{removal} WHERE source = :source AND removed_at IS NULL AND person_id = ANY(CAST(:people AS text[]))"
            ),
            {"source": source, "people": [held[e] for e in removal_emails]},
        )
    if rows:
        conn.execute(
            sa.text(
                """INSERT INTO directory_source_rows
                     (source, person_id, email, fields, present_fields, generated_at, imported_at)
                   VALUES (:source, :person_id, :email, CAST(:fields AS jsonb),
                           CAST(:present AS text[]), COALESCE(CAST(:generated_at AS timestamptz), now()), now())
                   ON CONFLICT (source, person_id) DO UPDATE SET
                     email = EXCLUDED.email,
                     fields = EXCLUDED.fields,
                     present_fields = EXCLUDED.present_fields,
                     generated_at = EXCLUDED.generated_at,
                     imported_at = EXCLUDED.imported_at,
                     removed_at = NULL"""
            ),
            [
                {
                    "source": source,
                    "person_id": people[r["email"]],
                    "email": r["email"],
                    "fields": json.dumps(
                        {
                            "unit": r.get("unit"),
                            "unit_path": r.get("unit_path") or None,
                            "manager_email": r.get("manager_email"),
                            "title": r.get("title"),
                            "name": r.get("name"),
                        }
                    ),
                    "present": sorted(set(r.get("present_fields", SYNC_FIELDS)) & set(SYNC_FIELDS)),
                    "generated_at": generated_at,
                }
                for r in sorted(rows, key=lambda r: r["email"])
            ],
        )
    if replace:
        affected = set(held.values()) | set(kept_people)
    else:
        affected = {held[e] for e in removal_emails} | set(kept_people)
    affected |= purged | apply_main_renames(conn, source)
    recompute_departure(conn, affected)
    derive(conn, affected, locked=True)
    _write_import_counts(conn, source)
    header = (
        conn.execute(sa.text(f"SELECT {_SOURCE_COLUMNS} FROM org_sources WHERE source = :source"), {"source": source})
        .mappings()
        .one()
    )
    incoming = set(incoming_emails)
    previous = set(held)
    gone = (previous - incoming) if replace else set(removal_emails)
    return {
        **dict(header),
        "removed_emails": sorted(gone),
        "added_count": len(incoming - previous),
        "kept_count": len(incoming & previous),
    }


class _LinkRefused(Exception):
    def __init__(self, outcome: str) -> None:
        super().__init__(outcome)
        self.outcome = outcome


class DirectoryPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def replace_source(
        self,
        *,
        source: str,
        generated_at: datetime,
        rows: list[dict[str, Any]],
        imported_by: str | None,
    ) -> dict[str, Any]:
        reserved = reserved_source_error(source)
        if reserved:
            raise ValueError(reserved)
        with self._engine.begin() as conn:
            _lock_all(conn)
            return write_source_rows(
                conn, source=source, generated_at=generated_at, rows=rows, imported_by=imported_by, replace=True
            )

    def source_emails(self, source: str) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT email FROM directory_source_rows WHERE source = :source AND removed_at IS NULL "
                    "ORDER BY email"
                ),
                {"source": source},
            ).all()
        return [r[0] for r in rows]

    def remove_source(self, source: str) -> dict[str, Any] | None:
        reserved = reserved_source_error(source)
        if reserved:
            raise ValueError(reserved)
        with self._engine.begin() as conn:
            _lock_all(conn)
            dropped = drop_source(conn, source)
        return None if dropped is None else {"source": source, **dropped}

    def main_source(self) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.text("SELECT source, kind FROM org_sources WHERE main AND removed_at IS NULL")
            ).first()
        return {"source": found[0], "kind": found[1]} if found else None

    def main_source_plan(self, target: str | None) -> dict[str, Any]:
        with self._engine.connect() as conn:
            conn.execution_options(isolation_level="REPEATABLE READ")
            with conn.begin():
                return plan_main_source(conn, target)

    def set_main_source(self, target: str | None, *, plan_id: str) -> dict[str, Any]:
        with self._engine.begin() as conn:
            _lock_all(conn)
            plan = plan_main_source(conn, target)
            if plan["plan_id"] != plan_id:
                raise MainSourceError(
                    "main_source_plan_stale",
                    "The directory changed since the preview; preview the main source again.",
                    409,
                )
            previous = plan["current"]
            if target != previous:
                conn.execute(sa.text("UPDATE org_sources SET main = false WHERE main"))
                if target is not None:
                    conn.execute(sa.text("UPDATE org_sources SET main = true WHERE source = :t"), {"t": target})
                    _renumber_imports(conn, [target, *(s for s in _ranked_imports(conn) if s != target)])
                _rederive_everyone(conn, log_changes=False)
        return {
            "source": target,
            "previous": previous,
            **{
                name: plan[name]["count"]
                for name in ("leaving", "edited_leaving", "returning", "departures", "primary_emails")
            },
        }

    def list_sources(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_SOURCE_COLUMNS} FROM org_sources WHERE removed_at IS NULL "
                        f"ORDER BY {_SOURCE_ORDER_SQL}"
                    )
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def sources_with_counts(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            conn.execution_options(isolation_level="REPEATABLE READ")
            with conn.begin():
                sources = (
                    conn.execute(
                        sa.text(
                            f"SELECT {_SOURCE_COLUMNS} FROM org_sources WHERE removed_at IS NULL "
                            f"ORDER BY {_SOURCE_ORDER_SQL}"
                        )
                    )
                    .mappings()
                    .all()
                )
                counted = {
                    r[0]: (r[1], r[2])
                    for r in conn.execute(
                        sa.text(
                            f"""SELECT source, count(*), count(*) FILTER (WHERE {_ACCOUNT_MATCH.format(email="held.email")})
                                FROM (
                                  SELECT source, email FROM directory_source_rows WHERE removed_at IS NULL
                                  UNION ALL
                                  SELECT 'admin', lower(p.primary_email) FROM directory_people p
                                  WHERE EXISTS (SELECT 1 FROM directory_admin_edits e
                                                WHERE e.person_id = p.id AND e.{HOLDING_EDIT_SQL})
                                  UNION ALL
                                  SELECT a.source, a.email FROM user_org_attributes a WHERE a.source LIKE 'sync:%'
                                ) held GROUP BY source"""
                        )
                    ).all()
                }
        current = []
        for row in sources:
            total, matched = counted.get(row["source"], (0, 0))
            current.append(
                {**dict(row), "row_count": total, "matched_count": matched, "unmatched_count": total - matched}
            )
        return current

    def has_any_source(self) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(sa.text("SELECT 1 FROM org_sources WHERE removed_at IS NULL LIMIT 1")).first() is not None
            )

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

    def resolve_person(self, ref: str) -> dict[str, Any] | None:
        value = (ref or "").strip()
        with self._engine.connect() as conn:
            if "@" in value:
                found = (
                    conn.execute(
                        sa.text(
                            f"SELECT {_PERSON_COLUMNS} FROM directory_identities i "
                            "JOIN directory_people p ON p.id = i.person_id "
                            "WHERE i.kind IN ('email', 'alias') AND lower(i.value) = :value "
                            "ORDER BY (i.kind = 'email') DESC LIMIT 1"
                        ),
                        {"value": normalize_email(value)},
                    )
                    .mappings()
                    .first()
                )
            else:
                found = (
                    conn.execute(
                        sa.text(f"SELECT {_PERSON_COLUMNS} FROM directory_people p WHERE p.id = :value"),
                        {"value": value},
                    )
                    .mappings()
                    .first()
                )
        return dict(found) if found is not None else None

    def ensure_person(self, email: str) -> str:
        email = normalize_email(email)
        with self._engine.begin() as conn:
            _lock_emails(conn, [email])
            return _person_for_email(conn, email)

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
        report_id: str | None = None,
    ) -> dict[str, Any]:
        return self._upsert_admin(
            conn, email, values_from, imported_by=imported_by, corrected=corrected, report_id=report_id
        )

    def _upsert_admin(
        self,
        conn: sa.Connection,
        email: str,
        values_from: Callable[[dict[str, Any] | None], dict[str, Any]],
        *,
        imported_by: str | None,
        corrected: str | None,
        report_id: str | None = None,
    ) -> dict[str, Any]:
        _lock_emails(conn, [email])
        person_id = _person_for_email(conn, email)
        held = _derived_row(conn, email)
        wanted = values_from(held)
        edits = {
            name: edit_value_of(name, wanted)
            for name in SYNC_FIELDS
            if name == corrected or _field_value(held or {}, name) != _field_value(wanted, name)
        }
        self._apply_edits(conn, person_id, edits, set_by=imported_by, reason=None, report_id=report_id)
        row = _derived_row(conn, email)
        if row is not None:
            return row
        return {**wanted, "email": email, "source": ADMIN_SOURCE, "filled_from": {n: ADMIN_SOURCE for n in edits}}

    def _apply_edits(
        self,
        conn: sa.Connection,
        person_id: str,
        edits: dict[str, Any],
        *,
        set_by: str | None,
        reason: str | None,
        report_id: str | None,
    ) -> None:
        ensure_admin_source(conn, set_by)
        had = _has_visible_edit(conn, person_id)
        _write_edits(conn, person_id, edits, set_by=set_by, reason=reason, report_id=report_id)
        derive(conn, [person_id], locked=True)
        _write_admin_header(conn, set_by, person_id, had=had)

    def set_admin_edits(
        self,
        person_id: str,
        values: dict[str, Any],
        *,
        set_by: str | None,
        reason: str | None = None,
        report_id: str | None = None,
        conn: sa.Connection | None = None,
    ) -> dict[str, Any] | None:
        unknown = sorted(set(values) - set(EDIT_FIELDS))
        if unknown:
            raise ValueError(f"not an editable directory field: {', '.join(unknown)}")

        def run(c: sa.Connection) -> dict[str, Any] | None:
            email = _person_email(c, person_id)
            _lock_emails(c, [email])
            self._apply_edits(c, person_id, values, set_by=set_by, reason=reason, report_id=report_id)
            return _derived_row(c, email)

        if conn is not None:
            return run(conn)
        with self._engine.begin() as own:
            return run(own)

    def release_admin_edit(self, person_id: str, field: str) -> bool:
        if field not in RELEASABLE_FIELDS:
            raise ValueError(f"not a releasable directory field: {field}")
        with self._engine.begin() as conn:
            email = _person_email(conn, person_id)
            if field in (HELD_FIELD, IGNORED_FIELD):
                _lock_all(conn)
            else:
                _lock_emails(conn, [email])
            had = _has_visible_edit(conn, person_id)
            released = (
                conn.execute(
                    sa.text("DELETE FROM directory_admin_edits WHERE person_id = :person AND field = :field"),
                    {"person": person_id, "field": field},
                ).rowcount
                > 0
            )
            if released:
                if field == HELD_FIELD:
                    recompute_departure(conn, {person_id})
                derive(conn, [person_id], locked=True)
                _write_admin_header(conn, None, person_id, had=had)
        return released

    def _write_review_edit(
        self, conn: sa.Connection, person_id: str, field: str, value: dict[str, Any], *, set_by: str | None
    ) -> None:
        ensure_admin_source(conn, set_by)
        had = _has_visible_edit(conn, person_id)
        conn.execute(
            sa.text(
                """INSERT INTO directory_admin_edits (person_id, field, value, set_by, set_at)
                   VALUES (:person, :field, CAST(:value AS jsonb), :set_by, now())
                   ON CONFLICT (person_id, field) DO UPDATE SET
                     value = EXCLUDED.value, set_by = EXCLUDED.set_by, set_at = EXCLUDED.set_at"""
            ),
            {"person": person_id, "field": field, "value": json.dumps(value), "set_by": set_by},
        )
        recompute_departure(conn, {person_id})
        derive(conn, [person_id], locked=True)
        _write_admin_header(conn, set_by, person_id, had=had)

    def include_person(self, person_id: str, *, set_by: str | None) -> str:
        with self._engine.begin() as conn:
            _lock_all(conn)
            held = conn.execute(
                sa.text("SELECT 1 FROM directory_admin_edits WHERE person_id = :person AND field = :field"),
                {"person": person_id, "field": HELD_FIELD},
            ).first()
            if held is not None:
                return "already_included"
            if not _review.is_only_in_provider(conn, person_id, with_ignored=True):
                return "not_only_in_provider"
            conn.execute(
                sa.text("DELETE FROM directory_admin_edits WHERE person_id = :person AND field = :field"),
                {"person": person_id, "field": IGNORED_FIELD},
            )
            self._write_review_edit(conn, person_id, HELD_FIELD, {"left_at": None}, set_by=set_by)
        return "included"

    def ignore_person(self, person_id: str, *, set_by: str | None) -> bool:
        with self._engine.begin() as conn:
            _lock_all(conn)
            if not _review.is_only_in_provider(conn, person_id):
                return False
            fingerprint = _review.fingerprint_of(conn, person_id)
            self._write_review_edit(conn, person_id, IGNORED_FIELD, {"fingerprint": fingerprint}, set_by=set_by)
        return True

    def mark_left(self, person_id: str, *, left: bool, set_by: str | None) -> str:
        with self._engine.begin() as conn:
            _lock_all(conn)
            held = conn.execute(
                sa.text("SELECT 1 FROM directory_admin_edits WHERE person_id = :person AND field = :field"),
                {"person": person_id, "field": HELD_FIELD},
            ).first()
            if held is None:
                return "not_admin_held"
            decider = deciding_holder(load_holdings(conn, [person_id]).get(person_id, []))
            if decider is None or decider.kind != ADMIN_HOLD:
                return "held_by_main_source"
            stamp = datetime.now(UTC).isoformat() if left else None
            self._write_review_edit(conn, person_id, HELD_FIELD, {"left_at": stamp}, set_by=set_by)
        return "marked"

    def only_in_provider(self, limit: int, after: tuple[str, str] | None = None) -> tuple[list[dict[str, Any]], bool]:
        with self._engine.connect() as conn:
            conn.execution_options(isolation_level="REPEATABLE READ")
            with conn.begin():
                return _review.only_in_provider(conn, limit, after)

    def provider_notices(self, limit: int, after: tuple[str, str] | None = None) -> tuple[list[dict[str, Any]], bool]:
        with self._engine.connect() as conn:
            conn.execution_options(isolation_level="REPEATABLE READ")
            with conn.begin():
                return _review.provider_notices(conn, limit, after)

    def derived_for_person(self, person_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _derived_row(conn, _person_email(conn, person_id))

    def admin_edits(self, person_ids: Iterable[str] | None = None) -> list[dict[str, Any]]:
        scoped = "WHERE e.person_id = ANY(:ids)" if person_ids is not None else ""
        params = {"ids": sorted(set(person_ids))} if person_ids is not None else {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT e.person_id, lower(p.primary_email) AS email, e.field, e.value, e.set_by, e.set_at, "
                        "e.reason, e.report_id FROM directory_admin_edits e "
                        f"JOIN directory_people p ON p.id = e.person_id {scoped} ORDER BY lower(p.primary_email), e.field"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def differences(self, limit: int, after: tuple[str, str] | None = None) -> tuple[list[dict[str, Any]], bool]:
        found: list[dict[str, Any]] = []
        with self._engine.connect() as conn:
            while len(found) <= limit:
                batch = (
                    conn.execute(
                        sa.text(
                            "SELECT e.person_id, lower(p.primary_email) AS email, e.field, e.value "
                            "FROM directory_admin_edits e JOIN directory_people p ON p.id = e.person_id "
                            "WHERE e.field IN ('unit', 'manager_email', 'title', 'name') "
                            "AND (CAST(:email AS text) IS NULL OR (lower(p.primary_email), e.field) > (:email, :field)) "
                            "ORDER BY lower(p.primary_email), e.field LIMIT :batch"
                        ),
                        {
                            "email": after[0] if after else None,
                            "field": after[1] if after else None,
                            "batch": _EDIT_BATCH,
                        },
                    )
                    .mappings()
                    .all()
                )
                if not batch:
                    break
                views = source_values(conn, {b["person_id"] for b in batch})
                for edit in batch:
                    name = edit["field"]
                    admin_value = _display(name, edit["value"])
                    view, origins = views.get(edit["person_id"], (None, {}))
                    source_value = _display_row(name, view) if view else None
                    if admin_value == source_value:
                        continue
                    origin = origins.get(name) if view is not None else None
                    found.append(
                        {
                            "person_id": edit["person_id"],
                            "email": edit["email"],
                            "field": name,
                            "admin_value": admin_value,
                            "source_value": source_value,
                            "source": origin,
                        }
                    )
                after = (batch[-1]["email"], batch[-1]["field"])
                if len(batch) < _EDIT_BATCH:
                    break
        return found[:limit], len(found) > limit

    def set_source_settings(self, source: str, values: dict[str, Any]) -> bool:
        allowed = {"columns", "stale_after_hours", "mass_removal_threshold"}
        chosen = {k: v for k, v in values.items() if k in allowed}
        with self._engine.begin() as conn:
            _lock_all(conn)
            exists = conn.execute(
                sa.text("SELECT 1 FROM org_sources WHERE source = :source AND kind = 'import' AND removed_at IS NULL"),
                {"source": source},
            ).first()
            if exists is None:
                return False
            assignments = []
            params: dict[str, Any] = {"source": source}
            for name, value in chosen.items():
                if name == "columns":
                    assignments.append("columns = CAST(:columns AS jsonb)")
                    params["columns"] = json.dumps(value) if value is not None else None
                else:
                    assignments.append(f"{name} = :{name}")
                    params[name] = value
            if assignments:
                assignments.append("version = version + 1")
                conn.execute(sa.text(f"UPDATE org_sources SET {', '.join(assignments)} WHERE source = :source"), params)
        return True

    def set_source_rank(self, source: str, rank: int) -> bool:
        with self._engine.begin() as conn:
            _lock_all(conn)
            if source in SYNC_SOURCES:
                _ensure_sync_source(conn, source)
                providers = _ranked_providers(conn)
                providers.remove(source)
                providers.insert(min(max(rank, 1), len(providers) + 1) - 1, source)
                _renumber_providers(conn, providers)
                shared = [
                    r[0]
                    for r in conn.execute(
                        sa.text(
                            "SELECT person_id FROM directory_sync_rows GROUP BY person_id "
                            "HAVING count(DISTINCT source) > 1"
                        )
                    ).all()
                ]
                derive(conn, shared, locked=True)
                return True
            ordered = _ranked_imports(conn)
            if source not in ordered:
                return False
            if source == current_main(conn):
                raise MainSourceError(
                    "directory_source_main_pinned",
                    f"{source!r} is the main source; it stays first in the source order.",
                    409,
                )
            ordered.remove(source)
            ordered.insert(min(max(rank, 1), len(ordered) + 1) - 1, source)
            _renumber_imports(conn, ordered)
            held_twice = {
                r[0]
                for r in conn.execute(
                    sa.text("SELECT person_id FROM directory_source_rows GROUP BY person_id HAVING count(*) > 1")
                ).all()
            }
            recompute_departure(conn, held_twice)
            derive(conn, held_twice, locked=True)
        return True

    def set_source_held_empty(self, source: str, fields: Sequence[str]) -> bool:
        unknown = sorted(set(fields) - set(SYNC_FIELDS))
        if unknown:
            raise ValueError(f"cannot hold {unknown} even when empty; allowed: {list(SYNC_FIELDS)}")
        held = [name for name in SYNC_FIELDS if name in set(fields)]
        with self._engine.begin() as conn:
            _lock_all(conn)
            if source in SYNC_SOURCES:
                _ensure_sync_source(conn, source)
            if (
                conn.execute(
                    sa.text("SELECT 1 FROM org_sources WHERE source = :source AND removed_at IS NULL"),
                    {"source": source},
                ).first()
                is None
            ):
                return False
            conn.execute(
                sa.text("UPDATE org_sources SET held_empty = :held WHERE source = :source"),
                {"held": held, "source": source},
            )
            people = [
                r[0]
                for r in conn.execute(
                    sa.text(
                        "SELECT person_id FROM directory_source_rows WHERE source = :source "
                        "UNION SELECT person_id FROM directory_sync_rows WHERE source = :source"
                    ),
                    {"source": source},
                ).all()
            ]
            derive(conn, people, locked=True)
        return True

    def apply_listed(self, source: str, users: Sequence[ListedUser], *, batch_size: int = 200) -> dict[str, Any]:
        if source not in SYNC_SOURCES:
            raise ValueError(f"{source!r} is not a directory sync source")
        tally: dict[str, Any] = {
            "read": 0,
            "created": 0,
            "updated": 0,
            "unmatched": 0,
            "renamed": 0,
            "departed": [],
            "returned": [],
            "seen": set(),
        }
        for start in range(0, max(len(users), 1), batch_size):
            chunk = users[start : start + batch_size]
            with self._engine.begin() as conn:
                _lock_all(conn)
                _ensure_sync_source(conn, source)
                touched: set[str] = set()
                for listed in chunk:
                    applied: Applied = apply_user(conn, source, listed)
                    tally["read"] += 1
                    tally["seen"].add(listed.external_id)
                    touched |= applied.touched
                    tally["created"] += int(applied.created)
                    tally["unmatched"] += int(applied.outcome == "unmatched")
                    tally["renamed"] += int(applied.renamed_from is not None)
                flips = recompute_departure(conn, touched)
                tally["departed"] += [p for p, status in flips.items() if status == "departed"]
                tally["returned"] += [p for p, status in flips.items() if status == "active"]
                changed = derive(conn, touched, locked=True)
                tally["updated"] += len(changed)
        return tally

    def write_person(self, source: str, listed: ListedUser, *, read_at: datetime | None = None) -> dict[str, Any]:
        if source not in SYNC_SOURCES:
            raise ValueError(f"{source!r} is not a directory sync source")
        result: dict[str, Any] = {"updated": 0, "unmatched": 0, "departed": [], "superseded": False}
        with self._engine.begin() as conn:
            _lock_all(conn)
            if read_at is not None:
                newer = conn.execute(
                    sa.text(
                        "SELECT 1 FROM directory_sync_rows WHERE source = :s AND external_id = :e "
                        "AND reported_at > :t LIMIT 1"
                    ),
                    {"s": source, "e": listed.external_id, "t": read_at},
                ).first()
                if newer is not None:
                    result["superseded"] = True
                    return result
            _ensure_sync_source(conn, source)
            applied = apply_user(conn, source, listed)
            result["unmatched"] = int(applied.outcome == "unmatched")
            flips = recompute_departure(conn, applied.touched)
            result["departed"] = [p for p, status in flips.items() if status == "departed"]
            result["updated"] = len(derive(conn, applied.touched, locked=True))
        return result

    def finish_sweep(
        self, source: str, *, cursor: str | None, seen: set[str] | None, header: bool = True
    ) -> dict[str, Any]:
        if source not in SYNC_SOURCES:
            raise ValueError(f"{source!r} is not a directory sync source")
        provider = source[len(SYNC_PREFIX) :]
        grace = departure_grace_days()
        result: dict[str, Any] = {"gone": 0, "departed": [], "returned": [], "expired": 0, "managers": 0}
        with self._engine.begin() as conn:
            _lock_all(conn)
            _ensure_sync_source(conn, source)
            purged = purge_expired_removals(conn)
            touched: set[str] = set()
            if seen is not None:
                gone = conn.execute(
                    sa.text(
                        """UPDATE directory_sync_rows SET account_status = 'deleted',
                                  stale_since = COALESCE(stale_since, now())
                           WHERE source = :s AND external_id IS NOT NULL AND account_status <> 'deleted'
                             AND NOT (external_id = ANY(:seen)) RETURNING person_id"""
                    ),
                    {"s": source, "seen": sorted(seen)},
                ).all()
                result["gone"] = len(gone)
                touched.update(r[0] for r in gone if r[0])
            by_id = conn.execute(
                sa.text(
                    """UPDATE directory_sync_rows r SET manager_email = lower(p.primary_email)
                       FROM directory_identities i JOIN directory_people p ON p.id = i.person_id
                       WHERE r.source = :s AND r.manager_external_id IS NOT NULL
                         AND i.kind = :provider AND lower(i.value) = lower(r.manager_external_id)
                         AND r.manager_email IS DISTINCT FROM lower(p.primary_email)
                       RETURNING r.person_id"""
                ),
                {"s": source, "provider": provider},
            ).all()
            by_alias = conn.execute(
                sa.text(
                    """UPDATE directory_sync_rows r SET manager_email = lower(p.primary_email)
                       FROM directory_identities i JOIN directory_people p ON p.id = i.person_id
                       WHERE r.source = :s AND r.manager_external_id IS NULL AND r.manager_email IS NOT NULL
                         AND i.kind = 'alias' AND lower(i.value) = lower(r.manager_email)
                         AND lower(p.primary_email) <> lower(r.manager_email)
                         AND NOT EXISTS (SELECT 1 FROM directory_identities e
                                         WHERE e.kind = 'email' AND lower(e.value) = lower(r.manager_email))
                       RETURNING r.person_id"""
                ),
                {"s": source},
            ).all()
            fixed = {r[0] for r in (*by_id, *by_alias) if r[0]}
            result["managers"] = len(fixed)
            touched |= fixed
            flips = recompute_departure(conn, touched | purged)
            result["departed"] = [p for p, status in flips.items() if status == "departed"]
            result["returned"] = [p for p, status in flips.items() if status == "active"]
            due = _due_for_derive(conn, grace)
            result["expired"] = len(due - touched)
            derive(conn, touched | due | purged, locked=True)
            if header:
                _write_sync_header(conn, source, succeeded=True)
                conn.execute(
                    sa.text(
                        """UPDATE org_sources SET last_sweep_at = now(),
                                  sync_cursor = COALESCE(:cursor, sync_cursor)
                           WHERE source = :s"""
                    ),
                    {"s": source, "cursor": cursor},
                )
        return result

    @contextmanager
    def sweep_lock(self, source: str) -> Iterator[bool]:
        key = f"directory_sweep:{source}"
        with self._engine.connect() as conn:
            got = bool(conn.execute(sa.text("SELECT pg_try_advisory_lock(hashtext(:k))"), {"k": key}).scalar())
            conn.commit()
            try:
                yield got
            finally:
                if got:
                    conn.execute(sa.text("SELECT pg_advisory_unlock(hashtext(:k))"), {"k": key})
                    conn.commit()

    def sync_external_id(self, source: str, email: str) -> str | None:
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.text(
                    "SELECT external_id FROM directory_sync_rows WHERE source = :s AND lower(email) = :email "
                    "AND external_id IS NOT NULL ORDER BY account_status = 'deleted', external_id LIMIT 1"
                ),
                {"s": source, "email": normalize_email(email)},
            ).first()
        return found[0] if found else None

    def expire_departures(self) -> int:
        with self._engine.begin() as conn:
            _lock_all(conn)
            purged = purge_expired_removals(conn)
            due = set(_due_for_derive(conn, departure_grace_days())) | purged
            if due:
                recompute_departure(conn, purged)
                derive(conn, due, locked=True)
        return len(due)

    def mark_account_gone(self, source: str, email: str) -> bool:
        email = normalize_email(email)
        if source not in SYNC_SOURCES:
            raise ValueError(f"{source!r} is not a directory sync source")
        with self._engine.begin() as conn:
            _lock_all(conn)
            marked = conn.execute(
                sa.text(
                    """UPDATE directory_sync_rows SET account_status = 'deleted',
                              stale_since = COALESCE(stale_since, now())
                       WHERE source = :s AND lower(email) = :email AND account_status <> 'deleted'
                       RETURNING person_id"""
                ),
                {"s": source, "email": email},
            ).all()
            people = {r[0] for r in marked if r[0]}
            recompute_departure(conn, people)
            derive(conn, people, locked=True)
        return bool(marked)

    def unmatched(self, limit: int, after: tuple[str, str] | None = None) -> tuple[list[dict[str, Any]], bool]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """SELECT u.id, u.source, u.external_id, u.email, u.name, u.reason, u.candidates, u.profile,
                                  u.first_seen_at, u.last_seen_at, o.kind
                           FROM directory_unmatched u JOIN org_sources o ON o.source = u.source
                           WHERE u.person_id IS NULL
                             AND (CAST(:email AS text) IS NULL OR (lower(u.email), u.id) > (:email, :id))
                           ORDER BY lower(u.email), u.id LIMIT :limit"""
                    ),
                    {"email": after[0] if after else None, "id": after[1] if after else None, "limit": limit + 1},
                )
                .mappings()
                .all()
            )
            found = [dict(r) for r in rows[:limit]]
            user_ids: dict[str, str | None] = {}
            wanted = sorted({c["person_id"] for item in found for c in _json_list(item["candidates"])})
            if wanted:
                user_ids = {
                    r[0]: r[1]
                    for r in conn.execute(
                        sa.text("SELECT id, user_id FROM directory_people WHERE id = ANY(:ids)"), {"ids": wanted}
                    ).all()
                }
        items = []
        for item in found:
            profile = item["profile"] if isinstance(item["profile"], dict) else json.loads(item["profile"] or "{}")
            items.append(
                {
                    "id": item["id"],
                    "provider": provider_for(item["kind"], item["source"]),
                    "kind": item["kind"],
                    "source": item["source"],
                    "external_id": item["external_id"],
                    "email": item["email"],
                    "name": item["name"],
                    "reason": item["reason"],
                    "title": profile.get("title"),
                    "unit_path": profile.get("unit_path"),
                    "manager_email": profile.get("manager_email"),
                    "aliases": profile.get("aliases") or [],
                    "account_status": profile.get("account_status") or "active",
                    "candidates": [
                        {**c, "user_id": user_ids.get(c["person_id"])} for c in _json_list(item["candidates"])
                    ],
                    "first_seen_at": item["first_seen_at"],
                    "last_seen_at": item["last_seen_at"],
                }
            )
        return items, len(rows) > limit

    def link_account(self, person_id: str, user_id: str) -> str:
        with self._engine.begin() as conn:
            _lock_all(conn)
            return self._link_account(conn, person_id, user_id)

    def link(self, person_id: str, user_id: str | None, unmatched_id: str | None) -> str:
        try:
            with self._engine.begin() as conn:
                _lock_all(conn)
                for outcome in (
                    self._link_account(conn, person_id, user_id) if user_id is not None else "linked",
                    self._link_unmatched(conn, person_id, unmatched_id) if unmatched_id else "linked",
                ):
                    if outcome != "linked":
                        raise _LinkRefused(outcome)
        except _LinkRefused as refused:
            return refused.outcome
        return "linked"

    def _link_account(self, conn: sa.Connection, person_id: str, user_id: str) -> str:
        account = conn.execute(sa.text("SELECT lower(email) FROM users WHERE id = :id"), {"id": user_id}).first()
        if account is None:
            return "user_not_found"
        taken = conn.execute(
            sa.text("SELECT 1 FROM directory_people WHERE user_id = :u AND id <> :p LIMIT 1"),
            {"u": user_id, "p": person_id},
        ).first()
        if taken:
            return "user_already_linked"
        previous = conn.execute(
            sa.text("SELECT user_id FROM directory_people WHERE id = :p"), {"p": person_id}
        ).scalar()
        conn.execute(sa.text("UPDATE directory_people SET user_id = :u WHERE id = :p"), {"u": user_id, "p": person_id})
        if previous and previous != user_id:
            from src.directory.unit_groups import drop_account

            drop_account(conn, previous, person_id)
        email = account[0]
        if email and email not in email_holders(conn, [email]):
            add_identity(conn, person_id, "alias", email, "account")
        derive(conn, {person_id} | people_referring_to(conn, email or ""), locked=True)
        return "linked"

    def unlink_account(self, person_id: str) -> bool:
        with self._engine.begin() as conn:
            _lock_all(conn)
            row = conn.execute(
                sa.text(
                    "UPDATE directory_people p SET user_id = NULL FROM directory_people o "
                    "WHERE p.id = :p AND o.id = p.id AND p.user_id IS NOT NULL RETURNING o.user_id"
                ),
                {"p": person_id},
            ).first()
            if row is None:
                return False
            from src.directory.unit_groups import drop_account

            drop_account(conn, row[0], person_id)
            return True

    def link_unmatched(self, person_id: str, unmatched_id: str) -> str:
        with self._engine.begin() as conn:
            _lock_all(conn)
            return self._link_unmatched(conn, person_id, unmatched_id)

    def _link_unmatched(self, conn: sa.Connection, person_id: str, unmatched_id: str) -> str:
        held = (
            conn.execute(
                sa.text(
                    "SELECT u.id, u.source, u.external_id, u.profile, o.kind FROM directory_unmatched u "
                    "JOIN org_sources o ON o.source = u.source "
                    "WHERE u.id = :id AND u.person_id IS NULL FOR UPDATE OF u"
                ),
                {"id": unmatched_id},
            )
            .mappings()
            .first()
        )
        if held is None:
            return "unmatched_not_found"
        profile = held["profile"] if isinstance(held["profile"], dict) else json.loads(held["profile"])
        if held["kind"] in IDENTITY_KIND:
            return self._link_hr(conn, person_id, dict(held), profile)
        provider = provider_of(held["source"])
        bound = conn.execute(
            sa.text("SELECT person_id FROM directory_identities WHERE kind = :k AND lower(value) = lower(:v)"),
            {"k": provider, "v": held["external_id"]},
        ).first()
        if bound and bound[0] != person_id:
            return "identity_taken"
        add_identity(conn, person_id, provider, held["external_id"], held["source"])
        conn.execute(
            sa.text("UPDATE directory_unmatched SET person_id = :p WHERE id = :id"),
            {"p": person_id, "id": unmatched_id},
        )
        applied = apply_user(conn, held["source"], listed_from_profile(held["external_id"], profile), linked=True)
        touched = applied.touched | {person_id}
        recompute_departure(conn, touched)
        derive(conn, touched, locked=True)
        return "linked"

    @staticmethod
    def _link_hr(conn: sa.Connection, person_id: str, held: dict[str, Any], profile: dict[str, Any]) -> str:
        source, external_id = held["source"], held["external_id"]
        identity = IDENTITY_KIND[held["kind"]]
        bound = _holder(conn, identity, external_id, source)
        if bound and bound != person_id:
            return "identity_taken"
        if has_other_identity(conn, person_id, identity, external_id, source):
            return "person_has_record"
        scim = profile.get("scim")
        if held["kind"] == "scim" and isinstance(scim, dict):
            clash = conn.execute(
                sa.text(
                    "SELECT 1 FROM directory_scim_resources WHERE source = :s AND lower(user_name) = lower(:u) "
                    "AND scim_id <> CAST(:i AS uuid)"
                ),
                {"s": source, "u": scim["user_name"], "i": external_id},
            ).first()
            if clash:
                return "user_name_taken"
        add_identity(conn, person_id, identity, external_id, source)
        conn.execute(
            sa.text("UPDATE directory_unmatched SET person_id = :p WHERE id = :id"), {"p": person_id, "id": held["id"]}
        )
        row = hr_row_from_profile(external_id, profile)
        manager = resolve_manager(conn, source, row, {})
        applied = pair_person(conn, source, held["kind"], row, _merged(row, manager), linked=True)
        if applied.outcome != "applied" or applied.person_id != person_id:
            raise ValueError("A record that is linked pairs with the person it is linked to.")
        write_source_row(conn, source, person_id, row, manager)
        if held["kind"] == "scim" and isinstance(scim, dict):
            fields = {
                "external_id": scim.get("external_id"),
                "user_name": scim["user_name"],
                "active": bool(scim.get("active", True)),
                "raw": scim["raw"],
            }
            current = conn.execute(
                sa.text("SELECT 1 FROM directory_scim_resources WHERE source = :s AND scim_id = CAST(:i AS uuid)"),
                {"s": source, "i": external_id},
            ).first()
            if current:
                update_in(conn, source, external_id, person_id, **fields)
            else:
                insert_in(conn, source, external_id, person_id, **fields)
        touched = applied.touched | {person_id}
        recompute_departure(conn, touched)
        derive(conn, touched, locked=True)
        return "linked"

    def unlink_unmatched(self, person_id: str, unmatched_id: str) -> bool:
        with self._engine.begin() as conn:
            _lock_all(conn)
            held = (
                conn.execute(
                    sa.text(
                        "SELECT u.source, u.external_id, o.kind FROM directory_unmatched u "
                        "JOIN org_sources o ON o.source = u.source "
                        "WHERE u.id = :id AND u.person_id = :p FOR UPDATE OF u"
                    ),
                    {"id": unmatched_id, "p": person_id},
                )
                .mappings()
                .first()
            )
            if held is None:
                return False
            if held["kind"] in IDENTITY_KIND:
                identity = IDENTITY_KIND[held["kind"]]
                conn.execute(
                    sa.text(
                        "DELETE FROM directory_identities WHERE person_id = :p AND kind = :k AND source = :s "
                        "AND lower(value) = lower(:v)"
                    ),
                    {"p": person_id, "k": identity, "s": held["source"], "v": held["external_id"]},
                )
                conn.execute(
                    sa.text(
                        "DELETE FROM directory_source_rows WHERE source = :s AND person_id = :p "
                        "AND (external_ids ->> 'key') = :e"
                    ),
                    {"s": held["source"], "e": held["external_id"], "p": person_id},
                )
                if held["kind"] == "scim":
                    conn.execute(
                        sa.text(
                            "DELETE FROM directory_scim_resources WHERE source = :s AND scim_id::text = lower(:e) "
                            "AND person_id = :p"
                        ),
                        {"s": held["source"], "e": held["external_id"], "p": person_id},
                    )
            else:
                conn.execute(
                    sa.text(
                        "DELETE FROM directory_identities WHERE person_id = :p AND kind = :k AND lower(value) = lower(:v)"
                    ),
                    {"p": person_id, "k": provider_of(held["source"]), "v": held["external_id"]},
                )
                conn.execute(
                    sa.text(
                        "DELETE FROM directory_sync_rows WHERE source = :s AND external_id = :e AND person_id = :p"
                    ),
                    {"s": held["source"], "e": held["external_id"], "p": person_id},
                )
            conn.execute(
                sa.text("UPDATE directory_unmatched SET person_id = NULL WHERE id = :id"), {"id": unmatched_id}
            )
            remaining = (
                []
                if held["kind"] in IDENTITY_KIND
                else conn.execute(
                    sa.text(
                        "SELECT u.source, u.external_id, u.profile FROM directory_unmatched u "
                        "WHERE u.person_id = :p AND u.source = :s AND NOT EXISTS "
                        "(SELECT 1 FROM directory_sync_rows r WHERE r.source = u.source AND r.person_id = :p) "
                        "ORDER BY u.id"
                    ),
                    {"p": person_id, "s": held["source"]},
                )
                .mappings()
                .all()
            )
            for other in remaining:
                profile = other["profile"] if isinstance(other["profile"], dict) else json.loads(other["profile"])
                apply_user(conn, other["source"], listed_from_profile(other["external_id"], profile), linked=True)
            recompute_departure(conn, {person_id})
            derive(conn, {person_id}, locked=True)
        return True

    def linked_unmatched(self, person_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, source, external_id, email FROM directory_unmatched WHERE person_id = :p ORDER BY id"
                    ),
                    {"p": person_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def aliases(self, person_id: str) -> list[str]:
        with self._engine.connect() as conn:
            return [
                r[0]
                for r in conn.execute(
                    sa.text(
                        "SELECT lower(value) FROM directory_identities WHERE person_id = :p AND kind = 'alias' "
                        "ORDER BY lower(value)"
                    ),
                    {"p": person_id},
                ).all()
            ]

    def add_alias(self, person_id: str, email: str, *, source: str | None = "admin") -> str:
        address = normalize_email(email)
        with self._engine.begin() as conn:
            _lock_all(conn)
            holders = email_holders(conn, [address]).get(address, set())
            if holders - {person_id}:
                return "alias_taken"
            if person_id in holders:
                return "exists"
            add_identity(conn, person_id, "alias", address, source)
            derive(conn, {person_id} | people_referring_to(conn, address), locked=True)
        return "added"

    def remove_alias(self, person_id: str, email: str) -> bool:
        address = normalize_email(email)
        with self._engine.begin() as conn:
            _lock_all(conn)
            removed = (
                conn.execute(
                    sa.text(
                        "DELETE FROM directory_identities WHERE person_id = :p AND kind = 'alias' AND lower(value) = :v"
                    ),
                    {"p": person_id, "v": address},
                ).rowcount
                > 0
            )
            if removed:
                derive(conn, {person_id} | people_referring_to(conn, address), locked=True)
        return removed

    def shown_people_revision(self) -> str:
        with self._engine.connect() as conn:
            return str(
                conn.execute(
                    sa.text(
                        """SELECT md5(coalesce(string_agg(email, ',' ORDER BY email), ''))
                             FROM (SELECT email FROM user_org_attributes
                                   UNION
                                   SELECT lower(email) FROM users
                                    WHERE deactivated_at IS NULL AND active IS NOT FALSE
                                      AND COALESCE(kind, 'human') NOT IN ('service', 'system')) shown"""
                    )
                ).scalar_one()
            )

    def departed_emails(self) -> set[str]:
        with self._engine.connect() as conn:
            return {
                r[0]
                for r in conn.execute(
                    sa.text(
                        """SELECT lower(i.value) FROM directory_people p
                           JOIN directory_identities i ON i.person_id = p.id AND i.kind IN ('email', 'alias')
                           WHERE p.status = 'departed' AND p.departed_at IS NOT NULL
                             AND p.departed_at + make_interval(days => :grace) <= now()"""
                    ),
                    {"grace": departure_grace_days()},
                ).all()
            }

    def departed(self, limit: int, after: tuple[str, str] | None = None) -> tuple[list[dict[str, Any]], bool]:
        grace = departure_grace_days()
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """SELECT p.id AS person_id, lower(p.primary_email) AS email, p.user_id, p.departed_at,
                                  p.departed_at + make_interval(days => :grace) AS grace_ends_at,
                                  p.departed_at + make_interval(days => :grace) <= now() AS past_grace,
                                  COALESCE(a.name, (SELECT r.name FROM directory_sync_rows r
                                                    WHERE r.person_id = p.id AND r.name IS NOT NULL
                                                    ORDER BY r.reported_at DESC LIMIT 1)) AS name,
                                  COALESCE((SELECT jsonb_agg(jsonb_build_object(
                                              'source', r.source, 'account_status', r.account_status)
                                              ORDER BY r.source)
                                            FROM directory_sync_rows r WHERE r.person_id = p.id),
                                           '[]'::jsonb) AS providers
                           FROM directory_people p
                           LEFT JOIN user_org_attributes a ON a.email = lower(p.primary_email)
                           WHERE p.status = 'departed' AND p.departed_at IS NOT NULL
                             AND (CAST(:at AS timestamptz) IS NULL OR (p.departed_at, p.id) < (:at, :id))
                           ORDER BY p.departed_at DESC, p.id DESC LIMIT :limit"""
                    ),
                    {
                        "grace": grace,
                        "at": after[0] if after else None,
                        "id": after[1] if after else None,
                        "limit": limit + 1,
                    },
                )
                .mappings()
                .all()
            )
            items = [dict(r) for r in rows[:limit]]
            holdings = load_holdings(conn, [i["person_id"] for i in items])
        for item in items:
            item["providers"] = (
                item["providers"] if isinstance(item["providers"], list) else json.loads(item["providers"])
            )
            item["sources"] = [
                {"source": h.source, "state": _departure_state(h.removed, h.kind)}
                for h in sorted(holdings.get(item["person_id"], []), key=holding_order)
                if h.kind != SYNC_KIND and h.gone
            ]
        return items, len(rows) > limit

    def photo_sources(self, person_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT source, email, external_id, photo_etag FROM directory_sync_rows "
                        "WHERE person_id = :p AND external_id IS NOT NULL "
                        "ORDER BY (stale_since IS NOT NULL), source"
                    ),
                    {"p": person_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def set_photo_etag(self, source: str, external_id: str, etag: str | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE directory_sync_rows SET photo_etag = :e WHERE source = :s AND external_id = :x"),
                {"e": etag, "s": source, "x": external_id},
            )

    def photo_cache(self, person_id: str) -> dict[str, dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT provider, etag, content_type, content, fetched_at FROM directory_photos "
                        "WHERE person_id = :p"
                    ),
                    {"p": person_id},
                )
                .mappings()
                .all()
            )
        return {
            r["provider"]: {**r, "content": bytes(r["content"]) if r["content"] is not None else None} for r in rows
        }

    def photo_store(
        self, person_id: str, provider: str, *, etag: str | None, content_type: str | None, content: bytes | None
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO directory_photos (person_id, provider, etag, content_type, content, fetched_at)
                       SELECT CAST(:p AS varchar), CAST(:provider AS varchar), CAST(:etag AS varchar), CAST(:ctype AS varchar),
                              CAST(:content AS bytea), now()
                       WHERE EXISTS (SELECT 1 FROM directory_people WHERE id = :p)
                       ON CONFLICT (person_id, provider) DO UPDATE SET
                         etag = EXCLUDED.etag, content_type = EXCLUDED.content_type,
                         content = EXCLUDED.content, fetched_at = now()"""
                ),
                {"p": person_id, "provider": provider, "etag": etag, "ctype": content_type, "content": content},
            )

    def photo_possible(self, emails: list[str], missing_seconds: int) -> set[str]:
        wanted = sorted({e.lower() for e in emails if e})
        if not wanted:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT DISTINCT lower(r.email) FROM directory_sync_rows r
                       WHERE lower(r.email) = ANY(:emails)
                         AND r.source IN ('sync:entra', 'sync:google')
                         AND r.stale_since IS NULL
                         AND NOT EXISTS (
                           SELECT 1 FROM directory_photos ph
                           WHERE ph.person_id = r.person_id AND ph.provider = substr(r.source, 6)
                             AND ph.content IS NULL
                             AND ph.fetched_at > now() - make_interval(secs => :missing))"""
                ),
                {"emails": wanted, "missing": missing_seconds},
            ).all()
        return {r[0] for r in rows}

    def photo_cache_clear(self) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM directory_photos"))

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

    def record_sync_error(self, source: str, *, code: str, detail: str | None = None) -> None:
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
                         last_error_detail = :detail
                       WHERE source = :source"""
                ),
                {"source": source, "code": code, "detail": detail},
            )

    def _header_value(self, source: str, column: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(sa.text(f"SELECT {column} FROM org_sources WHERE source = :s"), {"s": source}).scalar()

    def set_missing_permission(self, source: str, permission: str | None) -> tuple[bool, str | None]:
        if source not in SYNC_SOURCES:
            raise ValueError(f"{source!r} is not a directory sync source")
        current = self._header_value(source, "missing_scope")
        if current == permission:
            return False, current
        with self._engine.begin() as conn:
            _ensure_sync_source(conn, source)
            previous = conn.execute(
                sa.text("SELECT missing_scope FROM org_sources WHERE source = :s FOR UPDATE"), {"s": source}
            ).scalar()
            changed = (
                conn.execute(
                    sa.text(
                        "UPDATE org_sources SET missing_scope = :p "
                        "WHERE source = :s AND missing_scope IS DISTINCT FROM :p"
                    ),
                    {"s": source, "p": permission},
                ).rowcount
                > 0
            )
        return changed, previous

    def record_person_error(self, source: str, *, code: str | None, detail: str | None = None) -> bool:
        if source not in SYNC_SOURCES:
            raise ValueError(f"{source!r} is not a directory sync source")
        if self._header_value(source, "person_error") == code:
            return False
        with self._engine.begin() as conn:
            _ensure_sync_source(conn, source)
            changed = conn.execute(
                sa.text(
                    "UPDATE org_sources SET person_error = :c, person_error_detail = :d, "
                    "person_error_at = CASE WHEN CAST(:c AS varchar) IS NULL THEN NULL ELSE now() END "
                    "WHERE source = :s AND person_error IS DISTINCT FROM :c"
                ),
                {"s": source, "c": code, "d": detail if code is not None else None},
            ).rowcount
        return changed > 0

    def sync_header(self, source: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text(_SYNC_HEADERS_SQL), {"sources": [source]}).mappings().first()
        return dict(row) if row else None

    def sync_state(self) -> dict[str, dict[str, Any]]:
        sources = list(SYNC_SOURCES)
        with self._engine.connect() as conn:
            conn.execution_options(isolation_level="REPEATABLE READ")
            with conn.begin():
                headers = (
                    conn.execute(
                        sa.text(_SYNC_HEADERS_SQL),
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
                pending: dict[str, int] = {
                    r[0]: r[1]
                    for r in conn.execute(
                        sa.text(
                            "SELECT r.source, count(DISTINCT r.person_id) FROM directory_sync_rows r "
                            "JOIN directory_people p ON p.id = r.person_id "
                            "WHERE r.source = ANY(:sources) AND p.status = 'departed' "
                            "AND p.departed_at + make_interval(days => :grace) > now() GROUP BY r.source"
                        ),
                        {"sources": sources, "grace": departure_grace_days()},
                    ).all()
                }
                unresolved: dict[str, int] = {
                    r[0]: r[1]
                    for r in conn.execute(
                        sa.text(
                            "SELECT source, count(*) FROM directory_unmatched "
                            "WHERE source = ANY(:sources) AND person_id IS NULL GROUP BY source"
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
                    "departures_pending": pending.get(source, 0),
                    "unmatched": unresolved.get(source, 0),
                },
            }
        return {source: state[source] for source in SYNC_SOURCES if source in state}
