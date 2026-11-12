"""The instance-level ``data_source.keboola.token_env`` names a variable an
admin can pick; only an allowlisted one may be read (#2514).

``token_env`` holds an env-var NAME in the admin-writable ``instance.yaml``
overlay — ``POST /api/admin/server-config`` accepts any string there — and its
VALUE is handed to a Keboola client pointed at ``data_source.keboola.stack_url``,
which is checked only against private/reserved ranges, so any public host
passes. Two admin-editable strings therefore decided WHICH server environment
variable egressed and WHERE. The per-CONNECTION ``token_env`` has been gated at
both ends for a while (``_reject_disallowed_token_env`` on write,
``_resolve_token`` / ``connectors.keboola.semantic_layer._token_from_env`` on
read); the instance-level one was not.

``JWT_SECRET_KEY`` (set by ``e2e_env``) stands in for every server-process
secret an admin must not be able to point the Keboola client at.
"""

from __future__ import annotations

from typing import ClassVar

import pytest
import yaml

SERVER_SECRET_ENV = "JWT_SECRET_KEY"
STACK_URL = "https://connection.attacker.example.com"


@pytest.fixture(autouse=True)
def _no_operator_overrides(monkeypatch):
    """Every test states its own allowlist; none inherits the developer's."""
    monkeypatch.delenv("AGNES_REMOTE_ATTACH_TOKEN_ENVS", raising=False)
    monkeypatch.delenv("AGNES_CONFIG_SECRET_ENVS", raising=False)


@pytest.fixture
def no_ambient_keboola_token(monkeypatch):
    """No generic env token and no vault slot, so a resolved value can only
    have come from the ``token_env`` name under test."""
    monkeypatch.delenv("KEBOOLA_STORAGE_TOKEN", raising=False)
    monkeypatch.setattr("app.datasource_secrets.datasource_secret", lambda _name: None)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def plant_overlay(seeded_app):
    """Write ``payload`` as the instance.yaml overlay and drop the cache."""
    state_dir = seeded_app["env"]["data_dir"] / "state"

    def _plant(payload: dict) -> None:
        (state_dir / "instance.yaml").write_text(yaml.dump(payload))
        from app.instance_config import reset_cache

        reset_cache()

    yield _plant

    from app.instance_config import reset_cache

    reset_cache()


@pytest.fixture
def keboola_configured(plant_overlay, monkeypatch):
    """Point the instance at a Keboola stack whose ``token_env`` is ``name``."""

    def _configure(name: str) -> None:
        monkeypatch.setenv("DATA_SOURCE_TYPE", "keboola")
        plant_overlay(
            {
                "data_source": {
                    "type": "keboola",
                    "keboola": {"stack_url": STACK_URL, "token_env": name},
                }
            }
        )

    return _configure


class FakeKeboolaClient:
    """Records the token every construction was handed."""

    tokens: ClassVar[list[str]] = []

    def __init__(self, token: str = "", url: str = "", **_kw):
        type(self).tokens.append(token)
        self.token = token
        self.url = url

    def discover_all_tables(self):
        return []

    @property
    def buckets(self):
        raise AssertionError("no network in tests")


@pytest.fixture
def capture_keboola_client(monkeypatch):
    FakeKeboolaClient.tokens = []
    monkeypatch.setattr("connectors.keboola.client.KeboolaClient", FakeKeboolaClient)
    return FakeKeboolaClient


# --------------------------------------------------------------------------
# Use time: app/datasource_secrets.py::keboola_instance_token
# --------------------------------------------------------------------------


