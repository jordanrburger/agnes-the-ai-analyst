from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.timeout(400)

REPO_ROOT = Path(__file__).resolve().parents[2]

RELEASE_HEAD = "0698_agent_flags"
LIFTED = "0708_drop_data_app_signals"
MAIN_BEFORE = "0707_chat_message_copied_from"
SIGNAL_TABLES = ("data_app_signals", "data_app_signal_follows", "data_app_signal_reports")
MAIN_LINE_TABLES = ("user_agent_admin_tools", "data_app_screenshots", "app_menu_sections", "agent_flags")


def _cfg(url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = url
    return cfg


def _head() -> str:
    from alembic.script import ScriptDirectory

    heads = ScriptDirectory.from_config(_cfg("postgresql://unused")).get_heads()
    assert len(heads) == 1
    return heads[0]


def _versions(engine) -> set[str]:
    import sqlalchemy as sa

    with engine.connect() as conn:
        return {row[0] for row in conn.execute(sa.text("SELECT version_num FROM alembic_version"))}


def _assert_at_head_without_signals(engine) -> None:
    import sqlalchemy as sa

    for table in SIGNAL_TABLES:
        assert not sa.inspect(engine).has_table(table), table
    for table in MAIN_LINE_TABLES:
        assert sa.inspect(engine).has_table(table), table
    assert _versions(engine) == {_head()}


def test_patch_first_order_still_runs_the_main_line_after_the_drop(pg_engine):
    import sqlalchemy as sa
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, RELEASE_HEAD)
    command.upgrade(cfg, LIFTED)
    assert _versions(pg_engine) == {LIFTED}
    assert not sa.inspect(pg_engine).has_table("data_app_signals")
    assert not sa.inspect(pg_engine).has_table("data_app_screenshots")

    command.upgrade(cfg, "heads")

    _assert_at_head_without_signals(pg_engine)


def test_main_line_first_order_drops_the_signal_tables_and_their_notifications(pg_engine):
    import sqlalchemy as sa
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, MAIN_BEFORE)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u1', 'u1@example.com')"))
        conn.execute(
            sa.text(
                "INSERT INTO notifications (id, user_id, kind, title, event_key) "
                "VALUES ('n1', 'u1', 'data_app_signal', 'Signal', 'k1'), ('n2', 'u1', 'other', 'Kept', 'k2')"
            )
        )

    command.upgrade(cfg, "heads")

    _assert_at_head_without_signals(pg_engine)
    with pg_engine.connect() as conn:
        assert [row[0] for row in conn.execute(sa.text("SELECT id FROM notifications ORDER BY id"))] == ["n2"]


def test_a_database_restamped_to_the_two_revisions_upgrades_to_the_merge_head(pg_engine):
    import sqlalchemy as sa
    from alembic import command
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, MAIN_BEFORE)
    script = ScriptDirectory.from_config(cfg)
    with pg_engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            script.get_revision(LIFTED).module.upgrade()
        conn.execute(sa.text("DELETE FROM alembic_version"))
        conn.execute(
            sa.text("INSERT INTO alembic_version VALUES (:a), (:b)"),
            {"a": MAIN_BEFORE, "b": LIFTED},
        )

    command.upgrade(cfg, "heads")

    _assert_at_head_without_signals(pg_engine)


@pytest.fixture
def pg_under_app(pg_engine, monkeypatch):
    from src import db_pg

    monkeypatch.setenv("DATABASE_URL", str(pg_engine.url))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    db_pg.dispose()
    yield pg_engine
    db_pg.dispose()


@pytest.mark.parametrize(
    ("stranded", "base"),
    [
        ("0707_drop_data_app_signals", "0706_data_app_screenshots"),
        ("0696_drop_data_app_signals", "0695_absences_view_one_account"),
        ("0708_merge_drop_signals_lift", "0707_chat_message_copied_from"),
    ],
)
def test_a_database_stamped_at_an_old_drop_signals_id_is_repaired_to_head(pg_under_app, stranded, base):
    import sqlalchemy as sa
    from alembic import command
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from src.db_pg import ensure_pg_at_head

    cfg = _cfg(str(pg_under_app.url))
    command.upgrade(cfg, base)
    script = ScriptDirectory.from_config(cfg)
    with pg_under_app.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            script.get_revision(LIFTED).module.upgrade()
        conn.execute(sa.text("UPDATE alembic_version SET version_num = :v"), {"v": stranded})

    ensure_pg_at_head()

    _assert_at_head_without_signals(pg_under_app)
