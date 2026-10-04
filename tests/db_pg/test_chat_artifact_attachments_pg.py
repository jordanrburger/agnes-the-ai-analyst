"""Attaching an artifact to a chat message resolves the sender's level
through the REAL grant path — `effective_level` over `user_group_members`,
`artifact_grants` and the artifact row on Postgres — not a monkeypatched
resolver (review round on #2983 PR D). A reader granted through a group
attaches; the same artifact is refused for a reader outside the group and
by a share id that was rotated away.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head
from tests.db_pg.test_issue_reports_pg import REPO_ROOT


@pytest.fixture
def world(pg_engine, monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    monkeypatch.setenv("DATABASE_URL", str(pg_engine.url))
    with pg_engine.begin() as conn:
        for uid, email in (
            ("owner1", "owner@example.com"),
            ("reader1", "reader@example.com"),
            ("other1", "other@example.com"),
        ):
            conn.execute(
                sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :email, now()) ON CONFLICT DO NOTHING"),
                {"id": uid, "email": email},
            )
        conn.execute(
            sa.text(
                "INSERT INTO user_groups (id, name, created_at) VALUES ('g-analysts', 'Analysts', now()) ON CONFLICT DO NOTHING"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO user_group_members (user_id, group_id, source) VALUES ('reader1', 'g-analysts', 'admin') "
                "ON CONFLICT DO NOTHING"
            )
        )
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    pub = repo.create(
        owner_user_id="owner1", title="Board pack", visibility="instance", instance_audience="shared", reader_menu=True
    )
    with repo.engine.begin() as conn:
        n = repo.allocate_version_number(conn, pub["id"])
        repo.reserve_version(
            conn,
            pub["id"],
            n,
            author_user_id="owner1",
            author_agent_id=None,
            title="T",
            note=None,
            base_version=None,
            source_type="html",
            html_key=f"artifacts/{pub['id']}/v{n}/index.html",
            source_key=None,
            design_system_ref=None,
        )
        repo.finalize_version(conn, pub["id"], n, state="live", html_bytes=10, source_bytes=0, html_sha256="x")
        repo.recompute_head(conn, pub["id"])
    repo.set_grant(pub["id"], "g-analysts", "read")
    return {"repo": repo, "pub": repo.get(pub["id"])}


READER = {"id": "reader1", "email": "reader@example.com", "is_admin": False}
OTHER = {"id": "other1", "email": "other@example.com", "is_admin": False}
OWNER = {"id": "owner1", "email": "owner@example.com", "is_admin": False}


def test_a_group_grant_attaches_and_no_grant_refuses_through_the_real_resolver(world):
    from app.chat.artifact_attachments import AttachmentRefused, resolve_attachments

    pub = world["pub"]
    items = resolve_attachments(READER, [pub["id"], pub["share_id"]])
    assert [(i.ref, i.artifact_id, i.version, i.title) for i in items] == [(pub["id"], pub["id"], 1, "Board pack")]
    with pytest.raises(AttachmentRefused) as exc:
        resolve_attachments(OTHER, [pub["id"]])
    assert exc.value.reason == "artifact_not_found"
    assert resolve_attachments(OWNER, [pub["share_id"]])[0].version == 1
    # A fresh share id (the initial one equals the internal id) opens by the
    # reader's grant; once rotated away it opens nothing, while the internal
    # id — which a grant opens — still does.
    share = world["repo"].rotate_share_id(pub["id"])
    assert resolve_attachments(READER, [share])[0].ref == share
    world["repo"].rotate_share_id(pub["id"])
    with pytest.raises(AttachmentRefused):
        resolve_attachments(READER, [share])
    assert resolve_attachments(READER, [pub["id"]])[0].artifact_id == pub["id"]
