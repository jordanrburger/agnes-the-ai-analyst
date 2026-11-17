"""Per-source directory rows, admin edits and a stable identity row for every person.

A downgrade stashes the rows and admin edits so the upgrade restores them; an admin edit changed while the database is
downgraded is overwritten by the stashed value on upgrade.

Revision ID: 0580_directory_source_rows
Revises: 0579_directory_names

The downgrade stashes the source rows, the admin edits, the stable person ids and the source settings into
``directory_downgrade_stash``, and the upgrade restores them. An edit that was changed while the database was
rolled back is replaced by the stashed edit, and source rows that the old code imported while the database was
rolled back are replaced by the stashed rows. The visible rows in ``user_org_attributes`` are re-derived from the
restored rows on upgrade, and the counts of every source are recounted from them.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0580_directory_source_rows"
down_revision: str | None = "0579_directory_names"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


CREATE_TABLES = """
CREATE TABLE directory_people (
    id varchar PRIMARY KEY,
    primary_email varchar NOT NULL,
    user_id varchar REFERENCES users (id) ON DELETE SET NULL,
    status varchar NOT NULL DEFAULT 'active',
    departed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_directory_people_status CHECK (status IN ('active','departed'))
);
CREATE UNIQUE INDEX uq_directory_people_lower_email ON directory_people (lower(primary_email));
CREATE TABLE directory_identities (
    person_id varchar NOT NULL REFERENCES directory_people (id) ON DELETE CASCADE,
    kind varchar NOT NULL,
    value varchar NOT NULL,
    source varchar,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (person_id, kind, value),
    CONSTRAINT ck_directory_identities_kind
        CHECK (kind IN ('email','alias','entra','okta','google','employee_id','external'))
);
CREATE UNIQUE INDEX uq_directory_identities_kind_value ON directory_identities (kind, lower(value));
CREATE INDEX ix_directory_identities_person_id ON directory_identities (person_id);
CREATE TABLE directory_source_rows (
    source varchar NOT NULL REFERENCES org_sources (source) ON DELETE CASCADE,
    person_id varchar NOT NULL REFERENCES directory_people (id) ON DELETE CASCADE,
    email varchar NOT NULL,
    fields jsonb NOT NULL DEFAULT '{}'::jsonb,
    present_fields text[] NOT NULL,
    generated_at timestamptz,
    imported_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source, person_id)
);
CREATE INDEX ix_directory_source_rows_person_id ON directory_source_rows (person_id);
CREATE TABLE directory_admin_edits (
    person_id varchar NOT NULL REFERENCES directory_people (id) ON DELETE CASCADE,
    field varchar NOT NULL,
    value jsonb,
    set_by varchar,
    set_at timestamptz NOT NULL DEFAULT now(),
    reason varchar(500),
    report_id varchar REFERENCES directory_corrections (id) ON DELETE SET NULL,
    PRIMARY KEY (person_id, field),
    CONSTRAINT ck_directory_admin_edits_field CHECK (field IN ('unit','manager_email','title','name','hidden'))
);
ALTER TABLE directory_sync_rows ADD COLUMN person_id varchar REFERENCES directory_people (id) ON DELETE SET NULL;
CREATE INDEX ix_directory_sync_rows_person_id ON directory_sync_rows (person_id);
ALTER TABLE org_sources
    ADD COLUMN rank integer,
    ADD COLUMN version integer NOT NULL DEFAULT 0,
    ADD COLUMN columns jsonb,
    ADD COLUMN stale_after_hours integer,
    ADD COLUMN mass_removal_threshold integer
