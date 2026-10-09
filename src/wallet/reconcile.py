from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from app.instance_config import get_value
from src.repositories import RequiresPostgresBackend, wallet_finance_repo, wallet_repo
from src.repositories.wallet_pg import JournalEntry, NoticeDraft
from src.wallet.attention import ScanFailure
from src.wallet.chain import (
    Block,
    ChainBudgetExhausted,
    ChainClient,
    ChainEvent,
    ChainRangeRefused,
    ChainRateLimited,
    ChainUnavailable,
)
from src.wallet.limits import day_bounds, month_bounds
from src.wallet.merchants import canonical_origin
from src.wallet.notice_recovery import resolve_recovered, sweep_recovered
from src.wallet.notices import GRANT_RECIPIENTS, deliver_pending
from src.wallet.refusals import Refusal, WalletRefused
from src.wallet.shortfall import (
    BalanceObservation,
    observe_balance,
    physical_balances,
    shortfall_dedupe_key,
    shortfall_payload,
)
from src.wallet.units import usd_to_atomic

logger = logging.getLogger(__name__)

MAX_SCAN_BLOCKS = 500
MAX_SCAN_ROUNDS = 10
MAX_LOG_WINDOWS_PER_RUN = 20
MAX_DATED_BLOCKS = 100
MAX_RECEIPT_BLOCKS_PER_RUN = 60
RECEIPT_RUN_SECONDS = 35.0
ASSUMED_BLOCK_SECONDS = 2
KEEP_PACE_BLOCKS_PER_RUN = 2 * 60 // ASSUMED_BLOCK_SECONDS
CLOCK_SKEW_MARGIN_S = 300
EXPLAINING_STATES = ("signed", "settled")


@dataclass
class ReconcileReport:
    settled: int = 0
    released: int = 0
    halted_wallets: int = 0
    topups: int = 0
    unexplained: int = 0
    notices_enqueued: int = 0
    notices_delivered: int = 0
    failures: list[dict[str, str]] = field(default_factory=list)


@dataclass
class _Run:
    clock: Callable[[], float]
    started: float
    blocks_left: int = MAX_RECEIPT_BLOCKS_PER_RUN
    receipt_networks: set[str] = field(default_factory=set)
    ceilings: dict[str, Block] = field(default_factory=dict)
    limits: dict[str, ChainRateLimited] = field(default_factory=dict)

    def use_receipts(self, network: str, ceiling: Block, limited: ChainRateLimited) -> None:
        self.receipt_networks.add(network)
        self.ceilings.setdefault(network, ceiling)
        self.limits.setdefault(network, limited)

    def remaining(self) -> float:
        return RECEIPT_RUN_SECONDS - (self.clock() - self.started)

    def start_block(self) -> bool:
        if self.blocks_left <= 0 or self.remaining() <= 0:
            return False
        self.blocks_left -= 1
        return True


class _Halted(Exception):
    pass


class ScanContended(Exception):
    pass


class ProviderCapacityInsufficient(ChainUnavailable):
    pass


class _ScanFailed(Exception):
    def __init__(self, error: Exception, block: int | None, block_hash: str | None):
        super().__init__(str(error))
        self.error = error
        self.block = block
        self.block_hash = block_hash


