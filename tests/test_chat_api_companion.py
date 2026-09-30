"""``POST /api/chat/sessions`` with ``profile=artifact-companion`` — what the
route refuses before a session exists (B4: web surface only; B8: no client
``agent_id``, no ``agent_slug``), how it maps the validator's refusals, and
the typed 501 the frozen DuckDB app-state backend answers (A3).

The 201 path needs the Postgres backend (the binding column is PG-only) and
lives in ``tests/db_pg/test_chat_companion_api_pg.py``.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from tests.test_artifacts_companion_context import PIN_ID, _agent, _AgentsRepo, _ArtifactsRepo, _pub

ANALYST = {"id": "analyst1", "email": "analyst@test.com", "is_admin": False}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def api(seeded_app, monkeypatch):
    """The session route over a doubled manager, exactly as
    ``tests/test_artifacts_discuss_context.py::test_session_create_accepts_
    artifact_discuss`` builds it — plus the companion's collaborators."""
    from app.api.chat import require_chat_access
    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.persistence import ChatRepository
    from app.chat.workdir import WorkdirManager
    from src.db import get_system_db

    app_obj = seeded_app["client"].app
    app_obj.dependency_overrides[require_chat_access] = lambda: ANALYST

    provider = MagicMock()
    provider.spawn = AsyncMock()
    workdir_mgr = MagicMock(spec=WorkdirManager)
    workdir_mgr.ensure_user_workdir = MagicMock()
    workdir_mgr.prepare_session_dir = MagicMock(return_value="/tmp/fake")
    repo = ChatRepository(get_system_db())
    app_obj.state.chat_manager = ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=3, provider="docker"),
    )
    app_obj.state.chat_repo = repo

    state = {
        "artifacts": _ArtifactsRepo(_pub()),
        "agents": _AgentsRepo([_agent()]),
        "switch": True,
        "level": "read",
        "audits": [],
    }
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: state["artifacts"])
    monkeypatch.setattr("src.repositories.agents_repo", lambda: state["agents"])
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: state["level"])
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: state["switch"])
    monkeypatch.setattr("src.initial_workspace.resolve_agent_prompt", lambda row: None)
    import app.api.chat as chat_mod

    monkeypatch.setattr(chat_mod, "log_safe", lambda **kw: state["audits"].append(kw))
    try:
        yield {"client": seeded_app["client"], "token": seeded_app["analyst_token"], "state": state, "repo": repo}
    finally:
        app_obj.dependency_overrides.pop(require_chat_access, None)


def _post(api, body: dict):
    return api["client"].post("/api/chat/sessions", json=body, headers=_auth(api["token"]))


def _companion_body(**extra):
    body = {
        "surface": "web",
        "profile": "artifact-companion",
        "profile_context": {"artifact_id": "shr_cur", "version": "latest"},
    }
    body.update(extra)
    return body


def _sessions_of(api, email: str) -> list:
    return api["repo"].list_sessions(email, include_profiled=True)


def test_agent_slug_with_the_companion_is_400(api):
    resp = _post(api, _companion_body(agent_slug="my-agent"))
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"]["kind"] == "companion_agent_slug_unsupported"
    assert _sessions_of(api, ANALYST["email"]) == []


@pytest.mark.parametrize("surface", ["slack_dm", "slack_thread", "api", "telegram"])
def test_a_non_web_surface_is_400(api, surface):
    resp = _post(api, _companion_body(surface=surface))
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"]["kind"] == "companion_surface_unsupported"
    assert _sessions_of(api, ANALYST["email"]) == []


def test_a_companion_without_a_context_is_400(api):
    resp = _post(api, {"surface": "web", "profile": "artifact-companion"})
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"]["kind"] == "profile_context_required"


@pytest.mark.parametrize(
    "context",
    [
        {"artifact_id": "shr_cur", "version": "latest", "agent_id": PIN_ID},
        {"artifact_id": "shr_cur", "version": "latest", "agent_id": None},
        {"artifact_id": "shr_cur"},
        {"artifact_id": "shr_cur", "version": 0},
        {"artifact_id": "shr_cur", "version": "3"},
    ],
)
def test_a_client_sent_agent_id_or_malformed_context_is_400(api, context):
    resp = _post(api, _companion_body(profile_context=context))
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"]["kind"] == "profile_context_invalid"
    assert _sessions_of(api, ANALYST["email"]) == []


