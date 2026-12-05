from __future__ import annotations

from dataclasses import dataclass

AREAS: tuple[str, ...] = (
    "Knowledge",
    "Memory",
    "Data",
    "Apps",
    "Agents and workflows",
    "Conversations",
    "Artifacts",
    "Connections",
    "Other",
    "Maintenance",
)

OTHER = "Other"


@dataclass(frozen=True)
class RowInfo:
    label: str
    area: str


def _rows(area: str, **labels: str) -> dict[str, RowInfo]:
    return {name.replace("_", "-"): RowInfo(label, area) for name, label in labels.items()}


CATALOG: dict[str, RowInfo] = {
    **_rows(
        "Data",
        data_refresh="Data refresh",
        bq_metadata_refresh="BigQuery metadata refresh",
        semantic_sources_refresh="Semantic source sync",
        semantic_auto_draft_sweep="Semantic layer drafts",
        certified_queries_check="Certified query checks",
        initial_workspace="Initial workspace sync",
    ),
    **_rows(
        "Knowledge",
        knowledge_packaging="Knowledge packaging",
        knowledge_digests="Knowledge digests",
        knowledge_repository_relabel_sweep="Knowledge repository relabel sweep",
        corpus_chunks_embed="Collection embedding backfill",
        graph_record_reconcile="Knowledge graph record reconcile",
        marketplaces="Marketplace sync",
        store_lint_audit="Store lint audit",
    ),
    **_rows(
        "Memory",
        corporate_memory_improve="Memory improvement",
        corporate_memory_check="Memory checks",
        corporate_memory_recheck="Memory rechecks",
        memory_question_asks="Memory questions to people",
    ),
    **_rows(
        "Conversations",
        session_collector="Session collection",
        session_facets="Session analysis",
        session_sensitivity_rate="Session sensitivity rating",
        session_topics_assign="Conversation topics",
        session_topic_findings="Conversation topic findings",
        session_failure_issues="Failed session reports",
        conversation_export="Conversation export",
        product_events_flush="Product events flush",
        product_events_prune="Product events prune",
        product_events_unfinished_turns="Unfinished turn events",
    ),
    **_rows(
        "Agents and workflows",
        agent_job_deliveries="Agent job deliveries",
        agent_job_sweep="Agent job sweep",
        agent_notify_sweep="Agent notifications",
        agent_task_sweep="Agent tasks",
        personal_agent_sweep="Personal agent sweep",
        new_agent_cleanup="Unused new agents cleanup",
        workflow_sweep="Workflow schedules and checks",
        workflow_event_deliveries="Workflow event deliveries",
        monitoring_sweep="Monitoring sweep",
        script_runner="Scheduled scripts",
        voice_call_sweep="Voice call sweep",
        computers_idle_sweep="Agent computers idle sweep",
        capability_evidence="Capability evidence",
        render_sweep="Render sweep",
    ),
    **_rows(
        "Apps",
        data_app_idle_reaper="Idle app stop",
        data_app_tables_compact="App table compaction",
        data_app_credential_rotate="App credential rotation",
        data_app_trash_cleanup="App trash cleanup",
        data_app_jobs_due="App job schedules",
        data_app_autoscaling="App autoscaling",
    ),
    **_rows(
        "Artifacts",
        artifacts_gc="Artifact cleanup",
        artifact_event_sequence="Artifact event sequence",
        artifact_follow_maintenance="Artifact follow upkeep",
        artifact_thumbs_fill="Artifact thumbnails",
        artifact_visits_close="Artifact visits",
        artifacts_access_ends="Artifact access ends",
        artifacts_expiry_reminders="Artifact expiry reminders",
        artifacts_usage_telemetry_flush="Artifact usage flush",
        artifacts_usage_daily="Artifact daily usage",
    ),
    **_rows(
        "Connections",
        jira_org_refresh="Jira organizations refresh",
        jira_sla_poll="Jira SLA poll",
        jira_consistency_check="Jira consistency check",
        sharepoint_acl="SharePoint permissions sync",
        sharepoint_crawl_watch="SharePoint crawl watch",
        sharepoint_origin_classify="SharePoint origin classification",
        sharepoint_subscriptions_renew="SharePoint subscription renewal",
        sp_freshness_dispatch="SharePoint freshness checks",
        extraction_run_due="SharePoint extraction schedules",
        document_source_sync="Document source sync",
        support_sync="Support sync",
        support_pull="Support pull",
        issue_connector_maintenance="Issue connector upkeep",
        issue_triage_sweep="Issue triage",
        wallet_catalog_sync="Wallet catalog sync",
        wallet_reconcile="Wallet reconciliation",
        telemetry_identity_watch="Telemetry identity watch",
        directory_sweep="Directory sweep",
    ),
    **_rows(
        "Maintenance",
        health_check="Health check",
        audit_prune="Audit log prune",
        retention_prune="Retention prune",
        jobs_prune="Job history prune",
        usage_turn_days_check="Usage turn rollup check",
        usage_days_apply="Usage day tables update",
        usage_days_build="Usage day tables build",
        usage_days_check="Usage day tables check",
        usage_prune="Usage telemetry prune",
        store_blocked_purge="Blocked bundle purge",
        store_reap_stuck_reviews="Stuck review cleanup",
        ducklake_maintenance="DuckLake maintenance",
        push_maintenance="Push upkeep",
        push_inbox_drain="Inbox push notifications",
        ops_export="Operations export",
        service_account_token_expiry="Service account token expiry",
        service_problem_posts="Service problem posts",
        admin_queue_notifications="Admin queue notifications",
        activity_prewarm="Activity cache prewarm",
    ),
    "agents:run-due": RowInfo("Agent schedules", "Agents and workflows"),
    "session-processor:usage": RowInfo("Session usage processor", "Conversations"),
    "session-processor:facets": RowInfo("Session facets processor", "Conversations"),
}

ENQUEUED_BY_ROUTE: frozenset[str] = frozenset({"knowledge-packaging"})


def row_info(name: str) -> RowInfo:
    known = CATALOG.get(name)
    if known is not None:
        return known
    base = name.split(":", 1)[0]
    family = CATALOG.get(base)
    if family is not None:
        return RowInfo(f"{family.label} ({name.split(':', 1)[1]})", family.area)
    return RowInfo(name, OTHER)


def job_kind(name: str, kind: str | None) -> str | None:
    if kind:
        return kind
    return name if name in ENQUEUED_BY_ROUTE else None
