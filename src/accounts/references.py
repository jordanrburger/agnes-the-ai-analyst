from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from src.accounts.catalog import fk_user_id_columns
from src.accounts.errors import is_conflict
from src.brain_testing.visibility import visible_sql, with_run
from src.corporate_memory.scope import KIND_AGENT_USER, KIND_USER, Scope
from src.user_identity import normalize_email

AUDIT_TRAIL = "audit trail"
HISTORICAL_LABEL = "historical label"
NOT_A_USER_REFERENCE = "not a user reference"
IDENTITY_SWAP = "identity swap"
IDENTITY_CACHE = "identity cache"
SERVICE_ACCOUNT_REF = "service account, never merged or renamed"
IMPORT_OWNED = "import-owned"
DIRECTORY_KEY = "names a directory person by the value the directory import holds"
MERGE_RECORD = "merge record"
WORKFLOW_BINDINGS = "workflow_versions.definition"
NOTIFICATION_MERGED = "superseded: the same notice of the account it was merged into"
REPOSITORY_SHARE_CONFIG = "mirrors a principal of the owner's repository share config, which lives in git"
USAGE_DAYS_DERIVED = "derived from the usage tables the merge moves; the usage-days-apply job recomputes it"
PREPARED_FOR_ACCOUNT = "encrypted for this account's id; the survivor's own numbers are prepared again"
PREPARED_CONSENT = "a reader's own opt-in to keep their numbers; the survivor opts in again"
READER_VERIFIED = "access verified through this account's own sign-in to the source; the survivor verifies again"
SCORED_ACCESS = "expected answers were written for this account's access; the merge takes it out of its sets"


@dataclass(frozen=True)
class Ref:
    table: str
    column: str
    kind: Literal["user_id", "email", "principal", "handler", "none"]
    policy: Literal["move", "keep"]
    reason: str = ""
    principal_type_column: str = ""
    principal_user_value: str = ""
    handler: str = ""

    @property
    def is_user_reference(self) -> bool:
        return self.kind != "none"

    @property
    def countable(self) -> bool:
        return self.kind in ("user_id", "email", "principal") or self.handler in COUNTED_HANDLERS


IDENTITY_TABLES: dict[str, str] = {
    "user_external_identities": "last_login_at",
    "group_sync_state": "synced_at",
    "teams_identities": "bound_at",
    "telegram_links": "linked_at",
}

EMAIL_HANDLERS = frozenset(
    {
        "agent_exchange_allowed_emails",
        "workflow_person_bindings",
        "source_connection_user_email",
        "client_identity_emails",
    }
)

COUNTED_HANDLERS = frozenset(
    {
        "artifact_user_ends",
        "artifact_comment_reactions",
        "notification_targets",
        "client_identity_emails",
    }
)


def _moves(table: str, *columns: str) -> tuple[Ref, ...]:
    return tuple(Ref(table, column, "user_id", "move") for column in columns)


def _email_keys(table: str, *columns: str) -> tuple[Ref, ...]:
    return tuple(Ref(table, column, "email", "move") for column in columns)


def _labels(table: str, *columns: str) -> tuple[Ref, ...]:
    return tuple(Ref(table, column, "email", "keep", HISTORICAL_LABEL) for column in columns)


def _keeps(table: str, kind: Literal["user_id", "email"], reason: str, *columns: str) -> tuple[Ref, ...]:
    return tuple(Ref(table, column, kind, "keep", reason) for column in columns)


def _not_refs(table: str, *columns: str) -> tuple[Ref, ...]:
    return tuple(Ref(table, column, "none", "keep", NOT_A_USER_REFERENCE) for column in columns)


def _principal(table: str, column: str, type_column: str, user_value: str) -> Ref:
    return Ref(table, column, "principal", "move", principal_type_column=type_column, principal_user_value=user_value)


def _handler(table: str, column: str, handler: str) -> Ref:
    return Ref(table, column, "handler", "move", handler=handler)


_ACCOUNT_REFS: tuple[Ref, ...] = (
    *_keeps("account_merges", "user_id", MERGE_RECORD, "merged_user_id", "merged_by"),
    *_not_refs("account_merges", "kept_email"),
    *_keeps("account_email_changes", "user_id", MERGE_RECORD, "user_id"),
    *_labels("account_email_changes", "old_email", "new_email"),
    *_moves("account_merges", "survivor_user_id"),
    *_keeps("audit_log", "user_id", AUDIT_TRAIL, "user_id"),
    *(Ref(table, "user_id", "user_id", "keep", IDENTITY_SWAP) for table in IDENTITY_TABLES),
    *_not_refs("user_external_identities", "subject"),
    *_labels("user_external_identities", "email_at_link"),
    *_labels("group_sync_state", "login_at_link"),
    *_keeps("user_org_attributes", "email", IMPORT_OWNED, "email", "manager_email"),
    *_keeps("google_chat_bindings", "user_id", IDENTITY_CACHE, "user_id"),
    *_keeps("google_chat_bindings", "email", IDENTITY_CACHE, "email"),
    *_keeps("sp_membership_snapshots", "user_id", IDENTITY_CACHE, "user_id"),
    *_keeps("sp_membership_snapshot_members", "user_id", IDENTITY_CACHE, "user_id"),
    *_not_refs("sp_membership_snapshot_members", "principal_kind", "principal_ref"),
    *_not_refs("sp_acl_set_principals", "principal_kind", "principal_ref"),
    *_not_refs("corpus_file_sources", "source_modified_by"),
    *_not_refs("sp_site_group_snapshot_members", "principal_kind", "principal_ref"),
    *_not_refs("sp_site_policy_principals", "principal_kind", "principal_ref"),
    *_moves("personal_access_tokens", "user_id"),
    *_moves("instance_mirror_people", "user_id"),
    *_labels("instance_mirror_people", "email"),
    *_not_refs("instance_mirror_people", "source_user_id"),
    *_keeps("instance_mirror_samples", "user_id", AUDIT_TRAIL, "released_by"),
    *_moves("oauth_access_tokens", "subject"),
    *_moves("oauth_auth_codes", "subject"),
    *_moves("oauth_refresh_tokens", "subject"),
    *_moves("setup_tokens", "user_id"),
    *_moves("client_identities", "user_id", "assigned_by"),
    _handler("client_identities", "value", "client_identity_emails"),
    *_keeps("client_identities", "email", IDENTITY_CACHE, "hint_user_email", "hint_agnes_user"),
    *_moves("client_sessions", "owner_user_id"),
    *_moves("client_session_projections", "owner_user_id"),
    *_moves("private_client_sessions", "user_id"),
    *_moves("user_journey_state", "user_id"),
    *_moves("user_memory_settings", "user_id"),
    *_moves("user_observability_views", "user_id"),
    *_moves("user_phone_pins", "user_id"),
    *_moves("user_plugin_optouts", "user_id"),
    *_moves("user_stack_subscriptions", "user_id"),
    *_moves("user_store_installs", "user_id"),
    *_moves("user_sync_settings", "user_id"),
    *_not_refs("user_preferences", "artifact_comment_emails"),
    *_email_keys("user_workdirs", "user_email"),
    *_moves("idempotency_keys", "owner_user_id"),
)

