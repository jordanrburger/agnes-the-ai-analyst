from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0206_grant_requirement_default"
_THIS = "0207_session_projection_cols"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _column(engine, table: str, name: str):
    return next((c for c in sa.inspect(engine).get_columns(table) if c["name"] == name), None)


def _insert_summary(engine, session_file: str, username: str | None) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO usage_session_summary (session_file, session_id, username, processor_version) "
                "VALUES (:sf, 's', :u, 1)"
            ),
            {"sf": session_file, "u": username},
        )


def test_upgrade_adds_the_columns_and_downgrade_restores_username_not_null(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    assert _column(pg_engine, "usage_session_summary", "origin") is None

    command.upgrade(cfg, _THIS)
    assert _column(pg_engine, "usage_session_summary", "origin")["nullable"] is True
    assert _column(pg_engine, "usage_session_summary", "username")["nullable"] is True
    assert _column(pg_engine, "usage_turns", "agent")["nullable"] is True
    assert _column(pg_engine, "client_sessions", "projected_revision")["nullable"] is True

    _insert_summary(pg_engine, "telemetry/a.jsonl", None)
    _insert_summary(pg_engine, "u1/b.jsonl", "a@x")

    command.downgrade(cfg, _PREV)
    assert _column(pg_engine, "usage_session_summary", "username")["nullable"] is False
    assert _column(pg_engine, "usage_session_summary", "origin") is None
    assert _column(pg_engine, "usage_turns", "agent") is None
    assert _column(pg_engine, "client_sessions", "projected_revision") is None
    with pg_engine.connect() as conn:
        files = [r[0] for r in conn.execute(sa.text("SELECT session_file FROM usage_session_summary"))]
    assert files == ["u1/b.jsonl"]

    command.upgrade(cfg, "head")
