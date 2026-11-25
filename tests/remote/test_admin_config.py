from __future__ import annotations

from dataclasses import dataclass

import pytest

from tests.remote._admin import (
    ConfigPath,
    dotted,
    feature_flags,
    known_field,
    nested,
    overlay_leaf,
    post_sections,
    preserved,
)
from tests.remote._client import brief, error_code, json_or_none

pytestmark = pytest.mark.remote

REDIRECTS = (301, 302, 303, 307, 308)
REFUSED = (400, 403, 404, 409, 422)
INT_SWITCHES = (
    "access_policy_auto_snapshot_max_bytes",
    "acl_max_stale_hours",
    "acl_sync_interval_hours",
    "acl_sweep_interval_days",
)
LOCKED_SWITCHES = {
    "data_apps": ("data_apps", "enabled"),
    "data_apps_allow_same_origin": ("data_apps", "allow_same_origin"),
    "agent_inbound_triggers": ("agents", "inbound_triggers", "enabled"),
    "agent_profiles": ("agent_profiles", "enabled"),
    "kai_broker_mcp_enabled": ("kai", "broker_mcp_enabled"),
}
RETIRED_KEY: ConfigPath = ("data_source", "keboola", "skip_unchanged")
UNSET_PROBE_KEY: ConfigPath = ("features", "news_enabled")
ARTIFACTS_CHAT: ConfigPath = ("artifacts", "chat", "enabled")
CUSTOM_SCRIPTS: ConfigPath = ("instance", "custom_scripts")
SHAREPOINT_FLEET_RUNS = "/api/admin/sharepoint/extraction/runs"
AUTONOMOUS_AGENT_SWITCHES = ("autonomous_agent", "agent_conversations", "agent_topics", "agent_job_durable_runs")
EXCLUDED_FROM_SWEEP = {
    "unit_groups": (
        "its routes are admin-only and sit behind the people and directory switches too, which the sweep's personas "
        "do not hold; covered by tests/db_pg/test_unit_groups_pg.py"
    ),
    "data_app_autoscaling": "gates a background agent that has no page or route to probe yet",
    "chat_admin_reads": "only changes what a chat sandbox's own credential may read; the personas hold person tokens, so there is nothing to probe; covered by tests/test_native_foundation_mcp.py",
    "chat_admin_writes": "only changes what a chat sandbox's own credential may write; the personas hold person tokens, so there is nothing to probe; covered by tests/test_admin_server_config.py",
    "chat_admin_policy_data_apps": "only changes what a chat sandbox's own credential may write; the personas hold person tokens, so there is nothing to probe; covered by tests/test_admin_server_config.py",
    "chat_admin_policy_tables": "only changes what a chat sandbox's own credential may write; the personas hold person tokens, so there is nothing to probe; covered by tests/test_admin_server_config.py",
    "chat_admin_policy_jobs_routine": "only changes what a chat sandbox's own credential may write; the personas hold person tokens, so there is nothing to probe; covered by tests/test_admin_server_config.py",
    "chat_admin_policy_knowledge": "only changes what a chat sandbox's own credential may write; the personas hold person tokens, so there is nothing to probe; covered by tests/test_admin_server_config.py",
    "chat_admin_policy_semantic": "only changes what a chat sandbox's own credential may write; the personas hold person tokens, so there is nothing to probe; covered by tests/test_admin_server_config.py",
    "chat_admin_policy_other_peoples_content": "only changes what a chat sandbox's own credential may write; the personas hold person tokens, so there is nothing to probe; covered by tests/test_admin_server_config.py",
    "chat_admin_policy_ownership_transfers": "only changes what a chat sandbox's own credential may write; the personas hold person tokens, so there is nothing to probe; covered by tests/test_admin_server_config.py",
    "chat_admin_policy_authority_graph": "only changes what a chat sandbox's own credential may write; the personas hold person tokens, so there is nothing to probe; covered by tests/test_admin_server_config.py",
    "chat_admin_policy_accounts": "only changes what a chat sandbox's own credential may write; the personas hold person tokens, so there is nothing to probe; covered by tests/test_admin_server_config.py",
    "chat_admin_policy_secrets_and_sign_in": "only changes what a chat sandbox's own credential may write; the personas hold person tokens, so there is nothing to probe; covered by tests/test_admin_server_config.py",
    "chat_admin_policy_instance_config": "only changes what a chat sandbox's own credential may write; the personas hold person tokens, so there is nothing to probe; covered by tests/test_admin_server_config.py",
    "chat_admin_policy_audit_trail": "only changes what a chat sandbox's own credential may write; the personas hold person tokens, so there is nothing to probe; covered by tests/test_admin_server_config.py",
    "chat_admin_policy_deletes_and_purges": "only changes what a chat sandbox's own credential may write; the personas hold person tokens, so there is nothing to probe; covered by tests/test_admin_server_config.py",
    "chat_admin_policy_other_admin": "only changes what a chat sandbox's own credential may write; the personas hold person tokens, so there is nothing to probe; covered by tests/test_admin_server_config.py",
    "session_sensitivity_http_gzip": (
        "gates no page or route, only how the rating job encodes its request to an HTTP provider; covered by "
        "tests/session_sensitivity/test_http_provider.py and tests/session_analysis/test_sensitivity.py"
    ),
    "copilot_conversations": "changes live Copilot admissions and requires all durable-turn, early-admission, agent-job and cancellation prerequisites; covered by isolated engine-selection and live conversation acceptance",
    "confluence_import": "its surfaces are routes on the pages of one existing artifact, and the shared instance seeds none",
    "mcp_refresh_reuse_ends_grant": "gates no page or route, only what the MCP token endpoint does with a reused refresh token; covered by tests/db_pg/test_mcp_oauth_refresh_reuse_pg.py",
    "artifact_space_map": (
        "requires seeded Spaces and both parent gates; enabling it exposes direct member titles to existing "
        "Space audiences while other shared-instance readers run; covered by isolated map acceptance"
    ),
    "artifact_space_reader": "requires seeded Spaces and Pages with the parent knowledge gate; covered by artifact reader acceptance",
    "computers": "starts machines on the host and needs the runner sidecar; covered by computers acceptance",
    "computer_browser": "only reaches conversations that run in a computer, which need the runner sidecar; covered by computers acceptance",
    "computer_logins": "only reaches conversations that run in a computer, which need the runner sidecar; covered by computers acceptance",
    "computer_snapshots": "needs a computer with a machine on the runner sidecar; covered by computers acceptance",
    "computer_teach": "only reaches conversations that run in a computer, which need the runner sidecar; covered by computers acceptance",
    "computer_screens": "only reaches conversations that run in a computer, which need the runner sidecar; covered by computers acceptance",
    "computer_site_link": "only reaches conversations that run in a computer, which need the runner sidecar; covered by computers acceptance",
    "access_policies": "changes table visibility that the RBAC tests assert",
    "library_auto_share_admin_uploads": "the seeder needs admin uploads to stay private",
    "stack_auto_membership": "the RBAC decision table depends on it",
    "keboola_token_header": "an auth surface, not toggled on a shared instance",
    "mcp_edge_identity": "an auth surface, not toggled on a shared instance",
    "microsoft_group_sync": "an auth surface, not toggled on a shared instance",
    "sso_group_sync": "an auth surface, not toggled on a shared instance",
    "google_group_source": "an auth surface, not toggled on a shared instance",
    "okta_groups_upfront": "needs a live Okta tenant; covered by the Okta group source tests",
    "connect_page": "turning it on reroutes the shared instance's first sign-in landing and the Help menu for every persona the sweep drives",
    "sharepoint_scope_load": "its surfaces act on a SharePoint connection, and the shared instance has none",
    "sharepoint_site_registration": "its surfaces act on a SharePoint connection, and the shared instance has none",
    "session_analysis": "turning it on starts a paid LLM backfill over all conversation history",
    "facts_exclude_paths": "its surfaces act on a SharePoint connection, and the shared instance has none",
    "facts_extract_since": "its surfaces act on a SharePoint connection, and the shared instance has none",
    "session_analysis_clustering": "turning it on starts embedding and topic-clustering jobs over the analyzed history",
    "disk_guard": "nothing reads it yet: it only adds settings and sync_state columns",
    "wallet": "grants new spending authority and starts an hourly sync of the external x402 catalog",
    "product_events": "turning it on records every action and sends batches to the external events receiver",
    "ops_export": "turning it on writes the instance's operating aggregates to an external Storage bucket",
    "ops_export_product_events": "turning it off or on changes whether the queued product events, with hashed person ids, go to an external Storage bucket",
    "push_notifications": "turning it on delivers APNs pushes to real devices",
    "chat_durable_turns": "changes how every chat turn runs while the other tests chat",
    "chat_merge_follow_ups": "stops answers mid-turn when a second web message arrives while the other tests chat",
    "agent_job_durable_runs": "changes how every agent run executes while the other tests run agents",
    "personal_artifact_agent": "its per-minute sweep provisions personal agents for people who have none while it is on",
    "chief_of_staff": "a sign-in while it is on makes a personal agent for that person and upgrades their artifact agent",
    "agent_glass_avatars": "a page read while it is on stores avatar looks and queues paid model refinement",
    "standing_instructions": "a personal-agent turn while it is on copies legacy rules into standing instructions",
    "corporate_memory_v2": "a scheduler reconciliation while it is on registers the memory jobs",
    "artifact_comment_emails": "while on, queued reply emails go out and mention emails follow the none preference",
    "agent_conversations": "a scheduled agent run while it is on creates its owner's main conversation",
    "agent_artifact_reach": "widens what every running agent may read and comment on, an authority surface",
    "plugins_destination": "a guardrail approval finishing while it is on installs the entity into its author's stack",
    "voice_calls": "with voice credentials configured, a call while it is on is admitted and billed",
    "semantic_annotations": "a semantic import while it is on stores annotation-enriched metric projections",
    "semantic_ossie_0_3": "a semantic import while it is on stores 0.3.0 documents and lifted dataset metrics",
    "semantic_dataset_links": "a semantic import while it is on writes projections under the tables the stored links point to",
    "semantic_source_vault_token": "a semantic source sync while it is on clones with a vault token ahead of the env var",
    "chat_data_overview": "a chat session prepared while it is on keeps the overview files in its workspace",
    "chat_user_memory": "a chat session prepared while it is on keeps the person's notes in its workspace",
    "company_decisions": "a chat session prepared while it is on keeps the decisions in its rule files",
    "usage_visible_to_everyone": "decides whether agnes_sessions_everyone exists, which the RBAC tests assert",
    "admin_pause_covers_reads": "changes which rows a paused admin reads, which the RBAC tests assert",
    "access_policy_remote_surfaces": "its surfaces need a policied live BigQuery or Databricks table, and the shared instance has none",
    "voice_say_voice_follow_agent": "changes the voice of the opening lines of real phone calls",
    "voice_transcription_language_hint": "changes the Gemini Live setup of every voice call, and an unverified field could break them",
    "inprocess_llm_runtime": "changes the client every server-side LLM call runs through while the other tests make them",
    "connection_agent_tool_grants": "adds no route; it only adds a field to the connection tool listing an admin reads",
    "scout_runtime": "a run of a person's own agent while it is on takes their repository's writer lease",
    "agent_git_github_app": "adds no route; it only changes a git credential that carries a GitHub App, which no probe user holds",
    "llm_model_routing": "adds no route; it only changes which model a server-side LLM call resolves to while the other tests make them",
}


