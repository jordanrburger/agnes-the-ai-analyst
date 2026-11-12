"""POST/PUT /api/admin/source-connections must validate `source_type` +
`config` via `src.connection_specs.validate_connection_config` (spec
2026-08-26 Track D2, task D2.1).

Before this change the endpoint stored any `source_type` string and any
`config` shape unchecked — a typo'd `source_type` or a malformed config (a
`stack_url` without `https://`) landed in the registry and only surfaced
later as a confusing sync failure. This suite pins the new contract:

- an unknown `source_type` -> 400
- a malformed config for a KNOWN source_type -> 400, naming the field
- an EMPTY config at create/update still succeeds (the "Add data source"
  wizard creates a connection row before its config is complete — see
  `_validate_stack_url`'s own `required=False` note in
  `app/api/admin_source_connections.py`); only a NON-empty, malformed
  config is rejected
- a fully valid config for every registered spec (keboola, bigquery,
  databricks, snowflake) succeeds
"""

from __future__ import annotations

import pytest

BASE = "/api/admin/source-connections"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestCreateRejectsGarbage:
    def test_unknown_source_type_rejected(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            BASE,
            json={"name": "test-oracle", "source_type": "oracle", "config": {}},
            headers=_auth(token),
        )
        assert resp.status_code == 400, resp.text
        assert "oracle" in resp.json()["detail"]

    @pytest.mark.parametrize(
        ("name", "source_type", "config", "field"),
        [
            pytest.param("test-ftp-stack", "keboola", {"stack_url": "ftp://evil"}, "stack_url", id="keboola"),
            pytest.param("test-bq-no-project", "bigquery", {"location": "us"}, "project", id="bigquery"),
            pytest.param("test-dbx-no-host", "databricks", {"warehouse_id": "abc"}, "host", id="databricks"),
            pytest.param(
                "test-sf-no-warehouse",
                "snowflake",
                {"account": "xy12345", "user": "u", "database": "d"},
                "warehouse",
                id="snowflake",
            ),
            pytest.param("test-sp-no-client", "sharepoint", {"tenant_id": "t1"}, "client_id", id="sharepoint"),
        ],
    )
    def test_malformed_config_rejected(self, seeded_app, name, source_type, config, field):
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            BASE,
            json={"name": name, "source_type": source_type, "config": config},
            headers=_auth(token),
        )
        assert resp.status_code == 400, resp.text
        assert field in resp.json()["detail"]


class TestCreateAcceptsEachValidSpec:
    @pytest.mark.parametrize(
        ("name", "source_type", "config", "expected_config_subset"),
        [
            pytest.param("valid-keboola", "keboola", {"stack_url": "https://connection.example.com"}, {}, id="keboola"),
            pytest.param(
                "valid-bigquery", "bigquery", {"project": "my-gcp-project"}, {"location": "us"}, id="bigquery"
            ),
            pytest.param(
                "valid-databricks",
                "databricks",
                {"host": "https://dbc-x.cloud.databricks.com", "warehouse_id": "abc123"},
                {},
                id="databricks",
            ),
            pytest.param(
                "valid-snowflake",
                "snowflake",
                {"account": "xy12345", "user": "svc_agnes", "database": "ANALYTICS", "warehouse": "COMPUTE_WH"},
                {"auth_type": "password"},
                id="snowflake",
            ),
            pytest.param(
                "valid-sharepoint",
                "sharepoint",
                {"tenant_id": "11111111-1111-1111-1111-111111111111", "client_id": "app-client-id"},
                {},
                id="sharepoint",
            ),
        ],
    )
    def test_valid_spec_accepted(self, seeded_app, name, source_type, config, expected_config_subset):
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            BASE,
            json={"name": name, "source_type": source_type, "config": config},
            headers=_auth(token),
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["config"].items() >= expected_config_subset.items()

    def test_empty_config_still_allowed_for_wizard_multi_step_create(self, seeded_app):
        """Not a regression on the documented `_validate_stack_url`
        `required=False` contract: the wizard creates a connection row
        before its config is complete."""
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            BASE,
            json={"name": "empty-config-keboola", "source_type": "keboola", "config": {}},
            headers=_auth(token),
        )
        assert resp.status_code == 201, resp.text


class TestUpdateRejectsGarbage:
    def test_update_rejects_malformed_config(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        created = c.post(
            BASE,
            json={
                "name": "update-me-keboola",
                "source_type": "keboola",
                "config": {"stack_url": "https://connection.example.com"},
            },
            headers=_auth(token),
        )
        assert created.status_code == 201, created.text
        conn_id = created.json()["id"]

        resp = c.put(
            f"{BASE}/{conn_id}",
            json={"config": {"stack_url": "ftp://evil"}},
            headers=_auth(token),
        )
        assert resp.status_code == 400, resp.text
        assert "stack_url" in resp.json()["detail"]

    def test_update_accepts_valid_config(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        created = c.post(
            BASE,
            json={
                "name": "update-me-keboola-2",
                "source_type": "keboola",
                "config": {"stack_url": "https://connection.example.com"},
            },
            headers=_auth(token),
        )
        assert created.status_code == 201, created.text
        conn_id = created.json()["id"]

        resp = c.put(
            f"{BASE}/{conn_id}",
            json={"config": {"stack_url": "https://connection2.example.com"}},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text
