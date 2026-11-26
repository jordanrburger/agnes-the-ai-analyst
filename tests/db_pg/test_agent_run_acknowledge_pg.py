from __future__ import annotations

import contextlib
import uuid

import pytest

pytestmark = pytest.mark.pg_only

_SLUG = "nightly"
_ATTENTION = "/api/v1/agent-runs/attention"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _ack_url(run_id: str, slug: str = _SLUG) -> str:
    return f"/api/v1/agents/{slug}/runs/{run_id}/acknowledge"


def _seed() -> dict:
    from src.repositories import (
        agent_runs_repo,
        agent_schedules_repo,
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    with contextlib.suppress(Exception):
        user_group_members_repo().add_member("analyst1", everyone["id"], source="system_seed")
    with contextlib.suppress(Exception):
        resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="analyst1", name="Nightly", slug=_SLUG)
    schedule_id = f"sch_{uuid.uuid4().hex[:8]}"
    agent_schedules_repo().create(id=schedule_id, agent_id=agent_id, name="n", schedule="daily 06:00", prompt="p")
    run_id = f"run_{uuid.uuid4().hex[:8]}"
    agent_runs_repo().open_run(
        id=run_id,
        agent_id=agent_id,
        owner_user_id="analyst1",
        trigger_kind="schedule",
        prompt="p",
        trigger_ref=schedule_id,
    )
    agent_runs_repo().close_run(run_id, "failed", error_code="boom")
    return {"agent_id": agent_id, "run_id": run_id, "schedule_id": schedule_id, "everyone": everyone["id"]}


def _share_with(user_id: str, seeded: dict) -> None:
    from src.repositories import resource_grants_repo, user_group_members_repo

    with contextlib.suppress(Exception):
        user_group_members_repo().add_member(user_id, seeded["everyone"], source="system_seed")
    with contextlib.suppress(Exception):
        resource_grants_repo().create(seeded["everyone"], "agent", seeded["agent_id"], assigned_by="test")


def _grantee_token() -> str:
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="grantee1", email="grantee@test.com", name="Grantee")
    return create_access_token("grantee1", "grantee@test.com")


def _owner_badge(env) -> int:
    r = env["client"].get(_ATTENTION, headers=_auth(env["analyst_token"]))
    assert r.status_code == 200, r.text
    return r.json()["count"]


@pytest.fixture
def pg_env(seeded_app_both):
    if seeded_app_both["backend"] != "pg":
        pytest.skip("agent_runs is Postgres-only; the DuckDB 501 is asserted in tests/test_agent_runs_endpoint.py")
    return seeded_app_both


def test_the_owner_dismisses_their_own_run(pg_env):
    env = pg_env
    seeded = _seed()
    assert _owner_badge(env) == 1
    r = env["client"].post(_ack_url(seeded["run_id"]), headers=_auth(env["analyst_token"]))
    assert r.status_code == 200, r.text
    assert r.json()["needs_attention"] is False
    assert _owner_badge(env) == 0


def test_the_owner_takes_back_a_dismiss(pg_env):
    env = pg_env
    seeded = _seed()
    headers = _auth(env["analyst_token"])
    env["client"].post(_ack_url(seeded["run_id"]), headers=headers)
    assert _owner_badge(env) == 0
    r = env["client"].delete(_ack_url(seeded["run_id"]), headers=headers)
    assert r.status_code == 204, r.text
    assert _owner_badge(env) == 1
    assert env["client"].delete(_ack_url(seeded["run_id"]), headers=headers).status_code == 204


def test_a_grantee_cannot_reopen_the_owners_dismiss(pg_env):
    env = pg_env
    seeded = _seed()
    env["client"].post(_ack_url(seeded["run_id"]), headers=_auth(env["analyst_token"]))
    token = _grantee_token()
    _share_with("grantee1", seeded)
    r = env["client"].delete(_ack_url(seeded["run_id"], slug=seeded["agent_id"]), headers=_auth(token))
    assert r.status_code == 404, r.text
    assert _owner_badge(env) == 0


def test_the_agents_own_pat_may_dismiss(pg_env):
    from tests.db_pg.test_agent_run_outcome_pg import _mint_agent_pat

    env = pg_env
    seeded = _seed()
    token = _mint_agent_pat("analyst1", "analyst@test.com", seeded["agent_id"])
    r = env["client"].post(_ack_url(seeded["run_id"]), headers=_auth(token))
    assert r.status_code == 200, r.text
    assert _owner_badge(env) == 0


