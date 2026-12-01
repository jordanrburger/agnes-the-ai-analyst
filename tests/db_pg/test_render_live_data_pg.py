from __future__ import annotations

import re
import time
import uuid
from types import SimpleNamespace

import pytest

from app.auth.session_principal import AgentPrincipal
from tests.db_pg import test_artifacts_data_reader_pg as data_reader
from tests.db_pg.test_artifacts_data_reader_pg import NEW_QUERIES, HOST, READER, _publish, _viewer_with_approved_v1

stack = data_reader.stack
client = data_reader.client


class _RenderJobs:
    def __init__(self) -> None:
        self.jobs: dict[str, dict] = {}

    def running_for(self, job_id: str, user_id: str) -> bool:
        job = self.jobs.get(job_id)
        return bool(job and job["user_id"] == user_id and job["status"] == "running")

    def get(self, job_id: str) -> dict | None:
        return self.jobs.get(job_id)


@pytest.fixture
def render_jobs(monkeypatch):
    jobs = _RenderJobs()
    monkeypatch.setattr("src.repositories.render_jobs_repo", lambda: jobs)
    return jobs


def _agent(artifact_id: str) -> AgentPrincipal:
    return AgentPrincipal(
        session_id="sess-render",
        agent_id="agent-render",
        owner_user_id=READER,
        owner_email="r@example.com",
        intersection={"artifact": frozenset({artifact_id})},
        caller_user_id=READER,
        caller_email="r@example.com",
    )


def _session_origin() -> dict:
    now = int(time.time())
    return {"k": "session", "iat": now - 5, "exp": now + 3600}


def _render_page(
    client, stack, render_jobs, *, principal=None, surface: str = "all", origin=None, version=None, extra=None
):
    from app.render import grants
    from app.render import principal as render_principal

    artifact = stack["repo"].get(stack["artifact"]["id"])
    config = {"surface": surface, "origin": _session_origin() if origin is None else (origin or None), **(extra or {})}
    job = {
        "id": uuid.uuid4().hex,
        "user_id": READER,
        "status": "running",
        "artifact_id": artifact["id"],
        "version_number": int(version or artifact["head_version"]),
        "version_sha256": None,
        "principal": render_principal.snapshot(principal) if principal is not None else None,
        "config": config if principal is None else ({"origin": origin} if origin else {}),
    }
    render_jobs.jobs[job["id"]] = job
    token = grants.mint(job, share_id=str(artifact["share_id"]), host=HOST, ttl_s=60)
    page = client.get(
        f"/p/{artifact['share_id']}/v/{job['version_number']}/embed?g={token}", headers={"Accept": "text/html"}
    )
    assert page.status_code == 200, page.text
    return job, page


def _token(page) -> dict:
    found = re.search(r'data-token="([^"]+)"', page.text)
    assert found, "the rendered page carries no data token"
    return {"Authorization": f"Bearer {found.group(1)}"}


def test_render_of_a_viewer_mode_kpi_the_caller_can_read_gets_the_callers_rows(client, stack, render_jobs, monkeypatch):
    share = stack["artifact"]["share_id"]
    _viewer_with_approved_v1(stack, monkeypatch)

    _job, page = _render_page(client, stack, render_jobs)

    assert f"connect-src https://{HOST}" in page.headers["content-security-policy"]
    refreshed = client.post(f"/p/{share}/data/refresh", headers=_token(page))
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["snapshots"]["revenue"]["rows"] == [[1]]
    assert [call["user"]["id"] for call in stack["runner"].calls] == [READER]


def test_render_of_a_shared_mode_kpi_reads_the_shared_snapshot(client, stack, render_jobs):
    share = stack["artifact"]["share_id"]
    stack["live"].refresh_shared(stack["artifact"], actor_user_id=READER)

    _job, page = _render_page(client, stack, render_jobs)

    served = client.get(f"/p/{share}/data/revenue", headers=_token(page))
    assert served.status_code == 200, served.text
    assert served.json()["rows"] == [[1]]


def test_r1_a_render_credential_is_read_only_and_ends_with_its_job(client, stack, render_jobs):
    share = stack["artifact"]["share_id"]
    stack["live"].refresh_shared(stack["artifact"], actor_user_id=READER)
    job, page = _render_page(client, stack, render_jobs)
    auth = _token(page)

    refused = client.post(f"/p/{share}/data/refresh", headers=auth)
    assert refused.status_code == 403
    assert stack["jobs"].rows == []

    job["status"] = "done"
    ended = client.get(f"/p/{share}/data/revenue", headers=auth)
    assert ended.status_code == 403 and ended.json()["error"] == "invalid_data_token"


def test_r1_a_render_cannot_read_data_once_the_callers_access_is_revoked(client, stack, render_jobs, monkeypatch):
    share = stack["artifact"]["share_id"]
    stack["live"].refresh_shared(stack["artifact"], actor_user_id=READER)
    _job, page = _render_page(client, stack, render_jobs)
    auth = _token(page)

    monkeypatch.setattr("app.artifacts.reader_auth.reader_level", lambda user, artifact: None)

    response = client.get(f"/p/{share}/data/revenue", headers=auth)
    assert response.status_code in (403, 404)
    assert "rows" not in response.json()


