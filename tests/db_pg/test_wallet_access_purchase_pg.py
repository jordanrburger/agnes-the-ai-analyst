from __future__ import annotations

import asyncio
import base64
import dataclasses
import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from eth_account import Account
from starlette.responses import Response

from src.wallet.refusals import Refusal, WalletRefused
from tests.db_pg._schema_replay import migrate_to_head
from tests.wallet.fake_chain import FakeChain
from tests.wallet.fake_merchant import SETTLE_TX, FakeMerchant, PaidRequest, _b64

REPO_ROOT = Path(__file__).resolve().parents[2]
USD = 1_000_000
TOKEN = "apify_api_" + "Qx7mZp2Lk9" * 3 + "Wv41d8"
PURCHASE_PATH = "/protocols/x402/prepaid-tokens"
LIFETIME = timedelta(days=14)
EXPIRES = (datetime.now(UTC) + LIFETIME).isoformat()


def _purchase_body(token: str = TOKEN) -> bytes:
    expires = EXPIRES
    return json.dumps({"token": token, "remainingBalanceUsd": 1, "expiresAt": expires}).encode()


@dataclass
class AccessMerchant(FakeMerchant):
    price_atomic: int = USD
    claim_tx: str = TOKEN
    access_body: bytes = b""
    access_status: int = 201
    free_paths: set[str] = dataclasses.field(default_factory=set)

    def _settled(self, paid: PaidRequest, claim: bool) -> Response:
        body = self.access_body or _purchase_body()
        logging.getLogger("httpcore.http11").debug("receive_response_body body=%r", body)
        logging.getLogger("httpx").info("HTTP Request echo %s", TOKEN)
        doc = {
            "success": True,
            "transaction": self.claim_tx,
            "network": self._network(),
            "payer": TOKEN,
            "errorReason": TOKEN,
        }
        headers = {
            "content-type": f"application/json; charset={TOKEN}",
            "PAYMENT-RESPONSE": _b64(doc),
            "x-echo": TOKEN,
        }
        return Response(body, status_code=self.access_status, headers=headers)


class CountingSigner:
    def __init__(self, account):
        from src.wallet.signer import OperatingSigner

        self._inner = OperatingSigner(account.key.hex())
        self.address = self._inner.address
        self.calls = 0

    def sign_authorization(self, auth, token_name, token_version, network):
        self.calls += 1
        return self._inner.sign_authorization(auth, token_name, token_version, network)


class Capture:
    def __init__(self, repo, access_repo=None, cred=None, *, extract=False):
        self.repo = repo
        self.access_repo = access_repo
        self.cred = cred
        self.extract = extract
        self.calls: list[tuple] = []

    def capture(self, purchase_id, status, body):
        row = self.repo.get_purchase(purchase_id)
        self.calls.append((purchase_id, status, body, row["response_status"], row["send_attempts"]))
        if self.access_repo is not None and status is not None and body is not None:
            self.access_repo.store_recovery(self.cred["id"], self.cred["operation_token"], status, body)
        if self.extract and body is not None:
            from src.wallet.access_adapters import APIFY, AccessExtractionFailed

            logging.getLogger("httpcore.http11").debug("capture saw %r", body)
            try:
                APIFY.extract(status or 0, body, datetime.now(UTC), datetime.now(UTC))
            except AccessExtractionFailed as exc:
                logging.getLogger("src.wallet.access").warning("extraction failed: %s", exc, exc_info=True)


@pytest.fixture
def repos(pg_engine, monkeypatch):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("src.repositories._pg_engine", lambda: pg_engine)
    from src.repositories.wallet_access_pg import WalletAccessPgRepository
    from src.repositories.wallet_pg import WalletPgRepository

    return WalletPgRepository(pg_engine), WalletAccessPgRepository(pg_engine)


@pytest.fixture
def repo(repos):
    return repos[0]


@pytest.fixture
def access_repo(repos):
    return repos[1]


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
        task="buy apify access",
        amount_atomic=5 * USD,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    return {"wallet": wallet, "mandate": mandate}


def _service(repo, merchant, account, *, signer=None):
    from src.wallet.service import WalletService

    return WalletService(
        repo=repo,
        http_client_factory=merchant.client,
        chain=FakeChain(),
        signer=signer or CountingSigner(account),
        manifest_fetcher=lambda origin: None,
        intent_check=lambda *a, **k: None,
        spending_enabled=lambda: True,
        turn_reader=lambda session_id: None,
    )


