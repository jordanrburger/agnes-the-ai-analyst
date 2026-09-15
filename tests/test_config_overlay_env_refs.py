"""`${VAR}` references in the admin-writable instance.yaml overlay.

The static ``CONFIG_DIR/instance.yaml`` resolves every reference. An overlay
reference (``STATE_DIR/instance.yaml``, written through the admin API)
resolves only in a credential field inside a section other than
``connectors``, and only for an env var on the overlay allowlist
(``AGNES_CONFIG_OVERLAY_ENV_REFS``); anything else stays the literal text.
"""

from __future__ import annotations

import logging
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

ALLOWED_VALUE = "allowed-reference-value-4f1c"
REFUSED_VALUE = "refused-reference-value-9b7e"


@pytest.fixture(autouse=True)
def _no_operator_override(monkeypatch):
    monkeypatch.delenv("AGNES_CONFIG_OVERLAY_ENV_REFS", raising=False)


def _write_overlay(data_dir: Path, payload: dict) -> None:
    overlay_path = data_dir / "state" / "instance.yaml"
    overlay_path.parent.mkdir(parents=True, exist_ok=True)
    overlay_path.write_text(yaml.dump(payload))


class TestOverlayEnvRefAllowlist:
    @pytest.mark.parametrize(
        "name",
        ["ANTHROPIC_API_KEY", "LLM_API_KEY", "OPENROUTER_API_KEY", "KEBOOLA_OAUTH_CLIENT_SECRET"],
    )
    def test_default_allows_the_references_agnes_writes_or_recommends(self, name):
        from src.orchestrator_security import is_config_overlay_env_ref_allowed

        assert is_config_overlay_env_ref_allowed(name) is True

    @pytest.mark.parametrize(
        "name",
        [
            "JWT_SECRET_KEY",
            "SESSION_SECRET",
            "AGNES_VAULT_KEY",
            "POSTGRES_PASSWORD",
            "DATABASE_URL",
            "SCHEDULER_API_TOKEN",
            "KAI_HOST_JWT_SECRET",
            "GOOGLE_CLIENT_SECRET",
            "FAKE_BOOTSTRAP_SECRET",
        ],
    )
    def test_server_secrets_are_refused_by_default(self, name):
        from src.orchestrator_security import is_config_overlay_env_ref_allowed

        assert is_config_overlay_env_ref_allowed(name) is False

    def test_operator_override_replaces_the_default(self, monkeypatch):
        from src.orchestrator_security import is_config_overlay_env_ref_allowed

        monkeypatch.setenv("AGNES_CONFIG_OVERLAY_ENV_REFS", "MY_LITELLM_KEY")

        assert is_config_overlay_env_ref_allowed("MY_LITELLM_KEY") is True
        assert is_config_overlay_env_ref_allowed("ANTHROPIC_API_KEY") is False

    @pytest.mark.parametrize(
        "name",
        [
            "KEBOOLA_STORAGE_TOKEN",
            "SNOWFLAKE_PASSWORD",
            "SHAREPOINT_CERT_PRIVATE_KEY",
            "AGNES_ANONYMIZATION_HMAC_KEY",
            "AGNES_ANONYMIZATION_LLM_API_KEY",
            "GITHUB_TOKEN",
        ],
    )
    def test_a_name_owned_by_another_consumer_class_is_refused_even_when_listed(self, monkeypatch, name):
        from src.orchestrator_security import is_config_overlay_env_ref_allowed

        monkeypatch.setenv("AGNES_CONFIG_OVERLAY_ENV_REFS", f"ANTHROPIC_API_KEY,{name}")

        assert is_config_overlay_env_ref_allowed(name) is False
        assert is_config_overlay_env_ref_allowed("ANTHROPIC_API_KEY") is True

    @pytest.mark.parametrize("name", ["anthropic_api_key", "NOT A NAME", "1BAD", "FOO:-bar"])
    def test_structurally_invalid_name_is_refused_even_when_listed(self, monkeypatch, name):
        from src.orchestrator_security import is_config_overlay_env_ref_allowed

        monkeypatch.setenv("AGNES_CONFIG_OVERLAY_ENV_REFS", name)

        assert is_config_overlay_env_ref_allowed(name) is False


