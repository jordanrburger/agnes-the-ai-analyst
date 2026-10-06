from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from src.source_access import session_origin as so
from src.source_access.refusals import SourceAccessRefusal


def _request(**payload):
    return SimpleNamespace(state=SimpleNamespace(token_payload=payload))


def _session(origin=None, *, surface="api", agent_id="agent_1"):
    return SimpleNamespace(origin=origin, surface=SimpleNamespace(value=surface), agent_id=agent_id)


@pytest.fixture
def sessions(monkeypatch):
    table: dict[str, object] = {}
    monkeypatch.setattr(so, "_get_session", lambda sid: table.get(sid))
    return table


@pytest.mark.parametrize(
    ("payload", "user", "expected"),
    [
        ({"typ": "agent_pat"}, {"id": "u1"}, "agent_pat"),
        ({}, {"id": "u1", "token_type": "agent_pat"}, "agent_pat"),
        ({}, {"id": "u1", "pat_kind": "agent_pat"}, "agent_pat"),
        ({"typ": "pat"}, {"id": "u1", "token_type": "pat"}, "user_pat"),
        ({"typ": "pat"}, {"id": "u1", "pat_scope": "data-app:sales"}, "service"),
        ({}, {"id": "u1", "token_type": "keboola_token"}, "service"),
        ({"typ": "session"}, {"id": "u1"}, "session"),
        ({}, {"id": "u1"}, "session"),
    ],
)
def test_origin_for_credential(payload, user, expected):
    assert so.origin_for_credential(_request(**payload), user) == expected


def test_effective_origin_rules():
    assert so.effective_origin(_session("schedule")) == "schedule"
    assert so.effective_origin(_session(None, surface="web", agent_id=None)) == "session"
    assert so.effective_origin(_session(None, surface="api", agent_id=None)) == so.UNKNOWN_ORIGIN
    assert so.effective_origin(_session(None, surface="api", agent_id="a1")) == so.UNKNOWN_AGENT_API


def test_origin_for_request_without_a_parent_session_is_the_credential(sessions):
    assert so.origin_for_request(_request(typ="agent_pat"), {"id": "u1"}) == "agent_pat"


@pytest.mark.parametrize(
    ("parent", "expected"),
    [
        (_session("agent_pat"), "agent_pat"),
        (_session("session", surface="web", agent_id=None), "session"),
        (_session(None), so.UNKNOWN_AGENT_API),
        (None, so.UNKNOWN_AGENT_API),
    ],
)
def test_a_session_created_from_inside_a_session_inherits(sessions, parent, expected):
    if parent is not None:
        sessions["parent"] = parent
    request = _request(typ="session", chat_session_id="parent")
    assert so.origin_for_request(request, {"id": "u1"}) == expected


@pytest.mark.parametrize("origin", ["session", "user_pat", "schedule", "slack_dm"])
def test_person_origins_read_as_the_person(sessions, origin):
    sessions["s"] = _session(origin)
    so.assert_session_reads_as_person(_request(chat_session_id="s"), {"id": "u1"})


@pytest.mark.parametrize("origin", ["webhook", "artifact_watch"])
def test_unattended_trigger_origins_are_refused_with_a_trigger_hint(sessions, origin):
    sessions["s"] = _session(origin)
    with pytest.raises(SourceAccessRefusal) as exc:
        so.assert_session_reads_as_person(_request(chat_session_id="s"), {"id": "u1"})
    assert exc.value.reason == "principal_unresolvable"
    assert exc.value.extra["session_origin"] == origin
    hint = exc.value.to_detail()["hint"]
    assert "webhook" in hint and "artifact watch" in hint
    assert "agent API key" not in hint


@pytest.mark.parametrize("origin", ["agent_pat", "service", "foreign_driver", None])
def test_service_origins_are_refused(sessions, origin):
    sessions["s"] = _session(origin)
    with pytest.raises(SourceAccessRefusal) as exc:
        so.assert_session_reads_as_person(_request(chat_session_id="s"), {"id": "u1"})
    assert exc.value.reason == "principal_unresolvable"
    assert exc.value.user_id == "u1"


