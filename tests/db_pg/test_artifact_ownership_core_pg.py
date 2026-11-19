from __future__ import annotations

import threading

import pytest
import sqlalchemy as sa

from app.api.artifacts_admin import transfer_ownership_locked
from src.artifacts.ownership import TransferNotApplied, transfer_ownership
from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("Artifacts are Postgres-only (A3 ratchet)")
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: FakeObjectStore())
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    from src.repositories import artifacts_repo, users_repo

    for uid in ("bob1", "carol1", "dave1"):
        users_repo().create(id=uid, email=f"{uid}@test.com", name=uid)
    c = seeded_app_both["client"]
    pub = c.post("/api/artifacts", json={"markdown": "# Doc"}, headers=_auth(seeded_app_both["analyst_token"]))
    assert pub.status_code == 201, pub.text
    body = pub.json()
    return {"c": c, "pid": body["id"], "owner": body["owner_user_id"], "repo": artifacts_repo()}


def _grants(env, mapping):
    repo = env["repo"]
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, env["pid"], mapping, actor_id=env["owner"])


def _grant_rows(env):
    with env["repo"].engine.connect() as conn:
        return {
            r["user_id"]: (r["level"], r["assigned_at"])
            for r in conn.execute(
                sa.text("SELECT user_id, level, assigned_at FROM artifact_user_grants WHERE artifact_id = :p"),
                {"p": env["pid"]},
            ).mappings()
        }


def _offer(env, from_user, to_user):
    from src.repositories import artifact_ownership_transfers_repo

    with env["repo"].engine.begin() as conn:
        return artifact_ownership_transfers_repo().create(
            conn, artifact_id=env["pid"], from_user_id=from_user, to_user_id=to_user, message=""
        )


def _core(env, new_owner, **kw):
    return transfer_ownership(env["repo"], env["pid"], new_owner, precheck=lambda: None, check=lambda pub: None, **kw)


def test_admin_defaults_transfer_as_before(env):
    _grants(env, {"bob1": "read", "carol1": "contribute"})
    before = env["repo"].get(env["pid"])["share_generation"]
    transfer_ownership_locked(env["repo"], env["pid"], "bob1", precheck=lambda: None, check=lambda pub: None)
    row = env["repo"].get(env["pid"])
    assert row["owner_user_id"] == "bob1" and row["share_generation"] == before + 1
    assert set(_grant_rows(env)) == {"carol1"}


def test_previous_owner_gets_direct_manage_and_other_grants_keep_timestamps(env):
    _grants(env, {"carol1": "read", "dave1": "contribute"})
    before = _grant_rows(env)
    result = _core(env, "bob1", previous_owner_role="manage")
    after = _grant_rows(env)
    assert result.applied and result.previous_owner_id == env["owner"]
    assert after[env["owner"]][0] == "manage"
    assert after["carol1"] == before["carol1"] and after["dave1"] == before["dave1"]


def test_audience_includes_previous_owner_and_excludes_new_owner(env, monkeypatch):
    _grants(env, {"bob1": "read", "carol1": "read"})
    seen = {}
    import src.artifacts.audience as audience

    real = audience.audience_covers

    def spy(pub, *, grant_user_ids, **kw):
        seen["ids"] = list(grant_user_ids)
        return real(pub, grant_user_ids=grant_user_ids, **kw)

    monkeypatch.setattr(audience, "audience_covers", spy)
    _core(env, "bob1", previous_owner_role="manage")
    assert set(seen["ids"]) == {"carol1", env["owner"]}


def test_other_pending_offers_superseded_including_transfer_away_and_back(env):
    from src.repositories import artifact_ownership_transfers_repo

    offer = _offer(env, env["owner"], "carol1")
    transfer_ownership_locked(env["repo"], env["pid"], "bob1", precheck=lambda: None, check=lambda pub: None)
    transfer_ownership_locked(env["repo"], env["pid"], env["owner"], precheck=lambda: None, check=lambda pub: None)
    got = artifact_ownership_transfers_repo().get(offer["id"])
    assert got["status"] == "superseded" and got["close_reason"] == "owner_changed"


def test_agent_content_grants_by_previous_owner_removed(env):
    from src.repositories import agents_repo, artifact_agent_content_grants_repo

    agents_repo().create(id="agt_own", owner_user_id=env["owner"], name="Own", slug="own-bot")
    grants = artifact_agent_content_grants_repo()
    grants.grant(env["pid"], "agt_own", env["owner"])
    transfer_ownership_locked(env["repo"], env["pid"], "bob1", precheck=lambda: None, check=lambda pub: None)
    assert grants.list_grants(env["pid"]) == []


def test_hook_runs_on_core_connection_and_its_failure_rolls_everything_back(env):
    from src.repositories import artifact_ownership_transfers_repo

    repo = artifact_ownership_transfers_repo()
    offer = _offer(env, env["owner"], "bob1")
    seen = {}

    def hook(conn, pub):
        seen["owner"] = pub["owner_user_id"]
        assert repo.get_for_update(conn, offer["id"])["status"] == "pending"
        assert repo.transition(conn, offer["id"], to="accepted", decided_by="bob1")
        return {"transfer_id": offer["id"]}

    result = _core(env, "bob1", previous_owner_role="manage", in_transaction=hook)
    assert result.hook_result == {"transfer_id": offer["id"]} and seen["owner"] == env["owner"]
    assert repo.get(offer["id"])["status"] == "accepted"

    other = _offer(env, "bob1", "carol1")

    def failing(conn, pub):
        repo.transition(conn, other["id"], to="declined", decided_by="carol1")
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        transfer_ownership(
            env["repo"], env["pid"], "carol1", precheck=lambda: None, check=lambda pub: None, in_transaction=failing
        )
    assert repo.get(other["id"])["status"] == "pending"
    assert env["repo"].get(env["pid"])["owner_user_id"] == "bob1"


