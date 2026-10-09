from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.wallet.access_adapters import access_setting
from src.wallet.limits import (
    LimitCheck,
    ReservationSettings,
    Usage,
    day_bounds,
    first_violation,
    month_bounds,
    per_purchase_checks,
)
from src.wallet.merchants import ManifestFacts, canonical_origin
from src.wallet.networks import network_for
from src.wallet.refusals import Refusal, WalletRefused
from src.wallet.storable import storable_json, storable_text

if TYPE_CHECKING:
    from src.wallet.control_audit import ControlAudit

_MANDATE_FIELDS = frozenset(
    {
        "wallet_id",
        "funding_user_id",
        "agent_id",
        "session_id",
        "task",
        "amount_atomic",
        "period",
        "per_purchase_cap_atomic",
        "expires_at",
    }
)
_MANDATE_FILTERS = frozenset({"id", "wallet_id", "funding_user_id", "agent_id", "session_id", "status"})


_PURCHASE_FIELDS = frozenset(
    {
        "method",
        "url",
        "request_headers",
        "request_body",
        "request_sha256",
        "purpose",
        "expected_deliverable",
        "agent_id",
        "session_id",
        "turn_id",
        "wallet_id",
        "kind",
        "access_credential_id",
    }
)
_REQUIRED_PURCHASE_FIELDS = frozenset({"method", "url", "request_sha256"})
_PURCHASE_KINDS = frozenset({"fetch", "access"})
_LOCKED_OPERATION = (
    "SELECT c.status, c.operation_token, c.operation_expires_at, a.status AS access_status"
    " FROM access_credentials c JOIN purchased_access a ON a.id = c.access_id"
    " WHERE c.id = :id FOR UPDATE OF a, c"
)
_USAGE_SCOPES = frozenset({"wallet_id", "mandate_id", "funding_user_id", "merchant_id"})
_MAX_STORED_BODY = 10 * 1024 * 1024
_STALE_RESERVATION = "reservation_lease_expired"
_SIGNED_AUTHORIZATION_SET = '"authorization" = CAST(:authorization AS jsonb)'
_KEEP = "WHEN response_status BETWEEN 200 AND 299"


class UnbalancedJournal(ValueError):
    pass


@dataclass(frozen=True)
class JournalEntry:
    account: str
    amount_atomic: int
    kind: str
    purchase_id: str | None = None
    chain_event_id: str | None = None
    occurred_at: datetime | None = None
    time_basis: str = "recorded"


NOTICE_LEASE_MINUTES = 10
NOTICE_MAX_ATTEMPTS = 5
_NOTICE_CLAIMABLE = (
    "delivered_at IS NULL AND resolved_at IS NULL AND attempts < :max_attempts"
    " AND (claimed_at IS NULL OR claimed_at < CURRENT_TIMESTAMP - make_interval(mins => :lease_minutes))"
)
_NOTICE_CLAIM_PARAMS = {"max_attempts": NOTICE_MAX_ATTEMPTS, "lease_minutes": NOTICE_LEASE_MINUTES}
NOTICE_STATUS_SQL = {
    "open": "(acknowledged_at IS NULL AND resolved_at IS NULL)",
    "acknowledged": "(acknowledged_at IS NOT NULL AND resolved_at IS NULL)",
    "resolved": "(resolved_at IS NOT NULL)",
    "unresolved": "(resolved_at IS NULL)",
}
NOTICE_EMAIL_MODES = ("all", "urgent", "none")


@dataclass(frozen=True)
class NoticeDraft:
    dedupe_key: str
    kind: str
    recipients: list[str] | dict[str, Any]
    payload: dict[str, Any]


@dataclass(frozen=True)
class ScanResult:
    inserted: int
    journal_kinds: tuple[str, ...]
    notices: int


def _new_id() -> str:
    return uuid.uuid4().hex


def _row(row: Any) -> dict[str, Any] | None:
    return dict(row._mapping) if row is not None else None


def _fence_access_operation(conn: Connection, credential_id: str | None, operation_token: str | None) -> Refusal | None:
    now = datetime.now(UTC)
    row = conn.execute(sa.text(_LOCKED_OPERATION), {"id": credential_id}).first() if credential_id else None
    if row is None:
        return Refusal.access_operation_lost
    if row.access_status == "revoked":
        return Refusal.access_revoked
    if (
        not operation_token
        or row.status != "pending"
        or row.operation_token != operation_token
        or row.operation_expires_at <= now
    ):
        return Refusal.access_operation_lost
    lease = now + timedelta(seconds=int(access_setting("access_operation_lease_seconds")))
    conn.execute(
        sa.text(
            "UPDATE access_credentials SET operation_expires_at = GREATEST(operation_expires_at, :lease),"
            " updated_at = CURRENT_TIMESTAMP WHERE id = :id"
        ),
        {"lease": lease, "id": credential_id},
    )
    return None


def _credential_has_purchase(conn: Connection, credential_id: str) -> bool:
    found = conn.execute(
        sa.text("SELECT 1 FROM wallet_purchases WHERE access_credential_id = :c LIMIT 1"), {"c": credential_id}
    ).first()
    return found is not None


def _check_kind(fields: dict[str, Any]) -> None:
    kind = fields.get("kind", "fetch")
    if kind not in _PURCHASE_KINDS:
        raise ValueError("kind must be fetch or access")
    if (kind == "access") != bool(fields.get("access_credential_id")):
        raise ValueError("an access purchase, and only an access purchase, links an access credential")


def _insert_journal(conn: Connection, entries: Sequence[JournalEntry], recorded_at: datetime | None = None) -> str:
    if sum(e.amount_atomic for e in entries) != 0:
        raise UnbalancedJournal("journal entries must sum to zero")
    group = _new_id()
    for entry in entries:
        conn.execute(
            sa.text(
                "INSERT INTO wallet_journal (id, entry_group, account, amount_atomic, purchase_id,"
                " chain_event_id, kind, occurred_at, recorded_at, time_basis) VALUES (:id, :grp, :account,"
                " :amount, :purchase, :event, :kind, COALESCE(:occurred, :recorded, CURRENT_TIMESTAMP),"
                " COALESCE(:recorded, CURRENT_TIMESTAMP), :basis)"
            ),
            {
                "id": _new_id(),
                "grp": group,
                "account": entry.account,
                "amount": entry.amount_atomic,
                "purchase": entry.purchase_id,
                "event": entry.chain_event_id,
                "kind": entry.kind,
                "occurred": entry.occurred_at,
                "recorded": recorded_at,
                "basis": entry.time_basis,
            },
        )
    return group


def _insert_notice(conn: Connection, notice: NoticeDraft) -> bool:
    row = conn.execute(
        sa.text(
            "INSERT INTO wallet_notices (id, dedupe_key, kind, recipients, payload)"
            " VALUES (:id, :key, :kind, CAST(:recipients AS jsonb), CAST(:payload AS jsonb))"
            " ON CONFLICT (dedupe_key) DO NOTHING RETURNING id"
        ),
        {
            "id": _new_id(),
            "key": notice.dedupe_key,
            "kind": notice.kind,
            "recipients": json.dumps(notice.recipients),
            "payload": json.dumps(notice.payload),
        },
    ).first()
    return row is not None


def _upsert_open_notice(conn: Connection, notice: NoticeDraft) -> bool:
    conn.execute(
        sa.text(
            "UPDATE wallet_notices SET dedupe_key = dedupe_key || :suffix || id"
            " WHERE dedupe_key = :key AND resolved_at IS NOT NULL"
        ),
        {"key": notice.dedupe_key, "suffix": _RESOLVED_KEY_SUFFIX},
    )
    row = conn.execute(
        sa.text(
            "INSERT INTO wallet_notices AS n (id, dedupe_key, kind, recipients, payload)"
            " VALUES (:id, :key, :kind, CAST(:recipients AS jsonb), CAST(:payload AS jsonb))"
            " ON CONFLICT (dedupe_key) DO UPDATE SET"
            " payload = n.payload || (EXCLUDED.payload - 'first_observed_at'), updated_at = CURRENT_TIMESTAMP"
            " WHERE n.resolved_at IS NULL"
            " AND COALESCE(CAST(n.payload->>'block_number' AS bigint), -1)"
            " <= COALESCE(CAST(EXCLUDED.payload->>'block_number' AS bigint), -1)"
            " RETURNING (xmax = 0) AS inserted"
        ),
        {
            "id": _new_id(),
            "key": notice.dedupe_key,
            "kind": notice.kind,
            "recipients": json.dumps(notice.recipients),
            "payload": json.dumps(notice.payload),
        },
    ).first()
    return row is not None and bool(row.inserted)


AUTOMATIC_RESOLUTION_ACTOR = "system"
AUTOMATIC_RESOLUTION_ACTION = "wallet.notice.auto_resolve"
_RESOLVED_KEY_SUFFIX = "#resolved:"
_NOTICE_PAYLOAD_KEYS = frozenset(
    {"purchase_id", "wallet_id", "network", "chain_id", "credential_id", "access_id", "address"}
)


def _auto_resolve_rows(conn: Connection, where: str, params: dict[str, Any], reason: str) -> int:
    from src.wallet.control_audit import ControlAudit

    rows = conn.execute(
        sa.text(
            f"SELECT n.* FROM wallet_notices n WHERE n.resolved_at IS NULL AND {where}"
            " ORDER BY n.created_at, n.id FOR UPDATE OF n"
        ),
        params,
    ).all()
    audit = ControlAudit(AUTOMATIC_RESOLUTION_ACTOR, AUTOMATIC_RESOLUTION_ACTION, "notice", reason)
    resolved = 0
    for row in rows:
        before = dict(row._mapping)
        after = _row(
            conn.execute(
                sa.text(
                    "UPDATE wallet_notices SET resolved_by = NULL, resolved_at = CURRENT_TIMESTAMP,"
                    " resolution_note = :note, dedupe_key = dedupe_key || :suffix || id,"
                    " updated_at = CURRENT_TIMESTAMP WHERE id = :id AND resolved_at IS NULL RETURNING *"
                ),
                {"id": before["id"], "note": f"Resolved automatically: {reason}", "suffix": _RESOLVED_KEY_SUFFIX},
            ).first()
        )
        if after is None:
            continue
        audit.write(conn, before, after)
        resolved += 1
    return resolved


def _usage(
    conn: Connection, scope: dict[str, Any], since: datetime | None = None, until: datetime | None = None
) -> Usage:
    unknown = set(scope) - _USAGE_SCOPES
    if unknown or not scope:
        raise ValueError(f"invalid usage scope: {sorted(scope)}")
    clauses = [f"{k} = :{k}" for k in scope]
    params: dict[str, Any] = dict(scope)
    window = ["state = 'settled'"]
    if since is not None:
        window.append("reserved_at >= :since")
        params["since"] = since
    if until is not None:
        window.append("reserved_at < :until")
        params["until"] = until
    row = conn.execute(
        sa.text(
            f"SELECT COALESCE(SUM(amount_atomic) FILTER (WHERE {' AND '.join(window)}), 0) AS settled,"
            " COALESCE(SUM(amount_atomic) FILTER (WHERE state IN ('reserved', 'signed')), 0) AS outstanding"
            f" FROM wallet_purchases WHERE {' AND '.join(clauses)}"
        ),
        params,
    ).one()
    return Usage(settled=int(row.settled), outstanding=int(row.outstanding))


_SAME_ADDRESS_WALLETS = (
    "SELECT s.id FROM wallets s JOIN wallets o"
    " ON s.chain_id = o.chain_id AND lower(s.address) = lower(o.address) WHERE o.id = CAST(:w AS varchar)"
)


def _lock(conn: Connection, table: str, column: str, value: Any, mode: str = "FOR UPDATE") -> dict[str, Any] | None:
    return _row(conn.execute(sa.text(f"SELECT * FROM {table} WHERE {column} = :v {mode}"), {"v": value}).first())


