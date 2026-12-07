"""Declared audit posture per mutating HTTP route (F1 — audit-full-coverage
plan, Task 2; contract rewritten by Wave 2 — Task 1: declarative action
emission).

``tests/test_audit_route_posture.py`` is a ratchet: every ``POST``/``PUT``/
``PATCH``/``DELETE`` route registered on the app must have an entry here, and
every entry must correspond to a route that still exists. A new mutating
route that doesn't declare itself fails the build — this is the mechanism
that stops the coverage gap this plan closes from silently growing back.

A posture entry is no longer documentation of what a handler happens to do —
it IS the route's declared action. Two kinds of value:

- **A real, cataloged action name** (``src.audit_events.is_cataloged``).
  Either the route's handler (or an intra-module ``_audit``/helper wrapper it
  calls) already writes its own row under this action on at least one code
  path — in which case declaring it here is a cross-check, since
  ``AuditFallbackMiddleware`` only fires when ``audit_written_count() == 0``
  regardless of what this dict says — OR the handler writes nothing and
  ``AuditFallbackMiddleware`` (``app/middleware/audit_fallback.py``) emits
  THIS action on the route's behalf via ``declared_action()``. Either way the
  row a reader sees is the semantically real action, never a generic
  ``http.request`` placeholder. The literal ``"fallback"`` is retired from
  this vocabulary entirely (Wave 2 — Task 1) — every mutating route names its
  real domain effect now.
- ``"exempt:<reason>"`` — deliberately never audited, and
  ``declared_action()`` returns ``None`` for it, so ``AuditFallback
  Middleware`` skips the route outright rather than writing anything.
  Reserve this for genuinely non-attributable/noise routes (health probes, a
  dry-run diagnostic that writes nothing by design) — a route that performs a
  real, attributable effect always gets a cataloged action, never
  ``"exempt:..."``.

When a handler emits more than one action on different branches (a
create-or-error shape, a multi-step admin flow), the entry below names the
primary/success action — the OTHER action(s) are still real cataloged rows on
their own error/alternate branch, just not repeated here. A handful of
routes name a SHARED action their handler reaches through an unrelated
dependency (e.g. a proxy/relay route sharing one "traffic reached this
surface" action across several HTTP verbs) rather than minting one action per
verb — that's a deliberate volume/semantics call, not an oversight.

``declared_action(method, path_template) -> str | None`` (below) is the read
API onto this dict: the cataloged action, or ``None`` when the route is
exempt or simply undeclared (an undeclared mutating route is a ratchet
failure, not a runtime concern — see ``tests/test_audit_route_posture.py``).

CONTRACT: append-only per route key, like ``src.audit_events.CATALOG`` —
grouped by the handler's module (comment header) so two tasks touching
different domains rarely collide on the same block.
"""

from __future__ import annotations

MUTATING = ("POST", "PUT", "PATCH", "DELETE")