@dataclass(frozen=True)
class StatusProbe:
    persona: str
    path: str
    off: tuple[int, ...]
    on: tuple[int, ...]
    off_code: str | None = None
    method: str = "GET"


@dataclass(frozen=True)
class MarkerProbe:
    persona: str
    path: str
    marker: str
    spa_marker: str | None = None


@dataclass(frozen=True)
class ReasonProbe:
    persona: str
    path: str
    off_reason: str


@dataclass(frozen=True)
class FieldProbe:
    persona: str
    path: str
    field: str
    on_lists: tuple[str, ...]


PACKAGE_TABLE_ACCESS_STATES = ("no_access", "partial", "passthrough")


@dataclass(frozen=True)
class PackageTableAccessProbe:
    persona: str
    path: str = "/api/admin/data-packages"


Probe = StatusProbe | MarkerProbe | ReasonProbe | FieldProbe | PackageTableAccessProbe


@dataclass(frozen=True)
class SweptFlag:
    path: ConfigPath
    probes: tuple[Probe, ...] = ()
    inert_while_off: tuple[str, ...] = ()
    surface_needs_on: tuple[str, ...] = ()
    surface_needs_off: tuple[str, ...] = ()


SWEEP: dict[str, SweptFlag] = {
    "monitored_indicators": SweptFlag(
        ("features", "monitored_indicators"),
        (StatusProbe("analyst_a", "/api/v1/monitoring/sets", (404,), (200, 501)),),
    ),
    "access_policy_native_preview": SweptFlag(("access_policies", "native_preview_enabled")),
    "knowledge": SweptFlag(
        ("features", "knowledge_enabled"),
        (StatusProbe("analyst_a", "/api/knowledge/topics", (404,), (200,), off_code="knowledge_not_enabled"),),
    ),
    "issue_reports": SweptFlag(
        ("features", "issue_reports_enabled"),
        (
            MarkerProbe("analyst_a", "/home", '"issue_reports":true'),
            MarkerProbe("analyst_a", "/home", 'id="rail-report-issue"', spa_marker='"can_report_issue":true'),
        ),
    ),
    "agent_exchanges": SweptFlag(
        ("features", "agent_exchanges_enabled"),
        (StatusProbe("analyst_a", "/api/v1/agent-exchanges", (404,), (200, 501), off_code="agent_exchanges_disabled"),),
        surface_needs_on=("agent_profiles", *AUTONOMOUS_AGENT_SWITCHES, "chat_channels"),
    ),
    "agent_handoffs": SweptFlag(
        ("features", "agent_handoffs_enabled"),
        (StatusProbe("analyst_a", "/api/v1/agent-handoffs", (404,), (200, 501), off_code="agent_handoffs_disabled"),),
        surface_needs_on=("agent_profiles", *AUTONOMOUS_AGENT_SWITCHES),
    ),
    "agent_handoff_chains": SweptFlag(("features", "agent_handoff_chains")),
    "store_review_gates": SweptFlag(("features", "store_review_gates")),
    "unsaved_changes_guard": SweptFlag(("features", "unsaved_changes_guard")),
    "mutation_success_toast": SweptFlag(("features", "mutation_success_toast")),
    "admin_apps_status_marks": SweptFlag(("features", "admin_apps_status_marks")),
    "learned_check_results": SweptFlag(("features", "learned_check_results")),
    "better_search": SweptFlag(("features", "better_search")),
    "bge_m3_default": SweptFlag(("features", "bge_m3_default")),
    "studio": SweptFlag(
        ("studio", "enabled"),
        (
            MarkerProbe("admin", "/home", '"studio":true'),
            StatusProbe("analyst_a", "/api/studio/suggestions/mine", (403,), (200,)),
        ),
    ),
    "news": SweptFlag(
        ("features", "news_enabled"),
        (
            MarkerProbe("analyst_a", "/home", '"news":true'),
            StatusProbe("analyst_a", "/api/news", (404,), (200, 404), off_code="news_disabled"),
        ),
    ),
    "metric_governance": SweptFlag(
        ("features", "metric_governance_enabled"),
        (MarkerProbe("analyst_a", "/home", '"metric_governance":true'),),
    ),
    "knowledge_digests": SweptFlag(
        ("features", "knowledge_digests_enabled"),
        (MarkerProbe("admin", "/home", '"knowledge_digests":true'),),
    ),
    "contribute_skill": SweptFlag(
        ("features", "contribute_skill_enabled"),
        (MarkerProbe("admin", "/home", '"contribute_skill":true'),),
    ),
    "store_moderation": SweptFlag(
        ("features", "store_moderation_enabled"),
        (MarkerProbe("admin", "/home", '"store_moderation":true'),),
    ),
    "rail_library_bands": SweptFlag(
        ("library", "rail_bands"),
        (MarkerProbe("analyst_a", "/home", 'id="nav-data-packages"', spa_marker='"rail_library_bands":true'),),
        surface_needs_off=("named_browse_destinations",),
    ),
    "named_browse_destinations": SweptFlag(
        ("instance", "named_browse_destinations"),
        (
            StatusProbe("analyst_a", "/data-packages", REDIRECTS, (200,)),
            StatusProbe("analyst_a", "/memory", REDIRECTS, (200,)),
            StatusProbe("analyst_a", "/marketplace", REDIRECTS, (200,)),
        ),
    ),
    "activity_leaderboard": SweptFlag(
        ("instance", "activity_leaderboard"),
        (
            StatusProbe("analyst_a", "/me/activity", (200,), (200,)),
            FieldProbe("analyst_a", "/api/me/stats/summary", "leaderboard", ("rows", "teams")),
        ),
    ),
    "graph": SweptFlag(
        ("graph", "enabled"),
        (StatusProbe("analyst_a", "/api/graph/facets", (404,), (200,), off_code="graph_disabled"),),
    ),
    "sharepoint": SweptFlag(
        ("sharepoint", "enabled"),
        (
            StatusProbe(
                "admin",
                "/api/admin/sharepoint/connections/{slug_prefix}none/scopes",
                (409,),
                (400, 404, 422),
                off_code="feature_disabled",
            ),
        ),
    ),
    "extraction_facts": SweptFlag(("extraction", "facts", "enabled")),
    "extraction_facts_spend_cap": SweptFlag(("extraction", "facts", "spend_cap_enabled")),
    "extraction_facts_coverage_manifest": SweptFlag(("extraction", "facts", "coverage_manifest_enabled")),
    "extraction_facts_coverage_second_pass": SweptFlag(("extraction", "facts", "coverage_second_pass_enabled")),
    "extraction_facts_table_parts": SweptFlag(("extraction", "facts", "table_parts_enabled")),
    "extraction_facts_ledger_rows": SweptFlag(("extraction", "facts", "ledger_rows_enabled")),
    "extraction_facts_empty_reply_guard": SweptFlag(("extraction", "facts", "empty_reply_guard_enabled")),
    "extraction_facts_canonical_id_prefix": SweptFlag(("extraction", "facts", "canonical_id_prefix_enabled")),
    "extraction_facts_table_relationships": SweptFlag(("extraction", "facts", "table_relationships_enabled")),
    "extraction_facts_table_row_edges": SweptFlag(("extraction", "facts", "table_row_edges_enabled")),
    "extraction_facts_table_reask": SweptFlag(
        ("extraction", "facts", "table_reask_enabled"), inert_while_off=("extraction_facts_table_parts",)
    ),
    "extraction_facts_attribute_detail": SweptFlag(("extraction", "facts", "attribute_detail_enabled")),
    "mcp_query_param_token": SweptFlag(
        ("mcp", "allow_query_param_token"),
        (ReasonProbe("anonymous", "/api/mcp/sse?token={slug_prefix}bogus", "no_token"),),
    ),
    "mcp_source_url_strict": SweptFlag(("mcp", "source_url_strict")),
    "mcp_source_url_runtime_enforce": SweptFlag(("mcp", "source_url_runtime_enforce")),
    "claude_http_mcp": SweptFlag(("features", "claude_http_mcp")),
    "mcp_fast_start_windows": SweptFlag(("features", "mcp_fast_start_windows")),
    "agnes_private_everywhere": SweptFlag(("features", "agnes_private_everywhere")),
    "admin_server_resources": SweptFlag(
        ("features", "admin_server_resources"),
        (StatusProbe("admin", "/api/admin/dashboard/resources", (404,), (200,)),),
    ),
    "grok_bot_skills": SweptFlag(("features", "grok_bot_skills")),
    "telemetry_honours_content_export": SweptFlag(("features", "telemetry_honours_content_export")),
    "telemetry_opt_in": SweptFlag(("features", "telemetry_opt_in")),
    "chat_tool_search": SweptFlag(("features", "chat_tool_search")),
    "activity_skills": SweptFlag(("features", "activity_skills")),
    "everyone_plugins_automatic": SweptFlag(("features", "everyone_plugins_automatic")),
    "mcp_display_names": SweptFlag(("features", "mcp_display_names")),
    "sharepoint_parent_scope_proposal": SweptFlag(("features", "sharepoint_parent_scope_proposal")),
    "synced_row_rules": SweptFlag(("features", "synced_row_rules")),
    "quick_search": SweptFlag(("features", "quick_search")),
    "person_initials_avatars": SweptFlag(("features", "person_initials_avatars")),
    "diagram_full_screen": SweptFlag(("features", "diagram_full_screen")),
    "package_quality_report": SweptFlag(("features", "package_quality_report")),
    "package_access_requests": SweptFlag(("features", "package_access_requests"), (PackageTableAccessProbe("admin"),)),
    "google_chat_notifications": SweptFlag(
        ("google_chat", "enabled"),
        (StatusProbe("admin", "/api/admin/google-chat", (404,), (200,), off_code="google_chat_disabled"),),
    ),
    "agent_memory_capture": SweptFlag(("features", "agent_memory_capture"), inert_while_off=("corporate_memory_v2",)),
    "agent_panel": SweptFlag(
        ("features", "agent_panel_enabled"),
        (
            StatusProbe(
                "analyst_a",
                "/api/v1/agents/{slug_prefix}none/panel",
                (404,),
                (403, 404),
                off_code="agent_panel_disabled",
            ),
        ),
        surface_needs_on=("agent_profiles",),
    ),
    "agent_instruction_history": SweptFlag(
        ("features", "agent_instruction_history"),
        (
            StatusProbe(
                "analyst_a",
                "/api/v1/agents/{slug_prefix}none/instruction-revisions",
                (409,),
                (404,),
                off_code="agent_instruction_history_disabled",
            ),
        ),
        surface_needs_on=("agent_profiles",),
    ),
    "agent_run_cancel": SweptFlag(("features", "agent_run_cancel")),
    "agent_topics": SweptFlag(("features", "agent_topics_enabled"), inert_while_off=("agent_conversations",)),
    "agents_inbox_next": SweptFlag(
        ("features", "agents_inbox_next_enabled"),
        (StatusProbe("analyst_a", "/api/v1/agent-runs/recent?since=2026-01-01T00:00:00Z", (404,), (200,)),),
        surface_needs_on=("agent_profiles",),
    ),
    "agent_workflows": SweptFlag(
        ("features", "agent_workflows"),
        (StatusProbe("analyst_a", "/api/workflows/{slug_prefix}none", (404,), (404,), off_code="feature_disabled"),),
        surface_needs_on=("artifacts",),
    ),
    "agent_workflows_engine": SweptFlag(
        ("features", "agent_workflows_engine"),
        (
            StatusProbe("admin", "/api/workflows", (404,), (200,), off_code="feature_disabled"),
            StatusProbe("analyst_a", "/api/workflows", (404,), (404,), off_code="feature_disabled"),
        ),
        surface_needs_on=("artifacts",),
    ),
    "agnes_features": SweptFlag(
        ("features", "agnes_features"),
        (StatusProbe("analyst_a", "/api/agnes-features", (404,), (200,)),),
    ),
    "artifact_data_approvals": SweptFlag(("features", "artifact_data_approvals")),
    "artifact_settings_redesign": SweptFlag(("features", "artifact_settings_redesign")),
    "artifact_access_request_context": SweptFlag(("features", "artifact_access_request_context")),
    "artifact_quick_share": SweptFlag(("features", "artifact_quick_share")),
    "artifact_knowledge_spaces": SweptFlag(
        ("features", "artifact_knowledge_spaces"),
        (
            StatusProbe(
                "analyst_a",
                "/api/artifacts/{slug_prefix}none/knowledge",
                (404,),
                (404,),
                off_code="artifact_knowledge_spaces_disabled",
            ),
        ),
        surface_needs_on=("artifacts",),
    ),
    "artifact_mcp_live_data": SweptFlag(("features", "artifact_mcp_live_data")),
    "certified_query_mcp_inputs": SweptFlag(("features", "certified_query_mcp_inputs")),
    "artifact_static_previews": SweptFlag(("features", "artifact_static_previews")),
    "artifact_viewer": SweptFlag(("features", "artifact_viewer")),
    "artifact_web_editor": SweptFlag(("features", "artifact_web_editor")),
    "artifact_sheets": SweptFlag(
        ("features", "artifact_sheets"),
        (
            StatusProbe(
                "analyst_a",
                "/api/artifacts/{slug_prefix}none/sheet/rebase",
                (404,),
                (404,),
                off_code="artifact_sheets_disabled",
                method="POST",
            ),
        ),
        surface_needs_on=("artifacts",),
    ),
    "artifact_content_and_design_separation": SweptFlag(
        ("features", "artifact_content_and_design_separation"),
        (
            StatusProbe(
                "analyst_a",
                "/api/artifacts/{slug_prefix}none/edits",
                (404,),
                (404,),
                off_code="artifact_content_and_design_separation_disabled",
                method="POST",
            ),
        ),
        surface_needs_on=("artifacts",),
    ),
    "artifact_agnes_panel": SweptFlag(("features", "artifact_agnes_panel")),
    "artifacts_apps_merged": SweptFlag(("features", "artifacts_apps_merged_enabled")),
    "autonomous_agent": SweptFlag(
        ("features", "autonomous_agent_enabled"),
        inert_while_off=("agent_conversations", "agent_topics", "agent_job_durable_runs"),
    ),
    "chat_channels": SweptFlag(("features", "chat_channels_enabled"), inert_while_off=("agent_conversations",)),
    "channel_shared_context": SweptFlag(
        ("features", "channel_shared_context_enabled"), inert_while_off=("chat_channels", "agent_conversations")
    ),
    "chat_clear_command": SweptFlag(("features", "chat_clear_command_enabled")),
    "channel_answer_scratch_filter": SweptFlag(("features", "channel_answer_scratch_filter_enabled")),
    "desktop_app_download": SweptFlag(
        ("features", "desktop_app_download"),
        (
            StatusProbe(
                "analyst_a", "/api/desktop/macos/latest", (404,), (200,), off_code="desktop_app_download_disabled"
            ),
        ),
    ),
    "directory": SweptFlag(
        ("features", "directory"),
        (
            StatusProbe(
                "analyst_a",
                "/api/directory/unit?name={slug_prefix}none",
                (409,),
                (400, 404, 422),
                off_code="directory_disabled",
            ),
        ),
    ),
    "data_app_jobs": SweptFlag(("features", "data_app_jobs")),
    "ai_settings_redesign": SweptFlag(("features", "ai_settings_redesign")),
    "owned_groups": SweptFlag(("features", "owned_groups")),
    "data_app_service_identity": SweptFlag(("features", "data_app_service_identity")),
    "agent_data_app_access": SweptFlag(("features", "agent_data_app_access")),
    "claude_enterprise_analytics": SweptFlag(("features", "claude_enterprise_analytics")),
    "artifact_reader_version": SweptFlag(("features", "artifact_reader_version")),
    "jobs_retention": SweptFlag(("features", "jobs_retention")),
    "telemetry_identity_hints": SweptFlag(("features", "telemetry_identity_hints")),
    "telemetry_identity_paging": SweptFlag(("features", "telemetry_identity_paging")),
    "telemetry_identity_assign": SweptFlag(("features", "telemetry_identity_assign")),
    "cowork_telemetry_ingest": SweptFlag(("features", "cowork_telemetry_ingest")),
    "service_accounts_v2": SweptFlag(
        ("features", "service_accounts_v2"),
        (
            StatusProbe(
                "admin",
                "/api/admin/service-accounts/{slug_prefix}none",
                (409,),
                (404,),
                off_code="service_accounts_v2_disabled",
            ),
        ),
    ),
    "people": SweptFlag(
        ("features", "people"),
        (StatusProbe("analyst_a", "/api/directory/units", (409,), (200,), off_code="people_disabled"),),
    ),
    "home_dashboard": SweptFlag(
        ("features", "home_dashboard_enabled"),
        (StatusProbe("analyst_a", "/dashboard", REDIRECTS, (200,)),),
    ),
    "home_numbers_guided_add": SweptFlag(
        ("features", "home_numbers_guided_add"),
        surface_needs_on=("home_dashboard",),
    ),
    "home_semantic_metric_numbers": SweptFlag(
        ("features", "home_semantic_metric_numbers"),
        surface_needs_on=("home_dashboard", "artifacts"),
    ),
    "home_usage_numbers": SweptFlag(
        ("features", "home_usage_numbers"),
        (StatusProbe("analyst_a", "/api/me/home/usage/my_questions", (404,), (200, 501)),),
        surface_needs_on=("home_dashboard", "artifacts"),
    ),
    "knowledge_repository": SweptFlag(
        ("knowledge_repository", "enabled"),
        (
            StatusProbe(
                "analyst_a",
                "/api/me/knowledge-repository",
                (404,),
                (200, 403),
                off_code="knowledge_repository_disabled",
            ),
        ),
    ),
    "memory_check_recovery": SweptFlag(("features", "memory_check_recovery"), inert_while_off=("corporate_memory_v2",)),
    "memory_check_backfill": SweptFlag(("features", "memory_check_backfill"), inert_while_off=("corporate_memory_v2",)),
    "memory_check_measured_estimate": SweptFlag(
        ("features", "memory_check_measured_estimate"), inert_while_off=("corporate_memory_v2",)
    ),
    "keboola_precision_notice": SweptFlag(("features", "keboola_precision_notice")),
    "native_table_definition_push": SweptFlag(("features", "native_table_definition_push")),
    "agent_chat_setup": SweptFlag(("features", "agent_chat_setup")),
    "chat_artifact_sharing": SweptFlag(("features", "chat_artifact_sharing")),
    "chat_passthrough_read_only_autoallow": SweptFlag(("features", "chat_passthrough_read_only_autoallow")),
    "chat_schedule_browser_timezone": SweptFlag(("features", "chat_schedule_browser_timezone")),
    "settings_follow_approval_level": SweptFlag(("features", "settings_follow_approval_level")),
    "plain_approval_cards": SweptFlag(("features", "plain_approval_cards")),
    "approval_ask_again": SweptFlag(("features", "approval_ask_again")),
    "approval_levels": SweptFlag(
        ("features", "approval_levels"),
        (StatusProbe("admin", "/api/me/preferences/approval-level", (404,), (200,)),),
    ),
    "agent_surface_parity": SweptFlag(("features", "agent_surface_parity")),
    "semantic_drafter_access": SweptFlag(
        ("features", "semantic_drafter_access"),
        (StatusProbe("admin", "/api/admin/semantic-coverage/drafter-access", (404,), (200,)),),
    ),
    "issue_triage": SweptFlag(
        ("features", "issue_triage"),
        (StatusProbe("admin", "/api/admin/issue-triage/rubric", (404,), (200, 501)),),
    ),
    "review_status_column": SweptFlag(("features", "review_status_column")),
    "knowledge_search_relevance_floor": SweptFlag(("features", "knowledge_search_relevance_floor")),
    "library_knowledge_map": SweptFlag(("features", "library_knowledge_map")),
    "marketplace_manifest_dir": SweptFlag(("features", "marketplace_manifest_dir")),
    "mcp_passthrough_cap": SweptFlag(("features", "mcp_passthrough_cap")),
    "mcp_passthrough_images": SweptFlag(("features", "mcp_passthrough_images")),
    "mcp_skill_read": SweptFlag(("features", "mcp_skill_read")),
    "memory_check_early_stop": SweptFlag(
        ("corporate_memory_v2", "check_early_stop"), inert_while_off=("corporate_memory_v2",)
    ),
    "memory_promotion": SweptFlag(("memory", "promotion_enabled"), inert_while_off=("corporate_memory_v2",)),
    "memory_check_fair_scoring": SweptFlag(
        ("corporate_memory_v2", "check_fair_scoring"), inert_while_off=("corporate_memory_v2",)
    ),
    "memory_keep_unchanged_capture": SweptFlag(
        ("corporate_memory_v2", "keep_unchanged_capture"), inert_while_off=("corporate_memory_v2",)
    ),
    "memory_defined_term_guard": SweptFlag(
        ("features", "memory_defined_term_guard"), inert_while_off=("corporate_memory_v2",)
    ),
    "brain_fast_path": SweptFlag(
        ("features", "brain_fast_path"), inert_while_off=("session_analysis", "corporate_memory_v2")
    ),
    "memory_keep_quoted_evidence": SweptFlag(
        ("features", "memory_keep_quoted_evidence"), inert_while_off=("corporate_memory_v2",)
    ),
    "memory_reconcile_earlier_captures": SweptFlag(
        ("features", "memory_reconcile_earlier_captures"), inert_while_off=("corporate_memory_v2",)
    ),
    "memory_team_hint_scope": SweptFlag(
        ("features", "memory_team_hint_scope"), inert_while_off=("corporate_memory_v2",)
    ),
    "memory_group_checks": SweptFlag(("features", "memory_group_checks"), inert_while_off=("corporate_memory_v2",)),
    "memory_impact_honest_numbers": SweptFlag(
        ("corporate_memory_v2", "impact_honest_numbers"), inert_while_off=("corporate_memory_v2",)
    ),
    "memory_impact_interactive_only": SweptFlag(
        ("corporate_memory_v2", "impact_interactive_only"), inert_while_off=("corporate_memory_v2",)
    ),
    "memory_use_judge": SweptFlag(("corporate_memory_v2", "use_judge"), inert_while_off=("corporate_memory_v2",)),
    "memory_use_report": SweptFlag(("corporate_memory_v2", "use_report"), inert_while_off=("corporate_memory_v2",)),
    "memory_question_routing": SweptFlag(
        ("corporate_memory_v2", "question_routing"), inert_while_off=("corporate_memory_v2",)
    ),
    "memory_business_owner_routing": SweptFlag(
        ("corporate_memory_v2", "business_owner_routing"), inert_while_off=("corporate_memory_v2",)
    ),
    "memory_curator_routing": SweptFlag(
        ("corporate_memory_v2", "curator_routing"), inert_while_off=("corporate_memory_v2",)
    ),
    "memory_question_offers": SweptFlag(
        ("corporate_memory_v2", "question_offers"), inert_while_off=("corporate_memory_v2",)
    ),
    "memory_question_decide": SweptFlag(
        ("corporate_memory_v2", "question_decide"), inert_while_off=("corporate_memory_v2",)
    ),
    "memory_proposal_merge": SweptFlag(
        ("corporate_memory_v2", "proposal_merge"), inert_while_off=("corporate_memory_v2",)
    ),
    "memory_settle_unproven": SweptFlag(
        ("corporate_memory_v2", "settle_unproven"), inert_while_off=("corporate_memory_v2",)
    ),
    "memory_trust_upstream_approval": SweptFlag(
        ("corporate_memory_v2", "trust_upstream_approval"), inert_while_off=("corporate_memory_v2",)
    ),
    "session_topic_name_fit_check": SweptFlag(
        ("features", "session_topic_name_fit_check"), inert_while_off=("session_analysis",)
    ),
    "personal_memory_capture": SweptFlag(
        ("features", "personal_memory_capture"),
        inert_while_off=("corporate_memory_v2", "session_analysis", "chat_user_memory"),
    ),
    "personal_notes_sensitive_screen": SweptFlag(("features", "personal_notes_sensitive_screen")),
    "graph_merge_tools": SweptFlag(("features", "graph_merge_tools")),
    "graph_write_time_resolution": SweptFlag(("features", "graph_write_time_resolution")),
    "graph_auto_reconcile": SweptFlag(("features", "graph_auto_reconcile")),
    "graph_word_order_key": SweptFlag(("features", "graph_word_order_key")),
    "mcp_source_instructions": SweptFlag(
        ("features", "mcp_source_instructions"),
        (StatusProbe("analyst_a", "/api/mcp/passthrough/instructions", (404,), (200,)),),
    ),
    "data_request_source_hints": SweptFlag(("features", "data_request_source_hints")),
    "table_retirement": SweptFlag(("features", "table_retirement")),
    "quick_choices": SweptFlag(("features", "quick_choices")),
    "short_answers": SweptFlag(("features", "short_answers")),
    "answer_card": SweptFlag(("features", "answer_card")),
    "chat_views": SweptFlag(("features", "chat_views")),
    "inline_agent_output": SweptFlag(("features", "inline_agent_output")),
    "texting_style": SweptFlag(("features", "texting_style")),
    "agent_first_prompts": SweptFlag(("features", "agent_first_prompts")),
    "simple_agents_list": SweptFlag(("features", "simple_agents_list")),
    "compact_agent_panel": SweptFlag(("features", "compact_agent_panel")),
    "quiet_telemetry": SweptFlag(
        ("features", "quiet_telemetry"),
        (
            StatusProbe("analyst_a", "/api/me/telemetry", (404,), (200,)),
            StatusProbe("admin", "/api/admin/telemetry/quiet", (404,), (200,)),
        ),
    ),
    "telemetry_off_notice": SweptFlag(("features", "telemetry_off_notice")),
    "otlp_store_first": SweptFlag(("features", "otlp_store_first")),
    "otlp_grouped_drain": SweptFlag(("features", "otlp_grouped_drain")),
    "knowledge_repository_sharing": SweptFlag(
        ("features", "knowledge_repository_sharing"), inert_while_off=("knowledge_repository",)
    ),
    "knowledge_repository_capture": SweptFlag(
        ("features", "knowledge_repository_capture"), inert_while_off=("knowledge_repository", "chat_user_memory")
    ),
    "telemetry_health": SweptFlag(
        ("features", "telemetry_health"),
        (StatusProbe("admin", "/api/admin/telemetry/health", (404,), (200,)),),
    ),
    "worker_load_metrics": SweptFlag(
        ("features", "worker_load_metrics"),
        (StatusProbe("admin", "/api/admin/telemetry/worker-load", (404,), (200,)),),
    ),
    "report_actions": SweptFlag(("features", "report_actions_enabled")),
    "watch_channel_edit": SweptFlag(("features", "watch_channel_edit")),
    "session_analysis_skill_proposals": SweptFlag(
        ("session_analysis", "skill_proposals", "enabled"),
        inert_while_off=("session_analysis",),
    ),
    "session_analysis_skill_apply": SweptFlag(
        ("session_analysis", "skill_proposals", "apply"),
        inert_while_off=("session_analysis", "session_analysis_skill_proposals"),
    ),
    "agent_instruction_proposals": SweptFlag(
        ("features", "agent_instruction_proposals"),
        inert_while_off=("session_analysis",),
    ),
    "session_projection_incremental": SweptFlag(("features", "session_projection_incremental")),
    "session_projection_reattribution": SweptFlag(
        ("features", "session_projection_reattribution"), inert_while_off=("session_projection_incremental",)
    ),
    "session_projection_merged_incremental": SweptFlag(
        ("features", "session_projection_merged_incremental"), inert_while_off=("session_projection_incremental",)
    ),
    "session_analysis_hierarchy": SweptFlag(
        ("session_analysis", "hierarchy", "enabled"),
        (
            StatusProbe(
                "admin",
                "/api/admin/session-analysis/facets?q={slug_prefix}none",
                (404,),
                (200,),
                off_code="session_analysis_hierarchy_disabled",
            ),
            StatusProbe(
                "admin",
                "/api/admin/session-analysis/taxonomy/health",
                (404,),
                (200,),
                off_code="session_analysis_hierarchy_disabled",
            ),
        ),
    ),
    "session_sensitivity": SweptFlag(("session_analysis", "sensitivity", "enabled")),
    "brain_use_metric": SweptFlag(("session_analysis", "brain_use", "enabled")),
    "session_analysis_snapshots": SweptFlag(
        ("session_analysis", "snapshots", "enabled"),
        (
            StatusProbe(
                "admin",
                "/api/admin/session-analysis/snapshots",
                (404,),
                (200,),
                off_code="session_analysis_snapshots_disabled",
            ),
        ),
    ),
    "telemetry_session_download": SweptFlag(("features", "telemetry_session_download")),
    "open_counts": SweptFlag(("features", "open_counts")),
    "library_upload_scan_ocr": SweptFlag(("features", "library_upload_scan_ocr")),
    "graph_source_anchors": SweptFlag(("graph", "source_anchors")),
    "graph_record_route": SweptFlag(("graph", "record_route")),
    "artifact_comment_flow": SweptFlag(("features", "artifact_comment_flow")),
    "graph_exact_answers": SweptFlag(("graph", "exact_answers")),
    "graph_exact_answers_document_mode": SweptFlag(("graph", "exact_answers_document_mode")),
    "graph_document_status": SweptFlag(("graph", "document_status")),
    "graph_typed_values": SweptFlag(("graph", "typed_values")),
    "graph_type_first_edges": SweptFlag(("graph", "type_first_edges")),
    "graph_source_anchors_document_mode": SweptFlag(("graph", "source_anchors_document_mode")),
    "graph_record_skills_memory": SweptFlag(("graph", "record_skills_memory")),
    "graph_record_organisations": SweptFlag(("graph", "record_organisations")),
    "graph_record_unknown_sources": SweptFlag(("graph", "record_unknown_sources")),
    "artifact_watch_manager_events": SweptFlag(("features", "artifact_watch_manager_events")),
    "artifact_embeds": SweptFlag(("features", "artifact_embeds")),
    "artifact_offline_copies": SweptFlag(("features", "artifact_offline_copies")),
    "artifact_live_cursors": SweptFlag(("features", "artifact_live_cursors")),
    "artifact_guests": SweptFlag(("features", "artifact_guests")),
    "artifact_recently_opened": SweptFlag(
        ("features", "artifact_recently_opened"),
        (
            StatusProbe(
                "analyst_a", "/api/me/recent-artifacts", (404,), (200, 501), off_code="recent_artifacts_disabled"
            ),
        ),
    ),
}


