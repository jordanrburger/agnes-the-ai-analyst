"""#2438: a Snowflake key-pair passphrase is per CONNECTION, not per instance.

The private key itself was always per-connection (the row's own ``storage``
vault slot), but the passphrase went to the single instance-global
``SNOWFLAKE_PRIVATE_KEY_PASSPHRASE`` datasource secret. Two key-pair
connections with differently-encrypted keys therefore shared one passphrase:
saving the second overwrote the first's, and the first connection then failed
to decrypt its key at attach time with nothing warning anyone — the symptom
arrived later as a sync/query PEM error.

The fix is a third per-connection vault slot (``kind="passphrase"``, vault key
``"{id}:passphrase"`` — the same synthetic-key trick ``kind="master"`` uses),
read by ``connectors.snowflake.settings._resolve_row_passphrase``. The named
secret stays as the fallback, so a row saved before the slot existed — or an
instance that sets the passphrase in the ENVIRONMENT — resolves unchanged.

A per-connection ENV NAME (the shape the issue first proposed) could not have
worked: the name would have to clear ``is_config_secret_env_allowed``,
``_reject_disallowed_config_token_envs`` and ``DATA_SOURCE_SECRET_NAMES``,
all exact-membership allowlists by design. ``test_a_suffixed_env_name_is_
still_refused`` pins that, so a later change cannot quietly reintroduce the
suffix approach believing it works.
"""

from __future__ import annotations

import pytest


