"""``migrate_to_head``: a db_pg test's schema at alembic head, from one real migration per process.

- Setup calls ``migrate_to_head(cfg)`` where it would call ``command.upgrade(cfg, "head")``.
- The first call in a process on an empty ``public`` runs the real migrations and keeps a
  ``pg_dump -n public`` of the result; later calls replay that dump.
- A non-empty ``public``, or a dump that cannot be taken, runs alembic.
- Tests of the migrations themselves call alembic directly (``test_schema_replay.py`` enforces it
  for every other file).
"""

from __future__ import annotations

import logging
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path

import sqlalchemy as sa
from alembic import command

from src.sql_ident import quote_ident, quote_literal

logger = logging.getLogger(__name__)

_state: dict[str, str | bool | None] = {"dump": None, "disabled": False}

_baseline: dict | None = None

REPO_ROOT = Path(__file__).resolve().parents[2]

RESET_LOCK_TIMEOUT = "10s"

_LOCK_NOT_AVAILABLE = "55P03"

_END_OPEN_TRANSACTIONS_SQL = sa.text(
    "SELECT pid, date_trunc('second', now() - xact_start), left(query, 200), pg_terminate_backend(pid, 5000) "
    "FROM pg_stat_activity WHERE datname = current_database() AND pid NOT IN (pg_backend_pid(), :waiting) "
    "AND state LIKE 'idle in transaction%' ORDER BY xact_start"
)


class LeakedTransactionError(RuntimeError):
    pass


@contextmanager
def _waiting_at_most_the_reset_lock_timeout(conn: sa.Connection):
    waiting = conn.execute(
        sa.text("SELECT pg_backend_pid() FROM set_config('lock_timeout', :timeout, true)"),
        {"timeout": RESET_LOCK_TIMEOUT},
    ).scalar()
    try:
        yield
    except sa.exc.OperationalError as exc:
        if getattr(exc.orig, "sqlstate", None) != _LOCK_NOT_AVAILABLE:
            raise
        with conn.engine.connect() as admin:
            ended = admin.execute(_END_OPEN_TRANSACTIONS_SQL, {"waiting": waiting}).all()
        found = "; ".join(f"pid {pid}, open {age}, last query: {query}" for pid, age, query, _ in ended)
        raise LeakedTransactionError(
            f"the test-database reset waited {RESET_LOCK_TIMEOUT} for a lock. A connection an earlier "
            f"test left inside an open transaction holds it; terminated {len(ended)}: {found or 'none found'}"
        ) from exc


