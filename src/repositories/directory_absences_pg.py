from __future__ import annotations

from datetime import date
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_KEYS = "unnest(CAST(:people AS varchar[]), CAST(:starts AS date[]), CAST(:ends AS date[]))"


class DirectoryAbsencesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def replace(
        self,
        source: str,
        rows: list[dict[str, Any]],
        *,
        from_date: date | None = None,
        to_date: date | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        emails = sorted({r["email"] for r in rows})
        with self._engine.connect() as conn:
            transaction = conn.begin()
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"directory_absences:{source}"})
            people = dict(
                conn.execute(
                    sa.text(
                        "SELECT lower(value), person_id FROM directory_identities "
                        "WHERE kind IN ('email', 'alias') AND lower(value) = ANY(:emails) "
                        "ORDER BY (kind = 'email')"
                    ),
                    {"emails": emails},
                ).all()
            )
            incoming: dict[tuple[str, date, date], tuple[bool, bool]] = {}
            unmatched: set[str] = set()
            for row in rows:
                person_id = people.get(row["email"])
                if person_id is None:
                    unmatched.add(row["email"])
                    continue
                key = (person_id, row["start_date"], row["end_date"])
                seen = incoming.get(key)
                incoming[key] = (
                    row["start_half_day"] and (seen is None or seen[0]),
                    row["end_half_day"] and (seen is None or seen[1]),
                )
            keys = sorted(incoming)
            bound = {
                "people": [k[0] for k in keys],
                "starts": [k[1] for k in keys],
                "ends": [k[2] for k in keys],
            }
            removed = conn.execute(
                sa.text(
                    f"""DELETE FROM directory_absences a
                        WHERE a.source = :source
                          AND (CAST(:range_to AS date) IS NULL OR a.start_date <= CAST(:range_to AS date))
                          AND (CAST(:range_from AS date) IS NULL OR a.end_date >= CAST(:range_from AS date))
                          AND NOT EXISTS (
                            SELECT 1 FROM {_KEYS} AS k(person_id, start_date, end_date)
                            WHERE k.person_id = a.person_id AND k.start_date = a.start_date
                              AND k.end_date = a.end_date)"""
                ),
                {"source": source, "range_from": from_date, "range_to": to_date, **bound},
            ).rowcount
            if keys:
                conn.execute(
                    sa.text(
                        """INSERT INTO directory_absences
                             (source, person_id, start_date, end_date, start_half_day, end_half_day)
                           SELECT :source, k.person_id, k.start_date, k.end_date, k.start_half, k.end_half
                           FROM unnest(CAST(:people AS varchar[]), CAST(:starts AS date[]), CAST(:ends AS date[]),
                                       CAST(:start_halves AS boolean[]), CAST(:end_halves AS boolean[]))
                                AS k(person_id, start_date, end_date, start_half, end_half)
                           ON CONFLICT (source, person_id, start_date, end_date) DO UPDATE SET
                             start_half_day = EXCLUDED.start_half_day,
                             end_half_day = EXCLUDED.end_half_day,
                             imported_at = now()"""
                    ),
                    {
                        "source": source,
                        **bound,
                        "start_halves": [incoming[k][0] for k in keys],
                        "end_halves": [incoming[k][1] for k in keys],
                    },
                )
            if dry_run:
                transaction.rollback()
            else:
                transaction.commit()
        return {"stored": len(keys), "unmatched": sorted(unmatched), "removed": removed}

    def periods(
        self, since: date, emails: list[str] | None = None, until: date | None = None
    ) -> dict[str, list[tuple[date, date, bool, bool]]]:
        sql = (
            "SELECT lower(p.primary_email), a.start_date, a.end_date, a.start_half_day, a.end_half_day "
            "FROM directory_absences a JOIN directory_people p ON p.id = a.person_id "
            "WHERE a.end_date >= :since"
        )
        params: dict[str, Any] = {"since": since}
        if until is not None:
            sql += " AND a.start_date <= :until"
            params["until"] = until
        if emails is not None:
            sql += " AND lower(p.primary_email) = ANY(:emails)"
            params["emails"] = emails
        found: dict[str, list[tuple[date, date, bool, bool]]] = {}
        with self._engine.connect() as conn:
            for email, start, end, start_half, end_half in conn.execute(sa.text(sql), params).all():
                found.setdefault(email, []).append((start, end, bool(start_half), bool(end_half)))
        return found
