from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.timeout(400)

REPO_ROOT = Path(__file__).resolve().parents[2]

RELEASE_HEAD = "0701_app_menu_sections"
LIFTED = "0698_agent_flags"
ADMIN_TOOLS = "0696_user_agent_admin_tools"
TABLES = ("agent_flags", "user_agent_admin_tools", "app_menu_sections")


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


def _assert_at_head_with_every_table(engine) -> None:
    import sqlalchemy as sa

    for table in TABLES:
        assert sa.inspect(engine).has_table(table), table
    assert _versions(engine) == {_head()}


def test_patch_first_order_still_runs_the_admin_tools_migration(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, RELEASE_HEAD)
    command.upgrade(cfg, LIFTED)
    assert _versions(pg_engine) == {LIFTED}
    import sqlalchemy as sa

    assert not sa.inspect(pg_engine).has_table("user_agent_admin_tools")

    command.upgrade(cfg, "heads")
    _assert_at_head_with_every_table(pg_engine)


def test_main_line_first_order_runs_the_lifted_revision_without_failing(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, ADMIN_TOOLS)
    command.upgrade(cfg, "heads")
    _assert_at_head_with_every_table(pg_engine)


def test_a_database_that_already_has_the_agent_flags_table_upgrades_without_failing(pg_engine):
    import sqlalchemy as sa
    from alembic import command
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, ADMIN_TOOLS)
    script = ScriptDirectory.from_config(cfg)
    with pg_engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            script.get_revision(LIFTED).module.upgrade()
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u1', 'u1@example.com')"))
        conn.execute(
            sa.text(
                "INSERT INTO agent_flags (id, agent_id, flag_key, kind, title, recipient_user_id, raised_for_user_id) "
                "VALUES ('f1', 'agent-1', 'k1', 'finding', 'Check this', 'u1', 'u1')"
            )
        )

    command.upgrade(cfg, "heads")

    _assert_at_head_with_every_table(pg_engine)
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT title FROM agent_flags WHERE id = 'f1'")).scalar() == "Check this"


def test_the_lifted_migration_can_be_exported_as_sql_without_a_database():
    import io

    from alembic import command

    buffer = io.StringIO()
    cfg = _cfg("postgresql://unused")
    cfg.output_buffer = buffer
    command.upgrade(cfg, f"{RELEASE_HEAD}:{LIFTED}", sql=True)

    assert "CREATE TABLE agent_flags" in buffer.getvalue()


def test_a_main_database_stamped_before_the_lift_gets_the_app_menu_table(pg_engine):
    import sqlalchemy as sa
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, "0700_clear_false_outside_marks")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DROP TABLE app_menu_sections"))

    command.upgrade(cfg, "heads")

    _assert_at_head_with_every_table(pg_engine)


def test_a_database_restamped_to_the_two_revisions_upgrades_to_head_and_keeps_its_rows(pg_engine):
    import sqlalchemy as sa
    from alembic import command
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, ADMIN_TOOLS)
    command.upgrade(cfg, "0697_passthrough_tool_names")
    assert _versions(pg_engine) == {ADMIN_TOOLS, "0697_passthrough_tool_names"}
    script = ScriptDirectory.from_config(cfg)
    with pg_engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            script.get_revision(LIFTED).module.upgrade()
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u1', 'u1@example.com')"))
        conn.execute(
            sa.text(
                "INSERT INTO agent_flags (id, agent_id, flag_key, kind, title, recipient_user_id, raised_for_user_id) "
                "VALUES ('f1', 'agent-1', 'k1', 'finding', 'Check this', 'u1', 'u1')"
            )
        )

    command.upgrade(cfg, "heads")

    _assert_at_head_with_every_table(pg_engine)
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT title FROM agent_flags WHERE id = 'f1'")).scalar() == "Check this"


def test_the_ensure_revision_exports_as_idempotent_sql():
    import io

    from alembic import command

    buffer = io.StringIO()
    cfg = _cfg("postgresql://unused")
    cfg.output_buffer = buffer
    command.upgrade(cfg, "0700_clear_false_outside_marks:0700_ensure_app_menu_sections", sql=True)

    assert "CREATE TABLE IF NOT EXISTS app_menu_sections" in buffer.getvalue()
