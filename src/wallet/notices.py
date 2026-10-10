from __future__ import annotations

import html
import logging
from datetime import datetime
from typing import Any, Literal

from src.notification_wording import one_line, row_body, short_date
from src.wallet.access_adapters import ADAPTERS
from src.wallet.attention import MUTABLE_NOTICE_KINDS, URGENT_NOTICE_KINDS
from src.wallet.units import atomic_to_usd

logger = logging.getLogger(__name__)

GRANT_RECIPIENTS: dict[str, Any] = {"grant": "wallet"}
WALLET_GRANT_ID = "default"
WALLET_NOTICE_GRANT_IDS = (WALLET_GRANT_ID, "finance-investigate", "finance-read")
DELIVERY_BATCH = 100
ACCESS_NOTICE_KINDS = (
    "access.delivery_unrecoverable",
    "access.provisioning_failed",
    "access.expiring",
    "access.expired",
    "access.low_balance",
    "access.delivery_recovered",
)


def _usd(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    return atomic_to_usd(int(value)) if isinstance(value, int) else "?"


def _paid_to(payload: dict[str, Any]) -> str:
    origin = payload.get("merchant_origin") or payload.get("origin")
    return f" to {origin}" if isinstance(origin, str) and origin else ""


def _access_expiry(payload: dict[str, Any]) -> str:
    value = payload.get("expires_at")
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value).isoformat()
        except ValueError:
            pass
    return "an unknown time"


def _access_subject(payload: dict[str, Any]) -> str:
    key = str(payload.get("adapter") or "unknown")
    adapter = ADAPTERS.get(key)
    merchant = adapter.display_name if adapter else key
    return f"Purchased Access {payload.get('access_id', 'unknown')} from {merchant}"


def _render_access(kind: str, payload: dict[str, Any]) -> tuple[str, str]:
    subject = _access_subject(payload)
    if kind == "access.delivery_unrecoverable":
        return (
            "Purchased Access paid but not delivered",
            (
                f"{subject} was paid ({_usd(payload, 'amount_atomic')} USD) but the Merchant's response was lost"
                " and cannot be requested again. Contact the Merchant with Wallet Purchase"
                f" {payload.get('purchase_id', 'unknown')}"
                f" (transaction {payload.get('tx_hash') or 'unknown'})."
            ),
        )
    if kind == "access.delivery_recovered":
        return (
            "Purchased Access delivered after all",
            (
                f"{subject} is active: the Merchant's response for Wallet Purchase"
                f" {payload.get('purchase_id', 'unknown')} arrived late and was used."
                " The earlier paid-but-not-delivered notice no longer applies."
            ),
        )
    if kind == "access.provisioning_failed":
        return (
            "Purchased Access could not be provisioned",
            (
                f"{subject} was paid ({_usd(payload, 'amount_atomic')} USD) but could not be set up."
                " Finance can re-run provisioning."
            ),
        )
    if kind == "access.expiring":
        return (
            "Purchased Access expires soon",
            f"{subject} expires at {_access_expiry(payload)}. Renew it to keep using it.",
        )
    if kind == "access.expired":
        return "Purchased Access expired", f"{subject} has expired and can no longer be used."
    return (
        "Purchased Access balance is low",
        (f"{subject} has {_usd(payload, 'balance_atomic')} USD left, below {_usd(payload, 'threshold_atomic')} USD."),
    )


