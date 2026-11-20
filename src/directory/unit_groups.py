from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import sqlalchemy as sa

from src.directory.changes import record
from src.service_accounts import SERVICE_ACCOUNT_KIND

DIRECTORY_SOURCE = "directory"
SAMPLE = 20
SWITCH = "unit_groups"

Guard = Callable[[list[str]], None]
_guard: ContextVar[Guard | None] = ContextVar("unit_group_guard", default=None)


def _has_path(alias: str) -> str:
    return f"(CASE WHEN jsonb_typeof({alias}.unit_path) = 'array' THEN jsonb_array_length({alias}.unit_path) > 0 ELSE false END)"


def _path(alias: str) -> str:
    return f"ARRAY(SELECT jsonb_array_elements_text({alias}.unit_path))"


_UNIT_ONLY = f"(NOT {_has_path('a')} AND nullif(btrim(a.unit), '') IS NOT NULL)"

_PEOPLE = f"""known AS (
  SELECT DISTINCT {_path("o")} AS path FROM user_org_attributes o WHERE {_has_path("o")}
),
leaves AS (
  SELECT b.leaf, count(*) AS n, min(b.prefix) AS lo, max(b.prefix) AS hi
  FROM (
    SELECT DISTINCT k.path[d] AS leaf, k.path[1:d] AS prefix
    FROM known k CROSS JOIN LATERAL generate_subscripts(k.path, 1) AS d
  ) b
  GROUP BY b.leaf
),
people AS (
  SELECT p.id AS person_id, p.user_id, p.status,
         p.user_id IS NOT NULL AND u.kind IS DISTINCT FROM :service AS member,
         CASE
           WHEN {_has_path("a")} THEN {_path("a")}
           WHEN NOT {_UNIT_ONLY} THEN NULL
           WHEN l.leaf IS NULL THEN ARRAY[a.unit]
           WHEN l.n = 1 THEN l.lo
           ELSE nullif(l.lo[1:(
             SELECT coalesce(max(i), 0) FROM generate_series(1, least(cardinality(l.lo), cardinality(l.hi))) AS i
             WHERE l.lo[1:i] = l.hi[1:i]
           )], '{{}}')
         END AS path
  FROM directory_people p
  LEFT JOIN user_org_attributes a ON a.email = lower(p.primary_email)
  LEFT JOIN users u ON u.id = p.user_id
  LEFT JOIN leaves l ON l.leaf = a.unit AND {_UNIT_ONLY}
  WHERE CAST(:ids AS text[]) IS NULL OR p.id = ANY(CAST(:ids AS text[])) OR {_UNIT_ONLY}
)"""

_GROUPS = """groups AS (
  SELECT g.group_id, g.include_below, ARRAY(SELECT jsonb_array_elements_text(g.unit_path)) AS path
  FROM unit_groups g
  WHERE (CAST(:gids AS text[]) IS NULL OR g.group_id = ANY(CAST(:gids AS text[])))
)"""

_DESIRED = """desired AS (
  SELECT pe.user_id, g.group_id
  FROM people pe JOIN groups g
    ON pe.member AND pe.path IS NOT NULL AND pe.status IS DISTINCT FROM 'departed'
   AND CASE WHEN g.include_below
            THEN pe.path[1:cardinality(g.path)] = g.path
            ELSE pe.path = g.path END
)"""

_WITH = f"WITH {_PEOPLE}, {_GROUPS}, {_DESIRED}"


@contextmanager
def guarded(check: Guard) -> Iterator[None]:
    token = _guard.set(check)
    try:
        yield
    finally:
        _guard.reset(token)


def _check(rows: Iterable[Any]) -> None:
    check = _guard.get()
    changed = sorted({r[1] for r in rows})
    if check is not None and changed:
        check(changed)


def enabled_switch() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def _any_group(conn: sa.Connection) -> bool:
    return conn.execute(sa.text("SELECT 1 FROM unit_groups LIMIT 1")).first() is not None


