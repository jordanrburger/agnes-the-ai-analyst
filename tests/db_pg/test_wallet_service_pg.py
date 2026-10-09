from __future__ import annotations

import asyncio
import dataclasses
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import sqlalchemy as sa
from eth_account import Account

from src.wallet.refusals import Refusal, WalletRefused
from tests.db_pg._schema_replay import migrate_to_head
from tests.wallet.fake_chain import FakeChain
from tests.wallet.fake_merchant import MERCHANT_ORIGIN, MERCHANT_PAY_TO, FakeMerchant

REPO_ROOT = Path(__file__).resolve().parents[2]
USD = 1_000_000
URL = MERCHANT_ORIGIN + "/data"


class CountingSigner:
    def __init__(self, account):
        from src.wallet.signer import OperatingSigner

        self._inner = OperatingSigner(account.key.hex())
        self.address = self._inner.address
        self.calls = 0

    def sign_authorization(self, auth, token_name, token_version, network):
        self.calls += 1
        return self._inner.sign_authorization(auth, token_name, token_version, network)


class Intent:
    def __init__(self, error=None):
        self.calls = 0
        self.error = error

    def __call__(self, *args, **kwargs):
        self.calls += 1
        if self.error is not None:
            raise self.error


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
def account():
    return Account.create()


@pytest.fixture
def world(repo, account):
    wallet = repo.create_wallet(account.address, "base-sepolia", "0x036CbD53842c5426634e7929541eC2318f3dCF7e")
    repo.upsert_allowance("u1", 10 * USD, 100 * USD, False, "admin")
    mandate = repo.create_mandate(
        wallet_id=wallet["id"],
        funding_user_id="u1",
        agent_id="a1",
        session_id="s1",
        task="research the market",
        amount_atomic=5 * USD,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    return {"wallet": wallet, "mandate": mandate}


def _service(repo, merchant, account, *, chain=None, intent=None, signer=None, enabled=True):
    from src.wallet.service import WalletService

    return WalletService(
        repo=repo,
        http_client_factory=merchant.client,
        chain=chain or FakeChain(),
        signer=signer or CountingSigner(account),
        manifest_fetcher=merchant.fetch_manifest,
        intent_check=intent or Intent(),
        spending_enabled=lambda: enabled,
        turn_reader=lambda session_id: None,
    )


def _spender():
    from src.wallet.service import Spender

    return Spender(agent_id="a1", session_id="s1", spender_user_id="u1")


def _request(url=None, *, key=None, max_usd="1", headers=None, body=None, method="GET"):
    from src.wallet.service import PurchaseRequest

    return PurchaseRequest(
        url=url or f"{URL}?n={uuid.uuid4().hex}",
        method=method,
        body=body,
        headers=headers or {"accept": "application/json"},
        max_amount_usd=max_usd,
        purpose="buy a dataset",
        expected_deliverable="json data",
        idempotency_key=key or uuid.uuid4().hex,
    )


def _purchase(service, req):
    return asyncio.run(service.purchase(_spender(), req))


def _row(repo, purchase_id):
    with repo._engine.connect() as conn:
        return dict(
            conn.execute(sa.text("SELECT * FROM wallet_purchases WHERE id = :i"), {"i": purchase_id}).one()._mapping
        )


def _count(repo, table):
    with repo._engine.connect() as conn:
        return conn.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar_one()


def _refusal(fn):
    with pytest.raises(WalletRefused) as exc:
        fn()
    return exc.value.code


@pytest.mark.parametrize("version", [1, 2])
def test_happy_path_returns_body_and_stays_signed_until_chain(repo, world, account, version):
    merchant = FakeMerchant(version=version)
    signer = CountingSigner(account)
    service = _service(repo, merchant, account, signer=signer)

    outcome = _purchase(service, _request())

    assert outcome.paid is True
    assert outcome.status == 200
    assert outcome.body == merchant.body
    assert outcome.state == "signed"
    assert outcome.amount_usd == "0.25"
    assert outcome.truncated is False
    assert signer.calls == 1
    assert [p.valid for p in merchant.paid] == [True]
    assert merchant.paid[0].payer.lower() == account.address.lower()
    row = _row(repo, outcome.purchase_id)
    assert row["state"] == "signed"
    assert row["amount_atomic"] == 250_000
    assert row["send_attempts"] == 1
    assert row["nonce"] == merchant.paid[0].nonce
    assert row["response_status"] == 200
    assert bytes(row["response_body"]) == merchant.body
    assert row["merchant_claim"]["success"] is True
    assert row["session_id"] == "s1"
    notices = _count(repo, "wallet_notices")
    assert notices == 1


def test_non_402_returns_unpaid(repo, world, account):
    merchant = FakeMerchant()
    outcome = _purchase(_service(repo, merchant, account), _request(MERCHANT_ORIGIN + "/free"))
    assert outcome.paid is False
    assert outcome.purchase_id is None
    assert outcome.status == 200
    assert outcome.body == merchant.body
    assert _count(repo, "wallet_purchases") == 0
    assert _count(repo, "merchants") == 0


@pytest.mark.parametrize(
    "over",
    [
        {"network": "eip155:8453"},
        {"asset": "0x" + "11" * 20},
        {"manifest": {"payment": {"payTo": "0x" + "22" * 20}}},
        {"price_atomic": 2 * USD},
    ],
    ids=["wrong_network", "wrong_asset", "payee_mismatch", "over_max"],
)
def test_refuses_before_signing_when_terms_disagree(repo, world, account, over):
    merchant = FakeMerchant(**over)
    signer = CountingSigner(account)
    service = _service(repo, merchant, account, signer=signer)
    code = _refusal(lambda: _purchase(service, _request()))
    expected = {
        "network": Refusal.unsupported_terms,
        "asset": Refusal.unsupported_terms,
        "manifest": Refusal.payee_mismatch,
        "price_atomic": Refusal.over_max_amount,
    }[next(iter(over))]
    assert code == expected
    assert signer.calls == 0
    assert merchant.paid == []
    assert _count(repo, "wallet_purchases") == 0


def _base_world(repo, account):
    from src.wallet.networks import network_for

    base = network_for("base")
    wallet = repo.create_wallet(account.address, base.key, base.usdc)
    repo.create_mandate(
        wallet_id=wallet["id"],
        funding_user_id="u1",
        agent_id="a1",
        session_id="s1",
        task="research the market",
        amount_atomic=5 * USD,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    return base


@pytest.mark.parametrize("version", [1, 2])
def test_base_wallet_pays_only_mainnet_usdc(repo, world, account, version):
    base = _base_world(repo, account)
    merchant = FakeMerchant(
        version=version,
        network=base.caip2 if version == 2 else base.v1_name,
        asset=base.usdc,
        chain_id=base.chain_id,
    )
    signer = CountingSigner(account)
    chain = FakeChain(chain_id_value=base.chain_id)
    outcome = _purchase(_service(repo, merchant, account, signer=signer, chain=chain), _request())
    assert outcome.paid is True
    assert [p.valid for p in merchant.paid] == [True]
    assert signer.calls == 1


def test_rpc_on_another_chain_refuses_before_signing_and_releases(repo, world, account):
    base = _base_world(repo, account)
    merchant = FakeMerchant(network=base.caip2, asset=base.usdc, chain_id=base.chain_id)
    signer = CountingSigner(account)
    with pytest.raises(WalletRefused) as exc:
        _purchase(_service(repo, merchant, account, signer=signer, chain=FakeChain()), _request())
    assert exc.value.code is Refusal.chain_unavailable
    assert "84532" in exc.value.detail
    assert signer.calls == 0
    assert merchant.paid == []
    with repo._engine.connect() as conn:
        rows = conn.execute(sa.text("SELECT state, refusal FROM wallet_purchases")).all()
    assert [tuple(r) for r in rows] == [("released", "chain_unavailable")]


@pytest.mark.parametrize("failing", ["chain_id", "token_domain"])
def test_unreachable_rpc_releases_as_chain_unavailable_and_replays_that_name(repo, world, account, failing):
    from src.wallet.chain import ChainUnavailable

    if failing == "chain_id":
        chain = FakeChain(unavailable=True)
    else:
        chain = FakeChain(domain_error=ChainUnavailable("token domain undecodable"))
    merchant = FakeMerchant()
    signer = CountingSigner(account)
    req = _request()
    with pytest.raises(ChainUnavailable):
        _purchase(_service(repo, merchant, account, signer=signer, chain=chain), req)
    with repo._engine.connect() as conn:
        rows = conn.execute(sa.text("SELECT state, refusal FROM wallet_purchases")).all()
    assert [tuple(r) for r in rows] == [("released", "chain_unavailable")]
    with pytest.raises(WalletRefused) as exc:
        _purchase(_service(repo, merchant, account, signer=signer), req)
    assert exc.value.code is Refusal.purchase_released
    assert "(chain_unavailable)" in exc.value.detail
    assert "signing_unavailable" not in exc.value.detail
    assert signer.calls == 0
    assert merchant.paid == []


def test_signer_mismatch_releases_as_signing_unavailable(repo, world, account):
    from src.wallet.signer import SignerMismatch

    class MismatchedSigner(CountingSigner):
        def sign_authorization(self, auth, token_name, token_version, network):
            self.calls += 1
            raise SignerMismatch("authorization is not from the operating address")

    merchant = FakeMerchant()
    req = _request()
    with pytest.raises(SignerMismatch):
        _purchase(_service(repo, merchant, account, signer=MismatchedSigner(account)), req)
    with repo._engine.connect() as conn:
        rows = conn.execute(sa.text("SELECT state, refusal FROM wallet_purchases")).all()
    assert [tuple(r) for r in rows] == [("released", "signing_unavailable")]
    with pytest.raises(WalletRefused) as exc:
        _purchase(_service(repo, merchant, account), req)
    assert exc.value.code is Refusal.purchase_released
    assert "(signing_unavailable)" in exc.value.detail
    assert merchant.paid == []


def test_default_chain_is_the_wallets_network(repo, world, account, monkeypatch):
    base = _base_world(repo, account)
    asked: list[str] = []

    def chain_for(network):
        asked.append(network)
        return FakeChain(chain_id_value=base.chain_id)

    monkeypatch.setattr("src.wallet.chain.chain_client", chain_for)
    merchant = FakeMerchant(network=base.caip2, asset=base.usdc, chain_id=base.chain_id)
    service = _service(repo, merchant, account)
    service._chain_override = None
    assert _purchase(service, _request()).paid is True
    assert asked == ["base"]


def test_halted_wallet_refuses_before_contacting_the_merchant(repo, world, account):
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE wallets SET scan_halted_reason = 'cursor hash changed'"))
    merchant = FakeMerchant()
    code = _refusal(lambda: _purchase(_service(repo, merchant, account), _request()))
    assert code is Refusal.wallet_halted
    assert merchant.requests == []


def test_base_wallet_refuses_a_sepolia_requirement(repo, world, account):
    _base_world(repo, account)
    merchant = FakeMerchant()
    signer = CountingSigner(account)
    code = _refusal(lambda: _purchase(_service(repo, merchant, account, signer=signer), _request()))
    assert code == Refusal.unsupported_terms
    assert signer.calls == 0
    assert merchant.paid == []


def _quote(req):
    return dataclasses.replace(req, quote_only=True)


@pytest.mark.parametrize("version", [1, 2])
def test_quote_returns_terms_without_signing_or_reserving(repo, world, account, version):
    from src.wallet.service import PurchaseQuote

    merchant = FakeMerchant(version=version)
    signer = CountingSigner(account)
    intent = Intent()
    service = _service(repo, merchant, account, signer=signer, intent=intent)
    req = _quote(_request())

    quote = _purchase(service, req)

    assert isinstance(quote, PurchaseQuote)
    assert quote.amount_usd == "0.25"
    assert quote.pay_to == MERCHANT_PAY_TO.lower()
    assert quote.network == "eip155:84532"
    assert quote.asset == "0x036CbD53842c5426634e7929541eC2318f3dCF7e".lower()
    assert quote.merchant["origin"] == MERCHANT_ORIGIN
    assert quote.resource
    assert signer.calls == 0
    assert intent.calls == 0
    assert merchant.paid == []
    assert len(merchant.requests) == 1
    assert _count(repo, "wallet_purchases") == 0
    assert _count(repo, "merchants") == 1

    bought = _purchase(service, dataclasses.replace(req, quote_only=False))
    assert bought.paid is True and signer.calls == 1


def test_quote_refuses_over_max_and_blocked_like_a_purchase(repo, world, account):
    merchant = FakeMerchant(price_atomic=2 * USD)
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _quote(_request()))) == Refusal.over_max_amount
    assert _count(repo, "wallet_purchases") == 0


