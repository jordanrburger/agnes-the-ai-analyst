"""#2438: the "Add data source" wizard defaults a NEW Snowflake connection to
key-pair auth.

It defaulted to password. The User field on the same form is a service
account (``placeholder="service user name"``) and Snowflake is removing
single-factor password authentication for exactly that class of user, so the
default steered every new connection into the method that is going away and
an operator had to know to switch it.

Scope of the change, and the line these tests hold: this is a NEW-CONNECTION
default only. The RESOLVERS still read an absent ``auth_type`` as password
(``connectors/snowflake/settings.py``, ``src/connection_specs.py``), because
an existing row that omits it IS a password row — flipping that would be a
semantic change to live connections, not a default.

Source-text assertions, the same style as
``tests/test_snowflake_wizard_conn_error_banner.py`` — this repo has no
JS/template test runner.
"""

from __future__ import annotations

from tests._admin_data_sources_source import read_admin_data_sources_source


def _source() -> str:
    return read_admin_data_sources_source()


def _auth_select_block(src: str) -> str:
    start = src.index('<select id="ds-sf-auth-type"')
    return src[start : src.index("</select>", start)]


class TestWizardDefault:
    def test_the_native_select_defaults_to_key_pair(self):
        block = _auth_select_block(_source())
        assert '<option value="key_pair" selected>' in block
        assert '<option value="password" selected>' not in block

    def test_the_design_system_dropdown_agrees_with_it(self):
        """The visible control is the `ds.dropdown` beside the native select;
        a default set on only one of the two shows one method and submits the
        other."""
        src = _source()
        start = src.index("id='ds-sf-auth-type-dd'")
        block = src[start : src.index(") }}", start)]
        assert "selected='key_pair'" in block

    def test_the_key_pair_fields_are_the_visible_branch(self):
        """`_updateSfAuthUI` toggles these, but it runs on change/load — the
        markup's own initial state has to match the default or the form opens
        showing password fields with key_pair selected."""
        src = _source()
        assert '<div id="ds-sf-auth-password" hidden>' in src
        assert '<div id="ds-sf-auth-key">' in src

    def test_the_wizard_reset_selects_key_pair(self):
        """Re-opening the wizard for a second source must not fall back to
        the old default."""
        src = _source()
        assert 'document.getElementById("ds-sf-auth-type").value = "key_pair";' in src
        assert 'document.getElementById("ds-sf-auth-type").value = "password";' not in src


class TestPasswordBranchCarriesTheDeprecationHint:
    def test_the_hint_names_service_users_and_points_at_key_pair(self):
        src = _source()
        start = src.index('<div id="ds-sf-auth-password"')
        block = src[start : src.index('<div id="ds-sf-auth-key"', start)]
        assert "single-factor" in block
        assert "Key-pair" in block


class TestAnExistingRowKeepsItsOwnAuthType:
    def test_the_load_path_only_defaults_key_pair_when_there_is_no_row(self):
        """The regression this guards: defaulting the LOAD path to key_pair
        would misreport a live password connection — and rotating its
        credential from that form would store the password in the key slot."""
        src = _source()
        assert (
            'document.getElementById("ds-sf-auth-type").value = row ? sf.auth_type || "password" : "key_pair";' in src
        )


class TestResolverDefaultsAreUnchanged:
    def test_an_absent_auth_type_still_resolves_as_password(self):
        from src.connection_specs import validate_connection_config

        cfg = validate_connection_config(
            "snowflake",
            {"account": "xy12345", "user": "svc", "database": "DB", "warehouse": "WH"},
        )
        assert cfg["auth_type"] == "password"

    def test_the_row_resolver_agrees(self, tmp_path, monkeypatch):
        from cryptography.fernet import Fernet

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("SNOWFLAKE_PASSWORD", "pw")

        from connectors.snowflake.settings import resolve_snowflake_settings

        settings = resolve_snowflake_settings(
            {
                "id": "sf-legacy",
                "config": {"account": "a", "user": "u", "database": "d", "warehouse": "w"},
            }
        )
        assert settings["auth_type"] == "password"
        assert settings["password"] == "pw"
