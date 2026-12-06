from __future__ import annotations

import importlib
import re
import threading
import time
import types
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa

import src.db_pg as db_pg
from scripts import debug_access
from tests.db_pg._schema_replay import url_string

REPO_ROOT = Path(__file__).resolve().parents[2]
ROLE = "agnes_debug_ro"
HIDDEN_COLUMN_RE = re.compile(
    r"token|secret|password|credential|email|payload|principal|chunk|embedding|title|path|filename|url|link|query$"
)


@pytest.fixture
def migrated(pg_engine) -> sa.Engine:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = url_string(pg_engine)
    command.upgrade(cfg, "heads")
    return pg_engine


@pytest.fixture
def run_script(migrated, monkeypatch, capsys):
    monkeypatch.setenv("AGNES_DB_URL", url_string(migrated))
    db_pg.dispose()

    def run(*args: str) -> str:
        assert debug_access.main(list(args)) == 0
        return capsys.readouterr().out

    yield run
    db_pg.dispose()


def _scalars(engine: sa.Engine, sql: str, **params) -> list:
    with engine.connect() as conn:
        return [row[0] for row in conn.execute(sa.text(sql), params)]


def test_role_has_no_direct_table_access_and_views_hide_content(migrated):
    tables = _scalars(migrated, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    assert tables
    assert (
        _scalars(
            migrated,
            "SELECT t FROM unnest(CAST(:tables AS text[])) AS t "
            "WHERE has_table_privilege(:role, format('public.%I', t), 'SELECT')",
            tables=tables,
            role=ROLE,
        )
        == []
    )
    assert (
        _scalars(
            migrated,
            "SELECT viewname FROM pg_views WHERE schemaname = 'agnes_debug' "
            "AND NOT has_table_privilege(:role, format('%I.%I', schemaname, viewname), 'SELECT')",
            role=ROLE,
        )
        == []
    )
    columns = _scalars(
        migrated, "SELECT column_name FROM information_schema.columns WHERE table_schema = 'agnes_debug'"
    )
    assert columns
    assert [c for c in columns if HIDDEN_COLUMN_RE.search(c)] == []


def test_login_reads_reduced_views_only(migrated, run_script):
    with migrated.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO jobs (id, kind, payload_json, status, error, created_at) VALUES "
                '(\'j1\', \'sp-content-delta\', \'{"result": {"drive_id": "nested"}, "connection_id": "c1", "drive_id": "d1", "path": "Private/Name.xlsx"}\', '
                "'failed', 'psycopg.errors.QueryCanceled: INSERT INTO corpus_chunks (text) VALUES (''secret'')', now()), "
                "('j2', 'x', 'not json', 'done', 'Customer_File.xlsx could not be read', now()), "
                '(\'j3\', \'x\', \'{"connection_id": {"inner": "private"}, "drive_id": ["private"]}\', \'done\', NULL, now())'
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO sp_drives (connection_id, drive_id, site_id, web_url, content_cursor, requested_gen, "
                "content_completed_gen, walk_error, walk_stats) VALUES ('c1', 'd1', 's1', 'https://x/Customer', "
                "'https://graph/delta?token=SECRET', 10, 3, 'RuntimeError: failed on /Customer Folder', "
                '\'{"files": 5, "Customer X": 3, "ok": true}\')'
            )
        )
    out = run_script("grant", "--name", "tester")
    login = re.search(r"^login:\s+(\S+)", out, re.M).group(1)
    password = re.search(r"^password:\s+(\S+)", out, re.M).group(1)
    engine = sa.create_engine(migrated.url.set(username=login, password=password))
    try:
        with engine.connect() as conn:
            jobs = conn.execute(
                sa.text("SELECT id, connection_id, drive_id, error_class FROM agnes_debug.jobs ORDER BY id")
            ).all()
            drive = conn.execute(
                sa.text(
                    "SELECT content_backlog, walk_error_class, content_cursor_fp, walk_stats FROM agnes_debug.sp_drives"
                )
            ).one()
            assert conn.execute(sa.text("SHOW default_transaction_read_only")).scalar() == "on"
        assert jobs == [
            ("j1", "c1", "d1", "psycopg.errors.QueryCanceled"),
            ("j2", None, None, "other"),
            ("j3", None, None, None),
        ]
        assert drive[0] == 7
        assert drive[1] == "RuntimeError"
        assert re.fullmatch(r"[0-9a-f]{10}", drive[2])
        assert drive[3] == {"files": 5, "ok": True}
        for statement in (
            "SELECT 1 FROM public.jobs",
            "SELECT 1 FROM public.corpus_chunks",
            "INSERT INTO agnes_debug.jobs (id) VALUES ('x')",
            "CREATE TABLE public.debug_probe (x int)",
        ):
            with engine.connect() as conn, pytest.raises(sa.exc.DBAPIError):
                conn.execute(sa.text(statement))
    finally:
        engine.dispose()

    run_script("revoke", login)
    assert _scalars(migrated, "SELECT rolname FROM pg_roles WHERE rolname = :n", n=login) == []


