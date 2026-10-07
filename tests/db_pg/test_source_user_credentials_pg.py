from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]
CONN = "bigquery"


@pytest.fixture
def repo(pg_engine, monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", "TWMxHbnAmXbo9lHXNfLC8_ItqIYWatKQ_rOx1Vgg1yA=")
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    with pg_engine.begin() as conn:
        for uid in ("u1", "u2"):
            conn.execute(
                sa.text("INSERT INTO users (id, email, name) VALUES (:id, :e, :e)"),
                {"id": uid, "e": f"{uid}@example.com"},
            )

    from src.repositories.source_user_credentials_pg import SourceUserCredentialsPgRepository

    return SourceUserCredentialsPgRepository(pg_engine)


def _save(repo, uid="u1", access="at-1", refresh="rt-1"):
    repo.upsert(
        CONN,
        uid,
        access_token=access,
        refresh_token=refresh,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        scopes="openid email",
        subject="sub-123",
        display_key=f"{uid}@example.com",
    )


def test_upsert_get_roundtrips_decrypted_tokens(repo):
    _save(repo)
    row = repo.get(CONN, "u1")
    assert row["access_token"] == "at-1"
    assert row["refresh_token"] == "rt-1"
    assert row["subject"] == "sub-123"
    assert row["display_key"] == "u1@example.com"
    assert row["status"] == "active"
    assert row["generation"] == 1
    assert "access_token_enc" not in row
    assert repo.get(CONN, "u2") is None


def test_second_upsert_bumps_generation_and_resets_status(repo):
    _save(repo)
    first = _gen(repo)
    repo.mark_expired(CONN, "u1")
    _save(repo, access="at-2")
    row = repo.get(CONN, "u1")
    assert row["generation"] > first
    assert row["status"] == "active"
    assert row["access_token"] == "at-2"


def test_mark_expired_keeps_row_readable(repo):
    _save(repo)
    repo.mark_expired(CONN, "u1")
    row = repo.get(CONN, "u1")
    assert row["status"] == "expired"
    assert row["access_token"] == "at-1"


def _gen(repo, uid="u1"):
    return repo.get(CONN, uid)["generation"]


def test_update_tokens_happy_path_keeps_refresh_unless_rotated(repo):
    _save(repo)
    exp = datetime.now(UTC) + timedelta(hours=2)
    assert repo.update_tokens(CONN, "u1", access_token="at-new", expires_at=exp, expected_generation=_gen(repo))
    row = repo.get(CONN, "u1")
    assert (row["access_token"], row["refresh_token"]) == ("at-new", "rt-1")
    assert abs((row["expires_at"] - exp).total_seconds()) < 1
    assert repo.update_tokens(
        CONN, "u1", access_token="at-3", expires_at=exp, expected_generation=_gen(repo), refresh_token="rt-2"
    )
    assert repo.get(CONN, "u1")["refresh_token"] == "rt-2"


def test_update_tokens_does_not_revive_an_expired_row(repo):
    _save(repo)
    gen = _gen(repo)
    repo.mark_expired(CONN, "u1")
    exp = datetime.now(UTC) + timedelta(hours=2)
    assert repo.update_tokens(CONN, "u1", access_token="late", expires_at=exp, expected_generation=gen) is False
    row = repo.get(CONN, "u1")
    assert row["status"] == "expired"
    assert row["access_token"] == "at-1"


def test_update_tokens_stale_generation_does_not_overwrite_reconnect(repo):
    _save(repo)
    stale = _gen(repo)
    _save(repo, access="reconnected")
    exp = datetime.now(UTC) + timedelta(hours=2)
    assert repo.update_tokens(CONN, "u1", access_token="stale", expires_at=exp, expected_generation=stale) is False
    assert repo.get(CONN, "u1")["access_token"] == "reconnected"


def test_mark_expired_with_stale_generation_spares_a_reconnect(repo):
    _save(repo)
    stale = _gen(repo)
    _save(repo, access="reconnected")
    assert repo.mark_expired(CONN, "u1", expected_generation=stale) is False
    assert repo.get(CONN, "u1")["status"] == "active"
    assert repo.mark_expired(CONN, "u1", expected_generation=_gen(repo)) is True
    assert repo.get(CONN, "u1")["status"] == "expired"


def test_tokens_are_ciphertext_at_rest(repo, pg_engine):
    _save(repo)
    with pg_engine.connect() as conn:
        a, r = conn.execute(sa.text("SELECT access_token_enc, refresh_token_enc FROM source_user_credentials")).one()
    assert b"at-1" not in bytes(a) and b"rt-1" not in bytes(r)


def test_list_for_user_has_no_secrets(repo):
    _save(repo)
    _save(repo, uid="u2")
    rows = repo.list_for_user("u1")
    assert [r["connection_key"] for r in rows] == [CONN]
    assert rows[0]["user_id"] == "u1"
    assert not {k for k in rows[0] if "token" in k}


def test_delete_returns_count(repo):
    _save(repo)
    assert repo.delete(CONN, "u1") == 1
    assert repo.delete(CONN, "u1") == 0
    assert repo.get(CONN, "u1") is None


def test_undecryptable_ciphertext_reads_as_absent(repo, pg_engine):
    _save(repo)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE source_user_credentials SET access_token_enc = :b"), {"b": b"not-a-fernet-token"})
    assert repo.get(CONN, "u1") is None


def test_user_delete_cascades(repo, pg_engine):
    _save(repo)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM users WHERE id = 'u1'"))
    assert repo.get(CONN, "u1") is None
