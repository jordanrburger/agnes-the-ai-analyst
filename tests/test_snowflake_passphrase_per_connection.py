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
