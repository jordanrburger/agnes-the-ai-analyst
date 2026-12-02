from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.repositories import artifact_access_ends_pg as _ends
from src.repositories.artifact_previews_pg import REQUEUEABLE_SQL

STATEMENT_TIMEOUT_MS = 5000
INVENTORY_TIMEOUT_MS = 15000
LIST_LIMIT = 20

_PUBLIC_ENDED = (
    "a.id IN (SELECT ae.artifact_id FROM artifact_access_ends ae WHERE ae.target_kind = 'public_link' "
    "AND ae.target_id = '' AND ae.ends_at <= CAST(:at AS timestamptz))"
)
_PUBLIC_ACTIVE = f"(a.visibility = 'public' AND NOT ({_PUBLIC_ENDED}))"
_AT = "CAST(:at AS timestamptz)"


def _everyone_active(grant_clock: str) -> str:
    return (
        "((a.visibility = 'instance' AND a.instance_audience = 'everyone' AND NOT (a.id IN (SELECT ae.artifact_id "
        "FROM artifact_access_ends ae WHERE ae.target_kind = 'everyone' AND ae.target_id = '' "
        f"AND ae.ends_at <= {_AT}))) "
        "OR a.id IN (SELECT rg.resource_id FROM resource_grants rg WHERE rg.resource_type = 'artifact' "
        f"AND rg.scope = 'everyone' AND {_ends.resource_grant_live('rg', grant_clock)}))"
    )


_EVERYONE_ACTIVE = _everyone_active(_ends.NOW_SQL)
_INVENTORY_EVERYONE = _everyone_active(_AT)
_SHARED = (
    "(a.id IN (SELECT rg.resource_id FROM resource_grants rg WHERE rg.resource_type = 'artifact' "
    f"AND rg.scope IS DISTINCT FROM 'everyone' AND {_ends.resource_grant_live('rg')}) "
    "OR a.id IN (SELECT ag.artifact_id FROM artifact_grants ag "
    f"WHERE {_ends.group_live('ag.artifact_id', 'ag.group_id')}) "
    "OR a.id IN (SELECT ug.artifact_id FROM artifact_user_grants ug "
    f"WHERE {_ends.user_live('ug.artifact_id', 'ug.user_id')}))"
)
_ACTIVE_GUEST = "(g.revoked_at IS NULL AND g.expires_at > CAST(:at AS timestamptz))"
_GROUPS_ACTIVE = (
    "(a.id IN (SELECT rg.resource_id FROM resource_grants rg WHERE rg.resource_type = 'artifact' "
    f"AND rg.scope IS NULL AND {_ends.resource_grant_live('rg', _AT)}) "
    "OR a.id IN (SELECT ag.artifact_id FROM artifact_grants ag "
    f"WHERE {_ends.group_live('ag.artifact_id', 'ag.group_id', _AT)}))"
)
_PEOPLE_ACTIVE = (
    "a.id IN (SELECT ug.artifact_id FROM artifact_user_grants ug "
    f"WHERE {_ends.user_live('ug.artifact_id', 'ug.user_id', _AT)})"
)
_LIVE_ARTIFACT = "a.status <> 'trashed' AND a.import_state IS NULL"
_CURRENT_SNAPSHOT = (
    "a.data_mode = 'shared' AND a.data_identity_user_id IS NOT NULL"
    " AND s.refreshed_by = a.data_identity_user_id"
    " AND COALESCE(s.data_generation, 0) = COALESCE(a.data_generation, 0)"
    " AND s.queries_hash = (SELECT hv.queries_hash FROM artifact_versions hv"
    " WHERE hv.artifact_id = a.id AND hv.number = a.head_version)"
)
_OUTSIDE = (
    "WITH out AS (SELECT a.id, a.owner_user_id, a.password_hash IS NOT NULL AS password,"
    " COALESCE(a.data_mode, 'none') AS data_mode,"
    " {public} AS public_active,"
    " a.id IN (SELECT g.artifact_id FROM artifact_guests g WHERE {guest})"
    " AS guests FROM artifacts a LEFT JOIN users ou ON ou.id = a.owner_user_id WHERE {live}{search}),"
    " picked AS (SELECT * FROM out WHERE public_active OR guests)"
)
_PUBLISH_ACTIONS = ("artifact.create", "artifact.version.submit", "artifact.working_copy.publish")


def _captured(conn: Connection) -> datetime:
    return conn.execute(sa.text("SELECT clock_timestamp()")).scalar_one()


def _outside_sql(search: str = "") -> str:
    return _OUTSIDE.format(public=_PUBLIC_ACTIVE, guest=_ACTIVE_GUEST, live=_LIVE_ARTIFACT, search=search)


