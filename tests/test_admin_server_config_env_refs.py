"""No HTTP surface turns an overlay `${VAR}` reference into a readable value.

The server's own JWT signing key (``JWT_SECRET_KEY``, set by ``e2e_env``) stands
in for every server secret an admin must not be able to read back, and
``ANTHROPIC_API_KEY`` for a reference the overlay allowlist does honor.
"""

from __future__ import annotations

import json
import os

import pytest
import yaml

ANTHROPIC_VALUE = "sk-ant-test-value-that-must-stay-server-side"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def plant_overlay(seeded_app, monkeypatch):
    """Write ``payload`` as the overlay and drop the cached merged config."""
    monkeypatch.delenv("AGNES_CONFIG_OVERLAY_ENV_REFS", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", ANTHROPIC_VALUE)
    state_dir = seeded_app["env"]["data_dir"] / "state"

    def _plant(payload: dict) -> None:
        (state_dir / "instance.yaml").write_text(yaml.dump(payload))
        from app.instance_config import reset_cache

        reset_cache()

    return _plant


@pytest.fixture
def server_secret() -> str:
    value = os.environ["JWT_SECRET_KEY"]
    assert value, "e2e_env must set JWT_SECRET_KEY for these tests to prove anything"
    return value


class TestReadSurfaces:
    def test_server_config_get_serves_the_literal_reference_not_the_server_secret(
        self, seeded_app, plant_overlay, server_secret
    ):
        plant_overlay({"instance": {"subtitle": "${JWT_SECRET_KEY}"}})

        resp = seeded_app["client"].get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"]))

        assert resp.status_code == 200, resp.text
        assert server_secret not in resp.text
        assert resp.json()["sections"]["instance"]["subtitle"] == "${JWT_SECRET_KEY}"

    def test_server_config_get_never_serves_an_allowlisted_secret(self, seeded_app, plant_overlay):
        plant_overlay(
            {
                "ai": {"api_key": "${ANTHROPIC_API_KEY}"},
                "instance": {"subtitle": "${ANTHROPIC_API_KEY}"},
                "chat": {"max_session_tokens": "${ANTHROPIC_API_KEY}"},
                "mcp": {"allow_query_param_token": "${ANTHROPIC_API_KEY}"},
                "data_source": {"keboola": {"token_env": "${ANTHROPIC_API_KEY}"}},
                "connectors": {"globals": {"AGNES_GWS_CLIENT_SECRET": "${ANTHROPIC_API_KEY}"}},
            }
        )

        resp = seeded_app["client"].get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"]))

        assert resp.status_code == 200, resp.text
        assert ANTHROPIC_VALUE not in resp.text

    def test_overlay_export_serves_references_not_values(self, seeded_app, plant_overlay, server_secret):
        plant_overlay({"ai": {"api_key": "${ANTHROPIC_API_KEY}"}, "instance": {"subtitle": "${JWT_SECRET_KEY}"}})

        resp = seeded_app["client"].get("/api/admin/server-config/overlay", headers=_auth(seeded_app["admin_token"]))

        assert resp.status_code == 200, resp.text
        assert ANTHROPIC_VALUE not in resp.text
        assert server_secret not in resp.text
        assert resp.json()["sections"]["ai"]["api_key"] == "${ANTHROPIC_API_KEY}"

    def test_config_surface_serves_the_literal_reference(self, seeded_app, plant_overlay, server_secret):
        plant_overlay({"instance": {"subtitle": "${JWT_SECRET_KEY}"}})

        resp = seeded_app["client"].get("/api/admin/config-surface", headers=_auth(seeded_app["admin_token"]))

        assert resp.status_code == 200, resp.text
        assert server_secret not in resp.text
        knob = next(k for k in resp.json()["knobs"] if k["key"] == "instance_subtitle")
        assert knob["current_value"] == "${JWT_SECRET_KEY}"

    def test_connectors_params_never_resolve_a_reference_for_a_non_admin(
        self, seeded_app, plant_overlay, server_secret
    ):
        plant_overlay(
            {
                "connectors": {
                    "globals": {
                        "AGNES_INSTANCE_BRAND": "${JWT_SECRET_KEY}",
                        "AGNES_GWS_CLIENT_SECRET": "${ANTHROPIC_API_KEY}",
                    }
                }
            }
        )

        resp = seeded_app["client"].get("/api/connectors/params", headers=_auth(seeded_app["analyst_token"]))

        assert resp.status_code == 200, resp.text
        assert server_secret not in resp.text
        assert ANTHROPIC_VALUE not in resp.text
        assert resp.json()["globals"]["AGNES_GWS_CLIENT_SECRET"] == "${ANTHROPIC_API_KEY}"

    def test_page_chrome_never_renders_a_server_secret_for_a_non_admin(self, seeded_app, plant_overlay, server_secret):
        plant_overlay({"instance": {"copyright": "${JWT_SECRET_KEY}", "name": "${JWT_SECRET_KEY}"}})
        client = seeded_app["client"]
        client.cookies.set("access_token", seeded_app["analyst_token"])
        try:
            resp = client.get("/library")
        finally:
            client.cookies.clear()

        assert resp.status_code == 200, resp.text
        assert server_secret not in resp.text


class TestSaveRefusesUnsupportedReferences:
    def _post(self, seeded_app, sections: dict, **extra):
        return seeded_app["client"].post(
            "/api/admin/server-config",
            json={"sections": sections, **extra},
            headers=_auth(seeded_app["admin_token"]),
        )

    def _overlay_path(self, seeded_app):
        return seeded_app["env"]["data_dir"] / "state" / "instance.yaml"

    def test_a_reference_in_a_plain_field_is_refused_and_nothing_is_written(self, seeded_app, plant_overlay):
        resp = self._post(seeded_app, {"instance": {"subtitle": "${JWT_SECRET_KEY}"}})

        assert resp.status_code == 422, resp.text
        detail = resp.json()["detail"]
        assert "instance.subtitle" in detail
        assert "JWT_SECRET_KEY" in detail
        assert not self._overlay_path(seeded_app).exists()

    def test_a_server_secret_in_a_credential_field_is_refused(self, seeded_app, plant_overlay):
        resp = self._post(seeded_app, {"ai": {"api_key": "${JWT_SECRET_KEY}"}})

        assert resp.status_code == 422, resp.text
        detail = resp.json()["detail"]
        assert "ai.api_key" in detail
        assert "AGNES_CONFIG_OVERLAY_ENV_REFS" in detail
        assert not self._overlay_path(seeded_app).exists()

    def test_an_allowed_secret_in_another_consumers_credential_field_is_refused(self, seeded_app, plant_overlay):
        resp = self._post(seeded_app, {"ai": {"api_key": "${KEBOOLA_OAUTH_CLIENT_SECRET}"}})

        assert resp.status_code == 422, resp.text
        detail = resp.json()["detail"]
        assert "ai.api_key" in detail
        assert "KEBOOLA_OAUTH_CLIENT_SECRET" in detail
        assert not self._overlay_path(seeded_app).exists()

    @pytest.mark.parametrize(
        "sections",
        [
            pytest.param(
                {"connectors": {"globals": {"AGNES_GWS_CLIENT_SECRET": "${ANTHROPIC_API_KEY}"}}}, id="connectors"
            ),
            pytest.param({"data_source": {"keboola": {"token_env": "${ANTHROPIC_API_KEY}"}}}, id="env-name-slot"),
            pytest.param({"chat": {"max_session_tokens": "${ANTHROPIC_API_KEY}"}}, id="declared-numeric"),
            pytest.param({"instance": {"name": "Acme ${ANTHROPIC_API_KEY}"}}, id="embedded-in-plain-field"),
        ],
    )
    def test_an_allowlisted_name_outside_a_credential_field_is_refused(self, seeded_app, plant_overlay, sections):
        resp = self._post(seeded_app, sections)

        assert resp.status_code == 422, resp.text
        assert not self._overlay_path(seeded_app).exists()

    def test_the_supported_llm_key_reference_is_saved_verbatim(self, seeded_app, plant_overlay):
        resp = self._post(seeded_app, {"ai": {"api_key": "${ANTHROPIC_API_KEY}"}})

        assert resp.status_code == 200, resp.text
        saved = yaml.safe_load(self._overlay_path(seeded_app).read_text())
        assert saved["ai"]["api_key"] == "${ANTHROPIC_API_KEY}"

    def test_the_recommended_keboola_oauth_secret_reference_is_saved_verbatim(self, seeded_app, plant_overlay):
        resp = self._post(
            seeded_app,
            {"auth": {"keboola": {"client_secret": "${KEBOOLA_OAUTH_CLIENT_SECRET}"}}},
            confirm_danger=True,
        )

        assert resp.status_code == 200, resp.text
        saved = yaml.safe_load(self._overlay_path(seeded_app).read_text())
        assert saved["auth"]["keboola"]["client_secret"] == "${KEBOOLA_OAUTH_CLIENT_SECRET}"


class TestAuditDiff:
    def test_the_audit_diff_never_records_a_resolved_value(self, seeded_app, plant_overlay, server_secret):
        plant_overlay({"ai": {"api_key": "${ANTHROPIC_API_KEY}"}, "instance": {"subtitle": "${JWT_SECRET_KEY}"}})

        resp = seeded_app["client"].post(
            "/api/admin/server-config",
            json={"sections": {"ai": {"api_key": "rotated-literal-key"}, "instance": {"subtitle": "Plain"}}},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text

        from src.db import get_system_db

        conn = get_system_db()
        try:
            row = conn.execute(
                "SELECT params FROM audit_log WHERE action = 'instance_config.update' ORDER BY timestamp DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
        assert row is not None
        params = row[0] if isinstance(row[0], str) else json.dumps(row[0])
        assert ANTHROPIC_VALUE not in params
        assert server_secret not in params
        assert "instance.subtitle" in params