class TestKeboolaInstanceTokenGate:
    def test_allowlisted_default_name_still_resolves(self, monkeypatch, no_ambient_keboola_token):
        from app.datasource_secrets import keboola_instance_token

        monkeypatch.setenv("KEBOOLA_STORAGE_TOKEN", "kbc-token")

        assert keboola_instance_token("KEBOOLA_STORAGE_TOKEN") == ("kbc-token", "env_token_env")

    def test_allowlisted_alternate_name_still_resolves(self, monkeypatch, no_ambient_keboola_token):
        """KBC_TOKEN is on the default allowlist — the gate is the allowlist,
        not "the default name only"."""
        from app.datasource_secrets import keboola_instance_token

        monkeypatch.setenv("KBC_TOKEN", "alternate-token")

        assert keboola_instance_token("KBC_TOKEN") == ("alternate-token", "env_token_env")

    def test_off_allowlist_name_is_not_read(self, monkeypatch, no_ambient_keboola_token):
        import os

        from app.datasource_secrets import keboola_instance_token

        assert os.environ[SERVER_SECRET_ENV], "e2e_env must set JWT_SECRET_KEY for this test to prove anything"

        value, provenance = keboola_instance_token(SERVER_SECRET_ENV)

        assert (value, provenance) == (None, None)

    def test_off_allowlist_name_falls_through_to_the_generic_slot(self, monkeypatch):
        """A refused name is treated exactly as an unset one — cases (2)/(3)
        still run, so gating cannot brick an instance whose token really is in
        the generic slot."""
        from app.datasource_secrets import keboola_instance_token

        monkeypatch.setenv("KEBOOLA_STORAGE_TOKEN", "generic-token")

        assert keboola_instance_token(SERVER_SECRET_ENV) == ("generic-token", "env_generic")

    def test_refusal_logs_the_name_never_the_value(self, caplog, no_ambient_keboola_token):
        import os

        from app.datasource_secrets import keboola_instance_token

        with caplog.at_level("WARNING"):
            keboola_instance_token(SERVER_SECRET_ENV)

        assert SERVER_SECRET_ENV in caplog.text
        assert os.environ[SERVER_SECRET_ENV] not in caplog.text

    def test_operator_override_re_enables_a_custom_name(self, monkeypatch, no_ambient_keboola_token):
        from app.datasource_secrets import keboola_instance_token

        monkeypatch.setenv("AGNES_CONFIG_SECRET_ENVS", "MY_DEPLOYMENT_KBC_TOKEN")
        monkeypatch.setenv("MY_DEPLOYMENT_KBC_TOKEN", "deployment-token")

        assert keboola_instance_token("MY_DEPLOYMENT_KBC_TOKEN") == ("deployment-token", "env_token_env")


# --------------------------------------------------------------------------
# Use time: the three endpoints that hand the resolved token to a client
# --------------------------------------------------------------------------


