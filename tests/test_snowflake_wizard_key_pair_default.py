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


class TestSwitchingAuthModeRequiresTheNewCredential:
    """A connection has ONE storage slot, holding whichever credential the
    stored `auth_type` uses, and the API cannot say which kind is in it — so
    the wizard shows the same `has_secret` for both modes.

    Fine for a badge, not as a save-time guard: flipping the dropdown on a
    connection that already had a credential satisfied it with nothing typed,
    and the save then wrote `auth_type=key_pair` while the slot still held the
    PASSWORD — which the resolver hands to the key-pair path as a private key
    (and symmetrically the other way). Requiring the new credential on a
    switch keeps `auth_type` and the slot describing the same thing (Copilot
    on #2438's PR).
    """

    def test_the_stored_mode_is_remembered_from_the_row(self):
        src = _source()
        assert '_sfStoredAuthType = row ? sf.auth_type || "password" : null;' in src

    def test_the_guard_compares_it_against_the_selected_mode(self):
        src = _source()
        assert "const modeSwitched = _sfStoredAuthType !== null && _sfStoredAuthType !== authType;" in src

    def test_a_stored_credential_does_not_satisfy_the_other_mode(self):
        """`modeSwitched` must gate BOTH branches — one alone leaves the
        other direction of the switch open."""
        src = _source()
        start = src.index("const modeSwitched =")
        block = src[start : src.index("const config = {", start)]
        assert block.count("!modeSwitched &&") == 2

    def test_the_switch_error_says_what_is_actually_stored(self):
        """ "private key is required" on a connection that HAS a credential
        reads as a bug; naming what the slot holds is what makes the demand
        make sense."""
        src = _source()
        start = src.index("const modeSwitched =")
        block = src[start : src.index("const config = {", start)]
        assert "the stored credential is the private key" in block
        assert "the stored credential is the password" in block

    def test_a_new_connection_is_not_treated_as_a_switch(self):
        """No row means no stored credential under either mode, so the
        ordinary "required" path applies — `null`, not a mode string."""
        src = _source()
        assert "_sfStoredAuthType !== null" in src

    def test_a_successful_save_updates_the_stored_mode(self):
        """…or a second save in the same session would still read as a
        switch and demand a credential that is now stored."""
        src = _source()
        assert "_sfStoredAuthType = authType;" in src


class TestAFailedModeSwitchRollsAuthTypeBack:
    """The config PUT commits `auth_type` BEFORE either credential write, so
    on a mode switch any failure in between leaves the row saying one thing
    and the storage slot holding the other — and the resolver then parses a
    password as a PEM, or the reverse (Devin Review on the PR).

    Reordering cannot fix it, which is why this is a compensating write:
    credential-first would make a credential failure safe but move the
    breakage onto the config PUT, including the operator CANCELLING its 409
    blast-radius confirmation. The complete fix is one endpoint writing
    config and credential together — a design change, not this PR.
    """

    def test_a_rollback_helper_exists(self):
        assert "async function _rollbackSfAuthType(" in _source()

    def test_it_only_fires_on_a_mode_switch(self):
        """A within-mode rotation has nothing to roll back — `auth_type` did
        not change."""
        src = _source()
        assert "const rollbackTo = modeSwitched ? _sfStoredAuthType : null;" in src

    def test_every_credential_write_failure_rolls_back(self):
        """All three: the password write, the passphrase write, and the key
        write — a switch can fail at any of them."""
        src = _source()
        save = src[src.index("async function _saveSnowflakeAndContinue") : src.index("function openWizard")]
        assert save.count("await _rollbackSfAuthType(rollbackTo, config)") == 3

    def test_the_rollback_confirms_the_repoint(self):
        """`auth_type` is an identity leaf, so the guard 409s on exactly the
        change being restored unless the confirm flag rides along — and it is
        a BODY field on this route, not the DELETE's query param."""
        src = _source()
        block = src[
            src.index("async function _rollbackSfAuthType") : src.index("async function _saveSnowflakeAndContinue")
        ]
        assert "confirm_connection_change: true" in block
        assert "?confirm_connection_change=true" not in block

    def test_a_failed_rollback_is_reported_not_swallowed(self):
        """ "the mode is switched and the credential is the old one" is the
        state an operator must be told about explicitly."""
        src = _source()
        block = src[
            src.index("async function _rollbackSfAuthType") : src.index("async function _saveSnowflakeAndContinue")
        ]
        assert "will fail every" in block

    def test_the_rollback_never_throws_over_the_original_error(self):
        """The caller is already reporting a failure; a rollback that threw
        would replace that message with its own."""
        src = _source()
        block = src[
            src.index("async function _rollbackSfAuthType") : src.index("async function _saveSnowflakeAndContinue")
        ]
        assert "catch (e)" in block
        assert "throw" not in block