def _seen_by_sibling(conn: Connection, siblings: dict[str, Any], wallet_id: str, chain_id: int, event: Any) -> bool:
    others = [w for w in siblings if w != wallet_id]
    if not others:
        return False
    return (
        conn.execute(
            sa.text(
                "SELECT 1 FROM wallet_chain_events WHERE wallet_id IN :others AND chain_id = :c"
                " AND tx_hash = :t AND log_index = :l LIMIT 1"
            ).bindparams(sa.bindparam("others", expanding=True)),
            {"others": others, "c": chain_id, "t": event.tx_hash, "l": event.log_index},
        ).first()
        is not None
    )


def _run_fence(conn: Connection, session_id: str | None) -> Refusal | None:
    if not session_id:
        return None
    parent = conn.execute(
        sa.text(
            "SELECT c.delegated_from, EXISTS (SELECT 1 FROM chat_sessions p WHERE p.id = c.delegated_from) AS alive"
            " FROM chat_sessions c WHERE c.id = :s"
        ),
        {"s": session_id},
    ).first()
    if parent is not None and parent.delegated_from is not None and not parent.alive:
        return Refusal.run_cancelled
    root = parent.delegated_from if parent is not None else None
    rows = conn.execute(
        sa.text(
            "SELECT id, cancel_requested_at FROM agent_runs WHERE session_id IN (:s, :root)"
            " AND trigger_kind <> 'chat' ORDER BY id FOR SHARE"
        ),
        {"s": session_id, "root": root or session_id},
    ).all()
    if any(row.cancel_requested_at is not None for row in rows):
        return Refusal.run_cancelled
    return None


def _lock_chain(
    conn: Connection,
    wallet_id: str,
    funding_user_id: str,
    mandate_id: str,
    merchant_id: str | None,
    mode: str = "FOR UPDATE",
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None]:
    wallet = _lock(conn, "wallets", "id", wallet_id, mode)
    allowance = _lock(conn, "wallet_allowances", "user_id", funding_user_id, mode)
    mandate = _lock(conn, "spending_mandates", "id", mandate_id, mode)
    if merchant_id is None:
        return wallet, allowance, mandate, None
    rows = conn.execute(
        sa.text(
            f"SELECT * FROM merchants WHERE origin = (SELECT origin FROM merchants WHERE id = :v) ORDER BY id {mode}"
        ),
        {"v": merchant_id},
    ).all()
    merchant = next((dict(r._mapping) for r in rows if r.id == merchant_id), None)
    if merchant is not None and any(r.status == "blocked" for r in rows):
        merchant["status"] = "blocked"
    return wallet, allowance, mandate, merchant


def _authority_refusal(
    wallet: dict[str, Any] | None,
    allowance: dict[str, Any] | None,
    mandate: dict[str, Any] | None,
    merchant: dict[str, Any] | None,
    merchant_id: str | None,
    wallet_id: str,
    funding_user_id: str,
    now: datetime,
) -> Refusal | None:
    if wallet is None or wallet["status"] != "active":
        return Refusal.wallet_frozen
    if wallet["scan_halted_reason"]:
        return Refusal.wallet_halted
    if allowance is None:
        return Refusal.allowance_missing
    if allowance["frozen"]:
        return Refusal.user_frozen
    if (
        mandate is None
        or mandate["status"] != "active"
        or mandate["expires_at"] <= now
        or mandate["funding_user_id"] != funding_user_id
        or mandate["wallet_id"] != wallet_id
    ):
        return Refusal.no_active_mandate
    if merchant_id is None or merchant is None or merchant["status"] == "blocked":
        return Refusal.merchant_blocked
    return None


def _retire(conn: Connection, wallet_ids: list[str]) -> list[dict[str, Any]]:
    if not wallet_ids:
        return []
    rows = conn.execute(
        sa.text(
            "UPDATE wallets SET retired_frozen = (status = 'frozen'), status = 'retired',"
            " updated_at = CURRENT_TIMESTAMP WHERE id = ANY(:ids) RETURNING *"
        ),
        {"ids": wallet_ids},
    ).all()
    conn.execute(
        sa.text(
            "UPDATE spending_mandates SET status = 'expired', updated_at = CURRENT_TIMESTAMP"
            " WHERE wallet_id = ANY(:ids) AND status = 'active'"
        ),
        {"ids": wallet_ids},
    )
    return [dict(r._mapping) for r in rows]


class StandingMandateExists(Exception):
    pass


class AllowanceMissing(Exception):
    pass


class FreezeReasonRequired(Exception):
    pass


class AllowanceChanged(Exception):
    pass


class AllowanceFrozen(Exception):
    pass


class WalletNotActive(Exception):
    pass


class PurchasesInFlight(Exception):
    pass


class MandateRevisionConflict(Exception):
    def __init__(self, current_revision: int):
        super().__init__(f"mandate is at revision {current_revision}")
        self.current_revision = current_revision


class MandateNotEditable(Exception):
    def __init__(self, status: str):
        super().__init__(f"mandate is {status}")
        self.status = status


class MandatePurchaseInFlight(Exception):
    pass


class AmountBelowUsage(Exception):
    def __init__(self, floor_atomic: int):
        super().__init__(f"amount is below the {floor_atomic} already used or outstanding")
        self.floor_atomic = floor_atomic


_MANDATE_EDITABLE_FIELDS = frozenset({"task", "amount_atomic", "per_purchase_cap_atomic", "expires_at"})


def _mandate_audit_state(
    row: dict[str, Any], task_changed: bool, spenders: Sequence[tuple[str, str]] = ()
) -> dict[str, Any]:
    return {
        **row,
        "task_length": len(row["task"]),
        "task_changed": task_changed,
        "spenders": [f"{kind}:{ident}" for kind, ident in sorted(spenders)],
    }


class MandateNoChange(Exception):
    pass


def _spender_pairs(conn: Connection, mandate_id: str) -> list[tuple[str, str]]:
    rows = conn.execute(
        sa.text(
            "SELECT principal_type, principal_id FROM spending_mandate_spenders WHERE mandate_id = :m"
            " ORDER BY principal_type, principal_id"
        ),
        {"m": mandate_id},
    ).all()
    return [(r.principal_type, r.principal_id) for r in rows]


