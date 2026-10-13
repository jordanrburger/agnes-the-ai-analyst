"""``migrate_to_head``: a db_pg test's schema at alembic head, from one real migration per process.

- Setup calls ``migrate_to_head(cfg)`` where it would call ``command.upgrade(cfg, "head")``.
- The first call in a process on an empty ``public`` runs the real migrations and keeps a
  ``pg_dump -n public`` of the result; later calls replay that dump.
- A non-empty ``public``, or a dump that cannot be taken, runs alembic.
- Tests of the migrations themselves call alembic directly (``test_schema_replay.py`` enforces it
  for every other file).

``reset_to_head(engine)`` is the cheaper way to start the NEXT test from head: once a schema at head
exists, keep it and put the data back to what the migrations left (empty tables plus their seed
rows) instead of dropping ``public`` and replaying the dump.

- ``_baseline`` is recorded by the first real migration of a process: a schema fingerprint, the table
  list, the seed rows and the sequence positions.
- A fingerprint that no longer matches (a test left DDL behind, dropped ``public``, or moved
  ``alembic_version``) falls back to drop + ``migrate_to_head``, which is what every test did before.
- A test that upgrades to an intermediate revision must not start from ``reset_to_head``; the
  ``pg_engine_at_head`` guard in ``test_schema_replay.py`` enforces it.
"""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

import sqlalchemy as sa
from alembic import command

logger = logging.getLogger(__name__)

_state: dict[str, str | bool | None] = {"dump": None, "disabled": False}

#: What ``reset_to_head`` restores: ``{"fingerprint", "tables", "seeds", "sequences"}``; ``None`` until
#: the first migration of the process has been recorded.
_baseline: dict | None = None

REPO_ROOT = Path(__file__).resolve().parents[2]

#: One md5 over everything a test could change in the ``public`` schema's structure. Names, not oids:
#: oids differ between a real migration and a replay of its dump, structure does not.
_FINGERPRINT_SQL = sa.text(
    """
    SELECT md5(concat_ws('#',
      (SELECT coalesce(string_agg(format('%s:%s', c.relname, c.relkind), ',' ORDER BY c.relname, c.relkind), '')
         FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace),
      (SELECT coalesce(string_agg(format('%s.%s:%s:%s:%s:%s', c.relname, a.attname, a.atttypid, a.atttypmod, a.attnotnull,
                                         coalesce(pg_get_expr(d.adbin, d.adrelid), '')),
                                  ',' ORDER BY c.relname, a.attnum), '')
         FROM pg_class c
         JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
         LEFT JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
        WHERE c.relnamespace = 'public'::regnamespace),
      (SELECT coalesce(string_agg(format('%s:%s:%s', conname, contype, pg_get_constraintdef(oid)), ',' ORDER BY conname, oid), '')
         FROM pg_constraint WHERE connamespace = 'public'::regnamespace),
      (SELECT coalesce(string_agg(indexdef, ',' ORDER BY indexname), '') FROM pg_indexes WHERE schemaname = 'public'),
      (SELECT coalesce(string_agg(format('%s:%s', p.proname, md5(p.prosrc)), ',' ORDER BY p.proname, p.oid), '')
         FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace),
      (SELECT coalesce(string_agg(pg_get_triggerdef(t.oid), ',' ORDER BY t.tgname, t.oid), '')
         FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
        WHERE c.relnamespace = 'public'::regnamespace AND NOT t.tgisinternal),
      (SELECT coalesce(string_agg(format('%s:%s', ty.typname, coalesce(e.enumlabel, '')), ',' ORDER BY ty.typname, e.enumsortorder), '')
         FROM pg_type ty LEFT JOIN pg_enum e ON e.enumtypid = ty.oid
        WHERE ty.typnamespace = 'public'::regnamespace AND ty.typtype IN ('e', 'd')),
      (SELECT coalesce(string_agg(version_num, ','), '') FROM public.alembic_version)
    ))
    """
)


def _pg_dump_bin() -> str:
    import pixeltable_pgserver

    return str(Path(pixeltable_pgserver.__file__).parent / "pginstall" / "bin" / "pg_dump")


def _public_is_empty(engine: sa.Engine) -> bool:
    with engine.connect() as conn:
        count = conn.execute(
            sa.text(
                "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public'"
            )
        ).scalar()
    return count == 0


