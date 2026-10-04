from __future__ import annotations

import asyncio
import secrets
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from eth_account import Account
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule, run_state_machine_as_test

from src.wallet.refusals import WalletRefused
from tests.db_pg._schema_replay import migrate_to_head
from tests.db_pg._stateful import STATEFUL_SETTINGS
from tests.wallet.fake_chain import FakeChain
from tests.wallet.fake_merchant import MERCHANT_ORIGIN, MERCHANT_PAY_TO, FakeMerchant

REPO_ROOT = Path(__file__).resolve().parents[2]
USD = 1_000_000
PRICE = 250_000
USDC = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
MANDATE_LIMITS = {"a1": USD, "a2": USD // 2}
DAILY = USD
MONTHLY = USD + USD // 4
SHARED_KEYS = ("k0", "k1", "k2", "k3")
AGENTS = ("a1", "a2")
SCRIPTS = ("ok", "timeout", "error500", "reject402")
ADMIN = (None, "freeze", "unfreeze", "user_freeze", "user_unfreeze", "revoke_a1", "revoke_a2")
HALTING = ("freeze", "user_freeze")
WALLET_TABLES = (
    "wallet_chain_events",
    "wallet_journal",
    "wallet_purchases",
    "wallet_notices",
    "spending_mandates",
    "merchants",
    "wallet_allowances",
    "wallets",
)


class _Signer:
    def __init__(self, key: str):
        from src.wallet.signer import OperatingSigner

        self._inner = OperatingSigner(key)
        self.address = self._inner.address

    def sign_authorization(self, auth, token_name, token_version, network):
        return self._inner.sign_authorization(auth, token_name, token_version, network)


class WalletConcurrency(RuleBasedStateMachine):
    engine: Any = None
    repo: Any = None

    def __init__(self) -> None:
        super().__init__()
        with self.engine.begin() as conn:
            conn.execute(sa.text(f"TRUNCATE {', '.join(WALLET_TABLES)} CASCADE"))
        account = Account.create()
        self.signer = _Signer(account.key.hex())
        self.wallet = self.repo.create_wallet(account.address, "base-sepolia", USDC)
        self.repo.upsert_allowance("u1", DAILY, MONTHLY, False, "admin")
        self.mandates = {
            agent: self.repo.create_mandate(
                wallet_id=self.wallet["id"],
                funding_user_id="u1",
                agent_id=agent,
                session_id=f"s-{agent}",
                task="research the market",
                amount_atomic=limit,
                period="none",
                per_purchase_cap_atomic=None,
                expires_at=datetime.now(UTC) + timedelta(days=1),
            )
            for agent, limit in MANDATE_LIMITS.items()
        }
        self.merchant = FakeMerchant(price_atomic=PRICE)
        self.chain = FakeChain()
        self.block = 1
        self.chain.add_block(self.block, timestamp=0)
        self.chain_time = 0
        self.used_nonces: set[str] = set()
        self.key_agent: dict[str, str] = {}
        self.fresh = 0
        self._sends: list[tuple[int, int]] = []
        self._send_lock = threading.Lock()
        self._barrier: threading.Barrier | None = None
        self._on_first_paid: Any = None
        self.reconcile()

    def _client_factory(self, tag: int):
        async def record(request: httpx.Request) -> None:
            if "payment-signature" not in request.headers and "x-payment" not in request.headers:
                return
            with self._send_lock:
                self._sends.append((tag, len(self._sends)))
                fire = self._on_first_paid
                self._on_first_paid = None
            if fire is not None:
                await asyncio.to_thread(fire)

        app: Any = self.merchant

        def factory(timeout: float) -> httpx.AsyncClient:
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                timeout=timeout,
                follow_redirects=False,
                event_hooks={"request": [record]},
            )

        return factory

    def _service(self, tag: int = 0):
        from src.wallet.service import WalletService

        return WalletService(
            repo=self.repo,
            http_client_factory=self._client_factory(tag),
            chain=self.chain,
            signer=self.signer,
            manifest_fetcher=self.merchant.fetch_manifest,
            intent_check=self._intent,
            spending_enabled=lambda: True,
            turn_reader=lambda session_id: None,
        )

    def _intent(self, *args, **kwargs):
        barrier = getattr(self, "_barrier", None)
        if barrier is not None:
            try:
                barrier.wait(timeout=0.3)
            except threading.BrokenBarrierError:
                pass

    def _rows(self, sql: str, **params) -> list[dict]:
        with self.engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(sa.text(sql), params).all()]

    def _wallet_status(self) -> str:
        return self._rows("SELECT status FROM wallets WHERE id = :i", i=self.wallet["id"])[0]["status"]

    def _user_frozen(self) -> bool:
        return bool(self._rows("SELECT frozen FROM wallet_allowances WHERE user_id = 'u1'")[0]["frozen"])

    def _request(self, key: str):
        from src.wallet.service import PurchaseRequest, Spender

        agent = self.key_agent.setdefault(key, AGENTS[len(self.key_agent) % 2])
        spender = Spender(agent_id=agent, session_id=f"s-{agent}", funding_user_id="u1")
        req = PurchaseRequest(
            url=f"{MERCHANT_ORIGIN}/data?k={key}",
            method="GET",
            body=None,
            headers={"accept": "application/json"},
            max_amount_usd="1",
            purpose="buy a dataset",
            expected_deliverable="json data",
            idempotency_key=key,
        )
        return spender, req

    def _admin(self, action: str | None) -> None:
        if action is None:
            return
        if action == "freeze":
            self.repo.transition_live_wallet("active", "frozen")
        elif action == "unfreeze":
            self.repo.transition_live_wallet("frozen", "active")
        elif action in ("user_freeze", "user_unfreeze"):
            self.repo.upsert_allowance("u1", DAILY, MONTHLY, action == "user_freeze", "admin")
        else:
            self.repo.revoke_mandate(self.mandates[action.split("_")[1]]["id"], "admin")

    def _halted(self) -> bool:
        return self._wallet_status() != "active" or self._user_frozen()

    @rule(
        picks=st.lists(st.one_of(st.sampled_from(SHARED_KEYS), st.just(None)), min_size=1, max_size=3),
        script=st.lists(st.sampled_from(SCRIPTS), max_size=4),
        admin=st.sampled_from(ADMIN),
        on_first_paid=st.booleans(),
    )
    def race(self, picks, script, admin, on_first_paid):
        keys = []
        for pick in picks:
            if pick is None:
                self.fresh += 1
                pick = f"fresh-{self.fresh}"
            keys.append(pick)
        halted_before = self._halted() and admin not in ("unfreeze", "user_unfreeze")
        paid_before = len(self.merchant.paid)
        self.merchant.paid_script = list(script)
        self._sends = []
        self._send_lock = threading.Lock()
        halt_mark: list[int] = []
        self._barrier = threading.Barrier(len(keys)) if len(keys) > 1 else None

        failures: list[BaseException] = []

        def buy(tag, key):
            try:
                spender, req = self._request(key)
                asyncio.run(self._service(tag).purchase(spender, req))
            except WalletRefused:
                pass
            except BaseException as exc:
                failures.append(exc)

        def act():
            try:
                self._admin(admin)
                if admin in HALTING:
                    with self._send_lock:
                        halt_mark.append(len(self._sends))
            except BaseException as exc:
                failures.append(exc)

        threads = [threading.Thread(target=buy, args=(i, k)) for i, k in enumerate(keys)]
        if on_first_paid:
            self._on_first_paid = act
        else:
            threads.append(threading.Thread(target=act))
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self._barrier = None
        hook_fired = self._on_first_paid is None
        self._on_first_paid = None
        if on_first_paid and not hook_fired and not any(t.is_alive() for t in threads):
            act()
        if failures:
            raise failures[0]
        assert not any(t.is_alive() for t in threads)
        if halted_before:
            assert len(self.merchant.paid) == paid_before
        if halt_mark:
            late = [tag for tag, seq in self._sends if seq >= halt_mark[0]]
            assert all(late.count(tag) <= 1 for tag in set(late))

    @rule(action=st.sampled_from(ADMIN[1:]))
    def admin(self, action):
        self._admin(action)

    @rule(data=st.data())
    def merchant_settles(self, data):
        pick = data.draw(st.integers(min_value=0, max_value=1023))
        candidates = sorted({p.nonce.lower() for p in self.merchant.paid if p.valid and p.nonce} - self.used_nonces)
        live = [
            n
            for n in candidates
            if any(
                r["valid_before"].timestamp() > self.chain_time
                for r in self._rows("SELECT valid_before FROM wallet_purchases WHERE lower(nonce) = :n", n=n)
            )
        ]
        if not live:
            return
        nonce = live[pick % len(live)]
        self.block += 1
        tx = "0x" + secrets.token_hex(32)
        self.chain.add_block(self.block, timestamp=self.chain_time)
        self.chain.emit("authorization_used", self.block, tx, 0, nonce=nonce)
        self.chain.emit("transfer_out", self.block, tx, 1, counterparty=MERCHANT_PAY_TO, amount=PRICE)
        self.used_nonces.add(nonce)

    @rule()
    def time_passes(self):
        self.chain_time = int((datetime.now(UTC) + timedelta(days=1)).timestamp())
        self.block += 1
        self.chain.add_block(self.block, timestamp=self.chain_time)

    @rule()
    def reconcile(self):
        from src.wallet.reconcile import reconcile_once

        self.repo.release_stale_reserved(datetime.now(UTC) + timedelta(hours=1), 60)
        reconcile_once(datetime.now(UTC), lambda network: self.chain)

    @invariant()
    def limits_hold(self):
        for agent, limit in MANDATE_LIMITS.items():
            used = self._rows(
                "SELECT COALESCE(SUM(amount_atomic), 0) AS s FROM wallet_purchases"
                " WHERE mandate_id = :m AND state IN ('reserved', 'signed', 'settled')",
                m=self.mandates[agent]["id"],
            )[0]["s"]
            assert used <= limit
        user = self._rows(
            "SELECT COALESCE(SUM(amount_atomic), 0) AS s FROM wallet_purchases"
            " WHERE funding_user_id = 'u1' AND state IN ('reserved', 'signed', 'settled')"
        )[0]["s"]
        assert user <= min(DAILY, MONTHLY)

    @invariant()
    def one_authorization_per_key(self):
        rows = self._rows("SELECT idempotency_key, nonce FROM wallet_purchases WHERE nonce IS NOT NULL")
        by_nonce = {r["nonce"].lower(): r["idempotency_key"] for r in rows}
        sent: dict[str, set[str]] = {}
        for paid in self.merchant.paid:
            if paid.nonce is None:
                continue
            key = by_nonce.get(paid.nonce.lower())
            assert key is not None
            sent.setdefault(key, set()).add(paid.nonce.lower())
        assert all(len(nonces) == 1 for nonces in sent.values())

    @invariant()
    def settled_once_and_only_from_chain(self):
        for row in self._rows("SELECT id, nonce, state FROM wallet_purchases WHERE state = 'settled'"):
            assert row["nonce"].lower() in self.used_nonces
            entries = self._rows("SELECT amount_atomic FROM wallet_journal WHERE purchase_id = :p", p=row["id"])
            assert sorted(e["amount_atomic"] for e in entries) == [-PRICE, PRICE]

    @invariant()
    def no_unaccounted_spend(self):
        rows = self._rows("SELECT nonce, state FROM wallet_purchases WHERE nonce IS NOT NULL")
        states = {r["nonce"].lower(): r["state"] for r in rows}
        for nonce in self.used_nonces:
            assert nonce in states
            assert states[nonce] != "released"
        assert not self._rows("SELECT 1 FROM wallet_journal WHERE kind = 'outflow_unexplained'")


@pytest.fixture
def wallet_env(monkeypatch, pg_engine):
    from alembic.config import Config

    from src.repositories.wallet_pg import WalletPgRepository

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    repo = WalletPgRepository(pg_engine)
    monkeypatch.setattr("src.wallet.reconcile.wallet_repo", lambda: repo)
    monkeypatch.setattr("src.wallet.reconcile.deliver_pending", lambda r: (0, 0))
    return repo


@pytest.mark.timeout(180)
def test_wallet_purchases_hold_their_invariants_under_concurrency(wallet_env):
    machine = type("BoundWalletConcurrency", (WalletConcurrency,), {"engine": wallet_env._engine, "repo": wallet_env})
    run_state_machine_as_test(machine, settings=STATEFUL_SETTINGS)
