from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
import sqlalchemy as sa

from src.wallet.networks import BASE
from src.wallet.refusals import Refusal, WalletRefused
from tests.db_pg.test_wallet_access_purchase_pg import (
    TOKEN,
    USD,
    AccessMerchant,
    CountingSigner,
    _count,
    _tables_containing,
    account,
    repo,
    repos,
)
from tests.wallet.fake_apify import FakeApify
from tests.wallet.fake_chain import FakeChain

__all__ = ["account", "repo", "repos"]

ACCESS_TABLES = ("purchased_access", "access_credentials", "wallet_purchases", "merchants", "system_secrets")


class Crash(Exception):
    pass


@pytest.fixture
def access_repo(repos):
    return repos[1]


def _mandate(repo, wallet, session_id):
    return repo.create_mandate(
        wallet_id=wallet["id"],
        funding_user_id="u1",
        agent_id="a1",
        session_id=session_id,
        task="buy apify access",
        amount_atomic=5 * USD,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )


@pytest.fixture
def world(repo, account):
    wallet = repo.create_wallet(account.address, "base", BASE.usdc)
    repo.upsert_allowance("u1", 10 * USD, 100 * USD, False, "admin")
    return {"wallet": wallet, "m1": _mandate(repo, wallet, "s1"), "m2": _mandate(repo, wallet, "s2")}


def _merchant():
    return AccessMerchant(asset=BASE.usdc, network=BASE.caip2, chain_id=BASE.chain_id)


def _service(repo, account, *, signer=None, intent_check=None, cls=None):
    from src.wallet.service import WalletService

    return (cls or WalletService)(
        repo=repo,
        http_client_factory=_merchant().client,
        chain=FakeChain(chain_id_value=BASE.chain_id),
        signer=signer or CountingSigner(account),
        manifest_fetcher=lambda origin: None,
        intent_check=intent_check or (lambda *a, **k: None),
        spending_enabled=lambda: True,
        turn_reader=lambda session_id: None,
    )


def _caller(*, agent_id="a1", session_id="s1", user_id="u1", funding="u1", human=False):
    from app.api.mcp_policy import CallerAuthority
    from app.api.wallet_caller import WalletCaller

    return WalletCaller(
        user_id=user_id,
        agent_id=agent_id,
        spender_user_id=funding,
        human=human,
        session_id=session_id,
        turn_id=None,
        credential_kind="agent_session" if agent_id else "person_session",
        authority=CallerAuthority(user_id=funding or user_id, agent_id=agent_id, restricted=agent_id is not None),
    )


def _request(*, key=None, sharing=(), renew=None, amount="1", quote_only=False, adapter="apify"):
    from src.wallet.access import BuyAccessRequest

    return BuyAccessRequest(
        adapter=adapter,
        amount_usd=amount,
        purpose="buy apify access",
        sharing=list(sharing),
        renew_access_id=renew,
        idempotency_key=key or uuid.uuid4().hex,
        quote_only=quote_only,
    )


def _inner():
    return httpx2.ASGITransport(app=FakeApify(token=TOKEN))


async def _abuy(service, req, caller=None):
    from src.wallet.access import buy_access

    return await buy_access(caller or _caller(), req, service=service, inner=_inner())


def _buy(service, req=None, caller=None):
    return asyncio.run(asyncio.wait_for(_abuy(service, req or _request(), caller), 60))


def _refused(fn) -> Refusal:
    with pytest.raises(WalletRefused) as exc:
        fn()
    return exc.value.code


def _counts(repo):
    return {table: _count(repo, table) for table in ACCESS_TABLES}


def _expire_lease(access_repo, credential_id):
    with access_repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE access_credentials SET operation_expires_at = :t WHERE id = :id"),
            {"t": datetime.now(UTC) - timedelta(seconds=1), "id": credential_id},
        )


def _resume(credential_id, service):
    from src.wallet.access_provision import resume

    return asyncio.run(asyncio.wait_for(resume(credential_id, inner=_inner(), service=service), 60))


def _crash_after(cls, name):
    original = getattr(cls, name)

    def crashing(self, *args, **kwargs):
        original(self, *args, **kwargs)
        raise Crash(name)

    return crashing


def _purchases(repo):
    with repo._engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(sa.text("SELECT * FROM wallet_purchases")).all()]