POSTURE: dict[str, str] = {
    "POST /api/admin/brain-score/sets": "brain_score_set.create",
    "PATCH /api/admin/brain-score/sets/{set_id}": "brain_score_set.update",
    "POST /api/admin/brain-score/sets/{set_id}/archive": "brain_score_set.archive",
    "POST /api/admin/brain-score/sets/{set_id}/unarchive": "brain_score_set.unarchive",
    "POST /api/admin/brain-score/sets/{set_id}/pin": "brain_score_set.pin",
    "POST /api/admin/brain-score/sets/{set_id}/questions": "brain_score_question.create",
    "POST /api/admin/brain-score/sets/{set_id}/questions/reorder": "brain_score_question.reorder",
    "PATCH /api/admin/brain-score/questions/{question_id}": "brain_score_question.update",
    "DELETE /api/admin/brain-score/questions/{question_id}": "brain_score_question.archive",
    "POST /api/admin/brain-score/sets/{set_id}/personas": "brain_score_persona.add",
    "DELETE /api/admin/brain-score/personas/{persona_id}": "brain_score_persona.remove",
    "POST /api/admin/brain-score/sets/{set_id}/runs": "brain_score.run.start",
    "POST /api/admin/brain-score/runs/{run_id}/cancel": "brain_score.run.cancel",
    "DELETE /api/admin/brain-score/runs/{run_id}/test-data": "brain_score.run.test_data_delete",
    "PUT /api/admin/brain-score/sets/{set_id}/story": "brain_score_story.set",
    "DELETE /api/admin/brain-score/sets/{set_id}/story": "brain_score_story.remove",
    "POST /api/admin/brain-score/attempts/{attempt_id}/drift": "brain_score.drift.decide",
    "POST /api/admin/brain-score/attempts/{attempt_id}/review": "brain_score.review.send",
    "POST /api/v1/monitoring/sets": "monitoring.set_saved",
    "PUT /api/v1/monitoring/sets/{set_id}": "monitoring.set_saved",
    "DELETE /api/v1/monitoring/sets/{set_id}": "monitoring.set_deleted",
    "POST /api/v1/monitoring/sets/{set_id}/indicators": "monitoring.indicator_saved",
    "PUT /api/v1/monitoring/sets/{set_id}/indicators/{indicator_id}": "monitoring.indicator_saved",
    "DELETE /api/v1/monitoring/indicators/{indicator_id}": "monitoring.indicator_deleted",
    "PUT /api/v1/monitoring/selection": "monitoring.selection_changed",
    "POST /api/v1/monitoring/sets/{set_id}/evaluate": "monitoring.evaluation_requested",
    "POST /api/v1/monitoring/findings/{finding_id}/acknowledge": "monitoring.finding_acknowledged",
    "PUT /api/v1/monitoring/findings/{finding_id}/snooze": "monitoring.finding_snoozed",
    "POST /api/v1/monitoring/deliveries": "monitoring.findings_delivered",
    "POST /api/v1/computers": "computer.create",
    "POST /api/v1/computers/{computer_id}/start": "computer.start",
    "POST /api/v1/computers/{computer_id}/hibernate": "computer.hibernate",
    "POST /api/v1/computers/{computer_id}/reset": "computer.reset",
    "DELETE /api/v1/computers/{computer_id}": "computer.remove",
    "PUT /api/v1/computers/{computer_id}/agents": "computer.assign",
    "PUT /api/v1/computers/{computer_id}/sites": "computer.sites_update",
    "POST /api/v1/computers/{computer_id}/logins": "computer.login_add",
    "DELETE /api/v1/computers/{computer_id}/logins/{login_id}": "computer.login_remove",
    "POST /api/v1/computers/{computer_id}/logins/fill": "computer.login_fill",
    "POST /api/v1/computers/{computer_id}/logins/extension/redeem": "computer.login_use",
    "POST /api/v1/computers/{computer_id}/logins/extension/result": "exempt:noise",
    "POST /api/v1/computers/{computer_id}/snapshots": "computer.snapshot",
    "POST /api/v1/computers/{computer_id}/snapshots/{name}/restore": "computer.snapshot_restore",
    "POST /api/v1/computers/{computer_id}/take-control": "computer.hold",
    "POST /api/v1/computers/{computer_id}/hand-back": "computer.hand_back",
    "POST /api/v1/computers/{computer_id}/hand-request": "computer.hand_request",
    "POST /api/v1/computers/{computer_id}/teach/start": "computer.teach_start",
    "POST /api/v1/computers/{computer_id}/teach/stop": "computer.teach_stop",
    "POST /api/v1/computers/{computer_id}/teach/{recording_id}/test": "computer.teach_test",
    "POST /api/v1/computers/{computer_id}/teach/extension/steps": "exempt:noise",
    "POST /api/v1/computers/{computer_id}/teach/extension/result": "exempt:noise",
    "POST /api/v1/computers/{computer_id}/login-store/capture": "computer.login_store_capture",
    "DELETE /api/v1/computers/{computer_id}/login-store": "computer.login_store_clear",
    "POST /api/v1/computers/{computer_id}/services/{container}/stop": "computer.service_stop",
    "POST /api/v1/agents/{slug}/computer/start": "computer.start",
    "POST /api/v1/agents/{slug}/computer/hibernate": "computer.hibernate",
    # -- app.api.access --------------------------------------------------------
    "DELETE /api/admin/grants/{grant_id}": "resource_grant.deleted",
    "DELETE /api/admin/groups/{group_id}": "user_group.deleted",
    "DELETE /api/admin/groups/{group_id}/members/{user_id}": "user_group.member_removed",
    "DELETE /api/admin/users/{user_id}/memberships/{group_id}": "user_group.member_removed",
    "DELETE /api/admin/users/{user_id}/memory": "memory.user_erase",
    "POST /api/admin/memory/notes/screen": "memory.sensitive_notes_screen",
    "PATCH /api/admin/groups/{group_id}": "user_group.updated",
    "POST /api/admin/grants": "resource_grant.created",
    "POST /api/admin/grants/reconcile-everyone-scope": "resource_grant.everyone_scope_reconciled",
    "POST /api/admin/grants:batch": "resource_grant.batch_applied",
    "POST /api/admin/groups": "user_group.created",
    "POST /api/admin/groups/{group_id}/members": "user_group.member_added",
    "POST /api/admin/users/{user_id}/memberships": "user_group.member_added",
    "POST /api/admin/super-admins": "super_admin.added",
    "DELETE /api/admin/super-admins/{user_id}": "super_admin.removed",
    "PUT /api/admin/grants/{grant_id}": "resource_grant.requirement_updated",
    # -- app.api.admin ---------------------------------------------------------
    "DELETE /api/admin/registry/{table_id}": "unregister_table",
    "DELETE /api/admin/store/submissions/{submission_id}": "store.submission.deleted",
    "PATCH /api/admin/registry/{table_id}/docs": "table_registry.docs_update",
    "POST /api/admin/configure": "instance.configure",
    "POST /api/admin/discover-and-register": "table_registry.discover_and_register",
    "POST /api/admin/sessions/views": "admin.session_view_saved",
    "DELETE /api/admin/sessions/views/{view_id}": "admin.session_view_deleted",
    "PUT /api/admin/sessions/{username}/{session_file}/annotation": "admin.session_annotated",
    "DELETE /api/admin/sessions/{username}/{session_file}/annotation": "admin.session_annotation_cleared",
    "POST /api/admin/register-table": "register_table",
    "POST /api/admin/register-table/precheck": "table_registry.register_precheck",
    "POST /api/admin/registry/rebuild": "rebuild_registry",
    "POST /api/admin/registry/{table_id}/policy/compile": "access_policy.compile",
    "POST /api/admin/registry/{table_id}/policy/preview": "access_policy.preview",
    "POST /api/admin/registry/{table_id}/policy/preview-groups": "access_policy.preview_groups",
    "POST /api/admin/registry/{table_id}/policy/preview-matrix": "access_policy.preview_matrix",
    "POST /api/admin/run-audit-prune": "run_audit_prune",
    # Landed on `integration` in parallel with this wave.
    "POST /api/admin/upgrade-freeze": "upgrade_freeze.set",
    "DELETE /api/admin/upgrade-freeze": "upgrade_freeze.lift",
    "POST /api/admin/run-blocked-purge": "run_blocked_purge",
    "POST /api/admin/run-jira-consistency-check": "run_jira_consistency_check",
    "POST /api/admin/run-jira-sla-poll": "run_jira_sla_poll",
    "POST /api/admin/run-knowledge-digests": "run_knowledge_digests",
    "POST /api/admin/run-knowledge-packaging": "run_knowledge_packaging",
    "POST /api/admin/run-reap-stuck-reviews": "run_reap_stuck_reviews",
    "POST /api/admin/run-retention-prune": "run_retention_prune",
    "POST /api/admin/run-session-collector": "run_session_collector",
    "POST /api/admin/run-session-processor": "run_session_processor:dynamic",
    "POST /api/admin/server-config": "instance_config.update",
    "POST /api/admin/server-config/connection-tests": "connection.test",
    "POST /api/admin/store/submissions/{submission_id}/override": "store.submission.overridden",
    "POST /api/admin/store/submissions/{submission_id}/rescan": "store.submission.rescan",
    "POST /api/admin/store/submissions/{submission_id}/retry": "store.submission.retry",
    "PUT /api/admin/registry/{table_id}": "update_table",
    "PUT /api/admin/session-analysis/sensitivity/provider-key": "sensitivity.provider_key.update",
    "DELETE /api/admin/session-analysis/sensitivity/provider-key": "sensitivity.provider_key.update",
    "PUT /api/admin/decision-model/token": "decision_model.token.update",
    "DELETE /api/admin/decision-model/token": "decision_model.token.update",
    "PUT /api/admin/ai/key": "ai.key.update",
    "DELETE /api/admin/ai/key": "ai.key.update",
    "PUT /api/admin/ai/providers/{name}/key": "ai.key.update",
    "DELETE /api/admin/ai/providers/{name}/key": "ai.key.update",
    "PUT /api/admin/ai/chat-gateway/key": "ai.key.update",
    "DELETE /api/admin/ai/chat-gateway/key": "ai.key.update",
    # -- app.api.admin_analytics -----------------------------------------------
    "POST /api/admin/analytics/migrate": "analytics.migrate",
    # -- app.api.admin_bigquery_test -------------------------------------------
    "POST /api/admin/bigquery/test-connection": "data_source.bigquery_connection_test",
    # -- app.api.admin_chat ----------------------------------------------------
    "DELETE /admin/chat/{chat_id}": "chat.session.admin_kill",
    "DELETE /admin/chat/secrets/anthropic_api_key": "chat.secrets.update",
    "POST /admin/chat/secrets": "chat.secrets.update",
    "POST /admin/chat/secrets/test": "chat.secrets.test",
    "POST /admin/chat/{chat_id}/tail-ticket": "chat.session.tail_ticket_issue",
    # -- app.api.admin_contributed_skills --------------------------------------
    "DELETE /api/admin/contributed-skills/{name}": "contributed_skill.delete",
    "POST /api/admin/contributed-skills": "contributed_skill.create",
    # -- app.api.admin_datasource_secrets --------------------------------------
    "DELETE /api/admin/datasource-secrets/{name}": "datasource.secret.clear",
    "POST /api/admin/validate-gws-credentials": "datasource.gws_credentials_validate",
    "PUT /api/admin/datasource-secrets/{name}": "datasource.secret.set",
    # -- app.api.admin_doctor --------------------------------------------------
    "POST /api/admin/doctor/new-instance": "diagnostics.new_instance_check",
    # -- app.api.admin_keboola_test --------------------------------------------
    "POST /api/admin/keboola/test-connection": "data_source.keboola_connection_test",
    # -- app.api.admin_mcp -----------------------------------------------------
    "DELETE /api/admin/mcp-sources/{source_id}": "mcp_source.delete",
    "DELETE /api/admin/mcp-sources/{source_id}/grants/{group_id}": "mcp_source.grant.remove",
    "DELETE /api/admin/mcp-sources/{source_id}/secret": "mcp_source.secret.delete",
    "DELETE /api/admin/mcp-tools/{tool_id}": "mcp_tool.delete",
    "DELETE /api/admin/mcp-tools/{tool_id}/grants/{group_id}": "mcp_tool.grant.remove",
    "POST /api/admin/mcp-sources": "mcp_source.create",
    "POST /api/admin/mcp-sources/preview-introspect": "mcp_source.preview_introspect",
    "POST /api/admin/mcp-sources/{source_id}/classify": "mcp_source.classify",
    "POST /api/admin/mcp-sources/{source_id}/grants": "mcp_source.grant.add",
    "POST /api/admin/mcp-sources/{source_id}/introspect": "mcp_source.introspect",
    "POST /api/admin/mcp-sources/{source_id}/materialize": "mcp_source.materialize",
    "POST /api/admin/mcp-sources/{source_id}/oauth/register": "mcp_source.oauth_register",
    "POST /api/admin/mcp-sources/{source_id}/test": "mcp_source.test",
    "POST /api/admin/mcp-tools": "mcp_tool.create",
    "POST /api/admin/mcp-tools/{tool_id}/grants": "mcp_tool.grant.add",
    "PUT /api/admin/mcp-sources/{source_id}": "mcp_source.update",
    "PUT /api/admin/mcp-sources/{source_id}/oauth/client": "mcp_source.oauth_client_update",
    "PUT /api/admin/mcp-sources/{source_id}/secret": "mcp_source.secret.set",
    "PUT /api/admin/mcp-sources/{source_id}/member-access": "mcp_source.member_access.set",
    "DELETE /api/admin/mcp-sources/{source_id}/member-access": "mcp_source.member_access.clear",
    "PUT /api/admin/mcp-sources/{source_id}/instructions": "mcp_source.instructions.approve",
    "DELETE /api/admin/mcp-sources/{source_id}/instructions": "mcp_source.instructions.revoke",
    "PUT /api/admin/mcp-tools/{tool_id}": "mcp_tool.update",
    "PUT /api/admin/mcp-tools/{tool_id}/projection-map": "mcp_tool.projection_map",
    # -- app.api.admin_extraction ----------------------------------------------
    # A real mutation: sets `config.extraction.stop_requested_at` on the
    # connection row, asking a running (or about-to-run) crawl to stop.
    # Handler writes no row of its own — the fallback middleware emits this
    # action, carrying `connection_id` only (no run content, no document
    # paths).
    "POST /api/admin/sharepoint/connections/{connection_id}/extraction/stop": "extraction.stop_requested",
    # Force-close a run the cooperative stop above cannot reach (a crawl
    # loop genuinely stuck, never observing the flag). The handler writes
    # its OWN row (log_safe) carrying the connection id, the job id and
    # whether a job was actually force-finalized — more than the fallback
    # middleware could say (it never sees the response body's job details).
    "POST /api/admin/sharepoint/extraction/runs/{run_id}/cancel": "sharepoint_extraction_run.cancel",
    # -- app.api.admin_processes (spec 2026-09-29) ------------------------------
    # The handler writes its OWN row (log_safe) with the target, lane, the new
    # request id and whether the serving process is itself a target.
    "POST /api/admin/processes/restart": "process.restart.request",
    # The scheduler's answer; the fallback middleware emits it with the
    # request id from the path. App processes ack in the row directly.
    "POST /api/admin/processes/restarts/{request_id}/ack": "process.restart.ack",
    # Per-connection override for extraction.facts.retry_mode (cost-levers
    # task, lever A). The handler writes its OWN row (log_safe) carrying the
    # requested value, the resolved value and its source — more than the
    # fallback middleware could say (it never sees the body), so the
    # middleware's own write is a no-op here.
    "PATCH /api/admin/sharepoint/connections/{connection_id}/extraction/facts-config": (
        "extraction.facts_retry_mode_set"
    ),
    # Per-connection age filter for a crawl backfill — same shape/reasoning
    # as the facts-config entry directly above: the handler writes its OWN
    # row carrying the requested value, the resolved cutoff and its source.
    "PATCH /api/admin/sharepoint/connections/{connection_id}/extraction/crawl-config": ("extraction.min_modified_set"),
    # A POST that mutates NOTHING — it runs the anonymizer over a pasted
    # sample and returns the result. Cataloged rather than `exempt:` all the
    # same, on the `access_policy.preview` precedent: an admin pastes real
    # content into it and gets back production-matching pseudonyms, which is
    # an attributable act even though no state changes. The handler writes
    # its own row (`log_safe`) carrying the sample's LENGTH and the redaction
    # counts — never the text.
    "POST /api/admin/sharepoint/anonymization/preview": "anonymization.preview",
    # -- app.api.admin_graph -----------------------------------------------------
    # Handler writes its OWN row (log_safe) carrying how many collections
    # were rebuilt and whether the call was scoped — more than the fallback
    # middleware could say (it never sees the response body).
    "POST /api/admin/graph/stats/rebuild": "graph.stats.rebuild",
    "POST /api/admin/graph/collections/{collection_id}/extract": "graph.collection.extract",
    "POST /api/admin/graph/alias-provenance/rebuild": "graph.alias_provenance.rebuild",
    "POST /api/admin/graph/merges/apply": "graph.merge.apply",
    "POST /api/admin/graph/merges/{merge_id}/undo": "graph.split",
    "POST /api/admin/graph/nodes/{node_id}/separate": "graph.node.separate",
    "POST /api/admin/graph/records/reconcile": "graph.records.reconcile",
    "POST /api/admin/graph/records/remove": "graph.records.remove",
    # -- app.api.admin_session_analysis --
    # A dry-run diagnostic: reports what a backfill would cost, spends and
    # writes nothing. POST only because it takes no cacheable identity.
    "POST /api/admin/session-analysis/backfill/estimate": "exempt:ui_support",
    "POST /api/metric-approvals/{metric_id:path}/preview": "exempt:ui_support",
    "POST /api/admin/session-analysis/run": "session_analysis.run",
    "POST /api/admin/session-analysis/correct-refusal-checks": "session_analysis.correct_refusal.run",
    # Spends real money (one LLM call) and REWRITES a stored verdict, so it
    # gets its own cataloged action rather than riding the fallback — who
    # re-ran which conversation, and what it cost, is worth keeping.
    "POST /api/admin/session-analysis/facets/{source}/{thread_id}/reextract": "session_analysis.reextract",
    "POST /api/admin/session-analysis/facets/chat/{thread_id}/capture": "session_analysis.capture.run",
    "PUT /api/admin/session-analysis/sensitivity/{source}/{thread_id}/override": "session_analysis.sensitivity_override",
    "POST /api/admin/session-analysis/sensitivity/backfill/estimate": "exempt:ui_support",
    "POST /api/admin/session-analysis/sensitivity/backfill": "session_analysis.sensitivity_backfill",
    # Enqueues a session-topics-fit job under the shared FIT_IDEMPOTENCY_KEY.
    # The handler writes nothing itself — AuditFallbackMiddleware emits this
    # action on its behalf, same shape as `run` immediately above.
    "POST /api/admin/session-analysis/topics/refit": "session_topics_refit",
    "POST /api/admin/session-analysis/taxonomy/nodes/{node_id}/rename": "session_analysis.taxonomy.rename",
    "POST /api/admin/session-analysis/taxonomy/nodes/{node_id}/move": "session_analysis.taxonomy.move",
    "POST /api/admin/session-analysis/taxonomy/nodes/{node_id}/merge": "session_analysis.taxonomy.merge",
    "POST /api/admin/session-analysis/taxonomy/nodes/{node_id}/retire": "session_analysis.taxonomy.retire",
    "POST /api/admin/session-analysis/taxonomy/rebuilds": "session_analysis.taxonomy.rebuild",
    "POST /api/admin/session-analysis/snapshots": "session_analysis.snapshot.create",
    "POST /api/admin/session-analysis/taxonomy/findings/{finding_id}/dismiss": "session_analysis.finding.dismiss",
    # -- app.api.admin_sharepoint ----------------------------------------------
    "DELETE /api/admin/sharepoint/connections/{connection_id}/scopes": "sharepoint_connection.scope_remove",
    # Landed on `integration` in parallel with this wave, declared "fallback"
    # under the old contract — given real actions here, since "fallback" no
    # longer exists. Neither handler audits itself, so the middleware emits
    # these; `run_` keeps the run-due sweep inside SCHEDULER_ACTION_SQL's
    # liveness predicate, same reasoning as the other scheduler endpoints.
    "POST /api/admin/sharepoint/connections/{connection_id}/extract": "sharepoint_connection.extract",
    # Same handler shape as `extract` right above — the fallback middleware
    # emits this one too; nothing in the handler says more than "job id N,
    # M items queued", which the fallback's own params already carry via
    # the response body it captures.
    "POST /api/admin/sharepoint/connections/{connection_id}/extraction/retry-empty": (
        "sharepoint_connection.retry_empty"
    ),
    # The reset-no-claims recovery handler writes its own row EVERY call —
    # dry_run included — with the per-outcome counts the fallback could not
    # derive from the response body alone.
    "POST /api/admin/sharepoint/connections/{connection_id}/facts/reset-no-claims": (
        "sharepoint_connection.facts_reset_no_claims"
    ),
    "POST /api/admin/sharepoint/connections/{connection_id}/facts/prune-excluded": (
        "sharepoint_connection.facts_prune_excluded"
    ),
    "POST /api/admin/sharepoint/connections/{connection_id}/scopes": "sharepoint_connection.scope_confirm",
    # Bulk scope-add (split-a-large-site workflow) and connection clone both
    # write their own row with richer params than the fallback could derive
    # (per-path created/skipped/failed counts; the new connection id) —
    # declared here as a cross-check on the handler's own log_safe call, not
    # a fallback-emitted action.
    "POST /api/admin/sharepoint/connections/{connection_id}/scopes/bulk": "sharepoint_connection.scope_bulk_add",
    # Flips access_mode on many EXISTING scopes in one call (2026-09 fix) —
    # handler writes its own row (log_safe) with the access_mode/requested/
    # updated/failed counts, same posture as scope_bulk_add right above.
    "PATCH /api/admin/sharepoint/connections/{connection_id}/scopes/bulk": (
        "sharepoint_connection.scope_bulk_mode_set"
    ),
    # Replaces the whole SharePoint site-group -> Agnes-group ACL mirroring
    # map (2026-09 fix) — handler writes its own row (log_safe) with the
    # mapped group ids, same posture as the other admin_sharepoint writers.
    "PATCH /api/admin/sharepoint/connections/{connection_id}/acl-site-group-map": (
        "sharepoint_connection.acl_site_group_map_set"
    ),
    "POST /api/admin/sharepoint/connections/{connection_id}/clone": "sharepoint_connection.clone",
    # Collection consolidation writes its own row EVERY call, dry-run
    # included (`params.dry_run` distinguishes a preview from the real
    # merge) — richer than the fallback could derive (source/target ids,
    # the per-table moved-row summary), same posture as bulk scope-add
    # above.
    "POST /api/admin/sharepoint/connections/{connection_id}/collections/consolidate": (
        "sharepoint_connection.collections_consolidate"
    ),
    # Split one large site into N sibling connections in one call — combines
    # clone + scope_bulk_add's own primitives under one admin action, so the
    # handler writes its own row (log_safe) with the created ids/n/
    # min_modified, a cross-check on the fallback rather than a fallback
    # emission (same reasoning as scope_bulk_add/clone right above).
    "POST /api/admin/sharepoint/connections/{connection_id}/splits": "sharepoint_connection.split_apply",
    # The reverse of `splits` above — folds several sibling connections back
    # into one. Writes its own row EVERY call, dry-run included
    # (`params.dry_run` distinguishes a preview from the real merge),
    # richer than the fallback could derive (sibling/target ids, the
    # per-table consolidation summary) — same posture as `splits`/
    # `collections/consolidate` above.
    "POST /api/admin/sharepoint/connections/{connection_id}/splits/merge": "sharepoint_connection.split_merge",
    "POST /api/admin/document-reader-schedules/run-due": "source_connection.document_reader.sweep",
    "POST /api/admin/sharepoint/extraction/run-due": "run_sharepoint_extraction",
    # Persistence for a site added by URL (2026-09-01 bug report): the
    # ``Sites.Selected`` escape hatch used to resolve a site without ever
    # storing it, forcing a re-paste on every wizard reopen. Same
    # "handler writes nothing itself; fallback middleware emits" posture as
    # scope_confirm/scope_remove above.
    "POST /api/admin/sharepoint/connections/{connection_id}/manual-sites": "sharepoint_connection.manual_site_add",
    "DELETE /api/admin/sharepoint/connections/{connection_id}/manual-sites": (
        "sharepoint_connection.manual_site_remove"
    ),
    "PUT /api/admin/sharepoint/connections/{connection_id}/site-registration": (
        "sharepoint_connection.site_registration_set"
    ),
    "POST /api/admin/sharepoint/connections/{connection_id}/site-registration/tokens": "token.create",
    "POST /api/sharepoint/connections/{connection_id}/sites": "sharepoint_site.register",
    "DELETE /api/sharepoint/connections/{connection_id}/sites": "sharepoint_site.remove",
    # (Re)generates the Graph change-notification receiver's shared secret.
    # Handler writes its own row (log_safe), same as scope_confirm above.
    "POST /api/admin/sharepoint/connections/{connection_id}/webhook": "sharepoint_connection.webhook_secret_rotate",
    "POST /api/admin/sharepoint/connections/{connection_id}/certificate": (
        "sharepoint_connection.certificate_generate"
    ),
    "DELETE /api/admin/sharepoint/connections/{connection_id}/webhook/secret": (
        "sharepoint_connection.webhook_secret_delete"
    ),
    # Graph subscription lifecycle (connectors/sharepoint/subscriptions.py) —
    # the half that tells Graph to push at all. Both connection-scoped
    # handlers write their OWN row (log_safe, on the success AND the typed-
    # refusal branch, carrying the per-drive counts / the refusal code the
    # middleware could not know), so the middleware stays silent for them.
    # The sweep keeps the `run_` prefix so it stays inside
    # SCHEDULER_ACTION_SQL's liveness predicate, same as run_sharepoint_
    # extraction above.
    "POST /api/admin/sharepoint/connections/{connection_id}/subscriptions/ensure": (
        "sharepoint_connection.subscriptions_ensure"
    ),
    "DELETE /api/admin/sharepoint/connections/{connection_id}/subscriptions": (
        "sharepoint_connection.subscriptions_remove"
    ),
    "POST /api/admin/sharepoint/subscriptions/run-due": "run_sharepoint_subscription_renewal",
    # -- app.api.sharepoint_webhooks --------------------------------------------
    # Public, unauthenticated (Graph is the caller) — carries no user
    # identity, so AuditFallbackMiddleware never fires for it regardless of
    # this declared action; the entire audit signal is the handler's own
    # explicit log_safe(user_id=None, ...) calls, exactly like
    # "POST /webhooks/jira" below. Declared here only to satisfy the
    # mutating-route posture ratchet.
    "POST /api/webhooks/sharepoint/{connection_id}": "webhook.sharepoint_received",
    # SharePoint ACL mirroring (2026-08-30 plan, Task 5) — admin "sync now"
    # trigger. Handler writes nothing itself; the fallback middleware emits
    # this cataloged action on its behalf (src/audit_events.py CATALOG).
    "POST /api/admin/sharepoint/connections/{connection_id}/acl-sync": "sharepoint_acl.sync_triggered",
    "POST /api/admin/sharepoint/connections/{connection_id}/access/walk": "sharepoint.access_walk_requested",
    "POST /api/admin/sharepoint/connections/{connection_id}/labels/probe": "sharepoint_connection.label_probe",
    "POST /api/admin/sharepoint/connections/{connection_id}/scopes/load": "sharepoint.scope_load_requested",
    "POST /api/admin/sharepoint/connections/{connection_id}/access/membership-refresh": (
        "sharepoint.membership_refresh_requested"
    ),
    "POST /api/admin/sharepoint/users/{user_id}/membership-refresh": "sharepoint.membership_refresh_requested",
    "POST /api/admin/sharepoint/connections/{connection_id}/access/acl-refresh": "sharepoint.acl_refresh_requested",
    "POST /api/admin/sharepoint/connections/{connection_id}/access/consent-check": "sharepoint.consent_checked",
    # SharePoint subtree sweep (2026-08-31 plan, Task 8) — admin "re-check
    # subtrees now" trigger. Same "handler writes nothing itself; fallback
    # middleware emits" posture as the acl-sync trigger right above.
    "POST /api/admin/sharepoint/connections/{connection_id}/subtree-sweep": "sharepoint_acl.sweep_refused",
    # Standalone fact-graph trigger (build the graph over an already-indexed
    # corpus, no crawl required) — admin "run facts extraction now" trigger.
    # Same "handler writes nothing itself; fallback middleware emits"
    # posture as the acl-sync/subtree-sweep triggers right above.
    "POST /api/admin/sharepoint/connections/{connection_id}/facts-extract": ("sharepoint_facts.extraction_triggered"),
    # -- app.api.admin_slack_secrets -------------------------------------------
    "DELETE /api/admin/slack-secrets/{name}": "slack.secret.clear",
    "POST /api/knowledge-imports": "knowledge_import.connect_start",
    "POST /api/knowledge-imports/token": "knowledge_import.connect",
    "POST /api/knowledge-imports/{import_id}/close": "knowledge_import.close",
    "POST /api/knowledge-imports/{import_id}/inventory": "knowledge_import.inventory_start",
    "POST /api/knowledge-imports/{import_id}/cancel": "knowledge_import.inventory_cancel",
    "POST /api/knowledge-imports/{import_id}/plans": "knowledge_import.plan_start",
    "POST /api/knowledge-imports/{import_id}/runs": "knowledge_import.run_start",
    "POST /api/knowledge-imports/{import_id}/runs/{run_id}/cancel": "knowledge_import.run_cancel",
    "POST /api/knowledge-imports/{import_id}/verifications": "knowledge_import.verify_start",
    "PUT /api/knowledge-imports/confluence/client-secret": "knowledge_import.secret.set",
    "DELETE /api/knowledge-imports/confluence/client-secret": "knowledge_import.secret.clear",
    "PUT /api/admin/slack-secrets/{name}": "slack.secret.set",
    "PUT /api/admin/wallet/key": "wallet.key.set",
    "DELETE /api/admin/wallet/key": "wallet.key.delete",
    "PUT /api/admin/wallet/rpc-url": "wallet.rpc.set",
    "POST /api/admin/wallet/catalog/refreshes": "wallet.catalog.refresh",
    "PUT /api/v1/wallet/allowances/{user_id}": "wallet.allowance.set",
    "PUT /api/v1/wallet/allowances/{user_id}/freeze": "wallet.allowance.freeze",
    "POST /api/v1/wallet/mandates": "wallet.mandate.create",
    "DELETE /api/v1/wallet/mandates/{mandate_id}": "wallet.mandate.revoke",
    "PATCH /api/v1/wallet/mandates/{mandate_id}": "wallet.mandate.updated",
    "PUT /api/v1/wallet/finance/mandates/{mandate_id}/revocation": "wallet.mandate.revoke",
    "POST /api/v1/wallet/purchases": "wallet.purchase",
    "POST /api/v1/wallet/access": "wallet.access.buy",
    "PUT /api/v1/wallet/access/{access_id}/sharing": "wallet.access.share",
    "POST /api/v1/wallet/access/tools/{tool}/call": "wallet.access.call",
    "PUT /api/v1/wallet/finance/access/{access_id}/revocation": "wallet.access.revoke",
    "PUT /api/v1/wallet/finance/access/{access_id}/sharing": "wallet.access.narrow",
    "DELETE /api/v1/wallet/finance/access/{access_id}/sharing-lock": "wallet.access.unlock",
    "POST /api/v1/wallet/finance/access/{access_id}/provisioning": "wallet.access.reprovision",
    "POST /api/v1/wallet/finance/access/{access_id}/test-calls": "wallet.access.test",
    "PATCH /api/v1/wallet/merchants/{merchant_id}": "wallet.merchant.update",
    "POST /api/v1/wallet/freeze": "wallet.freeze",
    "POST /api/v1/wallet/unfreeze": "wallet.unfreeze",
    "POST /api/v1/wallet/resume-scan": "wallet.scan.resume",
    "PUT /api/v1/wallet/notices/{notice_id}/acknowledgement": "wallet.notice.acknowledge",
    "PUT /api/v1/wallet/notices/{notice_id}/resolution": "wallet.notice.resolve",
    "PUT /api/v1/wallet/notice-settings": "wallet.notice_settings.update",
    # -- app.api.admin_jira_secrets --------------------------------------------
    "DELETE /api/admin/jira-secrets/{name}": "jira.secret.clear",
    "PUT /api/admin/jira-secrets/{name}": "jira.secret.set",
    # -- app.api.admin_support_secrets -----------------------------------------
    "DELETE /api/admin/support-secrets/{name}": "support.secret.clear",
    "PUT /api/admin/support-secrets/{name}": "support.secret.set",
    "DELETE /api/admin/voice-secrets/{name}": "voice.secret.clear",
    "PUT /api/admin/search/api-key": "search.api_key.set",
    "DELETE /api/admin/search/api-key": "search.api_key.clear",
    "PUT /api/admin/voice-secrets/{name}": "voice.secret.set",
    "DELETE /api/admin/teams-secrets/{name}": "teams.secret.clear",
    "PUT /api/admin/teams-secrets/{name}": "teams.secret.set",
    "PUT /api/admin/google-chat/service-account-key": "google_chat.secret.set",
    "DELETE /api/admin/google-chat/service-account-key": "google_chat.secret.clear",
    "POST /api/admin/google-chat/test": "google_chat.test",
    "DELETE /api/admin/google-chat/bindings/{user_id}": "google_chat.binding.clear",
    "POST /api/me/phone-numbers": "phone.enrolment.start",
    "POST /api/me/phone-numbers/{challenge_id}/verify": "phone.enrolment.verify",
    "DELETE /api/me/phone-numbers/{number_id}": "phone.number.delete",
    "POST /api/me/phone-calls/{call_id}/report": "phone.call.report",
    "PUT /api/me/preferences/language": "user.language.update",
    "PUT /api/me/preferences/artifact-comment-emails": "user.artifact_comment_emails.update",
    "PUT /api/me/preferences/google-chat-notifications": "user.google_chat_notifications.update",
    "PUT /api/me/preferences/approval-level": "user.approval_level.update",
    "PUT /api/me/preferences/approval-level/agents/{agent_id}": "user.approval_level.agent_update",
    "POST /api/me/memory/notes": "agent.memory.write",
    "DELETE /api/me/memory/notes/{memory_id}": "agent.memory.archive",
    "PUT /api/me/phone-pin": "phone.pin.set",
    "PUT /api/v1/me/push-devices": "push.device.register",
    "DELETE /api/v1/me/push-devices/{device_id}": "push.device.remove",
    "POST /api/v1/me/push-deliveries/opened": "push.delivery.open",
    "PUT /api/admin/push-secrets/{environment}": "push.secret.set",
    "DELETE /api/admin/push-secrets/{environment}": "push.secret.clear",
    "DELETE /api/me/phone-pin": "phone.pin.clear",
    # -- app.api.admin_source_connections --------------------------------------
    "DELETE /api/admin/source-connections/{connection_id}": "source_connection.delete",
    "DELETE /api/admin/source-connections/{connection_id}/chat-tools": "source_connection.chat_tools_disable",
    "DELETE /api/admin/source-connections/{connection_id}/secret": "source_connection.secret.clear",
    "POST /api/admin/source-connections": "source_connection.create",
    "POST /api/admin/source-connections/{connection_id}/chat-tools": "source_connection.chat_tools_enable",
    "POST /api/admin/source-connections/{connection_id}/test": "source_connection.test",
    "PUT /api/admin/source-connections/{connection_id}": "source_connection.update",
    "PUT /api/admin/source-connections/{connection_id}/document-readers/{user_id}": "source_connection.document_reader.set",
    "DELETE /api/admin/source-connections/{connection_id}/document-readers/{user_id}": "source_connection.document_reader.remove",
    "POST /api/admin/source-connections/{connection_id}/document-readers/{user_id}/verification-jobs": "source_connection.document_reader.refresh",
    "PUT /api/admin/source-connections/{connection_id}/secret": "source_connection.secret.set",
    # -- app.api.admin_sso -----------------------------------------------------
    "DELETE /api/admin/sso/client-secret": "sso.client_secret_clear",
    "DELETE /api/admin/sso/config": "sso.config_delete",
    "DELETE /api/admin/sso/identities/{user_id}": "sso.identity_unlink",
    "POST /api/admin/sso/test-config": "sso.test_config",
    "PUT /api/admin/sso/client-secret": "sso.client_secret_set",
    "PUT /api/admin/sso/config": "sso.config_update",
    "DELETE /api/admin/group-sources/okta/bindings/{user_id}": "group_source.binding_unlink",
    "PUT /api/admin/group-sources/okta/state": "group_source.state_change",
    "PUT /api/admin/directory/sources/{source}": "directory.import_apply",
    "PUT /api/directory/sources/{source}": "directory.import_apply",
    "POST /api/admin/directory/sources/{source}/imports": "directory.import_plan",
    "POST /api/admin/directory/sources/{source}/imports/{import_id}/apply": "directory.import_apply",
    "POST /api/admin/directory/sources/{source}/imports/{import_id}/revert": "directory.import_revert",
    "DELETE /api/admin/directory/sources/{source}": "directory.source_remove",
    "PATCH /api/admin/directory/sources/{source}": "directory.source_rank",
    "POST /api/admin/directory/main-source/preview": "directory.main_source_preview",
    "PUT /api/admin/directory/main-source": "directory.main_source_set",
    "POST /api/admin/unit-groups": "unit_group.created",
    "POST /api/admin/unit-groups/preview": "unit_group.previewed",
    "PATCH /api/admin/unit-groups/{group_id}": "unit_group.repointed",
    "PATCH /api/admin/directory/people/{person}": "directory.person_set",
    "DELETE /api/admin/directory/people/{person}/edits/{field}": "directory.edit_release",
    "POST /api/admin/directory/people/{person}/link": "directory.link",
    "DELETE /api/admin/directory/people/{person}/link": "directory.unlink",
    "POST /api/admin/directory/people/{person}/aliases": "directory.alias",
    "DELETE /api/admin/directory/people/{person}/aliases/{email}": "directory.alias",
    "PUT /api/directory/me/job-description": "directory.job_description_update",
    "POST /api/directory/corrections": "directory.correction_report",
    "POST /api/directory/corrections/{correction_id}/confirm": "directory.correction_confirm",
    "POST /api/admin/directory/corrections/{correction_id}/decide": "directory.correction_decide",
    "POST /api/admin/directory/sync/run": "directory.sync_run",
    "POST /api/admin/directory/sources": "directory.source_add",
    "POST /api/admin/directory/sources/{source}/scim-token": "directory.scim_token_issue",
    "PUT /api/admin/directory/sources/{source}/absences": "directory.absences_import",
    "PUT /api/directory/sources/{source}/absences": "directory.absences_import",
    "POST /scim/v2/Users": "directory.scim_write",
    "PUT /scim/v2/Users/{scim_id}": "directory.scim_write",
    "PATCH /scim/v2/Users/{scim_id}": "directory.scim_write",
    "DELETE /scim/v2/Users/{scim_id}": "directory.scim_write",
    "POST /scim/v2/Groups": "exempt:noise",
    "PUT /scim/v2/Groups/{group_id}": "exempt:noise",
    "PATCH /scim/v2/Groups/{group_id}": "exempt:noise",
    "DELETE /scim/v2/Groups/{group_id}": "exempt:noise",
    "POST /api/admin/group-sources/okta/key": "group_source.key_rotate",
    "POST /api/admin/group-sources/okta/test": "group_source.test",
    "PUT /api/admin/group-sources/okta/config": "group_source.config_update",
    "DELETE /api/admin/group-sources/entra/bindings/{user_id}": "group_source.binding_unlink",
    "PUT /api/admin/group-sources/entra/state": "group_source.state_change",
    "PUT /api/admin/group-sources/entra/client-secret": "group_source.secret_set",
    "DELETE /api/admin/group-sources/entra/client-secret": "group_source.secret_clear",
    "POST /api/admin/group-sources/entra/test": "group_source.test",
    "PUT /api/admin/group-sources/entra/config": "group_source.config_update",
    "PUT /api/admin/group-sources/google/state": "group_source.state_change",
    "PUT /api/admin/group-sources/google/service-account-key": "group_source.secret_set",
    "DELETE /api/admin/group-sources/google/service-account-key": "group_source.secret_clear",
    "POST /api/admin/group-sources/google/test": "group_source.test",
    "PUT /api/admin/group-sources/google/config": "group_source.config_update",
    # -- app.api.admin_usage ---------------------------------------------------
    "POST /api/admin/telemetry/ask": "usage.ask",
    "POST /api/admin/telemetry/prune": "usage.prune",
    "POST /api/admin/telemetry/reprocess": "usage.reprocess",
    "POST /api/admin/telemetry/route-compare": "usage.route_compare",
    "POST /api/memory/use-report/judge": "memory.use_judge",
    # -- app.api.admin_user_sessions --------------------------------------------
    "POST /api/admin/users/{user_id}/revoke-sessions": "user.revoke_sessions",
    "PUT /api/admin/users/{user_id}/daily-budget": "user.daily_budget_topup.set",
    "DELETE /api/admin/users/{user_id}/daily-budget": "user.daily_budget_topup.remove",
    # -- app.api.agent_memory --------------------------------------------------
    "POST /api/v1/sessions/{session_id}/memories": "agent.memory.write",
    # -- app.api.agent_runtime -------------------------------------------------
    "POST /api/v1/agents/{slug}/responses": "agent.invoke",
    "POST /api/v1/sessions/{session_id}/files/link": "agent.session_file_link",
    # Landed on `integration` in parallel with this wave.
    "POST /api/v1/agents/{slug}/runs/{run_id}/acknowledge": "agent_run.acknowledge",
    "DELETE /api/v1/agents/{slug}/runs/{run_id}/acknowledge": "agent_run.unacknowledge",
    "POST /api/v1/agent-runs/attention/acknowledge": "agent_run.acknowledge_bulk",
    "POST /api/v1/agents/{slug}/schedules/{schedule_id}/runs": "agent_schedule.run_now",
    "POST /api/v1/agents/{slug}/runs/{run_id}/outcome": "agent.run_outcome.record",
    "POST /api/v1/agent-runs/{run_id}/cancel": "agent_run.cancel",
    # -- app.api.agent_schedules -----------------------------------------------
    "DELETE /api/v1/agents/{slug}/schedules/{schedule_id}": "agent_schedules.delete",
    "PATCH /api/v1/agents/{slug}/schedules/{schedule_id}": "agent_schedules.update",
    "POST /api/v1/agents/run-due": "agent_schedules.run_due.tick",
    "POST /api/v1/agents/{slug}/schedules": "agent_schedules.create",
    "POST /api/v1/agent-schedule-proposals": "agent_schedule_proposals.create",
    "POST /api/v1/schedule-proposals/{proposal_id}/confirm": "agent_schedules.create",
    "POST /api/v1/schedule-proposals/{proposal_id}/decline": "agent_schedule_proposals.decline",
    "POST /api/v1/schedule-proposals/{proposal_id}/undo": "agent_schedule_proposals.undo",
    "PUT /api/v1/own-schedules/{name}": "agent_schedules.self_set",
    "DELETE /api/v1/own-schedules/{name}": "agent_schedules.self_delete",
    "POST /api/v1/own-schedules/{name}/runs": "agent_schedules.self_run",
    "PATCH /api/v1/own-settings": "agent.self_setup.update",
    "POST /api/v1/own-settings/undo": "agent.self_setup.undo",
    "POST /api/v1/agent-settings-changes": "agent.settings_change.apply",
    "POST /api/v1/agent-settings-changes/{change_id}/undo": "agent.settings_change.undo",
    "POST /api/v1/agent-settings-changes/{change_id}/undo-in-chat": "agent.settings_change.undo",
    "POST /api/v1/agent-settings-changes/{change_id}/confirm": "agent.settings_change.confirm",
    "POST /api/v1/agent-settings-changes/{change_id}/decline": "agent.settings_change.decline",
    "POST /api/v1/agent-settings-changes/{change_id}/withdraw": "agent.settings_change.withdraw",
    # -- app.api.agent_triggers ------------------------------------------------
    # The handlers write their own log_safe rows (with the agent id the
    # middleware cannot derive); the declared action is what those rows use.
    "POST /api/v1/agents/{slug}/triggers": "agent_trigger.create",
    "PATCH /api/v1/agents/{slug}/triggers/{trigger_id}": "agent_trigger.update",
    "DELETE /api/v1/agents/{slug}/triggers/{trigger_id}": "agent_trigger.delete",
    "POST /api/v1/agents/{slug}/triggers/{trigger_id}/rotate-secret": "agent_trigger.rotate_secret",
    # Public, unauthenticated (an external system is the caller) — carries no
    # user identity, so AuditFallbackMiddleware never fires for it; the
    # entire audit signal is the handler's own log_safe(user_id=None, ...)
    # rows (agent_trigger.fire / agent_trigger.rejected), exactly like
    # "POST /api/webhooks/sharepoint/{connection_id}" above.
    "POST /api/v1/triggers/{trigger_id}/fire": "agent_trigger.fire",
    # -- app.api.agent_sessions ------------------------------------------------
    "DELETE /api/v1/sessions/{session_id}": "agent.session.delete",
    "POST /api/v1/agents/{slug}/sessions": "agent.session.create",
    "POST /api/v1/sessions/{session_id}/cancel": "agent.session.cancel",
    "POST /api/v1/agents/{agent_id}/conversation": "agent.conversation.ensure",
    "POST /api/v1/agents/{agent_id}/pause": "agent.paused",
    "POST /api/v1/agents/{agent_id}/resume": "agent.resumed",
    "POST /api/v1/agent-tasks/continue": "agent.task.continue",
    "POST /api/v1/agent-tasks/{task_id}/cancel": "agent.task.cancel",
    "POST /api/v1/agent-tasks/{task_id}/retry": "agent.task.retry",
    "POST /api/v1/agent-tasks/ask": "agent.question.ask",
    "POST /api/v1/agent-flags": "agent.flag.raised",
    "POST /api/v1/agent-flags/{flag_id}/resolve": "agent.flag.resolved",
    "POST /api/v1/agent-flags/{flag_id}/dismiss": "agent.flag.dismissed",
    "POST /api/v1/agent-flags/{flag_id}/undo-dismiss": "agent.flag.undismissed",
    "PUT /api/v1/me/agent-exchange-policy": "agent.exchange.policy_set",
    "DELETE /api/v1/me/agent-exchange-policy": "agent.exchange.policy_set",
    "PUT /api/v1/own-sharing-rules": "agent.exchange.policy_set",
    "POST /api/v1/agent-tasks/wait": "agent.task.wait",
    "POST /api/v1/agent-questions/{question_id}/answer": "agent.question.answer",
    "PUT /api/v1/agents/{agent_id}/contacts/{email}": "agent.contact.add",
    "DELETE /api/v1/agents/{agent_id}/contacts/{email}": "agent.contact.remove",
    "POST /api/v1/agents/{agent_id}/conversation/read": "exempt:noise",
    "POST /api/v1/agents/{agent_id}/conversation/unread": "exempt:noise",
    "POST /api/v1/agents/{agent_id}/topics": "agent.topic.create",
    "PATCH /api/v1/agent-threads/{session_id}": "agent.topic.update",
    "POST /api/v1/agent-threads/{session_id}/continue": "agent.topic.continue",
    "DELETE /api/v1/agent-threads/{session_id}": "agent.topic.delete",
    "POST /api/v1/agent-threads/{session_id}/read": "exempt:noise",
    "POST /api/v1/agent-posts": "agent.thread.post",
    "POST /api/v1/agent-messages": "agent.message.send",
    "POST /api/v1/chat-channels": "chat_channel.create",
    "PATCH /api/v1/chat-channels/{channel_id}": "chat_channel.update",
    "DELETE /api/v1/chat-channels/{channel_id}": "chat_channel.delete",
    "POST /api/v1/chat-channels/{channel_id}/members": "chat_channel.member_add",
    "PATCH /api/v1/chat-channels/{channel_id}/members/{member_user_id}": "chat_channel.member_role",
    "DELETE /api/v1/chat-channels/{channel_id}/members/{member_user_id}": "chat_channel.member_remove",
    "POST /api/v1/chat-channels/{channel_id}/threads": "chat_channel.thread_create",
    "PATCH /api/v1/chat-channel-threads/{thread_id}": "chat_channel.thread_update",
    "POST /api/v1/chat-channel-threads/{thread_id}/messages": "chat_channel.message_post",
    "POST /api/v1/chat-channel-turns/{turn_id}/stop": "chat_channel.turn_stop",
    "POST /api/v1/chat-channel-threads/{thread_id}/read": "exempt:noise",
    "PUT /api/v1/agents/{agent_slug}/allow-in-channels": "agent.allow_in_channels",
    "POST /api/admin/chat-channels/{channel_id}/archive": "chat_channel.admin_archive",
    "DELETE /api/admin/chat-channels/{channel_id}": "chat_channel.admin_delete",
    "POST /api/v1/chat-channels/{channel_id}/contributions": "chat_channel.contribution_add",
    "PATCH /api/v1/chat-channels/{channel_id}/contributions/{contribution_id}": "chat_channel.contribution_update",
    "DELETE /api/v1/chat-channels/{channel_id}/contributions/{contribution_id}": "chat_channel.contribution_withdraw",
    "POST /api/v1/chat-channels/{channel_id}/contributions/{contribution_id}/approve": "chat_channel.contribution_approve",
    "POST /api/v1/chat-channels/{channel_id}/contributions/{contribution_id}/reject": "chat_channel.contribution_reject",
    "PUT /api/v1/chat-channels/{channel_id}/context-policy": "chat_channel.context_policy",
    "POST /api/v1/chat-channels/{channel_id}/context-blocks": "chat_channel.context_block",
    "DELETE /api/v1/chat-channels/{channel_id}/context-blocks/{kind}/{ref_id}": "chat_channel.context_unblock",
    "POST /api/v1/channel-seat/context/{contribution_id}/call": "chat_channel.contribution_use",
    "POST /api/v1/chat-channels/{channel_id}/contributions/batch": "chat_channel.contribution_add",
    "POST /api/v1/chat-channels/{channel_id}/contributions/copy": "chat_channel.contribution_copy",
    "PUT /api/v1/chat-channels/{channel_id}/contributions/{contribution_id}/guard-rails": "chat_channel.guard_rails_update",
    "POST /api/v1/collaborative-sessions": "collaborative_session.create",
    "POST /api/v1/collaborative-sessions/{session_id}/invitations": "collaborative_session.invite",
    "POST /api/v1/collaborative-sessions/{session_id}/invitations/{invitation_id}/accept": "collaborative_session.accept",
    "POST /api/v1/collaborative-sessions/{session_id}/invitations/{invitation_id}/decline": "collaborative_session.decline",
    "DELETE /api/v1/collaborative-sessions/{session_id}/invitations/{invitation_id}": "collaborative_session.invitation_cancel",
    "PUT /api/v1/collaborative-sessions/{session_id}/guard-rails/me": "collaborative_session.guard_rails_update",
    "POST /api/v1/collaborative-sessions/{session_id}/guard-rail-questions/{question_id}/answer": "collaborative_session.guard_rail_answer",
    "POST /api/v1/channel-seat/collab/artifact": "collaborative_session.artifact_create",
    "PUT /api/v1/channel-seat/collab/artifact": "collaborative_session.artifact_update",
    "POST /api/v1/channel-seat/collab/post-to-main": "collaborative_session.post_to_main",
    "POST /api/v1/channel-seat/collab/message-session": "collaborative_session.message_session",
    "POST /api/v1/channel-seat/collab/requests": "collaborative_session.request_create",
    "POST /api/v1/channel-seat/collab/requests/{request_id}/done": "collaborative_session.request_done",
    "POST /api/v1/me/guard-rails": "guard_rail.create",
    "POST /api/v1/me/guard-rails/suggest": "guard_rail.suggest",
    "PATCH /api/v1/me/guard-rails/{rail_id}": "guard_rail.update",
    "DELETE /api/v1/me/guard-rails/{rail_id}": "guard_rail.retire",
    "POST /api/v1/agents/{agent_id}/standing-instructions": "standing_instruction.add",
    "PATCH /api/v1/agents/{agent_id}/standing-instructions/{instruction_id}": "standing_instruction.update",
    "DELETE /api/v1/agents/{agent_id}/standing-instructions/{instruction_id}": "standing_instruction.remove",
    "POST /api/v1/agents/{agent_id}/standing-instruction-revisions/{revision_id}/undo": "standing_instruction.undo",
    "PUT /api/v1/agents/{agent_id}/standing-instructions/{instruction_id}/sharing": "standing_instruction.share",
    "DELETE /api/v1/agents/{agent_id}/standing-instructions/{instruction_id}/sharing": "standing_instruction.unshare",
    "POST /api/v1/standing-instruction-captures": "standing_instruction.capture",
    "POST /api/v1/sessions/{session_id}/messages": "agent.session.message",
    "POST /api/v1/sessions/{session_id}/approvals/{request_id}": "agent.session.approval",
    "POST /api/v1/sessions/{session_id}/questions/{request_id}": "agent.session.question",
    # -- app.api.agent_webhooks ------------------------------------------------
    "DELETE /api/v1/agents/{slug}/webhooks/{webhook_id}": "agent.webhook.delete",
    "POST /api/v1/agents/{slug}/webhooks": "agent.webhook.create",
    # -- app.api.admin_agents --------------------------------------------------
    "DELETE /api/admin/agents/{agent_id}": "agent.admin_delete",
    "POST /api/admin/agents/{agent_id}/revoke-tokens": "agent.admin_tokens_revoke",
    "POST /api/admin/agents/{agent_id}/transfer-ownership": "agent.admin_transfer",
    # -- app.api.agents_admin --------------------------------------------------
    "DELETE /api/v1/agents/{agent_id}": "agent.delete",
    "POST /api/v1/agents/{agent_id}/memories": "agent.memory.create",
    "POST /api/me/agent/instructions": "standing_instruction.add",
    "PUT /api/me/agent/about": "chief_of_staff.about.update",
    "POST /api/notifications/read-all": "notification.read_all",
    "POST /api/notifications/seen": "notification.seen",
    "POST /api/notifications/{notification_id}/read": "notification.read",
    "POST /api/notifications/{notification_id}/unread": "notification.unread",
    "DELETE /api/notifications/{notification_id}": "notification.delete",
    "DELETE /api/notifications": "notification.delete_read",
    "DELETE /api/v1/agents/{agent_id}/memories/{memory_id}": "agent.memory.delete",
    "PATCH /api/v1/agents/{agent_id}/memories/{memory_id}": "agent.memory.dynamic",
    "POST /api/v1/agents/{agent_id}/memories/{memory_id}/promotion-draft": "agent.memory.promotion_draft",
    "POST /api/v1/agents": "agent.create",
    "POST /api/v1/conversational-agents": "agent.create",
    "POST /api/v1/conversational-agents/{agent_id}/undo": "agent.delete",
    "POST /api/v1/conversational-agents/{agent_id}/undo-in-chat": "agent.delete",
    "PUT /api/v1/chat-connections/{source_id}/agent": "agent.update",
    "DELETE /api/v1/chat-connections/{source_id}/agent": "agent.update",
    "POST /api/v1/connection-access-requests": "connection.access_request.create",
    "PATCH /api/admin/connection-access-requests/{request_id}": "connection.access_request.decide",
    "POST /api/v1/agents/{agent_id}/duplicate": "agent.duplicate",
    "POST /api/v1/agents/{agent_id}/template": "agent.save_template",
    "PATCH /api/v1/agent-templates/{template_id}": "agent_template.edit",
    "POST /api/v1/agent-templates/{template_id}/update-from-agent": "agent_template.update_from_agent",
    "DELETE /api/v1/agent-templates/{template_id}": "agent_template.delete",
    "POST /api/v1/agents/{agent_id}/tokens": "agent.token_create",
    "PUT /api/v1/agents/{agent_id}": "agent.update",
    "PUT /api/v1/agents/{agent_id}/scope": "agent.scope_update",
    "PUT /api/v1/agents/{agent_id}/avatar": "agent.avatar.set",
    "PUT /api/me/preferences/admin-tools/agents/{agent_id}": "agent.admin_tools.update",
    "DELETE /api/v1/agents/{agent_id}/avatar": "agent.avatar.reset",
    "PUT /api/me/home/layout": "home.layout.save",
    "DELETE /api/me/home/layout": "home.layout.reset",
    "POST /api/me/home/day/brief": "home.day.brief",
    "POST /api/me/home/pins": "home.pin.add",
    "POST /api/me/home/pins/from-query": "home.pin.add",
    "POST /api/me/home/pins/usage": "home.pin.add",
    "POST /api/me/home/pins/metric": "home.pin.add",
    "POST /api/me/home/pins/app": "home.pin.add",
    "PUT /api/me/home/pins/order": "home.pin.reorder",
    "DELETE /api/me/home/pins/{pin_id}": "home.pin.remove",
    "POST /api/nav-pins": "nav_pin.created",
    "DELETE /api/nav-pins/{pin_id}": "nav_pin.removed",
    "PUT /api/app-menu/{slug}": "data_app.menu_section.set",
    "DELETE /api/app-menu/{slug}": "data_app.menu_section.remove",
    "PUT /api/v1/agents/{agent_id}/instruction-artifact": "agent.instructions.bind_artifact",
    "POST /api/v1/agents/{agent_id}/instruction-revisions/{revision_id}/restore": "agent.instructions.restore",
    "DELETE /api/v1/agents/{agent_id}/instruction-artifact": "agent.instructions.unbind_artifact",
    "PUT /api/v1/agents/{agent_id}/voice-settings": "agent.voice_settings.update",
    "POST /api/v1/agents/{slug}/voice/ticket": "voice.call.ticket",
    "POST /api/voice/twilio/incoming": "voice.twilio.incoming",
    "POST /api/voice/twilio/status": "voice.twilio.status",
    "POST /api/voice/twilio/outbound/opening": "voice.twilio.opening",
    "POST /api/voice/twilio/extension": "voice.twilio.extension",
    "POST /api/voice/twilio/pin": "voice.twilio.pin",
    "PUT /api/v1/agents/{agent_id}/tool-approvals": "agent.tool_approvals.update",
    "PUT /api/v1/agents/{agent_id}/execution-profile": "agent.execution_profile.update",
    # -- app.api.agent_credentials ---------------------------------------------
    "PUT /api/v1/agents/{agent_id}/credentials/{kind}/{ref}": "agent.credential.set",
    "DELETE /api/v1/agents/{agent_id}/credentials/{kind}/{ref}": "agent.credential.delete",
    # -- app.api.authoring_suggestions -----------------------------------------
    "POST /api/admin/authoring-suggestions/{sid}/approve": "authoring_suggestion.approved",
    "POST /api/admin/authoring-suggestions/{sid}/reject": "authoring_suggestion.dynamic",
    "POST /api/studio/suggestions": "authoring_suggestion.submit",
    # -- app.api.bq_metadata_refresh -------------------------------------------
    "POST /api/admin/run-bq-metadata-refresh": "run_bq_metadata_refresh",
    "POST /api/v2/metadata-cache/refresh": "metadata_cache.refresh_table",
    # -- app.api.broker --------------------------------------------------------
    "POST /api/broker/agnes-api": "broker_admin_route_rejected",
    "POST /api/broker/copilot-background": "agent.background_run.request",
    "POST /api/broker/agnes-foundation": "broker_ticket_scope_mismatch",
    "POST /api/broker/agnes-mcp": "broker_admin_route_rejected",
    "POST /api/broker/anthropic": "broker_llm_auth_failure",
    "POST /api/broker/anthropic/{subpath:path}": "broker_llm_auth_failure",
    "POST /api/broker/data-apps": "broker_admin_route_rejected",
    "POST /api/broker/openai/chat/completions": "broker_ticket_scope_mismatch",
    "POST /api/broker/openai/responses": "broker_ticket_scope_mismatch",
    "POST /api/broker/data-apps.git/{slug}/{path:path}": "broker_data_apps_git_rejected",
    # Git broker for agents (§D). The handler writes its own row
    # (`agent.git.fetch` for upload-pack, `agent.git.push` for receive-pack,
    # incl. refusals); the middleware never can — a ticket is no user auth.
    "POST /api/broker/git/{host}/{owner}/{repo}/{path:path}": "agent.git.push",
    # -- app.api.cache_warmup --------------------------------------------------
    "POST /api/admin/cache-warmup/run": "cache_warmup.run",
    # -- app.api.catalog -------------------------------------------------------
    "POST /api/catalog/profile/{table_name}/refresh": "catalog.profile_refresh",
    # -- app.api.chat ----------------------------------------------------------
    "DELETE /api/chat/sessions/{chat_id}": "chat.session.archive",
    "DELETE /api/chat/sessions/{chat_id}/permanent": "chat.session.delete",
    "POST /api/chat/sessions": "chat.session.create",
    "POST /api/chat/admin-changes/{change_id}/decision": "chat.admin_change.approve",
    "POST /api/chat/sessions/{chat_id}/outside-content/clear": "chat.outside_content.clear",
    "POST /api/chat/sessions/{chat_id}/feedback": "chat.feedback",
    "PUT /api/chat/sessions/{chat_id}/reactions": "chat.reaction.set",
    "POST /api/chat/sessions/{chat_id}/next-actions/accept": "exempt:noise",
    # Handler-written (the resource is the NEW session, which the middleware
    # cannot derive from the path).
    "POST /api/chat/sessions/{chat_id}/open-in-full-chat": "chat.session.open_in_full_chat",
    "POST /api/chat/sessions/{chat_id}/prepare": "chat.session.prepare",
    "POST /api/chat/sessions/{chat_id}/continue-without-plugins": "chat.session.without_plugins",
    "POST /api/chat/sessions/{chat_id}/ticket": "chat.session.ticket",
    "POST /api/chat/sessions/{chat_id}/turns/cancel": "chat.turn.cancel",
    "POST /api/chat/status/ticket": "chat.status.ticket",
    "PUT /api/chat/journey": "chat.journey_update",
    "PUT /api/chat/sessions/{chat_id}/archived": "chat.session.archive",
    "PUT /api/chat/sessions/{chat_id}/pin": "chat.session.pin_set",
    "PUT /api/chat/sessions/{chat_id}/title": "chat.session.title_update",
    "PUT /api/chat/sessions/{chat_id}/model": "chat.session.model_set",
    # -- app.api.chat_session_files --------------------------------------------
    "POST /api/chat/sessions/{chat_id}/files/save-artefact": "chat.session_file.save_artefact",
    # -- app.api.chat_uploads --------------------------------------------------
    "POST /api/chat/uploads": "chat.upload",
    "POST /api/chat/uploads/{upload_id}/attach": "chat.upload.attach",
    # -- app.api.claude_md -----------------------------------------------------
    "DELETE /api/admin/workspace-prompt-template": "workspace_prompt_template.reset",
    "POST /api/admin/workspace-prompt-template/preview": "workspace_prompt_template.preview",
    "PUT /api/admin/workspace-prompt-template": "workspace_prompt_template.update",
    # -- app.api.cli_auth ------------------------------------------------------
    "POST /cli/auth/exchange": "cli_auth.token_minted",
    "POST /cli/auth/rescope-surface": "cli_auth.surface_rescoped",
    "POST /cli/auth/start": "cli_auth.code_issued",
    # -- app.api.collections ---------------------------------------------------
    "DELETE /api/collections/{collection_id}": "collection.delete",
    "DELETE /api/collections/{collection_id}/files/{file_id}": "collection.file_delete",
    "PATCH /api/collections/{collection_id}": "collection.update",
    "POST /api/collections": "collection.create",
    "POST /api/collections/{collection_id}/document-counts": "collection.search",
    "POST /api/collections/{collection_id}/exhaustive-query": "collection.search",
    "POST /api/collections/{collection_id}/files": "collection.file_add",
    "POST /api/collections/{collection_id}/files/{file_id}/move": "collection.file_move",
    "POST /api/collections/{collection_id}/files/{file_id}/reingest": "collection.file_reingest",
    "POST /api/collections/{collection_id}/folder-reindex": "collection.folder_reindex_requested",
    # -- app.api.cowork_bundle -------------------------------------------------
    "DELETE /api/user/setup-tokens/{token_id}": "setup_token.revoke",
    "POST /api/auth/exchange-setup-token": "setup_token.exchange",
    "POST /api/user/cowork-bundle": "cowork_bundle.generate",
    # -- app.api.data_apps -----------------------------------------------------
    "DELETE /api/data-apps/{slug}": "data_app.delete",
    "DELETE /api/data-apps/{slug}/drafts/{draft_slug}": "data_app.draft_delete",
    # Primary/success action. The same route also writes
    # `data_app.data_identity_changed` when the body flips `data_identity`
    # (owner|viewer — app/api/data_apps.py::patch_data_app); the handler
    # always writes its own row(s), so the fallback here is never used.
    "PATCH /api/data-apps/{slug}": "data_app.set_description",
    # The primary/success action. The `repo_mode='linked'` branch (#2345)
    # writes its own cataloged `data_app.link_create` row instead — a
    # different domain effect (a catalogue entry for an app running
    # elsewhere, no repo and no container), and the posture contract names
    # one action per route, not one per branch.
    "POST /api/data-apps": "data_app.create",
    "POST /api/data-apps/reap-idle": "data_app.reap_idle",
    "POST /api/admin/data-apps/{slug}/transfer-ownership": "data_app.transfer_ownership",
    "POST /api/data-apps/{slug}/ownership-offers": "data_app.ownership.offer",
    "POST /api/data-app-ownership-offers/{offer_id}/accept": "data_app.ownership.offer_accept",
    "POST /api/data-app-ownership-offers/{offer_id}/decline": "data_app.ownership.offer_decline",
    "POST /api/data-app-ownership-offers/{offer_id}/cancel": "data_app.ownership.offer_cancel",
    "POST /api/admin/data-apps/gc": "data_app.gc_run",
    "POST /api/admin/data-apps/autoscaling/passes": "data_app.autoscaling_run",
    # apps-runner's own report-back channel (Wave 2 — Task 3): a single route
    # that emits whichever of the three container-lifecycle actions the
    # runner reports (up/stop/resume) — see app/api/data_apps.py's
    # `record_runner_event`. Named for the primary/most-common branch, same
    # multi-action convention documented above (e.g. user.activate/
    # deactivate both -> "user.update").
    "POST /api/data-apps/runner-events": "data_app.container_up",
    "POST /api/data-apps/{slug}/deploy": "data_app.deploy",
    "POST /api/data-apps/{slug}/drafts": "data_app.draft_create",
    "POST /api/data-apps/{slug}/drafts/{draft_slug}/publish": "data_app.draft_publish",
    "POST /api/data-apps/{slug}/git-credential": "data_app.git_credential",
    "POST /api/data-apps/{slug}/preview-grant": "data_app.preview_grant",
    "POST /api/data-apps/{slug}/stop": "data_app.stop",
    "POST /api/data-apps/{slug}/trash": "data_app.trash",
    "POST /api/data-apps/{slug}/restore": "data_app.restore",
    "POST /api/data-apps/purge-trash": "data_app.trash_cleanup",
    "POST /api/data-apps/{slug}/alerts/slack-channels": "data_app.alert_slack_channel_add",
    "DELETE /api/data-apps/{slug}/alerts/slack-channels/{channel_id}": "data_app.alert_slack_channel_remove",
    "POST /api/data-apps/{slug}/alerts/webhooks": "data_app.alert_webhook_add",
    "DELETE /api/data-apps/{slug}/alerts/webhooks/{webhook_id}": "data_app.alert_webhook_remove",
    "POST /api/data-apps/{slug}/alerts/test": "data_app.alerts_test",
    "PUT /api/data-apps/{slug}/alerts": "data_app.alerts_update",
    "PUT /api/data-apps/{slug}/collaborators": "data_app.collaborator_add",
    "PUT /api/data-apps/{slug}/labels": "exempt:self",
    "PUT /api/data-apps/{slug}/secrets": "data_app.secrets_update",
    "PUT /api/data-apps/{slug}/secrets/{name}": "data_app.secret_set",
    "DELETE /api/data-apps/{slug}/secrets/{name}": "data_app.secret_unset",
    "POST /api/data-apps/{slug}/secrets/copy-from-live": "data_app.secrets_copy",
    # -- app.api.data_apps_tables (app-owned tables, task C) --------------------
    # `POST /api/data-apps/compact-tables` (task G): nightly (or manually
    # triggered) compaction sweep over EVERY declared app-owned table across
    # every app — `require_admin`-gated, called by the scheduler whose bearer
    # resolves to a synthetic Admin, same shape as `data_app.reap_idle` above.
    "POST /api/data-apps/compact-tables": "data_app.tables_compact",
    "POST /api/data-apps/rotate-credentials": "data_app.credentials_rotate",
    "DELETE /api/data-apps/{slug}/tables/{table}": "data_app.table_delete",
    "POST /api/data-apps/{slug}/tables/{table}/rows": "data_app.table_rows_append",
    "PUT /api/data-apps/{slug}/tables/{table}": "data_app.table_declare",
    "POST /api/data-apps/{slug}/views/{view}/read": "data_app.agent_view_read",
    "POST /api/data-apps/{slug}/actions/{action}/call": "data_app.agent_action_call",
    "POST /api/data-apps/{slug}/ui-commands": "data_app.agent_ui_command",
    "POST /api/data-apps/{slug}/ui-commands/{command_id}/result": "exempt:noise",
    "PUT /api/data-apps/{slug}/agent-access": "data_app.agent_access_set",
    "PUT /api/data-apps/{slug}/notifications/{key}": "data_app.notification_sent",
    "DELETE /api/data-apps/{slug}/notifications/{key}": "data_app.notification_closed",
    "POST /api/data-apps/{slug}/agent-access/sync": "data_app.agent_access_synced",
    "PUT /api/data-apps/{slug}/files/{path:path}": "data_app.file_put",
    "DELETE /api/data-apps/{slug}/files/{path:path}": "data_app.file_delete",
    "POST /api/data-apps/{slug}/deployments/{deployment_id}/rollback": "data_app.rollback",
    "POST /api/data-apps/{slug}/deployments/{deployment_id}/approve": "data_app.deployment_approve",
    "PATCH /api/data-apps/{slug}/deployments/{deployment_id}": "data_app.deployment_note",
    "POST /api/data-apps/{slug}/deployments/{deployment_id}/unapprove": "data_app.deployment_unapprove",
    "POST /api/data-apps/{slug}/jobs/{name}/runs": "data_app.job_run",
    "PUT /api/admin/data-app-files-secrets/{name}": "data_app_files.secret.set",
    "DELETE /api/admin/data-app-files-secrets/{name}": "data_app_files.secret.clear",
    # -- app.api.data_apps_git -------------------------------------------------
    # Same fetch-vs-push shape as app.marketplace_server.git_router above,
    # applied to one app's own repo instead of the aggregated marketplace.
    "POST /data-apps.git/{slug}/{path:path}": "data_app.git_fetch",
    "POST /knowledge-repository.git/{path:path}": "knowledge_repository.fetched",
    "POST /api/me/knowledge-repository": "knowledge_repository.created",
    "DELETE /api/me/knowledge-repository": "knowledge_repository.deleted",
    "PUT /api/me/knowledge-repository/local-only-paths": "knowledge_repository.local_only_paths_set",
    "DELETE /api/admin/users/{user_id}/knowledge-repository": "knowledge_repository.erased",
    "POST /api/me/knowledge-repository/lease": "knowledge_repository.lease_acquired",
    "POST /api/me/knowledge-repository/lease/renew": "knowledge_repository.lease_renewed",
    "DELETE /api/me/knowledge-repository/lease": "knowledge_repository.lease_released",
    "POST /api/me/knowledge-repository/capture/backfill": "knowledge_repository.capture_backfill_started",
    "POST /api/v1/me/knowledge-repository/shares/stop": "knowledge_repository.share_stopped",
    "POST /api/v1/me/knowledge-repository/shares/clear-stop": "knowledge_repository.share_stop_cleared",
    "POST /api/broker/knowledge-repository/{path:path}": "knowledge_repository.fetched",
    "POST /api/broker/knowledge-repository/lease": "knowledge_repository.lease_acquired",
    "DELETE /api/broker/knowledge-repository/lease": "knowledge_repository.lease_released",
    # -- app.api.data_apps_proxy -----------------------------------------------
    # The legacy path-based app proxy forwards arbitrary non-GET calls into a
    # user's own running container; one shared action across all four verbs
    # ("traffic reached this app") — the GET-side / windowed-dedup "who used
    # which data app" concept belongs to app.data_apps_subdomain, not here.
    "DELETE /apps/{slug}/{path:path}": "data_app.proxy_mutation",
    "PATCH /apps/{slug}/{path:path}": "data_app.proxy_mutation",
    "POST /apps/{slug}/{path:path}": "data_app.proxy_mutation",
    "PUT /apps/{slug}/{path:path}": "data_app.proxy_mutation",
    # -- app.api.data_packages -------------------------------------------------
    "DELETE /api/admin/data-packages/{pkg_id}": "data_package.delete",
    "DELETE /api/admin/data-packages/{pkg_id}/quality-report": "data_package.quality_report.delete",
    "DELETE /api/admin/data-packages/{pkg_id}/tables/{table_id}": "data_package.remove_table",
    "DELETE /api/admin/data-packages/{pkg_id}/tools/{tool_id}": "data_package.remove_tool",
    "POST /api/admin/data-packages": "data_package.create",
    "POST /api/admin/data-packages/{pkg_id}/restore": "data_package.restore",
    "POST /api/admin/data-packages/{pkg_id}/tables": "data_package.add_table",
    "POST /api/admin/data-packages/{pkg_id}/tools": "data_package.add_tool",
    "PUT /api/admin/data-packages/{pkg_id}": "data_package.update",
    "PUT /api/admin/data-packages/{pkg_id}/quality-report": "data_package.quality_report.set",
    "POST /api/data-packages/{slug}/access-requests": "package_access_request.create",
    "POST /api/admin/data-packages/access-requests/decision": "package_access_request.decide",
    "PUT /api/admin/access-requests/webhook-secret": "access_requests.webhook_secret.update",
    "DELETE /api/admin/access-requests/webhook-secret": "access_requests.webhook_secret.update",
    # -- app.api.db_state ------------------------------------------------------
    "POST /api/admin/db/cancel/{job_id}": "db_migration.cancel",
    "POST /api/admin/db/migrate": "db_migration.start",
    # -- app.api.entity_builder ------------------------------------------------
    "POST /api/store/entities/builder/preview-agent": "store.entity_builder_preview_agent",
    "POST /api/store/entities/builder/turn": "store.entity_builder_turn",
    # -- app.api.graph ---------------------------------------------------------
    # Retired `/api/facts/*` aliases (app/api/graph.py::legacy_router) are the
    # SAME handlers, so they carry the SAME audit posture. Removed with 0138.
    "DELETE /api/facts/corrections/{subject_kind}/{subject_id}": "graph.correction.delete",
    "POST /api/admin/facts/stats/rebuild": "graph.stats.rebuild",
    "POST /api/facts/aggregate": "graph.aggregate",
    "POST /api/facts/edges": "graph.edges",
    "POST /api/facts/ingest": "graph.ingest",
    "POST /api/facts/neighbors": "graph.neighbors",
    "POST /api/facts/search": "graph.search",
    "PUT /api/facts/corrections/{subject_kind}/{subject_id}": "graph.correction.upsert",
    "DELETE /api/graph/corrections/{subject_kind}/{subject_id}": "graph.correction.delete",
    "POST /api/graph/aggregate": "graph.aggregate",
    "POST /api/graph/edges": "graph.edges",
    "POST /api/graph/ingest": "graph.ingest",
    "POST /api/graph/neighbors": "graph.neighbors",
    "POST /api/graph/search": "graph.search",
    "PUT /api/graph/corrections/{subject_kind}/{subject_id}": "graph.correction.upsert",
    # -- app.api.initial_workspace ---------------------------------------------
    "DELETE /api/admin/initial-workspace": "initial_workspace.delete",
    "POST /api/admin/initial-workspace": "initial_workspace.register",
    "POST /api/admin/initial-workspace/sync": "initial_workspace.sync",
    # Shares `_do_sync` (and its `initial_workspace.sync` action) with the
    # manual route above; the only path where this middleware actually fires
    # is the "not configured, short-circuit" skip, which performs no sync at
    # all but is still a real, attributable no-op reachable by this route.
    "POST /api/admin/initial-workspace/sync-if-configured": "initial_workspace.sync",
    "POST /api/initial-workspace/applied": "initial_workspace.applied",
    # -- app.api.jira_webhooks -------------------------------------------------
    "POST /webhooks/jira": "webhook.jira_received",
    # -- app.api.jobs ----------------------------------------------------------
    "POST /api/jobs": "job.enqueue",
    # -- app.api.keboola_login_projects ----------------------------------------
    "POST /api/auth/keboola/projects": "keboola.projects_import",
    "POST /api/knowledge/reports": "knowledge_report.sent",
    "POST /api/knowledge/reports/{report_id}/resolution": "knowledge_report.resolved",
    # -- app.api.knowledge_digests ---------------------------------------------
    "DELETE /api/admin/knowledge-digests/{digest_id}": "knowledge_digest.delete",
    "POST /api/admin/knowledge-digests": "knowledge_digest.create",
    "PUT /api/admin/knowledge-digests/{digest_id}": "knowledge_digest.update",
    # -- app.api.library ---------------------------------------------------
    "DELETE /api/library/{kind}/{item_id:path}/membership": "library.membership_removed",
    "POST /api/library/{kind}/{item_id:path}/membership": "library.membership_added",
    # -- app.api.marketplace ---------------------------------------------------
    "DELETE /api/marketplace/curated/{marketplace_id}/{plugin_name}/install": "marketplace.curated.uninstall",
    "POST /api/marketplace/curated/{marketplace_id}/{plugin_name}/install": "marketplace.curated.install",
    # -- app.api.marketplaces --------------------------------------------------
    "DELETE /api/marketplaces/{marketplace_id}": "marketplace.delete",
    "PATCH /api/marketplaces/{marketplace_id}": "marketplace.update",
    "POST /api/marketplaces": "marketplace.create",
    "POST /api/marketplaces/sync-all": "marketplace.sync_all",
    "POST /api/marketplaces/{marketplace_id}/plugins/{plugin_name}/disable": "marketplace.plugin.disable",
    "POST /api/marketplaces/{marketplace_id}/plugins/{plugin_name}/enable": "marketplace.plugin.enable",
    "POST /api/marketplaces/{marketplace_id}/sync": "marketplace.sync",
    # -- app.api.mcp_builder ---------------------------------------------------
    "POST /api/admin/mcp-sources/builder/turn": "mcp_source.builder_turn",
    # -- app.api.mcp_connect ---------------------------------------------------
    "POST /api/mcp-connect/token": "token.create",
    # -- app.api.mcp_oauth_connect ---------------------------------------------
    "DELETE /api/mcp/sources/{source_id}/oauth/connection": "mcp_source.oauth_disconnect",
    "DELETE /api/source-credentials/{connection}": "source_access.disconnect",
    # -- app.api.mcp_passthrough -----------------------------------------------
    "POST /api/mcp/passthrough/tools/{tool_id}/call": "mcp.passthrough_call",
    # -- app.api.mcp_per_table -------------------------------------------------
    "POST /api/mcp/query-table/{table_id}": "query.table_scoped",
    # -- app.api.mcp_streamable ------------------------------------------------
    "DELETE /api/mcp/http": "mcp_streamable.session_delete",
    "POST /api/mcp/http": "mcp_streamable.request",
    # -- app.api.mcp_user_secrets ----------------------------------------------
    "DELETE /api/mcp/sources/{source_id}/my-secret": "mcp_user_secret.clear",
    "POST /api/mcp/sources/{source_id}/my-secret/test": "mcp_user_secret.test",
    "PUT /api/mcp/sources/{source_id}/my-secret": "mcp_user_secret.set",
    # -- app.api.me ------------------------------------------------------------
    "PATCH /api/me/display-name": "user_display_name_updated",
    "POST /api/me/elevation": "admin_elevation_paused",
    "POST /api/me/onboarded": "user_onboarded",
    "POST /api/me/journey/use-anywhere": "exempt:noise",
    "POST /api/me/setup-code": "setup_code_minted",
    "POST /api/me/sharepoint-access/membership-refresh": "sharepoint.membership_refresh_self",
    # -- app.api.memory --------------------------------------------------------
    "PATCH /api/memory/proposals/{proposal_id}": "memory.proposal_decide",
    "POST /api/memory/proposals/{proposal_id}/evaluations": "memory_check.evaluation_requested",
    "POST /api/memory/items/{item_id}/retire": "memory.item_retire",
    "PUT /api/memory/proposals/{proposal_id}/statement": "memory.proposal_statement_edited",
    "POST /api/memory/proposals/{proposal_id}/retargeting": "memory.proposal_retargeted",
    "POST /api/memory/autopilot/runs": "memory.autopilot_run",
    "POST /api/memory/autopilot/widenings": "memory.reach_widening_run",
    "POST /api/memory/proposals/{proposal_id}/merge": "memory.proposals_merged",
    "PUT /api/memory/proposals/{proposal_id}/cosign": "memory.proposal_cosign",
    "POST /api/memory/proposals/{proposal_id}/promotion": "memory.source_gap_promoted",
    "POST /api/memory/open-questions/{question_id}/answer": "memory.open_question_answered",
    "POST /api/chat/{chat_id}/question-offer": "memory.question_offer_requested",
    "POST /api/chat/{chat_id}/decision-offer": "decision.offer_requested",
    "POST /api/decision-offers/items/{item_id}": "decision.offer_opened",
    "POST /api/decision-offers/{offer_id}/answer": "decision.offer_answered",
    "POST /api/decision-offers/{offer_id}/not-sure": "decision.offer_not_sure",
    "POST /api/decision-offers/{offer_id}/not-me": "decision.offer_not_me",
    "POST /api/decision-offers/{offer_id}/ask": "decision.offer_forwarded",
    "POST /api/decision-offers/stop": "decision.offers_preference",
    "POST /api/decision-offers/claude-code/shown": "decision.offer_shown_claude_code",
    "POST /api/question-offers/{ask_id}/answer": "memory.question_offer_answered",
    "POST /api/question-offers/{ask_id}/not-me": "memory.question_offer_declined",
    "PUT /api/me/preferences/question-offers": "user.question_offers.update",
    "PUT /api/memory/open-questions/{question_id}/dismissal": "memory.open_question_dismissed",
    "POST /api/memory/open-questions/{question_id}/draft": "memory.open_question_draft",
    "POST /api/memory/open-questions/{question_id}/resolution": "memory.open_question_resolved",
    "DELETE /api/memory/open-questions/{question_id}/dismissal": "memory.open_question_reopened",
    "POST /api/memory/open-questions/merge": "memory.open_questions_merged",
    "POST /api/memory/question-asks/{ask_id}/answer": "memory.question_ask_answered",
    "POST /api/memory/question-asks/{ask_id}/not-me": "memory.question_ask_passed",
    "POST /api/memory/question-asks/{ask_id}/dismissal": "memory.question_ask_dismissed",
    "POST /api/memory/question-asks/{ask_id}/decision-owners": "memory.question_ask_passed_to_owners",
    "POST /api/memory/proposals/{proposal_id}/decision-owners": "memory.proposal_passed_to_owners",
    "PUT /api/memory/open-questions/{question_id}/split": "memory.open_question_split",
    "DELETE /api/memory/open-questions/{question_id}/split": "memory.open_question_unsplit",
    "PUT /api/memory/open-questions/{question_id}/domain": "memory.open_question_domain_set",
    "PUT /api/memory/source-gaps/{gap_id}/domain": "memory.source_gap_domain_set",
    "POST /api/memory/source-gaps/domain-confirmations": "memory.source_gap_domains_confirmed",
    "POST /api/memory/open-questions/domain-confirmations": "memory.open_question_domains_confirmed",
    "POST /api/memory/source-gaps/merge": "memory.source_gaps_merged",
    "POST /api/decisions": "decision.record",
    "PATCH /api/decisions/{decision_id}": "decision.update",
    "POST /api/decisions/{decision_id}/supersession": "decision.supersede",
    "POST /api/decisions/{decision_id}/retirement": "decision.retire",
    "POST /api/decisions/{decision_id}/reaffirmation": "decision.reaffirm",
    "POST /api/decisions/{decision_id}/confirmation": "decision.confirm",
    "POST /api/decisions/{decision_id}/rejection": "decision.reject",
    "POST /api/decision-requests": "decision_request.file",
    "POST /api/decision-requests/{request_id}/confirmation": "decision_request.confirm",
    "DELETE /api/decision-requests/{request_id}": "decision_request.discard",
    "POST /api/decision-requests/{request_id}/votes": "decision_request.vote",
    "PATCH /api/decision-requests/{request_id}": "decision_request.update",
    "POST /api/decision-requests/{request_id}/decision": "decision_request.decide",
    "POST /api/decision-requests/{request_id}/declination": "decision_request.decline",
    "POST /api/decision-requests/{request_id}/withdrawal": "decision_request.withdraw",
    "PUT /api/memory/received/{item_id}/dismissal": "memory.item_dismissed",
    "DELETE /api/memory/received/{item_id}/dismissal": "memory.item_restored",
    "POST /api/memory/received/{item_id}/reports": "memory.item_reported",
    # -- app.api.memory_domain_suggestions -------------------------------------
    "POST /api/admin/memory-domain-suggestions/{sid}/approve": "memory_domain_suggestion.approve",
    "POST /api/admin/memory-domain-suggestions/{sid}/reject": "memory_domain_suggestion.reject",
    "POST /api/memory-domain-suggestions": "memory_domain_suggestion.create",
    # -- app.api.memory_domains ------------------------------------------------
    "DELETE /api/admin/memory-domains/{domain_id}": "memory_domain.delete",
    "POST /api/admin/memory-domains": "memory_domain.create",
    "POST /api/admin/memory-domains/{domain_id}/restore": "memory_domain.restore",
    "PUT /api/admin/memory-domains/{domain_id}": "memory_domain.update",
    # -- app.api.metadata ------------------------------------------------------
    "POST /api/admin/metadata/{table_id}": "table_metadata.save",
    "POST /api/admin/metadata/{table_id}/push": "table_metadata.push",
    # -- app.api.metrics -------------------------------------------------------
    "DELETE /api/admin/metrics/{metric_id:path}": "metric_definition.delete",
    "DELETE /api/admin/metric-owners/{metric_id:path}": "metric.owner_remove",
    "PUT /api/admin/metric-owners/{metric_id:path}": "metric.owner_assign",
    "PUT /api/metric-approvals/{metric_id:path}": "metric.approve",
    "POST /api/cant-answer-reports": "cant_answer_report.file",
    "POST /api/admin/data-requests/{request_id}/resolve": "data_request.resolve",
    "POST /api/admin/data-requests/{request_id}/start": "data_request.start",
    "POST /api/certification-requests": "certification_request.file",
    "POST /api/certification-requests/{request_id}/vote": "certification_request.vote",
    "POST /api/admin/certification-requests/{request_id}/resolve": "certification_request.resolve",
    "PUT /api/metric-approvals/{metric_id:path}/reference": "metric.reference_set",
    "DELETE /api/metric-approvals/{metric_id:path}/reference": "metric.reference_clear",
    "POST /api/certified-queries": "certified_query.create",
    "PATCH /api/certified-queries/{query_id}": "certified_query.update",
    "PUT /api/certified-queries/{query_id}/refresh-policy": "certified_query.refresh_policy_update",
    "DELETE /api/certified-queries/{query_id}": "certified_query.delete",
    "PUT /api/certified-queries/{query_id}/certification": "certified_query.certify",
    "POST /api/certified-queries/{query_id}/certification/revoke": "certified_query.revoke",
    "POST /api/certified-queries/{query_id}/run": "certified_query.run",
    "PUT /api/admin/certified-query-owners/{query_id}": "certified_query.owner_assign",
    "DELETE /api/admin/certified-query-owners/{query_id}": "certified_query.owner_remove",
    "POST /api/admin/certified-queries/{query_id}/check": "certified_query.check_request",
    "POST /api/metric-approvals/{metric_id:path}/revoke": "metric.revoke",
    "PUT /api/metric-approvals/{metric_id:path}/policy": "metric.policy_update",
    "POST /api/admin/metrics": "metric_definition.upsert",
    "POST /api/admin/metrics/import": "metric_definition.import",
    # -- app.api.my_stack ------------------------------------------------------
    "PUT /api/my-stack/curated/{marketplace_id}/{plugin_name}": "my_stack.curated_toggle",
    # -- app.api.news ----------------------------------------------------------
    "POST /api/admin/news/preview": "news_previewed",
    "POST /api/admin/news/publish": "news_published",
    "POST /api/admin/news/unpublish/{version}": "news_unpublished",
    "PUT /api/admin/news/draft": "news_draft_saved",
    # -- app.api.observability -------------------------------------------------
    "DELETE /api/admin/observability/views/{view_id}": "observability_view.delete",
    "POST /api/admin/observability/views": "observability_view.create",
    # -- app.api.ontology ------------------------------------------------------
    "DELETE /api/admin/ontology/drafts/{draft_id}": "ontology_draft.delete",
    "POST /api/admin/ontology/drafts": "ontology_draft.create",
    "POST /api/admin/ontology/drafts/{draft_id}/import": "ontology_draft.import",
    "POST /api/admin/ontology/drafts/{draft_id}/propose": "ontology_draft.propose",
    "POST /api/admin/ontology/drafts/{draft_id}/suggestions/{suggestion_id}/accept": "ontology_draft.suggestion_accept",
    "POST /api/admin/ontology/drafts/{draft_id}/suggestions/{suggestion_id}/dismiss": "ontology_draft.suggestion_dismiss",
    "POST /api/admin/ontology/drafts/{draft_id}/suggestions/{suggestion_id}/restore": "ontology_draft.suggestion_restore",
    "POST /api/admin/ontology/drafts/{draft_id}/save": "ontology_draft.save",
    "POST /api/admin/ontology/dry-run": "ontology_draft.dry_run",
    "PUT /api/admin/ontology/drafts/{draft_id}": "ontology_draft.update",
    # -- app.api.package_builder -----------------------------------------------
    "POST /api/admin/data-packages/builder/turn": "data_package.builder_turn",
    # -- app.api.prompts -------------------------------------------------------
    "PUT /api/admin/agents/{agent_id}/prompt-binding": "agent_prompt.bind",
    "DELETE /api/admin/agents/{agent_id}/prompt-binding": "agent_prompt.unbind",
    "DELETE /api/admin/prompts/{kind}": "prompt.delete",
    "POST /api/admin/prompts/{kind}/bind-git": "prompt.bind_git",
    "POST /api/admin/prompts/{kind}/preview": "prompt.preview",
    "POST /api/admin/prompts/{kind}/source": "prompt.source_set",
    "PUT /api/admin/prompts/{kind}": "prompt.update",
    # -- app.api.query ---------------------------------------------------------
    "POST /api/query": "query.local",
    # -- app.api.query_hybrid --------------------------------------------------
    "POST /api/query/hybrid": "query.hybrid",
    # -- app.api.recipes -------------------------------------------------------
    "DELETE /api/admin/recipes/{recipe_id}": "recipe.delete",
    "POST /api/admin/recipes": "recipe.create",
    "POST /api/admin/recipes/{recipe_id}/restore": "recipe.restore",
    "PUT /api/admin/recipes/{recipe_id}": "recipe.update",
    # -- app.api.scripts -------------------------------------------------------
    "DELETE /api/scripts/{script_id}": "script.delete",
    "POST /api/scripts/deploy": "script.deploy",
    "POST /api/scripts/run": "script.run",
    "POST /api/scripts/run-due": "script_runner.tick",
    "POST /api/scripts/{script_id}/run": "script.run",
    # -- app.api.semantic_feedback ---------------------------------------------
    "POST /api/admin/semantic-feedback/{feedback_id}/resolve": "semantic_feedback.resolved",
    "POST /api/semantic-feedback": "semantic_feedback.submit",
    "POST /api/semantic-feedback/{feedback_id}/resolution": "semantic_feedback.resolved",
    # -- app.api.semantic_layer_coverage ---------------------------------------
    # The coverage-tag pair writes no row of its own — AuditFallbackMiddleware
    # emits the action named here on its behalf (this branch declared it
    # "fallback", a literal Wave 2 — Task 1 retired). The mute pair and the
    # semantic-model package link/unlink pair below do write their own rows.
    "DELETE /api/admin/semantic-layer/mutes/{mute_id}": "semantic_health_mute.delete",
    "DELETE /api/admin/semantic-model/coverage/tags/{tag_id}": "semantic_coverage_tag.delete",
    "POST /api/admin/semantic-layer/mutes": "semantic_health_mute.create",
    "POST /api/admin/semantic-model/coverage/tags": "semantic_coverage_tag.create",
    # -- app.api.semantic_model_builder ------------------------------------------
    "POST /api/semantic-models/builder/turn": "semantic_model.builder_turn",
    # -- app.api.semantic_models -----------------------------------------------
    "DELETE /api/admin/semantic-models/{model_id:path}": "semantic_model.delete",
    "DELETE /api/admin/semantic-sources/{source_id}": "semantic_source.delete",
    "DELETE /api/admin/semantic-sources/{source_id}/secret": "semantic_source.secret.delete",
    "POST /api/admin/semantic-models": "semantic_model.create",
    "POST /api/admin/semantic-sources": "semantic_source.create",
    "POST /api/admin/semantic-sources/{source_id}/sync": "semantic_source.sync",
    "POST /api/admin/semantic-sources/preview": "semantic_source.preview",
    "POST /api/semantic-models/apply": "authoring_suggestion.submit",
    "POST /api/semantic-models/validate-query": "semantic_model.validate_query",
    "PUT /api/admin/semantic-models/{model_id:path}": "semantic_model.update",
    "PUT /api/admin/semantic-sources/{source_id}": "semantic_source.update",
    "PUT /api/admin/semantic-sources/{source_id}/secret": "semantic_source.secret.set",
    # Built on `mf/semantic-layer-v0` in parallel with this wave. The
    # package link/unlink pair, the detach/reattach pair and the sweep each
    # audit themselves under the cataloged action named here (see
    # src/audit_events.py) — declaring them is the cross-check.
    "DELETE /api/admin/semantic-models/{slug}/packages/{package_id}": "semantic_model.unlink_package",
    "POST /api/admin/semantic-auto-draft-sweep": "semantic_auto_draft_sweep",
    "POST /api/admin/semantic-coverage/drafter-access": "semantic_drafter.access_grant",
    "POST /api/admin/semantic-models/{model_id:path}/detach": "semantic_model.detach",
    "PUT /api/admin/semantic-dataset-links": "semantic_dataset_link.set",
    "DELETE /api/admin/semantic-dataset-links": "semantic_dataset_link.clear",
    "POST /api/admin/semantic-models/{model_id:path}/reattach": "semantic_model.reattach",
    "POST /api/admin/semantic-models/{slug}/packages": "semantic_model.link_package",
    "POST /api/admin/semantic-findings": "semantic_finding.submit",
    # -- app.api.semantic_sources_refresh --------------------------------------
    # `run_` prefix keeps the sweep inside SCHEDULER_ACTION_SQL's liveness
    # predicate, same as the other scheduler-triggered endpoints above.
    "POST /api/admin/run-semantic-sources-refresh": "run_semantic_sources_refresh",
    # -- app.api.settings ------------------------------------------------------
    "PUT /api/settings/dataset": "settings.dataset_update",
    # -- app.api.share_requests_admin ------------------------------------------
    "PATCH /api/admin/share-requests/{request_id}": "share_request.decide",
    # -- app.api.sharing -------------------------------------------------------
    "PUT /api/sharing/{resource_type}/{resource_id}": "sharing.state_update",
    "POST /api/sharing/{resource_type}/{resource_id}/declines/seen": "share_request.acknowledged",
    "POST /api/sharing/artifact/{artifact_id}/outcome": "artifact.share.outcome_check",
    # -- app.api.slack ---------------------------------------------------------
    "POST /api/slack/bind": "slack.bind",
    "POST /api/teams/bind": "teams.bind",
    "POST /api/teams/bind/preview": "teams.bind_code.read",
    "POST /api/teams/messages": "teams.activity_received",
    "POST /api/slack/commands": "slack.command_received",
    "POST /api/slack/events": "slack.event_received",
    "POST /api/slack/interactivity": "slack_share",
    # -- app.api.stack ---------------------------------------------------------
    "DELETE /api/stack/artefacts/{corpus_id}": "stack.artefact_remove",
    "DELETE /api/stack/subscription/{resource_type}/{resource_id}": "stack.unsubscribe",
    "POST /api/stack/artefacts/{corpus_id}": "stack.artefact_add",
    "POST /api/stack/subscribe": "stack.subscribe",
    # -- app.api.store ---------------------------------------------------------
    "DELETE /api/store/entities/{entity_id}": "store.entity.archive",
    "DELETE /api/store/entities/{entity_id}/install": "store.entity.uninstall",
    "POST /api/store/entities": "store.entity.create",
    "POST /api/store/entities/dryrun": "store.entity_dryrun",
    "POST /api/store/entities/from-components": "store.entity.create",
    "POST /api/store/entities/from-markdown": "store.entity.create",
    "POST /api/store/entities/content-system": "store.entity.create",
    "POST /api/store/entities/preview": "store.entity_preview",
    "POST /api/store/entities/{entity_id}/install": "store.entity.install",
    "POST /api/store/entities/{entity_id}/rate": "store.entity.rate",
    "POST /api/store/entities/{entity_id}/verification/request": "store.entity.verification.request",
    "POST /api/store/entities/{entity_id}/versions/{version_no}/restore": "store.entity.restore",
    "POST /api/store/import-bundle": "store.bundle.import",
    "PUT /api/store/entities/{entity_id}": "store.entity.update",
    "PUT /api/store/entities/{entity_id}/from-markdown": "store.entity.update",
    "PUT /api/store/entities/{entity_id}/content-system": "store.entity.update",
    "PUT /api/store/entities/{entity_id}/publisher": "store.entity.publisher",
    "PUT /api/store/entities/{entity_id}/verification": "store.entity.verification",
    # -- app.api.store_lint_admin ----------------------------------------------
    "POST /api/admin/store/lint-audit": "run_store_lint_audit",
    "POST /api/admin/store/lint-dismiss": "dismiss_store_lint_finding",
    # -- app.api.sync ----------------------------------------------------------
    "POST /api/sync/pull-confirm": "sync.pull_confirmed",
    "POST /api/sync/settings": "sync.settings_update",
    "POST /api/sync/table-subscriptions": "sync.subscriptions_update",
    "POST /api/sync/cancel": "sync.cancel",
    "POST /api/sync/trigger": "sync.trigger",
    # -- app.api.telegram ------------------------------------------------------
    "POST /api/telegram/unlink": "telegram.unlink",
    "POST /api/telegram/verify": "telegram.bind",
    # -- app.api.tokens --------------------------------------------------------
    "DELETE /auth/admin/tokens/{token_id}": "token.admin_revoke",
    "DELETE /auth/tokens/{token_id}": "token.revoke",
    "POST /auth/tokens": "token.create",
    "POST /auth/tokens/telemetry": "token.create",
    # -- app.api.upload --------------------------------------------------------
    "DELETE /api/upload/sessions/{filename}": "session.retract",
    "PUT /api/upload/private-sessions/{session_id}": "session.private",
    "PUT /api/upload/restricted-sessions/{session_id}": "session.restricted_by_owner",
    "POST /api/upload/artifacts": "artifact.upload",
    "POST /api/upload/audit-events": "audit_events.upload",
    "POST /api/upload/local-md": "local_md.upload",
    "POST /api/upload/sessions": "session.upload",
    # -- app.api.uploads -------------------------------------------------------
    "POST /api/admin/uploads/cover-image": "cover_image.upload",
    # -- app.api.admin_service_accounts (issue #1534) ---------------------------
    "POST /api/admin/service-accounts": "user.service_account_create",
    "POST /api/admin/service-accounts/{service_account_id}/tokens": "token.create",
    "PATCH /api/admin/service-accounts/{service_account_id}": "user.service_account_update",
    # Artifact audience (Task 4, wave 2 spec §2.1/§2.3).
    "PUT /api/admin/service-accounts/{service_account_id}/artifact-audience": "artifact.audience.update",
    "POST /api/own-groups": "user_group.created",
    "POST /api/own-groups/{group_id}/members/remove": "user_group.member_removed",
    "POST /api/own-groups/{group_id}/members/add": "user_group.member_added",
    "DELETE /api/own-groups/{group_id}": "user_group.deleted",
    "POST /api/users/lookup": "user.lookup",
    "PUT /api/service-problems": "service_problem.report",
    "PUT /api/access-policies/{table_id}": "access_policy.set",
    "POST /api/access-policies/context": "access_policy.context.read",
    "PUT /api/admin/service-accounts/{service_account_id}/policy-tables/{table_id}": "access_policy.writer.allow",
    "DELETE /api/admin/service-accounts/{service_account_id}/policy-tables/{table_id}": "access_policy.writer.remove",
    "POST /api/admin/issue-connectors": "issue_connector.create",
    "PATCH /api/admin/issue-connectors/{connector_id}": "issue_connector.update",
    "POST /api/admin/issue-connectors/{connector_id}/token": "issue_connector.token_rotate",
    "POST /api/admin/issue-connectors/{connector_id}/resync": "issue_connector.resync",
    "POST /api/issue-connector/v1/reports": "issue.connector_report_filed",
    "POST /api/issue-connector/v1/comments": "issue.connector_comment_added",
    "POST /api/issue-connector/v1/comments/{comment_id}/uploads": "issue.comment_upload",
    "PUT /api/issue-connector/v1/reports/{report_id}/screenshot": "issue.screenshot",
    "POST /api/issue-connector/v1/resolve": "issue.connector_resolved",
    "POST /api/issue-connector/v1/answer": "issue.connector_answered",
    "POST /api/issue-connector/v1/followups": "issue.connector_followup_added",
    "POST /api/issue-connector/v1/acks": "issue.connector_acked",
    # -- app.api.users ---------------------------------------------------------
    "DELETE /api/users/{user_id}": "user.delete",
    "PATCH /api/users/{user_id}": "user.update",
    "POST /api/users": "user.create",
    "POST /api/users/{user_id}/activate": "user.activate",
    "POST /api/users/{user_id}/identity-relink": "user.identity_relink",
    "POST /api/users/{user_id}/deactivate": "user.deactivate",
    "POST /api/users/{user_id}/email": "user.email_change",
    "POST /api/users/{user_id}/merge": "user.merge",
    "POST /api/users/{user_id}/reset-password": "user.reset_password",
    "POST /api/users/{user_id}/set-password": "user.set_password",
    # -- app.api.v2_scan -------------------------------------------------------
    "POST /api/v2/scan": "snapshot.create",
    "POST /api/v2/scan/estimate": "snapshot.estimate",
    # -- app.api.welcome -------------------------------------------------------
    "DELETE /api/admin/welcome-template": "welcome_template.reset",
    "POST /api/admin/welcome-template/preview": "welcome_template.preview",
    "PUT /api/admin/welcome-template": "welcome_template.update",
    # -- app.api.web_telemetry (#2951 phase 1) ----------------------------------
    # Client-measured chat journey timings — no content, no user id, one row
    # of numbers per sample; there's nothing an admin needs to see PER
    # request beyond what the aggregate read below already answers.
    "POST /api/telemetry/web-journeys": "exempt:noise",
    "POST /api/telemetry/web-events": "exempt:noise",
    "POST /api/otlp/v1/{signal}": "exempt:noise",
    "PUT /api/admin/telemetry/identities/{identity_id}": "telemetry.identity.assign",
    "DELETE /api/admin/telemetry/identities/{identity_id}": "telemetry.identity.unassign",
    # -- app.auth.mcp_oauth ----------------------------------------------------
    "POST /api/mcp/oauth/consent": "mcp_oauth.consent_decision",
    # -- app.auth.providers.email ----------------------------------------------
    "POST /auth/email/send-link": "auth.magic_link_sent",
    "POST /auth/email/send-link/web": "auth.magic_link_sent",
    "POST /auth/email/verify": "login_success",
    "POST /auth/email/verify/confirm": "login_success",
    # -- app.auth.providers.password -------------------------------------------
    "POST /auth/password/change": "password_changed",
    "POST /auth/password/login": "login_success",
    "POST /auth/password/login/web": "login_success",
    "POST /auth/password/reset": "password_reset_requested",
    "POST /auth/password/reset/confirm": "login_success",
    "POST /auth/password/setup": "account_activated",
    "POST /auth/password/setup/confirm": "account_activated",
    "POST /auth/password/setup/request": "setup_link_requested",
    # -- app.auth.router -------------------------------------------------------
    "POST /auth/bootstrap": "bootstrap_completed",
    "POST /auth/refresh-groups": "auth.refresh_groups",
    "POST /auth/token": "token_created",
    # -- app.marketplace_server.git_router -------------------------------------
    # POST serves both git-upload-pack (fetch negotiation) and git-receive-pack
    # (push) through the same handler; fetch is the overwhelmingly common case
    # for this read-mostly bare repo — see marketplace.git_push for the other
    # branch, still a real cataloged row on its own path.
    "POST /marketplace.git/{path:path}": "marketplace.git_fetch",
    # -- app.web.router --------------------------------------------------------
    "POST /auth/logout": "logout",
    "POST /me/profile/refetch-groups": "exempt:debug_dry_run_no_write",
    # Read-only view-as (app/auth/view_as.py). Both handlers write their own
    # row via log_safe — they know the target, which the fallback middleware
    # cannot derive from a form field — so these entries are the cross-check,
    # not the emitter.
    "POST /admin/view-as": "view_as.start",
    "POST /admin/view-as/exit": "view_as.end",
    "POST /api/admin/view-as": "view_as.start",
    # -- app.api.issues (issue reporting, step 1) -------------------------
    "POST /api/issues": "issue.report",
    "POST /api/me/sessions/ratings/{source}/{thread_id}/report": "issue.report",
    "PUT /api/issues/{issue_id}/screenshot": "issue.screenshot",
    "POST /api/issues/{issue_id}/comments": "issue.comment",
    "POST /api/issues/{issue_id}/comments/{comment_id}/uploads": "issue.comment_upload",
    "DELETE /api/issues/{issue_id}/uploads/{upload_id}": "issue.comment_upload_delete",
    "POST /api/admin/issues/{issue_id}/resolve": "issue.resolved",
    "POST /api/issues/{issue_id}/resolve": "issue.resolved",
    "POST /api/issues/{issue_id}/reassign": "issue.reassigned",
    "POST /api/admin/issues/{issue_id}/awaiting-reporter": "issue.awaiting_reporter",
    "POST /api/issues/{issue_id}/awaiting-reporter": "issue.awaiting_reporter",
    "POST /api/issues/{issue_id}/escalate": "issue.escalated",
    "POST /api/issues/{issue_id}/duplicate": "issue.marked_duplicate",
    "POST /api/issues/{issue_id}/participants": "issue.participant_added",
    "DELETE /api/issues/{issue_id}/participants/{participant}": "issue.participant_removed",
    "PUT /api/admin/issue-triage/rubric": "issue.triage_rubric_saved",
    # -- app.api.artifacts / app.api.artifact_comments / design_systems /
    # artifacts_admin (spec 2026-09-15, plan Task 6) -----------------------
    "POST /api/artifacts": "artifact.create",
    "POST /api/artifacts/imports": "artifact.import_requested",
    "PUT /api/ui-previews/{key}/feedback": "ui_preview.feedback_submitted",
    "POST /api/ui-previews/{key}/visit": "exempt:noise",
    "PATCH /api/artifacts/{artifact_id}": "artifact.settings.update",
    "PUT /api/artifacts/{artifact_id}/visibility": "artifact.visibility.update",
    "PUT /api/artifacts/{artifact_id}/password": "artifact.password.set",
    "DELETE /api/artifacts/{artifact_id}/password": "artifact.password.clear",
    "POST /api/artifacts/{artifact_id}/rotate-link": "artifact.link.rotate",
    "PUT /api/artifacts/{artifact_id}/cover": "artifact.cover.set",
    "DELETE /api/artifacts/{artifact_id}/cover": "artifact.cover.clear",
    "PUT /api/artifacts/{artifact_id}/brain": "artifact.brain.add",
    "DELETE /api/artifacts/{artifact_id}": "artifact.trash",
    "POST /api/artifacts/review/trash": "artifact.review.trash",
    "POST /api/artifacts/{artifact_id}/restore": "artifact.restore",
    "DELETE /api/artifacts/{artifact_id}/purge": "artifact.purge",
    "POST /api/artifacts/{artifact_id}/versions": "artifact.version.submit",
    "POST /api/artifacts/{artifact_id}/edits": "artifact.version.submit",
    "PUT /api/artifacts/{artifact_id}/look-lock": "artifact.look_lock.set",
    "DELETE /api/artifacts/{artifact_id}/working-copy": "artifact.working_copy.delete",
    "POST /api/artifacts/{artifact_id}/working-copy/restore": "artifact.working_copy.restore",
    "POST /api/artifacts/{artifact_id}/working-copy/publish": "artifact.version.submit",
    "POST /api/render-jobs": "render.request",
    "DELETE /api/artifacts/{artifact_id}/versions/{number}": "artifact.version.delete",
    "PUT /api/artifacts/{artifact_id}/head": "artifact.head.pin",
    "PUT /api/artifacts/{artifact_id}/space-curation": "artifact.space.curate",
    "PUT /api/artifacts/{artifact_id}/space": "artifact.space.set",
    "PUT /api/artifacts/{artifact_id}/space-members/{member_id}": "artifact.space.member.add",
    "DELETE /api/artifacts/{artifact_id}/space-members/{member_id}": "artifact.space.member.remove",
    "POST /api/artifacts/{artifact_id}/pages": "artifact.page.create",
    "POST /api/artifacts/{artifact_id}/pages/reserved-ids": "artifact.page.id.reserve",
    "POST /api/artifacts/{artifact_id}/pages/{page_id}/versions": "artifact.page.version.create",
    "PUT /api/artifacts/{artifact_id}/pages/{page_id}/sections/{section_id}": "artifact.page.version.create",
    "POST /api/artifacts/{artifact_id}/pages/{page_id}/convert-media": "artifact.page.version.create",
    "DELETE /api/artifacts/{artifact_id}/pages/{page_id}": "artifact.page.trash",
    "POST /api/artifacts/{artifact_id}/pages/{page_id}/restore": "artifact.page.restore",
    "POST /api/artifacts/{artifact_id}/pages/{page_id}/move": "artifact.page.move",
    "PUT /api/artifacts/{artifact_id}/assets": "artifact.asset.uploaded",
    "DELETE /api/artifacts/{artifact_id}/assets/{sha256}": "artifact.asset.deleted",
    "PUT /api/artifacts/{artifact_id}/agent-content-grants/{agent_id}": "artifact.agent_content.grant",
    "DELETE /api/artifacts/{artifact_id}/agent-content-grants/{agent_id}": "artifact.agent_content.revoke",
    "POST /api/artifacts/{artifact_id}/related": "artifact.related.add",
    "DELETE /api/artifacts/{artifact_id}/related/{target_id}": "artifact.related.remove",
    # Compare modal, side by side: mints single-use 120 s codes the reader
    # host redeems instead of its session cookie (a cross-site frame never
    # carries it). A credential issuance, so it is a real action -- the
    # fallback middleware writes the row; the codes themselves never reach
    # `params`. Redemption rides the embed route's own posture below.
    "POST /api/artifacts/{artifact_id}/embed-codes": "artifact.embed_code.create",
    "POST /api/artifacts/sheets": "artifact.sheet.create",
    "POST /api/artifacts/{artifact_id}/sheet/apply": "artifact.sheet.write",
    "POST /api/artifacts/{artifact_id}/sheet/import": "artifact.sheet.import",
    "POST /api/artifacts/{artifact_id}/sheet/publish": "artifact.sheet.publish",
    "POST /api/artifacts/{artifact_id}/sheet/reset": "artifact.sheet.reset",
    "POST /api/artifacts/{artifact_id}/sheet/rebase": "artifact.sheet.rebase",
    "POST /api/artifacts/working-copies": "artifact.working_copy.create",
    "PUT /api/artifacts/working-copies/{working_copy_id}": "exempt:noise",
    "DELETE /api/artifacts/working-copies/{working_copy_id}": "artifact.working_copy.delete",
    "POST /api/artifacts/working-copies/{working_copy_id}/publish": "artifact.working_copy.publish",
    "POST /api/artifacts/working-copies/{working_copy_id}/preview-code": "artifact.working_copy.preview_code",
    "POST /api/artifacts/working-copies/{working_copy_id}/rebase": "artifact.working_copy.rebase",
    "POST /api/artifacts/working-copies/{working_copy_id}/assist": "artifact.working_copy.assist",
    "POST /api/artifacts/working-copies/{working_copy_id}/assist/slides": "artifact.working_copy.assist",
    "POST /api/artifacts/working-copies/{working_copy_id}/assist/summary": "artifact.working_copy.assist",
    "POST /api/artifacts/working-copies/{working_copy_id}/assist/diagram": "artifact.working_copy.assist",
    "POST /api/artifacts/working-copies/{working_copy_id}/assist/message": "artifact.working_copy.assist",
    "POST /api/artifacts/working-copies/{working_copy_id}/assist/{turn_id}/outcome": "artifact.working_copy.assist_outcome",
    "DELETE /api/artifacts/working-copies/{working_copy_id}/assist/chat": "artifact.working_copy.assist_chat_clear",
    # Live data (Task 4, wave 2 spec §2.1/§2.3).
    "PUT /api/artifacts/{artifact_id}/data-settings": "artifact.data_settings.update",
    "POST /api/artifacts/{artifact_id}/data/refresh": "artifact.data.refresh",
    "POST /api/artifacts/{artifact_id}/data/{name}/runs": "artifact.data.filtered_run",
    "POST /api/artifacts/{artifact_id}/code-review/rerun": "artifact.code_review.rerun",
    # Comments — passage and document alike (migration 0156). Each handler
    # writes its own row (thread id, kind, version, size — never the body).
    "POST /api/artifacts/{artifact_id}/comments": "artifact.comment.create",
    "POST /api/artifacts/{artifact_id}/comments/{thread_id}/replies": "artifact.comment.reply",
    "PATCH /api/artifacts/{artifact_id}/comments/{thread_id}": "artifact.comment.status",
    "DELETE /api/artifacts/{artifact_id}/comments/{thread_id}": "artifact.comment.delete",
    "PUT /api/artifacts/{artifact_id}/comments/{thread_id}/reactions": "artifact.comment.react",
    "POST /api/artifacts/{artifact_id}/comment-images": "artifact.comment.image_upload",
    "POST /api/admin/artifacts/{artifact_id}/transfer-ownership": "artifact.ownership.transfer",
    "POST /api/admin/artifact-data-approvals": "artifact.data_approval.granted",
    "POST /api/admin/artifact-data-approvals/{approval_id}/revoke": "artifact.data_approval.revoked",
    "POST /api/admin/artifacts/reassign": "artifact.ownership.bulk_reassign",
    "POST /api/admin/artifacts/{artifact_id}/code-review": "artifact.code_review.override",
    "POST /api/admin/artifacts/{artifact_id}/public-link/off": "artifact.public_link.admin_off",
    "POST /api/admin/artifacts/previews/retry-failed": "artifact.preview.admin_retry",
    # The automatic-summaries switch — one overlay leaf with its own route
    # because the `artifacts` section is not editable as a whole; the handler
    # writes the same row a server-config save does (with the diff).
    "PUT /api/admin/artifacts/summaries": "instance_config.update",
    # The security check's model picker: one real test call through the
    # review's client path. The handler writes its own row (outcome + reason).
    "POST /api/admin/artifacts/code-review/test": "artifact.code_review.model_probe",
    # Wave 2 Task 5 (spec §3): readership + change webhooks.
    "POST /api/artifacts/{artifact_id}/webhooks": "artifact.webhook.create",
    "DELETE /api/artifacts/{artifact_id}/webhooks/{webhook_id}": "artifact.webhook.delete",
    "POST /api/artifacts/{artifact_id}/webhooks/{webhook_id}/test": "artifact.webhook.test",
    # Personal tags: the caller's private labels on an artifact they can
    # read. Tag values are the caller's content and never enter params.
    "PUT /api/artifacts/{artifact_id}/tags": "artifact.tags.update",
    # Readers' watches: a user's own channels and the artifacts routed into
    # them (app.api.artifact_watches). Each handler writes its own row.
    "POST /api/artifacts/{artifact_id}/webhooks/test-url": "artifact.webhook.test_url",
    "POST /api/me/artifact-watch-channels": "artifact.watch_channel.create",
    "PATCH /api/me/artifact-watch-channels/{channel_id}": "artifact.watch_channel.update",
    "DELETE /api/me/artifact-watch-channels/{channel_id}": "artifact.watch_channel.delete",
    "POST /api/me/artifact-watch-channels/{channel_id}/test": "artifact.watch_channel.test",
    "POST /api/artifacts/{artifact_id}/watches": "artifact.watch.create",
    "PATCH /api/artifacts/{artifact_id}/watches/{watch_id}": "artifact.watch.update",
    "DELETE /api/artifacts/{artifact_id}/watches/{watch_id}": "artifact.watch.delete",
    "POST /api/me/artifact-follows": "artifact.follow.add",
    "DELETE /api/me/artifact-follows/{artifact_id}": "artifact.follow.remove",
    "DELETE /api/me/recent-artifacts": "artifact.recent.clear",
    "POST /api/me/recent-artifacts/remove": "artifact.recent.remove",
    "PUT /api/me/recent-artifacts/settings": "artifact.recent.settings_update",
    "PUT /api/me/artifact-live-cursors": "user.artifact_live_cursors.update",
    "PUT /api/me/prepared-numbers/{artifact_id}": "artifact.prepared_numbers.consent_on",
    "DELETE /api/me/prepared-numbers/{artifact_id}": "artifact.prepared_numbers.consent_off",
    "DELETE /api/me/prepared-numbers": "artifact.prepared_numbers.consent_off",
    "POST /api/artifacts/{artifact_id}/opened": "exempt:noise",
    "PATCH /api/me/artifact-updates/settings": "personal_agent.settings.update",
    "POST /api/me/artifact-updates/missed": "personal_agent.missed.report",
    "POST /api/me/artifact-updates/rules": "personal_agent.rule.set",
    "DELETE /api/me/artifact-updates/rules/{rule_id}": "personal_agent.rule.remove",
    "POST /api/me/artifact-updates/rules/{rule_id}/confirmation": "personal_agent.rule.confirm",
    "POST /api/me/artifact-updates/rules/{rule_id}/rejection": "personal_agent.rule.reject",
    # Wave 3: a version's summary + keywords, edited after publishing. The
    # text is the author's content and never enters params.
    "PATCH /api/artifacts/{artifact_id}/versions/{number}/summary": "artifact.version.summary.update",
    "POST /api/artifacts/{artifact_id}/versions/{number}/summary/suggest": "artifact.version.summary.suggest",
    "POST /api/artifacts/access-requests": "artifact.access_request.create",
    "POST /api/artifacts/access-requests/{request_id}/decision": "artifact.access_request.decide",
    "POST /api/artifacts/{artifact_id}/ownership-transfer": "artifact.ownership.offer",
    "POST /api/artifact-ownership-transfers/{transfer_id}/accept": "artifact.ownership.offer_accept",
    "POST /api/artifact-ownership-transfers/{transfer_id}/decline": "artifact.ownership.offer_decline",
    "POST /api/artifact-ownership-transfers/{transfer_id}/cancel": "artifact.ownership.offer_cancel",
    "POST /api/artifacts/{artifact_id}/actions/{action_id}/prepare": "artifact.action.prepare",
    "POST /api/artifacts/{artifact_id}/action-runs/{run_id}/confirm": "artifact.action.confirm",
    "POST /api/artifacts/{artifact_id}/action-runs/{run_id}/approval": "artifact.action.approval",
    "POST /api/workflows": "workflow.create",
    "POST /api/workflows/{artifact_id}/runs": "workflow.run.start",
    "POST /api/workflows/{artifact_id}/test-runs": "workflow.run.test",
    "POST /api/workflows/{artifact_id}/form-runs": "workflow.run.form",
    "POST /api/workflow-runs/{run_id}/cancel": "workflow.run.cancel",
    "POST /api/workflow-steps/data/query": "workflow.step_data.query",
    "POST /api/workflow-steps/data/search": "workflow.step_data.search",
    "POST /api/workflow-steps/data/read": "workflow.step_data.read",
    "POST /api/workflow-runs/{run_id}/rerun": "workflow.run.rerun",
    "POST /api/workflow-runs/{run_id}/invocations/{invocation_id}/reconcile": "workflow.invocation.reconcile",
    "POST /api/workflows/validate": "exempt:ui_support",
    "POST /api/workflows/{artifact_id}/edits/preview": "exempt:ui_support",
    "POST /api/workflows/{artifact_id}/edits/propose": "exempt:ui_support",
    "POST /api/workflows/{artifact_id}/recipients-preview": "workflow.recipients.preview",
    "POST /api/workflows/bpmn-drafts": "exempt:ui_support",
    "POST /api/workflows/{artifact_id}/versions": "workflow.version.create",
    "POST /api/workflows/{artifact_id}/versions/{version}/restore": "workflow.version.restore",
    "POST /api/workflow-approvals/{approval_id}/decision": "workflow.approval.decide",
    "POST /api/workflow-tasks/{task_id}/answer": "workflow.task.answer",
    "POST /api/workflows/{artifact_id}/activation": "workflow.activate",
    "DELETE /api/workflows/{artifact_id}/activation": "workflow.deactivate",
    "POST /api/workflows/{artifact_id}/pause": "workflow.pause",
    "POST /api/workflows/{artifact_id}/resume": "workflow.resume",
    "POST /api/workflows/{artifact_id}/consents": "workflow.consent.grant",
    "POST /api/workflows/{artifact_id}/consent-asks": "workflow.consent.ask",
    "DELETE /api/workflows/{artifact_id}/consents/{consent_id}": "workflow.consent.revoke",
    "PUT /api/workflows/{artifact_id}/deputies/{deputy_user_id}": "workflow.deputy.set",
    "DELETE /api/workflows/{artifact_id}/deputies/{deputy_user_id}": "workflow.deputy.remove",
    "POST /api/workflows/{artifact_id}/handover": "workflow.handover",
    "PUT /api/workflows/{artifact_id}/job-grant": "workflow.job_grant",
    "DELETE /api/workflows/{artifact_id}/job-grant": "workflow.job_revoke",
    "PUT /api/workflows/{artifact_id}/event-webhook": "workflow.event_webhook.set",
    "DELETE /api/workflows/{artifact_id}/event-webhook": "workflow.event_webhook.remove",
    "POST /api/workflows/{artifact_id}/event-webhook/rotate-secret": "workflow.event_webhook.rotate",
    "POST /api/workflows/{artifact_id}/event-webhook/reenable": "workflow.event_webhook.reenable",
    "PUT /api/workflows/{artifact_id}/webhook-trigger": "workflow.webhook_trigger.arm",
    "DELETE /api/workflows/{artifact_id}/webhook-trigger": "workflow.webhook_trigger.disarm",
    "POST /api/workflows/{artifact_id}/webhook-trigger/rotate-secret": "workflow.webhook_trigger.rotate",
    "POST /api/v1/workflow-triggers/{artifact_id}/fire": "workflow_trigger.fire",
    "POST /api/artifacts/{artifact_id}/decisions": "artifact.decision.create",
    "PATCH /api/artifacts/{artifact_id}/decisions/{decision_id}": "artifact.decision.update",
    "DELETE /api/artifacts/{artifact_id}/decisions/{decision_id}": "artifact.decision.delete",
    "POST /api/artifacts/{artifact_id}/versions/{number}/decision-suggestions": "artifact.decision.suggest",
    "POST /api/design-systems": "design_system.create",
    "PUT /api/design-systems/{ref}": "design_system.update",
    "DELETE /api/design-systems/{ref}": "design_system.delete",
    "POST /api/design-systems/{ref}/versions": "design_system.version",
    "POST /api/design-systems/{ref}/fork": "design_system.fork",
    "POST /api/content-systems/check": "exempt:ui_support",
    "POST /api/admin/content-systems/import-examples": "content_system.import_examples",
    # One bundle version of a design system, not the whole row -- no
    # separate cataloged action exists for that narrower scope, so it
    # shares "design_system.delete" with the whole-row DELETE above.
    "DELETE /api/design-systems/{ref}/versions/{number}": "design_system.delete",
    # Admin one-shot bootstrap: creates the shipped starter design systems.
    # It writes one real "design_system.create" row PER created row itself,
    # so the fallback middleware stays silent for the request; declaring the
    # same action here keeps the posture honest about what the route does.
    "POST /api/admin/design-systems/import-examples": "design_system.create",
    # The chat/Library "Publish" actions -- same effect as POST
    # /api/artifacts above (a new artifact, version 1), just sourced
    # from an existing file instead of an inline body.
    "POST /api/chat/sessions/{chat_id}/files/publish": "artifact.create",
    "POST /api/collections/{collection_id}/files/{file_id}/publish": "artifact.create",
    # -- app.api.artifacts_gc -------------------------------------------
    "POST /api/admin/artifacts/gc": "artifact.gc",
    "POST /api/admin/artifact-guests/end-sessions": "artifact.guest.sessions_invalidated",
    "POST /api/admin/brain-artifacts/backfill": "artifact.brain.add",
    "POST /api/admin/artifact-guests/challenge-key/rotate": "artifact.guest.challenge_key_rotate",
    "POST /api/artifacts/{artifact_id}/guests": "artifact.guest.invite",
    "PATCH /api/artifacts/{artifact_id}/guests/{guest_id}": "artifact.guest.update",
    "DELETE /api/artifacts/{artifact_id}/guests/{guest_id}": "artifact.guest.revoke",
    # -- app.api.artifacts_reader (host) --------------------------------
    # The artifacts reader host (spec 2026-09-15 §8). Paths carry the internal
    # `/_pub` prefix the host middleware rewrites onto; they are unreachable
    # on the main origin (every route depends on the host scope tag).
    #
    # The four comment mutations write their OWN row through `_audit_comment`,
    # which says what the fallback middleware cannot: which thread (and, for
    # a new one, its kind). Never both — the middleware only fires when the
    # handler wrote nothing.
    "POST /_pub/p/{share_id}/comments": "artifact.comment.create",
    "POST /_pub/p/{share_id}/responses": "artifact.comment.create",
    "PUT /_pub/p/{share_id}/drafts/{version}": "artifact.reader_draft.save",
    "DELETE /_pub/p/{share_id}/drafts/{version}": "artifact.reader_draft.discard",
    "POST /_pub/p/{share_id}/comments/{thread_id}/replies": "artifact.comment.reply",
    "POST /_pub/p/{share_id}/comments/{thread_id}/status": "artifact.comment.status",
    "DELETE /_pub/p/{share_id}/comments/{thread_id}": "artifact.comment.delete",
    "POST /_pub/p/{share_id}/comment-images": "artifact.comment.image_upload",
    # A successful unlock is a real, security-relevant effect (this browser
    # proved it knows the password), so it is cataloged rather than exempt.
    # FAILED attempts are deliberately not audited: the surface is anonymous
    # by design, so a row per wrong guess is attributable to nobody and is
    # exactly the flood spec §17 calls out -- the two rate limits (per IP,
    # and the per-artifact hourly counter) are what actually bound
    # guessing, and they are counters, not log lines.
    # A refresh spends warehouse time under either the artifact's backing
    # service account or the reader's own identity, so it is a real effect
    # with an actor -- cataloged, never exempt. The handler writes the row
    # for the SHARED path (it can name the job the middleware cannot); the
    # viewer path runs inline and the fallback middleware covers it.
    "POST /_pub/p/{share_id}/data/refresh": "artifact.data.refresh",
    "POST /_pub/p/{share_id}/data/auto-refresh": "artifact.data.refresh",
    "POST /_pub/p/{share_id}/data/query": "artifact.data.refresh",
    "POST /_pub/p/{share_id}/data/{name}/runs": "artifact.data.filtered_run",
    "POST /_pub/p/{share_id}/unlock": "artifact.unlock",
    "POST /_pub/p/{share_id}/guest/code": "artifact.guest.sign_in_requested",
    "POST /_pub/p/{share_id}/guest/verify": "artifact.guest.sign_in",
    "POST /_pub/p/{share_id}/guest/link": "artifact.guest.sign_in",
    "POST /_pub/p/{share_id}/guest/signout": "artifact.guest.sign_out",
    # Renewing a live-data token re-issues, every ~10 minutes per open page,
    # the same authority the page render already granted (and the render's
    # own mint is not audited either); it changes no state, and the reads
    # it enables are audited as `artifact.read` on the data routes.
    "POST /_pub/p/{share_id}/data/token": "exempt:noise",
    "POST /_pub/p/{share_id}/engagement": "exempt:noise",
    "POST /_pub/p/{share_id}/presence/ticket": "exempt:noise",
    "POST /_pub/p/{share_id}/similar": "artifact.read",
    "POST /_pub/p/{share_id}/presence/visibility": "user.artifact_live_cursors.update",
    "POST /_pub/p/{share_id}/presence/choice": "user.artifact_live_cursors.update",
    "POST /_pub/p/{share_id}/prepared/consent": "artifact.prepared_numbers.consent_on",
    # Signing out of the reader host ends a session the handoff started, so
    # it carries the matching auth action (written by the handler, only when
    # there was a session to end).
    "POST /_pub/_signout": "artifact.viewer_session.end",
    "POST /api/admin/issues/{issue_id}/unlink-external": "issue.external_unlinked",
    # -- app.api.support -------------------------------------------------------
    "POST /api/support/changes": "issue.external_changes_applied",
    # -- app.api.artifacts_usage_telemetry_admin (design 2026-09-26 §2, Task 4) --
    "PUT /api/admin/artifacts/usage-telemetry/headers": "artifact.usage_telemetry.headers.set",
    "DELETE /api/admin/artifacts/usage-telemetry/headers": "artifact.usage_telemetry.headers.clear",
    "PUT /api/admin/workflows/reply-mailbox": "workflow.reply_mailbox.set",
    "DELETE /api/admin/workflows/reply-mailbox": "workflow.reply_mailbox.clear",
    "PUT /api/admin/artifacts/store-credentials": "artifact.store_credentials.set",
    "DELETE /api/admin/artifacts/store-credentials": "artifact.store_credentials.clear",
    "POST /api/admin/artifacts/store-probe": "artifact.store.probe",
    "POST /api/admin/artifacts/usage-telemetry/test": "artifact.usage_telemetry.test",
    "POST /api/admin/product-events/send-test": "product_events.test",
    "POST /api/admin/product-events/backfill": "product_events.backfill",
    "PUT /api/admin/product-events/auth-header": "product_events.auth_header.set",
    "DELETE /api/admin/product-events/auth-header": "product_events.auth_header.clear",
    "PUT /api/admin/product-events/endpoint-secret": "product_events.endpoint_secret.set",
    "DELETE /api/admin/product-events/endpoint-secret": "product_events.endpoint_secret.clear",
    "POST /api/me/product-events": "exempt:noise",
    "POST /api/me/home-events": "exempt:noise",
    "POST /api/admin/ops-export/runs": "ops_export.run_requested",
    "POST /api/admin/ops-export/setup": "ops_export.setup",
    "PUT /api/admin/ops-export/token": "ops_export.token.set",
    "DELETE /api/admin/ops-export/token": "ops_export.token.clear",
    "POST /api/admin/instance-mirror/runs": "instance_mirror.run_requested",
    "POST /api/admin/instance-mirror/sample": "instance_mirror.sample.release",
    "DELETE /api/admin/instance-mirror/sample": "instance_mirror.sample.clear",
    "PUT /api/admin/instance-mirror/token": "instance_mirror.token.set",
    "DELETE /api/admin/instance-mirror/token": "instance_mirror.token.clear",
    "POST /auth/ops-export/provision": "ops_export.provisioned",
    "POST /auth/llm/provision": "llm.provisioned",
    # -- app.api.admin_otlp_headers (the OTLP trace collector's vault headers) --
    "PUT /api/admin/observability/otlp-headers": "observability.otlp_headers.set",
    "DELETE /api/admin/observability/otlp-headers": "observability.otlp_headers.clear",
    "POST /api/admin/observability/otlp-test": "observability.otlp_test",
    "POST /api/v1/help-records": "help_record.record",
    "POST /api/v1/help-records/{record_id}/decide": "help_record.decide",
    "POST /api/directory/me/capabilities": "capability.declare",
    "PUT /api/directory/me/capabilities/{capability_id}": "capability.update",
    "DELETE /api/directory/me/capabilities/{capability_id}": "capability.retire",
    "POST /api/v1/capability-evidence/{evidence_key}/confirm": "capability_evidence.confirm",
    "POST /api/v1/capability-evidence/{evidence_key}/decline": "capability_evidence.decline",
    "POST /api/data-apps/{slug}/code/commit": "data_app.code.save",
    "POST /api/data-apps/{slug}/code/update": "data_app.code.update",
}


