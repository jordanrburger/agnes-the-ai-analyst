from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal, get_args

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.repositories.wallet_pg import merchant_totals_in
from src.term_search import all_terms
from src.wallet.limits import day_bounds, month_bounds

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
    " p.amount_atomic, p.state, p.refusal, p.tx_hash, p.response_status, p.send_attempts,"
    " p.kind, p.response_size, p.response_sha256, p.spent_by_user_id, su.email AS spent_by_email,"
    " su.name AS spent_by_name, (su.id IS NOT NULL) AS spent_by_exists"
)
_PURCHASE_FROM = (
    " FROM wallet_purchases p JOIN wallets w ON w.id = p.wallet_id"
    " LEFT JOIN users u ON u.id = p.funding_user_id"
    " LEFT JOIN users su ON su.id = p.spent_by_user_id"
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


_PURCHASE_STATES = frozenset({"reserved", "signed", "settled", "released", "refused"})
_PURCHASE_SEARCH_FIELDS = (
    "p.purpose",
    "(SELECT concat_ws(' ', m.display_name, m.origin) FROM merchants m WHERE m.id = p.merchant_id)",
    "(SELECT ag.name FROM agents ag WHERE ag.id = p.agent_id)",
    "(SELECT concat_ws(' ', u.name, u.email) FROM users u WHERE u.id = p.funding_user_id)",
)
_MANDATE_SEARCH_FIELDS = (
    "sm.task",
    "(SELECT ag.name FROM agents ag WHERE ag.id = sm.agent_id)",
    "(SELECT concat_ws(' ', u.name, u.email) FROM users u WHERE u.id = sm.funding_user_id)",
)


class InvalidFinanceQuery(ValueError):
    pass


def _aware(value: datetime | None, name: str) -> None:
    if value is not None and (not isinstance(value, datetime) or value.tzinfo is None):
        raise InvalidFinanceQuery(f"{name} must be a timezone-aware datetime")


@dataclass(frozen=True)
class PurchaseFilter:
    user_id: str | None = None
    party_user_id: str | None = None
    agent_id: str | None = None
    merchant_id: str | None = None
    mandate_id: str | None = None
    states: tuple[str, ...] = ()
    since: datetime | None = None
    until: datetime | None = None
    q: str | None = None


@dataclass(frozen=True)
class PurchasePage:
    rows: list[dict[str, Any]]
    next_after: tuple[Any, str] | None
    total: int
    as_of: datetime


@dataclass(frozen=True)
class PurchaseHistory:
    rows: list[dict[str, Any]]
    next_after: tuple[Any, str] | None
    total: int
    settled_atomic: int
    outstanding_atomic: int
    outstanding_count: int
    as_of: datetime


def _check_limit(limit: int) -> None:
    if limit < 1 or limit > MAX_PAGE:
        raise InvalidFinanceQuery(f"limit must be between 1 and {MAX_PAGE}")


def _check_sort(sort: str, order: str) -> None:
    if sort not in _SORT_COLUMNS:
        raise InvalidFinanceQuery(f"unknown sort: {sort}")
    if order not in ("asc", "desc"):
        raise InvalidFinanceQuery(f"unknown order: {order}")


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
    if f.party_user_id is not None:
        clauses.append("(p.funding_user_id = :party_user_id OR p.spent_by_user_id = :party_user_id)")
        params["party_user_id"] = f.party_user_id
    unknown = set(f.states) - _PURCHASE_STATES
    if unknown:
        raise InvalidFinanceQuery(f"unknown purchase state: {sorted(unknown)}")
    _aware(f.since, "since")
    _aware(f.until, "until")
    if f.states:
        clauses.append("p.state IN :states")
        params["states"] = tuple(f.states)
    if f.since is not None:
        clauses.append("p.reserved_at >= :since")
        params["since"] = f.since
    if f.until is not None:
        clauses.append("p.reserved_at < :until")
        params["until"] = f.until
    terms, term_params = all_terms(_PURCHASE_SEARCH_FIELDS, f.q)
    return clauses + terms, {**params, **term_params}


def _where_sql(clauses: list[str]) -> str:
    return f" WHERE {' AND '.join(clauses)}" if clauses else ""


def _check_position(after: Any, value_type: Literal["time", "int"]) -> None:
    if not isinstance(after, tuple) or len(after) != 2 or not isinstance(after[1], str):
        raise InvalidFinanceQuery("position must be a (value, id) pair")
    value = after[0]
    if value_type == "time":
        if not isinstance(value, datetime) or value.tzinfo is None:
            raise InvalidFinanceQuery("position value must be a timezone-aware datetime")
    elif not isinstance(value, int) or isinstance(value, bool):
        raise InvalidFinanceQuery("position value must be an integer")


def _keyset(
    column: str, id_column: str, order: str, after: tuple[Any, str] | None, value_type: Literal["time", "int"]
) -> tuple[list[str], dict[str, Any]]:
    if after is None:
        return [], {}
    _check_position(after, value_type)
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


def _bound_export(conn: Connection, timeout_ms: int | None) -> None:
    if timeout_ms is None:
        return
    conn.execute(
        sa.text(
            "SELECT set_config('statement_timeout', :t, true),"
            " set_config('idle_in_transaction_session_timeout', :t, true)"
        ),
        {"t": f"{int(timeout_ms)}ms"},
    )


def _merchant_counts(conn: Connection) -> dict[str, dict[str, int]]:
    rows = conn.execute(
        sa.text(
            "SELECT merchant_id, COUNT(*) AS total,"
            " COUNT(*) FILTER (WHERE state = 'settled') AS settled,"
            f" COUNT(*) FILTER (WHERE state IN {_PENDING_STATES}) AS pending,"
            " COUNT(*) FILTER (WHERE state = 'released') AS released,"
            " COUNT(*) FILTER (WHERE state = 'refused') AS refused"
            " FROM wallet_purchases WHERE merchant_id IS NOT NULL GROUP BY merchant_id"
        )
    ).all()
    return {r.merchant_id: {k: int(v) for k, v in r._mapping.items() if k != "merchant_id"} for r in rows}


def _merchant_directory_rows(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        sa.text(
            "SELECT m.*, ag.name AS first_seen_agent_name,"
            " (ag.id IS NOT NULL AND ag.deleted_at IS NULL) AS first_seen_agent_exists,"
            " u.name AS status_changed_by_name, u.email AS status_changed_by_email,"
            " (u.id IS NOT NULL) AS status_changed_by_exists"
            " FROM merchants m LEFT JOIN agents ag ON ag.id = m.first_seen_agent_id"
            " LEFT JOIN users u ON u.id = m.status_changed_by"
            " ORDER BY m.created_at DESC, m.id"
        )
    ).all()
    return [dict(r._mapping) for r in rows]


def _as_of(conn: Connection) -> datetime:
    return conn.execute(sa.text("SELECT transaction_timestamp()")).scalar_one()


def _like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _generations(param: str = "w") -> str:
    return (
        "(SELECT g.id FROM wallets w0 JOIN wallets g ON lower(g.address) = lower(w0.address)"
        f" AND g.network = w0.network WHERE w0.id = :{param})"
    )


def _generation_accounts(param: str = "w") -> str:
    return (
        "(SELECT 'wallet:' || g.id FROM wallets w0 JOIN wallets g ON lower(g.address) = lower(w0.address)"
        f" AND g.network = w0.network WHERE w0.id = :{param})"
    )


LedgerKind = Literal["topup", "purchase", "outflow_unexplained"]
ExposureScope = Literal["wallet", "user", "mandate", "merchant"]

_EXPOSURE_SCOPES: dict[str, str] = {
    "wallet": f"wallet_id IN {_generations('i')}",
    "user": "funding_user_id = :i",
    "mandate": "mandate_id = :i",
    "merchant": "merchant_id = :i",
}
_LEDGER_COLUMNS = (
    "j.id, j.entry_group, j.kind, j.amount_atomic, j.occurred_at, j.recorded_at, j.time_basis,"
    " j.purchase_id, j.chain_event_id, ce.tx_hash, ce.block_number, ce.block_time"
)
_LEDGER_FROM = " FROM wallet_journal j LEFT JOIN wallet_chain_events ce ON ce.id = j.chain_event_id"
_PENDING_STATES = "('reserved', 'signed')"


@dataclass(frozen=True)
class FinanceSnapshot:
    as_of: datetime
    ledger_balance: int | None
    journal_entries: int
    pending: int
    pending_count: int
    signed_pending: int
    signed_count: int
    available: int | None
    settled_today: int
    settled_month: int
    last_deposit: dict[str, Any] | None
    scan_checked_at: datetime | None
    scan_initialized: bool
    cursor_block: int | None
    cursor_time: datetime | None
    halted_reason: str | None
    ledger_unknown_reason: Literal["no_journal_entries"] | None
    scan_failure: str | None
    scan_failure_detail: str | None
    scan_failed_at: datetime | None
    wallet_created_at: datetime
    generations_cursor_block: int | None = None


@dataclass(frozen=True)
class MerchantSnapshot:
    as_of: datetime
    rows: list[dict[str, Any]]
    totals: dict[str, dict[str, int]]
    counts: dict[str, dict[str, int]]


@dataclass(frozen=True)
class PeriodCash:
    as_of: datetime
    opening: int | None
    deposits: int
    deposit_count: int
    settled_outflows: int
    settled_count: int
    unexplained_outflows: int
    unexplained_count: int
    adjustments: int
    closing: int | None
    recorded_basis_entries: int
    bridge: dict[str, int]


@dataclass(frozen=True)
class LedgerPage:
    rows: list[dict[str, Any]]
    next_after: tuple[Any, str] | None
    total: int
    as_of: datetime


def _ledger_figures(conn: Connection, wallet_id: str) -> tuple[int | None, int]:
    row = conn.execute(
        sa.text(
            "SELECT COALESCE(SUM(amount_atomic), 0) AS balance, COUNT(*) AS n FROM wallet_journal"
            f" WHERE account IN {_generation_accounts()}"
        ),
        {"w": wallet_id},
    ).one()
    entries = int(row.n)
    return (int(row.balance) if entries else None), entries


def _pending_figures(conn: Connection, wallet_id: str, now: datetime) -> dict[str, int]:
    day_start, day_end = day_bounds(now)
    month_start, month_end = month_bounds(now)
    row = conn.execute(
        sa.text(
            "SELECT"
            f" COALESCE(SUM(amount_atomic) FILTER (WHERE state IN {_PENDING_STATES}), 0) AS pending,"
            f" COUNT(*) FILTER (WHERE state IN {_PENDING_STATES}) AS pending_count,"
            " COALESCE(SUM(amount_atomic) FILTER (WHERE state = 'signed'), 0) AS signed_pending,"
            " COUNT(*) FILTER (WHERE state = 'signed') AS signed_count,"
            " COALESCE(SUM(amount_atomic) FILTER (WHERE state = 'settled'"
            " AND reserved_at >= :ds AND reserved_at < :de), 0) AS settled_today,"
            " COALESCE(SUM(amount_atomic) FILTER (WHERE state = 'settled'"
            " AND reserved_at >= :ms AND reserved_at < :me), 0) AS settled_month"
            f" FROM wallet_purchases WHERE wallet_id IN {_generations()}"
        ),
        {"w": wallet_id, "ds": day_start, "de": day_end, "ms": month_start, "me": month_end},
    ).one()
    return {k: int(v) for k, v in row._mapping.items()}


def _ledger_where(
    wallet_id: str, since: datetime | None, until: datetime | None, kind: str | None
) -> tuple[list[str], dict[str, Any]]:
    if kind is not None and kind not in get_args(LedgerKind):
        raise InvalidFinanceQuery(f"unknown ledger kind: {kind}")
    _aware(since, "since")
    _aware(until, "until")
    clauses = [f"j.account IN {_generation_accounts()}"]
    params: dict[str, Any] = {"w": wallet_id}
    if since is not None:
        clauses.append("j.occurred_at >= :since")
        params["since"] = since
    if until is not None:
        clauses.append("j.occurred_at < :until")
        params["until"] = until
    if kind is not None:
        clauses.append("j.kind = :kind")
        params["kind"] = kind
    return clauses, params


MandateStatus = Literal["active", "revoked", "expired"]

_EFFECTIVE_STATUS = "CASE WHEN sm.status = 'active' AND sm.expires_at <= :now THEN 'expired' ELSE sm.status END"
_MANDATE_USAGE = (
    " LEFT JOIN LATERAL (SELECT"
    " COALESCE(SUM(p.amount_atomic) FILTER (WHERE p.state = 'settled'"
    " AND (sm.period <> 'monthly' OR (p.reserved_at >= :ms AND p.reserved_at < :me))), 0) AS settled_atomic,"
    f" COALESCE(SUM(p.amount_atomic) FILTER (WHERE p.state IN {_PENDING_STATES}), 0) AS pending_atomic"
    " FROM wallet_purchases p WHERE p.mandate_id = sm.id) us ON TRUE"
)
_MANDATE_COLUMNS = (
    "sm.id, sm.wallet_id, sm.funding_user_id, u.email AS funding_user_email, u.name AS funding_user_name,"
    " (u.id IS NOT NULL) AS funding_user_exists, sm.agent_id, ag.name AS agent_name,"
    " (ag.id IS NOT NULL AND ag.deleted_at IS NULL) AS agent_exists, sm.session_id, sm.task, sm.amount_atomic,"
    " sm.period, sm.per_purchase_cap_atomic, sm.expires_at, sm.status,"
    f" {_EFFECTIVE_STATUS} AS effective_status, sm.revoked_by, rb.email AS revoked_by_email,"
    " rb.name AS revoked_by_name, (rb.id IS NOT NULL) AS revoked_by_exists, sm.revoked_at, sm.revoke_reason,"
    " sm.created_at, sm.updated_at,"
    " CASE WHEN sm.period = 'monthly' THEN CAST(:ms AS timestamptz) END AS usage_window_start,"
    " CASE WHEN sm.period = 'monthly' THEN CAST(:me AS timestamptz) END AS usage_window_end,"
    " us.settled_atomic, us.pending_atomic,"
    f" CASE WHEN {_EFFECTIVE_STATUS} = 'active'"
    " THEN GREATEST(sm.amount_atomic - us.settled_atomic - us.pending_atomic, 0) END AS remaining_atomic"
)
_MANDATE_FROM = (
    " FROM spending_mandates sm LEFT JOIN users u ON u.id = sm.funding_user_id"
    " LEFT JOIN agents ag ON ag.id = sm.agent_id"
    " LEFT JOIN users rb ON rb.id = sm.revoked_by"
)


@dataclass(frozen=True)
class MandateFilter:
    status: MandateStatus | None = None
    user_id: str | None = None
    agent_id: str | None = None
    mandate_id: str | None = None
    mandate_ids: tuple[str, ...] | None = None
    q: str | None = None


@dataclass(frozen=True)
class MandatePage:
    rows: list[dict[str, Any]]
    next_after: tuple[Any, str] | None
    total: int
    as_of: datetime


def _mandate_where(f: MandateFilter) -> tuple[list[str], dict[str, Any]]:
    clauses: list[str] = []
    params: dict[str, Any] = {}
    for column, name, value in (
        ("sm.funding_user_id", "user_id", f.user_id),
        ("sm.agent_id", "agent_id", f.agent_id),
        ("sm.id", "mandate_id", f.mandate_id),
    ):
        if value is not None:
            clauses.append(f"{column} = :{name}")
            params[name] = value
    if f.mandate_ids is not None:
        clauses.append("sm.id = ANY(:mandate_ids)")
        params["mandate_ids"] = list(f.mandate_ids)
    if f.status is not None and f.status not in get_args(MandateStatus):
        raise InvalidFinanceQuery(f"unknown mandate status: {f.status}")
    if f.status is not None:
        clauses.append(f"{_EFFECTIVE_STATUS} = :status")
        params["status"] = f.status
    terms, term_params = all_terms(_MANDATE_SEARCH_FIELDS, f.q)
    return clauses + terms, {**params, **term_params}


def _window_params(now: datetime) -> dict[str, Any]:
    _aware(now, "now")
    month_start, month_end = month_bounds(now)
    return {"now": now, "ms": month_start, "me": month_end}


def _usage_by_user(conn: Connection, now: datetime, user_id: str | None = None) -> dict[str, dict[str, int]]:
    _aware(now, "now")
    day_start, day_end = day_bounds(now)
    month_start, month_end = month_bounds(now)
    scope = "" if user_id is None else " WHERE ids.id = :user"
    rows = conn.execute(
        sa.text(
            "SELECT ids.id,"
            " COALESCE(SUM(p.amount_atomic) FILTER (WHERE p.state = 'settled'"
            " AND p.reserved_at >= :ds AND p.reserved_at < :de), 0) AS today_settled,"
            f" COALESCE(SUM(p.amount_atomic) FILTER (WHERE p.state IN {_PENDING_STATES}), 0) AS today_pending,"
            " COALESCE(SUM(p.amount_atomic) FILTER (WHERE p.state = 'settled'"
            " AND p.reserved_at >= :ms AND p.reserved_at < :me), 0) AS month_settled,"
            f" COALESCE(SUM(p.amount_atomic) FILTER (WHERE p.state IN {_PENDING_STATES}), 0) AS month_pending"
            " FROM (SELECT user_id AS id FROM wallet_allowances UNION SELECT funding_user_id FROM wallet_purchases"
            f" WHERE (reserved_at >= :ms AND reserved_at < :me) OR state IN {_PENDING_STATES}) ids"
            " LEFT JOIN wallet_purchases p ON p.funding_user_id = ids.id"
            f" AND ((p.reserved_at >= :ms AND p.reserved_at < :me) OR p.state IN {_PENDING_STATES})"
            f"{scope} GROUP BY ids.id"
        ),
        {"ds": day_start, "de": day_end, "ms": month_start, "me": month_end, "user": user_id},
    ).all()
    return {r.id: {k: int(v) for k, v in r._mapping.items() if k != "id"} for r in rows}


SpendBasis = Literal["reservation", "chain"]
TopDimension = Literal["merchant", "person", "agent"]
MAX_TOP = 20

_TOP_KEYS: dict[str, str] = {"merchant": "p.merchant_id", "person": "p.funding_user_id", "agent": "p.agent_id"}
_TOP_REFS: dict[str, tuple[str, str]] = {
    "merchant": (
        "m.origin AS merchant_origin, m.display_name AS merchant_display_name",
        " LEFT JOIN merchants m ON m.id = t.key",
    ),
    "person": (
        "u.name AS person_name, u.email AS person_email, (u.id IS NOT NULL) AS person_exists",
        " LEFT JOIN users u ON u.id = t.key",
    ),
    "agent": (
        "ag.name AS agent_name, (ag.id IS NOT NULL AND ag.deleted_at IS NULL) AS agent_exists",
        " LEFT JOIN agents ag ON ag.id = t.key",
    ),
}


@dataclass(frozen=True)
class DailySpend:
    as_of: datetime
    days: list[tuple[date, int, int, int]]


@dataclass(frozen=True)
class TopSpend:
    as_of: datetime
    rows: list[dict[str, Any]]


def _utc_start(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def _day_range(since: date, until: date) -> None:
    if not isinstance(since, date) or isinstance(since, datetime):
        raise InvalidFinanceQuery("since must be a date")
    if not isinstance(until, date) or isinstance(until, datetime):
        raise InvalidFinanceQuery("until must be a date")
    if until <= since:
        raise InvalidFinanceQuery("until must be after since")


_DAYS = "SELECT d::date AS day FROM generate_series(CAST(:since AS date), CAST(:until AS date) - 1, interval '1 day') d"
_DAY_START = "(days.day::timestamp AT TIME ZONE 'UTC')"
_DAY_END = "((days.day + 1)::timestamp AT TIME ZONE 'UTC')"
_RESERVATION_DAILY = (
    f"SELECT days.day, COALESCE(SUM(p.amount_atomic) FILTER (WHERE p.state = 'settled'), 0) AS settled,"
    f" COALESCE(SUM(p.amount_atomic) FILTER (WHERE p.state IN {_PENDING_STATES}), 0) AS pending, 0 AS recorded"
    f" FROM ({_DAYS}) days LEFT JOIN wallet_purchases p ON p.wallet_id IN {_generations()}"
    f" AND p.reserved_at >= {_DAY_START} AND p.reserved_at < {_DAY_END}"
    " GROUP BY days.day ORDER BY days.day"
)
_CHAIN_DAILY = (
    f"SELECT days.day, COALESCE(-SUM(j.amount_atomic), 0) AS settled, 0 AS pending,"
    " COUNT(j.id) FILTER (WHERE j.time_basis = 'recorded') AS recorded"
    f" FROM ({_DAYS}) days LEFT JOIN wallet_journal j ON j.account IN {_generation_accounts()}"
    f" AND j.kind = 'purchase' AND j.occurred_at >= {_DAY_START} AND j.occurred_at < {_DAY_END}"
    " GROUP BY days.day ORDER BY days.day"
)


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
        page_clauses, page_params = _keyset(column, "p.id", order, after, "int" if sort == "amount" else "time")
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

    def purchase_history(self, f: PurchaseFilter, *, after: tuple[Any, str] | None, limit: int) -> PurchaseHistory:
        _check_limit(limit)
        clauses, params = _purchase_where(f)
        page_clauses, page_params = _keyset("p.reserved_at", "p.id", "desc", after, "time")
        with self._engine.connect() as raw, _repeatable(raw) as conn, conn.begin():
            as_of = _as_of(conn)
            totals = conn.execute(
                _bind(
                    "SELECT COUNT(*) AS total,"
                    " COALESCE(SUM(p.amount_atomic) FILTER (WHERE p.state = 'settled'), 0) AS settled,"
                    f" COALESCE(SUM(p.amount_atomic) FILTER (WHERE p.state IN {_PENDING_STATES}), 0) AS outstanding,"
                    f" COUNT(*) FILTER (WHERE p.state IN {_PENDING_STATES}) AS outstanding_count"
                    f" FROM wallet_purchases p{_where_sql(clauses)}",
                    params,
                ),
                params,
            ).one()
            query_params = {**params, **page_params, "limit": limit + 1}
            rows = [
                dict(r._mapping)
                for r in conn.execute(
                    _bind(
                        f"SELECT {_PURCHASE_COLUMNS}{_PURCHASE_FROM}{_where_sql(clauses + page_clauses)}"
                        f"{_order_sql('p.reserved_at', 'p.id', 'desc')} LIMIT :limit",
                        query_params,
                    ),
                    query_params,
                ).all()
            ]
        next_after = None
        if len(rows) > limit:
            rows = rows[:limit]
            next_after = (rows[-1]["reserved_at"], rows[-1]["id"])
        return PurchaseHistory(
            rows=rows,
            next_after=next_after,
            total=int(totals.total),
            settled_atomic=int(totals.settled),
            outstanding_atomic=int(totals.outstanding),
            outstanding_count=int(totals.outstanding_count),
            as_of=as_of,
        )

    @contextmanager
    def export_purchases(
        self, f: PurchaseFilter, *, sort: PurchaseSort, order: SortOrder, timeout_ms: int | None = None
    ) -> Iterator[tuple[datetime, Iterator[dict[str, Any]]]]:
        _check_sort(sort, order)
        clauses, params = _purchase_where(f)
        column = _SORT_COLUMNS[sort]
        sql = f"SELECT {_PURCHASE_COLUMNS}{_PURCHASE_FROM}{_where_sql(clauses)}{_order_sql(column, 'p.id', order)}"
        with self._engine.connect() as raw, _repeatable(raw) as conn, conn.begin():
            _bound_export(conn, timeout_ms)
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

    def finance_snapshot(self, wallet_id: str, now: datetime) -> FinanceSnapshot | None:
        _aware(now, "now")
        with self._engine.connect() as raw, _repeatable(raw) as conn, conn.begin():
            as_of = _as_of(conn)
            ledger_balance, entries = _ledger_figures(conn, wallet_id)
            pending = _pending_figures(conn, wallet_id, now)
            wallet = conn.execute(
                sa.text(
                    "SELECT scan_checked_at, scan_cursor_block, scan_cursor_hash, scan_cursor_time,"
                    " scan_halted_reason, scan_failure, scan_failure_detail, scan_failed_at, created_at"
                    " FROM wallets WHERE id = :w"
                ),
                {"w": wallet_id},
            ).first()
            if wallet is None:
                return None
            generations_cursor = conn.execute(
                sa.text(
                    f"SELECT MAX(scan_cursor_block) FROM wallets WHERE id IN {_generations()}"
                    " AND scan_cursor_hash IS NOT NULL"
                ),
                {"w": wallet_id},
            ).scalar()
            deposit = conn.execute(
                sa.text(
                    "SELECT j.amount_atomic, j.occurred_at, j.recorded_at, j.time_basis, ce.tx_hash, ce.block_number"
                    f"{_LEDGER_FROM} WHERE j.account IN {_generation_accounts()} AND j.kind = 'topup'"
                    " ORDER BY j.occurred_at DESC, j.id DESC LIMIT 1"
                ),
                {"w": wallet_id},
            ).first()
        return FinanceSnapshot(
            as_of=as_of,
            ledger_balance=ledger_balance,
            journal_entries=entries,
            pending=pending["pending"],
            pending_count=pending["pending_count"],
            signed_pending=pending["signed_pending"],
            signed_count=pending["signed_count"],
            available=None if ledger_balance is None else ledger_balance - pending["pending"],
            settled_today=pending["settled_today"],
            settled_month=pending["settled_month"],
            last_deposit=dict(deposit._mapping) if deposit is not None else None,
            scan_checked_at=wallet.scan_checked_at,
            scan_initialized=wallet.scan_cursor_hash is not None,
            cursor_block=None if wallet.scan_cursor_hash is None else int(wallet.scan_cursor_block),
            cursor_time=None if wallet.scan_cursor_hash is None else wallet.scan_cursor_time,
            halted_reason=wallet.scan_halted_reason,
            ledger_unknown_reason="no_journal_entries" if ledger_balance is None else None,
            scan_failure=wallet.scan_failure,
            scan_failure_detail=wallet.scan_failure_detail,
            scan_failed_at=wallet.scan_failed_at,
            wallet_created_at=wallet.created_at,
            generations_cursor_block=None if generations_cursor is None else int(generations_cursor),
        )

    def period_cash(self, wallet_id: str, since: datetime, until: datetime) -> PeriodCash:
        _aware(since, "since")
        _aware(until, "until")
        if until <= since:
            raise InvalidFinanceQuery("until must be after since")
        params = {"w": wallet_id, "since": since, "until": until}
        in_period = "occurred_at >= :since AND occurred_at < :until"
        with self._engine.connect() as raw, _repeatable(raw) as conn, conn.begin():
            as_of = _as_of(conn)
            cash = conn.execute(
                sa.text(
                    "SELECT"
                    " COUNT(*) FILTER (WHERE occurred_at < :since) AS before_count,"
                    " COALESCE(SUM(amount_atomic) FILTER (WHERE occurred_at < :since), 0) AS opening,"
                    " COUNT(*) FILTER (WHERE occurred_at < :until) AS until_count,"
                    " COALESCE(SUM(amount_atomic) FILTER (WHERE occurred_at < :until), 0) AS closing,"
                    f" COALESCE(SUM(amount_atomic) FILTER (WHERE {in_period} AND kind = 'topup'), 0) AS deposits,"
                    f" COUNT(*) FILTER (WHERE {in_period} AND kind = 'topup') AS deposit_count,"
                    f" COALESCE(-SUM(amount_atomic) FILTER (WHERE {in_period} AND kind = 'purchase'), 0)"
                    " AS settled_outflows,"
                    f" COUNT(*) FILTER (WHERE {in_period} AND kind = 'purchase') AS settled_count,"
                    f" COALESCE(-SUM(amount_atomic) FILTER (WHERE {in_period} AND kind = 'outflow_unexplained'), 0)"
                    " AS unexplained_outflows,"
                    f" COUNT(*) FILTER (WHERE {in_period} AND kind = 'outflow_unexplained') AS unexplained_count,"
                    f" COALESCE(SUM(amount_atomic) FILTER (WHERE {in_period}"
                    " AND kind NOT IN ('topup', 'purchase', 'outflow_unexplained')), 0) AS adjustments,"
                    f" COUNT(*) FILTER (WHERE {in_period} AND time_basis = 'recorded') AS recorded_basis_entries"
                    f" FROM wallet_journal WHERE account IN {_generation_accounts()}"
                ),
                params,
            ).one()
            bridge = conn.execute(
                sa.text(
                    "SELECT"
                    " COALESCE(SUM(p.amount_atomic) FILTER (WHERE p.reserved_at >= :since AND p.reserved_at < :until"
                    " AND s.settled_at >= :since AND s.settled_at < :until), 0) AS reserved_in_period_settled,"
                    " COALESCE(SUM(p.amount_atomic) FILTER (WHERE s.settled_at >= :since AND s.settled_at < :until), 0)"
                    " AS settled_in_period,"
                    " COALESCE(SUM(p.amount_atomic) FILTER (WHERE p.reserved_at < :since"
                    " AND s.settled_at >= :since AND s.settled_at < :until), 0) AS reserved_before_settled_in,"
                    " COALESCE(SUM(p.amount_atomic) FILTER (WHERE p.reserved_at >= :since AND p.reserved_at < :until"
                    " AND s.settled_at >= :until), 0) AS reserved_in_settled_after,"
                    " COALESCE(SUM(p.amount_atomic) FILTER (WHERE p.reserved_at >= :since AND p.reserved_at < :until"
                    f" AND p.state IN {_PENDING_STATES}), 0) AS reserved_in_still_pending"
                    " FROM wallet_purchases p LEFT JOIN (SELECT purchase_id, MIN(occurred_at) AS settled_at"
                    f" FROM wallet_journal WHERE account IN {_generation_accounts()} AND kind = 'purchase'"
                    f" GROUP BY purchase_id) s ON s.purchase_id = p.id WHERE p.wallet_id IN {_generations()}"
                ),
                params,
            ).one()
        return PeriodCash(
            as_of=as_of,
            opening=int(cash.opening) if cash.before_count else None,
            deposits=int(cash.deposits),
            deposit_count=int(cash.deposit_count),
            settled_outflows=int(cash.settled_outflows),
            settled_count=int(cash.settled_count),
            unexplained_outflows=int(cash.unexplained_outflows),
            unexplained_count=int(cash.unexplained_count),
            adjustments=int(cash.adjustments),
            closing=int(cash.closing) if cash.until_count else None,
            recorded_basis_entries=int(cash.recorded_basis_entries),
            bridge={k: int(v) for k, v in bridge._mapping.items()},
        )

    def ledger_page(
        self,
        wallet_id: str,
        *,
        since: datetime | None,
        until: datetime | None,
        kind: LedgerKind | None,
        after: tuple[Any, str] | None,
        limit: int,
        order: SortOrder = "desc",
    ) -> LedgerPage:
        _check_limit(limit)
        _check_sort("reserved_at", order)
        clauses, params = _ledger_where(wallet_id, since, until, kind)
        page_clauses, page_params = _keyset("j.occurred_at", "j.id", order, after, "time")
        query_params = {**params, **page_params, "limit": limit + 1}
        with self._engine.connect() as raw, _repeatable(raw) as conn, conn.begin():
            as_of = _as_of(conn)
            total = conn.execute(
                sa.text(f"SELECT COUNT(*) FROM wallet_journal j{_where_sql(clauses)}"), params
            ).scalar_one()
            rows = [
                dict(r._mapping)
                for r in conn.execute(
                    sa.text(
                        f"SELECT {_LEDGER_COLUMNS}{_LEDGER_FROM}{_where_sql(clauses + page_clauses)}"
                        f"{_order_sql('j.occurred_at', 'j.id', order)} LIMIT :limit"
                    ),
                    query_params,
                ).all()
            ]
        next_after = None
        if len(rows) > limit:
            rows = rows[:limit]
            next_after = (rows[-1]["occurred_at"], rows[-1]["id"])
        return LedgerPage(rows=rows, next_after=next_after, total=int(total), as_of=as_of)

    @contextmanager
    def export_ledger(
        self,
        wallet_id: str,
        *,
        since: datetime | None,
        until: datetime | None,
        kind: LedgerKind | None,
        order: SortOrder = "desc",
        timeout_ms: int | None = None,
    ) -> Iterator[tuple[datetime, Iterator[dict[str, Any]]]]:
        _check_sort("reserved_at", order)
        clauses, params = _ledger_where(wallet_id, since, until, kind)
        sql = f"SELECT {_LEDGER_COLUMNS}{_LEDGER_FROM}{_where_sql(clauses)}{_order_sql('j.occurred_at', 'j.id', order)}"
        with self._engine.connect() as raw, _repeatable(raw) as conn, conn.begin():
            _bound_export(conn, timeout_ms)
            as_of = _as_of(conn)
            result = conn.execution_options(stream_results=True, yield_per=_EXPORT_BATCH).execute(sa.text(sql), params)
            try:
                yield as_of, (dict(r._mapping) for r in result)
            finally:
                result.close()

    def exposure(self, scope: ExposureScope, scope_id: str) -> dict[str, Any]:
        scope_clause = _EXPOSURE_SCOPES.get(scope)
        if scope_clause is None:
            raise InvalidFinanceQuery(f"unknown exposure scope: {scope}")
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT COALESCE(SUM(amount_atomic) FILTER (WHERE state = 'reserved'), 0) AS reserved,"
                    " COALESCE(SUM(amount_atomic) FILTER (WHERE state = 'signed'), 0) AS signed,"
                    " COUNT(*) AS count, transaction_timestamp() AS as_of"
                    f" FROM wallet_purchases WHERE {scope_clause} AND state IN {_PENDING_STATES}"
                ),
                {"i": scope_id},
            ).one()
        figures = row._mapping
        return {
            "reserved": int(figures["reserved"]),
            "signed": int(figures["signed"]),
            "count": int(figures["count"]),
            "as_of": figures["as_of"],
        }

    def mandate_page(
        self,
        f: MandateFilter,
        *,
        now: datetime,
        after: tuple[Any, str] | None,
        limit: int,
    ) -> MandatePage:
        _check_limit(limit)
        clauses, params = _mandate_where(f)
        params.update(_window_params(now))
        page_clauses, page_params = _keyset("sm.created_at", "sm.id", "desc", after, "time")
        query_params = {**params, **page_params, "limit": limit + 1}
        with self._engine.connect() as raw, _repeatable(raw) as conn, conn.begin():
            as_of = _as_of(conn)
            total = conn.execute(
                sa.text(f"SELECT COUNT(*) FROM spending_mandates sm{_where_sql(clauses)}"), params
            ).scalar_one()
            rows = [
                dict(r._mapping)
                for r in conn.execute(
                    sa.text(
                        f"SELECT {_MANDATE_COLUMNS}{_MANDATE_FROM}{_MANDATE_USAGE}"
                        f"{_where_sql(clauses + page_clauses)}{_order_sql('sm.created_at', 'sm.id', 'desc')}"
                        " LIMIT :limit"
                    ),
                    query_params,
                ).all()
            ]
        next_after = None
        if len(rows) > limit:
            rows = rows[:limit]
            next_after = (rows[-1]["created_at"], rows[-1]["id"])
        return MandatePage(rows=rows, next_after=next_after, total=int(total), as_of=as_of)

    def mandate_limits(
        self, mandate_id: str, now: datetime, *, max_purchase_atomic: int | None = None
    ) -> dict[str, Any] | None:
        params = {**_window_params(now), "mandate_id": mandate_id}
        day_start, day_end = day_bounds(now)
        with self._engine.connect() as raw, _repeatable(raw) as conn, conn.begin():
            as_of = _as_of(conn)
            mandate = conn.execute(
                sa.text(f"SELECT {_MANDATE_COLUMNS}{_MANDATE_FROM}{_MANDATE_USAGE} WHERE sm.id = :mandate_id"),
                params,
            ).first()
            if mandate is None:
                return None
            m = dict(mandate._mapping)
            allowance_row = conn.execute(
                sa.text("SELECT daily_atomic, monthly_atomic, frozen FROM wallet_allowances WHERE user_id = :u"),
                {"u": m["funding_user_id"]},
            ).first()
            allowance: dict[str, Any] | None = None
            if allowance_row is not None:
                used = _usage_by_user(conn, now, m["funding_user_id"]).get(
                    m["funding_user_id"],
                    {"today_settled": 0, "today_pending": 0, "month_settled": 0, "month_pending": 0},
                )
                frozen = bool(allowance_row.frozen)
                allowance = {
                    **dict(allowance_row._mapping),
                    **used,
                    "daily_remaining": 0
                    if frozen
                    else max(allowance_row.daily_atomic - used["today_settled"] - used["today_pending"], 0),
                    "monthly_remaining": 0
                    if frozen
                    else max(allowance_row.monthly_atomic - used["month_settled"] - used["month_pending"], 0),
                }
            merchants = conn.execute(
                sa.text(
                    "SELECT m.id AS merchant_id, m.origin, m.display_name, m.status, m.daily_atomic,"
                    " m.monthly_atomic, m.published_max_atomic,"
                    " COALESCE(SUM(p.amount_atomic) FILTER (WHERE p.state IN ('reserved', 'signed')"
                    " OR (p.reserved_at >= :ds AND p.reserved_at < :de)), 0)"
                    " AS today_used,"
                    " COALESCE(SUM(p.amount_atomic), 0) AS month_used"
                    " FROM merchants m LEFT JOIN wallet_purchases p ON p.merchant_id = m.id"
                    " AND (p.state IN ('reserved', 'signed')"
                    " OR (p.state = 'settled' AND p.reserved_at >= :ms AND p.reserved_at < :me))"
                    " WHERE m.status = 'blocked' OR m.published_max_atomic IS NOT NULL"
                    " OR (m.status = 'promoted' AND (m.daily_atomic IS NOT NULL OR m.monthly_atomic IS NOT NULL))"
                    " GROUP BY m.id ORDER BY m.origin, m.id"
                ),
                {**params, "ds": day_start, "de": day_end},
            ).all()
            ledger_balance, _ = _ledger_figures(conn, m["wallet_id"])
            pending = _pending_figures(conn, m["wallet_id"], now)["pending"]
            wallet_status = conn.execute(
                sa.text("SELECT status FROM wallets WHERE id = :w"), {"w": m["wallet_id"]}
            ).scalar_one_or_none()
        blocks: list[str] = []
        if m["effective_status"] != "active":
            blocks.append("mandate_not_active")
        if allowance is None:
            blocks.append("no_allowance")
        elif allowance["frozen"]:
            blocks.append("user_frozen")
        if wallet_status != "active":
            blocks.append("wallet_not_active")
        return {
            "as_of": as_of,
            "blocks": blocks,
            "instance_ceiling_atomic": max_purchase_atomic,
            "mandate": m,
            "allowance": allowance,
            "merchant_limits": [dict(r._mapping) for r in merchants],
            "wallet": {
                "id": m["wallet_id"],
                "status": wallet_status,
                "ledger_balance": ledger_balance,
                "pending": pending,
                "available": None if ledger_balance is None else ledger_balance - pending,
            },
        }

    def allowance_usage(self, now: datetime) -> dict[str, dict[str, int]]:
        with self._engine.connect() as conn:
            return _usage_by_user(conn, now)

    def overdue_signed(self, wallet_id: str, older_than: datetime) -> dict[str, Any]:
        _aware(older_than, "older_than")
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT COUNT(*) AS count, COALESCE(SUM(amount_atomic), 0) AS amount,"
                    " MIN(COALESCE(signed_at, reserved_at)) AS oldest_at FROM wallet_purchases"
                    f" WHERE wallet_id IN {_generations()} AND state = 'signed'"
                    " AND COALESCE(signed_at, reserved_at) < :cutoff"
                ),
                {"w": wallet_id, "cutoff": older_than},
            ).one()
        return {"count": int(row._mapping["count"]), "amount": int(row.amount), "oldest_at": row.oldest_at}

    def unexplained_since(self, wallet_id: str, since: datetime) -> dict[str, Any]:
        _aware(since, "since")
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT COUNT(*) AS count, COALESCE(-SUM(amount_atomic), 0) AS amount,"
                    " MAX(occurred_at) AS latest_at FROM wallet_journal"
                    f" WHERE account IN {_generation_accounts()} AND kind = 'outflow_unexplained'"
                    " AND occurred_at >= :since"
                ),
                {"w": wallet_id, "since": since},
            ).one()
        return {"count": int(row._mapping["count"]), "amount": int(row.amount), "latest_at": row.latest_at}

    def merchant_counts(self) -> dict[str, dict[str, int]]:
        with self._engine.connect() as conn:
            return _merchant_counts(conn)

    def daily_spend(self, wallet_id: str, since: date, until: date, basis: SpendBasis) -> DailySpend:
        _day_range(since, until)
        if basis not in get_args(SpendBasis):
            raise InvalidFinanceQuery(f"unknown spend basis: {basis}")
        sql = _RESERVATION_DAILY if basis == "reservation" else _CHAIN_DAILY
        with self._engine.connect() as raw, _repeatable(raw) as conn, conn.begin():
            as_of = _as_of(conn)
            rows = conn.execute(sa.text(sql), {"w": wallet_id, "since": since, "until": until}).all()
        return DailySpend(
            as_of=as_of,
            days=[(r.day, int(r.settled), int(r.pending), int(r.recorded)) for r in rows],
        )

    def top_spend(self, wallet_id: str, dimension: TopDimension, since: date, until: date, limit: int) -> TopSpend:
        _day_range(since, until)
        key = _TOP_KEYS.get(dimension)
        if key is None:
            raise InvalidFinanceQuery(f"unknown dimension: {dimension}")
        if limit < 1 or limit > MAX_TOP:
            raise InvalidFinanceQuery(f"limit must be between 1 and {MAX_TOP}")
        columns, join = _TOP_REFS[dimension]
        sql = (
            f"SELECT t.key, t.settled, t.pending, t.purchase_count, {columns} FROM ("
            f"SELECT {key} AS key,"
            " COALESCE(SUM(p.amount_atomic) FILTER (WHERE p.state = 'settled'), 0) AS settled,"
            f" COALESCE(SUM(p.amount_atomic) FILTER (WHERE p.state IN {_PENDING_STATES}), 0) AS pending,"
            " COUNT(*) AS purchase_count"
            f" FROM wallet_purchases p WHERE p.wallet_id IN {_generations()} AND {key} IS NOT NULL"
            f" AND p.state IN ('settled', 'reserved', 'signed')"
            " AND p.reserved_at >= :since_at AND p.reserved_at < :until_at"
            f" GROUP BY {key}) t{join}"
            " ORDER BY t.settled DESC, t.pending DESC, t.key ASC LIMIT :limit"
        )
        with self._engine.connect() as raw, _repeatable(raw) as conn, conn.begin():
            as_of = _as_of(conn)
            rows = conn.execute(
                sa.text(sql),
                {"w": wallet_id, "since_at": _utc_start(since), "until_at": _utc_start(until), "limit": limit},
            ).all()
        return TopSpend(as_of=as_of, rows=[dict(r._mapping) for r in rows])

    def search_agents(self, q: str, limit: int) -> list[dict[str, Any]]:
        _check_limit(limit)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT ids.id, ag.name, (ag.id IS NOT NULL AND ag.deleted_at IS NULL) AS exists FROM ("
                    " SELECT agent_id AS id FROM wallet_purchases WHERE agent_id IS NOT NULL"
                    " UNION SELECT agent_id FROM spending_mandates WHERE agent_id IS NOT NULL) ids"
                    " LEFT JOIN agents ag ON ag.id = ids.id"
                    " WHERE :q = '' OR ids.id ILIKE :like OR ag.name ILIKE :like"
                    " ORDER BY ag.name NULLS LAST, ids.id LIMIT :limit"
                ),
                {"q": q, "like": _like(q), "limit": limit},
            ).all()
        return [dict(r._mapping) for r in rows]

    def merchant_directory(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _merchant_directory_rows(conn)

    def merchant_snapshot(self, now: datetime) -> MerchantSnapshot:
        _aware(now, "now")
        with self._engine.connect() as raw, _repeatable(raw) as conn, conn.begin():
            as_of = _as_of(conn)
            rows = _merchant_directory_rows(conn)
            totals = merchant_totals_in(conn, now)
            counts = _merchant_counts(conn)
        return MerchantSnapshot(as_of=as_of, rows=rows, totals=totals, counts=counts)