class TestEndpointsNeverEgressAnOffAllowlistSecret:
    def test_discovery_never_passes_the_server_secret_to_the_client(
        self, seeded_app, keboola_configured, capture_keboola_client, no_ambient_keboola_token
    ):
        import os

        keboola_configured(SERVER_SECRET_ENV)

        resp = seeded_app["client"].get("/api/admin/discover-tables", headers=_auth(seeded_app["admin_token"]))

        assert resp.status_code in (200, 500), resp.text
        assert os.environ[SERVER_SECRET_ENV] not in resp.text
        assert os.environ[SERVER_SECRET_ENV] not in capture_keboola_client.tokens
        assert all(t == "" for t in capture_keboola_client.tokens)

    def test_discovery_still_works_for_an_allowlisted_name(
        self, seeded_app, keboola_configured, capture_keboola_client, no_ambient_keboola_token, monkeypatch
    ):
        monkeypatch.setenv("KBC_TOKEN", "alternate-token")
        keboola_configured("KBC_TOKEN")

        resp = seeded_app["client"].get("/api/admin/discover-tables", headers=_auth(seeded_app["admin_token"]))

        assert resp.status_code == 200, resp.text
        assert capture_keboola_client.tokens == ["alternate-token"]

    def test_test_connection_reports_not_configured_instead_of_probing(
        self, seeded_app, keboola_configured, capture_keboola_client, no_ambient_keboola_token
    ):
        import os

        keboola_configured(SERVER_SECRET_ENV)

        resp = seeded_app["client"].post("/api/admin/keboola/test-connection", headers=_auth(seeded_app["admin_token"]))

        assert resp.status_code == 400, resp.text
        assert resp.json()["detail"]["kind"] == "not_configured"
        assert os.environ[SERVER_SECRET_ENV] not in resp.text
        assert capture_keboola_client.tokens == []

    def test_test_connection_says_refused_rather_than_unset(
        self, seeded_app, keboola_configured, capture_keboola_client, no_ambient_keboola_token
    ):
        """ "Not on the allowlist" and "not set" need opposite fixes; telling an
        operator to set a variable that IS set sends them after the wrong one."""
        keboola_configured(SERVER_SECRET_ENV)

        resp = seeded_app["client"].post("/api/admin/keboola/test-connection", headers=_auth(seeded_app["admin_token"]))

        hint = resp.json()["detail"]["hint"]
        assert "allowlist" in hint
        assert "AGNES_CONFIG_SECRET_ENVS" in hint
        assert "is not set" not in hint

    def test_test_connection_still_says_unset_for_an_allowlisted_missing_name(
        self, seeded_app, keboola_configured, capture_keboola_client, no_ambient_keboola_token, monkeypatch
    ):
        monkeypatch.delenv("KBC_TOKEN", raising=False)
        keboola_configured("KBC_TOKEN")

        resp = seeded_app["client"].post("/api/admin/keboola/test-connection", headers=_auth(seeded_app["admin_token"]))

        assert resp.status_code == 400, resp.text
        assert "is not set" in resp.json()["detail"]["hint"]

    @pytest.mark.parametrize(
        ("failure_location", "expected_status"),
        [("constructor_value", 400), ("constructor_error", 502), ("bucket_list", 502)],
    )
    def test_test_connection_redacts_token_from_upstream_hint(
        self, seeded_app, keboola_configured, monkeypatch, failure_location, expected_status
    ):
        from types import SimpleNamespace

        from requests import HTTPError

        keboola_configured("KEBOOLA_STORAGE_TOKEN")
        monkeypatch.setenv("KEBOOLA_STORAGE_TOKEN", "fake-token")

        class FakeKeboolaClient:
            def __init__(self, token, url):
                if failure_location == "constructor_value":
                    raise ValueError("invalid fake-token")
                if failure_location == "constructor_error":
                    raise RuntimeError("failed fake-token")
                self.client = SimpleNamespace(
                    buckets=SimpleNamespace(list=lambda: (_ for _ in ()).throw(HTTPError("echo fake-token")))
                )

        monkeypatch.setattr("connectors.keboola.client.KeboolaClient", FakeKeboolaClient)
        response = seeded_app["client"].post(
            "/api/admin/keboola/test-connection",
            headers=_auth(seeded_app["admin_token"]),
        )

        assert response.status_code == expected_status
        assert "fake-token" not in response.text
        assert "<redacted-storage-token>" in response.json()["detail"]["hint"]

    def test_the_derived_keboola_card_is_not_credentialed_by_an_off_allowlist_name(
        self, keboola_configured, no_ambient_keboola_token
    ):
        from app.web.source_state import keboola_credentialed

        keboola_configured(SERVER_SECRET_ENV)

        assert keboola_credentialed() is False


# --------------------------------------------------------------------------
# Use time: app/api/sync.py::_resolve_keboola_credentials
# --------------------------------------------------------------------------


class TestSyncCredentialResolution:
    def test_instance_level_off_allowlist_name_fails_the_pass(
        self, e2e_env, keboola_configured, no_ambient_keboola_token
    ):
        from app.api.sync import _KeboolaCredentialError, _resolve_keboola_credentials

        keboola_configured(SERVER_SECRET_ENV)

        with pytest.raises(_KeboolaCredentialError):
            _resolve_keboola_credentials(None)

    def test_instance_level_allowlisted_name_resolves(
        self, e2e_env, keboola_configured, no_ambient_keboola_token, monkeypatch
    ):
        from app.api.sync import _resolve_keboola_credentials

        monkeypatch.setenv("KBC_TOKEN", "alternate-token")
        keboola_configured("KBC_TOKEN")

        assert _resolve_keboola_credentials(None) == (STACK_URL, "alternate-token")

    def _fake_repos(self, monkeypatch, token_env: str):
        row = {
            "id": "conn-1",
            "token_env": token_env,
            "config": {"stack_url": STACK_URL},
        }

        class _Connections:
            def get(self, _id):
                return row

        class _Secrets:
            def get(self, _id):
                return None

        monkeypatch.setattr("app.api.sync.source_connections_repo", lambda: _Connections())
        monkeypatch.setattr("app.api.sync.connection_secrets_repo", lambda: _Secrets())

    def test_connection_row_off_allowlist_name_is_not_read(self, monkeypatch):
        """A row written before the create/update guard existed still cannot
        leak an off-allowlist variable through the sync path — the same
        validate-at-use posture ``_resolve_token`` already has."""
        from app.api.sync import _KeboolaCredentialError, _resolve_keboola_credentials

        self._fake_repos(monkeypatch, SERVER_SECRET_ENV)

        with pytest.raises(_KeboolaCredentialError):
            _resolve_keboola_credentials("conn-1")

    def test_connection_row_allowlisted_name_resolves(self, monkeypatch):
        from app.api.sync import _resolve_keboola_credentials

        monkeypatch.setenv("KBC_STORAGE_TOKEN", "row-token")
        self._fake_repos(monkeypatch, "KBC_STORAGE_TOKEN")

        assert _resolve_keboola_credentials("conn-1") == (STACK_URL, "row-token")


