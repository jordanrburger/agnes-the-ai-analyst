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
