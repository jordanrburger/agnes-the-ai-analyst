"""Repository factory — backend selection lives here, not at the callsites.

Each ``<name>_repo()`` function returns a ready-to-use repository instance:

* ``DATABASE_URL`` (or legacy ``AGNES_DB_URL``) unset  → DuckDB ``system.duckdb`` repos
* ``DATABASE_URL`` (or legacy ``AGNES_DB_URL``) set    → Postgres-backed ``*_pg`` repos

Postgres is the canonical, only-growing app-state backend. The DuckDB
backend is frozen (PG-first ratchet, A3 — see ``CLAUDE.md`` -> "Dual-backend
discipline"): existing pairs below stay registered on both backends, but a
NEW repo key registers Postgres-only. Resolving a Postgres-only repo while
the active backend is DuckDB raises :class:`RequiresPostgresBackend` instead
of constructing anything.

Callsites import factory functions instead of repository classes:

    # Before
    from src.repositories.users import UserRepository
    repo = UserRepository(conn)

    # After
    from src.repositories import users_repo
    repo = users_repo()

The choice is computed per-call, so a process that flips the env var in
tests (via ``monkeypatch.setenv``) immediately routes to the new
backend. DuckDB repos accept a fresh cursor on the singleton system DB;
PG repos accept the singleton engine.

We DO NOT mix backends within a request: every factory consults the
same env var, so within one request all repos resolve to the same
side. Cross-repo transactional guarantees are then identical to the
pre-existing single-conn behaviour.

Backend dispatch is a *declarative registry*, not a hand-written
two-way ``if`` per repo. :data:`_REGISTRY` maps each repo key to a
``{backend: (module_path, class_name)}`` table, and :func:`_build`
resolves the active backend, imports the class lazily, and constructs
it with that backend's connection argument (see :data:`_ARG_PROVIDERS`).

Adding a new backend (e.g. ``duckdb_quack``, see
``src/db_state_machine.py``) is therefore localised:

  1. teach :func:`use_pg` / a future ``active_backend()`` to return the
     new backend key,
  2. add the new key to :data:`_ARG_PROVIDERS` (how to obtain its
     connection/engine),
  3. fill the new column in :data:`_REGISTRY` (one ``(module, class)``
     per repo).

The dispatch logic in :func:`_build` is backend-count-agnostic — no
per-repo function changes — and ``tests/test_repository_registry.py``
verifies each entry is either fully symmetric or Postgres-only (see
:class:`RequiresPostgresBackend`, below — the DuckDB app-state backend is
frozen post-A3, so a NEW entry never carries a DuckDB backend without one).
"""

from __future__ import annotations

import os
import sys
from importlib import import_module
from typing import TYPE_CHECKING, Any

# Re-exports of the legacy DuckDB connection helpers — many callers
# still ``from src.repositories import get_system_db``. Keep them here
# until those imports are migrated to call the factory directly.
from src.db import get_analytics_db, get_system_db

# Re-exported, not defined here: exception handling is keyed on class identity
# and several test harnesses ``importlib.reload`` this module, which would mint
# a new class and silently unbind the app-wide 501 handler. See
# ``src/repository_errors.py``.
from src.repository_errors import (
    BigQueryRegistryIdTaken,
    HelpRateLimited,
    PoliciedRowDistributionError,
    RequiresPostgresBackend,
)

if TYPE_CHECKING:
    from src.repositories.wallet_finance_pg import WalletFinancePgRepository

__all__ = [
    "get_system_db",
    "get_analytics_db",
    "use_pg",
    "RequiresPostgresBackend",
    "BigQueryRegistryIdTaken",
    "PoliciedRowDistributionError",
    "HelpRateLimited",
    # Core user / RBAC cluster
    "users_repo",
    "user_groups_repo",
    "user_group_members_repo",
    "resource_grants_repo",
    "audit_repo",
    # Ops cluster
    "table_registry_repo",
    "sync_state_repo",
    # Config / templates / tokens
    "metric_repo",
    "glossary_repo",
    "semantic_model_repo",
    "semantic_source_repo",
    "claude_md_template_repo",
    "welcome_template_repo",
    "news_template_repo",
    "access_token_repo",
    "profile_repo",
    # Lookup / cache
    "view_ownership_repo",
    "column_metadata_repo",
    "bq_metadata_cache_repo",
    "sync_settings_repo",
    "notifications_telegram_repo",
    "notifications_pending_code_repo",
    "notifications_script_repo",
    "notifications_inbox_repo",
    "admin_queue_notification_state_repo",
    "support_pull_state_repo",
    "admin_queue_items_repo",
    # Telemetry
    "session_processor_state_repo",
    "observability_views_repo",
    "usage_repo",
    # Per-turn token usage (incl. prompt cache) — Postgres-only
    "usage_turns_repo",
    "usage_days_repo",
    "reports_repo",
    # Store / marketplace
    "marketplace_registry_repo",
    "marketplace_plugins_repo",
    "marketplace_contributions_repo",
    "store_entities_repo",
    "store_entity_votes_repo",
    "user_store_installs_repo",
    "user_curated_subscriptions_repo",
    "store_submissions_repo",
    "store_lint_repo",
    # Data packages / memory / recipes / subscriptions
    "data_packages_repo",
    "authoring_suggestions_repo",
    "memory_domain_suggestions_repo",
    "memory_domains_repo",
    "recipes_repo",
    "user_stack_subscriptions_repo",
    "user_journey_repo",
    # MCP / Cowork
    "mcp_sources_repo",
    "per_user_secrets_repo",
    "shared_secrets_repo",
    "system_secrets_repo",
    "tool_registry_repo",
    "setup_tokens_repo",
    # Outbound MCP OAuth data layer (v109)
    "mcp_source_oauth_clients_repo",
    "mcp_user_oauth_tokens_repo",
    "mcp_oauth_flows_repo",
    # Source connections
    "source_connections_repo",
    "connection_secrets_repo",
    # Cloud chat
    "chat_session_repo",
    "chat_message_repo",
    "user_workdirs_repo",
    # OAuth 2.1 MCP connector
    "oauth_clients_repo",
    # Collections
    "file_corpora_repo",
    "corpus_files_repo",
    "corpus_chunks_repo",
    "corpus_mentions_repo",
    "corpus_file_sources_repo",
    "document_reader_access_repo",
    "corpus_file_events_repo",
    # Node graph over Collections
    "graph_repo",
    "ontology_drafts_repo",
    "share_requests_repo",
    "connection_access_requests_repo",
    "package_access_requests_repo",
    "embedding_serving_repo",
    "graph_ingest_runs_repo",
    "source_anchors_repo",
    "facts_prompt_repo",
    # Built-in extraction run observability (2026-08-31 design §7.1)
    "extraction_runs_repo",
    "extraction_coverage_repo",
    # Fleet-level provider-refusal conditions (TCRD-296 synthesis F.25)
    "extraction_conditions_repo",
    # Table access-policy revision history (#1979)
    "access_policy_revisions_repo",
    # External SSO login (design 2026-08-28)
    "sso_config_repo",
    "user_external_identities_repo",
    "account_merges_repo",
    "account_email_changes_repo",
    # Agent registry (v103) — the Library's agent items
    "agents_repo",
    "agent_instruction_revisions_repo",
    # Agent system-prompt git bindings (2026-09-21 design) — Postgres-only
    "agent_prompt_bindings_repo",
    # Maintained digests (K4, #799)
    "knowledge_digests_repo",
    # Chat sandbox secret broker tickets
    "ticket_repo",
    # Job queue (wave-2B worker runtime foundation)
    "jobs_repo",
    # Data apps (hosted user web apps registry)
    "data_apps_repo",
    # Agent profiles + agent-as-API (v100)
    "llm_usage_repo",
    "idempotency_repo",
    # Agent webhooks + artifacts (v101, agent-api V1b)
    "agent_webhooks_repo",
    "agent_artifacts_repo",
    # Agent memories (v102, agent-api V1c)
    # Agent schedules (v119, agent schedules)
    "agent_schedules_repo",
    "agent_schedule_proposals_repo",
    "knowledge_repositories_repo",
    "knowledge_repository_index_repo",
    "search_index_repo",
    "knowledge_repository_leases_repo",
    "knowledge_repository_share_stops_repo",
    # Agent runs (0121_agent_runs) — Postgres-only
    "agent_runs_repo",
    "agent_job_protocol_repo",
    "copilot_background_runs_repo",
    # Inbound agent triggers (0150_agent_triggers) — Postgres-only
    "agent_triggers_repo",
    # Cross-domain semantic coverage (F4.1) — Postgres-only
    "resource_source_tags_repo",
    # Semantic-layer feedback queue (F4.5) — Postgres-only
    "semantic_feedback_repo",
    "metric_owners_repo",
    "certified_queries_repo",
    "certification_requests_repo",
    "cant_answer_reports_repo",
    "metric_reference_links_repo",
    "metric_approvals_repo",
    "metric_execution_policies_repo",
    # Muted semantic-layer health checks (F4.3) — Postgres-only
    "semantic_health_mutes_repo",
    # Per-chat upload visibility (TEAG-212) — Postgres-only
    "chat_uploads_repo",
    "chat_upload_conversions_repo",
    "chat_turns_repo",
    "chat_turn_outputs_repo",
    # Corporate-memory detection run logs (issue #1971 Part 3) — Postgres-only
    "memory_detection_runs_repo",
    "memory_signals_repo",
    "memory_signal_placements_repo",
    "semantic_annotations_repo",
    "semantic_dataset_links_repo",
    "memory_items_repo",
    "memory_notes_repo",
    "memory_item_links_repo",
    "brain_pages_repo",
    "user_memory_settings_repo",
    "memory_item_usage_repo",
    "memory_checks_repo",
    "brain_score_repo",
    "memory_open_questions_repo",
    "memory_question_asks_repo",
    "decision_offers_repo",
    "company_decisions_repo",
    "company_decision_usage_repo",
    "decision_requests_repo",
    "rolling_notification_counts_repo",
    "sp_content_dependencies_repo",
    "sp_origin_repo",
    "sharepoint_acl_repo",
    "sharepoint_drive_sync_repo",
    "sharepoint_memberships_repo",
    "sharepoint_directory_sync_repo",
    "graph_alias_provenance_repo",
    "graph_merge_repo",
    "improvement_proposals_repo",
    # SharePoint crawl/facts per-connection state — Postgres-only
    "sharepoint_state_repo",
    # SharePoint crawl per-file state (ctag/failed_items/empty_items) — Postgres-only
    "sharepoint_crawl_items_repo",
    "sharepoint_facts_docs_repo",
    "sharepoint_label_observations_repo",
    # Node-extraction LLM response cache (cost-levers spec 2026-09-02, lever B) — Postgres-only
    "facts_llm_cache_repo",
    # SharePoint collection consolidation — Postgres-only
    "sharepoint_collection_consolidation_repo",
    # SharePoint split-merge (crawl/facts state union) — Postgres-only
    "sharepoint_connection_merge_repo",
    # Issue reporting, step 1 (report a problem from every surface) — Postgres-only
    "issue_reports_repo",
    "issue_triage_repo",
    "issue_connectors_repo",
    # LLM observability ledger + chat feedback (design 2026-09-08) — Postgres-only
    "llm_calls_repo",
    "chat_message_feedback_repo",
    "chat_message_reactions_repo",
    "past_conversations_repo",
    "agent_conversation_repo",
    "chat_channel_repo",
    "chat_channel_contributions_repo",
    "collaborative_sessions_repo",
    "web_journeys_repo",
    "chat_cap_refusals_repo",
    # Admin-triggered process restarts (spec 2026-09-29) — Postgres-only
    "process_restart_requests_repo",
    "telemetry_health_repo",
    "worker_load_repo",
    # Export-sink watermarks (design 2026-09-08 §3.12, Task 11) — Postgres-only
    "export_watermarks_repo",
    # Per-user Google Workspace group sync clock — Postgres-only
    "google_group_sync_state_repo",
    "directory_repo",
    "directory_imports_repo",
    "directory_hr_repo",
    "directory_scim_repo",
    "source_user_credentials_repo",
    "source_oauth_flows_repo",
    "group_sync_state_repo",
    "owned_groups_repo",
    "user_lookup_repo",
    "source_enforcement_snapshot_repo",
    "materialized_result_bases_repo",
    # App-owned tables for hosted data apps (write-back declarations) —
    # Postgres-only
    "data_app_deployments_repo",
    "data_app_screenshots_repo",
    "data_app_jobs_repo",
    "access_policy_writers_repo",
    "data_app_usage_repo",
    "data_app_collaborators_repo",
    "data_app_files_repo",
    "data_app_tables_repo",
    "data_app_agent_access_repo",
    # Artifacts (port of the KBC Artifact Hub, issue #2502) — Postgres-only
    "artifacts_repo",
    "artifact_pages_repo",
    "artifact_revision_links_repo",
    "artifact_assets_repo",
    "artifact_revision_outlines_repo",
    "artifact_media_conversions_repo",
    "artifact_text_edits_repo",
    "artifact_html_working_copies_repo",
    "artifact_parts_repo",
    "artifact_search_sections_repo",
    "artifact_agent_content_grants_repo",
    "artifact_spaces_repo",
    "product_events_repo",
    "ops_export_repo",
    "instance_mirror_repo",
    "artifact_access_requests_repo",
    "artifact_ownership_transfers_repo",
    "data_app_ownership_offers_repo",
    "artifact_comments_repo",
    "design_systems_repo",
    "content_system_example_imports_repo",
    # Artifacts wave 2 (live data, readership, change webhooks) — Postgres-only
    "artifact_certified_locks_repo",
    "artifact_data_repo",
    "artifact_reads_repo",
    "artifact_visits_repo",
    "knowledge_imports_repo",
    "artifact_webhooks_repo",
    "artifact_user_tags_repo",
    "data_app_alerts_repo",
    "data_app_user_tags_repo",
    "data_app_scaling_decisions_repo",
    "artifact_watches_repo",
    "artifact_events_repo",
    "artifact_follows_repo",
    "artifact_recent_opens_repo",
    "artifact_prepared_numbers_repo",
    "artifact_reader_drafts_repo",
    "artifact_response_receipts_repo",
    "artifact_thumbs_repo",
    "artifact_sheet_drafts_repo",
    "artifact_working_copies_repo",
    "artifact_editor_assist_spend_repo",
    "personal_agent_settings_repo",
    "personal_agents_repo",
    "personal_agent_batches_repo",
    "personal_agent_spend_repo",
    "personal_agent_rules_repo",
    "standing_instructions_repo",
    "personal_agent_digests_repo",
    "agent_notify_outbox_repo",
    "personal_agent_notices_repo",
    "artifact_decisions_repo",
    "artifact_access_ends_repo",
    "artifact_data_approvals_repo",
    "artifact_guests_repo",
    "workflows_repo",
    "workflow_activations_repo",
    "workflow_borrowed_copies_repo",
    "workflow_authority_repo",
    "workflow_runs_repo",
    "workflow_dispatch_repo",
    "workflow_approvals_repo",
    "workflow_human_tasks_repo",
    "workflow_budget_repo",
    "workflow_events_repo",
    "workflow_engine_repo",
    "workflow_event_webhooks_repo",
    "workflow_triggers_repo",
    "workflow_retention_repo",
    "workflow_job_grants_repo",
    "service_problem_posts_repo",
    "workflow_job_links_repo",
    "workflow_watch_repo",
    "report_action_runs_repo",
    "report_action_dispatches_repo",
    # Session facets (0122_session_facets) — Postgres-only
    "session_facets_repo",
    "client_sessions_repo",
    "otlp_inbox_repo",
    # Human annotations on a session (0138_session_annotations) — Postgres-only
    "session_annotations_repo",
    # Named filter sets on the sessions browser (0144_session_saved_views) — Postgres-only
    "session_saved_views_repo",
    "session_analysis_snapshots_repo",
    "chat_admin_changes_repo",
    "chat_outside_content_repo",
    # Unattended tool approvals per agent (0149_agent_tool_approvals) — Postgres-only
    "agent_tool_approvals_repo",
    "mcp_source_instructions_repo",
    "mcp_source_member_access_repo",
    "mcp_source_status_repo",
    # Per-agent execution profiles (0151_agent_execution_profiles) — Postgres-only
    "agent_execution_profiles_repo",
    "computers_repo",
    "render_jobs_repo",
    "artifact_previews_repo",
    "artifacts_overview_repo",
    "computer_logins_repo",
    "computer_recordings_repo",
    "agent_pauses_repo",
    "agent_run_shadows_repo",
    "agent_avatars_repo",
    "agent_questions_repo",
    "agent_tasks_repo",
    "agent_settings_versions_repo",
    "agent_settings_changes_repo",
    # Credentials an agent holds in its own right (0148_agent_credentials) — Postgres-only
    "agent_credentials_repo",
    "sharing_rules_repo",
    "agent_connection_sign_ins_repo",
    "agent_action_policy_repo",
    "wallet_repo",
    "wallet_finance_repo",
    "wallet_access_repo",
    "ui_preview_feedback_repo",
    # Session-analysis clustering (0146_session_topics) — Postgres-only
    "session_facet_embeddings_repo",
    "session_topics_repo",
    "session_taxonomy_repo",
    "session_failure_issues_repo",
    "session_classification_repo",
    "session_topic_findings_repo",
    "voice_calls_repo",
    "voice_outbound_calls_repo",
    "user_phone_numbers_repo",
    "push_devices_repo",
    "push_deliveries_repo",
    "chat_card_facts_repo",
    "fast_path_decisions_repo",
    "brain_test_data_repo",
    "brain_test_held_repo",
    "agent_voice_settings_repo",
    "user_preferences_repo",
    "daily_budget_topups_repo",
    "google_chat_bindings_repo",
    "home_layouts_repo",
    "data_package_quality_reports_repo",
    "home_pins_repo",
    "nav_pins_repo",
    "app_menu_sections_repo",
    "agent_flags_repo",
    "monitoring_repo",
    "agent_voice_extensions_repo",
    "user_phone_pins_repo",
    "voice_dtmf_failures_repo",
    "teams_identities_repo",
    "teams_threads_repo",
    "job_descriptions_repo",
    "help_records_repo",
    "directory_corrections_repo",
    "directory_changes_repo",
    "unit_groups_repo",
    "directory_absences_repo",
    "agent_place_repo",
    "agent_units_repo",
    "agent_responsibilities_repo",
    "capabilities_repo",
    "capability_evidence_repo",
]


