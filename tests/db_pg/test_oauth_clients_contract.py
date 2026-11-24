"""Cross-engine contract tests for the ``oauth_clients`` repository.

Parametrises over [DuckDB impl, Postgres impl]. The same calls go to
both; the same return shapes must come back.
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

import pytest
from tests._system_db import migrated_system_db


def _sha(v: str) -> str:
    # OAuth codes/tokens are stored hashed at rest (audit M4).
    return hashlib.sha256(v.encode()).hexdigest()


REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# repo construction helpers
# ---------------------------------------------------------------------------


def _make_duckdb_repo(tmp_path):
    from src.repositories.oauth_clients import OAuthClientsRepository

    conn = migrated_system_db(str(tmp_path / "duck.duckdb"))
    return OAuthClientsRepository(conn), conn


def _make_pg_repo(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from src.repositories.oauth_clients_pg import OAuthClientsPgRepository

    return OAuthClientsPgRepository(db_pg.get_engine()), None


@pytest.fixture(params=["duckdb", "pg"])
def repo(request, tmp_path, monkeypatch):
    backend = request.param
    if backend == "duckdb":
        repo, conn = _make_duckdb_repo(tmp_path)
        yield repo
        if conn is not None:
            conn.close()
    else:
        pg_engine_at_head = request.getfixturevalue("pg_engine_at_head")
        repo, _ = _make_pg_repo(pg_engine_at_head, monkeypatch)
        yield repo


# ---------------------------------------------------------------------------
# contract tests
# ---------------------------------------------------------------------------


def test_upsert_client_and_get(repo):
    repo.upsert_client(
        client_id="client-1",
        client_secret="s3cr3t",
        redirect_uris=["https://example.com/cb"],
        client_name="Test App",
        client_metadata={"grant_types": ["authorization_code"]},
    )
    row = repo.get_client("client-1")
    assert row is not None
    assert row["client_id"] == "client-1"
    assert row["client_secret"] == "s3cr3t"
    assert row["redirect_uris"] == ["https://example.com/cb"]
    assert row["client_name"] == "Test App"
    assert isinstance(row["client_metadata"], dict)


def test_get_client_missing_returns_none(repo):
    assert repo.get_client("no-such-client") is None


def test_upsert_client_is_idempotent(repo):
    repo.upsert_client(
        client_id="c1",
        redirect_uris=["https://a.example/cb"],
    )
    repo.upsert_client(
        client_id="c1",
        redirect_uris=["https://b.example/cb"],
        client_name="Updated",
    )
    row = repo.get_client("c1")
    assert row is not None
    assert row["redirect_uris"] == ["https://b.example/cb"]
    assert row["client_name"] == "Updated"


def test_save_and_get_auth_code(repo):
    repo.upsert_client(client_id="c1", redirect_uris=["https://x.example/cb"])
    expires_at = time.time() + 600
    repo.save_auth_code(
        code="auth-code-abc",
        client_id="c1",
        scopes=["read"],
        code_challenge="challenge123",
        redirect_uri="https://x.example/cb",
        redirect_uri_provided_explicitly=True,
        expires_at=expires_at,
        subject="user-id-1",
    )
    row = repo.get_auth_code("auth-code-abc")
    assert row is not None
    assert row["code"] == _sha("auth-code-abc")  # stored hashed, not raw (M4)
    assert row["client_id"] == "c1"
    assert row["scopes"] == ["read"]
    assert row["code_challenge"] == "challenge123"
    assert row["subject"] == "user-id-1"
    assert row["redirect_uri_provided_explicitly"] is True


def test_get_auth_code_missing_returns_none(repo):
    assert repo.get_auth_code("nope") is None


def test_delete_auth_code(repo):
    repo.upsert_client(client_id="c1", redirect_uris=["https://x.example/cb"])
    repo.save_auth_code(
        code="del-me",
        client_id="c1",
        scopes=[],
        code_challenge="ch",
        redirect_uri="https://x.example/cb",
        redirect_uri_provided_explicitly=False,
        expires_at=time.time() + 300,
        subject="u1",
    )
    assert repo.get_auth_code("del-me") is not None
    repo.delete_auth_code("del-me")
    assert repo.get_auth_code("del-me") is None


def test_delete_auth_code_idempotent(repo):
    repo.upsert_client(client_id="c1", redirect_uris=["https://x.example/cb"])
    repo.save_auth_code(
        code="keep-me",
        client_id="c1",
        scopes=[],
        code_challenge="ch",
        redirect_uri="https://x.example/cb",
        redirect_uri_provided_explicitly=False,
        expires_at=time.time() + 300,
        subject="u1",
    )
    assert repo.delete_auth_code("never-existed") is None
    assert repo.get_auth_code("keep-me")["subject"] == "u1"


def test_save_and_get_access_token(repo):
    repo.upsert_client(client_id="c1", redirect_uris=["https://x.example/cb"])
    repo.save_access_token(
        token="tok-abc",
        client_id="c1",
        scopes=["read", "write"],
        expires_at=int(time.time()) + 3600,
        subject="user-id-2",
    )
    row = repo.get_access_token("tok-abc")
    assert row is not None
    assert row["token"] == _sha("tok-abc")  # stored hashed, not raw (M4)
    assert row["client_id"] == "c1"
    assert row["scopes"] == ["read", "write"]
    assert row["subject"] == "user-id-2"
    assert repo.get_access_token_by_hash(_sha("tok-abc")) == row
    assert repo.get_access_token_by_hash("tok-abc") is None


def test_get_access_token_missing_returns_none(repo):
    assert repo.get_access_token("nope") is None
    assert repo.get_access_token_by_hash(_sha("nope")) is None


def test_revoke_access_token(repo):
    repo.upsert_client(client_id="c1", redirect_uris=["https://x.example/cb"])
    repo.save_access_token(
        token="tok-rev",
        client_id="c1",
        scopes=[],
        expires_at=int(time.time()) + 3600,
        subject="u1",
    )
    repo.revoke_access_token("tok-rev")
    row = repo.get_access_token("tok-rev")
    assert row is not None
    assert row["revoked_at"] is not None


def test_save_and_get_refresh_token(repo):
    repo.upsert_client(client_id="c1", redirect_uris=["https://x.example/cb"])
    repo.save_refresh_token(
        token="ref-abc",
        client_id="c1",
        scopes=["read"],
        subject="user-id-3",
    )
    row = repo.get_refresh_token("ref-abc")
    assert row is not None
    assert row["token"] == _sha("ref-abc")  # stored hashed, not raw (M4)
    assert row["client_id"] == "c1"
    assert row["scopes"] == ["read"]
    assert row["subject"] == "user-id-3"


def test_save_and_get_refresh_token_preserves_resource(repo):
    repo.upsert_client(client_id="c1", redirect_uris=["https://x.example/cb"])
    repo.save_refresh_token(
        token="ref-res",
        client_id="c1",
        scopes=["read"],
        subject="user-id-3",
        resource="https://mcp.example/",
    )
    row = repo.get_refresh_token("ref-res")
    assert row is not None
    assert row["resource"] == "https://mcp.example/"


def test_get_refresh_token_missing_returns_none(repo):
    assert repo.get_refresh_token("nope") is None


def test_revoke_refresh_token(repo):
    repo.upsert_client(client_id="c1", redirect_uris=["https://x.example/cb"])
    repo.save_refresh_token(token="ref-rev", client_id="c1", scopes=[], subject="u1")
    repo.revoke_refresh_token("ref-rev")
    row = repo.get_refresh_token("ref-rev")
    assert row is not None
    assert row["revoked_at"] is not None


def test_revoke_client_grant_ends_only_that_clients_tokens_for_that_subject(repo):
    expires = int(time.time()) + 3600
    for client_id, subject, suffix in (("c1", "u1", "a"), ("c1", "u2", "b"), ("c2", "u1", "c")):
        repo.save_access_token(
            token=f"acc-{suffix}", client_id=client_id, scopes=[], expires_at=expires, subject=subject
        )
        repo.save_refresh_token(token=f"ref-{suffix}", client_id=client_id, scopes=[], subject=subject)

    repo.revoke_client_grant("c1", "u1")

    assert repo.get_access_token("acc-a")["revoked_at"] is not None
    assert repo.get_refresh_token("ref-a")["revoked_at"] is not None
    for suffix in ("b", "c"):
        assert repo.get_access_token(f"acc-{suffix}")["revoked_at"] is None
        assert repo.get_refresh_token(f"ref-{suffix}")["revoked_at"] is None


def _rotate(repo, old, new_suffix):
    expires = int(time.time()) + 3600
    return repo.rotate_refresh_token(
        old_token=old,
        client_id="c1",
        subject="u1",
        scopes=["read"],
        resource=None,
        access_token=f"acc-{new_suffix}",
        access_expires_at=expires,
        refresh_token=f"ref-{new_suffix}",
        refresh_expires_at=expires,
    )


def test_rotate_refresh_token_claims_the_old_token_once(repo):
    repo.save_refresh_token(token="ref-old", client_id="c1", scopes=["read"], subject="u1")

    assert _rotate(repo, "ref-old", "new") is True
    assert repo.get_refresh_token("ref-old")["revoked_at"] is not None
    assert repo.get_refresh_token("ref-new")["revoked_at"] is None
    assert repo.get_access_token("acc-new")["revoked_at"] is None

    assert _rotate(repo, "ref-old", "again") is False
    assert repo.get_refresh_token("ref-again") is None
    assert repo.get_access_token("acc-again") is None


def test_rotate_refresh_token_after_grant_revocation_mints_nothing(repo):
    repo.save_refresh_token(token="ref-old", client_id="c1", scopes=["read"], subject="u1")
    repo.revoke_client_grant("c1", "u1")

    assert _rotate(repo, "ref-old", "late") is False
    assert repo.get_refresh_token("ref-late") is None
    assert repo.get_access_token("acc-late") is None


def test_save_token_pair_stores_both_tokens_of_one_grant(repo):
    expires = int(time.time()) + 3600
    repo.save_token_pair(
        client_id="c1",
        subject="u1",
        scopes=["read"],
        resource="https://mcp.example/",
        access_token="acc-pair",
        access_expires_at=expires,
        refresh_token="ref-pair",
        refresh_expires_at=expires,
    )
    access = repo.get_access_token("acc-pair")
    refresh = repo.get_refresh_token("ref-pair")
    assert (access["client_id"], access["subject"], access["resource"]) == ("c1", "u1", "https://mcp.example/")
    assert (refresh["client_id"], refresh["subject"], refresh["resource"]) == ("c1", "u1", "https://mcp.example/")


def test_claim_refresh_token_reuse_never_ends_a_grant_inside_the_grace_period(repo):
    repo.save_refresh_token(token="ref-old", client_id="c1", scopes=["read"], subject="u1")
    assert _rotate(repo, "ref-old", "new") is True

    assert repo.claim_refresh_token_reuse("ref-old", "c1", 60, True) is None
    assert repo.claim_refresh_token_reuse("ref-new", "c1", 0, True) is None
    assert repo.claim_refresh_token_reuse("ref-old", "other-client", 0, True) is None
    assert repo.get_refresh_token("ref-new")["revoked_at"] is None
    assert repo.get_access_token("acc-new")["revoked_at"] is None
