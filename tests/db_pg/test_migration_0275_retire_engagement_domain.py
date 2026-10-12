from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]
_PREV = "0274_agent_memory_client_session"
_THIS = "0275_retire_engagement_domain"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _seed_domain(conn) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO memory_domains (id, slug, name, icon, color)"
            " VALUES ('md_engagement_scoped', 'engagement-scoped', 'Engagement-Scoped', '🔒', '#fee2e2')"
        )
    )


def _deleted(engine) -> bool:
    with engine.connect() as conn:
        return (
            conn.execute(
                sa.text("SELECT deleted_at FROM memory_domains WHERE id = 'md_engagement_scoped'")
            ).scalar_one()
            is not None
        )


def test_an_unused_seeded_domain_is_soft_deleted(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _seed_domain(conn)
    command.upgrade(cfg, _THIS)
    assert _deleted(pg_engine)


def test_a_granted_domain_is_kept(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _seed_domain(conn)
        conn.execute(sa.text("INSERT INTO user_groups (id, name) VALUES ('g1', 'Client team')"))
        conn.execute(
            sa.text(
                "INSERT INTO resource_grants (id, group_id, resource_type, resource_id, resource_id_memory_domain)"
                " VALUES ('rg1', 'g1', 'memory_domain', 'md_engagement_scoped', 'md_engagement_scoped')"
            )
        )
    command.upgrade(cfg, _THIS)
    assert not _deleted(pg_engine)


def test_a_domain_with_only_its_icon_changed_is_kept(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _seed_domain(conn)
        conn.execute(sa.text("UPDATE memory_domains SET icon = '🤝' WHERE id = 'md_engagement_scoped'"))
    command.upgrade(cfg, _THIS)
    assert not _deleted(pg_engine)
