from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.engine import Engine


@dataclass(frozen=True)
class TeamsAccount:
    tenant_id: str
    aad_object_id: str
    display_name: str | None


class TeamsBindingThrottled(Exception):
    pass


class TeamsIdentitiesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def user_id_for(self, tenant_id: str, aad_object_id: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT user_id FROM teams_identities WHERE tenant_id = :t AND aad_object_id = :a"),
                {"t": tenant_id, "a": aad_object_id},
            ).scalar()

    def account_for(self, user_id: str) -> TeamsAccount | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT tenant_id, aad_object_id, display_name FROM teams_identities WHERE user_id = :u"),
                    {"u": user_id},
                )
                .mappings()
                .first()
            )
        return TeamsAccount(**row) if row else None

    def issue_code(
        self,
        account: TeamsAccount,
        *,
        code_hash: str,
        ttl: timedelta,
        window: timedelta,
        max_per_window: int,
    ) -> None:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT window_started_at, issued_in_window FROM teams_binding_codes "
                        "WHERE tenant_id = :t AND aad_object_id = :a FOR UPDATE"
                    ),
                    {"t": account.tenant_id, "a": account.aad_object_id},
                )
                .mappings()
                .first()
            )
            window_started_at, issued = now, 1
            if row is not None and now - row["window_started_at"] < window:
                if row["issued_in_window"] >= max_per_window:
                    raise TeamsBindingThrottled(account.aad_object_id)
                window_started_at, issued = row["window_started_at"], row["issued_in_window"] + 1
            conn.execute(
                sa.text(
                    "INSERT INTO teams_binding_codes "
                    "(tenant_id, aad_object_id, code_hash, display_name, expires_at, window_started_at, issued_in_window) "
                    "VALUES (:t, :a, :h, :n, :e, :w, :i) "
                    "ON CONFLICT (tenant_id, aad_object_id) DO UPDATE SET code_hash = EXCLUDED.code_hash, "
                    "display_name = EXCLUDED.display_name, expires_at = EXCLUDED.expires_at, "
                    "window_started_at = EXCLUDED.window_started_at, issued_in_window = EXCLUDED.issued_in_window"
                ),
                {
                    "t": account.tenant_id,
                    "a": account.aad_object_id,
                    "h": code_hash,
                    "n": account.display_name,
                    "e": now + ttl,
                    "w": window_started_at,
                    "i": issued,
                },
            )

    def peek_code(self, code_hash: str) -> TeamsAccount | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT tenant_id, aad_object_id, display_name FROM teams_binding_codes "
                        "WHERE code_hash = :h AND expires_at > :now"
                    ),
                    {"h": code_hash, "now": datetime.now(UTC)},
                )
                .mappings()
                .first()
            )
        return TeamsAccount(**row) if row else None

    def redeem_code(self, code_hash: str, user_id: str) -> TeamsAccount | None:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE teams_binding_codes SET code_hash = :spent, expires_at = :now "
                        "WHERE code_hash = :h AND expires_at > :now "
                        "RETURNING tenant_id, aad_object_id, display_name"
                    ),
                    {"h": code_hash, "spent": f"spent:{code_hash}", "now": now},
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            account = TeamsAccount(**row)
            conn.execute(
                sa.text("DELETE FROM teams_identities WHERE (tenant_id = :t AND aad_object_id = :a) OR user_id = :u"),
                {"t": account.tenant_id, "a": account.aad_object_id, "u": user_id},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO teams_identities (user_id, tenant_id, aad_object_id, display_name, bound_at) "
                    "VALUES (:u, :t, :a, :n, :now)"
                ),
                {
                    "u": user_id,
                    "t": account.tenant_id,
                    "a": account.aad_object_id,
                    "n": account.display_name,
                    "now": now,
                },
            )
        return account

    def unbind(self, user_id: str) -> bool:
        with self._engine.begin() as conn:
            deleted = conn.execute(
                sa.text("DELETE FROM teams_identities WHERE user_id = :u RETURNING user_id"), {"u": user_id}
            ).scalar()
        return deleted is not None
