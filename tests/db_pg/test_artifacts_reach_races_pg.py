"""Reach writes vs. a concurrent loss of authority (formal/artifact_sharing).

TLC counterexample to ``NoUnauthorisedWrite`` in
``formal/artifact_sharing/ArtifactSharing.tla``: the visibility and
data-settings writes authorised the caller in the route dependency, BEFORE
taking the artifact's reach lock, and never again under it. A transfer (or a
revoked Editor grant) that committed while the write waited for the lock then
let a former owner / Editor change who the artifact's data reaches. The
sharing PUT already re-authorised under the lock; these tests pin the same for
the service writes.

Each test is deterministic: the competing request is paused INSIDE the reach
lock (a one-shot latch on a function it calls there), the write under test is
started and observed waiting on the advisory lock in ``pg_locks``, and only
then is the competitor released to commit.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
import sqlalchemy as sa

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def fake_store(monkeypatch) -> FakeObjectStore:
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    return store


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch, fake_store):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def env(state_backend, seeded_app_both, fake_store):
    if state_backend != "pg":
        pytest.skip("Artifacts are Postgres-only (A3 ratchet)")
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="bob1", email="bob@test.com", name="Bob")
    users_repo().create(id="carol1", email="carol@test.com", name="Carol")
    c = seeded_app_both["client"]
    owner = _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# Doc"}, headers=owner).json()
    return {
        "c": c,
        "owner": owner,
        "editor": _auth(create_access_token("carol1", "carol@test.com")),
        "admin": _auth(seeded_app_both["admin_token"]),
        "pid": pub["id"],
    }


def _pause_first_call(monkeypatch, target: str) -> tuple[threading.Event, threading.Event]:
    """Make the FIRST call to ``target`` (``module:attr``) block until released.

    Returns ``(paused, go)``. Later calls pass straight through, so the write
    under test, which may call the same function, is never held."""
    module_name, attr = target.split(":")
    import importlib

    module = importlib.import_module(module_name)
    real: Callable[..., Any] = getattr(module, attr)
    paused, go = threading.Event(), threading.Event()
    latch = threading.Lock()
    state = {"first": True}

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        with latch:
            first, state["first"] = state["first"], False
        if first:
            paused.set()
            assert go.wait(20), "the competing request was never released"
        return real(*args, **kwargs)

    monkeypatch.setattr(module, attr, wrapper)
    return paused, go


def _wait_for_lock_waiter() -> None:
    """Block until some session waits on an advisory lock — the write under
    test queued behind the paused competitor's reach lock."""
    from src.repositories import artifacts_repo

    engine = artifacts_repo().engine
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        with engine.connect() as conn:
            waiting = conn.execute(
                sa.text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted")
            ).scalar_one()
        if waiting:
            return
        time.sleep(0.05)
    raise AssertionError("the write under test never waited on the reach lock")


def _race(first: Callable[[], Any], second: Callable[[], Any], paused: threading.Event, go: threading.Event):
    """Run ``first`` until it pauses inside the lock, start ``second`` and
    wait until it queues on the lock, then let ``first`` commit."""
    out: dict[str, Any] = {}
    t1 = threading.Thread(target=lambda: out.__setitem__("first", first()))
    t1.start()
    assert paused.wait(20), "the competing request never reached its pause point"
    t2 = threading.Thread(target=lambda: out.__setitem__("second", second()))
    t2.start()
    _wait_for_lock_waiter()
    go.set()
    t1.join(30)
    t2.join(30)
    return out["first"], out["second"]


def test_former_owner_cannot_make_artifact_public_after_transfer(env, monkeypatch):
    """TLC trace: A authorised as owner -> admin transfers to B (commits) ->
    A's set_visibility takes the lock and writes. It must be refused."""
    c, pid = env["c"], env["pid"]
    # transfer_ownership calls audience_covers inside the reach lock.
    paused, go = _pause_first_call(monkeypatch, "src.artifacts.audience:audience_covers")

    transfer, visibility = _race(
        lambda: c.post(
            f"/api/admin/artifacts/{pid}/transfer-ownership",
            json={"new_owner_user_id": "bob1"},
            headers=env["admin"],
        ),
        lambda: c.put(f"/api/artifacts/{pid}/visibility", json={"visibility": "public"}, headers=env["owner"]),
        paused,
        go,
    )

    from src.repositories import artifacts_repo

    assert transfer.status_code == 200, transfer.text
    row = artifacts_repo().get(pid)
    assert row["owner_user_id"] == "bob1"
    assert visibility.status_code in (403, 404), visibility.text
    assert row["visibility"] != "public", "a former owner changed the new owner's artifact"


