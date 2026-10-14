from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0288_drop_empty_analyst_facets"
_THIS = "0289_users_slack_user_id_unique"


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _insert_user(conn, user_id: str, slack_user_id: str | None) -> None:
    conn.execute(
        sa.text("INSERT INTO users (id, email, slack_user_id) VALUES (:id, :email, :sid)"),
        {"id": user_id, "email": f"{user_id}@example.com", "sid": slack_user_id},
    )


def test_0289_clears_ambiguous_slack_ids_and_enforces_uniqueness(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _PREV)

    with pg_engine.begin() as conn:
        _insert_user(conn, "dup-a", "U_SHARED")
        _insert_user(conn, "dup-b", "U_SHARED")
        _insert_user(conn, "solo", "U_SOLO")
        _insert_user(conn, "unbound-1", None)
        _insert_user(conn, "unbound-2", None)

    command.upgrade(cfg, _THIS)

    with pg_engine.connect() as conn:
        rows = dict(conn.execute(sa.text("SELECT id, slack_user_id FROM users")).all())
    assert rows == {
        "dup-a": None,
        "dup-b": None,
        "solo": "U_SOLO",
        "unbound-1": None,
        "unbound-2": None,
    }

    with pytest.raises(IntegrityError), pg_engine.begin() as conn:
        _insert_user(conn, "late", "U_SOLO")


def test_0289_downgrade_drops_the_constraint(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    command.downgrade(cfg, _PREV)

    with pg_engine.begin() as conn:
        _insert_user(conn, "a", "U_X")
        _insert_user(conn, "b", "U_X")
        holders = conn.execute(sa.text("SELECT count(*) FROM users WHERE slack_user_id = 'U_X'")).scalar_one()
    assert holders == 2
