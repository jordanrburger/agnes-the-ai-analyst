"""Cross-engine contract for the system_secrets vault (Slack bot tokens).

This repo lives in app/secrets_vault.py (DuckDB) + src/repositories/
secrets_vault_pg.py (PG), so the automatic method-parity sweep
(tests/db_pg/test_repo_method_parity.py, which only scans
src/repositories/*.py) does NOT cover it. This test is the sole mechanical
guard against DuckDB/PG drift — keep it in lockstep with the repo methods.
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _vault_key(monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode("ascii"))


@pytest.fixture
def _env(state_backend, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for sub in ("extracts", "analytics", "state", "notifications"):
        (tmp_path / sub).mkdir(exist_ok=True)
    if state_backend == "duckdb":
        from src.db import close_system_db, get_system_db

        close_system_db()
        get_system_db()
    return state_backend


def test_system_secret_round_trip_both_backends(_env):
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    repo.upsert("SLACK_BOT_TOKEN", "xoxb-original")
    assert repo.has("SLACK_BOT_TOKEN") is True
    assert repo.get("SLACK_BOT_TOKEN") == "xoxb-original"

    # rotate
    repo.upsert("SLACK_BOT_TOKEN", "xoxb-rotated")
    assert repo.get("SLACK_BOT_TOKEN") == "xoxb-rotated"

    repo.delete("SLACK_BOT_TOKEN")
    assert repo.has("SLACK_BOT_TOKEN") is False
    assert repo.get("SLACK_BOT_TOKEN") is None


def test_insert_if_absent_is_write_once_both_backends(_env):
    """The write-once sibling of ``upsert`` (src/anonymization_key.py's
    per-instance HMAC key): the FIRST caller creates the row and every later
    one is a no-op that leaves the stored value untouched. This is what makes
    two workers provisioning concurrently converge on one key instead of
    clobbering each other."""
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()

    assert repo.insert_if_absent("anonymization/hmac_key", "first") is True
    assert repo.get("anonymization/hmac_key") == "first"

    # Second call: reports it did not create the row, and does NOT overwrite.
    assert repo.insert_if_absent("anonymization/hmac_key", "second") is False
    assert repo.get("anonymization/hmac_key") == "first"

    # upsert remains the deliberate replace path for the scopes that want it.
    repo.upsert("anonymization/hmac_key", "third")
    assert repo.get("anonymization/hmac_key") == "third"


def test_system_secret_absent_returns_none_both_backends(_env):
    from src.repositories import system_secrets_repo

    assert system_secrets_repo().get("SLACK_APP_TOKEN") is None
    assert system_secrets_repo().has("SLACK_APP_TOKEN") is False


def test_list_names_with_prefix_both_backends(_env):
    """Powers app.secrets.reapply_all_overlay_tokens_from_vault (wave 2C
    task 6) — the ``env_overlay/`` namespace inside this same table."""
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    repo.upsert("SLACK_BOT_TOKEN", "xoxb-unrelated")
    repo.upsert("env_overlay/ANTHROPIC_API_KEY", "sk-anthropic")
    repo.upsert("env_overlay/SENDGRID_API_KEY", "sg-key")

    names = repo.list_names_with_prefix("env_overlay/")
    assert names == ["env_overlay/ANTHROPIC_API_KEY", "env_overlay/SENDGRID_API_KEY"]

    assert repo.list_names_with_prefix("env_overlay/") == sorted(repo.list_names_with_prefix("env_overlay/"))
    assert repo.list_names_with_prefix("does-not-exist/") == []


def test_malformed_key_fails_closed_both_backends(_env, monkeypatch):
    """A set-but-malformed AGNES_VAULT_KEY must make get() return None
    (fail closed), not raise — the (InvalidToken, RuntimeError) catch.
    has() still reports presence (it doesn't decrypt)."""
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    repo.upsert("SLACK_SIGNING_SECRET", "shh-valid")
    assert repo.get("SLACK_SIGNING_SECRET") == "shh-valid"

    # Corrupt the vault key: _get_fernet() now raises RuntimeError.
    monkeypatch.setenv("AGNES_VAULT_KEY", "not-a-valid-fernet-key")
    assert repo.get("SLACK_SIGNING_SECRET") is None  # swallowed → fail closed
    assert repo.has("SLACK_SIGNING_SECRET") is True  # presence unaffected


def test_upsert_many_writes_every_row_and_reports_prior_rows_both_backends(_env):
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    repo.upsert("pair/a", "old-a")

    existed = repo.upsert_many({"pair/a": "new-a", "pair/b": "new-b"})

    assert existed == {"pair/a"}
    assert repo.get("pair/a") == "new-a"
    assert repo.get("pair/b") == "new-b"


def test_upsert_many_failure_leaves_no_partial_state_both_backends(_env):
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    repo.upsert("pair/a", "old-a")

    import duckdb
    import sqlalchemy.exc

    with pytest.raises((duckdb.Error, sqlalchemy.exc.SQLAlchemyError)):
        repo.upsert_many({"pair/a": "new-a", None: "boom"})

    assert repo.get("pair/a") == "old-a"
    assert repo.list_names_with_prefix("pair/") == ["pair/a"]


def test_upsert_many_without_vault_key_writes_nothing_both_backends(_env, monkeypatch):
    from app.secrets_vault import VaultKeyNotConfiguredError
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    monkeypatch.delenv("AGNES_VAULT_KEY", raising=False)
    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)

    with pytest.raises(VaultKeyNotConfiguredError):
        repo.upsert_many({"pair/a": "a", "pair/b": "b"})
    assert repo.list_names_with_prefix("pair/") == []