@pytest.fixture(scope="module")
def probe_clients(persona_clients, anonymous):
    return {**persona_clients, "anonymous": anonymous}


def _probe_mismatches(probes: tuple[Probe, ...], clients, slug_prefix: str, *, on: bool) -> list[str]:
    state = "on" if on else "off"
    mismatches: list[str] = []
    for probe in probes:
        path = probe.path.format(slug_prefix=slug_prefix)
        method = probe.method if isinstance(probe, StatusProbe) else "GET"
        response = clients[probe.persona].request(method, path)
        where = f"{probe.persona} {method} {probe.path} ({state})"
        if isinstance(probe, StatusProbe):
            allowed = probe.on if on else probe.off
            code = error_code(response)
            if response.status_code not in allowed:
                mismatches.append(f"{where}: status {response.status_code}, expected one of {allowed}")
            elif probe.off_code and (code == probe.off_code) is on:
                mismatches.append(f"{where}: detail {code!r}, off-state code is {probe.off_code!r}")
        elif isinstance(probe, MarkerProbe):
            if response.status_code != 200:
                mismatches.append(f"{where}: page must render; {brief(response)}")
            elif (
                probe.marker in response.text or bool(probe.spa_marker and probe.spa_marker in response.text)
            ) is not on:
                mismatches.append(f"{where}: marker {probe.marker} must be {'present' if on else 'absent'}")
        elif isinstance(probe, PackageTableAccessProbe):
            listed = json_or_none(response)
            if response.status_code != 200 or not isinstance(listed, list):
                mismatches.append(f"{where}: must list packages; {brief(response)}")
                continue
            for package in listed[:20]:
                slug = package.get("slug") if isinstance(package, dict) else None
                if not slug:
                    mismatches.append(f"{where}: a listed package has no slug")
                    continue
                detail = clients[probe.persona].request("GET", f"/api/data-packages/{slug}/detail")
                body = json_or_none(detail)
                if detail.status_code != 200 or not isinstance(body, dict):
                    mismatches.append(f"{where}: package {slug} detail must answer 200; {brief(detail)}")
                    continue
                for table in body.get("tables", []):
                    access = table.get("access")
                    if not on and access is not None:
                        mismatches.append(f"{where}: {slug} table {table.get('id')} access must be null while off")
                    elif on and access is not None and access.get("state") not in PACKAGE_TABLE_ACCESS_STATES:
                        mismatches.append(
                            f"{where}: {slug} table {table.get('id')} access state {access.get('state')!r}"
                        )
        elif isinstance(probe, FieldProbe):
            body = json_or_none(response)
            if response.status_code != 200 or not isinstance(body, dict) or probe.field not in body:
                mismatches.append(f"{where}: must answer 200 with a {probe.field!r} field; {brief(response)}")
                continue
            value = body[probe.field]
            if not on and value is not None:
                mismatches.append(f"{where}: {probe.field} must be null, got {type(value).__name__}")
            elif on and not (isinstance(value, dict) and all(isinstance(value.get(k), list) for k in probe.on_lists)):
                mismatches.append(f"{where}: {probe.field} must be an object with lists {probe.on_lists}")
        else:
            reason = (json_or_none(response) or {}).get("reason")
            if (reason == probe.off_reason) is on:
                mismatches.append(f"{where}: reason {reason!r}, off-state reason is {probe.off_reason!r}")
    return mismatches


