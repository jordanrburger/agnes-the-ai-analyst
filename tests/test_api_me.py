"""GET /api/me — who the caller is, what this instance offers (spec §5.5)."""

from __future__ import annotations

import hashlib
import uuid
from contextlib import contextmanager

import pytest

from app.auth.jwt import create_access_token


@pytest.fixture
def client(seeded_app):
    """The whole `seeded_app` dict — DATA_DIR isolation and the four legacy
    role tokens both come from `seeded_app` itself (task-7-review M-1: a
    per-test `DATA_DIR` monkeypatch here ran AFTER `seeded_app` had already
    seeded, so it isolated nothing; dropped rather than kept as misleading
    decoration)."""
    return seeded_app


def _get(client, token: str):
    return client["client"].get("/api/me", headers={"Authorization": f"Bearer {token}"})


def _mint_user_pat(user_id: str, email: str, *, surface: str = "all") -> str:
    """Mint a real user PAT the same way `tests/test_api_library.py` does —
    a genuine `pat_resolver` round trip, not a hand-built dict."""
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(user_id=user_id, email=email, token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="test-pat",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface=surface,
    )
    return jwt_token


def _mint_agent_pat(user_id: str, email: str, agent_id: str) -> str:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(
        user_id=user_id, email=email, token_id=token_id, typ="agent_pat", extra_claims={"agent_id": agent_id}
    )
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="test-agent-pat",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        agent_id=agent_id,
    )
    return jwt_token


def test_body_is_the_spec_shape(client):
    body = _get(client, client["analyst_token"]).json()
    assert set(body) == {
        "account_id",
        "name",
        "first_name",
        "email",
        "is_admin",
        "person_is_admin",
        "is_super_admin",
        "admin_elevated",
        "credential",
        "features",
        "brand",
        "instance",
        "journey",
        "external_identity",
        "conversations",
        "telemetry",
    }
    assert set(body["telemetry"]) == {"required", "off_notice"}
    assert set(body["features"]) == {
        "can_chat",
        "can_agent_profiles",
        "can_news",
        "can_agnes_features",
        "password_auth",
        "data_apps",
        "can_agent_conversations",
        "can_agent_topics",
        "can_chat_channels",
        "can_agent_panel",
        "can_notifications",
        "can_personal_agent",
        "can_artifacts",
        "can_wallet",
        "can_user_memory",
        "can_review_memory",
        "can_people",
        "can_computers",
    }
    assert all(isinstance(value, bool) for value in body["features"].values())
    assert set(body["brand"]) == {"name", "short"}
    assert set(body["instance"]) == {"id", "web_url"}
    assert set(body["journey"]) == {"started", "completed_steps", "total_steps"}
    # Nullable (task-7-review I-3): None when unresolvable/unavailable
    # (e.g. this instance's frozen DuckDB app-state backend, A3), a dict
    # shaped like GET /api/me/external-identity otherwise.
    assert body["external_identity"] is None or isinstance(body["external_identity"], dict)
    assert body["conversations"] is None or set(body["conversations"]) == {"running", "limit"}


class _CountingManager:
    def __init__(self, running: int, cap: int) -> None:
        from app.chat.config import ChatConfig

        self._running = running
        self.config = ChatConfig(concurrency_per_user=cap)
        self.asked_for: list[str] = []

    def active_count_for_user(self, user_email: str) -> int:
        self.asked_for.append(user_email)
        return self._running


@contextmanager
def _chat_manager(client, manager):
    state = client["client"].app.state
    previous = getattr(state, "chat_manager", None)
    state.chat_manager = manager
    try:
        yield
    finally:
        if previous is None:
            del state.chat_manager
        else:
            state.chat_manager = previous


def test_conversations_reports_the_callers_running_count_against_the_live_cap(client):
    manager = _CountingManager(running=2, cap=5)
    with _chat_manager(client, manager):
        body = _get(client, client["analyst_token"]).json()
    assert body["conversations"] == {"running": 2, "limit": 5}
    assert manager.asked_for == ["analyst@test.com"]


