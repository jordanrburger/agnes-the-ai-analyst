"""Direct, per-user artifact sharing grants — repository contract (spec §1 Data).

PG-side by necessity: ``artifact_user_grants`` is a brand-new app-state table
(A3 ratchet), so Postgres is the only backend on which any of this can run
at all. Fixture pattern follows ``tests/db_pg/test_artifacts_pg.py``.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head
from tests.db_pg.test_issue_reports_pg import REPO_ROOT  # same alembic bootstrap helper


def _upgrade(pg_engine) -> None:
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)


@pytest.fixture
def repo(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        for uid, email, name in (
            ("u1", "a@example.com", "Alice"),
            ("u2", "b@example.com", "Bob"),
            ("u3", "c@example.com", "Carol"),
        ):
            conn.execute(
                sa.text(
                    "INSERT INTO users (id, email, name, created_at) VALUES (:id, :email, :name, now()) "
                    "ON CONFLICT DO NOTHING"
                ),
                {"id": uid, "email": email, "name": name},
            )

    from src.repositories.artifacts_pg import ArtifactsPgRepository

    return ArtifactsPgRepository(pg_engine)


def _mk(repo, **over):
    kwargs = {
        "owner_user_id": "u1",
        "title": "Q3",
        "visibility": "instance",
        "instance_audience": "shared",
        "reader_menu": True,
    }
    kwargs.update(over)
    return repo.create(**kwargs)


def test_replace_user_grants_end_state(repo):
    row = _mk(repo)
    pid = row["id"]
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pid, {"u1": "read", "u2": "manage"}, actor_id="owner")
    with repo.engine.begin() as conn:
        diff = repo.replace_user_grants(conn, pid, {"u2": "contribute", "u3": "read"}, actor_id="owner")

    assert diff.added == [("u3", "read")]
    assert diff.lowered == [("u2", "contribute")]
    assert diff.removed == [("u1", "read")]
    assert diff.raised == []

    grants = {g["user_id"]: g["level"] for g in repo.user_grants_for(pid)}
    assert grants == {"u2": "contribute", "u3": "read"}


def test_raise_is_reported(repo):
    row = _mk(repo)
    pid = row["id"]
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pid, {"u1": "read"}, actor_id="owner")
    with repo.engine.begin() as conn:
        diff = repo.replace_user_grants(conn, pid, {"u1": "manage"}, actor_id="owner")

    assert diff.raised == [("u1", "manage")]
    assert diff.added == []
    assert diff.lowered == []
    assert diff.removed == []


def test_user_grants_for_joins_users(repo):
    row = _mk(repo)
    pid = row["id"]
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pid, {"u2": "read"}, actor_id="u1")

    grants = repo.user_grants_for(pid)
    assert len(grants) == 1
    g = grants[0]
    assert g["user_id"] == "u2"
    assert g["email"] == "b@example.com"
    assert g["name"] == "Bob"
    assert g["level"] == "read"
    assert g["assigned_by"] == "u1"
    assert g["assigned_at"] is not None


def test_user_level(repo):
    row = _mk(repo)
    pid = row["id"]
    assert repo.user_level(pid, "u2") is None
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pid, {"u2": "contribute"}, actor_id="u1")
    assert repo.user_level(pid, "u2") == "contribute"
    assert repo.user_level(pid, "u3") is None


def test_share_user_ids(repo):
    row = _mk(repo)
    pid = row["id"]
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pid, {"u2": "read", "u3": "manage"}, actor_id="u1")
    assert sorted(repo.share_user_ids(pid)) == ["u2", "u3"]


def test_expires_at_roundtrip(repo):
    from datetime import UTC, datetime

    row = _mk(repo)
    pid = row["id"]
    assert row["expires_at"] is None

    with repo.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifacts SET expires_at = :v WHERE id = :id"),
            {"v": datetime(2026, 12, 1, tzinfo=UTC), "id": pid},
        )

    fetched = repo.get(pid)
    assert fetched["expires_at"] == datetime(2026, 12, 1, tzinfo=UTC)

    listed, _total = repo.list_view("u1", group_ids=[])
    row_listed = next(r for r in listed if r["id"] == pid)
    assert row_listed["expires_at"] == datetime(2026, 12, 1, tzinfo=UTC)


# ---------------------------------------------------------------------------
# `list_view` sharing-state projections (spec §1 Access, Task 7)
# ---------------------------------------------------------------------------


def test_direct_only_artifact_listed_under_shared_with_me(repo):
    """A direct grant alone is enough to reach `list_view`'s `shared`/`all`
    views — before this, only group grants and everyone-visibility did."""
    row = _mk(repo)
    pid = row["id"]
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pid, {"u2": "read"}, actor_id="u1")

    rows, total = repo.list_view("u2", group_ids=[], view="shared")
    assert total == 1
    assert rows[0]["id"] == pid
    assert rows[0]["shared_directly"] is True
    # No group carries this reach, so it must not be mistaken for one.
    assert rows[0]["via_group_ids"] == []

    assert repo.list_view("u3", group_ids=[], view="shared")[1] == 0


def test_new_badge_clears_after_seen_not_after_a_read_row(repo):
    """The "New" badge is keyed on ``artifact_user_grants.seen_at`` (fix
    round 1, CRITICAL 1), NOT on ``artifact_reads`` — that table is only
    written when `readership_enabled` is on, so a badge keyed on it would
    never clear on the (default) artifacts that leave it off."""
    row = _mk(repo)
    pid = row["id"]
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pid, {"u2": "read"}, actor_id="u1")

    rows, _total = repo.list_view("u2", group_ids=[], view="shared")
    assert rows[0]["new_for_me"] is True

    # A read row alone (readership on, or a stray backfill) must NOT clear
    # the badge — only `mark_user_grant_seen` does.
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_reads (id, artifact_id, version_number, user_id, anonymous, source) "
                "VALUES ('read1', :pid, 1, 'u2', false, 'page')"
            ),
            {"pid": pid},
        )
    rows, _total = repo.list_view("u2", group_ids=[], view="shared")
    assert rows[0]["new_for_me"] is True

    assert repo.mark_user_grant_seen(pid, "u2") is True
    # Idempotent: seeing it again reports "already seen", not another clear.
    assert repo.mark_user_grant_seen(pid, "u2") is False

    rows, _total = repo.list_view("u2", group_ids=[], view="shared")
    assert rows[0]["new_for_me"] is False


def test_seen_at_survives_a_level_change(repo):
    """A raised or lowered level must not resurrect the "New" badge — only
    `replace_user_grants`' INSERT path (a brand-new grant) leaves it NULL."""
    row = _mk(repo)
    pid = row["id"]
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pid, {"u2": "read"}, actor_id="u1")
    assert repo.mark_user_grant_seen(pid, "u2") is True

    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pid, {"u2": "manage"}, actor_id="u1")

    rows, _total = repo.list_view("u2", group_ids=[], view="shared")
    assert rows[0]["new_for_me"] is False


