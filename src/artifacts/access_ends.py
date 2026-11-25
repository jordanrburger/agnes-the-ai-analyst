from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from src.artifacts.errors import ArtifactError

PUBLIC_LINK = "public_link"
EVERYONE = "everyone"
GROUP = "group"
USER = "user"

UNSET: Any = object()

_MAX_LEN = 64

Key = tuple[str, str]


def invalid_end(message: str) -> ArtifactError:
    return ArtifactError(
        "invalid_access_end",
        422,
        message,
        hint="send an ISO 8601 instant with an offset, for example 2026-12-31T23:59:59+01:00",
    )


def parse_access_end(value: Any) -> datetime:
    if not isinstance(value, str) or not value.strip() or len(value) > _MAX_LEN:
        raise invalid_end("an access end must be an ISO 8601 instant with an offset")
    try:
        moment = datetime.fromisoformat(value.strip())
        if moment.tzinfo is None or moment.utcoffset() is None:
            raise invalid_end(
                "an access end needs a date, a time and an offset; a date alone or a naive time is refused"
            )
        return moment.astimezone(UTC)
    except (ValueError, OverflowError) as exc:
        raise invalid_end("an access end must be an ISO 8601 instant with an offset") from exc


def end_in_past() -> ArtifactError:
    return ArtifactError("access_end_in_past", 422, "an access end must be in the future")


def end_without_access(kind: str, target_id: str) -> ArtifactError:
    return ArtifactError(
        "access_end_without_access",
        422,
        "an access end needs stored access to end: share with the target first",
        extra={"target_kind": kind, "target_id": target_id},
    )


def owner_only() -> ArtifactError:
    return ArtifactError(
        "access_end_owner_only",
        403,
        "this artifact's Everyone access has an end date; only the owner or an Admin can change who it reaches",
    )


@dataclass
class Presence:
    public: bool | None = None
    everyone: bool | None = None
    groups: set[str] | None = None
    users: set[str] | None = None

    def has(self, kind: str, target_id: str) -> bool | None:
        if kind == PUBLIC_LINK:
            return self.public
        if kind == EVERYONE:
            return self.everyone
        if kind == GROUP:
            return None if self.groups is None else target_id in self.groups
        return None if self.users is None else target_id in self.users


@dataclass
class EndsOutcome:
    changes: list[dict[str, Any]] = field(default_factory=list)
    widened: set[Key] = field(default_factory=set)
    inactive: set[Key] = field(default_factory=set)

    def audit(self) -> list[dict[str, Any]]:
        return audit_changes(self.changes)


def audit_changes(changes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "target_kind": c["target_kind"],
            "target_id": c["target_id"],
            "old_ends_at": c["old"].isoformat() if c["old"] else None,
            "new_ends_at": c["new"].isoformat() if c["new"] else None,
        }
        for c in changes
    ]


def _change(key: Key, old: datetime | None, new: datetime | None) -> dict[str, Any]:
    return {"target_kind": key[0], "target_id": key[1], "old": old, "new": new}


@dataclass
class EndsPlan:
    changes: list[dict[str, Any]] = field(default_factory=list)
    widened: set[Key] = field(default_factory=set)
    inactive: set[Key] = field(default_factory=set)


def end_widens(row: dict[str, Any] | None, new: datetime | None) -> bool:
    if row is None:
        return False
    if new is None:
        return True
    return bool(row["ends_at"] != new and (row.get("ended") or new > row["ends_at"]))


def plan_ends(
    stored: dict[Key, dict[str, Any]],
    instructions: dict[Key, datetime | None],
    presence: Presence,
    now: datetime,
) -> EndsPlan:
    rows = dict(stored)
    plan = EndsPlan()
    for key, new in instructions.items():
        row = rows.get(key)
        old = row["ends_at"] if row else None
        if new is None:
            if row is not None:
                rows.pop(key)
                plan.changes.append(_change(key, old, None))
                if presence.has(*key) is not False:
                    plan.widened.add(key)
            continue
        if row is not None and row["ends_at"] == new:
            continue
        if new <= now:
            raise end_in_past()
        if presence.has(*key) is False:
            raise end_without_access(*key)
        if end_widens(row, new):
            plan.widened.add(key)
        rows[key] = {**(row or {}), "target_kind": key[0], "target_id": key[1], "ends_at": new, "ended": False}
        plan.changes.append(_change(key, old, new))

    for key, row in list(rows.items()):
        if presence.has(*key) is False:
            rows.pop(key)
            plan.changes.append(_change(key, row["ends_at"], None))

    plan.inactive = {key for key, row in rows.items() if row["ends_at"] <= now}
    return plan


def apply_ends(
    conn: Any,
    artifact_id: str,
    instructions: dict[Key, datetime | None],
    presence: Presence,
    *,
    actor_id: str | None,
) -> EndsOutcome:
    from src.repositories import RequiresPostgresBackend, artifact_access_ends_repo

    try:
        repo = artifact_access_ends_repo()
    except RequiresPostgresBackend:
        if instructions:
            raise
        return EndsOutcome()
    now = repo.db_now(conn)
    rows: dict[Key, dict[str, Any]] = {
        (r["target_kind"], r["target_id"]): r for r in repo.list_for(artifact_id, conn=conn)
    }
    plan = plan_ends(rows, instructions, presence, now)
    for change in plan.changes:
        kind, target_id = change["target_kind"], change["target_id"]
        if change["old"] is not None:
            repo.record_ended_in(conn, artifact_id, kind, target_id)
        if change["new"] is None:
            repo.delete_in(conn, artifact_id, kind, target_id)
        else:
            repo.set_in(conn, artifact_id, kind, target_id, change["new"], set_by=actor_id)
    return EndsOutcome(changes=plan.changes, widened=plan.widened, inactive=plan.inactive)


def everyone_grant_present(artifact_id: str) -> bool:
    from src.grant_scopes import carrier_group_id, reaches_everyone
    from src.repositories import resource_grants_repo

    carrier = carrier_group_id()
    if carrier is None:
        return False
    return any(
        g.get("resource_id") == artifact_id and reaches_everyone(g, carrier)
        for g in resource_grants_repo().list_all(resource_type="artifact", group_id=carrier)
    )