def test_quote_of_free_resource_returns_it_unpaid(repo, world, account):
    merchant = FakeMerchant()
    outcome = _purchase(_service(repo, merchant, account), _quote(_request(MERCHANT_ORIGIN + "/free")))
    assert outcome.paid is False and outcome.status == 200 and outcome.body == merchant.body


def test_quote_needs_mandate_and_switch(repo, world, account):
    merchant = FakeMerchant()
    assert _refusal(lambda: _purchase(_service(repo, merchant, account, enabled=False), _quote(_request()))) == (
        Refusal.wallet_disabled
    )
    repo.revoke_mandate(world["mandate"]["id"], "admin")
    assert _refusal(lambda: _purchase(_service(repo, merchant, account), _quote(_request()))) == (
        Refusal.no_active_mandate
    )
    assert merchant.requests == []


@pytest.mark.parametrize("max_usd", ["0", "", "0.00"])
def test_quote_without_a_caller_maximum_returns_the_price(repo, world, account, max_usd):
    from src.wallet.service import PurchaseQuote

    merchant = FakeMerchant()
    quote = _purchase(_service(repo, merchant, account), _quote(_request(max_usd=max_usd)))
    assert isinstance(quote, PurchaseQuote)
    assert quote.amount_usd == "0.25"
    assert _count(repo, "wallet_purchases") == 0


@pytest.mark.parametrize("max_usd", ["0", "", "-1"])
def test_paid_call_still_needs_a_positive_maximum(repo, world, account, max_usd):
    from src.wallet.service import InvalidPurchaseRequest

    merchant = FakeMerchant()
    with pytest.raises(InvalidPurchaseRequest):
        _purchase(_service(repo, merchant, account), _request(max_usd=max_usd))
    assert merchant.requests == []


def test_quote_with_a_negative_maximum_is_invalid(repo, world, account):
    from src.wallet.service import InvalidPurchaseRequest

    with pytest.raises(InvalidPurchaseRequest):
        _purchase(_service(repo, FakeMerchant(), account), _quote(_request(max_usd="-1")))


def test_quote_refuses_over_the_mandate_per_purchase_cap_like_a_purchase(repo, world, account):
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE spending_mandates SET per_purchase_cap_atomic = 100000"))
    merchant = FakeMerchant()
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _quote(_request()))) == Refusal.over_purchase_cap
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    assert merchant.paid == []


def test_quote_refuses_over_the_merchant_published_maximum_like_a_purchase(repo, world, account):
    merchant = FakeMerchant(
        manifest={"service": "Data Co", "payment": {"payTo": MERCHANT_PAY_TO, "max_per_call_usd": "0.1"}}
    )
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _quote(_request()))) == Refusal.over_purchase_cap
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    assert merchant.paid == []


def test_quote_refuses_over_the_instance_ceiling_like_a_purchase(repo, world, account, monkeypatch):
    from src.wallet import service as service_mod
    from src.wallet.limits import ReservationSettings

    monkeypatch.setattr(service_mod, "_reservation_settings", lambda: ReservationSettings(600, 100_000, 60))
    merchant = FakeMerchant()
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _quote(_request()))) == Refusal.over_instance_ceiling
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_instance_ceiling
    assert merchant.paid == []


