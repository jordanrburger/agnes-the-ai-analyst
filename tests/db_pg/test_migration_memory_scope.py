from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg

REPO_ROOT = Path(__file__).resolve().parents[2]
_THIS = "0350_memory_scope"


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


def test_the_scope_migration_renames_the_column_keys_groups_by_id_and_copies_the_current_scope(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _previous(cfg))
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO user_groups (id, name, is_system) VALUES ('g1', 'Finance', false)"))
        conn.execute(
            sa.text(
                "INSERT INTO memory_items (id, status, current_revision, provenance) VALUES "
                "('i1','active',1,'proposal'),('i2','active',1,'proposal'),('i3','active',1,'proposal'),"
                "('i4','active',1,'proposal')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_item_revisions (id, item_id, revision, title, statement, audience) VALUES "
                "('r1','i1',1,'t','s','group:Finance'),('r2','i2',1,'t','s','group:g1'),('r3','i3',1,'t','s','all'),"
                "('r4','i4',1,'t','s','group:')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO improvement_proposals (id, target_kind, action, status, subject, payload) VALUES "
                "('p1','memory','create','drafted','x', '{\"audience\": \"group:Finance\", \"statement\": \"s\"}'::jsonb),"
                "('p2','semantic','create','drafted','x', '{\"statement\": \"s\"}'::jsonb)"
            )
        )
    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        scopes = dict(conn.execute(sa.text("SELECT item_id, scope FROM memory_item_revisions")).all())
        items = {
            r.id: (r.scope_kind, r.scope_group_id)
            for r in conn.execute(sa.text("SELECT id, scope_kind, scope_group_id FROM memory_items"))
        }
        payloads = dict(conn.execute(sa.text("SELECT id, payload FROM improvement_proposals")).all())
    assert scopes == {"i1": "group:g1", "i2": "group:g1", "i3": "all", "i4": "group:"}
    assert items == {"i1": ("group", "g1"), "i2": ("group", "g1"), "i3": ("all", None), "i4": ("invalid", None)}
    assert payloads["p1"]["scope"] == "group:g1" and "audience" not in payloads["p1"]
    assert payloads["p2"]["scope"] == "all"

    command.downgrade(cfg, _previous(cfg))
    with pg_engine.connect() as conn:
        audiences = dict(conn.execute(sa.text("SELECT item_id, audience FROM memory_item_revisions")).all())
        payload = conn.execute(sa.text("SELECT payload FROM improvement_proposals WHERE id = 'p1'")).scalar_one()
    assert audiences["i1"] == "group:Finance"
    assert payload["audience"] == "group:Finance" and "scope" not in payload