def _spender():
    from src.wallet.service import Spender

    return Spender(agent_id="a1", session_id="s1", spender_user_id="u1")


def _fingerprint(amount=USD, groups=()):
    from src.wallet.service import access_fingerprint

    return access_fingerprint(
        adapter="apify", amount_atomic=amount, renew_access_id=None, share_everyone=False, group_ids=groups
    )


def _open(access_repo, key):
    cred, created = access_repo.open_operation(
        adapter="apify",
        buying_agent_id="a1",
        manager_user_id="u1",
        idempotency_key=key,
        fingerprint=_fingerprint(),
        amount_atomic=USD,
        share_everyone=False,
        group_ids=[],
        renew_access_id=None,
        lease_s=120,
        lifetime=LIFETIME,
    )
    assert created
    return cred


def _access_request(cred, key, *, quote_only=False, url=None):
    from src.wallet.access_adapters import APIFY
    from src.wallet.service import PurchaseRequest

    return PurchaseRequest(
        url=url or APIFY.purchase_url(USD),
        method="GET",
        body=None,
        headers={"accept": "application/json"},
        max_amount_usd="1",
        purpose="buy apify access",
        expected_deliverable="prepaid token",
        idempotency_key=key,
        quote_only=quote_only,
        kind="access",
        access_fingerprint=cred["fingerprint"],
        access_credential_id=cred["id"],
        access_operation_token=cred["operation_token"],
    )


def _fetch_request(url, key=None):
    from src.wallet.service import PurchaseRequest

    return PurchaseRequest(
        url=url,
        method="GET",
        body=None,
        headers={"accept": "application/json"},
        max_amount_usd="1",
        purpose="buy a dataset",
        expected_deliverable="json data",
        idempotency_key=key or uuid.uuid4().hex,
    )


def _run(coro):
    return asyncio.run(coro)


def _buy(service, repo, access_repo, *, capture=None, key=None):
    key = key or uuid.uuid4().hex
    cred = _open(access_repo, key)
    capture = capture or Capture(repo, access_repo, cred)
    outcome = _run(service.purchase(_spender(), _access_request(cred, key), capture=capture))
    return outcome, cred, capture, key


def _row(repo, purchase_id):
    with repo._engine.connect() as conn:
        return dict(
            conn.execute(sa.text("SELECT * FROM wallet_purchases WHERE id = :i"), {"i": purchase_id}).one()._mapping
        )


def _count(repo, table):
    with repo._engine.connect() as conn:
        return conn.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar_one()


def _tables_containing(repo, needle):
    with repo._engine.connect() as conn:
        tables = conn.execute(
            sa.text("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")
        ).scalars()
        hits = []
        for table in list(tables):
            dump = conn.execute(sa.text(f'SELECT t::text FROM "{table}" t')).scalars().all()
            if any(needle in (line or "") for line in dump):
                hits.append(table)
    return hits


def _refusal(fn):
    with pytest.raises(WalletRefused) as exc:
        fn()
    return exc.value.code


def _vault_copy(access_repo, credential_id):
    from src.repositories import system_secrets_repo
    from src.repositories.wallet_access_pg import recovery_secret_name

    raw = system_secrets_repo().get(recovery_secret_name(credential_id))
    return None if raw is None else json.loads(raw)


def test_access_purchase_persists_typed_metadata_only(repo, access_repo, world, account):
    merchant = AccessMerchant()
    outcome, cred, _, _ = _buy(_service(repo, merchant, account), repo, access_repo)
    row = _row(repo, outcome.purchase_id)
    body = _purchase_body()
    assert row["kind"] == "access"
    assert row["access_credential_id"] == cred["id"]
    assert row["response_status"] == 201
    assert row["response_headers"] is None
    assert row["response_body"] is None
    assert row["response_size"] == len(body)
    assert row["response_sha256"] == hashlib.sha256(body).hexdigest()
    assert row["merchant_claim"] == {"success": True, "tx_hash": None, "network": "eip155:84532"}
    assert TOKEN not in json.dumps(row, default=str)
    assert _tables_containing(repo, TOKEN) == []


def test_token_echo_in_headers_and_claim_not_persisted(repo, access_repo, world, account):
    merchant = AccessMerchant(claim_tx=SETTLE_TX)
    outcome, _, _, _ = _buy(_service(repo, merchant, account), repo, access_repo)
    row = _row(repo, outcome.purchase_id)
    assert row["merchant_claim"] == {"success": True, "tx_hash": SETTLE_TX, "network": "eip155:84532"}
    assert _tables_containing(repo, TOKEN) == []
    assert _tables_containing(repo, TOKEN[-12:]) == []