def test_buy_access_returns_no_token_anywhere(repo, access_repo, world, account, caplog):
    caplog.set_level(logging.DEBUG)
    view, created = _buy(_service(repo, account))
    assert created and view.status == "active"
    assert view.adapter == "apify" and view.is_manager is True
    assert view.buying_agent_id == "a1" and view.funding_user_id == "u1"
    assert view.purchase_state in ("signed", "settled") and view.purchase_id
    assert view.mcp_source_id == access_repo.get_access(view.access_id)["mcp_source_id"]
    assert view.balance_usd == "1" and view.balance_status == "ok"
    assert view.sharing.everyone is False and view.sharing.group_ids == [] and view.sharing.locked is False
    assert "apify_call_actor" in view.tools
    dumped = view.model_dump_json()
    assert TOKEN not in dumped and "wallet_access/" not in dumped
    assert TOKEN not in caplog.text
    assert _tables_containing(repo, TOKEN) == []
    for notice in repo.list_notices(limit=200):
        assert TOKEN not in str(notice)


def test_quote_only_creates_nothing(repo, access_repo, world, account):
    from src.wallet.service import PurchaseQuote

    signer = CountingSigner(account)
    before = _counts(repo)
    quote = _buy(_service(repo, account, signer=signer), _request(quote_only=True, sharing=["everyone"]))
    assert isinstance(quote, PurchaseQuote)
    assert quote.amount_usd == "1" and quote.network == BASE.caip2
    assert _counts(repo) == before
    assert signer.calls == 0


def test_quote_over_the_mandate_cap_is_refused_with_the_cap_code(repo, access_repo, world, account):
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE spending_mandates SET per_purchase_cap_atomic = 100"))
    refusal = _refused(lambda: _buy(_service(repo, account), _request(quote_only=True)))
    assert refusal is Refusal.over_purchase_cap


def test_quote_of_a_blocked_merchant_reports_the_block_before_any_cap(repo, access_repo, world, account, monkeypatch):
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE spending_mandates SET per_purchase_cap_atomic = 100"))
    monkeypatch.setattr(repo, "origin_blocked", lambda origin: True)
    refusal = _refused(lambda: _buy(_service(repo, account), _request(quote_only=True)))
    assert refusal is Refusal.merchant_blocked


def test_sharing_and_network_checked_before_any_row(repo, access_repo, world, account):
    service = _service(repo, account)
    before = _counts(repo)
    assert _refused(lambda: _buy(service, _request(adapter="nope"))) is Refusal.access_adapter_unknown
    assert _refused(lambda: _buy(service, _request(amount="1.5"))) is Refusal.invalid_access_amount
    assert _refused(lambda: _buy(service, _request(amount="0"))) is Refusal.invalid_access_amount
    assert _refused(lambda: _buy(service, _request(amount="many"))) is Refusal.invalid_access_amount
    assert _refused(lambda: _buy(service, _request(sharing=["group:g-x"]))) is Refusal.sharing_beyond_reach
    assert _refused(lambda: _buy(service, _request(sharing=["nobody"]))) is Refusal.invalid_sharing
    assert _refused(lambda: _buy(service, _request(sharing=["group: g1"]))) is Refusal.invalid_sharing
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE wallets SET network = 'base-sepolia'"))
    assert _refused(lambda: _buy(service, _request())) is Refusal.access_network_unavailable
    assert _counts(repo) == before


def test_group_within_reach_is_shared(repo, access_repo, world, account, monkeypatch):
    monkeypatch.setattr("src.wallet.access_policy._groups", lambda user_id: frozenset({"g1"}))
    view, _ = _buy(_service(repo, account), _request(sharing=["group:g1", "self"]))
    assert view.sharing.group_ids == ["g1"] and view.status == "active"


def test_retry_same_key_returns_same_access_without_payment(repo, access_repo, world, account):
    signer = CountingSigner(account)
    service = _service(repo, account, signer=signer)
    req = _request()
    first, created = _buy(service, req)
    again, created_again = _buy(service, req)
    assert created and not created_again
    assert again.access_id == first.access_id and again.purchase_id == first.purchase_id
    assert again.status == "active"
    assert signer.calls == 1
    assert _count(repo, "wallet_purchases") == 1