def test_an_unreadable_artifact_is_404(api):
    api["state"]["level"] = None
    resp = _post(api, _companion_body())
    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"] == {"error": "artifact_not_found"}


def test_the_switch_off_is_409_for_a_reader(api):
    api["state"]["switch"] = False
    resp = _post(api, _companion_body())
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == {"error": "artifact_chat_disabled"}


def test_chat_enabled_false_is_409_for_a_reader(api):
    api["state"]["artifacts"] = _ArtifactsRepo(_pub(chat_enabled=False))
    resp = _post(api, _companion_body())
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == {"error": "artifact_chat_disabled"}


def test_an_unreadable_artifact_with_chat_off_is_still_404(api):
    """404 before 409 — the reader learns nothing about the settings of an
    artifact they cannot see."""
    api["state"]["level"] = None
    api["state"]["switch"] = False
    assert _post(api, _companion_body()).status_code == 404


def test_the_duckdb_backend_answers_a_typed_501_and_stores_nothing(api):
    """A3: everything validated, then the persistence facade refuses the
    binding with ``RequiresPostgresBackend`` → the app-wide 501, never a
    500 and never a plain-chat row wearing the companion's name."""
    resp = _post(api, _companion_body())
    assert resp.status_code == 501, resp.text
    body = resp.json()
    assert body["error"] == "requires_postgres_backend"
    assert "companion" in body["feature"]
    assert _sessions_of(api, ANALYST["email"]) == []
    assert not [a for a in api["state"]["audits"] if a["action"] == "chat.session.create"]


def test_a_reopened_companion_subject_shows_its_pinned_version_not_head(monkeypatch):
    """The listing's "Discussing" line for a companion comes from the version
    the session is BOUND to, and two companions on one artifact pinned to
    different versions resolve separately — a later publication never moves
    an existing conversation's subject to the new head."""
    from types import SimpleNamespace

    from app.api import chat as chat_mod
    from app.chat.profiles import ARTIFACT_COMPANION_SLUG, ARTIFACT_DISCUSS_SLUG

    calls: list[tuple] = []

    def fake_summary(profile, subject, user, *, version=None):
        calls.append((profile, subject, version))
        return {"kind": "artifact", "title": "T", "version": version if version is not None else 9, "url": "/x"}

    monkeypatch.setattr(chat_mod, "profile_subject_summary", fake_summary)

    def companion(version):
        return SimpleNamespace(
            profile=ARTIFACT_COMPANION_SLUG,
            profile_subject_id="art-1",
            profile_context={"artifact_id": "art-1", "version": version, "agent_id": None, "pin_fingerprint": None},
        )

    v2, v3 = companion(2), companion(3)
    discuss = SimpleNamespace(profile=ARTIFACT_DISCUSS_SLUG, profile_subject_id="art-1", profile_context=None)
    subject_map = chat_mod._resolve_session_subjects([v2, v3, discuss], {"id": "u1"})
    subject_of = chat_mod._subject_resolver(subject_map)
    assert subject_of(v2)["version"] == 2
    assert subject_of(v3)["version"] == 3
    assert subject_of(discuss)["version"] == 9  # discuss shows the head
    assert (ARTIFACT_DISCUSS_SLUG, "art-1", None) in calls


def test_open_in_full_chat_on_the_duckdb_backend_is_a_typed_501(api):
    """A companion cannot exist on the frozen DuckDB app-state backend, so
    the route that copies one into a full chat answers the typed 501 there
    — never a 500, never a plain-chat copy of a plain chat."""
    created = api["client"].post("/api/chat/sessions", json={"surface": "web"}, headers=_auth(api["token"]))
    assert created.status_code == 201, created.text
    resp = api["client"].post(
        f"/api/chat/sessions/{created.json()['id']}/open-in-full-chat", headers=_auth(api["token"])
    )
    assert resp.status_code == 501, resp.text
    assert resp.json()["error"] == "requires_postgres_backend"
    assert "companion" in resp.json()["feature"]
    assert len(_sessions_of(api, ANALYST["email"])) == 1
    # An unknown session is the ordinary 404 before the backend is consulted.
    assert (
        api["client"].post("/api/chat/sessions/chat_nope/open-in-full-chat", headers=_auth(api["token"])).status_code
        == 404
    )