def use_pg() -> bool:
    """Return True when the active backend is Postgres (side-car or cloud).

    Precedence:
      1. ``instance.yaml::database.backend`` — ONLY when EXPLICITLY declared
         (admin-controlled / migrator / first-boot seed).
      2. ``DATABASE_URL`` env var presence (12-factor convention).
      3. ``AGNES_DB_URL`` env var presence (legacy alias).
    """
    try:
        from src.db_state_machine import BackendState, is_backend_explicitly_declared, read_backend_state

        state, _ = read_backend_state()
        if state in (
            BackendState.SIDE_CAR,
            BackendState.CLOUD,
            BackendState.SIDE_CAR_IN_PROGRESS,
            BackendState.CLOUD_IN_PROGRESS,
        ):
            return True
        # Only treat DUCKDB as authoritative when the overlay EXPLICITLY
        # declares it (`database: {backend: duckdb}` present) — an overlay
        # that merely EXISTS (e.g. because an unrelated
        # /admin/server-config save touching only data_source/theme/etc.
        # created the file) with no `database` key at all is NOT a DuckDB
        # declaration. Checking `_OVERLAY_PATH.exists()` alone here used to
        # conflate the two and silently revert a DATABASE_URL-based Postgres
        # instance to an empty DuckDB backend on the next restart — see
        # CHANGELOG "PG-backend-revert" fix.
        if state == BackendState.DUCKDB and is_backend_explicitly_declared():
            return False
    except Exception:
        pass

    # Env-var fallback
    return bool(os.environ.get("DATABASE_URL") or os.environ.get("AGNES_DB_URL"))


def _pg_engine() -> Any:
    from src.db_pg import get_engine

    return get_engine()


# ---------------------------------------------------------------------------
# backend dispatch
# ---------------------------------------------------------------------------

#: Backend keys. New backends append here (and to the data structures below).
DUCKDB = "duckdb"
PG = "pg"


def _active_backend() -> str:
    """The backend key the current request/process resolves to."""
    return PG if use_pg() else DUCKDB


#: How to obtain the constructor argument for each backend. DuckDB repos take
#: a fresh cursor on the singleton system DB; PG repos take the singleton
#: engine. A new backend registers its connection/engine provider here.
#:
#: The providers resolve ``get_system_db`` / ``_pg_engine`` by NAME at call
#: time (the lambda looks them up in this module's globals when invoked), not
#: by capturing the function object at import. This preserves the pre-registry
#: behaviour where each factory called ``get_system_db()`` in its body — tests
#: that ``patch("src.repositories.get_system_db", ...)`` to redirect the system
#: DB must still take effect.
_ARG_PROVIDERS = {
    DUCKDB: lambda: get_system_db(),
    PG: lambda: _pg_engine(),
}

