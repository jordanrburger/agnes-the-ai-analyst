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
def test_a_deputy_with_read_access_still_gets_no_designer(state_backend, seeded_app_both, switch):
    from src.workflows import operators

    c, owner, wf = _world(seeded_app_both)
    _other_user(state_backend)
    other = _user("other@test.com")
    me = _user("analyst@test.com")
    shared = c.patch(f"/api/artifacts/{wf}", json={"instance_audience": "everyone"}, headers=owner)
    assert shared.status_code == 200, shared.text
    operators.set_deputy(
        owner_user_id=me["id"],
        artifact_id=wf,
        deputy_user_id=other["id"],
        ends_at=datetime.now(UTC) + timedelta(hours=2),
    )
    assert _refusal(wf, other) == ("workflow_editor_required", 403)


@pytest.mark.pg_only
def test_a_later_turn_is_refused_once_the_editor_lost_access(state_backend, seeded_app_both, switch):
    from app.chat.manager import CompanionTurnRefused, enforce_profile_access
    from app.chat.persistence import ChatRepository
    from app.chat.types import Surface

    c, owner, wf = _world(seeded_app_both)
    repo = ChatRepository(None)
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

    c, owner, wf = _world(seeded_app_both)
    _other_user(state_backend)
    repo = ChatRepository(None)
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


def _started(repo, session_id: str, *, minutes: int) -> None:
    import sqlalchemy as sa

    with repo._sessions_pg._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_sessions SET started_at = :at WHERE id = :id"),
            {"at": datetime.now(UTC) + timedelta(minutes=minutes), "id": session_id},
        )


@pytest.mark.pg_only
def test_the_newest_designer_session_is_current_and_the_last_one_with_messages_is_earlier(
    state_backend, seeded_app_both, switch
):
    from app.chat.persistence import ChatRepository
    from app.chat.types import Surface

    c, owner, wf = _world(seeded_app_both)
    repo = ChatRepository(None)

    def designer(email: str, minutes: int, said: bool = False):
        made = repo.create_session(
            user_email=email, surface=Surface.WEB, profile="workflow-designer", profile_subject_id=wf
        )
        if said:
            repo.append_message(session_id=made.id, role="user", content="Add a step")
        _started(repo, made.id, minutes=minutes)
        return made

    talked = designer("analyst@test.com", -30, said=True)
    empty = designer("analyst@test.com", -20)
    fresh = designer("analyst@test.com", -10)
    theirs = designer("other@test.com", 0, said=True)

    def ids(email: str, subject: str = wf) -> list[str]:
        return [s.id for s in repo.find_profile_sessions(email, "workflow-designer", subject)]

    assert ids("analyst@test.com") == [fresh.id, talked.id]
    assert empty.id not in ids("analyst@test.com")
    assert ids("other@test.com") == [theirs.id]
    assert ids("analyst@test.com", "wf-other") == []
    assert repo.find_profile_session("analyst@test.com", "workflow-designer", wf).id == talked.id

    repo.append_message(session_id=fresh.id, role="user", content="What does it do?")
    assert ids("analyst@test.com") == [fresh.id, talked.id]