def test_sweep_lists_every_off_by_default_live_flag(admin):
    flags = feature_flags(admin)
    candidates = sorted(
        name
        for name, row in flags.items()
        if row.get("editable") is True
        and row.get("effect") == "live"
        and row.get("default") is False
        and "value_label" not in row
        and name not in EXCLUDED_FROM_SWEEP
    )
    missing = [name for name in candidates if name not in SWEEP]
    assert not missing, f"editable off-by-default live flags without a sweep entry in test_admin_config.py: {missing}"


@pytest.mark.parametrize("flag", sorted(SWEEP))
def test_flag_sweep(admin, probe_clients, remote_config, flag):
    swept = SWEEP[flag]
    before = feature_flags(admin).get(flag)
    if before is None:
        pytest.skip(f"server-config lists no {flag!r} feature flag")
    if before.get("editable") is not True or before.get("effect") != "live":
        pytest.skip(f"{flag} is not an editable live flag here (editable={before.get('editable')})")
    if before.get("effective") is not False:
        pytest.skip(f"{flag} is already on here; its off-state surface cannot be checked")
    flags = feature_flags(admin)
    live_parents = [name for name in swept.inert_while_off if (flags.get(name) or {}).get("effective") is not False]
    if live_parents:
        pytest.skip(f"{flag} would act on this instance while {live_parents} are on; sweep it where they are off")
    off_parents = [name for name in swept.surface_needs_on if (flags.get(name) or {}).get("effective") is not True]
    if off_parents:
        pytest.skip(f"{flag}'s probed surface needs {off_parents} on, which is off here")
    on_blockers = [name for name in swept.surface_needs_off if (flags.get(name) or {}).get("effective") is not False]
    if on_blockers:
        pytest.skip(f"{flag}'s probed surface needs {on_blockers} off, which is on here")
    slug_prefix = remote_config.slug_prefix
    off_before = _probe_mismatches(swept.probes, probe_clients, slug_prefix, on=False)
    assert not off_before, f"{flag}: surface is visible while the flag is off: {off_before}"
    section = swept.path[0]
    with preserved(admin, swept.path):
        response = post_sections(admin, nested(swept.path, True))
        assert response.status_code == 200, f"{flag}: turning it on must save; {brief(response)}"
        saved = json_or_none(response) or {}
        assert saved.get("restart_required") is False, f"{flag}: a live flag must not ask for a restart"
        effect = (saved.get("sections_effect") or {}).get(section)
        assert effect == "live", f"{flag}: section {section} must apply live, got {effect!r}"
        on_row = feature_flags(admin).get(flag) or {}
        assert on_row.get("effective") is True, f"{flag}: inventory must report it on, got {on_row.get('effective')}"
        on_state = _probe_mismatches(swept.probes, probe_clients, slug_prefix, on=True)
        assert not on_state, f"{flag}: surface did not appear while the flag is on: {on_state}"
    after = feature_flags(admin).get(flag) or {}
    restored = {k: after.get(k) for k in ("effective", "source")}
    expected = {k: before.get(k) for k in ("effective", "source")}
    assert restored == expected, f"{flag}: inventory after restore {restored} differs from before {expected}"
    off_after = _probe_mismatches(swept.probes, probe_clients, slug_prefix, on=False)
    assert not off_after, f"{flag}: surface still visible after the flag was restored: {off_after}"