#: ``repo_key -> {backend: (module_path, class_name)}``. The single source of
#: truth for which class implements each repo on each backend. Lazy import by
#: dotted path keeps import cost identical to the old per-function local
#: imports and avoids import cycles (e.g. ``app.*`` repos).
_REGISTRY: dict[str, dict[str, tuple[str, str]]] = {
    # core user / RBAC
    "users": {
        DUCKDB: ("src.repositories.users", "UserRepository"),
        PG: ("src.repositories.users_pg", "UsersPgRepository"),
    },
    "user_groups": {
        DUCKDB: ("src.repositories.user_groups", "UserGroupsRepository"),
        PG: ("src.repositories.user_groups_pg", "UserGroupsPgRepository"),
    },
    "user_group_members": {
        DUCKDB: ("src.repositories.user_group_members", "UserGroupMembersRepository"),
        PG: ("src.repositories.user_group_members_pg", "UserGroupMembersPgRepository"),
    },
    "resource_grants": {
        DUCKDB: ("src.repositories.resource_grants", "ResourceGrantsRepository"),
        PG: ("src.repositories.resource_grants_pg", "ResourceGrantsPgRepository"),
    },
    "audit": {
        DUCKDB: ("src.repositories.audit", "AuditRepository"),
        PG: ("src.repositories.audit_pg", "AuditPgRepository"),
    },
    # ops triad
    "table_registry": {
        DUCKDB: ("src.repositories.table_registry", "TableRegistryRepository"),
        PG: ("src.repositories.table_registry_pg", "TableRegistryPgRepository"),
    },
    "sync_state": {
        DUCKDB: ("src.repositories.sync_state", "SyncStateRepository"),
        PG: ("src.repositories.sync_state_pg", "SyncStatePgRepository"),
    },
    # config / templates / tokens
    "metric": {
        DUCKDB: ("src.repositories.metrics", "MetricRepository"),
        PG: ("src.repositories.metrics_pg", "MetricPgRepository"),
    },
    "glossary": {
        DUCKDB: ("src.repositories.glossary", "GlossaryRepository"),
        PG: ("src.repositories.glossary_pg", "GlossaryPgRepository"),
    },
    "semantic_model": {
        DUCKDB: ("src.repositories.semantic_models", "SemanticModelsRepository"),
        PG: ("src.repositories.semantic_models_pg", "SemanticModelsPgRepository"),
    },
    "semantic_source": {
        DUCKDB: ("src.repositories.semantic_sources", "SemanticSourcesRepository"),
        PG: ("src.repositories.semantic_sources_pg", "SemanticSourcesPgRepository"),
    },
    "claude_md_template": {
        DUCKDB: ("src.repositories.claude_md_template", "ClaudeMdTemplateRepository"),
        PG: ("src.repositories.claude_md_template_pg", "ClaudeMdTemplatePgRepository"),
    },
    "welcome_template": {
        DUCKDB: ("src.repositories.welcome_template", "WelcomeTemplateRepository"),
        PG: ("src.repositories.welcome_template_pg", "WelcomeTemplatePgRepository"),
    },
    "news_template": {
        DUCKDB: ("src.repositories.news_template", "NewsTemplateRepository"),
        PG: ("src.repositories.news_template_pg", "NewsTemplatePgRepository"),
    },
    "access_token": {
        DUCKDB: ("src.repositories.access_tokens", "AccessTokenRepository"),
        PG: ("src.repositories.access_tokens_pg", "AccessTokenPgRepository"),
    },
    "profile": {
        DUCKDB: ("src.repositories.profiles", "ProfileRepository"),
        PG: ("src.repositories.profiles_pg", "ProfilePgRepository"),
    },
    # lookup / cache / settings
    "view_ownership": {
        DUCKDB: ("src.repositories.view_ownership", "ViewOwnershipRepository"),
        PG: ("src.repositories.view_ownership_pg", "ViewOwnershipPgRepository"),
    },
    "column_metadata": {
        DUCKDB: ("src.repositories.column_metadata", "ColumnMetadataRepository"),
        PG: ("src.repositories.column_metadata_pg", "ColumnMetadataPgRepository"),
    },
    "bq_metadata_cache": {
        DUCKDB: ("src.repositories.bq_metadata_cache", "BqMetadataCacheRepository"),
        PG: ("src.repositories.bq_metadata_cache_pg", "BqMetadataCachePgRepository"),
    },
    "sync_settings": {
        DUCKDB: ("src.repositories.sync_settings", "SyncSettingsRepository"),
        PG: ("src.repositories.sync_settings_pg", "SyncSettingsPgRepository"),
    },
    "notifications_telegram": {
        DUCKDB: ("src.repositories.notifications", "TelegramRepository"),
        PG: ("src.repositories.notifications_pg", "TelegramPgRepository"),
    },
    "notifications_pending_code": {
        DUCKDB: ("src.repositories.notifications", "PendingCodeRepository"),
        PG: ("src.repositories.notifications_pg", "PendingCodePgRepository"),
    },
    "notifications_script": {
        DUCKDB: ("src.repositories.notifications", "ScriptRepository"),
        PG: ("src.repositories.notifications_pg", "ScriptPgRepository"),
    },
    # telemetry
    "session_processor_state": {
        DUCKDB: ("src.repositories.session_processor_state", "SessionProcessorStateRepository"),
        PG: ("src.repositories.session_processor_state_pg", "SessionProcessorStatePgRepository"),
    },
    "observability_views": {
        DUCKDB: ("src.repositories.observability_views", "ObservabilityViewsRepository"),
        PG: ("src.repositories.observability_views_pg", "ObservabilityViewsPgRepository"),
    },
    "usage": {
        DUCKDB: ("src.repositories.usage", "UsageRepository"),
        PG: ("src.repositories.usage_pg", "UsagePgRepository"),
    },
    "reports": {
        DUCKDB: ("src.repositories.reports", "ReportsRepository"),
        PG: ("src.repositories.reports_pg", "ReportsPgRepository"),
    },
    # store / marketplace
    "marketplace_registry": {
        DUCKDB: ("src.repositories.marketplace_registry", "MarketplaceRegistryRepository"),
        PG: ("src.repositories.marketplace_registry_pg", "MarketplaceRegistryPgRepository"),
    },
    "marketplace_contributions": {
        PG: ("src.repositories.marketplace_contributions_pg", "MarketplaceContributionsPgRepository"),
    },
    "marketplace_plugins": {
        DUCKDB: ("src.repositories.marketplace_plugins", "MarketplacePluginsRepository"),
        PG: ("src.repositories.marketplace_plugins_pg", "MarketplacePluginsPgRepository"),
    },
    "store_entities": {
        DUCKDB: ("src.repositories.store_entities", "StoreEntitiesRepository"),
        PG: ("src.repositories.store_entities_pg", "StoreEntitiesPgRepository"),
    },
    "store_entity_votes": {
        DUCKDB: ("src.repositories.store_entity_votes", "StoreEntityVotesRepository"),
        PG: ("src.repositories.store_entity_votes_pg", "StoreEntityVotesPgRepository"),
    },
    "user_store_installs": {
        DUCKDB: ("src.repositories.user_store_installs", "UserStoreInstallsRepository"),
        PG: ("src.repositories.user_store_installs_pg", "UserStoreInstallsPgRepository"),
    },
    "user_curated_subscriptions": {
        DUCKDB: ("src.repositories.user_curated_subscriptions", "UserCuratedSubscriptionsRepository"),
        PG: ("src.repositories.user_curated_subscriptions_pg", "UserCuratedSubscriptionsPgRepository"),
    },
    "store_submissions": {
        DUCKDB: ("src.repositories.store_submissions", "StoreSubmissionsRepository"),
        PG: ("src.repositories.store_submissions_pg", "StoreSubmissionsPgRepository"),
    },
    "store_lint": {
        DUCKDB: ("src.repositories.store_lint", "StoreLintRepository"),
        PG: ("src.repositories.store_lint_pg", "StoreLintPgRepository"),
    },
    # data packages / memory / recipes / subscriptions
    "data_packages": {
        DUCKDB: ("src.repositories.data_packages", "DataPackagesRepository"),
        PG: ("src.repositories.data_packages_pg", "DataPackagesPgRepository"),
    },
    "memory_domains": {
        DUCKDB: ("src.repositories.memory_domains", "MemoryDomainsRepository"),
        PG: ("src.repositories.memory_domains_pg", "MemoryDomainsPgRepository"),
    },
    "memory_domain_suggestions": {
        DUCKDB: ("src.repositories.memory_domain_suggestions", "MemoryDomainSuggestionsRepository"),
        PG: ("src.repositories.memory_domain_suggestions_pg", "MemoryDomainSuggestionsPgRepository"),
    },
    "authoring_suggestions": {
        DUCKDB: ("src.repositories.authoring_suggestions", "AuthoringSuggestionsRepository"),
        PG: ("src.repositories.authoring_suggestions_pg", "AuthoringSuggestionsPgRepository"),
    },
    "recipes": {
        DUCKDB: ("src.repositories.recipes", "RecipesRepository"),
        PG: ("src.repositories.recipes_pg", "RecipesPgRepository"),
    },
    "user_stack_subscriptions": {
        DUCKDB: ("src.repositories.user_stack_subscriptions", "UserStackSubscriptionsRepository"),
        PG: ("src.repositories.user_stack_subscriptions_pg", "UserStackSubscriptionsPgRepository"),
    },
    "user_journey": {
        DUCKDB: ("src.repositories.user_journey", "UserJourneyRepository"),
        PG: ("src.repositories.user_journey_pg", "UserJourneyPgRepository"),
    },
    # MCP / Cowork
    "mcp_sources": {
        DUCKDB: ("src.repositories.mcp_sources", "MCPSourceRepository"),
        PG: ("src.repositories.mcp_sources_pg", "MCPSourcePgRepository"),
    },
    "per_user_secrets": {
        DUCKDB: ("app.secrets_vault", "PerUserSecretsRepository"),
        PG: ("src.repositories.secrets_vault_pg", "PerUserSecretsPgRepository"),
    },
    "shared_secrets": {
        DUCKDB: ("app.secrets_vault", "SharedSecretsRepository"),
        PG: ("src.repositories.secrets_vault_pg", "SharedSecretsPgRepository"),
    },
    "system_secrets": {
        DUCKDB: ("app.secrets_vault", "SystemSecretsRepository"),
        PG: ("src.repositories.secrets_vault_pg", "SystemSecretsPgRepository"),
    },
    "tool_registry": {
        DUCKDB: ("src.repositories.tool_registry", "ToolRegistryRepository"),
        PG: ("src.repositories.tool_registry_pg", "ToolRegistryPgRepository"),
    },
    "setup_tokens": {
        DUCKDB: ("src.repositories.setup_tokens", "SetupTokenRepository"),
        PG: ("src.repositories.setup_tokens_pg", "SetupTokenPgRepository"),
    },
    # Outbound MCP OAuth data layer (v109)
    "mcp_source_oauth_clients": {
        DUCKDB: ("src.repositories.mcp_source_oauth_clients", "MCPSourceOAuthClientRepository"),
        PG: ("src.repositories.mcp_source_oauth_clients_pg", "MCPSourceOAuthClientPgRepository"),
    },
    "mcp_user_oauth_tokens": {
        DUCKDB: ("src.repositories.mcp_user_oauth_tokens", "MCPUserOAuthTokenRepository"),
        PG: ("src.repositories.mcp_user_oauth_tokens_pg", "MCPUserOAuthTokenPgRepository"),
    },
    "mcp_oauth_flows": {
        DUCKDB: ("src.repositories.mcp_oauth_flows", "MCPOAuthFlowRepository"),
        PG: ("src.repositories.mcp_oauth_flows_pg", "MCPOAuthFlowPgRepository"),
    },
    # source connections
    "source_connections": {
        DUCKDB: ("src.repositories.source_connections", "SourceConnectionsRepository"),
        PG: ("src.repositories.source_connections_pg", "SourceConnectionsPgRepository"),
    },
    "connection_secrets": {
        DUCKDB: ("app.secrets_vault", "ConnectionSecretsRepository"),
        PG: ("src.repositories.secrets_vault_pg", "ConnectionSecretsPgRepository"),
    },
    # cloud chat — the DuckDB side is a single ChatRepository covering all
    # chat tables; the PG side is split per table.
    "chat_session": {
        DUCKDB: ("app.chat.persistence", "ChatRepository"),
        PG: ("src.repositories.chat_sessions_pg", "ChatSessionPgRepository"),
    },
    "chat_message": {
        DUCKDB: ("app.chat.persistence", "ChatRepository"),
        PG: ("src.repositories.chat_messages_pg", "ChatMessagePgRepository"),
    },
    "user_workdirs": {
        DUCKDB: ("app.chat.persistence", "ChatRepository"),
        PG: ("src.repositories.user_workdirs_pg", "UserWorkdirPgRepository"),
    },
    "oauth_clients": {
        DUCKDB: ("src.repositories.oauth_clients", "OAuthClientsRepository"),
        PG: ("src.repositories.oauth_clients_pg", "OAuthClientsPgRepository"),
    },
    # collections
    "file_corpora": {
        DUCKDB: ("src.repositories.file_corpora", "FileCorporaRepository"),
        PG: ("src.repositories.file_corpora_pg", "FileCorporaPgRepository"),
    },
    "corpus_files": {
        DUCKDB: ("src.repositories.corpus_files", "CorpusFilesRepository"),
        PG: ("src.repositories.corpus_files_pg", "CorpusFilesPgRepository"),
    },
    "corpus_chunks": {
        DUCKDB: ("src.repositories.corpus_chunks", "CorpusChunksRepository"),
        PG: ("src.repositories.corpus_chunks_pg", "CorpusChunksPgRepository"),
    },
    # Crawler-anchor mapping (fact-graph-over-Collections §6 prerequisite) —
    # PG-only, A3 ratchet: no DuckDB backend.
    "document_reader_access": {
        PG: ("src.repositories.document_reader_access_pg", "DocumentReaderAccessPgRepository"),
    },
    "corpus_file_sources": {
        PG: ("src.repositories.corpus_file_sources_pg", "CorpusFileSourcesPgRepository"),
    },
    # Observed-change log behind the SharePoint changes feed (2026-08-30) —
    # PG-only, A3 ratchet: no DuckDB backend.
    "corpus_file_events": {
        PG: ("src.repositories.corpus_file_events_pg", "CorpusFileEventsPgRepository"),
    },
    # Node graph over Collections (design doc §2 consequences) — PG-only,
    # A3 ratchet: no DuckDB backend.
    "graph": {
        PG: ("src.repositories.graph_pg", "GraphPgRepository"),
    },
    # Ontology builder draft state (fact-graph-over-Collections §13.2) —
    # PG-only, A3 ratchet: no DuckDB backend.
    "ontology_drafts": {
        PG: ("src.repositories.ontology_drafts_pg", "OntologyDraftsPgRepository"),
    },
    # Persisted ingest run reports (design doc §7.2/§13.2) — PG-only, A3
    # ratchet: no DuckDB backend. Separate repo/table from "graph" above so
    # a report-write failure is structurally never part of the ingest
    # transaction.
    "graph_ingest_runs": {
        PG: ("src.repositories.graph_ingest_runs_pg", "GraphIngestRunsPgRepository"),
    },
    "source_anchors": {
        PG: ("src.repositories.source_anchors_pg", "SourceAnchorsPgRepository"),
    },
    # The admin override for the fact-extraction prompt — PG-only, A3
    # ratchet: no DuckDB backend. Storage is a row in the SHARED
    # `instance_templates` table (key `facts_extraction`), so this adds no
    # schema of its own; a DuckDB instance simply has no override and runs
    # the built-in default.
    "facts_prompt": {
        PG: ("src.repositories.facts_prompt_pg", "FactsPromptPgRepository"),
    },
    # Agent system-prompt git bindings (2026-09-21 git-bound-agent-prompts
    # design) — PG-only, A3 ratchet. Rows in the same SHARED
    # `instance_templates` table keyed `agent:<id>`, so this too adds no
    # schema of its own. The binding could not live on `agents`: that is a
    # frozen pre-A3 pair and the DuckDB ladder is frozen, so new mirrored
    # columns there are forbidden.
    "agent_prompt_bindings": {
        PG: ("src.repositories.agent_prompt_bindings_pg", "AgentPromptBindingsPgRepository"),
    },
    # Built-in extraction run observability (2026-08-31 extraction-
    # observability-ui design §7.1) — PG-only, A3 ratchet: no DuckDB
    # backend. Separate from "jobs" (a frozen pair that owns lifecycle and
    # cannot grow a mutable progress column); `job_id` joins the two.
    "extraction_runs": {
        PG: ("src.repositories.extraction_runs_pg", "ExtractionRunsPgRepository"),
    },
    # Fleet-level provider-refusal conditions the facts-extraction stage
    # cannot retry its way past (TCRD-296 synthesis F.25) — PG-only, A3
    # ratchet: no DuckDB backend.
    "extraction_conditions": {
        PG: ("src.repositories.extraction_conditions_pg", "ExtractionConditionsPgRepository"),
    },
    "extraction_coverage": {
        PG: ("src.repositories.extraction_coverage_pg", "ExtractionCoveragePgRepository"),
    },
    # Table access-policy revision history (#1979 K1-sweep finding 1) —
    # PG-only, A3 ratchet: no DuckDB backend. Deliberately NOT audit_log:
    # `audit_log.params` redacts `access_policy_sql`, so the trail records
    # that a policy changed but never what it was, and "restore this
    # version" needs the body.
    "access_policy_revisions": {
        PG: ("src.repositories.access_policy_revisions_pg", "AccessPolicyRevisionsPgRepository"),
    },
    # External SSO login (design 2026-08-28) — PG-only, A3 ratchet: no
    # DuckDB backend. The singleton runtime config for the `sso` provider
    # slot and the per-user external identity bindings it captures.
    "sso_config": {
        PG: ("src.repositories.sso_config_pg", "SsoConfigPgRepository"),
    },
    "user_external_identities": {
        PG: ("src.repositories.user_external_identities_pg", "UserExternalIdentitiesPgRepository"),
    },
    "account_merges": {
        PG: ("src.repositories.account_merges_pg", "AccountMergesPgRepository"),
    },
    "account_email_changes": {
        PG: ("src.repositories.account_email_changes_pg", "AccountEmailChangesPgRepository"),
    },
    "connection_access_requests": {
        PG: ("src.repositories.connection_access_requests_pg", "ConnectionAccessRequestsPgRepository"),
    },
    "package_access_requests": {
        PG: ("src.repositories.package_access_requests_pg", "PackageAccessRequestsPgRepository"),
    },
    "embedding_serving": {
        PG: ("src.repositories.embedding_serving_pg", "EmbeddingServingPgRepository"),
    },
    # Agent-sharing approval queue (Track C6) — PG-only, A3 ratchet: no
    # DuckDB backend.
    "share_requests": {
        PG: ("src.repositories.share_requests_pg", "ShareRequestsPgRepository"),
    },
    "agent_instruction_revisions": {
        PG: ("src.repositories.agent_instruction_revisions_pg", "AgentInstructionRevisionsPgRepository"),
    },
    # agent registry (v103)
    "agents": {
        DUCKDB: ("src.repositories.agents", "AgentsRepository"),
        PG: ("src.repositories.agents_pg", "AgentsPgRepository"),
    },
    # Maintained digests (K4, #799)
    "knowledge_digests": {
        DUCKDB: ("src.repositories.knowledge_digests", "KnowledgeDigestsRepository"),
        PG: ("src.repositories.knowledge_digests_pg", "KnowledgeDigestsPgRepository"),
    },
    # Chat sandbox secret broker tickets
    "ticket": {
        DUCKDB: ("src.repositories.ticket", "TicketRepository"),
        PG: ("src.repositories.ticket_pg", "TicketPgRepository"),
    },
    # Job queue (wave-2B worker runtime foundation)
    "jobs": {
        DUCKDB: ("src.repositories.jobs", "JobsRepository"),
        PG: ("src.repositories.jobs_pg", "JobsPgRepository"),
    },
    # Data apps (hosted user web apps registry)
    "data_apps": {
        DUCKDB: ("src.repositories.data_apps", "DataAppsRepository"),
        PG: ("src.repositories.data_apps_pg", "DataAppsPgRepository"),
    },
    # "agents" (agent registry v103 + agent profiles/agent-as-API v100 share
    # the same table/repo pair) is registered once above.
    "llm_usage": {
        DUCKDB: ("src.repositories.llm_usage", "LlmUsageRepository"),
        PG: ("src.repositories.llm_usage_pg", "LlmUsagePgRepository"),
    },
    "idempotency": {
        DUCKDB: ("src.repositories.idempotency", "IdempotencyRepository"),
        PG: ("src.repositories.idempotency_pg", "IdempotencyPgRepository"),
    },
    # Agent webhooks + artifacts (v101, agent-api V1b)
    "agent_webhooks": {
        DUCKDB: ("src.repositories.agent_webhooks", "AgentWebhooksRepository"),
        PG: ("src.repositories.agent_webhooks_pg", "AgentWebhooksPgRepository"),
    },
    "agent_artifacts": {
        DUCKDB: ("src.repositories.agent_artifacts", "AgentArtifactsRepository"),
        PG: ("src.repositories.agent_artifacts_pg", "AgentArtifactsPgRepository"),
    },
    # Agent memories (v102, agent-api V1c)
    # Agent schedules (v119, agent schedules)
    "agent_schedules": {
        DUCKDB: ("src.repositories.agent_schedules", "AgentSchedulesRepository"),
        PG: ("src.repositories.agent_schedules_pg", "AgentSchedulesPgRepository"),
    },
    "agent_schedule_proposals": {
        PG: ("src.repositories.agent_schedule_proposals_pg", "AgentScheduleProposalsPgRepository"),
    },
    "knowledge_repositories": {
        PG: ("src.repositories.knowledge_repositories_pg", "KnowledgeRepositoriesPgRepository"),
    },
    "knowledge_repository_index": {
        PG: ("src.repositories.knowledge_repository_index_pg", "KnowledgeRepositoryIndexPgRepository"),
    },
    "search_index": {
        PG: ("src.repositories.search_index_pg", "SearchIndexPgRepository"),
    },
    "corpus_mentions": {
        PG: ("src.repositories.corpus_mentions_pg", "CorpusMentionsPgRepository"),
    },
    "knowledge_repository_leases": {
        PG: ("src.repositories.knowledge_repository_leases_pg", "KnowledgeRepositoryLeasesPgRepository"),
    },
    "knowledge_repository_share_stops": {
        PG: ("src.repositories.knowledge_repository_share_stops_pg", "KnowledgeRepositoryShareStopsPgRepository"),
    },
    # Agent runs (0121_agent_runs) — POSTGRES-ONLY under the A3 ratchet. No
    # DUCKDB key by design: a brand-new app-state table gets no DuckDB
    # sibling, so resolving this on a DuckDB instance raises
    # RequiresPostgresBackend (typed 501 via app/main.py) rather than
    # querying a table that is not there. Every WRITE call site additionally
    # swallows that error — recording a run must never break the run.
    "agent_runs": {
        PG: ("src.repositories.agent_runs_pg", "AgentRunsPgRepository"),
    },
    "agent_job_protocol": {
        PG: ("src.repositories.agent_job_protocol_pg", "AgentJobProtocolPgRepository"),
    },
    "copilot_background_runs": {
        PG: ("src.repositories.copilot_background_runs_pg", "CopilotBackgroundRunsPgRepository"),
    },
    # Inbound agent triggers + their deliveries (0150_agent_triggers) —
    # POSTGRES-ONLY under the A3 ratchet.
    "agent_triggers": {
        PG: ("src.repositories.agent_triggers_pg", "AgentTriggersPgRepository"),
    },
    # Cross-domain semantic coverage (F4.1) — POSTGRES-ONLY, the first entry
    # registered under the A3 PG-first ratchet. No DUCKDB key by design: the
    # DuckDB app-state backend is frozen, so resolving this on a DuckDB
    # instance raises RequiresPostgresBackend (translated to a typed 501 by
    # app/main.py) instead of silently reading a table that does not exist.
    "resource_source_tags": {
        PG: ("src.repositories.resource_source_tags_pg", "ResourceSourceTagsPgRepository"),
    },
    # Semantic-layer feedback queue (F4.5) — POSTGRES-ONLY, same reasoning as
    # the entry above.
    "semantic_feedback": {
        PG: ("src.repositories.semantic_feedback_pg", "SemanticFeedbackPgRepository"),
    },
    # Muted semantic-layer health checks (F4.3) — POSTGRES-ONLY, same
    # reasoning as the two entries above.
    "semantic_health_mutes": {
        PG: ("src.repositories.semantic_health_mutes_pg", "SemanticHealthMutesPgRepository"),
    },
    # Per-chat upload visibility (TEAG-212) — POSTGRES-ONLY. Scopes which
    # chat(s) an uploaded file is delivered into; see
    # src/repositories/chat_uploads_pg.py.
    "metric_owners": {
        PG: ("src.repositories.metric_owners_pg", "MetricOwnersPgRepository"),
    },
    "certified_queries": {
        PG: ("src.repositories.certified_queries_pg", "CertifiedQueriesPgRepository"),
    },
    "certification_requests": {
        PG: ("src.repositories.certification_requests_pg", "CertificationRequestsPgRepository"),
    },
    "cant_answer_reports": {
        PG: ("src.repositories.cant_answer_reports_pg", "CantAnswerReportsPgRepository"),
    },
    "metric_approvals": {
        PG: ("src.repositories.metric_approvals_pg", "MetricApprovalsPgRepository"),
    },
    "metric_reference_links": {
        PG: ("src.repositories.metric_reference_links_pg", "MetricReferenceLinksPgRepository"),
    },
    "metric_execution_policies": {
        PG: ("src.repositories.metric_execution_policies_pg", "MetricExecutionPoliciesPgRepository"),
    },
    "chat_uploads": {
        PG: ("src.repositories.chat_uploads_pg", "ChatUploadsPgRepository"),
    },
    "chat_upload_conversions": {
        PG: ("src.repositories.chat_upload_conversions_pg", "ChatUploadConversionsPgRepository"),
    },
    "chat_turns": {
        PG: ("src.repositories.chat_turns_pg", "ChatTurnsPgRepository"),
    },
    "chat_turn_outputs": {
        PG: ("src.repositories.chat_turn_outputs_pg", "ChatTurnOutputsPgRepository"),
    },
    # Per-assistant-turn token usage — POSTGRES-ONLY, same reasoning. Note
    # the neighbour: "usage" above is the frozen session-grain pair; this is
    # a separate, finer-grained table, not a second backend for it.
    "usage_turns": {
        PG: ("src.repositories.usage_turns_pg", "UsageTurnsPgRepository"),
    },
    "usage_days": {
        PG: ("src.repositories.usage_days_pg", "UsageDaysPgRepository"),
    },
    # LLM observability ledger (design 2026-09-08) — POSTGRES-ONLY, A3
    # ratchet: no DuckDB backend. Resolving this key on a DuckDB-backed
    # instance raises RequiresPostgresBackend; the ledger sink
    # (src.observability.llm_ledger) and UsageAccumulator.flush() both
    # catch that and drop the rows at DEBUG rather than failing the call
    # they are observing.
    "llm_calls": {
        PG: ("src.repositories.llm_calls_pg", "LlmCallsPgRepository"),
    },
    # Chat turn thumbs feedback (design 2026-09-08) — POSTGRES-ONLY, same
    # reasoning as the entry above.
    "chat_message_feedback": {
        PG: ("src.repositories.chat_message_feedback_pg", "ChatMessageFeedbackPgRepository"),
    },
    "chat_message_reactions": {
        PG: ("src.repositories.chat_message_reactions_pg", "ChatMessageReactionsPgRepository"),
    },
    "past_conversations": {
        PG: ("src.repositories.past_conversations_pg", "PastConversationsPgRepository"),
    },
    "agent_conversation": {
        PG: ("src.repositories.agent_conversations_pg", "AgentConversationPgRepository"),
    },
    "chat_channel": {
        PG: ("src.repositories.chat_channels_pg", "ChatChannelsPgRepository"),
    },
    # Client-side web-chat journey timings (#2951 phase 1) — POSTGRES-ONLY,
    # same reasoning as llm_calls above. The ingest route's PG gate
    # (app/api/web_telemetry.py) raises the typed 501 before ever resolving
    # this key on a DuckDB-backed instance.
    "web_journeys": {
        PG: ("src.repositories.web_journeys_pg", "WebJourneysPgRepository"),
    },
    "chat_cap_refusals": {
        PG: ("src.repositories.chat_cap_refusals_pg", "ChatCapRefusalsPgRepository"),
    },
    # Admin-triggered restarts of Agnes's own processes (spec 2026-09-29) —
    # POSTGRES-ONLY. The admin routes (app/api/admin_processes.py) let the
    # typed RequiresPostgresBackend become a 501; the per-process restart
    # watcher (app/process_restart_watch.py) never starts on DuckDB.
    "process_restart_requests": {
        PG: ("src.repositories.process_restart_requests_pg", "ProcessRestartRequestsPgRepository"),
    },
    "telemetry_health": {
        PG: ("src.repositories.telemetry_health_pg", "TelemetryHealthPgRepository"),
    },
    "worker_load": {
        PG: ("src.repositories.worker_load_pg", "WorkerLoadPgRepository"),
    },
    # Corporate-memory detection run logs (issue #1971 Part 3) — POSTGRES-ONLY,
    # A3 ratchet: no DuckDB backend. Resolving this key on a DuckDB-backed
    # instance raises RequiresPostgresBackend (translated to a typed 501 by
    # app/main.py) — the run-log WRITE path (src.memory_detection_logging)
    # catches that and degrades to one warning log line so a DuckDB instance
    # never fails detection itself over a missing observability table.
    "memory_detection_runs": {
        PG: ("src.repositories.memory_detection_runs_pg", "MemoryDetectionRunsPgRepository"),
    },
    "memory_signals": {
        PG: ("src.repositories.memory_signals_pg", "MemorySignalsPgRepository"),
    },
    "memory_signal_placements": {
        PG: ("src.repositories.memory_signal_placements_pg", "MemorySignalPlacementsPgRepository"),
    },
    "semantic_annotations": {
        PG: ("src.repositories.semantic_annotations_pg", "SemanticAnnotationsPgRepository"),
    },
    "semantic_dataset_links": {
        PG: ("src.repositories.semantic_dataset_links_pg", "SemanticDatasetLinksPgRepository"),
    },
    "memory_items": {
        PG: ("src.repositories.memory_items_pg", "MemoryItemsPgRepository"),
    },
    "memory_notes": {
        PG: ("src.repositories.memory_notes_pg", "MemoryNotesPgRepository"),
    },
    "memory_item_links": {
        PG: ("src.repositories.memory_item_links_pg", "MemoryItemLinksPgRepository"),
    },
    "brain_pages": {
        PG: ("src.repositories.brain_pages_pg", "BrainPagesPgRepository"),
    },
    "user_memory_settings": {
        PG: ("src.repositories.user_memory_settings_pg", "UserMemorySettingsPgRepository"),
    },
    "memory_item_usage": {
        PG: ("src.repositories.memory_item_usage_pg", "MemoryItemUsagePgRepository"),
    },
    "memory_checks": {
        PG: ("src.repositories.memory_checks_pg", "MemoryChecksPgRepository"),
    },
    "brain_score": {
        PG: ("src.repositories.brain_score_pg", "BrainScoreRepository"),
    },
    "memory_open_questions": {
        PG: ("src.repositories.memory_open_questions_pg", "MemoryOpenQuestionsPgRepository"),
    },
    "memory_question_asks": {
        PG: ("src.repositories.memory_question_asks_pg", "MemoryQuestionAsksPgRepository"),
    },
    "decision_offers": {
        PG: ("src.repositories.decision_offers_pg", "DecisionOffersPgRepository"),
    },
    "company_decisions": {
        PG: ("src.repositories.company_decisions_pg", "CompanyDecisionsPgRepository"),
    },
    "company_decision_usage": {
        PG: ("src.repositories.company_decision_usage_pg", "CompanyDecisionUsagePgRepository"),
    },
    "decision_requests": {
        PG: ("src.repositories.decision_requests_pg", "DecisionRequestsPgRepository"),
    },
    "rolling_notification_counts": {
        PG: ("src.repositories.rolling_notification_counts_pg", "RollingNotificationCountsPgRepository"),
    },
    "sp_content_dependencies": {
        PG: ("src.repositories.sp_content_dependencies_pg", "SpContentDependenciesPgRepository"),
    },
    "sharepoint_acl": {
        PG: ("src.repositories.sharepoint_acl_pg", "SharePointAclPgRepository"),
    },
    "sharepoint_drive_sync": {
        PG: ("src.repositories.sharepoint_drive_sync_pg", "SharePointDriveSyncPgRepository"),
    },
    "sharepoint_memberships": {
        PG: ("src.repositories.sharepoint_memberships_pg", "SharePointMembershipsPgRepository"),
    },
    "sharepoint_directory_sync": {
        PG: ("src.repositories.sharepoint_directory_sync_pg", "SharePointDirectorySyncPgRepository"),
    },
    "graph_alias_provenance": {
        PG: ("src.repositories.graph_alias_provenance_pg", "GraphAliasProvenancePgRepository"),
    },
    "graph_merge": {
        PG: ("src.repositories.graph_merge_pg", "GraphMergePgRepository"),
    },
    "sp_origin": {
        PG: ("src.repositories.sp_origin_pg", "SpOriginPgRepository"),
    },
    "improvement_proposals": {
        PG: ("src.repositories.improvement_proposals_pg", "ImprovementProposalsPgRepository"),
    },
    # SharePoint crawl/facts per-connection state (horizontal-scale
    # extraction workers) — POSTGRES-ONLY, A3 ratchet: no DuckDB backend.
    # Never resolved directly on a DuckDB-backed instance — the caller
    # (``connectors.sharepoint.state_store``) checks ``use_pg()`` itself and
    # falls back to the pre-existing per-connection JSON file instead, so a
    # crawl in flight keeps working unchanged rather than hitting the typed
    # 501 a route would get.
    "sharepoint_state": {
        PG: ("src.repositories.sharepoint_state_pg", "SharepointStatePgRepository"),
    },
    # SharePoint crawl per-file state (ctag/failed_items/empty_items) —
    # POSTGRES-ONLY, A3 ratchet: split out of "sharepoint_state" above to
    # stop a checkpoint rewriting the whole connection's ctags map (see
    # migration 0110_sharepoint_crawl_items). Same "never resolved on a
    # DuckDB-backed instance" posture: the caller
    # (``connectors.sharepoint.state_store``) checks ``use_pg()`` itself.
    "sharepoint_crawl_items": {
        PG: ("src.repositories.sharepoint_crawl_items_pg", "SharepointCrawlItemsPgRepository"),
    },
    "sharepoint_facts_docs": {
        PG: ("src.repositories.sharepoint_facts_docs_pg", "SharepointFactsDocsPgRepository"),
    },
    "sharepoint_label_observations": {
        PG: ("src.repositories.sharepoint_label_observations_pg", "SharepointLabelObservationsPgRepository"),
    },
    "facts_llm_cache": {
        PG: ("src.repositories.facts_llm_cache_pg", "FactsLlmCachePgRepository"),
    },
    # SharePoint collection consolidation (fold several per-scope
    # collections into one) — POSTGRES-ONLY, A3 ratchet: the tables it
    # touches beyond the frozen file_corpora/corpus_files/corpus_chunks
    # pair (corpus_file_sources, corpus_file_events, claims,
    # node_alias_sources) are themselves PG-only, so the whole operation
    # can never run on a DuckDB-backed instance.
    "sharepoint_collection_consolidation": {
        PG: (
            "src.repositories.sharepoint_collection_consolidation_pg",
            "SharePointCollectionConsolidationPgRepository",
        ),
    },
    # SharePoint split-merge (fold several sibling connections' crawl/facts
    # state back onto one target) — POSTGRES-ONLY, A3 ratchet:
    # `sharepoint_connection_state` (the table this reads/writes) has no
    # DuckDB sibling itself.
    "sharepoint_connection_merge": {
        PG: ("src.repositories.sharepoint_connection_merge_pg", "SharePointConnectionMergePgRepository"),
    },
    # Issue reporting, step 1 (report a problem from every surface) —
    # POSTGRES-ONLY, A3 ratchet: brand-new app-state table pair, no DuckDB
    # backend. Resolving this key on a DuckDB-backed instance raises
    # RequiresPostgresBackend, translated to a typed 501 by app/main.py.
    "issue_reports": {
        PG: ("src.repositories.issue_reports_pg", "IssueReportsPgRepository"),
    },
    "issue_triage": {
        PG: ("src.repositories.issue_triage_pg", "IssueTriagePgRepository"),
    },
    "issue_connectors": {
        PG: ("src.repositories.issue_connectors_pg", "IssueConnectorsPgRepository"),
    },
    # Export-sink watermarks (design 2026-09-08 §3.12, Task 11) —
    # POSTGRES-ONLY, A3 ratchet: no DuckDB backend. The ``conversation-export``
    # worker job resolves ``llm_calls_repo()`` (itself PG-only) FIRST and
    # swallows RequiresPostgresBackend before ever reaching this repo, so a
    # DuckDB-backed instance never resolves this key at all.
    "export_watermarks": {
        PG: ("src.repositories.export_watermarks_pg", "ExportWatermarksPgRepository"),
    },
    # Per-user Google Workspace group sync clock (migration
    # 0175_google_group_sync_state) — POSTGRES-ONLY, A3 ratchet. The only
    # caller, ``app/auth/group_resync.py``, swallows RequiresPostgresBackend:
    # on DuckDB the background resync is a no-op.
    "google_group_sync_state": {
        PG: ("src.repositories.google_group_sync_state_pg", "GoogleGroupSyncStatePgRepository"),
    },
    "directory": {
        PG: ("src.repositories.directory_pg", "DirectoryPgRepository"),
    },
    "directory_imports": {
        PG: ("src.repositories.directory_imports_pg", "DirectoryImportsPgRepository"),
    },
    "directory_hr": {
        PG: ("src.repositories.directory_hr_pg", "DirectoryHrPgRepository"),
    },
    "directory_scim": {
        PG: ("src.repositories.directory_scim_pg", "DirectoryScimPgRepository"),
    },
    "source_user_credentials": {
        PG: ("src.repositories.source_user_credentials_pg", "SourceUserCredentialsPgRepository"),
    },
    "source_oauth_flows": {
        PG: ("src.repositories.source_oauth_flows_pg", "SourceOAuthFlowsPgRepository"),
    },
    "group_sync_state": {
        PG: ("src.repositories.group_sync_state_pg", "GroupSyncStatePgRepository"),
    },
    "owned_groups": {
        PG: ("src.repositories.owned_groups_pg", "OwnedGroupsPgRepository"),
    },
    "user_lookup": {
        PG: ("src.repositories.user_lookup_pg", "UserLookupPgRepository"),
    },
    "source_enforcement_snapshot": {
        PG: ("src.repositories.source_enforcement_snapshot_pg", "SourceEnforcementSnapshotPgRepository"),
    },
    "materialized_result_bases": {
        PG: ("src.repositories.materialized_result_bases_pg", "MaterializedResultBasesPgRepository"),
    },
    # App-owned tables for hosted data apps (write-back declarations,
    # migration 0120_data_app_tables) — POSTGRES-ONLY, A3 ratchet: brand-new
    # app-state table, no DuckDB backend.
    "data_app_tables": {
        PG: ("src.repositories.data_app_tables_pg", "DataAppTablesPgRepository"),
    },
    "data_app_files": {
        PG: ("src.repositories.data_app_files_pg", "DataAppFilesPgRepository"),
    },
    "data_app_deployments": {
        PG: ("src.repositories.data_app_deployments_pg", "DataAppDeploymentsPgRepository"),
    },
    "data_app_screenshots": {
        PG: ("src.repositories.data_app_screenshots_pg", "DataAppScreenshotsPgRepository"),
    },
    "access_policy_writers": {
        PG: ("src.repositories.access_policy_writers_pg", "AccessPolicyWritersPgRepository"),
    },
    "data_app_jobs": {
        PG: ("src.repositories.data_app_jobs_pg", "DataAppJobsPgRepository"),
    },
    "data_app_usage": {
        PG: ("src.repositories.data_app_usage_pg", "DataAppUsagePgRepository"),
    },
    "data_app_collaborators": {
        PG: ("src.repositories.data_app_collaborators_pg", "DataAppCollaboratorsPgRepository"),
    },
    "data_app_agent_access": {
        PG: ("src.repositories.data_app_agent_access_pg", "DataAppAgentAccessPgRepository"),
    },
    # Artifacts — the artifact row, its versions, above-read grants,
    # quota counters and the blob-deletion outbox
    # (migration 0153_artifacts) — POSTGRES-ONLY, A3 ratchet: brand-new
    # app-state tables, no DuckDB backend.
    "artifact_agent_content_grants": {
        PG: ("src.repositories.artifact_agent_content_grants_pg", "ArtifactAgentContentGrantsPgRepository")
    },
    "artifact_pages": {PG: ("src.repositories.artifact_pages_pg", "ArtifactPagesPgRepository")},
    "artifact_revision_links": {
        PG: ("src.repositories.artifact_revision_links_pg", "ArtifactRevisionLinksPgRepository")
    },
    "artifact_assets": {PG: ("src.repositories.artifact_assets_pg", "ArtifactAssetsPgRepository")},
    "artifact_revision_outlines": {
        PG: ("src.repositories.artifact_revision_outlines_pg", "ArtifactRevisionOutlinesPgRepository")
    },
    "artifact_media_conversions": {
        PG: ("src.repositories.artifact_media_conversions_pg", "ArtifactMediaConversionsPgRepository")
    },
    "artifact_text_edits": {PG: ("src.repositories.artifact_text_edits_pg", "ArtifactTextEditsPgRepository")},
    "artifact_html_working_copies": {
        PG: ("src.repositories.artifact_html_working_copies_pg", "ArtifactHtmlWorkingCopiesPgRepository")
    },
    "artifact_parts": {PG: ("src.repositories.artifact_parts_pg", "ArtifactPartsPgRepository")},
    "artifact_search_sections": {
        PG: ("src.repositories.artifact_search_sections_pg", "ArtifactSearchSectionsPgRepository")
    },
    "artifact_spaces": {PG: ("src.repositories.artifact_spaces_pg", "ArtifactSpacesPgRepository")},
    "artifacts": {
        PG: ("src.repositories.artifacts_pg", "ArtifactsPgRepository"),
    },
    "product_events": {
        PG: ("src.repositories.product_events_pg", "ProductEventsPgRepository"),
    },
    "ops_export": {
        PG: ("src.repositories.ops_export_pg", "OpsExportPgRepository"),
    },
    "instance_mirror": {
        PG: ("src.repositories.instance_mirror_pg", "InstanceMirrorPgRepository"),
    },
    "artifact_comments": {
        PG: ("src.repositories.artifact_comments_pg", "ArtifactCommentsPgRepository"),
    },
    "artifact_access_requests": {
        PG: ("src.repositories.artifact_access_requests_pg", "ArtifactAccessRequestsPgRepository"),
    },
    "data_app_ownership_offers": {
        PG: ("src.repositories.data_app_ownership_offers_pg", "DataAppOwnershipOffersPgRepository"),
    },
    "artifact_ownership_transfers": {
        PG: ("src.repositories.artifact_ownership_transfers_pg", "ArtifactOwnershipTransfersPgRepository"),
    },
    "notifications_inbox": {
        PG: ("src.repositories.notifications_inbox_pg", "NotificationsInboxPgRepository"),
    },
    "admin_queue_notification_state": {
        PG: ("src.repositories.admin_queue_notification_state_pg", "AdminQueueNotificationStatePgRepository"),
    },
    "support_pull_state": {
        PG: ("src.repositories.support_pull_state_pg", "SupportPullStatePgRepository"),
    },
    "admin_queue_items": {
        PG: ("src.repositories.admin_queue_items_pg", "AdminQueueItemsPgRepository"),
    },
    "design_systems": {
        PG: ("src.repositories.design_systems_pg", "DesignSystemsPgRepository"),
    },
    "content_system_example_imports": {
        PG: (
            "src.repositories.content_system_example_imports_pg",
            "ContentSystemExampleImportsPgRepository",
        ),
    },
    # Artifacts wave 2 — live-data snapshots, readership and change webhooks
    # (migration 0154_artifacts_live_data) — POSTGRES-ONLY, A3 ratchet:
    # brand-new app-state tables, no DuckDB backend.
    "artifact_certified_locks": {
        PG: ("src.repositories.artifact_certified_locks_pg", "ArtifactCertifiedLocksPgRepository"),
    },
    "artifact_data": {
        PG: ("src.repositories.artifact_data_pg", "ArtifactDataPgRepository"),
    },
    "artifact_reads": {
        PG: ("src.repositories.artifact_reads_pg", "ArtifactReadsPgRepository"),
    },
    "artifact_visits": {
        PG: ("src.repositories.artifact_visits_pg", "ArtifactVisitsPgRepository"),
    },
    "knowledge_imports": {
        PG: ("src.repositories.knowledge_imports_pg", "KnowledgeImportsPgRepository"),
    },
    "artifact_webhooks": {
        PG: ("src.repositories.artifact_webhooks_pg", "ArtifactWebhooksPgRepository"),
    },
    # Personal artifact tags (migration 0156_artifact_user_tags) —
    # POSTGRES-ONLY, A3 ratchet: brand-new app-state table, no DuckDB backend.
    "artifact_user_tags": {
        PG: ("src.repositories.artifact_user_tags_pg", "ArtifactUserTagsPgRepository"),
    },
    "data_app_alerts": {
        PG: ("src.repositories.data_app_alerts_pg", "DataAppAlertsPgRepository"),
    },
    "data_app_user_tags": {
        PG: ("src.repositories.data_app_user_tags_pg", "DataAppUserTagsPgRepository"),
    },
    "data_app_scaling_decisions": {
        PG: ("src.repositories.data_app_scaling_decisions_pg", "DataAppScalingDecisionsPgRepository"),
    },
    # Artifact watches (migration 0159_artifact_watches) — POSTGRES-ONLY,
    # A3 ratchet: brand-new app-state table, no DuckDB backend.
    "artifact_watches": {
        PG: ("src.repositories.artifact_watches_pg", "ArtifactWatchesPgRepository"),
    },
    "artifact_decisions": {
        PG: ("src.repositories.artifact_decisions_pg", "ArtifactDecisionsPgRepository"),
    },
    "artifact_access_ends": {
        PG: ("src.repositories.artifact_access_ends_pg", "ArtifactAccessEndsPgRepository"),
    },
    "artifact_data_approvals": {
        PG: ("src.repositories.artifact_data_approvals_pg", "ArtifactDataApprovalsPgRepository"),
    },
    "artifact_guests": {
        PG: ("src.repositories.artifact_guests_pg", "ArtifactGuestsPgRepository"),
    },
    "workflows": {
        PG: ("src.repositories.workflows_pg", "WorkflowsPgRepository"),
    },
    "workflow_activations": {
        PG: ("src.repositories.workflow_activations_pg", "WorkflowActivationsPgRepository"),
    },
    "workflow_borrowed_copies": {
        PG: ("src.repositories.workflow_borrowed_copies_pg", "WorkflowBorrowedCopiesPgRepository"),
    },
    "workflow_authority": {
        PG: ("src.repositories.workflow_authority_pg", "WorkflowAuthorityPgRepository"),
    },
    "workflow_runs": {
        PG: ("src.repositories.workflow_runs_pg", "WorkflowRunsPgRepository"),
    },
    "workflow_dispatch": {
        PG: ("src.repositories.workflow_dispatch_pg", "WorkflowDispatchPgRepository"),
    },
    "workflow_approvals": {
        PG: ("src.repositories.workflow_approvals_pg", "WorkflowApprovalsPgRepository"),
    },
    "workflow_human_tasks": {
        PG: ("src.repositories.workflow_human_tasks_pg", "WorkflowHumanTasksPgRepository"),
    },
    "workflow_budget": {
        PG: ("src.repositories.workflow_budget_pg", "WorkflowBudgetPgRepository"),
    },
    "workflow_events": {
        PG: ("src.repositories.workflow_events_pg", "WorkflowEventsPgRepository"),
    },
    "workflow_engine": {
        PG: ("src.repositories.workflow_engine_pg", "WorkflowEnginePgRepository"),
    },
    "workflow_event_webhooks": {
        PG: ("src.repositories.workflow_event_webhooks_pg", "WorkflowEventWebhooksPgRepository"),
    },
    "workflow_triggers": {
        PG: ("src.repositories.workflow_triggers_pg", "WorkflowTriggersPgRepository"),
    },
    "workflow_retention": {
        PG: ("src.repositories.workflow_retention_pg", "WorkflowRetentionPgRepository"),
    },
    "workflow_job_grants": {
        PG: ("src.repositories.workflow_job_grants_pg", "WorkflowJobGrantsPgRepository"),
    },
    "service_problem_posts": {
        PG: ("src.repositories.service_problem_posts_pg", "ServiceProblemPostsPgRepository"),
    },
    "workflow_job_links": {
        PG: ("src.repositories.workflow_job_links_pg", "WorkflowJobLinksPgRepository"),
    },
    "workflow_watch": {
        PG: ("src.repositories.workflow_watch_pg", "WorkflowWatchPgRepository"),
    },
    "artifact_events": {
        PG: ("src.repositories.artifact_events_pg", "ArtifactEventsPgRepository"),
    },
    "artifact_follows": {
        PG: ("src.repositories.artifact_follows_pg", "ArtifactFollowsPgRepository"),
    },
    "artifact_recent_opens": {
        PG: ("src.repositories.artifact_recent_opens_pg", "ArtifactRecentOpensPgRepository"),
    },
    "artifact_prepared_numbers": {
        PG: ("src.repositories.artifact_prepared_numbers_pg", "ArtifactPreparedNumbersPgRepository"),
    },
    "artifact_sheet_drafts": {
        PG: ("src.repositories.artifact_sheet_drafts_pg", "ArtifactSheetDraftsPgRepository"),
    },
    "artifact_reader_drafts": {
        PG: ("src.repositories.artifact_reader_drafts_pg", "ArtifactReaderDraftsPgRepository"),
    },
    "artifact_response_receipts": {
        PG: ("src.repositories.artifact_response_receipts_pg", "ArtifactResponseReceiptsPgRepository"),
    },
    "artifact_thumbs": {
        PG: ("src.repositories.artifact_thumbs_pg", "ArtifactThumbsPgRepository"),
    },
    "artifact_working_copies": {
        PG: ("src.repositories.artifact_working_copies_pg", "ArtifactWorkingCopiesPgRepository"),
    },
    "artifact_editor_assist_spend": {
        PG: ("src.repositories.artifact_editor_assist_spend_pg", "ArtifactEditorAssistSpendPgRepository"),
    },
    "personal_agent_settings": {
        PG: ("src.repositories.personal_agent_settings_pg", "PersonalAgentSettingsPgRepository"),
    },
    "personal_agents": {
        PG: ("src.repositories.personal_agents_pg", "PersonalAgentsPgRepository"),
    },
    "personal_agent_spend": {
        PG: ("src.repositories.personal_agent_spend_pg", "PersonalAgentSpendPgRepository"),
    },
    "personal_agent_batches": {
        PG: ("src.repositories.personal_agent_batches_pg", "PersonalAgentBatchesPgRepository"),
    },
    "personal_agent_rules": {
        PG: ("src.repositories.personal_agent_rules_pg", "PersonalAgentRulesPgRepository"),
    },
    "standing_instructions": {
        PG: ("src.repositories.standing_instructions_pg", "StandingInstructionsPgRepository"),
    },
    "agent_notify_outbox": {
        PG: ("src.repositories.agent_notify_outbox_pg", "AgentNotifyOutboxPgRepository"),
    },
    "personal_agent_digests": {
        PG: ("src.repositories.personal_agent_digests_pg", "PersonalAgentDigestsPgRepository"),
    },
    "personal_agent_notices": {
        PG: ("src.repositories.personal_agent_notices_pg", "PersonalAgentNoticesPgRepository"),
    },
    "report_action_runs": {
        PG: ("src.repositories.report_action_runs_pg", "ReportActionRunsPgRepository"),
    },
    "report_action_dispatches": {
        PG: ("src.repositories.report_action_dispatches_pg", "ReportActionDispatchesPgRepository"),
    },
    # Session facets (0122_session_facets) — POSTGRES-ONLY under the A3
    # ratchet. No DuckDB sibling; resolving this on a DuckDB-backed instance
    # raises RequiresPostgresBackend, which app/main.py turns into a 501.
    "session_facets": {
        PG: ("src.repositories.session_facets_pg", "SessionFacetsPgRepository"),
    },
    "client_sessions": {
        PG: ("src.repositories.client_sessions_pg", "ClientSessionsPgRepository"),
    },
    "otlp_inbox": {
        PG: ("src.repositories.otlp_inbox_pg", "OtlpInboxPgRepository"),
    },
    # Human annotations on a session (0138_session_annotations) —
    # POSTGRES-ONLY under the A3 ratchet, same shape as session_facets above.
    "session_annotations": {
        PG: ("src.repositories.session_annotations_pg", "SessionAnnotationsPgRepository"),
    },
    # Named filter sets on the sessions browser (0144_session_saved_views) —
    # POSTGRES-ONLY under the A3 ratchet.
    "session_saved_views": {
        PG: ("src.repositories.session_saved_views_pg", "SessionSavedViewsPgRepository"),
    },
    "session_analysis_snapshots": {
        PG: ("src.repositories.session_analysis_snapshots_pg", "SessionAnalysisSnapshotsPgRepository"),
    },
    "chat_admin_changes": {
        PG: ("src.repositories.chat_admin_changes_pg", "ChatAdminChangesPgRepository"),
    },
    "chat_outside_content": {
        PG: ("src.repositories.chat_outside_content_pg", "ChatOutsideContentPgRepository"),
    },
    # Unattended tool approvals per agent (0149_agent_tool_approvals) —
    # POSTGRES-ONLY under the A3 ratchet.
    "agent_tool_approvals": {
        PG: ("src.repositories.agent_tool_approvals_pg", "AgentToolApprovalsPgRepository"),
    },
    "mcp_source_member_access": {
        PG: ("src.repositories.mcp_source_member_access_pg", "MCPSourceMemberAccessPgRepository"),
    },
    "mcp_source_status": {
        PG: ("src.repositories.mcp_source_status_pg", "MCPSourceStatusPgRepository"),
    },
    "mcp_source_instructions": {
        PG: ("src.repositories.mcp_source_instructions_pg", "MCPSourceInstructionsPgRepository"),
    },
    # Per-agent execution profiles (0151_agent_execution_profiles) —
    # POSTGRES-ONLY under the A3 ratchet.
    "agent_execution_profiles": {
        PG: ("src.repositories.agent_execution_profiles_pg", "AgentExecutionProfilesPgRepository"),
    },
    "computers": {PG: ("src.repositories.computers_pg", "ComputersPgRepository")},
    "render_jobs": {PG: ("src.repositories.render_jobs_pg", "RenderJobsPgRepository")},
    "artifact_previews": {PG: ("src.repositories.artifact_previews_pg", "ArtifactPreviewsPgRepository")},
    "artifacts_overview": {PG: ("src.repositories.artifacts_overview_pg", "ArtifactsOverviewPgRepository")},
    "computer_logins": {PG: ("src.repositories.computer_logins_pg", "ComputerLoginsPgRepository")},
    "computer_recordings": {PG: ("src.repositories.computer_recordings_pg", "ComputerRecordingsPgRepository")},
    # Credentials an agent holds in its own right (0148_agent_credentials) —
    # POSTGRES-ONLY under the A3 ratchet. The MCP forward path tolerates the
    # DuckDB-side RequiresPostgresBackend (no agent credential exists there);
    # the management routes answer the typed 501.
    "agent_connection_sign_ins": {
        PG: ("src.repositories.agent_connection_sign_ins_pg", "AgentConnectionSignInsPgRepository"),
    },
    "agent_action_policy": {
        PG: ("src.repositories.agent_action_policy_pg", "AgentActionPolicyPgRepository"),
    },
    "chat_channel_contributions": {
        PG: ("src.repositories.chat_channel_contributions_pg", "ChatChannelContributionsPgRepository"),
    },
    "collaborative_sessions": {
        PG: ("src.repositories.collaborative_sessions_pg", "CollaborativeSessionsPgRepository"),
    },
    "sharing_rules": {
        PG: ("src.repositories.sharing_rules_pg", "SharingRulesPgRepository"),
    },
    "agent_credentials": {
        PG: ("src.repositories.agent_credentials_pg", "AgentCredentialsPgRepository"),
    },
    "wallet": {
        PG: ("src.repositories.wallet_pg", "WalletPgRepository"),
    },
    "wallet_finance": {
        PG: ("src.repositories.wallet_finance_pg", "WalletFinancePgRepository"),
    },
    "wallet_access": {
        PG: ("src.repositories.wallet_access_pg", "WalletAccessPgRepository"),
    },
    "ui_preview_feedback": {
        PG: ("src.repositories.ui_preview_feedback_pg", "UiPreviewFeedbackPgRepository"),
    },
    # Session-analysis clustering (0146_session_topics) — POSTGRES-ONLY under
    # the A3 ratchet, same as session_facets above. No DuckDB siblings.
    "session_facet_embeddings": {
        PG: (
            "src.repositories.session_facet_embeddings_pg",
            "SessionFacetEmbeddingsPgRepository",
        ),
    },
    "session_topics": {
        PG: ("src.repositories.session_topics_pg", "SessionTopicsPgRepository"),
    },
    "session_taxonomy": {
        PG: ("src.repositories.session_taxonomy_pg", "SessionTaxonomyPgRepository"),
    },
    "session_failure_issues": {
        PG: ("src.repositories.session_failure_issues_pg", "SessionFailureIssuesPgRepository"),
    },
    "session_classification": {
        PG: ("src.repositories.session_classification_pg", "SessionClassificationPgRepository"),
    },
    "session_topic_findings": {
        PG: ("src.repositories.session_topic_findings_pg", "SessionTopicFindingsPgRepository"),
    },
    "voice_calls": {
        PG: ("src.repositories.voice_calls_pg", "VoiceCallsPgRepository"),
    },
    "voice_outbound_calls": {
        PG: ("src.repositories.voice_outbound_calls_pg", "VoiceOutboundCallsPgRepository"),
    },
    "user_phone_numbers": {
        PG: ("src.repositories.user_phone_numbers_pg", "UserPhoneNumbersPgRepository"),
    },
    "push_devices": {
        PG: ("src.repositories.push_devices_pg", "PushDevicesPgRepository"),
    },
    "chat_card_facts": {
        PG: ("src.repositories.chat_card_facts_pg", "ChatCardFactsPgRepository"),
    },
    "fast_path_decisions": {
        PG: ("src.repositories.fast_path_decisions_pg", "FastPathDecisionsPgRepository"),
    },
    "brain_test_data": {
        PG: ("src.repositories.brain_test_data_pg", "BrainTestDataPgRepository"),
    },
    "brain_test_held": {
        PG: ("src.repositories.brain_test_held_pg", "BrainTestHeldPgRepository"),
    },
    "push_deliveries": {
        PG: ("src.repositories.push_deliveries_pg", "PushDeliveriesPgRepository"),
    },
    "agent_pauses": {
        PG: ("src.repositories.agent_pauses_pg", "AgentPausesPgRepository"),
    },
    "agent_run_shadows": {
        PG: ("src.repositories.agent_run_shadows_pg", "AgentRunShadowsPgRepository"),
    },
    "agent_avatars": {
        PG: ("src.repositories.agent_avatars_pg", "AgentAvatarsPgRepository"),
    },
    "agent_tasks": {
        PG: ("src.repositories.agent_tasks_pg", "AgentTasksPgRepository"),
    },
    "agent_settings_changes": {
        PG: ("src.repositories.agent_settings_changes_pg", "AgentSettingsChangesPgRepository"),
    },
    "agent_settings_versions": {
        PG: ("src.repositories.agent_settings_versions_pg", "AgentSettingsVersionsPgRepository"),
    },
    "agent_questions": {
        PG: ("src.repositories.agent_questions_pg", "AgentQuestionsPgRepository"),
    },
    "agent_voice_settings": {
        PG: ("src.repositories.agent_voice_settings_pg", "AgentVoiceSettingsPgRepository"),
    },
    "home_layouts": {
        PG: ("src.repositories.home_layouts_pg", "HomeLayoutsPgRepository"),
    },
    "data_package_quality_reports": {
        PG: ("src.repositories.data_package_quality_reports_pg", "DataPackageQualityReportsPgRepository"),
    },
    "home_pins": {
        PG: ("src.repositories.home_pins_pg", "HomePinsPgRepository"),
    },
    "nav_pins": {
        PG: ("src.repositories.nav_pins_pg", "NavPinsPgRepository"),
    },
    "app_menu_sections": {
        PG: ("src.repositories.app_menu_sections_pg", "AppMenuSectionsPgRepository"),
    },
    "agent_flags": {
        PG: ("src.repositories.agent_flags_pg", "AgentFlagsPgRepository"),
    },
    "monitoring": {
        PG: ("src.repositories.monitoring_pg", "MonitoringPgRepository"),
    },
    "user_preferences": {
        PG: ("src.repositories.user_preferences_pg", "UserPreferencesPgRepository"),
    },
    "daily_budget_topups": {
        PG: ("src.repositories.daily_budget_topups_pg", "DailyBudgetTopupsPgRepository"),
    },
    "google_chat_bindings": {
        PG: ("src.repositories.google_chat_bindings_pg", "GoogleChatBindingsPgRepository"),
    },
    "agent_voice_extensions": {
        PG: ("src.repositories.agent_voice_extensions_pg", "AgentVoiceExtensionsPgRepository"),
    },
    "user_phone_pins": {
        PG: ("src.repositories.user_phone_pins_pg", "UserPhonePinsPgRepository"),
    },
    "voice_dtmf_failures": {
        PG: ("src.repositories.voice_dtmf_failures_pg", "VoiceDtmfFailuresPgRepository"),
    },
    "teams_identities": {
        PG: ("src.repositories.teams_identities_pg", "TeamsIdentitiesPgRepository"),
    },
    "teams_threads": {
        PG: ("src.repositories.teams_threads_pg", "TeamsThreadsPgRepository"),
    },
    "job_descriptions": {PG: ("src.repositories.job_descriptions_pg", "JobDescriptionsPgRepository")},
    "help_records": {PG: ("src.repositories.help_records_pg", "HelpRecordsPgRepository")},
    "directory_changes": {PG: ("src.repositories.directory_changes_pg", "DirectoryChangesPgRepository")},
    "unit_groups": {PG: ("src.repositories.unit_groups_pg", "UnitGroupsPgRepository")},
    "directory_absences": {PG: ("src.repositories.directory_absences_pg", "DirectoryAbsencesPgRepository")},
    "directory_corrections": {
        PG: ("src.repositories.directory_corrections_pg", "DirectoryCorrectionsPgRepository"),
    },
    "agent_place": {PG: ("src.repositories.agent_place_pg", "AgentPlacePgRepository")},
    "agent_units": {PG: ("src.repositories.agent_units_pg", "AgentUnitsPgRepository")},
    "agent_responsibilities": {
        PG: ("src.repositories.agent_responsibilities_pg", "AgentResponsibilitiesPgRepository"),
    },
    "capabilities": {PG: ("src.repositories.capabilities_pg", "CapabilitiesPgRepository")},
    "capability_evidence": {PG: ("src.repositories.capability_evidence_pg", "CapabilityEvidencePgRepository")},
}


