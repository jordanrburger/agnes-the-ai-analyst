"""``POST /api/chat/sessions`` with ``profile=artifact-companion`` on the
Postgres backend — the 201 path: the server-owned binding lands on the row
(``latest`` resolved once, the pin derived from the same snapshot), the
response's subject line carries the PINNED version, ``agent_id`` stays the
reader's default agent (never the pin), and the audit row names the profile.

Built like ``tests/db_pg/test_chat_pg.py::test_session_responses_carry_agent_
id_on_postgres``: real router, PG-backed repository, no-op provider.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from tests.test_artifacts_companion_context import PIN_FP, PIN_ID, _agent, _AgentsRepo, _ArtifactsRepo, _pub

READER = {"id": "pgreader1", "email": "pg-reader@test.com", "is_admin": False}


@pytest.fixture
def engine(pg_engine):
    from pathlib import Path

    from alembic.config import Config

    from tests.db_pg._schema_replay import migrate_to_head

    root = Path(__file__).resolve().parents[2]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    return pg_engine


@pytest.fixture
def api(engine, monkeypatch):
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    from app.api.chat import require_chat_access
    from app.api.chat import router as chat_router
    from app.auth.dependencies import get_current_user
    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.persistence import ChatRepository
    from app.chat.workdir import WorkdirManager
    from src.duckdb_conn import _open_duckdb

    monkeypatch.setenv("DATABASE_URL", str(engine.url))
    repo = ChatRepository(_open_duckdb(":memory:"))
    assert repo._sessions_pg is not None

    provider = MagicMock()
    provider.spawn = AsyncMock()
    workdirs = MagicMock(spec=WorkdirManager)
    workdirs.ensure_user_workdir = MagicMock()
    workdirs.prepare_session_dir = MagicMock(return_value="/tmp/fake")

    app = FastAPI()
    app.include_router(chat_router)
    app.state.chat_repo = repo
    app.state.chat_manager = ChatManager(
        provider=provider, workdir_mgr=workdirs, repo=repo, config=ChatConfig(enabled=True, concurrency_per_user=3)
    )

    async def _granted(u: dict = Depends(get_current_user)) -> dict:
        return u

    app.dependency_overrides[get_current_user] = lambda: READER
    app.dependency_overrides[require_chat_access] = _granted

    state = {
        "artifacts": _ArtifactsRepo(_pub()),
        "agents": _AgentsRepo([_agent()]),
        "switch": True,
        "level": "read",
        "audits": [],
        "default_agent": "reader-default-agent",
    }
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: state["artifacts"])
    monkeypatch.setattr("src.repositories.agents_repo", lambda: state["agents"])
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: state["level"])
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: state["switch"])
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": "artifacts.example.com"})
    monkeypatch.setattr("src.initial_workspace.resolve_agent_prompt", lambda row: None)
    import app.api.chat as chat_mod

    monkeypatch.setattr(chat_mod, "_default_agent_id", lambda owner_user_id: state["default_agent"])
    monkeypatch.setattr(chat_mod, "log_safe", lambda **kw: state["audits"].append(kw))
    return {"client": TestClient(app), "repo": repo, "state": state}


def _post(api, context):
    return api["client"].post(
        "/api/chat/sessions", json={"surface": "web", "profile": "artifact-companion", "profile_context": context}
    )


def test_a_companion_session_stores_the_server_owned_binding(api):
    resp = _post(api, {"artifact_id": "shr_cur", "version": "latest"})
    assert resp.status_code == 201, resp.text
    body = resp.json()

    row = api["repo"].get_session(body["id"])
    assert row.profile == "artifact-companion"
    assert row.profile_subject_id == "shr_cur"
    assert row.profile_context == {
        "artifact_id": "shr_cur",
        "version": 3,
        "agent_id": PIN_ID,
        "pin_fingerprint": PIN_FP,
    }
    # The reader's own default agent, never the pin (B1).
    assert body["agent_id"] == "reader-default-agent" == row.agent_id
    # The subject line shows the PINNED version, not the head.
    assert body["subject"]["kind"] == "artifact" and body["subject"]["version"] == 3
    created = [a for a in api["state"]["audits"] if a["action"] == "chat.session.create"]
    assert created and created[0]["params"] == {"surface": "web", "profile": "artifact-companion"}


def test_an_explicit_version_is_stored_as_given_and_shown(api):
    resp = _post(api, {"artifact_id": "art1", "version": 2})
    assert resp.status_code == 201, resp.text
    row = api["repo"].get_session(resp.json()["id"])
    assert row.profile_context == {"artifact_id": "art1", "version": 2, "agent_id": PIN_ID, "pin_fingerprint": PIN_FP}
    assert resp.json()["subject"]["version"] == 2


def test_an_unpinned_artifact_stores_an_explicit_null(api):
    api["state"]["artifacts"] = _ArtifactsRepo(_pub(chat_agent_id=None))
    resp = _post(api, {"artifact_id": "shr_cur", "version": 1})
    assert resp.status_code == 201, resp.text
    assert api["repo"].get_session(resp.json()["id"]).profile_context == {
        "artifact_id": "shr_cur",
        "version": 1,
        "agent_id": None,
        "pin_fingerprint": None,
    }


def test_a_companion_session_is_absent_from_the_rail(api):
    resp = _post(api, {"artifact_id": "shr_cur", "version": "latest"})
    assert resp.status_code == 201, resp.text
    listed = api["client"].get("/api/chat/sessions")
    assert listed.status_code == 200, listed.text
    assert resp.json()["id"] not in {s["id"] for s in listed.json()}


def test_two_readers_keep_their_own_companion_sessions(api):
    """Non-exclusive subject: reader B opening a companion on the same
    artifact must not archive reader A's conversation."""
    first = _post(api, {"artifact_id": "shr_cur", "version": "latest"})
    assert first.status_code == 201
    other = {"id": "pgreader2", "email": "pg-reader2@test.com", "is_admin": False}
    app = api["client"].app
    from app.auth.dependencies import get_current_user

    app.dependency_overrides[get_current_user] = lambda: other
    second = _post(api, {"artifact_id": "shr_cur", "version": "latest"})
    assert second.status_code == 201, second.text
    assert api["repo"].get_session(first.json()["id"]).archived is False
