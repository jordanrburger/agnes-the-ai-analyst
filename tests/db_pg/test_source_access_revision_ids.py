from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

STRANDED_BRANCH_IDS = {
    "0179_source_user_credentials": ("0178_agent_runs_trigger_index", False),
    "0180_source_user_credentials": ("0179_agent_runs_attention_tool", False),
    "0181_chat_session_origin": ("0179_agent_runs_attention_tool", True),
    "0181_source_user_credentials": ("0180_artifact_decisions", False),
    "0182_chat_session_origin": ("0180_artifact_decisions", True),
    "0182_source_user_credentials": ("0181_artifact_comment_mentions", False),
    "0183_chat_session_origin": ("0181_artifact_comment_mentions", True),
}


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _script():
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(_alembic_config("postgresql://unused"))


@pytest.fixture
def pg_under_app(pg_engine, monkeypatch):
    from src import db_pg

    monkeypatch.setenv("DATABASE_URL", str(pg_engine.url))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    db_pg.dispose()
    yield pg_engine
    db_pg.dispose()


def _stamped(engine) -> str:
    import sqlalchemy as sa

    with engine.connect() as conn:
        return conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()


def _assert_full_schema(engine) -> None:
    import sqlalchemy as sa

    inspector = sa.inspect(engine)
    assert inspector.has_table("source_user_credentials")
    assert inspector.has_table("source_oauth_flows")
    assert "origin" in {c["name"] for c in inspector.get_columns("chat_sessions")}
    assert "enforcement_mode" in {c["name"] for c in inspector.get_columns("table_registry")}
    assert inspector.has_table("artifact_search_index")
    if inspector.has_table("chat_uploads"):
        assert "storage" in {c["name"] for c in inspector.get_columns("chat_uploads")}
        assert "uq_chat_uploads_owner_chat_filename" in {i["name"] for i in inspector.get_indexes("chat_uploads")}


def test_published_branch_ids_resolve():
    script = _script()
    assert script.get_revision("0184_source_user_credentials").down_revision == "0183_artifact_search_reindex"
    assert script.get_revision("0185_chat_session_origin").down_revision == "0184_source_user_credentials"
    assert len(script.get_heads()) == 1


def test_head_descends_from_both_lineages():
    script = _script()
    ancestors = {r.revision for r in script.walk_revisions("base", script.get_current_head())}
    assert {"0184_chat_upload_storage", "0185_chat_session_origin"} <= ancestors


def test_every_earlier_branch_id_has_a_repair():
    from src.db_pg import RENUMBERED_REVISION_REPAIRS

    for stranded, (_parent, with_origin) in STRANDED_BRANCH_IDS.items():
        repair = RENUMBERED_REVISION_REPAIRS[stranded]
        assert repair["stamp"] == ("0185_chat_session_origin" if with_origin else "0184_source_user_credentials")
        assert repair["apply"][-1] == "0183_artifact_search_reindex"


def test_database_migrated_by_a_branch_image_upgrades_to_head(pg_under_app):
    from alembic import command

    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, "0185_chat_session_origin")
    assert _stamped(pg_under_app) == "0185_chat_session_origin"

    command.upgrade(cfg, "head")

    assert _stamped(pg_under_app) == _script().get_current_head()
    _assert_full_schema(pg_under_app)


def test_ensure_pg_at_head_upgrades_a_branch_image_database(pg_under_app):
    from alembic import command

    from src.db_pg import ensure_pg_at_head

    command.upgrade(_alembic_config(str(pg_under_app.url)), "0185_chat_session_origin")

    ensure_pg_at_head()

    assert _stamped(pg_under_app) == _script().get_current_head()
    _assert_full_schema(pg_under_app)


@pytest.mark.parametrize("stranded", sorted(STRANDED_BRANCH_IDS))
def test_ensure_pg_at_head_repairs_an_earlier_branch_id(pg_under_app, stranded):
    import sqlalchemy as sa
    from alembic import command
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    from src.db_pg import ensure_pg_at_head

    parent, with_origin = STRANDED_BRANCH_IDS[stranded]
    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, parent)
    script = _script()
    branch_revisions = ["0184_source_user_credentials"] + (["0185_chat_session_origin"] if with_origin else [])
    with pg_under_app.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            for rev_id in branch_revisions:
                script.get_revision(rev_id).module.upgrade()
        conn.execute(sa.text("UPDATE alembic_version SET version_num = :v"), {"v": stranded})

    ensure_pg_at_head()

    assert _stamped(pg_under_app) == script.get_current_head()
    _assert_full_schema(pg_under_app)