@pytest.mark.parametrize(
    "over",
    [{"method": "G E T"}, {"url": "http://merchant.test/x"}, {"max_usd": "abc"}],
)
def test_invalid_input_raises_invalid_purchase_request(repo, world, account, over):
    from src.wallet.service import InvalidPurchaseRequest

    merchant = FakeMerchant()
    kwargs = {"max_usd": over.get("max_usd", "1"), "method": over.get("method", "GET")}
    req = _request(over.get("url"), **kwargs)
    with pytest.raises(InvalidPurchaseRequest):
        _purchase(_service(repo, merchant, account), req)
    assert merchant.requests == []


def test_intent_rejection_refuses_before_reserving(repo, world, account):
    merchant = FakeMerchant()
    signer = CountingSigner(account)
    intent = Intent(WalletRefused(Refusal.intent_rejected, "off task"))
    service = _service(repo, merchant, account, signer=signer, intent=intent)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.intent_rejected
    assert signer.calls == 0
    assert _count(repo, "wallet_purchases") == 0


def test_disabled_switch_refuses(repo, world, account):
    merchant = FakeMerchant()
    service = _service(repo, merchant, account, enabled=False)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.wallet_disabled
    assert merchant.requests == []


def test_no_mandate_refuses_before_contacting_merchant(repo, world, account):
    repo.revoke_mandate(world["mandate"]["id"], "admin")
    merchant = FakeMerchant()
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.no_active_mandate
    assert merchant.requests == []


def test_timeout_retries_same_authorization(repo, world, account):
    merchant = FakeMerchant(paid_script=["timeout", "error500", "timeout"])
    signer = CountingSigner(account)
    outcome = _purchase(_service(repo, merchant, account, signer=signer), _request())
    assert signer.calls == 1
    assert len(merchant.paid) == 3
    assert len({p.nonce for p in merchant.paid}) == 1
    assert len({p.header_value for p in merchant.paid}) == 1
    row = _row(repo, outcome.purchase_id)
    assert row["send_attempts"] == 3
    assert row["state"] == "signed"
    assert outcome.state == "signed"
    assert outcome.status is None


def test_retry_after_5xx_then_success(repo, world, account):
    merchant = FakeMerchant(paid_script=["error500", "ok"])
    outcome = _purchase(_service(repo, merchant, account), _request())
    assert outcome.status == 200
    assert _row(repo, outcome.purchase_id)["send_attempts"] == 2


def test_retry_by_idempotency_key_resends_stored_request_and_authorization(repo, world, account):
    merchant = FakeMerchant(paid_script=["timeout", "timeout", "timeout", "ok"])
    signer = CountingSigner(account)
    service = _service(repo, merchant, account, signer=signer)
    req = _request(method="POST", body=b'{"q": 1}', headers={"content-type": "application/json"})
    first = _purchase(service, req)
    assert first.status is None

    second = _purchase(service, req)

    assert second.purchase_id == first.purchase_id
    assert second.status == 200
    assert second.body == merchant.body
    assert signer.calls == 1
    assert len({p.header_value for p in merchant.paid}) == 1
    resent = merchant.requests[-1]
    assert resent["method"] == "POST"
    assert resent["body"] == b'{"q": 1}'
    assert resent["headers"]["content-type"] == "application/json"
    assert _row(repo, first.purchase_id)["send_attempts"] == 4


def test_retry_with_changed_request_conflicts(repo, world, account):
    merchant = FakeMerchant()
    service = _service(repo, merchant, account)
    key = uuid.uuid4().hex
    _purchase(service, _request(key=key))
    changed = _request(MERCHANT_ORIGIN + "/other", key=key)
    assert _refusal(lambda: _purchase(service, changed)) == Refusal.idempotency_conflict


def test_terminal_retry_never_reexecutes(repo, world, account):
    merchant = FakeMerchant()
    signer = CountingSigner(account)
    service = _service(repo, merchant, account, signer=signer)
    req = _request()
    first = _purchase(service, req)
    repo.mark_settled(first.purchase_id, uuid.uuid4().hex, "0x" + "aa" * 32, 10)
    seen = len(merchant.requests)

    again = _purchase(service, req)

    assert again.state == "settled"
    assert again.body == merchant.body
    assert again.paid is True
    assert len(merchant.requests) == seen
    assert signer.calls == 1

    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE wallet_purchases SET response_body = NULL WHERE id = :i"), {"i": first.purchase_id}
        )
    gone = _purchase(service, req)
    assert gone.state == "settled"
    assert gone.response_available is False
    assert gone.body is None
    assert len(merchant.requests) == seen


def test_retry_of_reserved_is_in_flight_and_refused_replays_refusal(repo, world, account):
    merchant = FakeMerchant()
    service = _service(repo, merchant, account, chain=FakeChain(domain_error=RuntimeError("crash")))
    req = _request()
    with pytest.raises(RuntimeError):
        _purchase(service, req)
    assert _refusal(lambda: _purchase(service, req)) == Refusal.purchase_in_flight
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE wallet_purchases SET state = 'refused', refusal = 'over_purchase_cap'"))
    assert _refusal(lambda: _purchase(service, req)) == Refusal.over_purchase_cap


def test_crash_boundaries(repo, world, account):
    from src.repositories.wallet_pg import WalletPgRepository

    merchant = FakeMerchant()
    signer = CountingSigner(account)

    crashing = _service(repo, merchant, account, signer=signer, chain=FakeChain(domain_error=RuntimeError("crash")))
    after_reserve = _request()
    with pytest.raises(RuntimeError):
        _purchase(crashing, after_reserve)
    healthy = _service(repo, merchant, account, signer=signer)
    assert _refusal(lambda: _purchase(healthy, after_reserve)) == Refusal.purchase_in_flight
    assert signer.calls == 0
    assert repo.release_stale_reserved(datetime.now(UTC) + timedelta(seconds=120), 60) == 1
    assert _refusal(lambda: _purchase(healthy, after_reserve)) == Refusal.purchase_released
    assert signer.calls == 0

    merchant.paid_script = ["crash"]
    after_sign = _request()
    with pytest.raises(RuntimeError):
        _purchase(healthy, after_sign)
    assert signer.calls == 1
    resumed = _purchase(healthy, after_sign)
    assert resumed.status == 200
    assert signer.calls == 1
    assert len({p.header_value for p in merchant.paid[-2:]}) == 1
    assert _row(repo, resumed.purchase_id)["state"] == "signed"

    class CrashOnRecord(WalletPgRepository):
        def record_send(self, *args, **kwargs):
            raise RuntimeError("crash")

    after_send = _request()
    with pytest.raises(RuntimeError):
        _purchase(_service(CrashOnRecord(repo._engine), merchant, account, signer=signer), after_send)
    assert signer.calls == 2
    before = len(merchant.paid)
    finished = _purchase(healthy, after_send)
    assert finished.status == 200
    assert signer.calls == 2
    assert merchant.paid[before].header_value == merchant.paid[before - 1].header_value
    row = _row(repo, finished.purchase_id)
    assert row["state"] == "signed"
    assert row["send_attempts"] == 1
    assert {r["state"] for r in repo.signed_purchases(world["wallet"]["id"])} == {"signed"}
    assert len(repo.signed_purchases(world["wallet"]["id"])) == 2


def test_redirect_returned_not_followed(repo, world, account):
    merchant = FakeMerchant()
    outcome = _purchase(_service(repo, merchant, account), _request(MERCHANT_ORIGIN + "/redirect"))
    assert outcome.paid is False
    assert outcome.status == 302
    assert outcome.headers["location"] == "https://elsewhere.test/x"
    assert len(merchant.requests) == 1