def test_conversations_is_null_when_chat_is_off_even_though_chat_state_exists(client):
    from app.chat.config import ChatConfig

    state = client["client"].app.state
    previous = (
        getattr(state, "chat_manager", None),
        getattr(state, "chat_repo", None),
        getattr(state, "chat_config", None),
    )
    state.chat_manager = None
    state.chat_repo = object()
    state.chat_config = ChatConfig(enabled=False)
    try:
        body = _get(client, client["analyst_token"]).json()
    finally:
        state.chat_manager, state.chat_repo, state.chat_config = previous
    assert body["conversations"] is None


def test_conversations_is_null_rather_than_an_error_when_the_count_fails(client):
    class BrokenManager(_CountingManager):
        def active_count_for_user(self, user_email: str) -> int:
            raise RuntimeError("coordination backend away")

    with _chat_manager(client, BrokenManager(0, 3)):
        r = _get(client, client["analyst_token"])
    assert r.status_code == 200
    assert r.json()["conversations"] is None


def test_first_name_is_the_leading_word_of_a_two_word_display_name(client):
    """task-7-review I-5: the previous version of this test seeded
    single-word display names ("Analyst"), under which `first_name == name`
    holds even for a handler that never splits at all. A two-word name
    actually exercises `name.split()[0]`."""
    from src.repositories import users_repo

    users_repo().update_display_name("analyst1", "Alex Doe")
    body = _get(client, client["analyst_token"]).json()
    assert body["name"] == "Alex Doe"
    assert body["first_name"] == "Alex"


def test_first_name_is_empty_when_the_display_name_is_empty(client):
    """The branch the handler explicitly writes (`name.split()[0] if
    name.split() else ""`) — an empty name must not raise or fall back to
    some other field."""
    from src.repositories import users_repo

    users_repo().update_display_name("analyst1", "")
    body = _get(client, client["analyst_token"]).json()
    assert body["name"] == ""
    assert body["first_name"] == ""


def test_web_url_is_the_configured_public_url_not_the_request_host(client, monkeypatch):
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    body = _get(client, client["analyst_token"]).json()
    assert body["instance"]["web_url"] == "https://agnes.example.com"


def test_admin_elevation_is_reported_separately_from_admin(client):
    body = _get(client, client["admin_token"]).json()
    assert body["is_admin"] is True
    assert isinstance(body["admin_elevated"], bool)


def test_credential_kind_is_session_for_a_jwt_caller(client):
    body = _get(client, client["analyst_token"]).json()
    assert body["credential"] == "session"


def test_credential_kind_is_user_pat_for_a_full_surface_pat(client):
    token = _mint_user_pat("analyst1", "analyst@test.com", surface="all")
    r = _get(client, token)
    assert r.status_code == 200, r.text
    assert r.json()["credential"] == "user_pat"


def test_credential_kind_is_stack_pat_for_a_stack_surface_pat(client):
    token = _mint_user_pat("analyst1", "analyst@test.com", surface="stack")
    r = _get(client, token)
    assert r.status_code == 200, r.text
    assert r.json()["credential"] == "stack_pat"


def test_agent_pat_is_refused_401_not_answered(client):
    """task-7-review I-1: an agent PAT (`typ="agent_pat"`) never becomes an
    `AgentPrincipal` — only a live `agent_session` token does
    (`app/auth/pat_resolver.py`) — so a durable agent PAT resolving through
    the generic user-dict branch would read its OWNER's identity under a
    `session`/`user_pat` label. Mirrors `tests/test_api_library.py::
    test_agent_pat_is_refused_403_not_a_scoped_read`: the request must be
    REFUSED, not answered."""
    from src.repositories import agents_repo

    agent = agents_repo().get_or_create_default("analyst1")
    token = _mint_agent_pat("analyst1", "analyst@test.com", agent["id"])
    r = _get(client, token)
    assert r.status_code == 401, r.text


