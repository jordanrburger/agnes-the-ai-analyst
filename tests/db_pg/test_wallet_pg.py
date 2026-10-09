from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 10, 2, 12, 0, tzinfo=UTC)
ADDR = "0x" + "ab" * 20
ASSET = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"


@pytest.fixture
def repo(pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    from src.repositories.wallet_pg import WalletPgRepository

    return WalletPgRepository(pg_engine)


@pytest.fixture
def wallet(repo):
    return repo.create_wallet(ADDR, "base-sepolia", ASSET)


def _mandate(repo, wallet, **over):
    fields = {
        "wallet_id": wallet["id"],
        "funding_user_id": "u1",
        "agent_id": "a1",
        "session_id": None,
        "task": "research",
        "amount_atomic": 5_000_000,
        "period": "none",
        "per_purchase_cap_atomic": None,
        "expires_at": NOW + timedelta(days=1),
    }
    fields.update(over)
    return repo.create_mandate(**fields)


def test_append_journal_rejects_unbalanced_group(repo):
    from src.repositories.wallet_pg import JournalEntry, UnbalancedJournal

    with pytest.raises(UnbalancedJournal):
        repo.append_journal(
            [
                JournalEntry("funding", -5, "topup", occurred_at=NOW),
                JournalEntry("wallet:w", 4, "topup", occurred_at=NOW),
            ]
        )
    group = repo.append_journal(
        [JournalEntry("funding", -5, "topup", occurred_at=NOW), JournalEntry("wallet:w", 5, "topup", occurred_at=NOW)]
    )
    assert group


def test_find_active_mandate_prefers_session_and_respects_funding_user(repo, wallet):
    standing = _mandate(repo, wallet)
    bound = _mandate(repo, wallet, session_id="s1")
    _mandate(repo, wallet, funding_user_id="u2", session_id="s1", agent_id="a1")
    assert repo.find_active_mandate("a1", "s1", "u1", NOW)["id"] == bound["id"]
    assert repo.find_active_mandate("a1", "other", "u1", NOW)["id"] == standing["id"]
    assert repo.find_active_mandate("a1", None, "u1", NOW)["id"] == standing["id"]
    assert repo.find_active_mandate("a1", "s1", "u3", NOW) is None


def test_find_active_mandate_ignores_expired_and_revoked(repo, wallet):
    expired = _mandate(repo, wallet, expires_at=NOW - timedelta(seconds=1))
    assert repo.find_active_mandate("a1", None, "u1", NOW) is None
    live = _mandate(repo, wallet, session_id="s1")
    assert repo.revoke_mandate(live["id"], "u1") is not None
    assert repo.revoke_mandate(live["id"], "u1") is None
    assert repo.find_active_mandate("a1", "s1", "u1", NOW) is None
    assert repo.get_mandate(expired["id"])["status"] == "active"
    assert repo.get_mandate(live["id"])["status"] == "revoked"
    assert repo.get_mandate(live["id"])["revoked_by"] == "u1"


def test_one_standing_mandate_per_agent_and_user(repo, wallet):
    _mandate(repo, wallet)
    with pytest.raises(sa.exc.IntegrityError):
        _mandate(repo, wallet)
    _mandate(repo, wallet, agent_id="a2")
    _mandate(repo, wallet, session_id="s1")


def test_upsert_merchant_reports_first_sight_once(repo):
    first, created = repo.upsert_merchant("https://m.example", "0x" + "cd" * 20, "base-sepolia", "a1")
    again, created_again = repo.upsert_merchant("https://m.example", "0x" + "cd" * 20, "base-sepolia", "a2")
    assert created is True
    assert created_again is False
    assert again["id"] == first["id"]
    assert again["first_seen_agent_id"] == "a1"
    assert again["status"] == "observed"
    repo.set_merchant_status(first["id"], "blocked", "bad", None, None)
    blocked = repo.upsert_merchant("https://m.example", "0x" + "cd" * 20, "base-sepolia", "a3")[0]
    assert blocked["status"] == "blocked"
    assert blocked["status_reason"] == "bad"


def test_create_wallet_retires_previous(repo):
    first = repo.create_wallet(ADDR, "base-sepolia", ASSET)
    second = repo.create_wallet("0x" + "ee" * 20, "base-sepolia", ASSET)
    assert repo.get_active_wallet()["id"] == second["id"]
    with repo._engine.connect() as conn:
        status = conn.execute(sa.text("SELECT status FROM wallets WHERE id = :i"), {"i": first["id"]}).scalar()
    assert status == "retired"
    assert second["chain_id"] == 84532


def test_create_wallet_on_base_mainnet_records_chain_8453(repo):
    from src.wallet.networks import network_for

    base = network_for("base")
    wallet = repo.create_wallet(ADDR, base.key, base.usdc)
    assert wallet["network"] == "base"
    assert wallet["chain_id"] == 8453
    assert wallet["asset"] == base.usdc


def test_retired_wallet_with_signed_purchase_is_still_scanned(repo, wallet):
    mandate = _mandate(repo, wallet)
    successor = repo.create_wallet("0x" + "ee" * 20, "base-sepolia", ASSET)
    assert [w["id"] for w in repo.wallets_to_scan()] == [successor["id"]]
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO wallet_purchases (id, wallet_id, mandate_id, funding_user_id, spent_by_user_id, agent_id,"
                " idempotency_key, method, url, request_sha256, amount_atomic, state)"
                " VALUES ('p1', :w, :m, 'u1', 'u1', 'a1', 'k', 'GET', 'https://m.example', 'x', 1, 'signed')"
            ),
            {"w": wallet["id"], "m": mandate["id"]},
        )
    assert {w["id"] for w in repo.wallets_to_scan()} == {wallet["id"], successor["id"]}
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE wallet_purchases SET state = 'settled' WHERE id = 'p1'"))
    assert [w["id"] for w in repo.wallets_to_scan()] == [successor["id"]]