def _reconcile(
    conn: sa.Connection,
    *,
    person_ids: Collection[str] | None,
    group_ids: Collection[str] | None,
    log: bool,
    cause: str | None = None,
    causes: Mapping[str, str] | None = None,
) -> tuple[int, int]:
    params: dict[str, Any] = {
        "ids": sorted(person_ids) if person_ids is not None else None,
        "gids": sorted(group_ids) if group_ids is not None else None,
        "service": SERVICE_ACCOUNT_KIND,
    }
    gone = conn.execute(
        sa.text(
            f"""{_WITH}
            DELETE FROM user_group_members m
            USING groups g
            WHERE m.group_id = g.group_id AND m.source = '{DIRECTORY_SOURCE}'
              AND (CAST(:ids AS text[]) IS NULL OR m.user_id IN (SELECT user_id FROM people WHERE user_id IS NOT NULL))
              AND NOT EXISTS (SELECT 1 FROM desired d WHERE d.user_id = m.user_id AND d.group_id = m.group_id)
            RETURNING m.user_id, m.group_id"""
        ),
        params,
    ).all()
    added = conn.execute(
        sa.text(
            f"""{_WITH}
            INSERT INTO user_group_members (user_id, group_id, source, added_by)
            SELECT d.user_id, d.group_id, '{DIRECTORY_SOURCE}', '{DIRECTORY_SOURCE}' FROM desired d
            WHERE NOT EXISTS (SELECT 1 FROM user_group_members m WHERE m.user_id = d.user_id AND m.group_id = d.group_id)
            ON CONFLICT DO NOTHING
            RETURNING user_id, group_id"""
        ),
        params,
    ).all()
    _check([*gone, *added])
    if log and (gone or added):
        _log(conn, joined=added, left=gone, cause=cause, causes=causes)
    return len(added), len(gone)


def _log(
    conn: sa.Connection,
    *,
    joined: Iterable[Any],
    left: Iterable[Any],
    cause: str | None,
    known: dict[str, tuple[str, str]] | None = None,
    causes: Mapping[str, str] | None = None,
) -> None:
    joined = list(joined)
    left = list(left)
    users = sorted({r[0] for r in (*joined, *left)})
    groups = sorted({r[1] for r in (*joined, *left)})
    people = {
        r[0]: (r[1], r[2])
        for r in conn.execute(
            sa.text(
                "SELECT p.user_id, lower(p.primary_email), COALESCE(a.filled_from->>'unit', a.source, 'directory') "
                "FROM directory_people p "
                "LEFT JOIN user_org_attributes a ON a.email = lower(p.primary_email) WHERE p.user_id = ANY(:u)"
            ),
            {"u": users},
        ).all()
    }
    people.update(known or {})
    names = {
        r[0]: r[1]
        for r in conn.execute(sa.text("SELECT id, name FROM user_groups WHERE id = ANY(:g)"), {"g": groups}).all()
    }
    rows: list[dict[str, Any]] = []
    for kind, found in (("group_left", left), ("group_joined", joined)):
        for user_id, group_id in sorted(found, key=lambda r: (people.get(r[0], ("", ""))[0], r[1])):
            if user_id not in people:
                continue
            email, source = people[user_id]
            ref = {"group_id": group_id, "group": names.get(group_id)}
            rows.append(
                {
                    "email": email,
                    "kind": kind,
                    "before": ref if kind == "group_left" else None,
                    "after": ref if kind == "group_joined" else None,
                    "source": cause or (causes or {}).get(email) or source,
                }
            )
    record(conn, rows)


def sync_members(
    conn: sa.Connection,
    person_ids: Iterable[str],
    *,
    log: bool = True,
    causes: Mapping[str, str] | None = None,
) -> None:
    wanted = sorted(set(person_ids))
    if not wanted or not _any_group(conn):
        return
    _reconcile(conn, person_ids=wanted, group_ids=None, log=log, causes=causes)


def sync_group(conn: sa.Connection, group_id: str, *, cause: str = "admin") -> tuple[int, int]:
    return _reconcile(conn, person_ids=None, group_ids=[group_id], log=True, cause=cause)


def drop_account(conn: sa.Connection, user_id: str, person_id: str) -> None:
    gone = conn.execute(
        sa.text("DELETE FROM user_group_members WHERE user_id = :u AND source = :s RETURNING user_id, group_id"),
        {"u": user_id, "s": DIRECTORY_SOURCE},
    ).all()
    if not gone:
        return
    _check(gone)
    person = conn.execute(
        sa.text(
            "SELECT lower(p.primary_email), COALESCE(a.source, 'directory') FROM directory_people p "
            "LEFT JOIN user_org_attributes a ON a.email = lower(p.primary_email) WHERE p.id = :p"
        ),
        {"p": person_id},
    ).first()
    _log(
        conn,
        joined=[],
        left=gone,
        cause="admin",
        known={user_id: (person[0], person[1])} if person else None,
    )


