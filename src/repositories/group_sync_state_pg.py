from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

_PER_USER_PROBLEMS = ("unavailable:ambiguous_login", "unavailable:binding_conflict")
_PER_USER_SQL = ", ".join(f"'{outcome}'" for outcome in _PER_USER_PROBLEMS)

_COLUMNS = (
    "user_id, source, attempted_at, synced_at, last_outcome, "
    "external_id, external_tenant, login_at_link, linked_at"
)


class BindingConflictError(RuntimeError):
    pass


class GroupSyncStatePgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def db_now(self) -> datetime:
        with self._engine.connect() as conn:
            return conn.execute(text("SELECT clock_timestamp()")).scalar_one()

    def get(self, user_id: str, source: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    text(f"SELECT {_COLUMNS} FROM group_sync_state WHERE user_id = :u AND source = :s"),
                    {"u": user_id, "s": source},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def claim(self, user_id: str, source: str, min_age_seconds: float) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                text(
                    "INSERT INTO group_sync_state (user_id, source, attempted_at) "
                    "VALUES (:u, :s, current_timestamp) "
                    "ON CONFLICT (user_id, source) DO UPDATE SET attempted_at = current_timestamp "
                    "WHERE group_sync_state.attempted_at IS NULL "
                    "OR group_sync_state.attempted_at < current_timestamp - make_interval(secs => :age) "
                    "RETURNING user_id"
                ),
                {"u": user_id, "s": source, "age": float(min_age_seconds)},
            ).first()
        return row is not None

    def record(self, user_id: str, source: str, outcome: str, *, applied: bool) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO group_sync_state (user_id, source, attempted_at, synced_at, last_outcome) "
                    "VALUES (:u, :s, current_timestamp, "
                    "CASE WHEN CAST(:applied AS boolean) THEN current_timestamp END, :o) "
                    "ON CONFLICT (user_id, source) DO UPDATE SET attempted_at = current_timestamp, "
                    "synced_at = CASE WHEN CAST(:applied AS boolean) THEN current_timestamp "
                    "ELSE group_sync_state.synced_at END, last_outcome = :o"
                ),
                {"u": user_id, "s": source, "o": outcome, "applied": applied},
            )

    def apply_snapshot(
        self, user_id: str, source: str, group_ids: list[str], fetch_started_at: datetime, added_by: str
    ) -> bool:
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO group_sync_state (user_id, source) VALUES (:u, :s) "
                    "ON CONFLICT (user_id, source) DO NOTHING"
                ),
                {"u": user_id, "s": source},
            )
            current = conn.execute(
                text("SELECT applied_fetch_at FROM group_sync_state WHERE user_id = :u AND source = :s FOR UPDATE"),
                {"u": user_id, "s": source},
            ).scalar_one_or_none()
            if current is not None and current > fetch_started_at:
                return False
            conn.execute(
                text(
                    "DELETE FROM user_group_members WHERE user_id = :u AND source = :s "
                    "AND group_id NOT IN (SELECT id FROM user_groups WHERE owner_id IS NOT NULL)"
                ),
                {"u": user_id, "s": source},
            )
            for group_id in group_ids:
                conn.execute(
                    text(
                        "INSERT INTO user_group_members (user_id, group_id, source, added_by) "
                        "SELECT :u, id, :s, :b FROM user_groups WHERE id = :g AND owner_id IS NULL "
                        "ON CONFLICT (user_id, group_id) DO NOTHING"
                    ),
                    {"u": user_id, "g": group_id, "s": source, "b": added_by},
                )
            conn.execute(
                text("UPDATE group_sync_state SET applied_fetch_at = :f WHERE user_id = :u AND source = :s"),
                {"f": fetch_started_at, "u": user_id, "s": source},
            )
        return True

    def link(self, user_id: str, source: str, *, external_id: str, external_tenant: str, login_at_link: str) -> None:
        try:
            with self._engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO group_sync_state "
                        "(user_id, source, external_id, external_tenant, login_at_link, linked_at) "
                        "VALUES (:u, :s, :e, :t, :l, current_timestamp) "
                        "ON CONFLICT (user_id, source) DO UPDATE SET external_id = :e, external_tenant = :t, "
                        "login_at_link = :l, linked_at = current_timestamp"
                    ),
                    {"u": user_id, "s": source, "e": external_id, "t": external_tenant, "l": login_at_link},
                )
        except IntegrityError as exc:
            raise BindingConflictError(f"{source} identity is already bound to another account") from exc

    def unlink(self, user_id: str, source: str) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                text(
                    "UPDATE group_sync_state SET external_id = NULL, external_tenant = NULL, "
                    "login_at_link = NULL, linked_at = NULL, attempted_at = NULL, "
                    "applied_fetch_at = clock_timestamp(), last_outcome = 'unlinked' "
                    "WHERE user_id = :u AND source = :s RETURNING user_id"
                ),
                {"u": user_id, "s": source},
            ).first()
            if row is None:
                return False
            conn.execute(
                text(
                    "DELETE FROM user_group_members WHERE user_id = :u AND source = :s "
                    "AND group_id NOT IN (SELECT id FROM user_groups WHERE owner_id IS NOT NULL)"
                ),
                {"u": user_id, "s": source},
            )
        return True

    def purge_source(self, source: str) -> int:
        with self._engine.begin() as conn:
            removed = conn.execute(
                text("DELETE FROM user_group_members WHERE source = :s"), {"s": source}
            ).rowcount
            conn.execute(
                text(
                    "UPDATE group_sync_state SET applied_fetch_at = clock_timestamp(), attempted_at = NULL "
                    "WHERE source = :s"
                ),
                {"s": source},
            )
        return int(removed or 0)

    def membership_count(self, source: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    text("SELECT count(*) FROM user_group_members WHERE source = :s"), {"s": source}
                ).scalar_one()
            )

    def stats(self, source: str) -> dict[str, Any]:
        with self._engine.connect() as conn:
            totals = (
                conn.execute(
                    text(
                        "SELECT count(*) FILTER (WHERE external_id IS NOT NULL) AS bound_users, "
                        "count(*) FILTER (WHERE last_outcome = 'conflict') AS conflicts, "
                        f"count(*) FILTER (WHERE last_outcome IN ({_PER_USER_SQL})) AS per_user_problems, "
                        "count(*) FILTER (WHERE last_outcome = 'not_eligible') AS not_eligible_users, "
                        "max(synced_at) AS last_success_at FROM group_sync_state WHERE source = :s"
                    ),
                    {"s": source},
                )
                .mappings()
                .one()
            )
            failure = (
                conn.execute(
                    text(
                        "SELECT attempted_at, last_outcome FROM group_sync_state "
                        "WHERE source = :s AND last_outcome LIKE 'unavailable:%' "
                        f"AND last_outcome NOT IN ({_PER_USER_SQL}) AND attempted_at IS NOT NULL "
                        "ORDER BY attempted_at DESC NULLS LAST LIMIT 1"
                    ),
                    {"s": source},
                )
                .mappings()
                .first()
            )
        return {
            "bound_users": int(totals["bound_users"]),
            "conflicts": int(totals["conflicts"]),
            "per_user_problems": int(totals["per_user_problems"]),
            "not_eligible_users": int(totals["not_eligible_users"]),
            "last_success_at": totals["last_success_at"],
            "last_failure_at": failure["attempted_at"] if failure else None,
            "last_failure_outcome": failure["last_outcome"] if failure else None,
        }

    def list_bindings(self, source: str, *, only_conflicts: bool, limit: int, offset: int) -> list[dict[str, Any]]:
        condition = (
            "AND s.last_outcome IN ('conflict', 'unavailable:binding_conflict')"
            if only_conflicts
            else "AND s.external_id IS NOT NULL"
        )
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        "SELECT s.user_id, u.email, s.external_id, s.login_at_link, s.last_outcome, "
                        "s.attempted_at, s.synced_at FROM group_sync_state s JOIN users u ON u.id = s.user_id "
                        f"WHERE s.source = :s {condition} ORDER BY u.email LIMIT :limit OFFSET :offset"
                    ),
                    {"s": source, "limit": limit, "offset": offset},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]


class BoundGroupSyncState:
    def __init__(self, repo: GroupSyncStatePgRepository, source: str) -> None:
        self._repo = repo
        self._source = source

    def get(self, user_id: str) -> dict[str, Any] | None:
        return self._repo.get(user_id, self._source)

    def claim(self, user_id: str, min_age_seconds: float) -> bool:
        return self._repo.claim(user_id, self._source, min_age_seconds)

    def record(self, user_id: str, outcome: str, *, applied: bool) -> None:
        self._repo.record(user_id, self._source, outcome, applied=applied)