def test_agent_payment_headers_stripped(repo, world, account):
    merchant = FakeMerchant()
    headers = {
        "Authorization": "Bearer secret",
        "Cookie": "a=b",
        "X-PAYMENT": "forged",
        "Payment-Signature": "forged",
        "X-Payment-Response": "forged",
        "payment-response": "forged",
        "accept": "application/json",
    }
    outcome = _purchase(_service(repo, merchant, account), _request(headers=headers))
    assert outcome.status == 200
    first = merchant.requests[0]["headers"]
    for name in ("authorization", "cookie", "x-payment", "payment-signature", "x-payment-response", "payment-response"):
        assert name not in first
    assert first["accept"] == "application/json"
    stored = _row(repo, outcome.purchase_id)["request_headers"]
    assert set(stored) == {"accept"}
    assert [p.valid for p in merchant.paid] == [True]


def test_request_body_over_limit_refused(repo, world, account):
    merchant = FakeMerchant()
    req = _request(method="POST", body=b"x" * (1024 * 1024 + 1))
    assert _refusal(lambda: _purchase(_service(repo, merchant, account), req)) == Refusal.request_too_large
    assert merchant.requests == []


def test_response_over_cap_truncated_and_flagged(repo, world, account):
    merchant = FakeMerchant(body=b"y" * (10 * 1024 * 1024 + 10))
    outcome = _purchase(_service(repo, merchant, account), _request())
    assert outcome.truncated is True
    assert len(outcome.body) == 10 * 1024 * 1024
    row = _row(repo, outcome.purchase_id)
    assert row["response_truncated"] is True
    assert len(row["response_body"]) == 10 * 1024 * 1024


def test_large_paid_response_is_returned_on_a_key_retry(repo, world, account):
    merchant = FakeMerchant(body=b"z" * (2 * 1024 * 1024))
    service = _service(repo, merchant, account)
    req = _request()
    first = _purchase(service, req)
    seen = len(merchant.requests)

    again = _purchase(service, req)

    assert again.purchase_id == first.purchase_id
    assert again.response_available is True
    assert again.body == merchant.body
    assert again.truncated is False
    assert len(merchant.requests) == seen


def test_blocked_merchant_refused(repo, world, account):
    merchant = FakeMerchant()
    row, _ = repo.upsert_merchant(MERCHANT_ORIGIN, MERCHANT_PAY_TO, "base-sepolia", "a0")
    repo.set_merchant_status(row["id"], "blocked", "scam", None, None)
    signer = CountingSigner(account)
    service = _service(repo, merchant, account, signer=signer)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.merchant_blocked
    assert signer.calls == 0
    assert _count(repo, "wallet_purchases") == 0


@pytest.mark.parametrize(
    "variant",
    [
        "https://merchant.test:443",
        "https://MERCHANT.Test",
        "https://merchant.test.",
        "HTTPS://merchant.test",
        "https://Merchant.test.:443",
    ],
)
def test_origin_variant_of_a_blocked_merchant_is_refused(repo, world, account, variant):
    row, _ = repo.upsert_merchant(MERCHANT_ORIGIN, MERCHANT_PAY_TO.lower(), "base-sepolia", "a0")
    repo.set_merchant_status(row["id"], "blocked", "scam", None, None)
    signer = CountingSigner(account)
    service = _service(repo, FakeMerchant(), account, signer=signer)
    assert _refusal(lambda: _purchase(service, _request(f"{variant}/data"))) == Refusal.merchant_blocked
    assert signer.calls == 0
    assert _count(repo, "wallet_purchases") == 0
    assert _count(repo, "merchants") == 1


def test_new_payee_on_a_blocked_origin_variant_is_refused(repo, world, account):
    row, _ = repo.upsert_merchant(MERCHANT_ORIGIN, MERCHANT_PAY_TO.lower(), "base-sepolia", "a0")
    repo.set_merchant_status(row["id"], "blocked", "scam", None, None)
    signer = CountingSigner(account)
    service = _service(repo, FakeMerchant(pay_to="0x" + "77" * 20), account, signer=signer)
    assert _refusal(lambda: _purchase(service, _request("https://MERCHANT.test.:443/data"))) == Refusal.merchant_blocked
    assert signer.calls == 0


def test_idna_variant_of_a_blocked_merchant_is_refused(repo, world, account):
    row, _ = repo.upsert_merchant("https://xn--bcher-kva.test", MERCHANT_PAY_TO.lower(), "base-sepolia", "a0")
    repo.set_merchant_status(row["id"], "blocked", "scam", None, None)
    signer = CountingSigner(account)
    service = _service(repo, FakeMerchant(), account, signer=signer)
    assert _refusal(lambda: _purchase(service, _request("https://BÜCHER.test/data"))) == Refusal.merchant_blocked
    assert signer.calls == 0


def test_merchant_stored_through_a_variant_is_stored_canonical(repo, world, account):
    row, _ = repo.upsert_merchant("https://Merchant.Test.:443", MERCHANT_PAY_TO.lower(), "base-sepolia", "a0")
    assert row["origin"] == MERCHANT_ORIGIN
    repo.set_merchant_status(row["id"], "blocked", "scam", None, None)
    assert repo.origin_blocked("https://merchant.test:443") is True
    service = _service(repo, FakeMerchant(), account)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.merchant_blocked


def test_explicit_non_default_port_is_a_different_merchant(repo, world, account):
    row, _ = repo.upsert_merchant(MERCHANT_ORIGIN, MERCHANT_PAY_TO.lower(), "base-sepolia", "a0")
    repo.set_merchant_status(row["id"], "blocked", "scam", None, None)
    assert repo.origin_blocked("https://merchant.test:8443") is False


def test_manifest_fetched_on_first_sight_and_refreshed_daily(repo, world, account):
    merchant = FakeMerchant(
        manifest={"service": "Data Co", "payment": {"payTo": MERCHANT_PAY_TO, "max_per_call_usd": "2"}}
    )
    service = _service(repo, merchant, account)
    _purchase(service, _request())
    _purchase(service, _request())
    assert merchant.manifest_fetches == 1
    with repo._engine.connect() as conn:
        stored = dict(conn.execute(sa.text("SELECT * FROM merchants")).one()._mapping)
    assert stored["display_name"] == "Data Co"
    assert stored["published_max_atomic"] == 2 * USD
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE merchants SET manifest_fetched_at = now() - interval '25 hours'"))
    _purchase(service, _request())
    assert merchant.manifest_fetches == 2


def test_status_reports_mandate_usage(repo, world, account):
    merchant = FakeMerchant()
    service = _service(repo, merchant, account)
    outcome = _purchase(service, _request())
    status = asyncio.run(service.status(_spender()))
    assert status["mandate_id"] == world["mandate"]["id"]
    assert status["task"] == "research the market"
    assert status["outstanding_usd"] == "0.25"
    assert status["remaining_usd"] == "4.75"
    assert [r["purchase_id"] for r in status["recent"]] == [outcome.purchase_id]
    assert status["network"] == "base-sepolia"
    assert status["network_caip2"] == "eip155:84532"
    assert status["network_label"] == "Base Sepolia testnet"
    assert status["funds"] == "test"


def test_status_names_a_mainnet_wallet_as_real_funds_without_a_mandate(repo, account):
    from src.wallet.networks import BASE

    repo.create_wallet(account.address, BASE.key, BASE.usdc)
    service = _service(repo, FakeMerchant(), account)
    status = asyncio.run(service.status(_spender()))
    assert status["mandate_id"] is None
    assert status["network"] == "base"
    assert status["network_caip2"] == "eip155:8453"
    assert status["network_label"] == "Base mainnet"
    assert status["funds"] == "real"


def test_status_without_a_wallet_reports_the_configured_network(repo, account, monkeypatch):
    import src.wallet.service as service_module

    monkeypatch.setattr(
        service_module,
        "get_value",
        lambda section, key, default=None: "base" if (section, key) == ("wallet", "network") else default,
    )
    service = _service(repo, FakeMerchant(), account)
    status = asyncio.run(service.status(_spender()))
    assert status["network"] == "base"
    assert status["funds"] == "real"