def declared_action(method: str, path_template: str) -> str | None:
    """The cataloged action a route declares, or ``None``.

    ``None`` covers two cases the caller doesn't need to distinguish: the
    route is declared ``"exempt:<reason>"`` (deliberately never audited), or
    the route simply isn't in ``POSTURE`` at all (undeclared — a ratchet
    failure surfaced by ``tests/test_audit_route_posture.py``, not something
    this function raises on). Used by ``app.middleware.audit_fallback`` for
    mutating routes; read-route callers (Task 2) reuse this same function
    against their own posture dict.
    """
    value = POSTURE.get(f"{method} {path_template}")
    if value is None or value.startswith("exempt:"):
        return None
    return value


# ---------------------------------------------------------------------------
# READ_POSTURE / WS_POSTURE -- Wave 2, Task 2: reads and WebSocket routes join
# the same declare-or-fail ratchet as MUTATING routes above. Same two-value
# vocabulary (a cataloged action, or "exempt:<reason>"), but the exempt reason
# must come from the CLOSED EXEMPT_REASONS vocabulary below -- this is what
# keeps "exempt" from becoming a junk drawer for "didn't think about it".
#
# Policy (decide once, apply mechanically): a read gets a real action when it
# returns data content (query results, samples, downloads, exports, bundles),
# secrets or tokens, another user's data (admin cross-user reads), or the audit
# trail itself. Everything else is exempt with a reason. Sensitive reads wave 1
# already audits reuse their EXISTING action; sensitive reads that were still
# unaudited get a new action in the "Wave 2 -- Task 2" CATALOG block.
# ---------------------------------------------------------------------------

