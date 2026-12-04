from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.timeout(400)

REPO_ROOT = Path(__file__).resolve().parents[2]

RELEASE_HEAD = "0692_session_claude_account"
MAIN_BEFORE = "0700_clear_false_outside_marks"
LIFTED_PASSTHROUGH = "0697_passthrough_tool_names"
LIFTED = "0701_app_menu_sections"


def _cfg(url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = url
    return cfg


def _heads() -> set[str]:
    from alembic.script import ScriptDirectory

    return set(ScriptDirectory.from_config(_cfg("postgresql://unused")).revision_map._real_heads)


@pytest.fixture
def pg_under_app(pg_engine, monkeypatch):
    from src import db_pg

    monkeypatch.setenv("DATABASE_URL", str(pg_engine.url))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    db_pg.dispose()
    yield pg_engine
    db_pg.dispose()


def _versions(engine) -> set[str]:
    import sqlalchemy as sa

    with engine.connect() as conn:
        return {row[0] for row in conn.execute(sa.text("SELECT version_num FROM alembic_version"))}


def _assert_at_head_with_menu_table(engine) -> None:
    import sqlalchemy as sa

    assert sa.inspect(engine).has_table("app_menu_sections")
    assert sa.inspect(engine).has_table("agent_flags")
    assert _versions(engine) == _heads()


def test_patch_first_order_reaches_the_same_schema(pg_under_app):
    import sqlalchemy as sa
    from alembic import command

    cfg = _cfg(str(pg_under_app.url))
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(cfg)
    patch_line = [rev.revision for rev in script.iterate_revisions(LIFTED, RELEASE_HEAD)]
    assert patch_line == [LIFTED, LIFTED_PASSTHROUGH]

    command.upgrade(cfg, RELEASE_HEAD)
    command.upgrade(cfg, LIFTED_PASSTHROUGH)
    assert _versions(pg_under_app) == {LIFTED_PASSTHROUGH}
    command.upgrade(cfg, LIFTED)
    assert _versions(pg_under_app) == {LIFTED}
    assert not sa.inspect(pg_under_app).has_table("user_agent_admin_tools")
    command.upgrade(cfg, "heads")
    _assert_at_head_with_menu_table(pg_under_app)
    assert sa.inspect(pg_under_app).has_table("user_agent_admin_tools")
    with pg_under_app.connect() as conn:
        view = conn.execute(sa.text("SELECT pg_get_viewdef('directory_absences_view')")).scalar()
    assert "LIMIT 1" in view


def test_main_line_first_order_reaches_the_same_schema(pg_under_app):
    from alembic import command

    cfg = _cfg(str(pg_under_app.url))
    command.upgrade(cfg, MAIN_BEFORE)
    command.upgrade(cfg, "heads")
    _assert_at_head_with_menu_table(pg_under_app)


@pytest.mark.parametrize("stranded", ["0699_app_menu_sections", "0700_app_menu_sections"])
def test_a_database_stamped_at_an_old_app_menu_id_is_repaired_to_head(pg_under_app, stranded):
    import sqlalchemy as sa
    from alembic import command
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from src.db_pg import ensure_pg_at_head

    cfg = _cfg(str(pg_under_app.url))
    base = "0698_agent_flags" if stranded == "0699_app_menu_sections" else "0699_upload_collection_labels"
    command.upgrade(cfg, base)
    script = ScriptDirectory.from_config(cfg)
    with pg_under_app.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            script.get_revision(LIFTED).module.upgrade()
        conn.execute(sa.text("INSERT INTO app_menu_sections (app_slug, label) VALUES ('demo-app', 'Financial')"))
        conn.execute(sa.text("UPDATE alembic_version SET version_num = :v"), {"v": stranded})

    ensure_pg_at_head()

    _assert_at_head_with_menu_table(pg_under_app)
    with pg_under_app.connect() as conn:
        assert (
            conn.execute(sa.text("SELECT label FROM app_menu_sections WHERE app_slug = 'demo-app'")).scalar()
            == "Financial"
        )


def test_the_lifted_menu_migration_can_be_exported_as_sql_without_a_database():
    import io

    from alembic import command

    buffer = io.StringIO()
    cfg = _cfg("postgresql://unused")
    cfg.output_buffer = buffer
    command.upgrade(cfg, f"{LIFTED_PASSTHROUGH}:{LIFTED}", sql=True)

    assert "CREATE TABLE app_menu_sections" in buffer.getvalue()


@pytest.mark.parametrize(
    ("stranded", "base", "body", "name_before_repair"),
    [
        (
            "0696_passthrough_tool_names",
            "0695_absences_view_one_account",
            LIFTED_PASSTHROUGH,
            "fi_chart_of_accounts_coa_chart",
        ),
        (
            "0697_upload_collection_labels",
            "0696_user_agent_admin_tools",
            "0699_upload_collection_labels",
            "fi_chart_of_accounts.coa_chart",
        ),
    ],
)
def test_a_database_stamped_at_an_old_passthrough_id_is_repaired_to_head(
    pg_under_app, stranded, base, body, name_before_repair
):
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
        conn.execute(
            sa.text(
                "INSERT INTO mcp_sources (id, name, transport, command) "
                "VALUES ('src_coa', 'fi_chart_of_accounts', 'stdio', 'coa-mcp')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO tool_registry (tool_id, source_id, original_name, exposed_name, mode) "
                "VALUES ('src_coa.coa_chart', 'src_coa', 'coa_chart', :name, 'passthrough')"
            ),
            {"name": "fi_chart_of_accounts.coa_chart"},
        )
        conn.execute(
            sa.text(
                "INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:id, 'sales', 'Q4 Sales', 'tester')"
            ),
            {"id": "col_0123456789abcdef"},
        )
        conn.execute(
            sa.text(
                "INSERT INTO table_registry (id, name, source_type, bucket, description) "
                "VALUES ('upload_1', 'upload_1', 'collection', 'col_0123456789abcdef', :description)"
            ),
            {"description": "Uploaded file inventory in collection col_0123456789abcdef"},
        )
        with Operations.context(MigrationContext.configure(conn)):
            script.get_revision(body).module.upgrade()
        conn.execute(sa.text("UPDATE alembic_version SET version_num = :v"), {"v": stranded})
        before = conn.execute(
            sa.text("SELECT exposed_name FROM tool_registry WHERE tool_id = 'src_coa.coa_chart'")
        ).scalar()
    assert before == name_before_repair

    ensure_pg_at_head()

    _assert_at_head_with_menu_table(pg_under_app)
    assert sa.inspect(pg_under_app).has_table("user_agent_admin_tools")
    with pg_under_app.connect() as conn:
        name = conn.execute(
            sa.text("SELECT exposed_name FROM tool_registry WHERE tool_id = 'src_coa.coa_chart'")
        ).scalar()
        description = conn.execute(sa.text("SELECT description FROM table_registry WHERE id = 'upload_1'")).scalar()
    assert name == "fi_chart_of_accounts_coa_chart"
    assert description == "Uploaded file inventory in collection Q4 Sales"