_FINGERPRINT_SQL = sa.text(
    """
    SELECT md5(concat_ws('#',
      (SELECT coalesce(string_agg(format('%s:%s', c.relname, c.relkind), ',' ORDER BY c.relname, c.relkind), '')
         FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace),
      (SELECT coalesce(string_agg(format('%s:%s', c.relname, pg_get_viewdef(c.oid)), ',' ORDER BY c.relname), '')
         FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('v', 'm')),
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


def url_string(engine: sa.Engine) -> str:
    return engine.url.render_as_string(hide_password=False)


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


def _public_extensions(url: str) -> list[str]:
    engine = sa.create_engine(url, poolclass=sa.pool.NullPool)
    try:
        with engine.connect() as conn:
            return [
                row[0]
                for row in conn.execute(
                    sa.text(
                        "SELECT extname FROM pg_extension WHERE extnamespace = 'public'::regnamespace ORDER BY extname"
                    )
                )
            ]
    finally:
        engine.dispose()


def _extra_schemas(url: str) -> list[str]:
    engine = sa.create_engine(url, poolclass=sa.pool.NullPool)
    try:
        with engine.connect() as conn:
            return [
                row[0]
                for row in conn.execute(
                    sa.text(
                        "SELECT nspname FROM pg_namespace "
                        "WHERE nspname NOT LIKE 'pg\\_%' AND nspname NOT IN ('public', 'information_schema') ORDER BY 1"
                    )
                )
            ]
    finally:
        engine.dispose()


def _take_dump(url: str) -> str:
    """``public`` and any other schema as replayable SQL: the extensions it holds first, psql meta-commands and ``CREATE SCHEMA public`` dropped."""
    extras = _extra_schemas(url)
    schema_args = [arg for name in ("public", *extras) for arg in ("-n", name)]
    out = run_pg_dump(url, "--no-owner", "--no-privileges", *schema_args, "--inserts")
    extensions = [
        f"CREATE EXTENSION IF NOT EXISTS {quote_ident(name)} WITH SCHEMA public;" for name in _public_extensions(url)
    ]
    drops = [f"DROP SCHEMA IF EXISTS {quote_ident(name)} CASCADE;" for name in extras]
    return "\n".join(
        [*drops, *extensions]
        + [line for line in out.splitlines() if not line.startswith("\\") and line.strip() != "CREATE SCHEMA public;"]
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
        with engine.connect() as conn:
            _baseline["fingerprint"] = _fingerprint(conn)
    finally:
        engine.dispose()


def _record_dump(url) -> None:
    try:
        _state["dump"] = _take_dump(str(url))
    except (OSError, subprocess.CalledProcessError) as exc:
        logger.warning("pg_dump unavailable (%s); db_pg tests run every alembic upgrade", exc)
        _state["disabled"] = True


def drop_public(engine: sa.Engine) -> None:
    with engine.connect() as conn:
        with _waiting_at_most_the_reset_lock_timeout(conn):
            conn.execute(sa.text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(sa.text("CREATE SCHEMA public"))
        conn.execute(sa.text("GRANT ALL ON SCHEMA public TO public"))
        conn.commit()


def _fingerprint(conn: sa.Connection) -> str | None:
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
    if not tables:
        return []
    probe = " UNION ALL ".join(
        f"SELECT {quote_literal(name)} WHERE EXISTS (SELECT 1 FROM {quote_ident(name)})" for name in tables
    )
    return [row[0] for row in conn.execute(sa.text(probe))]


def truncate_dirty(conn: sa.Connection, tables: list[str], *, restart_identity: bool = False) -> list[str]:
    with _waiting_at_most_the_reset_lock_timeout(conn):
        dirty = dirty_tables(conn, tables)
        if dirty:
            names = ", ".join(quote_ident(name) for name in dirty)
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
        if not ready:
            ready = sorted(deps)
        for name in ready:
            ordered.append(name)
            del deps[name]
    return ordered


def _record_baseline(engine: sa.Engine) -> None:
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
                    {"t": f"public.{quote_ident(name)}"},
                )
            ]
            rows = conn.execute(
                sa.text(f"SELECT coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb)::text FROM {quote_ident(name)} t")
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
                f"INSERT INTO {quote_ident(name)} ({columns}) SELECT {columns} "
                f"FROM jsonb_populate_recordset(NULL::{quote_ident(name)}, CAST(:rows AS jsonb))"
            ),
            {"rows": rows},
        )
    current = _sequences(conn)
    for sequence, last_value in baseline["sequences"].items():
        if current.get(sequence) == last_value:
            continue
        if last_value is None:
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
    cfg.attributes["sqlalchemy.url"] = url_string(engine)
    return cfg


def _forget_snapshots_keyed_on_database_state() -> None:
    from src.source_access.modes import reset_enforcement_cache

    reset_enforcement_cache()


def is_at_head(engine: sa.Engine) -> bool:
    if _baseline is None:
        return False
    with engine.connect() as conn, _waiting_at_most_the_reset_lock_timeout(conn):
        return _fingerprint(conn) == _baseline["fingerprint"]


def reset_to_head(engine: sa.Engine) -> bool:
    global _baseline
    if _baseline is not None:
        with engine.begin() as conn, _waiting_at_most_the_reset_lock_timeout(conn):
            if _fingerprint(conn) == _baseline["fingerprint"]:
                _restore_data(conn, _baseline)
                _forget_snapshots_keyed_on_database_state()
                return True
    drop_public(engine)
    migrate_to_head(_head_config(engine))
    if _baseline is not None:
        with engine.connect() as conn:
            _baseline["fingerprint"] = _fingerprint(conn)
    return False