def _build(key: str) -> Any:
    """Resolve + construct the repo for ``key`` on the active backend."""
    backend = _active_backend()
    entry = _REGISTRY.get(key, {})
    if backend not in entry:
        if backend == DUCKDB and PG in entry:
            # PG-only repo (post-A3): no DuckDB fallback exists by design —
            # raise the typed error instead of a bare KeyError so callers (and
            # the app-wide exception handler) can translate it into a clean
            # 4xx/501 instead of an unhandled crash.
            raise RequiresPostgresBackend(key)
        raise KeyError(f"no '{backend}' repository registered for '{key}' (known: {sorted(entry)})")
    module_path, class_name = entry[backend]
    klass = getattr(import_module(module_path), class_name)
    repo = klass(_ARG_PROVIDERS[backend]())
    if backend == DUCKDB:
        system = getattr(sys.modules.get("src.db"), "_system_db_conn", None)
        if system is not None:
            try:
                repo._memo_backing = system
            except AttributeError:
                pass
    return repo


# ---------------------------------------------------------------------------
# public factory functions — thin delegates over the registry. Names + return
# contract are unchanged; callsites are unaffected.
# ---------------------------------------------------------------------------


# core user / RBAC
def users_repo() -> Any:
    return _build("users")


def user_groups_repo() -> Any:
    return _build("user_groups")