def _spender_diff(
    current: Sequence[tuple[str, str]], wanted: Sequence[tuple[str, str]]
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    return sorted(set(wanted) - set(current)), sorted(set(current) - set(wanted))


def _apply_spender_diff(
    conn: Connection,
    mandate_id: str,
    added: Sequence[tuple[str, str]],
    removed: Sequence[tuple[str, str]],
    added_by: str,
) -> None:
    for kind, ident in removed:
        conn.execute(
            sa.text(
                "DELETE FROM spending_mandate_spenders"
                " WHERE mandate_id = :m AND principal_type = :t AND principal_id = :i"
            ),
            {"m": mandate_id, "t": kind, "i": ident},
        )
    for kind, ident in added:
        conn.execute(
            sa.text(
                "INSERT INTO spending_mandate_spenders (mandate_id, principal_type, principal_id, added_by)"
                " VALUES (:m, :t, :i, :by)"
            ),
            {"m": mandate_id, "t": kind, "i": ident, "by": added_by},
        )


def _shared_spend_refusal(conn: Connection, mandate: dict[str, Any], spender_id: str, payer_id: str) -> Refusal | None:
    if mandate["session_id"] is not None:
        return Refusal.no_active_mandate
    listed = _spender_pairs(conn, mandate["id"])
    if ("user", spender_id) not in listed:
        groups = [ident for kind, ident in listed if kind == "group"]
        if not groups:
            return Refusal.no_active_mandate
        member = conn.execute(
            sa.text(
                "SELECT 1 FROM user_group_members WHERE user_id = :u AND group_id = ANY(:groups) LIMIT 1 FOR SHARE"
            ),
            {"u": spender_id, "groups": groups},
        ).first()
        if member is None:
            return Refusal.no_active_mandate
    active = conn.execute(
        sa.text("SELECT id FROM users WHERE id IN :ids AND active ORDER BY id FOR SHARE").bindparams(
            sa.bindparam("ids", expanding=True)
        ),
        {"ids": [spender_id, payer_id]},
    ).all()
    if {row.id for row in active} != {spender_id, payer_id}:
        return Refusal.no_active_mandate
    agent = conn.execute(
        sa.text("SELECT owner_user_id, deleted_at FROM agents WHERE id = :a FOR SHARE"), {"a": mandate["agent_id"]}
    ).first()
    if agent is None or agent.deleted_at is not None or agent.owner_user_id != payer_id:
        return Refusal.no_active_mandate
    return None


_OPEN_PURCHASES_SQL = (
    "SELECT 1 FROM wallet_purchases WHERE wallet_id = ANY(:ids) AND state IN ('reserved', 'signed') LIMIT 1"
)


def merchant_totals_in(conn: Connection, now: datetime) -> dict[str, dict[str, int]]:
    day_start, day_end = day_bounds(now)
    month_start, month_end = month_bounds(now)
    rows = conn.execute(
        sa.text(
            "SELECT merchant_id,"
            " COALESCE(SUM(amount_atomic) FILTER (WHERE state = 'settled'"
            " AND reserved_at >= :ds AND reserved_at < :de), 0) AS settled_today,"
            " COALESCE(SUM(amount_atomic) FILTER (WHERE state = 'settled'"
            " AND reserved_at >= :ms AND reserved_at < :me), 0) AS settled_month,"
            " COALESCE(SUM(amount_atomic) FILTER (WHERE state IN ('reserved', 'signed')), 0) AS outstanding"
            " FROM wallet_purchases WHERE merchant_id IS NOT NULL GROUP BY merchant_id"
        ),
        {"ds": day_start, "de": day_end, "ms": month_start, "me": month_end},
    ).all()
    return {
        r.merchant_id: {
            "settled_today": int(r.settled_today),
            "settled_month": int(r.settled_month),
            "outstanding": int(r.outstanding),
        }
        for r in rows
    }


class WalletPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def get_wallet(self, wallet_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text("SELECT * FROM wallets WHERE id = :id"), {"id": wallet_id}).first()
        return _row(row)

    def get_active_wallet(self) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT * FROM wallets WHERE status IN ('active', 'frozen') ORDER BY created_at DESC LIMIT 1")
            ).first()
        return _row(row)

    def any_wallet_exists(self) -> bool:
        with self._engine.connect() as conn:
            return conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM wallets)")).scalar() is True

    def wallets_to_scan(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM wallets w WHERE w.status <> 'retired' OR EXISTS ("
                    "SELECT 1 FROM wallet_purchases p WHERE p.wallet_id = w.id AND p.state = 'signed')"
                    " ORDER BY w.created_at"
                )
            ).all()
        return [dict(r._mapping) for r in rows]

    def create_wallet(
        self, address: str, network: str, asset: str, before_commit: Callable[[Connection], None] | None = None
    ) -> dict[str, Any]:
        chain_id = network_for(network).chain_id
        wallet_id = _new_id()
        with self._engine.begin() as conn:
            live = conn.execute(sa.text("SELECT * FROM wallets WHERE status IN ('active', 'frozen') FOR UPDATE")).all()
            moving = [r.id for r in live if r.network != network]
            if moving and conn.execute(sa.text(_OPEN_PURCHASES_SQL), {"ids": moving}).first() is not None:
                raise PurchasesInFlight()
            if live:
                frozen = any(r.status == "frozen" for r in live)
            else:
                frozen = bool(
                    conn.execute(
                        sa.text("SELECT retired_frozen FROM wallets ORDER BY created_at DESC LIMIT 1")
                    ).scalar()
                )
            _retire(conn, [r.id for r in live])
            cursor = conn.execute(
                sa.text(
                    "SELECT scan_cursor_block, scan_cursor_hash FROM wallets"
                    " WHERE lower(address) = lower(:address) AND network = :network"
                    " ORDER BY scan_cursor_block DESC LIMIT 1"
                ),
                {"address": address, "network": network},
            ).first()
            row = conn.execute(
                sa.text(
                    "INSERT INTO wallets (id, address, network, chain_id, asset, status,"
                    " scan_cursor_block, scan_cursor_hash)"
                    " VALUES (:id, :address, :network, :chain_id, :asset, :status, :block, :hash) RETURNING *"
                ),
                {
                    "id": wallet_id,
                    "address": address,
                    "network": network,
                    "chain_id": chain_id,
                    "asset": asset,
                    "status": "frozen" if frozen else "active",
                    "block": cursor.scan_cursor_block if cursor is not None else 0,
                    "hash": cursor.scan_cursor_hash if cursor is not None else None,
                },
            ).first()
            if before_commit is not None:
                before_commit(conn)
        return dict(row._mapping)

    def retire_live_wallet(self) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            live = conn.execute(sa.text("SELECT id FROM wallets WHERE status IN ('active', 'frozen') FOR UPDATE")).all()
            if not live:
                return None
            retired = _retire(conn, [r.id for r in live])
        return retired[0]

    def set_wallet_status(self, wallet_id: str, status: str) -> None:
        if status not in ("active", "frozen"):
            raise ValueError("set_wallet_status only sets active or frozen; retire through retire_live_wallet")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE wallets SET status = :status, updated_at = CURRENT_TIMESTAMP WHERE id = :id"),
                {"status": status, "id": wallet_id},
            )

    def upsert_allowance(
        self,
        user_id: str,
        daily_atomic: int,
        monthly_atomic: int,
        frozen: bool,
        set_by: str,
        *,
        frozen_reason: str | None = None,
        require_freeze_reason: bool = False,
        expected_updated_at: datetime | None = None,
        audit: ControlAudit | None = None,
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext('wallet_allowance:' || CAST(:u AS text)))"),
                {"u": user_id},
            )
            before = _lock(conn, "wallet_allowances", "user_id", user_id)
            if expected_updated_at is not None and (before is None or before["updated_at"] != expected_updated_at):
                raise AllowanceChanged(user_id)
            already_frozen = before is not None and bool(before["frozen"])
            if require_freeze_reason and frozen and frozen_reason is None and not already_frozen:
                raise FreezeReasonRequired(user_id)
            row = conn.execute(
                sa.text(
                    "INSERT INTO wallet_allowances (id, user_id, daily_atomic, monthly_atomic, frozen, set_by,"
                    " frozen_by, frozen_at, frozen_reason) VALUES (:id, :user_id, :daily, :monthly, :frozen, :set_by,"
                    " CASE WHEN :frozen THEN CAST(:set_by AS varchar) END,"
                    " CASE WHEN :frozen THEN CURRENT_TIMESTAMP END, CASE WHEN :frozen THEN CAST(:reason AS text) END)"
                    " ON CONFLICT (user_id) DO UPDATE SET daily_atomic = EXCLUDED.daily_atomic,"
                    " monthly_atomic = EXCLUDED.monthly_atomic, frozen = EXCLUDED.frozen,"
                    " set_by = EXCLUDED.set_by, updated_at = CURRENT_TIMESTAMP,"
                    " frozen_by = CASE WHEN NOT EXCLUDED.frozen THEN NULL WHEN wallet_allowances.frozen"
                    " THEN wallet_allowances.frozen_by ELSE EXCLUDED.frozen_by END,"
                    " frozen_at = CASE WHEN NOT EXCLUDED.frozen THEN NULL WHEN wallet_allowances.frozen"
                    " THEN wallet_allowances.frozen_at ELSE EXCLUDED.frozen_at END,"
                    " frozen_reason = CASE WHEN NOT EXCLUDED.frozen THEN NULL WHEN wallet_allowances.frozen"
                    " THEN wallet_allowances.frozen_reason ELSE EXCLUDED.frozen_reason END RETURNING *"
                ),
                {
                    "id": _new_id(),
                    "user_id": user_id,
                    "daily": daily_atomic,
                    "monthly": monthly_atomic,
                    "frozen": frozen,
                    "set_by": set_by,
                    "reason": frozen_reason,
                },
            ).one()
            after = dict(row._mapping)
            if audit is not None:
                audit.write(conn, before, after)
        return before, after

    def set_allowance_frozen(
        self,
        user_id: str,
        frozen: bool,
        by: str,
        *,
        reason: str | None = None,
        audit: ControlAudit | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext('wallet_allowance:' || CAST(:u AS text)))"),
                {"u": user_id},
            )
            before = _lock(conn, "wallet_allowances", "user_id", user_id)
            if before is None:
                return None
            if frozen and reason is None and not before["frozen"]:
                raise FreezeReasonRequired(user_id)
            row = conn.execute(
                sa.text(
                    "UPDATE wallet_allowances SET frozen = :frozen, updated_at = CURRENT_TIMESTAMP,"
                    " frozen_by = CASE WHEN NOT :frozen THEN NULL WHEN frozen THEN frozen_by"
                    " ELSE CAST(:by AS varchar) END,"
                    " frozen_at = CASE WHEN NOT :frozen THEN NULL WHEN frozen THEN frozen_at"
                    " ELSE CURRENT_TIMESTAMP END,"
                    " frozen_reason = CASE WHEN NOT :frozen THEN NULL WHEN frozen THEN frozen_reason"
                    " ELSE CAST(:reason AS text) END"
                    " WHERE user_id = :u RETURNING *"
                ),
                {"frozen": frozen, "by": by, "reason": reason, "u": user_id},
            ).one()
            after = dict(row._mapping)
            if audit is not None:
                audit.write(conn, before, after)
        return before, after

    def get_allowance(self, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text("SELECT * FROM wallet_allowances WHERE user_id = :u"), {"u": user_id}).first()
        return _row(row)

    def create_mandate(self, **fields: Any) -> dict[str, Any]:
        unknown = set(fields) - _MANDATE_FIELDS
        if unknown:
            raise ValueError(f"unknown mandate fields: {sorted(unknown)}")
        values = {
            "session_id": None,
            "period": "none",
            "per_purchase_cap_atomic": None,
            **fields,
            "id": _new_id(),
        }
        columns = ", ".join(values)
        params = ", ".join(f":{k}" for k in values)
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(f"INSERT INTO spending_mandates ({columns}) VALUES ({params}) RETURNING *"), values
            ).first()
        return dict(row._mapping)

    def create_mandate_exclusive(
        self,
        now: datetime,
        *,
        mandate_id: str | None = None,
        spenders: Sequence[tuple[str, str]] = (),
        **fields: Any,
    ) -> dict[str, Any]:
        unknown = set(fields) - _MANDATE_FIELDS
        if unknown:
            raise ValueError(f"unknown mandate fields: {sorted(unknown)}")
        values = {
            "session_id": None,
            "period": "none",
            "per_purchase_cap_atomic": None,
            **fields,
            "id": mandate_id or _new_id(),
        }
        columns = ", ".join(values)
        params = ", ".join(f":{k}" for k in values)
        with self._engine.begin() as conn:
            wallet = _lock(conn, "wallets", "id", values["wallet_id"])
            if wallet is None or wallet["status"] != "active":
                raise WalletNotActive(values["wallet_id"])
            allowance = _lock(conn, "wallet_allowances", "user_id", values["funding_user_id"])
            if allowance is None:
                raise AllowanceMissing(values["funding_user_id"])
            if allowance["frozen"]:
                raise AllowanceFrozen(values["funding_user_id"])
            if values["session_id"] is None:
                scope = {
                    "agent": values["agent_id"],
                    "user": values["funding_user_id"],
                    "now": now,
                    "wallet": values["wallet_id"],
                }
                conn.execute(
                    sa.text(
                        "UPDATE spending_mandates SET status = 'expired', updated_at = CURRENT_TIMESTAMP"
                        " WHERE agent_id = :agent AND funding_user_id = :user AND session_id IS NULL"
                        " AND status = 'active' AND (expires_at <= :now OR wallet_id <> :wallet)"
                    ),
                    scope,
                )
                live = conn.execute(
                    sa.text(
                        "SELECT 1 FROM spending_mandates WHERE agent_id = :agent AND funding_user_id = :user"
                        " AND wallet_id = :wallet AND session_id IS NULL AND status = 'active' FOR UPDATE"
                    ),
                    scope,
                ).first()
                if live is not None:
                    raise StandingMandateExists(values["agent_id"])
            row = conn.execute(
                sa.text(f"INSERT INTO spending_mandates ({columns}) VALUES ({params}) RETURNING *"), values
            ).first()
            if spenders:
                _apply_spender_diff(conn, values["id"], sorted(set(spenders)), [], values["funding_user_id"])
        return dict(row._mapping)

    def list_allowances(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT a.*, u.email, u.name, u.id IS NOT NULL AS user_exists,"
                    " s.email AS set_by_email, s.name AS set_by_name,"
                    " s.id IS NOT NULL AS set_by_exists, f.email AS frozen_by_email, f.name AS frozen_by_name,"
                    " f.id IS NOT NULL AS frozen_by_exists FROM wallet_allowances a"
                    " LEFT JOIN users u ON u.id = a.user_id LEFT JOIN users s ON s.id = a.set_by"
                    " LEFT JOIN users f ON f.id = a.frozen_by ORDER BY u.email, a.user_id"
                )
            ).all()
        return [dict(r._mapping) for r in rows]

    def get_mandate(self, mandate_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text("SELECT * FROM spending_mandates WHERE id = :i"), {"i": mandate_id}).first()
        return _row(row)

    def find_active_mandate(
        self, agent_id: str, session_id: str | None, funding_user_id: str, now: datetime
    ) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT * FROM spending_mandates WHERE agent_id = :agent AND funding_user_id = :user"
                    " AND status = 'active' AND expires_at > :now"
                    " AND (session_id IS NULL OR session_id = :session)"
                    " AND wallet_id IN (SELECT id FROM wallets WHERE status IN ('active', 'frozen'))"
                    " ORDER BY (session_id IS NULL), created_at DESC LIMIT 1"
                ),
                {"agent": agent_id, "user": funding_user_id, "now": now, "session": session_id},
            ).first()
        return _row(row)

    def person_label(self, user_id: str) -> str | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text("SELECT name, email FROM users WHERE id = :u"), {"u": user_id}).first()
        return (row.name or row.email) if row is not None else None

    def agent_owner_id(self, agent_id: str) -> str | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT owner_user_id FROM agents WHERE id = :a AND deleted_at IS NULL"), {"a": agent_id}
            ).first()
        return row.owner_user_id if row is not None else None

    def owner_shared_mandate_for(
        self, agent_id: str, owner_user_id: str, caller_user_id: str, now: datetime
    ) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT m.* FROM spending_mandates m WHERE m.agent_id = :agent AND m.funding_user_id = :owner"
                    " AND m.session_id IS NULL AND m.status = 'active' AND m.expires_at > :now"
                    " AND m.wallet_id IN (SELECT id FROM wallets WHERE status IN ('active', 'frozen'))"
                    " AND EXISTS (SELECT 1 FROM spending_mandate_spenders s WHERE s.mandate_id = m.id AND"
                    " ((s.principal_type = 'user' AND s.principal_id = :caller) OR (s.principal_type = 'group'"
                    " AND s.principal_id IN (SELECT group_id FROM user_group_members WHERE user_id = :caller))))"
                    " ORDER BY m.created_at DESC LIMIT 1"
                ),
                {"agent": agent_id, "owner": owner_user_id, "caller": caller_user_id, "now": now},
            ).first()
        return _row(row)

    def latest_lapsed_mandate(
        self, agent_id: str, session_id: str | None, funding_user_id: str, now: datetime
    ) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT * FROM spending_mandates WHERE agent_id = :agent AND funding_user_id = :user"
                    " AND (session_id IS NULL OR session_id = :session)"
                    " AND (status IN ('revoked', 'expired') OR (status = 'active' AND expires_at <= :now))"
                    " ORDER BY created_at DESC LIMIT 1"
                ),
                {"agent": agent_id, "user": funding_user_id, "now": now, "session": session_id},
            ).first()
        return _row(row)

    def spenders_for(self, mandate_ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
        ids = list(mandate_ids)
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT mandate_id, principal_type, principal_id, added_by, added_at"
                    " FROM spending_mandate_spenders WHERE mandate_id IN :ids"
                    " ORDER BY mandate_id, principal_type, principal_id"
                ).bindparams(sa.bindparam("ids", expanding=True)),
                {"ids": ids},
            ).all()
        grouped: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            grouped.setdefault(r.mandate_id, []).append(dict(r._mapping))
        return grouped

    def spenders_of(self, mandate_id: str) -> list[dict[str, Any]]:
        return self.spenders_for([mandate_id]).get(mandate_id, [])

    def list_mandates(self, **filters: Any) -> list[dict[str, Any]]:
        unknown = set(filters) - _MANDATE_FILTERS
        if unknown:
            raise ValueError(f"unknown mandate filters: {sorted(unknown)}")
        where = " AND ".join(f"{k} = :{k}" for k in filters) or "TRUE"
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT * FROM spending_mandates WHERE {where} ORDER BY created_at DESC"), filters
            ).all()
        return [dict(r._mapping) for r in rows]

    def update_mandate(
        self,
        mandate_id: str,
        *,
        funding_user_id: str,
        expected_revision: int,
        values: dict[str, Any],
        now: datetime,
        widening: bool,
        audit: ControlAudit | None = None,
        spenders: Sequence[tuple[str, str]] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        unknown = set(values) - _MANDATE_EDITABLE_FIELDS
        if unknown or (not values and spenders is None):
            raise ValueError(f"invalid mandate edit fields: {sorted(unknown)}")
        with self._engine.begin() as conn:
            head = conn.execute(
                sa.text("SELECT wallet_id, funding_user_id FROM spending_mandates WHERE id = :i"), {"i": mandate_id}
            ).first()
            if head is None or head.funding_user_id != funding_user_id:
                return None
            wallet, allowance, before, _ = _lock_chain(conn, head.wallet_id, head.funding_user_id, mandate_id, None)
            if before is None or before["funding_user_id"] != funding_user_id:
                return None
            if before["revision"] != expected_revision:
                raise MandateRevisionConflict(before["revision"])
            if before["status"] != "active" or before["expires_at"] <= now:
                raise MandateNotEditable("expired" if before["status"] == "active" else before["status"])
            spenders_before = _spender_pairs(conn, mandate_id)
            added: list[tuple[str, str]] = []
            removed: list[tuple[str, str]] = []
            if spenders is not None:
                added, removed = _spender_diff(spenders_before, spenders)
            if not values and not added and not removed:
                raise MandateNoChange()
            pure_removal = not values and not added
            if widening or added:
                if wallet is None or wallet["status"] != "active":
                    raise WalletNotActive(head.wallet_id)
                if allowance is None:
                    raise AllowanceMissing(funding_user_id)
                if allowance["frozen"]:
                    raise AllowanceFrozen(funding_user_id)
            in_flight = conn.execute(
                sa.text("SELECT 1 FROM wallet_purchases WHERE mandate_id = :m AND state = 'reserved' LIMIT 1"),
                {"m": mandate_id},
            ).first()
            if in_flight is not None and not pure_removal:
                raise MandatePurchaseInFlight(mandate_id)
            if "amount_atomic" in values and values["amount_atomic"] != before["amount_atomic"]:
                scope = {"mandate_id": mandate_id}
                if before["period"] == "monthly":
                    start, end = month_bounds(now)
                    windowed = _usage(conn, scope, start, end)
                else:
                    windowed = _usage(conn, scope)
                floor = windowed.settled + _usage(conn, scope).outstanding
                if values["amount_atomic"] < floor:
                    raise AmountBelowUsage(floor)
            sets = [f"{k} = :{k}" for k in values]
            sets.append("revision = revision + 1")
            sets.append("updated_at = CURRENT_TIMESTAMP")
            row = conn.execute(
                sa.text(f"UPDATE spending_mandates SET {', '.join(sets)} WHERE id = :id RETURNING *"),
                {**values, "id": mandate_id},
            ).one()
            after = dict(row._mapping)
            _apply_spender_diff(conn, mandate_id, added, removed, funding_user_id)
            if audit is not None:
                task_changed = after["task"] != before["task"]
                spenders_after = _spender_pairs(conn, mandate_id)
                audit.write(
                    conn,
                    _mandate_audit_state(before, False, spenders_before),
                    _mandate_audit_state(after, task_changed, spenders_after),
                )
        return before, after

    def revoke_mandate(
        self, mandate_id: str, by: str, reason: str | None = None, *, audit: ControlAudit | None = None
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        with self._engine.begin() as conn:
            before = _lock(conn, "spending_mandates", "id", mandate_id)
            if before is None or before["status"] != "active":
                return None
            row = conn.execute(
                sa.text(
                    "UPDATE spending_mandates SET status = 'revoked', revoked_by = :by, revoked_at = CURRENT_TIMESTAMP,"
                    " revoke_reason = :reason, updated_at = CURRENT_TIMESTAMP WHERE id = :id RETURNING *"
                ),
                {"by": by, "reason": reason, "id": mandate_id},
            ).one()
            after = dict(row._mapping)
            if audit is not None:
                audit.write(conn, before, after)
        return before, after

    def origin_blocked(self, origin: str) -> bool:
        origin = canonical_origin(origin)
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT 1 FROM merchants WHERE origin = :o AND status = 'blocked' LIMIT 1"), {"o": origin}
            ).first()
        return row is not None

    def upsert_merchant(self, origin: str, pay_to: str, network: str, agent_id: str) -> tuple[dict[str, Any], bool]:
        origin = canonical_origin(origin)
        with self._engine.begin() as conn:
            inserted = conn.execute(
                sa.text(
                    "INSERT INTO merchants (id, origin, pay_to, network, first_seen_agent_id)"
                    " VALUES (:id, :origin, :pay_to, :network, :agent)"
                    " ON CONFLICT (origin, pay_to, network) DO NOTHING RETURNING *"
                ),
                {"id": _new_id(), "origin": origin, "pay_to": pay_to, "network": network, "agent": agent_id},
            ).first()
            if inserted is not None:
                return dict(inserted._mapping), True
            existing = conn.execute(
                sa.text("SELECT * FROM merchants WHERE origin = :o AND pay_to = :p AND network = :n"),
                {"o": origin, "p": pay_to, "n": network},
            ).first()
        return dict(existing._mapping), False

    def set_merchant_status(
        self,
        merchant_id: str,
        status: str,
        reason: str | None,
        daily_atomic: int | None,
        monthly_atomic: int | None,
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE merchants SET status = :status, status_reason = :reason, daily_atomic = :daily,"
                    " monthly_atomic = :monthly, updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {
                    "status": status,
                    "reason": reason,
                    "daily": daily_atomic,
                    "monthly": monthly_atomic,
                    "id": merchant_id,
                },
            )

    def get_merchant(self, merchant_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text("SELECT * FROM merchants WHERE id = :id"), {"id": merchant_id}).first()
        return dict(row._mapping) if row is not None else None

    def list_merchants(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT * FROM merchants ORDER BY created_at DESC, id")).all()
        return [dict(r._mapping) for r in rows]

    def update_merchant(
        self,
        merchant_id: str,
        status: str,
        reason: str | None,
        daily_atomic: int | None,
        monthly_atomic: int | None,
        *,
        by: str | None = None,
        audit: ControlAudit | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT id FROM wallets WHERE status IN ('active', 'frozen') FOR UPDATE"))
            before = _lock(conn, "merchants", "id", merchant_id)
            if before is None:
                return None
            row = conn.execute(
                sa.text(
                    "UPDATE merchants SET status = CAST(:status AS varchar), status_reason = :reason,"
                    " daily_atomic = :daily, monthly_atomic = :monthly, updated_at = CURRENT_TIMESTAMP,"
                    " status_changed_by = CASE WHEN status = CAST(:status AS varchar)"
                    " THEN status_changed_by ELSE :by END,"
                    " status_changed_at = CASE WHEN status = CAST(:status AS varchar)"
                    " THEN status_changed_at ELSE CURRENT_TIMESTAMP END"
                    " WHERE id = :id RETURNING *"
                ),
                {
                    "status": status,
                    "reason": reason,
                    "daily": daily_atomic,
                    "monthly": monthly_atomic,
                    "by": by,
                    "id": merchant_id,
                },
            ).one()
            after = dict(row._mapping)
            if audit is not None:
                audit.write(conn, before, after)
        return before, after

    def transition_live_wallet(
        self,
        from_status: str,
        to_status: str,
        *,
        by: str | None = None,
        reason: str | None = None,
        audit: ControlAudit | None = None,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, bool]:
        with self._engine.begin() as conn:
            live = conn.execute(
                sa.text("SELECT * FROM wallets WHERE status IN ('active', 'frozen') FOR UPDATE")
            ).first()
            if live is None:
                return None, None, False
            before = dict(live._mapping)
            if live.status != from_status:
                return before, None, False
            row = conn.execute(
                sa.text(
                    "UPDATE wallets SET status = :to, status_changed_by = :by, status_changed_at = CURRENT_TIMESTAMP,"
                    " status_reason = :reason, updated_at = CURRENT_TIMESTAMP"
                    " WHERE id = :id AND status = :from RETURNING *"
                ),
                {"to": to_status, "from": from_status, "by": by, "reason": reason, "id": live.id},
            ).one()
            after = dict(row._mapping)
            if audit is not None:
                audit.write(conn, before, after)
        return before, after, True

    def wallet_totals(self, wallet_id: str, now: datetime) -> dict[str, int]:
        day_start, day_end = day_bounds(now)
        month_start, month_end = month_bounds(now)
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT"
                    " COALESCE(SUM(amount_atomic) FILTER (WHERE state = 'settled'"
                    " AND reserved_at >= :ds AND reserved_at < :de), 0) AS settled_today,"
                    " COALESCE(SUM(amount_atomic) FILTER (WHERE state = 'settled'"
                    " AND reserved_at >= :ms AND reserved_at < :me), 0) AS settled_month,"
                    " COALESCE(SUM(amount_atomic) FILTER (WHERE state IN ('reserved', 'signed')), 0) AS outstanding,"
                    " COUNT(*) FILTER (WHERE state = 'signed') AS signed_count"
                    " FROM wallet_purchases WHERE wallet_id = :w"
                ),
                {"w": wallet_id, "ds": day_start, "de": day_end, "ms": month_start, "me": month_end},
            ).one()
        return {k: int(v) for k, v in row._mapping.items()}

    def merchant_totals(self, now: datetime) -> dict[str, dict[str, int]]:
        with self._engine.connect() as conn:
            return merchant_totals_in(conn, now)

    def list_purchases(
        self,
        *,
        user_id: str | None = None,
        agent_id: str | None = None,
        merchant_id: str | None = None,
        mandate_id: str | None = None,
        state: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: dict[str, Any] = {"limit": limit}
        for column, name, value in (
            ("p.funding_user_id", "user_id", user_id),
            ("p.agent_id", "agent_id", agent_id),
            ("p.merchant_id", "merchant_id", merchant_id),
            ("p.mandate_id", "mandate_id", mandate_id),
            ("p.state", "state", state),
        ):
            if value is not None:
                clauses.append(f"{column} = :{name}")
                params[name] = value
        if since is not None:
            clauses.append("p.reserved_at >= :since")
            params["since"] = since
        if until is not None:
            clauses.append("p.reserved_at < :until")
            params["until"] = until
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT p.id, p.reserved_at, p.funding_user_id, p.agent_id, p.session_id, p.turn_id,"
                    " p.mandate_id, p.merchant_id, m.origin AS merchant_origin, p.url, p.purpose,"
                    " p.amount_atomic, p.state, p.refusal, p.tx_hash, p.response_status, w.network,"
                    " p.kind, p.response_size, p.response_sha256"
                    " FROM wallet_purchases p LEFT JOIN merchants m ON m.id = p.merchant_id"
                    " JOIN wallets w ON w.id = p.wallet_id"
                    f"{where} ORDER BY p.reserved_at DESC, p.id LIMIT :limit"
                ),
                params,
            ).all()
        return [dict(r._mapping) for r in rows]

    def purchases_for_turn(self, session_id: str, turn_id: str, *, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT p.id, p.state, p.amount_atomic, w.network, m.origin AS merchant_origin,"
                    " p.reserved_at, p.resolved_at, p.refusal"
                    " FROM wallet_purchases p LEFT JOIN merchants m ON m.id = p.merchant_id"
                    " JOIN wallets w ON w.id = p.wallet_id"
                    " WHERE p.session_id = :s AND p.turn_id = :t ORDER BY p.reserved_at, p.id LIMIT :limit"
                ),
                {"s": session_id, "t": turn_id, "limit": limit},
            ).all()
        return [dict(r._mapping) for r in rows]

    def turn_exposure(self, session_id: str, turn_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT state, funding_user_id, count(*) AS n, COALESCE(sum(amount_atomic), 0) AS amount_atomic"
                    " FROM wallet_purchases WHERE session_id = :s AND turn_id = :t"
                    " GROUP BY state, funding_user_id ORDER BY state, funding_user_id"
                ),
                {"s": session_id, "t": turn_id},
            ).all()
        return [
            {
                "state": r.state,
                "funding_user_id": r.funding_user_id,
                "count": int(r.n),
                "amount_atomic": int(r.amount_atomic),
            }
            for r in rows
        ]

    def count_unattributed_purchases(self, session_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT count(*) FROM wallet_purchases WHERE session_id = :s AND turn_id IS NULL"),
                    {"s": session_id},
                ).scalar_one()
            )

    def record_manifest(
        self,
        merchant_id: str,
        manifest: dict[str, Any] | None,
        facts: ManifestFacts | None,
        fetched_at: datetime,
    ) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE merchants SET manifest = CAST(:manifest AS jsonb), manifest_fetched_at = :fetched,"
                    " display_name = :display, operator_claim = :operator, published_max_atomic = :max_call,"
                    " updated_at = CURRENT_TIMESTAMP WHERE id = :id RETURNING *"
                ),
                {
                    "manifest": json.dumps(manifest) if manifest is not None else None,
                    "fetched": fetched_at,
                    "display": facts.display_name if facts else None,
                    "operator": facts.operator if facts else None,
                    "max_call": facts.max_per_call_atomic if facts else None,
                    "id": merchant_id,
                },
            ).first()
        return _row(row)

    def append_journal(self, entries: Sequence[JournalEntry]) -> str:
        with self._engine.begin() as conn:
            return _insert_journal(conn, entries)

    def enqueue_notice(
        self, dedupe_key: str, kind: str, recipients: list[str] | dict[str, Any], payload: dict[str, Any]
    ) -> bool:
        with self._engine.begin() as conn:
            return _insert_notice(conn, NoticeDraft(dedupe_key, kind, recipients, payload))

    def upsert_open_notice(self, notice: NoticeDraft) -> bool:
        with self._engine.begin() as conn:
            return _upsert_open_notice(conn, notice)

    def open_notice_payload(self, dedupe_key: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT payload FROM wallet_notices WHERE dedupe_key = :key AND resolved_at IS NULL"),
                {"key": dedupe_key},
            ).first()
        return dict(row.payload) if row is not None and row.payload is not None else None

    def usage_for(self, *, since: datetime | None = None, until: datetime | None = None, **scope: Any) -> Usage:
        with self._engine.connect() as conn:
            return _usage(conn, scope, since, until)

    def reserve_purchase(
        self,
        *,
        wallet_id: str,
        mandate_id: str,
        merchant_id: str,
        funding_user_id: str,
        idempotency_key: str,
        amount: int,
        fields: dict[str, Any],
        now: datetime,
        settings: ReservationSettings,
        expected_mandate_revision: int | None,
        access_operation_token: str | None = None,
        spent_by_user_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        spender = spent_by_user_id or funding_user_id
        unknown = set(fields) - _PURCHASE_FIELDS
        if unknown:
            raise ValueError(f"unknown purchase fields: {sorted(unknown)}")
        missing = _REQUIRED_PURCHASE_FIELDS - set(fields)
        if missing:
            raise ValueError(f"missing purchase fields: {sorted(missing)}")
        if fields.get("wallet_id", wallet_id) != wallet_id:
            raise ValueError("fields.wallet_id does not match wallet_id")
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            raise ValueError("amount must be a positive integer")
        if not merchant_id:
            raise ValueError("merchant_id is required")
        _check_kind(fields)
        with self._engine.begin() as conn:
            existing = self._existing_for_key(conn, spender, idempotency_key, fields["request_sha256"])
            if existing is not None:
                return existing, False
            wallet, allowance, mandate, merchant = _lock_chain(
                conn, wallet_id, funding_user_id, mandate_id, merchant_id
            )
            existing = self._existing_for_key(conn, spender, idempotency_key, fields["request_sha256"])
            if existing is not None:
                return existing, False
            if fields.get("kind") == "access":
                lost = _fence_access_operation(conn, fields["access_credential_id"], access_operation_token)
                if lost is None and _credential_has_purchase(conn, fields["access_credential_id"]):
                    lost = Refusal.access_operation_lost
                if lost is not None:
                    raise WalletRefused(lost)
            refusal = _authority_refusal(
                wallet, allowance, mandate, merchant, merchant_id, wallet_id, funding_user_id, now
            )
            if refusal is None and spender != funding_user_id:
                assert mandate is not None
                refusal = _shared_spend_refusal(conn, mandate, spender, funding_user_id)
            if refusal is None:
                refusal = _run_fence(conn, fields.get("session_id"))
            if refusal is not None:
                raise WalletRefused(refusal)
            assert allowance is not None and mandate is not None
            if expected_mandate_revision is not None and mandate["revision"] != expected_mandate_revision:
                raise WalletRefused(Refusal.mandate_changed)
            agent_id = fields.get("agent_id", mandate["agent_id"])
            if agent_id != mandate["agent_id"]:
                raise WalletRefused(Refusal.no_active_mandate)
            in_flight = conn.execute(
                sa.text("SELECT 1 FROM wallet_purchases WHERE mandate_id = :m AND state = 'reserved' LIMIT 1"),
                {"m": mandate_id},
            ).first()
            if in_flight is not None:
                raise WalletRefused(Refusal.purchase_in_flight)
            duplicate = conn.execute(
                sa.text(
                    "SELECT 1 FROM wallet_purchases WHERE mandate_id = :m AND spent_by_user_id = :spender"
                    " AND request_sha256 = :sha AND (state = 'signed' OR (state IN ('reserved', 'settled') AND reserved_at >= :since))"
                    " LIMIT 1"
                ),
                {
                    "m": mandate_id,
                    "spender": spender,
                    "sha": fields["request_sha256"],
                    "since": now - timedelta(seconds=settings.duplicate_window_s),
                },
            ).first()
            if duplicate is not None:
                raise WalletRefused(Refusal.duplicate_intent)
            checks = self._limit_checks(conn, allowance, mandate, merchant, funding_user_id, now, settings)
            violation = first_violation(amount, checks)
            if violation is not None:
                raise WalletRefused(violation)
            return self._insert_reserved(
                conn,
                {
                    **fields,
                    "wallet_id": wallet_id,
                    "mandate_id": mandate_id,
                    "merchant_id": merchant_id,
                    "funding_user_id": funding_user_id,
                    "spent_by_user_id": spender,
                    "agent_id": agent_id,
                    "idempotency_key": idempotency_key,
                    "amount_atomic": amount,
                    "reserved_at": now,
                },
            )

    def get_purchase(self, purchase_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text("SELECT * FROM wallet_purchases WHERE id = :i"), {"i": purchase_id}).first()
        return _row(row)

    def get_purchase_by_key(self, spent_by_user_id: str, idempotency_key: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT * FROM wallet_purchases WHERE spent_by_user_id = :u AND idempotency_key = :k"),
                {"u": spent_by_user_id, "k": idempotency_key},
            ).first()
        return _row(row)

    def claim_settled_resend(self, purchase_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE wallet_purchases SET updated_at = clock_timestamp() WHERE id = :id AND kind = 'access'"
                    " AND state = 'settled' AND resolved_at IS NOT NULL AND updated_at <= resolved_at"
                    " AND (response_status IS NULL OR response_status NOT BETWEEN 200 AND 299)"
                ),
                {"id": purchase_id},
            )
        return result.rowcount == 1

    def purchase_for_credential(self, credential_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT * FROM wallet_purchases WHERE access_credential_id = :c"), {"c": credential_id}
            ).first()
        return _row(row)

    def purchases_for_credentials(self, credential_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        ids = sorted(set(credential_ids))
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT * FROM wallet_purchases WHERE access_credential_id = ANY(:ids)"), {"ids": ids}
            ).all()
        found = [_row(row) for row in rows]
        return {row["access_credential_id"]: row for row in found if row is not None}

    def recent_purchases(
        self, mandate_id: str, limit: int = 10, *, spent_by_user_id: str | None = None
    ) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM wallet_purchases WHERE mandate_id = :m"
                    " AND (CAST(:spender AS varchar) IS NULL OR spent_by_user_id = :spender)"
                    " ORDER BY reserved_at DESC, created_at DESC LIMIT :n"
                ),
                {"m": mandate_id, "n": limit, "spender": spent_by_user_id},
            ).all()
        return [dict(r._mapping) for r in rows]

    def _existing_for_key(
        self, conn: Connection, spent_by_user_id: str, idempotency_key: str, request_sha256: str
    ) -> dict[str, Any] | None:
        row = _row(
            conn.execute(
                sa.text("SELECT * FROM wallet_purchases WHERE spent_by_user_id = :u AND idempotency_key = :k"),
                {"u": spent_by_user_id, "k": idempotency_key},
            ).first()
        )
        if row is None:
            return None
        if row["request_sha256"] != request_sha256:
            raise WalletRefused(Refusal.idempotency_conflict)
        return row

    def _limit_checks(
        self,
        conn: Connection,
        allowance: dict[str, Any],
        mandate: dict[str, Any],
        merchant: dict[str, Any] | None,
        funding_user_id: str,
        now: datetime,
        settings: ReservationSettings,
    ) -> list[LimitCheck]:
        day_start, day_end = day_bounds(now)
        month_start, month_end = month_bounds(now)
        mandate_scope = {"mandate_id": mandate["id"]}
        if mandate["period"] == "monthly":
            mandate_usage = _usage(conn, mandate_scope, month_start, month_end)
        else:
            mandate_usage = _usage(conn, mandate_scope)
        user_scope = {"funding_user_id": funding_user_id}
        checks = [
            LimitCheck(Refusal.mandate_exhausted, mandate["amount_atomic"], mandate_usage),
            LimitCheck(
                Refusal.allowance_daily_exhausted,
                allowance["daily_atomic"],
                _usage(conn, user_scope, day_start, day_end),
            ),
            LimitCheck(
                Refusal.allowance_monthly_exhausted,
                allowance["monthly_atomic"],
                _usage(conn, user_scope, month_start, month_end),
            ),
        ]
        if merchant is not None and merchant["status"] == "promoted":
            merchant_scope = {"merchant_id": merchant["id"]}
            if merchant["daily_atomic"] is not None:
                checks.append(
                    LimitCheck(
                        Refusal.merchant_budget_exhausted,
                        merchant["daily_atomic"],
                        _usage(conn, merchant_scope, day_start, day_end),
                    )
                )
            if merchant["monthly_atomic"] is not None:
                checks.append(
                    LimitCheck(
                        Refusal.merchant_budget_exhausted,
                        merchant["monthly_atomic"],
                        _usage(conn, merchant_scope, month_start, month_end),
                    )
                )
        checks.extend(per_purchase_checks(mandate, merchant, settings.max_purchase_atomic))
        return checks

    def _insert_reserved(self, conn: Connection, values: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        params = {**values, "id": _new_id()}
        headers = params.get("request_headers")
        params["request_headers"] = json.dumps(headers) if headers is not None else None
        columns = list(params)
        placeholders = ["CAST(:request_headers AS jsonb)" if c == "request_headers" else f":{c}" for c in columns]
        row = conn.execute(
            sa.text(
                f"INSERT INTO wallet_purchases ({', '.join(columns)}, state) VALUES ({', '.join(placeholders)},"
                " 'reserved') ON CONFLICT (spent_by_user_id, idempotency_key) DO NOTHING RETURNING *"
            ),
            params,
        ).first()
        if row is None:
            existing = self._existing_for_key(
                conn, values["spent_by_user_id"], values["idempotency_key"], values["request_sha256"]
            )
            assert existing is not None
            return existing, False
        if values.get("access_credential_id") is not None:
            conn.execute(
                sa.text("UPDATE access_credentials SET mandate_id = :m, payer_user_id = :p WHERE id = :c"),
                {"m": values["mandate_id"], "p": values["funding_user_id"], "c": values["access_credential_id"]},
            )
        return dict(row._mapping), True

    def mark_signed(
        self,
        purchase_id: str,
        signer_address: str,
        authorization: dict[str, Any],
        nonce: str,
        valid_before: datetime,
        *,
        now: datetime | None = None,
        access_operation_token: str | None = None,
    ) -> bool:
        now = now or datetime.now(UTC)
        with self._engine.begin() as conn:
            purchase = _row(
                conn.execute(sa.text("SELECT * FROM wallet_purchases WHERE id = :i"), {"i": purchase_id}).first()
            )
            if purchase is None or purchase["state"] != "reserved":
                return False
            wallet, allowance, mandate, merchant = _lock_chain(
                conn,
                purchase["wallet_id"],
                purchase["funding_user_id"],
                purchase["mandate_id"],
                purchase["merchant_id"],
            )
            refusal = _authority_refusal(
                wallet,
                allowance,
                mandate,
                merchant,
                purchase["merchant_id"],
                purchase["wallet_id"],
                purchase["funding_user_id"],
                now,
            )
            if refusal is None and purchase["spent_by_user_id"] != purchase["funding_user_id"]:
                assert mandate is not None
                refusal = _shared_spend_refusal(
                    conn, mandate, purchase["spent_by_user_id"], purchase["funding_user_id"]
                )
            if refusal is None and wallet is not None and wallet["address"].lower() != signer_address.lower():
                refusal = Refusal.wallet_frozen
            if refusal is None and purchase["kind"] == "access":
                refusal = _fence_access_operation(conn, purchase["access_credential_id"], access_operation_token)
            if refusal is None:
                refusal = _run_fence(conn, purchase.get("session_id"))
            if refusal is not None:
                self._transition(conn, purchase_id, ("reserved",), "released", refusal=refusal.value)
                return False
            return self._transition(
                conn,
                purchase_id,
                ("reserved",),
                "signed",
                authorization=json.dumps(authorization),
                nonce=nonce,
                valid_before=valid_before,
                signed_at=now,
            )

    def send_authority_refusal(self, purchase_id: str, now: datetime) -> Refusal | None:
        with self._engine.begin() as conn:
            purchase = _row(
                conn.execute(sa.text("SELECT * FROM wallet_purchases WHERE id = :i"), {"i": purchase_id}).first()
            )
            if purchase is None:
                return Refusal.purchase_released
            wallet, allowance, mandate, merchant = _lock_chain(
                conn,
                purchase["wallet_id"],
                purchase["funding_user_id"],
                purchase["mandate_id"],
                purchase["merchant_id"],
                "FOR SHARE",
            )
            refusal = _authority_refusal(
                wallet,
                allowance,
                mandate,
                merchant,
                purchase["merchant_id"],
                purchase["wallet_id"],
                purchase["funding_user_id"],
                now,
            )
            if refusal is None and purchase["spent_by_user_id"] != purchase["funding_user_id"]:
                assert mandate is not None
                refusal = _shared_spend_refusal(
                    conn, mandate, purchase["spent_by_user_id"], purchase["funding_user_id"]
                )
            if refusal is None:
                refusal = _run_fence(conn, purchase.get("session_id"))
            return refusal

    def _transition(
        self, conn: Connection, purchase_id: str, from_states: tuple[str, ...], to_state: str, **values: Any
    ) -> bool:
        sets = [_SIGNED_AUTHORIZATION_SET if k == "authorization" else f"{k} = :{k}" for k in values]
        sets.append("state = :to_state")
        sets.append("updated_at = CURRENT_TIMESTAMP")
        if to_state in ("settled", "released", "refused"):
            sets.append("resolved_at = CURRENT_TIMESTAMP")
        result = conn.execute(
            sa.text(
                f"UPDATE wallet_purchases SET {', '.join(sets)} WHERE id = :id AND state IN :from_states"
            ).bindparams(sa.bindparam("from_states", expanding=True)),
            {**values, "to_state": to_state, "id": purchase_id, "from_states": list(from_states)},
        )
        return result.rowcount == 1

    def record_send(
        self,
        purchase_id: str,
        response_status: int | None,
        response_headers: dict[str, Any] | None,
        response_body: bytes | None,
        response_sha256: str | None,
        truncated: bool,
        claim: dict[str, Any] | None,
        response_size: int | None = None,
        *,
        now: datetime | None = None,
    ) -> None:
        body = response_body if response_body is not None and len(response_body) <= _MAX_STORED_BODY else None
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    f"UPDATE wallet_purchases SET response_status = CASE {_KEEP} THEN response_status ELSE :status END,"
                    f" response_headers = CASE {_KEEP} THEN response_headers ELSE CAST(:headers AS jsonb) END,"
                    f" response_body = CASE {_KEEP} THEN response_body ELSE :body END,"
                    f" response_sha256 = CASE {_KEEP} THEN response_sha256 ELSE :sha END,"
                    f" response_truncated = CASE {_KEEP} THEN response_truncated ELSE :truncated END,"
                    f" response_size = CASE {_KEEP} THEN response_size ELSE :size END,"
                    " merchant_claim = COALESCE(merchant_claim, CAST(:claim AS jsonb)),"
                    " first_sent_at = COALESCE(first_sent_at, :sent_at), last_sent_at = :sent_at,"
                    " send_attempts = send_attempts + 1, updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {
                    "status": response_status,
                    "headers": json.dumps(response_headers) if response_headers is not None else None,
                    "body": body,
                    "sha": response_sha256,
                    "truncated": truncated,
                    "size": response_size,
                    "claim": json.dumps(claim) if claim is not None else None,
                    "sent_at": now or datetime.now(UTC),
                    "id": purchase_id,
                },
            )

    def mark_settled(
        self,
        purchase_id: str,
        chain_event_id: str,
        tx_hash: str,
        block_number: int,
        *,
        now: datetime | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            purchase = _row(
                conn.execute(sa.text("SELECT * FROM wallet_purchases WHERE id = :i"), {"i": purchase_id}).first()
            )
            if purchase is None or purchase["state"] != "signed":
                return False
            if not purchase["merchant_id"]:
                raise ValueError("purchase has no merchant")
            _lock(conn, "wallets", "id", purchase["wallet_id"])
            if not self._transition(
                conn, purchase_id, ("signed",), "settled", tx_hash=tx_hash, block_number=block_number
            ):
                return False
            amount = purchase["amount_atomic"]
            block_time = conn.execute(
                sa.text("SELECT block_time FROM wallet_chain_events WHERE id = :i"), {"i": chain_event_id}
            ).scalar()
            dated: dict[str, Any] = {"occurred_at": block_time, "time_basis": "chain"} if block_time else {}
            _insert_journal(
                conn,
                [
                    JournalEntry(
                        f"wallet:{purchase['wallet_id']}", -amount, "purchase", purchase_id, chain_event_id, **dated
                    ),
                    JournalEntry(
                        f"merchant:{purchase['merchant_id']}", amount, "purchase", purchase_id, chain_event_id, **dated
                    ),
                ],
                recorded_at=now,
            )
        return True

    def mark_released(self, purchase_id: str, reason: str) -> bool:
        with self._engine.begin() as conn:
            return self._transition(conn, purchase_id, ("reserved", "signed"), "released", refusal=reason)

    def release_if_reserved(self, purchase_id: str, reason: str) -> bool:
        with self._engine.begin() as conn:
            return self._transition(conn, purchase_id, ("reserved",), "released", refusal=reason)

    def mark_refused(self, purchase_id: str, refusal: Refusal | str) -> bool:
        with self._engine.begin() as conn:
            return self._transition(conn, purchase_id, ("reserved",), "refused", refusal=str(refusal))

    def release_stale_reserved(self, now: datetime, lease_s: int) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE wallet_purchases SET state = 'released', refusal = :reason,"
                    " resolved_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP"
                    " WHERE state = 'reserved' AND reserved_at < :cutoff"
                ),
                {"reason": _STALE_RESERVATION, "cutoff": now - timedelta(seconds=lease_s)},
            )
        return result.rowcount

    def signed_purchases(self, wallet_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM wallet_purchases WHERE wallet_id = :w AND state = 'signed' ORDER BY reserved_at"
                ),
                {"w": wallet_id},
            ).all()
        return [dict(r._mapping) for r in rows]

    def purchase_nonces(self, wallet_id: str, states: tuple[str, ...]) -> set[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT nonce FROM wallet_purchases WHERE wallet_id IN ({_SAME_ADDRESS_WALLETS})"
                    " AND nonce IS NOT NULL AND state IN :states"
                ).bindparams(sa.bindparam("states", expanding=True)),
                {"w": wallet_id, "states": list(states)},
            ).all()
        return {r[0].lower() for r in rows}

    def init_scan_cursor(
        self, wallet_id: str, block_number: int, block_hash: str, block_time: datetime | None = None
    ) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE wallets SET scan_cursor_block = :b, scan_cursor_hash = :h, scan_cursor_time = :t,"
                    " updated_at = CURRENT_TIMESTAMP WHERE id = :id AND scan_cursor_hash IS NULL"
                ),
                {"b": block_number, "h": block_hash, "t": block_time, "id": wallet_id},
            )
        return result.rowcount == 1

    def halt_scan(self, wallet_id: str, reason: str, notice: NoticeDraft) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE wallets SET scan_halted_reason = :r, updated_at = CURRENT_TIMESTAMP"
                    " WHERE id = :id AND scan_halted_reason IS NULL"
                ),
                {"r": reason, "id": wallet_id},
            )
            if result.rowcount != 1:
                return False
            _insert_notice(conn, notice)
        return True

    def resume_scan(
        self, wallet_id: str, *, audit: ControlAudit | None = None
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        with self._engine.begin() as conn:
            before = _lock(conn, "wallets", "id", wallet_id)
            if before is None or not before["scan_halted_reason"]:
                return None
            row = conn.execute(
                sa.text(
                    "UPDATE wallets SET scan_halted_reason = NULL, updated_at = CURRENT_TIMESTAMP"
                    " WHERE id = :id RETURNING *"
                ),
                {"id": wallet_id},
            ).one()
            after = dict(row._mapping)
            if audit is not None:
                audit.write(conn, before, after)
            _auto_resolve_rows(
                conn,
                "n.kind = 'wallet.scan_halted' AND n.payload->>'wallet_id' = :wallet",
                {"wallet": wallet_id},
                "reconciliation resumed",
            )
        return before, after

    def mark_scan_checked(self, wallet_id: str, block_number: int, block_hash: str, now: datetime) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE wallets SET scan_checked_at = :now"
                    " WHERE id = :id AND scan_halted_reason IS NULL"
                    " AND scan_cursor_block = :b AND scan_cursor_hash = :h"
                ),
                {"now": now, "id": wallet_id, "b": block_number, "h": block_hash},
            )
        return result.rowcount == 1

    def record_scan_failure(
        self,
        wallet_id: str,
        code: str,
        now: datetime,
        block_number: int | None,
        block_hash: str | None,
        detail: str | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE wallets SET scan_failure = :code, scan_failure_detail = :detail,"
                    " scan_failed_at = COALESCE(scan_failed_at, :now)"
                    " WHERE id = :id AND scan_cursor_block IS NOT DISTINCT FROM :b"
                    " AND scan_cursor_hash IS NOT DISTINCT FROM CAST(:h AS varchar)"
                    " AND (scan_checked_at IS NULL OR scan_checked_at <= :now)"
                ),
                {"code": code, "detail": detail, "now": now, "id": wallet_id, "b": block_number, "h": block_hash},
            )
        return result.rowcount == 1

    def clear_scan_failure(self, wallet_id: str, now: datetime) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE wallets SET scan_failure = NULL, scan_failure_detail = NULL, scan_failed_at = NULL"
                    " WHERE id = :id AND scan_failure IS NOT NULL"
                    " AND (scan_checked_at IS NULL OR scan_checked_at <= :now)"
                ),
                {"id": wallet_id, "now": now},
            )
        return result.rowcount == 1

    def ingest_scan(
        self,
        *,
        wallet_id: str,
        chain_id: int,
        events: Sequence[Any],
        expected_block: int,
        expected_hash: str,
        to_block: int,
        to_hash: str,
        plan: Callable[[Any, str], tuple[list[JournalEntry], list[NoticeDraft]]],
        now: datetime | None = None,
        to_time: datetime | None = None,
    ) -> ScanResult | None:
        with self._engine.begin() as conn:
            siblings = {
                r.id: dict(r._mapping)
                for r in conn.execute(
                    sa.text(f"SELECT * FROM wallets WHERE id IN ({_SAME_ADDRESS_WALLETS}) ORDER BY id FOR UPDATE"),
                    {"w": wallet_id},
                ).all()
            }
            wallet = siblings.get(wallet_id)
            if (
                wallet is None
                or wallet["scan_halted_reason"]
                or wallet["scan_cursor_block"] != expected_block
                or wallet["scan_cursor_hash"] != expected_hash
            ):
                return None
            inserted = 0
            kinds: list[str] = []
            notices = 0
            for event in events:
                row = conn.execute(
                    sa.text(
                        "INSERT INTO wallet_chain_events (id, wallet_id, chain_id, tx_hash, log_index, block_number, block_hash,"
                        " block_time, kind, counterparty, amount_atomic, nonce, purchase_id) VALUES (:id,"
                        " CAST(:wallet AS varchar), :chain, :tx, :log, :block, :bhash, :btime, :kind, :cp, :amount,"
                        " CAST(:nonce AS varchar),"
                        " (SELECT p.id FROM wallet_purchases p WHERE p.wallet_id IN :siblings AND lower(p.nonce) = CAST(:nonce AS varchar)))"
                        " ON CONFLICT (wallet_id, chain_id, tx_hash, log_index) DO NOTHING RETURNING id"
                    ).bindparams(sa.bindparam("siblings", expanding=True)),
                    {
                        "siblings": list(siblings),
                        "id": _new_id(),
                        "chain": chain_id,
                        "tx": event.tx_hash,
                        "log": event.log_index,
                        "block": event.block_number,
                        "bhash": event.block_hash,
                        "btime": getattr(event, "block_time", None),
                        "kind": event.kind,
                        "cp": event.counterparty,
                        "amount": event.amount_atomic,
                        "nonce": event.nonce.lower() if event.nonce else None,
                        "wallet": wallet_id,
                    },
                ).first()
                if row is None:
                    continue
                inserted += 1
                if _seen_by_sibling(conn, siblings, wallet_id, chain_id, event):
                    continue
                journal, drafts = plan(event, row.id)
                if journal:
                    _insert_journal(conn, journal, recorded_at=now)
                    kinds.append(journal[0].kind)
                notices += sum(1 for draft in drafts if _insert_notice(conn, draft))
            conn.execute(
                sa.text(
                    "UPDATE wallets SET scan_cursor_block = :b, scan_cursor_hash = :h, scan_cursor_time = :t,"
                    " updated_at = CURRENT_TIMESTAMP, scan_checked_at = COALESCE(:now, CURRENT_TIMESTAMP)"
                    " WHERE id = :id"
                ),
                {"b": to_block, "h": to_hash, "t": to_time, "now": now, "id": wallet_id},
            )
        return ScanResult(inserted=inserted, journal_kinds=tuple(kinds), notices=notices)

    def chain_events_for_nonce(self, wallet_id: str, chain_id: int, nonce: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT * FROM wallet_chain_events WHERE wallet_id IN ({_SAME_ADDRESS_WALLETS})"
                    " AND chain_id = :c AND nonce = :n ORDER BY block_number, log_index, wallet_id <> :w"
                ),
                {"w": wallet_id, "c": chain_id, "n": nonce.lower()},
            ).all()
        return [dict(r._mapping) for r in rows]

    def chain_events_in_tx(self, wallet_id: str, chain_id: int, tx_hash: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT * FROM wallet_chain_events WHERE wallet_id IN ({_SAME_ADDRESS_WALLETS})"
                    " AND chain_id = :c AND tx_hash = :t ORDER BY wallet_id <> :w, log_index"
                ),
                {"w": wallet_id, "c": chain_id, "t": tx_hash},
            ).all()
        return [dict(r._mapping) for r in rows]

    def undelivered_notices(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT * FROM wallet_notices WHERE {_NOTICE_CLAIMABLE} ORDER BY created_at, id LIMIT :n"),
                {"n": limit, **_NOTICE_CLAIM_PARAMS},
            ).all()
        return [dict(r._mapping) for r in rows]

    def list_notices(
        self,
        limit: int = 50,
        kind: str | None = None,
        before: datetime | None = None,
        before_id: str | None = None,
        status: str | Sequence[str] | None = None,
        since: datetime | None = None,
        kinds: Sequence[str] | None = None,
        exclude_kinds: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        clauses = []
        if kind:
            clauses.append("kind = :kind")
        if kinds is not None:
            clauses.append("kind = ANY(:kinds)")
        if exclude_kinds is not None:
            clauses.append("NOT (kind = ANY(:exclude_kinds))")
        if before is not None and before_id:
            clauses.append("(created_at, id) < (:before, :before_id)")
        elif before is not None:
            clauses.append("created_at < :before")
        if since is not None:
            clauses.append("created_at >= :since")
        statuses = (status,) if isinstance(status, str) else tuple(status or ())
        unknown = set(statuses) - set(NOTICE_STATUS_SQL)
        if unknown:
            raise ValueError(f"unknown notice status: {sorted(unknown)}")
        if statuses:
            clauses.append("(" + " OR ".join(NOTICE_STATUS_SQL[s] for s in statuses) + ")")
        where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT * FROM wallet_notices {where}ORDER BY created_at DESC, id DESC LIMIT :n"),
                {
                    "n": limit,
                    "kind": kind,
                    "kinds": sorted(kinds) if kinds is not None else None,
                    "exclude_kinds": sorted(exclude_kinds) if exclude_kinds is not None else None,
                    "before": before,
                    "before_id": before_id,
                    "since": since,
                },
            ).all()
        return [dict(r._mapping) for r in rows]

    def notice_references(
        self, purchase_ids: Sequence[str], user_ids: Sequence[str]
    ) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
        purchases = sorted(set(purchase_ids))
        users = sorted(set(user_ids))
        with self._engine.connect() as conn:
            wallets = (
                conn.execute(
                    sa.text("SELECT id, wallet_id FROM wallet_purchases WHERE id = ANY(:ids)"), {"ids": purchases}
                ).all()
                if purchases
                else []
            )
            people = (
                conn.execute(sa.text("SELECT id, name, email FROM users WHERE id = ANY(:ids)"), {"ids": users}).all()
                if users
                else []
            )
        return {r.id: r.wallet_id for r in wallets}, {r.id: {"name": r.name, "email": r.email} for r in people}

    def wallet_person(self, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT id, name, email FROM users WHERE id = :u AND ("
                    " EXISTS (SELECT 1 FROM wallet_allowances WHERE :u IN (user_id, set_by, frozen_by))"
                    " OR EXISTS (SELECT 1 FROM spending_mandates WHERE :u IN (funding_user_id, revoked_by))"
                    " OR EXISTS (SELECT 1 FROM wallet_purchases WHERE funding_user_id = :u)"
                    " OR EXISTS (SELECT 1 FROM wallets WHERE status_changed_by = :u)"
                    " OR EXISTS (SELECT 1 FROM merchants WHERE status_changed_by = :u)"
                    " OR EXISTS (SELECT 1 FROM wallet_notices WHERE :u IN (acknowledged_by, resolved_by)))"
                ),
                {"u": user_id},
            ).first()
        return dict(row._mapping) if row else None

    def has_addressed_notice(self, user_id: str) -> bool:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT 1 FROM wallet_notices"
                    " WHERE jsonb_typeof(recipients) = 'object' AND recipients->>'user_id' = :u LIMIT 1"
                ),
                {"u": user_id},
            ).first()
        return row is not None

    def get_notice(self, notice_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(conn.execute(sa.text("SELECT * FROM wallet_notices WHERE id = :id"), {"id": notice_id}).first())

    def acknowledge_notice(
        self, notice_id: str, by: str, *, audit: ControlAudit | None = None
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        with self._engine.begin() as conn:
            before = _lock(conn, "wallet_notices", "id", notice_id)
            if before is None:
                return None
            if before["acknowledged_at"] is not None or before["resolved_at"] is not None:
                return before, before
            after = _row(
                conn.execute(
                    sa.text(
                        "UPDATE wallet_notices SET acknowledged_by = :by, acknowledged_at = CURRENT_TIMESTAMP,"
                        " updated_at = CURRENT_TIMESTAMP WHERE id = :id RETURNING *"
                    ),
                    {"id": notice_id, "by": by},
                ).first()
            )
            if audit is not None and after is not None:
                audit.write(conn, before, after)
        return before, after or before

    def resolve_notice(
        self, notice_id: str, by: str, note: str, *, audit: ControlAudit | None = None
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        with self._engine.begin() as conn:
            before = _lock(conn, "wallet_notices", "id", notice_id)
            if before is None:
                return None
            if before["resolved_at"] is not None:
                return before, before
            after = _row(
                conn.execute(
                    sa.text(
                        "UPDATE wallet_notices SET resolved_by = :by, resolved_at = CURRENT_TIMESTAMP,"
                        " resolution_note = :note, updated_at = CURRENT_TIMESTAMP WHERE id = :id RETURNING *"
                    ),
                    {"id": notice_id, "by": by, "note": note},
                ).first()
            )
            if audit is not None and after is not None:
                audit.write(conn, before, after)
        return before, after or before

    def resolve_notices_automatically(self, kind: str, match: dict[str, Any], reason: str) -> int:
        unknown = set(match) - _NOTICE_PAYLOAD_KEYS
        if unknown or not match:
            raise ValueError(f"invalid notice match: {sorted(unknown)}")
        clauses = ["n.kind = :kind"]
        params: dict[str, Any] = {"kind": kind}
        for index, (key, value) in enumerate(sorted(match.items())):
            clauses.append(f"n.payload->>'{key}' = :m{index}")
            params[f"m{index}"] = str(value)
        with self._engine.begin() as conn:
            return _auto_resolve_rows(conn, " AND ".join(clauses), params, reason)

    def sweep_recovered_notices(self, *, access_low_balance_atomic: int | None = None) -> int:
        rules: list[tuple[str, dict[str, Any], str]] = [
            (
                "n.kind = 'purchase.unresolved' AND EXISTS (SELECT 1 FROM wallet_purchases p"
                " WHERE p.id = n.payload->>'purchase_id' AND p.state <> 'signed')",
                {},
                "the Wallet Purchase is no longer waiting for settlement",
            ),
            (
                "n.kind = 'wallet.scan_halted' AND EXISTS (SELECT 1 FROM wallets w"
                " WHERE w.id = n.payload->>'wallet_id' AND w.scan_halted_reason IS NULL)",
                {},
                "reconciliation resumed",
            ),
            (
                "n.kind = 'wallet.low_balance' AND EXISTS (SELECT 1 FROM wallets w"
                " WHERE w.id = n.payload->>'wallet_id' AND w.status = 'retired')",
                {},
                "the wallet was retired",
            ),
            (
                "n.kind = 'access.delivery_unrecoverable' AND EXISTS (SELECT 1 FROM wallet_notices r"
                " WHERE r.kind = 'access.delivery_recovered'"
                " AND r.payload->>'credential_id' = n.payload->>'credential_id')",
                {},
                "the Purchased Access was delivered after all",
            ),
            (
                "n.kind = 'access.low_balance' AND EXISTS (SELECT 1 FROM access_credentials c"
                " JOIN purchased_access a ON a.id = c.access_id WHERE c.id = n.payload->>'credential_id'"
                " AND (c.status <> 'active' OR c.credential_cleaned_at IS NOT NULL OR a.status <> 'active'"
                " OR (CAST(:threshold AS bigint) IS NOT NULL AND c.balance_status = 'ok'"
                " AND c.balance_atomic >= CAST(:threshold AS bigint))))",
                {"threshold": access_low_balance_atomic},
                "the Purchased Access balance recovered or the credential is no longer in use",
            ),
        ]
        total = 0
        for where, params, reason in rules:
            with self._engine.begin() as conn:
                total += _auto_resolve_rows(conn, where, params, reason)
        return total

    def notice_is_resolved(self, notice_id: str) -> bool:
        with self._engine.connect() as conn:
            resolved = conn.execute(
                sa.text("SELECT resolved_at IS NOT NULL FROM wallet_notices WHERE id = :id"), {"id": notice_id}
            ).scalar()
        return bool(resolved)

    def get_notice_settings(self, user_id: str) -> str:
        with self._engine.connect() as conn:
            mode = conn.execute(
                sa.text("SELECT email_mode FROM wallet_notice_settings WHERE user_id = :u"), {"u": user_id}
            ).scalar()
        return str(mode) if mode else "all"

    def set_notice_settings(self, user_id: str, mode: str) -> tuple[str, str]:
        (before, _), (after, _) = self.set_notice_preferences(user_id, mode, None)
        return before, after

    def get_muted_kinds(self, user_id: str) -> list[str]:
        with self._engine.connect() as conn:
            kinds = conn.execute(
                sa.text("SELECT muted_kinds FROM wallet_notice_settings WHERE user_id = :u"), {"u": user_id}
            ).scalar()
        return sorted(kinds or [])

    def set_notice_preferences(
        self, user_id: str, mode: str | None, kinds: Sequence[str] | None
    ) -> tuple[tuple[str, list[str]], tuple[str, list[str]]]:
        if mode is not None and mode not in NOTICE_EMAIL_MODES:
            raise ValueError(f"unknown email mode: {mode}")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO wallet_notice_settings (user_id, email_mode) VALUES (:u, 'all')"
                    " ON CONFLICT (user_id) DO NOTHING"
                ),
                {"u": user_id},
            )
            row = conn.execute(
                sa.text("SELECT email_mode, muted_kinds FROM wallet_notice_settings WHERE user_id = :u FOR UPDATE"),
                {"u": user_id},
            ).first()
            before_mode = str(row.email_mode) if row and row.email_mode else "all"
            before_kinds = sorted(row.muted_kinds or []) if row else []
            after_mode = mode if mode is not None else before_mode
            after_kinds = sorted(set(kinds)) if kinds is not None else before_kinds
            conn.execute(
                sa.text(
                    "UPDATE wallet_notice_settings SET email_mode = :m, muted_kinds = CAST(:k AS text[]),"
                    " updated_at = CURRENT_TIMESTAMP WHERE user_id = :u"
                ),
                {"u": user_id, "m": after_mode, "k": after_kinds},
            )
        return (before_mode, before_kinds), (after_mode, after_kinds)

    def claim_notice(self, notice_id: str) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE wallet_notices SET claimed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP"
                    f" WHERE id = :id AND {_NOTICE_CLAIMABLE} RETURNING id"
                ),
                {"id": notice_id, **_NOTICE_CLAIM_PARAMS},
            ).first()
        return row is not None

    def record_notice_delivery(self, notice_id: str, user_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE wallet_notices SET delivered_to = delivered_to || CAST(:u AS jsonb),"
                    " updated_at = CURRENT_TIMESTAMP WHERE id = :id AND NOT delivered_to @> CAST(:u AS jsonb)"
                ),
                {"id": notice_id, "u": json.dumps([user_id])},
            )

    def record_notice_email(self, notice_id: str, user_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE wallet_notices SET emailed_to = emailed_to || CAST(:u AS jsonb),"
                    " updated_at = CURRENT_TIMESTAMP WHERE id = :id AND NOT emailed_to @> CAST(:u AS jsonb)"
                ),
                {"id": notice_id, "u": json.dumps([user_id])},
            )

    def mark_notice_delivered(self, notice_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE wallet_notices SET delivered_at = CURRENT_TIMESTAMP, claimed_at = NULL,"
                    " updated_at = CURRENT_TIMESTAMP WHERE id = :id AND delivered_at IS NULL"
                ),
                {"id": notice_id},
            )

    def release_notice(self, notice_id: str) -> int:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE wallet_notices SET claimed_at = NULL, attempts = attempts + 1,"
                    " updated_at = CURRENT_TIMESTAMP WHERE id = :id AND delivered_at IS NULL RETURNING attempts"
                ),
                {"id": notice_id},
            ).first()
        return int(row[0]) if row is not None else 0

    def upsert_x402_services(self, rows: Sequence[dict[str, Any]], synced_at: datetime) -> int:
        if not rows:
            return 0
        params = _cheapest_per_listing(
            {**row, "synced_at": synced_at} for row in (_storable_service(r) for r in rows) if row is not None
        )
        if not params:
            return 0
        with self._engine.begin() as conn:
            conn.execute(_UPSERT_X402_SERVICE, params)
        return len(params)

    def finish_x402_sync(self, started_at: datetime, finished_at: datetime) -> tuple[int, int]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("INSERT INTO x402_catalog_sync (id) VALUES (:id) ON CONFLICT (id) DO NOTHING"),
                {"id": _X402_SYNC_ID},
            )
            published = conn.execute(
                sa.text("SELECT published_synced_at FROM x402_catalog_sync WHERE id = :id FOR UPDATE"),
                {"id": _X402_SYNC_ID},
            ).scalar_one()
            if published is not None and published > started_at:
                conn.execute(sa.text("DELETE FROM x402_services WHERE synced_at = :run"), {"run": started_at})
                count = int(
                    conn.execute(
                        sa.text("SELECT count(*) FROM x402_services WHERE synced_at = :run"), {"run": published}
                    ).scalar_one()
                )
                return 0, count
            removed = conn.execute(
                sa.text("DELETE FROM x402_services WHERE synced_at <> :run"), {"run": started_at}
            ).rowcount
            count = int(conn.execute(sa.text("SELECT count(*) FROM x402_services")).scalar_one())
            conn.execute(
                sa.text(
                    "UPDATE x402_catalog_sync SET last_success_at = :at, published_synced_at = :run,"
                    " item_count = :count, last_error = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"id": _X402_SYNC_ID, "at": finished_at, "run": started_at, "count": count},
            )
        return int(removed or 0), count

    def fail_x402_sync(self, failed_at: datetime, error: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "DELETE FROM x402_services WHERE synced_at = :run AND synced_at IS DISTINCT FROM"
                    " (SELECT published_synced_at FROM x402_catalog_sync WHERE id = :id)"
                ),
                {"run": failed_at, "id": _X402_SYNC_ID},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO x402_catalog_sync (id, last_failure_at, last_error, updated_at)"
                    " VALUES (:id, :at, :error, CURRENT_TIMESTAMP)"
                    " ON CONFLICT (id) DO UPDATE SET last_failure_at = EXCLUDED.last_failure_at,"
                    " last_error = EXCLUDED.last_error, updated_at = CURRENT_TIMESTAMP"
                ),
                {"id": _X402_SYNC_ID, "at": failed_at, "error": error[:500]},
            )

    def x402_catalog_status(self) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT last_success_at, last_failure_at, last_error, item_count"
                    " FROM x402_catalog_sync WHERE id = :id"
                ),
                {"id": _X402_SYNC_ID},
            ).first()
        return _row(row)

    def search_x402_services(
        self, network: str, asset: str, words: Sequence[str], max_amount_atomic: int | None, limit: int
    ) -> list[dict[str, Any]]:
        clauses = [
            "synced_at = (SELECT published_synced_at FROM x402_catalog_sync WHERE id = :sync_id)",
            "network = :network",
            "lower(asset) = lower(:asset)",
            "scheme = 'exact'",
        ]
        params: dict[str, Any] = {
            "sync_id": _X402_SYNC_ID,
            "network": network,
            "asset": asset,
            "limit": max(limit, 0),
        }
        if max_amount_atomic is not None:
            clauses.append("amount_atomic <= :max_amount")
            params["max_amount"] = max_amount_atomic
        for index, word in enumerate(words):
            key = f"w{index}"
            clauses.append(f"(description ILIKE :{key} ESCAPE '\\' OR resource ILIKE :{key} ESCAPE '\\')")
            params[key] = f"%{_like_escape(word)}%"
        sql = (
            "SELECT resource, method, network, description, asset, pay_to, scheme, amount_atomic, last_updated"
            f" FROM x402_services WHERE {' AND '.join(clauses)}"
            " ORDER BY amount_atomic, last_updated DESC NULLS LAST, resource LIMIT :limit"
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(sa.text(sql), params).all()]