_ACCESS_REFS: tuple[Ref, ...] = (
    *_moves("user_groups", "created_by", "owner_id"),
    *_moves("user_group_members", "user_id", "added_by"),
    *_moves("resource_grants", "assigned_by"),
    *_moves("access_credentials", "payer_user_id", "spent_by_user_id"),
    *_moves("access_usage", "caller_user_id", "funding_user_id"),
    *_moves("purchased_access", "manager_user_id", "revoked_by", "sharing_locked_by"),
    *_moves("purchased_access_groups", "added_by"),
    *_moves("connection_access_requests", "decided_by"),
    *_moves("share_requests", "decided_by", "requested_by"),
    *_moves("source_connections", "created_by"),
    _handler("source_connections", "config", "source_connection_user_email"),
    *_moves("sso_config", "updated_by"),
    *_not_refs("sso_config", "allowed_email_domains"),
    *_moves("mcp_oauth_flows", "user_id"),
    *_moves("mcp_source_instructions", "approved_by"),
    *_moves("mcp_source_member_access", "updated_by"),
    *_moves("mcp_source_status", "funded_by_user_id"),
    _principal("mcp_source_status", "created_by_id", "created_by_kind", "user"),
    *_moves("mcp_user_oauth_tokens", "user_id"),
    *_moves("mcp_user_secrets", "user_id"),
    *_not_refs("source_user_credentials", "subject"),
    *_labels("access_policy_revisions", "saved_by"),
    *_keeps("access_policy_writers", "user_id", SERVICE_ACCOUNT_REF, "account_id"),
    *_labels("table_registry", "access_policy_updated_by"),
    *_moves("table_registry", "registered_by"),
    *_not_refs("table_registry", "partition_by", "replaced_by"),
    *_not_refs("bq_metadata_cache", "clustered_by", "partition_by"),
)

_CHAT_REFS: tuple[Ref, ...] = (
    *_email_keys("chat_sessions", "user_email"),
    *_not_refs("chat_sessions", "thread_created_by"),
    *_keeps("chat_sessions", "user_id", AUDIT_TRAIL, "acting_user_id", "initiator_user_id"),
    _handler("chat_sessions", "shared_reads", "chat_shared_reads_owners"),
    *_email_keys("chat_messages", "sender_email"),
    *_moves("chat_admin_changes", "decided_by_user_id", "user_id"),
    *_moves("chat_cap_refusals", "user_id"),
    *_moves("chat_message_reactions", "user_id"),
    *_moves("chat_outside_content", "cleared_by_user_id"),
    *_moves("push_inbox_closures", "user_id"),
    *_email_keys("chat_turns", "user_email"),
    *_moves("chat_turns", "stop_requested_by"),
    *_email_keys("chat_uploads", "owner_email"),
    *_email_keys("chat_upload_conversions", "owner_email"),
    *_email_keys("teams_threads", "user_email"),
    *_moves("chat_message_feedback", "user_id"),
    *_moves("chat_channels", "created_by_user_id"),
    *_moves("chat_channel_artifact_grants", "user_id"),
    *_moves("chat_channel_context_blocks", "blocked_by_user_id"),
    *_moves("chat_channel_context_policy", "updated_by_user_id"),
    *_moves("chat_channel_contribution_uses", "actor_user_id"),
    *_moves("chat_channel_contributions", "contributed_by_user_id", "status_changed_by_user_id"),
    *_moves("chat_channel_guard_rail_questions", "asker_user_id", "lender_user_id"),
    *_moves("chat_channel_guard_rails", "user_id"),
    *_moves("chat_channel_invitations", "invited_by_user_id", "user_id"),
    *_moves("chat_channel_member_guard_rails", "user_id"),
    *_moves("chat_channel_member_requests", "user_id"),
    *_moves("chat_channel_members", "added_by_user_id", "user_id"),
    *_moves("chat_channel_messages", "author_user_id", "on_behalf_of_user_id"),
    _handler("chat_channel_messages", "mentioned_user_ids", "chat_mentioned_user_ids"),
    *_moves("chat_channel_read_marks", "user_id"),
    *_moves("chat_channel_threads", "closed_by_user_id", "member_session_user_id", "started_by_user_id"),
    *_moves("chat_channel_tool_calls", "actor_user_id", "contributor_user_id"),
    *_not_refs("chat_channel_tool_calls", "blocked_by"),
    *_moves("chat_channel_turns", "actor_user_id"),
)

