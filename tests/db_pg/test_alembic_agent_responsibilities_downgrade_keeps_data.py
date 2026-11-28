from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_THIS = "0614_agent_responsibilities"
_PREV = "0613_correction_manager_confirm"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _seed(engine) -> None:
    with engine.begin() as conn:
        for uid in ("u_owner", "u_gone"):
            conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES (:i, :e, :i)"), {"i": uid, "e": f"{uid}@t"})
        for aid in ("a_keep", "a_gone"):
            conn.execute(
                sa.text("INSERT INTO agents (id, owner_user_id, name, slug) VALUES (:i, 'u_owner', :i, :i)"), {"i": aid}
            )
        conn.execute(
            sa.text(
                "INSERT INTO agent_responsibilities (agent_id, position, text, proposed_by, approved_by, approved_at) "
                "VALUES ('a_keep', 0, 'Watches the deploy queue', 'agent', 'u_owner', '2026-11-10 09:00:00+00'), "
                "('a_keep', 1, 'Answers renewals', NULL, 'u_owner', '2026-11-10 09:00:00+00'), "
                "('a_gone', 0, 'Retired line', 'agent', 'u_owner', '2026-11-10 09:00:00+00')"
            )
        )


def _rows(engine):
    with engine.connect() as conn:
        return [
            tuple(r)
            for r in conn.execute(
                sa.text(
                    "SELECT agent_id, position, text, proposed_by, approved_by, approved_at "
                    "FROM agent_responsibilities ORDER BY agent_id, position"
                )
            ).all()
        ]


def _stash_exists(engine) -> bool:
    with engine.connect() as conn:
        return conn.execute(sa.text("SELECT to_regclass('directory_downgrade_stash')")).scalar() is not None


def test_a_rollback_keeps_the_responsibilities_and_the_upgrade_restores_them(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    _seed(pg_engine)
    before = _rows(pg_engine)
    assert before[0][3:5] == ("agent", "u_owner")

    command.downgrade(cfg, _PREV)
    command.upgrade(cfg, _THIS)

    assert _rows(pg_engine) == before
    assert not _stash_exists(pg_engine)


def test_a_line_of_an_agent_deleted_while_rolled_back_is_skipped(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    _seed(pg_engine)

    command.downgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM agents WHERE id = 'a_gone'"))
    command.upgrade(cfg, _THIS)

    assert [(r[0], r[1]) for r in _rows(pg_engine)] == [("a_keep", 0), ("a_keep", 1)]
    assert not _stash_exists(pg_engine)