def test_mark_user_grant_seen_is_a_noop_without_a_grant(repo):
    row = _mk(repo)
    assert repo.mark_user_grant_seen(row["id"], "u2") is False


def test_direct_manage_counts_open_comments_like_editor(repo):
    """A direct `manage` grant sees every open thread, including the ones
    hidden from ordinary readers (`comments_visible=False`) — exactly the
    same rule a group Editor gets (`_EDITS`)."""
    row = _mk(repo, comments_visible=False)
    pid = row["id"]
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_comment_threads (id, artifact_id, version_number, body, "
                "author_user_id, status) VALUES ('t1', :pid, 1, 'hidden note', 'u1', 'open')"
            ),
            {"pid": pid},
        )
        repo.replace_user_grants(conn, pid, {"u2": "manage", "u3": "read"}, actor_id="u1")

    manage_rows, _ = repo.list_view("u2", group_ids=[], view="shared")
    read_rows, _ = repo.list_view("u3", group_ids=[], view="shared")
    assert manage_rows[0]["open_comments"] == 1
    assert read_rows[0]["open_comments"] == 0


def test_direct_and_group_reach_is_one_row(repo):
    """A caller reachable BOTH through a direct grant and through a group
    grant on the SAME artifact still gets exactly one row from `list_view`
    — `shared_directly` true, `via_group_ids` non-empty on it (fix round 1,
    IMPORTANT 3)."""
    row = _mk(repo)
    pid = row["id"]
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO user_groups (id, name, created_at) VALUES ('g1', 'Team G1', now()) ON CONFLICT DO NOTHING"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO resource_grants (id, group_id, resource_type, resource_id) "
                "VALUES ('rg1', 'g1', 'artifact', :pid)"
            ),
            {"pid": pid},
        )
        repo.replace_user_grants(conn, pid, {"u2": "read"}, actor_id="u1")

    for view in ("shared", "all"):
        rows, total = repo.list_view("u2", group_ids=["g1"], view=view)
        matches = [r for r in rows if r["id"] == pid]
        assert len(matches) == 1, f"view={view!r} returned {len(matches)} rows for the same artifact"
        assert total == 1, f"view={view!r} total should count the artifact once, not per reach path"
        assert matches[0]["shared_directly"] is True
        assert matches[0]["via_group_ids"] == ["g1"]
