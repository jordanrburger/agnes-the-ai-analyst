from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0574_resolve_stale_review_holds"
_THIS = "0575_artifact_open_as"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _columns(engine) -> set[str]:
    return {c["name"] for c in sa.inspect(engine).get_columns("artifacts")}


def _insert_artifact(conn, open_as: str | None = None) -> None:
    conn.execute(sa.text("INSERT INTO users (id, email, created_at) VALUES ('u1', 'u1@example.com', now())"))
    column = ", open_as" if open_as is not None else ""
    value = f", '{open_as}'" if open_as is not None else ""
    conn.execute(
        sa.text(
            f"INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at{column}) "
            f"VALUES ('p1', 'p1', 'u1', 'T', now(), now(){value})"
        )
    )


def test_upgrade_downgrade_0575(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    assert "open_as" in _columns(pg_engine)
    command.downgrade(cfg, _PREV)
    assert "open_as" not in _columns(pg_engine)
    command.upgrade(cfg, _THIS)
    assert "open_as" in _columns(pg_engine)


def test_open_as_defaults_to_viewer(pg_engine):
    from alembic import command

    command.upgrade(_cfg(str(pg_engine.url)), _THIS)
    with pg_engine.begin() as conn:
        _insert_artifact(conn)
        assert conn.execute(sa.text("SELECT open_as FROM artifacts WHERE id = 'p1'")).scalar() == "viewer"


def test_open_as_check_constraint_rejects_unknown_value(pg_engine):
    from alembic import command

    command.upgrade(_cfg(str(pg_engine.url)), _THIS)
    with pytest.raises(sa.exc.IntegrityError), pg_engine.begin() as conn:
        _insert_artifact(conn, "sideways")