def reconcile_once(
    now: datetime, chain_for: Callable[[str], ChainClient], clock: Callable[[], float] = time.monotonic
) -> ReconcileReport:
    repo = wallet_repo()
    run = _Run(clock=clock, started=clock())
    report = ReconcileReport()
    chains: dict[str, ChainClient] = {}
    _balance_shortfalls(repo, chains, chain_for, now, report)
    lease_s = int(get_value("wallet", "reserved_lease_seconds", default=60))
    report.released += repo.release_stale_reserved(now, lease_s)
    for wallet in repo.wallets_to_scan():
        try:
            _reconcile_wallet(repo, chains, chain_for, wallet, now, report, run)
        except _Halted:
            report.halted_wallets += 1
        except _ScanFailed as failed:
            logger.warning("wallet-reconcile: scan of wallet %s failed: %s", wallet["id"], failed.error)
            report.failures.append({"wallet_id": wallet["id"], "error": _failure_text(failed.error)})
            _record_failure(repo, wallet["id"], _failure_code(failed.error), now, failed)
        except ScanContended as exc:
            logger.info("wallet-reconcile: wallet %s: %s", wallet["id"], exc)
            report.failures.append({"wallet_id": wallet["id"], "error": str(exc)})
        except (ChainUnavailable, WalletRefused) as exc:
            logger.warning("wallet-reconcile: chain unavailable for wallet %s: %s", wallet["id"], exc)
            report.failures.append({"wallet_id": wallet["id"], "error": _failure_text(exc)})
        except Exception as exc:
            logger.exception("wallet-reconcile: wallet %s failed", wallet["id"])
            report.failures.append({"wallet_id": wallet["id"], "error": type(exc).__name__})
    try:
        _allowance_notices(repo, now, report)
    except Exception as exc:
        logger.exception("wallet-reconcile: allowance notices failed")
        report.failures.append({"wallet_id": "", "error": type(exc).__name__})
    sweep_recovered(repo)
    try:
        report.notices_delivered, undelivered = deliver_pending(repo)
    except Exception:
        logger.exception("wallet-reconcile: notice delivery failed")
        undelivered = 1
    if undelivered:
        report.failures.append({"wallet_id": "", "error": "notice_delivery_failed"})
    return report


def _balance_shortfalls(
    repo: Any,
    chains: dict[str, ChainClient],
    chain_for: Callable[[str], ChainClient],
    now: datetime,
    report: ReconcileReport,
) -> None:
    def cached(network: str) -> ChainClient:
        if network not in chains:
            chains[network] = chain_for(network)
        return chains[network]

    try:
        balances = physical_balances(repo.wallets_to_scan())
        finance = wallet_finance_repo()
    except RequiresPostgresBackend:
        return
    except Exception:
        logger.exception("wallet-reconcile: preparing the balance check failed")
        report.failures.append({"wallet_id": "", "error": "balance_check_failed"})
        return
    for wallet in balances:
        try:
            observation = observe_balance(wallet, cached, partial(finance.finance_snapshot, wallet["id"], now), now)
            if observation.status == "shortfall":
                draft = NoticeDraft(
                    shortfall_dedupe_key(observation.network, observation.address),
                    "wallet.balance_shortfall",
                    GRANT_RECIPIENTS,
                    shortfall_payload(observation),
                )
                if repo.upsert_open_notice(draft):
                    report.notices_enqueued += 1
            elif observation.status == "ok" and not _older_than_incident(repo, observation):
                resolve_recovered(
                    repo,
                    "wallet.balance_shortfall",
                    {"network": observation.network, "address": observation.address},
                    "The balance deficit is now accounted for in the ledger; review unexplained outflows if any.",
                )
        except Exception:
            logger.exception("wallet-reconcile: balance check of wallet %s failed", wallet["id"])
            report.failures.append({"wallet_id": wallet["id"], "error": "balance_check_failed"})


def _older_than_incident(repo: Any, observation: BalanceObservation) -> bool:
    payload = repo.open_notice_payload(shortfall_dedupe_key(observation.network, observation.address))
    if payload is None:
        return False
    seen = payload.get("block_number")
    return isinstance(seen, int) and (observation.block_number is None or observation.block_number < seen)


def _failure_code(exc: Exception) -> ScanFailure:
    if isinstance(exc, ProviderCapacityInsufficient):
        return "provider_capacity_insufficient"
    if isinstance(exc, ChainRateLimited):
        return "provider_rate_limited"
    if isinstance(exc, ChainRangeRefused):
        return "provider_refused_range"
    if isinstance(exc, ChainUnavailable):
        return "provider_unavailable"
    if isinstance(exc, WalletRefused) and exc.code == Refusal.wallet_not_configured:
        return "not_configured"
    return "other"


def _record_failure(repo: Any, wallet_id: str, code: ScanFailure, now: datetime, failed: _ScanFailed) -> None:
    try:
        detail = failed.error.display if isinstance(failed.error, ChainUnavailable) else None
        repo.record_scan_failure(wallet_id, code, now, failed.block, failed.block_hash, detail)
    except Exception:
        logger.warning("wallet-reconcile: could not record the scan failure of wallet %s", wallet_id, exc_info=True)


