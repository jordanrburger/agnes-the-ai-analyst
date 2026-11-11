"""Writing access end dates (TEAG-1648, docs/artifacts.md "Access end dates").

An end date belongs to one target of an artifact's access: its public link,
its Everyone audience, one group or one directly shared person. Reads enforce
an end that has passed (``src.repositories.artifact_access_ends_pg``); this
module is the write side, shared by the sharing PUT, the visibility route and
the settings PATCH. Every function here runs in the caller's transaction,
under the artifact's reach lock.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from src.artifacts.errors import ArtifactError

PUBLIC_LINK = "public_link"
EVERYONE = "everyone"
GROUP = "group"
USER = "user"

#: An end instruction left out of a request: the stored end is untouched.
#: ``None`` is the explicit clear, which is a different thing.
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
    """An offset-aware ISO 8601 instant, as UTC. A date alone or a time
    without an offset is refused: it would silently pick a zone."""
    if not isinstance(value, str) or not value.strip() or len(value) > _MAX_LEN:
        raise invalid_end("an access end must be an ISO 8601 instant with an offset")
    try:
        moment = datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise invalid_end("an access end must be an ISO 8601 instant with an offset") from exc
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise invalid_end("an access end needs a date, a time and an offset; a date alone or a naive time is refused")
    return moment.astimezone(UTC)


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
    """Which targets still hold stored access once the write lands. ``None``
    means the surface does not know (it cannot change that kind), so end rows
    of that kind are left alone."""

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


def apply_ends(
    conn: Any,
    artifact_id: str,
    instructions: dict[Key, datetime | None],
    presence: Presence,
    *,
    actor_id: str | None,
) -> EndsOutcome:
    """Apply end instructions and drop the end of every target that no longer
    holds access, in the caller's transaction.

    ``instructions`` maps ``(kind, target_id)`` to the new instant, or to
    ``None`` to clear it; a target absent from the map is untouched. A value
    equal to the stored one is a no-op, so a client that echoes back what it
    read, an ended date included, is not refused and does not restart the
    schedule. A set or replaced end must be in the future on the database
    clock and its target must hold stored access once the write lands.

    An elapsed end is recorded as ``artifact.access.ended`` before it is
    replaced or deleted, so the interval is never lost from the audit trail.
    The outcome names the targets whose access this write WIDENS, judged over
    the complete resulting target (no end counts as infinity, an elapsed end
    as inactive): an elapsed end that becomes live, a later end, a cleared
    end. The caller runs the same authorization checks it runs for adding
    that target.
    """
    from src.repositories import artifact_access_ends_repo

    repo = artifact_access_ends_repo()
    now = repo.db_now(conn)
    rows: dict[Key, dict[str, Any]] = {
        (r["target_kind"], r["target_id"]): r for r in repo.list_for(artifact_id, conn=conn)
    }
    outcome = EndsOutcome()

    for key, new in instructions.items():
        row = rows.get(key)
        old = row["ends_at"] if row else None
        if new is None:
            if row is not None:
                repo.record_ended_in(conn, artifact_id, key[0], key[1])
                repo.delete_in(conn, artifact_id, key[0], key[1])
                rows.pop(key)
                outcome.changes.append(_change(key, old, None))
                if presence.has(*key) is not False:
                    outcome.widened.add(key)
            continue
        if row is not None and row["ends_at"] == new:
            continue
        if new <= now:
            raise end_in_past()
        if presence.has(*key) is False:
            raise end_without_access(*key)
        if row is not None:
            repo.record_ended_in(conn, artifact_id, key[0], key[1])
            if row["ended"] or new > row["ends_at"]:
                outcome.widened.add(key)
        repo.set_in(conn, artifact_id, key[0], key[1], new, set_by=actor_id)
        rows[key] = {**(row or {}), "target_kind": key[0], "target_id": key[1], "ends_at": new, "ended": False}
        outcome.changes.append(_change(key, old, new))

    for key, row in list(rows.items()):
        if presence.has(*key) is False:
            repo.record_ended_in(conn, artifact_id, key[0], key[1])
            repo.delete_in(conn, artifact_id, key[0], key[1])
            rows.pop(key)
            outcome.changes.append(_change(key, row["ends_at"], None))

    for key, row in rows.items():
        if row["ends_at"] <= now:
            outcome.inactive.add(key)
    return outcome


def everyone_grant_present(artifact_id: str) -> bool:
    """Whether an ``everyone``-scoped read grant is stored for the artifact."""
    from src.grant_scopes import carrier_group_id, reaches_everyone
    from src.repositories import resource_grants_repo

    carrier = carrier_group_id()
    if carrier is None:
        return False
    return any(
        g.get("resource_id") == artifact_id and reaches_everyone(g, carrier)
        for g in resource_grants_repo().list_all(resource_type="artifact", group_id=carrier)
    )
