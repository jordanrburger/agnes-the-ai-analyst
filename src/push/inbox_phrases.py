from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Phrase:
    area: str
    subtitle: str


AGNES = "Agnes"
AGENTS = "Agents"
ARTIFACTS = "Artifacts"
WORKFLOWS = "Workflows"
CHANNELS = "Channels"
MEMORY = "Memory"
DECISIONS = "Decisions"
ISSUES = "Issue reports"
ADMIN = "Admin"
DATA_APPS = "Data apps"
KNOWLEDGE = "Knowledge"
DIRECTORY = "Directory"
LIBRARY = "Library"
MONITORING = "Monitoring"
CONNECTIONS = "Connections"
WALLET = "Agent Wallet"
METRICS = "Metrics"

GENERIC = Phrase(AGNES, "New notification")
WALLET_PHRASE = Phrase(WALLET, "Wallet notice")
WALLET_PREFIXES = ("access.", "purchase.", "wallet.", "allowance.", "merchant.")
NEEDS_YOU_BODY = "Open Agnes to see what is waiting for you."
UPDATE_BODY = "Open Agnes to read it."

PHRASES: dict[str, Phrase] = {
    "artifact_access_request": Phrase(ARTIFACTS, "Someone asks for access"),
    "artifact_access_request_declined": Phrase(ARTIFACTS, "Your access request was answered"),
    "artifact_ownership_offer": Phrase(ARTIFACTS, "Someone offers you an artifact"),
    "artifact_ownership_answered": Phrase(ARTIFACTS, "Your ownership offer was answered"),
    "connection_access_request": Phrase(CONNECTIONS, "Someone asks for access"),
    "connection_access_decision": Phrase(CONNECTIONS, "Your access request was answered"),
    "artifact_share": Phrase(ARTIFACTS, "Shared with you"),
    "artifact_mention": Phrase(ARTIFACTS, "You were mentioned"),
    "channel_mention": Phrase(CHANNELS, "You were mentioned"),
    "collaborative_session_invitation": Phrase(CHANNELS, "You were invited to a session"),
    "collaborative_session_message": Phrase(CHANNELS, "New message in a session"),
    "collaborative_session_question": Phrase(CHANNELS, "A session needs your answer"),
    "artifact_watch": Phrase(ARTIFACTS, "Something you watch changed"),
    "personal_agent_message": Phrase(AGENTS, "Artifact updates wrote to you"),
    "personal_agent_budget": Phrase(AGENTS, "Artifact updates ran out of budget"),
    "report_action_outcome": Phrase(ARTIFACTS, "A report action finished"),
    "artifact_row_cap": Phrase(ARTIFACTS, "A query is over its row cap"),
    "artifact_expiry": Phrase(ARTIFACTS, "Expires soon"),
    "artifact_access_end": Phrase(ARTIFACTS, "Access ends soon"),
    "artifact_data_approval": Phrase(ARTIFACTS, "You can now see the numbers"),
    "artifact_data_approval_revoked": Phrase(ARTIFACTS, "Someone no longer sees the numbers"),
    "artifact_public_link_admin_off": Phrase(ARTIFACTS, "A public link was turned off"),
    "artifact_code_review": Phrase(ARTIFACTS, "Needs a review"),
    "workflow_task": Phrase(WORKFLOWS, "Needs your answer"),
    "workflow_message": Phrase(WORKFLOWS, "A message for you"),
    "workflow_task_escalated": Phrase(WORKFLOWS, "Your question was escalated"),
    "workflow_task_not_escalated": Phrase(WORKFLOWS, "A question could not be escalated"),
    "workflow_approval": Phrase(WORKFLOWS, "Needs your approval"),
    "workflow_approval_denied": Phrase(WORKFLOWS, "An approval was denied"),
    "workflow_consent_request": Phrase(WORKFLOWS, "Asks for your consent"),
    "workflow_consent": Phrase(WORKFLOWS, "A consent changed"),
    "workflow_agent_borrowed": Phrase(WORKFLOWS, "Your agent was lent"),
    "workflow_agent_loan_ended": Phrase(WORKFLOWS, "An agent loan ended"),
    "workflow_deputy_action": Phrase(WORKFLOWS, "A deputy acted"),
    "workflow_deputy_named": Phrase(WORKFLOWS, "You are a deputy"),
    "workflow_handover": Phrase(WORKFLOWS, "A workflow was handed over"),
    "workflow_watch": Phrase(WORKFLOWS, "A workflow needs attention"),
    "agent_schedule_attention": Phrase(AGENTS, "A schedule needs attention"),
    "agent_task_failed": Phrase(AGENTS, "A task could not be finished"),
    "agent_question": Phrase(AGENTS, "Needs your answer"),
    "agent_question_expired": Phrase(AGENTS, "A question expired"),
    "agent_question_late_answer": Phrase(AGENTS, "A late answer arrived"),
    "agent_share_decision": Phrase(AGENTS, "Your sharing request was answered"),
    "agent_share_declined": Phrase(AGENTS, "Your sharing request was declined"),
    "agent_share_changed": Phrase(AGENTS, "Sharing changed"),
    "agent_transferred": Phrase(AGENTS, "You own a new agent"),
    "agent_shared_with_you": Phrase(AGENTS, "Shared with you"),
    "agent_post": Phrase(AGENTS, "New message"),
    "computer_hand_request": Phrase(AGENTS, "Needs you to take over its computer"),
    "store_verification": Phrase(LIBRARY, "Verification changed"),
    "store_submission": Phrase(LIBRARY, "Your submission was reviewed"),
    "template_share_decision": Phrase(LIBRARY, "Your sharing request was answered"),
    "template_share_declined": Phrase(LIBRARY, "Your sharing request was declined"),
    "template_shared_with_you": Phrase(LIBRARY, "Shared with you"),
    "corporate_memory_pending": Phrase(MEMORY, "Items wait for review"),
    "memory_auto_default": Phrase(MEMORY, "Your setting changed"),
    "memory_capture": Phrase(MEMORY, "New notes were kept"),
    "memory_sensitive_archive": Phrase(MEMORY, "Notes were archived"),
    "memory_curator": Phrase(MEMORY, "Items wait for review"),
    "memory_question_ask": Phrase(MEMORY, "Needs your answer"),
    "memory_owner_digest": Phrase(MEMORY, "New digest"),
    "memory_curator_role": Phrase(MEMORY, "Your group curates an area"),
    "open_question_resolved": Phrase(MEMORY, "Your question was answered"),
    "decision_offer_asked": Phrase(MEMORY, "A colleague asks you to decide"),
    "decision_offer_answered": Phrase(MEMORY, "Your colleague answered"),
    "decision_offer_disagreed": Phrase(MEMORY, "People disagree"),
    "decision_offer_fact_check": Phrase(MEMORY, "A fact needs checking"),
    "issue_support_reply": Phrase(ISSUES, "New reply"),
    "issue_participant": Phrase(ISSUES, "New activity"),
    "issue_awaiting_reply": Phrase(ISSUES, "Waits for your reply"),
    "issue_responder": Phrase(ISSUES, "Waits for your group"),
    "issue_responder_reply": Phrase(ISSUES, "New reply for your group"),
    "issue_connector_paused": Phrase(ADMIN, "A connector is paused"),
    "certification_request_resolved": Phrase(KNOWLEDGE, "A certification request was answered"),
    "certified_query_check": Phrase(KNOWLEDGE, "A certified query needs attention"),
    "certified_query_recertified": Phrase(KNOWLEDGE, "A certified query was certified again"),
    "data_request_resolved": Phrase(KNOWLEDGE, "A data request was answered"),
    "folder_reindex": Phrase(KNOWLEDGE, "A folder was reindexed"),
    "knowledge_report": Phrase(KNOWLEDGE, "Someone reported a problem"),
    "knowledge_report_resolved": Phrase(KNOWLEDGE, "Your report was answered"),
    "semantic_sync_prune_skipped": Phrase(ADMIN, "A sync needs a decision"),
    "admin_queue": Phrase(ADMIN, "Items wait for you"),
    "admin_change_request": Phrase(ADMIN, "Your chat asks for an admin change"),
    "admin_changes_made": Phrase(ADMIN, "Your chat made admin changes"),
    "sharepoint_crawl_overdue": Phrase(ADMIN, "A crawl is overdue"),
    "service_account_token_expiry": Phrase(ADMIN, "A token expires soon"),
    "service_problem": Phrase(ADMIN, "A service has a problem"),
    "telemetry_identities_unowned": Phrase(ADMIN, "Telemetry needs an owner"),
    "disk_guard_waiting": Phrase(ADMIN, "Disk space is low"),
    "data_app_transferred": Phrase(DATA_APPS, "You own a new app"),
    "data_app_transferred_away": Phrase(DATA_APPS, "An app has a new owner"),
    "data_app_alert": Phrase(DATA_APPS, "An app needs attention"),
    "app_notice": Phrase(DATA_APPS, "An app has news"),
    "app_notice_needs_you": Phrase(DATA_APPS, "An app needs you"),
    "agent_flag": Phrase(AGENTS, "An agent flagged something for you"),
    "data_app_autoscaling": Phrase(DATA_APPS, "An app was scaled"),
    "decision_confirmation_requested": Phrase(DECISIONS, "Needs your confirmation"),
    "decision_rejected": Phrase(DECISIONS, "A decision was rejected"),
    "decision_retired": Phrase(DECISIONS, "A decision was retired"),
    "decision_linked": Phrase(DECISIONS, "A decision was linked"),
    "decision_request_routed": Phrase(DECISIONS, "Waits for your decision"),
    "decision_request_draft": Phrase(DECISIONS, "A draft waits for you"),
    "decision_request_resolved": Phrase(DECISIONS, "A request was decided"),
    "metric_owner": Phrase(METRICS, "Items wait for you"),
    "help_record": Phrase(AGNES, "Did an agent help you?"),
    "capability_evidence": Phrase(AGNES, "Did someone's work help you?"),
    "capability_proposal": Phrase(AGNES, "A Capability was proposed"),
    "directory_correction_decided": Phrase(DIRECTORY, "Your correction was answered"),
    "directory_correction_confirm": Phrase(DIRECTORY, "Needs your confirmation"),
    "monitoring_finding": Phrase(MONITORING, "A number needs attention"),
    "chat_approval": Phrase(AGNES, "Needs your approval"),
    "chat_question": Phrase(AGNES, "Needs your answer"),
}


def phrase_for(kind: str) -> Phrase:
    known = PHRASES.get(kind)
    if known is not None:
        return known
    return WALLET_PHRASE if kind.startswith(WALLET_PREFIXES) else GENERIC