@pytest.mark.pg_only
def test_the_session_routes_gate_the_designer_and_never_cross_users(state_backend, seeded_app_both, switch):
    from unittest.mock import AsyncMock, MagicMock

    from app.api.chat import require_chat_access
    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.persistence import ChatRepository
    from app.chat.types import Surface
    from app.chat.workdir import WorkdirManager

    c, owner, wf = _world(seeded_app_both)
    _other_user(state_backend)
    me, other = _user("analyst@test.com"), _user("other@test.com")
    who = {"user": me}
    app_obj = c.app
    app_obj.dependency_overrides[require_chat_access] = lambda: who["user"]
    repo = ChatRepository(None)
    workdir = MagicMock(spec=WorkdirManager)
    workdir.prepare_session_dir = MagicMock(return_value="/tmp/fake")
    app_obj.state.chat_manager = ChatManager(
        provider=MagicMock(spawn=AsyncMock()),
        workdir_mgr=workdir,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=3, provider="docker"),
    )
    app_obj.state.chat_repo = repo
    body = {"surface": "web", "profile": "workflow-designer", "profile_context": {"artifact_id": wf}}
    try:
        who["user"] = other
        assert c.post("/api/chat/sessions", json=body).status_code == 404
        assert c.patch(f"/api/artifacts/{wf}", json={"instance_audience": "everyone"}, headers=owner).status_code == 200
        assert c.post("/api/chat/sessions", json=body).status_code == 403
        assert c.get(f"/api/chat/sessions?profile=workflow-designer&subject={wf}").status_code == 403

        who["user"] = me
        made = c.post("/api/chat/sessions", json=body)
        assert made.status_code == 201, made.text
        theirs = repo.create_session(
            user_email="other@test.com", surface=Surface.WEB, profile="workflow-designer", profile_subject_id=wf
        )
        found = c.get(f"/api/chat/sessions?profile=workflow-designer&subject={wf}").json()
        assert [row["id"] for row in found] == [made.json()["id"]]
        assert theirs.id not in {row["id"] for row in found}

        repo.append_message(session_id=made.json()["id"], role="user", content="Add a step")
        _started(repo, made.json()["id"], minutes=-5)
        again = c.post("/api/chat/sessions", json=body)
        assert again.status_code == 201, again.text
        found = c.get(f"/api/chat/sessions?profile=workflow-designer&subject={wf}").json()
        assert [row["id"] for row in found] == [again.json()["id"], made.json()["id"]]
        assert repo.get_session(made.json()["id"]).archived is False
    finally:
        app_obj.dependency_overrides.pop(require_chat_access, None)


@pytest.mark.pg_only
def test_an_unattended_approval_is_refused_once_the_editor_lost_access(
    state_backend, seeded_app_both, switch, monkeypatch
):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.chat import tool_approvals
    from app.chat.manager import ChatManager, LiveSession
    from app.chat.persistence import ChatRepository
    from app.chat.types import SessionState, Surface

    c, owner, wf = _world(seeded_app_both)
    repo = ChatRepository(None)
    session = repo.create_session(
        user_email="analyst@test.com", surface=Surface.WEB, profile="workflow-designer", profile_subject_id=wf
    )
    monkeypatch.setattr(tool_approvals, "approved_grant_key_for_frame", lambda *a, **k: "grant-1")
    monkeypatch.setattr("app.chat.manager.write_audit", lambda **k: None)
    manager = ChatManager.__new__(ChatManager)
    manager._repo = repo
    manager._provider = SimpleNamespace()
    manager._deliver_local_approval = AsyncMock()
    now = datetime.now(UTC)
    live = LiveSession(
        chat_id=session.id,
        agent_id="agent-1",
        profile="workflow-designer",
        user_email="analyst@test.com",
        surface=Surface.WEB.value,
        state=SessionState.ACTIVE,
        handle=None,
        started_at=now,
        last_activity=now,
    )
    allow = lambda: asyncio.run(manager._auto_allow_if_approved(live, {"tool": "mcp__x__y"}, "req-1"))  # noqa: E731

    assert allow() is True
    assert manager._deliver_local_approval.await_count == 1

    assert c.delete(f"/api/artifacts/{wf}", headers=owner).status_code == 204
    assert allow() is False
    assert manager._deliver_local_approval.await_count == 1

    manager._repo = SimpleNamespace(get_session=lambda *_: (_ for _ in ()).throw(RuntimeError("db down")))
    assert allow() is False
    assert manager._deliver_local_approval.await_count == 1


