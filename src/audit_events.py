"""The audit action catalog (F0 — audit-full-coverage plan, Task 1).

Every action string an audit writer (``log_safe``, ``write_audit``, or a
direct call to the repo layer's own ``log`` method) can emit belongs
here, exactly once. ``tests/test_audit_catalog.py`` scans the codebase for
``action="..."`` literals and fails the build if one isn't registered — the
catalog is the single source of truth for "what can Agnes write to
audit_log", not a description of intent.

Two escape hatches for entries that don't fit a fixed literal:

- ``LEGACY_ALIASES`` — read-side only. A renamed action keeps its old
  writers unmigrated (no history rewrite); the alias lets read-side
  classification (Activity Center, `agnes catalog --metrics`-style lookups)
  treat the old and new names as one action without touching a single call
  site.
- ``DYNAMIC_ACTION_PREFIXES`` — f-string writers whose suffix varies per
  call (``f"mcp_tool.{tool_name}"``, ``f"user.{event}"``, …). Enumerating
  every possible suffix would fight every future addition; the guard
  instead accepts any action starting with one of these prefixes.

CONTRACT (binding for every later task in the audit-full-coverage plan):
this dict literal is APPEND-ONLY. Do not rename or remove an existing key —
a rename is a silent history rewrite for every row already written under the
old name (see ``LEGACY_ALIASES`` above for how to actually rename one). Each
later task adds its own new entries at the bottom, under its own labeled
section, keeping merge conflicts to "two tasks appended near the same line"
rather than "two tasks touched the same entry".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

CATEGORY = Literal["auth", "mutation", "read", "system"]


@dataclass(frozen=True)
class AuditEvent:
    action: str
    category: str
    description: str = ""


# ---------------------------------------------------------------------------
# CATALOG — one entry per action name currently emitted somewhere in the
# codebase (seeded by scanning app/, src/, services/, cli/ for action
# literals passed to log_safe / write_audit / the repo layer's log method,
# 2026-08-28, integration base commit 4cdf2cc8f), plus the handful of
# auth actions emitted via a positional `action` argument (login_audit.py,
# app/auth/router.py, app/auth/providers/password.py) that the literal-scan
# regex can't see but that are genuinely part of the live action space.
#
# Append-only past this point — see module docstring.
# ---------------------------------------------------------------------------
CATALOG: dict[str, AuditEvent] = {
    "agent.background_run.request": AuditEvent(
        "agent.background_run.request",
        "mutation",
        "An owned conversation admitted background work or recorded a change to its task.",
    ),
    "copilot.model_response": AuditEvent(
        "copilot.model_response",
        "system",
        "Bounded provider response metadata was captured for a routed model attempt.",
    ),
    "copilot.model_selected": AuditEvent(
        "copilot.model_selected",
        "system",
        "A broker-authorized model selection was committed before a provider attempt.",
    ),
    "copilot.runtime_ready": AuditEvent(
        "copilot.runtime_ready",
        "system",
        "An actual runner readiness frame matched the current persisted runner owner.",
    ),
    # -- auth: login/session/token/bootstrap/cli-auth/identity-linking -----
    "login_success": AuditEvent("login_success", "auth", "A sign-in completed (any provider)."),
    "login_failed": AuditEvent("login_failed", "auth", "A sign-in attempt was rejected."),
    "account_activated": AuditEvent("account_activated", "auth", "An invited account set its own password."),
    "setup_link_requested": AuditEvent(
        "setup_link_requested", "auth", "A self-service account-setup link was minted and mailed."
    ),
    "token_created": AuditEvent("token_created", "auth", "A personal access token was minted."),
    "token.create": AuditEvent("token.create", "auth", "A personal access token was minted (PAT/MCP-connect path)."),
    "token.revoke": AuditEvent("token.revoke", "auth", "A personal access token was revoked."),
    "token.first_use_new_ip": AuditEvent(
        "token.first_use_new_ip", "auth", "A token's first use came from an IP not seen for it before."
    ),
    "password_changed": AuditEvent("password_changed", "auth", "A user changed their own password."),
    "password_change_failed": AuditEvent("password_change_failed", "auth", "A password-change attempt was rejected."),
    "bootstrap_activated_seed": AuditEvent(
        "bootstrap_activated_seed", "auth", "The seed admin account was activated during bootstrap."
    ),
    "bootstrap_completed": AuditEvent("bootstrap_completed", "auth", "Initial-admin bootstrap finished."),
    "cli_auth.code_issued": AuditEvent("cli_auth.code_issued", "auth", "A CLI device-auth code was issued."),
    "cli_auth.token_minted": AuditEvent("cli_auth.token_minted", "auth", "A CLI auth token was minted."),
    "cli_auth.surface_rescoped": AuditEvent(
        "cli_auth.surface_rescoped", "auth", "A CLI credential's data-read surface was rescoped."
    ),
    "sso.identity.linked": AuditEvent("sso.identity.linked", "auth", "An external SSO identity was linked."),
    "sso.identity.conflict": AuditEvent(
        "sso.identity.conflict",
        "auth",
        "A sign-in from another tenant of the bound SSO provider was refused; an admin relinks the identity.",
    ),
    "sso.identity.email_drift": AuditEvent(
        "sso.identity.email_drift",
        "auth",
        "An SSO sign-in asserted a different email than the account holds and the account kept its email; the "
        "reason says why (email_taken: merge the other account into this one; address_has_references: records "
        "already exist under the asserted address, an admin changes the email with change-email after its dry run; "
        "privileged_address, not_a_person, invalid_email; other_email_sign_in: Google, Microsoft or Keboola sign-in, "
        "which find the account by email, is offered too, so an admin changes the email with change-email).",
    ),
    "slack.bind": AuditEvent("slack.bind", "auth", "A Slack account was bound to an Agnes user."),
    "teams.bind": AuditEvent("teams.bind", "auth", "A Microsoft Teams account was linked to an Agnes user."),
    "teams.bind_code.read": AuditEvent(
        "teams.bind_code.read", "read", "The Teams account a Teams binding link would link was looked up."
    ),
    # -- read: catalog/query/data-access/downloads/observability-self-read -
    "activity.read": AuditEvent("activity.read", "read", "The Activity Center timeline/facets/KPIs were read."),
    "admin.user_activity_read": AuditEvent(
        "admin.user_activity_read", "read", "An admin read another user's activity feed."
    ),
    "access_policy.preview": AuditEvent(
        "access_policy.preview", "read", "An admin previewed a table access policy's effect."
    ),
    "access_policy.preview_groups": AuditEvent(
        "access_policy.preview_groups",
        "read",
        "An admin previewed a table access policy's effect across every group.",
    ),
    "access_policy.preview_matrix": AuditEvent(
        "access_policy.preview_matrix",
        "read",
        "An admin previewed a table access policy's effect across a persona matrix.",
    ),
    "attachment.download": AuditEvent("attachment.download", "read", "A chat attachment was downloaded."),
    "catalog.list": AuditEvent("catalog.list", "read", "The table/dataset catalog was listed."),
    "catalog.sample": AuditEvent("catalog.sample", "read", "A table sample was fetched via the catalog."),
    "catalog.schema": AuditEvent("catalog.schema", "read", "A table schema was fetched via the catalog."),
    "data.access_check": AuditEvent("data.access_check", "read", "An RBAC access check against a table ran."),
    "data.download": AuditEvent("data.download", "read", "A data export/download ran."),
    "knowledge.artifact_download": AuditEvent(
        "knowledge.artifact_download", "read", "A corporate-memory knowledge artifact was downloaded."
    ),
    "knowledge.digest_download": AuditEvent(
        "knowledge.digest_download", "read", "A knowledge digest bundle was downloaded."
    ),
    "manifest.fetch": AuditEvent("manifest.fetch", "read", "An `agnes pull` manifest was fetched."),
    "query.dry_run": AuditEvent(
        "query.dry_run",
        "read",
        "A query was dry-run: checked, planned and estimated without being executed.",
    ),
    "query.hybrid": AuditEvent("query.hybrid", "read", "A hybrid (BigQuery + local) query ran."),
    "query.internal": AuditEvent("query.internal", "read", "An internal/server-side query ran."),
    "query.local": AuditEvent("query.local", "read", "A local-scope query ran."),
    "query.remote": AuditEvent("query.remote", "read", "A remote-scope (BigQuery/Databricks) query ran."),
    "service_problem.report": AuditEvent(
        "service_problem.report",
        "mutation",
        "A service account reported its current problems to the admins.",
    ),
    "session.transcript_view": AuditEvent("session.transcript_view", "read", "An admin viewed a session transcript."),
    "session_bulk_download": AuditEvent("session_bulk_download", "read", "Multiple sessions were bulk-downloaded."),
    "session_download": AuditEvent("session_download", "read", "A single session file was downloaded."),
    "snapshot.estimate": AuditEvent("snapshot.estimate", "read", "A snapshot's cost/row estimate was computed."),
    "store.submission.bundle_downloaded": AuditEvent(
        "store.submission.bundle_downloaded", "read", "A marketplace store submission's bundle was downloaded."
    ),
    "usage.ask": AuditEvent("usage.ask", "read", "A natural-language usage question was answered."),
    "usage.claude_enterprise_view": AuditEvent(
        "usage.claude_enterprise_view",
        "read",
        "Claude Enterprise usage totals were read on the Activity center, over the rows the caller may see.",
    ),
    "usage.chat_cost": AuditEvent(
        "usage.chat_cost", "read", "Measured chat token/cost breakdown was read across users."
    ),
    "usage.export": AuditEvent("usage.export", "read", "Usage data was exported."),
    "usage.leaderboard_view": AuditEvent(
        "usage.leaderboard_view",
        "read",
        "The opt-in activity leaderboard was read — other people's names, teams and activity counts.",
    ),
    "usage.feedback_list": AuditEvent("usage.feedback_list", "read", "An admin read chat feedback rows."),
    "usage.llm_calls": AuditEvent(
        "usage.llm_calls", "read", "An admin read LLM call ledger rows for a session, turn or job."
    ),
    "usage.llm_cost": AuditEvent("usage.llm_cost", "read", "An admin read the cross-workload LLM cost summary."),
    "usage.llm_routes": AuditEvent(
        "usage.llm_routes", "read", "An admin read which model each LLM workload and purpose routes to."
    ),
    "usage.shadow_runs": AuditEvent(
        "usage.shadow_runs", "read", "An admin read how shadow runs compared with the real agent runs."
    ),
    "usage.route_compare_result": AuditEvent(
        "usage.route_compare_result", "read", "An admin read the result of an LLM route comparison run."
    ),
    "memory.use_judge_result": AuditEvent(
        "memory.use_judge_result", "read", "An admin read the per-item counts of a finished memory use judge run."
    ),
    "usage.next_actions": AuditEvent(
        "usage.next_actions", "read", "An admin read the suggested-actions acceptance telemetry across users."
    ),
    "usage.summary": AuditEvent("usage.summary", "read", "A usage summary was read."),
    "usage.web_events": AuditEvent(
        "usage.web_events", "read", "An admin read browser activity telemetry, optionally one person's timeline."
    ),
    "usage.web_journeys": AuditEvent(
        "usage.web_journeys", "read", "An admin read the aggregated web-chat journey timing telemetry."
    ),
    # -- system: scheduler ticks, startup, broker guardrails, review internals
    "admin_elevation_paused": AuditEvent(
        "admin_elevation_paused", "system", "A sensitive admin action was paused pending elevation."
    ),
    "admin_elevation_resumed": AuditEvent(
        "admin_elevation_resumed", "system", "An admin resumed their elevated (god-mode) authority."
    ),
    "agent_schedules.run_due.tick": AuditEvent(
        "agent_schedules.run_due.tick", "system", "The due-agent-schedules scheduler tick ran."
    ),
    "broker_admin_read_replayed": AuditEvent(
        "broker_admin_read_replayed",
        "system",
        "The secret broker replayed a read-only admin request from a chat sandbox; user_id names the person "
        "behind the session and params.status is the route's answer, so a refused replay reads as denied.",
    ),
    "broker_admin_route_rejected": AuditEvent(
        "broker_admin_route_rejected", "system", "The secret broker rejected an admin route request."
    ),
    "broker_session_route_rejected": AuditEvent(
        "broker_session_route_rejected",
        "system",
        "The secret broker rejected a request to a route that requires an interactive session.",
    ),
    "broker_data_apps_git_rejected": AuditEvent(
        "broker_data_apps_git_rejected", "system", "The secret broker rejected a data-app git request."
    ),
    "broker_data_apps_path_rejected": AuditEvent(
        "broker_data_apps_path_rejected", "system", "The secret broker rejected a data-app path request."
    ),
    "broker_llm_auth_failure": AuditEvent(
        "broker_llm_auth_failure", "system", "The secret broker's LLM credential auth failed."
    ),
    "broker_llm_unreachable": AuditEvent(
        "broker_llm_unreachable", "system", "The secret broker could not reach the LLM upstream at all."
    ),
    "broker_path_rejected": AuditEvent("broker_path_rejected", "system", "The secret broker rejected a path."),
    "broker_ticket_scope_mismatch": AuditEvent(
        "broker_ticket_scope_mismatch", "system", "A broker ticket's scope didn't match the request."
    ),
    "broker_vertex_path_rejected": AuditEvent(
        "broker_vertex_path_rejected", "system", "The secret broker rejected a Vertex AI path."
    ),
    "broker_vertex_target_rejected": AuditEvent(
        "broker_vertex_target_rejected", "system", "The secret broker rejected a Vertex AI target."
    ),
    "broker_vertex_token_failed": AuditEvent(
        "broker_vertex_token_failed", "system", "The secret broker failed to mint a Vertex AI token."
    ),
    "broker_wif_exchange_failed": AuditEvent(
        "broker_wif_exchange_failed", "system", "Workload-identity-federation token exchange failed."
    ),
    "kai_credential_scope_mismatch": AuditEvent(
        "kai_credential_scope_mismatch", "system", "A Kai credential's scope didn't match the request."
    ),
    "marketplace.sync_all": AuditEvent("marketplace.sync_all", "system", "The scheduled full marketplace sync ran."),
    "reports.marketplace_digest": AuditEvent(
        "reports.marketplace_digest", "system", "The scheduled marketplace digest report ran."
    ),
    "session_analysis.reextract": AuditEvent(
        "session_analysis.reextract",
        "system",
        "An admin re-ran conversation-facet extraction for one conversation from the "
        "session-analysis Audit view. Cataloged like session_analysis.run: it "
        "spends money (one LLM call) and overwrites the conversation's stored verdict.",
    ),
    "session_analysis.sensitivity_override": AuditEvent(
        "session_analysis.sensitivity_override",
        "mutation",
        "A super admin set or cleared the decision on one session's sensitivity classification, "
        "which replaces the model's decision for who can read the session.",
    ),
    "session_analysis.sensitivity_backfill": AuditEvent(
        "session_analysis.sensitivity_backfill",
        "system",
        "A super admin queued sensitivity rating for the sessions that ended in a date range. "
        "Cataloged because it can spend money (one model call per chunk with the built-in provider).",
    ),
    "session_analysis.sensitivity_rating.list_view": AuditEvent(
        "session_analysis.sensitivity_rating.list_view",
        "read",
        "A super admin listed every session's sensitivity rating with its scores.",
    ),
    "session_analysis.sensitivity_rating.history_view": AuditEvent(
        "session_analysis.sensitivity_rating.history_view",
        "read",
        "A super admin listed the earlier sensitivity ratings of sessions.",
    ),
    "session.restricted_by_owner": AuditEvent(
        "session.restricted_by_owner",
        "mutation",
        "A person held one of their own analyst sessions back as restricted, or released that hold. "
        "It only adds to the model's decision.",
    ),
    "session_analysis.restricted_read": AuditEvent(
        "session_analysis.restricted_read",
        "read",
        "A super admin or an admin with super admin mode off opened or downloaded the transcript of a session "
        "held back as restricted or not saved, which is not their own session.",
    ),
    "session_analysis.capture.run": AuditEvent(
        "session_analysis.capture.run",
        "system",
        "An admin sent one chat conversation's stored signals to corporate memory through the "
        "capture the session-facets job runs. It spends money (the capture's AI calls) and "
        "replaces the conversation's stored memory signals.",
    ),
    "session_analysis.failure_issue.filed": AuditEvent(
        "session_analysis.failure_issue.filed",
        "system",
        "Session analysis filed an issue report for a recurring tool failure or capability gap.",
    ),
    "session_analysis.data_request.filed": AuditEvent(
        "session_analysis.data_request.filed",
        "system",
        "Session analysis found a conversation the assistant could not answer because the data is not in Agnes, "
        "and added it to a Data Request.",
    ),
    "session_analysis.failure_issue.evidence_appended": AuditEvent(
        "session_analysis.failure_issue.evidence_appended",
        "system",
        "Session analysis added newly failing conversations to its open issue for a recurring failure.",
    ),
    "session_analysis.finding.dismiss": AuditEvent(
        "session_analysis.finding.dismiss",
        "mutation",
        "An admin dismissed a Topic Finding; it stops flagging its Conversation Topic, Category or agent until "
        "its condition has stayed clear for a full window and comes back.",
    ),
    "session_analysis.finding.list_view": AuditEvent(
        "session_analysis.finding.list_view",
        "read",
        "An admin listed Topic Findings with their evidence (sample conversation keys from several people).",
    ),
    "session_analysis.correct_refusal.run": AuditEvent(
        "session_analysis.correct_refusal.run",
        "system",
        "An admin read failed conversations for Correct Refusals from /admin/session-analysis or the CLI, "
        "as a dry run or storing the marks. Cataloged because it spends money: one small LLM call per "
        "conversation read.",
    ),
    "session_analysis.run": AuditEvent(
        "session_analysis.run",
        "system",
        "An admin triggered a conversation-facet pass from /admin/session-analysis. "
        "Cataloged rather than exempt because it spends money — one LLM call per "
        "conversation in the batch — so who started it and when is worth keeping.",
    ),
    "session_analysis.taxonomy.rename": AuditEvent(
        "session_analysis.taxonomy.rename",
        "mutation",
        "An admin renamed a Conversation Theme, Category or Topic, pinning the name against the naming job.",
    ),
    "session_analysis.taxonomy.move": AuditEvent(
        "session_analysis.taxonomy.move",
        "mutation",
        "An admin moved a Conversation Topic to another Category, or a Category to another Theme.",
    ),
    "session_analysis.taxonomy.merge": AuditEvent(
        "session_analysis.taxonomy.merge",
        "mutation",
        "An admin merged two Conversation Taxonomy nodes at the same level.",
    ),
    "session_analysis.taxonomy.retire": AuditEvent(
        "session_analysis.taxonomy.retire",
        "mutation",
        "An admin retired a Conversation Taxonomy node; its children lost their parent.",
    ),
    "session_analysis.taxonomy.rebuild": AuditEvent(
        "session_analysis.taxonomy.rebuild",
        "mutation",
        "An admin queued a rebuild of the Conversation Categories and Themes, one LLM grouping call or more.",
    ),
    "session_analysis.taxonomy.node_view": AuditEvent(
        "session_analysis.taxonomy.node_view",
        "read",
        "An admin opened one Conversation Taxonomy node with its member conversations "
        "(cross-user conversation summaries and verdicts).",
    ),
    "session_analysis.snapshot.create": AuditEvent(
        "session_analysis.snapshot.create",
        "mutation",
        "An admin saved a dated session analysis snapshot of adoption and success by Conversation Theme.",
    ),
    "session_analysis.snapshot.export": AuditEvent(
        "session_analysis.snapshot.export",
        "read",
        "An admin exported a session analysis snapshot as Markdown or CSV (counts only).",
    ),
    "session_topics_refit": AuditEvent(
        "session_topics_refit",
        "mutation",
        "An admin enqueued a session-analysis topic refit from /admin/session-analysis.",
    ),
    "run_audit_prune": AuditEvent("run_audit_prune", "system", "The scheduled audit-log retention prune ran."),
    "run_blocked_purge": AuditEvent("run_blocked_purge", "system", "The scheduled blocked-content purge ran."),
    "run_corporate_memory": AuditEvent(
        "run_corporate_memory", "system", "The scheduled corporate-memory maintenance tick ran."
    ),
    "run_jira_consistency_check": AuditEvent(
        "run_jira_consistency_check", "system", "The scheduled Jira consistency check ran."
    ),
    "run_jira_sla_poll": AuditEvent("run_jira_sla_poll", "system", "The scheduled Jira SLA poll ran."),
    "run_knowledge_digests": AuditEvent(
        "run_knowledge_digests", "system", "The scheduled knowledge-digest generation ran."
    ),
    "run_knowledge_migration": AuditEvent(
        "run_knowledge_migration", "system", "The scheduled knowledge-migration tick ran."
    ),
    "run_knowledge_packaging": AuditEvent(
        "run_knowledge_packaging", "system", "The scheduled knowledge-packaging tick ran."
    ),
    "run_reap_stuck_reviews": AuditEvent("run_reap_stuck_reviews", "system", "The scheduled stuck-review reaper ran."),
    "run_retention_prune": AuditEvent("run_retention_prune", "system", "The scheduled retention prune ran."),
    "run_session_collector": AuditEvent("run_session_collector", "system", "The scheduled session-file collector ran."),
    "script_runner.tick": AuditEvent("script_runner.tick", "system", "The scheduled script-runner tick ran."),
    "startup.seed_admin_failed": AuditEvent(
        "startup.seed_admin_failed", "system", "Seeding the initial admin account failed at startup."
    ),
    "store.submission.bg_verdict_skipped": AuditEvent(
        "store.submission.bg_verdict_skipped", "system", "A background lint verdict was skipped for a submission."
    ),
    "store.submission.review_error": AuditEvent(
        "store.submission.review_error", "system", "A store submission review pass errored."
    ),
    # -- mutation: everything else — writes, admin config, chat lifecycle --
    "agent.memory.write": AuditEvent("agent.memory.write", "mutation", "An agent's memory notebook was written."),
    "memory.personal_capture": AuditEvent(
        "memory.personal_capture",
        "mutation",
        "Session analysis wrote a note it captured from a person's conversation into their notebook. "
        "Only that person sees the row; it carries the note and its status, never the conversation, signal or turns.",
    ),
    "memory.repository_capture": AuditEvent(
        "memory.repository_capture",
        "mutation",
        "A note drawn from a person's Personal Knowledge Repository was written into their own notebook.",
    ),
    "memory.repository_withdrawn": AuditEvent(
        "memory.repository_withdrawn",
        "mutation",
        "A note drawn from a person's Personal Knowledge Repository was retired because the page it cites was "
        "deleted, moved out of the repository or no longer says it.",
    ),
    "memory.agent_capture": AuditEvent(
        "memory.agent_capture",
        "mutation",
        "Session analysis wrote a note it captured from a named agent's conversation into that agent's notebook, or deferred it.",
    ),
    "notification.read": AuditEvent(
        "notification.read", "mutation", "A user marked one of their own inbox notifications as read."
    ),
    "notification.read_all": AuditEvent(
        "notification.read_all", "mutation", "A user marked every notification in their own inbox as read."
    ),
    "notification.seen": AuditEvent(
        "notification.seen", "mutation", "A user recorded that they looked at their own Inbox."
    ),
    "notification.unread": AuditEvent(
        "notification.unread", "mutation", "A user marked one of their own inbox notifications as unread."
    ),
    "notification.delete": AuditEvent(
        "notification.delete", "mutation", "A user deleted one of their own inbox notifications."
    ),
    "notification.delete_read": AuditEvent(
        "notification.delete_read", "mutation", "A user deleted every read update in their own inbox."
    ),
    "analytics.migrate": AuditEvent("analytics.migrate", "mutation", "The analytics DuckDB schema was migrated."),
    "authoring_suggestion.approved": AuditEvent(
        "authoring_suggestion.approved", "mutation", "A semantic-layer authoring suggestion was approved."
    ),
    "authoring_suggestion.submit": AuditEvent(
        "authoring_suggestion.submit", "mutation", "A semantic-layer authoring suggestion was submitted."
    ),
    "auth.refresh_groups": AuditEvent(
        "auth.refresh_groups", "mutation", "A user's Google Workspace group memberships were refreshed."
    ),
    "chat.approval_decision": AuditEvent(
        "chat.approval_decision", "mutation", "A chat tool-call approval was decided."
    ),
    "chat.approval_auto_allowed": AuditEvent(
        "chat.approval_auto_allowed",
        "mutation",
        "An unattended agent run's tool-call approval was answered allow by an owner's pre-approval.",
    ),
    "chat.question_answer": AuditEvent("chat.question_answer", "mutation", "A chat Q&A turn completed."),
    "chat.secrets.update": AuditEvent("chat.secrets.update", "mutation", "A chat sandbox's secrets were updated."),
    "ai.key.update": AuditEvent(
        "ai.key.update", "mutation", "The AI key saved from the admin page was set or removed."
    ),
    "sensitivity.provider_key.update": AuditEvent(
        "sensitivity.provider_key.update",
        "mutation",
        "The session sensitivity HTTP provider's token was set or removed.",
    ),
    "decision_model.token.update": AuditEvent(
        "decision_model.token.update",
        "mutation",
        "The decision model's token was set or removed.",
    ),
    "decision_model.token.read": AuditEvent(
        "decision_model.token.read",
        "read",
        "Whether the decision model's token is saved was read.",
    ),
    "sensitivity.provider_key.read": AuditEvent(
        "sensitivity.provider_key.read",
        "read",
        "Whether the session sensitivity HTTP provider's token is saved was read.",
    ),
    "ai.key.read": AuditEvent("ai.key.read", "read", "Whether an AI key is saved from the admin page was read."),
    "chat.context_cleared": AuditEvent(
        "chat.context_cleared",
        "mutation",
        "A person cleared a conversation's context with /clear: its sandbox started afresh without the earlier messages.",
    ),
    "chat.session_killed": AuditEvent("chat.session_killed", "mutation", "A chat session was force-killed."),
    "chat.start.refused": AuditEvent(
        "chat.start.refused",
        "system",
        "Chat's start-up refused to start for lack of a Claude credential, so it starts only after a restart once that changes.",
    ),
    "chat.start.allowed": AuditEvent(
        "chat.start.allowed", "system", "Chat's start-up Claude credential gate let chat through."
    ),
    "chat.session_segment_renewed": AuditEvent(
        "chat.session_segment_renewed",
        "mutation",
        "An agent conversation's sandbox was renewed between turns after a runtime limit was reached.",
    ),
    "chat.tool_call": AuditEvent("chat.tool_call", "mutation", "A chat sandbox tool call ran."),
    "chat.admin_change.run": AuditEvent(
        "chat.admin_change.run",
        "mutation",
        "An admin change made by a chat ran, either allowed by policy or after the person approved it.",
    ),
    "chat.admin_change.request": AuditEvent(
        "chat.admin_change.request",
        "mutation",
        "A chat asked to make an admin change and is waiting for the person to decide.",
    ),
    "chat.admin_change.approve": AuditEvent(
        "chat.admin_change.approve",
        "mutation",
        "A person approved an admin change a chat had asked for.",
    ),
    "chat.admin_change.decline": AuditEvent(
        "chat.admin_change.decline",
        "mutation",
        "A person declined an admin change a chat had asked for.",
    ),
    "chat.admin_change.expire": AuditEvent(
        "chat.admin_change.expire",
        "mutation",
        "An admin change a chat had asked for expired before the person decided.",
    ),
    "chat.admin_change.refuse": AuditEvent(
        "chat.admin_change.refuse",
        "mutation",
        "An admin change a chat attempted was refused.",
    ),
    "chat.admin_change.read": AuditEvent(
        "chat.admin_change.read",
        "read",
        "A person or a chat read the result of an admin change a chat had asked for.",
    ),
    "chat.outside_content.taint": AuditEvent(
        "chat.outside_content.taint",
        "mutation",
        "A chat conversation read content from outside Agnes, so its admin changes now ask the person.",
    ),
    "chat.outside_content.clear": AuditEvent(
        "chat.outside_content.clear",
        "mutation",
        "A person confirmed they had checked the outside content a chat conversation read.",
    ),
    "co_session_fork": AuditEvent("co_session_fork", "mutation", "A co-presence chat session was forked."),
    # --- node graph (2026-09-22 vocabulary alignment) --------------------
    # The retired `facts.*` keys further down stay in this CATALOG,
    # unrenamed and unremoved, so historical audit_log rows written under
    # them remain a KNOWN action; LEGACY_ALIASES resolves them to these
    # names for read-side classification. Writers emit only `graph.*`.
    "graph.correction.delete": AuditEvent(
        "graph.correction.delete", "mutation", "A node-graph correction was deleted."
    ),
    "graph.correction.upsert": AuditEvent(
        "graph.correction.upsert", "mutation", "A node-graph correction was created/updated."
    ),
    "graph.merge": AuditEvent("graph.merge", "mutation", "Two graph nodes were merged."),
    "graph.split": AuditEvent("graph.split", "mutation", "A graph node was split."),
    "graph.merge.apply": AuditEvent(
        "graph.merge.apply", "mutation", "A reviewed list of node merges was applied or dry-run."
    ),
    "graph.merge.list": AuditEvent("graph.merge.list", "read", "An admin listed past node merges and separations."),
    "graph.organisations.review": AuditEvent(
        "graph.organisations.review",
        "read",
        "An admin read the Entity List review: names matching several rows, names not on the list, proposed merges.",
    ),
    "graph.node.separate": AuditEvent(
        "graph.node.separate", "mutation", "Claims and aliases were moved off a graph node onto a new one."
    ),
    "graph.records.reconcile": AuditEvent(
        "graph.records.reconcile",
        "mutation",
        "The record route's sweep was run by hand, with its counts per source kind and whether a large delete was allowed.",
    ),
    "graph.records.remove": AuditEvent(
        "graph.records.remove",
        "mutation",
        "Every Source Record of one kind was removed from the graph by hand, with how many went.",
    ),
    "graph.stats.rebuild": AuditEvent(
        "graph.stats.rebuild", "mutation", "The node-graph collection-stats summary was rebuilt."
    ),
    "graph.collection.extract": AuditEvent(
        "graph.collection.extract",
        "mutation",
        "Fact extraction over the documents of one Collection was queued by hand.",
    ),
    "graph.alias_provenance.rebuild": AuditEvent(
        "graph.alias_provenance.rebuild",
        "mutation",
        "Per-document provenance of fact-graph aliases was rebuilt from existing claims.",
    ),
    "graph.search": AuditEvent("graph.search", "read", "The node graph was searched by type/attribute filters."),
    "graph.neighbors": AuditEvent("graph.neighbors", "read", "The node graph was traversed from one subject."),
    "graph.claims": AuditEvent("graph.claims", "read", "A node/edge subject's readable evidence was read."),
    "graph.edges": AuditEvent(
        "graph.edges", "read", "The node graph's edges of one relationship type were listed with both endpoints."
    ),
    "graph.aggregate": AuditEvent(
        "graph.aggregate", "read", "An exact number was computed over the node graph, over what the caller can read."
    ),
    "graph.ingest": AuditEvent("graph.ingest", "mutation", "A node-graph producer batch was ingested."),
    "facts.correction.delete": AuditEvent(
        "facts.correction.delete", "mutation", "A fact-graph correction was deleted."
    ),
    "facts.correction.upsert": AuditEvent(
        "facts.correction.upsert", "mutation", "A fact-graph correction was created/updated."
    ),
    "facts.merge": AuditEvent("facts.merge", "mutation", "Two fact-graph nodes were merged."),
    "facts.split": AuditEvent("facts.split", "mutation", "A fact-graph node was split."),
    "facts.stats.rebuild": AuditEvent(
        "facts.stats.rebuild", "mutation", "The fact-graph collection-stats summary was rebuilt."
    ),
    "agent.instructions.bind_artifact": AuditEvent(
        "agent.instructions.bind_artifact",
        "mutation",
        "An agent was set to take its instructions from an artifact.",
    ),
    "agent.instructions.revise": AuditEvent(
        "agent.instructions.revise",
        "mutation",
        "An agent's instructions changed and a new Instruction Revision was recorded.",
    ),
    "agent.instructions.read": AuditEvent(
        "agent.instructions.read",
        "read",
        "Someone read an agent's instruction history or one earlier version of its instructions.",
    ),
    "agent.instructions.restore": AuditEvent(
        "agent.instructions.restore",
        "mutation",
        "An agent's owner restored an earlier version of the agent's instructions as a new revision.",
    ),
    "agent.instructions.unbind_artifact": AuditEvent(
        "agent.instructions.unbind_artifact",
        "mutation",
        "An agent stopped taking its instructions from an artifact.",
    ),
    "agent.voice_settings.update": AuditEvent(
        "agent.voice_settings.update",
        "mutation",
        "An agent's voice-call settings (on/off, voice, language, phone number) were changed.",
    ),
    "agent_prompt.bind": AuditEvent(
        "agent_prompt.bind",
        "mutation",
        "An agent's system prompt was bound to a template-repo file.",
    ),
    "agent_prompt.unbind": AuditEvent(
        "agent_prompt.unbind",
        "mutation",
        "An agent's system-prompt git binding was removed.",
    ),
    "initial_workspace.applied": AuditEvent(
        "initial_workspace.applied", "mutation", "An initial-workspace override was applied to a client."
    ),
    "initial_workspace.delete": AuditEvent(
        "initial_workspace.delete", "mutation", "An initial-workspace override registration was deleted."
    ),
    "initial_workspace.fetch_started": AuditEvent(
        "initial_workspace.fetch_started", "mutation", "An initial-workspace override fetch started."
    ),
    "initial_workspace.register": AuditEvent(
        "initial_workspace.register", "mutation", "An initial-workspace override was registered."
    ),
    "initial_workspace.sync": AuditEvent(
        "initial_workspace.sync", "mutation", "An initial-workspace override was synced."
    ),
    "initial_workspace.sync_failed": AuditEvent(
        "initial_workspace.sync_failed", "mutation", "An initial-workspace override sync failed."
    ),
    "instance_config.update": AuditEvent("instance_config.update", "mutation", "Instance configuration was updated."),
    "memory_domain_suggestion.approve": AuditEvent(
        "memory_domain_suggestion.approve", "mutation", "A memory-domain suggestion was approved."
    ),
    "memory_domain_suggestion.create": AuditEvent(
        "memory_domain_suggestion.create", "mutation", "A memory-domain suggestion was created."
    ),
    "memory_domain_suggestion.reject": AuditEvent(
        "memory_domain_suggestion.reject", "mutation", "A memory-domain suggestion was rejected."
    ),
    "memory_item.set_required": AuditEvent(
        "memory_item.set_required", "mutation", "A corporate-memory item's mandatory flag was toggled."
    ),
    "metrics.prune": AuditEvent(
        "metrics.prune", "mutation", "Admin-triggered pruning of yaml-imported metric definitions."
    ),
    "news_draft_saved": AuditEvent("news_draft_saved", "mutation", "An admin news post draft was saved."),
    "news_published": AuditEvent("news_published", "mutation", "An admin news post was published."),
    "news_unpublished": AuditEvent("news_unpublished", "mutation", "An admin news post was unpublished."),
    "rebuild_registry": AuditEvent("rebuild_registry", "mutation", "The table registry was rebuilt."),
    "register_table": AuditEvent("register_table", "mutation", "A table was registered."),
    "session.upload": AuditEvent("session.upload", "mutation", "A session file was uploaded."),
    "session.upload_refused": AuditEvent(
        "session.upload_refused",
        "mutation",
        "A session upload was refused and not stored because the uploader marked the session private.",
    ),
    "session.private": AuditEvent(
        "session.private",
        "mutation",
        "An analyst marked one of their Claude Code or Codex sessions private, erasing its content.",
    ),
    "session.retract": AuditEvent(
        "session.retract", "mutation", "An analyst removed a session transcript they had uploaded."
    ),
    "slack_share": AuditEvent("slack_share", "mutation", "Content was shared to a Slack channel."),
    "snapshot.create": AuditEvent("snapshot.create", "mutation", "A local snapshot was materialized."),
    "store.submission.approved": AuditEvent(
        "store.submission.approved", "mutation", "A marketplace store submission was approved."
    ),
    "store.submission.blocked_llm": AuditEvent(
        "store.submission.blocked_llm", "mutation", "A store submission was blocked by the LLM content scan."
    ),
    "store.submission.deleted": AuditEvent(
        "store.submission.deleted", "mutation", "A marketplace store submission was deleted."
    ),
    "store.submission.overridden": AuditEvent(
        "store.submission.overridden", "mutation", "A marketplace store submission's verdict was overridden."
    ),
    "store.submission.rescan": AuditEvent(
        "store.submission.rescan", "mutation", "A marketplace store submission was rescanned."
    ),
    "store.submission.retry": AuditEvent(
        "store.submission.retry", "mutation", "A marketplace store submission review was retried."
    ),
    "store.upload.security_blocked": AuditEvent(
        "store.upload.security_blocked", "mutation", "A store upload was blocked by a security check."
    ),
    "sync.trigger": AuditEvent("sync.trigger", "mutation", "A manual sync was triggered."),
    "sync.cancel": AuditEvent("sync.cancel", "mutation", "An admin cancelled a queued or running data sync."),
    "unregister_table": AuditEvent("unregister_table", "mutation", "A table was unregistered."),
    "update_table": AuditEvent("update_table", "mutation", "A table's registration was updated."),
    "usage.prune": AuditEvent("usage.prune", "mutation", "Admin-triggered pruning of usage session data."),
    "usage.reprocess": AuditEvent("usage.reprocess", "mutation", "Admin-triggered reprocessing of session usage."),
    "usage.route_compare": AuditEvent(
        "usage.route_compare",
        "mutation",
        "An admin priced the comparison of one LLM purpose on another model, or started it as a paid run.",
    ),
    "memory.use_judge": AuditEvent(
        "memory.use_judge",
        "mutation",
        "An admin priced the memory use judge over a window of conversations, or started it as a paid run.",
    ),
    "user_display_name_updated": AuditEvent(
        "user_display_name_updated", "mutation", "A user's display name was updated."
    ),
    "user_onboarded": AuditEvent("user_onboarded", "mutation", "A new user completed onboarding."),
    "setup_code_minted": AuditEvent(
        "setup_code_minted",
        "mutation",
        "A signed-in user minted a single-use setup code for the universal setup "
        "prompt on /home (the row records the TTL only, never the code).",
    ),
    # --- entries below appended by later audit-coverage tasks ---
    # Task 2 (F1 — fallback middleware + route-posture ratchet)
    "http.request": AuditEvent(
        "http.request",
        "mutation",
        "Generic fallback row written by AuditFallbackMiddleware for a mutating "
        "request whose handler wrote no audit row of its own.",
    ),
    # Task 7 (F2e — secrets, admin config, distribution channels, ingress)
    "source_connection.document_reader.sweep": AuditEvent(
        "source_connection.document_reader.sweep", "mutation", "The due delegated document reader schedules were checked."
    ),
    "source_connection.document_reader.set": AuditEvent(
        "source_connection.document_reader.set", "mutation", "A delegated document reader credential was set."
    ),
    "source_connection.document_reader.remove": AuditEvent(
        "source_connection.document_reader.remove", "mutation", "A delegated document reader credential and access were removed."
    ),
    "source_connection.document_reader.refresh": AuditEvent(
        "source_connection.document_reader.refresh", "mutation", "A document reader refresh was queued."
    ),
    "source_connection.document_reader.status": AuditEvent(
        "source_connection.document_reader.status", "read", "A document reader credential status was inspected."
    ),
    "source_connection.create": AuditEvent(
        "source_connection.create", "mutation", "A named data-source connection was created."
    ),
    "source_connection.update": AuditEvent(
        "source_connection.update", "mutation", "A named data-source connection was updated."
    ),
    "source_connection.delete": AuditEvent(
        "source_connection.delete", "mutation", "A named data-source connection was deleted."
    ),
    "source_connection.test": AuditEvent(
        "source_connection.test", "mutation", "A named data-source connection's connectivity was tested."
    ),
    "source_connection.secret.set": AuditEvent(
        "source_connection.secret.set", "mutation", "A source connection's vault-stored token was set/rotated."
    ),
    "source_connection.secret.clear": AuditEvent(
        "source_connection.secret.clear", "mutation", "A source connection's vault-stored token was cleared."
    ),
    "mcp_user_secret.set": AuditEvent(
        "mcp_user_secret.set", "mutation", "An analyst's own per-user MCP source credential was set/rotated."
    ),
    "mcp_user_secret.clear": AuditEvent(
        "mcp_user_secret.clear", "mutation", "An analyst's own per-user MCP source credential was cleared."
    ),
    "mcp_user_secret.test": AuditEvent(
        "mcp_user_secret.test", "mutation", "An analyst's own per-user MCP source credential was test-connected."
    ),
    "mcp_user_secret.read": AuditEvent(
        "mcp_user_secret.read", "read", "An analyst read their own per-user MCP source credential status."
    ),
    "agent.credential.set": AuditEvent(
        "agent.credential.set",
        "mutation",
        "An agent owner stored or rotated a credential the agent holds in its own right (binding named, value never).",
    ),
    "agent.credential.delete": AuditEvent(
        "agent.credential.delete",
        "mutation",
        "An agent owner removed one of the agent's own credentials.",
    ),
    "agent.credential.read": AuditEvent(
        "agent.credential.read",
        "read",
        "An agent's credential bindings were listed (metadata only — values are never returned).",
    ),
    "agent.git.fetch": AuditEvent(
        "agent.git.fetch",
        "read",
        "An agent fetched from a git host through the git broker under its own credential (or was refused).",
    ),
    "agent.git.push": AuditEvent(
        "agent.git.push",
        "mutation",
        "An agent pushed to a git host through the git broker under its own credential (or was refused).",
    ),
    "datasource.secret.set": AuditEvent(
        "datasource.secret.set", "mutation", "A server-wide datasource vault secret was set/rotated."
    ),
    "datasource.secret.clear": AuditEvent(
        "datasource.secret.clear", "mutation", "A server-wide datasource vault secret was cleared."
    ),
    "datasource.secret.read": AuditEvent(
        "datasource.secret.read", "read", "The server-wide datasource secrets' presence/source status was read."
    ),
    "slack.secret.set": AuditEvent(
        "slack.secret.set", "mutation", "A server-wide Slack bot vault secret was set/rotated."
    ),
    "slack.secret.clear": AuditEvent(
        "slack.secret.clear", "mutation", "A server-wide Slack bot vault secret was cleared."
    ),
    "slack.secret.read": AuditEvent(
        "slack.secret.read", "read", "The server-wide Slack bot secrets' presence/source status was read."
    ),
    "knowledge_import.connect_start": AuditEvent(
        "knowledge_import.connect_start", "mutation", "An admin started connecting Confluence to a knowledge import."
    ),
    "knowledge_import.connect": AuditEvent(
        "knowledge_import.connect", "auth", "An admin connected Confluence to a knowledge import (OAuth or API token)."
    ),
    "knowledge_import.connect_refused": AuditEvent(
        "knowledge_import.connect_refused",
        "auth",
        "A Confluence connection was refused: the consent was denied, the site is not the allowed one, or the "
        "request did not match the admin session that started it.",
    ),
    "knowledge_import.close": AuditEvent(
        "knowledge_import.close", "mutation", "A knowledge import was closed and its Confluence credentials wiped."
    ),
    "knowledge_import.reconnect_required": AuditEvent(
        "knowledge_import.reconnect_required",
        "system",
        "Atlassian refused a knowledge import's refresh token; its credentials were wiped and it waits for a reconnect.",
    ),
    "knowledge_import.read": AuditEvent("knowledge_import.read", "read", "A knowledge import's state was read."),
    "knowledge_import.inventory_start": AuditEvent(
        "knowledge_import.inventory_start", "mutation", "An admin started or resumed a read-only Confluence inventory."
    ),
    "knowledge_import.inventory_cancel": AuditEvent(
        "knowledge_import.inventory_cancel", "mutation", "An admin asked a running Confluence inventory to stop."
    ),
    "knowledge_import.inventory_finish": AuditEvent(
        "knowledge_import.inventory_finish",
        "system",
        "A Confluence inventory ended: it finished, was cancelled, failed or lost its worker.",
    ),
    "knowledge_import.plan_start": AuditEvent(
        "knowledge_import.plan_start",
        "mutation",
        "An admin asked for the plan of one Confluence Space import to be read and previewed, writing no artifact.",
    ),
    "knowledge_import.run_start": AuditEvent(
        "knowledge_import.run_start", "mutation", "An admin started importing one Confluence Space into Artifacts."
    ),
    "knowledge_import.run_cancel": AuditEvent(
        "knowledge_import.run_cancel", "mutation", "An admin asked a running Confluence Space import to stop."
    ),
    "knowledge_import.run_finish": AuditEvent(
        "knowledge_import.run_finish",
        "system",
        "A Confluence Space import ended: done, failed or cancelled, with the number of artifacts it handled.",
    ),
    "knowledge_import.verify_start": AuditEvent(
        "knowledge_import.verify_start",
        "mutation",
        "An admin started checking one imported Confluence Space against Confluence, writing no artifact.",
    ),
    "knowledge_import.verify_finish": AuditEvent(
        "knowledge_import.verify_finish",
        "system",
        "A check of an imported Confluence Space ended, with its verdict when it finished.",
    ),
    "knowledge_import.evidence_read": AuditEvent(
        "knowledge_import.evidence_read",
        "read",
        "The full evidence of a check of an imported Confluence Space was downloaded.",
    ),
    "knowledge_import.secret.set": AuditEvent(
        "knowledge_import.secret.set", "mutation", "The Confluence OAuth client secret was set or rotated."
    ),
    "knowledge_import.secret.clear": AuditEvent(
        "knowledge_import.secret.clear", "mutation", "The Confluence OAuth client secret was cleared."
    ),
    "knowledge_import.secret.read": AuditEvent(
        "knowledge_import.secret.read", "read", "Whether the Confluence OAuth client secret is set was read."
    ),
    "wallet.key.set": AuditEvent("wallet.key.set", "mutation", "The Agent Wallet operating key was set or rotated."),
    "wallet.key.delete": AuditEvent(
        "wallet.key.delete", "mutation", "The Agent Wallet operating key was deleted and its wallet retired."
    ),
    "wallet.rpc.set": AuditEvent("wallet.rpc.set", "mutation", "The Agent Wallet chain RPC URL was set."),
    "wallet.secrets.read": AuditEvent(
        "wallet.secrets.read", "read", "The Agent Wallet key and RPC URL presence status was read."
    ),
    "wallet.catalog.read": AuditEvent(
        "wallet.catalog.read", "read", "The freshness of the x402 discovery catalog copy was read."
    ),
    "wallet.catalog.refresh": AuditEvent(
        "wallet.catalog.refresh", "mutation", "A refresh of the x402 discovery catalog copy was queued."
    ),
    "wallet.allowance.set": AuditEvent(
        "wallet.allowance.set", "mutation", "A user's Agent Wallet Spending Allowance was set or changed."
    ),
    "wallet.allowance.freeze": AuditEvent(
        "wallet.allowance.freeze",
        "mutation",
        "A person's Agent Wallet Spending Allowance was frozen or unfrozen, its limits unchanged.",
    ),
    "wallet.allowance.read": AuditEvent(
        "wallet.allowance.read", "read", "The Agent Wallet Spending Allowances were listed."
    ),
    "wallet.mandate.create": AuditEvent(
        "wallet.mandate.create", "mutation", "A Spending Mandate was created for an agent."
    ),
    "wallet.mandate.read": AuditEvent(
        "wallet.mandate.read", "read", "Spending Mandates were listed, or one was read with its usage."
    ),
    "wallet.mandate.updated": AuditEvent(
        "wallet.mandate.updated",
        "mutation",
        "A Spending Mandate's task, amount, cap, expiry or allowed spenders were edited.",
    ),
    "wallet.mandate.revoke": AuditEvent("wallet.mandate.revoke", "mutation", "A Spending Mandate was revoked."),
    "wallet.overview.read": AuditEvent(
        "wallet.overview.read", "read", "The Agent Wallet overview (balance, outstanding and settled spend) was read."
    ),
    "wallet.purchases.read": AuditEvent(
        "wallet.purchases.read", "read", "The Wallet Purchases list or CSV export was read."
    ),
    "wallet.purchase.read": AuditEvent("wallet.purchase.read", "read", "One Wallet Purchase record was read."),
    "wallet.reconciliation.read": AuditEvent(
        "wallet.reconciliation.read", "read", "The Agent Wallet reconciliation for a period was read."
    ),
    "wallet.ledger.read": AuditEvent(
        "wallet.ledger.read", "read", "The Agent Wallet ledger entries or their CSV export were read."
    ),
    "wallet.exposure.read": AuditEvent(
        "wallet.exposure.read", "read", "The Remaining Exposure of a wallet, person, mandate or Merchant was read."
    ),
    "wallet.mandates.finance.read": AuditEvent(
        "wallet.mandates.finance.read", "read", "Spending Mandates were listed with their usage and effective limits."
    ),
    "wallet.people.read": AuditEvent(
        "wallet.people.read", "read", "The people directory was searched to assign a Spending Allowance."
    ),
    "wallet.person.read": AuditEvent(
        "wallet.person.read", "read", "One person was looked up by id for an Agent Wallet person page."
    ),
    "wallet.funding_users.read": AuditEvent(
        "wallet.funding_users.read", "read", "Funding Users were searched to filter Agent Wallet records."
    ),
    "wallet.merchant.read": AuditEvent(
        "wallet.merchant.read", "read", "The Agent Wallet Merchants were listed, or one Merchant was read."
    ),
    "wallet.notices.read": AuditEvent("wallet.notices.read", "read", "The Agent Wallet notices were listed."),
    "wallet.notice.read": AuditEvent(
        "wallet.notice.read", "read", "One Agent Wallet notice was read with its workflow state."
    ),
    "wallet.notice.acknowledge": AuditEvent(
        "wallet.notice.acknowledge", "mutation", "An Agent Wallet notice was acknowledged."
    ),
    "wallet.notice.resolve": AuditEvent(
        "wallet.notice.resolve", "mutation", "An Agent Wallet notice was resolved with a note."
    ),
    "wallet.notice.auto_resolve": AuditEvent(
        "wallet.notice.auto_resolve",
        "mutation",
        "Agnes resolved an Agent Wallet notice itself because the condition it reported recovered.",
    ),
    "wallet.notice_settings.read": AuditEvent(
        "wallet.notice_settings.read",
        "read",
        "A person read their own Agent Wallet email preference and hidden notice kinds.",
    ),
    "wallet.notice_settings.update": AuditEvent(
        "wallet.notice_settings.update",
        "mutation",
        "A person changed their own Agent Wallet email preference or the notice kinds they hide.",
    ),
    "wallet.trend.read": AuditEvent(
        "wallet.trend.read", "read", "The Agent Wallet daily spend trend for a period was read."
    ),
    "wallet.top.read": AuditEvent(
        "wallet.top.read", "read", "The Merchants, Funding Users or agents with the most spend were read."
    ),
    "wallet.agents.read": AuditEvent(
        "wallet.agents.read", "read", "The agents that spent or hold a Spending Mandate were searched."
    ),
    "wallet.merchant.update": AuditEvent(
        "wallet.merchant.update", "mutation", "A Merchant was blocked, promoted or reset."
    ),
    "wallet.freeze": AuditEvent("wallet.freeze", "mutation", "The Agent Wallet was frozen."),
    "wallet.access.generic_mutation_refused": AuditEvent(
        "wallet.access.generic_mutation_refused",
        "system",
        "A generic MCP source, tool, grant or credential change on a Purchased Access source was refused.",
    ),
    "wallet.unfreeze": AuditEvent("wallet.unfreeze", "mutation", "The Agent Wallet was unfrozen."),
    "wallet.scan.resume": AuditEvent(
        "wallet.scan.resume", "mutation", "Halted Agent Wallet reconciliation was resumed after a chain check."
    ),
    "wallet.access.buy": AuditEvent(
        "wallet.access.buy", "mutation", "An agent bought, renewed or was refused a Purchased Access."
    ),
    "wallet.access.read": AuditEvent("wallet.access.read", "read", "Purchased Accesses were listed or one was read."),
    "wallet.access.share": AuditEvent(
        "wallet.access.share", "mutation", "A manager changed, or was refused changing, who may use a Purchased Access."
    ),
    "wallet.access.usage.read": AuditEvent(
        "wallet.access.usage.read", "read", "The Access Usage of a Purchased Access was read."
    ),
    "wallet.access.call": AuditEvent(
        "wallet.access.call", "mutation", "A tool of a Purchased Access was called, or the call was refused."
    ),
    "wallet.access.finance.read": AuditEvent(
        "wallet.access.finance.read", "read", "Finance listed every Purchased Access or read their Access Usage."
    ),
    "wallet.access.revoke": AuditEvent(
        "wallet.access.revoke", "mutation", "Finance revoked a Purchased Access for good."
    ),
    "wallet.access.narrow": AuditEvent(
        "wallet.access.narrow", "mutation", "Finance narrowed and locked, or was refused narrowing, a Purchased Access."
    ),
    "wallet.access.unlock": AuditEvent(
        "wallet.access.unlock", "mutation", "Finance lifted the sharing lock of a Purchased Access."
    ),
    "wallet.access.reprovision": AuditEvent(
        "wallet.access.reprovision",
        "mutation",
        "Finance re-ran, or was refused re-running, provisioning of a Purchased Access.",
    ),
    "wallet.access.test": AuditEvent(
        "wallet.access.test", "mutation", "Finance made a test call to a tool of a Purchased Access."
    ),
    "wallet.purchase": AuditEvent(
        "wallet.purchase", "mutation", "An agent made or was refused a Wallet Purchase under a Spending Mandate."
    ),
    "wallet.quote": AuditEvent(
        "wallet.quote", "read", "An agent asked a Merchant for its x402 price without paying (a quote)."
    ),
    "wallet.funding.read": AuditEvent(
        "wallet.funding.read", "read", "A person read whose Spending Mandate pays for their runs of an agent."
    ),
    "wallet.status.read": AuditEvent(
        "wallet.status.read", "read", "An agent read its Spending Mandate balance and recent Wallet Purchases."
    ),
    "wallet.history.read": AuditEvent(
        "wallet.history.read",
        "read",
        "A person's own Wallet Purchase history was read, by them or by their chat agent.",
    ),
    "wallet.discover.read": AuditEvent(
        "wallet.discover.read",
        "read",
        "Someone searched the x402 discovery catalog for services the Agent Wallet can pay.",
    ),
    "jira.secret.set": AuditEvent(
        "jira.secret.set", "mutation", "A Jira connector secret was set/rotated in the vault."
    ),
    "jira.secret.clear": AuditEvent(
        "jira.secret.clear", "mutation", "A Jira connector secret was cleared from the vault."
    ),
    "jira.secret.read": AuditEvent(
        "jira.secret.read", "read", "The Jira connector's secret and setting sources were read."
    ),
    "support.secret.set": AuditEvent(
        "support.secret.set", "mutation", "A support-mirror shared secret was set/rotated in the vault."
    ),
    "support.secret.clear": AuditEvent(
        "support.secret.clear", "mutation", "A support-mirror shared secret was cleared from the vault."
    ),
    "support.secret.read": AuditEvent(
        "support.secret.read", "read", "The support-mirror secrets' presence/source status was read."
    ),
    "voice.secret.set": AuditEvent(
        "voice.secret.set",
        "mutation",
        "A voice-call secret (Gemini API key or Twilio credential) was set/rotated in the vault.",
    ),
    "voice.secret.clear": AuditEvent(
        "voice.secret.clear",
        "mutation",
        "A voice-call secret (Gemini API key or Twilio credential) was cleared from the vault.",
    ),
    "voice.secret.read": AuditEvent("voice.secret.read", "read", "The voice-call secrets' presence status was read."),
    "teams.secret.set": AuditEvent(
        "teams.secret.set", "mutation", "The Microsoft Teams app password was set/rotated in the vault."
    ),
    "teams.secret.clear": AuditEvent(
        "teams.secret.clear", "mutation", "The Microsoft Teams app password was cleared from the vault."
    ),
    "teams.secret.read": AuditEvent(
        "teams.secret.read", "read", "The Microsoft Teams bot secrets' presence and settings status was read."
    ),
    "google_chat.secret.set": AuditEvent(
        "google_chat.secret.set", "mutation", "The Google Chat app's service account key was set/rotated in the vault."
    ),
    "google_chat.secret.clear": AuditEvent(
        "google_chat.secret.clear", "mutation", "The Google Chat app's service account key was cleared from the vault."
    ),
    "google_chat.secret.read": AuditEvent(
        "google_chat.secret.read", "read", "The Google Chat notifications' key presence and status was read."
    ),
    "google_chat.binding.clear": AuditEvent(
        "google_chat.binding.clear",
        "mutation",
        "An admin made Agnes forget one person's Google Chat binding, so the next message looks them up again.",
    ),
    "google_chat.test": AuditEvent(
        "google_chat.test",
        "mutation",
        "An admin sent themselves a Google Chat test message; params carry the outcome and its reason.",
    ),
    "search.api_key.set": AuditEvent(
        "search.api_key.set", "mutation", "The API key sent to the search models was set/rotated in the vault."
    ),
    "search.api_key.clear": AuditEvent(
        "search.api_key.clear", "mutation", "The API key sent to the search models was cleared from the vault."
    ),
    "search.api_key.read": AuditEvent(
        "search.api_key.read", "read", "Whether the search models' API key is stored was read."
    ),
    "push.secret.set": AuditEvent(
        "push.secret.set", "mutation", "An APNs signing key for push notifications was set/rotated in the vault."
    ),
    "push.secret.clear": AuditEvent(
        "push.secret.clear", "mutation", "An APNs signing key for push notifications was cleared from the vault."
    ),
    "push.secret.read": AuditEvent(
        "push.secret.read", "read", "The presence status of the APNs signing keys was read."
    ),
    "push.device.register": AuditEvent(
        "push.device.register",
        "mutation",
        "A user registered an iPhone for push notifications, or a device token moved to a different account.",
    ),
    "push.device.remove": AuditEvent(
        "push.device.remove", "mutation", "A user removed one of their push notification devices."
    ),
    "push.delivery.open": AuditEvent(
        "push.delivery.open", "mutation", "A user opened a push notification on their registered device."
    ),
    "chat.cards_report.read": AuditEvent(
        "chat.cards_report.read",
        "read",
        "An admin read how chat approvals and questions are answered: counts, times and answering clients.",
    ),
    "phone.enrolment.start": AuditEvent(
        "phone.enrolment.start",
        "mutation",
        "A user asked to register a phone number; a verification call was placed to it.",
    ),
    "phone.enrolment.verify": AuditEvent(
        "phone.enrolment.verify",
        "mutation",
        "A user entered the code from a verification call to register a phone number.",
    ),
    "phone.number.delete": AuditEvent(
        "phone.number.delete", "mutation", "A user removed one of their registered phone numbers."
    ),
    "phone.number.read": AuditEvent("phone.number.read", "read", "A user listed their registered phone numbers."),
    "user.language.update": AuditEvent(
        "user.language.update",
        "mutation",
        "A user set or cleared their preferred language for phone-number verification and voice calls.",
    ),
    "user.artifact_comment_emails.update": AuditEvent(
        "user.artifact_comment_emails.update",
        "mutation",
        "A user chose which artifact comments email them: all, mentions only or none.",
    ),
    "user.google_chat_notifications.update": AuditEvent(
        "user.google_chat_notifications.update",
        "mutation",
        "A user turned Google Chat direct messages from Agnes on or off.",
    ),
    "user.artifact_live_cursors.update": AuditEvent(
        "user.artifact_live_cursors.update",
        "mutation",
        "A reader chose whether other readers of an artifact see their cursor and name: visible or hidden.",
    ),
    "user.approval_level.update": AuditEvent(
        "user.approval_level.update",
        "mutation",
        "A user chose how much their agents may do without asking: always ask, everything except critical or "
        "everything.",
    ),
    "critical_action.refused": AuditEvent(
        "critical_action.refused",
        "mutation",
        "An agent or sandbox credential tried to share with everyone or make an artifact public without the "
        "person's OK on an approval card; the server refused it.",
    ),
    "user.approval_level.agent_update": AuditEvent(
        "user.approval_level.agent_update",
        "mutation",
        "A user set or cleared their own approval level for one agent.",
    ),
    "phone.call.report": AuditEvent(
        "phone.call.report",
        "mutation",
        "A user reported a phone call to an agent they did not make; its chat session was deleted.",
    ),
    "voice.call.admit": AuditEvent(
        "voice.call.admit",
        "mutation",
        "A voice call to an agent was admitted and given its minute allowance.",
    ),
    "voice.call.reject": AuditEvent(
        "voice.call.reject",
        "mutation",
        "A voice call to an agent was refused before it started (configuration, access, or line busy).",
    ),
    "voice.call.end": AuditEvent(
        "voice.call.end",
        "mutation",
        "A voice call reached its terminal state (ended or failed) and its minutes were counted.",
    ),
    "voice.call.ticket": AuditEvent(
        "voice.call.ticket",
        "mutation",
        "A browser call to an agent was admitted and a one-shot ticket for its audio WebSocket was issued.",
    ),
    "voice.twilio.incoming": AuditEvent(
        "voice.twilio.incoming",
        "mutation",
        "Twilio delivered a phone call to an agent's number; the calling number and the outcome were recorded.",
    ),
    "voice.twilio.status": AuditEvent(
        "voice.twilio.status",
        "mutation",
        "Twilio reported a phone call's status change; a finished call was closed and its minutes recorded.",
    ),
    "voice.twilio.opening": AuditEvent(
        "voice.twilio.opening",
        "mutation",
        "A workflow phone call was answered; what the callee first said was passed on and the call was connected.",
    ),
    "voice.twilio.extension": AuditEvent(
        "voice.twilio.extension",
        "mutation",
        "A caller typed an agent extension on the switchboard; the routing outcome was recorded, never the digits.",
    ),
    "voice.twilio.pin": AuditEvent(
        "voice.twilio.pin",
        "mutation",
        "A caller answered the phone PIN prompt of a PIN-protected agent; the outcome was recorded, never the PIN.",
    ),
    "voice.outbound.place": AuditEvent(
        "voice.outbound.place",
        "mutation",
        "A workflow phone call was placed through Twilio, or its placement ended with an unknown outcome.",
    ),
    "voice.outbound.outcome": AuditEvent(
        "voice.outbound.outcome",
        "mutation",
        "The result of a workflow phone call was recorded: its outcome and whether processing or placement was uncertain.",
    ),
    "voice.outbound.cancel": AuditEvent(
        "voice.outbound.cancel",
        "mutation",
        "A workflow phone call was cancelled with its workflow run and hung up.",
    ),
    "voice.outbound.quarantine": AuditEvent(
        "voice.outbound.quarantine",
        "system",
        "A Twilio status callback that matched no workflow phone call was refused; only its call SID and status were kept.",
    ),
    "phone.pin.set": AuditEvent(
        "phone.pin.set", "mutation", "A user set or changed their personal phone PIN, which also lifts a lock."
    ),
    "phone.pin.clear": AuditEvent("phone.pin.clear", "mutation", "A user removed their personal phone PIN."),
    "phone.pin.read": AuditEvent("phone.pin.read", "read", "A user read whether they have a personal phone PIN."),
    "phone.pin.locked": AuditEvent(
        "phone.pin.locked",
        "mutation",
        "Too many wrong phone PINs in a day locked a user's phone access to PIN-protected agents.",
    ),
    "voice.call.current_read": AuditEvent(
        "voice.call.current_read",
        "read",
        "A user read their own active voice call.",
    ),
    "server_config.read": AuditEvent(
        "server_config.read", "read", "The admin server-config editor's current instance.yaml view was read."
    ),
    "instance.configure": AuditEvent(
        "instance.configure",
        "mutation",
        "POST /api/admin/configure wrote data-source/instance settings to instance.yaml.",
    ),
    "script.deploy": AuditEvent("script.deploy", "mutation", "An admin-authored server script was deployed."),
    "script.run": AuditEvent("script.run", "mutation", "An admin-authored server script was run (ad-hoc or deployed)."),
    "script.delete": AuditEvent("script.delete", "mutation", "A deployed server script was undeployed."),
    "marketplace.bundle_download": AuditEvent(
        "marketplace.bundle_download",
        "read",
        "The aggregated marketplace zip (or a single-plugin repackage) was downloaded.",
    ),
    "marketplace.skill.read": AuditEvent(
        "marketplace.skill.read", "read", "One marketplace skill's full instructions were read."
    ),
    "marketplace.git_fetch": AuditEvent(
        "marketplace.git_fetch", "read", "The per-user marketplace bare repo was fetched over git smart-HTTP."
    ),
    "marketplace.git_push": AuditEvent(
        "marketplace.git_push", "mutation", "A push was attempted against the per-user marketplace bare repo."
    ),
    "store.bundle_download": AuditEvent(
        "store.bundle_download", "read", "A ZIP export of Store entities was downloaded."
    ),
    "memory.bundle_download": AuditEvent(
        "memory.bundle_download", "read", "A token-budgeted (or per-domain markdown) corporate-memory bundle was read."
    ),
    "webhook.jira_received": AuditEvent(
        "webhook.jira_received", "system", "A Jira webhook event passed signature verification."
    ),
    "webhook.jira_rejected": AuditEvent(
        "webhook.jira_rejected", "system", "A Jira webhook event was rejected (bad/missing signature)."
    ),
    "artifact.upload": AuditEvent(
        "artifact.upload", "mutation", "A user artifact (HTML report, chart, ...) was uploaded."
    ),
    "local_md.upload": AuditEvent(
        "local_md.upload", "mutation", "A CLAUDE.local.md was uploaded for corporate-memory processing."
    ),
    "sync.pull_confirmed": AuditEvent(
        "sync.pull_confirmed", "mutation", "The CLI reported completion of an `agnes pull`."
    ),
    "sync.settings_update": AuditEvent(
        "sync.settings_update", "mutation", "A user's dataset sync settings were updated."
    ),
    "sync.subscriptions_update": AuditEvent(
        "sync.subscriptions_update", "mutation", "A user's per-table subscription settings were updated."
    ),
    # Task 5 (F2c — MCP surface: tool calls, passthrough, per-table, facts)
    "mcp.tool_call": AuditEvent("mcp.tool_call", "read", "An MCP tool was invoked (SSE or Streamable-HTTP transport)."),
    "mcp.passthrough_call": AuditEvent(
        "mcp.passthrough_call", "read", "A passthrough MCP tool call was forwarded to its upstream source."
    ),
    "agent.exchange.ask": AuditEvent(
        "agent.exchange.ask",
        "mutation",
        "A person's agent asked another person's agent a question in their Agent Channel.",
    ),
    "agent.exchange.propose": AuditEvent(
        "agent.exchange.propose",
        "mutation",
        "An answering agent proposed a reply to another person's agent and asked its owner to approve it.",
    ),
    "agent.exchange.send": AuditEvent(
        "agent.exchange.send",
        "mutation",
        "An answering agent replied to another person's agent by itself, because its owner asked to be involved only when needed.",
    ),
    "agent.exchange.approve": AuditEvent(
        "agent.exchange.approve",
        "mutation",
        "An agent's owner approved a proposed reply, which was posted into the Agent Channel thread.",
    ),
    "agent.exchange.decline": AuditEvent(
        "agent.exchange.decline",
        "mutation",
        "An agent's owner declined to share a proposed reply with another person's agent.",
    ),
    "agent.exchange.answer": AuditEvent(
        "agent.exchange.answer",
        "mutation",
        "An agent's owner answered a proposed reply to another person's agent by its exchange id: ok, no or guidance.",
    ),
    "agent.exchange.answered_in_person": AuditEvent(
        "agent.exchange.answered_in_person",
        "mutation",
        "An agent's owner answered another person's agent in the Agent Channel thread themselves.",
    ),
    "agent.exchange.withdraw": AuditEvent(
        "agent.exchange.withdraw",
        "mutation",
        "A person or their agent withdrew a question to another person's agent that was still waiting for an answer.",
    ),
    "agent.colleagues.find": AuditEvent(
        "agent.colleagues.find",
        "read",
        "Someone looked colleagues up by name or email to ask their agent.",
    ),
    "agent.exchange.policy_set": AuditEvent(
        "agent.exchange.policy_set",
        "mutation",
        "A person changed whether and on which terms other people's agents may ask their agent.",
    ),
    "agent.thread.wait": AuditEvent(
        "agent.thread.wait",
        "mutation",
        "A running unattended agent paused its task until someone writes in a channel thread or a later time.",
    ),
    "agent.handoff.start": AuditEvent(
        "agent.handoff.start",
        "mutation",
        "An agent handed work to another agent of the same owner to do in the background.",
    ),
    "agent.handoff.deliver": AuditEvent(
        "agent.handoff.deliver",
        "system",
        "Work one agent handed to another agent of the same owner finished, and the result went back to the first.",
    ),
    "agent.handoff.allow": AuditEvent(
        "agent.handoff.allow",
        "mutation",
        "A person allowed one agent to hand work to another agent they use, once for that pair of agents.",
    ),
    "agent.handoff.deny": AuditEvent(
        "agent.handoff.deny",
        "mutation",
        "A person refused a handoff from one agent to another that waited for their permission.",
    ),
    "agent.handoff.stop": AuditEvent(
        "agent.handoff.stop",
        "mutation",
        "A person stopped a whole chain of work agents had handed to one another.",
    ),
    "agent.handoff.permission.allow": AuditEvent(
        "agent.handoff.permission.allow",
        "mutation",
        "A person allowed, ahead of time, one agent to hand work to another of the same owner.",
    ),
    "agent.handoff.permission.revoke": AuditEvent(
        "agent.handoff.permission.revoke",
        "mutation",
        "A person took back their permission for one agent to hand work to another.",
    ),
    "broker_exchange_answer_write_rejected": AuditEvent(
        "broker_exchange_answer_write_rejected",
        "system",
        "The broker refused a write from a run that prepares an answer for another person's agent.",
    ),
    "broker_outside_text_write_rejected": AuditEvent(
        "broker_outside_text_write_rejected",
        "system",
        "The broker refused a write from a run started by text from outside Agnes (a webhook or an artifact watch).",
    ),
    "broker_action_mode_path_rejected": AuditEvent(
        "broker_action_mode_path_rejected",
        "system",
        "A sandbox in action mode asked the broker for a path outside the MCP passthrough tools and was refused.",
    ),
    "broker_workflow_step_rejected": AuditEvent(
        "broker_workflow_step_rejected",
        "system",
        "A workflow agent step asked the broker for a leg its step does not allow, or after its step had ended, and was refused.",
    ),
    "mcp.passthrough_denied": AuditEvent(
        "mcp.passthrough_denied", "system", "A passthrough MCP tool call was denied by grant/mutating/rate-limit gate."
    ),
    "query.table_scoped": AuditEvent(
        "query.table_scoped", "read", "A per-table outbound MCP tool query ran (POST /api/mcp/query-table/{id})."
    ),
    "facts.search": AuditEvent("facts.search", "read", "The fact graph was searched by type/attribute filters."),
    "facts.neighbors": AuditEvent("facts.neighbors", "read", "The fact graph was traversed from one subject."),
    "facts.claims": AuditEvent("facts.claims", "read", "A fact/edge subject's readable evidence was read."),
    "facts.edges": AuditEvent(
        "facts.edges", "read", "The fact graph's edges of one relationship type were listed with both endpoints."
    ),
    "facts.ingest": AuditEvent("facts.ingest", "mutation", "A fact-graph producer batch was ingested."),
    # Task 6 (F2d — messaging surfaces: Telegram, Slack inbound, chat lifecycle)
    "telegram.bind": AuditEvent("telegram.bind", "auth", "A Telegram account was linked to an Agnes user."),
    "telegram.message": AuditEvent(
        "telegram.message", "read", "The Telegram bot received and processed a message from a linked user."
    ),
    "telegram.script_run": AuditEvent(
        "telegram.script_run",
        "mutation",
        "A Telegram button press ran a user notification script via the sudo path.",
    ),
    "slack.message": AuditEvent(
        "slack.message", "read", "The Slack bot accepted an inbound DM or channel mention from a bound user."
    ),
    "teams.message": AuditEvent(
        "teams.message", "read", "The Teams bot accepted an inbound personal chat message from a linked user."
    ),
    "slack.command": AuditEvent("slack.command", "mutation", "A Slack slash command was dispatched."),
    "chat.session.create": AuditEvent("chat.session.create", "mutation", "A chat session was created."),
    "chat.session.open_in_full_chat": AuditEvent(
        "chat.session.open_in_full_chat",
        "mutation",
        "An artifact companion conversation was copied, whole, into a new full-policy chat session.",
    ),
    "chat.session.delete": AuditEvent("chat.session.delete", "mutation", "A chat session was permanently deleted."),
    "chat.session.archive": AuditEvent("chat.session.archive", "mutation", "A chat session was archived or restored."),
    "chat.session.prepare": AuditEvent(
        "chat.session.prepare", "mutation", "A chat session's sandbox was pre-warmed before a turn."
    ),
    "chat.session.without_plugins": AuditEvent(
        "chat.session.without_plugins",
        "mutation",
        "A chat session whose plugins could not be checked was set to continue without plugins.",
    ),
    "chat.session.ticket": AuditEvent(
        "chat.session.ticket", "mutation", "A fresh WebSocket ticket was issued for an existing chat session."
    ),
    "chat.turn.cancel": AuditEvent(
        "chat.turn.cancel", "mutation", "A user asked for specific turns of a chat session to be stopped."
    ),
    "chat.status.ticket": AuditEvent(
        "chat.status.ticket", "mutation", "A WebSocket ticket was issued for a user's own session status stream."
    ),
    "chat.user_message": AuditEvent(
        "chat.user_message", "read", "A user message reached the chat manager's delivery ingress."
    ),
    "chat.copresence.invite": AuditEvent(
        "chat.copresence.invite", "mutation", "A co-presence chat session was created via invite."
    ),
    "chat.copresence.join": AuditEvent(
        "chat.copresence.join", "mutation", "A live participant obtained a co-presence join ticket."
    ),
    "chat.copresence.leave": AuditEvent(
        "chat.copresence.leave", "mutation", "A participant left a co-presence chat session."
    ),
    # Task 4 (F2b — agent invocation + worker/job execution + silent scheduler jobs)
    "agent.paused": AuditEvent(
        "agent.paused",
        "mutation",
        "An agent was paused by its owner or an admin: it starts no schedule, run or chat turn until resumed.",
    ),
    "agent.resumed": AuditEvent("agent.resumed", "mutation", "A paused agent was resumed by its owner or an admin."),
    "agent.task.continue": AuditEvent(
        "agent.task.continue",
        "mutation",
        "A running unattended agent opened or continued the task for one subject, or was told another run holds it.",
    ),
    "agent.task.cancel": AuditEvent(
        "agent.task.cancel", "mutation", "An agent's owner or an admin cancelled an agent task and stopped its run."
    ),
    "agent.task.retry": AuditEvent(
        "agent.task.retry", "mutation", "An agent's owner queued a failed agent task again with its failures reset."
    ),
    "agent.question.ask": AuditEvent(
        "agent.question.ask",
        "mutation",
        "A running unattended agent asked one of its contacts a question about a task and went to wait for the answer.",
    ),
    "agent.flag.raised": AuditEvent(
        "agent.flag.raised",
        "mutation",
        "A running agent raised, updated or reopened an Agent flag for its owner, a person in a group it is shared "
        "with, or such a group. Params carry the flag id, its kind, the outcome and how many people it reached, "
        "never its text.",
    ),
    "agent.flag.resolved": AuditEvent(
        "agent.flag.resolved",
        "mutation",
        "A running agent resolved an Agent flag it had raised. Params carry the flag id and the outcome, never "
        "the resolution text.",
    ),
    "agent.flag.dismissed": AuditEvent(
        "agent.flag.dismissed",
        "mutation",
        "A person set aside an Agent flag that reached them. Params carry the agent id and the person's one-line "
        "reason, the record a reviewer needs for why it was set aside.",
    ),
    "agent.flag.undismissed": AuditEvent(
        "agent.flag.undismissed",
        "mutation",
        "A person took back their own dismissal of an Agent flag, so it is open again for everyone it reached.",
    ),
    "agent.task.wait": AuditEvent(
        "agent.task.wait",
        "mutation",
        "A running unattended agent paused its task until a later time, left itself a note and ended the run.",
    ),
    "agent.self_setup.update": AuditEvent(
        "agent.self_setup.update",
        "mutation",
        "An agent changed its own setup (instructions, tone, priorities or schedules) from its owner's conversation.",
    ),
    "agent.settings_change.apply": AuditEvent(
        "agent.settings_change.apply",
        "mutation",
        "A person changed an agent's settings in a live chat; the change was applied at once and can be undone.",
    ),
    "agent.settings_change.propose": AuditEvent(
        "agent.settings_change.propose",
        "mutation",
        "An agent proposed a change to an agent's settings outside its owner's live turn; nothing changed yet.",
    ),
    "agent.settings_change.confirm": AuditEvent(
        "agent.settings_change.confirm", "mutation", "An agent's owner applied a proposed settings change."
    ),
    "agent.settings_change.decline": AuditEvent(
        "agent.settings_change.decline", "mutation", "An agent's owner declined a proposed settings change."
    ),
    "agent.settings_change.withdraw": AuditEvent(
        "agent.settings_change.withdraw",
        "mutation",
        "An agent withdrew a settings change it proposed in its owner's live chat; nothing changed.",
    ),
    "agent.settings_change.read": AuditEvent(
        "agent.settings_change.read",
        "read",
        "An agent's owner read a settings change made in chat, with the values before and after it.",
    ),
    "agent.settings_change.undo": AuditEvent(
        "agent.settings_change.undo",
        "mutation",
        "An agent's owner undid a settings change made in chat; the changed fields returned to their earlier values.",
    ),
    "agent.self_setup.undo": AuditEvent(
        "agent.self_setup.undo",
        "mutation",
        "An agent took its last setup change back, restoring the kept previous version.",
    ),
    "agent.question.answer": AuditEvent(
        "agent.question.answer", "mutation", "A person answered a question an agent asked them."
    ),
    "agent.contact.add": AuditEvent(
        "agent.contact.add",
        "mutation",
        "An agent's owner let the agent ask a person questions and agreed it may share what it worked on with them.",
    ),
    "agent.contact.remove": AuditEvent(
        "agent.contact.remove", "mutation", "An agent's owner stopped letting the agent ask a person questions."
    ),
    "agent.invoke": AuditEvent(
        "agent.invoke", "mutation", "An agent was invoked via POST /api/v1/agents/{slug}/responses."
    ),
    "agent.session.create": AuditEvent(
        "agent.session.create", "mutation", "A multi-turn agent-API session was created."
    ),
    "agent.session.message": AuditEvent(
        "agent.session.message", "mutation", "A message was sent on a multi-turn agent-API session."
    ),
    "agent.session.cancel": AuditEvent(
        "agent.session.cancel", "mutation", "A multi-turn agent-API session's in-flight turn was cancelled."
    ),
    "agent.session.delete": AuditEvent(
        "agent.session.delete", "mutation", "A multi-turn agent-API session was deleted (archived)."
    ),
    "agent.conversation.ensure": AuditEvent(
        "agent.conversation.ensure", "mutation", "A person opened or created their main conversation with an agent."
    ),
    "agent.topic.create": AuditEvent("agent.topic.create", "mutation", "A person opened a topic with an agent."),
    "agent.topic.update": AuditEvent(
        "agent.topic.update", "mutation", "A person renamed, closed or reopened a topic with an agent."
    ),
    "agent.topic.delete": AuditEvent(
        "agent.topic.delete", "mutation", "A person deleted a topic with an agent and its messages."
    ),
    "agent.topic.continue": AuditEvent(
        "agent.topic.continue",
        "mutation",
        "A person started a topic from an answer, with the conversation up to that answer copied into it.",
    ),
    "agent.message.send": AuditEvent(
        "agent.message.send",
        "mutation",
        "A running agent sent a message to another agent's conversation, to be answered asynchronously.",
    ),
    "agent.thread.post": AuditEvent(
        "agent.thread.post",
        "mutation",
        "A running agent posted a message into a person's conversation, possibly opening a topic.",
    ),
    "chat_channel.create": AuditEvent(
        "chat_channel.create", "mutation", "A person created a team channel with a shared agent and a fixed data scope."
    ),
    "chat_channel.update": AuditEvent(
        "chat_channel.update", "mutation", "A channel owner or manager renamed a channel or changed its description."
    ),
    "chat_channel.archive": AuditEvent(
        "chat_channel.archive", "mutation", "A channel owner or manager archived a channel, making it read-only."
    ),
    "chat_channel.delete": AuditEvent(
        "chat_channel.delete", "mutation", "A channel owner erased a channel with all of its threads and messages."
    ),
    "chat_channel.member_add": AuditEvent("chat_channel.member_add", "mutation", "A person was added to a channel."),
    "chat_channel.member_role": AuditEvent(
        "chat_channel.member_role", "mutation", "A channel owner changed a member's role."
    ),
    "chat_channel.member_remove": AuditEvent(
        "chat_channel.member_remove", "mutation", "A member was removed from a channel or left it."
    ),
    "chat_channel.thread_create": AuditEvent(
        "chat_channel.thread_create", "mutation", "A member opened a thread in a channel."
    ),
    "chat_channel.thread_update": AuditEvent(
        "chat_channel.thread_update", "mutation", "A member renamed, closed or reopened a channel thread."
    ),
    "chat_channel.message_post": AuditEvent(
        "chat_channel.message_post", "mutation", "A member posted a message into a channel thread."
    ),
    "chat_channel.turn_start": AuditEvent(
        "chat_channel.turn_start", "mutation", "A member's @mention started an agent turn in a channel thread."
    ),
    "chat_channel.turn_refused": AuditEvent(
        "chat_channel.turn_refused", "mutation", "An @mention of a channel's agent was refused, with a typed reason."
    ),
    "chat_channel.turn_stop": AuditEvent(
        "chat_channel.turn_stop", "mutation", "A running channel turn was stopped by its actor, an owner or a manager."
    ),
    "chat_channel.turn_revoked": AuditEvent(
        "chat_channel.turn_revoked",
        "system",
        "A running channel turn was cancelled because a condition it needs no longer held.",
    ),
    "chat_channel.contribution_add": AuditEvent(
        "chat_channel.contribution_add", "mutation", "A member contributed one of their own items to a channel."
    ),
    "chat_channel.contribution_update": AuditEvent(
        "chat_channel.contribution_update",
        "mutation",
        "A contributor changed the title, text or tools of a contribution.",
    ),
    "chat_channel.contribution_withdraw": AuditEvent(
        "chat_channel.contribution_withdraw",
        "mutation",
        "A contributor withdrew a contribution, or it ended because the contributor left the channel.",
    ),
    "chat_channel.contribution_remove": AuditEvent(
        "chat_channel.contribution_remove", "mutation", "A channel owner or manager removed a member's contribution."
    ),
    "chat_channel.contribution_approve": AuditEvent(
        "chat_channel.contribution_approve", "mutation", "A channel owner or manager approved a pending contribution."
    ),
    "chat_channel.contribution_reject": AuditEvent(
        "chat_channel.contribution_reject", "mutation", "A channel owner or manager rejected a pending contribution."
    ),
    "chat_channel.contribution_use": AuditEvent(
        "chat_channel.contribution_use",
        "read",
        "A channel's agent used a member's contribution in a turn, or was refused it with the reason.",
    ),
    "chat_channel.guard_rails_update": AuditEvent(
        "chat_channel.guard_rails_update", "mutation", "A contributor changed the guard rails of their contribution."
    ),
    "chat_channel.contribution_copy": AuditEvent(
        "chat_channel.contribution_copy",
        "mutation",
        "A member shared their own contributions from another channel into this one, with their guard rails.",
    ),
    "guard_rail.create": AuditEvent(
        "guard_rail.create", "mutation", "A person saved a guard rail to their own guard rail library."
    ),
    "guard_rail.suggest": AuditEvent(
        "guard_rail.suggest", "read", "A person asked the server-side model to propose guard rails for what they share."
    ),
    "guard_rail.update": AuditEvent("guard_rail.update", "mutation", "A person edited a guard rail in their library."),
    "guard_rail.retire": AuditEvent(
        "guard_rail.retire", "mutation", "A person retired a guard rail from their library."
    ),
    "chat_channel.context_policy": AuditEvent(
        "chat_channel.context_policy", "mutation", "A channel owner or manager changed the channel's context policy."
    ),
    "chat_channel.context_block": AuditEvent(
        "chat_channel.context_block", "mutation", "A channel owner or manager blocked an item in a channel."
    ),
    "chat_channel.context_unblock": AuditEvent(
        "chat_channel.context_unblock", "mutation", "A channel owner or manager lifted a block in a channel."
    ),
    "chat_channel.messages_read": AuditEvent(
        "chat_channel.messages_read", "read", "A member read the messages of a channel thread."
    ),
    "chat_channel.admin_list": AuditEvent(
        "chat_channel.admin_list", "read", "An admin listed every channel on the instance."
    ),
    "chat_channel.admin_archive": AuditEvent("chat_channel.admin_archive", "mutation", "An admin archived a channel."),
    "chat_channel.admin_delete": AuditEvent(
        "chat_channel.admin_delete", "mutation", "An admin erased a channel with all of its threads and messages."
    ),
    "collaborative_session.create": AuditEvent(
        "collaborative_session.create",
        "mutation",
        "A person promoted one of their conversations into a Collaborative Session, lent their harness and invited people.",
    ),
    "collaborative_session.invite": AuditEvent(
        "collaborative_session.invite",
        "mutation",
        "An owner or manager of a Collaborative Session invited more people to it.",
    ),
    "collaborative_session.accept": AuditEvent(
        "collaborative_session.accept",
        "mutation",
        "A person accepted an invitation, set their guard rails and lent what they picked of their harness to the session.",
    ),
    "collaborative_session.decline": AuditEvent(
        "collaborative_session.decline",
        "mutation",
        "A person declined an invitation to a Collaborative Session.",
    ),
    "collaborative_session.invitation_cancel": AuditEvent(
        "collaborative_session.invitation_cancel",
        "mutation",
        "The sender, an owner or a manager cancelled a pending invitation to a Collaborative Session.",
    ),
    "collaborative_session.artifact_create": AuditEvent(
        "collaborative_session.artifact_create",
        "mutation",
        "The main session's agent created the session's artifact as the member who asked; every member got editor access.",
    ),
    "collaborative_session.artifact_update": AuditEvent(
        "collaborative_session.artifact_update",
        "mutation",
        "The main session's agent published a new version of the session's artifact as the member who asked.",
    ),
    "collaborative_session.guard_rail_answer": AuditEvent(
        "collaborative_session.guard_rail_answer",
        "mutation",
        "A lender answered the decision function's question about a use of their harness.",
    ),
    "collaborative_session.read": AuditEvent(
        "collaborative_session.read",
        "read",
        "A member opened a Collaborative Session: its members, their guard rails and what each lent.",
    ),
    "collaborative_session.questions_read": AuditEvent(
        "collaborative_session.questions_read",
        "read",
        "A member read the guard rail questions they lend or ask about in a Collaborative Session.",
    ),
    "collaborative_session.harness_uses_read": AuditEvent(
        "collaborative_session.harness_uses_read",
        "read",
        "A lender read the list of uses of their lent harness, with who asked and the arguments.",
    ),
    "collaborative_session.changes_read": AuditEvent(
        "collaborative_session.changes_read",
        "read",
        "The session's agent read what changed in the main session since a member last looked.",
    ),
    "chat_channel.context_read": AuditEvent(
        "chat_channel.context_read",
        "read",
        "A member read a contributed channel's context: every member's contributions with their contributor.",
    ),
    "collaborative_session.artifact_read": AuditEvent(
        "collaborative_session.artifact_read",
        "read",
        "The session's agent read the Collaborative Session's artifact as the member who asked.",
    ),
    "collaborative_session.guard_rails_update": AuditEvent(
        "collaborative_session.guard_rails_update",
        "mutation",
        "A member replaced the guard rails document their lent harness is used under.",
    ),
    "collaborative_session.post_to_main": AuditEvent(
        "collaborative_session.post_to_main",
        "mutation",
        "A member session's agent posted a text its member agreed to into the main session.",
    ),
    "collaborative_session.message_session": AuditEvent(
        "collaborative_session.message_session",
        "mutation",
        "A session's agent sent a message into another member's session.",
    ),
    "collaborative_session.request_create": AuditEvent(
        "collaborative_session.request_create",
        "mutation",
        "The main session's agent addressed a request to a member of the session.",
    ),
    "collaborative_session.request_done": AuditEvent(
        "collaborative_session.request_done",
        "mutation",
        "The main session's agent marked a member request done.",
    ),
    "agent.allow_in_channels": AuditEvent(
        "agent.allow_in_channels", "mutation", "An agent's owner allowed or stopped allowing it in team channels."
    ),
    "standing_instruction.add": AuditEvent(
        "standing_instruction.add", "mutation", "A person added a standing instruction for an agent."
    ),
    "standing_instruction.update": AuditEvent(
        "standing_instruction.update", "mutation", "A person changed the wording of one of their standing instructions."
    ),
    "standing_instruction.remove": AuditEvent(
        "standing_instruction.remove", "mutation", "A person removed one of their standing instructions."
    ),
    "standing_instruction.undo": AuditEvent(
        "standing_instruction.undo",
        "mutation",
        "A person undid the latest change to one of their standing instructions.",
    ),
    "standing_instruction.share": AuditEvent(
        "standing_instruction.share",
        "mutation",
        "An agent's owner shared one of their own standing instructions with everyone who uses the agent.",
    ),
    "standing_instruction.unshare": AuditEvent(
        "standing_instruction.unshare",
        "mutation",
        "An agent's owner stopped sharing one of their standing instructions.",
    ),
    "standing_instruction.capture": AuditEvent(
        "standing_instruction.capture",
        "mutation",
        "The server recorded standing instructions from a person's own message in a chat with an agent. "
        "Only that person sees the row; it never names the conversation.",
    ),
    "agent.session.approval": AuditEvent(
        "agent.session.approval", "mutation", "An approval card on an agent-API session was answered."
    ),
    "agent.session.question": AuditEvent(
        "agent.session.question", "mutation", "A question card on an agent-API session was answered or dismissed."
    ),
    "agent.webhook.create": AuditEvent("agent.webhook.create", "mutation", "An outbound agent webhook was registered."),
    "agent.webhook.delete": AuditEvent("agent.webhook.delete", "mutation", "An outbound agent webhook was deleted."),
    "job.run": AuditEvent(
        "job.run",
        "system",
        "The worker dispatched and ran one claimed job (any kind) — one row per "
        "job run, regardless of kind, written by the single dispatch-level wrapper.",
    ),
    "job.waiting_for_disk": AuditEvent(
        "job.waiting_for_disk",
        "system",
        "A table sync started waiting because the data disk is below the disk floor.",
    ),
    "job.disk_wait_cleared": AuditEvent(
        "job.disk_wait_cleared",
        "system",
        "A table that was waiting for disk synced successfully once space returned.",
    ),
    "run_bq_metadata_refresh": AuditEvent(
        "run_bq_metadata_refresh", "system", "The scheduled BigQuery metadata-cache refresh ran."
    ),
    "run_semantic_sources_refresh": AuditEvent(
        "run_semantic_sources_refresh", "system", "The scheduled semantic-sources refresh sweep ran."
    ),
    # No live writer since #1707 Block 3 step 4 retired the two per-connector
    # refresh triggers in favour of `run_semantic_sources_refresh` above. Kept
    # per this module's append-only contract: rows written under these names
    # before the migration are still in every existing instance's audit_log,
    # and removing the key would turn them into unknown actions on the read
    # side.
    "run_keboola_semantic_layer_refresh": AuditEvent(
        "run_keboola_semantic_layer_refresh", "system", "The scheduled Keboola semantic-layer refresh ran."
    ),
    "run_databricks_semantic_layer_refresh": AuditEvent(
        "run_databricks_semantic_layer_refresh", "system", "The scheduled Databricks semantic-layer refresh ran."
    ),
    "run_store_lint_audit": AuditEvent(
        "run_store_lint_audit", "system", "The scheduled marketplace-store skill-lint audit ran."
    ),
    # Task 3 (F2a — auth remainder: token reads, project import, posture flips)
    "token.list": AuditEvent("token.list", "read", "A personal access token list/detail was read (own/one/admin_all)."),
    "keboola.projects_import": AuditEvent(
        "keboola.projects_import",
        "mutation",
        "Selected discovered Keboola projects were connected (select-mode multi-project login).",
    ),
    # Task 8 (F4 — chat sessions bridge into the analyst-sessions store)
    "chat.session_exported": AuditEvent(
        "chat.session_exported",
        "system",
        "A web-chat session was materialized as a session jsonl under SESSION_DATA_DIR "
        "(admin transcript viewer + usage rollups now cover it, same as any CLI session).",
    ),
    # Task 9 (F3 — client-reported CLI audit events)
    "query.local_offline": AuditEvent(
        "query.local_offline",
        "read",
        "`agnes query` ran against the local DuckDB with no server round-trip; "
        "client-reported after the fact via POST /api/upload/audit-events.",
    ),
    "explore.local_offline": AuditEvent(
        "explore.local_offline",
        "read",
        "`agnes explore` ran against the local DuckDB with no server round-trip; "
        "client-reported after the fact via POST /api/upload/audit-events.",
    ),
    "audit_events.upload": AuditEvent(
        "audit_events.upload",
        "system",
        "A CLI's batch of client-reported audit events was ingested "
        "(one row per batch; params carry accepted/rejected counts).",
    ),
    # Landed on `integration` in parallel with this wave; registered here so
    # the catalog stays the complete list rather than growing an exemption.
    "chat.delegation": AuditEvent(
        "chat.delegation",
        "mutation",
        "A chat session delegated work to an agent profile.",
    ),
    "chat.delegation_denied": AuditEvent(
        "chat.delegation_denied",
        "system",
        "A delegation request was refused (scope or availability).",
    ),
    "chat.companion_denied": AuditEvent(
        "chat.companion_denied",
        "system",
        "An artifact companion conversation, or a Discuss conversation bound to an "
        "artifact's chat settings, was refused a turn, spawn, resume, workspace or "
        "continuation (access, switch, chat_enabled, version, pin, sender).",
    ),
    "chat.companion_selection": AuditEvent(
        "chat.companion_selection",
        "mutation",
        "A reader's highlighted passage was grounded against the artifact version an "
        "artifact companion conversation is bound to — or, in a Discuss conversation "
        "bound to an artifact, the docked artifact version the selection names — and "
        "sent with their question (verdict, lengths and the target's id only — never "
        "the quote).",
    ),
    "chat.artifact_attached": AuditEvent(
        "chat.artifact_attached",
        "mutation",
        "Artifacts the sender may read were attached to a chat message from the composer's "
        '"+ → Artifact" picker (artifact ids and a count only — never a title or content).',
    ),
    "upgrade_freeze.set": AuditEvent(
        "upgrade_freeze.set",
        "mutation",
        "An admin froze automatic upgrades for this instance.",
    ),
    "upgrade_freeze.lift": AuditEvent(
        "upgrade_freeze.lift",
        "mutation",
        "An admin lifted the automatic-upgrade freeze.",
    ),
    # Built on `mf/semantic-layer-v0` in parallel with this wave and brought in
    # by the landing-plan step-0 merge; registered here for the same reason as
    # the block above — the catalog stays the complete list rather than growing
    # an exemption.
    "semantic_auto_draft_sweep": AuditEvent(
        "semantic_auto_draft_sweep",
        "mutation",
        "The headless semantic-model auto-draft sweep ran (one row per sweep, "
        "params carry queued/skipped/errored counts).",
    ),
    "semantic_drafter.access_grant": AuditEvent(
        "semantic_drafter.access_grant",
        "mutation",
        "An admin let the semantic-drafter identity read uncovered tables by granting its system group "
        "the Data Packages that hold them (params carry the table and package ids).",
    ),
    "semantic_annotation.suspend": AuditEvent(
        "semantic_annotation.suspend",
        "system",
        "A semantic annotation stopped being served because the source's text under it changed.",
    ),
    "semantic_annotation.orphan": AuditEvent(
        "semantic_annotation.orphan",
        "system",
        "A semantic annotation stopped being served because its object no longer exists.",
    ),
    "semantic_annotation.apply": AuditEvent(
        "semantic_annotation.apply",
        "mutation",
        "An approved proposal added a semantic annotation.",
    ),
    "semantic_annotation.supersede": AuditEvent(
        "semantic_annotation.supersede",
        "mutation",
        "An approved proposal replaced a semantic annotation.",
    ),
    "semantic_annotation.retire": AuditEvent(
        "semantic_annotation.retire",
        "mutation",
        "An approved proposal retired a semantic annotation.",
    ),
    "semantic_finding.submit": AuditEvent(
        "semantic_finding.submit",
        "mutation",
        "An admin submitted a semantic-layer finding as an improvement proposal.",
    ),
    "semantic_finding.reject": AuditEvent(
        "semantic_finding.reject",
        "mutation",
        "A reviewer rejected a semantic-layer finding; no annotation changed. params.as is admin or metric_owner.",
    ),
    "semantic_annotations.browse": AuditEvent(
        "semantic_annotations.browse",
        "read",
        "An admin listed or opened semantic annotations, with the source text each was drafted against.",
    ),
    "semantic_model.annotations_read": AuditEvent(
        "semantic_model.annotations_read",
        "read",
        "Someone listed the approved caveats and corrections served with a semantic model.",
    ),
    "semantic_dataset_link.set": AuditEvent(
        "semantic_dataset_link.set",
        "mutation",
        "An admin linked a semantic model dataset to a registered table.",
    ),
    "semantic_dataset_link.clear": AuditEvent(
        "semantic_dataset_link.clear",
        "mutation",
        "An admin removed the link between a semantic model dataset and a registered table.",
    ),
    "semantic_dataset_links.browse": AuditEvent(
        "semantic_dataset_links.browse",
        "read",
        "An admin listed the table links of a semantic model's datasets, or the datasets that resolve to no table.",
    ),
    "semantic_model.detach": AuditEvent(
        "semantic_model.detach",
        "mutation",
        "An admin detached a semantic model from its source, freezing it against further syncs.",
    ),
    "semantic_model.reattach": AuditEvent(
        "semantic_model.reattach",
        "mutation",
        "An admin re-attached a detached semantic model to its source.",
    ),
    # The `agnes pull` semantic-cache delivery channel. Minted here because
    # the wave-2 read-posture ratchet (#1802) reached this branch on the
    # merge and a bundle read is data content leaving the server — the same
    # call `memory.bundle_download` and `store.bundle_download` already make.
    "semantic_model.bundle_download": AuditEvent(
        "semantic_model.bundle_download",
        "read",
        "Someone pulled the RBAC-scoped bundle of readable semantic models "
        "(the local `<workspace>/semantic/` cache `agnes pull` renders).",
    ),
    "semantic_model.link_package": AuditEvent(
        "semantic_model.link_package",
        "mutation",
        "An admin linked a semantic model to a Data Package, granting read access "
        "to everyone with a grant on that package.",
    ),
    "semantic_model.unlink_package": AuditEvent(
        "semantic_model.unlink_package",
        "mutation",
        "An admin unlinked a semantic model from a Data Package.",
    ),
    "semantic_model.builder_turn": AuditEvent(
        "semantic_model.builder_turn",
        "mutation",
        "A caller exchanged one turn with the semantic-model builder assistant. Writes nothing itself — "
        "the draft lives in the browser until Save (semantic_model.create / authoring_suggestion.submit).",
    ),
    # The coverage-tag pair writes no row of its own; these two exist so the
    # fallback middleware emits a real domain action for it, since Wave 2 —
    # Task 1 retired the "fallback" posture literal this branch declared.
    "semantic_coverage_tag.create": AuditEvent(
        "semantic_coverage_tag.create",
        "mutation",
        "An admin tagged a semantic-layer scope for the cross-domain coverage report.",
    ),
    "semantic_coverage_tag.delete": AuditEvent(
        "semantic_coverage_tag.delete",
        "mutation",
        "An admin removed a semantic-layer coverage tag.",
    ),
    "semantic_health_mute.create": AuditEvent(
        "semantic_health_mute.create",
        "mutation",
        "An admin silenced a semantic-layer health check for a scope.",
    ),
    "semantic_health_mute.delete": AuditEvent(
        "semantic_health_mute.delete",
        "mutation",
        "An admin lifted a semantic-layer health-check mute.",
    ),
    "semantic_feedback.submit": AuditEvent(
        "semantic_feedback.submit",
        "mutation",
        "Someone (person or agent) flagged an answer as wrong against the semantic layer.",
    ),
    "semantic_feedback.resolved": AuditEvent(
        "semantic_feedback.resolved",
        "mutation",
        "An admin or the metric's owner resolved a semantic-layer feedback report; params.as says which.",
    ),
    # -- Wave 2 -- Task 1: declarative action emission -----------------------
    # 127 actions minted while flipping the 135 mutating routes that were
    # declared "fallback" in src/audit_posture.py into their real domain
    # action; the other 8 reuse an action already cataloged above (one shared
    # pre-existing action, "initial_workspace.sync", plus 7 duplicate mappings
    # of a newly-minted action onto more than one route -- see
    # src/audit_posture.py for the full route -> action table.
    "table_registry.docs_update": AuditEvent(
        "table_registry.docs_update", "mutation", "A registered table's admin-authored docs were updated."
    ),
    "table_registry.discover_and_register": AuditEvent(
        "table_registry.discover_and_register",
        "mutation",
        "Auto-discovery registered a batch of matching tables at once.",
    ),
    "table_registry.register_precheck": AuditEvent(
        "table_registry.register_precheck",
        "read",
        "An admin dry-ran the register-table validation without registering anything.",
    ),
    "resource_grant.everyone_scope_reconciled": AuditEvent(
        "resource_grant.everyone_scope_reconciled",
        "mutation",
        "An admin ran the everyone-scope reconciler that finishes migration 0098's "
        "deferred conversion (recorded on a blocked or no-op run too, since "
        "'the conversion still cannot complete' is the trail an operator works from).",
    ),
    "resource_grant.batch_applied": AuditEvent(
        "resource_grant.batch_applied",
        "mutation",
        "An admin sent a batch of grant creations and revocations; result is success, error.refused "
        "(nothing written, params.errors items failed their checks) or error.conflict (lost a race, nothing written). "
        "Each applied item also writes its own resource_grant.created or resource_grant.deleted row.",
    ),
    "resource_grant.access_level_updated": AuditEvent(
        "resource_grant.access_level_updated",
        "mutation",
        "An admin changed a collection grant's level between read and edit; params carry the prior and new "
        "level, the group and the collection.",
    ),
    "access_policy.compile": AuditEvent(
        "access_policy.compile", "mutation", "An admin compiled a table access policy's SQL from its builder form."
    ),
    # `PUT /api/admin/registry/{id}` writes its generic `update_table` row
    # too; these two name the policy change itself, so "every access-policy
    # change in the last N days" is a direct `action_prefix=access_policy.`
    # query rather than a grep through `update_table` params.
    "access_policy.set": AuditEvent(
        "access_policy.set", "mutation", "An admin attached or edited a table access policy."
    ),
    "access_policy.writer.allow": AuditEvent(
        "access_policy.writer.allow", "mutation", "An admin allowed a service account to write a table's access policy."
    ),
    "access_policy.writer.remove": AuditEvent(
        "access_policy.writer.remove",
        "mutation",
        "An admin revoked a service account's access-policy writer allowance.",
    ),
    "access_policy.context.read": AuditEvent(
        "access_policy.context.read", "read", "A job checked mapping synchronization times and a full-access group."
    ),
    "access_policy.clear": AuditEvent("access_policy.clear", "mutation", "An admin cleared a table's access policy."),
    "data_source.bigquery_connection_test": AuditEvent(
        "data_source.bigquery_connection_test",
        "read",
        "An admin ran the configured BigQuery connection's health probe.",
    ),
    "chat.session.admin_kill": AuditEvent(
        "chat.session.admin_kill", "mutation", "An admin force-terminated another user's live chat session."
    ),
    "chat.secrets.test": AuditEvent(
        "chat.secrets.test", "read", "An admin tested the configured chat-engine secrets' connectivity."
    ),
    "connection.test": AuditEvent(
        "connection.test",
        "mutation",
        "The Instance settings page reported the result of a connection test an admin ran (a key or an address).",
    ),
    "chat.session.tail_ticket_issue": AuditEvent(
        "chat.session.tail_ticket_issue",
        "mutation",
        "An admin issued a short-lived ticket to tail a live chat session's debug stream.",
    ),
    "contributed_skill.delete": AuditEvent(
        "contributed_skill.delete",
        "mutation",
        "A contributed-skill plugin was removed from the contributed marketplace.",
    ),
    "contributed_skill.create": AuditEvent(
        "contributed_skill.create", "mutation", "A skill was published to the contributed marketplace."
    ),
    "datasource.gws_credentials_validate": AuditEvent(
        "datasource.gws_credentials_validate",
        "read",
        "An admin validated a Google Workspace service-account credential before saving it.",
    ),
    "diagnostics.new_instance_check": AuditEvent(
        "diagnostics.new_instance_check", "system", "An admin ran the new-instance deployment-gate doctor checks."
    ),
    "data_source.keboola_connection_test": AuditEvent(
        "data_source.keboola_connection_test", "read", "An admin ran the configured Keboola connection's health probe."
    ),
    "mcp_source.oauth_register": AuditEvent(
        "mcp_source.oauth_register",
        "mutation",
        "An MCP source's OAuth client was dynamically registered with its authorization server.",
    ),
    "mcp_source.oauth_client_update": AuditEvent(
        "mcp_source.oauth_client_update", "mutation", "An MCP source's OAuth client credentials were updated."
    ),
    "mcp_source.member_access.set": AuditEvent(
        "mcp_source.member_access.set",
        "mutation",
        "An admin enabled an MCP source for groups: they get every tool it offers, including tools found later.",
    ),
    "mcp_source.member_access.clear": AuditEvent(
        "mcp_source.member_access.clear",
        "mutation",
        "An admin stopped granting an MCP source's future tools automatically; existing grants stay.",
    ),
    "mcp_source.instructions.approve": AuditEvent(
        "mcp_source.instructions.approve",
        "mutation",
        "An admin approved the instructions an MCP source sent, so the model receives them with its tools.",
    ),
    "mcp_source.instructions.revoke": AuditEvent(
        "mcp_source.instructions.revoke",
        "mutation",
        "An admin stopped delivering an MCP source's instructions to the model.",
    ),
    "mcp_source.tools.discovered": AuditEvent(
        "mcp_source.tools.discovered",
        "mutation",
        "Agnes listed an enabled MCP source's tools after a connect and registered the ones it did not know.",
    ),
    "sharepoint_connection.scope_remove": AuditEvent(
        "sharepoint_connection.scope_remove",
        "mutation",
        "A confirmed SharePoint scope (site/library/folder) was removed from a connection.",
    ),
    "sharepoint_connection.scope_confirm": AuditEvent(
        "sharepoint_connection.scope_confirm",
        "mutation",
        "An admin confirmed a SharePoint site/library/folder as an ingested scope.",
    ),
    "sharepoint_connection.manual_site_add": AuditEvent(
        "sharepoint_connection.manual_site_add",
        "mutation",
        "An admin added a SharePoint site by URL, persisting it on the connection.",
    ),
    "sharepoint_connection.manual_site_remove": AuditEvent(
        "sharepoint_connection.manual_site_remove",
        "mutation",
        "An admin removed a SharePoint site previously added by URL.",
    ),
    "sharepoint_connection.site_registration_set": AuditEvent(
        "sharepoint_connection.site_registration_set",
        "mutation",
        "An admin named the service accounts that may register a SharePoint connection's sites, and the groups "
        "granted each new site's collection.",
    ),
    "sharepoint_site.register": AuditEvent(
        "sharepoint_site.register",
        "mutation",
        "A site registrar (a named service account, or an admin) added a granted SharePoint site to a connection.",
    ),
    "sharepoint_site.remove": AuditEvent(
        "sharepoint_site.remove",
        "mutation",
        "A site registrar removed a registered SharePoint site and purged its documents, facts and collection.",
    ),
    "sharepoint_site.revoked_purge": AuditEvent(
        "sharepoint_site.revoked_purge",
        "mutation",
        "A crawl confirmed the app's grant on a registered SharePoint site is gone and purged the site's documents, "
        "facts and collection.",
    ),
    "sharepoint_site.revoked_purge_held": AuditEvent(
        "sharepoint_site.revoked_purge_held",
        "mutation",
        "A crawl found every registered site on a connection refused at once and held their purges for an admin.",
    ),
    "sharepoint_connection.scope_bulk_add": AuditEvent(
        "sharepoint_connection.scope_bulk_add",
        "mutation",
        "An admin confirmed many SharePoint folder paths as scopes in one bulk call.",
    ),
    "sharepoint_connection.scope_bulk_mode_set": AuditEvent(
        "sharepoint_connection.scope_bulk_mode_set",
        "mutation",
        "An admin flipped access_mode (manual/mirrored) on many of a SharePoint connection's "
        "existing scopes in one call.",
    ),
    "sharepoint_connection.acl_site_group_map_set": AuditEvent(
        "sharepoint_connection.acl_site_group_map_set",
        "mutation",
        "An admin set a SharePoint connection's site-group -> Agnes-group ACL mirroring map.",
    ),
    "sharepoint_connection.acl_site_group_map_scrubbed": AuditEvent(
        "sharepoint_connection.acl_site_group_map_scrubbed",
        "mutation",
        "A deleted Agnes group's id was removed from a SharePoint connection's site-group ACL mirroring map.",
    ),
    "sharepoint_connection.clone": AuditEvent(
        "sharepoint_connection.clone",
        "mutation",
        "An admin cloned a SharePoint connection into a sibling wired to the same credential "
        "material, including a copied vault secret when the source's certificate was uploaded "
        "rather than sourced from a deployment env var.",
    ),
    "sharepoint_connection.collections_consolidate": AuditEvent(
        "sharepoint_connection.collections_consolidate",
        "mutation",
        "An admin folded several of a SharePoint connection's per-scope collections into one "
        "target, re-pointing every scope and moving the source collections' files/chunks/claims "
        "and resource grants onto it.",
    ),
    "sharepoint_connection.split_apply": AuditEvent(
        "sharepoint_connection.split_apply",
        "mutation",
        "An admin split a SharePoint connection's site into several sibling connections, each with its own "
        "slice of the top-level folders.",
    ),
    "sharepoint_connection.split_merge": AuditEvent(
        "sharepoint_connection.split_merge",
        "mutation",
        "An admin folded several sibling SharePoint connections (a manually split site) back into one, "
        "carrying over each sibling's crawl/facts progress and re-pointing its scopes, collections and "
        "run history onto the target.",
    ),
    "source_connection.chat_tools_disable": AuditEvent(
        "source_connection.chat_tools_disable",
        "mutation",
        "A source connection's derived chat tools were disabled and removed.",
    ),
    "source_connection.chat_tools_enable": AuditEvent(
        "source_connection.chat_tools_enable",
        "mutation",
        "A source connection's tables were registered as derived chat tools.",
    ),
    "sso.client_secret_clear": AuditEvent("sso.client_secret_clear", "mutation", "The SSO client secret was cleared."),
    "sso.config_delete": AuditEvent("sso.config_delete", "mutation", "The SSO configuration was deleted."),
    "sharepoint_connection.label_probe": AuditEvent(
        "sharepoint_connection.label_probe",
        "read",
        "An admin read the sensitivity labels of one SharePoint file live (nothing stored, nothing changed).",
    ),
    "sharepoint.access_walk_requested": AuditEvent(
        "sharepoint.access_walk_requested",
        "mutation",
        "An admin started a permission walk of a SharePoint connection's drives.",
    ),
    "sharepoint.scope_load_requested": AuditEvent(
        "sharepoint.scope_load_requested",
        "mutation",
        "An admin started the first load of one SharePoint scope: a permission walk of its drive alone, "
        "followed by the content delta's first listing of that drive.",
    ),
    "sharepoint.membership_refresh_requested": AuditEvent(
        "sharepoint.membership_refresh_requested",
        "mutation",
        "An admin asked for a refresh of membership snapshots now: every linked user of a SharePoint "
        "connection's tenant (params.scope=connection) or one user (params.scope=user).",
    ),
    "sharepoint.membership_refresh_self": AuditEvent(
        "sharepoint.membership_refresh_self",
        "mutation",
        "A user asked for a refresh of their own SharePoint membership snapshot now (refresh my access).",
    ),
    "sharepoint.membership_refresh_sign_in": AuditEvent(
        "sharepoint.membership_refresh_sign_in",
        "mutation",
        "A user signed in with Microsoft Entra ID while their SharePoint membership snapshot was missing or "
        "stale, so it was marked due for a refresh now.",
    ),
    "sharepoint.acl_refresh_requested": AuditEvent(
        "sharepoint.acl_refresh_requested",
        "mutation",
        "An admin asked for a re-read of every permission set of a SharePoint connection's managed drives.",
    ),
    "sharepoint.consent_checked": AuditEvent(
        "sharepoint.consent_checked",
        "mutation",
        "An admin ran the consent check of a SharePoint connection's Graph and SharePoint REST access; a passing directory "
        "delta probe ends that feed's Membership Change Tracking consent backoff.",
    ),
    "user.identity_relink": AuditEvent(
        "user.identity_relink",
        "mutation",
        "An admin removed a user's linked SSO identity and SharePoint membership snapshot so the next sign-in relinks.",
    ),
    "user.email_change": AuditEvent(
        "user.email_change",
        "mutation",
        "An account's email was changed (by an admin, or at SSO sign-in to follow the identity provider) and every "
        "record keyed by the old address moved to the new one; a dry run changed nothing.",
    ),
    "user.merge": AuditEvent(
        "user.merge",
        "mutation",
        "A duplicate account was merged into the original: everything it owned moved to the surviving account and "
        "the duplicate was deactivated; a dry run changed nothing.",
    ),
    "sso.identity_unlink": AuditEvent(
        "sso.identity_unlink", "mutation", "An admin unlinked a user's external SSO identity."
    ),
    "sso.test_config": AuditEvent(
        "sso.test_config", "read", "An admin tested the SSO configuration's discovery document."
    ),
    "sso.test_result_read": AuditEvent(
        "sso.test_result_read", "read", "An admin read the result of an SSO test sign-in."
    ),
    "sso.client_secret_set": AuditEvent("sso.client_secret_set", "mutation", "The SSO client secret was set."),
    "sso.config_update": AuditEvent("sso.config_update", "mutation", "The SSO configuration was updated."),
    "agent.builder_turn": AuditEvent(
        "agent.builder_turn", "mutation", "An admin exchanged one turn with the agent-profile builder assistant."
    ),
    "agent_run.acknowledge": AuditEvent(
        "agent_run.acknowledge",
        "mutation",
        "A human marked an agent run's question or failure as seen.",
    ),
    "agent_run.unacknowledge": AuditEvent(
        "agent_run.unacknowledge",
        "mutation",
        "A human took back their dismissal of an agent run, so it asks for them again.",
    ),
    "agent_run.cancel": AuditEvent(
        "agent_run.cancel",
        "mutation",
        "A person requested a stop of an agent run; the row records what the request found (stopped, "
        "requested, already cancelled, finished) or that it was refused.",
    ),
    "agent_schedule.run_now": AuditEvent(
        "agent_schedule.run_now",
        "mutation",
        "A person ran an agent schedule once, outside its cadence (Run now).",
    ),
    "agent_run.transcript_view": AuditEvent(
        "agent_run.transcript_view",
        "read",
        "A person read an agent run's transcript: its messages, tool calls with their results, and purchases.",
    ),
    "agent_run.transcript_denied": AuditEvent(
        "agent_run.transcript_denied",
        "read",
        "A person who may run an agent was refused one of its run transcripts: they neither started the run "
        "as themselves nor own the agent the run ran as, and are not an Admin.",
    ),
    "agent_run.acknowledge_bulk": AuditEvent(
        "agent_run.acknowledge_bulk",
        "mutation",
        "A human dismissed every agent run asking for them, or every run of one schedule, in one action.",
    ),
    "agent.run_outcome.record": AuditEvent(
        "agent.run_outcome.record",
        "mutation",
        "What became of an agent run's work (a pull request merged, closed, reverted) was reported "
        "for session analysis and the run's outcome.",
    ),
    "agent_schedules.delete": AuditEvent(
        "agent_schedules.delete", "mutation", "A scheduled agent invocation was deleted."
    ),
    "agent_schedules.update": AuditEvent(
        "agent_schedules.update", "mutation", "A scheduled agent invocation was updated."
    ),
    "agent_schedules.self_set": AuditEvent(
        "agent_schedules.self_set", "mutation", "An agent created or replaced one of its own schedules."
    ),
    "agent_schedules.self_delete": AuditEvent(
        "agent_schedules.self_delete", "mutation", "An agent deleted one of its own schedules."
    ),
    "agent_schedules.self_run": AuditEvent(
        "agent_schedules.self_run",
        "mutation",
        "An agent, in a live chat with its owner, started one of its own paused routines as an unattended run, "
        "with the goal the owner gave it.",
    ),
    "agent_schedules.create": AuditEvent(
        "agent_schedules.create", "mutation", "A scheduled agent invocation was created."
    ),
    "agent_schedule_proposals.create": AuditEvent(
        "agent_schedule_proposals.create",
        "mutation",
        "An agent proposed a change to its recurring runs in its owner's live web chat; it waits for the owner's "
        "confirmation, or is applied at once when the owner's approval level allows it.",
    ),
    "agent_schedule_proposals.undo": AuditEvent(
        "agent_schedule_proposals.undo",
        "mutation",
        "An owner undid a schedule change that their agent had applied or they had confirmed.",
    ),
    "agent_schedule_proposals.decline": AuditEvent(
        "agent_schedule_proposals.decline",
        "mutation",
        "An owner declined a recurring run their agent had proposed.",
    ),
    # Inbound agent triggers (autonomous-coding-agents design §C). Params
    # carry ids, verifier kind, event type and delivery id — never the
    # payload, the rendered prompt, or the secret.
    "agent_trigger.create": AuditEvent(
        "agent_trigger.create",
        "mutation",
        "An owner created an inbound webhook trigger on an agent (its signing secret was shown once).",
    ),
    "agent_trigger.update": AuditEvent(
        "agent_trigger.update", "mutation", "An owner changed an inbound agent trigger's settings."
    ),
    "agent_trigger.delete": AuditEvent(
        "agent_trigger.delete", "mutation", "An owner deleted an inbound agent trigger."
    ),
    "agent_trigger.rotate_secret": AuditEvent(
        "agent_trigger.rotate_secret",
        "mutation",
        "An owner replaced an inbound agent trigger's signing secret; the old secret stops verifying at once.",
    ),
    "agent_trigger.fire": AuditEvent(
        "agent_trigger.fire",
        "system",
        "A signed inbound delivery was accepted and enqueued an unattended agent run as the agent's owner.",
    ),
    "agent_trigger.rejected": AuditEvent(
        "agent_trigger.rejected",
        "system",
        "An inbound agent-trigger delivery was refused (bad signature, stale timestamp, unreadable secret, "
        "or the trigger's hourly rate limit).",
    ),
    "agent.delete": AuditEvent("agent.delete", "mutation", "An agent profile was deleted."),
    "agent.create": AuditEvent("agent.create", "mutation", "An agent profile was created."),
    "agent.token_create": AuditEvent("agent.token_create", "mutation", "A PAT scoped to an agent profile was minted."),
    "agent.admin_delete": AuditEvent(
        "agent.admin_delete", "mutation", "An admin deleted another user's agent profile (/admin/agents)."
    ),
    "agent.admin_transfer": AuditEvent(
        "agent.admin_transfer", "mutation", "An admin moved another user's agent profile to a new owner."
    ),
    "agent.admin_tokens_revoke": AuditEvent(
        "agent.admin_tokens_revoke", "mutation", "An admin revoked every live agent token of another user's agent."
    ),
    "agent.update": AuditEvent("agent.update", "mutation", "An agent profile's configuration was updated."),
    "agent.avatar.set": AuditEvent(
        "agent.avatar.set", "mutation", "An agent's owner chose its avatar colour or accessory by hand."
    ),
    "agent.avatar.reset": AuditEvent(
        "agent.avatar.reset", "mutation", "An agent's owner cleared the hand-picked avatar so Agnes chooses it again."
    ),
    "agent.admin_tools.update": AuditEvent(
        "agent.admin_tools.update",
        "mutation",
        "An admin turned admin tools on or off for their own conversations with one of their agents.",
    ),
    "agent.listing.update": AuditEvent(
        "agent.listing.update",
        "mutation",
        "A person added an agent shared with them to their Agents list, or took it off; the share is unchanged.",
    ),
    "home.day.brief": AuditEvent(
        "home.day.brief",
        "mutation",
        "A person asked for a brief on one of their meetings or issues (returned to them and kept for the day; "
        "the model call itself is in the llm_calls ledger).",
    ),
    "monitoring.read": AuditEvent("monitoring.read", "read", "A caller read their authorized monitored indicators."),
    "monitoring.set_saved": AuditEvent("monitoring.set_saved", "mutation", "An indicator set was saved."),
    "monitoring.set_deleted": AuditEvent("monitoring.set_deleted", "mutation", "An indicator set was removed."),
    "monitoring.indicator_saved": AuditEvent(
        "monitoring.indicator_saved", "mutation", "A monitored indicator was saved."
    ),
    "monitoring.indicator_deleted": AuditEvent(
        "monitoring.indicator_deleted", "mutation", "A monitored indicator was removed."
    ),
    "monitoring.selection_changed": AuditEvent(
        "monitoring.selection_changed", "mutation", "A person's followed indicators changed."
    ),
    "monitoring.evaluation_requested": AuditEvent(
        "monitoring.evaluation_requested", "mutation", "An indicator evaluation was requested."
    ),
    "monitoring.finding_acknowledged": AuditEvent(
        "monitoring.finding_acknowledged", "mutation", "A person acknowledged a finding revision."
    ),
    "monitoring.finding_snoozed": AuditEvent(
        "monitoring.finding_snoozed", "mutation", "A person changed a finding's snooze."
    ),
    "monitoring.findings_delivered": AuditEvent(
        "monitoring.findings_delivered", "mutation", "Delivery of finding revisions was recorded."
    ),
    "home.layout.save": AuditEvent("home.layout.save", "mutation", "A person saved how their Home is arranged."),
    "home.layout.reset": AuditEvent(
        "home.layout.reset", "mutation", "A person reset their Home to the default arrangement."
    ),
    "home.pin.add": AuditEvent("home.pin.add", "mutation", "A person pinned a live-data query to their Home."),
    "home.pin.remove": AuditEvent("home.pin.remove", "mutation", "A person removed a pin from their Home."),
    "home.pin.reorder": AuditEvent("home.pin.reorder", "mutation", "A person changed the order of their Home pins."),
    "nav_pin.created": AuditEvent(
        "nav_pin.created", "mutation", "A person pinned a hosted data app, or one tab of it, to their left menu."
    ),
    "nav_pin.removed": AuditEvent(
        "nav_pin.removed", "mutation", "A person removed a pinned app or tab from their left menu."
    ),
    "data_app.menu_section.set": AuditEvent(
        "data_app.menu_section.set",
        "mutation",
        "An admin put a hosted data app's pages into the shared left menu as a named section, or changed that section.",
    ),
    "data_app.menu_section.remove": AuditEvent(
        "data_app.menu_section.remove",
        "mutation",
        "An admin took a hosted data app's section out of the shared left menu.",
    ),
    "home.usage.read": AuditEvent(
        "home.usage.read", "read", "An admin read an instance-wide usage number on their Home."
    ),
    "home.metric.read": AuditEvent(
        "home.metric.read", "read", "A person read a semantic-layer metric's value on their Home."
    ),
    "home.app_number.read": AuditEvent(
        "home.app_number.read", "read", "A person's Home read a number a hosted app declares as a metric."
    ),
    "agent.save_template": AuditEvent(
        "agent.save_template", "mutation", "An agent profile was saved as a reusable agent template."
    ),
    "agent.duplicate": AuditEvent(
        "agent.duplicate", "mutation", "A user made their own copy of an agent profile they can use."
    ),
    "agent_template.edit": AuditEvent(
        "agent_template.edit", "mutation", "An owner edited an agent template's name, description or content."
    ),
    "agent_template.update_from_agent": AuditEvent(
        "agent_template.update_from_agent",
        "mutation",
        "An owner copied an agent's current behaviour into the template saved from it.",
    ),
    "agent_template.delete": AuditEvent("agent_template.delete", "mutation", "An owner deleted an agent template."),
    "agent.tool_approvals.update": AuditEvent(
        "agent.tool_approvals.update",
        "mutation",
        "An agent owner changed which tools the agent may run without asking in unattended runs.",
    ),
    "agent.scope_update": AuditEvent(
        "agent.scope_update", "mutation", "An agent profile's authority scope was updated."
    ),
    "agent.execution_profile.update": AuditEvent(
        "agent.execution_profile.update",
        "mutation",
        "An agent's execution profile (sandbox template, egress hosts, turn/tool-timeout/USD limits) "
        "was set, replaced or cleared by its owner.",
    ),
    "metadata_cache.refresh_table": AuditEvent(
        "metadata_cache.refresh_table",
        "mutation",
        "A single remote table's metadata cache entry was refreshed on demand.",
    ),
    "cache_warmup.run": AuditEvent("cache_warmup.run", "mutation", "An admin triggered a catalog cache-warmup run."),
    "catalog.profile_refresh": AuditEvent(
        "catalog.profile_refresh", "mutation", "A table's data profile was recomputed on demand."
    ),
    "chat.journey_update": AuditEvent(
        "chat.journey_update", "mutation", "A caller's onboarding/journey progress was updated."
    ),
    "chat.session.pin_set": AuditEvent("chat.session.pin_set", "mutation", "A chat session's pinned flag was changed."),
    "chat.session.title_update": AuditEvent(
        "chat.session.title_update", "mutation", "A chat session's title was changed."
    ),
    "chat.session.model_set": AuditEvent(
        "chat.session.model_set", "mutation", "The model a person chose for a chat session was set or cleared."
    ),
    "chat.feedback": AuditEvent("chat.feedback", "mutation", "A user rated one chat turn (thumbs up/down)."),
    "chat.reaction.set": AuditEvent(
        "chat.reaction.set", "mutation", "A user reacted to one bubble of an agent's answer, or took the reaction back."
    ),
    "chat.copresence.fork": AuditEvent(
        "chat.copresence.fork", "mutation", "A shared chat session was forked into the caller's own copy."
    ),
    "chat.session_file.save_artefact": AuditEvent(
        "chat.session_file.save_artefact",
        "mutation",
        "A chat session's engine-side file was saved as a permanent chat artifact.",
    ),
    "chat.upload": AuditEvent(
        "chat.upload", "mutation", "A file was uploaded to chat and registered as a workspace table."
    ),
    "chat.upload.attach": AuditEvent(
        "chat.upload.attach",
        "mutation",
        "An existing chat upload was made visible in another one of the caller's own chats.",
    ),
    "workspace_prompt_template.reset": AuditEvent(
        "workspace_prompt_template.reset",
        "mutation",
        "The analyst-workspace CLAUDE.md prompt template was reset to its default.",
    ),
    "workspace_prompt_template.preview": AuditEvent(
        "workspace_prompt_template.preview",
        "read",
        "An admin previewed the rendered analyst-workspace CLAUDE.md prompt template.",
    ),
    "workspace_prompt_template.update": AuditEvent(
        "workspace_prompt_template.update", "mutation", "The analyst-workspace CLAUDE.md prompt template was updated."
    ),
    "collection.delete": AuditEvent("collection.delete", "mutation", "A knowledge collection was deleted."),
    "collection.file_delete": AuditEvent(
        "collection.file_delete", "mutation", "A file was deleted from a knowledge collection."
    ),
    "collection.create": AuditEvent("collection.create", "mutation", "A knowledge collection was created."),
    "collection.update": AuditEvent(
        "collection.update", "mutation", "A knowledge collection's name, slug or description was edited."
    ),
    "collection.file_add": AuditEvent(
        "collection.file_add", "mutation", "A file was uploaded into a knowledge collection."
    ),
    "collection.file_move": AuditEvent(
        "collection.file_move", "mutation", "A file was moved between knowledge collections."
    ),
    "collection.folder_reindex_requested": AuditEvent(
        "collection.folder_reindex_requested",
        "mutation",
        "A folder of a SharePoint-fed knowledge collection was queued for reindexing.",
    ),
    "collection.file_reingest": AuditEvent(
        "collection.file_reingest", "mutation", "A knowledge collection file was queued for re-ingestion."
    ),
    "setup_token.revoke": AuditEvent(
        "setup_token.revoke", "mutation", "A self-service Cowork setup token was revoked."
    ),
    "setup_token.exchange": AuditEvent(
        "setup_token.exchange", "auth", "A self-service Cowork setup token was exchanged for a session."
    ),
    "cowork_bundle.generate": AuditEvent(
        "cowork_bundle.generate",
        "mutation",
        "A personal Cowork onboarding bundle (credentials + skills) was generated.",
    ),
    "data_app.git_fetch": AuditEvent(
        "data_app.git_fetch", "read", "A data app's own git repo was fetched (clone/pull) over smart-HTTP."
    ),
    "data_app.proxy_mutation": AuditEvent(
        "data_app.proxy_mutation",
        "mutation",
        "A non-GET request was proxied into a running data app's own container via the legacy path-based proxy.",
    ),
    "db_migration.cancel": AuditEvent(
        "db_migration.cancel", "mutation", "An admin cancelled an in-progress app-state database migration job."
    ),
    "db_migration.start": AuditEvent(
        "db_migration.start", "mutation", "An admin started an app-state database migration job."
    ),
    "store.entity_builder_preview_agent": AuditEvent(
        "store.entity_builder_preview_agent",
        "mutation",
        "An admin previewed the review-agent's response while building a store entity.",
    ),
    "store.entity_builder_turn": AuditEvent(
        "store.entity_builder_turn", "mutation", "An admin exchanged one turn with the store-entity builder assistant."
    ),
    "job.enqueue": AuditEvent("job.enqueue", "mutation", "A durable worker-runtime job was enqueued."),
    "kai.session_create": AuditEvent("kai.session_create", "mutation", "A Kai chat engine session was created."),
    "kai.tickets_issue": AuditEvent(
        "kai.tickets_issue", "mutation", "Short-lived Kai session egress tickets were (re)issued."
    ),
    "mcp_source.builder_turn": AuditEvent(
        "mcp_source.builder_turn", "mutation", "An admin exchanged one turn with the MCP-source builder assistant."
    ),
    "mcp_source.oauth_disconnect": AuditEvent(
        "mcp_source.oauth_disconnect", "mutation", "An MCP source's stored OAuth connection was disconnected."
    ),
    "mcp_streamable.session_delete": AuditEvent(
        "mcp_streamable.session_delete", "mutation", "An MCP streamable-HTTP session was terminated."
    ),
    "mcp_streamable.request": AuditEvent(
        "mcp_streamable.request", "system", "A JSON-RPC request was sent over the MCP streamable-HTTP transport."
    ),
    "corporate_memory.undismiss": AuditEvent(
        "corporate_memory.undismiss", "mutation", "A caller un-dismissed a previously dismissed corporate-memory item."
    ),
    "corporate_memory.create": AuditEvent(
        "corporate_memory.create", "mutation", "A corporate-memory knowledge item was submitted."
    ),
    "corporate_memory.contradiction_create": AuditEvent(
        "corporate_memory.contradiction_create",
        "mutation",
        "An admin manually recorded a corporate-memory contradiction.",
    ),
    "corporate_memory.dismiss": AuditEvent(
        "corporate_memory.dismiss", "mutation", "A caller dismissed a corporate-memory item from their own feed."
    ),
    "corporate_memory.toggle_personal": AuditEvent(
        "corporate_memory.toggle_personal", "mutation", "A caller toggled a corporate-memory item's personal-only flag."
    ),
    "corporate_memory.vote": AuditEvent(
        "corporate_memory.vote", "mutation", "A caller voted on a corporate-memory item."
    ),
    "memory_mining.run": AuditEvent(
        "memory_mining.run", "mutation", "An admin triggered an ad-hoc corporate-memory mining run."
    ),
    "memory_mining.consent_set": AuditEvent(
        "memory_mining.consent_set", "mutation", "A user set their corporate-memory mining consent preference."
    ),
    "table_metadata.save": AuditEvent(
        "table_metadata.save", "mutation", "An admin saved hand-authored metadata for a registered table."
    ),
    "table_metadata.push": AuditEvent(
        "table_metadata.push", "mutation", "A table's metadata was pushed back to its upstream source system."
    ),
    "metric.owner_assign": AuditEvent(
        "metric.owner_assign", "mutation", "An admin assigned or replaced the owner of a business metric."
    ),
    "metric.owner_remove": AuditEvent(
        "metric.owner_remove", "mutation", "An admin removed the owner of a business metric."
    ),
    "metric.approve": AuditEvent(
        "metric.approve", "mutation", "A metric owner or admin approved a business metric under an explicit contract."
    ),
    "metric.revoke": AuditEvent(
        "metric.revoke", "mutation", "A metric owner or admin revoked the approval of a business metric."
    ),
    "decision.record": AuditEvent(
        "decision.record",
        "mutation",
        "A person with decision rights recorded a company decision, pending when it names another decider.",
    ),
    "decision.confirm": AuditEvent(
        "decision.confirm", "mutation", "The named decider confirmed a decision recorded in their name."
    ),
    "decision.reject": AuditEvent(
        "decision.reject",
        "mutation",
        "A pending company decision was rejected by its decider, withdrawn by its recorder, "
        "or rejected automatically when its decider confirmed it after its predecessor stopped being active.",
    ),
    "decision.update": AuditEvent(
        "decision.update", "mutation", "A decision owner edited a decision's title, rationale or review date."
    ),
    "decision.supersede": AuditEvent(
        "decision.supersede", "mutation", "A decision owner recorded a decision that replaces an earlier one."
    ),
    "decision.retire": AuditEvent(
        "decision.retire", "mutation", "A decision owner ended a company decision without a replacement."
    ),
    "decision.reaffirm": AuditEvent(
        "decision.reaffirm", "mutation", "A decision owner confirmed a decision still holds."
    ),
    "decision.bundle_download": AuditEvent(
        "decision.bundle_download",
        "read",
        "Someone's workspace downloaded the company decisions delivered to their agents.",
    ),
    "decision.browse": AuditEvent(
        "decision.browse", "read", "Someone listed or read company decisions, the binding choices agents follow."
    ),
    "decision_request.file": AuditEvent(
        "decision_request.file",
        "mutation",
        "Someone asked for a company decision: a person's request opens at once (or adds their vote to the same "
        "open question), an agent's lands as a draft only its person sees.",
    ),
    "decision_request.confirm": AuditEvent(
        "decision_request.confirm",
        "mutation",
        "A person confirmed a decision request their agent drafted, opening it or adding their vote to an open one.",
    ),
    "decision_request.discard": AuditEvent(
        "decision_request.discard", "mutation", "A person discarded a decision request their agent drafted."
    ),
    "decision_request.vote": AuditEvent(
        "decision_request.vote", "mutation", "Someone added their vote to an open decision request."
    ),
    "decision_request.update": AuditEvent(
        "decision_request.update",
        "mutation",
        "A requester edited a decision request's context or readings, or a decision owner moved it to another domain.",
    ),
    "decision_request.decide": AuditEvent(
        "decision_request.decide",
        "mutation",
        "A decision owner answered a decision request by recording a company decision, "
        "pending when it names another decider. Answering a memory conflict request also changes corporate "
        "memory: choosing the newer statement applies it, keeping the item rejects the proposal.",
    ),
    "decision_request.link": AuditEvent(
        "decision_request.link",
        "mutation",
        "A decision owner answered a decision request with a company decision that already existed.",
    ),
    "decision_request.decline": AuditEvent(
        "decision_request.decline", "mutation", "A decision owner closed a decision request without a decision."
    ),
    "decision_request.withdraw": AuditEvent(
        "decision_request.withdraw", "mutation", "The requester or an admin withdrew a decision request."
    ),
    "decision_request.browse": AuditEvent(
        "decision_request.browse", "read", "Someone listed or read decision requests they may see."
    ),
    "decision.people_search": AuditEvent(
        "decision.people_search",
        "read",
        "A person with decision rights searched people by name or email for the Decided by picker; names and emails came back.",
    ),
    "cant_answer_report.file": AuditEvent(
        "cant_answer_report.file",
        "mutation",
        "Someone (person or agent) filed a Can't-Answer Report saying what data or definition was missing.",
    ),
    "data_request.list": AuditEvent("data_request.list", "read", "An admin listed the Data Requests."),
    "data_request.read": AuditEvent(
        "data_request.read", "read", "An admin read one Data Request with the reports people filed into it."
    ),
    "data_request.resolve": AuditEvent(
        "data_request.resolve", "mutation", "An admin resolved a Data Request as added, a duplicate or declined."
    ),
    "data_request.start": AuditEvent(
        "data_request.start", "mutation", "An admin marked a Data Request in progress: someone is bringing the data in."
    ),
    "certification_request.file": AuditEvent(
        "certification_request.file",
        "mutation",
        "Someone (person or agent) asked for a metric or certified query to be certified, or added a vote to an open request.",
    ),
    "certification_request.vote": AuditEvent(
        "certification_request.vote", "mutation", "Someone added a vote to an open certification request."
    ),
    "certification_request.resolve": AuditEvent(
        "certification_request.resolve", "mutation", "An admin resolved a certification request."
    ),
    "metric.reference_set": AuditEvent(
        "metric.reference_set",
        "mutation",
        "A metric owner or admin coupled a business metric to a certified query's result.",
    ),
    "metric.reference_clear": AuditEvent(
        "metric.reference_clear",
        "mutation",
        "A metric owner or admin removed a business metric's certified query coupling.",
    ),
    "metric.policy_update": AuditEvent(
        "metric.policy_update",
        "mutation",
        "A metric owner or admin changed whether reports may refresh the metric's numbers when a reader opens them.",
    ),
    "certified_query.create": AuditEvent(
        "certified_query.create",
        "mutation",
        "A certified query (a parameterised SELECT answering a question) was created.",
    ),
    "certified_query.update": AuditEvent(
        "certified_query.update", "mutation", "A certified query's text, parameters or metric link was changed."
    ),
    "certified_query.refresh_policy_update": AuditEvent(
        "certified_query.refresh_policy_update",
        "mutation",
        "The owner or an admin changed whether reports refresh a certified query's numbers when a reader opens them.",
    ),
    "certified_query.delete": AuditEvent(
        "certified_query.delete", "mutation", "A certified query was deleted and its certifications were revoked."
    ),
    "certified_query.certify": AuditEvent(
        "certified_query.certify",
        "mutation",
        "A certified query was certified against a reference result by its owner or an admin.",
    ),
    "certified_query.revoke": AuditEvent(
        "certified_query.revoke", "mutation", "The certifications of a certified query were revoked."
    ),
    "certified_query.run": AuditEvent(
        "certified_query.run",
        "read",
        "A person or an agent ran a certified query as themselves and got its rows back.",
    ),
    "certified_query.owner_assign": AuditEvent(
        "certified_query.owner_assign", "mutation", "An admin assigned or replaced the owner of a certified query."
    ),
    "certified_query.owner_remove": AuditEvent(
        "certified_query.owner_remove", "mutation", "An admin removed the owner of a certified query."
    ),
    "certified_query.check_request": AuditEvent(
        "certified_query.check_request", "mutation", "An admin queued an immediate check of a certified query."
    ),
    "metric_definition.delete": AuditEvent(
        "metric_definition.delete", "mutation", "A business metric definition was deleted."
    ),
    "metric_definition.upsert": AuditEvent(
        "metric_definition.upsert", "mutation", "A business metric definition was created or updated."
    ),
    "metric_definition.import": AuditEvent(
        "metric_definition.import", "mutation", "Business metric definitions were bulk-imported from a directory."
    ),
    "my_stack.curated_toggle": AuditEvent(
        "my_stack.curated_toggle",
        "mutation",
        "A caller enabled or disabled a curated-marketplace plugin in their own stack.",
    ),
    "news_previewed": AuditEvent("news_previewed", "read", "An admin previewed a news banner draft's rendered output."),
    "observability_view.delete": AuditEvent(
        "observability_view.delete", "mutation", "A saved observability view was deleted."
    ),
    "observability_view.create": AuditEvent(
        "observability_view.create", "mutation", "A caller saved a new observability view."
    ),
    "ontology_draft.delete": AuditEvent("ontology_draft.delete", "mutation", "An ontology draft was deleted."),
    "ontology_draft.create": AuditEvent("ontology_draft.create", "mutation", "An ontology draft was created."),
    "ontology_draft.import": AuditEvent(
        "ontology_draft.import", "mutation", "Text was imported into an ontology draft via the extraction pipeline."
    ),
    "ontology_draft.save": AuditEvent("ontology_draft.save", "mutation", "An ontology draft was saved/promoted."),
    "ontology_draft.dry_run": AuditEvent(
        "ontology_draft.dry_run", "read", "An admin dry-ran ontology extraction without persisting a draft."
    ),
    "ontology_draft.update": AuditEvent("ontology_draft.update", "mutation", "An ontology draft was updated."),
    "ontology_draft.propose": AuditEvent(
        "ontology_draft.propose",
        "mutation",
        "An ontology draft was filled with a proposal drafted from a sample of documents.",
    ),
    "ontology_draft.suggestion_accept": AuditEvent(
        "ontology_draft.suggestion_accept", "mutation", "A suggested type was added to an ontology draft."
    ),
    "ontology_draft.suggestion_dismiss": AuditEvent(
        "ontology_draft.suggestion_dismiss", "mutation", "A suggested type was dismissed from an ontology draft."
    ),
    "ontology_draft.suggestion_restore": AuditEvent(
        "ontology_draft.suggestion_restore", "mutation", "A dismissed suggested type was put back on an ontology draft."
    ),
    "data_package.builder_turn": AuditEvent(
        "data_package.builder_turn", "mutation", "An admin exchanged one turn with the data-package builder assistant."
    ),
    "data_package.quality_report.set": AuditEvent(
        "data_package.quality_report.set",
        "mutation",
        "An externally computed quality report was stored for a data package, replacing the previous one.",
    ),
    "data_package.quality_report.delete": AuditEvent(
        "data_package.quality_report.delete", "mutation", "A data package's stored quality report was removed."
    ),
    "package_access_request.create": AuditEvent(
        "package_access_request.create",
        "mutation",
        "A reader asked for access to restricted tables of a data package through the operator's configured destination.",
    ),
    "package_access_request.deliver": AuditEvent(
        "package_access_request.deliver",
        "mutation",
        "One delivery attempt of a data package access request to the operator's webhook, with its outcome.",
    ),
    "package_access_request.decide": AuditEvent(
        "package_access_request.decide",
        "mutation",
        "The operator's approval process reported a decision on a data package access request; the request was "
        "closed and no access was granted.",
    ),
    "access_requests.webhook_secret.update": AuditEvent(
        "access_requests.webhook_secret.update",
        "mutation",
        "The signing secret of the access request webhook was set or removed.",
    ),
    "access_requests.webhook_secret.read": AuditEvent(
        "access_requests.webhook_secret.read",
        "read",
        "Whether the access request webhook has a signing secret was read.",
    ),
    "prompt.delete": AuditEvent(
        "prompt.delete", "mutation", "An admin-authored system prompt override was reset to its default."
    ),
    "prompt.bind_git": AuditEvent(
        "prompt.bind_git", "mutation", "A system prompt was bound to a git-tracked source file."
    ),
    "prompt.preview": AuditEvent("prompt.preview", "read", "An admin previewed a system prompt's rendered output."),
    "prompt.source_set": AuditEvent(
        "prompt.source_set", "mutation", "A system prompt's authoring source was changed (inline vs. git-bound)."
    ),
    "prompt.update": AuditEvent("prompt.update", "mutation", "An admin-authored system prompt override was updated."),
    "semantic_model.delete": AuditEvent("semantic_model.delete", "mutation", "A semantic model document was deleted."),
    "semantic_source.delete": AuditEvent("semantic_source.delete", "mutation", "A semantic-layer source was deleted."),
    "semantic_model.create": AuditEvent("semantic_model.create", "mutation", "A semantic model document was created."),
    "semantic_source.create": AuditEvent(
        "semantic_source.create", "mutation", "A semantic-layer source was registered."
    ),
    "semantic_source.sync": AuditEvent(
        "semantic_source.sync", "mutation", "A semantic-layer source was manually synced."
    ),
    "semantic_source.preview": AuditEvent(
        "semantic_source.preview", "read", "The models a semantic-layer source would import were previewed."
    ),
    "semantic_model.validate_query": AuditEvent(
        "semantic_model.validate_query",
        "read",
        "A SQL query was validated against a semantic model's constraints without executing it.",
    ),
    "semantic_model.update": AuditEvent("semantic_model.update", "mutation", "A semantic model document was updated."),
    "semantic_source.update": AuditEvent(
        "semantic_source.update", "mutation", "A semantic-layer source's configuration was updated."
    ),
    "semantic_source.secret.set": AuditEvent(
        "semantic_source.secret.set", "mutation", "A semantic-layer git source's vault-stored token was set/rotated."
    ),
    "semantic_source.secret.delete": AuditEvent(
        "semantic_source.secret.delete", "mutation", "A semantic-layer git source's vault-stored token was removed."
    ),
    "settings.dataset_update": AuditEvent(
        "settings.dataset_update", "mutation", "A caller's default dataset preference was updated."
    ),
    "connection.access_request.create": AuditEvent(
        "connection.access_request.create",
        "mutation",
        "A person asked the admins for access to a registered connection.",
    ),
    "connection.access_request.decide": AuditEvent(
        "connection.access_request.decide",
        "mutation",
        "An admin approved or declined a request for access to a connection.",
    ),
    "share_request.decide": AuditEvent(
        "share_request.decide", "mutation", "An admin approved or denied a pending share request."
    ),
    "agent.share_added": AuditEvent(
        "agent.share_added",
        "mutation",
        "A group gained access to an agent without a share request (owner, admin share, or Access page).",
    ),
    "agent.share_removed": AuditEvent(
        "agent.share_removed", "mutation", "A group lost access to an agent (owner, admin share, or Access page)."
    ),
    "share_request.approved": AuditEvent(
        "share_request.approved", "mutation", "A request to share an agent with a group was approved."
    ),
    "share_request.rejected": AuditEvent(
        "share_request.rejected", "mutation", "A request to share an agent with a group was declined."
    ),
    "share_request.acknowledged": AuditEvent(
        "share_request.acknowledged", "mutation", "An owner saw that a request to share their agent was declined."
    ),
    "share_request.withdrawn": AuditEvent(
        "share_request.withdrawn",
        "mutation",
        "An owner withdrew a share request before an admin decided it.",
    ),
    "sharing.state_update": AuditEvent(
        "sharing.state_update", "mutation", "A resource's sharing state (which groups can see it) was updated."
    ),
    "slack.command_received": AuditEvent(
        "slack.command_received", "system", "A Slack slash command was received and dispatched."
    ),
    "slack.event_received": AuditEvent(
        "slack.event_received", "system", "A Slack Events API callback was received and dispatched."
    ),
    "teams.activity_received": AuditEvent(
        "teams.activity_received", "system", "A Microsoft Teams activity was received and dispatched."
    ),
    "library.membership_added": AuditEvent(
        "library.membership_added",
        "mutation",
        "A caller added a Library row to their agents' stack through the unified Library surface.",
    ),
    "library.membership_removed": AuditEvent(
        "library.membership_removed",
        "mutation",
        "A caller removed a Library row from their agents' stack through the unified Library surface.",
    ),
    "stack.artefact_remove": AuditEvent(
        "stack.artefact_remove", "mutation", "A knowledge artifact was removed from a caller's stack."
    ),
    "stack.unsubscribe": AuditEvent(
        "stack.unsubscribe", "mutation", "A caller unsubscribed from a resource in their stack."
    ),
    "stack.artefact_add": AuditEvent(
        "stack.artefact_add", "mutation", "A knowledge artifact was added to a caller's stack."
    ),
    "stack.subscribe": AuditEvent(
        "stack.subscribe", "mutation", "A caller subscribed to a resource (e.g. a data package) in their stack."
    ),
    "store.entity_dryrun": AuditEvent(
        "store.entity_dryrun", "read", "A store entity submission was dry-run validated without being created."
    ),
    "store.entity_preview": AuditEvent(
        "store.entity_preview", "read", "A store entity submission was previewed without being created."
    ),
    "dismiss_store_lint_finding": AuditEvent(
        "dismiss_store_lint_finding", "mutation", "An admin dismissed a store-lint finding."
    ),
    "telegram.unlink": AuditEvent("telegram.unlink", "mutation", "A caller unlinked their Telegram account."),
    "token.admin_revoke": AuditEvent(
        "token.admin_revoke", "mutation", "An admin revoked another user's personal access token."
    ),
    "cover_image.upload": AuditEvent(
        "cover_image.upload", "mutation", "An admin uploaded a cover image for a data package or memory domain."
    ),
    "welcome_template.reset": AuditEvent(
        "welcome_template.reset", "mutation", "The welcome-banner template was reset to its default."
    ),
    "welcome_template.preview": AuditEvent(
        "welcome_template.preview", "read", "An admin previewed the welcome banner's rendered output."
    ),
    "welcome_template.update": AuditEvent(
        "welcome_template.update", "mutation", "The welcome-banner template was updated."
    ),
    "mcp_oauth.consent_decision": AuditEvent(
        "mcp_oauth.consent_decision", "auth", "A user approved or denied an MCP OAuth client's consent request."
    ),
    "mcp_oauth.refresh_reuse": AuditEvent(
        "mcp_oauth.refresh_reuse",
        "auth",
        "An MCP OAuth client presented a refresh token it had already exchanged; grant_ended says whether "
        "its grant was ended.",
    ),
    "auth.magic_link_sent": AuditEvent("auth.magic_link_sent", "auth", "A sign-in magic link was minted and mailed."),
    "password_reset_requested": AuditEvent("password_reset_requested", "auth", "A password-reset link was requested."),
    "logout": AuditEvent("logout", "auth", "A user signed out."),
    # -- Wave 2 -- Task 2: reads and WebSocket routes join the ratchet --------
    # New actions for sensitive GET routes that were still completely
    # unaudited (READ_POSTURE, src/audit_posture.py) -- everything else
    # sensitive reuses an action already cataloged above. Two of these
    # (adoption.kpis, adoption.user_kpis) plus mcp_oauth.connect were ALREADY
    # being written by live code before this task (via a positional `action`
    # argument the catalog literal-scan can't see), just never registered
    # here -- a pre-existing catalog gap this task closes in passing rather
    # than filing a follow-up for a one-line fix.
    "adoption.kpis": AuditEvent(
        "adoption.kpis", "read", "An admin viewed the adoption dashboard's global KPI summary."
    ),
    "adoption.user_kpis": AuditEvent("adoption.user_kpis", "read", "An admin viewed one user's adoption KPI summary."),
    "session_analysis.extraction_view": AuditEvent(
        "session_analysis.extraction_view",
        "read",
        "An admin opened the extraction-disclosure panel for one conversation "
        "— a reconstructed, clipped transcript of another user's "
        "conversation, alongside its stored facets.",
    ),
    "session_analysis.facets_browse": AuditEvent(
        "session_analysis.facets_browse",
        "read",
        "An admin read the per-conversation session-analysis drill-through "
        "(cross-user conversation summaries and verdicts).",
    ),
    "admin.sessions_browse": AuditEvent(
        "admin.sessions_browse", "read", "An admin browsed the cross-user session browser's data grid."
    ),
    "admin.session_annotated": AuditEvent(
        "admin.session_annotated",
        "mutation",
        "An admin recorded a human judgment on a session (tags, note, review state, rating).",
    ),
    "admin.session_view_saved": AuditEvent(
        "admin.session_view_saved",
        "mutation",
        "An admin saved a named filter set on the sessions browser.",
    ),
    "admin.session_view_deleted": AuditEvent(
        "admin.session_view_deleted",
        "mutation",
        "An admin deleted a saved sessions-browser view.",
    ),
    "admin.session_annotation_cleared": AuditEvent(
        "admin.session_annotation_cleared",
        "mutation",
        "An admin removed a session's annotation entirely — distinct from clearing its fields, "
        "which leaves a row saying somebody looked and decided nothing.",
    ),
    "admin.sessions_search": AuditEvent(
        "admin.sessions_search",
        "read",
        "An admin searched session transcripts from the session browser. Distinct "
        "from `admin.sessions_browse` because this one READS conversation text off "
        "disk and returns snippets of it, rather than only the summary counters.",
    ),
    "admin.agents_browse": AuditEvent(
        "admin.agents_browse",
        "read",
        "An admin opened the cross-owner agent inventory (/admin/agents or GET /api/admin/agents).",
    ),
    "admin.agent_tools_inspect": AuditEvent(
        "admin.agent_tools_inspect",
        "read",
        "An admin looked up which passthrough tools a named person would have on an agent "
        "(GET /api/admin/agents/{agent_id}/tools). Read-only: no run, token or upstream call is made.",
    ),
    "admin.user_sessions_read": AuditEvent(
        "admin.user_sessions_read", "read", "An admin read a specific user's session list."
    ),
    "agent.session.artifact_download": AuditEvent(
        "agent.session.artifact_download", "read", "An agent-API session's harvested artifact was downloaded."
    ),
    "agent.job_read": AuditEvent(
        "agent.job_read",
        "read",
        "A background agent-response job's status/result was read by its owner (GET /api/v1/jobs/{job_id}).",
    ),
    "chat.session.admin_list": AuditEvent(
        "chat.session.admin_list", "read", "An admin listed every currently-live chat session across all users."
    ),
    "chat.session_file.download": AuditEvent(
        "chat.session_file.download", "read", "A file inside a chat sandbox session was downloaded."
    ),
    "collection.file_download": AuditEvent(
        "collection.file_download", "read", "A collection file's raw bytes were downloaded."
    ),
    "collection.file_preview": AuditEvent("collection.file_preview", "read", "A collection file was previewed."),
    "collection.search": AuditEvent("collection.search", "read", "The caller's accessible collections were searched."),
    "knowledge.search": AuditEvent(
        "knowledge.search",
        "read",
        "A combined search ran across documents, the knowledge base, and the table catalog.",
    ),
    "chat.past_conversations.search": AuditEvent(
        "chat.past_conversations.search",
        "read",
        "A person, or the assistant on their behalf, searched the person's own earlier web chat conversations.",
    ),
    "source_access.refused": AuditEvent(
        "source_access.refused",
        "read",
        "A source-native (passthrough) data request was refused with a structured reason.",
    ),
    "source_access.token_refresh_failed": AuditEvent(
        "source_access.token_refresh_failed",
        "auth",
        "Renewing a user's delegated source credential failed (revoked grant, or the provider was unreachable).",
    ),
    "source_access.credential_rejected": AuditEvent(
        "source_access.credential_rejected",
        "auth",
        "The source rejected a user's delegated credential during a read; params.marked says whether it was marked expired.",
    ),
    "source_access.materialize_skipped": AuditEvent(
        "source_access.materialize_skipped",
        "system",
        "A scheduled materialization of a BigQuery table was skipped because BigQuery reads as each person (passthrough).",
    ),
    "source_access.connect": AuditEvent(
        "source_access.connect",
        "auth",
        "A user connected their own source account (e.g. Google for BigQuery passthrough) after a verified identity match, through the connect flow or Google sign-in.",
    ),
    "source_access.connect_refused": AuditEvent(
        "source_access.connect_refused",
        "auth",
        "A user's attempt to connect their own source account, through the connect flow or Google sign-in, was refused (identity mismatch, cross-session or replayed state).",
    ),
    "source_access.session_private": AuditEvent(
        "source_access.session_private",
        "mutation",
        "A chat session became private to its starter before its first read under their own source credential.",
    ),
    "source_access.disconnect": AuditEvent(
        "source_access.disconnect",
        "mutation",
        "A user disconnected their own source account; the stored credential was deleted and revoked best effort.",
    ),
    "mcp_oauth.connect": AuditEvent(
        "mcp_oauth.connect", "auth", "A user completed an MCP source's OAuth authorization-code exchange."
    ),
    "memory.admin_audit_read": AuditEvent(
        "memory.admin_audit_read", "read", "An admin read the corporate-memory governance audit trail."
    ),
    "memory.signals_browse": AuditEvent(
        "memory.signals_browse",
        "read",
        "An admin read memory signals: cross-user verbatim conversation quotes.",
    ),
    "memory.proposals_browse": AuditEvent(
        "memory.proposals_browse",
        "read",
        "A reviewer read memory proposals, including cross-user conversation quotes as evidence.",
    ),
    "memory.evidence_opened": AuditEvent(
        "memory.evidence_opened",
        "read",
        "A person opened the source card behind a sentence of a Brain Page, or the conversation it links to, or was refused it.",
    ),
    "memory.user_summary_read": AuditEvent(
        "memory.user_summary_read", "read", "An admin read the counts of one person's personal memory."
    ),
    "memory.user_erase": AuditEvent("memory.user_erase", "mutation", "An admin erased one person's personal memory."),
    "memory.sensitive_notes_screen": AuditEvent(
        "memory.sensitive_notes_screen",
        "mutation",
        "An admin screened automatically saved personal notes for sensitive topics; params hold counts, never text.",
    ),
    "memory.sensitive_note_archive": AuditEvent(
        "memory.sensitive_note_archive",
        "mutation",
        "A screen took one automatically saved personal note out of use; params name its category, never its text.",
    ),
    "knowledge_repository.created": AuditEvent(
        "knowledge_repository.created",
        "mutation",
        "A person created their own Personal Knowledge Repository; params count its Local-Only Paths, never name them.",
    ),
    "knowledge_repository.deleted": AuditEvent(
        "knowledge_repository.deleted", "mutation", "A person deleted their own Personal Knowledge Repository."
    ),
    "knowledge_repository.erased": AuditEvent(
        "knowledge_repository.erased",
        "mutation",
        "An admin erased one person's Personal Knowledge Repository without reading it.",
    ),
    "knowledge_repository.pushed": AuditEvent(
        "knowledge_repository.pushed",
        "mutation",
        "A person pushed to their own Personal Knowledge Repository; params carry SHAs, counts and sizes, never paths.",
    ),
    "knowledge_repository.push_refused": AuditEvent(
        "knowledge_repository.push_refused",
        "mutation",
        "A push to a Personal Knowledge Repository was refused by its checks (Local-Only Path, secret file, ref, size); "
        "params carry the refusal code, never a path.",
    ),
    "knowledge_repository.fetched": AuditEvent(
        "knowledge_repository.fetched",
        "read",
        "A person fetched (cloned or pulled) their own Personal Knowledge Repository over git smart-HTTP.",
    ),
    "knowledge_repository.local_only_paths_set": AuditEvent(
        "knowledge_repository.local_only_paths_set",
        "mutation",
        "A person replaced the Local-Only Paths of their own repository; params count them, never name them.",
    ),
    "knowledge_repository.searched": AuditEvent(
        "knowledge_repository.searched",
        "read",
        "A person searched their own Personal Knowledge Repository; params count the hits and say whether it was "
        "in a chat session, never the query or a path.",
    ),
    "knowledge_repository.file_read": AuditEvent(
        "knowledge_repository.file_read",
        "read",
        "A person read one file of their own Personal Knowledge Repository; params count characters, never the path.",
    ),
    "knowledge_repository.links_read": AuditEvent(
        "knowledge_repository.links_read",
        "read",
        "A person read the links and backlinks of one note of their own repository; params count them, never paths.",
    ),
    "knowledge_repository.shared_listed": AuditEvent(
        "knowledge_repository.shared_listed",
        "read",
        "A person listed whose Personal Knowledge Repositories share notes with them; params count the owners and "
        "name their user ids, never a path.",
    ),
    "knowledge_repository.shared_searched": AuditEvent(
        "knowledge_repository.shared_searched",
        "read",
        "A person searched the notes others share with them; one row per owner whose notes were shown, with the "
        "path, admitting principal and commit of every hit, and a hash of the query, never the query text.",
    ),
    "knowledge_repository.shared_read": AuditEvent(
        "knowledge_repository.shared_read",
        "read",
        "A person read one note another person shares with them; params name the owner, the path, the principal "
        "that admitted them and the commit.",
    ),
    "knowledge_repository.shares_listed": AuditEvent(
        "knowledge_repository.shares_listed",
        "read",
        "A person listed what they share from their own Personal Knowledge Repository and with whom.",
    ),
    "knowledge_repository.share_reads_read": AuditEvent(
        "knowledge_repository.share_reads_read",
        "read",
        "A person read who was shown which of their shared notes, and when; never what the readers searched for.",
    ),
    "knowledge_repository.share_stopped": AuditEvent(
        "knowledge_repository.share_stopped",
        "mutation",
        "A person stopped one of their shares, for everyone or for one person or group, from Agnes; params name "
        "the share's glob, the principal stopped, the surface and whether the vault is written back.",
    ),
    "knowledge_repository.share_stop_cleared": AuditEvent(
        "knowledge_repository.share_stop_cleared",
        "mutation",
        "A person cleared a stop on one of their shares when sharing it again from their vault; params name the "
        "share's glob and the principal.",
    ),
    "knowledge_repository.metadata_read": AuditEvent(
        "knowledge_repository.metadata_read",
        "read",
        "An admin read the counts and sizes of every Personal Knowledge Repository; no content and no paths.",
    ),
    "knowledge_repository.lease_acquired": AuditEvent(
        "knowledge_repository.lease_acquired",
        "mutation",
        "A person took or renewed the writer lease of their own repository; params carry the holder kind, the "
        "generation and whether an expired lease was taken over, never the token or the holder's label.",
    ),
    "knowledge_repository.lease_renewed": AuditEvent(
        "knowledge_repository.lease_renewed",
        "mutation",
        "A person extended the writer lease they hold on their own repository; params carry the generation.",
    ),
    "knowledge_repository.capture_backfill_started": AuditEvent(
        "knowledge_repository.capture_backfill_started",
        "mutation",
        "A person started reading the unread pages of their own Personal Knowledge Repository into their personal notes.",
    ),
    "knowledge_repository.lease_released": AuditEvent(
        "knowledge_repository.lease_released",
        "mutation",
        "A person gave back, or force-released, the writer lease of their own repository; params carry the "
        "generation and whether it was forced.",
    ),
    "memory.changes_browse": AuditEvent(
        "memory.changes_browse",
        "read",
        "A person read what the Brain learned: the changes to company memory they may see, with their reasons.",
    ),
    "memory.items_browse": AuditEvent(
        "memory.items_browse",
        "read",
        "A reviewer read the corporate memory item store.",
    ),
    "memory.proposal_decide": AuditEvent(
        "memory.proposal_decide",
        "mutation",
        "A memory proposal was approved or rejected, by a reviewer, by a decision owner answering a memory "
        "conflict request, or automatically by the approval policy for a contradiction its owner resolved or "
        "a new item the checks showed was already known; an approval changed the item store.",
    ),
    "memory.proposal_statement_edited": AuditEvent(
        "memory.proposal_statement_edited",
        "mutation",
        "A reviewer rewrote the statement of a waiting memory proposal; its drafted checks were retired and queued again.",
    ),
    "memory.proposal_cosign": AuditEvent(
        "memory.proposal_cosign",
        "mutation",
        "A domain curator co-signed a waiting memory proposal that names several domains, recording that it looks "
        "right for one domain they curate; an admin still decides it.",
    ),
    "memory.proposals_merged": AuditEvent(
        "memory.proposals_merged",
        "mutation",
        "A reviewer merged one waiting memory proposal into another: the kept proposal took both evidence sets "
        "and a combined statement, and the other closed as merged.",
    ),
    "memory.autopilot_run": AuditEvent(
        "memory.autopilot_run",
        "mutation",
        "An admin let Agnes judge open memory proposals now: approved ones were stored by Agnes, rejected ones "
        "closed with a reason, and conflicts were held for people.",
    ),
    "memory.reach_widening_run": AuditEvent(
        "memory.reach_widening_run",
        "mutation",
        "An admin widened company memory kept for a group to everyone under Brain autopilot, or listed what "
        "would widen in a dry run; items in a sensitive domain, holding a secret or from a private conversation "
        "kept their reach.",
    ),
    "memory.reach_widened": AuditEvent(
        "memory.reach_widened",
        "mutation",
        "One memory item got a revision that reaches everyone instead of a group, or one open memory proposal "
        "kept for a group was proposed for everyone, by an admin's reach widening under Brain autopilot.",
    ),
    "memory.proposal_retargeted": AuditEvent(
        "memory.proposal_retargeted",
        "mutation",
        "An admin moved a semantic-layer proposal to memory: the semantic proposal closed and a memory proposal opened.",
    ),
    "memory.evidence_superseded": AuditEvent(
        "memory.evidence_superseded",
        "mutation",
        "A conversation re-read at a newer signal prompt version, or a later capture of a conversation that kept "
        "going, withdrew the proposal evidence it no longer supports and re-pointed the rest to the new signals; "
        "or evidence kept by its quote gave way to evidence from the same conversation that a stored signal backs.",
    ),
    "memory.evidence_kept": AuditEvent(
        "memory.evidence_kept",
        "mutation",
        "A conversation re-read did not find a lesson again, but the proposal evidence's quote is still in the "
        "conversation word for word, so the evidence was kept instead of withdrawn.",
    ),
    "memory.evidence_restored": AuditEvent(
        "memory.evidence_restored",
        "mutation",
        "An operator restored proposal evidence that a conversation re-read had withdrawn, because its quote is "
        "still in the conversation word for word.",
    ),
    "memory.source_gap_promoted": AuditEvent(
        "memory.source_gap_promoted",
        "mutation",
        "An admin promoted a source gap found in conversation into a memory or semantic-layer proposal for review.",
    ),
    "memory.open_question_answered": AuditEvent(
        "memory.open_question_answered",
        "mutation",
        "An admin answered an open knowledge question; the answer was recorded as a memory signal for review.",
    ),
    "memory.open_question_draft": AuditEvent(
        "memory.open_question_draft",
        "mutation",
        "An admin asked Agnes to draft an answer to an open knowledge question; one model call, nothing stored.",
    ),
    "memory.open_question_resolved": AuditEvent(
        "memory.open_question_resolved",
        "mutation",
        "An admin decided an open knowledge question in one step, as a memory signal for review, a company "
        "decision that closed it, or a note proposed on a metric; params name the destination and how many "
        "askers were told.",
    ),
    "memory.improvements_read": AuditEvent(
        "memory.improvements_read",
        "read",
        "An admin read what was improved in a period: decisions made, items approved and questions closed.",
    ),
    "memory.question_offer_requested": AuditEvent(
        "memory.question_offer_requested",
        "mutation",
        "A person's web chat asked, after a finished turn, whether to offer them an open knowledge question; params "
        "say whether one was offered.",
    ),
    "memory.question_offer_answered": AuditEvent(
        "memory.question_offer_answered",
        "mutation",
        "A person answered an open knowledge question offered to them in chat; the answer was recorded as a memory "
        "signal for review.",
    ),
    "memory.question_offer_declined": AuditEvent(
        "memory.question_offer_declined",
        "mutation",
        "A person said an open knowledge question offered to them in chat is not for them.",
    ),
    "decision.offer_requested": AuditEvent(
        "decision.offer_requested",
        "mutation",
        "A person's web chat asked, after a finished turn, whether to offer them a decision card on something the company knowledge has not settled; params say whether one was offered.",
    ),
    "decision.offer_opened": AuditEvent(
        "decision.offer_opened",
        "mutation",
        "A person opened a decision card for one open item from a link, Claude Code or their list of open items.",
    ),
    "decision.offer_answered": AuditEvent(
        "decision.offer_answered",
        "mutation",
        "A person answered a decision card with one of its readings; params name the reading and the outcome (settled or disagreed).",
    ),
    "decision.offer_not_sure": AuditEvent(
        "decision.offer_not_sure",
        "mutation",
        "A person said they do not know the answer to a decision card.",
    ),
    "decision.offer_not_me": AuditEvent(
        "decision.offer_not_me",
        "mutation",
        "A person said a decision card is not for them.",
    ),
    "decision.offer_forwarded": AuditEvent(
        "decision.offer_forwarded",
        "mutation",
        "A person forwarded a decision card to a colleague they picked; the colleague sees it under their next Agnes chat answer and in the chat app they linked, and the inbox keeps a record.",
    ),
    "decision.offers_preference": AuditEvent(
        "decision.offers_preference",
        "mutation",
        "A person turned decision cards on or off for themselves.",
    ),
    "decision.offer_shown_claude_code": AuditEvent(
        "decision.offer_shown_claude_code",
        "mutation",
        "The Claude Code hook showed a person a decision card in a session.",
    ),
    "decision.open_items_read": AuditEvent(
        "decision.open_items_read",
        "read",
        "A person listed the open items they may settle.",
    ),
    "decision.offer_read": AuditEvent(
        "decision.offer_read",
        "read",
        "A person read one of their decision cards, with the company statements and colleague notes it compares.",
    ),
    "decision.offer_people_read": AuditEvent(
        "decision.offer_people_read",
        "read",
        "A person read the colleagues who may know the answer to one of their decision cards, with each one's name, title and reason.",
    ),
    "user.question_offers.update": AuditEvent(
        "user.question_offers.update",
        "mutation",
        "A user turned offers of open knowledge questions in chat on or off for themselves.",
    ),
    "memory.question_ask_answered": AuditEvent(
        "memory.question_ask_answered",
        "mutation",
        "A person answered an open knowledge question they were asked; any look-alikes they marked were merged "
        "first and the answer was recorded as a memory signal for review.",
    ),
    "memory.question_ask_passed": AuditEvent(
        "memory.question_ask_passed",
        "mutation",
        "A person said they were not the one to answer an open knowledge question they were asked.",
    ),
    "memory.question_ask_passed_to_owners": AuditEvent(
        "memory.question_ask_passed_to_owners",
        "mutation",
        "A curator asked the Decision Owners of an open knowledge question's domain to decide it, as a Decision "
        "Request.",
    ),
    "memory.proposal_passed_to_owners": AuditEvent(
        "memory.proposal_passed_to_owners",
        "mutation",
        "A curator asked the Decision Owners of a memory proposal's domains to decide it.",
    ),
    "memory.question_ask_dismissed": AuditEvent(
        "memory.question_ask_dismissed",
        "mutation",
        "A person dismissed an open knowledge question they were asked.",
    ),
    "memory.open_question_dismissed": AuditEvent(
        "memory.open_question_dismissed",
        "mutation",
        "An admin dismissed an open knowledge question.",
    ),
    "memory.open_question_reopened": AuditEvent(
        "memory.open_question_reopened",
        "mutation",
        "An admin reopened an answered or dismissed open knowledge question.",
    ),
    "memory.open_questions_merged": AuditEvent(
        "memory.open_questions_merged",
        "mutation",
        "An admin merged open knowledge questions into one group.",
    ),
    "memory.open_question_split": AuditEvent(
        "memory.open_question_split",
        "mutation",
        "An admin split an open knowledge question out of its group.",
    ),
    "memory.open_question_unsplit": AuditEvent(
        "memory.open_question_unsplit",
        "mutation",
        "An admin let a split-out open knowledge question group with its paraphrases again.",
    ),
    "memory.open_question_domain_set": AuditEvent(
        "memory.open_question_domain_set",
        "mutation",
        "An admin set or cleared the owning domain of an open knowledge question's group.",
    ),
    "memory.source_gap_domain_set": AuditEvent(
        "memory.source_gap_domain_set",
        "mutation",
        "An admin set or cleared the domain of an open source gap, which decides the curators it reaches.",
    ),
    "memory.open_question_domains_confirmed": AuditEvent(
        "memory.open_question_domains_confirmed",
        "mutation",
        "An admin confirmed the suggested domains of open knowledge questions, so their curators see them.",
    ),
    "memory.source_gap_domains_confirmed": AuditEvent(
        "memory.source_gap_domains_confirmed",
        "mutation",
        "An admin confirmed the suggested domains of open source gaps.",
    ),
    "memory.source_gaps_merged": AuditEvent(
        "memory.source_gaps_merged",
        "mutation",
        "An admin merged open source gaps into one, which kept the conversations of all of them.",
    ),
    "memory.item_retire": AuditEvent(
        "memory.item_retire",
        "mutation",
        "A reviewer retired a memory item.",
    ),
    "memory.item_dismissed": AuditEvent(
        "memory.item_dismissed",
        "mutation",
        "A person dismissed a memory item they receive; it stops reaching them and no one else.",
    ),
    "memory.item_restored": AuditEvent(
        "memory.item_restored",
        "mutation",
        "A person restored a memory item they had dismissed.",
    ),
    "memory.item_reported": AuditEvent(
        "memory.item_reported",
        "mutation",
        "A person reported a problem with a memory item they receive; it was recorded as a correction signal.",
    ),
    "knowledge_report.sent": AuditEvent(
        "knowledge_report.sent",
        "mutation",
        "A person reported a problem with a Knowledge item, asked for a decision about it, or asked for it to be defined.",
    ),
    "knowledge_report.resolved": AuditEvent(
        "knowledge_report.resolved",
        "mutation",
        "A person marked a Knowledge report sent to them as resolved.",
    ),
    "knowledge_report.browse": AuditEvent(
        "knowledge_report.browse",
        "read",
        "A person read the open Knowledge reports sent to them about one item: reporters' names and notes.",
    ),
    "knowledge_topic.browse": AuditEvent(
        "knowledge_topic.browse",
        "read",
        "A person listed the Knowledge topics they may see, with the definitions, decisions and memory items in each.",
    ),
    "memory_check.browse": AuditEvent(
        "memory_check.browse",
        "read",
        "A reviewer read memory checks and their runs.",
    ),
    "memory_check.evaluation_requested": AuditEvent(
        "memory_check.evaluation_requested",
        "mutation",
        "A reviewer put a checked memory proposal back in the queue to be evaluated again.",
    ),
    "sharepoint_connection.labels_read": AuditEvent(
        "sharepoint_connection.labels_read",
        "read",
        "An admin read which SharePoint files of a connection carry which sensitivity labels (item ids and label "
        "ids only, no names or paths).",
    ),
    "sharepoint.access_status_read": AuditEvent(
        "sharepoint.access_status_read",
        "read",
        "An admin read a SharePoint connection's document-permission status (permission walks, ACL Sets, "
        "ignored entries, membership snapshots, readiness).",
    ),
    "sharepoint_connection.acl_snapshot_read": AuditEvent(
        "sharepoint_connection.acl_snapshot_read",
        "read",
        "An admin read a SharePoint connection's captured ACL-permissions snapshot "
        "(who SharePoint itself says can see each scope) — informational metadata, "
        "independent of access_mode.",
    ),
    "sharepoint_connection.certificate_read": AuditEvent(
        "sharepoint_connection.certificate_read",
        "read",
        "An admin read a SharePoint connection's certificate metadata (never the private key).",
    ),
    "sharepoint_connection.certificate_generate": AuditEvent(
        "sharepoint_connection.certificate_generate",
        "mutation",
        "An admin had the server generate a SharePoint connection's certificate and key; the key stays in the vault.",
    ),
    "sharepoint_connection.changes_read": AuditEvent(
        "sharepoint_connection.changes_read",
        "read",
        "An admin read a SharePoint connection's observed content-changes feed.",
    ),
    "sharepoint_connection.scopes_read": AuditEvent(
        "sharepoint_connection.scopes_read", "read", "An admin read a SharePoint connection's configured scopes."
    ),
    "sharepoint_site.list": AuditEvent(
        "sharepoint_site.list", "read", "A site registrar listed the sites registered on a SharePoint connection."
    ),
    "sharepoint_connection.tree_browse": AuditEvent(
        "sharepoint_connection.tree_browse",
        "read",
        "An admin browsed a SharePoint connection's site/drive/folder tree.",
    ),
    "sharepoint_connection.tree_search": AuditEvent(
        "sharepoint_connection.tree_search", "read", "An admin searched a SharePoint connection's folder tree."
    ),
    "sharepoint_connection.split_plan_read": AuditEvent(
        "sharepoint_connection.split_plan_read",
        "read",
        "An admin previewed how a SharePoint connection's site would split into several sibling connections.",
    ),
    "sharepoint_connection.shard_plan_read": AuditEvent(
        "sharepoint_connection.shard_plan_read",
        "read",
        "An admin previewed how the automatic parallel crawl would shard a SharePoint connection's site "
        "(2026-09-03 auto-parallel-crawl design). Same disclosure class as split_plan_read: folder counts, "
        "never document content.",
    ),
    "sharepoint_connection.completeness_read": AuditEvent(
        "sharepoint_connection.completeness_read",
        "read",
        "An admin ran a SharePoint connection's completeness check (expected vs. indexed document counts "
        "per scope/folder). Same disclosure class as split_plan_read: folder names and document counts, "
        "never document content.",
    ),
    "source_connection.tables_discover": AuditEvent(
        "source_connection.tables_discover",
        "read",
        "An admin browsed a connected source's discoverable tables before registering any.",
    ),
    "sso.config_read": AuditEvent(
        "sso.config_read", "read", "An admin read the SSO configuration's status (never the client secret)."
    ),
    "sso.identities_list": AuditEvent(
        "sso.identities_list", "read", "An admin listed every linked external identity across all users."
    ),
    "table_registry.discover_preview": AuditEvent(
        "table_registry.discover_preview",
        "read",
        "An admin previewed auto-discoverable tables without registering any.",
    ),
    # Wave 2 — Task 3 (the three surfaces that wrote nothing: apps-runner
    # container lifecycle report-back, the data-app subdomain proxy's
    # windowed access log, and the notifications WS connect/reject events).
    "data_app.container_up": AuditEvent(
        "data_app.container_up",
        "mutation",
        "apps-runner started (or replaced) a data app's container. Reported "
        "best-effort by the runner sidecar, which holds no database "
        "access of its own — see services/apps_runner/audit_report.py.",
    ),
    "data_app.container_stop": AuditEvent(
        "data_app.container_stop",
        "mutation",
        "apps-runner stopped (paused or removed) a data app's container. Reported best-effort by the runner sidecar.",
    ),
    "data_app.container_resume": AuditEvent(
        "data_app.container_resume",
        "mutation",
        "apps-runner unpaused a data app's container. Reported best-effort "
        "by the runner sidecar — this event had no control-plane "
        "counterpart at all before this task, which is why it was invisible.",
    ),
    "data_app.access": AuditEvent(
        "data_app.access",
        "read",
        "An end user's traffic reached a deployed data app, on its subdomain or under /apps/<slug>/ "
        "on the main origin. One row per (user, app) per 15-minute window, not per request — see "
        "app/data_apps_subdomain.py.",
    ),
    "data_app.screenshot": AuditEvent(
        "data_app.screenshot",
        "system",
        "The server finished one job taking the app screenshot of a hosted data app after a deployment: "
        "stored, skipped, failed or cancelled. One row per job outcome under the system actor, with the app id, "
        "the deployment id and the outcome; the job's own requests to the app write no data_app.access rows.",
    ),
    "data_app.viewer_query": AuditEvent(
        "data_app.viewer_query",
        "read",
        "A hosted data app in viewer mode (data_identity='viewer') queried "
        "Agnes AS ITS VIEWER with the per-request viewer token. Attributed to "
        "the viewer, one row per (viewer, app) per 15-minute window — see "
        "app/auth/data_app_viewer.py.",
    ),
    "data_app.data_identity_changed": AuditEvent(
        "data_app.data_identity_changed",
        "mutation",
        "A hosted data app's data identity (owner|viewer — whose grants it "
        "reads data with) was changed by its owner or an Admin; params carry "
        "from/to and whether the container was redeployed.",
    ),
    "data_app.identity_bound": AuditEvent(
        "data_app.identity_bound",
        "mutation",
        "An admin bound a hosted App to a service account, so the App's runtime token and container git credential "
        "belong to that account and the tokens it held before were revoked; params carry the account id, from/to "
        "and whether the container was redeployed.",
    ),
    "data_app.identity_unbound": AuditEvent(
        "data_app.identity_unbound",
        "mutation",
        "An admin moved a hosted App off a service account and the account's tokens for the App were revoked; "
        "params carry the account id, from/to and whether the container was redeployed.",
    ),
    "data_app.jobs_apply": AuditEvent(
        "data_app.jobs_apply",
        "mutation",
        "A deploy applied the App's agnes-config/jobs.json, which replaces the App's jobs with the ones the deployed "
        "code declares (none when the file is missing or refused); params name the outcome, the error code of a "
        "refused file, the jobs, the deployment and how many jobs were added, changed, removed and left unchanged.",
    ),
    "data_app.job_run": AuditEvent(
        "data_app.job_run",
        "mutation",
        "A run of an App job was started by a person, its schedule or a workflow in a one-off container from the "
        "App's deployed code; params name the job, the run, its server-recorded origin (`triggered_by`: `schedule`, "
        "a user id, `workflow:<run_id>` or `workflow:instance:<owner_id>:<run_id>`), the deployment and its commit, "
        "the data identity the App runs as, the service account when it is "
        "bound to one, and whether the container started.",
    ),
    "data_app.job_run_read": AuditEvent(
        "data_app.job_run_read",
        "read",
        "Someone read one run of an App job with the end of what it printed.",
    ),
    "data_app.broad_share_risk_on_policy": AuditEvent(
        "data_app.broad_share_risk_on_policy",
        "mutation",
        "An admin set or changed a table access policy while a shared data app in owner data identity "
        "declares a package containing that table; params carry the table id, package ids and group ids.",
    ),
    "data_app.transfer_ownership": AuditEvent(
        "data_app.transfer_ownership",
        "mutation",
        "An Admin moved a hosted data app, and its drafts, to another owner; the service token was revoked "
        "and the app needs a redeploy. Params carry the previous and new owner ids and whether the "
        "owner-identity data access was confirmed.",
    ),
    "data_app.ownership.offer": AuditEvent(
        "data_app.ownership.offer",
        "mutation",
        "A data app's owner offered it to another person, who becomes the owner only by accepting (the message "
        "is never recorded).",
    ),
    "data_app.ownership.offer_accept": AuditEvent(
        "data_app.ownership.offer_accept",
        "mutation",
        "The person a data app was offered to accepted it: the previous owner's credentials were revoked, the "
        "app and its drafts moved to the new owner and a redeploy was attempted when the new owner may deploy. "
        "An answer repeated by the same person is logged again with status 200 by the audit fallback.",
    ),
    "data_app.ownership.offer_decline": AuditEvent(
        "data_app.ownership.offer_decline",
        "mutation",
        "The person a data app was offered to declined the ownership offer.",
    ),
    "data_app.ownership.offer_cancel": AuditEvent(
        "data_app.ownership.offer_cancel",
        "mutation",
        "The owner withdrew a pending data app ownership offer.",
    ),
    "data_app.ownership.offer_close": AuditEvent(
        "data_app.ownership.offer_close",
        "system",
        "A pending data app ownership offer was closed by something other than its two people: the app was "
        "binned or deleted, a person was deactivated, or ownership changed another way (params carry "
        "close_reason).",
    ),
    "data_app.ownership.offer_view": AuditEvent(
        "data_app.ownership.offer_view",
        "read",
        "The owner or the offered person read a data app ownership offer, which carries the app's name, both "
        "people's names and emails and the owner's message.",
    ),
    "data_app.trash": AuditEvent("data_app.trash", "mutation", "An owner or Admin moved an app to trash."),
    "data_app.restore": AuditEvent("data_app.restore", "mutation", "An owner or Admin restored an app from trash."),
    "data_app.trash_cleanup": AuditEvent(
        "data_app.trash_cleanup",
        "mutation",
        "The daily cleanup deleted apps that stayed in trash past data_apps.trash_retention_days; params carry "
        "the retention, the slugs deleted and those that failed. The data the apps collected is never deleted.",
    ),
    "data_app.gc_run": AuditEvent(
        "data_app.gc_run",
        "mutation",
        "An Admin ran the idle-app cleanup; params carry the idle threshold, whether it was a dry run, "
        "how many apps matched and the slugs deleted or that failed.",
    ),
    "data_app.set_data_package_ids": AuditEvent(
        "data_app.set_data_package_ids",
        "mutation",
        "A linked data app's declared data_package_ids (which data package(s) "
        "it's built on) were set by its owner or an Admin, via PATCH/CLI/MCP. "
        "IDs only, never expanded package contents.",
    ),
    "data_app.broad_share_confirmed": AuditEvent(
        "data_app.broad_share_confirmed",
        "mutation",
        "An owner or Admin confirmed past the broad-share guard on a data app "
        "(confirm_broad_share=true) while it was in the risky state: declared "
        "data_package_ids in 'owner' data identity, and/or an audience with no "
        "grant on a declared package. Params carry the group ids, the declared "
        "package ids, which of them carry access policies (rls_package_ids) "
        "and the packages lacking a grant.",
    ),
    "data_app.broad_share_risk_on_deploy": AuditEvent(
        "data_app.broad_share_risk_on_deploy",
        "mutation",
        "An unattended deploy declared data_package_ids on a data app that "
        "was ALREADY broadly shared while still in 'owner' data identity — "
        "the exact risky state the sharing endpoint's confirm_broad_share "
        "guard exists to catch, reached here with no interactive caller to "
        "confirm. Visibility-only; the deploy is not blocked.",
    ),
    "data_app.missing_package_grant_on_deploy": AuditEvent(
        "data_app.missing_package_grant_on_deploy",
        "mutation",
        "An unattended deploy declared data_package_ids that one or more of "
        "the app's existing sharing audience has no grant on — independent "
        "of data_identity (owner or viewer), a recipient with no grant on a "
        "declared package has no standing to reach it through this app. "
        "Visibility-only; the deploy is not blocked.",
    ),
    # App-owned tables (data-apps write-back path, task C) —
    # src/data_apps/tables_service.py.
    "data_app.table_declare": AuditEvent(
        "data_app.table_declare",
        "mutation",
        "A hosted data app's table was declared (created) or additively "
        "evolved (new columns only) — see src/data_apps/tables_service.py"
        "::declare_table.",
    ),
    "data_app.table_rows_append": AuditEvent(
        "data_app.table_rows_append",
        "mutation",
        "Rows were appended to a hosted data app's own table. Params carry the table, row/byte counts, how the "
        "caller wrote (`via`), where the submitter came from, whether a keyed retry replayed, and the agent id when "
        "an agent appended; never row content.",
    ),
    "data_app.agent_view_read": AuditEvent(
        "data_app.agent_view_read",
        "read",
        "A declared view of a hosted data app was read through the agent view surface. Params carry the view "
        "name, the agent id when an agent asked, the person who asked, the identity it ran as, the data identity, "
        "the surface and the row count, never the rows or the SQL. A refused read carries the refusal code.",
    ),
    "data_app.progress_read": AuditEvent(
        "data_app.progress_read",
        "read",
        "How far along a report is for a month was read from a hosted data app's declared progress action, "
        "as the person asking (Home's report card). Params carry the report, the month and the identity it ran "
        "as, never the answer.",
    ),
    "data_app.trust_read": AuditEvent(
        "data_app.trust_read",
        "read",
        "Whether a month's data can be trusted was read from a hosted data app's declared data check, as the "
        "person asking (the app page's Old data bar and Not ready stop). Params carry the month, the page, the "
        "verdict and the identity it ran as, never the reasons.",
    ),
    "data_app.agent_action_call": AuditEvent(
        "data_app.agent_action_call",
        "mutation",
        "A declared action of a hosted data app was called through the agent surface, so the app itself wrote. "
        "Params carry the action name, the status the app answered with, the agent id when an agent "
        "asked, the person it acted for, the identity it ran as and the surface, never the parameters or the answer. "
        "A refused call carries the refusal code.",
    ),
    "data_app.agent_ui_command": AuditEvent(
        "data_app.agent_ui_command",
        "mutation",
        "An agent asked the person's open view of a hosted data app to run a declared UI target: navigate, open, "
        "fill or click. Params carry the target name and kind, whether it is destructive, the outcome status, the "
        "agent id when an agent asked, the person it acted for and the surface, never the parameter values or "
        "what the app answered. A refused command carries the refusal code.",
    ),
    "data_app.notification_sent": AuditEvent(
        "data_app.notification_sent",
        "mutation",
        "A hosted data app, or its owner, sent a notification to the Inbox of its owner or of the admins. Params carry "
        "the credential it came through, who it went to, the severity, whether it counts under Needs you and how many "
        "people received it, never its text.",
    ),
    "data_app.notification_closed": AuditEvent(
        "data_app.notification_closed",
        "mutation",
        "A hosted data app, or its owner, closed a notification it had sent, so it left Needs you. Params carry the "
        "credential it came through.",
    ),
    "data_app.agent_access_set": AuditEvent(
        "data_app.agent_access_set",
        "mutation",
        "The owner or an admin changed agent access for a hosted data app: turned it on or off, or set which "
        "agents may read it or write to its tables. Also written when an agent's schedule is saved with "
        "`via: schedule_proposal` and the proposal id, after it added the agent to the app's writers. Params carry "
        "the new value, the resulting status and the number of agents that may write.",
    ),
    "data_app.agent_access_synced": AuditEvent(
        "data_app.agent_access_synced",
        "mutation",
        "A hosted data app's description for agents was re-read from its deployed version. Params carry the "
        "resulting status and the counts of problems, views, metrics and charts, never the text.",
    ),
    "data_app.table_delete": AuditEvent(
        "data_app.table_delete",
        "mutation",
        "A hosted data app's table was deleted — parquet, registry row, and declaration all removed.",
    ),
    "data_app.file_put": AuditEvent(
        "data_app.file_put",
        "mutation",
        "A file was uploaded or overwritten in a hosted data app's own file store. "
        "Params carry the path, size and content type, never the bytes.",
    ),
    "data_app.file_delete": AuditEvent(
        "data_app.file_delete",
        "mutation",
        "A file was deleted from a hosted data app's own file store.",
    ),
    "data_app.rollback": AuditEvent(
        "data_app.rollback",
        "mutation",
        "A hosted data app was redeployed at the sha of an earlier deployment. "
        "Params carry the sha and the id of the deployment rolled back to.",
    ),
    "data_app.deployment_read": AuditEvent(
        "data_app.deployment_read",
        "read",
        "One deployment's record of a hosted data app, including its captured runner log tail, was read.",
    ),
    "data_app.code.read": AuditEvent(
        "data_app.code.read",
        "read",
        "The source code of a hosted data app was listed, opened or compared. Params carry the ref and the path.",
    ),
    "data_app.code.save": AuditEvent(
        "data_app.code.save",
        "mutation",
        "Files of a hosted data app's draft were saved, uploaded, renamed, deleted or restored as one commit. "
        "Params carry the operation counts and the new commit id, never file content.",
    ),
    "data_app.code.update": AuditEvent(
        "data_app.code.update",
        "mutation",
        "A hosted data app's draft was updated from live as one merge commit. "
        "Params carry the counts of merged and resolved paths and the new commit id, never file content.",
    ),
    "data_app.draft_publish": AuditEvent(
        "data_app.draft_publish",
        "mutation",
        "A hosted data app's draft was published: live was fast-forwarded to the draft's head and the app deployed. "
        "Params carry the draft's slug and the published commit id.",
    ),
    "data_app.alerts_read": AuditEvent(
        "data_app.alerts_read",
        "read",
        "A data app's alert settings or delivery log was read.",
    ),
    "data_app.admin_apps_read": AuditEvent(
        "data_app.admin_apps_read",
        "read",
        "An Admin listed every data app on the instance with owner, state and usage; params carry the number of apps.",
    ),
    "data_app.usage_read": AuditEvent(
        "data_app.usage_read",
        "read",
        "An owner or Admin read a hosted data app's usage: opens, unique viewers and who opened it.",
    ),
    "data_app.query_cost_read": AuditEvent(
        "data_app.query_cost_read",
        "read",
        "An owner, collaborator or Admin read what a hosted data app's queries cost: queries, how long they ran, data scanned and billed, and who ran them.",
    ),
    "data_app.usage_tracking": AuditEvent(
        "data_app.usage_tracking",
        "mutation",
        "Usage tracking was switched on or off for a hosted data app. Params carry the new state.",
    ),
    "data_app.deployment_approve": AuditEvent(
        "data_app.deployment_approve",
        "mutation",
        "A hosted data app's succeeded deployment was approved for production, making it a rollback target.",
    ),
    "data_app.deployment_unapprove": AuditEvent(
        "data_app.deployment_unapprove",
        "mutation",
        "A hosted data app deployment's approval was revoked, so it is no longer a rollback target.",
    ),
    "data_app.deployment_note": AuditEvent(
        "data_app.deployment_note",
        "mutation",
        "A note on a hosted data app's deployment was set or cleared. Params carry the deployment id and the note length, never its text.",
    ),
    "data_app.alerts_update": AuditEvent(
        "data_app.alerts_update",
        "mutation",
        "The owner alert settings of a hosted data app were changed. Params carry the events, bell and Telegram values set.",
    ),
    "data_app.alert_slack_channel_add": AuditEvent(
        "data_app.alert_slack_channel_add",
        "mutation",
        "A Slack channel was added as an alert destination of a hosted data app. Params carry the channel id.",
    ),
    "data_app.alert_slack_channel_remove": AuditEvent(
        "data_app.alert_slack_channel_remove",
        "mutation",
        "A Slack channel was removed as an alert destination of a hosted data app. Params carry the channel id.",
    ),
    "data_app.alert_webhook_add": AuditEvent(
        "data_app.alert_webhook_add",
        "mutation",
        "A signed webhook was added as an alert destination of a hosted data app. Params carry the webhook id and events, never the URL or the signing secret.",
    ),
    "data_app.alert_webhook_remove": AuditEvent(
        "data_app.alert_webhook_remove",
        "mutation",
        "A webhook alert destination of a hosted data app was removed. Params carry the webhook id.",
    ),
    "data_app.alerts_test": AuditEvent(
        "data_app.alerts_test",
        "mutation",
        "A test alert was sent to every alert destination of a hosted data app. Params carry the number of destinations.",
    ),
    "data_app_files.secret.set": AuditEvent(
        "data_app_files.secret.set",
        "mutation",
        "An object-store credential for hosted data app files was set/rotated in the vault.",
    ),
    "data_app_files.secret.clear": AuditEvent(
        "data_app_files.secret.clear",
        "mutation",
        "An object-store credential for hosted data app files was cleared from the vault.",
    ),
    "data_app_files.secret.read": AuditEvent(
        "data_app_files.secret.read",
        "read",
        "The presence status of the hosted data app files object-store credentials was read.",
    ),
    "data_app.collaborator_add": AuditEvent(
        "data_app.collaborator_add",
        "mutation",
        "Users or groups were made collaborators of a data app; params carry the principals and whether the "
        "owner-data-access confirmation was given.",
    ),
    "data_app.collaborator_remove": AuditEvent(
        "data_app.collaborator_remove",
        "mutation",
        "Users or groups stopped being collaborators of a data app; params carry the principals.",
    ),
    "data_app.secret_set": AuditEvent(
        "data_app.secret_set",
        "mutation",
        "One secret of a hosted data app was set or rotated; params carry the name, whether a stored value was "
        "replaced (`rotated`) and, when given, whose token it is (`token_kind`, `token_owner`), never the value.",
    ),
    "data_app.secret_unset": AuditEvent(
        "data_app.secret_unset",
        "mutation",
        "One secret of a hosted data app was removed; params carry the name.",
    ),
    "data_app.secrets_copy": AuditEvent(
        "data_app.secrets_copy",
        "mutation",
        "Variables and secrets were copied from a live data app into its draft; params carry the names and the live app's slug, never the values.",
    ),
    "data_app.secrets_list": AuditEvent(
        "data_app.secrets_list",
        "read",
        "The names of a hosted data app's secrets were listed; never the values.",
    ),
    "data_app.autoscaling_run": AuditEvent(
        "data_app.autoscaling_run",
        "mutation",
        "An autoscaling pass over the hosted data apps ran; it records decisions and may resize backends.",
    ),
    "data_app.autoscaled": AuditEvent(
        "data_app.autoscaled",
        "mutation",
        "The autoscaling agent changed a hosted data app's backend size; params carry the old and new size and the run id.",
    ),
    "data_app.settings_update": AuditEvent(
        "data_app.settings_update",
        "mutation",
        "A hosted data app's runtime settings (idle timeout, sleep mode, memory, cpus, env) were changed; "
        "params carry old and new values, and for env only the keys and a digest.",
    ),
    "data_app.tables_apply": AuditEvent(
        "data_app.tables_apply",
        "mutation",
        "A deploy applied an app's agnes-config/tables.json declarations "
        "(task F — src/data_apps/tables_service.py::apply_tables_file).",
    ),
    "data_app.credentials_rotate": AuditEvent(
        "data_app.credentials_rotate",
        "mutation",
        "An internal non-draft hosted app renewed its runtime and container git credentials by redeploy.",
    ),
    "data_app.credential_expiring": AuditEvent(
        "data_app.credential_expiring",
        "mutation",
        "A hosted app credential is near expiry and was not renewed by the rotation sweep.",
    ),
    "data_app.tables_compact": AuditEvent(
        "data_app.tables_compact",
        "mutation",
        "The nightly compaction sweep merged old parquet parts for one or more app-owned tables (task G).",
    ),
    "notifications.ws_connect": AuditEvent(
        "notifications.ws_connect",
        "system",
        "A desktop/browser notifications WebSocket connection authenticated and was registered.",
    ),
    "notifications.ws_rejected": AuditEvent(
        "notifications.ws_rejected",
        "system",
        "A notifications WebSocket connection attempt was refused "
        "(bad/expired token, malformed handshake, or over the per-user cap).",
    ),
    # -- Wave 2 — admin chat tail (the WS gap Task 2 flagged rather than
    # folding into "noise"; closed here) --------------------------------------
    "chat.session.tail_view": AuditEvent(
        "chat.session.tail_view",
        "read",
        "An admin started streaming another user's live chat log. Distinct "
        "from chat.session.tail_ticket_issue, which records only that "
        "permission was granted — this row records that it was used.",
    ),
    "chat.session.tail_rejected": AuditEvent(
        "chat.session.tail_rejected",
        "system",
        "A live-chat-log stream was refused (invalid or expired ticket).",
    ),
    # -- Landed on `integration` in parallel with this wave; declared here
    # because the "fallback" posture value they arrived with no longer exists.
    "sharepoint_connection.extract": AuditEvent(
        "sharepoint_connection.extract",
        "mutation",
        "A document extraction was started for one SharePoint connection.",
    ),
    "sharepoint_connection.retry_empty": AuditEvent(
        "sharepoint_connection.retry_empty",
        "mutation",
        "An admin re-queued a SharePoint connection's convert_empty document backlog for conversion.",
    ),
    "sharepoint_connection.facts_reset_no_claims": AuditEvent(
        "sharepoint_connection.facts_reset_no_claims",
        "mutation",
        "An admin reset a SharePoint connection's facts ledger entries that carry no claims, "
        "so the next pass re-extracts them.",
    ),
    "sharepoint_connection.facts_prune_excluded": AuditEvent(
        "sharepoint_connection.facts_prune_excluded",
        "mutation",
        "An admin removed fact-graph evidence from documents a SharePoint connection's exclude_paths "
        "keep out of fact extraction, or counted it with a dry run.",
    ),
    # -- Cooperative stop (owner-frustration fix, 2026-09-01) -----------------
    "extraction.stop_requested": AuditEvent(
        "extraction.stop_requested",
        "mutation",
        "An admin requested a running (or about-to-run) extraction crawl stop at its next quiescent point.",
    ),
    # -- Force-cancel a stuck run (owner-frustration fix, 2026-09-03) --------
    "sharepoint_extraction_run.cancel": AuditEvent(
        "sharepoint_extraction_run.cancel",
        "mutation",
        "An admin force-cancelled a running (or stalled) SharePoint extraction run — the job was "
        "finalized failed and the run row closed interrupted, whether or not the crawl itself ever noticed.",
    ),
    # -- Admin-triggered process restarts (spec 2026-09-29) ------------------
    "process.restart.request": AuditEvent(
        "process.restart.request",
        "mutation",
        "An admin asked Agnes's own processes of one kind (scheduler, worker, api or gateway) to restart "
        "themselves; each addressed process restarts gracefully through its container's restart policy.",
    ),
    "process.restart.ack": AuditEvent(
        "process.restart.ack",
        "mutation",
        "The scheduler answered a restart request — restarting, or declining because nothing would start it again.",
    ),
    # -- Per-connection retry-policy override (cost-levers task, lever A) ----
    "extraction.facts_retry_mode_set": AuditEvent(
        "extraction.facts_retry_mode_set",
        "mutation",
        "An admin set (or cleared) a SharePoint connection's per-connection extraction.facts.retry_mode override.",
    ),
    # -- Per-connection age filter for a crawl backfill --------------------
    "extraction.min_modified_set": AuditEvent(
        "extraction.min_modified_set",
        "mutation",
        "An admin set (or cleared) a SharePoint connection's per-connection extraction.crawl.min_modified filter.",
    ),
    "run_sharepoint_extraction": AuditEvent(
        "run_sharepoint_extraction",
        "system",
        "The scheduler's SharePoint extraction sweep ran.",
    ),
    # -- SharePoint Graph change-notification receiver -------------------------
    "sharepoint_connection.webhook_secret_rotate": AuditEvent(
        "sharepoint_connection.webhook_secret_rotate",
        "mutation",
        "An admin (re)generated a SharePoint connection's Graph change-notification webhook secret.",
    ),
    "sharepoint_connection.webhook_secret_status_read": AuditEvent(
        "sharepoint_connection.webhook_secret_status_read",
        "read",
        "An admin checked whether a SharePoint connection has a Graph change-notification webhook secret.",
    ),
    "sharepoint_connection.webhook_secret_delete": AuditEvent(
        "sharepoint_connection.webhook_secret_delete",
        "mutation",
        "An admin deleted a SharePoint connection's Graph change-notification webhook secret.",
    ),
    "webhook.sharepoint_received": AuditEvent(
        "webhook.sharepoint_received",
        "system",
        "A SharePoint Graph change notification passed clientState verification; the row records what fired and whether a corpus-extraction run was enqueued.",
    ),
    "webhook.sharepoint_rejected": AuditEvent(
        "webhook.sharepoint_rejected",
        "system",
        "A SharePoint Graph change notification was rejected (clientState did not match the connection's secret).",
    ),
    # -- SharePoint Graph change-notification SUBSCRIPTION lifecycle
    # (connectors/sharepoint/subscriptions.py) — the half that tells Graph to
    # push at all, appended at the end of the receiver's own section.
    "sharepoint_connection.subscriptions_ensure": AuditEvent(
        "sharepoint_connection.subscriptions_ensure",
        "mutation",
        "A SharePoint connection's Graph drive subscriptions were created/renewed to match its confirmed scopes.",
    ),
    "sharepoint_connection.subscriptions_remove": AuditEvent(
        "sharepoint_connection.subscriptions_remove",
        "mutation",
        "A SharePoint connection's Graph drive subscriptions were deleted, ending its change notifications.",
    ),
    "run_sharepoint_subscription_renewal": AuditEvent(
        "run_sharepoint_subscription_renewal",
        "system",
        "The scheduler's SharePoint Graph subscription renewal sweep ran.",
    ),
    # -- 2026-08-30 plan, Task 4: sharepoint-acl-sync worker job — per-scope
    # SharePoint permission mirroring (connectors/sharepoint/acl_sync.py).
    # `sync_triggered` is emitted by Task 5's admin route, registered here
    # per the plan's instruction (declared alongside its sibling actions).
    "sharepoint_acl.sync_completed": AuditEvent(
        "sharepoint_acl.sync_completed",
        "mutation",
        "A SharePoint ACL-mirroring sync completed for one connection.",
    ),
    "sharepoint_acl.sync_failed": AuditEvent(
        "sharepoint_acl.sync_failed",
        "mutation",
        "A SharePoint ACL-mirroring sync failed for one connection.",
    ),
    "sharepoint_acl.grant_added": AuditEvent(
        "sharepoint_acl.grant_added",
        "mutation",
        "A SharePoint ACL sync granted a mirrored group access to a collection.",
    ),
    "sharepoint_acl.grant_removed": AuditEvent(
        "sharepoint_acl.grant_removed",
        "mutation",
        "A SharePoint ACL sync revoked a mirrored group's access to a collection (source-side revocation).",
    ),
    "sharepoint_acl.membership_replaced": AuditEvent(
        "sharepoint_acl.membership_replaced",
        "mutation",
        "A SharePoint ACL sync replaced a mirrored group's membership from the source directory.",
    ),
    "sharepoint_acl.principal_unmatched": AuditEvent(
        "sharepoint_acl.principal_unmatched",
        "mutation",
        "A SharePoint ACL sync could not resolve one or more source principals to an Agnes account "
        "(one row per run, with counts — never per-user).",
    ),
    "sharepoint_acl.grants_suspended": AuditEvent(
        "sharepoint_acl.grants_suspended",
        "mutation",
        "A SharePoint connection's mirrored grants were suspended after exceeding "
        "acl_sync.max_stale_hours (must_not guarantee mode).",
    ),
    "sharepoint_acl.sync_triggered": AuditEvent(
        "sharepoint_acl.sync_triggered",
        "mutation",
        "An admin manually triggered a SharePoint ACL sync for one connection (POST .../acl-sync).",
    ),
    # -- 2026-08-30 plan, Task 7: broken-inheritance subtree sweep. The
    # sweep job itself (connectors/sharepoint/acl_sync.py::run_subtree_sweep)
    # originally wrote no audit row of its own (state persisted into the
    # connection's config, no log_safe call) -- only the admin-facing
    # per-subtree "include anyway" override got one, since it is a
    # deliberate, security-relevant decision (spec §3(b)'s should_not-only
    # escape hatch). The 2026-08-31 plan (sweep v2, Tasks 3/6, below) gave
    # the sweep job three genuinely new state transitions of its own —
    # zone creation/dissolution and retroactive content removal — each
    # security-relevant enough to earn its own audit row.
    "sharepoint_acl.subtree_override": AuditEvent(
        "sharepoint_acl.subtree_override",
        "mutation",
        "An admin overrode a detected broken-inheritance subtree exclusion "
        "('include anyway') on one SharePoint scope — should_not guarantee mode only.",
    ),
    # -- 2026-08-31 extraction-observability-ui design §9 (A5). The run
    # status/history reads beside it are `exempt:noise` / `exempt:ui_support`
    # (counters and outcomes, no content); this one is cataloged because it
    # discloses credential env-var NAMES and the per-scope audience-class
    # mapping — the same disclosure class as `certificate_read`/`scopes_read`.
    "sharepoint_connection.extraction_config_read": AuditEvent(
        "sharepoint_connection.extraction_config_read",
        "read",
        "An admin read a SharePoint connection's effective extraction configuration — "
        "values, their origins, and credential env-var names (never their values).",
    ),
    # -- 2026-08-31 plan, Tasks 3/6: sweep v2 — permission zones + retroactive
    # cleanup (connectors/sharepoint/acl_sync.py: _reconcile_zones,
    # _cleanup_connection_content).
    "sharepoint_acl.zone_created": AuditEvent(
        "sharepoint_acl.zone_created",
        "mutation",
        "Broken-inheritance subtree promoted to a permission zone with its own collection.",
    ),
    "sharepoint_acl.zone_dissolved": AuditEvent(
        "sharepoint_acl.zone_dissolved",
        "mutation",
        "Permission zone dissolved after its folder re-linked inheritance; content re-homes to the parent scope.",
    ),
    "sharepoint_acl.content_purged": AuditEvent(
        "sharepoint_acl.content_purged",
        "mutation",
        "Already-ingested content removed because its source subtree/file lost inheritance or a permission zone dissolved.",
    ),
    # -- 2026-08-31 plan, Task 5: server-side source-ACL ingest gate
    # (connectors/sharepoint/ingest_gate.py).
    "sharepoint_acl.ingest_rejected": AuditEvent(
        "sharepoint_acl.ingest_rejected",
        "mutation",
        "Upload/ingest refused documents under a source-ACL-excluded subtree or a mis-routed permission zone (fail closed).",
    ),
    # -- 2026-08-31 plan, Task 8: admin surface for the subtree sweep — the
    # "re-check subtrees now" trigger, mirroring sync_triggered's own
    # "handler writes nothing itself; fallback middleware emits this"
    # posture (src/audit_posture.py).
    "sharepoint_acl.sweep_triggered": AuditEvent(
        "sharepoint_acl.sweep_triggered",
        "mutation",
        "An admin manually triggered a SharePoint subtree sweep for one connection (POST .../subtree-sweep).",
    ),
    "sharepoint_acl.sweep_refused": AuditEvent(
        "sharepoint_acl.sweep_refused",
        "mutation",
        "An admin asked for a SharePoint subtree sweep (POST .../subtree-sweep). The sweep is retired, so every "
        "request is refused: 409 subtree_sweep_retired, or earlier 404 for an unknown connection or 409 "
        "feature_disabled when SharePoint is off. No sweep runs in any case.",
    ),
    "sharepoint_facts.extraction_triggered": AuditEvent(
        "sharepoint_facts.extraction_triggered",
        "mutation",
        "An admin manually triggered a standalone SharePoint fact-extraction pass for one connection "
        "(POST .../facts-extract). A re-read or a trial on named documents also records mode, documents, "
        "estimated_cost_usd and cost_basis in params.",
    ),
    # -- read-only view-as (app/auth/view_as.py) ---------------------------
    # Both rows are attributed to the VIEWER and name the target in
    # `resource`, so "who looked through whose eyes, and when" is one query.
    # Category "auth": what changed is the effective principal of a browser
    # session, not any domain object.
    "view_as.start": AuditEvent(
        "view_as.start",
        "auth",
        "An admin began viewing Agnes read-only as another user (resource names the target).",
    ),
    "view_as.end": AuditEvent(
        "view_as.end",
        "auth",
        "An admin left a read-only view-as session (resource names the target).",
    ),
    # -- 2026-09-01 owner decision: the anonymize-in-front pipeline's
    # per-instance HMAC key (design spec §9.2) is generated and stored by
    # Agnes itself when no operator-minted env key is configured, instead of
    # failing closed forever. Cataloged because it is a once-per-instance,
    # irreversible security event: the key is write-once (a second key
    # orphans every pseudonym written under the first), so the row is the
    # durable record of WHEN this instance's pseudonym space came into
    # existence and WHICH key (by fingerprint — never the value) it uses.
    # Written by src/anonymization_key.py with no actor: no user asks for
    # provisioning; a run that needs a key triggers it.
    "anonymization.key_provisioned": AuditEvent(
        "anonymization.key_provisioned",
        "system",
        "Agnes generated this instance's per-instance anonymization HMAC key and stored it "
        "encrypted in the vault (fingerprint only, never the key value). Write-once — there "
        "is no automatic rotation.",
    ),
    # -- Anonymization preview (POST /api/admin/sharepoint/anonymization/
    # preview). Cataloged for the same reason `access_policy.preview` is: an
    # admin pastes real content into it, and the instance's real pseudonym
    # key produces real, production-matching tokens — so "who previewed,
    # when, and how much" is a question worth being able to answer. The row
    # records the sample's LENGTH and the per-kind redaction counts; the
    # sample text itself is never written to the trail.
    "anonymization.preview": AuditEvent(
        "anonymization.preview",
        "read",
        "An admin previewed what the anonymizer would redact in a pasted sample "
        "(length and counts recorded; the sample text itself is never stored).",
    ),
    # -- RBAC-reviewer finding on #1979: two policy-editor reads were
    # declared `exempt:ui_support` despite returning content, the same class
    # `access_policy.preview` / `access_policy.preview_groups` above are
    # audited for. `GET .../policy/revisions` returns the full historical
    # `policy_sql` body of every saved revision; `GET .../policy/columns`
    # returns profiler-derived `samples` (real row values, cf.
    # `catalog.sample`). Reclassified to real, cataloged reads — see
    # `src/audit_posture.py` READ_POSTURE for the route mapping.
    "access_policy.revisions_view": AuditEvent(
        "access_policy.revisions_view",
        "read",
        "An admin read a table access policy's saved revision history.",
    ),
    "access_policy.columns_view": AuditEvent(
        "access_policy.columns_view",
        "read",
        "An admin read a table's schema + sample values for the no-SQL policy builder.",
    ),
    # -- issue reports (app/api/issues.py) ----------------------------------
    # "Report a problem" from any surface; the record stays in the instance.
    "issue.report": AuditEvent("issue.report", "mutation", "A user filed an issue report"),
    "issue.screenshot": AuditEvent(
        "issue.screenshot", "mutation", "The reporter attached a page screenshot to an issue"
    ),
    "issue.comment": AuditEvent(
        "issue.comment", "mutation", "A reporter, participant, responder or admin commented on an issue"
    ),
    "issue.comment_upload": AuditEvent("issue.comment_upload", "mutation", "A file was attached to an issue comment"),
    "issue.comment_upload_delete": AuditEvent(
        "issue.comment_upload_delete",
        "mutation",
        "The uploader deleted a file on their own issue comment before it reached the support tracker",
    ),
    "issue.resolved": AuditEvent("issue.resolved", "mutation", "An admin, or a responder of it, resolved an issue"),
    "issue.awaiting_reporter": AuditEvent(
        "issue.awaiting_reporter",
        "mutation",
        "An admin or a responder marked an issue report as waiting on its reporter, or took that back",
    ),
    "issue.escalated": AuditEvent(
        "issue.escalated",
        "mutation",
        "The reporter or a participant asked for a person on a report held for an automated answer",
    ),
    "issue.reassigned": AuditEvent(
        "issue.reassigned", "mutation", "An admin or a responder moved an issue report to another responder"
    ),
    "issue.marked_duplicate": AuditEvent(
        "issue.marked_duplicate",
        "mutation",
        "An admin or a responder marked an issue report a duplicate of another; its people joined the original",
    ),
    "issue.participant_added": AuditEvent(
        "issue.participant_added",
        "mutation",
        "The reporter, a responder or an admin added a user to an issue report as a participant",
    ),
    "issue.participant_removed": AuditEvent(
        "issue.participant_removed",
        "mutation",
        "A participant left an issue report, or the reporter, a responder or an admin removed one",
    ),
    "issue.participant_search": AuditEvent(
        "issue.participant_search",
        "read",
        "The reporter, a responder or an admin searched users by name or email to add one to an issue report",
    ),
    "issue.shared_read": AuditEvent(
        "issue.shared_read", "read", "A user read the issue reports they take part in as a participant"
    ),
    "issue.external_filed": AuditEvent(
        "issue.external_filed",
        "mutation",
        "An issue report was mirrored to the external support tracker and is now owned by it",
    ),
    "issue.external_withdrawn": AuditEvent(
        "issue.external_withdrawn",
        "mutation",
        "The support tracker answered a withdraw of an issue report, and the report's link to its ticket was cleared",
    ),
    "issue.external_relinked": AuditEvent(
        "issue.external_relinked",
        "mutation",
        "The support tracker took back an issue report sent to it again, and the report was linked to its ticket",
    ),
    "issue.external_rebound": AuditEvent(
        "issue.external_rebound",
        "mutation",
        "A reply on an issue report whose ticket was closed moved the report to a follow-up ticket",
    ),
    "issue.triage_rubric_saved": AuditEvent(
        "issue.triage_rubric_saved",
        "mutation",
        "An admin saved the issue triage rubric: who answers which issue reports",
    ),
    "issue.external_unlinked": AuditEvent(
        "issue.external_unlinked",
        "mutation",
        "An admin released an issue report from the external tracker that owned its status",
    ),
    # The external support tracker pushing a snapshot back (POST
    # /api/support/changes). No actor: the caller is a machine holding the
    # instance's push secret, not a user, so `user_id` is None and the
    # counts in `params` are what a reader has to go on.
    "issue.external_changes_applied": AuditEvent(
        "issue.external_changes_applied",
        "mutation",
        "An external support tracker pushed status, category and comment changes onto issue reports",
    ),
    # Reads that return somebody's words. A reporter paging their OWN list is
    # ui_support noise, but an admin opening the queue or a single report is
    # reading another person's report body, their identity and the page they
    # were on — the cross-user read CONTRIBUTING.md wants on the record
    # (#2402).
    "issue.queue_read": AuditEvent(
        "issue.queue_read", "read", "An admin read the issue-report queue across every reporter"
    ),
    "issue.read": AuditEvent("issue.read", "read", "An issue report and its comments were read"),
    "issue.responder_queue_read": AuditEvent(
        "issue.responder_queue_read", "read", "A responder read the issue reports assigned to their groups"
    ),
    "issue.triage_health_read": AuditEvent(
        "issue.triage_health_read", "read", "An admin read issue triage health: open reports per responder and rates"
    ),
    "issue.triage_history_read": AuditEvent(
        "issue.triage_history_read",
        "read",
        "An admin read responder history: which reports went to which responder over a period and how they moved",
    ),
    "issue.file_link_download": AuditEvent(
        "issue.file_link_download",
        "read",
        "A reporter's file was downloaded through the signed link its comment carried to support",
    ),
    "issue.screenshot_link_view": AuditEvent(
        "issue.screenshot_link_view",
        "read",
        "A report's screenshot was viewed through the signed link its chat mirror carried",
    ),
    "issue_connector.create": AuditEvent(
        "issue_connector.create",
        "mutation",
        "An admin registered an Issue Connector with its own service account and token.",
    ),
    "issue_connector.read": AuditEvent(
        "issue_connector.read", "read", "An admin read the Issue Connectors, with their service accounts."
    ),
    "issue_connector.update": AuditEvent(
        "issue_connector.update", "mutation", "An admin changed an Issue Connector's settings."
    ),
    "issue_connector.token_rotate": AuditEvent(
        "issue_connector.token_rotate",
        "mutation",
        "An admin minted a new token for an Issue Connector and revoked its earlier ones.",
    ),
    "issue_connector.resync": AuditEvent(
        "issue_connector.resync", "mutation", "An admin expired every feed cursor an Issue Connector held."
    ),
    "issue_connector.filing_paused": AuditEvent(
        "issue_connector.filing_paused",
        "mutation",
        "An Issue Connector went over its filing cap twice within ten minutes, so its filing was paused.",
    ),
    "issue.connector_report_filed": AuditEvent(
        "issue.connector_report_filed", "mutation", "An Issue Connector filed a report from a thread."
    ),
    "issue.connector_comment_added": AuditEvent(
        "issue.connector_comment_added", "mutation", "An Issue Connector added a thread message to a report."
    ),
    "issue.connector_resolved": AuditEvent(
        "issue.connector_resolved", "mutation", "An Issue Connector resolved a report in the name of its responder."
    ),
    "issue.connector_answered": AuditEvent(
        "issue.connector_answered", "mutation", "The answer-first Issue Connector answered a held report."
    ),
    "issue.connector_followup_added": AuditEvent(
        "issue.connector_followup_added",
        "mutation",
        "The answer-first Issue Connector added a follow-up answer to a report it answered.",
    ),
    "issue.connector_acked": AuditEvent(
        "issue.connector_acked", "mutation", "An Issue Connector acked the events it posted to its threads."
    ),
    "issue.connector_feed_read": AuditEvent(
        "issue.connector_feed_read", "read", "An Issue Connector read the events of its linked reports."
    ),
    "issue.connector_links_read": AuditEvent(
        "issue.connector_links_read", "read", "An Issue Connector read its links to catch up after a resync."
    ),
    # -- 2026-09-08 LLM observability design §3.6 — the effective content-export
    # policy is written once at startup so the decision is in the trail.
    # Written by src/observability/content_policy.py with no actor: nobody
    # asks for it per request; the process announces what it will export.
    # The basis TEXT stays in instance.yaml — the row records only that one
    # was recorded.
    "observability.content_export": AuditEvent(
        "observability.content_export",
        "system",
        "The instance's effective content-export policy (mode, placement, approver) at startup.",
    ),
    # -- 2026-09-08 LLM observability design §3.12 -- the evaluation-corpus
    # export, both deliveries (pull and the scheduled push sink). One row
    # per pull request or push batch: window, count, content_mode,
    # placement and delivery ("pull"/"push") -- never the exported content
    # itself.
    "conversations.export": AuditEvent(
        "conversations.export",
        "read",
        "A conversation-corpus export was delivered -- an admin's pull request or a "
        "scheduled push-sink batch -- under the content-export policy.",
    ),
    # -- 2026-09-15 Artifacts (spec docs/superpowers/specs/2026-09-15-
    # artifacts-design.md, #2502) -- self-contained HTML/Markdown documents
    # published at a stable link, with versions, comments, passwords and
    # design systems (proposals and guests until migration 0156). Every action below is explicit
    # (no "artifact."/"design_system." DYNAMIC_ACTION_PREFIXES entry) so
    # the catalog stays a precise description of what Agnes can write for
    # this feature, per Task 3 of the implementation plan.
    "artifact.space.curate": AuditEvent("artifact.space.curate", "mutation", "Space curation changed atomically."),
    "artifact.space.set": AuditEvent("artifact.space.set", "mutation", "Space status changed."),
    "artifact.space.member.add": AuditEvent(
        "artifact.space.member.add", "mutation", "An artifact was added to a Space."
    ),
    "artifact.space.member.remove": AuditEvent(
        "artifact.space.member.remove", "mutation", "An artifact was removed from a Space."
    ),
    "artifact.page.create": AuditEvent("artifact.page.create", "mutation", "An artifact page was created."),
    "artifact.page.id.reserve": AuditEvent(
        "artifact.page.id.reserve", "mutation", "Page ids were reserved for new pages of an artifact."
    ),
    "artifact.page.version.create": AuditEvent(
        "artifact.page.version.create", "mutation", "An artifact page version was published."
    ),
    "artifact.page.trash": AuditEvent("artifact.page.trash", "mutation", "An artifact page was moved to the bin."),
    "artifact.page.restore": AuditEvent("artifact.page.restore", "mutation", "An artifact page was restored."),
    "artifact.page.move": AuditEvent("artifact.page.move", "mutation", "An artifact page was moved in the page tree."),
    "artifact.asset.uploaded": AuditEvent(
        "artifact.asset.uploaded", "mutation", "An image, video, audio clip or file was stored as an artifact asset."
    ),
    "artifact.asset.deleted": AuditEvent(
        "artifact.asset.deleted", "mutation", "An unused artifact asset was marked for deletion."
    ),
    "artifact.agent_content.grant": AuditEvent(
        "artifact.agent_content.grant", "mutation", "An artifact owner granted an agent content editing access."
    ),
    "artifact.agent_content.revoke": AuditEvent(
        "artifact.agent_content.revoke", "mutation", "An artifact owner revoked an agent content editing access."
    ),
    "artifact.create": AuditEvent("artifact.create", "mutation", "An artifact was created (version 1 submitted)."),
    "artifact.version.submit": AuditEvent(
        "artifact.version.submit", "mutation", "An Editor published a new version of an artifact."
    ),
    "artifact.version.delete": AuditEvent("artifact.version.delete", "mutation", "A version was deleted."),
    "artifact.look_lock.set": AuditEvent(
        "artifact.look_lock.set",
        "mutation",
        "The owner locked or unlocked the design and behaviour parts of a composed artifact.",
    ),
    "artifact.head.pin": AuditEvent(
        "artifact.head.pin",
        "mutation",
        "The artifact's head was pinned to a specific version (or unpinned back to latest).",
    ),
    "artifact.settings.update": AuditEvent(
        "artifact.settings.update",
        "mutation",
        "An artifact's settings changed (modes, reader menu, title, draft/final).",
    ),
    "artifact.visibility.update": AuditEvent(
        "artifact.visibility.update", "mutation", "An artifact's visibility changed (instance <-> public)."
    ),
    "artifact.password.set": AuditEvent(
        "artifact.password.set", "mutation", "A password was set (or replaced) on an artifact."
    ),
    "artifact.password.clear": AuditEvent("artifact.password.clear", "mutation", "An artifact's password was removed."),
    "artifact.link.rotate": AuditEvent(
        "artifact.link.rotate", "mutation", "An artifact's share_id was rotated, invalidating the old link."
    ),
    "artifact.cover.set": AuditEvent(
        "artifact.cover.set", "mutation", "An artifact's author cover image was set or replaced."
    ),
    "artifact.cover.clear": AuditEvent(
        "artifact.cover.clear", "mutation", "An artifact's author cover image was removed."
    ),
    "artifact.brain.add": AuditEvent(
        "artifact.brain.add",
        "mutation",
        "A Final artifact was added to the Brain as a Brain Artifact (params: domain_id, described).",
    ),
    "artifact.brain.remove": AuditEvent(
        "artifact.brain.remove",
        "mutation",
        "A Brain Artifact left the Brain: removed by its owner, an admin or a Domain Owner, reopened as Draft or trashed.",
    ),
    "artifact.trash": AuditEvent("artifact.trash", "mutation", "An artifact was moved to trash."),
    "artifact.review.trash": AuditEvent(
        "artifact.review.trash",
        "mutation",
        "A content review request moved artifacts to the trash, or previewed it with dry_run "
        "(params: dry_run, requested and the count of each per-item result; each actual move also writes "
        "artifact.trash).",
    ),
    "artifact.restore": AuditEvent("artifact.restore", "mutation", "A trashed artifact was restored."),
    "artifact.purge": AuditEvent(
        "artifact.purge", "mutation", "An artifact was permanently deleted (blobs enqueued for deletion)."
    ),
    "artifact.comment.create": AuditEvent(
        "artifact.comment.create",
        "mutation",
        "A comment was added to an artifact version — a passage comment or a document comment.",
    ),
    "artifact.comment.reply": AuditEvent(
        "artifact.comment.reply", "mutation", "A reply was added to a comment thread."
    ),
    "artifact.comment.delete": AuditEvent("artifact.comment.delete", "mutation", "A comment thread was deleted."),
    "artifact.comment.react": AuditEvent(
        "artifact.comment.react",
        "mutation",
        "A person set, changed or took back their reaction on someone else's comment or reply.",
    ),
    "artifact.comment.image_upload": AuditEvent(
        "artifact.comment.image_upload",
        "mutation",
        "A person who may comment on an artifact uploaded an image to attach to a comment or reply.",
    ),
    "artifact.share.update": AuditEvent(
        "artifact.share.update",
        "mutation",
        "An artifact's group grants, contribute/manage levels and/or direct per-person grants were changed "
        "(params: group_ids, removed, levels, user_ids, removed_user_ids — ids only, never emails; skipped and "
        "checked_user_ids when a partial save left some people out).",
    ),
    "artifact.share.left_out": AuditEvent(
        "artifact.share.left_out",
        "mutation",
        "A partial sharing save of an artifact left out everyone it would have given access, so nothing was changed "
        "(params: skipped with ids and reasons, checked_user_ids, and the unchanged stored sharing — never emails).",
    ),
    "artifact.share.outcome_check": AuditEvent(
        "artifact.share.outcome_check",
        "read",
        "Someone who may share an artifact checked who would get its live data under a sharing they were preparing. "
        "Nothing was changed (params: user_ids of the people who would gain access, people, skipped, blockers, or the "
        "error of a refused check — ids and counts only, never emails).",
    ),
    "artifact.data_approval.granted": AuditEvent(
        "artifact.data_approval.granted",
        "mutation",
        "An admin allowed one person an artifact's service-account live data (params: approval_id, user_id, "
        "account_id, tables, ends_at, replaces).",
    ),
    "artifact.data_approval.revoked": AuditEvent(
        "artifact.data_approval.revoked",
        "mutation",
        "An admin took one person's approval for an artifact's live data away.",
    ),
    "artifact.data_approval.lapsed": AuditEvent(
        "artifact.data_approval.lapsed",
        "mutation",
        "An approval for an artifact's live data stopped holding: it ended, or what it was given for changed.",
    ),
    "artifact.data_approval.list": AuditEvent(
        "artifact.data_approval.list",
        "read",
        "An admin read who may see which artifact's live data.",
    ),
    "artifact.data_approval.repeat": AuditEvent(
        "artifact.data_approval.repeat",
        "mutation",
        "An admin repeated a decision about an artifact's live data that already held; nothing changed.",
    ),
    "artifact.access.ended": AuditEvent(
        "artifact.access.ended",
        "mutation",
        "An access end date of an artifact passed: that target grants nothing from then on "
        "(params: target_kind, target_id, ends_at, recorded_at, schedule_id). Written once per end, "
        "when the end is first recorded.",
    ),
    "artifact.ownership.transfer": AuditEvent(
        "artifact.ownership.transfer", "mutation", "An artifact's ownership was transferred to another user."
    ),
    "artifact.ownership.bulk_reassign": AuditEvent(
        "artifact.ownership.bulk_reassign",
        "mutation",
        "An admin reassigned some or all of one person's artifacts to another owner in one request (summary row; each moved artifact also has its own artifact.ownership.transfer row).",
    ),
    "artifact.ownership.owned_list": AuditEvent(
        "artifact.ownership.owned_list", "read", "An admin listed the artifacts one person owns."
    ),
    "artifact.ownership.deactivated_owners": AuditEvent(
        "artifact.ownership.deactivated_owners",
        "read",
        "An admin listed deactivated people who still own artifacts.",
    ),
    "artifact.data_settings.update": AuditEvent(
        "artifact.data_settings.update",
        "mutation",
        "An artifact's live-data settings changed (mode, backing account, cadence, remote/snapshot flags).",
    ),
    "artifact.audience.update": AuditEvent(
        "artifact.audience.update",
        "mutation",
        "A service account's artifact audience (the groups it may serve live data to) was changed.",
    ),
    "artifact.viewer_session": AuditEvent(
        "artifact.viewer_session",
        "auth",
        "A one-time handoff code was redeemed on the artifacts host.",
    ),
    "artifact.viewer_session.end": AuditEvent(
        "artifact.viewer_session.end",
        "auth",
        "A browser signed out of its session on the artifacts host.",
    ),
    "artifact.embed_code.create": AuditEvent(
        "artifact.embed_code.create",
        "auth",
        "One-time embed codes were minted to frame an artifact: a version preview, the companion page, the viewer, "
        "or the viewer's page as it opened (via page_open). A code is not a read; spending it is.",
    ),
    "artifact.working_copy.create": AuditEvent(
        "artifact.working_copy.create",
        "mutation",
        "A person started a private working copy in the web editor, new or taken from an artifact's Markdown source.",
    ),
    "artifact.working_copy.delete": AuditEvent(
        "artifact.working_copy.delete",
        "mutation",
        "A person deleted their private working copy in the web editor, with its unpublished text.",
    ),
    "artifact.working_copy.edit": AuditEvent(
        "artifact.working_copy.edit",
        "mutation",
        "An edit was applied to a person's private working copy of an HTML artifact; nothing was published.",
    ),
    "artifact.working_copy.restore": AuditEvent(
        "artifact.working_copy.restore",
        "mutation",
        "A person's private working copy of an HTML artifact was returned to the content of an earlier kept revision.",
    ),
    "artifact.working_copy.publish": AuditEvent(
        "artifact.working_copy.publish",
        "mutation",
        "A working copy revision was published as an artifact version (or a retry returned the version it already made).",
    ),
    "artifact.working_copy.rebase": AuditEvent(
        "artifact.working_copy.rebase",
        "mutation",
        "A working copy was moved onto the artifact's newest version, optionally with its text replaced, so it can be published on top.",
    ),
    "artifact.working_copy.assist": AuditEvent(
        "artifact.working_copy.assist",
        "mutation",
        "A person asked the editor assistant for a proposal for selected text (returned, not saved; the model "
        "call itself is in the llm_calls ledger and the daily spend reservation in the assistant's own table).",
    ),
    "artifact.working_copy.assist_outcome": AuditEvent(
        "artifact.working_copy.assist_outcome",
        "mutation",
        "The browser reported whether the person accepted or rejected an editor assistant proposal "
        "(measurement only; the first outcome of a turn wins).",
    ),
    "artifact.working_copy.assist_chat_clear": AuditEvent(
        "artifact.working_copy.assist_chat_clear",
        "mutation",
        "The person erased the editor assistant conversation saved with their working copy to start a new one "
        "(the conversation is also cleared when the draft is published, which the publish row covers).",
    ),
    "artifact.working_copy.preview_code": AuditEvent(
        "artifact.working_copy.preview_code",
        "auth",
        "A single-use code was minted that lets the reader host render one saved revision of a working copy.",
    ),
    "artifact.data.refresh": AuditEvent(
        "artifact.data.refresh",
        "mutation",
        "An artifact's live data was refreshed (a shared refresh job was queued, or a viewer's own run).",
    ),
    "artifact.prepared_numbers.consent_on": AuditEvent(
        "artifact.prepared_numbers.consent_on",
        "mutation",
        "A reader switched on prepared numbers for one per-reader report in their own browser: the server keeps that "
        "reader's numbers encrypted and prepares them each working-day morning with the reader's own sign-in.",
    ),
    "artifact.prepared_numbers.consent_off": AuditEvent(
        "artifact.prepared_numbers.consent_off",
        "mutation",
        "Prepared numbers were switched off for one report or several (by the reader, by a disconnect of the "
        "sign-in they use, or because the reader lost access); the kept numbers and their key were deleted.",
    ),
    "artifact.prepared_numbers.read": AuditEvent(
        "artifact.prepared_numbers.read",
        "read",
        "A reader's own prepared numbers of one report were handed to that reader's browser session.",
    ),
    "artifact.prepared_numbers.prepare": AuditEvent(
        "artifact.prepared_numbers.prepare",
        "system",
        "The server prepared one reader's numbers of one report in the morning window with that reader's own sign-in "
        "(params carry the outcome, error code and call count, never a value).",
    ),
    "artifact.data.filtered_run": AuditEvent(
        "artifact.data.filtered_run",
        "mutation",
        "A reader ran a verified-metric entry of an artifact with their own filters (served from cache or queued/run).",
    ),
    "artifact.code_review.complete": AuditEvent(
        "artifact.code_review.complete",
        "system",
        "The security review that viewer-mode live data waits for reached a verdict on one artifact version "
        "(approved, flagged, needs_admin or error; reviewer = model id or 'scan').",
    ),
    "artifact.code_review.rerun": AuditEvent(
        "artifact.code_review.rerun",
        "mutation",
        "An artifact Editor or an admin asked for a fresh security review of one version.",
    ),
    "artifact.code_review.override": AuditEvent(
        "artifact.code_review.override",
        "mutation",
        "An admin approved a version's viewer-mode live data despite the security review ('approve anyway'), "
        "or revoked an approval; the reason is stored on the version.",
    ),
    "artifact.code_review.model_probe": AuditEvent(
        "artifact.code_review.model_probe",
        "mutation",
        "An admin's test call to the model the artifact security check would use (the 'Test model' button, "
        "or the check a save of a new model runs first); records the model, provider, outcome and reason, "
        "and a failed check on save means the model was not saved.",
    ),
    "artifact.unlock": AuditEvent(
        "artifact.unlock",
        "auth",
        "A password-protected artifact was unlocked on the artifacts host.",
    ),
    "artifact.guest.sign_in_requested": AuditEvent(
        "artifact.guest.sign_in_requested",
        "auth",
        "Someone asked for a guest sign-in code for an artifact on the artifacts host; params name the guest and "
        "the challenge only when the address was invited, never the address, the code or the link.",
    ),
    "artifact.guest.sign_in": AuditEvent(
        "artifact.guest.sign_in",
        "auth",
        "An invited guest signed in to one artifact with a sign-in code or link; params name the guest id, "
        "which is not an Agnes user.",
    ),
    "artifact.guest.sign_in_failed": AuditEvent(
        "artifact.guest.sign_in_failed",
        "auth",
        "A guest sign-in code or link for an artifact was not accepted (wrong, used, expired or out of attempts).",
    ),
    "artifact.guest.sign_out": AuditEvent(
        "artifact.guest.sign_out",
        "auth",
        "A guest signed out of their guest session on the artifacts host.",
    ),
    "artifact.reader_draft.save": AuditEvent(
        "artifact.reader_draft.save",
        "mutation",
        "A reader's unsent answers to an artifact form were kept on the server for them: counts only, never the text.",
    ),
    "artifact.reader_draft.discard": AuditEvent(
        "artifact.reader_draft.discard",
        "mutation",
        "A reader removed their unsent answers to an artifact form for one version from the server.",
    ),
    "artifact.form_response.replay": AuditEvent(
        "artifact.form_response.replay",
        "mutation",
        "A reader sent again a form answer that was already saved under the same ref; nothing new was created.",
    ),
    "artifact.guest.invite": AuditEvent(
        "artifact.guest.invite",
        "mutation",
        "A person outside the organization was invited to one artifact as a guest, or invited again; earlier "
        "guest sessions and codes for that invitation end.",
    ),
    "artifact.guest.update": AuditEvent(
        "artifact.guest.update",
        "mutation",
        "A guest invitation's role or end date changed; a role change ends the guest's sessions and codes.",
    ),
    "artifact.guest.revoke": AuditEvent(
        "artifact.guest.revoke",
        "mutation",
        "A guest was removed from an artifact; their sessions and codes end at once and the record stays for "
        "attribution.",
    ),
    "artifact.guest.list": AuditEvent(
        "artifact.guest.list",
        "read",
        "A manager read the guests invited to an artifact: their names, emails, roles and expiry.",
    ),
    "artifact.guest.challenge_key_rotate": AuditEvent(
        "artifact.guest.challenge_key_rotate",
        "mutation",
        "An admin replaced the secret guest sign-in codes and links are checked with; every guest session and unused "
        "code and link then ended. The row never holds the secret.",
    ),
    "artifact.guest.sessions_invalidated": AuditEvent(
        "artifact.guest.sessions_invalidated",
        "auth",
        "Every guest session and unused guest sign-in code on the instance ended because artifact guests were "
        "turned off.",
    ),
    "artifact.read": AuditEvent(
        "artifact.read", "read", "An artifact's metadata or content was read through the main API."
    ),
    "artifact.thumbs.read": AuditEvent(
        "artifact.thumbs.read",
        "read",
        "A bundle of artifact card thumbnails was read; params hold the width and how many ids were asked for "
        "and returned.",
    ),
    "artifact.presence.read": AuditEvent(
        "artifact.presence.read",
        "read",
        "A reader saw who else is reading an artifact page now (names of readers who chose to be shown); "
        "one row per person, artifact and page per 15 minutes, params hold only the version and the count listed.",
    ),
    "artifact.sheet.create": AuditEvent(
        "artifact.sheet.create",
        "mutation",
        "A Sheet was created, empty or from an uploaded xlsx file, with its first version and its shared draft.",
    ),
    "artifact.sheet.write": AuditEvent(
        "artifact.sheet.write",
        "mutation",
        "Cells or an editor change were written to a Sheet draft (or a retry returned the stored receipt).",
    ),
    "artifact.sheet.import": AuditEvent(
        "artifact.sheet.import",
        "mutation",
        "A Sheet draft's workbook was replaced by an uploaded xlsx file.",
    ),
    "artifact.sheet.publish": AuditEvent(
        "artifact.sheet.publish",
        "mutation",
        "A Sheet draft revision was published as a version (or a retry returned the version it already made).",
    ),
    "artifact.sheet.reset": AuditEvent(
        "artifact.sheet.reset",
        "mutation",
        "A Sheet draft was replaced by the workbook of one of its published versions.",
    ),
    "artifact.sheet.rebase": AuditEvent(
        "artifact.sheet.rebase",
        "mutation",
        "A Sheet draft was based on the latest published version so it can be published on top.",
    ),
    "artifact.sheet.read": AuditEvent(
        "artifact.sheet.read",
        "read",
        "A Sheet draft, its workbook or a range of its cells were read by an editor.",
    ),
    "artifact.import_requested": AuditEvent(
        "artifact.import_requested",
        "mutation",
        "A person uploaded an artifact ZIP for import; the row names the new artifact, never any content.",
    ),
    "artifact.imported": AuditEvent(
        "artifact.imported",
        "mutation",
        "An artifact import finished and the imported artifact became visible; the row records the export id "
        "and the counts of versions, pages, comments and decisions, never any content.",
    ),
    "artifact.exported": AuditEvent(
        "artifact.exported",
        "read",
        "An Editor or admin exported a whole artifact as a ZIP archive; the row records the export id and the "
        "counts of versions, pages, comments and decisions, never any content.",
    ),
    "artifact.view": AuditEvent(
        "artifact.view",
        "read",
        "A signed-in reader opened an artifact on the artifacts host. One row per (user, artifact) per "
        "15-minute window, not per request; anonymous public-link visitors and view-as opens write none.",
    ),
    "ui_preview.feedback_submitted": AuditEvent(
        "ui_preview.feedback_submitted",
        "mutation",
        "A user voted on an opt-in UI preview (thumbs up or down, optional comment); the row records the "
        "preview key and the vote, never the comment.",
    ),
    "ui_preview.feedback_read": AuditEvent(
        "ui_preview.feedback_read",
        "read",
        "An admin read the visits, votes and comments collected for an opt-in UI preview.",
    ),
    "artifact.usage": AuditEvent("artifact.usage", "read", "An admin read artifacts storage/usage statistics."),
    "artifact.admin.overview": AuditEvent(
        "artifact.admin.overview",
        "read",
        "An admin read one section of the instance-wide artifacts overview (counts, owners, states; no content).",
    ),
    "artifact.admin.inventory": AuditEvent(
        "artifact.admin.inventory",
        "read",
        "An admin read or downloaded the artifact inventory, the instance-wide list of artifacts with their "
        "titles, owners, sharing and opens (no content); params carry the format, window, sort, the names of "
        "the filters used, the search's length, the row counts and whether every title was shown.",
    ),
    "artifact.public_link.admin_off": AuditEvent(
        "artifact.public_link.admin_off",
        "mutation",
        "An admin turned off one artifact's public link; params carry the reason's length and a reference, "
        "the owner was notified with the reason.",
    ),
    "artifact.preview.admin_retry": AuditEvent(
        "artifact.preview.admin_retry",
        "mutation",
        "An admin queued failed artifact previews of current versions again (at most 500 per call); params "
        "carry the counts and the reason's length and a reference.",
    ),
    # Wave 2 Task 5 (spec §3): readership and change webhooks.
    "artifact.reads.read": AuditEvent(
        "artifact.reads.read", "read", "A manager read an artifact's readership summary and recent reads."
    ),
    "artifact.visits.read": AuditEvent(
        "artifact.visits.read", "read", "A manager read an artifact's measured public-link visits."
    ),
    "artifact.webhook.create": AuditEvent(
        "artifact.webhook.create", "mutation", "A change webhook was registered on an artifact."
    ),
    "artifact.webhook.delete": AuditEvent(
        "artifact.webhook.delete", "mutation", "A change webhook was deleted from an artifact."
    ),
    "artifact.webhook.test": AuditEvent(
        "artifact.webhook.test",
        "mutation",
        "A manager sent one test delivery to an artifact's change webhook (an outbound request).",
    ),
    "artifact.related.add": AuditEvent(
        "artifact.related.add", "mutation", "An Editor linked an artifact to another as related."
    ),
    "artifact.related.remove": AuditEvent(
        "artifact.related.remove", "mutation", "An Editor removed a related link between two artifacts."
    ),
    "artifact.tags.update": AuditEvent(
        "artifact.tags.update", "mutation", "A user changed their own private tags on an artifact."
    ),
    # Readers' watches (src/artifacts/watches.py): a user's own delivery
    # channels and the artifacts routed into them. The owner never sees them.
    "artifact.webhook.test_url": AuditEvent(
        "artifact.webhook.test_url",
        "mutation",
        "A manager sent one test delivery to a URL before saving it as a webhook (an outbound request).",
    ),
    "artifact.watch_channel.create": AuditEvent(
        "artifact.watch_channel.create",
        "mutation",
        "A user created a watch channel (their URL or their agent) for artifact change digests.",
    ),
    "artifact.watch_channel.update": AuditEvent(
        "artifact.watch_channel.update",
        "mutation",
        "A user renamed, retuned or switched on/off one of their artifact watch channels.",
    ),
    "artifact.watch_channel.delete": AuditEvent(
        "artifact.watch_channel.delete",
        "mutation",
        "A user deleted one of their artifact watch channels and every watch using it.",
    ),
    "artifact.watch_channel.test": AuditEvent(
        "artifact.watch_channel.test",
        "mutation",
        "A user sent one test through their watch channel (a signed POST, or one run of their agent).",
    ),
    "artifact.watch.create": AuditEvent(
        "artifact.watch.create", "mutation", "A user started watching an artifact through one of their channels."
    ),
    "artifact.watch.update": AuditEvent(
        "artifact.watch.update", "mutation", "A user changed which kinds of change one of their watches delivers."
    ),
    "artifact.watch.delete": AuditEvent(
        "artifact.watch.delete", "mutation", "A user stopped watching an artifact through one of their channels."
    ),
    "artifact.follow.add": AuditEvent(
        "artifact.follow.add", "mutation", "A user followed an artifact by hand, clearing any earlier unfollow."
    ),
    "artifact.follow.remove": AuditEvent(
        "artifact.follow.remove", "mutation", "A user unfollowed an artifact, cancelling its undelivered events."
    ),
    "artifact.recent.clear": AuditEvent(
        "artifact.recent.clear",
        "mutation",
        "A person cleared their own Recently opened history of artifacts; params hold only how many entries went.",
    ),
    "artifact.recent.remove": AuditEvent(
        "artifact.recent.remove",
        "mutation",
        "A person removed one artifact from their own Recently opened history; which one is not recorded.",
    ),
    "artifact.recent.settings_update": AuditEvent(
        "artifact.recent.settings_update",
        "mutation",
        "A person changed how long their own Recently opened history is kept; params hold the new number of days.",
    ),
    "chief_of_staff.bound": AuditEvent(
        "chief_of_staff.bound",
        "mutation",
        "The server bound a person's Default agent to them as the one agent that works for them.",
    ),
    "chief_of_staff.merged": AuditEvent(
        "chief_of_staff.merged",
        "mutation",
        "The server merged a person's separate older agent into their Default agent; params hold "
        "the retired agent id and the counts of what moved, never any content.",
    ),
    "chief_of_staff.about.update": AuditEvent(
        "chief_of_staff.about.update",
        "mutation",
        "A person replaced the About section of their Default agent (the text is not recorded).",
    ),
    "personal_agent.settings.update": AuditEvent(
        "personal_agent.settings.update",
        "mutation",
        "A user changed their Artifact updates settings (automatic following, digest time, time zone).",
    ),
    "personal_agent.missed.report": AuditEvent(
        "personal_agent.missed.report",
        "mutation",
        "A user reported a change their Artifact updates judged unimportant as one it should have told them about.",
    ),
    "personal_agent.rule.set": AuditEvent(
        "personal_agent.rule.set",
        "mutation",
        "A user's chat turn proposed a standing rule for their Artifact updates; it takes effect only when the user confirms it (the rule text is not recorded).",
    ),
    "personal_agent.rule.remove": AuditEvent(
        "personal_agent.rule.remove",
        "mutation",
        "A user's chat turn proposed removing a standing rule of their Artifact updates; it takes effect only when the user confirms it.",
    ),
    "personal_agent.rule.confirm": AuditEvent(
        "personal_agent.rule.confirm",
        "mutation",
        "A user confirmed a proposed standing rule or removal for their Artifact updates with their own credential.",
    ),
    "personal_agent.rule.reject": AuditEvent(
        "personal_agent.rule.reject",
        "mutation",
        "A user rejected a proposed standing rule or removal for their Artifact updates.",
    ),
    "artifact.watch.list_all": AuditEvent(
        "artifact.watch.list_all", "read", "An admin listed every user's watches on an artifact (support)."
    ),
    "artifact.version.summary.update": AuditEvent(
        "artifact.version.summary.update",
        "mutation",
        "A version's author or an artifact manager edited that version's summary or keywords.",
    ),
    "artifact.version.summary.suggest": AuditEvent(
        "artifact.version.summary.suggest",
        "mutation",
        "A version's author or an artifact manager asked the server-side model for a summary "
        "suggestion (returned to them, not saved; the model call itself is in the llm_calls ledger).",
    ),
    "artifact.decision.create": AuditEvent(
        "artifact.decision.create", "mutation", "An Editor recorded a decision on an artifact."
    ),
    "artifact.decision.update": AuditEvent(
        "artifact.decision.update", "mutation", "An Editor edited or superseded a decision recorded on an artifact."
    ),
    "artifact.decision.delete": AuditEvent(
        "artifact.decision.delete", "mutation", "An Editor deleted a decision recorded on an artifact."
    ),
    "artifact.decision.suggest": AuditEvent(
        "artifact.decision.suggest",
        "mutation",
        "An Editor asked the server-side model to draft decisions for a version (returned to them, not saved; "
        "the model call itself is in the llm_calls ledger).",
    ),
    "workflow.create": AuditEvent(
        "workflow.create",
        "mutation",
        "A person or their agent saved a new workflow as an Artifact: its definition passed validation; "
        "nothing was activated.",
    ),
    "workflow.run.start": AuditEvent(
        "workflow.run.start",
        "mutation",
        "The workflow's owner started a live run of its active version.",
    ),
    "workflow.run.test": AuditEvent(
        "workflow.run.test",
        "mutation",
        "The workflow's owner started a test run: reads run live, writes are simulated; it may start at a step seeded from a saved run or replay an earlier run's input.",
    ),
    "workflow.run.rerun": AuditEvent(
        "workflow.run.rerun",
        "mutation",
        "The workflow's owner or an active deputy ran a failed live run again from its failed step: a new live run "
        "takes over the steps that succeeded and runs the rest; the failed run and the count of steps taken over "
        "are recorded.",
    ),
    "workflow.run.form": AuditEvent(
        "workflow.run.form",
        "mutation",
        "A person submitted a workflow's form and started a live run with the owner's authority; only the run id "
        "and whether it was new are recorded, never the answers.",
    ),
    "workflow.form.view": AuditEvent(
        "workflow.form.view",
        "read",
        "A person opened a workflow's form or listed their submissions of it; the answers are never recorded.",
    ),
    "workflow.run_card.view": AuditEvent(
        "workflow.run_card.view",
        "read",
        "A chat agent showed a person a Run card for a workflow, or the card reloaded; nothing was started.",
    ),
    "workflow.run.finish": AuditEvent(
        "workflow.run.finish",
        "mutation",
        "A workflow run ended: the run, its workflow version, who it ran as, who activated it, the result and the "
        "references of what it sent (for example the job run it started). Kept after the run's detail is pruned.",
    ),
    "workflow.role.resolve": AuditEvent(
        "workflow.role.resolve",
        "system",
        "A workflow run turned a role address in a binding (for example lead:Finance / Controlling) into the person "
        "it asked: the run, the step, the binding, the address and the person's email.",
    ),
    "workflow.run.cancel": AuditEvent(
        "workflow.run.cancel",
        "mutation",
        "A workflow run and every run nested in it were asked to stop; an attempt in flight became outcome-unknown.",
    ),
    "workflow.invocation.reconcile": AuditEvent(
        "workflow.invocation.reconcile",
        "mutation",
        "A person settled a workflow action whose outcome was unknown as sent or not sent, as the owner, an "
        "active deputy or the person whose connection made the send; the note is kept with the receipt, "
        "never in the audit row.",
    ),
    "workflow.run.read": AuditEvent(
        "workflow.run.read",
        "read",
        "An Editor read a workflow run with its step outputs, attempts and receipts.",
    ),
    "workflow.step_data.query": AuditEvent(
        "workflow.step_data.query",
        "read",
        "The agent of a running workflow step queried the tables its step names, as the workflow's owner.",
    ),
    "workflow.step_data.search": AuditEvent(
        "workflow.step_data.search",
        "read",
        "The agent of a running workflow step searched a collection its step names, as the workflow's owner.",
    ),
    "workflow.step_data.read": AuditEvent(
        "workflow.step_data.read",
        "read",
        "The agent of a running workflow step read a file of a collection its step names, as the workflow's owner.",
    ),
    "workflow.version.create": AuditEvent(
        "workflow.version.create",
        "mutation",
        "An Editor saved a new version of a workflow: its definition passed validation; nothing was activated.",
    ),
    "workflow.version.restore": AuditEvent(
        "workflow.version.restore",
        "mutation",
        "An Editor saved an older version's definition of a workflow as a new version; nothing was activated.",
    ),
    "workflow.approval.decide": AuditEvent(
        "workflow.approval.decide",
        "mutation",
        "A person approved or rejected one proposed outside action of a workflow run, as the named approver, "
        "the owner or an active deputy; the content is identified by its hash, never recorded.",
    ),
    "workflow.task.answer": AuditEvent(
        "workflow.task.answer",
        "mutation",
        "A person answered a workflow step that was given to them by name; the answer is never recorded.",
    ),
    "workflow.activate": AuditEvent(
        "workflow.activate",
        "mutation",
        "A workflow's owner activated a version after a green readiness check; the pinned digest, authority "
        "epoch and the disclosures the owner acknowledged are recorded.",
    ),
    "workflow.deactivate": AuditEvent(
        "workflow.deactivate", "mutation", "A workflow's owner retired its active activation."
    ),
    "workflow.pause": AuditEvent(
        "workflow.pause",
        "mutation",
        "A workflow was paused by its owner, by an active deputy, or by the workflow watcher after repeated failed runs.",
    ),
    "workflow.resume": AuditEvent(
        "workflow.resume", "mutation", "A paused workflow was resumed by its owner or by an active deputy."
    ),
    "workflow.consent.grant": AuditEvent(
        "workflow.consent.grant",
        "mutation",
        "A person agreed to lend their own connection to a workflow for named operations; the workflow's "
        "authority epoch moved and the owner was told.",
    ),
    "workflow.consent.ask": AuditEvent(
        "workflow.consent.ask",
        "mutation",
        "A workflow's owner asked the people whose consent or lent agent a version still misses to lend it; "
        "each got one notification per missing consent and authority epoch.",
    ),
    "workflow.consent.revoke": AuditEvent(
        "workflow.consent.revoke",
        "mutation",
        "A consent was withdrawn by the person who gave it or by the workflow's owner; the authority epoch "
        "moved and an active workflow was paused.",
    ),
    "workflow.event_webhook.set": AuditEvent(
        "workflow.event_webhook.set",
        "mutation",
        "A workflow's owner set the HTTPS address that receives its run events and got a new signing secret; "
        "events still queued for the old address were dropped. Only the host is recorded, never the full address or the secret.",
    ),
    "workflow.event_webhook.remove": AuditEvent(
        "workflow.event_webhook.remove",
        "mutation",
        "A workflow's owner removed the address that receives its run events; events still queued were dropped.",
    ),
    "workflow.event_webhook.rotate": AuditEvent(
        "workflow.event_webhook.rotate",
        "mutation",
        "A workflow's owner replaced the signing secret of its run-event address; the secret is never recorded.",
    ),
    "workflow.event_webhook.reenable": AuditEvent(
        "workflow.event_webhook.reenable",
        "mutation",
        "A workflow's owner turned run-event deliveries back on after repeated failures had stopped them.",
    ),
    "workflow.recipients.preview": AuditEvent(
        "workflow.recipients.preview",
        "read",
        "A workflow's owner previewed who a recipients step would contact now; its query ran read-only with the "
        "owner's data access and nothing was sent. Only the step and the count are recorded.",
    ),
    "workflow.event_webhook.read": AuditEvent(
        "workflow.event_webhook.read",
        "read",
        "A workflow's owner read the address that receives its run events and its delivery health; the secret is never shown.",
    ),
    "workflow.webhook_trigger.arm": AuditEvent(
        "workflow.webhook_trigger.arm",
        "mutation",
        "A workflow's owner armed the signed webhook that starts the workflow, or armed it again with a new secret. "
        "Only the provider and limits are recorded, never the secret.",
    ),
    "workflow.webhook_trigger.disarm": AuditEvent(
        "workflow.webhook_trigger.disarm",
        "mutation",
        "A workflow's owner turned off the signed webhook that starts the workflow.",
    ),
    "workflow.webhook_trigger.rotate": AuditEvent(
        "workflow.webhook_trigger.rotate",
        "mutation",
        "A workflow's owner replaced the signing secret of its webhook trigger; the secret is never recorded.",
    ),
    "workflow.webhook_trigger.read": AuditEvent(
        "workflow.webhook_trigger.read",
        "read",
        "A workflow's owner read its webhook trigger settings and delivery counts; the secret is never shown.",
    ),
    "workflow_trigger.fire": AuditEvent(
        "workflow_trigger.fire",
        "system",
        "A signed delivery reached a workflow's webhook trigger and was accepted, ignored, recognised as a repeat "
        "or refused for a limit. Only the provider, outcome, run id and size are recorded, never the payload.",
    ),
    "workflow_trigger.rejected": AuditEvent(
        "workflow_trigger.rejected",
        "system",
        "A delivery to a workflow's webhook trigger failed authentication (bad signature, stale timestamp or "
        "unreadable secret).",
    ),
    "workflow.deputy.set": AuditEvent(
        "workflow.deputy.set", "mutation", "A workflow's owner named a deputy until an end date."
    ),
    "workflow.deputy.remove": AuditEvent(
        "workflow.deputy.remove", "mutation", "A workflow's owner ended a deputy grant."
    ),
    "workflow.handover": AuditEvent(
        "workflow.handover",
        "mutation",
        "A workflow changed owner, by its owner's handover or an admin's transfer: it was paused, the authority "
        "epoch moved, pending approvals were voided and consents that do not allow succession lapsed; params "
        "say who did it (by) and how many approvals, tasks, consents and deputies it ended.",
    ),
    "workflow.job_grant": AuditEvent(
        "workflow.job_grant",
        "mutation",
        "An admin granted a service workflow the one service app job it may start, bound to the app's "
        "service account at that moment.",
    ),
    "workflow.job_revoke": AuditEvent(
        "workflow.job_revoke",
        "mutation",
        "An admin revoked a service workflow's job grant; new runs can no longer start the job.",
    ),
    "artifact.action.prepare": AuditEvent(
        "artifact.action.prepare",
        "mutation",
        "A reader prepared a report action: its inputs were frozen from their own results into a private "
        "preview of the task; nothing was sent.",
    ),
    "artifact.action.read": AuditEvent(
        "artifact.action.read",
        "read",
        "A reader opened a report action's frozen preview, or a legacy action run: its status and, for the "
        "reader who owns it, the frozen task and numbers.",
    ),
    "artifact.action.approval": AuditEvent(
        "artifact.action.approval",
        "mutation",
        "Retired: a reader's answer to the external change a running report action asked to make. Rows written "
        "before report actions opened a pre-filled chat instead of running an agent.",
    ),
    "artifact.action.confirm": AuditEvent(
        "artifact.action.confirm",
        "mutation",
        "Retired: a reader's confirmation of a prepared report action. Rows written before report actions "
        "opened a pre-filled chat instead of running an agent.",
    ),
    "artifact.access_request.create": AuditEvent(
        "artifact.access_request.create",
        "mutation",
        "A signed-in person asked an artifact's owner for Reader access from a link they could not open "
        "(the message is never recorded).",
    ),
    "artifact.access_request.approve": AuditEvent(
        "artifact.access_request.approve",
        "mutation",
        "An artifact's owner or an Admin approved an access request, granting the requester Reader access.",
    ),
    "artifact.access_request.decline": AuditEvent(
        "artifact.access_request.decline",
        "mutation",
        "An artifact's owner or an Admin declined an access request.",
    ),
    "artifact.access_request.decide": AuditEvent(
        "artifact.access_request.decide",
        "mutation",
        "A refused or failed attempt to answer an access request, written by the audit fallback: resource names the request path, params carry the response status.",
    ),
    "artifact.access_request.view": AuditEvent(
        "artifact.access_request.view",
        "read",
        "A signed-in person opened the Request access page of an artifact link; with the context switch on the "
        "response names the artifact's owner (never an email).",
    ),
    "artifact.access_request.list": AuditEvent(
        "artifact.access_request.list",
        "read",
        "An artifact's owner or an Admin listed access requests, which carry requesters' names, emails and messages.",
    ),
    "artifact.ownership.offer": AuditEvent(
        "artifact.ownership.offer",
        "mutation",
        "An artifact's owner offered it to another person, who becomes the owner only by accepting (the message "
        "is never recorded, only its length).",
    ),
    "artifact.ownership.offer_accept": AuditEvent(
        "artifact.ownership.offer_accept",
        "mutation",
        "The person an artifact was offered to accepted it, or called accept again: a same-actor replay is logged "
        "again as offer_accept with status 200 (and a refused attempt with its error status) by the audit fallback, "
        "but no second artifact.ownership.transfer row is written.",
    ),
    "artifact.ownership.offer_decline": AuditEvent(
        "artifact.ownership.offer_decline",
        "mutation",
        "The person an artifact was offered to declined the ownership offer.",
    ),
    "artifact.ownership.offer_cancel": AuditEvent(
        "artifact.ownership.offer_cancel",
        "mutation",
        "The owner withdrew a pending ownership offer.",
    ),
    "artifact.ownership.offer_close": AuditEvent(
        "artifact.ownership.offer_close",
        "system",
        "A pending ownership offer was closed by something other than its two people: the artifact was binned or "
        "deleted, a person was deactivated, the artifact became a workflow, or ownership changed another way "
        "(params carry close_reason).",
    ),
    "artifact.ownership.offer_view": AuditEvent(
        "artifact.ownership.offer_view",
        "read",
        "The owner or the offered person read an ownership offer, which carries the artifact's title, both "
        "people's names and emails and the owner's message.",
    ),
    "artifact.gc": AuditEvent(
        "artifact.gc",
        "system",
        "The artifacts garbage collector ran (outbox drain, reserved expiry, reconcile).",
    ),
    # Task 8: the reconcile pass's own finding, one row per key the metadata
    # database still references but the bucket no longer has -- a real
    # integrity problem, distinct from "artifact.gc"'s per-run summary.
    "artifact.blob_missing": AuditEvent(
        "artifact.blob_missing",
        "system",
        "The reconcile pass found an artifact or design-system blob the database "
        "still references, but the object store no longer has.",
    ),
    "design_system.create": AuditEvent("design_system.create", "mutation", "A design system was created."),
    "design_system.read": AuditEvent(
        "design_system.read",
        "read",
        "A design system's bundle, tokens or starter were read.",
    ),
    "content_system.read": AuditEvent(
        "content_system.read",
        "read",
        "A content system's brief and payload were read.",
    ),
    "content_system.import_examples": AuditEvent(
        "content_system.import_examples",
        "mutation",
        "The worked examples for document types and writing styles were imported as artifacts.",
    ),
    "design_system.version": AuditEvent(
        "design_system.version", "mutation", "A new version of a design system's token bundle was added."
    ),
    "design_system.fork": AuditEvent(
        "design_system.fork", "mutation", "A design system was forked into a new, independent one."
    ),
    "design_system.update": AuditEvent(
        "design_system.update", "mutation", "A design system's name/description was updated."
    ),
    "design_system.delete": AuditEvent("design_system.delete", "mutation", "A design system was deleted."),
    # Migration 0156 (2026-09-23): one comment model. An Editor marks a
    # thread addressed in a version, dismisses or reopens it; its author may
    # withdraw it. Replaces "artifact.comment.resolve" and
    # "artifact.feedback.status" (see LEGACY_ALIASES).
    "artifact.comment.status": AuditEvent(
        "artifact.comment.status",
        "mutation",
        "A comment's status changed — addressed in a version, dismissed, withdrawn by its author, or reopened.",
    ),
    # Workspace usage telemetry (design 2026-09-26 §2, Task 4): the OTLP
    # collector's auth headers (a vault secret), the admin "Send test", and
    # the delivery-health status read.
    "artifact.usage_telemetry.headers.set": AuditEvent(
        "artifact.usage_telemetry.headers.set",
        "mutation",
        "The workspace usage-telemetry OTLP auth headers were set/rotated in the vault.",
    ),
    "artifact.usage_telemetry.headers.clear": AuditEvent(
        "artifact.usage_telemetry.headers.clear",
        "mutation",
        "The workspace usage-telemetry OTLP auth headers were cleared from the vault.",
    ),
    "artifact.usage_telemetry.headers.read": AuditEvent(
        "artifact.usage_telemetry.headers.read",
        "read",
        "The workspace usage-telemetry OTLP auth headers' presence was read (never a value).",
    ),
    "artifact.store_credentials.set": AuditEvent(
        "artifact.store_credentials.set",
        "mutation",
        "The artifact object store's access key and secret key were set/rotated in the vault.",
    ),
    "artifact.store_credentials.clear": AuditEvent(
        "artifact.store_credentials.clear",
        "mutation",
        "The artifact object store's access key and secret key were cleared from the vault.",
    ),
    "artifact.store_credentials.read": AuditEvent(
        "artifact.store_credentials.read",
        "read",
        "The artifact object store's credential presence and source were read (never a value).",
    ),
    "artifact.store.probe": AuditEvent(
        "artifact.store.probe",
        "mutation",
        "An admin tested the artifact object store, writing, reading back and deleting one probe object.",
    ),
    "workflow.reply_mailbox.set": AuditEvent(
        "workflow.reply_mailbox.set",
        "mutation",
        "The IMAP credentials of the mailbox that receives replies to workflow emails were set or rotated in the vault.",
    ),
    "workflow.reply_mailbox.clear": AuditEvent(
        "workflow.reply_mailbox.clear",
        "mutation",
        "The IMAP credentials of the workflow reply mailbox were cleared from the vault.",
    ),
    "workflow.reply_mailbox.read": AuditEvent(
        "workflow.reply_mailbox.read",
        "read",
        "The presence of the workflow reply mailbox credentials was read (never a value).",
    ),
    "artifact.usage_telemetry.test": AuditEvent(
        "artifact.usage_telemetry.test",
        "mutation",
        "An admin sent one synthetic usage-telemetry record to the configured OTLP endpoint (an outbound request).",
    ),
    "artifact.usage_telemetry.status.read": AuditEvent(
        "artifact.usage_telemetry.status.read",
        "read",
        "An admin read the workspace usage-telemetry delivery status (backlog, last success/error, paused).",
    ),
    # Desktop/MCP access to an agent run's generated output files (TEAG-234).
    # The LIST route (GET /api/v1/jobs/{job_id}/files) stays `exempt:self`,
    # same as its sibling GET /api/v1/sessions/{session_id}/artifacts — it
    # hands back filenames and sizes only, never content. The DOWNLOAD route
    # hands back the actual bytes, so it is a real, cataloged read action —
    # same tier as `agent.job_read` and `agent.session.artifact_download`.
    "agent.job_file_download": AuditEvent(
        "agent.job_file_download",
        "read",
        "A file produced by a background agent-response job's run was downloaded by its owner "
        "(GET /api/v1/jobs/{job_id}/files/download).",
    ),
    "agent.session_file_download": AuditEvent(
        "agent.session_file_download",
        "read",
        "A file an agent session produced was downloaded by its owner "
        "(GET /api/v1/sessions/{session_id}/files/download).",
    ),
    "agent.session_file_link": AuditEvent(
        "agent.session_file_link",
        "mutation",
        "The owner minted a short-lived signed link to a file an agent session produced "
        "(POST /api/v1/sessions/{session_id}/files/link); the token itself is never recorded.",
    ),
    "agent.session_file_shared_download": AuditEvent(
        "agent.session_file_shared_download",
        "read",
        "A file an agent session produced was downloaded through a signed link, "
        "without a credential header (GET /api/v1/files/shared/{token}).",
    ),
    "observability.otlp_headers.set": AuditEvent(
        "observability.otlp_headers.set",
        "mutation",
        "The OTLP trace collector's auth headers were set/rotated in the vault.",
    ),
    "observability.otlp_headers.clear": AuditEvent(
        "observability.otlp_headers.clear",
        "mutation",
        "The OTLP trace collector's auth headers were cleared from the vault.",
    ),
    "observability.otlp_headers.read": AuditEvent(
        "observability.otlp_headers.read",
        "read",
        "The OTLP trace collector's auth headers' presence was read (never a value).",
    ),
    "observability.otlp_test": AuditEvent(
        "observability.otlp_test",
        "mutation",
        "An admin sent one synthetic span to the configured OTLP trace collector (an outbound request).",
    ),
    "observability.otlp_status.read": AuditEvent(
        "observability.otlp_status.read",
        "read",
        "An admin read the OTLP trace export status (collector host, header presence, content-export policy).",
    ),
    "chat.runtime_handoff": AuditEvent(
        "chat.runtime_handoff",
        "system",
        "A conversation last run by the other chat runtime continued on the instance's current one after a provider switch.",
    ),
    "kai.e2b_key.set": AuditEvent(
        "kai.e2b_key.set",
        "mutation",
        "The Kai agent engine's E2B API key was set/rotated in the vault.",
    ),
    "kai.e2b_key.clear": AuditEvent(
        "kai.e2b_key.clear",
        "mutation",
        "The Kai agent engine's E2B API key was cleared from the vault.",
    ),
    "kai.e2b_key.read": AuditEvent(
        "kai.e2b_key.read",
        "read",
        "The Kai agent engine's E2B API key presence was read (never a value).",
    ),
    "group_source.read": AuditEvent("group_source.read", "read", "An admin read a group source's settings and health."),
    "directory.import_plan": AuditEvent(
        "directory.import_plan",
        "mutation",
        "An import of one directory source was planned; nothing was written to the directory.",
    ),
    "directory.import_apply": AuditEvent(
        "directory.import_apply", "mutation", "An import plan was applied to one directory source."
    ),
    "directory.import_refuse": AuditEvent(
        "directory.import_refuse", "mutation", "An import was refused because a guard tripped and was not accepted."
    ),
    "directory.import_revert": AuditEvent(
        "directory.import_revert", "mutation", "A plan to undo an applied import of one directory source was made."
    ),
    "directory.import_history_read": AuditEvent(
        "directory.import_history_read", "read", "An admin read the import history or one import plan of a source."
    ),
    "directory.source_remove": AuditEvent(
        "directory.source_remove", "mutation", "An admin removed an imported source and the people it held."
    ),
    "directory.sources_read": AuditEvent("directory.sources_read", "read", "An admin read the directory's sources."),
    "directory.person_set": AuditEvent(
        "directory.person_set", "mutation", "An admin set fields of one person in the directory as admin edits."
    ),
    "directory.edit_release": AuditEvent(
        "directory.edit_release", "mutation", "An admin released one admin edit of a person in the directory."
    ),
    "directory.source_rank": AuditEvent(
        "directory.source_rank", "mutation", "An admin moved an imported source in the source order."
    ),
    "directory.source_settings": AuditEvent(
        "directory.source_settings",
        "mutation",
        "An admin changed an imported source's column map, stale limit or mass-removal limit.",
    ),
    "directory.main_source_read": AuditEvent(
        "directory.main_source_read",
        "read",
        "An admin read the directory's main source and the sources that can be it.",
    ),
    "directory.main_source_preview": AuditEvent(
        "directory.main_source_preview", "read", "An admin previewed what a main source would change in the directory."
    ),
    "unit_group.created": AuditEvent(
        "unit_group.created", "mutation", "An admin created an access group that follows a unit of the directory."
    ),
    "unit_group.repointed": AuditEvent(
        "unit_group.repointed", "mutation", "An admin pointed a unit group at another unit of the directory."
    ),
    "unit_group.previewed": AuditEvent(
        "unit_group.previewed", "read", "An admin previewed who a unit group for a unit of the directory would hold."
    ),
    "directory.main_source_set": AuditEvent(
        "directory.main_source_set", "mutation", "An admin changed the directory's main source."
    ),
    "directory.source_held_empty": AuditEvent(
        "directory.source_held_empty",
        "mutation",
        "An admin changed the fields a source holds even when it sends them empty.",
    ),
    "directory.review_include": AuditEvent(
        "directory.review_include",
        "mutation",
        "An admin added a person only an identity provider lists, or took it back; or a source started listing such a person and released the admin's hold.",
    ),
    "directory.review_ignore": AuditEvent(
        "directory.review_ignore",
        "mutation",
        "An admin ignored a person only an identity provider lists, or took it back.",
    ),
    "directory.review_left": AuditEvent(
        "directory.review_left",
        "mutation",
        "An admin marked a person they keep in the directory as having left, or took it back.",
    ),
    "directory.only_in_provider_read": AuditEvent(
        "directory.only_in_provider_read", "read", "An admin read the people only an identity provider lists."
    ),
    "directory.provider_notices_read": AuditEvent(
        "directory.provider_notices_read",
        "read",
        "An admin read the people an identity provider reports as having left.",
    ),
    "directory.differences_read": AuditEvent(
        "directory.differences_read", "read", "An admin read the admin edits that differ from the sources."
    ),
    "directory.person_read": AuditEvent(
        "directory.person_read", "read", "Someone read a person's place in the directory."
    ),
    "directory.unit_read": AuditEvent("directory.unit_read", "read", "Someone read a unit of the directory."),
    "directory.sync_apply": AuditEvent(
        "directory.sync_apply",
        "mutation",
        "Directory sync changed a person's unit, manager or title from their identity provider.",
    ),
    "directory.sweep": AuditEvent(
        "directory.sweep",
        "mutation",
        "A scheduled or manual directory sweep read one identity provider and updated the directory.",
    ),
    "directory.permission_missing": AuditEvent(
        "directory.permission_missing",
        "system",
        "An identity provider refused the permission directory sync reads people with; recorded once until a good "
        "read. `replaces` names an earlier missing permission it took the place of without proof that one was granted.",
    ),
    "directory.permission_granted": AuditEvent(
        "directory.permission_granted",
        "system",
        "A read of people from an identity provider succeeded again after a missing permission, or a later "
        "refusal proved the permission granted.",
    ),
    "directory.link": AuditEvent(
        "directory.link",
        "mutation",
        "An admin linked an account or a provider record to a person in the directory.",
    ),
    "directory.unlink": AuditEvent(
        "directory.unlink",
        "mutation",
        "An admin undid the link of an account or a provider record to a person in the directory.",
    ),
    "directory.alias": AuditEvent(
        "directory.alias", "mutation", "An admin added or removed an alias address of a person in the directory."
    ),
    "directory.person_record_read": AuditEvent(
        "directory.person_record_read", "read", "An admin read one person's directory record, aliases and links."
    ),
    "directory.unmatched_read": AuditEvent(
        "directory.unmatched_read", "read", "An admin read the provider records waiting for a decision."
    ),
    "directory.departed_read": AuditEvent(
        "directory.departed_read", "read", "An admin read the people the identity providers report as having left."
    ),
    "directory.departure": AuditEvent(
        "directory.departure", "mutation", "A person was marked as having left because their identity provider says so."
    ),
    "directory.source_add": AuditEvent(
        "directory.source_add", "mutation", "An admin added a SCIM source to the directory."
    ),
    "directory.scim_write": AuditEvent(
        "directory.scim_write", "mutation", "An identity provider changed the directory through SCIM."
    ),
    "directory.scim_token_issue": AuditEvent(
        "directory.scim_token_issue", "mutation", "An admin issued a SCIM bearer token for a source."
    ),
    "directory.absences_import": AuditEvent(
        "directory.absences_import",
        "mutation",
        "An admin or a scheduled job replaced the absences one source holds, in a range or for the whole source, or counted what that would change.",
    ),
    "directory.sync_status_read": AuditEvent(
        "directory.sync_status_read", "read", "An admin read the state of directory sync per identity provider."
    ),
    "directory.sync_run": AuditEvent(
        "directory.sync_run",
        "mutation",
        "An admin ran directory sync now for one identity provider or all of them.",
    ),
    "directory.people_read": AuditEvent(
        "directory.people_read", "read", "Someone searched the People section for colleagues and agents."
    ),
    "directory.units_read": AuditEvent("directory.units_read", "read", "Someone read the tree of units."),
    "directory.reporting_lines_read": AuditEvent(
        "directory.reporting_lines_read", "read", "Someone read a part of the reporting lines tree."
    ),
    "directory.groups_read": AuditEvent(
        "directory.groups_read", "read", "Someone listed the groups the People section shows."
    ),
    "directory.group_read": AuditEvent(
        "directory.group_read", "read", "Someone read a group and its members in the People section."
    ),
    "directory.route_read": AuditEvent("directory.route_read", "read", "Someone asked who handles a topic."),
    "directory.resolve_read": AuditEvent("directory.resolve_read", "read", "Someone asked who holds a role."),
    "directory.changes_read": AuditEvent(
        "directory.changes_read", "read", "Someone read what changed in the directory."
    ),
    "directory.job_description_read": AuditEvent(
        "directory.job_description_read", "read", "Someone read their own Job Description."
    ),
    "directory.job_description_update": AuditEvent(
        "directory.job_description_update", "mutation", "Someone replaced their own Job Description."
    ),
    "directory.correction_report": AuditEvent(
        "directory.correction_report", "mutation", "A person reported that the directory has someone's place wrong."
    ),
    "directory.correction_confirm": AuditEvent(
        "directory.correction_confirm",
        "mutation",
        "A manager confirmed a correction report about someone on their team.",
    ),
    "directory.correction_decide": AuditEvent(
        "directory.correction_decide", "mutation", "An admin applied or declined a directory correction report."
    ),
    "directory.corrections_read": AuditEvent(
        "directory.corrections_read", "read", "An admin read the directory correction reports."
    ),
    "directory.orphans_read": AuditEvent(
        "directory.orphans_read", "read", "An admin read the agents whose owner was deactivated."
    ),
    "group_source.config_update": AuditEvent(
        "group_source.config_update", "mutation", "A group source's settings were changed."
    ),
    "group_source.key_rotate": AuditEvent(
        "group_source.key_rotate", "mutation", "A group source's signing key was generated or rotated."
    ),
    "group_source.test": AuditEvent("group_source.test", "read", "An admin tested a group source's connection."),
    "group_source.state_change": AuditEvent(
        "group_source.state_change", "mutation", "A group source was turned on or off."
    ),
    "group_source.enable": AuditEvent("group_source.enable", "mutation", "A group source was turned on."),
    "group_source.disable": AuditEvent(
        "group_source.disable", "mutation", "A group source was turned off and its memberships removed."
    ),
    "group_source.secret_set": AuditEvent(
        "group_source.secret_set", "mutation", "A group source's client secret was stored or rotated."
    ),
    "group_source.secret_clear": AuditEvent(
        "group_source.secret_clear", "mutation", "A group source's client secret was removed."
    ),
    "group_source.bindings_read": AuditEvent(
        "group_source.bindings_read", "read", "An admin listed accounts bound to a group source."
    ),
    "group_source.binding_unlink": AuditEvent(
        "group_source.binding_unlink", "mutation", "An account's binding to a group source was removed."
    ),
    "super_admin.added": AuditEvent("super_admin.added", "mutation", "A super admin made an account a super admin."),
    "super_admin.removed": AuditEvent(
        "super_admin.removed", "mutation", "A super admin took the super admin role away from an account."
    ),
    "telemetry.ingest_status.read": AuditEvent(
        "telemetry.ingest_status.read", "read", "An admin read the session telemetry ingest status."
    ),
    "telemetry.required.read": AuditEvent(
        "telemetry.required.read", "read", "An admin listed the members of the groups that must send session telemetry."
    ),
    "telemetry.identities.read": AuditEvent(
        "telemetry.identities.read", "read", "An admin listed client identities seen by session telemetry."
    ),
    "telemetry.quiet.read": AuditEvent(
        "telemetry.quiet.read", "read", "An admin listed the people whose session telemetry went quiet."
    ),
    "telemetry.health.read": AuditEvent(
        "telemetry.health.read",
        "read",
        "An admin read the session telemetry health: refused requests, headroom, report freshness and coverage.",
    ),
    "telemetry.worker_load.read": AuditEvent(
        "telemetry.worker_load.read",
        "read",
        "An admin read the API worker load: CPU and wall time per route, event-loop lag and database pool waits.",
    ),
    "telemetry.identity.assign": AuditEvent(
        "telemetry.identity.assign", "mutation", "An admin assigned a client identity to an account."
    ),
    "telemetry.identity.unassign": AuditEvent(
        "telemetry.identity.unassign", "mutation", "An admin removed a client identity's assignment."
    ),
    "telemetry.identity.claims_read": AuditEvent(
        "telemetry.identity.claims_read",
        "read",
        "An admin read what a client identity's stored telemetry batches said about who sent them.",
    ),
    "product_events.flush": AuditEvent(
        "product_events.flush",
        "system",
        "A batch of product events was delivered to, or dropped by, the configured receiver (counts only).",
    ),
    "product_events.rejected": AuditEvent(
        "product_events.rejected",
        "system",
        "The receiver answered a product-event batch with a client error and the batch was dropped.",
    ),
    "product_events.dropped": AuditEvent(
        "product_events.dropped",
        "system",
        "Unsent product events older than the retention window were deleted before delivery (count only).",
    ),
    "product_events.test": AuditEvent(
        "product_events.test",
        "mutation",
        "An admin sent one synthetic product event to the configured receiver (an outbound request).",
    ),
    "product_events.export": AuditEvent(
        "product_events.export",
        "read",
        "An admin exported product events, which describe other users' activity, for a time window.",
    ),
    "product_events.backfill": AuditEvent(
        "product_events.backfill",
        "mutation",
        "An admin queued a backfill that rebuilds product events from existing history for a time window.",
    ),
    "product_events.status.read": AuditEvent(
        "product_events.status.read",
        "read",
        "An admin read the product-event delivery status (backlog, last success/error, paused).",
    ),
    "product_events.auth_header.read": AuditEvent(
        "product_events.auth_header.read",
        "read",
        "The product-event receiver's auth header presence was read (never a value).",
    ),
    "product_events.auth_header.set": AuditEvent(
        "product_events.auth_header.set",
        "mutation",
        "The product-event receiver's auth header was set/rotated in the vault.",
    ),
    "product_events.auth_header.clear": AuditEvent(
        "product_events.auth_header.clear",
        "mutation",
        "The product-event receiver's auth header was cleared from the vault.",
    ),
    "product_events.endpoint_secret.read": AuditEvent(
        "product_events.endpoint_secret.read",
        "read",
        "The product-event receiver's URL secret presence was read (never a value).",
    ),
    "product_events.endpoint_secret.set": AuditEvent(
        "product_events.endpoint_secret.set",
        "mutation",
        "The product-event receiver's URL secret was set/rotated in the vault.",
    ),
    "product_events.endpoint_secret.clear": AuditEvent(
        "product_events.endpoint_secret.clear",
        "mutation",
        "The product-event receiver's URL secret was cleared from the vault.",
    ),
    "product_events.client_record": AuditEvent(
        "product_events.client_record",
        "mutation",
        "The local MCP bridge reported one tool call it served, recorded as a product event.",
    ),
    "ops_export.run": AuditEvent(
        "ops_export.run",
        "system",
        "An ops export run pushed the operating aggregates to the configured Storage destination (counts only).",
    ),
    "ops_export.run_requested": AuditEvent(
        "ops_export.run_requested",
        "mutation",
        "An admin queued an ops export run ahead of its schedule, optionally widening the re-sent window.",
    ),
    "ops_export.setup": AuditEvent(
        "ops_export.setup",
        "mutation",
        "An admin configured the ops export destination and Storage token by hand.",
    ),
    "ops_export.provisioned": AuditEvent(
        "ops_export.provisioned",
        "mutation",
        "The operator's provisioning call configured the ops export destination and Storage token.",
    ),
    "llm.provisioned": AuditEvent(
        "llm.provisioned",
        "mutation",
        "The operator's provisioning call pointed chat and the main AI provider at a Vertex project.",
    ),
    "ops_export.status.read": AuditEvent(
        "ops_export.status.read",
        "read",
        "An admin read the ops export status (last run, failure streak, per-table outcome).",
    ),
    "ops_export.token.read": AuditEvent(
        "ops_export.token.read",
        "read",
        "The ops export Storage token presence was read (never a value).",
    ),
    "ops_export.token.set": AuditEvent(
        "ops_export.token.set",
        "mutation",
        "The ops export Storage token was set/rotated in the vault.",
    ),
    "instance_mirror.export": AuditEvent(
        "instance_mirror.export",
        "read",
        "A target instance's mirror read one page of this instance's sessions and Brain knowledge "
        "(entity, page kind and row count only).",
    ),
    "instance_mirror.status.read": AuditEvent(
        "instance_mirror.status.read",
        "read",
        "An admin read the instance mirror status (copies per kind, cursors, last runs).",
    ),
    "instance_mirror.run_requested": AuditEvent(
        "instance_mirror.run_requested",
        "mutation",
        "An admin queued an instance mirror sync ahead of its schedule, optionally with a reconcile.",
    ),
    "instance_mirror.reset": AuditEvent(
        "instance_mirror.reset",
        "mutation",
        "An admin deleted every copy the instance mirror made and queued a full copy again.",
    ),
    "instance_mirror.sample.release": AuditEvent(
        "instance_mirror.sample.release",
        "mutation",
        "An admin released copied sessions from the mirror's cost gate for a deliberate paid re-run.",
    ),
    "instance_mirror.sample.clear": AuditEvent(
        "instance_mirror.sample.clear",
        "mutation",
        "An admin put every released copy back behind the mirror's cost gate.",
    ),
    "instance_mirror.token.read": AuditEvent(
        "instance_mirror.token.read",
        "read",
        "The instance mirror source token presence was read (never a value).",
    ),
    "instance_mirror.token.set": AuditEvent(
        "instance_mirror.token.set",
        "mutation",
        "The instance mirror source token was set or rotated in the vault.",
    ),
    "instance_mirror.token.clear": AuditEvent(
        "instance_mirror.token.clear",
        "mutation",
        "The instance mirror source token was cleared from the vault.",
    ),
    "ops_export.token.clear": AuditEvent(
        "ops_export.token.clear",
        "mutation",
        "The ops export Storage token was cleared from the vault and the export switched off.",
    ),
    "agent.builder.proposal_decided": AuditEvent(
        "agent.builder.proposal_decided",
        "mutation",
        "A person approved an agent-builder proposal, applying its changes to the agent profile.",
    ),
    "view_as.read": AuditEvent(
        "view_as.read",
        "read",
        "An admin viewing Agnes as another person read that person's own records "
        "(params.viewed_as names them); one row per resource per five minutes.",
    ),
    "usage.events_query": AuditEvent(
        "usage.events_query",
        "read",
        "An admin queried telemetry events, which name the person, session and tool behind each event "
        "(params.username names the person filtered on).",
    ),
    "usage.kpis": AuditEvent(
        "usage.kpis",
        "read",
        "An admin read one person's telemetry headline numbers and spend (params.username names them).",
    ),
    "usage.facets": AuditEvent(
        "usage.facets",
        "read",
        "An admin read the telemetry filter values, which list the people active in the window "
        "with their event counts.",
    ),
    "admin.sessions_facets": AuditEvent(
        "admin.sessions_facets",
        "read",
        "An admin read the session browser's filter values, which list the people with sessions "
        "in the window and their session counts.",
    ),
    "admin.sessions_kpis": AuditEvent(
        "admin.sessions_kpis",
        "read",
        "An admin read one person's session headline numbers, tokens and cost (params.username names them).",
    ),
    "session_analysis.topic_view": AuditEvent(
        "session_analysis.topic_view",
        "read",
        "An admin opened one conversation topic: other people's conversations with their task summaries and verdicts.",
    ),
    "adoption.home": AuditEvent(
        "adoption.home",
        "read",
        "An admin read how people use Home: who opened it, on how many days and what they opened from it.",
    ),
    "adoption.top_users": AuditEvent(
        "adoption.top_users",
        "read",
        "An admin read the adoption ranking of people, with each person's activity and spend.",
    ),
    "adoption.user_detail": AuditEvent(
        "adoption.user_detail",
        "read",
        "An admin read one person's adoption detail (daily trend, skills or tools they used).",
    ),
    "adoption.usage_report": AuditEvent(
        "adoption.usage_report",
        "read",
        "An admin read every person's tokens, prompts, sessions and cost for a date range "
        "(params name the range and grouping).",
    ),
    "identity.protected": AuditEvent(
        "identity.protected",
        "mutation",
        "Retired, no live writer: an operator on the host marked an account as a protected identity.",
    ),
    "identity.released": AuditEvent(
        "identity.released",
        "mutation",
        "Retired, no live writer: an operator on the host cleared the protected-identity mark from an account.",
    ),
    "identity.protected_refused": AuditEvent(
        "identity.protected_refused",
        "auth",
        "Retired, no live writer: a change to a protected identity was refused.",
    ),
    "user.service_account_update": AuditEvent(
        "user.service_account_update",
        "mutation",
        "An admin changed a service account: its purpose, its owner group or whether it is active.",
    ),
    "user.service_account_read": AuditEvent(
        "user.service_account_read",
        "read",
        "An admin read one service account's detail: its owner group, groups, rights and tokens.",
    ),
    "help_record.record": AuditEvent(
        "help_record.record", "mutation", "An agent recorded that it helped the person it runs for."
    ),
    "help_record.decide": AuditEvent(
        "help_record.decide", "mutation", "A party to a Help Record confirmed, declined or hid it."
    ),
    "help_record.list_read": AuditEvent(
        "help_record.list_read", "read", "Someone read the Help Records they are a party to."
    ),
    "capability.list_read": AuditEvent(
        "capability.list_read", "read", "Someone searched the Capabilities of people and agents they may see."
    ),
    "capability.mine_read": AuditEvent(
        "capability.mine_read", "read", "Someone read their own and their agents' Capabilities."
    ),
    "capability.declare": AuditEvent(
        "capability.declare", "mutation", "A person declared a Capability for themself or one of their agents."
    ),
    "capability.update": AuditEvent(
        "capability.update", "mutation", "A holder edited a Capability or accepted a proposed one."
    ),
    "capability.retire": AuditEvent(
        "capability.retire", "mutation", "A holder retired a Capability or dismissed a proposed one."
    ),
    "capability_evidence.read": AuditEvent(
        "capability_evidence.read", "read", "Someone read a piece of work done for them that Agnes asks them about."
    ),
    "capability_evidence.confirm": AuditEvent(
        "capability_evidence.confirm",
        "mutation",
        "Someone confirmed that a piece of work done for them helped, counting toward the holder's Capability.",
    ),
    "capability_evidence.decline": AuditEvent(
        "capability_evidence.decline",
        "mutation",
        "Someone said a piece of work done for them did not really help; it counts nothing and is not asked again.",
    ),
    "computer.create": AuditEvent("computer.create", "mutation", "A computer was created for a person."),
    "render.request": AuditEvent(
        "render.request",
        "mutation",
        "A person or agent queued a headless-browser render of a URL or an artifact version.",
    ),
    "render.evidence.read": AuditEvent(
        "render.evidence.read",
        "read",
        "The caller downloaded a screenshot from one of their own render jobs.",
    ),
    "computer.start": AuditEvent("computer.start", "mutation", "A computer was started."),
    "computer.hibernate": AuditEvent("computer.hibernate", "mutation", "A computer was hibernated."),
    "computer.reset": AuditEvent(
        "computer.reset", "mutation", "A computer was recreated from its current image, keeping its home."
    ),
    "computer.remove": AuditEvent("computer.remove", "mutation", "A computer and its home were removed."),
    "computer.assign": AuditEvent(
        "computer.assign", "mutation", "An agent was assigned to, or unassigned from, a computer."
    ),
    "computer.hold": AuditEvent(
        "computer.hold", "mutation", "The owner of a computer took control of its screen; its agents' browser waits."
    ),
    "computer.hand_back": AuditEvent(
        "computer.hand_back", "mutation", "The owner of a computer handed it back to its agents."
    ),
    "computer.hand_request": AuditEvent(
        "computer.hand_request", "mutation", "An agent asked the owner of its computer to take over."
    ),
    "computer.sites_update": AuditEvent(
        "computer.sites_update", "mutation", "The owner of a computer changed which sites its browser may open."
    ),
    "computer.login_add": AuditEvent(
        "computer.login_add", "mutation", "The owner of a computer saved a login for a site on it."
    ),
    "computer.login_remove": AuditEvent(
        "computer.login_remove", "mutation", "The owner of a computer removed a saved login from it."
    ),
    "computer.login_fill": AuditEvent(
        "computer.login_fill", "mutation", "An agent asked for a saved login to be filled in a computer's browser."
    ),
    "computer.login_use": AuditEvent(
        "computer.login_use",
        "mutation",
        "A computer's browser asked for a saved login to fill; recorded with the outcome, released or refused.",
    ),
    "computer.snapshot": AuditEvent("computer.snapshot", "mutation", "The owner of a computer took a snapshot of it."),
    "computer.snapshot_restore": AuditEvent(
        "computer.snapshot_restore", "mutation", "The owner of a computer restored a snapshot, leaving it asleep."
    ),
    "computer.teach_start": AuditEvent(
        "computer.teach_start", "mutation", "The owner of a computer started recording a task in its browser."
    ),
    "computer.teach_stop": AuditEvent(
        "computer.teach_stop", "mutation", "The owner of a computer saved a recorded task as a draft skill."
    ),
    "computer.teach_test": AuditEvent(
        "computer.teach_test", "mutation", "The owner of a computer ran a recorded task in its browser as a test."
    ),
    "computer.login_store_capture": AuditEvent(
        "computer.login_store_capture",
        "mutation",
        "The sites an owner signed in to on a computer were captured into its login store; counts only, no values.",
    ),
    "computer.login_store_clear": AuditEvent(
        "computer.login_store_clear", "mutation", "The owner of a computer cleared its login store."
    ),
    "computer.login_store_inject": AuditEvent(
        "computer.login_store_inject",
        "mutation",
        "An agent's browser profile in a computer was given the login store's cookies and local storage; counts only.",
    ),
    "computer.service_stop": AuditEvent(
        "computer.service_stop", "mutation", "A container inside a computer was stopped by its owner."
    ),
    "computer.admin_read": AuditEvent(
        "computer.admin_read", "read", "An admin read another person's computer or the list of every computer."
    ),
    "computer.fallback": AuditEvent(
        "computer.fallback",
        "mutation",
        "A conversation fell back to a temporary sandbox because the owner's computer was unavailable.",
    ),
    "computer.start_failed": AuditEvent(
        "computer.start_failed",
        "mutation",
        "A conversation's turn could not run because the owner's computer could not be used.",
    ),
    "user.lookup": AuditEvent(
        "user.lookup",
        "read",
        "A service account with the Find users right looked up user ids by id, email or linked identity.",
    ),
    "chat.tool_denied": AuditEvent(
        "chat.tool_denied",
        "system",
        "A Copilot conversation's pre-tool policy refused a tool call before it ran; the tool name and a "
        "reason class, never the arguments.",
    ),
    "admin.user_daily_budget_read": AuditEvent(
        "admin.user_daily_budget_read",
        "read",
        "An admin read one person's daily AI budget, today's top-up and what they spent today.",
    ),
    "user.daily_budget_topup.set": AuditEvent(
        "user.daily_budget_topup.set",
        "mutation",
        "An admin gave one person extra AI budget for the rest of the current UTC day.",
    ),
    "user.daily_budget_topup.remove": AuditEvent(
        "user.daily_budget_topup.remove",
        "mutation",
        "An admin removed the extra AI budget given to one person for the current UTC day.",
    ),
    "brain_score.request_refused": AuditEvent(
        "brain_score.request_refused",
        "system",
        "A Brain Score attempt asked for something that changes state or mints a credential, and was refused "
        "because an attempt is read-only.",
    ),
    "brain_score.authority_lost": AuditEvent(
        "brain_score.authority_lost",
        "auth",
        "A Brain Score attempt stopped acting as its person: the admin who started it is no longer an active "
        "admin allowed to view as that person, the person is gone or deactivated, the attempt's conversation "
        "is closed, or the credential no longer matches the attempt it was issued for.",
    ),
    "brain_score_set.create": AuditEvent(
        "brain_score_set.create",
        "mutation",
        "An admin created a Brain Score set.",
    ),
    "brain_score_set.update": AuditEvent(
        "brain_score_set.update",
        "mutation",
        "An admin renamed a Brain Score set.",
    ),
    "brain_score_set.archive": AuditEvent(
        "brain_score_set.archive",
        "mutation",
        "An admin archived a Brain Score set.",
    ),
    "brain_score_set.unarchive": AuditEvent(
        "brain_score_set.unarchive",
        "mutation",
        "An admin brought an archived Brain Score set back.",
    ),
    "brain_score_set.pin": AuditEvent(
        "brain_score_set.pin",
        "mutation",
        "An admin pinned a Brain Score set, so the Brain menu shows its score.",
    ),
    "brain_score_set.read": AuditEvent(
        "brain_score_set.read",
        "read",
        "An admin read a Brain Score set with the expected answers they may see.",
    ),
    "brain_score.people_search": AuditEvent(
        "brain_score.people_search",
        "read",
        "An admin searched the people they may view as, by name or email, to add one to a Brain Score set.",
    ),
    "brain_score_question.create": AuditEvent(
        "brain_score_question.create",
        "mutation",
        "An admin added a question with its expected answers to a Brain Score set.",
    ),
    "brain_score_question.update": AuditEvent(
        "brain_score_question.update",
        "mutation",
        "An admin changed a Brain Score question or its expected answers.",
    ),
    "brain_score_question.archive": AuditEvent(
        "brain_score_question.archive",
        "mutation",
        "An admin removed a question from a Brain Score set.",
    ),
    "brain_score_question.reorder": AuditEvent(
        "brain_score_question.reorder",
        "mutation",
        "An admin put the questions of a Brain Score set in a new order.",
    ),
    "brain_score_persona.add": AuditEvent(
        "brain_score_persona.add",
        "mutation",
        "An admin added a person whose access Brain Score runs use to a set.",
    ),
    "brain_score_persona.remove": AuditEvent(
        "brain_score_persona.remove",
        "mutation",
        "An admin removed a persona from a Brain Score set.",
    ),
    "artifact.data.viewer_refresh_timed": AuditEvent(
        "artifact.data.viewer_refresh_timed",
        "system",
        "Where the time of one per-reader live-data refresh went, written once when the run ends (params carry "
        "milliseconds per phase, counts, a mode, a status and a bounded error code, never SQL, rows or error text).",
    ),
    "brain_score.run.start": AuditEvent(
        "brain_score.run.start",
        "mutation",
        "An admin priced a Brain Score run, or confirmed it as a paid run.",
    ),
    "brain_score.run.cancel": AuditEvent(
        "brain_score.run.cancel",
        "mutation",
        "An admin cancelled a Brain Score run.",
    ),
    "brain_score.run.test_data_delete": AuditEvent(
        "brain_score.run.test_data_delete",
        "mutation",
        "An admin deleted the hidden test data a Brain Score run's story wrote.",
    ),
    "brain_score_story.set": AuditEvent(
        "brain_score_story.set",
        "mutation",
        "An admin set or replaced the story of a Brain Score set.",
    ),
    "brain_score_story.remove": AuditEvent(
        "brain_score_story.remove",
        "mutation",
        "An admin removed the story of a Brain Score set.",
    ),
    "brain_score.run.read": AuditEvent(
        "brain_score.run.read",
        "read",
        "An admin read a finished Brain Score run and its grid.",
    ),
    "brain_score.attempt.read": AuditEvent(
        "brain_score.attempt.read",
        "read",
        "An admin read one Brain Score answer, with its content when allowed to view as that person.",
    ),
    "brain_score.run.compare": AuditEvent(
        "brain_score.run.compare",
        "read",
        "An admin compared two Brain Score runs.",
    ),
    "brain_score.drift.decide": AuditEvent(
        "brain_score.drift.decide",
        "mutation",
        "An admin confirmed or rejected a changed Brain Score answer.",
    ),
    "brain_score.review.send": AuditEvent(
        "brain_score.review.send",
        "mutation",
        "An admin sent a Brain Score diagnosis to Brain review as an improvement proposal.",
    ),
}


# ---------------------------------------------------------------------------
# LEGACY_ALIASES — read-side only mapping from a retired action name to its
# current name. No writer in this codebase currently emits "co_session_fork"
# any more (Task 6 — F2d — renamed the one write site to "chat.copresence.
# invite" for naming symmetry with the sibling join/leave actions added in
# the same task); the "co_session_fork" key stays in CATALOG above, unrenamed
# and unremoved, so historical rows written under it remain a known action —
# this dict is what actually resolves them to their current name for
# read-side classification. `is_cataloged` does NOT consult this dict — an
# alias key is by definition a name nothing should still be emitting.
# ---------------------------------------------------------------------------
LEGACY_ALIASES: dict[str, str] = {
    "co_session_fork": "chat.copresence.invite",
    "facts.correction.delete": "graph.correction.delete",
    "facts.correction.upsert": "graph.correction.upsert",
    "facts.merge": "graph.merge",
    "facts.split": "graph.split",
    "facts.stats.rebuild": "graph.stats.rebuild",
    "facts.search": "graph.search",
    "facts.neighbors": "graph.neighbors",
    "facts.claims": "graph.claims",
    "facts.edges": "graph.edges",
    "facts.ingest": "graph.ingest",
}


# ---------------------------------------------------------------------------
# DYNAMIC_ACTION_PREFIXES — f-string writers whose suffix varies per call
# (e.g. `action=f"mcp_tool.{tool_name}"`). Exact list from the Task 1
# Interfaces contract; later tasks may rely on this exact tuple, so treat it
# as append-only from the end, never reorder or remove an existing prefix.
# ---------------------------------------------------------------------------
DYNAMIC_ACTION_PREFIXES: tuple[str, ...] = (
    "run_session_processor:",
    "corporate_memory.",
    "authoring_suggestion.",
    "agent.memory.",
    "store.",
    "mcp_source.",
    "mcp_tool.",
    "data_app.",
    "marketplace.",
    "user_group.",
    "resource_grant.",
    "recipe.",
    "data_package.",
    "memory_domain.",
    "knowledge_digest.",
    "user.",
    "initial_workspace.",
)


OWNER_ONLY_ACTIONS: frozenset[str] = frozenset({"memory.personal_capture", "standing_instruction.capture"})

OWNER_ONLY_TOOLS: frozenset[str] = frozenset({"remember_standing_instruction"})


def names_owner_only_tool(tool: object) -> bool:
    return str(tool or "").rsplit("__", 1)[-1] in OWNER_ONLY_TOOLS


def is_cataloged(action: str) -> bool:
    """True when *action* is a known, classified audit action.

    Either an exact key in :data:`CATALOG`, or it starts with one of
    :data:`DYNAMIC_ACTION_PREFIXES`. Legacy aliases are intentionally NOT
    consulted here — they are a read-side classification aid, not a
    write-side allowlist.
    """
    if action in CATALOG:
        return True
    return action.startswith(DYNAMIC_ACTION_PREFIXES)