_AGENT_REFS: tuple[Ref, ...] = (
    *_moves("agents", "owner_user_id"),
    *_moves("computers", "owner_user_id", "held_by_user_id"),
    *_moves("computer_assignments", "assigned_by"),
    *_moves("computer_logins", "created_by"),
    *_moves("computer_recordings", "owner_user_id"),
    *_moves("agent_action_tools", "set_by"),
    *_moves("agent_artifacts", "owner_user_id"),
    *_moves("agent_connection_sign_ins", "set_by"),
    *_moves("agent_contacts", "added_by_user_id"),
    *_moves("agent_credentials", "created_by", "updated_by"),
    *_moves("agent_exchange_policies", "owner_user_id", "updated_by"),
    _handler("agent_exchange_policies", "allowed_emails", "agent_exchange_allowed_emails"),
    *_moves("agent_execution_profiles", "updated_by"),
    *_moves("agent_flags", "raised_for_user_id", "resolved_by_user_id"),
    *_moves("agent_instruction_artifacts", "bound_by"),
    *_moves("agent_instruction_revisions", "created_by"),
    *_moves("agent_memories", "owner_user_id", "written_by_user_id"),
    *_moves("agent_pauses", "paused_by_user_id"),
    *_moves("agent_responsibilities", "proposed_by"),
    *_moves(
        "agent_runs",
        "acknowledged_by",
        "cancel_requested_by",
        "owner_user_id",
        "stuck_dismissed_by",
        "triggered_by_user_id",
    ),
    *_moves("agent_schedule_proposals", "owner_user_id"),
    *_moves("agent_scope", "granted_by"),
    *_moves("agent_settings_changes", "decided_by_user_id", "owner_user_id"),
    *_moves("agent_settings_versions", "replaced_by_user_id"),
    *_moves("agent_tool_approvals", "created_by"),
    *_moves("agent_triggers", "created_by"),
    *_moves("brain_score_sets", "created_by"),
    *_keeps("brain_score_personas", "user_id", SCORED_ACCESS, "user_id"),
    *_moves("brain_score_personas", "created_by"),
    *_moves("brain_score_questions", "created_by"),
    *_moves("brain_score_expectations", "updated_by"),
    *_moves("brain_score_expectation_history", "changed_by"),
    *_moves("brain_score_runs", "started_by"),
    *_moves("brain_score_attempts", "drift_decided_by"),
    *_moves("brain_test_data", "deleted_by"),
    *_moves("brain_test_held", "recipient"),
    *_moves("brain_score_stories", "updated_by"),
    *_moves("agent_voice_settings", "updated_by"),
    *_moves("agent_webhooks", "owner_user_id"),
    *_moves("personal_agent_notices", "actor_user_id"),
    *_moves("copilot_background_runs", "actor_user_id"),
    *_moves("voice_calls", "caller_user_id"),
    *_not_refs("voice_calls", "lease_owner"),
    *_moves("voice_dtmf_failures", "user_id"),
    *_moves("voice_outbound_calls", "owner_user_id"),
    *_not_refs("voice_outbound_calls", "caller_id"),
    *_moves("standing_instruction_revisions", "created_by_user_id"),
)

_ARTIFACT_REFS: tuple[Ref, ...] = (
    _handler("artifact_versions", "author_user_id", "artifact_authorship"),
    _handler("artifact_versions", "code_review_reviewer", "artifact_authorship"),
    _handler("artifact_page_versions", "author_user_id", "artifact_authorship"),
    _handler("artifacts", "data_identity_user_id", "artifact_authorship"),
    *_moves("artifacts", "brain_changed_by"),
    *_keeps("artifact_prepared_consents", "user_id", PREPARED_CONSENT, "user_id"),
    *_keeps("document_reader_access", "user_id", READER_VERIFIED, "user_id"),
    *_not_refs("document_reader_access", "subject"),
    *_keeps("document_reader_files", "user_id", READER_VERIFIED, "user_id"),
    *_keeps("artifact_prepared_results", "user_id", PREPARED_FOR_ACCOUNT, "user_id"),
    *_moves("artifact_access_requests", "decided_by"),
    *_moves("artifact_certified_locks", "locked_by"),
    *_moves("artifact_data_approvals", "closed_by", "decided_by", "requested_by"),
    *_moves("artifact_previews", "data_identity_user_id"),
    _principal("artifact_reader_drafts", "reader_id", "reader_kind", "u"),
    _principal("artifact_response_receipts", "reader_id", "reader_kind", "u"),
    *_moves("artifact_ownership_transfers", "decided_by"),
    *_moves("data_app_ownership_offers", "decided_by"),
    *_moves("artifact_assets", "created_by"),
    *_moves("artifact_comment_mentions", "mentioned_by_user_id", "mentioned_user_id"),
    *_not_refs("artifact_comment_mentions", "email_sent_at"),
    _handler("artifact_comment_reactions", "user_id", "artifact_comment_reactions"),
    *_moves("artifact_comment_replies", "author_user_id"),
    *_moves("artifact_comment_threads", "author_user_id", "status_by"),
    *_moves("artifact_data_snapshots", "refreshed_by"),
    *_not_refs("artifact_events", "actor_agent_id"),
    *_moves("artifact_sheet_drafts", "updated_by_user_id"),
    *_moves("artifact_sheet_draft_changes", "actor_user_id"),
    *_not_refs("artifact_sheet_draft_changes", "actor_agent_id"),
    *_moves("artifact_guests", "invited_by"),
    *_not_refs("artifact_guests", "email_canonical"),
    *_moves("artifact_guest_invites", "invited_by"),
    *_not_refs("artifact_guest_invites", "email_canonical"),
    *_moves("artifact_grants", "assigned_by"),
    *_moves("artifact_reads", "user_id"),
    *_moves("artifact_user_grants", "assigned_by"),
    _handler("artifact_access_ends", "target_id", "artifact_user_ends"),
    *_moves("artifact_access_ends", "set_by"),
    *_moves("artifact_webhooks", "created_by"),
    *_moves("artifact_look_locks", "locked_by_user_id"),
    *_moves("design_system_versions", "author_user_id"),
    *_moves("content_system_example_imports", "imported_by"),
    *_moves("data_apps", "owner_user_id"),
    *_moves("data_apps", "trashed_by"),
    *_moves("app_menu_sections", "updated_by"),
    *_moves("data_app_agent_access", "synced_by", "updated_by"),
    *_moves("data_app_alert_settings", "updated_by"),
    *_moves("data_app_alert_slack_channels", "created_by"),
    *_moves("data_app_alert_webhooks", "created_by"),
    _principal("data_app_collaborators", "principal_id", "principal_type", "user"),
    *_moves("data_app_collaborators", "granted_by"),
    *_moves("data_app_deployments", "triggered_by"),
    *_moves("data_app_job_runs", "triggered_by"),
    *_moves("data_app_files", "uploaded_by"),
    *_moves("data_app_path_usage_days", "user_id"),
    *_moves("data_app_tables", "created_by"),
    *_moves("data_app_usage_days", "user_id"),
    *_moves("render_jobs", "user_id"),
)