def _clear_failure(repo: Any, wallet_id: str, now: datetime) -> None:
    try:
        repo.clear_scan_failure(wallet_id, now)
    except Exception:
        logger.warning("wallet-reconcile: could not clear the scan failure of wallet %s", wallet_id, exc_info=True)


def _failure_text(exc: Exception) -> str:
    return exc.detail if isinstance(exc, WalletRefused) and exc.detail else str(exc)


def _reconcile_wallet(
    repo: Any,
    chains: dict[str, ChainClient],
    chain_for: Callable[[str], ChainClient],
    wallet: dict[str, Any],
    now: datetime,
    report: ReconcileReport,
    run: _Run,
) -> None:
    if wallet["scan_halted_reason"]:
        raise _Halted()
    position: list[Block | None] = [None]
    try:
        if wallet["network"] not in chains:
            chains[wallet["network"]] = chain_for(wallet["network"])
        chain = chains[wallet["network"]]
        chain_id = chain.chain_id()
        if chain_id != wallet["chain_id"]:
            _wrong_chain(repo, wallet, chain_id, now, report)
        resolve_recovered(
            repo,
            "wallet.rpc_mismatch",
            {"network": wallet["network"]},
            "the RPC points at the expected chain again",
        )
        cursor, initialized = _cursor(repo, chain, wallet, report)
        position[0] = cursor
        cursor, scan_error = _scan(repo, chain, wallet, cursor, now, report, run, initialized=initialized)
        position[0] = cursor
    except (_Halted, ScanContended):
        raise
    except Exception as exc:
        raise _scan_failed(exc, wallet, position[0]) from None
    if scan_error is not None:
        if cursor.number > (wallet["scan_cursor_block"] or -1):
            try:
                _resolve_signed(repo, chain, wallet, cursor, now, report)
            except Exception:
                logger.warning("wallet-reconcile: settlement after a partial scan failed", exc_info=True)
        raise _scan_failed(scan_error, wallet, cursor)
    try:
        _resolve_signed(repo, chain, wallet, cursor, now, report)
    except ChainUnavailable as exc:
        raise _scan_failed(exc, wallet, cursor) from None
    _clear_failure(repo, wallet["id"], now)
    if wallet["status"] != "retired":
        _low_balance(repo, chain, wallet, now, report)


def _scan_failed(error: Exception, wallet: dict[str, Any], cursor: Block | None) -> _ScanFailed:
    if cursor is not None:
        return _ScanFailed(error, cursor.number, cursor.hash)
    return _ScanFailed(error, wallet["scan_cursor_block"], wallet["scan_cursor_hash"])


def _wrong_chain(repo: Any, wallet: dict[str, Any], chain_id: int, now: datetime, report: ReconcileReport) -> None:
    network = wallet["network"]
    if repo.enqueue_notice(
        f"wallet.rpc_mismatch:{network}:{chain_id}:{now:%Y-%m-%d}",
        "wallet.rpc_mismatch",
        GRANT_RECIPIENTS,
        {"network": network, "chain_id": chain_id, "expected_chain_id": wallet["chain_id"]},
    ):
        report.notices_enqueued += 1
    raise ChainUnavailable(f"RPC for {network} points at chain {chain_id}")


def _halt(repo: Any, wallet: dict[str, Any], reason: str, report: ReconcileReport) -> None:
    digest = hashlib.sha256(reason.encode()).hexdigest()[:16]
    notice = NoticeDraft(
        f"wallet.scan_halted:{wallet['id']}:{digest}",
        "wallet.scan_halted",
        GRANT_RECIPIENTS,
        {"wallet_id": wallet["id"], "reason": reason},
    )
    if repo.halt_scan(wallet["id"], reason, notice):
        report.notices_enqueued += 1
    raise _Halted()


def _block_time(block: Block) -> datetime:
    return datetime.fromtimestamp(block.timestamp, UTC)


