from __future__ import annotations

import base64
import json
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from app.instance_config import get_value
from src.models.wallet_access import UNPAID_FAILURE_REASONS
from src.repositories import system_secrets_repo
from src.term_search import all_terms

if TYPE_CHECKING:
    from src.wallet.control_audit import ControlAudit

CREDENTIAL_SECRET_PREFIX = "wallet_access/credential/"
RECOVERY_SECRET_PREFIX = "wallet_access/recovery/"

_ACCESS_SELECT = (
    "SELECT a.*, COALESCE((SELECT array_agg(g.group_id ORDER BY g.group_id) FROM purchased_access_groups g"
    " WHERE g.access_id = a.id), ARRAY[]::text[]) AS group_ids FROM purchased_access a"
)
_SERVICE_SEARCH_FIELDS = (
    "a.adapter",
    "(SELECT n.name FROM unnest(CAST(:service_keys AS text[]), CAST(:service_names AS text[])) AS n(key, name)"
    " WHERE n.key = a.adapter)",
)
_PEOPLE_SEARCH_FIELDS = (
    "(SELECT ag.name FROM agents ag WHERE ag.id = a.buying_agent_id)",
    "(SELECT string_agg(concat_ws(' ', u.name, u.email), ' ') FROM users u WHERE u.id = a.manager_user_id"
    " OR u.id IN (SELECT pc.payer_user_id FROM access_credentials pc WHERE pc.access_id = a.id))",
)


def _access_search(q: str | None, search_people: bool) -> tuple[list[str], dict[str, Any]]:
    from src.wallet.access_adapters import ADAPTERS

    fields = _SERVICE_SEARCH_FIELDS + (_PEOPLE_SEARCH_FIELDS if search_people else ())
    clauses, params = all_terms(fields, q)
    if not clauses:
        return [], {}
    return clauses, {
        **params,
        "service_keys": list(ADAPTERS),
        "service_names": [adapter.display_name for adapter in ADAPTERS.values()],
    }


_LOCKED_CREDENTIAL = (
    "SELECT c.*, a.status AS access_status FROM access_credentials c"
    " JOIN purchased_access a ON a.id = c.access_id WHERE c.id = :id FOR UPDATE OF a, c"
)
_USAGE_FIELDS = frozenset(
    {
        "access_id",
        "credential_id",
        "purchase_id",
        "mcp_source_id",
        "tool",
        "caller_user_id",
        "agent_id",
        "funding_user_id",
        "session_id",
        "turn_id",
        "credential_kind",
        "reported_transport",
        "authorization_basis",
    }
)
_CLEANABLE_CREDENTIAL = (
    "cleanup_after <= :now AND credential_cleaned_at IS NULL AND (scrub_until IS NULL OR scrub_until <= :now)"
    " AND NOT (status IN ('active', 'superseded') AND COALESCE(expires_at > :now, false))"
)
_ORPHAN_SECRET = (
    "s.updated_at < :older AND ((position(:cred IN s.name) = 1 AND NOT EXISTS (SELECT 1 FROM access_credentials c"
    " WHERE c.id = substr(s.name, :cred_len + 1))) OR (position(:rec IN s.name) = 1 AND NOT EXISTS"
    " (SELECT 1 FROM access_credentials c WHERE c.id = substr(s.name, :rec_len + 1))))"
)
_USAGE_OUTCOMES = ("ok", "denied", "upstream_error", "timeout", "cancelled", "unknown")
_SUMMARY_KEYS = {
    "user": "u.caller_user_id",
    "agent": "u.agent_id",
    "access": "u.access_id",
    "tool": "u.tool",
    "group": "g.key",
}
_GROUP_EXPANSION = (
    " LEFT JOIN LATERAL jsonb_array_elements_text(COALESCE(u.authorization_basis -> 'group_ids', '[]'::jsonb))"
    " AS g(key) ON TRUE"
)


class OperationConflict(Exception):
    pass


class AccessRevokedError(Exception):
    pass


class AccessNotFound(Exception):
    pass


class RenewalInFlight(Exception):
    pass


class OperationLost(Exception):
    pass


@dataclass(frozen=True)
class SharingResult:
    ok: bool
    refusal: str | None
    share_everyone: bool
    group_ids: frozenset[str]
    locked: bool


def credential_secret_name(credential_id: str) -> str:
    return f"{CREDENTIAL_SECRET_PREFIX}{credential_id}"


def recovery_secret_name(credential_id: str) -> str:
    return f"{RECOVERY_SECRET_PREFIX}{credential_id}"


def _orphan_params(older_than: datetime) -> dict[str, Any]:
    return {
        "older": older_than,
        "cred": CREDENTIAL_SECRET_PREFIX,
        "cred_len": len(CREDENTIAL_SECRET_PREFIX),
        "rec": RECOVERY_SECRET_PREFIX,
        "rec_len": len(RECOVERY_SECRET_PREFIX),
    }


def _new_id() -> str:
    return uuid.uuid4().hex


def _now() -> datetime:
    return datetime.now(UTC)


def _row(row: Any) -> dict[str, Any] | None:
    return dict(row._mapping) if row is not None else None