_KNOWLEDGE_REFS: tuple[Ref, ...] = (
    *_email_keys("authoring_suggestions", "created_by"),
    *_labels("authoring_suggestions", "resolved_by"),
    *_moves("certified_queries", "created_by"),
    *_moves("certified_query_certifications", "certified_by", "reference_owner_user_id", "revoked_by"),
    *_moves("company_decision_usage", "user_id"),
    *_moves("company_decisions", "reaffirmed_by", "rejected_by", "retired_by"),
    *_not_refs("company_decisions", "review_by"),
    *_moves("corrections", "decided_by"),
    *_moves("data_packages", "created_by"),
    *_moves("data_package_quality_reports", "received_by"),
    *_moves("data_package_tables", "added_by"),
    *_not_refs("decision_offers", "subject"),
    *_moves("decision_request_votes", "user_id"),
    *_moves("decision_requests", "closed_by", "linked_by"),
    *_moves("file_corpora", "created_by"),
    *_moves("graph_keep_apart", "created_by"),
    *_moves("graph_merge_log", "applied_by", "undone_by"),
    *_not_refs("node_match_keys", "key_value"),
    *_moves("improvement_proposal_evidence", "user_id"),
    *_not_refs("improvement_proposal_evidence", "confirmed_by_user"),
    *_moves("improvement_proposals", "created_by", "decided_by"),
    _handler("improvement_proposals", "payload", "improvement_proposal_scope"),
    *_not_refs("improvement_proposals", "subject"),
    *_moves("knowledge_digests", "created_by"),
    *_moves("knowledge_repositories", "user_id"),
    *_moves("knowledge_repository_chunks", "user_id"),
    *_moves("knowledge_repository_files", "user_id"),
    *_moves("knowledge_repository_leases", "user_id"),
    *_moves("knowledge_repository_links", "user_id"),
    *_moves("knowledge_repository_share_stops", "user_id"),
    *_keeps("knowledge_repository_share_stops", "email", REPOSITORY_SHARE_CONFIG, "principal"),
    *_moves("marketplace_registry", "registered_by"),
    *_labels("marketplace_registry", "curator_email"),
    *_moves("memory_checks", "created_by"),
    *_not_refs("memory_check_evaluations", "leased_by"),
    *_moves("memory_domain_suggestions", "created_by", "resolved_by"),
    *_moves("memory_domains", "created_by"),
    *_moves("memory_item_dismissals", "user_id"),
    *_moves("memory_item_revisions", "created_by"),
    _handler("memory_item_revisions", "scope", "memory_revision_scope"),
    *_moves("memory_item_usage", "user_id"),
    *_moves("memory_items", "retired_by", "scope_user_id"),
    *_moves("memory_open_question_groups", "updated_by"),
    *_moves("memory_open_questions", "decided_by"),
    *_moves("memory_question_asks", "user_id"),
    *_not_refs("memory_question_asks", "subject"),
    *_moves("memory_signals", "author_user_id", "owner_user_id", "user_id"),
    _handler("memory_signal_placements", "scope", "memory_placement_scope"),
    *_not_refs("memory_signal_placements", "subject"),
    *_not_refs("memory_signals", "confirmed_by_user", "subject"),
    *_moves("metric_approvals", "approved_by", "owner_user_id", "revoked_by"),
    *_moves("metric_execution_policies", "updated_by"),
    *_moves("metric_owners", "assigned_by"),
    *_moves("metric_reference_links", "set_by"),
    *_moves("ontology_drafts", "created_by"),
    *_moves("org_sources", "imported_by"),
    *_moves("recipes", "created_by"),
    *_moves("resource_source_tags", "tagged_by"),
    *_moves("semantic_annotations", "created_by"),
    *_moves("semantic_dataset_links", "created_by"),
    *_moves("semantic_feedback", "created_by", "resolved_by"),
    *_moves("semantic_feedback_occurrences", "created_by"),
    *_moves("semantic_health_mutes", "muted_by"),
    *_labels("semantic_models", "detached_by"),
    *_moves("store_entities", "archived_by", "owner_user_id", "verified_by"),
    *_moves("store_entity_votes", "user_id"),
    *_moves("store_lint_dismissals", "dismissed_by"),
    *_moves("store_submissions", "override_by", "submitter_id"),
    *_labels("store_submissions", "submitter_email"),
)

_ISSUE_REFS: tuple[Ref, ...] = (
    *_moves("issue_reports", "created_by", "resolved_by"),
    *_labels("issue_reports", "created_by_email"),
    *_not_refs("issue_reports", "external_resolved_by"),
    *_moves("issue_comments", "author_id", "issue_owner_id"),
    *_labels("issue_comments", "author_email"),
    *_not_refs("session_failure_issues", "subject"),
    *_moves("issue_participants", "added_by", "user_id"),
    *_not_refs("issue_participants", "external_participant_id"),
    *_moves("issue_participant_events", "actor_id", "user_id"),
    *_labels("issue_participant_events", "email"),
    *_moves("issue_participant_sends", "user_id"),
    *_not_refs("issue_participant_sends", "external_participant_id"),
    *_labels("issue_participant_sends", "email"),
    *_moves("issue_responder_moves", "actor_id"),
    *_not_refs("issue_responder_moves", "actor_name"),
    *_moves("issue_triage", "set_by"),
    *_moves("issue_triage_rubric", "updated_by"),
    *_keeps("issue_connectors", "user_id", SERVICE_ACCOUNT_REF, "service_account_id"),
    *_labels("issue_connectors", "created_by"),
    *_not_refs("issue_connectors", "match_email_domains"),
    *_moves("issue_connector_people", "matched_user_id"),
    *_labels("issue_connector_people", "email"),
    *_not_refs("issue_connector_people", "external_user_id"),
    *_not_refs("issue_connector_links", "reporter_external_user_id"),
    *_not_refs("issue_answer_holds", "answer_by"),
    *_moves("notifications", "resolved_by"),
    *_moves("session_annotations", "updated_by"),
    *_moves("session_classification", "override_by", "user_id"),
    *_moves("session_classification_history", "user_id"),
    *_labels("session_annotations", "updated_by_email"),
    *_moves("session_facets", "user_id"),
    *_moves("session_saved_views", "user_id"),
    *_moves("session_taxonomy_events", "actor_user_id"),
    *_moves("session_topic_assignments", "assigned_by"),
    *_moves("session_topic_findings", "dismissed_by"),
)