EXEMPT_REASONS: frozenset[str] = frozenset(
    {
        "health",  # health/readiness/diagnostic probes -- no user data
        "self",  # caller reading their own data
        "ui_support",  # list/lookup backing a page, no sensitive content
        "static",  # bundled/served assets, docs, discovery documents
        "noise",  # high-frequency polling / transport plumbing, no security value
    }
)

READ_POSTURE: dict[str, str] = {
    "GET /api/admin/brain-score/summary": "exempt:ui_support",
    "GET /api/admin/brain-score/sets": "exempt:ui_support",
    "GET /api/admin/brain-score/sets/{set_id}": "brain_score_set.read",
    "GET /api/admin/brain-score/sets/{set_id}/story": "brain_score_set.read",
    "GET /api/admin/brain-score/people": "brain_score.people_search",
    "GET /api/admin/brain-score/definitions": "exempt:ui_support",
    "GET /api/admin/brain-score/sets/{set_id}/runs": "exempt:ui_support",
    "GET /api/admin/brain-score/runs/{run_id}": "brain_score.run.read",
    "GET /api/admin/brain-score/attempts/{attempt_id}": "brain_score.attempt.read",
    "GET /api/admin/brain-score/compare": "brain_score.run.compare",
    "GET /api/v1/monitoring/sets": "monitoring.read",
    "GET /api/v1/monitoring/sets/{set_id}": "monitoring.read",
    "GET /api/v1/monitoring/selection": "monitoring.read",
    "GET /api/v1/monitoring/brief": "monitoring.read",
    "GET /api/v1/monitoring/evaluations/{evaluation_id}": "monitoring.read",
    "GET /api/v1/monitoring/findings": "monitoring.read",
    "GET /api/v1/computers": "exempt:self",
    "GET /api/render-jobs/{job_id}": "exempt:self",
    "GET /api/render-jobs/{job_id}/screenshots/{idx}": "render.evidence.read",
    "GET /api/v1/computers/{computer_id}": "exempt:self",
    "GET /api/v1/computers/{computer_id}/files": "exempt:self",
    "GET /api/v1/computers/{computer_id}/snapshots": "exempt:self",
    "GET /api/v1/computers/{computer_id}/logins": "exempt:self",
    "GET /api/v1/computers/{computer_id}/logins/check": "exempt:self",
    "GET /api/v1/computers/{computer_id}/logins/extension/poll": "exempt:noise",
    "GET /api/v1/computers/{computer_id}/login-store": "exempt:self",
    "GET /api/v1/computers/{computer_id}/login-store/extension/poll": "exempt:noise",
    "GET /api/v1/computers/{computer_id}/login-store/extension/values": "computer.login_store_inject",
    "GET /api/v1/computers/{computer_id}/teach": "exempt:self",
    "GET /api/v1/computers/{computer_id}/teach/{recording_id}": "exempt:self",
    "GET /api/v1/computers/{computer_id}/teach/extension/poll": "exempt:noise",
    "GET /api/v1/computers/{computer_id}/services": "exempt:self",
    "GET /api/v1/computers/{computer_id}/hold": "exempt:self",
    "GET /api/v1/agents/{slug}/computer": "exempt:self",
    "GET /api/admin/computers": "computer.admin_read",
    "GET /computers/{computer_id}/view/{path:path}": "exempt:self",
    "GET /api/admin/graph/merges": "graph.merge.list",
    "GET /api/admin/graph/organisations/review": "graph.organisations.review",
    "GET /api/agnes-features": "exempt:static",
    "GET /api/agnes-features/news": "exempt:static",
    "GET /api/agnes-features/{slug}": "exempt:static",
    # -- app.api.access --
    "GET /api/admin/access-overview": "exempt:ui_support",
    "GET /api/admin/ui-previews/{key}/feedback": "ui_preview.feedback_read",
    "GET /api/ui-previews/{key}": "exempt:self",
    "GET /api/admin/access/resources/{resource_type}/search": "exempt:ui_support",
    "GET /api/admin/grants": "exempt:ui_support",
    "GET /api/admin/groups": "exempt:ui_support",
    "GET /api/admin/unit-groups": "exempt:ui_support",
    "GET /api/admin/unit-groups/{group_id}": "exempt:ui_support",
    "GET /api/admin/groups/{group_id}": "exempt:ui_support",
    "GET /api/admin/groups/{group_id}/members": "exempt:ui_support",
    "GET /api/admin/groups/reach": "exempt:ui_support",
    "GET /api/admin/groups/member-search": "exempt:ui_support",
    "GET /api/admin/resource-types": "exempt:ui_support",
    "GET /api/admin/users/{user_id}/effective-access": "exempt:ui_support",
    "GET /api/admin/users/{user_id}/library-preview": "exempt:ui_support",
    "GET /api/admin/users/{user_id}/memberships": "exempt:ui_support",
    "GET /api/admin/super-admins": "exempt:ui_support",
    "GET /api/admin/users/{user_id}/shares": "exempt:ui_support",
    "GET /api/me/effective-access": "exempt:self",
    "GET /api/me/agent": "exempt:self",
    "GET /api/me/agent/instructions": "exempt:self",
    "GET /api/me/super-admins": "exempt:ui_support",
    "GET /api/me/home/day/{kind}": "exempt:self",
    "GET /api/me/home/day/tasks/{key}": "exempt:self",
    "GET /api/me/home/layout": "exempt:self",
    "GET /api/page-data/settings": "exempt:ui_support",
    "GET /api/page-data/memory-review": "exempt:ui_support",
    "GET /api/page-data/artifacts": "exempt:ui_support",
    "GET /api/page-data/chat": "exempt:ui_support",
    "GET /api/page-data/artifact-updates": "exempt:ui_support",
    "GET /api/page-data/home": "exempt:ui_support",
    "GET /api/page-data/refusal": "exempt:ui_support",
    "GET /api/me/home/pins": "exempt:self",
    "GET /api/nav-pins": "exempt:self",
    "GET /api/app-menu": "exempt:ui_support",
    "GET /api/v1/agent-flags": "exempt:self",
    "GET /api/v1/agent-flags/{flag_id}": "exempt:self",
    "GET /api/me/home/tile-candidates": "exempt:self",
    "GET /api/me/home/pins/{pin_id}/value": "artifact.read",
    "GET /api/me/home/candidates/{artifact_id}/{name}/value": "artifact.read",
    "GET /api/me/home/usage/{key}": "home.usage.read",
    "GET /api/me/home/metrics/{metric_id:path}": "home.metric.read",
    "GET /api/me/home/apps/{slug}/numbers/{metric}": "home.app_number.read",
    # -- app.api.activity --
    "GET /api/admin/activity": "activity.read",
    "GET /api/admin/activity/health": "activity.read",
    "GET /api/admin/activity/sync": "activity.read",
    # -- app.api.admin --
    "GET /api/admin/discover-tables": "table_registry.discover_preview",
    # Operational status only (last run outcome, running flag, next-due
    # estimate) — no data content, secrets, or other users' data. Same
    # posture as GET /api/jobs/{job_id} and
    # GET /api/admin/sharepoint/extraction/runs below.
    "GET /api/admin/knowledge-packaging/status": "exempt:noise",
    "GET /api/admin/registry": "exempt:ui_support",
    "GET /api/admin/tables/overview": "exempt:ui_support",
    # RBAC-reviewer finding on #1979 (was `exempt:ui_support`): the response
    # carries profiler-derived `samples` — real row values, potentially PII
    # (the endpoint even has a `pii` flag per column) — the same class of
    # content `GET /api/v2/sample/{table_id}` is audited for as
    # `catalog.sample`. The handler writes its own row (`log_safe`), never
    # the sample VALUES themselves — see `app/api/admin.py::
    # policy_builder_columns`.
    "GET /api/admin/registry/{table_id}/policy/columns": "access_policy.columns_view",
    # RBAC-reviewer finding on #1979 (was `exempt:ui_support`): each listed
    # revision carries the full historical `policy_sql` body — the same
    # content `POST .../policy/preview` / `.../preview-groups` are already
    # audited for. The handler writes its own row (`log_safe`), never the
    # SQL bodies themselves — see `app/api/admin.py::
    # list_access_policy_revisions`.
    "GET /api/admin/registry/{table_id}/policy/revisions": "access_policy.revisions_view",
    "GET /api/admin/server-config": "server_config.read",
    "GET /api/admin/server-config/overlay": "server_config.read",
    "GET /api/admin/server-config/connection-tests": "server_config.read",
    "GET /api/admin/server-config/history": "server_config.read",
    "GET /api/admin/server-config/overview": "server_config.read",
    "GET /api/admin/server-config/settings": "server_config.read",
    # Same fold the /admin/data-sources template inlines at render time, for
    # the page's own repaint — no data content, secrets, or other users' data.
    "GET /api/admin/source-pipelines": "exempt:ui_support",
    "GET /api/admin/data-sources/overview": "exempt:ui_support",
    "GET /api/admin/store/submissions": "exempt:ui_support",
    "GET /api/admin/store/submissions/{submission_id}": "exempt:ui_support",
    "GET /api/admin/store/submissions/{submission_id}/bundle.zip": "store.submission.bundle_downloaded",
    "GET /api/admin/store/submissions/{submission_id}/detail": "exempt:ui_support",
    "GET /api/admin/store/verification-requests": "exempt:ui_support",
    # -- app.api.admin_adoption --
    "GET /api/admin/adoption/home": "adoption.home",
    "GET /api/admin/adoption/kpis": "adoption.kpis",
    "GET /api/admin/adoption/series": "exempt:ui_support",
    "GET /api/admin/adoption/top-skills": "exempt:ui_support",
    "GET /api/admin/adoption/top-users": "adoption.top_users",
    "GET /api/admin/adoption/usage": "adoption.usage_report",
    "GET /api/admin/adoption/users/{user_id}/kpis": "adoption.user_kpis",
    "GET /api/admin/adoption/users/{user_id}/series": "adoption.user_detail",
    "GET /api/admin/adoption/users/{user_id}/top-skills": "adoption.user_detail",
    "GET /api/admin/adoption/users/{user_id}/top-tools": "adoption.user_detail",
    # -- app.api.admin_chat --
    "GET /admin/chat": "chat.session.admin_list",
    "GET /admin/chat/readiness": "exempt:health",
    "GET /admin/chat/{chat_id}/debug": "exempt:noise",
    # -- app.api.admin_contributed_skills --
    "GET /api/admin/contributed-skills": "exempt:ui_support",
    # -- app.api.admin_dashboard --
    "GET /api/admin/dashboard/overview": "exempt:ui_support",
    "GET /api/admin/dashboard/resources": "exempt:health",
    "GET /api/admin/dashboard/signals": "exempt:ui_support",
    # -- app.api.admin_datasource_secrets --
    "GET /api/admin/datasource-secrets": "datasource.secret.read",
    # -- app.api.admin_doctor --
    "GET /api/admin/doctor/support": "exempt:health",
    # -- app.api.admin_mcp --
    "GET /api/admin/mcp-catalog": "exempt:ui_support",
    "GET /api/admin/mcp-sources": "exempt:ui_support",
    "GET /api/admin/mcp-sources/{source_id}": "exempt:ui_support",
    "GET /api/admin/mcp-sources/{source_id}/member-access": "exempt:ui_support",
    "GET /api/admin/mcp-sources/{source_id}/instructions": "exempt:ui_support",
    "GET /api/admin/mcp-tools": "exempt:ui_support",
    "GET /api/admin/mcp-tools/{tool_id}": "exempt:ui_support",
    "GET /api/admin/mcp-tools/{tool_id}/grants": "exempt:ui_support",
    # -- app.api.admin_reports --
    "GET /api/admin/reports/marketplace-digest": "reports.marketplace_digest",
    # -- app.api.admin_session_analysis --
    "GET /api/admin/session-analysis/audit": "exempt:ui_support",
    # NOT ui_support. That reason is defined as "list/lookup backing a page,
    # no sensitive content", and this route returns per-conversation prose
    # about OTHER USERS' conversations — task summaries, failure detail,
    # what the user said. It is the same shape of access as
    # `admin.sessions_browse` below, which is cataloged, so this is too.
    "GET /api/admin/session-analysis/facets": "session_analysis.facets_browse",
    # Static, in-process constants (the current system prompt + the four
    # closed vocabularies) — no per-user content, nothing that changes
    # between requests. Same shape as the other `exempt:ui_support` reads
    # on this router.
    "GET /api/admin/session-analysis/prompt-disclosure": "exempt:ui_support",
    # Same reasoning as `facets_browse` right above, and a step further: this
    # one reconstructs and returns a CLIPPED TRANSCRIPT of another user's
    # conversation, not just its summary fields.
    "GET /api/admin/session-analysis/facets/{source}/{thread_id}/extraction": "session_analysis.extraction_view",
    "GET /api/admin/session-analysis/sensitivity": "exempt:ui_support",
    "GET /api/admin/session-analysis/sensitivity/history": "session_analysis.sensitivity_rating.history_view",
    "GET /api/admin/session-analysis/sensitivity/ratings": "session_analysis.sensitivity_rating.list_view",
    "GET /api/admin/session-analysis/status": "exempt:ui_support",
    "GET /api/admin/session-analysis/summary": "exempt:ui_support",
    "GET /api/admin/session-analysis/taxonomy/health": "exempt:ui_support",
    "GET /api/admin/session-analysis/tools": "exempt:ui_support",
    "GET /api/admin/session-analysis/topics": "exempt:ui_support",
    "GET /api/admin/session-analysis/topics/{topic_id}": "session_analysis.topic_view",
    "GET /api/admin/session-analysis/taxonomy": "exempt:ui_support",
    "GET /api/admin/session-analysis/taxonomy/events": "exempt:ui_support",
    "GET /api/admin/session-analysis/taxonomy/nodes/{node_id}": "session_analysis.taxonomy.node_view",
    "GET /api/admin/session-analysis/taxonomy/findings": "session_analysis.finding.list_view",
    "GET /api/admin/session-analysis/history": "exempt:ui_support",
    "GET /api/admin/session-analysis/snapshots": "exempt:ui_support",
    "GET /api/admin/session-analysis/snapshots/compare": "exempt:ui_support",
    "GET /api/admin/session-analysis/snapshots/{snapshot_id}": "exempt:ui_support",
    "GET /api/admin/session-analysis/snapshots/{snapshot_id}/download": "session_analysis.snapshot.export",
    # -- app.api.admin_sessions --
    "GET /api/admin/sessions/facets": "admin.sessions_facets",
    "GET /api/admin/sessions/kpis": "admin.sessions_kpis",
    "GET /api/admin/sessions/list": "admin.sessions_browse",
    "GET /api/admin/sessions/search": "admin.sessions_search",
    "GET /api/admin/sessions/views": "exempt:ui_support",
    "GET /api/admin/sessions/{username}/{session_file}/download": "session_download",
    "GET /api/admin/sessions/{username}/{session_file}/transcript": "session.transcript_view",
    # -- app.api.admin_processes (spec 2026-09-29) ------------------------------
    # Request history + this process's roles: ids, targets and timestamps,
    # no data content.
    "GET /api/admin/processes/restarts": "exempt:ui_support",
    "GET /api/admin/scheduler/jobs": "exempt:ui_support",
    # The scheduler's once-per-tick poll for a newer restart request.
    "GET /api/admin/processes/restart-signal": "exempt:noise",
    # -- app.api.admin_extraction (extraction observability, 2026-08-31 design §9) --
    # A1 is the source card's poll (3 s while a run is active, 30 s idle) and
    # returns run COUNTERS, no document content — the same class as
    # `GET /api/jobs` below.
    "GET /api/admin/sharepoint/connections/{connection_id}/extraction/status": "exempt:noise",
    # A2/A3 back the run-history drawer: outcomes, durations, counters and
    # the capped skip list (paths of documents the crawl refused). No
    # document content, no secrets, no other user's data.
    "GET /api/admin/sharepoint/connections/{connection_id}/extraction/runs": "exempt:ui_support",
    "GET /api/admin/sharepoint/connections/{connection_id}/extraction/runs/{run_id}": "exempt:ui_support",
    # A5 is NOT exempt: it discloses credential env-var NAMES and the
    # per-scope audience-class mapping — the same disclosure class as its
    # `scopes_read` / `certificate_read` siblings below.
    "GET /api/admin/sharepoint/connections/{connection_id}/extraction/config": (
        "sharepoint_connection.extraction_config_read"
    ),
    # A6 — "did we really get everything?" (TCRD-296 B.9). Cataloged (not
    # exempt), same reasoning as `split-plan` below: it discloses folder
    # names and per-scope/per-folder document counts, never document
    # content or secrets.
    "GET /api/admin/sharepoint/connections/{connection_id}/extraction/completeness": (
        "sharepoint_connection.completeness_read"
    ),
    # "How many documents did we get, how many did we not, by file type and
    # by reason" (2026-09-04) — aggregated counts by extension and by
    # NORMALIZED failure reason, plus run-level scalars. Unlike A3's
    # `extraction/runs/{run_id}` (itself only `exempt:ui_support`), this
    # never carries a `path`/`item_id`/`drive_id` — only extensions, reason
    # strings and counts. One caveat on "reason strings": a `convert_failed`
    # reason can itself quote a short fragment of the document a converter
    # just failed on (`_convert_failure_detail`, `connectors/sharepoint/
    # crawler.py`) whenever the owning scope is not anonymize-marked — the
    # same exposure A3's own `report.failed_items`/`errors_detail` already
    # carry (and A3 additionally names the real path/item_id, which this
    # endpoint never does), so this sits at or below A3's own disclosure
    # level, not above it.
    "GET /api/admin/sharepoint/connections/{connection_id}/extraction/breakdown": "exempt:ui_support",
    # The fleet dashboard's own poll (`/admin/extraction`, 5s while any run
    # is active) — one row per connection of the SAME run counters A1
    # already exempts, plus a derived rate, a derived "stuck" flag, and
    # (cost-truth fix) each connection's own attributed LLM spend/token
    # figures plus an instance-wide cumulative rollup. Still exempt, and
    # deliberately NOT its sibling `GET /api/admin/telemetry/chat-cost`
    # (cataloged `usage.chat_cost` — "measured chat token/cost breakdown
    # read ACROSS USERS"): that route ties spend to an identifiable person
    # (`user_email`/`session_id` per row — an admin cross-user read) via an
    # on-demand query, which is exactly the "another user's data" category
    # that always earns an action. This route's spend figures are scoped
    # to a CONNECTION (a data source), never a person — no document
    # content, no secret, no user identity — and it stays a passively-open
    # dashboard's poll every few seconds, where cataloging would flood the
    # audit log for a repaint rather than an interaction. Revisit this
    # posture if a figure here is ever tied back to a specific person
    # rather than a data source.
    "GET /api/admin/sharepoint/extraction/runs": "exempt:noise",
    # -- app.api.admin_sharepoint --
    # TCRD-296 gap #79: who SharePoint itself says can see a scope root —
    # captured periodically by the sharepoint-acl-sync job, independent of
    # access_mode. Cataloged, not exempt: discloses principal display names
    # (people, groups) with access, the same "another entity's identity
    # data" class as an admin cross-user read.
    "GET /api/admin/sharepoint/connections/{connection_id}/acl-snapshot": "sharepoint_connection.acl_snapshot_read",
    "GET /api/admin/sharepoint/connections/{connection_id}/access": "sharepoint.access_status_read",
    "GET /api/admin/sharepoint/connections/{connection_id}/labels/summary": "sharepoint_connection.labels_read",
    "GET /api/admin/sharepoint/connections/{connection_id}/labels/items": "sharepoint_connection.labels_read",
    "GET /api/admin/sharepoint/connections/{connection_id}/webhook/secret": (
        "sharepoint_connection.webhook_secret_status_read"
    ),
    "GET /api/admin/sharepoint/connections/{connection_id}/certificate": "sharepoint_connection.certificate_read",
    "GET /api/admin/sharepoint/connections/{connection_id}/changes": "sharepoint_connection.changes_read",
    # The source card's "Facts → graph" cell, fetched lazily per connection
    # (perf follow-up, 2026-09-03) — a fact/edge COUNT, no document content,
    # no secrets, no other user's data. Same class as the extraction
    # observability counters exempted above.
    "GET /api/admin/sharepoint/connections/{connection_id}/facts-graph-counts": "exempt:ui_support",
    "GET /api/admin/sharepoint/server-credentials": "exempt:ui_support",
    "GET /api/admin/sharepoint/connections/{connection_id}/scopes": "sharepoint_connection.scopes_read",
    "GET /api/sharepoint/connections/{connection_id}/sites": "sharepoint_site.list",
    "GET /api/admin/sharepoint/connections/{connection_id}/tree": "sharepoint_connection.tree_browse",
    "GET /api/admin/sharepoint/connections/{connection_id}/tree/search": "sharepoint_connection.tree_search",
    # Read-only preview of a site split — live Graph reads (root children +
    # per-folder search counts), nothing persisted. Cataloged (not exempt):
    # discloses folder names and per-folder document counts, same
    # disclosure class as tree_browse right above.
    "GET /api/admin/sharepoint/connections/{connection_id}/split-plan": "sharepoint_connection.split_plan_read",
    # Read-only preview of the AUTOMATIC parallel crawl (2026-09-03
    # auto-parallel-crawl design §4.7, plan Task 9) — the successor to
    # `split-plan` above; same disclosure class (folder counts, never
    # document content).
    "GET /api/admin/sharepoint/connections/{connection_id}/shard-plan": "sharepoint_connection.shard_plan_read",
    "GET /api/admin/session-analysis/sensitivity/provider-key": "sensitivity.provider_key.read",
    "GET /api/admin/decision-model/token": "decision_model.token.read",
    "GET /api/admin/ai/key": "ai.key.read",
    "GET /api/admin/access-requests/webhook-secret": "access_requests.webhook_secret.read",
    "GET /api/admin/ai/providers/{name}/key": "ai.key.read",
    "GET /api/admin/ai/chat-gateway/key": "ai.key.read",
    # -- app.api.admin_slack_secrets --
    "GET /api/admin/slack-secrets": "slack.secret.read",
    "GET /api/knowledge-imports": "knowledge_import.read",
    "GET /api/knowledge-imports/{import_id}": "knowledge_import.read",
    "GET /api/knowledge-imports/{import_id}/report": "knowledge_import.read",
    "GET /api/knowledge-imports/{import_id}/plans/{plan_id}": "knowledge_import.read",
    "GET /api/knowledge-imports/{import_id}/runs": "knowledge_import.read",
    "GET /api/knowledge-imports/{import_id}/runs/{run_id}": "knowledge_import.read",
    "GET /api/knowledge-imports/{import_id}/runs/{run_id}/evidence": "knowledge_import.evidence_read",
    "GET /api/knowledge-imports/confluence/callback": "knowledge_import.connect",
    "GET /api/knowledge-imports/confluence/client-secret": "knowledge_import.secret.read",
    "GET /api/admin/wallet/secrets": "wallet.secrets.read",
    "GET /api/admin/wallet/catalog": "wallet.catalog.read",
    "GET /api/v1/wallet/allowances": "wallet.allowance.read",
    "GET /api/v1/wallet/mandates": "wallet.mandate.read",
    "GET /api/v1/wallet/status": "wallet.status.read",
    "GET /api/v1/wallet/funding": "wallet.funding.read",
    "GET /api/v1/wallet/my/purchases": "wallet.history.read",
    "GET /api/v1/wallet/services": "wallet.discover.read",
    "GET /api/v1/wallet/overview": "wallet.overview.read",
    "GET /api/v1/wallet/finance/purchases": "wallet.purchases.read",
    "GET /api/v1/wallet/finance/purchases/{purchase_id}": "wallet.purchase.read",
    "GET /api/v1/wallet/finance/reconciliation": "wallet.reconciliation.read",
    "GET /api/v1/wallet/finance/ledger": "wallet.ledger.read",
    "GET /api/v1/wallet/finance/exposure": "wallet.exposure.read",
    "GET /api/v1/wallet/finance/mandates": "wallet.mandates.finance.read",
    "GET /api/v1/wallet/finance/funding-users": "wallet.funding_users.read",
    "GET /api/v1/wallet/people": "wallet.people.read",
    "GET /api/v1/wallet/finance/people/{user_id}": "wallet.person.read",
    "GET /api/v1/wallet/merchants": "wallet.merchant.read",
    "GET /api/v1/wallet/merchants/{merchant_id}": "wallet.merchant.read",
    "GET /api/v1/wallet/notices": "wallet.notices.read",
    "GET /api/v1/wallet/notices/{notice_id}": "wallet.notice.read",
    "GET /api/v1/wallet/notice-settings": "wallet.notice_settings.read",
    "GET /api/v1/wallet/finance/trend": "wallet.trend.read",
    "GET /api/v1/wallet/finance/top": "wallet.top.read",
    "GET /api/v1/wallet/finance/agents": "wallet.agents.read",
    "GET /api/v1/wallet/finance/mandates/{mandate_id}": "wallet.mandate.read",
    "GET /api/v1/wallet/access": "wallet.access.read",
    "GET /api/v1/wallet/access/{access_id}": "wallet.access.read",
    "GET /api/v1/wallet/access/{access_id}/usage": "wallet.access.usage.read",
    "GET /api/v1/wallet/finance/access": "wallet.access.finance.read",
    "GET /api/v1/wallet/finance/access/usage": "wallet.access.finance.read",
    # -- app.api.admin_jira_secrets --
    "GET /api/admin/jira-secrets": "jira.secret.read",
    # -- app.api.admin_support_secrets --
    "GET /api/admin/support-secrets": "support.secret.read",
    "GET /api/admin/voice-secrets": "voice.secret.read",
    "GET /api/admin/teams-secrets": "teams.secret.read",
    "GET /api/admin/google-chat": "google_chat.secret.read",
    "GET /api/admin/search/api-key": "search.api_key.read",
    "GET /api/admin/search/check": "exempt:health",
    "GET /api/admin/push-secrets": "push.secret.read",
    "GET /api/v1/me/push-devices": "exempt:self",
    "GET /api/me/phone-numbers": "phone.number.read",
    "GET /api/me/phone-pin": "phone.pin.read",
    "GET /api/me/phone-calls": "exempt:self",
    "GET /api/me/preferences/language": "exempt:self",
    "GET /_pub/p/{share_id}/presence/choice": "exempt:self",
    "GET /_pub/p/{share_id}/prepared/consent": "exempt:self",
    "GET /_pub/p/{share_id}/prepared/state": "exempt:self",
    "GET /_pub/p/{share_id}/prepared": "artifact.prepared_numbers.read",
    "GET /api/me/prepared-numbers": "exempt:self",
    "GET /api/me/prepared-numbers/{artifact_id}": "exempt:self",
    "GET /api/me/preferences/artifact-comment-emails": "exempt:self",
    "GET /api/me/preferences/google-chat-notifications": "exempt:self",
    "GET /api/me/preferences/question-offers": "exempt:self",
    "GET /api/chat/{chat_id}/question-offer": "exempt:self",
    "GET /api/chat/{chat_id}/decision-offer": "decision.offer_read",
    "GET /api/decision-offers/{offer_id}": "decision.offer_read",
    "GET /api/decision-offers/{offer_id}/people": "decision.offer_people_read",
    "GET /api/decision-offers": "decision.open_items_read",
    "GET /api/me/preferences/approval-level": "exempt:self",
    "GET /api/me/preferences/approval-level/agents/{agent_id}": "exempt:self",
    "GET /api/me/preferences/admin-tools/agents/{agent_id}": "exempt:self",
    "GET /api/me/memory/notes": "agent.memory.list",
    "GET /api/me/conversations/search": "chat.past_conversations.search",
    # -- app.api.admin_source_connections --
    "GET /api/admin/source-connections/{connection_id}/document-readers": "source_connection.document_reader.status",
    "GET /api/admin/source-connections/{connection_id}/document-readers/{user_id}": "source_connection.document_reader.status",
    "GET /api/admin/source-connections": "exempt:ui_support",
    "GET /api/admin/source-connections/{connection_id}": "exempt:ui_support",
    "GET /api/admin/source-connections/{connection_id}/tables": "source_connection.tables_discover",
    # -- app.api.admin_source_discovery --
    "GET /api/admin/data-sources/{source_type}/tables": "source_connection.tables_discover",
    # -- app.api.admin_sso --
    "GET /api/admin/sso/config": "sso.config_read",
    "GET /api/admin/sso/identities": "sso.identities_list",
    "GET /api/admin/sso/test-result": "sso.test_result_read",
    "GET /api/admin/group-sources/okta": "group_source.read",
    "GET /api/admin/directory/sources": "directory.sources_read",
    "GET /api/admin/directory/differences": "directory.differences_read",
    "GET /api/admin/directory/unmatched": "directory.unmatched_read",
    "GET /api/admin/directory/people/{person}": "directory.person_record_read",
    "GET /api/admin/directory/departed": "directory.departed_read",
    "GET /api/admin/directory/main-source": "directory.main_source_read",
    "GET /api/admin/directory/only-in-provider": "directory.only_in_provider_read",
    "GET /api/admin/directory/provider-notices": "directory.provider_notices_read",
    "GET /api/directory/people/{person}/photo": "exempt:ui_support",
    "GET /api/admin/directory/sources/{source}/imports": "directory.import_history_read",
    "GET /api/admin/directory/sources/{source}/imports/{import_id}": "directory.import_history_read",
    "GET /api/directory/person": "directory.person_read",
    "GET /api/directory/unit": "directory.unit_read",
    "GET /api/directory/people": "directory.people_read",
    "GET /api/directory/units": "directory.units_read",
    "GET /api/directory/reporting-lines": "directory.reporting_lines_read",
    "GET /api/directory/groups": "directory.groups_read",
    "GET /api/directory/groups/{group_id}": "directory.group_read",
    "GET /api/directory/route": "directory.route_read",
    "GET /api/directory/resolve": "directory.resolve_read",
    "GET /api/directory/changes": "directory.changes_read",
    "GET /api/directory/me/job-description": "directory.job_description_read",
    "GET /api/admin/directory/corrections": "directory.corrections_read",
    "GET /api/admin/directory/orphans": "directory.orphans_read",
    "GET /api/admin/directory/sync": "directory.sync_status_read",
    "GET /api/admin/directory/sources/{source}": "directory.sources_read",
    "GET /scim/v2/Users": "exempt:noise",
    "GET /scim/v2/Users/{scim_id}": "exempt:noise",
    "GET /scim/v2/Groups": "exempt:noise",
    "GET /scim/v2/Groups/{group_id}": "exempt:noise",
    "GET /scim/v2/ServiceProviderConfig": "exempt:static",
    "GET /scim/v2/Schemas": "exempt:static",
    "GET /scim/v2/Schemas/{schema_id}": "exempt:static",
    "GET /scim/v2/ResourceTypes": "exempt:static",
    "GET /scim/v2/ResourceTypes/{type_id}": "exempt:static",
    "GET /api/admin/group-sources/okta/bindings": "group_source.bindings_read",
    "GET /api/admin/group-sources/entra": "group_source.read",
    "GET /api/admin/group-sources/google": "group_source.read",
    "GET /api/admin/group-sources/entra/bindings": "group_source.bindings_read",
    # -- app.api.admin_upgrade_freeze --
    "GET /api/admin/upgrade-freeze": "exempt:ui_support",
    # -- app.api.admin_usage --
    # Cross-user aggregate read (every session owner's spend), so a real
    # action rather than exempt:ui_support per the read-posture policy.
    "GET /api/admin/telemetry/chat-cost": "usage.chat_cost",
    "GET /api/admin/telemetry/export": "usage.export",
    # Cross-workload cost/detail/feedback reads (LLM observability design
    # 2026-09-08 §3.4/§3.5) — same cross-user disclosure class as chat-cost
    # right above, so cataloged rather than exempt.
    "GET /api/admin/telemetry/llm-cost": "usage.llm_cost",
    "GET /api/admin/telemetry/llm-calls": "usage.llm_calls",
    "GET /api/admin/telemetry/llm-routes": "usage.llm_routes",
    "GET /api/admin/telemetry/llm-routes/preview": "usage.llm_routes",
    "GET /api/admin/telemetry/feedback": "usage.feedback_list",
    "GET /api/admin/telemetry/shadow-runs": "usage.shadow_runs",
    "GET /api/admin/telemetry/route-compare/{job_id}": "usage.route_compare_result",
    # Suggested-action chip telemetry (spec 2026-09-16 §1.4) — a cross-user
    # aggregate like chat-cost, so cataloged rather than exempt.
    "GET /api/admin/telemetry/next-actions": "usage.next_actions",
    # Web-chat journey timings (#2951 phase 1) — a cross-user aggregate like
    # chat-cost, so cataloged rather than exempt.
    "GET /api/admin/telemetry/web-journeys": "usage.web_journeys",
    "GET /api/admin/telemetry/web-events": "usage.web_events",
    # -- app.api.admin_usage_summary --
    "GET /api/admin/telemetry/facets": "usage.facets",
    "GET /api/admin/telemetry/kpis": "usage.kpis",
    "GET /api/admin/telemetry/query": "usage.events_query",
    "GET /api/admin/telemetry/summary": "usage.summary",
    # -- app.api.admin_user_sessions --
    "GET /api/admin/users/{user_id}/activity": "admin.user_activity_read",
    "GET /api/admin/users/{user_id}/daily-budget": "admin.user_daily_budget_read",
    "GET /api/admin/users/{user_id}/memory/summary": "memory.user_summary_read",
    "GET /api/admin/users/{user_id}/sessions": "admin.user_sessions_read",
    "GET /api/admin/users/{user_id}/sessions/download-all": "session_bulk_download",
    "GET /api/admin/users/{user_id}/sessions/{session_file:path}/download": "session_download",
    # -- app.api.agent_runtime --
    # A caller reading their OWN agents' run history (the run detail's
    # `prompt` is the prompt they or their own schedule supplied), and the
    # attention feed is scoped to `owner_user_id` — so `self` throughout,
    # same as `/usage` and `/schedules` beside it.
    "GET /api/v1/agent-runs/attention": "exempt:self",
    "GET /api/v1/agent-runs/recent": "exempt:self",
    "GET /api/notifications": "exempt:self",
    "GET /api/notifications/unread-count": "exempt:self",
    "GET /api/notifications/{notification_id}": "exempt:self",
    # The owner's own schedules across their own agents — `self`, like the
    # attention feed above and the per-agent `/schedules` below.
    "GET /api/v1/agent-schedules": "exempt:self",
    "GET /api/v1/agent-schedule-proposals/schedules": "exempt:self",
    "GET /api/v1/agents/{slug}/runs": "exempt:self",
    "GET /api/v1/agents/{slug}/runs/{run_id}": "exempt:self",
    "GET /api/v1/agents/{slug}/runs/{run_id}/transcript": "agent_run.transcript_view",
    "GET /api/v1/agents/{slug}/usage": "exempt:self",
    "GET /api/v1/agents/{slug}/tools": "exempt:self",
    # Not noise like the admin worker-queue read below: a completed read
    # here hands back `result` -- the agent's actual answer, the owner's own
    # content, not an ops status blip -- so it is a real, cataloged read
    # action. Self-audited (not left to AuditFallbackMiddleware): PAT
    # resolution can write its own `token.first_use_new_ip` row earlier in
    # the SAME request (MCP transport auth records no client IP, so this
    # route's localhost self-call from `agent_job_get` looks like a new IP
    # to the token), which would leave the fallback's zero-counter check
    # believing this route's own action already fired and skip it --
    # exactly on the PAT-over-MCP path this route exists for.
    "GET /api/v1/jobs/{job_id}": "agent.job_read",
    # Files an `agent_ask` job's run produced (TEAG-234) — the same
    # posture split as GET /api/v1/sessions/{session_id}/artifacts just
    # below: the LIST route hands back filenames/sizes only (`exempt:self`),
    # the DOWNLOAD route hands back real content, so it is cataloged. This
    # route is self-called by the `agent_job_file_download` MCP tool over a
    # PAT/agent-PAT, so it is self-audited for the same same-request
    # `token.first_use_new_ip` counter-race reason as `GET /api/v1/jobs/
    # {job_id}` above.
    "GET /api/v1/jobs/{job_id}/files": "exempt:self",
    "GET /api/v1/jobs/{job_id}/files/download": "agent.job_file_download",
    "GET /api/v1/sessions/{session_id}/files": "exempt:self",
    "GET /api/v1/sessions/{session_id}/files/download": "agent.session_file_download",
    "GET /api/v1/files/shared/{token}": "agent.session_file_shared_download",
    # -- app.api.agent_schedules --
    "GET /api/v1/agents/{slug}/schedules": "exempt:self",
    "GET /api/v1/schedule-proposals/{proposal_id}": "exempt:self",
    "GET /api/v1/own-schedules": "exempt:self",
    "GET /api/v1/own-settings": "exempt:self",
    "GET /api/v1/agent-settings-changes/{change_id}": "agent.settings_change.read",
    # -- app.api.agent_triggers --
    # The owner's own trigger config (never the secret) and its delivery
    # history (ids + statuses, never payloads).
    "GET /api/v1/agents/{slug}/triggers": "exempt:self",
    "GET /api/v1/agents/{slug}/triggers/{trigger_id}/deliveries": "exempt:self",
    # -- app.api.agent_sessions --
    "GET /api/v1/sessions/{session_id}": "exempt:self",
    "GET /api/v1/agents/{agent_id}/conversation": "exempt:self",
    "GET /api/v1/agents/{agent_id}/threads": "exempt:self",
    "GET /api/v1/agent-threads/{session_id}": "exempt:self",
    "GET /api/v1/chat-channels": "exempt:self",
    "GET /api/v1/chat-channels/rail": "exempt:self",
    "GET /api/v1/chat-channels/agent-options": "exempt:ui_support",
    "GET /api/v1/chat-channels/agent-options/{agent_ref}/scope": "exempt:ui_support",
    "GET /api/v1/chat-channels/{channel_id}": "exempt:self",
    "GET /api/v1/chat-channels/{channel_id}/members": "exempt:self",
    "GET /api/v1/chat-channels/{channel_id}/scope": "exempt:self",
    "GET /api/v1/chat-channels/{channel_id}/threads": "exempt:self",
    "GET /api/v1/chat-channel-threads/{thread_id}": "exempt:self",
    "GET /api/v1/chat-channel-threads/{thread_id}/messages": "chat_channel.messages_read",
    "GET /api/v1/chat-channel-threads/{thread_id}/state": "exempt:noise",
    "GET /api/v1/chat-channel-turns/{turn_id}": "exempt:self",
    "GET /api/v1/chat-channels/{channel_id}/context": "chat_channel.context_read",
    "GET /api/v1/chat-channels/{channel_id}/contribution-options": "exempt:ui_support",
    "GET /api/v1/chat-channels/{channel_id}/contributions/{contribution_id}": "exempt:self",
    "GET /api/v1/channel-seat/context": "exempt:noise",
    "GET /api/v1/me/guard-rails": "exempt:self",
    "GET /api/v1/channel-seat/context/{contribution_id}": "chat_channel.contribution_use",
    "GET /api/v1/collaborative-sessions": "exempt:self",
    "GET /api/v1/collaborative-sessions/{session_id}": "collaborative_session.read",
    "GET /api/v1/collaborative-sessions/{session_id}/guard-rails/me": "exempt:self",
    "GET /api/v1/collaborative-sessions/{session_id}/harness-uses": "collaborative_session.harness_uses_read",
    "GET /api/v1/me/harness-options": "exempt:self",
    "GET /api/v1/collaborative-sessions/{session_id}/guard-rail-questions": "collaborative_session.questions_read",
    "GET /api/v1/channel-seat/collab/artifact": "collaborative_session.artifact_read",
    "GET /api/v1/channel-seat/collab/changes": "collaborative_session.changes_read",
    "GET /api/v1/channel-seat/collab/events": "exempt:noise",
    "GET /api/v1/channel-seat/collab/requests": "exempt:noise",
    "GET /api/v1/agents/{agent_slug}/allow-in-channels": "exempt:self",
    "GET /api/admin/chat-channels": "chat_channel.admin_list",
    "GET /api/v1/agents/{agent_id}/standing-instructions": "exempt:self",
    "GET /api/v1/agent-conversations": "exempt:self",
    "GET /api/v1/sessions/{session_id}/artifacts": "exempt:self",
    "GET /api/v1/sessions/{session_id}/artifacts/{artifact_id}": "agent.session.artifact_download",
    # -- app.api.agent_webhooks --
    "GET /api/v1/agents/{slug}/webhooks": "exempt:self",
    # -- app.api.agents_admin --
    "GET /api/v1/agents": "exempt:self",
    "GET /api/v1/agents/index": "exempt:self",
    "GET /api/v1/agents/avatar-looks": "exempt:ui_support",
    "GET /api/v1/agent-templates": "exempt:ui_support",
    "GET /api/v1/agent-templates/{template_id}": "exempt:ui_support",
    "GET /api/v1/agents/{agent_id}": "exempt:self",
    "GET /api/v1/agents/{agent_id}/reach": "exempt:self",
    "GET /api/v1/agents/{agent_id}/panel": "exempt:self",
    "GET /api/v1/agents/{agent_id}/pause": "exempt:self",
    "GET /api/v1/agents/{agent_id}/tasks": "exempt:self",
    "GET /api/v1/agent-tasks": "exempt:self",
    "GET /api/v1/me/agent-exchange-policy": "exempt:self",
    "GET /api/v1/own-sharing-rules": "exempt:self",
    "GET /api/v1/colleagues": "agent.colleagues.find",
    "GET /api/v1/agents/{agent_id}/contacts": "exempt:self",
    "GET /api/v1/agents/{agent_id}/memories": "exempt:self",
    "GET /api/v1/agents/{agent_id}/tool-approvals": "exempt:self",
    "GET /api/v1/agents/{agent_id}/action-tools": "exempt:self",
    # The owner's (or an admin's governance) read of one agent's execution
    # profile — configuration of the same class as GET /api/v1/agents/{agent_id}.
    "GET /api/v1/agents/{agent_id}/execution-profile": "exempt:self",
    # -- app.api.agent_credentials -- (secret metadata: a real action, never exempt)
    "GET /api/v1/agents/{agent_id}/credentials": "agent.credential.read",
    # -- app.api.attachments --
    "GET /api/attachments/{source}/{attachment_id}/download": "attachment.download",
    # -- app.api.authoring_suggestions --
    "GET /api/admin/authoring-suggestions": "exempt:ui_support",
    "GET /api/studio/suggestions/mine": "exempt:self",
    "GET /api/studio/domains": "exempt:ui_support",
    "GET /api/studio/domains/{slug}": "exempt:ui_support",
    # -- app.api.bq_metadata_refresh --
    "GET /api/v2/metadata-cache/status": "exempt:noise",
    # -- app.api.broker --
    "GET /api/broker/data-apps.git/{slug}/{path:path}": "data_app.git_fetch",
    "GET /api/broker/git/{host}/{owner}/{repo}/{path:path}": "agent.git.fetch",
    # -- app.api.cache_warmup --
    "GET /api/admin/cache-warmup/status": "exempt:noise",
    "GET /api/admin/cache-warmup/stream": "exempt:noise",
    # -- app.api.catalog --
    "GET /api/catalog/metrics/{metric_path:path}": "exempt:ui_support",
    "GET /api/catalog/profile/{table_name:path}": "exempt:ui_support",
    "GET /api/catalog/tables": "exempt:ui_support",
    "GET /api/catalog/tables/{table_id}": "exempt:ui_support",
    # -- app.api.chat_citation --
    # What the chat's citation panel shows for one `sources` chip (#2258). It
    # composes reads that are each already declared here, and takes the
    # WEAKEST-privilege classification of the set rather than inventing one:
    # the catalog reads it fans out to are `exempt:ui_support`
    # (`/api/catalog/tables`, `/api/catalog/profile/{table_name}` — which
    # serves min/max/sample_values, strictly more than this does), as are the
    # metric and glossary lookups.
    #
    # Deliberately NOT `catalog.schema`, and the distinction is the point:
    # that action belongs to `GET /api/v2/schema/{table_id}`, the AGENT-facing
    # schema API an analyst reaches with a durable credential. This route is
    # browser-only by construction (see its `_EXEMPT` entry in
    # tests/test_documentation_api_triple_surface.py) and its column list is
    # the same one `/catalog/t/{table_id}` draws for the same caller through
    # the same helper (`app.web.catalog_view.table_columns`) — and that route
    # is declared `exempt:ui_support` a few hundred lines below. Classifying
    # the panel harder than the page it mirrors would record one read under
    # two names depending on which pixel the reader clicked.
    #
    # Nothing here is an audit gap: a document's TEXT is not served by this
    # route — the client fetches it from
    # `/api/collections/{id}/files/{id}/preview`, which is cataloged as
    # `collection.file_preview` and writes its own row.
    "GET /api/chat/citation": "exempt:ui_support",
    # -- app.api.chat_uploads --
    # The caller's own uploads across their own chats -- the attach picker's
    # candidate list. Never another user's files (RBAC in the handler scopes
    # this to the authenticated principal's own email).
    "GET /api/chat/uploads": "exempt:self",
    # -- app.api.chat --
    "GET /api/chat/journey": "exempt:self",
    "GET /api/chat/agents/{agent_ref}/conversation": "exempt:self",
    "GET /api/chat/agents/{agent_ref}/conversations": "exempt:self",
    "GET /api/chat/agents/{agent_ref}/runs": "exempt:self",
    "GET /api/chat/agents/{agent_ref}/runs/{run_id}": "exempt:self",
    "GET /api/chat/agents/{agent_ref}/runs/{run_id}/conversation": "exempt:self",
    "GET /api/chat/sessions": "exempt:self",
    "GET /api/chat/admin-changes/{change_id}": "chat.admin_change.read",
    "GET /api/chat/sessions/{chat_id}/admin-changes": "exempt:self",
    "GET /api/chat/sessions/{chat_id}/outside-content": "exempt:self",
    "GET /api/me/admin-changes": "exempt:self",
    "GET /api/chat/models": "exempt:ui_support",
    "GET /api/chat/overview": "exempt:self",
    # A self-service read of the caller's OWN session's measured cost
    # (TEAG-28) -- ownership-gated in the handler the same way as the
    # messages/files reads right below, so it carries the same exemption.
    "GET /api/chat/sessions/{chat_id}/cost": "exempt:self",
    "GET /api/chat/sessions/{chat_id}/reactions": "exempt:self",
    "GET /api/chat/sessions/{chat_id}/messages": "exempt:self",
    "GET /api/chat/sessions/{chat_id}/status": "exempt:self",
    "GET /api/chat/sessions/{chat_id}/follow-up": "exempt:self",
    # The memory follow-up drawn under an answer (spec 2026-09-16 §2.4): a
    # UI affordance over the caller's own turn, no sensitive content.
    "GET /api/chat/landing": "exempt:ui_support",
    "GET /api/chat/skills": "exempt:ui_support",
    "GET /api/chat/suggestions": "exempt:ui_support",
    # -- app.api.chat_session_files --
    "GET /api/chat/sessions/{chat_id}/files": "exempt:self",
    "GET /api/chat/sessions/{chat_id}/files/download": "chat.session_file.download",
    # A preview reads the caller's OWN session file and returns a capped
    # glance of it — same self-scoped read as the listing above, which is why
    # it carries the listing's exemption and not the download's action. The
    # bytes-serving sibling does log: `…/raw` hands the real file to the
    # browser, which is the same egress `…/download` records.
    "GET /api/chat/sessions/{chat_id}/files/preview": "exempt:self",
    "GET /api/chat/sessions/{chat_id}/files/raw": "chat.session_file.download",
    "GET /api/chat/sessions/{chat_id}/files/thumb": "chat.session_file.download",
    # The manifest is metadata (status, slide count, image URLs), like the
    # /files/preview listing of a file's text.
    "GET /api/chat/sessions/{chat_id}/files/deck": "exempt:self",
    # A slide PNG is the file's content leaving the server, like /files/raw.
    "GET /api/chat/sessions/{chat_id}/files/deck/slide": "chat.session_file.download",
    # -- app.api.claude_md --
    "GET /api/admin/workspace-prompt-template": "exempt:ui_support",
    "GET /api/welcome": "exempt:ui_support",
    # -- app.api.cli_artifacts --
    "GET /cli/download": "exempt:static",
    "GET /cli/install.sh": "exempt:static",
    "GET /cli/latest": "exempt:static",
    "GET /cli/wheel/{wheel_name}": "exempt:static",
    # -- app.api.collections --
    "GET /api/collections": "exempt:ui_support",
    "GET /api/collections/search": "collection.search",
    "GET /api/collections/{collection_id}": "exempt:ui_support",
    "GET /api/collections/{collection_id}/files": "exempt:ui_support",
    "GET /api/collections/{collection_id}/folder-reindex/{job_id}": "exempt:ui_support",
    "GET /api/collections/{collection_id}/files/{file_id}/preview": "collection.file_preview",
    "GET /api/collections/{collection_id}/files/{file_id}/raw": "collection.file_download",
    # -- app.api.config_surface --
    "GET /api/admin/config-surface": "exempt:ui_support",
    # -- app.api.connectors --
    "GET /api/connectors/manifest": "exempt:ui_support",
    "GET /api/connectors/params": "exempt:ui_support",
    "GET /api/connectors/{slug}/prompt": "exempt:ui_support",
    # -- app.api.conversations_export (design 2026-09-08 §3.12) --
    # The evaluation-corpus pull. Real content (messages, tool calls), so a
    # cataloged action rather than exempt -- same reasoning as
    # `catalog.sample` / `collection.file_preview` above.
    "GET /api/admin/conversations/corpus": "conversations.export",
    # -- app.api.cowork_bundle --
    "GET /api/user/setup-tokens": "exempt:self",
    # -- app.api.data --
    "GET /api/data/{table_id}/check-access": "data.access_check",
    "GET /api/data/{table_id}/download": "data.download",
    # -- app.api.data_apps --
    "GET /api/data-apps": "exempt:ui_support",
    "GET /api/data-apps/labels": "exempt:self",
    "GET /api/data-apps/{slug}/ownership-offers": "data_app.ownership.offer_view",
    "GET /api/data-app-ownership-offers": "exempt:self",
    "GET /api/data-app-ownership-offers/people": "exempt:ui_support",
    "GET /api/data-apps/{slug}": "exempt:ui_support",
    "GET /api/data-apps/{slug}/logs": "data_app.logs_read",
    "GET /api/data-apps/{slug}/code/tree": "data_app.code.read",
    "GET /api/data-apps/{slug}/code/file": "data_app.code.read",
    "GET /api/data-apps/{slug}/code/changes": "data_app.code.read",
    "GET /api/data-apps/{slug}/usage": "data_app.usage_read",
    "GET /api/data-apps/{slug}/query-cost": "data_app.query_cost_read",
    "GET /api/data-apps/{slug}/collaborators": "exempt:ui_support",
    "GET /api/data-apps/{slug}/secrets": "data_app.secrets_list",
    "GET /api/data-apps/{slug}/readiness": "exempt:health",
    # -- app.api.data_apps_tables (app-owned tables, task C) --
    # Declaration + running stats (row/size/part counts) only — no row
    # content ever comes back from either GET.
    "GET /api/data-apps/{slug}/tables": "exempt:ui_support",
    "GET /api/data-apps/{slug}/tables/{table}": "exempt:ui_support",
    "GET /api/data-apps/{slug}/views": "exempt:ui_support",
    "GET /api/data-apps/{slug}/progress/{report}": "data_app.progress_read",
    "GET /api/data-apps/{slug}/trust": "data_app.trust_read",
    "GET /api/data-apps/{slug}/agent-access": "exempt:ui_support",
    "GET /api/data-apps/{slug}/ui-commands": "exempt:noise",
    "GET /api/data-apps/{slug}/files": "exempt:ui_support",
    "GET /api/data-apps/{slug}/screenshot": "exempt:ui_support",
    "GET /api/data-apps/{slug}/deployments": "exempt:ui_support",
    "GET /api/data-apps/{slug}/alerts": "data_app.alerts_read",
    "GET /api/data-apps/{slug}/alerts/deliveries": "data_app.alerts_read",
    "GET /api/data-apps/{slug}/deployments/{deployment_id}": "data_app.deployment_read",
    "GET /api/data-apps/{slug}/jobs": "exempt:ui_support",
    "GET /api/data-apps/{slug}/jobs/{name}/runs": "exempt:ui_support",
    "GET /api/data-apps/{slug}/jobs/{name}/runs/{run_id}": "data_app.job_run_read",
    "GET /api/admin/data-app-files-secrets": "data_app_files.secret.read",
    "GET /api/admin/data-apps/usage": "data_app.admin_apps_read",
    "GET /api/admin/data-apps/autoscaling/decisions": "data_app.admin_apps_read",
    # -- app.api.data_apps_git --
    "GET /data-apps.git/{slug}/{path:path}": "data_app.git_fetch",
    "GET /knowledge-repository.git/{path:path}": "exempt:self",
    "GET /api/me/knowledge-repository": "exempt:self",
    "GET /api/me/knowledge-repository/search": "knowledge_repository.searched",
    "GET /api/v1/me/shared-knowledge": "knowledge_repository.shared_listed",
    "GET /api/v1/me/shared-knowledge/search": "knowledge_repository.shared_searched",
    "GET /api/v1/me/shared-knowledge/{owner}/files/{path:path}": "knowledge_repository.shared_read",
    "GET /api/v1/me/knowledge-repository/shares": "knowledge_repository.shares_listed",
    "GET /api/v1/me/knowledge-repository/share-reads": "knowledge_repository.share_reads_read",
    "GET /api/me/knowledge-repository/files/{path:path}": "knowledge_repository.file_read",
    "GET /api/me/knowledge-repository/links": "knowledge_repository.links_read",
    "GET /api/admin/knowledge-repositories": "knowledge_repository.metadata_read",
    "GET /api/me/knowledge-repository/lease": "exempt:self",
    "GET /api/me/knowledge-repository/capture": "exempt:self",
    "GET /api/broker/knowledge-repository/lease": "exempt:self",
    "GET /api/broker/knowledge-repository/{path:path}": "exempt:self",
    # -- app.api.data_apps_proxy --
    "GET /api/data-apps-tls-check": "exempt:health",
    "GET /apps/{slug}": "exempt:ui_support",
    "GET /apps/{slug}/{path:path}": "exempt:noise",
    # -- app.api.data_packages --
    "GET /api/admin/data-packages": "exempt:ui_support",
    "GET /api/admin/data-packages/{pkg_id}": "exempt:ui_support",
    "GET /api/admin/data-packages/overview": "exempt:ui_support",
    "GET /api/admin/data-packages/{pkg_id}/overview": "exempt:ui_support",
    # -- app.api.db_state --
    "GET /api/admin/db/job/{job_id}": "exempt:noise",
    "GET /api/admin/db/state": "exempt:noise",
    "GET /api/desktop/macos/latest": "exempt:static",
    "GET /desktop/macos/{sha256}/{filename}": "exempt:static",
    # -- app.api.graph --
    # Retired `/api/facts/*` read aliases — see the mutating block above.
    "GET /api/facts/corrections": "exempt:ui_support",
    "GET /api/facts/facets": "exempt:ui_support",
    "GET /api/facts/ingest-runs": "exempt:ui_support",
    "GET /api/facts/type-map": "exempt:ui_support",
    "GET /api/facts/{subject_id}/claims": "graph.claims",
    "GET /api/graph/corrections": "exempt:ui_support",
    # Landed on `integration` in parallel with this wave. Both back the
    # Library's filter menu and type header: per-caller-visible labels and
    # counts, never claim text or document content — the content route below
    # (`/claims`) is the one that carries a real action.
    "GET /api/graph/facets": "exempt:ui_support",
    "GET /api/graph/ingest-runs": "exempt:ui_support",
    "GET /api/graph/type-map": "exempt:ui_support",
    "GET /api/graph/{subject_id}/claims": "graph.claims",
    # -- app.api.documentation --
    "GET /api/documentation": "exempt:static",
    "GET /api/documentation/api-reference": "exempt:static",
    "GET /api/documentation/{slug}": "exempt:static",
    "GET /api/setup-advanced": "exempt:static",
    "GET /api/setup/install": "exempt:static",
    "GET /api/home": "exempt:self",
    "GET /api/auth/login-options": "exempt:static",
    "GET /api/mcp-connect": "exempt:ui_support",
    # -- app.api.glossary --
    "GET /api/glossary": "exempt:ui_support",
    "GET /api/glossary/search": "exempt:ui_support",
    "GET /api/glossary/{glossary_id:path}": "exempt:ui_support",
    # -- app.api.health --
    "GET /api/debug/throw": "exempt:noise",
    "GET /api/health": "exempt:health",
    "GET /api/health/detailed": "exempt:health",
    "GET /api/version": "exempt:static",
    # -- app.api.health_probes --
    "GET /healthz": "exempt:health",
    "GET /readyz": "exempt:health",
    # -- app.api.initial_workspace --
    "GET /api/admin/initial-workspace": "exempt:ui_support",
    "GET /api/initial-workspace": "exempt:ui_support",
    "GET /api/initial-workspace.zip": "initial_workspace.fetch_started",
    # -- app.api.jira_webhooks --
    "GET /webhooks/jira/health": "exempt:health",
    # -- app.api.jobs --
    "GET /api/jobs": "exempt:noise",
    "GET /api/jobs/{job_id}": "exempt:noise",
    # -- app.api.keboola_login_projects --
    "GET /api/auth/keboola/projects": "exempt:self",
    # -- app.api.keboola_semantic_layer_refresh --
    "GET /api/admin/semantic-layer/coverage": "exempt:ui_support",
    # -- app.api.knowledge_digests --
    "GET /api/admin/knowledge-digests": "exempt:ui_support",
    "GET /api/admin/knowledge-digests/{digest_id}": "exempt:ui_support",
    # -- app.api.knowledge_search --
    "GET /api/knowledge/artifacts/{corpus_id}/download": "knowledge.artifact_download",
    # Landed on `integration` in parallel with this wave: the digest LIST
    # (titles/metadata for the UI); fetching a digest's CONTENT is the
    # audited route below.
    "GET /api/knowledge/digests": "exempt:ui_support",
    "GET /api/knowledge/digests/{digest_id}/content": "knowledge.digest_download",
    "GET /api/knowledge/search": "knowledge.search",
    # -- app.api.library --
    # Same posture as `GET /library` above: the same rows, over REST, for
    # the same authorization context (spec 2026-09-15 desktop-web IA
    # parity §2.3) — no content beyond what the page already renders to
    # this caller.
    "GET /api/library": "exempt:ui_support",
    # Same posture — one Library row plus its kind's detail model, for the
    # same authorization context; no content beyond what `/library`'s own
    # detail sheet already renders to this caller (task-3, spec §5.1 `show`).
    "GET /api/library/{kind}/{item_id:path}": "exempt:ui_support",
    "GET /api/library/page": "exempt:ui_support",
    "GET /api/library/collections/{slug}": "exempt:ui_support",
    "GET /api/library/collections/{slug}/facts": "exempt:ui_support",
    "GET /api/library/collections/{slug}/files/{file_id}": "exempt:ui_support",
    "GET /api/library/collections/{slug}/files/{file_id}/graph": "exempt:ui_support",
    "GET /api/library/folders/{collection_id}/files": "exempt:ui_support",
    "GET /api/library/facets/{facet}": "exempt:ui_support",
    # -- app.api.marketplace --
    "GET /api/marketplace/categories": "exempt:ui_support",
    "GET /api/marketplace/format-guide": "exempt:static",
    "GET /api/marketplace/curated/{marketplace_id}/{plugin_name}": "exempt:static",
    "GET /api/marketplace/curated/{marketplace_id}/{plugin_name}/agent/{agent_name}": "exempt:static",
    "GET /api/marketplace/curated/{marketplace_id}/{plugin_name}/asset/{path:path}": "exempt:static",
    "GET /api/marketplace/curated/{marketplace_id}/{plugin_name}/doc/{path:path}": "exempt:static",
    "GET /api/marketplace/curated/{marketplace_id}/{plugin_name}/mirrored/{key:path}": "exempt:static",
    "GET /api/marketplace/curated/{marketplace_id}/{plugin_name}/skill/{skill_name}": "exempt:static",
    "GET /api/marketplace/flea/{entity_id}/agent/{agent_name}": "exempt:static",
    "GET /api/marketplace/flea/{entity_id}/detail": "exempt:ui_support",
    "GET /api/marketplace/flea/{entity_id}/edit": "exempt:ui_support",
    "GET /api/marketplace/flea/{entity_id}/skill/{skill_name}": "exempt:static",
    "GET /api/marketplace/flea/{entity_id}/viewer": "exempt:ui_support",
    "GET /api/marketplace/items": "exempt:ui_support",
    # -- app.api.marketplaces --
    "GET /api/marketplaces": "exempt:ui_support",
    "GET /api/marketplaces/{marketplace_id}/plugins": "exempt:ui_support",
    # -- app.api.mcp_oauth_connect --
    "GET /api/mcp/oauth-client/callback": "mcp_oauth.connect",
    "GET /api/mcp/sources/{source_id}/oauth/authorize": "exempt:ui_support",
    "GET /api/source-credentials/callback": "source_access.connect",
    "GET /api/source-credentials/{connection}/connect": "exempt:ui_support",
    "GET /api/source-credentials": "exempt:self",
    # -- app.api.mcp_passthrough --
    "GET /api/mcp/passthrough/tools": "exempt:ui_support",
    "GET /api/mcp/passthrough/sources/{source_id}": "exempt:ui_support",
    "GET /api/mcp/passthrough/instructions": "exempt:ui_support",
    # -- app.api.mcp_streamable --
    "GET /.well-known/oauth-authorization-server": "exempt:static",
    "GET /.well-known/oauth-authorization-server/api/mcp/http": "exempt:static",
    "GET /.well-known/oauth-protected-resource/api/mcp/http": "exempt:static",
    "GET /.well-known/openid-configuration": "exempt:static",
    "GET /.well-known/openid-configuration/api/mcp/http": "exempt:static",
    "GET /api/mcp/http": "exempt:noise",
    # -- app.api.mcp_user_secrets --
    "GET /api/mcp/sources/{source_id}/my-secret": "mcp_user_secret.read",
    # -- app.api.llms_txt --
    # Public, secret-free setup guide an agent fetches from the two-line
    # prompt on /home — a served discovery document, like /.well-known/*.
    "GET /llms.txt": "exempt:static",
    # -- app.api.me --
    "GET /api/me": "exempt:self",
    "GET /api/me/external-identity": "exempt:self",
    "GET /api/me/profile": "exempt:self",
    "GET /api/me/connections": "exempt:self",
    "GET /api/me/home-stats": "exempt:self",
    "GET /api/me/onboarding-status": "exempt:self",
    # -- app.api.me_stats --
    "GET /api/me/stats/claude-enterprise": "usage.claude_enterprise_view",
    "GET /api/me/stats/queries": "exempt:self",
    "GET /api/me/stats/sessions": "exempt:self",
    "GET /api/me/sessions/ratings": "exempt:self",
    "GET /api/me/sessions/ratings/history": "exempt:self",
    "GET /api/me/stats/summary": "usage.leaderboard_view",
    "GET /api/me/stats/sync": "exempt:self",
    "GET /api/me/stats/tokens": "exempt:self",
    # -- app.api.memory --
    # Run-history rows: outcomes, counters, a policy fingerprint (a hash,
    # never the policy prose) — no document content, no secrets. Same
    # exemption class as the SharePoint extraction run-history drawer's
    # `GET …/extraction/runs` (issue #1971 Part 3).
    "GET /api/memory/admin/detection-runs": "exempt:ui_support",
    "GET /api/memory/bundle": "memory.bundle_download",
    "GET /api/memory/domains": "exempt:ui_support",
    "GET /api/memory/signals": "memory.signals_browse",
    "GET /api/memory/proposals": "memory.proposals_browse",
    "GET /api/memory/proposals/{proposal_id}": "memory.proposals_browse",
    "GET /api/memory/items": "memory.items_browse",
    "GET /api/memory/items/{item_id}": "memory.items_browse",
    "GET /api/memory/items/{item_id}/usage": "memory.items_browse",
    "GET /api/brain-pages/pages/{artifact_id}/sentences": "artifact.read",
    "GET /api/brain-pages/pages/{artifact_id}/sentences/{sentence_id}": "memory.evidence_opened",
    "GET /api/brain-pages/pages/{artifact_id}/suggestions": "memory.proposals_browse",
    "GET /api/brain-pages/read": "artifact.read",
    "GET /api/brain-pages/learned": "memory.changes_browse",
    "GET /api/brain/overview": "exempt:self",
    "GET /api/memory/reach": "memory.items_browse",
    "GET /api/memory/open-questions": "memory.signals_browse",
    "GET /api/memory/open-questions/{question_id}": "memory.signals_browse",
    "GET /api/memory/improvements": "memory.improvements_read",
    "GET /api/memory/curated-questions": "memory.signals_browse",
    "GET /api/memory/question-asks": "exempt:self",
    "GET /api/memory/owner-digest": "exempt:self",
    "GET /api/memory/question-asks/{ask_id}": "exempt:self",
    "GET /api/memory/source-gaps": "memory.signals_browse",
    "GET /api/decisions/bundle": "decision.bundle_download",
    "GET /api/decisions/people": "decision.people_search",
    "GET /api/decisions": "decision.browse",
    "GET /api/decisions/{decision_id}": "decision.browse",
    "GET /api/decision-requests": "decision_request.browse",
    "GET /api/decision-requests/{request_id}": "decision_request.browse",
    "GET /api/memory/pipeline": "exempt:ui_support",
    "GET /api/memory/impact": "exempt:ui_support",
    "GET /api/memory/use-report": "exempt:ui_support",
    "GET /api/memory/use-report/judge/{job_id}": "memory.use_judge_result",
    "GET /api/memory/checks": "memory_check.browse",
    "GET /api/memory/checks/{check_id}": "memory_check.browse",
    "GET /api/memory/received": "exempt:self",
    # -- app.api.memory_domain_suggestions --
    "GET /api/admin/memory-domain-suggestions": "exempt:ui_support",
    "GET /api/admin/memory-domain-suggestions/count-pending": "exempt:ui_support",
    "GET /api/memory-domain-suggestions/mine": "exempt:self",
    # -- app.api.memory_domains --
    "GET /api/admin/memory-domains": "exempt:ui_support",
    "GET /api/admin/memory-domains/{domain_id}": "exempt:ui_support",
    # -- app.api.metadata --
    "GET /api/admin/metadata/{table_id}": "exempt:ui_support",
    # -- app.api.metrics --
    "GET /api/metrics": "exempt:ui_support",
    "GET /api/metrics/{metric_id:path}": "exempt:ui_support",
    "GET /api/metric-approvals/{metric_id:path}/preview": "exempt:ui_support",
    "GET /api/cant-answer-reports": "exempt:self",
    "GET /api/admin/data-requests": "data_request.list",
    "GET /api/admin/data-requests/{request_id}": "data_request.read",
    "GET /api/certification-requests/suggestions": "exempt:ui_support",
    "GET /api/certification-requests/prefill": "exempt:ui_support",
    "GET /api/admin/certification-requests": "exempt:ui_support",
    "GET /api/certified-queries": "exempt:ui_support",
    "GET /api/certified-queries/{query_id}": "exempt:ui_support",
    # -- app.api.my_stack --
    "GET /api/my-stack": "exempt:self",
    # -- app.api.news --
    "GET /api/admin/news/current": "exempt:ui_support",
    "GET /api/admin/news/draft": "exempt:ui_support",
    "GET /api/admin/news/versions": "exempt:ui_support",
    "GET /api/admin/news/versions/{version}": "exempt:ui_support",
    # -- app.api.observability --
    "GET /api/admin/observability/facets": "exempt:ui_support",
    "GET /api/admin/observability/kpis": "exempt:ui_support",
    "GET /api/admin/observability/views": "exempt:ui_support",
    # -- app.api.ontology --
    "GET /api/admin/ontology/drafts": "exempt:ui_support",
    "GET /api/admin/ontology/drafts/{draft_id}": "exempt:ui_support",
    "GET /api/admin/agents": "admin.agents_browse",
    "GET /api/admin/agents/{agent_id}/sharing-history": "admin.agents_browse",
    "GET /api/admin/agents/{agent_id}/share-preview": "admin.agents_browse",
    "GET /api/admin/agents/{agent_id}/tools": "admin.agent_tools_inspect",
    # -- app.api.prompts --
    "GET /api/admin/agents/{agent_id}/prompt-binding": "exempt:ui_support",
    "GET /api/v1/agents/{agent_id}/instruction-artifact": "exempt:ui_support",
    "GET /api/v1/agents/{agent_id}/instruction-revisions": "agent.instructions.read",
    "GET /api/v1/agents/{agent_id}/instruction-revisions/{revision_id}": "agent.instructions.read",
    "GET /api/v1/agents/{agent_id}/voice-settings": "exempt:ui_support",
    "GET /api/v1/voice/calls/current": "voice.call.current_read",
    "GET /api/admin/agents/prompt-bindings": "exempt:ui_support",
    "GET /api/admin/prompts/iwt-files": "exempt:ui_support",
    "GET /api/admin/prompts/{kind}": "exempt:ui_support",
    # -- app.api.recipes --
    "GET /api/admin/recipes": "exempt:ui_support",
    "GET /api/admin/recipes/{recipe_id}": "exempt:ui_support",
    "GET /api/recipes": "exempt:ui_support",
    "GET /api/recipes/{slug}": "exempt:ui_support",
    "GET /api/recipes/{slug}/detail": "exempt:ui_support",
    # -- app.api.scripts --
    "GET /api/scripts": "exempt:ui_support",
    # -- app.api.semantic_feedback --
    # The admin queue of "that answer looked wrong" reports. Other people's
    # submissions, but a moderation QUEUE backing a page, same shape and same
    # posture as `GET /api/admin/store/submissions` above.
    "GET /api/admin/semantic-feedback": "exempt:ui_support",
    "GET /api/metric-catalog/{metric_id:path}/waiting": "exempt:ui_support",
    # -- app.api.semantic_layer_coverage --
    "GET /api/admin/semantic-layer/health": "exempt:ui_support",
    "GET /api/admin/semantic-layer/page-context": "exempt:ui_support",
    "GET /api/v1/agent-builder/page-context": "exempt:self",
    "GET /api/admin/semantic-layer/mutes": "exempt:ui_support",
    "GET /api/admin/semantic-model/coverage": "exempt:ui_support",
    # -- app.api.semantic_models --
    "GET /api/admin/semantic-coverage": "exempt:ui_support",
    "GET /api/admin/semantic-coverage/drafter-access": "exempt:ui_support",
    "GET /api/admin/semantic-models": "exempt:ui_support",
    "GET /api/admin/semantic-models/{model_id:path}": "exempt:ui_support",
    "GET /api/admin/semantic-sources": "exempt:ui_support",
    "GET /api/admin/semantic-sources/{source_id}": "exempt:ui_support",
    # The `agnes pull` delivery channel for the local semantic cache — a
    # BUNDLE of every model the caller can read, which is data content
    # leaving the server. Real action, exactly like its siblings
    # `memory.bundle_download` and `store.bundle_download`; the handler
    # writes no row of its own, so the read path emits this one.
    "GET /api/semantic-models/bundle": "semantic_model.bundle_download",
    "GET /api/semantic-models/context": "exempt:ui_support",
    "GET /api/semantic-models/schema": "exempt:ui_support",
    "GET /api/semantic-models/search": "exempt:ui_support",
    "GET /api/semantic-models/{slug}.yaml": "exempt:ui_support",
    "GET /api/semantic-models/{slug}/objects/{object_id:path}": "exempt:ui_support",
    "GET /api/semantic-models/{slug}/overview": "exempt:ui_support",
    "GET /api/semantic-layer/overview": "exempt:ui_support",
    "GET /api/semantic-models/{slug}/annotations": "semantic_model.annotations_read",
    "GET /api/admin/semantic-dataset-links": "semantic_dataset_links.browse",
    "GET /api/admin/semantic-dataset-links/unmapped": "semantic_dataset_links.browse",
    "GET /api/admin/semantic-annotations": "semantic_annotations.browse",
    "GET /api/admin/semantic-annotations/{annotation_id}": "semantic_annotations.browse",
    # -- app.api.settings --
    "GET /api/settings": "exempt:self",
    # -- app.api.share_requests_admin --
    "GET /api/admin/share-requests": "exempt:ui_support",
    "GET /api/v1/chat-connections": "exempt:self",
    "GET /api/v1/chat-connections/card": "exempt:self",
    "GET /api/v1/package-access/card": "exempt:self",
    "GET /api/v1/agent-settings-changes": "agent.settings_change.read",
    "GET /api/v1/agent-settings-changes/current": "exempt:self",
    "GET /api/v1/agent-settings-changes/secret-card": "agent.settings_change.read",
    # -- app.api.sharing --
    "GET /api/sharing/groups": "exempt:ui_support",
    "GET /api/sharing/{resource_type}/{resource_id}": "exempt:ui_support",
    # -- app.api.stack --
    "GET /api/stack": "exempt:self",
    "GET /api/stack/artefacts/candidates": "exempt:self",
    "GET /api/stack/browse": "exempt:self",
    # -- app.api.stack_views --
    "GET /api/data-packages/{slug}": "exempt:ui_support",
    "GET /api/data-packages/{slug}/detail": "exempt:ui_support",
    "GET /api/knowledge/definition-usage": "exempt:ui_support",
    "GET /api/knowledge/memory-items": "memory.items_browse",
    "GET /api/knowledge/topics": "knowledge_topic.browse",
    "GET /api/knowledge/reports/route": "exempt:ui_support",
    "GET /api/knowledge/reports/open": "knowledge_report.browse",
    "GET /api/memory/domains/{slug}": "exempt:ui_support",
    "GET /api/memory/overview": "exempt:ui_support",
    # -- app.api.store --
    "GET /api/store/bundle.zip": "store.bundle_download",
    "GET /api/store/categories": "exempt:ui_support",
    "GET /api/store/guardrails": "exempt:ui_support",
    "GET /api/store/entities": "exempt:ui_support",
    "GET /api/store/entities/{entity_id}": "exempt:ui_support",
    "GET /api/store/entities/{entity_id}/docs/{filename}": "exempt:ui_support",
    "GET /api/store/entities/{entity_id}/files": "exempt:ui_support",
    "GET /api/store/entities/{entity_id}/markdown": "exempt:ui_support",
    "GET /api/store/entities/{entity_id}/photo": "exempt:static",
    "GET /api/store/entities/{entity_id}/status": "exempt:ui_support",
    "GET /api/store/owners": "exempt:ui_support",
    # -- app.api.store_lint_admin --
    "GET /api/admin/store/lint-findings": "exempt:ui_support",
    # -- app.api.sync --
    "GET /api/sync/manifest": "manifest.fetch",
    "GET /api/sync/settings": "exempt:ui_support",
    "GET /api/sync/status": "exempt:noise",
    "GET /api/sync/table-subscriptions": "exempt:ui_support",
    # -- app.api.telegram --
    "GET /api/telegram/status": "exempt:self",
    # -- app.api.tokens --
    "GET /auth/admin/tokens": "token.list",
    "GET /auth/tokens": "token.list",
    "GET /auth/tokens/{token_id}": "token.list",
    # -- app.api.admin_service_accounts (issue #1534) — surfaces a per-account
    # PAT summary (count/last_used_at/soonest expiry), the same sensitivity
    # class as the admin all-tokens listing above.
    "GET /api/admin/service-accounts": "token.list",
    "GET /api/admin/issue-connectors": "issue_connector.read",
    "GET /api/admin/issue-connectors/{connector_id}": "issue_connector.read",
    "GET /api/issue-connector/v1/me": "exempt:self",
    "GET /api/issue-connector/v1/feed": "issue.connector_feed_read",
    "GET /api/issue-connector/v1/links": "issue.connector_links_read",
    "GET /api/admin/service-accounts/{service_account_id}": "user.service_account_read",
    "GET /api/admin/service-accounts/{service_account_id}/artifact-audience": "exempt:ui_support",
    "GET /api/admin/service-accounts/{service_account_id}/bound-apps": "exempt:ui_support",
    "GET /api/admin/service-accounts/{service_account_id}/policy-tables": "exempt:ui_support",
    "GET /api/own-groups": "exempt:self",
    "GET /api/own-groups/{group_id}/members": "exempt:self",
    # -- app.api.users --
    "GET /api/users": "exempt:ui_support",
    "GET /api/users/summary": "exempt:ui_support",
    "GET /api/users/{user_id}": "exempt:ui_support",
    # -- app.api.v2_catalog --
    "GET /api/v2/catalog": "catalog.list",
    # -- app.api.v2_marketplace --
    "GET /api/v2/marketplace/skills": "exempt:ui_support",
    "GET /api/v2/marketplace/native-skill": "exempt:ui_support",
    "GET /api/v2/marketplace/skill": "marketplace.skill.read",
    # -- app.api.v2_sample --
    "GET /api/v2/sample/{table_id}": "catalog.sample",
    # -- app.api.v2_schema --
    "GET /api/v2/schema/{table_id}": "catalog.schema",
    # -- app.api.welcome --
    "GET /api/admin/welcome-template": "exempt:ui_support",
    # -- app.api.whats_new --
    # Same posture as `GET /whats-new` above: a static, bundled document
    # (the shipped CHANGELOG.md + this build's pending changelog.d/
    # fragments), not user data.
    "GET /api/whats-new": "exempt:static",
    # -- app.auth.mcp_oauth --
    "GET /api/mcp/oauth/consent": "exempt:ui_support",
    # -- app.auth.providers.google --
    "GET /auth/google/callback": "exempt:ui_support",
    "GET /auth/google/login": "exempt:ui_support",
    # -- app.auth.providers.keboola --
    "GET /auth/keboola/callback": "exempt:ui_support",
    "GET /auth/keboola/login": "exempt:ui_support",
    # -- app.auth.providers.microsoft --
    "GET /auth/microsoft/callback": "exempt:ui_support",
    "GET /auth/microsoft/login": "exempt:ui_support",
    # -- app.auth.providers.sso --
    "GET /auth/sso/callback": "exempt:ui_support",
    "GET /auth/sso/login": "exempt:ui_support",
    # -- app.main --
    "GET /docs": "exempt:static",
    "GET /openapi.json": "exempt:static",
    "GET /redoc": "exempt:static",
    # -- app.marketplace_server.git_router --
    "GET /marketplace.git/{path:path}": "marketplace.git_fetch",
    # -- app.marketplace_server.router --
    "GET /marketplace.zip": "marketplace.bundle_download",
    "GET /marketplace/cowork/{prefixed_name}.zip": "marketplace.bundle_download",
    "GET /marketplace/info": "exempt:ui_support",
    # -- app.observability.metrics --
    "GET /metrics": "exempt:health",
    # -- app.web.router --
    "GET /": "exempt:ui_support",
    "GET /_debug/throw/exc": "exempt:noise",
    "GET /_debug/throw/http/{code:int}": "exempt:noise",
    # A plain alias to GET /me/activity (design doc 2026-09-23, named browse
    # destinations) — same posture as that route, since it is nothing but a
    # redirect to it.
    "GET /activity": "exempt:ui_support",
    "GET /activity-center": "exempt:ui_support",
    "GET /admin/agent-prompt": "exempt:ui_support",
    "GET /admin/corporate-memory": "exempt:ui_support",
    "GET /admin/grants": "exempt:ui_support",
    "GET /admin/groups": "exempt:ui_support",
    "GET /admin/groups/{group_id}": "exempt:ui_support",
    "GET /admin/initial-workspace": "exempt:ui_support",
    "GET /admin/linked-apps/new": "exempt:ui_support",
    "GET /admin/scheduler-runs": "exempt:ui_support",
    "GET /admin/usage": "exempt:ui_support",
    "GET /admin/workspace-prompt": "exempt:ui_support",
    # The second tab on /agents — an HTML page reading the caller's own
    # schedules and their outcomes. Same posture as the builder beside it.
    "GET /agents/schedules": "exempt:ui_support",
    "GET /apps/detail/{slug}": "exempt:ui_support",
    "GET /apps/detail/{slug}/code": "exempt:ui_support",
    "GET /apps/view/{slug}": "exempt:ui_support",
    "GET /artefacts": "exempt:ui_support",
    "GET /ask": "exempt:ui_support",
    "GET /catalog": "exempt:ui_support",
    "GET /catalog/semantics": "exempt:ui_support",
    "GET /agents/build": "exempt:ui_support",
    "GET /agents/settings": "exempt:ui_support",
    "GET /agents/templates": "exempt:ui_support",
    "GET /agents/templates/{template_id}": "exempt:ui_support",
    "GET /agents/{agent_id}": "exempt:ui_support",
    "GET /corporate-memory": "exempt:ui_support",
    "GET /how-it-works": "exempt:ui_support",
    "GET /install": "exempt:ui_support",
    # The "search facets" typeahead JSON endpoint (round 3 of the 2026-09-03
    # incident) — reads the same entity-facet vocabulary the index's own
    # Filter menu renders (`_entity_facet_spec`), scoped to collections the
    # caller can already see. No content beyond facet label/count, same
    # posture as the index it extends.
    "GET /library/facets/{facet}": "exempt:ui_support",
    "GET /me/ai-connector": "exempt:ui_support",
    "GET /me/connections": "exempt:ui_support",
    "GET /me/cowork": "exempt:ui_support",
    "GET /me/mcp": "exempt:ui_support",
    "GET /me/memories": "exempt:ui_support",
    "GET /notifications": "exempt:ui_support",
    "GET /me/profile": "exempt:ui_support",
    "GET /settings": "exempt:ui_support",
    "GET /me/stats": "exempt:ui_support",
    "GET /api/news": "exempt:ui_support",
    "GET /profile/sessions": "exempt:ui_support",
    "GET /profile/sessions/{filename}": "session_download",
    "GET /stack": "exempt:ui_support",
    # -- app.api.issues (issue reporting, step 1) -------------------------
    "GET /api/admin/issues": "issue.queue_read",
    "GET /api/admin/issue-triage/rubric": "exempt:ui_support",
    "GET /api/admin/issue-triage/health": "issue.triage_health_read",
    "GET /api/admin/issue-triage/history": "issue.triage_history_read",
    "GET /api/issues/assigned": "issue.responder_queue_read",
    "GET /api/issues/mine": "exempt:ui_support",
    "GET /api/issues/shared": "issue.shared_read",
    "GET /api/issues/{issue_id}": "issue.read",
    "GET /api/issues/{issue_id}/screenshot": "issue.read",
    "GET /api/issues/{issue_id}/participant-search": "issue.participant_search",
    # -- app.api.artifacts / app.api.artifact_comments / design_systems /
    # artifacts_admin (spec 2026-09-15, plan Task 6) -----------------------
    "GET /api/artifacts": "artifact.read",
    "GET /api/artifacts/facets": "artifact.read",
    "GET /api/artifacts/review": "artifact.read",
    "GET /api/artifacts/tags": "exempt:self",
    "GET /api/artifacts/working-copies": "exempt:self",
    "GET /api/artifacts/{artifact_id}/working-copy": "exempt:self",
    "GET /api/artifacts/working-copies/{working_copy_id}": "exempt:self",
    "GET /api/artifacts/working-copies/{working_copy_id}/assist/chat": "exempt:self",
    "GET /api/artifacts/people": "exempt:ui_support",
    "GET /api/artifacts/{artifact_id}": "artifact.read",
    "GET /api/artifacts/{artifact_id}/versions": "artifact.read",
    "GET /api/artifacts/{artifact_id}/page-context": "artifact.read",
    "GET /api/artifacts/{artifact_id}/ask-context": "artifact.read",
    "GET /api/artifacts/{artifact_id}/versions/{number}": "artifact.read",
    "GET /api/artifacts/{artifact_id}/versions/{number}/outline": "artifact.read",
    "GET /api/artifacts/{artifact_id}/versions/{number}/parts/{part}": "artifact.read",
    "GET /api/artifacts/{artifact_id}/diff/{spec}": "artifact.read",
    "GET /api/artifacts/{artifact_id}/comments": "artifact.read",
    "GET /api/artifacts/{artifact_id}/comments/mentionable": "exempt:ui_support",
    "GET /api/artifacts/{artifact_id}/comments/{thread_id}": "artifact.read",
    "GET /api/artifacts/access-requests": "artifact.access_request.list",
    "GET /api/artifacts/access-requests/mine": "artifact.access_request.view",
    "GET /api/artifacts/access-requests/{request_id}": "artifact.access_request.view",
    "GET /api/artifacts/{artifact_id}/ownership-transfer": "artifact.ownership.offer_view",
    "GET /api/artifact-ownership-transfers/{transfer_id}": "artifact.ownership.offer_view",
    "GET /api/me/artifact-ownership-transfers": "exempt:self",
    "GET /api/artifacts/{artifact_id}/actions": "artifact.read",
    "GET /api/artifacts/{artifact_id}/action-runs/{run_id}": "artifact.action.read",
    "GET /api/artifacts/{artifact_id}/actions/{action_id}/previews/{preview_id}": "artifact.action.read",
    "GET /api/workflows": "artifact.read",
    "GET /api/workflows/{artifact_id}/runs": "artifact.read",
    "GET /api/workflows/{artifact_id}/runs/summary": "artifact.read",
    "GET /api/workflows/{artifact_id}/form": "workflow.form.view",
    "GET /api/workflows/{artifact_id}/form-runs": "workflow.form.view",
    "GET /api/workflows/{artifact_id}/run-card": "workflow.run_card.view",
    "GET /api/workflow-runs/{run_id}": "workflow.run.read",
    "GET /api/workflows/dsl": "exempt:static",
    "GET /api/workflows/connection-tools": "exempt:ui_support",
    "GET /api/workflows/templates": "exempt:static",
    "GET /api/workflows/templates/{template_id}": "exempt:static",
    "GET /api/workflow-approvals": "exempt:self",
    "GET /api/workflow-approvals/{approval_id}": "exempt:self",
    "GET /api/workflow-tasks": "exempt:self",
    "GET /api/workflow-tasks/{task_id}": "exempt:self",
    "GET /api/workflows/{artifact_id}": "artifact.read",
    "GET /api/workflows/{artifact_id}/readiness": "artifact.read",
    "GET /api/workflows/{artifact_id}/consents": "artifact.read",
    "GET /api/workflows/{artifact_id}/consent-request": "exempt:self",
    "GET /api/workflows/{artifact_id}/deputies": "artifact.read",
    "GET /api/workflows/{artifact_id}/event-webhook": "workflow.event_webhook.read",
    "GET /api/workflows/{artifact_id}/webhook-trigger": "workflow.webhook_trigger.read",
    "GET /api/artifacts/{artifact_id}/decisions": "artifact.read",
    "GET /api/artifacts/{artifact_id}/archive": "artifact.exported",
    "GET /api/artifacts/imports/{artifact_id}": "exempt:self",
    "GET /api/artifacts/{artifact_id}/decisions/{decision_id}": "artifact.read",
    # Turning a reader link's share id into the API id (same read gate).
    "GET /api/artifacts/by-share/{share_id}": "artifact.read",
    "GET /api/artifacts/by-code/{words}": "artifact.read",
    # Readers' watches: the caller's own channels and watches. The admin-only
    # `?all=true` branch of the per-artifact list writes its own
    # `artifact.watch.list_all` row (another user's data).
    "GET /api/me/artifact-watch-channels": "exempt:self",
    "GET /api/me/artifact-watches": "exempt:self",
    "GET /api/artifacts/{artifact_id}/watches": "exempt:self",
    "GET /api/me/artifact-follows": "exempt:self",
    "GET /api/me/recent-artifacts": "exempt:self",
    "GET /api/me/recent-artifacts/settings": "exempt:self",
    "GET /api/me/artifact-events": "exempt:self",
    "GET /api/me/artifact-updates/settings": "exempt:self",
    "GET /api/me/artifact-updates": "exempt:self",
    "GET /api/me/artifact-updates/rules": "exempt:self",
    "GET /api/me/artifact-updates/digests": "exempt:self",
    "GET /api/me/artifact-updates/digests/{digest_id}": "exempt:self",
    # Wave 2 Task 5 (spec §3): a distinct action from "artifact.read" —
    # this is specifically the readership panel, not the document.
    "GET /api/artifacts/{artifact_id}/reads": "artifact.reads.read",
    "GET /api/artifacts/{artifact_id}/visits": "artifact.visits.read",
    "GET /api/artifacts/{artifact_id}/guests": "artifact.guest.list",
    # `/webhooks` (list) is left exempt: listing config a manager already has
    # full write access to carries no additional read signal.
    "GET /api/artifacts/{artifact_id}/webhooks": "exempt:ui_support",
    "GET /api/artifacts/{artifact_id}/data-settings": "artifact.read",
    "GET /api/artifacts/{artifact_id}/code-review": "artifact.read",
    "GET /api/artifacts/{artifact_id}/space-curation": "artifact.read",
    "GET /api/artifacts/{artifact_id}/space-index": "artifact.read",
    "GET /api/artifacts/{artifact_id}/space-map": "artifact.read",
    "GET /api/artifacts/{artifact_id}/space-members": "artifact.read",
    "GET /api/artifacts/{artifact_id}/spaces": "artifact.read",
    "GET /api/artifacts/{artifact_id}/data-status": "exempt:ui_support",
    "GET /api/artifacts/{artifact_id}/live-data-status": "artifact.read",
    "GET /api/artifacts/{artifact_id}/data-progress": "exempt:noise",
    "GET /api/artifacts/{artifact_id}/presence": "artifact.presence.read",
    "GET /api/artifacts/{artifact_id}/pages": "artifact.read",
    "GET /api/artifacts/{artifact_id}/pages/{page_id}": "artifact.read",
    "GET /api/artifacts/{artifact_id}/pages/{page_id}/content": "artifact.read",
    "GET /api/artifacts/{artifact_id}/pages/{page_id}/versions": "artifact.read",
    "GET /api/artifacts/{artifact_id}/pages/{page_id}/links": "artifact.read",
    "GET /api/artifacts/{artifact_id}/assets": "artifact.read",
    "GET /api/artifacts/{artifact_id}/assets/{sha256}": "artifact.read",
    "GET /api/artifacts/{artifact_id}/assets/{sha256}/preview": "exempt:noise",
    "GET /api/artifacts/{artifact_id}/comments/{thread_id}/images/{sha256}": "exempt:noise",
    "GET /api/artifacts/{artifact_id}/pages/{page_id}/outline": "artifact.read",
    "GET /api/artifacts/{artifact_id}/pages/{page_id}/sections/{section_id}": "artifact.read",
    "GET /api/artifacts/{artifact_id}/agent-content-grants": "artifact.read",
    "GET /api/artifacts/{artifact_id}/links": "artifact.read",
    "GET /api/artifacts/{artifact_id}/nearby": "artifact.read",
    "GET /api/artifacts/{artifact_id}/context": "artifact.read",
    "GET /api/artifacts/{artifact_id}/knowledge": "artifact.read",
    "GET /api/artifacts/{artifact_id}/data": "artifact.read",
    # Ask Agnes in Artifacts phase 1 (Task 2): main-origin content and
    # per-query data reads, the same action as every other artifact read.
    "GET /api/artifacts/{artifact_id}/content": "artifact.read",
    "GET /api/artifacts/{artifact_id}/markdown": "artifact.read",
    "GET /api/artifacts/{artifact_id}/sheet": "artifact.sheet.read",
    "GET /api/artifacts/{artifact_id}/sheet/workbook": "artifact.sheet.read",
    "GET /api/artifacts/{artifact_id}/sheet/range": "artifact.sheet.read",
    "GET /api/artifacts/{artifact_id}/sheet/changes": "exempt:noise",
    "GET /api/artifacts/{artifact_id}/cover": "exempt:ui_support",
    "GET /api/artifacts/thumbs": "artifact.thumbs.read",
    "GET /api/artifacts/{artifact_id}/data/{name}": "artifact.read",
    "GET /api/artifacts/{artifact_id}/data/{name}/runs/{run_key}": "artifact.read",
    "GET /api/admin/artifacts/usage": "artifact.usage",
    "GET /api/admin/artifacts/overview": "artifact.admin.overview",
    "GET /api/admin/artifacts/inventory": "artifact.admin.inventory",
    "GET /api/admin/artifacts/deactivated-owners": "artifact.ownership.deactivated_owners",
    "GET /api/admin/artifact-data-approvals": "artifact.data_approval.list",
    "GET /api/admin/artifacts/owned-by/{user_id}": "artifact.ownership.owned_list",
    # The switch's state + the configured provider/model name (never a key).
    "GET /api/admin/artifacts/summaries": "exempt:ui_support",
    # The model picker's options: provider name and model ids, never a key.
    "GET /api/admin/artifacts/code-review/models": "exempt:ui_support",
    # No cataloged read action exists for design systems (only their four
    # mutations do -- src.audit_events.CATALOG); the catalogue is readable
    # by every signed-in user (spec section 12) with nothing sensitive in a
    # listing, so these are UI-support reads rather than a new action.
    "GET /api/design-systems": "exempt:ui_support",
    "GET /api/design-systems/resolve": "exempt:ui_support",
    "GET /api/artifact-starters/{kind}": "exempt:ui_support",
    "GET /api/content-systems": "exempt:ui_support",
    "GET /api/content-systems/{ref:path}": "content_system.read",
    "GET /api/content-systems/{ref:path}/page": "content_system.read",
    "GET /api/design-systems/{ref}": "exempt:ui_support",
    "GET /api/admin/design-systems/examples": "exempt:ui_support",
    # -- app.api.artifacts_reader (host) --------------------------------
    "GET /_pub/p/confluence/{cloud_id}/{page_id}": "exempt:noise",
    "GET /_pub/p/{share_id}": "exempt:noise",
    "GET /_pub/p/{share_id}/pages": "exempt:noise",
    "GET /_pub/p/{share_id}/map": "artifact.read",
    "GET /_pub/p/{share_id}/pages/{page_id}": "exempt:noise",
    "GET /_pub/p/{share_id}/pages/{page_id}/v/{number}": "exempt:noise",
    "GET /_pub/p/{share_id}/pages/{page_id}/v/{number}/embed": "exempt:noise",
    "GET /_pub/p/{share_id}/pages/{page_id}/v/{version}/raw": "exempt:noise",
    "GET /_pub/p/{share_id}/pages/{page_id}/raw": "exempt:noise",
    "GET /_pub/p/{share_id}/pages/{page_id}/export/markdown": "artifact.read",
    "GET /_pub/p/{share_id}/pages/{page_id}/versions": "exempt:noise",
    "GET /_pub/p/{share_id}/pages/{page_id}/review": "exempt:noise",
    "GET /_pub/p/{share_id}/pages/{page_id}/v/{number}/review": "exempt:noise",
    "GET /_pub/p/{share_id}/pages/{page_id}/review/frame": "exempt:noise",
    "GET /_pub/p/{share_id}/raw": "exempt:noise",
    "GET /_pub/p/{share_id}/sheet.xlsx": "artifact.read",
    "GET /_pub/p/{share_id}/v/{number}": "exempt:noise",
    # The read-only preview the main origin's compare modal frames: the same
    # act of reading one version as the route above, so the same posture.
    "GET /_pub/p/{share_id}/v/{number}/embed": "exempt:noise",
    "GET /_pub/w/{working_copy_id}/preview": "exempt:noise",
    "GET /_pub/p/{share_id}/source": "exempt:noise",
    "GET /_pub/p/{share_id}/cover.{ext}": "exempt:noise",
    "GET /_pub/p/{share_id}/assets/{sha256}": "exempt:noise",
    "GET /_pub/p/{share_id}/comments/{thread_id}/images/{sha256}": "exempt:noise",
    "GET /_pub/p/{share_id}/review": "exempt:noise",
    "GET /_pub/p/{share_id}/respond": "exempt:noise",
    "GET /_pub/p/{share_id}/drafts": "exempt:self",
    "GET /_pub/p/{share_id}/drafts/{version}": "exempt:self",
    "GET /_pub/p/{share_id}/receipts/{ref}": "exempt:self",
    "GET /_pub/p/{share_id}/review/frame": "exempt:noise",
    "GET /_pub/p/{share_id}/guest/frame": "exempt:noise",
    "GET /_pub/p/{share_id}/guest": "exempt:ui_support",
    "GET /_pub/p/{share_id}/guest/link": "exempt:ui_support",
    "GET /_pub/p/{share_id}/signin": "exempt:noise",
    # Two exceptions to that blanket, and they are the repo-wide read
    # policy's, not this spec's: a DOWNLOAD and a BUNDLE always get a real
    # action (tests/test_audit_read_posture.py::test_sensitive_reads_are_
    # not_exempt enforces it). An anonymous reader still produces no row --
    # there is no identity to attribute one to -- so the flood spec §17
    # worries about does not materialise from these two either.
    "GET /_pub/p/{share_id}/export/markdown": "artifact.read",
    "GET /_pub/p/{share_id}/meta": "exempt:noise",
    "GET /_pub/p/{share_id}/live": "exempt:noise",
    "GET /_pub/p/{share_id}/head": "exempt:noise",
    "GET /_pub/p/{share_id}/versions": "exempt:noise",
    "GET /_pub/p/{share_id}/diff/{spec}": "exempt:noise",
    "GET /_pub/p/{share_id}/comments": "exempt:noise",
    "GET /_pub/p/{share_id}/comments/mentionable": "exempt:ui_support",
    # Live data (wave 2). A signed-in reader pulling an artifact's catalog
    # rows IS a data read with a named identity, so it gets the real read
    # action rather than the page view's `exempt:noise` -- the same rule that
    # makes the Markdown export cataloged above. The job-status poll is the
    # exception: it carries no data, only a state word.
    "GET /_pub/p/{share_id}/data": "artifact.read",
    "GET /_pub/p/{share_id}/data/{name}": "artifact.read",
    "GET /_pub/p/{share_id}/data/{name}/runs/{run_key}": "artifact.read",
    "GET /_pub/p/{share_id}/data/refresh/{run_id}": "artifact.read",
    "GET /_pub/p/{share_id}/data/jobs/{job_id}": "exempt:noise",
    "GET /_pub/p/{share_id}/fetch-progress": "exempt:noise",
    "GET /_pub/p/{share_id}/numbers": "artifact.read",
    "GET /_pub/p/{share_id}/actions/{action_id}": "exempt:noise",
    # The design-system gallery and its machine endpoints are brand
    # presentation, public on the host by design (spec §12).
    "GET /_pub/ds": "exempt:noise",
    "GET /_pub/ds/{ref}": "exempt:noise",
    "GET /_pub/ds/{ref}/versions": "exempt:noise",
    "GET /_pub/ds/{ref}/bundle": "design_system.read",
    "GET /_pub/ds/{ref}/tokens": "exempt:noise",
    "GET /_pub/ds/{ref}/css": "exempt:noise",
    "GET /_pub/ds/{ref}/starter": "exempt:noise",
    "GET /_pub/ds/{ref}/guidance": "exempt:noise",
    "GET /_pub/health": "exempt:health",
    "GET /_pub/llms.txt": "exempt:static",
    "GET /_pub/context": "exempt:static",
    # The artifacts know-how (the built-in plugin's skills folded into one
    # SKILL.md, and its subagent file): static feature docs, like /llms.txt.
    "GET /_pub/skill": "exempt:static",
    "GET /_pub/agent": "exempt:static",
    "GET /_pub/_static/{name}": "exempt:static",
    "GET /_pub/_embed/play": "exempt:static",
    "GET /_pub/static/spa/{asset:path}": "exempt:static",
    "GET /_pub/_static/fonts/{path:path}": "exempt:static",
    "GET /_pub/favicon.ico": "exempt:static",
    "GET /_pub/.well-known/apple-app-site-association": "exempt:static",
    # The one reader-host GET that is NOT a read: redeeming the handoff code
    # mints a 12-hour viewer session, so it declares the auth action and the
    # handler writes that row itself (with the host, never the code or the
    # nonce).
    "GET /_pub/_handoff": "artifact.viewer_session",
    # The sign-out confirmation page: a form, nothing read.
    "GET /_pub/_signout": "exempt:ui_support",
    # -- app.web.router (artifacts handoff, main origin) ----------------
    # Step 2 of the handoff only MINTS a 60-second code. The row worth having
    # is written where the outcome is known -- at redemption on the host,
    # above -- because a code that is minted and never redeemed is not a
    # session, and auditing both ends would put two rows on every sign-in.
    "GET /artifacts/handoff": "exempt:noise",
    "GET /artifacts/open": "exempt:noise",
    "GET /a/{words:path}": "artifact.read",
    "GET /artifacts/link-card.png": "exempt:static",
    # -- app.web.router artifacts pages (plan Task 11) -------------------
    # List/gallery/detail pages assembled from the same PG-only repos the
    # REST API reads -- no content beyond what a caller's own `GET /api/
    # artifacts*` call would already return, so `ui_support` (same
    # reasoning as every other page-backing list/lookup read above).
    "GET /artifacts-preview": "exempt:ui_support",
    "GET /artifacts-filters": "exempt:ui_support",
    "GET /artifacts/design-systems": "exempt:ui_support",
    "GET /artifacts/content-systems": "exempt:ui_support",
    "GET /api/issues/{issue_id}/attachments/{attachment_id}": "issue.read",
    "GET /api/issues/{issue_id}/uploads/{upload_id}": "issue.read",
    "GET /api/issue-file-links/{issue_id}/{upload_id}/{expires}/{signature}": "issue.file_link_download",
    "GET /api/issue-screenshot-links/{issue_id}/{expires}/{signature}": "issue.screenshot_link_view",
    # -- app.api.artifacts_usage_telemetry_admin (design 2026-09-26 §2, Task 4) --
    "GET /api/admin/artifacts/usage-telemetry/headers": "artifact.usage_telemetry.headers.read",
    "GET /api/admin/workflows/reply-mailbox": "workflow.reply_mailbox.read",
    "GET /api/admin/artifacts/store-credentials": "artifact.store_credentials.read",
    "GET /api/admin/artifacts/usage-telemetry/status": "artifact.usage_telemetry.status.read",
    "GET /api/admin/product-events/status": "product_events.status.read",
    "GET /api/admin/product-events/export": "product_events.export",
    "GET /api/admin/product-events/auth-header": "product_events.auth_header.read",
    "GET /api/admin/product-events/endpoint-secret": "product_events.endpoint_secret.read",
    "GET /api/admin/ops-export/status": "ops_export.status.read",
    "GET /api/admin/ops-export/token": "ops_export.token.read",
    "GET /api/admin/instance-mirror/status": "instance_mirror.status.read",
    "GET /api/admin/instance-mirror/token": "instance_mirror.token.read",
    "GET /api/instance-mirror/manifest": "instance_mirror.export",
    "GET /api/instance-mirror/rows": "instance_mirror.export",
    "GET /api/instance-mirror/children": "instance_mirror.export",
    "GET /api/instance-mirror/eligible": "instance_mirror.export",
    # -- app.api.admin_otlp_headers --
    "GET /api/admin/observability/otlp-headers": "observability.otlp_headers.read",
    "GET /api/admin/observability/otlp-status": "observability.otlp_status.read",
    "GET /api/admin/telemetry/ingest": "telemetry.ingest_status.read",
    "GET /api/admin/telemetry/identities": "telemetry.identities.read",
    "GET /api/admin/telemetry/identities/{identity_id}/claims": "telemetry.identity.claims_read",
    "GET /api/admin/telemetry/required": "telemetry.required.read",
    "GET /api/admin/telemetry/quiet": "telemetry.quiet.read",
    "GET /api/admin/telemetry/health": "telemetry.health.read",
    "GET /api/admin/telemetry/worker-load": "telemetry.worker_load.read",
    "GET /api/admin/cards/report": "chat.cards_report.read",
    "GET /api/me/telemetry": "exempt:self",
    "GET /{full_path:path}": "exempt:ui_support",
    "GET /api/v1/help-records": "help_record.list_read",
    "GET /api/directory/capabilities": "capability.list_read",
    "GET /api/directory/me/capabilities": "capability.mine_read",
    "GET /api/v1/capability-evidence/{evidence_key}": "capability_evidence.read",
}


