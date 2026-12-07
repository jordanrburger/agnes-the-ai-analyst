"""One-shot DuckDB → Postgres data migration.

Usage:

    # Dry-run all tasks (no PG writes)
    python -m scripts.migrate_duckdb_to_pg --dry-run

    # Live migration of every registered table
    python -m scripts.migrate_duckdb_to_pg

    # Just one table, then validate
    python -m scripts.migrate_duckdb_to_pg --only users --validate

The framework:

  - :func:`build_task_list` iterates ``Base.metadata.sorted_tables`` and
    returns a :class:`~tasks.GenericCopyTask` for every table, substituting
    an explicit override from :data:`~tasks.EXPLICIT_TASKS` when one exists.
  - Each task's ``.run()`` selects rows from DuckDB and INSERTs into PG with
    ``ON CONFLICT DO NOTHING`` so re-runs are idempotent.
  - Each task's ``.validate()`` compares row counts + a SHA-256 checksum over
    the PK column set — bit-for-bit equality is too noisy given timestamp
    precision differences, but PK-set equality + count parity is the
    strongest practical signal.

Backwards-compatible shim layer:
  The public names ``MigrationTask``, ``TASKS``, ``run_task``,
  ``validate_task``, and ``run_all`` are preserved so that existing tests
  and operator scripts continue to work unchanged.  ``MigrationTask`` is an
  alias for :class:`~tasks.GenericCopyTask`.  ``TASKS`` is the full ordered
  list produced by :func:`build_task_list`.

After cutover, the DuckDB ``system.duckdb`` file becomes a one-time
snapshot — never written to again. Analytics keep using their own
``analytics.duckdb`` and ``extract.duckdb`` files, unaffected.
"""

from __future__ import annotations

import logging
from typing import Any

import duckdb
from sqlalchemy.engine import Engine

# re-exported for any external consumers
from scripts.migrate_duckdb_to_pg.tasks import _JSON_COLUMNS as _JSON_COLUMNS
from scripts.migrate_duckdb_to_pg.tasks import EXPLICIT_TASKS, GenericCopyTask
from scripts.migrate_duckdb_to_pg.tasks import _build_insert as _build_insert
from scripts.migrate_duckdb_to_pg.tasks import _checksum as _checksum
from scripts.migrate_duckdb_to_pg.tasks import _normalize_for_pg as _normalize_for_pg
from scripts.migrate_duckdb_to_pg.tasks import _resolved_columns as _resolved_columns
from src.sql_ident import quote_ident

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Public type alias — kept for backwards compatibility
# ---------------------------------------------------------------------------

#: Alias so ``from scripts.migrate_duckdb_to_pg import MigrationTask`` keeps
#: working in the existing tests.
MigrationTask = GenericCopyTask


# ---------------------------------------------------------------------------
# PK column map — drives validate_task for every table
# ---------------------------------------------------------------------------

