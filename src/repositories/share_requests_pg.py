"""Postgres-only repository for ``share_requests`` (Track C6 — agent-sharing
approval queue).

PG-first ratchet (A3): brand-new app-state surface added after the freeze,
so there is no DuckDB sibling — see ``docs/migrations.md`` -> "Adding a
PG-only feature". Reach this repo only through
``src.repositories.share_requests_repo()``; on a DuckDB-backed instance
that factory call raises ``RequiresPostgresBackend`` (translated to a
``501`` by the app-wide handler in ``app/main.py``).
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.term_search import all_terms

_VALID_STATUSES = frozenset({"pending", "approved", "rejected", "withdrawn"})
_DECISIONS = frozenset({"approved", "rejected"})
COVERED_NOTE = "Closed automatically: already shared with everyone"


_SEARCH_FIELDS = (
    "(SELECT concat_ws(' ', a.name, a.description) FROM agents a"
    " WHERE share_requests.resource_type = 'agent' AND a.id = share_requests.resource_id)",
    "(SELECT concat_ws(' ', e.title, e.name, e.description) FROM store_entities e"
    " WHERE share_requests.resource_type = 'store_entity' AND e.id = share_requests.resource_id)",
    "(SELECT concat_ws(' ', u.name, u.email) FROM users u WHERE u.id = share_requests.requested_by)",
)


class ShareRequestsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(
        self,
        *,
        resource_type: str,
        resource_id: str,
        requested_group_id: str,
        requested_by: str,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Queue a new pending request, or return the existing PENDING one
        for the same ``(resource_type, resource_id, requested_group_id)``
        unchanged — idempotent under a double-submitted PUT, backed by the
        migration's partial unique index for the race window between the
        check and the insert."""
        existing = self.get_pending(resource_type, resource_id, requested_group_id)
        if existing is not None:
            return existing

        req_id = "shrq_" + secrets.token_hex(8)
        try:
            with self._engine.begin() as conn:
                conn.execute(
                    sa.text(
                        """INSERT INTO share_requests
                            (id, resource_type, resource_id, requested_group_id,
                             requested_by, status, note)
                        VALUES (:id, :rt, :rid, :gid, :by, 'pending', :note)"""
                    ),
                    {
                        "id": req_id,
                        "rt": resource_type,
                        "rid": resource_id,
                        "gid": requested_group_id,
                        "by": requested_by,
                        "note": note,
                    },
                )
        except sa.exc.IntegrityError:
            # Lost the race against a concurrent identical request — the
            # partial unique index rejected us; the winner's row is what
            # the caller should see.
            row = self.get_pending(resource_type, resource_id, requested_group_id)
            if row is not None:
                return row
            raise
        return self.get(req_id)  # type: ignore[return-value]

    def get(self, id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text("SELECT * FROM share_requests WHERE id = :id"), {"id": id}).mappings().first()
        return dict(row) if row else None

    def get_pending(self, resource_type: str, resource_id: str, requested_group_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """SELECT * FROM share_requests
                            WHERE resource_type = :rt AND resource_id = :rid
                              AND requested_group_id = :gid AND status = 'pending'"""
                    ),
                    {"rt": resource_type, "rid": resource_id, "gid": requested_group_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_pending_for_resource(self, resource_type: str, resource_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """SELECT * FROM share_requests
                            WHERE resource_type = :rt AND resource_id = :rid AND status = 'pending'
                            ORDER BY created_at"""
                    ),
                    {"rt": resource_type, "rid": resource_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_pending_for_resources(self, resource_type: str, resource_ids: list[str]) -> list[dict[str, Any]]:
        if not resource_ids:
            return []
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """SELECT * FROM share_requests
                            WHERE resource_type = :rt AND resource_id IN :rids AND status = 'pending'
                            ORDER BY created_at"""
                    ).bindparams(sa.bindparam("rids", expanding=True)),
                    {"rt": resource_type, "rids": list(resource_ids)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_latest_per_group(self, resource_type: str, resource_ids: list[str]) -> list[dict[str, Any]]:
        """The newest request (any status) per ``(resource_id, requested_group_id)``.

        "Newest" is by creation time, so a fresh pending or withdrawn request
        supersedes an older decline; the caller decides what each status
        means (an owner-facing decline is a latest row that is ``rejected``
        and still unseen)."""
        if not resource_ids:
            return []
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """SELECT DISTINCT ON (resource_id, requested_group_id) *
                             FROM share_requests
                            WHERE resource_type = :rt AND resource_id IN :rids
                            ORDER BY resource_id, requested_group_id, created_at DESC, id DESC"""
                    ).bindparams(sa.bindparam("rids", expanding=True)),
                    {"rt": resource_type, "rids": list(resource_ids)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    _LIVE_RESOURCE_JOINS = {
        "agent": "JOIN agents a ON a.id = sr.resource_id AND a.deleted_at IS NULL",
        "store_entity": "JOIN store_entities a ON a.id = sr.resource_id AND a.type = 'agent' "
        "AND a.visibility_status <> 'archived'",
    }

    def _live_join(self, resource_type: str) -> str:
        try:
            return self._LIVE_RESOURCE_JOINS[resource_type]
        except KeyError:
            raise ValueError("only 'agent' and 'store_entity' requests have a live resource") from None

    def count_pending_for_live_resources(self, resource_type: str) -> int:
        join = self._live_join(resource_type)
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        f"SELECT COUNT(*) FROM share_requests sr {join} "
                        "WHERE sr.resource_type = :rt AND sr.status = 'pending'"
                    ),
                    {"rt": resource_type},
                ).scalar()
                or 0
            )

    def oldest_pending_at(self, resource_type: str) -> datetime | None:
        join = self._live_join(resource_type)
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text(
                    f"SELECT MIN(sr.created_at) FROM share_requests sr {join} "
                    "WHERE sr.resource_type = :rt AND sr.status = 'pending'"
                ),
                {"rt": resource_type},
            ).scalar()

    def list_for_admin(
        self,
        *,
        status: list[str] | None = None,
        resource_type: str | None = None,
        resource_id: str | None = None,
        limit: int = 100,
        skip: int = 0,
        q: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """Admin queue listing, newest first. ``status`` defaults to every
        row when omitted (unlike the store-submissions sibling, there is no
        lifecycle-end state to fold away by default — every decided row
        stays a useful audit trail, so the caller filters explicitly)."""
        clauses: list[str] = []
        params: dict[str, Any] = {}
        if status:
            keys: list[str] = []
            for i, s in enumerate(status):
                k = f"st_{i}"
                keys.append(f":{k}")
                params[k] = s
            clauses.append(f"status IN ({','.join(keys)})")
        if resource_type:
            clauses.append("resource_type = :rt")
            params["rt"] = resource_type
        if resource_id:
            clauses.append("resource_id = :rid")
            params["rid"] = resource_id
        terms, term_params = all_terms(_SEARCH_FIELDS, q)
        clauses += terms
        params |= term_params
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""

        with self._engine.connect() as conn:
            total = conn.execute(sa.text(f"SELECT COUNT(*) FROM share_requests {where}"), params).scalar() or 0
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT * FROM share_requests {where} ORDER BY created_at DESC, id LIMIT :limit OFFSET :offset"
                    ),
                    {**params, "limit": int(limit), "offset": int(skip)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows], int(total)

    def decide(self, id: str, *, status: str, decided_by: str, note: str | None = None) -> dict[str, Any] | None:
        """Transition a PENDING request to ``approved``/``rejected``.

        Returns ``None`` (no-op) when the request doesn't exist or was
        already decided — an atomic ``WHERE status = 'pending'`` guard, so a
        double-click can never flip an already-approved row to rejected (or
        double-write the grant on a second approve)."""
        if status not in _DECISIONS:
            raise ValueError(f"invalid decision status: {status!r}")
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    """UPDATE share_requests
                          SET status = :status, decided_by = :by, decided_at = :now, note = :note
                        WHERE id = :id AND status = 'pending'
                    RETURNING id"""
                ),
                {"status": status, "by": decided_by, "now": now, "id": id, "note": note},
            ).first()
        return self.get(id) if row else None

    def withdraw(self, id: str, *, withdrawn_by: str) -> dict[str, Any] | None:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    """UPDATE share_requests
                          SET status = 'withdrawn', decided_by = :by, decided_at = :now
                        WHERE id = :id AND status = 'pending'
                    RETURNING id"""
                ),
                {"by": withdrawn_by, "now": now, "id": id},
            ).first()
        return self.get(id) if row else None

    def close_covered_by_everyone(
        self,
        *,
        carrier_group_id: str | None,
        resource_type: str | None = None,
        resource_id: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = [
            "sr.status = 'pending'",
            "sr.resource_type IN ('agent', 'store_entity')",
            "(CAST(:carrier AS TEXT) IS NULL OR sr.requested_group_id <> :carrier)",
            """(EXISTS (SELECT 1 FROM resource_grants g
                         WHERE g.resource_type = sr.resource_type AND g.resource_id = sr.resource_id
                           AND (g.scope = 'everyone' OR g.group_id = :carrier))
                OR (sr.resource_type = 'store_entity' AND EXISTS (
                        SELECT 1 FROM store_entities se
                         WHERE se.id = sr.resource_id AND se.type = 'agent'
                           AND se.visibility_status = 'approved')))""",
        ]
        params: dict[str, Any] = {
            "carrier": carrier_group_id,
            "note": COVERED_NOTE,
            "now": datetime.now(UTC),
        }
        if resource_type:
            clauses.append("sr.resource_type = :rt")
            params["rt"] = resource_type
        if resource_id:
            clauses.append("sr.resource_id = :rid")
            params["rid"] = resource_id
        with self._engine.begin() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "UPDATE share_requests sr "
                        "SET status = 'withdrawn', decided_by = NULL, decided_at = :now, note = :note "
                        f"WHERE {' AND '.join(clauses)} RETURNING sr.*"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def mark_declines_seen(
        self,
        resource_type: str,
        resource_id: str,
        *,
        requested_by: str,
        until: datetime | None = None,
        requested_group_id: str | None = None,
    ) -> int:
        now = datetime.now(UTC)
        group_clause = "AND requested_group_id = :gid" if requested_group_id else ""
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    """UPDATE share_requests
                          SET owner_seen_at = :now
                        WHERE resource_type = :rt AND resource_id = :rid AND requested_by = :by
                          AND status = 'rejected' AND owner_seen_at IS NULL
                          AND decided_at <= :until """
                    + group_clause
                ),
                {
                    "now": now,
                    "rt": resource_type,
                    "rid": resource_id,
                    "by": requested_by,
                    "until": until or now,
                    **({"gid": requested_group_id} if requested_group_id else {}),
                },
            )
        return int(result.rowcount or 0)