def test_no_session_is_no_check(sessions):
    so.assert_session_reads_as_person(_request(), {"id": "u1"})
    so.assert_session_reads_as_person(None, {"id": "u1"})


class _RecordingManager:
    def __init__(self):
        self.created: list[dict] = []

    async def create_session(self, **kwargs):
        from src.repositories import chat_session_repo

        self.created.append(kwargs)
        return chat_session_repo().create_session(
            user_email=kwargs["user_email"], surface=kwargs["surface"], agent_id=kwargs.get("agent_id")
        )


def test_agent_sessions_route_records_the_agent_pat(env, monkeypatch):
    from app.api import agent_sessions
    from tests.test_agent_sessions_api import _mint_agent_pat, _register_agent_pat_row

    manager = _RecordingManager()
    monkeypatch.setattr(agent_sessions, "get_current_chat_manager", lambda: manager)
    token_id = str(uuid.uuid4())
    pat = _mint_agent_pat("owner@test.com", "owner1", env["agent_id"], token_id)
    _register_agent_pat_row("owner1", env["agent_id"], pat, token_id)

    r = env["client"].post("/api/v1/agents/support-bot/sessions", json={}, headers=_auth(pat))
    assert r.status_code == 201, r.text
    r = env["client"].post("/api/v1/agents/support-bot/sessions", json={}, headers=_auth(env["owner_token"]))
    assert r.status_code == 201, r.text

    assert [c["origin"] for c in manager.created] == ["agent_pat", "session"]


def test_agent_responses_sync_passes_the_origin(env, monkeypatch):
    from app.api import agent_runtime
    from tests.test_agent_sessions_api import _mint_agent_pat, _register_agent_pat_row

    calls: list[dict] = []

    async def _fake(manager, **kwargs):
        calls.append(kwargs)
        return {"chat_id": "chat-1", "answer": "ok", "timed_out": False, "error": None}

    monkeypatch.setattr(agent_runtime, "run_one_shot", _fake)
    monkeypatch.setattr(agent_runtime, "get_current_chat_manager", lambda: object())
    token_id = str(uuid.uuid4())
    pat = _mint_agent_pat("owner@test.com", "owner1", env["agent_id"], token_id)
    _register_agent_pat_row("owner1", env["agent_id"], pat, token_id)

    r = env["client"].post("/api/v1/agents/support-bot/responses", json={"input": "hi"}, headers=_auth(pat))
    assert r.status_code == 200, r.text
    assert calls[-1]["origin"] == "agent_pat"


def test_agent_responses_background_job_carries_the_origin(env, monkeypatch):
    from tests.test_agent_sessions_api import _mint_agent_pat, _register_agent_pat_row

    token_id = str(uuid.uuid4())
    pat = _mint_agent_pat("owner@test.com", "owner1", env["agent_id"], token_id)
    _register_agent_pat_row("owner1", env["agent_id"], pat, token_id)

    r = env["client"].post(
        "/api/v1/agents/support-bot/responses", json={"input": "later", "background": True}, headers=_auth(pat)
    )
    assert r.status_code == 202, r.text
    from src.repositories import jobs_repo

    job = jobs_repo().get(r.json()["job_id"])
    assert job["payload_json"]["origin"] == "agent_pat"