"""


def _own(field: str) -> str:
    return f"(a.filled_from IS NULL OR NOT (a.filled_from ? '{field}'))"


_HAS_UNIT = (
    "((a.unit IS NOT NULL AND a.unit <> '') OR "
    "(a.unit_path IS NOT NULL AND a.unit_path <> '[]'::jsonb AND a.unit_path <> 'null'::jsonb))"
)

BACKFILL_PEOPLE = """
INSERT INTO directory_people (id, primary_email, user_id)
SELECT COALESCE(
           (SELECT st.value ->> 'id' FROM directory_downgrade_stash st WHERE st.field = 'person_id' AND st.key = e.email),
           replace(gen_random_uuid()::text, '-', '')),
       e.email,
       (SELECT u.id FROM users u WHERE lower(u.email) = e.email ORDER BY u.id LIMIT 1)
FROM (
    SELECT lower(email) AS email FROM user_org_attributes
    UNION
    SELECT lower(email) FROM directory_sync_rows
) e
WHERE e.email <> '';
INSERT INTO directory_identities (person_id, kind, value)
SELECT id, 'email', primary_email FROM directory_people
"""

BACKFILL_SOURCE_ROWS = f"""
INSERT INTO directory_source_rows (source, person_id, email, fields, present_fields, generated_at, imported_at)
SELECT a.source, p.id, a.email,
       jsonb_build_object(
           'unit', CASE WHEN {_own("unit")} THEN a.unit END,
           'unit_path', CASE WHEN {_own("unit")} THEN a.unit_path END,
           'manager_email', CASE WHEN {_own("manager_email")} THEN a.manager_email END,
           'title', CASE WHEN {_own("title")} THEN a.title END,
           'name', CASE WHEN {_own("name")} THEN a.name END
       ),
       array_remove(ARRAY[
           CASE WHEN {_own("unit")} AND {_HAS_UNIT} THEN 'unit' END,
           CASE WHEN {_own("manager_email")} AND a.manager_email IS NOT NULL AND a.manager_email <> ''
                THEN 'manager_email' END,
           CASE WHEN {_own("title")} AND a.title IS NOT NULL AND a.title <> '' THEN 'title' END,
           CASE WHEN {_own("name")} AND a.name IS NOT NULL AND a.name <> '' THEN 'name' END
       ]::text[], NULL),
       s.generated_at, s.imported_at
FROM user_org_attributes a
JOIN org_sources s ON s.source = a.source AND s.kind = 'import'
JOIN directory_people p ON lower(p.primary_email) = lower(a.email)
"""

BACKFILL_ADMIN_EDITS = """
INSERT INTO directory_admin_edits (person_id, field, value, set_by, set_at)
SELECT p.id, f.field, f.value, s.imported_by, a.updated_at
FROM user_org_attributes a
JOIN org_sources s ON s.source = a.source
JOIN directory_people p ON lower(p.primary_email) = lower(a.email)
CROSS JOIN LATERAL (VALUES
    ('unit',
     CASE WHEN a.unit IS NOT NULL OR a.unit_path IS NOT NULL
          THEN jsonb_build_object('unit', a.unit, 'unit_path', a.unit_path) END,
     a.filled_from ->> 'unit'),
    ('manager_email', to_jsonb(a.manager_email), a.filled_from ->> 'manager_email'),
    ('title', to_jsonb(a.title), a.filled_from ->> 'title'),
    ('name', to_jsonb(a.name), a.filled_from ->> 'name')
) AS f(field, value, provenance)
WHERE a.source = 'admin' AND f.value IS NOT NULL AND (f.provenance IS NULL OR f.provenance = 'admin')
ON CONFLICT (person_id, field) DO NOTHING;
INSERT INTO directory_admin_edits (person_id, field, value, set_by, set_at)
SELECT p.id, f.field, COALESCE(f.value, 'null'::jsonb), NULL, a.updated_at
FROM user_org_attributes a
JOIN directory_people p ON lower(p.primary_email) = lower(a.email)
CROSS JOIN LATERAL (VALUES
    ('unit', jsonb_build_object('unit', a.unit, 'unit_path', a.unit_path)),
    ('manager_email', to_jsonb(a.manager_email)),
    ('title', to_jsonb(a.title)),
    ('name', to_jsonb(a.name))
) AS f(field, value)
WHERE a.source <> 'admin' AND a.filled_from ->> f.field = 'admin'
ON CONFLICT (person_id, field) DO NOTHING
"""

BACKFILL_LINKS = """
UPDATE directory_sync_rows r SET person_id = p.id
FROM directory_people p WHERE lower(p.primary_email) = lower(r.email);
UPDATE org_sources o SET rank = r.n, version = 1
FROM (
    SELECT source, ROW_NUMBER() OVER (ORDER BY imported_at DESC, source) AS n
    FROM org_sources WHERE kind = 'import'
) r
WHERE o.source = r.source
"""

RECOUNT_SOURCES = """
UPDATE org_sources SET
    row_count = counts.total,
    matched_count = counts.matched,
    unmatched_count = counts.total - counts.matched