@pytest.fixture
def sf_env(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("SNOWFLAKE_PASSWORD", raising=False)
    monkeypatch.delenv("SNOWFLAKE_PRIVATE_KEY", raising=False)
    monkeypatch.delenv("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE", raising=False)
    yield


def _key_pair_row(conn_id: str, *, is_default: bool = False) -> None:
    from src.repositories import connection_secrets_repo, source_connections_repo

    source_connections_repo().create(
        id=conn_id,
        name=conn_id,
        source_type="snowflake",
        config={
            "account": "acme",
            "user": "svc",
            "database": "DB",
            "warehouse": "WH",
            "auth_type": "key_pair",
        },
        is_default=is_default,
    )
    connection_secrets_repo().upsert(conn_id, f"-----BEGIN PRIVATE KEY-----\n{conn_id}\n-----END PRIVATE KEY-----")


def _resolve(conn_id: str) -> dict:
    from connectors.snowflake.settings import resolve_snowflake_settings
    from src.repositories import source_connections_repo

    return resolve_snowflake_settings(source_connections_repo().get(conn_id))


class TestPerConnectionSlot:
    def test_two_connections_keep_their_own_passphrases(self, sf_env):
        """The #2438 failure case, end to end: saving the second connection's
        passphrase must not touch the first one's."""
        from app.api.admin_source_connections import passphrase_secret_key
        from src.repositories import connection_secrets_repo

        _key_pair_row("sf-a", is_default=True)
        _key_pair_row("sf-b")
        connection_secrets_repo().upsert(passphrase_secret_key("sf-a"), "pass-a")
        connection_secrets_repo().upsert(passphrase_secret_key("sf-b"), "pass-b")

        assert _resolve("sf-a")["private_key_passphrase"] == "pass-a"
        assert _resolve("sf-b")["private_key_passphrase"] == "pass-b"

    def test_slot_wins_over_the_shared_named_secret(self, sf_env, monkeypatch):
        from app.api.admin_source_connections import passphrase_secret_key
        from src.repositories import connection_secrets_repo

        _key_pair_row("sf-a", is_default=True)
        connection_secrets_repo().upsert(passphrase_secret_key("sf-a"), "mine")
        monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE", "instance-wide")

        assert _resolve("sf-a")["private_key_passphrase"] == "mine"

    def test_named_secret_still_answers_a_row_with_no_slot(self, sf_env, monkeypatch):
        """The fallback is not deprecated: a row saved before the slot
        existed, or an instance that sets the passphrase in the environment,
        keeps resolving exactly as before."""
        _key_pair_row("sf-legacy", is_default=True)
        monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE", "shh")

        assert _resolve("sf-legacy")["private_key_passphrase"] == "shh"

    def test_the_storage_slot_is_never_read_as_the_passphrase(self, sf_env):
        """`_resolve_row_secret` falls back to the connection's own storage
        slot; the passphrase resolver must NOT — that slot holds the private
        key, and handing a PEM to the decrypt step is worse than an empty
        passphrase (which correctly reads as "key is not encrypted")."""
        _key_pair_row("sf-nopass", is_default=True)

        settings = _resolve("sf-nopass")
        assert "BEGIN PRIVATE KEY" in settings["private_key"]
        assert settings["private_key_passphrase"] == ""

    def test_a_suffixed_env_name_is_still_refused(self, sf_env, monkeypatch):
        """Why the fix is a vault slot and not a per-connection env name: the
        resolve-time allowlist is exact-membership, so a suffixed name reads
        as empty no matter what is stored under it."""
        from src.orchestrator_security import is_config_secret_env_allowed

        assert is_config_secret_env_allowed("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE") is True
        assert is_config_secret_env_allowed("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE_SF_A") is False

        _key_pair_row("sf-suffixed", is_default=True)
        from src.repositories import source_connections_repo

        row = source_connections_repo().get("sf-suffixed")
        row["config"]["private_key_passphrase_env"] = "SNOWFLAKE_PRIVATE_KEY_PASSPHRASE_SF_A"
        monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE_SF_A", "would-be-per-connection")

        from connectors.snowflake.settings import resolve_snowflake_settings

        assert resolve_snowflake_settings(row)["private_key_passphrase"] == ""


class TestTheRemoteAttachPathSeesTheSlot:
    """``resolve_snowflake_passphrase_for_token`` is the OTHER consumer, and
    the one this fix originally missed (Devin Review + Copilot on the PR).

    The remote-ATTACH replay path has only a ``_remote_attach`` row's
    ``token_env`` to go on — ``src/orchestrator.py``'s ``rebuild`` and
    ``src/db.py``'s re-attach both call it by name — and it used to
    re-resolve the passphrase through ``_resolve_secret``, which reads only
    the instance-global named secret. So a connection whose passphrase lives
    in its own slot got ``None`` on every re-attach and its encrypted key
    failed to decrypt: the exact #2438 breakage, moved to the ATTACH path.
    """

    def test_it_returns_the_slot_passphrase(self, sf_env):
        from app.api.admin_source_connections import passphrase_secret_key
        from connectors.snowflake.settings import (
            SF_PRIVATE_KEY_ENV,
            resolve_snowflake_passphrase_for_token,
        )
        from src.repositories import connection_secrets_repo

        _key_pair_row("sf-attach", is_default=True)
        connection_secrets_repo().upsert(passphrase_secret_key("sf-attach"), "slot-pass")

        assert resolve_snowflake_passphrase_for_token(SF_PRIVATE_KEY_ENV) == "slot-pass"

    def test_the_slot_wins_over_the_named_secret_here_too(self, sf_env, monkeypatch):
        from app.api.admin_source_connections import passphrase_secret_key
        from connectors.snowflake.settings import (
            SF_PRIVATE_KEY_ENV,
            resolve_snowflake_passphrase_for_token,
        )
        from src.repositories import connection_secrets_repo

        _key_pair_row("sf-attach", is_default=True)
        connection_secrets_repo().upsert(passphrase_secret_key("sf-attach"), "slot-pass")
        monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE", "instance-wide")

        assert resolve_snowflake_passphrase_for_token(SF_PRIVATE_KEY_ENV) == "slot-pass"

    def test_the_named_secret_still_answers_a_row_with_no_slot(self, sf_env, monkeypatch):
        from connectors.snowflake.settings import (
            SF_PRIVATE_KEY_ENV,
            resolve_snowflake_passphrase_for_token,
        )

        _key_pair_row("sf-attach", is_default=True)
        monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE", "shh")

        assert resolve_snowflake_passphrase_for_token(SF_PRIVATE_KEY_ENV) == "shh"

    def test_it_answers_none_with_no_passphrase_anywhere(self, sf_env):
        """An unencrypted key must get ``None``, not the empty string — that
        is what ``attach_snowflake`` reads as "no passphrase"."""
        from connectors.snowflake.settings import (
            SF_PRIVATE_KEY_ENV,
            resolve_snowflake_passphrase_for_token,
        )

        _key_pair_row("sf-attach", is_default=True)

        assert resolve_snowflake_passphrase_for_token(SF_PRIVATE_KEY_ENV) is None

    def test_a_custom_private_key_env_still_gates_the_lookup(self, sf_env):
        """The token_env match is what ties the passphrase to THIS key; a
        token_env naming some other key must not get this one's passphrase."""
        from app.api.admin_source_connections import passphrase_secret_key
        from connectors.snowflake.settings import resolve_snowflake_passphrase_for_token
        from src.repositories import connection_secrets_repo

        _key_pair_row("sf-attach", is_default=True)
        connection_secrets_repo().upsert(passphrase_secret_key("sf-attach"), "slot-pass")

        assert resolve_snowflake_passphrase_for_token("SOME_OTHER_KEY_ENV") is None

    def test_a_password_row_has_no_passphrase(self, sf_env, monkeypatch):
        from connectors.snowflake.settings import (
            SF_PRIVATE_KEY_ENV,
            resolve_snowflake_passphrase_for_token,
        )
        from src.repositories import connection_secrets_repo, source_connections_repo

        source_connections_repo().create(
            id="sf-pw",
            name="sf-pw",
            source_type="snowflake",
            config={"account": "a", "user": "u", "database": "d", "warehouse": "w"},
            is_default=True,
        )
        connection_secrets_repo().upsert("sf-pw", "pw")

        assert resolve_snowflake_passphrase_for_token(SF_PRIVATE_KEY_ENV) is None

    def test_no_token_env_is_none(self, sf_env):
        from connectors.snowflake.settings import resolve_snowflake_passphrase_for_token

        assert resolve_snowflake_passphrase_for_token("") is None


class TestTheAttachPathResolvesAWizardStoredCredential:
    """``resolve_snowflake_token_for_token_env`` — the other half of what the
    replay path needs, and the reason the passphrase fix above was previously
    unreachable in practice (Devin Review on the PR).

    ``src.orchestrator_security.resolve_remote_attach_token`` reads only the
    process environment and the instance-wide named-secret vault. A
    wizard-created connection keeps its credential in its OWN slot, so that
    resolver returned "" and the replay path's ``token_env … not resolvable,
    skipping`` guard dropped the ATTACH entirely — remote Snowflake rows
    returned nothing for password and key-pair alike, whatever the passphrase
    resolved to.
    """

    def test_the_generic_resolver_cannot_see_the_slot(self, sf_env):
        """The premise, pinned: if this ever starts working, the
        connector-side fallback below is redundant and should go."""
        from src.orchestrator_security import resolve_remote_attach_token

        _key_pair_row("sf-attach", is_default=True)

        assert resolve_remote_attach_token("SNOWFLAKE_PRIVATE_KEY") == ""

    def test_the_key_pair_private_key_resolves_from_the_slot(self, sf_env):
        from connectors.snowflake.settings import (
            SF_PRIVATE_KEY_ENV,
            resolve_snowflake_token_for_token_env,
        )

        _key_pair_row("sf-attach", is_default=True)

        assert "BEGIN PRIVATE KEY" in resolve_snowflake_token_for_token_env(SF_PRIVATE_KEY_ENV)

    def test_the_password_resolves_from_the_slot_too(self, sf_env):
        """Not a key-pair-only bug: a wizard-stored password was equally
        invisible to the replay path."""
        from connectors.snowflake.settings import SF_TOKEN_ENV, resolve_snowflake_token_for_token_env
        from src.repositories import connection_secrets_repo, source_connections_repo

        source_connections_repo().create(
            id="sf-pw",
            name="sf-pw",
            source_type="snowflake",
            config={"account": "a", "user": "u", "database": "d", "warehouse": "w"},
            is_default=True,
        )
        connection_secrets_repo().upsert("sf-pw", "row-password")

        assert resolve_snowflake_token_for_token_env(SF_TOKEN_ENV) == "row-password"

    def test_a_key_pair_row_does_not_answer_the_password_env(self, sf_env):
        """The token_env must still gate: a key-pair connection asked for
        SNOWFLAKE_PASSWORD has no password to give, and handing back the
        private key would ship the wrong credential."""
        from connectors.snowflake.settings import SF_TOKEN_ENV, resolve_snowflake_token_for_token_env

        _key_pair_row("sf-attach", is_default=True)

        assert resolve_snowflake_token_for_token_env(SF_TOKEN_ENV) == ""

    def test_an_unknown_token_env_gets_nothing(self, sf_env):
        from connectors.snowflake.settings import resolve_snowflake_token_for_token_env

        _key_pair_row("sf-attach", is_default=True)

        assert resolve_snowflake_token_for_token_env("SOME_OTHER_ENV") == ""

    def test_no_row_at_all_gets_nothing(self, sf_env):
        from connectors.snowflake.settings import (
            SF_PRIVATE_KEY_ENV,
            resolve_snowflake_token_for_token_env,
        )

        assert resolve_snowflake_token_for_token_env(SF_PRIVATE_KEY_ENV) == ""

    def test_no_token_env_gets_nothing(self, sf_env):
        from connectors.snowflake.settings import resolve_snowflake_token_for_token_env

        assert resolve_snowflake_token_for_token_env("") == ""

    def test_the_connection_slot_beats_the_shared_secret(self, sf_env, monkeypatch):
        """Precedence is a security property, not a preference (Devin Review
        on the PR, CWE-668).

        Resolving the shared secret first meant that on any instance which
        has one, a connection with its OWN credential ATTACHed with the
        SHARED one — so a connection could authenticate as something other
        than itself, and rotating its slot changed nothing until the shared
        secret was also cleared. It also made the ATTACH path the one
        consumer that disagreed: `_resolve_row_secret` and
        `_resolve_row_passphrase` are both slot-first.
        """
        from connectors.snowflake.settings import (
            SF_PRIVATE_KEY_ENV,
            resolve_snowflake_token_for_token_env,
        )

        _key_pair_row("sf-attach", is_default=True)
        monkeypatch.setenv(SF_PRIVATE_KEY_ENV, "-----BEGIN PRIVATE KEY-----\nSHARED\n-----END PRIVATE KEY-----")

        # The connector-side resolver reads the row, which is slot-first…
        assert "sf-attach" in resolve_snowflake_token_for_token_env(SF_PRIVATE_KEY_ENV)
        assert "SHARED" not in resolve_snowflake_token_for_token_env(SF_PRIVATE_KEY_ENV)
        # …while the generic one sees only the shared value, which is exactly
        # why the call sites must consult the connector first.
        from src.orchestrator_security import resolve_remote_attach_token

        assert "SHARED" in resolve_remote_attach_token(SF_PRIVATE_KEY_ENV)

    def test_both_attach_call_sites_try_the_slot_first(self):
        """The ordering pin. A slot-first resolver is worthless if a call
        site asks the shared secret first and takes a non-empty answer."""
        import pathlib as _p

        for path in ("src/orchestrator.py", "src/db.py"):
            src = _p.Path(path).read_text()
            connector = src.index("resolve_snowflake_token_for_token_env(token_env)")
            generic = src.index("resolve_remote_attach_token(token_env)")
            assert connector < generic, (
                f"{path} resolves the shared secret before the connection slot — a connection "
                "with its own credential would attach with the shared one"
            )

    def test_both_attach_call_sites_use_the_fallback(self):
        """Source-text pin: the rebuild path (src/orchestrator.py) and the
        query-time re-attach (src/db.py) must BOTH have it, or remote
        Snowflake works after a rebuild and breaks on the next fresh
        read-only connection."""
        import pathlib as _p

        for path in ("src/orchestrator.py", "src/db.py"):
            src = _p.Path(path).read_text()
            assert "resolve_snowflake_token_for_token_env" in src, f"{path} misses the fallback"
            # …and gated on the extension, so no other connector can be
            # handed a Snowflake connection's credential. (Ordering relative
            # to the generic resolver is owned by
            # `test_both_attach_call_sites_try_the_slot_first`.)
            idx = src.index("resolve_snowflake_token_for_token_env")
            guard = src.rindex("extension == SF_EXTENSION", 0, idx)
            assert guard < idx


class TestTheEmptyPassphraseState:
    """The slot's third state: present-but-empty = "this key is not
    encrypted", which does NOT fall back to the instance-wide secret.

    Without it, "unencrypted key" and "no per-connection setting" are the
    same absence, so rotating to an unencrypted key on an instance that
    still has the legacy global passphrase set handed that stale value to
    the new key and failed to load it (Devin Review on the PR).
    """

    def test_an_empty_slot_beats_the_global_fallback(self, sf_env, monkeypatch):
        from app.secrets_vault import passphrase_secret_key
        from src.repositories import connection_secrets_repo

        _key_pair_row("sf-rotated", is_default=True)
        connection_secrets_repo().upsert(passphrase_secret_key("sf-rotated"), "")
        monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE", "legacy-pass")

        assert _resolve("sf-rotated")["private_key_passphrase"] == ""

    def test_the_attach_path_agrees(self, sf_env, monkeypatch):
        from app.secrets_vault import passphrase_secret_key
        from connectors.snowflake.settings import (
            SF_PRIVATE_KEY_ENV,
            resolve_snowflake_passphrase_for_token,
        )
        from src.repositories import connection_secrets_repo

        _key_pair_row("sf-rotated", is_default=True)
        connection_secrets_repo().upsert(passphrase_secret_key("sf-rotated"), "")
        monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE", "legacy-pass")

        assert resolve_snowflake_passphrase_for_token(SF_PRIVATE_KEY_ENV) is None

    def test_deleting_the_slot_restores_the_fallback(self, sf_env, monkeypatch):
        """DELETE keeps its own meaning — "this connection has no opinion" —
        which is how an operator hands the decision back to the instance."""
        from app.secrets_vault import passphrase_secret_key
        from src.repositories import connection_secrets_repo

        _key_pair_row("sf-rotated", is_default=True)
        connection_secrets_repo().upsert(passphrase_secret_key("sf-rotated"), "")
        connection_secrets_repo().delete(passphrase_secret_key("sf-rotated"))
        monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE", "legacy-pass")

        assert _resolve("sf-rotated")["private_key_passphrase"] == "legacy-pass"


class TestTheReadFailurePath:
    """A failed slot read must not enable the shared fallback.

    Absence deliberately does (a legacy/env-configured instance), but a
    vault or DB error does not PROVE absence — and mapping both to "absent"
    meant a transient blip handed a connection's key the instance-wide
    passphrase, which plausibly belongs to a different key (Devin Review on
    the PR). Both outcomes fail the decrypt; only that one fails it silently.
    """

    def test_a_read_error_does_not_fall_back(self, sf_env, monkeypatch, caplog):
        import logging

        _key_pair_row("sf-broken", is_default=True)
        monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE", "legacy-pass")

        # Break the PASSPHRASE lookup only. Breaking
        # `connection_secrets_repo` outright would also fail the private-key
        # read, and the row would then resolve to None — a different code
        # path, and not the one under test.
        import app.secrets_vault as vault

        def _boom(_connection_id):
            raise RuntimeError("vault unavailable")

        monkeypatch.setattr(vault, "passphrase_secret_key", _boom)

        with caplog.at_level(logging.WARNING, logger="connectors.snowflake.settings"):
            settings = _resolve("sf-broken")

        assert settings is not None, "the private key must still resolve"
        assert "BEGIN PRIVATE KEY" in settings["private_key"]
        assert settings["private_key_passphrase"] == ""
        assert "could not read the key-pair passphrase slot" in caplog.text

    def test_a_confirmed_absence_still_falls_back(self, sf_env, monkeypatch):
        """The complement — the fallback is not disabled, only narrowed to
        the case that actually implies it."""
        _key_pair_row("sf-none", is_default=True)
        monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE", "legacy-pass")

        assert _resolve("sf-none")["private_key_passphrase"] == "legacy-pass"


class TestAnUndecryptableSlotIsNotAnAbsentOne:
    """`ConnectionSecretsRepository.get()` funnels through
    `decrypt_optional`, which returns None for an UNREADABLE ciphertext — a
    rotated AGNES_VAULT_KEY, or a value written under the ephemeral fallback
    before a restart — exactly as it does for a missing row.

    So `get() is None` conflated "this connection has no passphrase" with
    "it has one and we cannot read it", and the second fell through to the
    instance-wide secret: the very failure the earlier round's fix was meant
    to close, reached by a different path (Copilot on the PR). Presence now
    comes from `has()`.
    """

    def _corrupt_the_slot(self, conn_id: str) -> None:
        """Store a passphrase, then make it undecryptable by rotating the
        vault key — the realistic way this happens."""
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests, passphrase_secret_key
        from src.repositories import connection_secrets_repo

        connection_secrets_repo().upsert(passphrase_secret_key(conn_id), "real-pass")
        import os

        os.environ["AGNES_VAULT_KEY"] = Fernet.generate_key().decode()
        _reset_ephemeral_key_for_tests()

    def test_it_does_not_fall_back_to_the_shared_secret(self, sf_env, monkeypatch):
        from app.secrets_vault import passphrase_secret_key
        from src.repositories import connection_secrets_repo

        _key_pair_row("sf-corrupt", is_default=True)
        monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE", "legacy-pass")
        self._corrupt_the_slot("sf-corrupt")

        # The premise: the row is THERE, but unreadable.
        assert connection_secrets_repo().has(passphrase_secret_key("sf-corrupt")) is True
        assert connection_secrets_repo().get(passphrase_secret_key("sf-corrupt")) is None

        from connectors.snowflake.settings import _resolve_row_passphrase
        from src.repositories import source_connections_repo

        row = source_connections_repo().get("sf-corrupt")
        assert _resolve_row_passphrase(row, "SNOWFLAKE_PRIVATE_KEY_PASSPHRASE") == ""

    def test_the_attach_path_agrees(self, sf_env, monkeypatch):
        """Rotating the key makes EVERY slot on the row unreadable, including
        the private key, and a row whose key cannot be read resolves to no
        settings at all — a different path. So this puts the key in the
        environment (a documented, supported fallback) and leaves only the
        passphrase in the slot, which is the state the fix is about."""
        from connectors.snowflake.settings import (
            SF_PRIVATE_KEY_ENV,
            resolve_snowflake_passphrase_for_token,
        )

        _key_pair_row("sf-corrupt", is_default=True)
        monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE", "legacy-pass")
        self._corrupt_the_slot("sf-corrupt")
        monkeypatch.setenv(SF_PRIVATE_KEY_ENV, "-----BEGIN PRIVATE KEY-----\nenv\n-----END PRIVATE KEY-----")

        assert resolve_snowflake_passphrase_for_token(SF_PRIVATE_KEY_ENV) is None

    def test_a_genuinely_absent_slot_still_falls_back(self, sf_env, monkeypatch):
        """The distinction that makes the above meaningful — absence is
        still the one state that enables the fallback."""
        _key_pair_row("sf-none", is_default=True)
        monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE", "legacy-pass")

        assert _resolve("sf-none")["private_key_passphrase"] == "legacy-pass"