_WALLET_REFS: tuple[Ref, ...] = (
    *_moves("wallets", "status_changed_by"),
    *_moves("merchants", "status_changed_by"),
    *_moves("wallet_allowances", "frozen_by", "set_by", "user_id"),
    *_moves("wallet_notice_settings", "user_id"),
    *_not_refs("wallet_notice_settings", "email_mode"),
    *_moves("wallet_notices", "acknowledged_by", "resolved_by"),
    _handler("wallet_notices", "recipients", "wallet_notice_recipients"),
    _handler("wallet_notices", "delivered_to", "wallet_notice_recipients"),
    _handler("wallet_notices", "emailed_to", "wallet_notice_recipients"),
    *_moves("wallet_purchases", "funding_user_id", "spent_by_user_id"),
    *_moves("spending_mandates", "funding_user_id", "revoked_by"),
    _principal("spending_mandate_spenders", "principal_id", "principal_type", "user"),
    *_moves("spending_mandate_spenders", "added_by"),
)

_WORKFLOW_REFS: tuple[Ref, ...] = (
    _handler("workflow_versions", "definition", "workflow_person_bindings"),
    *_moves("workflow_activations", "activated_by", "owner_user_id"),
    *_moves("workflow_approvals", "assignee_user_id", "decided_by_user_id"),
    *_moves("workflow_consents", "revoked_by"),
    *_moves("workflow_deputies", "granted_by"),
    *_moves("workflow_job_grants", "granted_by"),
    *_keeps("workflow_job_grants", "user_id", SERVICE_ACCOUNT_REF, "service_account_id"),
    *_moves("workflow_deputy_events", "deputy_user_id"),
    *_moves("workflow_human_tasks", "answered_by_user_id", "assignee_user_id", "escalated_to_user_id"),
    *_moves("workflow_invocations", "credential_subject_user_id"),
    *_moves("workflow_receipt_events", "actor_user_id"),
    *_moves("workflow_runs", "initiator_user_id", "owner_user_id"),
    *_moves("workflow_triggers", "armed_by"),
)

_OPERATIONS_REFS: tuple[Ref, ...] = (
    *_labels("claude_md_template", "updated_by"),
    *_labels("welcome_template", "updated_by"),
    *_labels("news_template", "created_by", "published_by"),
    *_moves("instance_templates", "updated_by"),
    *_moves("setup_banner", "updated_by"),
    *_moves("script_registry", "owner"),
    *_moves("process_restart_requests", "requested_by"),
    *_moves("daily_budget_topups", "granted_by_user_id"),
    *_moves("fast_path_decisions", "user_id"),
    *_not_refs("jobs", "leased_by"),
    *_moves("llm_calls", "user_id"),
    *_moves("llm_usage", "caller_user_id", "user_id"),
    *_moves("monitoring_sets", "owner_user_id"),
    *_moves("monitoring_selections", "user_id"),
    *_moves("monitoring_evaluations", "requested_by"),
    *_moves("monitoring_finding_states", "user_id"),
    *_moves("monitoring_delivery_receipts", "user_id"),
    *_moves("otlp_inbox", "user_id"),
    *_moves("otlp_rejected_token_minutes", "user_id"),
    *_moves("telemetry_batches", "owner_user_id"),
    *_moves("ui_preview_feedback", "user_id"),
    *_moves("usage_events", "user_id"),
    *_moves("web_events", "user_id"),
    *_moves("usage_session_summary", "user_id"),
    *_moves("usage_turn_days", "user_id"),
    *_moves("usage_turns", "user_id"),
    *_keeps("usage_activity_rows", "user_id", USAGE_DAYS_DERIVED, "user_id"),
    *_keeps("usage_activity_days", "user_id", USAGE_DAYS_DERIVED, "user_id"),
    *_keeps("usage_activity_day_sessions", "user_id", USAGE_DAYS_DERIVED, "user_id"),
    *_keeps("usage_session_days", "user_id", USAGE_DAYS_DERIVED, "user_id"),
    *_not_refs("product_events", "actor_kind", "email_domain", "crm_account_id", "person_id"),
)

_PEOPLE_REFS: tuple[Ref, ...] = (
    _principal("capabilities", "holder_id", "holder_kind", "person"),
    _principal("capability_evidence", "holder_id", "holder_kind", "person"),
    _principal("capability_evidence_asks", "holder_id", "holder_kind", "person"),
    *_not_refs("directory_absences", "person_id"),
    *_not_refs("directory_admin_edits", "person_id"),
    *_moves("directory_admin_edits", "set_by"),
    *_labels("directory_changes", "email"),
    *_keeps("directory_corrections", "email", DIRECTORY_KEY, "about_email"),
    *_moves("directory_corrections", "confirmed_by", "decided_by"),
    *_not_refs("directory_identities", "person_id"),
    *_keeps("directory_identities", "email", DIRECTORY_KEY, "value"),
    *_moves("directory_imports", "applied_by", "created_by"),
    *_keeps("directory_people", "email", IMPORT_OWNED, "primary_email"),
    *_not_refs("directory_photos", "person_id"),
    *_not_refs("directory_scim_resources", "person_id"),
    *_keeps("directory_source_rows", "email", IMPORT_OWNED, "email"),
    *_not_refs("directory_source_rows", "person_id"),
    *_keeps("directory_sync_rows", "email", IMPORT_OWNED, "email", "manager_email"),
    *_not_refs("directory_sync_rows", "person_id"),
    *_keeps("directory_unmatched", "email", IMPORT_OWNED, "email"),
    *_not_refs("directory_unmatched", "person_id"),
    *_moves("unit_groups", "created_by"),
)

_POLYMORPHIC_REFS: tuple[Ref, ...] = (
    _handler("notifications", "target_id", "notification_targets"),
    *_not_refs("access_usage", "credential_id"),
    *_not_refs("agent_credentials", "binding_ref"),
    *_not_refs("agent_job_deliveries", "destination_id"),
    *_not_refs("agent_runs", "trigger_ref"),
    *_not_refs("agent_scope", "item_id"),
    *_not_refs("artifact_asset_refs", "holder_id"),
    *_not_refs("cant_answer_reports", "destination_id", "session_id"),
    *_not_refs("chat_channel_scope_items", "declared_resource_id", "resource_id"),
    *_not_refs("corrections", "subject_id"),
    *_not_refs("improvement_proposals", "target_id"),
    *_not_refs("brain_test_held", "target_id"),
    *_not_refs("issue_responder_moves", "to_responder_id"),
    *_not_refs("issue_triage", "responder_id"),
    *_not_refs("knowledge_imports", "account_id"),
    *_not_refs("knowledge_repository_leases", "holder_ref"),
    *_not_refs("memory_item_links", "target_ref"),
    *_not_refs("memory_items", "source_ref"),
    *_not_refs("resource_grants", "resource_id"),
    *_not_refs("resource_source_tags", "resource_id"),
    *_not_refs("semantic_feedback", "resolution_ref"),
    *_not_refs("share_requests", "resource_id"),
    *_not_refs("sp_content_dependencies", "subject_id"),
    *_not_refs("user_stack_subscriptions", "resource_id"),
)

