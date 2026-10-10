from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]
_PREV = "0231_drop_legacy_memory_items"
_THIS = "0232_wallet_spender_identity"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _seed_previous_schema(conn) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO wallets (id, address, network, chain_id, asset) VALUES ('w1', '0xabc', 'base', 8453, '0xasset')"
        )
    )
    conn.execute(
        sa.text(
            "INSERT INTO spending_mandates (id, wallet_id, funding_user_id, agent_id, task, amount_atomic, expires_at)"
            " VALUES ('m1', 'w1', 'payer1', 'a1', 't', 1000000, now() + interval '1 day')"
        )
    )
    conn.execute(
        sa.text(
            "INSERT INTO purchased_access (id, adapter, buying_agent_id, funding_user_id, mcp_source_id)"
            " VALUES ('acc1', 'apify', 'a1', 'owner1', 'purchased-acc1')"
        )
    )
    conn.execute(
        sa.text(
            "INSERT INTO access_credentials (id, access_id, generation, funding_user_id, idempotency_key, fingerprint,"
            " amount_atomic, operation_token, operation_expires_at, cleanup_after)"
            " VALUES ('cred1', 'acc1', 1, 'payer1', 'key1', 'f', 1000000, 'tok', now(), now())"
        )
    )
    conn.execute(
        sa.text(
            "INSERT INTO wallet_purchases (id, wallet_id, mandate_id, funding_user_id, agent_id, idempotency_key,"
            " method, url, request_sha256, amount_atomic, kind, access_credential_id)"
            " VALUES ('p1', 'w1', 'm1', 'payer1', 'a1', 'key1', 'GET', 'https://x.example', 'sha', 1000000,"
            " 'access', 'cred1'),"
            " ('p2', 'w1', 'm1', 'payer1', 'a1', 'key2', 'GET', 'https://x.example', 'sha2', 1, 'fetch', NULL)"
        )
    )


def _columns(engine, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(engine).get_columns(table)}


def _unique(engine, table: str, name: str) -> list[str]:
    for constraint in sa.inspect(engine).get_unique_constraints(table):
        if constraint["name"] == name:
            return constraint["column_names"]
    return []


def test_upgrade_backfills_spender_manager_and_payer(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _seed_previous_schema(conn)
    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        purchases = {
            r.id: (r.funding_user_id, r.spent_by_user_id)
            for r in conn.execute(sa.text("SELECT id, funding_user_id, spent_by_user_id FROM wallet_purchases"))
        }
        access = conn.execute(sa.text("SELECT manager_user_id FROM purchased_access WHERE id = 'acc1'")).scalar_one()
        credential = conn.execute(
            sa.text("SELECT payer_user_id, spent_by_user_id, mandate_id FROM access_credentials WHERE id = 'cred1'")
        ).one()
    assert purchases == {"p1": ("payer1", "payer1"), "p2": ("payer1", "payer1")}
    assert access == "owner1"
    assert tuple(credential) == ("payer1", "payer1", "m1")


def test_upgrade_moves_the_idempotency_keys_to_the_spender(pg_engine):
    from alembic import command

    command.upgrade(_cfg(str(pg_engine.url)), _THIS)
    assert _unique(pg_engine, "wallet_purchases", "uq_wallet_purchases_idempotency") == [
        "spent_by_user_id",
        "idempotency_key",
    ]
    assert _unique(pg_engine, "access_credentials", "uq_access_credentials_idempotency") == [
        "spent_by_user_id",
        "idempotency_key",
    ]
    indexes = {i["name"]: i["column_names"] for i in sa.inspect(pg_engine).get_indexes("access_credentials")}
    assert indexes["ix_access_credentials_payer"] == ["payer_user_id"]
    purchased = {i["name"]: i["column_names"] for i in sa.inspect(pg_engine).get_indexes("purchased_access")}
    assert purchased["ix_purchased_access_owner"] == ["buying_agent_id", "manager_user_id"]
    assert purchased["ix_purchased_access_funder"] == ["manager_user_id", "status"]


def test_downgrade_restores_the_previous_columns(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _seed_previous_schema(conn)
    command.upgrade(cfg, _THIS)
    command.downgrade(cfg, _PREV)
    assert "funding_user_id" in _columns(pg_engine, "purchased_access")
    assert "manager_user_id" not in _columns(pg_engine, "purchased_access")
    assert {"funding_user_id"} <= _columns(pg_engine, "access_credentials")
    assert not {"payer_user_id", "spent_by_user_id", "mandate_id"} & _columns(pg_engine, "access_credentials")
    assert "spent_by_user_id" not in _columns(pg_engine, "wallet_purchases")
    assert _unique(pg_engine, "wallet_purchases", "uq_wallet_purchases_idempotency") == [
        "funding_user_id",
        "idempotency_key",
    ]
    command.upgrade(cfg, _THIS)


def test_downgrade_refuses_when_a_spender_differs_from_the_payer(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _seed_previous_schema(conn)
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE wallet_purchases SET spent_by_user_id = 'someone-else' WHERE id = 'p2'"))
    with pytest.raises(RuntimeError, match="spender differs"):
        command.downgrade(cfg, _PREV)
