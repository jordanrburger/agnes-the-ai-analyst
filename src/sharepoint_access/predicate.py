from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa

from src.models.sharepoint_access import PrincipalKind
from src.sharepoint_access.settings import access_settings
from src.sharepoint_access.store_types import Principal

EMPTY_NO_SNAPSHOT = "no_snapshot"
EMPTY_NEVER_COMPLETE = "never_complete"
EMPTY_STALE = "stale_snapshot"
EMPTY_DISABLED = "disabled"
EMPTY_NO_READER = "no_reader"


@dataclass(frozen=True)
class Principals:
    members: tuple[Principal, ...]
    expires_at: datetime | None
    empty_reason: str | None = None


@dataclass(frozen=True)
class ReadableSets:
    set_ids: tuple[int, ...]
    expires_at: datetime | None

    @property
    def digest(self) -> str:
        return hashlib.sha256(",".join(map(str, self.set_ids)).encode()).hexdigest()[:16]


NO_SETS = ReadableSets(set_ids=(), expires_at=None)


def _empty(reason: str) -> Principals:
    return Principals(members=(), expires_at=None, empty_reason=reason)


def _earliest(*values: datetime | None) -> datetime | None:
    present = [v for v in values if v is not None]
    return min(present) if present else None


def _arrays(principals: tuple[Principal, ...]) -> dict[str, list[str]]:
    return {"ep_kinds": [p.kind for p in principals], "ep_refs": [p.ref for p in principals]}


_PRINCIPALS_JOIN = "unnest(CAST(:ep_kinds AS text[]), CAST(:ep_refs AS text[])) AS ep(kind, ref)"

_IDENTITY_MATCH = (
    "i.user_id = s.user_id AND i.provider_type = :provider_type "
    "AND lower(i.tenant_id) = lower(s.tenant_id) AND lower(i.subject) = s.object_id"
)

_USER_SNAPSHOT = sa.text(
    "SELECT s.generation, s.completed_at, s.account_enabled FROM sp_membership_snapshots s "
    f"JOIN user_external_identities i ON {_IDENTITY_MATCH} "
    "WHERE s.user_id = :user_id"
)

_HAS_IDENTITY = f"EXISTS (SELECT 1 FROM user_external_identities i WHERE {_IDENTITY_MATCH})"
_FRESH = f"{_HAS_IDENTITY} AND s.completed_at >= :stale_before"

_SNAPSHOT_COUNTS = sa.text(
    "SELECT "
    f"count(*) FILTER (WHERE NOT {_HAS_IDENTITY}) AS no_identity, "
    f"count(*) FILTER (WHERE {_HAS_IDENTITY} AND s.completed_at IS NULL) AS never_complete, "
    f"count(*) FILTER (WHERE {_HAS_IDENTITY} AND s.completed_at < :stale_before) AS stale, "
    f"count(*) FILTER (WHERE {_FRESH} AND s.account_enabled IS FALSE) AS disabled, "
    f"count(*) FILTER (WHERE {_FRESH} AND s.account_enabled IS NULL) AS state_unknown, "
    f"count(*) FILTER (WHERE {_FRESH} AND s.account_enabled IS TRUE) AS complete, "
    "count(*) FILTER (WHERE s.last_attempt_status = 'failed') AS last_attempt_failed "
    "FROM sp_membership_snapshots s WHERE lower(s.tenant_id) = :tenant_id"
)

_USER_MEMBERS = sa.text(
    "SELECT principal_kind, principal_ref FROM sp_membership_snapshot_members "
    "WHERE user_id = :user_id AND generation = :generation"
)

