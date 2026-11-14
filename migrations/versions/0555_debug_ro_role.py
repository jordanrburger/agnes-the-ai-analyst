from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0555_debug_ro_role"
down_revision: str | Sequence[str] | None = "0554_artifact_guest_invites"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE = "agnes_debug_ro"
SCHEMA = "agnes_debug"

_FUNCTIONS = (
    f"""
    CREATE OR REPLACE FUNCTION {SCHEMA}.numbers(j jsonb) RETURNS jsonb
    LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $f$
        SELECT CASE WHEN jsonb_typeof(j) = 'object' THEN COALESCE(
            (SELECT jsonb_object_agg(key, value) FROM jsonb_each(j) WHERE jsonb_typeof(value) IN ('number', 'boolean') AND key ~ '^[a-z][a-z0-9_]{{0,39}}$'),
            '{{}}'::jsonb
        ) END
    $f$
    """,
    f"""
    CREATE OR REPLACE FUNCTION {SCHEMA}.error_class(t text) RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $f$
        SELECT CASE WHEN t IS NULL THEN NULL ELSE COALESCE(
            substring(t from '^(([a-z_][a-z0-9_]*\\.)*[A-Z][A-Za-z0-9]*(Error|Exception|Timeout|Cancelled|Canceled|Interrupt))'),
            'other'
        ) END
    $f$
    """,
    f"""
    CREATE OR REPLACE FUNCTION {SCHEMA}.json_key(doc text, k text) RETURNS text
    LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $f$
    DECLARE
        j jsonb;
    BEGIN
        j := doc::jsonb;
        IF jsonb_typeof(j) = 'object' AND jsonb_typeof(j -> k) = 'string' THEN
            RETURN left(j ->> k, 200);
        END IF;
        RETURN NULL;
    EXCEPTION WHEN others THEN
        RETURN NULL;
    END
    $f$
    """,
    f"""
    CREATE OR REPLACE FUNCTION {SCHEMA}.fp(t text) RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $f$
        SELECT left(md5(t), 10)
    $f$
    """,
)