def _search_terms(q: str | None, titles: bool) -> tuple[str, dict[str, Any]]:
    from src.repositories.artifacts_pg import _ACCENTED, _UNACCENTED, _escape_like, _fold

    terms = (q or "").split()
    if not terms:
        return "", {}
    haystack = "COALESCE(ou.name, '') || ' ' || COALESCE(ou.email, '') || ' ' || a.id"
    if titles:
        haystack += " || ' ' || COALESCE(a.title, '')"
    folded = f"lower(translate({haystack}, :acc, :unacc))"
    params: dict[str, Any] = {"acc": _ACCENTED, "unacc": _UNACCENTED}
    clauses = []
    for index, term in enumerate(terms):
        params[f"term{index}"] = f"%{_escape_like(_fold(term).lower())}%"
        clauses.append(f"{folded} LIKE :term{index} ESCAPE '\\'")
    return " AND " + " AND ".join(clauses), params


def _int(value: Any) -> int:
    return int(value or 0)


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


class InventoryTooLarge(Exception):
    def __init__(self, artifacts: int, cap: int) -> None:
        super().__init__(f"{artifacts} artifacts exceed the inventory cap of {cap}")
        self.artifacts = artifacts
        self.cap = cap


def _inventory_row(row: Any) -> dict[str, Any]:
    return {
        "artifact_id": row["id"],
        "title": row["title"],
        "content_kind": row["content_kind"],
        "space": bool(row["space"]),
        "status": row["status"],
        "import_state": row["import_state"],
        "origin": row["origin"],
        "owner_user_id": row["owner_user_id"],
        "owner_found": row["owner_found"] is not None,
        "owner_name": row["owner_name"],
        "owner_email": row["owner_email"],
        "owner_kind": row["owner_kind"],
        "owner_active": row["owner_active"],
        "public_link": bool(row["public_active"]),
        "password": bool(row["password"]),
        "everyone": bool(row["everyone"]),
        "groups": bool(row["groups_active"]),
        "people": bool(row["people_active"]),
        "guests": bool(row["guests"]),
        "data_mode": row["data_mode"],
        "readership_enabled": bool(row["readership_enabled"]),
        "created_at": row["created_at"],
        "original_created_at": row["original_created_at"],
        "original_updated_at": row["original_updated_at"],
        "last_edited_at": row["last_edited_at"],
        "updated_at": row["updated_at"],
        "content_edited_at": row["content_edited_at"],
        "last_version_number": row["last_version_number"],
        "last_version_at": row["last_version_at"],
        "opens": _int(row["opens"]),
        "readers": _int(row["readers"]),
        "last_opened_at": row["last_opened_at"],
    }


class ArtifactsOverviewPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def _run(self, fn: Any, *args: Any, timeout_ms: int = STATEMENT_TIMEOUT_MS, isolation: str | None = None) -> Any:
        with self._engine.connect() as conn:
            if isolation is not None:
                conn.execution_options(isolation_level=isolation)
            with conn.begin():
                conn.execute(sa.text(f"SET LOCAL statement_timeout = {int(timeout_ms)}"))
                conn.execute(sa.text("SET LOCAL TRANSACTION READ ONLY"))
                return fn(conn, *args)

    def usage(self, since: datetime, weeks_since: datetime) -> dict[str, Any]:
        return self._run(self._usage, since, weeks_since)

    def exposure(
        self,
        since: datetime,
        offset: int = 0,
        limit: int = LIST_LIMIT,
        q: str | None = None,
        titles: bool = False,
    ) -> dict[str, Any]:
        return self._run(self._exposure, since, offset, limit, q, titles)

    def live_data(self) -> dict[str, Any]:
        return self._run(self._live_data)

    def reading(self, since: datetime) -> dict[str, Any]:
        return self._run(self._reading, since)

    def services(self, render_since: datetime) -> dict[str, Any]:
        return self._run(self._services, render_since)

    def attention(self, stalled_after_s: int) -> dict[str, Any]:
        return self._run(self._attention, stalled_after_s)

    def inventory(self, since: datetime, cap: int) -> dict[str, Any]:
        return self._run(self._inventory, since, cap, timeout_ms=INVENTORY_TIMEOUT_MS, isolation="REPEATABLE READ")

    @staticmethod
    def _inventory(conn: Connection, since: datetime, cap: int) -> dict[str, Any]:
        at = _captured(conn)
        artifacts = _int(conn.execute(sa.text("SELECT count(*) FROM artifacts")).scalar_one())
        if artifacts > cap:
            raise InventoryTooLarge(artifacts, cap)
        rows = (
            conn.execute(
                sa.text(
                    "SELECT a.id, a.title, a.content_kind, a.status, a.import_state, a.origin, a.owner_user_id,"
                    " ou.id AS owner_found, ou.name AS owner_name, ou.email AS owner_email, ou.kind AS owner_kind,"
                    " ou.active AS owner_active, a.password_hash IS NOT NULL AS password,"
                    " COALESCE(a.data_mode, 'none') AS data_mode, a.readership_enabled,"
                    " a.created_at, a.original_created_at, a.original_updated_at, a.last_edited_at, a.updated_at,"
                    f" {_PUBLIC_ACTIVE} AS public_active, {_INVENTORY_EVERYONE} AS everyone,"
                    f" {_GROUPS_ACTIVE} AS groups_active, {_PEOPLE_ACTIVE} AS people_active,"
                    f" a.id IN (SELECT g.artifact_id FROM artifact_guests g WHERE {_ACTIVE_GUEST}) AS guests,"
                    " EXISTS (SELECT 1 FROM artifact_spaces sp WHERE sp.artifact_id = a.id) AS space,"
                    " GREATEST(hv.finalized_at, pg.page_updated_at, a.created_at) AS content_edited_at,"
                    " lv.number AS last_version_number, lv.finalized_at AS last_version_at,"
                    " rd.opens, rd.readers, lo.read_at AS last_opened_at"
                    " FROM artifacts a LEFT JOIN users ou ON ou.id = a.owner_user_id"
                    " LEFT JOIN artifact_versions hv ON hv.artifact_id = a.id AND hv.number = a.head_version"
                    " LEFT JOIN (SELECT cp.artifact_id, max(cp.updated_at) AS page_updated_at FROM artifact_pages cp"
                    " WHERE cp.kind = 'page' AND cp.head_version IS NOT NULL GROUP BY cp.artifact_id) pg"
                    " ON pg.artifact_id = a.id"
                    " LEFT JOIN (SELECT r.artifact_id, count(*) AS opens,"
                    " count(DISTINCT r.user_id) FILTER (WHERE r.named AND r.user_id IS NOT NULL)"
                    " + count(DISTINCT r.guest_id) AS readers"
                    " FROM artifact_reads r WHERE r.read_at >= :since GROUP BY r.artifact_id) rd"
                    " ON rd.artifact_id = a.id"
                    " LEFT JOIN LATERAL (SELECT v.number, v.finalized_at FROM artifact_versions v"
                    " WHERE v.artifact_id = a.id AND v.state = 'live' AND v.finalized_at IS NOT NULL"
                    " ORDER BY v.number DESC LIMIT 1) lv ON TRUE"
                    " LEFT JOIN LATERAL (SELECT r.read_at FROM artifact_reads r WHERE r.artifact_id = a.id"
                    " ORDER BY r.read_at DESC LIMIT 1) lo ON TRUE"
                    " ORDER BY a.id"
                ),
                {"since": since, "at": at},
            )
            .mappings()
            .all()
        )
        if len(rows) > cap:
            raise InventoryTooLarge(len(rows), cap)
        reads_from = conn.execute(sa.text("SELECT min(read_at) FROM artifact_reads")).scalar_one()
        return {"at": at, "rows": [_inventory_row(row) for row in rows], "reads_from": reads_from}

    @staticmethod
    def _usage(conn: Connection, since: datetime, weeks_since: datetime) -> dict[str, Any]:
        totals = (
            conn.execute(
                sa.text(
                    "WITH stored AS ("
                    " SELECT artifact_id, html_bytes + source_bytes + workbook_bytes AS bytes FROM artifact_versions"
                    " UNION ALL"
                    " SELECT p.artifact_id, v.html_bytes + v.source_bytes FROM artifact_pages p"
                    " JOIN artifact_page_versions v ON v.page_id = p.id WHERE v.state = 'live' AND p.kind = 'page'),"
                    " kept AS (SELECT count(*) AS versions, COALESCE(sum(bytes), 0) AS bytes FROM stored),"
                    " owned AS (SELECT count(*) AS artifacts, count(*) FILTER (WHERE status = 'trashed') AS trashed,"
                    " count(DISTINCT owner_user_id) AS owners,"
                    " count(*) FILTER (WHERE created_at >= :since) AS created_in_window FROM artifacts)"
                    " SELECT owned.artifacts, owned.trashed, owned.owners, owned.created_in_window,"
                    " (SELECT count(*) FROM artifact_versions WHERE finalized_at >= :since) AS versions_in_window,"
                    " kept.versions, kept.bytes FROM owned, kept"
                ),
                {"since": since},
            )
            .mappings()
            .one()
        )
        weekly = conn.execute(
            sa.text(
                "WITH weeks AS (SELECT generate_series(date_trunc('week', CAST(:w AS timestamptz)),"
                " date_trunc('week', now()), interval '1 week') AS week),"
                " made AS (SELECT date_trunc('week', created_at) AS week, count(*) AS n FROM artifacts"
                " WHERE created_at >= date_trunc('week', CAST(:w AS timestamptz)) GROUP BY 1),"
                " published AS (SELECT date_trunc('week', finalized_at) AS week, count(*) AS n FROM artifact_versions"
                " WHERE finalized_at >= date_trunc('week', CAST(:w AS timestamptz)) GROUP BY 1)"
                " SELECT w.week, COALESCE(made.n, 0) AS created, COALESCE(published.n, 0) AS versions"
                " FROM weeks w LEFT JOIN made ON made.week = w.week LEFT JOIN published ON published.week = w.week"
                " ORDER BY w.week"
            ),
            {"w": weeks_since},
        ).all()
        owners = (
            conn.execute(
                sa.text(
                    "WITH stored AS ("
                    " SELECT artifact_id, html_bytes + source_bytes + workbook_bytes AS bytes FROM artifact_versions"
                    " UNION ALL"
                    " SELECT p.artifact_id, v.html_bytes + v.source_bytes FROM artifact_pages p"
                    " JOIN artifact_page_versions v ON v.page_id = p.id WHERE v.state = 'live' AND p.kind = 'page'),"
                    " per_artifact AS (SELECT artifact_id, count(*) AS versions, sum(bytes) AS bytes FROM stored"
                    " GROUP BY artifact_id),"
                    " per_owner AS (SELECT a.owner_user_id, count(*) AS artifacts,"
                    " COALESCE(sum(s.versions), 0) AS versions, COALESCE(sum(s.bytes), 0) AS bytes"
                    " FROM artifacts a LEFT JOIN per_artifact s ON s.artifact_id = a.id GROUP BY a.owner_user_id),"
                    " authored AS (SELECT a.owner_user_id, count(*) AS versions,"
                    " count(*) FILTER (WHERE v.author_agent_id IS NOT NULL) AS agent_versions,"
                    " max(v.finalized_at) AS last_publish"
                    " FROM artifact_versions v JOIN artifacts a ON a.id = v.artifact_id"
                    " WHERE v.finalized_at IS NOT NULL GROUP BY a.owner_user_id)"
                    " SELECT o.owner_user_id, o.artifacts, o.versions, o.bytes, u.name, u.email, u.kind, u.active,"
                    " au.versions AS published, au.agent_versions, au.last_publish,"
                    " count(*) OVER () AS total"
                    " FROM per_owner o LEFT JOIN users u ON u.id = o.owner_user_id"
                    " LEFT JOIN authored au ON au.owner_user_id = o.owner_user_id"
                    " ORDER BY o.bytes DESC, o.artifacts DESC, o.owner_user_id LIMIT :limit"
                ),
                {"limit": LIST_LIMIT},
            )
            .mappings()
            .all()
        )
        surfaces = (
            conn.execute(
                sa.text(
                    "WITH win AS (SELECT v.artifact_id, v.number, v.author_user_id, v.author_agent_id"
                    " FROM artifact_versions v WHERE v.finalized_at >= :since),"
                    " pub AS (SELECT DISTINCT ON (l.resource, l.num) l.resource, l.num, l.client_kind, l.action,"
                    " l.params FROM (SELECT al.resource, al.client_kind, al.action, al.params, al.timestamp,"
                    " CASE WHEN al.action = 'artifact.create' THEN 1"
                    " WHEN al.action = 'artifact.working_copy.publish' AND (al.params->>'version') ~ '^[0-9]+$'"
                    " THEN (al.params->>'version')::int"
                    " WHEN (al.params->>'number') ~ '^[0-9]+$' THEN (al.params->>'number')::int END AS num"
                    " FROM audit_log al WHERE al.timestamp >= :since AND al.action = ANY(:actions)"
                    " AND al.params->>'status' IS NULL) l WHERE l.num IS NOT NULL"
                    " ORDER BY l.resource, l.num, l.timestamp DESC),"
                    " classified AS (SELECT w.author_user_id,"
                    " CASE WHEN p.resource IS NULL THEN 'unknown'"
                    " WHEN p.client_kind = 'web' THEN 'web_session' WHEN p.client_kind = 'mcp' THEN 'mcp'"
                    " WHEN p.client_kind IN ('cli', 'api') THEN 'cli_api'"
                    " WHEN p.client_kind = 'scheduler' THEN 'scheduler' ELSE 'unknown' END AS channel,"
                    " CASE WHEN p.client_kind = 'web' THEN CASE"
                    " WHEN p.action = 'artifact.working_copy.publish' OR p.params->>'operation' = 'edit' THEN 'editor'"
                    " WHEN p.params->>'source' = 'chat_session_file' THEN 'chat_file' ELSE 'other' END END"
                    " AS web_detail,"
                    " CASE WHEN w.author_agent_id IS NULL THEN 'person'"
                    " WHEN EXISTS (SELECT 1 FROM personal_agents pa WHERE pa.agent_id = w.author_agent_id)"
                    " THEN 'personal_agent' ELSE 'agent' END AS author"
                    " FROM win w LEFT JOIN pub p ON p.resource = w.artifact_id AND p.num = w.number)"
                    " SELECT channel, web_detail, author, count(*) AS versions,"
                    " count(DISTINCT author_user_id) AS people"
                    " FROM classified GROUP BY channel, web_detail, author"
                    " ORDER BY versions DESC, channel, author"
                ),
                {"since": since, "actions": list(_PUBLISH_ACTIONS)},
            )
            .mappings()
            .all()
        )
        personal = (
            conn.execute(
                sa.text(
                    "SELECT (SELECT count(DISTINCT user_id) FROM personal_agents WHERE state = 'active') AS enabled,"
                    " (SELECT count(DISTINCT r.owner_user_id) FROM agent_runs r"
                    " JOIN personal_agents pa ON pa.agent_id = r.agent_id"
                    " WHERE r.started_at >= :since) AS with_run"
                ),
                {"since": since},
            )
            .mappings()
            .one()
        )
        kinds = (
            conn.execute(
                sa.text(
                    f"SELECT count(*) FILTER (WHERE a.content_kind = 'document' AND s.artifact_id IS NULL) AS document,"
                    " count(*) FILTER (WHERE a.content_kind = 'sheet') AS sheet,"
                    " count(*) FILTER (WHERE s.artifact_id IS NOT NULL) AS space"
                    f" FROM artifacts a LEFT JOIN artifact_spaces s ON s.artifact_id = a.id WHERE {_LIVE_ARTIFACT}"
                )
            )
            .mappings()
            .one()
        )
        return {
            "totals": {k: _int(v) for k, v in totals.items()},
            "weekly": [
                {"week": row.week.strftime("%G-W%V"), "created": _int(row.created), "versions": _int(row.versions)}
                for row in weekly
            ],
            "owners": [
                {
                    "user_id": row["owner_user_id"],
                    "name": row["name"],
                    "email": row["email"],
                    "kind": row["kind"],
                    "active": row["active"],
                    "artifacts": _int(row["artifacts"]),
                    "versions": _int(row["versions"]),
                    "bytes": _int(row["bytes"]),
                    "published": _int(row["published"]),
                    "agent_versions": _int(row["agent_versions"]),
                    "last_publish": _iso(row["last_publish"]),
                }
                for row in owners
            ],
            "owners_total": _int(owners[0]["total"]) if owners else 0,
            "surfaces": [
                {
                    "channel": row["channel"],
                    "web_detail": row["web_detail"],
                    "author": row["author"],
                    "versions": _int(row["versions"]),
                    "people": _int(row["people"]),
                }
                for row in surfaces
            ],
            "personal_agent": {
                "enabled_people": _int(personal["enabled"]),
                "people_with_run": _int(personal["with_run"]),
            },
            "by_kind": {k: _int(v) for k, v in kinds.items()},
        }

    @staticmethod
    def _exposure(
        conn: Connection, since: datetime, offset: int, limit: int, q: str | None, titles: bool
    ) -> dict[str, Any]:
        at = _captured(conn)
        search, search_params = _search_terms(q, titles)
        tiles = (
            conn.execute(
                sa.text(
                    "WITH levels AS (SELECT a.id, a.password_hash IS NOT NULL AS password,"
                    " COALESCE(a.data_mode, 'none') <> 'none' AS live,"
                    f" {_PUBLIC_ACTIVE} AS public_active, {_EVERYONE_ACTIVE} AS everyone, {_SHARED} AS shared"
                    f" FROM artifacts a WHERE {_LIVE_ARTIFACT})"
                    " SELECT count(*) FILTER (WHERE public_active) AS public_link,"
                    " count(*) FILTER (WHERE public_active AND password) AS with_password,"
                    " count(*) FILTER (WHERE public_active AND NOT password) AS without_password,"
                    " count(*) FILTER (WHERE public_active AND live) AS with_live_data,"
                    " count(*) FILTER (WHERE NOT public_active AND everyone) AS instance,"
                    " count(*) FILTER (WHERE NOT public_active AND NOT everyone AND shared) AS groups_or_people,"
                    " count(*) FILTER (WHERE NOT public_active AND NOT everyone AND NOT shared) AS private"
                    " FROM levels"
                ),
                {"at": at},
            )
            .mappings()
            .one()
        )
        guests = (
            conn.execute(
                sa.text(
                    "SELECT count(DISTINCT g.artifact_id) AS with_guests, count(*) AS active_guests"
                    f" FROM artifact_guests g JOIN artifacts a ON a.id = g.artifact_id"
                    f" WHERE {_ACTIVE_GUEST} AND {_LIVE_ARTIFACT}"
                ),
                {"at": at},
            )
            .mappings()
            .one()
        )
        outside = (
            conn.execute(
                sa.text(
                    f"{_outside_sql(search)},"
                    " reads AS (SELECT r.artifact_id, count(*) AS read_events,"
                    " count(*) FILTER (WHERE r.anonymous) AS anonymous_read_events FROM artifact_reads r"
                    " WHERE r.read_at >= :since AND r.artifact_id IN (SELECT id FROM picked) GROUP BY r.artifact_id),"
                    " top AS (SELECT p.*, COALESCE(rd.read_events, 0) AS read_events,"
                    " COALESCE(rd.anonymous_read_events, 0) AS anonymous_read_events, count(*) OVER () AS total"
                    " FROM picked p LEFT JOIN reads rd ON rd.artifact_id = p.id"
                    " ORDER BY COALESCE(rd.read_events, 0) DESC, p.id LIMIT :limit OFFSET :offset)"
                    " SELECT top.*, u.name AS owner_name, u.email AS owner_email,"
                    " ch.user_id AS changed_by, ch.timestamp AS changed_at, cu.name AS changed_by_name"
                    " FROM top LEFT JOIN users u ON u.id = top.owner_user_id"
                    " LEFT JOIN LATERAL (SELECT al.user_id, al.timestamp FROM audit_log al"
                    " WHERE al.resource = top.id AND al.action = 'artifact.visibility.update'"
                    " ORDER BY al.timestamp DESC LIMIT 1) ch ON TRUE"
                    " LEFT JOIN users cu ON cu.id = ch.user_id"
                    " ORDER BY top.read_events DESC, top.id"
                ),
                {"since": since, "at": at, "limit": int(limit), "offset": max(0, int(offset)), **search_params},
            )
            .mappings()
            .all()
        )
        total = (
            outside[0]["total"]
            if outside
            else conn.execute(
                sa.text(f"{_outside_sql(search)} SELECT count(*) FROM picked"), {"at": at, **search_params}
            ).scalar_one()
        )
        return {
            "tiles": {**{k: _int(v) for k, v in tiles.items()}, **{k: _int(v) for k, v in guests.items()}},
            "outside": [
                {
                    "artifact_id": row["id"],
                    "owner_user_id": row["owner_user_id"],
                    "owner_name": row["owner_name"],
                    "owner_email": row["owner_email"],
                    "level": "public_link" if row["public_active"] else "guests",
                    "guests": bool(row["guests"]),
                    "password": bool(row["password"]),
                    "live_data": row["data_mode"] != "none",
                    "last_requested_change": (
                        {"by": row["changed_by_name"] or row["changed_by"], "at": _iso(row["changed_at"])}
                        if row["changed_at"] is not None
                        else None
                    ),
                    "read_events_in_window": _int(row["read_events"]),
                    "anonymous_read_events": _int(row["anonymous_read_events"]),
                }
                for row in outside
            ],
            "outside_total": _int(total),
        }

    @staticmethod
    def _live_data(conn: Connection) -> dict[str, Any]:
        latest = (
            "WITH latest AS (SELECT s.artifact_id, s.last_error IS NOT NULL AS failing, s.refreshed_at"
            " FROM artifact_data_snapshots s JOIN artifacts a ON a.id = s.artifact_id"
            f" WHERE {_LIVE_ARTIFACT} AND {_CURRENT_SNAPSHOT}),"
            " per_artifact AS (SELECT artifact_id, bool_or(failing) AS failing, max(refreshed_at) AS last_success"
            " FROM latest GROUP BY artifact_id)"
        )
        tiles = (
            conn.execute(
                sa.text(
                    f"{latest} SELECT"
                    f" (SELECT count(*) FROM artifacts a WHERE {_LIVE_ARTIFACT} AND COALESCE(a.data_mode, 'none') = 'none')"
                    " AS none,"
                    f" (SELECT count(*) FROM artifacts a WHERE {_LIVE_ARTIFACT} AND a.data_mode = 'shared') AS shared,"
                    f" (SELECT count(*) FROM artifacts a WHERE {_LIVE_ARTIFACT} AND a.data_mode = 'viewer') AS viewer,"
                    " (SELECT count(*) FROM per_artifact WHERE failing) AS latest_attempt_failed,"
                    " (SELECT EXTRACT(EPOCH FROM now() - min(last_success)) FROM per_artifact WHERE failing)"
                    " AS oldest_failing_success_age_s"
                )
            )
            .mappings()
            .one()
        )
        identities = (
            conn.execute(
                sa.text(
                    f"{latest} SELECT a.data_identity_user_id AS user_id, u.name, u.email, u.active,"
                    " CASE WHEN jsonb_typeof(u.artifact_audience_group_ids) = 'array'"
                    " THEN jsonb_array_length(u.artifact_audience_group_ids) END AS audience_groups,"
                    " count(*) AS artifacts, count(*) FILTER (WHERE pa.failing) AS failing,"
                    " EXTRACT(EPOCH FROM now() - max(pa.last_success)) AS last_success_age_s,"
                    " count(*) OVER () AS total"
                    " FROM artifacts a LEFT JOIN users u ON u.id = a.data_identity_user_id"
                    " LEFT JOIN per_artifact pa ON pa.artifact_id = a.id"
                    f" WHERE {_LIVE_ARTIFACT} AND a.data_mode = 'shared' AND a.data_identity_user_id IS NOT NULL"
                    " GROUP BY a.data_identity_user_id, u.name, u.email, u.active, u.artifact_audience_group_ids"
                    " ORDER BY count(*) DESC, a.data_identity_user_id LIMIT :limit"
                ),
                {"limit": LIST_LIMIT},
            )
            .mappings()
            .all()
        )
        review = conn.execute(
            sa.text(
                "SELECT v.code_review_state AS state, count(*) AS versions,"
                " min(COALESCE(v.code_review_requested_at, v.finalized_at)) AS oldest"
                " FROM artifact_versions v JOIN artifacts a ON a.id = v.artifact_id"
                f" WHERE v.code_review_state IS NOT NULL AND {_LIVE_ARTIFACT} GROUP BY v.code_review_state"
            )
        ).all()
        held = [row.oldest for row in review if row.state == "needs_admin" and row.oldest is not None]
        age = tiles["oldest_failing_success_age_s"]
        return {
            "tiles": {
                "none": _int(tiles["none"]),
                "shared": _int(tiles["shared"]),
                "viewer": _int(tiles["viewer"]),
                "latest_attempt_failed": _int(tiles["latest_attempt_failed"]),
                "oldest_failing_success_age_s": float(age) if age is not None else None,
            },
            "identities": [
                {
                    "user_id": row["user_id"],
                    "name": row["name"],
                    "email": row["email"],
                    "active": row["active"],
                    "artifacts": _int(row["artifacts"]),
                    "audience_groups": row["audience_groups"],
                    "failing": _int(row["failing"]),
                    "last_success_age_s": (
                        float(row["last_success_age_s"]) if row["last_success_age_s"] is not None else None
                    ),
                }
                for row in identities
            ],
            "identities_total": _int(identities[0]["total"]) if identities else 0,
            "code_review": {
                "by_state": {str(row.state): _int(row.versions) for row in review},
                "oldest_held": _iso(min(held)) if held else None,
            },
        }

    @staticmethod
    def _reading(conn: Connection, since: datetime) -> dict[str, Any]:
        weekly = conn.execute(
            sa.text(
                "SELECT date_trunc('week', r.read_at) AS week, count(*) AS read_events,"
                " count(DISTINCT r.user_id) FILTER (WHERE r.named AND r.user_id IS NOT NULL) AS named_readers,"
                " count(DISTINCT r.guest_id) FILTER (WHERE r.guest_id IS NOT NULL) AS guest_readers,"
                " count(*) FILTER (WHERE r.anonymous) AS anonymous_read_events"
                " FROM artifact_reads r WHERE r.read_at >= :since GROUP BY 1 ORDER BY 1"
            ),
            {"since": since},
        ).all()
        visits = (
            conn.execute(
                sa.text(
                    "SELECT count(*) AS visits, count(*) FILTER (WHERE interacted) AS engaged_visits,"
                    " percentile_cont(0.5) WITHIN GROUP (ORDER BY active_seconds) AS median_active_s,"
                    " percentile_cont(0.5) WITHIN GROUP (ORDER BY scroll_max_pct) AS median_scroll_pct"
                    " FROM artifact_visits WHERE started_at >= :since"
                ),
                {"since": since},
            )
            .mappings()
            .one()
        )
        utm = conn.execute(
            sa.text(
                "SELECT utm_source, count(*) AS visits FROM artifact_visits"
                " WHERE started_at >= :since AND utm_source IS NOT NULL"
                " GROUP BY utm_source ORDER BY count(*) DESC, utm_source LIMIT 10"
            ),
            {"since": since},
        ).all()
        social = (
            conn.execute(
                sa.text(
                    "SELECT (SELECT count(*) FROM artifact_watches) AS watches,"
                    " (SELECT count(*) FROM artifact_follows WHERE state = 'active') AS follows,"
                    " (SELECT count(*) FROM artifact_webhooks WHERE active) AS webhooks,"
                    " (SELECT count(*) FROM artifact_comment_threads WHERE created_at >= :since)"
                    " + (SELECT count(*) FROM artifact_comment_replies WHERE created_at >= :since) AS comments,"
                    " (SELECT count(*) FROM artifact_decisions WHERE created_at >= :since) AS decisions,"
                    f" (SELECT count(*) FROM artifacts a WHERE a.created_at >= :since AND {_LIVE_ARTIFACT}"
                    " AND NOT EXISTS (SELECT 1 FROM artifact_reads r WHERE r.artifact_id = a.id))"
                    " AS published_never_read,"
                    " (SELECT min(read_at) FROM artifact_reads) AS reads_from,"
                    " (SELECT min(started_at) FROM artifact_visits) AS visits_from"
                ),
                {"since": since},
            )
            .mappings()
            .one()
        )
        top = (
            conn.execute(
                sa.text(
                    "SELECT r.artifact_id, count(*) AS read_events,"
                    " count(*) FILTER (WHERE r.anonymous) AS anonymous_read_events"
                    f" FROM artifact_reads r JOIN artifacts a ON a.id = r.artifact_id"
                    f" WHERE r.read_at >= :since AND {_LIVE_ARTIFACT}"
                    " GROUP BY r.artifact_id ORDER BY count(*) DESC, r.artifact_id LIMIT :limit"
                ),
                {"since": since, "limit": LIST_LIMIT},
            )
            .mappings()
            .all()
        )
        return {
            "weekly": [
                {
                    "week": row.week.strftime("%G-W%V"),
                    "read_events": _int(row.read_events),
                    "named_readers": _int(row.named_readers),
                    "guest_readers": _int(row.guest_readers),
                    "anonymous_read_events": _int(row.anonymous_read_events),
                }
                for row in weekly
            ],
            "visits": _int(visits["visits"]),
            "engaged_visits": _int(visits["engaged_visits"]),
            "median_active_s": float(visits["median_active_s"]) if visits["median_active_s"] is not None else None,
            "median_scroll_pct": (
                float(visits["median_scroll_pct"]) if visits["median_scroll_pct"] is not None else None
            ),
            "utm_sources": [{"source": row.utm_source, "visits": _int(row.visits)} for row in utm],
            "watches": _int(social["watches"]),
            "follows": _int(social["follows"]),
            "webhooks": _int(social["webhooks"]),
            "comments": _int(social["comments"]),
            "decisions": _int(social["decisions"]),
            "published_never_read": _int(social["published_never_read"]),
            "reads_from": _iso(social["reads_from"]),
            "visits_from": _iso(social["visits_from"]),
            "top_read": [
                {
                    "artifact_id": row["artifact_id"],
                    "read_events": _int(row["read_events"]),
                    "anonymous_read_events": _int(row["anonymous_read_events"]),
                }
                for row in top
            ],
        }

    @staticmethod
    def _services(conn: Connection, render_since: datetime) -> dict[str, Any]:
        queue = (
            conn.execute(
                sa.text(
                    "SELECT count(*) FILTER (WHERE status = 'queued') AS queued,"
                    " count(*) FILTER (WHERE status = 'running') AS running,"
                    " EXTRACT(EPOCH FROM now() - min(queued_at) FILTER (WHERE status = 'queued')) AS oldest"
                    " FROM artifact_previews WHERE status IN ('queued', 'running')"
                )
            )
            .mappings()
            .one()
        )
        failed = conn.execute(
            sa.text(
                "SELECT count(*) FROM artifact_previews pv JOIN artifacts a ON a.id = pv.artifact_id"
                f" WHERE pv.status = 'failed' AND pv.version_number = a.head_version AND {_LIVE_ARTIFACT}"
            )
        ).scalar_one()
        missing = conn.execute(
            sa.text(
                "SELECT count(*) AS heads,"
                f" count(*) FILTER (WHERE pv.artifact_id IS NULL OR {REQUEUEABLE_SQL}) AS backfill"
                " FROM artifacts a"
                " JOIN artifact_versions hv ON hv.artifact_id = a.id AND hv.number = a.head_version"
                " LEFT JOIN artifact_previews pv ON pv.artifact_id = a.id AND pv.version_number = a.head_version"
                f" WHERE {_LIVE_ARTIFACT} AND hv.state = 'live' AND a.cover_key IS NULL AND hv.cover_key IS NULL"
                " AND COALESCE(a.data_mode, 'none') IN ('none', 'shared')"
                " AND NOT (a.password_hash IS NOT NULL AND a.visibility = 'public')"
                " AND (pv.artifact_id IS NULL OR pv.status IN ('deleted', 'cancelled', 'superseded', 'skipped', 'failed'))"
            )
        ).one()
        jobs = conn.execute(
            sa.text("SELECT status, count(*) AS jobs FROM render_jobs WHERE created_at >= :since GROUP BY status"),
            {"since": render_since},
        ).all()
        blobs = conn.execute(sa.text("SELECT count(*) FROM artifact_blob_deletions WHERE done_at IS NULL")).scalar_one()
        return {
            "queued": _int(queue["queued"]),
            "running": _int(queue["running"]),
            "oldest_queued_age_s": float(queue["oldest"]) if queue["oldest"] is not None else None,
            "failed_now": _int(failed),
            "heads_without_preview": _int(missing.heads),
            "backfill_remaining": _int(missing.backfill),
            "render_jobs": {str(row.status): _int(row.jobs) for row in jobs},
            "blobs_pending_delete": _int(blobs),
        }

    @staticmethod
    def _attention(conn: Connection, stalled_after_s: int) -> dict[str, Any]:
        at = _captured(conn)
        row = (
            conn.execute(
                sa.text(
                    "SELECT"
                    " (SELECT count(*) FROM artifact_previews WHERE status = 'queued' AND reason <> 'backfill'"
                    " AND (run_after IS NULL OR run_after <= now())"
                    " AND queued_at < now() - make_interval(secs => :stalled)) AS preview_queue_stalled,"
                    f" (SELECT count(*) FROM artifacts a WHERE {_LIVE_ARTIFACT} AND {_PUBLIC_ACTIVE}"
                    " AND a.password_hash IS NULL) AS public_links_without_password,"
                    f" (SELECT count(*) FROM artifacts a WHERE {_LIVE_ARTIFACT} AND {_PUBLIC_ACTIVE}"
                    " AND COALESCE(a.data_mode, 'none') <> 'none') AS public_links_with_live_data,"
                    f" (SELECT count(DISTINCT s.artifact_id) FROM artifact_data_snapshots s"
                    f" JOIN artifacts a ON a.id = s.artifact_id WHERE {_LIVE_ARTIFACT} AND {_CURRENT_SNAPSHOT}"
                    " AND s.last_error IS NOT NULL) AS shared_refresh_failing,"
                    " (SELECT count(*) FROM artifact_versions v JOIN artifacts a ON a.id = v.artifact_id"
                    f" WHERE v.code_review_state = 'needs_admin' AND {_LIVE_ARTIFACT}) AS viewer_versions_held,"
                    " (SELECT count(*) FROM artifact_previews pv JOIN artifacts a ON a.id = pv.artifact_id"
                    f" WHERE pv.status = 'failed' AND pv.version_number = a.head_version AND {_LIVE_ARTIFACT})"
                    " AS failed_previews"
                ),
                {"stalled": int(stalled_after_s), "at": at},
            )
            .mappings()
            .one()
        )
        return {k: _int(v) for k, v in row.items()}
