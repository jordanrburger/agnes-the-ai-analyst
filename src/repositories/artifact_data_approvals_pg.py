from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.repositories.artifact_access_ends_pg import user_ended_sql

APPROVED = "approved"
REVOKED = "revoked"
LAPSED = "lapsed"

ENDED = "ended"
SHARE_ENDED = "share_ended"
ACCESS_REMOVED = "access_removed"
ACCOUNT_CHANGED = "account_changed"
ACCOUNT_UNAVAILABLE = "account_unavailable"
OWNER_CHANGED = "owner_changed"
TRASHED = "trashed"
TABLES_CHANGED = "tables_changed"
PERSON_INACTIVE = "person_inactive"
REPLACED = "replaced"

_FROM = (
    "FROM artifact_data_approvals d JOIN artifacts a ON a.id = d.artifact_id "
    "JOIN users p ON p.id = d.user_id JOIN users i ON i.id = d.identity_user_id "
    "LEFT JOIN users c ON c.id = d.decided_by "
)

_WHY = (
    "CASE "
    "WHEN d.status = 'lapsed' THEN COALESCE(d.lapse_reason, 'lapsed') "
    f"WHEN d.status = 'withdrawn' THEN '{REPLACED}' "
    "WHEN d.status <> 'approved' THEN d.status "
    f"WHEN d.ends_at <= clock_timestamp() THEN '{ENDED}' "
    f"WHEN a.status = 'trashed' THEN '{TRASHED}' "
    "WHEN a.data_mode IS DISTINCT FROM 'shared' OR a.data_identity_user_id IS DISTINCT FROM d.identity_user_id "
    f"THEN '{ACCOUNT_CHANGED}' "
    "WHEN NOT EXISTS (SELECT 1 FROM artifact_user_grants g WHERE g.artifact_id = d.artifact_id "
    f"AND g.user_id = d.user_id) THEN '{ACCESS_REMOVED}' "
    f"WHEN {user_ended_sql('d.artifact_id', 'd.user_id')} THEN '{SHARE_ENDED}' "
    f"WHEN NOT COALESCE(p.active, TRUE) OR p.deactivated_at IS NOT NULL THEN '{PERSON_INACTIVE}' "
    "WHEN NOT COALESCE(i.active, TRUE) OR i.deactivated_at IS NOT NULL OR i.artifact_audience_group_ids IS NULL "
    "OR i.artifact_audience_group_ids = '[]'::jsonb "
    f"THEN '{ACCOUNT_UNAVAILABLE}' "
    "END"
)

_COLUMNS = (
    "d.id, d.artifact_id, d.user_id, d.identity_user_id, d.tables, d.status, d.lapse_reason, d.decided_by, "
    "d.decided_at, d.ends_at, d.closed_by, d.closed_at, d.reason, d.revision, d.created_at, "
    "p.email AS person_email, p.name AS person_name, i.email AS account_email, i.name AS account_name, "
    f"c.name AS decided_by_name, c.email AS decided_by_email, {_WHY} AS why"
)

_STAMPED = (
    ENDED,
    SHARE_ENDED,
    ACCESS_REMOVED,
    ACCOUNT_CHANGED,
    TRASHED,
    PERSON_INACTIVE,
    ACCOUNT_UNAVAILABLE,
)


def _row(mapping: Any) -> dict[str, Any]:
    out = dict(mapping)
    out["tables"] = [str(t) for t in out["tables"] or []]
    return out


