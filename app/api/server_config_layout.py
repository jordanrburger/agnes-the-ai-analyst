from __future__ import annotations

import re
from typing import TypedDict

from app.instance_config import with_brand
from app.switches import switch_value
from src.ingest.document_source_config import REVIEWED_MANIFESTS_HELP


class _Field(TypedDict, total=False):
    label: str
    area: str
    group: str
    tier: str
    unit: str
    display_scale: int
    help: str
    hidden: str
    essential: int
    control: str
    option_labels: dict[str, list[str]]


class _Area(TypedDict):
    id: str
    name: str
    about: str
    operator: bool


class _Card(TypedDict):
    card_id: str
    title: str
    area: str
    group: str
    items: list[str]


AREAS: list[_Area] = [
    {
        "id": "access",
        "name": "Sign-in & access",
        "about": "Who can get into {brand}, how they sign in, and what they're allowed to see.",
        "operator": False,
    },
    {
        "id": "ai",
        "name": "AI",
        "about": "Which AI company powers {brand}, which model it uses, and the key that pays for it.",
        "operator": False,
    },
    {"id": "chat", "name": "Chat", "about": "The chat people use to ask questions about your data.", "operator": False},
    {
        "id": "computers",
        "name": "Computers",
        "about": "A machine of its own for each agent, with files, a browser and Docker, that keeps what the agent left on it.",
        "operator": False,
    },
    {
        "id": "costs",
        "name": "Costs & limits",
        "about": "Caps that stop one person or one query from spending too much.",
        "operator": False,
    },
    {
        "id": "data",
        "name": "Data sources",
        "about": "Where {brand} reads your data from, like Keboola or BigQuery.",
        "operator": False,
    },
    {
        "id": "knowledge",
        "name": "Knowledge & memory",
        "about": "What {brand} learns from conversations and documents, and how that knowledge is approved and shared.",
        "operator": False,
    },
    {
        "id": "integrations",
        "name": "Integrations",
        "about": "Other tools {brand} connects to: Slack, Jira, email and more.",
        "operator": False,
    },
    {
        "id": "privacy",
        "name": "Privacy & data kept",
        "about": "How long {brand} keeps session transcripts and backups, and how it protects document permissions.",
        "operator": False,
    },
    {
        "id": "look",
        "name": "Look & feel",
        "about": "Your company name, logo, colours and which optional pages people see.",
        "operator": False,
    },
    {
        "id": "server",
        "name": "Server & operations",
        "about": "Technical settings for whoever runs the server: address, storage, monitoring, restarts.",
        "operator": True,
    },
]

CARDS: list[_Card] = [
    {
        "card_id": "cfg-s-data_source",
        "title": "Data source",
        "area": "data",
        "group": "BigQuery",
        "items": ["Test BigQuery connection"],
    },
    {
        "card_id": "cfg-s-data_source",
        "title": "Data source",
        "area": "data",
        "group": "Keboola",
        "items": ["Test Keboola connection"],
    },
    {
        "card_id": "cfg-s-data_source",
        "title": "Data source",
        "area": "data",
        "group": "Data source",
        "items": ["Instance secrets link"],
    },
    {
        "card_id": "cfg-s-artifacts",
        "title": "Artifacts: security check, expiry reminders & usage telemetry",
        "area": "integrations",
        "group": "Artifacts",
        "items": ["Test security check model"],
    },
    {
        "card_id": "chat-section",
        "title": "Cloud chat",
        "area": "chat",
        "group": "Chat",
        "items": ["Chat readiness", "Anthropic API key for chat", "Test chat keys"],
    },
    {
        "card_id": "slack-secrets-section",
        "title": "Slack bot secrets",
        "area": "integrations",
        "group": "Slack",
        "items": [
            "Slack app manifest",
            "Slack bot token",
            "Slack app token",
            "Slack signing secret",
            "Remove Slack secret",
        ],
    },
    {
        "card_id": "support-secrets-section",
        "title": "Support mirror secrets",
        "area": "integrations",
        "group": "Support",
        "items": ["Intake shared secret", "Push shared secret", "Remove support secret"],
    },
    {
        "card_id": "jira-secrets-section",
        "title": "Jira secrets",
        "area": "integrations",
        "group": "Jira",
        "items": ["Jira setting sources", "Jira API token", "Jira webhook secret", "Remove Jira secret"],
    },
    {
        "card_id": "artifacts-usage-telemetry-section",
        "title": "Usage telemetry: auth headers & status",
        "area": "integrations",
        "group": "Artifact usage telemetry",
        "items": [
            "Telemetry delivery status",
            "Usage collector auth headers",
            "Send test record",
            "Remove usage headers",
        ],
    },
    {
        "card_id": "artifacts-store-credentials-section",
        "title": "Object store credentials",
        "area": "server",
        "group": "Storage",
        "items": [
            "Object store status",
            "Object store access key ID",
            "Object store secret key",
            "Test store write access",
            "Remove store credentials",
        ],
    },
    {
        "card_id": "otlp-export-section",
        "title": "Trace export: headers, test & policy",
        "area": "server",
        "group": "Observability",
        "items": [
            "Trace collector status",
            "Trace content policy",
            "Trace collector auth headers",
            "Send test span",
            "Remove trace headers",
        ],
    },
    {
        "card_id": "sso-section",
        "title": "External SSO sign-in",
        "area": "access",
        "group": "External SSO",
        "items": [
            "Directory (tenant) ID",
            "Application (client) ID",
            "Sign-in button label",
            "SSO allowed email domains",
            "SSO client secret",
            "Offer SSO sign-in",
            "Test SSO configuration",
            "Delete SSO configuration",
        ],
    },
    {
        "card_id": "group-sources-section",
        "title": "Group sources",
        "area": "access",
        "group": "Group sync",
        "items": [
            "Okta domain",
            "Okta client ID",
            "Okta group name prefix",
            "Generate Okta signing key",
            "Test Okta connection",
            "Okta group sync on",
            "Identity conflicts",
        ],
    },
    {
        "card_id": "entra-group-source-section",
        "title": "Entra group sync",
        "area": "access",
        "group": "Group sync",
        "items": [
            "Entra tenant ID",
            "Entra client ID",
            "Entra group name prefix",
            "Entra client secret",
            "Test Entra connection",
            "Entra group sync on",
        ],
    },
    {
        "card_id": "google-group-source-section",
        "title": "Google group sync",
        "area": "access",
        "group": "Group sync",
        "items": [
            "Google Workspace admin address",
            "Google service account",
            "Google group name prefix",
            "Google admin group",
            "Google service-account key",
            "Test Google connection",
            "Google group sync on",
        ],
    },
    {
        "card_id": "artifact-summaries-section",
        "title": "Artifact summaries",
        "area": "integrations",
        "group": "Artifacts",
        "items": ["Write missing summaries automatically"],
    },
    {
        "card_id": "processes-section",
        "title": "Restart processes",
        "area": "server",
        "group": "Processes",
        "items": ["Running processes and restarts", "Worker lane to restart", "Restart a process"],
    },
    {
        "card_id": "iw-section",
        "title": "Initial Workspace Template",
        "area": "look",
        "group": "Not active",
        "items": ["Initial workspace moved"],
    },
]

CARD_SWITCHES: dict[str, str] = {
    "google-group-source-section": "google_group_source",
}