# Composite PKs can't be inferred from Base.metadata cheaply at runtime
# (the inspector would need a live connection), so we maintain an explicit
# map for tables whose PK is NOT a single column named "id".
_PK_COLUMNS: dict[str, list[str]] = {
    "instance_mirror_cursors": ["entity"],
    "instance_mirror_people": ["source_user_id"],
    "instance_mirror_samples": ["source", "thread_id"],
    "agent_responsibilities": ["agent_id", "position"],
    "chat_outside_values": ["session_id", "value_hash"],
    "directory_admin_edits": ["person_id", "field"],
    "directory_scim_resources": ["source", "scim_id"],
    "directory_photos": ["person_id", "provider"],
    "directory_source_rows": ["source", "person_id"],
    "unit_groups": ["group_id"],
    "directory_absences": ["source", "person_id", "start_date", "end_date"],
    "access_policy_writers": ["table_id"],
    "data_app_jobs": ["app_id", "name"],
    "data_app_agent_access": ["app_id"],
    "home_pin_values": ["pin_id"],
    "app_menu_sections": ["app_slug"],
    "workflow_run_history": ["artifact_id"],
    "agent_exchange_policies": ["owner_user_id"],
    "workflow_event_webhooks": ["workflow_artifact_id"],
    "workflow_triggers": ["workflow_artifact_id"],
    "workflow_job_grants": ["workflow_artifact_id"],
    "brain_assignments": ["item_id"],
    "brain_comment_links": ["thread_id"],
    "brain_page_state": ["page_id"],
    "brain_comment_link_items": ["thread_id", "item_id"],
    "brain_conflict_comments": ["proposal_id"],
    "brain_test_data": ["run_id"],
    "brain_score_stories": ["set_id"],
    "brain_score_story_results": ["run_id", "position"],
    "brain_score_story_recordings": ["set_id"],
    "workflow_job_links": ["root_run_id", "invocation_key"],
    "workflow_run_inputs": ["run_id"],
    "workflow_run_event_sequences": ["root_run_id"],
    "product_events": ["event_id"],
    "mcp_client_names": ["credential_key"],
    "monitoring_delivery_receipts": ["user_id", "client_id", "finding_id", "attention_revision"],
    "monitoring_evaluation_requests": ["set_id", "request_key"],
    "monitoring_finding_states": ["user_id", "finding_id"],
    "admin_queue_notification_state": ["queue_key"],
    "personal_agents": ["user_id"],
    "knowledge_repositories": ["user_id"],
    "knowledge_repository_files": ["user_id", "path"],
    "knowledge_repository_links": ["user_id", "from_path", "to_path", "link_text"],
    "knowledge_repository_leases": ["user_id"],
    "agent_notify_outbox": ["key"],
    "agent_thread_post_receipts": ["producer_key"],
    "user_memory_settings": ["user_id"],
    "document_reader_access": ["connection_id", "user_id"],
    "document_reader_files": ["connection_id", "user_id", "file_id"],
    "document_reader_workbooks": ["file_id"],
    "document_source_collections": ["collection_id"],
    "session_classification_chunks": ["source", "thread_id", "idx"],
    "session_sensitivity_answers": ["sha256", "model", "questions"],
    "session_sensitivity_state": ["key"],
    "chat_channel_members": ["channel_id", "user_id"],
    "chat_channel_scope_items": ["channel_id", "resource_type", "resource_id"],
    "chat_channel_read_marks": ["thread_id", "user_id"],
    "personal_agent_spend": ["attempt_id"],
    "artifact_editor_assist_spend": ["attempt_id"],
    "artifact_comment_reactions": ["target_id", "user_id"],
    "admin_queue_backlog": ["queue_key", "item_id"],
    "notification_inbox_seen": ["user_id"],
    "chat_broker_tickets": ["token"],
    "chat_card_facts": ["session_id", "request_id"],
    "fast_path_decisions": ["source", "thread_id", "turn_index"],
    "chat_owner": ["chat_id"],
    "artifact_search_sections": ["artifact_id", "page_id", "ordinal", "model_fingerprint"],
    "search_vectors": ["doc_id", "model"],
    "extraction_run_days": ["day", "connection_id", "status", "phase", "top_level"],
    "artifact_page_aliases": ["artifact_id", "alias"],
    "artifact_revision_link_scans": ["page_id", "revision"],
    "artifact_revision_links": ["page_id", "revision", "ordinal"],
    "artifact_assets": ["artifact_id", "sha256"],
    "artifact_asset_refs": ["artifact_id", "sha256", "holder_kind", "holder_id", "revision"],
    "artifact_asset_leases": ["artifact_id", "sha256", "holder"],
    "artifact_revision_outlines": ["page_id", "revision"],
    "artifact_media_conversions": ["page_id", "publish_token"],
    "artifact_text_edits": ["artifact_id", "publish_token"],
    "artifact_parts": ["artifact_id", "sha256"],
    "artifact_version_parts": ["artifact_id", "number", "role", "name"],
    "artifact_look_locks": ["artifact_id"],
    "artifact_working_copy_revisions": ["working_copy_id", "revision"],
    "artifact_working_copy_md_edits": ["working_copy_id", "revision"],
    "render_evidence": ["job_id", "idx"],
    "artifact_previews": ["artifact_id", "version_number"],
    "data_app_screenshots": ["app_id", "deployment_id"],
    "chat_turns": ["chat_id", "turn_id"],
    "llm_call_intents": ["call_id"],
    "client_session_events": ["part", "session_id", "event_key"],
    "client_session_projections": ["session_id"],
    "telemetry_batches": ["received_on", "id"],
    "otlp_outcome_minutes": ["minute", "replica", "signal", "outcome"],
    "otlp_rejected_token_minutes": ["minute", "replica", "token_id", "user_id", "reason", "scheme", "user_agent"],
    "otlp_lock_wait_minutes": ["minute", "replica"],
    "worker_route_minutes": ["minute", "replica", "method", "route"],
    "worker_load_minutes": ["minute", "replica"],
    "private_client_sessions": ["client_session_id", "user_id"],
    "artifact_user_grants": ["artifact_id", "user_id"],
    "artifact_access_ends": ["artifact_id", "target_kind", "target_id"],
    "artifact_agent_content_grants": ["artifact_id", "agent_id"],
    "artifact_sheet_drafts": ["artifact_id"],
    "artifact_reader_drafts": ["artifact_id", "version_number", "page_key", "reader_kind", "reader_id"],
    "artifact_response_receipts": ["artifact_id", "reader_kind", "reader_id", "ref"],
    "artifact_thumbs": ["artifact_id", "width"],
    "artifact_link_words": ["words"],
    "artifact_sheet_draft_changes": ["artifact_id", "revision"],
    "artifact_page_versions": ["page_id", "number"],
    "artifact_spaces": ["artifact_id"],
    "artifact_space_members": ["space_artifact_id", "member_artifact_id"],
    "purchased_access_groups": ["access_id", "group_id"],
    "wallet_notice_settings": ["user_id"],
    "spending_mandate_spenders": ["mandate_id", "principal_type", "principal_id"],
    "voice_call_transcript_chunks": ["call_id", "seq"],
    "agent_voice_settings": ["agent_id"],
    "user_preferences": ["user_id"],
    "user_agent_approval_levels": ["user_id", "agent_id"],
    "user_agent_admin_tools": ["user_id", "agent_id"],
    "user_agent_listings": ["user_id", "agent_id"],
    "agent_voice_extensions": ["extension"],
    "user_phone_pins": ["user_id"],
    "voice_dtmf_failures": ["call_sid", "kind", "seq"],
    "teams_identities": ["user_id"],
    "google_chat_bindings": ["user_id"],
    "teams_binding_codes": ["tenant_id", "aad_object_id"],
    "teams_threads": ["chat_id"],
    "agent_instruction_artifacts": ["agent_id"],
    "ui_preview_feedback": ["preview_key", "user_id"],
    "workflows": ["artifact_id"],
    "workflow_versions": ["artifact_id", "version_number"],
    "workflow_deputies": ["artifact_id", "deputy_user_id"],
    "workflow_receipt_events": ["receipt_id", "seq"],
    "workflow_event_keys": ["artifact_id", "source", "event_key"],
    "workflow_event_revisions": ["artifact_id", "source", "event_key", "revision"],
    "workflow_cursors": ["artifact_id", "source", "scope"],
    "workflow_watch_items": ["run_id"],
    # 2026-09-23 autonomous coding agents (PG-only; keep the map honest)
    "agent_execution_profiles": ["agent_id"],
    "computer_assignments": ["agent_id"],
    "knowledge_import_flows": ["nonce"],
    "knowledge_import_items": ["import_id", "kind", "source_id"],
    "knowledge_import_pages": ["cloud_id", "source_page_id"],
    "agent_pauses": ["agent_id"],
    "agent_priorities": ["agent_id"],
    "agent_avatars": ["agent_id"],
    "home_layouts": ["user_id"],
    "data_package_quality_reports": ["package_id"],
    "agent_contacts": ["agent_id", "user_id"],
    "agent_question_hops": ["question_id", "seq"],
    "agent_task_runs": ["run_id"],
    "agent_tool_approvals": ["agent_id", "grant_key"],
    "mcp_source_member_access": ["source_id"],
    "chat_upload_conversions": ["upload_id"],
    "chat_turn_outputs": ["session_id", "turn_id", "path"],
    "metric_execution_policies": ["metric_id"],
    "metric_owners": ["metric_id"],
    "certified_query_checks": ["certification_id"],
    "certified_query_recertification_notices": ["certification_id", "artifact_id"],
    "metric_reference_links": ["metric_id"],
    "semantic_feedback_votes": ["feedback_id", "user_id"],
    "mcp_source_status": ["source_id"],
    "mcp_source_instructions": ["source_id"],
    "issue_triage": ["issue_id"],
    "issue_released_keys": ["issue_id", "external_key"],
    "issue_relinks": ["issue_id", "from_key"],
    "issue_participants": ["issue_id", "user_id"],
    "issue_connector_people": ["connector_id", "external_user_id"],
    "issue_connector_messages": ["connector_id", "external_message_id"],
    "issue_duplicates": ["issue_id"],
    "issue_answer_holds": ["issue_id"],
    "agent_trigger_deliveries": ["trigger_id", "delivery_id"],
    "facts_llm_cache": ["cache_key"],  # 0097: content-hash LLM response cache (PG-only, but keep the map honest)
    "user_group_members": ["user_id", "group_id"],
    "data_app_files": ["app_id", "path"],
    "data_app_collaborators": ["app_id", "principal_type", "principal_id"],
    "data_app_usage_days": ["app_id", "day", "user_id"],
    "data_app_path_usage_days": ["app_id", "day", "user_id", "path"],
    "sync_state": ["table_id"],
    "instance_templates": ["key"],
    "view_ownership": ["view_name"],
    "column_metadata": ["table_id", "column_name"],
    "data_package_semantic_models": ["package_id", "model_id"],
    "bq_metadata_cache": ["table_id"],
    "user_sync_settings": ["user_id", "dataset"],
    "table_profiles": ["table_id"],
    "telegram_links": ["user_id"],
    "pending_codes": ["code"],
    "session_processor_state": ["processor_name", "session_file"],
    "session_classification": ["source", "thread_id"],
    "session_extraction_state": ["session_file"],
    "usage_session_summary": ["session_file"],
    "usage_tool_daily": ["day", "tool_name", "source"],
    "usage_turn_days": ["session_file", "user_id", "day", "model"],
    "usage_activity_rows": ["session", "day", "model", "basis"],
    "usage_activity_days": ["user_id", "day", "model"],
    "usage_activity_day_sessions": ["user_id", "day"],
    "usage_session_days": ["who", "day"],
    "usage_event_days": ["day", "who"],
    "usage_event_skill_days": ["day", "skill_name"],
    "usage_event_counts": ["day", "who"],
    "usage_skill_event_counts": ["day", "skill_name"],
    "usage_marketplace_item_daily": ["day", "source", "type", "parent_plugin", "name"],
    "usage_marketplace_item_window": ["period_label", "source", "type", "parent_plugin", "name"],
    "marketplace_plugins": ["marketplace_id", "name"],
    "marketplace_plugin_history": ["marketplace_id", "name"],
    "user_store_installs": ["user_id", "entity_id"],
    "store_entity_votes": ["entity_id", "user_id"],
    "store_lint_dismissals": ["entity_id", "rule_id"],
    "store_lint_entity_state": ["entity_id"],
    "user_plugin_optouts": ["user_id", "marketplace_id", "plugin_name"],
    "data_package_tables": ["package_id", "table_id"],
    "user_stack_subscriptions": ["user_id", "resource_type", "resource_id"],
    # v63-v67 MCP / Cowork tables
    "tool_registry": ["tool_id"],
    "tool_grants": ["tool_id", "group_id"],
    "mcp_secrets": ["source_id"],
    "mcp_user_secrets": ["source_id", "user_id"],
    "system_secrets": ["name"],
    "data_package_tools": ["package_id", "tool_id"],
    # v68 cloud-chat tables (chat_sessions / chat_messages use id PK)
    "user_workdirs": ["user_email"],
    # v79 named source connections (source_connections uses id PK)
    "connection_secrets": ["connection_id"],
    # v80 OAuth 2.1 MCP connector — non-`id` primary keys.
    "oauth_clients": ["client_id"],
    "oauth_auth_codes": ["code"],
    "oauth_access_tokens": ["token"],
    "oauth_refresh_tokens": ["token"],
    # v92 chat-driven onboarding — journey state keyed by user_id.
    "user_journey_state": ["user_id"],
    # v96 agent profiles + agent-as-API — composite PKs.
    "agent_scope": ["agent_id", "item_type", "item_id"],
    "idempotency_keys": ["key", "owner_user_id", "agent_id"],
    # v109 outbound MCP OAuth data layer — non-`id` primary keys.
    "mcp_source_oauth_clients": ["source_id"],
    "mcp_user_oauth_tokens": ["source_id", "user_id"],
    "mcp_oauth_flows": ["nonce"],
    # fact-graph-over-Collections §6 prerequisite — PG-only, no DuckDB
    # source table at all (see GenericCopyTask's "table absent in DuckDB"
    # handling); PK is the mapped corpus_files.id, not a generated "id".
    "corpus_file_sources": ["corpus_file_id"],
    # fact-graph facts tables (0076) — likewise PG-only with no DuckDB
    # source; registered here so validate() never falls back to SELECT id.
    "node_aliases": ["type", "natural_key"],
    "corrections": ["subject_kind", "subject_id"],
    # fact-graph alias provenance (0084) — per-corpus join table over
    # node_aliases, likewise PG-only with no DuckDB source.
    "node_alias_sources": ["type", "natural_key", "corpus_id"],
    "node_alias_file_sources": ["type", "natural_key", "corpus_file_id"],
    "node_match_keys": ["type", "key_kind", "key_value", "natural_key"],
    "node_match_key_sources": ["type", "natural_key", "corpus_file_id"],
    "graph_keep_apart": ["apart_id", "side", "natural_key"],
    "claim_values": ["claim_id", "key", "ord"],
    # external SSO login (0079) — PG-only with no DuckDB source; the
    # identity table's PK IS the bound user (one external identity per
    # user), and sso_config keeps its default "id" PK.
    "user_external_identities": ["user_id"],
    # SharePoint crawl/facts per-connection state (0096) — PG-only with no
    # DuckDB source; PK is (connection_id, kind), not "id".
    "sharepoint_connection_state": ["connection_id", "kind"],
    # SharePoint crawl per-file state (0110) — PG-only with no DuckDB
    # source; PK is (connection_id, kind, stable_id), not "id".
    "sharepoint_crawl_items": ["connection_id", "kind", "stable_id"],
    "sharepoint_facts_docs": ["connection_id", "doc_key"],
    "sharepoint_label_observations": ["connection_id", "item_id"],
    # per-collection fact stats (0105) — PG-only with no DuckDB source; the
    # summary row is keyed by the collection alone, the two membership
    # tables by (collection, fact) / (collection, edge). `extraction_
    # conditions` (0104) keeps a plain "id" PK and needs no entry.
    "graph_collection_stats": ["corpus_id"],
    "node_collection_membership": ["corpus_id", "fact_id"],
    "edge_collection_membership": ["corpus_id", "edge_id"],
    # per-type companion to graph_collection_stats (0110) — PG-only with no
    # DuckDB source; keyed by (collection, type), not "id".
    "node_collection_type_counts": ["corpus_id", "type"],
    "node_collection_acl_membership": ["corpus_id", "acl_set_id", "fact_id"],
    # conversation-corpus push sink resume point (0118) — PG-only with no
    # DuckDB source; keyed by the sink's name, not "id".
    "export_watermarks": ["name"],
    # Per-user Google group sync clock (PG-only, migration 0175)
    "google_group_sync_state": ["user_id"],
    "org_sources": ["source"],
    "user_org_attributes": ["email"],
    "directory_sync_rows": ["source", "email"],
    "job_descriptions": ["user_id"],
    "source_user_credentials": ["connection_key", "user_id"],
    "source_oauth_flows": ["nonce"],
    "group_sync_state": ["user_id", "source"],
    "materialized_result_bases": ["table_id"],
    # artifacts (0122) — PG-only with no DuckDB source; a version is keyed
    # by (artifact, number), a grant by (artifact, group), and a quota
    # counter by (scope, key, bucket) because the time bucket IS part of its
    # identity. The parent `artifacts`, the comment tables, the invitations
    # and the deletion outbox all keep a plain "id" PK and need no entry.
    "artifact_versions": ["artifact_id", "number"],
    "artifact_grants": ["artifact_id", "group_id"],
    "artifact_counters": ["scope", "key", "bucket"],
    "artifact_search_index": ["artifact_id"],
    "content_system_example_imports": ["example_slug"],
    "agent_connection_sign_ins": ["agent_id", "source_id"],
    "agent_action_tools": ["agent_id", "tool_id"],
    "design_system_versions": ["design_system_id", "number"],
    # artifacts wave 2 (0123) — PG-only with no DuckDB source. A stored
    # snapshot is keyed by (artifact, query name) because the object it
    # indexes is overwritten in place: there is exactly one current result
    # per query, never a history. `artifact_reads` and `artifact_webhooks`
    # keep a plain "id" PK and need no entry.
    "artifact_data_snapshots": ["artifact_id", "query_name"],
    "artifact_metric_usage": ["artifact_id", "query_name"],
    "artifact_certified_query_usage": ["artifact_id", "query_name"],
    "artifact_certified_locks": ["artifact_id", "query_name"],
    # artifacts personal tags (0125) — PG-only with no DuckDB source; one
    # row per (user, artifact, tag), so the triple IS the identity.
    "artifact_user_tags": ["user_id", "artifact_id", "tag"],
    "data_app_alert_settings": ["app_id"],
    "data_app_alert_slack_channels": ["id"],
    "data_app_alert_webhooks": ["id"],
    "data_app_alert_events": ["id"],
    "data_app_alert_deliveries": ["id"],
    "data_app_user_tags": ["user_id", "app_id", "tag"],
    # session facet extraction (0122) — PG-only with no DuckDB source; keyed
    # by (source, thread_id) so a chat thread and an analyst session id
    # never collide, not "id".
    "session_facets": ["source", "thread_id"],
    # human annotations on a session (0138) — PG-only with no DuckDB source;
    # keyed by the listing's own session_file, not "id".
    "session_annotations": ["session_file"],
    # Session-analysis clustering (0146_session_topics). Like session_facets
    # above, these are keyed on natural pairs/triples rather than "id".
    "session_facet_embeddings": ["source", "thread_id", "embedding_model"],
    "embedding_serving": ["key"],
    "embedding_fill": ["model"],
    "corpus_chunk_vectors": ["chunk_id", "model"],
    "corpus_chunk_reuse": ["file_id", "text_sha256", "model"],
    "knowledge_repository_chunk_vectors": ["chunk_id", "model"],
    "session_topics": ["run_id", "topic_id"],
    "session_topic_assignments": ["run_id", "source", "thread_id"],
    "session_failure_issues": ["cluster_key"],
    "session_failure_issue_conversations": ["issue_id", "source", "thread_id"],
    "memory_signal_captures": ["source", "thread_id", "prompt_version"],
    "memory_item_domains": ["item_id", "domain_id"],
    "memory_item_dismissals": ["user_id", "item_id"],
    "memory_item_usage": ["source", "thread_id", "item_id", "revision", "kind"],
    "company_decision_usage": ["source", "thread_id", "decision_id", "kind", "user_id"],
    "decision_request_votes": ["request_id", "user_id"],
    "rolling_notification_counts": ["user_id", "event_key"],
    "memory_check_attempts": ["session_id"],
    "memory_open_questions": ["question_key"],
    "memory_open_question_groups": ["question_key"],
    "memory_signal_placements": ["signal_id"],
    "agent_job_bindings": ["job_id"],
    "copilot_background_runs": ["job_id"],
    "agent_turn_outcomes": ["chat_id", "turn_id"],
    "sp_drives": ["connection_id", "drive_id"],
    "sp_drive_folders": ["connection_id", "drive_id", "item_id"],
    "sp_acl_set_principals": ["acl_set_id", "version", "principal_kind", "principal_ref"],
    "sp_acl_entry_exclusions": ["acl_set_id", "version", "permission_id"],
    "sp_file_bindings": ["corpus_file_id"],
    "sp_site_group_snapshots": ["connection_id", "site_id", "group_id"],
    "sp_site_group_snapshot_members": [
        "connection_id",
        "site_id",
        "group_id",
        "generation",
        "principal_kind",
        "principal_ref",
    ],
    "sp_site_policies": ["connection_id", "site_id"],
    "sp_site_policy_principals": ["connection_id", "site_id", "list", "principal_kind", "principal_ref"],
    "sp_membership_snapshots": ["user_id"],
    "sp_membership_snapshot_members": ["user_id", "generation", "principal_kind", "principal_ref"],
    "sp_directory_sync": ["connection_id", "resource"],
    "sp_walk_items": ["connection_id", "drive_id", "epoch", "item_id"],
    "sp_walk_reads": ["connection_id", "drive_id", "epoch", "item_id"],
    "artifact_follows": ["user_id", "artifact_id"],
    "artifact_recent_opens": ["user_id", "artifact_id"],
    "artifact_prepared_consents": ["artifact_id", "user_id"],
    "artifact_prepared_results": ["artifact_id", "user_id"],
    "personal_agent_settings": ["user_id"],
    "chat_channel_context_blocks": ["channel_id", "kind", "ref_id"],
    "chat_channel_context_policy": ["channel_id"],
    "chat_channel_member_guard_rails": ["channel_id", "user_id"],
    "chat_channel_contribution_guard_rails": ["contribution_id", "position"],
    "chat_channel_contribution_uses": ["contribution_id", "turn_id"],
    "chat_channel_artifact_grants": ["channel_id", "user_id", "artifact_id"],
    "account_merges": ["merged_user_id"],
    "account_email_changes": ["user_id"],
}