def run_pg_dump(url: str, *args: str) -> str:
    """``pg_dump`` of ``url`` with ``args``; the password goes through ``PGPASSWORD``, not argv."""
    target = sa.engine.make_url(url).set(drivername="postgresql")
    env = dict(os.environ)
    if target.password:
        env["PGPASSWORD"] = str(target.password)
    return subprocess.run(
        [_pg_dump_bin(), *args, target.set(password=None).render_as_string(hide_password=False)],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout


def _take_dump(url: str) -> str:
    """``public`` as replayable SQL: psql meta-commands and ``CREATE SCHEMA public`` dropped."""
    out = run_pg_dump(url, "--no-owner", "--no-privileges", "-n", "public", "--inserts")
    return "\n".join(
        line for line in out.splitlines() if not line.startswith("\\") and line.strip() != "CREATE SCHEMA public;"
    )


def migrate_to_head(config) -> None:
    """Bring an empty ``public`` to alembic head: real migrations once, then the cached dump."""
    url = config.attributes.get("sqlalchemy.url")
    engine = sa.create_engine(str(url), poolclass=sa.pool.NullPool)
    try:
        was_empty = _public_is_empty(engine)
        if not (was_empty and not _state["disabled"] and _state["dump"] is not None and _baseline is not None):
            command.upgrade(config, "head")
            if was_empty:
                if _baseline is None:
                    _record_baseline(engine)
                if _state["dump"] is None and not _state["disabled"]:
                    _record_dump(url)
            return
        raw = engine.raw_connection()
        try:
            raw.cursor().execute(_state["dump"])
            raw.commit()
        finally:
            raw.close()
        # The replayed schema is head, but deparses CHECK predicates differently from the migrated one
        # the baseline was taken from: compare future resets against this one.
        with engine.connect() as conn:
            _baseline["fingerprint"] = _fingerprint(conn)
    finally:
        engine.dispose()


def _record_dump(url) -> None:
    """Keep a ``pg_dump`` of the schema just migrated; without ``pg_dump`` every upgrade runs alembic."""
    try:
        _state["dump"] = _take_dump(str(url))
    except (OSError, subprocess.CalledProcessError) as exc:
        logger.warning("pg_dump unavailable (%s); db_pg tests run every alembic upgrade", exc)
        _state["disabled"] = True


def drop_public(engine: sa.Engine) -> None:
    """Empty ``public``: what ``pg_engine`` hands a test, and what ``reset_to_head`` falls back to."""
    with engine.connect() as conn:
        conn.execute(sa.text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(sa.text("CREATE SCHEMA public"))
        conn.execute(sa.text("GRANT ALL ON SCHEMA public TO public"))
        conn.commit()


def _fingerprint(conn: sa.Connection) -> str | None:
    """Structure fingerprint of ``public``; ``None`` when it is empty or has no ``alembic_version``."""
    if conn.execute(sa.text("SELECT to_regclass('public.alembic_version')")).scalar() is None:
        return None
    return conn.execute(_FINGERPRINT_SQL).scalar()


def _user_tables(conn: sa.Connection) -> list[str]:
    return [
        row[0]
        for row in conn.execute(
            sa.text(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version' ORDER BY 1"
            )
        )
    ]


def dirty_tables(conn: sa.Connection, tables: list[str]) -> list[str]:
    """The ``tables`` that hold at least one row: one ``UNION ALL EXISTS`` statement, ~5 ms for the schema."""
    if not tables:
        return []
    probe = " UNION ALL ".join(f"SELECT '{name}' WHERE EXISTS (SELECT 1 FROM \"{name}\")" for name in tables)
    return [row[0] for row in conn.execute(sa.text(probe))]


def truncate_dirty(conn: sa.Connection, tables: list[str], *, restart_identity: bool = False) -> list[str]:
    """One ``TRUNCATE`` over the non-empty ``tables``; returns the names it emptied."""
    dirty = dirty_tables(conn, tables)
    if dirty:
        names = ", ".join(f'"{name}"' for name in dirty)
        conn.execute(sa.text(f"TRUNCATE TABLE {names}{' RESTART IDENTITY' if restart_identity else ''} CASCADE"))
    return dirty


def _sequences(conn: sa.Connection) -> dict[str, int | None]:
    return {
        row[0]: row[1]
        for row in conn.execute(
            sa.text(
                "SELECT format('%I.%I', schemaname, sequencename), last_value FROM pg_sequences WHERE schemaname = 'public'"
            )
        )
    }


def _seed_order(conn: sa.Connection, seeded: list[str]) -> list[str]:
    """``seeded`` with every table after the seeded tables it references (foreign keys)."""
    deps = {name: set() for name in seeded}
    for child, parent in conn.execute(
        sa.text(
            "SELECT conrelid::regclass::text, confrelid::regclass::text FROM pg_constraint "
            "WHERE contype = 'f' AND connamespace = 'public'::regnamespace"
        )
    ):
        child, parent = child.strip('"'), parent.strip('"')
        if child in deps and parent in deps and child != parent:
            deps[child].add(parent)
    ordered: list[str] = []
    while deps:
        ready = sorted(name for name, needs in deps.items() if needs <= set(ordered))
        if not ready:  # a cycle: insertion order cannot satisfy it, let the INSERT say so
            ready = sorted(deps)
        for name in ready:
            ordered.append(name)
            del deps[name]
    return ordered


def _record_baseline(engine: sa.Engine) -> None:
    """Remember the schema at head as it stands NOW: fingerprint, tables, seed rows, sequences."""
    global _baseline
    with engine.connect() as conn:
        tables = _user_tables(conn)
        seeds = []
        for name in _seed_order(conn, dirty_tables(conn, tables)):
            columns = [
                row[0]
                for row in conn.execute(
                    sa.text(
                        "SELECT quote_ident(attname) FROM pg_attribute WHERE attrelid = to_regclass(:t) "
                        "AND attnum > 0 AND NOT attisdropped AND attgenerated = '' ORDER BY attnum"
                    ),
                    {"t": f'public."{name}"'},
                )
            ]
            rows = conn.execute(
                sa.text(f"SELECT coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb)::text FROM \"{name}\" t")
            ).scalar()
            seeds.append((name, ", ".join(columns), rows))
        _baseline = {
            "fingerprint": _fingerprint(conn),
            "tables": tables,
            "seeds": seeds,
            "sequences": _sequences(conn),
        }


def _restore_data(conn: sa.Connection, baseline: dict) -> None:
    truncate_dirty(conn, baseline["tables"], restart_identity=True)
    for name, columns, rows in baseline["seeds"]:
        conn.execute(
            sa.text(
                f'INSERT INTO "{name}" ({columns}) SELECT {columns} FROM jsonb_populate_recordset(NULL::"{name}", CAST(:rows AS jsonb))'
            ),
            {"rows": rows},
        )
    current = _sequences(conn)
    for sequence, last_value in baseline["sequences"].items():
        if current.get(sequence) == last_value:
            continue
        if last_value is None:  # never called: back to "next value is start_value"
            conn.execute(
                sa.text(
                    "SELECT setval(CAST(:s AS regclass), seqstart, false) FROM pg_sequence WHERE seqrelid = CAST(:s AS regclass)"
                ),
                {"s": sequence},
            )
        else:
            conn.execute(sa.text("SELECT setval(CAST(:s AS regclass), :v, true)"), {"s": sequence, "v": last_value})


def _head_config(engine: sa.Engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(engine.url)
    return cfg


def is_at_head(engine: sa.Engine) -> bool:
    """``public`` already has the structure ``reset_to_head`` would leave (false before the first migration)."""
    if _baseline is None:
        return False
    with engine.connect() as conn:
        return _fingerprint(conn) == _baseline["fingerprint"]


def reset_to_head(engine: sa.Engine) -> bool:
    """Leave ``public`` at alembic head with the data the migrations seed; ``True`` when it was reused.

    - Structure unchanged since the baseline: truncate the non-empty tables, re-insert the seeds and
      put the sequences back. No DDL.
    - Anything else (no baseline yet, ``public`` dropped, DDL a test left behind): drop ``public`` and
      ``migrate_to_head``, then re-record the fingerprint, because a replayed dump deparses CHECK
      predicates differently from the migration that produced the baseline.
    """
    global _baseline
    if _baseline is not None:
        with engine.begin() as conn:
            if _fingerprint(conn) == _baseline["fingerprint"]:
                _restore_data(conn, _baseline)
                return True
    drop_public(engine)
    migrate_to_head(_head_config(engine))
    if _baseline is not None:
        with engine.connect() as conn:
            _baseline["fingerprint"] = _fingerprint(conn)
    return False