REFS: tuple[Ref, ...] = (
    *_ACCOUNT_REFS,
    *_ACCESS_REFS,
    *_CHAT_REFS,
    *_AGENT_REFS,
    *_ARTIFACT_REFS,
    *_KNOWLEDGE_REFS,
    *_ISSUE_REFS,
    *_WALLET_REFS,
    *_WORKFLOW_REFS,
    *_OPERATIONS_REFS,
    *_PEOPLE_REFS,
    *_POLYMORPHIC_REFS,
)


def _replace_email(value: Any, old: str, new: str) -> Any:
    return new if isinstance(value, str) and normalize_email(value) == old else value


def names_person(definition: Any, address: str) -> bool:
    if not isinstance(definition, dict):
        return False
    entries = [*(definition.get("bindings") or {}).values(), *(definition.get("consents") or [])]
    return any(
        isinstance(entry, dict) and isinstance(entry.get("person"), str) and normalize_email(entry["person"]) == address
        for entry in entries
    )


def connection_owner(config: Any) -> str | None:
    try:
        parsed = json.loads(config)
    except (TypeError, ValueError):
        return None
    owner = parsed.get("user_email") if isinstance(parsed, dict) else None
    return normalize_email(owner) if isinstance(owner, str) else None


def _agent_exchange_allowed_emails(conn: Connection, old: str, new: str) -> tuple[int, int]:
    old_key, new_key = normalize_email(old), normalize_email(new)
    rows = conn.execute(
        sa.text(
            "SELECT owner_user_id, allowed_emails FROM agent_exchange_policies "
            "WHERE allowed_emails @> CAST(:needle AS jsonb) FOR UPDATE"
        ),
        {"needle": json.dumps([old_key])},
    ).all()
    for row in rows:
        emails = sorted({_replace_email(str(e), old_key, new_key) for e in row.allowed_emails})
        conn.execute(
            sa.text("UPDATE agent_exchange_policies SET allowed_emails = CAST(:e AS jsonb) WHERE owner_user_id = :o"),
            {"e": json.dumps(emails), "o": row.owner_user_id},
        )
    return len(rows), 0


def _workflow_person_bindings(conn: Connection, old: str, new: str) -> tuple[int, int]:
    return rebind_workflow_persons(conn, old, new, None)


def rebind_workflow_persons(conn: Connection, old: str, new: str, artifact_ids: list[str] | None) -> tuple[int, int]:
    old_key, new_key = normalize_email(old), normalize_email(new)
    rows = conn.execute(
        sa.text(
            "SELECT artifact_id, version_number, definition FROM workflow_versions "
            "WHERE strpos(lower(CAST(definition AS text)), :needle) > 0 "
            "AND (CAST(:only AS text[]) IS NULL OR artifact_id = ANY(CAST(:only AS text[]))) FOR UPDATE"
        ),
        {"needle": old_key, "only": artifact_ids},
    ).all()
    changed = 0
    for row in rows:
        definition = row.definition
        bindings = definition.get("bindings") if isinstance(definition, dict) else None
        consents = definition.get("consents") if isinstance(definition, dict) else None
        touched = False
        for entry in (bindings or {}).values():
            if isinstance(entry, dict) and "person" in entry:
                replaced = _replace_email(entry["person"], old_key, new_key)
                touched |= replaced != entry["person"]
                entry["person"] = replaced
        for consent in consents or []:
            if isinstance(consent, dict) and "person" in consent:
                replaced = _replace_email(consent["person"], old_key, new_key)
                touched |= replaced != consent["person"]
                consent["person"] = replaced
        if touched:
            conn.execute(
                sa.text(
                    "UPDATE workflow_versions SET definition = CAST(:d AS jsonb) "
                    "WHERE artifact_id = :a AND version_number = :n"
                ),
                {"d": json.dumps(definition), "a": row.artifact_id, "n": row.version_number},
            )
            changed += 1
    return changed, 0


def _source_connection_user_email(conn: Connection, old: str, new: str) -> tuple[int, int]:
    old_key, new_key = normalize_email(old), normalize_email(new)
    rows = conn.execute(
        sa.text("SELECT id, config FROM source_connections WHERE strpos(lower(config), :needle) > 0 FOR UPDATE"),
        {"needle": old_key},
    ).all()
    changed = 0
    for row in rows:
        try:
            config = json.loads(row.config)
        except (TypeError, ValueError):
            continue
        owner = config.get("user_email") if isinstance(config, dict) else None
        if not isinstance(owner, str) or normalize_email(owner) != old_key:
            continue
        config["user_email"] = new_key
        conn.execute(
            sa.text("UPDATE source_connections SET config = :c WHERE id = :id"),
            {"c": json.dumps(config), "id": row.id},
        )
        changed += 1
    return changed, 0


def guarded_update(conn: Connection, sql: str, params: dict[str, Any], *, attempts: int = 1) -> int:
    for _attempt in range(attempts):
        try:
            with conn.begin_nested():
                return int(conn.execute(sa.text(sql), params).rowcount or 0)
        except IntegrityError as error:
            if not is_conflict(error):
                raise
    return 0


def _swap_ids(values: Any, old: str, new: str) -> Any:
    if not isinstance(values, list):
        return values
    swapped: list[Any] = []
    for value in values:
        replaced = new if value == old else value
        if replaced not in swapped:
            swapped.append(replaced)
    return swapped


def _chat_mentioned_user_ids(conn: Connection, old: str, new: str) -> tuple[int, int]:
    rows = conn.execute(
        sa.text(
            "SELECT id, mentioned_user_ids FROM chat_channel_messages "
            "WHERE mentioned_user_ids @> CAST(:needle AS jsonb) FOR UPDATE"
        ),
        {"needle": json.dumps([old])},
    ).all()
    for row in rows:
        conn.execute(
            sa.text("UPDATE chat_channel_messages SET mentioned_user_ids = CAST(:m AS jsonb) WHERE id = :id"),
            {"m": json.dumps(_swap_ids(row.mentioned_user_ids, old, new)), "id": row.id},
        )
    return len(rows), 0