def test_hook_can_stop_the_transfer_and_keep_its_own_writes(env):
    from src.repositories import artifact_ownership_transfers_repo

    repo = artifact_ownership_transfers_repo()
    offer = _offer(env, env["owner"], "bob1")

    def hook(conn, pub):
        repo.transition(conn, offer["id"], to="superseded", decided_by=None, close_reason="trashed")
        raise TransferNotApplied("closed")

    result = _core(env, "bob1", in_transaction=hook)
    assert not result.applied and result.hook_result == "closed"
    assert repo.get(offer["id"])["status"] == "superseded"
    assert env["repo"].get(env["pid"])["owner_user_id"] == env["owner"]


def test_concurrent_share_and_transfer_do_not_deadlock(env):
    c, pid = env["c"], env["pid"]
    paused, go = threading.Event(), threading.Event()

    def hook(conn, pub):
        paused.set()
        assert go.wait(20)

    out = {}
    t1 = threading.Thread(
        target=lambda: out.__setitem__(
            "transfer", _core(env, "bob1", previous_owner_role="manage", in_transaction=hook)
        )
    )
    t1.start()
    assert paused.wait(20)

    def share():
        out["share"] = c.put(
            f"/api/sharing/artifact/{pid}",
            json={"users": [{"email": "carol1@test.com", "level": "read"}]},
            headers=_auth(__import__("app.auth.jwt", fromlist=["x"]).create_access_token(env["owner"], "x@test.com")),
        )

    t2 = threading.Thread(target=share)
    t2.start()
    from tests.db_pg.test_artifacts_reach_races_pg import _wait_for_lock_waiter

    _wait_for_lock_waiter()
    go.set()
    t1.join(30)
    t2.join(30)
    assert not t1.is_alive() and not t2.is_alive()
    assert out["transfer"].applied
    assert env["repo"].get(pid)["owner_user_id"] == "bob1"


def test_trashed_artifact_is_refused_for_admin_transfer(env):
    from fastapi import HTTPException

    with env["repo"].engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET status = 'trashed' WHERE id = :p"), {"p": env["pid"]})
    with pytest.raises(HTTPException) as caught:
        transfer_ownership_locked(env["repo"], env["pid"], "bob1", precheck=lambda: None, check=lambda pub: None)
    assert caught.value.status_code == 409 and caught.value.detail["error"] == "artifact_trashed"
    assert env["repo"].get(env["pid"])["owner_user_id"] == env["owner"]


def test_transfer_to_the_current_owner_keeps_their_agent_content_grants(env):
    from src.repositories import agents_repo, artifact_agent_content_grants_repo

    agents_repo().create(id="agt_self", owner_user_id=env["owner"], name="Self", slug="self-bot")
    grants = artifact_agent_content_grants_repo()
    grants.grant(env["pid"], "agt_self", env["owner"])
    transfer_ownership_locked(env["repo"], env["pid"], env["owner"], precheck=lambda: None, check=lambda pub: None)
    assert [g["agent_id"] for g in grants.list_grants(env["pid"])] == ["agt_self"]


def test_hook_can_close_an_offer_on_a_trashed_artifact(env):
    from src.repositories import artifact_ownership_transfers_repo

    repo = artifact_ownership_transfers_repo()
    offer = _offer(env, env["owner"], "bob1")
    with env["repo"].engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET status = 'trashed' WHERE id = :p"), {"p": env["pid"]})

    def hook(conn, pub):
        assert pub["status"] == "trashed"
        repo.transition(conn, offer["id"], to="cancelled", decided_by=None, close_reason="trashed")
        raise TransferNotApplied("closed")

    result = _core(env, "bob1", in_transaction=hook)
    assert not result.applied and result.hook_result == "closed"
    assert repo.get(offer["id"])["status"] == "cancelled"
    assert env["repo"].get(env["pid"])["owner_user_id"] == env["owner"]


def test_an_owner_carries_no_access_end_and_keeps_editor_after_handing_the_artifact_on(env):
    from datetime import UTC, datetime, timedelta

    from src.repositories import artifact_access_ends_repo

    ends = artifact_access_ends_repo()
    _grants(env, {"bob1": "read"})
    ends.set(env["pid"], "user", "bob1", datetime.now(UTC) + timedelta(days=1))
    _core(env, "bob1")
    assert ends.get(env["pid"], "user", "bob1") is None
    ends.set(env["pid"], "user", "bob1", datetime.now(UTC) + timedelta(days=1))
    _core(env, "carol1", previous_owner_role="manage")
    assert ends.get(env["pid"], "user", "bob1") is None and _grant_rows(env)["bob1"][0] == "manage"
