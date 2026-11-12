from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
import yaml

from tests._wait import wait_until
from tests.db_pg.test_knowledge_repository_isolation_pg import ZERO, _basic, _bearer, _commit, _pat, _push_body

pytestmark = pytest.mark.pg

LEASE = "/api/me/knowledge-repository/lease"


@pytest.fixture
def world(tmp_path, monkeypatch, pg_engine):
    from app import instance_config
    from src.repositories import user_group_members_repo, user_groups_repo
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_session = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    (tmp_path / "state" / "instance.yaml").write_text(
        yaml.dump({"knowledge_repository": {"enabled": True, "include_groups": ["Scouts"]}})
    )
    instance_config._instance_config = None
    scouts = user_groups_repo().create(name="Scouts", description="rollout")
    user_group_members_repo().add_member("analyst1", scouts["id"], source="system_seed")
    owner = _pat("analyst1", "analyst@test.com")
    client.post("/api/me/knowledge-repository", headers=_bearer(owner)).raise_for_status()
    return SimpleNamespace(
        client=client, owner=owner, admin=admin_session, work=tmp_path / "vault", engine=pg_engine, head=ZERO
    )


def _acquire(world, holder_ref: str, kind: str = "laptop"):
    return world.client.post(
        LEASE,
        json={"holder_kind": kind, "holder_ref": holder_ref, "holder_label": holder_ref},
        headers=_bearer(world.owner),
    )


def _push(world, name: str, grant: dict | None = None):
    new = _commit(world.work, {f"notes/{name}.md": name}, name)
    headers = {**_basic(world.owner), "Content-Type": "application/x-git-receive-pack-request"}
    if grant is not None:
        headers["X-Agnes-Lease-Token"] = grant["token"]
        headers["X-Agnes-Lease-Generation"] = str(grant["generation"])
    response = world.client.post(
        "/knowledge-repository.git/git-receive-pack", headers=headers, content=_push_body(world.work, world.head, new)
    )
    if b"ok refs/heads/main" in response.content:
        world.head = new
    return response.content


def _waiting_on_the_repository_lock(engine) -> bool:
    with engine.connect() as conn:
        waiting = conn.execute(
            sa.text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND wait_event = 'advisory'")
        ).scalar()
    return bool(waiting)


def _expire(world) -> None:
    with world.engine.begin() as conn:
        conn.execute(sa.text("UPDATE knowledge_repository_leases SET expires_at = now() - interval '1 minute'"))


def test_a_repository_without_a_lease_takes_pushes_until_the_first_lease(world):
    assert b"ok refs/heads/main" in _push(world, "before")
    assert world.client.get(LEASE, headers=_bearer(world.owner)).json()["enforced"] is False

    laptop = _acquire(world, "laptop:mac")
    assert laptop.status_code == 201, laptop.text
    grant = laptop.json()
    assert grant["generation"] == 1 and grant["enforced"] is True

    held = _acquire(world, "laptop:air")
    assert held.status_code == 409
    detail = held.json()["detail"]
    assert detail["code"] == "repository_lease_held" and detail["holder"]["holder_label"] == "laptop:mac"
    assert grant["token"] not in held.text

    assert b"ng refs/heads/main repository_lease_not_held" in _push(world, "unleased")
    assert b"ok refs/heads/main" in _push(world, "leased", grant)

    world.client.request(
        "DELETE", LEASE, headers={**_bearer(world.owner), "X-Agnes-Lease-Token": grant["token"]}
    ).raise_for_status()
    assert b"ng refs/heads/main repository_lease_not_held" in _push(world, "after-release")


def test_an_expired_lease_is_taken_over_and_its_old_holder_is_fenced(world):
    old = _acquire(world, "laptop:mac").json()
    _expire(world)
    late_release = world.client.request(
        "DELETE", LEASE, headers={**_bearer(world.owner), "X-Agnes-Lease-Token": old["token"]}
    )
    assert late_release.status_code == 409 and late_release.json()["detail"]["code"] == "repository_lease_lost"

    taken = _acquire(world, "laptop:air")
    assert taken.status_code == 201, taken.text
    new = taken.json()
    assert new["generation"] == old["generation"] + 1 and new["took_over"] is True

    assert b"ng refs/heads/main repository_lease_lost" in _push(world, "stale", old)
    stale_generation = {**new, "generation": old["generation"]}
    assert b"ng refs/heads/main repository_lease_lost" in _push(world, "stale-generation", stale_generation)
    renew = world.client.post(f"{LEASE}/renew", headers={**_bearer(world.owner), "X-Agnes-Lease-Token": old["token"]})
    assert renew.status_code == 409 and renew.json()["detail"]["code"] == "repository_lease_lost"
    assert b"ok refs/heads/main" in _push(world, "current", new)