# ---------------------------------------------------------------------------
# READ_SELF_AUDITING -- GET routes whose handler is a plain `def` (thread-
# offloaded by FastAPI/Starlette to the anyio worker pool) AND already writes
# its OWN row under the SAME action READ_POSTURE declares for it. Verified by
# grepping every declared-action read route's handler (and its intra-module
# helpers, transitively) for an audit write; see audit_fallback.py's module
# docstring for why a sync handler's write is invisible to this middleware's
# ContextVar counter. AuditFallbackMiddleware skips these routes UNCONDITIONALLY
# on the read path -- never checks the counter for them -- because the counter
# reading `0` is not ambiguous-but-possibly-wrong here, it is KNOWN wrong: the
# handler always writes, just on a thread this process can't see from the
# async side. Unlike the mutating path's `_already_covered_by_correlation_id`
# tie-break, this is a static allow-list, not a runtime DB query -- the read path
# must never pay a query per request (see module docstring, Task 2).
# ---------------------------------------------------------------------------
READ_SELF_AUDITING: frozenset[str] = frozenset(
    {
        "GET /api/instance-mirror/manifest",
        "GET /api/instance-mirror/rows",
        "GET /api/instance-mirror/children",
        "GET /api/instance-mirror/eligible",
        "GET /api/admin/brain-score/runs/{run_id}",
        "GET /api/chat/admin-changes/{change_id}",
        "GET /api/data-apps/{slug}/code/tree",
        "GET /api/data-apps/{slug}/code/file",
        "GET /api/data-apps/{slug}/code/changes",
        "GET /api/v1/computers/{computer_id}/login-store/extension/values",
        "GET /api/me/knowledge-repository/search",
        "GET /api/artifacts/thumbs",
        "GET /_pub/p/{share_id}/prepared",
        "GET /api/v2/marketplace/skill",
        "GET /api/me/knowledge-repository/files/{path:path}",
        "GET /api/me/knowledge-repository/links",
        "GET /api/v1/me/shared-knowledge",
        "GET /api/v1/me/shared-knowledge/search",
        "GET /api/v1/me/shared-knowledge/{owner}/files/{path:path}",
        "GET /api/source-credentials/callback",
        "GET /api/knowledge-imports/confluence/callback",
        "GET /api/v1/chat-channel-threads/{thread_id}/messages",
        "GET /api/v1/channel-seat/context/{contribution_id}",
        "GET /api/v1/agent-settings-changes",
        "GET /api/v1/collaborative-sessions/{session_id}",
        "GET /api/v1/collaborative-sessions/{session_id}/guard-rail-questions",
        "GET /api/v1/channel-seat/collab/artifact",
        "GET /api/artifacts/{artifact_id}/action-runs/{run_id}",
        "GET /api/artifacts/{artifact_id}/archive",
        "GET /api/artifacts/by-code/{words}",
        "GET /a/{words:path}",
        "GET /api/artifacts/{artifact_id}/presence",
        "GET /api/artifacts/{artifact_id}/actions/{action_id}/previews/{preview_id}",
        "GET /api/admin/activity",
        "GET /api/admin/artifacts/inventory",
        "GET /api/admin/agents/{agent_id}/tools",
        "GET /api/admin/activity/health",
        "GET /api/admin/activity/sync",
        "GET /api/admin/adoption/kpis",
        "GET /api/admin/adoption/usage",
        "GET /api/admin/adoption/users/{user_id}/kpis",
        "GET /api/me/home/usage/{key}",
        "GET /api/me/home/metrics/{metric_id:path}",
        "GET /api/admin/reports/marketplace-digest",
        "GET /api/admin/sessions/{username}/{session_file}/download",
        "GET /api/admin/sessions/{username}/{session_file}/transcript",
        "GET /api/admin/telemetry/export",
        "GET /api/admin/telemetry/identities",
        "GET /api/admin/telemetry/identities/{identity_id}/claims",
        "GET /api/admin/telemetry/ingest",
        "GET /api/admin/telemetry/kpis",
        "GET /api/admin/telemetry/query",
        "GET /api/admin/telemetry/route-compare/{job_id}",
        "GET /api/memory/use-report/judge/{job_id}",
        "GET /api/admin/sessions/kpis",
        "GET /api/admin/telemetry/required",
        "GET /api/admin/telemetry/quiet",
        "GET /api/admin/telemetry/health",
        "GET /api/admin/telemetry/worker-load",
        "GET /api/admin/telemetry/summary",
        "GET /api/admin/users/{user_id}/activity",
        "GET /api/admin/knowledge-repositories",
        "GET /api/admin/users/{user_id}/memory/summary",
        "GET /api/admin/users/{user_id}/sessions/download-all",
        "GET /api/admin/users/{user_id}/sessions/{session_file:path}/download",
        "GET /api/attachments/{source}/{attachment_id}/download",
        # Both spellings: the retired `/api/facts/*` alias is the SAME
        # plain-`def` handler, so it self-audits in a worker thread the
        # async fallback middleware cannot observe — without this entry a
        # legacy caller records `graph.claims` twice. Drop the legacy row
        # with the legacy router.
        "GET /api/facts/{subject_id}/claims",
        "GET /api/graph/{subject_id}/claims",
        "GET /api/sync/manifest",
        "GET /api/v2/catalog",
        "GET /api/v2/sample/{table_id}",
        "GET /api/v2/schema/{table_id}",
        "GET /marketplace.zip",
        "GET /marketplace/cowork/{prefixed_name}.zip",
        "GET /api/me/stats/summary",
        "GET /api/me/stats/claude-enterprise",
    }
)