def preview(conn: sa.Connection, unit_path: list[str], include_below: bool) -> dict[str, Any]:
    params = {"ids": None, "path": list(unit_path), "below": include_below, "service": SERVICE_ACCOUNT_KIND}
    matching = f"""WITH {_PEOPLE},
      hit AS (
        SELECT pe.* FROM people pe
        WHERE pe.path IS NOT NULL AND pe.status IS DISTINCT FROM 'departed'
          AND CASE WHEN :below THEN pe.path[1:cardinality(CAST(:path AS text[]))] = CAST(:path AS text[])
                   ELSE pe.path = CAST(:path AS text[]) END
      )"""
    counts = conn.execute(
        sa.text(
            f"{matching} SELECT count(*) FILTER (WHERE member), count(*) FILTER (WHERE user_id IS NULL), count(*) FROM hit"
        ),
        params,
    ).one()
    sample = [
        r[0]
        for r in conn.execute(
            sa.text(
                f"{matching} SELECT COALESCE(nullif(u.name, ''), u.email) FROM hit h JOIN users u ON u.id = h.user_id "
                "WHERE h.member ORDER BY 1 LIMIT :n"
            ),
            {**params, "n": SAMPLE},
        ).all()
    ]
    return {"would_join": int(counts[0]), "without_account": int(counts[1]), "people": int(counts[2]), "sample": sample}


def members_by_group(conn: sa.Connection) -> list[dict[str, Any]]:
    groups = {
        r[0]: {"group_id": r[0], "name": r[1], "unit_path": list(r[2]), "include_below": bool(r[3]), "emails": {}}
        for r in conn.execute(
            sa.text(
                "SELECT g.group_id, ug.name, g.unit_path, g.include_below "
                "FROM unit_groups g JOIN user_groups ug ON ug.id = g.group_id"
            )
        ).all()
    }
    if not groups:
        return []
    for group_id, user_id, email in conn.execute(
        sa.text(
            "SELECT m.group_id, m.user_id, e.email FROM user_group_members m "
            "JOIN directory_people p ON p.user_id = m.user_id "
            "CROSS JOIN LATERAL ("
            "  SELECT lower(p.primary_email) AS email "
            "  UNION SELECT lower(i.value) FROM directory_identities i "
            "  WHERE i.person_id = p.id AND i.kind IN ('email', 'alias')"
            ") e "
            "WHERE m.source = :s AND m.group_id = ANY(:g)"
        ),
        {"s": DIRECTORY_SOURCE, "g": list(groups)},
    ).all():
        groups[group_id]["emails"][email] = user_id
    return list(groups.values())


def definitions() -> dict[str, dict[str, Any]]:
    from src.repositories import unit_groups_repo, use_pg

    if not use_pg():
        return {}
    return unit_groups_repo().list_all()


def accounts_for_emails(conn: sa.Connection, emails: Iterable[str]) -> dict[str, str]:
    wanted = sorted({e for e in emails if e})
    if not wanted:
        return {}
    rows = conn.execute(
        sa.text(
            """WITH wanted AS (SELECT DISTINCT unnest(CAST(:emails AS text[])) AS email),
            held AS (
              SELECT DISTINCT ON (w.email) w.email, p.user_id, lower(p.primary_email) AS primary_email
              FROM wanted w
              JOIN directory_identities i ON i.kind IN ('email', 'alias') AND lower(i.value) = w.email
              JOIN directory_people p ON p.id = i.person_id
              ORDER BY w.email, i.kind = 'email' DESC
            ),
            paired AS (
              SELECT w.email, h.email IS NOT NULL AS held, h.user_id AS linked,
                     (SELECT v.id FROM users v WHERE lower(v.email) = COALESCE(h.primary_email, w.email)
                      ORDER BY v.id LIMIT 1) AS matched
              FROM wanted w LEFT JOIN held h ON h.email = w.email
            )
            SELECT pa.email, u.id
            FROM paired pa
            JOIN users u ON u.id = COALESCE(pa.linked, pa.matched)
            WHERE u.kind IS DISTINCT FROM :service
              AND (pa.linked IS NOT NULL OR NOT pa.held
                   OR NOT EXISTS (SELECT 1 FROM directory_people o WHERE o.user_id = pa.matched))"""
        ),
        {"emails": wanted, "service": SERVICE_ACCOUNT_KIND},
    ).all()
    return {r[0]: r[1] for r in rows}