FROM (
    SELECT p.source, count(r.person_id) AS total,
           count(r.person_id) FILTER (
               WHERE EXISTS (SELECT 1 FROM users u WHERE lower(u.email) = r.email)
           ) AS matched
    FROM org_sources p LEFT JOIN directory_source_rows r ON r.source = p.source
    WHERE p.kind = 'import'
    GROUP BY p.source
) AS counts
WHERE org_sources.source = counts.source;
UPDATE org_sources SET
    row_count = counts.total,
    matched_count = counts.matched,
    unmatched_count = counts.total - counts.matched
FROM (
    SELECT count(*) AS total,
           count(*) FILTER (WHERE EXISTS (SELECT 1 FROM users u WHERE lower(u.email) = p.primary_email)) AS matched
    FROM directory_people p
    WHERE EXISTS (SELECT 1 FROM directory_admin_edits e WHERE e.person_id = p.id AND e.field <> 'hidden')
) AS counts
WHERE org_sources.source = 'admin'
"""

_EDIT_EMAIL = r"substring(s.key from '^(.*)\|[^|]*$')"
_EDIT_FIELD = r"substring(s.key from '[^|]*$')"
_ROW_EMAIL = r"substring(s.key from '[^|]*$')"
_ROW_SOURCE = r"substring(s.key from '^(.*)\|[^|]*$')"

RESTORE_FROM_STASH = rf"""
DO $$
BEGIN
    IF to_regclass('directory_downgrade_stash') IS NOT NULL THEN
        INSERT INTO directory_people (id, primary_email, user_id)
        SELECT COALESCE(
                   (SELECT st.value ->> 'id' FROM directory_downgrade_stash st
                    WHERE st.field = 'person_id' AND st.key = k.email),
                   replace(gen_random_uuid()::text, '-', '')),
               k.email,
               (SELECT u.id FROM users u WHERE lower(u.email) = k.email ORDER BY u.id LIMIT 1)
        FROM (
            SELECT DISTINCT lower({_EDIT_EMAIL}) AS email FROM directory_downgrade_stash s
            WHERE s.field = 'admin_edit'
            UNION
            SELECT DISTINCT lower({_ROW_EMAIL}) FROM directory_downgrade_stash s
            WHERE s.field = 'source_row'
            UNION
            SELECT DISTINCT s.key FROM directory_downgrade_stash s WHERE s.field = 'person_id'
        ) k
        WHERE k.email <> '' AND NOT EXISTS (SELECT 1 FROM directory_people p WHERE lower(p.primary_email) = k.email);
        INSERT INTO directory_identities (person_id, kind, value)
        SELECT p.id, 'email', p.primary_email FROM directory_people p
        WHERE NOT EXISTS (SELECT 1 FROM directory_identities i WHERE i.person_id = p.id)
        ON CONFLICT DO NOTHING;
        INSERT INTO directory_source_rows (source, person_id, email, fields, present_fields, generated_at, imported_at)
        SELECT {_ROW_SOURCE}, p.id, COALESCE(s.value ->> 'email', p.primary_email), s.value -> 'fields',
               ARRAY(SELECT jsonb_array_elements_text(s.value -> 'present_fields')),
               (s.value ->> 'generated_at')::timestamptz,
               COALESCE((s.value ->> 'imported_at')::timestamptz, now())
        FROM directory_downgrade_stash s
        JOIN directory_people p ON lower(p.primary_email) = lower({_ROW_EMAIL})
        JOIN org_sources o ON o.source = {_ROW_SOURCE} AND o.kind = 'import'
        WHERE s.field = 'source_row' AND o.imported_at = (s.value ->> 'source_imported_at')::timestamptz
        ON CONFLICT (source, person_id) DO UPDATE
        SET email = EXCLUDED.email, fields = EXCLUDED.fields, present_fields = EXCLUDED.present_fields,
            generated_at = EXCLUDED.generated_at, imported_at = EXCLUDED.imported_at;
        INSERT INTO directory_admin_edits (person_id, field, value, set_by, set_at, reason, report_id)
        SELECT p.id, {_EDIT_FIELD}, s.value -> 'value', s.value ->> 'set_by',
               COALESCE((s.value ->> 'set_at')::timestamptz, now()), s.value ->> 'reason',
               (SELECT c.id FROM directory_corrections c WHERE c.id = s.value ->> 'report_id')
        FROM directory_downgrade_stash s
        JOIN directory_people p ON lower(p.primary_email) = lower({_EDIT_EMAIL})
        WHERE s.field = 'admin_edit'
        ON CONFLICT (person_id, field) DO UPDATE
        SET value = EXCLUDED.value, set_by = EXCLUDED.set_by, set_at = EXCLUDED.set_at,
            reason = EXCLUDED.reason, report_id = EXCLUDED.report_id;
        UPDATE directory_people p
        SET status = COALESCE(s.value ->> 'status', p.status),
            departed_at = (s.value ->> 'departed_at')::timestamptz
        FROM directory_downgrade_stash s
        WHERE s.field = 'person_id' AND s.key = lower(p.primary_email);
        UPDATE org_sources o
        SET version = COALESCE((s.value ->> 'version')::integer, o.version),
            columns = NULLIF(s.value -> 'columns', 'null'::jsonb),
            stale_after_hours = (s.value ->> 'stale_after_hours')::integer,
            mass_removal_threshold = (s.value ->> 'mass_removal_threshold')::integer
        FROM directory_downgrade_stash s
        WHERE s.field = 'source_meta' AND s.key = o.source AND o.kind = 'import';
        UPDATE org_sources o SET rank = r.n
        FROM (
            SELECT o2.source,
                   ROW_NUMBER() OVER (
                       ORDER BY (m.key IS NOT NULL), (m.value ->> 'rank')::integer, o2.imported_at DESC, o2.source
                   ) AS n
            FROM org_sources o2
            LEFT JOIN directory_downgrade_stash m ON m.field = 'source_meta' AND m.key = o2.source
            WHERE o2.kind = 'import'
        ) r
        WHERE o.source = r.source;
        DELETE FROM directory_downgrade_stash WHERE field IN ('admin_edit', 'source_row', 'source_meta', 'person_id');
    END IF;