def test_merchant_verifies_signature_against_token_domain(repo, world, account):
    merchant = FakeMerchant()
    service = _service(repo, merchant, account, chain=FakeChain(token_version="1"))
    outcome = _purchase(service, _request())
    assert outcome.status == 402
    assert [p.reason for p in merchant.paid] == ["signer is not payer"] * 3
    assert _row(repo, outcome.purchase_id)["state"] == "signed"


def test_signed_key_replay_after_delivery_returns_stored_response(repo, world, account):
    merchant = FakeMerchant()
    signer = CountingSigner(account)
    service = _service(repo, merchant, account, signer=signer)
    req = _request()
    first = _purchase(service, req)
    assert first.status == 200
    seen = len(merchant.requests)
    merchant.paid_script = ["reject402", "reject402", "reject402"]

    again = _purchase(service, req)

    assert again.purchase_id == first.purchase_id
    assert again.status == 200
    assert again.body == merchant.body
    assert again.state == "signed"
    assert len(merchant.requests) == seen
    assert signer.calls == 1
    row = _row(repo, first.purchase_id)
    assert row["response_status"] == 200
    assert bytes(row["response_body"]) == merchant.body
    assert row["merchant_claim"]["success"] is True
    assert row["send_attempts"] == 1


def test_same_key_race_signs_once(repo, world, account):
    merchant = FakeMerchant()
    signer = CountingSigner(account)
    barrier = threading.Barrier(2)

    def intent(*args, **kwargs):
        barrier.wait(timeout=30)

    service = _service(repo, merchant, account, signer=signer, intent=intent)
    req = _request()
    results: list[object] = []
    lock = threading.Lock()

    def worker():
        try:
            out: object = _purchase(service, req)
        except WalletRefused as exc:
            out = exc.code
        with lock:
            results.append(out)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)

    assert signer.calls == 1
    assert _count(repo, "wallet_purchases") == 1
    outcomes = [r for r in results if not isinstance(r, Refusal)]
    refusals = [r for r in results if isinstance(r, Refusal)]
    assert len(results) == 2
    assert outcomes and outcomes[0].status == 200
    assert refusals in ([Refusal.purchase_in_flight], [])
    assert len({o.purchase_id for o in outcomes}) == 1
    assert len({p.header_value for p in merchant.paid}) == 1


class SSRFTransport(httpx.AsyncBaseTransport):
    def __init__(self, merchant, *, on_paid_only):
        self._inner = httpx.ASGITransport(app=merchant)
        self._on_paid_only = on_paid_only

    async def handle_async_request(self, request):
        from src.net.ssrf_safe_client import SSRFRejected

        paid = "payment-signature" in request.headers or "x-payment" in request.headers
        if paid or not self._on_paid_only:
            raise SSRFRejected("blocked address")
        return await self._inner.handle_async_request(request)


def _ssrf_service(repo, merchant, account, *, on_paid_only, signer=None):
    from src.wallet.service import WalletService

    return WalletService(
        repo=repo,
        http_client_factory=lambda timeout: httpx.AsyncClient(
            transport=SSRFTransport(merchant, on_paid_only=on_paid_only), timeout=timeout
        ),
        chain=FakeChain(),
        signer=signer or CountingSigner(account),
        manifest_fetcher=merchant.fetch_manifest,
        intent_check=Intent(),
        spending_enabled=lambda: True,
        turn_reader=lambda session_id: None,
    )


def test_ssrf_rejection_on_first_request_is_merchant_unreachable(repo, world, account):
    from src.wallet.service import MerchantUnreachable

    merchant = FakeMerchant()
    service = _ssrf_service(repo, merchant, account, on_paid_only=False)
    with pytest.raises(MerchantUnreachable):
        _purchase(service, _request())
    assert _count(repo, "wallet_purchases") == 0
    assert _count(repo, "merchants") == 0


def test_ssrf_rejection_on_paid_send_keeps_purchase_signed(repo, world, account):
    merchant = FakeMerchant()
    signer = CountingSigner(account)
    service = _ssrf_service(repo, merchant, account, on_paid_only=True, signer=signer)
    outcome = _purchase(service, _request())
    assert outcome.paid is True
    assert outcome.status is None
    assert outcome.state == "signed"
    assert signer.calls == 1
    row = _row(repo, outcome.purchase_id)
    assert row["state"] == "signed"
    assert row["send_attempts"] == 3
    assert row["response_status"] is None


def test_case_variant_payee_of_a_blocked_merchant_is_refused(repo, world, account):
    row, _ = repo.upsert_merchant(MERCHANT_ORIGIN, MERCHANT_PAY_TO.lower(), "base-sepolia", "a0")
    repo.set_merchant_status(row["id"], "blocked", "scam", None, None)
    merchant = FakeMerchant(pay_to=MERCHANT_PAY_TO.upper().replace("0X", "0x"))
    signer = CountingSigner(account)
    service = _service(repo, merchant, account, signer=signer)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.merchant_blocked
    assert signer.calls == 0
    assert _count(repo, "wallet_purchases") == 0
    assert _count(repo, "merchants") == 1


def test_new_payee_on_a_blocked_origin_is_refused(repo, world, account):
    row, _ = repo.upsert_merchant(MERCHANT_ORIGIN, MERCHANT_PAY_TO.lower(), "base-sepolia", "a0")
    repo.set_merchant_status(row["id"], "blocked", "scam", None, None)
    merchant = FakeMerchant(pay_to="0x" + "77" * 20)
    signer = CountingSigner(account)
    service = _service(repo, merchant, account, signer=signer)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.merchant_blocked
    assert signer.calls == 0
    assert _count(repo, "wallet_purchases") == 0


def test_purchase_fenced_before_signing_is_released_not_in_flight(repo, world, account):
    from src.repositories.wallet_pg import WalletPgRepository

    class FencedBeforeSigning(WalletPgRepository):
        def mark_signed(self, *args, **kwargs):
            self.release_stale_reserved(datetime.now(UTC) + timedelta(hours=1), 60)
            return super().mark_signed(*args, **kwargs)

    merchant = FakeMerchant()
    service = _service(FencedBeforeSigning(repo._engine), merchant, account)
    req = _request()
    assert _refusal(lambda: _purchase(service, req)) == Refusal.purchase_released
    assert _refusal(lambda: _purchase(_service(repo, merchant, account), req)) == Refusal.purchase_released
    assert merchant.paid == []


def test_purchase_released_by_a_lost_authority_replays_as_released(repo, world, account):
    from src.repositories.wallet_pg import WalletPgRepository

    class RevokedBeforeSigning(WalletPgRepository):
        def mark_signed(self, purchase_id, *args, **kwargs):
            self.revoke_mandate(world["mandate"]["id"], "u1")
            return super().mark_signed(purchase_id, *args, **kwargs)

    merchant = FakeMerchant()
    req = _request()
    first = _service(RevokedBeforeSigning(repo._engine), merchant, account)
    assert _refusal(lambda: _purchase(first, req)) == Refusal.no_active_mandate
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE spending_mandates SET status = 'active'"))
    assert _refusal(lambda: _purchase(_service(repo, merchant, account), req)) == Refusal.purchase_released


def test_signed_authorization_carries_the_raw_payto(repo, world, account):
    import base64
    import json

    merchant = FakeMerchant()
    outcome = _purchase(_service(repo, merchant, account), _request())
    assert outcome.paid is True
    assert [p.valid for p in merchant.paid] == [True]
    decoded = json.loads(base64.b64decode(merchant.paid[0].header_value))
    assert decoded["payload"]["authorization"]["to"] == MERCHANT_PAY_TO
    assert _row(repo, outcome.purchase_id)["authorization"]["to"] == MERCHANT_PAY_TO


