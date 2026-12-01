from __future__ import annotations

import re
import uuid

import pytest

from app.auth.session_principal import AgentPrincipal
from tests.db_pg import test_artifacts_data_reader_pg as data_reader
from tests.db_pg.test_artifacts_data_reader_pg import HOST, READER, _viewer_with_approved_v1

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


def _render_page(client, stack, render_jobs, *, principal=None, surface: str = "all"):
    from app.render import grants
    from app.render import principal as render_principal

    artifact = stack["repo"].get(stack["artifact"]["id"])
    job = {
        "id": uuid.uuid4().hex,
        "user_id": READER,
        "status": "running",
        "artifact_id": artifact["id"],
        "version_number": int(artifact["head_version"]),
        "version_sha256": None,
        "principal": render_principal.snapshot(principal) if principal is not None else None,
        "config": {"surface": surface},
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