_VIEWS: dict[str, str] = {
    "sp_drives": """
        SELECT connection_id, drive_id, site_id, delta_status,
               delta_synced_at, content_synced_at, content_read_at, acl_read_at, acl_gap_since, reconciled_at,
               requested_gen, completed_gen, content_completed_gen,
               requested_gen - content_completed_gen AS content_backlog,
               lease_epoch, content_lease_epoch, walk_epoch, binding_version,
               walk_started_at, walk_finished_at,
               walk_error IS NOT NULL AS walk_failed,
               agnes_debug.error_class(walk_error) AS walk_error_class,
               content_cursor IS NULL AS content_cursor_empty,
               agnes_debug.fp(content_cursor) AS content_cursor_fp,
               acl_cursor IS NULL AS acl_cursor_empty,
               agnes_debug.fp(acl_cursor) AS acl_cursor_fp,
               agnes_debug.numbers(walk_stats) AS walk_stats,
               agnes_debug.numbers(walk_checkpoint) AS walk_checkpoint
        FROM public.sp_drives
    """,
    "jobs": """
        SELECT id, kind, status, priority, run_after, attempts, max_attempts, lease_expires_at, leased_by,
               created_at, started_at, finished_at,
               agnes_debug.json_key(payload_json, 'connection_id') AS connection_id,
               agnes_debug.json_key(payload_json, 'drive_id') AS drive_id,
               agnes_debug.error_class(error) AS error_class,
               length(error) AS error_len
        FROM public.jobs
    """,
    "extraction_runs": """
        SELECT id, connection_id, job_id, status, phase, started_at, finished_at, checkpoint_at,
               files_seen, files_done, enumeration_done, parent_run_id, shards_total, shards_done,
               agnes_debug.numbers(progress) AS progress,
               agnes_debug.numbers(usage) AS usage,
               error IS NOT NULL AS failed,
               agnes_debug.error_class(error) AS error_class
        FROM public.extraction_runs
    """,
    "sync_state": """
        SELECT table_id, last_sync, rows, file_size_bytes, uncompressed_size_bytes, columns, status,
               key_kind, wait_until, scratch_peak_bytes,
               agnes_debug.numbers(wait_state) AS wait_state,
               agnes_debug.error_class(error) AS error_class
        FROM public.sync_state
    """,
    "sync_history": """
        SELECT id, table_id, synced_at, rows, duration_ms, status,
               agnes_debug.error_class(error) AS error_class
        FROM public.sync_history
    """,
    "sp_file_bindings": """
        SELECT connection_id, drive_id, binding_state, count(*) AS files,
               count(DISTINCT acl_set_id) AS acl_sets,
               min(bound_at) AS oldest_bound_at, max(bound_at) AS newest_bound_at,
               max(binding_version) AS max_binding_version
        FROM public.sp_file_bindings
        GROUP BY connection_id, drive_id, binding_state
    """,
    "sp_acl_sets": """
        SELECT id, connection_id, drive_id, parent_acl_set_id, version, principals_hash AS acl_hash, status,
               fetched_at, last_attempt_at, last_attempt_status,
               agnes_debug.error_class(error_detail) AS error_class
        FROM public.sp_acl_sets
    """,
    "sp_membership_snapshots": """
        SELECT tenant_id, last_attempt_status, count(*) AS users,
               min(completed_at) AS oldest_completed_at, max(completed_at) AS newest_completed_at,
               max(last_attempt_at) AS newest_attempt_at,
               count(*) FILTER (WHERE refresh_requested_at IS NOT NULL) AS refresh_requested
        FROM public.sp_membership_snapshots
        GROUP BY tenant_id, last_attempt_status
    """,
    "sp_directory_sync": """
        SELECT connection_id, resource, requested_gen, completed_gen, escalated_gen, oldest_unprocessed_at,
               last_ok_at, consent_denied_until, subscription_expires_at,
               delta_link IS NULL AS delta_cursor_empty,
               agnes_debug.fp(delta_link) AS delta_cursor_fp,
               agnes_debug.error_class(last_error) AS error_class
        FROM public.sp_directory_sync
    """,
    "sp_site_group_snapshots": """
        SELECT connection_id, site_id, status, count(*) AS groups,
               min(completed_at) AS oldest_completed_at, max(completed_at) AS newest_completed_at,
               max(last_attempt_at) AS newest_attempt_at
        FROM public.sp_site_group_snapshots
        GROUP BY connection_id, site_id, status
    """,
    "sharepoint_connection_state": """
        SELECT connection_id, kind, updated_at, agnes_debug.numbers(payload) AS state
        FROM public.sharepoint_connection_state
    """,
    "sharepoint_crawl_items": """
        SELECT connection_id, kind, count(*) AS items,
               count(*) FILTER (WHERE failed_entry IS NOT NULL) AS failed,
               count(*) FILTER (WHERE empty_entry IS NOT NULL) AS empty,
               max(updated_at) AS newest_update
        FROM public.sharepoint_crawl_items
        GROUP BY connection_id, kind
    """,
    "corpus_file_counts": """
        SELECT corpus_id, processing_status, sp_origin, file_type, count(*) AS files,
               sum(size_bytes) AS size_bytes, min(updated_at) AS oldest_update, max(updated_at) AS newest_update
        FROM public.corpus_files
        GROUP BY corpus_id, processing_status, sp_origin, file_type
    """,
    "corpus_event_counts": """
        SELECT corpus_id, change, date_trunc('day', observed_at) AS day, count(*) AS events
        FROM public.corpus_file_events
        WHERE observed_at > now() - interval '30 days'
        GROUP BY corpus_id, change, date_trunc('day', observed_at)
    """,
    "source_connections": """
        SELECT id, name, source_type, is_default, created_at
        FROM public.source_connections
    """,
    "process_restart_requests": """
        SELECT id, target, lane, requested_at, acks
        FROM public.process_restart_requests
    """,
    "admin_queue_backlog": """
        SELECT queue_key, count(*) AS items
        FROM public.admin_queue_backlog
        GROUP BY queue_key
    """,
    "pg_activity": """
        SELECT pid, usename, application_name, state, wait_event_type, wait_event,
               backend_start, xact_start, query_start, state_change,
               now() - query_start AS running_for,
               agnes_debug.fp(query) AS query_fp
        FROM pg_catalog.pg_stat_activity
        WHERE datname = current_database()
    """,
    "table_stats": """
        SELECT relname, n_live_tup, n_dead_tup, last_autovacuum, last_autoanalyze,
               pg_total_relation_size(relid) AS total_bytes
        FROM pg_catalog.pg_stat_user_tables
    """,
}

_CREATE_ROLE_AND_GRANT = f"""
DO $do$
DECLARE
    attempt integer := 0;
BEGIN
    LOOP
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{ROLE}') THEN
                CREATE ROLE {ROLE} NOLOGIN;
            END IF;
            GRANT USAGE ON SCHEMA {SCHEMA} TO {ROLE};
            GRANT SELECT ON ALL TABLES IN SCHEMA {SCHEMA} TO {ROLE};
            EXIT;
        EXCEPTION
            WHEN duplicate_object OR unique_violation OR undefined_object THEN
                attempt := attempt + 1;
                IF attempt >= 20 THEN
                    RAISE;
                END IF;
                PERFORM pg_sleep(0.05 * attempt);
        END;
    END LOOP;
EXCEPTION
    WHEN insufficient_privilege THEN
        RAISE NOTICE 'role {ROLE} not created: the database user cannot create roles';
END
$do$
"""


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    op.execute(f"REVOKE ALL ON SCHEMA {SCHEMA} FROM PUBLIC")
    for statement in _FUNCTIONS:
        op.execute(statement)
    for name, select in _VIEWS.items():
        op.execute(f"CREATE OR REPLACE VIEW {SCHEMA}.{name} AS {select}")
    op.execute(_CREATE_ROLE_AND_GRANT)


def downgrade() -> None:
    op.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