_WALLET_NOTICE_UPDATE = (
    "UPDATE wallet_notices SET recipients = CAST(:r AS jsonb), delivered_to = CAST(:d AS jsonb), "
    "emailed_to = CAST(:e AS jsonb), dedupe_key = :k WHERE id = :id"
)


def _wallet_dedupe_candidate(kind: str, key: str, old: str, new: str) -> str | None:
    prefix = f"{kind}:{old}:"
    return f"{kind}:{new}:{key[len(prefix) :]}" if key.startswith(prefix) else None


def _wallet_notice_recipients(conn: Connection, old: str, new: str) -> tuple[int, int]:
    rows = conn.execute(
        sa.text(
            "SELECT id, kind, dedupe_key, recipients, delivered_to, emailed_to FROM wallet_notices "
            "WHERE (jsonb_typeof(recipients) = 'object' AND recipients->>'user_id' = :old) "
            "OR recipients @> CAST(:needle AS jsonb) OR delivered_to @> CAST(:needle AS jsonb) "
            "OR emailed_to @> CAST(:needle AS jsonb) FOR UPDATE"
        ),
        {"old": old, "needle": json.dumps([old])},
    ).all()
    for row in rows:
        recipients = row.recipients
        if isinstance(recipients, dict) and recipients.get("user_id") == old:
            recipients = {**recipients, "user_id": new}
        elif isinstance(recipients, list):
            recipients = _swap_ids(recipients, old, new)
        params = {
            "r": json.dumps(recipients),
            "d": json.dumps(_swap_ids(row.delivered_to, old, new)),
            "e": json.dumps(_swap_ids(row.emailed_to, old, new)),
            "id": row.id,
        }
        candidate = _wallet_dedupe_candidate(row.kind, row.dedupe_key, old, new)
        if candidate and guarded_update(
            conn,
            f"{_WALLET_NOTICE_UPDATE} AND NOT EXISTS (SELECT 1 FROM wallet_notices w WHERE w.dedupe_key = :k)",
            {**params, "k": candidate},
        ):
            continue
        conn.execute(sa.text(_WALLET_NOTICE_UPDATE), {**params, "k": row.dedupe_key})
    return len(rows), 0


def _chat_shared_reads_owners(conn: Connection, old: str, new: str) -> tuple[int, int]:
    rows = conn.execute(
        sa.text(
            "SELECT id, shared_reads FROM chat_sessions "
            "WHERE jsonb_typeof(shared_reads) = 'object' AND shared_reads ? CAST(:old AS text) FOR UPDATE"
        ),
        {"old": old},
    ).all()
    for row in rows:
        reads = dict(row.shared_reads)
        paths = {str(path) for path in (reads.pop(old, None) or []) + (reads.get(new) or [])}
        reads[new] = sorted(paths)
        conn.execute(
            sa.text("UPDATE chat_sessions SET shared_reads = CAST(:r AS jsonb) WHERE id = :id"),
            {"r": json.dumps(reads), "id": row.id},
        )
    return len(rows), 0


def _scope_for(value: Any, old: str, new: str) -> Any:
    if not isinstance(value, str):
        return value
    try:
        scope = Scope.parse(value)
    except ValueError:
        return value
    if scope.kind not in (KIND_USER, KIND_AGENT_USER) or scope.user_id != old:
        return value
    return str(replace(scope, user_id=new))


def _scope_needles(old: str) -> dict[str, Any]:
    suffix = f"/user:{old}"
    return {"plain": f"user:{old}", "suffix": suffix, "n": len(suffix)}


def _memory_revision_scope(conn: Connection, old: str, new: str) -> tuple[int, int]:
    rows = conn.execute(
        sa.text(
            "SELECT id, scope FROM memory_item_revisions WHERE (scope = :plain "
            "OR (scope LIKE 'agent:%' AND right(scope, :n) = :suffix)) "
            f"AND {visible_sql('memory_item_revisions')} FOR UPDATE"
        ),
        with_run(_scope_needles(old)),
    ).all()
    changed = 0
    for row in rows:
        scope = _scope_for(row.scope, old, new)
        if scope == row.scope:
            continue
        conn.execute(
            sa.text("UPDATE memory_item_revisions SET scope = :scope WHERE id = :id"), {"scope": scope, "id": row.id}
        )
        changed += 1
    return changed, 0


def _memory_placement_scope(conn: Connection, old: str, new: str) -> tuple[int, int]:
    rows = conn.execute(
        sa.text(
            "SELECT signal_id, scope FROM memory_signal_placements WHERE (scope = :plain "
            "OR (scope LIKE 'agent:%' AND right(scope, :n) = :suffix)) "
            f"AND {visible_sql('memory_signal_placements')} FOR UPDATE"
        ),
        with_run(_scope_needles(old)),
    ).all()
    changed = 0
    for row in rows:
        scope = _scope_for(row.scope, old, new)
        if scope == row.scope:
            continue
        conn.execute(
            sa.text("UPDATE memory_signal_placements SET scope = :scope WHERE signal_id = :id"),
            {"scope": scope, "id": row.signal_id},
        )
        changed += 1
    return changed, 0


def _improvement_proposal_scope(conn: Connection, old: str, new: str) -> tuple[int, int]:
    rows = conn.execute(
        sa.text(
            "SELECT id, payload->>'scope' AS scope FROM improvement_proposals "
            "WHERE jsonb_typeof(payload) = 'object' AND (payload->>'scope' = :plain "
            "OR (payload->>'scope' LIKE 'agent:%' AND right(payload->>'scope', :n) = :suffix)) "
            f"AND {visible_sql('improvement_proposals')} FOR UPDATE"
        ),
        with_run(_scope_needles(old)),
    ).all()
    changed = 0
    for row in rows:
        scope = _scope_for(row.scope, old, new)
        if scope == row.scope:
            continue
        conn.execute(
            sa.text(
                "UPDATE improvement_proposals SET payload = jsonb_set(payload, '{scope}', to_jsonb(CAST(:scope AS text))) "
                "WHERE id = :id"
            ),
            {"scope": scope, "id": row.id},
        )
        changed += 1
    return changed, 0


