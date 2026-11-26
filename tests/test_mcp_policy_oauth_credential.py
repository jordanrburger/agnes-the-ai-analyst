"""``enforce_per_user_credential``'s ``auth_method='oauth'`` branch
(2026-07-30 outbound MCP OAuth sources spec §4).

An oauth source has no ``mcp_user_secrets`` row at all — the fail-closed
check instead consults ``mcp_user_oauth_tokens`` and treats a
present-but-expired-and-unrefreshable row as missing, raising the SAME
``PerUserCredentialMissing`` (same remedy string) as the secret-backed
per_user path.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from cryptography.fernet import Fernet

pytest.importorskip("mcp", reason="mcp SDK not installed")

from app.api.mcp_policy import PerUserCredentialMissing, enforce_per_user_credential
from app.secrets_vault import _reset_ephemeral_key_for_tests
from src.duckdb_conn import _open_duckdb
from src.repositories.mcp_user_oauth_tokens import MCPUserOAuthTokenRepository


@pytest.fixture(autouse=True)
def _stable_vault_key(monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    yield
    _reset_ephemeral_key_for_tests()


def _oauth_conn():
    conn = _open_duckdb(":memory:")
    conn.execute(
        """CREATE TABLE mcp_user_oauth_tokens (
              source_id         VARCHAR NOT NULL,
              user_id           VARCHAR NOT NULL,
              access_token_enc  BLOB NOT NULL,
              refresh_token_enc BLOB,
              expires_at        TIMESTAMP,
              scopes            VARCHAR,
              created_at        TIMESTAMP NOT NULL DEFAULT current_timestamp,
              updated_at        TIMESTAMP NOT NULL DEFAULT current_timestamp,
              PRIMARY KEY (source_id, user_id)
           )"""
    )
    conn.execute(
        """CREATE TABLE mcp_source_oauth_clients (
              source_id                     VARCHAR PRIMARY KEY,
              issuer                        VARCHAR NOT NULL,
              client_id                     VARCHAR NOT NULL,
              client_secret_enc             BLOB,
              registration_access_token_enc BLOB,
              authorization_endpoint        VARCHAR NOT NULL,
              token_endpoint                VARCHAR NOT NULL,
              scopes                        VARCHAR,
              created_at                    TIMESTAMP NOT NULL DEFAULT current_timestamp,
              updated_at                    TIMESTAMP NOT NULL DEFAULT current_timestamp
           )"""
    )
    conn.execute(
        """CREATE TABLE mcp_user_secrets (
              source_id        VARCHAR NOT NULL,
              user_id          VARCHAR NOT NULL,
              secret_value_enc BLOB NOT NULL,
              created_at       TIMESTAMP NOT NULL DEFAULT current_timestamp,
              updated_at       TIMESTAMP NOT NULL DEFAULT current_timestamp,
              PRIMARY KEY (source_id, user_id)
           )"""
    )
    return conn


@pytest.fixture
def oauth_db(monkeypatch):
    conn = _oauth_conn()
    monkeypatch.setattr("src.repositories.get_system_db", lambda: conn)
    return conn


_SOURCE = {"id": "src_oauth1", "name": "oauth-src", "scope": "per_user", "auth_method": "oauth"}


def test_no_row_raises_missing(oauth_db):
    with pytest.raises(PerUserCredentialMissing):
        enforce_per_user_credential(_SOURCE, "user1")


def test_fresh_token_row_is_not_missing(oauth_db):
    MCPUserOAuthTokenRepository(oauth_db).upsert(
        "src_oauth1", "user1", "at-1", refresh_token="rt-1", expires_at=datetime.now(timezone.utc) + timedelta(hours=1)
    )
    assert enforce_per_user_credential(_SOURCE, "user1") is None


def test_non_expiring_row_is_not_missing(oauth_db):
    MCPUserOAuthTokenRepository(oauth_db).upsert("src_oauth1", "user1", "at-1", expires_at=None)
    assert enforce_per_user_credential(_SOURCE, "user1") is None


def _seed_client_row(conn, source_id="src_oauth1"):
    from src.repositories.mcp_source_oauth_clients import MCPSourceOAuthClientRepository

    MCPSourceOAuthClientRepository(conn).upsert(
        source_id,
        issuer="https://as.example.com",
        client_id="cid",
        authorization_endpoint="https://as.example.com/authorize",
        token_endpoint="https://as.example.com/token",
    )


def test_expired_with_refresh_token_and_client_row_is_not_missing(oauth_db):
    """Still refreshable at call time — not a dead end, so not 'missing'."""
    _seed_client_row(oauth_db)
    MCPUserOAuthTokenRepository(oauth_db).upsert(
        "src_oauth1",
        "user1",
        "at-1",
        refresh_token="rt-1",
        expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )
    assert enforce_per_user_credential(_SOURCE, "user1") is None


def test_expired_with_refresh_token_but_no_client_row_is_missing(oauth_db):
    """A refresh token with no OAuth client registration to refresh against
    is a dead end — the client would forward the stale token and surface an
    opaque upstream 401 instead of this remedy (Devin Review on #1124)."""
    MCPUserOAuthTokenRepository(oauth_db).upsert(
        "src_oauth1",
        "user1",
        "at-1",
        refresh_token="rt-1",
        expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )
    with pytest.raises(PerUserCredentialMissing):
        enforce_per_user_credential(_SOURCE, "user1")


def test_expired_without_refresh_token_is_missing(oauth_db):
    MCPUserOAuthTokenRepository(oauth_db).upsert(
        "src_oauth1",
        "user1",
        "at-1",
        refresh_token=None,
        expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )
    with pytest.raises(PerUserCredentialMissing):
        enforce_per_user_credential(_SOURCE, "user1")


def test_missing_row_raises_the_same_remedy_contract_as_secret_backed_sources(oauth_db, monkeypatch):
    import app.api.mcp_policy as policy

    monkeypatch.setattr(policy, "get_public_url", lambda: "https://agnes.example")
    secret_source = {"id": "src_secret1", "name": "secret-src", "scope": "per_user", "auth_method": "bearer"}
    with pytest.raises(PerUserCredentialMissing) as oauth_exc:
        enforce_per_user_credential(_SOURCE, "user1")
    with pytest.raises(PerUserCredentialMissing) as secret_exc:
        enforce_per_user_credential(secret_source, "user1")
    oauth_msg = str(oauth_exc.value).replace("oauth-src", "X").replace("src_oauth1", "Y")
    secret_msg = str(secret_exc.value).replace("secret-src", "X").replace("src_secret1", "Y")

    assert oauth_msg.split(". ")[0] == secret_msg.split(". ")[0] == "You are not connected to 'X'"
    assert "https://agnes.example/settings/connections?source=Y" in oauth_msg
    assert "https://agnes.example/settings/connections?source=Y" in secret_msg
    assert "token" not in oauth_msg and "sign in" in oauth_msg


def test_caller_less_path_is_noop_even_for_oauth(oauth_db):
    """Materialize path (no caller) never reaches oauth or vault lookups."""
    assert enforce_per_user_credential(_SOURCE, None) is None


def test_shared_scope_is_noop_even_with_oauth_auth_method(oauth_db):
    assert enforce_per_user_credential({**_SOURCE, "scope": "shared"}, "user1") is None


def test_rejected_sign_in_is_missing_until_a_new_sign_in(oauth_db, monkeypatch):
    class _Rejected(MCPUserOAuthTokenRepository):
        def get(self, source_id, user_id):
            row = super().get(source_id, user_id)
            return {**row, "rejected_at": datetime.now(timezone.utc)} if row else row

    monkeypatch.setattr("src.repositories.mcp_user_oauth_tokens_repo", lambda: _Rejected(oauth_db))
    _Rejected(oauth_db).upsert("src_oauth1", "user1", "at-1", expires_at=None)
    with pytest.raises(PerUserCredentialMissing):
        enforce_per_user_credential(_SOURCE, "user1")


def test_reconnect_href_is_the_one_settings_link():
    from app.api.mcp_policy import reconnect_href
    from app.services.per_user_connections import connection_fix_href

    assert reconnect_href("a b") == "/settings/connections?source=a%20b"
    assert connection_fix_href("a b") == reconnect_href("a b")