def test_enqueue_notice_dedupes(repo):
    assert repo.enqueue_notice("k1", "low_balance", ["u1"], {"a": 1}) is True
    assert repo.enqueue_notice("k1", "low_balance", ["u1"], {"a": 1}) is False
    assert repo.enqueue_notice("k2", "low_balance", ["u1"], {}) is True


def test_allowance_upsert_roundtrip(repo):
    _, created = repo.upsert_allowance("u1", 100, 1000, False, "admin")
    _, updated = repo.upsert_allowance("u1", 200, 2000, True, "admin2")
    assert updated["id"] == created["id"]
    assert repo.get_allowance("u1")["daily_atomic"] == 200
    assert repo.get_allowance("u1")["frozen"] is True
    assert repo.get_allowance("nobody") is None


def _exclusive(repo, wallet_id, **over):
    fields = {
        "wallet_id": wallet_id,
        "funding_user_id": "u1",
        "agent_id": "a1",
        "task": "research",
        "amount_atomic": 5_000_000,
        "expires_at": NOW + timedelta(days=1),
    }
    fields.update(over)
    return repo.create_mandate_exclusive(NOW, **fields)


def _status(repo, wallet_id):
    with repo._engine.connect() as conn:
        return conn.execute(sa.text("SELECT status FROM wallets WHERE id = :i"), {"i": wallet_id}).scalar_one()


def test_key_rotation_expires_old_mandates_and_lets_users_regrant(repo, wallet):
    repo.upsert_allowance("u1", 10_000_000, 100_000_000, False, "admin")
    old = _exclusive(repo, wallet["id"])
    retired = repo.retire_live_wallet()
    assert retired["id"] == wallet["id"]
    assert _status(repo, wallet["id"]) == "retired"
    assert repo.get_mandate(old["id"])["status"] == "expired"
    successor = repo.create_wallet("0x" + "ee" * 20, "base-sepolia", ASSET)
    fresh = _exclusive(repo, successor["id"])
    assert repo.find_active_mandate("a1", None, "u1", NOW)["id"] == fresh["id"]


def test_create_wallet_expires_mandates_of_the_wallet_it_retires(repo, wallet):
    repo.upsert_allowance("u1", 10_000_000, 100_000_000, False, "admin")
    old = _exclusive(repo, wallet["id"])
    session_bound = _exclusive(repo, wallet["id"], session_id="s1")
    successor = repo.create_wallet("0x" + "ee" * 20, "base-sepolia", ASSET)
    assert repo.get_mandate(old["id"])["status"] == "expired"
    assert repo.get_mandate(session_bound["id"])["status"] == "expired"
    assert repo.find_active_mandate("a1", "s1", "u1", NOW) is None
    assert _exclusive(repo, successor["id"])["wallet_id"] == successor["id"]


def test_mandate_lookup_and_standing_check_ignore_retired_wallets(repo, wallet):
    from src.repositories.wallet_pg import StandingMandateExists

    repo.upsert_allowance("u1", 10_000_000, 100_000_000, False, "admin")
    stray = _mandate(repo, wallet)
    successor = repo.create_wallet("0x" + "ee" * 20, "base-sepolia", ASSET)
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE spending_mandates SET status = 'active' WHERE id = :i"), {"i": stray["id"]})
    assert repo.find_active_mandate("a1", None, "u1", NOW) is None
    fresh = _exclusive(repo, successor["id"])
    assert repo.get_mandate(stray["id"])["status"] == "expired"
    assert repo.find_active_mandate("a1", None, "u1", NOW)["id"] == fresh["id"]
    with pytest.raises(StandingMandateExists):
        _exclusive(repo, successor["id"])


def test_freeze_survives_key_delete_and_set(repo, wallet):
    assert repo.transition_live_wallet("active", "frozen")[2] is True
    repo.retire_live_wallet()
    successor = repo.create_wallet("0x" + "ee" * 20, "base-sepolia", ASSET)
    assert successor["status"] == "frozen"
    assert repo.transition_live_wallet("frozen", "active")[2] is True
    repo.retire_live_wallet()
    assert repo.create_wallet("0x" + "ff" * 20, "base-sepolia", ASSET)["status"] == "active"


def test_retire_live_wallet_without_a_live_wallet_is_a_no_op(repo):
    assert repo.retire_live_wallet() is None


def test_reused_address_resumes_the_retired_scan_cursor(repo, wallet):
    assert repo.init_scan_cursor(wallet["id"], 1234, "0xhash") is True
    repo.retire_live_wallet()
    again = repo.create_wallet(ADDR.upper().replace("0X", "0x"), "base-sepolia", ASSET)
    assert (again["scan_cursor_block"], again["scan_cursor_hash"]) == (1234, "0xhash")
    other = repo.create_wallet("0x" + "ee" * 20, "base-sepolia", ASSET)
    assert (other["scan_cursor_block"], other["scan_cursor_hash"]) == (0, None)


def test_set_wallet_status_refuses_retirement(repo, wallet):
    with pytest.raises(ValueError):
        repo.set_wallet_status(wallet["id"], "retired")
    assert _status(repo, wallet["id"]) == "active"
    repo.set_wallet_status(wallet["id"], "frozen")
    assert _status(repo, wallet["id"]) == "frozen"
