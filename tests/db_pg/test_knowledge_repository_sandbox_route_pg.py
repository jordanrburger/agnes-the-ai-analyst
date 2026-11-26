from __future__ import annotations

from types import SimpleNamespace

import pytest
import sqlalchemy as sa
import yaml

from tests.db_pg.test_knowledge_repository_isolation_pg import ZERO, _bearer, _commit, _pat, _pkt, _push_body

pytestmark = pytest.mark.pg

ROUTE = "/api/broker/knowledge-repository"
LEASE = "/api/me/knowledge-repository/lease"


def _config(tmp_path, *, scout_runtime: bool = True) -> None:
    from app import instance_config

    (tmp_path / "state" / "instance.yaml").write_text(
        yaml.dump(
            {
                "knowledge_repository": {"enabled": True, "include_groups": ["Scouts"]},
                "features": {"scout_runtime": scout_runtime},
            }
        )
    )
    instance_config._instance_config = None


@pytest.fixture
def world(tmp_path, monkeypatch, pg_engine):
    from src.repositories import agents_repo, user_group_members_repo, user_groups_repo, users_repo
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, _admin = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _config(tmp_path)
    users_repo().create(id="other1", email="other@test.com", name="Other")
    scouts = user_groups_repo().create(name="Scouts", description="rollout")
    for user_id in ("analyst1", "other1"):
        user_group_members_repo().add_member(user_id, scouts["id"], source="system_seed")
    agents_repo().create(id="cos", owner_user_id="analyst1", name="Chief of Staff", slug="cos")
    owner = _pat("analyst1", "analyst@test.com")
    client.post("/api/me/knowledge-repository", headers=_bearer(owner)).raise_for_status()
    return SimpleNamespace(client=client, owner=owner, work=tmp_path / "vault", engine=pg_engine, tmp=tmp_path)


def _ticket(email: str, agent_id: str | None, scope: str = "main") -> tuple[str, str]:
    from app.chat.types import Surface
    from src.repositories import chat_session_repo, ticket_repo

    session = chat_session_repo().create_session(user_email=email, surface=Surface.WEB, agent_id=agent_id)
    return ticket_repo().mint(session.id, scope, ttl_seconds=600), session.id


def _open_run(run_id: str, session_id: str, status: str = "running") -> None:
    from src.repositories import agent_runs_repo

    agent_runs_repo().open_run(
        id=run_id,
        agent_id="cos",
        owner_user_id="analyst1",
        trigger_kind="api",
        prompt="research",
        status=status,
        session_id=session_id,
    )


def _push(world, ticket: str, old: str, name: str) -> tuple[int, bytes, str]:
    new = _commit(world.work, {f"notes/{name}.md": name}, name)
    response = world.client.post(
        f"{ROUTE}/git-receive-pack",
        headers={"Authorization": f"Bearer {ticket}", "Content-Type": "application/x-git-receive-pack-request"},
        content=_push_body(world.work, old, new),
    )
    return response.status_code, response.content, new


def _clone(world, ticket: str):
    return world.client.get(
        f"{ROUTE}/info/refs", params={"service": "git-upload-pack"}, headers={"Authorization": f"Bearer {ticket}"}
    )


def test_a_run_of_the_owners_agent_clones_and_pushes_under_a_server_held_lease(world):
    from src.repositories import agent_runs_repo, chat_session_repo

    ticket, session_id = _ticket("analyst@test.com", "cos")
    _open_run("run_scout0001", session_id)

    assert _clone(world, ticket).status_code == 200
    assert chat_session_repo().get_session(session_id).private_since is not None

    status, body, head = _push(world, ticket, ZERO, "phase-one")
    assert status == 200 and b"ok refs/heads/main" in body, body
    held = world.client.get(LEASE, headers=_bearer(world.owner)).json()
    assert held["held"] and held["holder_kind"] == "agnes" and held["holder_ref"] == "agnes:run_scout0001"
    generation = held["generation"]

    laptop = world.client.post(
        LEASE,
        json={"holder_kind": "laptop", "holder_ref": "laptop:mac", "holder_label": "mac"},
        headers=_bearer(world.owner),
    )
    assert laptop.status_code == 409 and laptop.json()["detail"]["code"] == "repository_lease_held"

    agent_runs_repo().close_run("run_scout0001", "failed", error_code="runner_gone")
    laptop = world.client.post(
        LEASE,
        json={"holder_kind": "laptop", "holder_ref": "laptop:mac", "holder_label": "mac"},
        headers=_bearer(world.owner),
    )
    assert laptop.status_code == 201, laptop.text
    assert laptop.json()["generation"] == generation + 1

    status, body, _new = _push(world, ticket, head, "after-the-run")
    assert status == 409 and b"repository_lease_held" in body


def test_a_session_that_is_not_the_owners_own_agent_cannot_clone(world):
    others, _ = _ticket("other@test.com", "cos")
    response = _clone(world, others)
    assert response.status_code == 403 and response.json()["detail"]["code"] == "knowledge_repository_not_your_agent"

    plain, _ = _ticket("analyst@test.com", None)
    assert _clone(world, plain).json()["detail"]["code"] == "knowledge_repository_not_your_agent"

    wrong_scope, _ = _ticket("analyst@test.com", "cos", scope="git")
    assert _clone(world, wrong_scope).status_code == 401

    mine, _ = _ticket("analyst@test.com", "cos")
    _config(world.tmp, scout_runtime=False)
    assert _clone(world, mine).status_code == 404


