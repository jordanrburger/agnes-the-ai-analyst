from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_CHAIN_IDS = {"base-sepolia": 84532}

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
_MANDATE_FILTERS = frozenset({"wallet_id", "funding_user_id", "agent_id", "session_id", "status"})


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


def _new_id() -> str:
    return uuid.uuid4().hex


def _row(row: Any) -> dict[str, Any] | None:
    return dict(row._mapping) if row is not None else None


class WalletPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def get_active_wallet(self) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT * FROM wallets WHERE status IN ('active', 'frozen') ORDER BY created_at DESC LIMIT 1")
            ).first()
        return _row(row)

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

    def create_wallet(self, address: str, network: str, asset: str) -> dict[str, Any]:
        chain_id = _CHAIN_IDS[network]
        wallet_id = _new_id()
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE wallets SET status = 'retired', updated_at = CURRENT_TIMESTAMP"
                    " WHERE status IN ('active', 'frozen')"
                )
            )
            row = conn.execute(
                sa.text(
                    "INSERT INTO wallets (id, address, network, chain_id, asset)"
                    " VALUES (:id, :address, :network, :chain_id, :asset) RETURNING *"
                ),
                {"id": wallet_id, "address": address, "network": network, "chain_id": chain_id, "asset": asset},
            ).first()
        return dict(row._mapping)

    def set_wallet_status(self, wallet_id: str, status: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE wallets SET status = :status, updated_at = CURRENT_TIMESTAMP WHERE id = :id"),
                {"status": status, "id": wallet_id},
            )

    def upsert_allowance(
        self, user_id: str, daily_atomic: int, monthly_atomic: int, frozen: bool, set_by: str
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "INSERT INTO wallet_allowances (id, user_id, daily_atomic, monthly_atomic, frozen, set_by)"
                    " VALUES (:id, :user_id, :daily, :monthly, :frozen, :set_by)"
                    " ON CONFLICT (user_id) DO UPDATE SET daily_atomic = EXCLUDED.daily_atomic,"
                    " monthly_atomic = EXCLUDED.monthly_atomic, frozen = EXCLUDED.frozen,"
                    " set_by = EXCLUDED.set_by, updated_at = CURRENT_TIMESTAMP RETURNING *"
                ),
                {
                    "id": _new_id(),
                    "user_id": user_id,
                    "daily": daily_atomic,
                    "monthly": monthly_atomic,
                    "frozen": frozen,
                    "set_by": set_by,
                },
            ).first()
        return dict(row._mapping)

    def get_allowance(self, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT * FROM wallet_allowances WHERE user_id = :u"), {"u": user_id}
            ).first()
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
                    " ORDER BY (session_id IS NULL), created_at DESC LIMIT 1"
                ),
                {"agent": agent_id, "user": funding_user_id, "now": now, "session": session_id},
            ).first()
        return _row(row)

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

    def revoke_mandate(self, mandate_id: str, by: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE spending_mandates SET status = 'revoked', revoked_by = :by,"
                    " updated_at = CURRENT_TIMESTAMP WHERE id = :id AND status = 'active'"
                ),
                {"by": by, "id": mandate_id},
            )
        return result.rowcount == 1

    def upsert_merchant(
        self, origin: str, pay_to: str, network: str, agent_id: str
    ) -> tuple[dict[str, Any], bool]:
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

    def append_journal(self, entries: Sequence[JournalEntry]) -> str:
        if sum(e.amount_atomic for e in entries) != 0:
            raise UnbalancedJournal("journal entries must sum to zero")
        group = _new_id()
        with self._engine.begin() as conn:
            for entry in entries:
                conn.execute(
                    sa.text(
                        "INSERT INTO wallet_journal (id, entry_group, account, amount_atomic, purchase_id,"
                        " chain_event_id, kind, occurred_at) VALUES (:id, :grp, :account, :amount, :purchase,"
                        " :event, :kind, COALESCE(:occurred, CURRENT_TIMESTAMP))"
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
                    },
                )
        return group

    def enqueue_notice(self, dedupe_key: str, kind: str, recipients: list[str], payload: dict[str, Any]) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "INSERT INTO wallet_notices (id, dedupe_key, kind, recipients, payload)"
                    " VALUES (:id, :key, :kind, CAST(:recipients AS jsonb), CAST(:payload AS jsonb))"
                    " ON CONFLICT (dedupe_key) DO NOTHING RETURNING id"
                ),
                {
                    "id": _new_id(),
                    "key": dedupe_key,
                    "kind": kind,
                    "recipients": json.dumps(recipients),
                    "payload": json.dumps(payload),
                },
            ).first()
        return row is not None