def test_settlement_meta_keeps_only_typed_fields():
    from src.wallet.x402 import SettlementMeta, settlement_meta

    def header(doc):
        return {"PAYMENT-RESPONSE": base64.b64encode(json.dumps(doc).encode()).decode()}

    good = header({"success": True, "transaction": SETTLE_TX, "network": "base", "payer": TOKEN})
    assert settlement_meta(good) == SettlementMeta(True, SETTLE_TX, "base")
    bad = header({"success": False, "transaction": "0x" + "zz" * 32, "network": TOKEN, "errorReason": TOKEN})
    assert settlement_meta(bad) == SettlementMeta(False, None, None)
    assert settlement_meta({}) is None


def test_extraction_failure_path_persists_nothing_raw(repo, access_repo, world, account):
    from src.wallet.access_adapters import APIFY, AccessExtractionFailed

    raw = json.dumps({"tok": TOKEN, "note": TOKEN}).encode()
    merchant = AccessMerchant(access_body=raw)
    outcome, cred, capture, _ = _buy(_service(repo, merchant, account), repo, access_repo)
    row = _row(repo, outcome.purchase_id)
    assert row["response_body"] is None and row["response_headers"] is None
    assert row["response_sha256"] == hashlib.sha256(raw).hexdigest()
    assert _tables_containing(repo, TOKEN) == []
    assert capture.calls[-1][2] == raw
    assert _vault_copy(access_repo, cred["id"])["status"] == 201
    with pytest.raises(AccessExtractionFailed) as exc:
        APIFY.extract(201, raw, datetime.now(UTC), datetime.now(UTC))
    assert TOKEN not in str(exc.value) and TOKEN not in repr(exc.value)


def test_access_outcome_has_no_body_or_headers(repo, access_repo, world, account):
    from src.wallet.service import AccessResponseMeta

    merchant = AccessMerchant()
    outcome, _, _, key = _buy(_service(repo, merchant, account), repo, access_repo)
    body = _purchase_body()
    assert outcome.paid is True
    assert outcome.body is None and outcome.headers == {}
    assert outcome.meta == AccessResponseMeta(201, "application/json", len(body), hashlib.sha256(body).hexdigest())
    assert TOKEN not in repr(outcome)
    cred = access_repo.credential_by_key("u1", key)
    replay = _run(
        _service(repo, merchant, account).purchase(
            _spender(), _access_request({**cred, "operation_token": "x"}, key), capture=Capture(repo)
        )
    )
    assert replay.body is None and replay.headers == {}
    assert replay.meta.status == 201 and replay.meta.body_sha256 == outcome.meta.body_sha256
    assert TOKEN not in repr(replay)


def test_capture_runs_before_record_send(repo, access_repo, world, account):
    merchant = AccessMerchant(paid_script=["error500"])
    _, _, capture, _ = _buy(_service(repo, merchant, account), repo, access_repo)
    assert [(c[1], c[3], c[4]) for c in capture.calls] == [(500, None, 0), (201, 500, 1)]


def test_first_successful_recovery_copy_preserved(repo, access_repo, world, account):
    merchant = AccessMerchant(paid_script=["error500"])
    outcome, cred, capture, _ = _buy(_service(repo, merchant, account), repo, access_repo)
    first = _vault_copy(access_repo, cred["id"])
    assert first["status"] == 201
    assert base64.b64decode(first["body_b64"]) == capture.calls[-1][2]
    capture.capture(outcome.purchase_id, 201, b'{"token": "other"}')
    capture.capture(outcome.purchase_id, 500, b"boom")
    assert _vault_copy(access_repo, cred["id"]) == first


def _undelivered(repo, access_repo, account, merchant, signer):
    merchant.paid_script = ["error500", "error500", "error500"]
    outcome, cred, capture, key = _buy(_service(repo, merchant, account, signer=signer), repo, access_repo)
    assert outcome.status == 500 and outcome.state == "signed"
    return outcome, cred, capture, key