@pytest.mark.parametrize(
    ("payload_extra", "expected"),
    [
        ({"origin": "agent_pat"}, "agent_pat"),
        ({"origin": "user_pat"}, "user_pat"),
        ({"origin": "schedule"}, "schedule"),
        ({"metadata": {"trigger": "agent_schedule"}}, None),
        ({}, None),
    ],
)
def test_worker_passes_the_job_origin(env, monkeypatch, payload_extra, expected):
    from app.chat import headless

    seen: list[dict] = []

    async def _fake(manager, **kwargs):
        seen.append(kwargs)
        return {"chat_id": "c1", "answer": "a", "timed_out": False}

    monkeypatch.setattr(headless, "run_one_shot", _fake)
    from app.worker.kinds import _run_agent_response

    payload = {
        "mode": "fresh",
        "owner_user_id": "owner1",
        "owner_email": "owner@test.com",
        "agent_id": env["agent_id"],
        "prompt": "p",
        **payload_extra,
    }

    async def _drive():
        from app.chat.manager import set_current_chat_manager

        set_current_chat_manager(object())
        try:
            await asyncio.to_thread(_run_agent_response, payload)
        finally:
            set_current_chat_manager(None)

    asyncio.run(_drive())
    assert seen[-1]["origin"] == expected


def test_schedule_jobs_carry_the_schedule_origin(env):
    from app.api.agent_schedules import _enqueue_schedule_job
    from src.repositories import agents_repo

    agent = agents_repo().get_by_id(env["agent_id"])
    row = {"id": "sch_1", "name": "daily", "prompt": "p", "response_format": None}
    job = _enqueue_schedule_job(row, agent, {"email": "owner@test.com"}, idempotency_key="k1")
    assert job["payload_json"]["origin"] == "schedule"


def test_run_one_shot_forwards_the_origin():
    from app.chat.headless import run_one_shot

    created: list[dict] = []

    class _Mgr:
        async def create_session(self, **kwargs):
            created.append(kwargs)
            raise RuntimeError("stop here")

    with pytest.raises(RuntimeError):
        asyncio.run(run_one_shot(_Mgr(), user_email="u@x", agent_id="a", prompt="p", timeout_s=1, origin="agent_pat"))
    assert created[0]["origin"] == "agent_pat"


@pytest.mark.parametrize("parent_origin", ["agent_pat", "session"])
def test_a_delegated_child_inherits_the_parent_origin(delegation_manager, e2e_env, sessions, parent_origin):
    from tests.test_agent_delegation import (
        _drive_one_child_to_answer,
        _register_a_live_session,
        _seed_agent,
        _seed_user,
    )

    mgr = delegation_manager
    _seed_user("caller@test.com", "caller1")
    _seed_agent(agent_id=str(uuid.uuid4()), owner_id="caller1", slug="b-agent")
    a_live = _register_a_live_session(mgr, "chat_a", "caller@test.com")
    sessions["chat_a"] = _session(parent_origin)

    created: list[dict] = []
    original = mgr.create_session

    async def _recording(**kwargs):
        created.append(kwargs)
        return await original(**kwargs)

    mgr.create_session = _recording

    async def _run():
        task = asyncio.create_task(
            mgr.handle_delegation(
                a_live.chat_id,
                target_slug="b-agent",
                message="hello",
                caller_user_id="caller1",
                caller_email="caller@test.com",
            )
        )
        await _drive_one_child_to_answer(mgr, a_live.chat_id, "hi")
        return await task

    result = asyncio.run(_run())
    assert result["status"] == "ok", result
    assert created[0]["origin"] == parent_origin


def test_slack_sessions_default_to_the_slack_origin(delegation_manager, e2e_env):
    from app.chat.types import Surface

    mgr = delegation_manager
    created: list[dict] = []
    original = mgr._repo.create_session

    def _recording(**kwargs):
        created.append(kwargs)
        return original(**kwargs)

    mgr._repo.create_session = _recording
    asyncio.run(mgr.create_session(user_email="u@test.com", surface=Surface.SLACK_DM, slack_channel_id="D1"))
    asyncio.run(
        mgr.create_session(
            user_email="u@test.com",
            surface=Surface.SLACK_DM,
            slack_channel_id="D2",
            agent_id="agent_1",
        )
    )
    asyncio.run(
        mgr.create_session(
            user_email="u@test.com", surface=Surface.SLACK_THREAD, slack_channel_id="C1", slack_thread_ts="1.0"
        )
    )
    asyncio.run(
        mgr.create_session(
            user_email="owner@test.com",
            surface=Surface.SLACK_THREAD,
            slack_channel_id="C1",
            slack_thread_ts="2.0",
            agent_id="agent_1",
        )
    )
    asyncio.run(mgr.create_session(user_email="u@test.com", surface=Surface.WEB))
    assert [c["origin"] for c in created] == ["slack_dm", "slack_dm", "slack_thread", "slack_routed", None]