def user_group_members_repo() -> Any:
    return _build("user_group_members")


def resource_grants_repo() -> Any:
    return _build("resource_grants")


def audit_repo() -> Any:
    return _build("audit")


# ops triad
def table_registry_repo() -> Any:
    from src.table_registry_read_scope import within_read_scope

    return within_read_scope(_build("table_registry"))


def sync_state_repo() -> Any:
    return _build("sync_state")


# config / templates / tokens
def metric_repo() -> Any:
    return _build("metric")


def metric_owners_repo() -> Any:
    return _build("metric_owners")


def metric_approvals_repo() -> Any:
    return _build("metric_approvals")


def metric_execution_policies_repo() -> Any:
    return _build("metric_execution_policies")


def certified_queries_repo() -> Any:
    return _build("certified_queries")


def certification_requests_repo() -> Any:
    return _build("certification_requests")


def cant_answer_reports_repo() -> Any:
    return _build("cant_answer_reports")


def metric_reference_links_repo() -> Any:
    return _build("metric_reference_links")


def glossary_repo() -> Any:
    return _build("glossary")


def semantic_model_repo() -> Any:
    return _build("semantic_model")


def semantic_source_repo() -> Any:
    return _build("semantic_source")


def claude_md_template_repo() -> Any:
    return _build("claude_md_template")