def test_kill_can_skip_the_preview_token_revocation_and_reports_local_liveness(api, monkeypatch):
    """`kill(..., revoke_preview_tokens=False)` is the narrow release
    open-in-full-chat uses: leaving a companion is not a session end for
    the reader's data-app previews. `is_live_here` says whether this
    gateway holds the runner at all."""
    import asyncio

    mgr = api["client"].app.state.chat_manager
    created = api["client"].post("/api/chat/sessions", json={"surface": "web"}, headers=_auth(api["token"])).json()
    looked_up: list[str] = []

    class _Users:
        def get_by_email(self, email):
            looked_up.append(email)

    monkeypatch.setattr("src.repositories.users_repo", lambda: _Users())
    assert mgr.is_live_here(created["id"]) is False
    asyncio.run(mgr.kill(created["id"], reason="test", revoke_preview_tokens=False))
    assert looked_up == []
    asyncio.run(mgr.kill(created["id"], reason="test"))
    assert looked_up == [ANALYST["email"]]


# ---------------------------------------------------------------------------
# artifact-discuss with {artifact_id, ask: true} — the artifact-bound opt-in
# (#2983): the companion's creation rules, then the same typed 501 here
# ---------------------------------------------------------------------------


def _bound_body(**extra):
    body = {"surface": "web", "profile": "artifact-discuss", "profile_context": {"artifact_id": "shr_cur", "ask": True}}
    body.update(extra)
    return body


def test_bound_discuss_agent_slug_is_400(api):
    resp = _post(api, _bound_body(agent_slug="my-agent"))
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"]["kind"] == "companion_agent_slug_unsupported"
    assert _sessions_of(api, ANALYST["email"]) == []


@pytest.mark.parametrize("surface", ["slack_dm", "api", "telegram"])
def test_bound_discuss_is_web_only(api, surface):
    resp = _post(api, _bound_body(surface=surface))
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"]["kind"] == "companion_surface_unsupported"


@pytest.mark.parametrize(
    "context",
    [
        {"artifact_id": "shr_cur", "ask": True, "agent_id": PIN_ID},
        {"artifact_id": "shr_cur", "ask": True, "version": 3},
        {"artifact_id": "shr_cur", "ask": False},
        {"artifact_id": "shr_cur", "ask": "yes"},
    ],
)
def test_bound_discuss_refuses_a_client_pin_or_a_malformed_opt_in(api, context):
    resp = _post(api, _bound_body(profile_context=context))
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"]["kind"] == "profile_context_invalid"
    assert _sessions_of(api, ANALYST["email"]) == []


@pytest.mark.parametrize(
    ("flip", "status", "error"),
    [
        ("level", 404, "artifact_not_found"),
        ("switch", 409, "artifact_chat_disabled"),
        ("chat_enabled", 409, "artifact_chat_disabled"),
    ],
)
def test_bound_discuss_maps_the_validator(api, flip, status, error):
    if flip == "level":
        api["state"]["level"] = None
    elif flip == "switch":
        api["state"]["switch"] = False
    else:
        api["state"]["artifacts"] = _ArtifactsRepo(_pub(chat_enabled=False))
    resp = _post(api, _bound_body())
    assert resp.status_code == status, resp.text
    assert resp.json()["detail"] == {"error": error}


def test_bound_discuss_on_the_duckdb_backend_is_a_typed_501(api):
    resp = _post(api, _bound_body())
    assert resp.status_code == 501, resp.text
    assert resp.json()["error"] == "requires_postgres_backend"
    assert _sessions_of(api, ANALYST["email"]) == []


def test_an_unbound_discuss_is_unchanged_and_says_so(api):
    """No `ask`: today's Discuss conversation, created on either backend,
    and the create response says it is not bound."""
    resp = _post(api, {"surface": "web", "profile": "artifact-discuss", "profile_context": {"artifact_id": "shr_cur"}})
    assert resp.status_code == 201, resp.text
    assert resp.json()["artifact_chat"] == {"bound": False}
    plain = _post(api, {"surface": "web"})
    assert "artifact_chat" not in plain.json()