def _artifact_user_ends(conn: Connection, old: str, new: str) -> tuple[int, int]:
    params = {"old": old, "new": new}
    following = "SELECT 1 FROM artifact_user_grants g WHERE g.artifact_id = e.artifact_id AND g.user_id = :new"
    conn.execute(
        sa.text(
            "DELETE FROM artifact_access_ends s WHERE s.target_kind = 'user' AND s.target_id = :new "
            "AND EXISTS (SELECT 1 FROM artifact_access_ends e WHERE e.artifact_id = s.artifact_id "
            f"AND e.target_kind = 'user' AND e.target_id = :old AND NOT EXISTS ({following}))"
        ),
        params,
    )
    moved = guarded_update(
        conn,
        "UPDATE artifact_access_ends e SET target_id = :new WHERE e.target_kind = 'user' AND e.target_id = :old "
        f"AND NOT EXISTS ({following})",
        params,
        attempts=2,
    )
    kept = conn.execute(
        sa.text("SELECT count(*) FROM artifact_access_ends WHERE target_id = :old"), {"old": old}
    ).scalar()
    return moved, int(kept or 0)


def _replace_segment(key: str, old: str, new: str) -> str:
    return ":".join(new if segment == old else segment for segment in key.split(":"))


def _notification_targets(conn: Connection, old: str, new: str) -> tuple[int, int]:
    rows = conn.execute(
        sa.text(
            "SELECT id, user_id, event_key, resolved_at FROM notifications WHERE target_type = 'user' "
            "AND target_id = :old "
            "ORDER BY id FOR UPDATE"
        ),
        {"old": old},
    ).all()
    moved = 0
    for row in rows:
        key = _replace_segment(row.event_key, old, new)
        owner = new if row.user_id == old else row.user_id
        already_there = conn.execute(
            sa.text(
                "SELECT 1 FROM notifications WHERE user_id = :owner AND event_key = :key AND id <> :id "
                "AND resolved_at IS NULL"
            ),
            {"owner": owner, "key": key, "id": row.id},
        ).first()
        if already_there is not None:
            if row.resolved_at is None:
                conn.execute(
                    sa.text("UPDATE notifications SET resolved_at = now(), resolution = :reason WHERE id = :id"),
                    {"id": row.id, "reason": NOTIFICATION_MERGED},
                )
            continue
        moved += guarded_update(
            conn,
            "UPDATE notifications SET target_id = :new, event_key = :key WHERE id = :id",
            {"new": new, "key": key, "id": row.id},
        )
    kept = conn.execute(sa.text("SELECT count(*) FROM notifications WHERE target_id = :old"), {"old": old}).scalar()
    return moved, int(kept or 0)


def _client_identity_emails(conn: Connection, old: str, new: str) -> tuple[int, int]:
    params = {"old": normalize_email(old), "new": normalize_email(new)}
    moved = guarded_update(
        conn,
        "UPDATE client_identities c SET value = :new WHERE c.kind = 'email' AND c.value = :old AND NOT EXISTS "
        "(SELECT 1 FROM client_identities d WHERE d.kind = 'email' AND d.value = :new)",
        params,
        attempts=2,
    )
    kept = conn.execute(sa.text("SELECT count(*) FROM client_identities WHERE value = :old"), params).scalar()
    return moved, int(kept or 0)


def _artifact_comment_reactions(conn: Connection, old: str, new: str) -> tuple[int, int]:
    params = {"old": old, "new": new}
    dropped = conn.execute(
        sa.text(
            "DELETE FROM artifact_comment_reactions o WHERE o.user_id = :old AND EXISTS "
            "(SELECT 1 FROM artifact_comment_reactions n WHERE n.target_id = o.target_id AND n.user_id = :new)"
        ),
        params,
    ).rowcount
    moved = conn.execute(
        sa.text("UPDATE artifact_comment_reactions SET user_id = :new WHERE user_id = :old"), params
    ).rowcount
    conn.execute(
        sa.text(
            "DELETE FROM artifact_comment_reactions r WHERE r.user_id = :new AND ("
            "(r.reply_id IS NULL AND EXISTS (SELECT 1 FROM artifact_comment_threads t "
            "WHERE t.id = r.thread_id AND t.author_user_id IN (:old, :new))) "
            "OR EXISTS (SELECT 1 FROM artifact_comment_replies p "
            "WHERE p.id = r.reply_id AND p.author_user_id IN (:old, :new)))"
        ),
        params,
    )
    return int(moved or 0) + int(dropped or 0), 0


def _artifact_authorship(conn: Connection, old: str, new: str) -> tuple[int, int]:
    from src.artifacts.service import ArtifactsService

    return ArtifactsService.reattribute_merged_author(conn, old, new), 0


HANDLERS: dict[str, Callable[[Connection, str, str], tuple[int, int]]] = {
    "agent_exchange_allowed_emails": _agent_exchange_allowed_emails,
    "workflow_person_bindings": _workflow_person_bindings,
    "source_connection_user_email": _source_connection_user_email,
    "chat_mentioned_user_ids": _chat_mentioned_user_ids,
    "wallet_notice_recipients": _wallet_notice_recipients,
    "chat_shared_reads_owners": _chat_shared_reads_owners,
    "artifact_authorship": _artifact_authorship,
    "artifact_comment_reactions": _artifact_comment_reactions,
    "memory_revision_scope": _memory_revision_scope,
    "improvement_proposal_scope": _improvement_proposal_scope,
    "memory_placement_scope": _memory_placement_scope,
    "artifact_user_ends": _artifact_user_ends,
    "notification_targets": _notification_targets,
    "client_identity_emails": _client_identity_emails,
}


def _is_email_ref(ref: Ref) -> bool:
    return ref.kind == "email" or ref.handler in EMAIL_HANDLERS


def id_refs(conn: Connection) -> list[Ref]:
    classified = {(ref.table, ref.column) for ref in REFS}
    defaults = [
        Ref(table, column, "user_id", "move")
        for table, column in fk_user_id_columns(conn)
        if (table, column) not in classified
    ]
    listed = [ref for ref in REFS if ref.is_user_reference and not _is_email_ref(ref)]
    return sorted(defaults + listed, key=lambda ref: (ref.table, ref.column))


def email_live_refs() -> list[Ref]:
    return [ref for ref in REFS if _is_email_ref(ref) and ref.policy == "move"]
