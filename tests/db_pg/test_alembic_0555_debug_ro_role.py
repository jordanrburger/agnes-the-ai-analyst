from __future__ import annotations

import re
from pathlib import Path

import pytest
import sqlalchemy as sa

from scripts import debug_access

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
    cfg.attributes["sqlalchemy.url"] = pg_engine.url.render_as_string(hide_password=False)
    command.upgrade(cfg, "head")
    return pg_engine


def _scalars(engine: sa.Engine, sql: str, **params) -> list:
    with engine.connect() as conn:
        return [row[0] for row in conn.execute(sa.text(sql), params)]


def _grant(monkeypatch, capsys, engine: sa.Engine, *args: str) -> tuple[str, str]:
    monkeypatch.setenv("DATABASE_URL", engine.url.render_as_string(hide_password=False))
    assert debug_access.main(["grant", "--name", "tester", *args]) == 0
    out = capsys.readouterr().out
    login = re.search(r"^login:\s+(\S+)", out, re.M).group(1)
    password = re.search(r"^password:\s+(\S+)", out, re.M).group(1)
    return login, password


def _as_login(engine: sa.Engine, login: str, password: str) -> sa.Engine:
    return sa.create_engine(engine.url.set(username=login, password=password))


def test_role_has_no_direct_table_access_and_views_hide_content(migrated):
    tables = _scalars(migrated, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    assert tables
    readable = _scalars(
        migrated,
        "SELECT t FROM unnest(CAST(:tables AS text[])) AS t WHERE has_table_privilege(:role, format('public.%I', t), 'SELECT')",
        tables=tables,
        role=ROLE,
    )
    assert readable == []

    views = _scalars(migrated, "SELECT viewname FROM pg_views WHERE schemaname = 'agnes_debug'")
    assert views
    for view in views:
        assert _scalars(
            migrated,
            "SELECT has_table_privilege(:role, format('agnes_debug.%I', CAST(:v AS text)), 'SELECT')",
            role=ROLE,
            v=view,
        ) == [True]
    columns = _scalars(
        migrated,
        "SELECT column_name FROM information_schema.columns WHERE table_schema = 'agnes_debug'",
    )
    assert [c for c in columns if HIDDEN_COLUMN_RE.search(c)] == []


def test_login_reads_views_only_and_extra_grant_dies_with_the_login(migrated, monkeypatch, capsys):
    login, password = _grant(monkeypatch, capsys, migrated, "--extra", "sync_state", "--reason", "contract test")
    engine = _as_login(migrated, login, password)
    try:
        with engine.connect() as conn:
            assert conn.execute(sa.text("SELECT count(*) FROM agnes_debug.jobs")).scalar() == 0
            assert conn.execute(sa.text("SELECT count(*) FROM public.sync_state")).scalar() == 0
            assert conn.execute(sa.text("SHOW default_transaction_read_only")).scalar() == "on"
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

    assert debug_access.main(["revoke", login]) == 0
    assert _scalars(migrated, "SELECT rolname FROM pg_roles WHERE rolname = :n", n=login) == []

    for extra in ("chat_messages", "corpus_chunks", "system_secrets", "personal_access_tokens", "users"):
        with pytest.raises(SystemExit):
            debug_access.main(["grant", "--name", "tester", "--extra", extra, "--reason", "x"])
    assert _scalars(migrated, "SELECT rolname FROM pg_roles WHERE rolname LIKE 'dbg\\_tester%'") == []