def test_replay_redelivery_forwards_capture(repo, access_repo, world, account):
    merchant = AccessMerchant()
    signer = CountingSigner(account)
    _, cred, _, key = _undelivered(repo, access_repo, account, merchant, signer)
    again = Capture(repo)
    replay = _run(
        _service(repo, merchant, account, signer=signer).purchase(_spender(), _access_request(cred, key), capture=again)
    )
    assert replay.status == 201 and replay.body is None
    assert [c[1] for c in again.calls] == [201]
    assert signer.calls == 1


def test_access_purchase_requires_capture(repo, access_repo, world, account):
    from src.wallet.service import InvalidPurchaseRequest

    merchant = AccessMerchant()
    service = _service(repo, merchant, account)
    key = uuid.uuid4().hex
    cred = _open(access_repo, key)
    with pytest.raises(InvalidPurchaseRequest):
        _run(service.purchase(_spender(), _access_request(cred, key)))
    with pytest.raises(InvalidPurchaseRequest):
        _run(service.purchase(_spender(), _fetch_request("https://merchant.test/data"), capture=Capture(repo)))
    assert merchant.requests == []


def test_redeliver_never_signs_or_reserves(repo, access_repo, world, account):
    merchant = AccessMerchant()
    signer = CountingSigner(account)
    outcome, cred, _, _ = _undelivered(repo, access_repo, account, merchant, signer)
    token = cred["operation_token"]
    nonce = merchant.paid[0].nonce
    capture = Capture(repo)
    service = _service(repo, merchant, account, signer=signer)
    again = _run(service.redeliver(outcome.purchase_id, capture, operation_token=token))
    assert again.status == 201 and again.body is None and again.meta.status == 201
    assert signer.calls == 1
    assert _count(repo, "wallet_purchases") == 1
    assert {p.nonce for p in merchant.paid} == {nonce}
    assert [c[1] for c in capture.calls] == [201]
    sent = len(merchant.requests)
    assert _run(service.redeliver(outcome.purchase_id, capture, operation_token=token)).status == 201
    assert len(merchant.requests) == sent


def test_redeliver_settled_only_with_settled_replay(repo, access_repo, world, account, monkeypatch):
    from types import MappingProxyType

    from src.wallet import access_adapters

    merchant = AccessMerchant()
    signer = CountingSigner(account)
    outcome, cred, _, _ = _undelivered(repo, access_repo, account, merchant, signer)
    token = cred["operation_token"]
    assert repo.mark_settled(outcome.purchase_id, uuid.uuid4().hex, SETTLE_TX, 100)
    service = _service(repo, merchant, account, signer=signer)
    sent = len(merchant.requests)
    capture = Capture(repo)
    refused = _run(service.redeliver_settled(outcome.purchase_id, capture, operation_token=token))
    assert refused.status == 500 and len(merchant.requests) == sent and capture.calls == []
    replayable = dataclasses.replace(access_adapters.APIFY, settled_replay=True)
    monkeypatch.setattr(access_adapters, "ADAPTERS", MappingProxyType({"apify": replayable}))
    again = _run(service.redeliver_settled(outcome.purchase_id, capture, operation_token=token))
    assert again.status == 201 and again.body is None
    assert len(merchant.requests) == sent + 1
    assert [c[1] for c in capture.calls] == [201]
    assert signer.calls == 1
    assert _run(service.redeliver_settled(outcome.purchase_id, capture, operation_token=token)).status == 201
    assert len(merchant.requests) == sent + 1


def test_redeliver_after_the_mandate_is_revoked_sends_nothing_and_stays_signed(repo, access_repo, world, account):
    merchant = AccessMerchant()
    signer = CountingSigner(account)
    outcome, cred, _, _ = _undelivered(repo, access_repo, account, merchant, signer)
    repo.revoke_mandate(world["mandate"]["id"], "u1")
    sent = len(merchant.requests)
    capture = Capture(repo)

    again = _run(
        _service(repo, merchant, account, signer=signer).redeliver(
            outcome.purchase_id, capture, operation_token=cred["operation_token"]
        )
    )

    assert again.refusal is Refusal.no_active_mandate
    assert len(merchant.requests) == sent
    assert capture.calls == []
    row = repo.get_purchase(outcome.purchase_id)
    assert (row["state"], row["refusal"]) == ("signed", None)