def render(kind: str, payload: dict[str, Any]) -> tuple[str, str]:
    if kind in ACCESS_NOTICE_KINDS:
        return _render_access(kind, payload)
    if kind == "purchase.unresolved":
        return (
            "Wallet Purchase unresolved",
            (
                f"A signed Wallet Purchase of {_usd(payload, 'amount_atomic')} USD{_paid_to(payload)}"
                " has no Settlement on chain yet."
            ),
        )
    if kind == "purchase.canceled":
        return (
            "Payment authorization canceled",
            (
                f"The authorization of a {_usd(payload, 'amount_atomic')} USD Wallet Purchase{_paid_to(payload)}"
                " was canceled on chain."
                " Agnes never cancels; review the wallet key."
            ),
        )
    if kind == "wallet.topup":
        return "Agent Wallet topped up", f"{_usd(payload, 'amount_atomic')} USD arrived in the Agent Wallet."
    if kind == "wallet.outflow_unexplained":
        return (
            "Unexplained Agent Wallet outflow",
            f"{_usd(payload, 'amount_atomic')} USD left the Agent Wallet without a matching Wallet Purchase.",
        )
    if kind == "wallet.balance_shortfall":
        return (
            "Balance Shortfall",
            (
                f"{_usd(payload, 'shortfall_atomic')} USDC below the amount Agnes can account for."
                f" Ledger {_usd(payload, 'ledger_atomic')} USDC, signed Wallet Purchases"
                f" {_usd(payload, 'signed_atomic')} USDC, observed chain balance"
                f" {_usd(payload, 'chain_balance_atomic')} USDC at block {payload.get('block_number', '?')}."
                " This is a lower bound, not a proven loss: review the unexplained outflows and the key holders."
            ),
        )
    if kind == "wallet.low_balance":
        return (
            "Agent Wallet balance is low",
            (
                f"The Agent Wallet holds {_usd(payload, 'balance_atomic')} USD,"
                f" below {_usd(payload, 'threshold_atomic')} USD."
            ),
        )
    if kind == "wallet.scan_halted":
        return (
            "Agent Wallet reconciliation halted",
            (
                f"Reconciliation stopped: {payload.get('reason', 'unknown reason')}. Nothing is released and new"
                " Wallet Purchases are refused until it resumes. Check the chain, then run"
                " `agnes admin wallet resume-scan`."
            ),
        )
    if kind == "wallet.rpc_mismatch":
        network = payload.get("network", "unknown")
        return (
            "Agent Wallet RPC points at the wrong chain",
            (
                f"The RPC for {network} points at chain {payload.get('chain_id', '?')},"
                f" not {payload.get('expected_chain_id', '?')}. Wallets on {network} are not reconciled and"
                f" cannot sign until it is fixed with `agnes admin wallet rpc set --network {network}`."
            ),
        )
    if kind in ("allowance.80", "allowance.100"):
        share = "80%" if kind == "allowance.80" else "all"
        return (
            "Spending Allowance used",
            f"{share} of a Spending Allowance is committed for {payload.get('window', 'this window')}.",
        )
    if kind == "merchant.new":
        agent = payload.get("agent_name") or payload.get("agent_id") or "unknown"
        return (
            "New Merchant paid",
            (
                f"Agent {agent} made the first Wallet Purchase from {payload.get('origin', 'an unknown origin')}"
                f" (payee {payload.get('pay_to', 'unknown')}). Block the Merchant if it should not be paid."
            ),
        )
    return "Agent Wallet notice", "An Agent Wallet event needs attention."


_KIND_LABELS = {
    "allowance.80": "Spending Allowance 80% used",
    "allowance.100": "Spending Allowance fully used",
}


def notice_kind_label(kind: str) -> str:
    return _KIND_LABELS.get(kind) or render(kind, {})[0]


def mutable_notice_kinds() -> list[dict[str, str]]:
    return [{"kind": kind, "label": notice_kind_label(kind)} for kind in MUTABLE_NOTICE_KINDS]


