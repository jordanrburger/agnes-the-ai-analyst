from __future__ import annotations

import gzip
import json
import uuid
from collections.abc import Collection, Iterable
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.directory.derive import HOLDING_EDIT_SQL, derive
from src.directory.import_plan import Plan, SourceState, matches_terms, state_fingerprint, stored_row, unaccepted
from src.directory.main_source import apply_main_renames
from src.directory.pairing import recompute_departure
from src.repositories.directory_pg import (
    _lock_all,
    _ranked_imports,
    _renumber_imports,
    drop_source,
    reserved_source_error,
    write_source_rows,
)

KEEP_APPLIED = 20
PLAN_TTL_HOURS = 24
STALE_PLAN_DAYS = 7

_LIST_COLUMNS = (
    "id, source, mode, status, base_version, content_sha256, generated_at, summary, guards, created_by, channel, "
    "created_at, applied_by, applied_at, reverts, idempotency_key, (before_rows IS NOT NULL) AS has_before, "
    "created_at + make_interval(hours => %d) AS expires_at" % PLAN_TTL_HOURS
)
_NO_CHANGE = "COALESCE(summary ->> 'no_change', 'false') = 'true'"
_COLUMNS = _LIST_COLUMNS.replace("guards,", "changes, guards,", 1)


class DirectoryImportError(Exception):
    def __init__(self, code: str, message: str, **detail: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


def _pack(value: Any) -> bytes:
    return gzip.compress(json.dumps(value, default=str, sort_keys=True).encode())


def _unpack(blob: Any) -> Any:
    return json.loads(gzip.decompress(bytes(blob)).decode()) if blob is not None else None


def _source_meta(conn: sa.Connection, source: str) -> dict[str, Any] | None:
    found = (
        conn.execute(
            sa.text(
                """SELECT generated_at, imported_by, rank, version, columns, stale_after_hours, mass_removal_threshold,
                          held_empty
                   FROM org_sources WHERE source = :source AND kind = 'import' AND removed_at IS NULL"""
            ),
            {"source": source},
        )
        .mappings()
        .first()
    )
    if found is None:
        return None
    meta = dict(found)
    meta["generated_at"] = meta["generated_at"].isoformat() if meta["generated_at"] else None
    return meta


def _source_rows(conn: sa.Connection, source: str) -> dict[str, dict[str, Any]]:
    return {
        r[0]: {"email": r[0], "fields": r[1] or {}, "present_fields": list(r[2] or [])}
        for r in conn.execute(
            sa.text(
                "SELECT email, fields, present_fields FROM directory_source_rows "
                "WHERE source = :source AND removed_at IS NULL"
            ),
            {"source": source},
        ).all()
    }


def _state(conn: sa.Connection, source: str) -> SourceState:
    meta = _source_meta(conn, source)
    if meta is None:
        return SourceState()
    return SourceState(
        exists=True,
        version=int(meta["version"] or 0),
        generated_at=datetime.fromisoformat(meta["generated_at"]) if meta["generated_at"] else None,
        mass_removal_threshold=meta["mass_removal_threshold"],
        rows=_source_rows(conn, source),
        columns=meta["columns"],
    )


def _source_people(conn: sa.Connection, source: str) -> list[str]:
    return [
        r[0]
        for r in conn.execute(
            sa.text("SELECT person_id FROM directory_source_rows WHERE source = :source AND removed_at IS NULL"),
            {"source": source},
        ).all()
    ]


def _restore_meta(conn: sa.Connection, source: str, meta: dict[str, Any], *, recreated: bool) -> None:
    held_before = conn.execute(
        sa.text("SELECT held_empty FROM org_sources WHERE source = :source"), {"source": source}
    ).scalar()
    conn.execute(
        sa.text(
            """UPDATE org_sources SET
                 columns = CAST(:columns AS jsonb),
                 stale_after_hours = :stale,
                 mass_removal_threshold = :threshold,
                 held_empty = COALESCE(CAST(:held_empty AS text[]), held_empty),
                 generated_at = COALESCE(CAST(:generated_at AS timestamptz), generated_at)
               WHERE source = :source"""
        ),
        {
            "source": source,
            "columns": json.dumps(meta["columns"]) if meta.get("columns") is not None else None,
            "stale": meta.get("stale_after_hours"),
            "threshold": meta.get("mass_removal_threshold"),
            "held_empty": meta.get("held_empty"),
            "generated_at": meta.get("generated_at"),
        },
    )
    if not recreated:
        held = meta.get("held_empty")
        if held is not None and sorted(held) != sorted(held_before or []):
            derive(conn, _source_people(conn, source), locked=True)
        return
    wanted = meta.get("rank")
    if wanted:
        ordered = _ranked_imports(conn)
        if source in ordered:
            ordered.remove(source)
            ordered.insert(min(max(int(wanted), 1), len(ordered) + 1) - 1, source)
            _renumber_imports(conn, ordered)
    people = _source_people(conn, source)
    recompute_departure(conn, people)
    derive(conn, people, locked=True)


def _meta_differs(current: dict[str, Any] | None, payload: dict[str, Any]) -> bool:
    if current is None:
        return False
    columns = payload.get("columns")
    if columns is not None and columns != current.get("columns"):
        return True
    restore = payload.get("restore")
    if not restore:
        return False
    if any(restore.get(k) != current.get(k) for k in ("columns", "stale_after_hours", "mass_removal_threshold")):
        return True
    held = restore.get("held_empty")
    return held is not None and sorted(held) != sorted(current.get("held_empty") or [])


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return dict(row)


def _flag(alias: str) -> str:
    return f"COALESCE({alias}.summary ->> 'no_change', 'false') = 'true'"


def _replay(
    conn: sa.Connection, source: str
) -> tuple[list[Any], frozenset[str], dict[str, dict[str, Any]], dict[str, datetime]]:
    events = (
        conn.execute(
            sa.text(
                f"""SELECT i.id, i.status, i.applied_at, i.reverts, i.summary ->> 'reverts_import' AS undone,
                           CAST(i.summary ->> 'reverts_applied_at' AS timestamptz) AS undone_at
                    FROM directory_imports i
                    WHERE i.source = :source AND i.status IN ('applied','reverted') AND i.applied_at IS NOT NULL
                      AND NOT ({_flag("i")})
                    ORDER BY i.applied_at, i.id"""
            ),
            {"source": source},
        )
        .mappings()
        .all()
    )
    applied_at = {e["id"]: e["applied_at"] for e in events}
    before: dict[str, frozenset[str]] = {}
    force: frozenset[str] = frozenset()
    discarded: dict[str, dict[str, Any]] = {}
    returned: dict[str, datetime] = {}
    for e in events:
        before[e["id"]] = force
        if e["reverts"] is None and e["undone"] is None and e["undone_at"] is None:
            force = force | {e["id"]}
            continue
        if e["reverts"] in before:
            restored = before[e["reverts"]]
        elif e["undone_at"] is not None:
            restored = frozenset(i for i in force if applied_at[i] < e["undone_at"])
        else:
            restored = force
        for gone in force - restored:
            discarded[gone] = {"superseded_by": e["id"], "superseded_reverts": e["undone"]}
        for back in restored - force:
            discarded.pop(back, None)
            returned[back] = e["applied_at"]
        force = restored | {e["id"]}
    return events, force, discarded, returned


def superseded_imports(conn: sa.Connection, source: str) -> dict[str, dict[str, Any]]:
    """The applied imports of `source` that the active chain of reverts discarded, each with the revert that did.

    Replays the applied history in order. An import joins the set in force; a revert restores the set that was in
    force before the import it reverts, so reverting a revert brings back what that revert had discarded.
    """
    events, force, discarded, _ = _replay(conn, source)
    return {i: found for i, found in discarded.items() if i not in force and _is_applied(events, i)}


def read_states(conn: sa.Connection, source: str) -> dict[str, dict[str, Any]]:
    events, force, discarded, returned = _replay(conn, source)
    noop_reverts = conn.execute(
        sa.text(
            f"""SELECT summary ->> 'reverts_import' AS undone, applied_at FROM directory_imports i
                WHERE source = :source AND status IN ('applied','reverted') AND applied_at IS NOT NULL
                  AND ({_flag("i")}) AND summary ->> 'reverts_import' IS NOT NULL"""
        ),
        {"source": source},
    ).all()
    shown: dict[str, dict[str, Any]] = {}
    reverted_now = {e["undone"] for e in events if e["id"] in force and e["undone"]}
    for e in events:
        found = discarded.get(e["id"])
        if e["id"] in force:
            if (
                e["status"] == "reverted"
                and e["id"] in returned
                and not any(r.undone == e["id"] and r.applied_at > returned[e["id"]] for r in noop_reverts)
            ):
                shown[e["id"]] = {"status": "applied"}
        elif found is not None and (e["status"] == "applied" or e["id"] not in reverted_now):
            shown[e["id"]] = {"status": "superseded", **found}
    return shown


def _is_applied(events: list[Any], import_id: str) -> bool:
    return any(e["id"] == import_id and e["status"] == "applied" for e in events)


def _read_state(conn: sa.Connection, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cache: dict[str, dict[str, dict[str, Any]]] = {}
    shown: list[dict[str, Any]] = []
    for row in rows:
        if row["status"] not in ("applied", "reverted"):
            shown.append(row)
            continue
        if row["source"] not in cache:
            cache[row["source"]] = read_states(conn, row["source"])
        found = cache[row["source"]].get(row["id"])
        shown.append({**row, **found} if found else row)
    return shown


class DirectoryImportsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def source_state(self, source: str) -> SourceState:
        with self._engine.connect() as conn:
            return _state(conn, source)

    def held_elsewhere(self, source: str, emails: Collection[str], *, removing: bool = False) -> set[str]:
        if not emails:
            return set()
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.text(
                    f"""SELECT DISTINCT lower(p.primary_email) FROM directory_people p
                       WHERE lower(p.primary_email) = ANY(CAST(:emails AS text[]))
                         AND (EXISTS (SELECT 1 FROM directory_source_rows r
                                      WHERE r.person_id = p.id AND r.source <> :source AND r.removed_at IS NULL)
                              OR EXISTS (SELECT 1 FROM directory_admin_edits e
                                         WHERE e.person_id = p.id AND e.{HOLDING_EDIT_SQL})
                              OR (NOT EXISTS (SELECT 1 FROM org_sources o
                                              WHERE o.main AND NOT (:removing AND o.source = :source))
                                  AND EXISTS (SELECT 1 FROM directory_sync_rows s WHERE s.person_id = p.id)))"""
                ),
                {"emails": sorted(emails), "source": source, "removing": removing},
            ).all()
        return {r[0] for r in found}

    def agent_owners(self, emails: Collection[str]) -> dict[str, int]:
        if not emails:
            return {}
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.text(
                    """SELECT lower(u.email), count(*) FROM agents a JOIN users u ON u.id = a.owner_user_id
                       WHERE a.deleted_at IS NULL AND NOT a.is_default
                         AND (a.status IS NULL OR a.status <> 'scratch')
                         AND NOT EXISTS (SELECT 1 FROM personal_agents pa WHERE pa.agent_id = a.id)
                         AND lower(u.email) = ANY(CAST(:emails AS text[]))
                       GROUP BY 1"""
                ),
                {"emails": sorted(emails)},
            ).all()
        return {r[0]: int(r[1]) for r in found}

    def known_emails(self, emails: Collection[str]) -> set[str]:
        if not emails:
            return set()
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.text(
                    """SELECT lower(value) FROM directory_identities
                       WHERE kind IN ('email','alias') AND lower(value) = ANY(CAST(:emails AS text[]))
                       UNION SELECT lower(email) FROM users WHERE lower(email) = ANY(CAST(:emails AS text[]))"""
                ),
                {"emails": sorted(emails)},
            ).all()
        return {r[0] for r in found}

    def account_emails(self, emails: Iterable[str]) -> set[str]:
        wanted = sorted(set(emails))
        if not wanted:
            return set()
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.text("SELECT lower(email) FROM users WHERE lower(email) = ANY(CAST(:emails AS text[]))"),
                {"emails": wanted},
            ).all()
        return {r[0] for r in found}

    def unit_group_members(self) -> list[dict[str, Any]]:
        from src.directory.unit_groups import members_by_group

        with self._engine.connect() as conn:
            return members_by_group(conn)

    def unit_group_accounts(self, emails: Iterable[str]) -> dict[str, str]:
        from src.directory.unit_groups import accounts_for_emails

        with self._engine.connect() as conn:
            return accounts_for_emails(conn, emails)

    def create(
        self,
        *,
        source: str,
        plan: Plan,
        state: SourceState,
        generated_at: datetime | None,
        created_by: str | None,
        channel: str,
        summary_extra: dict[str, Any] | None = None,
        payload_extra: dict[str, Any] | None = None,
        reverts: str | None = None,
        status: str = "planned",
    ) -> dict[str, Any]:
        reserved = reserved_source_error(source)
        if reserved:
            raise ValueError(reserved)
        import_id = uuid.uuid4().hex
        summary = {**plan.summary, **(summary_extra or {}), "notices": plan.notices}
        payload = {
            "rows": plan.rows,
            "removals": plan.removals,
            "base_fingerprint": state_fingerprint(state),
            **(payload_extra or {}),
        }
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO directory_imports
                         (id, source, mode, status, base_version, content_sha256, generated_at, summary, changes,
                          guards, incoming_rows, created_by, channel, reverts)
                       VALUES (:id, :source, :mode, :status, :base_version, :sha, CAST(:generated_at AS timestamptz),
                               CAST(:summary AS jsonb), CAST(:changes AS jsonb), CAST(:guards AS jsonb), :rows,
                               :created_by, :channel, :reverts)"""
                ),
                {
                    "id": import_id,
                    "source": source,
                    "mode": plan.mode,
                    "status": status,
                    "base_version": state.version,
                    "sha": plan.content_sha256,
                    "generated_at": generated_at,
                    "summary": json.dumps(summary, default=str),
                    "changes": json.dumps(plan.changes, default=str),
                    "guards": json.dumps(plan.guards, default=str),
                    "rows": _pack(payload),
                    "created_by": created_by,
                    "channel": channel,
                    "reverts": reverts,
                },
            )
            conn.execute(
                sa.text(
                    "DELETE FROM directory_imports WHERE source = :source AND status IN ('planned','expired','refused') "
                    "AND created_at < now() - make_interval(days => :days)"
                ),
                {"source": source, "days": STALE_PLAN_DAYS},
            )
            return self._load(conn, import_id) or {}

    def _expire(self, conn: sa.Connection, import_id: str | None = None) -> None:
        conn.execute(
            sa.text(
                """UPDATE directory_imports SET status = 'expired', incoming_rows = NULL
                   WHERE status IN ('planned','refused') AND created_at < now() - make_interval(hours => :hours)
                     AND (CAST(:id AS varchar) IS NULL OR id = :id)"""
            ),
            {"hours": PLAN_TTL_HOURS, "id": import_id},
        )

    def _load(
        self, conn: sa.Connection, import_id: str, *, lock: bool = False, with_changes: bool = True
    ) -> dict[str, Any] | None:
        self._expire(conn, import_id)
        columns = _COLUMNS if with_changes else _LIST_COLUMNS
        found = (
            conn.execute(
                sa.text(f"SELECT {columns} FROM directory_imports WHERE id = :id{' FOR UPDATE' if lock else ''}"),
                {"id": import_id},
            )
            .mappings()
            .first()
        )
        return _public(found) if found is not None else None

    def get(self, import_id: str, *, with_changes: bool = True, as_read: bool = False) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            found = self._load(conn, import_id, with_changes=with_changes)
            return _read_state(conn, [found])[0] if found is not None and as_read else found

    def removed_sources(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            found = (
                conn.execute(
                    sa.text(
                        """SELECT DISTINCT ON (i.source) i.source, i.id AS plan_id, i.applied_at AS removed_at
                           FROM directory_imports i
                           WHERE i.status = 'applied' AND i.summary ->> 'remove_source' = 'true'
                             AND NOT EXISTS (SELECT 1 FROM org_sources o WHERE o.source = i.source AND o.kind = 'import'
                                             AND o.removed_at IS NULL)
                           ORDER BY i.source, i.applied_at DESC"""
                    )
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in found]

    def open_revert(self, reverts: str, *, base_version: int, created_by: str | None) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            self._expire(conn)
            found = conn.execute(
                sa.text(
                    """SELECT id, source, incoming_rows FROM directory_imports
                       WHERE reverts = :reverts AND status = 'planned' AND base_version = :version
                         AND created_by IS NOT DISTINCT FROM :by
                       ORDER BY created_at DESC, id DESC LIMIT 1"""
                ),
                {"reverts": reverts, "version": base_version, "by": created_by},
            ).first()
            if found is None:
                return None
            planned_on = (_unpack(found.incoming_rows) or {}).get("base_fingerprint")
            if planned_on != state_fingerprint(_state(conn, found.source)):
                return None
            return self._load(conn, found.id)

    def later_applied(self, import_id: str) -> int:
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.text(
                    "SELECT source, applied_at FROM directory_imports WHERE id = :id AND status IN ('applied','reverted')"
                ),
                {"id": import_id},
            ).first()
            if found is None or found.applied_at is None:
                return 0
            later = conn.execute(
                sa.text(
                    f"""SELECT id FROM directory_imports
                        WHERE source = :source AND status = 'applied' AND applied_at > :at AND NOT ({_NO_CHANGE})"""
                ),
                {"source": found.source, "at": found.applied_at},
            ).all()
            discarded = superseded_imports(conn, found.source)
        return sum(1 for r in later if r.id not in discarded)

    def latest_removal(self, source: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text(
                    """SELECT id FROM directory_imports
                       WHERE source = :source AND status = 'applied' AND summary ->> 'remove_source' = 'true'
                       ORDER BY applied_at DESC NULLS LAST, id DESC LIMIT 1"""
                ),
                {"source": source},
            ).scalar()

    def unmatched_emails(self, source: str) -> list[str]:
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.text(
                    """SELECT r.email FROM directory_source_rows r
                       WHERE r.source = :source AND r.removed_at IS NULL
                         AND NOT EXISTS (SELECT 1 FROM users u WHERE lower(u.email) = r.email)
                       ORDER BY r.email"""
                ),
                {"source": source},
            ).all()
        return [r[0] for r in found]

    def history(
        self, source: str, limit: int, after: tuple[str, str] | None = None, query: str | None = None
    ) -> tuple[list[dict[str, Any]], bool]:
        with self._engine.begin() as conn:
            self._expire(conn)
            searching = bool(query and query.strip())
            found = (
                conn.execute(
                    sa.text(
                        f"""SELECT {_LIST_COLUMNS} FROM directory_imports
                            WHERE source = :source
                              AND (:searching OR CAST(:ts AS timestamptz) IS NULL
                                   OR (created_at, id) < (CAST(:ts AS timestamptz), :id))
                            ORDER BY created_at DESC, id DESC{"" if searching else " LIMIT :limit"}"""
                    ),
                    {
                        "source": source,
                        "searching": searching,
                        "ts": after[0] if after else None,
                        "id": after[1] if after else "",
                        "limit": limit + 1,
                    },
                )
                .mappings()
                .all()
            )
            items = _read_state(conn, [_public(r) for r in found])
        if searching:
            items = [
                i
                for i in items
                if matches_terms(
                    f"{i['mode']} {i['channel']} {i['status']} {i['created_at'].date().isoformat()}", query
                )
            ]
            if after:
                cut = datetime.fromisoformat(after[0])
                items = [i for i in items if (i["created_at"], i["id"]) < (cut, after[1])]
        return items[:limit], len(items) > limit

    def apply(
        self,
        import_id: str,
        *,
        applied_by: str | None,
        accept: Collection[str],
        idempotency_key: str | None,
        with_changes: bool = True,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            _lock_all(conn)
            row = self._load(conn, import_id, lock=True, with_changes=False)
            if row is None:
                raise DirectoryImportError("import_plan_not_found", "No import plan has that id.")
            if idempotency_key:
                earlier = conn.execute(
                    sa.text(
                        "SELECT id FROM directory_imports WHERE source = :source AND idempotency_key = :key "
                        "AND status IN ('applied','reverted')"
                    ),
                    {"source": row["source"], "key": idempotency_key},
                ).scalar()
                if earlier:
                    return {**(self._load(conn, earlier, with_changes=with_changes) or row), "applied_now": False}
            if row["status"] in ("applied", "reverted"):
                return {**(self._load(conn, import_id, with_changes=with_changes) or row), "applied_now": False}
            if row["status"] == "expired":
                raise DirectoryImportError(
                    "import_plan_expired",
                    f"Plan {import_id} expired after {PLAN_TTL_HOURS} hours; plan the import again.",
                )
            source = row["source"]
            state = _state(conn, source)
            payload = _unpack(
                conn.execute(
                    sa.text("SELECT incoming_rows FROM directory_imports WHERE id = :id"), {"id": import_id}
                ).scalar()
            ) or {"rows": [], "removals": []}
            planned_on = payload.get("base_fingerprint")
            if state.version != row["base_version"] or (planned_on and planned_on != state_fingerprint(state)):
                raise DirectoryImportError(
                    "import_plan_stale",
                    f"The source {source!r} changed since plan {import_id} was made; plan the import again.",
                    base_version=row["base_version"],
                    version=state.version,
                )
            pending = unaccepted(row["guards"], accept)
            if pending:
                raise DirectoryImportError(
                    "import_guard_not_accepted",
                    "Accept every guard the plan lists to apply it: " + ", ".join(g["code"] for g in pending) + ".",
                    guards=pending,
                )
            summary = dict(row["summary"])
            if row["reverts"]:
                undone_at = conn.execute(
                    sa.text(
                        "SELECT applied_at FROM directory_imports WHERE id = :id AND status IN ('applied','reverted')"
                    ),
                    {"id": row["reverts"]},
                ).scalar()
                if undone_at is not None:
                    summary["reverts_import"] = row["reverts"]
                    summary["reverts_applied_at"] = undone_at.isoformat()
            no_change = bool(summary.get("no_change"))
            if no_change and row["mode"] != "delete" and _meta_differs(_source_meta(conn, source), payload):
                no_change = False
                summary["no_change"] = False
            before = (
                None
                if no_change
                else {
                    "rows": [stored_row(r) for r in state.rows.values()],
                    "meta": _source_meta(conn, source),
                }
            )
            generated_at = row["generated_at"]
            result_header: dict[str, Any] | None = None
            if no_change:
                header = _source_meta(conn, source) or {}
                result_header = {"version": header.get("version", state.version)}
                if row["mode"] != "delete":
                    conn.execute(
                        sa.text(
                            """UPDATE org_sources SET
                                 imported_at = now(),
                                 imported_by = COALESCE(:by, imported_by),
                                 generated_at = GREATEST(generated_at, CAST(:generated_at AS timestamptz))
                               WHERE source = :source AND kind = 'import'"""
                        ),
                        {"by": applied_by, "generated_at": generated_at, "source": source},
                    )
                derive(conn, apply_main_renames(conn, source), locked=True)
            elif payload.get("remove_source"):
                drop_source(conn, source)
                result_header = {"version": 0}
            else:
                written = write_source_rows(
                    conn,
                    source=source,
                    generated_at=generated_at,
                    rows=payload["rows"],
                    imported_by=applied_by,
                    replace=row["mode"] == "replace",
                    removals=payload["removals"],
                )
                result_header = {
                    "version": written["version"],
                    "row_count": written["row_count"],
                    "matched_count": written["matched_count"],
                    "unmatched_count": written["unmatched_count"],
                }
                columns = payload.get("columns")
                if columns is not None:
                    conn.execute(
                        sa.text("UPDATE org_sources SET columns = CAST(:columns AS jsonb) WHERE source = :source"),
                        {"columns": json.dumps(columns), "source": source},
                    )
                if payload.get("restore"):
                    _restore_meta(conn, source, payload["restore"], recreated=not state.exists)
            summary["result"] = result_header
            summary["accepted"] = sorted(set(accept) & {g["code"] for g in row["guards"]})
            conn.execute(
                sa.text(
                    """UPDATE directory_imports SET status = 'applied', applied_by = :by, applied_at = now(),
                         before_rows = :before, incoming_rows = NULL, idempotency_key = :key,
                         summary = CAST(:summary AS jsonb)
                       WHERE id = :id"""
                ),
                {
                    "by": applied_by,
                    "before": _pack(before) if before is not None else None,
                    "key": idempotency_key,
                    "summary": json.dumps(summary, default=str),
                    "id": import_id,
                },
            )
            if row["reverts"]:
                conn.execute(
                    sa.text("UPDATE directory_imports SET status = 'reverted' WHERE id = :id AND status = 'applied'"),
                    {"id": row["reverts"]},
                )
            if no_change:
                conn.execute(
                    sa.text(
                        f"""DELETE FROM directory_imports WHERE source = :source AND id <> :id
                              AND status IN ('applied','reverted') AND {_NO_CHANGE}"""
                    ),
                    {"source": source, "id": import_id},
                )
            conn.execute(
                sa.text(
                    f"""DELETE FROM directory_imports WHERE source = :source AND status IN ('applied','reverted')
                         AND NOT ({_NO_CHANGE})
                         AND id NOT IN (SELECT id FROM directory_imports
                                        WHERE source = :source AND status IN ('applied','reverted')
                                          AND NOT ({_NO_CHANGE})
                                        ORDER BY applied_at DESC NULLS LAST, id DESC LIMIT :keep)"""
                ),
                {"source": source, "keep": KEEP_APPLIED},
            )
            return {**(self._load(conn, import_id, with_changes=with_changes) or row), "applied_now": True}

    def mark_refused(self, import_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE directory_imports SET status = 'refused' WHERE id = :id AND status = 'planned'"),
                {"id": import_id},
            )

    def before_state(self, import_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            blob = conn.execute(
                sa.text(
                    "SELECT before_rows FROM directory_imports WHERE id = :id AND status IN ('applied','reverted')"
                ),
                {"id": import_id},
            ).scalar()
        return _unpack(blob)
