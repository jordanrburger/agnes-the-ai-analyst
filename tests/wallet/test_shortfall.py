from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from src.wallet.chain import Block
from src.wallet.refusals import Refusal, WalletRefused
from src.wallet.shortfall import compute_shortfall, observe_balance, physical_balances, shortfall_dedupe_key
from tests.wallet.fake_chain import FakeChain

USD = 1_000_000
ADDR = "0xAbCdEf0000000000000000000000000000000001"
OTHER = "0x2222222222222222222222222222222222222222"
USDC = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
NOW = datetime(2026, 10, 8, 12, 0, tzinfo=UTC)


def _wallet(**overrides):
    wallet = {
        "id": "w1",
        "network": "base-sepolia",
        "address": ADDR,
        "asset": USDC,
        "chain_id": 84532,
        "status": "active",
    }
    return {**wallet, **overrides}


def _snapshot(ledger=100 * USD, signed=0, cursor=None):
    return SimpleNamespace(ledger_balance=ledger, signed_pending=signed, generations_cursor_block=cursor)


def _chain(balance=100 * USD, block=10):
    chain = FakeChain(balances={ADDR.lower(): balance})
    chain.add_block(block, timestamp=1_790_000_000)
    return chain


def _observe(chain, snapshots, wallet=None):
    queue = list(snapshots)

    def snapshot_for():
        chain.calls.append("snapshot")
        return queue.pop(0) if len(queue) > 1 else queue[0]

    return observe_balance(wallet or _wallet(), lambda network: chain, snapshot_for, NOW)


@pytest.mark.parametrize(
    "ledger,signed,chain,expected",
    [
        (100, 0, 100, 0),
        (100, 0, 130, 0),
        (100, 30, 70, 0),
        (100, 30, 69, 1),
        (100, 100, 0, 0),
        (100, 0, 0, 100),
        (0, 0, 0, 0),
    ],
)
def test_shortfall_is_ledger_minus_signed_minus_chain_floored_at_zero(ledger, signed, chain, expected):
    assert compute_shortfall(ledger, signed, chain) == expected


def test_unknown_ledger_has_no_shortfall_figure():
    assert compute_shortfall(None, 0, 5) is None


def test_healthy_balance_is_ok():
    observation = _observe(_chain(), [_snapshot()])
    assert observation.status == "ok"
    assert observation.shortfall_atomic == 0
    assert observation.block_number == 10
    assert observation.block_hash == "0x" + f"{10:064x}"
    assert observation.block_time == datetime.fromtimestamp(1_790_000_000, UTC)
    assert observation.chain_balance == 100 * USD
    assert observation.ledger_balance == 100 * USD


def test_signed_purchases_are_subtracted_from_what_the_ledger_owes():
    observation = _observe(_chain(balance=70 * USD), [_snapshot(signed=30 * USD)])
    assert observation.status == "ok"


def test_missing_funds_beyond_signed_purchases_are_a_shortfall():
    observation = _observe(_chain(balance=60 * USD), [_snapshot(signed=30 * USD)])
    assert observation.status == "shortfall"
    assert observation.shortfall_atomic == 10 * USD
    assert observation.ledger_balance == 100 * USD
    assert observation.signed_pending == 30 * USD
    assert observation.chain_balance == 60 * USD


def test_unknown_ledger_is_unknown_never_healthy():
    observation = _observe(_chain(balance=0), [_snapshot(ledger=None)])
    assert observation.status == "unknown"
    assert observation.unknown_reason == "ledger_unknown"


def test_balance_is_read_at_a_block_before_the_database_snapshot():
    chain = _chain()
    _observe(chain, [_snapshot()])
    assert chain.calls.index("balance_at") < chain.calls.index("snapshot")


def test_signing_between_the_balance_read_and_the_snapshot_cannot_raise_a_false_alarm():
    chain = _chain(balance=100 * USD)
    observation = _observe(chain, [_snapshot(ledger=100 * USD, signed=40 * USD)])
    assert observation.status == "ok"