def lapse_in(
    conn: Connection,
    artifact_id: str,
    reason: str,
    *,
    user_ids: list[str] | None = None,
    within_tables: list[str] | None = None,
    identity: str | None = None,
    lock_artifact: bool = True,
) -> int:
    from src.repositories.audit_pg import insert_audit_row

    where = "artifact_id = :a AND status = 'approved'"
    params: dict[str, Any] = {"a": artifact_id, "why": reason}
    if user_ids is not None:
        where += " AND user_id = ANY(:users)"
        params["users"] = list(user_ids)
    if identity is not None:
        where += " AND identity_user_id = :identity"
        params["identity"] = identity
    if within_tables is not None:
        where += " AND NOT (tables @> CAST(:tables AS JSONB))"
        params["tables"] = json.dumps(sorted(within_tables))
    if lock_artifact:
        conn.execute(sa.text("SELECT id FROM artifacts WHERE id = :a FOR NO KEY UPDATE"), {"a": artifact_id})
    rows = (
        conn.execute(
            sa.text(
                f"WITH picked AS (SELECT id FROM artifact_data_approvals WHERE {where} ORDER BY id FOR UPDATE) "
                "UPDATE artifact_data_approvals d SET status = 'lapsed', lapse_reason = :why, "
                "closed_at = clock_timestamp(), revision = d.revision + 1 FROM picked WHERE d.id = picked.id "
                "RETURNING d.id, d.user_id"
            ),
            params,
        )
        .mappings()
        .all()
    )
    for row in rows:
        insert_audit_row(
            conn,
            user_id=None,
            action="artifact.data_approval.lapsed",
            resource=f"artifact:{artifact_id}",
            params={"approval_id": row["id"], "user_id": row["user_id"], "reason": reason},
        )
    return len(rows)


def has_approved_in(conn: Connection, artifact_id: str) -> bool:
    return bool(
        conn.execute(
            sa.text(
                "SELECT EXISTS (SELECT 1 FROM artifact_data_approvals WHERE artifact_id = :a AND status = 'approved')"
            ),
            {"a": artifact_id},
        ).scalar()
    )


def lapse_for_person_in(conn: Connection, user_id: str) -> None:
    _lapse_where_in(conn, "user_id", user_id, PERSON_INACTIVE)


def lapse_for_account_in(conn: Connection, user_id: str) -> None:
    _lapse_where_in(conn, "identity_user_id", user_id, ACCOUNT_UNAVAILABLE)


def _lapse_where_in(conn: Connection, column: str, user_id: str, reason: str) -> None:
    artifact_ids = (
        conn.execute(
            sa.text(
                f"SELECT DISTINCT artifact_id FROM artifact_data_approvals "
                f"WHERE {column} = :u AND status = 'approved' ORDER BY artifact_id"
            ),
            {"u": user_id},
        )
        .scalars()
        .all()
    )
    for artifact_id in artifact_ids:
        people = [user_id] if column == "user_id" else None
        identity = None if people else user_id
        lapse_in(conn, artifact_id, reason, user_ids=people, identity=identity, lock_artifact=False)


def lapse_for_settings_in(conn: Connection, artifact_id: str, fields: dict[str, Any]) -> None:
    if fields.get("status") == TRASHED:
        lapse_in(conn, artifact_id, TRASHED)
    if "owner_user_id" in fields and _differs(conn, artifact_id, {"owner_user_id": fields["owner_user_id"]}):
        lapse_in(conn, artifact_id, OWNER_CHANGED)


def lapse_for_data_settings_in(conn: Connection, artifact_id: str, fields: dict[str, Any]) -> None:
    producer = {k: fields[k] for k in ("data_mode", "data_identity_user_id") if k in fields}
    if producer and _differs(conn, artifact_id, producer):
        lapse_in(conn, artifact_id, ACCOUNT_CHANGED)


def lapse_for_ended_share_in(conn: Connection, artifact_id: str, user_id: str) -> None:
    ended = conn.execute(
        sa.text(f"SELECT {user_ended_sql('CAST(:a AS TEXT)', 'CAST(:u AS TEXT)')}"), {"a": artifact_id, "u": user_id}
    ).scalar()
    if ended:
        lapse_in(conn, artifact_id, SHARE_ENDED, user_ids=[user_id])


def _differs(conn: Connection, artifact_id: str, fields: dict[str, Any]) -> bool:
    stored = (
        conn.execute(
            sa.text(f"SELECT {', '.join(fields)} FROM artifacts WHERE id = :a FOR NO KEY UPDATE"),
            {"a": artifact_id},
        )
        .mappings()
        .first()
    )
    return stored is not None and any(stored[name] != value for name, value in fields.items())


class ArtifactDataApprovalsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def approved_for(self, artifact_id: str, *, conn: Connection | None = None) -> list[dict[str, Any]]:
        statement = sa.text(
            f"SELECT {_COLUMNS} {_FROM} WHERE d.artifact_id = :a AND d.status = 'approved' ORDER BY d.id"
        )
        if conn is not None:
            return [_row(r) for r in conn.execute(statement, {"a": artifact_id}).mappings()]
        with self._engine.connect() as own:
            return [_row(r) for r in own.execute(statement, {"a": artifact_id}).mappings()]

    def all_usable(self, conn: Connection, user_ids: list[str], identity_user_id: str) -> bool:
        usable = conn.execute(
            sa.text(
                "SELECT count(*) FROM users WHERE id = ANY(:ids) AND COALESCE(active, TRUE) AND deactivated_at IS NULL "
                "AND (id <> :identity OR (artifact_audience_group_ids IS NOT NULL "
                "AND artifact_audience_group_ids <> '[]'::jsonb))"
            ),
            {"ids": [*user_ids, identity_user_id], "identity": identity_user_id},
        ).scalar_one()
        return int(usable) == len({*user_ids, identity_user_id})

    def holds_access(self, conn: Connection, artifact_id: str, user_id: str) -> bool:
        return bool(
            conn.execute(
                sa.text(
                    "SELECT EXISTS (SELECT 1 FROM artifact_user_grants g JOIN users u ON u.id = g.user_id "
                    "WHERE g.artifact_id = :a AND g.user_id = :u AND COALESCE(u.active, TRUE) "
                    f"AND u.deactivated_at IS NULL AND NOT {user_ended_sql('g.artifact_id', 'g.user_id')})"
                ),
                {"a": artifact_id, "u": user_id},
            ).scalar()
        )

    def get(self, approval_id: str, *, conn: Connection | None = None) -> dict[str, Any] | None:
        statement = sa.text(f"SELECT {_COLUMNS} {_FROM} WHERE d.id = :id")
        if conn is not None:
            row = conn.execute(statement, {"id": approval_id}).mappings().first()
        else:
            with self._engine.connect() as own:
                row = own.execute(statement, {"id": approval_id}).mappings().first()
        return _row(row) if row is not None else None

    def grant_in(
        self,
        conn: Connection,
        artifact_id: str,
        user_id: str,
        *,
        identity_user_id: str,
        tables: list[str],
        ends_at: datetime | None,
        decided_by: str,
        reason: str | None = None,
    ) -> tuple[str, bool]:
        from src.repositories.audit_pg import insert_audit_row

        wanted = sorted(tables)
        open_rows = [r for r in self.approved_for(artifact_id, conn=conn) if r["user_id"] == user_id]
        for row in open_rows:
            if (
                row["why"] is None
                and row["tables"] == wanted
                and row["ends_at"] == ends_at
                and row["identity_user_id"] == identity_user_id
            ):
                return str(row["id"]), False
        conn.execute(
            sa.text(
                "UPDATE artifact_data_approvals SET status = 'withdrawn', closed_by = :by, "
                "closed_at = clock_timestamp(), revision = revision + 1 "
                "WHERE artifact_id = :a AND user_id = :u AND status IN ('pending', 'approved')"
            ),
            {"a": artifact_id, "u": user_id, "by": decided_by},
        )
        approval_id = f"ada_{uuid.uuid4().hex}"
        conn.execute(
            sa.text(
                "INSERT INTO artifact_data_approvals (id, artifact_id, user_id, identity_user_id, tables, status, "
                "decided_by, decided_at, ends_at, reason) VALUES (:id, :a, :u, :i, CAST(:t AS JSONB), 'approved', "
                ":by, clock_timestamp(), :e, :r)"
            ),
            {
                "id": approval_id,
                "a": artifact_id,
                "u": user_id,
                "i": identity_user_id,
                "t": json.dumps(wanted),
                "by": decided_by,
                "e": ends_at,
                "r": reason,
            },
        )
        insert_audit_row(
            conn,
            user_id=decided_by,
            action="artifact.data_approval.granted",
            resource=f"artifact:{artifact_id}",
            params={
                "approval_id": approval_id,
                "user_id": user_id,
                "account_id": identity_user_id,
                "tables": wanted,
                "ends_at": ends_at.isoformat() if ends_at else None,
                "replaces": [r["id"] for r in open_rows],
            },
        )
        return approval_id, True

    def revoke_in(self, conn: Connection, approval_id: str, *, by: str, reason: str | None) -> bool:
        from src.repositories.audit_pg import insert_audit_row

        row = (
            conn.execute(
                sa.text(
                    "UPDATE artifact_data_approvals SET status = 'revoked', closed_by = :by, "
                    "closed_at = clock_timestamp(), reason = COALESCE(:r, reason), revision = revision + 1 "
                    "WHERE id = :id AND status = 'approved' RETURNING artifact_id, user_id"
                ),
                {"id": approval_id, "by": by, "r": reason},
            )
            .mappings()
            .first()
        )
        if row is None:
            return False
        insert_audit_row(
            conn,
            user_id=by,
            action="artifact.data_approval.revoked",
            resource=f"artifact:{row['artifact_id']}",
            params={"approval_id": approval_id, "user_id": row["user_id"]},
        )
        return True

    def page(
        self,
        *,
        artifact_id: str | None,
        user_id: str | None,
        q: str | None = None,
        before: tuple[datetime, str] | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        from src.repositories.artifacts_pg import _ACCENTED, _UNACCENTED, _escape_like, _fold

        where = [
            "(d.status IN ('approved', 'revoked', 'lapsed') OR (d.status = 'withdrawn' AND d.decided_at IS NOT NULL))"
        ]
        params: dict[str, Any] = {"n": limit}
        if artifact_id:
            where.append("d.artifact_id = :a")
            params["a"] = artifact_id
        if user_id:
            where.append("d.user_id = :u")
            params["u"] = user_id
        folded = "lower(translate(COALESCE(p.name, '') || ' ' || COALESCE(p.email, ''), :acc, :unacc))"
        for i, word in enumerate((q or "").split()):
            where.append(f"{folded} LIKE :q{i} ESCAPE '\\'")
            params |= {"acc": _ACCENTED, "unacc": _UNACCENTED, f"q{i}": f"%{_escape_like(_fold(word).lower())}%"}
        if before is not None:
            where.append("(d.created_at, d.id) < (:ts, :id)")
            params["ts"], params["id"] = before
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_COLUMNS} {_FROM} WHERE {' AND '.join(where)} "
                    "ORDER BY d.created_at DESC, d.id DESC LIMIT :n"
                ),
                params,
            ).mappings()
            return [_row(r) for r in rows]

    def grant_groups(self, artifact_ids: list[str]) -> dict[str, list[str]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT artifact_id, group_id FROM artifact_grants WHERE artifact_id = ANY(:ids) "
                    "UNION SELECT resource_id, group_id FROM resource_grants "
                    "WHERE resource_type = 'artifact' AND resource_id = ANY(:ids)"
                ),
                {"ids": artifact_ids},
            ).all()
        out: dict[str, list[str]] = {}
        for artifact_id, group_id in rows:
            out.setdefault(str(artifact_id), []).append(str(group_id))
        return out

    def lapse_stale(self, limit: int) -> int:
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.text(
                    f"SELECT d.id, d.artifact_id, d.user_id, {_WHY} AS why {_FROM} WHERE d.status = 'approved' "
                    f"AND ({_WHY}) = ANY(:whys) ORDER BY d.id LIMIT :n"
                ),
                {"n": limit, "whys": list(_STAMPED)},
            ).mappings()
            stale = [dict(r) for r in found]
        lapsed = 0
        for row in stale:
            with self._engine.begin() as conn:
                conn.execute(
                    sa.text("SELECT id FROM artifacts WHERE id = :a FOR NO KEY UPDATE"), {"a": row["artifact_id"]}
                )
                current = self.get(row["id"], conn=conn)
                if current is None or current["status"] != APPROVED or current["why"] != row["why"]:
                    continue
                lapsed += lapse_in(conn, row["artifact_id"], row["why"], user_ids=[row["user_id"]])
        return lapsed
