from __future__ import annotations

import json

import pytest

from tests.test_data_apps_api import (  # noqa: F401
    _auth,
    admin_client,
    api_env,
    client_as_other_user,
    client_as_user,
    fake_runner,
)

SECRET_VALUE = "hunter2-very-secret"


@pytest.fixture
def owned(client_as_user):
    assert client_as_user.post("/api/data-apps", json={"slug": "sapp", "name": "S"}).status_code == 201
    return "sapp"


def _stored(slug):
    from app.secrets_vault import decrypt_secret
    from src.repositories import data_apps_repo

    row = data_apps_repo().get_by_slug(slug)
    stored = json.loads(decrypt_secret(row["secrets_enc"].encode("ascii")))
    stored.pop("@meta", None)
    return stored


class TestList:
    def test_empty(self, client_as_user, owned):
        r = client_as_user.get("/api/data-apps/sapp/secrets")
        assert r.status_code == 200
        assert r.json() == {"secrets": []}

    def test_names_only_never_values(self, client_as_user, owned):
        client_as_user.put("/api/data-apps/sapp/secrets/API_KEY", json={"value": SECRET_VALUE})
        r = client_as_user.get("/api/data-apps/sapp/secrets")
        body = r.json()
        assert [s["name"] for s in body["secrets"]] == ["API_KEY"]
        assert set(body["secrets"][0]) == {"name", "updated_at"}
        assert body["secrets"][0]["updated_at"]
        assert SECRET_VALUE not in r.text

    def test_whole_set_put_names_are_listed_with_updated_at(self, client_as_user, owned):
        client_as_user.put("/api/data-apps/sapp/secrets", json={"secrets": {"OLD": "v"}})
        body = client_as_user.get("/api/data-apps/sapp/secrets").json()
        assert [s["name"] for s in body["secrets"]] == ["OLD"]
        assert body["secrets"][0]["updated_at"]

    def test_stranger_forbidden(self, client_as_user, client_as_other_user, owned):
        assert client_as_other_user.get("/api/data-apps/sapp/secrets").status_code == 403

    def test_admin_allowed(self, admin_client, owned):
        assert admin_client.get("/api/data-apps/sapp/secrets").status_code == 200

    def test_missing_app(self, client_as_user):
        assert client_as_user.get("/api/data-apps/nope/secrets").status_code == 404