def welcome_template_repo() -> Any:
    return _build("welcome_template")


def news_template_repo() -> Any:
    return _build("news_template")


def access_token_repo() -> Any:
    return _build("access_token")


def profile_repo() -> Any:
    return _build("profile")


# lookup / cache / settings
def view_ownership_repo() -> Any:
    return _build("view_ownership")


def column_metadata_repo() -> Any:
    return _build("column_metadata")


def bq_metadata_cache_repo() -> Any:
    return _build("bq_metadata_cache")


def sync_settings_repo() -> Any:
    return _build("sync_settings")


def notifications_telegram_repo() -> Any:
    return _build("notifications_telegram")


def notifications_pending_code_repo() -> Any:
    return _build("notifications_pending_code")


def notifications_script_repo() -> Any:
    return _build("notifications_script")


# telemetry
def session_processor_state_repo() -> Any:
    return _build("session_processor_state")


def observability_views_repo() -> Any:
    return _build("observability_views")


def usage_repo() -> Any:
    return _build("usage")


def usage_turns_repo() -> Any:
    """Per-assistant-turn token usage incl. prompt cache (finer grain than
    ``usage_repo``'s session summaries). PG-only — raises
    ``RequiresPostgresBackend`` on a DuckDB-backed instance, which
    ``app/main.py`` turns into a typed ``501``; callers on a write path that
    must not fail over telemetry guard with ``use_pg()`` or catch it."""
    return _build("usage_turns")


def usage_days_repo() -> Any:
    return _build("usage_days")


def reports_repo() -> Any:
    return _build("reports")


# store / marketplace
def marketplace_registry_repo() -> Any:
    return _build("marketplace_registry")


def marketplace_contributions_repo() -> Any:
    return _build("marketplace_contributions")


def marketplace_plugins_repo() -> Any:
    return _build("marketplace_plugins")


def store_entities_repo() -> Any:
    return _build("store_entities")


def store_entity_votes_repo() -> Any:
    return _build("store_entity_votes")


def user_store_installs_repo() -> Any:
    return _build("user_store_installs")


def user_curated_subscriptions_repo() -> Any:
    return _build("user_curated_subscriptions")


def store_submissions_repo() -> Any:
    return _build("store_submissions")


def store_lint_repo() -> Any:
    return _build("store_lint")


# data packages / memory / recipes / subscriptions
def data_packages_repo() -> Any:
    return _build("data_packages")


def memory_domains_repo() -> Any:
    return _build("memory_domains")


def memory_domain_suggestions_repo() -> Any:
    return _build("memory_domain_suggestions")


def authoring_suggestions_repo() -> Any:
    return _build("authoring_suggestions")


def recipes_repo() -> Any:
    return _build("recipes")


def user_stack_subscriptions_repo() -> Any:
    return _build("user_stack_subscriptions")


def user_journey_repo() -> Any:
    return _build("user_journey")


# MCP / Cowork
def mcp_sources_repo() -> Any:
    return _build("mcp_sources")


def per_user_secrets_repo() -> Any:
    return _build("per_user_secrets")


def shared_secrets_repo() -> Any:
    return _build("shared_secrets")


def source_connections_repo() -> Any:
    return _build("source_connections")


def connection_secrets_repo() -> Any:
    return _build("connection_secrets")


def system_secrets_repo() -> Any:
    return _build("system_secrets")


def tool_registry_repo() -> Any:
    return _build("tool_registry")


def setup_tokens_repo() -> Any:
    return _build("setup_tokens")


# Outbound MCP OAuth data layer (v109)
def mcp_source_oauth_clients_repo() -> Any:
    return _build("mcp_source_oauth_clients")


def mcp_user_oauth_tokens_repo() -> Any:
    return _build("mcp_user_oauth_tokens")


def mcp_oauth_flows_repo() -> Any:
    return _build("mcp_oauth_flows")


# cloud chat
def chat_session_repo() -> Any:
    return _build("chat_session")


def chat_message_repo() -> Any:
    return _build("chat_message")


def user_workdirs_repo() -> Any:
    return _build("user_workdirs")


def oauth_clients_repo() -> Any:
    return _build("oauth_clients")


# collections
def file_corpora_repo() -> Any:
    return _build("file_corpora")


def corpus_files_repo() -> Any:
    return _build("corpus_files")


def agent_instruction_revisions_repo() -> Any:
    return _build("agent_instruction_revisions")


def agents_repo() -> Any:
    """Agent registry (v103) — server-side agent definitions; also backs
    agent profiles + agent-as-API (v100), which share the same table/repo."""
    return _build("agents")


def corpus_chunks_repo() -> Any:
    return _build("corpus_chunks")


def corpus_mentions_repo() -> Any:
    return _build("corpus_mentions")


def document_reader_access_repo() -> Any:
    return _build("document_reader_access")


def corpus_file_sources_repo() -> Any:
    """Crawler-anchor mapping (fact-graph-over-Collections §6). PG-only —
    raises ``RequiresPostgresBackend`` on a DuckDB-backed instance."""
    return _build("corpus_file_sources")


def corpus_file_events_repo() -> Any:
    """Append-only observed-change log behind the SharePoint changes feed
    (``GET /api/admin/sharepoint/connections/{id}/changes``, 2026-08-30).
    PG-only — raises ``RequiresPostgresBackend`` on a DuckDB-backed
    instance; callers that write to it (``app/api/collections.py``) do so
    best-effort so that raise never breaks the upload/delete it describes."""
    return _build("corpus_file_events")


def graph_repo() -> Any:
    """Node graph over Collections (facts/node_aliases/edges/claims/
    corrections — design doc §2 consequences). PG-only — raises
    ``RequiresPostgresBackend`` on a DuckDB-backed instance."""
    return _build("graph")


def ontology_drafts_repo() -> Any:
    """Ontology builder draft state (design doc §13.2, "Ontology builder").
    PG-only — raises ``RequiresPostgresBackend`` on a DuckDB-backed
    instance."""
    return _build("ontology_drafts")


def graph_ingest_runs_repo() -> Any:
    """Persisted run reports for ``POST /api/graph/ingest`` (design doc
    §7.2/§13.2 source card). PG-only — raises ``RequiresPostgresBackend``
    on a DuckDB-backed instance."""
    return _build("graph_ingest_runs")