@pytest.mark.parametrize("flag", INT_SWITCHES)
def test_int_switch_at_default_reports_not_effective(admin, flag):
    row = feature_flags(admin).get(flag)
    if row is None:
        pytest.skip(f"server-config lists no {flag!r} switch")
    if row.get("source") != "default":
        pytest.skip(f"{flag} resolves from {row.get('source')!r}, not its default")
    assert row.get("effective") is False, (
        f"C7-001: {flag} is at its default (value_label={row.get('value_label')!r}, default={row.get('default')!r}) "
        "and must report effective:false like the select switches"
    )


@pytest.mark.parametrize("flag", sorted(LOCKED_SWITCHES))
def test_locked_switch_refusal_names_the_lock(admin, flag):
    path = LOCKED_SWITCHES[flag]
    row = feature_flags(admin).get(flag)
    if row is None:
        pytest.skip(f"server-config lists no {flag!r} switch")
    if row.get("editable") is not False:
        pytest.skip(f"{flag} is not locked on this instance")
    response = post_sections(admin, nested(path, bool(row.get("effective"))))
    if response.status_code < 300:
        undo = post_sections(admin, nested(path, None), confirm_danger=True)
        pytest.fail(
            f"locked switch {flag} accepted a save of its current value; undo answered {undo.status_code}, "
            f"check {dotted(path)} in the overlay by hand",
            pytrace=False,
        )
    detail = error_code(response) or ""
    assert response.status_code in REFUSED, f"locked switch {flag} must refuse a save; {brief(response)}"
    assert "unknown section" not in detail.lower(), (
        f"C7-002: the refusal for locked {flag} must name the lock and its reason, "
        f"not read like a typo; status={response.status_code} detail={detail[:80]!r}"
    )