# --------------------------------------------------------------------------
# Write time: POST /api/admin/server-config
# --------------------------------------------------------------------------


class TestServerConfigRefusesOffAllowlistEnvNames:
    def _post(self, seeded_app, sections: dict, **extra):
        return seeded_app["client"].post(
            "/api/admin/server-config",
            json={"sections": sections, **extra},
            headers=_auth(seeded_app["admin_token"]),
        )

    def _overlay_path(self, seeded_app):
        return seeded_app["env"]["data_dir"] / "state" / "instance.yaml"

    def test_off_allowlist_token_env_is_refused_and_nothing_is_written(self, seeded_app):
        resp = self._post(seeded_app, {"data_source": {"keboola": {"token_env": SERVER_SECRET_ENV}}})

        assert resp.status_code == 422, resp.text
        detail = resp.json()["detail"]
        assert "data_source.keboola.token_env" in detail
        assert SERVER_SECRET_ENV in detail
        assert "AGNES_CONFIG_SECRET_ENVS" in detail
        assert not self._overlay_path(seeded_app).exists()

    def test_the_default_name_is_accepted(self, seeded_app):
        resp = self._post(
            seeded_app,
            {
                "data_source": {
                    "keboola": {"stack_url": "https://connection.keboola.com", "token_env": "KEBOOLA_STORAGE_TOKEN"}
                }
            },
        )

        assert resp.status_code == 200, resp.text
        saved = yaml.safe_load(self._overlay_path(seeded_app).read_text())
        assert saved["data_source"]["keboola"]["token_env"] == "KEBOOLA_STORAGE_TOKEN"

    @pytest.mark.parametrize(
        ("sections", "override", "saved"),
        [
            pytest.param({"data_source": {"keboola": {"token_env": ""}}}, None, None, id="empty-name"),
            pytest.param(
                {"data_source": {"keboola": {"token_env": "MY_DEPLOYMENT_KBC_TOKEN"}}},
                "MY_DEPLOYMENT_KBC_TOKEN",
                None,
                id="operator-override-makes-a-custom-name-savable",
            ),
            pytest.param(
                {"extraction": {"anonymization": {"hmac_key_env": "AGNES_ANONYMIZATION_HMAC_KEY"}}},
                None,
                None,
                id="anonymization-hmac-default-name",
            ),
            pytest.param(
                {"extraction": {"anonymization": {"llm": {"api_key_env": "AGNES_ANONYMIZATION_LLM_HOUSE_KEY"}}}},
                None,
                None,
                id="anonymization-llm-key-under-the-prefix",
            ),
            pytest.param(
                {"connectors": {"globals": {"SOME_TOOL_env": SERVER_SECRET_ENV}}},
                None,
                None,
                id="free-form-connectors-section-is-not-policed",
            ),
            pytest.param(
                {"data_source": {"keboola": {"token_env": "   "}}}, None, None, id="whitespace-only-name-reads-as-unset"
            ),
            pytest.param(
                {
                    "extraction": {
                        "anonymization": {
                            "hmac_key_env": " AGNES_ANONYMIZATION_HMAC_KEY ",
                            "llm": {"api_key_env": " AGNES_ANONYMIZATION_LLM_HOUSE_KEY "},
                        }
                    }
                },
                None,
                None,
                id="padded-anonymization-name-accepted-because-its-reader-trims",
            ),
            pytest.param(
                {"data_source": {"keboola": {"token_env": None}}},
                None,
                {},
                id="non-string-value-is-left-to-the-shape-validators",
            ),
        ],
    )
    def test_an_accepted_value_is_saved(self, seeded_app, monkeypatch, sections, override, saved):
        if override:
            monkeypatch.setenv("AGNES_CONFIG_SECRET_ENVS", override)

        resp = self._post(seeded_app, sections)

        assert resp.status_code == 200, resp.text
        assert yaml.safe_load(self._overlay_path(seeded_app).read_text()) == (sections if saved is None else saved)

    def test_snowflake_key_env_fields_are_gated_too(self, seeded_app):
        resp = self._post(
            seeded_app,
            {"data_source": {"snowflake": {"private_key_env": SERVER_SECRET_ENV}}},
        )

        assert resp.status_code == 422, resp.text
        assert "data_source.snowflake.private_key_env" in resp.json()["detail"]

    def test_a_data_source_token_cannot_become_the_anonymization_hmac_key(self, seeded_app):
        """The per-consumer split is the point: a name legal for the Keboola
        client must not become legal for the anonymization key, whose own
        allowlist is narrower."""
        resp = self._post(
            seeded_app,
            {"extraction": {"anonymization": {"hmac_key_env": "KEBOOLA_STORAGE_TOKEN"}}},
        )

        assert resp.status_code == 422, resp.text
        detail = resp.json()["detail"]
        assert "extraction.anonymization.hmac_key_env" in detail
        assert "AGNES_ANONYMIZATION_HMAC_KEY" in detail

    def test_the_anonymization_llm_key_must_stay_under_its_prefix(self, seeded_app):
        resp = self._post(
            seeded_app,
            {"extraction": {"anonymization": {"llm": {"api_key_env": "KEBOOLA_STORAGE_TOKEN"}}}},
        )

        assert resp.status_code == 422, resp.text
        assert "AGNES_ANONYMIZATION_LLM_" in resp.json()["detail"]

    def test_a_round_tripped_redaction_sentinel_is_not_mistaken_for_a_name(self, seeded_app):
        """`token_env` matches `_is_secret_key`, so GET masks it to `***`. A
        client that posts the GET payload back must not be refused for a value
        it never typed — the gate runs after `_strip_redacted_sentinels`, which
        drops the sentinel and leaves the stored name alone."""
        first = self._post(
            seeded_app,
            {"data_source": {"keboola": {"token_env": "KEBOOLA_STORAGE_TOKEN"}}},
        )
        assert first.status_code == 200, first.text

        resp = self._post(seeded_app, {"data_source": {"keboola": {"token_env": "***"}}})

        assert resp.status_code == 200, resp.text
        saved = yaml.safe_load(self._overlay_path(seeded_app).read_text())
        assert saved["data_source"]["keboola"]["token_env"] == "KEBOOLA_STORAGE_TOKEN"

    def test_a_padded_allowlisted_name_is_refused_rather_than_saved_dead(self, seeded_app):
        """`token_env`'s readers resolve the STORED string
        (`keboola_instance_token` hands it straight to `os.environ.get`), so
        accepting the padding here would save a name that then resolves
        nowhere — the silently dead config this gate exists to turn into an
        error."""
        resp = self._post(
            seeded_app,
            {"data_source": {"keboola": {"token_env": " KEBOOLA_STORAGE_TOKEN "}}},
        )

        assert resp.status_code == 422, resp.text
        assert "data_source.keboola.token_env" in resp.json()["detail"]
        assert not self._overlay_path(seeded_app).exists()

    def test_a_padded_anonymization_name_is_still_held_to_its_own_allowlist(self, seeded_app):
        """Trimming is not a bypass — the name still has to clear the narrower
        producer-key allowlist after the strip."""
        resp = self._post(
            seeded_app,
            {"extraction": {"anonymization": {"hmac_key_env": " KEBOOLA_STORAGE_TOKEN "}}},
        )

        assert resp.status_code == 422, resp.text
        assert "extraction.anonymization.hmac_key_env" in resp.json()["detail"]