_X402_SYNC_ID = "catalog"

_UPSERT_X402_SERVICE = sa.text(
    "INSERT INTO x402_services (resource, method, network, description, asset, pay_to, scheme, amount_atomic,"
    " max_timeout_s, last_updated, raw, synced_at) VALUES (:resource, :method, :network, :description, :asset,"
    " :pay_to, :scheme, :amount_atomic, :max_timeout_s, :last_updated, CAST(:raw AS jsonb), :synced_at)"
    " ON CONFLICT (synced_at, resource, method, network) DO UPDATE SET description = EXCLUDED.description,"
    " asset = EXCLUDED.asset, pay_to = EXCLUDED.pay_to, scheme = EXCLUDED.scheme,"
    " amount_atomic = EXCLUDED.amount_atomic, max_timeout_s = EXCLUDED.max_timeout_s,"
    " last_updated = EXCLUDED.last_updated, raw = EXCLUDED.raw"
    " WHERE EXCLUDED.amount_atomic < x402_services.amount_atomic"
    " OR (EXCLUDED.amount_atomic = x402_services.amount_atomic"
    " AND EXCLUDED.last_updated > COALESCE(x402_services.last_updated, '-infinity'::timestamptz))"
)


def _preferred(candidate: dict[str, Any], current: dict[str, Any]) -> bool:
    if candidate["amount_atomic"] != current["amount_atomic"]:
        return bool(candidate["amount_atomic"] < current["amount_atomic"])
    new, old = candidate.get("last_updated"), current.get("last_updated")
    return new is not None and (old is None or new > old)


def _cheapest_per_listing(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    best: dict[tuple[Any, Any, Any], dict[str, Any]] = {}
    for row in rows:
        key = (row["resource"], row["method"], row["network"])
        current = best.get(key)
        if current is None or _preferred(row, current):
            best[key] = row
    return list(best.values())


def _storable_service(row: dict[str, Any]) -> dict[str, Any] | None:
    out: dict[str, Any] = {}
    for key, value in row.items():
        if key == "raw":
            try:
                parsed = json.loads(value) if isinstance(value, str) else value
            except ValueError:
                parsed = {}
            value = json.dumps(storable_json(parsed) or {})
        elif isinstance(value, str):
            value = storable_text(value)
            if value is None:
                return None
        out[key] = value
    return out


def _like_escape(word: str) -> str:
    return word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