def test_revoked_editor_cannot_change_data_settings(env, monkeypatch):
    """TLC trace: M authorised as Editor (direct manage grant) -> the owner's
    sharing PUT revokes M (commits) -> M's set_data_settings takes the lock
    and writes. It must be refused."""
    c, pid = env["c"], env["pid"]
    r = c.put(
        f"/api/sharing/artifact/{pid}",
        json={"users": [{"email": "carol@test.com", "level": "manage"}]},
        headers=env["owner"],
    )
    assert r.status_code == 200, r.text
    from src.repositories import artifacts_repo

    before = artifacts_repo().get(pid)
    # The sharing PUT calls _guard_artifact_audience inside the reach lock.
    paused, go = _pause_first_call(monkeypatch, "app.api.sharing:_guard_artifact_audience")

    revoke, settings = _race(
        lambda: c.put(f"/api/sharing/artifact/{pid}", json={"users": []}, headers=env["owner"]),
        lambda: c.put(f"/api/artifacts/{pid}/data-settings", json={"remote_allowed": True}, headers=env["editor"]),
        paused,
        go,
    )

    assert revoke.status_code == 200, revoke.text
    assert artifacts_repo().user_level(pid, "carol1") is None
    assert settings.status_code in (403, 404), settings.text
    after = artifacts_repo().get(pid)
    assert bool(after["remote_allowed"]) == bool(before["remote_allowed"])


def test_admin_still_changes_reach_of_someone_elses_artifact(env):
    """The re-check keeps Admin god-mode: admin authority is group
    membership, not a per-artifact fact the reach lock serialises."""
    c, pid = env["c"], env["pid"]
    r = c.put(f"/api/artifacts/{pid}/visibility", json={"visibility": "public"}, headers=env["admin"])
    assert r.status_code == 200, r.text
    r = c.put(f"/api/artifacts/{pid}/data-settings", json={"remote_allowed": True}, headers=env["admin"])
    assert r.status_code == 200, r.text


def _race_admin_revoke(request: Callable[[], Any], pid: str) -> Any:
    """Hold the artifact's reach lock, start ``request`` (an admin's write,
    authorised as Admin before the lock), wait until it queues on the lock,
    revoke admin1's Admin membership, then release the lock.

    TLC-style trace for "losing Admin membership mid-request": the write
    must re-check Admin under the lock, not trust the pre-lock answer."""
    from src.repositories import artifacts_repo, user_group_members_repo, user_groups_repo

    admin_group = user_groups_repo().get_by_name("Admin")
    out: dict[str, Any] = {}
    with artifacts_repo().reach_lock(pid):
        t = threading.Thread(target=lambda: out.__setitem__("r", request()))
        t.start()
        _wait_for_lock_waiter()
        assert user_group_members_repo().remove_member("admin1", admin_group["id"])
    t.join(30)
    return out["r"]


def test_revoked_admin_cannot_change_visibility(env):
    from src.repositories import artifacts_repo

    c, pid = env["c"], env["pid"]
    r = _race_admin_revoke(
        lambda: c.put(f"/api/artifacts/{pid}/visibility", json={"visibility": "public"}, headers=env["admin"]),
        pid,
    )
    assert r.status_code in (403, 404), r.text
    assert artifacts_repo().get(pid)["visibility"] != "public"


def test_revoked_admin_cannot_change_data_settings(env):
    from src.repositories import artifacts_repo

    c, pid = env["c"], env["pid"]
    before = bool(artifacts_repo().get(pid)["remote_allowed"])
    r = _race_admin_revoke(
        lambda: c.put(f"/api/artifacts/{pid}/data-settings", json={"remote_allowed": not before}, headers=env["admin"]),
        pid,
    )
    assert r.status_code in (403, 404), r.text
    assert bool(artifacts_repo().get(pid)["remote_allowed"]) == before


def test_revoked_admin_cannot_share(env):
    from src.repositories import artifacts_repo

    c, pid = env["c"], env["pid"]
    r = _race_admin_revoke(
        lambda: c.put(
            f"/api/sharing/artifact/{pid}",
            json={"users": [{"email": "bob@test.com", "level": "manage"}]},
            headers=env["admin"],
        ),
        pid,
    )
    assert r.status_code in (403, 404), r.text
    assert artifacts_repo().user_level(pid, "bob1") is None


def test_revoked_admin_cannot_transfer_ownership(env):
    from src.repositories import artifacts_repo

    c, pid = env["c"], env["pid"]
    owner = artifacts_repo().get(pid)["owner_user_id"]
    r = _race_admin_revoke(
        lambda: c.post(
            f"/api/admin/artifacts/{pid}/transfer-ownership",
            json={"new_owner_user_id": "bob1"},
            headers=env["admin"],
        ),
        pid,
    )
    assert r.status_code in (403, 404), r.text
    assert artifacts_repo().get(pid)["owner_user_id"] == owner