class TestSet:
    def test_merges_and_keeps_others(self, client_as_user, owned):
        client_as_user.put("/api/data-apps/sapp/secrets", json={"secrets": {"OLD": "o"}})
        r = client_as_user.put("/api/data-apps/sapp/secrets/NEW", json={"value": "n"})
        assert r.status_code == 200
        assert r.json()["name"] == "NEW"
        assert r.json()["updated_at"]
        assert _stored("sapp")["OLD"] == "o"
        assert _stored("sapp")["NEW"] == "n"

    def test_value_never_echoed(self, client_as_user, owned):
        r = client_as_user.put("/api/data-apps/sapp/secrets/K", json={"value": SECRET_VALUE})
        assert SECRET_VALUE not in r.text

    def test_rotate_overwrites(self, client_as_user, owned):
        client_as_user.put("/api/data-apps/sapp/secrets/K", json={"value": "one"})
        client_as_user.put("/api/data-apps/sapp/secrets/K", json={"value": "two"})
        assert _stored("sapp")["K"] == "two"

    @pytest.mark.parametrize(
        "name",
        ["AGNES_TOKEN", "AGNES_VIEWER_SECRET", "AGNES_URL", "AGNES_APP_SLUG", "AGNES_DATA_IDENTITY", "AGNES_ANY"],
    )
    def test_reserved_names_refused(self, client_as_user, owned, name):
        r = client_as_user.put(f"/api/data-apps/sapp/secrets/{name}", json={"value": "x"})
        assert r.status_code == 422
        assert r.json()["detail"] == "reserved_secret_name"

    def test_invalid_name_refused(self, client_as_user, owned):
        r = client_as_user.put("/api/data-apps/sapp/secrets/9bad", json={"value": "x"})
        assert r.status_code == 422
        assert r.json()["detail"] == "invalid_secret_name"

    def test_value_too_large(self, client_as_user, owned):
        r = client_as_user.put("/api/data-apps/sapp/secrets/K", json={"value": "x" * 9000})
        assert r.status_code == 422
        assert r.json()["detail"] == "secret_value_too_large"

    def test_empty_value_refused(self, client_as_user, owned):
        assert client_as_user.put("/api/data-apps/sapp/secrets/K", json={"value": ""}).status_code == 422

    def test_too_many_keys(self, client_as_user, owned):
        from src.data_apps.secret_blob import MAX_SECRETS

        client_as_user.put("/api/data-apps/sapp/secrets", json={"secrets": {f"K{i}": "v" for i in range(MAX_SECRETS)}})
        r = client_as_user.put("/api/data-apps/sapp/secrets/ONE_MORE", json={"value": "v"})
        assert r.status_code == 422
        assert r.json()["detail"] == "too_many_secrets"

    def test_stranger_forbidden(self, client_as_user, client_as_other_user, owned):
        r = client_as_other_user.put("/api/data-apps/sapp/secrets/K", json={"value": "x"})
        assert r.status_code == 403

    def test_vault_key_missing_is_409(self, client_as_user, owned, monkeypatch):
        monkeypatch.delenv("AGNES_VAULT_KEY", raising=False)
        monkeypatch.setenv("AGNES_VAULT_KEY", "")
        r = client_as_user.put("/api/data-apps/sapp/secrets/K", json={"value": "x"})
        assert r.status_code == 409
        assert r.json()["detail"].startswith("vault_key_not_configured")

    def test_redeploy_required_only_when_running(self, client_as_user, owned, api_env):
        from src.repositories import data_apps_repo

        r = client_as_user.put("/api/data-apps/sapp/secrets/K", json={"value": "x"})
        assert r.json()["redeploy_required"] is False
        row = data_apps_repo().get_by_slug("sapp")
        data_apps_repo().set_state(row["id"], "running")
        r = client_as_user.put("/api/data-apps/sapp/secrets/K2", json={"value": "x"})
        assert r.json()["redeploy_required"] is True

    def test_deploy_picks_up_per_key_secret(self, client_as_user, owned):
        client_as_user.put("/api/data-apps/sapp/secrets/MY_SECRET", json={"value": "hunter2"})
        from app.api.data_apps import _decrypt_secrets
        from src.repositories import data_apps_repo

        assert _decrypt_secrets(data_apps_repo().get_by_slug("sapp")) == {"MY_SECRET": "hunter2"}

    def test_audit_records_name_not_value(self, client_as_user, owned):
        from src.repositories import audit_repo

        client_as_user.put("/api/data-apps/sapp/secrets/K", json={"value": SECRET_VALUE})
        rows = audit_repo().query(action="data_app.secret_set", limit=5)
        assert rows
        assert SECRET_VALUE not in json.dumps(rows, default=str)
        assert "K" in json.dumps(rows, default=str)

    def test_audit_records_rotation_and_token_owner_not_value(self, client_as_user, owned):
        from src.repositories import audit_repo

        client_as_user.put("/api/data-apps/sapp/secrets/K", json={"value": "first-value"})
        r = client_as_user.put(
            "/api/data-apps/sapp/secrets/K",
            json={"value": SECRET_VALUE, "token_kind": "service", "token_owner": "HR sync account"},
        )
        assert r.status_code == 200
        rows, _cursor = audit_repo().query(action="data_app.secret_set", limit=5)
        params = [row["params"] if isinstance(row["params"], dict) else json.loads(row["params"]) for row in rows]
        assert {"name": "K", "rotated": False} in params
        assert {"name": "K", "rotated": True, "token_kind": "service", "token_owner": "HR sync account"} in params
        assert SECRET_VALUE not in json.dumps(rows, default=str)

    def test_token_owner_holding_the_value_is_refused_before_storing(self, client_as_user, owned):
        r = client_as_user.put(
            "/api/data-apps/sapp/secrets/K",
            json={"value": SECRET_VALUE, "token_kind": "personal", "token_owner": f"Ann {SECRET_VALUE}"},
        )
        assert r.status_code == 422
        assert r.json()["detail"] == "token_owner_contains_secret"
        assert client_as_user.get("/api/data-apps/sapp/secrets").json() == {"secrets": []}


class TestUnset:
    def test_removes_one(self, client_as_user, owned):
        client_as_user.put("/api/data-apps/sapp/secrets", json={"secrets": {"A": "1", "B": "2"}})
        r = client_as_user.delete("/api/data-apps/sapp/secrets/A")
        assert r.status_code == 200
        assert r.json()["removed"] is True
        assert _stored("sapp") == {"B": "2"}

    def test_unknown_name_404(self, client_as_user, owned):
        r = client_as_user.delete("/api/data-apps/sapp/secrets/NOPE")
        assert r.status_code == 404
        assert r.json()["detail"] == "secret_not_found"

    def test_stranger_forbidden(self, client_as_user, client_as_other_user, owned):
        client_as_user.put("/api/data-apps/sapp/secrets/A", json={"value": "1"})
        assert client_as_other_user.delete("/api/data-apps/sapp/secrets/A").status_code == 403

    def test_removes_a_reserved_name_stored_before_the_check_existed(self, client_as_user, owned):
        client_as_user.put("/api/data-apps/sapp/secrets", json={"secrets": {"HTTP_PROXY": "http://old:3128"}})
        r = client_as_user.delete("/api/data-apps/sapp/secrets/HTTP_PROXY")
        assert r.status_code == 200
        assert r.json()["removed"] is True
        assert _stored("sapp") == {}

    def test_legacy_put_still_replaces_whole_set(self, client_as_user, owned):
        client_as_user.put("/api/data-apps/sapp/secrets/A", json={"value": "1"})
        client_as_user.put("/api/data-apps/sapp/secrets", json={"secrets": {"B": "2"}})
        assert _stored("sapp") == {"B": "2"}


class TestLinkedRefused:
    def test_linked_app_is_not_hosted(self, client_as_user):
        client_as_user.post(
            "/api/data-apps",
            json={"slug": "lnk", "name": "L", "repo_mode": "linked", "external_url": "https://example.com/x"},
        )
        r = client_as_user.get("/api/data-apps/lnk/secrets")
        assert r.status_code == 400
        assert r.json()["detail"].startswith("linked_app_not_hosted")