# ---------------------------------------------------------------------------
# Task builder
# ---------------------------------------------------------------------------


def primary_key_columns(table) -> list[str]:
    return _PK_COLUMNS.get(table.name) or [c.name for c in table.primary_key.columns] or ["id"]


def build_task_list() -> list[GenericCopyTask]:
    """Return migration tasks for every PG table, ordered by FK depth.

    Uses ``Base.metadata.sorted_tables`` for topological ordering.  Each
    table gets a :class:`GenericCopyTask`; tables in :data:`EXPLICIT_TASKS`
    use their registered override instead.
    """
    import src.models  # noqa: F401 — ensure all models are registered
    from src.db_pg import Base

    tasks: list[GenericCopyTask] = []
    for table in Base.metadata.sorted_tables:
        explicit = EXPLICIT_TASKS.get(table.name)
        if explicit is not None:
            tasks.append(explicit)
        else:
            pk_cols = primary_key_columns(table)
            tasks.append(GenericCopyTask(table_name=table.name, pk_columns=pk_cols))
    return tasks


# ---------------------------------------------------------------------------
# Public interface: all_table_names_handled
# ---------------------------------------------------------------------------


def all_table_names_handled() -> set[str]:
    """Names of PG tables this script can migrate.

    Used by
    ``tests/db_pg/test_data_migration.py::test_every_pg_model_has_a_migration_task``
    to catch new models added without migration coverage.  Returns the full
    set regardless of :data:`EXPLICIT_TASKS` — every table in
    ``Base.metadata`` is reachable (either via an explicit override or the
    generic copy loop).
    """
    import src.models  # noqa: F401
    from src.db_pg import Base

    return {t.name for t in Base.metadata.sorted_tables}