def _unsent_signed(repo, account, merchant):
    signer = CountingSigner(account)
    req = _request()
    first = _purchase(_service(repo, merchant, account, signer=signer), req)
    assert first.state == "signed"
    assert first.status is None
    return req, first, signer


@pytest.mark.parametrize("halt", ["frozen", "retired", "switch_off", "user_frozen", "scan_halted"])
def test_halted_wallet_never_resends_a_signed_authorization(repo, world, account, halt):
    merchant = FakeMerchant(paid_script=["timeout", "timeout", "timeout", "ok"])
    req, first, signer = _unsent_signed(repo, account, merchant)
    seen = len(merchant.requests)
    expected = {
        "frozen": Refusal.wallet_frozen,
        "retired": Refusal.wallet_frozen,
        "switch_off": Refusal.wallet_disabled,
        "user_frozen": Refusal.user_frozen,
        "scan_halted": Refusal.wallet_halted,
    }[halt]
    if halt == "frozen":
        repo.set_wallet_status(world["wallet"]["id"], "frozen")
    elif halt == "retired":
        repo.retire_live_wallet()
    elif halt == "user_frozen":
        repo.upsert_allowance("u1", 10 * USD, 100 * USD, True, "admin")
    elif halt == "scan_halted":
        with repo._engine.begin() as conn:
            conn.execute(sa.text("UPDATE wallets SET scan_halted_reason = 'cursor hash changed'"))

    again = _purchase(_service(repo, merchant, account, signer=signer, enabled=halt != "switch_off"), req)

    assert len(merchant.requests) == seen
    assert again.purchase_id == first.purchase_id
    assert again.state == "signed"
    assert again.response_available is False
    assert again.refusal == expected
    assert signer.calls == 1
    assert _row(repo, first.purchase_id)["send_attempts"] == 3


def test_unfrozen_wallet_resends_the_signed_authorization_again(repo, world, account):
    merchant = FakeMerchant(paid_script=["timeout", "timeout", "timeout", "ok"])
    req, first, signer = _unsent_signed(repo, account, merchant)
    service = _service(repo, merchant, account, signer=signer)
    repo.set_wallet_status(world["wallet"]["id"], "frozen")
    assert _purchase(service, req).refusal == Refusal.wallet_frozen
    repo.set_wallet_status(world["wallet"]["id"], "active")

    again = _purchase(service, req)

    assert again.status == 200
    assert again.refusal is None
    assert signer.calls == 1


def test_delivered_purchase_replays_with_the_switch_off(repo, world, account):
    merchant = FakeMerchant()
    req = _request()
    first = _purchase(_service(repo, merchant, account), req)
    seen = len(merchant.requests)

    again = _purchase(_service(repo, merchant, account, enabled=False), req)

    assert again.purchase_id == first.purchase_id
    assert again.body == merchant.body
    assert again.refusal is None
    assert len(merchant.requests) == seen


class HaltOnFirstPaidTransport(httpx.AsyncBaseTransport):
    def __init__(self, merchant, halt):
        self._inner = httpx.ASGITransport(app=merchant)
        self._halt = halt
        self.halted = False

    async def handle_async_request(self, request):
        paid = "payment-signature" in request.headers or "x-payment" in request.headers
        if paid and not self.halted:
            self.halted = True
            await asyncio.to_thread(self._halt)
        return await self._inner.handle_async_request(request)


@pytest.mark.parametrize("halt", ["frozen", "user_frozen", "switch_off", "revoked", "merchant_blocked"])
def test_halt_during_the_first_send_stops_the_remaining_attempts(repo, world, account, halt):
    from src.wallet.service import WalletService

    merchant = FakeMerchant(paid_script=["timeout", "ok"])
    switch = {"on": True}

    def apply_halt():
        if halt == "frozen":
            repo.set_wallet_status(world["wallet"]["id"], "frozen")
        elif halt == "user_frozen":
            repo.upsert_allowance("u1", 10 * USD, 100 * USD, True, "admin")
        elif halt == "revoked":
            repo.revoke_mandate(world["mandate"]["id"], "u1")
        elif halt == "merchant_blocked":
            for row in repo.list_merchants():
                repo.update_merchant(row["id"], "blocked", "scam", None, None)
        else:
            switch["on"] = False

    transport = HaltOnFirstPaidTransport(merchant, apply_halt)
    service = WalletService(
        repo=repo,
        http_client_factory=lambda timeout: httpx.AsyncClient(transport=transport, timeout=timeout),
        chain=FakeChain(),
        signer=CountingSigner(account),
        manifest_fetcher=merchant.fetch_manifest,
        intent_check=Intent(),
        spending_enabled=lambda: switch["on"],
        turn_reader=lambda session_id: None,
    )

    outcome = _purchase(service, _request())

    assert len(merchant.paid) == 1
    assert outcome.paid is True
    assert outcome.state == "signed"
    assert outcome.status is None
    assert (
        outcome.refusal
        == {
            "frozen": Refusal.wallet_frozen,
            "user_frozen": Refusal.user_frozen,
            "switch_off": Refusal.wallet_disabled,
            "revoked": Refusal.no_active_mandate,
            "merchant_blocked": Refusal.merchant_blocked,
        }[halt]
    )
    assert _row(repo, outcome.purchase_id)["send_attempts"] == 1


def test_send_timestamps_follow_the_injected_clock(repo, world, account):
    from src.wallet.service import WalletService

    fixed = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=30)
    merchant = FakeMerchant()
    service = WalletService(
        repo=repo,
        http_client_factory=merchant.client,
        chain=FakeChain(),
        signer=CountingSigner(account),
        manifest_fetcher=merchant.fetch_manifest,
        intent_check=Intent(),
        spending_enabled=lambda: True,
        turn_reader=lambda session_id: None,
        clock=lambda: fixed,
    )

    outcome = _purchase(service, _request())

    row = _row(repo, outcome.purchase_id)
    assert (row["signed_at"], row["first_sent_at"], row["last_sent_at"]) == (fixed, fixed, fixed)


def test_mandate_edited_after_the_intent_check_refuses_before_signing(repo, world, account):
    class EditingIntent(Intent):
        def __call__(self, *args, **kwargs):
            super().__call__(*args, **kwargs)
            repo.update_mandate(
                world["mandate"]["id"],
                funding_user_id="u1",
                expected_revision=world["mandate"]["revision"],
                values={"task": "buy something unrelated"},
                now=datetime.now(UTC),
                widening=True,
            )

    merchant = FakeMerchant()
    signer = CountingSigner(account)
    service = _service(repo, merchant, account, signer=signer, intent=EditingIntent())
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.mandate_changed
    assert signer.calls == 0
    assert _count(repo, "wallet_purchases") == 0


def test_retry_after_mandate_changed_uses_the_new_task(repo, world, account):
    seen_tasks = []

    class RecordingIntent(Intent):
        def __call__(self, task, *args, **kwargs):
            seen_tasks.append(task)

    merchant = FakeMerchant()
    repo.update_mandate(
        world["mandate"]["id"],
        funding_user_id="u1",
        expected_revision=1,
        values={"task": "the edited task"},
        now=datetime.now(UTC),
        widening=True,
    )
    service = _service(repo, merchant, account, intent=RecordingIntent())
    _purchase(service, _request())
    assert seen_tasks == ["the edited task"]


@pytest.fixture
def fresh_coordination():
    from app.coordination import reset_coordination_for_tests

    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


def _manifest(max_usd):
    return {"service": "Data Co", "payment": {"payTo": MERCHANT_PAY_TO, "max_per_call_usd": max_usd}}


def _age_manifest(repo, seconds):
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE merchants SET manifest_fetched_at = now() - make_interval(secs => :s)"), {"s": seconds}
        )


def _published_max(repo):
    with repo._engine.connect() as conn:
        return conn.execute(sa.text("SELECT published_max_atomic FROM merchants")).scalar_one()