def test_a_session_that_cannot_be_private_cannot_clone(world):
    from src.repositories import chat_session_repo

    ticket, session_id = _ticket("analyst@test.com", "cos")
    with world.engine.begin() as conn:
        conn.execute(sa.text("UPDATE chat_sessions SET origin = 'agent_pat' WHERE id = :s"), {"s": session_id})
    response = _clone(world, ticket)
    assert response.status_code == 403 and response.json()["detail"]["code"] == "session_not_private"
    assert chat_session_repo().get_session(session_id).private_since is None


def test_a_slack_direct_message_cannot_clone_the_private_notes(world):
    ticket, session_id = _ticket("analyst@test.com", "cos")
    with world.engine.begin() as conn:
        conn.execute(sa.text("UPDATE chat_sessions SET origin = 'slack_dm' WHERE id = :s"), {"s": session_id})
    response = _clone(world, ticket)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "knowledge_repository_private_notes_excluded"


def test_a_conversation_lease_becomes_the_runs_once_a_run_starts(world):
    from src.knowledge_repository import sandbox_route

    ticket, session_id = _ticket("analyst@test.com", "cos")
    assert world.client.post(f"{ROUTE}/lease", headers={"Authorization": f"Bearer {ticket}"}).status_code == 201
    assert world.client.get(LEASE, headers=_bearer(world.owner)).json()["holder_ref"] == f"agnes:{session_id}"

    _open_run("run_scout0004", session_id, status="queued")
    assert sandbox_route.ends_on_crash(session_id)
    status, body, _head = _push(world, ticket, ZERO, "after-run-start")
    assert status == 200 and b"ok refs/heads/main" in body, body
    assert world.client.get(LEASE, headers=_bearer(world.owner)).json()["holder_ref"] == "agnes:run_scout0004"


def test_the_server_holder_prefix_is_reserved(world):
    response = world.client.post(
        LEASE,
        json={"holder_kind": "agnes", "holder_ref": "agnes:run_forged", "holder_label": "x"},
        headers=_bearer(world.owner),
    )
    assert response.status_code == 422 and response.json()["detail"]["code"] == "reserved_lease_holder"


def test_keep_alive_renews_a_live_runs_lease_and_frees_an_ended_one(world):
    from src.knowledge_repository import sandbox_route
    from src.repositories import agent_runs_repo

    ticket, session_id = _ticket("analyst@test.com", "cos")
    _open_run("run_scout0002", session_id, status="queued")
    assert world.client.post(f"{ROUTE}/lease", headers={"Authorization": f"Bearer {ticket}"}).status_code == 201
    with world.engine.begin() as conn:
        conn.execute(sa.text("UPDATE knowledge_repository_leases SET expires_at = now() + interval '1 minute'"))

    sandbox_route.keep_alive([session_id])
    with world.engine.connect() as conn:
        left = conn.execute(sa.text("SELECT expires_at - now() FROM knowledge_repository_leases")).scalar()
    assert left.total_seconds() > 15 * 60

    agent_runs_repo().close_run("run_scout0002", "succeeded")
    sandbox_route.keep_alive([])
    assert world.client.get(LEASE, headers=_bearer(world.owner)).json()["holder_kind"] is None


def test_a_fetch_of_the_owners_repository_returns_its_pack(world):
    ticket, session_id = _ticket("analyst@test.com", "cos")
    _open_run("run_scout0003", session_id)
    _status, _body, head = _push(world, ticket, ZERO, "note")
    response = world.client.post(
        f"{ROUTE}/git-upload-pack",
        headers={"Authorization": f"Bearer {ticket}", "Content-Type": "application/x-git-upload-pack-request"},
        content=_pkt(f"want {head}\n".encode()) + b"0000" + _pkt(b"done\n"),
    )
    assert response.status_code == 200 and b"PACK" in response.content


def test_a_run_started_by_outside_text_clones_but_cannot_push_or_take_the_lease(world):
    from app.chat.types import Surface
    from src.repositories import chat_session_repo, ticket_repo

    session = chat_session_repo().create_session(
        user_email="analyst@test.com", surface=Surface.WEB, agent_id="cos", origin="webhook"
    )
    ticket = ticket_repo().mint(session.id, "main", ttl_seconds=600)
    _open_run("run_scout0009", session.id)

    status, body, _new = _push(world, ticket, ZERO, "steered")
    assert status == 403 and b"outside_text_run" in body
    advert = world.client.get(
        f"{ROUTE}/info/refs", params={"service": "git-receive-pack"}, headers={"Authorization": f"Bearer {ticket}"}
    )
    assert advert.status_code == 403
    lease = world.client.post(f"{ROUTE}/lease", headers={"Authorization": f"Bearer {ticket}"})
    assert lease.status_code == 403
    assert b"outside_text_run" not in _clone(world, ticket).content