END $$
"""

DROP_STASH_IF_EMPTY = """
DO $$
BEGIN
    IF to_regclass('directory_downgrade_stash') IS NOT NULL THEN
        IF NOT EXISTS (SELECT 1 FROM directory_downgrade_stash) THEN
            DROP TABLE directory_downgrade_stash;
        END IF;
    END IF;
END $$
"""

STASH_DOWNGRADE = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM directory_admin_edits)
       OR EXISTS (SELECT 1 FROM directory_people)
       OR EXISTS (SELECT 1 FROM org_sources WHERE kind = 'import') THEN
        CREATE TABLE IF NOT EXISTS directory_downgrade_stash (
            field varchar NOT NULL, key varchar NOT NULL, value jsonb, PRIMARY KEY (field, key)
        );
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'admin_edit', p.primary_email || '|' || e.field,
               jsonb_build_object('value', e.value, 'set_by', e.set_by, 'set_at', e.set_at, 'reason', e.reason,
                                  'report_id', e.report_id)
        FROM directory_admin_edits e JOIN directory_people p ON p.id = e.person_id
        ON CONFLICT DO NOTHING;
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'source_row', r.source || '|' || p.primary_email,
               jsonb_build_object('email', r.email, 'fields', r.fields, 'present_fields', to_jsonb(r.present_fields),
                                  'generated_at', r.generated_at, 'imported_at', r.imported_at,
                                  'source_imported_at', o.imported_at)
        FROM directory_source_rows r
        JOIN directory_people p ON p.id = r.person_id
        JOIN org_sources o ON o.source = r.source
        ON CONFLICT DO NOTHING;
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'person_id', lower(p.primary_email),
               jsonb_build_object('id', p.id, 'status', p.status, 'departed_at', p.departed_at)
        FROM directory_people p
        ON CONFLICT DO NOTHING;
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'source_meta', source,
               jsonb_build_object('rank', rank, 'version', version, 'columns', columns,
                                  'stale_after_hours', stale_after_hours,
                                  'mass_removal_threshold', mass_removal_threshold)
        FROM org_sources WHERE kind = 'import'
        ON CONFLICT DO NOTHING;
    END IF;
END $$
"""

