from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_THIS = "0613_correction_manager_confirm"
_PREV = "0609_directory_source_kinds"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _seed(engine) -> None:
    with engine.begin() as conn:
        for uid in ("u_rep", "u_boss"):
            conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES (:i, :e, :i)"), {"i": uid, "e": f"{uid}@t"})
        conn.execute(
            sa.text(
                "INSERT INTO directory_corrections (id, reporter_user_id, about_email, field, proposed, state, "
                "confirmed_by, confirmed_at) VALUES "
                "('c_conf', 'u_rep', 'x@t', 'title', 'CEO', 'open', 'u_boss', '2026-11-01 10:00:00+00'), "
                "('c_gone', 'u_rep', 'y@t', 'title', 'CTO', 'open', 'u_boss', '2026-11-02 10:00:00+00'), "
                "('c_open', 'u_rep', 'z@t', 'title', 'COO', 'open', NULL, NULL)"
            )
        )


def _confirmations(engine):
    with engine.connect() as conn:
        return [
            tuple(r)
            for r in conn.execute(
                sa.text("SELECT id, confirmed_by, confirmed_at FROM directory_corrections ORDER BY id")
            ).all()
        ]


def test_a_rollback_keeps_manager_confirmations_and_the_upgrade_restores_them(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    _seed(pg_engine)
    before = _confirmations(pg_engine)
    assert before[0][1] == "u_boss"

    command.downgrade(cfg, _PREV)
    command.upgrade(cfg, _THIS)

    assert _confirmations(pg_engine) == before
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT to_regclass('directory_downgrade_stash')")).scalar() is None


def test_a_correction_deleted_while_rolled_back_is_skipped(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    _seed(pg_engine)

    command.downgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM directory_corrections WHERE id = 'c_gone'"))
    command.upgrade(cfg, _THIS)

    assert [r[0] for r in _confirmations(pg_engine)] == ["c_conf", "c_open"]
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT to_regclass('directory_downgrade_stash')")).scalar() is None