# ---------------------------------------------------------------------------
# Lazy TASKS list (backwards-compatible public attribute)
# ---------------------------------------------------------------------------

# Built once on first access via module-level assignment.  The existing tests
# do ``from scripts.migrate_duckdb_to_pg import TASKS`` and iterate it; the
# list must be fully populated at import time.
TASKS: list[GenericCopyTask] = build_task_list()


# ---------------------------------------------------------------------------
# Backwards-compatible shim functions (run_task / validate_task / run_all)
# ---------------------------------------------------------------------------


def run_task(
    task: GenericCopyTask,
    duck_conn: duckdb.DuckDBPyConnection,
    pg_engine: Engine,
    dry_run: bool = False,
) -> int:
    """Copy ``task.source_table`` from DuckDB into ``task.target_table`` in PG.

    Returns the number of rows considered.  ``ON CONFLICT (pk) DO NOTHING``
    may drop PK duplicates silently, so this is NOT the rows-inserted count.
    """
    return task.run(duck_conn, pg_engine, dry_run=dry_run)


def validate_task(
    task: GenericCopyTask,
    duck_conn: duckdb.DuckDBPyConnection,
    pg_engine: Engine,
) -> dict[str, Any]:
    """Compare row counts + PK-set checksums between DuckDB and PG."""
    return task.validate(duck_conn, pg_engine)