STASHED_EMAILS = rf"""
SELECT DISTINCT lower({_EDIT_EMAIL}) FROM directory_downgrade_stash s WHERE s.field = 'admin_edit'
UNION
SELECT DISTINCT lower({_ROW_EMAIL}) FROM directory_downgrade_stash s WHERE s.field = 'source_row'
UNION
SELECT DISTINCT s.key FROM directory_downgrade_stash s WHERE s.field = 'person_id'
"""

PIN_ADMIN_EDITS = """
UPDATE user_org_attributes a
SET filled_from = COALESCE(a.filled_from, '{}'::jsonb) || pins.pinned
FROM (
    SELECT lower(p.primary_email) AS email, jsonb_object_agg(e.field, 'admin') AS pinned
    FROM directory_admin_edits e JOIN directory_people p ON p.id = e.person_id
    WHERE e.field <> 'hidden'
    GROUP BY lower(p.primary_email)
) pins
WHERE pins.email = a.email
"""


def _run(script: str) -> None:
    for statement in script.split(";\n"):
        if statement.strip():
            op.execute(statement)


ENSURE_STASH = """
CREATE TABLE IF NOT EXISTS directory_downgrade_stash (
    field varchar NOT NULL, key varchar NOT NULL, value jsonb, PRIMARY KEY (field, key)
)
"""


_SYNC_FIELDS = ("unit", "manager_email", "title", "name")
_SYNC_SOURCES = ("sync:entra", "sync:okta", "sync:google")
_COLUMNS = ("unit", "unit_path", "manager_email", "title", "name")

