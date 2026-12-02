from __future__ import annotations

import json

from src.data_apps import secret_blob
from tests.test_data_apps_api import (  # noqa: F401
    _seed_app_with_commit,
    api_env,
    client_as_other_user,
    client_as_user,
)
from tests.test_data_apps_code_api import _share

PARENT_VALUE = "parent-value-9f3a"
DRAFT_VALUE = "draft-value-77b1"


def _seed(env, client):
    from src.data_apps.git_repos import fast_forward_live

    _seed_app_with_commit(env["data_dir"], slug="wac")
    fast_forward_live("wac")
    assert client.post("/api/data-apps/wac/drafts", json={"branch": "zs"}).status_code == 201
    assert client.put("/api/data-apps/wac/secrets/API_KEY", json={"value": PARENT_VALUE}).status_code == 200
    assert client.put("/api/data-apps/wac/secrets/DB_PASS", json={"value": PARENT_VALUE}).status_code == 200
    assert client.put("/api/data-apps/wac--zs/secrets/DB_PASS", json={"value": DRAFT_VALUE}).status_code == 200
    assert client.patch("/api/data-apps/wac", json={"env": {"REGION": "eu", "MODE": "live"}}).status_code == 200
    assert client.patch("/api/data-apps/wac--zs", json={"env": {"MODE": "draft"}}).status_code == 200


def _draft_state(slug):
    from app.secrets_vault import decrypt_secret
    from src.repositories import data_apps_repo

    row = data_apps_repo().get_by_slug(slug)
    values = secret_blob.load(decrypt_secret(row["secrets_enc"].encode("ascii")))[0] if row["secrets_enc"] else {}
    return values, json.loads(row["env"] or "{}")


def test_copy_from_live_copies_missing_names_and_keeps_the_drafts(api_env, client_as_user):  # noqa: F811
    _seed(api_env, client_as_user)
    r = client_as_user.post("/api/data-apps/wac--zs/secrets/copy-from-live", json={"variables": None, "secrets": None})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["copied_variables"] == ["REGION"]
    assert body["copied_secrets"] == ["API_KEY"]
    assert sorted(body["skipped"]) == ["DB_PASS", "MODE"]
    values, env = _draft_state("wac--zs")
    assert values == {"API_KEY": PARENT_VALUE, "DB_PASS": DRAFT_VALUE}
    assert env == {"MODE": "draft", "REGION": "eu"}


def test_copy_from_live_copies_only_the_named_ones(api_env, client_as_user):  # noqa: F811
    _seed(api_env, client_as_user)
    r = client_as_user.post(
        "/api/data-apps/wac--zs/secrets/copy-from-live", json={"variables": [], "secrets": ["API_KEY"]}
    )
    assert r.status_code == 200, r.text
    assert r.json()["copied_variables"] == []
    values, env = _draft_state("wac--zs")
    assert "API_KEY" in values and "REGION" not in env


def test_copy_from_live_never_returns_values(api_env, client_as_user):  # noqa: F811
    _seed(api_env, client_as_user)
    r = client_as_user.post("/api/data-apps/wac--zs/secrets/copy-from-live", json={"variables": None, "secrets": None})
    assert PARENT_VALUE not in r.text and DRAFT_VALUE not in r.text and '"eu"' not in r.text


def test_copy_from_live_refuses_a_live_slug(api_env, client_as_user):  # noqa: F811
    _seed(api_env, client_as_user)
    r = client_as_user.post("/api/data-apps/wac/secrets/copy-from-live", json={"variables": None, "secrets": None})
    assert r.status_code == 409
    assert r.json()["detail"] == "not_a_draft"


def test_copy_from_live_refuses_unknown_names(api_env, client_as_user):  # noqa: F811
    _seed(api_env, client_as_user)
    r = client_as_user.post(
        "/api/data-apps/wac--zs/secrets/copy-from-live", json={"variables": None, "secrets": ["NOPE"]}
    )
    assert r.status_code == 422
    assert r.json()["detail"] == "unknown_name"


def test_viewer_cannot_copy(api_env, client_as_user, client_as_other_user):  # noqa: F811
    _seed(api_env, client_as_user)
    _share("other1", "wac--zs")
    r = client_as_other_user.post(
        "/api/data-apps/wac--zs/secrets/copy-from-live", json={"variables": None, "secrets": None}
    )
    assert r.status_code == 403
    assert "API_KEY" not in _draft_state("wac--zs")[0]


def test_copy_from_live_writes_nothing_when_capacity_is_exceeded(api_env, client_as_user, monkeypatch):  # noqa: F811
    _seed(api_env, client_as_user)
    monkeypatch.setattr(secret_blob, "MAX_SECRETS", 1)
    before = _draft_state("wac--zs")
    r = client_as_user.post("/api/data-apps/wac--zs/secrets/copy-from-live", json={"variables": None, "secrets": None})
    assert r.status_code == 422
    assert r.json()["detail"] == "too_many_secrets"
    assert _draft_state("wac--zs") == before