def test_retired_skip_unchanged_is_not_accepted_silently(admin):
    with preserved(admin, RETIRED_KEY):
        response = post_sections(admin, nested(RETIRED_KEY, True))
    body = json_or_none(response) or {}
    refused = response.status_code in (400, 422)
    no_op = response.status_code == 200 and body.get("restart_required") is False and body.get("diff_count") == 0
    assert refused or no_op, (
        f"C7-003: the retired {dotted(RETIRED_KEY)} must be refused or ignored, not persisted with a restart "
        f"request; status={response.status_code} restart_required={body.get('restart_required')} "
        f"restart_targets={body.get('restart_targets')}"
    )


def test_null_write_unsets_overlay_key(admin):
    with preserved(admin, UNSET_PROBE_KEY):
        response = post_sections(admin, nested(UNSET_PROBE_KEY, None))
        assert response.status_code == 200, f"writing null must save; {brief(response)}"
        present, _ = overlay_leaf(admin, UNSET_PROBE_KEY)
    assert not present, (
        f"C7-005: writing null must remove {dotted(UNSET_PROBE_KEY)} from the overlay; it stays as a null leaf "
        "that the editor later re-saves as an explicit value"
    )


def test_artifacts_chat_enabled_can_be_unset(admin):
    present, value = overlay_leaf(admin, ARTIFACTS_CHAT)
    if not present or value is None:
        pytest.skip(f"{dotted(ARTIFACTS_CHAT)} holds no explicit value; the probe would leave one behind (C7-005)")
    with preserved(admin, ARTIFACTS_CHAT):
        response = post_sections(admin, nested(ARTIFACTS_CHAT, None))
    assert response.status_code == 200, (
        f"C7-005: {dotted(ARTIFACTS_CHAT)} must accept null to return to its default; {brief(response)}"
    )