# ---------------------------------------------------------------------------
# WS_POSTURE -- the WebSocket surface. Keyed "WS /path/template" using the SAME
# route-enumeration the ratchet test uses (`tests/test_audit_read_posture.py`):
# any route Starlette exposes with no `.methods` attribute, which is every true
# `WebSocketRoute` AND every plain ASGI `Mount` (StaticFiles, the MCP transport
# sub-apps) -- the two are indistinguishable from `app.routes` alone, so both
# kinds get a "WS ..." key here for the ratchet's sake.
#
# IMPORTANT -- declarative only, no emission wired up in this task. Unlike the
# GET branch, `AuditFallbackMiddleware` does not (yet) intercept ASGI
# `scope["type"] == "websocket"` connections -- this task's Files list is
# `audit_fallback.py` + `audit_posture.py` only, and actually auditing a live
# WebSocket would mean either wiring generic ASGI interception here (risky to
# get right for 5 disparate handlers sight-unseen) or editing each handler
# directly (out of this task's file list; Task 3 does exactly this for
# `notifications.ws_connect`/`ws_rejected` on `app/api/notifications_ws.py` --
# that entry below carries the real action since the handler emits it itself,
# independent of this map). Every OTHER entry is `exempt:<reason>` even where
# the underlying traffic would, by the policy above, deserve a real action --
# `/admin/chat/{chat_id}/tail` -- which streams ANOTHER user's live chat debug
# log to an admin -- carries a real action for the same reason: its handler
# emits `chat.session.tail_view` on accept and `chat.session.tail_rejected` on
# a refused ticket. The ticket ISSUANCE (a separate POST) is audited too, but
# it only proves permission was granted; these rows prove it was used.
# ---------------------------------------------------------------------------
WS_POSTURE: dict[str, str] = {
    "WS /computers/{computer_id}/view/{path:path}": "exempt:self",
    # -- app.api.admin_chat -----------------------------------------------------
    # Another user's live chat content: the handler emits this itself (plus
    # `chat.session.tail_rejected` on a refused ticket), independent of this
    # map -- the middleware never intercepts websocket scopes.
    "WS /admin/chat/{chat_id}/tail": "chat.session.tail_view",
    "WS /api/chat/sessions/{chat_id}/stream": "exempt:self",
    # The caller's OWN conversations' status changes (running / awaiting input /
    # idle) — no content, no other user's data; its ticket issuance is audited.
    "WS /api/chat/status/stream": "exempt:self",
    "WS /api/v1/agents/{slug}/voice": "exempt:self",
    "WS /api/voice/twilio/stream": "exempt:noise",
    # -- app.api.mcp_streamable / app.api.mcp_sse --------------------------------
    # Transport-level mounts; the actual tool invocations they carry are audited
    # per-call elsewhere (`mcp.tool_call`, `mcp.passthrough_call`).
    "WS /api/mcp": "exempt:noise",
    "WS /api/mcp/http": "exempt:noise",
    # -- app.api.notifications_ws -------------------------------------------------
    # Caller's own notification channel. Task 3 wired the real connect/reject
    # emission (`notifications.ws_connect` / `notifications.ws_rejected`) directly
    # in the handler, so this is a declared action, not an exemption.
    "WS /api/notifications/ws": "notifications.ws_connect",
    "WS /_pub/p/{share_id}/presence/ws": "exempt:noise",
    # -- app.api.data_apps_proxy --------------------------------------------------
    # Proxied data-app traffic bridge. Task 3's throttled `data_app.access` at the
    # SUBDOMAIN ingress (`app/data_apps_subdomain.py`) is the intended
    # instrumentation point for "who used which data app" -- auditing every frame
    # of this raw bridge too would both double-count and flood (no throttle here).
    "WS /apps/{slug}/{path:path}": "exempt:noise",
    # -- static asset mounts --------------------------------------------------------
    "WS /static": "exempt:static",
    "WS /uploads": "exempt:static",
}


