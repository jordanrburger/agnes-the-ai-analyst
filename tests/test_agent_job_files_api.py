"""`GET /api/v1/jobs/{job_id}/files` + `.../files/download` (TEAG-234).

A one-shot `agent_ask` / `POST /api/v1/agents/{slug}/responses` run can write
files under `outputs/` in its sandbox; `app/chat/artifact_harvest.py` already
copies those into `agent_artifacts` rows at turn-end. Before this, a
Desktop/MCP (agent-API) caller had no route to list or download them — the
only existing serving route (`app/api/chat_session_files.py`) is not on the
agent-PAT allowed-prefix list (`/api/v1/agents/`, `/api/v1/sessions/`,
`/api/v1/jobs/`).

These two routes resolve `job_id` -> the underlying session id using the
SAME ownership + agent-PAT-scope check `GET /api/v1/jobs/{job_id}` already
uses (`_owned_job_or_404`), then delegate to `app.api.chat_session_files`'s
shared `list_files_for_chat`/`download_file_for_chat` engine-or-host branch —
nothing here re-implements path validation, provider gating, or file serving.

Tests seed a job directly via `jobs_repo()` (mirroring
`tests/test_agent_job_get_mcp.py`) rather than running a real chat turn, and
seed an `agent_artifacts` row directly (mirroring
`tests/test_agent_artifacts_api.py`) rather than a real sandbox harvest — the
host-provider (default) tests never touch the `chat_sessions` table, so a
fake `session_id` is enough for them. The kai-agent (engine-provider) tests
near the bottom DO need a session row's `sandbox_id`, which they get from a
fake `app.state.chat_repo` rather than a real `chat_sessions` row, for the
same reason.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")

    from src.db import SYSTEM_EVERYONE_GROUP, get_system_db
    from src.repositories import agents_repo, resource_grants_repo, user_group_members_repo, user_groups_repo
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    UserRepository(conn).create(id="other1", email="other@test.com", name="Other")
    conn.close()

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    user_group_members_repo().add_member("owner1", everyone["id"], source="system_seed")
    user_group_members_repo().add_member("other1", everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")

    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="owner1", name="Support Bot", slug="support-bot")
    other_agent_id = str(uuid.uuid4())
    agents_repo().create(id=other_agent_id, owner_user_id="owner1", name="Other Agent", slug="other-agent")

    shared_app.state.chat_config = SimpleNamespace(provider="docker")

    return {
        "client": TestClient(shared_app),
        "owner_token": create_access_token("owner1", "owner@test.com"),
        "other_token": create_access_token("other1", "other@test.com"),
        "agent_id": agent_id,
        "other_agent_id": other_agent_id,
    }


def _enqueue_background_job(env, *, slug: str = "support-bot") -> str:
    r = env["client"].post(
        f"/api/v1/agents/{slug}/responses",
        json={"input": "write a report", "background": True},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202, r.text
    return r.json()["job_id"]


def _complete_job(job_id: str, *, session_id: str = "s1", worker_id: str = "w1") -> None:
    from src.repositories import jobs_repo

    claimed = jobs_repo().claim_next(kinds=["agent_response"], worker_id=worker_id)
    assert claimed["id"] == job_id
    jobs_repo().complete(job_id, worker_id, claimed["lease_token"], {"answer": "done", "session_id": session_id})


def _seed_harvested(session_id: str, agent_id: str, **overrides) -> str:
    from src.repositories import agent_artifacts_repo

    artifact_id = overrides.pop("id", str(uuid.uuid4()))
    kwargs = {
        "id": artifact_id,
        "session_id": session_id,
        "agent_id": agent_id,
        "owner_user_id": "owner1",
        "filename": "report.csv",
        "object_key": f"agent-artifacts/{session_id}/report.csv",
        "size_bytes": 12,
        "content_type": "text/csv",
        "md5": "deadbeef",
    }
    kwargs.update(overrides)
    agent_artifacts_repo().create(**kwargs)
    return artifact_id


class FakeObjectStore:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def put_bytes(self, key: str, data: bytes, md5: str) -> None:
        self.objects[key] = data

    def get_bytes(self, key: str):
        return self.objects.get(key)


# ---------------------------------------------------------------------------
# GET /api/v1/jobs/{job_id}/files
# ---------------------------------------------------------------------------


def test_list_files_returns_harvested_entries(env):
    job_id = _enqueue_background_job(env)
    _complete_job(job_id, session_id="s1")
    _seed_harvested("s1", env["agent_id"])

    r = env["client"].get(f"/api/v1/jobs/{job_id}/files", headers=_auth(env["owner_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert [f["path"] for f in body["files"]] == ["outputs/report.csv"]
    assert body["files"][0]["name"] == "report.csv"
    assert body["files"][0]["size_bytes"] == 12


def test_list_files_for_a_job_with_no_session_yet_is_empty_not_404(env):
    job_id = _enqueue_background_job(env)  # still queued, no session yet

    r = env["client"].get(f"/api/v1/jobs/{job_id}/files", headers=_auth(env["owner_token"]))
    assert r.status_code == 200, r.text
    assert r.json()["files"] == []


def test_list_files_unknown_job_returns_404(env):
    r = env["client"].get("/api/v1/jobs/does-not-exist/files", headers=_auth(env["owner_token"]))
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "job_not_found"


def test_list_files_cross_owner_returns_404(env):
    job_id = _enqueue_background_job(env)
    _complete_job(job_id, session_id="s1")
    _seed_harvested("s1", env["agent_id"])

    r = env["client"].get(f"/api/v1/jobs/{job_id}/files", headers=_auth(env["other_token"]))
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "job_not_found"


def test_list_files_agent_pat_scoped_to_a_different_agent_returns_404(env):
    """Same defense-in-depth `GET /api/v1/jobs/{job_id}` applies: an agent PAT
    scoped to agent B must not read a job created against agent A, even
    though both jobs belong to the same owner."""
    import hashlib

    from src.repositories import access_token_repo

    job_id = _enqueue_background_job(env, slug="support-bot")
    _complete_job(job_id, session_id="s1")
    _seed_harvested("s1", env["agent_id"])

    token_id = str(uuid.uuid4())
    other_agent_pat = create_access_token(
        user_id="owner1",
        email="owner@test.com",
        token_id=token_id,
        typ="agent_pat",
        extra_claims={"agent_id": env["other_agent_id"]},
    )
    access_token_repo().create(
        id=token_id,
        user_id="owner1",
        name="agent-pat",
        token_hash=hashlib.sha256(other_agent_pat.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        agent_id=env["other_agent_id"],
    )

    r = env["client"].get(f"/api/v1/jobs/{job_id}/files", headers=_auth(other_agent_pat))
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "job_not_found"


# ---------------------------------------------------------------------------
# GET /api/v1/jobs/{job_id}/files/download
# ---------------------------------------------------------------------------


def test_download_file_serves_harvested_bytes(env, monkeypatch):
    job_id = _enqueue_background_job(env)
    _complete_job(job_id, session_id="s1")
    store = FakeObjectStore()
    key = "agent-artifacts/s1/report.csv"
    store.put_bytes(key, b"a,b,c\n1,2,3\n", "abc")
    import app.api.chat_session_files as csf

    monkeypatch.setattr(csf, "object_store", lambda: store)
    _seed_harvested("s1", env["agent_id"], object_key=key)

    r = env["client"].get(
        f"/api/v1/jobs/{job_id}/files/download",
        params={"path": "outputs/report.csv"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200, r.text
    assert r.content == b"a,b,c\n1,2,3\n"
    assert 'filename="report.csv"' in r.headers["content-disposition"]
    assert r.headers["content-disposition"].startswith("attachment")


def test_download_unknown_path_returns_404(env):
    job_id = _enqueue_background_job(env)
    _complete_job(job_id, session_id="s1")

    r = env["client"].get(
        f"/api/v1/jobs/{job_id}/files/download",
        params={"path": "outputs/does-not-exist.csv"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 404


def test_download_for_a_job_with_no_session_yet_returns_404(env):
    job_id = _enqueue_background_job(env)  # still queued, no session yet

    r = env["client"].get(
        f"/api/v1/jobs/{job_id}/files/download",
        params={"path": "outputs/report.csv"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 404


def test_download_cross_owner_returns_404(env):
    job_id = _enqueue_background_job(env)
    _complete_job(job_id, session_id="s1")
    _seed_harvested("s1", env["agent_id"])

    r = env["client"].get(
        f"/api/v1/jobs/{job_id}/files/download",
        params={"path": "outputs/report.csv"},
        headers=_auth(env["other_token"]),
    )
    assert r.status_code == 404


def test_download_rejects_path_traversal(env):
    job_id = _enqueue_background_job(env)
    _complete_job(job_id, session_id="s1")

    r = env["client"].get(
        f"/api/v1/jobs/{job_id}/files/download",
        params={"path": "../../etc/passwd"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 400


def test_download_unknown_job_returns_404(env):
    r = env["client"].get(
        "/api/v1/jobs/does-not-exist/files/download",
        params={"path": "outputs/report.csv"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "job_not_found"
