from __future__ import annotations

import pytest

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("Artifacts are Postgres-only (A3 ratchet)")
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: FakeObjectStore())
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    from src.repositories import artifact_ownership_transfers_repo, artifacts_repo, users_repo

    users_repo().create(id="bob1", email="bob@test.com", name="Bob")
    users_repo().create(id="carol1", email="carol@test.com", name="Carol")
    pub = seeded_app_both["client"].post(
        "/api/artifacts",
        json={"markdown": "# Doc"},
        headers={"Authorization": f"Bearer {seeded_app_both['analyst_token']}"},
    )
    assert pub.status_code == 201, pub.text
    return artifact_ownership_transfers_repo(), artifacts_repo().engine, pub.json()["id"], pub.json()["owner_user_id"]


def _create(repo, engine, aid, frm, to, message="hi"):
    with engine.begin() as conn:
        return repo.create(conn, artifact_id=aid, from_user_id=frm, to_user_id=to, message=message)


def test_one_pending_per_artifact(env):
    repo, engine, aid, owner = env
    first = _create(repo, engine, aid, owner, "bob1")
    assert first["status"] == "pending"
    assert _create(repo, engine, aid, owner, "carol1") is None
    with engine.connect() as conn:
        assert repo.pending_for_artifact(conn, aid)["id"] == first["id"]
    assert repo.pending_ids_for_artifact(aid) == [first["id"]]


def test_transition_is_a_compare_and_swap(env):
    repo, engine, aid, owner = env
    row = _create(repo, engine, aid, owner, "bob1")
    with engine.begin() as conn:
        assert repo.get_for_update(conn, row["id"])["status"] == "pending"
        assert repo.transition(conn, row["id"], to="declined", decided_by="bob1") is True
    with engine.begin() as conn:
        assert repo.transition(conn, row["id"], to="accepted", decided_by="bob1") is False
    got = repo.get(row["id"])
    assert got["status"] == "declined" and got["decided_by"] == "bob1" and got["decided_at"] is not None
    assert _create(repo, engine, aid, owner, "carol1") is not None


def test_supersede_cancel_and_list(env):
    repo, engine, aid, owner = env
    row = _create(repo, engine, aid, owner, "bob1")
    assert [r["id"] for r in repo.list_pending(to_user_id="bob1")] == [row["id"]]
    assert [r["id"] for r in repo.list_pending(from_user_id=owner)] == [row["id"]]
    with engine.begin() as conn:
        assert repo.cancel_pending_for_user_in(conn, "bob1", "deactivated") == [row["id"]]
    assert repo.get(row["id"])["close_reason"] == "deactivated"
    row2 = _create(repo, engine, aid, owner, "carol1")
    with engine.begin() as conn:
        assert repo.supersede_pending_in(conn, aid, None, "owner_changed") == [row2["id"]]
    assert repo.list_pending(to_user_id="carol1") == []
