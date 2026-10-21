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


def _waiting_on_the_repository_row(engine) -> bool:
    with engine.connect() as conn:
        waiting = conn.execute(
            sa.text(
                "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                "AND query LIKE '%FROM knowledge_repositories WHERE user_id = %FOR UPDATE%'"
            )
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

    held = _acquire(world, "agnes:run-1", kind="agnes")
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

    taken = _acquire(world, "agnes:run-2", kind="agnes")
    assert taken.status_code == 201, taken.text
    new = taken.json()
    assert new["generation"] == old["generation"] + 1 and new["took_over"] is True

    assert b"ng refs/heads/main repository_lease_lost" in _push(world, "stale", old)
    stale_generation = {**new, "generation": old["generation"]}
    assert b"ng refs/heads/main repository_lease_lost" in _push(world, "stale-generation", stale_generation)
    renew = world.client.post(f"{LEASE}/renew", headers={**_bearer(world.owner), "X-Agnes-Lease-Token": old["token"]})
    assert renew.status_code == 409 and renew.json()["detail"]["code"] == "repository_lease_lost"
    assert b"ok refs/heads/main" in _push(world, "current", new)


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

    in_flight = lease.PushFence("analyst1", None, None)
    assert in_flight.enter() is None
    granted: list[lease.Grant] = []
    acquirer = threading.Thread(
        target=lambda: granted.append(
            lease.acquire("analyst1", holder_kind="laptop", holder_ref="laptop:mac", holder_label="mac")
        )
    )
    acquirer.start()
    wait_until(lambda: _waiting_on_the_repository_row(world.engine), timeout=10)
    assert acquirer.is_alive() and not granted
    in_flight.exit()
    acquirer.join(timeout=10)
    assert granted and granted[0].state["enforced"] is True

    late = lease.PushFence("analyst1", None, None)
    assert late.enter() == "repository_lease_not_held"
