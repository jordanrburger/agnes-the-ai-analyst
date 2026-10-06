from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from app.instance_config import get_value
from src.repositories import wallet_repo
from src.repositories.wallet_pg import JournalEntry, NoticeDraft
from src.wallet.chain import Block, ChainClient, ChainEvent, ChainUnavailable
from src.wallet.limits import day_bounds, month_bounds
from src.wallet.merchants import canonical_origin
from src.wallet.notice_recovery import resolve_recovered, sweep_recovered
from src.wallet.notices import GRANT_RECIPIENTS, deliver_pending
from src.wallet.refusals import WalletRefused
from src.wallet.units import usd_to_atomic

logger = logging.getLogger(__name__)

MAX_SCAN_BLOCKS = 2000
MAX_SCAN_ROUNDS = 10
MAX_DATED_BLOCKS = 100
ASSUMED_BLOCK_SECONDS = 2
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


class _Halted(Exception):
    pass


def reconcile_once(now: datetime, chain_for: Callable[[str], ChainClient]) -> ReconcileReport:
    repo = wallet_repo()
    report = ReconcileReport()
    lease_s = int(get_value("wallet", "reserved_lease_seconds", default=60))
    report.released += repo.release_stale_reserved(now, lease_s)
    chains: dict[str, ChainClient] = {}
    for wallet in repo.wallets_to_scan():
        try:
            if wallet["network"] not in chains:
                chains[wallet["network"]] = chain_for(wallet["network"])
            _reconcile_wallet(repo, chains[wallet["network"]], wallet, now, report)
        except _Halted:
            report.halted_wallets += 1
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


def _failure_text(exc: Exception) -> str:
    return exc.detail if isinstance(exc, WalletRefused) and exc.detail else str(exc)


def _reconcile_wallet(repo: Any, chain: ChainClient, wallet: dict[str, Any], now: datetime, report: ReconcileReport):
    if wallet["scan_halted_reason"]:
        raise _Halted()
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
    cursor = _scan(repo, chain, wallet, cursor, now, report, initialized=initialized)
    _resolve_signed(repo, chain, wallet, cursor, now, report)
    if wallet["status"] != "retired":
        _low_balance(repo, chain, wallet, now, report)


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
            raise ChainUnavailable("scan cursor moved concurrently")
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
    *,
    initialized: bool,
) -> Block:
    finalized = chain.finalized_block()
    if cursor.number >= finalized.number and not initialized:
        repo.mark_scan_checked(wallet["id"], cursor.number, cursor.hash, now)
    for _ in range(MAX_SCAN_ROUNDS):
        if cursor.number >= finalized.number:
            break
        to_number = min(finalized.number, cursor.number + MAX_SCAN_BLOCKS)
        events = chain.events(
            wallet["asset"], wallet["address"], cursor.number + 1, to_number, max_blocks=MAX_DATED_BLOCKS
        )
        dated_blocks = {e.block_number for e in events}
        if len(dated_blocks) >= MAX_DATED_BLOCKS:
            to_number = max(dated_blocks)
        to_block = finalized if to_number == finalized.number else chain.block(to_number)
        ours = repo.purchase_nonces(wallet["id"], EXPLAINING_STATES)
        explained = {
            e.tx_hash for e in events if e.kind == "authorization_used" and e.nonce and e.nonce.lower() in ours
        }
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
            raise ChainUnavailable("scan cursor moved concurrently")
        report.topups += result.journal_kinds.count("topup")
        report.unexplained += result.journal_kinds.count("outflow_unexplained")
        report.notices_enqueued += result.notices
        cursor = to_block
    return cursor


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
        if now - (purchase.get("signed_at") or purchase["reserved_at"]) > alert_after and repo.enqueue_notice(
            f"purchase.unresolved:{purchase['id']}", "purchase.unresolved", GRANT_RECIPIENTS, payload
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