def test_the_slack_producer_path_marks_routed_threads(e2e_env):
    from app.chat.config import ChatConfig
    from app.chat.manager import resolve_or_create_slack_session
    from app.chat.types import Surface

    created: list[dict] = []

    class _Repo:
        def get_slack_thread_session(self, *a):
            return None

        def create_session(self, **kwargs):
            created.append(kwargs)
            return SimpleNamespace(id="s1")

    resolve_or_create_slack_session(
        _Repo(),
        ChatConfig(enabled=True, concurrency_per_user=5, provider="docker"),
        user_email="owner@test.com",
        surface=Surface.SLACK_THREAD,
        slack_channel_id="C1",
        slack_thread_ts="3.0",
        agent_id="agent_1",
    )
    assert created[0]["origin"] == "slack_routed"


@pytest.mark.parametrize("origin", ["slack_routed", None])
def test_routed_and_legacy_slack_threads_are_refused(sessions, origin):
    sessions["t"] = _session(origin, surface="slack_thread", agent_id="agent_1" if origin else None)
    with pytest.raises(SourceAccessRefusal) as exc:
        so.assert_session_reads_as_person(_request(chat_session_id="t"), {"id": "u1"})
    assert exc.value.reason == "principal_unresolvable"
    assert "Slack" in exc.value.hint


def test_a_person_slack_dm_reads_as_the_person(sessions):
    sessions["d"] = _session("slack_dm", surface="slack_dm", agent_id=None)
    so.assert_session_reads_as_person(_request(chat_session_id="d"), {"id": "u1"})


def _owner_session(env, monkeypatch):
    from app.api import agent_sessions
    from tests.test_agent_sessions_api import FakeManager

    manager = FakeManager()
    monkeypatch.setattr(agent_sessions, "get_current_chat_manager", lambda: manager)
    r = env["client"].post("/api/v1/agents/support-bot/sessions", json={}, headers=_auth(env["owner_token"]))
    assert r.status_code == 201, r.text
    return r.json()["session_id"]


def _agent_pat(env):
    from tests.test_agent_sessions_api import _mint_agent_pat, _register_agent_pat_row

    token_id = str(uuid.uuid4())
    pat = _mint_agent_pat("owner@test.com", "owner1", env["agent_id"], token_id)
    _register_agent_pat_row("owner1", env["agent_id"], pat, token_id)
    return pat


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("messages", {"input": "hi"}),
        ("approvals/appr-1", {"decision": "approve"}),
        ("questions/q-1", {"answers": {}}),
    ],
)
def test_an_agent_pat_driving_a_person_session_marks_it(env, monkeypatch, path, body):
    from app.api import agent_sessions

    session_id = _owner_session(env, monkeypatch)
    marked: list[str] = []
    monkeypatch.setattr(agent_sessions, "mark_driven_by_agent_pat", marked.append)

    env["client"].post(f"/api/v1/sessions/{session_id}/{path}", json=body, headers=_auth(env["owner_token"]))
    assert marked == []
    env["client"].post(f"/api/v1/sessions/{session_id}/{path}", json=body, headers=_auth(_agent_pat(env)))
    assert marked == [session_id]


