from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0188_artifact_ds_ref_contract"
_THIS = "0189_artifact_content_systems"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _columns(engine, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(engine).get_columns(table)}


def test_upgrade_adds_the_pinned_ref_and_downgrade_removes_it(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    assert "content_system_ref" in _columns(pg_engine, "artifacts")
    assert {"content_system_ref", "content_system_digest"} <= _columns(pg_engine, "artifact_versions")
    command.downgrade(cfg, _PREV)
    assert "content_system_ref" not in _columns(pg_engine, "artifacts")
    assert not {"content_system_ref", "content_system_digest"} & _columns(pg_engine, "artifact_versions")
    command.upgrade(cfg, _THIS)


def test_a_ref_without_its_digest_is_refused(pg_engine):
    from alembic import command

    command.upgrade(_cfg(str(pg_engine.url)), _THIS)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u1', 'a@example.com') ON CONFLICT DO NOTHING"))
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, visibility, instance_audience, "
                "reader_menu) VALUES ('pubcs', 'pubcs', 'u1', 't', 'public', 'everyone', true)"
            )
        )
    with pytest.raises(sa.exc.IntegrityError), pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_versions (artifact_id, number, state, title, source_type, html_key, "
                "content_system_ref) VALUES ('pubcs', 1, 'live', 't', 'html', 'k', 'agnes/data-report@1')"
            )
        )
