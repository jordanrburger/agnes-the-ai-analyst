from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from src.wallet.chain import Block, ChainClient, ChainUnavailable
from src.wallet.refusals import WalletRefused

if TYPE_CHECKING:
    from src.repositories.wallet_finance_pg import FinanceSnapshot

logger = logging.getLogger(__name__)

BalanceStatus = Literal["ok", "shortfall", "unknown"]
ChainError = Literal["chain_mismatch", "not_configured", "chain_unavailable"]
UnknownReason = Literal[
    "chain_mismatch", "not_configured", "chain_unavailable", "block_behind_scan", "block_changed", "ledger_unknown"
]
ATTEMPTS = 2


@dataclass(frozen=True)
class BalanceObservation:
    status: BalanceStatus
    network: str
    address: str
    wallet_id: str
    observed_at: datetime
    unknown_reason: UnknownReason | None = None
    block_number: int | None = None
    block_hash: str | None = None
    block_time: datetime | None = None
    chain_balance: int | None = None
    ledger_balance: int | None = None
    signed_pending: int | None = None
    shortfall_atomic: int = 0
    snapshot: FinanceSnapshot | None = None

    @property
    def chain_error(self) -> ChainError | None:
        if self.unknown_reason in ("chain_mismatch", "not_configured", "chain_unavailable"):
            return self.unknown_reason
        return None


def compute_shortfall(ledger_balance: int | None, signed_pending: int, chain_balance: int) -> int | None:
    if ledger_balance is None:
        return None
    return max(0, ledger_balance - signed_pending - chain_balance)


def incident_address(wallet: dict[str, Any]) -> str:
    return str(wallet["address"]).lower()


def shortfall_dedupe_key(network: str, address: str) -> str:
    return f"wallet.balance_shortfall:{network}:{address.lower()}"


def physical_balances(wallets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found: dict[tuple[str, str, str], dict[str, Any]] = {}
    for wallet in wallets:
        if wallet["status"] == "retired":
            continue
        key = (wallet["network"], str(wallet["asset"]).lower(), incident_address(wallet))
        found.setdefault(key, wallet)
    return list(found.values())


def _read_block(chain: ChainClient, wallet: dict[str, Any]) -> tuple[Block, int] | UnknownReason:
    if chain.chain_id() != wallet["chain_id"]:
        return "chain_mismatch"
    block = chain.latest_block()
    balance = chain.balance_at(wallet["asset"], wallet["address"], block.number)
    if chain.block(block.number).hash != block.hash:
        return "block_changed"
    return block, balance


def _unknown(wallet: dict[str, Any], reason: UnknownReason, now: datetime, **fields: Any) -> BalanceObservation:
    return BalanceObservation(
        "unknown", wallet["network"], incident_address(wallet), wallet["id"], now, unknown_reason=reason, **fields
    )


def _attempt(
    wallet: dict[str, Any],
    chain: ChainClient | None,
    chain_error: UnknownReason | None,
    snapshot_for: Callable[[], FinanceSnapshot | None],
    now: datetime,
) -> tuple[BalanceObservation, bool]:
    if chain is None:
        read: tuple[Block, int] | UnknownReason = chain_error or "chain_unavailable"
    else:
        try:
            read = _read_block(chain, wallet)
        except WalletRefused:
            read = "not_configured"
        except ChainUnavailable:
            read = "chain_unavailable"
        except Exception:
            logger.warning("wallet balance observation failed unexpectedly", exc_info=True)
            read = "chain_unavailable"
    snapshot = snapshot_for()
    if isinstance(read, str):
        return _unknown(wallet, read, now, snapshot=snapshot), False
    block, balance = read
    block_time = datetime.fromtimestamp(block.timestamp, UTC)
    stamp: dict[str, Any] = {
        "block_number": block.number,
        "block_hash": block.hash,
        "block_time": block_time,
        "chain_balance": balance,
        "snapshot": snapshot,
    }
    if snapshot is None or snapshot.ledger_balance is None:
        return _unknown(wallet, "ledger_unknown", now, **stamp), False
    cursor = snapshot.generations_cursor_block
    if cursor is not None and block.number < cursor:
        return _unknown(wallet, "block_behind_scan", now, **stamp), True
    shortfall = compute_shortfall(snapshot.ledger_balance, snapshot.signed_pending, balance) or 0
    observation = BalanceObservation(
        "shortfall" if shortfall > 0 else "ok",
        wallet["network"],
        incident_address(wallet),
        wallet["id"],
        now,
        ledger_balance=snapshot.ledger_balance,
        signed_pending=snapshot.signed_pending,
        shortfall_atomic=shortfall,
        **stamp,
    )
    return observation, False


def observe_balance(
    wallet: dict[str, Any],
    chain_for: Callable[[str], ChainClient],
    snapshot_for: Callable[[], FinanceSnapshot | None],
    now: datetime,
) -> BalanceObservation:
    chain: ChainClient | None = None
    chain_error: UnknownReason | None = None
    try:
        chain = chain_for(wallet["network"])
    except WalletRefused:
        chain_error = "not_configured"
    except Exception:
        logger.warning("wallet balance observation could not open the chain client", exc_info=True)
        chain_error = "chain_unavailable"
    observation, retry = _attempt(wallet, chain, chain_error, snapshot_for, now)
    for _ in range(ATTEMPTS - 1):
        if not retry:
            break
        observation, retry = _attempt(wallet, chain, chain_error, snapshot_for, now)
    return observation


def shortfall_payload(observation: BalanceObservation) -> dict[str, Any]:
    return {
        "network": observation.network,
        "address": observation.address,
        "wallet_id": observation.wallet_id,
        "shortfall_atomic": observation.shortfall_atomic,
        "ledger_atomic": observation.ledger_balance,
        "signed_atomic": observation.signed_pending,
        "chain_balance_atomic": observation.chain_balance,
        "block_number": observation.block_number,
        "block_hash": observation.block_hash,
        "last_observed_at": observation.observed_at.isoformat(),
        "first_observed_at": observation.observed_at.isoformat(),
    }
