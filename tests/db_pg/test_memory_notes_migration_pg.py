from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg

REPO_ROOT = Path(__file__).resolve().parents[2]
_THIS = "0352_memory_notes"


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


def test_notes_move_into_memory_items_with_their_ids_scopes_lineage_and_the_consent(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _previous(cfg))
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO agents (id, owner_user_id, name, slug, is_default, memory_write_mode, status) VALUES "
                "('dflt','u1','Default','default-1',true,'off','ready'),"
                "('dflt2','u3','Default','default-3',true,'auto','ready'),"
                "('named','u1','Helper','helper',false,'auto','ready')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO agent_memories (id, agent_id, owner_user_id, content, status, created_at, activated_at, "
                "archived_at, replaces_id, written_by_user_id, shared_at, origin, reason, source_session_id, client, "
                "client_session_id) VALUES "
                "('m-old','dflt','u1','Litres.','archived','2026-10-01','2026-10-01','2026-10-02',NULL,'u1',NULL,"
                "'stated',NULL,'s1',NULL,NULL),"
                "('m-new','dflt','u1','Hectolitres.','active','2026-10-02','2026-10-02',NULL,'m-old','u1',NULL,"
                "'stated',NULL,'s2','codex','t-7'),"
                "('m-pend','dflt','u1','Czech.','pending','2026-10-03',NULL,NULL,NULL,'u1',NULL,'observed',"
                "'asked twice',NULL,NULL,NULL),"
                "('m-sugg','dflt','u1','FY starts July.','suggested','2026-10-03',NULL,'2026-10-03',NULL,'u1',NULL,"
                "'stated',NULL,NULL,NULL,NULL),"
                "('a-shared','named','u1','Use EUR.','active','2026-10-04','2026-10-04',NULL,NULL,'u2','2026-10-05',"
                "NULL,NULL,NULL,NULL,NULL),"
                "('a-caller','named','u1','Call me Bo.','active','2026-10-04','2026-10-04',NULL,NULL,'u2',NULL,"
                "NULL,NULL,NULL,NULL,NULL),"
                "('a-orphan','named','u1','Old.','active','2026-10-04','2026-10-04',NULL,NULL,NULL,NULL,"
                "NULL,NULL,NULL,NULL,NULL),"
                "('gone','deleted-agent','u1','Lost.','active','2026-10-04','2026-10-04',NULL,NULL,'u1',NULL,"
                "NULL,NULL,NULL,NULL,NULL)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_signals (id, origin, source, thread_id, signal_ordinal, prompt_version, signal_kind, "
                "owner_user_id, capture_id, subject, statement) VALUES "
                "('sig-1','personal_capture','chat','t1',0,5,'user_stated_self','u1','m-pend','Czech','Czech.')"
            )
        )
    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        items = {
            r.id: r
            for r in conn.execute(
                sa.text(
                    "SELECT i.id, i.status, i.scope_kind, i.scope_user_id, i.scope_agent_id, i.replaces_item_id, "
                    "i.shared_at, i.retired_at, r.statement, r.created_by, r.origin, r.reason, r.source_session_id, "
                    "r.scope, r.captured_signal_id, r.client, r.client_session_id "
                    "FROM memory_items i JOIN memory_item_revisions r ON r.item_id = i.id "
                    "AND r.revision = i.current_revision"
                )
            )
        }
        modes = dict(conn.execute(sa.text("SELECT user_id, mode FROM user_memory_settings")).all())
    assert {k: v.status for k, v in items.items()} == {
        "m-old": "retired",
        "m-new": "active",
        "m-pend": "pending",
        "m-sugg": "suggested",
        "a-shared": "active",
        "a-caller": "active",
        "a-orphan": "active",
    }
    assert (items["m-new"].scope, items["m-new"].scope_kind, items["m-new"].scope_user_id) == ("user:u1", "user", "u1")
    assert items["m-new"].replaces_item_id == "m-old" and items["m-old"].retired_at is not None
    assert (items["m-new"].client, items["m-new"].client_session_id) == ("codex", "t-7")
    assert items["m-sugg"].retired_at is not None
    assert items["a-shared"].scope == "agent:named" and items["a-shared"].shared_at is not None
    assert items["a-caller"].scope == "agent:named/user:u2" and items["a-caller"].created_by == "u2"
    assert (items["a-caller"].scope_agent_id, items["a-caller"].scope_user_id) == ("named", "u2")
    assert items["a-orphan"].scope == "agent:named/user:u1"
    assert (items["m-pend"].origin, items["m-pend"].reason, items["m-pend"].captured_signal_id) == (
        "observed",
        "asked twice",
        "sig-1",
    )
    assert items["m-old"].source_session_id == "s1"
    assert modes == {"u1": "off"}

    command.downgrade(cfg, _previous(cfg))
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM memory_items")).scalar_one() == 0
        assert conn.execute(sa.text("SELECT count(*) FROM agent_memories")).scalar_one() == 8


def test_the_move_aborts_and_changes_nothing_when_a_note_does_not_arrive(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    previous = _previous(cfg)
    command.upgrade(cfg, previous)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO agents (id, owner_user_id, name, slug, is_default, status) "
                "VALUES ('dflt','u1','Default','default-1',true,'ready')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO agent_memories (id, agent_id, owner_user_id, content, status) VALUES "
                "('taken','dflt','u1','Litres.','active'),('fine','dflt','u1','Czech.','active')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_items (id, status, current_revision, provenance) "
                "VALUES ('taken','active',1,'proposal')"
            )
        )

    with pytest.raises(RuntimeError, match="1 agent_memories row"):
        command.upgrade(cfg, _THIS)

    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one() == previous
        assert conn.execute(sa.text("SELECT count(*) FROM agent_memories")).scalar_one() == 2
        assert conn.execute(sa.text("SELECT provenance FROM memory_items")).scalars().all() == ["proposal"]
        assert sa.inspect(conn).has_table("user_memory_settings") is False
