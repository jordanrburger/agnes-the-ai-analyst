from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from app.secrets_vault import decrypt_optional, encrypt_secret
from src.repositories.jobs_pg import insert_job_row, notify_job_waiters

FLOW_TTL_SECONDS = 600
SOURCE = "confluence"
RUNNING_STATES = ("inventory_queued", "inventory_running")

_PUBLIC = """
    CAST(id AS TEXT) AS id, source, state, created_by, cloud_id, site_url, auth_kind,
    token_expires_at, connected_account, scopes, generation, progress, report, error,
    cancel_requested_at, connected_at, created_at, updated_at, closed_at,
    (access_token_enc IS NOT NULL) AS has_tokens
"""

_CLOSE_SQL = """UPDATE knowledge_imports SET
    state = 'closed', access_token_enc = NULL, refresh_token_enc = NULL, token_expires_at = NULL,
    generation = generation + 1, closed_at = now(), updated_at = now()"""


INVENTORY_KIND = "knowledge-import-inventory"
RUN_KIND = "knowledge-import-run"
ACTIVE_RUN_STATES = ("queued", "running")
STARTABLE_STATES = ("connected", "inventory_done", "inventory_failed")
ITEM_PAYLOAD_KEYS = frozenset(
    {
        "key",
        "type",
        "subtype",
        "homepage_id",
        "parent_type",
        "media_type",
        "footer_comments",
        "inline_comments",
        "comments_capped",
        "restricted",
        "restriction_read_users",
        "restriction_read_groups",
        "restriction_update_users",
        "restriction_update_groups",
        "denied",
        "principal_type",
        "principal_id",
        "operation",
        "target",
        "permissions_truncated",
        "unresolved",
        "d_permissions",
        "d_comments",
        "d_restrictions",
        "d_children",
        "versions",
        "d_versions",
    }
)
_ITEM_TEXT_COLUMNS = ("parent_source_id", "space_id", "title", "status", "author")
_MAX_TEXT = 500

_RUN_COLS = """CAST(r.id AS TEXT) AS id, CAST(r.import_id AS TEXT) AS import_id, r.generation, r.user_id,
    r.space_id, r.state, r.phase, r.mode, r.plan_digest, CAST(r.bound_plan_id AS TEXT) AS bound_plan_id,
    r.cancel_requested_at, r.plan, r.progress, r.error, r.created_at, r.updated_at, r.finished_at, r.result,
    CAST(r.verified_import_run_id AS TEXT) AS verified_import_run_id"""

_ARTIFACT_COLS = """CAST(id AS TEXT) AS id, root_page_id, part, ordinal, title, export_id, members, state, artifact_id,
    bundle_sha256, report, error, updated_at, role, parent_key, position, synthetic, fallback, curation,
    reconciled_at,
    COALESCE((SELECT x.status = 'trashed' FROM artifacts x WHERE x.id = knowledge_import_artifacts.artifact_id),
             artifact_id IS NOT NULL) AS artifact_trashed"""

_RECORD_PAGES_SQL = """WITH src AS (
        SELECT split_part(v.imported_original_id, ':', 3) AS sid, p.id AS pid, p.title AS title, v.number AS num
        FROM artifact_page_versions v JOIN artifact_pages p ON p.id = v.page_id
        WHERE p.artifact_id = :artifact AND split_part(v.imported_original_id, ':', 1) = 'confluence'
          AND split_part(v.imported_original_id, ':', 2) = :cloud
        UNION ALL
        SELECT split_part(v.imported_original_id, ':', 3), 'ap_' || md5('home:' || :artifact), a.title, v.number
        FROM artifact_versions v JOIN artifacts a ON a.id = v.artifact_id
        WHERE v.artifact_id = :artifact AND split_part(v.imported_original_id, ':', 1) = 'confluence'
          AND split_part(v.imported_original_id, ':', 2) = :cloud
    ), pick AS (
        SELECT DISTINCT ON (sid) sid, pid, title FROM src WHERE sid ~ '^[0-9]{1,20}$' ORDER BY sid, num DESC
    )
    INSERT INTO knowledge_import_pages (cloud_id, source_page_id, artifact_id, page_id, title, import_id)
    SELECT :cloud, sid, :artifact, pid, title, CAST(:import AS uuid) FROM pick
    ON CONFLICT ON CONSTRAINT pk_knowledge_import_pages DO UPDATE SET
        artifact_id = EXCLUDED.artifact_id, page_id = EXCLUDED.page_id, title = EXCLUDED.title,
        import_id = EXCLUDED.import_id, created_at = now()"""

_FENCE_SQL = """SELECT 1 FROM jobs WHERE id = :job AND lease_token = :token AND status = 'running'
                AND lease_expires_at > clock_timestamp() FOR SHARE"""

_UPSERT_SQL = """INSERT INTO knowledge_import_items
    (import_id, kind, source_id, parent_source_id, space_id, title, version, status,
     created_at_source, updated_at_source, author, size_bytes, payload)
    VALUES (:import_id, :kind, :source_id, :parent_source_id, :space_id, :title, :version, :status,
            :created_at_source, :updated_at_source, :author, :size_bytes, CAST(:payload AS jsonb))
    ON CONFLICT (import_id, kind, source_id) DO UPDATE SET
        parent_source_id = EXCLUDED.parent_source_id, space_id = EXCLUDED.space_id, title = EXCLUDED.title,
        version = EXCLUDED.version, status = EXCLUDED.status, created_at_source = EXCLUDED.created_at_source,
        updated_at_source = EXCLUDED.updated_at_source, author = EXCLUDED.author, size_bytes = EXCLUDED.size_bytes,
        payload = knowledge_import_items.payload || EXCLUDED.payload"""


