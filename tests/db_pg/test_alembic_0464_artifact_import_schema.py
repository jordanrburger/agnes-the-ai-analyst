from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0472_artifact_working_copy_page"
_THIS = "0473_artifact_import_schema"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _columns(engine, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(engine).get_columns(table)}


def _artifact(engine, artifact_id: str, state: str | None) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u1', 'a@example.com') ON CONFLICT DO NOTHING"))
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, visibility, instance_audience, "
                "reader_menu, import_state) VALUES (:id, :id, 'u1', 't', 'instance', 'shared', true, :s)"
            ),
            {"id": artifact_id, "s": state},
        )


def test_downgrade_removes_the_import_columns(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    assert {"import_state", "imported_from"} <= _columns(pg_engine, "artifacts")
    assert "imported_queries_key" in _columns(pg_engine, "artifact_versions")
    command.downgrade(cfg, _PREV)
    assert not {"import_state", "imported_from"} & _columns(pg_engine, "artifacts")
    assert "imported_queries_key" not in _columns(pg_engine, "artifact_versions")
    command.upgrade(cfg, _THIS)


def test_downgrade_is_refused_while_an_import_is_unfinished(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    _artifact(pg_engine, "plain", None)
    _artifact(pg_engine, "half", "importing")
    with pytest.raises(RuntimeError, match="Refusing to downgrade"):
        command.downgrade(cfg, _PREV)
    assert "import_state" in _columns(pg_engine, "artifacts")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifacts WHERE id = 'half'"))
    command.downgrade(cfg, _PREV)