_UPSERT_VISIBLE = """INSERT INTO user_org_attributes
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


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


def _unit_path_of(unit, unit_path):
    path = _json(unit_path)
    if isinstance(path, list):
        parts = [str(part) for part in path if part]
        if parts:
            return parts
    if isinstance(unit, str) and unit.strip():
        return [unit]
    return None


def _field_value(row, name):
    if name == "unit":
        path = _unit_path_of(row.get("unit"), row.get("unit_path"))
        return tuple(path) if path else None
    value = row.get(name)
    return value if value else None


def _columns_of(row, name):
    if name == "unit":
        return {"unit": row.get("unit"), "unit_path": row.get("unit_path")}
    return {name: row.get(name)}


def _edit_columns(name, value):
    if name == "unit":
        held = value if isinstance(value, dict) else {}
        return {"unit": held.get("unit"), "unit_path": held.get("unit_path")}
    return {name: value}


def _sync_precedence(row):
    source = row["source"]
    rank = _SYNC_SOURCES.index(source) if source in _SYNC_SOURCES else len(_SYNC_SOURCES)
    return (row.get("stale_since") is not None, rank)


def _load_contributions(conn, person_ids):
    """Load, per person, the admin edits, the import rows by source rank and the sync rows."""
    found = {
        r[0]: {"email": r[1], "edits": {}, "imports": [], "syncs": []}
        for r in conn.execute(
            sa.text("SELECT id, lower(primary_email) FROM directory_people WHERE id = ANY(:ids)"),
            {"ids": sorted(set(person_ids))},
        ).all()
    }
    for person_id, name, value in conn.execute(
        sa.text("SELECT person_id, field, value FROM directory_admin_edits WHERE person_id = ANY(:ids)"),
        {"ids": list(found)},
    ).all():
        found[person_id]["edits"][name] = value
    for r in conn.execute(
        sa.text(
            "SELECT r.person_id, r.source, r.fields, r.present_fields FROM directory_source_rows r "
            "JOIN org_sources o ON o.source = r.source WHERE r.person_id = ANY(:ids) "
            "ORDER BY o.rank NULLS LAST, r.source"
        ),
        {"ids": list(found)},
    ).all():
        found[r[0]]["imports"].append({"source": r[1], "fields": _json(r[2]) or {}, "present_fields": set(r[3] or ())})
    for r in (
        conn.execute(
            sa.text(
                "SELECT person_id, source, unit, unit_path, manager_email, title, name, stale_since "
                "FROM directory_sync_rows WHERE person_id = ANY(:ids)"
            ),
            {"ids": list(found)},
        )
        .mappings()
        .all()
    ):
        held = dict(r)
        held["unit_path"] = _json(held.get("unit_path"))
        found[held["person_id"]]["syncs"].append(held)
    for contribution in found.values():
        contribution["syncs"].sort(key=_sync_precedence)
    return found


def _resolve(contribution):
    edits = contribution["edits"]
    if edits.get("hidden"):
        return None
    edited = {name for name in edits if name != "hidden"}
    if contribution["imports"]:
        source = contribution["imports"][0]["source"]
    elif edited:
        source = "admin"
    elif contribution["syncs"]:
        source = contribution["syncs"][0]["source"]
    else:
        return None
    values = {}
    provenance = {}
    for name in _SYNC_FIELDS:
        chosen = None
        origin = None
        if name in edits:
            chosen, origin = _edit_columns(name, edits[name]), "admin"
        else:
            for held in contribution["imports"]:
                if name in held["present_fields"]:
                    chosen, origin = _columns_of(held["fields"], name), held["source"]
                    break
            if chosen is None or _field_value(chosen, name) is None:
                for held in contribution["syncs"]:
                    candidate = _columns_of(held, name)
                    if _field_value(candidate, name) is not None:
                        chosen, origin = candidate, held["source"]
                        break
        chosen = chosen or _columns_of({}, name)
        values.update(chosen)
        if origin == "admin" or (origin and origin != source and _field_value(chosen, name) is not None):
            provenance[name] = origin
    path = values.get("unit_path")
    return {
        "unit": values.get("unit") or None,
        "unit_path": list(path) if path else None,
        "manager_email": values.get("manager_email") or None,
        "title": values.get("title") or None,
        "name": values.get("name") or None,
        "source": source,
        "filled_from": provenance or None,
    }


def _rederive(bind, emails):
    """The directory's derive rule as of this revision, frozen so the migration does not follow later app changes.

    For each restored person the visible row in ``user_org_attributes`` is rebuilt per field: an admin edit wins,
    then the first import source by rank that speaks for the field, then directory sync for what is still empty.
    A hidden person has no visible row.
    """
    if not emails:
        return
    ids = [
        r[0]
        for r in bind.execute(
            sa.text("SELECT id FROM directory_people WHERE lower(primary_email) = ANY(:emails) ORDER BY id"),
            {"emails": emails},
        ).all()
    ]
    for start in range(0, len(ids), 500):
        contributions = _load_contributions(bind, ids[start : start + 500])
        if not contributions:
            continue
        wanted = sorted(c["email"] for c in contributions.values())
        visible = {
            r["email"]: dict(r)
            for r in bind.execute(
                sa.text(
                    "SELECT email, source, unit, unit_path, manager_email, title, name, filled_from "
                    "FROM user_org_attributes WHERE email = ANY(:emails) FOR UPDATE"
                ),
                {"emails": wanted},
            )
            .mappings()
            .all()
        }
        writes = []
        removals = []
        for contribution in sorted(contributions.values(), key=lambda c: c["email"]):
            email = contribution["email"]
            new = _resolve(contribution)
            old = visible.get(email)
            if new is None:
                if old is not None:
                    removals.append(email)
                continue
            if old is not None:
                old["unit_path"] = _json(old.get("unit_path"))
                old["filled_from"] = _json(old.get("filled_from"))
            before = old or {}
            fields = [f for f in _SYNC_FIELDS if _field_value(before, f) != _field_value(new, f)]
            raw_same = old is not None and all((old.get(c) or None) == (new.get(c) or None) for c in _COLUMNS)
            if (
                old is not None
                and not fields
                and raw_same
                and old["source"] == new["source"]
                and (old.get("filled_from") or None) == new["filled_from"]
            ):
                continue
            writes.append(
                {
                    "email": email,
                    "source": new["source"],
                    "unit": new["unit"],
                    "unit_path": json.dumps(new["unit_path"]) if new["unit_path"] else None,
                    "manager_email": new["manager_email"],
                    "title": new["title"],
                    "name": new["name"],
                    "filled_from": json.dumps(new["filled_from"]) if new["filled_from"] else None,
                    "touched": bool(fields) or old is None or old["source"] != new["source"],
                }
            )
        if removals:
            bind.execute(sa.text("DELETE FROM user_org_attributes WHERE email = ANY(:emails)"), {"emails": removals})
        if writes:
            if any(w["source"] == "admin" for w in writes):
                bind.execute(
                    sa.text(
                        "INSERT INTO org_sources "
                        "(source, generated_at, imported_at, row_count, matched_count, unmatched_count, kind) "
                        "VALUES ('admin', now(), now(), 0, 0, 0, 'admin') ON CONFLICT (source) DO NOTHING"
                    )
                )
            bind.execute(sa.text(_UPSERT_VISIBLE), writes)


def upgrade() -> None:
    bind = op.get_bind()
    op.execute(ENSURE_STASH)
    restored = [r[0] for r in bind.execute(sa.text(STASHED_EMAILS)).all() if r[0]]
    _run(CREATE_TABLES)
    for script in (BACKFILL_PEOPLE, BACKFILL_SOURCE_ROWS, BACKFILL_ADMIN_EDITS, BACKFILL_LINKS):
        _run(script)
    op.execute(RESTORE_FROM_STASH)
    _rederive(bind, restored)
    _run(RECOUNT_SOURCES)
    op.execute(DROP_STASH_IF_EMPTY)


def downgrade() -> None:
    op.execute(STASH_DOWNGRADE)
    op.execute(PIN_ADMIN_EDITS)
    op.execute("DROP INDEX IF EXISTS ix_directory_sync_rows_person_id")
    op.execute("ALTER TABLE directory_sync_rows DROP COLUMN person_id")
    op.execute("DROP TABLE directory_admin_edits")
    op.execute("DROP TABLE directory_source_rows")
    op.execute("DROP TABLE directory_identities")
    op.execute("DROP TABLE directory_people")
    op.execute(
        "ALTER TABLE org_sources DROP COLUMN mass_removal_threshold, DROP COLUMN stale_after_hours, "
        "DROP COLUMN columns, DROP COLUMN version, DROP COLUMN rank"
    )