def test_a_deposit_journaled_after_the_balance_read_is_retried_then_unknown():
    chain = _chain(balance=50 * USD, block=10)
    observation = _observe(chain, [_snapshot(ledger=150 * USD, cursor=11)])
    assert observation.status == "unknown"
    assert observation.unknown_reason == "block_behind_scan"
    assert chain.calls.count("balance_at") == 2


def test_the_retry_uses_a_fresh_block_and_can_succeed():
    chain = _chain(balance=50 * USD, block=10)
    chain.add_block(12, timestamp=1_790_000_024)
    chain.latest = 10

    def snapshot_for():
        chain.latest = 12
        chain.balances[ADDR.lower()] = 150 * USD
        return _snapshot(ledger=150 * USD, cursor=11)

    observation = observe_balance(_wallet(), lambda network: chain, snapshot_for, NOW)
    assert observation.status == "ok"
    assert observation.block_number == 12


def test_a_block_below_a_contributing_cursor_is_unknown_not_an_alarm():
    observation = _observe(_chain(balance=0, block=5), [_snapshot(cursor=9)])
    assert observation.status == "unknown"
    assert observation.unknown_reason == "block_behind_scan"
    assert observation.shortfall_atomic == 0


def test_a_block_at_the_cursor_is_evaluated():
    observation = _observe(_chain(balance=60 * USD, block=9), [_snapshot(cursor=9)])
    assert observation.status == "shortfall"


def test_wrong_chain_is_unknown():
    chain = _chain()
    chain.chain_id_value = 1
    observation = _observe(chain, [_snapshot()])
    assert observation.status == "unknown"
    assert observation.unknown_reason == "chain_mismatch"
    assert observation.chain_error == "chain_mismatch"


def test_unavailable_chain_is_unknown_and_still_carries_the_snapshot():
    chain = _chain()
    chain.unavailable = True
    snapshot = _snapshot()
    observation = _observe(chain, [snapshot])
    assert observation.status == "unknown"
    assert observation.unknown_reason == "chain_unavailable"
    assert observation.snapshot is snapshot


def test_missing_rpc_is_unknown_not_configured():
    def chain_for(network):
        raise WalletRefused(Refusal.wallet_not_configured, "rpc url is not set")

    observation = observe_balance(_wallet(), chain_for, lambda: _snapshot(), NOW)
    assert observation.status == "unknown"
    assert observation.unknown_reason == "not_configured"


def test_an_unexpected_chain_error_is_unknown_not_raised():
    class Broken(FakeChain):
        def latest_block(self):
            raise RuntimeError("boom")

    chain = Broken(balances={ADDR.lower(): 0})
    observation = _observe(chain, [_snapshot()])
    assert observation.status == "unknown"
    assert observation.unknown_reason == "chain_unavailable"


def test_a_block_replaced_while_reading_is_unknown():
    class Reorg(FakeChain):
        def balance_at(self, asset, address, block_number):
            result = super().balance_at(asset, address, block_number)
            self.blocks[block_number] = Block(block_number, "0xdead", "0x0", 0)
            return result

    chain = Reorg(balances={ADDR.lower(): 0})
    chain.add_block(10)
    observation = _observe(chain, [_snapshot()])
    assert observation.status == "unknown"
    assert observation.unknown_reason == "block_changed"


def test_one_physical_balance_per_address_whatever_its_generations():
    wallets = [
        _wallet(id="w1", status="retired"),
        _wallet(id="w2", address=ADDR.lower(), status="active"),
        _wallet(id="w3", address=OTHER, status="frozen"),
    ]
    found = physical_balances(wallets)
    assert [w["id"] for w in found] == ["w2", "w3"]


def test_a_fully_retired_address_is_out_of_scope():
    assert physical_balances([_wallet(status="retired")]) == []


def test_the_incident_key_ignores_the_address_case():
    assert shortfall_dedupe_key("base", ADDR) == shortfall_dedupe_key("base", ADDR.lower())
