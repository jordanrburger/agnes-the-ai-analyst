from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

import sqlalchemy as sa

from src.directory.sync import departure_grace_days, is_departure

ADMIN_HOLD = "admin"
SYNC_KIND = "sync"
INCLUDED_FIELD = "included"


@dataclass(frozen=True)
class Holding:
    source: str
    kind: str
    main: bool
    rank: int | None
    gone: bool
    removed: bool = False


def holding_order(h: Holding) -> tuple[int, int, int, int, str]:
    return (0 if h.main else 1, 1 if h.kind == ADMIN_HOLD else 0, 0 if h.rank is not None else 1, h.rank or 0, h.source)


def deciding_holder(holdings: Sequence[Holding]) -> Holding | None:
    return next(
        (h for h in sorted(holdings, key=holding_order) if h.kind != SYNC_KIND and not h.removed),
        None,
    )


def first_holder(holdings: Sequence[Holding]) -> Holding | None:
    return next((h for h in sorted(holdings, key=holding_order) if h.kind != SYNC_KIND), None)


def decide(holdings: Sequence[Holding], *, main_set: bool) -> Literal["active", "departed"] | None:
    if not holdings:
        return None
    if not main_set:
        return "departed" if all(h.gone for h in holdings) else "active"
    decider = deciding_holder(holdings)
    if decider is not None:
        return "departed" if decider.gone else "active"
    if any(h.removed and h.kind != SYNC_KIND for h in holdings):
        return "departed"
    return None


def current_main(conn: sa.Connection) -> str | None:
    return conn.execute(sa.text("SELECT source FROM org_sources WHERE main ORDER BY source LIMIT 1")).scalar()


def load_holdings(conn: sa.Connection, person_ids: Iterable[str] | None = None) -> dict[str, list[Holding]]:
    wanted = None if person_ids is None else sorted(set(person_ids))
    if wanted is not None and not wanted:
        return {}
    scoped = wanted is not None
    params = {"ids": wanted or [], "scoped": scoped, "included": INCLUDED_FIELD}
    found: dict[str, list[Holding]] = {}
    for person_id, source, kind, main, rank, removed, terminated in conn.execute(
        sa.text(
            "SELECT r.person_id, r.source, o.kind, o.main, o.rank, r.removed_at IS NOT NULL, "
            "r.employment_status IS NOT DISTINCT FROM 'terminated' "
            "FROM directory_source_rows r JOIN org_sources o ON o.source = r.source "
            "WHERE NOT :scoped OR r.person_id = ANY(CAST(:ids AS text[]))"
        ),
        params,
    ).all():
        found.setdefault(person_id, []).append(
            Holding(source, kind, bool(main), rank, gone=bool(removed or terminated), removed=bool(removed))
        )
    for person_id, left in conn.execute(
        sa.text(
            "SELECT person_id, value ->> 'left_at' IS NOT NULL FROM directory_admin_edits "
            "WHERE field = :included AND (NOT :scoped OR person_id = ANY(CAST(:ids AS text[])))"
        ),
        params,
    ).all():
        found.setdefault(person_id, []).append(Holding(ADMIN_HOLD, ADMIN_HOLD, False, None, gone=bool(left)))
    for person_id, source, rank, account_status in conn.execute(
        sa.text(
            "SELECT r.person_id, r.source, o.rank, r.account_status FROM directory_sync_rows r "
            "LEFT JOIN org_sources o ON o.source = r.source "
            "WHERE r.person_id IS NOT NULL AND (NOT :scoped OR r.person_id = ANY(CAST(:ids AS text[])))"
        ),
        params,
    ).all():
        found.setdefault(person_id, []).append(
            Holding(source, SYNC_KIND, False, rank, gone=is_departure(source, account_status))
        )
    return found


def purge_expired_removals(conn: sa.Connection, source: str | None = None) -> set[str]:
    purged = {
        r[0]
        for r in conn.execute(
            sa.text(
                "DELETE FROM directory_source_rows WHERE removed_at IS NOT NULL "
                "AND removed_at + make_interval(days => :grace) <= now() "
                "AND (CAST(:source AS text) IS NULL OR source = :source) RETURNING person_id"
            ),
            {"grace": departure_grace_days(), "source": source},
        ).all()
    }
    conn.execute(
        sa.text(
            "DELETE FROM org_sources o WHERE o.removed_at IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM directory_source_rows r WHERE r.source = o.source)"
        )
    )
    return purged