@pytest.mark.pg_only
def test_a_crash_respawn_is_refused_once_the_editor_lost_access(state_backend, seeded_app_both, switch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from app.chat.artifact_companion import CompanionRefused
    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.persistence import ChatRepository
    from app.chat.types import Surface

    c, owner, wf = _world(seeded_app_both)
    repo = ChatRepository(None)
    session = repo.create_session(
        user_email="analyst@test.com", surface=Surface.WEB, profile="workflow-designer", profile_subject_id=wf
    )
    manager = ChatManager(provider=MagicMock(), workdir_mgr=MagicMock(), repo=repo, config=ChatConfig())
    manager._workdir_mgr.prepare_session_dir.return_value = "/tmp/designer"
    live = SimpleNamespace(chat_id=session.id, session_dir=None)

    assert asyncio.run(manager._prepare_companion_respawn(session, live, stage="respawn")) == "/tmp/designer"
    persona = manager._workdir_mgr.prepare_session_dir.call_args.kwargs["profile"]
    assert wf in persona.claude_md

    assert c.delete(f"/api/artifacts/{wf}", headers=owner).status_code == 204
    manager._workdir_mgr.prepare_session_dir.reset_mock()
    with pytest.raises(CompanionRefused) as refused:
        asyncio.run(manager._prepare_companion_respawn(session, live, stage="respawn"))
    assert refused.value.reason == "workflow_trashed"
    manager._workdir_mgr.prepare_session_dir.assert_not_called()


@pytest.mark.pg_only
def test_only_a_service_workflows_own_designer_session_gets_its_proposal_handed_to_the_page(
    state_backend, seeded_app_both, monkeypatch
):
    import time

    import jwt

    from app import switches
    from app.auth.jwt import ALGORITHM, get_signing_secret
    from app.chat.persistence import ChatRepository
    from app.chat.types import Surface

    real = switches.switch_value
    on = {"agent_workflows", "agent_workflows_engine"}
    monkeypatch.setattr(switches, "switch_value", lambda name, *a, **k: True if name in on else real(name, *a, **k))
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    empty = "workflow: s\ngoal: g\ntrigger: manual\ndo: []\n"
    made = c.post("/api/workflows", json={"yaml": empty, "instance": True}, headers=admin)
    assert made.status_code == 201, made.text
    service = made.json()["artifact_id"]
    personal = c.post("/api/workflows", json={"yaml": empty}, headers=admin).json()["artifact_id"]
    repo = ChatRepository(None)

    def chat_token(subject: str | None, profile: str | None = "workflow-designer") -> dict:
        session = repo.create_session(
            user_email="admin@test.com", surface=Surface.WEB, profile=profile, profile_subject_id=subject
        )
        now = int(time.time())
        claims = {
            "sub": "admin1",
            "email": "admin@test.com",
            "iat": now,
            "exp": now + 600,
            "scope": "chat",
            "chat_session_id": session.id,
            "admin_gate_closed": True,
        }
        return _auth(jwt.encode(claims, get_signing_secret(), algorithm=ALGORITHM))

    from app.chat.workflow_designer import check_session

    own = repo.create_session(
        user_email="admin@test.com", surface=Surface.WEB, profile="workflow-designer", profile_subject_id=service
    )
    assert check_session(own)["id"] == service
    ops = {"ops": [{"op": "set", "step": None, "field": "goal", "value": "Sync nightly"}]}
    designer = chat_token(service)
    assert c.post(f"/api/workflows/{service}/edits/preview", json=ops, headers=designer).status_code == 404
    handed = c.post(f"/api/workflows/{service}/edits/propose", json=ops, headers=designer)
    assert handed.status_code == 200, handed.text
    assert handed.json()["handed_to_page"] is True and handed.json()["checked"] is False
    for path, headers in (
        (service, admin),
        (service, chat_token(personal)),
        (service, chat_token(None, None)),
        (personal, chat_token(personal)),
    ):
        refused = c.post(f"/api/workflows/{path}/edits/propose", json=ops, headers=headers)
        assert refused.status_code == 404, (path, refused.text)

    on.discard("agent_workflows_engine")
    assert c.post(f"/api/workflows/{service}/edits/propose", json=ops, headers=designer).status_code == 404
    on.add("agent_workflows_engine")
    from app.auth import super_admin
    from src.repositories import user_group_members_repo, user_groups_repo

    monkeypatch.setattr(super_admin, "_switch_on", lambda: True)
    monkeypatch.setattr(super_admin, "listed_super_admin_emails", lambda: frozenset({"admin@test.com"}))
    assert c.post(f"/api/workflows/{service}/edits/propose", json=ops, headers=designer).status_code == 200
    monkeypatch.setattr(super_admin, "listed_super_admin_emails", lambda: frozenset({"other@test.com"}))
    assert c.post(f"/api/workflows/{service}/edits/propose", json=ops, headers=designer).status_code == 404
    monkeypatch.setattr(super_admin, "_switch_on", lambda: False)
    admin_group = user_groups_repo().get_by_name("Admin")["id"]
    assert user_group_members_repo().remove_member("admin1", admin_group)
    assert c.post(f"/api/workflows/{service}/edits/propose", json=ops, headers=designer).status_code == 404


@pytest.mark.pg_only
def test_a_designer_clears_itself_at_its_length_limit_and_counts_tokens_since(state_backend):
    from types import SimpleNamespace

    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager, enforce_sender_limits
    from app.chat.persistence import ChatRepository
    from app.chat.types import Surface

    repo = ChatRepository(None)
    config = ChatConfig(
        enabled=True, provider="docker", max_session_tokens=100, rate_messages_per_hour=100, daily_anthropic_spend_usd=0
    )
    manager = ChatManager(provider=SimpleNamespace(), workdir_mgr=None, repo=repo, config=config)
    me = "analyst@test.com"
    designer = repo.create_session(
        user_email=me, surface=Surface.WEB, profile="workflow-designer", profile_subject_id="wf-1"
    )
    plain = repo.create_session(user_email=me, surface=Surface.WEB)
    for chat in (designer, plain):
        repo.append_message(session_id=chat.id, role="assistant", content="A long answer", tokens_in=90, tokens_out=30)

    async def run():
        assert await manager.clear_spent_designer(plain.id, sender_email=me) is False
        assert await manager.clear_spent_designer(designer.id, sender_email=me) is True
        assert await manager.clear_spent_designer(designer.id, sender_email=me) is False
        await enforce_sender_limits(repo, config, me, designer.id)
        with pytest.raises(RuntimeError, match="max_session_tokens_exhausted"):
            await enforce_sender_limits(repo, config, me, plain.id)

    asyncio.run(run())
    marker = repo.list_messages(designer.id)[-1]
    assert (marker.role, marker.parts) == ("system", [{"type": "context_cleared", "reason": "length_limit"}])
    assert [m.role for m in repo.list_messages(plain.id)] == ["assistant"]


@pytest.mark.pg_only
def test_a_designer_previews_its_turns_working_copy_without_retyping_it(state_backend, seeded_app_both, switch):
    import time

    import jwt

    from app.auth.jwt import ALGORITHM, get_signing_secret
    from app.chat import working_copy
    from app.chat.persistence import ChatRepository
    from app.chat.types import Surface

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    text = FIXTURE.read_text(encoding="utf-8")
    wf = c.post("/api/workflows", json={"yaml": text}, headers=admin).json()["artifact_id"]
    repo = ChatRepository(None)
    session = repo.create_session(
        user_email="admin@test.com", surface=Surface.WEB, profile="workflow-designer", profile_subject_id=wf
    )
    now = int(time.time())
    claims = {
        "sub": "admin1",
        "email": "admin@test.com",
        "iat": now,
        "exp": now + 600,
        "scope": "chat",
        "chat_session_id": session.id,
        "admin_gate_closed": True,
    }
    designer = _auth(jwt.encode(claims, get_signing_secret(), algorithm=ALGORITHM))
    unsaved = text.replace("reaches #support-alerts", "reaches #support-unsaved")
    copy = {"artifact_id": wf, "base_version": 1, "yaml": unsaved}
    path = f"/api/workflows/{wf}/edits/preview"
    body = {"ops": [{"op": "set", "step": "read", "field": "title", "value": "Fetch"}], "working_copy": True}

    assert c.post(path, json=body, headers=designer).json()["detail"]["error"] == "working_copy_unavailable"
    repo.append_message(
        session_id=session.id,
        role="user",
        content=working_copy.compose(copy, "Rename the first step to Fetch"),
        sender_email="admin@test.com",
    )
    preview = c.post(path, json=body, headers=designer)
    assert preview.status_code == 200, preview.text
    assert "#support-unsaved" in preview.json()["definition"]["goal"]
    assert preview.json()["ops"][0]["applied"] is True
    assert c.post(path, json={**body, "base_version": 2}, headers=designer).status_code == 400
    assert c.post(path, json={**body, "yaml": unsaved}, headers=designer).status_code == 400
    assert c.post(path, json=body, headers=admin).status_code == 409
    repo.append_message(session_id=session.id, role="user", content="What does it do?", sender_email="admin@test.com")
    assert c.post(path, json=body, headers=designer).json()["detail"]["reason"] == "no_working_copy"