def test_retry_with_different_sharing_conflicts(repo, access_repo, world, account):
    service = _service(repo, account)
    key = uuid.uuid4().hex
    _buy(service, _request(key=key))
    assert _refused(lambda: _buy(service, _request(key=key, sharing=["everyone"]))) is Refusal.idempotency_conflict
    assert _count(repo, "access_credentials") == 1


def test_duplicate_access_purchase_within_window_refused(repo, access_repo, world, account):
    signer = CountingSigner(account)
    service = _service(repo, account, signer=signer)
    _buy(service)
    assert _refused(lambda: _buy(service)) is Refusal.duplicate_intent
    assert signer.calls == 1
    failed = [a for a in access_repo.list_accesses() if a["status"] == "failed"]
    assert len(failed) == 1


def _barrier_open(monkeypatch, parties):
    from src.repositories.wallet_access_pg import WalletAccessPgRepository

    original = WalletAccessPgRepository.open_operation
    before = threading.Barrier(parties, timeout=30)
    after = threading.Barrier(parties, timeout=30)

    def gated(self, **kwargs):
        before.wait()
        try:
            return original(self, **kwargs)
        finally:
            after.wait()

    monkeypatch.setattr(WalletAccessPgRepository, "open_operation", gated)


def _threads(*jobs):
    results: list = [None] * len(jobs)

    def run(i, job):
        try:
            results[i] = job()
        except BaseException as exc:  # noqa: BLE001
            results[i] = exc

    threads = [threading.Thread(target=run, args=(i, job)) for i, job in enumerate(jobs)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(90)
    return results


def test_concurrent_same_key_retries_one_payment(repo, access_repo, world, account, monkeypatch):
    signer = CountingSigner(account)
    service = _service(repo, account, signer=signer)
    req = _request()
    _barrier_open(monkeypatch, 2)
    results = _threads(lambda: _buy(service, req), lambda: _buy(service, req))
    assert all(isinstance(r, tuple) for r in results), results
    assert sorted(created for _, created in results) == [False, True]
    assert len({view.access_id for view, _ in results}) == 1
    assert signer.calls == 1
    assert _count(repo, "wallet_purchases") == 1


def test_concurrent_renewals_one_payment(repo, access_repo, world, account, monkeypatch):
    signer = CountingSigner(account)
    service = _service(repo, account, signer=signer)
    first, _ = _buy(service)
    _barrier_open(monkeypatch, 2)
    results = _threads(
        lambda: _buy(service, _request(renew=first.access_id), _caller(session_id="s1")),
        lambda: _buy(service, _request(renew=first.access_id), _caller(session_id="s2")),
    )
    winners = [r for r in results if isinstance(r, tuple)]
    losers = [r for r in results if isinstance(r, WalletRefused)]
    assert len(winners) == 1 and len(losers) == 1, results
    assert losers[0].code is Refusal.renewal_in_flight
    assert signer.calls == 2
    assert _count(repo, "wallet_purchases") == 2
    assert [c["status"] for c in access_repo.credentials(first.access_id)] == ["superseded", "active"]


def test_expired_lease_holder_cannot_pay(repo, access_repo, world, account):
    from src.wallet.access_provision import resume
    from src.wallet.service import WalletService

    class Paused(WalletService):
        hook = None

        async def purchase(self, spender, req, capture=None):
            hook, type(self).hook = type(self).hook, None
            if hook is not None:
                await hook(req)
            return await super().purchase(spender, req, capture)

    signer = CountingSigner(account)
    service = _service(repo, account, signer=signer, cls=Paused)
    first, _ = _buy(service)
    seen: dict = {}

    async def reconciler_then_rival(req):
        seen["a"] = req.access_credential_id
        _expire_lease(access_repo, req.access_credential_id)
        abandoned = await resume(req.access_credential_id, inner=_inner(), service=service)
        assert (abandoned.status, abandoned.reason) == ("failed", "abandoned")
        seen["b"] = await _abuy(service, _request(renew=first.access_id), _caller(session_id="s2"))

    Paused.hook = reconciler_then_rival
    view, created = _buy(service, _request(renew=first.access_id), _caller(session_id="s1"))
    assert not created and view.access_id == first.access_id and view.status == "active"
    rival, _ = seen["b"]
    assert rival.purchase_id == view.purchase_id
    assert signer.calls == 2
    assert repo.purchase_for_credential(seen["a"]) is None
    assert access_repo.credential(seen["a"])["failure_reason"] == "abandoned"
    assert len(_purchases(repo)) == 2


def test_renewal_replay_finds_any_generation(repo, access_repo, world, account):
    signer = CountingSigner(account)
    service = _service(repo, account, signer=signer)
    first_req = _request()
    first, _ = _buy(service, first_req)
    renew_req = _request(renew=first.access_id)
    renewed, created = _buy(service, renew_req)
    assert created and renewed.access_id == first.access_id and renewed.purchase_id != first.purchase_id
    again, created_again = _buy(service, renew_req)
    original, created_original = _buy(service, first_req)
    assert not created_again and not created_original
    assert again.access_id == original.access_id == first.access_id
    assert again.purchase_id == renewed.purchase_id and original.purchase_id == first.purchase_id
    assert signer.calls == 2


def test_refused_purchase_releases_slot(repo, access_repo, world, account):
    def reject(*args, **kwargs):
        raise WalletRefused(Refusal.intent_rejected)

    service = _service(repo, account)
    refusing = _service(repo, account, intent_check=reject)
    assert _refused(lambda: _buy(refusing)) is Refusal.intent_rejected
    assert [a["status"] for a in access_repo.list_accesses()] == ["failed"]
    first, _ = _buy(service)
    assert _refused(lambda: _buy(refusing, _request(renew=first.access_id))) is Refusal.intent_rejected
    failed = access_repo.credentials(first.access_id)[-1]
    assert (failed["status"], failed["failure_reason"]) == ("failed", "purchase_refused")
    assert access_repo.get_access(first.access_id)["status"] == "active"
    renewed, created = _buy(service, _request(renew=first.access_id))
    assert created and renewed.status == "active"


def test_chain_unavailable_buy_replays_as_released_purchase_and_a_new_key_buys(repo, access_repo, world, account):
    import sqlalchemy as sa

    from src.wallet.chain import ChainUnavailable

    signer = CountingSigner(account)
    down = _service(repo, account, signer=signer)
    down._chain_override = FakeChain(unavailable=True)
    req = _request()
    with pytest.raises(ChainUnavailable):
        _buy(down, req)
    replay, created = _buy(_service(repo, account, signer=signer), req)
    assert created is False
    assert replay.purchase_state == "released"
    with repo._engine.connect() as conn:
        rows = conn.execute(sa.text('SELECT state, refusal, "authorization" FROM wallet_purchases')).all()
    assert [tuple(r) for r in rows] == [("released", "chain_unavailable", None)]
    assert signer.calls == 0
    fresh, created_fresh = _buy(_service(repo, account, signer=signer))
    assert created_fresh and fresh.access_id != replay.access_id
    assert fresh.purchase_state in ("signed", "settled")


def test_renewal_by_non_manager_refused(repo, access_repo, world, account):
    service = _service(repo, account)
    first, _ = _buy(service)
    before = _count(repo, "access_credentials")
    other_agent = _caller(agent_id="a2")
    assert _refused(lambda: _buy(service, _request(renew=first.access_id), other_agent)) is Refusal.access_not_found
    for_other_user = _caller(user_id="u2", funding="u2")
    assert _refused(lambda: _buy(service, _request(renew=first.access_id), for_other_user)) is Refusal.access_not_found
    assert _refused(lambda: _buy(service, _request(renew="missing"))) is Refusal.access_not_found
    assert _count(repo, "access_credentials") == before


def test_renewal_of_revoked_access_refused(repo, access_repo, world, account):
    signer = CountingSigner(account)
    service = _service(repo, account, signer=signer)
    first, _ = _buy(service)
    assert access_repo.revoke(first.access_id, "finance", "done")
    assert _refused(lambda: _buy(service, _request(renew=first.access_id))) is Refusal.access_revoked
    assert len(access_repo.credentials(first.access_id)) == 1
    assert signer.calls == 1


def test_person_without_agent_cannot_buy(repo, access_repo, world, account):
    before = _counts(repo)
    person = _caller(agent_id=None, session_id=None, human=True)
    assert _refused(lambda: _buy(_service(repo, account), caller=person)) is Refusal.no_active_mandate
    unresolved = _caller(funding=None)
    assert _refused(lambda: _buy(_service(repo, account), caller=unresolved)) is Refusal.caller_unresolved
    assert _counts(repo) == before


BOUNDARIES = [
    ("access", "open_operation", "failed", 0),
    ("wallet", "reserve_purchase", "failed", 0),
    ("wallet", "mark_signed", "active", 1),
    ("access", "store_recovery", "active", 1),
    ("wallet", "record_send", "active", 1),
    ("access", "store_credential", "active", 1),
    ("access", "activate_credential", "active", 1),
]


@pytest.mark.parametrize(("owner", "boundary", "final", "signatures"), BOUNDARIES)
def test_crash_at_every_boundary_recovers(
    owner, boundary, final, signatures, repo, access_repo, world, account, monkeypatch
):
    from src.repositories.wallet_access_pg import WalletAccessPgRepository
    from src.repositories.wallet_pg import WalletPgRepository

    cls = WalletAccessPgRepository if owner == "access" else WalletPgRepository
    signer = CountingSigner(account)
    service = _service(repo, account, signer=signer)
    restore = getattr(cls, boundary)
    monkeypatch.setattr(cls, boundary, _crash_after(cls, boundary))
    req = _request()
    with pytest.raises(Crash):
        _buy(service, req)
    monkeypatch.setattr(cls, boundary, restore)
    credential = access_repo.credential_by_key("u1", req.idempotency_key)
    _expire_lease(access_repo, credential["id"])
    result = _resume(credential["id"], service)
    if boundary == "reserve_purchase":
        assert result.status == "waiting"
        repo.release_stale_reserved(datetime.now(UTC) + timedelta(hours=1), 0)
        _expire_lease(access_repo, credential["id"])
        result = _resume(credential["id"], service)
    access = access_repo.get_access(credential["access_id"])
    assert access["status"] == final
    assert result.status == ("active" if final == "active" else "failed")
    assert signer.calls == signatures
    view, created = _buy(service, req)
    assert not created and view.status == final
    assert signer.calls == signatures
    assert _tables_containing(repo, TOKEN) == []


def test_view_balance_unknown_after_failed_poll(repo, access_repo, world, account):
    from src.wallet.access import access_view

    view, _ = _buy(_service(repo, account))
    assert view.balance_status == "ok"
    active = access_repo.active_credential(view.access_id)
    access_repo.record_balance(active["id"], None, datetime.now(UTC))
    again = access_view(view.access_id, _caller())
    assert again.balance_status == "unknown"
    assert again.balance_usd == "1" and again.balance_observed_at is not None


def test_replay_by_other_agent_of_same_funding_user_conflicts(repo, access_repo, world, account):
    service = _service(repo, account)
    req = _request()
    _buy(service, req)
    assert _refused(lambda: _buy(service, req, _caller(agent_id="a2"))) is Refusal.idempotency_conflict


@pytest.mark.parametrize("case", ["switch_off", "frozen", "halted", "no_mandate"])
def test_cheap_prechecks_before_any_row(case, repo, access_repo, world, account):
    service = _service(repo, account)
    caller = _caller()
    expected = {
        "switch_off": Refusal.wallet_disabled,
        "frozen": Refusal.wallet_frozen,
        "halted": Refusal.wallet_halted,
        "no_mandate": Refusal.no_active_mandate,
    }[case]
    if case == "switch_off":
        service._spending_enabled = lambda: False
    elif case == "frozen":
        with repo._engine.begin() as conn:
            conn.execute(sa.text("UPDATE wallets SET status = 'frozen'"))
    elif case == "halted":
        with repo._engine.begin() as conn:
            conn.execute(sa.text("UPDATE wallets SET scan_halted_reason = 'gap'"))
    else:
        caller = _caller(session_id="s3")
    before = _counts(repo)
    assert _refused(lambda: _buy(service, _request(), caller)) is expected
    assert _counts(repo) == before


def test_replay_skips_prechecks(repo, access_repo, world, account):
    service = _service(repo, account)
    req = _request()
    first, _ = _buy(service, req)
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE wallets SET status = 'frozen'"))
    again, created = _buy(service, req)
    assert not created and again.access_id == first.access_id


def test_renewal_with_sharing_refused(repo, access_repo, world, account):
    service = _service(repo, account)
    first, _ = _buy(service)
    before = _counts(repo)
    for sharing in (["everyone"], ["group:g1"]):
        assert _refused(lambda s=sharing: _buy(service, _request(renew=first.access_id, sharing=s))) is (
            Refusal.invalid_sharing
        )
    assert _counts(repo) == before
    renewed, created = _buy(service, _request(renew=first.access_id, sharing=["self"]))
    assert created and renewed.status == "active"


def test_access_bought_from_a_shared_budget_belongs_to_the_spender_and_records_the_payer(
    repo, access_repo, account, world, monkeypatch
):
    with repo._engine.begin() as conn:
        for uid in ("u1", "u2"):
            conn.execute(
                sa.text("INSERT INTO users (id, email, name, active) VALUES (:i, :e, :n, TRUE)"),
                {"i": uid, "e": f"{uid}@example.com", "n": f"Name {uid}"},
            )
        conn.execute(
            sa.text("INSERT INTO agents (id, owner_user_id, name, slug) VALUES ('a1', 'u1', 'Agent', 'agent')")
        )
    standing = _mandate(repo, world["wallet"], None)
    repo.update_mandate(
        standing["id"],
        funding_user_id="u1",
        expected_revision=1,
        values={},
        now=datetime.now(UTC),
        widening=False,
        spenders=[("user", "u2")],
    )
    monkeypatch.setattr("src.wallet.runnable.can_run_agent", lambda user_id, agent_id: True)
    caller = _caller(user_id="u2", funding="u2", session_id="s9")

    view, created = _buy(_service(repo, account), caller=caller)

    assert created is True
    assert (view.manager_user_id, view.funding_user_id) == ("u2", "u1")
    assert view.funding is not None and view.funding.source == "shared"
    credential = access_repo.credentials(view.access_id)[-1]
    assert (credential["payer_user_id"], credential["spent_by_user_id"], credential["mandate_id"]) == (
        "u1",
        "u2",
        standing["id"],
    )


def test_access_purchase_never_switches_payer_when_the_own_mandate_lapses_between_the_steps(
    repo, access_repo, account, world, monkeypatch
):
    from src.wallet.service import WalletService

    with repo._engine.begin() as conn:
        for uid in ("u1", "u2"):
            conn.execute(
                sa.text("INSERT INTO users (id, email, name, active) VALUES (:i, :e, :n, TRUE)"),
                {"i": uid, "e": f"{uid}@example.com", "n": f"Name {uid}"},
            )
        conn.execute(
            sa.text("INSERT INTO agents (id, owner_user_id, name, slug) VALUES ('a1', 'u1', 'Agent', 'agent')")
        )
    standing = _mandate(repo, world["wallet"], None)
    repo.update_mandate(
        standing["id"],
        funding_user_id="u1",
        expected_revision=1,
        values={},
        now=datetime.now(UTC),
        widening=False,
        spenders=[("user", "u2")],
    )
    repo.upsert_allowance("u2", 10 * USD, 100 * USD, False, "admin")
    own = repo.create_mandate(
        wallet_id=world["wallet"]["id"],
        funding_user_id="u2",
        agent_id="a1",
        session_id=None,
        task="own",
        amount_atomic=5 * USD,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    monkeypatch.setattr("src.wallet.runnable.can_run_agent", lambda user_id, agent_id: True)

    class RevokeBeforePurchase(WalletService):
        async def purchase(self, spender, req, capture=None):
            if not req.quote_only:
                repo.revoke_mandate(own["id"], "u2")
            return await super().purchase(spender, req, capture)

    caller = _caller(user_id="u2", funding="u2", session_id="s9")
    before = _counts(repo)

    code = _refused(lambda: _buy(_service(repo, account, cls=RevokeBeforePurchase), caller=caller))

    assert code is Refusal.no_active_mandate
    with repo._engine.connect() as conn:
        owner_rows = conn.execute(
            sa.text("SELECT count(*) FROM wallet_purchases WHERE funding_user_id = 'u1'")
        ).scalar_one()
    assert owner_rows == 0
    assert _counts(repo)["wallet_purchases"] == before["wallet_purchases"]