def test_reading_a_session_with_an_agent_pat_does_not_mark_it(env, monkeypatch):
    from app.api import agent_sessions

    session_id = _owner_session(env, monkeypatch)
    marked: list[str] = []
    monkeypatch.setattr(agent_sessions, "mark_driven_by_agent_pat", marked.append)
    r = env["client"].get(f"/api/v1/sessions/{session_id}", headers=_auth(_agent_pat(env)))
    assert r.status_code == 200, r.text
    assert marked == []


def _grantee_session(env, monkeypatch):
    from app.api import agent_sessions
    from app.auth.jwt import create_access_token
    from src.db import SYSTEM_EVERYONE_GROUP, get_system_db
    from src.repositories import user_group_members_repo, user_groups_repo
    from src.repositories.users import UserRepository
    from tests.test_agent_sessions_api import FakeManager, _grant_agent_to_group

    conn = get_system_db()
    UserRepository(conn).create(id="other1", email="other@test.com", name="Other")
    conn.close()
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    user_group_members_repo().add_member("other1", everyone["id"], source="system_seed")
    _grant_agent_to_group("other1", env["agent_id"], "foreign-driver-grp")
    grantee_token = create_access_token("other1", "other@test.com")
    monkeypatch.setattr(agent_sessions, "get_current_chat_manager", lambda: FakeManager())
    r = env["client"].post(f"/api/v1/agents/{env['agent_id']}/sessions", json={}, headers=_auth(grantee_token))
    assert r.status_code == 201, r.text
    return r.json()["session_id"], grantee_token


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("messages", {"input": "hi"}),
        ("approvals/appr-1", {"decision": "approve"}),
        ("questions/q-1", {"answers": {}}),
    ],
)
def test_the_agent_owner_driving_a_grantees_session_marks_it_foreign(env, monkeypatch, path, body):
    from app.api import agent_sessions

    session_id, grantee_token = _grantee_session(env, monkeypatch)
    foreign: list[str] = []
    by_pat: list[str] = []
    monkeypatch.setattr(agent_sessions, "mark_driven_by_foreign_principal", foreign.append)
    monkeypatch.setattr(agent_sessions, "mark_driven_by_agent_pat", by_pat.append)

    env["client"].post(f"/api/v1/sessions/{session_id}/{path}", json=body, headers=_auth(grantee_token))
    assert foreign == []
    env["client"].post(f"/api/v1/sessions/{session_id}/{path}", json=body, headers=_auth(env["owner_token"]))
    assert foreign == [session_id]
    assert by_pat == []


def test_the_agent_owner_driving_a_grantees_session_made_private_meanwhile_is_refused(env, monkeypatch):
    from app.api import agent_sessions
    from src.source_access.refusals import SourceAccessRefusal

    session_id, _grantee_token = _grantee_session(env, monkeypatch)

    def _refuse(sid):
        raise SourceAccessRefusal("session_private", session_id=sid)

    monkeypatch.setattr(agent_sessions, "mark_driven_by_foreign_principal", _refuse)
    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages", json={"input": "hi"}, headers=_auth(env["owner_token"])
    )
    assert r.status_code == 403, r.text
    assert "session_private" in r.text


def test_the_owner_driving_their_own_session_stays_a_person(env, monkeypatch):
    from app.api import agent_sessions

    session_id = _owner_session(env, monkeypatch)
    foreign: list[str] = []
    monkeypatch.setattr(agent_sessions, "mark_driven_by_foreign_principal", foreign.append)
    env["client"].post(
        f"/api/v1/sessions/{session_id}/messages", json={"input": "hi"}, headers=_auth(env["owner_token"])
    )
    assert foreign == []


