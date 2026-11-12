"""D2.2 security must-fix: a connection's config-EMBEDDED secret-ref name
(token_env / private_key_env / private_key_passphrase_env) must be
allowlist-checked at write time, the same as the top-level ``token_env``
field already is — otherwise an admin can point one of these at an
unrelated secret (e.g. ANTHROPIC_API_KEY) and exfiltrate it as a
Snowflake/Databricks credential on the first attach."""

from __future__ import annotations

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestCreateRejectsDisallowedConfigTokenEnv:
    @pytest.mark.parametrize(
        ("name", "source_type", "config", "env_name"),
        [
            pytest.param(
                "sf-evil",
                "snowflake",
                {
                    "account": "acme",
                    "user": "svc",
                    "database": "DB",
                    "warehouse": "WH",
                    "token_env": "ANTHROPIC_API_KEY",
                },
                "ANTHROPIC_API_KEY",
                id="snowflake_token_env",
            ),
            pytest.param(
                "sf-evil-2",
                "snowflake",
                {
                    "account": "acme",
                    "user": "svc",
                    "database": "DB",
                    "warehouse": "WH",
                    "auth_type": "key_pair",
                    "private_key_env": "JWT_SECRET_KEY",
                },
                "JWT_SECRET_KEY",
                id="snowflake_private_key_env",
            ),
            pytest.param(
                "sf-evil-3",
                "snowflake",
                {
                    "account": "acme",
                    "user": "svc",
                    "database": "DB",
                    "warehouse": "WH",
                    "auth_type": "key_pair",
                    "private_key_passphrase_env": "DATABASE_URL",
                },
                "DATABASE_URL",
                id="snowflake_passphrase_env",
            ),
            pytest.param(
                "dbx-evil",
                "databricks",
                {"host": "https://acme.cloud.databricks.com", "warehouse_id": "wh1", "token_env": "ANTHROPIC_API_KEY"},
                "ANTHROPIC_API_KEY",
                id="databricks_token_env",
            ),
            pytest.param(
                "sp-evil",
                "sharepoint",
                {
                    "tenant_id": "11111111-1111-1111-1111-111111111111",
                    "client_id": "app-client-id",
                    "cert_private_key_env": "JWT_SECRET_KEY",
                },
                "JWT_SECRET_KEY",
                id="sharepoint_cert_private_key_env",
            ),
        ],
    )
    def test_disallowed_secret_ref_in_config_is_rejected(self, seeded_app, name, source_type, config, env_name):
        c = seeded_app["client"]
        resp = c.post(
            "/api/admin/source-connections",
            json={"name": name, "source_type": source_type, "config": config},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 400, resp.text
        assert env_name in resp.text

    @pytest.mark.parametrize(
        ("name", "source_type", "config"),
        [
            pytest.param(
                "sp-ok",
                "sharepoint",
                {
                    "tenant_id": "11111111-1111-1111-1111-111111111111",
                    "client_id": "app-client-id",
                    "cert_private_key_env": "SHAREPOINT_CERT_PRIVATE_KEY",
                },
                id="sharepoint_allowlisted_cert_private_key_env",
            ),
            pytest.param(
                "sf-ok",
                "snowflake",
                {
                    "account": "acme",
                    "user": "svc",
                    "database": "DB",
                    "warehouse": "WH",
                    "token_env": "SNOWFLAKE_PASSWORD",
                },
                id="allowlisted_token_env",
            ),
            pytest.param(
                "bq-unrelated-field",
                "bigquery",
                {"project": "acme-proj", "token_env": "ANYTHING_AT_ALL"},
                id="other_source_types_are_not_checked_for_this_field",
            ),
        ],
    )
    def test_allowed_secret_ref_in_config_is_accepted(self, seeded_app, name, source_type, config):
        c = seeded_app["client"]
        resp = c.post(
            "/api/admin/source-connections",
            json={"name": name, "source_type": source_type, "config": config},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 201, resp.text


class TestUpdateRejectsDisallowedConfigTokenEnv:
    def test_update_rejects_disallowed_config_token_env(self, seeded_app):
        c = seeded_app["client"]
        create_resp = c.post(
            "/api/admin/source-connections",
            json={
                "name": "sf-update-target",
                "source_type": "snowflake",
                "config": {"account": "acme", "user": "svc", "database": "DB", "warehouse": "WH"},
            },
            headers=_auth(seeded_app["admin_token"]),
        )
        assert create_resp.status_code == 201, create_resp.text
        conn_id = create_resp.json()["id"]

        resp = c.put(
            f"/api/admin/source-connections/{conn_id}",
            json={
                "config": {
                    "account": "acme",
                    "user": "svc",
                    "database": "DB",
                    "warehouse": "WH",
                    "token_env": "ANTHROPIC_API_KEY",
                }
            },
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 400, resp.text
        assert "ANTHROPIC_API_KEY" in resp.text