def test_r1_an_agent_render_carries_the_agents_authority_not_the_persons(client, stack, render_jobs, monkeypatch):
    share = stack["artifact"]["share_id"]
    artifact_id = stack["artifact"]["id"]
    stack["live"].refresh_shared(stack["artifact"], actor_user_id=READER)
    live = {"artifact": frozenset({artifact_id})}
    monkeypatch.setattr("app.render.principal._current_intersection", lambda original: live)

    _job, page = _render_page(client, stack, render_jobs, principal=_agent(artifact_id))
    auth = _token(page)

    assert client.get(f"/p/{share}/data/revenue", headers=auth).json()["rows"] == [[1]]
    live["artifact"] = frozenset()
    narrowed = client.get(f"/p/{share}/data/revenue", headers=auth)
    assert narrowed.status_code in (403, 404)
    assert "rows" not in narrowed.json()


def test_r1_an_agent_render_never_reads_viewer_mode_rows_as_its_person(client, stack, render_jobs, monkeypatch):
    share = stack["artifact"]["share_id"]
    artifact_id = stack["artifact"]["id"]
    _viewer_with_approved_v1(stack, monkeypatch)
    monkeypatch.setattr(
        "app.render.principal._current_intersection", lambda original: {"artifact": frozenset({artifact_id})}
    )

    _job, page = _render_page(client, stack, render_jobs, principal=_agent(artifact_id))
    auth = _token(page)

    refreshed = client.post(f"/p/{share}/data/refresh", headers=auth)
    assert refreshed.status_code == 403
    assert refreshed.json()["error"] == "principal_not_supported"
    assert stack["runner"].calls == []


def test_r1_a_stack_surface_caller_renders_with_the_stack_surface(client, stack, render_jobs, monkeypatch):
    share = stack["artifact"]["share_id"]
    _viewer_with_approved_v1(stack, monkeypatch)
    seen: list = []
    real_run = stack["runner"].run

    def run(sql, *, user, **kwargs):
        seen.append(user.get("credential_surface"))
        return real_run(sql, user=user, **kwargs)

    monkeypatch.setattr(stack["runner"], "run", run)

    _job, page = _render_page(client, stack, render_jobs, surface="stack")
    assert client.post(f"/p/{share}/data/refresh", headers=_token(page)).status_code == 200

    assert seen == ["stack"]


def test_a_render_of_an_artifact_without_live_data_gets_no_data_token(client, stack, render_jobs):
    stack["repo"].set_data_settings(stack["artifact"]["id"], data_mode="none", data_identity_user_id=None)

    _job, page = _render_page(client, stack, render_jobs)

    assert "data-token=" not in page.text
    assert "connect-src 'none'" in page.headers["content-security-policy"]


class _Pats:
    def __init__(self) -> None:
        self.revoked = False

    def get_by_id(self, token_id: str):
        return {
            "id": token_id,
            "user_id": READER,
            "revoked_at": "2026-12-01T00:00:00+00:00" if self.revoked else None,
            "expires_at": None,
            "scopes": None,
            "surface": "all",
        }


def test_item1_revoking_the_pat_that_asked_for_the_render_ends_its_data(client, stack, render_jobs, monkeypatch):
    share = stack["artifact"]["share_id"]
    stack["live"].refresh_shared(stack["artifact"], actor_user_id=READER)
    pats = _Pats()
    monkeypatch.setattr("src.repositories.access_token_repo", lambda: pats)
    _job, page = _render_page(client, stack, render_jobs, origin={"k": "pat", "jti": "tok-render"})
    auth = _token(page)
    assert client.get(f"/p/{share}/data/revenue", headers=auth).status_code == 200

    pats.revoked = True

    revoked = client.get(f"/p/{share}/data/revenue", headers=auth)
    assert revoked.status_code in (403, 404)
    assert "rows" not in revoked.json()


def test_item1_a_storage_api_token_render_cannot_be_followed_and_gets_no_data_token(client, stack, render_jobs):
    stack["live"].refresh_shared(stack["artifact"], actor_user_id=READER)

    _job, page = _render_page(client, stack, render_jobs, origin={})

    assert "data-token=" not in page.text


def test_item2_a_render_asked_from_a_conversation_keeps_the_conversation_audience(
    client, stack, render_jobs, monkeypatch
):
    share = stack["artifact"]["share_id"]
    stack["live"].refresh_shared(stack["artifact"], actor_user_id=READER)
    monkeypatch.setattr("src.artifacts.audience.session_readers", lambda session_id: frozenset())

    _job, page = _render_page(client, stack, render_jobs, extra={"reader_session_id": "chat-session-1"})

    response = client.get(f"/p/{share}/data/revenue", headers=_token(page))
    assert response.status_code in (403, 409)
    assert "rows" not in response.json()


