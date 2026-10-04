from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

MAX_PAGE = 200
_EXPORT_BATCH = 500

PurchaseSort = Literal["reserved_at", "amount"]
SortOrder = Literal["desc", "asc"]

_SORT_COLUMNS: dict[str, str] = {"reserved_at": "p.reserved_at", "amount": "p.amount_atomic"}
_SORT_KEYS: dict[str, str] = {"reserved_at": "reserved_at", "amount": "amount_atomic"}

_PURCHASE_COLUMNS = (
    "p.id, p.reserved_at, p.resolved_at, p.wallet_id, w.network, p.funding_user_id,"
    " u.email AS funding_user_email, u.name AS funding_user_name, (u.id IS NOT NULL) AS funding_user_exists,"
    " p.agent_id, ag.name AS agent_name, (ag.id IS NOT NULL AND ag.deleted_at IS NULL) AS agent_exists,"
    " p.session_id, p.turn_id, p.mandate_id, sm.task AS mandate_task, p.merchant_id,"
    " m.origin AS merchant_origin, m.display_name AS merchant_display_name, p.url, p.purpose,"
    " p.amount_atomic, p.state, p.refusal, p.tx_hash, p.response_status, p.send_attempts"
)
_PURCHASE_FROM = (
    " FROM wallet_purchases p JOIN wallets w ON w.id = p.wallet_id"
    " LEFT JOIN users u ON u.id = p.funding_user_id"
    " LEFT JOIN agents ag ON ag.id = p.agent_id"
    " LEFT JOIN spending_mandates sm ON sm.id = p.mandate_id"
    " LEFT JOIN merchants m ON m.id = p.merchant_id"
)
_DETAIL_COLUMNS = (
    ", p.method, p.request_sha256, p.nonce, p.valid_before, p.signed_at, p.first_sent_at, p.last_sent_at,"
    " p.response_sha256, p.response_truncated, octet_length(p.response_body) AS response_bytes,"
    " p.expected_deliverable, p.block_number,"
    " (SELECT ce.block_time FROM wallet_journal j JOIN wallet_chain_events ce ON ce.id = j.chain_event_id"
    "  WHERE j.purchase_id = p.id AND j.kind = 'purchase' AND j.account = 'wallet:' || p.wallet_id"
    "  ORDER BY j.occurred_at LIMIT 1) AS block_time"
)


@dataclass(frozen=True)
class PurchaseFilter:
    user_id: str | None = None
    agent_id: str | None = None
    merchant_id: str | None = None
    mandate_id: str | None = None
    states: tuple[str, ...] = ()
    since: datetime | None = None
    until: datetime | None = None


@dataclass(frozen=True)
class PurchasePage:
    rows: list[dict[str, Any]]
    next_after: tuple[Any, str] | None
    total: int
    as_of: datetime


def _check_limit(limit: int) -> None:
    if limit < 1 or limit > MAX_PAGE:
        raise ValueError(f"limit must be between 1 and {MAX_PAGE}")


def _check_sort(sort: str, order: str) -> None:
    if sort not in _SORT_COLUMNS:
        raise ValueError(f"unknown sort: {sort}")
    if order not in ("asc", "desc"):
        raise ValueError(f"unknown order: {order}")


def _purchase_where(f: PurchaseFilter) -> tuple[list[str], dict[str, Any]]:
    clauses: list[str] = []
    params: dict[str, Any] = {}
    for column, name, value in (
        ("p.funding_user_id", "user_id", f.user_id),
        ("p.agent_id", "agent_id", f.agent_id),
        ("p.merchant_id", "merchant_id", f.merchant_id),
        ("p.mandate_id", "mandate_id", f.mandate_id),
    ):
        if value is not None:
            clauses.append(f"{column} = :{name}")
            params[name] = value
    if f.states:
        clauses.append("p.state IN :states")
        params["states"] = tuple(f.states)
    if f.since is not None:
        clauses.append("p.reserved_at >= :since")
        params["since"] = f.since
    if f.until is not None:
        clauses.append("p.reserved_at < :until")
        params["until"] = f.until
    return clauses, params


def _where_sql(clauses: list[str]) -> str:
    return f" WHERE {' AND '.join(clauses)}" if clauses else ""


def _keyset(column: str, id_column: str, order: str, after: tuple[Any, str] | None) -> tuple[list[str], dict[str, Any]]:
    if after is None:
        return [], {}
    op = "<" if order == "desc" else ">"
    return [f"({column}, {id_column}) {op} (:after_value, :after_id)"], {
        "after_value": after[0],
        "after_id": after[1],
    }


def _order_sql(column: str, id_column: str, order: str) -> str:
    direction = "DESC" if order == "desc" else "ASC"
    return f" ORDER BY {column} {direction}, {id_column} {direction}"


def _bind(sql: str, params: dict[str, Any]) -> Any:
    stmt = sa.text(sql)
    if "states" in params:
        stmt = stmt.bindparams(sa.bindparam("states", expanding=True))
    if "kinds" in params:
        stmt = stmt.bindparams(sa.bindparam("kinds", expanding=True))
    return stmt