FIELDS: dict[str, _Field] = {
    "chat.max_message_chars": {
        "label": "Characters per message",
        "area": "costs",
        "group": "Chat limits",
        "tier": "basic",
        "unit": "characters",
        "control": "number",
        "help": "Maximum length of one chat message. Positive integer; changes apply without a restart. Upload longer documents as files.",
    },
    "upload.local_md_max_bytes": {
        "label": "CLAUDE.local.md upload limit",
        "area": "knowledge",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "bytes",
        "control": "number",
        "help": "Maximum UTF-8 size of CLAUDE.local.md sent by agnes push. Positive integer; changes apply without a restart.",
    },
    "query.timeout_s": {
        "label": "Query timeout",
        "area": "costs",
        "group": "Query limits",
        "tier": "basic",
        "unit": "seconds",
        "control": "number",
        "help": "Stop server queries after this time. Positive number; changes apply without a restart.",
    },
    "query.internal_max_concurrent": {
        "label": "Built-in table queries at once",
        "area": "costs",
        "group": "Query limits",
        "tier": "advanced",
        "control": "number",
        "help": "Queries over built-in tables that may hold a copy of their rows at once. Each gives DuckDB up to its memory limit, so raise it only together with the app's memory limit.",
    },
    "query.internal_memory_limit_mb": {
        "label": "Built-in table query memory",
        "area": "costs",
        "group": "Query limits",
        "tier": "advanced",
        "unit": "MB",
        "control": "number",
        "help": "Memory DuckDB may use for one query over built-in tables before it spills to disk.",
    },
    "query.internal_max_queued": {
        "label": "Built-in table queries waiting",
        "area": "costs",
        "group": "Query limits",
        "tier": "advanced",
        "control": "number",
        "help": "Queries over built-in tables that may wait for a free slot. One more is refused at once with 429.",
    },
    "query.internal_queue_timeout_s": {
        "label": "Built-in table query wait",
        "area": "costs",
        "group": "Query limits",
        "tier": "advanced",
        "unit": "seconds",
        "control": "number",
        "help": "How long a query over built-in tables waits for a free slot before it is refused with 429, never longer than the query timeout.",
    },
    "chat.enabled": {
        "label": "Web chat",
        "area": "chat",
        "group": "Chat",
        "tier": "basic",
        "help": "Lets everyone chat with {brand} in the browser.",
        "control": "toggle",
        "essential": 8,
    },
    "chat.approvals_enabled": {
        "label": "Ask before the AI takes risky actions",
        "area": "chat",
        "group": "Chat approvals",
        "tier": "basic",
        "help": "When the AI wants to do something flagged as risky, the person approves "
        "it first. Off means those actions are refused.",
        "control": "toggle",
        "essential": 11,
    },
    "chat.llm.provider": {
        "label": "Where chat's model calls go",
        "area": "chat",
        "group": "Chat",
        "tier": "advanced",
        "help": "The AI platform chat sends its model calls to. A gateway is one your organization runs, such as a "
        "LiteLLM proxy; nothing then goes to the AI company directly. Choosing a gateway your instance does not use "
        "yet asks you to confirm it as a new subprocessor. Applies from the next message.",
        "control": "radio",
        "option_labels": {
            "anthropic": ["Anthropic", "The Anthropic API, with the chat key"],
            "vertex": ["Google Vertex AI", "Claude in your Google Cloud project, set up on the server"],
            "gateway": ["Your LLM gateway", "The gateway address below, with the gateway's own key"],
            "main": ["The main provider", "The AI area's main provider, with its key or its Google Cloud project"],
        },
    },
    "chat.llm.gateway.base_url": {
        "label": "LLM gateway address",
        "area": "chat",
        "group": "Chat",
        "tier": "advanced",
        "help": "The address chat sends its model calls to when they go to your LLM gateway, the part before "
        "/v1/messages, for example https://llm-gateway.example.com. Whoever runs the server must allow its host. "
        "Add the gateway's key on the Chat key card.",
        "control": "text",
    },
    "chat.llm.gateway.provider": {
        "label": "LLM gateway provider",
        "area": "chat",
        "group": "Chat",
        "tier": "advanced",
        "help": "The name of an AI provider that also speaks the Anthropic format, from the AI providers list. When "
        "set, chat sends its Claude calls to that provider's Anthropic address with its key, and the gateway address "
        "above and the chat gateway key are not used.",
        "control": "text",
    },
    "chat.vertex_background_model": {
        "label": "Model for chat background work on Vertex AI",
        "area": "chat",
        "group": "Chat",
        "tier": "advanced",
        "control": "text",
        "help": "The Vertex model id the chat CLI uses for background work such as reading a web page it fetched, "
        "for example claude-haiku-5-5. Leave blank to use the latest Haiku, which must be enabled in the project. "
        "An agent pinned to another model also needs "
        "this model listed in chat.agent_api_utility_models, or the broker refuses the call. Applies to "
        "the next chat session.",
    },
    "chat.broker_admin_reads": {
        "label": "Admin reads inside chat sandbox",
        "area": "chat",
        "group": "Chat approvals",
        "tier": "advanced",
        "help": "Lets an admin run read-only admin commands from inside a chat session, "
        "under their own identity. They still need admin rights. On by "
        "default.",
    },
    "chat.daily_anthropic_spend_usd": {
        "label": "Daily AI budget per person",
        "area": "costs",
        "group": "Chat limits",
        "tier": "basic",
        "unit": "USD/day",
        "help": "Chat stops for the day when a person reaches this. It's estimated on the high side.",
        "control": "money",
        "essential": 12,
    },
    "chat.max_session_tokens": {
        "label": "Token budget per conversation",
        "area": "costs",
        "group": "Chat limits",
        "tier": "advanced",
        "unit": "tokens",
        "help": "Total AI usage allowed in one conversation, counted in tokens across "
        "its whole life. Long agent runs use many tokens, so keep this "
        "generous. An agent's conversation is never refused by it.",
    },
    "chat.rate_messages_per_hour": {
        "label": "Messages per person per hour",
        "area": "costs",
        "group": "Chat limits",
        "tier": "basic",
        "unit": "messages/hour",
        "help": "Slows down runaway usage.",
        "control": "number",
        "essential": 13,
    },
    "chat.companion_copy_stale_after_seconds": {
        "label": "Unanswered companion question timeout",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "seconds",
        "help": "When an Ask {brand} conversation is copied into full "
        "chat, a question this young with no answer yet is "
        "treated as still being answered, and the copy is "
        "refused.",
    },
    "chat.concurrency_per_user": {
        "label": "Chats at the same time",
        "area": "costs",
        "group": "Chat limits",
        "tier": "advanced",
        "unit": "conversations",
        "help": "How many conversations one person can run at once.",
        "control": "number",
    },
    "studio.enabled": {
        "label": "Studio",
        "area": "ai",
        "group": "Studio",
        "tier": "basic",
        "help": "A workspace where people build and refine their own AI assistants.",
        "control": "toggle",
        "essential": 7,
    },
    "sharepoint.enabled": {
        "label": "Read documents from SharePoint",
        "area": "knowledge",
        "group": "SharePoint & extraction",
        "tier": "basic",
        "help": "{brand} can search and learn from your SharePoint documents, respecting who can open them.",
        "control": "toggle",
        "essential": 21,
    },
    "features.sharepoint_parent_scope_proposal": {
        "label": "Suggest the parent folder as a SharePoint scope",
        "area": "knowledge",
        "group": "SharePoint & extraction",
        "tier": "advanced",
        "help": "When most of a folder's subfolders are scopes, the connect flow and a bulk scope add suggest the "
        "parent folder instead, so subfolders created later are crawled too. Nothing changes until an admin "
        "accepts. Off, no suggestion.",
        "control": "toggle",
    },
    "sharepoint.access.rate_limit_ru_per_minute": {
        "label": "SharePoint permission reads per minute",
        "area": "privacy",
        "group": "Document permissions",
        "tier": "advanced",
        "help": "How much Microsoft Graph capacity {brand} may use per minute to read document permissions.",
    },
    "sharepoint.access.refresh_interval_hours": {
        "label": "How often SharePoint permissions are refreshed",
        "area": "privacy",
        "group": "Document permissions",
        "tier": "advanced",
        "help": "Hours between permission refreshes. With its jitter it must stay shorter than the staleness limit.",
    },
    "sharepoint.access.membership_refresh_interval_hours": {
        "label": "How often people's SharePoint group memberships are refreshed",
        "area": "privacy",
        "group": "Document permissions",
        "tier": "advanced",
        "help": "Hours between scheduled refreshes of each person's group memberships. An admin can refresh them now at any time.",
    },
    "sharepoint.access.reconcile_interval_hours": {
        "label": "How often SharePoint permissions are fully reconciled",
        "area": "privacy",
        "group": "Document permissions",
        "tier": "advanced",
        "help": "Hours between full reconciliations of stored document permissions against SharePoint.",
    },
    "sharepoint.access.drive_lock_wait_ms": {
        "label": "How long a SharePoint change request waits for a busy library",
        "area": "privacy",
        "group": "Document permissions",
        "tier": "advanced",
        "help": "Milliseconds a change notification or scheduled check waits for a library that a permission walk is writing. After that it is skipped and made up later by the walk's own commit or a following scheduled check.",
    },
    "sharepoint.access.max_age_hours": {
        "label": "When SharePoint permissions count as stale",
        "area": "privacy",
        "group": "Document permissions",
        "tier": "advanced",
        "help": "Hours after which stored permissions are no longer trusted.",
    },
    "sharepoint.label_filter.mode": {
        "label": "Skip SharePoint files by sensitivity label",
        "area": "privacy",
        "group": "Sensitivity labels",
        "tier": "advanced",
        "help": "Off reads nothing. Audit reads labels and records what would be skipped without skipping anything, "
        "so you can check the result first. Enforce skips a file carrying a listed label before it is "
        "downloaded, removes a copy {brand} already stored and holds back a file whose label could not be read "
        "until it is read.",
        "control": "radio",
        "option_labels": {
            "off": ["Off", "Labels are not read"],
            "audit": ["Audit", "Read and record only, nothing is skipped"],
            "enforce": ["Enforce", "Skip labelled files and remove stored copies"],
        },
    },
    "sharepoint.label_filter.excluded_label_ids": {
        "label": "Sensitivity labels that keep a file out",
        "area": "privacy",
        "group": "Sensitivity labels",
        "tier": "advanced",
        "help": "Purview sensitivity label ids (GUIDs). A file carrying any of them is left out. Empty excludes nothing.",
        "control": "chips",
    },
    "sharepoint.label_filter.connection_ids": {
        "label": "Connections the label filter covers",
        "area": "privacy",
        "group": "Sensitivity labels",
        "tier": "advanced",
        "help": "SharePoint connection ids. Empty covers every connection; list one to pilot there first.",
        "control": "chips",
    },
    "sharepoint.label_filter.max_reads_per_run": {
        "label": "Most label reads per crawl run",
        "area": "privacy",
        "group": "Sensitivity labels",
        "tier": "advanced",
        "help": "Each label read is one Microsoft Graph call. Bounds an audit pilot only: enforce mode takes no cap. "
        "0 is unlimited; a split crawl counts per shard.",
        "control": "number",
    },
    "sharepoint.label_filter.on_unreadable": {
        "label": "Files whose label cannot be read",
        "area": "privacy",
        "group": "Sensitivity labels",
        "tier": "advanced",
        "help": "Encrypted files can hide their label. Keep crawls them as before; skip leaves them out.",
        "control": "radio",
        "option_labels": {
            "keep": ["Keep", "Crawl the file as before"],
            "skip": ["Skip", "Leave the file out"],
        },
    },
    "access_policies.enabled": {
        "label": "Limit which rows people see",
        "area": "access",
        "group": "Access policies",
        "tier": "basic",
        "help": "Turn on rules that show each person only their part of a table, like their own region.",
        "control": "toggle",
        "essential": 3,
    },
    "features.package_access_requests": {
        "label": "Show restricted tables on packages",
        "area": "access",
        "group": "Access policies",
        "tier": "advanced",
        "help": "A table of a data package that an access policy gives the reader no rows of shows as locked with a "
        "reason, and a query that touches such a table says it is restricted instead of answering no data. Off by default.",
        "control": "toggle",
    },
    "access_requests.destination": {
        "label": "Where access requests go",
        "area": "access",
        "group": "Access policies",
        "tier": "advanced",
        "help": "What the Request access button does on a data package. Off shows no button. Needs the restricted "
        "tables switch above.",
        "control": "radio",
        "option_labels": {
            "off": ["Off", "No Request access button"],
            "url": ["Open a web address", "Opens your request form in a new tab"],
            "webhook": ["Send to a webhook", "Delivers the request, signed, to your system"],
        },
    },
    "access_requests.url_template": {
        "label": "Request form address",
        "area": "access",
        "group": "Access policies",
        "tier": "advanced",
        "help": "An https address. It can contain {package} (the package name), {package_slug}, {package_id}, {table}, "
        "{user_email} and {reason}.",
        "control": "text",
    },
    "access_requests.webhook_url": {
        "label": "Webhook address",
        "area": "access",
        "group": "Access policies",
        "tier": "advanced",
        "help": "An https address that receives each request. Set its signing secret with agnes admin "
        "access-requests webhook-secret-set.",
        "control": "text",
    },
    "access_requests.decided_by_text": {
        "label": "Who decides access to a package",
        "area": "access",
        "group": "Access policies",
        "tier": "advanced",
        "help": "One sentence, up to 200 characters, shown under a locked table of a data package. Leave empty for "
        "the generic line. Needs the restricted tables switch above.",
        "control": "text",
    },
    "support.intake_url": {
        "label": "Support tracker intake URL",
        "area": "integrations",
        "group": "Support",
        "tier": "advanced",
        "help": "The secure address where this instance sends support reports and replies to "
        "the support tracker. Leave empty to send nothing.",
    },
    "support.cutover_at": {
        "label": "Mirror reports filed after",
        "area": "integrations",
        "group": "Support",
        "tier": "advanced",
        "help": "Only reports filed after this date and time are sent to the support "
        "tracker. Leave empty and no reports are sent. Times without a zone count as "
        "UTC.",
    },
    "support.retry_interval": {
        "label": "Retry failed sends every",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How often, in seconds, to retry support reports that failed to send. "
        "Use a multiple of 60, at least 60.",
    },
    "support.inbound": {
        "label": "How support tracker changes arrive",
        "area": "integrations",
        "group": "Support",
        "tier": "advanced",
        "help": "Pull is for an instance the support tracker cannot reach.",
        "control": "radio",
        "option_labels": {
            "push": ["The tracker sends them", "The support tracker calls this instance, with the push secret"],
            "pull": ["This instance pulls them", "Every few minutes, with the intake secret. No push secret"],
        },
    },
    "support.pull_interval": {
        "label": "Pull support tracker changes every",
        "area": "integrations",
        "group": "Support",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How often, in seconds, this instance pulls support tracker changes. "
        "Use a multiple of 60, at least 60. Default 300.",
    },
    "support.session_analysis_reports": {
        "label": "Send failure reports to support",
        "area": "integrations",
        "group": "Support",
        "tier": "advanced",
        "help": "The failure reports session analysis files. Choose send only if "
        "the support team may read this instance's conversations.",
        "control": "radio",
        "option_labels": {
            "auto": ["Follow super admin mode", "Kept here while super admin mode is on, sent otherwise"],
            "send": ["Send them", "Triage and the support mirror treat them like a person's report"],
            "withhold": ["Keep them here", "They never reach the support tracker"],
        },
    },
    "group_sources.okta.enabled": {
        "label": "Okta group sync on",
        "area": "access",
        "group": "Group sync",
        "tier": "basic",
        "help": "Shows whether Okta group sync is on. It switches on by itself after "
        "a passing test. Edit Okta in the Group sync card instead.",
        "hidden": "duplicate",
    },
    "group_sources.okta.domain": {
        "label": "Okta domain",
        "area": "access",
        "group": "Group sync",
        "tier": "basic",
        "help": "Shows the Okta address in use. Nothing is saved here. Edit Okta in the Group sync card instead.",
        "hidden": "duplicate",
    },
    "group_sources.okta.client_id": {
        "label": "Okta client ID",
        "area": "access",
        "group": "Group sync",
        "tier": "basic",
        "help": "Shows the client ID of the Okta app {brand} signs in with. Nothing "
        "is saved here. Edit Okta in the Group sync card instead.",
        "hidden": "duplicate",
    },
    "group_sources.entra.enabled": {
        "label": "Entra group sync on",
        "area": "access",
        "group": "Group sync",
        "tier": "basic",
        "help": "Shows whether Entra group sync is on. It switches on by itself after "
        "a passing test. Edit Entra in the Group sync card instead.",
        "hidden": "duplicate",
    },
    "group_sources.entra.tenant_id": {
        "label": "Entra tenant ID",
        "area": "access",
        "group": "Group sync",
        "tier": "basic",
        "help": "Shows the directory (tenant) ID in use. Nothing is saved here. Edit Entra in the Group sync card instead.",
        "hidden": "duplicate",
    },
    "group_sources.entra.client_id": {
        "label": "Entra client ID",
        "area": "access",
        "group": "Group sync",
        "tier": "basic",
        "help": "Shows the application (client) ID {brand} reads groups with. Nothing "
        "is saved here. Edit Entra in the Group sync card instead.",
        "hidden": "duplicate",
    },
    "group_sources.entra.group_prefix": {
        "label": "Entra group name prefix",
        "area": "access",
        "group": "Group sync",
        "tier": "basic",
        "help": "Shows which Entra groups are mirrored: only those whose mail (or display "
        "name, for a group without mail) starts with this text, or all if empty. Edit "
        "Entra in the Group sync card instead.",
        "hidden": "duplicate",
    },
    "group_sources.google.enabled": {
        "label": "Google group sync on",
        "area": "access",
        "group": "Group sync",
        "tier": "basic",
        "help": "Shows whether Google group sync is managed here and on. It switches on by itself after a passing test. Nothing is saved here. Edit Google in the Group sync card instead.",
        "hidden": "duplicate",
    },
    "group_sources.google.subject": {
        "label": "Google Workspace admin address",
        "area": "access",
        "group": "Group sync",
        "tier": "basic",
        "help": "Shows the Workspace admin address the service account impersonates. Nothing is saved here. Edit Google in the Group sync card instead.",
        "hidden": "duplicate",
    },
    "group_sources.google.sa_email": {
        "label": "Google service account",
        "area": "access",
        "group": "Group sync",
        "tier": "basic",
        "help": "Shows the service account used on the keyless path. Nothing is saved here. Edit Google in the Group sync card instead.",
        "hidden": "duplicate",
    },
    "group_sources.google.group_prefix": {
        "label": "Google group name prefix",
        "area": "access",
        "group": "Group sync",
        "tier": "basic",
        "help": "Shows which Workspace groups are mirrored: only those whose email starts with this text, or all if empty. Nothing is saved here. Edit Google in the Group sync card instead.",
        "hidden": "duplicate",
    },
    "group_sources.google.admin_group": {
        "label": "Google admin group",
        "area": "access",
        "group": "Group sync",
        "tier": "basic",
        "help": "Shows the Workspace group whose members get the Admin role. Nothing is saved here. Edit Google in the Group sync card instead.",
        "hidden": "duplicate",
    },
    "group_sources.okta.group_prefix": {
        "label": "Okta group name prefix",
        "area": "access",
        "group": "Group sync",
        "tier": "basic",
        "help": "Shows which Okta groups are mirrored: only those starting with "
        "this text, or all if empty. Edit Okta in the Group sync card "
        "instead.",
        "hidden": "duplicate",
    },
    "jira.domain": {
        "label": "Jira site",
        "area": "integrations",
        "group": "Jira",
        "tier": "basic",
        "help": "Your Atlassian site address, for example your-org.atlassian.net. The API token and "
        "webhook secret are stored as secrets, not here.",
        "control": "text",
        "essential": 34,
    },
    "jira.email": {
        "label": "Jira account email",
        "area": "integrations",
        "group": "Jira",
        "tier": "basic",
        "help": "The email of the Jira account the API token belongs to.",
        "control": "text",
        "essential": 35,
    },
    "jira.cloud_id": {
        "label": "Jira cloud ID",
        "area": "integrations",
        "group": "Jira",
        "tier": "advanced",
        "help": "Only needed with a scoped API token, where calls go through Atlassian's gateway. "
        "Leave empty otherwise and {brand} looks it up itself.",
    },
    "jira.refresh_fields": {
        "label": "Custom fields to refresh",
        "area": "integrations",
        "group": "Jira",
        "tier": "advanced",
        "help": "Extra Jira custom fields to refresh onto tickets. Comma-separated, each as "
        "a field ID or field ID:column name.",
    },
    "jira.org_detail_fields": {
        "label": "Organization detail fields",
        "area": "integrations",
        "group": "Jira",
        "tier": "advanced",
        "help": "Service desk organization details to copy into the organizations table. "
        "Comma-separated, each as a detail key or detail key:column name.",
    },
    "jira.project": {
        "label": "Limit checks to project",
        "area": "integrations",
        "group": "Jira",
        "tier": "advanced",
        "help": "Limits the consistency check to one Jira project key, for example SUPPORT. Leave "
        "empty to check every project the token can read.",
    },
    "observability.otlp.endpoint": {
        "label": "Trace collector URL",
        "area": "server",
        "group": "Observability",
        "tier": "advanced",
        "help": "Web address of the collector that receives traces from {brand}. Must "
        "be a public https address. Leave empty to send no traces.",
    },
    "data_apps.credential_refresh_days": {
        "label": "App credential renewal window",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "days",
        "help": "Renew internal non-draft app credentials by redeploy this many days before expiry, 1 to 364 days.",
    },
    "data_apps.credential_expiry_warning_days": {
        "label": "App credential expiry audit window",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "days",
        "help": "Record an audit event for credentials that were not renewed this many days before expiry, 1 to 364 days.",
    },
    "data_apps.host_memory_reserve_bytes": {
        "label": "Host memory reserve",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "GiB",
        "display_scale": 1073741824,
        "help": "Memory kept free from container allocations. Zero disables shared admission. "
        "Before enabling, the operator must set persistent memory limits on every active "
        "container, including the HTTPS proxy and bots. Any uncapped container blocks new workloads.",
    },
    "data_apps.home_number_refresh_minutes": {
        "label": "Home app number refresh",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "minutes",
        "help": "How long Home shows the last value of a number a hosted app declares before asking the app again, "
        "5 to 1440 minutes. Anything else means 30.",
    },
    "data_apps.alerts.cooldown_minutes": {
        "label": "App error alert cooldown",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "minutes",
        "help": "How long the same app error, or a failed wake of an app, alerts its owner only once, "
        "1 to 10080 minutes. A failed deploy always reaches the {brand} bell.",
    },
    "data_apps.alerts.tests_per_hour": {
        "label": "Alert tests per app per hour",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "Most Send test requests an owner may make per app in an hour, 1 to 1000.",
    },
    "data_apps.deploy_wait_seconds": {
        "label": "Wait for app health check",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long a hosted app deploy waits for the new app to report "
        "healthy before answering, 0 to 120 seconds. Zero means do not "
        "wait.",
    },
    "data_apps.query_cache_seconds": {
        "label": "Reuse app query results for",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long a result of a query an app made is reused for the same reader while the "
        "data it read is unchanged, 0 to 3600 seconds. Zero turns reuse off. A change to a "
        "reader's access can take this long to apply to a reused result.",
    },
    "certified_queries.check_time": {
        "label": "Certified query check time",
        "area": "knowledge",
        "group": "Certified queries",
        "tier": "advanced",
        "help": "Time of day (HH:MM, UTC) when the daily sweep re-runs every certified query an "
        "artifact uses or that has inputs. Only a daily time is accepted. Moving it later can leave a check "
        "overdue until the sweep next runs.",
        "control": "text",
    },
    "certified_queries.run_max_rows": {
        "label": "Rows returned by a certified query run",
        "area": "knowledge",
        "group": "Certified queries",
        "tier": "advanced",
        "unit": "rows",
        "help": "The most rows a person or an agent gets back when they run a certified query; the rest is cut "
        "off and the answer says it was truncated. Never more than the instance's ceiling for SQL queries.",
    },
    "telemetry.export_statement_timeout_s": {
        "label": "Telemetry export time limit",
        "area": "server",
        "group": "Observability",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long each database read of a telemetry export may take before it "
        "fails with a timeout. 0 removes the limit.",
    },
    "retention.workflow_runs_days": {
        "label": "Keep finished workflow runs for",
        "area": "privacy",
        "group": "Retention",
        "tier": "advanced",
        "unit": "days",
        "help": "How long to keep the steps, sends and results of finished workflow runs. Empty keeps "
        "service workflow runs 30 days and people's workflow runs forever; a number applies to all and is at "
        "least 7, 0 keeps them forever. A short record of each run stays in the audit log for as long as the audit log keeps its entries.",
    },
    "retention.artifact_visits_days": {
        "label": "Keep artifact visits for",
        "area": "privacy",
        "group": "Retention",
        "tier": "advanced",
        "unit": "days",
        "help": "How long to keep time and scroll per public-link load before the daily "
        "cleanup deletes them. 0 keeps them forever.",
    },
    "retention.artifact_recent_opens_days": {
        "label": "Keep Recently opened history for",
        "area": "privacy",
        "group": "Retention",
        "tier": "advanced",
        "unit": "days",
        "help": "How long each person's own history of opened artifacts is kept, 1 to 3650 days. A person "
        "can choose a shorter time for their own history.",
    },
    "features.jobs_retention": {
        "label": "Background job retention",
        "area": "privacy",
        "group": "Retention",
        "tier": "advanced",
        "help": "An hourly cleanup deletes finished background jobs older than the window below. Off: finished "
        "jobs are kept forever.",
        "control": "toggle",
    },
    "retention.jobs_days": {
        "label": "Keep finished background jobs for",
        "area": "privacy",
        "group": "Retention",
        "tier": "advanced",
        "unit": "days",
        "help": "How long to keep finished background jobs in the job list before the hourly cleanup "
        "deletes them, once the Background job retention switch is on. Queued and running jobs and "
        "agent runs stay. 0 keeps them forever.",
    },
    "retention.extraction_runs_days": {
        "label": "Keep extraction run details for",
        "area": "privacy",
        "group": "Retention",
        "tier": "advanced",
        "unit": "days",
        "help": "How long to keep the detail of every extraction run before the hourly cleanup replaces it with "
        "one summary row per day. The newest runs of each source stay. 0 keeps everything.",
    },
    "retention.web_journeys_days": {
        "label": "Keep chat timing samples for",
        "area": "privacy",
        "group": "Retention",
        "tier": "advanced",
        "unit": "days",
        "help": "How long to keep chat timing measurements before the daily cleanup "
        "deletes them. 0 keeps them forever.",
    },
    "retention.session_transcripts_days": {
        "label": "Keep session transcripts for",
        "area": "privacy",
        "group": "Retention",
        "tier": "basic",
        "unit": "days",
        "help": "Older transcripts and telemetry in Sessions are deleted, with their analysis. Web chats stay "
        "in their owners' chat history. Choose Forever to keep everything.",
        "control": "duration",
        "essential": 36,
    },
    "retention.daily_backups_days": {
        "label": "Daily backups kept",
        "area": "privacy",
        "group": "Retention",
        "tier": "advanced",
        "unit": "backups",
        "help": "How many nightly backups of {brand}'s own settings and records are kept.",
        "control": "number",
    },
    "backup.daily_schedule": {
        "label": "Daily backup time",
        "area": "privacy",
        "group": "Retention",
        "tier": "advanced",
        "help": "When the nightly backup and its quick restore check run, as a systemd calendar "
        "expression. The time is UTC unless the expression names another time zone.",
    },
    "backup.full_restore_schedule": {
        "label": "Full restore test schedule",
        "area": "privacy",
        "group": "Retention",
        "tier": "advanced",
        "help": "When and how often the newest backup is restored in full, as a systemd calendar "
        "expression. The default runs every Sunday at 19:00 UTC.",
    },
    "backup.quick_check_skip_table_data": {
        "label": "Tables skipped by the quick check",
        "area": "privacy",
        "group": "Retention",
        "tier": "advanced",
        "help": "Comma-separated tables whose rows the daily check does not load. The full restore test loads them. Tables that reference one of them through a foreign key or are partitions of one are skipped too; until the VM runs the current backup script, keep listing them.",
    },
    "artifacts.code_review.model": {
        "label": "Security check model",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "The AI model that checks an artifact's code before live data "
        "reaches it. Leave as Default to use the main AI model. A model "
        "that fails the test is not saved.",
    },
    "artifacts.status_bars.expiry_warning_days": {
        "label": "Warn before expiry",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "days",
        "help": "How many days before an artifact expires its expiry "
        "bar starts showing. 0 turns off the early warning. "
        "The Expired bar still appears.",
    },
    "artifacts.status_bars.draft": {
        "label": "Draft marker style",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "How a draft artifact is marked: a small Draft badge that expands "
        "on click, or a full bar that is always open.",
        "option_labels": {
            "badge": ["Small badge", "A Draft badge that expands on click"],
            "full": ["Full bar", "Always open across the top"],
        },
    },
    "artifacts.follows.max_per_user": {
        "label": "Most artifacts one person follows",
        "area": "integrations",
        "group": "Artifact follows",
        "tier": "advanced",
        "help": "Above this many, new automatic follows are recorded as skipped; existing ones are never removed.",
    },
    "artifacts.follows.open_expiry_days": {
        "label": "Forget a follow from opening after",
        "area": "integrations",
        "group": "Artifact follows",
        "tier": "advanced",
        "unit": "days",
        "help": "A follow created only by opening an artifact ends after this many days without another interaction.",
    },
    "artifacts.follows.backfill_days": {
        "label": "Follow past interactions from the last",
        "area": "integrations",
        "group": "Artifact follows",
        "tier": "advanced",
        "unit": "days",
        "help": "When a person is first followed for, their comments, replies, mentions and shares from this many days back are followed too.",
    },
    "artifacts.follows.events_retention_days": {
        "label": "Keep artifact events for",
        "area": "integrations",
        "group": "Artifact follows",
        "tier": "advanced",
        "unit": "days",
        "help": "Older artifact events are deleted; a reader further behind sees a gap.",
    },
    "artifacts.follows.feed_scan_limit": {
        "label": "Events scanned per feed request",
        "area": "integrations",
        "group": "Artifact follows",
        "tier": "advanced",
        "help": "Upper bound on candidate events one feed request looks at before it returns.",
    },
    "artifacts.engagement.idle_seconds": {
        "label": "Stop counting active time after",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "seconds",
        "help": "Seconds without input after which a visit's active time stops counting.",
    },
    "artifacts.engagement.report_seconds": {
        "label": "Report a visit every",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How often the reader's browser reports time and scroll.",
    },
    "artifacts.engagement.close_minutes": {
        "label": "End a visit after",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "minutes",
        "help": "Minutes without a report after which a visit ends and its webhook goes out.",
    },
    "artifacts.engagement.min_active_seconds": {
        "label": "Active time needed for the engagement webhook",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "seconds",
        "help": "A visit also needs real input to send the webhook.",
    },
    "artifacts.admin_overview.retry_cap": {
        "label": "Failed previews retried per call",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "How many failed previews one Retry failed previews action queues again.",
    },
    "artifacts.admin_overview.cache_seconds": {
        "label": "Reuse an overview section for",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long Admin > Activity > Artifacts reuses a computed section before it reads the database again.",
    },
    "artifacts.engagement.max_new_visits_per_hour": {
        "label": "New visits per artifact per hour",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Above this many, measuring is skipped and the document still opens.",
    },
    "artifacts.live_cursors.max_sockets_per_user": {
        "label": "Live cursor connections per person",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Open cursor connections one person may hold on one document version, for example several tabs.",
    },
    "artifacts.live_cursors.max_sockets_per_room": {
        "label": "Live cursor connections per document",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Open cursor connections per document version on one app process. Above it, new readers see no cursors.",
    },
    "artifacts.live_cursors.max_sockets_per_process": {
        "label": "Live cursor connections per app process",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Open cursor connections on one app process, all documents together.",
    },
    "artifacts.live_cursors.max_unauthenticated_sockets": {
        "label": "Live cursor connections waiting to sign in",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Cursor connections on one app process still waiting for their ticket. Above it, new ones are refused.",
    },
    "artifacts.readable_link.burst": {
        "label": "Readable link lookups before the slowdown",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Lookups one client address or one account gets at once on readable artifact links before each further one waits, 1 to 100000.",
    },
    "artifacts.readable_link.refill_seconds": {
        "label": "Readable link slowdown step",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "seconds",
        "help": "After the burst, one more lookup is allowed every this many seconds, 1 to 3600.",
    },
    "artifacts.readable_link.max_wait_seconds": {
        "label": "Longest wait on a readable link",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long a slowed-down lookup waits for its turn before it is refused, 1 to 30.",
    },
    "artifacts.readable_link.max_waiters": {
        "label": "Waiting readable link lookups",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Most slowed-down lookups waiting at once in one app process; the rest are refused, 1 to 100000.",
    },
    "artifacts.readable_link.idle_ttl_seconds": {
        "label": "Forget an unused readable link allowance",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "seconds",
        "help": "Seconds an unused allowance is kept before it is forgotten, 60 to 86400.",
    },
    "artifacts.prepared_numbers.window_start": {
        "label": "Morning window for prepared numbers",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Start of the two-hour window, HH:MM, in which readers' numbers are prepared on working days.",
    },
    "artifacts.prepared_numbers.timezone": {
        "label": "Time zone of the morning window",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "IANA time zone of the morning window and of the working days, for example Europe/Prague.",
    },
    "artifacts.prepared_numbers.inactive_working_days": {
        "label": "Pause preparation after days without an open",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "days",
        "help": "Working days without an open of the report after which a reader's preparation pauses, 1 to 30. "
        "Weekends do not count.",
    },
    "artifacts.handover.request_budget_s": {
        "label": "Time one bulk reassign request may run",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "seconds",
        "help": "A request that hands a person's artifacts to another owner stops starting new artifacts after "
        "this long and reports the rest as not attempted. 1 to 60.",
    },
    "artifacts.expiry_reminders.default_days": {
        "label": "Remind owners before expiry",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "days",
        "help": "How many days before expiry a final artifact's owner "
        "is reminded, when the artifact has no reminder of its "
        "own. 1 to 365.",
    },
    "artifacts.expiry_reminders.enforce": {
        "label": "Enforce reminder lead time",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Makes every artifact use the default reminder lead time. "
        "Attempts to set a different number of days are then "
        "refused.",
    },
    "artifacts.access_end_reminder_hours": {
        "label": "Remind owners before an access end",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "hours",
        "help": "How many hours before an access end date on an artifact its owner "
        "is reminded. 0 turns the reminder off.",
    },
    "artifacts.usage_telemetry.enabled": {
        "label": "Send artifact usage telemetry",
        "area": "integrations",
        "group": "Artifact usage telemetry",
        "tier": "advanced",
        "help": "Sends artifact usage records to the collector below. Off by default.",
    },
    "artifacts.usage_telemetry.endpoint": {
        "label": "Usage collector URL",
        "area": "integrations",
        "group": "Artifact usage telemetry",
        "tier": "advanced",
        "help": "Full https address of the collector that receives artifact usage records.",
    },
    "artifacts.usage_telemetry.scope": {
        "label": "Artifacts to report",
        "area": "integrations",
        "group": "Artifact usage telemetry",
        "tier": "advanced",
        "help": "Which artifacts to report on: all of them, only those with live data, or only static ones.",
        "option_labels": {
            "all": ["All artifacts", ""],
            "live": ["Only with live data", ""],
            "static": ["Only static ones", ""],
        },
    },
    "artifacts.usage_telemetry.include_identity": {
        "label": "Include reader identity",
        "area": "integrations",
        "group": "Artifact usage telemetry",
        "tier": "advanced",
        "help": "Adds the signed-in reader's ID, email and name to "
        "each usage record. Off by default. Anonymous "
        "public-link reads never include identity.",
    },
    "artifacts.usage_telemetry.events": {
        "label": "Send live event stream",
        "area": "integrations",
        "group": "Artifact usage telemetry",
        "tier": "advanced",
        "help": "Also sends a live stream of events such as reads, new "
        "versions, comments and sharing. The daily summary is sent "
        "either way. On by default.",
    },
    "product_events.enabled": {
        "label": "Report product events",
        "area": "integrations",
        "group": "Product events",
        "tier": "advanced",
        "help": "Records what people and agents do and sends it to the receiver below. "
        "Never includes prompts, messages, titles, queries or file names. Off by default. "
        "Needs the Postgres app-state backend.",
    },
    "product_events.endpoint": {
        "label": "Product events receiver URL",
        "area": "integrations",
        "group": "Product events",
        "tier": "advanced",
        "help": "Full https address that receives product events as JSON batches.",
    },
    "product_events.instance_slug": {
        "label": "Name in reports",
        "area": "integrations",
        "group": "Product events",
        "tier": "advanced",
        "help": "Short name this instance reports under: lower-case letters, digits and "
        "hyphens. Leave empty to use the host of the public URL.",
    },
    "product_events.crm_account_id": {
        "label": "CRM account",
        "area": "integrations",
        "group": "Product events",
        "tier": "advanced",
        "help": "The CRM account every event of this instance is attributed to.",
    },
    "product_events.domain_accounts": {
        "label": "CRM account per e-mail domain",
        "area": "integrations",
        "group": "Product events",
        "tier": "advanced",
        "help": "For an instance shared by several accounts: people whose e-mail domain "
        "is listed are attributed to that account instead of the one above.",
    },
    "product_events.include_person": {
        "label": "Include hashed person ids",
        "area": "integrations",
        "group": "Product events",
        "tier": "advanced",
        "help": "On by default. Turn off to leave person ids, e-mail domains and who a "
        "user event is about out of what is sent and exported.",
    },
    "product_events.batch_size": {
        "label": "Events per request",
        "area": "integrations",
        "group": "Product events",
        "tier": "advanced",
        "unit": "events",
        "help": "How many events go in one request, 1 to 1000.",
    },
    "product_events.flush_interval_s": {
        "label": "Send every",
        "area": "integrations",
        "group": "Product events",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How often queued events are sent, 60 to 3600.",
    },
    "product_events.retention_days": {
        "label": "Keep events for",
        "area": "integrations",
        "group": "Product events",
        "tier": "advanced",
        "unit": "days",
        "help": "How long events are kept before the daily clean-up deletes them, sent or not. 7 to 365.",
    },
    "instance_mirror.source_url": {
        "label": "Source instance address",
        "area": "integrations",
        "group": "Instance mirror",
        "tier": "advanced",
        "help": "Empty by default. The address of the instance this one copies finished sessions and Brain "
        "knowledge from: https, or http on this machine only. Its service account token goes in the vault "
        "(agnes admin mirror token set). Copies never trigger paid Brain steps or messages to people.",
    },
    "instance_mirror.interval_minutes": {
        "label": "Copy every",
        "area": "integrations",
        "group": "Instance mirror",
        "tier": "advanced",
        "unit": "minutes",
        "help": "Minutes between syncs, 15 to 1440. Once a day the sync also removes copies the source no longer lists.",
    },
    "instance_mirror.since": {
        "label": "Copy sessions since",
        "area": "integrations",
        "group": "Instance mirror",
        "tier": "advanced",
        "help": "Empty copies all history. An ISO date such as 2026-11-27 copies only sessions last active on or "
        "after it, with their analysis and signals; Brain knowledge is always copied in full.",
    },
    "instance_mirror.entities": {
        "label": "Kinds to copy",
        "area": "integrations",
        "group": "Instance mirror",
        "tier": "advanced",
        "help": "Empty copies everything. Otherwise any of: client_sessions, chat_sessions, memory_signals, "
        "memory_items, improvement_proposals, memory_checks, company_decisions, memory_open_questions, memory_open_question_groups.",
    },
    "ops_export.enabled": {
        "label": "Export operating numbers",
        "area": "integrations",
        "group": "Ops export",
        "tier": "advanced",
        "help": "Once a day, writes the operating aggregates (counts, rates and durations, plus recent "
        "rows with opaque ids) to the Storage bucket below. Never includes prompts, messages, titles, "
        "queries, file names or people. Off by default. Needs the Postgres app-state backend.",
    },
    "ops_export.endpoint": {
        "label": "Storage API URL",
        "area": "integrations",
        "group": "Ops export",
        "tier": "advanced",
        "help": "The https address of the Storage connection host, https://connection.<stack>. "
        "Only Keboola stack hosts are accepted. Fixed once the export is provisioned.",
    },
    "ops_export.bucket": {
        "label": "Storage bucket",
        "area": "integrations",
        "group": "Ops export",
        "tier": "advanced",
        "help": "The bucket id the tables live in, for example in.c-<name>. Fixed once the export is provisioned.",
    },
    "ops_export.instance_slug": {
        "label": "Name in the export",
        "area": "integrations",
        "group": "Ops export",
        "tier": "advanced",
        "help": "The name every exported row carries: lower-case letters, digits and hyphens. Fixed once the export is provisioned.",
    },
    "ops_export.project_id": {
        "label": "Storage project id",
        "area": "integrations",
        "group": "Ops export",
        "tier": "advanced",
        "help": "The Storage project id: the numeric id of the Keboola project that holds the bucket. Needed when the Storage token is a "
        "personal access token (kbc_pat_...), which is sent as a Bearer token with this project id; "
        "leave empty for a bucket-scoped token. Fixed once the export is provisioned.",
    },
    "ops_export.interval_hours": {
        "label": "Export every",
        "area": "integrations",
        "group": "Ops export",
        "tier": "advanced",
        "unit": "hours",
        "help": "Hours between runs, 1 to 168. At 24, 48 or another whole number of days a run starts shortly after midnight UTC.",
    },
    "ops_export.window_days": {
        "label": "Days re-sent each run",
        "area": "integrations",
        "group": "Ops export",
        "tier": "advanced",
        "unit": "days",
        "help": "How many days of the daily tables and of the recent rows each run re-sends, the first run included, 1 to 90. Grows by itself after a gap.",
    },
    "ops_export.include_recent": {
        "label": "Include recent rows",
        "area": "integrations",
        "group": "Ops export",
        "tier": "advanced",
        "help": "On by default. Turn off to leave out the recent LLM calls, sessions, audit errors, signals, "
        "proposals, memory items and checks; the daily totals and instance snapshots are still sent.",
    },
    "ops_export.include_product_events": {
        "label": "Include product events",
        "area": "integrations",
        "group": "Ops export",
        "tier": "advanced",
        "help": "On by default. Sends the queued product events to the table agnes_event while "
        "product events are on and have no receiver endpoint. A person appears only as a hashed id, and "
        "product_events.include_person removes even that. Turn off to keep them out of the ops export.",
    },
    "artifacts.download_mode": {
        "label": "Raw download delivery",
        "area": "server",
        "group": "Storage",
        "tier": "advanced",
        "help": "How raw artifact downloads are delivered: send the reader to a "
        "short-lived storage link, or stream the file through {brand} when "
        "readers cannot reach the storage.",
    },
    "artifacts.chat.enabled": {
        "label": "Allow Ask {brand} in artifacts",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "basic",
        "help": "Lets editors turn on Ask {brand} chat for individual artifacts. Off by "
        "default. While off, every per-artifact chat setting is refused.",
        "control": "toggle",
        "essential": 33,
    },
    "artifacts.chat.selection_images": {
        "label": "Pictures per selection",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "images",
        "help": "How many chart pictures go along with a reader's question when "
        "they select a region, 1 to 3. Extra pictures are left out.",
    },
    "artifacts.object_store.endpoint_url": {
        "label": "Object store endpoint",
        "area": "server",
        "group": "Storage",
        "tier": "advanced",
        "help": "Address of your S3-compatible storage if you host it "
        "yourself, for example https://storage.example.com. Leave "
        "empty to use the provider's default.",
    },
    "artifacts.object_store.region": {
        "label": "Object store region",
        "area": "server",
        "group": "Storage",
        "tier": "advanced",
        "help": "The region of the storage bucket. Leave empty if your storage does not need one.",
    },
    "artifacts.limits.form_response_max_bytes": {
        "label": "Largest form answer",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "KiB",
        "help": "The largest answer a reader can send through an artifact form, 1 KiB to 200 KiB.",
    },
    "artifacts.limits.action_approval_ttl_seconds": {
        "label": "Report action approval window",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long a reader has to allow the one external change a report action asks to make, 30 to 3600 seconds.",
    },
    "artifacts.limits.action_call_max_bytes": {
        "label": "Largest report action change",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "bytes",
        "help": "The largest external change a report action may ask a reader to approve, 1024 to 262144 bytes. A larger one is refused, never shortened.",
    },
    "artifacts.limits.max_refreshes_per_day": {
        "label": "Refreshes per report per day",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many refreshes one report may run per day, all readers together. Every filtered run counts "
        "as one. 0 means no cap.",
    },
    "artifacts.limits.max_filtered_runs_per_hour": {
        "label": "Filtered runs per report per hour",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many filtered runs one report may start per hour. Cache hits are not counted. 0 means no cap.",
    },
    "artifacts.limits.max_filtered_runs_per_identity_per_hour": {
        "label": "Filtered runs per account per hour",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many filtered runs one backing account or viewer may start per hour across all reports. 0 means no cap.",
    },
    "artifacts.limits.viewer_query_concurrency_per_reader": {
        "label": "Parallel live-data queries per reader",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many of a report's live-data queries one reader's refresh runs at once, 1 to 16. It never "
        "exceeds one fewer than the per-user concurrent scan limit. Applies to the next refresh.",
    },
    "artifacts.limits.viewer_query_concurrency_total": {
        "label": "Parallel live-data queries in total",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many live-data queries all readers' refreshes run at once on one server process, 1 to 64. "
        "A query waits for a free slot up to the query timeout, then reports itself busy. Raise it together "
        "with the machine's memory and CPU. Applies to the next refresh.",
    },
    "artifacts.limits.viewer_results_per_query": {
        "label": "Per-reader results kept per query",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many recent per-reader results of each query stay inspectable by id, 1 to 50.",
    },
    "artifacts.limits.viewer_result_retention_s": {
        "label": "Per-reader last good result kept",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long a reader's own last good numbers of a per-reader report stay available to that "
        "reader, so the report opens with them while newer ones are fetched. 0 to 2,592,000, never less than "
        "two refresh cadences. Numbers from a table with a row policy for that reader, or from a report that "
        "asks the warehouse as each person (passthrough), keep two cadences. At 0, numbers of a certified "
        "query with MCP inputs are dropped after a failed refresh, other numbers are kept after a failed "
        "refresh for up to two cadences as before, and numbers from an earlier day are not shown but "
        "computed again. Only that reader sees them; every "
        "open re-checks their access. Applies to the next refresh.",
    },
    "artifacts.limits.max_working_copies_per_user": {
        "label": "Working copies per person",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many web-editor working copies one person may hold at once, 1 to 10,000. Someone at the "
        "cap deletes one before starting another.",
    },
    "artifacts.limits.max_transfer_bytes": {
        "label": "Largest artifact ZIP",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The most bytes one artifact ZIP export or import may hold, 1 MiB to 4 GiB. An export over it "
        "is refused.",
    },
    "artifacts.limits.max_transfer_manifest_bytes": {
        "label": "Largest artifact ZIP metadata",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The most bytes the metadata part of one artifact ZIP (comments, replies, decisions, version "
        "records) may hold, 1 MiB to 1 GiB. An export over it is refused.",
    },
    "artifacts.limits.max_link_rewrite_bytes": {
        "label": "Largest text for page link rewriting",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The most bytes of Markdown whose page links are rewritten in exports or listed for agents, "
        "64 KiB to 32 MiB. A larger text is left as written.",
    },
    "artifacts.limits.max_concurrent_imports": {
        "label": "Artifact imports at once",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many artifact ZIP imports may run at the same time on this instance, 1 to 100. A person "
        "can always run one at a time.",
    },
    "artifacts.limits.max_working_copy_bytes": {
        "label": "Largest working copy",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The most Markdown text, in bytes, one web-editor working copy may hold, 1 KiB to 100 MiB. "
        "The published page is still held to the HTML size cap.",
    },
    "artifacts.limits.max_pages_per_new_document": {
        "label": "Draft pages per new document",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many draft pages one new web-editor document may hold before it is first published, 1 to 200.",
    },
    "artifacts.limits.max_links_per_revision": {
        "label": "Page links per revision",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many links to other pages of the same artifact are recorded for one page revision, 1 to 5,000. "
        "Links past the cap are not tracked for backlinks.",
    },
    "artifacts.limits.max_asset_bytes": {
        "label": "Largest asset",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "bytes",
        "help": "The most bytes one uploaded asset of an artifact may hold, 1 MiB to 2 GiB. An upload over it is refused.",
    },
    "artifacts.limits.max_asset_bytes_per_artifact": {
        "label": "Assets per artifact, total size",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "bytes",
        "help": "The most bytes all assets of one artifact may hold together, 1 MiB to 1 TiB.",
    },
    "artifacts.limits.max_assets_per_artifact": {
        "label": "Assets per artifact",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many assets one artifact may hold, 1 to 100,000.",
    },
    "artifacts.limits.max_comment_image_bytes": {
        "label": "Largest comment image",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "bytes",
        "help": "The most bytes one image attached to an artifact comment may hold, 64 KiB to 100 MiB.",
    },
    "artifacts.limits.max_concurrent_asset_uploads": {
        "label": "Concurrent asset uploads",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many asset uploads one server process accepts at once, 1 to 64. More are told to retry.",
    },
    "artifacts.limits.asset_delete_grace_days": {
        "label": "Unused asset grace period",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many days an asset that no page uses is kept before it is deleted, 1 to 365.",
    },
    "artifacts.limits.draft_retention_days": {
        "label": "Unsent form answer retention",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many days a reader's unsent form answers are kept on the server after their last change, "
        "1 to 365.",
    },
    "artifacts.limits.response_receipt_retention_days": {
        "label": "Form answer receipt retention",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many days the receipt of a saved form answer is kept, 1 to 3,650. Within it a resent "
        "answer is not saved twice and its fields count as sent.",
    },
    "artifacts.limits.max_sections_per_revision": {
        "label": "Sections per page revision",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many sections (headings) one Markdown page revision is outlined with, 1 to 20,000. "
        "A page over it cannot be edited by section.",
    },
    "artifacts.limits.max_media_conversions_per_call": {
        "label": "Media replaced per conversion",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The most inline images or media one page conversion replaces in a single call, 1 to 200. "
        "A page with more is refused before anything is uploaded.",
    },
    "artifacts.limits.max_concurrent_media_conversions": {
        "label": "Concurrent media conversions",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many inline media conversions one server process runs at once, 1 to 16. More are told to retry.",
    },
    "artifacts.limits.max_composed_part_bytes": {
        "label": "Largest part of a composed artifact",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The most bytes one part of a composed artifact version may hold (design, behaviour, content or one "
        "dataset), 64 KiB to 100 MiB. A publish over it is refused.",
    },
    "artifacts.limits.max_composed_total_bytes": {
        "label": "All parts of a composed artifact",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The most bytes all parts of one composed artifact version may hold together, 1 MiB to 100 MiB. "
        "The compiled page is still held to the largest page.",
    },
    "artifacts.limits.max_sheet_cells": {
        "label": "Cells per Sheet",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many cells one Sheet workbook may hold across its tabs, 1 to 1,000,000. A change over it is "
        "refused.",
    },
    "artifacts.limits.max_sheet_tabs": {
        "label": "Tabs per Sheet",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many tabs one Sheet workbook may hold, 1 to 255. A change over it is refused.",
    },
    "artifacts.limits.max_sheet_import_bytes": {
        "label": "Largest Sheet upload",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The largest xlsx file a Sheet import may upload, 64 KiB to 100 MiB. A file over it is refused before"
        " it is opened.",
    },
    "artifacts.limits.max_sheet_unpacked_bytes": {
        "label": "Largest unpacked Sheet upload",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The most bytes an uploaded xlsx may unpack to, 1 MiB to 1 GiB. A file over it is refused before "
        "it is opened.",
    },
    "artifacts.limits.max_sheet_workbook_bytes": {
        "label": "Largest Sheet workbook",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The largest saved Sheet workbook and its xlsx file, 64 KiB to 100 MiB. A change whose result is over"
        " it is refused.",
    },
    "artifacts.limits.max_sheet_diff_bytes": {
        "label": "Largest Sheet change",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The largest single change to a Sheet, 1 KiB to 16 MiB. A change over it is refused.",
    },
    "artifacts.limits.sheet_calc_seconds": {
        "label": "Sheet calculation time",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many seconds one Sheet calculation may run, 1 to 120. A calculation over it is stopped and the "
        "change refused.",
    },
    "artifacts.limits.sheet_calc_memory_mb": {
        "label": "Sheet calculation memory",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How much memory one Sheet calculation may use, in MiB, 128 to 8,192. Calculations running at once in"
        " every server process must fit the container together.",
    },
    "artifacts.limits.sheet_calc_concurrency": {
        "label": "Concurrent Sheet calculations",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many Sheet calculations one server process runs at once, 1 to 16. Twice as many more may wait; "
        "the rest are told to retry.",
    },
    "artifacts.limits.max_versions_per_day": {
        "label": "Versions per artifact per day",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many versions one person may publish to one artifact per UTC day, its pages included, "
        "1 to 100,000. A publish over it is refused until midnight UTC.",
    },
    "artifacts.limits.max_html_bytes": {
        "label": "Largest page",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The most bytes one artifact or page version may hold, built HTML or Markdown source, 1 MiB to "
        "100 MiB. A publish or import over it is refused; lowering it never changes stored versions. A reverse "
        "proxy in front of {brand} needs a request body limit above about 6 x this value + 1 MiB.",
    },
    "artifacts.limits.max_live_versions": {
        "label": "Versions kept per artifact",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many versions one artifact keeps, 1 to 100,000; for a page, every revision of that page "
        "counts. A publish at the cap is refused; lowering it never deletes versions.",
    },
    "artifacts.mcp_fetch_tools": {
        "label": "MCP tools reports may fetch from",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "control": "chips",
        "help": 'Tools a report\'s live data may call as each reader, written "source/tool". Only read-only '
        "tools of a source where everyone signs in with their own account are used. An empty list allows none.",
    },
    "artifacts.limits.max_fetches_per_artifact": {
        "label": "MCP tool fetches per report",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The most MCP tool fetches one report may declare, 1 to 50. Checked when a version is published.",
    },
    "artifacts.limits.max_fetch_pages": {
        "label": "Pages per MCP tool fetch",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The most pages one MCP tool fetch, or certified query input, may read in a run, 1 to 100. "
        "Checked when a version is published or a certified query is saved.",
    },
    "artifacts.limits.max_fetch_rows": {
        "label": "Rows per MCP tool fetch",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The most rows one MCP tool fetch or certified query input may return, 1 to 1,000,000. "
        "A fetch over it fails.",
    },
    "artifacts.limits.max_fetch_bytes": {
        "label": "Largest MCP tool fetch",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "bytes",
        "help": "The most data one MCP tool fetch or certified query input may read, 64 KiB to 64 MiB. "
        "A fetch over it fails.",
    },
    "artifacts.limits.max_fetch_run_bytes": {
        "label": "Largest MCP tool fetches per refresh",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "bytes",
        "help": "The most data all MCP tool fetches of one reader's refresh, or all inputs of one certified "
        "query run, may read together, 64 KiB to 256 MiB.",
    },
    "artifacts.limits.max_fetch_calls_per_day": {
        "label": "MCP tool calls per report per day",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many MCP tool calls one report's fetches, or one certified query's inputs, may make per "
        "day, every page counted, for all readers together.",
    },
    "artifacts.limits.max_fetch_page_concurrency": {
        "label": "Parallel MCP tool calls per refresh",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The most MCP tool calls one reader's refresh, or one certified query run, makes at once, "
        "across all its fetches and pages, 1 to 10.",
    },
    "artifacts.limits.max_rows_per_query": {
        "label": "Rows per live-data query",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The most rows one live-data query of a report returns, 1 to 50,000. A query that names no "
        "max_rows gets this many; one that does gets the lower of the two.",
    },
    "artifacts.limits.max_parameters_per_query": {
        "label": "Reader parameters per live-data query",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "How many reader parameters (filters a reader sets) one live-data SQL query of an artifact may "
        "declare, 1 to 100. Checked when an author publishes; artifacts already published keep working after "
        "it is lowered.",
    },
    "artifacts.limits.max_result_bytes": {
        "label": "Largest live-data result",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "bytes",
        "help": "The largest result one live-data query of a report may store, 64 KiB to 32 MiB. "
        "A larger result is refused. Results are parsed in server memory on every read, so raise it only "
        "as far as reports need.",
    },
    "artifacts.limits.publish_row_check_s": {
        "label": "Row check time at publish",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long publishing a report with shared data may spend running its new or changed queries "
        "once, 1 to 20 seconds, so the publish answers within the CLI and MCP timeouts. A query over its row cap stops the publish; one the check cannot finish in "
        "time is published with a warning.",
    },
    "artifacts.limits.max_filtered_cache_bytes_per_artifact": {
        "label": "Filtered result cache per report",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "bytes",
        "help": "How much filtered-result data one report may keep cached at a time. 0 means no cap.",
    },
    "artifacts.limits.max_viewer_cache_bytes_per_reader": {
        "label": "Per-reader result cache per report",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "unit": "bytes",
        "help": "How much per-reader result data one reader of a report may keep cached, earlier results "
        "kept for inspection included. A result that does not fit is refused with an error on its panel. "
        "A value below the largest live-data result counts as that size. 0 means no cap.",
    },
    "artifacts.reports.recommended_design_system": {
        "label": "Recommended report design system",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The design system a new report starts with, as name@version. Leave empty to start "
        "without one. Existing reports keep the version they were created with.",
    },
    "artifacts.reports.recommended_content_system": {
        "label": "Recommended report document type",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "The document type a new report follows, as agnes/name@version or an item from the Store. "
        "Leave empty to use the built-in decision report. A writing style is refused.",
    },
    "session_analysis.enabled": {
        "label": "Learn from conversations",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "basic",
        "help": "{brand} reviews conversations to find what people struggle with and what they teach it.",
        "control": "toggle",
        "essential": 25,
    },
    "session_analysis.model": {
        "label": "Analysis model",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "basic",
        "help": "The AI model used for session analysis. Blank uses the main AI model, "
        "which may be expensive. A small model here keeps costs down.",
        "control": "model",
        "essential": 26,
    },
    "session_telemetry.required_for_groups": {
        "label": "Groups that must send session telemetry",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "basic",
        "help": "Members of these groups send their Claude Code and Codex sessions: agnes onboard "
        "turns it on for them and agnes update turns it back on when it was switched off. None "
        "ticked means nobody. Meant for people whose machines are not under the organisation's "
        "device management.",
        "control": "checks",
    },
    "session_telemetry.enterprise_organization_ids": {
        "label": "Claude Enterprise organization ids",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "Claude organization ids that count as this company's Claude Enterprise organization. "
        "A Claude Code session whose telemetry names one of them is labelled as run under the Enterprise "
        "organization; one naming another id as another account; one naming none as no account. "
        "Empty labels no session either way. Sessions already projected keep their label until projected again.",
        "control": "chips",
    },
    "session_telemetry.quiet_after_hours": {
        "label": "Quiet telemetry window (hours)",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "How long (1-720 hours) a person with a telemetry token can have sessions uploaded without any "
        "session telemetry arriving before they are listed as gone quiet.",
    },
    "session_telemetry.inbox_limit_mib": {
        "label": "Telemetry inbox limit (MiB)",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "How much unprocessed session telemetry (64-32768 MiB, 512 by default) the inbox holds before the "
        "server asks clients to retry a second later. Raise it when the background worker cannot keep up at peak.",
    },
    "session_telemetry.purge_lock_timeout_seconds": {
        "label": "Private-session erase lock and statement limit (seconds)",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "Limit (1-600 s) for erasing a private session's raw telemetry: how long it waits for a row "
        "another operation holds, after which the background job runs again a minute later, and how long each "
        "delete statement of the final step may run (twice this value), after which the job uses up one of its attempts.",
    },
    "session_telemetry.claims_statement_timeout_s": {
        "label": "Identity claims query limit (seconds)",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "Limit (1-25 s, 10 by default) for each database query of an identity claims read (agnes admin "
        "telemetry claims); it also bounds the wait for a free database connection slot. Past it the read answers "
        "503 identity_claims_timeout.",
    },
    "session_telemetry.claims_read_timeout_s": {
        "label": "Identity claims read limit (seconds)",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "Limit (1-25 s, 20 by default) shared by all database queries of one identity claims read; each "
        "query gets at most what is left of it. Kept below the 30 s the CLI and the MCP tool wait.",
    },
    "session_analysis.corpora": {
        "label": "Conversations to analyse",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Which conversations to analyse: chat (web, Slack, Telegram, agent "
        "API), uploaded analyst sessions, or both. Empty means both.",
    },
    "session_analysis.interval": {
        "label": "Analyse every",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How often analysis runs, for example 1 day, 12h or 90m. A bare "
        "number means minutes. Between 5 minutes and 1 week. Wins over the "
        "legacy minutes setting.",
        "hidden": "tuning",
    },
    "session_analysis.interval_minutes": {
        "label": "Analyse every (legacy)",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "unit": "minutes",
        "help": "Older way to set how often analysis runs, in minutes, 5 to 10080. Use the interval setting instead.",
        "hidden": "duplicate",
    },
    "session_analysis.max_conversations_per_run": {
        "label": "Conversations per run",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "unit": "conversations",
        "help": "The most conversations analysed in one pass, per "
        "type. Each one is an AI call, so this caps spend "
        "per run. 1 to 10000.",
    },
    "session_analysis.quiet_minutes": {
        "label": "Wait after the last message",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "unit": "minutes",
        "help": "How long a chat conversation must be quiet before it is analysed. A longer wait merges "
        "bursts of one conversation into one AI call. 5 to 1440.",
        "hidden": "tuning",
    },
    "session_analysis.max_concurrent": {
        "label": "Parallel extractions",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "help": "How many analyses run at the same time, 1 to 32. Higher is "
        "faster but loads your AI provider's shared rate limit.",
        "hidden": "tuning",
    },
    "session_analysis.clustering.enabled": {
        "label": "Group conversations into topics",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Groups analysed conversations into topics. On by default. "
        "It needs the embeddings add-on installed, or the page just "
        "says so.",
    },
    "session_analysis.clustering.cold_refit_interval_days": {
        "label": "Days between full topic refits",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Topics are normally refitted from the current ones, so they "
        "stay stable. Every this many days they are refitted from scratch "
        "instead. 1 to 3650.",
        "hidden": "tuning",
    },
    "session_analysis.taxonomy.match_threshold": {
        "label": "How alike a Conversation Topic must be to keep its identity",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "After each refit, a new group of conversations keeps an existing "
        "Conversation Topic's name and history only if it is at least this similar. "
        "Lowering it merges different work into one Conversation Topic. 0.5 to 1.0.",
        "hidden": "tuning",
    },
    "session_analysis.taxonomy.retire_after_cold_refits": {
        "label": "Full refits before an unused Conversation Topic retires",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How many full refits in a row a Conversation Topic can go unmatched "
        "before it is retired. Until then it is paused and can come back. 1 to 100.",
        "hidden": "tuning",
    },
    "session_analysis.taxonomy.model": {
        "label": "Model for naming Conversation Topics",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Writes Conversation Topic names and groups them into Conversation Categories and Themes. Blank uses the session analysis model.",
        "hidden": "tuning",
    },
    "session_analysis.taxonomy.rename_check_below": {
        "label": "When to recheck a Conversation Topic's name",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "When a Conversation Topic's conversations have moved this far from where it was named, the next run asks whether the name still fits. 0.5 to 1.0.",
        "hidden": "tuning",
    },
    "session_analysis.taxonomy.max_name_fit_checks_per_run": {
        "label": "Conversation Topic name checks per run",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Most Conversation Topics one naming run checks because their name no longer matches their conversations; one AI call each. 0 to 100.",
        "hidden": "tuning",
    },
    "session_analysis.taxonomy.name_fit_below": {
        "label": "When a Conversation Topic's name needs checking",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "A Conversation Topic is checked when fewer than this share of its conversations' labels and summaries share a word with its name. 0 to 1.",
        "hidden": "tuning",
    },
    "session_analysis.taxonomy.name_fit_recheck_days": {
        "label": "Days between Conversation Topic name checks",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Days before a Conversation Topic that was named or checked is checked again. 1 to 365.",
        "hidden": "tuning",
    },
    "session_analysis.taxonomy.max_naming_calls_per_run": {
        "label": "Naming calls per run",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Most AI calls one naming run makes; the rest wait for the next run. 0 to 10000.",
        "hidden": "tuning",
    },
    "session_analysis.taxonomy.max_new_categories_per_run": {
        "label": "New Conversation Categories per run",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Most new Conversation Categories one run may add; more go to the closest existing one. 0 to 100.",
        "hidden": "tuning",
    },
    "session_analysis.taxonomy.max_new_themes_per_run": {
        "label": "New Conversation Themes per run",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Most new Conversation Themes one run may add; more go to the closest existing one. 0 to 50.",
        "hidden": "tuning",
    },
    "session_analysis.taxonomy.induction_max_topics": {
        "label": "Conversation Topics per grouping call",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Most Conversation Topics sent in one grouping call; above it they are grouped in batches. 20 to 5000.",
        "hidden": "tuning",
    },
    "session_analysis.taxonomy.naming_backfill_threshold": {
        "label": "Wait for embeddings before naming",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "While more than this share of analysed conversations still waits for an embedding, naming waits. 0.0 to 1.0.",
        "hidden": "tuning",
    },
    "session_analysis.hierarchy.enabled": {
        "label": "Show the Conversation Taxonomy on the page",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Shows every Theme, Category and Topic with its health on Session "
        "analysis, with what changed, renaming, moving, merging and retiring, and "
        "Theme, Topic and text search on Conversations. Off by default; while off, "
        "the taxonomy CLI commands and the agent tool refuse as well.",
    },
    "session_analysis.launch_date": {
        "label": "Launch date",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "The day this instance went live, as YYYY-MM-DD. The success history's "
        "Since launch range and new snapshots start here. Leave empty to start at the "
        "first analysed conversation.",
    },
    "session_analysis.snapshots.enabled": {
        "label": "Save session analysis snapshots",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Lets admins save a dated snapshot of adoption and success by Theme, "
        "compare two of them and export one as Markdown or CSV. Off by default.",
    },
    "session_analysis.correct_refusal.model": {
        "label": "Model for finding correct refusals",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Use the cheapest model this instance can call.",
        "hidden": "tuning",
    },
    "session_analysis.failure_issues.min_conversations": {
        "label": "Failing conversations before a report",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How many failing conversations about one tool or gap, within "
        "the window, before a report is filed. 1 to 10000.",
        "hidden": "tuning",
    },
    "session_analysis.failure_issues.min_users": {
        "label": "Different people before a report",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How many different people those conversations must come from. 1 to 1000.",
        "hidden": "tuning",
    },
    "session_analysis.failure_issues.window_days": {
        "label": "Days to look back for failures",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How many days back each daily run looks for failing conversations. 1 to 365.",
        "hidden": "tuning",
    },
    "session_analysis.failure_issues.max_sessions_per_update": {
        "label": "Conversations listed per report",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Most conversations a report's admin panel lists, newest first. 1 to 200.",
        "hidden": "tuning",
    },
    "session_analysis.brain_use.enabled": {
        "label": "Measure Brain definitions used and accepted",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Records which Brain definitions each analysed conversation got and whether the answer used them, in the same analysis call. Shown on Session analysis. Off by default.",
    },
    "session_analysis.sensitivity.enabled": {
        "label": "Rate sessions for sensitive content",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Rates each session for confidential, work-unrelated and personal data, and restricts or erases the ones that look risky. Off by default.",
    },
    "session_analysis.sensitivity.provider": {
        "label": "Who rates sessions",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Built-in rates on this instance's own model; HTTP calls an outside rating service.",
    },
    "session_analysis.sensitivity.builtin.scorer": {
        "label": "What scores sessions",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "For the built-in rater: the session analysis model (one paid call per piece), or the decision "
        "model set under Decision model (no LLM spend). Set each category's threshold for the decision model.",
    },
    "session_analysis.sensitivity.http.url": {
        "label": "Rating service address",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Address the rating request is posted to (https, or http for a host on your network). Its host "
        "must be on the LLM egress allowlist.",
    },
    "session_analysis.sensitivity.http.timeout_s": {
        "label": "Rating service timeout (seconds)",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Seconds one request may take. 1 to 600.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.http.retries": {
        "label": "Rating service retries",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Retries on 429, 5xx and network errors, with backoff. 0 to 10.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.http.gzip": {
        "label": "Compress rating requests",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Sends each request gzip-compressed (Content-Encoding: gzip), about a fifth of the size. "
        "Turn on only when the rating service accepts it. Off by default.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.actions.mnpi": {
        "label": "What happens to confidential company information",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Restrict hides the session from other people; erase also removes its content after the session ends and the hold passes; record only stores the rating; off ignores the category.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.actions.personal": {
        "label": "What happens to content unrelated to work",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Restrict hides the session from other people; erase also removes its content after the session ends and the hold passes; record only stores the rating; off ignores the category.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.actions.pii_high": {
        "label": "What happens to high-risk personal data",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Restrict hides the session from other people; erase also removes its content after the session ends and the hold passes; record only stores the rating; off ignores the category.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.actions.secrets": {
        "label": "What happens to keys and tokens",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Restrict hides the session from other people; erase also removes its content after the session ends and the hold passes; record only stores the rating; off ignores the category.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.erase_hold_days": {
        "label": "Days before an erased session's content is removed",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Days after the session ends. 1 to 3650.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.owner_reads_restricted": {
        "label": "People in a restricted session still read it",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "On by default.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.triggers.seal_chars": {
        "label": "Unrated characters that make a session due",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Also the size of each rated piece. 1000 to 200000.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.triggers.tail_after_minutes": {
        "label": "Minutes before a short unrated tail is rated",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "1 to 10080.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.triggers.quiet_minutes": {
        "label": "Minutes of quiet after which a session counts as ended",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "1 to 10080.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.triggers.min_tail_chars": {
        "label": "Smallest unrated tail rated on the time trigger",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "0 to 200000.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.error_after_attempts": {
        "label": "Failed ratings before a session gets an error mark",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "After that only a super admin reads it. 1 to 1000.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.concurrency": {
        "label": "Rating calls at once",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Provider calls a rating run makes at the same time. The model's or provider's rate limits bound how many help. 1 to 64.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.builtin.questions_version": {
        "label": "Version of the built-in questions",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Raise it after changing a question: raising the version re-asks pieces of sessions that are rated from now on; to re-rate stored sessions, run a backfill for their date range. 1 to 1000000.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.builtin.categories.mnpi.question": {
        "label": "Built-in question for confidential company information",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "What the model is asked about each piece. Leave blank for the shipped wording.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.builtin.categories.mnpi.threshold": {
        "label": "Score at which confidential company information applies",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "A score from 0 to 100.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.builtin.categories.mnpi.aggregate": {
        "label": "How pieces add up for confidential company information",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Highest piece, or the percent of text in pieces scoring 50 or more.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.builtin.categories.personal.question": {
        "label": "Built-in question for content unrelated to work",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "What the model is asked about each piece. Leave blank for the shipped wording.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.builtin.categories.personal.threshold": {
        "label": "Score at which content unrelated to work applies",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "A score from 0 to 100.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.builtin.categories.personal.aggregate": {
        "label": "How pieces add up for content unrelated to work",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Highest piece, or the percent of text in pieces scoring 50 or more.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.builtin.categories.pii_high.question": {
        "label": "Built-in question for high-risk personal data",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "What the model is asked about each piece. Leave blank for the shipped wording.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.builtin.categories.pii_high.threshold": {
        "label": "Score at which high-risk personal data applies",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "A score from 0 to 100.",
        "hidden": "tuning",
    },
    "session_analysis.sensitivity.builtin.categories.pii_high.aggregate": {
        "label": "How pieces add up for high-risk personal data",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Highest piece, or the percent of text in pieces scoring 50 or more.",
        "hidden": "tuning",
    },
    "session_analysis.findings.window_days": {
        "label": "Days each Topic check covers",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How many days of conversations each daily check covers; a finding closes itself once its condition has stayed clear this long. 1 to 365.",
        "hidden": "tuning",
    },
    "session_analysis.findings.low_success_gap_points": {
        "label": "Success gap that flags a Topic",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How many percentage points below the instance's success rate a Topic must sit. 1 to 100.",
        "hidden": "tuning",
    },
    "session_analysis.findings.low_success_min_conversations": {
        "label": "Conversations before a success check",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How many conversations a Topic needs within the window before its success rate is judged. 1 to 100000.",
        "hidden": "tuning",
    },
    "session_analysis.findings.low_success_min_users": {
        "label": "People before a success check",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How many different people those conversations must come from. 1 to 10000.",
        "hidden": "tuning",
    },
    "session_analysis.findings.low_success_min_behavioral_share": {
        "label": "Share of failures that are behavioural",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How much of a Topic's failure must be misunderstanding, incomplete or poor answers rather than technical errors. 0.0 to 1.0.",
        "hidden": "tuning",
    },
    "session_analysis.findings.missing_knowledge_min_signals": {
        "label": "Missing-knowledge signals that flag a Topic",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How many times, within the window, conversations in a Topic ran into knowledge the organisation had not written down. 1 to 100000.",
        "hidden": "tuning",
    },
    "session_analysis.findings.missing_knowledge_min_users": {
        "label": "People missing knowledge before a flag",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How many different people those signals must come from. 1 to 10000.",
        "hidden": "tuning",
    },
    "session_analysis.findings.teaching_rate_multiple": {
        "label": "Teaching rate that flags a Topic",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How many times the instance's rate of people teaching or correcting the assistant, per conversation, a Topic must reach. 1 to 100.",
        "hidden": "tuning",
    },
    "session_analysis.findings.teaching_min_users": {
        "label": "People teaching before a flag",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How many different people must have taught or corrected the assistant in the Topic. 1 to 10000.",
        "hidden": "tuning",
    },
    "session_analysis.skill_proposals.enabled": {
        "label": "Draft skills for failing Topics",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "After each Topic check, decide for every Topic where work keeps failing whether a missing procedure is the cause and, if so, draft a skill for an admin to review on the Improvement page. Nothing is applied. One LLM call per flagged Topic. Off by default.",
    },
    "session_analysis.skill_proposals.apply": {
        "label": "Check and publish drafted skills",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "Run each drafted skill on the default agent with and without it, inside the daily check budget, and let an admin publish an approved one to the Store for the groups they pick. Nothing is published without an admin. Off by default.",
    },
    "session_analysis.findings.agent.gap_points": {
        "label": "Success gap that flags an agent",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How many percentage points below the rest of the instance, on the same Topics, an agent's success rate must sit. 1 to 100.",
        "hidden": "tuning",
    },
    "session_analysis.findings.agent.min_conversations": {
        "label": "Conversations before an agent check",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How many of an agent's conversations, within the window, are needed before its success rate is judged. 1 to 100000.",
        "hidden": "tuning",
    },
    "session_analysis.findings.agent.min_users": {
        "label": "People before an agent check",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How many different people those conversations, and the failures behind an Instruction Proposal, must come from. 3 to 10000; never fewer than 3.",
        "hidden": "tuning",
    },
    "session_analysis.findings.agent.min_behavioral_share": {
        "label": "Share of an agent's failures that are behavioural",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How much of an agent's failure must be misunderstanding, incomplete or poor answers. 0.0 to 1.0.",
        "hidden": "tuning",
    },
    "session_analysis.findings.agent.min_topics": {
        "label": "Topics an agent's failures must span",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How many Conversation Topics an agent's failures must span before an Instruction Proposal is considered; failures in one Topic are a skill question. 2 to 1000.",
        "hidden": "tuning",
    },
    "session_analysis.findings.agent.min_failures_per_topic": {
        "label": "Failures that count a Topic",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "How many of an agent's behavioural failures a Topic needs before it counts towards that span. 1 to 100000.",
        "hidden": "tuning",
    },
    "session_analysis.findings.agent.max_person_share": {
        "label": "Largest share one person may hold",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "The largest share of an agent's failures one person may account for before an Instruction Proposal is considered; above it, the behaviour is that person's preference. 0.05 to 0.333; never above a third.",
        "hidden": "tuning",
    },
    "wallet.enabled": {
        "label": "Let AI agents buy things",
        "area": "costs",
        "group": "Agent wallet",
        "tier": "basic",
        "help": "Agents can pay for data and services from a wallet you fund.",
        "control": "toggle",
        "essential": 15,
    },
    "wallet.network": {
        "label": "Wallet network",
        "area": "costs",
        "group": "Agent wallet",
        "tier": "basic",
        "help": "Which network the next wallet uses: the test network with test USDC, or the "
        "live network with real USDC. The existing wallet keeps its network.",
        "control": "radio",
        "essential": 16,
    },
    "wallet.intent_check_enabled": {
        "label": "Check purchases match the task",
        "area": "costs",
        "group": "Agent wallet",
        "tier": "advanced",
        "help": "Before signing, checks that each purchase matches the task in its "
        "spending mandate and refuses a mismatch. On by default.",
    },
    "wallet.authorization_validity_seconds": {
        "label": "Payment authorization lifetime",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long a signed payment authorization stays valid, in seconds.",
    },
    "wallet.reserved_lease_seconds": {
        "label": "Reserved purchase hold time",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long a reserved purchase holds its amount before it is released, in seconds.",
    },
    "wallet.duplicate_window_seconds": {
        "label": "Duplicate request window",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "seconds",
        "help": "Time window, in seconds, in which an identical request to the same merchant counts as a duplicate.",
    },
    "wallet.max_purchase_usd": {
        "label": "Largest single purchase",
        "area": "costs",
        "group": "Agent wallet",
        "tier": "basic",
        "unit": "USD",
        "help": "The most a single purchase may cost, in USD, across the whole instance.",
        "control": "text",
        "essential": 17,
    },
    "wallet.request_timeout_seconds": {
        "label": "Purchase request timeout",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long to wait for the outgoing purchase request before giving up, in seconds.",
    },
    "wallet.low_balance_usd": {
        "label": "Low wallet balance alert",
        "area": "costs",
        "group": "Agent wallet",
        "tier": "basic",
        "unit": "USD",
        "help": "The wallet is flagged as low when its balance falls below this amount, in USD.",
        "control": "text",
        "essential": 18,
    },
    "wallet.unresolved_alert_minutes": {
        "label": "Unresolved purchase alert after",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "minutes",
        "help": "How many minutes a signed purchase can stay unresolved before an alert is raised.",
    },
    "wallet.reconciliation_stale_minutes": {
        "label": "Reconciliation delayed after",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "minutes",
        "help": "Reconciliation is shown as delayed when the last check is older than this many minutes.",
    },
    "wallet.attention_window_days": {
        "label": "Flag unexplained outflows for",
        "area": "costs",
        "group": "Agent wallet",
        "tier": "advanced",
        "unit": "days",
        "help": "How many days unexplained outflows stay flagged for attention on the wallet overview.",
    },
    "wallet.intent_check_timeout_seconds": {
        "label": "Intent check timeout",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long to wait for the purchase intent check to answer, in seconds.",
    },
    "wallet.discovery_url": {
        "label": "Service catalog URL",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "help": "Public https address of the catalog of payable services. It is copied "
        "hourly while the wallet is on, and agents search it. Needs no "
        "credentials.",
    },
    "wallet.access_call_timeout_seconds": {
        "label": "Purchased access call timeout",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long one tool call through a purchased access may take, in seconds.",
    },
    "wallet.access_provision_timeout_seconds": {
        "label": "Access activation check timeout",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long to wait when checking a newly bought access before it is activated, in seconds.",
    },
    "wallet.access_max_result_bytes": {
        "label": "Largest purchased access result",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "MiB",
        "display_scale": 1048576,
        "help": "The largest tool result, in bytes, that a purchased access call hands back to the caller.",
    },
    "wallet.access_max_receive_bytes": {
        "label": "Largest merchant response",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "MiB",
        "display_scale": 1048576,
        "help": "The most data, in bytes, accepted from the merchant for one response of a purchased access call.",
    },
    "wallet.access_rate_limit_per_minute": {
        "label": "Purchased access calls per minute",
        "area": "costs",
        "group": "Agent wallet",
        "tier": "advanced",
        "unit": "calls/minute",
        "help": "How many calls per minute one person and their agents can make through one purchased access.",
    },
    "wallet.access_expiry_notice_hours": {
        "label": "Notify before access expires",
        "area": "costs",
        "group": "Agent wallet",
        "tier": "advanced",
        "unit": "hours",
        "help": "How many hours before a purchased access expires its managers are notified.",
    },
    "wallet.access_low_balance_usd": {
        "label": "Low purchased access balance",
        "area": "costs",
        "group": "Agent wallet",
        "tier": "advanced",
        "unit": "USD",
        "help": "A purchased access is flagged as low when the merchant reports a balance below this amount, in USD.",
    },
    "wallet.access_balance_poll_minutes": {
        "label": "Check access balance every",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "minutes",
        "help": "How often, in minutes, the balance of each active purchased access is checked.",
    },
    "wallet.access_recovery_retention_days": {
        "label": "Keep recovery copies for",
        "area": "costs",
        "group": "Agent wallet",
        "tier": "advanced",
        "unit": "days",
        "help": "How many days an encrypted recovery copy of a purchase response is kept when setup did not finish.",
    },
    "wallet.access_usage_unknown_after_seconds": {
        "label": "Mark call outcome unknown after",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "seconds",
        "help": "A call that was sent but has no recorded outcome shows as unknown in usage after this many seconds.",
    },
    "wallet.access_operation_lease_seconds": {
        "label": "Provisioning slot hold time",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long a purchase, renewal or re-setup holds a purchased access's single setup slot, in seconds.",
    },
    "wallet.export_max_concurrent": {
        "label": "Parallel CSV exports",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "exports",
        "help": "How many wallet CSV exports can run at once. Extra requests are refused until one finishes.",
    },
    "wallet.export_timeout_seconds": {
        "label": "CSV export timeout",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "seconds",
        "help": "The longest a wallet CSV export waits on a slow database read or "
        "stalled download before it is cut off, in seconds.",
    },
    "wallet.reconciliation_urgent_minutes": {
        "label": "Reconciliation urgent after",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "minutes",
        "help": "Minutes the wallet's payment check can fall behind before it is flagged as urgent.",
    },
    "graph.enabled": {
        "label": "Turn on node graph",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "basic",
        "help": "Turns on the node graph, which extracts facts and relationships from your "
        "Collections documents, each backed by a source quote. Off by default.",
        "control": "toggle",
        "essential": 24,
    },
    "graph.visibility_mode": {
        "label": "Who can see a graph node",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "When a graph node is visible: if any of its supporting documents is "
        "readable (default), or only if all of them are, which hides more.",
    },
    "graph.source_anchors": {
        "label": "Use artifacts and tables as graph evidence",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "Lets a graph claim cite a source such as an artifact, a table or a metric instead of a document. Each read checks whether the "
        "person may open that source. While SharePoint permissions are read per document it stays off unless "
        "artifacts and tables as graph evidence with per-document permissions is turned on too. Off, claims already "
        "written this way are hidden from everyone.",
        "control": "toggle",
    },
    "graph.record_route": {
        "label": "Fill the graph from tables, metrics and artifacts",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "An hourly sweep records tables, metrics and artifacts in the graph, and which artifact uses which "
        "table or metric, with no LLM call. Needs artifacts and tables as graph evidence turned on too. Off, the "
        "sweep does nothing and what it already wrote stays.",
        "control": "toggle",
    },
    "graph.source_anchors_document_mode": {
        "label": "Use artifacts and tables as graph evidence with per-document permissions",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "Lets artifacts and tables be graph evidence while SharePoint permissions are read per document. Each "
        "read still checks whether the person may open the source. Needs artifacts and tables as graph evidence "
        "turned on too. Leave it off until the faster facets and type map for per-document permissions are "
        "released: until then the Knowledge Map can fail for people who can open most documents. Off, claims "
        "evidenced this way are hidden from everyone while permissions are read per document.",
        "control": "toggle",
    },
    "graph.exact_answers": {
        "label": "Exact answers from the graph",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "Exact counts, sums, averages and medians, worked out only over what each person can read. Off, the "
        "REST route, the CLI command and the agent tool answer as if they don't exist. Refused while SharePoint "
        "permissions are read per document, unless exact answers in document mode are on too.",
        "control": "toggle",
    },
    "graph.exact_answers_document_mode": {
        "label": "Exact answers when permissions are read per document",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "Lets exact answers work while SharePoint permissions are read per document, each number worked out "
        "over the files that person can open. Needs exact answers from the graph on. They're still refused while "
        "the graph's visibility mode is all evidence, because that check doesn't finish in time. A first answer "
        "about a large subject can take too long and work on a retry. Off, exact answers are refused in this mode.",
        "control": "toggle",
    },
    "graph.typed_values": {
        "label": "Typed numbers, dates and lists in the graph",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "Numbers, dates and lists the ontology declares are also stored as typed values, so graph search and "
        'exact answers can filter on a date range or a list item, and "$1,200" counts as 1200. Values in different '
        "units are never added together. Off, values stay as text, exact answers refuse those filters, and search "
        "reads them as plain values, as before. Facts stored before "
        "this was turned on need a one-off rebuild.",
        "control": "toggle",
    },
    "graph.document_status": {
        "label": "Mark facts from drafts as provisional",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "Every fact keeps the status of the document it came from. A fact from a draft shows as provisional, a "
        "final value wins over a provisional one, and exact answers leave provisional values out and say how many. "
        "Off, document status is ignored.",
        "control": "toggle",
    },
    "graph.facet_types": {
        "label": "Library filter types",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "control": "chips",
        "help": "Node types the Library filter menu lists by default, at most 12. "
        "Empty means the first four types of the ontology that are not person types.",
    },
    "graph.document_status_attributes": {
        "label": "Document status attributes",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "control": "chips",
        "help": "Attributes of a document's own node that hold its status, used when the source reports none. "
        "Empty means document_status, doc_status and status.",
    },
    "graph.document_status_routes": {
        "label": "Where document status comes from",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "control": "chips",
        "help": "Any of source, node, status_line, heading and filename. Each ingest and extraction pass counts how many "
        "documents each one marked, so drop one that marks final documents by mistake. Empty means all five.",
    },
    "graph.provisional_document_statuses": {
        "label": "Provisional document statuses",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "control": "chips",
        "help": "Words that make a document's status provisional, matched as whole words in any case. Empty means "
        "draft, proposed and superseded.",
    },
    "graph.aggregate_max_concurrent": {
        "label": "Exact answers running at once",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "How many exact-answer reads one server process runs at once. Past this, a caller is told it's busy "
        "straight away, with no queue. Each read holds one database connection for up to 20 seconds.",
    },
    "graph.record_skills_memory": {
        "label": "Add skills and organisational memory to the graph",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "The hourly sweep also records skills and organisational memory items, and which tables and metrics each "
        "one mentions, with no LLM call. Personal memory and chats never enter. Needs the sweep above turned on too. "
        "Off, the sweep skips them and what it already wrote is hidden from everyone. Once any such record exists, "
        "admins' graph reads get slower and corrections narrow to what the admin can read, which can pass the time "
        "limit on a large graph. Turning it off does not undo that until `agnes admin graph records remove` has run "
        "for skill and for memory.",
        "control": "toggle",
    },
    "graph.record_unknown_sources": {
        "label": "Say which dependents the graph doesn't record",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "When a graph answer about relationships includes a table or a metric, it also says that data apps and "
        "pipelines outside {brand} are not recorded, so whether any of them depends on it is unknown. Without this, "
        'agents can read their absence as "nothing depends on it".',
        "control": "toggle",
    },
    "graph.record_organisations": {
        "label": "Add organisations from an entity list",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "The hourly sweep also records one organisation per row of the entity list named below, keyed by the "
        "row's id, so two organisations with the same name stay apart. A skill or organisational memory item that "
        "names exactly one row is linked to it; a name that matches two rows links to neither and goes on the review "
        "list. Only the id and name columns are read, with no LLM call. People see these organisations only if they "
        "may read the list table. Needs the sweep above turned on too. Off, the sweep skips the list and what it "
        "already wrote is hidden from everyone.",
        "control": "toggle",
    },
    "graph.organisation_list_table": {
        "label": "Entity list table",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "The registered table whose rows are the organisations the graph knows, such as a CRM accounts "
        "table. It can't be an internal table or one with an access policy, because everyone who may read the table "
        "sees every organisation on it. Attaching a policy later hides them at once.",
    },
    "graph.organisation_list_id_column": {
        "label": "Entity list id column",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "The column that identifies a row. Two rows with the same name stay two organisations by it.",
    },
    "graph.organisation_list_name_column": {
        "label": "Entity list name column",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "The column holding the organisation's name. It's the only text from the table that enters the graph.",
    },
    "graph.library_read_timeout_s": {
        "label": "Library graph query time limit",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long each Library graph query (the type map's node count, its edge count, and the "
        "facets) may run before it is cancelled and the caller gets a timeout error.",
    },
    "sharepoint.read_model": {
        "label": "How SharePoint access is decided",
        "area": "privacy",
        "group": "Document permissions",
        "tier": "advanced",
        "help": "Under the collection model SharePoint content is shown to the readers of the collection it "
        "sits in. The document model judges each document by its own SharePoint permissions, on top of the "
        "collection grant; a library whose permissions were not read recently is hidden. "
        "{brand} does not enforce SharePoint's restricted site access or restricted content discovery: a file "
        "on such a site is readable in {brand} by everyone its own permissions name. Confirm with the tenant's "
        "IT that neither policy is used before you switch to document. "
        "A site that defines a custom permission level without Open Items is not hidden: SharePoint may report "
        "that level as read, and {brand} may then let its holders read the content. The connection panel lists "
        "such sites; discuss how the level is used with the tenant's IT before you switch. "
        "Switching to the document model is refused until every document's origin has been classified.",
        "control": "radio",
        "option_labels": {
            "collection": ["Collection model", "The current behavior. Keep it until the document model is complete"],
            "document": [
                "Document model",
                "Each SharePoint document is shown to the people its SharePoint permissions name",
            ],
        },
    },
    "acl_sync.guarantee_mode": {
        "label": "Document permission safety",
        "area": "privacy",
        "group": "Document permissions",
        "tier": "basic",
        "help": "How strictly {brand} avoids showing a document to someone who can't open it in SharePoint.",
        "control": "radio",
        "option_labels": {
            "must_not": ["Strict", "When unsure, hide the document. Recommended"],
            "should_not": ["Best effort", "Fewer hidden documents, small risk of showing one"],
        },
        "essential": 37,
    },
    "acl_sync.max_stale_hours": {
        "label": "Suspend stale grants after",
        "area": "privacy",
        "group": "Document permissions",
        "tier": "advanced",
        "unit": "hours",
        "help": "In strict mode, how many hours a failed permission sync may leave "
        "copied grants in place before they are suspended.",
    },
    "acl_sync.interval_hours": {
        "label": "Re-read permissions every",
        "area": "privacy",
        "group": "Document permissions",
        "tier": "advanced",
        "unit": "hours",
        "help": "How often SharePoint permissions are re-read, in hours. A removed "
        "permission can take up to this long to reach {brand}.",
    },
    "acl_sync.sweep_interval_days": {
        "label": "Full folder sweep every",
        "area": "server",
        "group": "Privacy & data kept",
        "tier": "advanced",
        "unit": "days",
        "help": "Days between full folder sweeps that find folders with broken permission inheritance, per connection.",
    },
    "extraction.schedule": {
        "label": "Document crawl schedule",
        "area": "knowledge",
        "group": "SharePoint & extraction",
        "tier": "basic",
        "help": "When documents are crawled, for example every 6h, daily 03:00 or a cron "
        "line, in UTC. Empty means no scheduled crawl. Admins can still run one by "
        "hand.",
        "control": "text",
        "essential": 22,
    },
    "extraction.concurrency": {
        "label": "Parallel extraction jobs",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "jobs",
        "help": "How many extraction jobs run at the same time across all connections. 1 runs them one after another.",
    },
    "extraction.timeout_s": {
        "label": "Crawl run time limit",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "seconds",
        "help": "The longest one background crawl may run, 60 to 86400 seconds. It then stops, saves "
        "progress and the next run resumes. A folder reindex has its own limit.",
    },
    "extraction.folder_reindex_timeout_s": {
        "label": "Folder reindex time limit",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "seconds",
        "help": "The longest one folder reindex may run, 60 to 86400 seconds. Two reindexes run at a time, "
        "so a long limit can keep other people's reindexes waiting.",
    },
    "extraction.stall_after_s": {
        "label": "Report a run stalled after",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "seconds",
        "help": "A running crawl is shown as stalled when its last checkpoint is older than this many seconds.",
    },
    "extraction.retry_replay_budget_s": {
        "label": "Failed-file replay time limit",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "seconds",
        "help": "The longest one SharePoint sync run spends retrying files that failed before it reads new changes, "
        "60 to 86400 seconds. Retries resume with the files tried longest ago on the next run.",
    },
    "extraction.crawl_overdue_alert_hours": {
        "label": "Alert when a crawl is overdue by",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "hours",
        "help": "Admins get an inbox item when a SharePoint connection has gone this many hours past its "
        "scheduled crawl without one completing, 1 to 720.",
    },
    "extraction.crawler.concurrency": {
        "label": "Files in flight per crawl",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "files",
        "help": "How many files one crawl processes at once, 1 to 64. Higher is faster but uses more worker memory.",
    },
    "extraction.crawler.max_file_mb": {
        "label": "Largest file to index",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "MB",
        "help": "Files larger than this are skipped and listed as oversize in the run report, 0 to 10240. "
        "0 means no limit.",
    },
    "extraction.crawler.item_timeout_s": {
        "label": "Per-file conversion time",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "seconds",
        "help": "Base time one file may take to convert, 0 to 1800. Each file gets this plus 20 seconds "
        "per MB, up to 30 minutes, then counts as failed. 0 turns the limit off.",
    },
    "extraction.crawler.convert_child_memory_limit_mb": {
        "label": "Converter memory headroom",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "MB",
        "help": "Extra memory in MB each document converter "
        "may use on top of the worker's own footprint. "
        "Not an absolute limit.",
    },
    "extraction.crawler.convert_child_max_rss_mb": {
        "label": "Converter memory ceiling",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "MB",
        "help": "Absolute memory ceiling in MB for one document converter. A converter that goes over is stopped.",
    },
    "extraction.crawler.convert_spares_per_slot": {
        "label": "Standby converters per slot",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "help": "How many standby document converters each slot "
        "keeps ready, so a crashed one can be replaced "
        "without waiting.",
    },
    "extraction.ooxml_max_uncompressed_mb": {
        "label": "Largest Office file to open",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "MB",
        "help": "Total unpacked size, media included, of a Word, PowerPoint or Excel file that "
        "document conversion will open. Bigger files are refused. 0 turns the check off.",
    },
    "extraction.chat_extraction_memory_mb": {
        "label": "Memory for reading large chat documents",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "unit": "MB",
        "help": "Memory limit for reading text from a document too large to attach to a chat. "
        "Over the limit, the reading stops instead of the server. 0 means no limit.",
    },
    "extraction.webhook_min_interval_s": {
        "label": "Min gap between change-triggered crawls",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "seconds",
        "help": "Minimum seconds between crawls of one SharePoint connection "
        "started by change notifications; later ones wait, they are "
        "never dropped.",
    },
    "extraction.image_transcription.enabled": {
        "label": "Transcribe images with AI",
        "area": "knowledge",
        "group": "SharePoint & extraction",
        "tier": "basic",
        "help": "Sends supported images to the configured AI provider to read their text. "
        "On by default. Turning it off takes effect on the next image without a restart.",
        "control": "toggle",
    },
    "extraction.scan_ocr.enabled": {
        "label": "Read scanned PDFs with AI",
        "area": "knowledge",
        "group": "SharePoint & extraction",
        "tier": "basic",
        "help": "Sends the pages of a PDF without a text layer to the configured AI provider, which costs money "
        "per page. On by default where a model credential exists. Turning it off takes effect on the next file.",
        "control": "toggle",
    },
    "extraction.scan_ocr.daily_spend_cap_usd": {
        "label": "Scan OCR daily spend cap",
        "area": "knowledge",
        "group": "SharePoint & extraction",
        "tier": "basic",
        "unit": "USD",
        "help": "Most scanned-PDF reading may spend in one UTC day; 25 when unset, 0 stops it. At this "
        "amount scanned documents wait until the next day or until you raise it. Needs the Postgres app-state "
        "backend: on DuckDB an unset amount leaves scan OCR uncapped and an amount set stops it.",
    },
    "extraction.facts.enabled": {
        "label": "Extract facts from documents (deprecated)",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "basic",
        "help": "Deprecated: kept until the ontology search map replaces it. Extracts facts from "
        "documents using AI under your ontology. Off by default because this "
        "is the one step that spends AI tokens on every document.",
        "control": "toggle",
        "essential": 23,
    },
    "extraction.facts.concurrency": {
        "label": "Documents extracted in parallel",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "documents",
        "help": "How many documents are fact-extracted at the same time, 1 to 64. "
        "Lower it if your AI provider rate-limits you.",
    },
    "extraction.facts.model": {
        "label": "Fact extraction model",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "help": "AI model for fact extraction only: a tier name such as haiku, sonnet or "
        "opus, or an exact model ID. Empty uses the general extraction model.",
    },
    "extraction.facts.stream_every": {
        "label": "Extract while crawling every",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "files",
        "help": "Starts a fact pass while a crawl is still running, after this "
        "many files are ingested. 0 means only run after the crawl "
        "finishes.",
    },
    "extraction.facts.max_documents_per_pass": {
        "label": "Documents per fact pass",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "basic",
        "unit": "documents",
        "help": "Most documents one fact pass reads, whatever started it. Past this it "
        "stops and reports how many are left. 0 means no limit.",
    },
    "extraction.facts.spend_cap_enabled": {
        "label": "Daily spend cap",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "basic",
        "help": "Turns on the daily spend cap below. With no amount set the cap is 50 US dollars a day.",
        "control": "toggle",
    },
    "extraction.facts.daily_spend_cap_usd": {
        "label": "Daily spend cap amount",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "basic",
        "unit": "USD",
        "help": "Most fact extraction may spend in one UTC day; 50 when unset, 0 for no cap. At this "
        "amount it stops until the next day or until you raise it.",
    },
    "extraction.facts.table_relationships_enabled": {
        "label": "Relationships from table rows",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "help": "Reads a table row as a statement, so a row naming both ends of an "
        "ontology relationship yields that relationship, quoting the row.",
        "control": "toggle",
    },
    "extraction.facts.table_row_edges_enabled": {
        "label": "Revised table row rule",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "help": "Reads table rows with the revised rule: a negative or not-adopted relationship only when "
        "the text says so, and the one fitting relationship otherwise.",
        "control": "toggle",
    },
    "extraction.facts.table_reask_enabled": {
        "label": "Ask again about short table replies",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "help": "Asks once more about a table part whose reply ties under half the rows that can state a fact.",
        "control": "toggle",
    },
    "extraction.facts.table_reask_max_per_document": {
        "label": "Table re-asks per document",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "unit": "parts",
        "help": "Most table parts of one document asked again.",
    },
    "extraction.facts.table_reask_max_per_run": {
        "label": "Table re-asks per pass",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "unit": "parts",
        "help": "Most table parts asked again in one extraction pass.",
    },
    "extraction.facts.attribute_detail_enabled": {
        "label": "Attribute types and allowed values",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "help": "Shows the model each attribute's type, allowed values and description, "
        "and counts values outside the allowed ones in the run report.",
        "control": "toggle",
    },
    "extraction.facts.coverage_manifest_enabled": {
        "label": "Coverage manifest",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "help": "Records, for each extracted document, the table rows and the amounts, ids and "
        "names no kept fact holds, as positions only, and counts them in the run report.",
        "control": "toggle",
    },
    "extraction.facts.coverage_second_pass_enabled": {
        "label": "Coverage second pass",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "help": "Makes one more model call for each document, over only the table rows and amounts its "
        "first pass left unheld, and merges what it finds. Needs a second pass spend cap.",
        "control": "toggle",
    },
    "extraction.facts.coverage_second_pass_max_usd": {
        "label": "Second pass spend cap",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "unit": "USD",
        "help": "Most the coverage second pass may spend in one extraction pass. 0 runs no second pass.",
    },
    "extraction.facts.table_part_rows": {
        "label": "Rows per table part",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "unit": "rows",
        "help": "Most table rows read in one call while long tables are read in parts.",
    },
    "extraction.facts.table_part_chars": {
        "label": "Characters per table part",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "unit": "characters",
        "help": "Most characters of table rows read in one call, so wide rows are cut sooner.",
    },
    "extraction.facts.empty_reply_min_chars": {
        "label": "Empty reply check from",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "unit": "characters",
        "help": "Shortest document whose reply with no facts counts as a failure while empty replies are retried.",
    },
    "extraction.facts.run_timeout_s": {
        "label": "Fact pass time limit",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "seconds",
        "help": "Time budget for one fact pass, in seconds. It stops between "
        "documents, keeps finished work and the next pass resumes.",
    },
    "extraction.facts.concurrency_passes": {
        "label": "Parallel fact passes",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "passes",
        "help": "The most parallel parts one fact extraction run can split "
        "into. Also limited by how many documents are waiting.",
    },
    "extraction.facts.transport": {
        "label": "Request mode",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "help": "How extraction calls are sent: immediately, or in batches at half "
        "the price with hours of delay and no per-minute limit.",
        "option_labels": {
            "sync": ["Right away", ""],
            "batch": ["In batches", "Half the price, hours of delay"],
        },
    },
    "extraction.facts.retry_mode": {
        "label": "Corrective retry",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "help": "When to retry once after a quote fails verification: only when it "
        "still fails after repair (default), never (cheapest), or always.",
        "option_labels": {
            "on_gate_fail": ["Only if still failing after repair", ""],
            "off": ["Never", "Cheapest"],
            "always": ["Always", ""],
        },
    },
    "extraction.facts.cache_user_turn": {
        "label": "Cache document for retry",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "help": "Caches each document for the retry so resending it costs "
        "about a tenth. Off by default, as caching itself has a cost.",
    },
    "extraction.facts.provider": {
        "label": "Fact extraction provider",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "help": "Which AI provider handles fact extraction: follow the instance's "
        "main AI provider (default), or pin Anthropic or Google Vertex.",
        "option_labels": {
            "inherit": ["Same as the main AI provider", ""],
            "anthropic": ["Anthropic", ""],
            "vertex": ["Google Cloud (Vertex AI)", ""],
        },
    },
    "extraction.facts.vertex_region": {
        "label": "Vertex AI region",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "help": "Which Google Vertex AI region fact extraction uses. Quotas are "
        "per region, so pinning different regions can raise total "
        "throughput.",
    },
    "features.agent_instruction_proposals": {
        "label": "Flag agents that need attention",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "The daily Topic check also lists named agents whose conversations keep failing across Topics, and whether each could get an Instruction Proposal. A finding changes nothing by itself. Needs Topic findings on. Off by default.",
        "control": "toggle",
    },
    "features.package_quality_report": {
        "label": "Quality reports on data packages",
        "area": "data",
        "group": "Stack & packages",
        "tier": "advanced",
        "help": "Package pages show the score your own quality tool sent, with the full report on click. "
        "Packages without a report say Not scored yet. Off, reports are kept but not shown.",
        "control": "toggle",
    },
    "features.stack_auto_membership": {
        "label": "Add granted items automatically",
        "area": "data",
        "group": "Stack & packages",
        "tier": "basic",
        "help": "On: every granted item is in a person's stack right away, and "
        "subscribing only controls local download. Off: people must "
        "subscribe to optional items.",
        "control": "toggle",
        "essential": 20,
    },
    "features.home_dashboard_enabled": {
        "label": "Home page",
        "area": "look",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "A Home page with what needs each person, their meetings and their agents' results. "
        "Left unset, it comes with the new look. Off: people land in Chat.",
        "control": "toggle",
    },
    "features.home_focus_layout": {
        "label": "Home in one column",
        "area": "look",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Home opens with one sentence about the week over the moving colour, then what needs each "
        "person, what their agents are working on and what is coming up, their numbers shaped by their "
        "data, and the week's agent work as a timeline. Off: the classic Home.",
        "control": "toggle",
    },
    "features.home_focus_layout_groups": {
        "label": "Home in one column for these groups",
        "area": "look",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "While Home in one column is on, only members of these groups get it; everyone else keeps "
        "the classic Home. Empty means everyone.",
    },
    "features.home_semantic_metric_numbers": {
        "label": "Metrics on Home",
        "area": "look",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Lets people pin the metrics defined in the semantic layer to Home as live numbers, "
        "each computed with the person's own access. On by default; every view of a pinned metric runs "
        "its SQL, so turn it off where those warehouse queries cost too much. Needs Home and Artifacts on.",
        "control": "toggle",
    },
    "features.new_look": {
        "label": "New look",
        "area": "look",
        "group": "Navigation & home",
        "tier": "advanced",
        "help": "Off: nobody gets it. Preview: each person can try it with ?look=next. On: everyone gets it. "
        "It includes the Home page unless Home page is set on its own.",
        "control": "seg",
        "option_labels": {"off": ["Off", ""], "preview": ["Preview", ""], "on": ["On", ""]},
    },
    "features.artifacts_apps_merged_enabled": {
        "label": "Apps inside Artifacts",
        "area": "look",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Lists apps in Artifacts with Kind and Hosting filters. Off: Apps keeps its own page.",
        "control": "toggle",
    },
    "features.plugins_destination_enabled": {
        "label": "Plugins page",
        "area": "look",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Skills, plugins and connections get their own page; the Library keeps data and knowledge.",
        "control": "toggle",
    },
    "features.knowledge_enabled": {
        "label": "Brain page",
        "area": "look",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "The semantic layer, decisions and company memory get one place, Brain; the Library keeps data and files.",
        "control": "toggle",
    },
    "features.library_knowledge_map": {
        "label": "Knowledge map in Library",
        "area": "knowledge",
        "group": "Library",
        "tier": "advanced",
        "help": "A map of what {brand} knows at the top of the Library. Needs the Knowledge Graph on.",
        "control": "toggle",
    },
    "features.news_enabled": {
        "label": "Product news page",
        "area": "look",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "A page with news about {brand} for everyone.",
        "control": "toggle",
    },
    "features.metric_governance_enabled": {
        "label": "Metric governance",
        "area": "knowledge",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Metric approvals, the Metrics catalog and verified numbers in Artifacts. Off by default.",
        "control": "toggle",
    },
    "features.certified_query_mcp_inputs": {
        "label": "MCP inputs in certified queries",
        "area": "knowledge",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "A certified query may declare read-only MCP tool calls as named inputs its SQL reads. "
        "Certifying and the daily check call them as the query owner. Needs metric governance. Off by default.",
        "control": "toggle",
    },
    "features.agnes_features": {
        "label": "{brand} features pages",
        "area": "look",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Pages that explain what {brand} can do and what is new, reached from the Help menu. Off by default.",
        "control": "toggle",
    },
    "features.agent_workflows": {
        "label": "Agentic workflows",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Lets people write, validate and list workflows: processes in a declarative language stored as "
        "Artifacts, with email, Jira, data and web reads, rework loops, other people's agents and phone calls. "
        "Needs Artifacts. Off by default.",
    },
    "features.agent_workflows_engine": {
        "label": "Workflows engine only",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Runs workflows (schedules, actions, signed triggers) while agentic workflows stay hidden: "
        "people get 404, admins see only service workflows. Off by default.",
    },
    "features.desktop_app_download": {
        "label": "macOS app download",
        "area": "look",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Lets signed-in people download the Agnes app for macOS that ships with this server, from How it works "
        "and with agnes desktop download. Off by default.",
        "control": "toggle",
    },
    "features.marketplace_manifest_dir": {
        "label": "Marketplace manifest folder",
        "area": "knowledge",
        "group": "Marketplace & Store",
        "tier": "advanced",
        "help": "Lets a registered marketplace read its manifest from a folder of its repository instead of "
        "the root, set with agnes admin marketplace set-manifest-dir. Off by default.",
        "control": "toggle",
    },
    "features.knowledge_digests_enabled": {
        "label": "Show knowledge digests page",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Shows the knowledge digests admin page and its menu entry. "
        "Off by default. Digests themselves keep working either "
        "way.",
    },
    "features.contribute_skill_enabled": {
        "label": "Show paste-a-skill page",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "help": "Shows the page for pasting a skill file to publish it. Off "
        "by default. The Library's skill builder is the supported "
        "way.",
    },
    "features.chat_stream_block_sealing": {
        "label": "Incremental answer rendering",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "help": "Renders a streaming chat answer more efficiently, finishing "
        "each closed block once. Turn off only if answers display "
        "oddly. On by default.",
    },
    "features.brain_score": {
        "label": "Brain Score",
        "area": "knowledge",
        "group": "Brain Score",
        "tier": "advanced",
        "control": "toggle",
        "help": "Lets admins write question sets and the answers expected from each persona. Stored sets are kept when it is off. On by default.",
    },
    "brain_score.weights.trusted": {
        "label": "Points for a right answer by a trusted path",
        "area": "knowledge",
        "group": "Brain Score",
        "tier": "advanced",
        "help": "Share of a question's points an answer earns when a trusted path gave it. Between 0 and 1.",
    },
    "brain_score.weights.sourced": {
        "label": "Points for a right answer by a cited source",
        "area": "knowledge",
        "group": "Brain Score",
        "tier": "advanced",
        "help": "Share of a question's points an answer earns when a source the assistant cites but does not trust yet gave it. Between 0 and 1.",
    },
    "brain_score.weights.improvised": {
        "label": "Points for a right answer from nothing stored",
        "area": "knowledge",
        "group": "Brain Score",
        "tier": "advanced",
        "help": "Share of a question's points an answer earns when it rests on nothing stored. Between 0 and 1.",
    },
    "brain_score.weights.wrong": {
        "label": "Points for a wrong answer",
        "area": "knowledge",
        "group": "Brain Score",
        "tier": "advanced",
        "help": "Share of a question's points a wrong answer earns. Between 0 and 1.",
    },
    "brain_score.default_budget_usd": {
        "label": "Run budget",
        "area": "knowledge",
        "group": "Brain Score",
        "tier": "advanced",
        "unit": "USD",
        "help": "How much one Brain Score run may spend by default. Between 0 and 1000.",
    },
    "brain_score.parallel_attempts": {
        "label": "Answers at once",
        "area": "knowledge",
        "group": "Brain Score",
        "tier": "advanced",
        "help": (
            "How many Brain Score answers run at the same time, across questions and people. Between 1 and 25. "
            "Each answer holds one sandbox, so keep it within the host's sandbox limit."
        ),
    },
    "brain_score.attempt_timeout_s": {
        "label": "Time limit per question",
        "area": "knowledge",
        "group": "Brain Score",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long one question may take before it is given up. Between 60 and 3600.",
    },
    "features.adoption_usage_export": {
        "label": "Usage export",
        "area": "server",
        "group": "Observability",
        "tier": "advanced",
        "help": "Lets admins download every person's tokens, prompts, sessions and cost for a date "
        "range through the API and the command line. The Adoption page keeps working when it is "
        "off. On by default.",
        "control": "toggle",
    },
    "features.web_journey_metrics": {
        "label": "Measure chat load timings",
        "area": "server",
        "group": "Observability",
        "tier": "advanced",
        "help": "Measures how long web chat takes to load, open and show the first "
        "words, and reports the timings. No content or user ID is sent. On "
        "by default.",
    },
    "features.onboarding_enabled": {
        "label": "Onboarding tours",
        "area": "look",
        "group": "Optional pages",
        "tier": "basic",
        "help": "Short guided tours for new people.",
        "control": "toggle",
        "essential": 44,
    },
    "features.store_moderation_enabled": {
        "label": "Show moderation hub",
        "area": "knowledge",
        "group": "Marketplace & Store",
        "tier": "advanced",
        "help": "Shows the Moderation and Trust hub with its menu entries and "
        "shortcut. Off by default, since each of its parts has its "
        "own page.",
    },
    "features.claude_http_mcp": {
        "label": "Register hosted MCP in Claude Code",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "Also registers the hosted Agnes MCP server in Claude Code, next to "
        "the local one. Off by default, so Claude Code uses only the local "
        "server.",
    },
    "features.grok_bot_skills": {
        "label": "Skills in Grok Bot",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "On a Grok Bot computer, agnes update copies each person's marketplace skills into the Bot's own "
        "skill folder and keeps them current. Off by default. Applied on each person's next agnes update.",
        "control": "toggle",
    },
    "features.mcp_fast_start_windows": {
        "label": "Fast MCP start on Windows",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "Lets the MCP server start faster on Windows by skipping some "
        "console setup. Off by default until verified on Windows.",
    },
    "features.issue_reports_enabled": {
        "label": "Show Report a problem",
        "area": "integrations",
        "group": "Support",
        "tier": "advanced",
        "help": "Shows Report a problem in the menus, along with the My reports "
        "and admin issues pages. Off by default. Also needs a support "
        "channel set up.",
    },
    "features.data_app_autoscaling_enabled": {
        "label": "Autoscale hosted app backends",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "help": "Turns on the background agent that reviews hosted apps and their logs on a schedule and resizes a "
        "backend that is too small or needlessly large, telling admins what it changed. It starts in the mode "
        "chosen below, which defaults to dry run, so nothing is resized until you opt in. Needs a Postgres-backed "
        "instance. Off by default.",
        "control": "toggle",
    },
    "features.data_app_autoscaling_mode": {
        "label": "What the autoscaling agent does",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "help": "Dry run records what it would change, notify only also tells admins and suggests the new size, "
        "auto applies the resize and tells admins. Used only while autoscaling is on.",
        "control": "radio",
        "option_labels": {
            "dry_run": ["Dry run", "Record decisions only"],
            "notify_only": ["Notify only", "Tell admins what to change"],
            "auto": ["Automatic", "Resize and tell admins"],
        },
    },
    "features.data_app_autoscaling_interval_minutes": {
        "label": "Autoscaling run interval",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "unit": "minutes",
        "control": "number",
        "help": "Minutes between autoscaling runs, 5 to 1440. Applies without a restart.",
    },
    "features.data_app_autoscaling_cooldown_minutes": {
        "label": "Autoscaling cooldown",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "unit": "minutes",
        "control": "number",
        "help": "Minutes an app is left alone after the agent resized it, 0 to 1440. Applies without a restart.",
    },
    "features.data_app_autoscaling_daily_cap": {
        "label": "Autoscaling resizes per app per day",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "control": "number",
        "help": "Most resizes the agent makes to one app per day, 1 to 10. Applies without a restart.",
    },
    "features.agent_data_app_access": {
        "label": "Agents read hosted apps",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "help": "Lets an app owner allow agents to read the app through its description, over REST, the CLI and "
        "MCP, under the app's data identity. Also opens apps inside {brand} with an Ask {brand} bar and lets "
        "people pin an app or a page of an app to the left menu. Needs a Postgres-backed instance. Off by default.",
        "control": "toggle",
    },
    "features.brain_pages": {
        "label": "Brain pages",
        "area": "knowledge",
        "group": "Corporate memory",
        "tier": "advanced",
        "help": "{brand} publishes company memory as pages in Artifacts, one set per audience, with each statement's "
        "sources. Comments on a page become suggestions for the memory. Needs Artifact knowledge for agents, "
        "Published Spaces and the artifact viewer. Off: the pages cannot be opened and comments are not taken.",
        "control": "toggle",
    },
    "features.learned_check_results": {
        "label": "Show check results on Brain › Company memory",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Each waiting proposal on Brain › Company memory shows its check result, and Approve appears only on "
        "verified ones. Review no longer leads with Approve on failed or unchecked proposals. Off by default.",
        "control": "toggle",
    },
    "features.unsaved_changes_guard": {
        "label": "Ask before discarding typed input",
        "area": "look",
        "group": "Navigation & home",
        "tier": "advanced",
        "help": "A dialog or side panel with something typed into it asks before Escape, a click outside or "
        "its close button discards it, and before the browser tab closes. Off by default.",
        "control": "toggle",
    },
    "features.admin_apps_status_marks": {
        "label": "Show app states as status marks",
        "area": "look",
        "group": "Navigation & home",
        "tier": "advanced",
        "help": "Admin -> Apps shows an app's state with the shared status marks; a running app stays "
        "unmarked so the ones that need attention stand out. Off by default.",
        "control": "toggle",
    },
    "features.keboola_precision_notice": {
        "label": "Mark partitioned Keboola tables whose numbers lose precision",
        "area": "data",
        "group": "Keboola",
        "tier": "advanced",
        "help": "A partitioned Keboola table keeps NUMERIC columns as floating point. This shows a notice on its "
        "row in Tables naming those columns. Off by default.",
        "control": "toggle",
    },
    "features.native_table_definition_push": {
        "label": "Use the native Keboola table definition",
        "area": "integrations",
        "group": "Keboola",
        "tier": "advanced",
        "help": "The metadata push writes the saved column descriptions into the Keboola table definition, and "
        "the connector reads the column types of a typed table from it instead of the column metadata. "
        "Off by default.",
        "control": "toggle",
    },
    "features.issue_triage": {
        "label": "Triage issue reports before the support tracker",
        "area": "integrations",
        "group": "Support",
        "tier": "advanced",
        "help": "While a rubric is on, a new issue report waits until it is assigned a responder, and only a "
        "report assigned to the support tracker is sent there, and members of a responder group work the reports "
        "assigned to their group on My reports. Set the rubric with agnes admin issue rubric set. Off by default.",
        "control": "toggle",
    },
    "issue_answer_first.thanks_phrases": {
        "label": "Thanks that resolve an automated answer",
        "area": "integrations",
        "group": "Support",
        "tier": "advanced",
        "help": "A reporter's reply on this list resolves a report waiting on them after an automated answer. Any "
        "other reply sends it to its responder. Blank uses the built-in list.",
    },
    "agent_messages.max_per_hour": {
        "label": "Messages from agents a conversation takes per hour",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "The most messages from other agents one conversation accepts in a rolling hour. Over it, the sending "
        "agent is told to stop and ask its person. Default 20.",
    },
    "agent_messages.max_depth": {
        "label": "Depth of a chain of agents messaging agents",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "How many conversations deep agents may open new conversations for each other. A reply into a "
        "conversation that already exists is never cut by this. Default 4.",
    },
    "issue_triage.model": {
        "label": "Issue triage model",
        "area": "integrations",
        "group": "Support",
        "tier": "advanced",
        "help": "The AI model that picks a responder for each new issue report. A model set here wins, "
        "unless Model routes has a route for issue triage. "
        "Blank uses Claude Sonnet 5.5 on Anthropic or Vertex, or the default AI model when Sonnet 5.5 isn't "
        "available there, and the default AI model on any other provider.",
        "control": "model",
    },
    "issue_triage.confidence_threshold": {
        "label": "Issue triage confidence threshold",
        "area": "integrations",
        "group": "Support",
        "tier": "advanced",
        "help": "Between 0 and 1. A report triage is less sure of than this goes to the coordinators. Default 0.6.",
    },
    "mcp.oauth_redirect_uri_allowlist": {
        "label": "Allowed MCP sign-in callbacks",
        "area": "integrations",
        "group": "MCP access",
        "tier": "advanced",
        "help": "Where an AI tool may send people back after signing in to {brand}. When not "
        "set, the built-in list of supported tools applies; a list you set replaces it, "
        "and an empty list allows only the person's own computer. HTTP(S) callbacks to "
        "localhost, 127.0.0.1 or ::1 are always allowed.",
    },
    "mcp.refresh_reuse_ends_grant": {
        "label": "Disconnect a tool that reuses an old token",
        "area": "integrations",
        "group": "MCP access",
        "tier": "advanced",
        "help": "When an AI tool presents a refresh token it already exchanged, more than a minute later, "
        "disconnect that tool for that person. The attempt is always refused and recorded in the audit "
        "log. Off by default because tools running several sessions on one sign-in can trip it in "
        "normal use.",
    },
    "mcp.passthrough_max_chars": {
        "label": "Largest MCP tool result",
        "area": "integrations",
        "group": "MCP access",
        "tier": "advanced",
        "help": "Largest tool result, in characters, that a registered MCP source may hand "
        "to the chat model when the cap above is on. A bigger result is cut to this size and "
        "says so. Default 100,000, minimum 1,000.",
    },
    "mcp.passthrough_image_max_bytes": {
        "label": "Largest MCP image",
        "area": "integrations",
        "group": "MCP access",
        "tier": "advanced",
        "help": "Largest image, in bytes, a connected MCP source may hand to the agent when image results are on. A bigger image is withheld. Default 3,500,000.",
    },
    "mcp.passthrough_image_max_call_bytes": {
        "label": "Largest MCP images per result",
        "area": "integrations",
        "group": "MCP access",
        "tier": "advanced",
        "help": "Largest total size, in bytes, of the images in one tool result. Images past it are withheld. Default 7,000,000.",
    },
    "mcp.passthrough_image_max_count": {
        "label": "Most MCP images per result",
        "area": "integrations",
        "group": "MCP access",
        "tier": "advanced",
        "help": "Most images one tool result may hand to the agent. The rest are withheld. Default 4.",
    },
    "mcp.passthrough_image_max_side": {
        "label": "Longest MCP image side",
        "area": "integrations",
        "group": "MCP access",
        "tier": "advanced",
        "help": "Longest side, in pixels, of an image a tool may hand to the agent. Default 8,000.",
    },
    "mcp.passthrough_image_max_pixels": {
        "label": "Most MCP image pixels",
        "area": "integrations",
        "group": "MCP access",
        "tier": "advanced",
        "help": "Most pixels, width times height, in an image a tool may hand to the agent. Default 20,000,000.",
    },
    "mcp.session_pool": {
        "label": "Keep MCP servers warm",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "Keeps each MCP server process running between tool calls, saving several "
        "seconds per call. Turn off to start a fresh process every time. On by "
        "default.",
    },
    "mcp.source_url_strict": {
        "label": "Require public https MCP sources",
        "area": "integrations",
        "group": "MCP access",
        "tier": "advanced",
        "help": "Requires each registered MCP source's address to be https on a public "
        "host. Off by default. Private and metadata addresses are refused either "
        "way.",
    },
    "mcp.connector_ui_enabled": {
        "label": "Show cloud AI tool connectors",
        "area": "integrations",
        "group": "MCP access",
        "tier": "advanced",
        "help": "Shows setup for Claude (claude.ai, Claude desktop) and ChatGPT, which "
        "connect from their vendor's cloud. On by default. Turn off if your instance "
        "is intranet-only; Claude Code, Cursor, VS Code and Codex setups stay.",
    },
    "features.mcp_edge_identity": {
        "label": "Trust an edge proxy's identity",
        "area": "integrations",
        "group": "Edge identity",
        "tier": "advanced",
        "help": "Lets a cloud agent reach MCP through an identity-aware edge proxy, such as "
        "Cloudflare Access, which signs each request with the person's identity. The agent then "
        "works as that person with the tools allowed below. Off by default.",
    },
    "mcp_edge_identity.header": {
        "label": "Assertion header",
        "area": "integrations",
        "group": "Edge identity",
        "tier": "advanced",
        "control": "text",
        "help": "Request header in which the edge proxy forwards its signed identity assertion. "
        "Default Cf-Access-Jwt-Assertion. Authorization, Proxy-Authorization and Cookie are refused.",
    },
    "mcp_edge_identity.request_id_header": {
        "label": "Request id header",
        "area": "integrations",
        "group": "Edge identity",
        "tier": "advanced",
        "control": "text",
        "help": "Request header carrying the edge's request id, recorded on each audited tool call. Default Cf-Ray.",
    },
    "mcp_edge_identity.client_ip_header": {
        "label": "Client IP header",
        "area": "integrations",
        "group": "Edge identity",
        "tier": "advanced",
        "control": "text",
        "help": "Request header in which the edge proxy reports the client's IP address, recorded on each "
        "audited call. Default Cf-Connecting-Ip. A value that is not an IP address is ignored.",
    },
    "mcp_edge_identity.jwks_url": {
        "label": "Signing keys address",
        "area": "integrations",
        "group": "Edge identity",
        "tier": "advanced",
        "control": "text",
        "help": "https address where the edge proxy publishes its signing keys. Saving checks that "
        "it answers with a usable key.",
    },
    "mcp_edge_identity.issuer": {
        "label": "Issuer",
        "area": "integrations",
        "group": "Edge identity",
        "tier": "advanced",
        "control": "text",
        "help": "The exact issuer the edge proxy puts in its assertions, an https address without a path.",
    },
    "mcp_edge_identity.audience": {
        "label": "Audience",
        "area": "integrations",
        "group": "Edge identity",
        "tier": "advanced",
        "control": "text",
        "help": "The audience tag of the edge proxy's application. Assertions for any other audience are ignored.",
    },
    "mcp_edge_identity.allowed_email_domains": {
        "label": "Allowed email domains",
        "area": "integrations",
        "group": "Edge identity",
        "tier": "advanced",
        "control": "chips",
        "help": "Only people whose email address is at one of these domains, and who already have "
        "an active account, are let in. No account is ever created.",
    },
    "mcp_edge_identity.tool_allowlist": {
        "label": "Tools the agent may use",
        "area": "integrations",
        "group": "Edge identity",
        "tier": "advanced",
        "control": "chips",
        "help": "Tools the agent may list and call. Every tool on the list is served, and an empty list allows "
        "every tool the person may use. To keep the agent read-only, list only tools that read.",
    },
    "instance.theme": {
        "label": "Colours",
        "area": "look",
        "group": "Branding",
        "tier": "basic",
        "help": "The colour theme everyone sees, unless they pick their own.",
        "control": "swatches",
        "option_labels": {
            "paper": ["Paper", ""],
            "blue": ["Blue", ""],
            "navy": ["Navy", ""],
            "dark": ["Dark", ""],
            "auto": ["Auto", "Follows each person's system"],
        },
        "essential": 42,
    },
    "instance.nav_style": {
        "label": "Menu position",
        "area": "look",
        "group": "Navigation & home",
        "tier": "basic",
        "help": "Where the main menu sits.",
        "control": "seg",
        "option_labels": {"rail": ["Left side", ""], "topbar": ["Top bar", ""]},
        "essential": 43,
    },
    "instance.named_browse_destinations": {
        "label": "Named sections instead of Library",
        "area": "knowledge",
        "group": "Library",
        "tier": "advanced",
        "help": "Replaces the single Library with separate named sections. "
        "Off by default, which keeps the Library as it is today.",
    },
    "instance.name": {
        "label": "Company name",
        "area": "look",
        "group": "Branding",
        "tier": "basic",
        "help": "Shown in the browser tab, on the sign-in page and in emails.",
        "control": "text",
        "essential": 38,
    },
    "instance.slug": {
        "label": "Instance slug",
        "area": "ai",
        "group": "AI provider",
        "tier": "advanced",
        "help": "Short machine name of this instance: lower-case letters, digits and hyphens, starting with "
        "a letter. Vertex AI calls carry it as agnes_instance. Leave empty to use the product events name, "
        "else the host of the public URL.",
        "control": "text",
    },
    "instance.brand": {
        "label": "Product name",
        "area": "look",
        "group": "Branding",
        "tier": "basic",
        "help": 'What people call the product. Leave empty to keep "Agnes".',
        "control": "text",
        "essential": 39,
    },
    "instance.brand_short": {
        "label": "Short product name",
        "area": "look",
        "group": "Branding",
        "tier": "advanced",
        "help": "A shorter product name for use mid-sentence, for example Foundry.",
    },
    "instance.subtitle": {
        "label": "Tagline",
        "area": "look",
        "group": "Branding",
        "tier": "advanced",
        "help": 'A short line about this instance, shown as "Operated by …" in the instructions '
        "each analyst's workspace gets. No page shows it.",
    },
    "instance.copyright": {
        "label": "Operated by",
        "area": "look",
        "group": "Branding",
        "tier": "basic",
        "help": "Your organisation's name in the footer and on the sign-in page.",
        "control": "text",
        "essential": 40,
    },
    "instance.logo_svg": {
        "label": "Logo",
        "area": "look",
        "group": "Branding",
        "tier": "basic",
        "help": "Replaces the {brand} logo in the menu and on the sign-in page.",
        "control": "upload",
        "essential": 41,
    },
    "instance.favicon": {
        "label": "Browser tab icon",
        "area": "look",
        "group": "Branding",
        "tier": "advanced",
        "help": "The small icon in the browser tab. Upload a PNG, ICO or SVG file, or type a web address or a path.",
        "control": "upload",
    },
    "instance.custom_scripts": {
        "label": "Custom page scripts",
        "area": "server",
        "group": "Custom code",
        "tier": "advanced",
        "help": "Extra HTML or script blocks added to every page, for example feedback "
        "widgets or analytics. Each has a name, an on/off switch and a "
        "placement.",
    },
    "instance.support": {
        "label": "Home page help panel",
        "area": "look",
        "group": "Navigation & home",
        "tier": "advanced",
        "help": "A short help message in the Support panel on the Home page. Usually an "
        "invitation linking to a chat space, mailing list or runbook.",
    },
    "instance.activity_leaderboard": {
        "label": "Show who uses {brand} most",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "A top-10 list of the most active people, visible to everyone.",
        "control": "toggle",
    },
    "instance.activity_leaderboard_organizations": {
        "label": "Show how many Claude organizations each person used",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "A column on the leaderboard with how many different Claude organizations each "
        "listed person's Claude Code sessions ran under, visible to everyone.",
        "control": "toggle",
    },
    "instance.activity_leaderboard_teams": {
        "label": "Where the leaderboard's teams come from",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "The team labels and the Teams panel of the leaderboard. Groups are the "
        "instance's own groups; the directory is each person's unit from the import "
        "an admin made with agnes admin directory import, and people it does not "
        "know are shown as Not in the directory.",
        "option_labels": {
            "groups": ["Groups", "The instance's groups"],
            "directory": ["Directory", "Each person's unit from the imported directory"],
        },
    },
    "features.everyone_plugins_automatic": {
        "label": "Plugins granted to Everyone reach agents",
        "area": "server",
        "group": "Integrations",
        "tier": "advanced",
        "help": "A marketplace plugin granted to Everyone is in every account's stack and reaches their agents "
        "without Agents use it in the Library. Off, an Optional grant to Everyone waits for each person to add it.",
        "control": "toggle",
    },
    "features.synced_row_rules": {
        "label": "Synced row rules",
        "area": "access",
        "group": "Access policies",
        "tier": "advanced",
        "help": "Lets a row rule stop granting rows at a fixed time. Off, no new time limit can be set, "
        "and a rule already saved keeps working.",
        "control": "toggle",
    },
    "features.owned_groups": {
        "label": "Owned groups",
        "area": "access",
        "group": "Access policies",
        "tier": "advanced",
        "help": "An admin, or a service account with the right to manage its own groups, can create a group only "
        "its creator changes. Other admins change it only after confirming, and directory syncs never write it. "
        "Off, no new owned group can be created and service accounts cannot write theirs; existing ones "
        "keep their owner.",
        "control": "toggle",
    },
    "features.mcp_display_names": {
        "label": "Display names for MCP sources",
        "area": "integrations",
        "group": "MCP access",
        "tier": "advanced",
        "help": "An MCP source gets a display name people see, and adding one derives its technical name from that "
        "name. Off, the technical name is the source's only name and is typed as one.",
        "control": "toggle",
    },
    "features.activity_skills": {
        "label": "Show skills on the leaderboard",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Adds the most used skills with their authors, and who added or updated skills each week, "
        "to the leaderboard on the Activity center. A skill is listed only once at least 3 people used it.",
        "control": "toggle",
    },
    "features.mcp_source_instructions": {
        "label": "Send MCP Source instructions to the model",
        "area": "integrations",
        "group": "MCP access",
        "tier": "advanced",
        "help": "Keeps the instructions each MCP Source's server sends and shows them on the source's page. "
        "Once an admin approves the text, the model receives it with that source's tools.",
        "control": "toggle",
    },
    "features.agnes_private_everywhere": {
        "label": "Mark sessions private in any folder",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "Installs /agnes-private for Claude Code in every folder, not only the workspace folder, "
        "so people can keep any session's content out of live telemetry. Applied on each person's next "
        "agnes update.",
        "control": "toggle",
    },
    "features.telemetry_opt_in": {
        "label": "Let people choose where session telemetry is sent",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "People can set session telemetry up so it sends only from folders where they turn it on (agnes "
        "telemetry enable --mode opt-in, then agnes telemetry on), or keep a folder out with agnes telemetry off. "
        "Members of a group that must send session telemetry cannot choose. Applied on each person's next agnes "
        "update.",
        "control": "toggle",
    },
    "features.otlp_store_first": {
        "label": "Store telemetry before processing it",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "Saves each telemetry batch as soon as it arrives and processes it in the background, so a slow "
        "database never makes {brand} refuse or lose a batch. Off by default.",
        "control": "toggle",
    },
    "features.otlp_grouped_drain": {
        "label": "Process stored telemetry in groups",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "Processes up to 32 stored telemetry batches at a time instead of one, so the background worker "
        "keeps up with many more clients. The stored sessions are the same. On by default.",
        "control": "toggle",
    },
    "features.table_retirement": {
        "label": "Retired tables",
        "area": "data",
        "group": "Data sources",
        "tier": "advanced",
        "help": "Lets an admin mark a table retired and name the table that replaces it. Every read of a retired "
        "table then says so and points to its successor, instead of saying the table is not in the reader's stack.",
        "control": "toggle",
    },
    "features.data_request_source_hints": {
        "label": "Where the missing data lives, on Data Requests",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Keeps what the person said about where missing data lives (the system, the table, a report that "
        "already uses it) on the Data Request with their own words, so the admin knows where to look, and lets "
        "an admin mark a request in progress for the people who reported it.",
        "control": "toggle",
    },
    "features.quiet_telemetry": {
        "label": "Flag people whose telemetry went quiet",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "Lists people who uploaded sessions but sent no session telemetry within the quiet window on "
        "the Telemetry page, and shows each person when their telemetry last arrived.",
        "control": "toggle",
    },
    "features.telemetry_off_notice": {
        "label": "Say when someone's activity counts only uploaded sessions",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "People without a telemetry token see on My activity that only sessions uploaded from their "
        "workspace count, Adoption marks them Uploads only, and Claude Code shows a one-line notice at session "
        "start where telemetry is off and not required.",
        "control": "toggle",
    },
    "features.worker_load_metrics": {
        "label": "Measure API worker load",
        "area": "server",
        "group": "Observability",
        "tier": "advanced",
        "help": "Records per minute what each route costs every server process in requests, wall time and CPU, "
        "the event-loop lag and the wait for a database connection, and keeps seven days of it.",
        "control": "toggle",
    },
    "features.telemetry_health": {
        "label": "Show session telemetry health",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "Adds the Telemetry health page: whether the receiver refused requests, how close it is to "
        "its limit, how far the reports are behind and who is covered. The receiver counts either way.",
        "control": "toggle",
    },
    "features.telemetry_identity_paging": {
        "label": "Page client identities and count their unassigned sessions",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "The admin list of client identities shows how many of each identity's sessions are unassigned, can "
        "list only the identities that have some, busiest first, and pages past the first page with a total.",
        "control": "toggle",
    },
    "features.telemetry_identity_hints": {
        "label": "Keep e-mail hints on shared-token identities",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "When a session sent with a shared telemetry token names an e-mail that matches no account, its "
        "identity keeps that e-mail as a hint for admins assigning it, and admins can read what the identity's "
        "recent telemetry says about who sent it. A hint never attributes a session.",
        "control": "toggle",
    },
    "features.telemetry_identity_assign": {
        "label": "Assign telemetry identities from Telemetry health",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "Admins can assign an identity without an account from the Telemetry health page, with a "
        "suggested account from its hint, and get an Inbox notification when identities newly need one.",
        "control": "toggle",
    },
    "features.cowork_telemetry_ingest": {
        "label": "Accept Cowork sessions over telemetry",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "Cowork conversations exported by the Claude admin console's Monitoring setting are stored as "
        "sessions and analysed like Claude Code sessions. Off: Cowork exports are dropped.",
        "control": "toggle",
    },
    "features.session_projection_incremental": {
        "label": "Project long telemetry sessions incrementally",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "Builds the usage rows of a live Claude Code or Codex session from its last few minutes instead "
        "of the whole session on every batch, with the same result. Each projection job names the path it took.",
        "control": "toggle",
    },
    "features.session_projection_reattribution": {
        "label": "Re-attribute instead of re-projecting after marketplace changes",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "When a store or plugin change alters how skills are attributed, updates the attribution of each "
        "live session's usage events in place instead of rebuilding the whole session. Needs incremental projection.",
        "control": "toggle",
    },
    "features.session_projection_merged_incremental": {
        "label": "Project sessions with an uploaded transcript incrementally",
        "area": "privacy",
        "group": "Session telemetry",
        "tier": "advanced",
        "help": "Keeps projecting a live session incrementally after its uploaded transcript was merged in, instead "
        "of rebuilding it on every batch. Needs incremental projection.",
        "control": "toggle",
    },
    "features.directory": {
        "label": "Directory",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Lets admins import where people sit in the company, and lets everyone read one "
        "person's card or one unit from the CLI and MCP. Off, the leaderboard takes its teams from groups.",
        "control": "toggle",
    },
    "features.people": {
        "label": "People section",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "One switch for the whole org structure: lets everyone find a colleague, open their card, browse "
        "the units and write their own Job Description, lets admins apply correction reports, lets agents record "
        "whom they helped, and opens the Directory too.",
        "control": "toggle",
    },
    "features.unit_groups": {
        "label": "Unit groups",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Lets admins create an access group from a unit of the directory: its members are the people in "
        "that unit, and by default in every unit below it, and they follow the directory as it changes. Off, nobody "
        "creates or re-points one; groups that already exist keep following the directory until deleted.",
        "control": "toggle",
    },
    "directory.sync.enabled": {
        "label": "Directory sync",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Sweeps your identity provider (Microsoft Entra ID, Okta or Google Workspace, the one whose group "
        "source you already connected) on a schedule: it lists everyone, adds people who never signed in, follows "
        "renames and departures, and fills the manager, title and unit that an import or an admin edit leaves empty. "
        "Off reads nothing from any provider.",
        "control": "toggle",
    },
    "directory.sync.departure_grace_days": {
        "label": "Days a leaver stays",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "How many days a person the identity provider reports as having left stays in the chart, counts and "
        "search before they drop out of them. 0 removes them on the next sweep. Their records are kept either way.",
    },
    "directory.sources": {
        "label": "Directory sync providers",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Per provider (entra, okta or google): the web address of its API when it is not the public one "
        "and minutes between sweeps (60, or 360 for Google). Leave empty to use the defaults. "
        "Their order is set in Directory → Sources.",
    },
    "capabilities.help_counts": {
        "label": "Show helped counts on cards",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Off hides how many people someone helped on every card. The Help Records stay.",
        "control": "toggle",
    },
    "capabilities.propose_after": {
        "label": "Evidence before a Capability is proposed",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "How many confirmed pieces of work in one Conversation Topic before {brand} proposes a Capability "
        "to the person or agent who did them.",
        "unit": "pieces of evidence",
        "control": "number",
    },
    "capabilities.stale_after_days": {
        "label": "Days before a Capability goes stale",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Days without new confirmed evidence before a Capability shows as stale. Twice that and it retires.",
        "unit": "days",
        "control": "number",
    },
    "people.hidden_groups": {
        "label": "Groups left out of the People section",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Members of these groups, external guests for example, are not listed or found by others. "
        "Their own card tells them.",
        "control": "chips",
    },
    "people.unlisted_groups": {
        "label": "Groups not shown in People",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "These groups do not appear in People, for their members either; admins see them marked Unlisted. "
        "To leave a group's members out of People, use Groups left out of the People section.",
        "control": "chips",
    },
    "people.handover_after_hours": {
        "label": "Working hours before an unanswered agent question goes to the backup",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Monday to Friday in the addressee's time zone. A question to an agent's owner then goes to the "
        "agent's backup and, after the same time, up the owner's manager line, until someone answers.",
        "unit": "hours",
        "control": "number",
    },
    "features.open_counts": {
        "label": "Count opens of artifacts and apps",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Counts how many times and by how many people every artifact and app was opened, and shows "
        "the numbers to everyone who can see the item. Names are shown only where the owner turned tracking on. "
        "Adds an Apps page to the Activity center with opens, different people and last opened per app.",
        "control": "toggle",
    },
    "features.telemetry_session_download": {
        "label": "Let people download their telemetry sessions",
        "area": "privacy",
        "group": "Optional pages",
        "tier": "advanced",
        "help": "Adds Download to sessions sent over telemetry in the Activity center. "
        "Only the person who owns a session can download it.",
        "control": "toggle",
    },
    "document_sources.available_types": {
        "label": "Available document sources",
        "area": "data",
        "group": "Data source",
        "tier": "advanced",
        "help": "Choose which document sources administrators can set up on this instance.",
        "control": "checks",
        "option_labels": {
            "sharepoint_documents": ["SharePoint with reader access", "Verified access to an approved folder"],
            "google_drive_documents": [
                "Google Drive with reader access",
                "Verified access to folders and shared drives",
            ],
            "confluence": ["Confluence Cloud", "Pages and attachments in selected spaces"],
            "domino": ["HCL Domino", "Documents from a Domino REST view"],
        },
    },
    "document_sources.reviewed_manifests": {
        "label": "Reviewed evidence manifests",
        "area": "data",
        "group": "Data source",
        "tier": "advanced",
        "help": REVIEWED_MANIFESTS_HELP,
    },
    "data_source.type": {
        "label": "Main data source",
        "area": "data",
        "group": "Data source",
        "tier": "basic",
        "help": "Where new tables are listed from. Tables from other sources keep working.",
        "control": "radio",
        "option_labels": {
            "keboola": ["Keboola", "Your Keboola project's storage"],
            "bigquery": ["BigQuery", "Google BigQuery datasets"],
            "local": ["Not connected yet", "Only files added by hand"],
            "csv": ["CSV files", "Files uploaded by hand"],
        },
        "essential": 19,
    },
    "data_source.bigquery.project": {
        "label": "BigQuery project",
        "area": "data",
        "group": "BigQuery",
        "tier": "advanced",
        "help": "The Google Cloud project that holds your data. Registered tables "
        "are found under it unless a table gives its own full path.",
    },
    "data_source.bigquery.location": {
        "label": "BigQuery location",
        "area": "data",
        "group": "BigQuery",
        "tier": "advanced",
        "help": "The BigQuery region your datasets live in, for example EU or "
        "us-central1. It must match, or tables show as not found.",
        "hidden": "duplicate",
    },
    "data_source.bigquery.billing_project": {
        "label": "BigQuery billing project",
        "area": "data",
        "group": "BigQuery",
        "tier": "advanced",
        "help": "The Google Cloud project to bill BigQuery jobs to. Set "
        "when the service account can read the data project but "
        "not bill there. Defaults to the data project.",
        "hidden": "duplicate",
    },
    "data_source.bigquery.max_bytes_per_materialize": {
        "label": "Largest scan for a saved query",
        "area": "data",
        "group": "BigQuery",
        "tier": "advanced",
        "unit": "GiB",
        "display_scale": 1073741824,
        "help": "Spending guard for saved BigQuery queries: a "
        "query estimated to scan more than this is "
        "rejected. 0 turns the guard off. Default 10 "
        "GiB.",
    },
    "data_source.bigquery.bq_max_scan_bytes": {
        "label": "Largest BigQuery question",
        "area": "costs",
        "group": "BigQuery",
        "tier": "basic",
        "unit": "GiB",
        "display_scale": 1073741824,
        "help": "BigQuery bills by the amount of data a query reads. A "
        "question that would read more than this is stopped.",
        "control": "number",
        "essential": 14,
    },
    "data_source.bigquery.query_timeout_ms": {
        "label": "BigQuery query timeout",
        "area": "server",
        "group": "Data sources",
        "tier": "advanced",
        "unit": "seconds",
        "display_scale": 1000,
        "help": "How long a BigQuery query may run before it is cut off. "
        "Applies to every BigQuery session {brand} opens.",
    },
    "data_source.keboola.stack_url": {
        "label": "Keboola address",
        "area": "data",
        "group": "Keboola",
        "tier": "advanced",
        "help": "Your Keboola stack address, for example "
        "https://connection.keboola.com. Checked against internal "
        "addresses when saved.",
    },
    "data_source.keboola.remote_max_rows": {
        "label": "Largest Live Keboola table that can be queried",
        "area": "data",
        "group": "Keboola",
        "tier": "advanced",
        "unit": "rows",
        "help": "A question on a Live (remote) Keboola table with more rows than this is refused with a pointer to "
        "materialized registration, because Live tables are read in full first and would time out. "
        "0 turns the refusal off. Default 800,000.",
    },
    "data_source.keboola.local_rows_warning_threshold": {
        "label": "Warn when a large Keboola table is registered as Direct extract",
        "area": "data",
        "group": "Keboola",
        "tier": "advanced",
        "unit": "rows",
        "help": "Registering an unfiltered full-refresh Keboola table as Direct extract (local) with more rows "
        "than this warns and suggests Whole table (Storage API export). "
        "0 turns the warning off. Default 5,000,000.",
    },
    "data_source.databricks.host": {
        "label": "Databricks workspace URL",
        "area": "data",
        "group": "Databricks",
        "tier": "advanced",
        "help": "Your Databricks workspace address. Must be https with no path.",
        "hidden": "duplicate",
    },
    "data_source.databricks.warehouse_id": {
        "label": "SQL warehouse ID",
        "area": "data",
        "group": "Databricks",
        "tier": "advanced",
        "help": "The ID of the SQL warehouse that runs queries. Find it under SQL Warehouses, then Connection details.",
        "hidden": "duplicate",
    },
    "data_source.databricks.catalog": {
        "label": "Default catalog",
        "area": "data",
        "group": "Databricks",
        "tier": "advanced",
        "help": "The default catalog. Registered tables are looked up as schemas "
        "inside it, and the metric view sync reads its metric views.",
        "hidden": "duplicate",
    },
    "data_source.databricks.max_bytes_per_materialize": {
        "label": "Materialize result cap",
        "area": "data",
        "group": "Databricks",
        "tier": "advanced",
        "unit": "GiB",
        "display_scale": 1073741824,
        "help": "Size limit for saved Databricks query "
        "results. A result over the limit is rejected, "
        "never written. 0 turns it off. Default 10 "
        "GiB.",
    },
    "data_source.databricks.statement_timeout_seconds": {
        "label": "Materialize timeout",
        "area": "data",
        "group": "Databricks",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long a saved Databricks query may run before it is cancelled and marked failed. Must be above 0. Default 900 seconds.",
    },
    "data_source.databricks.max_bytes_per_remote_query": {
        "label": "Remote query result cap",
        "area": "data",
        "group": "Databricks",
        "tier": "advanced",
        "unit": "GiB",
        "display_scale": 1073741824,
        "help": "Limit on data a live Databricks query may "
        "return. A result over the limit is refused, "
        "not cut short. Default 1 GiB.",
    },
    "data_source.databricks.remote_query_timeout_seconds": {
        "label": "Remote query timeout",
        "area": "server",
        "group": "Data sources",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long a live Databricks query may run before it is cut off. Short, because someone is waiting.",
    },
    "data_source.databricks.scan_timeout_seconds": {
        "label": "Snapshot timeout",
        "area": "server",
        "group": "Data sources",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long a snapshot query against a Databricks "
        "table may run. Longer than live queries because "
        "nobody is waiting on it.",
    },
    "data_source.databricks.semantic_layer_catalogs": {
        "label": "Extra metric-view catalogs",
        "area": "data",
        "group": "Databricks",
        "tier": "advanced",
        "help": "Extra Databricks catalogs whose metric views "
        "are synced, beyond the default catalog. Empty "
        "means only the default.",
    },
    "data_source.databricks.attach_enabled": {
        "label": "Attach Unity Catalog (experimental)",
        "area": "server",
        "group": "Data sources",
        "tier": "advanced",
        "help": "Experimental. Connects Unity Catalog so Databricks "
        "tables can be joined with local data. Off by default and "
        "installs community extensions.",
    },
    "data_source.snowflake.account": {
        "label": "Snowflake account",
        "area": "data",
        "group": "Snowflake",
        "tier": "advanced",
        "help": "Your Snowflake account identifier, for example xy12345 or "
        "xy12345.eu-central-1. Give it bare, without web address parts.",
        "hidden": "duplicate",
    },
    "data_source.snowflake.user": {
        "label": "Snowflake user",
        "area": "data",
        "group": "Snowflake",
        "tier": "advanced",
        "help": "The Snowflake user {brand} signs in as. Its default role applies unless a role is set below.",
        "hidden": "duplicate",
    },
    "data_source.snowflake.database": {
        "label": "Default database",
        "area": "data",
        "group": "Snowflake",
        "tier": "advanced",
        "help": "The default database tables are looked up in. A table can override it with database.schema.",
        "hidden": "duplicate",
    },
    "data_source.snowflake.warehouse": {
        "label": "Snowflake warehouse",
        "area": "data",
        "group": "Snowflake",
        "tier": "advanced",
        "help": "The Snowflake warehouse that runs saved and live queries. You "
        "size and bill it in Snowflake. {brand} does not start or stop "
        "it.",
        "hidden": "duplicate",
    },
    "data_source.snowflake.role": {
        "label": "Snowflake role",
        "area": "data",
        "group": "Snowflake",
        "tier": "advanced",
        "help": "The Snowflake role to use. Leave empty to use the user's default role.",
        "hidden": "duplicate",
    },
    "data_source.snowflake.auth_type": {
        "label": "Snowflake sign-in method",
        "area": "data",
        "group": "Snowflake",
        "tier": "advanced",
        "help": "How {brand} signs in to Snowflake: with a password or with a key pair.",
        "hidden": "duplicate",
    },
    "data_source.snowflake.token_env": {
        "label": "Password variable name",
        "area": "server",
        "group": "Data sources",
        "tier": "advanced",
        "help": "The name of the server variable that holds the Snowflake "
        "password, not the password itself. Used for password sign-in.",
    },
    "data_source.snowflake.private_key_env": {
        "label": "Private key variable name",
        "area": "server",
        "group": "Data sources",
        "tier": "advanced",
        "help": "The name of the server variable that holds the Snowflake "
        "private key, not the key itself. Used for key pair "
        "sign-in.",
    },
    "data_source.snowflake.private_key_passphrase_env": {
        "label": "Key passphrase variable name",
        "area": "server",
        "group": "Data sources",
        "tier": "advanced",
        "help": "The name of the server variable that holds "
        "the private key's passphrase, if the key is "
        "encrypted. Used for key pair sign-in.",
    },
    "data_source.snowflake.max_bytes_per_materialize": {
        "label": "Materialize result cap",
        "area": "data",
        "group": "Snowflake",
        "tier": "advanced",
        "unit": "GiB",
        "display_scale": 1073741824,
        "help": "Size limit for saved Snowflake query results. "
        "A result over the limit is rejected, never "
        "published. 0 turns it off. Default 10 GiB.",
    },
    "auth.allowed_domain": {
        "label": "Who can sign in",
        "area": "access",
        "group": "Sign-in",
        "tier": "basic",
        "help": "Only people with an email address at these domains can join through Google or "
        "Microsoft, and email links create accounts only for them. Password sign-in isn't limited, "
        "so turn it off above if only these domains should get in.",
        "control": "chips",
        "essential": 2,
    },
    "auth.cli_elevation": {
        "label": "Admin elevation from the CLI",
        "area": "access",
        "group": "Sign-in",
        "tier": "advanced",
        "help": "Who confirms when an admin asks the CLI for full admin access for a while "
        "(`agnes auth elevate`). Browser: the admin approves it on a page in the browser. Self: the CLI "
        "sign-in is enough, which also allows the 90-day `agnes init --as-admin` token. Off: refused.",
    },
    "auth.cli_elevation_max_minutes": {
        "label": "Longest admin elevation",
        "area": "access",
        "group": "Sign-in",
        "tier": "advanced",
        "help": "The longest elevation, in minutes (5-1440), that `agnes auth elevate` can get. Default 1440.",
    },
    "auth.max_rescope_ancestors": {
        "label": "Admin CLI token rescope limit",
        "area": "access",
        "group": "Sign-in",
        "tier": "advanced",
        "help": "How many times in a row (0-32) a token from `agnes init --as-admin` can be rescoped again "
        "before the server refuses and the person has to sign in with `agnes auth login`. Default 8.",
    },
    "auth.keboola.stack_url": {
        "label": "Keboola address for sign-in",
        "area": "access",
        "group": "Keboola sign-in",
        "tier": "advanced",
        "help": "The Keboola stack that sign-in tokens are checked against. Must be "
        "https. Empty uses the data source's Keboola stack.",
    },
    "auth.keboola.oauth_host": {
        "label": "Keboola OAuth host",
        "area": "access",
        "group": "Keboola sign-in",
        "tier": "advanced",
        "help": "The address that handles Keboola sign-in. Must be https. Empty uses the Keboola stack address.",
    },
    "auth.keboola.project_id": {
        "label": "Keboola project",
        "area": "access",
        "group": "Keboola sign-in",
        "tier": "advanced",
        "help": "The Keboola project this instance is tied to. Tokens from other "
        "projects are rejected, unless multi-project mode lets people use any "
        "project they can sign in to.",
    },
    "auth.keboola.client_id": {
        "label": "Keboola OAuth client ID",
        "area": "access",
        "group": "Keboola sign-in",
        "tier": "advanced",
        "help": "The OAuth client ID Keboola issued for your stack. Ask your Keboola "
        "contact for it. Only needed for OAuth sign-in, not for token-header "
        "access.",
    },
    "auth.keboola.client_secret": {
        "label": "Keboola OAuth client secret",
        "area": "access",
        "group": "Keboola sign-in",
        "tier": "advanced",
        "help": "The OAuth client secret that goes with the client ID, issued by "
        "Keboola. Reference it as a server variable instead of pasting it "
        "here.",
    },
    "auth.keboola.allowed_roles": {
        "label": "Keboola roles allowed to sign in",
        "area": "access",
        "group": "Keboola sign-in",
        "tier": "advanced",
        "help": "Which Keboola project roles may sign in, for example admin or "
        "share. Empty lets in any role the project admits, including guests "
        "and read-only.",
    },
    "auth.keboola.allow_token_header": {
        "label": "Accept Storage token for API",
        "area": "access",
        "group": "Keboola sign-in",
        "tier": "advanced",
        "help": "Accepts a Keboola Storage token as API login for existing "
        "users. Off by default, because a plain token skips MFA and "
        "single sign-on.",
    },
    "auth.keboola.multi_project_mode": {
        "label": "People from other Keboola projects",
        "area": "access",
        "group": "Keboola sign-in",
        "tier": "advanced",
        "help": "Whether members of your other Keboola projects can sign in too.",
        "control": "radio",
        "option_labels": {
            "disabled": ["No", "Only your main Keboola project"],
            "select": ["Let them pick", "People choose which of their projects to bring"],
            "auto": ["Yes, all of them", "Every project a person belongs to is connected"],
        },
    },
    "auth.microsoft.group_sync_enabled": {
        "label": "Sync Microsoft Entra groups",
        "area": "access",
        "group": "Group sync",
        "tier": "advanced",
        "help": "Syncs Microsoft Entra groups at sign-in. Off by default. It "
        "asks for extra permission that needs admin consent in Entra, "
        "and a restart.",
    },
    "auth.sso.group_sync_enabled": {
        "label": "Sync Entra groups at SSO sign-in",
        "area": "access",
        "group": "Group sync",
        "tier": "advanced",
        "help": "Syncs Microsoft Entra groups when people sign in through "
        "external SSO with Microsoft Entra ID. Off by default. Grant the "
        "GroupMember.Read.All permission in Entra first, or sign-in fails.",
    },
    "ai.base_url": {
        "label": "OpenAI-compatible endpoint",
        "area": "ai",
        "group": "AI provider",
        "tier": "advanced",
        "help": "Address of your OpenAI-compatible AI gateway, for example LiteLLM, OpenRouter or "
        "vLLM. Required for that provider and ignored for Anthropic.",
    },
    "ai.structured_output": {
        "label": "Structured output strictness",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "How strictly AI answers must follow a required format. Strict only "
        "accepts native support, json adds a fallback, auto tries everything and "
        "is most compatible.",
    },
    "corporate_memory_v2.enabled": {
        "label": "Turn on rebuilt company memory",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "basic",
        "help": "Captures what users teach, correct or find missing in "
        "conversations as memory signals; needs session analysis on and "
        "re-analyzes past history once when turned on.",
        "control": "toggle",
        "essential": 28,
    },
    "features.facts_exclude_paths": {
        "label": "Exclude paths from fact extraction",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "help": "Each SharePoint connection can list folders whose documents never reach fact extraction, "
        "such as data rooms, and an admin can remove the facts those folders already produced. Off by default.",
        "control": "toggle",
    },
    "features.facts_extract_since": {
        "label": "Start fact extraction from a date",
        "area": "knowledge",
        "group": "Fact extraction",
        "tier": "advanced",
        "help": "Each SharePoint connection can set a date, and fact extraction then reads only documents "
        "changed in SharePoint on or after it, so turning extraction on does not read the whole backlog. "
        "Off by default.",
        "control": "toggle",
    },
    "features.brain_fast_path": {
        "label": "Fast path for corrections",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Scores each new message on the server. When a person corrects {brand} or teaches a fact, the "
        "conversation is analysed at once instead of after the quiet period, so the fact can reach others in "
        "minutes. Approval rules do not change. Off by default.",
        "control": "toggle",
    },
    "features.brain_fast_path_scorer": {
        "label": "What scores messages for the fast path",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "The embedding classifier built into {brand}, or the decision model set under Decision model, "
        "trained on corrections.",
    },
    "decision_model.url": {
        "label": "Decision model address",
        "area": "knowledge",
        "group": "Decision model",
        "tier": "advanced",
        "help": "Base address of a server with Kev's /v1/systemone API. Messages and session pieces are sent to it. "
        "Its host must be on the LLM egress allowlist. Its token is saved with agnes admin decision-model-key set.",
    },
    "decision_model.model": {
        "label": "Decision model name",
        "area": "knowledge",
        "group": "Decision model",
        "tier": "advanced",
        "help": "The model name the server serves, for example kev-latest.",
    },
    "decision_model.timeout_s": {
        "label": "Decision model timeout (seconds)",
        "area": "knowledge",
        "group": "Decision model",
        "tier": "advanced",
        "help": "Seconds one call may take. 1 to 300.",
        "hidden": "tuning",
    },
    "features.brain_autopilot": {
        "label": "Brain autopilot",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Company memory runs on its own: {brand} keeps every correction, approves or rejects each change itself, "
        "sends conflicts to the people behind them as decision cards, and gives conversations company memory as "
        "Brain pages. No memory checks run and memory domains no longer limit who receives a fact. Off by default.",
        "control": "toggle",
    },
    "features.brain_learned_page": {
        "label": "What the Brain learned",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "A page in the Brain Space that shows what changed in company memory and why: facts learned, changed "
        "and removed, contradictions to settle, each with the reason it was decided. People who may retire memory can undo a "
        "fact there. Needs Brain pages. Off by default.",
        "control": "toggle",
    },
    "features.brain_home": {
        "label": "Brain home",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Brain opens on Your Brain: an overview of what each person's Brain holds, the parts map with every "
        "Brain page, and what waits for them. Adds the new Brain menu and Admin › Brain. Needs Brain (knowledge) on. "
        "Off by default.",
        "control": "toggle",
    },
    "features.memory_team_hint_scope": {
        "label": "Keep one team's knowledge with that team",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "New knowledge hinted as one team's reaches only the author's group, and only a person can widen it. "
        "An author in several groups waits for a person to choose. Review also shows the hint and flags knowledge "
        "reaching everyone on one person's word. Off by default.",
        "control": "toggle",
    },
    "corporate_memory_v2.knowledge_groups": {
        "label": "Groups that keep their own knowledge",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "For example one group per company in a group of companies. Someone in several of them waits "
        "for a person to choose; someone in none stays organization-wide, and admins are told.",
        "control": "checks",
    },
    "features.memory_check_backfill": {
        "label": "Check items applied without a memory check",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Applied items that have no memory check get one drafted, one item per re-check tick within the "
        "daily check budget, and are then re-checked like any other item.",
        "control": "toggle",
    },
    "features.memory_check_measured_estimate": {
        "label": "Pace memory check recovery by measured cost",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Checks that waited for budget are queued again by what recent checks really cost, not by the "
        "most a check could cost, so more of them run each day. The daily check budget still stops spending.",
        "control": "toggle",
    },
    "memory.rules_budget_tokens": {
        "label": "Memory budget per conversation",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "unit": "tokens",
        "help": "How much memory one chat session receives: the organisation's items, the person's notes "
        "and the agent's notes together. Between 0 and 200000.",
    },
    "memory.rules_share_organisation": {
        "label": "Organisation share of the memory budget",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "The part kept for the organisation's items, from 0 to 1. Room a part leaves unused goes to the others.",
    },
    "memory.rules_share_personal": {
        "label": "Personal share of the memory budget",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "The part kept for a person's own notes, from 0 to 1. Room a part leaves unused goes to the others.",
    },
    "memory.rules_share_agent": {
        "label": "Agent share of the memory budget",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "The part kept for an agent's notes, from 0 to 1. Room a part leaves unused goes to the others.",
    },
    "memory.rules_share_repository": {
        "label": "Repository part of the personal share",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "The part of a person's share kept for notes drawn from their Personal Knowledge Repository, from 0 "
        "to 1. The rest stays for the notes they saved themselves.",
    },
    "memory.promotion_enabled": {
        "label": "Suggest notes for everyone",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "A note's owner can send a general version of it to the organisation's reviewers while the note "
        "stays theirs. Off: suggesting answers 404; a suggestion already sent can still be withdrawn.",
        "control": "toggle",
    },
    "company_decisions.enabled": {
        "label": "Company decision log",
        "area": "knowledge",
        "group": "Company decisions",
        "tier": "basic",
        "help": "Lets people with decision rights record binding company decisions that every agent follows.",
        "control": "toggle",
    },
    "company_decisions.bundle_token_budget": {
        "label": "Decisions file size",
        "area": "knowledge",
        "group": "Company decisions",
        "tier": "advanced",
        "unit": "tokens",
        "help": "How much of an agent's rules the active decisions may take. Decisions that "
        "don't fit in full are listed by title, then counted. Between 500 and 50000.",
    },
    "company_decisions.request_file_per_minute": {
        "label": "Decision requests a minute",
        "area": "knowledge",
        "group": "Company decisions",
        "tier": "advanced",
        "unit": "requests",
        "help": "How many decision requests one person, or their agents, may file a minute. Between 1 and 120.",
    },
    "features.connect_page": {
        "label": "Use {brand} in your AI tool page",
        "area": "integrations",
        "group": "MCP access",
        "tier": "advanced",
        "help": "Adds a page that sets up Claude, Claude Code and other tools in three steps, and sends the Help "
        "menu, the Getting started checklist and a new person's first sign-in there. The welcome tour no longer "
        "starts by itself.",
        "control": "toggle",
    },
    "features.sharepoint_scope_load": {
        "label": "Load one SharePoint scope",
        "area": "server",
        "group": "Data sources",
        "tier": "advanced",
        "help": "Lets admins load a scope on a SharePoint library the connection has never walked, without a "
        "crawl of the whole connection.",
        "control": "toggle",
    },
    "features.sharepoint_site_registration": {
        "label": "Register SharePoint sites by API",
        "area": "server",
        "group": "Data sources",
        "tier": "advanced",
        "help": "Lets a service account named on a SharePoint connection add, remove and list its sites by URL. "
        "A removed site, or one whose grant SharePoint confirms is revoked, is purged from {brand}.",
        "control": "toggle",
    },
    "features.google_group_source": {
        "label": "Manage Google group sync here",
        "area": "access",
        "group": "Group sync",
        "tier": "advanced",
        "help": "Lets admins set up Google Workspace group sync in the Group sync card or with the CLI, "
        "store a service-account key for instances off GCP, and clears the groups of a person deleted from "
        "Workspace. Off by default: group sync keeps running from the environment variables.",
        "control": "toggle",
    },
    "features.okta_groups_upfront": {
        "label": "Create Okta groups before their members sign in",
        "area": "access",
        "group": "Group sync",
        "tier": "advanced",
        "help": "With Okta reading memberships per group, every group the prefix finds is created right away, "
        "with no members yet, so it can be given access before anyone from it signs in. Members join on their "
        "next group sync. Off: a group appears when its first member is synced.",
        "control": "toggle",
    },
    "features.simple_agents_list": {
        "label": "Simple agents list",
        "area": "chat",
        "group": "Chat",
        "tier": "advanced",
        "help": "The Agents page lists {brand} first with her own conversation, then your agents by recent activity, "
        "with a mark only when one needs you. Rename and delete are in each row's menu. On by default.",
        "control": "toggle",
    },
    "features.quick_search": {
        "label": "Quick search",
        "area": "chat",
        "group": "Chat",
        "tier": "advanced",
        "help": "Ctrl/Cmd K and the rail's search open one palette that finds agents, your conversations with them "
        "and words from your earlier plain chats with {brand}, and opens the one you pick. Off, they open the classic search.",
        "control": "toggle",
    },
    "features.diagram_full_screen": {
        "label": "Open diagrams full screen",
        "area": "chat",
        "group": "Chat",
        "tier": "advanced",
        "help": "A diagram or chart in a chat answer or on a guide page opens on the whole screen, fitted to it, with "
        "zoom in, zoom out and dragging to move it. Off, diagrams keep their own full-screen toggle.",
        "control": "toggle",
    },
    "features.person_initials_avatars": {
        "label": "Initials avatars for people",
        "area": "look",
        "group": "Navigation & home",
        "tier": "advanced",
        "help": "A person without a profile photo shows their initials on a soft colour of their own, the same on every "
        "page. Off, they show the generated face.",
        "control": "toggle",
    },
    "features.chat_views": {
        "label": "Interactive chat answers",
        "area": "chat",
        "group": "Chat",
        "tier": "advanced",
        "help": "{brand} may answer with an interactive view (key numbers, charts and tables you can filter, "
        "checklists, a week planner, comparisons, run timelines) when that helps more than text. Short questions "
        "still get short answers. Off by default.",
        "control": "toggle",
    },
    "features.monitored_indicators": {
        "label": "Monitored indicators",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "help": "Agents assess shared and personal indicators on a schedule. Existing and new Home pins start "
        "personal monitoring; unpinning stops it. Home, CLI and MCP use the same saved results. Requires Postgres. "
        "Off by default.",
        "control": "toggle",
    },
    "features.agent_chat_setup": {
        "label": "Create agents from chat",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "help": "A person can ask an agent in a live chat to create a new agent for them, and it is created at once "
        "without an approval card, or create and edit agents from Claude and the CLI. The new agent never gets "
        "more access than the person has. On by default.",
        "control": "toggle",
    },
    "features.approval_levels": {
        "label": "Choose how much agents may do without asking",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "help": "Each person picks in their settings, with an override per agent: always ask, everything except "
        "critical, or everything. Deleting an agent, sharing with everyone and plans always ask; spending over a "
        "wallet budget is refused by the wallet. Off by default.",
        "control": "toggle",
    },
    "features.approval_level_limit": {
        "label": "Agents may act without asking, at most",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "help": "The highest level a person may choose in their settings. A level someone chose above it counts as "
        "this limit until you raise it again. Deleting an agent, sharing with everyone and plans always ask. Tools "
        "an agent's owner pre-approved for it keep skipping the card at every limit. Used only while approval levels "
        "are on.",
        "control": "radio",
        "option_labels": {
            "ask": ["Always ask", "Every action waits, except tools an agent's owner pre-approved"],
            "except_critical": ["Everything except critical", "Live chat requests run without a card"],
            "everything": ["Everything", "Also scheduled, triggered and delegated runs"],
        },
    },
    "features.semantic_drafter_access": {
        "label": "Show tables the auto-draft sweep cannot read",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Semantic layer Health and the admin overview list the uncovered tables the semantic auto-draft "
        "sweep cannot read, with a button that grants the drafter their Data Package. Off by default.",
        "control": "toggle",
    },
    "semantic_layer.annotations_enabled": {
        "label": "Turn on semantic annotations",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "basic",
        "help": "Lets admins approve reviewed caveats and corrections to semantic "
        "models a source owns; every reader of the model then receives them. "
        "Turning it off hides them without deleting them.",
        "control": "toggle",
    },
    "semantic_layer.ossie_0_3_enabled": {
        "label": "Accept Ossie 0.3.0 semantic models",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Lets admins import semantic models written in the current Apache Ossie schema (0.3.0), "
        "for example from the Power BI converter, and adds the Power BI import (model.bim or TMDL project) as a semantic source. "
        "Models in 0.2.0 keep working either way. Off by default.",
        "control": "toggle",
    },
    "semantic_layer.dataset_links_enabled": {
        "label": "Turn on dataset links",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "basic",
        "help": "Lets admins link a semantic model's dataset to a registered table "
        "when the automatic match finds none, and shows datasets that stay "
        "unlinked. Needs the Postgres backend. Turning it off stops showing the "
        "links without deleting them.",
        "control": "toggle",
    },
    "materialize.lock_ttl_seconds": {
        "label": "Reclaim stale lock after",
        "area": "server",
        "group": "Data sources",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long a leftover lock from a crashed refresh is kept before "
        "the next attempt reclaims it, in seconds. Default is 24 hours.",
    },
    "features.disk_guard": {
        "label": "Hold syncs back while the disk is low",
        "area": "server",
        "group": "Storage",
        "tier": "advanced",
        "help": "A table sync waits and retries by itself instead of failing when the data disk is below "
        "the disk floor. Only the Keboola table sync and the materialized sync are held back so far. Off by default.",
        "control": "toggle",
    },
    "disk_guard.floor_gib": {
        "label": "Disk floor",
        "area": "server",
        "group": "Storage",
        "tier": "advanced",
        "unit": "GiB",
        "help": "Free space the data disk should keep, in GiB.",
        "control": "number",
    },
    "disk_guard.floor_pct": {
        "label": "Disk floor as a share of the disk",
        "area": "server",
        "group": "Storage",
        "tier": "advanced",
        "unit": "%",
        "help": "Free space the data disk should keep as a percentage of the disk, above 0 and up to 100.",
        "control": "number",
    },
    "disk_guard.transient_backoff_minutes": {
        "label": "Waits between retries",
        "area": "server",
        "group": "Storage",
        "tier": "advanced",
        "unit": "minutes",
        "help": "How long to wait before each successive retry after a disk shortage. Whole numbers above 0.",
    },
    "disk_guard.max_wait_minutes": {
        "label": "Longest wait for disk",
        "area": "server",
        "group": "Storage",
        "tier": "advanced",
        "unit": "minutes",
        "help": "Longest any wait for disk lasts: a waiting table is checked again at least this often.",
        "control": "number",
    },
    "disk_guard.alert_reminder_hours": {
        "label": "Remind admins every",
        "area": "server",
        "group": "Storage",
        "tier": "advanced",
        "unit": "hours",
        "help": "How often admins are reminded while a disk shortage lasts.",
        "control": "number",
    },
    "guardrails.min_description_chars": {
        "label": "Minimum description length",
        "area": "knowledge",
        "group": "Marketplace & Store",
        "tier": "advanced",
        "unit": "characters",
        "help": "Shortest allowed description for skills, agents and plugins "
        "uploaded to the shared library, in characters. Catches "
        "placeholder text.",
    },
    "guardrails.min_command_description_chars": {
        "label": "Minimum command description length",
        "area": "knowledge",
        "group": "Marketplace & Store",
        "tier": "advanced",
        "unit": "characters",
        "help": "Shortest allowed description for a slash command, in "
        "characters. Lower than for skills because commands "
        "are short actions.",
    },
    "guardrails.min_distinct_words": {
        "label": "Minimum distinct words",
        "area": "knowledge",
        "group": "Marketplace & Store",
        "tier": "advanced",
        "unit": "words",
        "help": "Fewest different words a description must contain. Stops padded "
        "descriptions that repeat one word to reach the length.",
    },
    "guardrails.min_body_chars": {
        "label": "Minimum skill body length",
        "area": "knowledge",
        "group": "Marketplace & Store",
        "tier": "advanced",
        "unit": "characters",
        "help": "Shortest allowed body for a skill or agent file, in characters. Catches empty stubs.",
    },
    "guardrails.enabled": {
        "label": "AI check of uploaded skills",
        "area": "knowledge",
        "group": "Marketplace & Store",
        "tier": "basic",
        "help": "An AI reviews skills people upload to the Store before others can use them.",
        "control": "toggle",
        "essential": 29,
    },
    "guardrails.review_model": {
        "label": "Upload review model",
        "area": "knowledge",
        "group": "Marketplace & Store",
        "tier": "advanced",
        "help": "Which AI tier reviews uploads. Haiku is cheapest and fastest. Sonnet "
        "and Opus catch subtler problems at higher cost per upload.",
    },
    "guardrails.review_max_bytes": {
        "label": "Upload review size",
        "area": "knowledge",
        "group": "Marketplace & Store",
        "tier": "advanced",
        "unit": "bytes",
        "control": "number",
        "help": "How much of an upload the AI check reads. A larger upload waits for an admin. "
        "Default 256 KiB, up to 1968000 bytes. A larger size costs more per check.",
    },
    "guardrails.blocked_quota_per_day": {
        "label": "Blocked uploads per person per day",
        "area": "knowledge",
        "group": "Marketplace & Store",
        "tier": "advanced",
        "unit": "uploads/day",
        "help": "How many blocked or failed-review uploads one person can have "
        "in 24 hours. Stops a script from endlessly retrying.",
    },
    "guardrails.dryrun_reviews_per_hour": {
        "label": "Automated reviews before upload per person per hour",
        "area": "knowledge",
        "group": "Marketplace & Store",
        "tier": "advanced",
        "unit": "reviews/hour",
        "help": "How many new automated reviews one person can start in an hour by checking "
        "an upload before submitting it. Checking the same upload again does not "
        "count. 0 turns the limit off.",
    },
    "guardrails.blocked_bundle_ttl_days": {
        "label": "Keep blocked uploads for",
        "area": "knowledge",
        "group": "Marketplace & Store",
        "tier": "advanced",
        "unit": "days",
        "help": "How many days the files of a blocked upload are kept. The record of it stays. 0 never deletes them.",
    },
    "guardrails.stuck_review_grace_seconds": {
        "label": "Fail a stuck review after",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long an upload may wait for AI review before it is "
        "marked as a review error, in seconds. 0 turns this off.",
    },
    "library.show_unverified_trust": {
        "label": "Label unverified community items",
        "area": "knowledge",
        "group": "Library",
        "tier": "basic",
        "help": "Items made by colleagues but not checked by your team get a visible label.",
        "control": "toggle",
        "essential": 30,
    },
    "features.connection_agent_tool_grants": {
        "label": "Show which connection tools agents get",
        "area": "knowledge",
        "group": "Library",
        "tier": "advanced",
        "help": "The Library and a connection's page tell an admin which tools their agents can use: agents run "
        "under their owner's group grants, so a tool granted to none of the admin's groups is marked as not "
        "reaching them. Off by default.",
        "control": "toggle",
    },
    "library.rail_bands": {
        "label": "Show Library sections in sidebar",
        "area": "knowledge",
        "group": "Library",
        "tier": "advanced",
        "help": "Shows Marketplace, Data Packages and Memory as separate sidebar rows next "
        "to Library. Off by default, and they stay reachable from the Library.",
    },
    "marketplace.curators_url": {
        "label": "Curators page link",
        "area": "knowledge",
        "group": "Marketplace & Store",
        "tier": "basic",
        "help": "Where the See all curators link on the Marketplace points, for "
        "example an internal wiki page. Empty hides the link.",
        "hidden": "unused",
    },
    "marketplace.git_cache_max_mb": {
        "label": "Marketplace download cache size",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "MB",
        "help": "Disk space in MB the server may use for prepared marketplace "
        "downloads; the least recently used ones are cleared first.",
    },
    "connectors.globals": {
        "label": "Settings sent to every analyst's computer",
        "area": "data",
        "group": "Connector params",
        "tier": "advanced",
        "help": "Settings written to every analyst's environment file, as name and value "
        "pairs. Keep passwords and server secrets out of it.",
    },
    "chat.provider": {
        "label": "Chat engine",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "help": "Which engine runs chat conversations: the built-in agent or Docker. Needs a "
        "restart. Only shows if already set.",
    },
    "chat.harness": {
        "label": "Sandbox chat engine",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "help": "Which engine runs inside Docker sandboxes: claude-code or copilot. Unset, it is copilot on "
        "Postgres and claude-code otherwise. Copilot requires its conversation rollout and durable-run "
        "prerequisites on Postgres. Changing the engine needs a restart.",
    },
    "chat.copilot.conversation.model": {
        "label": "Copilot conversation model",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "help": "Model for interactive Copilot conversations with no pinned model. A model that an OpenAI, "
        "OpenAI-compatible or Google Cloud (Vertex) named provider lists runs them all on that provider as one fixed model, while Copilot on named "
        "providers is on. Left on a Claude model, automatic model tiers choose the model. Read at each turn; "
        "an agent's pinned model wins.",
    },
    "chat.copilot.conversation.reasoning_effort": {
        "label": "Copilot conversation reasoning effort",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "help": "Reasoning effort for interactive Copilot conversations: low, medium, high or max. "
        "Read at each turn; an agent's pinned model determines its effort.",
    },
    "chat.copilot.work.model": {
        "label": "Copilot work model",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "help": "Model for unattended and delegated Copilot work with no pinned model. A model that an OpenAI, "
        "OpenAI-compatible or Google Cloud (Vertex) named provider lists runs it all on that provider as one fixed model, while Copilot on "
        "named providers is on. Left on a Claude model, automatic model tiers choose the model. Read at each "
        "turn; an agent's pinned model wins.",
    },
    "chat.copilot.work.reasoning_effort": {
        "label": "Copilot work reasoning effort",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "help": "Reasoning effort for unattended and delegated Copilot work: low, medium, high or max. "
        "Read at each turn; an agent's pinned model determines its effort.",
    },
    "chat.copilot.background_run_budget_usd": {
        "label": "Copilot background run budget",
        "area": "costs",
        "group": "Chat limits",
        "tier": "advanced",
        "unit": "USD",
        "control": "money",
        "help": "Observed-spend limit for one conversation background run. Must be positive and finite. "
        "Read at admission and dispatch; smaller agent and conversation limits still apply. "
        "Increasing it does not enlarge an admitted run. This is not an invoice guarantee.",
    },
    "chat.copilot.background_run_model": {
        "label": "Copilot background run model",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "help": "Claude model for a conversation's background run, at high reasoning effort: claude-haiku-5-5, "
        "claude-sonnet-5-5 or claude-opus-5-5. Read at each admission; an admitted run keeps its model.",
    },
    "chat.copilot.background_run_time_limit_seconds": {
        "label": "Copilot background run time limit",
        "area": "costs",
        "group": "Chat limits",
        "tier": "advanced",
        "unit": "seconds",
        "help": "Longest a conversation's background run may take, from 60 to 3600 seconds. Read at each "
        "admission and clamped to the agent's response timeout; an admitted run keeps its deadline.",
    },
    "chat.copilot.choice.models": {
        "label": "Models people can choose",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "help": "Models a person may choose for a Copilot conversation in the message box: Claude models and models "
        "a named provider serves to chat. Empty offers no choice.",
    },
    "chat.copilot.routing.max_changes": {
        "label": "Copilot tier changes per turn",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "control": "number",
        "help": "Most accepted model-tier requests in one turn, from 1 to 32. Read on every provider attempt.",
    },
    "chat.copilot.routing.light.model": {
        "label": "Copilot light model",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "control": "text",
        "help": "Model for the light Copilot tier: a Claude model, or a model a named provider serves to chat. "
        "The three tiers are all Claude models or all named providers' models: "
        "OpenAI on its own, or OpenAI-compatible and Google Cloud (Vertex) together. Read on every provider "
        "attempt; an agent's pinned model wins.",
    },
    "chat.copilot.routing.light.reasoning_effort": {
        "label": "Copilot light reasoning effort",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "control": "text",
        "help": "Reasoning effort for the light Copilot tier: low, medium, high or max; low, medium or high for "
        "a named provider's model, where unset uses the provider's own. "
        "Read on every provider attempt; an agent's pinned model determines its effort.",
    },
    "chat.copilot.routing.standard.model": {
        "label": "Copilot standard model",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "control": "text",
        "help": "Model for the standard Copilot tier: a Claude model, or a model a named provider serves to chat. "
        "The three tiers are all Claude models or all named providers' models: "
        "OpenAI on its own, or OpenAI-compatible and Google Cloud (Vertex) together. Read on every provider "
        "attempt; an agent's pinned model wins.",
    },
    "chat.copilot.routing.standard.reasoning_effort": {
        "label": "Copilot standard reasoning effort",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "control": "text",
        "help": "Reasoning effort for the standard Copilot tier: low, medium, high or max; low, medium or high for "
        "a named provider's model, where unset uses the provider's own. "
        "Read on every provider attempt; an agent's pinned model determines its effort.",
    },
    "chat.copilot.routing.heavy.model": {
        "label": "Copilot heavy model",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "control": "text",
        "help": "Model for the heavy Copilot tier: a Claude model, or a model a named provider serves to chat. "
        "The three tiers are all Claude models or all named providers' models: "
        "OpenAI on its own, or OpenAI-compatible and Google Cloud (Vertex) together. Read on every provider "
        "attempt; an agent's pinned model wins.",
    },
    "chat.copilot.routing.heavy.reasoning_effort": {
        "label": "Copilot heavy reasoning effort",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "control": "text",
        "help": "Reasoning effort for the heavy Copilot tier: low, medium, high or max; low, medium or high for "
        "a named provider's model, where unset uses the provider's own. "
        "Read on every provider attempt; an agent's pinned model determines its effort.",
    },
    "access_policies.native_preview_enabled": {
        "label": "Preview policies on BigQuery",
        "area": "access",
        "group": "Access policies",
        "tier": "advanced",
        "help": "Previews of a policy on a BigQuery table that stays in the warehouse run on "
        "BigQuery itself, within the two limits below, instead of reading the table through "
        "the server.",
        "control": "toggle",
    },
    "access_policies.native_preview_max_personas": {
        "label": "Personas per native preview",
        "area": "access",
        "group": "Access policies",
        "tier": "advanced",
        "help": "Most personas one preview on BigQuery may run, one count query each. Default 10.",
    },
    "access_policies.native_preview_max_bytes": {
        "label": "Native preview size cap",
        "area": "access",
        "group": "Access policies",
        "tier": "advanced",
        "unit": "GiB",
        "display_scale": 1073741824,
        "help": "Most data one preview on BigQuery may process, estimated before it runs. "
        "Default 10 GiB; 0 removes the cap.",
    },
    "features.request_read_memo": {
        "label": "Remember repeated reads in a request",
        "area": "server",
        "group": "Server",
        "tier": "advanced",
        "help": "Pages that load many pieces at once read each repeated row from the database once per "
        "request. Turn off only if a page ever shows data that is out of date. On by default.",
        "control": "toggle",
    },
    "features.admin_server_resources": {
        "label": "Show server resources to admins",
        "area": "server",
        "group": "Server",
        "tier": "advanced",
        "help": "The data disk, the size of the synced extracts, memory and CPU on the admin dashboard, in "
        "`agnes admin resources`, and a Needs fixing row when the data disk is at or below twice the disk guard floor.",
        "control": "toggle",
    },
    "access_policies.max_bytes_per_auto_snapshot": {
        "label": "Auto-snapshot size cap",
        "area": "access",
        "group": "Access policies",
        "tier": "advanced",
        "unit": "GiB",
        "display_scale": 1073741824,
        "help": "Size cap for automatic snapshots taken for "
        "policy-protected tables. Default 10 GiB. Only "
        "shows if already set.",
    },
    "data_apps.enabled": {
        "label": "Hosted apps on",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "help": "Shows whether hosted apps are on. It is locked and needs the apps Compose "
        "profile enabled when the server is deployed.",
        "hidden": "locked",
    },
    "data_apps.allow_same_origin": {
        "label": "Serve apps on main origin",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "help": "Shows whether hosted apps are served from the main address. This "
        "is a deliberate security lock and cannot be changed here.",
        "hidden": "locked",
    },
    "data_apps.object_store.backend": {
        "label": "File storage type",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "help": "Where hosted apps keep their own files: s3 (any S3-compatible storage, "
        "keys in the vault), gcs (Google Cloud Storage through the instance's own "
        "identity, no key) or local (a folder on the instance's data disk). "
        "Defaults to s3.",
    },
    "data_apps.object_store.root": {
        "label": "File storage folder",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "help": "For the local type only: the folder, inside the instance data "
        "directory, where hosted-app files are kept. Leave empty for the default.",
    },
    "data_apps.object_store.bucket": {
        "label": "File storage bucket",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "help": "The bucket hosted apps store their own files in, for the s3 and gcs "
        "types. Files answer unavailable until this is set.",
    },
    "data_apps.object_store.prefix": {
        "label": "File storage key prefix",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "help": "A folder-like prefix under the bucket, so hosted-app files share "
        "a bucket with other data without colliding. Leave empty for none.",
    },
    "data_apps.object_store.endpoint_url": {
        "label": "File storage endpoint",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "help": "Address of your S3-compatible storage if you host it "
        "yourself, for example https://storage.example.com. Leave "
        "empty to use the provider's default.",
    },
    "data_apps.object_store.region": {
        "label": "File storage region",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "help": "The region of the file storage bucket. Leave empty if your storage does not need one.",
    },
    "data_apps.files_max_file_bytes": {
        "label": "Largest app file",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "unit": "MiB",
        "display_scale": 1048576,
        "help": "The largest single file a hosted app may store.",
    },
    "data_apps.files_max_files_per_app": {
        "label": "Files kept per app",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "unit": "files",
        "help": "How many files one hosted app may store at once.",
    },
    "data_apps.files_max_total_bytes_per_app": {
        "label": "File storage per app",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "unit": "GiB",
        "display_scale": 1073741824,
        "help": "Total size of all files one hosted app may store at once.",
    },
    "data_apps.deployments_keep": {
        "label": "Deployment history kept",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "unit": "deployments",
        "help": "How many past deployments one hosted app keeps a history row for.",
    },
    "data_apps.code_open_max_bytes": {
        "label": "Largest file opened in Code",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "unit": "KiB",
        "display_scale": 1024,
        "help": "The largest file the Code tab opens as text. A bigger file is listed but not shown.",
    },
    "data_apps.code_tree_max_entries": {
        "label": "Files listed in Code",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "unit": "files",
        "help": "How many files the Code tab lists before it cuts the file tree.",
    },
    "data_apps.code_upload_max_file_bytes": {
        "label": "Largest file added in Code",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "unit": "MiB",
        "display_scale": 1048576,
        "help": "The largest single file someone can add to a draft in the Code tab.",
    },
    "data_apps.code_upload_max_bytes": {
        "label": "Largest upload in Code",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "unit": "MiB",
        "display_scale": 1048576,
        "help": "The total size of one upload to a draft in the Code tab.",
    },
    "data_apps.code_upload_max_files": {
        "label": "Files in one upload in Code",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "unit": "files",
        "help": "How many files one upload to a draft in the Code tab may hold.",
    },
    "data_apps.trash_retention_days": {
        "label": "Days an app stays in trash",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "unit": "days",
        "help": "How long an app stays in trash before a daily cleanup deletes it permanently, freeing its slug. "
        "Zero keeps apps in trash until someone deletes them. The cleanup never deletes the data an app collected.",
    },
    "data_apps.max_apps_per_user": {
        "label": "Apps per person",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "unit": "apps",
        "help": "How many apps one person may own at once. Drafts and apps in trash do not count, "
        "and admins are not limited.",
    },
    "data_apps.max_idle_timeout_s": {
        "label": "Longest idle time an owner can set",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "unit": "seconds",
        "help": "The longest time an app owner can let an idle app stay awake before it sleeps; 7200 is two "
        "hours. Admins can set a longer time on any app, and apps already above the limit keep their setting.",
    },
    "data_apps.stop_paused_after_s": {
        "label": "Free a paused app's memory after",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long an app asleep in pause mode keeps its memory before it is removed to free it; 14400 is "
        "four hours, 0 keeps paused apps paused. Its next visit starts it again, as in recreate mode. An owner "
        "can set a shorter time on an app, an admin any time.",
    },
    "features.data_app_owner_pause": {
        "label": "Owners can choose pause mode",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "help": "A paused app wakes instantly but keeps its memory while asleep. Off: only admins set pause "
        "mode, and apps already paused keep it.",
        "control": "toggle",
    },
    "artifacts.enabled": {
        "label": "Artifacts on",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Shows whether artifacts are on. It needs a reader address and an object "
        "store set in the instance configuration file.",
        "hidden": "locked",
    },
    "agent_profiles.enabled": {
        "label": "Agent profiles on",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "help": "Shows whether agent profiles are on. It can only be switched off through the server environment.",
        "hidden": "locked",
    },
    "agents.inbound_triggers.enabled": {
        "label": "Inbound agent triggers",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "help": "Shows whether outside systems can trigger agents. It is a "
        "security lock and only signed requests are accepted when on.",
        "hidden": "locked",
    },
    "ai.provider": {
        "label": "AI company",
        "area": "ai",
        "group": "AI provider",
        "tier": "basic",
        "help": "Who runs the AI behind summaries, analysis and checks.",
        "control": "radio",
        "option_labels": {
            "anthropic": ["Anthropic", "Claude models, direct"],
            "vertex": ["Google Cloud (Vertex AI)", "Claude through your Google Cloud account"],
            "openai_compat": ["Other compatible service", "A gateway that speaks the OpenAI format"],
            "google": ["Google Gemini", "Gemini models with the AI key"],
            "openai": ["OpenAI", "GPT models with the AI key"],
        },
        "essential": 4,
    },
    "features.inprocess_llm_runtime_enabled": {
        "label": "Run AI calls on any provider",
        "area": "ai",
        "group": "AI provider",
        "tier": "advanced",
        "help": "Runs the server's own AI calls and the personal agent on one runtime inside {brand}, and adds Google "
        "Gemini and OpenAI as AI companies. Chat is unchanged. Off by default.",
        "control": "toggle",
    },
    "features.ai_settings_redesign": {
        "label": "Show AI providers as one list",
        "area": "ai",
        "group": "AI provider",
        "tier": "advanced",
        "help": "Shows every AI provider of this instance, including chat's, as one list with forms to add and edit "
        "them, instead of separate fields and a JSON block, and the models for {brand}'s own work and for chat under "
        "it as pickers. Nothing about how AI calls run changes. Off by default.",
        "control": "toggle",
    },
    "features.llm_model_routing_enabled": {
        "label": "Route AI calls by task",
        "area": "ai",
        "group": "AI provider",
        "tier": "advanced",
        "help": "Lets each AI call take its model from the routes and tiers you set, so light tasks can use a "
        "cheaper model and hard ones a stronger one. Also lets {brand} repeat a sample of agent runs that only read "
        "data in the background on other models and compare the answers (shadow runs), once a sample rate and a "
        "daily budget are set; nothing is shown to people. Off by default.",
        "control": "toggle",
    },
    "agent_review.reviewer_model": {
        "label": "Run review model",
        "area": "ai",
        "group": "Agent run review",
        "tier": "advanced",
        "help": "The Claude model that checks an agent run's answer before it is delivered. Set here for the whole "
        "instance, never taken from the agent's own model setting; a model route for agent_review/run_review wins.",
    },
    "agent_review.shadow.sample_rate": {
        "label": "Shadow run sample rate",
        "area": "ai",
        "group": "Agent run review",
        "tier": "advanced",
        "help": "Share of eligible agent runs, from 0 to 1, repeated as shadow runs. 0 turns them off.",
    },
    "agent_review.shadow.daily_budget_usd": {
        "label": "Shadow run daily budget",
        "area": "ai",
        "group": "Agent run review",
        "tier": "advanced",
        "unit": "USD",
        "help": "Most all shadow runs, their reviews and the judge may spend in a UTC day. 0 turns them off.",
    },
    "agent_review.shadow.arms": {
        "label": "Shadow run models",
        "area": "ai",
        "group": "Agent run review",
        "tier": "advanced",
        "help": "One shadow run per entry: a Claude model id, optionally followed by +review or +review@ and the "
        "model id that reviews it.",
    },
    "agent_review.shadow.judge_model": {
        "label": "Shadow run judge model",
        "area": "ai",
        "group": "Agent run review",
        "tier": "advanced",
        "help": "The Claude model that compares a shadow run's answer with the real one.",
    },
    "ai.model": {
        "label": "AI model",
        "area": "ai",
        "group": "AI provider",
        "tier": "basic",
        "help": "Which model answers by default. Faster models cost less; stronger ones handle harder questions.",
        "control": "model",
        "essential": 6,
    },
    "ai.api_key": {
        "label": "AI key",
        "area": "ai",
        "group": "AI provider",
        "tier": "basic",
        "help": "The key that lets {brand} use the AI company's service for summaries, analysis and "
        "checks. It's billed to your account. Chat uses its own key, set in the Chat area.",
        "control": "secret",
        "essential": 5,
    },
    "ai.vertex.project_id": {
        "label": "Vertex project",
        "area": "ai",
        "group": "AI provider",
        "tier": "advanced",
        "help": "The Google Cloud project that runs and pays for AI calls when the provider is Vertex.",
    },
    "ai.vertex.region": {
        "label": "Vertex region",
        "area": "ai",
        "group": "AI provider",
        "tier": "advanced",
        "help": "Where Vertex AI calls are sent, such as global, eu, us or europe-west1; empty means global.",
    },
    "ai.vertex.model_regions": {
        "label": "Region per model",
        "area": "ai",
        "group": "AI provider",
        "tier": "advanced",
        "help": "Send a specific model to a different region when the main region does "
        "not offer it, for example an older Claude model.",
    },
    "ai.vertex.request_labels": {
        "label": "Extra billing labels",
        "area": "ai",
        "group": "AI provider",
        "tier": "advanced",
        "help": "Your own fixed labels added to the billing labels that Claude calls and Gemini generation calls on Vertex carry, such as a "
        "cost centre. Setting agnes_instance here replaces the instance's name.",
    },
    "ai.tiers": {
        "label": "Model tiers",
        "area": "ai",
        "group": "AI provider",
        "tier": "advanced",
        "help": "The model behind each tier: light, standard and heavy. An unset tier keeps "
        "today's default. Used while Route AI calls by task is on.",
    },
    "ai.routes": {
        "label": "Model routes",
        "area": "ai",
        "group": "AI provider",
        "tier": "advanced",
        "help": "Which tier or model each kind of AI work uses. Key a workload, or "
        "workload/purpose; the value is a tier or a model id. Used while Route AI calls by task is on.",
    },
    "ai.cascades": {
        "label": "Model cascades",
        "area": "ai",
        "group": "AI provider",
        "tier": "advanced",
        "help": "For a route key, the tier or model that reruns a call once when its "
        "structured answer fails a check. A cascade needs a route under the same key in Model routes, "
        "and a model with no built-in price needs one in Admin-set prices.",
    },
    "ai.fallbacks": {
        "label": "Model fallbacks",
        "area": "ai",
        "group": "AI provider",
        "tier": "advanced",
        "help": "For a route key, the tiers or models, comma-separated and tried in order, that a call moves "
        "to when its model is unreachable, rate-limited, out of quota or failing upstream. Fallbacks need a "
        "route under the same key in Model routes, and a model with no built-in price needs one in "
        "Admin-set prices.",
    },
    "ai.prices": {
        "label": "Admin-set prices",
        "area": "ai",
        "group": "AI provider",
        "tier": "advanced",
        "help": "What a model with no built-in price costs, so its calls are not costed at Claude Opus "
        "rates. The key is the model id; the value is USD per million tokens, as input=0.30 output=2.50, "
        "optionally with cache_read= and cache_write=. Without cache_read the model counts as not "
        "caching prompts.",
    },
    "ai.providers": {
        "label": "Named providers",
        "area": "ai",
        "group": "AI provider",
        "tier": "advanced",
        "help": "Other AI companies or OpenAI-compatible gateways next to the one above, each named and listing the "
        "model ids it serves; a model route or tier that names one of those models runs there. A named provider "
        "this instance does not use yet is saved only once you confirm it, since customer data goes there. Once "
        "saved, each one that needs a key has a card for it under Connections; agnes admin ai-key set --provider "
        "NAME sets the same key. Used while Route AI calls by task is on.",
    },
    "auth.providers": {
        "label": "How people sign in",
        "area": "access",
        "group": "Sign-in",
        "tier": "basic",
        "help": "The ways people can sign in. Ticked ones are on.",
        "control": "checks",
        "option_labels": {
            "google": ["Google", ""],
            "email": ["Email link", ""],
            "password": ["Password", ""],
            "keboola": ["Keboola", ""],
            "microsoft": ["Microsoft", ""],
        },
        "essential": 1,
    },
    "auth.google.*": {
        "label": "Google OAuth client",
        "area": "access",
        "group": "Sign-in",
        "tier": "advanced",
        "help": "Google sign-in keys. Not editable here, and they are most likely set through the server environment.",
        "hidden": "locked",
    },
    "server.public_url": {
        "label": "Public address",
        "area": "server",
        "group": "Server",
        "tier": "basic",
        "help": "The web address people use to reach {brand}. Links in Slack and emails use it.",
        "control": "text",
        "essential": 45,
    },
    "server.gateway_url": {
        "label": "Gateway process address",
        "area": "server",
        "group": "Server",
        "tier": "advanced",
        "help": "Only for an instance split into api and gateway processes: the address an api process uses "
        "to reach the gateway process, for example http://gateway:8000. Empty: agent questions go through the "
        "public address.",
        "control": "text",
    },
    "server.hostname": {
        "label": "Telegram verification host",
        "area": "server",
        "group": "Server",
        "tier": "advanced",
        "help": "The host name used by the Telegram bot for verification. Saving it here does "
        "not reach the bot, so it currently has no effect.",
        "hidden": "duplicate",
    },
    "server.host": {
        "label": "Server host",
        "area": "server",
        "group": "Server",
        "tier": "advanced",
        "help": "The address the server binds to. Nothing reads it live, so changing it currently has no effect.",
        "hidden": "unused",
    },
    "theme.*": {
        "label": "Custom brand colors and fonts",
        "area": "look",
        "group": "Branding",
        "tier": "advanced",
        "help": "Custom brand colors, fonts and corner radius, entered as a JSON object. All optional. "
        "Anything you leave out keeps the default.",
    },
    "email.from_address": {
        "label": "Email sender address",
        "area": "integrations",
        "group": "Email",
        "tier": "basic",
        "help": "The address {brand} sends email from. The mail server itself is set up on the server.",
        "control": "text",
        "essential": 31,
    },
    "telegram.domain_suffix": {
        "label": "Telegram domain suffix",
        "area": "integrations",
        "group": "Telegram",
        "tier": "advanced",
        "help": "Nothing reads this yet, so it currently has no effect. The Telegram bot "
        "takes its settings from the server's static files.",
        "hidden": "unused",
    },
    "instance.logo_mark_svg": {
        "label": "Square logo mark",
        "area": "look",
        "group": "Branding",
        "tier": "advanced",
        "help": "A square version of your logo for the collapsed side menu and the chat welcome. "
        "Upload a PNG or SVG file. It shows only when Logo is set.",
        "control": "upload",
    },
    "instance.overview": {
        "label": "Home page overview",
        "area": "look",
        "group": "Navigation & home",
        "tier": "advanced",
        "help": "The overview text shown on the Home page. Empty shows the default text.",
    },
    "instance.privacy_policy_url": {
        "label": "Privacy policy link",
        "area": "look",
        "group": "Branding",
        "tier": "advanced",
        "help": "Link to your privacy policy, shown to people using the instance. Empty hides the link.",
    },
    "instance.workspace_dir": {
        "label": "Analyst workspace folder name",
        "area": "look",
        "group": "Branding",
        "tier": "advanced",
        "help": "The folder name analysts get on their computer. Letters, digits, dots, dashes and underscores only.",
    },
    "instance.custom_preamble": {
        "label": "Install prompt preamble",
        "area": "server",
        "group": "Custom code",
        "tier": "advanced",
        "help": "Extra text added at the start of the install prompt that analysts "
        "paste into their AI assistant. Empty adds nothing.",
    },
    "query.max_sql_bytes": {
        "label": "Max query length",
        "area": "server",
        "group": "Data sources",
        "tier": "advanced",
        "unit": "KB",
        "display_scale": 1024,
        "help": "The longest query text the server accepts. Longer queries are refused before they run.",
    },
    "features.mcp_skill_read": {
        "label": "Read skills over MCP",
        "area": "integrations",
        "group": "MCP access",
        "tier": "advanced",
        "help": "An assistant connected over MCP can read one skill's full instructions, in parts, "
        "and is told to load a matching skill before it acts.",
        "control": "toggle",
    },
    "features.mcp_passthrough_images": {
        "label": "Images from MCP tools",
        "area": "integrations",
        "group": "MCP access",
        "tier": "advanced",
        "help": "An image a connected MCP source's tool returns reaches the agent as an image, "
        "within the image limits below. Images from a tool that masks personal fields, and from "
        "a failed call, are withheld.",
        "control": "toggle",
    },
    "features.agent_instruction_history": {
        "label": "Instruction history",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "help": "An agent's owner sees every earlier version of the agent's instructions and can restore one. "
        "Versions are recorded whether this is on or off.",
        "control": "toggle",
    },
    "features.agent_artifact_reach": {
        "label": "Agents reach their owner's artifacts",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "help": "An agent profile can read and comment on every artifact its owner can open, not only the ones it "
        "published. A shared agent only reaches what both people can open.",
        "control": "toggle",
    },
    "features.artifact_static_previews": {
        "label": "Static artifact previews",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Artifact cards in the list show the cover image or a placeholder instead of a live preview, "
        "so the list opens faster.",
        "control": "toggle",
    },
    "features.artifact_mcp_live_data": {
        "label": "MCP tool data in artifact queries",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "A report's live data may fetch rows from approved MCP tools as each reader, with their own "
        "sign-in, and query them with SQL.",
        "control": "toggle",
    },
    "features.artifact_comment_emails": {
        "label": "Email replies to comment threads",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "A reply in an artifact comment thread emails everyone who started or replied in it. Each person "
        "can choose All, Mentions only or None on their profile.",
        "control": "toggle",
    },
    "features.artifact_viewer": {
        "label": "New artifact viewer",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Opening an artifact shows it first, with what changed since you last looked, one Share dialog and "
        "its settings in one sheet. The Artifacts list adds Quick look.",
        "control": "toggle",
    },
    "features.artifact_comment_flow": {
        "label": "Comment flow on the review page",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "On the review page, Cmd/Ctrl+C copies the selected passage while you keep writing a comment, "
        "and selecting other text no longer replaces the passage of a comment you have started (on a computer, not a "
        "phone). Cmd/Ctrl+Enter sends a comment and Esc closes an empty comment box. The reader menu of every "
        "document shows the Open comments count.",
        "control": "toggle",
    },
    "features.artifact_live_direct": {
        "label": "Faster live-data opening",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Each server keeps an artifact version's checked query set in memory instead of checking it "
        "again on every request, and refuses a query at run time when a table it reads has turned remote "
        "and the artifact does not allow remote tables. A per-reader report opens with one request that streams "
        "each result as it finishes; Check numbers is hidden on reports that open this way.",
        "control": "toggle",
    },
    "features.artifact_recently_opened": {
        "label": "Recently opened artifacts",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Each person gets their own history of the artifacts they opened in the browser or in an iPhone "
        "app version that counts them. Only they can see it, shorten how long it is kept or clear it.",
        "control": "toggle",
    },
    "features.artifact_offline_copies": {
        "label": "Saved copies in the iPhone app",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "People can save an artifact on their iPhone and read it without a connection for up to 14 days "
        "after the last check. Turning this off deletes the copies on a phone the next time it connects.",
        "control": "toggle",
    },
    "features.artifact_prepared_numbers": {
        "label": "Keep my numbers ready",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Readers of a report where everyone sees their own numbers can have them kept encrypted and "
        "prepared each working-day morning with their own sign-in. Turning this off deletes every kept number.",
        "control": "toggle",
    },
    "features.artifact_live_cursors": {
        "label": "Live cursors on artifact documents",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Signed-in readers of the same document see each other's cursor and name, and the reader menu "
        "shows who is reading now. Each reader chooses whether they are shown, and an artifact's Editors can "
        "turn it off for that artifact.",
        "control": "toggle",
    },
    "features.artifact_guests": {
        "label": "Artifact guests",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "A person outside the organization who was invited to one artifact signs in to it with a code "
        "sent to their email, and gets access to that artifact only. Needs email delivery.",
        "control": "toggle",
    },
    "features.artifact_guests_enabled": {
        "label": "Allow artifact guests",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Turn off to end every guest session and unused sign-in code at once. They stay ended when you "
        "turn it on again. Members are not affected.",
        "control": "toggle",
    },
    "features.artifact_embeds": {
        "label": "Embeds in artifact pages",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "A link marked data-agnes-embed to YouTube, Vimeo, Loom or Figma becomes a card that plays in "
        "a separate window, and a marked Google Sheets or Docs link shows inline on pages without live data or "
        "form responses. Off, every such link stays an ordinary link.",
        "control": "toggle",
    },
    "features.artifact_access_request_context": {
        "label": "Context on the Request access page",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "The page a person lands on after opening an artifact link they cannot read shows who owns the "
        "artifact, who the request goes to and when it was last updated, before they send the request.",
        "control": "toggle",
    },
    "features.artifact_quick_share": {
        "label": "Share dialog and share from email",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Share opens one dialog with access requests, people and groups, their roles and who can open the "
        "link. An owner answers an access request with a role, also straight from the request email.",
        "control": "toggle",
    },
    "features.artifact_watch_manager_events": {
        "label": "Read and Expiry on watch channels",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "An artifact's owner and Editors can get Read and Expiry events through one of their saved watch "
        "channels instead of adding a webhook to every artifact. Readers never get them.",
        "control": "toggle",
    },
    "features.artifact_data_approvals": {
        "label": "Live data decided per person",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Someone the live-data service account may not serve does not get an artifact's numbers, and "
        "everyone else keeps them. Off: one such person stops the numbers for everyone.",
        "control": "toggle",
    },
    "features.artifact_settings_redesign": {
        "label": "Focused artifact settings",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Configure reader tools and lifecycle in a focused panel. Final marks a completed creation phase "
        "and remains editable. An optional webhook notifies downstream processes when it becomes Final.",
        "control": "toggle",
    },
    "features.artifact_status": {
        "label": "Draft/Final status and valid-until dates",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Authors mark artifacts Draft or Final and set a valid-until date with reminders. Off: no status or "
        "valid-until appears anywhere and stored values return when it is turned back on.",
        "control": "toggle",
    },
    "features.artifact_reader_version": {
        "label": "Keep readers on the last approved version",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "With per-reader data, readers keep seeing the newest version that passed its security check, "
        "with its live data, until the current version passes. Editors see the current version and which "
        "version readers see. Off: readers see the current version, its data held until the check passes.",
        "control": "toggle",
    },
    "features.artifact_space_reader": {
        "label": "Published Spaces",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Spaces have a published homepage with grouped cards or a list, full-page document reading "
        "and a return to the Space. Each document keeps its own sharing. Requires Artifact knowledge for agents.",
        "control": "toggle",
    },
    "features.better_search": {
        "label": "Better artifact search",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "A search finds artifacts with any of its words, ranked by relevance. With an embedding model below it also ranks by meaning and shows the section that matched best. Off by default.",
        "control": "toggle",
    },
    "features.collections_rerank": {
        "label": "Re-rank Collections search results",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "Collections search re-orders its best passages with the search re-ranker, so their text goes to it. "
        "Off by default; needs a re-ranker under search.reranker.",
        "control": "toggle",
    },
    "features.search_index_mirror": {
        "label": "Copy writes into the one search index",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "Keeps the one search index up to date with notes, artifact sections and Collection chunks. Turn it on "
        "before the switches that read the index. Off by default; rows already copied stay when it is turned off.",
        "control": "toggle",
    },
    "features.artifact_search_index": {
        "label": "Artifact search from the one index",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "Searches artifacts by meaning and finds nearby ones in the one search index. Who may find which "
        "artifact does not change. Needs better search and pgvector. Off by default.",
        "control": "toggle",
    },
    "features.bge_m3_default": {
        "label": "BGE-M3 as the default search model",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "Off: an instance that sets no built-in search model keeps BGE-small and embeds no stored text again. On: it moves to BGE-M3 and embeds its stored texts again in the background. Off by default.",
        "control": "toggle",
    },
    "search.keboola_gpu_applied": {
        "label": "Keboola GPU copied values",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "What choosing Keboola GPU copied into the model settings. The server writes it.",
        "hidden": "internal",
    },
    "features.keboola_gpu_search": {
        "label": "Keboola GPU search model",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "Lets the search model Keboola GPU be chosen. Whoever runs the server switches it on. Off by default.",
        "hidden": "internal",
    },
    "search.embeddings.builtin_model": {
        "label": "Search model",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "A built-in model reads document collections and artifacts when no model address or provider is set below, and always reads notes, session analysis and company memory search. Keboola GPU fills in the embedding and re-ranking model settings below from this server's setup. Changing the model re-embeds stored texts in the background; until then a text matches by words only.",
        "control": "radio",
        "option_labels": {
            "bge-small": [
                "BGE-small",
                "English only, 384 numbers per text. Used while the switch bge_m3_default is off.",
            ],
            "bge-m3": [
                "BGE-M3",
                "Many languages, 1024 numbers per text. About 10 times slower on a CPU: set it on one instance and watch the CPU.",
            ],
            "keboola-gpu": [
                "Keboola GPU",
                "A model service run by Keboola. You add only its access key (agnes admin search-key set). Sent to it: text of documents and artifacts, search queries and the text found for them, and the Brain's open knowledge questions, source gaps and the memory items compared with them.",
            ],
        },
    },
    "search.embeddings.background_cpu_percent": {
        "label": "Background embedding CPU share",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "How much of a CPU the built-in model may use to embed stored texts in the background. A smaller number leaves more room for the app and takes longer. Not used with a model address or provider below.",
        "unit": "percent",
        "control": "number",
    },
    "search.embeddings.background_cpu_percent_max": {
        "label": "Background embedding CPU ceiling",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "The most of a CPU that each background embedding job may use while the app is idle (two jobs can run at once). It starts at the share above, rises while nothing waits for CPU and falls back to it as soon as something does. Set it equal to the share above to keep it fixed. Not used with a model address or provider below.",
        "unit": "percent",
        "control": "number",
    },
    "search.embeddings.provider": {
        "label": "Embedding model provider",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "An “Other compatible service” provider from the AI providers list, so a model server is entered once. Its address plus /embeddings is called with that provider's own key, never the search key; with no key saved, none is sent. Sent to it: text of documents and artifacts, search queries and, with a bge-m3 model, the Brain's open knowledge questions, source gaps and the memory items compared with them. Notes, session analysis and company memory search stay on the built-in model. Set the model below too. An address typed below wins over this.",
        "control": "text",
    },
    "search.embeddings.url": {
        "label": "Embedding model address",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "Address of an OpenAI-compatible embeddings endpoint. Its host must be on the deployment's allowlist for AI model hosts. Empty, with the provider and model also empty, uses the model built into the image. Set with the model, it serves artifact search and Collections. Sent to it: text of documents and artifacts, search queries and, with a bge-m3 model, the Brain's open knowledge questions, source gaps and the memory items compared with them. Notes, session analysis and company memory search stay on the built-in model. Removing it, or pointing it elsewhere, keeps the stored vectors while the model, its vector length and its revision stay the same.",
    },
    "search.embeddings.model": {
        "label": "Embedding model",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "Model name the endpoint serves, for example BAAI/bge-m3.",
    },
    "search.embeddings.model_revision": {
        "label": "Embedding model revision",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "Optional label of the model's weights, for example a release tag. Change it when new weights are served under the same model name: every artifact is then indexed again.",
    },
    "search.embeddings.dimensions": {
        "label": "Embedding size",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "Length of the vectors the model returns: 1024 for BAAI/bge-m3.",
        "control": "number",
    },
    "search.embeddings.timeout_ms": {
        "label": "Embedding wait",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "How long a search waits for the model to read the query.",
        "unit": "milliseconds",
        "control": "number",
    },
    "search.embeddings.batch": {
        "label": "Sections per embedding request",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "How many sections indexing sends to the model at once.",
        "control": "number",
    },
    "search.reranker.builtin_model": {
        "label": "Built-in re-ranking model",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "A re-ranking model that runs on the instance CPU, for instances without a model server. Used when the re-ranking provider, address and model are empty. A model server is faster and more accurate when there is one.",
        "control": "radio",
        "option_labels": {
            "none": ["None", "No re-ranking: results are ranked by meaning and words only. The default."],
            "minilm-multilingual": [
                "MiniLM, many languages",
                "About 0.75 s for 10 passages on 4 cores. Raise the search time limit above 3000 ms.",
            ],
        },
    },
    "search.reranker.provider": {
        "label": "Re-ranking model provider",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "An “Other compatible service” provider from the AI providers list. Its address plus /rerank is called with that provider's own key, never the search key; with no key saved, none is sent. Sent to it: search queries and the text found for them. Set the re-ranking model below too. An address typed below wins over this.",
        "control": "text",
    },
    "search.reranker.url": {
        "label": "Re-ranking model address",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "Address of a rerank endpoint (vLLM or Jina shape). Its host must be on the deployment's allowlist for AI model hosts. Sent to it: search queries and the text found for them. Empty, with no provider picked, skips re-ranking.",
    },
    "search.reranker.model": {
        "label": "Re-ranking model",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "Model name the endpoint serves, for example BAAI/bge-reranker-v2-m3.",
    },
    "search.reranker.prompt_template": {
        "label": "Re-ranking prompt",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "Qwen3 rerankers need their own prompt; other models take the text as it is.",
        "option_labels": {
            "none": ["None", "Send the query and passages as they are"],
            "qwen3": ["Qwen3", "Wrap them in the prompt Qwen3 rerankers expect"],
        },
    },
    "search.reranker.timeout_ms": {
        "label": "Re-ranking wait",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "How long a search waits for the re-ranking.",
        "unit": "milliseconds",
        "control": "number",
    },
    "search.reranker.top_n": {
        "label": "Results to re-rank",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "How many of the best results the re-ranking model reorders.",
        "control": "number",
    },
    "search.reranker.passage_chars": {
        "label": "Re-ranking passage length",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "Longest passage of each result the re-ranking model reads. Smaller is faster.",
        "unit": "characters",
        "control": "number",
    },
    "search.deadline_ms": {
        "label": "Search time limit",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "Longest a search ranked by meaning may take. Past it the search answers with word matching only.",
        "unit": "milliseconds",
        "control": "number",
    },
    "collections.search_any_term_max_terms": {
        "label": "Words of the any-word Collections pass",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "How many words of a question the second, any-word pass of a Collections search may use when the "
        "all-words pass finds too little. The default, 8, uses the first eight different words. A lower number, at least 1 "
        "(a smaller one counts as 1), keeps the longest of the first 64 different words instead. Common filler words are left out in both cases. Lower it where a long "
        "question runs past the 10 second limit of that pass on a very large corpus. Applies to every search that "
        "uses the Collections index, including the documents gathered for monitored indicators. Postgres only.",
        "control": "number",
    },
    "search.nearby_min_score": {
        "label": "Nearby artifacts minimum score",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "Lowest score, from 0 to 1, a Nearby artifacts result needs to be shown. Higher shows fewer, "
        "closer results.",
        "control": "number",
    },
    "search.nearby_template_similarity": {
        "label": "Template similarity",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "How similar, from 0.8 to 0.99, two sections must be to count as copies of the same template "
        "text. Lower catches more templates.",
        "control": "number",
    },
    "search.nearby_template_min_artifacts": {
        "label": "Template copies",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "A section with a near-identical copy in at least this many other artifacts counts as template "
        "text, which Nearby artifacts ignores. From 2 to 2000.",
        "unit": "artifacts",
        "control": "number",
    },
    "search.breaker_failures": {
        "label": "Failures before the search models pause",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "After this many failed calls in a row (1 to 100) to an embedding or re-ranking model, searches stop "
        "calling it and use word matching until the pause ends.",
        "unit": "calls",
        "control": "number",
    },
    "search.breaker_pause_seconds": {
        "label": "Pause of a failing search model",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "How long searches skip a model that failed repeatedly, then one call tries it again.",
        "unit": "seconds",
        "control": "number",
    },
    "search.memory_max_sections": {
        "label": "Sections kept in memory",
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "On a database without pgvector, the most artifact sections kept in memory for search by meaning. "
        "Above it the search answers with word matching only.",
        "unit": "sections",
        "control": "number",
    },
    "features.artifact_space_map": {
        "label": "Space maps",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Readers can explore Space structure and their current location. Direct member titles remain "
        "visible when their documents are locked; locked descendants stay hidden. Requires published Spaces.",
        "control": "toggle",
    },
    "features.confluence_import": {
        "label": "Confluence import and page tree",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Pages of an artifact can sit under one another: move a page, or create it under a parent. "
        "Turning it off keeps stored trees and shows the pages flat.",
        "control": "toggle",
    },
    "features.artifact_knowledge_spaces": {
        "label": "Artifact knowledge for agents",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "An agent reads one artifact's outline, decisions, comments, links, versions and live data "
        "queries in one call, limited to what the person it works for may see.",
        "control": "toggle",
    },
    "features.data_app_jobs": {
        "label": "App jobs",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "help": "Commands an app's agnes-config/jobs.json declares run on their schedule in one-off containers "
        "started from the app's deployed code; the app's owner, Collaborators and admins can start one by hand and "
        "read each run's state and output. Off stops new runs; running ones are still finished and cleaned up.",
        "control": "toggle",
    },
    "features.data_app_service_identity": {
        "label": "Service apps",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "help": "An admin can bind a hosted app to a service account; the app then reads with that account's grants "
        "instead of its owner's.",
        "control": "toggle",
    },
    "features.sso_email_follow": {
        "label": "Follow the email the identity provider asserts",
        "area": "access",
        "group": "Sign-in",
        "tier": "advanced",
        "help": "An account linked through the External SSO Sign-in takes the new email its identity provider "
        "asserts when that is safe. Turn off to keep every account's email as it is; admins can still change an "
        "email or merge accounts by hand. Postgres only.",
        "control": "toggle",
    },
    "features.data_app_screenshots": {
        "label": "App screenshots",
        "area": "integrations",
        "group": "Hosted apps",
        "tier": "advanced",
        "help": "After each new deployment reaches running, the server takes an app screenshot of the app's first "
        "screen and shows it on the app's card, unless the author uploaded a cover. Off takes no new app "
        "screenshots and cards show only author covers.",
        "control": "toggle",
    },
    "features.service_accounts_v2": {
        "label": "Service accounts for automations",
        "area": "access",
        "group": "Access policies",
        "tier": "advanced",
        "help": "Each service account gets an owner group, a purpose and its own group, can hold only data-sharing "
        "grants (data packages, collections, MCP servers, artifacts), takes token scopes on its tokens, and has a "
        "detail view listing its groups, grants and tokens.",
        "control": "toggle",
    },
    "service_accounts.default_token_ttl_days": {
        "label": "Service account token lifetime",
        "area": "access",
        "group": "Access policies",
        "tier": "advanced",
        "unit": "days",
        "help": "How long a service account's token lasts when it is minted without an expiry, 1 to 365 days. "
        "Needs service accounts for automations.",
    },
    "service_accounts.expiry_warning_days": {
        "label": "Warn before a service account token expires",
        "area": "access",
        "group": "Access policies",
        "tier": "advanced",
        "unit": "days",
        "help": "Admins get an inbox item this many days before a service account's token expires, 1 to 90 days. "
        "Needs service accounts for automations.",
    },
    "features.usage_visible_to_everyone": {
        "label": "Everyone sees everyone's usage",
        "area": "access",
        "group": "Access policies",
        "tier": "advanced",
        "help": "Adds two tables for everyone who can open the {brand} Usage tables, leaving out sessions marked "
        "private: everyone's sessions (agnes_sessions_everyone: when each started and ended, activity counts, "
        "model and tokens) and their tool, skill and sub-agent events (agnes_telemetry_everyone, without working "
        "directories). Their own sessions and telemetry tables, per-turn tokens, LLM costs, the audit log, issue "
        "reports and conversations stay private.",
        "control": "toggle",
    },
    "features.artifact_web_editor": {
        "label": "Browser editor for artifacts",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "People write and edit Markdown artifacts in the browser, with a private working copy, a preview, "
        "slides and page settings (fonts and width), and {brand} assistance in the editor: rewrites, summaries, slides, "
        "diagrams and a message box, which send the selected text and the document text to the AI model. Agents keep "
        "publishing as before.",
        "control": "toggle",
    },
    "features.artifact_sheets": {
        "label": "Sheets",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "People and agents with edit access create spreadsheet artifacts with formulas, edit one shared draft "
        "together and publish it as a read-only page with an xlsx download. Off: Sheets cannot be created or changed; "
        "published Sheets stay readable.",
        "control": "toggle",
    },
    "features.artifact_content_and_design_separation": {
        "label": "Edit operations for HTML artifacts",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Editors and agents with a content grant change chosen text in any version of an HTML artifact and "
        "publish it as the new version, with a receipt; markup, styles and scripts stay byte for byte. Also composed "
        "artifacts, published as design, behaviour, content and data parts and edited part by part, with an owner's "
        "lock on the look. Off: edits and composed publishing are refused and published versions stay as they are.",
        "control": "toggle",
    },
    "features.artifact_agnes_panel": {
        "label": "Edit with {brand}",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "An Editor's edits made through {brand} go to a private working copy of an HTML artifact that only "
        "that Editor sees; readers keep seeing the published version until the Editor publishes the working copy "
        "or discards it. Needs the artifact viewer and the edit operations switches. Off: working copies cannot "
        "be read, changed or published.",
        "control": "toggle",
    },
    "artifacts.editor_assistant.model": {
        "label": "Editor assistant model",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "The AI model behind the editor assistant. Leave empty to use the main AI model.",
    },
    "artifacts.editor_assistant.daily_limit_usd": {
        "label": "Editor assistant daily limit",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "USD/day",
        "help": "The most one person can spend on the editor assistant per day. A request is held at its "
        "worst-case cost until it settles, so a low limit can refuse requests earlier than the total suggests.",
        "control": "number",
    },
    "features.chat_data_overview": {
        "label": "Start chats with a data overview",
        "area": "chat",
        "group": "Chat",
        "tier": "basic",
        "help": "New chats begin with a short summary of the person's tables, so answers come faster.",
        "control": "toggle",
        "essential": 10,
    },
    "features.graph_merge_tools": {
        "label": "Knowledge Graph merge tools",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "Lets admins merge duplicate Nodes from a reviewed list, undo a merge, and separate evidence fused onto one Node.",
        "control": "toggle",
    },
    "features.graph_write_time_resolution": {
        "label": "Join new names to the Node they belong to",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "Extraction adds a clearly matching name to its existing Node instead of starting a duplicate. Across collections only while a node is visible when any of its documents is readable. Reviewed merges survive re-extraction.",
        "control": "toggle",
    },
    "features.graph_auto_reconcile": {
        "label": "Merge Nodes that turn out to be one entity",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "After each extraction batch, merges existing Nodes the same rules now match, up to 50 a batch, each undoable. Works with or without the setting above.",
        "control": "toggle",
    },
    "features.graph_word_order_key": {
        "label": "Match names that only start from a different word",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": 'With either setting above on, a name of three or more words also matches one that differs only in which word it starts from, such as "Grade-B Ripstop Polyester" and "Ripstop Polyester Grade-B". Never for a type whose ontology marks a person\'s name.',
        "control": "toggle",
    },
    "features.ontology_query_map": {
        "label": "Search Collections with the ontology's synonyms",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "A question that names an ontology term or one of its synonyms is also searched with the term's other names, and the answer lists the terms used. Nothing is stored per passage and no document is read again when the ontology changes.",
        "control": "toggle",
    },
    "features.ontology_auto_proposal": {
        "label": "Draft the ontology from imported documents",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "Once a day at most, newly imported documents of collections shared with everyone are sent to the model. An empty ontology draft is filled, and a draft with types gets suggested ones to add or dismiss. Nothing is published, and the cost counts against the daily extraction spend cap.",
        "control": "toggle",
    },
    "features.collections_mention_count": {
        "label": "Count the documents that mention a term",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "Collections search can answer how many documents a person can read mention a word or phrase, "
        "with up to 50 of them and one passage each. It counts mentions, not what a document is about. Off by default.",
        "control": "toggle",
    },
    "features.collections_search_index": {
        "label": "Collections search from the one index",
        "area": "knowledge",
        "group": "Knowledge Graph",
        "tier": "advanced",
        "help": "Searches Collections in the one search index instead of the chunk table's own text index and vectors. "
        "Who may find which passage does not change. Passages not yet copied into the index are not found. Needs the "
        "search index copy. Off by default.",
        "control": "toggle",
    },
    "features.session_topic_name_fit_check": {
        "label": "Recheck Conversation Topic names against their conversations",
        "area": "knowledge",
        "group": "Session analysis",
        "tier": "advanced",
        "help": "After each refit, Conversation Topics whose name no longer matches their conversations are asked whether the name still fits, and renamed when it does not. Pinned names never change. Refits also start new clusters where they help most, so more new Topics survive.",
        "control": "toggle",
    },
    "features.personal_memory_capture": {
        "label": "Propose notes from what people say about themselves",
        "area": "chat",
        "group": "Chat",
        "tier": "advanced",
        "help": "Session analysis proposes a note to a person from what they said about themselves, their work or the people they work with; each waits for them to save it. Needs corporate memory, session analysis and chat memory.",
        "control": "toggle",
    },
    "features.personal_notes_sensitive_screen": {
        "label": "Screen notes saved automatically for sensitive topics",
        "area": "chat",
        "group": "Chat",
        "tier": "advanced",
        "help": "Admins can screen the notes saved automatically about people for sensitive topics and take the ones a model labels sensitive out of use; each owner is told and can restore them. Counts only, never a note's text.",
        "control": "toggle",
    },
    "features.agent_memory_capture": {
        "label": "Keep what each agent is taught with the agent",
        "area": "chat",
        "group": "Chat",
        "tier": "advanced",
        "help": "What people teach a named agent also waits as a note in that agent's notebook for its owner; a note meant for everyone still goes to review. Needs corporate memory and agent profiles.",
        "control": "toggle",
    },
    "push.apns.enabled": {
        "label": "Push notifications",
        "area": "integrations",
        "group": "Push notifications",
        "tier": "advanced",
        "help": "Sends a push notification to a person's iPhone when an answer is ready or something waits for their approval or answer. Off by default; it needs the Apple team ID, the key IDs and the signing keys too.",
    },
    "push.apns.team_id": {
        "label": "Apple team ID",
        "area": "integrations",
        "group": "Push notifications",
        "tier": "advanced",
        "help": "The Apple Developer team that owns the push signing keys.",
    },
    "push.apns.topic": {
        "label": "iPhone app bundle ID",
        "area": "integrations",
        "group": "Push notifications",
        "tier": "advanced",
        "help": "The bundle ID of the iPhone app build your people run. Push notifications reach only builds signed with this ID.",
    },
    "push.apns.sandbox_key_id": {
        "label": "Key ID for development builds",
        "area": "integrations",
        "group": "Push notifications",
        "tier": "advanced",
        "help": "The ID of the push signing key for development builds. Store the key itself with the push secrets command.",
    },
    "push.apns.production_key_id": {
        "label": "Key ID for App Store builds",
        "area": "integrations",
        "group": "Push notifications",
        "tier": "advanced",
        "help": "The ID of the push signing key for App Store and TestFlight builds. Store the key itself with the push secrets command.",
    },
    "push.max_devices_per_user": {
        "label": "iPhones per person",
        "area": "integrations",
        "group": "Push notifications",
        "tier": "advanced",
        "help": "The most iPhones one person can have registered for push notifications at once.",
    },
    "push.registrations_per_hour": {
        "label": "Registrations per person per hour",
        "area": "integrations",
        "group": "Push notifications",
        "tier": "advanced",
        "help": "The most times one person's iPhone app can register for push notifications in an hour.",
    },
    "push.inbox_max_age_minutes": {
        "label": "Oldest Inbox item to push (minutes)",
        "area": "integrations",
        "group": "Push notifications",
        "tier": "advanced",
        "help": "An Inbox notification older than this when {brand} gets to it is not pushed to iPhones. It stays in the Inbox.",
    },
    "push.inbox_burst_limit": {
        "label": "Inbox pushes per iPhone per minute",
        "area": "integrations",
        "group": "Push notifications",
        "tier": "advanced",
        "help": "The most Inbox notifications pushed one by one to one iPhone in a minute. The rest arrive as one summary.",
    },
    "google_chat.enabled": {
        "label": "Google Chat notifications",
        "area": "integrations",
        "group": "Google Chat",
        "tier": "advanced",
        "help": "Sends people direct messages in Google Chat as the Agnes Chat app. Shows the Google Chat card, where "
        "you store the service account key and send yourself a test message. Each person can turn the messages off.",
    },
    "teams.app_id": {
        "label": "Teams app ID",
        "area": "integrations",
        "group": "Microsoft Teams",
        "tier": "advanced",
        "help": "The Microsoft App ID of your Azure Bot: the Application (client) ID of its Entra app registration.",
        "control": "text",
    },
    "teams.tenant_id": {
        "label": "Teams tenant ID",
        "area": "integrations",
        "group": "Microsoft Teams",
        "tier": "advanced",
        "help": "The Directory (tenant) ID of the Entra tenant your app registration lives in.",
        "control": "text",
    },
    "teams.app_type": {
        "label": "Teams app type",
        "area": "integrations",
        "group": "Microsoft Teams",
        "tier": "advanced",
        "help": "Single tenant when the app registration accepts sign-ins from its own tenant only, "
        "multi tenant when it accepts any tenant. It must match the app registration.",
        "control": "radio",
        "option_labels": {
            "SingleTenant": ["Single tenant", "Only accounts in your own Microsoft tenant"],
            "MultiTenant": ["Multi tenant", "Accounts in any Microsoft tenant"],
        },
    },
    "voice.enabled": {
        "label": "Voice calls",
        "area": "ai",
        "group": "Voice calls",
        "tier": "advanced",
        "help": "Lets people call agents from the Agents page and by phone. Experimental and off by default; it needs the voice keys too.",
    },
    "voice.provider": {
        "label": "Voice provider",
        "area": "ai",
        "group": "Voice calls",
        "tier": "advanced",
        "help": "The service that turns speech into answers and back. Only Gemini is supported today.",
        "hidden": "internal",
    },
    "voice.model": {
        "label": "Voice model",
        "area": "ai",
        "group": "Voice calls",
        "tier": "advanced",
        "help": "The Gemini Live model used for calls.",
    },
    "voice.api_version": {
        "label": "Voice API version",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "The Gemini Live API version the model is served on. Change only if your provider asks you to.",
    },
    "voice.max_concurrent_calls": {
        "label": "Calls at the same time",
        "area": "ai",
        "group": "Voice calls",
        "tier": "advanced",
        "unit": "calls",
        "help": "The most calls running at once on this instance.",
    },
    "voice.agent_max_concurrent_calls": {
        "label": "Calls at the same time per agent",
        "area": "ai",
        "group": "Voice calls",
        "tier": "advanced",
        "unit": "calls",
        "help": "The most calls one agent can take at once.",
    },
    "voice.max_call_minutes": {
        "label": "Longest call",
        "area": "ai",
        "group": "Voice calls",
        "tier": "advanced",
        "unit": "minutes",
        "help": "A call ends when it reaches this length.",
    },
    "voice.agent_monthly_minutes": {
        "label": "Call minutes per agent per month",
        "area": "ai",
        "group": "Voice calls",
        "tier": "advanced",
        "unit": "minutes",
        "help": "How many call minutes one agent may use in a calendar month.",
    },
    "voice.user_daily_minutes": {
        "label": "Call minutes per person per day",
        "area": "ai",
        "group": "Voice calls",
        "tier": "advanced",
        "unit": "minutes",
        "help": "How many call minutes one person may use per day.",
    },
    "voice.default_voice": {
        "label": "Default voice",
        "area": "ai",
        "group": "Voice calls",
        "tier": "advanced",
        "help": "The voice an agent speaks with unless its own settings pick another.",
    },
    "voice.say_voice_follow_agent": {
        "label": "Opening in the agent's voice",
        "area": "ai",
        "group": "Voice calls",
        "tier": "advanced",
        "help": "Workflow calls read their opening in the same voice the agent then speaks with, so the voice does not change mid-call. Works only for languages Twilio's beta voices support, which does not include Czech (Czech calls keep the standard voice); off by default.",
    },
    "voice.transcription_language_hint": {
        "label": "Transcribe in the call's language",
        "area": "ai",
        "group": "Voice calls",
        "tier": "advanced",
        "help": "Tells the speech model which language the caller speaks (Czech or English) so short answers are not transcribed in another language. Applies to every voice call; off by default.",
    },
    "voice.enrolment_from_number": {
        "label": "Number for phone verification",
        "area": "ai",
        "group": "Voice calls",
        "tier": "advanced",
        "help": "The phone number (in international format, e.g. +15551234567) that calls people to verify their number. Empty turns phone verification off.",
    },
    "voice.outbound.max_calls_per_day": {
        "label": "Workflow calls per day",
        "area": "ai",
        "group": "Voice calls",
        "tier": "advanced",
        "unit": "calls",
        "help": "The most calls workflows may start in 24 hours, counting unanswered ones.",
    },
    "voice.outbound.telephony_usd_per_minute": {
        "label": "Telephony allowance per minute",
        "area": "ai",
        "group": "Voice calls",
        "tier": "advanced",
        "unit": "US dollars",
        "help": "What a workflow call reserves per minute for the phone line before it is placed; the real price "
        "replaces it once the phone provider reports it.",
    },
    "voice.connect_timeout_s": {
        "label": "Wait for the voice service",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "unit": "seconds",
        "help": "Seconds to wait for the voice service to accept a call before giving up.",
    },
    "voice.drain_timeout_s": {
        "label": "Let calls finish when stopping",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "unit": "seconds",
        "help": "Seconds a stopping server lets running calls finish before ending them.",
    },
    "voice.context_turns": {
        "label": "Chat messages a call hears about",
        "area": "ai",
        "group": "Voice calls",
        "tier": "advanced",
        "help": "How many of the latest messages of an open chat the voice agent is told about when you call from that chat.",
    },
    "voice.context_max_chars": {
        "label": "Characters of chat a call hears about",
        "area": "ai",
        "group": "Voice calls",
        "tier": "advanced",
        "help": "The most chat text, in characters, the voice agent is given when you call from an open chat. Older messages are dropped first.",
    },
    "agents.run_start_deadline_seconds": {
        "label": "Start a queued agent run within",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "unit": "seconds",
        "help": "A queued agent run that hasn't started after this long is cancelled. 0 means no limit.",
    },
    "features.agent_job_durable_runs": {
        "label": "Run every agent call as a background job",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Queues every agent run, including quick ones, so a restart or crash can't lose it.",
    },
    "knowledge.retrieval.min_lexical": {
        "label": "Search: words a result must match",
        "area": "knowledge",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "control": "number",
        "help": "From 0 to 1. A passage that has every query word once scores 0.5, so keep it below 0.5. "
        "Lower it if people miss documents they expect; raise it if unrelated results show up. "
        "A passage without a stored vector is kept when it has any content word of the query instead.",
    },
    "knowledge.retrieval.min_cosine": {
        "label": "Search: meaning a result must match",
        "area": "knowledge",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "control": "number",
        "help": "From 0 to 1. Lower it if people miss documents they expect; raise it if unrelated results show up.",
    },
    "knowledge.packaging.max_chunks": {
        "label": "Largest collection to package",
        "area": "server",
        "group": "Knowledge & memory",
        "tier": "advanced",
        "unit": "chunks",
        "help": "Collections bigger than this aren't packaged for download (about 3.5 kB per chunk).",
    },
    "query.max_inspected_sql_bytes": {
        "label": "Longest query checked against access rules",
        "area": "server",
        "group": "Data sources",
        "tier": "advanced",
        "unit": "KB",
        "display_scale": 1024,
        "help": "Longer queries are refused, because checking them costs too much time and memory.",
    },
    "query.max_rows": {
        "label": "Max rows per query answer",
        "area": "costs",
        "group": "Query limits",
        "tier": "advanced",
        "unit": "rows",
        "help": "A query answer returns up to this many rows. Larger request limits are clamped to this ceiling.",
    },
    "query.max_result_bytes": {
        "label": "Max query answer size",
        "area": "costs",
        "group": "Query limits",
        "tier": "advanced",
        "unit": "MiB",
        "display_scale": 1048576,
        "help": "A query answer stops growing at this size; it returns the rows that fit and is marked truncated. "
        "The query engine's own result is bounded by the row limit and the query timeout instead.",
    },
    "wallet.manifest_refetch_seconds": {
        "label": "Re-check a seller's prices at most every",
        "area": "server",
        "group": "Costs & limits",
        "tier": "advanced",
        "unit": "seconds",
        "help": "When a price is higher than expected, {brand} re-reads the "
        "seller's price list before refusing. 0 turns this off.",
    },
    "artifacts.external_access": {
        "label": "Public artifact links",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "basic",
        "help": "Whether artifacts can be opened by anyone with the link. Turning it off "
        "also closes links that are already public; turning it back on restores them.",
        "option_labels": {
            "allow": ["Allowed", "Authors can share an artifact with anyone who has the link"],
            "deny": ["Off", "Only signed-in people it is shared with can open an artifact"],
        },
        "control": "radio",
        "essential": 32,
    },
    "features.copilot_conversations": {
        "label": "Copilot conversations",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "help": "Enables the selected Docker Copilot engine with automatic lightweight replies and independent "
        "background work. Requires Postgres, durable chat turns, durable agent jobs and run "
        "cancellation. Turning it off refuses new Copilot model calls while keeping Stop and history available.",
    },
    "features.chat_durable_turns": {
        "label": "Recover answers after a restart",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "help": "Keeps track of every running answer, so a restart or a lost server marks it "
        "interrupted instead of leaving it spinning. Needs a Postgres-backed server.",
    },
    "features.chat_merge_follow_ups_enabled": {
        "label": "Answer follow-up messages together",
        "area": "chat",
        "group": "Chat",
        "tier": "advanced",
        "help": "A message sent while the agent is still answering shows as Waiting until the agent takes it "
        "at the next safe point, and the agent answers all waiting messages in one reply, unrelated tasks in "
        "separate parts. Web chat only, agents' conversations included. On by default; off: each message gets its "
        "own answer.",
        "control": "toggle",
    },
    "features.chat_reaction_turns": {
        "label": "Let a reaction start a turn",
        "area": "chat",
        "group": "Chat",
        "tier": "advanced",
        "help": "An emoji reaction on the agent's message, while the agent is not busy, lets it act at once: a 👍 "
        "on its question or offer is a yes, and other reactions get no reply. Each such turn is billed like a "
        "message. Off: the agent sees reactions only at the start of its next turn.",
        "control": "toggle",
    },
    "chat.durable_turn_lease_seconds": {
        "label": "Hand a chat to another server after",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long a server keeps its claim on a chat before another server may take it over.",
    },
    "chat.slack_recheck_seconds": {
        "label": "Check the Slack tokens every",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How often the server re-reads the saved Slack tokens. A saved token is picked up at "
        "once; this check catches a change the server missed.",
    },
    "chat.durable_turn_retention_days": {
        "label": "Keep records of finished answers",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "unit": "days",
        "help": "Older records are deleted every hour.",
    },
    "features.computers_enabled": {
        "label": "Computers",
        "area": "computers",
        "group": "What agents get",
        "tier": "basic",
        "help": "Gives every agent its own persistent machine by default, with its own files, browser and Docker, "
        "and each owner My computer for conversations without an agent. It needs the computers sidecar and Incus on the host. Off, the computer routes answer "
        "computers_disabled and no machine is started.",
        "control": "toggle",
        "essential": 46,
    },
    "features.computer_browser_enabled": {
        "label": "Agent browser in its computer",
        "area": "computers",
        "group": "What agents get",
        "tier": "basic",
        "help": "A conversation in a computer gets a browser on the computer's screen that keeps its sign-ins, and each "
        "computer can limit which sites it opens. Needs Computers.",
        "control": "toggle",
        "essential": 47,
    },
    "computers.backend": {
        "label": "Computer backend",
        "area": "server",
        "group": "Computers",
        "tier": "advanced",
        "help": "Machine backend for computers. Incus is the only one.",
    },
    "computers.kind": {
        "label": "Kind of a new computer",
        "area": "computers",
        "group": "Each computer",
        "tier": "advanced",
        "help": "vm is a virtual machine, container a system container, auto a virtual machine where the host has KVM and a container elsewhere.",
    },
    "computers.image": {
        "label": "Computer image",
        "area": "computers",
        "group": "Each computer",
        "tier": "advanced",
        "help": "Image alias new computers launch from. Blank uses the image of this release.",
    },
    "computers.cpus": {
        "label": "CPUs per computer",
        "area": "computers",
        "group": "Each computer",
        "tier": "advanced",
        "help": "CPUs each computer gets.",
    },
    "computers.memory_mb": {
        "label": "Memory per computer",
        "area": "computers",
        "group": "Each computer",
        "tier": "advanced",
        "unit": "MiB",
        "help": "Memory each computer gets.",
    },
    "computers.disk_gb": {
        "label": "Disk per computer",
        "area": "computers",
        "group": "Each computer",
        "tier": "advanced",
        "unit": "GiB",
        "help": "Disk each computer gets.",
    },
    "render.max_concurrent": {
        "label": "Renders at once",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Headless-browser renders that run at the same time; the rest wait in the queue.",
    },
    "render.max_queued": {
        "label": "Renders waiting",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Renders that may wait for a free slot; more are refused until one finishes.",
    },
    "render.max_per_caller": {
        "label": "Renders per caller",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Renders one person or agent may have waiting or running at once.",
    },
    "render.timeout_seconds": {
        "label": "Render time limit",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "seconds",
        "help": "Longest a single render may take, browser start included.",
    },
    "render.capture_reserve_seconds": {
        "label": "Render capture reserve",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "seconds",
        "help": "Time kept free for each screen size still to capture while a render waits for live data.",
    },
    "render.trace_max_elements": {
        "label": "Render trace size",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Most numbers a render's trace lists per screen size; the rest are counted and the trace says it was cut.",
    },
    "render.trace_max_bytes": {
        "label": "Render trace storage limit",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "bytes",
        "help": "Largest trace kept for one screen size; numbers past it are left out and the trace says it was cut.",
    },
    "render.retention_minutes": {
        "label": "Keep render results",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "minutes",
        "help": "How long screenshots and findings stay available to the person or agent that asked.",
    },
    "render.browser_memory_mb": {
        "label": "Render browser memory",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "MiB",
        "help": "Memory one render's browser may use.",
    },
    "render.browser_cpus": {
        "label": "Render browser CPUs",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "CPUs one render's browser may use.",
    },
    "render.browser_pids": {
        "label": "Render browser processes",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Processes one render's browser may start.",
    },
    "render.browser_tmp_mb": {
        "label": "Render browser temporary space",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "unit": "MiB",
        "help": "Temporary disk space one render's browser gets, in memory.",
    },
    "render.previews.sizes": {
        "label": "Card picture widths",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "Widths in pixels of the small pictures artifact cards load, largest first; at most four.",
    },
    "render.previews.enabled": {
        "label": "Screenshots for artifact cards",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "control": "toggle",
        "help": "{brand} photographs artifacts that have no picture of their own and shows the screenshot on cards and link previews.",
    },
    "render.previews.timeout_seconds": {
        "label": "Screenshot time limit",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "control": "number",
        "unit": "seconds",
        "help": "Longest one artifact screenshot may take.",
    },
    "render.previews.recycle_after_renders": {
        "label": "Restart the screenshot browser after",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "control": "number",
        "help": "Screenshots before the screenshot browser is thrown away and started fresh.",
    },
    "render.previews.recycle_after_minutes": {
        "label": "Restart the screenshot browser every",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "control": "number",
        "unit": "minutes",
        "help": "Minutes before the screenshot browser is thrown away and started fresh.",
    },
    "render.previews.backfill_per_hour": {
        "label": "Older artifacts photographed per hour",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "control": "number",
        "help": "How many older artifacts without a picture get a screenshot each hour; new versions always go first.",
    },
    "computers.max_running": {
        "label": "Computers running at once",
        "area": "server",
        "group": "Computers",
        "tier": "advanced",
        "help": "A host-safety cap on computers running at once on this server, counted over everyone; 0 means no cap. A conversation that cannot start its computer because of it does not run; the person is told why.",
    },
    "computers.max_per_owner": {
        "label": "Computers per person",
        "area": "computers",
        "group": "Each person",
        "tier": "advanced",
        "help": "Computers one person may have, their agents' computers included. A person's agents share one computer; raise this to let someone give an agent a computer of its own, to keep agents' access apart. People above the limit keep their computers but cannot add one.",
    },
    "computers.pool_min_free_gb": {
        "label": "Free space the computers keep on the host",
        "area": "server",
        "group": "Computers",
        "tier": "advanced",
        "unit": "GiB",
        "help": "Below this free space in the host's storage pool no computer of an agent's own is created; asking for one is refused.",
    },
    "computers.idle_stop_minutes": {
        "label": "Minutes before an idle computer sleeps",
        "area": "computers",
        "group": "Sleep and clean-up",
        "tier": "advanced",
        "unit": "minutes",
        "help": "Minutes without activity before a running computer goes to sleep.",
    },
    "computers.terminate_idle_days": {
        "label": "Days before a sleeping computer is deleted",
        "area": "computers",
        "group": "Sleep and clean-up",
        "tier": "advanced",
        "unit": "days",
        "help": "Days asleep before a computer's machine is deleted; its home folder is kept. 0 never deletes.",
    },
    "computers.runner_url": {
        "label": "Computers runner address",
        "area": "server",
        "group": "Computers",
        "tier": "advanced",
        "help": "Address of the computers runner sidecar.",
    },
    "chat.tool_search_always_load": {
        "label": "Tools that stay loaded",
        "area": "chat",
        "group": "Chat",
        "tier": "advanced",
        "help": "Extra tool names chat always keeps loaded, on top of the built-in always-loaded set; every other tool is found with tool search.",
    },
    "chat.marketplace_delivery.max_file_bytes": {
        "label": "Largest plugin file in a chat",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "unit": "bytes",
        "help": "A chat whose plugins hold a bigger file does not start.",
    },
    "chat.marketplace_delivery.max_total_bytes": {
        "label": "Largest plugin content in a chat",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "unit": "bytes",
        "help": "A chat whose plugins are bigger in total does not start.",
    },
    "chat.marketplace_delivery.max_entries": {
        "label": "Most plugin files in a chat",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "unit": "files",
        "help": "A chat whose plugins hold more files and folders does not start.",
    },
    "chat.replay_stream_ttl_hours": {
        "label": "Keep a chat's reconnect buffer for",
        "area": "server",
        "group": "Chat",
        "tier": "advanced",
        "unit": "hours",
        "help": "How long after its last message a chat keeps what it sent, so a browser that reconnects can catch up. A later reconnect reloads the conversation.",
    },
    "features.agent_run_cancel": {
        "label": "Let people stop a running agent",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Whoever started a run, the agent's owner and admins can stop it. Turn on only "
        "after every server process runs a release that supports it.",
    },
    "features.personal_artifact_agent_enabled": {
        "label": "Follow artifacts and record their events",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "{brand} follows the artifacts each person interacts with and records every change, for the person's artifact feed and personal agent. Off by default.",
    },
    "features.chief_of_staff_enabled": {
        "label": "One agent per person",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Each person's Default agent works for them with their own context, connections and memory; they land on it after sign-in and reach it with agnes ask. It runs on the instance chat model with no per-person budget yet. Off by default.",
    },
    "personal_agent.model": {
        "label": "Personal agent model",
        "area": "server",
        "group": "Artifact updates",
        "tier": "advanced",
        "help": "Model every personal agent uses for its background wakes. Chat with the agent uses the instance default model.",
        "control": "model",
    },
    "personal_agent.autonomous_budget_usd": {
        "label": "Personal agent monthly budget",
        "area": "server",
        "group": "Artifact updates",
        "tier": "advanced",
        "unit": "USD",
        "help": "Most one person's personal agent may spend per calendar month on its own wakes. Spend is reserved before each model call.",
    },
    "personal_agent.max_wakes_per_day": {
        "label": "Personal agent wakes per day",
        "area": "server",
        "group": "Artifact updates",
        "tier": "advanced",
        "help": "Most wakes one person's personal agent starts in a UTC day, including retries.",
    },
    "personal_agent.batch_window_minutes": {
        "label": "Collect events for",
        "area": "server",
        "group": "Artifact updates",
        "tier": "advanced",
        "unit": "minutes",
        "help": "Changes within this window reach the personal agent together in one wake.",
    },
    "personal_agent.max_model_calls": {
        "label": "Model calls per wake",
        "area": "server",
        "group": "Artifact updates",
        "tier": "advanced",
        "help": "Most model calls in one wake.",
    },
    "personal_agent.max_tool_calls": {
        "label": "Tool calls per wake",
        "area": "server",
        "group": "Artifact updates",
        "tier": "advanced",
        "help": "Most tool calls in one wake.",
    },
    "personal_agent.max_input_tokens": {
        "label": "Input tokens per call",
        "area": "server",
        "group": "Artifact updates",
        "tier": "advanced",
        "help": "Upper bound on one model call's input; a larger request is not sent.",
    },
    "personal_agent.max_output_tokens": {
        "label": "Output tokens per call",
        "area": "server",
        "group": "Artifact updates",
        "tier": "advanced",
        "help": "Upper bound on one model call's output.",
    },
    "personal_agent.wake_deadline_seconds": {
        "label": "Wake time limit",
        "area": "server",
        "group": "Artifact updates",
        "tier": "advanced",
        "unit": "seconds",
        "help": "A wake still running after this long stops and leaves its remaining events for later.",
    },
    "personal_agent.instance_concurrency": {
        "label": "Wakes running at once",
        "area": "server",
        "group": "Artifact updates",
        "tier": "advanced",
        "help": "Most personal agent wakes running at the same time on this instance.",
    },
    "personal_agent.rules_max_chars": {
        "label": "Standing rules size",
        "area": "server",
        "group": "Artifact updates",
        "tier": "advanced",
        "unit": "characters",
        "help": "Most characters of standing rules one person's personal agent keeps.",
    },
    "personal_agent.default_digest_time": {
        "label": "Default digest time",
        "area": "server",
        "group": "Artifact updates",
        "tier": "advanced",
        "help": "Local time, HH:MM, of the daily digest for everyone who has not chosen their own.",
    },
    "personal_agent.default_timezone": {
        "label": "Default digest time zone",
        "area": "server",
        "group": "Artifact updates",
        "tier": "advanced",
        "help": "IANA time zone, e.g. Europe/Prague, of the daily digest for everyone who has not chosen their own.",
    },
    "knowledge_repository.enabled": {
        "label": "Host Personal Knowledge Repositories",
        "area": "knowledge",
        "group": "Personal Knowledge Repositories",
        "tier": "advanced",
        "help": "Lets people keep a private git copy of their Scout vault in {brand} that only they can fetch and push. "
        "Admins see sizes and can erase one, never read it. Off by default. Needs the Postgres app-state backend.",
    },
    "features.agent_git_github_app": {
        "label": "GitHub App as an agent's git identity",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "help": "An agent can push to GitHub as a GitHub App instead of with a stored token: its owner saves the "
        "App's private key, and {brand} asks GitHub for a short-lived token for each push. Off by default.",
        "control": "toggle",
    },
    "features.scout_runtime": {
        "label": "Scout Runs in the sandbox",
        "area": "knowledge",
        "group": "Personal Knowledge Repositories",
        "tier": "advanced",
        "help": "A person's own agent can clone and push their repository from its sandbox, with no password in "
        "the sandbox; {brand} holds the writer lease for the run. Needs Personal Knowledge Repositories and the "
        "docker chat provider. Off by default.",
        "control": "toggle",
    },
    "agents.execution.max_run_minutes_ceiling": {
        "label": "Longest run an agent may ask for",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "unit": "minutes",
        "help": "The most minutes an agent's execution profile may set as its run length (Scout Runs). "
        "A lower value shortens saved profiles at their next run.",
    },
    "knowledge_repository.include_groups": {
        "label": "Offer a repository to these groups",
        "area": "knowledge",
        "group": "Personal Knowledge Repositories",
        "tier": "advanced",
        "help": "Only members of these groups may create a Personal Knowledge Repository. Empty means nobody.",
    },
    "knowledge_repository.max_repository_mb": {
        "label": "Largest repository",
        "area": "knowledge",
        "group": "Personal Knowledge Repositories",
        "tier": "advanced",
        "unit": "MB",
        "help": "A push that would make a repository larger than this is refused.",
    },
    "knowledge_repository.max_blob_mb": {
        "label": "Largest file",
        "area": "knowledge",
        "group": "Personal Knowledge Repositories",
        "tier": "advanced",
        "unit": "MB",
        "help": "A push carrying a file larger than this is refused.",
    },
    "knowledge_repository.default_local_only_paths": {
        "label": "Default Local-Only Paths",
        "area": "knowledge",
        "group": "Personal Knowledge Repositories",
        "tier": "advanced",
        "help": "Extra folders (ending in /) and files a new repository never accepts, on top of the machine "
        "plumbing that is always kept out. Empty by default. Each person can add their own afterwards.",
    },
    "knowledge_repository.lease_ttl_minutes": {
        "label": "Writer lease length",
        "area": "knowledge",
        "group": "Personal Knowledge Repositories",
        "tier": "advanced",
        "unit": "minutes",
        "help": "How long the writer lease of a repository lasts unless its holder renews it. After that, another "
        "place, a laptop or a run in {brand}, may take it over.",
    },
    "features.knowledge_repository_sharing": {
        "label": "Shared Areas",
        "area": "knowledge",
        "group": "Personal Knowledge Repositories",
        "tier": "advanced",
        "help": "Lets people read the notes others share with them from their repositories, in their own private "
        "conversations or on their own token. What is shared is marked in each owner's own vault. Needs repository "
        "hosting. Off by default.",
        "control": "toggle",
    },
    "features.knowledge_repository_search_index": {
        "label": "Note search from the one index",
        "area": "knowledge",
        "group": "Personal Knowledge Repositories",
        "tier": "advanced",
        "help": "Searches repository notes in the one search index instead of the repository's own tables. Who may "
        "find which note does not change. Notes not yet copied into the index are not found. Needs repository "
        "hosting. Off by default.",
        "control": "toggle",
    },
    "features.knowledge_repository_capture": {
        "label": "Notes from repositories",
        "area": "knowledge",
        "group": "Personal Knowledge Repositories",
        "tier": "advanced",
        "help": "Reads each person's changed repository pages into their own personal notes after every push, and "
        "delivers them only to their own private conversations on their default agent or an agent they own. Needs "
        "repository hosting and chat user memory. Off by default.",
        "control": "toggle",
    },
    "knowledge_repository.capture_max_per_run": {
        "label": "Notes per push",
        "area": "knowledge",
        "group": "Personal Knowledge Repositories",
        "tier": "advanced",
        "help": "The most personal notes one push may add from a person's repository. The rest wait for the next "
        "push or the person's own backfill.",
    },
    "personal_agent.include_groups": {
        "label": "Personal agent for these groups",
        "area": "server",
        "group": "Artifact updates",
        "tier": "advanced",
        "help": "Only members of these groups get Artifact updates. Group names, case-insensitive; empty means everyone.",
    },
    "personal_agent.exclude_groups": {
        "label": "No personal agent for these groups",
        "area": "server",
        "group": "Artifact updates",
        "tier": "advanced",
        "help": "Members of these groups get no Artifact updates. Their follows, rules and agent are kept and automation resumes when they are no longer excluded.",
    },
    "personal_agent.group_precedence": {
        "label": "When a person is in both lists",
        "area": "server",
        "group": "Artifact updates",
        "tier": "advanced",
        "help": "exclude keeps a person in both lists out; include lets membership of an include group win. An empty include list never overrides an exclusion.",
    },
    "features.agent_conversations_enabled": {
        "label": "Give each agent one main conversation per person",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "A person talks to an agent in one conversation that keeps its full history, instead of a new chat each time. On by default.",
    },
    "features.chat_channels_enabled": {
        "label": "Let a team talk with a shared agent in a channel",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "A team keeps one conversation with one agent that uses only data every member may read. Needs agent conversations. Off by default.",
    },
    "chat_channels.guard_rail_classifier_model": {
        "label": "Model that checks guard rails in Collaborative Sessions",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "The model the instance's provider uses to decide each use of a lent harness against its lender's guard rails: a tier (haiku, sonnet, opus) or a model id. Empty means the instance's configured model.",
    },
    "features.channel_shared_context_enabled": {
        "label": "Let people share their own context in channels and sessions",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Members bring their own items to a channel, and a chat can become a Collaborative Session where invited people lend a read-only part of their harness under their own guard rails. Needs Chat Channels. Off by default.",
    },
    "features.agent_glass_avatars_enabled": {
        "label": "Show glass-bot avatars for agents",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Each agent gets a glass bot with its own colour and shape, and its owner can change it. Choices are saved only on a Postgres-backed instance. Off by default.",
    },
    "features.agent_panel_enabled": {
        "label": "Show the agent panel",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "A side panel that shows one agent, opened from the agent's name in a conversation and from its card on the agents page. Needs agent profiles. Off by default.",
    },
    "chat_channels.max_members": {
        "label": "People per channel",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Most people one channel can have at once.",
    },
    "chat_channels.max_open_threads": {
        "label": "Open threads per channel",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Most open threads one channel can hold. Closing a thread frees a place.",
    },
    "chat_channels.turn_lease_seconds": {
        "label": "Seconds an agent answer in a channel may take",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "An answer that takes longer is dropped and the thread is free again.",
    },
    "chat_channels.message_max_chars": {
        "label": "Longest channel message",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Most characters one message in a channel thread may have.",
    },
    "chat_channels.max_scope_items": {
        "label": "Data items per channel",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Most tables and collections one channel scope may hold.",
    },
    "chat_channels.max_contributions": {
        "label": "Contributions per channel",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Most live contributions one contributed channel may hold.",
    },
    "chat_channels.contribution_text_max_chars": {
        "label": "Longest contributed instructions",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Most characters of instructions a member can contribute to a channel.",
    },
    "chat_channels.contribution_kinds": {
        "label": "Kinds members may contribute",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Which kinds of things members may contribute to contributed channels. Empty means every kind.",
    },
    "features.autonomous_agent_enabled": {
        "label": "Let agents work on their own",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "An agent's owner can pause an agent, an unattended run's message to its owner also sends one Slack direct message with a link, an agent can keep a task per subject across runs, and it can ask one of its contacts a question and wait for the answer. Needs agent conversations, agent topics and durable agent runs. Off by default.",
    },
    "features.agent_flags": {
        "label": "Let agents flag findings and actions for people",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "A running agent can put a finding or an action in the Inbox and under Needs you of its owner, of a person in a group it is shared with, or of such a group, with the document and report it concerns and a link to its run, and close it when the problem is gone. Off by default.",
    },
    "features.chat_clear_command_enabled": {
        "label": "Let people clear an agent's context with /clear",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "A chat message that is exactly /clear starts the conversation's sandbox afresh and leaves a divider; the agent then sees only the messages after it, and web chat hides the earlier messages behind Show earlier messages without deleting them. Off by default.",
    },
    "features.agent_topics_enabled": {
        "label": "Let people keep several topics with an agent",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Besides the main conversation a person can keep topics with an agent, and the agent can post into a topic. Needs agent conversations. Off by default.",
    },
    "autonomous_agent.task_max_attempts": {
        "label": "Attempts per agent task",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "How many times an agent task may fail with a confirmed outcome before it is marked failed. A run with an unknown outcome is never retried.",
    },
    "autonomous_agent.task_retry_after_minutes": {
        "label": "Minutes before an agent task is retried",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "How long a task waits before a new run starts after a run failed with a confirmed outcome.",
    },
    "autonomous_agent.question_reminder_working_days": {
        "label": "Working days before an unanswered agent question is reminded",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Monday to Friday in the addressee's time zone, no holidays. The person gets one reminder.",
    },
    "autonomous_agent.question_expiry_working_days": {
        "label": "Working days before an unanswered agent question expires",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "The agent's owner is told and the task continues without the answer. A late answer is still kept and shown to the owner.",
    },
    "autonomous_agent.max_questions_per_task": {
        "label": "Questions an agent may ask per task",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "How many times an agent may ask a contact about one task.",
    },
    "autonomous_agent.task_wait_max_days": {
        "label": "Days ahead an agent may pause its task",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "The furthest an agent may put off its own task with task_wait, or wait for a reply from another person's agent or for work it handed off; a later time is refused.",
    },
    "agent_conversations.max_open_topics_per_agent": {
        "label": "Open topics per person and agent",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Most open topics one person can have with one agent. Closing a topic frees a place.",
    },
    "agent_conversations.max_posts_per_run": {
        "label": "Agent posts per run",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Most messages one agent run or turn may post into conversations with its posting tool.",
    },
    "features.standing_instructions_enabled": {
        "label": "Let agents keep standing instructions for each person",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "A person's lasting preferences for an agent are recorded when they say them, applied in every run of that agent for them, and shown and edited in {brand}. Artifact updates rules become standing instructions. Off by default.",
    },
    "standing_instructions.max_count": {
        "label": "Standing instructions per person and agent",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Most active standing instructions one person can keep for one agent.",
    },
    "standing_instructions.max_chars": {
        "label": "Standing instruction characters per person and agent",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "Most characters all of one person's active standing instructions for one agent may hold. Empty uses the personal agent rules limit.",
    },
    "standing_instructions.model": {
        "label": "Standing instruction reading model",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "The model that picks the standing instruction out of a person's own message. Use a small, cheap one.",
    },
    "features.personal_agent_digest_enabled": {
        "label": "Send the daily personal agent digest",
        "area": "server",
        "group": "Artifact updates",
        "tier": "advanced",
        "help": "Once a day, at each person's digest time, their personal agent sends one summary of what it parked and what it judged unimportant. Applies only while Artifact updates is on.",
    },
    "features.watch_channel_edit": {
        "label": "Let people edit their watch channels",
        "area": "integrations",
        "group": "Artifacts",
        "tier": "advanced",
        "help": "My watches offers Edit on each channel, and a URL channel can move to a new receiver URL without "
        "being removed and added back to every artifact. Off by default.",
    },
    "features.report_actions_enabled": {
        "label": "Let reports start an agent action",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "help": "A published report can offer actions that start a chosen agent with the reader's own numbers, "
        "after the reader confirms them. Turn on only after every server process runs a release that supports it.",
    },
    "agents.agent_run_cancel_lock_timeout_ms": {
        "label": "Wait for a run before retrying a stop",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "unit": "ms",
        "help": "If the run is busy for longer, the stop stays requested and is retried later.",
    },
    "agents.agent_run_cancel_teardown_deadline_seconds": {
        "label": "Time to shut down a stopped run",
        "area": "server",
        "group": "AI",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long a stop may spend closing the run's sandbox before it is retried later.",
    },
    "workflows.blocked_run_max_minutes": {
        "label": "Blocked workflow runs fail after",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "unit": "minutes",
        "help": "How long a workflow run may stay blocked before it fails, so its schedule runs again. A paused "
        "workflow and runs waiting for a person are not counted.",
    },
    "workflows.approval_ttl_hours": {
        "label": "Workflow approvals stay open for",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "unit": "hours",
        "help": "How long a workflow approval waits for an answer before it expires. An expired approval never approves.",
    },
    "workflows.person_wait_recheck_minutes": {
        "label": "Check runs waiting for a person every",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "unit": "minutes",
        "help": "A decision or answer wakes the run at once; this safety check catches a missed wake or an expiry.",
    },
    "workflows.run_slots": {
        "label": "Workflow runs ticked at once",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "help": "Workflow runs one worker process works on at the same time, on a lane of their own.",
    },
    "workflows.email_reply_address_template": {
        "label": "Workflow email reply address",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "help": "Where replies to workflow emails arrive, with {token} where the per-email token goes, such as "
        "agnes-replies+{token}@example.com. Empty means replies are not collected.",
    },
    "workflows.email_trusted_authserv_id": {
        "label": "Trusted mail server id for replies",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "help": "The server id in Authentication-Results that vouches for a reply's sender domain. A reply is "
        "accepted only with a DMARC pass from this server.",
    },
    "workflows.instance_freshness_minutes": {
        "label": "Escalate a failing service workflow after",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "unit": "minutes",
        "help": "Time since the last successful run of a service workflow after which admins get a second alert.",
    },
    "workflows.recipients_max_per_run": {
        "label": "Most people one workflow step may contact per run",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "unit": "people",
        "help": "The ceiling for a list of recipients taken from a query. A longer list fails the run before "
        "anyone is contacted.",
    },
    "workflows.approver_budget_usd": {
        "label": "Most one approver check may cost",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "unit": "US dollars",
        "help": "The ceiling for one model's answer to an approver-agent check of a workflow action. A longer action "
        "is denied unchecked.",
    },
    "agent_runtime.file_link_ttl_s": {
        "label": "Agent file links work for",
        "area": "ai",
        "group": "Agents",
        "tier": "advanced",
        "unit": "seconds",
        "help": "How long a download link to a file an agent made stays valid. Between 60 and 86,400.",
    },
    "corporate_memory_v2.model": {
        "label": "Memory model",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "The AI model that turns conversations into memory proposals and drafts their checks. "
        "Blank uses Claude Haiku 5.5, or the analysis model when Haiku 5.5 isn't available.",
        "control": "model",
    },
    "corporate_memory_v2.brain_pages_model": {
        "label": "Brain Pages model",
        "area": "knowledge",
        "group": "Corporate memory",
        "tier": "advanced",
        "help": "The AI model that writes Brain Pages and checks every sentence against the memory behind it. "
        "Blank uses the instance's Sonnet model.",
        "control": "model",
    },
    "corporate_memory_v2.approval_policy": {
        "label": "Who applies memory proposals",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Automatic approval applies a new or changed item once its memory check verifies it and enough "
        "people agree, and settles a verified conflict only when its decision owner stated the newer version themselves. "
        "Removals and every other conflict wait for a person.",
        "option_labels": {
            "review": ["A person reviews each one", ""],
            "auto": ["Automatic when enough people agree", ""],
        },
    },
    "corporate_memory_v2.min_distinct_users": {
        "label": "People who must agree",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "unit": "people",
        "help": "How many different people's conversations must support a proposal before "
        "it is applied automatically. Between 1 and 50.",
    },
    "corporate_memory_v2.auto_audience_hints": {
        "label": "Knowledge applied automatically",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Which knowledge automatic approval may apply, by who it was learned to concern. Knowledge "
        "about one person always waits for a reviewer. An item applied this way reaches who its proposal "
        "names, usually everyone, without a reviewer narrowing it to a group.",
        "control": "checks",
        "option_labels": {
            "org-wide": ["Everyone in the organization", ""],
            "team": ["One team, group or project", ""],
        },
    },
    "corporate_memory_v2.autopilot_reach": {
        "label": "Who Brain autopilot knowledge reaches",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Under Brain autopilot. Everyone: company knowledge reaches everyone, and the autopilot may widen knowledge "
        "kept for a group, except knowledge in a sensitive domain, holding a secret or from a private conversation. "
        "Run the reach widening once to widen what is already kept for a group.",
        "control": "radio",
        "option_labels": {
            "groups": ["The groups it was kept for", "Widening it to everyone waits for a person"],
            "everyone": ["Everyone", "Except sensitive domains and secrets"],
        },
    },
    "corporate_memory_v2.sensitive_domains": {
        "label": "Sensitive domains",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Memory domains whose knowledge stays with its group when Brain autopilot knowledge reaches "
        "everyone, for example HR or Legal. Name each by its id, slug or name.",
        "control": "chips",
    },
    "corporate_memory_v2.trust_upstream_approval": {
        "label": "Trust notes Kai already approved",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Apply a note a Keboola Kai admin already approved without a second person, "
        "once its memory check passes.",
        "control": "toggle",
    },
    "corporate_memory_v2.settle_unproven": {
        "label": "Settle proposals checks show no gain for",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Under automatic approval, close a new item the assistant already answers right without, and draft "
        "checks again once when they fail with and without it.",
        "control": "toggle",
    },
    "corporate_memory_v2.question_domain_coverage": {
        "label": "Confident domain: wording covered",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "How much of a domain's wording an open question must cover before its suggested domain reaches the "
        "domain owners without an admin confirming it. Between 0.5 and 1.0.",
    },
    "corporate_memory_v2.question_domain_margin": {
        "label": "Confident domain: lead over the next",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "How many times the next domain's score the best domain must reach for a confident suggestion. "
        "Between 1.0 and 10.0.",
    },
    "corporate_memory_v2.question_routing": {
        "label": "Ask the person most likely to know",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Ask each open question's metric owner, a person who taught on its topic, its domain owners or an "
        "admin, in their inbox, with Answer, Not me and Dismiss. Three asks a week at most per person.",
        "control": "toggle",
    },
    "corporate_memory_v2.business_owner_routing": {
        "label": "Route to business owners",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Ask each domain's owners, then its Decision Owners, about open questions; let domain owners ask the "
        "Decision Owners to decide a question or proposal; send each owner a digest of what waits on them.",
        "control": "toggle",
    },
    "corporate_memory_v2.owner_digest_days": {
        "label": "Owner digest every (days)",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "How often each owner gets the digest of what waits on them. Between 1 and 30 days.",
        "control": "number",
    },
    "corporate_memory_v2.curator_routing": {
        "label": "Route open questions and source gaps to domain owners",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Suggest a domain for every open question and source gap for admins to confirm, sort questions by "
        "how many people asked, offer duplicates for merging, and let admins resolve or dismiss source gaps.",
        "control": "toggle",
    },
    "corporate_memory_v2.gap_merge_complete_linkage": {
        "label": "Merge only source gaps that are all alike",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Suggest merging source gaps only when every gap in a group is worded like every other one, so a "
        "chain of look-alike pairs does not join unrelated gaps. Needs routing to domain owners on.",
        "control": "toggle",
    },
    "corporate_memory_v2.decision_offers": {
        "label": "Ask people to settle open knowledge in chat",
        "area": "knowledge",
        "group": "Corporate memory",
        "tier": "advanced",
        "help": "When a person's chat is on a topic the company knowledge has not settled, show a card under the "
        "finished answer. Someone with decision rights settles it; anyone else's answer goes to them. Needs "
        "Turn on rebuilt corporate memory and Company decision log on.",
        "control": "toggle",
    },
    "corporate_memory_v2.decision_offers_claude_code": {
        "label": "Show those cards in Claude Code",
        "area": "knowledge",
        "group": "Corporate memory",
        "tier": "advanced",
        "help": "Show the same cards in Claude Code in {brand} workspaces, as a note to the person after the answer. "
        "Needs Ask people to settle open knowledge in chat on.",
        "control": "toggle",
    },
    "corporate_memory_v2.question_offers": {
        "label": "Offer open knowledge questions in chat",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "When a person's chat is on the topic of an open knowledge question they may know, show the question under a "
        "finished answer with Answer and Not me. Once per conversation, three times a week at most.",
        "control": "toggle",
    },
    "corporate_memory_v2.question_decide": {
        "label": "Decide open questions in place",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Show who asked an open question, draft an answer with {brand}, approve it as a memory item, a decision "
        "or a metric note in one step, tell the people who asked, and export the Improvement Summary for a period.",
        "control": "toggle",
    },
    "corporate_memory_v2.use_judge": {
        "label": "Memory use judge",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Let a super admin price, and then start, one paid run that asks the session analysis model whether "
        "each loaded or possibly missed item applied to a conversation and was used in its final answer. Each run "
        "has a USD cap and keeps only per-item counts.",
        "control": "toggle",
    },
    "corporate_memory_v2.use_report": {
        "label": "Memory use report",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Turn on GET /api/memory/use-report and agnes admin memory use-report: per approved item, the "
        "conversations it was loaded into, searched for and cited in, the context it cost, and conversations where "
        "it may have applied but was neither loaded nor cited.",
        "control": "toggle",
    },
    "corporate_memory_v2.check_daily_budget_usd": {
        "label": "Memory check budget per day",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "unit": "USD",
        "help": "How much memory checks may spend per UTC day, drafting and runs together. "
        "0 runs no checks, so every proposal waits for a person. Between 0 and 1000.",
    },
    "corporate_memory_v2.check_runs_per_arm": {
        "label": "Runs per memory check",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "How many times each memory check runs without the proposal and again with it. Between 1 and 10.",
    },
    "corporate_memory_v2.check_margin": {
        "label": "Required improvement",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "How much higher the pass rate with the proposal must be than without it "
        "for the proposal to count as verified. Between 0.1 and 1.0.",
    },
    "corporate_memory_v2.check_parallel_attempts": {
        "label": "Memory check attempts at once",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "How many attempts of one proposal's memory check run at the same time. The check runner may hold "
        "this many chat sessions at once. Between 1 and 16.",
    },
    "corporate_memory_v2.recheck_interval_days": {
        "label": "Re-check memory items every",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Days between re-runs of each memory item's checks, within the daily check budget. A check that "
        "stops passing opens a proposal to update the item. 0 re-checks only when one is requested. Between 0 and "
        "365.",
    },
    "corporate_memory_v2.fast_path_catch_target": {
        "label": "Share of corrections the fast path catches",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "The share of conversations with a correction or a taught fact that should be analysed early. "
        "0.9 catches about 9 in 10 and analyses about half of all conversations early. Between 0.5 and 0.99.",
    },
    "corporate_memory_v2.keep_quoted_min_chars": {
        "label": "Shortest quote that keeps evidence",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "unit": "characters",
        "help": "When a re-read misses a lesson, its evidence stays only if the quote is still in the conversation "
        'and at least this long, so a short reply such as "yes" never keeps evidence. Between 1 and 500.',
    },
    "corporate_memory_v2.stale_after_days": {
        "label": "Propose retiring unused items after",
        "area": "knowledge",
        "group": "Company memory",
        "tier": "advanced",
        "help": "Days without use and without a passing re-check before an item is proposed for retirement. A "
        "person decides each proposal. 0 never proposes it. Between 0 and 3650.",
    },
    "voice.switchboard_number": {
        "label": "Switchboard number",
        "area": "ai",
        "group": "Voice calls",
        "tier": "advanced",
        "help": "A phone number (international format) that answers for every agent: callers "
        "type the agent's four-digit extension. Empty turns the switchboard off.",
    },
}

_CHAT_ADMIN_GROUP = "Chat admin rights"
_CHAT_ADMIN_POLICY_LABELS: dict[str, list[str]] = {
    "allow": ["Run at once", "The chat makes the change, shows it, and tells the person"],
    "ask": ["Ask the person", "The change waits for the person to approve it on a card in their browser"],
    "deny": ["Refuse", "The chat is told to make the change in the web app instead"],
}
_CHAT_ADMIN_CATEGORY_LABELS: dict[str, str] = {
    "data_apps": "Data apps",
    "tables": "Tables",
    "jobs_routine": "Routine jobs",
    "knowledge": "Knowledge",
    "semantic": "Semantic layer",
    "other_peoples_content": "Other people's content",
    "ownership_transfers": "Ownership transfers",
    "authority_graph": "Groups, grants and access",
    "accounts": "Accounts",
    "secrets_and_sign_in": "Secrets and sign-in",
    "instance_config": "Instance settings",
    "audit_trail": "Audit trail",
    "deletes_and_purges": "Deletes and purges",
    "other_admin": "Other admin changes",
}

for _category, _label in _CHAT_ADMIN_CATEGORY_LABELS.items():
    FIELDS[f"chat_admin_policy.{_category}"] = {
        "label": _label,
        "area": "chat",
        "group": _CHAT_ADMIN_GROUP,
        "tier": "advanced",
        "help": "What the chat does when it wants to make this kind of change. With Check content from untrusted "
        "sources on, content the chat read from an untrusted source turns Run at once into Ask the person.",
        "control": "radio",
        "option_labels": _CHAT_ADMIN_POLICY_LABELS,
    }
_CHAT_ADMIN_TRUST_FIELDS: dict[str, tuple[str, str]] = {
    "trusted_connectors": (
        "Trusted connectors",
        "Connected tools whose results the chat may read without the conversation becoming untrusted. "
        "Use the source's name as it is registered.",
    ),
    "mail_connectors": (
        "Mail connectors",
        "Connected tools that read mail. Mail from a trusted email domain is trusted; any other mail makes "
        "the conversation untrusted.",
    ),
    "trusted_email_domains": (
        "Trusted email domains",
        "Sender domains whose mail the chat trusts. Left unset, it is the sign-in domains.",
    ),
    "trusted_web_prefixes": (
        "Trusted web addresses",
        "Address prefixes, such as https://docs.example.com/, whose pages the chat trusts.",
    ),
}
FIELDS["chat_admin_trust.enabled"] = {
    "label": "Check content from untrusted sources",
    "area": "chat",
    "group": _CHAT_ADMIN_GROUP,
    "tier": "advanced",
    "help": "When the chat reads an untrusted source, such as a web page or mail from another domain, a banner "
    "says so and changes that would run at once wait for the person until they check the content. "
    "The trusted sources below apply only while this is on.",
    "control": "toggle",
}
for _key, (_label, _help) in _CHAT_ADMIN_TRUST_FIELDS.items():
    FIELDS[f"chat_admin_trust.{_key}"] = {
        "label": _label,
        "area": "chat",
        "group": _CHAT_ADMIN_GROUP,
        "tier": "advanced",
        "help": _help,
        "control": "chips",
    }


_KEBOOLA_GPU_FIELDS = {
    "embeddings_url": "Keboola GPU embeddings address",
    "embeddings_model": "Keboola GPU embedding model",
    "dimensions": "Keboola GPU embedding size",
    "reranker_url": "Keboola GPU re-ranking address",
    "reranker_model": "Keboola GPU re-ranking model",
    "reranker_prompt_template": "Keboola GPU re-ranking prompt",
    "timeout_ms": "Keboola GPU wait",
}
for _key, _label in _KEBOOLA_GPU_FIELDS.items():
    FIELDS[f"search.keboola_gpu.{_key}"] = {
        "label": _label,
        "area": "integrations",
        "group": "Artifact search",
        "tier": "advanced",
        "help": "Part of the Keboola GPU preset. Whoever runs the server writes it into the instance configuration.",
        "hidden": "internal",
    }


class _OnlyWhen(TypedDict):
    key: str
    values: list[str | bool]


_ONLY_WHEN_RULES: list[tuple[tuple[str, ...], _OnlyWhen]] = [
    (("ai.base_url", "ai.structured_output"), {"key": "ai.provider", "values": ["openai_compat"]}),
    (("ai.vertex.",), {"key": "ai.provider", "values": ["vertex"]}),
    (("chat.copilot.choice.models",), {"key": "features.copilot_conversations", "values": [True]}),
    (("chat.llm.gateway.",), {"key": "chat.llm.provider", "values": ["gateway"]}),
    (("voice.",), {"key": "voice.enabled", "values": [True]}),
    (
        (
            "push.apns.",
            "push.max_devices_per_user",
            "push.registrations_per_hour",
            "push.inbox_max_age_minutes",
            "push.inbox_burst_limit",
        ),
        {"key": "push.apns.enabled", "values": [True]},
    ),
    (("render.previews.",), {"key": "features.artifact_static_previews", "values": [True]}),
    (("search.",), {"key": "features.better_search", "values": [True]}),
    (("wallet.",), {"key": "wallet.enabled", "values": [True]}),
    (("mcp_edge_identity.",), {"key": "features.mcp_edge_identity", "values": [True]}),
    (("instance.activity_leaderboard_teams",), {"key": "instance.activity_leaderboard", "values": [True]}),
    (("instance.activity_leaderboard_organizations",), {"key": "instance.activity_leaderboard", "values": [True]}),
    (("features.activity_skills",), {"key": "instance.activity_leaderboard", "values": [True]}),
    (("features.artifact_search_index",), {"key": "features.better_search", "values": [True]}),
    (("features.collections_search_index",), {"key": "features.search_index_mirror", "values": [True]}),
    (("session_telemetry.quiet_after_hours",), {"key": "features.quiet_telemetry", "values": [True]}),
    (
        ("session_telemetry.claims_statement_timeout_s", "session_telemetry.claims_read_timeout_s"),
        {"key": "features.telemetry_identity_hints", "values": [True]},
    ),
    (("session_analysis.",), {"key": "session_analysis.enabled", "values": [True]}),
    (("disk_guard.",), {"key": "features.disk_guard", "values": [True]}),
    (
        (
            "features.computer_browser_enabled",
            "computers.",
        ),
        {"key": "features.computers_enabled", "values": [True]},
    ),
    (
        ("chat.durable_turn_lease_seconds", "chat.durable_turn_retention_days"),
        {"key": "features.chat_durable_turns", "values": [True]},
    ),
    (("ai.fallbacks", "ai.prices", "ai.providers"), {"key": "features.llm_model_routing_enabled", "values": [True]}),
    (
        ("agents.agent_run_cancel_lock_timeout_ms", "agents.agent_run_cancel_teardown_deadline_seconds"),
        {"key": "features.agent_run_cancel", "values": [True]},
    ),
    (
        ("corporate_memory_v2.fast_path_catch_target", "features.brain_fast_path_scorer"),
        {"key": "features.brain_fast_path", "values": [True]},
    ),
    (
        ("corporate_memory_v2.min_distinct_users", "corporate_memory_v2.auto_audience_hints"),
        {"key": "corporate_memory_v2.approval_policy", "values": ["auto"]},
    ),
    (
        ("company_decisions.bundle_token_budget", "company_decisions.request_file_per_minute"),
        {"key": "company_decisions.enabled", "values": [True]},
    ),
    (
        ("data_source.snowflake.private_key_env", "data_source.snowflake.private_key_passphrase_env"),
        {"key": "data_source.snowflake.auth_type", "values": ["key_pair"]},
    ),
    (("capabilities.",), {"key": "features.people", "values": [True]}),
    (
        ("people.hidden_groups", "people.unlisted_groups", "people.handover_after_hours"),
        {"key": "features.people", "values": [True]},
    ),
    (("directory.sync.", "directory.sources", "features.unit_groups"), {"key": "features.people", "values": [True]}),
]


def only_when(key: str) -> _OnlyWhen | None:
    for patterns, rule in _ONLY_WHEN_RULES:
        if key == rule["key"]:
            continue
        if any(key == p or (p.endswith(".") and key.startswith(p)) for p in patterns):
            return rule if _shown_together(key, rule["key"]) else None
    return None


def _shown_together(key: str, switch: str) -> bool:
    here, there = FIELDS.get(key), FIELDS.get(switch)
    return bool(here and there and not here.get("hidden") and not there.get("hidden"))


def setting_label(key: str) -> str:
    return with_brand(FIELDS[key]["label"])


def setting_path(key: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", key.lower())
    return f"/admin/server-config/{FIELDS[key]['area']}#setting-{slug}"


def card_shown(card_id: str) -> bool:
    switch = CARD_SWITCHES.get(card_id)
    return switch is None or bool(switch_value(switch))
