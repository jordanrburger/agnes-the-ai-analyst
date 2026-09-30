from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0181_artifact_comment_mentions"
_THIS = "0182_artifact_search_links"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _tables(engine) -> set[str]:
    return set(sa.inspect(engine).get_table_names())


def _seed(conn) -> None:
    conn.execute(sa.text("INSERT INTO users (id, email, created_at) VALUES ('u1', 'u1@example.com', now())"))
    for artifact_id in ("a1", "a2"):
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
                "VALUES (:id, :id, 'u1', 'T', now(), now())"
            ),
            {"id": artifact_id},
        )


def test_revision_id_fits_alembic_version(pg_engine):
    assert len(_THIS) <= 32


def test_upgrade_downgrade_0182(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    assert not {"artifact_search_index", "artifact_links"} & _tables(pg_engine)

    command.upgrade(cfg, _THIS)
    assert {"artifact_search_index", "artifact_links"} <= _tables(pg_engine)

    command.downgrade(cfg, _PREV)
    assert not {"artifact_search_index", "artifact_links"} & _tables(pg_engine)

    command.upgrade(cfg, _THIS)
    assert {"artifact_search_index", "artifact_links"} <= _tables(pg_engine)


def test_links_reject_self_edges_duplicates_and_cascade(pg_engine):
    from alembic import command

    command.upgrade(_cfg(str(pg_engine.url)), _THIS)
    insert = "INSERT INTO artifact_links (id, source_artifact_id, target_artifact_id, kind) VALUES (:id, :s, :t, :k)"
    with pg_engine.begin() as conn:
        _seed(conn)
        conn.execute(sa.text(insert), {"id": "l1", "s": "a1", "t": "a2", "k": "related"})
    for params in (
        {"id": "l2", "s": "a1", "t": "a1", "k": "related"},
        {"id": "l3", "s": "a1", "t": "a2", "k": "related"},
        {"id": "l4", "s": "a1", "t": "a2", "k": "bogus"},
    ):
        with pytest.raises(sa.exc.IntegrityError), pg_engine.begin() as conn:
            conn.execute(sa.text(insert), params)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifacts WHERE id = 'a2'"))
        assert conn.execute(sa.text("SELECT COUNT(*) FROM artifact_links")).scalar_one() == 0
