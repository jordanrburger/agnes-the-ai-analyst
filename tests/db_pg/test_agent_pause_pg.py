from __future__ import annotations

import contextlib
import threading
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from tests._wait import wait_until

AGENT = "ag_pause"
OTHER_AGENT = "ag_other"


@pytest.fixture
def env(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    from src.repositories.agent_pauses_pg import AgentPausesPgRepository
    from src.repositories.agent_runs_pg import AgentRunsPgRepository
    from src.repositories.agents_pg import AgentsPgRepository

    agents = AgentsPgRepository(pg_engine_at_head)
    agents.create(id=AGENT, owner_user_id="u_owner", name="Pausable", slug="pausable")
    agents.create(id=OTHER_AGENT, owner_user_id="u_owner", name="Other", slug="other")
    yield SimpleNamespace(
        engine=pg_engine_at_head,
        runs=AgentRunsPgRepository(pg_engine_at_head),
        pauses=AgentPausesPgRepository(pg_engine_at_head),
    )
    db_pg.dispose()


def _open(env, run_id, agent_id=AGENT, **extra):
    fields = {"trigger_kind": "schedule", **extra}
    env.runs.open_run(id=run_id, agent_id=agent_id, owner_user_id="u_owner", prompt="p", **fields)
    return run_id


def _running(env, run_id, chat_id, turn_id):
    _open(env, run_id)
    assert env.runs.bind_dispatch(run_id, chat_id, turn_id) == "bound"
    assert env.runs.mark_running(run_id)
    return run_id


def _flag(env, run_id):
    with env.engine.connect() as conn:
        row = conn.execute(
            sa.text("SELECT cancel_requested_at, cancel_requested_by FROM agent_runs WHERE id = :i"), {"i": run_id}
        ).first()
    return (row[0], row[1]) if row else None


def _advisory_waiter(engine) -> bool:
    with engine.connect() as conn:
        return bool(
            conn.execute(
                sa.text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted")
            ).scalar_one()
        )


def _in_thread(call):
    out: dict[str, object] = {}

    def run() -> None:
        try:
            out["result"] = call()
        except Exception as exc:  # noqa: BLE001
            out["error"] = exc

    thread = threading.Thread(target=run)
    thread.start()
    return thread, out


def test_pause_flags_active_runs_and_nothing_starts_afterwards(env):
    from src.repositories.agent_pauses_pg import PAUSE_CANCELLER

    queued = _open(env, "run_queued")
    running = _running(env, "run_running", "chat_r", "turn_r")
    finished = _open(env, "run_finished", status="succeeded")
    chat = _open(env, "run_chat", trigger_kind="chat", status="running", session_id="chat_c", turn_id="turn_c")
    elsewhere = _open(env, "run_elsewhere", agent_id=OTHER_AGENT)

    result = env.pauses.pause(AGENT, "u_owner")

    assert result["created"] is True
    assert sorted(r["id"] for r in result["runs"]) == [queued, running]
    assert result["chat_turns"] == [{"agent_id": AGENT, "session_id": "chat_c", "turn_id": "turn_c"}]
    assert _flag(env, queued)[1] == PAUSE_CANCELLER
    assert _flag(env, running)[1] == PAUSE_CANCELLER
    assert env.runs.cancel_requested(running) is True
    assert _flag(env, chat)[1] == PAUSE_CANCELLER
    for untouched in (finished, elsewhere):
        assert _flag(env, untouched)[0] is None

    assert env.runs.bind_dispatch(queued, "chat_q", "turn_q") == "cancelled"

    late = _open(env, "run_late")
    assert env.runs.bind_dispatch(late, "chat_l", "turn_l") == "cancelled"
    assert _flag(env, late)[1] == PAUSE_CANCELLER
    assert env.runs.get(late)["session_id"] is None

    again = env.pauses.pause(AGENT, "u_other")
    assert again["created"] is False
    assert again["runs"] == []
    assert env.pauses.get(AGENT)["paused_by_user_id"] == "u_owner"


def test_resume_lifts_the_pause_but_leaves_stopped_runs_stopped(env):
    stopped = _open(env, "run_stopped")
    env.pauses.pause(AGENT, "u_owner")

    assert env.pauses.resume(AGENT) is True
    assert env.pauses.is_paused(AGENT) is False
    assert env.pauses.resume(AGENT) is False

    assert _flag(env, stopped)[0] is not None
    fresh = _open(env, "run_fresh")
    assert env.runs.bind_dispatch(fresh, "chat_f", "turn_f") == "bound"


def test_the_sweep_flags_a_run_that_slipped_in_after_the_pause(env):
    env.pauses.pause(AGENT, "u_owner")
    slipped = _open(env, "run_slipped")
    elsewhere = _open(env, "run_elsewhere", agent_id=OTHER_AGENT)

    assert env.pauses.flag_runs_of_paused_agents() == 1
    assert _flag(env, slipped)[0] is not None
    assert _flag(env, elsewhere)[0] is None
    assert env.pauses.flag_runs_of_paused_agents() == 0


def test_the_sweep_finds_the_live_chat_turns_of_a_paused_agent(env):
    _open(env, "run_chat", trigger_kind="chat", status="running", session_id="chat_c", turn_id="turn_c")
    _open(
        env,
        "run_other_chat",
        agent_id=OTHER_AGENT,
        trigger_kind="chat",
        status="running",
        session_id="chat_o",
        turn_id="turn_o",
    )
    _open(env, "run_schedule")
    assert env.pauses.active_chat_turns_of_paused_agents() == []

    env.pauses.pause(AGENT, "u_owner")

    (row,) = env.pauses.active_chat_turns_of_paused_agents()
    assert row == {"run_id": "run_chat", "agent_id": AGENT, "session_id": "chat_c", "turn_id": "turn_c"}
    env.pauses.resume(AGENT)
    with env.pauses.dispatch_guard(row["agent_id"]) as paused:
        assert paused is False


def test_a_run_enqueued_inside_the_dispatch_guard_is_stopped_by_a_concurrent_pause(env):
    with env.pauses.dispatch_guard(AGENT) as paused:
        assert paused is False
        thread, out = _in_thread(lambda: env.pauses.pause(AGENT, "u_owner"))
        wait_until(lambda: _advisory_waiter(env.engine))
        run_id = _open(env, "run_enqueued")
    thread.join(timeout=20)
    assert "error" not in out
    assert [r["id"] for r in out["result"]["runs"]] == [run_id]
    assert env.runs.bind_dispatch(run_id, "chat_g", "turn_g") == "cancelled"
    with env.pauses.dispatch_guard(AGENT) as paused:
        assert paused is True


def test_a_dispatch_that_commits_before_the_pause_is_stopped_by_it(env):
    from src.repositories.agent_pauses_pg import lock_agent_shared_on
    from src.repositories.agent_runs_pg import bind_dispatch_on

    run_id = _open(env, "run_dispatching")
    with env.engine.connect() as conn:
        trans = conn.begin()
        lock_agent_shared_on(conn, AGENT)
        thread, out = _in_thread(lambda: env.pauses.pause(AGENT, "u_owner"))
        wait_until(lambda: _advisory_waiter(env.engine))
        assert bind_dispatch_on(conn, run_id, "chat_d", "turn_d") == "bound"
        trans.commit()
    thread.join(timeout=20)
    assert "error" not in out
    (flagged,) = out["result"]["runs"]
    assert flagged["id"] == run_id and flagged["session_id"] == "chat_d"


def test_a_dispatch_that_starts_during_the_pause_is_refused(env):
    from src.repositories.agent_pauses_pg import lock_agent_exclusive_on

    run_id = _open(env, "run_waiting")
    with env.engine.connect() as conn:
        trans = conn.begin()
        lock_agent_exclusive_on(conn, AGENT)
        conn.execute(
            sa.text("INSERT INTO agent_pauses (agent_id, paused_by_user_id) VALUES (:a, 'u_owner')"), {"a": AGENT}
        )
        thread, out = _in_thread(lambda: env.runs.bind_dispatch(run_id, "chat_w", "turn_w"))
        wait_until(lambda: _advisory_waiter(env.engine))
        trans.commit()
    thread.join(timeout=20)
    assert out.get("result") == "cancelled"
    assert env.runs.get(run_id)["session_id"] is None


OWNER = "analyst@test.com"


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("pausing is Postgres-only")
    from app import switches
    from app.auth.jwt import create_access_token
    from src.repositories import (
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    real = switches.switch_value
    flags = {
        name: True for name in ("autonomous_agent", "agent_conversations", "agent_topics", "agent_job_durable_runs")
    }
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    users_repo().create(id="other1", email="other@test.com", name="Other")
    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    for uid in ("analyst1", "other1"):
        with contextlib.suppress(Exception):
            user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    with contextlib.suppress(Exception):
        resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="analyst1", name="Briefing", slug="briefing", status="ready")
    return SimpleNamespace(
        client=seeded_app_both["client"],
        flags=flags,
        agent_id=agent_id,
        owner=_auth(seeded_app_both["analyst_token"]),
        admin=_auth(seeded_app_both["admin_token"]),
        other=_auth(create_access_token("other1", "other@test.com")),
        sandbox=_auth(
            create_access_token("analyst1", OWNER, extra_claims={"scope": "chat", "chat_session_id": "sess-none"})
        ),
        seeded=seeded_app_both,
    )


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_owner_pauses_and_an_admin_resumes(world):
    url = f"/api/v1/agents/{world.agent_id}"

    paused = world.client.post(f"{url}/pause", headers=world.owner)
    assert paused.status_code == 200, paused.text
    assert paused.json()["paused"] is True and paused.json()["stopped_runs"] == 0
    state = world.client.get(f"{url}/pause", headers=world.owner).json()
    assert state["paused"] is True and state["paused_by_user_id"] == "analyst1"

    assert world.client.get(f"{url}/pause", headers=world.admin).json()["paused"] is True

    resumed = world.client.post(f"{url}/resume", headers=world.owner)
    assert resumed.status_code == 200 and resumed.json()["was_paused"] is True
    assert world.client.get(f"{url}/pause", headers=world.owner).json()["paused"] is False


def test_an_admin_cannot_pause_or_resume_another_persons_agent(world):
    from src.repositories import agent_pauses_repo

    url = f"/api/v1/agents/{world.agent_id}"

    assert world.client.post(f"{url}/pause", headers=world.admin).status_code == 403
    assert agent_pauses_repo().is_paused(world.agent_id) is False

    agent_pauses_repo().pause(world.agent_id, "analyst1")
    assert world.client.post(f"{url}/resume", headers=world.admin).status_code == 403
    assert agent_pauses_repo().is_paused(world.agent_id) is True


def test_pause_refusals(world):
    from src.repositories import agent_pauses_repo, agents_repo

    url = f"/api/v1/agents/{world.agent_id}"

    assert world.client.post(f"{url}/pause", headers=world.other).status_code == 404
    sandbox = world.client.post(f"{url}/pause", headers=world.sandbox)
    assert sandbox.status_code == 403
    assert sandbox.json()["detail"]["code"] == "sandbox_credential_not_allowed"

    default_id = str(uuid.uuid4())
    agents_repo().create(id=default_id, owner_user_id="analyst1", name="Default", slug="default", is_default=True)
    refused = world.client.post(f"/api/v1/agents/{default_id}/pause", headers=world.owner)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "default_agent_not_pausable"

    world.flags["autonomous_agent"] = False
    off = world.client.post(f"{url}/pause", headers=world.owner)
    assert off.status_code == 409 and off.json()["detail"]["code"] == "autonomous_agent_disabled"
    assert agent_pauses_repo().is_paused(world.agent_id) is False


def test_an_existing_pause_is_honored_and_resumable_with_the_switch_off(world):
    from src.repositories import agent_pauses_repo

    url = f"/api/v1/agents/{world.agent_id}"
    assert world.client.post(f"{url}/pause", headers=world.owner).status_code == 200
    world.flags["autonomous_agent"] = False

    blocked = world.client.post(f"{url}/conversation", headers=world.owner)
    assert blocked.status_code == 403 and blocked.json()["detail"]["code"] == "agent_paused"

    resumed = world.client.post(f"{url}/resume", headers=world.owner)
    assert resumed.status_code == 200 and resumed.json()["was_paused"] is True
    assert agent_pauses_repo().is_paused(world.agent_id) is False
    after = world.client.post(f"{url}/conversation", headers=world.owner)
    assert after.json().get("detail", {}).get("code") != "agent_paused"


def test_a_paused_agents_sandbox_credentials_are_refused(world):
    from app.auth.access import mint_agent_session_jwt
    from app.auth.jwt import create_access_token
    from app.auth.pat_resolver import resolve_token_to_user
    from app.auth.run_identity import agent_run_block, session_agent_is_paused
    from app.chat.types import Surface
    from src.repositories import agent_pauses_repo, agents_repo, chat_session_repo

    session = chat_session_repo().create_session(
        user_email=OWNER, surface=Surface.API, agent_id=world.agent_id, session_id=f"s-{uuid.uuid4().hex[:8]}"
    )
    chat_token = create_access_token("analyst1", OWNER, extra_claims={"scope": "chat", "chat_session_id": session.id})
    agent_token = mint_agent_session_jwt(session.id)
    agent = agents_repo().get_by_id(world.agent_id)

    assert agent_run_block(agent, "analyst1") is None
    assert resolve_token_to_user(None, chat_token)[1] is None

    agent_pauses_repo().pause(world.agent_id, "analyst1")

    assert agent_run_block(agent, "analyst1") == "agent_paused"
    assert session_agent_is_paused(session.id) is True
    assert resolve_token_to_user(None, chat_token) == (None, "agent_paused")
    assert resolve_token_to_user(None, agent_token) == (None, "agent_paused")


def test_a_paused_schedule_does_not_fire_and_fires_once_after_resume(world):
    from app.api.agent_schedules import _dispatch_if_due
    from src.repositories import agent_pauses_repo, agent_schedules_repo

    schedules = agent_schedules_repo()
    schedule_id = str(uuid.uuid4())
    schedules.create(
        id=schedule_id, agent_id=world.agent_id, name="morning", schedule="cron 0 7 * * 1-5", prompt="brief me"
    )
    row = schedules.get(schedule_id)
    past = datetime.now(UTC) - timedelta(days=3)
    assert schedules.claim_for_run(schedule_id, row["last_run_at"], past) is True
    due = schedules.get(schedule_id)

    agent_pauses_repo().pause(world.agent_id, "analyst1")
    assert _dispatch_if_due(dict(due), datetime.now(UTC)) is False
    assert schedules.get(schedule_id)["last_run_at"] == due["last_run_at"]

    agent_pauses_repo().resume(world.agent_id)
    assert _dispatch_if_due(dict(due), datetime.now(UTC)) is True
    assert _dispatch_if_due(dict(due), datetime.now(UTC)) is False


def test_a_schedule_of_a_deactivated_owner_starts_no_run_and_resumes(world):
    from app.api.agent_schedules import _dispatch_if_due
    from src.repositories import agent_schedules_repo, jobs_repo, users_repo

    schedules = agent_schedules_repo()
    schedule_id = str(uuid.uuid4())
    schedules.create(
        id=schedule_id, agent_id=world.agent_id, name="morning", schedule="cron 0 7 * * 1-5", prompt="brief me"
    )
    past = datetime.now(UTC) - timedelta(days=3)
    assert schedules.claim_for_run(schedule_id, schedules.get(schedule_id)["last_run_at"], past) is True
    due = schedules.get(schedule_id)
    jobs_before = len(jobs_repo().list(limit=100))

    users_repo().update(id="analyst1", active=False)
    assert _dispatch_if_due(dict(due), datetime.now(UTC)) is False
    skipped = schedules.get(schedule_id)
    assert skipped["last_status"] == "owner_deactivated"
    assert skipped["last_run_at"] == due["last_run_at"]
    assert len(jobs_repo().list(limit=100)) == jobs_before

    users_repo().update(id="analyst1", active=True)
    assert _dispatch_if_due(dict(skipped), datetime.now(UTC)) is True
    assert schedules.get(schedule_id)["last_status"] == "enqueued"


def test_cli_pause_and_resume(world, cli_client_both, monkeypatch):
    from src.repositories import agents_repo

    invoke = cli_client_both["invoke"]
    admin_agent = str(uuid.uuid4())
    agents_repo().create(id=admin_agent, owner_user_id="admin1", name="Mine", slug="mine", status="ready")
    world.agent_id = admin_agent
    world.owner = world.admin
    monkeypatch.setattr(
        "cli.commands.agent._list_accessible_agents",
        lambda: [{"id": admin_agent, "slug": "briefing", "mine": True, "name": "Briefing"}],
    )

    by_slug = invoke(["agent", "pause", "briefing"])
    assert by_slug.exit_code == 0, by_slug.output
    assert world.client.get(f"/api/v1/agents/{world.agent_id}/pause", headers=world.owner).json()["paused"] is True
    assert invoke(["agent", "resume", "briefing"]).exit_code == 0

    paused = invoke(["agent", "pause", world.agent_id])
    assert paused.exit_code == 0, paused.output
    assert "Paused" in paused.output
    assert world.client.get(f"/api/v1/agents/{world.agent_id}/pause", headers=world.owner).json()["paused"] is True

    resumed = invoke(["agent", "resume", world.agent_id])
    assert resumed.exit_code == 0, resumed.output
    assert "Resumed" in resumed.output
    assert invoke(["agent", "resume", world.agent_id]).output.strip().endswith("was not paused.")


def test_the_duckdb_backend_is_never_asked_about_a_pause(state_backend, seeded_app_both):
    if state_backend != "duckdb":
        pytest.skip("DuckDB only")
    from app.auth.run_identity import agent_run_block
    from src.repositories import agents_repo

    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="analyst1", name="Plain", slug="plain")
    assert agent_run_block(agents_repo().get_by_id(agent_id), "analyst1") is None

    url = f"/api/v1/agents/{agent_id}/pause"
    refused = seeded_app_both["client"].post(url, headers=_auth(seeded_app_both["analyst_token"]))
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "autonomous_agent_disabled"