def _sandbox_token(session_id: str) -> str:
    from app.auth.access import mint_session_jwt

    return mint_session_jwt("owner@test.com", session_id)


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("messages", {"input": "hi"}),
        ("approvals/appr-1", {"decision": "approve"}),
        ("questions/q-1", {"answers": {}}),
    ],
)
def test_a_sandbox_credential_cannot_drive_another_session(env, monkeypatch, path, body):
    from app.api import agent_sessions

    target = _owner_session(env, monkeypatch)
    sandbox_session = _owner_session(env, monkeypatch)
    marked: list[str] = []
    monkeypatch.setattr(agent_sessions, "mark_driven_by_foreign_principal", marked.append)
    monkeypatch.setattr(agent_sessions, "mark_driven_by_agent_pat", marked.append)

    r = env["client"].post(
        f"/api/v1/sessions/{target}/{path}", json=body, headers=_auth(_sandbox_token(sandbox_session))
    )
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "session_credential_mismatch"
    assert marked == []


def test_a_sandbox_credential_still_drives_its_own_session(env, monkeypatch):
    session_id = _owner_session(env, monkeypatch)
    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages", json={"input": "hi"}, headers=_auth(_sandbox_token(session_id))
    )
    assert r.status_code == 200, r.text


def _web_chat_repo(monkeypatch):
    from app.api import chat as chat_api
    from app.chat.persistence import ChatRepository
    from src.db import get_system_db

    monkeypatch.setattr(chat_api, "_get_repo", lambda request: ChatRepository(get_system_db()))


def test_a_sandbox_credential_gets_no_ticket_for_another_session(env, monkeypatch):
    _web_chat_repo(monkeypatch)
    target = _owner_session(env, monkeypatch)
    sandbox_session = _owner_session(env, monkeypatch)

    refused = env["client"].post(f"/api/chat/sessions/{target}/ticket", headers=_auth(_sandbox_token(sandbox_session)))
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "session_credential_mismatch"
    own = env["client"].post(f"/api/chat/sessions/{target}/ticket", headers=_auth(_sandbox_token(target)))
    assert own.status_code == 201, own.text
    browser = env["client"].post(f"/api/chat/sessions/{target}/ticket", headers=_auth(env["owner_token"]))
    assert browser.status_code == 201, browser.text


def test_a_sandbox_credential_gets_no_join_ticket_for_another_session(env, monkeypatch):
    _web_chat_repo(monkeypatch)
    target = _owner_session(env, monkeypatch)
    sandbox_session = _owner_session(env, monkeypatch)
    r = env["client"].post(f"/api/chat/{target}/join-ticket", headers=_auth(_sandbox_token(sandbox_session)))
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "session_credential_mismatch"


def test_the_owner_driving_a_session_of_a_same_email_case_variant_is_foreign(env, monkeypatch):
    from app.api import agent_sessions
    from app.auth.jwt import create_access_token
    from src.db import SYSTEM_EVERYONE_GROUP, get_system_db
    from src.repositories import user_group_members_repo, user_groups_repo
    from src.repositories.users import UserRepository
    from tests.test_agent_sessions_api import FakeManager, _grant_agent_to_group

    conn = get_system_db()
    UserRepository(conn).create(id="variant1", email="Owner@test.com", name="Variant")
    conn.close()
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    user_group_members_repo().add_member("variant1", everyone["id"], source="system_seed")
    _grant_agent_to_group("variant1", env["agent_id"], "variant-grp")
    variant_token = create_access_token("variant1", "Owner@test.com")
    monkeypatch.setattr(agent_sessions, "get_current_chat_manager", lambda: FakeManager())
    r = env["client"].post(f"/api/v1/agents/{env['agent_id']}/sessions", json={}, headers=_auth(variant_token))
    assert r.status_code == 201, r.text
    session_id = r.json()["session_id"]
    foreign: list[str] = []
    monkeypatch.setattr(agent_sessions, "mark_driven_by_foreign_principal", foreign.append)

    env["client"].post(f"/api/v1/sessions/{session_id}/messages", json={"input": "hi"}, headers=_auth(variant_token))
    assert foreign == []
    env["client"].post(
        f"/api/v1/sessions/{session_id}/messages", json={"input": "hi"}, headers=_auth(env["owner_token"])
    )
    assert foreign == [session_id]


