"""Alembic 0157/0158 — the viewer-data security review columns, the seeded
live-data authors group, and the owner re-run budget.

The group is an ordinary group an admin fills in ``/admin/access``; a
downgrade must not fail on those memberships (``user_group_members.group_id``
has no ``ON DELETE CASCADE``). It keeps a group that is still referenced and
removes one nobody uses.
"""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0161_artifact_comments_unified"
_THIS = "0162_artifact_code_review"
_NEXT = "0163_artifact_code_review_reruns"
_GROUP = "Artifact live-data authors"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _group_id(conn) -> str | None:
    return conn.execute(sa.text("SELECT id FROM user_groups WHERE name = :n"), {"n": _GROUP}).scalar()


def _columns(engine) -> set[str]:
    return {c["name"] for c in sa.inspect(engine).get_columns("artifact_versions")}


def test_0157_downgrade_with_a_member_in_the_seeded_group(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        gid = _group_id(conn)
        assert gid is not None
        conn.execute(sa.text("INSERT INTO users (id, email, created_at) VALUES ('u1', 'u1@example.com', now())"))
        conn.execute(
            sa.text(
                "INSERT INTO user_group_members (user_id, group_id, source, added_at) VALUES ('u1', :g, 'admin', now())"
            ),
            {"g": gid},
        )
        conn.execute(
            sa.text(
                "INSERT INTO resource_grants (id, group_id, resource_type, resource_id, assigned_at) "
                "VALUES ('rg1', :g, 'artifact', 'p1', now())"
            ),
            {"g": gid},
        )

    command.downgrade(cfg, _PREV)  # used to raise ForeignKeyViolation 23503

    assert "code_review_state" not in _columns(pg_engine)
    with pg_engine.connect() as conn:
        # Still referenced: kept, with its members and grants, rather than
        # silently deleting an admin's decisions.
        assert _group_id(conn) == gid
        members = conn.execute(sa.text("SELECT count(*) FROM user_group_members WHERE group_id = :g"), {"g": gid})
        assert members.scalar() == 1

    command.upgrade(cfg, _THIS)  # and up again, reusing the kept group
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM user_groups WHERE name = :n"), {"n": _GROUP}).scalar() == 1


def test_0157_downgrade_removes_an_unused_seeded_group(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    command.downgrade(cfg, _PREV)
    with pg_engine.connect() as conn:
        assert _group_id(conn) is None


def test_0158_adds_and_drops_the_rerun_budget_columns(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _NEXT)
    assert {"code_review_reruns", "code_review_rerun_window_at"} <= _columns(pg_engine)
    command.downgrade(cfg, _THIS)
    cols = _columns(pg_engine)
    assert "code_review_reruns" not in cols and "code_review_rerun_window_at" not in cols
    assert "code_review_state" in cols
    command.upgrade(cfg, _NEXT)