def _grantee_run(seeded: dict) -> str:
    from src.repositories import agent_runs_repo

    run_id = f"run_{uuid.uuid4().hex[:8]}"
    agent_runs_repo().open_run(
        id=run_id,
        agent_id=seeded["agent_id"],
        owner_user_id="analyst1",
        trigger_kind="api",
        prompt="grantee asks",
        triggered_by_user_id="grantee1",
    )
    agent_runs_repo().close_run(run_id, "failed", error_code="boom")
    return run_id


def test_a_grantee_who_may_run_the_agent_cannot_silence_the_owner(pg_env):
    env = pg_env
    seeded = _seed()
    token = _grantee_token()
    _share_with("grantee1", seeded)

    r = env["client"].post(_ack_url(seeded["run_id"], slug=seeded["agent_id"]), headers=_auth(token))
    assert r.status_code == 404, r.text
    assert r.json()["detail"]["code"] == "run_not_found"
    assert _owner_badge(env) == 1

    from src.repositories import agent_runs_repo

    assert agent_runs_repo().get(seeded["run_id"])["acknowledged_at"] is None


def test_a_grantee_cannot_acknowledge_even_a_run_they_started(pg_env):
    env = pg_env
    seeded = _seed()
    token = _grantee_token()
    _share_with("grantee1", seeded)
    own = _grantee_run(seeded)
    r = env["client"].post(_ack_url(own, slug=seeded["agent_id"]), headers=_auth(token))
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "agent_run_acknowledge_owner_only"


def test_an_admin_the_agent_is_shared_with_cannot_silence_the_owner(pg_env):
    env = pg_env
    seeded = _seed()
    _share_with("admin1", seeded)
    r = env["client"].post(_ack_url(seeded["run_id"], slug=seeded["agent_id"]), headers=_auth(env["admin_token"]))
    assert r.status_code == 404, r.text
    assert _owner_badge(env) == 1


def test_the_owner_reads_every_run_including_a_grantees(pg_env):
    env = pg_env
    seeded = _seed()
    _grantee_token()
    _share_with("grantee1", seeded)
    own = _grantee_run(seeded)
    listed = env["client"].get(f"/api/v1/agents/{_SLUG}/runs", headers=_auth(env["analyst_token"]))
    assert listed.status_code == 200, listed.text
    assert {r["id"] for r in listed.json()["data"]} == {seeded["run_id"], own}
    detail = env["client"].get(f"/api/v1/agents/{_SLUG}/runs/{own}", headers=_auth(env["analyst_token"]))
    assert detail.status_code == 200, detail.text


def test_a_stranger_gets_the_same_404_as_for_any_foreign_agent(pg_env):
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    env = pg_env
    seeded = _seed()
    users_repo().create(id="stranger1", email="stranger@test.com", name="Stranger")
    token = create_access_token("stranger1", "stranger@test.com")
    r = env["client"].post(_ack_url(seeded["run_id"], slug=seeded["agent_id"]), headers=_auth(token))
    assert r.status_code == 404, r.text
    assert _owner_badge(env) == 1


def test_a_grantees_dismiss_all_clears_nothing_of_the_owners(pg_env):
    env = pg_env
    seeded = _seed()
    token = _grantee_token()
    _share_with("grantee1", seeded)
    for body in (None, {"schedule_id": seeded["schedule_id"]}):
        r = env["client"].post(f"{_ATTENTION}/acknowledge", json=body, headers=_auth(token))
        assert r.status_code == 200, r.text
        assert r.json() == {"acknowledged": 0, "count": 0}
    assert _owner_badge(env) == 1


def test_dismissing_a_stuck_run_clears_the_badge_but_keeps_its_outcome_open(pg_env):
    from datetime import UTC, datetime, timedelta

    from src.repositories import agent_runs_repo, agent_schedules_repo

    env = pg_env
    seeded = _seed()
    agent_runs_repo().acknowledge(seeded["run_id"], "analyst1")
    hourly = f"sch_{uuid.uuid4().hex[:8]}"
    agent_schedules_repo().create(id=hourly, agent_id=seeded["agent_id"], name="h", schedule="every 1h", prompt="p")
    stuck_id = f"run_{uuid.uuid4().hex[:8]}"
    agent_runs_repo().open_run(
        id=stuck_id,
        agent_id=seeded["agent_id"],
        owner_user_id="analyst1",
        trigger_kind="schedule",
        prompt="p",
        trigger_ref=hourly,
        started_at=datetime.now(UTC) - timedelta(hours=2),
    )
    agent_runs_repo().mark_running(stuck_id)
    assert _owner_badge(env) == 1

    r = env["client"].post(_ack_url(stuck_id), headers=_auth(env["analyst_token"]))
    assert r.status_code == 200, r.text
    assert r.json()["stuck_dismissed_at"] is not None
    assert _owner_badge(env) == 0
    assert agent_runs_repo().get(stuck_id)["acknowledged_at"] is None
