"""GET /api/me — who the caller is, what this instance offers (spec §5.5)."""

import pytest


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return seeded_app["client"]


@pytest.fixture
def seeded_tokens(seeded_app):
    """The two role tokens this module's tests need, named by the caller
    kind rather than by the legacy role fixture names `seeded_app` mints
    them under ('analyst_token' -> a plain non-admin member, 'admin_token'
    -> an Admin-group member) — see `_seed_users_and_mint_tokens`."""
    return {"member": seeded_app["analyst_token"], "admin": seeded_app["admin_token"]}


def test_body_is_the_spec_shape(client, seeded_tokens):
    body = client.get("/api/me", headers={"Authorization": f"Bearer {seeded_tokens['member']}"}).json()
    assert set(body) == {
        "account_id",
        "name",
        "first_name",
        "email",
        "is_admin",
        "admin_elevated",
        "credential",
        "features",
        "brand",
        "instance",
        "journey",
    }
    assert set(body["features"]) == {"can_chat", "can_agent_profiles", "can_news", "password_auth", "data_apps"}
    assert set(body["brand"]) == {"name"}
    assert set(body["instance"]) == {"id", "web_url"}
    assert set(body["journey"]) == {"started", "completed_steps", "total_steps"}


def test_first_name_is_the_leading_word_of_the_display_name(client, seeded_tokens):
    body = client.get("/api/me", headers={"Authorization": f"Bearer {seeded_tokens['member']}"}).json()
    if body["name"]:
        assert body["first_name"] == body["name"].split()[0]


def test_web_url_is_the_configured_public_url_not_the_request_host(client, seeded_tokens, monkeypatch):
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    body = client.get("/api/me", headers={"Authorization": f"Bearer {seeded_tokens['member']}"}).json()
    assert body["instance"]["web_url"] == "https://agnes.example.com"


def test_admin_elevation_is_reported_separately_from_admin(client, seeded_tokens):
    body = client.get("/api/me", headers={"Authorization": f"Bearer {seeded_tokens['admin']}"}).json()
    assert body["is_admin"] is True
    assert isinstance(body["admin_elevated"], bool)
