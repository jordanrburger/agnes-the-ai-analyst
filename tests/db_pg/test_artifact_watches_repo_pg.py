"""Artifact watches + watch channels — repository contract, on Postgres.

Both tables are Postgres-only (A3 PG-first ratchet — ``CLAUDE.md`` ->
"Dual-backend discipline"); the DuckDB side's contract is that resolving the
repo raises the typed ``RequiresPostgresBackend`` — pinned at the bottom.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifacts_pg import _mk, _upgrade


@pytest.fixture
def repos(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        for uid in ("u1", "u2", "u3"):
            conn.execute(
                sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :e, now()) ON CONFLICT DO NOTHING"),
                {"id": uid, "e": f"{uid}@example.com"},
            )
    from src.repositories.artifact_watches_pg import ArtifactWatchesPgRepository
    from src.repositories.publications_pg import PublicationsPgRepository

    return PublicationsPgRepository(pg_engine), ArtifactWatchesPgRepository(pg_engine)


def _url_channel(repo, user_id="u2", name="hook", **over):
    kwargs = {"name": name, "target_kind": "url", "url": "https://example.com/hook", "signing_key": "whsec_test"}
    kwargs.update(over)
    return repo.create_channel(user_id, **kwargs)


def _agent_channel(repo, user_id="u2", name="policy-bot", **over):
    kwargs = {
        "name": name,
        "target_kind": "agent",
        "agent_id": "agt_1",
        "agent_slug": "policy-bot",
        "instruction": "Assess the change and tell me.",
        "deliver_to": "telegram",
        "digest_minutes": 30,
    }
    kwargs.update(over)
    return repo.create_channel(user_id, **kwargs)


# -- channels -----------------------------------------------------------------


def test_create_channel_defaults(repos):
    _, repo = repos
    row = _url_channel(repo)

    assert row["id"].startswith("awc_")
    assert row["active"] is True and row["failure_count"] == 0
    assert row["deliver_to"] == "agnes" and row["digest_minutes"] == 15
    assert row["pending_count"] == 0 and "pending_changes" not in row
    agent = _agent_channel(repo)
    assert agent["deliver_to"] == "telegram" and agent["digest_minutes"] == 30


def test_channel_names_are_unique_per_user(repos):
    _, repo = repos
    _url_channel(repo)
    with pytest.raises(sa.exc.IntegrityError):
        _url_channel(repo)
    assert _url_channel(repo, user_id="u3")["id"]


def test_channel_cap_per_user(repos):
    _, repo = repos
    assert _url_channel(repo, name="a", cap=2) and _url_channel(repo, name="b", cap=2)
    assert _url_channel(repo, name="c", cap=2) is None
    assert _url_channel(repo, user_id="u3", name="c", cap=2) is not None


def test_the_table_refuses_an_incomplete_target_or_unknown_surface(repos):
    _, repo = repos
    with pytest.raises(sa.exc.IntegrityError):
        repo.create_channel("u2", name="x", target_kind="agent", agent_id="agt_1")
    with pytest.raises(sa.exc.IntegrityError):
        _agent_channel(repo, name="y", deliver_to="email")
    with pytest.raises(sa.exc.IntegrityError):
        _agent_channel(repo, name="z", digest_minutes=5000)


def test_find_list_update_delete_are_scoped_to_the_user(repos):
    _, repo = repos
    mine = _url_channel(repo)
    _url_channel(repo, user_id="u3", name="theirs")

    assert repo.find_channel("u2", mine["id"])["id"] == mine["id"]
    assert repo.find_channel("u2", "hook")["id"] == mine["id"]
    assert repo.find_channel("u3", mine["id"]) is None
    assert [c["name"] for c in repo.list_channels("u2")] == ["hook"]

    assert repo.update_channel(mine["id"], "u3", active=False) is None
    updated = repo.update_channel(mine["id"], "u2", digest_minutes=0, name="renamed")
    assert updated["digest_minutes"] == 0 and updated["name"] == "renamed"
    with pytest.raises(ValueError):
        repo.update_channel(mine["id"], "u2", url="https://evil.example.com")

    assert repo.delete_channel(mine["id"], "u3") is False
    assert repo.delete_channel(mine["id"], "u2") is True


def test_reactivating_clears_the_failure_streak(repos):
    _, repo = repos
    ch = _url_channel(repo)
    repo.record_failure(ch["id"], "HTTP 500")
    repo.disable_channel(ch["id"])
    again = repo.update_channel(ch["id"], "u2", active=True)
    assert again["active"] is True and again["failure_count"] == 0


def test_delivery_bookkeeping(repos):
    _, repo = repos
    ch = _url_channel(repo)

    assert repo.record_failure(ch["id"], "HTTP 500") == 1
    assert repo.record_failure(ch["id"], "HTTP 502") == 2
    failed = repo.get_channel(ch["id"])
    assert failed["last_status"] == "failed" and failed["last_error"] == "HTTP 502"
    repo.record_skip(ch["id"], "nothing you can still read changed")
    assert repo.get_channel(ch["id"])["failure_count"] == 2
    repo.record_success(ch["id"], "delivered")
    ok = repo.get_channel(ch["id"])
    assert ok["failure_count"] == 0 and ok["last_status"] == "delivered" and ok["last_error"] is None
    assert repo.record_failure("awc_missing", "x") == 0


def test_pending_window_append_take_restore(repos):
    _, repo = repos
    ch = _url_channel(repo)
    repo.append_pending(ch["id"], {"publication_id": "a", "kinds": ["version"]})
    repo.append_pending(ch["id"], {"publication_id": "b", "kinds": ["comment"]})
    assert repo.get_channel(ch["id"])["pending_count"] == 2

    taken = repo.take_pending(ch["id"])
    assert [c["publication_id"] for c in taken] == ["a", "b"]
    assert repo.take_pending(ch["id"]) == []

    repo.append_pending(ch["id"], {"publication_id": "c", "kinds": ["version"]})
    repo.restore_pending(ch["id"], taken)
    assert [c["publication_id"] for c in repo.take_pending(ch["id"])] == ["a", "b", "c"]
    assert repo.take_pending("awc_missing") == []


def test_pending_window_is_bounded(repos, monkeypatch):
    import src.repositories.artifact_watches_pg as mod

    _, repo = repos
    monkeypatch.setattr(mod, "MAX_PENDING_CHANGES", 3)
    ch = _url_channel(repo)
    for i in range(5):
        repo.append_pending(ch["id"], {"n": i})
    assert [c["n"] for c in repo.take_pending(ch["id"])] == [2, 3, 4]


# -- watches ------------------------------------------------------------------


def test_watch_create_list_and_one_per_artifact_and_channel(repos):
    pubs, repo = repos
    a, b = _mk(pubs), _mk(pubs, title="B")
    ch = _agent_channel(repo)
    w1 = repo.create_watch(a["id"], "u2", channel_id=ch["id"], events=["version"])
    w2 = repo.create_watch(b["id"], "u2", channel_id=ch["id"], events=["version", "comment"])

    assert w1["id"].startswith("awt_") and w1["events"] == ["version"]
    with pytest.raises(sa.exc.IntegrityError):
        repo.create_watch(a["id"], "u2", channel_id=ch["id"], events=["comment"])

    listed = repo.list_watches_for_user("u2")
    assert [w["id"] for w in listed] == [w1["id"], w2["id"]]
    assert listed[0]["channel_name"] == "policy-bot" and listed[0]["target_kind"] == "agent"
    assert [w["id"] for w in repo.list_watches_for_user("u2", publication_id=b["id"])] == [w2["id"]]
    assert repo.list_channels("u2")[0]["watch_count"] == 2


def test_list_for_publication_active_only_follows_the_channel(repos):
    pubs, repo = repos
    pub = _mk(pubs)
    on = _url_channel(repo)
    off = _url_channel(repo, user_id="u3", name="off")
    w_on = repo.create_watch(pub["id"], "u2", channel_id=on["id"], events=["version"])
    repo.create_watch(pub["id"], "u3", channel_id=off["id"], events=["version"])
    repo.disable_channel(off["id"])

    assert len(repo.list_watches_for_publication(pub["id"])) == 2
    assert [w["id"] for w in repo.list_watches_for_publication(pub["id"], active_only=True)] == [w_on["id"]]


def test_delete_watch_is_scoped_and_status_is_recorded(repos):
    pubs, repo = repos
    pub = _mk(pubs)
    ch = _url_channel(repo)
    w = repo.create_watch(pub["id"], "u2", channel_id=ch["id"], events=["version"])

    repo.record_watch_status(w["id"], "skipped", "you can no longer read this artifact")
    got = repo.get_watch(w["id"])
    assert got["last_status"] == "skipped" and got["last_event_at"] is not None
    assert repo.delete_watch(w["id"], user_id="u3") is False
    assert repo.delete_watch(w["id"], user_id="u2") is True


def test_cascades(repos, pg_engine):
    pubs, repo = repos
    a, b = _mk(pubs), _mk(pubs, title="B")
    ch = _url_channel(repo)
    other = _url_channel(repo, user_id="u3", name="theirs")
    repo.create_watch(a["id"], "u2", channel_id=ch["id"], events=["version"])
    repo.create_watch(b["id"], "u2", channel_id=ch["id"], events=["version"])
    repo.create_watch(b["id"], "u3", channel_id=other["id"], events=["version"])

    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM publications WHERE id = :id"), {"id": a["id"]})
    assert len(repo.list_watches_for_user("u2")) == 1
    repo.delete_channel(ch["id"], "u2")
    assert repo.list_watches_for_user("u2") == []
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM users WHERE id = 'u3'"))
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM artifact_watches")).scalar() == 0
        assert conn.execute(sa.text("SELECT count(*) FROM artifact_watch_channels")).scalar() == 0


def test_duckdb_backend_raises_requires_postgres(duckdb_backend_pinned):
    from src.repositories import RequiresPostgresBackend, artifact_watches_repo

    with pytest.raises(RequiresPostgresBackend):
        artifact_watches_repo()