_SITE_GROUPS = sa.text(
    "SELECT g.site_id, g.group_id, g.completed_at FROM sp_site_group_snapshots g "
    "WHERE g.status = 'ok' AND g.completed_at >= :fresh_after "
    "AND EXISTS (SELECT 1 FROM sp_site_group_snapshot_members gm "
    f"JOIN {_PRINCIPALS_JOIN} ON (gm.principal_kind, gm.principal_ref) = (ep.kind, ep.ref) "
    "WHERE (gm.connection_id, gm.site_id, gm.group_id, gm.generation) "
    "= (g.connection_id, g.site_id, g.group_id, g.generation))"
)


def _restriction_held_sql(flag: str, policy_list: str) -> str:
    return (
        f"(sp.{flag} IS TRUE AND NOT EXISTS (SELECT 1 FROM sp_site_policy_principals a "
        f"JOIN {_PRINCIPALS_JOIN} ON (a.principal_kind, a.principal_ref) = (ep.kind, ep.ref) "
        f"WHERE (a.connection_id, a.site_id) = (sp.connection_id, sp.site_id) AND a.list = '{policy_list}'))"
    )


def _site_condition_sql() -> str:
    return (
        "NOT EXISTS (SELECT 1 FROM sp_site_policies sp "
        "WHERE (sp.connection_id, sp.site_id) = (s.connection_id, d.site_id) AND sp.status = 'ok' "
        f"AND ({_restriction_held_sql('restricted_access', 'access_allowed')} "
        f"OR {_restriction_held_sql('restricted_discovery', 'root_granted')}))"
    )


def _readable_sets_query() -> sa.TextClause:
    return sa.text(
        "SELECT s.id, LEAST(s.fetched_at, d.delta_synced_at) AS fresh_since "
        "FROM sp_acl_sets s JOIN sp_drives d ON (d.connection_id, d.drive_id) = (s.connection_id, s.drive_id) "
        "WHERE s.status = 'ok' AND s.fetched_at >= :fresh_after "
        "AND d.delta_synced_at IS NOT NULL AND d.delta_synced_at >= :fresh_after "
        "AND EXISTS (SELECT 1 FROM sp_acl_set_principals p "
        f"JOIN {_PRINCIPALS_JOIN} ON (p.principal_kind, p.principal_ref) = (ep.kind, ep.ref) "
        "WHERE p.acl_set_id = s.id AND p.version = s.version) "
        f"AND {_site_condition_sql()} "
        "ORDER BY s.id"
    )


def _provider_type() -> str:
    from app.auth import sso_presets

    return sso_presets.provider_type_of(sso_presets.ENTRA)


def snapshot_counts(conn: Any, tenant_id: str, stale_before: datetime) -> dict[str, int]:
    params = {"tenant_id": tenant_id.lower(), "stale_before": stale_before, "provider_type": _provider_type()}
    row = conn.execute(_SNAPSHOT_COUNTS, params).mappings().one()
    return {key: int(value or 0) for key, value in row.items()}


def effective_principals(conn: Any, user_id: str, *, now: datetime, max_age: timedelta) -> Principals:
    fresh_after = now - max_age
    row = conn.execute(_USER_SNAPSHOT, {"user_id": user_id, "provider_type": _provider_type()}).mappings().one_or_none()
    if row is None:
        return _empty(EMPTY_NO_SNAPSHOT)
    if row["completed_at"] is None:
        return _empty(EMPTY_NEVER_COMPLETE)
    if row["completed_at"] < fresh_after:
        return _empty(EMPTY_STALE)
    if row["account_enabled"] is not True:
        return _empty(EMPTY_DISABLED)
    members = tuple(
        Principal(kind, ref)
        for kind, ref in conn.execute(_USER_MEMBERS, {"user_id": user_id, "generation": row["generation"]})
    )
    if not members:
        return Principals(members=(), expires_at=row["completed_at"] + max_age)
    groups = conn.execute(_SITE_GROUPS, {"fresh_after": fresh_after, **_arrays(members)}).all()
    site_groups = tuple(Principal(PrincipalKind.SP_SITE_GROUP.value, f"{site}|{group}") for site, group, _ in groups)
    expires_at = _earliest(row["completed_at"], *(completed for _, _, completed in groups))
    return Principals(
        members=tuple(sorted(set(members) | set(site_groups))),
        expires_at=None if expires_at is None else expires_at + max_age,
    )