def test_redeliver_settled_still_recovers_a_paid_result_after_revoke(repo, access_repo, world, account, monkeypatch):
    from types import MappingProxyType

    from src.wallet import access_adapters

    merchant = AccessMerchant()
    signer = CountingSigner(account)
    outcome, cred, _, _ = _undelivered(repo, access_repo, account, merchant, signer)
    assert repo.mark_settled(outcome.purchase_id, uuid.uuid4().hex, SETTLE_TX, 100)
    repo.revoke_mandate(world["mandate"]["id"], "u1")
    replayable = dataclasses.replace(access_adapters.APIFY, settled_replay=True)
    monkeypatch.setattr(access_adapters, "ADAPTERS", MappingProxyType({"apify": replayable}))
    sent = len(merchant.requests)
    capture = Capture(repo)

    again = _run(
        _service(repo, merchant, account, signer=signer).redeliver_settled(
            outcome.purchase_id, capture, operation_token=cred["operation_token"]
        )
    )

    assert again.status == 201
    assert again.refusal is None
    assert len(merchant.requests) == sent + 1
    assert [c[1] for c in capture.calls] == [201]


def test_access_purchase_runs_inside_containment(repo, access_repo, world, account, caplog):
    caplog.set_level(logging.DEBUG)
    for name in ("httpcore", "httpx", "src"):
        caplog.set_level(logging.DEBUG, logger=name)
    merchant = AccessMerchant()
    signer = CountingSigner(account)
    outcome, cred, _, _ = _undelivered(repo, access_repo, account, merchant, signer)
    _run(
        _service(repo, merchant, account, signer=signer).redeliver(
            outcome.purchase_id, Capture(repo, extract=True), operation_token=cred["operation_token"]
        )
    )
    bad = AccessMerchant(access_body=json.dumps({"tok": TOKEN}).encode())
    key = uuid.uuid4().hex
    bad_cred = _open_second(access_repo, key)
    _run(
        _service(repo, bad, account).purchase(
            _spender(), _access_request(bad_cred, key), capture=Capture(repo, extract=True)
        )
    )
    assert TOKEN not in caplog.text
    assert not [r for r in caplog.records if r.name.startswith("httpcore")]
    caplog.clear()
    logging.getLogger("httpcore.http11").debug("outside %s", TOKEN)
    assert TOKEN in caplog.text


def _open_second(access_repo, key):
    cred, created = access_repo.open_operation(
        adapter="apify",
        buying_agent_id="a1",
        manager_user_id="u1",
        idempotency_key=key,
        fingerprint=_fingerprint(groups=["g2"]),
        amount_atomic=USD,
        share_everyone=False,
        group_ids=["g2"],
        renew_access_id=None,
        lease_s=120,
        lifetime=LIFETIME,
    )
    assert created
    return cred


def test_paid_fetch_never_replays_access_purchase(repo, access_repo, world, account):
    from src.wallet.service import _prepare

    merchant = AccessMerchant()
    service = _service(repo, merchant, account)
    outcome, _cred, _, key = _buy(service, repo, access_repo)
    fetch = _fetch_request("https://merchant.test/data", key)
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE wallet_purchases SET request_sha256 = :s WHERE id = :i"),
            {"s": _prepare(fetch).sha256, "i": outcome.purchase_id},
        )
    sent = len(merchant.requests)
    assert _refusal(lambda: _run(service.purchase(_spender(), fetch))) is Refusal.idempotency_conflict
    assert len(merchant.requests) == sent
    plain_key = uuid.uuid4().hex
    _run(service.purchase(_spender(), _fetch_request("https://merchant.test/other", plain_key)))
    other = _open_second(access_repo, plain_key)
    code = _refusal(
        lambda: _run(service.purchase(_spender(), _access_request(other, plain_key), capture=Capture(repo)))
    )
    assert code is Refusal.idempotency_conflict


@pytest.mark.parametrize(
    "url",
    [
        "https://agi.apify.com/protocols/x402/prepaid-tokens?amount=1&currency=usd",
        "https://agi.apify.com/protocols/x402/prepaid-tokens/extra",
        "https://AGI.apify.com/Protocols/x402/Prepaid-Tokens",
    ],
)
def test_paid_fetch_to_adapter_purchase_url_refused(repo, world, account, url):
    merchant = AccessMerchant()
    service = _service(repo, merchant, account)
    assert _refusal(lambda: _run(service.purchase(_spender(), _fetch_request(url)))) is Refusal.use_buy_access
    assert merchant.requests == []
    assert _count(repo, "wallet_purchases") == 0