def source_anchors_repo() -> Any:
    """Hidden evidence rows a graph Claim cites when its source is a Source
    Record rather than a Document. PG-only — raises
    ``RequiresPostgresBackend`` on a DuckDB-backed instance."""
    return _build("source_anchors")


def facts_prompt_repo() -> Any:
    """The admin override for the fact-extraction prompt (stored in the
    shared ``instance_templates`` table, key ``facts_extraction``). PG-only
    — raises ``RequiresPostgresBackend`` on a DuckDB-backed instance, which
    ``connectors.sharepoint.facts_prompt`` reads as "no override here" and
    answers with the built-in default."""
    return _build("facts_prompt")


def agent_prompt_bindings_repo() -> Any:
    """Git bindings for agent system prompts (shared ``instance_templates``
    table, keys ``agent:<id>``). PG-only — raises
    ``RequiresPostgresBackend`` on a DuckDB-backed instance, which
    ``src.initial_workspace.resolve_agent_prompt`` reads as "no bindings
    here" and answers with the agent's stored prompt."""
    return _build("agent_prompt_bindings")


def extraction_runs_repo() -> Any:
    """Per-run state for the built-in extraction pipeline (2026-08-31
    extraction-observability-ui design §7.1) — what is running now, and the
    last N runs' outcomes. PG-only — raises ``RequiresPostgresBackend`` on a
    DuckDB-backed instance."""
    return _build("extraction_runs")


def extraction_coverage_repo() -> Any:
    return _build("extraction_coverage")


def extraction_conditions_repo() -> Any:
    """Fleet-level provider-refusal conditions (workspace/usage-limit
    exhaustion, a saturated region×model quota bucket, billing disabled)
    that suppress further facts-extraction enqueues until they clear
    (TCRD-296 synthesis F.25). PG-only — raises ``RequiresPostgresBackend``
    on a DuckDB-backed instance; every caller in
    ``connectors.sharepoint.facts_extraction`` treats that as "no
    condition tracked here", never a hard failure."""
    return _build("extraction_conditions")


def access_policy_revisions_repo() -> Any:
    """Saved states of a table's access policy (#1979) — what the history
    panel lists and what "restore this version" prefills the editor from.
    PG-only — raises ``RequiresPostgresBackend`` on a DuckDB-backed
    instance, which every caller treats as "no revision history here" (the
    modal falls back to the audit-derived, read-only history)."""
    return _build("access_policy_revisions")


def sso_config_repo() -> Any:
    """Singleton runtime config for the external SSO login (design
    2026-08-28). PG-only — raises ``RequiresPostgresBackend`` on a
    DuckDB-backed instance."""
    return _build("sso_config")


def user_external_identities_repo() -> Any:
    """Per-user external identity bindings captured by the ``sso`` provider
    (design 2026-08-28). PG-only — raises ``RequiresPostgresBackend`` on a
    DuckDB-backed instance."""
    return _build("user_external_identities")


def account_merges_repo() -> Any:
    return _build("account_merges")


def account_email_changes_repo() -> Any:
    return _build("account_email_changes")


def connection_access_requests_repo() -> Any:
    return _build("connection_access_requests")


def package_access_requests_repo() -> Any:
    return _build("package_access_requests")


def embedding_serving_repo() -> Any:
    return _build("embedding_serving")


def share_requests_repo() -> Any:
    """Agent-sharing approval queue (Track C6). PG-only — raises
    ``RequiresPostgresBackend`` on a DuckDB-backed instance."""
    return _build("share_requests")


# Maintained digests (K4, #799)
def knowledge_digests_repo() -> Any:
    return _build("knowledge_digests")


# chat sandbox secret broker tickets
def ticket_repo() -> Any:
    return _build("ticket")


# job queue (wave-2B worker runtime foundation)
def jobs_repo() -> Any:
    return _build("jobs")


# data apps (hosted user web apps registry)
def data_apps_repo() -> Any:
    return _build("data_apps")


def llm_usage_repo() -> Any:
    return _build("llm_usage")


def idempotency_repo() -> Any:
    return _build("idempotency")


# Agent webhooks + artifacts (v101, agent-api V1b)
def agent_webhooks_repo() -> Any:
    return _build("agent_webhooks")


def agent_artifacts_repo() -> Any:
    return _build("agent_artifacts")


# Agent memories (v102, agent-api V1c)


# Agent schedules (v119, agent schedules)
def agent_schedules_repo() -> Any:
    return _build("agent_schedules")


def agent_schedule_proposals_repo() -> Any:
    return _build("agent_schedule_proposals")


def knowledge_repositories_repo() -> Any:
    return _build("knowledge_repositories")


def knowledge_repository_index_repo() -> Any:
    return _build("knowledge_repository_index")


def search_index_repo() -> Any:
    return _build("search_index")


def knowledge_repository_leases_repo() -> Any:
    return _build("knowledge_repository_leases")


def knowledge_repository_share_stops_repo() -> Any:
    return _build("knowledge_repository_share_stops")


# Agent runs (0121_agent_runs) — POSTGRES-ONLY. Raises
# RequiresPostgresBackend on a DuckDB-backed instance; read paths let it
# propagate to the 501 handler, write paths swallow it.
def agent_runs_repo() -> Any:
    return _build("agent_runs")


def agent_job_protocol_repo() -> Any:
    return _build("agent_job_protocol")


def copilot_background_runs_repo() -> Any:
    return _build("copilot_background_runs")


# Inbound agent triggers (0150_agent_triggers) — POSTGRES-ONLY. Raises
# RequiresPostgresBackend on a DuckDB-backed instance.
def agent_triggers_repo() -> Any:
    return _build("agent_triggers")


# Cross-domain semantic coverage (F4.1) — POSTGRES-ONLY. Raises
# RequiresPostgresBackend on a DuckDB-backed instance; let it propagate.
def resource_source_tags_repo() -> Any:
    return _build("resource_source_tags")


# Semantic-layer feedback queue (F4.5) — POSTGRES-ONLY. Raises
# RequiresPostgresBackend on a DuckDB-backed instance; let it propagate.
def semantic_feedback_repo() -> Any:
    return _build("semantic_feedback")


# Muted semantic-layer health checks (F4.3) — POSTGRES-ONLY. Raises
# RequiresPostgresBackend on a DuckDB-backed instance; let it propagate.
def semantic_health_mutes_repo() -> Any:
    return _build("semantic_health_mutes")


# Per-chat upload visibility (TEAG-212) — POSTGRES-ONLY. Raises
# RequiresPostgresBackend on a DuckDB-backed instance; callers that must not
# 500 on that backend (the upload endpoint's delivery-scoping reads) catch it
# and degrade rather than letting it propagate.
def chat_uploads_repo() -> Any:
    return _build("chat_uploads")


def chat_turns_repo() -> Any:
    return _build("chat_turns")


def chat_upload_conversions_repo() -> Any:
    return _build("chat_upload_conversions")


def chat_turn_outputs_repo() -> Any:
    return _build("chat_turn_outputs")


# Corporate-memory detection run logs (issue #1971 Part 3) — POSTGRES-ONLY.
# Raises RequiresPostgresBackend on a DuckDB-backed instance; callers write
# through src.memory_detection_logging.record_detection_run, which catches
# that (and any other error) and degrades to one warning log line rather
# than letting a missing observability table fail detection itself.
def memory_detection_runs_repo() -> Any:
    return _build("memory_detection_runs")


def memory_signals_repo() -> Any:
    return _build("memory_signals")


def memory_signal_placements_repo() -> Any:
    return _build("memory_signal_placements")


def semantic_annotations_repo() -> Any:
    return _build("semantic_annotations")


def semantic_dataset_links_repo() -> Any:
    return _build("semantic_dataset_links")


def memory_items_repo() -> Any:
    return _build("memory_items")


def memory_notes_repo() -> Any:
    return _build("memory_notes")


def memory_item_links_repo() -> Any:
    return _build("memory_item_links")


def brain_pages_repo() -> Any:
    return _build("brain_pages")


def user_memory_settings_repo() -> Any:
    return _build("user_memory_settings")


def memory_item_usage_repo() -> Any:
    return _build("memory_item_usage")


def memory_checks_repo() -> Any:
    return _build("memory_checks")


def brain_score_repo() -> Any:
    return _build("brain_score")


def memory_open_questions_repo() -> Any:
    return _build("memory_open_questions")


def memory_question_asks_repo() -> Any:
    return _build("memory_question_asks")


def decision_offers_repo() -> Any:
    return _build("decision_offers")


def company_decisions_repo() -> Any:
    return _build("company_decisions")


def company_decision_usage_repo() -> Any:
    return _build("company_decision_usage")


def decision_requests_repo() -> Any:
    return _build("decision_requests")


def rolling_notification_counts_repo() -> Any:
    return _build("rolling_notification_counts")


def sp_content_dependencies_repo() -> Any:
    return _build("sp_content_dependencies")


def sp_origin_repo() -> Any:
    return _build("sp_origin")


def sharepoint_acl_repo() -> Any:
    return _build("sharepoint_acl")


def sharepoint_drive_sync_repo() -> Any:
    return _build("sharepoint_drive_sync")


def sharepoint_memberships_repo() -> Any:
    return _build("sharepoint_memberships")


def sharepoint_directory_sync_repo() -> Any:
    return _build("sharepoint_directory_sync")


def graph_alias_provenance_repo() -> Any:
    return _build("graph_alias_provenance")


def graph_merge_repo() -> Any:
    return _build("graph_merge")


def improvement_proposals_repo() -> Any:
    return _build("improvement_proposals")


# SharePoint crawl/facts per-connection state — POSTGRES-ONLY. Callers go
# through connectors.sharepoint.state_store, which checks use_pg() itself
# before ever calling this factory, so RequiresPostgresBackend never reaches
# a crawl in flight on a DuckDB-backed instance.
def sharepoint_state_repo() -> Any:
    return _build("sharepoint_state")


# SharePoint crawl per-FILE state (ctag/failed_items/empty_items, split out
# of sharepoint_state's own payload — TOAST/dead-tuple amplification fix,
# 2026-09-05) — POSTGRES-ONLY, same posture as sharepoint_state_repo above:
# connectors.sharepoint.state_store checks use_pg() itself before ever
# calling this factory.
def sharepoint_crawl_items_repo() -> Any:
    return _build("sharepoint_crawl_items")


def sharepoint_facts_docs_repo() -> Any:
    return _build("sharepoint_facts_docs")


def sharepoint_label_observations_repo() -> Any:
    return _build("sharepoint_label_observations")


# Node-extraction LLM response cache (cost-levers spec 2026-09-02, lever B)
# — POSTGRES-ONLY. Raises RequiresPostgresBackend on a DuckDB-backed
# instance; the sole caller, connectors.sharepoint.facts_extraction
# ._resolve_llm_cache, catches that and runs the pass with caching off
# (one log line) rather than letting a missing cache table fail extraction.
def facts_llm_cache_repo() -> Any:
    return _build("facts_llm_cache")


# SharePoint collection consolidation (fold several per-scope collections
# into one) — POSTGRES-ONLY. Raises RequiresPostgresBackend on a
# DuckDB-backed instance; the route (app/api/admin_sharepoint.py's
# consolidate_collections) lets it propagate to the app-wide 501 handler.
def sharepoint_collection_consolidation_repo() -> Any:
    return _build("sharepoint_collection_consolidation")


def sharepoint_connection_merge_repo() -> Any:
    return _build("sharepoint_connection_merge")


# Issue reporting, step 1 — POSTGRES-ONLY. Raises RequiresPostgresBackend on
# a DuckDB-backed instance; let it propagate.
def issue_reports_repo() -> Any:
    """Issue reports + comments (PG-only, step 1 of issue reporting)."""
    return _build("issue_reports")


def issue_triage_repo() -> Any:
    return _build("issue_triage")


def issue_connectors_repo() -> Any:
    return _build("issue_connectors")


# LLM observability ledger (design 2026-09-08) — POSTGRES-ONLY. Raises
# RequiresPostgresBackend on a DuckDB-backed instance; the ledger sink
# (src.observability.llm_ledger.record_call) and UsageAccumulator.flush()
# both catch that and drop the rows at DEBUG rather than failing the call
# being observed.
def llm_calls_repo() -> Any:
    return _build("llm_calls")


# Chat turn thumbs feedback (design 2026-09-08) — POSTGRES-ONLY, same
# posture as llm_calls_repo above.
def chat_message_feedback_repo() -> Any:
    return _build("chat_message_feedback")


def chat_message_reactions_repo() -> Any:
    return _build("chat_message_reactions")


def past_conversations_repo() -> Any:
    return _build("past_conversations")


def agent_conversation_repo() -> Any:
    return _build("agent_conversation")


def chat_channel_repo() -> Any:
    return _build("chat_channel")


# Client-side web-chat journey timings (#2951 phase 1) — POSTGRES-ONLY, same
# posture as llm_calls_repo above.
def web_journeys_repo() -> Any:
    return _build("web_journeys")


def chat_cap_refusals_repo() -> Any:
    return _build("chat_cap_refusals")


# Admin-triggered process restarts (spec 2026-09-29) — POSTGRES-ONLY.
def process_restart_requests_repo() -> Any:
    return _build("process_restart_requests")


def telemetry_health_repo() -> Any:
    return _build("telemetry_health")


def worker_load_repo() -> Any:
    return _build("worker_load")


# Export-sink watermarks (design 2026-09-08 §3.12, Task 11) — POSTGRES-ONLY,
# same posture as llm_calls_repo above. The ``conversation-export`` worker
# job never reaches this factory on a DuckDB-backed instance: it resolves
# ``llm_calls_repo()`` first and swallows the resulting
# RequiresPostgresBackend before ever asking for a watermark.
def export_watermarks_repo() -> Any:
    return _build("export_watermarks")


# Per-user Google Workspace group sync clock — POSTGRES-ONLY. Raises
# RequiresPostgresBackend on a DuckDB-backed instance; the only caller
# (app/auth/group_resync.py) treats that as "feature off".
def google_group_sync_state_repo() -> Any:
    return _build("google_group_sync_state")


def directory_repo() -> Any:
    return _build("directory")


def directory_imports_repo() -> Any:
    return _build("directory_imports")


def directory_hr_repo() -> Any:
    return _build("directory_hr")


def directory_scim_repo() -> Any:
    return _build("directory_scim")


def source_user_credentials_repo() -> Any:
    return _build("source_user_credentials")


def source_oauth_flows_repo() -> Any:
    return _build("source_oauth_flows")


def group_sync_state_repo() -> Any:
    return _build("group_sync_state")


def owned_groups_repo() -> Any:
    return _build("owned_groups")


def user_lookup_repo() -> Any:
    return _build("user_lookup")


def source_enforcement_snapshot_repo() -> Any:
    return _build("source_enforcement_snapshot")


def materialized_result_bases_repo() -> Any:
    return _build("materialized_result_bases")


# App-owned tables for hosted data apps (write-back declarations) —
# POSTGRES-ONLY. Raises RequiresPostgresBackend on a DuckDB-backed instance;
# the app tables REST/CLI/MCP surface (a later task) lets that propagate to
# the app-wide 501 handler.
def data_app_tables_repo() -> Any:
    return _build("data_app_tables")


def data_app_files_repo() -> Any:
    return _build("data_app_files")


def data_app_deployments_repo() -> Any:
    return _build("data_app_deployments")


def data_app_screenshots_repo() -> Any:
    return _build("data_app_screenshots")


def data_app_jobs_repo() -> Any:
    return _build("data_app_jobs")


def data_app_usage_repo() -> Any:
    return _build("data_app_usage")


def data_app_collaborators_repo() -> Any:
    return _build("data_app_collaborators")


def data_app_agent_access_repo() -> Any:
    return _build("data_app_agent_access")


