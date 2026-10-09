from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

from src.wallet.chain import Block, ChainBudgetExhausted, ChainEvent, ChainRateLimited, ChainUnavailable
from src.wallet.networks import BASE_SEPOLIA

TOKEN_NAME = "USDC"
TOKEN_VERSION = "2"


@dataclass
class FakeChain:
    token_name: str = TOKEN_NAME
    token_version: str = TOKEN_VERSION
    chain_id_value: int = BASE_SEPOLIA.chain_id
    unavailable: bool = False
    domain_error: BaseException | None = None
    balances: dict[str, int] = field(default_factory=dict)
    blocks: dict[int, Block] = field(default_factory=dict)
    chain_events: list[ChainEvent] = field(default_factory=list)
    failed_receipts: set[str] = field(default_factory=set)
    owners: dict[tuple[str, int, str], str] = field(default_factory=dict)
    finalized: int = 0
    latest: int | None = None
    calls: list[str] = field(default_factory=list)
    rate_limited: bool = False
    receipt_failure_at: int | None = None
    receipt_error: ChainUnavailable | None = None
    receipt_calls: list[tuple[int, float]] = field(default_factory=list)
    on_receipt: Callable[[int], None] | None = None

    def _enter(self, name: str) -> None:
        self.calls.append(name)
        if self.unavailable:
            raise ChainUnavailable(f"{name}: fake chain unavailable")

    def token_domain(self, asset: str) -> tuple[str, str]:
        self._enter("token_domain")
        if self.domain_error is not None:
            raise self.domain_error
        return self.token_name, self.token_version

    def balance_of(self, asset: str, address: str) -> int:
        self._enter("balance_of")
        return self.balances.get(address.lower(), 0)

    def balance_at(self, asset: str, address: str, block_number: int) -> int:
        self._enter("balance_at")
        key = address.lower()
        if key not in self.balances:
            raise ChainUnavailable("balance_at: no balance set")
        return self.balances[key]

    def latest_block(self) -> Block:
        self._enter("latest_block")
        number = self.latest if self.latest is not None else self.finalized
        if number not in self.blocks:
            self.add_block(number)
        return self.blocks[number]

    def chain_id(self) -> int:
        self._enter("chain_id")
        return self.chain_id_value

    def add_block(self, number: int, timestamp: int = 0, parent_hash: str | None = None) -> Block:
        block = Block(
            number=number,
            hash="0x" + f"{number:064x}",
            parent_hash=parent_hash or "0x" + f"{max(number - 1, 0):064x}",
            timestamp=timestamp,
        )
        self.blocks[number] = block
        self.finalized = max(self.finalized, number)
        return block

    def finalized_block(self) -> Block:
        self._enter("finalized_block")
        if self.finalized not in self.blocks:
            self.add_block(self.finalized)
        return self.blocks[self.finalized]

    def block(self, number: int) -> Block:
        self._enter("block")
        if number not in self.blocks:
            raise ChainUnavailable("block not found")
        return self.blocks[number]

    def events(
        self, asset: str, address: str, from_block: int, to_block: int, *, max_blocks: int | None = None
    ) -> list[ChainEvent]:
        self._enter("events")
        if self.rate_limited:
            raise ChainRateLimited(
                method="eth_getLogs", http_status=429, rpc_code=-32011, detail="request limit reached"
            )
        wanted = address.lower()
        found = [
            e
            for e in self.chain_events
            if from_block <= e.block_number <= to_block
            and self.owners.get((e.tx_hash, e.log_index, e.kind), wanted) == wanted
        ]
        dated = set(sorted({e.block_number for e in found})[:max_blocks])
        return sorted(
            (
                replace(e, block_time=datetime.fromtimestamp(self.blocks[e.block_number].timestamp, UTC))
                for e in found
                if e.block_number in dated
            ),
            key=lambda e: (e.block_number, e.log_index),
        )

    def receipt_events(
        self,
        asset: str,
        address: str,
        number: int,
        *,
        expected_parent: str | None = None,
        remaining: Callable[[], float] | None = None,
    ) -> tuple[Block, list[ChainEvent]]:
        self._enter("receipt_events")
        left = 15.0 if remaining is None else remaining()
        if left <= 0:
            raise ChainBudgetExhausted(f"block {number}: receipt budget exhausted")
        self.receipt_calls.append((number, min(15.0, left)))
        if self.on_receipt is not None:
            self.on_receipt(number)
        if self.receipt_failure_at is not None and number >= self.receipt_failure_at:
            raise self.receipt_error or ChainUnavailable(method="eth_getBlockReceipts", http_status=503)
        if number not in self.blocks:
            raise ChainUnavailable("block not found")
        block = self.blocks[number]
        if expected_parent is not None and block.parent_hash != expected_parent:
            raise ChainUnavailable(f"block {number}: parent hash does not link to the previous block")
        wanted = address.lower()
        timestamp = datetime.fromtimestamp(block.timestamp, UTC)
        events = [
            replace(e, block_time=timestamp)
            for e in self.chain_events
            if e.block_number == number and self.owners.get((e.tx_hash, e.log_index, e.kind), wanted) == wanted
        ]
        return block, sorted(events, key=lambda e: e.log_index)

    def receipt_ok(self, tx_hash: str) -> bool:
        self._enter("receipt_ok")
        return tx_hash not in self.failed_receipts

    def emit(
        self,
        kind: str,
        block_number: int,
        tx_hash: str,
        log_index: int,
        *,
        counterparty: str | None = None,
        amount: int | None = None,
        nonce: str | None = None,
        timestamp: int | None = None,
        address: str | None = None,
    ) -> ChainEvent:
        block = self.blocks.get(block_number)
        if block is None:
            block = self.add_block(block_number, timestamp=timestamp or 0)
        event = ChainEvent(
            kind=kind,
            counterparty=counterparty,
            amount_atomic=amount,
            nonce=nonce,
            tx_hash=tx_hash,
            log_index=log_index,
            block_number=block_number,
            block_hash=block.hash,
        )
        self.chain_events.append(event)
        if address is not None:
            self.owners[(tx_hash, log_index, kind)] = address.lower()
        return event