class ImportConflict(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class RunLost(Exception):
    pass


def _clean_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in (payload or {}).items():
        if key not in ITEM_PAYLOAD_KEYS:
            continue
        if isinstance(value, str):
            out[key] = value[:_MAX_TEXT]
        elif isinstance(value, (bool, int)) or value is None:
            out[key] = value
    return out


def _clean_item(import_id: str, item: dict[str, Any]) -> dict[str, Any]:
    row: dict[str, Any] = {
        "import_id": import_id,
        "kind": str(item["kind"])[:40],
        "source_id": str(item["source_id"])[:200],
    }
    for column in _ITEM_TEXT_COLUMNS:
        value = item.get(column)
        row[column] = str(value)[:_MAX_TEXT] if value is not None else None
    for column in ("version", "size_bytes"):
        value = item.get(column)
        row[column] = value if isinstance(value, int) and not isinstance(value, bool) else None
    for column in ("created_at_source", "updated_at_source"):
        value = item.get(column)
        row[column] = value if isinstance(value, datetime) else None
    row["payload"] = json.dumps(_clean_payload(item.get("payload")))
    return row


class KnowledgeImportsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def get(self, import_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return self._public(conn, import_id)

    def list_imports(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT {_PUBLIC} FROM knowledge_imports ORDER BY created_at DESC, id LIMIT :n"),
                {"n": limit},
            ).mappings()
            return [dict(r) for r in rows]

    def begin_flow(
        self, *, nonce: str, user_id: str, session_hash: str, client_id: str, redirect_uri: str
    ) -> tuple[str, int]:
        self._purge_expired_flows()
        with self._engine.begin() as conn:
            row = self._reserve(conn, user_id)
            conn.execute(
                sa.text(
                    """INSERT INTO knowledge_import_flows
                           (nonce, import_id, generation, user_id, session_hash, client_id, redirect_uri)
                       VALUES (:nonce, :i, :g, :u, :sh, :c, :r)"""
                ),
                {
                    "nonce": nonce,
                    "i": row["id"],
                    "g": row["generation"],
                    "u": user_id,
                    "sh": session_hash,
                    "c": client_id,
                    "r": redirect_uri,
                },
            )
            return str(row["id"]), int(row["generation"])

    def _purge_expired_flows(self) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM knowledge_import_flows WHERE created_at < now() - make_interval(secs => :ttl)"),
                {"ttl": FLOW_TTL_SECONDS},
            )

    def reserve_attempt(self, user_id: str) -> tuple[str, int]:
        self._purge_expired_flows()
        with self._engine.begin() as conn:
            row = self._reserve(conn, user_id)
            return str(row["id"]), int(row["generation"])

    def consume_flow(self, nonce: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """DELETE FROM knowledge_import_flows WHERE nonce = :n
                           RETURNING CAST(import_id AS TEXT) AS import_id, generation, user_id, session_hash,
                                     client_id, redirect_uri,
                                     (created_at >= now() - make_interval(secs => :ttl)) AS fresh"""
                    ),
                    {"n": nonce, "ttl": FLOW_TTL_SECONDS},
                )
                .mappings()
                .first()
            )
        if row is None or not row["fresh"]:
            return None
        return dict(row)

    def store_connection(
        self,
        *,
        import_id: str,
        expected_generation: int,
        user_id: str,
        auth_kind: str,
        cloud_id: str | None,
        site_url: str,
        account_id: str | None,
        connected_account: str | None,
        scopes: str | None,
        access_token: str,
        refresh_token: str | None,
        expires_at: datetime | None,
    ) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            found = (
                conn.execute(
                    sa.text("SELECT id, state, generation FROM knowledge_imports WHERE id = :i FOR UPDATE"),
                    {"i": import_id},
                )
                .mappings()
                .first()
            )
            if found is None or found["state"] == "closed" or found["generation"] != expected_generation:
                return None
            if found["state"] in RUNNING_STATES:
                raise ImportConflict("inventory_running")
            row = dict(found)
            prior = (
                conn.execute(
                    sa.text("SELECT cloud_id, account_id, scopes FROM knowledge_imports WHERE id = :i"),
                    {"i": row["id"]},
                )
                .mappings()
                .one()
            )
            keep = (
                prior["cloud_id"] is not None
                and prior["cloud_id"] == cloud_id
                and prior["account_id"] == account_id
                and prior["scopes"] == scopes
            )
            if not keep:
                conn.execute(sa.text("DELETE FROM knowledge_import_items WHERE import_id = :i"), {"i": row["id"]})
            updated = conn.execute(
                sa.text(
                    """UPDATE knowledge_imports SET
                           state = 'connected', auth_kind = :kind, cloud_id = :cloud, site_url = :site,
                           access_token_enc = :access, refresh_token_enc = :refresh, token_expires_at = :exp,
                           token_generation = token_generation + 1, generation = generation + 1,
                           connected_account = :acct, account_id = :aid, scopes = :scopes,
                           connected_at = now(), error = NULL, cancel_requested_at = NULL,
                           progress = CASE WHEN :keep THEN progress ELSE NULL END,
                           report = CASE WHEN :keep THEN report ELSE NULL END,
                           updated_at = now()
                       WHERE id = :i AND state <> 'closed' AND generation = :g"""
                ),
                {
                    "kind": auth_kind,
                    "cloud": cloud_id,
                    "site": site_url,
                    "access": encrypt_secret(access_token),
                    "refresh": encrypt_secret(refresh_token) if refresh_token else None,
                    "exp": expires_at,
                    "acct": connected_account,
                    "aid": account_id,
                    "scopes": scopes,
                    "keep": keep,
                    "i": row["id"],
                    "g": row["generation"],
                },
            )
            if not updated.rowcount:
                return None
            conn.execute(sa.text("DELETE FROM knowledge_import_flows WHERE import_id = :i"), {"i": row["id"]})
            return self._public(conn, str(row["id"]))

    def close(self, import_id: str) -> tuple[dict[str, Any] | None, bool]:
        try:
            uuid.UUID(import_id)
        except ValueError:
            return None, False
        with self._engine.begin() as conn:
            row = (
                conn.execute(sa.text("SELECT state FROM knowledge_imports WHERE id = :i FOR UPDATE"), {"i": import_id})
                .mappings()
                .first()
            )
            if row is None:
                return None, False
            changed = row["state"] != "closed"
            if changed:
                conn.execute(
                    sa.text(
                        """UPDATE knowledge_import_runs SET cancel_requested_at = COALESCE(cancel_requested_at, now()),
                               updated_at = now() WHERE import_id = :i AND state IN ('queued', 'running')"""
                    ),
                    {"i": import_id},
                )
                conn.execute(sa.text(_CLOSE_SQL + " WHERE id = :i AND state <> 'closed'"), {"i": import_id})
                conn.execute(sa.text("DELETE FROM knowledge_import_flows WHERE import_id = :i"), {"i": import_id})
            return self._public(conn, import_id), changed

    def sweep_expired(self, max_age_days: int) -> list[str]:
        with self._engine.begin() as conn:
            ids = [
                r[0]
                for r in conn.execute(
                    sa.text(
                        _CLOSE_SQL
                        + """ WHERE state <> 'closed'
                              AND COALESCE(connected_at, created_at) + make_interval(days => :d) <= now()
                              RETURNING CAST(id AS TEXT)"""
                    ),
                    {"d": max_age_days},
                )
            ]
            if ids:
                conn.execute(
                    sa.text("DELETE FROM knowledge_import_flows WHERE CAST(import_id AS TEXT) = ANY(:ids)"),
                    {"ids": ids},
                )
                conn.execute(
                    sa.text(
                        """UPDATE knowledge_import_runs SET cancel_requested_at = COALESCE(cancel_requested_at, now()),
                               updated_at = now()
                           WHERE CAST(import_id AS TEXT) = ANY(:ids) AND state IN ('queued', 'running')"""
                    ),
                    {"ids": ids},
                )
            return ids

    def purge_closed(self, retention_days: int) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    """DELETE FROM knowledge_imports
                       WHERE state = 'closed' AND closed_at + make_interval(days => :d) <= now()"""
                ),
                {"d": retention_days},
            )
            return result.rowcount or 0

    def credentials(self, import_id: str, expected_generation: int) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """SELECT state, generation, token_generation, auth_kind, cloud_id, site_url,
                                  access_token_enc, refresh_token_enc, token_expires_at, connected_account
                           FROM knowledge_imports WHERE id = :i"""
                    ),
                    {"i": import_id},
                )
                .mappings()
                .first()
            )
        if row is None or row["state"] == "closed" or row["generation"] != expected_generation:
            return None
        access = decrypt_optional(row["access_token_enc"], context=f"knowledge_imports.access_token[{import_id}]")
        if access is None:
            return None
        out = {k: v for k, v in dict(row).items() if k not in ("access_token_enc", "refresh_token_enc")}
        out["access_token"] = access
        out["refresh_token"] = decrypt_optional(
            row["refresh_token_enc"], context=f"knowledge_imports.refresh_token[{import_id}]"
        )
        return out

    def rotate_tokens(
        self,
        import_id: str,
        *,
        expected_generation: int,
        expected_token_generation: int,
        access_token: str,
        refresh_token: str | None,
        expires_at: datetime | None,
        fence: tuple[str, str] | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            if fence is not None:
                self._lock_run(conn, import_id, expected_generation, fence[0], fence[1])
            else:
                locked = conn.execute(
                    sa.text("SELECT 1 FROM knowledge_imports WHERE id = :i FOR UPDATE"), {"i": import_id}
                ).first()
                if locked is None:
                    return False
            result = conn.execute(
                sa.text(
                    """UPDATE knowledge_imports SET
                           access_token_enc = :access,
                           refresh_token_enc = COALESCE(:refresh, refresh_token_enc),
                           token_expires_at = :exp, token_generation = token_generation + 1, updated_at = now()
                       WHERE id = :i AND state <> 'closed' AND generation = :g AND token_generation = :tg
                         AND access_token_enc IS NOT NULL"""
                ),
                {
                    "access": encrypt_secret(access_token),
                    "refresh": encrypt_secret(refresh_token) if refresh_token else None,
                    "exp": expires_at,
                    "i": import_id,
                    "g": expected_generation,
                    "tg": expected_token_generation,
                },
            )
            return (result.rowcount or 0) > 0

    def mark_needs_reconnect(
        self,
        import_id: str,
        *,
        expected_generation: int,
        expected_token_generation: int,
        fence: tuple[str, str] | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            if fence is not None:
                self._lock_run(conn, import_id, expected_generation, fence[0], fence[1])
            else:
                locked = conn.execute(
                    sa.text("SELECT 1 FROM knowledge_imports WHERE id = :i FOR UPDATE"), {"i": import_id}
                ).first()
                if locked is None:
                    return False
            result = conn.execute(
                sa.text(
                    """UPDATE knowledge_imports SET
                           state = 'needs_reconnect', access_token_enc = NULL, refresh_token_enc = NULL,
                           token_expires_at = NULL, generation = generation + 1,
                           error = 'reconnect_required', updated_at = now()
                       WHERE id = :i AND state <> 'closed' AND generation = :g AND token_generation = :tg"""
                ),
                {"i": import_id, "g": expected_generation, "tg": expected_token_generation},
            )
            return (result.rowcount or 0) > 0

    def start_inventory(self, import_id: str, *, max_attempts: int) -> dict[str, Any] | None:
        try:
            uuid.UUID(import_id)
        except ValueError:
            return None
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT state, generation, (access_token_enc IS NOT NULL) AS has_tokens "
                        "FROM knowledge_imports WHERE id = :i FOR UPDATE"
                    ),
                    {"i": import_id},
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            state = row["state"]
            if state == "closed":
                raise ImportConflict("import_closed")
            if state in RUNNING_STATES:
                raise ImportConflict("inventory_running")
            if state == "needs_reconnect" or (state in STARTABLE_STATES and not row["has_tokens"]):
                raise ImportConflict("reconnect_required")
            if state not in STARTABLE_STATES:
                raise ImportConflict("not_connected")
            if self._run_active(conn, import_id):
                raise ImportConflict("run_active")
            if state == "inventory_done":
                conn.execute(sa.text("DELETE FROM knowledge_import_items WHERE import_id = :i"), {"i": import_id})
                conn.execute(
                    sa.text("UPDATE knowledge_imports SET progress = NULL, report = NULL WHERE id = :i"),
                    {"i": import_id},
                )
            conn.execute(
                sa.text(
                    """UPDATE knowledge_imports SET state = 'inventory_queued', error = NULL,
                           cancel_requested_at = NULL, updated_at = now(),
                           progress = CASE WHEN progress IS NULL THEN NULL ELSE progress - 'started_at' END
                       WHERE id = :i"""
                ),
                {"i": import_id},
            )
            queued = insert_job_row(
                conn,
                kind=INVENTORY_KIND,
                payload={"import_id": import_id, "generation": int(row["generation"])},
                priority=0,
                run_after=None,
                max_attempts=max_attempts,
                idempotency_key=f"{INVENTORY_KIND}:{import_id}:{row['generation']}",
                created_at=datetime.now(UTC),
            )
            if queued is None:
                raise ImportConflict("inventory_running")
            public = self._public(conn, import_id)
        notify_job_waiters(self._engine)
        return public

    def request_cancel(self, import_id: str) -> tuple[dict[str, Any] | None, bool]:
        try:
            uuid.UUID(import_id)
        except ValueError:
            return None, False
        with self._engine.begin() as conn:
            changed = conn.execute(
                sa.text(
                    """UPDATE knowledge_imports SET cancel_requested_at = COALESCE(cancel_requested_at, now()),
                           updated_at = now()
                       WHERE id = :i AND state IN ('inventory_queued', 'inventory_running')"""
                ),
                {"i": import_id},
            ).rowcount
            return self._public(conn, import_id), bool(changed)

    def begin_run(self, import_id: str, generation: int, job_id: str, lease_token: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """SELECT CAST(id AS TEXT) AS id, auth_kind, cloud_id, site_url, scopes, connected_account,
                                  progress, (cancel_requested_at IS NOT NULL) AS cancel
                           FROM knowledge_imports
                           WHERE id = :i AND generation = :g AND state IN ('inventory_queued', 'inventory_running')
                           FOR UPDATE"""
                    ),
                    {"i": import_id, "g": generation},
                )
                .mappings()
                .first()
            )
            if row is None or conn.execute(sa.text(_FENCE_SQL), {"job": job_id, "token": lease_token}).first() is None:
                return None
            conn.execute(
                sa.text("UPDATE knowledge_imports SET state = 'inventory_running', updated_at = now() WHERE id = :i"),
                {"i": import_id},
            )
            return dict(row)

    def run_status(self, import_id: str, generation: int, job_id: str, lease_token: str) -> dict[str, bool] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """SELECT (cancel_requested_at IS NOT NULL) AS cancel FROM knowledge_imports k
                           WHERE k.id = :i AND k.generation = :g AND k.state = 'inventory_running'
                             AND EXISTS (SELECT 1 FROM jobs j WHERE j.id = :job AND j.lease_token = :token
                                         AND j.status = 'running' AND j.lease_expires_at > clock_timestamp())"""
                    ),
                    {"i": import_id, "g": generation, "job": job_id, "token": lease_token},
                )
                .mappings()
                .first()
            )
        return {"cancel": bool(row["cancel"])} if row else None

    def _lock_run(self, conn: Connection, import_id: str, generation: int, job_id: str, lease_token: str) -> None:
        held = conn.execute(
            sa.text(
                "SELECT 1 FROM knowledge_imports WHERE id = :i AND generation = :g AND state = 'inventory_running' "
                "FOR UPDATE"
            ),
            {"i": import_id, "g": generation},
        ).first()
        if held is None or conn.execute(sa.text(_FENCE_SQL), {"job": job_id, "token": lease_token}).first() is None:
            raise RunLost()

    def write_batch(
        self,
        import_id: str,
        generation: int,
        job_id: str,
        lease_token: str,
        *,
        items: list[dict[str, Any]],
        patches: list[dict[str, Any]],
        progress: dict[str, Any],
        report: dict[str, Any] | None,
        max_items: int,
    ) -> dict[str, Any]:
        capped = False
        with self._engine.begin() as conn:
            self._lock_run(conn, import_id, generation, job_id, lease_token)
            rows = [_clean_item(import_id, item) for item in items]
            if rows:
                total = conn.execute(
                    sa.text("SELECT count(*) FROM knowledge_import_items WHERE import_id = :i"), {"i": import_id}
                ).scalar_one()
                if total + len(rows) > max_items:
                    known = {
                        (r[0], r[1])
                        for r in conn.execute(
                            sa.text(
                                "SELECT kind, source_id FROM knowledge_import_items "
                                "WHERE import_id = :i AND source_id = ANY(:ids)"
                            ),
                            {"i": import_id, "ids": [r["source_id"] for r in rows]},
                        )
                    }
                    room = max(0, max_items - total)
                    kept = []
                    for r in rows:
                        if (r["kind"], r["source_id"]) in known:
                            kept.append(r)
                        elif room > 0:
                            kept.append(r)
                            room -= 1
                        else:
                            capped = True
                    rows = kept
                if rows:
                    conn.execute(sa.text(_UPSERT_SQL), rows)
            for patch in patches:
                conn.execute(
                    sa.text(
                        """UPDATE knowledge_import_items SET payload = payload || CAST(:payload AS jsonb)
                           WHERE import_id = :i AND kind = :kind AND source_id = :sid"""
                    ),
                    {
                        "i": import_id,
                        "kind": patch["kind"],
                        "sid": patch["source_id"],
                        "payload": json.dumps(_clean_payload(patch.get("payload"))),
                    },
                )
            if capped:
                progress = {**progress, "capped": True}
            conn.execute(
                sa.text(
                    """UPDATE knowledge_imports SET progress = CAST(:progress AS jsonb),
                           report = COALESCE(CAST(:report AS jsonb), report), updated_at = now() WHERE id = :i"""
                ),
                {
                    "i": import_id,
                    "progress": json.dumps(progress),
                    "report": json.dumps(report) if report is not None else None,
                },
            )
        return {"capped": capped}

    def finish_run(
        self,
        import_id: str,
        generation: int,
        job_id: str,
        lease_token: str,
        *,
        state: str,
        error: str | None,
        progress: dict[str, Any],
        report: dict[str, Any] | None,
    ) -> bool:
        try:
            with self._engine.begin() as conn:
                self._lock_run(conn, import_id, generation, job_id, lease_token)
                conn.execute(
                    sa.text(
                        """UPDATE knowledge_imports SET state = :state, error = :error,
                               progress = CAST(:progress AS jsonb), report = COALESCE(CAST(:report AS jsonb), report),
                               cancel_requested_at = NULL, updated_at = now() WHERE id = :i"""
                    ),
                    {
                        "i": import_id,
                        "state": state,
                        "error": error,
                        "progress": json.dumps(progress),
                        "report": json.dumps(report) if report is not None else None,
                    },
                )
            return True
        except RunLost:
            return False

    def fail_orphaned_runs(self, stale_minutes: int) -> list[str]:
        with self._engine.begin() as conn:
            return [
                r[0]
                for r in conn.execute(
                    sa.text(
                        """UPDATE knowledge_imports k SET state = 'inventory_failed', error = 'worker_lost',
                               cancel_requested_at = NULL, updated_at = now()
                           WHERE k.state IN ('inventory_queued', 'inventory_running')
                             AND k.updated_at < now() - make_interval(mins => :m)
                             AND NOT EXISTS (
                                 SELECT 1 FROM jobs j
                                 WHERE j.idempotency_key = :kind || ':' || CAST(k.id AS TEXT) || ':' || k.generation
                                   AND j.status IN ('queued', 'running'))
                           RETURNING CAST(k.id AS TEXT)"""
                    ),
                    {"m": stale_minutes, "kind": INVENTORY_KIND},
                )
            ]

    def next_parents(
        self,
        import_id: str,
        kinds: tuple[str, ...],
        *,
        after: str | None,
        flag: str,
        limit: int,
        status: str | None = None,
        exclude_type: str | None = None,
        min_version: int | None = None,
    ) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT kind, source_id, space_id, status FROM knowledge_import_items
                       WHERE import_id = :i AND kind = ANY(:kinds)
                         AND (CAST(:after AS TEXT) IS NULL OR source_id > :after)
                         AND (payload ->> :flag) IS NULL
                         AND (CAST(:status AS TEXT) IS NULL OR status = :status)
                         AND (CAST(:xt AS TEXT) IS NULL OR (payload ->> 'type') IS DISTINCT FROM :xt)
                         AND (CAST(:minv AS INTEGER) IS NULL OR version >= :minv)
                       ORDER BY source_id LIMIT :n"""
                ),
                {
                    "i": import_id,
                    "kinds": list(kinds),
                    "after": after,
                    "flag": flag,
                    "status": status,
                    "xt": exclude_type,
                    "minv": min_version,
                    "n": limit,
                },
            ).mappings()
            return [dict(r) for r in rows]

    def count_parents(
        self,
        import_id: str,
        kinds: tuple[str, ...],
        *,
        flag: str,
        status: str | None = None,
        exclude_type: str | None = None,
        min_version: int | None = None,
    ) -> tuple[int, int]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """SELECT count(*) AS total, count(*) FILTER (WHERE (payload ->> :flag) IS NOT NULL) AS done
                           FROM knowledge_import_items
                           WHERE import_id = :i AND kind = ANY(:kinds)
                             AND (CAST(:status AS TEXT) IS NULL OR status = :status)
                             AND (CAST(:xt AS TEXT) IS NULL OR (payload ->> 'type') IS DISTINCT FROM :xt)
                             AND (CAST(:minv AS INTEGER) IS NULL OR version >= :minv)"""
                    ),
                    {
                        "i": import_id,
                        "kinds": list(kinds),
                        "flag": flag,
                        "status": status,
                        "xt": exclude_type,
                        "minv": min_version,
                    },
                )
                .mappings()
                .one()
            )
        return int(row["total"]), int(row["done"])

    _PENDING_CONTAINERS = """
        FROM (
            SELECT payload ->> 'parent_type' AS ptype, parent_source_id AS pid
            FROM knowledge_import_items
            WHERE import_id = :i AND kind IN ('page', 'folder', 'whiteboard', 'database', 'embed')
              AND payload ->> 'parent_type' IN ('folder', 'whiteboard', 'database', 'embed')
              AND parent_source_id IS NOT NULL
            GROUP BY 1, 2
        ) p
        WHERE NOT EXISTS (
            SELECT 1 FROM knowledge_import_items c
            WHERE c.import_id = :i AND c.kind = p.ptype AND c.source_id = p.pid)"""

    def pending_containers(self, import_id: str, limit: int) -> list[tuple[str, str]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT p.ptype, p.pid {self._PENDING_CONTAINERS} ORDER BY p.pid LIMIT :n"),
                {"i": import_id, "n": limit},
            )
            return [(r[0], r[1]) for r in rows]

    def count_pending_containers(self, import_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(sa.text(f"SELECT count(*) {self._PENDING_CONTAINERS}"), {"i": import_id}).scalar_one()
            )

    def pending_group_ids(self, import_id: str, limit: int) -> list[str]:
        with self._engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text(
                        """SELECT DISTINCT p.payload ->> 'principal_id' AS gid FROM knowledge_import_items p
                           WHERE p.import_id = :i AND p.kind = 'space_permission'
                             AND p.payload ->> 'principal_type' = 'group'
                             AND p.payload ->> 'principal_id' IS NOT NULL
                             AND NOT EXISTS (SELECT 1 FROM knowledge_import_items g
                                             WHERE g.import_id = :i AND g.kind = 'group'
                                               AND g.source_id = p.payload ->> 'principal_id')
                           ORDER BY gid LIMIT :n"""
                    ),
                    {"i": import_id, "n": limit},
                ).scalars()
            )

    def item_counts(self, import_id: str) -> dict[str, int]:
        with self._engine.connect() as conn:
            return {
                r[0]: int(r[1])
                for r in conn.execute(
                    sa.text("SELECT kind, count(*) FROM knowledge_import_items WHERE import_id = :i GROUP BY kind"),
                    {"i": import_id},
                )
            }

    def aggregates(self, import_id: str, *, large_bytes: int) -> dict[str, Any]:
        with self._engine.connect() as conn:

            def rows(sql: str, extra: dict[str, Any] | None = None) -> list[dict[str, Any]]:
                return [dict(r) for r in conn.execute(sa.text(sql), {"i": import_id, **(extra or {})}).mappings()]

            kinds = rows(
                """SELECT kind, count(*) AS n, COALESCE(sum(size_bytes), 0) AS bytes
                   FROM knowledge_import_items
                   WHERE import_id = :i AND COALESCE(payload ->> 'unresolved', '') <> 'true' GROUP BY kind"""
            )
            spaces = rows(
                """SELECT source_id AS id, title AS name, status, payload ->> 'key' AS key,
                          payload ->> 'type' AS type, (payload ->> 'denied') = 'true' AS denied
                   FROM knowledge_import_items WHERE import_id = :i AND kind = 'space' ORDER BY source_id"""
            )
            per_space = rows(
                """SELECT space_id, kind, COALESCE(status, '') AS status, count(*) AS n
                   FROM knowledge_import_items
                   WHERE import_id = :i AND kind IN ('page', 'folder', 'whiteboard', 'database', 'embed')
                     AND COALESCE(payload ->> 'unresolved', '') <> 'true'
                   GROUP BY space_id, kind, status"""
            )
            space_attachments = rows(
                """SELECT p.space_id AS space_id, count(*) AS n, COALESCE(sum(a.size_bytes), 0) AS bytes
                   FROM knowledge_import_items a
                   LEFT JOIN knowledge_import_items p
                     ON p.import_id = a.import_id AND p.kind = 'page' AND p.source_id = a.parent_source_id
                   WHERE a.import_id = :i AND a.kind = 'attachment' GROUP BY p.space_id"""
            )
            depth = rows(
                """WITH RECURSIVE hierarchy AS (
                       SELECT source_id, kind, parent_source_id FROM knowledge_import_items
                       WHERE import_id = :i AND kind IN ('page', 'folder')),
                   t(source_id, kind, depth, path) AS (
                       SELECT c.source_id, c.kind, 1, ARRAY[c.source_id] FROM hierarchy c
                       WHERE NOT EXISTS (SELECT 1 FROM hierarchy q WHERE q.source_id = c.parent_source_id)
                       UNION ALL
                       SELECT c.source_id, c.kind, t.depth + 1, t.path || c.source_id FROM hierarchy c
                       JOIN t ON c.parent_source_id = t.source_id
                       WHERE NOT c.source_id = ANY(t.path) AND t.depth < 500)
                   SELECT depth, count(*) AS n FROM t WHERE kind = 'page' GROUP BY depth ORDER BY depth"""
            )
            age = rows(
                """SELECT CASE WHEN updated_at_source IS NULL THEN 'unknown'
                               WHEN updated_at_source >= now() - interval '90 days' THEN 'd90'
                               WHEN updated_at_source >= now() - interval '1 year' THEN 'y1'
                               WHEN updated_at_source >= now() - interval '3 years' THEN 'y3'
                               ELSE 'older' END AS bucket, count(*) AS n
                   FROM knowledge_import_items WHERE import_id = :i AND kind = 'page' GROUP BY bucket"""
            )
            large = rows(
                """SELECT title, size_bytes FROM knowledge_import_items
                   WHERE import_id = :i AND kind = 'attachment' AND size_bytes > :large
                   ORDER BY size_bytes DESC, source_id LIMIT 20""",
                {"large": large_bytes},
            )
            large_total = rows(
                """SELECT count(*) AS n FROM knowledge_import_items
                   WHERE import_id = :i AND kind = 'attachment' AND size_bytes > :large""",
                {"large": large_bytes},
            )
            authors = rows(
                """SELECT count(DISTINCT author) AS n FROM knowledge_import_items
                   WHERE import_id = :i AND kind = 'page' AND author IS NOT NULL"""
            )
            top_authors = rows(
                """SELECT count(*) AS n FROM knowledge_import_items
                   WHERE import_id = :i AND kind = 'page' AND author IS NOT NULL
                   GROUP BY author ORDER BY n DESC, author LIMIT 5"""
            )
            principals = rows(
                """SELECT p.space_id, p.payload ->> 'principal_type' AS type, p.payload ->> 'principal_id' AS pid,
                          g.title AS name
                   FROM knowledge_import_items p
                   LEFT JOIN knowledge_import_items g
                     ON g.import_id = p.import_id AND g.kind = 'group' AND g.source_id = p.payload ->> 'principal_id'
                   WHERE p.import_id = :i AND p.kind = 'space_permission'
                     AND p.payload ->> 'operation' = 'read' AND p.payload ->> 'target' = 'space'
                   ORDER BY p.space_id, g.title"""
            )
            groups = rows(
                """SELECT source_id AS id, title AS name FROM knowledge_import_items
                   WHERE import_id = :i AND kind = 'group' ORDER BY title, source_id"""
            )
            pages = rows(
                """SELECT count(*) FILTER (WHERE payload ->> 'denied' = 'true') AS denied
                   FROM knowledge_import_items WHERE import_id = :i AND kind = 'page'"""
            )
            unresolved = rows(
                """SELECT count(*) AS n FROM knowledge_import_items
                   WHERE import_id = :i AND kind IN ('folder', 'whiteboard', 'database', 'embed')
                     AND payload ->> 'unresolved' = 'true'"""
            )
            versions = rows(
                """SELECT COALESCE(sum(GREATEST((payload ->> 'versions')::int - 1, 0)), 0) AS older,
                          count(*) FILTER (WHERE version > 1 AND payload ->> 'versions' IS NULL) AS unobserved
                   FROM knowledge_import_items WHERE import_id = :i AND kind = 'attachment'"""
            )
            orphans = rows(
                """SELECT count(*) AS n FROM knowledge_import_items a
                   WHERE a.import_id = :i AND a.kind = 'attachment' AND NOT EXISTS (
                       SELECT 1 FROM knowledge_import_items p
                       WHERE p.import_id = :i AND p.kind = 'page' AND p.source_id = a.parent_source_id)"""
            )
            unknown_space = rows(
                """SELECT count(*) AS n FROM knowledge_import_items p
                   WHERE p.import_id = :i AND p.kind = 'page' AND NOT EXISTS (
                       SELECT 1 FROM knowledge_import_items s
                       WHERE s.import_id = :i AND s.kind = 'space' AND s.source_id = p.space_id)"""
            )
        return {
            "kinds": kinds,
            "spaces": spaces,
            "per_space": per_space,
            "space_attachments": space_attachments,
            "depth": depth,
            "age": age,
            "large": large,
            "large_total": int(large_total[0]["n"]),
            "authors": int(authors[0]["n"]),
            "top_authors": [int(r["n"]) for r in top_authors],
            "principals": principals,
            "groups": groups,
            "pages": pages[0],
            "older_attachment_versions": int(versions[0]["older"]),
            "unresolved_containers": int(unresolved[0]["n"]),
            "attachment_versions_unobserved": int(versions[0]["unobserved"]),
            "attachments_without_page": int(orphans[0]["n"]),
            "pages_without_space": int(unknown_space[0]["n"]),
        }

    def _public(self, conn: Connection, import_id: str) -> dict[str, Any] | None:
        try:
            uuid.UUID(import_id)
        except ValueError:
            return None
        row = (
            conn.execute(sa.text(f"SELECT {_PUBLIC} FROM knowledge_imports WHERE id = :i"), {"i": import_id})
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def _reserve(self, conn: Connection, user_id: str) -> dict[str, Any]:
        row = self._lock_open(conn)
        if row is None:
            row = self._insert_connecting(conn, user_id)
        elif row["state"] in RUNNING_STATES:
            raise ImportConflict("inventory_running")
        else:
            row["generation"] = conn.execute(
                sa.text(
                    "UPDATE knowledge_imports SET generation = generation + 1, updated_at = now() "
                    "WHERE id = :i RETURNING generation"
                ),
                {"i": row["id"]},
            ).scalar_one()
        conn.execute(sa.text("DELETE FROM knowledge_import_flows WHERE import_id = :i"), {"i": row["id"]})
        return row

    def _lock_open(self, conn: Connection) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    "SELECT id, state, generation FROM knowledge_imports "
                    "WHERE source = :s AND state <> 'closed' FOR UPDATE"
                ),
                {"s": SOURCE},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def _insert_connecting(self, conn: Connection, user_id: str) -> dict[str, Any]:
        new_id = str(uuid.uuid4())
        try:
            with conn.begin_nested():
                conn.execute(
                    sa.text(
                        """INSERT INTO knowledge_imports (id, source, state, created_by)
                           VALUES (:i, :s, 'connecting', :u)"""
                    ),
                    {"i": new_id, "s": SOURCE, "u": user_id},
                )
        except IntegrityError:
            raise ImportConflict("import_open") from None
        return {"id": new_id, "state": "connecting", "generation": 1}

    def _run_active(self, conn: Connection, import_id: str) -> bool:
        return (
            conn.execute(
                sa.text("SELECT 1 FROM knowledge_import_runs WHERE import_id = :i AND state IN ('queued', 'running')"),
                {"i": import_id},
            ).first()
            is not None
        )

    def _run(self, conn: Connection, run_id: str) -> dict[str, Any] | None:
        row = (
            conn.execute(sa.text(f"SELECT {_RUN_COLS} FROM knowledge_import_runs r WHERE r.id = :r"), {"r": run_id})
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def _begin(self, conn: Connection, import_id: str, space_id: str) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    "SELECT state, generation, (access_token_enc IS NOT NULL) AS has_tokens "
                    "FROM knowledge_imports WHERE id = :i FOR UPDATE"
                ),
                {"i": import_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        state = row["state"]
        if state == "closed":
            raise ImportConflict("import_closed")
        if state in RUNNING_STATES:
            raise ImportConflict("inventory_running")
        if state == "needs_reconnect" or not row["has_tokens"]:
            raise ImportConflict("reconnect_required")
        if state != "inventory_done":
            raise ImportConflict("inventory_required")
        space = (
            conn.execute(
                sa.text(
                    """SELECT payload ->> 'type' AS type FROM knowledge_import_items
                       WHERE import_id = :i AND kind = 'space' AND source_id = :s"""
                ),
                {"i": import_id, "s": space_id},
            )
            .mappings()
            .first()
        )
        if space is None:
            raise ImportConflict("space_unknown")
        if space["type"] == "personal":
            raise ImportConflict("space_personal")
        if self._run_active(conn, import_id):
            raise ImportConflict("run_active")
        return dict(row)

    def _held(self, conn: Connection, import_id: str, space_id: str, *, delete: bool) -> bool:
        previous = (
            conn.execute(
                sa.text(
                    """SELECT a.artifact_id, (x.id IS NULL OR x.status = 'trashed') AS gone
                       FROM knowledge_import_artifacts a LEFT JOIN artifacts x ON x.id = a.artifact_id
                       WHERE a.import_id = :i AND a.space_id = :s FOR UPDATE OF a"""
                ),
                {"i": import_id, "s": space_id},
            )
            .mappings()
            .all()
        )
        held = [r for r in previous if r["artifact_id"] is not None]
        if not held:
            raise ImportConflict("nothing_imported")
        if any(not r["gone"] for r in held):
            raise ImportConflict("artifacts_not_trashed")
        if delete:
            conn.execute(
                sa.text("DELETE FROM knowledge_import_artifacts WHERE import_id = :i AND space_id = :s"),
                {"i": import_id, "s": space_id},
            )
        return True

    def _has_rows(self, conn: Connection, import_id: str, space_id: str) -> bool:
        return (
            conn.execute(
                sa.text("SELECT 1 FROM knowledge_import_artifacts WHERE import_id = :i AND space_id = :s LIMIT 1"),
                {"i": import_id, "s": space_id},
            ).first()
            is not None
        )

    def _enqueue(self, conn: Connection, run_id: str, max_attempts: int) -> None:
        queued = insert_job_row(
            conn,
            kind=RUN_KIND,
            payload={"run_id": run_id},
            priority=0,
            run_after=None,
            max_attempts=max_attempts,
            idempotency_key=f"{RUN_KIND}:{run_id}",
            created_at=datetime.now(UTC),
        )
        if queued is None:
            raise ImportConflict("run_active")

    def start_preview(
        self, import_id: str, *, user_id: str, space_id: str, max_attempts: int, fresh: bool = False
    ) -> dict[str, Any] | None:
        try:
            uuid.UUID(import_id)
        except ValueError:
            return None
        with self._engine.begin() as conn:
            row = self._begin(conn, import_id, space_id)
            if row is None:
                return None
            if fresh:
                self._held(conn, import_id, space_id, delete=False)
            elif self._has_rows(conn, import_id, space_id):
                raise ImportConflict("already_imported")
            run_id = str(uuid.uuid4())
            conn.execute(
                sa.text(
                    """INSERT INTO knowledge_import_runs
                           (id, import_id, generation, user_id, space_id, state, mode, progress)
                       VALUES (:r, :i, :g, :u, :s, 'queued', 'preview', CAST(:p AS jsonb))"""
                ),
                {
                    "r": run_id,
                    "i": import_id,
                    "g": row["generation"],
                    "u": user_id,
                    "s": space_id,
                    "p": json.dumps({"fresh": True}) if fresh else None,
                },
            )
            self._enqueue(conn, run_id, max_attempts)
            public = self._run(conn, run_id)
        notify_job_waiters(self._engine)
        return public

    def start_run(
        self,
        import_id: str,
        *,
        user_id: str,
        space_id: str,
        max_attempts: int,
        fresh: bool = False,
        plan_id: str | None = None,
    ) -> dict[str, Any] | None:
        try:
            uuid.UUID(import_id)
            if plan_id is not None:
                uuid.UUID(plan_id)
        except ValueError:
            if plan_id is not None:
                raise ImportConflict("plan_unknown") from None
            return None
        with self._engine.begin() as conn:
            row = self._begin(conn, import_id, space_id)
            if row is None:
                return None
            bound: dict[str, Any] | None = None
            if plan_id is not None:
                found = (
                    conn.execute(
                        sa.text(
                            """SELECT plan, plan_digest, progress FROM knowledge_import_runs
                               WHERE id = :p AND import_id = :i AND space_id = :s AND mode = 'preview'
                                 AND state = 'done' AND generation = :g AND plan IS NOT NULL
                                 AND plan_digest IS NOT NULL FOR UPDATE"""
                        ),
                        {"p": plan_id, "i": import_id, "s": space_id, "g": row["generation"]},
                    )
                    .mappings()
                    .first()
                )
                if found is None:
                    raise ImportConflict("plan_unknown")
                bound = dict(found)
                fresh = bool((bound["progress"] or {}).get("fresh"))
            has_rows = self._has_rows(conn, import_id, space_id)
            if bound is None and fresh:
                self._held(conn, import_id, space_id, delete=False)
            if bound is None and (fresh or not has_rows):
                raise ImportConflict("plan_required")
            if bound is not None and has_rows and not fresh:
                raise ImportConflict("already_imported")
            if fresh:
                self._held(conn, import_id, space_id, delete=True)
            run_id = str(uuid.uuid4())
            conn.execute(
                sa.text(
                    """INSERT INTO knowledge_import_runs
                           (id, import_id, generation, user_id, space_id, state, progress, plan, plan_digest,
                            bound_plan_id)
                       VALUES (:r, :i, :g, :u, :s, 'queued', CAST(:p AS jsonb), CAST(:plan AS jsonb), :digest,
                               CAST(:bound AS uuid))"""
                ),
                {
                    "r": run_id,
                    "i": import_id,
                    "g": row["generation"],
                    "u": user_id,
                    "s": space_id,
                    "p": json.dumps({"fresh": True}) if fresh else None,
                    "plan": json.dumps(bound["plan"]) if bound is not None else None,
                    "digest": bound["plan_digest"] if bound is not None else None,
                    "bound": plan_id,
                },
            )
            self._enqueue(conn, run_id, max_attempts)
            public = self._run(conn, run_id)
        notify_job_waiters(self._engine)
        return public

    def start_verification(
        self, import_id: str, *, user_id: str, space_id: str, max_attempts: int
    ) -> dict[str, Any] | None:
        try:
            uuid.UUID(import_id)
        except ValueError:
            return None
        with self._engine.begin() as conn:
            row = self._begin(conn, import_id, space_id)
            if row is None:
                return None
            verified = (
                conn.execute(
                    sa.text(
                        """SELECT CAST(r.id AS TEXT) AS id, r.plan, r.plan_digest, r.state, r.created_at
                           FROM knowledge_import_runs r
                           WHERE r.import_id = :i AND r.space_id = :s AND r.mode = 'import'
                             AND r.state IN ('done', 'failed', 'cancelled') AND r.plan IS NOT NULL
                           ORDER BY r.created_at DESC, r.id LIMIT 1"""
                    ),
                    {"i": import_id, "s": space_id},
                )
                .mappings()
                .first()
            )
            if verified is None or not self._has_rows(conn, import_id, space_id):
                raise ImportConflict("verify_needs_import")
            baseline = self._baseline(conn, import_id, space_id, dict(verified))
            run_id = str(uuid.uuid4())
            conn.execute(
                sa.text(
                    """INSERT INTO knowledge_import_runs
                           (id, import_id, generation, user_id, space_id, state, mode, phase, plan, plan_digest,
                            verified_import_run_id, progress)
                       VALUES (:r, :i, :g, :u, :s, 'queued', 'verify', 'verifying', CAST(:plan AS jsonb), :digest,
                               CAST(:verified AS uuid), CAST(:p AS jsonb))"""
                ),
                {
                    "r": run_id,
                    "i": import_id,
                    "g": row["generation"],
                    "u": user_id,
                    "s": space_id,
                    "plan": json.dumps({"baseline": baseline}, default=str),
                    "digest": verified["plan_digest"],
                    "verified": verified["id"],
                    "p": json.dumps({"phase": "verifying"}),
                },
            )
            self._enqueue(conn, run_id, max_attempts)
            public = self._run(conn, run_id)
        notify_job_waiters(self._engine)
        return public

    def _baseline(self, conn: Connection, import_id: str, space_id: str, verified: dict[str, Any]) -> dict[str, Any]:
        cloud_id = conn.execute(
            sa.text("SELECT cloud_id FROM knowledge_imports WHERE id = :i"), {"i": import_id}
        ).scalar()
        started = conn.execute(
            sa.text(
                """SELECT min(created_at) FROM knowledge_import_runs
                   WHERE import_id = :i AND space_id = :s AND mode = 'import'
                     AND created_at >= COALESCE(
                         (SELECT max(created_at) FROM knowledge_import_runs
                          WHERE import_id = :i AND space_id = :s AND mode = 'import'
                            AND progress ->> 'fresh' = 'true'), '-infinity'::timestamptz)"""
            ),
            {"i": import_id, "s": space_id},
        ).scalar()
        rows = [
            dict(r)
            for r in conn.execute(
                sa.text(
                    """SELECT CAST(a.id AS TEXT) AS id, a.artifact_id, a.root_page_id, a.part, a.role, a.synthetic,
                              a.fallback, a.members, a.state, a.report, a.error
                       FROM knowledge_import_artifacts a WHERE a.import_id = :i AND a.space_id = :s
                       ORDER BY a.ordinal, a.id"""
                ),
                {"i": import_id, "s": space_id},
            ).mappings()
        ]
        artifact_ids = sorted({str(r["artifact_id"]) for r in rows if r["artifact_id"]})
        pages: dict[str, list[str]] = {artifact_id: [] for artifact_id in artifact_ids}
        for page in conn.execute(
            sa.text(
                "SELECT artifact_id, id FROM artifact_pages WHERE artifact_id = ANY(:ids) ORDER BY artifact_id, id"
            ),
            {"ids": artifact_ids},
        ).mappings():
            pages.setdefault(str(page["artifact_id"]), []).append(str(page["id"]))
        plan = verified["plan"] if isinstance(verified["plan"], dict) else {}
        return {
            "import_run_id": verified["id"],
            "import_state": verified["state"],
            "import_started_at": (started or verified["created_at"]).isoformat(),
            "cloud_id": cloud_id,
            "space_id": space_id,
            "plan_digest": verified["plan_digest"],
            "artifacts": rows,
            "artifact_ids": artifact_ids,
            "pages": pages,
            "plan": {
                key: plan.get(key)
                for key in ("space", "skipped", "skipped_total", "incomplete", "nodes", "empty_roots", "strip_macros")
            },
        }

    def verification_destination(self, cloud_id: str, artifact_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        params = {"ids": list(artifact_ids), "cloud": cloud_id}
        mine = "split_part({col}, ':', 1) = 'confluence' AND split_part({col}, ':', 2) = :cloud"
        with self._engine.connect() as conn:

            def rows(sql: str, bound: dict[str, Any]) -> list[dict[str, Any]]:
                return [dict(r) for r in conn.execute(sa.text(sql), bound).mappings()]

            revisions = rows(
                f"""SELECT 'page' AS store, p.artifact_id, p.id AS page_id, p.trashed_at IS NOT NULL AS page_trashed,
                           v.number, v.state, v.title, v.note, v.html_key, v.html_sha256, v.html_bytes, v.source_key,
                           v.imported_original_id, v.imported_author_name, v.imported_created_at,
                           a.status AS artifact_status
                    FROM artifact_page_versions v JOIN artifact_pages p ON p.id = v.page_id
                    JOIN artifacts a ON a.id = p.artifact_id
                    WHERE p.artifact_id = ANY(:ids) AND {mine.format(col="v.imported_original_id")}
                    UNION ALL
                    SELECT 'home', v.artifact_id, 'ap_' || md5('home:' || v.artifact_id), false,
                           v.number, v.state, v.title, v.note, v.html_key, v.html_sha256, v.html_bytes, v.source_key,
                           v.imported_original_id, v.imported_author_name, v.imported_created_at, a.status
                    FROM artifact_versions v JOIN artifacts a ON a.id = v.artifact_id
                    WHERE v.artifact_id = ANY(:ids) AND {mine.format(col="v.imported_original_id")}
                    ORDER BY 2, 3, 5""",
                params,
            )
            threads = rows(
                f"""SELECT t.id, t.artifact_id, t.page_id, t.selector, t.body, t.status,
                           t.imported_original_id, t.imported_author_name, t.imported_created_at
                    FROM artifact_comment_threads t
                    WHERE t.artifact_id = ANY(:ids) AND {mine.format(col="t.imported_original_id")}
                    ORDER BY t.id""",
                params,
            )
            replies = rows(
                f"""SELECT r.id, r.thread_id, r.body, r.imported_original_id, r.imported_author_name,
                           r.imported_created_at
                    FROM artifact_comment_replies r JOIN artifact_comment_threads t ON t.id = r.thread_id
                    WHERE t.artifact_id = ANY(:ids) AND {mine.format(col="r.imported_original_id")}
                    ORDER BY r.id""",
                params,
            )
            assets = rows(
                """SELECT artifact_id, sha256, size, state, object_key, filename FROM artifact_assets
                   WHERE artifact_id = ANY(:ids) ORDER BY artifact_id, sha256""",
                {"ids": list(artifact_ids)},
            )
        return {"revisions": revisions, "threads": threads, "replies": replies, "assets": assets}

    def get_run(self, import_id: str, run_id: str) -> dict[str, Any] | None:
        try:
            uuid.UUID(import_id)
            uuid.UUID(run_id)
        except ValueError:
            return None
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_RUN_COLS} FROM knowledge_import_runs r WHERE r.id = :r AND r.import_id = :i"),
                    {"r": run_id, "i": import_id},
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            out = dict(row)
            out["artifacts"] = self._run_artifacts(conn, run_id)
            return out

    def list_runs(self, import_id: str, limit: int = 10) -> list[dict[str, Any]]:
        try:
            uuid.UUID(import_id)
        except ValueError:
            return []
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""SELECT {_RUN_COLS} FROM knowledge_import_runs r WHERE r.import_id = :i
                        ORDER BY r.created_at DESC, r.id LIMIT :n"""
                ),
                {"i": import_id, "n": limit},
            ).mappings()
            out = [dict(r) for r in rows]
            for run in out:
                run["artifacts"] = self._run_artifacts(conn, run["id"])
            return out

    def _run_artifacts(self, conn: Connection, run_id: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            sa.text(f"SELECT {_ARTIFACT_COLS} FROM knowledge_import_artifacts WHERE run_id = :r ORDER BY ordinal, id"),
            {"r": run_id},
        ).mappings()
        return [dict(r) for r in rows]

    def run_artifacts(self, run_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return self._run_artifacts(conn, run_id)

    def request_run_cancel(self, import_id: str, run_id: str) -> tuple[dict[str, Any] | None, bool]:
        try:
            uuid.UUID(import_id)
            uuid.UUID(run_id)
        except ValueError:
            return None, False
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT 1 FROM knowledge_imports WHERE id = :i FOR UPDATE"), {"i": import_id})
            changed = conn.execute(
                sa.text(
                    """UPDATE knowledge_import_runs SET cancel_requested_at = COALESCE(cancel_requested_at, now()),
                           updated_at = now()
                       WHERE id = :r AND import_id = :i AND state IN ('queued', 'running')"""
                ),
                {"r": run_id, "i": import_id},
            ).rowcount
            row = (
                conn.execute(
                    sa.text(f"SELECT {_RUN_COLS} FROM knowledge_import_runs r WHERE r.id = :r AND r.import_id = :i"),
                    {"r": run_id, "i": import_id},
                )
                .mappings()
                .first()
            )
            return (dict(row) if row else None), bool(changed)

    def _lock_job(self, conn: Connection, run_id: str, job_id: str, lease_token: str) -> dict[str, Any]:
        locked = conn.execute(
            sa.text(
                "SELECT 1 FROM knowledge_imports k JOIN knowledge_import_runs r ON r.import_id = k.id "
                "WHERE r.id = :r FOR UPDATE OF k"
            ),
            {"r": run_id},
        ).first()
        run = (
            conn.execute(
                sa.text(
                    f"SELECT {_RUN_COLS} FROM knowledge_import_runs r WHERE r.id = :r AND r.state = 'running' FOR UPDATE"
                ),
                {"r": run_id},
            )
            .mappings()
            .first()
        )
        if (
            locked is None
            or run is None
            or conn.execute(sa.text(_FENCE_SQL), {"job": job_id, "token": lease_token}).first() is None
        ):
            raise RunLost()
        return dict(run)

    def begin_run_job(self, run_id: str, job_id: str, lease_token: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            found = (
                conn.execute(
                    sa.text(
                        """SELECT CAST(k.id AS TEXT) AS import_id, k.state AS import_state,
                                  k.generation AS import_generation, k.auth_kind, k.cloud_id, k.site_url, k.scopes,
                                  k.connected_account, (k.access_token_enc IS NOT NULL) AS has_tokens
                           FROM knowledge_imports k JOIN knowledge_import_runs r ON r.import_id = k.id
                           WHERE r.id = :r FOR UPDATE OF k"""
                    ),
                    {"r": run_id},
                )
                .mappings()
                .first()
            )
            run = (
                conn.execute(
                    sa.text(
                        f"SELECT {_RUN_COLS} FROM knowledge_import_runs r "
                        "WHERE r.id = :r AND r.state IN ('queued', 'running') FOR UPDATE"
                    ),
                    {"r": run_id},
                )
                .mappings()
                .first()
            )
            if found is None or run is None:
                return None
            if conn.execute(sa.text(_FENCE_SQL), {"job": job_id, "token": lease_token}).first() is None:
                return None
            conn.execute(
                sa.text("UPDATE knowledge_import_runs SET state = 'running', updated_at = now() WHERE id = :r"),
                {"r": run_id},
            )
            return {**dict(found), "run": dict(run)}

    def run_guard(self, run_id: str, job_id: str, lease_token: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """SELECT r.state AS run_state, (r.cancel_requested_at IS NOT NULL) AS cancel,
                                  (r.generation = k.generation) AS same_generation, k.state AS import_state,
                                  (k.access_token_enc IS NOT NULL) AS has_tokens
                           FROM knowledge_import_runs r JOIN knowledge_imports k ON k.id = r.import_id
                           WHERE r.id = :r AND EXISTS (
                               SELECT 1 FROM jobs j WHERE j.id = :job AND j.lease_token = :token
                                 AND j.status = 'running' AND j.lease_expires_at > clock_timestamp())"""
                    ),
                    {"r": run_id, "job": job_id, "token": lease_token},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def write_run(
        self, run_id: str, job_id: str, lease_token: str, *, progress: dict[str, Any], phase: str | None = None
    ) -> None:
        with self._engine.begin() as conn:
            self._lock_job(conn, run_id, job_id, lease_token)
            conn.execute(
                sa.text(
                    """UPDATE knowledge_import_runs SET progress = CAST(:p AS jsonb), phase = COALESCE(:phase, phase),
                           updated_at = now() WHERE id = :r"""
                ),
                {"r": run_id, "p": json.dumps(progress), "phase": phase},
            )

    def freeze_plan(
        self,
        run_id: str,
        job_id: str,
        lease_token: str,
        *,
        cloud_id: str,
        space_id: str,
        plan: dict[str, Any],
        artifacts: list[dict[str, Any]],
        progress: dict[str, Any],
    ) -> list[dict[str, Any]]:
        with self._engine.begin() as conn:
            self._lock_job(conn, run_id, job_id, lease_token)
            for item in artifacts:
                conn.execute(
                    sa.text(
                        """INSERT INTO knowledge_import_artifacts
                               (id, import_id, run_id, cloud_id, space_id, root_page_id, part, ordinal, title,
                                export_id, members, role, parent_key, position, synthetic)
                           SELECT CAST(:id AS uuid), r.import_id, r.id, :cloud, :space, :root, :part, :ordinal, :title,
                                  :export_id, CAST(:members AS jsonb), :role, :parent_key, :position, :synthetic
                           FROM knowledge_import_runs r WHERE r.id = :run
                           ON CONFLICT ON CONSTRAINT ux_knowledge_import_artifacts_root DO UPDATE SET
                               run_id = EXCLUDED.run_id, ordinal = EXCLUDED.ordinal, updated_at = now(),
                               title = CASE WHEN knowledge_import_artifacts.state IN ('planned', 'failed')
                                            THEN EXCLUDED.title ELSE knowledge_import_artifacts.title END,
                               members = CASE WHEN knowledge_import_artifacts.state IN ('planned', 'failed')
                                              THEN EXCLUDED.members ELSE knowledge_import_artifacts.members END,
                               role = EXCLUDED.role, parent_key = EXCLUDED.parent_key,
                               position = EXCLUDED.position,
                               synthetic = CASE WHEN knowledge_import_artifacts.fallback
                                                THEN knowledge_import_artifacts.synthetic ELSE EXCLUDED.synthetic END,
                               error = CASE WHEN knowledge_import_artifacts.state = 'failed'
                                            THEN NULL ELSE knowledge_import_artifacts.error END,
                               state = CASE WHEN knowledge_import_artifacts.state = 'failed'
                                            THEN 'planned' ELSE knowledge_import_artifacts.state END"""
                    ),
                    {
                        "id": str(uuid.uuid4()),
                        "run": run_id,
                        "cloud": cloud_id,
                        "space": space_id,
                        "root": item["root_page_id"],
                        "part": item["part"],
                        "ordinal": item["ordinal"],
                        "title": item["title"],
                        "export_id": item["export_id"],
                        "members": json.dumps(item["members"]),
                        "role": item.get("role") or "artifact",
                        "parent_key": item.get("parent_key"),
                        "position": item.get("position") or 0,
                        "synthetic": bool(item.get("synthetic")),
                    },
                )
            conn.execute(
                sa.text(
                    """UPDATE knowledge_import_runs SET plan = CAST(:plan AS jsonb), progress = CAST(:p AS jsonb),
                           phase = 'importing', updated_at = now() WHERE id = :r"""
                ),
                {"r": run_id, "plan": json.dumps(plan), "p": json.dumps(progress)},
            )
            return self._run_artifacts(conn, run_id)

    def fallback_row(
        self, run_id: str, job_id: str, lease_token: str, row_id: str, *, export_id: str, title: str
    ) -> bool:
        with self._engine.begin() as conn:
            self._lock_job(conn, run_id, job_id, lease_token)
            changed = conn.execute(
                sa.text(
                    """UPDATE knowledge_import_artifacts SET state = 'planned', fallback = true, synthetic = true,
                           members = '[]'::jsonb, export_id = :export_id, title = :title, artifact_id = NULL,
                           bundle_sha256 = NULL, report = NULL,
                           error = NULL, updated_at = now()
                       WHERE id = :id AND run_id = :run AND role = 'space' AND state = 'failed' AND NOT fallback"""
                ),
                {"id": row_id, "run": run_id, "export_id": export_id, "title": title},
            ).rowcount
            return bool(changed)

    def set_curation(
        self, run_id: str, job_id: str, lease_token: str, row_id: str, *, curation: dict[str, Any]
    ) -> bool:
        with self._engine.begin() as conn:
            self._lock_job(conn, run_id, job_id, lease_token)
            changed = conn.execute(
                sa.text(
                    """UPDATE knowledge_import_artifacts SET curation = CAST(:curation AS jsonb), updated_at = now()
                       WHERE id = :id AND run_id = :run AND role = 'space'"""
                ),
                {"id": row_id, "run": run_id, "curation": json.dumps(curation)},
            ).rowcount
            return bool(changed)

    def mark_reconciled(
        self,
        run_id: str,
        job_id: str,
        lease_token: str,
        row_id: str,
        *,
        curation: dict[str, Any] | None,
    ) -> bool:
        with self._engine.begin() as conn:
            self._lock_job(conn, run_id, job_id, lease_token)
            changed = conn.execute(
                sa.text(
                    """UPDATE knowledge_import_artifacts SET reconciled_at = now(), updated_at = now(),
                           curation = COALESCE(CAST(:curation AS jsonb), curation)
                       WHERE id = :id AND run_id = :run AND role = 'space'"""
                ),
                {"id": row_id, "run": run_id, "curation": json.dumps(curation) if curation is not None else None},
            ).rowcount
            return bool(changed)

    def set_artifact(
        self,
        run_id: str,
        job_id: str,
        lease_token: str,
        row_id: str,
        *,
        expect: tuple[str, ...],
        state: str,
        artifact_id: str | None = None,
        bundle_sha256: str | None = None,
        report: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            self._lock_job(conn, run_id, job_id, lease_token)
            result = conn.execute(
                sa.text(
                    """UPDATE knowledge_import_artifacts SET state = :state,
                           artifact_id = COALESCE(:artifact, artifact_id),
                           bundle_sha256 = COALESCE(:sha, bundle_sha256),
                           report = COALESCE(CAST(:report AS jsonb), report),
                           error = :error, updated_at = now()
                       WHERE id = :id AND run_id = :run AND state = ANY(:expect)
                       RETURNING artifact_id, cloud_id, CAST(import_id AS TEXT) AS import_id"""
                ),
                {
                    "id": row_id,
                    "run": run_id,
                    "state": state,
                    "artifact": artifact_id,
                    "sha": bundle_sha256,
                    "report": json.dumps(report) if report is not None else None,
                    "error": error,
                    "expect": list(expect),
                },
            )
            changed = result.mappings().first()
            if changed is None:
                return False
            if state == "done" and changed["artifact_id"]:
                conn.execute(
                    sa.text(_RECORD_PAGES_SQL),
                    {"artifact": changed["artifact_id"], "cloud": changed["cloud_id"], "import": changed["import_id"]},
                )
            return True

    def imported_page(self, cloud_id: str, source_page_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """SELECT m.artifact_id, m.page_id, a.share_id, a.status AS artifact_status,
                                  (m.page_id = 'ap_' || md5('home:' || m.artifact_id)) AS is_home,
                                  p.trashed_at AS page_trashed_at, (p.id IS NOT NULL) AS page_exists
                           FROM knowledge_import_pages m
                           JOIN artifacts a ON a.id = m.artifact_id
                           LEFT JOIN artifact_pages p ON p.id = m.page_id AND p.artifact_id = m.artifact_id
                           WHERE m.cloud_id = :cloud AND m.source_page_id = :page"""
                    ),
                    {"cloud": cloud_id, "page": source_page_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def finish_run_job(
        self,
        run_id: str,
        job_id: str,
        lease_token: str,
        *,
        state: str,
        error: str | None,
        progress: dict[str, Any],
        plan: dict[str, Any] | None = None,
        plan_digest: str | None = None,
        result: dict[str, Any] | None = None,
    ) -> bool:
        try:
            with self._engine.begin() as conn:
                self._lock_job(conn, run_id, job_id, lease_token)
                conn.execute(
                    sa.text(
                        """UPDATE knowledge_import_runs SET state = :state, error = :error,
                               progress = CAST(:p AS jsonb), plan = COALESCE(CAST(:plan AS jsonb), plan),
                               plan_digest = COALESCE(:digest, plan_digest),
                               result = COALESCE(CAST(:result AS jsonb), result), finished_at = now(),
                               updated_at = now() WHERE id = :r"""
                    ),
                    {
                        "r": run_id,
                        "state": state,
                        "error": error,
                        "p": json.dumps(progress),
                        "plan": json.dumps(plan) if plan is not None else None,
                        "digest": plan_digest,
                        "result": json.dumps(result) if result is not None else None,
                    },
                )
            return True
        except RunLost:
            return False

    def fail_orphaned_import_runs(self, stale_minutes: int) -> list[str]:
        with self._engine.begin() as conn:
            return [
                r[0]
                for r in conn.execute(
                    sa.text(
                        """UPDATE knowledge_import_runs r SET state = 'failed', error = 'worker_lost',
                               finished_at = now(), updated_at = now()
                           WHERE r.state IN ('queued', 'running')
                             AND r.updated_at < now() - make_interval(mins => :m)
                             AND NOT EXISTS (
                                 SELECT 1 FROM jobs j
                                 WHERE j.idempotency_key = :kind || ':' || CAST(r.id AS TEXT)
                                   AND j.status IN ('queued', 'running'))
                           RETURNING CAST(r.import_id AS TEXT)"""
                    ),
                    {"m": stale_minutes, "kind": RUN_KIND},
                )
            ]

    def require_strip(self, run_id: str, job_id: str, lease_token: str) -> None:
        with self._engine.begin() as conn:
            self._lock_job(conn, run_id, job_id, lease_token)
            conn.execute(
                sa.text(
                    """UPDATE knowledge_import_runs
                       SET plan = jsonb_set(COALESCE(plan, '{}'::jsonb), '{strip_macros}', 'true'::jsonb),
                           updated_at = now() WHERE id = :r"""
                ),
                {"r": run_id},
            )

    def adopt_plan(
        self,
        run_id: str,
        job_id: str,
        lease_token: str,
        *,
        import_id: str,
        space_id: str,
        progress: dict[str, Any],
    ) -> list[dict[str, Any]] | None:
        with self._engine.begin() as conn:
            self._lock_job(conn, run_id, job_id, lease_token)
            prior = conn.execute(
                sa.text(
                    """SELECT plan FROM knowledge_import_runs
                       WHERE import_id = :i AND space_id = :s AND id <> :r AND plan IS NOT NULL AND mode = 'import'
                         AND EXISTS (SELECT 1 FROM knowledge_import_artifacts a
                                     WHERE a.import_id = :i AND a.space_id = :s)
                       ORDER BY created_at DESC, id LIMIT 1"""
                ),
                {"i": import_id, "s": space_id, "r": run_id},
            ).first()
            if prior is None:
                return None
            conn.execute(
                sa.text(
                    """UPDATE knowledge_import_artifacts SET run_id = :r, updated_at = now(), reconciled_at = NULL,
                           error = CASE WHEN state = 'failed' THEN NULL ELSE error END,
                           state = CASE WHEN state = 'failed' THEN 'planned' ELSE state END
                       WHERE import_id = :i AND space_id = :s"""
                ),
                {"r": run_id, "i": import_id, "s": space_id},
            )
            conn.execute(
                sa.text(
                    """UPDATE knowledge_import_runs SET plan = CAST(:plan AS jsonb), progress = CAST(:p AS jsonb),
                           phase = 'importing', updated_at = now() WHERE id = :r"""
                ),
                {"r": run_id, "plan": json.dumps(prior[0]), "p": json.dumps(progress)},
            )
            return self._run_artifacts(conn, run_id)
