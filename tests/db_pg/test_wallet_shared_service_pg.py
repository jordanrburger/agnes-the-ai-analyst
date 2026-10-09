from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.wallet.refusals import NO_BUDGET_DETAIL, Refusal, WalletRefused
from tests.db_pg.test_wallet_service_pg import (  # noqa: F401
    USD,
    _request,
    _row,
    _service,
    account,
    repo,
)
from tests.wallet.fake_chain import FakeChain
from tests.wallet.fake_merchant import FakeMerchant


def _spender_of(user_id="u2", session_id="s2"):
    from src.wallet.service import Spender

    return Spender(agent_id="a1", session_id=session_id, spender_user_id=user_id)


@pytest.fixture
def shared(repo, account, monkeypatch):
    with repo._engine.begin() as conn:
        for uid in ("u1", "u2", "u3"):
            conn.execute(
                sa.text("INSERT INTO users (id, email, name, active) VALUES (:i, :e, :n, TRUE)"),
                {"i": uid, "e": f"{uid}@example.com", "n": f"Name {uid}"},
            )
        conn.execute(
            sa.text("INSERT INTO agents (id, owner_user_id, name, slug) VALUES ('a1', 'u1', 'Agent', 'agent')")
        )
    wallet = repo.create_wallet(account.address, "base-sepolia", "0x036CbD53842c5426634e7929541eC2318f3dCF7e")
    repo.upsert_allowance("u1", 10 * USD, 100 * USD, False, "admin")
    mandate = repo.create_mandate(
        wallet_id=wallet["id"],
        funding_user_id="u1",
        agent_id="a1",
        session_id=None,
        task="research the market",
        amount_atomic=5 * USD,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    repo.update_mandate(
        mandate["id"],
        funding_user_id="u1",
        expected_revision=1,
        values={},
        now=datetime.now(UTC),
        widening=False,
        spenders=[("user", "u2")],
    )
    grant = {"on": True}
    monkeypatch.setattr("src.wallet.runnable.can_run_agent", lambda user_id, agent_id: grant["on"])
    return {"wallet": wallet, "mandate": mandate, "grant": grant}


def test_a_listed_spender_pays_from_the_owners_mandate_and_is_told_whose(repo, shared, account):
    merchant = FakeMerchant()
    outcome = asyncio.run(_service(repo, merchant, account).purchase(_spender_of(), _request()))
    assert outcome.paid is True
    row = _row(repo, outcome.purchase_id)
    assert (row["funding_user_id"], row["spent_by_user_id"], row["mandate_id"]) == (
        "u1",
        "u2",
        shared["mandate"]["id"],
    )
    assert outcome.funding == {"source": "shared", "payer_name": "Name u1"}


def test_a_lapsed_own_mandate_hands_over_to_the_shared_budget_and_the_caller_is_told(repo, shared, account):
    own = repo.create_mandate(
        wallet_id=shared["wallet"]["id"],
        funding_user_id="u2",
        agent_id="a1",
        session_id=None,
        task="own",
        amount_atomic=USD,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    repo.revoke_mandate(own["id"], "u2")
    outcome = asyncio.run(_service(repo, FakeMerchant(), account).purchase(_spender_of(), _request()))
    assert outcome.funding["source"] == "shared"
    assert outcome.funding["switched_from"] == {"mandate_id": own["id"], "status": "revoked"}
    assert "Name u1" in outcome.funding["notice"]


def test_an_exhausted_own_mandate_never_falls_back_to_the_shared_budget(repo, shared, account):
    repo.upsert_allowance("u2", 10 * USD, 100 * USD, False, "admin")
    repo.create_mandate(
        wallet_id=shared["wallet"]["id"],
        funding_user_id="u2",
        agent_id="a1",
        session_id=None,
        task="own",
        amount_atomic=100_000,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    with pytest.raises(WalletRefused) as exc:
        asyncio.run(_service(repo, FakeMerchant(), account).purchase(_spender_of(), _request()))
    assert exc.value.code is Refusal.mandate_exhausted
    with repo._engine.connect() as conn:
        assert (
            conn.execute(sa.text("SELECT count(*) FROM wallet_purchases WHERE funding_user_id = 'u1'")).scalar_one()
            == 0
        )


def test_an_unlisted_caller_gets_the_same_refusal_with_and_without_an_owner_mandate(repo, shared, account):
    with pytest.raises(WalletRefused) as with_mandate:
        asyncio.run(_service(repo, FakeMerchant(), account).purchase(_spender_of("u3"), _request()))
    repo.revoke_mandate(shared["mandate"]["id"], "u1")
    with pytest.raises(WalletRefused) as without_mandate:
        asyncio.run(_service(repo, FakeMerchant(), account).purchase(_spender_of("u3"), _request()))
    assert with_mandate.value.code is without_mandate.value.code is Refusal.no_active_mandate
    assert with_mandate.value.detail == without_mandate.value.detail == NO_BUDGET_DETAIL


class RevokeDuringRpc(FakeChain):
    def __init__(self, grant):
        super().__init__()
        self._grant = grant

    def token_domain(self, asset):
        result = super().token_domain(asset)
        self._grant["on"] = False
        return result


def test_access_revoked_after_the_reservation_is_refused_before_signing(repo, shared, account):
    merchant = FakeMerchant()
    service = _service(repo, merchant, account, chain=RevokeDuringRpc(shared["grant"]))
    with pytest.raises(WalletRefused) as exc:
        asyncio.run(service.purchase(_spender_of(), _request()))
    assert exc.value.code is Refusal.no_active_mandate
    assert merchant.paid == []
    with repo._engine.connect() as conn:
        row = conn.execute(
            sa.text("""SELECT state, refusal, "authorization" FROM wallet_purchases WHERE spent_by_user_id = 'u2'""")
        ).one()
    assert (row.state, row.refusal, row.authorization) == ("released", "no_active_mandate", None)


def test_a_spender_status_shows_no_balance_and_only_their_own_purchases(repo, shared, account):
    repo.update_mandate(
        shared["mandate"]["id"],
        funding_user_id="u1",
        expected_revision=2,
        values={},
        now=datetime.now(UTC),
        widening=False,
        spenders=[("user", "u2"), ("user", "u3")],
    )
    service = _service(repo, FakeMerchant(), account)
    asyncio.run(service.purchase(_spender_of("u2"), _request()))
    asyncio.run(service.purchase(_spender_of("u3", "s3"), _request()))
    status = asyncio.run(service.status(_spender_of("u2")))
    assert status["remaining_usd"] is None and status["outstanding_usd"] is None and status["mandate_id"] is None
    assert status["funding"] == {"source": "shared", "payer_name": "Name u1"}
    assert len(status["recent"]) == 1
    owner_status = asyncio.run(service.status(_spender_of("u1", "s1")))
    assert owner_status["remaining_usd"] is not None and len(owner_status["recent"]) == 2


def test_shared_spend_counts_against_the_owners_allowance(repo, shared, account):
    asyncio.run(_service(repo, FakeMerchant(), account).purchase(_spender_of(), _request()))
    with repo._engine.connect() as conn:
        used = conn.execute(
            sa.text("SELECT COALESCE(sum(amount_atomic), 0) FROM wallet_purchases WHERE funding_user_id = 'u1'")
        ).scalar_one()
    assert used == 250_000


class FailingSign:
    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def mark_signed(self, *args, **kwargs):
        raise RuntimeError("deadlock detected")


def test_a_failing_mark_signed_releases_the_reservation(repo, shared, account):
    service = _service(repo, FakeMerchant(), account)
    service._repo_override = FailingSign(repo)
    with pytest.raises(RuntimeError):
        asyncio.run(service.purchase(_spender_of(), _request()))
    with repo._engine.connect() as conn:
        row = conn.execute(
            sa.text("SELECT state, refusal FROM wallet_purchases WHERE spent_by_user_id = 'u2'")
        ).one()
    assert (row.state, row.refusal) == ("released", "sign_failed")


class LostAcknowledgement:
    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def mark_signed(self, *args, **kwargs):
        self._inner.mark_signed(*args, **kwargs)
        raise RuntimeError("connection lost after commit")


def test_a_signed_row_survives_a_lost_acknowledgement_and_keeps_counting(repo, shared, account):
    service = _service(repo, FakeMerchant(), account)
    service._repo_override = LostAcknowledgement(repo)
    with pytest.raises(RuntimeError):
        asyncio.run(service.purchase(_spender_of(), _request()))
    with repo._engine.connect() as conn:
        row = conn.execute(
            sa.text("SELECT id, state, refusal, request_sha256 FROM wallet_purchases WHERE spent_by_user_id = 'u2'")
        ).one()
    assert (row.state, row.refusal) == ("signed", None)
    assert repo.usage_for(mandate_id=shared["mandate"]["id"]).outstanding == 250_000
    assert repo.release_if_reserved(row.id, "sign_failed") is False
    assert repo.get_purchase(row.id)["state"] == "signed"