def _control_row(conn: Connection, access_id: str) -> dict[str, Any] | None:
    return _row(
        conn.execute(
            sa.text(
                "SELECT id, status, revoked_by, revoked_at, revoked_reason FROM purchased_access"
                " WHERE id = :id FOR UPDATE"
            ),
            {"id": access_id},
        ).first()
    )


def _sharing_state(conn: Connection, access_id: str) -> dict[str, Any] | None:
    access = conn.execute(
        sa.text(
            "SELECT id, share_everyone, sharing_locked_by, sharing_locked_at FROM purchased_access"
            " WHERE id = :id FOR UPDATE"
        ),
        {"id": access_id},
    ).first()
    if access is None:
        return None
    groups = sorted(
        r.group_id
        for r in conn.execute(
            sa.text("SELECT group_id FROM purchased_access_groups WHERE access_id = :id"), {"id": access_id}
        )
    )
    return {**dict(access._mapping), "group_ids": groups}


def _rows(rows: Iterable[Any]) -> list[dict[str, Any]]:
    return [dict(r._mapping) for r in rows]


def _is_2xx(status: int | None) -> bool:
    return status is not None and 200 <= status <= 299


def _constraint(exc: IntegrityError) -> str | None:
    return getattr(getattr(exc.orig, "diag", None), "constraint_name", None)


def _write_secret(conn: Connection, name: str, value: str) -> None:
    system_secrets_repo().upsert(name, value, conn=conn)


def _has_active(conn: Connection, access_id: str) -> bool:
    return (
        conn.execute(
            sa.text("SELECT 1 FROM access_credentials WHERE access_id = :a AND status = 'active'"),
            {"a": access_id},
        ).first()
        is not None
    )


def _has_other_pending(conn: Connection, access_id: str, credential_id: str) -> bool:
    return (
        conn.execute(
            sa.text("SELECT 1 FROM access_credentials WHERE access_id = :a AND status = 'pending' AND id <> :id"),
            {"a": access_id, "id": credential_id},
        ).first()
        is not None
    )


def _replaces_copy(kept: int | None, status: int) -> bool:
    return kept is None or (not _is_2xx(kept) and _is_2xx(status))


def _keeps_paid_copy(row: Any, status: int) -> bool:
    return (
        row is not None and row.status in ("pending", "failed") and _is_2xx(status) and not _is_2xx(row.recovery_status)
    )


def _fenced(row: Any, operation_token: str) -> bool:
    return row is not None and row.status == "pending" and row.operation_token == operation_token


class WalletAccessPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def _existing_operation(
        self, spent_by_user_id: str, idempotency_key: str, fingerprint: str
    ) -> dict[str, Any] | None:
        existing = self.credential_by_key(spent_by_user_id, idempotency_key)
        if existing is None:
            return None
        if existing["fingerprint"] != fingerprint:
            raise OperationConflict()
        return {k: v for k, v in existing.items() if k != "operation_token"}

    def open_operation(
        self,
        *,
        adapter: str,
        buying_agent_id: str,
        manager_user_id: str,
        idempotency_key: str,
        fingerprint: str,
        amount_atomic: int,
        share_everyone: bool,
        group_ids: Iterable[str],
        renew_access_id: str | None,
        lease_s: int,
        lifetime: timedelta,
        payer_user_id: str | None = None,
        spent_by_user_id: str | None = None,
        mandate_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        spender = spent_by_user_id or manager_user_id
        existing = self._existing_operation(spender, idempotency_key, fingerprint)
        if existing is not None:
            return existing, False
        try:
            return self._open_new(
                adapter=adapter,
                buying_agent_id=buying_agent_id,
                manager_user_id=manager_user_id,
                payer_user_id=payer_user_id or manager_user_id,
                spent_by_user_id=spender,
                idempotency_key=idempotency_key,
                fingerprint=fingerprint,
                amount_atomic=amount_atomic,
                share_everyone=share_everyone,
                group_ids=group_ids,
                renew_access_id=renew_access_id,
                lease_s=lease_s,
                lifetime=lifetime,
                mandate_id=mandate_id,
            )
        except RenewalInFlight:
            raced = self._existing_operation(spender, idempotency_key, fingerprint)
            if raced is not None:
                return raced, False
            raise

    def _open_new(
        self,
        *,
        adapter: str,
        buying_agent_id: str,
        manager_user_id: str,
        payer_user_id: str,
        spent_by_user_id: str,
        idempotency_key: str,
        fingerprint: str,
        amount_atomic: int,
        share_everyone: bool,
        group_ids: Iterable[str],
        renew_access_id: str | None,
        lease_s: int,
        lifetime: timedelta,
        mandate_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        try:
            with self._engine.begin() as conn:
                if renew_access_id is None:
                    access_id = self._insert_access(
                        conn, adapter, buying_agent_id, manager_user_id, share_everyone, group_ids
                    )
                    generation = 1
                else:
                    access_id = renew_access_id
                    generation = self._next_generation(conn, renew_access_id, adapter, manager_user_id)
                now = _now()
                created = conn.execute(
                    sa.text(
                        "INSERT INTO access_credentials (id, access_id, generation, payer_user_id, spent_by_user_id,"
                        " idempotency_key, fingerprint, amount_atomic, status, operation_token, operation_expires_at,"
                        " cleanup_after, mandate_id) VALUES (:id, :access, :generation, :payer, :spender, :key,"
                        " :fingerprint, :amount, 'pending', :token, :lease, :cleanup, :mandate) RETURNING *"
                    ),
                    {
                        "id": _new_id(),
                        "access": access_id,
                        "generation": generation,
                        "payer": payer_user_id,
                        "spender": spent_by_user_id,
                        "key": idempotency_key,
                        "fingerprint": fingerprint,
                        "amount": amount_atomic,
                        "token": _new_id(),
                        "lease": now + timedelta(seconds=lease_s),
                        "cleanup": now + lifetime + timedelta(days=1),
                        "mandate": mandate_id,
                    },
                ).one()
            return dict(created._mapping), True
        except IntegrityError as exc:
            name = _constraint(exc)
            if name == "uq_access_credentials_one_pending":
                raise RenewalInFlight() from exc
            if name == "uq_access_credentials_idempotency":
                raced = self._existing_operation(spent_by_user_id, idempotency_key, fingerprint)
                if raced is not None:
                    return raced, False
            raise

    def _insert_access(
        self,
        conn: Connection,
        adapter: str,
        buying_agent_id: str,
        manager_user_id: str,
        share_everyone: bool,
        group_ids: Iterable[str],
    ) -> str:
        access_id = _new_id()
        conn.execute(
            sa.text(
                "INSERT INTO purchased_access (id, adapter, buying_agent_id, manager_user_id, mcp_source_id,"
                " status, share_everyone) VALUES (:id, :adapter, :agent, :user, :source, 'provisioning', :everyone)"
            ),
            {
                "id": access_id,
                "adapter": adapter,
                "agent": buying_agent_id,
                "user": manager_user_id,
                "source": f"purchased-{access_id}",
                "everyone": share_everyone,
            },
        )
        self._add_groups(conn, access_id, frozenset(group_ids), manager_user_id)
        return access_id

    def _add_groups(self, conn: Connection, access_id: str, group_ids: frozenset[str], by: str) -> None:
        for group_id in sorted(group_ids):
            conn.execute(
                sa.text(
                    "INSERT INTO purchased_access_groups (access_id, group_id, added_by) VALUES (:a, :g, :by)"
                    " ON CONFLICT (access_id, group_id) DO NOTHING"
                ),
                {"a": access_id, "g": group_id, "by": by},
            )

    def _next_generation(self, conn: Connection, access_id: str, adapter: str, manager_user_id: str) -> int:
        access = conn.execute(
            sa.text("SELECT status, adapter, manager_user_id FROM purchased_access WHERE id = :id FOR UPDATE"),
            {"id": access_id},
        ).first()
        if access is None or access.adapter != adapter or access.manager_user_id != manager_user_id:
            raise AccessNotFound()
        if access.status == "revoked":
            raise AccessRevokedError()
        slots = conn.execute(
            sa.text(
                "SELECT COALESCE(MAX(generation), 0) AS top, BOOL_OR(status = 'pending') AS pending"
                " FROM access_credentials WHERE access_id = :id"
            ),
            {"id": access_id},
        ).one()
        if slots.pending:
            raise RenewalInFlight()
        return int(slots.top) + 1

    def _lock_credential(self, conn: Connection, credential_id: str) -> Any:
        return conn.execute(sa.text(_LOCKED_CREDENTIAL), {"id": credential_id}).first()

    def renew_lease(self, credential_id: str, token: str, lease_s: int) -> bool:
        with self._engine.begin() as conn:
            row = self._lock_credential(conn, credential_id)
            now = _now()
            if not _fenced(row, token) or row.operation_expires_at <= now:
                return False
            conn.execute(
                sa.text(
                    "UPDATE access_credentials SET operation_expires_at = :lease, updated_at = CURRENT_TIMESTAMP"
                    " WHERE id = :id"
                ),
                {"lease": now + timedelta(seconds=lease_s), "id": credential_id},
            )
        return True

    def claim_operation(
        self, credential_id: str, *, from_statuses: set[str], audit: ControlAudit | None = None
    ) -> str | None:
        lease_s = int(get_value("wallet", "access_operation_lease_seconds", default=120))
        with self._engine.begin() as conn:
            row = self._lock_credential(conn, credential_id)
            if row is None or row.access_status == "revoked" or row.status not in from_statuses:
                return None
            now = _now()
            if row.status == "pending" and row.operation_expires_at > now:
                return None
            if row.status not in ("pending", "failed"):
                return None
            if row.status == "failed" and _has_other_pending(conn, row.access_id, credential_id):
                return None
            token = _new_id()
            conn.execute(
                sa.text(
                    "UPDATE access_credentials SET status = 'pending', failure_reason = NULL, operation_token = :token,"
                    " operation_expires_at = :lease, updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"token": token, "lease": now + timedelta(seconds=lease_s), "id": credential_id},
            )
            access_status = row.access_status
            if row.access_status == "provisioning_failed":
                conn.execute(
                    sa.text(
                        "UPDATE purchased_access SET status = 'provisioning', updated_at = CURRENT_TIMESTAMP"
                        " WHERE id = :id"
                    ),
                    {"id": row.access_id},
                )
                access_status = "provisioning"
            if audit is not None:
                audit.write(
                    conn,
                    {"id": row.access_id, "status": row.access_status, "credential_status": row.status},
                    {"id": row.access_id, "status": access_status, "credential_status": "pending"},
                )
        return token

    def store_recovery(self, credential_id: str, operation_token: str, status: int, body: bytes) -> bool:
        retention = int(get_value("wallet", "access_recovery_retention_days", default=15))
        with self._engine.begin() as conn:
            row = self._lock_credential(conn, credential_id)
            fenced = _fenced(row, operation_token)
            stored = fenced and _replaces_copy(row.recovery_status, status)
            if not fenced and _keeps_paid_copy(row, status):
                stored = True
            if stored:
                copy = json.dumps({"status": status, "body_b64": base64.b64encode(body).decode("ascii")})
                _write_secret(conn, recovery_secret_name(credential_id), copy)
                conn.execute(
                    sa.text(
                        "UPDATE access_credentials SET recovery_status = :status, recovery_expires_at = :until,"
                        " updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                    ),
                    {"status": status, "until": _now() + timedelta(days=retention), "id": credential_id},
                )
        if not fenced:
            raise OperationLost()
        return stored

    def store_credential(self, credential_id: str, operation_token: str, token_value: str) -> bool:
        with self._engine.begin() as conn:
            row = self._lock_credential(conn, credential_id)
            if not _fenced(row, operation_token) or row.credential_stored:
                return False
            _write_secret(conn, credential_secret_name(credential_id), token_value)
            conn.execute(
                sa.text(
                    "UPDATE access_credentials SET credential_stored = true, updated_at = CURRENT_TIMESTAMP"
                    " WHERE id = :id"
                ),
                {"id": credential_id},
            )
        return True

    def activate_credential(
        self, credential_id: str, operation_token: str, expires_at: datetime, balance_atomic: int | None
    ) -> bool:
        scrub_s = int(get_value("wallet", "access_call_timeout_seconds", default=60))
        with self._engine.begin() as conn:
            row = self._lock_credential(conn, credential_id)
            if not _fenced(row, operation_token) or row.access_status == "revoked" or not row.credential_stored:
                return False
            active = conn.execute(
                sa.text(
                    "SELECT id, generation FROM access_credentials WHERE access_id = :a AND status = 'active'"
                    " FOR UPDATE"
                ),
                {"a": row.access_id},
            ).first()
            if active is not None and active.generation >= row.generation:
                return False
            now = _now()
            if active is not None:
                conn.execute(
                    sa.text(
                        "UPDATE access_credentials SET status = 'superseded', scrub_until = :scrub,"
                        " updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                    ),
                    {"scrub": now + timedelta(seconds=scrub_s), "id": active.id},
                )
            conn.execute(
                sa.text(
                    "UPDATE access_credentials SET status = 'active', operation_token = :token, activated_at = :now,"
                    " expires_at = :expires, balance_atomic = COALESCE(CAST(:balance AS bigint), balance_atomic),"
                    " balance_status = CASE WHEN CAST(:balance AS bigint) IS NULL THEN balance_status ELSE 'ok' END,"
                    " balance_observed_at = CASE WHEN CAST(:balance AS bigint) IS NULL THEN balance_observed_at ELSE :now END,"
                    " updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {
                    "token": _new_id(),
                    "now": now,
                    "expires": expires_at,
                    "balance": balance_atomic,
                    "id": credential_id,
                },
            )
            conn.execute(
                sa.text(
                    "UPDATE purchased_access SET status = 'active', expires_at = :expires,"
                    " updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"expires": expires_at, "id": row.access_id},
            )
        return True

    def fail_credential(
        self, credential_id: str, operation_token: str, reason: str, *, discard_recovery: bool = False
    ) -> bool:
        with self._engine.begin() as conn:
            row = self._lock_credential(conn, credential_id)
            if not _fenced(row, operation_token):
                return False
            if discard_recovery and row.recovery_status is not None:
                system_secrets_repo().delete(recovery_secret_name(credential_id), conn=conn)
                conn.execute(
                    sa.text(
                        "UPDATE access_credentials SET recovery_status = NULL, recovery_expires_at = NULL"
                        " WHERE id = :id"
                    ),
                    {"id": credential_id},
                )
            conn.execute(
                sa.text(
                    "UPDATE access_credentials SET status = 'failed', failure_reason = :reason,"
                    " operation_token = :token, updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"reason": reason, "token": _new_id(), "id": credential_id},
            )
            if reason in UNPAID_FAILURE_REASONS:
                conn.execute(
                    sa.text(
                        "UPDATE purchased_access SET status = 'failed', updated_at = CURRENT_TIMESTAMP"
                        " WHERE id = :id AND status = 'provisioning'"
                    ),
                    {"id": row.access_id},
                )
            elif row.access_status != "revoked" and not _has_active(conn, row.access_id):
                conn.execute(
                    sa.text(
                        "UPDATE purchased_access SET status = 'provisioning_failed', updated_at = CURRENT_TIMESTAMP"
                        " WHERE id = :id"
                    ),
                    {"id": row.access_id},
                )
        return True

    @contextmanager
    def access_lock(self, access_id: str) -> Iterator[Connection]:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT id FROM purchased_access WHERE id = :id FOR UPDATE"), {"id": access_id})
            yield conn

    def projection_state(self, access_id: str, *, conn: Connection) -> bool:
        return (
            conn.execute(
                sa.text(
                    "SELECT EXISTS (SELECT 1 FROM purchased_access a JOIN access_credentials c"
                    " ON c.access_id = a.id AND c.status = 'active' WHERE a.id = :id AND a.status = 'active'"
                    " AND a.revoked_at IS NULL AND a.expires_at > :now)"
                ),
                {"id": access_id, "now": _now()},
            ).scalar()
            is True
        )

    def active_projection_target(self, access_id: str, *, conn: Connection) -> dict[str, Any] | None:
        return _row(
            conn.execute(
                sa.text(
                    "SELECT id, projection_done, recovery_status FROM access_credentials"
                    " WHERE access_id = :a AND status = 'active'"
                ),
                {"a": access_id},
            ).first()
        )

    def set_projection_enabled(self, access_id: str, enabled: bool, *, conn: Connection) -> None:
        conn.execute(
            sa.text(
                "UPDATE purchased_access SET projection_enabled = :enabled, updated_at = CURRENT_TIMESTAMP"
                " WHERE id = :id"
            ),
            {"enabled": enabled, "id": access_id},
        )

    def mark_projection_done(self, credential_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE access_credentials SET projection_done = true, updated_at = CURRENT_TIMESTAMP"
                    " WHERE id = :id AND status = 'active'"
                ),
                {"id": credential_id},
            )

    def clear_recovery(self, credential_id: str) -> bool:
        with self._engine.begin() as conn:
            row = self._lock_credential(conn, credential_id)
            if row is None or row.recovery_status is None:
                return False
            retained = row.recovery_expires_at is None or row.recovery_expires_at > _now()
            if row.status in ("pending", "failed") and retained:
                return False
            system_secrets_repo().delete(recovery_secret_name(credential_id), conn=conn)
            conn.execute(
                sa.text(
                    "UPDATE access_credentials SET recovery_status = NULL, recovery_expires_at = NULL,"
                    " updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"id": credential_id},
            )
        return True

    def apply_sharing(
        self,
        access_id: str,
        *,
        spec_everyone: bool,
        spec_group_ids: Iterable[str],
        by: str,
        actor: Literal["manager", "finance"],
        lock: bool,
        reach_group_ids: frozenset[str] | None,
        audit: ControlAudit | None = None,
    ) -> SharingResult:
        if actor not in ("manager", "finance"):
            raise ValueError(actor)
        if lock and actor != "finance":
            raise ValueError("only finance may lock sharing")
        spec_groups = frozenset(spec_group_ids)
        with self._engine.begin() as conn:
            access = conn.execute(
                sa.text("SELECT * FROM purchased_access WHERE id = :id FOR UPDATE"), {"id": access_id}
            ).first()
            if access is None:
                return SharingResult(False, "access_not_found", False, frozenset(), False)
            current_groups = frozenset(
                r.group_id
                for r in conn.execute(
                    sa.text("SELECT group_id FROM purchased_access_groups WHERE access_id = :id"), {"id": access_id}
                )
            )
            locked = access.sharing_locked_by is not None
            refusal = _sharing_refusal(
                access, current_groups, spec_everyone, spec_groups, actor, locked, reach_group_ids
            )
            if refusal is not None:
                return SharingResult(False, refusal, access.share_everyone, current_groups, locked)
            before = {
                "id": access_id,
                "share_everyone": access.share_everyone,
                "group_ids": sorted(current_groups),
                "sharing_locked_by": access.sharing_locked_by,
                "sharing_locked_at": access.sharing_locked_at,
            }
            conn.execute(
                sa.text(
                    "UPDATE purchased_access SET share_everyone = :everyone,"
                    " sharing_locked_by = CASE WHEN :lock THEN :by ELSE sharing_locked_by END,"
                    " sharing_locked_at = CASE WHEN :lock THEN CURRENT_TIMESTAMP ELSE sharing_locked_at END,"
                    " updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"everyone": spec_everyone, "lock": lock, "by": by, "id": access_id},
            )
            for removed in sorted(current_groups - spec_groups):
                conn.execute(
                    sa.text("DELETE FROM purchased_access_groups WHERE access_id = :a AND group_id = :g"),
                    {"a": access_id, "g": removed},
                )
            self._add_groups(conn, access_id, spec_groups - current_groups, by)
            if audit is not None:
                audit.write(conn, before, _sharing_state(conn, access_id))
        return SharingResult(True, None, spec_everyone, spec_groups, locked or lock)

    def unlock_sharing(self, access_id: str, *, audit: ControlAudit | None = None) -> bool:
        with self._engine.begin() as conn:
            before = _sharing_state(conn, access_id) if audit is not None else None
            result = conn.execute(
                sa.text(
                    "UPDATE purchased_access SET sharing_locked_by = NULL, sharing_locked_at = NULL,"
                    " updated_at = CURRENT_TIMESTAMP WHERE id = :id AND sharing_locked_by IS NOT NULL"
                    " AND status <> 'revoked'"
                ),
                {"id": access_id},
            )
            if audit is not None and before is not None:
                audit.write(conn, before, _sharing_state(conn, access_id))
        return result.rowcount > 0

    def revoke(self, access_id: str, by: str, reason: str, *, audit: ControlAudit | None = None) -> bool:
        with self._engine.begin() as conn:
            before = _control_row(conn, access_id) if audit is not None else None
            result = conn.execute(
                sa.text(
                    "UPDATE purchased_access SET status = 'revoked', revoked_by = :by, revoked_at = CURRENT_TIMESTAMP,"
                    " revoked_reason = :reason, projection_enabled = false, updated_at = CURRENT_TIMESTAMP"
                    " WHERE id = :id AND status <> 'revoked'"
                ),
                {"by": by, "reason": reason, "id": access_id},
            )
            if result.rowcount > 0:
                conn.execute(
                    sa.text(
                        "UPDATE access_credentials SET status = 'failed', failure_reason = 'operation_lost',"
                        " operation_token = replace(gen_random_uuid()::text, '-', ''),"
                        " updated_at = CURRENT_TIMESTAMP WHERE access_id = :id AND status = 'pending'"
                    ),
                    {"id": access_id},
                )
            if audit is not None:
                audit.write(conn, before, _control_row(conn, access_id))
        return result.rowcount > 0

    def get_access(self, access_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text(f"{_ACCESS_SELECT} WHERE a.id = :id"), {"id": access_id}).first()
        return _row(row)

    def access_for_source(self, mcp_source_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(f"{_ACCESS_SELECT} WHERE a.mcp_source_id = :source"), {"source": mcp_source_id}
            ).first()
        return _row(row)

    def is_source_purchased(self, mcp_source_id: str) -> bool:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT 1 FROM purchased_access WHERE mcp_source_id = :source LIMIT 1"),
                {"source": mcp_source_id},
            ).first()
        return row is not None

    def purchased_source_ids(self) -> frozenset[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT mcp_source_id FROM purchased_access")).all()
        return frozenset(r.mcp_source_id for r in rows)

    def purchased_access_by_source(self) -> dict[str, str]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT mcp_source_id, id FROM purchased_access")).all()
        return {r.mcp_source_id: r.id for r in rows}

    def list_accesses(
        self,
        *,
        adapter: str | None = None,
        statuses: Iterable[str] | None = None,
        funding_user_id: str | None = None,
        newest_first: bool = False,
        limit: int | None = None,
        offset: int = 0,
        q: str | None = None,
        search_people: bool = False,
    ) -> list[dict[str, Any]]:
        clauses = ["TRUE"]
        params: dict[str, Any] = {"offset": offset}
        terms, term_params = _access_search(q, search_people)
        clauses += terms
        params |= term_params
        if adapter is not None:
            clauses.append("a.adapter = :adapter")
            params["adapter"] = adapter
        if statuses is not None:
            clauses.append("a.status = ANY(:statuses)")
            params["statuses"] = sorted(statuses)
        if funding_user_id is not None:
            clauses.append(
                "EXISTS (SELECT 1 FROM access_credentials pc WHERE pc.access_id = a.id AND pc.payer_user_id = :user)"
            )
            params["user"] = funding_user_id
        order = "a.created_at DESC, a.id DESC" if newest_first else "a.created_at, a.id"
        page = ""
        if limit is not None:
            page = " LIMIT :limit OFFSET :offset"
            params["limit"] = limit
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"{_ACCESS_SELECT} WHERE {' AND '.join(clauses)} ORDER BY {order}{page}"), params
            ).all()
        return _rows(rows)

    def credential_by_key(self, spent_by_user_id: str, idempotency_key: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT * FROM access_credentials WHERE spent_by_user_id = :user AND idempotency_key = :key"),
                {"user": spent_by_user_id, "key": idempotency_key},
            ).first()
        return _row(row)

    def credential(self, credential_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT * FROM access_credentials WHERE id = :id"), {"id": credential_id}
            ).first()
        return _row(row)

    def credentials(self, access_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT * FROM access_credentials WHERE access_id = :a ORDER BY generation"), {"a": access_id}
            ).all()
        return _rows(rows)

    def credentials_for(self, access_ids: Iterable[str]) -> list[dict[str, Any]]:
        ids = sorted(set(access_ids))
        if not ids:
            return []
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT * FROM access_credentials WHERE access_id = ANY(:ids) ORDER BY access_id, generation"),
                {"ids": ids},
            ).all()
        return _rows(rows)

    def active_credential(self, access_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT * FROM access_credentials WHERE access_id = :a AND status = 'active'"),
                {"a": access_id},
            ).first()
        return _row(row)

    def scrub_set(self, access_id: str, now: datetime) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id FROM access_credentials WHERE access_id = :a AND (status IN ('active', 'pending')"
                    " OR (status = 'superseded' AND scrub_until > :now)) ORDER BY generation"
                ),
                {"a": access_id, "now": now},
            ).all()
        return [credential_secret_name(r.id) for r in rows]

    def record_balance(self, credential_id: str, balance_atomic: int | None, observed_at: datetime) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE access_credentials SET balance_atomic = COALESCE(CAST(:balance AS bigint), balance_atomic),"
                    " balance_status = CASE WHEN CAST(:balance AS bigint) IS NULL THEN 'unknown' ELSE 'ok' END,"
                    " balance_observed_at = :observed, updated_at = CURRENT_TIMESTAMP"
                    " WHERE id = :id AND status IN ('active', 'superseded')"
                ),
                {"balance": balance_atomic, "observed": observed_at, "id": credential_id},
            )

    def _insert_usage(self, fields: dict[str, Any], **row: Any) -> str:
        unknown = set(fields) - _USAGE_FIELDS
        if unknown:
            raise ValueError(f"unknown usage fields: {sorted(unknown)}")
        values = {name: fields.get(name) for name in _USAGE_FIELDS}
        values["authorization_basis"] = json.dumps(fields.get("authorization_basis") or {})
        values.update(row)
        values["id"] = _new_id()
        columns = sorted(values)
        placeholders = ", ".join(
            "CAST(:authorization_basis AS jsonb)" if c == "authorization_basis" else f":{c}" for c in columns
        )
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(f"INSERT INTO access_usage ({', '.join(columns)}) VALUES ({placeholders})"),
                values,
            )
        return str(values["id"])

    def start_usage(self, **fields: Any) -> str:
        return self._insert_usage(fields, state="started", started_at=_now())

    def finish_usage(self, usage_id: str, outcome: str, error_code: str | None, finished_at: datetime) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE access_usage SET state = 'finished', outcome = :outcome, error_code = :code,"
                    " finished_at = :finished,"
                    " latency_ms = GREATEST(0, CAST(EXTRACT(EPOCH FROM (:finished - started_at)) * 1000 AS integer)),"
                    " updated_at = CURRENT_TIMESTAMP WHERE id = :id AND state = 'started'"
                ),
                {"outcome": outcome, "code": error_code, "finished": finished_at, "id": usage_id},
            )
        return result.rowcount > 0

    def record_denied(self, *, error_code: str | None = None, **fields: Any) -> str:
        now = _now()
        return self._insert_usage(
            fields,
            state="finished",
            outcome="denied",
            error_code=error_code,
            started_at=now,
            finished_at=now,
            latency_ms=0,
        )

    def mark_stale_usage_unknown(self, older_than: datetime) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE access_usage SET state = 'finished', outcome = 'unknown', finished_at = :now,"
                    " updated_at = CURRENT_TIMESTAMP WHERE state = 'started' AND started_at < :older"
                ),
                {"now": _now(), "older": older_than},
            )
        return int(result.rowcount)

    def usage_summary(
        self,
        *,
        access_id: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        group_by: Literal["user", "agent", "group", "access", "tool"],
        access_ids: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        key = _SUMMARY_KEYS[group_by]
        clauses = ["TRUE"]
        params: dict[str, Any] = {}
        if access_id is not None:
            clauses.append("u.access_id = :access")
            params["access"] = access_id
        if access_ids is not None:
            clauses.append("u.access_id = ANY(:access_ids)")
            params["access_ids"] = sorted(set(access_ids))
        if since is not None:
            clauses.append("u.started_at >= :since")
            params["since"] = since
        if until is not None:
            clauses.append("u.started_at < :until")
            params["until"] = until
        counts = ", ".join(f"COUNT(*) FILTER (WHERE u.outcome = '{o}') AS {o}" for o in _USAGE_OUTCOMES)
        expansion = _GROUP_EXPANSION if group_by == "group" else ""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {key} AS key, COUNT(*) AS total, COUNT(*) FILTER (WHERE u.state = 'started') AS started,"
                    f" {counts} FROM access_usage u{expansion} WHERE {' AND '.join(clauses)}"
                    " GROUP BY 1 ORDER BY 1"
                ),
                params,
            ).all()
        return _rows(rows)

    def expire_due(self, now: datetime) -> list[dict[str, Any]]:
        with self._engine.begin() as conn:
            rows = conn.execute(
                sa.text(
                    "UPDATE purchased_access SET status = 'expired', projection_enabled = false,"
                    " updated_at = CURRENT_TIMESTAMP WHERE status = 'active' AND expires_at <= :now RETURNING *"
                ),
                {"now": now},
            ).all()
        return _rows(rows)

    def expiring_between(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"{_ACCESS_SELECT} WHERE a.status = 'active' AND a.expires_at >= :start AND a.expires_at < :end"
                    " ORDER BY a.expires_at"
                ),
                {"start": start, "end": end},
            ).all()
        return _rows(rows)

    def stale_operations(self, now: datetime, *, limit: int = 25) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT c.* FROM access_credentials c JOIN purchased_access a ON a.id = c.access_id"
                    " WHERE a.status <> 'revoked' AND ((c.status = 'pending' AND c.operation_expires_at < :now)"
                    " OR (c.status = 'failed' AND c.failure_reason = 'delivery_unrecoverable'"
                    " AND c.recovery_status BETWEEN 200 AND 299))"
                    " ORDER BY c.operation_expires_at LIMIT :limit"
                ),
                {"now": now, "limit": limit},
            ).all()
        return _rows(rows)

    def cleanup_due(self, now: datetime, *, limit: int = 200) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM (SELECT id AS credential_id, access_id, 'credential' AS kind,"
                    " CAST(:cred_prefix AS text) || id AS name FROM access_credentials"
                    f" WHERE {_CLEANABLE_CREDENTIAL}"
                    " UNION ALL SELECT id, access_id, 'recovery', CAST(:rec_prefix AS text) || id FROM access_credentials"
                    " WHERE recovery_status IS NOT NULL AND recovery_expires_at <= :now) due"
                    " ORDER BY kind, credential_id LIMIT :limit"
                ),
                {
                    "now": now,
                    "cred_prefix": CREDENTIAL_SECRET_PREFIX,
                    "rec_prefix": RECOVERY_SECRET_PREFIX,
                    "limit": limit,
                },
            ).all()
        return _rows(rows)

    def clean_credential(self, credential_id: str, now: datetime) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(f"SELECT id FROM access_credentials WHERE id = :id AND {_CLEANABLE_CREDENTIAL} FOR UPDATE"),
                {"id": credential_id, "now": now},
            ).first()
            if row is None:
                return False
            system_secrets_repo().delete(credential_secret_name(credential_id), conn=conn)
            conn.execute(
                sa.text(
                    "UPDATE access_credentials SET credential_cleaned_at = CURRENT_TIMESTAMP,"
                    " updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"id": credential_id},
            )
        return True

    def mark_credential_cleaned(self, credential_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE access_credentials SET credential_cleaned_at = CURRENT_TIMESTAMP,"
                    " updated_at = CURRENT_TIMESTAMP WHERE id = :id AND credential_cleaned_at IS NULL"
                ),
                {"id": credential_id},
            )
        return result.rowcount > 0

    def balance_poll_due(self, older_than: datetime, *, limit: int = 25) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT c.*, a.adapter, a.manager_user_id AS access_manager_user_id FROM access_credentials c"
                    " JOIN purchased_access a ON a.id = c.access_id WHERE c.status = 'active' AND a.status = 'active'"
                    " AND c.credential_cleaned_at IS NULL"
                    " AND (c.balance_observed_at IS NULL OR c.balance_observed_at < :older)"
                    " ORDER BY c.balance_observed_at NULLS FIRST LIMIT :limit"
                ),
                {"older": older_than, "limit": limit},
            ).all()
        return _rows(rows)

    def stale_projections(self, *, limit: int = 200) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT a.id FROM purchased_access a LEFT JOIN mcp_sources s ON s.id = a.mcp_source_id"
                    " WHERE a.status <> 'active' AND (a.projection_enabled OR COALESCE(s.enabled, false))"
                    " ORDER BY a.id LIMIT :limit"
                ),
                {"limit": limit},
            ).all()
        return [r.id for r in rows]

    def recently_expired(self, since: datetime, *, limit: int = 200) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"{_ACCESS_SELECT} WHERE a.status = 'expired' AND a.expires_at >= :since"
                    " ORDER BY a.expires_at LIMIT :limit"
                ),
                {"since": since, "limit": limit},
            ).all()
        return _rows(rows)

    def orphan_secret_names(self, older_than: datetime, *, limit: int = 200) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT s.name FROM system_secrets s WHERE {_ORPHAN_SECRET} ORDER BY s.name LIMIT :limit"),
                {**_orphan_params(older_than), "limit": limit},
            ).all()
        return [r.name for r in rows]

    def delete_orphan_secret(self, name: str, older_than: datetime) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(f"DELETE FROM system_secrets s WHERE s.name = :name AND {_ORPHAN_SECRET}"),
                {**_orphan_params(older_than), "name": name},
            )
        return result.rowcount > 0

    def projection_pending(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM access_credentials WHERE status = 'active' AND projection_done = false"
                    " ORDER BY activated_at"
                )
            ).all()
        return _rows(rows)


def _sharing_refusal(
    access: Any,
    current_groups: frozenset[str],
    spec_everyone: bool,
    spec_groups: frozenset[str],
    actor: str,
    locked: bool,
    reach_group_ids: frozenset[str] | None,
) -> str | None:
    if access.status == "revoked":
        return "access_revoked"
    added = spec_groups - current_groups
    drops_everyone = access.share_everyone and not spec_everyone
    widening = (spec_everyone and not access.share_everyone) or (bool(added) and not drops_everyone)
    if actor == "finance":
        return "finance_can_only_narrow" if widening else None
    if widening and locked:
        return "sharing_locked"
    if reach_group_ids is not None and added - reach_group_ids:
        return "sharing_beyond_reach"
    return None
