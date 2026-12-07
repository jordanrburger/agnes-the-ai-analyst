# Agnes diagrams

Generated from the C4 model in this folder by `python3 scripts/c4.py generate` — do not edit by hand.
GitHub renders the Mermaid blocks below, so a pull request that changes the model shows
the change here. The figures are the views declared in `views/views.dsl`; below them is
one component diagram per container, or per group of a grouped container, with every
element its components have a relationship with.

## Figures

### agnes-c4-context

Who uses Agnes, and what Agnes talks to.

```mermaid
flowchart TB
  e_analyst(["Data analyst<br/>[Person]"])
  e_businessUser(["Business user<br/>[Person]"])
  e_administrator(["Administrator<br/>[Person]"])
  e_aws["Amazon Web Services<br/>[Software System]"]
  e_azure["Microsoft Azure<br/>[Software System]"]
  e_gcp["Google Cloud<br/>[Software System]"]
  e_keboola["Keboola<br/>[Software System]"]
  e_bigquery["Google BigQuery<br/>[Software System]"]
  e_databricks["Databricks<br/>[Software System]"]
  e_snowflake["Snowflake<br/>[Software System]"]
  e_claudeAnalytics["Claude Enterprise Analytics API<br/>[Software System]"]
  e_googleDrive["Google Drive<br/>[Software System]"]
  e_jira["Atlassian Jira<br/>[Software System]"]
  e_sharepoint["Microsoft SharePoint<br/>[Software System]"]
  e_entra["Microsoft Entra ID<br/>[Software System]"]
  e_googleWorkspace["Google Workspace<br/>[Software System]"]
  e_oidcIdp["OIDC identity provider<br/>[Software System]"]
  e_anthropic["Anthropic API<br/>[Software System]"]
  e_vertex["Google Vertex AI<br/>[Software System]"]
  e_geminiApi["Google Gemini API<br/>[Software System]"]
  e_openaiApi["OpenAI API<br/>[Software System]"]
  e_openaiCompat["OpenAI-compatible endpoint<br/>[Software System]"]
  e_searchModels["Search model server<br/>[Software System]"]
  e_decisionModel["Decision model<br/>[Software System]"]
  e_sensitivityProvider["Sensitivity provider<br/>[Software System]"]
  e_llmDispatcher["LLM dispatcher<br/>[Software System]"]
  e_llmGateway["LLM gateway<br/>[Software System]"]
  e_geminiLive["Gemini Live API<br/>[Software System]"]
  e_objectStore["Object store<br/>[Software System]"]
  e_marketplaceRepos["Marketplace git repositories<br/>[Software System]"]
  e_gitHosts["Git hosts<br/>[Software System]"]
  e_duckdbExtensions["DuckDB extension repository<br/>[Software System]"]
  e_acmeCa["Public ACME CA<br/>[Software System]"]
  e_cdnjs["cdnjs<br/>[Software System]"]
  e_gravatar["Gravatar<br/>[Software System]"]
  e_embedProviders["Embed providers<br/>[Software System]"]
  e_huggingFaceHub["Hugging Face Hub<br/>[Software System]"]
  e_packageIndex["Python package index<br/>[Software System]"]
  e_externalMcpServers["Upstream MCP servers<br/>[Software System]"]
  e_slack["Slack<br/>[Software System]"]
  e_msTeams["Microsoft Teams<br/>[Software System]"]
  e_googleChat["Google Chat<br/>[Software System]"]
  e_telegram["Telegram<br/>[Software System]"]
  e_twilio["Twilio<br/>[Software System]"]
  e_apns["Apple Push Notification service<br/>[Software System]"]
  e_smtpRelay["SMTP relay<br/>[Software System]"]
  e_publicWeb["Public web sites<br/>[Software System]"]
  e_replyMailbox["Reply mailbox<br/>[Software System]"]
  e_webhookReceivers["Webhook receivers<br/>[Software System]"]
  e_peerAgnes["Peer Agnes instance<br/>[Software System]"]
  e_supportTracker["Support tracker<br/>[Software System]"]
  e_issueConnector["Issue Connector<br/>[Software System]"]
  e_otlpCollector["OTLP collector<br/>[Software System]"]
  e_usageReceiver["Usage receiver<br/>[Software System]"]
  e_evmChain["EVM chain (Base)<br/>[Software System]"]
  e_x402Network["x402 merchants and discovery<br/>[Software System]"]
  e_clientApp["Client application<br/>[Software System]"]
  e_appleAssociatedDomains["Apple associated domains CDN<br/>[Software System]"]
  e_mcpClients["MCP client<br/>[Software System]"]
  e_confluence["Atlassian Confluence<br/>[Software System]"]
  e_confluenceCloud["Confluence Cloud<br/>[Software System]"]
  e_domino["HCL Domino<br/>[Software System]"]
  e_agnes["Agnes<br/>[Software System]"]
  e_workstation["Analyst workstation<br/>[Software System]"]
  e_analyst -->|"Pulls governed data, queries, publishes findings"| e_agnes
  e_analyst -->|"Works here"| e_workstation
  e_businessUser -->|"Asks questions in chat, Slack or by phone; reads artifacts; gets Telegram…"| e_agnes
  e_administrator -->|"Registers sources, grants access, sets budgets, reviews the audit trail"| e_agnes
  e_clientApp -->|"Calls the agent API with a PAT; fires signed trigger webhooks"| e_agnes
  e_mcpClients -->|"Calls Agnes's MCP server"| e_agnes
  e_workstation -->|"Pulls the RBAC-filtered manifest, and parquet when no signed URL is offered…"| e_agnes
  e_workstation -->|"Downloads parquet from signed URLs"| e_objectStore
  e_workstation -->|"Lists Storage tables for discover-and-register"| e_keboola
  e_jira -->|"Pushes issue changes as signed webhooks"| e_agnes
  e_appleAssociatedDomains -->|"Fetches the app association file of the artifacts host"| e_agnes
  e_twilio -->|"Delivers phone calls as signed webhooks and media streams"| e_agnes
  e_supportTracker -->|"Pushes status changes of mirrored reports"| e_agnes
  e_issueConnector -->|"Files reports and comments, reads the feed of its linked reports and acks what…"| e_agnes
  e_agnes -->|"Object storage for the distribution mirror and artifacts"| e_aws
  e_agnes -->|"Entra ID and Microsoft Graph"| e_azure
  e_agnes -->|"Hosts the instance; BigQuery, Vertex AI, Cloud Storage"| e_gcp
  e_agnes -->|"Batch pull, Metastore semantic layer, OAuth sign-in"| e_keboola
  e_agnes -->|"Remote views, materialized SQL and passthrough reads under a scan cap"| e_bigquery
  e_agnes -->|"Warehouse materialization and per-query remote execution"| e_databricks
  e_agnes -->|"Remote rows and materialized SQL"| e_snowflake
  e_agnes -->|"Per-user token usage and engagement"| e_claudeAnalytics
  e_agnes -->|"Syncs shared folders and verifies enrolled readers’ document access"| e_googleDrive
  e_agnes -->|"Fetches issues, SLA fields and organizations"| e_jira
  e_agnes -->|"Reads pages and attachments under delegated source identities"| e_confluenceCloud
  e_agnes -->|"Connects one allowed site for a knowledge import: OAuth consent, token…"| e_confluence
  e_agnes -->|"Reads Notes documents and attachments under delegated Domino reader identities"| e_domino
  e_agnes -->|"Delta crawl, permissions and change subscriptions"| e_sharepoint
  e_agnes -->|"Signs users in; group sync; app-only Graph tokens"| e_entra
  e_agnes -->|"Signs users in; group sync; passthrough OAuth"| e_googleWorkspace
  e_agnes -->|"Signs users in through runtime SSO; Okta group sync"| e_oidcIdp
  e_agnes -->|"Sends prompts through the broker and server-side components"| e_anthropic
  e_agnes -->|"Sends prompts, keyless"| e_vertex
  e_agnes -->|"Sends prompts to a configured base URL"| e_openaiCompat
  e_agnes -->|"Embeds artifact sections and search queries; re-ranks search results"| e_searchModels
  e_agnes -->|"Sends conversations to be rated for sensitivity"| e_sensitivityProvider
  e_agnes -->|"Asks yes/no questions about messages and session pieces"| e_decisionModel
  e_agnes -->|"Sends prompts with the AI key"| e_geminiApi
  e_agnes -->|"Sends prompts with the AI key"| e_openaiApi
  e_agnes -->|"Optionally forwards model calls"| e_llmDispatcher
  e_agnes -->|"Sends chat's model calls with the gateway's own key"| e_llmGateway
  e_agnes -->|"Realtime voice sessions"| e_geminiLive
  e_agnes -->|"Downloads model weights not baked into the image"| e_huggingFaceHub
  e_agnes -->|"Mirrors parquet behind signed URLs; stores artifact blobs"| e_objectStore
  e_agnes -->|"Clones registered marketplaces nightly"| e_marketplaceRepos
  e_agnes -->|"Clones semantic models and the workspace template; agents' git"| e_gitHosts
  e_agnes -->|"Installs DuckDB extensions"| e_duckdbExtensions
  e_agnes -->|"Materializes and passes through upstream MCP tools"| e_externalMcpServers
  e_agnes -->|"Socket Mode connection; threaded replies and digests"| e_slack
  e_agnes -->|"Replies in 1:1 chats through the Bot Framework Connector"| e_msTeams
  e_agnes -->|"Notifications and verification codes"| e_telegram
  e_agnes -->|"Notifications as direct messages from the Agnes Chat app"| e_googleChat
  e_agnes -->|"Enrolment calls and workflow phone calls"| e_twilio
  e_agnes -->|"Push notifications and retracts to the iPhone app, signed with the team's APNs…"| e_apns
  e_agnes -->|"Sends email"| e_smtpRelay
  e_agnes -->|"Reads replies to workflow emails, read-only"| e_replyMailbox
  e_agnes -->|"Reads public pages named by a workflow, only from its bound domains or the…"| e_publicWeb
  e_agnes -->|"Signed webhook deliveries and conversation export"| e_webhookReceivers
  e_agnes -->|"Mirrors problem reports, and fetches their changes when the tracker cannot…"| e_supportTracker
  e_agnes -->|"Exports LLM traces and artifact usage"| e_otlpCollector
  e_agnes -->|"Copies finished sessions and Brain knowledge from the source instance…"| e_peerAgnes
  e_peerAgnes -->|"A target instance reads finished sessions and Brain knowledge from this one…"| e_agnes
  e_agnes -->|"Product events as JSON batches [HTTPS]"| e_usageReceiver
  e_agnes -->|"Reads USDC state"| e_evmChain
  e_agnes -->|"Buys access over x402"| e_x402Network
  e_slack -->|"Delivers signed events, slash commands and interactivity over HTTP"| e_agnes
  e_msTeams -->|"Delivers Bot Framework-signed activities from 1:1 chats over HTTP"| e_agnes
  e_sharepoint -->|"Graph change notifications for subscribed drives"| e_agnes
  e_agnes -->|"Fetches the pinned keboola-mcp-server for Keboola MCP tools"| e_packageIndex
  e_agnes -->|"Obtains TLS certificates"| e_acmeCa
  e_agnes -->|"Browsers load the CodeMirror editor"| e_cdnjs
  e_agnes -->|"Admins' browsers load people's avatar images"| e_gravatar
  e_agnes -->|"Readers' browsers frame embedded players and Google files"| e_embedProviders
  e_workstation -->|"Installs and upgrades the CLI's dependencies"| e_packageIndex
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef person fill:#08427b,stroke:#052e56,color:#ffffff
  classDef system fill:#1168bd,stroke:#0b4884,color:#ffffff
  class e_aws,e_azure,e_gcp,e_keboola,e_bigquery,e_databricks,e_snowflake,e_claudeAnalytics,e_googleDrive,e_jira,e_sharepoint,e_entra,e_googleWorkspace,e_oidcIdp,e_anthropic,e_vertex,e_geminiApi,e_openaiApi,e_openaiCompat,e_searchModels,e_decisionModel,e_sensitivityProvider,e_llmDispatcher,e_llmGateway,e_geminiLive,e_objectStore,e_marketplaceRepos,e_gitHosts,e_duckdbExtensions,e_acmeCa,e_cdnjs,e_gravatar,e_embedProviders,e_huggingFaceHub,e_packageIndex,e_externalMcpServers,e_slack,e_msTeams,e_googleChat,e_telegram,e_twilio,e_apns,e_smtpRelay,e_publicWeb,e_replyMailbox,e_webhookReceivers,e_peerAgnes,e_supportTracker,e_issueConnector,e_otlpCollector,e_usageReceiver,e_evmChain,e_x402Network,e_clientApp,e_appleAssociatedDomains,e_mcpClients,e_confluence,e_confluenceCloud,e_domino external
  class e_analyst,e_businessUser,e_administrator person
  class e_agnes,e_workstation system
```

### agnes-c4-container

The separately runnable pieces, where state lives, and the analyst workstation.

```mermaid
flowchart TB
  e_businessUser(["Business user<br/>[Person]"])
  e_administrator(["Administrator<br/>[Person]"])
  subgraph b1["Agnes"]
    e_caddy["Caddy<br/>[Container: Caddy]"]
    e_spa["Web SPA<br/>[Container: React, TypeScript, Vite]"]
    e_api["role: api<br/>[Container: Python, FastAPI, Uvicorn]"]
    e_gateway["role: gateway<br/>[Container: Python, FastAPI, Uvicorn]"]
    e_worker["role: worker<br/>[Container: Python, FastAPI, Uvicorn]"]
    e_documentOcrRunner["Optional document OCR runner<br/>[Container: Python, Docling.rs, ONNX Runtime]"]
    e_scheduler["Scheduler<br/>[Container: Python]"]
    e_migrate["Schema migrator<br/>[Container: Alembic]"]
    e_stateApplier["DB backend state applier<br/>[Container: bash, systemd]"]
    e_hostCollector["Host telemetry collector<br/>[Container: OpenTelemetry Collector, systemd]"]
    e_dbBackupJobs["Database backup jobs<br/>[Container: Bash, systemd]"]
    e_dataMigrate["DuckDB-to-Postgres copy<br/>[Container: Python]"]
    e_oneShotExtract["One-shot extract<br/>[Container: Python]"]
    e_appsRunner["apps-runner<br/>[Container: Python]"]
    e_egressProxy["egress-proxy<br/>[Container: Python]"]
    e_dataAppsEgressProxy["dataapps-egress-proxy<br/>[Container: Python]"]
    e_renderBrowser["Render browser<br/>[Container: Docker, Chromium]"]
    e_renderEgressProxy["Render egress proxy<br/>[Container: Python]"]
    e_previewBrowser["Preview browser<br/>[Container: Docker, Chromium]"]
    e_previewEgressProxy["Preview egress proxy<br/>[Container: Python]"]
    e_stepEgressProxy["Workflow step egress proxy<br/>[Container: Python]"]
    e_computersRunner["computers-runner<br/>[Container: Python]"]
    e_computersHost["Computers host setup<br/>[Container: bash, Incus CLI]"]
    e_computer["Computer<br/>[Container: Incus]"]
    e_telegramBot["Telegram bot<br/>[Container: Python]"]
    e_sandbox["Chat sandbox<br/>[Container: Docker]"]
    e_sandboxMetadataGuard["Sandbox metadata guard<br/>[Container: Python]"]
    e_fetchSqlRunner["Artifact fetch SQL runner<br/>[Container: Python, DuckDB]"]
    e_sheetEngineWorker["Sheet engine worker<br/>[Container: Python, IronCalc]"]
    e_xlsxParser["Excel ingest parser<br/>[Container: Python, openpyxl, DuckDB]"]
    e_httpErrorWorker["HTTP error JSON worker<br/>[Container: Python, AnyIO]"]
    e_dataApp["Hosted data app<br/>[Container: Docker]"]
    e_coordination["Coordination backend<br/>[Container: in-process #124; Redis]"]
    e_appState[("App state<br/>[Container: PostgreSQL #124; DuckDB]")]
    e_extracts[("Extracts tree<br/>[Container: Filesystem]")]
    e_analytics[("Analytics plane<br/>[Container: DuckDB #124; DuckLake]")]
    e_computersPool[("Computers pool<br/>[Container: Incus storage pool, btrfs]")]
    e_stateDisk[("Instance data disk<br/>[Container: Filesystem]")]
  end
  subgraph b2["Analyst workstation"]
    e_cli["agnes CLI<br/>[Container: Python]"]
    e_localAnalytics[("Local analytics<br/>[Container: DuckDB, Parquet]")]
    e_claudeCode["Claude Code workspace<br/>[Container: Claude Code]"]
    e_codex["Codex workspace<br/>[Container: OpenAI Codex CLI]"]
    e_grokBot["Grok Bot computer<br/>[Container: Grok Bot]"]
  end
  e_businessUser -->|"React pages [HTTPS]"| e_spa
  e_businessUser -->|"Web chat, server-rendered pages, artifacts and data apps [HTTPS]"| e_caddy
  e_administrator -->|"Admin pages [HTTPS]"| e_spa
  e_administrator -->|"/admin console [HTTPS]"| e_caddy
  e_spa -->|"Same-origin JSON REST [HTTPS]"| e_caddy
  e_cli -->|"Manifest, downloads, queries, push [HTTPS + bearer PAT]"| e_caddy
  e_cli -->|"Break-glass, metric import and repair commands open app state directly on the…"| e_appState
  e_cli -->|"Rebuilds views over pulled parquet [DuckDB]"| e_localAnalytics
  e_claudeCode -->|"Skills and hooks shell out to it"| e_cli
  e_claudeCode -->|"OTLP session telemetry [HTTPS]"| e_caddy
  e_codex -->|"Hooks shell out to it"| e_cli
  e_codex -->|"MCP and OTLP telemetry [HTTPS]"| e_caddy
  e_caddy -->|"REST, web, MCP, artifacts host and /apps/#lt;slug#gt; [HTTP]"| e_api
  e_caddy -->|"/api/chat/*, /api/notifications/ws, /api/slack/*, /api/teams/messages [HTTP]"| e_gateway
  e_caddy -->|"Reads the TLS certificate and key in cert-file mode, the default [File]"| e_stateDisk
  e_caddy -->|"Serves whole-table parquet downloads straight from the extracts tree after…"| e_extracts
  e_api -->|"RBAC-checked proxy to /apps/#lt;slug#gt; [HTTP / WebSocket]"| e_dataApp
  e_api -->|"Data-app container control [HTTP]"| e_appsRunner
  e_api -->|"Computer lifecycle, files, services and the screen relay [HTTP]"| e_computersRunner
  e_api -->|"Reads and writes app state through the repository factory [SQL]"| e_appState
  e_api -->|"Answers read-only queries; some requests rebuild one source [DuckDB]"| e_analytics
  e_api -->|"Serves the parquet downloads Caddy does not; writes Jira, collection…"| e_extracts
  e_api -->|"Rate limits, caches, leases, notifications [in-process or Redis]"| e_coordination
  e_api -->|"Sends large error JSON and its request ID and receives the annotated bytes…"| e_httpErrorWorker
  e_api -->|"Config overlay, uploads, clones, collection files and queued backend-switch…"| e_stateDisk
  e_api -->|"Queues jobs [job queue]"| e_worker
  e_api -->|"MCP tools' chat, agent and session-file calls on an instance split into…"| e_gateway
  e_gateway -->|"Creates the docker sandbox; stdin and frame stream [HTTP]"| e_appsRunner
  e_gateway -->|"Starts the computer; runs the session; stdin and frame stream [HTTP]"| e_computersRunner
  e_gateway -->|"Chat sessions, messages, agent runs and usage [SQL]"| e_appState
  e_gateway -->|"Routing leases, replay streams, notification pub/sub [in-process or Redis]"| e_coordination
  e_gateway -->|"Sends large error JSON and its request ID and receives the annotated bytes…"| e_httpErrorWorker
  e_gateway -->|"Per-user and per-session workspaces [File]"| e_stateDisk
  e_gateway -->|"In-process calls into shared api code: broker policy, artifacts, repositories…"| e_api
  e_worker -->|"Claims jobs; writes catalog, knowledge, facts and audit rows [SQL]"| e_appState
  e_worker -->|"Connectors write the extract.duckdb contract [File]"| e_extracts
  e_worker -->|"Rebuilds master views under the rebuild mutex [DuckDB]"| e_analytics
  e_worker -->|"Singleton leases for some job kinds; publishes notify:{user} [in-process or…"| e_coordination
  e_worker -->|"Sends large error JSON and its request ID and receives the annotated bytes…"| e_httpErrorWorker
  e_worker -->|"Marketplace clones, packaged knowledge, collected sessions [File]"| e_stateDisk
  e_worker -->|"Starts, polls, stops and removes App job containers; checks the preview…"| e_appsRunner
  e_scheduler -->|"Calls run-* and other endpoints on offset cadences [HTTP + bearer]"| e_api
  e_scheduler -->|"Reads the support-mirror vault secrets to decide whether to schedule…"| e_appState
  e_gateway -->|"Queues agent_response and agent_run jobs [job queue]"| e_worker
  e_stateApplier -->|"Reads the target flag and queued backend-switch jobs; writes job status, the…"| e_stateDisk
  e_stateApplier -->|"Starts or stops the Postgres side-car [Docker socket]"| e_appState
  e_stateApplier -->|"The migrator copies app state between DuckDB and Postgres [SQL]"| e_appState
  e_stateApplier -->|"Stops and recreates the app container around a backend switch [Docker socket]"| e_api
  e_stateApplier -->|"Recreates the scheduler after a backend switch [Docker socket]"| e_scheduler
  e_migrate -->|"alembic upgrade heads [SQL]"| e_appState
  e_dataMigrate -->|"Reads the frozen system.duckdb app state [DuckDB]"| e_appState
  e_dataMigrate -->|"Copies its rows into Postgres [SQL]"| e_appState
  e_dataMigrate -->|"Completion marker next to system.duckdb [File]"| e_stateDisk
  e_oneShotExtract -->|"Registered keboola rows, the vault storage token when the environment has…"| e_appState
  e_oneShotExtract -->|"Writes the Keboola extract.duckdb and parquet [File]"| e_extracts
  e_oneShotExtract -->|"Rebuilds the master views once [DuckDB]"| e_analytics
  e_appsRunner -->|"Creates, pauses, resumes and removes the container; relays stdin, the frame…"| e_sandbox
  e_appsRunner -->|"Creates the job network, runs one browser container per render from its own…"| e_renderBrowser
  e_appsRunner -->|"Creates the job's egress proxy with its allowlist and removes it with the job…"| e_renderEgressProxy
  e_renderBrowser -->|"Every navigation, redirect and subresource [HTTP proxy, CONNECT]"| e_renderEgressProxy
  e_renderEgressProxy -->|"Artifact version pages and assets on the reader host, opened with a render…"| e_api
  e_appsRunner -->|"Creates the preview network and the long-lived preview browser, runs one…"| e_previewBrowser
  e_appsRunner -->|"Creates the preview egress proxy with the reader host or app host allowlist…"| e_previewEgressProxy
  e_previewBrowser -->|"Every navigation, redirect and subresource [HTTP proxy, CONNECT]"| e_previewEgressProxy
  e_previewEgressProxy -->|"Artifact version pages, assets and shared data snapshots on the reader host…"| e_api
  e_appsRunner -->|"Creates the step's internal network and its egress proxy with the step's…"| e_stepEgressProxy
  e_sandbox -->|"Workflow agent step: every outbound connection, Agnes API and MCP calls and…"| e_stepEgressProxy
  e_stepEgressProxy -->|"The step sandbox's Agnes API and MCP calls, to the Agnes server's own host and…"| e_api
  e_appsRunner -->|"Creates it in the sandbox's network namespace for every sandbox start, waits…"| e_sandboxMetadataGuard
  e_sandboxMetadataGuard -->|"Blackholes the cloud metadata routes in its network namespace, then releases…"| e_sandbox
  e_appsRunner -->|"Reports data-app container lifecycle events for the audit log [HTTP]"| e_api
  e_appsRunner -->|"Creates, wakes and sleeps the container, and runs and removes the one-off…"| e_dataApp
  e_computersRunner -->|"Creates, starts, hibernates, resets; exec, files, screen relay [Incus socket]"| e_computer
  e_computersHost -->|"Starts the sidecar; reads the running version and the image build files from…"| e_computersRunner
  e_computersHost -->|"Creates it, recovers it from the dedicated disk after a VM replacement, grows…"| e_computersPool
  e_computersRunner -->|"Creates, snapshots, restores and removes home volumes and machines [Incus…"| e_computersPool
  e_computer -->|"Its machine disk and home volume [Incus storage]"| e_computersPool
  e_computersHost -->|"Builds and replaces the agnes-computer image computers start from [Incus CLI]"| e_computer
  e_computersHost -->|"Reads the features and computers blocks of the instance.yaml overlay [File]"| e_stateDisk
  e_sandbox -->|"Docker provider: Agnes API and MCP calls over the internal network; model…"| e_api
  e_sandbox -->|"Docker provider: the session directory and the user's workspace, bind-mounted…"| e_stateDisk
  e_sandbox -->|"Outbound connections when the docker provider runs in allowlist egress mode…"| e_egressProxy
  e_dataApp -->|"Agnes API with a scoped token [HTTP]"| e_api
  e_dataApp -->|"Reads its config.json (clone URL with token, secrets) from its bind-mounted…"| e_stateDisk
  e_dataApp -->|"Every other outbound connection [CONNECT]"| e_dataAppsEgressProxy
  e_telegramBot -->|"telegram-poll leader lease; publishes notify:{user} [in-process or Redis]"| e_coordination
  e_telegramBot -->|"Resolves users and writes audit rows [SQL]"| e_appState
  e_computer -->|"The saved-logins filler in the agent's browser waits for a fill request and…"| e_api
  e_computer -->|"The recorder in the agent's browser sends the steps of a taught task and…"| e_api
  e_computer -->|"The helper in the owner's browser sends the sites the owner signed in to after…"| e_api
  e_computer -->|"The agent's browser checks whether its owner holds the screen; the agent asks…"| e_api
  e_telegramBot -->|"Linked chat ids and pending verification codes as JSON [File]"| e_stateDisk
  e_scheduler -->|"Last-run timestamps; reads the instance.yaml overlay [File]"| e_stateDisk
  e_appsRunner -->|"Data-app config.json, live memory reserve and shared admission lock [File]"| e_stateDisk
  e_dbBackupJobs -->|"Dumps the database and restores it into scratch databases [Docker socket]"| e_appState
  e_hostCollector -->|"Scrapes /metrics and probes readyz and /api/health [HTTP]"| e_api
  e_hostCollector -->|"Reads database-level statistics as the monitoring role [SQL]"| e_appState
  e_hostCollector -->|"Reads the heartbeat and backup marker ages [File]"| e_stateDisk
  e_dbBackupJobs -->|"Writes dated dumps; reads the backup settings in instance.yaml [Filesystem]"| e_stateDisk
  classDef container fill:#438dd5,stroke:#2e6295,color:#ffffff
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef ephemeral fill:#6a1b9a,stroke:#4a126b,color:#ffffff,stroke-dasharray:5 4
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  classDef person fill:#08427b,stroke:#052e56,color:#ffffff
  class e_spa,e_api,e_gateway,e_worker,e_cli,e_claudeCode,e_codex,e_grokBot container
  class e_appState,e_extracts,e_analytics,e_computersPool,e_stateDisk,e_localAnalytics datastore
  class e_renderBrowser,e_renderEgressProxy,e_stepEgressProxy,e_computer,e_sandbox,e_sandboxMetadataGuard,e_fetchSqlRunner,e_sheetEngineWorker,e_xlsxParser,e_httpErrorWorker,e_dataApp ephemeral
  class e_caddy,e_documentOcrRunner,e_scheduler,e_migrate,e_stateApplier,e_hostCollector,e_dbBackupJobs,e_dataMigrate,e_oneShotExtract,e_appsRunner,e_egressProxy,e_dataAppsEgressProxy,e_previewBrowser,e_previewEgressProxy,e_computersRunner,e_computersHost,e_telegramBot,e_coordination infra
  class e_businessUser,e_administrator person
```

### agnes-c4-component-app

Inside role: api — how a request becomes an authorized read.

```mermaid
flowchart TB
  e_bigquery["Google BigQuery<br/>[Software System]"]
  e_databricks["Databricks<br/>[Software System]"]
  e_snowflake["Snowflake<br/>[Software System]"]
  e_entra["Microsoft Entra ID<br/>[Software System]"]
  e_googleWorkspace["Google Workspace<br/>[Software System]"]
  e_oidcIdp["OIDC identity provider<br/>[Software System]"]
  e_objectStore["Object store<br/>[Software System]"]
  subgraph b2["Agnes"]
    e_appState[("App state<br/>[Container: PostgreSQL #124; DuckDB]")]
    e_extracts[("Extracts tree<br/>[Container: Filesystem]")]
    e_analytics[("Analytics plane<br/>[Container: DuckDB #124; DuckLake]")]
    subgraph b1["role: api"]
      subgraph b3["Platform"]
        e_apiAudit["Audit log<br/>[Component: Python]"]
      end
      subgraph b4["Identity and access"]
        e_apiAuthProviders["Sign-in providers<br/>[Component: Python, OIDC]"]
        e_apiPatResolver["Caller resolution<br/>[Component: Python]"]
        e_apiAccess["Access gates<br/>[Component: Python]"]
        e_apiGrants["Grant resolution<br/>[Component: Python]"]
      end
      subgraph b5["App state"]
        e_apiRepoFactory["Repositories factory<br/>[Component: Python]"]
        e_apiRepositories["App-state repositories<br/>[Component: Python, SQLAlchemy, DuckDB]"]
      end
      subgraph b6["Data access and query"]
        e_apiQuery["Query API<br/>[Component: FastAPI, DuckDB]"]
        e_apiSqlGate["SQL gate<br/>[Component: Python]"]
        e_apiRemoteEngines["Remote engines<br/>[Component: Python]"]
        e_apiPolicies["Table access policies<br/>[Component: Python, DuckDB]"]
        e_apiCatalog["Catalog and table metadata API<br/>[Component: FastAPI, Arrow]"]
        e_apiManifest["Distribution and sync API<br/>[Component: FastAPI]"]
      end
      subgraph b7["Agents and MCP"]
        e_apiMcp["MCP server<br/>[Component: Python, MCP]"]
      end
      subgraph b8["Web UI"]
        e_apiWeb["Web pages<br/>[Component: FastAPI, Jinja2]"]
      end
    end
  end
  e_apiAudit -->|"audit_log rows [in-process]"| e_apiRepositories
  e_apiAuthProviders -->|"OIDC sign-in; per-user data OAuth [OIDC]"| e_googleWorkspace
  e_apiAuthProviders -->|"Single-tenant OIDC [OIDC]"| e_entra
  e_apiAuthProviders -->|"Runtime SSO presets [OIDC]"| e_oidcIdp
  e_apiAuthProviders -->|"Users and Everyone membership, OAuth clients, login audit rows [SQL]"| e_appState
  e_apiAuthProviders -->|"Mints the session JWT and signs connect state [in-process]"| e_apiPatResolver
  e_apiPatResolver -->|"Owner and viewer intersection for data-app viewers [in-process]"| e_apiGrants
  e_apiPatResolver -->|"Token hashes, users, session participants and agents [SQL]"| e_appState
  e_apiAccess -->|"Resolves the caller [in-process]"| e_apiPatResolver
  e_apiAccess -->|"user_groups, memberships and resource_grants [SQL]"| e_appState
  e_apiGrants -->|"Admin, principal-session, collection and data-app-owner checks [in-process]"| e_apiAccess
  e_apiGrants -->|"resource_grants, groups and memberships [in-process]"| e_apiRepositories
  e_apiRepoFactory -->|"Constructs the class registered for the active backend [in-process]"| e_apiRepositories
  e_apiRepositories -->|"Reads and writes app-state rows [SQL]"| e_appState
  e_apiQuery -->|"Per-view verdict for every referenced relation [in-process]"| e_apiSqlGate
  e_apiQuery -->|"Substitutes the table's policy [in-process]"| e_apiPolicies
  e_apiQuery -->|"Routes a remote statement to its one engine [in-process]"| e_apiRemoteEngines
  e_apiQuery -->|"Runs the guarded statement on the master views [DuckDB]"| e_analytics
  e_apiQuery -->|"Remote push-down under the dry-run scan cap [DuckDB BigQuery extension]"| e_bigquery
  e_apiQuery -->|"Remote execution, byte-limited [Statement Execution API]"| e_databricks
  e_apiQuery -->|"Registry-gated sf.* paths inside DuckDB [DuckDB Snowflake extension]"| e_snowflake
  e_apiQuery -->|"table_registry rows; query audit rows [SQL]"| e_appState
  e_apiQuery -->|"Per-user scan quota and the BigQuery dry-run byte estimate [in-process]"| e_apiCatalog
  e_apiQuery -->|"Accessible tables and per-table access checks [in-process]"| e_apiGrants
  e_apiSqlGate -->|"Shared refusal message for a table outside the stack [in-process]"| e_apiGrants
  e_apiRemoteEngines -->|"Gates hybrid SQL; dialect masking [in-process]"| e_apiSqlGate
  e_apiRemoteEngines -->|"Remote table_registry rows per engine [SQL]"| e_appState
  e_apiRemoteEngines -->|"Hybrid sub-query COUNT pre-check and Arrow fetch [BigQuery jobs API]"| e_bigquery
  e_apiRemoteEngines -->|"Reuses the query guard's SQL masking and catalog-metadata checks [in-process]"| e_apiQuery
  e_apiPolicies -->|"Resolves the caller principal and grants [in-process]"| e_apiAccess
  e_apiPolicies -->|"Describes policy-wrapped relations [DuckDB]"| e_analytics
  e_apiPolicies -->|"table_registry rows, group memberships and sync_state [SQL]"| e_appState
  e_apiCatalog -->|"Reuses the query guards and quota for sample and scan [in-process]"| e_apiQuery
  e_apiCatalog -->|"Sample and schema over local views [DuckDB]"| e_analytics
  e_apiCatalog -->|"Registry, metric definitions, glossary terms, column metadata, metadata cache…"| e_appState
  e_apiCatalog -->|"Policy-substituted sample, scan, profile and effective schema [in-process]"| e_apiPolicies
  e_apiManifest -->|"Presigns a GET only when the mirror md5 matches sync_state [S3]"| e_objectStore
  e_apiManifest -->|"Streams parquet downloads [File]"| e_extracts
  e_apiManifest -->|"sync_state, table_registry and subscriptions [SQL]"| e_appState
  e_apiMcp -->|"OAuth 2.1 access tokens [in-process]"| e_apiAuthProviders
  e_apiMcp -->|"PAT authentication [in-process]"| e_apiPatResolver
  e_apiMcp -->|"Constrained SELECT for /api/mcp/query-table [DuckDB]"| e_analytics
  e_apiMcp -->|"Substitutes the table's access policy in the per-table SELECT [in-process]"| e_apiPolicies
  e_apiWeb -->|"Resolves the cookie session [in-process]"| e_apiPatResolver
  e_apiWeb -->|"Page gating [in-process]"| e_apiAccess
  e_apiWeb -->|"Page data [SQL]"| e_appState
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  class e_apiAudit,e_apiAuthProviders,e_apiPatResolver,e_apiAccess,e_apiGrants,e_apiRepoFactory,e_apiRepositories,e_apiQuery,e_apiSqlGate,e_apiRemoteEngines,e_apiPolicies,e_apiCatalog,e_apiManifest,e_apiMcp,e_apiWeb component
  class e_appState,e_extracts,e_analytics datastore
  class e_bigquery,e_databricks,e_snowflake,e_entra,e_googleWorkspace,e_oidcIdp,e_objectStore external
```

### agnes-c4-component-data

Inside role: worker — the data path and the document path, sharing one job runtime.

```mermaid
flowchart TB
  e_keboola["Keboola<br/>[Software System]"]
  e_bigquery["Google BigQuery<br/>[Software System]"]
  e_databricks["Databricks<br/>[Software System]"]
  e_snowflake["Snowflake<br/>[Software System]"]
  e_claudeAnalytics["Claude Enterprise Analytics API<br/>[Software System]"]
  e_sharepoint["Microsoft SharePoint<br/>[Software System]"]
  e_anthropic["Anthropic API<br/>[Software System]"]
  e_vertex["Google Vertex AI<br/>[Software System]"]
  e_objectStore["Object store<br/>[Software System]"]
  subgraph b2["Agnes"]
    e_appState[("App state<br/>[Container: PostgreSQL #124; DuckDB]")]
    e_extracts[("Extracts tree<br/>[Container: Filesystem]")]
    e_analytics[("Analytics plane<br/>[Container: DuckDB #124; DuckLake]")]
    subgraph b1["role: worker"]
      subgraph b3["Job runtime"]
        e_wkRuntime["Job runtime<br/>[Component: Python]"]
      end
      subgraph b4["Data path"]
        e_wkKeboola["Keboola connector<br/>[Component: Python, DuckDB Keboola extension]"]
        e_wkBigQuery["BigQuery connector<br/>[Component: Python, DuckDB BigQuery extension]"]
        e_wkDatabricks["Databricks connector<br/>[Component: Python, Statement Execution API]"]
        e_wkSnowflake["Snowflake connector<br/>[Component: Python, DuckDB Snowflake extension]"]
        e_wkClaudeEnterprise["Claude Enterprise connector<br/>[Component: Python, httpx]"]
        e_wkOrchestrator["SyncOrchestrator<br/>[Component: Python, DuckDB]"]
        e_wkExtractContract["Extract contract and remote-attach gate<br/>[Component: Python, DuckDB]"]
        e_wkMirror["Object store and distribution mirror<br/>[Component: Python, S3]"]
      end
      subgraph b5["Document path"]
        e_wkCrawler["SharePoint crawler<br/>[Component: Python, Microsoft Graph]"]
        e_wkConvert["Document conversion<br/>[Component: Python]"]
        e_wkAnonymize["Anonymization<br/>[Component: Python]"]
        e_wkFacts["Fact extraction<br/>[Component: Python, LLM]"]
        e_wkLlmClient["LLM extraction client<br/>[Component: Python]"]
      end
    end
  end
  e_wkRuntime -->|"claim_next, heartbeat, complete and fail on jobs; LISTEN agnes_jobs wakeup [SQL]"| e_appState
  e_wkRuntime -->|"analytics-rebuild, analytics-migrate, jira-refresh, ducklake-maintenance…"| e_wkOrchestrator
  e_wkRuntime -->|"distribution-mirror after every successful data-refresh [in-process]"| e_wkMirror
  e_wkRuntime -->|"corpus-extraction, folder reindex, ACL sync [in-process]"| e_wkCrawler
  e_wkRuntime -->|"sharepoint-facts-extraction [in-process]"| e_wkFacts
  e_wkKeboola -->|"Attaches the project and copies tables to parquet [DuckDB Keboola extension]"| e_keboola
  e_wkKeboola -->|"Export jobs, table metadata and change detection; signed-URL slice downloads…"| e_keboola
  e_wkKeboola -->|"extract.duckdb (_meta and views) and data/*.parquet via atomic publish [File]"| e_extracts
  e_wkKeboola -->|"Atomic parquet publish; disarms an orphaned _remote_attach [in-process]"| e_wkExtractContract
  e_wkKeboola -->|"table_registry, source_connections and connection secrets; sync_state [SQL]"| e_appState
  e_wkBigQuery -->|"Attaches datasets and creates remote views [DuckDB BigQuery extension]"| e_bigquery
  e_wkBigQuery -->|"Dry-run estimates and labelled Storage Read and jobs API reads…"| e_bigquery
  e_wkBigQuery -->|"extract.duckdb remote views and materialized data/*.parquet [File]"| e_extracts
  e_wkBigQuery -->|"bq_metadata_cache and table_registry [SQL]"| e_appState
  e_wkBigQuery -->|"Atomic publish, connection resolution and _remote_attach disarm [in-process]"| e_wkExtractContract
  e_wkDatabricks -->|"Runs registered SQL and fetches Arrow results [Statement Execution API]"| e_databricks
  e_wkDatabricks -->|"Optional Unity Catalog ATTACH for local joins [DuckDB uc_catalog]"| e_databricks
  e_wkDatabricks -->|"data/*.parquet and extract.duckdb remote views [File]"| e_extracts
  e_wkDatabricks -->|"table_registry and source_connections [SQL]"| e_appState
  e_wkDatabricks -->|"Atomic publish, connection resolution and _remote_attach disarm [in-process]"| e_wkExtractContract
  e_wkSnowflake -->|"Attaches the account and runs materialized SQL [DuckDB Snowflake extension]"| e_snowflake
  e_wkSnowflake -->|"data/*.parquet and extract.duckdb views [File]"| e_extracts
  e_wkSnowflake -->|"Connection secrets and table_registry [SQL]"| e_appState
  e_wkSnowflake -->|"Atomic publish, connection resolution and _remote_attach disarm [in-process]"| e_wkExtractContract
  e_wkClaudeEnterprise -->|"Reads daily per-user usage and engagement [HTTPS REST]"| e_claudeAnalytics
  e_wkClaudeEnterprise -->|"data/*.parquet and extract.duckdb views [File]"| e_extracts
  e_wkClaudeEnterprise -->|"Connection secrets and table_registry [SQL]"| e_appState
  e_wkClaudeEnterprise -->|"Atomic publish and connection resolution [in-process]"| e_wkExtractContract
  e_wkOrchestrator -->|"Scans and attaches every extract.duckdb read-only; hashes parquet parts [DuckDB]"| e_extracts
  e_wkOrchestrator -->|"Rebuilds master views, or copy-ingests into DuckLake [DuckDB / DuckLake]"| e_analytics
  e_wkOrchestrator -->|"sync_state, view ownership and the rebuild advisory lease [SQL]"| e_appState
  e_wkOrchestrator -->|"Gates _remote_attach replay on registered remote rows [in-process]"| e_wkExtractContract
  e_wkOrchestrator -->|"Replays the BigQuery _remote_attach during a rebuild [DuckDB BigQuery extension]"| e_bigquery
  e_wkOrchestrator -->|"Replays the Keboola _remote_attach [DuckDB Keboola extension]"| e_keboola
  e_wkOrchestrator -->|"Replays the Snowflake _remote_attach [DuckDB Snowflake extension]"| e_snowflake
  e_wkOrchestrator -->|"Replays the Unity Catalog _remote_attach [DuckDB uc_catalog]"| e_databricks
  e_wkOrchestrator -->|"Metadata token, attach URL and rebuild_from_registry on attach drift…"| e_wkBigQuery
  e_wkOrchestrator -->|"attach_snowflake, the ADBC driver and the connection token on replay…"| e_wkSnowflake
  e_wkOrchestrator -->|"attach_unity_catalog on replay [in-process]"| e_wkDatabricks
  e_wkOrchestrator -->|"Connection-scoped attach token on replay [in-process]"| e_wkKeboola
  e_wkOrchestrator -->|"Queues analytics-rebuild when the BigQuery attach URL drifts [job queue]"| e_wkRuntime
  e_wkExtractContract -->|"Publishes parquet atomically; removes orphaned _remote_attach rows [File]"| e_extracts
  e_wkExtractContract -->|"source_connections, connection secrets and remote table_registry rows [SQL]"| e_appState
  e_wkMirror -->|"Uploads changed parquet, reads and presigns objects, maintains _mirrored.json…"| e_objectStore
  e_wkMirror -->|"Reads the parquet the manifest already serves [File]"| e_extracts
  e_wkCrawler -->|"Delta crawl, item download, permissions and change subscriptions [Microsoft…"| e_sharepoint
  e_wkCrawler -->|"Converts each file to markdown [in-process]"| e_wkConvert
  e_wkCrawler -->|"Anonymizes markdown before ingest [in-process]"| e_wkAnonymize
  e_wkCrawler -->|"Starts the facts pass after a crawl [in-process]"| e_wkFacts
  e_wkCrawler -->|"corpus_files, extraction_runs, connection state, mirrored groups and grants…"| e_appState
  e_wkConvert -->|"Scan OCR and image transcription [HTTPS]"| e_anthropic
  e_wkConvert -->|"Scan OCR and image transcription on Vertex [HTTPS]"| e_vertex
  e_wkConvert -->|"Builds its LLM client through the anonymization client factory [in-process]"| e_wkAnonymize
  e_wkConvert -->|"Model tier and Vertex settings for scan OCR and vision [in-process]"| e_wkLlmClient
  e_wkConvert -->|"Classifies and records provider rate-limit conditions [in-process]"| e_wkFacts
  e_wkAnonymize -->|"LLM entity detection [HTTPS]"| e_anthropic
  e_wkAnonymize -->|"LLM entity detection on Vertex [HTTPS]"| e_vertex
  e_wkAnonymize -->|"Reads or provisions the anonymization/hmac_key vault row [SQL]"| e_appState
  e_wkFacts -->|"Per-document extraction; Message Batches for bulk passes [HTTPS]"| e_anthropic
  e_wkFacts -->|"Synchronous extraction with per-connection region pinning [HTTPS]"| e_vertex
  e_wkFacts -->|"Model tier and Vertex settings [in-process]"| e_wkLlmClient
  e_wkFacts -->|"Graph facts, the LLM response cache and per-connection facts state [SQL]"| e_appState
  e_wkFacts -->|"Builds its LLM client and retry classification through the anonymization…"| e_wkAnonymize
  e_wkLlmClient -->|"Structured extraction [HTTPS]"| e_anthropic
  e_wkLlmClient -->|"Claude on Vertex with application default credentials [HTTPS]"| e_vertex
  e_wkLlmClient -->|"Reads the AI key and each named provider's key from system_secrets [SQL]"| e_appState
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  class e_wkRuntime,e_wkKeboola,e_wkBigQuery,e_wkDatabricks,e_wkSnowflake,e_wkClaudeEnterprise,e_wkOrchestrator,e_wkExtractContract,e_wkMirror,e_wkCrawler,e_wkConvert,e_wkAnonymize,e_wkFacts,e_wkLlmClient component
  class e_appState,e_extracts,e_analytics datastore
  class e_keboola,e_bigquery,e_databricks,e_snowflake,e_claudeAnalytics,e_sharepoint,e_anthropic,e_vertex,e_objectStore external
```

### agnes-c4-component-agent

Inside role: gateway — one agent turn, from the session API through ChatManager to its sandbox.

```mermaid
flowchart TB
  e_anthropic["Anthropic API<br/>[Software System]"]
  e_vertex["Google Vertex AI<br/>[Software System]"]
  e_objectStore["Object store<br/>[Software System]"]
  subgraph b1["Agnes"]
    e_api["role: api<br/>[Container: Python, FastAPI, Uvicorn]"]
    e_appsRunner["apps-runner<br/>[Container: Python]"]
    e_egressProxy["egress-proxy<br/>[Container: Python]"]
    e_sandbox["Chat sandbox<br/>[Container: Docker]"]
    e_sandboxMetadataGuard["Sandbox metadata guard<br/>[Container: Python]"]
    e_coordination["Coordination backend<br/>[Container: in-process #124; Redis]"]
    e_appState[("App state<br/>[Container: PostgreSQL #124; DuckDB]")]
    e_stateDisk[("Instance data disk<br/>[Container: Filesystem]")]
    subgraph b2["role: gateway"]
      subgraph b3["Session lifecycle"]
        e_gwChatApi["Chat API<br/>[Component: FastAPI, WebSocket]"]
        e_gwAgentSessions["Agent sessions API<br/>[Component: FastAPI, SSE]"]
        e_gwChatManager["ChatManager<br/>[Component: Python]"]
        e_gwRouting["Routing lease<br/>[Component: Python]"]
        e_gwReplay["Replay and inbound streams<br/>[Component: Python]"]
      end
      subgraph b4["Sandbox and workspace"]
        e_gwProvider["Sandbox providers<br/>[Component: Python]"]
        e_gwWorkspace["Workspace and profile staging<br/>[Component: Python]"]
      end
      subgraph b5["Agent runs and answers"]
        e_gwAgentRuns["Agent runs<br/>[Component: Python]"]
        e_gwArtifacts["Artifact harvest<br/>[Component: Python]"]
        e_gwTurnHandoff["Turn handoff and model credentials<br/>[Component: Python]"]
      end
    end
  end
  e_api -->|"Data-app container control [HTTP]"| e_appsRunner
  e_api -->|"Reads and writes app state through the repository factory [SQL]"| e_appState
  e_api -->|"Rate limits, caches, leases, notifications [in-process or Redis]"| e_coordination
  e_api -->|"Config overlay, uploads, clones, collection files and queued backend-switch…"| e_stateDisk
  e_appsRunner -->|"Creates, pauses, resumes and removes the container; relays stdin, the frame…"| e_sandbox
  e_appsRunner -->|"Creates it in the sandbox's network namespace for every sandbox start, waits…"| e_sandboxMetadataGuard
  e_sandboxMetadataGuard -->|"Blackholes the cloud metadata routes in its network namespace, then releases…"| e_sandbox
  e_appsRunner -->|"Reports data-app container lifecycle events for the audit log [HTTP]"| e_api
  e_sandbox -->|"Docker provider: Agnes API and MCP calls over the internal network; model…"| e_api
  e_sandbox -->|"Docker provider: the session directory and the user's workspace, bind-mounted…"| e_stateDisk
  e_sandbox -->|"Outbound connections when the docker provider runs in allowlist egress mode…"| e_egressProxy
  e_appsRunner -->|"Data-app config.json, live memory reserve and shared admission lock [File]"| e_stateDisk
  e_gwChatApi -->|"Starts sessions, sends turns, streams frames [in-process]"| e_gwChatManager
  e_gwChatApi -->|"Join tickets; replay and inbound streams [in-process or Redis]"| e_coordination
  e_gwChatApi -->|"chat_sessions, chat_messages and durable pending-turn receipts [SQL]"| e_appState
  e_gwChatApi -->|"Reads harvested session deliverables after the sandbox is gone [S3]"| e_objectStore
  e_gwChatApi -->|"Stores chat uploads; serves session files from the user's workspace [File]"| e_stateDisk
  e_gwChatApi -->|"Replays the gap since last_seq; forwards a kill to the owning replica…"| e_gwReplay
  e_gwChatApi -->|"Reads which replica owns a session [in-process]"| e_gwRouting
  e_gwChatApi -->|"Lists, previews and downloads session files from the engine sandbox [in-process]"| e_gwProvider
  e_gwAgentSessions -->|"create_session, turns and cancel [in-process]"| e_gwChatManager
  e_gwAgentSessions -->|"Per-session turn lease [in-process or Redis]"| e_coordination
  e_gwAgentSessions -->|"agent_runs, jobs, session artifacts, main conversations, topics and post…"| e_appState
  e_gwAgentSessions -->|"Opens and closes agent runs, dispatches durable agent jobs, runs one-shot…"| e_gwAgentRuns
  e_gwAgentSessions -->|"Downloads a session's harvested artifacts [S3]"| e_objectStore
  e_gwChatManager -->|"Claims, renews and releases chat:{id} [in-process]"| e_gwRouting
  e_gwChatManager -->|"Stamps a seq on every outbound frame [in-process]"| e_gwReplay
  e_gwChatManager -->|"Spawns, pauses, resumes and kills the session's sandbox [in-process]"| e_gwProvider
  e_gwChatManager -->|"Prepares the session workdir before spawn [in-process]"| e_gwWorkspace
  e_gwChatManager -->|"Harvests the files a turn produced [in-process]"| e_gwArtifacts
  e_gwChatManager -->|"Records agent turns; selects trusted worker roles, routes bound task updates…"| e_gwAgentRuns
  e_gwChatManager -->|"Publishes the turn record; reads broker-metered usage [in-process]"| e_gwTurnHandoff
  e_gwChatManager -->|"chat_sessions, chat_messages, pending-turn dispatch claims, participants…"| e_appState
  e_gwChatManager -->|"Per-user session status pub/sub, push presence for the person's open chat, and…"| e_coordination
  e_gwChatManager -->|"Auto-title, called directly and not through the broker [HTTPS]"| e_anthropic
  e_gwChatManager -->|"Auto-title when the chat provider is Vertex [HTTPS]"| e_vertex
  e_gwRouting -->|"Acquires, renews, reads and releases the chat:{id} lease [in-process or Redis]"| e_coordination
  e_gwReplay -->|"chat-out:{id} and chat-in:{id} streams [in-process or Redis]"| e_coordination
  e_gwProvider -->|"up, pause, resume, rm and stdin; NDJSON frame stream; file read and write…"| e_appsRunner
  e_gwProvider -->|"Bind-mounts the user's workspace; caches captured CLI wheel bytes for an exact…"| e_stateDisk
  e_gwWorkspace -->|"Per-user workspace and session directories [File]"| e_stateDisk
  e_gwChatManager -->|"Per-chat runtime generations and workspace snapshots (chat_runtime/) and…"| e_stateDisk
  e_gwWorkspace -->|"Agent rows for the spawn-time profile and scope [SQL]"| e_appState
  e_gwAgentRuns -->|"agent_runs, the agent_job_protocol outbox, execution profiles and permanent…"| e_appState
  e_gwAgentRuns -->|"Attaches headless and streaming sinks for one turn [in-process]"| e_gwChatManager
  e_gwAgentRuns -->|"Per-job pub/sub channel [in-process or Redis]"| e_coordination
  e_gwAgentRuns -->|"Harvests a one-shot run's outputs before the sandbox pauses [in-process]"| e_gwArtifacts
  e_gwArtifacts -->|"Reads output files from the sandbox [in-process]"| e_gwProvider
  e_gwArtifacts -->|"Uploads harvested files [S3]"| e_objectStore
  e_gwArtifacts -->|"agent_artifacts rows [SQL]"| e_appState
  e_gwTurnHandoff -->|"Workload-identity token exchange [HTTPS]"| e_anthropic
  e_gwTurnHandoff -->|"Google access tokens [HTTPS]"| e_vertex
  e_gwTurnHandoff -->|"Turn record and per-turn usage counters [in-process or Redis]"| e_coordination
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef container fill:#438dd5,stroke:#2e6295,color:#ffffff
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef ephemeral fill:#6a1b9a,stroke:#4a126b,color:#ffffff,stroke-dasharray:5 4
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_gwChatApi,e_gwAgentSessions,e_gwChatManager,e_gwRouting,e_gwReplay,e_gwProvider,e_gwWorkspace,e_gwAgentRuns,e_gwArtifacts,e_gwTurnHandoff component
  class e_api container
  class e_appState,e_stateDisk datastore
  class e_sandbox,e_sandboxMetadataGuard ephemeral
  class e_anthropic,e_vertex,e_objectStore external
  class e_appsRunner,e_egressProxy,e_coordination infra
```

## Components

### Web SPA › Runtime

Components of `spa` in the group Runtime.

```mermaid
flowchart LR
  e_caddy["Caddy<br/>[Container in Agnes: Caddy]"]
  e_spaWallet["Wallet pages<br/>[Component in Web SPA: React]"]
  e_spaAdminData["Admin pages for data, sources, agents and tokens<br/>[Component in Web SPA: React]"]
  e_spaAdminStore["Admin pages for the store and marketplaces<br/>[Component in Web SPA: React]"]
  e_spaCatalog["Catalog, connections and docs pages<br/>[Component in Web SPA: React]"]
  e_spaArtifacts["Artifacts pages<br/>[Component in Web SPA: React]"]
  e_spaImprovement["Improvement page<br/>[Component in Web SPA: React]"]
  e_spaWorkflows["Workflow pages<br/>[Component in Web SPA: React]"]
  e_spaPeople["People pages<br/>[Component in Web SPA: React]"]
  e_spaPersonal["Personal pages<br/>[Component in Web SPA: React]"]
  e_apiWeb["Web pages<br/>[Component in role: api: FastAPI, Jinja2]"]
  subgraph b2["Agnes"]
    subgraph b1["Web SPA"]
      subgraph b3["Runtime"]
        e_spaShell["SPA runtime and typed API client<br/>[Component: React, TanStack Router, openapi-fetch]"]
        e_spaPatterns["Page patterns<br/>[Component: React]"]
      end
    end
  end
  e_spaShell -->|"Bootstrap JSON (user, CSRF token, routes) and the hashed bundle [HTML + JSON]"| e_apiWeb
  e_spaShell -->|"Same-origin JSON REST with the session cookie and X-CSRF-Token [HTTPS]"| e_caddy
  e_spaWallet -->|"Page patterns [in-process]"| e_spaPatterns
  e_spaWorkflows -->|"Page patterns [in-process]"| e_spaPatterns
  e_spaAdminData -->|"Page patterns [in-process]"| e_spaPatterns
  e_spaAdminStore -->|"Page patterns [in-process]"| e_spaPatterns
  e_spaImprovement -->|"Page patterns [in-process]"| e_spaPatterns
  e_spaCatalog -->|"Page patterns [in-process]"| e_spaPatterns
  e_spaArtifacts -->|"Page patterns [in-process]"| e_spaPatterns
  e_spaPersonal -->|"Page patterns [in-process]"| e_spaPatterns
  e_spaPeople -->|"Page patterns [in-process]"| e_spaPatterns
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_spaShell,e_spaPatterns,e_spaWallet,e_spaAdminData,e_spaAdminStore,e_spaCatalog,e_spaArtifacts,e_spaImprovement,e_spaWorkflows,e_spaPeople,e_spaPersonal,e_apiWeb component
  class e_caddy infra
```

### Web SPA › Pages

Components of `spa` in the group Pages.

```mermaid
flowchart LR
  e_gravatar["Gravatar<br/>[Software System]"]
  e_spaPatterns["Page patterns<br/>[Component in Web SPA: React]"]
  e_apiIdentityApi["Users, groups and tokens API<br/>[Component in role: api: FastAPI]"]
  e_apiDirectory["Directory API<br/>[Component in role: api: FastAPI]"]
  e_apiPeople["People API<br/>[Component in role: api: FastAPI]"]
  e_apiCatalog["Catalog and table metadata API<br/>[Component in role: api: FastAPI, Arrow]"]
  e_apiManifest["Distribution and sync API<br/>[Component in role: api: FastAPI]"]
  e_apiSourceConnections["Source connections<br/>[Component in role: api: FastAPI]"]
  e_apiSemanticApi["Semantic layer API<br/>[Component in role: api: FastAPI]"]
  e_apiKnowledgeApi["Corporate memory and knowledge API<br/>[Component in role: api: FastAPI]"]
  e_apiMonitoring["Monitored indicators<br/>[Component in role: api: FastAPI, Python]"]
  e_apiAgentsApi["Agent profiles API<br/>[Component in role: api: FastAPI]"]
  e_apiMcpSources["MCP sources<br/>[Component in role: api: FastAPI, MCP]"]
  e_apiArtifactKnowledgeSpaces["Artifact knowledge spaces<br/>[Component in role: api: FastAPI, Python]"]
  e_apiArtifacts["Artifacts API<br/>[Component in role: api: FastAPI]"]
  e_apiWorkflows["Workflows API<br/>[Component in role: api: FastAPI]"]
  e_apiStackApi["Stack and library API<br/>[Component in role: api: FastAPI]"]
  e_apiMarketplaceApi["Marketplace and Store API<br/>[Component in role: api: FastAPI]"]
  e_apiDataApps["Hosted data apps<br/>[Component in role: api: FastAPI]"]
  e_apiDataAppViews["Agent access to data apps<br/>[Component in role: api: FastAPI]"]
  e_apiNavPins["Menu pins<br/>[Component in role: api: FastAPI]"]
  e_apiInstanceAdmin["Instance admin and operations<br/>[Component in role: api: FastAPI]"]
  e_apiVaultSecrets["Vault secret endpoints<br/>[Component in role: api: FastAPI]"]
  e_apiOnboarding["Onboarding and self-service API<br/>[Component in role: api: FastAPI]"]
  e_apiUsage["Usage and sessions admin API<br/>[Component in role: api: FastAPI]"]
  e_apiIssues["Issue reports and support mirror<br/>[Component in role: api: FastAPI]"]
  e_apiWalletApi["Agent wallet API<br/>[Component in role: api: FastAPI]"]
  e_gwChatApi["Chat API<br/>[Component in role: gateway: FastAPI, WebSocket]"]
  e_gwAgentSessions["Agent sessions API<br/>[Component in role: gateway: FastAPI, SSE]"]
  subgraph b2["Agnes"]
    subgraph b1["Web SPA"]
      subgraph b3["Pages"]
        e_spaWallet["Wallet pages<br/>[Component: React]"]
        e_spaAdminData["Admin pages for data, sources, agents and tokens<br/>[Component: React]"]
        e_spaAdminStore["Admin pages for the store and marketplaces<br/>[Component: React]"]
        e_spaCatalog["Catalog, connections and docs pages<br/>[Component: React]"]
        e_spaArtifacts["Artifacts pages<br/>[Component: React]"]
        e_spaImprovement["Improvement page<br/>[Component: React]"]
        e_spaWorkflows["Workflow pages<br/>[Component: React]"]
        e_spaPeople["People pages<br/>[Component: React]"]
        e_spaPersonal["Personal pages<br/>[Component: React]"]
      end
    end
  end
  e_spaPersonal -->|"Home's followed indicators, saved assessments and finding actions [HTTPS]"| e_apiMonitoring
  e_spaWallet -->|"/api/v1/wallet and /api/v1/wallet/finance [HTTPS]"| e_apiWalletApi
  e_spaWallet -->|"Page patterns [in-process]"| e_spaPatterns
  e_spaWorkflows -->|"Workflows, their versions, readiness, activation, consents, deputies and…"| e_apiWorkflows
  e_spaWorkflows -->|"Searches people to name as deputy or new owner [HTTPS]"| e_apiArtifacts
  e_spaWorkflows -->|"Page patterns [in-process]"| e_spaPatterns
  e_spaAdminData -->|"Registry, database state and jobs [HTTPS]"| e_apiInstanceAdmin
  e_spaAdminData -->|"Sync status and trigger [HTTPS]"| e_apiManifest
  e_spaAdminData -->|"Data packages [HTTPS]"| e_apiStackApi
  e_spaAdminData -->|"MCP sources and tool grants [HTTPS]"| e_apiMcpSources
  e_spaAdminData -->|"Datasource credentials [HTTPS]"| e_apiVaultSecrets
  e_spaAdminData -->|"Tokens and groups [HTTPS]"| e_apiIdentityApi
  e_spaAdminData -->|"Live tail of a chat session [WebSocket]"| e_apiUsage
  e_spaAdminData -->|"Page patterns [in-process]"| e_spaPatterns
  e_spaAdminData -->|"Agent inventory, token revocation and deletion [HTTPS]"| e_apiAgentsApi
  e_spaAdminData -->|"Semantic sources [HTTPS]"| e_apiSemanticApi
  e_spaAdminData -->|"Artifacts overview, turning off a public link, retrying failed previews [HTTPS]"| e_apiArtifacts
  e_spaAdminStore -->|"Store moderation, marketplaces and contributed skills [HTTPS]"| e_apiMarketplaceApi
  e_spaAdminStore -->|"Studio domains, authoring suggestions and digests [HTTPS]"| e_apiKnowledgeApi
  e_spaAdminStore -->|"Share requests and grants [HTTPS]"| e_apiIdentityApi
  e_spaAdminStore -->|"Page patterns [in-process]"| e_spaPatterns
  e_spaImprovement -->|"Proposals, decisions, retargeting, checks, items, item usage, memory domains…"| e_apiKnowledgeApi
  e_spaImprovement -->|"Semantic annotations [HTTPS]"| e_apiSemanticApi
  e_spaImprovement -->|"Page patterns [in-process]"| e_spaPatterns
  e_spaCatalog -->|"Catalog tables and samples [HTTPS]"| e_apiCatalog
  e_spaCatalog -->|"Data packages, subscriptions and recipes [HTTPS]"| e_apiStackApi
  e_spaCatalog -->|"Semantic models [HTTPS]"| e_apiSemanticApi
  e_spaCatalog -->|"MCP sources and passthrough [HTTPS]"| e_apiMcpSources
  e_spaCatalog -->|"Personal source credentials [HTTPS]"| e_apiSourceConnections
  e_spaCatalog -->|"MCP connect, personal connections and documentation [HTTPS]"| e_apiOnboarding
  e_spaCatalog -->|"Hosted data apps [HTTPS]"| e_apiDataApps
  e_spaCatalog -->|"Agent access section, and the Ask bar that reads an app through its views…"| e_apiDataAppViews
  e_spaCatalog -->|"Menu pins [HTTPS]"| e_apiNavPins
  e_spaCatalog -->|"Page patterns [in-process]"| e_spaPatterns
  e_spaCatalog -->|"Advanced setup guide [HTTPS]"| e_apiInstanceAdmin
  e_spaArtifacts -->|"Artifacts, design systems and content systems [HTTPS]"| e_apiArtifacts
  e_spaArtifacts -->|"Page reading, editing and history, plus independently shared Space membership…"| e_apiArtifactKnowledgeSpaces
  e_spaArtifacts -->|"Deck preview pane reads a session's deck file [HTTPS]"| e_gwChatApi
  e_spaArtifacts -->|"Page patterns [in-process]"| e_spaPatterns
  e_spaArtifacts -->|"Sharing [HTTPS]"| e_apiStackApi
  e_spaPersonal -->|"Agent memories, schedules and the agent panel read model [HTTPS]"| e_apiAgentsApi
  e_spaPersonal -->|"Issue reports [HTTPS]"| e_apiIssues
  e_spaPersonal -->|"Personal artifact agent status, settings, digests and missed-change reports…"| e_apiArtifacts
  e_spaPersonal -->|"Notification inbox [HTTPS]"| e_apiOnboarding
  e_spaPersonal -->|"Page patterns [in-process]"| e_spaPatterns
  e_spaPersonal -->|"Schedule overview, agent runs and run attention [HTTPS]"| e_gwAgentSessions
  e_spaAdminData -->|"Avatar images of the people listed in a share request, on the admin People and…"| e_gravatar
  e_spaPeople -->|"People search, the unit tree, Reporting Lines a branch at a time, the caller's…"| e_apiPeople
  e_spaPeople -->|"A person's and a Unit's page [HTTPS]"| e_apiDirectory
  e_spaPeople -->|"Page patterns [in-process]"| e_spaPatterns
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  class e_spaPatterns,e_spaWallet,e_spaAdminData,e_spaAdminStore,e_spaCatalog,e_spaArtifacts,e_spaImprovement,e_spaWorkflows,e_spaPeople,e_spaPersonal,e_apiIdentityApi,e_apiDirectory,e_apiPeople,e_apiCatalog,e_apiManifest,e_apiSourceConnections,e_apiSemanticApi,e_apiKnowledgeApi,e_apiMonitoring,e_apiAgentsApi,e_apiMcpSources,e_apiArtifactKnowledgeSpaces,e_apiArtifacts,e_apiWorkflows,e_apiStackApi,e_apiMarketplaceApi,e_apiDataApps,e_apiDataAppViews,e_apiNavPins,e_apiInstanceAdmin,e_apiVaultSecrets,e_apiOnboarding,e_apiUsage,e_apiIssues,e_apiWalletApi,e_gwChatApi,e_gwAgentSessions component
  class e_gravatar external
```

### role: api › Platform

Components of `api` in the group Platform.

```mermaid
flowchart LR
  e_apiPatResolver["Caller resolution<br/>[Component in role: api: Python]"]
  e_apiAccess["Access gates<br/>[Component in role: api: Python]"]
  e_apiIdentityApi["Users, groups and tokens API<br/>[Component in role: api: FastAPI]"]
  e_apiDirectory["Directory API<br/>[Component in role: api: FastAPI]"]
  e_apiPeople["People API<br/>[Component in role: api: FastAPI]"]
  e_apiRepositories["App-state repositories<br/>[Component in role: api: Python, SQLAlchemy, DuckDB]"]
  e_apiAppStateSchema["App-state schema models<br/>[Component in role: api: Python, SQLAlchemy]"]
  e_apiDuckdbSessions["DuckDB and DuckLake sessions<br/>[Component in role: api: Python, DuckDB]"]
  e_apiSourceAccess["BigQuery enforcement modes<br/>[Component in role: api: Python]"]
  e_apiSourceConnections["Source connections<br/>[Component in role: api: FastAPI]"]
  e_apiSemanticApi["Semantic layer API<br/>[Component in role: api: FastAPI]"]
  e_apiSemanticEngine["Semantic layer engine<br/>[Component in role: api: Python]"]
  e_apiSharepointAccess["SharePoint read scope<br/>[Component in role: api: Python]"]
  e_apiAgentsApi["Agent profiles API<br/>[Component in role: api: FastAPI]"]
  e_apiBroker["Secret broker<br/>[Component in role: api: FastAPI]"]
  e_apiMcp["MCP server<br/>[Component in role: api: Python, MCP]"]
  e_apiMcpSources["MCP sources<br/>[Component in role: api: FastAPI, MCP]"]
  e_apiMcpConnector["Universal MCP connector<br/>[Component in role: api: Python, MCP]"]
  e_apiArtifactsReader["Artifacts reader host<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactsPreparedNumbers["Prepared numbers<br/>[Component in role: api: Python]"]
  e_apiArtifactsBlobStore["Artifacts blob store<br/>[Component in role: api: Python, S3]"]
  e_apiMarketplaceApi["Marketplace and Store API<br/>[Component in role: api: FastAPI]"]
  e_apiDataApps["Hosted data apps<br/>[Component in role: api: FastAPI]"]
  e_apiVaultSecrets["Vault secret endpoints<br/>[Component in role: api: FastAPI]"]
  e_apiSessionTelemetry["Session telemetry and search<br/>[Component in role: api: Python]"]
  e_apiLlmObservability["LLM observability and cost<br/>[Component in role: api: Python]"]
  e_apiProductEvents["Product events<br/>[Component in role: api: Python]"]
  e_apiOpsExport["Ops export admin and provisioning<br/>[Component in role: api: Python]"]
  e_apiIssues["Issue reports and support mirror<br/>[Component in role: api: FastAPI]"]
  e_apiPushDevices["Push devices and notification queue<br/>[Component in role: api: FastAPI]"]
  e_apiNotify["Notifications and operator mirrors<br/>[Component in role: api: Python]"]
  e_apiWalletApi["Agent wallet API<br/>[Component in role: api: FastAPI]"]
  e_apiWeb["Web pages<br/>[Component in role: api: FastAPI, Jinja2]"]
  e_gwChatManager["ChatManager<br/>[Component in role: gateway: Python]"]
  e_wkRuntime["Job runtime<br/>[Component in role: worker: Python]"]
  e_wkProductEventsJobs["Product-event jobs<br/>[Component in role: worker: Python]"]
  e_wkInstanceMirror["Instance mirror job<br/>[Component in role: worker: Python, HTTPS]"]
  e_wkOpsExport["Ops export job<br/>[Component in role: worker: Python]"]
  e_wkKeboola["Keboola connector<br/>[Component in role: worker: Python, DuckDB Keboola extension]"]
  e_wkDatabricks["Databricks connector<br/>[Component in role: worker: Python, Statement Execution API]"]
  e_wkSnowflake["Snowflake connector<br/>[Component in role: worker: Python, DuckDB Snowflake extension]"]
  e_wkOrchestrator["SyncOrchestrator<br/>[Component in role: worker: Python, DuckDB]"]
  e_wkExtractContract["Extract contract and remote-attach gate<br/>[Component in role: worker: Python, DuckDB]"]
  e_wkMirror["Object store and distribution mirror<br/>[Component in role: worker: Python, S3]"]
  e_wkAnonymize["Anonymization<br/>[Component in role: worker: Python]"]
  e_wkLlmClient["LLM extraction client<br/>[Component in role: worker: Python]"]
  e_wkMarketplaceSync["Marketplace sync<br/>[Component in role: worker: Python, git]"]
  e_httpErrorWorker["HTTP error JSON worker<br/>[Container in Agnes: Python, AnyIO]"]
  e_coordination["Coordination backend<br/>[Container in Agnes: in-process #124; Redis]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_analytics[("Analytics plane<br/>[Container in Agnes: DuckDB #124; DuckLake]")]
  e_stateDisk[("Instance data disk<br/>[Container in Agnes: Filesystem]")]
  subgraph b2["Agnes"]
    subgraph b1["role: api"]
      subgraph b3["Platform"]
        e_apiAppFactory["App factory and process roles<br/>[Component: Python, FastAPI]"]
        e_apiConfig["Runtime configuration, switches and secrets<br/>[Component: Python]"]
        e_apiMiddleware["HTTP middleware<br/>[Component: Python, Starlette]"]
        e_apiTelemetry["Metrics, logging and debug panels<br/>[Component: Python, Prometheus]"]
        e_apiEgressSafety["Egress allowlists and outbound safety<br/>[Component: Python]"]
        e_apiAudit["Audit log<br/>[Component: Python]"]
      end
    end
  end
  e_apiAppFactory -->|"Registers the middleware stack [in-process]"| e_apiMiddleware
  e_apiAppFactory -->|"Mounts static files, the SPA shell and every REST router [in-process]"| e_apiWeb
  e_apiAppFactory -->|"Resolves the role and loads instance.yaml at boot [in-process]"| e_apiConfig
  e_apiAppFactory -->|"Starts the worker loop when the worker role is enabled [in-process]"| e_wkRuntime
  e_apiAppFactory -->|"Constructs ChatManager when the gateway role is enabled [in-process]"| e_gwChatManager
  e_apiAppFactory -->|"Configures OTLP trace export [in-process]"| e_apiLlmObservability
  e_apiAppFactory -->|"Polls process_restart_requests and signals the addressed process [SQL]"| e_appState
  e_apiAppFactory -->|"Warms the DuckLake reader on api and gateway roles [DuckDB]"| e_analytics
  e_apiAppFactory -->|"Rebuilds master views before serving when AGNES_REBUILD_ON_BOOT is set and the…"| e_wkOrchestrator
  e_apiAppFactory -->|"Upgrades the Postgres schema to head and takes the seed lease at boot…"| e_apiAppStateSchema
  e_apiAppFactory -->|"Sets up JSON logging, HTTP metrics, the /metrics route and dev debug panels…"| e_apiTelemetry
  e_apiAppFactory -->|"slack-socket-mode leader lease; restarts Socket Mode on slack-secrets-changed…"| e_coordination
  e_apiConfig -->|"Reads instance.yaml and its overlay; writes the .env overlay [File]"| e_stateDisk
  e_apiConfig -->|"Fernet-encrypted system_secrets rows; first-boot seed of source_connections…"| e_appState
  e_apiConfig -->|"Announces a rotated secret so other replicas re-read it [in-process or Redis]"| e_coordination
  e_apiConfig -->|"Applies pinned credential endpoints and the config-secret allowlist on load…"| e_apiEgressSafety
  e_apiMiddleware -->|"Refuses every non-read under view-as [in-process]"| e_apiAccess
  e_apiMiddleware -->|"Verifies the admin-gate-closed claim [in-process]"| e_apiPatResolver
  e_apiMiddleware -->|"Rewrites #lt;slug#gt;.#lt;subdomain#gt; to /apps/#lt;slug#gt; [in-process]"| e_apiDataApps
  e_apiMiddleware -->|"Opens a per-request enforcement snapshot [in-process]"| e_apiSourceAccess
  e_apiMiddleware -->|"Writes the route's declared audit action when the handler wrote none [SQL]"| e_appState
  e_apiMiddleware -->|"Request audit context, declared route posture and fallback writes [in-process]"| e_apiAudit
  e_apiMiddleware -->|"Sends error JSON above 1 MiB with the request ID for annotation [stdio]"| e_httpErrorWorker
  e_apiTelemetry -->|"OTLP export setup per entry point [in-process]"| e_apiLlmObservability
  e_apiTelemetry -->|"Queued-job gauge [SQL]"| e_appState
  e_apiTelemetry -->|"Coordination health collector [in-process or Redis]"| e_coordination
  e_apiEgressSafety -->|"Falls back to the datasource-credentials vault for a remote-attach token…"| e_apiConfig
  e_apiAudit -->|"audit_log rows [in-process]"| e_apiRepositories
  e_apiAudit -->|"Retention purges session transcripts [in-process]"| e_apiSessionTelemetry
  e_apiIdentityApi -->|"SSO client secret, Okta key and Entra client secret [in-process]"| e_apiConfig
  e_apiRepositories -->|"Encrypts vault, SSO, source-credential and OAuth-token columns [in-process]"| e_apiConfig
  e_apiDuckdbSessions -->|"Extension, credential-host and token allowlists on re-attach and startup…"| e_apiEgressSafety
  e_apiSourceAccess -->|"Refresh failures and credential rejections [in-process]"| e_apiAudit
  e_apiSourceConnections -->|"Vault-encrypted connection and user credentials [in-process]"| e_apiConfig
  e_apiSemanticApi -->|"Stores or removes a git source's access token in the vault [in-process]"| e_apiConfig
  e_apiSemanticEngine -->|"Git host, scheme and token allowlists [in-process]"| e_apiEgressSafety
  e_apiSemanticEngine -->|"A source's vault-stored access token, read on each clone while its switch is…"| e_apiConfig
  e_apiAgentsApi -->|"Agent credentials and encrypted trigger secrets [in-process]"| e_apiConfig
  e_apiBroker -->|"Replays agnes API and MCP calls in-process under a minted session token [ASGI]"| e_apiAppFactory
  e_apiBroker -->|"Commits model selections before routed attempts and bounded response…"| e_apiAudit
  e_apiMcp -->|"Foundation tools call the REST API over loopback with the caller's bearer [HTTP]"| e_apiAppFactory
  e_apiMcp -->|"Checks external skill version approval on every catalog and file request…"| e_apiConfig
  e_apiMcpSources -->|"Per-user source secrets and OAuth tokens [in-process]"| e_apiConfig
  e_apiMcpConnector -->|"SSRF-safe client for OAuth discovery, registration and token exchange…"| e_apiEgressSafety
  e_apiArtifactsReader -->|"push.apns team id and topic for the app association file [in-process]"| e_apiConfig
  e_apiArtifactsBlobStore -->|"Backend settings and vault-held credentials [in-process]"| e_apiConfig
  e_apiMarketplaceApi -->|"Persists a marketplace's git token to the vault overlay [in-process]"| e_apiConfig
  e_apiDataApps -->|"App secrets [in-process]"| e_apiConfig
  e_apiVaultSecrets -->|"Fernet-encrypted system_secrets [in-process]"| e_apiConfig
  e_apiProductEvents -->|"The switch, the settings and the receiver's vault secrets [in-process]"| e_apiConfig
  e_apiOpsExport -->|"Writes the ops_export overlay section; reads the switch and settings…"| e_apiConfig
  e_apiIssues -->|"Support intake and push secrets [in-process]"| e_apiConfig
  e_apiPushDevices -->|"push.apns settings and the push_notifications switch [in-process]"| e_apiConfig
  e_apiNotify -->|"Support intake URL, secret and cutover settings [in-process]"| e_apiConfig
  e_apiWalletApi -->|"Wallet signing key and RPC URL [in-process]"| e_apiConfig
  e_apiSharepointAccess -->|"Reads sharepoint.read_model on every call [in-process]"| e_apiConfig
  e_apiDirectory -->|"The directory switch [in-process]"| e_apiConfig
  e_apiPeople -->|"The people switch, people.hidden_groups, people.unlisted_groups…"| e_apiConfig
  e_apiArtifactsPreparedNumbers -->|"The switch, the morning window and the vault key that wraps each data key…"| e_apiConfig
  e_gwChatManager -->|"Chat start-latency histograms [in-process]"| e_apiTelemetry
  e_wkRuntime -->|"Claim, failure, duration and running-job metrics [in-process]"| e_apiTelemetry
  e_wkProductEventsJobs -->|"The switch, the settings and the receiver's vault secrets [in-process]"| e_apiConfig
  e_wkInstanceMirror -->|"The source address, interval and kinds; the source token in the vault…"| e_apiConfig
  e_wkOpsExport -->|"The switch, the settings and the Storage token in the vault [in-process]"| e_apiConfig
  e_wkOpsExport -->|"Pinned public address and no redirects on every Storage request [in-process]"| e_apiEgressSafety
  e_wkKeboola -->|"Endpoint pin in the Storage API clients; config-secret allowlist [in-process]"| e_apiEgressSafety
  e_wkDatabricks -->|"Host allowlist check before a token is sent [in-process]"| e_apiEgressSafety
  e_wkSnowflake -->|"Host allowlist check before the secret is created [in-process]"| e_apiEgressSafety
  e_wkOrchestrator -->|"Extension, token and attach-host allowlists [in-process]"| e_apiEgressSafety
  e_wkExtractContract -->|"Pins and normalizes connection endpoints [in-process]"| e_apiEgressSafety
  e_wkMirror -->|"Distribution bucket and signed-URL mode [in-process]"| e_apiConfig
  e_wkAnonymize -->|"Detector host and key allowlists [in-process]"| e_apiEgressSafety
  e_wkAnonymize -->|"Audit row when the key is provisioned [in-process]"| e_apiAudit
  e_wkLlmClient -->|"Base-URL host allowlist [in-process]"| e_apiEgressSafety
  e_wkMarketplaceSync -->|"Fetches external marketplace assets through the SSRF-safe client [in-process]"| e_apiEgressSafety
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef ephemeral fill:#6a1b9a,stroke:#4a126b,color:#ffffff,stroke-dasharray:5 4
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_apiAppFactory,e_apiConfig,e_apiMiddleware,e_apiTelemetry,e_apiEgressSafety,e_apiAudit,e_apiPatResolver,e_apiAccess,e_apiIdentityApi,e_apiDirectory,e_apiPeople,e_apiRepositories,e_apiAppStateSchema,e_apiDuckdbSessions,e_apiSourceAccess,e_apiSourceConnections,e_apiSemanticApi,e_apiSemanticEngine,e_apiSharepointAccess,e_apiAgentsApi,e_apiBroker,e_apiMcp,e_apiMcpSources,e_apiMcpConnector,e_apiArtifactsReader,e_apiArtifactsPreparedNumbers,e_apiArtifactsBlobStore,e_apiMarketplaceApi,e_apiDataApps,e_apiVaultSecrets,e_apiSessionTelemetry,e_apiLlmObservability,e_apiProductEvents,e_apiOpsExport,e_apiIssues,e_apiPushDevices,e_apiNotify,e_apiWalletApi,e_apiWeb,e_gwChatManager,e_wkRuntime,e_wkProductEventsJobs,e_wkInstanceMirror,e_wkOpsExport,e_wkKeboola,e_wkDatabricks,e_wkSnowflake,e_wkOrchestrator,e_wkExtractContract,e_wkMirror,e_wkAnonymize,e_wkLlmClient,e_wkMarketplaceSync component
  class e_appState,e_analytics,e_stateDisk datastore
  class e_httpErrorWorker ephemeral
  class e_coordination infra
```

### role: api › Identity and access

Components of `api` in the group Identity and access.

```mermaid
flowchart LR
  e_keboola["Keboola<br/>[Software System]"]
  e_entra["Microsoft Entra ID<br/>[Software System]"]
  e_googleWorkspace["Google Workspace<br/>[Software System]"]
  e_oidcIdp["OIDC identity provider<br/>[Software System]"]
  e_smtpRelay["SMTP relay<br/>[Software System]"]
  e_spaAdminData["Admin pages for data, sources, agents and tokens<br/>[Component in Web SPA: React]"]
  e_spaAdminStore["Admin pages for the store and marketplaces<br/>[Component in Web SPA: React]"]
  e_apiConfig["Runtime configuration, switches and secrets<br/>[Component in role: api: Python]"]
  e_apiMiddleware["HTTP middleware<br/>[Component in role: api: Python, Starlette]"]
  e_apiPeople["People API<br/>[Component in role: api: FastAPI]"]
  e_apiRepositories["App-state repositories<br/>[Component in role: api: Python, SQLAlchemy, DuckDB]"]
  e_apiQuery["Query API<br/>[Component in role: api: FastAPI, DuckDB]"]
  e_apiSqlGate["SQL gate<br/>[Component in role: api: Python]"]
  e_apiPolicies["Table access policies<br/>[Component in role: api: Python, DuckDB]"]
  e_apiSharepointAccess["SharePoint read scope<br/>[Component in role: api: Python]"]
  e_apiKnowledgeRepository["Personal Knowledge Repository API<br/>[Component in role: api: FastAPI]"]
  e_apiAgentAuthority["Agent authority and runs<br/>[Component in role: api: Python]"]
  e_apiMcp["MCP server<br/>[Component in role: api: Python, MCP]"]
  e_apiArtifactKnowledgeSpaces["Artifact knowledge spaces<br/>[Component in role: api: FastAPI, Python]"]
  e_apiArtifacts["Artifacts API<br/>[Component in role: api: FastAPI]"]
  e_apiWorkflows["Workflows API<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactsReader["Artifacts reader host<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactsLiveData["Artifacts live data<br/>[Component in role: api: Python, DuckDB]"]
  e_apiContentSystems["Content systems<br/>[Component in role: api: Python]"]
  e_apiLibraryModels["Library read models<br/>[Component in role: api: Python]"]
  e_apiMarketplaceServer["Aggregated marketplace server<br/>[Component in role: api: FastAPI, git]"]
  e_apiSessionTelemetry["Session telemetry and search<br/>[Component in role: api: Python]"]
  e_apiProductEvents["Product events<br/>[Component in role: api: Python]"]
  e_apiWeb["Web pages<br/>[Component in role: api: FastAPI, Jinja2]"]
  e_gwChatApi["Chat API<br/>[Component in role: gateway: FastAPI, WebSocket]"]
  e_gwChatChannels["Chat Channels<br/>[Component in role: gateway: FastAPI, Python]"]
  e_gwGrounding["Answer grounding and suggestions<br/>[Component in role: gateway: Python]"]
  e_wkRuntime["Job runtime<br/>[Component in role: worker: Python]"]
  e_wkCrawler["SharePoint crawler<br/>[Component in role: worker: Python, Microsoft Graph]"]
  e_coordination["Coordination backend<br/>[Container in Agnes: in-process #124; Redis]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_cliAuth["Sign-in and tokens<br/>[Component in agnes CLI: Python]"]
  e_cliSharedContracts["CLI and server shared contracts<br/>[Component in agnes CLI: Python]"]
  e_cliClients["User scope and agent-client adapters<br/>[Component in agnes CLI: Python]"]
  e_cliAdminData["Admin commands for data, access and the instance<br/>[Component in agnes CLI: Python]"]
  subgraph b2["Agnes"]
    subgraph b1["role: api"]
      subgraph b3["Identity and access"]
        e_apiAuthProviders["Sign-in providers<br/>[Component: Python, OIDC]"]
        e_apiGroupSync["Identity-provider group sync<br/>[Component: Python]"]
        e_apiDirectorySync["Directory sync<br/>[Component: Python]"]
        e_apiPatResolver["Caller resolution<br/>[Component: Python]"]
        e_apiAccess["Access gates<br/>[Component: Python]"]
        e_apiGrants["Grant resolution<br/>[Component: Python]"]
        e_apiIdentityApi["Users, groups and tokens API<br/>[Component: FastAPI]"]
      end
    end
  end
  e_apiMiddleware -->|"Refuses every non-read under view-as [in-process]"| e_apiAccess
  e_apiMiddleware -->|"Verifies the admin-gate-closed claim [in-process]"| e_apiPatResolver
  e_apiAuthProviders -->|"OIDC sign-in; per-user data OAuth [OIDC]"| e_googleWorkspace
  e_apiAuthProviders -->|"Single-tenant OIDC [OIDC]"| e_entra
  e_apiAuthProviders -->|"Runtime SSO presets [OIDC]"| e_oidcIdp
  e_apiAuthProviders -->|"OAuth sign-in, token verification and project provisioning [HTTPS]"| e_keboola
  e_apiAuthProviders -->|"Magic-link, invite and password-reset mail [SMTP]"| e_smtpRelay
  e_apiAuthProviders -->|"Applies identity-provider groups on the sign-in callback [in-process]"| e_apiGroupSync
  e_apiAuthProviders -->|"Users and Everyone membership, OAuth clients, login audit rows [SQL]"| e_appState
  e_apiAuthProviders -->|"Auth rate-limit buckets [in-process or Redis]"| e_coordination
  e_apiAuthProviders -->|"Mints the session JWT and signs connect state [in-process]"| e_apiPatResolver
  e_apiAuthProviders -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiAuthProviders -->|"An Entra sign-in with a missing or stale Membership Snapshot marks it due now…"| e_wkRuntime
  e_apiGroupSync -->|"Directory groups.list [HTTPS]"| e_googleWorkspace
  e_apiGroupSync -->|"transitiveMemberOf with the sign-in token or app-only client credentials…"| e_entra
  e_apiGroupSync -->|"Okta users and groups [HTTPS]"| e_oidcIdp
  e_apiGroupSync -->|"Source-owned groups, memberships and sync snapshots [SQL]"| e_appState
  e_apiGroupSync -->|"Hands each refreshed person's profile to the one-person write [in-process]"| e_apiDirectorySync
  e_apiDirectorySync -->|"Users delta and the user with its manager [Microsoft Graph]"| e_entra
  e_apiDirectorySync -->|"Okta users and mirrored group members [HTTPS]"| e_oidcIdp
  e_apiDirectorySync -->|"Directory users.list and users.get [HTTPS]"| e_googleWorkspace
  e_apiDirectorySync -->|"directory_sync_rows, directory_people, user_org_attributes and org_sources [SQL]"| e_appState
  e_apiPatResolver -->|"Builds the AgentPrincipal intersection per request [in-process]"| e_apiAgentAuthority
  e_apiPatResolver -->|"Owner and viewer intersection for data-app viewers [in-process]"| e_apiGrants
  e_apiPatResolver -->|"Schedules a group resync when stale [in-process]"| e_apiGroupSync
  e_apiPatResolver -->|"Raises the 401 literals the CLI matches [in-process]"| e_cliSharedContracts
  e_apiPatResolver -->|"Verifies an X-StorageApi-Token [HTTPS]"| e_keboola
  e_apiPatResolver -->|"Token hashes, users, session participants and agents [SQL]"| e_appState
  e_apiAccess -->|"Resolves the caller [in-process]"| e_apiPatResolver
  e_apiAccess -->|"Self-heals a denial with a group resync [in-process]"| e_apiGroupSync
  e_apiAccess -->|"user_groups, memberships and resource_grants [SQL]"| e_appState
  e_apiGrants -->|"Admin, principal-session, collection and data-app-owner checks [in-process]"| e_apiAccess
  e_apiGrants -->|"Stack-gates every non-admin table check through the caller's data packages…"| e_apiLibraryModels
  e_apiGrants -->|"resource_grants, groups and memberships [in-process]"| e_apiRepositories
  e_apiIdentityApi -->|"Admin and resource gates [in-process]"| e_apiAccess
  e_apiIdentityApi -->|"SSO client secret, Okta key and Entra client secret [in-process]"| e_apiConfig
  e_apiIdentityApi -->|"Validates SSO discovery and tests the Okta client [HTTPS]"| e_oidcIdp
  e_apiIdentityApi -->|"Tests the Entra group source client [Microsoft Graph]"| e_entra
  e_apiIdentityApi -->|"Users, groups, members, grants and tokens [SQL]"| e_appState
  e_apiIdentityApi -->|"Purges a deleted user's sessions, usage rows and transcripts [in-process]"| e_apiSessionTelemetry
  e_apiIdentityApi -->|"Stops a deleted user's live chat sessions before the purge [in-process]"| e_gwChatApi
  e_apiIdentityApi -->|"Sends invite setup and password-reset mail [in-process]"| e_apiAuthProviders
  e_apiIdentityApi -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiQuery -->|"Accessible tables and per-table access checks [in-process]"| e_apiGrants
  e_apiSqlGate -->|"Shared refusal message for a table outside the stack [in-process]"| e_apiGrants
  e_apiPolicies -->|"Resolves the caller principal and grants [in-process]"| e_apiAccess
  e_apiAgentAuthority -->|"Each granter's current grants and admin status [in-process]"| e_apiAccess
  e_apiMcp -->|"OAuth 2.1 access tokens [in-process]"| e_apiAuthProviders
  e_apiMcp -->|"PAT authentication [in-process]"| e_apiPatResolver
  e_apiArtifactKnowledgeSpaces -->|"Current parent permissions, independent member access and human-owner…"| e_apiAccess
  e_apiWorkflows -->|"Artifact level checks: Reader to show, Editor to save a version [in-process]"| e_apiAccess
  e_apiArtifacts -->|"Owner and admin checks under the Reader, Commenter and Editor role model…"| e_apiAccess
  e_apiArtifactsReader -->|"Resolves the PAT a CLI or agent reader presents; checks PAT expiry and session…"| e_apiPatResolver
  e_apiArtifactsLiveData -->|"Re-checks the viewer's table access on every serve [in-process]"| e_apiGrants
  e_apiContentSystems -->|"Checks a Store content system is visible to the viewer [in-process]"| e_apiAccess
  e_apiLibraryModels -->|"Classifies the caller and checks grants [in-process]"| e_apiAccess
  e_apiLibraryModels -->|"Table RBAC [in-process]"| e_apiGrants
  e_apiMarketplaceServer -->|"PAT from HTTP Basic [in-process]"| e_apiPatResolver
  e_apiWeb -->|"Resolves the cookie session [in-process]"| e_apiPatResolver
  e_apiWeb -->|"Page gating [in-process]"| e_apiAccess
  e_apiSharepointAccess -->|"Takes the human caller and the admin bypass from the authenticated request…"| e_apiPatResolver
  e_apiIdentityApi -->|"Deleting a user erases their repository [in-process]"| e_apiKnowledgeRepository
  e_apiPeople -->|"Which agents, metric tables and decision domains the caller can reach…"| e_apiGrants
  e_apiIdentityApi -->|"Administers per-table writer allowances under the policy-write lock [in-process]"| e_apiPolicies
  e_gwChatChannels -->|"Chat access and the package-aware reach of every member [in-process]"| e_apiAccess
  e_gwGrounding -->|"Checks RBAC before linking a document [in-process]"| e_apiAccess
  e_gwGrounding -->|"Accessible tables for the data overview [in-process]"| e_apiGrants
  e_wkCrawler -->|"One naming rule for mirrored Entra groups [in-process]"| e_apiGrants
  e_cliAuth -->|"Personal access tokens under /auth/tokens [HTTPS]"| e_apiIdentityApi
  e_cliAuth -->|"Password login and group refresh [HTTPS]"| e_apiAuthProviders
  e_cliClients -->|"Mints the telemetry token [HTTPS]"| e_apiIdentityApi
  e_cliAdminData -->|"Groups, grants, users, SSO and service accounts [HTTPS]"| e_apiIdentityApi
  e_cliAdminData -->|"First-run admin bootstrap [HTTPS]"| e_apiAuthProviders
  e_spaAdminData -->|"Tokens and groups [HTTPS]"| e_apiIdentityApi
  e_spaAdminStore -->|"Share requests and grants [HTTPS]"| e_apiIdentityApi
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_spaAdminData,e_spaAdminStore,e_apiConfig,e_apiMiddleware,e_apiAuthProviders,e_apiGroupSync,e_apiDirectorySync,e_apiPatResolver,e_apiAccess,e_apiGrants,e_apiIdentityApi,e_apiPeople,e_apiRepositories,e_apiQuery,e_apiSqlGate,e_apiPolicies,e_apiSharepointAccess,e_apiKnowledgeRepository,e_apiAgentAuthority,e_apiMcp,e_apiArtifactKnowledgeSpaces,e_apiArtifacts,e_apiWorkflows,e_apiArtifactsReader,e_apiArtifactsLiveData,e_apiContentSystems,e_apiLibraryModels,e_apiMarketplaceServer,e_apiSessionTelemetry,e_apiProductEvents,e_apiWeb,e_gwChatApi,e_gwChatChannels,e_gwGrounding,e_wkRuntime,e_wkCrawler,e_cliAuth,e_cliSharedContracts,e_cliClients,e_cliAdminData component
  class e_appState datastore
  class e_keboola,e_entra,e_googleWorkspace,e_oidcIdp,e_smtpRelay external
  class e_coordination infra
```

### role: api › Directory and People

Components of `api` in the group Directory and People.

```mermaid
flowchart LR
  e_spaPeople["People pages<br/>[Component in Web SPA: React]"]
  e_apiConfig["Runtime configuration, switches and secrets<br/>[Component in role: api: Python]"]
  e_apiGrants["Grant resolution<br/>[Component in role: api: Python]"]
  e_apiAgentsApi["Agent profiles API<br/>[Component in role: api: FastAPI]"]
  e_apiMcp["MCP server<br/>[Component in role: api: Python, MCP]"]
  e_apiOnboarding["Onboarding and self-service API<br/>[Component in role: api: FastAPI]"]
  e_apiNotify["Notifications and operator mirrors<br/>[Component in role: api: Python]"]
  e_apiWeb["Web pages<br/>[Component in role: api: FastAPI, Jinja2]"]
  e_wkRuntime["Job runtime<br/>[Component in role: worker: Python]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_cliKnowledge["Knowledge, semantics and sources commands<br/>[Component in agnes CLI: Python]"]
  e_cliAdminData["Admin commands for data, access and the instance<br/>[Component in agnes CLI: Python]"]
  subgraph b2["Agnes"]
    subgraph b1["role: api"]
      subgraph b3["Directory and People"]
        e_apiDirectory["Directory API<br/>[Component: FastAPI]"]
        e_apiPeople["People API<br/>[Component: FastAPI]"]
      end
    end
  end
  e_apiDirectory -->|"org_sources, directory_source_rows, directory_imports, directory_admin_edits…"| e_appState
  e_apiDirectory -->|"The directory switch [in-process]"| e_apiConfig
  e_apiDirectory -->|"While the people switch is on, enriches a person with their Job Description…"| e_apiPeople
  e_apiPeople -->|"Where people sit, their managers and Units, and whether a Unit path exists; an…"| e_apiDirectory
  e_apiPeople -->|"job_descriptions, help_records, directory_corrections, agent_units…"| e_appState
  e_apiPeople -->|"The people switch, people.hidden_groups, people.unlisted_groups…"| e_apiConfig
  e_apiPeople -->|"Which agents, metric tables and decision domains the caller can reach…"| e_apiGrants
  e_apiPeople -->|"A help_record Needs-you item for the helped person and a…"| e_apiNotify
  e_apiPeople -->|"A Correction Report and its decision queue admin-queue-notifications [job queue]"| e_wkRuntime
  e_apiAgentsApi -->|"A Settings Change of an agent's parent agent, Unit, backup or led unit…"| e_apiPeople
  e_apiOnboarding -->|"Groups the Activity center leaderboard by Unit when the directory is the…"| e_apiDirectory
  e_apiWeb -->|"The people route guard and whether a /people/{id} page exists [in-process]"| e_apiPeople
  e_apiMcp -->|"directory_person and directory_unit, listed only while the directory switch is…"| e_apiDirectory
  e_apiMcp -->|"directory_search, directory_units, directory_groups, directory_group…"| e_apiPeople
  e_cliKnowledge -->|"agnes directory person and unit [HTTPS]"| e_apiDirectory
  e_cliKnowledge -->|"agnes directory search, units, reporting-lines, job-description and…"| e_apiPeople
  e_cliAdminData -->|"agnes admin directory import and sources [HTTPS]"| e_apiDirectory
  e_cliAdminData -->|"agnes admin directory corrections, decide and orphans [HTTPS]"| e_apiPeople
  e_spaPeople -->|"People search, the unit tree, Reporting Lines a branch at a time, the caller's…"| e_apiPeople
  e_spaPeople -->|"A person's and a Unit's page [HTTPS]"| e_apiDirectory
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  class e_spaPeople,e_apiConfig,e_apiGrants,e_apiDirectory,e_apiPeople,e_apiAgentsApi,e_apiMcp,e_apiOnboarding,e_apiNotify,e_apiWeb,e_wkRuntime,e_cliKnowledge,e_cliAdminData component
  class e_appState datastore
```

### role: api › App state

Components of `api` in the group App state.

```mermaid
flowchart LR
  e_keboola["Keboola<br/>[Software System]"]
  e_bigquery["Google BigQuery<br/>[Software System]"]
  e_databricks["Databricks<br/>[Software System]"]
  e_snowflake["Snowflake<br/>[Software System]"]
  e_duckdbExtensions["DuckDB extension repository<br/>[Software System]"]
  e_apiAppFactory["App factory and process roles<br/>[Component in role: api: Python, FastAPI]"]
  e_apiConfig["Runtime configuration, switches and secrets<br/>[Component in role: api: Python]"]
  e_apiEgressSafety["Egress allowlists and outbound safety<br/>[Component in role: api: Python]"]
  e_apiAudit["Audit log<br/>[Component in role: api: Python]"]
  e_apiGrants["Grant resolution<br/>[Component in role: api: Python]"]
  e_apiSqlGate["SQL gate<br/>[Component in role: api: Python]"]
  e_apiPolicies["Table access policies<br/>[Component in role: api: Python, DuckDB]"]
  e_apiSourceAccess["BigQuery enforcement modes<br/>[Component in role: api: Python]"]
  e_apiDecisions["Company decisions API<br/>[Component in role: api: FastAPI]"]
  e_apiKnowledgeSearch["Knowledge search<br/>[Component in role: api: Python, Postgres FTS]"]
  e_apiMonitoring["Monitored indicators<br/>[Component in role: api: FastAPI, Python]"]
  e_apiArtifactKnowledgeSpaces["Artifact knowledge spaces<br/>[Component in role: api: FastAPI, Python]"]
  e_apiProductEvents["Product events<br/>[Component in role: api: Python]"]
  e_wkKeboola["Keboola connector<br/>[Component in role: worker: Python, DuckDB Keboola extension]"]
  e_wkBigQuery["BigQuery connector<br/>[Component in role: worker: Python, DuckDB BigQuery extension]"]
  e_wkDatabricks["Databricks connector<br/>[Component in role: worker: Python, Statement Execution API]"]
  e_wkSnowflake["Snowflake connector<br/>[Component in role: worker: Python, DuckDB Snowflake extension]"]
  e_wkOrchestrator["SyncOrchestrator<br/>[Component in role: worker: Python, DuckDB]"]
  e_wkExtractContract["Extract contract and remote-attach gate<br/>[Component in role: worker: Python, DuckDB]"]
  e_wkMonitoring["Indicator evaluation<br/>[Component in role: worker: Python, LLM]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_extracts[("Extracts tree<br/>[Container in Agnes: Filesystem]")]
  e_analytics[("Analytics plane<br/>[Container in Agnes: DuckDB #124; DuckLake]")]
  subgraph b2["Agnes"]
    subgraph b1["role: api"]
      subgraph b3["App state"]
        e_apiRepoFactory["Repositories factory<br/>[Component: Python]"]
        e_apiRepositories["App-state repositories<br/>[Component: Python, SQLAlchemy, DuckDB]"]
        e_apiAppStateSchema["App-state schema models<br/>[Component: Python, SQLAlchemy]"]
        e_apiDuckdbSessions["DuckDB and DuckLake sessions<br/>[Component: Python, DuckDB]"]
      end
    end
  end
  e_apiAppFactory -->|"Upgrades the Postgres schema to head and takes the seed lease at boot…"| e_apiAppStateSchema
  e_apiAudit -->|"audit_log rows [in-process]"| e_apiRepositories
  e_apiGrants -->|"resource_grants, groups and memberships [in-process]"| e_apiRepositories
  e_apiRepoFactory -->|"Constructs the class registered for the active backend [in-process]"| e_apiRepositories
  e_apiRepoFactory -->|"Postgres repositories get the SQLAlchemy engine [in-process]"| e_apiAppStateSchema
  e_apiRepoFactory -->|"DuckDB repositories get a system.duckdb cursor [in-process]"| e_apiDuckdbSessions
  e_apiRepositories -->|"Reads and writes app-state rows [SQL]"| e_appState
  e_apiRepositories -->|"Encrypts vault, SSO, source-credential and OAuth-token columns [in-process]"| e_apiConfig
  e_apiRepositories -->|"BM25 indexes on the DuckDB backend [in-process]"| e_apiKnowledgeSearch
  e_apiRepositories -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiAppStateSchema -->|"Pooled connections, bounded statements, advisory locks; runs the Alembic…"| e_appState
  e_apiDuckdbSessions -->|"Read-only analytics session; DuckLake reader and writer [DuckDB / DuckLake]"| e_analytics
  e_apiDuckdbSessions -->|"Attaches each extract.duckdb read-only on the legacy read path [DuckDB]"| e_extracts
  e_apiDuckdbSessions -->|"system.duckdb on the frozen DuckDB backend [DuckDB]"| e_appState
  e_apiDuckdbSessions -->|"Replays _remote_attach only for registered remote sources [in-process]"| e_wkExtractContract
  e_apiDuckdbSessions -->|"Wraps the reader in the BigQuery passthrough guard [in-process]"| e_apiSourceAccess
  e_apiDuckdbSessions -->|"Registers the agnes_hmac policy function [in-process]"| e_apiPolicies
  e_apiDuckdbSessions -->|"Re-attaches remote catalogs per read [DuckDB BigQuery extension]"| e_bigquery
  e_apiDuckdbSessions -->|"Re-attaches remote catalogs per read [DuckDB Keboola extension]"| e_keboola
  e_apiDuckdbSessions -->|"Attaches for remote rows [DuckDB Snowflake extension]"| e_snowflake
  e_apiDuckdbSessions -->|"Optional Unity Catalog ATTACH [DuckDB uc_catalog]"| e_databricks
  e_apiDuckdbSessions -->|"Installs community extensions at startup [HTTPS]"| e_duckdbExtensions
  e_apiDuckdbSessions -->|"Extension, credential-host and token allowlists on re-attach and startup…"| e_apiEgressSafety
  e_apiDuckdbSessions -->|"Attach URL, metadata token and session settings for per-read re-attach…"| e_wkBigQuery
  e_apiDuckdbSessions -->|"attach_snowflake and the ADBC driver install [in-process]"| e_wkSnowflake
  e_apiDuckdbSessions -->|"attach_unity_catalog [in-process]"| e_wkDatabricks
  e_apiDuckdbSessions -->|"Per-connection attach token [in-process]"| e_wkKeboola
  e_apiSqlGate -->|"Catalog snapshot of local relations [in-process]"| e_apiDuckdbSessions
  e_apiDecisions -->|"company_decisions, company_decision_usage, decision_requests…"| e_apiRepositories
  e_apiKnowledgeSearch -->|"Candidate chunks, memory items, metrics, glossary and the asking person's past…"| e_apiRepositories
  e_apiMonitoring -->|"Indicator sets, selections, evaluation fences and personal finding state…"| e_apiRepoFactory
  e_apiArtifactKnowledgeSpaces -->|"Pages, immutable revisions, Space membership, agent content editing grants and…"| e_apiRepositories
  e_wkMonitoring -->|"Durable evaluations, observations, source proofs and finding revisions…"| e_apiRepoFactory
  e_wkOrchestrator -->|"Takes the DuckLake writer singleton [in-process]"| e_apiDuckdbSessions
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  class e_apiAppFactory,e_apiConfig,e_apiEgressSafety,e_apiAudit,e_apiGrants,e_apiRepoFactory,e_apiRepositories,e_apiAppStateSchema,e_apiDuckdbSessions,e_apiSqlGate,e_apiPolicies,e_apiSourceAccess,e_apiDecisions,e_apiKnowledgeSearch,e_apiMonitoring,e_apiArtifactKnowledgeSpaces,e_apiProductEvents,e_wkKeboola,e_wkBigQuery,e_wkDatabricks,e_wkSnowflake,e_wkOrchestrator,e_wkExtractContract,e_wkMonitoring component
  class e_appState,e_extracts,e_analytics datastore
  class e_keboola,e_bigquery,e_databricks,e_snowflake,e_duckdbExtensions external
```

### role: api › Data access and query

Components of `api` in the group Data access and query.

```mermaid
flowchart LR
  e_keboola["Keboola<br/>[Software System]"]
  e_bigquery["Google BigQuery<br/>[Software System]"]
  e_databricks["Databricks<br/>[Software System]"]
  e_snowflake["Snowflake<br/>[Software System]"]
  e_jira["Atlassian Jira<br/>[Software System]"]
  e_googleWorkspace["Google Workspace<br/>[Software System]"]
  e_objectStore["Object store<br/>[Software System]"]
  e_spaAdminData["Admin pages for data, sources, agents and tokens<br/>[Component in Web SPA: React]"]
  e_spaCatalog["Catalog, connections and docs pages<br/>[Component in Web SPA: React]"]
  e_apiConfig["Runtime configuration, switches and secrets<br/>[Component in role: api: Python]"]
  e_apiMiddleware["HTTP middleware<br/>[Component in role: api: Python, Starlette]"]
  e_apiAudit["Audit log<br/>[Component in role: api: Python]"]
  e_apiAccess["Access gates<br/>[Component in role: api: Python]"]
  e_apiGrants["Grant resolution<br/>[Component in role: api: Python]"]
  e_apiIdentityApi["Users, groups and tokens API<br/>[Component in role: api: FastAPI]"]
  e_apiDuckdbSessions["DuckDB and DuckLake sessions<br/>[Component in role: api: Python, DuckDB]"]
  e_apiSharepointAccess["SharePoint read scope<br/>[Component in role: api: Python]"]
  e_apiBuilders["Builder assistants<br/>[Component in role: api: FastAPI]"]
  e_apiMcp["MCP server<br/>[Component in role: api: Python, MCP]"]
  e_apiMcpSources["MCP sources<br/>[Component in role: api: FastAPI, MCP]"]
  e_apiMcpConnector["Universal MCP connector<br/>[Component in role: api: Python, MCP]"]
  e_apiWorkflows["Workflows API<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactsLiveData["Artifacts live data<br/>[Component in role: api: Python, DuckDB]"]
  e_apiLibraryModels["Library read models<br/>[Component in role: api: Python]"]
  e_apiWorkspaceTemplates["Workspace templates and prompts<br/>[Component in role: api: Python, Jinja2]"]
  e_apiDataAppViews["Agent access to data apps<br/>[Component in role: api: FastAPI]"]
  e_apiInstanceAdmin["Instance admin and operations<br/>[Component in role: api: FastAPI]"]
  e_apiSessionPipeline["Session pipeline<br/>[Component in role: api: Python]"]
  e_gwFileIntake["File intake and previews<br/>[Component in role: gateway: Python]"]
  e_gwGrounding["Answer grounding and suggestions<br/>[Component in role: gateway: Python]"]
  e_wkRuntime["Job runtime<br/>[Component in role: worker: Python]"]
  e_wkDeliveries["Outbound deliveries<br/>[Component in role: worker: Python, HTTPS]"]
  e_wkKeboola["Keboola connector<br/>[Component in role: worker: Python, DuckDB Keboola extension]"]
  e_wkBigQuery["BigQuery connector<br/>[Component in role: worker: Python, DuckDB BigQuery extension]"]
  e_wkDatabricks["Databricks connector<br/>[Component in role: worker: Python, Statement Execution API]"]
  e_wkSnowflake["Snowflake connector<br/>[Component in role: worker: Python, DuckDB Snowflake extension]"]
  e_wkOrchestrator["SyncOrchestrator<br/>[Component in role: worker: Python, DuckDB]"]
  e_wkProfiler["Data profiler<br/>[Component in role: worker: Python, DuckDB]"]
  e_wkMirror["Object store and distribution mirror<br/>[Component in role: worker: Python, S3]"]
  e_wkAnonymize["Anonymization<br/>[Component in role: worker: Python]"]
  e_wkMonitoring["Indicator evaluation<br/>[Component in role: worker: Python, LLM]"]
  e_wkKnowledgePackaging["Knowledge packaging and digests<br/>[Component in role: worker: Python]"]
  e_dataApp["Hosted data app<br/>[Container in Agnes: Docker]"]
  e_coordination["Coordination backend<br/>[Container in Agnes: in-process #124; Redis]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_extracts[("Extracts tree<br/>[Container in Agnes: Filesystem]")]
  e_analytics[("Analytics plane<br/>[Container in Agnes: DuckDB #124; DuckLake]")]
  e_stateDisk[("Instance data disk<br/>[Container in Agnes: Filesystem]")]
  e_cliPull["Pull and distribution sync<br/>[Component in agnes CLI: Python, DuckDB]"]
  e_cliQuery["Query, catalog and snapshots<br/>[Component in agnes CLI: Python, DuckDB]"]
  e_cliKnowledge["Knowledge, semantics and sources commands<br/>[Component in agnes CLI: Python]"]
  e_cliPush["Session and content upload<br/>[Component in agnes CLI: Python]"]
  e_cliMcp["Stdio MCP server<br/>[Component in agnes CLI: Python, MCP]"]
  e_cliAdminData["Admin commands for data, access and the instance<br/>[Component in agnes CLI: Python]"]
  subgraph b2["Agnes"]
    subgraph b1["role: api"]
      subgraph b3["Data access and query"]
        e_apiQuery["Query API<br/>[Component: FastAPI, DuckDB]"]
        e_apiSqlGate["SQL gate<br/>[Component: Python]"]
        e_apiRemoteEngines["Remote engines<br/>[Component: Python]"]
        e_apiPolicies["Table access policies<br/>[Component: Python, DuckDB]"]
        e_apiSourceAccess["BigQuery enforcement modes<br/>[Component: Python]"]
        e_apiCatalog["Catalog and table metadata API<br/>[Component: FastAPI, Arrow]"]
        e_apiManifest["Distribution and sync API<br/>[Component: FastAPI]"]
        e_apiSourceConnections["Source connections<br/>[Component: FastAPI]"]
        e_apiJiraConnector["Jira connector<br/>[Component: Python]"]
      end
    end
  end
  e_jira -->|"Signed issue webhooks [HTTPS]"| e_apiSourceConnections
  e_apiMiddleware -->|"Opens a per-request enforcement snapshot [in-process]"| e_apiSourceAccess
  e_apiDuckdbSessions -->|"Wraps the reader in the BigQuery passthrough guard [in-process]"| e_apiSourceAccess
  e_apiDuckdbSessions -->|"Registers the agnes_hmac policy function [in-process]"| e_apiPolicies
  e_apiQuery -->|"Per-view verdict for every referenced relation [in-process]"| e_apiSqlGate
  e_apiQuery -->|"Substitutes the table's policy [in-process]"| e_apiPolicies
  e_apiQuery -->|"Routes a remote statement to its one engine [in-process]"| e_apiRemoteEngines
  e_apiQuery -->|"Runs the guarded statement on the master views [DuckDB]"| e_analytics
  e_apiQuery -->|"Remote push-down under the dry-run scan cap [DuckDB BigQuery extension]"| e_bigquery
  e_apiQuery -->|"Remote execution, byte-limited [Statement Execution API]"| e_databricks
  e_apiQuery -->|"Registry-gated sf.* paths inside DuckDB [DuckDB Snowflake extension]"| e_snowflake
  e_apiQuery -->|"table_registry rows; query audit rows [SQL]"| e_appState
  e_apiQuery -->|"Refuses passthrough mixing, materialized copies and inadmissible service…"| e_apiSourceAccess
  e_apiQuery -->|"Per-user scan quota and the BigQuery dry-run byte estimate [in-process]"| e_apiCatalog
  e_apiQuery -->|"Accessible tables and per-table access checks [in-process]"| e_apiGrants
  e_apiQuery -->|"Guardrails, native rewrite and execution of Databricks remote statements…"| e_wkDatabricks
  e_apiSqlGate -->|"Catalog snapshot of local relations [in-process]"| e_apiDuckdbSessions
  e_apiSqlGate -->|"Shared refusal message for a table outside the stack [in-process]"| e_apiGrants
  e_apiRemoteEngines -->|"Gates hybrid SQL; dialect masking [in-process]"| e_apiSqlGate
  e_apiRemoteEngines -->|"Refuses passthrough BigQuery references [in-process]"| e_apiSourceAccess
  e_apiRemoteEngines -->|"BigQuery client and credentials [in-process]"| e_wkBigQuery
  e_apiRemoteEngines -->|"Remote table_registry rows per engine [SQL]"| e_appState
  e_apiRemoteEngines -->|"Hybrid sub-query COUNT pre-check and Arrow fetch [BigQuery jobs API]"| e_bigquery
  e_apiRemoteEngines -->|"Reuses the query guard's SQL masking and catalog-metadata checks [in-process]"| e_apiQuery
  e_apiPolicies -->|"Resolves the caller principal and grants [in-process]"| e_apiAccess
  e_apiPolicies -->|"agnes_hmac keyed by the instance anonymization key [in-process]"| e_wkAnonymize
  e_apiPolicies -->|"Describes policy-wrapped relations [DuckDB]"| e_analytics
  e_apiPolicies -->|"table_registry rows, group memberships and sync_state [SQL]"| e_appState
  e_apiSourceAccess -->|"Dry-runs statements to collect referenced tables [BigQuery jobs API]"| e_bigquery
  e_apiSourceAccess -->|"Refreshes each person's delegated token [OAuth 2.0]"| e_googleWorkspace
  e_apiSourceAccess -->|"Single-flight token-refresh lease [in-process or Redis]"| e_coordination
  e_apiSourceAccess -->|"Refresh failures and credential rejections [in-process]"| e_apiAudit
  e_apiSourceAccess -->|"Per-user source credentials, the enforcement snapshot and session audience [SQL]"| e_appState
  e_apiCatalog -->|"Reuses the query guards and quota for sample and scan [in-process]"| e_apiQuery
  e_apiCatalog -->|"Labelled snapshot scans and metadata refresh [in-process]"| e_wkBigQuery
  e_apiCatalog -->|"Remote schema and scan [in-process]"| e_wkDatabricks
  e_apiCatalog -->|"Remote schema [in-process]"| e_wkSnowflake
  e_apiCatalog -->|"Sample and schema over local views [DuckDB]"| e_analytics
  e_apiCatalog -->|"Pushes column metadata [Storage API]"| e_keboola
  e_apiCatalog -->|"Catalog cache invalidation [in-process or Redis]"| e_coordination
  e_apiCatalog -->|"Registry, metric definitions, glossary terms, column metadata, metadata cache…"| e_appState
  e_apiCatalog -->|"Policy-substituted sample, scan, profile and effective schema [in-process]"| e_apiPolicies
  e_apiCatalog -->|"BigQuery enforcement mode, passthrough refusals and statement admission…"| e_apiSourceAccess
  e_apiCatalog -->|"Re-profiles a table on demand [in-process]"| e_wkProfiler
  e_apiCatalog -->|"Certifying a query again queues the owner notices in the certify transaction…"| e_wkDeliveries
  e_apiCatalog -->|"Certify and the daily certified query check fetch a query's MCP inputs as its…"| e_apiMcpSources
  e_apiManifest -->|"Queues data-refresh [job queue]"| e_wkRuntime
  e_apiManifest -->|"Which packages are in the caller's stack [in-process]"| e_apiLibraryModels
  e_apiManifest -->|"Presigns a GET only when the mirror md5 matches sync_state [S3]"| e_objectStore
  e_apiManifest -->|"Streams parquet downloads [File]"| e_extracts
  e_apiManifest -->|"Uploaded session transcripts and CLAUDE.local.md [File]"| e_stateDisk
  e_apiManifest -->|"sync_state, table_registry and subscriptions [SQL]"| e_appState
  e_apiManifest -->|"data-refresh rebuilds master views after extraction [in-process]"| e_wkOrchestrator
  e_apiManifest -->|"data-refresh runs the extractor in a subprocess and checks upstream change…"| e_wkKeboola
  e_apiManifest -->|"data-refresh materializes registered BigQuery SQL [in-process]"| e_wkBigQuery
  e_apiManifest -->|"data-refresh materializes registered SQL on the warehouse [in-process]"| e_wkDatabricks
  e_apiManifest -->|"data-refresh materializes registered Snowflake SQL [in-process]"| e_wkSnowflake
  e_apiManifest -->|"data-refresh profiles each synced table in a profiler subprocess [subprocess]"| e_wkProfiler
  e_apiManifest -->|"Reads the cached _mirrored.json index before signing a URL [in-process]"| e_wkMirror
  e_apiManifest -->|"Lists packaged Collection files in the manifest [in-process]"| e_wkKnowledgePackaging
  e_apiManifest -->|"Runs the usage processor on an uploaded session [in-process]"| e_apiSessionPipeline
  e_apiSourceConnections -->|"Vault-encrypted connection and user credentials [in-process]"| e_apiConfig
  e_apiSourceConnections -->|"Ingests a verified Jira webhook [in-process]"| e_apiJiraConnector
  e_apiSourceConnections -->|"Lists projects and buckets; mints project tokens [Storage API]"| e_keboola
  e_apiSourceConnections -->|"Catalog discovery [Statement Execution API]"| e_databricks
  e_apiSourceConnections -->|"Catalog discovery [DuckDB Snowflake extension]"| e_snowflake
  e_apiSourceConnections -->|"Per-user OAuth consent for BigQuery passthrough [OAuth 2.0]"| e_googleWorkspace
  e_apiSourceConnections -->|"Connections; RBAC-filtered views of system tables [SQL]"| e_appState
  e_apiSourceConnections -->|"Introspects a derived MCP source's tools; PKCE for per-user source OAuth…"| e_apiMcpConnector
  e_apiSourceConnections -->|"Releases a removed SharePoint connection's collections and drops its access…"| e_apiSharepointAccess
  e_apiJiraConnector -->|"Issue, comments, attachments, SLA fields and organizations [REST]"| e_jira
  e_apiJiraConnector -->|"Monthly issue parquet and extract.duckdb [File]"| e_extracts
  e_apiJiraConnector -->|"Raw issue JSON and attachments [File]"| e_stateDisk
  e_apiJiraConnector -->|"Queues a deduplicated jira-refresh [job queue]"| e_wkRuntime
  e_apiJiraConnector -->|"Jira token and webhook secret from the vault [SQL]"| e_appState
  e_apiBuilders -->|"Reads a candidate table's RBAC-checked columns for the semantic-model builder…"| e_apiCatalog
  e_apiMcp -->|"Substitutes the table's access policy in the per-table SELECT [in-process]"| e_apiPolicies
  e_apiWorkflows -->|"Runs a workflow's fixed agnes.query statement as the workflow owner through…"| e_apiQuery
  e_apiArtifactsLiveData -->|"run_catalog_query with RBAC, policies and engine caps [in-process]"| e_apiQuery
  e_apiArtifactsLiveData -->|"Validates remote references in a manifest [in-process]"| e_apiRemoteEngines
  e_apiArtifactsLiveData -->|"Refuses passthrough BigQuery in shared mode and view-as; withholds rows the…"| e_apiSourceAccess
  e_apiArtifactsLiveData -->|"Policy revision a cached viewer result is bound to [in-process]"| e_apiPolicies
  e_apiWorkspaceTemplates -->|"Metrics rendered into CLAUDE.md [in-process]"| e_apiCatalog
  e_apiDataAppViews -->|"Runs a declared view as the principal the caller acts as, through the catalog…"| e_apiQuery
  e_apiInstanceAdmin -->|"SLA poll and consistency check [in-process]"| e_apiJiraConnector
  e_apiInstanceAdmin -->|"Validates, probes and compiles access policies at authoring time [in-process]"| e_apiPolicies
  e_apiInstanceAdmin -->|"Gates registry and data-project changes on BigQuery enforcement modes…"| e_apiSourceAccess
  e_apiIdentityApi -->|"Administers per-table writer allowances under the policy-write lock [in-process]"| e_apiPolicies
  e_apiPolicies -->|"Runs job policy writes through the shared admin validation and revision path…"| e_apiInstanceAdmin
  e_dataApp -->|"Writes allowed policies and reads narrow mapping and group context with a…"| e_apiPolicies
  e_gwFileIntake -->|"Jira attachment catalogue [in-process]"| e_apiJiraConnector
  e_gwGrounding -->|"Column schemas and accessible metric definitions for the data overview…"| e_apiCatalog
  e_wkRuntime -->|"data-refresh runs the _run_sync body [in-process]"| e_apiManifest
  e_wkMonitoring -->|"Resolves and checks metric source dependencies [in-process]"| e_apiQuery
  e_wkRuntime -->|"jira-refresh updates _meta; jira-org-refresh rebuilds organizations [in-process]"| e_apiJiraConnector
  e_wkBigQuery -->|"Per-user delegated credentials for passthrough reads [in-process]"| e_apiSourceAccess
  e_cliPull -->|"GET /api/sync/manifest and /api/data/{table}; pull confirmation [HTTPS]"| e_apiManifest
  e_cliPull -->|"Auto-snapshots access-policied tables through /api/v2/scan; agnes watch polls…"| e_apiCatalog
  e_cliQuery -->|"Server-side execution: POST /api/query [HTTPS]"| e_apiQuery
  e_cliQuery -->|"/api/v2/scan for snapshots; schema, sample, catalog, profiles and metrics…"| e_apiCatalog
  e_cliKnowledge -->|"Glossary [HTTPS]"| e_apiCatalog
  e_cliKnowledge -->|"Connector attachments [HTTPS]"| e_apiManifest
  e_cliKnowledge -->|"Per-user data-source credentials [HTTPS]"| e_apiSourceConnections
  e_cliPush -->|"POST /api/upload/sessions, local-md and audit-events [HTTPS]"| e_apiManifest
  e_cliMcp -->|"Catalog, schema and sample tools [HTTPS]"| e_apiCatalog
  e_cliMcp -->|"Query tool [HTTPS]"| e_apiQuery
  e_cliAdminData -->|"Source connections [HTTPS]"| e_apiSourceConnections
  e_cliAdminData -->|"Sync trigger [HTTPS]"| e_apiManifest
  e_cliAdminData -->|"Table metadata and metric import [HTTPS]"| e_apiCatalog
  e_spaAdminData -->|"Sync status and trigger [HTTPS]"| e_apiManifest
  e_spaCatalog -->|"Catalog tables and samples [HTTPS]"| e_apiCatalog
  e_spaCatalog -->|"Personal source credentials [HTTPS]"| e_apiSourceConnections
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef ephemeral fill:#6a1b9a,stroke:#4a126b,color:#ffffff,stroke-dasharray:5 4
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_spaAdminData,e_spaCatalog,e_apiConfig,e_apiMiddleware,e_apiAudit,e_apiAccess,e_apiGrants,e_apiIdentityApi,e_apiDuckdbSessions,e_apiQuery,e_apiSqlGate,e_apiRemoteEngines,e_apiPolicies,e_apiSourceAccess,e_apiCatalog,e_apiManifest,e_apiSourceConnections,e_apiJiraConnector,e_apiSharepointAccess,e_apiBuilders,e_apiMcp,e_apiMcpSources,e_apiMcpConnector,e_apiWorkflows,e_apiArtifactsLiveData,e_apiLibraryModels,e_apiWorkspaceTemplates,e_apiDataAppViews,e_apiInstanceAdmin,e_apiSessionPipeline,e_gwFileIntake,e_gwGrounding,e_wkRuntime,e_wkDeliveries,e_wkKeboola,e_wkBigQuery,e_wkDatabricks,e_wkSnowflake,e_wkOrchestrator,e_wkProfiler,e_wkMirror,e_wkAnonymize,e_wkMonitoring,e_wkKnowledgePackaging,e_cliPull,e_cliQuery,e_cliKnowledge,e_cliPush,e_cliMcp,e_cliAdminData component
  class e_appState,e_extracts,e_analytics,e_stateDisk datastore
  class e_dataApp ephemeral
  class e_keboola,e_bigquery,e_databricks,e_snowflake,e_jira,e_googleWorkspace,e_objectStore external
  class e_coordination infra
```

### role: api › Semantic layer

Components of `api` in the group Semantic layer.

```mermaid
flowchart LR
  e_keboola["Keboola<br/>[Software System]"]
  e_databricks["Databricks<br/>[Software System]"]
  e_snowflake["Snowflake<br/>[Software System]"]
  e_gitHosts["Git hosts<br/>[Software System]"]
  e_spaAdminData["Admin pages for data, sources, agents and tokens<br/>[Component in Web SPA: React]"]
  e_spaCatalog["Catalog, connections and docs pages<br/>[Component in Web SPA: React]"]
  e_spaImprovement["Improvement page<br/>[Component in Web SPA: React]"]
  e_apiConfig["Runtime configuration, switches and secrets<br/>[Component in role: api: Python]"]
  e_apiEgressSafety["Egress allowlists and outbound safety<br/>[Component in role: api: Python]"]
  e_apiWorkspaceTemplates["Workspace templates and prompts<br/>[Component in role: api: Python, Jinja2]"]
  e_gwChatManager["ChatManager<br/>[Component in role: gateway: Python]"]
  e_wkMemoryCapture["Corporate memory capture<br/>[Component in role: worker: Python, LLM]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_cliPull["Pull and distribution sync<br/>[Component in agnes CLI: Python, DuckDB]"]
  e_cliKnowledge["Knowledge, semantics and sources commands<br/>[Component in agnes CLI: Python]"]
  e_cliAdminData["Admin commands for data, access and the instance<br/>[Component in agnes CLI: Python]"]
  subgraph b2["Agnes"]
    subgraph b1["role: api"]
      subgraph b3["Semantic layer"]
        e_apiSemanticApi["Semantic layer API<br/>[Component: FastAPI]"]
        e_apiSemanticEngine["Semantic layer engine<br/>[Component: Python]"]
      end
    end
  end
  e_apiSemanticApi -->|"Fetches, validates, stores and projects documents; submits findings and reads…"| e_apiSemanticEngine
  e_apiSemanticApi -->|"Auto-draft sweep runs headless sessions [in-process]"| e_gwChatManager
  e_apiSemanticApi -->|"Stores or removes a git source's access token in the vault [in-process]"| e_apiConfig
  e_apiSemanticApi -->|"Semantic models, sources, feedback, mutes and semantic annotations [SQL]"| e_appState
  e_apiSemanticEngine -->|"Clones registered semantic-model repositories [git]"| e_gitHosts
  e_apiSemanticEngine -->|"Metastore semantic models, metrics and glossary [HTTPS]"| e_keboola
  e_apiSemanticEngine -->|"Semantic views [DuckDB Snowflake extension]"| e_snowflake
  e_apiSemanticEngine -->|"Unity Catalog metric views [Statement Execution API]"| e_databricks
  e_apiSemanticEngine -->|"Git host, scheme and token allowlists [in-process]"| e_apiEgressSafety
  e_apiSemanticEngine -->|"A source's vault-stored access token, read on each clone while its switch is…"| e_apiConfig
  e_apiSemanticEngine -->|"semantic_models, their projections, semantic_annotations and semantic…"| e_appState
  e_apiWorkspaceTemplates -->|"Readable semantic models listed in CLAUDE.md [in-process]"| e_apiSemanticApi
  e_wkMemoryCapture -->|"Applies an approved semantic finding as a semantic annotation [in-process]"| e_apiSemanticEngine
  e_cliPull -->|"Semantic-model bundle [HTTPS]"| e_apiSemanticApi
  e_cliKnowledge -->|"Semantic models, their annotations and feedback [HTTPS]"| e_apiSemanticApi
  e_cliAdminData -->|"Semantic models, sources, coverage, feedback, findings and annotations [HTTPS]"| e_apiSemanticApi
  e_spaAdminData -->|"Semantic sources [HTTPS]"| e_apiSemanticApi
  e_spaImprovement -->|"Semantic annotations [HTTPS]"| e_apiSemanticApi
  e_spaCatalog -->|"Semantic models [HTTPS]"| e_apiSemanticApi
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  class e_spaAdminData,e_spaCatalog,e_spaImprovement,e_apiConfig,e_apiEgressSafety,e_apiSemanticApi,e_apiSemanticEngine,e_apiWorkspaceTemplates,e_gwChatManager,e_wkMemoryCapture,e_cliPull,e_cliKnowledge,e_cliAdminData component
  class e_appState datastore
  class e_keboola,e_databricks,e_snowflake,e_gitHosts external
```

### role: api › Knowledge and memory

Components of `api` in the group Knowledge and memory.

```mermaid
flowchart LR
  e_sharepoint["Microsoft SharePoint<br/>[Software System]"]
  e_entra["Microsoft Entra ID<br/>[Software System]"]
  e_spaAdminStore["Admin pages for the store and marketplaces<br/>[Component in Web SPA: React]"]
  e_spaImprovement["Improvement page<br/>[Component in Web SPA: React]"]
  e_apiConfig["Runtime configuration, switches and secrets<br/>[Component in role: api: Python]"]
  e_apiPatResolver["Caller resolution<br/>[Component in role: api: Python]"]
  e_apiIdentityApi["Users, groups and tokens API<br/>[Component in role: api: FastAPI]"]
  e_apiRepositories["App-state repositories<br/>[Component in role: api: Python, SQLAlchemy, DuckDB]"]
  e_apiSourceConnections["Source connections<br/>[Component in role: api: FastAPI]"]
  e_apiBroker["Secret broker<br/>[Component in role: api: FastAPI]"]
  e_apiMcp["MCP server<br/>[Component in role: api: Python, MCP]"]
  e_apiWorkflows["Workflows API<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactsService["Artifacts service<br/>[Component in role: api: Python]"]
  e_apiLibraryModels["Library read models<br/>[Component in role: api: Python]"]
  e_apiNotify["Notifications and operator mirrors<br/>[Component in role: api: Python]"]
  e_apiWeb["Web pages<br/>[Component in role: api: FastAPI, Jinja2]"]
  e_gwChatApi["Chat API<br/>[Component in role: gateway: FastAPI, WebSocket]"]
  e_gwChatManager["ChatManager<br/>[Component in role: gateway: Python]"]
  e_gwWorkspace["Workspace and profile staging<br/>[Component in role: gateway: Python]"]
  e_gwFileIntake["File intake and previews<br/>[Component in role: gateway: Python]"]
  e_wkRuntime["Job runtime<br/>[Component in role: worker: Python]"]
  e_wkDriveSync["Scheduled document sync<br/>[Component in role: worker: Python, LangChain, httpx]"]
  e_wkOrchestrator["SyncOrchestrator<br/>[Component in role: worker: Python, DuckDB]"]
  e_wkCrawler["SharePoint crawler<br/>[Component in role: worker: Python, Microsoft Graph]"]
  e_wkDocumentSources["Document source synchronization<br/>[Component in role: worker: Python, HTTPS, PostgreSQL]"]
  e_wkConvert["Document conversion<br/>[Component in role: worker: Python]"]
  e_wkFacts["Fact extraction<br/>[Component in role: worker: Python, LLM]"]
  e_wkLlmClient["LLM extraction client<br/>[Component in role: worker: Python]"]
  e_wkMemoryCapture["Corporate memory capture<br/>[Component in role: worker: Python, LLM]"]
  e_wkKnowledgeRepositoryIndex["Personal Knowledge Repository index<br/>[Component in role: worker: Python, git, LLM]"]
  e_xlsxParser["Excel ingest parser<br/>[Container in Agnes: Python, openpyxl, DuckDB]"]
  e_coordination["Coordination backend<br/>[Container in Agnes: in-process #124; Redis]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_extracts[("Extracts tree<br/>[Container in Agnes: Filesystem]")]
  e_analytics[("Analytics plane<br/>[Container in Agnes: DuckDB #124; DuckLake]")]
  e_stateDisk[("Instance data disk<br/>[Container in Agnes: Filesystem]")]
  e_cliPull["Pull and distribution sync<br/>[Component in agnes CLI: Python, DuckDB]"]
  e_cliQuery["Query, catalog and snapshots<br/>[Component in agnes CLI: Python, DuckDB]"]
  e_cliKnowledge["Knowledge, semantics and sources commands<br/>[Component in agnes CLI: Python]"]
  e_cliMcp["Stdio MCP server<br/>[Component in agnes CLI: Python, MCP]"]
  e_cliStack["Stack, library and marketplace commands<br/>[Component in agnes CLI: Python]"]
  e_cliAdminData["Admin commands for data, access and the instance<br/>[Component in agnes CLI: Python]"]
  e_cliAdminContent["Admin commands for content and observability<br/>[Component in agnes CLI: Python]"]
  subgraph b2["Agnes"]
    subgraph b1["role: api"]
      subgraph b3["Knowledge and memory"]
        e_apiKnowledgeApi["Corporate memory and knowledge API<br/>[Component: FastAPI]"]
        e_apiDecisions["Company decisions API<br/>[Component: FastAPI]"]
        e_apiCollectionsApi["Collections and fact graph API<br/>[Component: FastAPI]"]
        e_apiCollectionsIngest["Collections ingestion<br/>[Component: Python]"]
        e_apiKnowledgeSearch["Knowledge search<br/>[Component: Python, Postgres FTS]"]
        e_apiSharepointAccess["SharePoint read scope<br/>[Component: Python]"]
        e_apiKnowledgeRepositoryGit["Personal Knowledge Repository git<br/>[Component: FastAPI, git]"]
        e_apiSharedKnowledge["Shared With Me API<br/>[Component: FastAPI]"]
        e_apiBrainScore["Brain Score API<br/>[Component: FastAPI]"]
        e_apiKnowledgeRepository["Personal Knowledge Repository API<br/>[Component: FastAPI]"]
      end
    end
  end
  e_sharepoint -->|"Change notifications [HTTPS]"| e_apiCollectionsApi
  e_entra -->|"Change notifications on /groups and /users (Membership Change Tracking) [HTTPS]"| e_apiCollectionsApi
  e_apiRepositories -->|"BM25 indexes on the DuckDB backend [in-process]"| e_apiKnowledgeSearch
  e_apiSourceConnections -->|"Releases a removed SharePoint connection's collections and drops its access…"| e_apiSharepointAccess
  e_apiKnowledgeApi -->|"Fans one query over collections, knowledge and tables [in-process]"| e_apiKnowledgeSearch
  e_apiKnowledgeApi -->|"Proposal review, item retirement, problem reports queued for the improvement…"| e_wkMemoryCapture
  e_apiKnowledgeApi -->|"memory_items with their usage and dismissals, proposals…"| e_appState
  e_apiDecisions -->|"company_decisions, company_decision_usage, decision_requests…"| e_apiRepositories
  e_apiDecisions -->|"Confirmation requests, rejections, retirements, routed and drafted decision…"| e_apiNotify
  e_apiDecisions -->|"Deciding a memory-conflict request applies or rejects its proposal in the same…"| e_wkMemoryCapture
  e_apiCollectionsApi -->|"Ingests uploads when the process holds the worker role [in-process]"| e_apiCollectionsIngest
  e_apiCollectionsApi -->|"Upload type allowlists [in-process]"| e_gwFileIntake
  e_apiCollectionsApi -->|"Queues collections-purge, corpus-extraction, facts and, for a walked drive…"| e_wkRuntime
  e_apiCollectionsApi -->|"Ontology drafting [in-process]"| e_wkLlmClient
  e_apiCollectionsApi -->|"Ontology builder impact: documents already read and their cost estimate…"| e_wkFacts
  e_apiCollectionsApi -->|"Site and drive listing; change subscriptions; live sensitivity-label probe of…"| e_sharepoint
  e_apiCollectionsApi -->|"Purges and rebuilds derived tables when the process holds the worker role…"| e_analytics
  e_apiCollectionsApi -->|"Uploaded collection files [File]"| e_stateDisk
  e_apiCollectionsApi -->|"Corpora, chunks, the fact graph and ontology drafts [SQL]"| e_appState
  e_apiCollectionsApi -->|"Publishes a Library .html or .md file as an artifact [in-process]"| e_apiArtifactsService
  e_apiCollectionsApi -->|"Graph client, subscriptions, shard preview and the source ACL ingest gate…"| e_wkCrawler
  e_apiCollectionsApi -->|"Deletes a purged derived table's parquet and drops its view [File]"| e_extracts
  e_apiCollectionsApi -->|"Rebuilds the collection source after a purge [in-process]"| e_wkOrchestrator
  e_apiCollectionsIngest -->|"Text extraction [in-process]"| e_wkConvert
  e_apiCollectionsIngest -->|"Reads large Excel sheets and returns typed parquet before replacing a table…"| e_xlsxParser
  e_apiCollectionsIngest -->|"Rebuilds the collection's source after a tabular ingest [in-process]"| e_wkOrchestrator
  e_apiCollectionsIngest -->|"collection parquet and extract.duckdb [File]"| e_extracts
  e_apiCollectionsIngest -->|"Content-addressed corpus files [File]"| e_stateDisk
  e_apiCollectionsIngest -->|"Per-collection ingest lease [in-process or Redis]"| e_coordination
  e_apiCollectionsIngest -->|"corpus_files, corpus_chunks and the derived table's registry row [SQL]"| e_appState
  e_apiKnowledgeSearch -->|"Candidate chunks, memory items, metrics, glossary and the asking person's past…"| e_apiRepositories
  e_apiKnowledgeSearch -->|"Active decisions in the caller's audience as binding results [in-process]"| e_apiDecisions
  e_apiKnowledgeSearch -->|"BM25 indexes on the DuckDB backend [DuckDB]"| e_appState
  e_apiBroker -->|"Sandbox repository route: the owner's clone and push, with the writer lease…"| e_apiKnowledgeRepositoryGit
  e_apiWorkflows -->|"Searches one pinned collection as the workflow owner for…"| e_apiKnowledgeSearch
  e_apiSharepointAccess -->|"corpus_files origin, content dependencies and the read model's inputs [SQL]"| e_appState
  e_apiSharepointAccess -->|"Reads sharepoint.read_model on every call [in-process]"| e_apiConfig
  e_apiSharepointAccess -->|"Takes the human caller and the admin bypass from the authenticated request…"| e_apiPatResolver
  e_apiSharepointAccess -->|"Clears every replica's readable-ACL-Set cache on sp-readability-invalidate…"| e_coordination
  e_apiCollectionsApi -->|"Scopes file lists, previews, search, folder authorization and reindex counts…"| e_apiSharepointAccess
  e_apiKnowledgeSearch -->|"Scopes chunk search and digest reads [in-process]"| e_apiSharepointAccess
  e_apiKnowledgeApi -->|"Gates memory and digest delivery on their sources [in-process]"| e_apiSharepointAccess
  e_apiLibraryModels -->|"Scopes Library counts [in-process]"| e_apiSharepointAccess
  e_apiWeb -->|"Scopes page reads of files and the graph [in-process]"| e_apiSharepointAccess
  e_apiMcp -->|"Scopes the graph tools [in-process]"| e_apiSharepointAccess
  e_gwChatManager -->|"Scopes chat document links and agent ingredients to the user [in-process]"| e_apiSharepointAccess
  e_wkRuntime -->|"Marks SharePoint-origin files and rechecks folder reindex caller access…"| e_apiSharepointAccess
  e_apiKnowledgeRepositoryGit -->|"The caller's own repository row and Local-Only Paths [in-process]"| e_apiKnowledgeRepository
  e_apiKnowledgeRepositoryGit -->|"One bare repository per person under DATA_DIR/knowledge-repositories [git]"| e_stateDisk
  e_apiKnowledgeRepository -->|"knowledge_repositories and knowledge_repository_leases rows [SQL]"| e_appState
  e_apiKnowledgeRepositoryGit -->|"Writer lease check and the per-repository advisory lock held for the whole…"| e_appState
  e_apiKnowledgeRepository -->|"Creates and erases bare repositories; commits removals of Local-Only Paths [git]"| e_stateDisk
  e_apiIdentityApi -->|"Deleting a user erases their repository [in-process]"| e_apiKnowledgeRepository
  e_apiKnowledgeRepository -->|"Queues knowledge-repository-index after every change of HEAD, and the person's…"| e_wkKnowledgeRepositoryIndex
  e_apiMcp -->|"knowledge_repository_search, _read and _links, listed only where the caller…"| e_apiKnowledgeRepository
  e_apiMcp -->|"shared_with_me, shared_knowledge_search and _read, listed only for a caller…"| e_apiSharedKnowledge
  e_apiSharedKnowledge -->|"knowledge_repository_files, _chunks and _links filtered by effective…"| e_appState
  e_apiSharedKnowledge -->|"Reads shared notes and live labels at the owner's latest commit [git]"| e_stateDisk
  e_apiBrainScore -->|"Brain Score sets, questions, Expected answers, Personas, runs, attempts and…"| e_appState
  e_apiBrainScore -->|"Queues brain-score-run after the admin confirms the price [job queue]"| e_wkRuntime
  e_apiMcp -->|"brain_score_sets_list, brain_score_run_show and brain_score_compare over…"| e_apiBrainScore
  e_gwChatApi -->|"Saves a session file or chat upload to the Library [in-process]"| e_apiCollectionsIngest
  e_gwWorkspace -->|"Corporate memory as .claude/rules/km_*.md [in-process]"| e_apiKnowledgeApi
  e_gwWorkspace -->|"Active company decisions as .claude/rules/km_decisions.md [in-process]"| e_apiDecisions
  e_gwChatManager -->|"Renews the writer lease of a live sandbox every minute, frees one whose run…"| e_apiKnowledgeRepository
  e_wkDocumentSources -->|"Indexes prepared document projections [in-process]"| e_apiCollectionsIngest
  e_wkRuntime -->|"collections-purge runs the derived-table purge [in-process]"| e_apiCollectionsApi
  e_wkRuntime -->|"collections-purge re-ingests the file [in-process]"| e_apiCollectionsIngest
  e_wkRuntime -->|"collections-rebuild rebuilds a collection once for the table files waiting on…"| e_apiCollectionsIngest
  e_wkDriveSync -->|"Ingests prepared documents with original source links [in-process]"| e_apiCollectionsIngest
  e_wkDriveSync -->|"Purges documents removed from their source scope [in-process]"| e_apiCollectionsApi
  e_wkCrawler -->|"Ingests the converted document [in-process]"| e_apiCollectionsIngest
  e_wkCrawler -->|"Upserts and purges corpus file rows and sweeps fact orphans [in-process]"| e_apiCollectionsApi
  e_wkFacts -->|"Ships facts through the facts ingest core [in-process]"| e_apiCollectionsApi
  e_wkMemoryCapture -->|"Opens a decision request for a contradiction whose author does not own the…"| e_apiDecisions
  e_wkCrawler -->|"Authorizes folder ACL roots and filters per-caller reindex outcomes [in-process]"| e_apiSharepointAccess
  e_cliPull -->|"Memory bundle, knowledge digests and knowledge packages [HTTPS]"| e_apiKnowledgeApi
  e_cliPull -->|"Decisions bundle, written to .claude/rules/km_decisions.md [HTTPS]"| e_apiDecisions
  e_cliQuery -->|"/api/knowledge/search [HTTPS]"| e_apiKnowledgeApi
  e_cliQuery -->|"Reuses the server's retrieval scoring [in-process]"| e_apiKnowledgeSearch
  e_cliKnowledge -->|"Collections and the fact graph [HTTPS]"| e_apiCollectionsApi
  e_cliKnowledge -->|"/api/decisions, /api/decision-requests [HTTPS]"| e_apiDecisions
  e_cliKnowledge -->|"agnes knowledge-repo: the caller's own repository, Local-Only Paths, writer…"| e_apiKnowledgeRepository
  e_cliMcp -->|"Collections tools [HTTPS]"| e_apiCollectionsApi
  e_cliMcp -->|"knowledge_search tool [HTTPS]"| e_apiKnowledgeApi
  e_cliStack -->|"agnes library upload creates a collection and uploads its files [HTTPS]"| e_apiCollectionsApi
  e_cliAdminData -->|"SharePoint connections and extraction runs [HTTPS]"| e_apiCollectionsApi
  e_cliAdminContent -->|"Memory, memory domains and digests [HTTPS]"| e_apiKnowledgeApi
  e_cliAdminContent -->|"Personal Knowledge Repository counts and erase [HTTPS]"| e_apiKnowledgeRepository
  e_cliAdminContent -->|"Fact graph [HTTPS]"| e_apiCollectionsApi
  e_spaAdminStore -->|"Studio domains, authoring suggestions and digests [HTTPS]"| e_apiKnowledgeApi
  e_spaImprovement -->|"Proposals, decisions, retargeting, checks, items, item usage, memory domains…"| e_apiKnowledgeApi
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef ephemeral fill:#6a1b9a,stroke:#4a126b,color:#ffffff,stroke-dasharray:5 4
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_spaAdminStore,e_spaImprovement,e_apiConfig,e_apiPatResolver,e_apiIdentityApi,e_apiRepositories,e_apiSourceConnections,e_apiKnowledgeApi,e_apiDecisions,e_apiCollectionsApi,e_apiCollectionsIngest,e_apiKnowledgeSearch,e_apiSharepointAccess,e_apiKnowledgeRepositoryGit,e_apiSharedKnowledge,e_apiBrainScore,e_apiKnowledgeRepository,e_apiBroker,e_apiMcp,e_apiWorkflows,e_apiArtifactsService,e_apiLibraryModels,e_apiNotify,e_apiWeb,e_gwChatApi,e_gwChatManager,e_gwWorkspace,e_gwFileIntake,e_wkRuntime,e_wkDriveSync,e_wkOrchestrator,e_wkCrawler,e_wkDocumentSources,e_wkConvert,e_wkFacts,e_wkLlmClient,e_wkMemoryCapture,e_wkKnowledgeRepositoryIndex,e_cliPull,e_cliQuery,e_cliKnowledge,e_cliMcp,e_cliStack,e_cliAdminData,e_cliAdminContent component
  class e_appState,e_extracts,e_analytics,e_stateDisk datastore
  class e_xlsxParser ephemeral
  class e_sharepoint,e_entra external
  class e_coordination infra
```

### role: api › Agents and MCP

Components of `api` in the group Agents and MCP.

```mermaid
flowchart LR
  e_keboola["Keboola<br/>[Software System]"]
  e_anthropic["Anthropic API<br/>[Software System]"]
  e_vertex["Google Vertex AI<br/>[Software System]"]
  e_openaiApi["OpenAI API<br/>[Software System]"]
  e_openaiCompat["OpenAI-compatible endpoint<br/>[Software System]"]
  e_llmDispatcher["LLM dispatcher<br/>[Software System]"]
  e_llmGateway["LLM gateway<br/>[Software System]"]
  e_gitHosts["Git hosts<br/>[Software System]"]
  e_packageIndex["Python package index<br/>[Software System]"]
  e_externalMcpServers["Upstream MCP servers<br/>[Software System]"]
  e_otlpCollector["OTLP collector<br/>[Software System]"]
  e_clientApp["Client application<br/>[Software System]"]
  e_edgeIdentityProxy["Identity-aware edge proxy<br/>[Software System]"]
  e_mcpClients["MCP client<br/>[Software System]"]
  e_spaAdminData["Admin pages for data, sources, agents and tokens<br/>[Component in Web SPA: React]"]
  e_spaCatalog["Catalog, connections and docs pages<br/>[Component in Web SPA: React]"]
  e_spaPersonal["Personal pages<br/>[Component in Web SPA: React]"]
  e_apiAppFactory["App factory and process roles<br/>[Component in role: api: Python, FastAPI]"]
  e_apiConfig["Runtime configuration, switches and secrets<br/>[Component in role: api: Python]"]
  e_apiEgressSafety["Egress allowlists and outbound safety<br/>[Component in role: api: Python]"]
  e_apiAudit["Audit log<br/>[Component in role: api: Python]"]
  e_apiAuthProviders["Sign-in providers<br/>[Component in role: api: Python, OIDC]"]
  e_apiPatResolver["Caller resolution<br/>[Component in role: api: Python]"]
  e_apiAccess["Access gates<br/>[Component in role: api: Python]"]
  e_apiDirectory["Directory API<br/>[Component in role: api: FastAPI]"]
  e_apiPeople["People API<br/>[Component in role: api: FastAPI]"]
  e_apiRepoFactory["Repositories factory<br/>[Component in role: api: Python]"]
  e_apiPolicies["Table access policies<br/>[Component in role: api: Python, DuckDB]"]
  e_apiCatalog["Catalog and table metadata API<br/>[Component in role: api: FastAPI, Arrow]"]
  e_apiSourceConnections["Source connections<br/>[Component in role: api: FastAPI]"]
  e_apiSharepointAccess["SharePoint read scope<br/>[Component in role: api: Python]"]
  e_apiKnowledgeRepositoryGit["Personal Knowledge Repository git<br/>[Component in role: api: FastAPI, git]"]
  e_apiSharedKnowledge["Shared With Me API<br/>[Component in role: api: FastAPI]"]
  e_apiBrainScore["Brain Score API<br/>[Component in role: api: FastAPI]"]
  e_apiKnowledgeRepository["Personal Knowledge Repository API<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactKnowledgeSpaces["Artifact knowledge spaces<br/>[Component in role: api: FastAPI, Python]"]
  e_apiWorkflows["Workflows API<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactsLiveData["Artifacts live data<br/>[Component in role: api: Python, DuckDB]"]
  e_apiArtifactsPreparedNumbers["Prepared numbers<br/>[Component in role: api: Python]"]
  e_apiStackApi["Stack and library API<br/>[Component in role: api: FastAPI]"]
  e_apiMarketplaceServer["Aggregated marketplace server<br/>[Component in role: api: FastAPI, git]"]
  e_apiDataApps["Hosted data apps<br/>[Component in role: api: FastAPI]"]
  e_apiDataAppViews["Agent access to data apps<br/>[Component in role: api: FastAPI]"]
  e_apiLlmObservability["LLM observability and cost<br/>[Component in role: api: Python]"]
  e_apiProductEvents["Product events<br/>[Component in role: api: Python]"]
  e_apiNotify["Notifications and operator mirrors<br/>[Component in role: api: Python]"]
  e_apiWalletAccess["Paid access adapters<br/>[Component in role: api: Python]"]
  e_apiChatClient["Chat browser client<br/>[Component in role: api: TypeScript (React)]"]
  e_gwAgentSessions["Agent sessions API<br/>[Component in role: gateway: FastAPI, SSE]"]
  e_gwChatManager["ChatManager<br/>[Component in role: gateway: Python]"]
  e_gwChatChannels["Chat Channels<br/>[Component in role: gateway: FastAPI, Python]"]
  e_gwProvider["Sandbox providers<br/>[Component in role: gateway: Python]"]
  e_gwAgentRuns["Agent runs<br/>[Component in role: gateway: Python]"]
  e_gwToolRuntime["Tools runtime<br/>[Component in role: gateway: Python, Pydantic AI]"]
  e_gwTurnHandoff["Turn handoff and model credentials<br/>[Component in role: gateway: Python]"]
  e_wkPersonalAgent["Personal artifact agent<br/>[Component in role: worker: Python]"]
  e_wkLlmClient["LLM extraction client<br/>[Component in role: worker: Python]"]
  e_wkMonitoring["Indicator evaluation<br/>[Component in role: worker: Python, LLM]"]
  e_wkMemoryCapture["Corporate memory capture<br/>[Component in role: worker: Python, LLM]"]
  e_wkMemoryChecks["Corporate memory checks<br/>[Component in role: worker: Python, LLM]"]
  e_computer["Computer<br/>[Container in Agnes: Incus]"]
  e_sandbox["Chat sandbox<br/>[Container in Agnes: Docker]"]
  e_coordination["Coordination backend<br/>[Container in Agnes: in-process #124; Redis]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_extracts[("Extracts tree<br/>[Container in Agnes: Filesystem]")]
  e_analytics[("Analytics plane<br/>[Container in Agnes: DuckDB #124; DuckLake]")]
  e_cliMcp["Stdio MCP server<br/>[Component in agnes CLI: Python, MCP]"]
  e_cliAgents["Agents, chat and wallet commands<br/>[Component in agnes CLI: Python]"]
  e_cliAdminData["Admin commands for data, access and the instance<br/>[Component in agnes CLI: Python]"]
  subgraph b2["Agnes"]
    subgraph b1["role: api"]
      subgraph b3["Agents and MCP"]
        e_apiMonitoring["Monitored indicators<br/>[Component: FastAPI, Python]"]
        e_apiConversationalAgents["Conversational agent creation<br/>[Component: FastAPI]"]
        e_apiAgentsApi["Agent profiles API<br/>[Component: FastAPI]"]
        e_apiStandingInstructions["Standing instructions<br/>[Component: Python]"]
        e_apiBuilders["Builder assistants<br/>[Component: FastAPI]"]
        e_apiBroker["Secret broker<br/>[Component: FastAPI]"]
        e_apiAgentAuthority["Agent authority and runs<br/>[Component: Python]"]
        e_apiMcp["MCP server<br/>[Component: Python, MCP]"]
        e_apiMcpSources["MCP sources<br/>[Component: FastAPI, MCP]"]
        e_apiMcpConnector["Universal MCP connector<br/>[Component: Python, MCP]"]
      end
    end
  end
  e_clientApp -->|"Signed trigger webhooks [HTTPS + HMAC]"| e_apiAgentsApi
  e_mcpClients -->|"MCP tools [Streamable HTTP + OAuth 2.1]"| e_apiMcp
  e_edgeIdentityProxy -->|"MCP calls with a signed identity assertion [Streamable HTTP + RS256 JWT]"| e_apiMcp
  e_apiMcp -->|"Fetches the public signing keys [HTTPS (JWKS)]"| e_edgeIdentityProxy
  e_computer -->|"Every model call, ticket-gated [HTTP]"| e_apiBroker
  e_sandbox -->|"Every model call, ticket-gated [HTTP]"| e_apiBroker
  e_apiPatResolver -->|"Builds the AgentPrincipal intersection per request [in-process]"| e_apiAgentAuthority
  e_apiCatalog -->|"Certify and the daily certified query check fetch a query's MCP inputs as its…"| e_apiMcpSources
  e_apiSourceConnections -->|"Introspects a derived MCP source's tools; PKCE for per-user source OAuth…"| e_apiMcpConnector
  e_apiConversationalAgents -->|"Reuses canonical creation and scope validation without granting template…"| e_apiAgentsApi
  e_apiConversationalAgents -->|"Verifies the original human turn and live resource grants [in-process]"| e_apiAgentAuthority
  e_apiConversationalAgents -->|"Agents, selected scope, main conversations and idempotency reservations [SQL]"| e_appState
  e_apiAgentsApi -->|"Owner grants intersected with the declared scope; trigger verification…"| e_apiAgentAuthority
  e_apiAgentsApi -->|"Agent credentials and encrypted trigger secrets [in-process]"| e_apiConfig
  e_apiAgentsApi -->|"Queues agent runs for schedules and triggers [job queue]"| e_gwAgentRuns
  e_apiAgentsApi -->|"Agents, scope, agent PATs, schedules, triggers, webhooks and memories [SQL]"| e_appState
  e_apiAgentsApi -->|"Stores explicit-capture memory signals from remember and a suggested note…"| e_wkMemoryCapture
  e_apiAgentsApi -->|"Queues a direct-only corporate-memory-improve run [job queue]"| e_wkMemoryCapture
  e_apiAgentsApi -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiBuilders -->|"Builder turn on the configured provider [in-process]"| e_wkLlmClient
  e_apiStandingInstructions -->|"Reads the person's own message with a small model to find the instruction…"| e_wkLlmClient
  e_apiStandingInstructions -->|"standing_instructions and their revisions [SQL]"| e_appState
  e_apiStandingInstructions -->|"Capture context of the executing turn [in-process or Redis]"| e_coordination
  e_apiStandingInstructions -->|"One record per extraction call [in-process]"| e_apiLlmObservability
  e_apiBuilders -->|"Clamps proposed example questions to the package API's limits [in-process]"| e_apiStackApi
  e_apiBuilders -->|"Reads a candidate table's RBAC-checked columns for the semantic-model builder…"| e_apiCatalog
  e_apiBuilders -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiBroker -->|"Binds the restricted principal to every brokered request [in-process]"| e_apiAgentAuthority
  e_apiBroker -->|"Reads the turn record; keyless upstream credentials [in-process]"| e_gwTurnHandoff
  e_apiBroker -->|"Admits or updates a same-profile background run; revalidates fixed worker…"| e_gwAgentRuns
  e_apiBroker -->|"Refuses a channel seat's ticket unless its turn still qualifies; mints the…"| e_gwChatChannels
  e_apiBroker -->|"Replays agnes API and MCP calls in-process under a minted session token [ASGI]"| e_apiAppFactory
  e_apiBroker -->|"Data-app control-plane replay [in-process]"| e_apiDataApps
  e_apiBroker -->|"Sandbox repository route: the owner's clone and push, with the writer lease…"| e_apiKnowledgeRepositoryGit
  e_apiBroker -->|"One record per model call; scrubs relayed sandbox OTLP [in-process]"| e_apiLlmObservability
  e_apiBroker -->|"Forwards the prompt with the chat key, the main AI key when chat follows the…"| e_anthropic
  e_apiBroker -->|"Forwards the prompt with a Google access token [HTTPS]"| e_vertex
  e_apiBroker -->|"Forwards /v1/messages when a dispatcher is configured [HTTPS]"| e_llmDispatcher
  e_apiBroker -->|"Forwards Messages calls and token counts with the gateway's vault key when…"| e_llmGateway
  e_apiBroker -->|"Forwards a Copilot session's chat completions with the named provider's vault…"| e_openaiCompat
  e_apiBroker -->|"Forwards a Copilot session's Responses calls with the named provider's vault…"| e_openaiApi
  e_apiBroker -->|"Git smart HTTP with the agent's git credential; mints a GitHub App…"| e_gitHosts
  e_apiBroker -->|"Relays the engine sandbox's OTLP batches [HTTPS]"| e_otlpCollector
  e_apiBroker -->|"Per-turn usage counters and the monthly budget cache [in-process or Redis]"| e_coordination
  e_apiBroker -->|"Broker tickets, llm_calls, the model pin, token budget and fenced durable turn…"| e_appState
  e_apiBroker -->|"Commits model selections before routed attempts and bounded response…"| e_apiAudit
  e_apiAgentAuthority -->|"MCP passthrough and tool policy for agent sessions [in-process]"| e_apiMcpSources
  e_apiAgentAuthority -->|"Classifies wallet-access MCP sources [in-process]"| e_apiWalletAccess
  e_apiAgentAuthority -->|"agent_scope, data packages, collections, grants, agent_runs and credentials…"| e_appState
  e_apiAgentAuthority -->|"Each granter's current grants and admin status [in-process]"| e_apiAccess
  e_apiMonitoring -->|"Indicator sets, selections, evaluation fences and personal finding state…"| e_apiRepoFactory
  e_apiMonitoring -->|"Current profile and audience reach [in-process]"| e_apiAgentAuthority
  e_apiMonitoring -->|"Admits durable manual evaluations [job queue]"| e_wkMonitoring
  e_apiMonitoring -->|"Projects followed findings into the existing Inbox without private assessment…"| e_apiNotify
  e_apiMcp -->|"Monitoring tools and bounded initial priority digest with the caller's bearer…"| e_apiMonitoring
  e_apiMcp -->|"Foundation tools call the REST API over loopback with the caller's bearer [HTTP]"| e_apiAppFactory
  e_apiMcp -->|"OAuth 2.1 access tokens [in-process]"| e_apiAuthProviders
  e_apiMcp -->|"PAT authentication [in-process]"| e_apiPatResolver
  e_apiMcp -->|"Resolves the caller's stack and reads approved skill packages [in-process]"| e_apiMarketplaceServer
  e_apiMcp -->|"Checks external skill version approval on every catalog and file request…"| e_apiConfig
  e_apiMcp -->|"Constrained SELECT for /api/mcp/query-table [DuckDB]"| e_analytics
  e_apiMcp -->|"Substitutes the table's access policy in the per-table SELECT [in-process]"| e_apiPolicies
  e_apiMcp -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiMcpSources -->|"Introspects and calls upstream tools [in-process]"| e_apiMcpConnector
  e_apiMcpSources -->|"Consumes a one-time Slack posting permit for the approved chat call…"| e_coordination
  e_apiMcpSources -->|"Registers passthrough tools [in-process]"| e_apiMcp
  e_apiMcpSources -->|"Per-user source secrets and OAuth tokens [in-process]"| e_apiConfig
  e_apiMcpSources -->|"mcp_sources, tool_registry, tool grants and source status [SQL]"| e_appState
  e_apiMcpConnector -->|"Lists and calls tools [MCP over stdio, HTTP or SSE]"| e_externalMcpServers
  e_apiMcpConnector -->|"Authorization-server discovery, token exchange and refresh [OAuth 2.1]"| e_externalMcpServers
  e_apiMcpConnector -->|"SSRF-safe client for OAuth discovery, registration and token exchange…"| e_apiEgressSafety
  e_apiMcpConnector -->|"Materialized tool results as extract.duckdb and parquet [File]"| e_extracts
  e_apiMcpConnector -->|"mcp_sources, tool_registry and per-user OAuth tokens [SQL]"| e_appState
  e_apiMcpConnector -->|"Runs keboola-mcp-server with the connection's token in its environment [MCP…"| e_keboola
  e_apiMcpConnector -->|"uv fetches the pinned keboola-mcp-server on first use [HTTPS]"| e_packageIndex
  e_apiMcp -->|"Page, Space and agent content grant tools using the caller's bearer [HTTP]"| e_apiArtifactKnowledgeSpaces
  e_apiWorkflows -->|"Reads whether a connection is enabled, granted and connected, and probes it…"| e_apiMcpSources
  e_apiWorkflows -->|"Sends workflow call actions (Linear, Slack) through the connected MCP source…"| e_apiMcpConnector
  e_apiArtifactsLiveData -->|"Runs viewer-mode MCP tool fetches and the MCP inputs of certified query…"| e_apiMcpSources
  e_apiMarketplaceServer -->|"Narrows an agent caller to its scope [in-process]"| e_apiAgentAuthority
  e_apiMcp -->|"data_app_agent_info, data_app_views_list, data_app_view_read and…"| e_apiDataAppViews
  e_apiChatClient -->|"Runnable agents and agent memories [HTTPS]"| e_apiAgentsApi
  e_apiMcp -->|"Scopes the graph tools [in-process]"| e_apiSharepointAccess
  e_apiMcp -->|"knowledge_repository_search, _read and _links, listed only where the caller…"| e_apiKnowledgeRepository
  e_apiMcp -->|"shared_with_me, shared_knowledge_search and _read, listed only for a caller…"| e_apiSharedKnowledge
  e_apiAgentsApi -->|"A Settings Change of an agent's parent agent, Unit, backup or led unit…"| e_apiPeople
  e_apiMcp -->|"directory_person and directory_unit, listed only while the directory switch is…"| e_apiDirectory
  e_apiMcp -->|"directory_search, directory_units, directory_groups, directory_group…"| e_apiPeople
  e_apiMcpSources -->|"Switches prepared numbers off when the person disconnects a source [in-process]"| e_apiArtifactsPreparedNumbers
  e_apiMcp -->|"brain_score_sets_list, brain_score_run_show and brain_score_compare over…"| e_apiBrainScore
  e_gwChatManager -->|"Mints the capture context at turn admission, writes the instructions into the…"| e_apiStandingInstructions
  e_gwAgentSessions -->|"Flushes the broker usage ledger before reporting an agent's monthly usage…"| e_apiBroker
  e_gwChatChannels -->|"The channel agent's own resolved authority [in-process]"| e_apiAgentAuthority
  e_gwChatManager -->|"Checks the token budget [in-process]"| e_apiBroker
  e_gwProvider -->|"Mints the engine session token; consumes the broker's run-budget refusal…"| e_apiBroker
  e_gwToolRuntime -->|"Calls the agent's Agnes MCP tools with the run session's credential [HTTP]"| e_apiMcp
  e_wkMonitoring -->|"Selected profile and current audience intersection [in-process]"| e_apiAgentAuthority
  e_wkPersonalAgent -->|"Reads the person's standing instructions for the wake's system prompt, copying…"| e_apiStandingInstructions
  e_wkMemoryChecks -->|"Check turns, drafting and grading are labelled memory_check_run…"| e_apiBroker
  e_cliMcp -->|"Passthrough tools and the caller's own source credentials [HTTPS]"| e_apiMcpSources
  e_cliAgents -->|"Agent profiles, triggers, memories and schedules [HTTPS]"| e_apiAgentsApi
  e_cliAgents -->|"Indicator set management, evaluations and personal attention state [HTTPS]"| e_apiMonitoring
  e_cliAdminData -->|"MCP sources and tool grants [HTTPS]"| e_apiMcpSources
  e_spaPersonal -->|"Home's followed indicators, saved assessments and finding actions [HTTPS]"| e_apiMonitoring
  e_spaAdminData -->|"MCP sources and tool grants [HTTPS]"| e_apiMcpSources
  e_spaAdminData -->|"Agent inventory, token revocation and deletion [HTTPS]"| e_apiAgentsApi
  e_spaCatalog -->|"MCP sources and passthrough [HTTPS]"| e_apiMcpSources
  e_spaPersonal -->|"Agent memories, schedules and the agent panel read model [HTTPS]"| e_apiAgentsApi
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef ephemeral fill:#6a1b9a,stroke:#4a126b,color:#ffffff,stroke-dasharray:5 4
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_spaAdminData,e_spaCatalog,e_spaPersonal,e_apiAppFactory,e_apiConfig,e_apiEgressSafety,e_apiAudit,e_apiAuthProviders,e_apiPatResolver,e_apiAccess,e_apiDirectory,e_apiPeople,e_apiRepoFactory,e_apiPolicies,e_apiCatalog,e_apiSourceConnections,e_apiSharepointAccess,e_apiKnowledgeRepositoryGit,e_apiSharedKnowledge,e_apiBrainScore,e_apiKnowledgeRepository,e_apiMonitoring,e_apiConversationalAgents,e_apiAgentsApi,e_apiStandingInstructions,e_apiBuilders,e_apiBroker,e_apiAgentAuthority,e_apiMcp,e_apiMcpSources,e_apiMcpConnector,e_apiArtifactKnowledgeSpaces,e_apiWorkflows,e_apiArtifactsLiveData,e_apiArtifactsPreparedNumbers,e_apiStackApi,e_apiMarketplaceServer,e_apiDataApps,e_apiDataAppViews,e_apiLlmObservability,e_apiProductEvents,e_apiNotify,e_apiWalletAccess,e_apiChatClient,e_gwAgentSessions,e_gwChatManager,e_gwChatChannels,e_gwProvider,e_gwAgentRuns,e_gwToolRuntime,e_gwTurnHandoff,e_wkPersonalAgent,e_wkLlmClient,e_wkMonitoring,e_wkMemoryCapture,e_wkMemoryChecks,e_cliMcp,e_cliAgents,e_cliAdminData component
  class e_appState,e_extracts,e_analytics datastore
  class e_computer,e_sandbox ephemeral
  class e_keboola,e_anthropic,e_vertex,e_openaiApi,e_openaiCompat,e_llmDispatcher,e_llmGateway,e_gitHosts,e_packageIndex,e_externalMcpServers,e_otlpCollector,e_clientApp,e_edgeIdentityProxy,e_mcpClients external
  class e_coordination infra
```

### role: api › Artifacts

Components of `api` in the group Artifacts.

```mermaid
flowchart LR
  e_gcp["Google Cloud<br/>[Software System]"]
  e_jira["Atlassian Jira<br/>[Software System]"]
  e_searchModels["Search model server<br/>[Software System]"]
  e_objectStore["Object store<br/>[Software System]"]
  e_smtpRelay["SMTP relay<br/>[Software System]"]
  e_publicWeb["Public web sites<br/>[Software System]"]
  e_replyMailbox["Reply mailbox<br/>[Software System]"]
  e_webhookReceivers["Webhook receivers<br/>[Software System]"]
  e_otlpCollector["OTLP collector<br/>[Software System]"]
  e_clientApp["Client application<br/>[Software System]"]
  e_appleAssociatedDomains["Apple associated domains CDN<br/>[Software System]"]
  e_confluence["Atlassian Confluence<br/>[Software System]"]
  e_spaAdminData["Admin pages for data, sources, agents and tokens<br/>[Component in Web SPA: React]"]
  e_spaArtifacts["Artifacts pages<br/>[Component in Web SPA: React]"]
  e_spaWorkflows["Workflow pages<br/>[Component in Web SPA: React]"]
  e_spaPersonal["Personal pages<br/>[Component in Web SPA: React]"]
  e_apiConfig["Runtime configuration, switches and secrets<br/>[Component in role: api: Python]"]
  e_apiPatResolver["Caller resolution<br/>[Component in role: api: Python]"]
  e_apiAccess["Access gates<br/>[Component in role: api: Python]"]
  e_apiGrants["Grant resolution<br/>[Component in role: api: Python]"]
  e_apiRepositories["App-state repositories<br/>[Component in role: api: Python, SQLAlchemy, DuckDB]"]
  e_apiQuery["Query API<br/>[Component in role: api: FastAPI, DuckDB]"]
  e_apiRemoteEngines["Remote engines<br/>[Component in role: api: Python]"]
  e_apiPolicies["Table access policies<br/>[Component in role: api: Python, DuckDB]"]
  e_apiSourceAccess["BigQuery enforcement modes<br/>[Component in role: api: Python]"]
  e_apiCollectionsApi["Collections and fact graph API<br/>[Component in role: api: FastAPI]"]
  e_apiKnowledgeSearch["Knowledge search<br/>[Component in role: api: Python, Postgres FTS]"]
  e_apiMcp["MCP server<br/>[Component in role: api: Python, MCP]"]
  e_apiMcpSources["MCP sources<br/>[Component in role: api: FastAPI, MCP]"]
  e_apiMcpConnector["Universal MCP connector<br/>[Component in role: api: Python, MCP]"]
  e_apiStackApi["Stack and library API<br/>[Component in role: api: FastAPI]"]
  e_apiMarketplaceApi["Marketplace and Store API<br/>[Component in role: api: FastAPI]"]
  e_apiStore["Store guardrails<br/>[Component in role: api: Python]"]
  e_apiDataApps["Hosted data apps<br/>[Component in role: api: FastAPI]"]
  e_apiProductEvents["Product events<br/>[Component in role: api: Python]"]
  e_apiNotify["Notifications and operator mirrors<br/>[Component in role: api: Python]"]
  e_apiVoice["Voice calls<br/>[Component in role: api: Python]"]
  e_apiWeb["Web pages<br/>[Component in role: api: FastAPI, Jinja2]"]
  e_apiChatClient["Chat browser client<br/>[Component in role: api: TypeScript (React)]"]
  e_gwChatApi["Chat API<br/>[Component in role: gateway: FastAPI, WebSocket]"]
  e_gwContributedChannels["Contributed channels and Collaborative Sessions<br/>[Component in role: gateway: FastAPI, Python]"]
  e_gwArtifactChat["Ask Agnes in artifacts<br/>[Component in role: gateway: Python]"]
  e_wkRuntime["Job runtime<br/>[Component in role: worker: Python]"]
  e_wkPersonalAgent["Personal artifact agent<br/>[Component in role: worker: Python]"]
  e_wkWorkflowWatcher["Workflow watcher<br/>[Component in role: worker: Python]"]
  e_wkDeliveries["Outbound deliveries<br/>[Component in role: worker: Python, HTTPS]"]
  e_wkMirror["Object store and distribution mirror<br/>[Component in role: worker: Python, S3]"]
  e_wkLlmClient["LLM extraction client<br/>[Component in role: worker: Python]"]
  e_wkMonitoring["Indicator evaluation<br/>[Component in role: worker: Python, LLM]"]
  e_wkArtifactsJobs["Artifacts maintenance jobs<br/>[Component in role: worker: Python]"]
  e_wkBrainPages["Brain pages<br/>[Component in role: worker]"]
  e_appsRunner["apps-runner<br/>[Container in Agnes: Python]"]
  e_fetchSqlRunner["Artifact fetch SQL runner<br/>[Container in Agnes: Python, DuckDB]"]
  e_sheetEngineWorker["Sheet engine worker<br/>[Container in Agnes: Python, IronCalc]"]
  e_coordination["Coordination backend<br/>[Container in Agnes: in-process #124; Redis]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_stateDisk[("Instance data disk<br/>[Container in Agnes: Filesystem]")]
  e_cliPublish["Publishing commands<br/>[Component in agnes CLI: Python]"]
  e_cliAdminContent["Admin commands for content and observability<br/>[Component in agnes CLI: Python]"]
  subgraph b2["Agnes"]
    subgraph b1["role: api"]
      subgraph b3["Artifacts"]
        e_apiArtifactKnowledgeSpaces["Artifact knowledge spaces<br/>[Component: FastAPI, Python]"]
        e_apiRender["Render service<br/>[Component: FastAPI, Python]"]
        e_apiArtifacts["Artifacts API<br/>[Component: FastAPI]"]
        e_apiWorkflows["Workflows API<br/>[Component: FastAPI]"]
        e_apiArtifactsReader["Artifacts reader host<br/>[Component: FastAPI]"]
        e_apiArtifactsService["Artifacts service<br/>[Component: Python]"]
        e_apiArtifactsSharing["Artifacts sharing<br/>[Component: Python]"]
        e_apiArtifactsLiveData["Artifacts live data<br/>[Component: Python, DuckDB]"]
        e_apiArtifactsPreparedNumbers["Prepared numbers<br/>[Component: Python]"]
        e_apiArtifactsBlobStore["Artifacts blob store<br/>[Component: Python, S3]"]
        e_apiSearchModelClient["Search model client<br/>[Component: Python, httpx]"]
        e_apiSheetEngine["Sheet engine<br/>[Component: Python, IronCalc]"]
        e_apiContentSystems["Content systems<br/>[Component: Python]"]
      end
    end
  end
  e_clientApp -->|"Signed webhook deliveries that start a live workflow run [HTTPS + HMAC]"| e_apiWorkflows
  e_jira -->|"Signed issue-created webhooks that start a live workflow run [HTTPS + HMAC]"| e_apiWorkflows
  e_apiCollectionsApi -->|"Publishes a Library .html or .md file as an artifact [in-process]"| e_apiArtifactsService
  e_apiArtifacts -->|"Editor assistant turn on the configured provider [in-process]"| e_wkLlmClient
  e_apiArtifacts -->|"Publishes, versions, comments, decisions, watches and settings; creates a…"| e_apiArtifactsService
  e_apiArtifacts -->|"Composes readable pages and Space memberships into the knowledge bundle…"| e_apiArtifactKnowledgeSpaces
  e_apiArtifactKnowledgeSpaces -->|"Builds and publishes page versions through the shared author and blob protocol…"| e_apiArtifactsService
  e_apiArtifactsService -->|"Checks explicit content editing grants and publishes additional page versions…"| e_apiArtifactKnowledgeSpaces
  e_apiArtifactKnowledgeSpaces -->|"Current parent permissions, independent member access and human-owner…"| e_apiAccess
  e_apiArtifactKnowledgeSpaces -->|"Pages, immutable revisions, Space membership, agent content editing grants and…"| e_apiRepositories
  e_apiArtifactKnowledgeSpaces -->|"Reads additional page content; stores, range-reads and deletes…"| e_apiArtifactsBlobStore
  e_apiMcp -->|"Page, Space and agent content grant tools using the caller's bearer [HTTP]"| e_apiArtifactKnowledgeSpaces
  e_apiWorkflows -->|"Creates the workflow Artifact and its versions; the version row is written in…"| e_apiArtifactsService
  e_apiWorkflows -->|"Workflow definitions, activations, runs, approvals and receipts [SQL]"| e_appState
  e_apiWorkflows -->|"Artifact level checks: Reader to show, Editor to save a version [in-process]"| e_apiAccess
  e_apiWorkflows -->|"Tells owners, deputies and new owners about consents, deputy actions and…"| e_apiNotify
  e_apiWorkflows -->|"Reads whether a connection is enabled, granted and connected, and probes it…"| e_apiMcpSources
  e_apiArtifactsService -->|"Pauses a trashed workflow and refuses to delete or purge what an activation…"| e_apiWorkflows
  e_apiWorkflows -->|"Sends the email of an approved email.send step in the named sender's name [SMTP]"| e_smtpRelay
  e_apiWorkflows -->|"Reads the direct replies to a sent workflow email, read-only (EXAMINE…"| e_replyMailbox
  e_apiWorkflows -->|"Sends workflow call actions (Linear, Slack) through the connected MCP source…"| e_apiMcpConnector
  e_apiWorkflows -->|"Runs a workflow's fixed agnes.query statement as the workflow owner through…"| e_apiQuery
  e_apiWorkflows -->|"Places an approved phone.call through the voice service and observes, cancels…"| e_apiVoice
  e_apiWorkflows -->|"Reads the pages of a workflow's web.fetch step from its bound domains, over…"| e_publicWeb
  e_apiWorkflows -->|"Starts the one granted service app job of an app.run_job step with its step…"| e_apiDataApps
  e_apiWorkflows -->|"Searches one pinned collection as the workflow owner for…"| e_apiKnowledgeSearch
  e_apiArtifacts -->|"Queues an admin-triggered GC [job queue]"| e_wkArtifactsJobs
  e_apiArtifacts -->|"Usage telemetry test send [HTTPS]"| e_otlpCollector
  e_apiArtifacts -->|"Embeds a search query and re-ranks the best artifacts the caller may read…"| e_apiSearchModelClient
  e_apiArtifacts -->|"Creates, imports, edits, reads and renders Sheet workbooks in a limited child…"| e_apiSheetEngine
  e_apiSheetEngine -->|"Starts one per operation; request and workbook in as files in a private…"| e_sheetEngineWorker
  e_apiSearchModelClient -->|"Embedding and re-ranking requests from separate worker processes that keep…"| e_searchModels
  e_apiSearchModelClient -->|"Reads the search model API key from the vault on every call [SQL]"| e_appState
  e_apiArtifacts -->|"Artifacts tables, and the editor assistant's per-day spend reservations [SQL]"| e_appState
  e_apiArtifacts -->|"Uploads design-system bundle versions; probes the store; reads the evidence of…"| e_apiArtifactsBlobStore
  e_apiArtifacts -->|"OAuth consent and token exchange, accessible resources and identity, or an API…"| e_confluence
  e_apiArtifacts -->|"Reads data manifests and snapshots; queues a shared refresh; summarises a…"| e_apiArtifactsLiveData
  e_apiArtifacts -->|"Lists who is reading an artifact page from the live-cursor rooms and applies a…"| e_apiArtifactsReader
  e_apiArtifacts -->|"Suggests a summary on request, sends the telemetry test batch, reads and…"| e_wkArtifactsJobs
  e_apiArtifacts -->|"One-time reader embed and editor preview codes and per-user rate windows…"| e_coordination
  e_apiArtifacts -->|"Owner and admin checks under the Reader, Commenter and Editor role model…"| e_apiAccess
  e_apiRender -->|"Builds the render image and runs one render job [HTTP]"| e_appsRunner
  e_apiRender -->|"Render jobs, findings and screenshots [SQL]"| e_appState
  e_apiRender -->|"Stores single-use render grants [in-process or Redis]"| e_coordination
  e_apiRender -->|"Reads each traced number's stored result again under the caller's current…"| e_apiArtifactsLiveData
  e_apiArtifactsReader -->|"Redeems a render grant and holds a render-bound asset token only while the job…"| e_apiRender
  e_apiRender -->|"Takes one artifact preview screenshot at a time and asks for a recycle after a…"| e_appsRunner
  e_apiArtifactsReader -->|"Redeems an identity-less preview grant; preview-bound data and asset tokens…"| e_apiRender
  e_apiArtifactsService -->|"Queues a preview after a live publish or head pin, and cancels previews and…"| e_apiRender
  e_apiArtifactsReader -->|"Audience, secrets and the design kit; renders a working-copy preview with the…"| e_apiArtifactsService
  e_apiArtifactsReader -->|"Serves live data, queues a refresh and streams a per-reader open in one…"| e_apiArtifactsLiveData
  e_apiArtifactsReader -->|"Similar sections: Nearby at section level under the reader's list filters…"| e_apiArtifacts
  e_apiArtifactsReader -->|"Reads current curation and bounded hierarchy snapshots using reader-host…"| e_apiArtifactKnowledgeSpaces
  e_apiArtifactsReader -->|"Resolves the PAT a CLI or agent reader presents; checks PAT expiry and session…"| e_apiPatResolver
  e_appleAssociatedDomains -->|"Fetches the app association file, no sign-in [HTTPS]"| e_apiArtifactsReader
  e_apiArtifactsReader -->|"push.apns team id and topic for the app association file [in-process]"| e_apiConfig
  e_apiArtifactsReader -->|"Streams head documents and, by byte range, stored assets [S3]"| e_objectStore
  e_apiArtifactsReader -->|"Reader-session end markers, view-as epochs and the spending of embed, preview…"| e_coordination
  e_apiArtifactsReader -->|"Artifacts, comments, shares, reader sessions, the asset references of each…"| e_appState
  e_apiArtifactsReader -->|"Guest sign-in codes and links [SMTP]"| e_smtpRelay
  e_apiArtifactsReader -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiArtifactsService -->|"Writes and streams version blobs; presigns raw downloads [in-process]"| e_apiArtifactsBlobStore
  e_apiArtifactsService -->|"Resolves and pins a version's content system [in-process]"| e_apiContentSystems
  e_apiArtifactsService -->|"Validates a version's queries.json at publish; runs new or changed shared-mode…"| e_apiArtifactsLiveData
  e_apiArtifactsService -->|"Watches, grants and mention fan-out [in-process]"| e_apiArtifactsSharing
  e_apiArtifactsService -->|"Queues summarize and the security review for each head version [job queue]"| e_wkArtifactsJobs
  e_apiArtifactsService -->|"Owner change webhooks [job queue]"| e_wkDeliveries
  e_apiArtifactsService -->|"Drafts decision suggestions [in-process]"| e_wkLlmClient
  e_apiArtifactsService -->|"Mention and decision notifications [in-process]"| e_apiNotify
  e_apiArtifactsService -->|"Artifacts, versions, threads, decisions, links and card thumbnail copies [SQL]"| e_appState
  e_apiArtifactsService -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiArtifactsSharing -->|"Grantee, access-request and mention notifications [in-process]"| e_apiNotify
  e_apiArtifactsSharing -->|"Watch digests and relays [job queue]"| e_wkDeliveries
  e_apiArtifactsSharing -->|"Grant notification and guest invitation emails [SMTP]"| e_smtpRelay
  e_apiArtifactsSharing -->|"Signed test POST to a watch channel [HTTPS]"| e_webhookReceivers
  e_apiArtifactsSharing -->|"Grants, access requests, watch channels, watches and guest invitations [SQL]"| e_appState
  e_apiArtifactsSharing -->|"Sends grant and access-request notices to linked Telegram or Slack; delivers a…"| e_wkDeliveries
  e_apiArtifactsLiveData -->|"run_catalog_query with RBAC, policies and engine caps [in-process]"| e_apiQuery
  e_apiArtifactsLiveData -->|"Validates remote references in a manifest [in-process]"| e_apiRemoteEngines
  e_apiArtifactsLiveData -->|"One JSON object per query for shared snapshots [in-process]"| e_apiArtifactsBlobStore
  e_apiArtifactsLiveData -->|"Starts it per run over MCP fetches; typed rows and queries in on stdin…"| e_fetchSqlRunner
  e_apiArtifactsLiveData -->|"Queues artifacts-refresh [job queue]"| e_wkRuntime
  e_apiArtifactsLiveData -->|"Runs viewer-mode MCP tool fetches and the MCP inputs of certified query…"| e_apiMcpSources
  e_apiArtifactsLiveData -->|"Viewer-mode per-reader cache, the single-flight lease of a fetch or certified…"| e_coordination
  e_apiArtifactsLiveData -->|"artifact_data snapshot rows [SQL]"| e_appState
  e_apiArtifactsLiveData -->|"Refuses passthrough BigQuery in shared mode and view-as; withholds rows the…"| e_apiSourceAccess
  e_apiArtifactsLiveData -->|"Re-checks the viewer's table access on every serve [in-process]"| e_apiGrants
  e_apiArtifactsLiveData -->|"Policy revision a cached viewer result is bound to [in-process]"| e_apiPolicies
  e_apiArtifactsLiveData -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiArtifactsLiveData -->|"Tells the owner when a committed shared refresh turns a query over its row cap…"| e_apiNotify
  e_apiArtifactsBlobStore -->|"ObjectStore interface and S3 client [in-process]"| e_wkMirror
  e_apiArtifactsBlobStore -->|"Backend settings and vault-held credentials [in-process]"| e_apiConfig
  e_apiArtifactsBlobStore -->|"Artifact blobs [S3]"| e_objectStore
  e_apiArtifactsBlobStore -->|"Artifact blobs in Cloud Storage [google-cloud-storage]"| e_gcp
  e_apiContentSystems -->|"Parses drafts with the artifact builder's Markdown parser [in-process]"| e_apiArtifactsService
  e_apiContentSystems -->|"Store entities a ref resolves to [SQL]"| e_appState
  e_apiContentSystems -->|"Checks a Store content system is visible to the viewer [in-process]"| e_apiAccess
  e_apiContentSystems -->|"Reads a Store version's payload file [File]"| e_stateDisk
  e_apiStackApi -->|"Sharing a Library item also grants artifact access [in-process]"| e_apiArtifactsSharing
  e_apiMarketplaceApi -->|"Renders content-system skills and lists available systems [in-process]"| e_apiContentSystems
  e_apiStore -->|"Validates content-system payloads [in-process]"| e_apiContentSystems
  e_apiDataApps -->|"Queues an app screenshot after a succeeded deployment, checks the job-bound…"| e_apiRender
  e_apiRender -->|"Takes one app screenshot at a time with a job-bound grant cookie and a ready…"| e_appsRunner
  e_apiRender -->|"Stores and deletes app screenshots under data-app-screenshots/ in the…"| e_objectStore
  e_apiVoice -->|"The agent reads artifacts during a call [in-process]"| e_apiArtifactsService
  e_apiWeb -->|"Artifact attention conditions for the admin dashboard Needs fixing signals…"| e_apiArtifacts
  e_apiWeb -->|"Artifact list, detail and content-system pages [in-process]"| e_apiArtifactsService
  e_apiWeb -->|"Link-preview tags and the anonymous-read rule for a readable link [in-process]"| e_apiArtifactsReader
  e_apiChatClient -->|"Artifact picker and comment folds [HTTPS]"| e_apiArtifacts
  e_apiArtifactsPreparedNumbers -->|"Runs a reader's refresh for a preparation through a private result cache…"| e_apiArtifactsLiveData
  e_apiArtifactsPreparedNumbers -->|"artifact_prepared_consents and artifact_prepared_results (sealed results…"| e_appState
  e_apiArtifactsPreparedNumbers -->|"The switch, the morning window and the vault key that wraps each data key…"| e_apiConfig
  e_apiArtifactsReader -->|"Hands the reader their prepared numbers, switches them off, renders the…"| e_apiArtifactsPreparedNumbers
  e_apiArtifacts -->|"The person's consent from the artifact viewer and their list of reports kept…"| e_apiArtifactsPreparedNumbers
  e_apiMcpSources -->|"Switches prepared numbers off when the person disconnects a source [in-process]"| e_apiArtifactsPreparedNumbers
  e_gwChatApi -->|"Saves a session file as an artifact [in-process]"| e_apiArtifacts
  e_gwChatApi -->|"Checks the workflow designer chat's workflow and the person's Editor level…"| e_apiWorkflows
  e_gwArtifactChat -->|"Reads the published version to ground a selection [in-process]"| e_apiArtifactsService
  e_gwArtifactChat -->|"Previews comment and publish payloads [in-process]"| e_apiArtifacts
  e_gwArtifactChat -->|"Reads the selected queries' results to ground a selection; computes them fresh…"| e_apiArtifactsLiveData
  e_gwArtifactChat -->|"Checks the reader's role on the artifact [in-process]"| e_apiArtifacts
  e_gwContributedChannels -->|"Grants and removes members' editor access to the session artifact [in-process]"| e_apiArtifactsSharing
  e_wkRuntime -->|"artifacts-refresh under a per-artifact lease [in-process]"| e_apiArtifactsLiveData
  e_wkMonitoring -->|"Refreshes and reads authorized numeric snapshots [in-process]"| e_apiArtifactsLiveData
  e_wkMonitoring -->|"Reads shared artifact context under the evaluation authority [in-process]"| e_apiArtifactsService
  e_wkPersonalAgent -->|"Reads the event feed and artifact text, diffs, comments and versions as the…"| e_apiArtifactsService
  e_wkWorkflowWatcher -->|"Validates and saves an inert draft version through the normal update path…"| e_apiWorkflows
  e_wkDeliveries -->|"Watch merge rules and share_notify email and chat sends [in-process]"| e_apiArtifactsSharing
  e_wkBrainPages -->|"Publishes Brain Pages and Brain Spaces with origin brain (access is read live…"| e_apiArtifactsService
  e_wkArtifactsJobs -->|"Deletes and lists artifact objects; reads stored revisions and files and…"| e_apiArtifactsBlobStore
  e_wkArtifactsJobs -->|"Reads version content and records review state; creates the Sheet of an…"| e_apiArtifactsService
  e_wkArtifactsJobs -->|"Writes an imported Confluence database into a Sheet workbook and reads it back…"| e_apiSheetEngine
  e_wkArtifactsJobs -->|"Embeds heading sections of home documents and Pages for semantic search…"| e_apiSearchModelClient
  e_wkRuntime -->|"artifacts-prepare (window, capacity, sweep) and artifacts-prepare-pair, one…"| e_apiArtifactsPreparedNumbers
  e_cliPublish -->|"Artifacts, design systems and content systems [HTTPS]"| e_apiArtifacts
  e_cliPublish -->|"Pages, Space membership and explicit owner-managed agent content editing…"| e_apiArtifactKnowledgeSpaces
  e_cliAdminContent -->|"Artifacts administration [HTTPS]"| e_apiArtifacts
  e_spaWorkflows -->|"Workflows, their versions, readiness, activation, consents, deputies and…"| e_apiWorkflows
  e_spaWorkflows -->|"Searches people to name as deputy or new owner [HTTPS]"| e_apiArtifacts
  e_spaAdminData -->|"Artifacts overview, turning off a public link, retrying failed previews [HTTPS]"| e_apiArtifacts
  e_spaArtifacts -->|"Artifacts, design systems and content systems [HTTPS]"| e_apiArtifacts
  e_spaArtifacts -->|"Page reading, editing and history, plus independently shared Space membership…"| e_apiArtifactKnowledgeSpaces
  e_spaPersonal -->|"Personal artifact agent status, settings, digests and missed-change reports…"| e_apiArtifacts
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef ephemeral fill:#6a1b9a,stroke:#4a126b,color:#ffffff,stroke-dasharray:5 4
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_spaAdminData,e_spaArtifacts,e_spaWorkflows,e_spaPersonal,e_apiConfig,e_apiPatResolver,e_apiAccess,e_apiGrants,e_apiRepositories,e_apiQuery,e_apiRemoteEngines,e_apiPolicies,e_apiSourceAccess,e_apiCollectionsApi,e_apiKnowledgeSearch,e_apiMcp,e_apiMcpSources,e_apiMcpConnector,e_apiArtifactKnowledgeSpaces,e_apiRender,e_apiArtifacts,e_apiWorkflows,e_apiArtifactsReader,e_apiArtifactsService,e_apiArtifactsSharing,e_apiArtifactsLiveData,e_apiArtifactsPreparedNumbers,e_apiArtifactsBlobStore,e_apiSearchModelClient,e_apiSheetEngine,e_apiContentSystems,e_apiStackApi,e_apiMarketplaceApi,e_apiStore,e_apiDataApps,e_apiProductEvents,e_apiNotify,e_apiVoice,e_apiWeb,e_apiChatClient,e_gwChatApi,e_gwContributedChannels,e_gwArtifactChat,e_wkRuntime,e_wkPersonalAgent,e_wkWorkflowWatcher,e_wkDeliveries,e_wkMirror,e_wkLlmClient,e_wkMonitoring,e_wkArtifactsJobs,e_wkBrainPages,e_cliPublish,e_cliAdminContent component
  class e_appState,e_stateDisk datastore
  class e_fetchSqlRunner,e_sheetEngineWorker ephemeral
  class e_gcp,e_jira,e_searchModels,e_objectStore,e_smtpRelay,e_publicWeb,e_replyMailbox,e_webhookReceivers,e_otlpCollector,e_clientApp,e_appleAssociatedDomains,e_confluence external
  class e_appsRunner,e_coordination infra
```

### role: api › Marketplace, store and library

Components of `api` in the group Marketplace, store and library.

```mermaid
flowchart LR
  e_gitHosts["Git hosts<br/>[Software System]"]
  e_webhookReceivers["Webhook receivers<br/>[Software System]"]
  e_spaAdminData["Admin pages for data, sources, agents and tokens<br/>[Component in Web SPA: React]"]
  e_spaAdminStore["Admin pages for the store and marketplaces<br/>[Component in Web SPA: React]"]
  e_spaCatalog["Catalog, connections and docs pages<br/>[Component in Web SPA: React]"]
  e_spaArtifacts["Artifacts pages<br/>[Component in Web SPA: React]"]
  e_apiConfig["Runtime configuration, switches and secrets<br/>[Component in role: api: Python]"]
  e_apiPatResolver["Caller resolution<br/>[Component in role: api: Python]"]
  e_apiAccess["Access gates<br/>[Component in role: api: Python]"]
  e_apiGrants["Grant resolution<br/>[Component in role: api: Python]"]
  e_apiCatalog["Catalog and table metadata API<br/>[Component in role: api: FastAPI, Arrow]"]
  e_apiManifest["Distribution and sync API<br/>[Component in role: api: FastAPI]"]
  e_apiSemanticApi["Semantic layer API<br/>[Component in role: api: FastAPI]"]
  e_apiSharepointAccess["SharePoint read scope<br/>[Component in role: api: Python]"]
  e_apiBuilders["Builder assistants<br/>[Component in role: api: FastAPI]"]
  e_apiAgentAuthority["Agent authority and runs<br/>[Component in role: api: Python]"]
  e_apiMcp["MCP server<br/>[Component in role: api: Python, MCP]"]
  e_apiArtifactsSharing["Artifacts sharing<br/>[Component in role: api: Python]"]
  e_apiContentSystems["Content systems<br/>[Component in role: api: Python]"]
  e_apiInstanceAdmin["Instance admin and operations<br/>[Component in role: api: FastAPI]"]
  e_apiOnboarding["Onboarding and self-service API<br/>[Component in role: api: FastAPI]"]
  e_apiProductEvents["Product events<br/>[Component in role: api: Python]"]
  e_apiNotify["Notifications and operator mirrors<br/>[Component in role: api: Python]"]
  e_apiWeb["Web pages<br/>[Component in role: api: FastAPI, Jinja2]"]
  e_apiChatClient["Chat browser client<br/>[Component in role: api: TypeScript (React)]"]
  e_gwWorkspace["Workspace and profile staging<br/>[Component in role: gateway: Python]"]
  e_wkLlmClient["LLM extraction client<br/>[Component in role: worker: Python]"]
  e_wkMonitoring["Indicator evaluation<br/>[Component in role: worker: Python, LLM]"]
  e_wkMarketplaceSync["Marketplace sync<br/>[Component in role: worker: Python, git]"]
  e_coordination["Coordination backend<br/>[Container in Agnes: in-process #124; Redis]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_stateDisk[("Instance data disk<br/>[Container in Agnes: Filesystem]")]
  e_cliConverge["Init, update and hooks<br/>[Component in agnes CLI: Python]"]
  e_cliStack["Stack, library and marketplace commands<br/>[Component in agnes CLI: Python]"]
  e_cliPublish["Publishing commands<br/>[Component in agnes CLI: Python]"]
  e_cliAdminData["Admin commands for data, access and the instance<br/>[Component in agnes CLI: Python]"]
  e_cliAdminContent["Admin commands for content and observability<br/>[Component in agnes CLI: Python]"]
  subgraph b2["Agnes"]
    subgraph b1["role: api"]
      subgraph b3["Marketplace, store and library"]
        e_apiStackApi["Stack and library API<br/>[Component: FastAPI]"]
        e_apiLibraryModels["Library read models<br/>[Component: Python]"]
        e_apiMarketplaceApi["Marketplace and Store API<br/>[Component: FastAPI]"]
        e_apiMarketplaceServer["Aggregated marketplace server<br/>[Component: FastAPI, git]"]
        e_apiBuiltinMarketplace["Built-in marketplace plugins<br/>[Component: Claude Code plugins]"]
        e_apiStore["Store guardrails<br/>[Component: Python]"]
        e_apiWorkspaceTemplates["Workspace templates and prompts<br/>[Component: Python, Jinja2]"]
      end
    end
  end
  e_apiGrants -->|"Stack-gates every non-admin table check through the caller's data packages…"| e_apiLibraryModels
  e_apiManifest -->|"Which packages are in the caller's stack [in-process]"| e_apiLibraryModels
  e_apiBuilders -->|"Clamps proposed example questions to the package API's limits [in-process]"| e_apiStackApi
  e_apiMcp -->|"Resolves the caller's stack and reads approved skill packages [in-process]"| e_apiMarketplaceServer
  e_apiStackApi -->|"Library rows and stack membership [in-process]"| e_apiLibraryModels
  e_apiStackApi -->|"Sharing a Library item also grants artifact access [in-process]"| e_apiArtifactsSharing
  e_apiStackApi -->|"Content-addressed cover images [File]"| e_stateDisk
  e_apiStackApi -->|"Packages, subscriptions, recipes and grants [SQL]"| e_appState
  e_apiStackApi -->|"Granted plugins for /api/my-stack; invalidates the served marketplace cache…"| e_apiMarketplaceServer
  e_apiStackApi -->|"Library add and remove install Store items and curated plugins [in-process]"| e_apiMarketplaceApi
  e_apiStackApi -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiLibraryModels -->|"Classifies the caller and checks grants [in-process]"| e_apiAccess
  e_apiLibraryModels -->|"Table RBAC [in-process]"| e_apiGrants
  e_apiLibraryModels -->|"Packages, memory domains, grants, subscriptions and agents [SQL]"| e_appState
  e_apiMarketplaceApi -->|"Upload guardrails and the background review [in-process]"| e_apiStore
  e_apiMarketplaceApi -->|"Packages the served per-user marketplace [in-process]"| e_apiMarketplaceServer
  e_apiMarketplaceApi -->|"Sync now in the request process [in-process]"| e_wkMarketplaceSync
  e_apiMarketplaceApi -->|"Store entities [File]"| e_stateDisk
  e_apiMarketplaceApi -->|"Submissions, versions, installs and grants [SQL]"| e_appState
  e_apiMarketplaceApi -->|"Persists a marketplace's git token to the vault overlay [in-process]"| e_apiConfig
  e_apiMarketplaceApi -->|"Review verdict and verification notices to submitters and authors [in-process]"| e_apiNotify
  e_apiMarketplaceApi -->|"Renders content-system skills and lists available systems [in-process]"| e_apiContentSystems
  e_apiMarketplaceServer -->|"PAT from HTTP Basic [in-process]"| e_apiPatResolver
  e_apiMarketplaceServer -->|"Narrows an agent caller to its scope [in-process]"| e_apiAgentAuthority
  e_apiMarketplaceServer -->|"Marketplace clones and the bare-repo cache [File]"| e_stateDisk
  e_apiMarketplaceServer -->|"resource_grants for plugins and Store entities; audit rows [SQL]"| e_appState
  e_apiStore -->|"Validates content-system payloads [in-process]"| e_apiContentSystems
  e_apiStore -->|"Review-in-flight marker; reused dry-run verdicts and the per-user dry-run…"| e_coordination
  e_apiStore -->|"Submissions, verdicts and Store entities [SQL]"| e_appState
  e_apiStore -->|"LLM security review and craft review [in-process]"| e_wkLlmClient
  e_apiStore -->|"Purges blocked bundles; caches cover-image variants [File]"| e_stateDisk
  e_apiWorkspaceTemplates -->|"Lists the caller's skills into CLAUDE.md [in-process]"| e_apiMarketplaceServer
  e_apiWorkspaceTemplates -->|"Metrics rendered into CLAUDE.md [in-process]"| e_apiCatalog
  e_apiWorkspaceTemplates -->|"Clones the template repository [git]"| e_gitHosts
  e_apiWorkspaceTemplates -->|"Template overrides and sync state [SQL]"| e_appState
  e_apiWorkspaceTemplates -->|"Readable semantic models listed in CLAUDE.md [in-process]"| e_apiSemanticApi
  e_apiInstanceAdmin -->|"Store moderation re-runs, blocked-bundle purge and stuck-review reaping…"| e_apiStore
  e_apiOnboarding -->|"Initial workspace template and CLAUDE.md rendering [in-process]"| e_apiWorkspaceTemplates
  e_apiStackApi -->|"HMAC-signed access request POST to the operator's webhook, IP pinned after a…"| e_webhookReceivers
  e_apiWeb -->|"Library, stack, sharing, package and agent read models [in-process]"| e_apiLibraryModels
  e_apiWeb -->|"Store page visibility gate, covers and owner display [in-process]"| e_apiMarketplaceApi
  e_apiChatClient -->|"Saves a chat-built skill to the Store [HTTPS]"| e_apiMarketplaceApi
  e_apiLibraryModels -->|"Scopes Library counts [in-process]"| e_apiSharepointAccess
  e_gwWorkspace -->|"Renders the workspace CLAUDE.md; reads the initial workspace template…"| e_apiWorkspaceTemplates
  e_gwWorkspace -->|"Packages the caller's filtered marketplace for the sandbox [in-process]"| e_apiMarketplaceServer
  e_wkMonitoring -->|"Resolves the evaluator's currently served skill set [in-process]"| e_apiMarketplaceServer
  e_wkMonitoring -->|"Reads authorized evaluator skill content [in-process]"| e_apiMarketplaceApi
  e_wkMarketplaceSync -->|"Copies the bundled marketplace onto the data volume at boot [in-process]"| e_apiBuiltinMarketplace
  e_wkMarketplaceSync -->|"Invalidates the served zip and git caches after a sync [in-process]"| e_apiMarketplaceServer
  e_cliConverge -->|"Applies the initial workspace template with the shared extract and update…"| e_apiWorkspaceTemplates
  e_cliStack -->|"/api/stack, /api/library, /api/my-stack and the share targets (agnes groups…"| e_apiStackApi
  e_cliStack -->|"/api/marketplace and /api/store [HTTPS]"| e_apiMarketplaceApi
  e_cliStack -->|"Clone and fetch of the per-user marketplace [git smart HTTP]"| e_apiMarketplaceServer
  e_cliPublish -->|"Sharing [HTTPS]"| e_apiStackApi
  e_cliPublish -->|"Publishes content systems as Store entities [HTTPS]"| e_apiMarketplaceApi
  e_cliAdminData -->|"Data packages [HTTPS]"| e_apiStackApi
  e_cliAdminContent -->|"Marketplaces, store and contributed skills [HTTPS]"| e_apiMarketplaceApi
  e_spaAdminData -->|"Data packages [HTTPS]"| e_apiStackApi
  e_spaAdminStore -->|"Store moderation, marketplaces and contributed skills [HTTPS]"| e_apiMarketplaceApi
  e_spaCatalog -->|"Data packages, subscriptions and recipes [HTTPS]"| e_apiStackApi
  e_spaArtifacts -->|"Sharing [HTTPS]"| e_apiStackApi
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_spaAdminData,e_spaAdminStore,e_spaCatalog,e_spaArtifacts,e_apiConfig,e_apiPatResolver,e_apiAccess,e_apiGrants,e_apiCatalog,e_apiManifest,e_apiSemanticApi,e_apiSharepointAccess,e_apiBuilders,e_apiAgentAuthority,e_apiMcp,e_apiArtifactsSharing,e_apiContentSystems,e_apiStackApi,e_apiLibraryModels,e_apiMarketplaceApi,e_apiMarketplaceServer,e_apiBuiltinMarketplace,e_apiStore,e_apiWorkspaceTemplates,e_apiInstanceAdmin,e_apiOnboarding,e_apiProductEvents,e_apiNotify,e_apiWeb,e_apiChatClient,e_gwWorkspace,e_wkLlmClient,e_wkMonitoring,e_wkMarketplaceSync,e_cliConverge,e_cliStack,e_cliPublish,e_cliAdminData,e_cliAdminContent component
  class e_appState,e_stateDisk datastore
  class e_gitHosts,e_webhookReceivers external
  class e_coordination infra
```

### role: api › Data apps

Components of `api` in the group Data apps.

```mermaid
flowchart LR
  e_spaCatalog["Catalog, connections and docs pages<br/>[Component in Web SPA: React]"]
  e_apiConfig["Runtime configuration, switches and secrets<br/>[Component in role: api: Python]"]
  e_apiMiddleware["HTTP middleware<br/>[Component in role: api: Python, Starlette]"]
  e_apiQuery["Query API<br/>[Component in role: api: FastAPI, DuckDB]"]
  e_apiBroker["Secret broker<br/>[Component in role: api: FastAPI]"]
  e_apiMcp["MCP server<br/>[Component in role: api: Python, MCP]"]
  e_apiRender["Render service<br/>[Component in role: api: FastAPI, Python]"]
  e_apiWorkflows["Workflows API<br/>[Component in role: api: FastAPI]"]
  e_wkRuntime["Job runtime<br/>[Component in role: worker: Python]"]
  e_wkOrchestrator["SyncOrchestrator<br/>[Component in role: worker: Python, DuckDB]"]
  e_wkExtractContract["Extract contract and remote-attach gate<br/>[Component in role: worker: Python, DuckDB]"]
  e_appsRunner["apps-runner<br/>[Container in Agnes: Python]"]
  e_dataApp["Hosted data app<br/>[Container in Agnes: Docker]"]
  e_coordination["Coordination backend<br/>[Container in Agnes: in-process #124; Redis]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_extracts[("Extracts tree<br/>[Container in Agnes: Filesystem]")]
  e_stateDisk[("Instance data disk<br/>[Container in Agnes: Filesystem]")]
  e_cliMcp["Stdio MCP server<br/>[Component in agnes CLI: Python, MCP]"]
  e_cliPublish["Publishing commands<br/>[Component in agnes CLI: Python]"]
  subgraph b2["Agnes"]
    subgraph b1["role: api"]
      subgraph b3["Data apps"]
        e_apiDataApps["Hosted data apps<br/>[Component: FastAPI]"]
        e_apiDataAppViews["Agent access to data apps<br/>[Component: FastAPI]"]
        e_apiNavPins["Menu pins<br/>[Component: FastAPI]"]
        e_apiDataAppTables["Data app tables write-back<br/>[Component: Python, DuckDB]"]
      end
    end
  end
  e_appsRunner -->|"Reports data-app container lifecycle events for the audit log [HTTP]"| e_apiDataApps
  e_apiMiddleware -->|"Rewrites #lt;slug#gt;.#lt;subdomain#gt; to /apps/#lt;slug#gt; [in-process]"| e_apiDataApps
  e_apiBroker -->|"Data-app control-plane replay [in-process]"| e_apiDataApps
  e_apiWorkflows -->|"Starts the one granted service app job of an app.run_job step with its step…"| e_apiDataApps
  e_apiDataApps -->|"Up, stop, resume, status and logs; starts an App job run by hand [HTTP]"| e_appsRunner
  e_apiDataApps -->|"Queues an app screenshot after a succeeded deployment, checks the job-bound…"| e_apiRender
  e_apiDataApps -->|"Proxies /apps/#lt;slug#gt; and bridges WebSockets [HTTP / WebSocket]"| e_dataApp
  e_apiDataApps -->|"App secrets [in-process]"| e_apiConfig
  e_apiDataApps -->|"Wake lease and last-request touch [in-process or Redis]"| e_coordination
  e_apiDataApps -->|"Bare git repositories of internal-mode apps [git]"| e_stateDisk
  e_apiDataApps -->|"Data app registry and linked apps [SQL]"| e_appState
  e_apiDataApps -->|"App-owned table routes; applies the tables file on deploy [in-process]"| e_apiDataAppTables
  e_apiDataApps -->|"Mounts the agent access routes next to the app routes [in-process]"| e_apiDataAppViews
  e_apiDataAppViews -->|"Reads the app row and its deployed version [in-process]"| e_apiDataApps
  e_apiDataAppViews -->|"Runs a declared view as the principal the caller acts as, through the catalog…"| e_apiQuery
  e_apiDataAppViews -->|"Calls a declared action with a signed X-Agnes-Viewer assertion and the app's…"| e_dataApp
  e_apiDataAppViews -->|"Agent access state: enabled, synced description, allowed agents [SQL]"| e_appState
  e_apiNavPins -->|"Reads the tabs an app declares [in-process]"| e_apiDataAppViews
  e_apiNavPins -->|"Pins [SQL]"| e_appState
  e_apiMcp -->|"data_app_agent_info, data_app_views_list, data_app_view_read and…"| e_apiDataAppViews
  e_apiDataAppTables -->|"Atomic publish [in-process]"| e_wkExtractContract
  e_apiDataAppTables -->|"Rebuilds the source a write left owed [in-process]"| e_wkOrchestrator
  e_apiDataAppTables -->|"Queues data-app-tables-rebuild [job queue]"| e_wkRuntime
  e_apiDataAppTables -->|"Parquet parts and the extract.duckdb view [File]"| e_extracts
  e_apiDataAppTables -->|"Table declarations and audit rows [SQL]"| e_appState
  e_wkRuntime -->|"data-app-tables-rebuild runs the owed view rebuild [in-process]"| e_apiDataAppTables
  e_cliMcp -->|"Data app tools [HTTPS]"| e_apiDataApps
  e_cliMcp -->|"Data app read and action tools [HTTPS]"| e_apiDataAppViews
  e_cliPublish -->|"Hosted data apps [HTTPS]"| e_apiDataApps
  e_cliPublish -->|"agent-info, agent-access, views and actions commands [HTTPS]"| e_apiDataAppViews
  e_spaCatalog -->|"Hosted data apps [HTTPS]"| e_apiDataApps
  e_spaCatalog -->|"Agent access section, and the Ask bar that reads an app through its views…"| e_apiDataAppViews
  e_spaCatalog -->|"Menu pins [HTTPS]"| e_apiNavPins
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef ephemeral fill:#6a1b9a,stroke:#4a126b,color:#ffffff,stroke-dasharray:5 4
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_spaCatalog,e_apiConfig,e_apiMiddleware,e_apiQuery,e_apiBroker,e_apiMcp,e_apiRender,e_apiWorkflows,e_apiDataApps,e_apiDataAppViews,e_apiNavPins,e_apiDataAppTables,e_wkRuntime,e_wkOrchestrator,e_wkExtractContract,e_cliMcp,e_cliPublish component
  class e_appState,e_extracts,e_stateDisk datastore
  class e_dataApp ephemeral
  class e_appsRunner,e_coordination infra
```

### role: api › Admin and observability

Components of `api` in the group Admin and observability.

```mermaid
flowchart LR
  e_googleChat["Google Chat<br/>[Software System]"]
  e_webhookReceivers["Webhook receivers<br/>[Software System]"]
  e_peerAgnes["Peer Agnes instance<br/>[Software System]"]
  e_supportTracker["Support tracker<br/>[Software System]"]
  e_issueConnector["Issue Connector<br/>[Software System]"]
  e_otlpCollector["OTLP collector<br/>[Software System]"]
  e_usageReceiver["Usage receiver<br/>[Software System]"]
  e_spaAdminData["Admin pages for data, sources, agents and tokens<br/>[Component in Web SPA: React]"]
  e_spaCatalog["Catalog, connections and docs pages<br/>[Component in Web SPA: React]"]
  e_spaPersonal["Personal pages<br/>[Component in Web SPA: React]"]
  e_apiAppFactory["App factory and process roles<br/>[Component in role: api: Python, FastAPI]"]
  e_apiConfig["Runtime configuration, switches and secrets<br/>[Component in role: api: Python]"]
  e_apiTelemetry["Metrics, logging and debug panels<br/>[Component in role: api: Python, Prometheus]"]
  e_apiAudit["Audit log<br/>[Component in role: api: Python]"]
  e_apiAuthProviders["Sign-in providers<br/>[Component in role: api: Python, OIDC]"]
  e_apiIdentityApi["Users, groups and tokens API<br/>[Component in role: api: FastAPI]"]
  e_apiDirectory["Directory API<br/>[Component in role: api: FastAPI]"]
  e_apiPeople["People API<br/>[Component in role: api: FastAPI]"]
  e_apiRepositories["App-state repositories<br/>[Component in role: api: Python, SQLAlchemy, DuckDB]"]
  e_apiPolicies["Table access policies<br/>[Component in role: api: Python, DuckDB]"]
  e_apiSourceAccess["BigQuery enforcement modes<br/>[Component in role: api: Python]"]
  e_apiManifest["Distribution and sync API<br/>[Component in role: api: FastAPI]"]
  e_apiJiraConnector["Jira connector<br/>[Component in role: api: Python]"]
  e_apiDecisions["Company decisions API<br/>[Component in role: api: FastAPI]"]
  e_apiMonitoring["Monitored indicators<br/>[Component in role: api: FastAPI, Python]"]
  e_apiAgentsApi["Agent profiles API<br/>[Component in role: api: FastAPI]"]
  e_apiStandingInstructions["Standing instructions<br/>[Component in role: api: Python]"]
  e_apiBuilders["Builder assistants<br/>[Component in role: api: FastAPI]"]
  e_apiBroker["Secret broker<br/>[Component in role: api: FastAPI]"]
  e_apiMcp["MCP server<br/>[Component in role: api: Python, MCP]"]
  e_apiWorkflows["Workflows API<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactsReader["Artifacts reader host<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactsService["Artifacts service<br/>[Component in role: api: Python]"]
  e_apiArtifactsSharing["Artifacts sharing<br/>[Component in role: api: Python]"]
  e_apiArtifactsLiveData["Artifacts live data<br/>[Component in role: api: Python, DuckDB]"]
  e_apiStackApi["Stack and library API<br/>[Component in role: api: FastAPI]"]
  e_apiMarketplaceApi["Marketplace and Store API<br/>[Component in role: api: FastAPI]"]
  e_apiStore["Store guardrails<br/>[Component in role: api: Python]"]
  e_apiWorkspaceTemplates["Workspace templates and prompts<br/>[Component in role: api: Python, Jinja2]"]
  e_apiWalletPayments["Agent wallet payments<br/>[Component in role: api: Python, x402]"]
  e_apiVoice["Voice calls<br/>[Component in role: api: Python]"]
  e_apiWeb["Web pages<br/>[Component in role: api: FastAPI, Jinja2]"]
  e_apiChatClient["Chat browser client<br/>[Component in role: api: TypeScript (React)]"]
  e_apiWebAssets["Web UI static assets<br/>[Component in role: api: JavaScript, CSS]"]
  e_gwChatApi["Chat API<br/>[Component in role: gateway: FastAPI, WebSocket]"]
  e_gwAgentSessions["Agent sessions API<br/>[Component in role: gateway: FastAPI, SSE]"]
  e_gwChatManager["ChatManager<br/>[Component in role: gateway: Python]"]
  e_gwAgentRuns["Agent runs<br/>[Component in role: gateway: Python]"]
  e_wkRuntime["Job runtime<br/>[Component in role: worker: Python]"]
  e_wkProductJobs["Agent, support, voice and wallet jobs<br/>[Component in role: worker: Python]"]
  e_wkPersonalAgent["Personal artifact agent<br/>[Component in role: worker: Python]"]
  e_wkWorkflowWatcher["Workflow watcher<br/>[Component in role: worker: Python]"]
  e_wkDeliveries["Outbound deliveries<br/>[Component in role: worker: Python, HTTPS]"]
  e_wkPush["Push delivery<br/>[Component in role: worker: Python, HTTPS]"]
  e_wkKeboola["Keboola connector<br/>[Component in role: worker: Python, DuckDB Keboola extension]"]
  e_wkBigQuery["BigQuery connector<br/>[Component in role: worker: Python, DuckDB BigQuery extension]"]
  e_wkDatabricks["Databricks connector<br/>[Component in role: worker: Python, Statement Execution API]"]
  e_wkSnowflake["Snowflake connector<br/>[Component in role: worker: Python, DuckDB Snowflake extension]"]
  e_wkOrchestrator["SyncOrchestrator<br/>[Component in role: worker: Python, DuckDB]"]
  e_wkAnonymize["Anonymization<br/>[Component in role: worker: Python]"]
  e_wkLlmClient["LLM extraction client<br/>[Component in role: worker: Python]"]
  e_wkMonitoring["Indicator evaluation<br/>[Component in role: worker: Python, LLM]"]
  e_wkMemoryCapture["Corporate memory capture<br/>[Component in role: worker: Python, LLM]"]
  e_wkSessionAnalysis["Session facet analysis<br/>[Component in role: worker: Python, LLM]"]
  e_wkSessionCollector["Session collector<br/>[Component in role: worker: Python]"]
  e_wkGraphRecords["Record Route sweep<br/>[Component in role: worker: Python]"]
  e_wkKnowledgePackaging["Knowledge packaging and digests<br/>[Component in role: worker: Python]"]
  e_wkArtifactsJobs["Artifacts maintenance jobs<br/>[Component in role: worker: Python]"]
  e_scheduler["Scheduler<br/>[Container in Agnes: Python]"]
  e_appsRunner["apps-runner<br/>[Container in Agnes: Python]"]
  e_coordination["Coordination backend<br/>[Container in Agnes: in-process #124; Redis]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_analytics[("Analytics plane<br/>[Container in Agnes: DuckDB #124; DuckLake]")]
  e_stateDisk[("Instance data disk<br/>[Container in Agnes: Filesystem]")]
  e_cliAuth["Sign-in and tokens<br/>[Component in agnes CLI: Python]"]
  e_cliKnowledge["Knowledge, semantics and sources commands<br/>[Component in agnes CLI: Python]"]
  e_cliConverge["Init, update and hooks<br/>[Component in agnes CLI: Python]"]
  e_cliClients["User scope and agent-client adapters<br/>[Component in agnes CLI: Python]"]
  e_cliMcp["Stdio MCP server<br/>[Component in agnes CLI: Python, MCP]"]
  e_cliAdminData["Admin commands for data, access and the instance<br/>[Component in agnes CLI: Python]"]
  e_cliAdminContent["Admin commands for content and observability<br/>[Component in agnes CLI: Python]"]
  e_cliSupport["Status, diagnostics and issues<br/>[Component in agnes CLI: Python]"]
  e_claudeCode["Claude Code workspace<br/>[Container in Analyst workstation: Claude Code]"]
  subgraph b2["Agnes"]
    subgraph b1["role: api"]
      subgraph b3["Admin and observability"]
        e_apiInstanceAdmin["Instance admin and operations<br/>[Component: FastAPI]"]
        e_apiVaultSecrets["Vault secret endpoints<br/>[Component: FastAPI]"]
        e_apiOnboarding["Onboarding and self-service API<br/>[Component: FastAPI]"]
        e_apiUsage["Usage and sessions admin API<br/>[Component: FastAPI]"]
        e_apiSessionTelemetry["Session telemetry and search<br/>[Component: Python]"]
        e_apiSessionPipeline["Session pipeline<br/>[Component: Python]"]
        e_apiLlmObservability["LLM observability and cost<br/>[Component: Python]"]
        e_apiProductEvents["Product events<br/>[Component: Python]"]
        e_apiInstanceMirror["Instance mirror routes<br/>[Component: Python]"]
        e_apiOpsExport["Ops export admin and provisioning<br/>[Component: Python]"]
        e_apiIssues["Issue reports and support mirror<br/>[Component: FastAPI]"]
        e_apiPushDevices["Push devices and notification queue<br/>[Component: FastAPI]"]
        e_apiNotify["Notifications and operator mirrors<br/>[Component: Python]"]
      end
    end
  end
  e_supportTracker -->|"Status changes of mirrored reports [HTTPS + shared secret]"| e_apiIssues
  e_issueConnector -->|"Connector API calls with a token carrying write:issue-connector [HTTPS +…"| e_apiIssues
  e_claudeCode -->|"OTLP logs and traces with a telemetry token [HTTPS]"| e_apiUsage
  e_scheduler -->|"run-* maintenance endpoints [HTTP + bearer]"| e_apiInstanceAdmin
  e_apiAppFactory -->|"Configures OTLP trace export [in-process]"| e_apiLlmObservability
  e_apiTelemetry -->|"OTLP export setup per entry point [in-process]"| e_apiLlmObservability
  e_apiAudit -->|"Retention purges session transcripts [in-process]"| e_apiSessionTelemetry
  e_apiAuthProviders -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiIdentityApi -->|"Purges a deleted user's sessions, usage rows and transcripts [in-process]"| e_apiSessionTelemetry
  e_apiIdentityApi -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiRepositories -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiManifest -->|"Runs the usage processor on an uploaded session [in-process]"| e_apiSessionPipeline
  e_apiDecisions -->|"Confirmation requests, rejections, retirements, routed and drafted decision…"| e_apiNotify
  e_apiAgentsApi -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiStandingInstructions -->|"One record per extraction call [in-process]"| e_apiLlmObservability
  e_apiBuilders -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiBroker -->|"One record per model call; scrubs relayed sandbox OTLP [in-process]"| e_apiLlmObservability
  e_apiMonitoring -->|"Projects followed findings into the existing Inbox without private assessment…"| e_apiNotify
  e_apiMcp -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiWorkflows -->|"Tells owners, deputies and new owners about consents, deputy actions and…"| e_apiNotify
  e_apiArtifactsReader -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiArtifactsService -->|"Mention and decision notifications [in-process]"| e_apiNotify
  e_apiArtifactsService -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiArtifactsSharing -->|"Grantee, access-request and mention notifications [in-process]"| e_apiNotify
  e_apiArtifactsLiveData -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiArtifactsLiveData -->|"Tells the owner when a committed shared refresh turns a query over its row cap…"| e_apiNotify
  e_apiStackApi -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiMarketplaceApi -->|"Review verdict and verification notices to submitters and authors [in-process]"| e_apiNotify
  e_apiInstanceAdmin -->|"Queues analytics-rebuild, knowledge-packaging and other registered kinds [job…"| e_wkRuntime
  e_apiInstanceAdmin -->|"Discovery and test-connection [in-process]"| e_wkBigQuery
  e_apiInstanceAdmin -->|"Discovery, test-connection and the remote extract rebuild on register…"| e_wkKeboola
  e_apiInstanceAdmin -->|"Discovery and extract init on register [in-process]"| e_wkDatabricks
  e_apiInstanceAdmin -->|"Discovery and extract init on register [in-process]"| e_wkSnowflake
  e_apiInstanceAdmin -->|"SLA poll and consistency check [in-process]"| e_apiJiraConnector
  e_apiInstanceAdmin -->|"Runs session processors on the scheduler's call [in-process]"| e_apiSessionPipeline
  e_apiInstanceAdmin -->|"Regenerates knowledge digests on the scheduler's call [in-process]"| e_wkKnowledgePackaging
  e_apiInstanceAdmin -->|"Runs the Record Route sweep at an admin's request [in-process]"| e_wkGraphRecords
  e_apiInstanceAdmin -->|"Prices token usage [in-process]"| e_apiLlmObservability
  e_apiInstanceAdmin -->|"Master-view rebuild after a remote Keboola registration in every role; other…"| e_analytics
  e_apiInstanceAdmin -->|"Server-config overlay, upgrade-freeze marker and queued backend-switch jobs…"| e_stateDisk
  e_apiInstanceAdmin -->|"Support bundle probes the sidecar [HTTP]"| e_appsRunner
  e_apiInstanceAdmin -->|"Registry, policies, jobs, usage and audit [SQL]"| e_appState
  e_apiInstanceAdmin -->|"Validates, probes and compiles access policies at authoring time [in-process]"| e_apiPolicies
  e_apiInstanceAdmin -->|"Gates registry and data-project changes on BigQuery enforcement modes…"| e_apiSourceAccess
  e_apiInstanceAdmin -->|"Store moderation re-runs, blocked-bundle purge and stuck-review reaping…"| e_apiStore
  e_apiInstanceAdmin -->|"Runs the session collector on the scheduler's call [in-process]"| e_wkSessionCollector
  e_apiInstanceAdmin -->|"Rebuilds the master views in the request after a remote Keboola row is…"| e_wkOrchestrator
  e_apiVaultSecrets -->|"Fernet-encrypted system_secrets [in-process]"| e_apiConfig
  e_apiVaultSecrets -->|"Vault rows and audit [SQL]"| e_appState
  e_apiVaultSecrets -->|"Test message to the calling admin: directory lookup, direct message lookup and…"| e_googleChat
  e_apiVaultSecrets -->|"Publishes slack-secrets-changed [in-process or Redis]"| e_coordination
  e_apiOnboarding -->|"Initial workspace template and CLAUDE.md rendering [in-process]"| e_apiWorkspaceTemplates
  e_apiOnboarding -->|"Notification inbox [in-process]"| e_apiNotify
  e_apiOnboarding -->|"CLI login state; the once-a-minute Refresh my access lease [in-process or Redis]"| e_coordination
  e_apiOnboarding -->|"Initial workspace settings in the overlay [File]"| e_stateDisk
  e_apiOnboarding -->|"Onboarding state, prompts, notifications and setup tokens [SQL]"| e_appState
  e_apiOnboarding -->|"Phone-number enrolment call and verification [in-process]"| e_apiVoice
  e_apiOnboarding -->|"Refresh my access marks the caller's Membership Snapshot due now and queues…"| e_wkRuntime
  e_apiUsage -->|"OTLP ingest and session search [in-process]"| e_apiSessionTelemetry
  e_apiUsage -->|"Telemetry ask and facet-model resolution [in-process]"| e_wkLlmClient
  e_apiUsage -->|"Queues session-facets, session-topics-fit and route-compare [job queue]"| e_wkSessionAnalysis
  e_apiUsage -->|"Chat debug, tail and kill on the local ChatManager [in-process]"| e_gwChatManager
  e_apiUsage -->|"Connection test span [HTTPS]"| e_otlpCollector
  e_apiUsage -->|"audit_log, usage, llm_calls, sessions and client telemetry [SQL]"| e_appState
  e_apiUsage -->|"Reads session transcripts, tails a chat run.log, stores the chat LLM key in…"| e_stateDisk
  e_apiUsage -->|"Runs the facets processor on demand; parses transcripts for the sessions…"| e_apiSessionPipeline
  e_apiUsage -->|"Chat cost, OTLP export settings and test span, content-export policy…"| e_apiLlmObservability
  e_apiUsage -->|"One-shot chat tail tickets [in-process or Redis]"| e_coordination
  e_apiSessionTelemetry -->|"Usage projection and telemetry merge [in-process]"| e_apiSessionPipeline
  e_apiSessionTelemetry -->|"Queues client-session-projection [job queue]"| e_wkSessionAnalysis
  e_apiSessionTelemetry -->|"Queues private-session-batch-purge [job queue]"| e_wkSessionAnalysis
  e_apiSessionTelemetry -->|"Searches and purges session transcripts [File]"| e_stateDisk
  e_apiSessionTelemetry -->|"client_sessions and usage rows [SQL]"| e_appState
  e_apiSessionTelemetry -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiSessionPipeline -->|"Verification and facet extraction [in-process]"| e_wkLlmClient
  e_apiSessionPipeline -->|"Facet decisions shared with the chat driver [in-process]"| e_wkSessionAnalysis
  e_apiSessionPipeline -->|"Parses session transcripts [File]"| e_stateDisk
  e_apiSessionPipeline -->|"Processor state, knowledge, usage, usage_turns and telemetry session events…"| e_appState
  e_apiSessionPipeline -->|"Captures memory signals [in-process]"| e_wkMemoryCapture
  e_apiSessionPipeline -->|"Exports stale web-chat sessions to JSONL transcripts [in-process]"| e_gwChatManager
  e_apiSessionPipeline -->|"Records product events [in-process]"| e_apiProductEvents
  e_apiLlmObservability -->|"Anonymizes exported content [in-process]"| e_wkAnonymize
  e_apiLlmObservability -->|"Trace export [HTTPS]"| e_otlpCollector
  e_apiLlmObservability -->|"llm_calls ledger and conversation-owned llm_call_intents [SQL]"| e_appState
  e_apiProductEvents -->|"Product events outbox, delivery state and MCP client names [SQL]"| e_appState
  e_apiProductEvents -->|"Test send [HTTPS]"| e_usageReceiver
  e_apiProductEvents -->|"The switch, the settings and the receiver's vault secrets [in-process]"| e_apiConfig
  e_peerAgnes -->|"A target's mirror reads export pages [HTTPS + scoped service account token]"| e_apiInstanceMirror
  e_apiInstanceMirror -->|"Reads settled, eligible sessions and Brain rows; mirror status, samples and…"| e_appState
  e_apiInstanceMirror -->|"Queues manual runs and resets as instance-mirror-sync jobs [job queue]"| e_wkRuntime
  e_apiOpsExport -->|"Provisioning marker and run state; the Storage token in the vault; audit [SQL]"| e_appState
  e_apiOpsExport -->|"Writes the ops_export overlay section; reads the switch and settings…"| e_apiConfig
  e_apiOpsExport -->|"Queues the first run and manual runs as ops-export jobs [job queue]"| e_wkRuntime
  e_apiIssues -->|"Mirrors reports and comments to the tracker [in-process]"| e_apiNotify
  e_apiIssues -->|"Support intake and push secrets [in-process]"| e_apiConfig
  e_apiIssues -->|"Attachments and screenshots [File]"| e_stateDisk
  e_apiIssues -->|"issue_reports and comments, issue_triage, issue_responder_moves and…"| e_appState
  e_apiIssues -->|"Queues an issue-triage job with each new report while a rubric is on [job queue]"| e_wkProductJobs
  e_apiPushDevices -->|"Device bindings, delivery ledger with first opens, the chat card report and…"| e_appState
  e_apiPushDevices -->|"push.apns settings and the push_notifications switch [in-process]"| e_apiConfig
  e_apiPushDevices -->|"Pending-card markers and the registration rate limit [in-process or Redis]"| e_coordination
  e_apiPushDevices -->|"Queues a push-deliver job per device [job queue]"| e_wkPush
  e_apiNotify -->|"enqueue_push entry point for push notifications [in-process]"| e_apiPushDevices
  e_apiNotify -->|"Requests a push-inbox-drain job after an Inbox change [job queue]"| e_wkPush
  e_apiNotify -->|"Publishes notify:{user} [in-process or Redis]"| e_coordination
  e_apiNotify -->|"Sync-failure and issue-report posts to operator webhooks [HTTPS]"| e_webhookReceivers
  e_apiNotify -->|"Files reports and comments with a shared secret [HTTPS]"| e_supportTracker
  e_apiNotify -->|"Inbox rows and delivery markers [SQL]"| e_appState
  e_apiNotify -->|"Reads report files to send; stores attachments fetched from the tracker [File]"| e_stateDisk
  e_apiNotify -->|"Support intake URL, secret and cutover settings [in-process]"| e_apiConfig
  e_apiWalletPayments -->|"Owner notices [in-process]"| e_apiNotify
  e_apiVoice -->|"Call presence notifications [in-process]"| e_apiNotify
  e_apiWeb -->|"Admin dashboard signals [in-process]"| e_apiInstanceAdmin
  e_apiChatClient -->|"Posts web-chat journey timings; loads admin session transcripts [HTTPS]"| e_apiUsage
  e_apiChatClient -->|"Telegram link during onboarding [HTTPS]"| e_apiOnboarding
  e_apiWebAssets -->|"Page scripts call the JSON API with the session cookie [HTTPS]"| e_apiInstanceAdmin
  e_apiPeople -->|"A help_record Needs-you item for the helped person and a…"| e_apiNotify
  e_apiOnboarding -->|"Groups the Activity center leaderboard by Unit when the directory is the…"| e_apiDirectory
  e_apiInstanceAdmin -->|"The admin queue counts open directory_corrections and agents whose owner was…"| e_appState
  e_apiPolicies -->|"Runs job policy writes through the shared admin validation and revision path…"| e_apiInstanceAdmin
  e_gwChatApi -->|"Records product events [in-process]"| e_apiProductEvents
  e_gwAgentSessions -->|"Reconciles run costs and usage from scoped physical call records [in-process]"| e_apiLlmObservability
  e_gwChatManager -->|"Hydrates routed turns from actual call records while preserving known usage…"| e_apiLlmObservability
  e_gwChatManager -->|"Queues a push notification when an answer completes or an approval or question…"| e_apiNotify
  e_gwChatManager -->|"Records product events [in-process]"| e_apiProductEvents
  e_gwAgentRuns -->|"Notifies the owner when a run needs attention [in-process]"| e_apiNotify
  e_wkMonitoring -->|"Updates stable per-person finding notifications [in-process]"| e_apiNotify
  e_wkRuntime -->|"analytics-rebuild materializes the BigQuery extract [in-process]"| e_apiInstanceAdmin
  e_wkRuntime -->|"admin-queue-notifications, sharepoint-crawl-watch, telemetry-identity-watch…"| e_apiNotify
  e_wkProductJobs -->|"Retries undelivered support reports and comments [in-process]"| e_apiNotify
  e_wkProductJobs -->|"Applies fetched support changes through the receiver's code [in-process]"| e_apiIssues
  e_wkPersonalAgent -->|"One trace per wake model call [in-process]"| e_apiLlmObservability
  e_wkPersonalAgent -->|"In-app notification of a message the agent decided to send, or the standard…"| e_apiNotify
  e_wkWorkflowWatcher -->|"One trace per explanation call [in-process]"| e_apiLlmObservability
  e_wkWorkflowWatcher -->|"One in-app notification per person and batch [in-process]"| e_apiNotify
  e_wkDeliveries -->|"In-app notifications for mentions, expiry, agent results and certified queries…"| e_apiNotify
  e_wkLlmClient -->|"One trace per call [in-process]"| e_apiLlmObservability
  e_wkSessionAnalysis -->|"Conversation export records, client-session projection and usage events…"| e_apiSessionTelemetry
  e_wkSessionAnalysis -->|"Mirrors the issue reports it files for recurring tool failures [in-process]"| e_apiNotify
  e_wkArtifactsJobs -->|"Notifies the author of a review verdict [in-process]"| e_apiNotify
  e_cliAuth -->|"Loopback login: /cli/auth/start and /cli/auth/exchange; /api/me; refresh my…"| e_apiOnboarding
  e_cliKnowledge -->|"Documentation and the connector manifest [HTTPS]"| e_apiOnboarding
  e_cliConverge -->|"Server-rendered CLAUDE.md, the initial workspace template, connector params…"| e_apiOnboarding
  e_cliClients -->|"Probes the OTLP ingest endpoint [HTTPS]"| e_apiUsage
  e_cliMcp -->|"Issue tools [HTTPS]"| e_apiIssues
  e_cliAdminData -->|"/api/admin registry, config, jobs, processes and doctor [HTTPS]"| e_apiInstanceAdmin
  e_cliAdminData -->|"Write-only secrets [HTTPS]"| e_apiVaultSecrets
  e_cliAdminData -->|"Support mirror secrets [HTTPS]"| e_apiIssues
  e_cliAdminContent -->|"Activity, telemetry, sessions and usage [HTTPS]"| e_apiUsage
  e_cliAdminContent -->|"Issue reports [HTTPS]"| e_apiIssues
  e_cliAdminContent -->|"Analytics migration and knowledge packaging [HTTPS]"| e_apiInstanceAdmin
  e_cliAdminContent -->|"News and UI preview feedback [HTTPS]"| e_apiOnboarding
  e_cliSupport -->|"Health and doctor [HTTPS]"| e_apiInstanceAdmin
  e_cliSupport -->|"Issue reports [HTTPS]"| e_apiIssues
  e_cliSupport -->|"Notifications and what's new [HTTPS]"| e_apiOnboarding
  e_spaAdminData -->|"Registry, database state and jobs [HTTPS]"| e_apiInstanceAdmin
  e_spaAdminData -->|"Datasource credentials [HTTPS]"| e_apiVaultSecrets
  e_spaAdminData -->|"Live tail of a chat session [WebSocket]"| e_apiUsage
  e_spaCatalog -->|"MCP connect, personal connections and documentation [HTTPS]"| e_apiOnboarding
  e_spaCatalog -->|"Advanced setup guide [HTTPS]"| e_apiInstanceAdmin
  e_spaPersonal -->|"Issue reports [HTTPS]"| e_apiIssues
  e_spaPersonal -->|"Notification inbox [HTTPS]"| e_apiOnboarding
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef container fill:#438dd5,stroke:#2e6295,color:#ffffff
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_spaAdminData,e_spaCatalog,e_spaPersonal,e_apiAppFactory,e_apiConfig,e_apiTelemetry,e_apiAudit,e_apiAuthProviders,e_apiIdentityApi,e_apiDirectory,e_apiPeople,e_apiRepositories,e_apiPolicies,e_apiSourceAccess,e_apiManifest,e_apiJiraConnector,e_apiDecisions,e_apiMonitoring,e_apiAgentsApi,e_apiStandingInstructions,e_apiBuilders,e_apiBroker,e_apiMcp,e_apiWorkflows,e_apiArtifactsReader,e_apiArtifactsService,e_apiArtifactsSharing,e_apiArtifactsLiveData,e_apiStackApi,e_apiMarketplaceApi,e_apiStore,e_apiWorkspaceTemplates,e_apiInstanceAdmin,e_apiVaultSecrets,e_apiOnboarding,e_apiUsage,e_apiSessionTelemetry,e_apiSessionPipeline,e_apiLlmObservability,e_apiProductEvents,e_apiInstanceMirror,e_apiOpsExport,e_apiIssues,e_apiPushDevices,e_apiNotify,e_apiWalletPayments,e_apiVoice,e_apiWeb,e_apiChatClient,e_apiWebAssets,e_gwChatApi,e_gwAgentSessions,e_gwChatManager,e_gwAgentRuns,e_wkRuntime,e_wkProductJobs,e_wkPersonalAgent,e_wkWorkflowWatcher,e_wkDeliveries,e_wkPush,e_wkKeboola,e_wkBigQuery,e_wkDatabricks,e_wkSnowflake,e_wkOrchestrator,e_wkAnonymize,e_wkLlmClient,e_wkMonitoring,e_wkMemoryCapture,e_wkSessionAnalysis,e_wkSessionCollector,e_wkGraphRecords,e_wkKnowledgePackaging,e_wkArtifactsJobs,e_cliAuth,e_cliKnowledge,e_cliConverge,e_cliClients,e_cliMcp,e_cliAdminData,e_cliAdminContent,e_cliSupport component
  class e_claudeCode container
  class e_appState,e_analytics,e_stateDisk datastore
  class e_googleChat,e_webhookReceivers,e_peerAgnes,e_supportTracker,e_issueConnector,e_otlpCollector,e_usageReceiver external
  class e_scheduler,e_appsRunner,e_coordination infra
```

### role: api › Wallet and voice

Components of `api` in the group Wallet and voice.

```mermaid
flowchart LR
  e_geminiLive["Gemini Live API<br/>[Software System]"]
  e_externalMcpServers["Upstream MCP servers<br/>[Software System]"]
  e_twilio["Twilio<br/>[Software System]"]
  e_smtpRelay["SMTP relay<br/>[Software System]"]
  e_evmChain["EVM chain (Base)<br/>[Software System]"]
  e_x402Network["x402 merchants and discovery<br/>[Software System]"]
  e_spaWallet["Wallet pages<br/>[Component in Web SPA: React]"]
  e_apiConfig["Runtime configuration, switches and secrets<br/>[Component in role: api: Python]"]
  e_apiAgentAuthority["Agent authority and runs<br/>[Component in role: api: Python]"]
  e_apiWorkflows["Workflows API<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactsService["Artifacts service<br/>[Component in role: api: Python]"]
  e_apiOnboarding["Onboarding and self-service API<br/>[Component in role: api: FastAPI]"]
  e_apiNotify["Notifications and operator mirrors<br/>[Component in role: api: Python]"]
  e_gwAgentRuns["Agent runs<br/>[Component in role: gateway: Python]"]
  e_gwVoice["Voice call endpoints<br/>[Component in role: gateway: FastAPI, WebSocket]"]
  e_wkProductJobs["Agent, support, voice and wallet jobs<br/>[Component in role: worker: Python]"]
  e_wkLlmClient["LLM extraction client<br/>[Component in role: worker: Python]"]
  e_coordination["Coordination backend<br/>[Container in Agnes: in-process #124; Redis]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_cliAgents["Agents, chat and wallet commands<br/>[Component in agnes CLI: Python]"]
  e_cliAdminContent["Admin commands for content and observability<br/>[Component in agnes CLI: Python]"]
  subgraph b2["Agnes"]
    subgraph b1["role: api"]
      subgraph b3["Wallet and voice"]
        e_apiWalletApi["Agent wallet API<br/>[Component: FastAPI]"]
        e_apiWalletPayments["Agent wallet payments<br/>[Component: Python, x402]"]
        e_apiWalletAccess["Paid access adapters<br/>[Component: Python]"]
        e_apiVoice["Voice calls<br/>[Component: Python]"]
      end
    end
  end
  e_apiAgentAuthority -->|"Classifies wallet-access MCP sources [in-process]"| e_apiWalletAccess
  e_apiWorkflows -->|"Places an approved phone.call through the voice service and observes, cancels…"| e_apiVoice
  e_apiOnboarding -->|"Phone-number enrolment call and verification [in-process]"| e_apiVoice
  e_apiWalletApi -->|"Purchases, mandates and reconciliation [in-process]"| e_apiWalletPayments
  e_apiWalletApi -->|"Purchased access and its tool calls [in-process]"| e_apiWalletAccess
  e_apiWalletApi -->|"Wallet signing key and RPC URL [in-process]"| e_apiConfig
  e_apiWalletApi -->|"Wallet and finance tables [SQL]"| e_appState
  e_apiWalletApi -->|"Queues wallet-catalog-sync on demand [job queue]"| e_wkProductJobs
  e_apiWalletPayments -->|"Paid requests, merchant manifests and the discovery catalog [HTTPS]"| e_x402Network
  e_apiWalletPayments -->|"Reads USDC state on Base [JSON-RPC over HTTPS]"| e_evmChain
  e_apiWalletPayments -->|"Purchase-intent consistency check [in-process]"| e_wkLlmClient
  e_apiWalletPayments -->|"Owner notices [in-process]"| e_apiNotify
  e_apiWalletPayments -->|"Manifest refetch claims [in-process or Redis]"| e_coordination
  e_apiWalletPayments -->|"Wallets, mandates, purchases and notices; the operating key [SQL]"| e_appState
  e_apiWalletPayments -->|"Emails owner notices [SMTP]"| e_smtpRelay
  e_apiWalletAccess -->|"Purchases through the wallet service [in-process]"| e_apiWalletPayments
  e_apiWalletAccess -->|"Prepaid-token purchase and balance checks [HTTPS]"| e_x402Network
  e_apiWalletAccess -->|"Tool calls with the purchased credential [MCP over HTTPS]"| e_externalMcpServers
  e_apiWalletAccess -->|"Access credentials and usage [SQL]"| e_appState
  e_apiVoice -->|"Bidirectional audio and text [WebSocket]"| e_geminiLive
  e_apiVoice -->|"Enrolment calls, workflow phone calls with their status callbacks, and…"| e_twilio
  e_apiVoice -->|"The agent reads artifacts during a call [in-process]"| e_apiArtifactsService
  e_apiVoice -->|"Queues the post-call summary and the sweep [job queue]"| e_wkProductJobs
  e_apiVoice -->|"Stop requests and call presence [in-process or Redis]"| e_coordination
  e_apiVoice -->|"voice_calls, phone numbers and vault secrets [SQL]"| e_appState
  e_apiVoice -->|"Call presence notifications [in-process]"| e_apiNotify
  e_gwAgentRuns -->|"Spend mandates for agent runs [in-process]"| e_apiWalletPayments
  e_gwVoice -->|"Bridges the call to a voice session [in-process]"| e_apiVoice
  e_wkProductJobs -->|"Reconciles purchased access [in-process]"| e_apiWalletAccess
  e_wkProductJobs -->|"Wallet reconcile, purchased-access notices and the x402 catalog sync…"| e_apiWalletPayments
  e_wkProductJobs -->|"Voice-call lifecycle, transcript and sweep [in-process]"| e_apiVoice
  e_cliAgents -->|"Wallet allowances, mandates, merchants and purchases [HTTPS]"| e_apiWalletApi
  e_cliAdminContent -->|"Wallet administration [HTTPS]"| e_apiWalletApi
  e_spaWallet -->|"/api/v1/wallet and /api/v1/wallet/finance [HTTPS]"| e_apiWalletApi
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_spaWallet,e_apiConfig,e_apiAgentAuthority,e_apiWorkflows,e_apiArtifactsService,e_apiOnboarding,e_apiNotify,e_apiWalletApi,e_apiWalletPayments,e_apiWalletAccess,e_apiVoice,e_gwAgentRuns,e_gwVoice,e_wkProductJobs,e_wkLlmClient,e_cliAgents,e_cliAdminContent component
  class e_appState datastore
  class e_geminiLive,e_externalMcpServers,e_twilio,e_smtpRelay,e_evmChain,e_x402Network external
  class e_coordination infra
```

### role: api › Web UI

Components of `api` in the group Web UI.

```mermaid
flowchart LR
  e_cdnjs["cdnjs<br/>[Software System]"]
  e_spaShell["SPA runtime and typed API client<br/>[Component in Web SPA: React, TanStack Router, openapi-fetch]"]
  e_apiAppFactory["App factory and process roles<br/>[Component in role: api: Python, FastAPI]"]
  e_apiPatResolver["Caller resolution<br/>[Component in role: api: Python]"]
  e_apiAccess["Access gates<br/>[Component in role: api: Python]"]
  e_apiPeople["People API<br/>[Component in role: api: FastAPI]"]
  e_apiSharepointAccess["SharePoint read scope<br/>[Component in role: api: Python]"]
  e_apiAgentsApi["Agent profiles API<br/>[Component in role: api: FastAPI]"]
  e_apiArtifacts["Artifacts API<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactsReader["Artifacts reader host<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactsService["Artifacts service<br/>[Component in role: api: Python]"]
  e_apiLibraryModels["Library read models<br/>[Component in role: api: Python]"]
  e_apiMarketplaceApi["Marketplace and Store API<br/>[Component in role: api: FastAPI]"]
  e_apiInstanceAdmin["Instance admin and operations<br/>[Component in role: api: FastAPI]"]
  e_apiOnboarding["Onboarding and self-service API<br/>[Component in role: api: FastAPI]"]
  e_apiUsage["Usage and sessions admin API<br/>[Component in role: api: FastAPI]"]
  e_gwChatApi["Chat API<br/>[Component in role: gateway: FastAPI, WebSocket]"]
  e_gwVoice["Voice call endpoints<br/>[Component in role: gateway: FastAPI, WebSocket]"]
  e_coordination["Coordination backend<br/>[Container in Agnes: in-process #124; Redis]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_cliSharedContracts["CLI and server shared contracts<br/>[Component in agnes CLI: Python]"]
  subgraph b2["Agnes"]
    subgraph b1["role: api"]
      subgraph b3["Web UI"]
        e_apiWeb["Web pages<br/>[Component: FastAPI, Jinja2]"]
        e_apiChatClient["Chat browser client<br/>[Component: TypeScript (React)]"]
        e_apiWebAssets["Web UI static assets<br/>[Component: JavaScript, CSS]"]
      end
    end
  end
  e_apiAppFactory -->|"Mounts static files, the SPA shell and every REST router [in-process]"| e_apiWeb
  e_apiWeb -->|"Resolves the cookie session [in-process]"| e_apiPatResolver
  e_apiWeb -->|"Page gating [in-process]"| e_apiAccess
  e_apiWeb -->|"Library, stack, sharing, package and agent read models [in-process]"| e_apiLibraryModels
  e_apiWeb -->|"Admin dashboard signals [in-process]"| e_apiInstanceAdmin
  e_apiWeb -->|"Artifact attention conditions for the admin dashboard Needs fixing signals…"| e_apiArtifacts
  e_apiWeb -->|"Client capability table [in-process]"| e_cliSharedContracts
  e_apiWeb -->|"Page data [SQL]"| e_appState
  e_apiWeb -->|"Store page visibility gate, covers and owner display [in-process]"| e_apiMarketplaceApi
  e_apiWeb -->|"Artifact list, detail and content-system pages [in-process]"| e_apiArtifactsService
  e_apiWeb -->|"Readable-link slowdown buckets [in-process or Redis]"| e_coordination
  e_apiWeb -->|"Link-preview tags and the anonymous-read rule for a readable link [in-process]"| e_apiArtifactsReader
  e_apiWeb -->|"/admin/prompts links the CodeMirror editor the browser loads [HTTPS]"| e_cdnjs
  e_apiChatClient -->|"Chat WebSocket with last_seq; chat REST; per-user status stream [WebSocket…"| e_gwChatApi
  e_apiChatClient -->|"Voice call WebSocket [WebSocket]"| e_gwVoice
  e_apiChatClient -->|"Posts web-chat journey timings; loads admin session transcripts [HTTPS]"| e_apiUsage
  e_apiChatClient -->|"Runnable agents and agent memories [HTTPS]"| e_apiAgentsApi
  e_apiChatClient -->|"Artifact picker and comment folds [HTTPS]"| e_apiArtifacts
  e_apiChatClient -->|"Saves a chat-built skill to the Store [HTTPS]"| e_apiMarketplaceApi
  e_apiChatClient -->|"Telegram link during onboarding [HTTPS]"| e_apiOnboarding
  e_apiWebAssets -->|"Page scripts call the JSON API with the session cookie [HTTPS]"| e_apiInstanceAdmin
  e_apiWeb -->|"Scopes page reads of files and the graph [in-process]"| e_apiSharepointAccess
  e_apiWeb -->|"The people route guard and whether a /people/{id} page exists [in-process]"| e_apiPeople
  e_spaShell -->|"Bootstrap JSON (user, CSRF token, routes) and the hashed bundle [HTML + JSON]"| e_apiWeb
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_spaShell,e_apiAppFactory,e_apiPatResolver,e_apiAccess,e_apiPeople,e_apiSharepointAccess,e_apiAgentsApi,e_apiArtifacts,e_apiArtifactsReader,e_apiArtifactsService,e_apiLibraryModels,e_apiMarketplaceApi,e_apiInstanceAdmin,e_apiOnboarding,e_apiUsage,e_apiWeb,e_apiChatClient,e_apiWebAssets,e_gwChatApi,e_gwVoice,e_cliSharedContracts component
  class e_appState datastore
  class e_cdnjs external
  class e_coordination infra
```

### role: gateway › Session lifecycle

Components of `gateway` in the group Session lifecycle.

```mermaid
flowchart LR
  e_anthropic["Anthropic API<br/>[Software System]"]
  e_vertex["Google Vertex AI<br/>[Software System]"]
  e_llmGateway["LLM gateway<br/>[Software System]"]
  e_objectStore["Object store<br/>[Software System]"]
  e_clientApp["Client application<br/>[Software System]"]
  e_spaArtifacts["Artifacts pages<br/>[Component in Web SPA: React]"]
  e_spaPersonal["Personal pages<br/>[Component in Web SPA: React]"]
  e_apiAppFactory["App factory and process roles<br/>[Component in role: api: Python, FastAPI]"]
  e_apiTelemetry["Metrics, logging and debug panels<br/>[Component in role: api: Python, Prometheus]"]
  e_apiAccess["Access gates<br/>[Component in role: api: Python]"]
  e_apiIdentityApi["Users, groups and tokens API<br/>[Component in role: api: FastAPI]"]
  e_apiSemanticApi["Semantic layer API<br/>[Component in role: api: FastAPI]"]
  e_apiCollectionsIngest["Collections ingestion<br/>[Component in role: api: Python]"]
  e_apiSharepointAccess["SharePoint read scope<br/>[Component in role: api: Python]"]
  e_apiKnowledgeRepository["Personal Knowledge Repository API<br/>[Component in role: api: FastAPI]"]
  e_apiStandingInstructions["Standing instructions<br/>[Component in role: api: Python]"]
  e_apiBroker["Secret broker<br/>[Component in role: api: FastAPI]"]
  e_apiAgentAuthority["Agent authority and runs<br/>[Component in role: api: Python]"]
  e_apiArtifacts["Artifacts API<br/>[Component in role: api: FastAPI]"]
  e_apiWorkflows["Workflows API<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactsSharing["Artifacts sharing<br/>[Component in role: api: Python]"]
  e_apiUsage["Usage and sessions admin API<br/>[Component in role: api: FastAPI]"]
  e_apiSessionPipeline["Session pipeline<br/>[Component in role: api: Python]"]
  e_apiLlmObservability["LLM observability and cost<br/>[Component in role: api: Python]"]
  e_apiProductEvents["Product events<br/>[Component in role: api: Python]"]
  e_apiNotify["Notifications and operator mirrors<br/>[Component in role: api: Python]"]
  e_apiChatClient["Chat browser client<br/>[Component in role: api: TypeScript (React)]"]
  e_gwProvider["Sandbox providers<br/>[Component in role: gateway: Python]"]
  e_gwWorkspace["Workspace and profile staging<br/>[Component in role: gateway: Python]"]
  e_gwFileIntake["File intake and previews<br/>[Component in role: gateway: Python]"]
  e_gwAgentRuns["Agent runs<br/>[Component in role: gateway: Python]"]
  e_gwGrounding["Answer grounding and suggestions<br/>[Component in role: gateway: Python]"]
  e_gwArtifactChat["Ask Agnes in artifacts<br/>[Component in role: gateway: Python]"]
  e_gwArtifacts["Artifact harvest<br/>[Component in role: gateway: Python]"]
  e_gwTurnHandoff["Turn handoff and model credentials<br/>[Component in role: gateway: Python]"]
  e_gwSlackBot["Slack bot<br/>[Component in role: gateway: Python, Slack Bolt]"]
  e_wkRuntime["Job runtime<br/>[Component in role: worker: Python]"]
  e_wkProductJobs["Agent, support, voice and wallet jobs<br/>[Component in role: worker: Python]"]
  e_wkLlmClient["LLM extraction client<br/>[Component in role: worker: Python]"]
  e_wkMemoryChecks["Corporate memory checks<br/>[Component in role: worker: Python, LLM]"]
  e_wkBrainScore["Brain Score runs<br/>[Component in role: worker: Python]"]
  e_xlsxParser["Excel ingest parser<br/>[Container in Agnes: Python, openpyxl, DuckDB]"]
  e_coordination["Coordination backend<br/>[Container in Agnes: in-process #124; Redis]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_stateDisk[("Instance data disk<br/>[Container in Agnes: Filesystem]")]
  e_cliSharedContracts["CLI and server shared contracts<br/>[Component in agnes CLI: Python]"]
  e_cliMcp["Stdio MCP server<br/>[Component in agnes CLI: Python, MCP]"]
  e_cliAgents["Agents, chat and wallet commands<br/>[Component in agnes CLI: Python]"]
  subgraph b2["Agnes"]
    subgraph b1["role: gateway"]
      subgraph b3["Session lifecycle"]
        e_gwChatApi["Chat API<br/>[Component: FastAPI, WebSocket]"]
        e_gwAgentSessions["Agent sessions API<br/>[Component: FastAPI, SSE]"]
        e_gwChatManager["ChatManager<br/>[Component: Python]"]
        e_gwChatChannels["Chat Channels<br/>[Component: FastAPI, Python]"]
        e_gwContributedChannels["Contributed channels and Collaborative Sessions<br/>[Component: FastAPI, Python]"]
        e_gwGuardRailGate["Guard-rail decision function<br/>[Component: Python]"]
        e_gwSharingRules["Sharing Rules and colleagues<br/>[Component: FastAPI, Python]"]
        e_gwRouting["Routing lease<br/>[Component: Python]"]
        e_gwReplay["Replay and inbound streams<br/>[Component: Python]"]
        e_gwNotifications["Notifications WebSocket<br/>[Component: FastAPI, WebSocket]"]
      end
    end
  end
  e_clientApp -->|"POST /api/v1/agents/{slug}/responses and sessions [HTTPS + PAT]"| e_gwAgentSessions
  e_apiAppFactory -->|"Constructs ChatManager when the gateway role is enabled [in-process]"| e_gwChatManager
  e_apiIdentityApi -->|"Stops a deleted user's live chat sessions before the purge [in-process]"| e_gwChatApi
  e_apiSemanticApi -->|"Auto-draft sweep runs headless sessions [in-process]"| e_gwChatManager
  e_apiBroker -->|"Refuses a channel seat's ticket unless its turn still qualifies; mints the…"| e_gwChatChannels
  e_apiUsage -->|"Chat debug, tail and kill on the local ChatManager [in-process]"| e_gwChatManager
  e_apiSessionPipeline -->|"Exports stale web-chat sessions to JSONL transcripts [in-process]"| e_gwChatManager
  e_apiChatClient -->|"Chat WebSocket with last_seq; chat REST; per-user status stream [WebSocket…"| e_gwChatApi
  e_gwChatManager -->|"Scopes chat document links and agent ingredients to the user [in-process]"| e_apiSharepointAccess
  e_gwChatApi -->|"Starts sessions, sends turns, streams frames [in-process]"| e_gwChatManager
  e_gwChatApi -->|"Hands signature-verified Slack events, commands and interactivity over…"| e_gwSlackBot
  e_gwChatApi -->|"Join tickets; replay and inbound streams [in-process or Redis]"| e_coordination
  e_gwChatApi -->|"chat_sessions, chat_messages and durable pending-turn receipts [SQL]"| e_appState
  e_gwChatApi -->|"Reads harvested session deliverables after the sandbox is gone [S3]"| e_objectStore
  e_gwChatApi -->|"Saves a session file as an artifact [in-process]"| e_apiArtifacts
  e_gwChatApi -->|"Stores chat uploads; serves session files from the user's workspace [File]"| e_stateDisk
  e_gwChatApi -->|"Reads large Excel uploads registered as chat workspace tables [subprocess…"| e_xlsxParser
  e_gwChatApi -->|"Replays the gap since last_seq; forwards a kill to the owning replica…"| e_gwReplay
  e_gwChatApi -->|"Reads which replica owns a session [in-process]"| e_gwRouting
  e_gwChatApi -->|"Upload type checks, office and deck previews, thumbnails [in-process]"| e_gwFileIntake
  e_gwChatApi -->|"Validates artifact bindings and grounds reader selections [in-process]"| e_gwArtifactChat
  e_gwChatApi -->|"Sources verdict, document links and suggested starters [in-process]"| e_gwGrounding
  e_gwChatApi -->|"Lists, previews and downloads session files from the engine sandbox [in-process]"| e_gwProvider
  e_gwChatApi -->|"Saves a session file or chat upload to the Library [in-process]"| e_apiCollectionsIngest
  e_gwChatApi -->|"Records product events [in-process]"| e_apiProductEvents
  e_gwChatApi -->|"Checks the workflow designer chat's workflow and the person's Editor level…"| e_apiWorkflows
  e_gwAgentSessions -->|"create_session, turns and cancel [in-process]"| e_gwChatManager
  e_gwChatManager -->|"Mints the capture context at turn admission, writes the instructions into the…"| e_apiStandingInstructions
  e_gwAgentSessions -->|"Per-session turn lease [in-process or Redis]"| e_coordination
  e_gwAgentSessions -->|"agent_runs, jobs, session artifacts, main conversations, topics and post…"| e_appState
  e_gwAgentSessions -->|"Flushes the broker usage ledger before reporting an agent's monthly usage…"| e_apiBroker
  e_gwAgentSessions -->|"Reconciles run costs and usage from scoped physical call records [in-process]"| e_apiLlmObservability
  e_gwAgentSessions -->|"Queues an asynchronous response as an agent_response job, and an agent message…"| e_wkRuntime
  e_gwAgentSessions -->|"Opens and closes agent runs, dispatches durable agent jobs, runs one-shot…"| e_gwAgentRuns
  e_gwAgentSessions -->|"Downloads a session's harvested artifacts [S3]"| e_objectStore
  e_gwAgentSessions -->|"Transcript-part caps [in-process]"| e_cliSharedContracts
  e_gwChatChannels -->|"Spawns a thread's seat and runs one turn through a buffering sink [in-process]"| e_gwChatManager
  e_gwChatChannels -->|"chat_channels, members, scope items, threads, messages, turns and the seat…"| e_appState
  e_gwChatChannels -->|"Chat access and the package-aware reach of every member [in-process]"| e_apiAccess
  e_gwChatChannels -->|"The channel agent's own resolved authority [in-process]"| e_apiAgentAuthority
  e_gwChatManager -->|"Claims, renews and releases chat:{id} [in-process]"| e_gwRouting
  e_gwChatManager -->|"Stamps a seq on every outbound frame [in-process]"| e_gwReplay
  e_gwChatManager -->|"Spawns, pauses, resumes and kills the session's sandbox [in-process]"| e_gwProvider
  e_gwChatManager -->|"Prepares the session workdir before spawn [in-process]"| e_gwWorkspace
  e_gwChatManager -->|"Harvests the files a turn produced [in-process]"| e_gwArtifacts
  e_gwChatManager -->|"Builds the sources block from the turn's tool calls [in-process]"| e_gwGrounding
  e_gwChatManager -->|"Chat start-latency histograms [in-process]"| e_apiTelemetry
  e_gwChatManager -->|"Records agent turns; selects trusted worker roles, routes bound task updates…"| e_gwAgentRuns
  e_gwChatManager -->|"Publishes the turn record; reads broker-metered usage [in-process]"| e_gwTurnHandoff
  e_gwChatManager -->|"Hydrates routed turns from actual call records while preserving known usage…"| e_apiLlmObservability
  e_gwChatManager -->|"Streams a Slack-started turn back through SlackSinkBridge [in-process]"| e_gwSlackBot
  e_gwChatManager -->|"Streams a Teams-started turn back through TeamsSinkBridge, built from the…"| e_gwSlackBot
  e_gwChatManager -->|"Checks the token budget [in-process]"| e_apiBroker
  e_gwChatManager -->|"chat_sessions, chat_messages, pending-turn dispatch claims, participants…"| e_appState
  e_gwChatManager -->|"Per-user session status pub/sub, push presence for the person's open chat, and…"| e_coordination
  e_gwChatManager -->|"Queues a push notification when an answer completes or an approval or question…"| e_apiNotify
  e_gwChatManager -->|"Auto-title, called directly and not through the broker [HTTPS]"| e_anthropic
  e_gwChatManager -->|"Auto-title when chat runs on a gateway [HTTPS]"| e_llmGateway
  e_gwChatManager -->|"Auto-title when the chat provider is Vertex [HTTPS]"| e_vertex
  e_gwChatManager -->|"Enforces artifact bindings and attaches approval previews to artifact writes…"| e_gwArtifactChat
  e_gwChatManager -->|"Records product events [in-process]"| e_apiProductEvents
  e_gwRouting -->|"Acquires, renews, reads and releases the chat:{id} lease [in-process or Redis]"| e_coordination
  e_gwReplay -->|"chat-out:{id} and chat-in:{id} streams [in-process or Redis]"| e_coordination
  e_gwNotifications -->|"Subscribes to notify:{user} [in-process or Redis]"| e_coordination
  e_gwChatManager -->|"Per-chat runtime generations and workspace snapshots (chat_runtime/) and…"| e_stateDisk
  e_gwAgentRuns -->|"Attaches headless and streaming sinks for one turn [in-process]"| e_gwChatManager
  e_gwSlackBot -->|"Runs a direct message or mention as a chat turn [in-process]"| e_gwChatManager
  e_gwChatManager -->|"Renews the writer lease of a live sandbox every minute, frees one whose run…"| e_apiKnowledgeRepository
  e_gwContributedChannels -->|"Runs on channels, threads and turns; a session is a channel with…"| e_gwChatChannels
  e_gwContributedChannels -->|"chat_channel_contributions, guard rails, invitations, member requests, tool…"| e_appState
  e_gwContributedChannels -->|"Every use of a lent harness and every gated data read [in-process]"| e_gwGuardRailGate
  e_gwContributedChannels -->|"Grants and removes members' editor access to the session artifact [in-process]"| e_apiArtifactsSharing
  e_gwGuardRailGate -->|"Judges a use and drafts invitation guard rails on the instance's own model…"| e_wkLlmClient
  e_gwSharingRules -->|"agent_exchange_policies [SQL]"| e_appState
  e_wkRuntime -->|"agent_response and agent-message-deliver run a turn on the live ChatManager…"| e_gwChatManager
  e_wkProductJobs -->|"Runs the agent turn on the live ChatManager [in-process]"| e_gwChatManager
  e_wkMemoryChecks -->|"Runs each check attempt as a headless one-shot turn on the live ChatManager…"| e_gwChatManager
  e_wkBrainScore -->|"Runs each answer as a headless chat session bound to the Persona on the live…"| e_gwChatManager
  e_cliMcp -->|"chat_upload_file tool [HTTPS]"| e_gwChatApi
  e_cliAgents -->|"Responses and multi-turn sessions streamed as AG-UI SSE [HTTPS]"| e_gwAgentSessions
  e_cliAgents -->|"Chat uploads and sessions [HTTPS]"| e_gwChatApi
  e_spaArtifacts -->|"Deck preview pane reads a session's deck file [HTTPS]"| e_gwChatApi
  e_spaPersonal -->|"Schedule overview, agent runs and run attention [HTTPS]"| e_gwAgentSessions
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef ephemeral fill:#6a1b9a,stroke:#4a126b,color:#ffffff,stroke-dasharray:5 4
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_spaArtifacts,e_spaPersonal,e_apiAppFactory,e_apiTelemetry,e_apiAccess,e_apiIdentityApi,e_apiSemanticApi,e_apiCollectionsIngest,e_apiSharepointAccess,e_apiKnowledgeRepository,e_apiStandingInstructions,e_apiBroker,e_apiAgentAuthority,e_apiArtifacts,e_apiWorkflows,e_apiArtifactsSharing,e_apiUsage,e_apiSessionPipeline,e_apiLlmObservability,e_apiProductEvents,e_apiNotify,e_apiChatClient,e_gwChatApi,e_gwAgentSessions,e_gwChatManager,e_gwChatChannels,e_gwContributedChannels,e_gwGuardRailGate,e_gwSharingRules,e_gwRouting,e_gwReplay,e_gwNotifications,e_gwProvider,e_gwWorkspace,e_gwFileIntake,e_gwAgentRuns,e_gwGrounding,e_gwArtifactChat,e_gwArtifacts,e_gwTurnHandoff,e_gwSlackBot,e_wkRuntime,e_wkProductJobs,e_wkLlmClient,e_wkMemoryChecks,e_wkBrainScore,e_cliSharedContracts,e_cliMcp,e_cliAgents component
  class e_appState,e_stateDisk datastore
  class e_xlsxParser ephemeral
  class e_anthropic,e_vertex,e_llmGateway,e_objectStore,e_clientApp external
  class e_coordination infra
```

### role: gateway › Sandbox and workspace

Components of `gateway` in the group Sandbox and workspace.

```mermaid
flowchart LR
  e_apiJiraConnector["Jira connector<br/>[Component in role: api: Python]"]
  e_apiKnowledgeApi["Corporate memory and knowledge API<br/>[Component in role: api: FastAPI]"]
  e_apiDecisions["Company decisions API<br/>[Component in role: api: FastAPI]"]
  e_apiCollectionsApi["Collections and fact graph API<br/>[Component in role: api: FastAPI]"]
  e_apiBroker["Secret broker<br/>[Component in role: api: FastAPI]"]
  e_apiMarketplaceServer["Aggregated marketplace server<br/>[Component in role: api: FastAPI, git]"]
  e_apiWorkspaceTemplates["Workspace templates and prompts<br/>[Component in role: api: Python, Jinja2]"]
  e_gwChatApi["Chat API<br/>[Component in role: gateway: FastAPI, WebSocket]"]
  e_gwChatManager["ChatManager<br/>[Component in role: gateway: Python]"]
  e_gwArtifacts["Artifact harvest<br/>[Component in role: gateway: Python]"]
  e_wkConvert["Document conversion<br/>[Component in role: worker: Python]"]
  e_appsRunner["apps-runner<br/>[Container in Agnes: Python]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_stateDisk[("Instance data disk<br/>[Container in Agnes: Filesystem]")]
  subgraph b2["Agnes"]
    subgraph b1["role: gateway"]
      subgraph b3["Sandbox and workspace"]
        e_gwProvider["Sandbox providers<br/>[Component: Python]"]
        e_gwWorkspace["Workspace and profile staging<br/>[Component: Python]"]
        e_gwFileIntake["File intake and previews<br/>[Component: Python]"]
      end
    end
  end
  e_apiCollectionsApi -->|"Upload type allowlists [in-process]"| e_gwFileIntake
  e_gwChatApi -->|"Upload type checks, office and deck previews, thumbnails [in-process]"| e_gwFileIntake
  e_gwChatApi -->|"Lists, previews and downloads session files from the engine sandbox [in-process]"| e_gwProvider
  e_gwChatManager -->|"Spawns, pauses, resumes and kills the session's sandbox [in-process]"| e_gwProvider
  e_gwChatManager -->|"Prepares the session workdir before spawn [in-process]"| e_gwWorkspace
  e_gwProvider -->|"up, pause, resume, rm and stdin; NDJSON frame stream; file read and write…"| e_appsRunner
  e_gwProvider -->|"Bind-mounts the user's workspace; caches captured CLI wheel bytes for an exact…"| e_stateDisk
  e_gwProvider -->|"Mints the engine session token; consumes the broker's run-budget refusal…"| e_apiBroker
  e_gwWorkspace -->|"Per-user workspace and session directories [File]"| e_stateDisk
  e_gwWorkspace -->|"Renders the workspace CLAUDE.md; reads the initial workspace template…"| e_apiWorkspaceTemplates
  e_gwWorkspace -->|"Packages the caller's filtered marketplace for the sandbox [in-process]"| e_apiMarketplaceServer
  e_gwWorkspace -->|"Corporate memory as .claude/rules/km_*.md [in-process]"| e_apiKnowledgeApi
  e_gwWorkspace -->|"Active company decisions as .claude/rules/km_decisions.md [in-process]"| e_apiDecisions
  e_gwWorkspace -->|"Agent rows for the spawn-time profile and scope [SQL]"| e_appState
  e_gwFileIntake -->|"Converts a deck to PDF with LibreOffice [in-process]"| e_wkConvert
  e_gwFileIntake -->|"Jira attachment catalogue [in-process]"| e_apiJiraConnector
  e_gwFileIntake -->|"Caches rendered deck slides [File]"| e_stateDisk
  e_gwArtifacts -->|"Reads output files from the sandbox [in-process]"| e_gwProvider
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_apiJiraConnector,e_apiKnowledgeApi,e_apiDecisions,e_apiCollectionsApi,e_apiBroker,e_apiMarketplaceServer,e_apiWorkspaceTemplates,e_gwChatApi,e_gwChatManager,e_gwProvider,e_gwWorkspace,e_gwFileIntake,e_gwArtifacts,e_wkConvert component
  class e_appState,e_stateDisk datastore
  class e_appsRunner infra
```

### role: gateway › Agent runs and answers

Components of `gateway` in the group Agent runs and answers.

```mermaid
flowchart LR
  e_anthropic["Anthropic API<br/>[Software System]"]
  e_vertex["Google Vertex AI<br/>[Software System]"]
  e_objectStore["Object store<br/>[Software System]"]
  e_apiAccess["Access gates<br/>[Component in role: api: Python]"]
  e_apiGrants["Grant resolution<br/>[Component in role: api: Python]"]
  e_apiCatalog["Catalog and table metadata API<br/>[Component in role: api: FastAPI, Arrow]"]
  e_apiAgentsApi["Agent profiles API<br/>[Component in role: api: FastAPI]"]
  e_apiBroker["Secret broker<br/>[Component in role: api: FastAPI]"]
  e_apiMcp["MCP server<br/>[Component in role: api: Python, MCP]"]
  e_apiArtifacts["Artifacts API<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactsService["Artifacts service<br/>[Component in role: api: Python]"]
  e_apiArtifactsLiveData["Artifacts live data<br/>[Component in role: api: Python, DuckDB]"]
  e_apiNotify["Notifications and operator mirrors<br/>[Component in role: api: Python]"]
  e_apiWalletPayments["Agent wallet payments<br/>[Component in role: api: Python, x402]"]
  e_gwChatApi["Chat API<br/>[Component in role: gateway: FastAPI, WebSocket]"]
  e_gwAgentSessions["Agent sessions API<br/>[Component in role: gateway: FastAPI, SSE]"]
  e_gwChatManager["ChatManager<br/>[Component in role: gateway: Python]"]
  e_gwProvider["Sandbox providers<br/>[Component in role: gateway: Python]"]
  e_wkRuntime["Job runtime<br/>[Component in role: worker: Python]"]
  e_wkProductJobs["Agent, support, voice and wallet jobs<br/>[Component in role: worker: Python]"]
  e_wkPersonalAgent["Personal artifact agent<br/>[Component in role: worker: Python]"]
  e_wkDeliveries["Outbound deliveries<br/>[Component in role: worker: Python, HTTPS]"]
  e_wkProfiler["Data profiler<br/>[Component in role: worker: Python, DuckDB]"]
  e_wkMonitoring["Indicator evaluation<br/>[Component in role: worker: Python, LLM]"]
  e_coordination["Coordination backend<br/>[Container in Agnes: in-process #124; Redis]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_stateDisk[("Instance data disk<br/>[Container in Agnes: Filesystem]")]
  subgraph b2["Agnes"]
    subgraph b1["role: gateway"]
      subgraph b3["Agent runs and answers"]
        e_gwAgentRuns["Agent runs<br/>[Component: Python]"]
        e_gwGrounding["Answer grounding and suggestions<br/>[Component: Python]"]
        e_gwArtifactChat["Ask Agnes in artifacts<br/>[Component: Python]"]
        e_gwToolRuntime["Tools runtime<br/>[Component: Python, Pydantic AI]"]
        e_gwArtifacts["Artifact harvest<br/>[Component: Python]"]
        e_gwTurnHandoff["Turn handoff and model credentials<br/>[Component: Python]"]
      end
    end
  end
  e_apiAgentsApi -->|"Queues agent runs for schedules and triggers [job queue]"| e_gwAgentRuns
  e_apiBroker -->|"Reads the turn record; keyless upstream credentials [in-process]"| e_gwTurnHandoff
  e_apiBroker -->|"Admits or updates a same-profile background run; revalidates fixed worker…"| e_gwAgentRuns
  e_gwChatApi -->|"Validates artifact bindings and grounds reader selections [in-process]"| e_gwArtifactChat
  e_gwChatApi -->|"Sources verdict, document links and suggested starters [in-process]"| e_gwGrounding
  e_gwAgentSessions -->|"Opens and closes agent runs, dispatches durable agent jobs, runs one-shot…"| e_gwAgentRuns
  e_gwChatManager -->|"Harvests the files a turn produced [in-process]"| e_gwArtifacts
  e_gwChatManager -->|"Builds the sources block from the turn's tool calls [in-process]"| e_gwGrounding
  e_gwChatManager -->|"Records agent turns; selects trusted worker roles, routes bound task updates…"| e_gwAgentRuns
  e_gwChatManager -->|"Publishes the turn record; reads broker-metered usage [in-process]"| e_gwTurnHandoff
  e_gwChatManager -->|"Enforces artifact bindings and attaches approval previews to artifact writes…"| e_gwArtifactChat
  e_gwAgentRuns -->|"agent_runs, the agent_job_protocol outbox, execution profiles and permanent…"| e_appState
  e_gwAgentRuns -->|"Immediately queues eligible committed background-result delivery; the periodic…"| e_wkDeliveries
  e_gwAgentRuns -->|"Queues agent_run jobs and bound background result publication at terminal…"| e_wkProductJobs
  e_gwAgentRuns -->|"Attaches headless and streaming sinks for one turn [in-process]"| e_gwChatManager
  e_gwAgentRuns -->|"Per-job pub/sub channel [in-process or Redis]"| e_coordination
  e_gwAgentRuns -->|"Spend mandates for agent runs [in-process]"| e_apiWalletPayments
  e_gwAgentRuns -->|"Harvests a one-shot run's outputs before the sandbox pauses [in-process]"| e_gwArtifacts
  e_gwAgentRuns -->|"Runs a tools agent's turn without a sandbox [in-process]"| e_gwToolRuntime
  e_gwToolRuntime -->|"Calls the agent's Agnes MCP tools with the run session's credential [HTTP]"| e_apiMcp
  e_gwToolRuntime -->|"Run session messages, turn outcomes, usage and the llm_calls ledger [SQL]"| e_appState
  e_gwToolRuntime -->|"Sends the agent's model requests [HTTPS]"| e_anthropic
  e_gwToolRuntime -->|"Sends the agent's model requests when the chat provider is Vertex [HTTPS]"| e_vertex
  e_gwAgentRuns -->|"Writes webhook and relay deliveries to the outbox when a job ends [job queue]"| e_wkDeliveries
  e_gwAgentRuns -->|"Notifies the owner when a run needs attention [in-process]"| e_apiNotify
  e_gwAgentRuns -->|"Evaluates untrusted JSON Schemas in the JSON-over-stdin subprocess runner…"| e_wkProfiler
  e_gwGrounding -->|"Checks RBAC before linking a document [in-process]"| e_apiAccess
  e_gwGrounding -->|"Accessible tables for the data overview [in-process]"| e_apiGrants
  e_gwGrounding -->|"table_registry, usage ranking and document rows [SQL]"| e_appState
  e_gwGrounding -->|"Column schemas and accessible metric definitions for the data overview…"| e_apiCatalog
  e_gwArtifactChat -->|"Reads the published version to ground a selection [in-process]"| e_apiArtifactsService
  e_gwArtifactChat -->|"Previews comment and publish payloads [in-process]"| e_apiArtifacts
  e_gwArtifactChat -->|"Writes selection images into the user's uploads directory [File]"| e_stateDisk
  e_gwArtifactChat -->|"Reads the selected queries' results to ground a selection; computes them fresh…"| e_apiArtifactsLiveData
  e_gwArtifactChat -->|"Checks the reader's role on the artifact [in-process]"| e_apiArtifacts
  e_gwArtifacts -->|"Reads output files from the sandbox [in-process]"| e_gwProvider
  e_gwArtifacts -->|"Uploads harvested files [S3]"| e_objectStore
  e_gwArtifacts -->|"agent_artifacts rows [SQL]"| e_appState
  e_gwTurnHandoff -->|"Workload-identity token exchange [HTTPS]"| e_anthropic
  e_gwTurnHandoff -->|"Google access tokens [HTTPS]"| e_vertex
  e_gwTurnHandoff -->|"Turn record and per-turn usage counters [in-process or Redis]"| e_coordination
  e_wkMonitoring -->|"Selected-agent evaluation with the monitoring-only read toolset [in-process]"| e_gwToolRuntime
  e_wkRuntime -->|"Closes agent_runs rows at the terminal seam [in-process]"| e_gwAgentRuns
  e_wkProductJobs -->|"Agent job turns, the agent-job sweep and bounded historical scheduled-result…"| e_gwAgentRuns
  e_wkPersonalAgent -->|"Opens and closes the agent run of a wake [in-process]"| e_gwAgentRuns
  e_wkDeliveries -->|"Starts an agent run for an agent watch channel [in-process]"| e_gwAgentRuns
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_apiAccess,e_apiGrants,e_apiCatalog,e_apiAgentsApi,e_apiBroker,e_apiMcp,e_apiArtifacts,e_apiArtifactsService,e_apiArtifactsLiveData,e_apiNotify,e_apiWalletPayments,e_gwChatApi,e_gwAgentSessions,e_gwChatManager,e_gwProvider,e_gwAgentRuns,e_gwGrounding,e_gwArtifactChat,e_gwToolRuntime,e_gwArtifacts,e_gwTurnHandoff,e_wkRuntime,e_wkProductJobs,e_wkPersonalAgent,e_wkDeliveries,e_wkProfiler,e_wkMonitoring component
  class e_appState,e_stateDisk datastore
  class e_anthropic,e_vertex,e_objectStore external
  class e_coordination infra
```

### role: gateway › Surfaces

Components of `gateway` in the group Surfaces.

```mermaid
flowchart LR
  e_slack["Slack<br/>[Software System]"]
  e_msTeams["Microsoft Teams<br/>[Software System]"]
  e_twilio["Twilio<br/>[Software System]"]
  e_apiVoice["Voice calls<br/>[Component in role: api: Python]"]
  e_apiChatClient["Chat browser client<br/>[Component in role: api: TypeScript (React)]"]
  e_gwChatApi["Chat API<br/>[Component in role: gateway: FastAPI, WebSocket]"]
  e_gwChatManager["ChatManager<br/>[Component in role: gateway: Python]"]
  e_coordination["Coordination backend<br/>[Container in Agnes: in-process #124; Redis]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  subgraph b2["Agnes"]
    subgraph b1["role: gateway"]
      subgraph b3["Surfaces"]
        e_gwSlackBot["Slack bot<br/>[Component: Python, Slack Bolt]"]
        e_gwVoice["Voice call endpoints<br/>[Component: FastAPI, WebSocket]"]
      end
    end
  end
  e_twilio -->|"Call webhooks and media streams [HTTPS + WSS, signed]"| e_gwVoice
  e_slack -->|"Signed events, slash commands and interactivity [HTTPS]"| e_gwSlackBot
  e_msTeams -->|"Bot Framework-signed activities on /api/teams/messages [HTTPS]"| e_gwSlackBot
  e_apiChatClient -->|"Voice call WebSocket [WebSocket]"| e_gwVoice
  e_gwChatApi -->|"Hands signature-verified Slack events, commands and interactivity over…"| e_gwSlackBot
  e_gwChatManager -->|"Streams a Slack-started turn back through SlackSinkBridge [in-process]"| e_gwSlackBot
  e_gwChatManager -->|"Streams a Teams-started turn back through TeamsSinkBridge, built from the…"| e_gwSlackBot
  e_gwSlackBot -->|"Runs a direct message or mention as a chat turn [in-process]"| e_gwChatManager
  e_gwSlackBot -->|"Threaded replies, ephemeral messages and reactions [HTTPS]"| e_slack
  e_gwSlackBot -->|"Receives events over Socket Mode [WebSocket]"| e_slack
  e_gwSlackBot -->|"Slack binding codes and audit rows [SQL]"| e_appState
  e_gwSlackBot -->|"Stores and atomically claims Slack binding codes [in-process or Redis]"| e_coordination
  e_gwSlackBot -->|"Teams replies through the Bot Framework Connector; Bot Framework signing keys…"| e_msTeams
  e_gwVoice -->|"Bridges the call to a voice session [in-process]"| e_apiVoice
  e_gwVoice -->|"Voice tickets and call leases [in-process or Redis]"| e_coordination
  e_gwVoice -->|"voice_calls rows [SQL]"| e_appState
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_apiVoice,e_apiChatClient,e_gwChatApi,e_gwChatManager,e_gwSlackBot,e_gwVoice component
  class e_appState datastore
  class e_slack,e_msTeams,e_twilio external
  class e_coordination infra
```

### role: worker › Job runtime

Components of `worker` in the group Job runtime.

```mermaid
flowchart LR
  e_keboola["Keboola<br/>[Software System]"]
  e_anthropic["Anthropic API<br/>[Software System]"]
  e_vertex["Google Vertex AI<br/>[Software System]"]
  e_llmGateway["LLM gateway<br/>[Software System]"]
  e_slack["Slack<br/>[Software System]"]
  e_googleChat["Google Chat<br/>[Software System]"]
  e_telegram["Telegram<br/>[Software System]"]
  e_apns["Apple Push Notification service<br/>[Software System]"]
  e_smtpRelay["SMTP relay<br/>[Software System]"]
  e_webhookReceivers["Webhook receivers<br/>[Software System]"]
  e_peerAgnes["Peer Agnes instance<br/>[Software System]"]
  e_supportTracker["Support tracker<br/>[Software System]"]
  e_usageReceiver["Usage receiver<br/>[Software System]"]
  e_evmChain["EVM chain (Base)<br/>[Software System]"]
  e_x402Network["x402 merchants and discovery<br/>[Software System]"]
  e_apiAppFactory["App factory and process roles<br/>[Component in role: api: Python, FastAPI]"]
  e_apiConfig["Runtime configuration, switches and secrets<br/>[Component in role: api: Python]"]
  e_apiTelemetry["Metrics, logging and debug panels<br/>[Component in role: api: Python, Prometheus]"]
  e_apiEgressSafety["Egress allowlists and outbound safety<br/>[Component in role: api: Python]"]
  e_apiAuthProviders["Sign-in providers<br/>[Component in role: api: Python, OIDC]"]
  e_apiPeople["People API<br/>[Component in role: api: FastAPI]"]
  e_apiCatalog["Catalog and table metadata API<br/>[Component in role: api: FastAPI, Arrow]"]
  e_apiManifest["Distribution and sync API<br/>[Component in role: api: FastAPI]"]
  e_apiJiraConnector["Jira connector<br/>[Component in role: api: Python]"]
  e_apiCollectionsApi["Collections and fact graph API<br/>[Component in role: api: FastAPI]"]
  e_apiCollectionsIngest["Collections ingestion<br/>[Component in role: api: Python]"]
  e_apiSharepointAccess["SharePoint read scope<br/>[Component in role: api: Python]"]
  e_apiBrainScore["Brain Score API<br/>[Component in role: api: FastAPI]"]
  e_apiStandingInstructions["Standing instructions<br/>[Component in role: api: Python]"]
  e_apiWorkflows["Workflows API<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactsService["Artifacts service<br/>[Component in role: api: Python]"]
  e_apiArtifactsSharing["Artifacts sharing<br/>[Component in role: api: Python]"]
  e_apiArtifactsLiveData["Artifacts live data<br/>[Component in role: api: Python, DuckDB]"]
  e_apiArtifactsPreparedNumbers["Prepared numbers<br/>[Component in role: api: Python]"]
  e_apiDataAppTables["Data app tables write-back<br/>[Component in role: api: Python, DuckDB]"]
  e_apiInstanceAdmin["Instance admin and operations<br/>[Component in role: api: FastAPI]"]
  e_apiOnboarding["Onboarding and self-service API<br/>[Component in role: api: FastAPI]"]
  e_apiLlmObservability["LLM observability and cost<br/>[Component in role: api: Python]"]
  e_apiInstanceMirror["Instance mirror routes<br/>[Component in role: api: Python]"]
  e_apiOpsExport["Ops export admin and provisioning<br/>[Component in role: api: Python]"]
  e_apiIssues["Issue reports and support mirror<br/>[Component in role: api: FastAPI]"]
  e_apiPushDevices["Push devices and notification queue<br/>[Component in role: api: FastAPI]"]
  e_apiNotify["Notifications and operator mirrors<br/>[Component in role: api: Python]"]
  e_apiWalletApi["Agent wallet API<br/>[Component in role: api: FastAPI]"]
  e_apiWalletPayments["Agent wallet payments<br/>[Component in role: api: Python, x402]"]
  e_apiWalletAccess["Paid access adapters<br/>[Component in role: api: Python]"]
  e_apiVoice["Voice calls<br/>[Component in role: api: Python]"]
  e_gwAgentSessions["Agent sessions API<br/>[Component in role: gateway: FastAPI, SSE]"]
  e_gwChatManager["ChatManager<br/>[Component in role: gateway: Python]"]
  e_gwAgentRuns["Agent runs<br/>[Component in role: gateway: Python]"]
  e_wkOrchestrator["SyncOrchestrator<br/>[Component in role: worker: Python, DuckDB]"]
  e_wkMirror["Object store and distribution mirror<br/>[Component in role: worker: Python, S3]"]
  e_wkCrawler["SharePoint crawler<br/>[Component in role: worker: Python, Microsoft Graph]"]
  e_wkSpPermissions["SharePoint permission store<br/>[Component in role: worker: Python, Microsoft Graph, SharePoint REST]"]
  e_wkSpFreshness["SharePoint freshness<br/>[Component in role: worker: Python, Microsoft Graph]"]
  e_wkDocumentSources["Document source synchronization<br/>[Component in role: worker: Python, HTTPS, PostgreSQL]"]
  e_wkFacts["Fact extraction<br/>[Component in role: worker: Python, LLM]"]
  e_wkLlmClient["LLM extraction client<br/>[Component in role: worker: Python]"]
  e_wkMonitoring["Indicator evaluation<br/>[Component in role: worker: Python, LLM]"]
  e_wkMemoryCapture["Corporate memory capture<br/>[Component in role: worker: Python, LLM]"]
  e_wkMemoryChecks["Corporate memory checks<br/>[Component in role: worker: Python, LLM]"]
  e_wkSessionAnalysis["Session facet analysis<br/>[Component in role: worker: Python, LLM]"]
  e_wkSessionCollector["Session collector<br/>[Component in role: worker: Python]"]
  e_wkOntologyProposal["Ontology auto proposal<br/>[Component in role: worker: Python, LLM]"]
  e_wkExtractionSweep["Graph extraction sweep<br/>[Component in role: worker: Python]"]
  e_wkGraphRecords["Record Route sweep<br/>[Component in role: worker: Python]"]
  e_wkKnowledgePackaging["Knowledge packaging and digests<br/>[Component in role: worker: Python]"]
  e_wkMarketplaceSync["Marketplace sync<br/>[Component in role: worker: Python, git]"]
  e_wkKnowledgeRepositoryIndex["Personal Knowledge Repository index<br/>[Component in role: worker: Python, git, LLM]"]
  e_wkArtifactsJobs["Artifacts maintenance jobs<br/>[Component in role: worker: Python]"]
  e_wkBrainScore["Brain Score runs<br/>[Component in role: worker: Python]"]
  e_wkBrainPages["Brain pages<br/>[Component in role: worker]"]
  e_wkBrainTesting["Brain test cleanup<br/>[Component in role: worker]"]
  e_appsRunner["apps-runner<br/>[Container in Agnes: Python]"]
  e_coordination["Coordination backend<br/>[Container in Agnes: in-process #124; Redis]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  subgraph b2["Agnes"]
    subgraph b1["role: worker"]
      subgraph b3["Job runtime"]
        e_wkRuntime["Job runtime<br/>[Component: Python]"]
        e_wkProductJobs["Agent, support, voice and wallet jobs<br/>[Component: Python]"]
        e_wkPersonalAgent["Personal artifact agent<br/>[Component: Python]"]
        e_wkWorkflowWatcher["Workflow watcher<br/>[Component: Python]"]
        e_wkDeliveries["Outbound deliveries<br/>[Component: Python, HTTPS]"]
        e_wkPush["Push delivery<br/>[Component: Python, HTTPS]"]
        e_wkProductEventsJobs["Product-event jobs<br/>[Component: Python]"]
        e_wkInstanceMirror["Instance mirror job<br/>[Component: Python, HTTPS]"]
        e_wkOpsExport["Ops export job<br/>[Component: Python]"]
      end
    end
  end
  e_apiAppFactory -->|"Starts the worker loop when the worker role is enabled [in-process]"| e_wkRuntime
  e_apiAuthProviders -->|"An Entra sign-in with a missing or stale Membership Snapshot marks it due now…"| e_wkRuntime
  e_apiCatalog -->|"Certifying a query again queues the owner notices in the certify transaction…"| e_wkDeliveries
  e_apiManifest -->|"Queues data-refresh [job queue]"| e_wkRuntime
  e_apiJiraConnector -->|"Queues a deduplicated jira-refresh [job queue]"| e_wkRuntime
  e_apiCollectionsApi -->|"Queues collections-purge, corpus-extraction, facts and, for a walked drive…"| e_wkRuntime
  e_apiArtifactsService -->|"Owner change webhooks [job queue]"| e_wkDeliveries
  e_apiArtifactsSharing -->|"Watch digests and relays [job queue]"| e_wkDeliveries
  e_apiArtifactsSharing -->|"Sends grant and access-request notices to linked Telegram or Slack; delivers a…"| e_wkDeliveries
  e_apiArtifactsLiveData -->|"Queues artifacts-refresh [job queue]"| e_wkRuntime
  e_apiDataAppTables -->|"Queues data-app-tables-rebuild [job queue]"| e_wkRuntime
  e_apiInstanceAdmin -->|"Queues analytics-rebuild, knowledge-packaging and other registered kinds [job…"| e_wkRuntime
  e_apiOnboarding -->|"Refresh my access marks the caller's Membership Snapshot due now and queues…"| e_wkRuntime
  e_apiInstanceMirror -->|"Queues manual runs and resets as instance-mirror-sync jobs [job queue]"| e_wkRuntime
  e_apiOpsExport -->|"Queues the first run and manual runs as ops-export jobs [job queue]"| e_wkRuntime
  e_apiIssues -->|"Queues an issue-triage job with each new report while a rubric is on [job queue]"| e_wkProductJobs
  e_apiPushDevices -->|"Queues a push-deliver job per device [job queue]"| e_wkPush
  e_apiNotify -->|"Requests a push-inbox-drain job after an Inbox change [job queue]"| e_wkPush
  e_apiWalletApi -->|"Queues wallet-catalog-sync on demand [job queue]"| e_wkProductJobs
  e_apiVoice -->|"Queues the post-call summary and the sweep [job queue]"| e_wkProductJobs
  e_wkRuntime -->|"Marks SharePoint-origin files and rechecks folder reindex caller access…"| e_apiSharepointAccess
  e_apiPeople -->|"A Correction Report and its decision queue admin-queue-notifications [job queue]"| e_wkRuntime
  e_apiBrainScore -->|"Queues brain-score-run after the admin confirms the price [job queue]"| e_wkRuntime
  e_gwAgentSessions -->|"Queues an asynchronous response as an agent_response job, and an agent message…"| e_wkRuntime
  e_gwAgentRuns -->|"Immediately queues eligible committed background-result delivery; the periodic…"| e_wkDeliveries
  e_gwAgentRuns -->|"Queues agent_run jobs and bound background result publication at terminal…"| e_wkProductJobs
  e_gwAgentRuns -->|"Writes webhook and relay deliveries to the outbox when a job ends [job queue]"| e_wkDeliveries
  e_wkRuntime -->|"claim_next, heartbeat, complete and fail on jobs; LISTEN agnes_jobs wakeup [SQL]"| e_appState
  e_wkRuntime -->|"data-refresh runs the _run_sync body [in-process]"| e_apiManifest
  e_wkRuntime -->|"analytics-rebuild, analytics-migrate, jira-refresh, ducklake-maintenance…"| e_wkOrchestrator
  e_wkRuntime -->|"distribution-mirror after every successful data-refresh [in-process]"| e_wkMirror
  e_wkRuntime -->|"Runs delegated reader refresh jobs [in-process]"| e_wkDocumentSources
  e_wkRuntime -->|"corpus-extraction, folder reindex, ACL sync [in-process]"| e_wkCrawler
  e_wkRuntime -->|"sharepoint-facts-extraction [in-process]"| e_wkFacts
  e_wkRuntime -->|"marketplaces-sync [in-process]"| e_wkMarketplaceSync
  e_wkRuntime -->|"corporate-memory-improve [in-process]"| e_wkMemoryCapture
  e_wkRuntime -->|"corporate-memory-check and corporate-memory-recheck, claimed only by a process…"| e_wkMemoryChecks
  e_wkRuntime -->|"session-collector [in-process]"| e_wkSessionCollector
  e_wkRuntime -->|"knowledge-packaging [in-process]"| e_wkKnowledgePackaging
  e_wkRuntime -->|"ontology-auto-proposal [in-process]"| e_wkOntologyProposal
  e_wkRuntime -->|"graph-record-reconcile [in-process]"| e_wkGraphRecords
  e_wkRuntime -->|"graph-extraction-sweep [in-process]"| e_wkExtractionSweep
  e_wkRuntime -->|"brain-pages-sync, brain-pages-settle and brain-pages-audit [in-process]"| e_wkBrainPages
  e_wkRuntime -->|"brain-test-cleanup [in-process]"| e_wkBrainTesting
  e_wkRuntime -->|"brain-score-run, claimed only by a process that runs chat [in-process]"| e_wkBrainScore
  e_wkRuntime -->|"artifacts blob delete, reconcile, summarize, code-review, usage, visit-closing…"| e_wkArtifactsJobs
  e_wkRuntime -->|"knowledge-repository-index [in-process]"| e_wkKnowledgeRepositoryIndex
  e_wkRuntime -->|"artifacts-refresh under a per-artifact lease [in-process]"| e_apiArtifactsLiveData
  e_wkRuntime -->|"Dispatches sweep and evaluation jobs with current lease claims [in-process]"| e_wkMonitoring
  e_wkRuntime -->|"Closes agent_runs rows at the terminal seam [in-process]"| e_gwAgentRuns
  e_wkRuntime -->|"agent_response and agent-message-deliver run a turn on the live ChatManager…"| e_gwChatManager
  e_wkRuntime -->|"Claim, failure, duration and running-job metrics [in-process]"| e_apiTelemetry
  e_wkRuntime -->|"Per-job leases such as artifacts-refresh [in-process or Redis]"| e_coordination
  e_wkRuntime -->|"agent_run, agent-job-sweep, agent-schedule-result-post, support-sync…"| e_wkProductJobs
  e_wkRuntime -->|"Webhook, artifact watch, mention, expiry, agent-job-deliveries…"| e_wkDeliveries
  e_wkRuntime -->|"push-deliver and push-inbox-drain jobs [in-process]"| e_wkPush
  e_wkPush -->|"One push request per device, alert or silent retract, signed with an ES256…"| e_apns
  e_wkPush -->|"Devices, delivery ledger, pending Inbox notifications, artifacts, workflows…"| e_appState
  e_wkPush -->|"Reads presence and pending-card markers [in-process or Redis]"| e_coordination
  e_wkRuntime -->|"product-events flush, prune and backfill jobs [in-process]"| e_wkProductEventsJobs
  e_wkRuntime -->|"ops-export jobs [in-process]"| e_wkOpsExport
  e_wkRuntime -->|"instance-mirror-sync jobs [in-process]"| e_wkInstanceMirror
  e_wkRuntime -->|"personal-agent-provision, -sweep, -wake, -digest and -deliver jobs [in-process]"| e_wkPersonalAgent
  e_wkRuntime -->|"workflow-sweep counts failures, workflow-watch explains and notifies…"| e_wkWorkflowWatcher
  e_wkRuntime -->|"session-facets, session-topics, session-taxonomy-name, session-failure-issues…"| e_wkSessionAnalysis
  e_wkRuntime -->|"analytics-rebuild materializes the BigQuery extract [in-process]"| e_apiInstanceAdmin
  e_wkRuntime -->|"collections-purge runs the derived-table purge [in-process]"| e_apiCollectionsApi
  e_wkRuntime -->|"data-app-tables-rebuild runs the owed view rebuild [in-process]"| e_apiDataAppTables
  e_wkRuntime -->|"collections-purge re-ingests the file [in-process]"| e_apiCollectionsIngest
  e_wkRuntime -->|"collections-rebuild rebuilds a collection once for the table files waiting on…"| e_apiCollectionsIngest
  e_wkRuntime -->|"jira-refresh updates _meta; jira-org-refresh rebuilds organizations [in-process]"| e_apiJiraConnector
  e_wkRuntime -->|"admin-queue-notifications, sharepoint-crawl-watch, telemetry-identity-watch…"| e_apiNotify
  e_wkRuntime -->|"data-app-jobs-due starts, polls, stops and removes App job containers [HTTP]"| e_appsRunner
  e_wkRuntime -->|"render-sweep checks the preview service's status and takes queued artifact…"| e_appsRunner
  e_wkProductJobs -->|"Runs the agent turn on the live ChatManager [in-process]"| e_gwChatManager
  e_wkProductJobs -->|"Retries undelivered support reports and comments [in-process]"| e_apiNotify
  e_wkProductJobs -->|"Fetches support changes for an instance the tracker cannot reach…"| e_supportTracker
  e_wkProductJobs -->|"Applies fetched support changes through the receiver's code [in-process]"| e_apiIssues
  e_wkProductJobs -->|"Voice-call summary [in-process]"| e_wkLlmClient
  e_wkProductJobs -->|"Reconciles purchased access [in-process]"| e_apiWalletAccess
  e_wkProductJobs -->|"agent_job_protocol, agent_runs, historical scheduled-result messages and…"| e_appState
  e_wkProductJobs -->|"Reconciles purchases against the chain [JSON-RPC over HTTPS]"| e_evmChain
  e_wkProductJobs -->|"Refreshes the x402 discovery catalog [HTTPS]"| e_x402Network
  e_wkProductJobs -->|"Wallet reconcile, purchased-access notices and the x402 catalog sync…"| e_apiWalletPayments
  e_wkProductJobs -->|"Voice-call lifecycle, transcript and sweep [in-process]"| e_apiVoice
  e_wkProductJobs -->|"Agent job turns, the agent-job sweep and bounded historical scheduled-result…"| e_gwAgentRuns
  e_wkProductJobs -->|"Direct message with a conversation title and link for an unattended agent post…"| e_slack
  e_wkPersonalAgent -->|"Wake tool loop on Claude with SDK retries off [HTTPS]"| e_anthropic
  e_wkPersonalAgent -->|"Important agent messages as direct messages, idempotent per outbox row [HTTPS]"| e_googleChat
  e_wkPersonalAgent -->|"Wake tool loop when chat runs on a gateway [HTTPS]"| e_llmGateway
  e_wkPersonalAgent -->|"Wake tool loop on Claude on Vertex with application default credentials [HTTPS]"| e_vertex
  e_wkPersonalAgent -->|"One trace per wake model call [in-process]"| e_apiLlmObservability
  e_wkPersonalAgent -->|"Reads the event feed and artifact text, diffs, comments and versions as the…"| e_apiArtifactsService
  e_wkPersonalAgent -->|"In-app notification of a message the agent decided to send, or the standard…"| e_apiNotify
  e_wkPersonalAgent -->|"Slack and Telegram sends of high-importance messages [in-process]"| e_wkDeliveries
  e_wkPersonalAgent -->|"Opens and closes the agent run of a wake [in-process]"| e_gwAgentRuns
  e_wkPersonalAgent -->|"Reads the person's standing instructions for the wake's system prompt, copying…"| e_apiStandingInstructions
  e_wkPersonalAgent -->|"personal_agents, batches, intents, outbox, digest items, digests, the…"| e_appState
  e_wkWorkflowWatcher -->|"Reuses the personal agent binding, model policy, spend reservation and model…"| e_wkPersonalAgent
  e_wkWorkflowWatcher -->|"One tool-less explanation call per owner batch [HTTPS]"| e_anthropic
  e_wkWorkflowWatcher -->|"One tool-less explanation call per owner batch on Vertex [HTTPS]"| e_vertex
  e_wkWorkflowWatcher -->|"One trace per explanation call [in-process]"| e_apiLlmObservability
  e_wkWorkflowWatcher -->|"One in-app notification per person and batch [in-process]"| e_apiNotify
  e_wkWorkflowWatcher -->|"Validates and saves an inert draft version through the normal update path…"| e_apiWorkflows
  e_wkWorkflowWatcher -->|"Watch items, the failure streak reset, workflow pause and deputy lookups [SQL]"| e_appState
  e_wkDeliveries -->|"HMAC-signed POST to an owner-registered URL, IP pinned after a public-address…"| e_webhookReceivers
  e_wkDeliveries -->|"Artifact watch digests [HTTPS]"| e_slack
  e_wkDeliveries -->|"Artifact watch digests [HTTPS]"| e_telegram
  e_wkDeliveries -->|"Artifact watch answers, and expiry reminders and notices as direct messages…"| e_googleChat
  e_wkDeliveries -->|"Mention and expiry emails [SMTP]"| e_smtpRelay
  e_wkDeliveries -->|"In-app notifications for mentions, expiry, agent results and certified queries…"| e_apiNotify
  e_wkDeliveries -->|"Delivery outbox, watch channels and agent webhooks [SQL]"| e_appState
  e_wkDeliveries -->|"Content-free background-result notice on the current owner's chat status…"| e_coordination
  e_wkDeliveries -->|"Starts an agent run for an agent watch channel [in-process]"| e_gwAgentRuns
  e_wkDeliveries -->|"Watch merge rules and share_notify email and chat sends [in-process]"| e_apiArtifactsSharing
  e_wkProductEventsJobs -->|"Product events as JSON batches [HTTPS]"| e_usageReceiver
  e_wkProductEventsJobs -->|"Claims, sends and prunes the outbox [SQL]"| e_appState
  e_wkProductEventsJobs -->|"The switch, the settings and the receiver's vault secrets [in-process]"| e_apiConfig
  e_wkInstanceMirror -->|"Pages finished sessions and Brain rows from the source's export [HTTPS +…"| e_peerAgnes
  e_wkInstanceMirror -->|"Upserts marked copies; cursors, the person map, run reports and released…"| e_appState
  e_wkInstanceMirror -->|"The source address, interval and kinds; the source token in the vault…"| e_apiConfig
  e_wkOpsExport -->|"Table description, row deletes and gzipped CSV uploads of the operating…"| e_keboola
  e_wkOpsExport -->|"Reads the ops_* views; run state and per-table watermarks; claims and marks…"| e_appState
  e_wkOpsExport -->|"The switch, the settings and the Storage token in the vault [in-process]"| e_apiConfig
  e_wkOpsExport -->|"Pinned public address and no redirects on every Storage request [in-process]"| e_apiEgressSafety
  e_wkOrchestrator -->|"Queues analytics-rebuild when the BigQuery attach URL drifts [job queue]"| e_wkRuntime
  e_wkRuntime -->|"sp-acl-walk, sp-membership-refresh [in-process]"| e_wkSpPermissions
  e_wkRuntime -->|"sp-delta, sp-content-delta, sp-acl-refresh, sp-reconcile…"| e_wkSpFreshness
  e_wkArtifactsJobs -->|"Pinned-IP transport for the telemetry export [in-process]"| e_wkDeliveries
  e_wkRuntime -->|"artifacts-prepare (window, capacity, sweep) and artifacts-prepare-pair, one…"| e_apiArtifactsPreparedNumbers
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_apiAppFactory,e_apiConfig,e_apiTelemetry,e_apiEgressSafety,e_apiAuthProviders,e_apiPeople,e_apiCatalog,e_apiManifest,e_apiJiraConnector,e_apiCollectionsApi,e_apiCollectionsIngest,e_apiSharepointAccess,e_apiBrainScore,e_apiStandingInstructions,e_apiWorkflows,e_apiArtifactsService,e_apiArtifactsSharing,e_apiArtifactsLiveData,e_apiArtifactsPreparedNumbers,e_apiDataAppTables,e_apiInstanceAdmin,e_apiOnboarding,e_apiLlmObservability,e_apiInstanceMirror,e_apiOpsExport,e_apiIssues,e_apiPushDevices,e_apiNotify,e_apiWalletApi,e_apiWalletPayments,e_apiWalletAccess,e_apiVoice,e_gwAgentSessions,e_gwChatManager,e_gwAgentRuns,e_wkRuntime,e_wkProductJobs,e_wkPersonalAgent,e_wkWorkflowWatcher,e_wkDeliveries,e_wkPush,e_wkProductEventsJobs,e_wkInstanceMirror,e_wkOpsExport,e_wkOrchestrator,e_wkMirror,e_wkCrawler,e_wkSpPermissions,e_wkSpFreshness,e_wkDocumentSources,e_wkFacts,e_wkLlmClient,e_wkMonitoring,e_wkMemoryCapture,e_wkMemoryChecks,e_wkSessionAnalysis,e_wkSessionCollector,e_wkOntologyProposal,e_wkExtractionSweep,e_wkGraphRecords,e_wkKnowledgePackaging,e_wkMarketplaceSync,e_wkKnowledgeRepositoryIndex,e_wkArtifactsJobs,e_wkBrainScore,e_wkBrainPages,e_wkBrainTesting component
  class e_appState datastore
  class e_keboola,e_anthropic,e_vertex,e_llmGateway,e_slack,e_googleChat,e_telegram,e_apns,e_smtpRelay,e_webhookReceivers,e_peerAgnes,e_supportTracker,e_usageReceiver,e_evmChain,e_x402Network external
  class e_appsRunner,e_coordination infra
```

### role: worker › Data path

Components of `worker` in the group Data path.

```mermaid
flowchart LR
  e_gcp["Google Cloud<br/>[Software System]"]
  e_keboola["Keboola<br/>[Software System]"]
  e_bigquery["Google BigQuery<br/>[Software System]"]
  e_databricks["Databricks<br/>[Software System]"]
  e_snowflake["Snowflake<br/>[Software System]"]
  e_claudeAnalytics["Claude Enterprise Analytics API<br/>[Software System]"]
  e_googleDrive["Google Drive<br/>[Software System]"]
  e_objectStore["Object store<br/>[Software System]"]
  e_duckdbExtensions["DuckDB extension repository<br/>[Software System]"]
  e_confluenceCloud["Confluence Cloud<br/>[Software System]"]
  e_apiAppFactory["App factory and process roles<br/>[Component in role: api: Python, FastAPI]"]
  e_apiConfig["Runtime configuration, switches and secrets<br/>[Component in role: api: Python]"]
  e_apiEgressSafety["Egress allowlists and outbound safety<br/>[Component in role: api: Python]"]
  e_apiDuckdbSessions["DuckDB and DuckLake sessions<br/>[Component in role: api: Python, DuckDB]"]
  e_apiQuery["Query API<br/>[Component in role: api: FastAPI, DuckDB]"]
  e_apiRemoteEngines["Remote engines<br/>[Component in role: api: Python]"]
  e_apiSourceAccess["BigQuery enforcement modes<br/>[Component in role: api: Python]"]
  e_apiCatalog["Catalog and table metadata API<br/>[Component in role: api: FastAPI, Arrow]"]
  e_apiManifest["Distribution and sync API<br/>[Component in role: api: FastAPI]"]
  e_apiCollectionsApi["Collections and fact graph API<br/>[Component in role: api: FastAPI]"]
  e_apiCollectionsIngest["Collections ingestion<br/>[Component in role: api: Python]"]
  e_apiArtifactsBlobStore["Artifacts blob store<br/>[Component in role: api: Python, S3]"]
  e_apiDataAppTables["Data app tables write-back<br/>[Component in role: api: Python, DuckDB]"]
  e_apiInstanceAdmin["Instance admin and operations<br/>[Component in role: api: FastAPI]"]
  e_gwAgentRuns["Agent runs<br/>[Component in role: gateway: Python]"]
  e_wkRuntime["Job runtime<br/>[Component in role: worker: Python]"]
  e_oneShotExtract["One-shot extract<br/>[Container in Agnes: Python]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_extracts[("Extracts tree<br/>[Container in Agnes: Filesystem]")]
  e_analytics[("Analytics plane<br/>[Container in Agnes: DuckDB #124; DuckLake]")]
  e_cliAdminData["Admin commands for data, access and the instance<br/>[Component in agnes CLI: Python]"]
  subgraph b2["Agnes"]
    subgraph b1["role: worker"]
      subgraph b3["Data path"]
        e_wkKeboola["Keboola connector<br/>[Component: Python, DuckDB Keboola extension]"]
        e_wkBigQuery["BigQuery connector<br/>[Component: Python, DuckDB BigQuery extension]"]
        e_wkDatabricks["Databricks connector<br/>[Component: Python, Statement Execution API]"]
        e_wkSnowflake["Snowflake connector<br/>[Component: Python, DuckDB Snowflake extension]"]
        e_wkClaudeEnterprise["Claude Enterprise connector<br/>[Component: Python, httpx]"]
        e_wkDriveSync["Scheduled document sync<br/>[Component: Python, LangChain, httpx]"]
        e_wkOrchestrator["SyncOrchestrator<br/>[Component: Python, DuckDB]"]
        e_wkExtractContract["Extract contract and remote-attach gate<br/>[Component: Python, DuckDB]"]
        e_wkProfiler["Data profiler<br/>[Component: Python, DuckDB]"]
        e_wkMirror["Object store and distribution mirror<br/>[Component: Python, S3]"]
      end
    end
  end
  e_oneShotExtract -->|"Runs the extractor's standalone entry point [in-process]"| e_wkKeboola
  e_oneShotExtract -->|"Runs one rebuild [in-process]"| e_wkOrchestrator
  e_apiAppFactory -->|"Rebuilds master views before serving when AGNES_REBUILD_ON_BOOT is set and the…"| e_wkOrchestrator
  e_apiDuckdbSessions -->|"Replays _remote_attach only for registered remote sources [in-process]"| e_wkExtractContract
  e_apiDuckdbSessions -->|"Attach URL, metadata token and session settings for per-read re-attach…"| e_wkBigQuery
  e_apiDuckdbSessions -->|"attach_snowflake and the ADBC driver install [in-process]"| e_wkSnowflake
  e_apiDuckdbSessions -->|"attach_unity_catalog [in-process]"| e_wkDatabricks
  e_apiDuckdbSessions -->|"Per-connection attach token [in-process]"| e_wkKeboola
  e_apiQuery -->|"Guardrails, native rewrite and execution of Databricks remote statements…"| e_wkDatabricks
  e_apiRemoteEngines -->|"BigQuery client and credentials [in-process]"| e_wkBigQuery
  e_apiCatalog -->|"Labelled snapshot scans and metadata refresh [in-process]"| e_wkBigQuery
  e_apiCatalog -->|"Remote schema and scan [in-process]"| e_wkDatabricks
  e_apiCatalog -->|"Remote schema [in-process]"| e_wkSnowflake
  e_apiCatalog -->|"Re-profiles a table on demand [in-process]"| e_wkProfiler
  e_apiManifest -->|"data-refresh rebuilds master views after extraction [in-process]"| e_wkOrchestrator
  e_apiManifest -->|"data-refresh runs the extractor in a subprocess and checks upstream change…"| e_wkKeboola
  e_apiManifest -->|"data-refresh materializes registered BigQuery SQL [in-process]"| e_wkBigQuery
  e_apiManifest -->|"data-refresh materializes registered SQL on the warehouse [in-process]"| e_wkDatabricks
  e_apiManifest -->|"data-refresh materializes registered Snowflake SQL [in-process]"| e_wkSnowflake
  e_apiManifest -->|"data-refresh profiles each synced table in a profiler subprocess [subprocess]"| e_wkProfiler
  e_apiManifest -->|"Reads the cached _mirrored.json index before signing a URL [in-process]"| e_wkMirror
  e_apiCollectionsApi -->|"Rebuilds the collection source after a purge [in-process]"| e_wkOrchestrator
  e_apiCollectionsIngest -->|"Rebuilds the collection's source after a tabular ingest [in-process]"| e_wkOrchestrator
  e_apiArtifactsBlobStore -->|"ObjectStore interface and S3 client [in-process]"| e_wkMirror
  e_apiDataAppTables -->|"Atomic publish [in-process]"| e_wkExtractContract
  e_apiDataAppTables -->|"Rebuilds the source a write left owed [in-process]"| e_wkOrchestrator
  e_apiInstanceAdmin -->|"Discovery and test-connection [in-process]"| e_wkBigQuery
  e_apiInstanceAdmin -->|"Discovery, test-connection and the remote extract rebuild on register…"| e_wkKeboola
  e_apiInstanceAdmin -->|"Discovery and extract init on register [in-process]"| e_wkDatabricks
  e_apiInstanceAdmin -->|"Discovery and extract init on register [in-process]"| e_wkSnowflake
  e_apiInstanceAdmin -->|"Rebuilds the master views in the request after a remote Keboola row is…"| e_wkOrchestrator
  e_gwAgentRuns -->|"Evaluates untrusted JSON Schemas in the JSON-over-stdin subprocess runner…"| e_wkProfiler
  e_wkRuntime -->|"analytics-rebuild, analytics-migrate, jira-refresh, ducklake-maintenance…"| e_wkOrchestrator
  e_wkRuntime -->|"distribution-mirror after every successful data-refresh [in-process]"| e_wkMirror
  e_wkKeboola -->|"Attaches the project and copies tables to parquet [DuckDB Keboola extension]"| e_keboola
  e_wkKeboola -->|"Export jobs, table metadata and change detection; signed-URL slice downloads…"| e_keboola
  e_wkKeboola -->|"extract.duckdb (_meta and views) and data/*.parquet via atomic publish [File]"| e_extracts
  e_wkKeboola -->|"Atomic parquet publish; disarms an orphaned _remote_attach [in-process]"| e_wkExtractContract
  e_wkKeboola -->|"Endpoint pin in the Storage API clients; config-secret allowlist [in-process]"| e_apiEgressSafety
  e_wkKeboola -->|"table_registry, source_connections and connection secrets; sync_state [SQL]"| e_appState
  e_wkBigQuery -->|"Attaches datasets and creates remote views [DuckDB BigQuery extension]"| e_bigquery
  e_wkBigQuery -->|"Dry-run estimates and labelled Storage Read and jobs API reads…"| e_bigquery
  e_wkBigQuery -->|"ADC access token from the metadata server when no key file is set [HTTP]"| e_gcp
  e_wkBigQuery -->|"Per-user delegated credentials for passthrough reads [in-process]"| e_apiSourceAccess
  e_wkBigQuery -->|"extract.duckdb remote views and materialized data/*.parquet [File]"| e_extracts
  e_wkBigQuery -->|"bq_metadata_cache and table_registry [SQL]"| e_appState
  e_wkBigQuery -->|"Atomic publish, connection resolution and _remote_attach disarm [in-process]"| e_wkExtractContract
  e_wkDatabricks -->|"Runs registered SQL and fetches Arrow results [Statement Execution API]"| e_databricks
  e_wkDatabricks -->|"Optional Unity Catalog ATTACH for local joins [DuckDB uc_catalog]"| e_databricks
  e_wkDatabricks -->|"data/*.parquet and extract.duckdb remote views [File]"| e_extracts
  e_wkDatabricks -->|"Host allowlist check before a token is sent [in-process]"| e_apiEgressSafety
  e_wkDatabricks -->|"table_registry and source_connections [SQL]"| e_appState
  e_wkDatabricks -->|"Atomic publish, connection resolution and _remote_attach disarm [in-process]"| e_wkExtractContract
  e_wkSnowflake -->|"Attaches the account and runs materialized SQL [DuckDB Snowflake extension]"| e_snowflake
  e_wkSnowflake -->|"data/*.parquet and extract.duckdb views [File]"| e_extracts
  e_wkSnowflake -->|"Host allowlist check before the secret is created [in-process]"| e_apiEgressSafety
  e_wkSnowflake -->|"Connection secrets and table_registry [SQL]"| e_appState
  e_wkSnowflake -->|"Atomic publish, connection resolution and _remote_attach disarm [in-process]"| e_wkExtractContract
  e_wkClaudeEnterprise -->|"Reads daily per-user usage and engagement [HTTPS REST]"| e_claudeAnalytics
  e_wkClaudeEnterprise -->|"data/*.parquet and extract.duckdb views [File]"| e_extracts
  e_wkClaudeEnterprise -->|"Connection secrets and table_registry [SQL]"| e_appState
  e_wkClaudeEnterprise -->|"Atomic publish and connection resolution [in-process]"| e_wkExtractContract
  e_wkDriveSync -->|"Lists a folder and exports its Google Docs as text [HTTPS REST]"| e_googleDrive
  e_wkDriveSync -->|"Reads the configured space and its pages through the Atlassian API gateway…"| e_confluenceCloud
  e_wkDriveSync -->|"Ingests prepared documents with original source links [in-process]"| e_apiCollectionsIngest
  e_wkDriveSync -->|"Purges documents removed from their source scope [in-process]"| e_apiCollectionsApi
  e_wkDriveSync -->|"Connection state, service credentials and document mappings [SQL]"| e_appState
  e_wkOrchestrator -->|"Scans and attaches every extract.duckdb read-only; hashes parquet parts [DuckDB]"| e_extracts
  e_wkOrchestrator -->|"Rebuilds master views, or copy-ingests into DuckLake [DuckDB / DuckLake]"| e_analytics
  e_wkOrchestrator -->|"sync_state, view ownership and the rebuild advisory lease [SQL]"| e_appState
  e_wkOrchestrator -->|"Gates _remote_attach replay on registered remote rows [in-process]"| e_wkExtractContract
  e_wkOrchestrator -->|"Takes the DuckLake writer singleton [in-process]"| e_apiDuckdbSessions
  e_wkOrchestrator -->|"Extension, token and attach-host allowlists [in-process]"| e_apiEgressSafety
  e_wkOrchestrator -->|"Replays the BigQuery _remote_attach during a rebuild [DuckDB BigQuery extension]"| e_bigquery
  e_wkOrchestrator -->|"Replays the Keboola _remote_attach [DuckDB Keboola extension]"| e_keboola
  e_wkOrchestrator -->|"Replays the Snowflake _remote_attach [DuckDB Snowflake extension]"| e_snowflake
  e_wkOrchestrator -->|"Replays the Unity Catalog _remote_attach [DuckDB uc_catalog]"| e_databricks
  e_wkOrchestrator -->|"Installs community extensions named by _remote_attach [HTTPS]"| e_duckdbExtensions
  e_wkOrchestrator -->|"Metadata token, attach URL and rebuild_from_registry on attach drift…"| e_wkBigQuery
  e_wkOrchestrator -->|"attach_snowflake, the ADBC driver and the connection token on replay…"| e_wkSnowflake
  e_wkOrchestrator -->|"attach_unity_catalog on replay [in-process]"| e_wkDatabricks
  e_wkOrchestrator -->|"Connection-scoped attach token on replay [in-process]"| e_wkKeboola
  e_wkOrchestrator -->|"Queues analytics-rebuild when the BigQuery attach URL drifts [job queue]"| e_wkRuntime
  e_wkExtractContract -->|"Publishes parquet atomically; removes orphaned _remote_attach rows [File]"| e_extracts
  e_wkExtractContract -->|"Pins and normalizes connection endpoints [in-process]"| e_apiEgressSafety
  e_wkExtractContract -->|"source_connections, connection secrets and remote table_registry rows [SQL]"| e_appState
  e_wkProfiler -->|"read_parquet over data/*.parquet [DuckDB]"| e_extracts
  e_wkProfiler -->|"Reads the metric-to-table map [SQL]"| e_appState
  e_wkMirror -->|"Uploads changed parquet, reads and presigns objects, maintains _mirrored.json…"| e_objectStore
  e_wkMirror -->|"Reads the parquet the manifest already serves [File]"| e_extracts
  e_wkMirror -->|"Distribution bucket and signed-URL mode [in-process]"| e_apiConfig
  e_cliAdminData -->|"agnes admin autodoc-tables prompt and parse core [in-process]"| e_wkProfiler
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_apiAppFactory,e_apiConfig,e_apiEgressSafety,e_apiDuckdbSessions,e_apiQuery,e_apiRemoteEngines,e_apiSourceAccess,e_apiCatalog,e_apiManifest,e_apiCollectionsApi,e_apiCollectionsIngest,e_apiArtifactsBlobStore,e_apiDataAppTables,e_apiInstanceAdmin,e_gwAgentRuns,e_wkRuntime,e_wkKeboola,e_wkBigQuery,e_wkDatabricks,e_wkSnowflake,e_wkClaudeEnterprise,e_wkDriveSync,e_wkOrchestrator,e_wkExtractContract,e_wkProfiler,e_wkMirror,e_cliAdminData component
  class e_appState,e_extracts,e_analytics datastore
  class e_gcp,e_keboola,e_bigquery,e_databricks,e_snowflake,e_claudeAnalytics,e_googleDrive,e_objectStore,e_duckdbExtensions,e_confluenceCloud external
  class e_oneShotExtract infra
```

### role: worker › Document path

Components of `worker` in the group Document path.

```mermaid
flowchart LR
  e_googleDrive["Google Drive<br/>[Software System]"]
  e_sharepoint["Microsoft SharePoint<br/>[Software System]"]
  e_entra["Microsoft Entra ID<br/>[Software System]"]
  e_anthropic["Anthropic API<br/>[Software System]"]
  e_vertex["Google Vertex AI<br/>[Software System]"]
  e_geminiApi["Google Gemini API<br/>[Software System]"]
  e_openaiApi["OpenAI API<br/>[Software System]"]
  e_openaiCompat["OpenAI-compatible endpoint<br/>[Software System]"]
  e_confluenceCloud["Confluence Cloud<br/>[Software System]"]
  e_domino["HCL Domino<br/>[Software System]"]
  e_apiEgressSafety["Egress allowlists and outbound safety<br/>[Component in role: api: Python]"]
  e_apiAudit["Audit log<br/>[Component in role: api: Python]"]
  e_apiGrants["Grant resolution<br/>[Component in role: api: Python]"]
  e_apiPolicies["Table access policies<br/>[Component in role: api: Python, DuckDB]"]
  e_apiCollectionsApi["Collections and fact graph API<br/>[Component in role: api: FastAPI]"]
  e_apiCollectionsIngest["Collections ingestion<br/>[Component in role: api: Python]"]
  e_apiSharepointAccess["SharePoint read scope<br/>[Component in role: api: Python]"]
  e_apiStandingInstructions["Standing instructions<br/>[Component in role: api: Python]"]
  e_apiBuilders["Builder assistants<br/>[Component in role: api: FastAPI]"]
  e_apiArtifacts["Artifacts API<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactsService["Artifacts service<br/>[Component in role: api: Python]"]
  e_apiStore["Store guardrails<br/>[Component in role: api: Python]"]
  e_apiUsage["Usage and sessions admin API<br/>[Component in role: api: FastAPI]"]
  e_apiSessionPipeline["Session pipeline<br/>[Component in role: api: Python]"]
  e_apiLlmObservability["LLM observability and cost<br/>[Component in role: api: Python]"]
  e_apiWalletPayments["Agent wallet payments<br/>[Component in role: api: Python, x402]"]
  e_gwGuardRailGate["Guard-rail decision function<br/>[Component in role: gateway: Python]"]
  e_gwFileIntake["File intake and previews<br/>[Component in role: gateway: Python]"]
  e_wkRuntime["Job runtime<br/>[Component in role: worker: Python]"]
  e_wkProductJobs["Agent, support, voice and wallet jobs<br/>[Component in role: worker: Python]"]
  e_wkMemoryCapture["Corporate memory capture<br/>[Component in role: worker: Python, LLM]"]
  e_wkSessionAnalysis["Session facet analysis<br/>[Component in role: worker: Python, LLM]"]
  e_wkKnowledgePackaging["Knowledge packaging and digests<br/>[Component in role: worker: Python]"]
  e_wkArtifactsJobs["Artifacts maintenance jobs<br/>[Component in role: worker: Python]"]
  e_wkBrainScore["Brain Score runs<br/>[Component in role: worker: Python]"]
  e_wkBrainPages["Brain pages<br/>[Component in role: worker]"]
  e_documentOcrRunner["Optional document OCR runner<br/>[Container in Agnes: Python, Docling.rs, ONNX Runtime]"]
  e_coordination["Coordination backend<br/>[Container in Agnes: in-process #124; Redis]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_stateDisk[("Instance data disk<br/>[Container in Agnes: Filesystem]")]
  e_cliAdminData["Admin commands for data, access and the instance<br/>[Component in agnes CLI: Python]"]
  subgraph b2["Agnes"]
    subgraph b1["role: worker"]
      subgraph b3["Document path"]
        e_wkCrawler["SharePoint crawler<br/>[Component: Python, Microsoft Graph]"]
        e_wkSpPermissions["SharePoint permission store<br/>[Component: Python, Microsoft Graph, SharePoint REST]"]
        e_wkSpFreshness["SharePoint freshness<br/>[Component: Python, Microsoft Graph]"]
        e_wkDocumentSources["Document source synchronization<br/>[Component: Python, HTTPS, PostgreSQL]"]
        e_wkConvert["Document conversion<br/>[Component: Python]"]
        e_wkAnonymize["Anonymization<br/>[Component: Python]"]
        e_wkFacts["Fact extraction<br/>[Component: Python, LLM]"]
        e_wkLlmClient["LLM extraction client<br/>[Component: Python]"]
      end
    end
  end
  e_apiPolicies -->|"agnes_hmac keyed by the instance anonymization key [in-process]"| e_wkAnonymize
  e_apiCollectionsApi -->|"Ontology drafting [in-process]"| e_wkLlmClient
  e_apiCollectionsApi -->|"Ontology builder impact: documents already read and their cost estimate…"| e_wkFacts
  e_apiCollectionsApi -->|"Graph client, subscriptions, shard preview and the source ACL ingest gate…"| e_wkCrawler
  e_apiCollectionsIngest -->|"Text extraction [in-process]"| e_wkConvert
  e_apiBuilders -->|"Builder turn on the configured provider [in-process]"| e_wkLlmClient
  e_apiStandingInstructions -->|"Reads the person's own message with a small model to find the instruction…"| e_wkLlmClient
  e_apiArtifacts -->|"Editor assistant turn on the configured provider [in-process]"| e_wkLlmClient
  e_apiArtifactsService -->|"Drafts decision suggestions [in-process]"| e_wkLlmClient
  e_apiStore -->|"LLM security review and craft review [in-process]"| e_wkLlmClient
  e_apiUsage -->|"Telemetry ask and facet-model resolution [in-process]"| e_wkLlmClient
  e_apiSessionPipeline -->|"Verification and facet extraction [in-process]"| e_wkLlmClient
  e_apiLlmObservability -->|"Anonymizes exported content [in-process]"| e_wkAnonymize
  e_apiWalletPayments -->|"Purchase-intent consistency check [in-process]"| e_wkLlmClient
  e_gwFileIntake -->|"Converts a deck to PDF with LibreOffice [in-process]"| e_wkConvert
  e_gwGuardRailGate -->|"Judges a use and drafts invitation guard rails on the instance's own model…"| e_wkLlmClient
  e_wkRuntime -->|"Runs delegated reader refresh jobs [in-process]"| e_wkDocumentSources
  e_wkDocumentSources -->|"Reads the bound reader’s approved folder, file revisions and content…"| e_sharepoint
  e_wkDocumentSources -->|"Exchanges a delegated refresh token and verifies its reader and tenant [OAuth…"| e_entra
  e_wkDocumentSources -->|"Reads a delegated reader’s Google Drive inventory, file versions and exports…"| e_googleDrive
  e_wkDocumentSources -->|"Reads a delegated reader’s pages and attachment revisions [HTTPS]"| e_confluenceCloud
  e_wkDocumentSources -->|"Reads a delegated reader’s authorized view, notes and attachments [HTTPS]"| e_domino
  e_wkDocumentSources -->|"Prepares authorized documents and attachments [in-process]"| e_wkConvert
  e_wkDocumentSources -->|"Indexes prepared document projections [in-process]"| e_apiCollectionsIngest
  e_wkDocumentSources -->|"Reads scoped vault secrets and publishes revision-bound reader access [SQL]"| e_appState
  e_wkConvert -->|"Sends authorized PDF bytes and selected page numbers for optional…"| e_documentOcrRunner
  e_documentOcrRunner -->|"Produces digest-bound staged OCR results for offline batches [File]"| e_wkConvert
  e_wkRuntime -->|"corpus-extraction, folder reindex, ACL sync [in-process]"| e_wkCrawler
  e_wkRuntime -->|"sharepoint-facts-extraction [in-process]"| e_wkFacts
  e_wkProductJobs -->|"Voice-call summary [in-process]"| e_wkLlmClient
  e_wkCrawler -->|"Delta crawl, item download, permissions and change subscriptions [Microsoft…"| e_sharepoint
  e_wkRuntime -->|"sp-acl-walk, sp-membership-refresh [in-process]"| e_wkSpPermissions
  e_wkSpPermissions -->|"Drive listing, item permissions, site groups and role definitions [Microsoft…"| e_sharepoint
  e_wkSpPermissions -->|"App-only tokens; users' transitive groups, owned groups and account state…"| e_entra
  e_wkSpPermissions -->|"ACL Sets, ACL Bindings, drive leases, Membership Snapshots and their due-now…"| e_appState
  e_wkRuntime -->|"sp-delta, sp-content-delta, sp-acl-refresh, sp-reconcile…"| e_wkSpFreshness
  e_wkSpFreshness -->|"Drive delta, item permissions and change subscriptions [Microsoft Graph]"| e_sharepoint
  e_wkSpFreshness -->|"Permission reads, mapper and the fenced commit of ACL Sets and ACL Bindings…"| e_wkSpPermissions
  e_wkSpFreshness -->|"Corpus ingest and purge of changed content, Graph transport [in-process]"| e_wkCrawler
  e_wkSpFreshness -->|"Directory delta of groups and users (Membership Change Tracking), members of a…"| e_entra
  e_wkSpFreshness -->|"Drive generations, delta cursors, folder tree, ACL Sets, ACL Bindings and…"| e_appState
  e_wkSpPermissions -->|"Publishes sp-readability-invalidate after a walk or membership refresh; holds…"| e_coordination
  e_wkSpFreshness -->|"Publishes sp-readability-invalidate after a permission delta, refresh or…"| e_coordination
  e_wkCrawler -->|"App-only token with certificate credentials [HTTPS]"| e_entra
  e_wkCrawler -->|"Converts each file to markdown [in-process]"| e_wkConvert
  e_wkCrawler -->|"Anonymizes markdown before ingest [in-process]"| e_wkAnonymize
  e_wkCrawler -->|"Ingests the converted document [in-process]"| e_apiCollectionsIngest
  e_wkCrawler -->|"Starts the facts pass after a crawl [in-process]"| e_wkFacts
  e_wkCrawler -->|"One naming rule for mirrored Entra groups [in-process]"| e_apiGrants
  e_wkCrawler -->|"corpus_files, extraction_runs, connection state, mirrored groups and grants…"| e_appState
  e_wkCrawler -->|"Per-connection state files on the frozen DuckDB backend [File]"| e_stateDisk
  e_wkCrawler -->|"Upserts and purges corpus file rows and sweeps fact orphans [in-process]"| e_apiCollectionsApi
  e_wkConvert -->|"Scan OCR and image transcription [HTTPS]"| e_anthropic
  e_wkConvert -->|"Scan OCR and image transcription on Vertex [HTTPS]"| e_vertex
  e_wkConvert -->|"Builds its LLM client through the anonymization client factory [in-process]"| e_wkAnonymize
  e_wkConvert -->|"Model tier and Vertex settings for scan OCR and vision [in-process]"| e_wkLlmClient
  e_wkConvert -->|"Classifies and records provider rate-limit conditions [in-process]"| e_wkFacts
  e_wkAnonymize -->|"LLM entity detection [HTTPS]"| e_anthropic
  e_wkAnonymize -->|"LLM entity detection on Vertex [HTTPS]"| e_vertex
  e_wkAnonymize -->|"Self-hosted detector endpoint [HTTPS]"| e_openaiCompat
  e_wkAnonymize -->|"Detector host and key allowlists [in-process]"| e_apiEgressSafety
  e_wkAnonymize -->|"Audit row when the key is provisioned [in-process]"| e_apiAudit
  e_wkAnonymize -->|"Reads or provisions the anonymization/hmac_key vault row [SQL]"| e_appState
  e_wkFacts -->|"Per-document extraction; Message Batches for bulk passes [HTTPS]"| e_anthropic
  e_wkFacts -->|"Synchronous extraction with per-connection region pinning [HTTPS]"| e_vertex
  e_wkFacts -->|"Model tier and Vertex settings [in-process]"| e_wkLlmClient
  e_wkFacts -->|"Ships facts through the facts ingest core [in-process]"| e_apiCollectionsApi
  e_wkFacts -->|"Graph facts, the LLM response cache and per-connection facts state [SQL]"| e_appState
  e_wkFacts -->|"Builds its LLM client and retry classification through the anonymization…"| e_wkAnonymize
  e_wkLlmClient -->|"Structured extraction [HTTPS]"| e_anthropic
  e_wkLlmClient -->|"Claude on Vertex with application default credentials [HTTPS]"| e_vertex
  e_wkLlmClient -->|"Structured output with progressive fallback [HTTPS]"| e_openaiCompat
  e_wkLlmClient -->|"Gemini models on the in-process runtime, with the AI key or a named provider's…"| e_geminiApi
  e_wkLlmClient -->|"OpenAI models on the in-process runtime, with the AI key or a named provider's…"| e_openaiApi
  e_wkLlmClient -->|"Reads the AI key and each named provider's key from system_secrets [SQL]"| e_appState
  e_wkLlmClient -->|"Base-URL host allowlist [in-process]"| e_apiEgressSafety
  e_wkLlmClient -->|"One trace per call [in-process]"| e_apiLlmObservability
  e_wkMemoryCapture -->|"Signal extraction and improvement proposals [in-process]"| e_wkLlmClient
  e_wkMemoryCapture -->|"Redacts contact details before storing [in-process]"| e_wkAnonymize
  e_wkSessionAnalysis -->|"Facet extraction, Conversation Topic naming, skill drafting and route…"| e_wkLlmClient
  e_wkKnowledgePackaging -->|"Digest regeneration [in-process]"| e_wkLlmClient
  e_wkBrainPages -->|"Subject assignment, page writing and sentence checking, comment classification…"| e_wkLlmClient
  e_wkArtifactsJobs -->|"Summary and code-review prompts [in-process]"| e_wkLlmClient
  e_wkCrawler -->|"Authorizes folder ACL roots and filters per-caller reindex outcomes [in-process]"| e_apiSharepointAccess
  e_wkCrawler -->|"Folder reindex Graph calls share the resource-unit budget once a permission…"| e_coordination
  e_wkCrawler -->|"Folder reindex hides a rewritten file's ACL Binding and writes it back…"| e_wkSpPermissions
  e_wkBrainScore -->|"Reads an Expected answer into checks, judges an answer and diagnoses a miss…"| e_wkLlmClient
  e_cliAdminData -->|"agnes admin autodoc generates table descriptions [in-process]"| e_wkLlmClient
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_apiEgressSafety,e_apiAudit,e_apiGrants,e_apiPolicies,e_apiCollectionsApi,e_apiCollectionsIngest,e_apiSharepointAccess,e_apiStandingInstructions,e_apiBuilders,e_apiArtifacts,e_apiArtifactsService,e_apiStore,e_apiUsage,e_apiSessionPipeline,e_apiLlmObservability,e_apiWalletPayments,e_gwGuardRailGate,e_gwFileIntake,e_wkRuntime,e_wkProductJobs,e_wkCrawler,e_wkSpPermissions,e_wkSpFreshness,e_wkDocumentSources,e_wkConvert,e_wkAnonymize,e_wkFacts,e_wkLlmClient,e_wkMemoryCapture,e_wkSessionAnalysis,e_wkKnowledgePackaging,e_wkArtifactsJobs,e_wkBrainScore,e_wkBrainPages,e_cliAdminData component
  class e_appState,e_stateDisk datastore
  class e_googleDrive,e_sharepoint,e_entra,e_anthropic,e_vertex,e_geminiApi,e_openaiApi,e_openaiCompat,e_confluenceCloud,e_domino external
  class e_documentOcrRunner,e_coordination infra
```

### role: worker › Content and analytics

Components of `worker` in the group Content and analytics.

```mermaid
flowchart LR
  e_anthropic["Anthropic API<br/>[Software System]"]
  e_decisionModel["Decision model<br/>[Software System]"]
  e_sensitivityProvider["Sensitivity provider<br/>[Software System]"]
  e_marketplaceRepos["Marketplace git repositories<br/>[Software System]"]
  e_webhookReceivers["Webhook receivers<br/>[Software System]"]
  e_otlpCollector["OTLP collector<br/>[Software System]"]
  e_confluence["Atlassian Confluence<br/>[Software System]"]
  e_apiEgressSafety["Egress allowlists and outbound safety<br/>[Component in role: api: Python]"]
  e_apiRepoFactory["Repositories factory<br/>[Component in role: api: Python]"]
  e_apiQuery["Query API<br/>[Component in role: api: FastAPI, DuckDB]"]
  e_apiManifest["Distribution and sync API<br/>[Component in role: api: FastAPI]"]
  e_apiSemanticEngine["Semantic layer engine<br/>[Component in role: api: Python]"]
  e_apiKnowledgeApi["Corporate memory and knowledge API<br/>[Component in role: api: FastAPI]"]
  e_apiDecisions["Company decisions API<br/>[Component in role: api: FastAPI]"]
  e_apiKnowledgeRepository["Personal Knowledge Repository API<br/>[Component in role: api: FastAPI]"]
  e_apiMonitoring["Monitored indicators<br/>[Component in role: api: FastAPI, Python]"]
  e_apiAgentsApi["Agent profiles API<br/>[Component in role: api: FastAPI]"]
  e_apiBroker["Secret broker<br/>[Component in role: api: FastAPI]"]
  e_apiAgentAuthority["Agent authority and runs<br/>[Component in role: api: Python]"]
  e_apiArtifacts["Artifacts API<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactsService["Artifacts service<br/>[Component in role: api: Python]"]
  e_apiArtifactsLiveData["Artifacts live data<br/>[Component in role: api: Python, DuckDB]"]
  e_apiArtifactsBlobStore["Artifacts blob store<br/>[Component in role: api: Python, S3]"]
  e_apiSearchModelClient["Search model client<br/>[Component in role: api: Python, httpx]"]
  e_apiSheetEngine["Sheet engine<br/>[Component in role: api: Python, IronCalc]"]
  e_apiMarketplaceApi["Marketplace and Store API<br/>[Component in role: api: FastAPI]"]
  e_apiMarketplaceServer["Aggregated marketplace server<br/>[Component in role: api: FastAPI, git]"]
  e_apiBuiltinMarketplace["Built-in marketplace plugins<br/>[Component in role: api: Claude Code plugins]"]
  e_apiInstanceAdmin["Instance admin and operations<br/>[Component in role: api: FastAPI]"]
  e_apiUsage["Usage and sessions admin API<br/>[Component in role: api: FastAPI]"]
  e_apiSessionTelemetry["Session telemetry and search<br/>[Component in role: api: Python]"]
  e_apiSessionPipeline["Session pipeline<br/>[Component in role: api: Python]"]
  e_apiNotify["Notifications and operator mirrors<br/>[Component in role: api: Python]"]
  e_gwChatManager["ChatManager<br/>[Component in role: gateway: Python]"]
  e_gwToolRuntime["Tools runtime<br/>[Component in role: gateway: Python, Pydantic AI]"]
  e_wkRuntime["Job runtime<br/>[Component in role: worker: Python]"]
  e_wkDeliveries["Outbound deliveries<br/>[Component in role: worker: Python, HTTPS]"]
  e_wkAnonymize["Anonymization<br/>[Component in role: worker: Python]"]
  e_wkLlmClient["LLM extraction client<br/>[Component in role: worker: Python]"]
  e_coordination["Coordination backend<br/>[Container in Agnes: in-process #124; Redis]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_stateDisk[("Instance data disk<br/>[Container in Agnes: Filesystem]")]
  subgraph b2["Agnes"]
    subgraph b1["role: worker"]
      subgraph b3["Content and analytics"]
        e_wkMonitoring["Indicator evaluation<br/>[Component: Python, LLM]"]
        e_wkMemoryCapture["Corporate memory capture<br/>[Component: Python, LLM]"]
        e_wkMemoryChecks["Corporate memory checks<br/>[Component: Python, LLM]"]
        e_wkSessionAnalysis["Session facet analysis<br/>[Component: Python, LLM]"]
        e_wkSessionCollector["Session collector<br/>[Component: Python]"]
        e_wkCapabilityEvidence["Capability evidence<br/>[Component: Python]"]
        e_wkOntologyProposal["Ontology auto proposal<br/>[Component: Python, LLM]"]
        e_wkExtractionSweep["Graph extraction sweep<br/>[Component: Python]"]
        e_wkGraphRecords["Record Route sweep<br/>[Component: Python]"]
        e_wkKnowledgePackaging["Knowledge packaging and digests<br/>[Component: Python]"]
        e_wkMarketplaceSync["Marketplace sync<br/>[Component: Python, git]"]
        e_wkKnowledgeRepositoryIndex["Personal Knowledge Repository index<br/>[Component: Python, git, LLM]"]
        e_wkArtifactsJobs["Artifacts maintenance jobs<br/>[Component: Python]"]
        e_wkBrainScore["Brain Score runs<br/>[Component: Python]"]
        e_wkBrainPages["Brain pages<br/>[Component]"]
        e_wkBrainTesting["Brain test cleanup<br/>[Component]"]
      end
    end
  end
  e_apiManifest -->|"Lists packaged Collection files in the manifest [in-process]"| e_wkKnowledgePackaging
  e_apiKnowledgeApi -->|"Proposal review, item retirement, problem reports queued for the improvement…"| e_wkMemoryCapture
  e_apiDecisions -->|"Deciding a memory-conflict request applies or rejects its proposal in the same…"| e_wkMemoryCapture
  e_apiAgentsApi -->|"Stores explicit-capture memory signals from remember and a suggested note…"| e_wkMemoryCapture
  e_apiAgentsApi -->|"Queues a direct-only corporate-memory-improve run [job queue]"| e_wkMemoryCapture
  e_apiMonitoring -->|"Admits durable manual evaluations [job queue]"| e_wkMonitoring
  e_apiArtifacts -->|"Queues an admin-triggered GC [job queue]"| e_wkArtifactsJobs
  e_apiArtifacts -->|"Suggests a summary on request, sends the telemetry test batch, reads and…"| e_wkArtifactsJobs
  e_apiArtifactsService -->|"Queues summarize and the security review for each head version [job queue]"| e_wkArtifactsJobs
  e_apiMarketplaceApi -->|"Sync now in the request process [in-process]"| e_wkMarketplaceSync
  e_apiInstanceAdmin -->|"Regenerates knowledge digests on the scheduler's call [in-process]"| e_wkKnowledgePackaging
  e_apiInstanceAdmin -->|"Runs the Record Route sweep at an admin's request [in-process]"| e_wkGraphRecords
  e_apiInstanceAdmin -->|"Runs the session collector on the scheduler's call [in-process]"| e_wkSessionCollector
  e_apiUsage -->|"Queues session-facets, session-topics-fit and route-compare [job queue]"| e_wkSessionAnalysis
  e_apiSessionTelemetry -->|"Queues client-session-projection [job queue]"| e_wkSessionAnalysis
  e_apiSessionTelemetry -->|"Queues private-session-batch-purge [job queue]"| e_wkSessionAnalysis
  e_apiSessionPipeline -->|"Facet decisions shared with the chat driver [in-process]"| e_wkSessionAnalysis
  e_apiSessionPipeline -->|"Captures memory signals [in-process]"| e_wkMemoryCapture
  e_apiKnowledgeRepository -->|"Queues knowledge-repository-index after every change of HEAD, and the person's…"| e_wkKnowledgeRepositoryIndex
  e_wkRuntime -->|"marketplaces-sync [in-process]"| e_wkMarketplaceSync
  e_wkRuntime -->|"corporate-memory-improve [in-process]"| e_wkMemoryCapture
  e_wkRuntime -->|"corporate-memory-check and corporate-memory-recheck, claimed only by a process…"| e_wkMemoryChecks
  e_wkRuntime -->|"session-collector [in-process]"| e_wkSessionCollector
  e_wkRuntime -->|"knowledge-packaging [in-process]"| e_wkKnowledgePackaging
  e_wkRuntime -->|"ontology-auto-proposal [in-process]"| e_wkOntologyProposal
  e_wkRuntime -->|"graph-record-reconcile [in-process]"| e_wkGraphRecords
  e_wkRuntime -->|"graph-extraction-sweep [in-process]"| e_wkExtractionSweep
  e_wkRuntime -->|"brain-pages-sync, brain-pages-settle and brain-pages-audit [in-process]"| e_wkBrainPages
  e_wkRuntime -->|"brain-test-cleanup [in-process]"| e_wkBrainTesting
  e_wkRuntime -->|"brain-score-run, claimed only by a process that runs chat [in-process]"| e_wkBrainScore
  e_wkRuntime -->|"artifacts blob delete, reconcile, summarize, code-review, usage, visit-closing…"| e_wkArtifactsJobs
  e_wkRuntime -->|"knowledge-repository-index [in-process]"| e_wkKnowledgeRepositoryIndex
  e_wkKnowledgeRepositoryIndex -->|"Reads each person's bare repository at HEAD [git]"| e_stateDisk
  e_wkKnowledgeRepositoryIndex -->|"knowledge_repository_files, _chunks and _links rows and indexed_sha [SQL]"| e_appState
  e_wkKnowledgeRepositoryIndex -->|"Repository-derived personal notes through the capture dispatcher…"| e_wkMemoryCapture
  e_wkRuntime -->|"Dispatches sweep and evaluation jobs with current lease claims [in-process]"| e_wkMonitoring
  e_wkMonitoring -->|"Durable evaluations, observations, source proofs and finding revisions…"| e_apiRepoFactory
  e_wkMonitoring -->|"Selected profile and current audience intersection [in-process]"| e_apiAgentAuthority
  e_wkMonitoring -->|"Selected-agent evaluation with the monitoring-only read toolset [in-process]"| e_gwToolRuntime
  e_wkMonitoring -->|"Updates stable per-person finding notifications [in-process]"| e_apiNotify
  e_wkMonitoring -->|"Refreshes and reads authorized numeric snapshots [in-process]"| e_apiArtifactsLiveData
  e_wkMonitoring -->|"Reads shared artifact context under the evaluation authority [in-process]"| e_apiArtifactsService
  e_wkMonitoring -->|"Resolves and checks metric source dependencies [in-process]"| e_apiQuery
  e_wkMonitoring -->|"Resolves the evaluator's currently served skill set [in-process]"| e_apiMarketplaceServer
  e_wkMonitoring -->|"Reads authorized evaluator skill content [in-process]"| e_apiMarketplaceApi
  e_wkRuntime -->|"session-facets, session-topics, session-taxonomy-name, session-failure-issues…"| e_wkSessionAnalysis
  e_wkOntologyProposal -->|"One structured ontology proposal call [HTTPS]"| e_anthropic
  e_wkMemoryCapture -->|"Signal extraction and improvement proposals [in-process]"| e_wkLlmClient
  e_wkMemoryCapture -->|"Conversation records and knowledge-signal references [in-process]"| e_wkSessionAnalysis
  e_wkMemoryCapture -->|"Redacts contact details before storing [in-process]"| e_wkAnonymize
  e_wkMemoryCapture -->|"memory_signals with their claim leases, improvement proposals, memory_items…"| e_appState
  e_wkMemoryCapture -->|"Applies an approved semantic finding as a semantic annotation [in-process]"| e_apiSemanticEngine
  e_wkMemoryCapture -->|"Opens a decision request for a contradiction whose author does not own the…"| e_apiDecisions
  e_wkMemoryChecks -->|"Runs each check attempt as a headless one-shot turn on the live ChatManager…"| e_gwChatManager
  e_wkMemoryChecks -->|"Check turns, drafting and grading are labelled memory_check_run…"| e_apiBroker
  e_wkMemoryChecks -->|"Reads proposals and items; an applied proposal's checks become its item's…"| e_wkMemoryCapture
  e_wkMemoryChecks -->|"memory_checks, check evaluations and runs, the llm_calls ledger for the daily…"| e_appState
  e_wkSessionAnalysis -->|"Facet extraction, Conversation Topic naming, skill drafting and route…"| e_wkLlmClient
  e_wkSessionAnalysis -->|"Conversation export as NDJSON batches to an allowlisted endpoint [HTTPS]"| e_webhookReceivers
  e_wkSessionAnalysis -->|"Conversations to rate, with secrets masked, under the bearer token from the…"| e_sensitivityProvider
  e_wkSessionAnalysis -->|"Session pieces to rate for sensitivity, with secrets masked, under the bearer…"| e_decisionModel
  e_wkMemoryCapture -->|"Fast path: each new message of a person and the answer before it, to score as…"| e_decisionModel
  e_wkSessionAnalysis -->|"Chat sessions and messages, facets, topics and export watermarks [SQL]"| e_appState
  e_wkCapabilityEvidence -->|"capabilities and capability_evidence; reads help_records, artifact_reads…"| e_appState
  e_wkSessionAnalysis -->|"Conversation export records, client-session projection and usage events…"| e_apiSessionTelemetry
  e_wkSessionAnalysis -->|"session-facets captures memory signals [in-process]"| e_wkMemoryCapture
  e_wkSessionAnalysis -->|"Mirrors the issue reports it files for recurring tool failures [in-process]"| e_apiNotify
  e_wkSessionCollector -->|"Copies home-directory transcripts into /data/user_sessions [File]"| e_stateDisk
  e_wkGraphRecords -->|"Tables, metrics and artifacts it reads, and the Claims and source anchors it…"| e_appState
  e_wkExtractionSweep -->|"Newest indexed change per Collection, and the job it queues [SQL]"| e_appState
  e_wkOntologyProposal -->|"Collection files and chunk text it samples, and the ontology draft it writes…"| e_appState
  e_wkKnowledgePackaging -->|"Digest regeneration [in-process]"| e_wkLlmClient
  e_wkKnowledgePackaging -->|"Packaged knowledge files under DATA_DIR/knowledge [File]"| e_stateDisk
  e_wkKnowledgePackaging -->|"Corpus chunks and files, file corpora and knowledge_digests [SQL]"| e_appState
  e_wkMarketplaceSync -->|"Shallow clone or fetch and reset [git]"| e_marketplaceRepos
  e_wkMarketplaceSync -->|"Mirrors cover images and docs named in marketplace-metadata.json [HTTPS]"| e_marketplaceRepos
  e_wkMarketplaceSync -->|"Copies the bundled marketplace onto the data volume at boot [in-process]"| e_apiBuiltinMarketplace
  e_wkMarketplaceSync -->|"Invalidates the served zip and git caches after a sync [in-process]"| e_apiMarketplaceServer
  e_wkMarketplaceSync -->|"Marketplace clones [File]"| e_stateDisk
  e_wkMarketplaceSync -->|"marketplace_registry rows and sync state [SQL]"| e_appState
  e_wkMarketplaceSync -->|"Fetches external marketplace assets through the SSRF-safe client [in-process]"| e_apiEgressSafety
  e_wkBrainPages -->|"Publishes Brain Pages and Brain Spaces with origin brain (access is read live…"| e_apiArtifactsService
  e_wkBrainPages -->|"Records item_report and explicit_capture signals for classified comments on a…"| e_wkMemoryCapture
  e_wkBrainPages -->|"Subject assignment, page writing and sentence checking, comment classification…"| e_wkLlmClient
  e_wkBrainPages -->|"Subjects, item assignments, restructure history, per-sentence sources, comment…"| e_appState
  e_wkBrainTesting -->|"Deletes the rows a Brain Score run tagged and marks its test data deleted [SQL]"| e_appState
  e_wkArtifactsJobs -->|"Deletes and lists artifact objects; reads stored revisions and files and…"| e_apiArtifactsBlobStore
  e_wkArtifactsJobs -->|"Reads version content and records review state; creates the Sheet of an…"| e_apiArtifactsService
  e_wkArtifactsJobs -->|"Writes an imported Confluence database into a Sheet workbook and reads it back…"| e_apiSheetEngine
  e_wkArtifactsJobs -->|"Summary and code-review prompts [in-process]"| e_wkLlmClient
  e_wkArtifactsJobs -->|"Pinned-IP transport for the telemetry export [in-process]"| e_wkDeliveries
  e_wkArtifactsJobs -->|"Notifies the author of a review verdict [in-process]"| e_apiNotify
  e_wkArtifactsJobs -->|"Artifact usage as OTLP logs [HTTPS]"| e_otlpCollector
  e_wkArtifactsJobs -->|"artifacts-reconcile lease [in-process or Redis]"| e_coordination
  e_wkArtifactsJobs -->|"Blob-deletion outbox, reserved versions, counters, usage records, the search…"| e_appState
  e_wkArtifactsJobs -->|"Read-only inventory of the one allowed site: spaces, permissions, pages…"| e_confluence
  e_wkArtifactsJobs -->|"Embeds heading sections of home documents and Pages for semantic search…"| e_apiSearchModelClient
  e_wkBrainScore -->|"Runs each answer as a headless chat session bound to the Persona on the live…"| e_gwChatManager
  e_wkBrainScore -->|"Reads an Expected answer into checks, judges an answer and diagnoses a miss…"| e_wkLlmClient
  e_wkBrainScore -->|"Runs, attempts, grades, reserved cost and diagnoses; reads sets, questions and…"| e_appState
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_apiEgressSafety,e_apiRepoFactory,e_apiQuery,e_apiManifest,e_apiSemanticEngine,e_apiKnowledgeApi,e_apiDecisions,e_apiKnowledgeRepository,e_apiMonitoring,e_apiAgentsApi,e_apiBroker,e_apiAgentAuthority,e_apiArtifacts,e_apiArtifactsService,e_apiArtifactsLiveData,e_apiArtifactsBlobStore,e_apiSearchModelClient,e_apiSheetEngine,e_apiMarketplaceApi,e_apiMarketplaceServer,e_apiBuiltinMarketplace,e_apiInstanceAdmin,e_apiUsage,e_apiSessionTelemetry,e_apiSessionPipeline,e_apiNotify,e_gwChatManager,e_gwToolRuntime,e_wkRuntime,e_wkDeliveries,e_wkAnonymize,e_wkLlmClient,e_wkMonitoring,e_wkMemoryCapture,e_wkMemoryChecks,e_wkSessionAnalysis,e_wkSessionCollector,e_wkCapabilityEvidence,e_wkOntologyProposal,e_wkExtractionSweep,e_wkGraphRecords,e_wkKnowledgePackaging,e_wkMarketplaceSync,e_wkKnowledgeRepositoryIndex,e_wkArtifactsJobs,e_wkBrainScore,e_wkBrainPages,e_wkBrainTesting component
  class e_appState,e_stateDisk datastore
  class e_anthropic,e_decisionModel,e_sensitivityProvider,e_marketplaceRepos,e_webhookReceivers,e_otlpCollector,e_confluence external
  class e_coordination infra
```

### agnes CLI › Core

Components of `cli` in the group Core.

```mermaid
flowchart LR
  e_caddy["Caddy<br/>[Container in Agnes: Caddy]"]
  e_apiAuthProviders["Sign-in providers<br/>[Component in role: api: Python, OIDC]"]
  e_apiPatResolver["Caller resolution<br/>[Component in role: api: Python]"]
  e_apiIdentityApi["Users, groups and tokens API<br/>[Component in role: api: FastAPI]"]
  e_apiOnboarding["Onboarding and self-service API<br/>[Component in role: api: FastAPI]"]
  e_apiWeb["Web pages<br/>[Component in role: api: FastAPI, Jinja2]"]
  e_gwAgentSessions["Agent sessions API<br/>[Component in role: gateway: FastAPI, SSE]"]
  e_cliConverge["Init, update and hooks<br/>[Component in agnes CLI: Python]"]
  e_cliClients["User scope and agent-client adapters<br/>[Component in agnes CLI: Python]"]
  e_cliAgents["Agents, chat and wallet commands<br/>[Component in agnes CLI: Python]"]
  subgraph b2["Analyst workstation"]
    subgraph b1["agnes CLI"]
      subgraph b3["Core"]
        e_cliCore["CLI core and HTTP client<br/>[Component: Python, Typer]"]
        e_cliAuth["Sign-in and tokens<br/>[Component: Python]"]
        e_cliSharedContracts["CLI and server shared contracts<br/>[Component: Python]"]
      end
    end
  end
  e_apiPatResolver -->|"Raises the 401 literals the CLI matches [in-process]"| e_cliSharedContracts
  e_apiWeb -->|"Client capability table [in-process]"| e_cliSharedContracts
  e_gwAgentSessions -->|"Transcript-part caps [in-process]"| e_cliSharedContracts
  e_cliCore -->|"Every server call: JSON REST with a bearer PAT [HTTPS]"| e_caddy
  e_cliCore -->|"Matches the 401 detail literals [in-process]"| e_cliSharedContracts
  e_cliAuth -->|"Loopback login: /cli/auth/start and /cli/auth/exchange; /api/me; refresh my…"| e_apiOnboarding
  e_cliAuth -->|"Personal access tokens under /auth/tokens [HTTPS]"| e_apiIdentityApi
  e_cliAuth -->|"Password login and group refresh [HTTPS]"| e_apiAuthProviders
  e_cliConverge -->|"Client ids and the launcher word [in-process]"| e_cliSharedContracts
  e_cliClients -->|"Client capability table [in-process]"| e_cliSharedContracts
  e_cliAgents -->|"Transcript-part caps [in-process]"| e_cliSharedContracts
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef infra fill:#444444,stroke:#222222,color:#ffffff
  class e_apiAuthProviders,e_apiPatResolver,e_apiIdentityApi,e_apiOnboarding,e_apiWeb,e_gwAgentSessions,e_cliCore,e_cliAuth,e_cliSharedContracts,e_cliConverge,e_cliClients,e_cliAgents component
  class e_caddy infra
```

### agnes CLI › Data

Components of `cli` in the group Data.

```mermaid
flowchart LR
  e_objectStore["Object store<br/>[Software System]"]
  e_apiDirectory["Directory API<br/>[Component in role: api: FastAPI]"]
  e_apiPeople["People API<br/>[Component in role: api: FastAPI]"]
  e_apiQuery["Query API<br/>[Component in role: api: FastAPI, DuckDB]"]
  e_apiCatalog["Catalog and table metadata API<br/>[Component in role: api: FastAPI, Arrow]"]
  e_apiManifest["Distribution and sync API<br/>[Component in role: api: FastAPI]"]
  e_apiSourceConnections["Source connections<br/>[Component in role: api: FastAPI]"]
  e_apiSemanticApi["Semantic layer API<br/>[Component in role: api: FastAPI]"]
  e_apiKnowledgeApi["Corporate memory and knowledge API<br/>[Component in role: api: FastAPI]"]
  e_apiDecisions["Company decisions API<br/>[Component in role: api: FastAPI]"]
  e_apiCollectionsApi["Collections and fact graph API<br/>[Component in role: api: FastAPI]"]
  e_apiKnowledgeSearch["Knowledge search<br/>[Component in role: api: Python, Postgres FTS]"]
  e_apiKnowledgeRepository["Personal Knowledge Repository API<br/>[Component in role: api: FastAPI]"]
  e_apiOnboarding["Onboarding and self-service API<br/>[Component in role: api: FastAPI]"]
  e_cliConverge["Init, update and hooks<br/>[Component in agnes CLI: Python]"]
  e_cliPush["Session and content upload<br/>[Component in agnes CLI: Python]"]
  e_cliMcp["Stdio MCP server<br/>[Component in agnes CLI: Python, MCP]"]
  e_localAnalytics[("Local analytics<br/>[Container in Analyst workstation: DuckDB, Parquet]")]
  e_claudeCode["Claude Code workspace<br/>[Container in Analyst workstation: Claude Code]"]
  subgraph b2["Analyst workstation"]
    subgraph b1["agnes CLI"]
      subgraph b3["Data"]
        e_cliPull["Pull and distribution sync<br/>[Component: Python, DuckDB]"]
        e_cliQuery["Query, catalog and snapshots<br/>[Component: Python, DuckDB]"]
        e_cliKnowledge["Knowledge, semantics and sources commands<br/>[Component: Python]"]
      end
    end
  end
  e_cliPull -->|"GET /api/sync/manifest and /api/data/{table}; pull confirmation [HTTPS]"| e_apiManifest
  e_cliPull -->|"Memory bundle, knowledge digests and knowledge packages [HTTPS]"| e_apiKnowledgeApi
  e_cliPull -->|"Decisions bundle, written to .claude/rules/km_decisions.md [HTTPS]"| e_apiDecisions
  e_cliPull -->|"Semantic-model bundle [HTTPS]"| e_apiSemanticApi
  e_cliPull -->|"Downloads a table from its signed URL, md5-verified [HTTPS]"| e_objectStore
  e_cliPull -->|"Stores parquet and rebuilds local views [DuckDB]"| e_localAnalytics
  e_cliPull -->|"Writes .claude/rules/km_*.md and ka_*.md [File]"| e_claudeCode
  e_cliPull -->|"Auto-snapshots access-policied tables through /api/v2/scan; agnes watch polls…"| e_apiCatalog
  e_cliQuery -->|"Server-side execution: POST /api/query [HTTPS]"| e_apiQuery
  e_cliQuery -->|"/api/v2/scan for snapshots; schema, sample, catalog, profiles and metrics…"| e_apiCatalog
  e_cliQuery -->|"/api/knowledge/search [HTTPS]"| e_apiKnowledgeApi
  e_cliQuery -->|"Read-only SELECT and local snapshots; pulled knowledge files [DuckDB]"| e_localAnalytics
  e_cliQuery -->|"Reuses the server's retrieval scoring [in-process]"| e_apiKnowledgeSearch
  e_cliQuery -->|"Spools local query runs as audit events [File]"| e_cliPush
  e_cliKnowledge -->|"Semantic models, their annotations and feedback [HTTPS]"| e_apiSemanticApi
  e_cliKnowledge -->|"Glossary [HTTPS]"| e_apiCatalog
  e_cliKnowledge -->|"Collections and the fact graph [HTTPS]"| e_apiCollectionsApi
  e_cliKnowledge -->|"/api/decisions, /api/decision-requests [HTTPS]"| e_apiDecisions
  e_cliKnowledge -->|"agnes knowledge-repo: the caller's own repository, Local-Only Paths, writer…"| e_apiKnowledgeRepository
  e_cliKnowledge -->|"Documentation and the connector manifest [HTTPS]"| e_apiOnboarding
  e_cliKnowledge -->|"Connector attachments [HTTPS]"| e_apiManifest
  e_cliKnowledge -->|"Per-user data-source credentials [HTTPS]"| e_apiSourceConnections
  e_cliConverge -->|"Runs the data pull step [in-process]"| e_cliPull
  e_cliMcp -->|"pull tool runs the data pull [in-process]"| e_cliPull
  e_cliMcp -->|"Snapshot tools and local knowledge search [in-process]"| e_cliQuery
  e_cliKnowledge -->|"agnes directory person and unit [HTTPS]"| e_apiDirectory
  e_cliKnowledge -->|"agnes directory search, units, reporting-lines, job-description and…"| e_apiPeople
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef container fill:#438dd5,stroke:#2e6295,color:#ffffff
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  class e_apiDirectory,e_apiPeople,e_apiQuery,e_apiCatalog,e_apiManifest,e_apiSourceConnections,e_apiSemanticApi,e_apiKnowledgeApi,e_apiDecisions,e_apiCollectionsApi,e_apiKnowledgeSearch,e_apiKnowledgeRepository,e_apiOnboarding,e_cliPull,e_cliQuery,e_cliKnowledge,e_cliConverge,e_cliPush,e_cliMcp component
  class e_claudeCode container
  class e_localAnalytics datastore
  class e_objectStore external
```

### agnes CLI › Workspace convergence

Components of `cli` in the group Workspace convergence.

```mermaid
flowchart LR
  e_packageIndex["Python package index<br/>[Software System]"]
  e_apiIdentityApi["Users, groups and tokens API<br/>[Component in role: api: FastAPI]"]
  e_apiQuery["Query API<br/>[Component in role: api: FastAPI, DuckDB]"]
  e_apiCatalog["Catalog and table metadata API<br/>[Component in role: api: FastAPI, Arrow]"]
  e_apiManifest["Distribution and sync API<br/>[Component in role: api: FastAPI]"]
  e_apiKnowledgeApi["Corporate memory and knowledge API<br/>[Component in role: api: FastAPI]"]
  e_apiCollectionsApi["Collections and fact graph API<br/>[Component in role: api: FastAPI]"]
  e_apiMcpSources["MCP sources<br/>[Component in role: api: FastAPI, MCP]"]
  e_apiWorkspaceTemplates["Workspace templates and prompts<br/>[Component in role: api: Python, Jinja2]"]
  e_apiDataApps["Hosted data apps<br/>[Component in role: api: FastAPI]"]
  e_apiDataAppViews["Agent access to data apps<br/>[Component in role: api: FastAPI]"]
  e_apiOnboarding["Onboarding and self-service API<br/>[Component in role: api: FastAPI]"]
  e_apiUsage["Usage and sessions admin API<br/>[Component in role: api: FastAPI]"]
  e_apiIssues["Issue reports and support mirror<br/>[Component in role: api: FastAPI]"]
  e_gwChatApi["Chat API<br/>[Component in role: gateway: FastAPI, WebSocket]"]
  e_sandbox["Chat sandbox<br/>[Container in Agnes: Docker]"]
  e_cliSharedContracts["CLI and server shared contracts<br/>[Component in agnes CLI: Python]"]
  e_cliPull["Pull and distribution sync<br/>[Component in agnes CLI: Python, DuckDB]"]
  e_cliQuery["Query, catalog and snapshots<br/>[Component in agnes CLI: Python, DuckDB]"]
  e_cliStack["Stack, library and marketplace commands<br/>[Component in agnes CLI: Python]"]
  e_localAnalytics[("Local analytics<br/>[Container in Analyst workstation: DuckDB, Parquet]")]
  e_claudeCode["Claude Code workspace<br/>[Container in Analyst workstation: Claude Code]"]
  e_codex["Codex workspace<br/>[Container in Analyst workstation: OpenAI Codex CLI]"]
  e_grokBot["Grok Bot computer<br/>[Container in Analyst workstation: Grok Bot]"]
  subgraph b2["Analyst workstation"]
    subgraph b1["agnes CLI"]
      subgraph b3["Workspace convergence"]
        e_cliConverge["Init, update and hooks<br/>[Component: Python]"]
        e_cliPush["Session and content upload<br/>[Component: Python]"]
        e_cliClients["User scope and agent-client adapters<br/>[Component: Python]"]
        e_cliMcp["Stdio MCP server<br/>[Component: Python, MCP]"]
      end
    end
  end
  e_sandbox -->|"Runs the agnes stdio MCP server per session [stdio]"| e_cliMcp
  e_cliQuery -->|"Spools local query runs as audit events [File]"| e_cliPush
  e_cliConverge -->|"Server-rendered CLAUDE.md, the initial workspace template, connector params…"| e_apiOnboarding
  e_cliConverge -->|"Workspace hooks, status line, slash commands and the CLAUDE.md profile block…"| e_claudeCode
  e_cliConverge -->|"Re-converges the Codex workspace configuration [File]"| e_codex
  e_cliConverge -->|"Copies the marketplace skills into the Bot's skill folder and removes the ones…"| e_grokBot
  e_cliConverge -->|"Runs the data pull step [in-process]"| e_cliPull
  e_cliConverge -->|"Runs the marketplace step [in-process]"| e_cliStack
  e_cliConverge -->|"Client ids and the launcher word [in-process]"| e_cliSharedContracts
  e_cliConverge -->|"Applies the initial workspace template with the shared extract and update…"| e_apiWorkspaceTemplates
  e_cliConverge -->|"Runs the user-scope, telemetry and Codex workspace steps [in-process]"| e_cliClients
  e_cliConverge -->|"Records the content-export policy and retracts sessions marked private…"| e_cliPush
  e_cliConverge -->|"uv resolves dependencies when it installs or self-upgrades the CLI [HTTPS]"| e_packageIndex
  e_cliPush -->|"Reads session transcripts and CLAUDE.local.md [File]"| e_claudeCode
  e_cliPush -->|"Reads Codex rollout files [File]"| e_codex
  e_cliPush -->|"POST /api/upload/sessions, local-md and audit-events [HTTPS]"| e_apiManifest
  e_cliClients -->|"User-scope rails, hook, MCP entry and OTLP environment [File + claude CLI]"| e_claudeCode
  e_cliClients -->|"config.toml with the MCP entry and OTLP exporter; hooks plugin [File + codex…"| e_codex
  e_cliClients -->|"Mints the telemetry token [HTTPS]"| e_apiIdentityApi
  e_cliClients -->|"Probes the OTLP ingest endpoint [HTTPS]"| e_apiUsage
  e_cliClients -->|"Client capability table [in-process]"| e_cliSharedContracts
  e_cliMcp -->|"Catalog, schema and sample tools [HTTPS]"| e_apiCatalog
  e_cliMcp -->|"Query tool [HTTPS]"| e_apiQuery
  e_cliMcp -->|"Collections tools [HTTPS]"| e_apiCollectionsApi
  e_cliMcp -->|"Issue tools [HTTPS]"| e_apiIssues
  e_cliMcp -->|"Data app tools [HTTPS]"| e_apiDataApps
  e_cliMcp -->|"Data app read and action tools [HTTPS]"| e_apiDataAppViews
  e_cliMcp -->|"Passthrough tools and the caller's own source credentials [HTTPS]"| e_apiMcpSources
  e_cliMcp -->|"Local-scope queries [DuckDB]"| e_localAnalytics
  e_cliMcp -->|"pull tool runs the data pull [in-process]"| e_cliPull
  e_cliMcp -->|"Snapshot tools and local knowledge search [in-process]"| e_cliQuery
  e_cliMcp -->|"knowledge_search tool [HTTPS]"| e_apiKnowledgeApi
  e_cliMcp -->|"chat_upload_file tool [HTTPS]"| e_gwChatApi
  e_cliMcp -->|"Finds the session it serves in the Windows process table, shared with the…"| e_cliConverge
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef container fill:#438dd5,stroke:#2e6295,color:#ffffff
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef ephemeral fill:#6a1b9a,stroke:#4a126b,color:#ffffff,stroke-dasharray:5 4
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  class e_apiIdentityApi,e_apiQuery,e_apiCatalog,e_apiManifest,e_apiKnowledgeApi,e_apiCollectionsApi,e_apiMcpSources,e_apiWorkspaceTemplates,e_apiDataApps,e_apiDataAppViews,e_apiOnboarding,e_apiUsage,e_apiIssues,e_gwChatApi,e_cliSharedContracts,e_cliPull,e_cliQuery,e_cliConverge,e_cliPush,e_cliClients,e_cliMcp,e_cliStack component
  class e_claudeCode,e_codex,e_grokBot container
  class e_localAnalytics datastore
  class e_sandbox ephemeral
  class e_packageIndex external
```

### agnes CLI › Content

Components of `cli` in the group Content.

```mermaid
flowchart LR
  e_apiCollectionsApi["Collections and fact graph API<br/>[Component in role: api: FastAPI]"]
  e_apiMonitoring["Monitored indicators<br/>[Component in role: api: FastAPI, Python]"]
  e_apiAgentsApi["Agent profiles API<br/>[Component in role: api: FastAPI]"]
  e_apiArtifactKnowledgeSpaces["Artifact knowledge spaces<br/>[Component in role: api: FastAPI, Python]"]
  e_apiArtifacts["Artifacts API<br/>[Component in role: api: FastAPI]"]
  e_apiStackApi["Stack and library API<br/>[Component in role: api: FastAPI]"]
  e_apiMarketplaceApi["Marketplace and Store API<br/>[Component in role: api: FastAPI]"]
  e_apiMarketplaceServer["Aggregated marketplace server<br/>[Component in role: api: FastAPI, git]"]
  e_apiDataApps["Hosted data apps<br/>[Component in role: api: FastAPI]"]
  e_apiDataAppViews["Agent access to data apps<br/>[Component in role: api: FastAPI]"]
  e_apiWalletApi["Agent wallet API<br/>[Component in role: api: FastAPI]"]
  e_gwChatApi["Chat API<br/>[Component in role: gateway: FastAPI, WebSocket]"]
  e_gwAgentSessions["Agent sessions API<br/>[Component in role: gateway: FastAPI, SSE]"]
  e_cliSharedContracts["CLI and server shared contracts<br/>[Component in agnes CLI: Python]"]
  e_cliConverge["Init, update and hooks<br/>[Component in agnes CLI: Python]"]
  e_claudeCode["Claude Code workspace<br/>[Container in Analyst workstation: Claude Code]"]
  subgraph b2["Analyst workstation"]
    subgraph b1["agnes CLI"]
      subgraph b3["Content"]
        e_cliStack["Stack, library and marketplace commands<br/>[Component: Python]"]
        e_cliAgents["Agents, chat and wallet commands<br/>[Component: Python]"]
        e_cliPublish["Publishing commands<br/>[Component: Python]"]
      end
    end
  end
  e_cliConverge -->|"Runs the marketplace step [in-process]"| e_cliStack
  e_cliStack -->|"/api/stack, /api/library, /api/my-stack and the share targets (agnes groups…"| e_apiStackApi
  e_cliStack -->|"/api/marketplace and /api/store [HTTPS]"| e_apiMarketplaceApi
  e_cliStack -->|"Clone and fetch of the per-user marketplace [git smart HTTP]"| e_apiMarketplaceServer
  e_cliStack -->|"Registers the marketplace and installs plugins [claude CLI]"| e_claudeCode
  e_cliStack -->|"agnes library upload creates a collection and uploads its files [HTTPS]"| e_apiCollectionsApi
  e_cliAgents -->|"Agent profiles, triggers, memories and schedules [HTTPS]"| e_apiAgentsApi
  e_cliAgents -->|"Indicator set management, evaluations and personal attention state [HTTPS]"| e_apiMonitoring
  e_cliAgents -->|"Responses and multi-turn sessions streamed as AG-UI SSE [HTTPS]"| e_gwAgentSessions
  e_cliAgents -->|"Chat uploads and sessions [HTTPS]"| e_gwChatApi
  e_cliAgents -->|"Wallet allowances, mandates, merchants and purchases [HTTPS]"| e_apiWalletApi
  e_cliAgents -->|"Transcript-part caps [in-process]"| e_cliSharedContracts
  e_cliPublish -->|"Artifacts, design systems and content systems [HTTPS]"| e_apiArtifacts
  e_cliPublish -->|"Pages, Space membership and explicit owner-managed agent content editing…"| e_apiArtifactKnowledgeSpaces
  e_cliPublish -->|"Sharing [HTTPS]"| e_apiStackApi
  e_cliPublish -->|"Hosted data apps [HTTPS]"| e_apiDataApps
  e_cliPublish -->|"agent-info, agent-access, views and actions commands [HTTPS]"| e_apiDataAppViews
  e_cliPublish -->|"Publishes content systems as Store entities [HTTPS]"| e_apiMarketplaceApi
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef container fill:#438dd5,stroke:#2e6295,color:#ffffff
  class e_apiCollectionsApi,e_apiMonitoring,e_apiAgentsApi,e_apiArtifactKnowledgeSpaces,e_apiArtifacts,e_apiStackApi,e_apiMarketplaceApi,e_apiMarketplaceServer,e_apiDataApps,e_apiDataAppViews,e_apiWalletApi,e_gwChatApi,e_gwAgentSessions,e_cliSharedContracts,e_cliConverge,e_cliStack,e_cliAgents,e_cliPublish component
  class e_claudeCode container
```

### agnes CLI › Admin

Components of `cli` in the group Admin.

```mermaid
flowchart LR
  e_keboola["Keboola<br/>[Software System]"]
  e_apiAuthProviders["Sign-in providers<br/>[Component in role: api: Python, OIDC]"]
  e_apiIdentityApi["Users, groups and tokens API<br/>[Component in role: api: FastAPI]"]
  e_apiDirectory["Directory API<br/>[Component in role: api: FastAPI]"]
  e_apiPeople["People API<br/>[Component in role: api: FastAPI]"]
  e_apiCatalog["Catalog and table metadata API<br/>[Component in role: api: FastAPI, Arrow]"]
  e_apiManifest["Distribution and sync API<br/>[Component in role: api: FastAPI]"]
  e_apiSourceConnections["Source connections<br/>[Component in role: api: FastAPI]"]
  e_apiSemanticApi["Semantic layer API<br/>[Component in role: api: FastAPI]"]
  e_apiKnowledgeApi["Corporate memory and knowledge API<br/>[Component in role: api: FastAPI]"]
  e_apiCollectionsApi["Collections and fact graph API<br/>[Component in role: api: FastAPI]"]
  e_apiKnowledgeRepository["Personal Knowledge Repository API<br/>[Component in role: api: FastAPI]"]
  e_apiMcpSources["MCP sources<br/>[Component in role: api: FastAPI, MCP]"]
  e_apiArtifacts["Artifacts API<br/>[Component in role: api: FastAPI]"]
  e_apiStackApi["Stack and library API<br/>[Component in role: api: FastAPI]"]
  e_apiMarketplaceApi["Marketplace and Store API<br/>[Component in role: api: FastAPI]"]
  e_apiInstanceAdmin["Instance admin and operations<br/>[Component in role: api: FastAPI]"]
  e_apiVaultSecrets["Vault secret endpoints<br/>[Component in role: api: FastAPI]"]
  e_apiOnboarding["Onboarding and self-service API<br/>[Component in role: api: FastAPI]"]
  e_apiUsage["Usage and sessions admin API<br/>[Component in role: api: FastAPI]"]
  e_apiIssues["Issue reports and support mirror<br/>[Component in role: api: FastAPI]"]
  e_apiWalletApi["Agent wallet API<br/>[Component in role: api: FastAPI]"]
  e_wkProfiler["Data profiler<br/>[Component in role: worker: Python, DuckDB]"]
  e_wkLlmClient["LLM extraction client<br/>[Component in role: worker: Python]"]
  e_appState[("App state<br/>[Container in Agnes: PostgreSQL #124; DuckDB]")]
  e_localAnalytics[("Local analytics<br/>[Container in Analyst workstation: DuckDB, Parquet]")]
  subgraph b2["Analyst workstation"]
    subgraph b1["agnes CLI"]
      subgraph b3["Admin"]
        e_cliAdminData["Admin commands for data, access and the instance<br/>[Component: Python]"]
        e_cliAdminContent["Admin commands for content and observability<br/>[Component: Python]"]
        e_cliSupport["Status, diagnostics and issues<br/>[Component: Python]"]
      end
    end
  end
  e_cliAdminData -->|"/api/admin registry, config, jobs, processes and doctor [HTTPS]"| e_apiInstanceAdmin
  e_cliAdminData -->|"Groups, grants, users, SSO and service accounts [HTTPS]"| e_apiIdentityApi
  e_cliAdminData -->|"Source connections [HTTPS]"| e_apiSourceConnections
  e_cliAdminData -->|"Write-only secrets [HTTPS]"| e_apiVaultSecrets
  e_cliAdminData -->|"Sync trigger [HTTPS]"| e_apiManifest
  e_cliAdminData -->|"agnes admin autodoc generates table descriptions [in-process]"| e_wkLlmClient
  e_cliAdminData -->|"Break-glass grants, metric import and database repair on the server host [SQL]"| e_appState
  e_cliAdminData -->|"MCP sources and tool grants [HTTPS]"| e_apiMcpSources
  e_cliAdminData -->|"Semantic models, sources, coverage, feedback, findings and annotations [HTTPS]"| e_apiSemanticApi
  e_cliAdminData -->|"SharePoint connections and extraction runs [HTTPS]"| e_apiCollectionsApi
  e_cliAdminData -->|"Data packages [HTTPS]"| e_apiStackApi
  e_cliAdminData -->|"Table metadata and metric import [HTTPS]"| e_apiCatalog
  e_cliAdminData -->|"Support mirror secrets [HTTPS]"| e_apiIssues
  e_cliAdminData -->|"First-run admin bootstrap [HTTPS]"| e_apiAuthProviders
  e_cliAdminData -->|"agnes admin discover-and-register lists Storage tables [HTTPS]"| e_keboola
  e_cliAdminData -->|"agnes admin autodoc-tables prompt and parse core [in-process]"| e_wkProfiler
  e_cliAdminContent -->|"Activity, telemetry, sessions and usage [HTTPS]"| e_apiUsage
  e_cliAdminContent -->|"Memory, memory domains and digests [HTTPS]"| e_apiKnowledgeApi
  e_cliAdminContent -->|"Personal Knowledge Repository counts and erase [HTTPS]"| e_apiKnowledgeRepository
  e_cliAdminContent -->|"Artifacts administration [HTTPS]"| e_apiArtifacts
  e_cliAdminContent -->|"Marketplaces, store and contributed skills [HTTPS]"| e_apiMarketplaceApi
  e_cliAdminContent -->|"Fact graph [HTTPS]"| e_apiCollectionsApi
  e_cliAdminContent -->|"Issue reports [HTTPS]"| e_apiIssues
  e_cliAdminContent -->|"Analytics migration and knowledge packaging [HTTPS]"| e_apiInstanceAdmin
  e_cliAdminContent -->|"News and UI preview feedback [HTTPS]"| e_apiOnboarding
  e_cliAdminContent -->|"Wallet administration [HTTPS]"| e_apiWalletApi
  e_cliSupport -->|"Health and doctor [HTTPS]"| e_apiInstanceAdmin
  e_cliSupport -->|"Issue reports [HTTPS]"| e_apiIssues
  e_cliSupport -->|"Notifications and what's new [HTTPS]"| e_apiOnboarding
  e_cliSupport -->|"Counts locally present tables [DuckDB]"| e_localAnalytics
  e_cliAdminData -->|"agnes admin directory import and sources [HTTPS]"| e_apiDirectory
  e_cliAdminData -->|"agnes admin directory corrections, decide and orphans [HTTPS]"| e_apiPeople
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#000000
  classDef datastore fill:#4a6fa5,stroke:#33507a,color:#ffffff
  classDef external fill:#1a5c33,stroke:#0f3a20,color:#ffffff
  class e_apiAuthProviders,e_apiIdentityApi,e_apiDirectory,e_apiPeople,e_apiCatalog,e_apiManifest,e_apiSourceConnections,e_apiSemanticApi,e_apiKnowledgeApi,e_apiCollectionsApi,e_apiKnowledgeRepository,e_apiMcpSources,e_apiArtifacts,e_apiStackApi,e_apiMarketplaceApi,e_apiInstanceAdmin,e_apiVaultSecrets,e_apiOnboarding,e_apiUsage,e_apiIssues,e_apiWalletApi,e_wkProfiler,e_wkLlmClient,e_cliAdminData,e_cliAdminContent,e_cliSupport component
  class e_appState,e_localAnalytics datastore
  class e_keboola external
```
