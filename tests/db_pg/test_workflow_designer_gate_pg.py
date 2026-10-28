from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tests.db_pg.test_artifacts_api_pg import _auth, _other_user

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "workflows" / "linear_watch.yaml"


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def switch(monkeypatch):
    from app import switches

    state = {"on": True}
    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, *a, **k: state["on"] if name == "agent_workflows" else real(name, *a, **k),
    )
    return state


def _user(email: str) -> dict:
    from src.repositories import users_repo

    return users_repo().get_by_email(email)


def _world(seeded_app_both):
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = c.post("/api/workflows", json={"yaml": FIXTURE.read_text(encoding="utf-8")}, headers=owner)
    assert made.status_code == 201, made.text
    return c, owner, made.json()["artifact_id"]


def _refusal(artifact_id: str, user: dict):
    from app.chat.artifact_companion import CompanionRefused
    from app.chat.workflow_designer import require_designer_access

    with pytest.raises(CompanionRefused) as caught:
        require_designer_access(artifact_id, user)
    return caught.value.reason, caught.value.status


@pytest.mark.pg_only
def test_only_an_editor_of_a_live_workflow_gets_a_designer_while_the_switch_is_on(
    state_backend, seeded_app_both, switch
):
    from app.chat.workflow_designer import require_designer_access
    c, owner, wf = _world(seeded_app_both)
    me = _user("analyst@test.com")
    assert require_designer_access(wf, me)["id"] == wf

    switch["on"] = False
    assert _refusal(wf, me) == ("feature_disabled", 404)
    switch["on"] = True

    _other_user(state_backend)
    other = _user("other@test.com")
    assert _refusal(wf, other) == ("artifact_not_found", 404)

    shared = c.patch(f"/api/artifacts/{wf}", json={"instance_audience": "everyone"}, headers=owner)
    assert shared.status_code == 200, shared.text
    assert _refusal(wf, other) == ("workflow_editor_required", 403)

    assert c.delete(f"/api/artifacts/{wf}", headers=owner).status_code == 204
    assert _refusal(wf, me) == ("workflow_trashed", 409)


@pytest.mark.pg_only
def test_a_deputy_gets_no_designer(state_backend, seeded_app_both, switch):
    from src.workflows import operators

    c, owner, wf = _world(seeded_app_both)
    _other_user(state_backend)
    other = _user("other@test.com")
    me = _user("analyst@test.com")
    operators.set_deputy(
        owner_user_id=me["id"],
        artifact_id=wf,
        deputy_user_id=other["id"],
        ends_at=datetime.now(UTC) + timedelta(hours=2),
    )
    assert _refusal(wf, other) == ("artifact_not_found", 404)


@pytest.mark.pg_only
def test_a_later_turn_is_refused_once_the_editor_lost_access(state_backend, seeded_app_both, switch):
    from app.chat.manager import CompanionTurnRefused, enforce_profile_access
    from app.chat.persistence import ChatRepository
    from app.chat.types import Surface
    from src.db import get_system_db

    c, owner, wf = _world(seeded_app_both)
    repo = ChatRepository(get_system_db())
    session = repo.create_session(
        user_email="analyst@test.com",
        surface=Surface.WEB,
        profile="workflow-designer",
        profile_subject_id=wf,
    )
    asyncio.run(enforce_profile_access(repo, session.id, "analyst@test.com"))
    with pytest.raises(CompanionTurnRefused):
        asyncio.run(enforce_profile_access(repo, session.id, "intruder@test.com"))
    switch["on"] = False
    with pytest.raises(CompanionTurnRefused) as off:
        asyncio.run(enforce_profile_access(repo, session.id, "analyst@test.com"))
    assert off.value.reason == "feature_disabled"
    switch["on"] = True
    assert c.delete(f"/api/artifacts/{wf}", headers=owner).status_code == 204
    with pytest.raises(CompanionTurnRefused) as trashed:
        asyncio.run(enforce_profile_access(repo, session.id, "analyst@test.com"))
    assert trashed.value.reason == "workflow_trashed"


@pytest.mark.pg_only
def test_each_editor_resumes_only_their_own_session_for_this_workflow(state_backend, seeded_app_both, switch):
    from app.chat.persistence import ChatRepository
    from app.chat.types import Surface
    from src.db import get_system_db

    c, owner, wf = _world(seeded_app_both)
    _other_user(state_backend)
    repo = ChatRepository(get_system_db())
    mine = repo.create_session(
        user_email="analyst@test.com", surface=Surface.WEB, profile="workflow-designer", profile_subject_id=wf
    )
    elsewhere = repo.create_session(
        user_email="analyst@test.com", surface=Surface.WEB, profile="workflow-designer", profile_subject_id="wf-other"
    )
    theirs = repo.create_session(
        user_email="other@test.com", surface=Surface.WEB, profile="workflow-designer", profile_subject_id=wf
    )
    assert repo.find_profile_session("analyst@test.com", "workflow-designer", wf).id == mine.id
    assert repo.find_profile_session("other@test.com", "workflow-designer", wf).id == theirs.id
    assert repo.find_profile_session("analyst@test.com", "workflow-designer", "wf-other").id == elsewhere.id
    assert repo.find_profile_session("analyst@test.com", "workflow-designer", "nope") is None