def _initial_cursor(chain: ChainClient, finalized: Block, created_at: datetime) -> Block:
    created = int(created_at.timestamp()) - CLOCK_SKEW_MARGIN_S
    block = finalized
    step = max(1, (finalized.timestamp - created) // ASSUMED_BLOCK_SECONDS)
    while block.timestamp > created and block.number > 0:
        block = chain.block(max(0, block.number - step))
        step *= 2
    return block


def _cursor(repo: Any, chain: ChainClient, wallet: dict[str, Any], report: ReconcileReport) -> tuple[Block, bool]:
    if wallet["scan_cursor_hash"] is None:
        start = _initial_cursor(chain, chain.finalized_block(), wallet["created_at"])
        if not repo.init_scan_cursor(wallet["id"], start.number, start.hash, _block_time(start)):
            raise ScanContended("scan cursor moved concurrently")
        return start, True
    block = chain.block(wallet["scan_cursor_block"])
    if block.hash != wallet["scan_cursor_hash"]:
        _halt(repo, wallet, f"block {block.number} no longer has the recorded hash", report)
    return block, False


def _scan(
    repo: Any,
    chain: ChainClient,
    wallet: dict[str, Any],
    cursor: Block,
    now: datetime,
    report: ReconcileReport,
    run: _Run,
    *,
    initialized: bool,
) -> tuple[Block, Exception | None]:
    network = wallet["network"]
    finalized = run.ceilings[network] if network in run.receipt_networks else chain.finalized_block()
    if (
        cursor.number >= finalized.number
        and not initialized
        and not repo.mark_scan_checked(wallet["id"], cursor.number, cursor.hash, now)
    ):
        raise ScanContended("scan cursor moved concurrently")
    if network in run.receipt_networks:
        return _scan_receipts(repo, chain, wallet, cursor, finalized, now, report, run)
    budget = _WindowBudget(MAX_LOG_WINDOWS_PER_RUN)
    span = MAX_SCAN_BLOCKS
    for _ in range(MAX_SCAN_ROUNDS):
        if cursor.number >= finalized.number:
            break
        try:
            try:
                reach = _events_within_reach(chain, wallet, cursor.number, finalized.number, span, budget)
            except ChainRateLimited as limited:
                run.use_receipts(network, finalized, limited)
                return _scan_receipts(repo, chain, wallet, cursor, finalized, now, report, run)
            if reach is None:
                break
            span, to_number, events = reach
            dated_blocks = {e.block_number for e in events}
            if len(dated_blocks) >= MAX_DATED_BLOCKS:
                to_number = max(dated_blocks)
            to_block = finalized if to_number == finalized.number else chain.block(to_number)
        except ChainUnavailable as exc:
            return cursor, exc
        try:
            cursor = _ingest(repo, wallet, cursor, to_block, events, now, report)
        except ScanContended:
            raise
        except Exception as exc:
            logger.exception("wallet-reconcile: ingesting a scan window of wallet %s failed", wallet["id"])
            return cursor, exc
    if budget.refused and cursor.number < finalized.number and span * MAX_SCAN_ROUNDS < KEEP_PACE_BLOCKS_PER_RUN:
        return cursor, ProviderCapacityInsufficient(f"provider accepts at most {span} block(s) per query")
    return cursor, None


def _scan_receipts(
    repo: Any,
    chain: ChainClient,
    wallet: dict[str, Any],
    cursor: Block,
    finalized: Block,
    now: datetime,
    report: ReconcileReport,
    run: _Run,
) -> tuple[Block, Exception | None]:
    scanned = 0
    while cursor.number < finalized.number:
        if not run.start_block():
            if scanned == 0:
                return cursor, run.limits.get(wallet["network"])
            break
        number = cursor.number + 1
        try:
            block, events = chain.receipt_events(
                wallet["asset"], wallet["address"], number, expected_parent=cursor.hash, remaining=run.remaining
            )
            if number == finalized.number and block.hash.lower() != finalized.hash.lower():
                raise ChainUnavailable(f"block {number} is not the finalized block")
        except ChainBudgetExhausted:
            if scanned == 0:
                return cursor, run.limits.get(wallet["network"])
            break
        except ChainUnavailable as exc:
            return cursor, exc
        try:
            cursor = _ingest(repo, wallet, cursor, block, events, now, report)
        except ScanContended:
            raise
        except Exception as exc:
            logger.exception("wallet-reconcile: ingesting block %s of wallet %s failed", number, wallet["id"])
            return cursor, exc
        scanned += 1
    return cursor, None


@dataclass
class _WindowBudget:
    left: int
    refused: bool = False

    def spend(self) -> bool:
        if self.left <= 0:
            return False
        self.left -= 1
        return True


def _events_within_reach(
    chain: ChainClient, wallet: dict[str, Any], after: int, finalized: int, span: int, budget: _WindowBudget
) -> tuple[int, int, list[ChainEvent]] | None:
    while True:
        to_number = min(finalized, after + span)
        if not budget.spend():
            return None
        try:
            events = chain.events(wallet["asset"], wallet["address"], after + 1, to_number, max_blocks=MAX_DATED_BLOCKS)
        except ChainRangeRefused:
            budget.refused = True
            attempted = to_number - after
            if attempted <= 1:
                raise
            span = attempted // 2
            continue
        return span, to_number, events


def _ingest(
    repo: Any,
    wallet: dict[str, Any],
    cursor: Block,
    to_block: Block,
    events: list[ChainEvent],
    now: datetime,
    report: ReconcileReport,
) -> Block:
    ours = repo.purchase_nonces(wallet["id"], EXPLAINING_STATES)
    explained = {e.tx_hash for e in events if e.kind == "authorization_used" and e.nonce and e.nonce.lower() in ours}
    result = repo.ingest_scan(
        wallet_id=wallet["id"],
        chain_id=wallet["chain_id"],
        events=events,
        expected_block=cursor.number,
        expected_hash=cursor.hash,
        to_block=to_block.number,
        to_hash=to_block.hash,
        plan=partial(_postings, wallet["id"], explained=explained),
        now=now,
        to_time=_block_time(to_block),
    )
    if result is None:
        raise ScanContended("scan cursor moved concurrently")
    report.topups += result.journal_kinds.count("topup")
    report.unexplained += result.journal_kinds.count("outflow_unexplained")
    report.notices_enqueued += result.notices
    return to_block


def _postings(
    wallet_id: str, event: ChainEvent, event_id: str, *, explained: set[str]
) -> tuple[list[JournalEntry], list[NoticeDraft]]:
    amount = event.amount_atomic or 0
    account = f"wallet:{wallet_id}"
    dated: dict[str, Any] = {"occurred_at": event.block_time, "time_basis": "chain"} if event.block_time else {}
    payload = {"wallet_id": wallet_id, "amount_atomic": amount, "tx_hash": event.tx_hash}
    if event.kind == "transfer_in" and amount > 0:
        return (
            [
                JournalEntry("funding", -amount, "topup", chain_event_id=event_id, **dated),
                JournalEntry(account, amount, "topup", chain_event_id=event_id, **dated),
            ],
            [NoticeDraft(f"wallet.topup:{event_id}", "wallet.topup", GRANT_RECIPIENTS, payload)],
        )
    if event.kind == "transfer_out" and amount > 0 and event.tx_hash not in explained:
        return (
            [
                JournalEntry(account, -amount, "outflow_unexplained", chain_event_id=event_id, **dated),
                JournalEntry("unexplained", amount, "outflow_unexplained", chain_event_id=event_id, **dated),
            ],
            [
                NoticeDraft(
                    f"wallet.outflow_unexplained:{event_id}", "wallet.outflow_unexplained", GRANT_RECIPIENTS, payload
                )
            ],
        )
    return [], []


def _settlement(chain: ChainClient, repo: Any, purchase: dict[str, Any], used: list[dict[str, Any]]):
    payee = str((purchase["authorization"] or {}).get("to") or "").lower()
    for auth in used:
        for event in repo.chain_events_in_tx(auth["wallet_id"], auth["chain_id"], auth["tx_hash"]):
            if (
                event["kind"] == "transfer_out"
                and (event["counterparty"] or "").lower() == payee
                and event["amount_atomic"] == purchase["amount_atomic"]
                and chain.receipt_ok(auth["tx_hash"])
            ):
                return event
    return None


def _origin(purchase: dict[str, Any]) -> str | None:
    try:
        return canonical_origin(str(purchase.get("url") or ""))
    except ValueError:
        return None


def _resolve_signed(
    repo: Any, chain: ChainClient, wallet: dict[str, Any], cursor: Block, now: datetime, report: ReconcileReport
) -> None:
    alert_after = timedelta(minutes=int(get_value("wallet", "unresolved_alert_minutes", default=15)))
    for purchase in repo.signed_purchases(wallet["id"]):
        events = repo.chain_events_for_nonce(wallet["id"], wallet["chain_id"], purchase["nonce"] or "")
        used = [e for e in events if e["kind"] == "authorization_used"]
        canceled = [e for e in events if e["kind"] == "authorization_canceled"]
        payload = {"purchase_id": purchase["id"], "amount_atomic": purchase["amount_atomic"]}
        origin = _origin(purchase)
        if origin is not None:
            payload["merchant_origin"] = origin
        if used:
            transfer = _settlement(chain, repo, purchase, used)
            if transfer is not None and repo.mark_settled(
                purchase["id"], transfer["id"], transfer["tx_hash"], transfer["block_number"], now=now
            ):
                report.settled += 1
                continue
        elif canceled:
            if repo.mark_released(purchase["id"], "canceled"):
                report.released += 1
                if repo.enqueue_notice(
                    f"purchase.canceled:{purchase['id']}", "purchase.canceled", GRANT_RECIPIENTS, payload
                ):
                    report.notices_enqueued += 1
            continue
        elif purchase["valid_before"] is not None and cursor.timestamp > purchase["valid_before"].timestamp():
            if repo.mark_released(purchase["id"], "expired_unused"):
                report.released += 1
            continue
        alert_at = (purchase.get("signed_at") or purchase["reserved_at"]) + alert_after
        if purchase["valid_before"] is not None:
            alert_at = max(alert_at, purchase["valid_before"])
        if (
            now > alert_at
            and cursor.timestamp >= alert_at.timestamp()
            and repo.enqueue_notice(
                f"purchase.unresolved:{purchase['id']}", "purchase.unresolved", GRANT_RECIPIENTS, payload
            )
        ):
            report.notices_enqueued += 1


def _low_balance(repo: Any, chain: ChainClient, wallet: dict[str, Any], now: datetime, report: ReconcileReport):
    try:
        threshold = usd_to_atomic(str(get_value("wallet", "low_balance_usd", default="10")))
    except ValueError:
        return
    balance = chain.balance_of(wallet["asset"], wallet["address"])
    if balance >= threshold:
        resolve_recovered(
            repo, "wallet.low_balance", {"wallet_id": wallet["id"]}, "the Agent Wallet balance is above the threshold"
        )
        return
    if repo.enqueue_notice(
        f"wallet.low_balance:{wallet['id']}:{now:%Y-%m-%d}",
        "wallet.low_balance",
        GRANT_RECIPIENTS,
        {"wallet_id": wallet["id"], "balance_atomic": balance, "threshold_atomic": threshold},
    ):
        report.notices_enqueued += 1


def _allowance_notices(repo: Any, now: datetime, report: ReconcileReport) -> None:
    windows = (
        ("daily_atomic", day_bounds(now), f"{now:%Y-%m-%d}"),
        ("monthly_atomic", month_bounds(now), f"{now:%Y-%m}"),
    )
    for allowance in repo.list_allowances():
        user_id = allowance["user_id"]
        for limit_key, (since, until), window in windows:
            limit = int(allowance[limit_key])
            if limit <= 0:
                continue
            usage = repo.usage_for(since=since, until=until, funding_user_id=user_id)
            committed = usage.settled + usage.outstanding
            if committed >= limit:
                kind = "allowance.100"
            elif committed * 5 >= limit * 4:
                kind = "allowance.80"
            else:
                continue
            if repo.enqueue_notice(
                f"{kind}:{user_id}:{window}",
                kind,
                {**GRANT_RECIPIENTS, "user_id": user_id},
                {"user_id": user_id, "window": window, "committed_atomic": committed, "limit_atomic": limit},
            ):
                report.notices_enqueued += 1