def reset_target_state_tables(pg_engine: Engine) -> int:
    """Empty every PG state table before a DuckDB→PG copy (B1 — retry safety).

    The copy uses bare ``INSERT … ON CONFLICT DO NOTHING`` (deliberately
    bare, to honour every UNIQUE constraint — see ``tasks._build_insert``).
    That makes a RETRY into a NON-EMPTY target silently keep the PREVIOUS
    attempt's content: any row edited in the source between a failed first
    attempt and the retry collides on its key, is skipped by ``DO NOTHING``,
    and keeps its stale value — and a ``COUNT(*)``-only verify can't see it
    because the counts still match.

    When the target is meant to be a fresh mirror of the source (an explicit
    one-time cutover), truncate it first: a first attempt truncates
    near-empty tables (only alembic's small seeds), a retry discards the
    partial/stale copy so the following INSERT lands every current value.
    Truncating all present tables in one statement (+ CASCADE) satisfies
    inter-table foreign keys.

    Only tables that actually EXIST in the target are truncated — a partial
    alembic state or a dropped table must not crash the reset; the copy that
    follows surfaces a genuinely-missing table as a per-table error.

    ⚠️ Callers must gate this on an explicit one-time-cutover intent. The
    docker-compose ``data-migrate`` one-shot re-runs on every ``compose up``
    and must NOT truncate live post-cutover data — hence ``run_all`` only
    resets when ``reset_target=True`` (the ``--reset-target`` CLI flag /
    the applier path), never by default.

    Returns the number of rows discarded.
    """
    import sqlalchemy as sa

    import src.models  # noqa: F401 — register every model on Base.metadata
    from src.db_pg import Base

    tables = list(Base.metadata.sorted_tables)
    if not tables:
        return 0
    with pg_engine.begin() as conn:
        existing = set(
            conn.execute(
                sa.text("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
            ).scalars()
        )
        present = [t for t in tables if t.name in existing]
        discarded = 0
        for t in present:
            n = conn.execute(sa.text(f"SELECT COUNT(*) FROM {quote_ident(t.name)}")).scalar()
            discarded += int(n or 0)
        log.info(
            "reset target before DuckDB→PG copy: discarding %d pre-existing "
            "row(s) across %d PG table(s) so the copy starts from an empty "
            "mirror (no stale row can survive a retry — B1).",
            discarded,
            len(present),
        )
        if present:
            quoted = ", ".join(quote_ident(t.name) for t in present)
            conn.execute(sa.text(f"TRUNCATE {quoted} CASCADE"))
    return discarded


def run_all(
    duck_conn: duckdb.DuckDBPyConnection,
    pg_engine: Engine,
    only: list[str] | None = None,
    dry_run: bool = False,
    validate: bool = True,
    progress_callback: Any | None = None,
    reset_target: bool = False,
) -> list[dict[str, Any]]:
    """Run every registered task (or a subset by ``only``).

    Halt-on-first-failure semantics (H6): once any task's copy or
    validate step raises, subsequent tasks are NOT executed. They
    still produce a per-task entry — ``{"table": ..., "skipped":
    True, "reason": "halted after prior task failure"}`` — so callers
    see the full inventory at-a-glance, but no further INSERTs are
    issued against the target PG. The migrator's caller (``main()``)
    then refuses to flip_backend, so a partial-state PG never goes
    live.

    Per-task entry contract:
    - Copy failure: ``{"table": ..., "error": ...}``
    - Validate failure: ``{"table": ..., "error": ...}``
    - Skipped after prior failure: ``{"table": ..., "skipped": True, "reason": ...}``
    - Success with validate=True: full validate report (``duckdb_rows``,
      ``pg_rows``, ``checksum_match``, etc.).
    - Success with validate=False: ``{"table": ..., "ok": True}``.

    Callers like :func:`~scripts.db_state_migrator.copy_duckdb_to_pg`
    split reports into ok / err / skipped buckets by inspecting which
    of those keys is present.

    Idempotency: ``ON CONFLICT DO NOTHING`` means a successful retry
    after the operator fixes the failing table is safe — re-running
    overwrites nothing in already-migrated tables and resumes the
    halted ones.

    Optional ``progress_callback`` (C.1): called once per task as
    ``cb(target_table, tables_done, tables_total)`` BEFORE the task
    runs. ``tables_done`` is the count of tasks already attempted
    (0-indexed at first call); ``tables_total`` is the size of the
    selected task list. Halted tasks are still counted because the
    caller (e.g. JobWriter.update_table_progress) uses the value to
    drive the UI progress bar, which should reflect "we've made it
    this far through the inventory" rather than "this many succeeded".
    Keep the migrator subscript independently callable: when
    ``progress_callback`` is None the function behaves identically to
    pre-C.1.
    """
    # B1 — when the caller asserts a one-time cutover (``reset_target``),
    # empty the target first so the ``ON CONFLICT DO NOTHING`` copy can't
    # keep stale rows from a prior failed attempt. Never on by default: the
    # compose ``data-migrate`` one-shot re-runs every boot and must not
    # truncate live post-cutover data.
    if reset_target and not dry_run:
        reset_target_state_tables(pg_engine)

    selected = [t for t in TASKS if not only or t.target_table in only]
    total = len(selected)
    reports: list[dict[str, Any]] = []
    halted = False
    for i, task in enumerate(selected):
        if progress_callback is not None:
            try:
                progress_callback(task.target_table, i, total)
            except Exception:
                # Progress reporting is best-effort — a broken callback
                # must not interrupt the migration. Log and continue.
                log.exception("progress_callback raised for %s", task.target_table)
        if halted:
            reports.append(
                {
                    "table": task.target_table,
                    "skipped": True,
                    "reason": "halted after prior task failure",
                }
            )
            continue
        try:
            run_task(task, duck_conn, pg_engine, dry_run=dry_run)
        except Exception as exc:
            log.exception("task %s failed: %s", task.source_table, exc)
            reports.append({"table": task.target_table, "error": str(exc)})
            halted = True
            continue
        if validate:
            try:
                reports.append(validate_task(task, duck_conn, pg_engine))
            except Exception as exc:
                log.exception("validate %s failed: %s", task.source_table, exc)
                reports.append({"table": task.target_table, "error": str(exc)})
                halted = True
        else:
            reports.append({"table": task.target_table, "ok": True})
    notes_report = next((r for r in reports if r.get("table") == "agent_memories"), None)
    if not halted and not dry_run and notes_report is not None:
        from scripts.migrate_duckdb_to_pg.notes import move_notes

        try:
            notes_report["notes_moved"] = move_notes(pg_engine)
        except Exception as exc:
            log.exception("moving agent_memories into memory_items failed: %s", exc)
            notes_report.clear()
            notes_report.update({"table": "agent_memories", "error": str(exc)})
    # Final ping so callers see done==total at the end of the loop.
    if progress_callback is not None and selected:
        try:
            progress_callback(selected[-1].target_table, total, total)
        except Exception:
            log.exception("progress_callback raised on final tick")
    return reports