def test_anonymous_caller_is_refused_401(client):
    r = client["client"].get("/api/me")
    assert r.status_code == 401


def test_journey_matches_the_rails_own_progress_ring(client):
    """task-7-review C-2: `/api/me`'s journey block must derive from the
    SAME step list the rail's onboarding card counts against
    (`app.services.journey.JOURNEY_STEP_KEYS`), not a second, locally
    invented list — a prior version disagreed on the numerator (5 of 6
    completed) while matching the denominator (6) by coincidence."""
    from app.services.journey import resolve_journey_rail
    from src.repositories import user_journey_repo

    user_journey_repo().update(
        "analyst1",
        first_asked=True,
        explored_stack=True,
        stack_setup_done=True,
        catalog_discovered=True,
        use_anywhere=True,
        agent_created=True,
    )

    body = _get(client, client["analyst_token"]).json()
    rail = resolve_journey_rail("analyst1")

    assert body["journey"]["total_steps"] == rail["total"]
    assert body["journey"]["completed_steps"] == rail["done"]
    assert (body["journey"]["completed_steps"] == body["journey"]["total_steps"]) == rail["complete"]


def test_web_url_falls_back_to_the_requests_own_origin_when_unconfigured(client, monkeypatch):
    """Devin #2529 round 5: `instance.web_url` was empty whenever the
    operator had not set `PUBLIC_URL`/`server.public_url`, leaving a desktop
    client bootstrapping against a perfectly reachable server with no URL to
    open. It now falls back to the caller's own (proxy-aware) origin."""
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.delenv("AGNES_BASE_URL", raising=False)
    monkeypatch.delenv("SERVER_URL", raising=False)
    body = _get(client, client["analyst_token"]).json()
    web_url = body["instance"]["web_url"]
    assert web_url, "web_url must never be empty"
    assert web_url.startswith("http")
    assert not web_url.endswith("/")


def test_brand_short_is_distinct_from_the_full_brand_when_configured(client, monkeypatch):
    monkeypatch.setenv("AGNES_INSTANCE_BRAND", "Acme Data Analyst")
    monkeypatch.setenv("AGNES_INSTANCE_BRAND_SHORT", "Acme")
    brand = _get(client, client["analyst_token"]).json()["brand"]
    assert brand == {"name": "Acme Data Analyst", "short": "Acme"}


def test_brand_short_falls_back_to_the_full_brand(client, monkeypatch):
    monkeypatch.setenv("AGNES_INSTANCE_BRAND", "Acme Data Analyst")
    monkeypatch.delenv("AGNES_INSTANCE_BRAND_SHORT", raising=False)
    brand = _get(client, client["analyst_token"]).json()["brand"]
    assert brand == {"name": "Acme Data Analyst", "short": "Acme Data Analyst"}


def test_telemetry_required_follows_the_group_policy(client):
    admin = {"Authorization": f"Bearer {client['admin_token']}"}
    c = client["client"]
    r = c.post("/api/admin/groups", headers=admin, json={"name": "Contractors"})
    assert r.status_code == 201, r.text
    group_id = r.json()["id"]
    r = c.post(f"/api/admin/groups/{group_id}/members", headers=admin, json={"email": "analyst@test.com"})
    assert r.status_code == 201, r.text
    policy = {"sections": {"session_telemetry": {"required_for_groups": ["contractors"]}}}
    r = c.post("/api/admin/server-config", headers=admin, json=policy)
    assert r.status_code == 200, r.text
    try:
        assert _get(client, client["analyst_token"]).json()["telemetry"]["required"] is True
        assert _get(client, client["viewer_token"]).json()["telemetry"]["required"] is False
    finally:
        c.post(
            "/api/admin/server-config",
            headers=admin,
            json={"sections": {"session_telemetry": {"required_for_groups": []}}},
        )
    assert _get(client, client["analyst_token"]).json()["telemetry"]["required"] is False
