from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]
_THIS = "0396_agent_instruction_revisions"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _previous(cfg) -> str:
    from alembic.script import ScriptDirectory

    down = ScriptDirectory.from_config(cfg).get_revision(_THIS).down_revision
    assert isinstance(down, str)
    return down


def test_upgrade_backfills_one_import_revision_per_agent_with_instructions_and_downgrade_drops_the_table(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _previous(cfg))
    with pg_engine.begin() as conn:
        for agent_id, prompt in (("with_text", "Ask which period first."), ("blank", "   "), ("none", None)):
            conn.execute(
                sa.text(
                    "INSERT INTO agents (id, owner_user_id, name, slug, system_prompt) "
                    "VALUES (:id, 'owner', :id, :id, :prompt)"
                ),
                {"id": agent_id, "prompt": prompt},
            )
    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT agent_id, text, source, previous_revision_id, created_by FROM agent_instruction_revisions")
        ).all()
    assert [tuple(r) for r in rows] == [("with_text", "Ask which period first.", "import", None, None)]
    command.downgrade(cfg, _previous(cfg))
    with pg_engine.connect() as conn:
        assert "agent_instruction_revisions" not in sa.inspect(conn).get_table_names()