def test_unpaid_access_response_refused_and_discarded(repo, access_repo, world, account):
    merchant = AccessMerchant(free_paths={PURCHASE_PATH})
    merchant.body = _purchase_body()
    service = _service(repo, merchant, account)
    key = uuid.uuid4().hex
    cred = _open(access_repo, key)
    capture = Capture(repo, access_repo, cred)
    code = _refusal(lambda: _run(service.purchase(_spender(), _access_request(cred, key), capture=capture)))
    assert code is Refusal.access_not_offered
    assert capture.calls == []
    assert _count(repo, "wallet_purchases") == 0
    assert _vault_copy(access_repo, cred["id"]) is None
    assert _tables_containing(repo, TOKEN) == []


def test_access_quote_records_nothing(repo, access_repo, world, account):
    from src.wallet.access_adapters import APIFY
    from src.wallet.service import PurchaseQuote, PurchaseRequest

    merchant = AccessMerchant()
    service = _service(repo, merchant, account)
    request = PurchaseRequest(
        url=APIFY.purchase_url(USD),
        method="GET",
        body=None,
        headers={"accept": "application/json"},
        max_amount_usd="1",
        purpose="buy apify access",
        expected_deliverable="prepaid token",
        idempotency_key=uuid.uuid4().hex,
        quote_only=True,
        kind="access",
    )
    quote = _run(service.purchase(_spender(), request))
    assert isinstance(quote, PurchaseQuote) and quote.amount_usd == "1"
    assert merchant.paid == []
    for table in ("wallet_purchases", "purchased_access", "access_credentials", "system_secrets", "merchants"):
        assert _count(repo, table) == 0
    key = uuid.uuid4().hex
    cred = _open(access_repo, key)
    capture = Capture(repo, access_repo, cred)
    again = _run(service.purchase(_spender(), _access_request(cred, key, quote_only=True), capture=capture))
    assert isinstance(again, PurchaseQuote)
    assert capture.calls == [] and merchant.paid == []
    assert _count(repo, "wallet_purchases") == 0
    assert _vault_copy(access_repo, cred["id"]) is None


def test_access_idempotency_includes_sharing_and_amount():
    from src.wallet.service import access_fingerprint

    def fp(**over):
        args = {
            "adapter": "apify",
            "amount_atomic": USD,
            "renew_access_id": None,
            "share_everyone": False,
            "group_ids": ["g1", "g2"],
        }
        args.update(over)
        return access_fingerprint(**args)

    base = fp()
    assert fp(group_ids=["g2", "g1"]) == base
    assert fp(group_ids=["g1", "g2", "g1"]) == base
    for over in (
        {"amount_atomic": 2 * USD},
        {"group_ids": ["g1"]},
        {"share_everyone": True},
        {"renew_access_id": "acc1"},
        {"adapter": "other"},
    ):
        assert fp(**over) != base


def _reserve_access(repo, world, cred, *, token, key=None, now=None):
    from src.wallet.limits import ReservationSettings

    merchant, _ = repo.upsert_merchant("https://agi.apify.com", "0x" + "cd" * 20, "base-sepolia", "a1")
    return repo.reserve_purchase(
        wallet_id=world["wallet"]["id"],
        mandate_id=world["mandate"]["id"],
        merchant_id=merchant["id"],
        funding_user_id="u1",
        idempotency_key=key or uuid.uuid4().hex,
        amount=USD,
        fields={
            "method": "GET",
            "url": "https://agi.apify.com/protocols/x402/prepaid-tokens?amount=1&currency=usd",
            "request_sha256": uuid.uuid4().hex,
            "agent_id": "a1",
            "kind": "access",
            "access_credential_id": cred["id"],
        },
        now=now or datetime.now(UTC),
        settings=ReservationSettings(duplicate_window_s=600, max_purchase_atomic=10 * USD, reserved_lease_s=60),
        access_operation_token=token,
        expected_mandate_revision=None,
    )


def _expire_lease(access_repo, credential_id):
    with access_repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE access_credentials SET operation_expires_at = :t WHERE id = :id"),
            {"t": datetime.now(UTC) - timedelta(seconds=1), "id": credential_id},
        )


def _lease(access_repo, credential_id):
    return access_repo.credential(credential_id)["operation_expires_at"]