class TestResolveOverlayEnvRefs:
    @pytest.fixture(autouse=True)
    def _env(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", ALLOWED_VALUE)
        monkeypatch.setenv("KEBOOLA_OAUTH_CLIENT_SECRET", ALLOWED_VALUE)
        monkeypatch.setenv("FAKE_BOOTSTRAP_SECRET", REFUSED_VALUE)

    def test_credential_fields_resolve_allowlisted_references(self):
        from app.config_env_refs import resolve_overlay_env_refs

        out = resolve_overlay_env_refs(
            {
                "ai": {"api_key": "${ANTHROPIC_API_KEY}"},
                "auth": {"keboola": {"client_secret": "${KEBOOLA_OAUTH_CLIENT_SECRET}"}},
            }
        )

        assert out["ai"]["api_key"] == ALLOWED_VALUE
        assert out["auth"]["keboola"]["client_secret"] == ALLOWED_VALUE

    @pytest.mark.parametrize(
        "overlay",
        [
            pytest.param({"instance": {"subtitle": "${FAKE_BOOTSTRAP_SECRET}"}}, id="plain-field-unlisted-name"),
            pytest.param({"instance": {"subtitle": "${ANTHROPIC_API_KEY}"}}, id="plain-field-allowlisted-name"),
            pytest.param({"ai": {"api_key": "${FAKE_BOOTSTRAP_SECRET}"}}, id="credential-field-unlisted-name"),
            pytest.param(
                {"connectors": {"globals": {"AGNES_GWS_CLIENT_SECRET": "${ANTHROPIC_API_KEY}"}}},
                id="connectors-section",
            ),
            pytest.param({"data_source": {"keboola": {"token_env": "${ANTHROPIC_API_KEY}"}}}, id="env-name-slot"),
            pytest.param({"chat": {"max_session_tokens": "${ANTHROPIC_API_KEY}"}}, id="declared-numeric"),
            pytest.param({"mcp": {"allow_query_param_token": "${ANTHROPIC_API_KEY}"}}, id="declared-boolean"),
            pytest.param(
                {"auth": {"keboola": {"allow_token_header": "${ANTHROPIC_API_KEY}"}}},
                id="declared-boolean-nested",
            ),
            pytest.param({"api_key": "${ANTHROPIC_API_KEY}"}, id="outside-any-section"),
            pytest.param({"instance": {"links": ["${ANTHROPIC_API_KEY}"]}}, id="list-under-plain-field"),
        ],
    )
    def test_a_refused_reference_stays_the_literal_text(self, overlay):
        from app.config_env_refs import resolve_overlay_env_refs

        out = resolve_overlay_env_refs(overlay)

        assert out == overlay
        assert ALLOWED_VALUE not in repr(out)
        assert REFUSED_VALUE not in repr(out)

    def test_a_mixed_value_resolves_only_the_allowed_reference(self):
        from app.config_env_refs import resolve_overlay_env_refs

        out = resolve_overlay_env_refs({"ai": {"api_key": "${ANTHROPIC_API_KEY}|${FAKE_BOOTSTRAP_SECRET}"}})

        assert out["ai"]["api_key"] == ALLOWED_VALUE + "|${FAKE_BOOTSTRAP_SECRET}"

    def test_an_allowed_reference_to_an_unset_variable_collapses_to_empty(self, monkeypatch):
        from app.config_env_refs import resolve_overlay_env_refs

        monkeypatch.delenv("LLM_API_KEY", raising=False)

        assert resolve_overlay_env_refs({"ai": {"api_key": "${LLM_API_KEY}"}}) == {"ai": {"api_key": ""}}

    def test_non_string_leaves_pass_through(self):
        from app.config_env_refs import resolve_overlay_env_refs

        overlay = {"chat": {"concurrency_per_user": 3, "enabled": True, "nothing": None}}

        assert resolve_overlay_env_refs(overlay) == overlay

    def test_a_refusal_is_logged_by_path_and_name_never_by_value(self, caplog):
        from app.config_env_refs import resolve_overlay_env_refs

        with caplog.at_level(logging.WARNING, logger="app.config_env_refs"):
            resolve_overlay_env_refs({"instance": {"subtitle": "${FAKE_BOOTSTRAP_SECRET}"}})

        assert "instance.subtitle" in caplog.text
        assert "FAKE_BOOTSTRAP_SECRET" in caplog.text
        assert REFUSED_VALUE not in caplog.text


class TestRefusedEnvRefs:
    def test_lists_every_refused_reference_with_its_path(self):
        from app.config_env_refs import refused_env_refs

        refused = refused_env_refs(
            {
                "instance": {"subtitle": "${ANTHROPIC_API_KEY}"},
                "ai": {"api_key": "${ANTHROPIC_API_KEY}", "fallbacks": [{"api_key": "${JWT_SECRET_KEY}"}]},
            }
        )

        assert [(path, name) for path, name, _reason in refused] == [
            ("instance.subtitle", "ANTHROPIC_API_KEY"),
            ("ai.fallbacks[0].api_key", "JWT_SECRET_KEY"),
        ]
        assert all(reason for _path, _name, reason in refused)

    @pytest.mark.parametrize(
        "path, name",
        [
            (("ai", "api_key"), "ANTHROPIC_API_KEY"),
            (("ai", "api_key"), "LLM_API_KEY"),
            (("ai", "anthropic_api_key"), "ANTHROPIC_API_KEY"),
            (("auth", "keboola", "client_secret"), "KEBOOLA_OAUTH_CLIENT_SECRET"),
        ],
    )
    def test_the_references_agnes_seeds_and_recommends_are_honored(self, path, name):
        from app.config_env_refs import env_ref_refusal

        assert env_ref_refusal(path, name) is None


class TestCredentialSlotAgreesWithTheEditorMask:
    def test_the_loader_and_the_editor_share_one_pattern_list(self):
        from app import config_env_refs
        from app.api import admin

        assert admin._SECRET_KEY_PATTERNS is config_env_refs.SECRET_KEY_PATTERNS

    def test_every_credential_slot_is_a_field_the_editor_masks(self):
        from app.api import admin
        from app.config_env_refs import is_credential_slot
        from app.switches import SWITCHES

        def _names(fields: dict):
            for name, spec in fields.items():
                yield name
                if isinstance(spec.get("fields"), dict):
                    yield from _names(spec["fields"])

        candidates = {name for section in admin._KNOWN_FIELDS.values() for name in _names(section)}
        candidates |= {s.config_keys[-1] for s in SWITCHES if s.config_keys}
        candidates |= admin._declared_boolean_fields() | admin._declared_numeric_fields()

        unmasked_slots = sorted(
            name for name in candidates if is_credential_slot(name) and not admin._is_secret_key(name)
        )

        assert unmasked_slots == [], (
            "these fields accept an overlay env reference but GET /api/admin/server-config shows "
            f"them in clear: {unmasked_slots} — add them to app.config_env_refs' non-credential names"
        )


class TestLoaderAppliesTheOverlayPolicy:
    @pytest.fixture(autouse=True)
    def _reset(self):
        from app import instance_config as ic

        ic.reset_cache()
        yield
        ic.reset_cache()

    def test_a_server_secret_referenced_from_a_plain_field_is_served_as_the_literal(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("FAKE_BOOTSTRAP_SECRET", REFUSED_VALUE)
        _write_overlay(tmp_path, {"instance": {"subtitle": "${FAKE_BOOTSTRAP_SECRET}"}})

        with patch("config.loader.load_instance_config", return_value={}):
            from app.instance_config import get_instance_subtitle

            assert get_instance_subtitle() == "${FAKE_BOOTSTRAP_SECRET}"

    def test_an_allowlisted_secret_referenced_from_a_plain_field_is_served_as_the_literal(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("ANTHROPIC_API_KEY", ALLOWED_VALUE)
        _write_overlay(tmp_path, {"instance": {"copyright": "${ANTHROPIC_API_KEY}"}})

        with patch("config.loader.load_instance_config", return_value={}):
            from app.instance_config import get_value

            assert get_value("instance", "copyright") == "${ANTHROPIC_API_KEY}"

    def test_the_static_base_still_resolves_every_reference(self, tmp_path, monkeypatch):
        import config.loader as loader_mod

        static_dir = tmp_path / "static"
        static_dir.mkdir()
        (static_dir / "instance.yaml").write_text(yaml.dump({"instance": {"subtitle": "${FAKE_BOOTSTRAP_SECRET}"}}))
        monkeypatch.setattr(loader_mod, "CONFIG_DIR", static_dir)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("FAKE_BOOTSTRAP_SECRET", "operator-chosen-subtitle")

        from app.instance_config import get_instance_subtitle

        assert get_instance_subtitle() == "operator-chosen-subtitle"