@pytest.mark.parametrize("admitted", [True, False])
def test_mark_driven_by_foreign_principal_escalates_through_the_repository(monkeypatch, admitted):
    from src.source_access.refusals import SourceAccessRefusal

    calls: list[tuple] = []

    class _Repo:
        def escalate_origin(self, session_id, origin, *, keep, unless_private=False):
            calls.append((session_id, origin, keep, unless_private))
            return admitted

    monkeypatch.setattr("src.repositories.chat_session_repo", lambda: _Repo())
    if admitted:
        so.mark_driven_by_foreign_principal("s1")
    else:
        with pytest.raises(SourceAccessRefusal) as exc:
            so.mark_driven_by_foreign_principal("s1", "u1")
        assert exc.value.reason == "session_private"
    [(sid, origin, keep, unless_private)] = calls
    assert (sid, origin, unless_private) == ("s1", "foreign_driver", True)
    assert set(keep) == so.REFUSED_ORIGINS
    assert "foreign_driver" in so.ORIGINS


def test_mark_driven_by_agent_pat_escalates_through_the_repository(monkeypatch):
    calls: list[tuple] = []

    class _Repo:
        def escalate_origin(self, session_id, origin, *, keep):
            calls.append((session_id, origin, keep))
            return True

    monkeypatch.setattr("src.repositories.chat_session_repo", lambda: _Repo())
    so.mark_driven_by_agent_pat("s1")
    [(sid, origin, keep)] = calls
    assert (sid, origin) == ("s1", "agent_pat")
    assert set(keep) == so.REFUSED_ORIGINS


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    from fastapi.testclient import TestClient

    from app.auth.jwt import create_access_token
    from src.db import SYSTEM_EVERYONE_GROUP, get_system_db
    from src.repositories import agents_repo, resource_grants_repo, user_group_members_repo, user_groups_repo
    from src.repositories.users import UserRepository

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")
    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    conn.close()
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    user_group_members_repo().add_member("owner1", everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="owner1", name="Support Bot", slug="support-bot")
    return {
        "client": TestClient(shared_app),
        "owner_token": create_access_token("owner1", "owner@test.com"),
        "agent_id": agent_id,
    }


@pytest.fixture
def delegation_manager(e2e_env, tmp_path):
    from unittest.mock import AsyncMock, MagicMock

    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.persistence import ChatRepository
    from src.db import get_system_db
    from tests.chat_fakes import FakeHandle
    from tests.test_agent_delegation import _make_workdir_mgr

    repo = ChatRepository(get_system_db())
    provider = MagicMock()
    provider.spawn = AsyncMock(side_effect=lambda **kwargs: FakeHandle())
    return ChatManager(
        provider=provider,
        workdir_mgr=_make_workdir_mgr(tmp_path, repo),
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=5, provider="docker"),
    )


class _Users:
    def __init__(self, rows):
        self.rows = rows

    def get_by_email(self, email):
        return next((r for r in self.rows if r["email"] == email), None)

    def get_by_email_ci(self, email):
        return next((r for r in self.rows if r["email"].lower() == email.lower()), None)


@pytest.mark.parametrize(
    ("session_email", "driver_id", "foreign"),
    [
        ("Analyst@Test.com", "analyst1", False),
        ("analyst@test.com", "analyst1", False),
        ("analyst@test.com", "owner1", True),
        ("nobody@test.com", "analyst1", True),
    ],
)
def test_the_session_creator_is_matched_by_user_id_whatever_the_email_case(
    monkeypatch, session_email, driver_id, foreign
):
    from app.api import agent_sessions

    users = _Users([{"id": "analyst1", "email": "analyst@test.com"}, {"id": "owner1", "email": "owner@test.com"}])
    monkeypatch.setattr("src.repositories.users_repo", lambda: users)
    principal = SimpleNamespace(user={"id": driver_id}, session=SimpleNamespace(user_email=session_email))

    assert agent_sessions._drives_someone_elses_session(principal) is foreign