def _lose_role_race(engine: sa.Engine, loser: sa.Connection, role: str, migrate) -> None:
    outcome: list[BaseException | None] = []
    loser_pid = loser.execute(sa.text("SELECT pg_backend_pid()")).scalar()

    def run() -> None:
        try:
            migrate()
            outcome.append(None)
        except BaseException as exc:
            outcome.append(exc)

    with engine.connect() as winner:
        winner.begin()
        winner.execute(sa.text(f"CREATE ROLE {role} NOLOGIN"))
        thread = threading.Thread(target=run)
        thread.start()
        deadline = time.monotonic() + 30
        with engine.connect() as monitor:
            while not monitor.execute(
                sa.text("SELECT 1 FROM pg_stat_activity WHERE pid = :p AND wait_event_type = 'Lock'"),
                {"p": loser_pid},
            ).scalar():
                assert time.monotonic() < deadline and thread.is_alive()
                time.sleep(0.05)
        winner.commit()
    thread.join(30)
    assert outcome == [None]


def test_a_migration_that_loses_the_role_race_still_grants(pg_engine_at_head, monkeypatch):
    migration = importlib.import_module("migrations.versions.0555_debug_ro_role")
    suffix = uuid.uuid4().hex[:8]
    first, second = f"agnes_debug_ro_{suffix}_a", f"agnes_debug_ro_{suffix}_b"
    try:
        with pg_engine_at_head.connect() as loser:
            loser.begin()
            monkeypatch.setattr(migration, "op", types.SimpleNamespace(execute=lambda sql: loser.execute(sa.text(sql))))
            first_statement = migration._CREATE_ROLE_AND_GRANT.replace(ROLE, first)
            _lose_role_race(pg_engine_at_head, loser, first, lambda: migration.op.execute(first_statement))
            loser.execute(sa.text("DROP SCHEMA agnes_debug CASCADE"))
            monkeypatch.setattr(
                migration, "_CREATE_ROLE_AND_GRANT", migration._CREATE_ROLE_AND_GRANT.replace(ROLE, second)
            )
            _lose_role_race(pg_engine_at_head, loser, second, migration.upgrade)
            loser.commit()
        assert _scalars(
            pg_engine_at_head,
            "SELECT has_schema_privilege(:r, 'agnes_debug', 'USAGE') AND has_table_privilege(:r, 'agnes_debug.jobs', 'SELECT')",
            r=second,
        ) == [True]
    finally:
        with pg_engine_at_head.begin() as conn:
            for role in (first, second):
                if conn.execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar():
                    conn.execute(sa.text(f"DROP OWNED BY {role}"))
                    conn.execute(sa.text(f"DROP ROLE {role}"))
