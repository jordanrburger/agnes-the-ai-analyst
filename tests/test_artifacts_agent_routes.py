"""Ask Agnes in Artifacts, phase 1, Task 2 — the two main-origin read routes
that expose an artifact's content and one live-data query to the caller
(``GET .../content``, ``GET .../data/{name}``). Both are thin adapters over
``src/artifacts/agent_access.py`` (Task 1); these tests pin the routing and
gating wiring, not the module's own gate logic (covered elsewhere).

Uses the same DuckDB-side, service-faked harness as ``tests/test_artifacts_
api.py`` — see its module docstring for why. A non-owner reader here is a
caller of an ``instance``/``everyone`` artifact (the fake ``_require_read``
override only distinguishes owner vs. instance-everyone-read, never a group
grant), which is exactly the "read but not manage" level these tests need.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.test_artifacts_api import (  # noqa: F401 -- reused fixtures
    auth_headers,
    client,
    created_pub,
    fake_comments_repo,
    fake_config,
    fake_repo,
    fake_service,
    other_user_headers,
)


@pytest.fixture(autouse=True)
def _real_agent_gate(monkeypatch, fake_repo):  # noqa: F811
    """The two routes use ``require_agent_read_level`` — run it FOR REAL
    (so ``agent_read_level``'s public-link rule is what is under test) over
    the fake repo, with ``effective_level`` reduced to the same
    owner / instance-everyone rule ``_fake_require_level`` applies (the
    grant tables are out of reach on DuckDB)."""
    from app.artifacts.access import PRINCIPAL_TYPES
    from app.artifacts.access import human_id as _hid

    def _fake_effective_level(user, pub):
        if isinstance(user, PRINCIPAL_TYPES):
            return None
        if pub["owner_user_id"] == _hid(user):
            return "owner"
        if pub["visibility"] == "instance" and pub["instance_audience"] == "everyone":
            return "read"
        return None

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: fake_repo)
    monkeypatch.setattr("app.artifacts.access.effective_level", _fake_effective_level)


@pytest.fixture
def public_pub(client: TestClient, auth_headers) -> dict:  # noqa: F811
    """An artifact any signed-in caller may read (``instance``/``everyone``),
    so a non-owner reaches ``level="read"`` — never ``manage`` — through the
    fake gate."""
    r = client.post(
        "/api/artifacts",
        json={
            "markdown": "# Public\n\nsome body text",
            "visibility": "instance",
            "instance_audience": "everyone",
        },
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    return r.json()


class _FakeLive:
    """Stand-in for ``LiveDataService`` — records the ``viewer`` it was
    called with, so the route's forwarding can be asserted without a real
    ``LiveDataService`` (which would need a Postgres-backed repo)."""

    def __init__(self, snapshot: dict | None) -> None:
        self._snapshot = snapshot
        self.calls: list[dict] = []
        self.session_checks: list[str | None] = []

    def verification_detail(self, artifact, name, user, result_id):
        return None

    def snapshot(self, artifact: dict, name: str, *, viewer: dict | None = None) -> dict | None:
        self.calls.append({"name": name, "viewer_id": (viewer or {}).get("id")})
        return self._snapshot

    def manifest(self, artifact: dict):
        return _EmptyManifest()

    def require_person_session(self, artifact: dict, viewer, http_request) -> None:
        self.session_checks.append(viewer.get("id"))


class _EmptyManifest:
    def get(self, name: str):
        return None


def test_content_returns_the_agent_version_for_a_reader(client: TestClient, other_user_headers, public_pub):  # noqa: F811
    r = client.get(f"/api/artifacts/{public_pub['id']}/content", headers=other_user_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == public_pub["head_version"] == 1
    assert body["representation"] == "author_markdown"
    assert "some body text" in body["content"]


def test_content_of_a_named_version(client: TestClient, auth_headers, other_user_headers, public_pub):  # noqa: F811
    r = client.post(
        f"/api/artifacts/{public_pub['id']}/versions",
        json={"markdown": "# Public v2\n\nnewer text", "base_version": 1},
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    assert r.json()["number"] == 2

    r2 = client.get(f"/api/artifacts/{public_pub['id']}/content", params={"version": 1}, headers=other_user_headers)
    assert r2.status_code == 200, r2.text
    assert r2.json()["version"] == 1
    assert "some body text" in r2.json()["content"]


def test_content_is_raw_and_carries_next_offset(client: TestClient, other_user_headers, public_pub):  # noqa: F811
    """REST callers are programs: the content is NOT fenced, and the page
    says where the next one starts (``null`` on the last page) so nobody
    computes it from ``len(content)``."""
    r = client.get(f"/api/artifacts/{public_pub['id']}/content", params={"limit": 4}, headers=other_user_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert "UNTRUSTED_ARTIFACT_CONTENT" not in body["content"]
    assert "untrusted" not in body and "notice" not in body
    assert body["truncated"] is True
    assert body["next_offset"] == 4
    assert len(body["content"]) == 4

    r2 = client.get(
        f"/api/artifacts/{public_pub['id']}/content",
        params={"offset": body["next_offset"]},
        headers=other_user_headers,
    )
    assert r2.status_code == 200, r2.text
    tail = r2.json()
    assert tail["truncated"] is False
    assert tail["next_offset"] is None
    assert tail["offset"] == 4
    assert len(body["content"] + tail["content"]) == tail["total_chars"]


def test_content_is_404_for_a_non_reader(client: TestClient, other_user_headers, created_pub):  # noqa: F811
    """``created_pub`` (from ``test_artifacts_api``) is owner-only visible —
    same non-leak 404 as ``GET /{id}``."""
    r = client.get(f"/api/artifacts/{created_pub['id']}/content", headers=other_user_headers)
    assert r.status_code == 404
    assert r.json()["detail"]["error"] == "artifact_not_found"


def test_source_is_403_for_a_reader(client: TestClient, other_user_headers, public_pub):  # noqa: F811
    r = client.get(
        f"/api/artifacts/{public_pub['id']}/content",
        params={"representation": "source"},
        headers=other_user_headers,
    )
    assert r.status_code == 403
    assert r.json()["detail"]["error"] == "insufficient_level"


@pytest.fixture
def html_pub(client: TestClient, auth_headers) -> dict:  # noqa: F811
    r = client.post(
        "/api/artifacts",
        json={
            "html": "<!doctype html><title>Page</title><h1 class=brand>The page</h1>",
            "markdown_source": "# The companion",
            "visibility": "instance",
            "instance_audience": "everyone",
        },
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    return r.json()


def _space_reader(monkeypatch, on: bool) -> None:
    from app import switches

    real = switches.switch_value
    names = {"artifact_knowledge_spaces", "artifact_space_reader"}
    monkeypatch.setattr(switches, "switch_value", lambda name: on if name in names else real(name))


def test_html_gives_an_editor_the_page_while_source_gives_the_companion(
    client: TestClient,  # noqa: F811
    monkeypatch,
    auth_headers,  # noqa: F811
    html_pub,
):
    _space_reader(monkeypatch, True)
    url = f"/api/artifacts/{html_pub['id']}/content"
    source = client.get(url, params={"representation": "source"}, headers=auth_headers).json()
    assert (source["representation"], source["content"]) == ("source_markdown", "# The companion")
    assert source["html_available"] is True
    page = client.get(url, params={"representation": "html"}, headers=auth_headers).json()
    assert (page["representation"], page["content"]) == (
        "source_html",
        "<!doctype html><title>Page</title><h1 class=brand>The page</h1>",
    )
    assert "html_available" not in page


def test_html_is_refused_below_editor_and_while_the_reader_is_off(
    client: TestClient,  # noqa: F811
    monkeypatch,
    auth_headers,  # noqa: F811
    other_user_headers,  # noqa: F811
    html_pub,
):
    url = f"/api/artifacts/{html_pub['id']}/content"
    _space_reader(monkeypatch, True)
    r = client.get(url, params={"representation": "html"}, headers=other_user_headers)
    assert (r.status_code, r.json()["detail"]["error"]) == (403, "insufficient_level")
    agent = client.get(url, headers=other_user_headers).json()
    assert "html_available" not in agent
    _space_reader(monkeypatch, False)
    assert client.get(url, params={"representation": "html"}, headers=auth_headers).status_code == 404
    assert "html_available" not in client.get(url, params={"representation": "source"}, headers=auth_headers).json()


def test_html_refuses_a_version_published_as_markdown(
    client: TestClient,  # noqa: F811
    monkeypatch,
    auth_headers,  # noqa: F811
    public_pub,
):
    _space_reader(monkeypatch, True)
    r = client.get(
        f"/api/artifacts/{public_pub['id']}/content", params={"representation": "html"}, headers=auth_headers
    )
    assert (r.status_code, r.json()["detail"]["error"]) == (409, "not_an_html_version")


def test_data_query_as_caller_viewer_mode(
    client: TestClient,  # noqa: F811
    monkeypatch,
    fake_repo,  # noqa: F811
    other_user_headers,  # noqa: F811
    public_pub,
):
    fake_repo._pubs[public_pub["id"]]["data_mode"] = "viewer"
    fake_live = _FakeLive({"columns": ["a"], "rows": [[1]], "row_count": 1, "truncated": False, "refreshed_at": None})
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *a, **k: None)
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: fake_live)

    r = client.get(f"/api/artifacts/{public_pub['id']}/data/some_query", headers=other_user_headers)

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "some_query"
    assert body["mode"] == "viewer"
    assert body["row_count"] == 1
    assert fake_live.calls == [{"name": "some_query", "viewer_id": "viewer1"}]
    assert fake_live.session_checks == ["viewer1"]


def test_data_query_stored_only_read_never_runs_the_query(
    client: TestClient,  # noqa: F811
    monkeypatch,
    fake_repo,  # noqa: F811
    other_user_headers,  # noqa: F811
    public_pub,
):
    fake_repo._pubs[public_pub["id"]]["data_mode"] = "viewer"
    fake_live = _FakeLive(None)
    holds: list[dict] = []
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *a, **k: holds.append(k))
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: fake_live)

    r = client.get(
        f"/api/artifacts/{public_pub['id']}/data/some_query", params={"compute": "false"}, headers=other_user_headers
    )

    assert r.status_code == 404, r.text
    assert r.json()["detail"]["error"] == "no_snapshot"
    assert fake_live.calls == [{"name": "some_query", "viewer_id": "viewer1"}]
    assert holds == [{"schedule": False}]


def test_data_query_refuses_held_version(
    client: TestClient,  # noqa: F811
    monkeypatch,
    fake_repo,  # noqa: F811
    other_user_headers,  # noqa: F811
    public_pub,
):
    fake_repo._pubs[public_pub["id"]]["data_mode"] = "viewer"
    # ``read_query`` builds the live-data service unconditionally, before the
    # mode branch even runs (``shared`` needs it too) — a real
    # ``LiveDataService`` needs a Postgres-backed repo, so this is faked the
    # same as in the success test even though this test never reaches it.
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: _FakeLive(None))
    monkeypatch.setattr(
        "src.artifacts.code_review.viewer_hold",
        lambda *a, **k: {"state": "pending", "error": "code_review_pending", "message": "held pending review"},
    )

    r = client.get(f"/api/artifacts/{public_pub['id']}/data/some_query", headers=other_user_headers)

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "code_review_pending"


def test_new_routes_have_audit_posture():
    from src.audit_posture import READ_POSTURE

    assert READ_POSTURE["GET /api/artifacts/{artifact_id}/content"] == "artifact.read"
    assert READ_POSTURE["GET /api/artifacts/{artifact_id}/data/{name}"] == "artifact.read"


# ---------------------------------------------------------------------------
# public-link readers: the reader host lets any signed-in person read a
# ``public`` artifact, so the agent read surfaces must too — never wider.
# ---------------------------------------------------------------------------
@pytest.fixture
def link_pub(client: TestClient, auth_headers, fake_repo) -> dict:  # noqa: F811
    r = client.post("/api/artifacts", json={"markdown": "# Link\n\nlink body"}, headers=auth_headers)
    assert r.status_code == 201, r.text
    pub = r.json()
    fake_repo._pubs[pub["id"]]["visibility"] = "public"
    # The fake repo mints share_id == id; a real one never does, and this
    # rule is exactly about telling the two apart.
    fake_repo._pubs[pub["id"]]["share_id"] = f"shr_{pub['id']}"
    return {**pub, "share_id": f"shr_{pub['id']}"}


def test_public_link_reader_reads_content(client: TestClient, other_user_headers, link_pub):  # noqa: F811
    r = client.get(f"/api/artifacts/{link_pub['share_id']}/content", headers=other_user_headers)
    assert r.status_code == 200, r.text
    assert "link body" in r.json()["content"]


def test_public_link_by_internal_id_is_404_without_a_grant(client: TestClient, other_user_headers, link_pub):  # noqa: F811
    """The internal id survives a link rotation, so it opens nothing a grant
    does not — only the current share id opens a public link."""
    for path in ("content", "data/q"):
        r = client.get(f"/api/artifacts/{link_pub['id']}/{path}", headers=other_user_headers)
        assert r.status_code == 404, path


def test_rotated_share_id_stops_opening_the_artifact(
    client: TestClient,  # noqa: F811
    auth_headers,  # noqa: F811
    other_user_headers,  # noqa: F811
    link_pub,
):
    old = link_pub["share_id"]
    r = client.post(f"/api/artifacts/{link_pub['id']}/rotate-link", headers=auth_headers)
    assert r.status_code == 200, r.text
    new = r.json()["share_id"]
    assert new != old
    assert client.get(f"/api/artifacts/{old}/content", headers=other_user_headers).status_code == 404
    assert client.get(f"/api/artifacts/{new}/content", headers=other_user_headers).status_code == 200


def test_granted_reader_still_reads_by_internal_id(client: TestClient, other_user_headers, public_pub):  # noqa: F811
    r = client.get(f"/api/artifacts/{public_pub['id']}/content", headers=other_user_headers)
    assert r.status_code == 200, r.text


def test_public_link_reader_reaches_data(
    client: TestClient,  # noqa: F811
    monkeypatch,
    fake_repo,  # noqa: F811
    other_user_headers,  # noqa: F811
    link_pub,
):
    fake_repo._pubs[link_pub["id"]]["data_mode"] = "viewer"
    fake_live = _FakeLive({"columns": ["a"], "rows": [[1]], "row_count": 1, "truncated": False, "refreshed_at": None})
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *a, **k: None)
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: fake_live)

    r = client.get(f"/api/artifacts/{link_pub['share_id']}/data/q", headers=other_user_headers)
    assert r.status_code == 200, r.text


def test_public_link_is_404_when_external_access_is_denied(
    client: TestClient,  # noqa: F811
    fake_config,  # noqa: F811
    other_user_headers,  # noqa: F811
    link_pub,
):
    fake_config["external_access"] = "deny"
    r = client.get(f"/api/artifacts/{link_pub['share_id']}/content", headers=other_user_headers)
    assert r.status_code == 404
    assert r.json()["detail"]["error"] == "artifact_not_found"


def test_password_protected_public_link_is_404(
    client: TestClient,  # noqa: F811
    fake_repo,  # noqa: F811
    other_user_headers,  # noqa: F811
    link_pub,
):
    fake_repo._pubs[link_pub["id"]]["password_hash"] = "hashed"
    for path in ("content", "data/q"):
        r = client.get(f"/api/artifacts/{link_pub['share_id']}/{path}", headers=other_user_headers)
        assert r.status_code == 404, path


def test_agent_principal_gets_no_public_link_widening(client: TestClient, link_pub):  # noqa: F811
    from app.auth.dependencies import get_current_user
    from app.auth.session_principal import AgentPrincipal

    principal = AgentPrincipal(
        session_id="s", agent_id="a", owner_user_id="owner1", owner_email="o@test.com", intersection={}
    )
    app = client.app
    app.dependency_overrides[get_current_user] = lambda: principal
    try:
        r = client.get(f"/api/artifacts/{link_pub['share_id']}/content")
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert r.status_code == 404


def test_existing_routes_keep_their_rule_for_a_public_link_reader(
    client: TestClient,  # noqa: F811
    other_user_headers,  # noqa: F811
    link_pub,
):
    """Only the agent read surfaces widen — ``GET /{id}`` stays as it was."""
    r = client.get(f"/api/artifacts/{link_pub['id']}", headers=other_user_headers)
    assert r.status_code == 404


@pytest.mark.parametrize("covers", [True, False])
def test_public_link_reader_gets_shared_data_exactly_as_the_reader_host_would(
    client: TestClient,  # noqa: F811
    monkeypatch,
    fake_repo,  # noqa: F811
    other_user_headers,  # noqa: F811
    link_pub,
    covers,
):
    """A signed-in person admitted only through the public link gets live
    data exactly when the reader host would mint and honour that person a
    data token (``verify_data_token``: ``reader_level`` + the backing
    account's audience, refused with 403). ``public_snapshot_allowed`` is the
    ANONYMOUS reader's gate and plays no part for a signed-in one — off
    here, and the data still flows while the audience covers the link."""
    row = fake_repo._pubs[link_pub["id"]]
    row["data_mode"] = "shared"
    row["public_snapshot_allowed"] = False
    fake_live = _FakeLive({"columns": ["a"], "rows": [[1]], "row_count": 1, "truncated": False, "refreshed_at": None})
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: fake_live)
    monkeypatch.setattr("src.artifacts.audience.audience_covers", lambda *a, **k: covers)

    r = client.get(f"/api/artifacts/{link_pub['share_id']}/data/q", headers=other_user_headers)

    if covers:
        assert r.status_code == 200, r.text
    else:
        assert r.status_code == 403, r.text
        assert r.json()["detail"]["error"] == "audience_exceeded"
        assert fake_live.calls == []


def test_public_link_reader_data_follows_the_reader_hosts_level(
    client: TestClient,  # noqa: F811
    monkeypatch,
    fake_repo,  # noqa: F811
    other_user_headers,  # noqa: F811
    link_pub,
):
    """The live-data decision for a link-only caller asks the reader host's
    own ``reader_level``; where it says no, no data is served."""
    fake_repo._pubs[link_pub["id"]]["data_mode"] = "shared"
    fake_live = _FakeLive({"columns": ["a"], "rows": [], "row_count": 0, "truncated": False, "refreshed_at": None})
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: fake_live)
    monkeypatch.setattr("src.artifacts.audience.audience_covers", lambda *a, **k: True)
    monkeypatch.setattr("app.artifacts.reader_auth.reader_level", lambda user, artifact: None)

    r = client.get(f"/api/artifacts/{link_pub['share_id']}/data/q", headers=other_user_headers)

    assert r.status_code == 404, r.text
    assert fake_live.calls == []


def _fresh_result(name: str) -> dict:
    return {
        "artifact_id": "a",
        "name": name,
        "mode": "viewer",
        "columns": ["a"],
        "rows": [[1]],
        "row_count": 1,
        "truncated": False,
        "refreshed_at": "2026-12-03T10:00:00+00:00",
        "error": None,
    }


def _recording_read(monkeypatch) -> list[dict]:
    calls: list[dict] = []

    def read_query(artifact, name, **kwargs):
        calls.append({"artifact": artifact["id"], **kwargs})
        return _fresh_result(name)

    monkeypatch.setattr("src.artifacts.agent_access.read_query", read_query)
    return calls


def test_r4_a_rotated_link_and_the_reader_hosts_level_refuse_an_agent_read_before_it_runs(
    client: TestClient,  # noqa: F811
    auth_headers,  # noqa: F811
    other_user_headers,  # noqa: F811
    fake_repo,  # noqa: F811
    link_pub,
    monkeypatch,
):
    from src.artifacts.agent_access import FRESH_WHEN_ENABLED
    from src.artifacts.compute import HttpOrigin

    from app.artifacts import reader_auth

    fake_repo._pubs[link_pub["id"]]["data_mode"] = "viewer"
    calls = _recording_read(monkeypatch)
    old = link_pub["share_id"]
    new = client.post(f"/api/artifacts/{link_pub['id']}/rotate-link", headers=auth_headers).json()["share_id"]
    assert client.get(f"/api/artifacts/{old}/data/q", headers=other_user_headers).status_code == 404
    real_level = reader_auth.reader_level
    closed = {"now": True}
    monkeypatch.setattr(
        reader_auth, "reader_level", lambda user, artifact: None if closed["now"] else real_level(user, artifact)
    )
    assert client.get(f"/api/artifacts/{new}/data/q", headers=other_user_headers).status_code == 404
    assert calls == []
    closed["now"] = False
    r = client.get(f"/api/artifacts/{new}/data/q", headers=other_user_headers)
    assert r.status_code == 200, r.text
    (call,) = calls
    assert call["policy"] == FRESH_WHEN_ENABLED and isinstance(call["origin"], HttpOrigin)
    assert call["cancel"] is not None and not call["cancel"].is_set()


def test_a_fresh_filtered_run_answers_at_once_without_a_handle_and_its_key_cannot_be_polled(
    client: TestClient,  # noqa: F811
    other_user_headers,  # noqa: F811
    fake_repo,  # noqa: F811
    public_pub,
    monkeypatch,
):
    from src.artifacts.filtered_runs import FilteredRuns

    fake_repo._pubs[public_pub["id"]]["data_mode"] = "viewer"
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *a, **k: None)
    audited: list[str] = []
    monkeypatch.setattr("app.api.artifacts.log_safe", lambda **kwargs: audited.append(kwargs["action"]))

    def run_variant(pub, name, **kwargs):
        return {"run_key": "fresh-abc", "status": "ready", "name": name, "mode": "viewer", "rows": [[1]]}

    def never(*args, **kwargs):
        raise AssertionError("a run computed on read is never looked up in the filtered-run store")

    monkeypatch.setattr("src.artifacts.agent_access.run_variant", run_variant)
    monkeypatch.setattr(FilteredRuns, "admit", never)
    monkeypatch.setattr(FilteredRuns, "result", never)
    base = f"/api/artifacts/{public_pub['id']}/data/q/runs"
    r = client.post(base, json={"filters": {"country": ["CZ"]}}, headers=other_user_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["status"], body["run_key"], body["rows"]) == ("ready", "fresh-abc", [[1]])
    assert "result_url" not in body and "expires_at" not in body and body["title"] is not None
    polled = client.get(f"{base}/fresh-abc", headers=other_user_headers)
    assert polled.status_code == 404 and polled.json()["detail"]["error"] == "run_not_found"
    assert audited == []


def test_a_caller_who_disconnects_behind_the_apps_middleware_frees_its_admission(shared_app, monkeypatch):
    import socket
    import threading

    import uvicorn

    from app.api import artifacts
    from app.artifacts import access as pub_access
    from app.auth.dependencies import get_current_user
    from src.artifacts import compute
    from tests._wait import wait_until

    user = {"id": "viewer1", "email": "viewer@test.com"}
    pub = {"id": "art-gone", "share_id": "art-gone", "data_mode": "viewer", "head_version": 1, "title": "t"}
    seen: dict = {}

    def read_query(artifact, name, **kwargs):
        admission = compute.admit("viewer1")
        try:
            seen["cancel"] = kwargs["cancel"]
            kwargs["cancel"].wait(10)
            return _fresh_result(name)
        finally:
            compute.release(admission)

    monkeypatch.setattr("src.artifacts.agent_access.read_query", read_query)
    monkeypatch.setattr(artifacts, "_require_reader_data_parity", lambda user, pub: None)
    shared_app.dependency_overrides[get_current_user] = lambda: user
    shared_app.dependency_overrides[pub_access.require_artifacts_enabled] = lambda: None
    shared_app.dependency_overrides[artifacts._require_agent_read] = lambda: (user, pub, "read")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(shared_app, host="127.0.0.1", port=port, lifespan="off", log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        wait_until(lambda: server.started, timeout=10)
        conn = socket.create_connection(("127.0.0.1", port))
        conn.sendall(b"GET /api/artifacts/art-gone/data/q HTTP/1.1\r\nHost: localhost\r\n\r\n")
        wait_until(lambda: compute.admitted() == 1, timeout=10)
        conn.close()
        wait_until(lambda: compute.admitted() == 0, timeout=2.5)
        assert seen["cancel"].is_set()
    finally:
        server.should_exit = True
        thread.join(10)


def _hanging_request():
    import asyncio
    from types import SimpleNamespace

    async def receive() -> dict:
        await asyncio.Event().wait()
        return {}

    return SimpleNamespace(state=SimpleNamespace(token_payload={}, chat_session_id=None), receive=receive)


def test_both_agent_data_handlers_hand_back_a_response_built_off_the_event_loop(monkeypatch):
    import asyncio

    from starlette.responses import Response

    from app.api import artifacts
    from app.api.artifacts_models import ArtifactFilteredRunRequest

    user = {"id": "viewer1", "email": "viewer@test.com"}
    pub = {"id": "a1", "share_id": "a1", "data_mode": "viewer", "head_version": 1, "title": "t"}
    monkeypatch.setattr("src.artifacts.agent_access.read_query", lambda artifact, name, **kwargs: _fresh_result(name))
    monkeypatch.setattr(
        "src.artifacts.agent_access.run_variant",
        lambda artifact, name, **kwargs: {"run_key": "fresh-k", "status": "ready", "name": name, "rows": [[1]]},
    )
    monkeypatch.setattr(artifacts, "_require_reader_data_parity", lambda user, pub: None)
    monkeypatch.setattr(artifacts, "_hold_filtered_viewer_data", lambda pub: None)
    read = asyncio.run(artifacts.get_data_query("q", _hanging_request(), compute=True, ctx=(user, pub, "read")))
    run = asyncio.run(
        artifacts.create_filtered_run(
            "a1", "q", ArtifactFilteredRunRequest(params={"a": 1}), _hanging_request(), Response(), (user, pub, "read")
        )
    )
    assert isinstance(read, Response) and isinstance(run, Response)
    assert (read.status_code, run.status_code) == (200, 200)


def test_with_the_switch_off_the_agent_data_read_answers_the_bytes_fastapi_would(
    client: TestClient,  # noqa: F811
    monkeypatch,
    fake_repo,  # noqa: F811
    other_user_headers,  # noqa: F811
    public_pub,
):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient as Plain

    from app.api.artifacts_models import ArtifactQueryResult
    from src.artifacts import agent_access

    fake_repo._pubs[public_pub["id"]]["data_mode"] = "viewer"
    fake_live = _FakeLive({"columns": ["a"], "rows": [[1]], "row_count": 1, "truncated": False, "refreshed_at": None})
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *a, **k: None)
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: fake_live)
    answered: list[dict] = []
    real = agent_access.read_query

    def kept(*args, **kwargs):
        answered.append(real(*args, **kwargs))
        return answered[-1]

    monkeypatch.setattr("src.artifacts.agent_access.read_query", kept)
    served = client.get(f"/api/artifacts/{public_pub['id']}/data/q", headers=other_user_headers)
    assert served.status_code == 200, served.text
    from app.serialization import AgnesJSONResponse

    reference = FastAPI(default_response_class=AgnesJSONResponse)
    reference.get("/r", response_model=ArtifactQueryResult, response_model_exclude_unset=True)(lambda: answered[0])
    expected = Plain(reference).get("/r")
    assert served.content == expected.content


def test_an_answer_never_waits_for_a_watcher_whose_receive_swallows_its_cancellation():
    import asyncio
    import threading

    from app.api import artifacts

    entered = threading.Event()
    cancel = threading.Event()

    async def scenario() -> tuple[bool, object]:
        sent = asyncio.Event()

        async def receive() -> dict:
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                pass
            await sent.wait()
            return {"type": "http.disconnect"}

        request = type("Request", (), {"receive": staticmethod(receive)})()
        answer = asyncio.create_task(
            artifacts._until_disconnected(request, cancel, lambda: entered.wait(10) and "answered")
        )
        await asyncio.wait({answer}, timeout=5)
        prompt = answer.done()
        sent.set()
        await asyncio.wait({answer}, timeout=5)
        return prompt, answer.result() if answer.done() else None

    assert asyncio.run(scenario()) == (True, "answered")
    assert not cancel.is_set()