def declared_read_action(method: str, path_template: str, *, posture: dict[str, str] | None = None) -> str | None:
    """The read-side sibling of `declared_action()`: the cataloged action a GET
    or WebSocket route declares, or `None` (exempt, or undeclared).

    Defaults to `READ_POSTURE`; pass `posture=WS_POSTURE` for a WebSocket lookup.
    """
    table = READ_POSTURE if posture is None else posture
    value = table.get(f"{method} {path_template}")
    if value is None or value.startswith("exempt:"):
        return None
    return value


# ---------------------------------------------------------------------------
# JOB_POSTURE / MCP_TOOL_POSTURE / BOT_COMMAND_POSTURE -- extending the
# declared-action ratchet past HTTP (Wave 2 -- non-HTTP surfaces task): a new
# worker job kind, MCP foundation tool, or bot slash-command/callback used to
# ship with NO audit posture at all and nothing would fail, because the two
# ratchets above only ever inspect ``app.routes`` -- there is no ASGI route
# for a `jobs.kind` value, an MCP tool name, or a Slack/Telegram command
# string. These three dicts close that gap the same way POSTURE/
# READ_POSTURE/WS_POSTURE do above: every entry in the surface's own
# enumerable registry must have a posture entry here, and vice versa (a
# stale entry -- the registry entry it names no longer exists -- fails too).
# The three registries: ``app.worker.registry.JOB_KINDS``,
# ``app.api.mcp.foundation_tools.FOUNDATION_TOOL_NAMES``, and the bot
# modules' own command sets -- ``services.slack_bot.commands.SLACK_COMMANDS``
# and ``services.telegram_bot.bot.TELEGRAM_COMMANDS`` (both extracted BY this
# task from what used to be a bare if/elif chain, so the dispatch code and
# the ratchet can never drift apart the way a hand-maintained duplicate list
# would).
#
# Design decision (read this before adding a new kind/tool/command): each of
# the three surfaces already writes ONE generic, non-differentiating audit
# row per invocation, independent of this map --
#
# - ``job.run``          (``app/worker/kinds.py::dispatch_job``)
# - ``mcp.tool_call``     (``app/api/mcp/tools_generator.py::install_tool_call_audit``)
# - ``slack.command``     (``services/slack_bot/commands.py::_audit_slash_command``)
# - ``telegram.message``  (``services/telegram_bot/bot.py::handle_message``)
#
# each carrying the kind/tool/command name in ``params`` so the row is
# already attributable and queryable per-name today -- just not DECLARED
# anywhere the way a route is, which is the actual gap this task closes.
# This task is declarative-only (same scope cut as WS_POSTURE above -- no
# new emission wiring, no middleware-equivalent for any of these three
# transports). Every entry below is therefore one of two shapes:
#
# - **Supplements** the already-firing generic action: the entry names that
#   SAME action, because nothing more specific fires for that name on this
#   path. The entry's only job is to make a future kind/tool/command that
#   forgets to register here fail the build -- catching exactly the
#   silent-gap risk this task closes -- not to add a second row.
# - **Names a more specific action** that a downstream call already writes
#   for real on that exact path -- an MCP tool that self-calls a REST route
#   over HTTP (which runs through that route's OWN declared posture, a
#   genuine second row) or `telegram.script_run` on the sudo-run callback.
#   The generic row above still ALSO fires in these cases (there is no
#   middleware dedup for any of these three transports) -- this is
#   deliberately not a "replaces" relationship, unlike the HTTP mutating
#   path's fallback-vs-self-write choice.
# ---------------------------------------------------------------------------

JOB_POSTURE: dict[str, str] = {
    "monitoring-evaluate": "job.run",
    "monitoring-sweep": "job.run",
    # Every kind here reuses the generic `job.run` row `dispatch_job` already
    # writes for every execution (params carry `kind`) -- no handler below
    # writes a second, kind-specific row of its own, so there is nothing
    # more specific to name (see "Supplements" above).
    "data-refresh": "job.run",
    "marketplaces-sync": "job.run",
    "session-collector": "job.run",
    "brain-fast-path": "job.run",
    "corporate-memory-improve": "job.run",
    "corporate-memory-check": "job.run",
    "brain-score-run": "job.run",
    "corporate-memory-recheck": "job.run",
    "brain-pages-sync": "job.run",
    "brain-test-cleanup": "job.run",
    "brain-pages-settle": "job.run",
    "brain-pages-audit": "job.run",
    "jira-refresh": "job.run",
    "jira-org-refresh": "job.run",
    "ducklake-maintenance": "job.run",
    "analytics-migrate": "job.run",
    "distribution-mirror": "job.run",
    "webhook-deliver": "job.run",
    "artifact-webhook-deliver": "job.run",
    "data-app-alert-deliver": "job.run",
    "artifact-mention-deliver": "job.run",
    "artifact-reply-deliver": "job.run",
    # Readers' watch digests and the relay of a watch agent's answer.
    "artifact-watch-deliver": "job.run",
    "artifact-watch-relay": "job.run",
    # Wave 3: the optional LLM summary of a version published without one.
    # Its LLM call lands in the `llm_calls` ledger; the audit trail needs
    # nothing beyond the generic `job.run` row.
    "artifacts-summarize": "job.run",
    "artifacts-index": "job.run",
    "knowledge-repository-index": "job.run",
    "knowledge-repository-capture": "job.run",
    "knowledge-import-sweep": "job.run",
    "knowledge-import-inventory": "job.run",
    "knowledge-import-run": "job.run",
    "artifact-event-sequence": "job.run",
    "artifact-visits-close": "job.run",
    "artifact-follow-backfill": "job.run",
    "artifact-follow-maintenance": "job.run",
    "artifact-thumbs-fill": "job.run",
    "issue-connector-maintenance": "job.run",
    "personal-agent-provision": "job.run",
    "personal-agent-wake": "job.run",
    "personal-agent-sweep": "job.run",
    "agent-notify-sweep": "job.run",
    "agent-task-sweep": "job.run",
    "computers-idle-sweep": "job.run",
    "render-sweep": "job.run",
    "workflow-run": "job.run",
    "workflow-sweep": "job.run",
    "workflow-event-deliveries": "job.run",
    "service-problem-posts": "job.run",
    "workflow-watch": "job.run",
    "personal-agent-digest": "job.run",
    "personal-agent-deliver": "job.run",
    # The viewer-data security review: its handler writes the more specific
    # `artifact.code_review.complete` row per verdict (a genuine second row,
    # see "Names a more specific action" above); the model call lands in the
    # `llm_calls` ledger.
    "artifacts-code-review": "artifact.code_review.complete",
    "artifacts-refresh": "job.run",
    "artifacts-filtered-run": "job.run",
    "knowledge-packaging": "job.run",
    "conversation-export": "conversations.export",
    # Chat-corpus facet extraction (design 2026-09-14, Task 9) writes no
    # `log_safe` row of its own -- the generic `job.run` row `dispatch_job`
    # already writes is the only one, so there is nothing more specific to
    # name (see "Supplements" above).
    "session-facets": "job.run",
    "client-session-projection": "job.run",
    "client-session-reprojection": "job.run",
    "private-session-batch-purge": "job.run",
    # Conversation-topic clustering (design 2026-09-16, Task 8), both halves
    # -- same posture as session-facets directly above: neither
    # `run_assign` nor `run_fit` (app/worker/kinds_session_topics.py) writes
    # its own `log_safe` row, so the generic `job.run` row `dispatch_job`
    # already writes is the only one.
    "session-topics-assign": "job.run",
    "session-topics-fit": "job.run",
    "session-taxonomy-name": "job.run",
    "session-failure-issues": "session_analysis.failure_issue.filed",
    "session-data-requests": "session_analysis.data_request.filed",
    "session-failure-signatures-backfill": "job.run",
    "issue-triage": "job.run",
    "issue-triage-sweep": "job.run",
    "issue-answer-route": "job.run",
    "issue-answer-timeout": "job.run",
    "session-topic-findings": "job.run",
    "skill-draft": "job.run",
    "route-compare": "job.run",
    "memory-use-judge": "job.run",
    "corpus-chunks-embed": "job.run",
    "corpus-chunks-pages": "job.run",
    "collections-search-mirror": "job.run",
    "graph-extraction-sweep": "job.run",
    "graph-record-reconcile": "job.run",
    "ontology-auto-proposal": "job.run",
    "analytics-rebuild": "job.run",
    "collections-purge": "job.run",
    "collections-rebuild": "job.run",
    "data-app-tables-rebuild": "job.run",
    "corpus-extraction": "job.run",
    # A shard child (2026-09-03 auto-parallel-crawl design §4.3) is the SAME
    # crawl pipeline `corpus-extraction` runs, just planner-enqueued over a
    # narrower set of targets -- same posture, same reasoning.
    "corpus-extraction-shard": "job.run",
    # Both of these ALSO write their own more-specific rows internally
    # (connectors/sharepoint/acl_sync.py -- e.g. sharepoint_acl.sync_completed/
    # sync_failed for the sync job; the sweep job persists state without a
    # log_safe call of its own) -- per the "Names a more specific action"
    # bullet above, the generic `job.run` row still fires too (no dedup
    # across these three transports), so `job.run` remains the correct
    # declaration here.
    "sharepoint-acl-sync": "job.run",
    # Like sharepoint-acl-sync above: the generic row, but the handler also
    # writes its own `issue.external_filed` per successful send.
    "support-sync": "job.run",
    "support-pull": "job.run",
    "sharepoint-subtree-sweep": "job.run",
    "artifact-read-aloud-render": "job.run",
    "chat-upload-pdf-convert": "job.run",
    "sharepoint-folder-reindex": "job.run",
    "sharepoint-facts-extraction": "job.run",
    # Conditionally registered (only on a process hosting a live ChatManager
    # -- see register_all_kinds()'s docstring) but still a real, enumerable
    # kind name when it IS registered, so it still needs an entry here.
    "agent_response": "job.run",
    "report-action-start": "job.run",
    # The conversation-corpus export push sink (design 2026-09-08 §3.12,
    # Task 11) writes its OWN more-specific row -- `conversations.export`,
    # `delivery="push"` -- via `log_safe` on every run (success, partial,
    # or a caught mid-walk failure), same shape as the pull endpoint's own
    # `conversations.export` row. Per the "Names a more specific action"
    # bullet above, the generic `job.run` row still fires too.
    # Artifacts GC (spec 2026-09-15, plan Task 8, spec §6/§18) -- three
    # independent, idempotent sweeps the admin `POST /api/admin/artifacts/
    # gc` route enqueues (app/api/artifacts_gc.py) and the daily
    # scheduler tuple hits the same way. `artifacts-reconcile` ALSO
    # writes its own more-specific `artifact.blob_missing` row per
    # orphaned key found (src/artifacts/gc.py); per the "Names a more
    # specific action" bullet above, the generic `job.run` row still fires
    # too for all three.
    "artifacts-blob-delete": "job.run",
    "artifacts-reserved-expire": "job.run",
    "artifacts-reconcile": "job.run",
    "artifacts-import": "job.run",
    "artifacts-import-finalize": "job.run",
    # Expiry reminders (spec 2026-09-26 §1): content-free sends to the owner
    # (and Editors), URL webhooks and the chosen agent; no row of its own.
    "artifacts-expiry-reminders": "job.run",
    "artifacts-prepare": "job.run",
    "artifacts-prepare-pair": "artifact.prepared_numbers.prepare",
    "artifacts-access-ends": "job.run",
    "certified-queries-check": "job.run",
    "certified-query-recertified": "job.run",
    # Workspace usage telemetry (spec 2026-09-26 §2): drains the outbox to the
    # admin-configured OTLP endpoint / queues the daily summary. Content-free.
    "artifacts-usage-telemetry-flush": "job.run",
    "artifacts-usage-daily": "job.run",
    "product-events-flush": "job.run",
    "product-events-prune": "job.run",
    "jobs-prune": "job.run",
    "usage-turn-days-check": "job.run",
    "usage-days-apply": "job.run",
    "usage-days-build": "job.run",
    "usage-days-check": "job.run",
    "extraction-runs-prune": "job.run",
    "session-sensitivity-rate": "job.run",
    "product-events-unfinished-turns": "job.run",
    "product-events-backfill": "job.run",
    "ops-export": "job.run",
    "instance-mirror-sync": "job.run",
    "wallet-reconcile": "job.run",
    "admin-queue-notifications": "job.run",
    "activity-prewarm": "job.run",
    "memory-question-asks": "job.run",
    "new-agent-cleanup": "job.run",
    "sharepoint-crawl-watch": "job.run",
    "document-source-sync": "job.run",
    "document-reader-refresh": "job.run",
    "telemetry-identity-watch": "job.run",
    "service-account-token-expiry": "job.run",
    "data-app-jobs-due": "data_app.job_run",
    "sharepoint-origin-classify": "job.run",
    "sp-acl-walk": "job.run",
    "sp-membership-refresh": "job.run",
    "sp-delta": "job.run",
    "sp-content-delta": "job.run",
    "sp-acl-refresh": "job.run",
    "sp-reconcile": "job.run",
    "sp-freshness-dispatch": "job.run",
    "sp-directory-delta": "job.run",
    "sp-membership-part": "job.run",
    "wallet-catalog-sync": "job.run",
    "agent-job-deliveries": "job.run",
    "agent-schedule-result-post": "agent.thread.post",
    "agent-job-sweep": "job.run",
    "agent_run": "job.run",
    "agent-message-deliver": "job.run",
    "voice-call-post": "job.run",
    "workflow-phone-call-result": "job.run",
    "voice-call-sweep": "job.run",
    "push-deliver": "job.run",
    "push-maintenance": "job.run",
    "push-inbox-drain": "job.run",
    "knowledge-repository-relabel-sweep": "job.run",
    "capability-evidence": "job.run",
    "directory-sweep": "directory.sweep",
    "knowledge-repository-share-writeback": "job.run",
}

