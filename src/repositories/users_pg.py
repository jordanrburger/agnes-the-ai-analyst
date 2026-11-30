"""Postgres-backed user repository.

Mirrors ``src/repositories/users.py``. Public surface matches; storage
is SQLAlchemy Core over the singleton engine from ``src.db_pg``.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

# The duplicate-group folding is shared with the DuckDB repo on purpose:
# both backends run the same SQL and the contract test asserts identical
# structure, so reimplementing the fold here would be two chances to drift.
from src.repositories.users import _DUPLICATE_SQL, SlackIdentityConflictError, _group_case_variants
from src.request_memo import memoized_repo_read


class UsersPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @memoized_repo_read("users")
    def get_by_id(self, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text("SELECT * FROM users WHERE id = :id"), {"id": user_id}).mappings().first()
        return dict(row) if row else None

    def get_by_ids(self, user_ids: list[str]) -> dict[str, str | None]:
        """Bulk map ``user_id → email`` for the given ids (PG sibling of the
        DuckDB ``get_by_ids``). Missing rows are absent; empty input → ``{}``."""
        ids = list(user_ids)
        if not ids:
            return {}
        stmt = sa.text("SELECT id, email FROM users WHERE id IN :ids").bindparams(sa.bindparam("ids", expanding=True))
        with self._engine.connect() as conn:
            rows = conn.execute(stmt, {"ids": ids}).all()
        return {r[0]: r[1] for r in rows}

    def get_info_by_ids(self, user_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Bulk map ``user_id → {'email', 'name', 'active'}`` for the given ids (PG sibling
        of the DuckDB ``get_info_by_ids``). Missing rows are absent; empty input
        → ``{}``. Wider sibling of ``get_by_ids`` (id → email only)."""
        ids = list(user_ids)
        if not ids:
            return {}
        stmt = sa.text("SELECT id, email, name, active FROM users WHERE id IN :ids").bindparams(
            sa.bindparam("ids", expanding=True)
        )
        with self._engine.connect() as conn:
            rows = conn.execute(stmt, {"ids": ids}).all()
        return {r[0]: {"email": r[1], "name": r[2], "active": r[3] is not False} for r in rows}

    def get_by_email(self, email: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text("SELECT * FROM users WHERE email = :email"), {"email": email}).mappings().first()
        return dict(row) if row else None

    def get_by_email_ci(self, email: str) -> dict[str, Any] | None:
        """PG sibling of the DuckDB ``get_by_email_ci`` — case-insensitive
        identity lookup, oldest row wins."""
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM users WHERE lower(email) = lower(:email) "
                        "ORDER BY created_at NULLS LAST, id LIMIT 1"
                    ),
                    {"email": email},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_by_email_ci(self, email: str) -> list[dict[str, Any]]:
        """PG sibling of the DuckDB ``list_by_email_ci`` — every row colliding
        on this address, oldest first."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM users WHERE lower(email) = lower(:email) ORDER BY created_at NULLS LAST, id"
                    ),
                    {"email": email},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def active_person_emails(self) -> list[str]:
        """PG sibling of the DuckDB ``active_person_emails`` — distinct
        normalized emails of the active accounts a person signs in as."""
        from src.service_accounts import SERVICE_ACCOUNT_KIND, SYSTEM_IDENTITY_EMAILS, SYSTEM_IDENTITY_KIND

        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT lower(btrim(email)) FROM users "
                    "WHERE email IS NOT NULL AND btrim(email) <> '' "
                    "AND deactivated_at IS NULL AND active IS NOT FALSE "
                    "AND COALESCE(kind, 'human') NOT IN (:service, :system) "
                    "AND lower(btrim(email)) <> ALL(:system_emails) "
                    "ORDER BY 1"
                ),
                {
                    "service": SERVICE_ACCOUNT_KIND,
                    "system": SYSTEM_IDENTITY_KIND,
                    "system_emails": list(SYSTEM_IDENTITY_EMAILS),
                },
            ).all()
        return [r[0] for r in rows]

    def list_by_emails_ci(self, emails: list[str]) -> list[dict[str, Any]]:
        """PG sibling of the DuckDB ``list_by_emails_ci`` — ``list_by_email_ci``
        for many addresses in one query, oldest first."""
        wanted = sorted({(e or "").strip().lower() for e in emails if e and e.strip()})
        if not wanted:
            return []
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM users WHERE lower(email) = ANY(:emails) ORDER BY created_at NULLS LAST, id"),
                    {"emails": wanted},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_case_variant_duplicates(self) -> list[dict[str, Any]]:
        """PG sibling of the DuckDB ``list_case_variant_duplicates`` — every
        address held by more than one account, grouped, oldest row first
        within each group. Shares both the SQL and the grouping helper with the
        DuckDB repo, so neither the projected columns (which deliberately
        exclude `password_hash` and the one-time-link tokens) nor the returned
        structure can drift between backends."""
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(_DUPLICATE_SQL)).mappings().all()
        return _group_case_variants(dict(r) for r in rows)

    def get_by_email_prefix(self, local_part: str) -> dict[str, Any] | None:
        """PG sibling of the DuckDB ``get_by_email_prefix``."""
        escaped = local_part.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM users WHERE email LIKE :prefix || '@%' ESCAPE '\\' "
                        "ORDER BY updated_at DESC NULLS LAST LIMIT 1"
                    ),
                    {"prefix": escaped},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def get_by_slack_user_id(self, slack_user_id: str) -> dict[str, Any] | None:
        """Resolve the account bound to a Slack ``user_id`` (NULL until the
        analyst redeems a /agnes verification code)."""
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM users WHERE slack_user_id = :sid"),
                    {"sid": slack_user_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def rebind_slack_user_id(self, id: str, slack_user_id: str) -> None:
        now = datetime.now(UTC)
        try:
            with self._engine.begin() as conn:
                conn.execute(
                    sa.text("SELECT id FROM users WHERE id = :id OR slack_user_id = :sid ORDER BY id FOR UPDATE"),
                    {"sid": slack_user_id, "id": id},
                )
                conn.execute(
                    sa.text(
                        "UPDATE users SET slack_user_id = NULL, updated_at = :now "
                        "WHERE slack_user_id = :sid AND id <> :id"
                    ),
                    {"sid": slack_user_id, "id": id, "now": now},
                )
                conn.execute(
                    sa.text("UPDATE users SET slack_user_id = :sid, updated_at = :now WHERE id = :id"),
                    {"sid": slack_user_id, "id": id, "now": now},
                )
        except sa.exc.IntegrityError as exc:
            raise SlackIdentityConflictError(slack_user_id) from exc

    def list_all(self) -> list[dict[str, Any]]:
        """Exhaustive enumeration of users (no pagination).

        Mirrors DuckDB UserRepository.list_all() — used by bootstrap paths
        that need the full set (auth router login, app/main.py admin
        promotion). API endpoint listings use list_paginated() instead.
        """
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT * FROM users ORDER BY email")).mappings().all()
        return [dict(r) for r in rows]

    def list_paginated(self, limit: int = 1000, offset: int = 0) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM users ORDER BY email LIMIT :limit OFFSET :offset"),
                    {"limit": limit, "offset": offset},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def search_recent(
        self,
        limit: int = 10,
        search: str | None = None,
        group_id: str | None = None,
        active: bool | None = None,
    ) -> list[dict[str, Any]]:
        """The N most recently registered users (``created_at`` DESC),
        optionally narrowed by ``search`` (email OR name; case and accent
        insensitive, every term must match, any order), ``group_id``
        membership and ``active`` state, all before ``limit``. Mirrors DuckDB
        ``UserRepository.search_recent``."""
        from src.repositories.users import filter_people
        from src.service_accounts import SYSTEM_IDENTITY_KIND

        # A service account belongs here — the picker is how an admin grants
        # it anything (issue #1534). A seeded system identity does not: it is
        # plumbing, and adding it to a group is only ever a mistake (#2256).
        clauses: list[str] = ["u.kind IS DISTINCT FROM :system_kind"]
        params: dict[str, Any] = {"limit": limit, "system_kind": SYSTEM_IDENTITY_KIND}
        if active is not None:
            clauses.append("COALESCE(u.active, TRUE) = :active")
            params["active"] = active
        if group_id:
            clauses.append(
                "EXISTS (SELECT 1 FROM user_group_members m WHERE m.user_id = u.id AND m.group_id = :group_id)"
            )
            params["group_id"] = group_id
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        order = "ORDER BY u.created_at DESC NULLS LAST, u.email"
        with self._engine.connect() as conn:
            if search:
                narrow = conn.execute(sa.text(f"SELECT u.id, u.name, u.email FROM users u{where} {order}"), params)
                ids = [row["id"] for row in filter_people([dict(r) for r in narrow.mappings()], search)[:limit]]
                if not ids:
                    return []
                full = conn.execute(
                    sa.text("SELECT u.* FROM users u WHERE u.id IN :ids").bindparams(
                        sa.bindparam("ids", expanding=True)
                    ),
                    {"ids": ids},
                )
                by_id = {r["id"]: dict(r) for r in full.mappings()}
                return [by_id[i] for i in ids if i in by_id]
            rows = (
                conn.execute(sa.text(f"SELECT u.* FROM users u{where} {order} LIMIT :limit"), params).mappings().all()
            )
        return [dict(r) for r in rows]

    def search_people(self, q: str, *, exclude_user_id: str, limit: int = 10) -> list[dict[str, Any]]:
        """Type-ahead search for the artifact sharing "Add person" picker
        (spec §1 "People search") -- a literal substring match on name or
        email, restricted to active HUMAN accounts (``kind`` ``human``, a
        NULL counting as human) -- exactly what ``_resolve_share_users`` in
        ``app/api/sharing.py`` accepts as a grantee, so the picker never
        offers someone the save then refuses -- with the caller excluded
        before ``LIMIT``.

        PG-only: the exclusion depends on ``kind``, a PG-only column (A3
        ratchet -- see ``artifact_audience`` above for the same reasoning).
        The match is escaped so a caller's ``%``/``_`` search for a literal
        character in someone's name or email, not a SQL wildcard.
        """
        from src.service_accounts import HUMAN_KIND

        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        sql = """
            SELECT id, email, name
              FROM users
             WHERE active
               AND COALESCE(kind, :human_kind) = :human_kind
               AND id != :exclude_id
               AND (email ILIKE :pattern ESCAPE '\\' OR name ILIKE :pattern ESCAPE '\\')
             ORDER BY email
             LIMIT :limit
        """
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(sql),
                    {
                        "human_kind": HUMAN_KIND,
                        "exclude_id": exclude_user_id,
                        "pattern": pattern,
                        "limit": limit,
                    },
                )
                .mappings()
                .all()
            )
        return [{"user_id": r["id"], "email": r["email"], "name": r["name"]} for r in rows]

    def count_all(self) -> int:
        with self._engine.connect() as conn:
            return conn.execute(sa.text("SELECT COUNT(*) FROM users")).scalar() or 0

    def count_people(self) -> int:
        """Accounts a person signs in as — the size of the everyone audience.

        NOT ``count_all``: that counts service accounts and the identities
        Agnes seeds for itself, neither of which an everyone-scoped grant
        reaches (issue #2256). The Access page prints this number next to
        "Everyone", so counting a CI token as a colleague makes the page
        lie about the reach of a share.
        """
        from src.service_accounts import HUMAN_KIND

        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text("SELECT COUNT(*) FROM users WHERE kind = :k"),
                    {"k": HUMAN_KIND},
                ).scalar()
                or 0
            )

    def any_password_holder(self, exclude_email: str | None = None) -> bool:
        """PG sibling of the DuckDB ``any_password_holder`` — a
        ``SELECT 1 … LIMIT 1`` existence probe for a usable password holder,
        with the same predicate (NULL/empty hash never counts; ``IS DISTINCT
        FROM`` keeps a NULL email counted when an exclusion is given). Backs
        the zero-door email rescue's hot unauthenticated path, which must not
        enumerate the users table."""
        sql = "SELECT 1 FROM users WHERE password_hash IS NOT NULL AND password_hash <> ''"
        params: dict[str, Any] = {}
        if exclude_email is not None:
            sql += " AND email IS DISTINCT FROM :exclude_email"
            params["exclude_email"] = exclude_email
        sql += " LIMIT 1"
        with self._engine.connect() as conn:
            return conn.execute(sa.text(sql), params).first() is not None

    def create(
        self,
        id: str,
        email: str,
        name: str,
        password_hash: str | None = None,
        must_change_password: bool = False,
    ) -> None:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO users (id, email, name, password_hash, must_change_password, created_at, updated_at)
                       VALUES (:id, :email, :name, :password_hash, :must_change_password, :created_at, :updated_at)"""
                ),
                {
                    "id": id,
                    "email": email,
                    "name": name,
                    "password_hash": password_hash,
                    "must_change_password": must_change_password,
                    "created_at": now,
                    "updated_at": now,
                },
            )

    def update(self, id: str, **kwargs) -> None:
        allowed = {
            "email",
            "name",
            "password_hash",
            "setup_token",
            "setup_token_created",
            "reset_token",
            "reset_token_created",
            "admin_reset_token",
            "admin_reset_token_created",
            "active",
            "deactivated_at",
            "deactivated_by",
            "onboarded",
            "last_pull_at",
            "slack_user_id",
            "must_change_password",
        }
        updates = {k: v for k, v in kwargs.items() if k in allowed}
        if not updates:
            return
        updates["updated_at"] = datetime.now(UTC)
        set_clause = ", ".join(f"{k} = :{k}" for k in updates)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(f"UPDATE users SET {set_clause} WHERE id = :user_id"),
                {**updates, "user_id": id},
            )
            if updates.get("active") is False or updates.get("deactivated_at") is not None:
                from src.repositories.artifact_data_approvals_pg import lapse_for_account_in, lapse_for_person_in

                lapse_for_person_in(conn, id)
                lapse_for_account_in(conn, id)

    def consume_reset_token(self, *, email: str, token: str, cutoff, consume_id: str) -> str | None:
        """Atomically consume a password-reset token (PG sibling of the DuckDB
        method). UPDATE + verifying SELECT run in one transaction; returns the
        id of the stamped row, or ``None`` when this call did not win."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE users SET reset_token = :cid, reset_token_created = NULL "
                    "WHERE lower(email) = lower(:email) AND reset_token = :token "
                    "AND reset_token_created IS NOT NULL AND reset_token_created >= :cutoff "
                    "AND active = TRUE"
                ),
                {"cid": consume_id, "email": email, "token": token, "cutoff": cutoff},
            )
            row = conn.execute(
                sa.text("SELECT id FROM users WHERE lower(email) = lower(:email) AND reset_token = :cid"),
                {"email": email, "cid": consume_id},
            ).fetchone()
        return row[0] if row else None

    def issue_admin_reset_token(self, user_id: str, token: str, created: datetime) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE users SET admin_reset_token = :token, admin_reset_token_created = :created, "
                    "reset_token = NULL, reset_token_created = NULL, updated_at = :now WHERE id = :user_id"
                ),
                {"token": token, "created": created, "now": datetime.now(UTC), "user_id": user_id},
            )

    def consume_password_reset_token(self, *, email: str, token: str, cutoff, consume_id: str) -> str | None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE users SET reset_token = :cid, reset_token_created = NULL, "
                    "admin_reset_token = NULL, admin_reset_token_created = NULL "
                    "WHERE lower(email) = lower(:email) AND active = TRUE AND ("
                    "(reset_token = :token AND reset_token_created IS NOT NULL "
                    "AND reset_token_created >= :cutoff) OR "
                    "(admin_reset_token = :token AND admin_reset_token_created IS NOT NULL "
                    "AND admin_reset_token_created >= :cutoff))"
                ),
                {"cid": consume_id, "email": email, "token": token, "cutoff": cutoff},
            )
            row = conn.execute(
                sa.text("SELECT id FROM users WHERE lower(email) = lower(:email) AND reset_token = :cid"),
                {"email": email, "cid": consume_id},
            ).fetchone()
        return row[0] if row else None

    def consume_setup_token(
        self, *, email: str, token: str, cutoff, password_hash: str, name: str | None = None
    ) -> str | None:
        name_clause = ", name = :name" if name else ""
        params = {
            "ph": password_hash,
            "now": datetime.now(UTC),
            "email": email,
            "token": token,
            "cutoff": cutoff,
        }
        if name:
            params["name"] = name
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE users SET password_hash = :ph, setup_token = NULL, setup_token_created = NULL, "
                    f"must_change_password = FALSE, updated_at = :now{name_clause} "
                    "WHERE lower(email) = lower(:email) AND setup_token = :token "
                    "AND setup_token_created IS NOT NULL AND setup_token_created >= :cutoff "
                    "AND active = TRUE RETURNING id"
                ),
                params,
            ).fetchone()
        return row[0] if row else None

    def count_admins(self, active_only: bool = True) -> int:
        sql = """
            SELECT COUNT(DISTINCT u.id)
            FROM users u
            JOIN user_group_members m ON m.user_id = u.id
            JOIN user_groups g ON g.id = m.group_id
            WHERE g.name = 'Admin'
        """
        if active_only:
            sql += " AND COALESCE(u.active, TRUE) = TRUE"
        with self._engine.connect() as conn:
            return conn.execute(sa.text(sql)).scalar() or 0

    def update_display_name(self, user_id: str, name: str) -> None:
        """Persist a user-supplied display name for *user_id* (PG sibling of the
        DuckDB method). Only ``users.name`` and ``updated_at`` are touched.

        Google OAuth only sets ``name`` at account creation, not on subsequent
        logins, so calling this method does not risk being overwritten by a
        future sign-in or group-sync run.
        """
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE users SET name = :name, updated_at = :now WHERE id = :user_id"),
                {"name": name, "now": now, "user_id": user_id},
            )

    def revoke_sessions(self, user_id: str) -> None:
        """Bump the ``session_revoked_before`` floor to now (issue #1676).

        Called by ``POST /auth/logout`` — every ``typ="session"`` JWT for
        this user whose ``iat`` predates this write is refused by
        ``app.auth.pat_resolver.resolve_token_to_user`` on its next use, even
        though its signature and ``exp`` are both still valid. Deliberately
        per-USER (every live session for the account), not per-``jti``: the
        resolver already loads the user row on every authenticated request
        to check ``active``, so comparing against a column on that same row
        costs no additional query — the DuckDB sibling has no such column
        (PG-only, A3 ratchet) and is a documented no-op."""
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE users SET session_revoked_before = :now, updated_at = :now WHERE id = :user_id"),
                {"now": now, "user_id": user_id},
            )

    def delete(self, user_id: str) -> None:
        from src.repositories.copilot_background_runs_pg import scrub_bindings_on

        with self._engine.begin() as conn:
            scrub_bindings_on(conn, actor_id=user_id)
            from src.repositories.artifact_access_ends_pg import ArtifactAccessEndsPgRepository

            ArtifactAccessEndsPgRepository(self._engine).delete_target_in(conn, "user", user_id)
            from src.repositories.artifact_reader_drafts_pg import ArtifactReaderDraftsPgRepository

            conn.execute(
                sa.text("DELETE FROM user_group_members WHERE user_id = :user_id"),
                {"user_id": user_id},
            )
            conn.execute(sa.text("SELECT 1 FROM users WHERE id = :user_id FOR UPDATE"), {"user_id": user_id})
            ArtifactReaderDraftsPgRepository.delete_reader_in(conn, "u", user_id)
            from src.repositories.artifact_response_receipts_pg import ArtifactResponseReceiptsPgRepository

            ArtifactResponseReceiptsPgRepository.delete_reader_in(conn, "u", user_id)
            conn.execute(
                sa.text(
                    "DELETE FROM voice_call_transcript_chunks WHERE call_id IN "
                    "(SELECT id FROM voice_calls WHERE caller_user_id = :user_id)"
                ),
                {"user_id": user_id},
            )
            conn.execute(
                sa.text(
                    "UPDATE voice_calls SET caller_user_id = NULL, caller_number = NULL WHERE caller_user_id = :user_id"
                ),
                {"user_id": user_id},
            )
            conn.execute(
                sa.text(
                    "UPDATE personal_access_tokens SET revoked_at = :now "
                    "WHERE user_id = :user_id AND revoked_at IS NULL"
                ),
                {"now": datetime.now(UTC), "user_id": user_id},
            )
            conn.execute(
                sa.text(
                    "UPDATE oauth_access_tokens SET revoked_at = :now WHERE subject = :user_id AND revoked_at IS NULL"
                ),
                {"now": datetime.now(UTC), "user_id": user_id},
            )
            conn.execute(
                sa.text(
                    "UPDATE oauth_refresh_tokens SET revoked_at = COALESCE(revoked_at, :now), rotated_at = NULL "
                    "WHERE subject = :user_id AND (revoked_at IS NULL OR rotated_at IS NOT NULL)"
                ),
                {"now": datetime.now(UTC), "user_id": user_id},
            )
            conn.execute(
                sa.text("DELETE FROM mcp_user_oauth_tokens WHERE user_id = :user_id"),
                {"user_id": user_id},
            )
            conn.execute(
                sa.text("DELETE FROM mcp_user_secrets WHERE user_id = :user_id"),
                {"user_id": user_id},
            )
            conn.execute(
                sa.text("DELETE FROM users WHERE id = :user_id"),
                {"user_id": user_id},
            )

    # -----------------------------------------------------------------
    # Service accounts (issue #1534) — PG-only (A3 ratchet, `kind` column,
    # migrations/versions/0096_users_kind.py). No DuckDB implementation
    # exists; the DuckDB sibling raises RequiresPostgresBackend instead of a
    # documented no-op, since "create an identity flagged with a column that
    # does not exist" has no sensible do-nothing answer.
    # -----------------------------------------------------------------

    def mark_system_identity(self, user_id: str) -> None:
        """Flag a seeded internal identity `kind='system'` (issue #2256).

        Called by the three ``ensure_*_user`` seeds right after they create
        their row, so a fresh instance is correct without waiting for 0098's
        backfill. Idempotent, and deliberately NOT `kind='service'`: that
        kind refuses an interactive token (which `semantic-drafter` mints
        through the broker) and refuses Admin membership (which `scheduler`
        holds).
        """
        from src.service_accounts import SYSTEM_IDENTITY_KIND

        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE users SET kind = :k WHERE id = :id"),
                {"k": SYSTEM_IDENTITY_KIND, "id": user_id},
            )

    def create_service_account(
        self,
        id: str,
        email: str,
        name: str,
        owner_group_id: str | None = None,
        purpose: str | None = None,
        own_group_id: str | None = None,
        job_scopes: list[str] | None = None,
    ) -> None:
        """Create a `kind='service'` row. Never a password holder — a
        service account authenticates only via a PAT minted for it
        (`POST /api/admin/service-accounts/{id}/tokens`), never a login
        flow."""
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO users
                       (id, email, name, password_hash, kind, owner_group_id, purpose, own_group_id,
                        job_scopes, created_at, updated_at)
                       VALUES (:id, :email, :name, NULL, 'service', :owner_group_id, :purpose, :own_group_id,
                               CAST(:job_scopes AS JSONB), :created_at, :updated_at)"""
                ),
                {
                    "id": id,
                    "email": email,
                    "name": name,
                    "owner_group_id": owner_group_id,
                    "purpose": purpose,
                    "own_group_id": own_group_id,
                    "job_scopes": json.dumps(list(job_scopes or [])),
                    "created_at": now,
                    "updated_at": now,
                },
            )

    def set_service_account_profile(self, user_id: str, owner_group_id: str | None, purpose: str | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE users SET owner_group_id = :owner_group_id, purpose = :purpose, updated_at = :now "
                    "WHERE id = :id AND kind = 'service'"
                ),
                {
                    "owner_group_id": owner_group_id,
                    "purpose": purpose,
                    "now": datetime.now(UTC),
                    "id": user_id,
                },
            )

    def set_service_account_job_scopes(self, user_id: str, job_scopes: list[str]) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE users SET job_scopes = CAST(:job_scopes AS JSONB), updated_at = :now "
                    "WHERE id = :id AND kind = 'service'"
                ),
                {"job_scopes": json.dumps(list(job_scopes)), "now": datetime.now(UTC), "id": user_id},
            )

    def list_service_accounts(self) -> list[dict[str, Any]]:
        """Every `kind='service'` row, newest first, with a per-account PAT
        summary (count, most recent `last_used_at`, soonest `expires_at`
        among non-revoked tokens) — what an operator needs to see what
        breaks before deactivating one. A single query rather than an N+1 of
        `access_token_repo().list_for_user()` per row: this repo owns the
        `users` side of the join and `personal_access_tokens` is a plain
        table on the same engine, so there is no cross-backend concern here
        the way there would be calling through the (frozen, dual-backend)
        access-token repo from inside a PG-only method.

        `soonest_expiry` is NULL when every live token is "no expiry"
        (`expires_at IS NULL`) OR the account holds no live tokens — an
        operator reading NULL as "check the token list" is the safe
        ambiguity, never a false "nothing expires soon"."""
        return self._service_account_rows(None)

    def get_service_account(self, user_id: str) -> dict[str, Any] | None:
        rows = self._service_account_rows(user_id)
        return rows[0] if rows else None

    def _service_account_rows(self, user_id: str | None) -> list[dict[str, Any]]:
        only_one = "AND u.id = :id" if user_id is not None else ""
        sql = f"""
            SELECT
                u.id, u.email, u.name, u.active, u.created_at, u.deactivated_at,
                u.purpose, u.owner_group_id, og.name AS owner_group_name, u.own_group_id AS group_id,
                u.job_scopes,
                COUNT(t.id) FILTER (WHERE t.revoked_at IS NULL) AS token_count,
                MAX(t.last_used_at) AS last_used_at,
                MIN(t.expires_at) FILTER (WHERE t.revoked_at IS NULL) AS soonest_expiry
            FROM users u
            LEFT JOIN user_groups og ON og.id = u.owner_group_id
            LEFT JOIN personal_access_tokens t ON t.user_id = u.id
            WHERE u.kind = 'service' {only_one}
            GROUP BY u.id, u.email, u.name, u.active, u.created_at, u.deactivated_at,
                     u.purpose, u.owner_group_id, og.name, u.own_group_id, u.job_scopes
            ORDER BY u.created_at DESC NULLS LAST, u.email
        """
        params: dict[str, Any] = {}
        if user_id is not None:
            params["id"] = user_id
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return [dict(r) for r in rows]

    # -----------------------------------------------------------------
    # Artifact audience on a service account (wave 2, migration
    # 0154_artifacts_live_data) — PG-only (A3 ratchet), like every other
    # service-account method above. The DuckDB sibling raises the typed
    # RequiresPostgresBackend, which app/main.py turns into a clean 501.
    # -----------------------------------------------------------------

    def set_artifact_audience(self, user_id: str, group_ids: list[str] | None) -> None:
        """Name the groups a service account may serve artifact data to.

        ``None`` clears the authority outright (the account can no longer
        back an artifact at all); an empty list is a real, narrower value
        meaning "may serve no group" — kept distinguishable because an admin
        parking an account is not the same act as revoking it, and the
        audience check reads the two differently.
        """
        import json

        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE users SET artifact_audience_group_ids = CAST(:g AS JSONB) WHERE id = :id"),
                {"g": json.dumps(list(group_ids)) if group_ids is not None else None, "id": user_id},
            )
            if not group_ids:
                from src.repositories.artifact_data_approvals_pg import lapse_for_account_in

                lapse_for_account_in(conn, user_id)

    def artifact_audience(self, user_id: str) -> list[str] | None:
        """The account's audience, or ``None`` when it may not back an
        artifact (the default for every row, including every human).

        A missing row also reads ``None`` rather than raising: the caller is
        an authorization check, and "no such account" must land on the same
        refusal as "this account has no audience", never on a different
        branch that could be made to behave differently.
        """
        import json

        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT artifact_audience_group_ids FROM users WHERE id = :id"),
                {"id": user_id},
            ).scalar()
        if value is None:
            return None
        if isinstance(value, str):
            value = json.loads(value)
        return [str(g) for g in value]

    def list_artifact_backing_accounts(self) -> list[dict[str, Any]]:
        """Every ACTIVE service account that may back an artifact, with its
        audience — what the backing-account picker on the Data panel offers.

        Filtered to ``kind='service'`` and a non-NULL audience on the server
        side on purpose: the picker must not be able to offer an account the
        audience rule would then refuse, and an inactive account cannot run
        a query at all.
        """
        import json

        from src.service_accounts import SERVICE_ACCOUNT_KIND

        sql = """
            SELECT id, email, name, artifact_audience_group_ids
              FROM users
             WHERE kind = :kind AND active
               AND artifact_audience_group_ids IS NOT NULL
               AND jsonb_array_length(artifact_audience_group_ids::jsonb) > 0
             ORDER BY email
        """
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), {"kind": SERVICE_ACCOUNT_KIND}).mappings().all()
        out: list[dict[str, Any]] = []
        for row in rows:
            audience = row["artifact_audience_group_ids"]
            if isinstance(audience, str):
                audience = json.loads(audience)
            out.append(
                {
                    "id": row["id"],
                    "email": row["email"],
                    "name": row["name"],
                    "artifact_audience_group_ids": [str(g) for g in (audience or [])],
                }
            )
        return out