def _repeatable(conn: Connection) -> Connection:
    return conn.execution_options(isolation_level="REPEATABLE READ")


def _as_of(conn: Connection) -> datetime:
    return conn.execute(sa.text("SELECT transaction_timestamp()")).scalar_one()


def _like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class WalletFinancePgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def purchase_page(
        self,
        f: PurchaseFilter,
        *,
        sort: PurchaseSort,
        order: SortOrder,
        after: tuple[Any, str] | None,
        limit: int,
    ) -> PurchasePage:
        _check_sort(sort, order)
        _check_limit(limit)
        clauses, params = _purchase_where(f)
        column = _SORT_COLUMNS[sort]
        page_clauses, page_params = _keyset(column, "p.id", order, after)
        with self._engine.connect() as raw, _repeatable(raw) as conn, conn.begin():
            as_of = _as_of(conn)
            total = conn.execute(
                _bind(f"SELECT COUNT(*) FROM wallet_purchases p{_where_sql(clauses)}", params), params
            ).scalar_one()
            query_params = {**params, **page_params, "limit": limit + 1}
            rows = [
                dict(r._mapping)
                for r in conn.execute(
                    _bind(
                        f"SELECT {_PURCHASE_COLUMNS}{_PURCHASE_FROM}{_where_sql(clauses + page_clauses)}"
                        f"{_order_sql(column, 'p.id', order)} LIMIT :limit",
                        query_params,
                    ),
                    query_params,
                ).all()
            ]
        next_after = None
        if len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            next_after = (last[_SORT_KEYS[sort]], last["id"])
        return PurchasePage(rows=rows, next_after=next_after, total=int(total), as_of=as_of)

    @contextmanager
    def export_purchases(
        self, f: PurchaseFilter, *, sort: PurchaseSort, order: SortOrder
    ) -> Iterator[tuple[datetime, Iterator[dict[str, Any]]]]:
        _check_sort(sort, order)
        clauses, params = _purchase_where(f)
        column = _SORT_COLUMNS[sort]
        sql = f"SELECT {_PURCHASE_COLUMNS}{_PURCHASE_FROM}{_where_sql(clauses)}{_order_sql(column, 'p.id', order)}"
        with self._engine.connect() as raw, _repeatable(raw) as conn, conn.begin():
            as_of = _as_of(conn)
            result = conn.execution_options(stream_results=True, yield_per=_EXPORT_BATCH).execute(
                _bind(sql, params), params
            )
            try:
                yield as_of, (dict(r._mapping) for r in result)
            finally:
                result.close()

    def purchase_detail(self, purchase_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as raw, _repeatable(raw) as conn, conn.begin():
            row = conn.execute(
                sa.text(f"SELECT {_PURCHASE_COLUMNS}{_DETAIL_COLUMNS}{_PURCHASE_FROM} WHERE p.id = :i"),
                {"i": purchase_id},
            ).first()
            if row is None:
                return None
            detail = dict(row._mapping)
            mandate = conn.execute(
                sa.text(
                    "SELECT id, task, amount_atomic, period, per_purchase_cap_atomic, expires_at, status,"
                    " session_id FROM spending_mandates WHERE id = :i"
                ),
                {"i": detail["mandate_id"]},
            ).first()
            events = conn.execute(
                sa.text(
                    "SELECT id, kind, tx_hash, log_index, block_number, block_hash, block_time, counterparty,"
                    " amount_atomic, nonce, created_at FROM wallet_chain_events WHERE purchase_id = :i"
                    " ORDER BY block_number, log_index, id"
                ),
                {"i": purchase_id},
            ).all()
        detail["mandate"] = dict(mandate._mapping) if mandate is not None else None
        detail["chain_events"] = [dict(e._mapping) for e in events]
        return detail

    def search_funding_users(self, q: str, limit: int) -> list[dict[str, Any]]:
        _check_limit(limit)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT ids.id, u.email, u.name, (u.id IS NOT NULL) AS exists FROM ("
                    " SELECT user_id AS id FROM wallet_allowances"
                    " UNION SELECT funding_user_id FROM wallet_purchases) ids"
                    " LEFT JOIN users u ON u.id = ids.id"
                    " WHERE :q = '' OR ids.id ILIKE :like OR u.email ILIKE :like OR u.name ILIKE :like"
                    " ORDER BY u.email NULLS LAST, ids.id LIMIT :limit"
                ),
                {"q": q, "like": _like(q), "limit": limit},
            ).all()
        return [dict(r._mapping) for r in rows]

    def search_directory(self, q: str, limit: int) -> list[dict[str, Any]]:
        _check_limit(limit)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id, email, name FROM users WHERE active AND kind = 'human'"
                    " AND (:q = '' OR email ILIKE :like OR name ILIKE :like)"
                    " ORDER BY email, id LIMIT :limit"
                ),
                {"q": q, "like": _like(q), "limit": limit},
            ).all()
        return [dict(r._mapping) for r in rows]