def readable_sp_sets(conn: Any, user_id: str | None, *, now: datetime | None = None) -> ReadableSets:
    if user_id is None:
        return NO_SETS
    now = now or datetime.now(UTC)
    max_age = timedelta(hours=access_settings().max_age_hours)
    principals = effective_principals(conn, user_id, now=now, max_age=max_age)
    if not principals.members:
        return ReadableSets(set_ids=(), expires_at=principals.expires_at)
    rows = conn.execute(_readable_sets_query(), {"fresh_after": now - max_age, **_arrays(principals.members)}).all()
    expires_at = _earliest(principals.expires_at, *(r[1] + max_age for r in rows if r[1] is not None))
    return ReadableSets(set_ids=tuple(int(r[0]) for r in rows), expires_at=expires_at)


def _sets_param(sets: ReadableSets) -> dict[str, list[int]]:
    return {"rs_sp_sets": list(sets.set_ids)}


_BOUND_FILE_IDS = (
    "SELECT b.corpus_file_id FROM sp_file_bindings b "
    "WHERE b.binding_state = 'verified' AND b.acl_set_id = ANY(:rs_sp_sets)"
)


def bound_file_ids_sql(sets: ReadableSets) -> tuple[str, dict[str, Any]]:
    return _BOUND_FILE_IDS, _sets_param(sets)


def bound_file_count_sql(sets: ReadableSets, corpus_param: str) -> tuple[str, dict[str, Any]]:
    text = (
        "SELECT COUNT(*) FROM sp_file_bindings b WHERE b.binding_state = 'verified'"
        f" AND b.acl_set_id = ANY(:rs_sp_sets) AND b.corpus_id = ANY(:{corpus_param})"
    )
    return text, _sets_param(sets)


def bound_file_exists_sql(file_id_col: str, sets: ReadableSets) -> tuple[str, dict[str, Any]]:
    text = (
        f"EXISTS (SELECT 1 FROM sp_file_bindings b WHERE b.corpus_file_id = {file_id_col} "
        "AND b.binding_state = 'verified' AND b.acl_set_id = ANY(:rs_sp_sets))"
    )
    return text, _sets_param(sets)


def collection_has_bound_file_sql(corpus_id_col: str, sets: ReadableSets) -> tuple[str, dict[str, Any]]:
    text = (
        "(SELECT TRUE FROM unnest(CAST(:rs_sp_sets AS bigint[])) AS s(id)"
        " CROSS JOIN LATERAL (SELECT 1 FROM sp_file_bindings b WHERE b.corpus_id = "
        f"{corpus_id_col} AND b.acl_set_id = s.id AND b.binding_state = 'verified' LIMIT 1) AS bound LIMIT 1)"
    )
    return text, _sets_param(sets)


_SCOPE_PROBE = """
SELECT DISTINCT
    p.drive_id,
    d.depth,
    array_to_string(p.segments[1:d.depth], '/') AS prefix
FROM (
    SELECT DISTINCT
        b.drive_id,
        (string_to_array(COALESCE(f.path, ''), '/'))[1:cardinality(string_to_array(COALESCE(f.path, ''), '/')) - 1]
            AS segments
    FROM {files} JOIN sp_file_bindings b ON b.corpus_file_id = f.id
    WHERE f.corpus_id = :cid
      AND f.sp_origin = 'sharepoint'
      AND b.drive_id = ANY(CAST(:drives AS text[]))
) p
CROSS JOIN unnest(CAST(:depths AS int[])) AS d(depth)
WHERE d.depth = 0 OR cardinality(p.segments) >= d.depth
"""


def scope_probe_sql(files_sql: str) -> str:
    return _SCOPE_PROBE.format(files=files_sql)
