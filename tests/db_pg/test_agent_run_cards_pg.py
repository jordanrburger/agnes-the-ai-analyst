from __future__ import annotations

import importlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.chat.types import Surface
from tests.test_chat_agent_binding import TEST_USER, _make_app

REPO_ROOT = Path(__file__).resolve().parents[2]
OTHER_USER = {"id": "webuser2", "email": "webuser2@test.com", "is_admin": False}
AGENT_ID = "agent-cards-1"


@pytest.fixture
def env(pg_engine, tmp_path, monkeypatch):
    from alembic.config import Config

    from tests.db_pg._schema_replay import migrate_to_head

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    app, repo = _make_app(tmp_path, monkeypatch)
    importlib.import_module("app.api.agent_runtime")
    from app.auth.dependencies import get_current_user
    from src import repositories
    from src.repositories import agent_schedules_repo, agents_repo, users_repo
    from src.repositories.agent_runs_pg import AgentRunsPgRepository

    runs = AgentRunsPgRepository(pg_engine)
    monkeypatch.setattr(repositories, "agent_runs_repo", lambda: runs)
    users_repo().create(id=TEST_USER["id"], email=TEST_USER["email"], name="Owner")
    users_repo().create(id=OTHER_USER["id"], email=OTHER_USER["email"], name="Other")
    agents_repo().create(id=AGENT_ID, owner_user_id=TEST_USER["id"], name="Helper", slug="helper")
    agent_schedules_repo().create(
        id="sch_1", agent_id=AGENT_ID, name="Morning check", schedule="daily 06:00", prompt="p"
    )
    current = {"user": TEST_USER}
    app.dependency_overrides[get_current_user] = lambda: current["user"]
    return {"client": TestClient(app), "repo": repo, "runs": runs, "current": current}


def _conversation(env, started):
    from src.db import get_system_db

    session = env["repo"].create_session(user_email=TEST_USER["email"], surface=Surface.WEB, agent_id=AGENT_ID)
    env["repo"].append_message(session_id=session.id, role="user", content="hello")
    get_system_db().execute("UPDATE chat_sessions SET started_at = ? WHERE id = ?", [started, session.id])
    return session.id


def _run(env, run_id, finished, status="succeeded", **close):
    env["runs"].open_run(
        id=run_id,
        agent_id=AGENT_ID,
        owner_user_id=TEST_USER["id"],
        trigger_kind="schedule",
        trigger_ref="sch_1",
        prompt="p",
        started_at=finished - timedelta(minutes=1),
    )
    env["runs"].close_run(run_id, status, finished_at=finished, **close)


def _naive(moment):
    return moment.replace(tzinfo=None)


def test_runs_land_in_the_conversation_whose_window_holds_them(env):
    now = datetime.now(UTC)
    older = _conversation(env, _naive(now - timedelta(days=3)))
    env["repo"].archive_session(older)
    live = _conversation(env, _naive(now - timedelta(days=1)))
    _run(env, "r_old", now - timedelta(days=2), summary="Old news.", report_kind="findings", headline="Old")
    _run(env, "r_new", now - timedelta(hours=2), summary="New news.", report_kind="findings", headline="New")
    client = env["client"]
    first = client.get("/api/chat/agents/helper/runs", params={"session_id": older}).json()
    assert [i["run_id"] for i in first["items"]] == ["r_old"]
    assert first["live"] is False
    second = client.get("/api/chat/agents/helper/runs", params={"session_id": live}).json()
    assert [i["run_id"] for i in second["items"]] == ["r_new"]
    assert second["live"] is True
    item = second["items"][0]
    assert item["schedule_name"] == "Morning check"
    assert item["headline"] == "New" and item["report_kind"] == "findings"
    assert item["run_now"] is False


def test_before_any_conversation_the_runs_the_first_one_will_hold_come_back(env):
    now = datetime.now(UTC)
    _run(env, "r_ancient", now - timedelta(days=90), summary="Too old.")
    _run(env, "r_recent", now - timedelta(hours=2), summary="Recent news.")
    client = env["client"]
    landing = client.get("/api/chat/agents/helper/runs").json()
    assert [i["run_id"] for i in landing["items"]] == ["r_recent"]
    assert landing["live"] is False
    first = _conversation(env, _naive(now))
    assert (
        client.get("/api/chat/agents/helper/runs", params={"session_id": first}).json()["items"][0]["run_id"]
        == "r_recent"
    )
    assert client.get("/api/chat/agents/helper/runs").json()["items"] == []


def test_the_run_to_conversation_lookup_says_which_window_and_whether_live(env):
    now = datetime.now(UTC)
    older = _conversation(env, _naive(now - timedelta(days=3)))
    env["repo"].archive_session(older)
    live = _conversation(env, _naive(now - timedelta(days=1)))
    _run(env, "r_old", now - timedelta(days=2))
    _run(env, "r_new", now - timedelta(hours=2))
    client = env["client"]
    assert client.get("/api/chat/agents/helper/runs/r_old/conversation").json() == {"session_id": older, "live": False}
    assert client.get("/api/chat/agents/helper/runs/r_new/conversation").json() == {"session_id": live, "live": True}
    assert client.get("/api/chat/agents/helper/runs/nope/conversation").status_code == 404