# Artifacts (port of the KBC Artifact Hub, issue #2502) — POSTGRES-ONLY.
# Raises RequiresPostgresBackend on a DuckDB-backed instance; the
# artifacts REST/reader/CLI/MCP surface lets that propagate to the
# app-wide typed 501 handler.
def artifacts_repo() -> Any:
    """Artifacts metadata (PG-only)."""
    return _build("artifacts")


def product_events_repo() -> Any:
    return _build("product_events")


def ops_export_repo() -> Any:
    return _build("ops_export")


def instance_mirror_repo() -> Any:
    return _build("instance_mirror")


def artifact_access_requests_repo() -> Any:
    """Artifact access requests (PG-only)."""
    return _build("artifact_access_requests")


def artifact_ownership_transfers_repo() -> Any:
    return _build("artifact_ownership_transfers")


def data_app_ownership_offers_repo() -> Any:
    return _build("data_app_ownership_offers")


def notifications_inbox_repo() -> Any:
    """Per-user notification inbox (PG-only)."""
    return _build("notifications_inbox")


def admin_queue_notification_state_repo() -> Any:
    """Last announced count per admin queue (PG-only)."""
    return _build("admin_queue_notification_state")


def support_pull_state_repo() -> Any:
    """The support mirror's pull cursor and pending results (PG-only)."""
    return _build("support_pull_state")


def admin_queue_items_repo() -> Any:
    """Read-only view of the items waiting in each admin decision queue (PG-only)."""
    return _build("admin_queue_items")


def artifact_comments_repo() -> Any:
    """Artifact comment threads + replies (PG-only)."""
    return _build("artifact_comments")


def design_systems_repo() -> Any:
    """Design systems + versions (PG-only)."""
    return _build("design_systems")


def content_system_example_imports_repo() -> Any:
    """Which artifact each imported content-system worked example became (PG-only)."""
    return _build("content_system_example_imports")


# Artifacts wave 2 (live data, readership, change webhooks) — POSTGRES-ONLY.
# Raises RequiresPostgresBackend on a DuckDB-backed instance; the artifacts
# data/reads/webhooks surface lets that propagate to the app-wide typed 501
# handler.
def artifact_certified_locks_repo() -> Any:
    return _build("artifact_certified_locks")


def artifact_data_repo() -> Any:
    """Stored live-data snapshots, one per (artifact, query) (PG-only)."""
    return _build("artifact_data")


def artifact_reads_repo() -> Any:
    """Opt-in artifact readership rows (PG-only)."""
    return _build("artifact_reads")


def artifact_visits_repo() -> Any:
    """Measured public-link document loads (PG-only)."""
    return _build("artifact_visits")


def knowledge_imports_repo() -> Any:
    return _build("knowledge_imports")


def artifact_webhooks_repo() -> Any:
    """Per-artifact change webhooks (PG-only)."""
    return _build("artifact_webhooks")


def artifact_user_tags_repo() -> Any:
    """Private per-user artifact tags (PG-only)."""
    return _build("artifact_user_tags")


def data_app_alerts_repo() -> Any:
    return _build("data_app_alerts")


def data_app_user_tags_repo() -> Any:
    return _build("data_app_user_tags")


def data_app_scaling_decisions_repo() -> Any:
    return _build("data_app_scaling_decisions")


def artifact_watches_repo() -> Any:
    """Readers' subscriptions to an artifact's changes (PG-only)."""
    return _build("artifact_watches")


def artifact_events_repo() -> Any:
    """Durable artifact change events, read by followers (PG-only)."""
    return _build("artifact_events")


def artifact_follows_repo() -> Any:
    """A person's follow list of artifacts (PG-only)."""
    return _build("artifact_follows")


def artifact_recent_opens_repo() -> Any:
    """Each person's own history of artifacts they opened (PG-only)."""
    return _build("artifact_recent_opens")


def artifact_prepared_numbers_repo() -> Any:
    return _build("artifact_prepared_numbers")


def artifact_sheet_drafts_repo() -> Any:
    return _build("artifact_sheet_drafts")


def artifact_reader_drafts_repo() -> Any:
    return _build("artifact_reader_drafts")


def artifact_response_receipts_repo() -> Any:
    return _build("artifact_response_receipts")


def artifact_thumbs_repo() -> Any:
    return _build("artifact_thumbs")


def artifact_working_copies_repo() -> Any:
    return _build("artifact_working_copies")


def artifact_editor_assist_spend_repo() -> Any:
    """Per-day spend reservations of the editor assistant's model calls (PG-only)."""
    return _build("artifact_editor_assist_spend")


def personal_agent_settings_repo() -> Any:
    """A person's personal-agent preferences (PG-only)."""
    return _build("personal_agent_settings")


def personal_agents_repo() -> Any:
    """A person's personal-agent binding and wake checkpoint (PG-only)."""
    return _build("personal_agents")


def personal_agent_batches_repo() -> Any:
    """Durable event batches a personal agent wakes on (PG-only)."""
    return _build("personal_agent_batches")


def personal_agent_rules_repo() -> Any:
    """Standing rules a person gave their personal agent (PG-only)."""
    return _build("personal_agent_rules")


def standing_instructions_repo() -> Any:
    return _build("standing_instructions")


def agent_notify_outbox_repo() -> Any:
    return _build("agent_notify_outbox")


def personal_agent_digests_repo() -> Any:
    return _build("personal_agent_digests")


def personal_agent_notices_repo() -> Any:
    return _build("personal_agent_notices")


def personal_agent_spend_repo() -> Any:
    """Durable spend reservations of a personal agent's model calls (PG-only)."""
    return _build("personal_agent_spend")


def artifact_decisions_repo() -> Any:
    """Decisions recorded against an artifact (PG-only)."""
    return _build("artifact_decisions")


def artifact_access_ends_repo() -> Any:
    return _build("artifact_access_ends")


def artifact_data_approvals_repo() -> Any:
    return _build("artifact_data_approvals")


def artifact_guests_repo() -> Any:
    return _build("artifact_guests")


def workflows_repo() -> Any:
    return _build("workflows")


def workflow_activations_repo() -> Any:
    return _build("workflow_activations")


def workflow_borrowed_copies_repo() -> Any:
    return _build("workflow_borrowed_copies")


def workflow_authority_repo() -> Any:
    return _build("workflow_authority")


def workflow_runs_repo() -> Any:
    return _build("workflow_runs")


def workflow_watch_repo() -> Any:
    return _build("workflow_watch")


def workflow_dispatch_repo() -> Any:
    return _build("workflow_dispatch")


def workflow_approvals_repo() -> Any:
    return _build("workflow_approvals")


def workflow_human_tasks_repo() -> Any:
    return _build("workflow_human_tasks")


def workflow_budget_repo() -> Any:
    return _build("workflow_budget")


def workflow_events_repo() -> Any:
    return _build("workflow_events")


def workflow_engine_repo() -> Any:
    return _build("workflow_engine")


def workflow_event_webhooks_repo() -> Any:
    return _build("workflow_event_webhooks")


def workflow_triggers_repo() -> Any:
    return _build("workflow_triggers")


def workflow_retention_repo() -> Any:
    return _build("workflow_retention")


def workflow_job_grants_repo() -> Any:
    return _build("workflow_job_grants")


def service_problem_posts_repo() -> Any:
    return _build("service_problem_posts")


def workflow_job_links_repo() -> Any:
    return _build("workflow_job_links")


def report_action_runs_repo() -> Any:
    return _build("report_action_runs")


def report_action_dispatches_repo() -> Any:
    return _build("report_action_dispatches")


# Session facets (0122_session_facets) — POSTGRES-ONLY. Raises
# RequiresPostgresBackend on a DuckDB-backed instance; let it propagate.
def session_facets_repo() -> Any:
    return _build("session_facets")


def client_sessions_repo() -> Any:
    return _build("client_sessions")


def otlp_inbox_repo() -> Any:
    return _build("otlp_inbox")


# Human annotations on a session (0138_session_annotations) — POSTGRES-ONLY.
# Raises RequiresPostgresBackend on a DuckDB-backed instance; let it propagate.
def session_annotations_repo() -> Any:
    return _build("session_annotations")


# Named filter sets on the sessions browser (0144_session_saved_views) —
# POSTGRES-ONLY. Raises RequiresPostgresBackend on a DuckDB-backed instance.
def session_saved_views_repo() -> Any:
    return _build("session_saved_views")


def session_analysis_snapshots_repo() -> Any:
    return _build("session_analysis_snapshots")


# Unattended tool approvals per agent (0149_agent_tool_approvals) —
# POSTGRES-ONLY. Raises RequiresPostgresBackend on a DuckDB-backed instance.
def agent_tool_approvals_repo() -> Any:
    return _build("agent_tool_approvals")


def mcp_source_member_access_repo() -> Any:
    return _build("mcp_source_member_access")


def mcp_source_status_repo() -> Any:
    return _build("mcp_source_status")


def mcp_source_instructions_repo() -> Any:
    return _build("mcp_source_instructions")


# Per-agent execution profiles (0151_agent_execution_profiles) — POSTGRES-ONLY.
# Raises RequiresPostgresBackend on a DuckDB-backed instance; enforcement
# points read it through app.agent_execution_policy.load_effective_profile,
# which turns that into "no profile".
def agent_execution_profiles_repo() -> Any:
    return _build("agent_execution_profiles")


def computers_repo() -> Any:
    return _build("computers")


def render_jobs_repo() -> Any:
    return _build("render_jobs")


def artifact_previews_repo() -> Any:
    return _build("artifact_previews")


def artifacts_overview_repo() -> Any:
    return _build("artifacts_overview")


def computer_logins_repo() -> Any:
    return _build("computer_logins")


def computer_recordings_repo() -> Any:
    return _build("computer_recordings")


# Credentials an agent holds in its own right (0148_agent_credentials) —
# POSTGRES-ONLY. Raises RequiresPostgresBackend on a DuckDB-backed instance.
def agent_connection_sign_ins_repo() -> Any:
    return _build("agent_connection_sign_ins")


def agent_action_policy_repo() -> Any:
    return _build("agent_action_policy")


def chat_channel_contributions_repo() -> Any:
    return _build("chat_channel_contributions")


def collaborative_sessions_repo() -> Any:
    return _build("collaborative_sessions")


def agent_credentials_repo() -> Any:
    return _build("agent_credentials")


def sharing_rules_repo() -> Any:
    return _build("sharing_rules")


def wallet_repo() -> Any:
    return _build("wallet")


def wallet_finance_repo() -> WalletFinancePgRepository:
    repo: WalletFinancePgRepository = _build("wallet_finance")
    return repo


def wallet_access_repo() -> Any:
    return _build("wallet_access")


def ui_preview_feedback_repo() -> Any:
    return _build("ui_preview_feedback")


# Session-analysis clustering (0146_session_topics) — POSTGRES-ONLY, same as
# session_facets above. Raises RequiresPostgresBackend on a DuckDB-backed
# instance; let it propagate.
def session_facet_embeddings_repo() -> Any:
    return _build("session_facet_embeddings")


def session_topics_repo() -> Any:
    return _build("session_topics")


def session_taxonomy_repo() -> Any:
    return _build("session_taxonomy")


def session_failure_issues_repo() -> Any:
    return _build("session_failure_issues")


def session_classification_repo() -> Any:
    return _build("session_classification")


def session_topic_findings_repo() -> Any:
    return _build("session_topic_findings")


def voice_calls_repo() -> Any:
    return _build("voice_calls")


def voice_outbound_calls_repo() -> Any:
    return _build("voice_outbound_calls")


def user_phone_numbers_repo() -> Any:
    return _build("user_phone_numbers")


def push_devices_repo() -> Any:
    return _build("push_devices")


def push_deliveries_repo() -> Any:
    return _build("push_deliveries")


def chat_card_facts_repo() -> Any:
    return _build("chat_card_facts")


def fast_path_decisions_repo() -> Any:
    return _build("fast_path_decisions")


def brain_test_data_repo() -> Any:
    return _build("brain_test_data")


def brain_test_held_repo() -> Any:
    return _build("brain_test_held")


def agent_pauses_repo() -> Any:
    return _build("agent_pauses")


def agent_run_shadows_repo() -> Any:
    return _build("agent_run_shadows")


def agent_avatars_repo() -> Any:
    return _build("agent_avatars")


def agent_tasks_repo() -> Any:
    return _build("agent_tasks")


def agent_settings_versions_repo() -> Any:
    return _build("agent_settings_versions")


def agent_settings_changes_repo() -> Any:
    return _build("agent_settings_changes")


def agent_questions_repo() -> Any:
    return _build("agent_questions")


def agent_voice_settings_repo() -> Any:
    return _build("agent_voice_settings")


def home_layouts_repo() -> Any:
    return _build("home_layouts")


def data_package_quality_reports_repo() -> Any:
    return _build("data_package_quality_reports")


def home_pins_repo() -> Any:
    return _build("home_pins")


def nav_pins_repo() -> Any:
    return _build("nav_pins")


def app_menu_sections_repo() -> Any:
    return _build("app_menu_sections")


def agent_flags_repo() -> Any:
    return _build("agent_flags")


def monitoring_repo() -> Any:
    return _build("monitoring")


def user_preferences_repo() -> Any:
    return _build("user_preferences")


def daily_budget_topups_repo() -> Any:
    return _build("daily_budget_topups")


def google_chat_bindings_repo() -> Any:
    return _build("google_chat_bindings")


def agent_voice_extensions_repo() -> Any:
    return _build("agent_voice_extensions")


def user_phone_pins_repo() -> Any:
    return _build("user_phone_pins")


def voice_dtmf_failures_repo() -> Any:
    return _build("voice_dtmf_failures")


def teams_identities_repo() -> Any:
    return _build("teams_identities")


def teams_threads_repo() -> Any:
    return _build("teams_threads")


def artifact_pages_repo() -> Any:
    return _build("artifact_pages")


def artifact_revision_links_repo() -> Any:
    return _build("artifact_revision_links")


def artifact_assets_repo() -> Any:
    return _build("artifact_assets")


def artifact_revision_outlines_repo() -> Any:
    return _build("artifact_revision_outlines")


def artifact_media_conversions_repo() -> Any:
    return _build("artifact_media_conversions")


def artifact_text_edits_repo() -> Any:
    return _build("artifact_text_edits")


def artifact_html_working_copies_repo() -> Any:
    return _build("artifact_html_working_copies")


def artifact_parts_repo() -> Any:
    return _build("artifact_parts")


def artifact_search_sections_repo() -> Any:
    return _build("artifact_search_sections")


def artifact_spaces_repo() -> Any:
    return _build("artifact_spaces")


def artifact_agent_content_grants_repo() -> Any:
    return _build("artifact_agent_content_grants")


def job_descriptions_repo() -> Any:
    return _build("job_descriptions")


def help_records_repo() -> Any:
    return _build("help_records")


def directory_changes_repo() -> Any:
    return _build("directory_changes")


def unit_groups_repo() -> Any:
    return _build("unit_groups")


def directory_absences_repo() -> Any:
    return _build("directory_absences")


def directory_corrections_repo() -> Any:
    return _build("directory_corrections")


def agent_place_repo() -> Any:
    return _build("agent_place")


def agent_units_repo() -> Any:
    return _build("agent_units")


def agent_responsibilities_repo() -> Any:
    return _build("agent_responsibilities")


def capabilities_repo() -> Any:
    return _build("capabilities")


def capability_evidence_repo() -> Any:
    return _build("capability_evidence")


def access_policy_writers_repo() -> Any:
    return _build("access_policy_writers")


def chat_admin_changes_repo() -> Any:
    return _build("chat_admin_changes")


def chat_outside_content_repo() -> Any:
    return _build("chat_outside_content")