def _with_agent_name(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    agent_id = payload.get("agent_id")
    if kind != "merchant.new" or not agent_id or payload.get("agent_name"):
        return payload
    from src.repositories import agents_repo

    try:
        agent = agents_repo().get_by_id(agent_id)
    except Exception:
        logger.warning("wallet notice could not resolve agent %s", agent_id)
        return payload
    return {**payload, "agent_name": agent["name"]} if agent and agent.get("name") else payload


def _merchant_name(payload: dict[str, Any]) -> str:
    key = str(payload.get("adapter") or "")
    adapter = ADAPTERS.get(key)
    return adapter.display_name if adapter else one_line(key) or "Purchased Access"


def _payee_name(payload: dict[str, Any]) -> str:
    origin = payload.get("merchant_origin") or payload.get("origin")
    return one_line(origin) if isinstance(origin, str) and origin else "Wallet Purchase"


def _expiry_day(payload: dict[str, Any]) -> str | None:
    value = payload.get("expires_at")
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return short_date(parsed)


def render_inbox_row(kind: str, payload: dict[str, Any] | None) -> tuple[str, str]:
    payload = _with_agent_name(kind, payload or {})
    wallet = "Agent Wallet"
    if kind in ACCESS_NOTICE_KINDS:
        name = _merchant_name(payload)
        ref = f"#{str(payload['access_id'])[:8]}" if payload.get("access_id") else None
        paid = f"{_usd(payload, 'amount_atomic')} USD"
        rows = {
            "access.delivery_unrecoverable": row_body("Paid, not delivered", paid),
            "access.delivery_recovered": "Delivered after all",
            "access.provisioning_failed": row_body("Paid, setup failed", paid),
            "access.expiring": row_body("Expires soon", _expiry_day(payload)),
            "access.expired": "Expired",
            "access.low_balance": row_body("Balance low", f"{_usd(payload, 'balance_atomic')} USD left"),
        }
        return name, row_body(rows[kind], ref)
    if kind == "purchase.unresolved":
        return _payee_name(payload), row_body("Purchase unresolved", f"{_usd(payload, 'amount_atomic')} USD")
    if kind == "purchase.canceled":
        return _payee_name(payload), row_body("Payment canceled", f"{_usd(payload, 'amount_atomic')} USD")
    if kind == "wallet.topup":
        return wallet, row_body("Topped up", f"{_usd(payload, 'amount_atomic')} USD")
    if kind == "wallet.outflow_unexplained":
        return wallet, row_body("Unexplained outflow", f"{_usd(payload, 'amount_atomic')} USD")
    if kind == "wallet.low_balance":
        return wallet, row_body(
            "Balance low", f"{_usd(payload, 'balance_atomic')} of {_usd(payload, 'threshold_atomic')} USD"
        )
    if kind == "wallet.balance_shortfall":
        return wallet, row_body("Balance shortfall", f"{_usd(payload, 'shortfall_atomic')} USD")
    if kind == "wallet.scan_halted":
        return wallet, "Reconciliation halted"
    if kind == "wallet.rpc_mismatch":
        return wallet, row_body("RPC on the wrong chain", payload.get("network"))
    if kind in ("allowance.80", "allowance.100"):
        event = "80% used" if kind == "allowance.80" else "Fully used"
        return "Spending Allowance", row_body(event, payload.get("window"))
    if kind == "merchant.new":
        agent = payload.get("agent_name") or payload.get("agent_id")
        return _payee_name(payload), row_body("New Merchant paid", agent)
    return wallet, "Needs attention"


def render_notice(kind: str, payload: dict[str, Any] | None) -> tuple[str, str]:
    return render(kind, _with_agent_name(kind, payload or {}))


def _grant_holders() -> dict[str, dict[str, Any]]:
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo
    from src.service_accounts import is_system_identity

    group_ids = {
        g["group_id"]
        for g in resource_grants_repo().list_all(resource_type="wallet")
        if g.get("resource_id") in WALLET_NOTICE_GRANT_IDS
    }
    admin = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    if admin:
        group_ids.add(admin["id"])
    holders: dict[str, dict[str, Any]] = {}
    for group_id in group_ids:
        for member in user_group_members_repo().list_members_for_group(group_id):
            if member.get("active") is False or is_system_identity(member):
                continue
            holders[member["id"]] = {"id": member["id"], "email": member.get("email")}
    return holders


def email_allowed(mode: str, kind: str) -> bool:
    if mode == "all":
        return True
    if mode == "urgent":
        return kind in URGENT_NOTICE_KINDS
    return False


def notice_eligibility(user_id: str) -> Literal["wallet_notices", "addressed_only"]:
    return "wallet_notices" if user_id in _grant_holders() else "addressed_only"


def _recipients(recipients: Any, holders: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    from src.repositories import users_repo

    resolved: dict[str, dict[str, Any]] = {}
    if not isinstance(recipients, dict):
        return resolved
    if recipients.get("grant") == "wallet":
        resolved.update(holders)
    user_id = recipients.get("user_id")
    if user_id:
        user = users_repo().get_by_id(user_id)
        if user and user.get("active", True) is not False:
            resolved[user_id] = {"id": user_id, "email": user.get("email")}
    return resolved


def _send(repo: Any, notice: dict[str, Any], holders: dict[str, dict[str, Any]]) -> bool:
    from app.auth._common import smtp_configured
    from app.notifications import publish_notification
    from src.artifacts.share_notify import send_user_email

    title, message = render_notice(notice["kind"], notice["payload"])
    row_title, row_text = render_inbox_row(notice["kind"], notice["payload"])
    complete = True
    delivered = set(notice.get("delivered_to") or [])
    emailed = set(notice.get("emailed_to") or [])
    email_on = smtp_configured()
    for user in _recipients(notice["recipients"], holders).values():
        if repo.notice_is_resolved(notice["id"]):
            return True
        try:
            muted = notice["kind"] in repo.get_muted_kinds(user["id"])
        except Exception:
            logger.exception("wallet notice %s mute list of user %s could not be read", notice["id"], user["id"])
            complete = False
            continue
        if muted:
            if user["id"] not in delivered:
                try:
                    repo.record_notice_delivery(notice["id"], user["id"])
                except Exception:
                    logger.exception(
                        "wallet notice %s skip for user %s could not be recorded", notice["id"], user["id"]
                    )
                    complete = False
            continue
        if user["id"] not in delivered:
            try:
                publish_notification(
                    user["id"],
                    {
                        "kind": notice["kind"],
                        "title": row_title,
                        "message": row_text,
                        "body": row_text,
                        "url": "/wallet",
                        "event_key": f"wallet_notice:{notice['id']}",
                        "target_type": "wallet_notice",
                        "target_id": notice["id"],
                    },
                )
            except Exception:
                logger.exception("wallet notice %s could not reach user %s", notice["id"], user["id"])
                complete = False
                continue
            try:
                repo.record_notice_delivery(notice["id"], user["id"])
            except Exception:
                logger.exception("wallet notice %s delivery to user %s could not be recorded", notice["id"], user["id"])
                complete = False
                continue
        if not email_on or not user.get("email") or user["id"] in emailed:
            continue
        try:
            mode = repo.get_notice_settings(user["id"])
        except Exception:
            logger.exception("wallet notice %s email preference of user %s could not be read", notice["id"], user["id"])
            complete = False
            continue
        if not email_allowed(mode, notice["kind"]):
            continue
        try:
            sent = send_user_email(user, title, message, f"<p>{html.escape(message)}</p>")
        except Exception:
            logger.exception("wallet notice %s email to user %s failed", notice["id"], user["id"])
            sent = False
        if not sent:
            complete = False
            continue
        try:
            repo.record_notice_email(notice["id"], user["id"])
        except Exception:
            logger.exception("wallet notice %s email to user %s could not be recorded", notice["id"], user["id"])
            complete = False
    return complete


def deliver_pending(repo: Any) -> tuple[int, int]:
    from src.repositories.wallet_pg import NOTICE_MAX_ATTEMPTS

    pending = repo.undelivered_notices(DELIVERY_BATCH)
    if not pending:
        return 0, 0
    holders = _grant_holders()
    delivered = 0
    failed = 0
    for notice in pending:
        if not repo.claim_notice(notice["id"]):
            continue
        try:
            complete = _send(repo, notice, holders)
        except Exception:
            logger.exception("wallet notice %s could not be delivered", notice["id"])
            complete = False
        if complete:
            repo.mark_notice_delivered(notice["id"])
            delivered += 1
            continue
        failed += 1
        if repo.release_notice(notice["id"]) >= NOTICE_MAX_ATTEMPTS:
            logger.error("wallet notice %s abandoned after %d delivery attempts", notice["id"], NOTICE_MAX_ATTEMPTS)
    return delivered, failed
