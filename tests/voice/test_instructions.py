from __future__ import annotations

import hashlib

import pytest

from tests.db_pg.conftest import (  # noqa: F401
    _pg_engine_session,
    _pg_url,
    pg_backend,
    pg_engine,
    seeded_app_both,
    state_backend,
)

TEXT_V1 = "You are the CEO. Answer briefly."


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setattr(
        "src.voice.config.get_value",
        lambda *keys, default=None: True if keys == ("voice", "enabled") else default,
    )
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def env(state_backend, seeded_app_both):  # noqa: F811
    if state_backend != "pg":
        pytest.skip("Instruction artifacts are Postgres-only")
    from src.repositories import agents_repo, users_repo

    users_repo().create(id="stranger1", email="stranger@test.com", name="Stranger")
    agents_repo().create(id="agent-ceo", owner_user_id="analyst1", name="CEO", slug="ceo", system_prompt="stored")
    agents_repo().create(
        id="agent-scoped",
        owner_user_id="analyst1",
        name="Scoped",
        slug="scoped",
        tables_mode="selected",
        plugins_mode="selected",
        connections_mode="selected",
        memory_mode="selected",
    )
    return {
        "c": seeded_app_both["client"],
        "owner": {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"},
        "admin_token": seeded_app_both["admin_token"],
    }


def _artifact(env, markdown: str) -> dict:
    r = env["c"].post(
        "/api/artifacts", json={"markdown": markdown, "title": "How to work with me"}, headers=env["owner"]
    )
    assert r.status_code == 201, r.text
    return r.json()


def _url(agent_id: str) -> str:
    return f"/api/v1/agents/{agent_id}/instruction-artifact"


def _agent(agent_id: str) -> dict:
    from src.repositories import agents_repo

    return agents_repo().get_by_id(agent_id)


def _bind(env, agent_id: str, artifact: dict) -> dict:
    r = env["c"].put(_url(agent_id), json={"artifact_id": artifact["id"]}, headers=env["owner"])
    assert r.status_code == 200, r.text
    return r.json()


def _stranger() -> dict:
    from src.repositories import users_repo

    return dict(users_repo().get_by_id("stranger1"))


def test_routes_absent_while_voice_calls_switch_off(env, monkeypatch):
    from src.voice.instructions import resolve_agent_instructions

    artifact = _artifact(env, TEXT_V1)
    _bind(env, "agent-ceo", artifact)
    monkeypatch.setattr("src.voice.config.get_value", lambda *keys, default=None: default)
    url = _url("agent-ceo")
    answers = [
        env["c"].get(url, headers=env["owner"]),
        env["c"].put(url, json={"artifact_id": artifact["id"]}, headers=env["owner"]),
        env["c"].delete(url, headers=env["owner"]),
    ]
    assert [(r.status_code, r.json()["detail"]) for r in answers] == [(404, {"kind": "voice_calls_disabled"})] * 3
    assert resolve_agent_instructions(_agent("agent-ceo")).text.strip() == TEXT_V1


def test_resolution_snapshots_version_and_hash(env):
    from src.voice.instructions import resolve_agent_instructions

    art = _artifact(env, TEXT_V1)
    _bind(env, "agent-ceo", art)
    r = resolve_agent_instructions(_agent("agent-ceo"))
    assert r.text.strip() == TEXT_V1
    assert (r.artifact_id, r.version) == (art["id"], 1)
    assert r.sha256 == hashlib.sha256(r.text.encode("utf-8")).hexdigest()

    v2 = env["c"].post(
        f"/api/artifacts/{art['id']}/versions", json={"markdown": "New text", "base_version": 1}, headers=env["owner"]
    )
    assert v2.status_code in (200, 201), v2.text
    again = resolve_agent_instructions(_agent("agent-ceo"))
    assert again.version == 2 and again.text.strip() == "New text"


def test_too_long_refused_at_bind_and_resolve(env):
    from src.repositories import agent_prompt_bindings_repo
    from src.voice.instructions import InstructionsUnavailable, resolve_agent_instructions

    art = _artifact(env, "x" * 40_001)
    r = env["c"].put(_url("agent-ceo"), json={"artifact_id": art["id"]}, headers=env["owner"])
    assert r.status_code == 422 and r.json()["detail"]["error"] == "instructions_too_long"
    agent_prompt_bindings_repo().bind_artifact("agent-ceo", artifact_id=art["id"], updated_by="analyst1")
    with pytest.raises(InstructionsUnavailable, match="instructions_too_long"):
        resolve_agent_instructions(_agent("agent-ceo"))


def test_caller_without_read_refused_without_naming_artifact(env):
    from src.voice.instructions import InstructionAccessDenied, assert_caller_may_use

    art = _artifact(env, TEXT_V1)
    _bind(env, "agent-ceo", art)
    with pytest.raises(InstructionAccessDenied) as exc:
        assert_caller_may_use(_stranger(), _agent("agent-ceo"))
    assert art["title"] not in str(exc.value) and art["id"] not in str(exc.value)


def test_deleted_artifact_fails_closed_in_text(env):
    from src.initial_workspace import resolve_agent_prompt
    from src.voice.instructions import INSTRUCTIONS_UNAVAILABLE_PERSONA

    art = _artifact(env, TEXT_V1)
    _bind(env, "agent-ceo", art)
    assert env["c"].delete(f"/api/artifacts/{art['id']}", headers=env["owner"]).status_code in (200, 204)
    assert resolve_agent_prompt(_agent("agent-ceo")) == INSTRUCTIONS_UNAVAILABLE_PERSONA
    shown = env["c"].get(_url("agent-ceo"), headers=env["owner"]).json()
    assert shown["warning"]


def test_selected_scope_agent_reads_artifact_with_owner_access(env):
    from src.initial_workspace import resolve_agent_prompt
    from src.repositories import artifacts_repo
    from src.voice.instructions import (
        INSTRUCTIONS_UNAVAILABLE_PERSONA,
        InstructionsUnavailable,
        resolve_agent_instructions,
    )

    admin = {"Authorization": f"Bearer {env['admin_token']}"}
    created = env["c"].post(
        "/api/artifacts", json={"markdown": TEXT_V1, "title": "Shared playbook"}, headers=admin
    )
    assert created.status_code == 201, created.text
    art_id = created.json()["id"]
    artifacts_repo().update_settings(art_id, visibility="instance", instance_audience="everyone")

    r = env["c"].put(_url("agent-scoped"), json={"artifact_id": art_id}, headers=env["owner"])
    assert r.status_code == 200, r.text
    assert r.json()["warning"] is None
    assert resolve_agent_instructions(_agent("agent-scoped")).text.strip() == TEXT_V1
    assert resolve_agent_prompt(_agent("agent-scoped")).strip() == TEXT_V1

    artifacts_repo().update_settings(art_id, instance_audience="shared")
    with pytest.raises(InstructionsUnavailable, match="instructions_unavailable"):
        resolve_agent_instructions(_agent("agent-scoped"))
    assert resolve_agent_prompt(_agent("agent-scoped")) == INSTRUCTIONS_UNAVAILABLE_PERSONA


def test_bind_refused_when_owner_cannot_read(env):
    admin = {"Authorization": f"Bearer {env['admin_token']}"}
    created = env["c"].post("/api/artifacts", json={"markdown": TEXT_V1, "title": "Admin only"}, headers=admin)
    assert created.status_code == 201, created.text
    r = env["c"].put(_url("agent-scoped"), json={"artifact_id": created.json()["id"]}, headers=admin)
    assert r.status_code == 422 and r.json()["detail"]["error"] == "instruction_artifact_owner_cannot_read"


def test_bind_reports_unreadable_content_not_owner_access(env, monkeypatch):
    from src.artifacts.errors import ArtifactError

    art = _artifact(env, TEXT_V1)

    def missing_content(*args, **kwargs):
        raise ArtifactError("version_missing", 404, "The published version is missing.")

    monkeypatch.setattr("src.artifacts.agent_access.read_content", missing_content)
    r = env["c"].put(_url("agent-ceo"), json={"artifact_id": art["id"]}, headers=env["owner"])
    assert r.status_code == 422 and r.json()["detail"]["error"] == "instruction_artifact_unreadable"


def test_text_session_refused_for_caller_without_read(env):
    import asyncio

    from app.chat.manager import ChatManager
    from app.chat.types import Surface
    from src.voice.instructions import InstructionAccessDenied

    art = _artifact(env, TEXT_V1)
    _bind(env, "agent-ceo", art)
    manager = ChatManager.__new__(ChatManager)
    with pytest.raises(InstructionAccessDenied):
        asyncio.run(
            manager.create_session(user_email="stranger@test.com", surface=Surface.API, agent_id="agent-ceo")
        )


def test_agent_token_cannot_change_agent_configuration(env):
    import uuid

    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo, users_repo

    owner = users_repo().get_by_id("analyst1")
    token_id = str(uuid.uuid4())
    token = create_access_token(
        user_id="analyst1",
        email=owner["email"],
        token_id=token_id,
        typ="agent_pat",
        extra_claims={"agent_id": "agent-ceo"},
    )
    access_token_repo().create(
        id=token_id,
        user_id="analyst1",
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        agent_id="agent-ceo",
    )
    agent_headers = {"Authorization": f"Bearer {token}"}
    art = _artifact(env, TEXT_V1)
    answers = [
        env["c"].put(_url("agent-scoped"), json={"artifact_id": art["id"]}, headers=agent_headers),
        env["c"].delete(_url("agent-scoped"), headers=agent_headers),
        env["c"].put("/api/v1/agents/agent-scoped/voice-settings", json={"enabled": True}, headers=agent_headers),
    ]
    assert [r.status_code for r in answers] == [403, 403, 403]
    shown = env["c"].get(_url("agent-scoped"), headers=env["owner"]).json()
    assert shown["artifact_id"] is None