def test_custom_scripts_hint_matches_save_effect(admin):
    hint = str(known_field(admin, "instance", "custom_scripts").get("hint") or "")
    if not hint:
        pytest.skip("server-config has no hint for instance.custom_scripts")
    present, value = overlay_leaf(admin, CUSTOM_SCRIPTS)
    with preserved(admin, CUSTOM_SCRIPTS):
        response = post_sections(admin, nested(CUSTOM_SCRIPTS, value if present else None), confirm_danger=True)
    assert response.status_code == 200, f"re-saving the current custom_scripts must succeed; {brief(response)}"
    effect = ((json_or_none(response) or {}).get("sections_effect") or {}).get("instance")
    hint_says_restart = "restart required" in hint.lower()
    assert hint_says_restart is (effect == "restart"), (
        f"C7-006: the custom_scripts hint (restart required: {hint_says_restart}) must match the save effect "
        f"of the instance section ({effect!r})"
    )


def test_sharepoint_fleet_runs_are_gated(admin):
    row = feature_flags(admin).get("sharepoint")
    if row is None:
        pytest.skip("server-config lists no 'sharepoint' feature flag")
    if row.get("effective") is not False:
        pytest.skip("sharepoint is on here; the off-state gate cannot be checked")
    response = admin.get(SHAREPOINT_FLEET_RUNS)
    assert response.status_code in (403, 404, 409), (
        f"C7-007: with sharepoint off, {SHAREPOINT_FLEET_RUNS} must be refused like the rest of "
        f"/api/admin/sharepoint (409 feature_disabled); {brief(response)}"
    )