def _refetch_seconds(monkeypatch, value):
    import src.wallet.service as service_module

    real = service_module.get_value

    def fake(*keys, default=None):
        if keys == ("wallet", "manifest_refetch_seconds"):
            return value
        return real(*keys, default=default)

    monkeypatch.setattr(service_module, "get_value", fake)


def test_price_over_a_stale_published_max_refetches_and_pays(repo, world, account, fresh_coordination):
    merchant = FakeMerchant(manifest=_manifest("0.1"))
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    assert merchant.manifest_fetches == 1
    merchant.manifest = _manifest("1")
    _age_manifest(repo, 120)
    outcome = _purchase(service, _request())
    assert outcome.paid is True
    assert merchant.manifest_fetches == 2
    assert _published_max(repo) == 1 * USD


def test_quote_over_a_stale_published_max_refetches_the_manifest(repo, world, account, fresh_coordination):
    merchant = FakeMerchant(manifest=_manifest("0.1"))
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _quote(_request()))) == Refusal.over_purchase_cap
    assert merchant.manifest_fetches == 1
    merchant.manifest = _manifest("1")
    _age_manifest(repo, 120)
    _purchase(service, _quote(_request()))
    assert merchant.manifest_fetches == 2
    assert _published_max(repo) == 1 * USD


def test_price_still_over_the_fresh_published_max_is_refused(repo, world, account, fresh_coordination):
    merchant = FakeMerchant(manifest=_manifest("0.1"))
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    merchant.manifest = _manifest("0.2")
    _age_manifest(repo, 120)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    assert merchant.manifest_fetches == 2
    assert _published_max(repo) == 200_000


def test_no_refetch_within_the_interval_of_the_last_read(repo, world, account, fresh_coordination):
    merchant = FakeMerchant(manifest=_manifest("0.1"))
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    merchant.manifest = _manifest("1")
    _age_manifest(repo, 30)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    assert merchant.manifest_fetches == 1


def test_refetch_interval_is_read_from_instance_config(repo, world, account, fresh_coordination, monkeypatch):
    _refetch_seconds(monkeypatch, 3600)
    merchant = FakeMerchant(manifest=_manifest("0.1"))
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    merchant.manifest = _manifest("1")
    _age_manifest(repo, 120)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    assert merchant.manifest_fetches == 1
    _age_manifest(repo, 7200)
    assert _purchase(service, _request()).paid is True
    assert merchant.manifest_fetches == 2


def test_refetch_off_when_interval_is_zero(repo, world, account, fresh_coordination, monkeypatch):
    _refetch_seconds(monkeypatch, 0)
    merchant = FakeMerchant(manifest=_manifest("0.1"))
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    merchant.manifest = _manifest("1")
    _age_manifest(repo, 3600)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    assert merchant.manifest_fetches == 1


def test_failed_refetch_refuses_and_is_rate_limited(repo, world, account, fresh_coordination):
    merchant = FakeMerchant(manifest=_manifest("0.1"))
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    merchant.manifest = None
    _age_manifest(repo, 120)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    assert merchant.manifest_fetches == 2
    assert _published_max(repo) == 100_000
    merchant.manifest = _manifest("1")
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    assert merchant.manifest_fetches == 2


def test_price_within_the_published_max_never_refetches(repo, world, account, fresh_coordination):
    merchant = FakeMerchant(manifest=_manifest("1"))
    service = _service(repo, merchant, account)
    _purchase(service, _request())
    _age_manifest(repo, 3600)
    _purchase(service, _request())
    assert merchant.manifest_fetches == 1


def _merchant_row(repo):
    with repo._engine.connect() as conn:
        return dict(conn.execute(sa.text("SELECT * FROM merchants")).one()._mapping)


def test_refetched_manifest_without_a_maximum_keeps_the_stored_one(repo, world, account, fresh_coordination):
    merchant = FakeMerchant(manifest=_manifest("0.1"))
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    merchant.manifest = {"service": "Data Co", "payment": {"payTo": MERCHANT_PAY_TO}}
    _age_manifest(repo, 120)
    before = _merchant_row(repo)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    assert merchant.manifest_fetches == 2
    after = _merchant_row(repo)
    assert after["published_max_atomic"] == 100_000
    assert after["manifest"] == before["manifest"]
    assert after["manifest_fetched_at"] == before["manifest_fetched_at"]


def test_refetched_manifest_naming_another_payee_is_refused_and_not_stored(repo, world, account, fresh_coordination):
    merchant = FakeMerchant(manifest=_manifest("0.1"))
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    merchant.manifest = {"service": "Other", "payment": {"payTo": "0x" + "33" * 20, "max_per_call_usd": "1"}}
    _age_manifest(repo, 120)
    before = _merchant_row(repo)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.payee_mismatch
    assert merchant.manifest_fetches == 2
    after = _merchant_row(repo)
    assert after["published_max_atomic"] == 100_000
    assert after["display_name"] == before["display_name"]
    assert after["manifest"] == before["manifest"]
    assert after["manifest_fetched_at"] == before["manifest_fetched_at"]
    assert _count(repo, "wallet_purchases") == 0


def test_lost_refetch_claim_rereads_the_merchant_row(repo, world, account, fresh_coordination):
    from app.coordination import coordination

    merchant = FakeMerchant(manifest=_manifest("0.1"))
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    row = _merchant_row(repo)
    coordination().incr(f"wallet:manifest_refetch:{row['id']}", ttl_s=60)
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE merchants SET published_max_atomic = :m,"
                " manifest_fetched_at = now() - make_interval(secs => 120)"
            ),
            {"m": 1 * USD},
        )
    assert _purchase(service, _request()).paid is True
    assert merchant.manifest_fetches == 1


def test_coordination_outage_skips_the_refetch_and_refuses(repo, world, account, fresh_coordination, monkeypatch):
    import src.wallet.service as service_module
    from app.coordination import CoordinationUnavailable

    class Down:
        def incr(self, *args, **kwargs):
            raise CoordinationUnavailable("down")

    merchant = FakeMerchant(manifest=_manifest("0.1"))
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    monkeypatch.setattr(service_module, "coordination", lambda: Down())
    merchant.manifest = _manifest("1")
    _age_manifest(repo, 120)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    assert merchant.manifest_fetches == 1


@pytest.mark.parametrize("quote", [False, True])
def test_refetched_manifest_without_a_maximum_naming_another_payee_is_refused(
    repo, world, account, fresh_coordination, quote
):
    merchant = FakeMerchant(manifest=_manifest("0.1"))
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    merchant.manifest = {"service": "Other", "payment": {"payTo": "0x" + "33" * 20}}
    _age_manifest(repo, 120)
    before = _merchant_row(repo)
    req = _quote(_request()) if quote else _request()
    assert _refusal(lambda: _purchase(service, req)) == Refusal.payee_mismatch
    assert merchant.manifest_fetches == 2
    after = _merchant_row(repo)
    assert after["published_max_atomic"] == 100_000
    assert after["manifest"] == before["manifest"]
    assert _count(repo, "wallet_purchases") == 0


def test_purchase_after_a_refused_refetch_stays_refused(repo, world, account, fresh_coordination):
    merchant = FakeMerchant(manifest=_manifest("0.1"))
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    merchant.manifest = {"service": "Other", "payment": {"payTo": "0x" + "33" * 20, "max_per_call_usd": "1"}}
    _age_manifest(repo, 120)
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.payee_mismatch
    assert _refusal(lambda: _purchase(service, _request())) == Refusal.over_purchase_cap
    assert merchant.manifest_fetches == 2
    assert _count(repo, "wallet_purchases") == 0
    assert merchant.paid == []


def _teammate_spender():
    from src.wallet.service import Spender

    return Spender(agent_id="a1", session_id=None, spender_user_id="u2")


def _teammate_mandate(repo, world):
    repo.upsert_allowance("u2", 10 * USD, 100 * USD, False, "admin")
    return repo.create_mandate(
        wallet_id=world["wallet"]["id"],
        funding_user_id="u2",
        agent_id="a1",
        session_id=None,
        task="research for the team",
        amount_atomic=5 * USD,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )


