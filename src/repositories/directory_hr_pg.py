from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
import json
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.directory.derive import derive, lock_all
from src.directory.hr_pairing import _merged, flag_row, pair_person, resolve_manager, write_source_row
from src.directory.pairing import VENDOR_IDENTITY_KINDS, recompute_departure
from src.directory.sources.hr import HR_KINDS, SCIM_KIND, HrRow, clean_row_text
from src.directory.sync import departure_grace_days
from src.directory.unmatched import DUPLICATE_EMAIL
from src.repositories.directory_scim_pg import delete_in, insert_in, update_in
from src.repositories.jobs_pg import insert_job_row, notify_job_waiters, select_live_job_by_key
from src.repositories.directory_pg import (
    _RANKED_KINDS_SQL,
    _ranked_imports,
    _renumber_imports,
    _write_import_counts,
)

SOURCE_COLUMNS = (
    "source, kind, rank, row_count, matched_count, unmatched_count, imported_at, last_error, last_error_at, "
    "missing_scope, last_error_detail, sync_cursor, last_sweep_at, config_ref, webhook_id, webhook_registered_at, "
    "last_event_at, last_ping_at, last_check_at"
)
EVENT_RETENTION_DAYS = 35


FOLLOW_UP_DELAY_SECONDS = 20


def enqueue_person_read(conn: sa.Connection, source: str, person: str, max_attempts: int) -> str:
    now = datetime.now(UTC)
    payload = {"source": source, "person": person}
    key = f"directory-person:{source}:{person}"
    inserted = insert_job_row(
        conn,
        kind="directory-source-event",
        payload=payload,
        priority=0,
        run_after=None,
        max_attempts=max_attempts,
        idempotency_key=key,
        created_at=now,
    )
    if inserted is not None:
        return "queued"
    live = select_live_job_by_key(conn, key)
    if live is None:
        insert_job_row(
            conn,
            kind="directory-source-event",
            payload=payload,
            priority=0,
            run_after=None,
            max_attempts=max_attempts,
            idempotency_key=key,
            created_at=now,
        )
        return "queued"
    if live["status"] != "running":
        return "queued"
    prefix = f"directory-person-next:{source}:{person}"
    queued = conn.execute(
        sa.text(
            "SELECT 1 FROM jobs WHERE kind = 'directory-source-event' AND status = 'queued' "
            "AND (idempotency_key = :prefix OR starts_with(idempotency_key, :prefix || ':')) LIMIT 1"
        ),
        {"prefix": prefix},
    ).first()
    if queued is not None:
        return "follow_up"
    follow_up = {
        "kind": "directory-source-event",
        "payload": {**payload, "follow_up": True},
        "priority": 0,
        "run_after": now + timedelta(seconds=FOLLOW_UP_DELAY_SECONDS),
        "max_attempts": max_attempts,
        "created_at": now,
    }
    if insert_job_row(conn, idempotency_key=prefix, **follow_up) is None:
        insert_job_row(conn, idempotency_key=f"{prefix}:{uuid.uuid4().hex}", **follow_up)
    return "follow_up"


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
                        f"SELECT {SOURCE_COLUMNS} FROM org_sources WHERE source = :s AND kind IN ({_RANKED_KINDS_SQL})"
                    ),
                    {"s": source},
                )
                .mappings()
                .first()
            )
        return dict(found) if found else None

    def headers(self, kinds: Sequence[str] = (*HR_KINDS, SCIM_KIND)) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(f"SELECT {SOURCE_COLUMNS} FROM org_sources WHERE kind = ANY(:k) ORDER BY rank, source"),
                    {"k": list(kinds)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def name_taken(self, source: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(sa.text("SELECT 1 FROM org_sources WHERE source = :s"), {"s": source}).first() is not None
            )

    def ensure_source(self, source: str, kind: str, config_ref: str | None = None) -> bool:
        with self._engine.begin() as conn:
            lock_all(conn)
            created = conn.execute(
                sa.text(
                    """INSERT INTO org_sources
                         (source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count,
                          kind, config_ref, version)
                       VALUES (:s, now(), now(), NULL, 0, 0, 0, :k, :ref, 1)
                       ON CONFLICT (source) DO NOTHING"""
                ),
                {"s": source, "k": kind, "ref": config_ref or f"directory.sources.{source}"},
            ).rowcount
            if created:
                ordered = _ranked_imports(conn)
                ordered.remove(source)
                hr = [s for s in ordered if self._kind(conn, s) in HR_KINDS]
                scim = [s for s in ordered if self._kind(conn, s) == SCIM_KIND]
                rest = [s for s in ordered if s not in hr and s not in scim]
                if kind in HR_KINDS:
                    hr.append(source)
                    ordered = [*hr, *rest, *scim]
                else:
                    ordered = [*hr, *rest, *scim, source]
                _renumber_imports(conn, ordered)
        return bool(created)

    @staticmethod
    def _kind(conn: sa.Connection, source: str) -> str:
        return conn.execute(sa.text("SELECT kind FROM org_sources WHERE source = :s"), {"s": source}).scalar_one()

    def apply_rows(self, source: str, kind: str, rows: Sequence[HrRow], *, batch_size: int = 200) -> dict[str, Any]:
        cleaned = [clean_row_text(r) for r in rows]
        by_email: dict[str, set[str]] = {}
        for row in cleaned:
            if row.email:
                by_email.setdefault(row.email, set()).add(row.key)
        ambiguous = {email for email, keys in by_email.items() if len(keys) > 1}
        batch: dict[str, str] = {}
        for row in cleaned:
            if row.email and row.email not in ambiguous:
                batch[row.key] = row.email
                for value in row.external_ids.values():
                    batch[value] = row.email
        tally = _new_tally()
        for start in range(0, max(len(cleaned), 1), batch_size):
            chunk = cleaned[start : start + batch_size]
            with self._engine.begin() as conn:
                lock_all(conn)
                self._apply_chunk(conn, source, kind, chunk, batch, ambiguous, tally)
        return tally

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
        touched: set[str] = set()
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
    ) -> tuple[dict[str, Any] | None, str | None]:
        tally = _new_tally()
        with self._engine.begin() as conn:
            lock_all(conn)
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
            return stored, None

    def scim_remove(self, source: str, scim_id: str) -> None:
        with self._engine.begin() as conn:
            lock_all(conn)
            person_id = delete_in(conn, source, scim_id)
            if person_id is None:
                return
            conn.execute(sa.text("UPDATE org_sources SET last_event_at = now() WHERE source = :s"), {"s": source})
            conn.execute(
                sa.text("DELETE FROM directory_source_rows WHERE source = :s AND person_id = :p"),
                {"s": source, "p": person_id},
            )
            conn.execute(
                sa.text("DELETE FROM directory_identities WHERE kind = 'scim' AND source = :s AND value = :v"),
                {"s": source, "v": scim_id},
            )
            recompute_departure(conn, {person_id})
            derive(conn, {person_id}, locked=True)
            _write_import_counts(conn, source)

    def finish(self, source: str, *, cursor: str | None, seen: set[str] | None, check: bool = True) -> dict[str, Any]:
        result: dict[str, Any] = {"gone": 0, "departed": [], "returned": [], "expired": 0}
        with self._engine.begin() as conn:
            lock_all(conn)
            touched: set[str] = set()
            if seen is not None:
                gone = conn.execute(
                    sa.text(
                        """UPDATE directory_source_rows SET employment_status = 'terminated',
                                  end_date = COALESCE(end_date, current_date)
                           WHERE source = :s AND employment_status IS DISTINCT FROM 'terminated'
                             AND NOT ((external_ids ->> 'key') = ANY(:seen)) RETURNING person_id"""
                    ),
                    {"s": source, "seen": sorted(seen)},
                ).all()
                result["gone"] = len(gone)
                touched.update(r[0] for r in gone)
            promoted = conn.execute(
                sa.text(
                    """UPDATE directory_source_rows SET employment_status = CASE
                              WHEN employment_status = 'future' AND (end_date IS NULL OR end_date > current_date)
                                   THEN 'active'
                              ELSE 'terminated' END
                       WHERE source = :s
                         AND ((employment_status = 'future' AND start_date <= current_date)
                              OR (employment_status IN ('active', 'leave') AND end_date IS NOT NULL
                                  AND end_date <= current_date))
                       RETURNING person_id"""
                ),
                {"s": source},
            ).all()
            touched.update(r[0] for r in promoted)
            flips = recompute_departure(conn, touched)
            result["departed"] = [p for p, s in flips.items() if s == "departed"]
            result["returned"] = [p for p, s in flips.items() if s == "active"]
            due = {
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
                    {"grace": departure_grace_days()},
                ).all()
            }
            result["expired"] = len(due - touched)
            derive(conn, touched | due, locked=True)
            _write_import_counts(conn, source)
            conn.execute(
                sa.text(
                    f"""UPDATE org_sources SET
                          imported_at = now(), generated_at = now(), last_sweep_at = now(),
                          {"last_check_at = now()," if check else ""}
                          sync_cursor = COALESCE(:cursor, sync_cursor),
                          last_error = NULL, last_error_detail = NULL, missing_scope = NULL
                        WHERE source = :s"""
                ),
                {"s": source, "cursor": cursor},
            )
        return result

    def record_error(self, source: str, *, code: str, missing_scope: str | None, detail: str | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """UPDATE org_sources SET last_error = :code, last_error_at = now(),
                              missing_scope = :scope, last_error_detail = :detail WHERE source = :s"""
                ),
                {"s": source, "code": code, "scope": missing_scope, "detail": detail},
            )

    def mark_gone(self, source: str, key: str) -> bool:
        with self._engine.begin() as conn:
            lock_all(conn)
            marked = conn.execute(
                sa.text(
                    """UPDATE directory_source_rows SET employment_status = 'terminated',
                              end_date = COALESCE(end_date, current_date)
                       WHERE source = :s AND (external_ids ->> 'key') = :k
                         AND employment_status IS DISTINCT FROM 'terminated' RETURNING person_id"""
                ),
                {"s": source, "k": key},
            ).all()
            people = {r[0] for r in marked}
            recompute_departure(conn, people)
            derive(conn, people, locked=True)
            _write_import_counts(conn, source)
        return bool(marked)

    def stored_keys(self, source: str) -> set[str]:
        with self._engine.connect() as conn:
            return {
                r[0]
                for r in conn.execute(
                    sa.text("SELECT external_ids ->> 'key' FROM directory_source_rows WHERE source = :s"), {"s": source}
                ).all()
            }

    def remove_source(self, source: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            lock_all(conn)
            found = conn.execute(
                sa.text("SELECT kind FROM org_sources WHERE source = :s AND kind = ANY(:k)"),
                {"s": source, "k": [*HR_KINDS, SCIM_KIND]},
            ).first()
            if found is None:
                return None
            removed = conn.execute(
                sa.text("DELETE FROM directory_source_rows WHERE source = :s RETURNING person_id, email"), {"s": source}
            ).all()
            people = {r[0] for r in removed}
            recompute_departure(conn, people)
            derive(conn, people, locked=True)
            conn.execute(
                sa.text("DELETE FROM directory_identities WHERE source = :s AND kind = ANY(:k)"),
                {"s": source, "k": sorted(VENDOR_IDENTITY_KINDS)},
            )
            conn.execute(sa.text("DELETE FROM org_sources WHERE source = :s"), {"s": source})
            _renumber_imports(conn, _ranked_imports(conn))
        return {"source": source, "kind": found[0], "removed_emails": sorted(r[1] for r in removed)}

    def accept_event(
        self,
        source: str,
        *,
        body_sha256: str,
        event_name: str,
        occurred_at: datetime | None,
        person_ref: str | None,
        key_ids: str | None,
        outcome: str,
        refresh: bool,
        max_attempts: int,
    ) -> str | None:
        queued: str | None = None
        with self._engine.begin() as conn:
            inserted = conn.execute(
                sa.text(
                    """INSERT INTO directory_source_events
                         (source, body_sha256, event_name, occurred_at, person_ref, key_ids, outcome)
                       VALUES (:s, :h, :n, :o, :p, :k, :out)
                       ON CONFLICT (source, body_sha256) DO UPDATE SET
                         duplicate_count = directory_source_events.duplicate_count + 1
                       RETURNING (xmax = 0) AS inserted"""
                ),
                {
                    "s": source,
                    "h": body_sha256,
                    "n": event_name,
                    "o": occurred_at,
                    "p": person_ref,
                    "k": key_ids,
                    "out": outcome,
                },
            ).scalar_one()
            if not inserted:
                return None
            conn.execute(
                sa.text(
                    "UPDATE org_sources SET last_event_at = now()"
                    + (", last_ping_at = now()" if event_name == "ping" else "")
                    + " WHERE source = :s"
                ),
                {"s": source},
            )
            if refresh and person_ref:
                queued = enqueue_person_read(conn, source, person_ref, max_attempts)
        if queued:
            notify_job_waiters(self._engine)
        return queued or "none"

    def event_counts(self, source: str, hours: int = 24) -> dict[str, int]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT outcome, count(*), COALESCE(sum(duplicate_count), 0) FROM directory_source_events "
                    "WHERE source = :s AND received_at > now() - make_interval(hours => :h) GROUP BY outcome"
                ),
                {"s": source, "h": hours},
            ).all()
        counts = {r[0]: int(r[1]) for r in rows}
        return {
            "accepted": counts.get("accepted", 0),
            "ignored": counts.get("ignored", 0),
            "duplicate": sum(int(r[2]) for r in rows),
        }

    def purge_events(self) -> int:
        with self._engine.begin() as conn:
            return conn.execute(
                sa.text("DELETE FROM directory_source_events WHERE received_at < now() - make_interval(days => :d)"),
                {"d": EVENT_RETENTION_DAYS},
            ).rowcount

    def set_webhook(self, source: str, webhook_id: str | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE org_sources SET webhook_id = CAST(:w AS varchar), "
                    "webhook_registered_at = CASE WHEN CAST(:w AS varchar) IS NULL THEN NULL ELSE now() END "
                    "WHERE source = :s"
                ),
                {"s": source, "w": webhook_id},
            )

    def set_ping(self, source: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("UPDATE org_sources SET last_ping_at = now() WHERE source = :s"), {"s": source})

    def unmatched_count(self, source: str) -> int:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT count(*) FROM directory_unmatched WHERE source = :s AND person_id IS NULL"),
                {"s": source},
            ).scalar_one()