def test_the_flush_probe_git_sends_before_a_large_push_passes_but_the_push_still_meets_every_check(world):
    probe = {"Content-Type": "application/x-git-receive-pack-request"}
    url = "/knowledge-repository.git/git-receive-pack"
    assert world.client.post(url, headers=probe, content=b"0000").status_code == 401

    grant = _acquire(world, "laptop:mac").json()
    answered = world.client.post(url, headers={**probe, **_basic(world.owner)}, content=b"0000")
    assert answered.status_code == 200 and answered.content == b""
    assert answered.headers["content-type"] == "application/x-git-receive-pack-result"
    assert world.client.get("/api/me/knowledge-repository", headers=_bearer(world.owner)).json()["head_sha"] is None

    assert b"ng refs/heads/main repository_lease_not_held" in _push(world, "probed-unleased")
    assert b"ok refs/heads/main" in _push(world, "probed-leased", grant)


def test_the_owner_force_release_fences_a_wedged_holder(world):
    wedged = _acquire(world, "laptop:mac").json()

    world.client.request("DELETE", LEASE, params={"force": True}, headers=_bearer(world.owner)).raise_for_status()

    state = world.client.get(LEASE, headers=_bearer(world.owner)).json()
    assert state["held"] is False and state["generation"] == wedged["generation"] + 1
    assert b"ng refs/heads/main repository_lease_lost" in _push(world, "wedged", wedged)
    admin = world.client.request("DELETE", LEASE, params={"force": True}, headers=_bearer(world.admin))
    assert admin.status_code == 404


def test_the_first_lease_waits_for_an_unleased_push_already_updating_the_ref(world):
    from src.knowledge_repository import lease
    from src.knowledge_repository.locks import writer_lock

    from src.db_pg import get_engine

    pooled = get_engine().pool.checkedout()
    in_flight = writer_lock("analyst1")
    assert in_flight.acquire(blocking=False)
    assert get_engine().pool.checkedout() == pooled
    assert lease.push_refusal("analyst1", None, None) is None
    granted: list[lease.Grant] = []
    acquirer = threading.Thread(
        target=lambda: granted.append(
            lease.acquire("analyst1", holder_kind="laptop", holder_ref="laptop:mac", holder_label="mac")
        )
    )
    acquirer.start()
    wait_until(lambda: _waiting_on_the_repository_lock(world.engine), timeout=10)
    assert acquirer.is_alive() and not granted
    assert not writer_lock("analyst1").acquire(blocking=False)
    in_flight.release()
    acquirer.join(timeout=10)
    assert granted and granted[0].state["enforced"] is True

    assert lease.push_refusal("analyst1", None, None) == "repository_lease_not_held"


def test_a_write_on_another_replica_keeps_pushes_and_erases_out(world):
    from src.knowledge_repository import service
    from src.knowledge_repository.locks import advisory_key, writer_lock

    with world.engine.connect() as other_replica:
        assert other_replica.execute(
            sa.text("SELECT pg_try_advisory_lock(:k)"), {"k": advisory_key("analyst1")}
        ).scalar()
        other_replica.commit()
        assert not writer_lock("analyst1").acquire(blocking=False)
        assert b"repository_busy" in _push(world, "while-busy")
        with pytest.raises(service.RepositoryRefusal) as refused:
            service.set_local_only_paths("analyst1", ["trading/"])
        assert refused.value.code == "repository_busy"
        other_replica.execute(sa.text("SELECT pg_advisory_unlock(:k)"), {"k": advisory_key("analyst1")})
        other_replica.commit()
    assert b"ok refs/heads/main" in _push(world, "after")


def test_concurrent_writes_are_capped_without_touching_the_app_pool(world):
    from src.db_pg import get_engine
    from src.knowledge_repository.locks import writer_lock
    from src.repositories.knowledge_repository_leases_pg import MAX_CONCURRENT_WRITES

    pooled = get_engine().pool.checkedout()
    others = [writer_lock(f"writer-{n}") for n in range(MAX_CONCURRENT_WRITES)]
    try:
        assert all(lock.acquire(blocking=False) for lock in others)
        assert get_engine().pool.checkedout() == pooled
        assert b"repository_busy" in _push(world, "over-the-cap")
    finally:
        for lock in others:
            lock.release()
    assert b"ok refs/heads/main" in _push(world, "under-the-cap")
