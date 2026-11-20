from __future__ import annotations

from collections.abc import Sequence
import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.directory.departure import purge_expired_removals
from src.directory.derive import derive, lock_all
from src.directory.hr_pairing import _merged, flag_row, pair_person, resolve_manager, write_source_row
from src.directory.pairing import VENDOR_IDENTITY_KINDS, recompute_departure
from src.directory.sources.hr import SCIM_KIND, HrRow, clean_row_text
from src.directory.unmatched import DUPLICATE_EMAIL
from src.repositories.directory_scim_pg import ResourceGone, StaleResource, delete_in, insert_in, update_in
from src.repositories.directory_pg import (
    _RANKED_KINDS_SQL,
    _ranked_imports,
    _rederive_everyone,
    _renumber_imports,
    _write_import_counts,
)

SOURCE_COLUMNS = (
    "source, kind, rank, main, held_empty, row_count, matched_count, unmatched_count, imported_at, last_event_at"
)


def _new_tally() -> dict[str, Any]:
    return {
        "read": 0,
        "created": 0,
        "updated": 0,
        "unmatched": 0,
        "renamed": 0,
        "departed": [],
        "returned": [],
        "seen": set(),
        "people": {},
    }


class DirectoryHrPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def header(self, source: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            found = (
                conn.execute(
                    sa.text(
                        f"SELECT {SOURCE_COLUMNS} FROM org_sources "
                        f"WHERE source = :s AND kind IN ({_RANKED_KINDS_SQL}) AND removed_at IS NULL"
                    ),
                    {"s": source},
                )
                .mappings()
                .first()
            )
        return dict(found) if found else None

    def headers(self, kinds: Sequence[str] = (SCIM_KIND,)) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {SOURCE_COLUMNS} FROM org_sources "
                        "WHERE kind = ANY(:k) AND removed_at IS NULL ORDER BY rank, source"
                    ),
                    {"k": list(kinds)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def name_taken(self, source: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text("SELECT 1 FROM org_sources WHERE source = :s AND removed_at IS NULL"), {"s": source}
                ).first()
                is not None
            )

    def ensure_source(self, source: str) -> bool:
        with self._engine.begin() as conn:
            lock_all(conn)
            revived = conn.execute(
                sa.text(
                    """UPDATE org_sources SET removed_at = NULL, kind = :k, rank = NULL, version = 1, columns = NULL,
                         stale_after_hours = NULL, mass_removal_threshold = NULL, held_empty = '{}'::text[],
                         main = false
                       WHERE source = :s AND removed_at IS NOT NULL"""
                ),
                {"s": source, "k": SCIM_KIND},
            )
            created = conn.execute(
                sa.text(
                    """INSERT INTO org_sources
                         (source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count,
                          kind, version)
                       VALUES (:s, now(), now(), NULL, 0, 0, 0, :k, 1)
                       ON CONFLICT (source) DO NOTHING"""
                ),
                {"s": source, "k": SCIM_KIND},
            ).rowcount
            created = created or revived
            if created:
                ordered = _ranked_imports(conn)
                ordered.remove(source)
                _renumber_imports(conn, [*ordered, source])
        return bool(created)

    @staticmethod
    def _apply_chunk(
        conn: sa.Connection,
        source: str,
        kind: str,
        chunk: Sequence[HrRow],
        batch: dict[str, str],
        ambiguous: set[str],
        tally: dict[str, Any],
    ) -> None:
        touched = purge_expired_removals(conn, source)
        for row in chunk:
            tally["read"] += 1
            tally["seen"].add(row.key)
            manager = resolve_manager(conn, source, row, batch)
            merged = _merged(row, manager)
            if row.email in ambiguous:
                flag_row(conn, source, row, merged, DUPLICATE_EMAIL, [])
                tally["unmatched"] += 1
                continue
            applied = pair_person(conn, source, kind, row, merged)
            if applied.outcome != "applied" or applied.person_id is None:
                tally["unmatched"] += 1
                continue
            write_source_row(conn, source, applied.person_id, row, manager)
            tally["people"][row.key] = applied.person_id
            touched |= applied.touched
            tally["created"] += int(applied.created)
            tally["renamed"] += int(applied.renamed_from is not None)
        flips = recompute_departure(conn, touched)
        tally["departed"] += [p for p, s in flips.items() if s == "departed"]
        tally["returned"] += [p for p, s in flips.items() if s == "active"]
        changed = derive(conn, touched, locked=True)
        tally["updated"] += len(changed)

    def scim_write(
        self,
        source: str,
        row: HrRow,
        *,
        existing: bool,
        external_id: str | None,
        user_name: str,
        active: bool,
        raw: dict[str, Any],
        expected_version: int | None = None,
    ) -> tuple[dict[str, Any] | None, str | None]:
        tally = _new_tally()
        with self._engine.begin() as conn:
            lock_all(conn)
            if existing:
                current = conn.execute(
                    sa.text(
                        "SELECT meta_version FROM directory_scim_resources "
                        "WHERE source = :s AND scim_id = CAST(:i AS uuid)"
                    ),
                    {"s": source, "i": row.key},
                ).scalar()
                if current is None:
                    raise ResourceGone(row.key)
                if expected_version is not None and current != expected_version:
                    raise StaleResource(row.key)
            cleaned = clean_row_text(row)
            batch = {cleaned.key: cleaned.email} if cleaned.email else {}
            self._apply_chunk(conn, source, SCIM_KIND, [cleaned], batch, set(), tally)
            person_id = tally["people"].get(cleaned.key)
            if person_id is None:
                reason = conn.execute(
                    sa.text(
                        "UPDATE directory_unmatched SET profile = profile || CAST(:p AS jsonb) "
                        "WHERE source = :s AND external_id = :e AND person_id IS NULL RETURNING reason"
                    ),
                    {
                        "s": source,
                        "e": cleaned.key,
                        "p": json.dumps(
                            {"scim": {"user_name": user_name, "external_id": external_id, "active": active, "raw": raw}}
                        ),
                    },
                ).scalar()
                return None, reason
            fields = {"external_id": external_id, "user_name": user_name, "active": active, "raw": raw}
            stored = (
                update_in(conn, source, row.key, person_id, **fields)
                if existing
                else insert_in(conn, source, row.key, person_id, **fields)
            )
            conn.execute(sa.text("UPDATE org_sources SET last_event_at = now() WHERE source = :s"), {"s": source})
            _write_import_counts(conn, source)
            return stored, None

    def scim_remove(self, source: str, scim_id: str) -> None:
        with self._engine.begin() as conn:
            lock_all(conn)
            person_id = delete_in(conn, source, scim_id)
            if person_id is None:
                return
            conn.execute(sa.text("UPDATE org_sources SET last_event_at = now() WHERE source = :s"), {"s": source})
            touched = purge_expired_removals(conn, source) | {person_id}
            conn.execute(
                sa.text(
                    "UPDATE directory_source_rows SET removed_at = COALESCE(removed_at, now()) "
                    "WHERE source = :s AND person_id = :p"
                ),
                {"s": source, "p": person_id},
            )
            conn.execute(
                sa.text("DELETE FROM directory_identities WHERE kind = 'scim' AND source = :s AND value = :v"),
                {"s": source, "v": scim_id},
            )
            recompute_departure(conn, touched)
            derive(conn, touched, locked=True)
            _write_import_counts(conn, source)

    def remove_source(self, source: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            lock_all(conn)
            found = conn.execute(
                sa.text(
                    "SELECT kind, main FROM org_sources WHERE source = :s AND kind = ANY(:k) AND removed_at IS NULL"
                ),
                {"s": source, "k": [SCIM_KIND]},
            ).first()
            if found is None:
                return None
            removed = conn.execute(
                sa.text(
                    "UPDATE directory_source_rows SET removed_at = now() WHERE source = :s AND removed_at IS NULL "
                    "RETURNING person_id, email"
                ),
                {"s": source},
            ).all()
            people = {r[0] for r in removed}
            conn.execute(sa.text("DELETE FROM directory_scim_resources WHERE source = :s"), {"s": source})
            conn.execute(
                sa.text("DELETE FROM directory_identities WHERE source = :s AND kind = ANY(:k)"),
                {"s": source, "k": sorted(VENDOR_IDENTITY_KINDS)},
            )
            conn.execute(
                sa.text("UPDATE org_sources SET removed_at = now(), main = false, rank = NULL WHERE source = :s"),
                {"s": source},
            )
            _renumber_imports(conn, _ranked_imports(conn))
            if found[1]:
                _rederive_everyone(conn, log_changes=False)
            else:
                recompute_departure(conn, people)
                derive(conn, people, locked=True)
        return {
            "source": source,
            "kind": found[0],
            "removed_emails": sorted(r[1] for r in removed),
            "was_main": bool(found[1]),
        }

    def unmatched_count(self, source: str) -> int:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT count(*) FROM directory_unmatched WHERE source = :s AND person_id IS NULL"),
                {"s": source},
            ).scalar_one()