def test_a_failure_cleared_by_a_later_run_names_that_run(env):
    now = datetime.now(UTC)
    live = _conversation(env, _naive(now - timedelta(days=1)))
    _run(env, "r_fail", now - timedelta(hours=5), "failed", error_code="job_failed", error_message="It broke.")
    _run(env, "r_ok", now - timedelta(hours=1), summary="Fine.")
    items = env["client"].get("/api/chat/agents/helper/runs", params={"session_id": live}).json()["items"]
    failed = items[0]
    assert failed["report_kind"] == "problem"
    assert failed["error"]["text"] == "It broke."
    assert failed["superseded_by_run_id"] == "r_ok"
    assert items[1]["superseded_by_run_id"] is None


def test_someone_the_agent_is_shared_with_gets_nothing(env):
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    group = UserGroupsRepository(conn).create(name="cards-grantees", created_by=TEST_USER["id"])
    UserGroupMembersRepository(conn).add_member(OTHER_USER["id"], group["id"], source="admin", added_by=TEST_USER["id"])
    ResourceGrantsRepository(conn).create(group["id"], "agent", AGENT_ID, assigned_by=TEST_USER["id"])
    now = datetime.now(UTC)
    _run(env, "r_new", now - timedelta(hours=2), summary="New news.")
    env["current"]["user"] = OTHER_USER
    session = env["repo"].create_session(user_email=OTHER_USER["email"], surface=Surface.WEB, agent_id=AGENT_ID)
    env["repo"].append_message(session_id=session.id, role="user", content="hello")
    listed = env["client"].get(f"/api/chat/agents/{AGENT_ID}/runs", params={"session_id": session.id})
    assert listed.status_code == 200
    assert listed.json()["items"] == []
    assert env["client"].get(f"/api/chat/agents/{AGENT_ID}/runs/r_new/conversation").status_code == 404


def test_a_reply_about_a_run_carries_its_record_only_for_its_owner(env):
    from app.chat import run_context

    now = datetime.now(UTC)
    live = _conversation(env, _naive(now - timedelta(days=1)))
    _run(env, "r_new", now - timedelta(hours=2), summary="New news.", report_kind="findings", headline="New")
    repo = env["repo"]
    run = run_context.run_for_reply(repo, live, TEST_USER["email"], "r_new")
    assert run is not None and run["id"] == "r_new"
    assert run_context.run_for_reply(repo, live, TEST_USER["email"], "missing") is None
    assert run_context.run_for_reply(repo, live, OTHER_USER["email"], "r_new") is None
    assert run_context.run_for_reply(repo, live, TEST_USER["email"], None) is None


def test_a_finished_job_closes_its_run_with_the_report_the_run_wrote(env):
    from app.chat.agent_run_close import close_agent_run_for_job

    now = datetime.now(UTC)
    env["runs"].open_run(
        id="r_job",
        agent_id=AGENT_ID,
        owner_user_id=TEST_USER["id"],
        trigger_kind="schedule",
        trigger_ref="sch_1",
        prompt="p",
        job_id="job_1",
        started_at=now - timedelta(minutes=1),
    )
    answer = (
        'Two tables changed overnight.\n\n```run_report\n{"kind": "findings", "headline": "Two tables changed"}\n```'
    )
    job = {"id": "job_1", "kind": "agent_response", "payload_json": {"agent_id": AGENT_ID}}
    close_agent_run_for_job(job, "completed", result={"answer": answer, "session_id": None, "usage": {}})
    row = env["runs"].get("r_job")
    assert row["status"] == "succeeded"
    assert (row["report_kind"], row["headline"]) == ("findings", "Two tables changed")
    assert row["summary"] == "Two tables changed overnight."


def test_one_run_comes_back_as_its_card_and_only_to_its_owner(env, monkeypatch):
    from app import instance_config
    from app.api.agent_runtime import run_can_cancel, run_viewer
    from app.chat import manager
    from app.chat.config import ChatConfig

    now = datetime.now(UTC)
    _conversation(env, _naive(now - timedelta(days=1)))
    _run(env, "r_one", now - timedelta(hours=2), summary="Up.", report_kind="findings", headline="Up 4%")
    client = env["client"]
    card = client.get("/api/chat/agents/helper/runs/r_one").json()
    assert card["run_id"] == "r_one" and card["headline"] == "Up 4%"
    assert card["can_cancel"] is False
    env["runs"].open_run(
        id="r_live",
        agent_id=AGENT_ID,
        owner_user_id=TEST_USER["id"],
        trigger_kind="schedule",
        trigger_ref="sch_1",
        prompt="p",
        started_at=now,
    )
    settings = {"features": {"agent_run_cancel": False}}
    monkeypatch.setattr(instance_config, "_instance_config", settings)
    monkeypatch.setattr(manager, "_current_manager", client.app.state.chat_manager)
    for provider, harness in (
        ("docker", "claude-code"),
        ("docker", "copilot"),
        ("kai-agent", "copilot"),
    ):
        client.app.state.chat_manager._config = ChatConfig(enabled=True, provider=provider, harness=harness)
        for enabled in (False, True):
            settings["features"]["agent_run_cancel"] = enabled
            active = client.get("/api/chat/agents/helper/runs/r_live").json()
            assert (active["live"], active["can_cancel"]) == (True, enabled)
            assert run_can_cancel(env["runs"].get("r_live"), run_viewer(TEST_USER, False)) is enabled
    assert client.get("/api/chat/agents/helper/runs/nope").status_code == 404
    env["current"]["user"] = OTHER_USER
    assert client.get("/api/chat/agents/helper/runs/r_one").status_code == 404
    assert client.get("/api/chat/agents/helper/runs/r_live").status_code == 404