def test_item3_a_render_of_an_older_version_does_not_read_newer_queries(client, stack, render_jobs, monkeypatch):
    share = stack["artifact"]["share_id"]
    _publish(stack, NEW_QUERIES)
    stack["live"].refresh_shared(stack["repo"].get(stack["artifact"]["id"]), actor_user_id=READER)

    _job, page = _render_page(client, stack, render_jobs, version=1)

    response = client.get(f"/p/{share}/data/revenue", headers=_token(page))
    assert response.status_code == 409
    assert response.json()["error"] == "version_not_current"


def test_item4_a_render_may_run_a_shared_filtered_read_but_not_a_refresh(client, stack, render_jobs):
    share = stack["artifact"]["share_id"]
    stack["live"].refresh_shared(stack["artifact"], actor_user_id=READER)
    _job, page = _render_page(client, stack, render_jobs)
    auth = _token(page)

    from app.api import artifacts_reader
    from src.artifacts.errors import ArtifactError

    class _Runs:
        def admit(self, *args, **kwargs):
            raise ArtifactError("filter_reached", 422, "the filtered read was admitted to the run step")

    client.app.dependency_overrides[artifacts_reader.filtered_runs_dependency] = lambda: _Runs()
    try:
        filtered = client.post(f"/p/{share}/data/revenue/runs", json={"params": {}}, headers=auth)
    finally:
        client.app.dependency_overrides.pop(artifacts_reader.filtered_runs_dependency, None)
    refresh = client.post(f"/p/{share}/data/refresh", headers=auth)

    assert filtered.json()["error"] == "filter_reached"
    assert refresh.status_code == 403


class _ChatSessions:
    def __init__(self) -> None:
        self.sessions: dict[str, SimpleNamespace] = {}

    def get_session(self, chat_id: str):
        return self.sessions.get(chat_id)


def _chat_origin(session_id: str = "chat-render-1") -> dict:
    now = int(time.time())
    return {"k": "chat", "sid": session_id, "iat": now - 5, "exp": now + 3600}


@pytest.fixture
def chat_sessions(monkeypatch):
    sessions = _ChatSessions()
    sessions.sessions["chat-render-1"] = SimpleNamespace(archived=False, user_email="R@example.com")
    monkeypatch.setattr("src.repositories.chat_session_repo", lambda: sessions)
    return sessions


@pytest.mark.parametrize("end", ["archived", "deleted", "token_expired"])
def test_item1_a_chat_session_render_reads_while_the_session_lives_and_stops_when_it_ends(
    client, stack, render_jobs, chat_sessions, end
):
    share = stack["artifact"]["share_id"]
    stack["live"].refresh_shared(stack["artifact"], actor_user_id=READER)
    job, page = _render_page(client, stack, render_jobs, origin=_chat_origin())
    auth = _token(page)
    assert client.get(f"/p/{share}/data/revenue", headers=auth).json()["rows"] == [[1]]

    if end == "archived":
        chat_sessions.sessions["chat-render-1"].archived = True
    elif end == "deleted":
        chat_sessions.sessions.clear()
    else:
        job["config"]["origin"]["exp"] = int(time.time()) - 1

    ended = client.get(f"/p/{share}/data/revenue", headers=auth)
    assert ended.status_code in (403, 404)
    assert "rows" not in ended.json()


def test_item1_an_agent_render_from_a_chat_stops_when_the_chat_ends(
    client, stack, render_jobs, chat_sessions, monkeypatch
):
    share = stack["artifact"]["share_id"]
    artifact_id = stack["artifact"]["id"]
    stack["live"].refresh_shared(stack["artifact"], actor_user_id=READER)
    monkeypatch.setattr(
        "app.render.principal._current_intersection", lambda original: {"artifact": frozenset({artifact_id})}
    )
    _job, page = _render_page(client, stack, render_jobs, principal=_agent(artifact_id), origin=_chat_origin())
    auth = _token(page)
    assert client.get(f"/p/{share}/data/revenue", headers=auth).json()["rows"] == [[1]]

    chat_sessions.sessions["chat-render-1"].archived = True

    ended = client.get(f"/p/{share}/data/revenue", headers=auth)
    assert ended.status_code in (403, 404)
    assert "rows" not in ended.json()


def test_item1_an_mcp_connector_render_reads_while_its_oauth_token_lives(client, stack, render_jobs, monkeypatch):
    from app.auth.pat_resolver import OAUTH_TOKEN_HASH_CLAIM

    share = stack["artifact"]["share_id"]
    stack["live"].refresh_shared(stack["artifact"], actor_user_id=READER)
    live = {"token": True}
    digest = "a" * 64
    monkeypatch.setattr(
        "app.auth.mcp_oauth.access_token_hash_is_live",
        lambda token_hash, check_expiry=True: live["token"] and token_hash == digest,
    )
    _job, page = _render_page(client, stack, render_jobs, origin={"k": "mcp", OAUTH_TOKEN_HASH_CLAIM: digest})
    auth = _token(page)
    assert client.get(f"/p/{share}/data/revenue", headers=auth).json()["rows"] == [[1]]

    live["token"] = False

    revoked = client.get(f"/p/{share}/data/revenue", headers=auth)
    assert revoked.status_code in (403, 404)
    assert "rows" not in revoked.json()
