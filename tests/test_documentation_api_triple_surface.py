"""Triple-surface coverage check for the new ``/documentation/api`` cohort.

Project policy: every public ``/api/*`` (and ``/documentation/*``) endpoint
added going forward MUST be reachable via three surfaces:

  1. REST (HTTP)            — ``app.web.router``
  2. CLI (``agnes …``)      — ``cli/commands/…`` + ``cli/main.py`` registration
  3. MCP tool               — ``app.api.mcp_http`` (HTTP MCP server)

This locks the v0.68.0 cohort: a single endpoint, ``GET /documentation/api``,
landed with a matching ``agnes docs api`` CLI subcommand AND a matching
``documentation_api`` MCP tool. The intent isn't a full retroactive sweep
(pre-existing endpoints stay as-is) — it's a forward-only ratchet so the
new floor never erodes.

When you add another endpoint that ought to live on all three surfaces,
extend ``_COHORT`` below and the test fails until the CLI/MCP entries land.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

# Endpoints that must have all three surfaces. Forward-only — add new
# entries when they land, do NOT retroactively backfill old endpoints
# (the policy is a ratchet, not a sweep). Tuple of (cli_cmd, mcp_tool).
_COHORT: dict[str, tuple[str, str]] = {
    "/api/admin/brain-score/sets": ("brain-score sets list", "brain_score_sets_list"),
    "/api/admin/brain-score/runs/{run_id}": ("brain-score runs show", "brain_score_run_show"),
    "/api/admin/brain-score/compare": ("brain-score compare", "brain_score_compare"),
    "/api/brain/overview": ("brain overview", "brain_overview"),
    "/api/v1/monitoring/sets": ("monitoring sets list", "monitoring_sets"),
    "/api/v1/agent-flags": ("agent flag list", "flags_list"),
    "/api/v1/agent-flags/{flag_id}": ("agent flag show", "flag_get"),
    "/api/brain-pages/read": ("memory page", "brain_page"),
    "/api/v1/monitoring/sets/{set_id}": ("monitoring sets show", "monitoring_set_get"),
    "/api/v1/monitoring/sets/{set_id}/indicators": ("monitoring indicators add", "monitoring_indicator_save"),
    "/api/v1/monitoring/sets/{set_id}/indicators/{indicator_id}": (
        "monitoring indicators update",
        "monitoring_indicator_save",
    ),
    "/api/v1/monitoring/indicators/{indicator_id}": ("monitoring indicators remove", "monitoring_indicator_delete"),
    "/api/v1/monitoring/selection": ("monitoring selection", "monitoring_selection"),
    "/api/v1/monitoring/brief": ("monitoring brief", "monitoring_brief"),
    "/api/v1/monitoring/sets/{set_id}/evaluate": ("monitoring evaluate", "monitoring_evaluate"),
    "/api/v1/monitoring/evaluations/{evaluation_id}": ("monitoring evaluation", "monitoring_evaluation"),
    "/api/v1/monitoring/findings": ("monitoring findings list", "monitoring_findings"),
    "/api/v1/monitoring/findings/{finding_id}/acknowledge": (
        "monitoring findings acknowledge",
        "monitoring_acknowledge",
    ),
    "/api/v1/monitoring/findings/{finding_id}/snooze": ("monitoring findings snooze", "monitoring_snooze"),
    "/api/v1/monitoring/deliveries": ("monitoring findings delivered", "monitoring_delivered"),
    # The user guide shipped with the instance (app/user_docs/). The MCP half
    # is the point: it is how the chat agent answers "how do I…?" from the
    # same pages a person reads at /documentation.
    "/api/documentation": ("docs list", "documentation_search"),
    "/api/documentation/api-reference": ("docs api", "documentation_api"),
    "/api/documentation/{slug}": ("docs show", "documentation_get"),
    "/api/render-jobs": ("render", "artifact_render"),
    "/api/render-jobs/{job_id}": ("render", "artifact_render"),
    "/api/render-jobs/{job_id}/screenshots/{idx}": ("render", "artifact_render"),
    "/api/directory/person": ("directory person", "directory_person"),
    "/api/directory/unit": ("directory unit", "directory_unit"),
    "/api/admin/directory/sync": ("admin directory sync status", "admin_directory_sync_status"),
    "/api/admin/directory/sync/run": ("admin directory sync run", "admin_directory_sync_run"),
    "/api/directory/people": ("directory search", "directory_search"),
    "/api/directory/units": ("directory units", "directory_units"),
    "/api/directory/groups": ("directory groups", "directory_groups"),
    "/api/directory/groups/{group_id}": ("directory group", "directory_group"),
    "/api/directory/route": ("directory route", "directory_route"),
    "/api/directory/resolve": ("directory resolve", "directory_resolve"),
    "/api/directory/changes": ("directory changes", "directory_changes"),
    "/api/directory/reporting-lines": ("directory reporting-lines", "directory_reporting_lines"),
    "/api/directory/me/job-description": ("directory job-description show", "directory_job_description"),
    "/api/directory/corrections": ("directory correction", "directory_correction_report"),
    "/api/directory/corrections/{correction_id}/confirm": (
        "directory correction-confirm",
        "directory_correction_confirm",
    ),
    "/api/admin/directory/corrections": ("admin directory corrections", "admin_directory_corrections"),
    "/api/admin/directory/corrections/{correction_id}/decide": (
        "admin directory decide",
        "admin_directory_correction_decide",
    ),
    "/api/admin/directory/orphans": ("admin directory orphans", "admin_directory_orphans"),
    "/api/admin/directory/people/{person}": ("admin directory person set", "admin_directory_person_set"),
    "/api/admin/directory/people/{person}/edits/{field}": (
        "admin directory person release",
        "admin_directory_person_release",
    ),
    "/api/admin/directory/differences": ("admin directory differences", "admin_directory_differences"),
    "/api/admin/directory/unmatched": ("admin directory unmatched", "admin_directory_unmatched"),
    "/api/admin/directory/people/{person}/link": ("admin directory link", "admin_directory_link"),
    "/api/admin/directory/people/{person}/aliases": ("admin directory alias add", "admin_directory_alias_add"),
    "/api/admin/directory/people/{person}/aliases/{email}": (
        "admin directory alias remove",
        "admin_directory_alias_remove",
    ),
    "/api/admin/directory/departed": ("admin directory departed", "admin_directory_departed"),
    "/api/admin/directory/main-source": ("admin directory main-source show", "admin_directory_main_source"),
    "/api/admin/directory/main-source/preview": (
        "admin directory main-source preview",
        "admin_directory_main_source_preview",
    ),
    "/api/admin/directory/only-in-provider": ("admin directory only-in-provider", "admin_directory_only_in_provider"),
    "/api/admin/directory/provider-notices": ("admin directory provider-notices", "admin_directory_provider_notices"),
    "/api/admin/directory/sources": ("admin directory sources", "admin_directory_sources"),
    "/api/admin/directory/sources/{source}": ("admin directory remove-source", "admin_directory_source_remove"),
    "/api/admin/directory/sources/{source}/imports": ("admin directory import", "admin_directory_import_plan"),
    "/api/admin/directory/sources/{source}/absences": (
        "admin directory absences import",
        "admin_directory_absences_import",
    ),
    "/api/admin/directory/sources/{source}/imports/{import_id}": (
        "admin directory plan show",
        "admin_directory_import_get",
    ),
    "/api/admin/directory/sources/{source}/imports/{import_id}/apply": (
        "admin directory plan apply",
        "admin_directory_import_apply",
    ),
    "/api/admin/directory/sources/{source}/imports/{import_id}/revert": (
        "admin directory plan revert",
        "admin_directory_import_revert",
    ),
    "/api/me/memory/notes": ("memory notes add", "remember"),
    "/api/me/conversations/search": ("memory search-conversations", "past_conversations_search"),
    "/api/me/knowledge-repository/search": ("knowledge-repo search", "knowledge_repository_search"),
    "/api/me/knowledge-repository/files/{path}": ("knowledge-repo read", "knowledge_repository_read"),
    "/api/me/knowledge-repository/links": ("knowledge-repo links", "knowledge_repository_links"),
    "/api/v1/me/shared-knowledge": ("knowledge-repo shared", "shared_with_me"),
    "/api/v1/me/shared-knowledge/search": ("knowledge-repo shared search", "shared_knowledge_search"),
    "/api/v1/me/shared-knowledge/{owner}/files/{path}": ("knowledge-repo shared read", "shared_knowledge_read"),
    "/api/v1/me/knowledge-repository/shares": ("knowledge-repo shares", "my_shares"),
    "/api/v1/me/knowledge-repository/share-reads": ("knowledge-repo share-reads", "my_share_reads"),
    "/api/v1/me/knowledge-repository/shares/stop": ("knowledge-repo shares stop", "my_share_stop"),
    # The metric registry. Grandfathered until the MCP half existed: REST and
    # CLI have always been able to read a canonical metric definition, but no
    # agent surface could, so a chat sandbox without the `agnes` binary had to
    # guess at metric SQL or go without. `metrics_list`/`metric_get` close it,
    # so these two leave the baseline — same move `/api/library*` made once its
    # tools landed (see test_library_not_exempt_now_that_its_mcp_tools_exist).
    "/api/metrics": ("catalog", "metrics_list"),
    "/api/metrics/{metric_id}": ("catalog", "metric_get"),
    "/api/certification-requests": ("certification-request file", "certification_request_file"),
    "/api/certification-requests/suggestions": ("certification-request suggest", "certification_request_suggest"),
    "/api/admin/certification-requests": ("certification-request list", "certification_request_list"),
    "/api/cant-answer-reports": ("report cant-answer", "report_cant_answer"),
    "/api/admin/data-requests": ("admin data-request list", "data_request_list"),
    "/api/admin/issue-connectors": ("admin issue connector list", "issue_connector_list"),
    "/api/admin/issue-connectors/{connector_id}": ("admin issue connector show", "issue_connector_get"),
    "/api/admin/data-requests/{request_id}": ("admin data-request show", "data_request_get"),
    "/api/admin/data-requests/{request_id}/resolve": ("admin data-request resolve", "data_request_resolve"),
    "/api/admin/data-requests/{request_id}/start": ("admin data-request start", "data_request_start"),
    "/api/certified-queries": ("certified-query list", "certified_queries_list"),
    "/api/certified-queries/{query_id}": ("certified-query show", "certified_query_get"),
    "/api/certified-queries/{query_id}/run": ("certified-query run", "certified_query_run"),
    "/api/decisions": ("decision list", "decisions_list"),
    "/api/workflows": ("workflow create", "workflow_create"),
    "/api/workflow-approvals": ("workflow approvals", "workflow_approvals"),
    "/api/workflow-tasks": ("workflow tasks", "workflow_tasks"),
    "/api/workflows/dsl": ("workflow dsl", "workflow_dsl"),
    "/api/workflows/templates": ("workflow templates", "workflow_templates"),
    "/api/workflows/templates/{template_id}": ("workflow template", "workflow_template_get"),
    "/api/workflows/{artifact_id}/recipients-preview": ("workflow recipients", "workflow_recipients_preview"),
    "/api/workflows/validate": ("workflow validate", "workflow_validate"),
    "/api/workflows/{artifact_id}/edits/preview": ("workflow edit-preview", "workflow_edit_preview"),
    "/api/workflows/bpmn-drafts": ("workflow import-bpmn", "workflow_import_bpmn"),
    "/api/workflows/{artifact_id}": ("workflow show", "workflow_show"),
    "/api/workflows/{artifact_id}/versions": ("workflow update", "workflow_update"),
    "/api/workflows/{artifact_id}/versions/{version}/restore": ("workflow restore", "workflow_restore"),
    "/api/workflows/{artifact_id}/runs": ("workflow runs", "workflow_runs"),
    "/api/workflows/{artifact_id}/runs/summary": ("workflow runs-summary", "workflow_runs_summary"),
    "/api/workflows/{artifact_id}/test-runs": ("workflow test-run", "workflow_test_run"),
    "/api/workflows/{artifact_id}/form": ("workflow form show", "workflow_form"),
    "/api/workflows/{artifact_id}/form-runs": ("workflow form submit", "workflow_form_submit"),
    "/api/workflow-runs/{run_id}": ("workflow run-show", "workflow_run_show"),
    "/api/workflow-runs/{run_id}/cancel": ("workflow cancel", "workflow_cancel_run"),
    "/api/workflow-runs/{run_id}/rerun": ("workflow rerun", "workflow_rerun"),
    "/api/workflow-runs/{run_id}/invocations/{invocation_id}/reconcile": ("workflow reconcile", "workflow_reconcile"),
    "/api/workflows/{artifact_id}/readiness": ("workflow readiness", "workflow_readiness"),
    "/api/workflows/{artifact_id}/activation": ("workflow activate", "workflow_activate"),
    "/api/workflows/{artifact_id}/pause": ("workflow pause", "workflow_pause"),
    "/api/workflows/{artifact_id}/resume": ("workflow resume", "workflow_resume"),
    "/api/workflows/{artifact_id}/consents": ("workflow consent grant", "workflow_consent_grant"),
    "/api/workflows/{artifact_id}/consents/{consent_id}": ("workflow consent revoke", "workflow_consent_revoke"),
    "/api/workflows/{artifact_id}/consent-request": ("workflow consent asked", "workflow_consent_request"),
    "/api/workflows/{artifact_id}/consent-asks": ("workflow consent ask", "workflow_consent_ask"),
    "/api/workflows/{artifact_id}/deputies": ("workflow deputy list", "workflow_deputies"),
    "/api/workflows/{artifact_id}/deputies/{deputy_user_id}": ("workflow deputy add", "workflow_deputy_set"),
    "/api/workflows/{artifact_id}/handover": ("workflow handover", "workflow_handover"),
    "/api/workflows/{artifact_id}/job-grant": ("workflow grant-job", "workflow_grant_job"),
    "/api/decisions/{decision_id}": ("decision show", "decision_get"),
    "/api/decision-requests": ("decision-request file", "decision_request_file"),
    "/api/notifications": ("notifications list", "notifications_list"),
    "/api/notifications/unread-count": ("notifications count", "notifications_list"),
    "/api/notifications/{notification_id}/read": ("notifications read", "notification_mark_read"),
    "/api/notifications/read-all": ("notifications read", "notification_mark_read"),
    "/api/notifications/{notification_id}/unread": ("notifications unread", "notification_mark_unread"),
    # Ask Agnes in Artifacts, phase 1 (spec 2026-09-27): an agent's read
    # surface over one artifact's document text and its live-data query
    # results (Task 2 REST, Task 3 MCP, Task 4 CLI).
    "/api/artifacts/{artifact_id}/content": ("artifact read", "artifact_read"),
    "/api/artifacts/{artifact_id}/data/{name}": ("artifact query", "artifact_query"),
    "/api/artifacts/{artifact_id}/data/{name}/runs": ("artifact query", "artifact_query"),
    "/api/artifacts/{artifact_id}/data/{name}/runs/{run_key}": ("artifact query", "artifact_query"),
    # Node-graph node types with caller-scoped counts (TCRD-250): the head
    # of the Library's Knowledge tab, and an agent's way to learn which
    # types exist before spending a `graph_search` call. Joins its
    # search/neighbors/claims siblings on all three surfaces.
    "/api/v1/wallet/overview": ("admin wallet overview", "wallet_overview"),
    "/api/v1/wallet/finance/purchases": ("admin wallet purchases", "wallet_purchases"),
    "/api/v1/wallet/finance/purchases/{purchase_id}": ("admin wallet purchase", "wallet_purchase"),
    "/api/v1/wallet/finance/reconciliation": ("admin wallet reconciliation", "wallet_reconciliation"),
    "/api/v1/wallet/finance/ledger": ("admin wallet ledger", "wallet_ledger"),
    "/api/v1/wallet/finance/exposure": ("admin wallet exposure", "wallet_exposure"),
    "/api/v1/wallet/finance/mandates": ("admin wallet mandates", "wallet_mandates"),
    "/api/v1/wallet/finance/funding-users": ("admin wallet funding-users", "wallet_funding_users"),
    "/api/v1/wallet/finance/trend": ("admin wallet trend", "wallet_spend_trend"),
    "/api/v1/wallet/finance/top": ("admin wallet top", "wallet_top_spend"),
    "/api/v1/wallet/finance/agents": ("admin wallet agents", "wallet_agents"),
    "/api/v1/wallet/finance/mandates/{mandate_id}": ("admin wallet mandate show", "wallet_mandate"),
    "/api/v1/wallet/notices/{notice_id}": ("admin wallet notice show", "wallet_notice"),
    "/api/v1/wallet/finance/access": ("admin wallet access list", "wallet_access_overview"),
    "/api/v1/wallet/finance/access/usage": ("admin wallet access usage", "wallet_access_overview"),
    "/api/v1/wallet/purchases": ("wallet buy", "wallet_paid_fetch"),
    "/api/v1/wallet/status": ("wallet status", "wallet_status"),
    "/api/v1/wallet/funding": ("wallet funding", "wallet_funding"),
    "/api/v1/wallet/my/purchases": ("wallet purchases", "wallet_my_purchases"),
    "/api/v1/wallet/services": ("wallet discover", "wallet_discover"),
    "/api/admin/wallet/catalog": ("admin wallet catalog status", "wallet_catalog_status"),
    "/api/v1/wallet/access": ("wallet access list", "wallet_access_list"),
    "/api/v1/wallet/access/{access_id}/sharing": ("wallet access share", "wallet_access_share"),
    "/api/v1/wallet/access/{access_id}/usage": ("wallet access usage", "wallet_access_usage"),
    "/api/v1/sessions/{session_id}/files": ("agent files", "agent_session_files"),
    "/api/v1/sessions/{session_id}/files/download": ("agent file", "agent_session_file_download"),
    "/api/v1/sessions/{session_id}/files/link": ("agent file", "agent_session_file_download"),
    "/api/graph/type-map": ("facts type-map", "graph_type_map"),
    # Entity facets for the Library's filter menu (TCRD-250 piece 4). Same
    # three surfaces as its type-map sibling above.
    "/api/graph/facets": ("facts facets", "graph_facets"),
    # Reading one collection file's text (#1240). The endpoint's path is
    # browser-shaped — the Library's preview modal fetches it directly — but
    # its contract is now agent-facing: an agent shown a file it could not
    # open was the complaint that produced `collection_file_read` / `agnes
    # collections cat`. In the cohort rather than exempt so the structural
    # gate notices if either surface is ever removed. (Devin Review on #1240.)
    "/api/collections/{collection_id}/files/{file_id}/preview": ("collections cat", "collection_file_read"),
    # Unified knowledge search (K2, #797): one query across Collections
    # chunks + knowledge items + table catalog cards. CLI is the top-level
    # `agnes search` (callback-style single command, like `agnes pull`).
    "/api/knowledge/search": ("search", "knowledge_search"),
    # Stack discovery (issue #621). subscribe/unsubscribe paths are already
    # grandfathered; browse is the new triple-surface endpoint.
    "/api/stack/browse": ("stack browse", "stack_browse"),
    # Store thumbs up/down ratings (issue #398).
    "/api/store/entities/{entity_id}/rate": ("store rate", "store_rate"),
    # Owner-facing review-pipeline status (upload-friction feedback).
    "/api/store/entities/{entity_id}/status": ("store status", "store_status"),
    # Markdown-first skill publish (studio Skill Builder direct-publish flow,
    # issue #688). CLI: `store publish-md`. MCP: `store_publish_markdown`.
    "/api/store/entities/from-markdown": ("store publish-md", "store_publish_markdown"),
    # The editing half of the pair above. The builder authors a document and
    # the only edit surface took a replacement .zip, so the one thing the
    # builder wrote was the one thing nothing could change; reading it back
    # and writing it back are one feature and land on all three surfaces
    # together. (GET → `agnes store show-md` / `store_read_markdown`; PUT →
    # `agnes store edit-md` / `store_edit_markdown`.)
    "/api/store/entities/{entity_id}/markdown": ("store show-md", "store_read_markdown"),
    "/api/store/entities/{entity_id}/from-markdown": ("store edit-md", "store_edit_markdown"),
    # The composed sibling of from-markdown: same JSON-create shape, so it takes
    # the same three surfaces. The .zip upload path stays _EXEMPT (binary).
    "/api/store/entities/from-components": ("store compose", "store_compose_plugin"),
    "/api/content-systems": ("content-system list", "content_system_list"),
    "/api/content-systems/{ref}": ("content-system show", "content_system_get"),
    "/api/content-systems/check": ("content-system check", "content_system_check"),
    # Full agent/skill lifecycle parity — an agent can discover, inspect,
    # install/remove marketplace items and edit/delete its own store entities
    # over any of the three surfaces. Binary siblings (ZIP upload/replace,
    # photo, `store mine` bundle) stay CLI-only — see the grandfathered
    # /api/store/entities POST path and _EXEMPT reasoning patterns.
    "/api/marketplace/items": ("marketplace search", "marketplace_search"),
    "/api/marketplace/flea/{entity_id}/detail": ("marketplace detail", "marketplace_detail"),
    "/api/marketplace/curated/{marketplace_id}/{plugin_name}": ("marketplace detail", "marketplace_detail"),
    "/api/marketplace/curated/{marketplace_id}/{plugin_name}/install": ("marketplace add", "marketplace_add"),
    "/api/store/entities/{entity_id}/install": ("marketplace add", "marketplace_add"),
    # PUT (metadata edit) → store_update; DELETE → store_delete. One cohort
    # row per path — the MCP column names the edit tool; store_delete is
    # asserted in FOUNDATION_TOOL_NAMES / test_mcp_http's exact-set check.
    "/api/store/entities/{entity_id}": ("store update", "store_update"),
    # Collections — bring-your-files (Slice 2). The read surfaces are
    # triple-surface; the multipart-upload + file-mutation paths are _EXEMPT
    # below (binary upload has no MCP analogue).
    "/api/collections": ("collections list", "collections_list"),
    "/api/collections/{collection_id}": ("collections show", "collection_get"),
    "/api/collections/search": ("collections search", "collections_search"),
    # Collections re-ingest (status-honesty, spec 2026-07-08).
    "/api/collections/{collection_id}/files/{file_id}/reingest": ("collections reingest", "collections_reingest"),
    "/api/collections/{collection_id}/document-counts": ("collections document-counts", "collections_document_counts"),
    "/api/collections/{collection_id}/exhaustive-query": (
        "collections exhaustive-query",
        "collections_exhaustive_query",
    ),
    "/api/collections/{collection_id}/folder-reindex": ("collections reindex-folder", "collection_folder_reindex"),
    # Config-surface introspection (built-in marketplace spec Phase 1).
    "/api/admin/config-surface": ("admin config-surface", "admin_config_surface"),
    # Multi-project Keboola: named source-connections (#731).
    "/api/admin/source-connections": ("admin connection list", "admin_source_connections_list"),
    # Semantic-layer coverage: why a connected project's metrics are (or are
    # not) landing in metric_definitions.
    "/api/admin/semantic-layer/coverage": (
        "admin semantic keboola-import",
        "admin_semantic_layer_coverage",
    ),
    # Source-agnostic semantic-layer coverage (semantic-phase5, wave 1):
    # registered tables with NO valid semantic model at all, regardless of
    # source — distinct from the Keboola-only endpoint above.
    "/api/admin/semantic-coverage": ("admin semantic coverage tables", "admin_semantic_coverage"),
    "/api/admin/telemetry/ingest": ("admin telemetry ingest-status", "admin_telemetry_ingest_status"),
    "/api/admin/telemetry/identities": ("admin telemetry identities", "admin_telemetry_identities"),
    "/api/admin/telemetry/required": ("admin telemetry required", "admin_telemetry_required"),
    "/api/admin/telemetry/quiet": ("admin telemetry quiet", "admin_telemetry_quiet"),
    "/api/admin/telemetry/health": ("admin telemetry health", "admin_telemetry_health"),
    "/api/admin/cards/report": ("admin cards report", "admin_cards_report"),
    "/api/admin/telemetry/worker-load": ("admin telemetry worker-load", "admin_telemetry_worker_load"),
    "/api/me/telemetry": ("telemetry status", "telemetry_status"),
    "/api/admin/telemetry/identities/{identity_id}": ("admin telemetry assign", "admin_telemetry_identity_assign"),
    "/api/admin/telemetry/identities/{identity_id}/claims": (
        "admin telemetry claims",
        "admin_telemetry_identity_claims",
    ),
    # Cross-domain, cross-source completeness (F4.1) — deliberately a
    # DIFFERENT path from the Keboola-only report above, which it aggregates
    # rather than replaces. The tag/untag mutations are in the cohort, not
    # _EXEMPT: neither standing exemption (credential-provisioning writes,
    # security-posture diagnostics) covers an admin tagging a skill to a
    # source.
    "/api/admin/semantic-model/coverage": (
        "admin semantic coverage show",
        "semantic_model_coverage",
    ),
    "/api/admin/semantic-model/coverage/tags": (
        "admin semantic coverage tag",
        "semantic_model_coverage_tag",
    ),
    "/api/admin/semantic-model/coverage/tags/{tag_id}": (
        "admin semantic coverage untag",
        "semantic_model_coverage_untag",
    ),
    # Semantic-layer health roll-up (F4.2) — sync failures, disconnected
    # models, invalid documents, static document-quality checks, F4.1's
    # coverage counts, and F4.3's active mutes, in one read.
    "/api/admin/semantic-layer/health": ("admin semantic health", "semantic_layer_health"),
    "/api/admin/semantic-dataset-links": ("admin semantic link list", "semantic_dataset_links_list"),
    "/api/admin/semantic-dataset-links/unmapped": (
        "admin semantic link unmapped",
        "semantic_dataset_links_unmapped",
    ),
    # Muting a semantic-layer health check (F4.3) — "I know, it is deliberate".
    # Same reasoning as the tag/untag pair above for why the mutations are in
    # the cohort rather than _EXEMPT; and a mute an agent can create but not
    # SEE would be the silent disappearance the feature exists to prevent, so
    # the list is triple-surface too. One cohort row per PATH: the first row's
    # MCP column names the GET's tool, and the POST's `mute_semantic_check` is
    # asserted in FOUNDATION_TOOL_NAMES by tests/test_mcp_tool_parity.py (same
    # shape as the /api/store/entities/{entity_id} row above).
    "/api/admin/semantic-layer/mutes": ("admin semantic mutes", "semantic_mutes_list"),
    "/api/admin/semantic-layer/mutes/{mute_id}": ("admin semantic unmute", "unmute_semantic_check"),
    # Semantic-layer feedback (F4.5) — "that answer looked wrong". Submit is
    # open to any signed-in caller (and is the tool the chat agent offers when
    # it cannot ground an answer); the queue and resolve are admin. All three
    # are in the cohort rather than _EXEMPT: neither standing exemption
    # (credential-provisioning writes, security-posture diagnostics) covers a
    # bug report about a metric.
    "/api/semantic-feedback": ("semantic-model feedback submit", "flag_semantic_issue"),
    "/api/admin/semantic-feedback": ("admin semantic feedback list", "semantic_feedback_list"),
    "/api/admin/semantic-feedback/{feedback_id}/resolve": (
        "admin semantic feedback resolve",
        "semantic_feedback_resolve",
    ),
    # Open semantic-layer contract (Task 10/11/12) — public, resource-gated
    # export of one canonical Ossie document. `semantic_model_get` reads
    # this same endpoint (wraps its raw YAML text into a dict); `agnes
    # semantic-model export` is the CLI counterpart — an any-user command
    # since #1707 Block 6, because reading a document you are already
    # granted is not an admin operation.
    # Finding a model you can read (#1707 Block 6). This was _EXEMPT with the
    # reason "no dedicated CLI subcommand: `agnes admin semantic-model list`
    # covers interactive listing" — which was false for the caller who needs
    # it most: that endpoint is admin-only, so a non-admin analyst had an MCP
    # tool and a web page but no CLI at all. `agnes semantic-model search`
    # closes it against this same public, RBAC-filtered endpoint.
    "/api/semantic-models/search": ("semantic-model search", "semantic_model_search"),
    "/api/semantic-models/{slug}.yaml": ("semantic-model export", "semantic_model_get"),
    # Query-validation engine wiring (wave 3): validate SQL against the
    # caller's accessible semantic models before running it. CLI is the
    # non-admin `semantic-model` group (distinct from its sibling
    # `semantic-model validate`, which schema-checks a document, not a query).
    "/api/semantic-models/validate-query": ("semantic-model validate-query", "validate_semantic_query"),
    # Agent read-parity tools (wave 4) — typed context lookup + JSON Schema
    # introspection over the caller's accessible semantic models. Same RBAC
    # tier as search/export/validate-query.
    "/api/semantic-models/context": ("semantic-model context", "get_semantic_context"),
    "/api/semantic-models/schema": ("semantic-model schema", "get_semantic_schema"),
    # Chat-first authoring (spec 2026-08-24) — the one semantic-layer write
    # surface with outcome branching (admin → applied, non-admin → queued
    # for moderation).
    "/api/semantic-models/apply": ("semantic-model apply", "apply_semantic_model"),
    # Where documents are synced FROM (#1707). These three families were
    # _EXEMPT with the reason "no MCP analogue by design"; the owner reversed
    # that — neither standing exemption covers them, and an admin PAT is what
    # gates the tools exactly as it gates the endpoints.
    #
    # The old exemption's SECOND argument was not hand-waving and is not
    # dropped here: "a tool that can point this server at an arbitrary git
    # remote and trigger a fetch is a credential/config surface, not a read
    # tool". That was true, and it was true of REST and the CLI too — the
    # same two calls exfiltrated a server env var through git's credential
    # helper long before an MCP tool existed. It is answered at the
    # transport, where every caller passes: `src.semantic.transports.
    # validate_git_config` gates the URL scheme, the credential env var
    # (`is_semantic_git_token_env_allowed`) and the repository host
    # (`is_semantic_git_host_allowed`) before any egress, and the write
    # endpoints repeat it so an admin is refused at POST. See
    # tests/test_semantic_git_source_egress.py.
    #
    # One cohort row per PATH, so the MCP column names one tool per path and
    # the siblings (`semantic_source_add` on the POST,
    # `semantic_model_reattach`) are asserted in FOUNDATION_TOOL_NAMES by
    # tests/test_mcp_tool_parity.py — the same shape as the
    # /api/admin/semantic-layer/mutes rows above.
    "/api/admin/semantic-sources": ("admin semantic source list", "semantic_source_list"),
    "/api/admin/semantic-sources/{source_id}": ("admin semantic source rm", "semantic_source_remove"),
    "/api/admin/semantic-sources/{source_id}/sync": ("admin semantic source sync", "semantic_source_sync"),
    "/api/admin/semantic-sources/preview": ("admin semantic source preview", "semantic_source_preview"),
    # Taking a source-owned model off the sync path so it can be edited, and
    # handing it back.
    "/api/admin/semantic-models/{model_id}/detach": ("admin semantic detach", "semantic_model_detach"),
    "/api/admin/semantic-models/{model_id}/reattach": ("admin semantic reattach", "semantic_model_reattach"),
    # Which Data Package carries a model to non-admin readers.
    "/api/admin/semantic-models/{slug}/packages": (
        "admin semantic link-package",
        "semantic_model_link_package",
    ),
    "/api/admin/semantic-models/{slug}/packages/{package_id}": (
        "admin semantic unlink-package",
        "semantic_model_unlink_package",
    ),
    # Contributed-skill triple-surface (GET list + DELETE; POST contribute is _EXEMPT below).
    "/api/admin/contributed-skills": ("admin skill list", "list_contributed_skills"),
    "/api/admin/contributed-skills/{name}": ("admin skill delete", "delete_contributed_skill"),
    # Web chat slash-menu catalog (issue #780).
    "/api/chat/skills": ("chat skills", "chat_skills"),
    "/api/v2/marketplace/skill": ("marketplace skill read", "skill_read"),
    # Chat empty-state "Suggested for you" starters (spec §5.4, desktop/web
    # IA parity task 6) — the same server-side selection
    # (app.chat.suggestions.build_suggestions) the web page now fetches.
    "/api/chat/suggestions": ("chat suggestions", "chat_suggestions"),
    # Caller identity + instance offering (spec §5.5, desktop/web IA parity
    # task 7) — the same composition `agnes whoami --json` and the
    # desktop's bootstrap read use. `agnes whoami` is a top-level alias of
    # `agnes auth whoami` (both resolve to the same callback).
    "/api/me": ("whoami", "whoami"),
    "/api/source-credentials": ("sources status", "source_credentials_status"),
    # Chat workspace file upload — any authenticated user can upload data/image/document
    # files into their per-user workspace so Claude sees them in the next session.
    "/api/chat/uploads": ("chat upload", "chat_upload_file"),
    "/api/chat/admin-changes/{change_id}": ("chat admin-change wait", "admin_change_wait"),
    # Maintained digests (K4, #799) — admin CRUD, triple-surface. Surfaces
    # (CLI `agnes admin digest …` + MCP tools) land in Task 7 — these two
    # entries are RED until then by design (see the K4 plan's Task 3).
    "/api/admin/knowledge-digests": ("admin digest list", "admin_knowledge_digests_list"),
    "/api/admin/knowledge-digests/{digest_id}": ("admin digest show", "admin_knowledge_digest_get"),
    # Skill-linter admin moderation surface (v89, #687): findings list,
    # manual full-corpus audit, per-finding dismiss.
    "/api/admin/store/lint-findings": ("admin store lint-findings", "admin_store_lint_findings"),
    "/api/admin/store/lint-audit": ("admin store lint-audit", "admin_store_lint_audit"),
    "/api/admin/store/lint-dismiss": ("admin store lint-dismiss", "admin_store_lint_dismiss"),
    # Per-user MCP credential connectivity check (self-service connect page).
    "/api/mcp/sources/{source_id}/my-secret/test": ("mcp my-secret test", "my_secret_test"),
    # Keboola glossary import (2026-07-17 design). Search is the primary
    # agent-facing access pattern and carries the triple-surface contract;
    "/api/glossary/search": ("glossary search", "glossary_search"),
    "/api/glossary/{glossary_id}": ("glossary show", "glossary_get"),
    # Wave-2B job queue REST surface (Task 5) — `/api/jobs` carries both list
    # (GET) and enqueue (POST); `/api/jobs/{job_id}` is the detail view.
    "/api/jobs": ("admin jobs list", "admin_jobs_list"),
    "/api/jobs/{job_id}": ("admin jobs show", "admin_job_get"),
    "/api/admin/scheduler/jobs": ("admin jobs scheduled", "admin_scheduled_jobs"),
    # DuckLake analytics-backend migration (wave-2G Task 6).
    "/api/admin/analytics/migrate": ("admin analytics migrate", "admin_analytics_migrate"),
    # Knowledge-artifact packaging (K3, #798). TCRD-296 synthesis C.15
    # converted this endpoint from a synchronous run to a thin enqueue and
    # gave it a real CLI + MCP surface for the first time — it used to be
    # _EXEMPT ("no analyst CLI/MCP analogue"), which stopped being true.
    "/api/admin/run-knowledge-packaging": ("admin knowledge packaging run", "admin_knowledge_packaging_run"),
    "/api/admin/knowledge-packaging/status": (
        "admin knowledge packaging status",
        "admin_knowledge_packaging_status",
    ),
    # Agent profiles (agent-api V1a, Task 12) — management list surface.
    # CLI `agnes agent list` + MCP `agent_list` both map to this GET.
    "/api/v1/agents": ("agent list", "agent_list"),
    # Agent-as-API one-shot runtime (agent-api V1a, Task 9/12). CLI
    # `agnes agent ask` + MCP `agent_ask` both map to this POST — the MCP
    # tool is sync-only (see its docstring); background mode + job polling
    # has no MCP tool by design.
    "/api/v1/agent-templates": ("agent templates", "agent_templates_list"),
    "/api/v1/agents/{agent_id}/template": ("agent save-template", "agent_save_template"),
    "/api/v1/agents/{agent_id}/duplicate": ("agent duplicate", "agent_duplicate"),
    "/api/v1/agent-templates/{template_id}": ("agent edit-template", "agent_template_edit"),
    "/api/v1/agent-templates/{template_id}/update-from-agent": (
        "agent update-template",
        "agent_template_update_from_agent",
    ),
    "/api/v1/agents/{slug}/responses": ("agent ask", "agent_ask"),
    # Agent-as-API monthly usage (agent-api V1b, Task 8). CLI
    # `agnes agent usage` + MCP `agent_usage` both map to this GET.
    "/api/v1/agents/{slug}/usage": ("agent usage", "agent_usage"),
    "/api/v1/agents/{slug}/tools": ("agent tools", "agent_tools"),
    # Agent run history (agent-operations-surface design, wave 1).
    "/api/v1/agents/{slug}/runs": ("agent runs", "agent_runs"),
    # `agnes agent run` became a group (show | outcome) with §G; the bare
    # `agnes agent run <slug> <run_id>` spelling still routes to `show`.
    "/api/v1/agents/{slug}/runs/{run_id}": ("agent run show", "agent_run_get"),
    "/api/v1/agents/{slug}/runs/{run_id}/transcript": ("agent run show", "agent_run_transcript"),
    # External outcomes (autonomous-coding-agents design §G).
    "/api/v1/agents/{slug}/runs/{run_id}/outcome": ("agent run outcome", "agent_run_report_outcome"),
    "/api/v1/agent-runs/{run_id}/cancel": ("agent run cancel", "agent_run_cancel"),
    "/api/v1/agent-runs/attention": ("agent runs", "agent_attention"),
    # Owner-wide schedule listing (agent activity view). `agnes agent schedule
    # list` with no slug is the CLI half — the command-UX standard's
    # "default scope = everywhere", rather than a second command.
    "/api/v1/agent-schedules": ("agent schedule list", "agent_schedules"),
    "/api/v1/colleagues": ("agent exchange colleagues", "colleagues_find"),
    "/api/me/preferences/approval-level": ("agent approval-level show", "approval_level_get"),
    "/api/me/preferences/approval-level/agents/{agent_id}": ("agent approval-level set", "approval_level_get"),
    # Hosted data apps control-plane (data-apps platform plan, Task 7/10/11) —
    # list/get are any-authenticated-user (RBAC-filtered by view access);
    # deploy/logs are owner-or-Admin. CLI landed in Task 10 (`agnes app …`),
    # MCP tools in Task 11 — all three surfaces now agree.
    "/api/data-apps": ("app list", "data_apps_list"),
    "/api/data-apps/{slug}": ("app show", "data_app_get"),
    "/api/data-apps/{slug}/deploy": ("app deploy", "data_app_deploy"),
    "/api/data-apps/{slug}/logs": ("app logs", "data_app_logs"),
    "/api/data-apps/{slug}/usage": ("app usage", "data_app_usage"),
    "/api/data-apps/{slug}/query-cost": ("app query-cost", "data_app_query_cost"),
    "/api/data-apps/{slug}/views": ("app views list", "data_app_views_list"),
    "/api/data-apps/{slug}/views/{view}/read": ("app views read", "data_app_view_read"),
    "/api/data-apps/{slug}/notifications/{key}": ("app notifications send", "data_app_notify"),
    "/api/data-apps/{slug}/actions/{action}/call": ("app actions call", "data_app_action_call"),
    "/api/data-apps/{slug}/ui-commands": ("app ui run", "data_app_ui_command"),
    "/api/data-apps/{slug}/agent-access": ("app agent-info", "data_app_agent_info"),
    "/api/data-apps/{slug}/agent-access/sync": ("app agent-access", "data_app_agent_access_sync"),
    # "Add artifacts to My Stack" — Stack membership for personal file
    # Collections (permission = ownership/sharing, not admin-RBAC grants).
    # POST (add) → stack_artefact_add; DELETE (remove) → stack_artefact_remove
    # — one cohort row per path, mirrors the /api/store/entities/{entity_id}
    # PUT/DELETE row above.
    "/api/stack/artefacts/candidates": ("stack collections list", "stack_artefacts_candidates"),
    "/api/stack/artefacts/{corpus_id}": ("stack collections add", "stack_artefact_add"),
    # Wave 3B draft-iteration model (Task 8) — CLI (`agnes app draft
    # create/delete`, `agnes app git-credential`) and MCP tools
    # (`data_app_create_draft`/`data_app_delete_draft`/`data_app_git_credential`)
    # landed together; all three surfaces now agree.
    "/api/data-apps/{slug}/drafts": ("app draft create", "data_app_create_draft"),
    "/api/data-apps/{slug}/drafts/{draft_slug}": ("app draft delete", "data_app_delete_draft"),
    "/api/data-apps/{slug}/drafts/{draft_slug}/publish": ("app draft publish", "data_app_publish_draft"),
    "/api/data-apps/{slug}/git-credential": ("app git-credential", "data_app_git_credential"),
    # Node graph over Collections — query surface (build order step 6,
    # docs/superpowers/specs/2026-08-27-fact-graph-over-collections-design.md
    # §12/§16). REST landed REST-only in a prior task (see the historical
    # note that used to sit in _EXEMPT here); CLI (`agnes graph …`) and MCP
    # tools (`graph_search`/`graph_neighbors`/`graph_claims`) now land together.
    "/api/graph/search": ("facts search", "graph_search"),
    "/api/graph/neighbors": ("facts neighbors", "graph_neighbors"),
    "/api/graph/edges": ("facts edges", "graph_edges"),
    "/api/graph/aggregate": ("facts aggregate", "graph_aggregate"),
    "/api/graph/{subject_id}/claims": ("facts claims", "graph_claims"),
    # Owner-scoped sharing (TCRD-291) — was _EXEMPT (a web-only affordance on
    # /library) until `agnes app share` / `data_app_share_get` / `data_app_share`
    # landed for the `data_app` resource type. `GET /api/sharing/groups` is
    # shared plumbing (the audience picker), so it's asserted against the
    # `share` command rather than a bespoke one.
    "/api/sharing/groups": ("groups list", "data_app_share_get"),
    "/api/sharing/{resource_type}/{resource_id}": ("app share", "data_app_share"),
    "/api/sharing/artifact/{artifact_id}/outcome": ("artifact share", "artifact_share_check"),
    # Issue reporting (step 1, docs/superpowers/specs/2026-09-09-issue-
    # reporting-step1-design.md) — "report a problem" from any surface.
    # REST (app/api/issues.py) + CLI (`agnes issue ...` / `agnes admin issue
    # ...`) + MCP (app/api/mcp/foundation_tools.py) landed together.
    "/api/issues": ("issue report", "report_issue"),
    "/api/issues/mine": ("issue list", "list_my_issues"),
    "/api/issues/{issue_id}": ("issue show", "get_issue"),
    "/api/issues/{issue_id}/comments": ("issue comment", "issue_comment"),
    "/api/admin/issues": ("admin issue list", "issue_queue_list"),
    "/api/admin/issues/{issue_id}/resolve": ("admin issue resolve", "issue_resolve"),
    "/api/admin/issues/{issue_id}/unlink-external": ("admin issue unlink", "issue_unlink_external"),
    "/api/issues/assigned": ("issue assigned", "assigned_issues_list"),
    "/api/issues/{issue_id}/resolve": ("issue resolve", "resolve_assigned_issue"),
    "/api/issues/{issue_id}/reassign": ("issue reassign", "issue_reassign"),
    "/api/admin/issues/{issue_id}/awaiting-reporter": ("admin issue await-reporter", "issue_await_reporter"),
    "/api/issues/{issue_id}/awaiting-reporter": ("issue await-reporter", "assigned_issue_awaiting_reporter"),
    "/api/issues/{issue_id}/escalate": ("issue escalate", "issue_escalate"),
    "/api/issues/{issue_id}/duplicate": ("issue duplicate", "issue_mark_duplicate"),
    "/api/issues/shared": ("issue shared", "shared_issues_list"),
    "/api/issues/{issue_id}/participants": ("issue participants add", "issue_participant_add"),
    "/api/issues/{issue_id}/participants/{participant}": ("issue participants remove", "issue_participant_remove"),
    "/api/admin/issue-triage/health": ("admin issue triage-health", "admin_issue_triage_health"),
    "/api/admin/issue-triage/history": ("admin issue triage-history", "admin_issue_triage_history"),
    # App-owned tables (hosted data apps write-back path, task C) —
    # app/api/data_apps_tables.py. GET (list/show) and PUT (declare/evolve)
    # get one cohort row each; DELETE and the rows-append POST share their
    # path's declare row (path-level classification, not per-method — see
    # `_live_surface_paths`), so they need no separate entries here.
    "/api/data-apps/{slug}/tables": ("app tables list", "data_app_tables_list"),
    "/api/data-apps/{slug}/tables/{table}": ("app tables declare", "data_app_table_declare"),
    "/api/data-apps/{slug}/tables/{table}/rows": ("app tables append", "data_app_table_append"),
    "/api/data-apps/{slug}/files": ("app files ls", "data_app_files_list"),
    "/api/data-apps/{slug}/code/tree": ("app code ls", "data_app_code_tree"),
    "/api/data-apps/{slug}/code/file": ("app code show", "data_app_code_read"),
    "/api/data-apps/{slug}/code/changes": ("app code diff", "data_app_code_diff"),
    "/api/data-apps/{slug}/secrets": ("app secrets ls", "data_app_secrets_list"),
    "/api/data-apps/{slug}/secrets/{name}": ("app secrets unset", "data_app_secret_unset"),
    "/api/data-apps/{slug}/stop": ("app stop", "data_app_stop"),
    "/api/data-apps/{slug}/trash": ("app trash", "data_app_trash"),
    "/api/data-apps/{slug}/restore": ("app restore", "data_app_restore"),
    "/api/data-apps/{slug}/readiness": ("app readiness", "data_app_readiness"),
    "/api/data-apps/{slug}/files/{path}": ("app files put", "data_app_file_put"),
    "/api/data-apps/{slug}/deployments": ("app deployments ls", "data_app_deployments_list"),
    "/api/data-apps/{slug}/deployments/{deployment_id}": ("app deployments show", "data_app_deployment_get"),
    "/api/data-apps/{slug}/deployments/{deployment_id}/rollback": (
        "app deployments rollback",
        "data_app_deployment_rollback",
    ),
    "/api/data-apps/{slug}/deployments/{deployment_id}/approve": (
        "app deployments approve",
        "data_app_deployment_approve",
    ),
    "/api/data-apps/{slug}/deployments/{deployment_id}/unapprove": (
        "app deployments unapprove",
        "data_app_deployment_unapprove",
    ),
    "/api/data-apps/{slug}/collaborators": ("app collaborators ls", "data_app_collaborators"),
    "/api/data-apps/{slug}/labels": ("app label", "data_app_label"),
    "/api/data-apps/{slug}/alerts": ("app alerts show", "data_app_alerts_set"),
    "/api/data-apps/{slug}/alerts/slack-channels": ("app alerts slack add", "data_app_alert_slack_channel_add"),
    "/api/data-apps/{slug}/alerts/slack-channels/{channel_id}": (
        "app alerts slack remove",
        "data_app_alert_slack_channel_remove",
    ),
    "/api/data-apps/{slug}/alerts/webhooks": ("app alerts webhook add", "data_app_alert_webhook_add"),
    "/api/data-apps/{slug}/alerts/webhooks/{webhook_id}": (
        "app alerts webhook remove",
        "data_app_alert_webhook_remove",
    ),
    "/api/data-apps/{slug}/alerts/test": ("app alerts test", "data_app_alerts_test"),
    "/api/data-apps/{slug}/alerts/deliveries": ("app alerts log", "data_app_alerts_deliveries"),
    "/api/data-apps/{slug}/jobs": ("app jobs list", "data_app_jobs_list"),
    "/api/data-apps/{slug}/jobs/{name}/runs": ("app jobs run", "data_app_job_run"),
    "/api/data-apps/{slug}/jobs/{name}/runs/{run_id}": ("app jobs show", "data_app_job_runs"),
    # Artifacts (spec 2026-09-15, plan Task 6). One cohort row per PATH (`_live_surface_paths` collapses
    # methods), matching the MCP foundation tool list of spec §15:
    # artifact_create/update/get/list/versions/diff/comments/comment/share,
    # design_system_list/get. (2026-09-23: proposed versions were retired —
    # only Editors publish, via `artifact update` / `artifact_update`.) The CLI (`agnes
    # artifact ...` / `agnes design-system ...`, Task 9) and the MCP tools
    # themselves (Task 10) shipped in the same plan.
    "/api/artifacts": ("artifact list", "artifact_list"),
    "/api/artifacts/facets": ("artifact facets", "artifact_facets"),
    "/api/artifact-starters/{kind}": ("artifact starter", "artifact_starter_get"),
    "/api/artifacts/{artifact_id}": ("artifact show", "artifact_get"),
    "/api/artifacts/{artifact_id}/versions": ("artifact update", "artifact_update"),
    # Wave 3: edit one version's summary + keywords after publishing.
    "/api/artifacts/{artifact_id}/versions/{number}/summary": ("artifact summary", "artifact_set_summary"),
    # On demand: the server-side model's suggestion, returned without saving.
    "/api/artifacts/{artifact_id}/versions/{number}/summary/suggest": (
        "artifact summary",
        "artifact_suggest_summary",
    ),
    "/api/artifacts/{artifact_id}/diff/{spec}": ("artifact diff", "artifact_diff"),
    "/api/artifacts/{artifact_id}/comments": ("artifact comments", "artifact_comments"),
    # Live data (wave 2 Task 4, spec §2.1/§2.3/§6). REST landed in Task 4;
    # the CLI/MCP names below are Task 7's — until it lands these three
    # entries fail `test_cli_covers_all_endpoints`/`test_mcp_covers_all_
    # endpoints` on purpose (the same forcing-function role every other
    # `_COHORT` entry plays), not a Task 4 defect.
    "/api/artifacts/{artifact_id}/data-settings": ("artifact data-settings", "artifact_data_settings"),
    "/api/artifacts/{artifact_id}/data": ("artifact data", "artifact_data"),
    "/api/artifacts/{artifact_id}/live-data-status": ("artifact data-status", "artifact_data_status"),
    # `agnes artifact data --refresh` is a flag on the `data` command, not a
    # separate subcommand — the resolver below only walks group/command
    # names, so the row points at `artifact data` itself (real coverage is
    # this command's `--refresh` option plus the `artifact_refresh` MCP tool).
    "/api/artifacts/{artifact_id}/data/refresh": ("artifact data", "artifact_refresh"),
    # The viewer-data security review: one CLI command / MCP tool reads the
    # status and (`--rerun` / `rerun=True`) asks for a fresh check; the admin
    # override is its own command and tool.
    "/api/artifacts/{artifact_id}/code-review": ("artifact code-review", "artifact_code_review"),
    "/api/artifacts/{artifact_id}/code-review/rerun": ("artifact code-review", "artifact_code_review"),
    "/api/admin/artifacts/{artifact_id}/code-review": (
        "admin artifacts code-review",
        "admin_artifacts_code_review",
    ),
    "/api/admin/service-accounts/{service_account_id}/artifact-audience": (
        "admin artifacts audience",
        "admin_artifacts_audience",
    ),
    # Readership + change webhooks (wave 2 Task 5/7, spec §3). List (this
    # same path, GET) has a CLI command (`agnes artifact webhook list`) but
    # deliberately no separate MCP tool; removing one webhook is `_EXEMPT`
    # below (single-webhook path).
    "/api/artifacts/{artifact_id}/reads": ("artifact reads", "artifact_reads"),
    "/api/artifacts/{artifact_id}/visits": ("artifact visits", "artifact_visits"),
    "/api/artifacts/{artifact_id}/guests": ("artifact guests list", "artifact_guests"),
    "/api/artifacts/{artifact_id}/links": ("artifact connections", "artifact_links"),
    "/api/artifacts/{artifact_id}/nearby": ("artifact nearby", "artifact_nearby"),
    "/api/artifacts/review": ("artifact review", "artifact_review"),
    "/api/artifacts/review/trash": ("artifact review-trash", "artifact_review_trash"),
    "/api/artifacts/{artifact_id}/knowledge": ("artifact knowledge", "artifact_knowledge"),
    "/api/artifacts/{artifact_id}/space-curation": ("artifact space curate", "artifact_space_curate"),
    "/api/artifacts/{artifact_id}/space-index": ("artifact space index", "artifact_space_index"),
    "/api/artifacts/{artifact_id}/space-map": ("artifact space map", "artifact_space_map"),
    "/api/artifacts/{artifact_id}/space": ("artifact space enable", "artifact_space_set"),
    "/api/artifacts/{artifact_id}/agent-content-grants": (
        "artifact agent-access list",
        "artifact_agent_content_grants",
    ),
    "/api/artifacts/{artifact_id}/agent-content-grants/{agent_id}": (
        "artifact agent-access grant",
        "artifact_agent_content_grant",
    ),
    "/api/artifacts/{artifact_id}/space-members": ("artifact space members", "artifact_space_members"),
    "/api/artifacts/{artifact_id}/space-members/{member_id}": (
        "artifact space add",
        "artifact_space_member_add",
    ),
    "/api/artifacts/{artifact_id}/spaces": ("artifact space parents", "artifact_spaces"),
    "/api/artifacts/{artifact_id}/pages": ("artifact page list", "artifact_page_list"),
    "/api/artifacts/{artifact_id}/pages/{page_id}": ("artifact page show", "artifact_page_get"),
    "/api/artifacts/{artifact_id}/pages/{page_id}/content": ("artifact page read", "artifact_page_read"),
    "/api/artifacts/sheets": ("artifact sheet create", "artifact_sheet_create"),
    "/api/artifacts/{artifact_id}/sheet": ("artifact sheet show", "artifact_sheet_read"),
    "/api/artifacts/{artifact_id}/sheet/range": ("artifact sheet read", "artifact_sheet_read"),
    "/api/artifacts/{artifact_id}/sheet/apply": ("artifact sheet write", "artifact_sheet_write"),
    "/api/artifacts/{artifact_id}/sheet/publish": ("artifact sheet publish", "artifact_sheet_publish"),
    "/api/artifacts/{artifact_id}/pages/{page_id}/versions": ("artifact page versions", "artifact_page_versions"),
    "/api/artifacts/{artifact_id}/pages/{page_id}/restore": ("artifact page restore", "artifact_page_restore"),
    "/api/artifacts/{artifact_id}/pages/{page_id}/move": ("artifact page move", "artifact_page_move"),
    "/api/artifacts/{artifact_id}/pages/reserved-ids": ("artifact page reserve-ids", "artifact_page_reserve_ids"),
    "/api/artifacts/{artifact_id}/pages/{page_id}/links": ("artifact page links", "artifact_page_links"),
    "/api/artifacts/{artifact_id}/assets": ("artifact asset list", "artifact_asset_list"),
    "/api/artifacts/{artifact_id}/assets/{sha256}": ("artifact asset show", "artifact_asset_get"),
    "/api/artifacts/{artifact_id}/pages/{page_id}/outline": ("artifact page outline", "artifact_page_outline"),
    "/api/artifacts/{artifact_id}/edits": ("artifact edit", "artifact_edit"),
    "/api/artifacts/{artifact_id}/versions/{number}/outline": ("artifact outline", "artifact_outline"),
    "/api/artifacts/{artifact_id}/versions/{number}/parts/{part}": ("artifact part", "artifact_part_read"),
    "/api/artifacts/{artifact_id}/look-lock": ("artifact lock", "artifact_lock"),
    "/api/artifacts/{artifact_id}/working-copy": ("artifact working-copy show", "artifact_working_copy_get"),
    "/api/artifacts/{artifact_id}/working-copy/publish": (
        "artifact working-copy publish",
        "artifact_working_copy_publish",
    ),
    "/api/artifacts/{artifact_id}/working-copy/restore": (
        "artifact working-copy restore",
        "artifact_working_copy_restore",
    ),
    "/api/artifacts/{artifact_id}/pages/{page_id}/convert-media": (
        "artifact page convert-media",
        "artifact_page_convert_media",
    ),
    "/api/artifacts/{artifact_id}/pages/{page_id}/sections/{section_id}": (
        "artifact page section",
        "artifact_page_section_read",
    ),
    "/api/artifacts/{artifact_id}/related": ("artifact link add", "artifact_link_add"),
    "/api/artifacts/{artifact_id}/related/{target_id}": ("artifact link remove", "artifact_link_remove"),
    "/api/artifacts/{artifact_id}/webhooks": ("artifact webhook add", "artifact_webhook_add"),
    # "Send test" from the detail page: an agent wiring up a receiver wants
    # to verify it just as much as a person clicking the button does.
    "/api/artifacts/{artifact_id}/webhooks/{webhook_id}/test": ("artifact webhook test", "artifact_webhook_test"),
    # Personal tags (list rebuild): the caller's private labels on one
    # artifact. Listing by tag rides `artifact list --tag` / `artifact_list(tag=)`.
    "/api/artifacts/{artifact_id}/tags": ("artifact tag", "artifact_tag"),
    "/api/design-systems": ("design-system list", "design_system_list"),
    "/api/design-systems/{ref}": ("design-system show", "design_system_get"),
    # Wave 3 item 3: every Artifacts web-UI action is on CLI and MCP too.
    # These rows were `_EXEMPT` ("CLI only, no MCP tool") until the MCP half
    # landed. One row per PATH; the other verbs on a path ride the same row
    # (e.g. DELETE .../password is `artifact password --clear` /
    # `artifact_password(clear=True)`; DELETE /{id} is `artifact trash` /
    # `artifact_trash`; PATCH /{id} is `artifact settings` / `artifact_settings`).
    "/api/artifacts/{artifact_id}/visibility": ("artifact visibility", "artifact_settings"),
    "/api/artifacts/{artifact_id}/password": ("artifact password", "artifact_password"),
    "/api/artifacts/{artifact_id}/rotate-link": ("artifact rotate-link", "artifact_rotate_link"),
    "/api/artifacts/{artifact_id}/cover": ("artifact cover set", "artifact_set_cover"),
    "/api/artifacts/{artifact_id}/brain": ("artifact brain add", "artifact_settings"),
    "/api/artifacts/{artifact_id}/restore": ("artifact restore", "artifact_restore"),
    "/api/artifacts/{artifact_id}/purge": ("artifact purge", "artifact_purge"),
    "/api/artifacts/{artifact_id}/versions/{number}": ("artifact delete-version", "artifact_version_delete"),
    "/api/artifacts/{artifact_id}/head": ("artifact head", "artifact_pin_head"),
    "/api/artifacts/{artifact_id}/comments/{thread_id}/replies": ("artifact comment", "artifact_comment_reply"),
    "/api/artifacts/access-requests": ("artifact access-requests list", "artifact_access_requests"),
    "/api/artifacts/access-requests/{request_id}/decision": (
        "artifact access-requests approve",
        "artifact_access_request_decide",
    ),
    "/api/artifacts/{artifact_id}/ownership-transfer": ("artifact transfer offer", "artifact_transfer_offer"),
    "/api/artifact-ownership-transfers/{transfer_id}/accept": ("artifact transfer accept", "artifact_transfer_accept"),
    "/api/artifact-ownership-transfers/{transfer_id}/decline": (
        "artifact transfer decline",
        "artifact_transfer_decline",
    ),
    "/api/artifact-ownership-transfers/{transfer_id}/cancel": ("artifact transfer cancel", "artifact_transfer_cancel"),
    "/api/me/artifact-ownership-transfers": ("artifact transfer list", "artifact_transfers"),
    "/api/data-apps/{slug}/ownership-offers": ("app transfer offer", "data_app_transfer_offer"),
    "/api/data-app-ownership-offers/{offer_id}/accept": ("app transfer accept", "data_app_transfer_accept"),
    "/api/data-app-ownership-offers/{offer_id}/decline": ("app transfer decline", "data_app_transfer_decline"),
    "/api/data-app-ownership-offers/{offer_id}/cancel": ("app transfer cancel", "data_app_transfer_cancel"),
    "/api/data-app-ownership-offers": ("app transfer list", "data_app_transfers"),
    "/api/artifacts/{artifact_id}/actions": ("artifact actions", "artifact_actions"),
    "/api/artifacts/{artifact_id}/action-runs/{run_id}": ("artifact actions", "artifact_actions"),
    "/api/artifacts/{artifact_id}/decisions": ("artifact decision list", "artifact_decisions"),
    "/api/artifacts/{artifact_id}/decisions/{decision_id}": ("artifact decision update", "artifact_decision_update"),
    "/api/artifacts/{artifact_id}/versions/{number}/decision-suggestions": (
        "artifact decision suggest",
        "artifact_decision_suggest",
    ),
    # One comment model (2026-09-23): GET is the thread (`artifact_comment_get`),
    # PATCH sets its status (`artifact comment-status` / `artifact_comment_status`),
    # DELETE removes it (`artifact_comment_delete`) — one row per path.
    "/api/artifacts/{artifact_id}/comments/{thread_id}": ("artifact comment-status", "artifact_comment_status"),
    "/api/artifacts/{artifact_id}/webhooks/{webhook_id}": ("artifact webhook remove", "artifact_webhook_remove"),
    "/api/artifacts/tags": ("artifact tags", "artifact_tag_list"),
    "/api/admin/artifacts/usage": ("admin artifacts usage", "admin_artifacts_usage"),
    "/api/admin/artifacts/overview": ("admin artifacts overview", "admin_artifacts_overview"),
    "/api/admin/artifacts/inventory": ("admin artifacts inventory", "admin_artifacts_inventory"),
    "/api/admin/artifacts/{artifact_id}/public-link/off": (
        "admin artifacts public-link-off",
        "admin_artifacts_public_link_off",
    ),
    "/api/admin/artifacts/previews/retry-failed": ("admin artifacts previews-retry", "admin_artifacts_previews_retry"),
    "/api/admin/agents/{agent_id}/transfer-ownership": ("admin agents transfer", "admin_agents_transfer"),
    "/api/admin/artifacts/{artifact_id}/transfer-ownership": (
        "admin artifacts transfer",
        "admin_artifacts_transfer",
    ),
    "/api/admin/artifacts/deactivated-owners": (
        "admin artifacts deactivated-owners",
        "admin_artifacts_deactivated_owners",
    ),
    "/api/admin/artifacts/owned-by/{user_id}": ("admin artifacts owned-by", "admin_artifacts_owned_by"),
    "/api/admin/artifact-data-approvals": ("admin artifacts data-approvals", "admin_artifacts_data_approvals"),
    "/api/admin/artifacts/reassign": ("admin artifacts reassign", "admin_artifacts_reassign"),
    "/api/design-systems/{ref}/versions": ("design-system version", "design_system_version_add"),
    "/api/design-systems/{ref}/fork": ("design-system fork", "design_system_fork"),
    "/api/design-systems/{ref}/versions/{number}": ("design-system delete", "design_system_delete"),
    "/api/admin/design-systems/import-examples": ("design-system import-examples", "design_system_import_examples"),
    "/api/admin/content-systems/import-examples": ("content-system import-examples", "content_system_import_examples"),
    # Readers' watches: a user's own delivery channels (CRUD + test) and the
    # artifacts routed into them. One row per PATH; the other verbs on a path
    # ride the same row (GET/POST /api/me/artifact-watch-channels are
    # `channel list`/`add`; PATCH/DELETE on the item are `update`/`remove`).
    "/api/me/artifact-watch-channels": ("artifact channel add", "artifact_watch_channel_add"),
    "/api/me/artifact-watch-channels/{channel_id}": ("artifact channel update", "artifact_watch_channel_update"),
    "/api/me/artifact-watch-channels/{channel_id}/test": ("artifact channel test", "artifact_watch_channel_test"),
    "/api/me/artifact-watches": ("artifact watch list", "artifact_watch_list"),
    # "Send test" to a URL before it is saved as a webhook.
    "/api/artifacts/{artifact_id}/webhooks/test-url": ("artifact webhook test-url", "artifact_webhook_test_url"),
    "/api/artifacts/{artifact_id}/watches": ("artifact watch add", "artifact_watch_add"),
    "/api/artifacts/{artifact_id}/watches/{watch_id}": ("artifact watch remove", "artifact_watch_remove"),
    "/api/me/artifact-follows": ("artifact follow add", "artifact_follow_add"),
    "/api/me/artifact-follows/{artifact_id}": ("artifact follow remove", "artifact_follow_remove"),
    "/api/me/recent-artifacts": ("artifact recent", "artifact_recent"),
    "/api/me/recent-artifacts/remove": ("artifact recent remove", "artifact_recent_remove"),
    "/api/me/recent-artifacts/settings": ("artifact recent retention", "artifact_recent_settings"),
    "/api/v1/collaborative-sessions": ("collab list", "collaborative_sessions_list"),
    "/api/v1/collaborative-sessions/{session_id}": ("collab show", "collaborative_session_get"),
    "/api/v1/collaborative-sessions/{session_id}/guard-rails/me": (
        "collab guard-rails",
        "collaborative_session_guard_rails_get",
    ),
    "/api/v1/collaborative-sessions/{session_id}/guard-rail-questions": (
        "collab questions",
        "collaborative_session_questions",
    ),
    "/api/me/artifact-events": ("artifact events", "artifact_events"),
    "/api/me/artifact-updates/settings": ("artifact follow settings", "personal_agent_settings"),
    "/api/me/artifact-updates": ("artifact updates runs", "personal_agent_status"),
    "/api/me/artifact-updates/rules": ("artifact updates rules", "personal_agent_rules"),
    "/api/me/artifact-updates/digests": ("artifact updates digests", "personal_agent_digests"),
    "/api/me/artifact-updates/digests/{digest_id}": ("artifact updates digests", "personal_agent_digests"),
    "/api/me/artifact-updates/missed": ("artifact updates missed", "personal_agent_report_missed"),
    "/api/me/knowledge-repository/lease": ("knowledge-repo lease status", "knowledge_repository_lease"),
    "/api/me/knowledge-repository/lease/renew": ("knowledge-repo lease renew", "knowledge_repository_lease"),
    # Artifacts GC (Task 8, spec §6, §18) — REST, CLI (`agnes admin artifacts gc`, Task 9) and MCP
    # (`admin_artifacts_gc`, Task 10) all shipped in the same plan.
    "/api/admin/artifacts/gc": ("admin artifacts gc", "admin_artifacts_gc"),
    "/api/admin/data-apps/usage": ("admin apps usage", "admin_data_apps_usage"),
    "/api/admin/data-apps/autoscaling/decisions": ("admin apps autoscaling", "admin_data_app_scaling_decisions"),
    "/api/admin/data-apps/{slug}/transfer-ownership": ("admin apps transfer", "admin_data_app_transfer"),
    "/api/admin/data-apps/gc": ("admin apps gc", "admin_data_apps_gc"),
    # The unified Library (desktop/web IA parity, spec §5.1-§5.2). The three
    # read/write paths join their `stack_browse` / `marketplace_*` siblings on
    # all three surfaces: an agent asking "what can I draw on" should not have
    # to know which of four registries a row came from.
    "/api/library": ("library list", "library_list"),
    "/api/library/{kind}/{item_id}": ("library show", "library_show"),
    "/api/library/{kind}/{item_id}/membership": ("library add", "library_add"),
    "/api/chat/agents/{agent_ref}/conversation": ("chat conversation show", "agent_conversation_get"),
    "/api/chat/agents/{agent_ref}/conversations": ("chat conversations", "agent_conversations_list"),
    "/api/chat/sessions/{chat_id}/continue-without-plugins": (
        "chat sessions continue-without-plugins",
        "chat_continue_without_plugins",
    ),
    "/api/chat/agents/{agent_ref}/runs": ("chat conversation-runs", "agent_conversation_runs"),
    "/api/admin/session-analysis/status": ("admin session-analysis status", "admin_session_analysis_status"),
    "/api/me/sessions/ratings": ("sessions ratings", "session_ratings"),
    "/api/me/sessions/ratings/history": ("sessions ratings", "session_ratings"),
    "/api/me/sessions/ratings/{source}/{thread_id}/report": ("sessions report", "session_rating_report"),
    "/api/admin/session-analysis/sensitivity/backfill/estimate": (
        "admin sensitivity-backfill",
        "admin_session_sensitivity_backfill_estimate",
    ),
    "/api/admin/session-analysis/taxonomy": ("admin session-analysis taxonomy list", "admin_session_taxonomy"),
    "/api/admin/session-analysis/history": ("admin session-analysis history", "admin_session_analysis_history"),
    "/api/admin/session-analysis/snapshots": (
        "admin session-analysis snapshots list",
        "admin_session_analysis_history",
    ),
    "/api/admin/session-analysis/snapshots/compare": (
        "admin session-analysis snapshots compare",
        "admin_session_analysis_history",
    ),
    "/api/admin/session-analysis/snapshots/{snapshot_id}": (
        "admin session-analysis snapshots show",
        "admin_session_analysis_history",
    ),
    "/api/admin/session-analysis/snapshots/{snapshot_id}/download": (
        "admin session-analysis snapshots export",
        "admin_session_analysis_history",
    ),
    "/api/admin/session-analysis/taxonomy/nodes/{node_id}": (
        "admin session-analysis taxonomy show",
        "admin_session_taxonomy",
    ),
    "/api/admin/session-analysis/taxonomy/events": (
        "admin session-analysis taxonomy events",
        "admin_session_taxonomy",
    ),
    "/api/admin/session-analysis/taxonomy/findings": (
        "admin session-analysis findings list",
        "admin_session_taxonomy",
    ),
    "/api/v1/help-records": ("help-records list", "help_records_list"),
    "/api/v1/help-records/{record_id}/decide": ("help-records decide", "help_record_decide"),
    "/api/directory/capabilities": ("directory capabilities", "find_capability"),
    "/api/directory/me/capabilities": ("capabilities list", "capabilities_list"),
    "/api/v1/capability-evidence/{evidence_key}/confirm": ("capabilities confirm", "capability_confirm"),
    "/api/v1/agents/{slug}/computer": ("agent computer show", "agent_computer"),
    "/api/v1/agents/{slug}/computer/start": ("agent computer start", "agent_computer_start"),
    "/api/v1/agents/{slug}/computer/hibernate": ("agent computer hibernate", "agent_computer_hibernate"),
    "/api/v1/computers/{computer_id}/logins/fill": ("computer login fill", "computer_fill_login"),
    "/api/v1/computers/{computer_id}/hand-request": ("computer hand-request", "computer_request_person"),
}


def test_rest_endpoints_callable(shared_app):
    paths = {re.sub(r":\w+}", "}", route.path) for route in shared_app.routes if hasattr(route, "path")}
    missing = [path for path in _COHORT if path not in paths]
    assert not missing, f"cohort paths with no REST route: {missing}"


def test_cli_subcommands_registered():
    """CLI surface — every cohort entry has a matching ``agnes <cmd>`` subcommand.

    Walks the typer command tree at the top-level ``app`` and asserts each
    path from the cohort resolves to a registered command, at ANY depth: a
    single token (a callback-style group registered at the top level, e.g.
    ``agnes search``), or a chain of groups ending in a command
    (``admin semantic coverage tables``). Hidden registrations count — a
    hidden synonym is still a reachable surface.
    """
    from typer.models import DefaultPlaceholder

    from cli.main import app

    def invoke_without_command(group_info) -> bool:
        """Is this GROUP runnable on its own, per Typer's own resolution order?

        Typer resolves a group's settings from three places, first one that
        was actually set wins: the ``add_typer()`` call, the group's
        ``@app.callback()``, then the ``typer.Typer()`` constructor. Anything
        left unset is a ``DefaultPlaceholder``, not a bool — reading the
        attribute off any single one of them would report ``False`` for a
        group that IS callable (and, worse, a placeholder is truthy).
        """
        instance = group_info.typer_instance
        for source in (
            group_info,
            getattr(instance, "registered_callback", None),
            getattr(instance, "info", None),
        ):
            if source is None:
                continue
            value = getattr(source, "invoke_without_command", None)
            if value is None or isinstance(value, DefaultPlaceholder):
                continue
            return bool(value)
        return False

    def resolve(tokens: list[str]) -> bool:
        node = app
        for i, tok in enumerate(tokens):
            groups = {g.name: g for g in getattr(node, "registered_groups", []) if g.name}
            commands = {c.name for c in getattr(node, "registered_commands", []) if c.name}
            last = i == len(tokens) - 1
            if tok in commands:
                # A command consumes the rest of the path only if it IS the rest.
                return last
            if tok in groups:
                group_info = groups[tok]
                # A path may END on a group only when that group is itself
                # callable (`agnes search`, `agnes admin semantic coverage`).
                # A group that is NOT — `agnes admin semantic` alone prints
                # help and exits 2 — is not a CLI surface for the endpoint,
                # so the cohort row is unsatisfied and must say so.
                if last:
                    return invoke_without_command(group_info)
                node = group_info.typer_instance
                continue
            return False
        return False

    # The resolver has to DISCRIMINATE or the loop below is vacuous: a group
    # that only dispatches (`agnes admin semantic` prints help and exits 2)
    # is not a CLI surface, while one with `invoke_without_command=True`
    # (`agnes admin semantic coverage`) is.
    assert not resolve(["admin", "semantic"])
    assert resolve(["admin", "semantic", "coverage"])

    for path, (cli_cmd, _mcp_tool) in _COHORT.items():
        assert resolve(cli_cmd.split(" ")), (
            f"CLI command 'agnes {cli_cmd}' missing for {path} — register it in "
            "cli/main.py or the owning cli/commands/ module"
        )


def test_mcp_tools_registered():
    """MCP surface — every cohort entry has a matching FastMCP tool.

    FastMCP exposes registered tools via ``list_tools()``; the test runs the
    coroutine synchronously and checks the cohort's tool names are present.
    """
    import asyncio

    from app.api.mcp_http import mcp

    tools = asyncio.run(mcp.list_tools())
    names = {t.name for t in tools}
    for path, (_cli_cmd, mcp_tool) in _COHORT.items():
        assert mcp_tool in names, (
            f"MCP tool '{mcp_tool}' missing for {path} — register via `@mcp.tool()` in app/api/mcp_http.py"
        )


def test_library_not_exempt_now_that_its_mcp_tools_exist():
    """task-2-review.md Finding 1's debt is paid: `library_list`/
    `library_show`/`library_add`/`library_remove` are now registered MCP
    tools (Task 13) and the three `/api/library*` paths moved to `_COHORT`
    above. This asserts the migration actually landed — no leftover
    `_EXEMPT` entry for a path now covered by `_COHORT`.

    This test REPLACES the prior forcing-function pair
    (`test_library_cohort_migration_is_enforced_once_mcp_tool_lands` +
    `test_library_cohort_migration_forcing_function_actually_fires`,
    task-13-review M-5): those existed to force this exact migration and
    stop working the moment it lands (their own "still exempt" assumption
    becomes false), so retiring them here is the debt being paid, not a
    guard being removed."""
    for path in ("/api/library", "/api/library/{kind}/{item_id}", "/api/library/{kind}/{item_id}/membership"):
        assert path in _COHORT, f"{path} should be in _COHORT now that its MCP tool is registered"
        assert path not in _EXEMPT, f"{path} is in both _COHORT and _EXEMPT — remove the stale _EXEMPT entry"

    import asyncio

    from app.api.mcp_http import mcp

    tools = asyncio.run(mcp.list_tools())
    names = {t.name for t in tools}
    for tool_name in ("library_list", "library_show", "library_add", "library_remove"):
        assert tool_name in names, f"MCP tool '{tool_name}' missing — register via `@mcp.tool()`"


_BASELINE_PATH = Path(__file__).resolve().parent / "api_triple_surface_grandfathered.txt"

# Endpoints consciously REST-only (admin mutations, internal, webhooks). Reason
# required. New endpoints go here OR in _COHORT — never silently.
_WORKFLOW_RUN_CARD_REASON = (
    "a Run card in a person's chat: the agent shows it through the `workflow_run_offer` MCP tool and the "
    "person's own click starts the run; from a terminal the person starts it directly with `agnes workflow "
    "run`, `test-run` or `form submit`, so a CLI copy of the card would offer nothing a command does not"
)
_CHAT_CONNECTION_REASON = (
    "a card in a person's chat: the agent reads and shows it through the `connections_list` and "
    "`connection_offer` MCP tools, and the person's own click in the browser connects, attaches or asks an "
    "admin. From a terminal the person lists, attaches, detaches and asks with `agnes agent connection "
    "list|attach|detach|request-access` (`?agent=`); no MCP tool attaches or asks, so a "
    "model never widens an agent's connections"
)
_ADOPTION_REASON = (
    "admin-only Adoption dashboard — web UI only, no CLI/MCP analogue "
    "(read-only aggregates rendered as cards/charts in the browser)"
)
_PROMPTS_REASON = (
    "admin-only managed-prompt editor (#622) — web UI only at /admin/prompts, "
    "no analyst CLI/MCP analogue (mirrors the grandfathered "
    "/api/admin/{welcome,workspace-prompt}-template editors)"
)
_AGENT_PROMPT_BINDING_REASON = (
    "admin-only operator action binding an agent's system prompt to a file in the Initial "
    "Workspace Template repo — driven by the 'Agent prompts' card on /admin/prompts, with no "
    "analyst CLI/MCP analogue by design (an analyst must not rebind another user's agent). The "
    "owner-facing side is the read-only prompt the /agents builder renders from `prompt_binding`."
)
_IW_SYNC_IF_CONFIGURED_REASON = (
    "admin-web/scheduler-only nightly auto-sync wrapper (#622 Slice 3 PR-B) — "
    "the scheduler sidecar POSTs it via SCHEDULER_API_TOKEN; no analyst "
    "CLI/MCP analogue, mirrors the manual /sync route's exemption"
)
_STORE_DRYRUN_REASON = (
    "Store upload-wizard helper (#317) — pre-submit dry-run that previews "
    "guardrail findings in the /store/new web form before the real "
    "POST /api/store/entities. No analyst CLI/MCP analogue (mirrors the "
    "grandfathered /api/store/entities/preview wizard step); the real "
    "create endpoint carries the triple-surface contract."
)
_TRUST_LINE_REASON = (
    "Publisher + verification (v104) — human judgment made while READING the "
    "item on its detail page, not a programmable query. An admin decides to "
    "publish something as the organization, or to verify it, having just looked "
    "at what it does; a bare `agnes admin verify <id>` would invite exactly the "
    "rubber-stamping this design removes (a badge nobody audited is what the "
    "old permanent 'In review' queue amounted to). The verification axis is "
    "also opt-in per instance (`store.verification_enabled`, default false), so "
    "on most instances the verbs would not exist at all. The READ side IS "
    "surfaced everywhere: publisher_kind / verification_state ride the store "
    "entity and marketplace item payloads that `marketplace_search` / "
    "`marketplace_detail` already expose, and the ?publisher / ?verification "
    "facets narrow the same listings."
)
_COLLECTIONS_FILES_REASON = (
    "Collections file endpoints (Slice 2) — multipart upload has no MCP/JSON "
    "analogue (binary body), reachable via `agnes collections upload`; file "
    "listing is folded into the collection_get MCP tool + `agnes collections "
    "show`; file deletion is a maintenance mutation with no analyst CLI/MCP "
    "analogue. The collection read surfaces carry the triple-surface contract."
)
_LIBRARY_RAW_REASON = (
    "`…/raw` serves a file's original stored bytes: inline for the browser to draw (image/PDF), as an "
    "attachment for everything else. The CLI has `agnes collections download`, which writes those bytes "
    "to disk, but there is no JSON or MCP analogue of a byte stream, and an agent that wants the file's "
    "content has `collection_file_read` / `agnes collections cat`, which read the sibling `…/preview` "
    "endpoint. That endpoint is NOT exempt: it carries the triple-surface contract in _COHORT above, so "
    "removing either surface fails this test rather than passing silently. `…/preview` returns one page "
    "(_PREVIEW_MAX_CHARS) at a time and pages via `offset` / `next_offset`, so both readers reach the "
    "whole file through it."
)
_ISSUE_SCREENSHOT_REASON = (
    "the issue screenshot is a raw PNG body: PUT uploads bytes the browser captured, GET streams "
    "them back for the browser to draw — neither has a JSON analogue for MCP, and the CLI attaches "
    "a file through `agnes issue report --screenshot` against the same PUT (binary-body precedent: "
    "_COLLECTIONS_FILES_REASON / _LIBRARY_RAW_REASON)"
)


_ISSUE_ATTACHMENT_REASON = (
    "a file that came with a synced support comment: GET streams raw bytes for the browser to "
    "draw inline in the thread, so there is no JSON analogue for MCP. Nor is there anything for a "
    "CLI to do with it — the id only exists inside a comment body this instance rendered, and the "
    "thread that names it is already reachable through `agnes issue show` (binary-body precedent: "
    "_ISSUE_SCREENSHOT_REASON)"
)


_ISSUE_UPLOAD_REASON = (
    "a file a reporter attached to their own comment: POST takes the raw bytes with an explicit "
    "content type (which is what stands in for a CSRF token — see the route's docstring) and GET "
    "streams them back for the browser to draw in the thread, so neither has a JSON analogue for "
    "MCP. Nor is there anything for a CLI to do with it: the surface that picks the files is the "
    "reply box, the id is minted by the POST, and the thread that carries them is already "
    "reachable through `agnes issue show` (binary-body precedent: _ISSUE_ATTACHMENT_REASON). "
    "DELETE is the uploader taking back a file that has not left the instance, a control on the "
    "strip the same reply box painted; with no CLI or MCP way to attach a file there is none to "
    "take one back either"
)


_AUTHORING_SUGGESTIONS_REASON = (
    "Authoring-studio suggestion queue (v80) — web-form/admin-moderation flow. "
    "Non-admins submit a proposed create payload from the /admin/studio/{domain} "
    "builder and admins approve/reject from the moderation UI. No analyst "
    "CLI/MCP analogue (mirrors the grandfathered /api/memory-domain-suggestions "
    "moderation queue); the real domain create endpoints carry the contract."
)
_BUILTIN_DISABLE_REASON = (
    "admin-only per-plugin disable toggle — web UI at /admin/marketplaces plus "
    "`agnes admin marketplace disable-plugin/enable-plugin` (parity case in "
    "tests/test_cli_api_parity.py). Deliberately never MCP-exposed: an "
    "agent-invokable instance-wide kill switch over served plugins is a "
    "privilege-escalation seam, not a convenience."
)
_REPORTS_REASON = (
    "admin-only marketplace usage digest — read-only JSON feed for an external "
    "rendering pipeline (e.g. n8n), consumed over HTTP with a PAT. No analyst "
    "CLI/MCP analogue (mirrors the grandfathered /api/admin/adoption dashboard "
    "aggregates)"
)
_MCP_CONNECT_REASON = (
    "user-facing PAT generator for headless MCP clients (Cursor, Copilot) — "
    "web UI flow that issues a connector token and returns ready-to-paste config "
    "snippets; no CLI/MCP analogue (the PAT it creates IS the MCP credential)"
)
_SOURCE_CONNECTIONS_CRUD_REASON = (
    "named source-connection CRUD sub-paths (multi-project Keboola, #731) — "
    "GET/PUT/DELETE /{id} and PUT/DELETE /{id}/secret and POST /{id}/test are "
    "reachable via `agnes admin connection add/remove/test`; the list path carries "
    "the triple-surface contract in _COHORT"
)
_SEMANTIC_MODELS_ADMIN_REASON = (
    "admin CRUD over the canonical Ossie semantic-model registry (open "
    "semantic-layer contract, Task 10) — creating/renaming/deleting a "
    "hand-authored document is an admin action. Reachable via `agnes admin "
    "semantic list/show/import/delete`; no MCP analogue by design — an "
    "agent's read path is `semantic_model_search`/`semantic_model_get` "
    "(paired with the public, resource-gated export endpoint in _COHORT "
    "above) and its write path is `apply_semantic_model`, not the admin "
    "corpus-management surface, mirroring the /api/admin/data-packages and "
    "/api/admin/metrics admin-CRUD precedent. Scoped to THESE two paths "
    "since #1707: detach/reattach, the package links and semantic-sources "
    "are now triple-surface in _COHORT."
)
_BROKER_REASON = (
    "chat sandbox secret broker (2026-07-14 incident hardening) — internal "
    "sandbox->server routes, ticket-gated (not user auth); the in-sandbox "
    "loopback relay is the only caller. No analyst CLI/MCP analogue."
)
_AGENT_DETAIL_REASON = (
    "single-agent detail/update/delete (agent-api V1a) — DELETE is reachable "
    "via `agnes agent delete`; PUT is reachable via `agnes agent update`. "
    "GET has no dedicated CLI verb (`agnes agent show` reads from the list "
    "response, `/api/v1/agents` in _COHORT, rather than this id route). "
    "No MCP analogue by design: `agent_list` already covers read, and "
    "updating/deleting one's own agent profile is a deliberate, low-frequency "
    "admin action better done interactively (CLI/web) than via an "
    "agent-callable tool."
)
_AGENT_SCOPE_REASON = (
    "agent resource-scope grant (agent-api V1a) — reachable via `agnes agent "
    "scope set`. No MCP analogue by design: scope is a permission grant (what "
    "data/plugins/connections/memory the agent may touch), and widening an "
    "agent's own access must stay an interactive, human-witnessed action, "
    "never something reachable through a tool call."
)
_AGENT_TOKENS_REASON = (
    "agent PAT issuance (agent-api V1a) — reachable via `agnes agent token`. "
    "No MCP analogue by design (per the agent-api V1a spec): minting a "
    "long-lived credential must stay an interactive, human-witnessed action — "
    "an agent must never be able to mint its own (or another agent's) PAT "
    "through a tool call."
)
_AGENT_CREDENTIALS_REASON = (
    "agent credential vault (autonomous coding agents design §A) — reachable "
    "via `agnes agent credential list|set|remove`. No MCP analogue by design: "
    "credential provisioning stays human-witnessed. An agent must never be "
    "able to store, rotate, remove or enumerate its own (or another agent's) "
    "credentials through a tool call — the same posture as _AGENT_TOKENS_REASON."
)
_AGENT_JOBS_REASON = (
    "agent-runtime background-job poll (agent-api V1a) — reachable via "
    "`agnes agent ask`'s own polling loop after a 202 degrade, not a "
    "standalone CLI subcommand. `agent_ask` itself stays deliberately "
    "sync-only and never polls jobs in a loop (a tool call blocking on a "
    "poll loop is a poor fit for a chat turn) — but a single, non-blocking "
    "status/result read of a job the caller owns IS an MCP tool "
    "(`agent_job_get`, the non-admin counterpart to `admin_job_get`), so "
    "this stays _EXEMPT rather than _COHORT only for the missing standalone "
    "CLI verb, not for a missing MCP surface."
)
_AGENT_JOB_FILES_REASON = (
    "agent-runtime job output files (TEAG-234) — extends the job-read family "
    "above (_AGENT_JOBS_REASON) to the files a one-shot `agent_ask` run wrote "
    "under `outputs/`. Same posture: reachable via the same 'ask, then poll "
    "the job' loop, no standalone CLI subcommand, but a real MCP tool exists "
    "for both the list (`agent_job_files`) and the download "
    "(`agent_job_file_download`) leg. The download leg is NOT "
    "_AGENT_ARTIFACTS_REASON's binary-byte-stream exemption: its MCP tool "
    "self-calls the REST download route and returns a JSON body (bytes "
    "inlined base64 under a small size cap, else a `download_url` + "
    "metadata pointing back at it) — a JSON-shaped tool result, never the "
    "raw byte-stream the REST route itself serves."
)
_AGENT_SHARED_FILE_REASON = (
    "unauthenticated signed-link download of an agent-produced file — the URL "
    "is minted by `POST /api/v1/sessions/{session_id}/files/link` (CLI: `agnes "
    "agent file --link`, MCP: the signed `download_url` of "
    "`agent_session_file_download`) and is meant to be opened in a browser, so "
    "it has no CLI verb or tool of its own"
)
_AGENT_CONVERSATION_REASON = (
    "agent conversations — the caller's own main conversation with an agent "
    "(ensure/read/mark-read). The CLI reaches the ensure route through "
    "`agnes chat <slug>`, which resumes the conversation and streams every "
    "turn over the session routes; the listing is `agnes chat conversations` "
    "and the read marker `agnes chat conversation read <slug> --seq N` (`unread <slug>` sets it back). No MCP analogue by design: the conversation is a "
    "person-to-agent surface whose turns are an open SSE stream, not a "
    "request/response tool call an MCP client can await"
)
_AGENT_PAUSE_REASON = (
    "pausing and resuming an agent — an owner control. The CLI reaches it through "
    "`agnes agent pause|resume <agent>`. No MCP analogue by design: a pause is the owner's brake on the agent, "
    "so an agent tool that could set or lift it would defeat it, and the routes refuse every sandbox and agent "
    "credential"
)
_AGENT_TASK_OWNER_REASON = (
    "an agent's tasks as the owner manages them (list/cancel/retry). The CLI reaches them through "
    "`agnes agent task list|cancel|retry`. No MCP analogue by design: an agent tool that could cancel or retry "
    "its own tasks would defeat the owner's control over them, and the routes refuse every sandbox and agent "
    "credential"
)
_AGENT_TASK_SESSION_REASON = (
    "the running agent's own task tools (`task_continue`, `agent_task_list`) - a sandbox-internal RPC "
    "reachable only by a live unattended run's own session-scoped credential, so it has no CLI verb; the "
    "person and agent come from the session, never from the request"
)
_AGENT_QUESTION_OWNER_REASON = (
    "an agent's contact list as the owner manages it (list/add/remove). The CLI reaches it through "
    "`agnes agent contact list|add|remove`. No MCP analogue by design: the list is the owner's consent for "
    "the agent to share what it worked on with a person, so an agent tool that could extend it would defeat "
    "the consent, and the routes refuse every sandbox and agent credential"
)
_AGENT_QUESTION_ANSWER_REASON = (
    "a person's answer to a question an agent asked them. The CLI reaches it through "
    "`agnes agent question answer`. No MCP analogue by design: only the addressee may answer, and an agent "
    "tool that could answer would let an agent answer its own question; the route refuses every sandbox and "
    "agent credential"
)
_AGENT_QUESTION_ASK_REASON = (
    "the running agent's own `ask_contact` tool - a sandbox-internal RPC reachable only by a live unattended "
    "run's own session-scoped credential, so it has no CLI verb; the person and agent come from the session"
)
_AGENT_TOPIC_REASON = (
    "agent topics — a person's own topics with an agent (list/create/rename/"
    "close/reopen/mark-read/continue/delete). The CLI reaches them through `agnes chat topics` "
    "and `agnes chat topic new|rename|close|reopen|read|continue|delete`. No MCP analogue by design: topics are "
    "a person-to-agent surface next to the conversation, whose turns are an "
    "open SSE stream"
)
_CHAT_CHANNEL_REASON = (
    "team channels (Chat Channels) — membership, threads, messages and the agent's turns, managed by "
    "`agnes channel …` (and `agnes admin channel …` for the instance-wide list, archive and delete). "
    "No MCP tool by design in this version: management is a person's act, and posting or reading as an "
    "MCP client acting for its person is later work"
)
_AGENT_MESSAGE_REASON = (
    "the running agent's own messaging tool (`message_agent`) — a sandbox-internal "
    "RPC reachable only by a live turn's own session-scoped credential, so it has "
    "no CLI verb (a terminal is not an agent conversation); the same call is the "
    "`message_agent` MCP tool for session-bound callers, and the sending agent and "
    "person come from the session, never from the request"
)

_AGENT_POST_REASON = (
    "the running agent's own posting tool (`post_to_conversation`) — a "
    "sandbox-internal RPC reachable only by a live turn's own session-scoped "
    "credential, never a durable credential an analyst holds at a terminal, "
    "so it has no CLI verb; the same call is the `post_to_conversation` MCP "
    "tool for session-bound callers (the embedded engine's sessions), and the "
    "person and agent come from the session, never from the request"
)
_STANDING_INSTRUCTION_REASON = (
    "a person's own standing instructions for an agent (list/add/edit/remove/undo/share). The CLI reaches "
    "them through `agnes agent instructions`. No MCP analogue by design: an agent tool that wrote them "
    "outside the server-controlled capture of the person's own message would be the bypass the capture "
    "gate exists to close, and the routes refuse every sandbox and agent credential"
)
_INSTRUCTION_REVISION_REASON = (
    "the history of an agent's own instructions and restoring an earlier version (owner, or an admin reading). "
    "The CLI reaches them through `agnes agent revisions list|show|restore`. No MCP analogue by design: "
    "rewriting what an agent is told is owner configuration of the agent's identity, never an action an agent "
    "invokes"
)
_STANDING_INSTRUCTION_CAPTURE_REASON = (
    "the running agent's trigger for recording the standing instruction a person just gave in the turn it is "
    "answering (`remember_standing_instruction`) - a sandbox-internal RPC reachable only by a live turn's own "
    "session-scoped credential, so it has no CLI verb; the server reads the person's own message, never text "
    "the agent supplies"
)
_AGENT_SESSION_REASON = (
    "agent-as-API multi-turn sessions (agent-api V1b Task 4) — session "
    "create/history/cancel/delete around a Server-Sent Events turn stream. "
    "No MCP analogue by design: the `/messages` turn is an open SSE response "
    "(AG-UI event vocabulary), not a request/response tool call an MCP "
    "client can await, and cancel/delete are lifecycle controls over that "
    "same long-lived stream rather than a discrete query or action. "
    "`agnes chat <slug>` (agent-api V1c) IS a CLI surface for three of these "
    "four routes: it POSTs `/api/v1/agents/{slug}/sessions` to open a "
    "session, streams every turn through `/messages`' SSE, calls `/cancel` "
    "on Ctrl-C, and best-effort `DELETE`s the session on exit — so this "
    "group is not `_COHORT`-eligible for a different reason than 'no CLI': "
    "`_COHORT` models a discrete one-shot subcommand per route (like `agnes "
    "agent ask` for `/responses`), and `agnes chat` is a REPL wrapping this "
    "whole stream, not four separate commands — plus there is still no MCP "
    "analogue for any of them, and `_COHORT` requires both. The one route in "
    "this group `agnes chat` genuinely never calls is `GET "
    "/api/v1/sessions/{session_id}` (read back state + full history) — the "
    "REPL renders its own live transcript from the SSE stream as it "
    "arrives and never re-fetches history from the server, so that leg "
    "really is CLI-unreached, unlike its three siblings above."
)
_AGENT_WEBHOOKS_REASON = (
    "outbound agent webhook registration (agent-api V1b Task 6) — owner-scoped "
    "standing-config CRUD (register/list/revoke an HTTPS callback URL + HMAC "
    "secret for job.completed/job.failed notifications), explicitly named in "
    "CONTRIBUTING.md's API-coverage exemption list alongside health checks and "
    "OAuth callbacks ('health checks, webhooks, OAuth callbacks, and internal/"
    "SSE routes'). Reachable via `agnes agent webhooks list/add/delete` "
    "(Task 8). No MCP analogue BY DESIGN, permanently: minting a webhook "
    "secret and pointing this server's outbound network identity at an "
    "arbitrary URL is an SSRF-sensitive, human-witnessed action, never "
    "something an agent tool call should be able to trigger on its own "
    "registration — this is a standing-config exemption, not a landed-later "
    "gap."
)
_AGENT_TRIGGERS_REASON = (
    "inbound agent triggers (autonomous-coding-agents design §C, "
    "docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md) — "
    "owner-scoped standing-config CRUD, reachable via `agnes agent trigger "
    "list/create/delete/rotate/deliveries`. No MCP analogue by design: the "
    "routes mint and return a signing secret exactly once and arm a public, "
    "session-less entry point that starts UNATTENDED runs on the owner's "
    "behalf — a human-witnessed action, the same self-service-authority-"
    "widening class as _AGENT_SCHEDULES_REASON below."
)

_AGENT_SCHEDULES_REASON = (
    "scheduled agent runs (agent-schedules design, "
    "docs/superpowers/specs/2026-08-17-agent-schedules-design.md) — "
    "owner-scoped standing-config CRUD, same posture as "
    "_AGENT_WEBHOOKS_REASON above: reachable via `agnes agent schedule "
    "list/add/remove/enable/disable`. No MCP tool creates, edits or removes "
    "one by design: a schedule grants an agent UNATTENDED future runs on "
    "the owner's behalf, which must stay an interactive, human-witnessed "
    "action — an agent tool call that could give itself new autonomous "
    "cadences is the same self-service-authority-widening class "
    "_AGENT_TOKENS_REASON and _AGENT_SCOPE_REASON already exempt. The one "
    "agent-facing tool, `agent_schedule_propose`, only records an inert "
    "proposal (_AGENT_SCHEDULE_PROPOSALS_REASON); the schedule exists once "
    "the owner presses Create in a browser."
)
_AGENT_SETTINGS_CHANGES_REASON = (
    "changes an agent's settings from a chat session: the change needs that session's credential and, to apply at "
    "once, the owner's verified live turn, which a terminal never holds; the same call is the `agent_settings_update` "
    "and `agent_settings_undo` MCP tools (`agent_settings_withdraw` takes back a card the agent proposed by mistake "
    "in the same chat, `agnes agent settings-change withdraw` from inside that chat's turn), the owner's browser decides a proposal or undoes a change on the chat card, "
    "the CLI lists, shows, confirms, declines and undoes them with `agnes agent settings-change`, "
    "and a person changes an agent from the CLI with `agnes agent update` "
    "(`PUT /api/v1/agents/{agent_id}`), which also sets an agent's place and the agent-led unit it leads "
    "(`--parent-agent`, `--unit`, `--backup`, `--leads-unit` and their `--clear-` forms). No MCP tool "
    "confirms a proposal: a model never approves its own widening. The history reads (the list and one change) "
    "are the owner's audit trail, on the web and in `agnes agent settings-change list|show`, and have no MCP tool "
    "on purpose: a connector model reads an agent's current setup with `agent_settings_get` and the outcome of its "
    "own change from `agent_settings_update`, so it needs no replay of what earlier changes did"
)

_AGENT_SCHEDULE_PROPOSALS_REASON = (
    "schedule proposals (ADR docs/adr/0014-agent-proposed-schedules.md) — "
    "an agent proposes a recurring run from the owner's live web chat "
    "(`agent_schedule_propose` mirrors `POST /api/v1/agent-schedule-"
    "proposals` and `agent_schedule_list` mirrors `GET /api/v1/agent-"
    "schedule-proposals/schedules`, which the session credential reaches "
    "and only a live owner turn is admitted by; the proposal covers "
    "create, update, pause, resume and delete). Reading, confirming, declining and "
    "undoing a proposal are browser-only on purpose: confirm, decline and undo refuse every "
    "chat-sandbox credential, PAT and MCP connector token, because a CLI or "
    "MCP confirm would let the agent grant itself unattended runs. No CLI "
    "command by design: the owner confirms on the confirmation page."
)
_AGENT_RUN_ACK_REASON = (
    "marking an agent run's question or failure as SEEN (agent-operations-"
    "surface design, wave 1). The run READS are triple-surface — "
    "`agnes agent runs`/`agent runs --attention`/`agent run`, and the "
    "`agent_runs`/`agent_run_get`/`agent_attention` MCP tools — so this is "
    "not a landed-later gap; only the acknowledge write is exempt, and "
    "permanently. Acknowledging is a READER's gesture ('I have seen this'), "
    "which makes it a UI affordance rather than an operation: its whole "
    "value is that a human looked. Handing an agent a tool to clear its own "
    "failure notice would let it silence the signal that it needs "
    "attention — the same self-service-authority-widening class "
    "_AGENT_SCHEDULES_REASON and _AGENT_TOKENS_REASON already exempt, and "
    "here the thing widened is the owner's own visibility."
)
_AGENT_SCHEDULES_RUN_DUE_REASON = (
    "scheduled agent runs — the admin/scheduler-driven sweep (agent-schedules "
    "design). Mirrors the grandfathered `/api/scripts/run-due`: an internal "
    "sweep trigger the scheduler sidecar POSTs on a fixed cadence "
    "(`agents:run-due`, gated on `SCHEDULER_AGENT_SCHEDULES`), not an "
    "analyst-facing action — no CLI/MCP analogue."
)
_AGENT_ARTIFACTS_REASON = (
    "agent-as-API sandbox artifact harvest/download (agent-api V1b Task 5). "
    "No MCP analogue by design: the download route is a binary byte-stream "
    "response (arbitrary file content + Content-Disposition), not a "
    "JSON-shaped tool result an MCP client can consume — mirrors the "
    "existing `/api/knowledge/artifacts/{corpus_id}/download` exemption. "
    "The LIST route has a CLI caller (AG-UI approvals spec, 2026-09-15): "
    "`agnes chat --jsonl` drives it with an `artifacts` op that GETs it "
    "after `TURN_END` so a client can discover what the turn produced. It is "
    "still not `_COHORT`-eligible — like its `/messages` sibling it is one "
    "leg of a single long-lived session flow rather than a discrete "
    "subcommand, and there is still no MCP analogue, which `_COHORT` "
    "requires as well. The DOWNLOAD route stays CLI-unreached and "
    "MCP-ineligible on its own terms, unaffected by the LIST route's CLI "
    "leg: a binary byte-stream response is not a JSON-shaped tool result, "
    "mirroring the existing "
    "`/api/knowledge/artifacts/{corpus_id}/download` exemption."
)
_AGENT_APPROVAL_REASON = (
    "answering a pending approval card raised inside an agent-API session's "
    "own in-flight turn (AG-UI approvals spec, 2026-09-15). A HUMAN "
    "AUTHORIZATION channel, not a discrete query or action: the route exists "
    "only for the seconds a specific `request_id` is parked on the SSE stream "
    "a caller is already holding open, and `agnes chat` drives it from "
    "inside that same stream — the REPL renders the card and reads the "
    "decision inline, and `agnes chat --jsonl` has an `approve` op — rather "
    "than as a standalone subcommand, the same shape _AGENT_SESSION_REASON "
    "already exempts for its `/messages` sibling. No MCP analogue, "
    "permanently: an agent tool call that could approve its own gated tool "
    "call is authority widening of exactly the kind _AGENT_TOKENS_REASON and "
    "_AGENT_SCOPE_REASON exempt."
)
_AGENT_QUESTION_REASON = (
    "answering a pending AskUserQuestion card on an agent-API session "
    "(AG-UI approvals spec, 2026-09-15). A CLIENT INTERACTION channel, same "
    "shape as _AGENT_APPROVAL_REASON above: valid only while a specific "
    "`request_id` is parked on an open SSE stream, and `agnes chat` drives "
    "it from inside that stream — the REPL renders numbered question cards "
    "inline, and `agnes chat --jsonl` has an `answer` op — rather than as a "
    "standalone subcommand. No MCP analogue: an agent answering the "
    "question it just asked a human is not an interaction, it is the absence "
    "of one."
)
_AGENT_MEMORY_WRITE_REASON = (
    "the 'remember' write (agent-api V1c Task 4) — an in-sandbox agent's own "
    "write into its private memory notebook, called by the agent itself "
    "against ITS OWN running session, never by an interactive human caller "
    "choosing among agents/sessions. Its MCP leg is the `remember` foundation "
    "tool, which takes no session argument: the session is read from the "
    "`chat_session_id` claim of a token Agnes minted for that chat session, "
    "and the tool calls the same write function in-process "
    "(`app/api/agent_memory.py::write_memory`). A caller without that claim "
    "is refused, so the cross-agent-same-owner poisoning path the route's "
    "`403 session_mismatch` check closes stays closed. The route stays here "
    "rather than in _COHORT because _COHORT requires a CLI command as well, "
    "and there is none by design: the agent calls this path itself; there is "
    "nothing for a human-facing CLI command to do here (unlike the "
    "create/messages/cancel legs of `/api/v1/sessions/{id}/*`, see "
    "_AGENT_SESSION_REASON)."
)
_AGENT_MEMORY_ADMIN_REASON = (
    "owner-facing memory management (agent-api V1c Task 5) — inspect/"
    "approve/archive/delete over an agent's private memory notebook, the "
    "management-surface counterpart to the 'remember' tool "
    "(_AGENT_MEMORY_WRITE_REASON above). Reachable via `agnes agent memory "
    "list/approve/archive/delete` (Task 7) — a CLI surface, not a _COHORT "
    "entry: _COHORT requires BOTH a CLI command and an MCP tool, and this "
    "route deliberately has no MCP analogue, permanently. Reviewing and "
    "approving what an agent is allowed to 'remember' about itself must "
    "stay an interactive, human-witnessed action — never something an "
    "agent's own tool call (or a tool call issued on a human operator's "
    "behalf against an arbitrary agent) can reach — mirrors the same "
    "posture as _AGENT_SCOPE_REASON and _AGENT_TOKENS_REASON above."
)

_DATA_APPS_SECRETS_REASON = (
    "setting a hosted app's secret value is a vault write: CLI-reachable via "
    "`agnes app secrets set` (hidden prompt or --from-stdin, never argv), "
    "`agnes app secrets copy-from-live` (live app to its draft, inside the vault) and "
    "deliberately never MCP-exposed per the 'admin credential-provisioning "
    "writes' standing exemption in CONTRIBUTING.md - an agent-invokable tool "
    "that stores a credential is a privilege-escalation seam. The same paths' "
    "GET (names only) and DELETE are in _COHORT as `data_app_secrets_list` / "
    "`data_app_secret_unset`."
)
_LIBRARY_MOVE_REASON = (
    "Backs the Library's drag-and-drop: moving a file between collections is a "
    "direct-manipulation gesture on the /library table, not a command an analyst "
    "would type. The CLI/MCP equivalent of reorganising files is re-uploading "
    "into the intended collection, which already has surfaces."
)

_MCP_BUILDER_TURN_REASON = (
    "one turn of the /admin/mcp-sources/new builder's CONVERSATION — web-UI"
    "-only for the same reason as its three siblings. It writes nothing, its "
    "inputs are the page's own transient state (the transcript and the unsaved "
    "connection panel), and its output is a patch for the admin to review, not "
    "a resource. The source it helps produce is created through POST "
    "/api/admin/mcp-sources, which has its own coverage."
)
_MCP_PREVIEW_INTROSPECT_REASON = (
    "pre-flight for the builder: dials a connection the admin has TYPED and "
    "returns its tool list, writing nothing — the same relationship to POST "
    "/mcp-sources that /entities/preview has to POST /entities, and exempt for "
    "the same reason. A CLI or MCP caller registering a source has the "
    "registered {source_id}/introspect available to it, which is the analogue "
    "that exists; this one is only useful to a surface holding an unsaved form."
)
_PACKAGE_BUILDER_TURN_REASON = (
    "one turn of the data-package drawer's CONVERSATION — web-UI-only, same "
    "shape as the two builder-turn endpoints above. It writes NOTHING and has "
    "no `apply` flag at all: creating a package writes GRANTS, so a turn only "
    "ever proposes into the open drawer and the admin presses Create having "
    "seen the access matrix. Its inputs are the drawer's transient state; its "
    "output is a proposal, not a resource. The package itself is created "
    "through POST /api/admin/data-packages, which is grandfathered above."
)

_SEMANTIC_MODEL_BUILDER_TURN_REASON = (
    "one turn of the /semantic-layer/new builder's CONVERSATION — web-UI-only "
    "for the same reason as its four siblings above. It writes nothing (a "
    "semantic model has no row until Save — the draft lives in the author's "
    "browser), and its output is a patch the page merges into that draft for "
    "review, not a resource. Its inputs are the page's own transient state "
    "(the transcript, the unsaved draft) plus server-fetched grounding "
    "candidates (the caller's readable registered tables, and a named "
    "dataset's real columns) that a CLI invocation would have to invent or "
    "re-derive. The model it helps produce is created through POST "
    "/api/semantic-models/apply, which has its own coverage; the grounding "
    "reads themselves (registered tables, column schema) are already "
    "reachable via `agnes catalog`/`agnes schema`."
)

_ENTITY_PREVIEW_AGENT_REASON = (
    "points the caller's single scratch agent at the agent TEMPLATE they are "
    "drafting on /skills and returns its slug, so the builder's Preview tab "
    "can open a normal chat session against it. Web-UI-only: it exists to "
    "back an in-page tab, it creates no resource anyone can address (the row "
    "is `status='scratch'` and filtered out of every list — see "
    "src/repositories/agents.py::list_for_user), and it is idempotent per "
    "user rather than a thing you can have many of. The CLI/MCP way to try a "
    "template is to install it and run the resulting agent, which "
    "/api/v1/agents/{slug}/responses already covers."
)

_ENTITY_BUILDER_TURN_REASON = (
    "one turn of the /skills builder's CONVERSATION — web-UI-only for the "
    "same reason as its /agents sibling above. It is not an operation on a "
    "Library entity: it writes NOTHING (there is no row yet — the draft lives "
    "in the author's browser until Save to Library), and it returns a patch "
    "the page merges into that draft for the author to review. Its inputs are "
    "the page's own transient state — the transcript so far and the unsaved "
    "draft — which a CLI invocation would have to invent, and its output is "
    "not a resource. The thing it helps produce is created through "
    "POST /api/store/entities, which has its own coverage."
)

_SHARE_REQUESTS_ADMIN_REASON = (
    "Track C6 agent-sharing approval queue — web-only. The underlying write "
    "is the exact same `resource_grants` row `PUT /api/sharing/{resource_type}/"
    "{resource_id}` writes directly for an admin actor (or once a queued "
    "request is approved) — THAT endpoint's own CLI/MCP surface landed via "
    "`agnes app share` / `data_app_share` for the `data_app` resource type "
    "(TCRD-291), so approve/reject here only decides a QUEUED instance of a "
    "write that already has a CLI/MCP path elsewhere. The queue itself has no "
    "analyst-facing use — it exists purely so an admin can review a "
    "non-admin owner's agent-share request, a decision made from the admin "
    "moderation hub (`/admin/store`), never scripted. No CLI/MCP vocabulary "
    "is warranted for either the list or the approve/reject verbs."
)

_DATA_APPS_PREVIEW_GRANT_REASON = (
    "preview-grant mints the in-chat iframe cookie for the web chat surface; chat-only, no CLI/MCP analogue (spec §7)"
)
_OAUTH_CONNECT_BROWSER_REASON = (
    "outbound MCP OAuth sources connect flow (2026-07-30 spec §3, PR 2) — a "
    "browser-navigation OAuth authorize/callback pair, explicitly named in "
    "CONTRIBUTING.md's API-coverage exemption list alongside health checks "
    "and webhooks ('health checks, webhooks, OAuth callbacks, and "
    "internal/SSE routes'). `agnes mcp connect <source>` opens the "
    "authorize URL in the user's own browser but there is no MCP tool "
    "analogue — a tool call cannot open a browser or receive a 3rd-party "
    "redirect, and the flow is human-only (deny_principal) by design."
)
_OAUTH_DISCONNECT_REASON = (
    "outbound MCP OAuth sources disconnect (2026-07-30 spec §3, PR 2) — "
    "drops the caller's OWN stored token, deny_principal (human-only), same "
    "treatment as the grandfathered DELETE …/my-secret sibling on this same "
    "router: CLI-reachable (`agnes mcp disconnect`), no MCP tool. An "
    "agent-invokable tool that could sever its owner's upstream credential "
    "out from under a live session is the same class of self-service "
    "identity operation the my-secret endpoints were never MCP-exposed for."
)
_SOURCE_CREDENTIAL_DISCONNECT_REASON = (
    "source-credential disconnect (source-native permissions Phase 1) — drops "
    "and revokes the caller's OWN delegated Google credential, human-only "
    "(deny_principal + resolve_passthrough_human). CLI-reachable (`agnes "
    "sources disconnect bigquery`), no MCP tool, on the same reasoning as "
    "_OAUTH_DISCONNECT_REASON: an agent-invokable tool must not be able to "
    "sever its caller's source credential mid-session."
)
_MCP_SOURCE_GRANT_REASON = (
    "grant/revoke every tool of one MCP source to a group — an RBAC widening "
    "write. Reachable via `agnes admin mcp source grant [--revoke]`; "
    "deliberately never MCP-exposed, on the same reasoning as the standing "
    "credential-provisioning exemption in CONTRIBUTING.md: a tool an agent can "
    "call that widens which tools a group may call is a privilege-escalation "
    "seam, and this one widens by the whole source at once"
)

_KEBOOLA_LOGIN_PROJECTS_REASON = (
    "select-mode Keboola project import — a continuation of the browser OAuth "
    "login, bound to a short-TTL vaulted stash of that login's access token. "
    "The CLI has no OAuth login to continue, and MCP exposure is ruled out by "
    "CONTRIBUTING.md → 'Standing exemption — admin credential-provisioning "
    "writes': the import mints + vaults upstream project credentials, exactly "
    "the privilege-escalation seam that paragraph names"
)
_SHARING_RULES_RUN_REASON = (
    "called from an agent's own live run with that run's session credential (the owner's Sharing Rules set "
    "from their own chat): the matching MCP tool is the surface. No CLI verb: a person at a terminal holds no "
    "running agent session"
)
_EXCHANGE_POLICY_REASON = (
    "whether other people's agents may ask yours: a person's consent, through `agnes agent exchange rules`. "
    "No MCP tool: the agent's side is `/api/v1/own-sharing-rules`, set only from a chat the owner types"
)

_KNOWLEDGE_IMPORT_REASON = (
    "Admin browser flow connecting Confluence for a knowledge import and reading what it holds: OAuth consent "
    "and callback, a write-only API token and client-secret store, the read-only inventory run, its cancel and "
    "report, and closing the import. No analyst CLI/MCP analogue: vault writes and credential connects are "
    "never MCP-exposed, and the inventory reads one organisation-wide Confluence under an admin's own "
    "Atlassian credential; admins use the Artifacts page panel."
)

_CHANNEL_CONTEXT_REASON = (
    "contributed channel context: what a person lends into a channel, the guard rails on it, and the owner's "
    "approvals and blocks. Listing, reading, adding and withdrawing one's own contributions and reading the "
    "guard-rail library are `agnes channel context …`; the owner's policy, blocks and approvals, batch and copy, "
    "and the guard-rail library writes have no CLI in this first release and are reached through the API and "
    "the web channel view. No MCP tool by design, the reads included: sharing one's own data into a channel, "
    "approving it and reviewing what one shares are a person's acts, never an agent's"
)
_CHANNEL_SEAT_REASON = (
    "for the agent of a channel or Collaborative Session only, with the per-turn seat token: reached from "
    "inside its sandbox through `agnes channel context …` / `agnes channel collab …`. No MCP tool: the seat "
    "token exists only inside that sandbox"
)
_HARNESS_LENDER_REASON = (
    "a lender's own view of their harness: what they could lend (to pick their scope) and every use the session "
    "made of it, on the session page and `agnes collab options|uses`. No MCP tool: choosing what to lend and "
    "checking its uses are the lender's own acts"
)
_COLLAB_SESSIONS_REASON = (
    "Collaborative Sessions: invite, cancel an invitation, accept or decline, and the lender's answers to "
    "guard-rail questions, with `agnes collab …` (promote and the guard-rails write share their paths with the "
    "list and guard-rails reads in _COHORT). The reads (list, show, your guard rails, the questions) are MCP "
    "tools; the approvals are not, by design: accepting an invitation and its guard rails, or answering a "
    "guard-rail question, is the lender's approval, which an agent must never give for its person"
)
_DIRECTORY_SOURCE_SECRETS_REASON = (
    "issuing a SCIM token hands out a credential, so it is never MCP-exposed (CONTRIBUTING.md's 'admin "
    "credential-provisioning writes' standing exemption); the CLI reaches it through `agnes admin directory "
    "source token`"
)
_UNIT_GROUPS_REASON = (
    "Admin access-group management, CLI-reachable via `agnes admin group create --from-unit` and `agnes admin group "
    "repoint`, and not an MCP tool, like every other `/api/admin/groups` route: who is in a group is an admin "
    "decision made in the web or the CLI, and an agent run reads groups through `directory_groups`"
)

_EXEMPT: dict[str, str] = {
    "/api/v2/marketplace/native-skill": (
        "web-only publishing status and admin approval key; external MCP clients use the Skills extension"
    ),
    "/api/workflow-steps/data/query": (
        "workflow step sandbox only: the agent of a running workflow step reaches it through the step's own "
        "`agnes mcp` tools (query_tables, search_collection, read_collection_file), and it refuses every other "
        "caller; a person reads the same data through `agnes query`, collections search and their MCP tools"
    ),
    "/api/workflow-steps/data/search": (
        "workflow step sandbox only: the agent of a running workflow step reaches it through the step's own "
        "`agnes mcp` tools (query_tables, search_collection, read_collection_file), and it refuses every other "
        "caller; a person reads the same data through `agnes query`, collections search and their MCP tools"
    ),
    "/api/workflow-steps/data/read": (
        "workflow step sandbox only: the agent of a running workflow step reaches it through the step's own "
        "`agnes mcp` tools (query_tables, search_collection, read_collection_file), and it refuses every other "
        "caller; a person reads the same data through `agnes query`, collections search and their MCP tools"
    ),
    "/api/workflows/connection-tools": (
        "web editor only: the diagram editor's tool picker lists the tools of one connection a person can see, with "
        "each tool's input schema and its read-only mark; an agent reads the same tools through the connection's "
        "passthrough tools and writes a workflow in YAML"
    ),
    "/api/workflows/{artifact_id}/edits/propose": (
        "Reached through MCP `workflow_edit_preview`, which falls back to it when a designer chat's own credential "
        "is refused on a service workflow; it answers only that workflow's designer chat session, whose credential "
        "a CLI never holds"
    ),
    "/api/admin/unit-groups": _UNIT_GROUPS_REASON,
    "/api/admin/unit-groups/preview": _UNIT_GROUPS_REASON,
    "/api/admin/unit-groups/{group_id}": _UNIT_GROUPS_REASON,
    "/api/data-apps/{slug}/code/commit": (
        "CLI-reachable via `agnes app code put`, deliberately never MCP-exposed: agents write an app's code "
        "through git, never through a tool"
    ),
    "/api/data-apps/{slug}/code/update": (
        "CLI-reachable via `agnes app code update`, deliberately never MCP-exposed: agents write an app's code "
        "through git, never through a tool"
    ),
    "/api/data-apps/{slug}/secrets/copy-from-live": _DATA_APPS_SECRETS_REASON,
    "/api/admin/directory/sources/{source}/scim-token": _DIRECTORY_SOURCE_SECRETS_REASON,
    "/api/directory/sources/{source}": (
        "Directory import job route — CLI-reachable via `agnes directory import`, deliberately never "
        "MCP-exposed: it answers only to a service account token scoped `directory-import:<source>`, which an "
        "agent run never holds; the admin tools are `admin_directory_import_plan` and `admin_directory_import_apply`"
    ),
    "/api/directory/sources/{source}/absences": (
        "Absences import job route — CLI-reachable via `agnes directory import-absences`, deliberately never "
        "MCP-exposed: it answers only to a service account token scoped `directory-import:<source>`, which an "
        "agent run never holds; the admin tool is `admin_directory_absences_import`"
    ),
    "/api/admin/artifact-guests/challenge-key/rotate": (
        "write-only vault action that replaces the guest sign-in key server-side and never returns it, "
        "deliberately never MCP-exposed per the 'admin credential-provisioning writes' standing exemption in "
        "CONTRIBUTING.md; the CLI reaches it through `agnes admin artifact-guests rotate-key`"
    ),
    "/api/artifacts/{artifact_id}/guests/{guest_id}": (
        "changing a guest's role, extending or removing a guest lets a person outside the organization in or "
        "widens what they may do, so a person decides it, never an agent's tool call; inviting (POST on the "
        "list path) is refused to agent credentials for the same reason and the MCP tool on that path only "
        "lists; the CLI reaches it through `agnes artifact guests role|extend|remove`"
    ),
    "/api/admin/artifact-data-approvals/{approval_id}/revoke": (
        "a decision an admin makes in a browser session (require_session_token + deny_non_human refuse every other "
        "credential), like allowing the data; the CLI and MCP only list approvals"
    ),
    "/api/admin/brain-artifacts/backfill": (
        "an admin's batch over every Final artifact nobody decided on, run in steps of up to 100 with a dry run; "
        "an operator step, not an agent's tool call; the CLI reaches it through `agnes admin brain-artifacts backfill`"
    ),
    "/api/admin/artifact-guests/end-sessions": (
        "an admin's emergency action that signs out every artifact guest at once; deliberately not an MCP tool so "
        "no agent can sign out every guest; the CLI reaches it through `agnes admin artifact-guests end-sessions`"
    ),
    "/api/artifacts/{artifact_id}/opened": (
        "open signal of the web app and the iPhone app for the person's own Recently opened history; CLI and agent reads must not count as "
        "opens, so there is no CLI or MCP analogue by design"
    ),
    "/api/artifact-ownership-transfers/{transfer_id}": (
        "the single-offer read behind the inbox panel and the artifact page banner; `agnes artifact transfer list` "
        "and `artifact_transfers` return the same fields for every pending offer, so one offer needs no separate "
        "CLI or MCP path"
    ),
    "/api/admin/data-apps/autoscaling/passes": (
        "the scheduler's trigger for the autoscaling pass, fired by the scheduler sidecar on the instance's own "
        "interval; an agent or person reads its outcome in the decisions and the admin notification, not by running it"
    ),
    "/api/admin/semantic-coverage/drafter-access": (
        "grants the semantic-drafter system group Data Packages; the CLI is `agnes admin semantic coverage "
        "grant-drafter`. No MCP analogue by design: widening data access stays a human-witnessed action"
    ),
    "/api/data-apps/labels": (
        "the label counts behind the Artifacts list's My labels folders; the CLI reads them with `agnes app labels` "
        "and an agent reads its own labels as `my_labels` on `data_apps_list`"
    ),
    "/api/marketplace/flea/{entity_id}/edit": (
        "the edit page's read of what its form pre-fills for the owner or an admin (metadata, current version, the "
        "review lock, lint advice); the CLI edits with `agnes store update` and reads the verdict with `agnes store "
        "status`, and an agent edits with `store_update`, so the page-only pre-fill needs no surface of its own"
    ),
    "/api/marketplace/flea/{entity_id}/viewer": (
        "the detail page's read of what its own reader may do with a flea item (the owner/admin menu, the review "
        "verdict, the version list); the CLI reads the verdict with `agnes store status` and an agent the item with "
        "`marketplace_detail`, and the actions behind the menu keep their own commands"
    ),
    "/api/workflows/{artifact_id}/webhook-trigger": (
        "the owner arms, shows and disarms the signed webhook that starts a workflow with `agnes workflow "
        "webhook-trigger show|arm|disarm`; no MCP tool, because an agent that could arm an entry point that starts "
        "runs with the owner's authority, or read where it listens, would be an abuse and exfiltration seam, on the "
        "same reasoning as `/api/workflows/{artifact_id}/event-webhook`"
    ),
    "/api/workflows/{artifact_id}/webhook-trigger/rotate-secret": (
        "the owner rotates the signing secret with `agnes workflow webhook-trigger rotate`; no MCP tool, on the "
        "same reasoning as `/api/workflows/{artifact_id}/webhook-trigger`"
    ),
    "/api/v1/workflow-triggers/{artifact_id}/fire": (
        "public inbound workflow-trigger receiver: system-to-system, admitted by the delivery's signature under the "
        "workflow's own secret, never a session or PAT; same webhook carve-out class as "
        "/api/v1/triggers/{trigger_id}/fire. No analyst CLI or MCP analogue, the outside sender is the only caller"
    ),
    "/api/workflows/{artifact_id}/event-webhook": (
        "the owner points a workflow's run events at an outside address with `agnes workflow event-webhook "
        "set|show|remove`; no MCP tool, because an agent that could redirect where a person's run events are "
        "delivered would be a data-exfiltration seam, on the same reasoning as the credential-provisioning exemption "
        "in CONTRIBUTING.md"
    ),
    "/api/workflows/{artifact_id}/event-webhook/rotate-secret": (
        "the owner rotates the signing secret with `agnes workflow event-webhook rotate`; no MCP tool, on the same "
        "reasoning as `/api/workflows/{artifact_id}/event-webhook`"
    ),
    "/api/workflows/{artifact_id}/event-webhook/reenable": (
        "the owner turns deliveries back on with `agnes workflow event-webhook reenable`; no MCP tool, on the "
        "same reasoning as `/api/workflows/{artifact_id}/event-webhook`"
    ),
    "/api/workflow-tasks/{task_id}": (
        "the page a person opens from their Inbox to answer one task; it shows only what `agnes workflow tasks` "
        "and `workflow_tasks` already list for that person, so there is no separate CLI command or MCP tool"
    ),
    "/api/workflow-tasks/{task_id}/answer": (
        "answering a workflow task is done only by the named person in an interactive web session; a token, "
        "an agent or a command line is refused by design, so there is no CLI command or MCP tool "
        "(`agnes workflow tasks` and `workflow_tasks` list what is waiting)"
    ),
    "/api/workflow-approvals/{approval_id}": (
        "the page a person opens from their Inbox to answer one approval; it shows only what "
        "`agnes workflow approvals` and `workflow_approvals` already list for that person, so there is no "
        "separate CLI command or MCP tool"
    ),
    "/api/workflow-approvals/{approval_id}/decision": (
        "approving or rejecting a workflow action is done only by a person in an interactive web session; "
        "a token, an agent or a command line is refused by design, so there is no CLI command or MCP tool "
        "(`agnes workflow approvals` and `workflow_approvals` list what is waiting)"
    ),
    "/api/me/knowledge-repository": (
        "a person creates, reads the status of and deletes their own Personal Knowledge Repository with "
        "`agnes knowledge-repo create|status|delete`; no MCP tool, because an agent never creates or deletes "
        "a person's private git remote, and the tools that read it (search, read, links) arrive with the index "
        "and are offered only in a Private Session"
    ),
    "/api/v1/me/knowledge-repository/shares/clear-stop": (
        "clearing a stop widens what is shared again, and Agnes only ever narrows a share; the owner's "
        "`scoutctl kb share` calls it at their keyboard, so there is no Agnes CLI command and no MCP tool"
    ),
    "/api/me/knowledge-repository/capture": (
        "how far a person's own repository has been read into their personal notes is shown by "
        "`agnes knowledge-repo capture status`; no MCP tool, because the notes it counts already reach the "
        "person's own conversations as memory"
    ),
    "/api/me/knowledge-repository/capture/backfill": (
        "pouring a person's whole repository into their memory is that person's own decision, started with "
        "`agnes knowledge-repo capture backfill`; no agent tool may start it"
    ),
    "/api/me/knowledge-repository/local-only-paths": (
        "which folders never leave a person's computer is that person's own choice, made with "
        "`agnes knowledge-repo local-only add|remove|list`; no agent tool may widen what reaches Agnes"
    ),
    "/api/admin/knowledge-repositories": (
        "an admin read of repository counts and sizes is never an agent tool; it is reached by "
        "`agnes admin knowledge-repo list`"
    ),
    "/api/admin/users/{user_id}/knowledge-repository": (
        "an admin erase of a person's repository is never an agent tool; it is reached by "
        "`agnes admin user knowledge-repo erase`"
    ),
    "/api/desktop/macos/latest": (
        "desktop installer discovery and download, CLI-reachable (`agnes desktop download`); a person installs an "
        "app on their own computer, which no agent tool can do for them"
    ),
    "/api/admin/users/{user_id}/memory": (
        "an admin erase of a person's memory is never an agent tool; it is reached by `agnes admin user memory erase`"
    ),
    "/api/admin/super-admins": (
        "authority changes stay interactive: who is a super admin is read and changed with "
        "`agnes admin super-admin list|add`, never by an agent tool"
    ),
    "/api/me/super-admins": (
        "who the super admins are is for a person a super admin gate refused, reached with `agnes super-admins`; "
        "the route refuses agents and chat or MCP credentials, so no agent tool could call it"
    ),
    "/api/admin/super-admins/{user_id}": (
        "authority changes stay interactive: a super admin is removed with `agnes admin super-admin remove`, "
        "never by an agent tool"
    ),
    "/api/admin/memory/notes/screen": (
        "screening every person's automatically saved notes and archiving them is an admin sweep that is never an "
        "agent tool; it is reached by `agnes admin memory notes screen`"
    ),
    "/api/admin/users/{user_id}/memory/summary": (
        "an admin read of one person's memory counts is never an agent tool; it is reached by "
        "`agnes admin user memory summary`"
    ),
    "/api/me/agent": (
        "the person's own read of their Default agent, reached by `agnes my-agent show`; an agent already knows the "
        "agent it runs as, so there is no MCP tool, and `agent_ask` without a slug reaches the same agent"
    ),
    "/api/me/agent/about": (
        "the person writes the About section their Default agent reads, reached by `agnes my-agent about`; the "
        "route refuses a chat or agent sandbox, so an MCP tool would let the agent rewrite what it is told about "
        "its owner"
    ),
    "/api/me/agent/instructions": (
        "the person lists and adds Standing Instructions for their Default agent, reached by "
        "`agnes my-agent instructions` and `agnes my-agent instruction`; an agent captures one through "
        "`remember_standing_instruction`, which keeps its own confirmation step"
    ),
    "/api/v1/own-settings": (
        "only the agent's own session in its owner's live chat may call it, so it is MCP-only "
        "(`my_settings_get`, `my_settings_update`); a CLI or a person token is refused "
        "(`own_settings_require_agent_session`)"
    ),
    "/api/v1/own-settings/undo": (
        "only the agent's own session in its owner's live chat may call it, so it is MCP-only (`my_settings_undo`)"
    ),
    "/api/v1/own-schedules": (
        "only the agent's own session in its owner's live chat may call it, so it is MCP-only "
        "(`my_schedules_list`); the person manages schedules with `agnes agent schedule`"
    ),
    "/api/v1/own-schedules/{name}": (
        "only the agent's own session in its owner's live chat may call it, so it is MCP-only "
        "(`my_schedule_set`, `my_schedule_delete`); the person manages schedules with `agnes agent schedule`"
    ),
    "/api/v1/own-schedules/{name}/runs": (
        "only the agent's own session in its owner's live chat may start its own unattended work, so it is "
        "MCP-only (`my_task_start`)"
    ),
    "/api/v1/agent-tasks/wait": (
        "only a running unattended agent session that holds a task may pause it, so it is MCP-only (`task_wait`), "
        "like the other task tools the run itself calls"
    ),
    "/api/me/artifact-updates/rules/{rule_id}": (
        "proposing the removal of a standing rule is refused unless the request carries the person's own open chat "
        "turn with their personal agent, so no CLI call or token can do it; the MCP tool `personal_agent_rule_remove` "
        "is the only way in, behind interactive approval, and it only proposes - the person applies it with "
        "`agnes artifact updates rules confirm`"
    ),
    "/api/me/artifact-updates/rules/{rule_id}/confirmation": (
        "confirming a proposed standing rule or removal is the person's own decision and is refused to an agent "
        "session and to any credential that carries one, so it is CLI-reachable (`agnes artifact updates rules "
        "confirm`) and never an MCP tool: a tool an agent can call would let it approve its own proposal"
    ),
    "/api/me/artifact-updates/rules/{rule_id}/rejection": (
        "rejecting a proposed standing rule or removal is the person's own decision and is refused to an agent "
        "session and to any credential that carries one, so it is CLI-reachable (`agnes artifact updates rules "
        "reject`) and never an MCP tool, on the same reasoning as confirm"
    ),
    "/api/decisions/{decision_id}/supersession": (
        "person credential only: reached by `agnes decision supersede`; an agent never records or changes a "
        "company decision (invariant 1), so there is no MCP tool"
    ),
    "/api/decisions/{decision_id}/retirement": (
        "person credential only: reached by `agnes decision retire`; an agent never ends a company decision, "
        "so there is no MCP tool"
    ),
    "/api/decisions/{decision_id}/reaffirmation": (
        "person credential only: reached by `agnes decision reaffirm`; an agent never vouches for a company "
        "decision, so there is no MCP tool"
    ),
    "/api/decisions/{decision_id}/confirmation": (
        "only the named decider confirms, with their own credential: reached by `agnes decision confirm`; "
        "there is no MCP tool"
    ),
    "/api/decisions/{decision_id}/rejection": (
        "person credential only: reached by `agnes decision reject`; there is no MCP tool"
    ),
    "/api/decision-requests/{request_id}": (
        "reached by `agnes decision-request show|move|discard`; an agent reads its person's requests through "
        "`decision_requests_list`, and moving a request or discarding a draft is a person's own action, so there "
        "is no MCP tool"
    ),
    "/api/decision-requests/{request_id}/confirmation": (
        "person credential only: the person confirms what their agent drafted, reached by "
        "`agnes decision-request confirm`; an agent can never confirm its own draft, so there is no MCP tool"
    ),
    "/api/decision-requests/{request_id}/votes": (
        "person credential only: reached by `agnes decision-request vote`; an agent's vote arrives only through a "
        "draft its person confirms, so there is no MCP tool"
    ),
    "/api/decision-requests/{request_id}/decision": (
        "person credential only: reached by `agnes decision-request decide`; an agent never records or decides a "
        "Company Decision (invariant 1), so there is no MCP tool"
    ),
    "/api/decision-requests/{request_id}/declination": (
        "person credential only: reached by `agnes decision-request decline`; closing a request is a decision "
        "owner's call, so there is no MCP tool"
    ),
    "/api/decision-requests/{request_id}/withdrawal": (
        "person credential only: reached by `agnes decision-request withdraw`; there is no MCP tool"
    ),
    "/api/metric-catalog/{metric_id}/waiting": (
        "the metric owner's own queue: reached by `agnes metrics waiting`; what waits on an owner is a person's to "
        "decide, so there is no MCP tool"
    ),
    "/api/semantic-feedback/{feedback_id}/resolution": (
        "person credential only: the metric owner resolves a report, reached by `agnes metrics reports resolve`; "
        "there is no MCP tool"
    ),
    "/api/v1/agent-builder/page-context": (
        "the /agents/build page's own context: the caller's knowledge picker pool, template prefill, switches and "
        "spend readouts; the agent itself is `agnes agent` and its MCP tools, so it is REST-only"
    ),
    "/api/admin/semantic-layer/page-context": (
        "the /admin/semantic-layer page's own form vocabulary and sync status strip; the data it labels is "
        "already reachable as `agnes admin semantic coverage|health|mutes` and their MCP tools, so it is REST-only"
    ),
    "/api/artifacts/{artifact_id}/actions/{action_id}/prepare": (
        "preparing a report action freezes the reader's own results into a private preview of the task for the "
        "trusted page; it is a browser-session gesture (a PAT, an agent session or view-as is refused), so it has "
        "no CLI command or MCP tool by design - the declarations and legacy run status are `agnes artifact "
        "actions` and `artifact_actions`"
    ),
    "/api/artifacts/{artifact_id}/actions/{action_id}/previews/{preview_id}": (
        "a preview is the reader's own frozen task, read by the chat page to pre-fill its composer; it is a "
        "browser-session read of private numbers, so it has no CLI command or MCP tool by design"
    ),
    "/api/artifacts/{artifact_id}/action-runs/{run_id}/confirm": (
        "retired: always answers 410 report_action_execution_retired, so it has no CLI command or MCP tool"
    ),
    "/api/artifacts/{artifact_id}/action-runs/{run_id}/approval": (
        "retired: always answers 410 report_action_execution_retired, so it has no CLI command or MCP tool"
    ),
    "/api/me/memory/notes/{memory_id}": (
        "taking a note out of use is the person's own curation, reached by `agnes memory notes remove`; no MCP "
        "tool lists, edits or removes memory, as the memory rebuild ruled (an agent never curates its own memory), "
        "which is also why `GET /api/me/memory/notes` has only `agnes memory notes list` while `remember` covers the POST"
    ),
    "/api/content-systems/{ref}/page": (
        "the React content-system page's render model (worked example, showcase, links); a CLI or MCP caller "
        "reads the same content system through `agnes content-system show` / `content_system_get`"
    ),
    "/api/library/page": (
        "the React Library page's render model: interactive-session only (a token is refused) and made of "
        "page chrome, so a CLI or MCP caller reads `agnes library list` / `library_list` instead"
    ),
    "/api/library/collections/{slug}": (
        "the collection page's render model (files page, counts, sharing, the caller's rights, the folder reindex "
        "panel); a CLI or MCP caller reads the same collection with `agnes collections show` / `collection_get`"
    ),
    "/api/library/collections/{slug}/facts": (
        "the collection page's Facts section, labelled for display; a CLI or MCP caller reads the fact graph with "
        "`graph_search` / `graph_neighbors`"
    ),
    "/api/library/collections/{slug}/files/{file_id}": (
        "the file page's render model (indexing state, its own sharing, the caller's rights); a CLI or MCP caller "
        "reads the file with `agnes collections show` / `collection_file_read`"
    ),
    "/api/library/collections/{slug}/files/{file_id}/graph": (
        "the file page's Knowledge graph card, labelled for display; a CLI or MCP caller reads the graph with "
        "`graph_search` / `graph_neighbors`"
    ),
    "/api/library/folders/{collection_id}/files": (
        "the Library page's lazy folder peek, a UI-only projection of `agnes collections show` / `collection_get` rows"
    ),
    "/api/library/facets/{facet}": (
        "the Library page's facet typeahead, a typed alias of the HTML page's own endpoint with no "
        "CLI or MCP counterpart"
    ),
    "/api/certification-requests/{request_id}/vote": (
        "voting is a person's signal of demand, reached by `agnes certification-request vote`; an agent that "
        "files the same ask is counted as a vote by `certification_request_file`, so there is no separate MCP tool"
    ),
    "/api/admin/certification-requests/{request_id}/resolve": (
        "resolving a request is an admin decision, reached by `agnes certification-request resolve`; an agent "
        "may file but never resolve, so there is no MCP tool"
    ),
    "/api/certified-queries/{query_id}/certification": (
        "certifying a query is an owner/admin decision that runs it as its owner, reached by "
        "`agnes certified-query certify`; an agent reads the state in `certified_query_get` and cannot "
        "certify, so there is no MCP tool"
    ),
    "/api/certified-queries/{query_id}/refresh-policy": (
        "the owner's refresh-on-open switch for a certified query, reached by `agnes certified-query "
        "refresh-policy`; an agent reads it in `certified_query_get` and it is never agent-callable, so there is "
        "no MCP tool"
    ),
    "/api/certified-queries/{query_id}/certification/revoke": (
        "revoking a certification is an owner/admin decision, reached by `agnes certified-query revoke`; "
        "it is never agent-callable, so there is no MCP tool"
    ),
    "/api/admin/certified-query-owners/{query_id}": (
        "admin assignment of a certified query's owner, reached by `agnes certified-query owner`; governance "
        "writes are never agent-callable, so there is no MCP tool"
    ),
    "/api/admin/certified-queries/{query_id}/check": (
        "an admin queues an immediate check of a certified query, reached by `agnes certified-query check`; "
        "it spends the owner's query budget and is never agent-callable, so there is no MCP tool"
    ),
    "/api/admin/store/submissions": (
        "listing exposes the moderation queue, including blocked content and reviewer findings; "
        "admins read it with `agnes admin store submissions list`, no MCP tool"
    ),
    "/api/admin/store/submissions/{submission_id}/override": (
        "forcing past a guardrail verdict is a deliberate human admin action; "
        "`agnes admin store submissions override`, no MCP tool"
    ),
    "/api/admin/store/submissions/{submission_id}/retry": (
        "re-queuing a review spends LLM budget and is a human admin action; "
        "`agnes admin store submissions retry`, no MCP tool"
    ),
    "/api/admin/metric-owners/{metric_id}": (
        "admin assignment of a metric's owner, reached by `agnes admin metrics owner`; governance "
        "writes are never agent-callable, so there is no MCP tool"
    ),
    "/api/metric-approvals/{metric_id}": (
        "approving a metric is an owner/admin governance decision, reached by `agnes admin metrics approve`; "
        "an agent reads the result in the `approval` block of `metric_get` and cannot approve, so there is no MCP tool"
    ),
    "/api/metric-approvals/{metric_id}/preview": (
        "the approver's review step, reached by `agnes admin metrics approval-preview`; the approval state an agent "
        "needs is the `approval` block of `metric_get`, so there is no MCP tool"
    ),
    "/api/metric-approvals/{metric_id}/reference": (
        "coupling a metric to a certified query is an owner/admin governance decision, reached by "
        "`agnes admin metrics reference`; an agent reads the link in `approval.reference` of `metric_get` "
        "and cannot change it, so there is no MCP tool"
    ),
    "/api/metric-approvals/{metric_id}/policy": (
        "the owner's refresh-on-open switch, reached by `agnes admin metrics policy`; an agent reads it in the "
        "`approval` block of `metric_get` and cannot change it, so there is no MCP tool"
    ),
    "/api/metric-approvals/{metric_id}/revoke": (
        "revoking a metric approval is an owner/admin governance decision, reached by "
        "`agnes admin metrics revoke`; it is never agent-callable, so there is no MCP tool"
    ),
    "/api/notifications/seen": (
        "the Inbox's own 'I looked' marker that clears the bell's new badge, reached by "
        "`agnes notifications seen` for a client that shows the Inbox; an agent has no bell, so there is no MCP tool"
    ),
    "/api/notifications/{notification_id}": (
        "reading one notification by id serves a client that opens a push notification, reached by "
        "`agnes notifications show`, and an agent reads the same item from `notifications_list`; deleting one is a "
        "person's inbox housekeeping, reached by `agnes notifications delete`; so there is no MCP tool"
    ),
    "/api/collections/{collection_id}/folder-reindex/{job_id}": (
        "progress of a folder reindex for the Library page and `agnes collections reindex-folder --job`; "
        "an agent starts the reindex and does not poll it; the person who asked gets an inbox notification when it ends"
    ),
    "/api/otlp/v1/{signal}": "machine ingest endpoint for OpenTelemetry exporters; no CLI or MCP surface",
    "/api/ui-previews/{key}": "person-only UI experiment feedback",
    "/api/ui-previews/{key}/feedback": "person-only UI experiment feedback",
    "/api/ui-previews/{key}/visit": "person-only UI experiment feedback",
    "/api/admin/ui-previews/{key}/feedback": (
        "person-only UI experiment feedback; admins read it with `agnes admin ui-preview feedback`, no MCP tool"
    ),
    "/api/store/entities/content-system": (
        "publishing a content system is refused from agent sessions (deny_non_human), so it has no MCP tool; "
        "`agnes content-system publish` is the scripted surface"
    ),
    "/api/store/entities/{entity_id}/content-system": (
        "publishing a content-system version is refused from agent sessions (deny_non_human), so it has no MCP "
        "tool; `agnes content-system update` is the scripted surface"
    ),
    "/api/design-systems/resolve": (
        "web editor only: the editor's design-system picker reads which bundled fonts a pinned version gives the page; "
        "agents and scripts publish with the design_system argument or agnes.design_system in the Markdown header, "
        "so there is nothing for a CLI or MCP tool to wrap"
    ),
    "/api/admin/design-systems/examples": (
        "read-only preview for the admin design-systems page; CLI and MCP callers run import-examples, "
        "which is idempotent and reports already-installed slugs under skipped"
    ),
    "/api/artifacts/access-requests/mine": (
        "requester's own browser-flow state for the access-request page; no CLI/MCP by design"
    ),
    "/api/artifacts/access-requests/{request_id}": (
        "the page an owner's request email links to; CLI and MCP read the same request through "
        "`agnes artifact access-requests list` / `artifact_access_requests` and answer it with approve|decline"
    ),
    "/api/artifacts/{artifact_id}/context": (
        "graph view model for the detail page; the same authorized relations are returned by "
        "`artifact_links` / `agnes artifact connections`"
    ),
    # Cross-chat upload attach (TEAG-212): widens an EXISTING upload's
    # visibility into another of the caller's own chats. This is a picker
    # action bound to the composer's own upload widget — there is no
    # scriptable analyst task independent of "I am looking at chat B and want
    # a file from chat A", and no agent-invokable form is needed either: an
    # agent already reaches every file in ITS OWN chat's sandbox once
    # uploaded there, and letting it reach into another chat's uploads is
    # exactly the cross-chat leak this feature exists to close, not open a
    # second door for.
    "/api/chat/uploads/{upload_id}/attach": (
        "composer picker action, not an independent analyst/agent task — see the TEAG-212 comment above"
    ),
    "/api/knowledge/definition-usage": (
        "read behind the Knowledge definitions side panel's 'Used in' section, web UI only — "
        "CLI/MCP callers read a data package's own definitions through the catalog tools."
    ),
    "/api/knowledge/memory-items": (
        "read behind the Knowledge Memory list, web UI only — CLI/MCP callers read the items that reach "
        "them through the memory bundle and the memory search tools."
    ),
    "/api/knowledge/topics": (
        "Web Knowledge pages only: groups definitions, decisions and memory into topics for the Knowledge home and "
        "topic pages. Agents and the CLI read the same items through the glossary, decision and memory tools."
    ),
    "/api/knowledge/reports": (
        "Report or ask on a Knowledge item, web UI only — agents file the same things through the issue, "
        "semantic feedback, memory report, decision request and certification request tools."
    ),
    "/api/knowledge/reports/open": (
        "the reports waiting on the viewer, shown on a Knowledge item's page and panel, web UI only."
    ),
    "/api/knowledge/reports/{report_id}/resolution": (
        "Mark resolved on a Knowledge item's waiting report, web UI only."
    ),
    "/api/knowledge/reports/route": (
        "preview of who a Knowledge report reaches, shown in the Report or ask dialog, web UI only."
    ),
    "/api/decisions/people": (
        "type-ahead behind the 'Decided by' picker on the record-a-decision and decide-a-request "
        "forms, web UI only — CLI/MCP callers name the decider by user id directly."
    ),
    "/api/issues/{issue_id}/participant-search": (
        "type-ahead behind a report's 'Add a participant' picker, web UI only. "
        "`agnes issue participants add` and the MCP `issue_participant_add` tool "
        "take an email directly and have no scriptable use for a name/email "
        "substring search. Same reasoning as /api/artifacts/people below."
    ),
    # People search (spec 2026-09-25 artifact people sharing, Task 5): backs
    # the "Add person" type-ahead on the artifact sharing panel — one
    # keystroke-driven picker query, web UI only. CLI and MCP callers that
    # want to grant a person already have the address in hand (`agnes
    # artifact share add <email>` / the corresponding MCP tool take an email
    # directly) and have no use for a name/email substring type-ahead; a
    # scriptable "find a user by partial name" task does not exist on either
    # surface today. Same reasoning as `/api/admin/groups/member-search`
    # above, narrower in scope (people who could be granted an artifact,
    # not every user in a group).
    "/api/artifacts/people": (
        "type-ahead behind the artifact sharing panel's 'Add person' picker, web UI "
        "only — CLI/MCP grant flows take an email directly and have no scriptable use "
        "for a name/email substring search. Same reasoning as "
        "/api/admin/groups/member-search above."
    ),
    "/api/data-app-ownership-offers/people": (
        "type-ahead behind the hand-over dialog's person picker, web UI only; `agnes app transfer offer` and "
        "`data_app_transfer_offer` take an email address or user id directly"
    ),
    "/api/data-apps/{slug}/screenshot": (
        "the card picture behind the apps list and the App cards on /artifacts, web UI only; CLI and MCP callers "
        "read it through `cover_url`, which `app show` and `data_app_get` already return"
    ),
    "/api/artifacts/thumbs": (
        "bundle of card thumbnails behind the Artifacts list and Space cards, web UI only; CLI and MCP callers "
        "read the cover through `cover_url`, which `artifact show` and `artifact_get` already return"
    ),
    "/api/artifacts/{artifact_id}/ask-context": (
        "backs the React Ask refusal page only (web UI): the title and the ways back when Ask is off for the "
        "caller; asking itself is the chat, and `artifact show` and `artifact_get` already return the artifact"
    ),
    "/api/artifacts/{artifact_id}/page-context": (
        "backs the React Artifact detail page only (web UI): the caller's level, owner label, reach card "
        "and edit entry; `artifact show` and `artifact_get` already return the artifact itself"
    ),
    "/api/artifacts/{artifact_id}/comments/mentionable": (
        "type-ahead behind the review page's @ mention autocomplete, web UI only — CLI/MCP "
        "callers pass the person's email in `mentions` and the server resolves it"
    ),
    "/api/artifacts/imports": (
        "whole-artifact ZIP upload, reached by `agnes artifact import`; no MCP tool by design: the request "
        "body is a binary archive an agent cannot hand over as a tool argument"
    ),
    "/api/artifacts/imports/{artifact_id}": (
        "status and report of a ZIP import, reached by `agnes artifact import` and `agnes artifact import-status`; "
        "no MCP tool by design: it only exists to follow the binary upload above"
    ),
    "/api/artifacts/{artifact_id}/markdown": (
        "the viewer's Download Markdown file response; agents read the same text through `artifact_content` "
        "(MCP) and `agnes artifact read` (same byte-stream download exemption as the archive route below)"
    ),
    "/api/artifacts/{artifact_id}/archive": (
        "whole-artifact ZIP download, reached by `agnes artifact export`; no MCP tool by design: the response "
        "is a binary archive, not a JSON-shaped tool result (same binary byte-stream exemption as the other "
        "download routes)"
    ),
    # Session-facet analysis (design 2026-09-14). All seven routes exist to
    # render and drive ONE admin page (/admin/session-analysis) and nothing
    # else: two aggregate reads whose only consumer is that page's own fetch,
    # a cost estimate that spends nothing and mutates nothing, and the
    # management strip's own status read plus its "run a batch now" button.
    # There is no
    # scriptable analyst task here — an analyst cannot see other people's
    # conversation facets at all — so no CLI verb; and an agent must not be
    # able to read across every user's conversations, so no MCP tool. The
    # underlying facts an agent legitimately needs are already reachable per
    # conversation through the chat surfaces it owns.
    # The sessions browser's transcript search. CLI-reachable
    # (`agnes admin sessions search`, like every other verb in that family),
    # deliberately never MCP-exposed — the same reasoning as the
    # /api/admin/session-analysis reads below, only sharper: this one returns
    # SNIPPETS OF CONVERSATION TEXT, keyed on a caller-supplied needle, across
    # every user on the instance. An agent-invokable form of it is a one-call
    # cross-user transcript grep, which is exactly the lever a prompt-injected
    # session would reach for, and the exfiltration is the response body
    # itself. The rest of the family (`list`, `kpis`, `facets`, the transcript
    # viewer and the download) is grandfathered CLI-only for the same reason;
    # exposing the text search alone would be the one MCP door into a surface
    # whose own listing has none.
    # Human annotations on a session (stage 4 of #2649). CLI-reachable
    # (`agnes admin sessions annotate`), deliberately never MCP-exposed: this
    # is a judgment a person makes WHILE READING the session in the console —
    # "I looked at this, it is fine" — and an agent-invokable "mark reviewed"
    # is the rubber-stamping the review queue exists to prevent. A queue every
    # caller can empty is not a queue. The reads are equally admin-console:
    # they ride the listing that is itself grandfathered CLI-only.
    "/api/admin/sessions/{username}/{session_file}/annotation": (
        "admin-console review workflow behind /admin/sessions: a human's own "
        "tags, note, review state and good/bad call on someone else's session. "
        "Reachable from the CLI like the rest of the `agnes admin sessions` "
        "family; no MCP tool, because an agent that can mark a session "
        "reviewed can empty the review queue without anybody reading anything "
        "(same reasoning as the store's publish/verify verbs)"
    ),
    # Saved views on the sessions browser (stage 4 of #2649, second half).
    # A named filter set is a habit of ONE person working in ONE console —
    # it holds nothing an analyst or an agent could act on elsewhere, and
    # the filters it names are on a page neither can reach.
    "/api/admin/sessions/views": (
        "admin-console convenience behind /admin/sessions: one admin's own "
        "named filter sets for a page only admins can open. Nothing to script "
        "and nothing for an agent to invoke — the state it stores is which "
        "filters a person likes, and applying it needs the page"
    ),
    "/api/admin/sessions/views/{view_id}": (
        "admin-console convenience behind /admin/sessions: deletes one of the "
        "caller's own saved filter sets (same reasoning as the collection "
        "above)"
    ),
    "/api/admin/sessions/search": (
        "admin-console cross-user transcript search behind /admin/sessions: "
        "returns snippets of other users' conversation text for a "
        "caller-supplied term. Reachable from the CLI like the rest of the "
        "`agnes admin sessions` family, but an agent must not hold a one-call "
        "grep over every user's conversations, so no MCP tool — the sibling "
        "/api/admin/session-analysis reads are exempt on the same grounds"
    ),
    "/api/admin/session-analysis/sensitivity": (
        "admin console read behind the Sensitivity view of /admin/session-analysis: counts and the held-back "
        "list; no CLI verb or MCP tool, because an agent must not be able to list which sessions hold "
        "restricted content"
    ),
    "/api/admin/session-analysis/sensitivity/{source}/{thread_id}/override": (
        "a super admin's relabel of one session's decision from the Sensitivity view; no CLI verb or MCP tool, "
        "because an agent-invokable relabel could release restricted content"
    ),
    "/api/admin/session-analysis/sensitivity/ratings": (
        "every session's sensitivity scores for a super admin; reachable from the CLI as `agnes sessions ratings "
        "--all`, but no MCP tool, because an agent must not be able to list which sessions hold restricted content "
        "and how they scored (the `session_ratings` tool covers the caller's own)"
    ),
    "/api/admin/session-analysis/sensitivity/history": (
        "earlier ratings of sessions for a super admin; reachable from the CLI as `agnes sessions ratings "
        "--history --all`, but no MCP tool, because an agent must not be able to list how every session scored over "
        "time (the `session_ratings` tool with `history` covers the caller's own)"
    ),
    "/api/admin/session-analysis/sensitivity/backfill": (
        "queues paid sensitivity rating over a date range; reachable from the web page and `agnes admin "
        "sensitivity-backfill`, which both show the estimate first. No MCP tool: a mutating, cost-bearing action an "
        "agent must not start (the read-only `admin_session_sensitivity_backfill_estimate` covers the estimate)"
    ),
    "/api/admin/session-analysis/summary": (
        "admin-console read behind /admin/session-analysis: cross-user "
        "conversation-facet aggregates that back one page's charts. Not a "
        "scriptable analyst task (an analyst has no access to other users' "
        "conversations), and an agent must not hold a lever that reads every "
        "user's conversation facets, so neither CLI nor MCP"
    ),
    "/api/admin/session-analysis/facets": (
        "admin-console read behind /admin/session-analysis: the drill-through "
        "row list under the same aggregates, same reasoning as "
        "/api/admin/session-analysis/summary above"
    ),
    "/api/admin/session-analysis/backfill/estimate": (
        "admin-console cost projection behind /admin/session-analysis: "
        "reports what a facet backfill would cost and spends nothing. A "
        "one-off budgeting click taken while deciding whether to enable the "
        "feature, not a scriptable task, and it exposes no conversation "
        "content for an agent to want"
    ),
    "/api/admin/session-analysis/audit": (
        "admin-console read behind /admin/session-analysis: Stage-1 quality "
        "checks over the SAME cross-user facet rows as /summary above — how "
        "many verdicts the model was unsure of, how many contradict "
        "themselves, how many the vocabulary could not place. Same reasoning "
        "as the aggregates it sits beside: not a scriptable analyst task, and "
        "an agent must not hold a lever that reads every user's conversation "
        "facets, so neither CLI nor MCP"
    ),
    "/api/admin/session-analysis/tools": (
        "admin-console read behind /admin/session-analysis: which tools the "
        "analysed conversations called, summed across users. `agnes admin "
        "telemetry` already covers scriptable tool telemetry; this one exists to "
        "draw one bar chart beside the facet aggregates"
    ),
    "/api/admin/session-analysis/correct-refusal-checks": (
        "admin-console operator action behind /admin/session-analysis, also run as "
        "`agnes admin session-analysis correct-refusals`: it reads failed conversations for "
        "a Correct Refusal and SPENDS MONEY per conversation, so an agent must not hold "
        "that lever and there is no MCP tool"
    ),
    "/api/admin/session-analysis/run": (
        "admin-console operator action behind /admin/session-analysis: "
        '"process a batch now" so an operator who just enabled the feature '
        "sees rows without restarting a service. The scheduled path is the "
        "real runner -- this is the impatience button beside the toggle, not "
        "a scriptable task; and it SPENDS MONEY per conversation, so an agent "
        "must not hold that lever"
    ),
    "/api/admin/session-analysis/prompt-disclosure": (
        "admin-console read behind /admin/session-analysis (TEAG-37): the "
        "current extraction system prompt and the four closed vocabularies, "
        "read straight from in-process constants. Same reasoning as /status "
        "above -- it reports what the page is about to run, not a scriptable "
        "task, and holds no conversation content"
    ),
    "/api/admin/session-analysis/facets/{source}/{thread_id}/extraction": (
        "admin-console read behind /admin/session-analysis (TEAG-37): "
        "reconstructs one conversation's clipped transcript for the audit "
        "detail panel. Same reasoning as /facets above -- not a scriptable "
        "analyst task, and an agent must not hold a lever that reads other "
        "users' conversation transcripts one thread at a time"
    ),
    "/api/admin/session-analysis/facets/{source}/{thread_id}/reextract": (
        "admin-console operator action behind /admin/session-analysis "
        "(TEAG-37): re-runs extraction for ONE row whose prompt version has "
        "gone stale. Same reasoning as /run above -- the impatience button "
        "for a single row, not a scriptable task; and it SPENDS MONEY per "
        "call, so an agent must not hold that lever"
    ),
    "/api/admin/session-analysis/facets/chat/{thread_id}/capture": (
        "admin operator action: sends ONE chat conversation's stored signals to corporate "
        "memory, for a conversation re-extracted after it was captured. Same "
        "reasoning as /reextract above -- a single-row repair, not a "
        "scriptable task; and it SPENDS MONEY per call and rewrites stored "
        "memory signals, so an agent must not hold that lever"
    ),
    "/api/admin/session-analysis/topics": (
        "admin-console read behind /admin/session-analysis: the topic mix for "
        "the active clustering run, same posture as "
        "/api/admin/session-analysis/summary above"
    ),
    "/api/admin/session-analysis/topics/{topic_id}": (
        "admin-console read behind /admin/session-analysis: per-topic "
        "drill-through, same posture as /api/admin/session-analysis/facets above"
    ),
    "/api/admin/session-analysis/topics/refit": (
        "admin-console action behind /admin/session-analysis: enqueues the "
        "clustering fit job, same posture as the backfill estimate above"
    ),
    "/api/admin/session-analysis/taxonomy/nodes/{node_id}/rename": "taxonomy curation by an admin, not agent work",
    "/api/admin/session-analysis/taxonomy/nodes/{node_id}/move": "taxonomy curation by an admin, not agent work",
    "/api/admin/session-analysis/taxonomy/nodes/{node_id}/merge": "taxonomy curation by an admin, not agent work",
    "/api/admin/session-analysis/taxonomy/nodes/{node_id}/retire": "taxonomy curation by an admin, not agent work",
    "/api/admin/session-analysis/taxonomy/rebuilds": "taxonomy curation by an admin, not agent work",
    "/api/admin/session-analysis/taxonomy/findings/{finding_id}/dismiss": (
        "triage of a Topic Finding by an admin, not agent work; the CLI has it as "
        "admin session-analysis findings dismiss"
    ),
    "/api/admin/session-analysis/taxonomy/health": (
        "admin-console read behind /admin/session-analysis: per-node health of "
        "the conversation taxonomy, cross-user conversation-facet aggregates "
        "with the same posture as /api/admin/session-analysis/summary above. "
        "The taxonomy tree read carries the same health to the CLI "
        "(admin session-analysis taxonomy list) and the admin MCP read tool "
        "(admin_session_taxonomy)"
    ),
    "/api/admin/agents": (
        "admin-only read model for the /admin/agents web page — the "
        "cross-owner inventory an admin opens when offboarding a person; the "
        "owner-scoped listing is `agnes agent list` over /api/v1/agents, and "
        "an agent must not enumerate other people's agents, so no MCP tool"
    ),
    "/api/admin/agents/{agent_id}": (
        "admin-console governance write behind /admin/agents: an admin deleting "
        "ANOTHER person's agent when offboarding them (the owner's own delete is "
        "`agnes agent delete` over /api/v1/agents). Same class as "
        "/api/admin/users/{user_id}/revoke-sessions below — a one-off "
        "incident-response click taken while looking at who owned what, not a "
        "scriptable analyst task, so no CLI verb; and an agent must not hold a "
        "lever that deletes other people's agents, so no MCP tool"
    ),
    "/api/admin/agents/{agent_id}/tools": (
        "admin diagnostic of another person's effective tools on an agent, read-only "
        "with no execution path (CLI: `agnes admin mcp effective-tools`). An agent must "
        "not inspect other people's access, same posture as /api/admin/agents, so no MCP tool"
    ),
    "/api/admin/agents/{agent_id}/revoke-tokens": (
        "admin-console governance write behind /admin/agents: revoking every "
        "live agent PAT of another person's agent when offboarding them. Same "
        "one-off incident-response class as /api/admin/users/{user_id}/"
        "revoke-sessions below (the admin credential kill-switch, likewise no CLI "
        "verb and no MCP tool); the scriptable sibling is the owner's own "
        "`agnes agent token` flow over /api/v1/agents"
    ),
    "/api/admin/grants:batch": (
        "the /admin/access grant picker and its 'grant/revoke all in this "
        "block' controls sending one all-or-nothing request instead of a loop "
        "of single grants. It HAS a CLI (`agnes admin grant batch`); like the "
        "single-grant writes it is withheld from MCP, because a tool that "
        "creates and revokes grants in bulk hands an agent a lever on who can "
        "see what, and that decision stays with an admin"
    ),
    "/api/admin/view-as": (
        "the JSON twin of the browser-only POST /admin/view-as for the React "
        "admin pages: it starts a read-only view-as session, which needs an "
        "interactive browser session and the web CSRF token and refuses a PAT "
        "or service token. No CLI command and no MCP tool by design: a tool "
        "that changes whose eyes the caller looks through is a "
        "privilege-escalation seam, the same reason the form route has none"
    ),
    "/api/admin/grants/reconcile-everyone-scope": (
        "the operator action that finishes migration 0098's deferred "
        "scope='everyone' conversion. It HAS a CLI (`agnes admin grant "
        "reconcile-everyone`) — the exemption is from the MCP surface "
        "specifically, and deliberately. The conversion is guarded precisely "
        "because it changes WHO CAN SEE WHAT: 0098 refuses it when a person "
        "sits outside the Everyone group (they would gain everything it "
        "holds) or a non-person sits inside it (it would lose grants it holds "
        "today). Handing an agent a tool that flips grant scopes gives it a "
        "lever on access control whose whole design is that a human decides, "
        "after tidying the membership the guard named. The read half of the "
        "question — who does an everyone-scoped grant reach — is already on "
        "the agent surface through the ordinary grant/group tools; what is "
        "withheld is the write"
    ),
    "/api/admin/groups/reach": (
        "/admin/access's share picker asking how many distinct people the set "
        "of audiences it currently has ticked would reach — web UI only. Its "
        "input is the page's own transient state (a selection nobody has "
        "applied yet), and the number exists to be read beside Apply before "
        "pressing it. Both other surfaces already answer the durable question "
        "by a better route: `agnes admin group show` and the MCP group tools "
        "list a group's members, and a union over a hypothetical set is not a "
        "thing anyone asks a CLI. It replaced a browser-side union of shipped "
        "rosters that double-counted (audit E3)."
    ),
    "/api/admin/groups/member-search": (
        "/admin/access's group-list search box answering its own third "
        "question — 'which groups is this person in?' — for the keystroke "
        "currently in the box, web UI only. Its input is transient (a partial "
        "email or name), and the answer is a hint on the rows already on "
        "screen ('matched Ada Lovelace'). The durable form of the question is "
        "already served on both other surfaces: `agnes admin user show` and "
        "the MCP user tools list a person's groups by id. It replaced matching "
        "against every group's full roster shipped in the overview payload "
        "(audit S2), which is why the roster no longer ships."
    ),
    "/api/admin/access/resources/{resource_type}/search": (
        "browser-only admin UI support for the /admin/access per-file grant "
        "picker — the search counterpart to the grandfathered, equally "
        "REST-only GET /api/admin/access-overview it complements (see "
        "app.resource_types._corpus_file_blocks). Granting per-file access "
        "is an admin-console action; there is no analyst/agent workflow "
        "that browses individual file grant candidates by name"
    ),
    "/api/certification-requests/prefill": (
        "browser-only support for the certification request form opened from a "
        "report's trusted numbers page: it resolves the link's artifact, "
        "version, query and result hints against the signed-in reader. Agents "
        "and the CLI file a request directly with the target they already know "
        "(`agnes certification-request file`, `certification_request_file`)"
    ),
    "/api/chat/citation": (
        "one browser-shaped read behind the chat's citation panel (#2258) — "
        "'what should the panel beside this answer show for this chip'. It "
        "composes an eyebrow, a title, facts, code blocks, a column list and "
        "one door out of FOUR different registries, chosen by the chip's kind, "
        "because those four answer to four different access rules and none of "
        "them is a rule a browser should hold a copy of. Every FACT it returns "
        "is already reachable on both other surfaces, by a better route than "
        "this one: `agnes catalog` / `catalog_tables` and `agnes schema` for a "
        "table, the metric lookup for a metric, `agnes glossary show|search` "
        "and the glossary tools for a term, `agnes collections cat` / "
        "`collection_file_read` for a document's text. What this adds is the "
        "COMPOSITION and the panel's own vocabulary, which is layout — an "
        "analyst at a terminal wants the thing, not a description of a panel, "
        "and an agent that called this would be asking for a UI payload it "
        "cannot render. Same reasoning as /api/admin/groups/member-search "
        "above: the durable form of every question here is already served "
        "elsewhere; this is the shape one page needs"
    ),
    "/api/knowledge/digests": (
        "enumerating maintained digests for a WEB surface (TCRD-250). Both "
        "other surfaces already RECEIVE digests by a better route than a "
        "list call: `agnes pull` writes every granted digest to "
        "`.claude/rules/ka_<slug>.md` from the manifest "
        "(app/api/sync.py::_digest_entries), and a chat agent therefore "
        "reads them as files already in its sandbox rather than by calling "
        "a tool. This route exists only because a browser cannot read that "
        "directory — it is the enumeration a page needs, not an analyst "
        "query. Same reasoning as the grandfathered GET "
        "/api/graph/ingest-runs. The digest CONTENT endpoint it pairs with "
        "is itself grandfathered, and is what `agnes pull` calls"
    ),
    "/api/admin/upgrade-freeze": (
        "per-instance auto-upgrade freeze (TCRD-238) — deliberately never "
        "MCP-exposed per the 'operator security-posture' standing exemption "
        "in CONTRIBUTING.md: an agent-invokable tool that can suspend a "
        "fleet's upgrade path (and therefore its security patching) is a "
        "denial-of-patching seam, not a convenience. No CLI surface either: "
        "the consumer is the host's own cron tick reading a marker on the "
        "state disk, and the human who sets it is the operator already in "
        "/admin before a demo — an `agnes admin` verb would be a third way "
        "to write one file, with no analyst workflow behind it"
    ),
    "/api/admin/wallet/key": (
        "Agent Wallet operating key provisioning — CLI-reachable via "
        "`agnes admin wallet key set|generate|delete`, deliberately never "
        "MCP-exposed per the 'admin credential-provisioning writes' standing "
        "exemption in CONTRIBUTING.md: an agent-invokable tool that can set "
        "the key that signs payments is the privilege-provisioning seam that "
        "paragraph names"
    ),
    "/api/admin/wallet/rpc-url": (
        "Agent Wallet chain RPC URL provisioning — CLI-reachable via "
        "`agnes admin wallet rpc set`, never MCP-exposed per the 'admin "
        "credential-provisioning writes' standing exemption in "
        "CONTRIBUTING.md (the URL usually embeds a provider key)"
    ),
    "/api/v1/wallet/allowances": (
        "Spending Allowance list and set — CLI-reachable via `agnes admin "
        "wallet allowance list|set`, never MCP-exposed: spending authority; "
        "never MCP, per the standing 'spending-authority writes are "
        "human-only' exemption in CONTRIBUTING.md"
    ),
    "/api/v1/wallet/finance/mandates/{mandate_id}/revocation": (
        "Spending Mandate revocation by a wallet manager, with a required "
        "reason — CLI-reachable via `agnes admin wallet mandate revoke`, never "
        "MCP-exposed: spending authority; never MCP, per the standing "
        "'spending-authority writes are human-only' exemption in "
        "CONTRIBUTING.md"
    ),
    "/api/v1/wallet/people": (
        "People directory for assigning a Spending Allowance — CLI-reachable "
        "via `agnes admin wallet people`, manager-only with a human "
        "credential and never MCP-exposed: it exists only to prepare a "
        "Spending Allowance write, so it follows the standing "
        "'spending-authority writes are human-only' exemption in "
        "CONTRIBUTING.md"
    ),
    "/api/v1/wallet/finance/people/{user_id}": (
        "Identity lookup behind the /wallet person page, so a person who "
        "only acted on a wallet control or notice still resolves — no CLI command "
        "or MCP tool: every Agent Wallet record the CLI and MCP return "
        "already carries each person's name and email"
    ),
    "/api/v1/wallet/allowances/{user_id}": (
        "Spending Allowance write — CLI-reachable via `agnes admin wallet "
        "allowance set`, never MCP-exposed: spending authority; never MCP, "
        "per the standing 'spending-authority writes are human-only' "
        "exemption in CONTRIBUTING.md"
    ),
    "/api/v1/wallet/allowances/{user_id}/freeze": (
        "Spending Allowance freeze/unfreeze — CLI-reachable via `agnes admin "
        "wallet allowance freeze|unfreeze`, never MCP-exposed: spending "
        "authority; never MCP, per the standing 'spending-authority writes are "
        "human-only' exemption in CONTRIBUTING.md"
    ),
    "/api/v1/wallet/mandates": (
        "Spending Mandate create and list — CLI-reachable via `agnes wallet "
        "mandate create|list`, never MCP-exposed: spending authority; never "
        "MCP, per the standing 'spending-authority writes are human-only' "
        "exemption in CONTRIBUTING.md"
    ),
    "/api/v1/wallet/mandates/{mandate_id}": (
        "Spending Mandate edit and revoke — CLI-reachable via `agnes wallet mandate "
        "update|revoke`, never MCP-exposed: spending authority; never MCP, per the "
        "standing 'spending-authority writes are human-only' exemption in "
        "CONTRIBUTING.md"
    ),
    "/api/v1/wallet/merchants": (
        "Merchant list — CLI-reachable via `agnes admin wallet merchants`, "
        "no MCP tool: it is read next to the Merchant status writes, which "
        "are spending authority and never MCP, per the standing "
        "'spending-authority writes are human-only' exemption in "
        "CONTRIBUTING.md; finance reads the Merchants only to decide one"
    ),
    "/api/v1/wallet/notices": (
        "Agent Wallet notice list — CLI-reachable via `agnes admin wallet "
        "notices` and shown on the /wallet page, no MCP tool: it is the "
        "finance people's lasting record of alerts the wallet already "
        "pushed to them in-app and by email; an agent reads its own budget "
        "through `wallet_status`"
    ),
    "/api/v1/wallet/notices/{notice_id}/acknowledgement": (
        "Agent Wallet notice acknowledgement — CLI-reachable via `agnes admin "
        "wallet notice ack`, never MCP-exposed: a human-only finance workflow "
        "step that records who took the notice on; an agent reads the notice "
        "through `wallet_notice`"
    ),
    "/api/v1/wallet/notices/{notice_id}/resolution": (
        "Agent Wallet notice resolution — CLI-reachable via `agnes admin "
        "wallet notice resolve --note`, never MCP-exposed: a human-only "
        "finance workflow step that closes the notice with the person's note; "
        "an agent reads the notice through `wallet_notice`"
    ),
    "/api/v1/wallet/notice-settings": (
        "Personal Agent Wallet email preference — CLI-reachable via `agnes "
        "admin wallet notice-settings`, never MCP-exposed: a human's own "
        "delivery preference, read and set only with a human credential"
    ),
    "/api/v1/wallet/merchants/{merchant_id}": (
        "Merchant read, block, promote and reset — CLI-reachable via `agnes admin "
        "wallet merchant show|block|promote|unblock`, never MCP-exposed: spending "
        "authority; never MCP, per the standing 'spending-authority writes "
        "are human-only' exemption in CONTRIBUTING.md"
    ),
    "/api/v1/wallet/freeze": (
        "Agent Wallet freeze — CLI-reachable via `agnes admin wallet "
        "freeze`, never MCP-exposed: spending authority; never MCP, per the "
        "standing 'spending-authority writes are human-only' exemption in "
        "CONTRIBUTING.md"
    ),
    "/api/v1/wallet/unfreeze": (
        "Agent Wallet unfreeze — CLI-reachable via `agnes admin wallet "
        "unfreeze`, never MCP-exposed: spending authority; never MCP, per "
        "the standing 'spending-authority writes are human-only' exemption "
        "in CONTRIBUTING.md"
    ),
    "/api/v1/wallet/resume-scan": (
        "Agent Wallet reconciliation resume — CLI-reachable via `agnes admin "
        "wallet resume-scan`, never MCP-exposed: it lifts the halt that "
        "stops spending; never MCP, per the standing 'spending-authority "
        "writes are human-only' exemption in CONTRIBUTING.md"
    ),
    "/api/v1/wallet/access/{access_id}": (
        "one Purchased Access — CLI-reachable via `agnes wallet access "
        "show`; no MCP tool of its own: `wallet_access_list` returns the "
        "same view for every access the caller may see"
    ),
    "/api/v1/wallet/access/tools/{tool}/call": (
        "Purchased Access tool call — CLI-reachable via `agnes wallet access "
        "call`; no generic MCP tool: each adapter tool is its own agent tool "
        "(`apify_search_actors`, …) that reaches this one executor route"
    ),
    "/api/v1/wallet/finance/access/{access_id}/revocation": (
        "Purchased Access revocation by finance — CLI-reachable via `agnes "
        "admin wallet access revoke`, never MCP-exposed per the standing "
        "'spending-authority writes are human-only' exemption in CONTRIBUTING.md"
    ),
    "/api/v1/wallet/finance/access/{access_id}/sharing": (
        "finance narrow-and-lock of a Purchased Access — CLI-reachable via "
        "`agnes admin wallet access narrow`, never MCP-exposed: a human-only "
        "finance control over what agents may share"
    ),
    "/api/v1/wallet/finance/access/{access_id}/sharing-lock": (
        "finance unlock of a Purchased Access's sharing — CLI-reachable via "
        "`agnes admin wallet access unlock`, never MCP-exposed: unlocking lets "
        "agents widen sharing again, a human-only finance decision"
    ),
    "/api/v1/wallet/finance/access/{access_id}/provisioning": (
        "finance re-run of Purchased Access provisioning — CLI-reachable via "
        "`agnes admin wallet access reprovision`, never MCP-exposed: a "
        "human-only recovery of paid credential delivery"
    ),
    "/api/v1/wallet/finance/access/{access_id}/test-calls": (
        "finance test call to a Purchased Access tool — CLI-reachable via "
        "`agnes admin wallet access test`, never MCP-exposed: it spends prepaid "
        "credit under the finance person's own human credential; agents call "
        "the same executor through the `apify_*` tools"
    ),
    "/api/admin/wallet/catalog/refreshes": (
        "x402 discovery catalog refresh — CLI-reachable via `agnes admin "
        "wallet catalog refresh`, never MCP-exposed: an Agent Wallet admin "
        "write, and the wallet's MCP inventory holds no control tool "
        "(tests/test_mcp_wallet_finance_tools.py::test_no_finance_control_tool_exists)"
    ),
    "/api/admin/wallet/secrets": (
        "presence-only status of the Agent Wallet key and RPC URL — "
        "CLI-reachable via `agnes admin wallet secrets`, never MCP-exposed "
        "alongside the credential-provisioning writes it reports on "
        "(CONTRIBUTING.md standing exemption)"
    ),
    "/api/admin/service-accounts": (
        "service-account identity CRUD (issue #1534) — CLI-reachable via "
        "`agnes admin service-account create|list`, deliberately never "
        "MCP-exposed per the 'admin credential-provisioning writes' standing "
        "exemption in CONTRIBUTING.md: an agent-invokable tool that can "
        "mint a new headless identity is the same privilege-provisioning "
        "seam that paragraph names, one level up from minting a credential "
        "for an existing one"
    ),
    "/api/admin/service-accounts/{service_account_id}/tokens": (
        "mints a durable PAT for a service account (issue #1534) — "
        "CLI-reachable via `agnes admin service-account token`, deliberately "
        "never MCP-exposed per the 'admin credential-provisioning writes' "
        "standing exemption in CONTRIBUTING.md: an agent-invokable tool that "
        "can mint a fresh, independently-usable credential is exactly the "
        "privilege-escalation seam that paragraph names"
    ),
    "/api/admin/service-accounts/{service_account_id}": (
        "PATCH flips a service account's `users.active` and sets its purpose "
        "and owner group (issue #1534), GET reads its owner, groups, rights and "
        "tokens — CLI-reachable via `agnes admin service-account "
        "deactivate|activate|update|show`, deliberately never MCP-exposed: same "
        "class as the credential-provisioning writes above, since deactivating "
        "is what makes the account's already-minted PATs stop authenticating, "
        "and the GET lists those tokens with where they were last used"
    ),
    "/api/admin/issue-connectors/{connector_id}/token": (
        "mints a fresh token for an Issue Connector's service account and revokes its earlier ones (#7448), "
        "CLI-reachable via `agnes admin issue connector rotate-token`, never MCP-exposed per the 'admin "
        "credential-provisioning writes' standing exemption in CONTRIBUTING.md, the same reason as "
        "/api/admin/service-accounts/{service_account_id}/tokens"
    ),
    "/api/admin/issue-connectors/{connector_id}/resync": (
        "expires every feed cursor an Issue Connector holds (#7448), CLI-reachable via `agnes admin issue "
        "connector resync`; an operational lever on a machine's session, kept off MCP with the connector's "
        "other writes, which mint or revoke its credentials"
    ),
    "/api/issue-connector/v1/me": (
        "the Issue Connector API (#7448): called only by a connector's own token, which carries the "
        "server-minted write:issue-connector scope and is refused on every other route. The caller is a "
        "machine, so there is no analyst CLI or MCP analogue; an admin reads the same settings through "
        "`agnes admin issue connector show` and the issue_connector_get tool"
    ),
    "/api/issue-connector/v1/reports": (
        "the Issue Connector API (#7448): a connector files a report from a thread on a poster's behalf with its "
        "own scoped token. The caller is a machine; people file through `agnes issue report` and report_issue"
    ),
    "/api/issue-connector/v1/comments": (
        "the Issue Connector API (#7448): a connector adds a thread message to a linked report with its own scoped "
        "token. The caller is a machine; people comment through `agnes issue comment` and issue_comment"
    ),
    "/api/issue-connector/v1/comments/{comment_id}/uploads": (
        "the Issue Connector API (#8961): a connector attaches a file to a comment it added with its own scoped "
        "token. The caller is a machine; people attach files in the web app's reply box and through issue_comment"
    ),
    "/api/issue-connector/v1/reports/{report_id}/screenshot": (
        "the Issue Connector API (#8961): a connector attaches the screenshot of a report it filed with its own "
        "scoped token. The caller is a machine; people attach one through `agnes issue report` and report_issue"
    ),
    "/api/issue-connector/v1/resolve": (
        "the Issue Connector API (#7448): a connector resolves a linked report in a responder's name with its own "
        "scoped token. The caller is a machine; responders resolve through `agnes issue resolve` and "
        "resolve_assigned_issue"
    ),
    "/api/issue-connector/v1/answer": (
        "the answer-first hold (#7488): the answer-first connector answers a held report with its own scoped token. "
        "The caller is a machine; people answer through `agnes admin issue reply` and issue_comment"
    ),
    "/api/issue-connector/v1/followups": (
        "the answer-first hold: the answer-first connector adds a follow-up answer to a report it answered, with its "
        "own scoped token. The caller is a machine; people reply through `agnes admin issue reply` and issue_comment"
    ),
    "/api/issue-connector/v1/feed": (
        "the Issue Connector API (#7448): a connector reads the events of its linked reports with its own scoped "
        "token. The caller is a machine; people read a thread through `agnes issue show` and get_issue"
    ),
    "/api/issue-connector/v1/acks": (
        "the Issue Connector API (#7448): a connector acks the events it posted to its threads with its own scoped "
        "token. The caller is a machine, and acking a delivery has no analyst analogue"
    ),
    "/api/issue-connector/v1/links": (
        "the Issue Connector API (#7448): a connector pages its links to catch up after a resync with its own scoped "
        "token. The caller is a machine; people list reports through `agnes issue list` and list_my_issues"
    ),
    "/api/admin/service-accounts/{service_account_id}/bound-apps": (
        "UI support for the service account's Deactivate and Delete dialogs "
        "(TEAG-1344 W11c): the same bound apps `agnes admin service-account show` "
        "already lists, served without the service accounts v2 gate so the web "
        "warning works while only Service apps is on"
    ),
    "/api/sync/cancel": (
        "admin operations action on the instance's own data sync (#6955), on REST and "
        "`agnes admin sync-cancel` like its sibling /api/sync/trigger, which has no MCP "
        "tool either: stopping a sync is not an agent task"
    ),
    "/api/own-groups": (
        "machine endpoint of a service app job (TEAG-1344 W35): only a service account "
        "token carrying the Agnes-minted write:own-groups job right may call it, which a "
        "person, the CLI and MCP never hold"
    ),
    "/api/own-groups/{group_id}": (
        "machine endpoint of a service app job (TEAG-1344 W35): only a service account "
        "token carrying the Agnes-minted write:own-groups job right may call it, which a "
        "person, the CLI and MCP never hold"
    ),
    "/api/own-groups/{group_id}/members": (
        "machine endpoint of a service app job (TEAG-1344 W35): only a service account "
        "token carrying the Agnes-minted write:own-groups job right may call it, which a "
        "person, the CLI and MCP never hold"
    ),
    "/api/own-groups/{group_id}/members/add": (
        "machine endpoint of a service app job (TEAG-1344 W35): only a service account "
        "token carrying the Agnes-minted write:own-groups job right may call it, which a "
        "person, the CLI and MCP never hold"
    ),
    "/api/own-groups/{group_id}/members/remove": (
        "machine endpoint of a service app job (TEAG-1344 W35): only a service account "
        "token carrying the Agnes-minted write:own-groups job right may call it, which a "
        "person, the CLI and MCP never hold"
    ),
    "/api/users/lookup": (
        "machine endpoint of a service app job (TEAG-1344 W35): only a service account "
        "token carrying the Agnes-minted read:user-lookup job right may call it, which a "
        "person, the CLI and MCP never hold"
    ),
    "/api/admin/service-accounts/{service_account_id}/policy-tables": (
        "Policy-writer authority provisioning; CLI service-account policy-tables list and admin UI. "
        "Never MCP-exposed under the admin credential-provisioning exemption."
    ),
    "/api/admin/service-accounts/{service_account_id}/policy-tables/{table_id}": (
        "Policy-writer authority provisioning; CLI service-account policy-tables add|remove and admin UI. "
        "Never MCP-exposed under the admin credential-provisioning exemption."
    ),
    "/api/access-policies/context": (
        "Machine-only context read for an active service app job with the server-minted write:access-policies "
        "right; no human CLI or MCP credential may hold that right."
    ),
    "/api/access-policies/{table_id}": (
        "machine endpoint of service app jobs (TEAG-1344 W02): only a service "
        "account token carrying the Agnes-minted write:access-policies job right "
        "may call it, which a person, the CLI and MCP never hold"
    ),
    "/api/service-problems": (
        "machine endpoint of service app jobs (TEAG-1344 W23): only a service "
        "account token carrying the Agnes-minted write:service-problems scope "
        "may call it, which a person, the CLI and MCP never hold"
    ),
    "/api/admin/sso/config": (
        "external SSO login config (design 2026-08-28) — CLI-reachable via "
        "`agnes admin sso status|set|delete`, deliberately never MCP-exposed: "
        "the PUT/DELETE reconfigure which external tenant this instance "
        "trusts to assert identities (the 'admin credential-provisioning "
        "writes' standing exemption in CONTRIBUTING.md), and the GET "
        "enumerates the instance's auth posture (the 'operator "
        "security-posture diagnostics' standing exemption)"
    ),
    "/api/admin/group-sources/okta": (
        "Okta group source (design 2026-10-03) — CLI-reachable via "
        "`agnes admin group-source okta status`, deliberately never MCP-exposed: "
        "it enumerates the instance's auth posture (the 'operator "
        "security-posture diagnostics' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/okta/config": (
        "Okta group source (design 2026-10-03) — CLI-reachable via "
        "`agnes admin group-source okta set`, deliberately never MCP-exposed: "
        "it reconfigures which directory this instance trusts to assign group "
        "memberships and the credential it authenticates with (the 'admin "
        "credential-provisioning writes' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/okta/key": (
        "Okta group source (design 2026-10-03) — CLI-reachable via "
        "`agnes admin group-source okta new-key`, deliberately never MCP-exposed: "
        "it reconfigures which directory this instance trusts to assign group "
        "memberships and the credential it authenticates with (the 'admin "
        "credential-provisioning writes' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/okta/test": (
        "Okta group source (design 2026-10-03) — CLI-reachable via "
        "`agnes admin group-source okta test`, deliberately never MCP-exposed: "
        "it enumerates the instance's auth posture (the 'operator "
        "security-posture diagnostics' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/okta/state": (
        "Okta group source (design 2026-10-03) — CLI-reachable via "
        "`agnes admin group-source okta enable` and `disable`, deliberately never MCP-exposed: "
        "it reconfigures which directory this instance trusts to assign group "
        "memberships and the credential it authenticates with (the 'admin "
        "credential-provisioning writes' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/okta/bindings": (
        "Okta group source (design 2026-10-03) — CLI-reachable via "
        "`agnes admin group-source okta bindings`, deliberately never MCP-exposed: "
        "it enumerates the instance's auth posture (the 'operator "
        "security-posture diagnostics' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/okta/bindings/{user_id}": (
        "Okta group source (design 2026-10-03) — CLI-reachable via "
        "`agnes admin group-source okta unlink`, deliberately never MCP-exposed: "
        "it reconfigures which directory this instance trusts to assign group "
        "memberships and the credential it authenticates with (the 'admin "
        "credential-provisioning writes' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/entra": (
        "Entra group source (TEAG-398) — CLI-reachable via `agnes admin group-source entra status`, "
        "deliberately never MCP-exposed: it enumerates the instance's auth posture (the 'operator security-posture diagnostics' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/entra/config": (
        "Entra group source (TEAG-398) — CLI-reachable via `agnes admin group-source entra set`, "
        "deliberately never MCP-exposed: it reconfigures which directory this instance trusts to assign group memberships (the 'admin credential-provisioning writes' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/entra/client-secret": (
        "Entra group source (TEAG-398) — CLI-reachable via `agnes admin group-source entra set-secret` and `clear-secret`, "
        "deliberately never MCP-exposed: it stores the credential it authenticates with; vault writes are never MCP-exposed (the 'admin credential-provisioning writes' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/entra/test": (
        "Entra group source (TEAG-398) — CLI-reachable via `agnes admin group-source entra test`, "
        "deliberately never MCP-exposed: it enumerates the instance's auth posture (the 'operator security-posture diagnostics' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/entra/state": (
        "Entra group source (TEAG-398) — CLI-reachable via `agnes admin group-source entra enable` and `disable`, "
        "deliberately never MCP-exposed: it reconfigures which directory this instance trusts to assign group memberships (the 'admin credential-provisioning writes' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/entra/bindings": (
        "Entra group source (TEAG-398) — CLI-reachable via `agnes admin group-source entra bindings`, "
        "deliberately never MCP-exposed: it enumerates the instance's auth posture (the 'operator security-posture diagnostics' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/entra/bindings/{user_id}": (
        "Entra group source (TEAG-398) — CLI-reachable via `agnes admin group-source entra unlink`, "
        "deliberately never MCP-exposed: it reconfigures which directory this instance trusts to assign group memberships (the 'admin credential-provisioning writes' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/google": (
        "Google group source (TEAG-1476) — CLI-reachable via `agnes admin group-source google show`, "
        "deliberately never MCP-exposed: it enumerates the instance's auth posture (the 'operator security-posture diagnostics' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/google/config": (
        "Google group source (TEAG-1476) — CLI-reachable via `agnes admin group-source google configure`, "
        "deliberately never MCP-exposed: it reconfigures which directory this instance trusts to assign group memberships (the 'admin credential-provisioning writes' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/google/service-account-key": (
        "Google group source (TEAG-1476) — CLI-reachable via `agnes admin group-source google set-key` and `clear-key`, "
        "deliberately never MCP-exposed: it stores the credential it authenticates with; vault writes are never MCP-exposed (the 'admin credential-provisioning writes' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/google/test": (
        "Google group source (TEAG-1476) — CLI-reachable via `agnes admin group-source google test`, "
        "deliberately never MCP-exposed: it enumerates the instance's auth posture (the 'operator security-posture diagnostics' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/group-sources/google/state": (
        "Google group source (TEAG-1476) — CLI-reachable via `agnes admin group-source google enable` and `disable`, "
        "deliberately never MCP-exposed: it reconfigures which directory this instance trusts to assign group memberships (the 'admin credential-provisioning writes' standing exemption in CONTRIBUTING.md)"
    ),
    "/api/admin/sso/client-secret": (
        "external SSO client secret (write-only vault write) — CLI-reachable "
        "via `agnes admin sso set-secret|clear-secret`, deliberately never "
        "MCP-exposed per the 'admin credential-provisioning writes' standing "
        "exemption in CONTRIBUTING.md: an agent-invokable tool that stores "
        "the credential a third-party tenant authenticates with is a "
        "privilege-escalation seam, not a convenience"
    ),
    "/api/admin/jira-secrets": (
        "Jira connector secret and setting sources (never a value) - "
        "CLI-reachable via `agnes admin jira-secret status`, deliberately "
        "never MCP-exposed per the 'operator security-posture diagnostics' "
        "standing exemption in CONTRIBUTING.md: it reports where the "
        "credentials this instance authenticates to Jira with come from"
    ),
    "/api/admin/jira-secrets/{name}": (
        "Jira connector secret set/rotate/clear (write-only vault write) - "
        "CLI-reachable via `agnes admin jira-secret set|clear`, deliberately "
        "never MCP-exposed per the 'admin credential-provisioning writes' "
        "standing exemption in CONTRIBUTING.md: an agent-invokable tool that "
        "stores the credential an external system authenticates with is a "
        "privilege-escalation seam, not a convenience"
    ),
    "/api/admin/issue-triage/rubric": (
        "the issue triage rubric decides which issue reports leave the instance for the support tracker; "
        "CLI-reachable via `agnes admin issue rubric show|set` and deliberately not an MCP tool: a write would let "
        "a prompt-injected session re-point which reports reach an outside service, and GET and PUT share this one "
        "path. A read-only tool can join the responder tools of a later wave as its own cohort row"
    ),
    "/api/admin/support-secrets": (
        "support-mirror shared secrets presence/source (never a value) - "
        "CLI-reachable via `agnes admin support-secret status`, deliberately "
        "never MCP-exposed per the 'operator security-posture diagnostics' "
        "standing exemption in CONTRIBUTING.md: it reports where the "
        "credentials that authenticate this instance to and from its support "
        "tracker come from"
    ),
    "/api/admin/support-secrets/{name}": (
        "support-mirror shared secret set/rotate/clear (write-only vault "
        "write) - CLI-reachable via `agnes admin support-secret set|clear`, "
        "deliberately never MCP-exposed per the 'admin credential-provisioning "
        "writes' standing exemption in CONTRIBUTING.md: an agent-invokable "
        "tool that stores the credential an external tracker authenticates "
        "with is a privilege-escalation seam, not a convenience"
    ),
    "/api/admin/data-app-files-secrets": (
        "hosted-app file store credentials presence (never a value) - "
        "CLI-reachable via `agnes admin data-app-files-secret status`, deliberately "
        "never MCP-exposed per the 'operator security-posture diagnostics' "
        "standing exemption in CONTRIBUTING.md: it reports whether the "
        "credentials this instance uses for its object store are stored"
    ),
    "/api/admin/data-app-files-secrets/{name}": (
        "hosted-app file store credential set/clear (write-only vault write) - "
        "CLI-reachable via `agnes admin data-app-files-secret set|clear`, "
        "deliberately never MCP-exposed per the 'admin credential-provisioning "
        "writes' standing exemption in CONTRIBUTING.md: an agent-invokable "
        "tool that stores an object-store credential is a privilege-escalation "
        "seam, not a convenience"
    ),
    "/api/v1/agents/{agent_id}/instruction-artifact": (
        "agent instruction-artifact binding (owner/admin) - CLI-reachable via "
        "`agnes agent instruction-artifact <slug> [--set <id> | --clear]`, "
        "deliberately no MCP tool: binding the artifact an agent takes its "
        "instructions from is owner configuration of the agent's identity, "
        "not an action an agent invokes"
    ),
    "/api/v1/agents/{agent_id}/voice-settings": (
        "agent voice-call settings and usage (owner/admin) - CLI-reachable via "
        "`agnes agent voice-settings <slug>`, deliberately no MCP tool: "
        "configuring an agent's voice line and the phone number that reaches "
        "it is owner configuration, not an action an agent invokes"
    ),
    "/api/v1/agents/{slug}/voice/ticket": (
        "one-shot 60 s ticket that admits a browser call and opens its audio "
        "WebSocket (WS /api/v1/agents/{slug}/voice); a call is live microphone "
        "and speaker audio, which neither the CLI nor an MCP client can carry"
    ),
    "/api/v1/voice/calls/current": (
        "the caller's own active voice call - read only by the browser page to "
        "restore call presence after a reload; a call is browser/phone audio, "
        "which neither the CLI nor an MCP client can carry"
    ),
    "/api/voice/twilio/incoming": (
        "Twilio voice webhook for an agent's phone number - Twilio is the only "
        "caller, signed with the account's auth token; a phone call is audio "
        "that neither the CLI nor an MCP client can carry"
    ),
    "/api/voice/twilio/status": (
        "Twilio status callback that closes a phone call when the caller hangs "
        "up - Twilio is the only caller, signed; no human or agent surface"
    ),
    "/api/voice/twilio/outbound/opening": (
        "Twilio Gather callback that opens a workflow phone call after the callee spoke first - Twilio is the "
        "only caller, signed; a phone call is audio that neither the CLI nor an MCP client can carry"
    ),
    "/api/voice/twilio/extension": (
        "Twilio Gather callback that routes a switchboard call by agent extension - "
        "Twilio is the only caller, signed; a phone call is audio that neither the "
        "CLI nor an MCP client can carry"
    ),
    "/api/voice/twilio/pin": (
        "Twilio Gather callback that checks the caller's phone PIN for a PIN-protected "
        "agent - Twilio is the only caller, signed; no human or agent surface"
    ),
    "/api/teams/bind/preview": (
        "read side of the Teams account linking for the browser page /teams/bind, "
        "same browser-only flow and reason as /api/teams/bind"
    ),
    "/api/teams/messages": (
        "inbound Microsoft Teams webhook - system-to-system, admitted by the Bot Framework "
        "token, never a session/PAT; same webhook carve-out class as /api/slack/events. "
        "No analyst CLI/MCP analogue, the Bot Framework Connector is the only caller."
    ),
    "/api/teams/bind": (
        "Teams account linking for the browser page /teams/bind - the one-time code "
        "reaches a person only in their Teams chat with the bot and is confirmed "
        "while signed in to the browser, the same browser-only flow as "
        "/api/slack/bind; a CLI or MCP surface would let a token holder link a "
        "Teams account without the person seeing which account it is"
    ),
    "/api/admin/teams-secrets": (
        "Microsoft Teams bot secret presence and settings status (never a value) - "
        "CLI-reachable via `agnes admin teams-secret status`, deliberately never "
        "MCP-exposed per the 'operator security-posture diagnostics' standing "
        "exemption in CONTRIBUTING.md: it reports which credential the Teams bot "
        "authenticates to Microsoft with is stored"
    ),
    "/api/admin/teams-secrets/{name}": (
        "Microsoft Teams app password set/rotate/clear (write-only vault write) - "
        "CLI-reachable via `agnes admin teams-secret set|clear`, deliberately never "
        "MCP-exposed per the 'admin credential-provisioning writes' standing exemption "
        "in CONTRIBUTING.md: an agent-invokable tool that stores the credential an "
        "external provider authenticates with is a privilege-escalation seam"
    ),
    "/api/admin/google-chat": (
        "Google Chat notifications' key presence and status (never a value) - "
        "CLI-reachable via `agnes admin google-chat status`, deliberately never "
        "MCP-exposed per the 'operator security-posture diagnostics' standing "
        "exemption in CONTRIBUTING.md: it reports which credential Agnes "
        "authenticates to Google with"
    ),
    "/api/admin/google-chat/service-account-key": (
        "Google Chat service account key set/rotate/clear (write-only vault write) - "
        "CLI-reachable via `agnes admin google-chat set-key|unset-key`, deliberately never "
        "MCP-exposed per the 'admin credential-provisioning writes' standing exemption "
        "in CONTRIBUTING.md: an agent-invokable tool that stores the credential an "
        "external provider authenticates with is a privilege-escalation seam"
    ),
    "/api/admin/google-chat/bindings/{user_id}": (
        "forget one person's Google Chat binding so the next message looks them up "
        "again - CLI-reachable via `agnes admin google-chat forget-binding`, "
        "deliberately never MCP-exposed: it decides which Google Chat user a "
        "person's notifications go to, an identity-binding repair an admin makes "
        "after checking the Workspace change, never an agent's action"
    ),
    "/api/admin/google-chat/test": (
        "Google Chat test message to the calling admin, with a setup diagnosis - "
        "CLI-reachable via `agnes admin google-chat test`, deliberately never "
        "MCP-exposed per the 'operator security-posture diagnostics' standing "
        "exemption in CONTRIBUTING.md: its answer names which Google permission "
        "the instance's service account lacks"
    ),
    "/api/admin/voice-secrets": (
        "voice-call secrets presence (never a value) - CLI-reachable via "
        "`agnes admin voice-secret status`, deliberately never MCP-exposed per "
        "the 'operator security-posture diagnostics' standing exemption in "
        "CONTRIBUTING.md: it reports which credentials this instance calls "
        "Gemini and Twilio with are stored"
    ),
    "/api/admin/voice-secrets/{name}": (
        "voice-call secret set/rotate/clear (write-only vault write) - "
        "CLI-reachable via `agnes admin voice-secret set|clear`, deliberately "
        "never MCP-exposed per the 'admin credential-provisioning writes' "
        "standing exemption in CONTRIBUTING.md: an agent-invokable tool that "
        "stores the credential an external provider authenticates with is a "
        "privilege-escalation seam, not a convenience"
    ),
    "/api/me/phone-numbers": (
        "caller's own phone numbers and verification-call enrolment - profile "
        "page only; registering the number the phone channel trusts as the "
        "caller is an identity binding, session-only"
    ),
    "/api/me/phone-numbers/{challenge_id}/verify": (
        "phone-number enrolment code entry - profile page only; registering "
        "the number the phone channel trusts as the caller is an identity "
        "binding, session-only"
    ),
    "/api/me/phone-numbers/{number_id}": (
        "removing one of the caller's phone numbers - profile page only; "
        "registering the number the phone channel trusts as the caller is an "
        "identity binding, session-only"
    ),
    "/api/me/home/day/brief": "the Home day panel's on-request brief, written for the person looking at their own meeting or issue - an agent or the CLI asks chat, which reads the same connections and writes its own brief",
    "/api/me/home/day/tasks/{key}": "the Home issue panel's detail view (one of the caller's own Linear issues, trimmed for that panel) - the underlying data is already MCP-exposed as the get_issue and list_comments passthrough rows, which agents and CLI call directly",
    "/api/me/home/day/{kind}": "presentation feed for the Home Today and Tasks cards (filtered, sorted and capped for that layout, like the other Home endpoints) - the underlying data is already MCP-exposed as the list_events and list_issues passthrough rows, which agents and CLI query directly with their own filters",
    "/api/page-data/settings": "values one SPA page reads to draw itself (D55: they left the per-route bootstrap) - presentation state of the web page, not data an agent or the CLI reads",
    "/api/page-data/memory-review": "values one SPA page reads to draw itself (D55: they left the per-route bootstrap) - presentation state of the web page, not data an agent or the CLI reads",
    "/api/page-data/artifacts": "values one SPA page reads to draw itself (D55: they left the per-route bootstrap) - presentation state of the web page, not data an agent or the CLI reads",
    "/api/page-data/chat": "values one SPA page reads to draw itself (D55: they left the per-route bootstrap) - presentation state of the web page, not data an agent or the CLI reads",
    "/api/page-data/artifact-updates": "values one SPA page reads to draw itself (D55: they left the per-route bootstrap) - presentation state of the web page, not data an agent or the CLI reads",
    "/api/page-data/home": "values one SPA page reads to draw itself (D55: they left the per-route bootstrap) - presentation state of the web page, not data an agent or the CLI reads",
    "/api/page-data/refusal": "the refusal page client navigation draws, the same one a document load renders (D52) - presentation state of the web page, not data an agent or the CLI reads",
    "/api/me/home/layout": "caller's own saved Home arrangement, synced across their devices - a web-only preference of the Home page, not data an agent reads or changes",
    "/api/me/home/pins": "caller's own Home layout (pinned tiles) - a web-only arrangement of the Home page, not data an agent reads or changes",
    "/api/me/home/pins/from-query": "pins a chat answer's single number to the caller's own Home from the chat page's Pin to Home action - a person-only, web-only gesture; agents and CLI publish artifacts through the artifact tools instead",
    "/api/me/home/pins/order": "reorders the caller's own pinned Home tiles - drag-and-drop on the Home page only",
    "/api/me/home/pins/{pin_id}": "removes one of the caller's own pinned Home tiles - Home page only",
    "/api/nav-pins": "caller's own pinned apps and app tabs in the left menu - a web-only arrangement of the rail, not data an agent reads or changes",
    "/api/nav-pins/{pin_id}": "removes one of the caller's own pinned apps or tabs from the left menu - rail arrangement only, web only",
    "/api/app-menu": "the shared left-menu sections built from hosted apps' pages, filtered to apps the caller can open - feeds the web rail only, not data an agent reads or changes",
    "/api/app-menu/{slug}": "an admin arranges one app's pages as a shared left-menu section from the app's settings sheet - web rail arrangement only",
    "/api/me/home/tile-candidates": "lists what the caller can pin to their Home - feeds the Home customise picker only",
    "/api/me/home/pins/metric": "pins a semantic-layer metric to the caller's own Home from the Add numbers dialog - Home page only",
    "/api/me/home/metrics/{metric_id}": "one metric value for a Home tile - the CLI and MCP already read metrics and run their SQL through the query surfaces",
    "/api/me/home/pins/app": "pins a number a hosted app declares as a metric to the caller's own Home from the Add numbers dialog - Home page only",
    "/api/me/home/apps/{slug}/numbers/{metric}": "one hosted-app number for a Home tile - the CLI and MCP already read the same data through the app's own views and read-only actions",
    "/api/me/home/pins/usage": "pins a counted usage number to the caller's own Home from the Add numbers dialog - Home page only",
    "/api/me/home/candidates/{artifact_id}/{name}/value": "one number previewed in Add a number on Home - the CLI and MCP read the same query with agnes artifact query and artifact_query",
    "/api/me/home/pins/{pin_id}/value": "one pinned artifact number for a Home tile - the CLI and MCP read the same query with agnes artifact query and artifact_query",
    "/api/me/home/usage/{key}": "one usage number for a Home tile - the same counts are on the admin Adoption page and /me/activity, which the CLI already reads",
    "/api/me/preferences/language": (
        "caller's own preferred language for the phone-number verification "
        "call and voice calls - profile page only; a personal setting of the "
        "person who speaks on the call, never an agent's choice"
    ),
    "/api/me/preferences/artifact-comment-emails": (
        "caller's own choice of which artifact comments email them - profile "
        "page only; a personal notification setting, never an agent's choice"
    ),
    "/api/me/preferences/question-offers": (
        "caller's own choice of whether Agnes offers them open knowledge questions in chat - Settings, Memory "
        "only; a personal setting, never an agent's choice"
    ),
    "/api/chat/{chat_id}/question-offer": (
        "the line under a finished web chat answer that offers an open knowledge question - web chat only by "
        "design: it must never run in agent, API or scheduled conversations, so it has no CLI or MCP surface"
    ),
    "/api/question-offers/{ask_id}/answer": (
        "answers an open knowledge question offered under a web chat answer - web chat only; admins answer "
        "questions through /api/memory/open-questions, which the CLI and MCP already reach"
    ),
    "/api/chat/{chat_id}/decision-offer": (
        "the decision card under a finished web chat answer - web chat only by design: it must never run in agent, "
        "API or scheduled conversations, so it has no CLI or MCP surface"
    ),
    "/api/decision-offers/{offer_id}": (
        "reads one of the caller's decision cards for the settle page - web only; answering is the person's own "
        "click, never an agent's"
    ),
    "/api/decision-offers/items/{item_id}": (
        "opens the decision card for one open item from a link (Claude Code note, the open items list) - web only, "
        "so settling stays a person's click"
    ),
    "/api/decision-offers/{offer_id}/answer": (
        "answers a decision card - web only and never MCP or CLI: Claude Code auto-allows agnes commands, so a CLI "
        "answer could be given by the agent instead of the person"
    ),
    "/api/decision-offers/{offer_id}/not-sure": (
        "a person's own answer to a decision card - web only, never an agent's"
    ),
    "/api/decision-offers/{offer_id}/not-me": ("declines a decision card - web only, a person's own choice"),
    "/api/decision-offers/{offer_id}/people": (
        "suggests colleagues for the Ask someone step of a decision card - web only, part of the card"
    ),
    "/api/decision-offers/{offer_id}/ask": (
        "forwards a decision card to a colleague the person picked - web only: a message to another person is "
        "always the person's own click, never an agent's"
    ),
    "/api/decision-offers": (
        "lists the open items a person may settle - CLI (agnes open-items) and web only, never MCP: the readings are "
        "colleagues' statements, which must not enter a model's context"
    ),
    "/api/decision-offers/stop": (
        "caller's own choice of whether Agnes shows them decision cards - CLI (agnes open-items off|on) and the card, "
        "a personal setting, never an agent's"
    ),
    "/api/decision-offers/claude-code/shown": (
        "records that the Claude Code Stop hook showed a decision card - reached by the CLI (agnes open-items shown), "
        "never MCP: it exists for the hook's limits"
    ),
    "/api/question-offers/{ask_id}/not-me": (
        "declines an open knowledge question offered under a web chat answer - web chat only, a person's own "
        "choice, never an agent's"
    ),
    "/api/me/preferences/google-chat-notifications": (
        "caller's own choice of whether Agnes sends them Google Chat direct "
        "messages - profile page only; a personal notification setting, never "
        "an agent's choice"
    ),
    "/api/me/phone-pin": (
        "caller's own personal phone PIN (status, set or change, remove) - profile "
        "page only; the PIN is the second factor the phone channel asks for on a "
        "PIN-protected agent, so setting it is session-only and never an agent's action"
    ),
    "/api/me/phone-calls": (
        "caller's own recent phone calls, the spoofing mitigation of the voice design - profile page only (spec 4.6)"
    ),
    "/api/me/phone-calls/{call_id}/report": (
        "reporting a phone call the caller did not make - profile page only, "
        "a person's own judgement and never an agent's (spec 4.6)"
    ),
    "/api/v1/me/push-devices": (
        "the caller's own iPhone push registrations - registered by the iPhone app with the "
        "signed-in person's own personal access token and listed with `agnes push-devices list`; "
        "deliberately never MCP-exposed: a device token binds an alert channel to a person and is "
        "never an agent's action"
    ),
    "/api/v1/me/push-devices/{device_id}": (
        "removing one of the caller's iPhone push registrations - `agnes push-devices remove`; "
        "deliberately never MCP-exposed: it is a person's own device binding, not an agent's action"
    ),
    "/api/v1/me/push-deliveries/opened": (
        "the iPhone app's report that its owner tapped a push notification - accepted only from the personal "
        "access token that registered that phone, so neither the CLI nor MCP has a delivery to report"
    ),
    "/api/admin/push-secrets": (
        "APNs signing key presence (never a value) - CLI-reachable via `agnes admin "
        "push-secret status`, deliberately never MCP-exposed per the 'operator security-posture "
        "diagnostics' standing exemption in CONTRIBUTING.md: it reports which credentials this "
        "instance signs Apple push requests with"
    ),
    "/api/admin/push-secrets/{environment}": (
        "APNs signing key set/rotate/clear (write-only vault write) - CLI-reachable via `agnes "
        "admin push-secret set|clear`, deliberately never MCP-exposed per the 'admin "
        "credential-provisioning writes' standing exemption in CONTRIBUTING.md: an agent-invokable "
        "tool that stores the key an external provider authenticates this instance with is a "
        "privilege-escalation seam, not a convenience"
    ),
    "/api/admin/sso/test-config": (
        "external SSO discovery probe — CLI-reachable via `agnes admin sso "
        "test`, deliberately never MCP-exposed per the 'admin "
        "credential-provisioning writes' standing exemption in "
        "CONTRIBUTING.md (it validates the same credential-trust config the "
        "writes provision, against the live tenant)"
    ),
    "/api/admin/sso/test-result": (
        "read-back of the browser-only SSO test sign-in (`/auth/sso/login?mode=test`), "
        "kept in the admin's session cookie; a CLI or MCP caller never holds that "
        "session, so there is nothing for them to read"
    ),
    "/api/admin/sso/identities": (
        "linked external identities list — CLI-reachable via `agnes admin "
        "sso identities`, deliberately never MCP-exposed (own reasoning, "
        "not a standing-exemption citation): a per-user roster of which "
        "external principal can authenticate as whom (emails + subject "
        "GUIDs) is admin recovery tooling, and handing it to an "
        "agent-invokable tool would give a prompt-injected session a "
        "one-call identity map of the instance; it is not analyst tooling"
    ),
    "/api/users/{user_id}/identity-relink": (
        "admin relink of a user's SSO identity and SharePoint membership snapshot — CLI-reachable via "
        "`agnes admin relink-identity`, never MCP-exposed under the standing credential-provisioning "
        "exemption in CONTRIBUTING.md: it re-points which upstream identity the account authenticates as"
    ),
    "/api/users/{user_id}/email": (
        "admin change of an account's email — CLI-reachable via `agnes admin change-email`, never "
        "MCP-exposed: it changes which address an account signs in as and moves the person's data to it, "
        "so a prompt-injected session must not be able to call it"
    ),
    "/api/users/{user_id}/merge": (
        "admin merge of a duplicate account into the original — CLI-reachable via `agnes admin "
        "merge-accounts`, never MCP-exposed: it moves everything one account owns to another and "
        "deactivates the first, so a prompt-injected session must not be able to call it"
    ),
    "/api/admin/sso/identities/{user_id}": (
        "admin unlink of one external identity — CLI-reachable via `agnes "
        "admin sso unlink`, deliberately never MCP-exposed: unlinking "
        "re-opens first-login email attach for that user (an auth-trust "
        "mutation), and is admin recovery tooling, not analyst tooling"
    ),
    "/api/auth/login-options": (
        "web-page-only read backing the signed-out /login* SPA pages (#3132) — "
        "which sign-in providers the instance offers and its branding; a CLI "
        "or MCP caller is already signed in, so it has no other surface"
    ),
    "/api/setup-advanced": (
        "web-page-only read backing the /setup-advanced SPA migration (#3132) — "
        "shipped reference text with the instance brand and workspace folder "
        "name filled in; the guide is for people reading a page, so it has no "
        "CLI or MCP surface"
    ),
    "/api/home": (
        "web-page-only read backing the /home SPA migration (#3132) — the "
        "caller's setup state, the agent tiles, example prompts and setup "
        "script the onboarding page shows; CLI and MCP callers are already "
        "set up, so it has no other surface"
    ),
    "/api/setup/install": (
        "web-page-only read backing the /setup SPA migration (#3132) — the "
        "server URL, version, CLI profile name and setup script the CLI install "
        "page shows; the CLI and MCP callers are already installed, so it has "
        "no other surface"
    ),
    "/api/store/guardrails": (
        "web-page-only read backing the /store/examples SPA migration — the "
        "content guardrail's thresholds only explain a rejected submission, "
        "and the upload paths that enforce them already report each floor in "
        "their error detail to the CLI and MCP callers"
    ),
    "/api/marketplace/format-guide": (
        "web-page-only read backing the /marketplace/format-guide SPA "
        "migration (issue #3132) — it serves docs/curated-marketplace-format.md, "
        "a marketplace author's reference that ships in the repository and "
        "the image; no analyst workflow reads it from the CLI or an agent"
    ),
    "/api/me/connections": (
        "web-page-only read backing the /me/connections SPA migration — the "
        "per-source state is CLI-reachable via `agnes mcp my-secret status` "
        "and testable via the `my_secret_test` MCP tool; the redirect banner "
        "fields only mean something to the page an OAuth callback lands on"
    ),
    "/api/me/external-identity": (
        "the caller's own external-identity linkage — CLI-reachable via the "
        "`agnes whoami` linked-identity line, deliberately never MCP-exposed "
        "(own reasoning, not a standing-exemption citation: the operator-"
        "diagnostics clause covers instance-wide posture, and this is "
        "self-scoped): it reveals which external principal can authenticate "
        "as the caller (`oid`/`tid`) — auth-linkage reconnaissance a "
        "prompt-injected chat session has no analyst-tooling reason to hold"
    ),
    "/api/me/profile": (
        "web-page-only read backing the /me/profile SPA migration — every "
        "field is already CLI-reachable on its own (`agnes whoami` for the "
        "account, memberships and linked identity, `agnes auth` for the "
        "session); the page needs them in one round trip"
    ),
    "/api/me/setup-code": (
        "browser-session mint behind the /home universal setup prompt — a signed-in "
        "person's page asks for a single-use code that the CLI then consumes via "
        "POST /cli/auth/exchange (the CLI surface). A CLI or MCP caller has a token "
        "already, so minting a code from there is meaningless"
    ),
    "/api/me/sharepoint-access/membership-refresh": (
        "self-service trigger that marks the caller's own SharePoint membership snapshot due now — "
        "CLI-reachable (agnes auth sharepoint-refresh) and on /me/profile, not MCP-exposed: a once-a-minute "
        "operator-style refresh of the caller's own access, not an analyst tool a chat session needs"
    ),
    "/api/me/stats/claude-enterprise": (
        "page-only totals for the /me/activity section; the same rows are read from a terminal or an "
        "agent with `agnes query` and the MCP query tool on the claude_enterprise tables"
    ),
    "/api/me/stats/summary": (
        "self-scoped header of the /me/activity page (activity strip, leaderboard, "
        "last session upload) read by the web page only. It aggregates the "
        "caller's own audit trail for a chart, which a terminal or an agent "
        "does not render"
    ),
    "/api/me/journey/use-anywhere": (
        "bookkeeping write from the /home connect setup: it ticks the caller's own "
        "onboarding step for taking the workspace to their tools. A CLI or MCP "
        "caller is already in one of those tools, so there is nothing to record"
    ),
    "/api/me/onboarding-status": (
        "self-scoped read of users.onboarded polled by the not-yet-onboarded /home "
        "page and printed by `agnes onboarded status` (the CLI surface). An MCP "
        "agent runs inside an installed workspace, so it is past onboarding by "
        "construction — a tool for it would answer a question it cannot ask"
    ),
    "/api/admin/users/{user_id}/library-preview": (
        "feeds the Simulate lens's Library-shaped preview on /admin/access — "
        "a projection of another person's /library page, meaningful only "
        "beside the why-chain that pane renders around it. The sibling "
        "/effective-access is grandfathered REST-only for the same reason. "
        "If an `agnes admin simulate <user>` CLI ever lands, this should "
        "join its cohort rather than stay exempt"
    ),
    "/api/admin/users/{user_id}/shares": (
        "feeds the Shares section of the admin person page — what one person "
        "owns that is shared and with which groups, the person-side view of "
        "/admin/access rows. Same UI-support reason as the grandfathered "
        "sibling /effective-access: no analyst or agent workflow asks it"
    ),
    "/api/admin/users/{user_id}/daily-budget": (
        "one person's daily AI budget and an admin's top-up for today. CLI: "
        "`agnes admin user daily-budget`. Deliberately no MCP tool, per the "
        "standing 'spending-authority writes are human-only' exemption in "
        "CONTRIBUTING.md: an agent-invokable call that raises what a person "
        "may spend today would let a prompt-injected session lift its own cap"
    ),
    "/api/admin/users/{user_id}/revoke-sessions": (
        "server-side session termination without deactivation (issue #1676 "
        "remainder) — admin-only, /admin/access's own security action on "
        "another person's account. Mirrors the grandfathered "
        "/api/memory/admin/bulk-update precedent for an admin-only write "
        "with no analyst/agent workflow behind it: no CLI verb (this is a "
        "one-off incident-response click, not a scriptable analyst task) "
        "and deliberately no MCP tool — an agent-invokable 'force-logout "
        "another user' call is a blast-radius surface CONTRIBUTING.md's "
        "standing exemptions caution against, not a convenience"
    ),
    "/api/auth/keboola/projects": _KEBOOLA_LOGIN_PROJECTS_REASON,
    "/api/admin/artifacts/summaries": (
        "one instance-config switch (`artifacts.summaries.llm_enabled`) and "
        "the read-only name of the configured model, on the "
        "/admin/server-config page's own panel — instance configuration, "
        "which, like the grandfathered GET/POST /api/admin/server-config it "
        "sits beside, is neither an analyst CLI task nor an agent affordance "
        "(an agent flipping which documents get sent to the model is the "
        "blast-radius surface CONTRIBUTING.md's standing exemptions caution "
        "against). The on-demand suggestion itself is triple-surface: "
        "`agnes artifact summary --suggest` / MCP `artifact_suggest_summary`"
    ),
    "/api/admin/workflows/reply-mailbox": (
        "workflow reply mailbox IMAP credentials presence/set/clear — write-only vault write; CLI-reachable via `agnes workflow reply-mailbox set|check|clear`, deliberately "
        "never MCP-exposed. GET (presence-only) is the 'operator security-posture diagnostics' standing "
        "exemption in CONTRIBUTING.md; PUT/DELETE are the 'admin credential-provisioning writes' standing "
        "exemption (same reasoning as `/api/admin/artifacts/usage-telemetry/headers`)"
    ),
    "/api/admin/artifacts/usage-telemetry/headers": (
        "workspace usage-telemetry OTLP auth headers presence/set/clear "
        "(design 2026-09-26 §2) — write-only vault write; CLI-reachable via "
        "`agnes admin artifacts telemetry-headers set|clear|status`, "
        "deliberately never MCP-exposed. GET (presence-only) is the "
        "'operator security-posture diagnostics' standing exemption in "
        "CONTRIBUTING.md (same reasoning as `/api/admin/support-secrets`: it "
        "reports where the credential that authenticates outbound sends to "
        "the collector comes from); PUT/DELETE are the 'admin "
        "credential-provisioning writes' standing exemption (same reasoning "
        "as `/api/admin/support-secrets/{name}`)"
    ),
    "/api/admin/artifacts/store-credentials": (
        "the artifact object store's S3 key pair presence/set/clear (ADR 0008) — "
        "write-only vault write; CLI-reachable via `agnes admin artifacts "
        "store-credentials set|clear|status`, deliberately never MCP-exposed. GET "
        "(presence and source only) is the 'operator security-posture diagnostics' "
        "standing exemption in CONTRIBUTING.md (same reasoning as "
        "`/api/admin/artifacts/usage-telemetry/headers`); PUT/DELETE are the 'admin "
        "credential-provisioning writes' standing exemption"
    ),
    "/api/admin/artifacts/store-probe": (
        "a live test of the artifact object store that writes, reads back and "
        "deletes one probe object — CLI-reachable via `agnes admin artifacts "
        "store-probe`, deliberately never MCP-exposed per the 'admin "
        "credential-provisioning writes' standing exemption in CONTRIBUTING.md "
        "(same reasoning as `/api/admin/artifacts/usage-telemetry/test`: it "
        "validates the key pair the store-credentials writes provision, against "
        "the live store)"
    ),
    "/api/admin/observability/otlp-headers": (
        "the OTLP trace collector's auth headers presence/set/clear (TEAG-230) — "
        "write-only vault write; CLI-reachable via `agnes admin telemetry "
        "otlp-headers set|clear|status`, deliberately never MCP-exposed. GET "
        "(presence-only) is the 'operator security-posture diagnostics' standing "
        "exemption in CONTRIBUTING.md, PUT/DELETE the 'admin credential-provisioning "
        "writes' one — same reasoning as `/api/admin/artifacts/usage-telemetry/headers`"
    ),
    "/api/admin/search/api-key": (
        "the search embedding and re-ranking models' API key presence/set/clear - write-only "
        "vault write; CLI-reachable via `agnes admin search-key status|set|clear`, deliberately "
        "never MCP-exposed. GET (presence-only) is the 'operator security-posture diagnostics' "
        "standing exemption in CONTRIBUTING.md, PUT/DELETE the 'admin credential-provisioning writes' "
        "one (same reasoning as `/api/admin/observability/otlp-headers`)"
    ),
    "/api/admin/search/check": (
        "an admin setup diagnostic of the saved search models: one call to each configured model host "
        "with a fixed sample text and the stored API key. CLI-reachable via `agnes admin search-models "
        "check`, deliberately never MCP-exposed - an agent-invokable probe would make the instance "
        "send its key to a configured host on demand, and setting models up is an operator task"
    ),
    "/api/admin/observability/otlp-test": (
        "one synthetic span sent to the configured OTLP trace collector now "
        "(TEAG-176) — CLI-reachable via `agnes admin telemetry otlp-test`, "
        "deliberately never MCP-exposed per the 'admin credential-provisioning "
        "writes' standing exemption in CONTRIBUTING.md (same reasoning as "
        "`/api/admin/artifacts/usage-telemetry/test`: it validates the endpoint "
        "and headers the writes above provision, against the live collector)"
    ),
    "/api/admin/observability/otlp-status": (
        "trace export posture: collector source/host, header presence and the "
        "content-export policy summary (TEAG-176) — CLI-reachable via `agnes "
        "admin telemetry otlp-status`, deliberately never MCP-exposed per the "
        "'operator security-posture diagnostics' standing exemption in "
        "CONTRIBUTING.md"
    ),
    "/api/admin/artifacts/usage-telemetry/test": (
        "one synthetic OTLP record sent to the admin-configured collector "
        "now (design 2026-09-26 §2) — CLI-reachable via `agnes admin "
        "artifacts telemetry-test`, deliberately never MCP-exposed per the "
        "'admin credential-provisioning writes' standing exemption in "
        "CONTRIBUTING.md (same reasoning as `/api/admin/sso/test-config`: it "
        "validates the same endpoint+headers config the writes above "
        "provision, against the live collector)"
    ),
    "/api/admin/artifacts/usage-telemetry/status": (
        "workspace usage-telemetry delivery health (backlog, last "
        "success/error, paused — design 2026-09-26 §2) — CLI-reachable via "
        "`agnes admin artifacts telemetry-status`, deliberately never "
        "MCP-exposed per the 'operator security-posture diagnostics' "
        "standing exemption in CONTRIBUTING.md: it discloses whether "
        "outbound delivery to an admin-chosen external collector is healthy"
    ),
    "/api/admin/product-events/auth-header": (
        "the product-event receiver's auth header presence/set/clear — write-only "
        "vault write; CLI-reachable via `agnes admin product-events auth-header "
        "set|clear|status`, deliberately never MCP-exposed. GET (presence-only) is "
        "the 'operator security-posture diagnostics' standing exemption in "
        "CONTRIBUTING.md, PUT/DELETE the 'admin credential-provisioning writes' one "
        "(same reasoning as `/api/admin/artifacts/usage-telemetry/headers`)"
    ),
    "/api/admin/product-events/endpoint-secret": (
        "the secret path segment of the product-event receiver's URL presence/set/"
        "clear — write-only vault write; CLI-reachable via `agnes admin "
        "product-events endpoint-secret set|clear|status`, deliberately never "
        "MCP-exposed. GET (presence-only) is the 'operator security-posture "
        "diagnostics' standing exemption in CONTRIBUTING.md, PUT/DELETE the 'admin "
        "credential-provisioning writes' one (same reasoning as "
        "`/api/admin/artifacts/usage-telemetry/headers`)"
    ),
    "/api/admin/product-events/status": (
        "product-event delivery health (queued, last flush/success/error, paused, "
        "rejected, delivery verdict, counts of the last day) — CLI-reachable via "
        "`agnes admin product-events status`, deliberately never MCP-exposed per "
        "the 'operator security-posture diagnostics' standing exemption in "
        "CONTRIBUTING.md: it discloses whether outbound delivery of usage metadata "
        "to an admin-chosen external receiver is healthy"
    ),
    "/api/admin/product-events/send-test": (
        "one synthetic `product.test` event posted to the admin-configured "
        "receiver now — CLI-reachable via `agnes admin product-events send-test`, "
        "deliberately never MCP-exposed per the 'admin credential-provisioning "
        "writes' standing exemption in CONTRIBUTING.md (same reasoning as "
        "`/api/admin/artifacts/usage-telemetry/test`: an operator action that "
        "exercises the endpoint and credentials the writes above provision, "
        "against the live receiver)"
    ),
    "/api/admin/product-events/backfill": (
        "queues the rebuild of product events from existing history for a time "
        "window — CLI-reachable via `agnes admin product-events backfill`, "
        "deliberately never MCP-exposed per the 'admin credential-provisioning "
        "writes' standing exemption in CONTRIBUTING.md (same reasoning as "
        "`/api/admin/artifacts/usage-telemetry/test`: an operator action on the "
        "reporting pipeline the writes above provision; it re-emits in bulk)"
    ),
    "/api/admin/product-events/export": (
        "the product-event pull for a time window — CLI-covered (`agnes admin "
        "product-events export`); no MCP tool by design — handing a live agent a "
        "tool that reads back every person's recorded activity is a bulk admin "
        "export, not an agent-facing query (same reasoning as "
        "`/api/admin/conversations/corpus`)"
    ),
    "/api/admin/ops-export/token": (
        "the ops export Storage token presence/set/clear — write-only vault write; "
        "CLI-reachable via `agnes admin ops-export token set|clear|status`, "
        "deliberately never MCP-exposed. GET (presence-only) is the 'operator "
        "security-posture diagnostics' standing exemption in CONTRIBUTING.md, "
        "PUT/DELETE the 'admin credential-provisioning writes' one (same reasoning "
        "as `/api/admin/product-events/auth-header`); DELETE also switches the "
        "export off for good"
    ),
    "/api/admin/ops-export/status": (
        "ops export health (last attempt and success, failure streak, per-table "
        "outcome) — CLI-reachable via `agnes admin ops-export status`, deliberately "
        "never MCP-exposed per the 'operator security-posture diagnostics' standing "
        "exemption in CONTRIBUTING.md: it discloses whether outbound delivery of "
        "operating aggregates to an operator-chosen Storage destination is healthy"
    ),
    "/api/admin/ops-export/runs": (
        "queues an export run ahead of its schedule — CLI-reachable via `agnes "
        "admin ops-export run`, deliberately never MCP-exposed per the 'admin "
        "credential-provisioning writes' standing exemption in CONTRIBUTING.md "
        "(an operator action on the pipeline the token write provisions; it "
        "re-sends a window of aggregates in bulk)"
    ),
    "/api/admin/ops-export/setup": (
        "configures the ops export destination and Storage token by hand — "
        "CLI-reachable via `agnes admin ops-export setup`, deliberately never "
        "MCP-exposed per the 'admin credential-provisioning writes' standing "
        "exemption in CONTRIBUTING.md: the request body carries the Storage token"
    ),
    "/api/instance-mirror/manifest": (
        "instance mirror export, source side — read only by a target instance's "
        "mirror job with a `read:instance-mirror` service account token; a person, "
        "an admin included, is refused, so no CLI command or MCP tool can call it"
    ),
    "/api/instance-mirror/rows": (
        "instance mirror export page of sessions and Brain rows — machine-to-machine "
        "for a target's mirror job only (scoped service account token); a bulk "
        "export of other people's conversations is never an agent tool"
    ),
    "/api/instance-mirror/children": (
        "instance mirror export of child rows — machine-to-machine for a target's "
        "mirror job only (scoped service account token), same reasoning as /rows"
    ),
    "/api/instance-mirror/eligible": (
        "instance mirror reconcile ids — machine-to-machine for a target's mirror "
        "job only (scoped service account token), same reasoning as /rows"
    ),
    "/api/admin/instance-mirror/status": (
        "instance mirror health on the target — CLI-reachable via `agnes admin "
        "mirror status`, deliberately never MCP-exposed per the 'operator "
        "security-posture diagnostics' standing exemption in CONTRIBUTING.md"
    ),
    "/api/admin/instance-mirror/runs": (
        "queues an instance mirror sync or reset — CLI-reachable via `agnes admin "
        "mirror run|reset`, never MCP-exposed per the 'admin credential-provisioning "
        "writes' standing exemption: an operator action on the pipeline the token "
        "write provisions, copying or deleting another instance's data in bulk"
    ),
    "/api/admin/instance-mirror/sample": (
        "releases copied sessions for a deliberate paid re-run — CLI-reachable via "
        "`agnes admin mirror sample add|clear`, never MCP-exposed: it lifts a cost "
        "gate, an operator decision about spend"
    ),
    "/api/admin/instance-mirror/token": (
        "the instance mirror source token presence/set/clear — write-only vault "
        "write; CLI-reachable via `agnes admin mirror token set|clear|status`, "
        "never MCP-exposed (same reasoning as `/api/admin/ops-export/token`)"
    ),
    "/api/me/home-events": (
        "the Home page's own channel for reporting that a person opened Home or "
        "opened a number or a Needs you item from it — no CLI command and no MCP "
        "tool, because only the web page knows what was on screen and clicked; a "
        "person or an agent never invokes it. It records only the layout, what was "
        "opened and a closed kind, never a title, an id or a value"
    ),
    "/api/me/product-events": (
        "the local MCP bridge's own channel for reporting a tool call it served "
        "itself (`cli/mcp/server.py` is the only caller) — no CLI command, because "
        "a person never types it, and no MCP tool, because it is the write channel "
        "of the bridge itself, not something an agent invokes. It records only a "
        "closed tool name, an outcome and a duration, and a client-reported call "
        "never counts toward an active person"
    ),
    "/api/admin/artifacts/code-review/models": (
        "the option list of the security check's model picker on "
        "/admin/server-config — instance configuration UI support, like the "
        "grandfathered GET/POST /api/admin/server-config it feeds; the value "
        "itself is set through that endpoint (and so through `agnes admin "
        "config apply`), which runs the same model probe as a guard"
    ),
    "/api/admin/artifacts/code-review/test": (
        "the 'Test model' button next to that picker: one admin-only test "
        "call to a model before choosing it. Instance configuration, not an "
        "analyst task, and deliberately no MCP tool (an agent spending model "
        "calls to poke the provider is no affordance); the save path already "
        "runs the same probe for every CLI/API caller"
    ),
    "/api/admin/server-config/overlay": (
        "raw editable-section-only instance.yaml overlay — the export "
        "projection behind `agnes admin config export`/`apply` (Track D3), "
        "CLI-reachable via both subcommands but deliberately never "
        "MCP-exposed per the 'operator security-posture diagnostics' "
        "standing exemption in CONTRIBUTING.md: a one-call dump of the "
        "instance's entire editable config surface (which upstream it "
        "points at, what auth is configured) is reconnaissance in a "
        "prompt-injected chat session, not an agent affordance. Mirrors "
        "the existing grandfathered GET/POST /api/admin/server-config, "
        "which the same reasoning already covers"
    ),
    "/api/admin/server-config/settings": (
        "typed, flat settings list behind the redesigned /admin/server-config "
        "page: presentation plus resolved value, source and env locks for every "
        "server-config field. A web-page read model for the admin screen, "
        "deliberately never MCP-exposed for the same reason as the "
        "GET /api/admin/server-config it mirrors (a one-call map of the "
        "instance's configuration is reconnaissance in a prompt-injected chat "
        "session); `agnes admin config export` already covers the CLI side"
    ),
    "/api/admin/server-config/overview": (
        "attention items, area statuses, setup progress and pending restarts for "
        "the redesigned /admin/server-config page: a web-page read model for "
        "the admin screen, deliberately never MCP-exposed (a one-call map of what "
        "is and is not configured is reconnaissance in a prompt-injected chat "
        "session); the underlying checks are covered by `agnes admin doctor`"
    ),
    "/api/admin/server-config/connection-tests": (
        "latest connection-test result per card on the redesigned "
        "/admin/server-config page (read) and recording a result the page "
        "just ran (write), both a formatted view of audit rows; a web-page "
        "model for the admin screen, deliberately never MCP-exposed, same "
        "reasoning as /api/admin/server-config/settings"
    ),
    "/api/admin/decision-model/token": (
        "the decision model's token presence/set/clear (write-only vault row), credential writes are never "
        "MCP-exposed; the CLI reaches it through `agnes admin decision-model-key`"
    ),
    "/api/admin/session-analysis/sensitivity/provider-key": (
        "the session sensitivity HTTP provider's token presence/set/clear (write-only vault row), "
        "credential writes are never MCP-exposed; the CLI reaches it through `agnes admin sensitivity-key`"
    ),
    "/api/data-packages/{slug}/access-requests": (
        "a reader's own request from the package page, the Not shared with you yet page or the chat card: the "
        "person's click sends it to the operator's approval process, so a CLI copy would offer nothing the button "
        "does and no MCP tool sends it, so a model never asks for access on a person's behalf"
    ),
    "/api/v1/package-access/card": (
        "a card in a person's chat: the agent reads and shows it through the `package_access_offer` MCP tool, and "
        "the person's own click in the browser sends the request; from a terminal the package page shows the same "
        "state"
    ),
    "/api/admin/data-packages/access-requests/decision": (
        "called by the operator's approval process with a service-account token to close a request; it never "
        "grants access, so there is no CLI or MCP tool for a person to run"
    ),
    "/api/admin/access-requests/webhook-secret": (
        "access request webhook signing secret (write-only vault row access_requests/webhook_secret), "
        "deliberately never MCP-exposed per the 'admin credential-provisioning writes' standing exemption in "
        "CONTRIBUTING.md; the CLI reaches it through `agnes admin access-requests webhook-secret-status|set|clear`"
    ),
    "/api/admin/ai/key": (
        "AI key presence/set/clear (write-only vault row ai/api_key), "
        "deliberately never MCP-exposed per the 'admin credential-provisioning "
        "writes' standing exemption in CONTRIBUTING.md; the CLI reaches it "
        "through `agnes admin ai-key`"
    ),
    "/api/admin/ai/providers/{name}/key": (
        "a named AI provider's key presence/set/clear (write-only vault row "
        "ai/providers/<name>/api_key), deliberately never MCP-exposed per the "
        "'admin credential-provisioning writes' standing exemption in "
        "CONTRIBUTING.md; the CLI reaches it through `agnes admin ai-key --provider`"
    ),
    "/api/admin/ai/chat-gateway/key": (
        "the chat LLM gateway's key presence/set/clear (write-only vault row "
        "chat/llm_gateway/api_key), deliberately never MCP-exposed per the "
        "'admin credential-provisioning writes' standing exemption in "
        "CONTRIBUTING.md; the CLI reaches it through `agnes admin ai-key --chat-gateway`"
    ),
    "/api/admin/server-config/history": (
        "plain-language configuration change list for the redesigned "
        "/admin/server-config page, a formatted view of audit rows the "
        "audit log API and `agnes admin audit` already expose; deliberately "
        "never MCP-exposed, same reasoning as /api/admin/server-config/settings"
    ),
    "/api/admin/doctor/new-instance": (
        "deployment-gate doctor (post-deploy smoke checks) — CLI-reachable via "
        "`agnes admin doctor --new-instance` and called by "
        "scripts/ops/post-deploy-smoke-test.sh, but deliberately never "
        "MCP-exposed per the 'operator security-posture diagnostics' standing "
        "exemption in CONTRIBUTING.md: the response enumerates the instance's "
        "auth-configuration posture (which login doors exist, whether "
        "bootstrap is still open, email transport state) — one-call "
        "reconnaissance in a prompt-injected agent session, not an agent "
        "affordance"
    ),
    "/api/admin/doctor/support": (
        "support-bundle doctor (redacted state snapshot) — CLI-reachable via "
        "`agnes doctor` (it renders the server section of the bundle file), "
        "but deliberately never MCP-exposed per the 'operator security-posture "
        "diagnostics' standing exemption in CONTRIBUTING.md: the response "
        "enumerates build fingerprints, schema state and secret PRESENCE — "
        "one-call reconnaissance in a prompt-injected agent session, not an "
        "agent affordance"
    ),
    "/api/admin/mcp-tools/{tool_id}": (
        "read, partial update and delete of one registered MCP tool. CLI-reachable: "
        "`agnes admin mcp tool list|update|delete`. Deliberately never MCP-exposed: "
        "`mutating` is the flag that sends a tool through the approval gate, and the "
        "description and input schema are what the model reads, so a tool an agent "
        "can call that edits them lets a prompt-injected session switch off its own "
        "approval card or rewrite what it is told about a tool - the same "
        "privilege-escalation seam as the standing exemption for admin "
        "credential-provisioning writes in CONTRIBUTING.md and the source-grant "
        "exemption above"
    ),
    "/api/admin/mcp-tools/{tool_id}/projection-map": (
        "names which of a lister tool's columns carry an app's id, URL and "
        "name. The decision is only makeable against the column list a fetch "
        "actually produced, and the wizard's step 2 is the only surface that "
        "renders it — `agnes admin mcp tool list` shows registered tools, not "
        "what one emitted — so a CLI flag or MCP tool would be choosing column "
        "names blind. If a surface ever exposes the fetched columns, this "
        "should follow it there rather than stay REST-only"
    ),
    "/api/connectors/{slug}/prompt": (
        "connector setup prompt for the analyst-laptop install flow — "
        "consumed by `agnes tools show <slug>` (REST+CLI). Deliberately "
        "NOT an MCP tool on either transport: on the server-side foundation "
        "tools (app/api/mcp/foundation_tools.py) it would be a footgun — the "
        "prompt walks through storing credentials in the LOCAL OS keychain "
        "and registering local MCP servers, meaningless inside the chat "
        "sandbox; and the stdio server (cli/mcp/server.py) runs on the "
        "analyst's machine only because the agnes CLI is installed, so "
        "`agnes tools show` is already present in that exact venue — a "
        "tool there would duplicate the CLI surface without adding reach"
    ),
    "/api/me/display-name": (
        "self-service display-name edit (issue #1036) — reachable from the "
        "profile page and `agnes auth set-name`; deliberately no MCP tool: a "
        "one-off personal profile edit is not worth a slot on the agent's "
        "tool surface"
    ),
    "/api/collections/{collection_id}/files/{file_id}/move": _LIBRARY_MOVE_REASON,
    "/api/store/entities/builder/turn": _ENTITY_BUILDER_TURN_REASON,
    "/api/store/entities/builder/preview-agent": _ENTITY_PREVIEW_AGENT_REASON,
    "/api/admin/data-packages/builder/turn": _PACKAGE_BUILDER_TURN_REASON,
    "/api/admin/tables/overview": (
        "admin-only read model for the /admin/tables web page — the same "
        "registry the grandfathered GET /api/admin/registry exposes, plus "
        "package reach the CLI/MCP read via /api/admin/data-packages"
    ),
    "/api/admin/data-packages/overview": (
        "admin-only read model for the /admin/data-packages web page — "
        "the same data the grandfathered GET /api/admin/data-packages "
        "plus /api/admin/grants expose to CLI/MCP"
    ),
    "/api/admin/data-packages/{pkg_id}/quality-report": (
        "machine feed: an operator's quality tool pushes an externally computed "
        "quality-report/v1 document per package on a schedule; reached from the "
        "CLI (`agnes admin data-package quality-report-set` / `-delete`). "
        "Deliberately no MCP tool: an agent has no score to compute or push, and "
        "readers get the stored report through library_show"
    ),
    "/api/admin/data-packages/{pkg_id}/overview": (
        "admin-only read model for the /admin/data-packages/{id} web page — "
        "the same data the grandfathered GET /api/admin/data-packages/{pkg_id} "
        "plus /api/admin/grants expose to CLI/MCP"
    ),
    "/api/mcp/passthrough/sources/{source_id}": (
        "read model for the /connections/{id} web page. Its tool list and "
        "per-tool `mutating` flag are the ones GET /api/mcp/passthrough/tools "
        "already serves to the CLI (cli/mcp/_dynamic_passthrough.py) and the "
        "MCP server, under the same agent-aware authority; the two fields it "
        "adds are page-only render hints — `allowed` (whether the mutating "
        "gate would let this caller run the tool, which a CLI/MCP call "
        "learns by calling it) and `state` (the caller's personal "
        "connection status, which `agnes mcp connect` and GET "
        "/api/mcp/sources/{source_id}/my-secret already cover)"
    ),
    "/api/admin/mcp-sources/builder/turn": _MCP_BUILDER_TURN_REASON,
    "/api/semantic-models/builder/turn": _SEMANTIC_MODEL_BUILDER_TURN_REASON,
    "/api/admin/mcp-sources/preview-introspect": _MCP_PREVIEW_INTROSPECT_REASON,
    "/api/admin/mcp-catalog": (
        "the MCP sources admin page's own catalog-of-cards data (#2828) — a "
        "static list of popular MCP servers merged with which are already "
        "connected. An analyst has no use for a curated 'servers we could "
        "connect' list (they cannot register sources at all — that's admin-"
        "only), and an agent reaching it would learn nothing it can act on. "
        "Connecting itself still goes through the existing, already-"
        "classified /api/admin/mcp-sources create/secret/oauth endpoints."
    ),
    "/api/admin/share-requests": _SHARE_REQUESTS_ADMIN_REASON,
    "/api/admin/share-requests/{request_id}": _SHARE_REQUESTS_ADMIN_REASON,
    "/api/admin/agents/{agent_id}/share-preview": (
        "read model for the approval panel on /admin/agents — what one group "
        "would reach through this agent (owner access intersected with the "
        "agent's scope), resolved from grants, packages and connections that "
        "other already-classified endpoints serve individually. It exists so "
        "the approver sees the whole picture in one call; nothing here is "
        "reachable only through this route"
    ),
    "/api/v1/agents/{agent_id}/panel": (
        "read model for the agent panel docked beside a conversation and opened from "
        "an agent card on /agents — the agent's role, description and reach as the "
        "caller's relationship to it allows, the owner's own team-channel names and "
        "the tabs that relationship may open. Every figure is served by the agent, "
        "reach and channel routes that already have CLI and MCP surfaces; nothing "
        "here is reachable only through this route"
    ),
    "/api/v1/agents/{agent_id}/reach": (
        "read model for the About page of an agent someone shared with you on "
        "/agents — what the agent can reach, phrased for the caller (named items "
        "the caller could see themselves, a count for the rest). It is resolved "
        "from grants, packages and connections that other already-classified "
        "endpoints serve individually, and an agent running a task never needs "
        "it: the runtime already enforces the same scope. Nothing here is "
        "reachable only through this route"
    ),
    "/api/admin/agents/{agent_id}/sharing-history": (
        "read model for the agent panel on /admin/agents — the same share "
        "requests GET /api/admin/share-requests already lists (filterable by "
        "resource_id), joined with the `agent.share_added` / `agent.share_removed` audit rows the "
        "activity log already serves. Nothing here is reachable only through "
        "this route; it exists so the panel can draw one timeline in one call"
    ),
    "/api/sharing/{resource_type}/{resource_id}/declines/seen": (
        "web-only receipt that an agent's owner has seen why an admin declined "
        "sharing it with a group: the share dialog sends it when it shows the "
        "decline. It changes nothing about who can use the agent — it only "
        "clears the declined marker on the owner's own card — so there is no "
        "scripted use for it, and the decision itself stays readable through "
        "GET /api/admin/share-requests"
    ),
    "/api/admin/store/verification-requests": (
        "admin-only read model for the /admin/store moderation hub web "
        "page's 'Verification requests' queue — the grandfathered GET "
        "/api/store/entities' verification facet only distinguishes "
        "verified/unverified (a union of none/requested/changes_requested) "
        "for the public browse grid, so it cannot select 'requested' alone. "
        "Reviewing one request opens the entity's own detail page "
        "(/marketplace/flea/{id}), whose store verbs already have CLI/MCP "
        "coverage; the queue listing itself is a web-only moderation view, "
        "mirroring its grandfathered sibling /api/admin/store/submissions "
        "(predates this ratchet)."
    ),
    "/api/admin/store/submissions/{submission_id}/detail": (
        "admin-only read model for the /admin/store/submissions/{id} web "
        "detail page's React rebuild — one typed call replacing the Jinja "
        "handler's own business logic (entity lifecycle, delete scope, "
        "sibling versions, activity timeline). Every mutating verb on this "
        "submission (override/rescan/retry/delete) already has its own "
        "grandfathered REST surface; this is a page read model, not a new "
        "capability, mirroring its sibling /api/admin/store/verification-"
        "requests above."
    ),
    "/api/me/elevation": (
        "admin elevation consent gate — sets the browser-session cookie the "
        "elevation middleware reads; structurally a web-browser surface (the "
        "CLI has no cookie jar to carry the state across invocations, and "
        "Bearer-authenticated calls are exempt from the instance default by "
        "design), so no CLI/MCP analogue"
    ),
    "/api/v1/agents/{agent_id}": _AGENT_DETAIL_REASON,
    "/api/v1/agents/{agent_id}/scope": _AGENT_SCOPE_REASON,
    "/api/v1/agents/{agent_id}/tokens": _AGENT_TOKENS_REASON,
    "/api/v1/agents/{agent_id}/credentials": _AGENT_CREDENTIALS_REASON,
    "/api/v1/agents/{agent_id}/credentials/{kind}/{ref}": _AGENT_CREDENTIALS_REASON,
    "/api/v1/jobs/{job_id}": _AGENT_JOBS_REASON,
    "/api/v1/jobs/{job_id}/files": _AGENT_JOB_FILES_REASON,
    "/api/v1/jobs/{job_id}/files/download": _AGENT_JOB_FILES_REASON,
    "/api/v1/files/shared/{token}": _AGENT_SHARED_FILE_REASON,
    "/api/v1/agents/{slug}/sessions": _AGENT_SESSION_REASON,
    "/api/v1/agents/{agent_id}/conversation": _AGENT_CONVERSATION_REASON,
    "/api/v1/agents/{agent_id}/conversation/read": _AGENT_CONVERSATION_REASON,
    "/api/v1/agents/{agent_id}/conversation/unread": _AGENT_CONVERSATION_REASON,
    "/api/v1/agents/{agent_id}/threads": _AGENT_TOPIC_REASON,
    "/api/v1/agents/{agent_id}/pause": _AGENT_PAUSE_REASON,
    "/api/v1/agents/{agent_id}/resume": _AGENT_PAUSE_REASON,
    "/api/v1/agents/{agent_id}/tasks": _AGENT_TASK_OWNER_REASON,
    "/api/v1/agent-tasks/{task_id}/cancel": _AGENT_TASK_OWNER_REASON,
    "/api/v1/agent-tasks/{task_id}/retry": _AGENT_TASK_OWNER_REASON,
    "/api/v1/agent-tasks/continue": _AGENT_TASK_SESSION_REASON,
    "/api/v1/agent-tasks/ask": _AGENT_QUESTION_ASK_REASON,
    "/api/data-apps/{slug}/trust": (
        "the app page reads an app's own data check for the month on screen; an agent reads the same through "
        "the app's declared read action with `data_app_action_call`, so no separate tool or command"
    ),
    "/api/data-apps/{slug}/progress/{report}": (
        "Home's report card reads an app's own progress for a month; an agent reads the same through the app's "
        "declared read action with `data_app_action_call`, so no separate tool or command"
    ),
    "/api/v1/agent-flags/{flag_id}/dismiss": (
        "a person's decision on a flag an agent raised, reachable as `agnes agent flag dismiss`; no MCP tool, "
        "so an agent can't set aside its own findings on the person's behalf"
    ),
    "/api/v1/agent-flags/{flag_id}/undo-dismiss": (
        "the person's own undo of their dismissal, reachable as `agnes agent flag undo-dismiss`; no MCP tool, "
        "for the same reason as dismiss"
    ),
    "/api/v1/agent-flags/{flag_id}/resolve": (
        "the running agent's own `flag_resolve` tool: only a run or conversation of the agent that raised the "
        "flag may resolve it, and the agent comes from the session, so it has no CLI verb"
    ),
    "/api/v1/own-sharing-rules": _SHARING_RULES_RUN_REASON,
    "/api/v1/me/agent-exchange-policy": _EXCHANGE_POLICY_REASON,
    "/api/v1/agent-questions/{question_id}/answer": _AGENT_QUESTION_ANSWER_REASON,
    "/api/v1/agents/{agent_id}/contacts": _AGENT_QUESTION_OWNER_REASON,
    "/api/v1/agents/{agent_id}/contacts/{email}": _AGENT_QUESTION_OWNER_REASON,
    "/api/v1/agent-tasks": _AGENT_TASK_SESSION_REASON,
    "/api/v1/chat-connections": _CHAT_CONNECTION_REASON,
    "/api/v1/chat-connections/card": _CHAT_CONNECTION_REASON,
    "/api/workflows/{artifact_id}/run-card": _WORKFLOW_RUN_CARD_REASON,
    "/api/v1/chat-connections/{source_id}/agent": _CHAT_CONNECTION_REASON,
    "/api/v1/connection-access-requests": _CHAT_CONNECTION_REASON,
    "/api/admin/connection-access-requests/{request_id}": (
        "an admin decides a connection access request inline in the Inbox or with `agnes admin connection-access "
        "decide`; an agent never decides access for a person, so there is no MCP tool"
    ),
    "/api/v1/agents/{agent_id}/topics": _AGENT_TOPIC_REASON,
    "/api/v1/agent-threads/{session_id}": _AGENT_TOPIC_REASON,
    "/api/v1/agent-threads/{session_id}/read": _AGENT_TOPIC_REASON,
    "/api/v1/agent-threads/{session_id}/continue": _AGENT_TOPIC_REASON,
    "/api/v1/agent-posts": _AGENT_POST_REASON,
    "/api/v1/agent-messages": _AGENT_MESSAGE_REASON,
    "/api/v1/conversational-agents": (
        "creates an agent for the person in their live chat turn: it needs that turn's session-scoped "
        "credential and a verified human message, which a terminal never holds, so it has no CLI verb; the "
        "same call is the `create_agent_from_conversation` MCP tool, and a person creates an agent from the "
        "CLI with `agnes agent create` (`POST /api/v1/agents`)"
    ),
    "/api/v1/conversational-agents/{agent_id}/undo": (
        "takes back a creation from the owner's browser, on the created-agent card in chat; a terminal has no "
        "card, and a person deletes an agent from the CLI with `agnes agent delete` (`DELETE /api/v1/agents/{agent_id}`)"
    ),
    "/api/v1/conversational-agents/{agent_id}/undo-in-chat": (
        "takes back a creation in the person's live chat turn: it needs that turn's session-scoped credential and "
        "a verified human message, which a terminal never holds, so it has no CLI verb; the same call is the "
        "`agent_creation_undo` MCP tool, and a person deletes an agent from the CLI with `agnes agent delete`"
    ),
    "/api/v1/chat-channels": _CHAT_CHANNEL_REASON,
    "/api/v1/chat-channels/rail": _CHAT_CHANNEL_REASON,
    "/api/v1/chat-channels/agent-options": _CHAT_CHANNEL_REASON,
    "/api/v1/chat-channels/agent-options/{agent_ref}/scope": _CHAT_CHANNEL_REASON,
    "/api/v1/chat-channel-threads/{thread_id}/read": _CHAT_CHANNEL_REASON,
    "/api/v1/chat-channel-threads/{thread_id}/state": _CHAT_CHANNEL_REASON,
    "/api/v1/chat-channels/{channel_id}": _CHAT_CHANNEL_REASON,
    "/api/v1/channel-seat/collab/artifact": _CHANNEL_SEAT_REASON,
    "/api/v1/channel-seat/collab/changes": _CHANNEL_SEAT_REASON,
    "/api/v1/channel-seat/collab/events": _CHANNEL_SEAT_REASON,
    "/api/v1/channel-seat/collab/message-session": _CHANNEL_SEAT_REASON,
    "/api/v1/channel-seat/collab/post-to-main": _CHANNEL_SEAT_REASON,
    "/api/v1/channel-seat/collab/requests": _CHANNEL_SEAT_REASON,
    "/api/v1/channel-seat/collab/requests/{request_id}/done": _CHANNEL_SEAT_REASON,
    "/api/v1/channel-seat/context": _CHANNEL_SEAT_REASON,
    "/api/v1/channel-seat/context/{contribution_id}": _CHANNEL_SEAT_REASON,
    "/api/v1/channel-seat/context/{contribution_id}/call": _CHANNEL_SEAT_REASON,
    "/api/v1/chat-channels/{channel_id}/context": _CHANNEL_CONTEXT_REASON,
    "/api/v1/chat-channels/{channel_id}/context-blocks": _CHANNEL_CONTEXT_REASON,
    "/api/v1/chat-channels/{channel_id}/context-blocks/{kind}/{ref_id}": _CHANNEL_CONTEXT_REASON,
    "/api/v1/chat-channels/{channel_id}/context-policy": _CHANNEL_CONTEXT_REASON,
    "/api/v1/chat-channels/{channel_id}/contribution-options": _CHANNEL_CONTEXT_REASON,
    "/api/v1/chat-channels/{channel_id}/contributions": _CHANNEL_CONTEXT_REASON,
    "/api/v1/chat-channels/{channel_id}/contributions/batch": _CHANNEL_CONTEXT_REASON,
    "/api/v1/chat-channels/{channel_id}/contributions/copy": _CHANNEL_CONTEXT_REASON,
    "/api/v1/chat-channels/{channel_id}/contributions/{contribution_id}": _CHANNEL_CONTEXT_REASON,
    "/api/v1/chat-channels/{channel_id}/contributions/{contribution_id}/approve": _CHANNEL_CONTEXT_REASON,
    "/api/v1/chat-channels/{channel_id}/contributions/{contribution_id}/guard-rails": _CHANNEL_CONTEXT_REASON,
    "/api/v1/chat-channels/{channel_id}/contributions/{contribution_id}/reject": _CHANNEL_CONTEXT_REASON,
    "/api/v1/me/guard-rails": _CHANNEL_CONTEXT_REASON,
    "/api/v1/me/guard-rails/suggest": _CHANNEL_CONTEXT_REASON,
    "/api/v1/me/guard-rails/{rail_id}": _CHANNEL_CONTEXT_REASON,
    "/api/v1/collaborative-sessions/{session_id}/guard-rail-questions/{question_id}/answer": _COLLAB_SESSIONS_REASON,
    "/api/v1/collaborative-sessions/{session_id}/invitations": _COLLAB_SESSIONS_REASON,
    "/api/v1/collaborative-sessions/{session_id}/invitations/{invitation_id}": _COLLAB_SESSIONS_REASON,
    "/api/v1/collaborative-sessions/{session_id}/invitations/{invitation_id}/accept": _COLLAB_SESSIONS_REASON,
    "/api/v1/collaborative-sessions/{session_id}/invitations/{invitation_id}/decline": _COLLAB_SESSIONS_REASON,
    "/api/v1/collaborative-sessions/{session_id}/harness-uses": _HARNESS_LENDER_REASON,
    "/api/v1/me/harness-options": _HARNESS_LENDER_REASON,
    "/api/v1/chat-channels/{channel_id}/members": _CHAT_CHANNEL_REASON,
    "/api/v1/chat-channels/{channel_id}/members/{member_user_id}": _CHAT_CHANNEL_REASON,
    "/api/v1/chat-channels/{channel_id}/scope": _CHAT_CHANNEL_REASON,
    "/api/v1/chat-channels/{channel_id}/threads": _CHAT_CHANNEL_REASON,
    "/api/v1/chat-channel-threads/{thread_id}": _CHAT_CHANNEL_REASON,
    "/api/v1/chat-channel-threads/{thread_id}/messages": _CHAT_CHANNEL_REASON,
    "/api/v1/chat-channel-turns/{turn_id}": _CHAT_CHANNEL_REASON,
    "/api/v1/chat-channel-turns/{turn_id}/stop": _CHAT_CHANNEL_REASON,
    "/api/v1/agents/{agent_slug}/allow-in-channels": _CHAT_CHANNEL_REASON,
    "/api/admin/chat-channels": _CHAT_CHANNEL_REASON,
    "/api/admin/chat-channels/{channel_id}": _CHAT_CHANNEL_REASON,
    "/api/admin/chat-channels/{channel_id}/archive": _CHAT_CHANNEL_REASON,
    "/api/v1/agents/{agent_id}/instruction-revisions": _INSTRUCTION_REVISION_REASON,
    "/api/v1/agents/{agent_id}/instruction-revisions/{revision_id}": _INSTRUCTION_REVISION_REASON,
    "/api/v1/agents/{agent_id}/instruction-revisions/{revision_id}/restore": _INSTRUCTION_REVISION_REASON,
    "/api/v1/agents/{agent_id}/standing-instructions": _STANDING_INSTRUCTION_REASON,
    "/api/v1/agents/{agent_id}/standing-instructions/{instruction_id}": _STANDING_INSTRUCTION_REASON,
    "/api/v1/agents/{agent_id}/standing-instructions/{instruction_id}/sharing": _STANDING_INSTRUCTION_REASON,
    "/api/v1/agents/{agent_id}/standing-instruction-revisions/{revision_id}/undo": _STANDING_INSTRUCTION_REASON,
    "/api/v1/standing-instruction-captures": _STANDING_INSTRUCTION_CAPTURE_REASON,
    "/api/v1/agent-conversations": _AGENT_CONVERSATION_REASON,
    "/api/v1/agents/{slug}/webhooks": _AGENT_WEBHOOKS_REASON,
    "/api/v1/agents/{slug}/webhooks/{webhook_id}": _AGENT_WEBHOOKS_REASON,
    "/api/v1/agents/{slug}/schedules": _AGENT_SCHEDULES_REASON,
    "/api/v1/agents/{slug}/schedules/{schedule_id}": _AGENT_SCHEDULES_REASON,
    # Run now — CLI `agnes agent schedule run`; no MCP tool, for the schedules
    # CRUD's own reason (starting unattended work is not an agent's to do).
    "/api/v1/agents/{slug}/schedules/{schedule_id}/runs": _AGENT_SCHEDULES_REASON,
    "/api/v1/agents/run-due": _AGENT_SCHEDULES_RUN_DUE_REASON,
    "/api/v1/agent-schedule-proposals": _AGENT_SCHEDULE_PROPOSALS_REASON,
    "/api/v1/agent-schedule-proposals/schedules": _AGENT_SCHEDULE_PROPOSALS_REASON,
    "/api/v1/schedule-proposals/{proposal_id}": _AGENT_SCHEDULE_PROPOSALS_REASON,
    "/api/v1/agent-settings-changes": _AGENT_SETTINGS_CHANGES_REASON,
    "/api/v1/agent-settings-changes/{change_id}": _AGENT_SETTINGS_CHANGES_REASON,
    "/api/v1/agent-settings-changes/current": _AGENT_SETTINGS_CHANGES_REASON,
    "/api/v1/agent-settings-changes/secret-card": _AGENT_SETTINGS_CHANGES_REASON,
    "/api/v1/agent-settings-changes/{change_id}/undo": _AGENT_SETTINGS_CHANGES_REASON,
    "/api/v1/agent-settings-changes/{change_id}/undo-in-chat": _AGENT_SETTINGS_CHANGES_REASON,
    "/api/v1/agent-settings-changes/{change_id}/confirm": _AGENT_SETTINGS_CHANGES_REASON,
    "/api/v1/agent-settings-changes/{change_id}/decline": _AGENT_SETTINGS_CHANGES_REASON,
    "/api/v1/agent-settings-changes/{change_id}/withdraw": _AGENT_SETTINGS_CHANGES_REASON,
    "/api/v1/schedule-proposals/{proposal_id}/confirm": _AGENT_SCHEDULE_PROPOSALS_REASON,
    "/api/v1/schedule-proposals/{proposal_id}/decline": _AGENT_SCHEDULE_PROPOSALS_REASON,
    "/api/v1/schedule-proposals/{proposal_id}/undo": _AGENT_SCHEDULE_PROPOSALS_REASON,
    "/api/v1/agents/{slug}/triggers": _AGENT_TRIGGERS_REASON,
    "/api/v1/agents/{slug}/triggers/{trigger_id}": _AGENT_TRIGGERS_REASON,
    "/api/v1/agents/{slug}/triggers/{trigger_id}/rotate-secret": _AGENT_TRIGGERS_REASON,
    "/api/v1/agents/{slug}/triggers/{trigger_id}/deliveries": _AGENT_TRIGGERS_REASON,
    "/api/v1/triggers/{trigger_id}/fire": (
        "public inbound agent-trigger receiver — system-to-system, admitted by the "
        "delivery's HMAC signature under the trigger's own secret, never a "
        "session/PAT; same webhook carve-out class as "
        "/api/webhooks/sharepoint/{connection_id} and /api/slack/events "
        "(CONTRIBUTING.md's standing 'health checks, webhooks, OAuth callbacks, "
        "and internal/SSE routes' exemption). No analyst CLI/MCP analogue — the "
        "external sender is the only caller."
    ),
    "/api/v1/agents/{slug}/runs/{run_id}/acknowledge": _AGENT_RUN_ACK_REASON,
    # "Dismiss all" is the same reader's gesture as the per-run acknowledge,
    # over many runs at once — exempt for the same reason, and more so: one
    # call would silence every notice the owner has.
    "/api/v1/agent-runs/attention/acknowledge": _AGENT_RUN_ACK_REASON,
    "/api/v1/agent-runs/recent": (
        "Home's Done for you, a web summary of runs the person can already read run by run with "
        "`agnes agent runs` and the `agent_runs`/`agent_attention` MCP tools; a second CLI and MCP door onto "
        "the same rows would add no capability"
    ),
    "/api/v1/sessions/{session_id}": _AGENT_SESSION_REASON,
    "/api/v1/sessions/{session_id}/messages": _AGENT_SESSION_REASON,
    "/api/v1/sessions/{session_id}/cancel": _AGENT_SESSION_REASON,
    "/api/v1/sessions/{session_id}/approvals/{request_id}": _AGENT_APPROVAL_REASON,
    "/api/v1/sessions/{session_id}/questions/{request_id}": _AGENT_QUESTION_REASON,
    "/api/v1/sessions/{session_id}/artifacts": _AGENT_ARTIFACTS_REASON,
    "/api/v1/sessions/{session_id}/artifacts/{artifact_id}": _AGENT_ARTIFACTS_REASON,
    "/api/v1/sessions/{session_id}/memories": _AGENT_MEMORY_WRITE_REASON,
    "/api/v1/agents/{agent_id}/memories": _AGENT_MEMORY_ADMIN_REASON,
    "/api/v1/agents/{agent_id}/memories/{memory_id}": _AGENT_MEMORY_ADMIN_REASON,
    "/api/v1/agents/{agent_id}/memories/{memory_id}/promotion-draft": _AGENT_MEMORY_ADMIN_REASON,
    # Unattended tool approvals (§B, 2026-09-23 autonomous-coding-agents
    # design). CLI-reachable (`agnes agent approvals list|set|add|remove`),
    # no MCP analogue, permanently: an approval lets the agent run a write
    # tool with nobody watching, so it is a human-witnessed owner action —
    # an agent's own tool call must never be able to grant itself one.
    "/api/v1/agents/{agent_id}/action-tools": (
        "owner-facing list of the MCP tools (with input schemas) an agent can "
        "reach, for building its action policy. Reachable via `agnes agent "
        "action-policy --list-tools`; deliberately no MCP analogue: the action "
        "policy is a human-witnessed owner setting (same posture as "
        "`/api/v1/agents/{agent_id}/tool-approvals`)"
    ),
    "/api/v1/agents/{agent_id}/tool-approvals": (
        "owner-facing unattended tool approvals — which tools an agent may run "
        "without asking in runs nobody is watching. Reachable via `agnes agent "
        "approvals list/set/add/remove`; deliberately no MCP analogue: granting "
        "an agent unattended write power must stay a human-witnessed action, "
        "never something an agent's own tool call can reach (same posture as "
        "_AGENT_SCOPE_REASON and _AGENT_MEMORY_ADMIN_REASON)"
    ),
    # Agent execution profile (2026-09-23 autonomous-coding-agents design
    # section E). REST + CLI (`agnes agent profile show|set`); no MCP tool by
    # design: the profile raises or lowers an agent's own turn, tool-timeout
    # and per-run USD ceilings and its sandbox egress, which is the same
    # self-service-authority-widening class _AGENT_SCOPE_REASON and
    # _AGENT_TOKENS_REASON already keep human-witnessed (PUT requires an
    # interactive session token; every PAT is refused).
    "/api/v1/agents/{agent_id}/execution-profile": (
        "agent execution profile (sandbox template, egress hosts, max turns, "
        "tool timeout, per-run USD budget): REST + `agnes agent profile show|set`. "
        "No MCP analogue by design -- an agent tool call that could raise its "
        "own ceilings or widen its own egress is the self-service-authority-"
        "widening class the scope and token routes already exempt; the write "
        "requires an interactive session token"
    ),
    # Outbound MCP OAuth sources (2026-07-30 spec §2, PR 1): CLI-reachable
    # (`agnes admin mcp source oauth-register` / `oauth-client`) but no MCP
    # analogue — one-time admin provisioning of Agnes's own OAuth client at
    # an upstream source's authorization server, not an agent-facing
    # data/tool operation. Mirrors the grandfathered …/secret vault-write
    # endpoint on this same router (also CLI-only by the same reasoning).
    "/api/admin/mcp-sources/{source_id}/oauth/register": (
        "CLI-reachable (`agnes admin mcp source oauth-register`); never MCP-exposed "
        "per CONTRIBUTING.md → 'API coverage (REST × CLI × MCP)' → 'Standing "
        "exemption — admin credential-provisioning writes'"
    ),
    "/api/admin/mcp-sources/{source_id}/oauth/client": (
        "CLI-reachable (`agnes admin mcp source oauth-client`); never MCP-exposed "
        "per CONTRIBUTING.md → 'API coverage (REST × CLI × MCP)' → 'Standing "
        "exemption — admin credential-provisioning writes'"
    ),
    # Outbound MCP OAuth sources connect flow (2026-07-30 spec §3, PR 2).
    "/api/mcp/sources/{source_id}/oauth/authorize": _OAUTH_CONNECT_BROWSER_REASON,
    "/api/mcp/oauth-client/callback": _OAUTH_CONNECT_BROWSER_REASON,
    "/api/mcp/sources/{source_id}/oauth/connection": _OAUTH_DISCONNECT_REASON,
    "/api/source-credentials/{connection}/connect": _OAUTH_CONNECT_BROWSER_REASON,
    "/api/source-credentials/callback": _OAUTH_CONNECT_BROWSER_REASON,
    "/api/source-credentials/{connection}": _SOURCE_CREDENTIAL_DISCONNECT_REASON,
    "/api/admin/semantic-sources/{source_id}/secret": (
        "semantic-source git token (vault write) - reachable via `agnes admin semantic source "
        "set-secret|clear-secret`. No MCP analogue by design: credential provisioning stays "
        "human-witnessed, and an agent must never be able to store or remove a credential "
        "through a tool call."
    ),
    "/api/admin/registry/rebuild": (
        "admin-only registry rebuild trigger — server/consumer maintenance op "
        "(companion to register-table's defer_rebuild for bulk onboarding); no "
        "analyst CLI/MCP analogue, mirrors the cache-warmup/run + sync triggers"
    ),
    # Table access policies (design doc §13.1/§13.2, plan Task 14/16):
    # single-persona preview/dry-run an admin uses to check a stored or
    # candidate policy before trusting it. CLI-reachable via `agnes admin
    # table-policy preview` (plan Task 16) — mirrors the grandfathered
    # /api/admin/prompts/{kind}/preview exemption (_PROMPTS_REASON), which is
    # ALSO an admin-only preview endpoint with no MCP analogue. No MCP tool
    # planned, by design, not merely "not yet": this endpoint runs a policy
    # AS A CHOSEN PERSONA and returns that persona's row/column slice to the
    # calling admin — precisely the "who looked at whose data" action §13.1
    # says must be audited, and the same category of "must stay interactive,
    # human-witnessed" the codebase already draws around
    # _AGENT_MEMORY_ADMIN_REASON / _AGENT_SCOPE_REASON / _AGENT_TOKENS_REASON
    # rather than something reachable through an agent tool call.
    "/api/admin/registry/{table_id}/policy/preview": (
        "admin-only access-policy preview/dry-run (table access policies design "
        "§13.1) — reachable via `agnes admin table-policy preview` (plan Task "
        "16). No MCP analogue by design: mirrors the grandfathered "
        "/api/admin/prompts/{kind}/preview exemption, and separately, this "
        "endpoint runs a policy AS A CHOSEN PERSONA and hands that persona's "
        "row-filtered slice to the calling admin — an audited, human-witnessed "
        "diagnostic action (§13.1), not an agent-facing data operation, the "
        "same posture as _AGENT_MEMORY_ADMIN_REASON/_AGENT_SCOPE_REASON above."
    ),
    # review plan P1.4: sweeps the same single-persona preview above across
    # every REAL user_groups row in one call, to catch a CASE-on-$user_groups
    # policy with a missing/wrong ELSE branch. Same posture as the
    # policy/preview exemption right above -- it too runs the policy AS EACH
    # GROUP and hands back rows_visible/rows_total, an audited
    # (access_policy.preview_groups), human-witnessed diagnostic action, not
    # an agent-facing data operation. No CLI/MCP surface planned yet; the web
    # UI's "Preview all groups" button is the only caller.
    "/api/admin/registry/{table_id}/policy/preview-groups": (
        "admin-only access-policy preview across every real group (review "
        "plan P1.4) -- same reasoning as the policy/preview exemption above: "
        "runs the policy AS EACH GROUP and returns rows_visible/rows_total, "
        "an audited, human-witnessed diagnostic action, not an agent-facing "
        "data operation. No CLI/MCP surface planned yet."
    ),
    # issue #2147, design doc §13.1 "The preview is a matrix, not a run":
    # the persona MATRIX built from the SAME single-persona primitive
    # `.../policy/preview` uses, run once per enumerated persona (the
    # distinct group-sets of users who can reach the table, plus every
    # group literal the policy body names). CLI-reachable (`agnes admin
    # table-policy preview <id> --matrix`, mirroring plan Task 16's
    # `--as`/`--as-groups` flags for the single-persona preview) -- same
    # posture as the policy/preview exemption above: mirrors the
    # grandfathered /api/admin/prompts/{kind}/preview exemption, and this
    # endpoint too hands each enumerated persona's row/column slice to the
    # calling admin -- an audited (access_policy.preview_matrix),
    # human-witnessed diagnostic action, not an agent-facing data operation.
    # No MCP analogue by design, same reasoning as policy/preview and
    # policy/preview-groups above.
    "/api/admin/registry/{table_id}/policy/preview-matrix": (
        "admin-only access-policy persona-matrix preview (design doc §13.1, "
        "issue #2147) -- reachable via `agnes admin table-policy preview "
        "<id> --matrix` (mirroring plan Task 16's single-persona preview "
        "CLI). No MCP analogue by design: mirrors the grandfathered "
        "/api/admin/prompts/{kind}/preview exemption, and separately, this "
        "endpoint runs the policy AS EACH ENUMERATED PERSONA and hands that "
        "persona's row-filtered slice to the calling admin -- an audited, "
        "human-witnessed diagnostic action (§13.1), not an agent-facing "
        "data operation, same posture as policy/preview and "
        "policy/preview-groups right above."
    ),
    # access-policy-builder-ux plan, Tasks 2/3: the no-SQL builder's
    # columns+samples list and structured-spec-to-SQL compile. Same posture
    # as the policy/preview exemption right above (admin-only authoring
    # surface for the builder UI folded into the existing policy editor
    # modal) — no MCP analogue by design: an agent should never author a
    # masking/filtering policy on another caller's behalf, and no CLI
    # counterpart is planned for this slice (the builder is web-UI-only;
    # `agnes admin table-policy preview` above is the one CLI surface this
    # feature area has). `/policy/compile` additionally never persists
    # anything — it only returns SQL for the admin to review/save through
    # the existing PUT, so there is no state-changing action a CLI/MCP
    # wrapper would even give an agent access to.
    "/api/admin/registry/{table_id}/policy/columns": (
        "admin-only access-policy builder: real schema + sample values for "
        "the no-SQL builder (plan Task 2). No MCP analogue by design, same "
        "reasoning as the policy/preview exemption above; no CLI planned for "
        "this web-UI-only builder slice."
    ),
    "/api/admin/registry/{table_id}/policy/revisions": (
        "admin-only access-policy revision history (#1979): the saved states "
        "the editor modal's history panel lists and its Restore button "
        "prefills from. No MCP analogue by design, same reasoning as the "
        "policy/preview exemption above — the response carries policy SQL "
        "bodies, i.e. a map of what each policy is filtering and masking, "
        "which is not something an agent tool call should be able to read on "
        "an admin's behalf. No CLI planned for this web-UI-only slice: the "
        "history exists to feed the editor, and restoring is just the "
        "already-CLI-reachable PUT /api/admin/registry/{id} with an older "
        "body."
    ),
    "/api/admin/registry/{table_id}/policy/compile": (
        "admin-only access-policy builder: structured spec -> validated SQL "
        "(plan Task 3), never persists anything itself. No MCP analogue by "
        "design, same reasoning as the policy/preview exemption above; no "
        "CLI planned for this web-UI-only builder slice."
    ),
    "/api/collections/{collection_id}/files": _COLLECTIONS_FILES_REASON,
    "/api/collections/{collection_id}/files/{file_id}": _COLLECTIONS_FILES_REASON,
    "/api/collections/{collection_id}/files/{file_id}/raw": _LIBRARY_RAW_REASON,
    "/api/memory/overview": (
        "composite read behind the /corporate-memory SPA page (issue #3132): "
        "the same Browse/Yours domain lists and admin pending-review count "
        "the Jinja page already computes with no CLI/MCP surface, reshaped "
        "as JSON for one page's own fetch. No scriptable analyst task beyond "
        "what the grandfathered GET /api/stack and GET /api/stack/browse "
        "already offer; mirrors the exempt GET /api/memory/domains/{slug} "
        "and GET /api/data-packages/{slug} drill-downs it sits beside."
    ),
    "/api/studio/suggestions": _AUTHORING_SUGGESTIONS_REASON,
    "/api/studio/suggestions/mine": _AUTHORING_SUGGESTIONS_REASON,
    "/api/admin/authoring-suggestions": _AUTHORING_SUGGESTIONS_REASON,
    "/api/studio/domains": (
        "backs the /admin/studio landing page's card grid (web UI only); the "
        "domain list is a fixed, small, in-code config (app/web/studio.py), "
        "not a resource an analyst or agent would list or act on through the "
        "CLI/MCP — each domain's own create endpoint carries the contract."
    ),
    "/api/studio/domains/{slug}": (
        "backs the /admin/studio/{domain} builder page (web UI only): one "
        "domain's fields, chat profile and create endpoint from the fixed "
        "in-code config (app/web/studio.py); agents and the CLI call each "
        "domain's own create endpoint directly."
    ),
    "/api/admin/authoring-suggestions/{sid}/approve": _AUTHORING_SUGGESTIONS_REASON,
    "/api/admin/authoring-suggestions/{sid}/reject": _AUTHORING_SUGGESTIONS_REASON,
    "/api/admin/initial-workspace/sync-if-configured": _IW_SYNC_IF_CONFIGURED_REASON,
    "/api/store/entities/dryrun": _STORE_DRYRUN_REASON,
    "/api/store/entities/{entity_id}/publisher": _TRUST_LINE_REASON,
    "/api/store/entities/{entity_id}/verification": _TRUST_LINE_REASON,
    "/api/store/entities/{entity_id}/verification/request": _TRUST_LINE_REASON,
    "/api/admin/telemetry/chat-cost": (
        "admin-only cost telemetry read, and it DOES have a CLI surface "
        "(`agnes admin telemetry chat-cost`) alongside the rest of `agnes admin "
        "telemetry`. No MCP tool, matching its siblings `/api/admin/telemetry/"
        "summary` and `/export`: the MCP foundation tools are the ANALYST "
        "surface over their own data, and an agent has no business reading "
        "every user's spend."
    ),
    "/api/admin/telemetry/next-actions": (
        "admin-only telemetry read with a CLI surface (`agnes admin telemetry "
        "next-actions`), same reasoning as chat-cost above: no MCP tool, an "
        "agent has no business reading every user's chips."
    ),
    "/api/admin/telemetry/llm-cost": (
        "admin-only cross-workload cost telemetry read (LLM observability "
        "design 2026-09-08), same shape as its sibling `/api/admin/"
        "telemetry/chat-cost` right above. CLI surface `agnes admin telemetry "
        "llm-cost`. No MCP tool: an agent has no business reading every "
        "user's spend."
    ),
    "/api/admin/telemetry/llm-routes": (
        "admin telemetry, as llm-cost above. CLI surface `agnes admin telemetry llm-routes`. No MCP tool."
    ),
    "/api/admin/telemetry/llm-routes/preview": (
        "admin-only cost estimate over every user's recorded LLM calls for one workload (per-task model "
        "routing). CLI surface `agnes admin telemetry llm-route-preview`. No MCP tool: an agent has no "
        "business reading every user's spend."
    ),
    "/api/admin/telemetry/llm-calls": (
        "admin-only LLM call ledger detail read, same reasoning as "
        "llm-cost above. CLI surface `agnes admin telemetry llm-calls`. No MCP "
        "tool."
    ),
    "/api/admin/telemetry/feedback": (
        "admin-only chat feedback queue read, same reasoning as llm-cost "
        "above. CLI surface `agnes admin telemetry feedback`. No MCP tool: an "
        "agent has no business reading every user's feedback."
    ),
    "/api/admin/telemetry/shadow-runs": (
        "admin-only read of how shadow runs on other models compared with the real agent runs, same reasoning as "
        "llm-cost above. CLI surface `agnes admin telemetry shadow-runs`. No MCP tool: an agent has no business "
        "reading every agent's run comparisons and spend."
    ),
    "/api/admin/telemetry/route-compare": (
        "super-admin-only, money-spending comparison of one LLM purpose's stored answers with another model's "
        "(per-task model routing). CLI surface `agnes admin telemetry route-compare`. No MCP tool: an agent has "
        "no business starting a paid model run."
    ),
    "/api/admin/telemetry/route-compare/{job_id}": (
        "super-admin-only read of one route comparison run's result, the other half of the route-compare "
        "command above. CLI surface `agnes admin telemetry route-compare --job`. No MCP tool, as above."
    ),
    "/api/admin/telemetry/web-journeys": (
        "admin-only web-chat journey timing telemetry read (#2951 phase 1), "
        "same reasoning as llm-cost/feedback above. CLI surface `agnes admin "
        "telemetry web-journeys`. No MCP tool: an agent has no business "
        "reading every caller's page-load/first-token timings."
    ),
    "/api/admin/telemetry/web-events": (
        "admin-only read of browser activity telemetry (pages, errors, actions, "
        "load times, one person's timeline), same reasoning as web-journeys above. "
        "CLI surface `agnes admin telemetry web-events`. No MCP tool: an agent has "
        "no business reading what a person did in the browser."
    ),
    "/api/admin/processes/restart": (
        "admin-only request to restart Agnes's own processes (spec 2026-09-29). "
        "CLI surface `agnes admin process restart`. No MCP tool: an operator "
        "recovery action that can take the instance offline briefly — never an "
        "agent's to take."
    ),
    "/api/admin/processes/restarts": (
        "admin-only restart history read behind the same card, CLI surface "
        "`agnes admin process restarts`. No MCP tool, same reasoning as the "
        "restart request above."
    ),
    "/api/admin/processes/restart-signal": (
        "the scheduler's once-per-tick poll for a restart request (it has no "
        "database of its own) — process plumbing, not a user- or agent-invoked "
        "action; no CLI or MCP surface to script."
    ),
    "/api/admin/processes/restarts/{request_id}/ack": (
        "the scheduler's answer to a restart request — process plumbing, same "
        "as restart-signal above; no CLI or MCP surface."
    ),
    "/api/telemetry/web-journeys": (
        "the client-side journey-timing beacon itself (#2951 phase 1) — an "
        "automatic instrumentation POST the browser fires on page load/new "
        "chat/session open/first token, never a user- or agent-invoked "
        "action. No CLI surface (nothing to script: a terminal has no DOM to "
        "measure long tasks or layout shift on) and no MCP tool for the same "
        "reason an agent has no browser to instrument. The admin-facing "
        "aggregate read is the triple-surface-classified sibling right above."
    ),
    "/api/telemetry/web-events": (
        "the browser's automatic report of pageviews, actions, errors and timings "
        "— browser instrumentation fired by client_diag.js, never a user- or "
        "agent-invoked action. No CLI surface (a terminal has no page) and no MCP "
        "tool (an agent has no browser). The admin read is the classified sibling "
        "`/api/admin/telemetry/web-events`."
    ),
    "/api/admin/prompts/{kind}": _PROMPTS_REASON,
    "/api/admin/prompts/{kind}/source": _PROMPTS_REASON,
    "/api/admin/prompts/{kind}/bind-git": _PROMPTS_REASON,
    "/api/admin/prompts/{kind}/preview": _PROMPTS_REASON,
    "/api/admin/prompts/iwt-files": _PROMPTS_REASON,
    # Binding an agent's prompt to a template-repo file. Deliberately NOT
    # _PROMPTS_REASON: that reason names an existing /admin/prompts editor,
    # and no admin page drives these routes yet, so borrowing it would claim
    # a UI that does not exist. This is a REST-only operator action for now
    # — an admin binds once per agent with an authenticated request, and the
    # /admin/prompts card for it is tracked as follow-up work on #2682. The
    # owner-facing half IS wired: the /agents builder reads `prompt_binding`
    # and renders the prompt read-only.
    "/api/admin/agents/{agent_id}/prompt-binding": _AGENT_PROMPT_BINDING_REASON,
    "/api/admin/agents/prompt-bindings": _AGENT_PROMPT_BINDING_REASON,
    "/api/admin/adoption/home": _ADOPTION_REASON,
    "/api/admin/adoption/kpis": _ADOPTION_REASON,
    "/api/admin/adoption/series": _ADOPTION_REASON,
    "/api/admin/adoption/top-skills": _ADOPTION_REASON,
    "/api/admin/adoption/top-users": _ADOPTION_REASON,
    "/api/admin/adoption/users/{user_id}/kpis": _ADOPTION_REASON,
    "/api/admin/adoption/users/{user_id}/series": _ADOPTION_REASON,
    "/api/admin/adoption/users/{user_id}/top-skills": _ADOPTION_REASON,
    "/api/admin/adoption/users/{user_id}/top-tools": _ADOPTION_REASON,
    "/api/admin/adoption/usage": (
        "admin-only usage report over every person, CLI surface `agnes admin telemetry adoption-usage`. "
        "No MCP tool: an agent has no business reading every user's spend."
    ),
    "/api/marketplaces/{marketplace_id}/plugins/{plugin_name}/disable": _BUILTIN_DISABLE_REASON,
    "/api/marketplaces/{marketplace_id}/plugins/{plugin_name}/enable": _BUILTIN_DISABLE_REASON,
    "/api/admin/datasource-secrets": (
        "Admin-only vault-backed credential store for datasource secrets "
        "(Keboola token, BigQuery SA JSON). Write-only, no analyst CLI/MCP analogue — "
        "instance admins set these once via the /admin/datasource-credentials UI."
    ),
    "/api/admin/datasource-secrets/{name}": (
        "Admin-only vault-backed credential store for datasource secrets "
        "(Keboola token, BigQuery SA JSON). Write-only, no analyst CLI/MCP analogue — "
        "instance admins set these once via the /admin/datasource-credentials UI."
    ),
    "/api/knowledge-imports": _KNOWLEDGE_IMPORT_REASON,
    "/api/knowledge-imports/token": _KNOWLEDGE_IMPORT_REASON,
    "/api/knowledge-imports/confluence/callback": _KNOWLEDGE_IMPORT_REASON,
    "/api/knowledge-imports/confluence/client-secret": _KNOWLEDGE_IMPORT_REASON,
    "/api/knowledge-imports/{import_id}": _KNOWLEDGE_IMPORT_REASON,
    "/api/knowledge-imports/{import_id}/close": _KNOWLEDGE_IMPORT_REASON,
    "/api/knowledge-imports/{import_id}/inventory": _KNOWLEDGE_IMPORT_REASON,
    "/api/knowledge-imports/{import_id}/cancel": _KNOWLEDGE_IMPORT_REASON,
    "/api/knowledge-imports/{import_id}/report": _KNOWLEDGE_IMPORT_REASON,
    "/api/knowledge-imports/{import_id}/plans": _KNOWLEDGE_IMPORT_REASON,
    "/api/knowledge-imports/{import_id}/plans/{plan_id}": _KNOWLEDGE_IMPORT_REASON,
    "/api/knowledge-imports/{import_id}/runs": _KNOWLEDGE_IMPORT_REASON,
    "/api/knowledge-imports/{import_id}/runs/{run_id}": _KNOWLEDGE_IMPORT_REASON,
    "/api/knowledge-imports/{import_id}/runs/{run_id}/cancel": _KNOWLEDGE_IMPORT_REASON,
    "/api/knowledge-imports/{import_id}/runs/{run_id}/evidence": _KNOWLEDGE_IMPORT_REASON,
    "/api/knowledge-imports/{import_id}/verifications": _KNOWLEDGE_IMPORT_REASON,
    "/api/admin/validate-gws-credentials": (
        "Admin-only format check for the GWS OAuth client_id used by the "
        "/admin/datasource-credentials UI 'Test' button. No network call, no "
        "persistence, no analyst CLI/MCP analogue."
    ),
    "/api/admin/reports/marketplace-digest": _REPORTS_REASON,
    "/api/admin/dashboard/overview": (
        "Render-path data for the /admin dashboard's setup chain and 'Needs you' "
        "approval queues: every row is a count over a page an admin can already "
        "open, and exists to link there. `agnes admin` already reaches each queue."
    ),
    "/api/admin/dashboard/resources": (
        "Server resources (data disk, extracts size, memory, CPU) for the /admin dashboard card, "
        "CLI-reachable via `agnes admin resources`, but deliberately never MCP-exposed per the "
        "'operator security-posture diagnostics' standing exemption in CONTRIBUTING.md: host and "
        "container sizing is infrastructure reconnaissance in a prompt-injected agent session, not "
        "an agent affordance"
    ),
    "/api/admin/dashboard/signals": (
        "Render-path split for the /admin dashboard's 'Needs fixing' zone, not a "
        "capability: every signal it returns is a count over a page an admin can "
        "already open, and each row exists to link there. It is fetched after "
        "first paint purely so the unbounded audit/history reads stay off the "
        "page render. A CLI/MCP surface would expose nothing `agnes admin` "
        "cannot already reach per-queue."
    ),
    "/api/mcp-connect": _MCP_CONNECT_REASON,
    "/api/mcp-connect/token": _MCP_CONNECT_REASON,
    "/api/admin/source-connections/{connection_id}": _SOURCE_CONNECTIONS_CRUD_REASON,
    "/api/admin/source-connections/{connection_id}/secret": _SOURCE_CONNECTIONS_CRUD_REASON,
    "/api/admin/source-connections/{connection_id}/test": _SOURCE_CONNECTIONS_CRUD_REASON,
    "/api/admin/source-connections/{connection_id}/document-readers": (
        "Admin-only roster for assigning and reviewing delegated source credentials in Data Sources."
    ),
    "/api/admin/source-connections/{connection_id}/document-readers/{user_id}": (
        "Admin-only credential provisioning, status and revocation for a person in Data Sources."
    ),
    "/api/admin/source-connections/{connection_id}/document-readers/{user_id}/verification-jobs": (
        "Admin-only verification of a configured delegated credential with status shown in Data Sources."
    ),
    "/api/admin/mcp-sources/{source_id}/grants": _MCP_SOURCE_GRANT_REASON,
    "/api/admin/mcp-sources/{source_id}/grants/{group_id}": _MCP_SOURCE_GRANT_REASON,
    "/api/admin/mcp-sources/{source_id}/instructions": (
        "shows the instructions an MCP source's server sent and approves or revokes "
        "their delivery to the model. Reachable via `agnes admin mcp source "
        "instructions show|approve|revoke`; never MCP-exposed, because approving "
        "text that is then sent to models is a decision for a person, not for a "
        "model holding an admin token"
    ),
    "/api/mcp/passthrough/instructions": (
        "read by the stdio MCP server (`agnes mcp`, cli/mcp/_dynamic_passthrough.py) "
        "at startup and added to its own server instructions; the Agnes MCP "
        "server delivers the same block in its initialize reply, so there is no "
        "tool or CLI command for a person to call"
    ),
    "/api/admin/mcp-sources/{source_id}/member-access": (
        "enables an MCP source for groups and grants them every tool it offers, "
        "now and as members connect — an RBAC widening write. Reachable via "
        "`agnes admin mcp source member-access show|set|clear`; never "
        "MCP-exposed on the same reasoning as the source-wide grant above"
    ),
    "/api/admin/source-connections/{connection_id}/chat-tools": (
        "derives a Keboola MCP source from a connection and copies that "
        "connection's storage token into the MCP vault — a credential-"
        "provisioning write under the standing exemption in CONTRIBUTING.md "
        "(an agent-invokable tool that can re-point which upstream a "
        "credential authenticates against is a privilege-escalation seam). "
        "Reachable via `agnes admin connection chat-tools`; never MCP-exposed"
    ),
    "/api/admin/data-sources/{source_type}/tables": (
        "admin-only schema/table discovery for the 'Add data source' wizard's Snowflake "
        "picker — the connection-less sibling of the Keboola listing below, browse-only "
        "with no analyst CLI/MCP analogue; `agnes admin register-table` already covers "
        "the registration step it feeds"
    ),
    "/api/admin/source-connections/{connection_id}/tables": (
        "admin-only bucket/table discovery for the 'Add data source' wizard (#755) — "
        "keboola-only browse-and-register primitive with no analyst CLI/MCP analogue; "
        "`agnes admin register-table` already covers the actual registration step"
    ),
    "/api/admin/source-pipelines": (
        "the /admin/data-sources source cards' own pipeline strip, as data — "
        "read-only, and by construction NOT new data: it re-serves the exact "
        "dict that page already inlines into its HTML, so the page can repaint "
        "a card after the wizard/token/package mutations that happen on it over "
        "fetch. No analyst CLI/MCP analogue: every fact in it is a projection of "
        "surfaces that already have one (`agnes admin list-tables`, `agnes admin "
        "sync`, `agnes admin data-package list`), assembled in the shape one "
        "browser card draws"
    ),
    "/api/admin/data-sources/overview": (
        "the same /admin/data-sources fold as /api/admin/source-pipelines, joined to "
        "its connection rows and typed for the SPA head of that page. No analyst "
        "CLI/MCP analogue for the same reason: every fact in it already has one"
    ),
    # SharePoint connect wizard (spec 2026-08-27 §13.2) — admin-only browse
    # and scope-confirmation primitives feeding the wizard's step 2/3, with
    # no analyst CLI/MCP analogue (the wizard itself is the only client; the
    # eventual document surface is `agnes graph …`, already triple-surface
    # in _COHORT above).
    "/api/admin/sharepoint/connections/{connection_id}/tree": (
        "live Graph folder-tree browse (sites -> drives -> root children -> "
        "arbitrary-depth subfolder children, TCRD-240) for the wizard's step-2 "
        "scope picker — admin-only, no analyst CLI/MCP analogue"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/tree/search": (
        "bounded BFS folder search (TCRD-240) over the same live tree — admin-only "
        "display primitive feeding the wizard's step-2 search box, no analyst "
        "CLI/MCP analogue"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/scopes": (
        "confirm/list/unselect a scope (site/library/folder -> collection) for the "
        "wizard's step 2/3 — admin-only wizard bookkeeping, no analyst CLI/MCP analogue"
    ),
    # The source card's "Facts → graph" pipeline-strip cell (perf follow-up,
    # 2026-09-03) — fetched lazily per connection once its card paints,
    # instead of computed for every connection during /admin/data-sources's
    # own render (which is what made those two counts dominate a live
    # instance's page-load time). Same admin-display-primitive class as the
    # extraction observability reads above: a caller-scoped COUNT, no
    # analyst CLI/MCP analogue.
    "/api/admin/sharepoint/connections/{connection_id}/facts-graph-counts": (
        "caller-scoped fact/edge counts for the source card's pipeline strip — "
        "admin display primitive, no analyst CLI/MCP analogue"
    ),
    # Bulk scope-add — same admin-only wizard-bookkeeping class as its
    # singular sibling right above, EXCEPT this one IS CLI-reachable (`agnes
    # admin sharepoint scope bulk-add`), same carve-out shape as
    # facts-extract below: an ops engineer scripting a large-site split from
    # a JSON file without opening the browser wizard. Deliberately still not
    # MCP-exposed: it creates a collection (+ later, group grants) per
    # admin-picked SharePoint path, the same collection/visibility side
    # effects `.../scopes` itself is never agent-invokable for.
    "/api/admin/sharepoint/connections/{connection_id}/scopes/bulk": (
        "bulk-confirm many folder paths as scopes in one call — CLI-reachable "
        "(agnes admin sharepoint scope bulk-add) but deliberately not MCP-exposed: "
        "mirrors the facts-extract admin/ops exemption, an operator scripting a "
        "large-site split, not an analyst query surface"
    ),
    # Connection clone — creates a new source_connections row wired to the
    # SAME credential material as an existing one (a vault-stored secret is
    # copied verbatim, never decrypted; see the endpoint's own docstring).
    # CLI-reachable, but never MCP-exposed: the same "admin
    # credential-provisioning writes" standing exemption (CONTRIBUTING.md)
    # as the generic connection-create/secret routes — an agent-invokable
    # tool that can mint a new connection inheriting an existing
    # credential's trust is a privilege-escalation seam, not a convenience.
    "/api/admin/sharepoint/connections/{connection_id}/clone": (
        "clone a SharePoint connection (same tenant/client identity and "
        "certificate/client-secret material, zero scopes) — CLI-reachable "
        "(agnes admin sharepoint connection clone) but deliberately not MCP-exposed: "
        "the standing admin credential-provisioning exemption (CONTRIBUTING.md), same "
        "reasoning as POST /api/admin/source-connections' own credential-adjacent writes"
    ),
    # Collection consolidation — folds several of a connection's per-scope
    # collections into one target, re-pointing scopes/files/chunks/claims
    # and merging resource grants. CLI-reachable (`agnes admin sharepoint
    # collections consolidate`) for the same ops-scripting-a-large-site
    # reason as clone/bulk-add above, but deliberately not MCP-exposed:
    # reassigning which collection a scope's content (and its grants) lives
    # under is the same visibility-shaping write bulk-add's own collection
    # option is never agent-invokable for.
    "/api/admin/sharepoint/connections/{connection_id}/collections/consolidate": (
        "fold several per-scope SharePoint collections into one target (dry-run preview "
        "or the real merge) — CLI-reachable (agnes admin sharepoint collections "
        "consolidate) but deliberately not MCP-exposed: mirrors the connection-clone "
        "credential/visibility-write exemption right above"
    ),
    # Split-plan / splits — the AUTOMATED version of clone + scopes/bulk
    # right above (greedy-pack the site's top-level folders into N groups,
    # then create all N clones+scopes in one call). Same CLI-reachable /
    # not-MCP-exposed shape as its two manual primitives: split-plan is a
    # read-only preview (admin-only display primitive over live Graph
    # data), and splits carries clone's own credential-provisioning +
    # scopes/bulk's own collection-minting side effects, neither of which
    # is agent-invokable today.
    # Shard-plan (2026-09-03 auto-parallel-crawl design §4.7) — the
    # automatic successor to split-plan right below: same shape (read-only
    # preview over live Graph data), same exemption reasoning.
    "/api/admin/sharepoint/connections/{connection_id}/shard-plan": (
        "read-only preview of the automatic parallel crawl's shard plan — CLI-reachable "
        "(agnes admin sharepoint shard-plan) but deliberately not MCP-exposed: an admin/ops "
        "display primitive over live Graph data, not an analyst query surface, same "
        "reasoning as split-plan below"
    ),
    # ACL-permissions snapshot (TCRD-296 gap #79) — reads ALREADY-CAPTURED
    # Graph permissions (no live Graph call of its own), same admin/ops
    # display-primitive class as shard-plan above.
    "/api/admin/sharepoint/connections/{connection_id}/access": (
        "document-permission status of a SharePoint connection — CLI-reachable (agnes admin sharepoint access "
        "status), never MCP-exposed under the standing operator security-posture diagnostics exemption in "
        "CONTRIBUTING.md: it enumerates who can read what and where consent is missing"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/labels/summary": (
        "sensitivity-label read overview of a SharePoint connection — CLI-reachable (agnes admin sharepoint labels "
        "summary), never MCP-exposed under the standing operator security-posture diagnostics exemption in "
        "CONTRIBUTING.md: it reports which files carry which classification labels"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/labels/items": (
        "drill-down over sensitivity-label reads of a SharePoint connection — CLI-reachable (agnes admin sharepoint "
        "labels items), never MCP-exposed under the same operator security-posture diagnostics exemption"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/labels/probe": (
        "live sensitivity-label read of one SharePoint file — CLI-reachable (agnes admin sharepoint labels probe), "
        "never MCP-exposed under the same operator security-posture diagnostics exemption; it stores nothing"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/access/consent-check": (
        "read-only consent probe of a SharePoint connection — CLI-reachable (agnes admin sharepoint access "
        "consent-check), never MCP-exposed under the standing operator security-posture diagnostics exemption"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/access/walk": (
        "admin trigger for the sp-acl-walk job — CLI-reachable (agnes admin sharepoint access walk), not "
        "MCP-exposed, same reasoning as the acl-sync trigger: an operator job trigger, not an analyst surface"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/scopes/load": (
        "admin trigger for the first load of one SharePoint scope — CLI-reachable (agnes admin sharepoint scope "
        "load), not MCP-exposed, same reasoning as the acl-sync trigger: an operator job trigger, not an analyst "
        "surface"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/access/acl-refresh": (
        "admin trigger for sp-acl-refresh runs of every managed drive — CLI-reachable (agnes admin sharepoint "
        "access acl-refresh), not MCP-exposed, same reasoning as the acl-sync trigger"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/access/membership-refresh": (
        "admin trigger that marks every linked user of the connection's tenant due now — CLI-reachable (agnes "
        "admin sharepoint access membership-refresh), not MCP-exposed, same reasoning as the acl-sync trigger"
    ),
    "/api/admin/sharepoint/users/{user_id}/membership-refresh": (
        "admin trigger that marks one user's membership snapshot due now — CLI-reachable (agnes admin sharepoint "
        "access membership-refresh --user), not MCP-exposed, same reasoning as the acl-sync trigger"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/acl-snapshot": (
        "who SharePoint itself says can see each scope, already captured by the "
        "sharepoint-acl-sync job — CLI-reachable (agnes admin sharepoint acl-snapshot) but "
        "deliberately not MCP-exposed: an admin/ops display primitive over already-captured "
        "Graph permissions, not an analyst query surface, same reasoning as shard-plan above"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/split-plan": (
        "read-only preview of a folder-based site split (greedy-packed groups + "
        "per-folder Graph Search document counts) — CLI-reachable (agnes admin "
        "sharepoint split-plan) but deliberately not MCP-exposed: an admin/ops "
        "display primitive over live Graph data, not an analyst query surface"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/splits": (
        "create N sibling SharePoint connections from a split plan, each with its "
        "own confirmed scopes — CLI-reachable (agnes admin sharepoint split) but "
        "deliberately not MCP-exposed: combines clone's credential-provisioning "
        "exemption with scopes/bulk's collection-minting exemption, both already "
        "carved out above"
    ),
    # The reverse of `splits` above — folds several sibling connections'
    # scopes, crawl/facts state, collections and run history back into one.
    # Same CLI-reachable / not-MCP-exposed shape: an ops-scripting-a-large-
    # site action combining collection-consolidate's own visibility-write
    # exemption with clone/splits' connection-lifecycle one, neither
    # agent-invokable today.
    "/api/admin/sharepoint/connections/{connection_id}/splits/merge": (
        "fold several sibling SharePoint connections (a manually split site) back into "
        "one, carrying over crawl/facts state and folding scope collections — "
        "CLI-reachable (agnes admin sharepoint split-merge) but deliberately not "
        "MCP-exposed: combines collections/consolidate's visibility-write exemption "
        "with clone/splits' connection-lifecycle one, both already carved out above"
    ),
    # Site-group -> Agnes-group ACL mirroring map (2026-09 fix) — grants
    # access to whoever the mapped Agnes group(s) already contain, the same
    # visibility-shaping write class as scopes/scopes-bulk's own group_ids
    # checkbox. CLI-reachable (`agnes admin sharepoint acl map-site-group`)
    # but deliberately not MCP-exposed: an agent-invokable tool that can
    # widen a collection's grantee set is a privilege-escalation seam, not
    # a query surface — same standing exemption class as the other
    # SharePoint admin writers above.
    "/api/admin/sharepoint/connections/{connection_id}/acl-site-group-map": (
        "replace a connection's SharePoint site-group -> Agnes-group ACL mirroring map — "
        "CLI-reachable (agnes admin sharepoint acl map-site-group) but deliberately not "
        "MCP-exposed: mirrors scopes/scopes-bulk's own group-grant/visibility-write exemption"
    ),
    "/api/sharepoint/connections/{connection_id}/sites": (
        "register, remove and list a connection's SharePoint sites by URL: CLI-reachable (agnes admin sharepoint "
        "site add|remove|list) but deliberately not MCP-exposed, since its callers are an outside onboarding "
        "script's narrow service-account token and admins, and removing a site purges documents"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/site-registration": (
        "name a connection's site registrars and preset groups: CLI-reachable (agnes admin sharepoint site "
        "registration) but not MCP-exposed under the admin credential-provisioning exemption"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/site-registration/tokens": (
        "mint a write:sharepoint-sites token for a site registrar: CLI-reachable (agnes admin sharepoint site "
        "token) but never MCP-exposed under the admin credential-provisioning exemption"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/manual-sites": (
        "persist/forget a site the admin resolved by URL — the Sites.Selected escape "
        "hatch's other half, keeping the wizard's step-2 sites level populated across "
        "reopens; admin-only wizard bookkeeping, no analyst CLI/MCP analogue"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/changes": (
        "observed-changes feed (what changed between two timestamps) derived from the "
        "connection's own corpus_file_events log — admin-only wizard/ops display "
        "primitive, no analyst CLI/MCP analogue; the eventual document surface is "
        "`agnes graph …`, already triple-surface in _COHORT above"
    ),
    "/api/admin/sharepoint/server-credentials": (
        "names (never values) of the allowlisted server variables that hold a usable "
        "SharePoint certificate, so the connect wizard offers the server-certificate "
        "option only where it works — admin-only wizard primitive, no analyst CLI/MCP analogue"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/certificate": (
        "GET is the certificate metadata and public .cer (CLI `agnes admin sharepoint certificate "
        "download`); POST generates the connection's key pair into the vault (CLI `... certificate "
        "generate`) — a credential write, never MCP-exposed, no analyst analogue"
    ),
    # Extraction enqueue wiring (TCRD-226) — admin/scheduler job-trigger
    # endpoints, same exemption class as run-corporate-memory/
    # run-knowledge-digests/reap-idle below: an admin action and a
    # scheduler sweep, not an analyst query surface.
    "/api/admin/sharepoint/connections/{connection_id}/extract": (
        "admin-triggered one-off run of the existing corpus-extraction job kind — "
        "admin/scheduler maintenance op, mirrors the run-corporate-memory exemption. "
        "CLI-reachable (agnes admin sharepoint extract, the operator's route to the "
        "per-run resync/force_reprocess options without a browser) but deliberately "
        "not MCP-exposed, same cost-surface reasoning as facts-extract below"
    ),
    "/api/admin/document-reader-schedules/run-due": "Internal authenticated scheduler dispatch. Operators refresh one configured reader through the connection.",
    "/api/admin/sharepoint/extraction/run-due": (
        "scheduler-driven sweep firing corpus-extraction for every due SharePoint "
        "connection — admin/scheduler maintenance op, mirrors the "
        "run-knowledge-digests / reap-idle exemptions; no analyst CLI/MCP analogue"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/webhook": (
        "admin-only (re)generation of the Graph change-notification receiver's "
        "shared secret + receiver URL, feeding the operator's own Graph "
        "subscription create call — admin-only wizard bookkeeping, no analyst "
        "CLI/MCP analogue"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/webhook/secret": (
        "write-only vault secret of the Graph change-notification receiver — CLI-reachable (agnes admin "
        "sharepoint webhook-secret status|rotate|delete), never MCP-exposed: vault writes are not MCP tools"
    ),
    # Graph subscription lifecycle (connectors/sharepoint/subscriptions.py) —
    # same admin/scheduler maintenance class as the extract / run-due /
    # webhook rows above: an admin wiring one connection's near-real-time
    # push, and the renewal clock that keeps it alive. Nothing an analyst
    # queries.
    "/api/admin/sharepoint/connections/{connection_id}/subscriptions/ensure": (
        "admin-triggered create/renew of a SharePoint connection's Microsoft Graph drive "
        "subscriptions — admin-only wizard bookkeeping against an external tenant, mirrors "
        "the webhook secret-rotation exemption above; no analyst CLI/MCP analogue"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/subscriptions": (
        "admin teardown of a SharePoint connection's Microsoft Graph drive subscriptions — "
        "same admin-only lifecycle surface as its ensure sibling above; no analyst CLI/MCP "
        "analogue"
    ),
    "/api/admin/sharepoint/subscriptions/run-due": (
        "scheduler-driven sweep renewing Graph drive subscriptions before they expire — "
        "admin/scheduler maintenance op, mirrors the extraction/run-due exemption above; "
        "no analyst CLI/MCP analogue"
    ),
    "/api/issue-file-links/{issue_id}/{upload_id}/{expires}/{signature}": (
        "signed, login-free download of a reporter's file, followed from the support "
        "tracker by someone with no account here. The URL is minted only by the "
        "outbound comment sender; no analyst CLI/MCP analogue, since a signed-in "
        "reporter already reads the same file through GET "
        "/api/issues/{issue_id}/uploads/{upload_id}"
    ),
    "/api/issue-screenshot-links/{issue_id}/{expires}/{signature}": (
        "signed, login-free view of a report's screenshot, followed from the operator "
        "chat mirror by channel readers. The URL is minted only by the mirror; no "
        "analyst CLI/MCP analogue, since a signed-in reporter or admin already reads "
        "the same image through GET /api/issues/{issue_id}/screenshot"
    ),
    "/api/support/changes": (
        "inbound receiver for the configured external support tracker — the tracker "
        "pushes a status/category/comment snapshot back onto issue_reports. "
        "System-to-system, authenticated by the instance's push secret compared in "
        "the handler body, never a session/PAT; same webhook carve-out class as "
        "/api/webhooks/sharepoint/{connection_id} and /webhooks/jira (CONTRIBUTING.md's "
        "standing 'health checks, webhooks, OAuth callbacks, and internal/SSE routes' "
        "exemption). No analyst CLI/MCP analogue — the tracker is the only caller, and "
        "what it writes is already visible through `agnes issue show` / the issue MCP "
        "tools, which read the same rows"
    ),
    "/api/webhooks/sharepoint/{connection_id}": (
        "Microsoft Graph change-notification receiver (validation handshake + "
        "notification delivery) for a SharePoint connection — system-to-system, "
        "verified via a per-connection clientState secret in the handler body, "
        "never a session/PAT; same webhook carve-out class as /webhooks/jira and "
        "/api/slack/events (CONTRIBUTING.md's standing 'health checks, webhooks, "
        "OAuth callbacks, and internal/SSE routes' exemption). No analyst CLI/MCP "
        "analogue — Graph is the only caller."
    ),
    "/api/admin/sharepoint/connections/{connection_id}/acl-sync": (
        "admin 'sync now' trigger for the sharepoint-acl-sync job (spec §5.1, "
        "2026-08-30 plan Task 5) — admin/scheduler maintenance op, mirrors the "
        "extract/run-due exemptions above; no analyst CLI/MCP analogue"
    ),
    # Extraction observability (2026-08-31 design §9, A1/A2/A3/A5) — read-only
    # display primitives feeding ONE admin card (its live crawl cell, its run
    # drawer and its config drawer). Same exemption class as the certificate
    # metadata read above: an admin page's own data, no analyst CLI/MCP
    # analogue.
    "/api/admin/sharepoint/connections/{connection_id}/extraction/status": (
        "live run state for the source card's crawl cell — polled admin display primitive, no analyst CLI/MCP analogue"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/extraction/runs": (
        "run history for the source card's run drawer — admin display primitive, no analyst CLI/MCP analogue"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/extraction/runs/{run_id}": (
        "one run's stored report/skip list for the source card's run drawer — admin "
        "display primitive, no analyst CLI/MCP analogue"
    ),
    # The extraction FLEET dashboard (/admin/extraction, 2026-09-02) — one
    # row per connection of the SAME run counters the per-connection rows
    # above already exempt, plus a derived rate and a derived "stuck" flag.
    # Same admin-display-primitive class, EXCEPT this one IS CLI-reachable
    # (`agnes admin sharepoint runs`) for an operator watching a multi-hour,
    # multi-connection extraction over SSH with no browser open — the
    # triple-surface mechanism only gates MCP + REST classification, so a
    # CLI command can exist on an _EXEMPT row (see the facts-extract
    # exemption below for the same pattern). Deliberately not MCP-exposed:
    # it is a fleet-wide operational status read, not a bounded analyst
    # query — an agent has no legitimate reason to poll every connection's
    # live run state at once.
    "/api/admin/sharepoint/extraction/runs": (
        "one row per SharePoint connection's latest run for the extraction fleet "
        "dashboard — admin display primitive, CLI-reachable (agnes admin sharepoint "
        "runs) but deliberately not MCP-exposed"
    ),
    # Force-close a run the cooperative stop above cannot reach (2026-09-03,
    # TCRD-296 gap 32) — same admin-display-primitive class as the fleet
    # dashboard right above, CLI-reachable (`agnes admin sharepoint runs
    # cancel <run_id>`) but deliberately not MCP-exposed: force-terminating
    # a crawl is an operator decision made from the fleet/card UI or a
    # support runbook, not a tool call an agent should ever reach for.
    "/api/admin/sharepoint/extraction/runs/{run_id}/cancel": (
        "admin 'force-cancel this run' control, for a run the cooperative stop cannot reach — "
        "CLI-reachable (agnes admin sharepoint runs cancel) but deliberately not MCP-exposed"
    ),
    # issue #1971 Part 3/4 — corporate-memory detection observability. Same
    # exemption class as the SharePoint extraction run-history rows above:
    # an admin panel's own data (run counters, a policy fingerprint) and an
    # admin diagnostic trigger, neither an analyst query surface.
    "/api/memory/admin/detection-runs": (
        "run history for the memory-curator detection panel — admin display primitive, no analyst CLI/MCP analogue"
    ),
    "/api/memory/signals": (
        "memory-signal review data for admins, CLI-reachable (agnes admin memory signals list) "
        "but deliberately not MCP-exposed: an agent never reads the pipeline that curates its own memory"
    ),
    "/api/memory/proposals": (
        "memory review queue for admins and domain curators, CLI-reachable (agnes admin memory proposals) "
        "but deliberately not MCP-exposed: an agent never decides what goes into its own memory"
    ),
    "/api/memory/proposals/{proposal_id}": "same review queue as /api/memory/proposals; CLI only, never MCP",
    "/api/memory/items": "memory item store for reviewers, CLI-reachable (agnes admin memory items); never MCP",
    "/api/memory/items/{item_id}": "same item store as /api/memory/items; CLI only, never MCP",
    "/api/memory/items/{item_id}/retire": "a reviewer retires an item; CLI only, never MCP",
    "/api/memory/items/{item_id}/usage": "a reviewer reads which conversations used an item; CLI only, never MCP",
    "/api/brain-pages/learned": (
        "the What the Brain learned page in the web UI; the same changes are in the CLI (agnes admin memory "
        "items, agnes admin memory proposals) and deliberately never MCP: an agent never undoes what goes into "
        "its own memory"
    ),
    "/api/brain-pages/pages/{artifact_id}/sentences": (
        "the viewer's list of a Brain Page's sentences, used only to place its margin dots; the page's "
        "text itself is the artifact's Markdown source, already readable through the CLI and MCP artifact reads"
    ),
    "/api/brain-pages/pages/{artifact_id}/sentences/{sentence_id}": (
        "the source card a Brain Page's margin dot opens in the viewer; the same items and evidence are in the "
        "CLI (agnes admin memory items) and deliberately never MCP"
    ),
    "/api/brain-pages/pages/{artifact_id}/suggestions": (
        "the curator panel on a Brain page lists the open memory proposals on that page the caller may decide; "
        "the same proposals are in the CLI (agnes admin memory proposals) and deliberately never MCP: "
        "an agent never decides what goes into its own memory"
    ),
    "/api/memory/reach": (
        "the Approve dialog's reach preview before a decision; REST only, since the CLI and MCP never "
        "approve with a picked scope and proposals already carry shared_with"
    ),
    "/api/memory/checks": "agents never run or read memory checks (spec §7)",
    "/api/memory/checks/{check_id}": "agents never run or read memory checks (spec §7)",
    "/api/memory/proposals/{proposal_id}/evaluations": "agents never run or read memory checks (spec §7)",
    "/api/memory/open-questions": (
        "admin reads open knowledge questions grouped from memory signals; CLI only "
        "(agnes admin memory questions list), never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/open-questions/{question_id}": (
        "admin reads one open knowledge question with its history, Topics and paraphrases; CLI only "
        "(agnes admin memory questions show), never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/open-questions/{question_id}/answer": (
        "admin answers an open knowledge question as a memory signal; CLI only, never MCP (spec §7)"
    ),
    "/api/memory/open-questions/{question_id}/dismissal": (
        "admin dismisses or reopens an open knowledge question; CLI only, never MCP (spec §7)"
    ),
    "/api/memory/open-questions/merge": (
        "admin merges open knowledge questions into one group; CLI only (agnes admin memory questions merge), "
        "never MCP (spec §7)"
    ),
    "/api/memory/open-questions/{question_id}/draft": (
        "admin asks Agnes to draft an answer to an open knowledge question; CLI only "
        "(agnes admin memory questions draft), never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/open-questions/{question_id}/resolution": (
        "admin decides an open knowledge question in one step and tells the askers; CLI only "
        "(agnes admin memory questions decide), never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/improvements": (
        "admin reads what was improved in a period for release notes; CLI only (agnes admin memory improvements), "
        "never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/open-questions/{question_id}/split": (
        "admin splits an open knowledge question out of its group or undoes it; CLI only "
        "(agnes admin memory questions split), never MCP (spec §7)"
    ),
    "/api/memory/open-questions/{question_id}/domain": (
        "admin sets an open knowledge question group's owning domain; CLI only "
        "(agnes admin memory questions domain), never MCP (spec §7)"
    ),
    "/api/memory/pipeline": (
        "admin reads corporate memory's loop health; CLI only (agnes admin memory pipeline), "
        "never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/impact": (
        "admin reads corporate memory's impact on chat and analyst conversations; CLI only (agnes admin memory impact), "
        "never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/use-report": (
        "admin reads whether approved memory items are loaded, searched and cited; CLI only "
        "(agnes admin memory use-report), never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/use-report/judge": (
        "a super admin prices or starts the paid memory use judge; CLI only (agnes admin memory use-judge), "
        "never MCP: an agent never spends on curation (spec §7)"
    ),
    "/api/memory/use-report/judge/{job_id}": (
        "a super admin reads a memory use judge run; CLI only (agnes admin memory use-judge-result), never MCP"
    ),
    "/api/memory/proposals/{proposal_id}/promotion": (
        "an admin promotes a source gap into a memory or semantic-layer proposal; CLI only "
        "(agnes admin memory proposals promote), never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/proposals/{proposal_id}/statement": (
        "a reviewer rewrites a waiting memory proposal's statement and checks it again; CLI only "
        "(agnes admin memory proposals edit), never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/proposals/{proposal_id}/decision-owners": (
        "a curator asks the Decision Owners to decide a memory proposal; CLI only "
        "(agnes admin memory proposals ask-owners), never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/proposals/{proposal_id}/cosign": (
        "a curator co-signs a multi-domain memory proposal for one domain; CLI only "
        "(agnes admin memory proposals cosign), never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/source-gaps": (
        "admin reads source gaps with their domain, status and linked questions; CLI only "
        "(agnes admin memory gaps list), never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/source-gaps/{gap_id}/domain": (
        "admin sets an open source gap's domain; CLI only (agnes admin memory gaps domain), never MCP (spec §7)"
    ),
    "/api/memory/source-gaps/domain-confirmations": (
        "admin confirms the suggested domains of open source gaps; CLI only "
        "(agnes admin memory gaps confirm-domains), never MCP (spec §7)"
    ),
    "/api/memory/open-questions/domain-confirmations": (
        "admin confirms the suggested domains of open knowledge questions; CLI only "
        "(agnes admin memory questions confirm-domains), never MCP (spec §7)"
    ),
    "/api/memory/source-gaps/merge": (
        "admin merges open source gaps into one; CLI only (agnes admin memory gaps merge), never MCP (spec §7)"
    ),
    "/api/memory/owner-digest": (
        "a person reads what waits on them as a memory-domain owner; CLI only (agnes memory waiting), "
        "never MCP: it lists their own review work, not knowledge an agent uses (spec §7)"
    ),
    "/api/memory/question-asks": (
        "a person lists the open knowledge questions they were asked; CLI only (agnes memory asks list), "
        "never MCP: an answer or merge is the person's own act, never an agent's (spec §7)"
    ),
    "/api/memory/question-asks/{ask_id}": (
        "a person reads one question they were asked with its look-alikes; CLI only (agnes memory asks show), "
        "never MCP (spec §7)"
    ),
    "/api/memory/question-asks/{ask_id}/answer": (
        "a person answers a question they were asked, merging the look-alikes they marked; CLI only "
        "(agnes memory asks answer), never MCP: a merge is always a person's click (spec §7)"
    ),
    "/api/memory/question-asks/{ask_id}/not-me": (
        "a person passes a question they were asked to the next candidate; CLI only (agnes memory asks not-me), "
        "never MCP (spec §7)"
    ),
    "/api/memory/question-asks/{ask_id}/decision-owners": (
        "a curator asks the Decision Owners to decide a question they were asked; CLI only "
        "(agnes memory asks ask-owners), never MCP: passing a question on is the person's own act (spec §7)"
    ),
    "/api/memory/question-asks/{ask_id}/dismissal": (
        "a person dismisses a question they were asked; CLI only (agnes memory asks dismiss), never MCP (spec §7)"
    ),
    "/api/memory/curated-questions": (
        "a curator reads the open knowledge questions in their domains; CLI only "
        "(agnes admin memory questions curated), never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/proposals/{proposal_id}/merge": (
        "a reviewer merges two waiting memory proposals of one domain into one; CLI only "
        "(agnes admin memory proposals merge), never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/autopilot/runs": (
        "an admin lets Agnes judge the open memory proposals now; CLI only (agnes admin memory autopilot run), "
        "never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/autopilot/widenings": (
        "an admin widens company memory kept for a group to everyone; CLI only "
        "(agnes admin memory autopilot widen), never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/proposals/{proposal_id}/retargeting": (
        "an admin moves a semantic-layer proposal to memory; CLI only (agnes admin memory proposals retarget), "
        "never MCP: an agent never curates (spec §7)"
    ),
    "/api/memory/received": (
        "a person's own memory delivery, CLI-reachable (agnes memory items list) but deliberately not MCP-exposed: "
        "dismissing or reporting an item is a person's judgement, never an agent's"
    ),
    "/api/memory/received/{item_id}/dismissal": "a person dismisses or restores an item for themselves; CLI only, never MCP",
    "/api/memory/received/{item_id}/reports": "a person reports a problem with an item to reviewers; CLI only, never MCP",
    "/api/admin/sharepoint/connections/{connection_id}/extraction/config": (
        "read-only effective extraction configuration with per-leaf origins for the "
        "source card's config drawer — admin display primitive, no analyst CLI/MCP analogue"
    ),
    # Completeness check (TCRD-296 B.9) — "did we really get everything?":
    # per-scope/per-folder Graph Search document counts vs. what actually
    # landed in the corpus. Same class as split-plan above: CLI-reachable
    # (`agnes admin sharepoint completeness`) for an operator scripting the
    # same check over SSH, but deliberately not MCP-exposed — an admin/ops
    # display primitive over live Graph data, not an analyst query surface.
    "/api/admin/sharepoint/connections/{connection_id}/extraction/completeness": (
        "per-scope/per-folder expected-vs-indexed document counts (Graph Search fan-out) "
        "for the completeness drawer — CLI-reachable (agnes admin sharepoint completeness) "
        "but deliberately not MCP-exposed, same reasoning as split-plan above"
    ),
    # "how many documents did we get, how many did we not, by file type and
    # by reason" (2026-09-04) — read entirely from persisted run/corpus
    # data, no Graph calls. Same class as `completeness` above: CLI-reachable
    # (`agnes admin sharepoint breakdown`) for an operator finishing a large
    # crawl over SSH with no browser open — the endpoint's own docstring
    # says this is otherwise only reachable by hand-writing SQL against
    # Postgres on the box — but deliberately not MCP-exposed: an aggregate
    # operational diagnostic, not a bounded analyst query.
    "/api/admin/sharepoint/connections/{connection_id}/extraction/breakdown": (
        "documents/failures/skips grouped by file extension and normalized failure reason, plus "
        "run-level reconciliation scalars, for the extraction breakdown panel — admin display "
        "primitive, CLI-reachable (agnes admin sharepoint breakdown) but deliberately not "
        "MCP-exposed, same reasoning as completeness above"
    ),
    # Cooperative stop for the same card's Stop button (owner-frustration fix,
    # 2026-09-01) — an admin-only control over the SAME crawl the trigger
    # above starts, no analyst CLI/MCP analogue.
    "/api/admin/sharepoint/connections/{connection_id}/extraction/stop": (
        "admin 'stop this run' control for the source card's Run row — admin display "
        "primitive, no analyst CLI/MCP analogue"
    ),
    # Re-queue the last crawls' convert_empty documents for a scan-OCR pass —
    # same class as the facts-extract trigger below: CLI-reachable
    # (`agnes admin sharepoint retry-empty`) for an operator who just enabled
    # OCR, but deliberately not MCP-exposed — it spends the instance's
    # vision-model budget over a whole backlog with one call.
    "/api/admin/sharepoint/connections/{connection_id}/extraction/retry-empty": (
        "admin/ops trigger re-queuing convert_empty documents for scan OCR — "
        "CLI-reachable (agnes admin sharepoint retry-empty) but deliberately not "
        "MCP-exposed: an agent should not be able to spend the vision-model budget "
        "over a whole backlog with one tool call"
    ),
    # Per-connection override for extraction.facts.retry_mode (cost-levers
    # task, lever A) — same class as the facts-extract trigger above:
    # CLI-reachable (`agnes admin sharepoint facts-config`) for an operator
    # scripting a per-connection cost/recall tradeoff, but deliberately not
    # MCP-exposed — a connection's retry policy is a deploy-time cost
    # decision, not a query surface any analyst tool needs.
    "/api/admin/sharepoint/connections/{connection_id}/extraction/facts-config": (
        "per-connection extraction.facts.retry_mode override — CLI-reachable "
        "(agnes admin sharepoint facts-config) but deliberately not MCP-exposed: a "
        "connection's retry/cost policy is an operator decision, not something an "
        "agent should be able to flip on a whim"
    ),
    # Per-connection age filter for a crawl backfill — same class as the
    # facts-config exemption directly above: CLI-reachable (`agnes admin
    # sharepoint crawl-config`) for an operator scripting a backfill cutoff,
    # but deliberately not MCP-exposed — a crawl's scope is an operator
    # decision, not something an agent should be able to narrow on a whim.
    "/api/admin/sharepoint/connections/{connection_id}/extraction/crawl-config": (
        "per-connection extraction.crawl.min_modified override — CLI-reachable "
        "(agnes admin sharepoint crawl-config) but deliberately not MCP-exposed: a "
        "connection's crawl scope is an operator decision, not something an agent "
        "should be able to narrow on a whim"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/subtree-sweep": (
        "admin 're-check subtrees now' trigger for the sharepoint-subtree-sweep "
        "job (2026-08-31 plan, Task 8) — admin/scheduler maintenance op, mirrors "
        "the acl-sync exemption right above; no analyst CLI/MCP analogue"
    ),
    # Standalone fact-graph trigger — build the graph over an already-indexed
    # corpus, no crawl required. Same admin/ops maintenance-op class as the
    # extract/acl-sync/subtree-sweep triggers above, EXCEPT this one IS
    # CLI-reachable (`agnes admin sharepoint facts-extract`), for an ops
    # engineer scripting a rebuild without opening the admin UI — the
    # triple-surface mechanism only gates MCP + REST classification, so a
    # CLI command can exist on an _EXEMPT row. Deliberately still not
    # MCP-exposed: an agent-invokable tool that can kick off an LLM pass
    # spending the instance's own budget over an entire corpus on a whim is
    # a cost/abuse surface no analyst query needs, the same reasoning as the
    # admin credential-provisioning and security-posture exemptions in
    # CONTRIBUTING.md.
    "/api/admin/sharepoint/connections/{connection_id}/facts-extract": (
        "admin/ops trigger for the sharepoint-facts-extraction job — CLI-reachable "
        "(agnes admin sharepoint facts-extract) but deliberately not MCP-exposed: "
        "an agent should not be able to spend the instance's LLM budget over an "
        "entire corpus with one tool call"
    ),
    # TCRD-296 synthesis E.21: the collection-stats summary rebuild — same
    # admin/ops maintenance-op class as facts-extract above. CLI-reachable
    # (`agnes admin graph stats rebuild`) for an operator repairing a stale
    # summary or backfilling it after the migration that creates the
    # tables, but deliberately not MCP-exposed: an unscoped call recomputes
    # every collection in the graph, an operator decision no analyst query
    # needs.
    "/api/admin/graph/stats/rebuild": (
        "admin/ops maintenance trigger for the fact-graph collection-stats "
        "summary — CLI-reachable (agnes admin graph stats rebuild) but "
        "deliberately not MCP-exposed: an unscoped call recomputes every "
        "collection in the graph, an operator decision no analyst query needs"
    ),
    "/api/admin/graph/collections/{collection_id}/extract": (
        "admin/ops trigger for fact extraction over one Collection — CLI-reachable "
        "(agnes admin graph collection extract) but deliberately not MCP-exposed: it spends model tokens "
        "on every new or changed document, an operator decision no analyst query needs"
    ),
    "/api/admin/graph/merges": (
        "admin Knowledge Graph repair — CLI-reachable (agnes admin graph merges) but not MCP-exposed, "
        "because the undo and apply routes beside it rewrite which evidence a Node holds"
    ),
    "/api/admin/graph/merges/apply": (
        "admin Knowledge Graph repair — CLI-reachable (agnes admin graph merge) but not MCP-exposed: a person "
        "reviews the plan file first, and a wrong merge can join evidence from different permission groups"
    ),
    "/api/admin/graph/merges/{merge_id}/undo": (
        "admin Knowledge Graph repair — CLI-reachable (agnes admin graph undo) but not MCP-exposed, same reason "
        "as /api/admin/graph/merges/apply"
    ),
    "/api/admin/graph/nodes/{node_id}/separate": (
        "admin Knowledge Graph repair — CLI-reachable (agnes admin graph separate) but not MCP-exposed, same "
        "reason as /api/admin/graph/merges/apply"
    ),
    "/api/admin/graph/records/reconcile": (
        "admin/ops maintenance trigger for the Record Route's sweep, CLI-reachable (agnes admin graph records "
        "reconcile) and refused to an MCP connector token on purpose: it can delete graph evidence, which an "
        "agent must not be able to reach"
    ),
    "/api/admin/graph/records/remove": (
        "admin/ops cleanup after a rollout switch is turned off, CLI-reachable (agnes admin graph records remove) and "
        "refused to an MCP connector token on purpose: it deletes graph evidence, which an agent must not be able "
        "to reach"
    ),
    "/api/admin/graph/organisations/review": (
        "admin review of the Entity List, CLI-reachable (agnes admin graph organisations review) and not "
        "MCP-exposed: it shows list row ids and names to fix rows by, and entity resolution is never an agent tool"
    ),
    "/api/admin/graph/alias-provenance/rebuild": (
        "admin/ops maintenance trigger for per-document alias provenance — "
        "CLI-reachable (agnes admin graph alias-provenance rebuild) but not "
        "MCP-exposed: a one-off operator backfill no analyst query needs"
    ),
    # TCRD-296 gap #62's recovery surface: one-time backlog fix for a facts
    # ledger entry a PRE-fix pass wrote as done despite carrying no claims —
    # same admin/ops maintenance-op class as facts-extract right above.
    # CLI-reachable (`agnes admin sharepoint facts reset --no-claims`) for an
    # ops engineer clearing the backlog without opening the admin UI, but
    # deliberately not MCP-exposed: it mutates per-document extraction state
    # (and, indirectly, triggers a re-extraction spend on the NEXT pass) —
    # an operator decision, not something an agent should reach for on a
    # whim, same reasoning as the facts-extract exemption above.
    "/api/admin/sharepoint/connections/{connection_id}/facts/reset-no-claims": (
        "admin/ops recovery action for the facts ledger's historical no-claims "
        "backlog — CLI-reachable (agnes admin sharepoint facts reset --no-claims) "
        "but deliberately not MCP-exposed: it mutates per-document extraction "
        "state and can trigger a re-extraction spend on the next pass, an "
        "operator decision no analyst query needs"
    ),
    "/api/admin/sharepoint/connections/{connection_id}/facts/prune-excluded": (
        "admin/ops cleanup that deletes fact-graph evidence of excluded paths — CLI-reachable "
        "(agnes admin sharepoint facts-prune-excluded) but deliberately not MCP-exposed: a bulk, "
        "destructive operator decision no analyst query needs"
    ),
    # The config drawer's "Preview redaction" panel: paste a sample, see what
    # the anonymizer would do to it before a crawl runs over thousands of
    # documents. Same exemption class as the drawer it lives in — an admin
    # page's own data. Deliberately NOT given a CLI/MCP surface: it processes
    # admin-pasted document content under the instance's production pseudonym
    # key, and an analyst-facing tool that redacts arbitrary text is a
    # different product decision from an admin sanity-checking their own
    # extraction configuration.
    "/api/admin/sharepoint/anonymization/preview": (
        "anonymization dry-run over an admin-pasted sample for the config drawer's "
        "preview panel — admin display primitive, nothing persisted, no analyst CLI/MCP analogue"
    ),
    # Ontology builder (spec §13.2) — admin-only builder-shell CRUD + the two
    # draft state-machine actions + dry-run. No analyst CLI/MCP analogue: the
    # ontology is consumed as a semantic model, which has its own surface.
    "/api/admin/ontology/drafts": (
        "ontology builder draft CRUD (create/list) — admin-only builder UI, no analyst CLI/MCP analogue"
    ),
    "/api/admin/ontology/drafts/{draft_id}": (
        "ontology builder draft read/edit/discard — admin-only builder UI, no analyst CLI/MCP analogue"
    ),
    "/api/admin/ontology/drafts/{draft_id}/import": (
        "translate a pasted/uploaded ontology into the unsaved draft — admin-only "
        "builder action, no analyst CLI/MCP analogue"
    ),
    "/api/admin/ontology/drafts/{draft_id}/propose": (
        "draft a wide starting ontology from a sample of a collection's documents via the server-side LLM — "
        "admin-only builder action, no analyst CLI/MCP analogue"
    ),
    "/api/admin/ontology/drafts/{draft_id}/suggestions/{suggestion_id}/accept": (
        "add one suggested type to an ontology draft — admin-only builder action, no analyst CLI/MCP analogue"
    ),
    "/api/admin/ontology/drafts/{draft_id}/suggestions/{suggestion_id}/dismiss": (
        "dismiss one suggested type of an ontology draft — admin-only builder action, no analyst CLI/MCP analogue"
    ),
    "/api/admin/ontology/drafts/{draft_id}/suggestions/{suggestion_id}/restore": (
        "put a dismissed suggested type back on an ontology draft — admin-only builder action, "
        "no analyst CLI/MCP analogue"
    ),
    "/api/admin/ontology/drafts/{draft_id}/save": (
        "materialize the frozen draft into a semantic model — admin-only builder "
        "action; the semantic-model surface is where analysts consume it"
    ),
    "/api/admin/ontology/dry-run": (
        "run the draft's types over one document via the server-side LLM — admin-only "
        "builder preview, no analyst CLI/MCP analogue"
    ),
    # Open semantic-layer contract (Task 10) — admin CRUD over the
    # semantic-model registry itself. The public, resource-gated export
    # endpoint carries the triple-surface contract in _COHORT above, as do
    # this registry's sync sources since #1707.
    "/api/admin/semantic-models": _SEMANTIC_MODELS_ADMIN_REASON,
    "/api/admin/semantic-models/{model_id}": _SEMANTIC_MODELS_ADMIN_REASON,
    # F3 detach/re-attach, the package link pair and semantic-sources CRUD
    # were exempt here with the reason "no MCP analogue by design". That was
    # reversed in #1707: none of the three fits either standing exemption
    # (credential-provisioning writes, security-posture diagnostics), so they
    # are in _COHORT above with the tools that now mirror them.
    "/api/semantic-models/bundle": (
        "Fáze 1 physical-distribution cache — RBAC-scoped semantic-model "
        "bundle consumed by `agnes pull` (renders the read-only local cache "
        "under `<workspace>/semantic/<slug>/…`, `src/semantic/"
        "cache_render.py`); no MCP/interactive analogue, mirrors the "
        "/api/memory/bundle and /api/knowledge/digests/{digest_id}/content "
        "delivery channels — an agent's live read path is already "
        "`get_semantic_context`/`get_semantic_schema` (in _COHORT above)."
    ),
    "/api/semantic-layer/overview": (
        "read model for the /semantic-layer web page — the models, metrics "
        "and glossary terms the caller can already list via `semantic-model "
        "search` / MCP `semantic_model_search`, `agnes catalog --metrics` and "
        "the glossary API; no new agent-reachable data, so no separate "
        "CLI/MCP surface"
    ),
    "/api/semantic-models/{slug}/overview": (
        "read model for the /semantic-layer/{slug} web page — the per-tab "
        "object lists of a document the caller can already pull whole via "
        "the grandfathered GET /api/semantic-models/{slug}.yaml "
        "(`semantic-model export` / MCP `semantic_model_get`) or find via "
        "`semantic-model search` / MCP `semantic_model_search`; no new "
        "agent-reachable data, so no separate CLI/MCP surface"
    ),
    "/api/semantic-models/{slug}/objects/{object_id}": (
        "read model for the /semantic-layer/{slug}/{object_id} web page — "
        "drills into ONE object of a document the caller can already pull "
        "whole via the grandfathered GET /api/semantic-models/{slug}.yaml "
        "(`semantic-model export` / MCP `semantic_model_get`) or find via "
        "`semantic-model search` / MCP `semantic_model_search`; no new "
        "agent-reachable data, so no separate CLI/MCP surface"
    ),
    "/api/admin/semantic-findings": (
        "admin write that opens a review proposal, CLI-reachable (agnes admin semantic findings submit) "
        "but deliberately not MCP-exposed: an agent never files and lands its own changes to what agents read"
    ),
    "/api/admin/semantic-annotations": (
        "admin review data, CLI-reachable (agnes admin semantic annotations list); not MCP-exposed, "
        "agents receive annotations already merged into semantic_model_get and get_semantic_context"
    ),
    "/api/admin/semantic-annotations/{annotation_id}": (
        "admin review data, CLI-reachable (agnes admin semantic annotations show); not MCP-exposed, "
        "agents receive annotations already merged into semantic_model_get and get_semantic_context"
    ),
    "/api/semantic-models/{slug}/annotations": (
        "CLI-reachable (agnes semantic-model annotations); not a separate MCP tool because the same text "
        "already reaches agents merged into semantic_model_get and get_semantic_context"
    ),
    "/api/attachments/{source}/{attachment_id}/download": (
        "connector-catalogued attachment binary download (Jira first) — one-shot "
        "fetch by id consumed by `agnes attachment get`; binary byte-stream with "
        "no MCP/JSON analogue, mirrors the parquet /api/data/{table_id}/download "
        "and knowledge-artifact download channels"
    ),
    "/api/knowledge/artifacts/{corpus_id}/download": (
        "K3 local packaging (#798) — binary knowledge.duckdb artifact consumed by "
        "`agnes pull` (hash-verified, atomic promotion, pruned on de-authorization); "
        "no MCP/JSON analogue, mirrors the parquet /api/data/{table_id}/download channel"
    ),
    "/api/admin/run-knowledge-digests": (
        "scheduler-driven digest regeneration trigger (K4, #799) — admin/scheduler "
        "maintenance op, mirrors the run-corporate-memory exemption; no analyst "
        "CLI/MCP analogue. Unlike its knowledge-packaging sibling (moved to "
        "_COHORT by TCRD-296 synthesis C.15), this one still runs synchronously "
        "and has not (yet) gained a CLI/MCP surface."
    ),
    "/api/decisions/bundle": (
        "company decisions delivered to an analyst's agents, consumed by `agnes pull` "
        "(written to .claude/rules/km_decisions.md, pruned when the feature is off); "
        "no interactive CLI/MCP analogue, mirrors the /api/memory/bundle delivery channel — "
        "an agent's live read path is `decisions_list`/`decision_get`"
    ),
    "/api/knowledge/digests/{digest_id}/content": (
        "K4 maintained digests (#799) — digest markdown consumed by `agnes pull` "
        "(written to .claude/rules/ka_<slug>.md, pruned on de-authorization); "
        "no interactive CLI/MCP analogue, mirrors the knowledge-artifact "
        "download and /api/memory/bundle delivery channels"
    ),
    # Chat sandbox secret broker (2026-07-14 incident hardening) — internal
    # sandbox→server routes only, gated by an opaque ticket (not user auth).
    # No CLI/MCP analogue: these exist purely so the in-sandbox loopback
    # relay never needs a real credential.
    "/api/broker/anthropic": _BROKER_REASON,
    "/api/broker/anthropic/{subpath}": _BROKER_REASON,
    "/api/broker/openai/chat/completions": _BROKER_REASON,
    "/api/broker/openai/responses": _BROKER_REASON,
    "/api/broker/agnes-api": _BROKER_REASON,
    "/api/broker/agnes-mcp": _BROKER_REASON,
    "/api/broker/agnes-foundation": _BROKER_REASON,
    "/api/broker/copilot-background": _BROKER_REASON,
    "/api/admin/run-semantic-sources-refresh": (
        "scheduler-driven refresh over registered semantic_sources rows "
        "(#1707 Block 3) — admin/scheduler maintenance op, mirrors the "
        "run-bq-metadata-refresh / run-knowledge-digests exemptions; no "
        "analyst CLI/MCP analogue (the per-source `agnes admin "
        "semantic source sync <id>` manual command already exists and is "
        "unrelated to this scheduled sweep). It replaced the retired "
        "run-keboola-semantic-layer-refresh / "
        "run-databricks-semantic-layer-refresh triggers, which carried the "
        "same exemption"
    ),
    "/api/admin/run-audit-prune": (
        "scheduler-driven audit_log retention pruning trigger (B8 audit-trail "
        "seam) — admin/scheduler maintenance op, mirrors the run-blocked-purge "
        "/ run-reap-stuck-reviews exemptions; no analyst CLI/MCP analogue"
    ),
    "/api/admin/run-retention-prune": (
        "scheduler-driven per-trail retention pruning trigger (Track E3 Slice 1 "
        "— sync_history / llm_usage / agent_scope_snapshots) — admin/scheduler "
        "maintenance op, mirrors the run-audit-prune exemption; no analyst "
        "CLI/MCP analogue"
    ),
    "/api/directory/people/{person}/photo": (
        "an image the web UI draws next to a person, served from the identity provider through the instance; "
        "binary content an agent or script has no use for, so no CLI/MCP surface"
    ),
    "/api/v1/agents/avatar-looks": (
        "presentation read model for the glass-bot avatar the web UI draws next to an agent; "
        "behind a rollout switch, no agent-reachable data, so no CLI/MCP surface"
    ),
    "/api/v1/agents/{agent_id}/avatar": (
        "owner's presentation choice (colour and accessory of the avatar the web UI draws) "
        "behind a rollout switch; nothing an agent or script needs, so no CLI/MCP surface"
    ),
    "/api/me/preferences/admin-tools/agents/{agent_id}": (
        "an admin's own switch for admin tools in their web conversations with an agent; it refuses every chat, "
        "agent and personal token so an agent can never give itself admin tools, hence no CLI/MCP surface"
    ),
    "/api/v1/agents/index": (
        "read model for the /agents web page — the caller's own and shared agents "
        "that `agnes agent list` and the agent_list MCP tool already read through "
        "/api/v1/agents, with what each one is doing; no new agent-reachable data, "
        "so no separate CLI/MCP surface"
    ),
    "/api/chat/admin-changes/{change_id}/decision": (
        "browser-only by design: the person decides on the card in their own web session; "
        "no CLI or MCP surface may decide"
    ),
    "/api/chat/sessions/{chat_id}/outside-content/clear": (
        "browser-only by design: only the person clears the outside-content warning, so no CLI or MCP surface may do it"
    ),
    "/api/chat/sessions/{chat_id}/admin-changes": (
        "the web card loader; the chat reads its own requests through admin_change_wait "
        "and agnes chat admin-change wait"
    ),
    "/api/chat/sessions/{chat_id}/outside-content": (
        "the web banner's loader; the state is the person's to read in the chat"
    ),
    "/api/me/admin-changes": ("the person's web list; the audit log is the CLI and MCP surface of the same events"),
    "/api/chat/overview": (
        "read model for the /chats web page — the caller's own conversations "
        "the rail and `agnes chat sessions` already read through /api/chat/sessions, "
        "with the page's filter tallies; no new agent-reachable data, so no "
        "separate CLI/MCP surface"
    ),
    "/api/chat/landing": (
        "read model for the web chat's empty state — the setup notice, reach "
        "and starter questions the /chat page already renders for the caller; "
        "the analyst-facing questions are served by /api/chat/suggestions and "
        "the chat_suggestions MCP tool, so no separate CLI/MCP surface"
    ),
    "/api/chat/journey": (
        "chat-driven onboarding backend foundation — internal state read/write "
        "for the in-chat onboarding UI (a follow-up task), self-scoped to the "
        "caller's own journey row; no analyst CLI/MCP analogue"
    ),
    # Chat history row menu (pin / rename). Both mutate how the WEB history
    # panel presents a conversation, not what any agent can read or do: a pin
    # is a hoist in one rendered list, and a title is the label that list
    # shows. There is no CLI or MCP notion of "my history panel's ordering" to
    # mirror them onto — `agnes chat <slug>` streams a session, it does not
    # render the panel — and the auto-title already writes the same column
    # server-side. Self-scoped to the caller's own session (404, never 403).
    # A pure performance hint from the browser, fired when the message box
    # takes focus so the engine can build the sandbox while the user types. It
    # returns nothing to read and changes no state a caller could observe —
    # the same turn happens either way, just sooner. There is nothing for an
    # analyst to invoke: `agnes chat <slug>` sends a message, which already
    # builds the sandbox, and a pre-warm an MCP client could call would warm a
    # conversation it is not about to have.
    "/api/chat/sessions/{chat_id}/prepare": (
        "web composer performance hint — asks the engine to build this "
        "conversation's sandbox while the user types; no analyst CLI/MCP "
        "analogue, and nothing observable to mirror"
    ),
    "/api/chat/sessions/{chat_id}/pin": (
        "web chat history-panel affordance — hoists one of the caller's own "
        "conversations into the Pinned group in the rendered list; no analyst "
        "CLI/MCP analogue"
    ),
    "/api/chat/sessions/{chat_id}/model": (
        "web chat composer affordance — holds one of the caller's own "
        "conversations to a model the admin allowed; `agnes chat sessions "
        "model` reaches it, and it has no MCP analogue"
    ),
    "/api/chat/models": (
        "the list behind the web chat composer's model choice; `agnes chat "
        "sessions model <id>` prints it, and it has no MCP analogue"
    ),
    "/api/chat/sessions/{chat_id}/title": (
        "web chat history-panel affordance — renames one of the caller's own "
        "conversations, the same column the Haiku auto-title writes; no "
        "analyst CLI/MCP analogue"
    ),
    # Thumbs on a completed assistant bubble (LLM observability design §3.5) —
    # a web-chat UI affordance keyed on the live turn id the client learns
    # from the WS frames. The admin read side is GET
    # /api/admin/telemetry/feedback with `agnes admin telemetry feedback`; no
    # analyst CLI/MCP analogue — an agent rating its own answers is not a
    # signal.
    "/api/chat/sessions/{chat_id}/feedback": (
        "web-chat UI affordance keyed on the live turn id the client learns "
        "from the WS frames; the admin read side is GET "
        "/api/admin/telemetry/feedback with `agnes admin telemetry feedback`; no "
        "analyst CLI/MCP analogue — an agent rating its own answers is not a "
        "signal"
    ),
    "/api/chat/sessions/{chat_id}/reactions": (
        "web-chat UI affordance: an emoji on one bubble of the caller's own "
        "conversation, keyed on the live turn id the client learns from the WS "
        "frames; the agent reads it as a note on its next turn, so no CLI/MCP "
        "analogue — an agent reacting to its own answers is not a signal"
    ),
    # Self-service session cost (TEAG-28) — the caller's own conversation
    # cost, scoped by ownership, mirroring the admin-only chat-cost route's
    # shape. Reachable via `agnes chat cost <chat_id>`; no MCP analogue by
    # design, same reasoning as the admin llm-cost/chat-cost family above
    # (_EXEMPT further up): a cost readout is a human deciding whether to
    # keep paying for something, not a lever an agent needs mid-task, and an
    # agent already knows its own session id without a tool call to ask for
    # it.
    "/api/chat/sessions/{chat_id}/cost": (
        "self-service session cost (TEAG-28) — the caller's own conversation, "
        "ownership-gated like pin/rename/archive above; reachable via `agnes "
        "chat cost <chat_id>`; no MCP analogue by design, same reasoning as "
        "the admin chat-cost/llm-cost family — a cost readout is for a human "
        "deciding whether continued use is worth it, not a lever an agent "
        "needs mid-task"
    ),
    # The accept signal of the next-actions ↔ corporate-memory loop (spec
    # 2026-09-16 §1.2): a web-chat telemetry ping keyed on the live turn id.
    "/api/chat/sessions/{chat_id}/next-actions/accept": (
        "web-chat telemetry keyed on the live turn id the client learns from "
        "the WS frames; the admin read side is GET /api/admin/telemetry/"
        "next-actions with `agnes admin telemetry next-actions`; an agent "
        "accepting its own suggestions is not a signal"
    ),
    # Chats page (/chats) archive lifecycle. Same class as pin/title: these
    # manage how the WEB inventory presents the caller's own conversations.
    # Archived is the name the plain DELETE's long-standing soft-archive state
    # finally gets (plus the way back); permanent is the actual row+messages
    # delete. Neither has a CLI/MCP analogue — `agnes chat <slug>` streams a
    # session, it does not curate the caller's history inventory.
    "/api/chat/sessions/{chat_id}/archived": (
        "web chats-page affordance — archives/restores one of the caller's "
        "own conversations (the plain DELETE's soft-archive state, named and "
        "reversible); no analyst CLI/MCP analogue"
    ),
    "/api/chat/agents/{agent_ref}/runs/{run_id}": (
        "web helper for the agent panel's Run details — one run as its result card; "
        "`agnes chat conversation-runs` already lists each conversation's runs with the same fields"
    ),
    "/api/chat/agents/{agent_ref}/runs/{run_id}/conversation": (
        "web navigation helper for the agent panel — says which conversation holds a run's card; "
        "`agnes chat conversation-runs` already lists each conversation's runs"
    ),
    "/api/chat/sessions/{chat_id}/permanent": (
        "web chats-page affordance — permanently deletes one of the caller's "
        "own conversations and its messages; no analyst CLI/MCP analogue"
    ),
    # Session-workspace file delivery (#1611) — the browser's way to reach
    # deliverables a chat agent rendered into its session workspace (list /
    # download / save a copy to the Library). Self-scoped to the caller's own
    # session (404, never 403). No analyst CLI/MCP analogue: the CLI runs IN
    # the workspace, so its files are already local, and MCP agents write
    # files rather than fetch them back.
    "/api/chat/sessions/{chat_id}/files": (
        "web chat affordance — lists files in the caller's own session "
        "workspace so the browser can offer downloads; CLI sessions already "
        "have the files locally, no MCP analogue"
    ),
    "/api/chat/sessions/{chat_id}/files/download": (
        "web chat affordance — streams one session-workspace file to the "
        "browser as an attachment; CLI sessions already have the files "
        "locally, no MCP analogue"
    ),
    "/api/chat/sessions/{chat_id}/files/preview": (
        "web chat affordance — describes what the BROWSER should draw for one "
        "session-workspace file (deck slides, document text, or a pointer at "
        "the …/raw viewer); CLI sessions already have the files locally, no "
        "MCP analogue"
    ),
    "/api/chat/sessions/{chat_id}/files/raw": (
        "web chat affordance — streams image/PDF bytes INLINE for the preview "
        "modal to draw; there is no JSON or MCP analogue of a byte stream, and "
        "CLI sessions already have the files locally"
    ),
    "/api/chat/sessions/{chat_id}/files/thumb": (
        "web chat affordance — a downscaled WebP of one session image for the "
        "chat gallery; there is no JSON or MCP analogue of a byte stream, and "
        "CLI sessions already have the files locally"
    ),
    "/api/chat/sessions/{chat_id}/files/deck": (
        "web chat affordance — renders a session-workspace .pptx to per-slide "
        "PNGs (or reports the render's progress) for the deck preview pane; "
        "CLI sessions already have the files locally, no MCP analogue"
    ),
    "/api/chat/sessions/{chat_id}/files/deck/slide": (
        "web chat affordance — streams one rendered slide PNG for the deck "
        "preview pane to draw; there is no JSON or MCP analogue of a byte "
        "stream, and CLI sessions already have the files locally"
    ),
    "/api/chat/sessions/{chat_id}/files/save-artefact": (
        "web chat affordance — saves one session-workspace file as the "
        "caller's private Library artifact (same bridge the chat composer "
        "upload uses); CLI sessions already have the files locally, no MCP "
        "analogue"
    ),
    # Keboola glossary import (2026-07-17 design). `/api/glossary/search`
    # carries the triple-surface contract in _COHORT; list and get-by-id are
    # thin REST reads with no dedicated MCP tool (an agent resolves a term by
    # searching, not by listing or fetching a known id) — `agnes glossary
    # show` covers the get-by-id case for interactive CLI use.
    "/api/glossary": (
        "list-all glossary terms — thin REST read, no MCP analogue (an agent "
        "resolves terminology via glossary_search, not by paging the full "
        "list); no dedicated CLI list command either, mirrors the search-first "
        "access pattern of /api/knowledge/search"
    ),
    # Data apps control-plane REST (2026-07-21 data-apps platform plan,
    # Task 7). `/api/data-apps` (list+create) and `/api/data-apps/{slug}`
    # (show+delete) now carry the triple-surface contract in _COHORT via
    # their GET methods (`data_apps_list`/`data_app_get`) — `create`/`delete`
    # have no MCP analogue but piggy-back on the same path entries, the same
    # shared-path pattern already used for /api/jobs (list+enqueue) and
    # /api/collections/{collection_id} (show+delete-file). `deploy` and
    # `logs` also moved to _COHORT (Task 11: `data_app_deploy`/
    # `data_app_logs`). `stop` has its own path and no MCP tool planned.
    # `secrets`/`readiness` have their own reasons below.
    # git-credential/drafts got their CLI + MCP surfaces in wave 3B Task 8 —
    # see the /api/data-apps/{slug}/drafts* and /git-credential entries in
    # _COHORT above.
    # Wave 3C in-chat preview loop (Task 5) — mints the iframe cookie for the
    # web chat surface; the 4 preview MCP tools (Task 4) are chat-only and
    # have no REST path of their own (see FOUNDATION_TOOL_NAMES), so this is
    # the one new REST route the preview loop adds.
    "/api/data-apps/{slug}/preview-grant": _DATA_APPS_PREVIEW_GRANT_REASON,
    "/api/data-apps/{slug}/ui-commands/{command_id}/result": (
        "the open viewer page reports what the app did with a command; a browser-only relay of the person's own "
        "queue, so no CLI or MCP verb"
    ),
    "/api/broker/data-apps": (
        "broker replay surface for the sandboxed authoring agent; not a "
        "user-facing API — internal sandbox->server route confined to the "
        "/api/data-apps control-plane prefix, ticket-gated (not user auth) "
        "like the other /api/broker/* routes. No analyst CLI/MCP analogue: "
        "the agent calls the real /api/data-apps* endpoints through this "
        "relay, which already carry their own triple-surface contract."
    ),
    "/api/broker/data-apps.git/{slug}/{path}": (
        "git smart-HTTP transport for the sandboxed authoring agent; not a "
        "user-facing API — internal sandbox->server route, ticket-gated (not "
        "user auth) like the other /api/broker/* routes. Its consumer is the "
        "`git` binary inside the sandbox, not a person: a CLI or MCP wrapper "
        "would have nothing to wrap, since the client speaks the git wire "
        "protocol end to end. An analyst on a laptop clones the same repo "
        "directly from /data-apps.git/<slug> with the credential "
        "`agnes app git-credential` / `data_app_git_credential` mints, and "
        "THAT pair carries the triple-surface contract."
    ),
    "/api/broker/git/{host}/{owner}/{repo}/{path}": (
        "git broker for agents (§D of the 2026-09-23 autonomous-coding-agents "
        "design): git smart-HTTP from an agent's sandbox to GitHub with the "
        "agent's own credential injected server-side; ticket-gated (`git`, "
        "not user auth) like the other /api/broker/* routes. Its "
        "consumer is the `git` binary inside the sandbox — a CLI or MCP wrapper "
        "would have nothing to wrap. The credential it relays is managed via "
        "/api/v1/agents/{agent_id}/credentials + `agnes agent credential`, "
        "which carry the triple-surface contract (MCP exempt by design)."
    ),
    "/api/broker/knowledge-repository/{path}": (
        "sandbox repository route (scout_runtime): git smart-HTTP from a sandbox of an agent the person owns "
        "to that person's own Personal Knowledge Repository, served in-process with no credential in the "
        "sandbox; ticket-gated like the other /api/broker/* routes. Its consumer is the `git` binary inside "
        "the sandbox. On a laptop the same repository is /knowledge-repository.git, cloned with the person's "
        "own token, and `agnes knowledge-repo` carries the triple-surface contract."
    ),
    "/api/broker/knowledge-repository/lease": (
        "the sandbox's view of the Repository Writer Lease the server holds for its run or conversation; "
        "ticket-gated, never returns a token. The person's own lease is /api/me/knowledge-repository/lease "
        "with `agnes knowledge-repo lease` and the knowledge_repository_lease MCP tool."
    ),
    # reap-idle is a scheduler-triggered admin maintenance op (Task 9) —
    # mirrors the run-knowledge-digests/run-corporate-memory exemptions
    # regardless of the CLI/MCP question above; no analyst CLI/MCP analogue.
    "/api/data-apps/reap-idle": (
        "scheduler-driven idle-app reaper trigger (data-apps platform Task 9) — "
        "admin/scheduler maintenance op, mirrors the run-knowledge-digests / "
        "run-corporate-memory exemptions; no analyst CLI/MCP analogue"
    ),
    # compact-tables (task G) — same exemption class as reap-idle immediately
    # above: a scheduler-triggered admin maintenance op over every declared
    # app-owned table, not an analyst query surface.
    "/api/data-apps/purge-trash": (
        "scheduler-driven daily cleanup of apps that stayed in trash past data_apps.trash_retention_days — "
        "admin/scheduler maintenance op, mirrors the reap-idle exemption; admins reach the same cleanup "
        "through `agnes admin apps gc --trash`"
    ),
    "/api/data-apps/rotate-credentials": (
        "scheduler-driven hosted-app credential rotation sweep — "
        "admin/scheduler maintenance op, mirrors the run-knowledge-digests / "
        "run-corporate-memory exemptions; no analyst CLI/MCP analogue"
    ),
    "/api/data-apps/compact-tables": (
        "scheduler-driven app-owned-tables compaction sweep (data-apps platform Task G) — "
        "admin/scheduler maintenance op, mirrors the run-knowledge-digests / "
        "run-corporate-memory exemptions; no analyst CLI/MCP analogue"
    ),
    "/api/admin/semantic-auto-draft-sweep": (
        "scheduler-driven semantic-layer auto-draft sweep trigger "
        "(semantic-phase5 wave 2) — admin/scheduler maintenance op, mirrors "
        "the run-semantic-sources-refresh / run-audit-prune "
        "exemptions; no analyst CLI/MCP analogue"
    ),
    # Build order step 4 (write path). Unlike the read routes (which live
    # in _COHORT with their CLI/MCP halves), this IS a permanent
    # exemption: the producer contract (ingest,
    # corrections CRUD/export) is scheduler-token-or-admin surface, not an
    # analyst command — spec §12's REST/CLI/MCP table covers only
    # search/neighbors/claims, and ingest/corrections never appear there.
    # Mirrors the run-knowledge-digests / run-corporate-memory / reap-idle
    # exemptions above: a producer/admin maintenance op, no analyst CLI/MCP
    # analogue by design.
    "/api/graph/ingest": (
        "fact graph producer contract (spec §7.2) — scheduler-token-or-admin "
        "ingest endpoint, not an analyst command; no CLI/MCP analogue"
    ),
    "/api/graph/corrections/{subject_kind}/{subject_id}": (
        "admin correction management (spec §4) — PUT/DELETE, no analyst CLI/MCP analogue"
    ),
    "/api/graph/corrections": (
        "producer corrections export (spec §7.4) — scheduler-token-or-admin, no analyst CLI/MCP analogue"
    ),
    "/api/graph/ingest-runs": (
        "persisted ingest run reports (spec §7.2/§13.2) — admin-only, feeds the "
        "/admin/data-sources source card, not an analyst query surface; no CLI/MCP analogue"
    ),
    # F3 (audit-full-coverage plan, Task 9). Batch ingestion endpoint the
    # `agnes push` command calls internally to upload the offline-query
    # audit spool — mirrors the grandfathered /api/upload/sessions and
    # /api/upload/local-md endpoints (no standalone `agnes upload …`
    # subcommand, no MCP analogue: there is nothing for an agent or an
    # analyst to invoke here directly, it's a delivery mechanism for
    # events the CLI already produced as a side effect of `agnes
    # query`/`agnes explore` running locally).
    "/api/upload/audit-events": (
        "client-reported CLI audit event batch upload (F3, audit-full-coverage "
        "plan) — internal to `agnes push`, mirrors the grandfathered "
        "/api/upload/sessions and /api/upload/local-md endpoints; no standalone "
        "CLI subcommand or MCP analogue"
    ),
    "/api/upload/private-sessions/{session_id}": (
        "marks the caller's own Claude Code or Codex session private and erases the content "
        "from its stored telemetry — called by `agnes mark-private` and `agnes push` (client-side delivery "
        "mechanism, like /api/upload/sessions/{filename}); no standalone CLI subcommand or MCP analogue"
    ),
    "/api/upload/restricted-sessions/{session_id}": (
        "restricts or releases the caller's own analyst session or a chat they take part in so only its "
        "participants and a super admin can read it; reached by `agnes restrict-session` (`--chat` for a chat) "
        "and the activity page, no MCP tool: an owner's act on their own content, not an agent read"
    ),
    "/api/upload/sessions/{filename}": (
        "removes the caller's own uploaded session transcript — called by "
        "`agnes mark-private` and `agnes push` (client-side delivery mechanism, like "
        "/api/upload/sessions); no standalone CLI subcommand or MCP analogue"
    ),
    # Wave 2, Task 3. System-to-system only: apps-runner holds the Docker
    # socket but no database access, so this is its ONLY path to an audit_log
    # row. Authenticated by the shared X-Runner-Token, never a user session —
    # a human or an agent calling it AS THEMSELVES has nothing to report and
    # no credential that would work, so a CLI subcommand or MCP tool would be
    # a surface with no caller. Same class as the webhook/OAuth-callback
    # carve-outs above.
    "/api/data-apps/runner-events": (
        "apps-runner container-lifecycle event report (wave 2, audit-coverage "
        "plan) — system-to-system, X-Runner-Token authenticated; no user-facing "
        "CLI subcommand or MCP analogue"
    ),
    "/api/issues/{issue_id}/screenshot": _ISSUE_SCREENSHOT_REASON,
    "/api/issues/{issue_id}/attachments/{attachment_id}": _ISSUE_ATTACHMENT_REASON,
    "/api/issues/{issue_id}/comments/{comment_id}/uploads": _ISSUE_UPLOAD_REASON,
    "/api/issues/{issue_id}/uploads/{upload_id}": _ISSUE_UPLOAD_REASON,
    # Conversation corpus export (design 2026-09-08 §3.12) — CLI-covered
    # (`agnes admin conversations export`), MCP-exempt by design: it is a
    # bulk, admin-only pull of OTHER users' full conversation content (every
    # message, every tool call, feedback, memory writes) meant to leave the
    # instance via a deliberate admin action under the content-export
    # policy, not a tool a live chat/agent-api turn could reach for on its
    # own — a different risk than an admin's own scoped queries.
    "/api/admin/conversations/corpus": (
        "the evaluation-corpus pull (design 2026-09-08 §3.12) — CLI-covered "
        "(`agnes admin conversations export`); no MCP tool by design — handing "
        "a live agent a tool that reads back the whole corpus (other users' "
        "conversations, tool call bodies) under the content-export policy is a "
        "bulk admin export, not an agent-facing query"
    ),
    # Artifacts: every web-UI action is on CLI and MCP too (wave 3, item 3)
    # and sits in _COHORT above. What stays here is not an action a user
    # takes: the compare modal's frame credential and link resolution.
    "/api/users/summary": (
        "browser-only admin UI support for the /admin/users page's headline strip "
        "(total accounts, allowed sign-in domains, Google-synced group count): the "
        "same three numbers the page used to render server-side. Each is already "
        "reachable on the other surfaces through `agnes admin list-users`, the "
        "instance config and the group listing, so a CLI or MCP wrapper would only "
        "restate them"
    ),
    "/api/chat/sessions/{chat_id}/open-in-full-chat": (
        "legacy-only UI helper: copies an `artifact-companion` conversation (the retired "
        "Ask Agnes page's chat; no new one is created) into a new full-policy chat "
        "session and answers the `/chat` URL to open. A companion only ever existed on "
        "the interactive web surface, so a CLI or MCP caller never holds one to copy; "
        "the full chat itself is what `agnes chat` and the MCP session tools already reach"
    ),
    "/api/artifacts/{artifact_id}/comment-images": (
        "web comment composers only: a person pastes, drops or picks an image while writing a comment, and the "
        "browser streams the raw bytes. A CLI or MCP caller writes the comment text through artifact comment / "
        "artifact_comment; image upload from those surfaces is out of scope (TEAG-1935)"
    ),
    "/api/artifacts/{artifact_id}/comments/{thread_id}/reactions": (
        "web comment panel only: a Reaction is a person's own one-click signal on someone else's comment, and an "
        "agent or a script acting for that person must not cast it in their name, so the service refuses agent "
        "principals. The counts and names are read through artifact comments --json / artifact_comments and "
        "artifact_comment_get, which carry `reactions` on every thread and reply"
    ),
    "/api/artifacts/{artifact_id}/comments/{thread_id}/images/{sha256}": (
        "web comment views only: a browser image request for an image shown inside a comment, which an agent or "
        "script has no use for; the comment text itself, with its `agnes-asset:` marker, is what artifact comment "
        "show / artifact_comment_get return"
    ),
    "/api/artifacts/{artifact_id}/assets/{sha256}/preview": (
        "web editor only: streams a stored asset to the editor's own page so a pasted image shows before it is "
        "published, a browser image request an agent or script has no use for. Their reading path is "
        "artifact asset show / artifact_asset_get, which answers the metadata and the `agnes-asset:` marker"
    ),
    "/api/artifacts/{artifact_id}/data-status": (
        "artifact viewer chrome state: freshness, refusals and holds of the version the viewer shows, read by the "
        "viewer's own bar for the person in their browser session. Scripts and agents read the same state from "
        "GET /api/artifacts/{id}/live-data-status (artifact data-status / artifact_data_status)"
    ),
    "/api/artifacts/{artifact_id}/data-progress": (
        "polling for the artifact viewer's progress line while the reader's own fetch run is under way; it answers "
        "only a person in their own browser session, so there is nothing for a CLI or MCP tool to wrap"
    ),
    "/api/artifacts/{artifact_id}/presence": (
        "live cursors are for interactive readers only: the roster answers only a person in their own browser "
        "session, and agents never take part in presence"
    ),
    "/api/me/artifact-live-cursors": (
        "consent to being shown to other readers is given by the person in a browser, never by a tool (ART-6): "
        "personal access tokens and agents are refused"
    ),
    "/api/me/prepared-numbers": (
        "consent to prepared numbers is given and listed only by the reader in their own browser session, never "
        "by a tool: personal access tokens and agents are refused, and an agent may neither consent nor read them"
    ),
    "/api/me/prepared-numbers/{artifact_id}": (
        "consent to prepared numbers is given only by the reader in their own browser session, never by a tool: "
        "personal access tokens and agents are refused, and an agent may neither consent nor read them"
    ),
    "/api/artifacts/{artifact_id}/embed-codes": (
        "UI-only helper for the compare modal's side-by-side frames and the chat's "
        "docked artifact frame (`purpose=ask`): mints single-use codes the reader host "
        "redeems instead of its session cookie, which a cross-site frame never carries. "
        "Refused to agent principals by design; a CLI or MCP caller reads a version "
        "through artifact show / the reader host with its own credentials, so there is "
        "nothing to wrap"
    ),
    "/api/artifacts/working-copies": (
        "web editor only: a private working copy is a browser draft saved as the person types, "
        "lists, starts and reopens the drafts of the editor. Agents and scripts publish a new version with artifact_update, which already takes the "
        "Markdown and a base version, so there is nothing for a CLI or MCP tool to wrap"
    ),
    "/api/artifacts/working-copies/{working_copy_id}": (
        "web editor only: a private working copy is a browser draft saved as the person types, "
        "reads, autosaves with a revision check and deletes one draft. Agents and scripts publish a new version with artifact_update, which already takes the "
        "Markdown and a base version, so there is nothing for a CLI or MCP tool to wrap"
    ),
    "/api/artifacts/working-copies/{working_copy_id}/publish": (
        "web editor only: a private working copy is a browser draft saved as the person types, "
        "publishes one saved revision of that draft, retry-safe through a publish token. Agents and scripts publish a new version with artifact_update, which already takes the "
        "Markdown and a base version, so there is nothing for a CLI or MCP tool to wrap"
    ),
    "/api/artifacts/working-copies/{working_copy_id}/rebase": (
        "web editor only: a private working copy is a browser draft saved as the person types, "
        "moves one draft onto the artifact's newest version when a newer one was published meanwhile, optionally replacing its text, "
        "so the editor's conflict choices can publish it on top. Agents and scripts publish a new version with artifact_update, which already takes the "
        "Markdown and a base version, so there is nothing for a CLI or MCP tool to wrap"
    ),
    "/api/artifacts/working-copies/{working_copy_id}/assist": (
        "web editor only: a private working copy is a browser draft saved as the person types, "
        "asks the editor assistant for a proposal for the text selected in that draft, which the person accepts or rejects in the editor. "
        "Agents and scripts write the text themselves and publish it with artifact_update, so there is nothing for a CLI or MCP tool to wrap"
    ),
    "/api/artifacts/working-copies/{working_copy_id}/assist/slides": (
        "web editor only: a private working copy is a browser draft saved as the person types, "
        "asks the editor assistant where the open document should be split into slides, which the person accepts or rejects in the editor. "
        "Agents and scripts write the Markdown themselves and publish it with artifact_update, so there is nothing for a CLI or MCP tool to wrap"
    ),
    "/api/artifacts/working-copies/{working_copy_id}/assist/summary": (
        "web editor only: a private working copy is a browser draft saved as the person types, "
        "asks the editor assistant for a short summary to put at the top of the open document, which the person accepts or rejects in the editor. "
        "Agents and scripts write the Markdown themselves and publish it with artifact_update, so there is nothing for a CLI or MCP tool to wrap"
    ),
    "/api/artifacts/working-copies/{working_copy_id}/assist/diagram": (
        "web editor only: a private working copy is a browser draft saved as the person types, "
        "asks the editor assistant to draw a diagram to insert into the open document, which the person accepts or rejects in the editor. "
        "Agents and scripts write the Markdown themselves and publish it with artifact_update, so there is nothing for a CLI or MCP tool to wrap"
    ),
    "/api/artifacts/working-copies/{working_copy_id}/assist/message": (
        "web editor only: a private working copy is a browser draft saved as the person types, "
        "sends what the person typed in the composer and lets the editor assistant answer, rewrite the selection, add text or draw, which the person accepts or rejects in the editor. "
        "Agents and scripts write the Markdown themselves and publish it with artifact_update, so there is nothing for a CLI or MCP tool to wrap"
    ),
    "/api/artifacts/working-copies/{working_copy_id}/assist/chat": (
        "web editor only: a private working copy is a browser draft saved as the person types, "
        "the assistant conversation saved with it is read when the editor opens and erased by New conversation, which only the editor panel does. "
        "Agents and scripts have no conversation panel, so there is nothing for a CLI or MCP tool to wrap"
    ),
    "/api/artifacts/working-copies/{working_copy_id}/assist/{turn_id}/outcome": (
        "web editor only: a private working copy is a browser draft saved as the person types, "
        "the editor reports whether the person accepted or rejected an assistant proposal, which only the browser knows. "
        "Agents and scripts have no proposal to accept, so there is nothing for a CLI or MCP tool to wrap"
    ),
    "/api/artifacts/working-copies/{working_copy_id}/preview-code": (
        "web editor only: a private working copy is a browser draft saved as the person types, "
        "mints the single-use code that lets the reader host render one saved revision in the editor's preview frame. Agents and scripts publish a new version with artifact_update, which already takes the "
        "Markdown and a base version, so there is nothing for a CLI or MCP tool to wrap"
    ),
    "/api/artifacts/by-share/{share_id}": (
        "link resolution, not a feature of its own: every `agnes artifact ...` command and every "
        "single-artifact `artifact_*` MCP tool calls it to turn a reader link or share id into the "
        "artifact id (src/artifacts/refs.py) -- there is nothing for a human to run on it directly"
    ),
    "/api/artifacts/by-code/{words}": (
        "link resolution, not a feature of its own: src/artifacts/refs.py calls it to turn a readable link "
        "(`https://<main host>/a/<words>`) into the artifact id for every `agnes artifact ...` command and "
        "single-artifact `artifact_*` MCP tool -- there is nothing for a human to run on it directly"
    ),
    # The chat/Library "Publish" actions reuse artifact_create's shape
    # once it exists (spec §15) but the file-selection step itself is a
    # web/CLI affordance, not a distinct agent-facing tool.
    "/api/chat/sessions/{chat_id}/files/publish": (
        "the chat Files panel's Publish action; artifact_create (Task 10 MCP) covers "
        "publishing new content directly, this convenience endpoint (source = an existing "
        "session file) is web-only"
    ),
    "/api/collections/{collection_id}/files/{file_id}/publish": (
        "the Library file detail page's Publish action; same reasoning as the chat publish endpoint above"
    ),
    # Per-user session status stream (2026-09-16). The ticket exists solely to
    # open the browser's live status socket (WS /api/chat/status/stream) — the
    # feed behind the rail's per-row status dots and browser notifications.
    # Structurally the same kind of route as the grandfathered per-session
    # ticket (POST /api/chat/sessions/{chat_id}/ticket): an ephemeral,
    # one-shot, 60 s credential for a socket only a page keeps open. No
    # terminal client holds a status socket, so there is no CLI verb, and an
    # agent's view of "what are my conversations doing" is already the
    # `status` field on GET /api/chat/sessions, so no MCP tool either.
    "/api/chat/sessions/{chat_id}/status": (
        "polled by the web page that reloaded mid-answer and has no live socket yet, "
        "to keep its running indicator honest; a terminal client holds a stream or "
        "reads the transcript, and an agent sees the same fact as `status` on "
        "GET /api/chat/sessions, so no CLI verb or MCP tool"
    ),
    "/api/chat/sessions/{chat_id}/follow-up": (
        "the web Ask bar's Tab-accepted placeholder for a conversation under a data app; a "
        "terminal client or agent writes its own next message, so no CLI verb or MCP tool"
    ),
    "/api/chat/sessions/{chat_id}/turns/cancel": (
        "the web page's Stop button for a conversation that may have no live "
        "socket; reachable via `agnes chat stop <chat_id>`; no MCP tool by "
        "design — it stops a turn a person is watching in an interactive "
        "surface, and an agent has no use for stopping a human's chat turn"
    ),
    "/api/chat/status/ticket": (
        "one-shot 60 s ticket that only opens the browser's per-user status "
        "WebSocket (WS /api/chat/status/stream); same kind of route as the "
        "grandfathered POST /api/chat/sessions/{chat_id}/ticket. No terminal "
        "client keeps a status socket open (no CLI), and the same facts are "
        "already on GET /api/chat/sessions as `status` (no MCP tool)"
    ),
    # The product changelog (issue: CLI self-upgrade surfacing "what's new").
    # CLI-reachable via `agnes changelog` — a human-awareness command, read
    # after a self-upgrade to see what changed. Deliberately no MCP tool:
    # there is no agent task this serves (an agent does not act on "what's
    # new in the product"), and it would duplicate the standing `exempt:
    # static` posture of the sibling web page (`GET /whats-new`) this
    # endpoint mirrors — a static, bundled document, not user data.
    "/api/whats-new": (
        "CLI-reachable via `agnes changelog`; no MCP tool by design — a "
        "human-awareness surface (self-upgrade's 'what changed'), not an "
        "agent task, mirroring the exempt `GET /whats-new` web page it reads "
        "the same parse as"
    ),
    "/api/agnes-features": (
        "web-page-only read backing the /features overview: bundled product "
        "content a person reads, with per-caller availability of each "
        "capability; not an agent task, so no MCP tool, and no CLI analogue "
        "(the CLI reads the formal changelog with `agnes changelog`)"
    ),
    "/api/agnes-features/news": (
        "web-page-only read backing the /features/whats-new timeline: the "
        "reviewed edition of business news a person filters by period and "
        "theme, a human-awareness surface like `/api/whats-new` but not the "
        "release changelog, so no `agnes changelog` flag and no MCP tool"
    ),
    "/api/agnes-features/{slug}": (
        "web-page-only read backing /features/<page>: one bundled product "
        "article as typed blocks for the React renderer; the chat agent "
        "answers 'how do I...?' from `/documentation`, which these articles "
        "deliberately do not feed, so no CLI command or MCP tool"
    ),
    "/api/news": (
        "web-page-only read backing the /news SPA migration (#3132): the "
        "admin-authored announcement a person reads, not an agent task, so "
        "no MCP tool; no CLI analogue, as with the sibling `GET /news` page"
    ),
    "/api/catalog/tables/{table_id}": (
        "web-page-only detail read backing the /catalog/t/{id} SPA migration "
        "(#3132) — coarser catalog access is already reachable via "
        "`agnes catalog` / `catalog_tables` and `agnes schema`; this is the "
        "one page's own hydrated projection (columns, parent packages, "
        "pairs-well-with), not an independent scriptable surface"
    ),
    "/api/data-packages/{slug}/detail": (
        "web-page-only detail read backing the /catalog/p/{slug} SPA "
        "migration (#3132) — a richer typed sibling of the grandfathered "
        "GET /api/data-packages/{slug}; CLI/MCP already reach package "
        "membership via `agnes stack` and the store/library tools, so this "
        "one page's own hydrated projection needs no separate CLI/MCP path"
    ),
    "/api/recipes/{slug}/detail": (
        "web-page-only detail read backing the /catalog/r/{slug} SPA "
        "migration (#3132) — a richer typed sibling of the grandfathered "
        "GET /api/recipes/{slug}; recipe discovery is already reachable via "
        "the MCP library/catalog search tool, so this one page's own "
        "hydrated projection (related tables resolved to id+name) needs no "
        "separate CLI/MCP path"
    ),
    "/api/directory/me/capabilities/{capability_id}": (
        "a holder edits, accepts or retires their own Capability on their card or with `agnes capabilities update|retire`; "
        "no MCP write, so an agent never changes what its person is said to be able to do (spec 2026-11-06 §3.1 P2)"
    ),
    "/api/v1/capability-evidence/{evidence_key}": (
        "the Inbox card reads and declines it, and `agnes capabilities evidence|decline`; declining is the "
        "receiver's own answer and has no MCP tool so an agent never answers it for them"
    ),
    "/api/v1/capability-evidence/{evidence_key}/decline": (
        "the Inbox card reads and declines it, and `agnes capabilities evidence|decline`; declining is the "
        "receiver's own answer and has no MCP tool so an agent never answers it for them"
    ),
    "/api/admin/computers": (
        "admin read of every person's computer record for the Admin page, behind the `computers` switch; "
        "no CLI or MCP analogue: it is an admin oversight view, not something an agent or an analyst acts on"
    ),
    "/api/v1/computers": (
        "owner computer lifecycle behind the `computers` switch; the CLI is `agnes computer list`. No MCP tool by design: the a"
        "gent already works inside its computer, and starting, resetting or removing the machine it runs on, or browsing it, stays the owner's action"
    ),
    "/api/v1/computers/{computer_id}": (
        "owner computer lifecycle behind the `computers` switch; the CLI is `agnes computer show`. No MCP tool by design: the a"
        "gent already works inside its computer, and starting, resetting or removing the machine it runs on, or browsing it, stays the owner's action"
    ),
    "/api/v1/computers/{computer_id}/agents": (
        "owner computer lifecycle behind the `computers` switch; the CLI is `agnes computer assign`. No MCP tool by design: the"
        " agent already works inside its computer, and starting, resetting or removing the machine it runs on, or browsing it, stays the owner's action"
    ),
    "/api/v1/computers/{computer_id}/take-control": (
        "Take control behind the `computer_browser` switch, owner only and a person's own action; the CLI is `agnes "
        "computer take-control`. No MCP tool by design: an agent never takes its owner's screen"
    ),
    "/api/v1/computers/{computer_id}/hold": (
        "the hold state behind the `computer_browser` switch, read by the agent's runner before each browser tool and "
        "shown by `agnes computer show` as part of the Computer; no MCP tool, the runner reads it itself"
    ),
    "/api/v1/computers/{computer_id}/hand-back": (
        "Hand back behind the `computer_browser` switch, a person's own action; the CLI is `agnes computer hand-back`. "
        "No MCP tool by design: an agent never hands its owner's screen back to itself"
    ),
    "/api/v1/computers/{computer_id}/sites": (
        "owner setting behind the `computer_browser` switch; the CLI is `agnes computer sites`. No MCP tool by design: "
        "an agent must never widen the sites its own browser may open, so the list stays the owner's action"
    ),
    "/api/v1/computers/{computer_id}/logins": (
        "owner saved logins, behind the `computer_browser` switch; the CLI is `agnes computer logins`. No MCP tool by design: a secret write is never MCP-exposed (`.claude/rules/api-auth-audit.md` rule 5), and an agent asks for a fill with `computer_fill_login` and never manages or reads the saved logins"
    ),
    "/api/v1/computers/{computer_id}/logins/check": (
        "owner saved logins, behind the `computer_browser` switch; the CLI is `agnes computer logins --check`. No MCP tool by design: a secret write is never MCP-exposed (`.claude/rules/api-auth-audit.md` rule 5), and an agent asks for a fill with `computer_fill_login` and never manages or reads the saved logins"
    ),
    "/api/v1/computers/{computer_id}/logins/{login_id}": (
        "owner saved logins, behind the `computer_browser` switch; the CLI is `agnes computer login remove`. No MCP tool by design: a secret write is never MCP-exposed (`.claude/rules/api-auth-audit.md` rule 5), and an agent asks for a fill with `computer_fill_login` and never manages or reads the saved logins"
    ),
    "/api/v1/computers/{computer_id}/logins/extension/poll": (
        "system-to-system: only the saved-logins filler inside a computer's browser calls it, with the computer's own "
        "credential, to wait for a fill request; no CLI command or MCP tool may reach it"
    ),
    "/api/v1/computers/{computer_id}/logins/extension/redeem": (
        "system-to-system: only the saved-logins filler inside a computer's browser calls it, with the computer's own "
        "credential and a signed single-use grant; it answers a saved login's values, so no CLI command or MCP tool "
        "may reach it. Agents fill through `computer_fill_login`"
    ),
    "/api/v1/computers/{computer_id}/logins/extension/result": (
        "system-to-system: only the saved-logins filler inside a computer's browser calls it, with the computer's own "
        "credential, to say how a fill ended; no CLI command or MCP tool may reach it"
    ),
    "/api/v1/computers/{computer_id}/snapshots": (
        "snapshots of a computer behind the `computers` switch, a person's own action on their own computer; the CLI is `agnes computer snapshot list|take`. No MCP tool by design: taking and restoring a snapshot are the owner's own actions, and an agent must not roll back the machine it runs on"
    ),
    "/api/v1/computers/{computer_id}/snapshots/{name}/restore": (
        "snapshots of a computer behind the `computers` switch, a person's own action on their own computer; the CLI is `agnes computer snapshot restore`. No MCP tool by design: taking and restoring a snapshot are the owner's own actions, and an agent must not roll back the machine it runs on"
    ),
    "/api/v1/computers/{computer_id}/teach": (
        "teaching a task behind the `computer_browser` switch, a person's own action on their own screen; the CLI is `agnes computer teach list`. "
        "No MCP tool by design: it records the owner's hands while they hold the screen, and an agent must not start, stop or publish a recording of them"
    ),
    "/api/v1/computers/{computer_id}/teach/start": (
        "teaching a task behind the `computer_browser` switch, a person's own action on their own screen; the CLI is `agnes computer teach start`. "
        "No MCP tool by design: it records the owner's hands while they hold the screen, and an agent must not start, stop or publish a recording of them"
    ),
    "/api/v1/computers/{computer_id}/teach/stop": (
        "teaching a task behind the `computer_browser` switch, a person's own action on their own screen; the CLI is `agnes computer teach stop`. "
        "No MCP tool by design: it records the owner's hands while they hold the screen, and an agent must not start, stop or publish a recording of them"
    ),
    "/api/v1/computers/{computer_id}/teach/{recording_id}": (
        "teaching a task behind the `computer_browser` switch, a person's own action on their own screen; the CLI is `agnes computer teach list <computer> <recording>`. "
        "No MCP tool by design: it records the owner's hands while they hold the screen, and an agent must not start, stop or publish a recording of them"
    ),
    "/api/v1/computers/{computer_id}/teach/{recording_id}/test": (
        "teaching a task behind the `computer_browser` switch, a person's own action on their own screen; the CLI is `agnes computer teach test`. "
        "No MCP tool by design: it records the owner's hands while they hold the screen, and an agent must not start, stop or publish a recording of them"
    ),
    "/api/v1/computers/{computer_id}/teach/extension/poll": (
        "system-to-system: only the recorder inside a computer's browser calls it, with the computer's own "
        "credential, to wait for a recording change or a test step; no CLI command or MCP tool may reach it"
    ),
    "/api/v1/computers/{computer_id}/teach/extension/steps": (
        "system-to-system: only the recorder inside a computer's browser calls it, with the computer's own "
        "credential, to send recorded steps; no CLI command or MCP tool may reach it"
    ),
    "/api/v1/computers/{computer_id}/teach/extension/result": (
        "system-to-system: only the recorder inside a computer's browser calls it, with the computer's own "
        "credential, to say how a test step ended; no CLI command or MCP tool may reach it"
    ),
    "/api/v1/computers/{computer_id}/login-store": (
        "the owner's login store behind the `computer_browser` switch, a person's own action on their own computer; "
        "the CLI is `agnes computer login-store`. No MCP tool by design: an agent never receives the store, and "
        "listing or clearing it stays the owner's action"
    ),
    "/api/v1/computers/{computer_id}/login-store/capture": (
        "system-to-system: only the helper in the owner's browser inside a computer calls it, with the computer's "
        "own credential, to send the sign-ins captured at a hand back; no CLI command or MCP tool may reach it"
    ),
    "/api/v1/computers/{computer_id}/login-store/extension/poll": (
        "system-to-system: only the helper in the owner's browser inside a computer calls it, with the computer's "
        "own credential, to wait for a capture request; no CLI command or MCP tool may reach it"
    ),
    "/api/v1/computers/{computer_id}/login-store/extension/values": (
        "system-to-system: only the helper in an agent's browser profile inside a computer calls it, with the "
        "computer's own credential, to receive the login store; no CLI command or MCP tool may reach it"
    ),
    "/api/v1/computers/{computer_id}/files": (
        "owner computer lifecycle behind the `computers` switch; the CLI is `agnes computer files`. No MCP tool by design: the "
        "agent already works inside its computer, and starting, resetting or removing the machine it runs on, or browsing it, stays the owner's action"
    ),
    "/api/v1/computers/{computer_id}/hibernate": (
        "owner computer lifecycle behind the `computers` switch; the CLI is `agnes computer hibernate`. No MCP tool by design: "
        "the agent already works inside its computer, and starting, resetting or removing the machine it runs on, or browsing it, stays the owner's action"
    ),
    "/api/v1/computers/{computer_id}/reset": (
        "owner computer lifecycle behind the `computers` switch; the CLI is `agnes computer reset`. No MCP tool by design: the "
        "agent already works inside its computer, and starting, resetting or removing the machine it runs on, or browsing it, stays the owner's action"
    ),
    "/api/v1/computers/{computer_id}/services": (
        "owner computer lifecycle behind the `computers` switch; the CLI is `agnes computer services`. No MCP tool by design: t"
        "he agent already works inside its computer, and starting, resetting or removing the machine it runs on, or browsing it, stays the owner's action"
    ),
    "/api/v1/computers/{computer_id}/services/{container}/stop": (
        "owner computer lifecycle behind the `computers` switch; the CLI is `agnes computer services`. No MCP tool by design: t"
        "he agent already works inside its computer, and starting, resetting or removing the machine it runs on, or browsing it, stays the owner's action"
    ),
    "/api/v1/computers/{computer_id}/start": (
        "owner computer lifecycle behind the `computers` switch; the CLI is `agnes computer start`. No MCP tool by design: the "
        "agent already works inside its computer, and starting, resetting or removing the machine it runs on, or browsing it, stays the owner's action"
    ),
    "/api/artifacts/{artifact_id}/sheet/changes": (
        "the Sheet editor's 3-second poll for engine diffs, with `agnes artifact sheet changes`; opaque engine "
        "bytes an agent cannot use, so no MCP tool (an agent reads cells with artifact_sheet_read)"
    ),
    "/api/artifacts/{artifact_id}/sheet/workbook": (
        "binary workbook download (engine bytes or xlsx) for the editor and `agnes artifact sheet export`; "
        "no MCP tool, an agent reads cells with artifact_sheet_read"
    ),
    "/api/artifacts/{artifact_id}/sheet/import": (
        "multipart xlsx upload that replaces the draft, from the editor and `agnes artifact sheet import`; "
        "binary file upload, no MCP tool"
    ),
    "/api/artifacts/{artifact_id}/sheet/reset": (
        "a person with manage access drops every editor's unpublished edits, from the editor and "
        "`agnes artifact sheet reset`; agents are refused, so no MCP tool"
    ),
    "/api/artifacts/{artifact_id}/sheet/rebase": (
        "recovery after base_not_head, from the editor and `agnes artifact sheet rebase`; the publish tool "
        "tells the agent to hand it to the person, so no MCP tool"
    ),
    "/api/admin/brain-score/summary": (
        "Brain Score authoring: the Brain menu line; the CLI shows the same score in `agnes brain-score sets "
        "list`. No MCP tool: authoring and persona choice stay with people (spec §7)."
    ),
    "/api/admin/brain-score/sets/{set_id}": (
        "Brain Score authoring; CLI surface `agnes brain-score sets show` and `agnes brain-score sets rename`. No"
        " MCP tool: authoring and persona choice stay with people (spec §7). The read-only list is "
        "the MCP tool brain_score_sets_list."
    ),
    "/api/admin/brain-score/sets/{set_id}/story": (
        "Brain Score authoring; CLI surface `agnes brain-score story show|set|remove`. No MCP tool: authoring and "
        "persona choice stay with people (spec §7)."
    ),
    "/api/admin/brain-score/runs/{run_id}/test-data": (
        "Deleting a run's hidden test data is an admin cleanup action; CLI surface `agnes brain-score runs "
        "purge-test-data`. No MCP tool: an agent never curates test runs."
    ),
    "/api/admin/brain-score/sets/{set_id}/archive": (
        "Brain Score authoring; CLI surface `agnes brain-score sets archive`. No MCP tool: authoring and persona "
        "choice stay with people (spec §7)."
    ),
    "/api/admin/brain-score/sets/{set_id}/unarchive": (
        "Brain Score authoring; CLI surface `agnes brain-score sets unarchive`. No MCP tool: authoring and "
        "persona choice stay with people (spec §7)."
    ),
    "/api/admin/brain-score/sets/{set_id}/pin": (
        "Brain Score authoring; CLI surface `agnes brain-score sets pin`. No MCP tool: authoring and persona "
        "choice stay with people (spec §7)."
    ),
    "/api/admin/brain-score/sets/{set_id}/questions": (
        "Brain Score authoring; CLI surface `agnes brain-score questions add`. No MCP tool: authoring and persona"
        " choice stay with people (spec §7)."
    ),
    "/api/admin/brain-score/sets/{set_id}/questions/reorder": (
        "Brain Score authoring; CLI surface `agnes brain-score questions reorder`. No MCP tool: authoring and "
        "persona choice stay with people (spec §7)."
    ),
    "/api/admin/brain-score/questions/{question_id}": (
        "Brain Score authoring; CLI surface `agnes brain-score questions edit` and `agnes brain-score questions "
        "remove`. No MCP tool: authoring and persona choice stay with people (spec §7)."
    ),
    "/api/admin/brain-score/sets/{set_id}/personas": (
        "Brain Score authoring; CLI surface `agnes brain-score personas add`. No MCP tool: authoring and persona "
        "choice stay with people (spec §7)."
    ),
    "/api/admin/brain-score/personas/{persona_id}": (
        "Brain Score authoring; CLI surface `agnes brain-score personas remove`. No MCP tool: authoring and "
        "persona choice stay with people (spec §7)."
    ),
    "/api/admin/brain-score/people": (
        "Brain Score authoring: the web persona picker; the CLI `agnes brain-score personas add` takes an email "
        "or id. No MCP tool: authoring and persona choice stay with people (spec §7)."
    ),
    "/api/admin/brain-score/definitions": (
        "Brain Score authoring: the Should use picker; the CLI resolves `agnes brain-score questions add "
        "--should-use` through it. No MCP tool: authoring and persona choice stay with people (spec §7)."
    ),
    "/api/admin/brain-score/sets/{set_id}/runs": (
        "POST starts a paid run as other people; CLI `agnes brain-score run`; no MCP tool under the "
        "spending-authority exemption (CONTRIBUTING.md → API coverage). GET: CLI `agnes brain-score runs list`; "
        "MCP reads runs through `brain_score_run_show`."
    ),
    "/api/admin/brain-score/runs/{run_id}/cancel": (
        "stops a paid run started as other people; CLI `agnes brain-score runs cancel`; no MCP tool under the "
        "spending-authority exemption (CONTRIBUTING.md → API coverage)."
    ),
    "/api/admin/brain-score/attempts/{attempt_id}": (
        "one person's answer; CLI `runs show --attempt`; MCP stays at grades, spec §7"
    ),
    "/api/admin/brain-score/attempts/{attempt_id}/drift": (
        "changes a person's expected answer; CLI `drift confirm|reject`; human-only like the spending-authority "
        "exemption"
    ),
    "/api/admin/brain-score/attempts/{attempt_id}/review": (
        "turns another person's graded answer into a proposal; web only, decided per answer by a person"
    ),
}


def _load_grandfathered() -> frozenset[str]:
    if not _BASELINE_PATH.exists():
        return frozenset()
    return frozenset(
        ln.strip()
        for ln in _BASELINE_PATH.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.startswith("#")
    )


def _live_surface_paths() -> set[str]:
    os.environ.setdefault("TESTING", "1")
    from app.main import create_app

    return {p for p in create_app().openapi()["paths"] if p.startswith("/api/")}


def test_new_endpoints_are_classified():
    live = _live_surface_paths()
    assert len(live) > 150, "openapi returned too few paths — gate would be vacuous"
    grandfathered = _load_grandfathered()
    assert grandfathered, (
        "grandfather baseline empty/missing — run `.venv/bin/python -m scripts.seed_triple_surface_baseline`"
    )
    stale = grandfathered - live
    assert not stale, f"baseline lists paths no longer live (remove them): {sorted(stale)}"
    unclassified = live - set(_COHORT) - set(_EXEMPT) - grandfathered
    assert not unclassified, (
        f"{len(unclassified)} new endpoint(s) not classified — add each to "
        f"_COHORT (triple-surface: land CLI + MCP) or _EXEMPT (REST-only, with a "
        f"reason):\n" + "\n".join(f"  {p}" for p in sorted(unclassified))
    )


_VAULT_WRITE_PUT_ROUTES = {
    "PUT /api/data-apps/{slug}/secrets": _DATA_APPS_SECRETS_REASON,
    "PUT /api/data-apps/{slug}/secrets/{name}": _DATA_APPS_SECRETS_REASON,
    "POST /api/data-apps/{slug}/secrets/copy-from-live": _DATA_APPS_SECRETS_REASON,
}


def test_data_app_secret_writes_have_no_mcp_tool():
    import asyncio

    from app.api.mcp_http import mcp

    names = {t.name for t in asyncio.run(mcp.list_tools())}
    setters = {
        n for n in names if "data_app" in n and "secret" in n and any(w in n for w in ("set", "put", "write", "update"))
    }
    assert setters <= {"data_app_secret_unset"}, (
        f"vault writes are never MCP-exposed - {sorted(_VAULT_WRITE_PUT_ROUTES)}: {_DATA_APPS_SECRETS_REASON}"
    )


def test_directory_source_credential_actions_have_no_mcp_tool():
    import asyncio

    from app.api.mcp_http import mcp

    names = {t.name for t in asyncio.run(mcp.list_tools())}
    credential_tools = {
        n
        for n in names
        if n.startswith("admin_directory_source_") and any(w in n for w in ("add", "create", "secret", "token"))
    }
    assert not credential_tools, f"{sorted(credential_tools)}: {_DIRECTORY_SOURCE_SECRETS_REASON}"