# MCP foundation tools (app/api/mcp/foundation_tools.py::FOUNDATION_TOOL_NAMES,
# the SSE + Streamable-HTTP transports). Most tools self-call the matching
# REST endpoint over real HTTP (the same running app, so the call passes
# through that route's own POSTURE/READ_POSTURE-declared posture for real) --
# those entries below reuse that route's exact action/exempt-reason, per the
# "names a more specific action" shape above. A handful of tools never make
# that HTTP round trip -- the `fact_*` tools call `graph_repo()` directly
# in-process (see `_graph_caller`'s docstring), `chat_upload_file` always
# raises before any call on this server-hosted transport, and
# `agnes_data_app_refresh`/`agnes_data_app_close` are pure client-render
# directives with no server round-trip at all -- those reuse the generic
# `mcp.tool_call` action instead, per the "Supplements" shape.
MCP_TOOL_POSTURE: dict[str, str] = {
    "artifact_render": "render.request",
    "monitoring_sets": "monitoring.read",
    "monitoring_set_get": "monitoring.read",
    "monitoring_set_save": "monitoring.set_saved",
    "monitoring_set_delete": "monitoring.set_deleted",
    "monitoring_indicator_save": "monitoring.indicator_saved",
    "monitoring_indicator_delete": "monitoring.indicator_deleted",
    "monitoring_selection": "monitoring.read",
    "monitoring_follow": "monitoring.selection_changed",
    "monitoring_brief": "monitoring.read",
    "monitoring_evaluate": "monitoring.evaluation_requested",
    "monitoring_evaluation": "monitoring.read",
    "monitoring_findings": "monitoring.read",
    "monitoring_acknowledge": "monitoring.finding_acknowledged",
    "monitoring_snooze": "monitoring.finding_snoozed",
    "monitoring_delivered": "monitoring.findings_delivered",
    "server_info": "exempt:health",  # primary call is GET /api/health
    "admin_change_wait": "chat.admin_change.read",
    "catalog": "catalog.list",
    "collections_list": "exempt:ui_support",
    "collection_get": "exempt:ui_support",
    "collection_update": "collection.update",
    "collections_search": "collection.search",
    "collections_document_counts": "collection.search",
    "collections_exhaustive_query": "collection.search",
    "collections_prepare_calculation": "mcp.tool_call",
    "collection_file_read": "collection.file_preview",
    "collection_folder_reindex": "collection.folder_reindex_requested",
    "knowledge_search": "knowledge.search",
    "brain_page": "artifact.read",
    "past_conversations_search": "chat.past_conversations.search",
    "knowledge_repository_search": "knowledge_repository.searched",
    "knowledge_repository_read": "knowledge_repository.file_read",
    "knowledge_repository_links": "knowledge_repository.links_read",
    "shared_with_me": "knowledge_repository.shared_listed",
    "shared_knowledge_search": "knowledge_repository.shared_searched",
    "shared_knowledge_read": "knowledge_repository.shared_read",
    "my_shares": "knowledge_repository.shares_listed",
    "my_share_reads": "knowledge_repository.share_reads_read",
    "my_share_stop": "knowledge_repository.share_stopped",
    "glossary_search": "exempt:ui_support",
    "glossary_get": "exempt:ui_support",
    "metrics_list": "exempt:ui_support",
    "metric_get": "exempt:ui_support",
    "report_cant_answer": "cant_answer_report.file",
    "cant_answer_reports_list": "exempt:self",
    "brain_score_sets_list": "exempt:ui_support",
    "brain_overview": "exempt:self",
    "brain_score_run_show": "brain_score.run.read",
    "brain_score_compare": "brain_score.run.compare",
    "data_request_list": "data_request.list",
    "data_request_get": "data_request.read",
    "issue_connector_list": "issue_connector.read",
    "issue_connector_get": "issue_connector.read",
    "data_request_resolve": "data_request.resolve",
    "data_request_start": "data_request.start",
    "certification_request_suggest": "exempt:ui_support",
    "certification_request_file": "certification_request.file",
    "certification_request_list": "exempt:ui_support",
    "certified_queries_list": "exempt:ui_support",
    "certified_query_get": "exempt:ui_support",
    "certified_query_run": "certified_query.run",
    "decisions_list": "decision.browse",
    "decision_get": "decision.browse",
    "decision_request_file": "decision_request.file",
    "decision_requests_list": "decision_request.browse",
    "wallet_overview": "wallet.overview.read",
    "wallet_purchases": "wallet.purchases.read",
    "wallet_purchase": "wallet.purchase.read",
    "wallet_reconciliation": "wallet.reconciliation.read",
    "wallet_ledger": "wallet.ledger.read",
    "wallet_exposure": "wallet.exposure.read",
    "wallet_mandates": "wallet.mandates.finance.read",
    "wallet_funding_users": "wallet.funding_users.read",
    "wallet_spend_trend": "wallet.trend.read",
    "wallet_top_spend": "wallet.top.read",
    "wallet_agents": "wallet.agents.read",
    "wallet_mandate": "wallet.mandate.read",
    "wallet_notice": "wallet.notice.read",
    "wallet_access_overview": "wallet.access.finance.read",
    "wallet_paid_fetch": "wallet.purchase",
    "wallet_status": "wallet.status.read",
    "wallet_funding": "wallet.funding.read",
    "wallet_my_purchases": "wallet.history.read",
    "wallet_discover": "wallet.discover.read",
    "wallet_catalog_status": "wallet.catalog.read",
    "wallet_buy_access": "wallet.access.buy",
    "wallet_access_list": "wallet.access.read",
    "wallet_access_share": "wallet.access.share",
    "wallet_access_usage": "wallet.access.usage.read",
    "post_to_conversation": "agent.thread.post",
    "message_agent": "agent.message.send",
    "task_continue": "agent.task.continue",
    "agent_task_list": "exempt:self",
    "ask_contact": "agent.question.ask",
    "flag_raise": "agent.flag.raised",
    "flag_resolve": "agent.flag.resolved",
    "flags_list": "exempt:self",
    "flag_get": "exempt:self",
    "colleagues_find": "agent.colleagues.find",
    "my_sharing_rules_get": "exempt:self",
    "my_sharing_rules_set": "agent.exchange.policy_set",
    "approval_level_get": "exempt:self",
    "task_wait": "agent.task.wait",
    "my_schedules_list": "exempt:self",
    "my_schedule_set": "agent_schedules.self_set",
    "my_schedule_delete": "agent_schedules.self_delete",
    "my_task_start": "agent_schedules.self_run",
    "my_settings_get": "exempt:self",
    "my_settings_update": "agent.self_setup.update",
    "my_settings_undo": "agent.self_setup.undo",
    "remember_standing_instruction": "standing_instruction.capture",
    "apify_search_actors": "wallet.access.call",
    "apify_fetch_actor_details": "wallet.access.call",
    "apify_call_actor": "wallet.access.call",
    "apify_get_actor_run": "wallet.access.call",
    "apify_get_dataset_items": "wallet.access.call",
    "semantic_model_search": "exempt:ui_support",
    "semantic_model_get": "exempt:ui_support",
    "validate_semantic_query": "semantic_model.validate_query",
    "get_semantic_context": "exempt:ui_support",
    "get_semantic_schema": "exempt:ui_support",
    "apply_semantic_model": "authoring_suggestion.submit",
    # Built on `mf/semantic-layer-v0` in parallel with this wave (#1707 took
    # the three admin families that had REST + CLI and no MCP to triple
    # surface). Each is a thin self-call over the REST endpoint named in
    # app/api/mcp/foundation_tools.py's comments, so each reuses that route's
    # exact action / exempt-reason above — no tool mints a posture of its own.
    "admin_semantic_coverage": "exempt:ui_support",
    "semantic_model_coverage": "exempt:ui_support",
    "semantic_model_coverage_tag": "semantic_coverage_tag.create",
    "semantic_model_coverage_untag": "semantic_coverage_tag.delete",
    "semantic_mutes_list": "exempt:ui_support",
    "mute_semantic_check": "semantic_health_mute.create",
    "unmute_semantic_check": "semantic_health_mute.delete",
    "semantic_source_add": "semantic_source.create",
    "semantic_source_list": "exempt:ui_support",
    "semantic_source_sync": "semantic_source.sync",
    "semantic_source_update": "semantic_source.update",
    "semantic_source_preview": "semantic_source.preview",
    "semantic_source_remove": "semantic_source.delete",
    "semantic_model_detach": "semantic_model.detach",
    "semantic_dataset_links_list": "semantic_dataset_links.browse",
    "semantic_dataset_links_unmapped": "semantic_dataset_links.browse",
    "semantic_dataset_link_set": "semantic_dataset_link.set",
    "semantic_dataset_link_clear": "semantic_dataset_link.clear",
    "semantic_model_reattach": "semantic_model.reattach",
    "semantic_model_link_package": "semantic_model.link_package",
    "semantic_model_unlink_package": "semantic_model.unlink_package",
    "semantic_layer_health": "exempt:ui_support",
    "flag_semantic_issue": "semantic_feedback.submit",
    "semantic_feedback_list": "exempt:ui_support",
    "semantic_feedback_resolve": "semantic_feedback.resolved",
    "collections_reingest": "collection.file_reingest",
    # In-process graph_repo() calls, no HTTP self-call -- see module note.
    "graph_search": "mcp.tool_call",
    "graph_type_map": "mcp.tool_call",
    "graph_facets": "mcp.tool_call",
    "graph_neighbors": "mcp.tool_call",
    "graph_edges": "mcp.tool_call",
    "graph_aggregate": "mcp.tool_call",
    "graph_claims": "mcp.tool_call",
    "schema": "catalog.schema",
    "describe": "catalog.sample",  # calls schema then sample; sample is the substantive read
    "query": "query.local",
    # Self-service policy diagnosis (#2147) — self-calls GET /api/me/
    # effective-access, itself declared exempt:self above.
    "effective_access": "exempt:self",
    "skills": "exempt:ui_support",
    "chat_skills": "exempt:ui_support",
    "skill_read": "marketplace.skill.read",
    # Desktop/web IA parity (spec 2026-09-15): proxies of GET /api/chat/
    # suggestions, GET /api/me and the Library routes -- same posture as the
    # route each one forwards to.
    "chat_suggestions": "exempt:ui_support",
    "whoami": "exempt:self",
    "source_credentials_status": "exempt:self",
    "library_list": "exempt:ui_support",
    "library_show": "exempt:ui_support",
    "library_add": "library.membership_added",
    "library_remove": "library.membership_removed",
    "stack_browse": "exempt:self",
    "stack_subscribe": "stack.subscribe",
    "stack_unsubscribe": "stack.unsubscribe",
    "stack_artefacts_candidates": "exempt:self",
    "stack_artefact_add": "stack.artefact_add",
    "stack_artefact_remove": "stack.artefact_remove",
    "store_rate": "store.entity.rate",
    "store_status": "exempt:ui_support",
    "store_publish_markdown": "store.entity.create",
    # Reading a document back is an owner-scoped read, like store_status.
    "store_read_markdown": "exempt:ui_support",
    # Writing one over an entity is the same act the REST sibling audits.
    "store_edit_markdown": "store.entity.update",
    "store_compose_plugin": "store.entity.create",
    "marketplace_search": "exempt:ui_support",
    "marketplace_detail": "exempt:ui_support",
    # Branches on curated-vs-flea id shape (`_split_marketplace_id`); curated
    # named as primary per the multi-branch convention documented at the top
    # of POSTURE above -- the flea branch's own action (store.entity.install /
    # store.entity.uninstall) is real and cataloged too, just not repeated here.
    "marketplace_add": "marketplace.curated.install",
    "marketplace_remove": "marketplace.curated.uninstall",
    "store_update": "store.entity.update",
    "store_delete": "store.entity.archive",
    "admin_telemetry_ingest_status": "telemetry.ingest_status.read",
    "admin_telemetry_health": "telemetry.health.read",
    "admin_telemetry_worker_load": "telemetry.worker_load.read",
    "admin_cards_report": "chat.cards_report.read",
    "admin_telemetry_identities": "telemetry.identities.read",
    "admin_telemetry_required": "telemetry.required.read",
    "admin_telemetry_quiet": "telemetry.quiet.read",
    "telemetry_status": "exempt:self",
    "admin_telemetry_identity_assign": "telemetry.identity.assign",
    "admin_telemetry_identity_unassign": "telemetry.identity.unassign",
    "admin_telemetry_identity_claims": "telemetry.identity.claims_read",
    "admin_store_lint_findings": "exempt:ui_support",
    "admin_session_taxonomy": "exempt:ui_support",
    "admin_session_analysis_status": "exempt:ui_support",
    "session_ratings": "exempt:self",
    "admin_session_sensitivity_backfill_estimate": "exempt:ui_support",
    "admin_session_analysis_history": "exempt:ui_support",
    "admin_store_lint_audit": "run_store_lint_audit",
    "admin_store_lint_dismiss": "dismiss_store_lint_finding",
    "documentation_api": "exempt:static",  # reads a bundled markdown file, no self-call
    "documentation_search": "exempt:static",  # GET /api/documentation — shipped user-guide pages
    "documentation_get": "exempt:static",  # GET /api/documentation/{slug}
    "directory_person": "directory.person_read",
    "directory_unit": "directory.unit_read",
    "admin_directory_sync_status": "directory.sync_status_read",
    "admin_directory_sync_run": "directory.sync_run",
    "directory_search": "directory.people_read",
    "directory_units": "directory.units_read",
    "directory_reporting_lines": "directory.reporting_lines_read",
    "directory_groups": "directory.groups_read",
    "directory_group": "directory.group_read",
    "directory_route": "directory.route_read",
    "directory_resolve": "directory.resolve_read",
    "directory_changes": "directory.changes_read",
    "directory_job_description": "directory.job_description_read",
    "directory_job_description_set": "directory.job_description_update",
    "directory_correction_report": "directory.correction_report",
    "directory_correction_confirm": "directory.correction_confirm",
    "admin_directory_corrections": "directory.corrections_read",
    "admin_directory_correction_decide": "directory.correction_decide",
    "admin_directory_orphans": "directory.orphans_read",
    "admin_directory_person_set": "directory.person_set",
    "admin_directory_person_release": "directory.edit_release",
    "admin_directory_differences": "directory.differences_read",
    "admin_directory_unmatched": "directory.unmatched_read",
    "admin_directory_person_get": "directory.person_record_read",
    "admin_directory_link": "directory.link",
    "admin_directory_unlink": "directory.unlink",
    "admin_directory_alias_add": "directory.alias",
    "admin_directory_alias_remove": "directory.alias",
    "admin_directory_departed": "directory.departed_read",
    "admin_directory_source_rank": "directory.source_rank",
    "admin_directory_main_source": "directory.main_source_read",
    "admin_directory_main_source_preview": "directory.main_source_preview",
    "admin_directory_only_in_provider": "directory.only_in_provider_read",
    "admin_directory_provider_notices": "directory.provider_notices_read",
    "admin_directory_sources": "directory.sources_read",
    "admin_directory_import_plan": "directory.import_plan",
    "admin_directory_import_apply": "directory.import_apply",
    "admin_directory_import_revert": "directory.import_revert",
    "admin_directory_import_get": "directory.import_history_read",
    "admin_directory_import_history": "directory.import_history_read",
    "admin_directory_source_update": "directory.source_rank",
    "admin_directory_source_remove": "directory.source_remove",
    "admin_directory_absences_import": "directory.absences_import",
    "tool_docs": "exempt:static",  # reads TOOL_DOCS in-process, no self-call
    "list_contributed_skills": "exempt:ui_support",
    "contribute_skill": "contributed_skill.create",
    "delete_contributed_skill": "contributed_skill.delete",
    "admin_config_surface": "exempt:ui_support",
    "admin_source_connections_list": "exempt:ui_support",
    # GET /api/admin/access-overview + /api/admin/data-packages + /api/admin/registry
    "admin_access_picture": "exempt:ui_support",
    "admin_register_table": "register_table",  # dry_run branch -> table_registry.register_precheck, also real
    "admin_update_table": "update_table",
    "admin_semantic_layer_coverage": "exempt:ui_support",
    "admin_knowledge_digests_list": "exempt:ui_support",
    "admin_knowledge_digest_get": "exempt:ui_support",
    "admin_knowledge_digest_create": "knowledge_digest.create",
    "admin_knowledge_digest_update": "knowledge_digest.update",
    "admin_knowledge_digest_delete": "knowledge_digest.delete",
    # Always raises before any call on this server-hosted transport (reading
    # a caller-named path server-side would be an arbitrary-file-read) -- see
    # the tool's own docstring. Only the local stdio `agnes mcp` server (which
    # never reaches this process's audit log) can actually upload a file.
    "chat_upload_file": "mcp.tool_call",
    "my_secret_test": "mcp_user_secret.test",
    "admin_jobs_list": "exempt:noise",
    "admin_job_get": "exempt:noise",
    "admin_scheduled_jobs": "exempt:ui_support",
    "admin_job_enqueue": "job.enqueue",
    "activity": "activity.read",
    "admin_knowledge_packaging_run": "run_knowledge_packaging",
    "admin_knowledge_packaging_status": "exempt:noise",
    "admin_analytics_migrate": "analytics.migrate",
    "agent_list": "exempt:self",
    "agent_ask": "agent.invoke",
    "chat_continue_without_plugins": "chat.session.without_plugins",
    "agent_create": "agent.create",
    "agent_update": "agent.update",
    # Non-admin owner-scoped job-status/result read — a thin HTTP self-call
    # onto "GET /api/v1/jobs/{job_id}" above, so it reuses that route's
    # exact action per the "names a more specific action" shape.
    "agent_job_get": "agent.job_read",
    # An agent run's generated output files (TEAG-234) — same split as the
    # REST routes above: the list is `exempt:self` (filenames/sizes only,
    # mirrors `GET /api/v1/jobs/{job_id}/files`'s own posture), the download
    # is a thin HTTP self-call onto `GET /api/v1/jobs/{job_id}/files/
    # download`, which writes the same cataloged action itself.
    "agent_job_files": "exempt:self",
    "agent_job_file_download": "agent.job_file_download",
    "agent_session_files": "exempt:self",
    "agent_session_file_download": "agent.session_file_download",
    "agent_usage": "exempt:self",
    "agent_tools": "exempt:self",
    # A caller reading their OWN agents' run history / attention feed —
    # `self` for the same reason the REST siblings are (see the
    # app.api.agent_runtime block in READ_POSTURE above). There is
    # deliberately no acknowledge tool to declare: that write is REST+UI
    # only (tests/test_documentation_api_triple_surface.py's
    # _AGENT_RUN_ACK_REASON).
    "agent_runs": "exempt:self",
    "agent_run_get": "exempt:self",
    "agent_run_transcript": "agent_run.transcript_view",
    # Thin HTTP self-call onto POST /api/v1/agents/{slug}/runs/{run_id}/outcome,
    # which writes the same action itself.
    "agent_run_report_outcome": "agent.run_outcome.record",
    "agent_run_cancel": "agent_run.cancel",
    "agent_attention": "exempt:self",
    "notifications_list": "exempt:self",
    "notification_mark_read": "notification.read",
    "notification_mark_unread": "notification.unread",
    # The caller's own schedules across their own agents — a read of their
    # own stack, like the runs tools beside it.
    "agent_schedules": "exempt:self",
    "agent_schedule_propose": "agent_schedule_proposals.create",
    "create_agent_from_conversation": "agent.create",
    "agent_creation_undo": "agent.delete",
    "agent_settings_update": "agent.settings_change.apply",
    "agent_settings_undo": "agent.settings_change.undo",
    "agent_settings_withdraw": "agent.settings_change.withdraw",
    "agent_responsibilities_propose": "agent.settings_change.apply",
    "capability_propose": "agent.settings_change.apply",
    "agent_settings_get": "exempt:self",
    "agent_secret_offer": "exempt:self",
    "connections_list": "exempt:self",
    "connection_offer": "exempt:self",
    "package_access_offer": "exempt:self",
    "agent_schedule_list": "exempt:self",
    "agent_computer": "exempt:self",
    "agent_computer_start": "computer.start",
    "agent_computer_hibernate": "computer.hibernate",
    "computer_fill_login": "computer.login_fill",
    "computer_request_person": "computer.hand_request",
    "data_apps_list": "exempt:ui_support",
    "data_app_get": "exempt:ui_support",
    "data_app_deploy": "data_app.deploy",
    "data_app_create": "data_app.create",
    "data_app_create_draft": "data_app.draft_create",
    "data_app_delete_draft": "data_app.draft_delete",
    "data_app_publish_draft": "data_app.draft_publish",
    "data_app_git_credential": "data_app.git_credential",
    "data_app_logs": "data_app.logs_read",
    "data_app_code_tree": "data_app.code.read",
    "data_app_code_read": "data_app.code.read",
    "data_app_code_diff": "data_app.code.read",
    "data_app_usage": "data_app.usage_read",
    "data_app_query_cost": "data_app.query_cost_read",
    "data_app_views_list": "exempt:ui_support",
    "data_app_agent_info": "exempt:ui_support",
    "data_app_agent_access_set": "data_app.agent_access_set",
    "data_app_notify": "data_app.notification_sent",
    "data_app_notification_close": "data_app.notification_closed",
    "data_app_agent_access_sync": "data_app.agent_access_synced",
    "data_app_view_read": "data_app.agent_view_read",
    "data_app_action_call": "data_app.agent_action_call",
    "data_app_ui_command": "data_app.agent_ui_command",
    "data_app_action_read": "data_app.agent_action_call",
    "data_app_ui_step": "data_app.agent_ui_command",
    "data_app_set_description": "data_app.set_description",
    # Catalogue an externally hosted app as a grantable linked row (#2345) —
    # the same REST route as `data_app_create`, different domain effect and so
    # a different action (see the POST /api/data-apps comment above).
    "data_app_link": "data_app.link_create",
    # Owner-scoped sharing for the `data_app` resource type (TCRD-291) — same
    # posture as the underlying REST routes (`GET/PUT /api/sharing/...` in
    # HTTP_POSTURE above): the read is UI-support (no content, just group
    # names/ids), the write reuses `sharing.state_update`, the one audit
    # action every `/api/sharing/{resource_type}/{resource_id}` PUT writes
    # regardless of resource type.
    "data_app_share_get": "exempt:ui_support",
    "data_app_share": "sharing.state_update",
    # Which identity a data app's own data calls run as (owner vs the caller
    # currently viewing it) — an access-shape change, not merely metadata, so
    # it gets its own cataloged action rather than piggybacking on
    # `data_app.set_description`.
    "data_app_set_data_identity": "data_app.data_identity_changed",
    # Which data package(s) a linked app declares it's built on (issue #2554)
    # — an access-relevant claim, so cataloged rather than exempted.
    "data_app_set_data_package_ids": "data_app.set_data_package_ids",
    # App-owned tables (data-apps write-back path, task C).
    "data_app_tables_list": "exempt:ui_support",
    "data_app_table_declare": "data_app.table_declare",
    "data_app_table_append": "data_app.table_rows_append",
    "data_app_table_delete": "data_app.table_delete",
    "data_app_deployments_list": "exempt:ui_support",
    "data_app_deployment_get": "data_app.deployment_read",
    "data_app_deployment_rollback": "data_app.rollback",
    "data_app_deployment_approve": "data_app.deployment_approve",
    "data_app_deployment_note": "data_app.deployment_note",
    "data_app_deployment_unapprove": "data_app.deployment_unapprove",
    "data_app_jobs_list": "exempt:ui_support",
    "data_app_job_run": "data_app.job_run",
    "data_app_job_runs": "data_app.job_run_read",
    "data_app_file_put": "data_app.file_put",
    "data_app_files_list": "exempt:ui_support",
    "data_app_file_delete": "data_app.file_delete",
    "data_app_set_settings": "data_app.settings_update",
    "data_app_collaborators": "exempt:ui_support",
    "data_app_label": "exempt:self",
    "data_app_alerts": "data_app.alerts_read",
    "data_app_alerts_set": "data_app.alerts_update",
    "data_app_alert_slack_channel_add": "data_app.alert_slack_channel_add",
    "data_app_alert_slack_channel_remove": "data_app.alert_slack_channel_remove",
    "data_app_alert_webhook_add": "data_app.alert_webhook_add",
    "data_app_alert_webhook_remove": "data_app.alert_webhook_remove",
    "data_app_alerts_test": "data_app.alerts_test",
    "data_app_alerts_deliveries": "data_app.alerts_read",
    "data_app_collaborator_add": "data_app.collaborator_add",
    "data_app_collaborator_remove": "data_app.collaborator_remove",
    "data_app_secrets_list": "data_app.secrets_list",
    "data_app_secret_unset": "data_app.secret_unset",
    "data_app_readiness": "exempt:health",
    "data_app_stop": "data_app.stop",
    "data_app_trash": "data_app.trash",
    "data_app_restore": "data_app.restore",
    "data_app_delete": "data_app.delete",
    # Placeholder call (empty `url`) makes no server request at all; the
    # live-URL call is the one that mints the preview grant -- named primary.
    "agnes_data_app_preview": "data_app.preview_grant",
    # Pure client-render directive, no server round-trip at all.
    "agnes_data_app_refresh": "mcp.tool_call",
    "agnes_data_app_close": "mcp.tool_call",
    "agnes_data_app_credentials": "exempt:ui_support",
    # Issue reporting (step 1, docs/superpowers/specs/2026-09-09-issue-
    # reporting-step1-design.md) -- same actions as the REST routes each
    # tool self-calls (app/api/issues.py, catalog entries added by Task 2).
    "report_issue": "issue.report",
    "session_rating_report": "issue.report",
    "list_my_issues": "exempt:ui_support",
    "get_issue": "issue.read",
    "issue_comment": "issue.comment",
    "issue_queue_list": "issue.queue_read",
    "issue_reply": "issue.comment",
    "issue_resolve": "issue.resolved",
    "assigned_issues_list": "issue.responder_queue_read",
    "admin_issue_triage_health": "issue.triage_health_read",
    "admin_issue_triage_history": "issue.triage_history_read",
    "resolve_assigned_issue": "issue.resolved",
    "issue_reassign": "issue.reassigned",
    "issue_await_reporter": "issue.awaiting_reporter",
    "assigned_issue_awaiting_reporter": "issue.awaiting_reporter",
    "issue_escalate": "issue.escalated",
    "issue_mark_duplicate": "issue.marked_duplicate",
    "shared_issues_list": "issue.shared_read",
    "issue_participant_add": "issue.participant_added",
    "issue_participant_remove": "issue.participant_removed",
    # Artifacts (spec 2026-09-15, plan Task 10) -- same posture as the
    # underlying REST routes each tool self-calls (HTTP_POSTURE /
    # READ_POSTURE above, "-- app.api.artifacts / ... -- (spec 2026-09-15,
    # plan Task 6)" sections).
    "artifact_create": "artifact.create",
    "artifact_update": "artifact.version.submit",
    "artifact_get": "artifact.read",
    "artifact_list": "artifact.read",
    "artifact_facets": "artifact.read",
    "artifact_versions": "artifact.read",
    "artifact_diff": "artifact.read",
    "artifact_comments": "artifact.read",
    "artifact_comment_get": "artifact.read",
    "artifact_comment": "artifact.comment.create",
    "artifact_comment_status": "artifact.comment.status",
    # `PUT /api/sharing/artifact/{id}` self-writes `artifact.share.
    # update` instead of the generic `sharing.state_update` every OTHER
    # resource type's PUT falls back to (see app/api/sharing.py's module
    # docstring) -- this tool always calls it with resource_type="artifact",
    # so it reuses that specific action rather than the generic one
    # `data_app_share` above reuses.
    "artifact_share": "artifact.share.update",
    "design_system_list": "exempt:ui_support",
    "design_system_get": "exempt:ui_support",
    "artifact_starter_get": "exempt:ui_support",
    "content_system_list": "exempt:ui_support",
    "content_system_get": "exempt:ui_support",
    "content_system_check": "exempt:ui_support",
    "content_system_import_examples": "content_system.import_examples",
    "admin_artifacts_gc": "artifact.gc",
    "admin_data_apps_usage": "data_app.admin_apps_read",
    "admin_data_app_scaling_decisions": "data_app.admin_apps_read",
    "admin_data_app_transfer": "data_app.transfer_ownership",
    "data_app_transfer_offer": "data_app.ownership.offer",
    "data_app_transfer_cancel": "data_app.ownership.offer_cancel",
    "data_app_transfer_accept": "data_app.ownership.offer_accept",
    "data_app_transfer_decline": "data_app.ownership.offer_decline",
    "data_app_transfers": "exempt:self",
    "admin_data_apps_gc": "data_app.gc_run",
    # wave 2: live data, readership, webhooks, audience
    "artifact_data": "artifact.read",
    "artifact_data_status": "artifact.read",
    # Ask Agnes in Artifacts, phase 1 (spec 2026-09-27) -- same posture as
    # the underlying REST routes each self-calls.
    "artifact_read": "artifact.read",
    "artifact_query": "artifact.read",
    "artifact_data_settings": "artifact.data_settings.update",
    # Reads the review status; with `rerun=True` it self-calls the rerun
    # route, whose own posture writes `artifact.code_review.rerun`.
    "artifact_code_review": "artifact.read",
    "artifact_refresh": "artifact.data.refresh",
    "artifact_reads": "artifact.reads.read",
    "artifact_visits": "artifact.visits.read",
    "artifact_guests": "artifact.guest.list",
    "artifact_utm_link": "artifact.read",
    "artifact_webhook_add": "artifact.webhook.create",
    "artifact_webhook_test": "artifact.webhook.test",
    "artifact_tag": "artifact.tags.update",
    "artifact_links": "artifact.read",
    "artifact_nearby": "artifact.read",
    "artifact_review": "artifact.read",
    "artifact_knowledge": "artifact.read",
    "artifact_space_curation": "artifact.read",
    "artifact_space_curate": "artifact.space.curate",
    "artifact_space_index": "artifact.read",
    "artifact_space_map": "artifact.read",
    "artifact_space_set": "artifact.space.set",
    "artifact_agent_content_grants": "artifact.read",
    "artifact_agent_content_grant": "artifact.agent_content.grant",
    "artifact_agent_content_revoke": "artifact.agent_content.revoke",
    "artifact_space_member_add": "artifact.space.member.add",
    "artifact_space_member_remove": "artifact.space.member.remove",
    "artifact_space_members": "artifact.read",
    "artifact_spaces": "artifact.read",
    "artifact_page_list": "artifact.read",
    "artifact_page_get": "artifact.read",
    "artifact_page_read": "artifact.read",
    "artifact_page_create": "artifact.page.create",
    "artifact_page_reserve_ids": "artifact.page.id.reserve",
    "artifact_page_publish": "artifact.page.version.create",
    "artifact_page_trash": "artifact.page.trash",
    "artifact_page_restore": "artifact.page.restore",
    "artifact_page_move": "artifact.page.move",
    "artifact_page_versions": "artifact.read",
    "artifact_page_links": "artifact.read",
    "artifact_asset_list": "artifact.read",
    "artifact_asset_get": "artifact.read",
    "artifact_asset_delete": "artifact.asset.deleted",
    "artifact_page_outline": "artifact.read",
    "artifact_page_section_read": "artifact.read",
    "artifact_page_section_replace": "artifact.page.version.create",
    "artifact_sheet_create": "artifact.sheet.create",
    "artifact_sheet_read": "artifact.sheet.read",
    "artifact_sheet_write": "artifact.sheet.write",
    "artifact_sheet_publish": "artifact.sheet.publish",
    "artifact_page_convert_media": "artifact.page.version.create",
    "artifact_edit": "artifact.version.submit",
    "artifact_outline": "artifact.read",
    "artifact_part_read": "artifact.read",
    "artifact_lock": "artifact.look_lock.set",
    "artifact_working_copy_get": "exempt:self",
    "artifact_working_copy_publish": "artifact.version.submit",
    "artifact_working_copy_discard": "artifact.working_copy.delete",
    "artifact_working_copy_restore": "artifact.working_copy.restore",
    "artifact_link_add": "artifact.related.add",
    "artifact_link_remove": "artifact.related.remove",
    "artifact_set_summary": "artifact.version.summary.update",
    "artifact_suggest_summary": "artifact.version.summary.suggest",
    "artifact_access_requests": "artifact.access_request.list",
    "artifact_access_request_decide": "artifact.access_request.decide",
    "artifact_transfer_offer": "artifact.ownership.offer",
    "artifact_transfer_cancel": "artifact.ownership.offer_cancel",
    "artifact_transfer_accept": "artifact.ownership.offer_accept",
    "artifact_transfer_decline": "artifact.ownership.offer_decline",
    "artifact_transfers": "exempt:self",
    "artifact_actions": "artifact.read",
    "workflow_dsl": "exempt:static",
    "workflow_templates": "exempt:static",
    "workflow_template_get": "exempt:static",
    "workflow_recipients_preview": "workflow.recipients.preview",
    "workflow_validate": "exempt:ui_support",
    "workflow_edit_preview": "exempt:ui_support",
    "workflow_import_bpmn": "exempt:ui_support",
    "workflow_list": "artifact.read",
    "workflow_show": "artifact.read",
    "workflow_create": "workflow.create",
    "workflow_update": "workflow.version.create",
    "workflow_restore": "workflow.version.restore",
    "workflow_approvals": "exempt:self",
    "workflow_tasks": "exempt:self",
    "workflow_run": "workflow.run.start",
    "workflow_test_run": "workflow.run.test",
    "workflow_form": "workflow.form.view",
    "workflow_form_submit": "workflow.run.form",
    "workflow_form_runs": "workflow.form.view",
    "workflow_run_offer": "workflow.run_card.view",
    "workflow_cancel_run": "workflow.run.cancel",
    "workflow_rerun": "workflow.run.rerun",
    "workflow_reconcile": "workflow.invocation.reconcile",
    "workflow_runs": "artifact.read",
    "workflow_runs_summary": "artifact.read",
    "workflow_run_show": "workflow.run.read",
    "workflow_readiness": "artifact.read",
    "workflow_activate": "workflow.activate",
    "workflow_deactivate": "workflow.deactivate",
    "workflow_pause": "workflow.pause",
    "workflow_resume": "workflow.resume",
    "workflow_consents": "artifact.read",
    "workflow_consent_request": "exempt:self",
    "workflow_consent_grant": "workflow.consent.grant",
    "workflow_consent_ask": "workflow.consent.ask",
    "workflow_consent_revoke": "workflow.consent.revoke",
    "workflow_deputies": "artifact.read",
    "workflow_deputy_set": "workflow.deputy.set",
    "workflow_deputy_remove": "workflow.deputy.remove",
    "workflow_handover": "workflow.handover",
    "workflow_grant_job": "workflow.job_grant",
    "workflow_revoke_job": "workflow.job_revoke",
    "artifact_decisions": "artifact.read",
    "artifact_decision_add": "artifact.decision.create",
    "artifact_decision_update": "artifact.decision.update",
    "artifact_decision_delete": "artifact.decision.delete",
    "artifact_decision_suggest": "artifact.decision.suggest",
    "admin_artifacts_audience": "artifact.audience.update",
    "admin_artifacts_code_review": "artifact.code_review.override",
    # UI parity (wave 3, item 3) -- each tool self-calls the one REST route
    # the web UI's own control calls, so it declares that route's posture.
    # `artifact_settings` may also PUT `/visibility` first (its own
    # `artifact.visibility.update` row); `artifact_password(clear=True)`
    # writes `artifact.password.clear` -- the route itself emits the
    # precise action in each case, these name the primary one.
    "artifact_settings": "artifact.settings.update",
    "artifact_share_get": "exempt:ui_support",
    "artifact_share_check": "artifact.share.outcome_check",
    "artifact_unshare": "artifact.share.update",
    "artifact_password": "artifact.password.set",
    "artifact_rotate_link": "artifact.link.rotate",
    "artifact_set_cover": "artifact.cover.set",
    "artifact_clear_cover": "artifact.cover.clear",
    "artifact_trash": "artifact.trash",
    "artifact_review_trash": "artifact.review.trash",
    "artifact_restore": "artifact.restore",
    "artifact_purge": "artifact.purge",
    "artifact_version_delete": "artifact.version.delete",
    "artifact_pin_head": "artifact.head.pin",
    "artifact_comment_reply": "artifact.comment.reply",
    "artifact_comment_delete": "artifact.comment.delete",
    "artifact_webhook_list": "exempt:ui_support",
    "artifact_webhook_remove": "artifact.webhook.delete",
    "artifact_tag_list": "exempt:self",
    "design_system_create": "design_system.create",
    "design_system_version_add": "design_system.version",
    "design_system_fork": "design_system.fork",
    "design_system_delete": "design_system.delete",
    "design_system_import_examples": "design_system.create",
    "admin_artifacts_usage": "artifact.usage",
    "admin_artifacts_overview": "artifact.admin.overview",
    "admin_artifacts_inventory": "artifact.admin.inventory",
    "admin_artifacts_public_link_off": "artifact.public_link.admin_off",
    "admin_artifacts_previews_retry": "artifact.preview.admin_retry",
    "admin_artifacts_transfer": "artifact.ownership.transfer",
    "admin_artifacts_reassign": "artifact.ownership.bulk_reassign",
    "admin_artifacts_owned_by": "artifact.ownership.owned_list",
    "admin_artifacts_data_approvals": "artifact.data_approval.list",
    "admin_artifacts_deactivated_owners": "artifact.ownership.deactivated_owners",
    "admin_agents_transfer": "agent.admin_transfer",
    # Readers' watches: the caller's own channels and watches.
    "artifact_webhook_test_url": "artifact.webhook.test_url",
    "artifact_watch_channel_add": "artifact.watch_channel.create",
    "artifact_watch_channel_list": "exempt:self",
    "artifact_watch_channel_update": "artifact.watch_channel.update",
    "artifact_watch_channel_remove": "artifact.watch_channel.delete",
    "artifact_watch_channel_test": "artifact.watch_channel.test",
    "artifact_watch_add": "artifact.watch.create",
    "artifact_watch_list": "exempt:self",
    "artifact_watch_update": "artifact.watch.update",
    "artifact_watch_remove": "artifact.watch.delete",
    "artifact_follow_list": "exempt:self",
    "artifact_follow_add": "artifact.follow.add",
    "artifact_follow_remove": "artifact.follow.remove",
    "artifact_recent": "exempt:self",
    "artifact_recent_remove": "artifact.recent.remove",
    "artifact_recent_clear": "artifact.recent.clear",
    "artifact_recent_settings": "artifact.recent.settings_update",
    "artifact_events": "exempt:self",
    "personal_agent_settings": "exempt:self",
    "personal_agent_settings_update": "personal_agent.settings.update",
    "personal_agent_status": "exempt:self",
    "personal_agent_rules": "exempt:self",
    "personal_agent_digests": "exempt:self",
    "personal_agent_report_missed": "personal_agent.missed.report",
    "personal_agent_rule_set": "personal_agent.rule.set",
    "personal_agent_rule_remove": "personal_agent.rule.remove",
    "knowledge_repository_lease": "knowledge_repository.lease_acquired",
    "issue_unlink_external": "issue.external_unlinked",
    "remember": "agent.memory.write",
    "collaborative_sessions_list": "exempt:self",
    "collaborative_session_get": "collaborative_session.read",
    "collaborative_session_guard_rails_get": "exempt:self",
    "collaborative_session_questions": "collaborative_session.questions_read",
    "record_help": "help_record.record",
    "help_records_list": "help_record.list_read",
    "help_record_decide": "help_record.decide",
    "find_capability": "capability.list_read",
    "capabilities_list": "capability.mine_read",
    "capability_declare": "capability.declare",
    "capability_confirm": "capability_evidence.confirm",
}

# Slack (`/agnes`, `/agnes-new`, `/agnes-status`) and Telegram (`/start`,
# `/whoami`, `/status`, `/test`, `/help`, plus the inline "run script" button
# callback) bot commands -- keys namespaced by platform so the two command
# spaces (and Telegram's separate text-vs-callback dispatch) can't collide.
BOT_COMMAND_POSTURE: dict[str, str] = {
    # Every recognized slash command already gets `_audit_slash_command`'s
    # `slack.command` row (params carry `command`) -- see
    # services/slack_bot/commands.py.
    "slack:/agnes": "slack.command",
    "slack:/agnes-new": "slack.command",
    "slack:/agnes-status": "slack.command",
    # Every recognized text command already gets `handle_message`'s
    # `telegram.message` row for a LINKED account (params carry `command`) --
    # see services/telegram_bot/bot.py. `/start` for an UNLINKED account (the
    # common case -- it's the linking command) writes no row: there is no
    # `user_id` to attribute it to yet, the same unauthenticated-skip
    # reasoning `mcp.tool_call`'s own dispatch wrapper uses above.
    "telegram:/start": "telegram.message",
    "telegram:/whoami": "telegram.message",
    "telegram:/status": "telegram.message",
    "telegram:/test": "telegram.message",
    "telegram:/help": "telegram.message",
    # The sudo-run callback -- `handle_callback_query` already writes this
    # for real, independent of this map. Must NEVER be exempt: it is a
    # button press running an operator script as an arbitrary OS user via
    # `sudo -u` (services/telegram_bot/runner.py) -- the highest-value row
    # on this whole surface.
    "telegram:callback:run_script": "telegram.script_run",
}


def declared_nonhttp_action(posture: dict[str, str], key: str) -> str | None:
    """The read-side-shaped lookup for JOB_POSTURE / MCP_TOOL_POSTURE /
    BOT_COMMAND_POSTURE: the cataloged action *key* declares, or `None`
    (exempt, or undeclared). Same two-value contract as `declared_action()`/
    `declared_read_action()` above, generalized over the posture dict since
    none of these three surfaces has a single canonical lookup signature
    (job kind name, tool name, and namespaced bot command key all differ).
    """
    value = posture.get(key)
    if value is None or value.startswith("exempt:"):
        return None
    return value