def test_reserve_and_sign_refuse_stale_operation_token(repo, access_repo, world, account):
    cred = _open(access_repo, uuid.uuid4().hex)
    assert _refusal(lambda: _reserve_access(repo, world, cred, token="stale")) is Refusal.access_operation_lost
    assert _refusal(lambda: _reserve_access(repo, world, cred, token=None)) is Refusal.access_operation_lost
    _expire_lease(access_repo, cred["id"])
    assert (
        _refusal(lambda: _reserve_access(repo, world, cred, token=cred["operation_token"]))
        is Refusal.access_operation_lost
    )
    token = access_repo.claim_operation(cred["id"], from_statuses={"pending"})
    assert _refusal(lambda: _reserve_access(repo, world, cred, token=cred["operation_token"])) is (
        Refusal.access_operation_lost
    )
    assert _count(repo, "wallet_purchases") == 0
    before = _lease(access_repo, cred["id"])
    row, created = _reserve_access(repo, world, cred, token=token)
    assert created and row["kind"] == "access" and row["access_credential_id"] == cred["id"]
    assert _lease(access_repo, cred["id"]) >= before
    now = datetime.now(UTC)
    assert (
        repo.mark_signed(
            row["id"],
            world["wallet"]["address"],
            {"s": 1},
            "0x01",
            now + timedelta(minutes=2),
            now=now,
            access_operation_token="stale",
        )
        is False
    )
    current = repo.get_purchase(row["id"])
    assert current["state"] == "released" and current["refusal"] == "access_operation_lost"

    other = _open_second(access_repo, uuid.uuid4().hex)
    row2, _ = _reserve_access(repo, world, other, token=other["operation_token"])
    _expire_lease(access_repo, other["id"])
    assert (
        repo.mark_signed(
            row2["id"],
            world["wallet"]["address"],
            {"s": 1},
            "0x02",
            now + timedelta(minutes=2),
            now=now,
            access_operation_token=other["operation_token"],
        )
        is False
    )
    assert repo.get_purchase(row2["id"])["refusal"] == "access_operation_lost"


def test_sign_with_live_operation_extends_lease(repo, access_repo, world, account):
    cred = _open(access_repo, uuid.uuid4().hex)
    row, _ = _reserve_access(repo, world, cred, token=cred["operation_token"])
    with access_repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE access_credentials SET operation_expires_at = :t WHERE id = :id"),
            {"t": datetime.now(UTC) + timedelta(seconds=5), "id": cred["id"]},
        )
    now = datetime.now(UTC)
    assert repo.mark_signed(
        row["id"],
        world["wallet"]["address"],
        {"s": 1},
        "0x03",
        now + timedelta(minutes=2),
        now=now,
        access_operation_token=cred["operation_token"],
    )
    assert _lease(access_repo, cred["id"]) > now + timedelta(seconds=60)
    assert repo.purchase_for_credential(cred["id"])["id"] == row["id"]
    assert repo.purchase_for_credential("nope") is None


def _take_over(access_repo, credential_id):
    _expire_lease(access_repo, credential_id)
    token = access_repo.claim_operation(credential_id, from_statuses={"pending"})
    assert token is not None
    return token


def test_stale_holder_replay_never_resends(repo, access_repo, world, account):
    merchant = AccessMerchant(paid_script=["timeout", "timeout", "timeout"])
    signer = CountingSigner(account)
    service = _service(repo, merchant, account, signer=signer)
    outcome, cred, _, key = _buy(service, repo, access_repo)
    assert outcome.status is None and outcome.state == "signed"
    _take_over(access_repo, cred["id"])
    sent = len(merchant.requests)
    stale = Capture(repo)
    code = _refusal(lambda: _run(service.purchase(_spender(), _access_request(cred, key), capture=stale)))
    assert code is Refusal.access_operation_lost
    code = _refusal(
        lambda: _run(service.redeliver(outcome.purchase_id, stale, operation_token=cred["operation_token"]))
    )
    assert code is Refusal.access_operation_lost
    assert len(merchant.requests) == sent and stale.calls == []
    assert _row(repo, outcome.purchase_id)["response_status"] is None
    assert signer.calls == 1


def test_replay_for_another_credential_conflicts(repo, access_repo, world, account):
    merchant = AccessMerchant(paid_script=["timeout", "timeout", "timeout"])
    service = _service(repo, merchant, account)
    _, cred, _, key = _buy(service, repo, access_repo)
    other = _open_second(access_repo, uuid.uuid4().hex)
    sent = len(merchant.requests)
    forged = {**cred, "id": other["id"], "operation_token": other["operation_token"]}
    code = _refusal(lambda: _run(service.purchase(_spender(), _access_request(forged, key), capture=Capture(repo))))
    assert code is Refusal.idempotency_conflict
    assert len(merchant.requests) == sent