def test_teammate_with_own_mandate_buys_on_a_shared_agent_against_their_own_budget(repo, world, account):
    teammate_mandate = _teammate_mandate(repo, world)
    service = _service(repo, FakeMerchant(), account)

    outcome = asyncio.run(service.purchase(_teammate_spender(), _request()))

    assert outcome.paid is True
    row = _row(repo, outcome.purchase_id)
    assert row["funding_user_id"] == "u2"
    assert row["mandate_id"] == teammate_mandate["id"]
    assert row["mandate_id"] != world["mandate"]["id"]
    with repo._engine.connect() as conn:
        owner_rows = conn.execute(
            sa.text("SELECT count(*) FROM wallet_purchases WHERE funding_user_id = 'u1' OR mandate_id = :m"),
            {"m": world["mandate"]["id"]},
        ).scalar_one()
        teammate_total = conn.execute(
            sa.text("SELECT COALESCE(sum(amount_atomic), 0) FROM wallet_purchases WHERE funding_user_id = 'u2'")
        ).scalar_one()
    assert owner_rows == 0
    assert teammate_total == 250_000


def test_teammate_without_a_mandate_is_refused_with_the_generic_detail(repo, world, account):
    service = _service(repo, FakeMerchant(), account)

    with pytest.raises(WalletRefused) as exc:
        asyncio.run(service.purchase(_teammate_spender(), _request()))

    assert exc.value.code == Refusal.no_active_mandate
    assert exc.value.detail == "No budget for your runs. Create your own in Spending or ask the agent owner to share."
    assert _count(repo, "wallet_purchases") == 0


class AfterSign:
    def __init__(self, inner, action):
        self._inner = inner
        self._action = action

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def mark_signed(self, *args, **kwargs):
        signed = self._inner.mark_signed(*args, **kwargs)
        if signed:
            self._action()
        return signed


def _cancellable_run(repo):
    from app.chat.types import Surface
    from src.repositories.agent_runs_pg import AgentRunsPgRepository
    from src.repositories.chat_sessions_pg import ChatSessionPgRepository

    ChatSessionPgRepository(repo._engine).create_session(
        user_email="u1@example.com", surface=Surface.API, session_id="s1"
    )
    AgentRunsPgRepository(repo._engine).open_run(
        id="run_s1",
        agent_id="a1",
        owner_user_id="u1",
        trigger_kind="api",
        prompt="p",
        status="running",
        session_id="s1",
    )

    def cancel():
        with repo._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE agent_runs SET cancel_requested_at = now(), cancel_requested_by = 'u1' WHERE id = 'run_s1'"
                )
            )

    return cancel


def _ceiling(monkeypatch, *values):
    from src.wallet import settings as wallet_settings

    queue = list(values)

    def fake(*keys, default=None):
        if keys == ("wallet", "authorization_validity_seconds"):
            return queue.pop(0) if len(queue) > 1 else queue[0]
        return default

    monkeypatch.setattr(wallet_settings, "get_value", fake)


def _window_seconds(row):
    return round((row["valid_before"] - row["signed_at"]).total_seconds())


def test_window_follows_the_merchant_up_to_the_900_second_default(repo, world, account):
    long = _purchase(_service(repo, FakeMerchant(max_timeout_s=2000), account), _request())
    short = _purchase(_service(repo, FakeMerchant(max_timeout_s=300), account), _request())
    assert abs(_window_seconds(_row(repo, long.purchase_id)) - 900) <= 1
    assert abs(_window_seconds(_row(repo, short.purchase_id)) - 300) <= 1


def test_ceiling_is_read_for_every_signature(repo, world, account, monkeypatch):
    _ceiling(monkeypatch, 300, 120)
    merchant = FakeMerchant(max_timeout_s=2000)
    first = _purchase(_service(repo, merchant, account), _request())
    second = _purchase(_service(repo, merchant, account), _request())
    assert abs(_window_seconds(_row(repo, first.purchase_id)) - 300) <= 1
    assert abs(_window_seconds(_row(repo, second.purchase_id)) - 120) <= 1


@pytest.mark.parametrize("value", [0, -1, "abc", True])
def test_invalid_ceiling_refuses_and_releases_without_signing(repo, world, account, monkeypatch, value):
    _ceiling(monkeypatch, value)
    merchant = FakeMerchant()
    signer = CountingSigner(account)
    req = _request()
    service = _service(repo, merchant, account, signer=signer)

    assert _refusal(lambda: _purchase(service, req)) is Refusal.authorization_ceiling_invalid

    assert signer.calls == 0
    assert merchant.paid == []
    with repo._engine.connect() as conn:
        row = conn.execute(sa.text("SELECT state, refusal FROM wallet_purchases")).one()
    assert tuple(row) == ("released", Refusal.authorization_ceiling_invalid.value)
    assert _refusal(lambda: _purchase(service, req)) is Refusal.purchase_released


@pytest.mark.parametrize("stop", ["run_cancelled", "revoked"])
def test_authority_lost_between_signing_and_the_first_send_sends_nothing(repo, world, account, stop):
    if stop == "run_cancelled":
        action = _cancellable_run(repo)
        expected = Refusal.run_cancelled
    else:

        def action():
            repo.revoke_mandate(world["mandate"]["id"], "u1")

        expected = Refusal.no_active_mandate
    merchant = FakeMerchant()

    outcome = _purchase(_service(AfterSign(repo, action), merchant, account), _request())

    assert merchant.paid == []
    assert outcome.paid is True
    assert outcome.state == "signed"
    assert outcome.status is None
    assert outcome.refusal is expected
    row = _row(repo, outcome.purchase_id)
    assert (row["state"], row["refusal"], row["send_attempts"]) == ("signed", None, 0)
    assert repo.usage_for(mandate_id=world["mandate"]["id"]).outstanding == 250_000


@pytest.mark.parametrize("stop", ["revoked", "expired", "merchant_blocked", "origin_sibling_blocked", "run_cancelled"])
def test_replay_after_authority_is_lost_sends_nothing_and_stays_signed(repo, world, account, stop):
    cancel = _cancellable_run(repo) if stop == "run_cancelled" else None
    merchant = FakeMerchant(paid_script=["timeout", "timeout", "timeout", "ok"])
    req, first, signer = _unsent_signed(repo, account, merchant)
    seen = len(merchant.requests)
    if stop == "revoked":
        repo.revoke_mandate(world["mandate"]["id"], "u1")
    elif stop == "expired":
        with repo._engine.begin() as conn:
            conn.execute(sa.text("UPDATE spending_mandates SET expires_at = now() - interval '1 second'"))
    elif stop == "merchant_blocked":
        repo.update_merchant(_row(repo, first.purchase_id)["merchant_id"], "blocked", "scam", None, None)
    elif stop == "origin_sibling_blocked":
        sibling, _ = repo.upsert_merchant(MERCHANT_ORIGIN, "0x" + "77" * 20, "base-sepolia", "a1")
        repo.update_merchant(sibling["id"], "blocked", "scam", None, None)
    else:
        assert cancel is not None
        cancel()

    again = _purchase(_service(repo, merchant, account, signer=signer), req)

    assert len(merchant.requests) == seen
    assert again.purchase_id == first.purchase_id
    assert again.state == "signed"
    assert (
        again.refusal
        is {
            "revoked": Refusal.no_active_mandate,
            "expired": Refusal.no_active_mandate,
            "merchant_blocked": Refusal.merchant_blocked,
            "origin_sibling_blocked": Refusal.merchant_blocked,
            "run_cancelled": Refusal.run_cancelled,
        }[stop]
    )
    assert signer.calls == 1
    row = _row(repo, first.purchase_id)
    assert (row["state"], row["refusal"], row["send_attempts"]) == ("signed", None, 3)
