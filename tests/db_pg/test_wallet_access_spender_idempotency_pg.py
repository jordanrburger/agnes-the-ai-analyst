from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from src.wallet.refusals import Refusal, WalletRefused
from tests.db_pg.test_wallet_access_purchase_pg import (
    LIFETIME,
    USD,
    _fingerprint,
    _reserve_access,
    access_repo,
    account,
    repo,
    repos,
    world,
)
from tests.db_pg.test_wallet_access_purchase_pg import (
    _open as _open_credential,
)

__all__ = ["access_repo", "account", "repo", "repos", "world"]


def _open(access_repo, *, manager, spender, payer, key):
    return access_repo.open_operation(
        adapter="apify",
        buying_agent_id="a1",
        manager_user_id=manager,
        payer_user_id=payer,
        spent_by_user_id=spender,
        idempotency_key=key,
        fingerprint=_fingerprint(),
        amount_atomic=USD,
        share_everyone=False,
        group_ids=[],
        renew_access_id=None,
        lease_s=120,
        lifetime=LIFETIME,
    )


def _reserve_fetch(repo, world, *, spender, key, sha):
    from src.wallet.limits import ReservationSettings

    merchant, _ = repo.upsert_merchant("https://agi.apify.com", "0x" + "cd" * 20, "base-sepolia", "a1")
    return repo.reserve_purchase(
        wallet_id=world["wallet"]["id"],
        mandate_id=world["mandate"]["id"],
        merchant_id=merchant["id"],
        funding_user_id="u1",
        spent_by_user_id=spender,
        idempotency_key=key,
        amount=USD,
        fields={"method": "GET", "url": "https://agi.apify.com/x", "request_sha256": sha, "agent_id": "a1"},
        now=datetime.now(UTC),
        settings=ReservationSettings(duplicate_window_s=600, max_purchase_atomic=10 * USD, reserved_lease_s=60),
        expected_mandate_revision=None,
    )


def test_the_same_key_from_two_spenders_opens_two_credentials(access_repo):
    first, created_first = _open(access_repo, manager="u1", spender="u1", payer="u9", key="k")
    second, created_second = _open(access_repo, manager="u2", spender="u2", payer="u9", key="k")
    assert created_first and created_second
    assert first["id"] != second["id"]
    assert (first["spent_by_user_id"], first["payer_user_id"]) == ("u1", "u9")
    assert (second["spent_by_user_id"], second["payer_user_id"]) == ("u2", "u9")


def test_a_retry_replays_the_stored_payer(access_repo):
    first, created = _open(access_repo, manager="u1", spender="u1", payer="u8", key="k")
    retry, created_again = _open(access_repo, manager="u1", spender="u1", payer="u9", key="k")
    assert created and not created_again
    assert retry["id"] == first["id"]
    assert retry["payer_user_id"] == "u8"


def test_the_manager_is_on_the_access_and_the_payer_on_the_generation(access_repo):
    credential, _ = _open(access_repo, manager="u1", spender="u1", payer="u9", key="k")
    access = access_repo.get_access(credential["access_id"])
    assert access["manager_user_id"] == "u1"
    assert "funding_user_id" not in access
    assert access_repo.credential_by_key("u1", "k")["payer_user_id"] == "u9"
    assert access_repo.credential_by_key("u9", "k") is None


def test_a_purchase_is_idempotent_per_spender(repo, world):
    first, created = _reserve_fetch(repo, world, spender="u1", key="k", sha="s1")
    assert created
    assert (first["funding_user_id"], first["spent_by_user_id"]) == ("u1", "u1")
    again, created_again = _reserve_fetch(repo, world, spender="u1", key="k", sha="s1")
    assert not created_again and again["id"] == first["id"]
    assert repo.get_purchase_by_key("u1", "k")["id"] == first["id"]
    assert repo.get_purchase_by_key("u2", "k") is None


def test_duplicate_intent_is_counted_per_spender(repo, world):
    first, _ = _reserve_fetch(repo, world, spender="u1", key="k1", sha="same")
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE wallet_purchases SET state = 'settled' WHERE id = :i"), {"i": first["id"]})
    with pytest.raises(WalletRefused) as refused:
        _reserve_fetch(repo, world, spender="u1", key="k2", sha="same")
    assert refused.value.code is Refusal.duplicate_intent
    with repo._engine.begin() as conn:
        for uid in ("u1", "u2"):
            conn.execute(
                sa.text("INSERT INTO users (id, email, name, active) VALUES (:i, :e, :n, TRUE)"),
                {"i": uid, "e": f"{uid}@example.com", "n": uid},
            )
        conn.execute(sa.text("INSERT INTO agents (id, owner_user_id, name, slug) VALUES ('a1', 'u1', 'A', 'a')"))
        conn.execute(
            sa.text("UPDATE spending_mandates SET session_id = NULL WHERE id = :m"), {"m": world["mandate"]["id"]}
        )
    repo.update_mandate(
        world["mandate"]["id"],
        funding_user_id="u1",
        expected_revision=repo.get_mandate(world["mandate"]["id"])["revision"],
        values={},
        now=datetime.now(UTC),
        widening=False,
        spenders=[("user", "u2")],
    )
    other, created = _reserve_fetch(repo, world, spender="u2", key="k3", sha="same")
    assert created
    assert (other["funding_user_id"], other["spent_by_user_id"]) == ("u1", "u2")


def test_reserving_an_access_purchase_records_the_mandate_on_the_credential(repo, access_repo, world):
    credential = _open_credential(access_repo, "k")
    assert credential["mandate_id"] is None
    _reserve_access(repo, world, credential, token=credential["operation_token"])
    assert access_repo.credential(credential["id"])["mandate_id"] == world["mandate"]["id"]