class TakeoverCapture(Capture):
    def capture(self, purchase_id, status, body):
        self.calls.append((purchase_id, status))
        _take_over(self.access_repo, self.cred["id"])


def test_lost_fence_during_capture_never_marks_delivered(repo, access_repo, world, account):
    merchant = AccessMerchant()
    service = _service(repo, merchant, account)
    key = uuid.uuid4().hex
    cred = _open(access_repo, key)
    capture = TakeoverCapture(repo, access_repo, cred)
    code = _refusal(lambda: _run(service.purchase(_spender(), _access_request(cred, key), capture=capture)))
    assert code is Refusal.access_operation_lost
    assert [c[1] for c in capture.calls] == [201]
    row = repo.purchase_for_credential(cred["id"])
    assert row["state"] == "signed" and row["response_status"] is None and row["send_attempts"] == 0


def test_second_reservation_for_credential_refused(repo, access_repo, world, account):
    cred = _open(access_repo, uuid.uuid4().hex)
    _reserve_access(repo, world, cred, token=cred["operation_token"])
    code = _refusal(lambda: _reserve_access(repo, world, cred, token=cred["operation_token"]))
    assert code is Refusal.access_operation_lost
    assert _count(repo, "wallet_purchases") == 1


def test_fence_reads_one_clock(repo, access_repo, world, account):
    cred = _open(access_repo, uuid.uuid4().hex)
    _expire_lease(access_repo, cred["id"])
    skewed = datetime.now(UTC) - timedelta(hours=1)
    code = _refusal(lambda: _reserve_access(repo, world, cred, token=cred["operation_token"], now=skewed))
    assert code is Refusal.access_operation_lost


def test_redeliver_settled_at_most_once_per_purchase(repo, access_repo, world, account, monkeypatch):
    from types import MappingProxyType

    from src.wallet import access_adapters
    from src.wallet.service import WalletService

    merchant = AccessMerchant()
    signer = CountingSigner(account)
    outcome, cred, _, _ = _undelivered(repo, access_repo, account, merchant, signer)
    token = cred["operation_token"]
    assert repo.mark_settled(outcome.purchase_id, uuid.uuid4().hex, SETTLE_TX, 100)
    replayable = dataclasses.replace(access_adapters.APIFY, settled_replay=True)
    monkeypatch.setattr(access_adapters, "ADAPTERS", MappingProxyType({"apify": replayable}))
    frozen = WalletService(
        repo=repo,
        http_client_factory=merchant.client,
        chain=FakeChain(),
        signer=signer,
        manifest_fetcher=lambda origin: None,
        intent_check=lambda *a, **k: None,
        spending_enabled=lambda: False,
        turn_reader=lambda session_id: None,
    )
    sent = len(merchant.requests)
    service = _service(repo, merchant, account, signer=signer)
    merchant.paid_script = ["error500"]
    first = _run(frozen.redeliver_settled(outcome.purchase_id, Capture(repo), operation_token=token))
    assert first.refusal is None and first.status == 500 and len(merchant.requests) == sent + 1
    second = _run(service.redeliver_settled(outcome.purchase_id, Capture(repo), operation_token=token))
    assert second.status == 500 and len(merchant.requests) == sent + 1


@pytest.mark.parametrize(
    "url",
    [
        "https://agi.apify.com/protocols/x402/prepaid-tokens/extra?amount=1&currency=usd",
        "https://agi.apify.com/protocols/x402/prepaid-tokens?amount=1&currency=usd&x=1",
        "https://AGI.apify.com/protocols/x402/prepaid-tokens?amount=1&currency=usd",
        "https://agi.apify.com/protocols/x402/prepaid-tokens",
        "https://agi.apify.com/protocols/x402/prepaid-tokens?amount=%C2%B2&currency=usd",
        "https://agi.apify.com/protocols/x402/prepaid-tokens?amount=\u0661&currency=usd",
    ],
)
def test_access_purchase_needs_the_exact_purchase_url(repo, access_repo, world, account, url):
    from src.wallet.service import InvalidPurchaseRequest

    merchant = AccessMerchant()
    key = uuid.uuid4().hex
    cred = _open(access_repo, key)
    with pytest.raises(InvalidPurchaseRequest):
        _run(
            _service(repo, merchant, account).purchase(
                _spender(), _access_request(cred, key, url=url), capture=Capture(repo)
            )
        )
    assert merchant.requests == []