def test_delete_many_removes_every_row_and_reports_existing_both_backends(_env):
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    repo.upsert("pair/a", "a")
    repo.upsert("other", "keep")

    assert repo.delete_many(["pair/a", "pair/b"]) == {"pair/a"}
    assert repo.has("pair/a") is False
    assert repo.get("other") == "keep"
    assert repo.delete_many(["pair/a", "pair/b"]) == set()


def test_get_many_returns_present_rows_only_both_backends(_env):
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    repo.upsert_many({"pair/a": "a", "pair/b": "b"})
    repo.upsert("other", "keep")

    assert repo.get_many(["pair/a", "pair/b", "pair/missing"]) == {"pair/a": "a", "pair/b": "b"}
    assert repo.get_many([]) == {}


def test_get_many_marks_an_undecryptable_row_as_none_both_backends(_env, monkeypatch):
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    repo.upsert("pair/a", "a")
    monkeypatch.setenv("AGNES_VAULT_KEY", "not-a-valid-fernet-key")

    assert repo.get_many(["pair/a", "pair/b"]) == {"pair/a": None}


def test_upsert_on_a_caller_connection_both_backends(_env):
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    if _env == "duckdb":
        from src.db import get_system_db

        repo.upsert("wallet/operating_key", "joined", conn=get_system_db())
    else:
        from src.db_pg import get_engine

        with get_engine().begin() as conn:
            repo.upsert("wallet/operating_key", "joined", conn=conn)
    assert repo.get("wallet/operating_key") == "joined"


def test_upsert_on_a_rolled_back_connection_writes_nothing(_env):
    if _env != "pg":
        pytest.skip("transaction-scoped write is a Postgres seam")
    from src.db_pg import get_engine
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    repo.upsert("wallet/operating_key", "old")
    with get_engine().connect() as conn:
        trans = conn.begin()
        repo.upsert("wallet/operating_key", "new", conn=conn)
        trans.rollback()
    assert repo.get("wallet/operating_key") == "old"


def test_delete_on_a_caller_connection_both_backends(_env):
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    repo.upsert("wallet/operating_key", "joined")
    if _env == "duckdb":
        from src.db import get_system_db

        repo.delete("wallet/operating_key", conn=get_system_db())
    else:
        from src.db_pg import get_engine

        with get_engine().begin() as conn:
            repo.delete("wallet/operating_key", conn=conn)
    assert repo.get("wallet/operating_key") is None


def test_delete_on_a_rolled_back_connection_keeps_the_row(_env):
    if _env != "pg":
        pytest.skip("transaction-scoped write is a Postgres seam")
    from src.db_pg import get_engine
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    repo.upsert("wallet/operating_key", "kept")
    with get_engine().connect() as conn:
        trans = conn.begin()
        repo.delete("wallet/operating_key", conn=conn)
        trans.rollback()
    assert repo.get("wallet/operating_key") == "kept"
