from __future__ import annotations

import pytest

from tests.artifacts.fakes import FakeObjectStore


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: FakeObjectStore())
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    from src.repositories import artifact_access_requests_repo, artifacts_repo, users_repo

    users_repo().create(id="req1", email="req1@test.com", name="Req One")
    users_repo().create(id="req2", email="req2@test.com", name="Req Two")
    ids = []
    for n in range(2):
        pub = seeded_app_both["client"].post(
            "/api/artifacts",
            json={"markdown": f"# Doc {n}"},
            headers={"Authorization": f"Bearer {seeded_app_both['analyst_token']}"},
        )
        assert pub.status_code == 201, pub.text
        ids.append(pub.json()["id"])
    return artifact_access_requests_repo(), artifacts_repo().engine, ids


def _create(repo, engine, artifact_id, user_id, message="hi"):
    with engine.begin() as conn:
        return repo.create(conn, artifact_id=artifact_id, requester_user_id=user_id, message=message)


@pytest.mark.pg_only
def test_create_returns_none_when_pending_exists(env):
    repo, engine, (a1, _) = env
    first = _create(repo, engine, a1, "req1")
    assert first["status"] == "pending" and first["message"] == "hi"
    assert _create(repo, engine, a1, "req1") is None
    assert repo.pending_for(a1, "req1")["id"] == first["id"]


@pytest.mark.pg_only
def test_transition_only_from_pending(env):
    repo, engine, (a1, _) = env
    row = _create(repo, engine, a1, "req1")
    with engine.begin() as conn:
        assert repo.transition(conn, row["id"], to="declined", decided_by="u") is True
    with engine.begin() as conn:
        assert repo.transition(conn, row["id"], to="approved", decided_by="u", granted_level="read") is False
    got = repo.get(row["id"])
    assert got["status"] == "declined" and got["decided_at"] is not None and got["decided_by"] == "u"


@pytest.mark.pg_only
def test_new_request_allowed_after_decided(env):
    repo, engine, (a1, _) = env
    row = _create(repo, engine, a1, "req1")
    with engine.begin() as conn:
        repo.transition(conn, row["id"], to="declined", decided_by="u")
    again = _create(repo, engine, a1, "req1", "second")
    assert again is not None and again["id"] != row["id"]
    assert repo.latest_for(a1, "req1")["id"] == again["id"]
    assert repo.latest_for(a1, "req1", status="declined")["id"] == row["id"]


@pytest.mark.pg_only
def test_list_filters_by_artifact_and_status(env):
    repo, engine, (a1, a2) = env
    r1 = _create(repo, engine, a1, "req1")
    _create(repo, engine, a2, "req2")
    with engine.begin() as conn:
        done = repo.create(conn, artifact_id=a1, requester_user_id="req2", message="x")
        repo.transition(conn, done["id"], to="approved", decided_by="u", granted_level="read")
    pending_a1 = repo.list(artifact_id=a1)
    assert [r["id"] for r in pending_a1] == [r1["id"]]
    assert pending_a1[0]["requester_name"] == "Req One" and pending_a1[0]["requester_email"] == "req1@test.com"
    assert len(repo.list()) == 2
    assert [r["status"] for r in repo.list(artifact_id=a1, status="approved")] == ["approved"]
    assert len(repo.list(artifact_id=a1, status=None)) == 2


@pytest.mark.pg_only
def test_list_filters_owner_in_sql(env):
    repo, engine, (a1, _a2) = env
    _create(repo, engine, a1, "req1")
    owner = repo.list()[0]["artifact_owner_user_id"]
    assert len(repo.list(owner_user_id=owner)) == 1
    assert repo.list(owner_user_id="nobody") == []
    assert len(repo.list(limit=1)) == 1


def test_duckdb_backend_raises_requires_postgres(state_backend, seeded_app_both):
    if state_backend != "duckdb":
        pytest.skip("DuckDB-only assertion")
    from src.repositories import RequiresPostgresBackend, artifact_access_requests_repo

    with pytest.raises(RequiresPostgresBackend):
        artifact_access_requests_repo()
