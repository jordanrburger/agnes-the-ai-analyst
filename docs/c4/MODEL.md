# Agnes model

Generated from the C4 model in this folder by `python3 scripts/c4.py generate` — do not edit by hand.
Every person, software system, container and component with what it does and its
relationships. Describe one element with `python3 scripts/c4.py show <id>`, and see what a
change does to the model with `python3 scripts/c4.py diff`. The model, its rules and the
commands are described in [README.md](README.md).

## People

- **Data analyst** — `analyst`: Pulls governed parquet to a laptop, works in Claude Code or Codex, publishes what they learn back as corporate memory and artifacts.
- **Business user** — `businessUser`: Asks questions in web chat, Slack or by phone; reads artifacts, opens hosted data apps and gets notifications in Telegram.
- **Administrator** — `administrator`: Registers sources and tables, grants access, sets models and budgets, reviews the audit trail.

## Agnes — `agnes`

Source-available, self-hosted AI harness: governed data access, agent profiles with a public agent API, skills marketplace, corporate memory, artifacts, hosted data apps and agent surfaces. One image and one entry point; AGNES_ROLE selects which planes a process runs, and all (the default) runs every role in one process.

- Uses:
  - → `aws` Amazon Web Services — Object storage for the distribution mirror and artifacts
  - → `azure` Microsoft Azure — Entra ID and Microsoft Graph
  - → `gcp` Google Cloud — Hosts the instance; BigQuery, Vertex AI, Cloud Storage
  - → `keboola` Keboola — Batch pull, Metastore semantic layer, OAuth sign-in
  - → `bigquery` Google BigQuery — Remote views, materialized SQL and passthrough reads under a scan cap
  - → `databricks` Databricks — Warehouse materialization and per-query remote execution
  - → `snowflake` Snowflake — Remote rows and materialized SQL
  - → `claudeAnalytics` Claude Enterprise Analytics API — Per-user token usage and engagement
  - → `googleDrive` Google Drive — Syncs shared folders and verifies enrolled readers’ document access
  - → `jira` Atlassian Jira — Fetches issues, SLA fields and organizations
  - → `confluenceCloud` Confluence Cloud — Reads pages and attachments under delegated source identities
  - → `confluence` Atlassian Confluence — Connects one allowed site for a knowledge import: OAuth consent, token exchange and refresh, or an API token, then reads its structure, imports a Space's pages, versions, files and comments, and reads them again to verify the import
  - → `domino` HCL Domino — Reads Notes documents and attachments under delegated Domino reader identities
  - → `sharepoint` Microsoft SharePoint — Delta crawl, permissions and change subscriptions
  - → `entra` Microsoft Entra ID — Signs users in; group sync; app-only Graph tokens
  - → `googleWorkspace` Google Workspace — Signs users in; group sync; passthrough OAuth
  - → `oidcIdp` OIDC identity provider — Signs users in through runtime SSO; Okta group sync
  - → `anthropic` Anthropic API — Sends prompts through the broker and server-side components
  - → `vertex` Google Vertex AI — Sends prompts, keyless
  - → `openaiCompat` OpenAI-compatible endpoint — Sends prompts to a configured base URL
  - → `searchModels` Search model server — Embeds artifact sections and search queries; re-ranks search results
  - → `sensitivityProvider` Sensitivity provider — Sends conversations to be rated for sensitivity
  - → `decisionModel` Decision model — Asks yes/no questions about messages and session pieces
  - → `geminiApi` Google Gemini API — Sends prompts with the AI key
  - → `openaiApi` OpenAI API — Sends prompts with the AI key
  - → `llmDispatcher` LLM dispatcher — Optionally forwards model calls
  - → `llmGateway` LLM gateway — Sends chat's model calls with the gateway's own key
  - → `geminiLive` Gemini Live API — Realtime voice sessions
  - → `huggingFaceHub` Hugging Face Hub — Downloads model weights not baked into the image
  - → `objectStore` Object store — Mirrors parquet behind signed URLs; stores artifact blobs
  - → `marketplaceRepos` Marketplace git repositories — Clones registered marketplaces nightly
  - → `gitHosts` Git hosts — Clones semantic models and the workspace template; agents' git
  - → `duckdbExtensions` DuckDB extension repository — Installs DuckDB extensions
  - → `externalMcpServers` Upstream MCP servers — Materializes and passes through upstream MCP tools
  - → `slack` Slack — Socket Mode connection; threaded replies and digests
  - → `msTeams` Microsoft Teams — Replies in 1:1 chats through the Bot Framework Connector
  - → `telegram` Telegram — Notifications and verification codes
  - → `googleChat` Google Chat — Notifications as direct messages from the Agnes Chat app
  - → `twilio` Twilio — Enrolment calls and workflow phone calls
  - → `apns` Apple Push Notification service — Push notifications and retracts to the iPhone app, signed with the team's APNs key, a copy of which each instance holds in its vault
  - → `smtpRelay` SMTP relay — Sends email
  - → `replyMailbox` Reply mailbox — Reads replies to workflow emails, read-only
  - → `publicWeb` Public web sites — Reads public pages named by a workflow, only from its bound domains or the hosts an agent step lists
  - → `webhookReceivers` Webhook receivers — Signed webhook deliveries and conversation export
  - → `supportTracker` Support tracker — Mirrors problem reports, and fetches their changes when the tracker cannot reach the instance
  - → `otlpCollector` OTLP collector — Exports LLM traces and artifact usage
  - → `peerAgnes` Peer Agnes instance — Copies finished sessions and Brain knowledge from the source instance (instance mirror target) [HTTPS + scoped service account token]
  - → `usageReceiver` Usage receiver — Product events as JSON batches [HTTPS]
  - → `evmChain` EVM chain (Base) — Reads USDC state
  - → `x402Network` x402 merchants and discovery — Buys access over x402
  - → `packageIndex` Python package index — Fetches the pinned keboola-mcp-server for Keboola MCP tools
  - → `acmeCa` Public ACME CA — Obtains TLS certificates
  - → `cdnjs` cdnjs — Browsers load the CodeMirror editor
  - → `gravatar` Gravatar — Admins' browsers load people's avatar images
  - → `embedProviders` Embed providers — Readers' browsers frame embedded players and Google files
- Used by:
  - ← `analyst` Data analyst — Pulls governed data, queries, publishes findings
  - ← `businessUser` Business user — Asks questions in chat, Slack or by phone; reads artifacts; gets Telegram notifications
  - ← `administrator` Administrator — Registers sources, grants access, sets budgets, reviews the audit trail
  - ← `clientApp` Client application — Calls the agent API with a PAT; fires signed trigger webhooks
  - ← `mcpClients` MCP client — Calls Agnes's MCP server
  - ← `workstation` Analyst workstation — Pulls the RBAC-filtered manifest, and parquet when no signed URL is offered; pushes sessions, CLAUDE.local.md and telemetry
  - ← `jira` Atlassian Jira — Pushes issue changes as signed webhooks
  - ← `appleAssociatedDomains` Apple associated domains CDN — Fetches the app association file of the artifacts host
  - ← `twilio` Twilio — Delivers phone calls as signed webhooks and media streams
  - ← `supportTracker` Support tracker — Pushes status changes of mirrored reports
  - ← `issueConnector` Issue Connector — Files reports and comments, reads the feed of its linked reports and acks what it posted, through the connector API
  - ← `peerAgnes` Peer Agnes instance — A target instance reads finished sessions and Brain knowledge from this one (instance mirror source) [HTTPS + scoped service account token]
  - ← `slack` Slack — Delivers signed events, slash commands and interactivity over HTTP
  - ← `msTeams` Microsoft Teams — Delivers Bot Framework-signed activities from 1:1 chats over HTTP
  - ← `sharepoint` Microsoft SharePoint — Graph change notifications for subscribed drives

### Caddy — `caddy`

*Container · Caddy*

TLS termination, security headers and the reverse proxy, started by the tls compose profile. While it runs it is the only listener the network reaches, because the TLS overlay publishes the app's port 8000 on the host loopback only, for the host telemetry collector; a plain-HTTP instance without it serves clients straight from the app on port 8000, with no Caddy headers or Caddy-served downloads. In a role split it routes the surfaces that need a chat manager or one process (chat, notifications, Slack, Teams, the agent session API, the legacy MCP SSE transport) to the gateway and everything else to the api, choosing among several api replicas the one with the fewest requests in flight; forward_auth to /check-access guards parquet downloads.

- Uses:
  - → `api` role: api — REST, web, MCP, artifacts host and /apps/\<slug> [HTTP]
  - → `gateway` role: gateway — /api/chat/\*, /api/notifications/ws, /api/slack/\*, /api/teams/messages [HTTP]
  - → `acmeCa` Public ACME CA — Obtains and renews TLS certificates [ACME over HTTPS]
  - → `stateDisk` Instance data disk — Reads the TLS certificate and key in cert-file mode, the default [File]
  - → `extracts` Extracts tree — Serves whole-table parquet downloads straight from the extracts tree after forward_auth to /check-access [File]
- Used by:
  - ← `businessUser` Business user — Web chat, server-rendered pages, artifacts and data apps [HTTPS]
  - ← `administrator` Administrator — /admin console [HTTPS]
  - ← `spa` Web SPA — Same-origin JSON REST [HTTPS]
  - ← `cli` agnes CLI — Manifest, downloads, queries, push [HTTPS + bearer PAT]
  - ← `iphoneApp` iPhone app — Browser sign-in callback and token exchange, agent chat, Needs you list, push device registration [HTTPS + bearer PAT]
  - ← `appleAssociatedDomains` Apple associated domains CDN — Fetches /.well-known/apple-app-site-association on the artifacts host [HTTPS]
  - ← `claudeCode` Claude Code workspace — OTLP session telemetry [HTTPS]
  - ← `codex` Codex workspace — MCP and OTLP telemetry [HTTPS]
  - ← `clientApp` Client application — Agent API and trigger webhooks [HTTPS]
  - ← `mcpClients` MCP client — MCP over Streamable HTTP or SSE [HTTPS]
  - ← `cliCore` CLI core and HTTP client — Every server call: JSON REST with a bearer PAT [HTTPS]
  - ← `spaShell` SPA runtime and typed API client — Same-origin JSON REST with the session cookie and X-CSRF-Token [HTTPS]

### Web SPA — `spa`

*Container · React, TypeScript, Vite*

React app running in the browser for every path web/pages marks spa: true, plus the Space map entry the Artifacts reader host links; built into the image and served by the api's SPA shell.

- Uses:
  - → `caddy` Caddy — Same-origin JSON REST [HTTPS]
- Used by:
  - ← `businessUser` Business user — React pages [HTTPS]
  - ← `administrator` Administrator — Admin pages [HTTPS]

#### Runtime

##### SPA runtime and typed API client — `spaShell`

*Component · React, TanStack Router, openapi-fetch*

Browser entry that reads the bootstrap JSON from the server-rendered shell, builds the file-route tree and one openapi-fetch client typed from the OpenAPI snapshot. web/pages is the single source of truth for which paths are React, and the bootstrap JSON is the only server-to-client channel.

- Uses:
  - → `apiWeb` Web pages — Bootstrap JSON (user, CSRF token, routes) and the hashed bundle [HTML + JSON]
  - → `caddy` Caddy — Same-origin JSON REST with the session cookie and X-CSRF-Token [HTTPS]

##### Page patterns — `spaPatterns`

*Component · React*

Shared page building blocks (index, detail and form pages, dialogs, facet filters, state views, section tabs). Pages compose these instead of bespoke layouts, and styling uses --ds-\* tokens only.

- Used by:
  - ← `spaWallet` Wallet pages — Page patterns [in-process]
  - ← `spaWorkflows` Workflow pages — Page patterns [in-process]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — Page patterns [in-process]
  - ← `spaAdminStore` Admin pages for the store and marketplaces — Page patterns [in-process]
  - ← `spaImprovement` Improvement page — Page patterns [in-process]
  - ← `spaCatalog` Catalog, connections and docs pages — Page patterns [in-process]
  - ← `spaArtifacts` Artifacts pages — Page patterns [in-process]
  - ← `spaPersonal` Personal pages — Page patterns [in-process]
  - ← `spaPeople` People pages — Page patterns [in-process]

#### Pages

##### Wallet pages — `spaWallet`

*Component · React*

The /wallet route family (overview, purchases, allowances, mandates, merchants, notices, access, reconciliation, settings) with typed clients for the /api/v1/wallet and /api/v1/wallet/finance endpoints its pages use, and the wallet UI kit.

- Uses:
  - → `apiWalletApi` Agent wallet API — /api/v1/wallet and /api/v1/wallet/finance [HTTPS]
  - → `spaPatterns` Page patterns — Page patterns [in-process]

##### Admin pages for data, sources, agents and tokens — `spaAdminData`

*Component · React*

React pages for sync, data packages, datasource credentials, semantic sources, MCP sources and tool grants, database state, agents, live chat sessions, tokens, and the artifacts overview (usage, exposure, live data, reading and preview services, with turning off one public link and retrying failed previews). Admin gating is server-side; the page only renders.

- Uses:
  - → `apiInstanceAdmin` Instance admin and operations — Registry, database state and jobs [HTTPS]
  - → `apiManifest` Distribution and sync API — Sync status and trigger [HTTPS]
  - → `apiStackApi` Stack and library API — Data packages [HTTPS]
  - → `apiMcpSources` MCP sources — MCP sources and tool grants [HTTPS]
  - → `apiVaultSecrets` Vault secret endpoints — Datasource credentials [HTTPS]
  - → `apiIdentityApi` Users, groups and tokens API — Tokens and groups [HTTPS]
  - → `apiUsage` Usage and sessions admin API — Live tail of a chat session [WebSocket]
  - → `spaPatterns` Page patterns — Page patterns [in-process]
  - → `apiAgentsApi` Agent profiles API — Agent inventory, token revocation and deletion [HTTPS]
  - → `apiSemanticApi` Semantic layer API — Semantic sources [HTTPS]
  - → `apiArtifacts` Artifacts API — Artifacts overview, turning off a public link, retrying failed previews [HTTPS]
  - → `gravatar` Gravatar — Avatar images of the people listed in a share request, on the admin People and Adoption pages [HTTPS]

##### Admin pages for the store and marketplaces — `spaAdminStore`

*Component · React*

React pages for store moderation, submissions and lint, studio domains and authoring suggestions, marketplaces, contributed skills and knowledge digests.

- Uses:
  - → `apiMarketplaceApi` Marketplace and Store API — Store moderation, marketplaces and contributed skills [HTTPS]
  - → `apiKnowledgeApi` Corporate memory and knowledge API — Studio domains, authoring suggestions and digests [HTTPS]
  - → `apiIdentityApi` Users, groups and tokens API — Share requests and grants [HTTPS]
  - → `spaPatterns` Page patterns — Page patterns [in-process]

##### Catalog, connections and docs pages — `spaCatalog`

*Component · React*

Catalog table, package and recipe detail, semantic-layer objects, MCP connection detail and personal connections, MCP connect, advanced setup, in-app documentation, marketplace guides and the hosted data-apps index.

- Uses:
  - → `apiCatalog` Catalog and table metadata API — Catalog tables and samples [HTTPS]
  - → `apiStackApi` Stack and library API — Data packages, subscriptions and recipes [HTTPS]
  - → `apiSemanticApi` Semantic layer API — Semantic models [HTTPS]
  - → `apiMcpSources` MCP sources — MCP sources and passthrough [HTTPS]
  - → `apiSourceConnections` Source connections — Personal source credentials [HTTPS]
  - → `apiOnboarding` Onboarding and self-service API — MCP connect, personal connections and documentation [HTTPS]
  - → `apiDataApps` Hosted data apps — Hosted data apps [HTTPS]
  - → `apiDataAppViews` Agent access to data apps — Agent access section, and the Ask bar that reads an app through its views [HTTPS]
  - → `apiNavPins` Menu pins — Menu pins [HTTPS]
  - → `spaPatterns` Page patterns — Page patterns [in-process]
  - → `apiInstanceAdmin` Instance admin and operations — Advanced setup guide [HTTPS]

##### Artifacts pages — `spaArtifacts`

*Component · React*

Artifacts list, filters, preview and access requests, design- and content-system pages, and the deck preview pane of the chat page.

- Uses:
  - → `apiArtifacts` Artifacts API — Artifacts, design systems and content systems [HTTPS]
  - → `apiArtifactKnowledgeSpaces` Artifact knowledge spaces — Page reading, editing and history, plus independently shared Space membership [HTTPS]
  - → `gwChatApi` Chat API — Deck preview pane reads a session's deck file [HTTPS]
  - → `spaPatterns` Page patterns — Page patterns [in-process]
  - → `apiStackApi` Stack and library API — Sharing [HTTPS]

##### Improvement page — `spaImprovement`

*Component · React*

The /admin/improvement route family where admins and memory curators work the Improvement Loop: proposal review with evidence, check results and edit-then-approve, memory items with their revisions, evidence, checks and usage, conflicts, and for admins source gaps, moving a semantic proposal to memory and open knowledge questions. Access and every decision are enforced by the API; the page only hides the admin-only tabs from curators.

- Uses:
  - → `apiKnowledgeApi` Corporate memory and knowledge API — Proposals, decisions, retargeting, checks, items, item usage, memory domains and open knowledge questions [HTTPS]
  - → `apiSemanticApi` Semantic layer API — Semantic annotations [HTTPS]
  - → `spaPatterns` Page patterns — Page patterns [in-process]

##### Workflow pages — `spaWorkflows`

*Component · React*

The /workflows list and the /workflows/{id} page: the saved definition drawn in lanes with a plain description of each step, the readiness check, the definition with its versions and a line comparison, and the settings where the owner activates, pauses and resumes, a person lends or withdraws a consent, and the owner names deputies and hands the workflow over. Behind the agent_workflows switch.

- Uses:
  - → `apiWorkflows` Workflows API — Workflows, their versions, readiness, activation, consents, deputies and handover [HTTPS]
  - → `apiArtifacts` Artifacts API — Searches people to name as deputy or new owner [HTTPS]
  - → `spaPatterns` Page patterns — Page patterns [in-process]

##### People pages — `spaPeople`

*Component · React*

The /people route family behind the people guard: the people index with search, views and the unit tree, /people/units, /people/groups and /people/groups/$id (the Groups list and a group page), group chips and the Group view of the chart, and a person's page with their facts, Job Description, agents and what else they own, where the caller edits their own Job Description and reports a correction. The admin queue links Correction Reports to /admin/directory.

- Uses:
  - → `apiPeople` People API — People search, the unit tree, Reporting Lines a branch at a time, the caller's Job Description and Correction Reports [HTTPS]
  - → `apiDirectory` Directory API — A person's and a Unit's page [HTTPS]
  - → `spaPatterns` Page patterns — Page patterns [in-process]

##### Personal pages — `spaPersonal`

*Component · React*

The caller's agent memories, issue reports (reused by /admin/issues), the notification inbox, agent schedules and runs, the personal artifact agent page with its digests, and the agent panel the chat docks beside an agent conversation, whose tabs the server decides per viewer.

- Uses:
  - → `apiMonitoring` Monitored indicators — Home's followed indicators, saved assessments and finding actions [HTTPS]
  - → `apiAgentsApi` Agent profiles API — Agent memories, schedules and the agent panel read model [HTTPS]
  - → `apiIssues` Issue reports and support mirror — Issue reports [HTTPS]
  - → `apiArtifacts` Artifacts API — Personal artifact agent status, settings, digests and missed-change reports [HTTPS]
  - → `apiOnboarding` Onboarding and self-service API — Notification inbox [HTTPS]
  - → `spaPatterns` Page patterns — Page patterns [in-process]
  - → `gwAgentSessions` Agent sessions API — Schedule overview, agent runs and run attention [HTTPS]

### role: api — `api`

*Container · Python, FastAPI, Uvicorn*

REST routers, server-rendered pages and the MCP servers. Every router is mounted in every role; a request resolves its caller to a principal and is re-checked at every read and write.

- Uses:
  - → `dataApp` Hosted data app — RBAC-checked proxy to /apps/\<slug> [HTTP / WebSocket]
  - → `appsRunner` apps-runner — Data-app container control [HTTP]
  - → `computersRunner` computers-runner — Computer lifecycle, files, services and the screen relay [HTTP]
  - → `appState` App state — Reads and writes app state through the repository factory [SQL]
  - → `analytics` Analytics plane — Answers read-only queries; some requests rebuild one source [DuckDB]
  - → `extracts` Extracts tree — Serves the parquet downloads Caddy does not; writes Jira, collection, MCP-materialized and data-app table extracts [File]
  - → `coordination` Coordination backend — Rate limits, caches, leases, notifications [in-process or Redis]
  - → `httpErrorWorker` HTTP error JSON worker — Sends large error JSON and its request ID and receives the annotated bytes [stdio]
  - → `stateDisk` Instance data disk — Config overlay, uploads, clones, collection files and queued backend-switch jobs [File]
  - → `worker` role: worker — Queues jobs [job queue]
  - → `gateway` role: gateway — MCP tools' chat, agent and session-file calls on an instance split into processes [HTTP]
- Used by:
  - ← `caddy` Caddy — REST, web, MCP, artifacts host and /apps/\<slug> [HTTP]
  - ← `gateway` role: gateway — In-process calls into shared api code: broker policy, artifacts, repositories [in-process]
  - ← `scheduler` Scheduler — Calls run-\* and other endpoints on offset cadences [HTTP + bearer]
  - ← `stateApplier` DB backend state applier — Stops and recreates the app container around a backend switch [Docker socket]
  - ← `renderEgressProxy` Render egress proxy — Artifact version pages and assets on the reader host, opened with a render grant [HTTPS]
  - ← `previewEgressProxy` Preview egress proxy — Artifact version pages, assets and shared data snapshots on the reader host, opened with an identity-less preview grant; a hosted app's own subdomain, opened with a job-bound screenshot grant cookie [HTTPS]
  - ← `stepEgressProxy` Workflow step egress proxy — The step sandbox's Agnes API and MCP calls, to the Agnes server's own host and port only [HTTP]
  - ← `appsRunner` apps-runner — Reports data-app container lifecycle events for the audit log [HTTP]
  - ← `sandbox` Chat sandbox — Docker provider: Agnes API and MCP calls over the internal network; model calls through the broker [HTTP]
  - ← `dataApp` Hosted data app — Agnes API with a scoped token [HTTP]
  - ← `computer` Computer — The saved-logins filler in the agent's browser waits for a fill request and redeems a signed single-use grant for one login [HTTP, per-computer credential]
  - ← `computer` Computer — The recorder in the agent's browser sends the steps of a taught task and replays test steps Agnes hands it [HTTP, per-computer credential]
  - ← `computer` Computer — The helper in the owner's browser sends the sites the owner signed in to after a hand back, and the helper in each agent's browser receives them [HTTP, per-computer credential]
  - ← `computer` Computer — The agent's browser checks whether its owner holds the screen; the agent asks for its owner's hand [HTTP via the session relay]
  - ← `hostCollector` Host telemetry collector — Scrapes /metrics and probes readyz and /api/health [HTTP]

#### Platform

##### App factory and process roles — `apiAppFactory`

*Component · Python, FastAPI*

create_app() and the lifespan build the one FastAPI application every role runs. Every router and middleware is mounted whatever AGNES_ROLE says; the role only gates background work (the worker loop, ChatManager, rebuild on boot). startup_guards refuses a multi-process topology without Postgres, Redis and explicit shared secrets.

- Uses:
  - → `apiMiddleware` HTTP middleware — Registers the middleware stack [in-process]
  - → `apiWeb` Web pages — Mounts static files, the SPA shell and every REST router [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — Resolves the role and loads instance.yaml at boot [in-process]
  - → `wkRuntime` Job runtime — Starts the worker loop when the worker role is enabled [in-process]
  - → `gwChatManager` ChatManager — Constructs ChatManager when the gateway role is enabled [in-process]
  - → `apiLlmObservability` LLM observability and cost — Configures OTLP trace export [in-process]
  - → `appState` App state — Polls process_restart_requests and signals the addressed process [SQL]
  - → `analytics` Analytics plane — Warms the DuckLake reader on api and gateway roles [DuckDB]
  - → `wkOrchestrator` SyncOrchestrator — Rebuilds master views before serving when AGNES_REBUILD_ON_BOOT is set and the process holds the worker role [in-process]
  - → `apiAppStateSchema` App-state schema models — Upgrades the Postgres schema to head and takes the seed lease at boot [in-process]
  - → `apiTelemetry` Metrics, logging and debug panels — Sets up JSON logging, HTTP metrics, the /metrics route and dev debug panels [in-process]
  - → `coordination` Coordination backend — slack-socket-mode leader lease; restarts Socket Mode on slack-secrets-changed [in-process or Redis]
- Used by:
  - ← `apiBroker` Secret broker — Replays agnes API and MCP calls in-process under a minted session token [ASGI]
  - ← `apiMcp` MCP server — Foundation tools call the REST API over loopback with the caller's bearer [HTTP]

##### Runtime configuration, switches and secrets — `apiConfig`

*Component · Python*

instance.yaml (the static file plus the admin-writable overlay, re-read when its fingerprint changes), the switch registry, branding and the Fernet system_secrets vault. A new setting or secret is read from here on every call, never from a new environment variable. config/ ships the loader, the annotated example, the workspace prompt templates and the UI-vocabulary schema.

- Uses:
  - → `stateDisk` Instance data disk — Reads instance.yaml and its overlay; writes the .env overlay [File]
  - → `appState` App state — Fernet-encrypted system_secrets rows; first-boot seed of source_connections [SQL]
  - → `coordination` Coordination backend — Announces a rotated secret so other replicas re-read it [in-process or Redis]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Applies pinned credential endpoints and the config-secret allowlist on load [in-process]
- Used by:
  - ← `apiAppFactory` App factory and process roles — Resolves the role and loads instance.yaml at boot [in-process]
  - ← `apiEgressSafety` Egress allowlists and outbound safety — Falls back to the datasource-credentials vault for a remote-attach token [in-process]
  - ← `apiIdentityApi` Users, groups and tokens API — SSO client secret, Okta key and Entra client secret [in-process]
  - ← `apiRepositories` App-state repositories — Encrypts vault, SSO, source-credential and OAuth-token columns [in-process]
  - ← `apiSourceConnections` Source connections — Vault-encrypted connection and user credentials [in-process]
  - ← `apiSemanticApi` Semantic layer API — Stores or removes a git source's access token in the vault [in-process]
  - ← `apiSemanticEngine` Semantic layer engine — A source's vault-stored access token, read on each clone while its switch is on [in-process]
  - ← `apiAgentsApi` Agent profiles API — Agent credentials and encrypted trigger secrets [in-process]
  - ← `apiMcp` MCP server — Checks external skill version approval on every catalog and file request [in-process]
  - ← `apiMcpSources` MCP sources — Per-user source secrets and OAuth tokens [in-process]
  - ← `apiArtifactsReader` Artifacts reader host — push.apns team id and topic for the app association file [in-process]
  - ← `apiArtifactsBlobStore` Artifacts blob store — Backend settings and vault-held credentials [in-process]
  - ← `apiMarketplaceApi` Marketplace and Store API — Persists a marketplace's git token to the vault overlay [in-process]
  - ← `apiDataApps` Hosted data apps — App secrets [in-process]
  - ← `apiVaultSecrets` Vault secret endpoints — Fernet-encrypted system_secrets [in-process]
  - ← `apiProductEvents` Product events — The switch, the settings and the receiver's vault secrets [in-process]
  - ← `apiOpsExport` Ops export admin and provisioning — Writes the ops_export overlay section; reads the switch and settings [in-process]
  - ← `apiIssues` Issue reports and support mirror — Support intake and push secrets [in-process]
  - ← `apiPushDevices` Push devices and notification queue — push.apns settings and the push_notifications switch [in-process]
  - ← `apiNotify` Notifications and operator mirrors — Support intake URL, secret and cutover settings [in-process]
  - ← `apiWalletApi` Agent wallet API — Wallet signing key and RPC URL [in-process]
  - ← `apiSharepointAccess` SharePoint read scope — Reads sharepoint.read_model on every call [in-process]
  - ← `apiDirectory` Directory API — The directory switch [in-process]
  - ← `apiPeople` People API — The people switch, people.hidden_groups, people.unlisted_groups, capabilities.help_counts, capabilities.propose_after and capabilities.stale_after_days [in-process]
  - ← `apiArtifactsPreparedNumbers` Prepared numbers — The switch, the morning window and the vault key that wraps each data key [in-process]
  - ← `wkProductEventsJobs` Product-event jobs — The switch, the settings and the receiver's vault secrets [in-process]
  - ← `wkInstanceMirror` Instance mirror job — The source address, interval and kinds; the source token in the vault [in-process]
  - ← `wkOpsExport` Ops export job — The switch, the settings and the Storage token in the vault [in-process]
  - ← `wkMirror` Object store and distribution mirror — Distribution bucket and signed-URL mode [in-process]

##### HTTP middleware — `apiMiddleware`

*Component · Python, Starlette*

The middleware wrapping every route on every role: request id, audit timing and fallback, security headers, the Origin and Sec-Fetch-Site CSRF gate, view-as read-only refusal, admin-gate-closed tokens, the artifacts body cap, gzip, and the data-app subdomain rewrite to /apps/\<slug>. The middleware adds the current request ID to Agnes-generated HTTP 5xx bodies and response headers. HEAD carries the ID in its header. SCIM and upstream errors keep their bodies and carry the Agnes ID in the header. Streaming success responses stay outside response buffering.

- Uses:
  - → `apiAccess` Access gates — Refuses every non-read under view-as [in-process]
  - → `apiPatResolver` Caller resolution — Verifies the admin-gate-closed claim [in-process]
  - → `apiDataApps` Hosted data apps — Rewrites \<slug>.\<subdomain> to /apps/\<slug> [in-process]
  - → `apiSourceAccess` BigQuery enforcement modes — Opens a per-request enforcement snapshot [in-process]
  - → `appState` App state — Writes the route's declared audit action when the handler wrote none [SQL]
  - → `apiAudit` Audit log — Request audit context, declared route posture and fallback writes [in-process]
  - → `httpErrorWorker` HTTP error JSON worker — Sends error JSON above 1 MiB with the request ID for annotation [stdio]
- Used by:
  - ← `apiAppFactory` App factory and process roles — Registers the middleware stack [in-process]

##### Metrics, logging and debug panels — `apiTelemetry`

*Component · Python, Prometheus*

The /metrics Prometheus exposition (HTTP, job queue, chat start latency, coordination and readiness collectors labelled by role and replica), JSON logging with request-to-job correlation, and the dev-only query panels. A collector never raises into a scrape.

- Uses:
  - → `apiLlmObservability` LLM observability and cost — OTLP export setup per entry point [in-process]
  - → `appState` App state — Queued-job gauge [SQL]
  - → `coordination` Coordination backend — Coordination health collector [in-process or Redis]
- Used by:
  - ← `apiAppFactory` App factory and process roles — Sets up JSON logging, HTTP metrics, the /metrics route and dev debug panels [in-process]
  - ← `gwChatManager` ChatManager — Chat start-latency histograms [in-process]
  - ← `wkRuntime` Job runtime — Claim, failure, duration and running-job metrics [in-process]

##### Egress allowlists and outbound safety — `apiEgressSafety`

*Component · Python*

Allowlists for every credential-bearing egress (DuckDB extensions, token names, ATTACH hosts through is_attach_host_allowed, LLM base URLs, git hosts, config references), the DNS-pinned SSRF-safe HTTP client, URL and href policies, and secret redaction. A new outbound destination is added here, never bypassed.

- Uses:
  - → `apiConfig` Runtime configuration, switches and secrets — Falls back to the datasource-credentials vault for a remote-attach token [in-process]
- Used by:
  - ← `apiConfig` Runtime configuration, switches and secrets — Applies pinned credential endpoints and the config-secret allowlist on load [in-process]
  - ← `apiDuckdbSessions` DuckDB and DuckLake sessions — Extension, credential-host and token allowlists on re-attach and startup install [in-process]
  - ← `apiSemanticEngine` Semantic layer engine — Git host, scheme and token allowlists [in-process]
  - ← `apiMcpConnector` Universal MCP connector — SSRF-safe client for OAuth discovery, registration and token exchange [in-process]
  - ← `wkOpsExport` Ops export job — Pinned public address and no redirects on every Storage request [in-process]
  - ← `wkKeboola` Keboola connector — Endpoint pin in the Storage API clients; config-secret allowlist [in-process]
  - ← `wkDatabricks` Databricks connector — Host allowlist check before a token is sent [in-process]
  - ← `wkSnowflake` Snowflake connector — Host allowlist check before the secret is created [in-process]
  - ← `wkOrchestrator` SyncOrchestrator — Extension, token and attach-host allowlists [in-process]
  - ← `wkExtractContract` Extract contract and remote-attach gate — Pins and normalizes connection endpoints [in-process]
  - ← `wkAnonymize` Anonymization — Detector host and key allowlists [in-process]
  - ← `wkLlmClient` LLM extraction client — Base-URL host allowlist [in-process]
  - ← `wkMarketplaceSync` Marketplace sync — Fetches external marketplace assets through the SSRF-safe client [in-process]

##### Audit log — `apiAudit`

*Component · Python*

log_safe (a never-raising audit write), the closed action CATALOG every audit string must appear in, the declared audit posture of every mutating, read and WebSocket route, request-scoped audit context and retention pruning that preserves legacy model-call intents before deleting their audit events. New audit writes go through log_safe.

- Uses:
  - → `apiRepositories` App-state repositories — audit_log rows [in-process]
  - → `apiSessionTelemetry` Session telemetry and search — Retention purges session transcripts [in-process]
- Used by:
  - ← `apiMiddleware` HTTP middleware — Request audit context, declared route posture and fallback writes [in-process]
  - ← `apiSourceAccess` BigQuery enforcement modes — Refresh failures and credential rejections [in-process]
  - ← `apiBroker` Secret broker — Commits model selections before routed attempts and bounded response identifiers and public-text digests afterward [in-process]
  - ← `wkAnonymize` Anonymization — Audit row when the key is provisioned [in-process]

#### Identity and access

##### Sign-in providers — `apiAuthProviders`

*Component · Python, OIDC*

Google OIDC, Microsoft Entra (single tenant enforced), runtime SSO presets (Entra, Okta, generic OIDC), email magic link, password, Keboola OAuth with multi-project provisioning, the MCP OAuth 2.1 authorization server and outbound connect state. One provisioning path and one login audit row for every provider, behind per-IP rate limits keyed on the trusted client IP.

- Uses:
  - → `googleWorkspace` Google Workspace — OIDC sign-in; per-user data OAuth [OIDC]
  - → `entra` Microsoft Entra ID — Single-tenant OIDC [OIDC]
  - → `oidcIdp` OIDC identity provider — Runtime SSO presets [OIDC]
  - → `keboola` Keboola — OAuth sign-in, token verification and project provisioning [HTTPS]
  - → `smtpRelay` SMTP relay — Magic-link, invite and password-reset mail [SMTP]
  - → `apiGroupSync` Identity-provider group sync — Applies identity-provider groups on the sign-in callback [in-process]
  - → `appState` App state — Users and Everyone membership, OAuth clients, login audit rows [SQL]
  - → `coordination` Coordination backend — Auth rate-limit buckets [in-process or Redis]
  - → `apiPatResolver` Caller resolution — Mints the session JWT and signs connect state [in-process]
  - → `apiProductEvents` Product events — Records product events [in-process]
  - → `wkRuntime` Job runtime — An Entra sign-in with a missing or stale Membership Snapshot marks it due now and queues the users part [job queue]
- Used by:
  - ← `apiIdentityApi` Users, groups and tokens API — Sends invite setup and password-reset mail [in-process]
  - ← `apiMcp` MCP server — OAuth 2.1 access tokens [in-process]
  - ← `cliAuth` Sign-in and tokens — Password login and group refresh [HTTPS]
  - ← `cliAdminData` Admin commands for data, access and the instance — First-run admin bootstrap [HTTPS]

##### Identity-provider group sync — `apiGroupSync`

*Component · Python*

Mirrors identity-provider groups into user_group_members one source at a time: Google through the Admin SDK Directory with keyless domain-wide delegation, at sign-in and on a per-request staleness check at most every 15 minutes per user; Okta through its Management API on that staleness check; Entra through Graph transitiveMemberOf with the sign-in's delegated token, in the built-in Microsoft sign-in callback when auth.microsoft.group_sync_enabled is set and in the runtime SSO callback for the Entra preset when auth.sso.group_sync_enabled is set, and, once an admin connects an app registration, on that staleness check with app-only client credentials, all writing the same microsoft_sync rows. A source error never clears memberships, and a source never touches groups it did not create.

- Uses:
  - → `googleWorkspace` Google Workspace — Directory groups.list [HTTPS]
  - → `entra` Microsoft Entra ID — transitiveMemberOf with the sign-in token or app-only client credentials [Microsoft Graph]
  - → `oidcIdp` OIDC identity provider — Okta users and groups [HTTPS]
  - → `appState` App state — Source-owned groups, memberships and sync snapshots [SQL]
  - → `apiDirectorySync` Directory sync — Hands each refreshed person's profile to the one-person write [in-process]
- Used by:
  - ← `apiAuthProviders` Sign-in providers — Applies identity-provider groups on the sign-in callback [in-process]
  - ← `apiPatResolver` Caller resolution — Schedules a group resync when stale [in-process]
  - ← `apiAccess` Access gates — Self-heals a denial with a group resync [in-process]

##### Directory sync — `apiDirectorySync`

*Component · Python*

Behind the people switch and the directory.sync.enabled setting: reads people from the identity provider whose Group Source the instance already uses, in two ways. Each group refresh hands the refreshed person to a one-person profile write (Okta from what it already reads, Entra from the same call, Google with one users.get), and the directory-sweep worker job (enqueued by the scheduler every five minutes; each provider is swept when its interval is up, with a delta query in Entra, a last-updated search in Okta and a full read in Google) lists everyone through the clients and credentials the Group Sources hold, so Google works keyless. People are paired by the provider's own id, then email, then alias, and each provider's report is kept in directory_sync_rows, merged per field into the visible Directory row with the fixed precedence admin edit, then import, then sync. A person the provider reports as having left is marked at once and dropped from the read model after a grace period; a person that cannot be paired with one person waits in directory_unmatched for an admin. A refused permission is recorded once per provider as the missing scope on the source and reported in plain words: what still works, the permission, where to grant it. Admin status and run under /api/admin/directory/sync. A request never waits for a read. Postgres-only.

- Uses:
  - → `entra` Microsoft Entra ID — Users delta and the user with its manager [Microsoft Graph]
  - → `oidcIdp` OIDC identity provider — Okta users and mirrored group members [HTTPS]
  - → `googleWorkspace` Google Workspace — Directory users.list and users.get [HTTPS]
  - → `appState` App state — directory_sync_rows, directory_people, user_org_attributes and org_sources [SQL]
- Used by:
  - ← `apiGroupSync` Identity-provider group sync — Hands each refreshed person's profile to the one-person write [in-process]

##### Caller resolution — `apiPatResolver`

*Component · Python*

Turns the caller's credential into an identity: cookie or bearer JWT or PAT by hash lookup, expiry and revocation with a first-use-from-new-IP audit, plus the scheduler secret and X-StorageApi-Token. The result is a user or a restricted AgentPrincipal, DataAppViewerPrincipal, ChannelPrincipal or MonitoringPrincipal, whose authority is rebuilt live on every request and never takes the Admin short-circuit.

- Uses:
  - → `apiAgentAuthority` Agent authority and runs — Builds the AgentPrincipal intersection per request [in-process]
  - → `apiGrants` Grant resolution — Owner and viewer intersection for data-app viewers [in-process]
  - → `apiGroupSync` Identity-provider group sync — Schedules a group resync when stale [in-process]
  - → `cliSharedContracts` CLI and server shared contracts — Raises the 401 literals the CLI matches [in-process]
  - → `keboola` Keboola — Verifies an X-StorageApi-Token [HTTPS]
  - → `appState` App state — Token hashes, users, session participants and agents [SQL]
- Used by:
  - ← `apiMiddleware` HTTP middleware — Verifies the admin-gate-closed claim [in-process]
  - ← `apiAuthProviders` Sign-in providers — Mints the session JWT and signs connect state [in-process]
  - ← `apiAccess` Access gates — Resolves the caller [in-process]
  - ← `apiMcp` MCP server — PAT authentication [in-process]
  - ← `apiArtifactsReader` Artifacts reader host — Resolves the PAT a CLI or agent reader presents; checks PAT expiry and session revocation [in-process]
  - ← `apiMarketplaceServer` Aggregated marketplace server — PAT from HTTP Basic [in-process]
  - ← `apiWeb` Web pages — Resolves the cookie session [in-process]
  - ← `apiSharepointAccess` SharePoint read scope — Takes the human caller and the admin bypass from the authenticated request [in-process]

##### Access gates — `apiAccess`

*Component · Python*

require_admin, require_resource_access and can_access over user_groups and resource_grants with the ResourceType registry, plus admin elevation pause, read-only view-as, the human-witnessed and deny-principal guards and the auth_context classifier every page model takes. Admin short-circuits only for unrestricted humans; chat visibility needs an explicit grant.

- Uses:
  - → `apiPatResolver` Caller resolution — Resolves the caller [in-process]
  - → `apiGroupSync` Identity-provider group sync — Self-heals a denial with a group resync [in-process]
  - → `appState` App state — user_groups, memberships and resource_grants [SQL]
- Used by:
  - ← `apiMiddleware` HTTP middleware — Refuses every non-read under view-as [in-process]
  - ← `apiGrants` Grant resolution — Admin, principal-session, collection and data-app-owner checks [in-process]
  - ← `apiIdentityApi` Users, groups and tokens API — Admin and resource gates [in-process]
  - ← `apiPolicies` Table access policies — Resolves the caller principal and grants [in-process]
  - ← `apiAgentAuthority` Agent authority and runs — Each granter's current grants and admin status [in-process]
  - ← `apiArtifactKnowledgeSpaces` Artifact knowledge spaces — Current parent permissions, independent member access and human-owner delegation checks [in-process]
  - ← `apiWorkflows` Workflows API — Artifact level checks: Reader to show, Editor to save a version [in-process]
  - ← `apiArtifacts` Artifacts API — Owner and admin checks under the Reader, Commenter and Editor role model [in-process]
  - ← `apiContentSystems` Content systems — Checks a Store content system is visible to the viewer [in-process]
  - ← `apiLibraryModels` Library read models — Classifies the caller and checks grants [in-process]
  - ← `apiWeb` Web pages — Page gating [in-process]
  - ← `gwChatChannels` Chat Channels — Chat access and the package-aware reach of every member [in-process]
  - ← `gwGrounding` Answer grounding and suggestions — Checks RBAC before linking a document [in-process]

##### Grant resolution — `apiGrants`

*Component · Python*

Table-grain checks (can_access_table, get_accessible_tables): restricted principals go through can_access_session; an Admin with an all-surface credential sees every table; everyone else sees only tables in a data package in their stack, plus their collections and owned data apps, and a PAT surface other than all fails closed to stack. Also the closed sets of grant scopes and sources, SharePoint audience classes, and the service-account and identity naming rules.

- Uses:
  - → `apiAccess` Access gates — Admin, principal-session, collection and data-app-owner checks [in-process]
  - → `apiLibraryModels` Library read models — Stack-gates every non-admin table check through the caller's data packages [in-process]
  - → `apiRepositories` App-state repositories — resource_grants, groups and memberships [in-process]
- Used by:
  - ← `apiPatResolver` Caller resolution — Owner and viewer intersection for data-app viewers [in-process]
  - ← `apiQuery` Query API — Accessible tables and per-table access checks [in-process]
  - ← `apiSqlGate` SQL gate — Shared refusal message for a table outside the stack [in-process]
  - ← `apiArtifactsLiveData` Artifacts live data — Re-checks the viewer's table access on every serve [in-process]
  - ← `apiLibraryModels` Library read models — Table RBAC [in-process]
  - ← `apiPeople` People API — Which agents, metric tables and decision domains the caller can reach [in-process]
  - ← `gwGrounding` Answer grounding and suggestions — Accessible tables for the data overview [in-process]
  - ← `wkCrawler` SharePoint crawler — One naming rule for mirrored Entra groups [in-process]

##### Users, groups and tokens API — `apiIdentityApi`

*Component · FastAPI*

Groups, members and resource grants admin, /api/users, personal access tokens, service accounts and their per-table access-policy writer allowances, external SSO configuration, the Okta and Entra group sources and the share-request queue. Membership rows carry a source so sign-in group sync cannot clobber admin-added members; SSO, Okta and Entra secrets are write-only.

- Uses:
  - → `apiAccess` Access gates — Admin and resource gates [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — SSO client secret, Okta key and Entra client secret [in-process]
  - → `oidcIdp` OIDC identity provider — Validates SSO discovery and tests the Okta client [HTTPS]
  - → `entra` Microsoft Entra ID — Tests the Entra group source client [Microsoft Graph]
  - → `appState` App state — Users, groups, members, grants and tokens [SQL]
  - → `apiSessionTelemetry` Session telemetry and search — Purges a deleted user's sessions, usage rows and transcripts [in-process]
  - → `gwChatApi` Chat API — Stops a deleted user's live chat sessions before the purge [in-process]
  - → `apiAuthProviders` Sign-in providers — Sends invite setup and password-reset mail [in-process]
  - → `apiProductEvents` Product events — Records product events [in-process]
  - → `apiKnowledgeRepository` Personal Knowledge Repository API — Deleting a user erases their repository [in-process]
  - → `apiPolicies` Table access policies — Administers per-table writer allowances under the policy-write lock [in-process]
- Used by:
  - ← `cliAuth` Sign-in and tokens — Personal access tokens under /auth/tokens [HTTPS]
  - ← `cliClients` User scope and agent-client adapters — Mints the telemetry token [HTTPS]
  - ← `cliAdminData` Admin commands for data, access and the instance — Groups, grants, users, SSO and service accounts [HTTPS]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — Tokens and groups [HTTPS]
  - ← `spaAdminStore` Admin pages for the store and marketplaces — Share requests and grants [HTTPS]

#### Directory and People

##### Directory API — `apiDirectory`

*Component · FastAPI*

Where people sit in the company: /api/directory/person and /api/directory/unit for everyone signed in, and /api/admin/directory/sources, where an admin imports every person one source knows (Unit and the units above it, manager, title), replacing what that source imported before, and lists the sources. src/directory/resolve.py turns the rows into a person or a Unit and names each account's Unit for the Activity center. With a main source chosen by an admin (an import, job or SCIM source), that source and the other admin-added sources decide who is listed and when a person departs, and Okta, Google and Microsoft only pair accounts and fill empty fields; people only a provider knows are kept and shown in Review. A row an admin applied from a Correction Report has source admin, and no import overwrites or deletes it. It describes the organization and changes who may reach what only through unit groups: behind the unit_groups switch, an admin makes an access group from a unit, and src/directory/unit_groups.py recomputes its members in the transaction that changes a person, pairs an account or marks a departure. Behind the directory switch; Postgres-only.

- Uses:
  - → `appState` App state — org_sources, directory_source_rows, directory_imports, directory_admin_edits and directory_people, and the user_org_attributes read model derived from them; reads users [SQL]
  - → `apiConfig` Runtime configuration, switches and secrets — The directory switch [in-process]
  - → `apiPeople` People API — While the people switch is on, enriches a person with their Job Description, agents, help counts and what else they own, and hides a hidden person from everyone else [in-process]
- Used by:
  - ← `apiPeople` People API — Where people sit, their managers and Units, and whether a Unit path exists; an applied Correction Report becomes an admin row [in-process]
  - ← `apiOnboarding` Onboarding and self-service API — Groups the Activity center leaderboard by Unit when the directory is the source of teams [in-process]
  - ← `apiMcp` MCP server — directory_person and directory_unit, listed only while the directory switch is on [HTTP]
  - ← `cliKnowledge` Knowledge, semantics and sources commands — agnes directory person and unit [HTTPS]
  - ← `cliAdminData` Admin commands for data, access and the instance — agnes admin directory import and sources [HTTPS]
  - ← `spaPeople` People pages — A person's and a Unit's page [HTTPS]

##### People API — `apiPeople`

*Component · FastAPI*

The People section (src/people), behind the people switch, which also opens the directory, with its Capabilities part: search over people by name (the account's, else the directory's), title, Unit path and Responsibility in the everyone, my_unit and leads views, the unit tree, the Reporting Lines tree served a branch at a time (a start, a depth and a focus person's chain, with each node's direct and total counts) and the caller's own Job Description under /api/directory; the person card the Directory API returns, enriched with the person's agents (another person sees only ready agents they can reach), each agent's Unit (its own, its parent agent's or its owner's), the owner, backup and manager to escalate to, its check-before and review settings in plain words, and what else the person owns (metrics, decision and curated domains the caller can reach); Correction Reports a person files (10 in 24 hours), which an admin applies as a directory row of source admin or declines; Help Records under /api/v1/help-records, which only an agent records, for the person driving the session and never its owner (20 an hour per person, 3 per session), which only the helped person confirms or declines and either of the two hides, a confirmed one counting on the owner's card for 90 days; and the admin list of agents whose owner was deactivated, with the backup and the former owner's manager as who could take each over. Members of the people.hidden_groups never appear. Groups: a person's access groups on the person card and GET /api/directory/groups and /groups/{id} (members as People rows, 404 people_group_not_found alike for unknown, unlisted and excluded groups; Everyone, service-account groups and, in super admin mode, groups that guard internal data stay out), a group highlight on Reporting Lines, and people.unlisted_groups, which hides a group while its members stay listed. Agent-led Units: a unit led by an agent, keyed by its lead, whose members are the agents under it, drawn under the lead's own unit and counted in its parent's agents. Capabilities under /api/directory/capabilities and /api/v1/capability-evidence: declared by the holder, confirmed by receivers of work from evidence read from existing records (never a conversation's text), and ranked first in search and in who can help with. Validates and applies an agent's parent agent, Unit, backup and led unit for a Settings Change. It shows what the Directory and the agents already know and grants nothing. Postgres-only.

- Uses:
  - → `apiDirectory` Directory API — Where people sit, their managers and Units, and whether a Unit path exists; an applied Correction Report becomes an admin row [in-process]
  - → `appState` App state — job_descriptions, help_records, directory_corrections, agent_units, capabilities and capability_evidence; agents.parent_agent_id, agents.unit_path and agent_contacts.is_backup; reads users, agents, group members and grants [SQL]
  - → `apiConfig` Runtime configuration, switches and secrets — The people switch, people.hidden_groups, people.unlisted_groups, capabilities.help_counts, capabilities.propose_after and capabilities.stale_after_days [in-process]
  - → `apiGrants` Grant resolution — Which agents, metric tables and decision domains the caller can reach [in-process]
  - → `apiNotify` Notifications and operator mirrors — A help_record Needs-you item for the helped person and a directory_correction_decided update for the reporter, resolved once decided [in-process]
  - → `wkRuntime` Job runtime — A Correction Report and its decision queue admin-queue-notifications [job queue]
- Used by:
  - ← `apiDirectory` Directory API — While the people switch is on, enriches a person with their Job Description, agents, help counts and what else they own, and hides a hidden person from everyone else [in-process]
  - ← `apiAgentsApi` Agent profiles API — A Settings Change of an agent's parent agent, Unit, backup or led unit (leads_unit) is validated and applied there [in-process]
  - ← `apiWeb` Web pages — The people route guard and whether a /people/{id} page exists [in-process]
  - ← `apiMcp` MCP server — directory_search, directory_units, directory_groups, directory_group, directory_reporting_lines, directory_job_description, \_set and directory_correction_report while the people switch is on; record_help, help_records_list, help_record_decide, find_capability, capabilities_list, capability_declare and capability_confirm while the capabilities switch is on [HTTP]
  - ← `cliKnowledge` Knowledge, semantics and sources commands — agnes directory search, units, reporting-lines, job-description and correction; agnes help-records list, decide and record [HTTPS]
  - ← `cliAdminData` Admin commands for data, access and the instance — agnes admin directory corrections, decide and orphans [HTTPS]
  - ← `spaPeople` People pages — People search, the unit tree, Reporting Lines a branch at a time, the caller's Job Description and Correction Reports [HTTPS]

#### App state

##### Repositories factory — `apiRepoFactory`

*Component · Python*

The \_REGISTRY plus one \*\_repo() function per repository, resolving on every call the DuckDB or Postgres class for the active backend. A Postgres-only key on DuckDB raises RequiresPostgresBackend, answered as a typed 501. Callers reach repositories through these functions; the remaining direct instantiations are frozen by tests/test_backend_split_guard.py, and no new one may be added.

- Uses:
  - → `apiRepositories` App-state repositories — Constructs the class registered for the active backend [in-process]
  - → `apiAppStateSchema` App-state schema models — Postgres repositories get the SQLAlchemy engine [in-process]
  - → `apiDuckdbSessions` DuckDB and DuckLake sessions — DuckDB repositories get a system.duckdb cursor [in-process]
- Used by:
  - ← `apiMonitoring` Monitored indicators — Indicator sets, selections, evaluation fences and personal finding state [in-process]
  - ← `wkMonitoring` Indicator evaluation — Durable evaluations, observations, source proofs and finding revisions [in-process]

##### App-state repositories — `apiRepositories`

*Component · Python, SQLAlchemy, DuckDB*

Every app-state repository, one module per table family: identity and grants, the data catalog and connections, the semantic layer, knowledge and memory, marketplace and store, MCP sources, artifacts, audit and usage, jobs and notifications, chat and agents, collections and the fact graph. Postgres chat-turn repositories atomically save pending admissions with user messages, retain retry receipts and arbitrate queued cancellation against owner-fenced dispatch. New ones are Postgres-only (\<name>\_pg.py); a method change on a frozen DuckDB and Postgres pair changes both files.

- Uses:
  - → `appState` App state — Reads and writes app-state rows [SQL]
  - → `apiConfig` Runtime configuration, switches and secrets — Encrypts vault, SSO, source-credential and OAuth-token columns [in-process]
  - → `apiKnowledgeSearch` Knowledge search — BM25 indexes on the DuckDB backend [in-process]
  - → `apiProductEvents` Product events — Records product events [in-process]
- Used by:
  - ← `apiAudit` Audit log — audit_log rows [in-process]
  - ← `apiGrants` Grant resolution — resource_grants, groups and memberships [in-process]
  - ← `apiRepoFactory` Repositories factory — Constructs the class registered for the active backend [in-process]
  - ← `apiDecisions` Company decisions API — company_decisions, company_decision_usage, decision_requests, decision_request_votes, memory_open_questions, improvement_proposals, resource_grants, memory_domains, users [in-process]
  - ← `apiKnowledgeSearch` Knowledge search — Candidate chunks, memory items, metrics, glossary and the asking person's past chat turns [in-process]
  - ← `apiArtifactKnowledgeSpaces` Artifact knowledge spaces — Pages, immutable revisions, Space membership, agent content editing grants and asset rows [in-process]

##### App-state schema models — `apiAppStateSchema`

*Component · Python, SQLAlchemy*

The pooled SQLAlchemy engine with statement timeouts, the Alembic head check and startup upgrade, cross-process advisory leases (rebuild, seed, knowledge, export) and one model module per table cluster on Base.metadata. A new app-state table is a model here plus an Alembic revision, never a src/db.py ladder step.

- Uses:
  - → `appState` App state — Pooled connections, bounded statements, advisory locks; runs the Alembic upgrade to head in-process at startup [SQL]
- Used by:
  - ← `apiAppFactory` App factory and process roles — Upgrades the Postgres schema to head and takes the seed lease at boot [in-process]
  - ← `apiRepoFactory` Repositories factory — Postgres repositories get the SQLAlchemy engine [in-process]

##### DuckDB and DuckLake sessions — `apiDuckdbSessions`

*Component · Python, DuckDB*

Every DuckDB session: the frozen system.duckdb ladder, the read-only analytics reader (per-request ATTACH of extract.duckdb files on legacy, one long-lived DuckLake reader otherwise), the DuckLake writer singleton and the startup install of community extensions. The legacy read path re-attaches registered remote catalogs with LOAD only and never installs a community extension; the DuckLake reader installs ducklake and postgres when it opens.

- Uses:
  - → `analytics` Analytics plane — Read-only analytics session; DuckLake reader and writer [DuckDB / DuckLake]
  - → `extracts` Extracts tree — Attaches each extract.duckdb read-only on the legacy read path [DuckDB]
  - → `appState` App state — system.duckdb on the frozen DuckDB backend [DuckDB]
  - → `wkExtractContract` Extract contract and remote-attach gate — Replays \_remote_attach only for registered remote sources [in-process]
  - → `apiSourceAccess` BigQuery enforcement modes — Wraps the reader in the BigQuery passthrough guard [in-process]
  - → `apiPolicies` Table access policies — Registers the agnes_hmac policy function [in-process]
  - → `bigquery` Google BigQuery — Re-attaches remote catalogs per read [DuckDB BigQuery extension]
  - → `keboola` Keboola — Re-attaches remote catalogs per read [DuckDB Keboola extension]
  - → `snowflake` Snowflake — Attaches for remote rows [DuckDB Snowflake extension]
  - → `databricks` Databricks — Optional Unity Catalog ATTACH [DuckDB uc_catalog]
  - → `duckdbExtensions` DuckDB extension repository — Installs community extensions at startup [HTTPS]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Extension, credential-host and token allowlists on re-attach and startup install [in-process]
  - → `wkBigQuery` BigQuery connector — Attach URL, metadata token and session settings for per-read re-attach [in-process]
  - → `wkSnowflake` Snowflake connector — attach_snowflake and the ADBC driver install [in-process]
  - → `wkDatabricks` Databricks connector — attach_unity_catalog [in-process]
  - → `wkKeboola` Keboola connector — Per-connection attach token [in-process]
- Used by:
  - ← `apiRepoFactory` Repositories factory — DuckDB repositories get a system.duckdb cursor [in-process]
  - ← `apiSqlGate` SQL gate — Catalog snapshot of local relations [in-process]
  - ← `wkOrchestrator` SyncOrchestrator — Takes the DuckLake writer singleton [in-process]

#### Data access and query

##### Query API — `apiQuery`

*Component · FastAPI, DuckDB*

POST /api/query (SELECT and WITH only, per-view RBAC, access-policy substitution, remote-engine dispatch) and the admin-only hybrid query. Its guard helpers are imported by remote query, the SQL gate, artifacts live data and the worker, so a change here changes every SQL entry point; the hybrid route skips grants and policies and stays behind require_admin_all_surface.

- Uses:
  - → `apiSqlGate` SQL gate — Per-view verdict for every referenced relation [in-process]
  - → `apiPolicies` Table access policies — Substitutes the table's policy [in-process]
  - → `apiRemoteEngines` Remote engines — Routes a remote statement to its one engine [in-process]
  - → `analytics` Analytics plane — Runs the guarded statement on the master views [DuckDB]
  - → `bigquery` Google BigQuery — Remote push-down under the dry-run scan cap [DuckDB BigQuery extension]
  - → `databricks` Databricks — Remote execution, byte-limited [Statement Execution API]
  - → `snowflake` Snowflake — Registry-gated sf.\* paths inside DuckDB [DuckDB Snowflake extension]
  - → `appState` App state — table_registry rows; query audit rows [SQL]
  - → `apiSourceAccess` BigQuery enforcement modes — Refuses passthrough mixing, materialized copies and inadmissible service BigQuery statements [in-process]
  - → `apiCatalog` Catalog and table metadata API — Per-user scan quota and the BigQuery dry-run byte estimate [in-process]
  - → `apiGrants` Grant resolution — Accessible tables and per-table access checks [in-process]
  - → `wkDatabricks` Databricks connector — Guardrails, native rewrite and execution of Databricks remote statements [in-process]
- Used by:
  - ← `apiRemoteEngines` Remote engines — Reuses the query guard's SQL masking and catalog-metadata checks [in-process]
  - ← `apiCatalog` Catalog and table metadata API — Reuses the query guards and quota for sample and scan [in-process]
  - ← `apiWorkflows` Workflows API — Runs a workflow's fixed agnes.query statement as the workflow owner through the same catalog query path as POST /api/query, after comparing the tables it reads with the identities pinned at activation [in-process]
  - ← `apiArtifactsLiveData` Artifacts live data — run_catalog_query with RBAC, policies and engine caps [in-process]
  - ← `apiDataAppViews` Agent access to data apps — Runs a declared view as the principal the caller acts as, through the catalog query path [in-process]
  - ← `wkMonitoring` Indicator evaluation — Resolves and checks metric source dependencies [in-process]
  - ← `cliQuery` Query, catalog and snapshots — Server-side execution: POST /api/query [HTTPS]
  - ← `cliMcp` Stdio MCP server — Query tool [HTTPS]

##### SQL gate — `apiSqlGate`

*Component · Python*

Parses submitted SQL with DuckDB's own parser, resolves every relation against a catalog snapshot and refuses file paths, internal extract tables, ungranted catalogs and functions outside the allowlist, failing closed with 503 when it cannot verify. Also quote_ident (the one identifier quoting), identifier validation, per-dialect lexical masking, statement deadlines and length limits; nothing builds SQL by formatting a quoted name itself.

- Uses:
  - → `apiDuckdbSessions` DuckDB and DuckLake sessions — Catalog snapshot of local relations [in-process]
  - → `apiGrants` Grant resolution — Shared refusal message for a table outside the stack [in-process]
- Used by:
  - ← `apiQuery` Query API — Per-view verdict for every referenced relation [in-process]
  - ← `apiRemoteEngines` Remote engines — Gates hybrid SQL; dialect masking [in-process]

##### Remote engines — `apiRemoteEngines`

*Component · Python*

Detects which registered remote rows a statement names per engine (BigQuery and Databricks are registered) and refuses a statement straddling two (remote_cross_engine_unsupported) without executing anything; also the engine behind the hybrid query, which validates BigQuery sub-queries, pre-checks COUNT, fetches Arrow and joins in DuckDB.

- Uses:
  - → `apiSqlGate` SQL gate — Gates hybrid SQL; dialect masking [in-process]
  - → `apiSourceAccess` BigQuery enforcement modes — Refuses passthrough BigQuery references [in-process]
  - → `wkBigQuery` BigQuery connector — BigQuery client and credentials [in-process]
  - → `appState` App state — Remote table_registry rows per engine [SQL]
  - → `bigquery` Google BigQuery — Hybrid sub-query COUNT pre-check and Arrow fetch [BigQuery jobs API]
  - → `apiQuery` Query API — Reuses the query guard's SQL masking and catalog-metadata checks [in-process]
- Used by:
  - ← `apiQuery` Query API — Routes a remote statement to its one engine [in-process]
  - ← `apiArtifactsLiveData` Artifacts live data — Validates remote references in a manifest [in-process]

##### Table access policies — `apiPolicies`

*Component · Python, DuckDB*

Binds a table's one admin-authored SQL policy to the caller's $user_email, $user_id and $user_groups; every server-side read substitutes it for the table, filtering rows and masking columns, transpiled per engine dialect. Includes the save-time validator, the no-SQL builder and the agnes_hmac function. Service-app jobs may replace explicitly allowed table policies through the same validated admin write, with live writer revocation and authority bounded by immutable run creation; their context read exposes only named mapping sync times and group existence and ownership.

- Uses:
  - → `apiAccess` Access gates — Resolves the caller principal and grants [in-process]
  - → `wkAnonymize` Anonymization — agnes_hmac keyed by the instance anonymization key [in-process]
  - → `analytics` Analytics plane — Describes policy-wrapped relations [DuckDB]
  - → `appState` App state — table_registry rows, group memberships and sync_state [SQL]
  - → `apiInstanceAdmin` Instance admin and operations — Runs job policy writes through the shared admin validation and revision path [in-process]
- Used by:
  - ← `apiDuckdbSessions` DuckDB and DuckLake sessions — Registers the agnes_hmac policy function [in-process]
  - ← `apiQuery` Query API — Substitutes the table's policy [in-process]
  - ← `apiCatalog` Catalog and table metadata API — Policy-substituted sample, scan, profile and effective schema [in-process]
  - ← `apiMcp` MCP server — Substitutes the table's access policy in the per-table SELECT [in-process]
  - ← `apiArtifactsLiveData` Artifacts live data — Policy revision a cached viewer result is bound to [in-process]
  - ← `apiInstanceAdmin` Instance admin and operations — Validates, probes and compiles access policies at authoring time [in-process]
  - ← `apiIdentityApi` Users, groups and tokens API — Administers per-table writer allowances under the policy-write lock [in-process]
  - ← `dataApp` Hosted data app — Writes allowed policies and reads narrow mapping and group context with a run-scoped token [HTTPS]

##### BigQuery enforcement modes — `apiSourceAccess`

*Component · Python*

Per connection and table BigQuery enforcement: service reads with the connection identity; passthrough reads as the asking person under their own delegated Google token, with no materialized or shared copy, no source mixing and no view-as. Dry-runs statements to collect referenced tables and refreshes delegated tokens single-flight.

- Uses:
  - → `bigquery` Google BigQuery — Dry-runs statements to collect referenced tables [BigQuery jobs API]
  - → `googleWorkspace` Google Workspace — Refreshes each person's delegated token [OAuth 2.0]
  - → `coordination` Coordination backend — Single-flight token-refresh lease [in-process or Redis]
  - → `apiAudit` Audit log — Refresh failures and credential rejections [in-process]
  - → `appState` App state — Per-user source credentials, the enforcement snapshot and session audience [SQL]
- Used by:
  - ← `apiMiddleware` HTTP middleware — Opens a per-request enforcement snapshot [in-process]
  - ← `apiDuckdbSessions` DuckDB and DuckLake sessions — Wraps the reader in the BigQuery passthrough guard [in-process]
  - ← `apiQuery` Query API — Refuses passthrough mixing, materialized copies and inadmissible service BigQuery statements [in-process]
  - ← `apiRemoteEngines` Remote engines — Refuses passthrough BigQuery references [in-process]
  - ← `apiCatalog` Catalog and table metadata API — BigQuery enforcement mode, passthrough refusals and statement admission [in-process]
  - ← `apiArtifactsLiveData` Artifacts live data — Refuses passthrough BigQuery in shared mode and view-as; withholds rows the enforcement snapshot gates [in-process]
  - ← `apiInstanceAdmin` Instance admin and operations — Gates registry and data-project changes on BigQuery enforcement modes [in-process]
  - ← `wkBigQuery` BigQuery connector — Per-user delegated credentials for passthrough reads [in-process]

##### Catalog and table metadata API — `apiCatalog`

*Component · FastAPI, Arrow*

/api/catalog profiles, /api/v2 catalog, schema, sample and scan (the snapshot path, Arrow IPC), metrics CRUD with owners and contract-bound approvals (Postgres-only), certified queries whose parameterised SELECT, joined with the rows of declared MCP tool inputs fetched as the owner, is certified against a reference result run as the query's owner and checked daily and certification requests with votes and an admin queue (Postgres-only), column-metadata CRUD, a read-only glossary (written only by the semantic projection), and the scheduled BigQuery metadata refresh. where_validator.py is the single predicate perimeter before BigQuery; the v2 quota is per process, so caps multiply per replica.

- Uses:
  - → `apiQuery` Query API — Reuses the query guards and quota for sample and scan [in-process]
  - → `wkBigQuery` BigQuery connector — Labelled snapshot scans and metadata refresh [in-process]
  - → `wkDatabricks` Databricks connector — Remote schema and scan [in-process]
  - → `wkSnowflake` Snowflake connector — Remote schema [in-process]
  - → `analytics` Analytics plane — Sample and schema over local views [DuckDB]
  - → `keboola` Keboola — Pushes column metadata [Storage API]
  - → `coordination` Coordination backend — Catalog cache invalidation [in-process or Redis]
  - → `appState` App state — Registry, metric definitions, glossary terms, column metadata, metadata cache [SQL]
  - → `apiPolicies` Table access policies — Policy-substituted sample, scan, profile and effective schema [in-process]
  - → `apiSourceAccess` BigQuery enforcement modes — BigQuery enforcement mode, passthrough refusals and statement admission [in-process]
  - → `wkProfiler` Data profiler — Re-profiles a table on demand [in-process]
  - → `wkDeliveries` Outbound deliveries — Certifying a query again queues the owner notices in the certify transaction [job queue]
  - → `apiMcpSources` MCP sources — Certify and the daily certified query check fetch a query's MCP inputs as its owner through the reader-only passthrough service and the fetch engine [in-process]
- Used by:
  - ← `apiQuery` Query API — Per-user scan quota and the BigQuery dry-run byte estimate [in-process]
  - ← `apiBuilders` Builder assistants — Reads a candidate table's RBAC-checked columns for the semantic-model builder [in-process]
  - ← `apiWorkspaceTemplates` Workspace templates and prompts — Metrics rendered into CLAUDE.md [in-process]
  - ← `gwGrounding` Answer grounding and suggestions — Column schemas and accessible metric definitions for the data overview [in-process]
  - ← `cliPull` Pull and distribution sync — Auto-snapshots access-policied tables through /api/v2/scan; agnes watch polls /api/catalog/tables [HTTPS]
  - ← `cliQuery` Query, catalog and snapshots — /api/v2/scan for snapshots; schema, sample, catalog, profiles and metrics [HTTPS]
  - ← `cliKnowledge` Knowledge, semantics and sources commands — Glossary [HTTPS]
  - ← `cliMcp` Stdio MCP server — Catalog, schema and sample tools [HTTPS]
  - ← `cliAdminData` Admin commands for data, access and the instance — Table metadata and metric import [HTTPS]
  - ← `spaCatalog` Catalog, connections and docs pages — Catalog tables and samples [HTTPS]

##### Distribution and sync API — `apiManifest`

*Component · FastAPI*

GET /api/sync/manifest (the caller's tables with sync_state md5 and optional 15-minute signed URLs), parquet download and the /check-access target of Caddy's forward_auth, sync trigger and settings, attachment download and the agnes push upload. The trigger only queues data-refresh; sync.py also holds the \_run_sync body the worker executes.

- Uses:
  - → `wkRuntime` Job runtime — Queues data-refresh [job queue]
  - → `apiLibraryModels` Library read models — Which packages are in the caller's stack [in-process]
  - → `objectStore` Object store — Presigns a GET only when the mirror md5 matches sync_state [S3]
  - → `extracts` Extracts tree — Streams parquet downloads [File]
  - → `stateDisk` Instance data disk — Uploaded session transcripts and CLAUDE.local.md [File]
  - → `appState` App state — sync_state, table_registry and subscriptions [SQL]
  - → `wkOrchestrator` SyncOrchestrator — data-refresh rebuilds master views after extraction [in-process]
  - → `wkKeboola` Keboola connector — data-refresh runs the extractor in a subprocess and checks upstream change times [in-process]
  - → `wkBigQuery` BigQuery connector — data-refresh materializes registered BigQuery SQL [in-process]
  - → `wkDatabricks` Databricks connector — data-refresh materializes registered SQL on the warehouse [in-process]
  - → `wkSnowflake` Snowflake connector — data-refresh materializes registered Snowflake SQL [in-process]
  - → `wkProfiler` Data profiler — data-refresh profiles each synced table in a profiler subprocess [subprocess]
  - → `wkMirror` Object store and distribution mirror — Reads the cached \_mirrored.json index before signing a URL [in-process]
  - → `wkKnowledgePackaging` Knowledge packaging and digests — Lists packaged Collection files in the manifest [in-process]
  - → `apiSessionPipeline` Session pipeline — Runs the usage processor on an uploaded session [in-process]
- Used by:
  - ← `wkRuntime` Job runtime — data-refresh runs the \_run_sync body [in-process]
  - ← `cliPull` Pull and distribution sync — GET /api/sync/manifest and /api/data/{table}; pull confirmation [HTTPS]
  - ← `cliKnowledge` Knowledge, semantics and sources commands — Connector attachments [HTTPS]
  - ← `cliPush` Session and content upload — POST /api/upload/sessions, local-md and audit-events [HTTPS]
  - ← `cliAdminData` Admin commands for data, access and the instance — Sync trigger [HTTPS]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — Sync status and trigger [HTTPS]

##### Source connections — `apiSourceConnections`

*Component · FastAPI*

Named multi-project source connections (Keboola, Databricks, Snowflake, SharePoint, MCP) with catalog browse before registering, per-user source OAuth, Keboola project import, the connector manifest, and the Jira webhook, which verifies HMAC-SHA256 before anything else. Also serves Agnes's own telemetry tables through the query plumbing with RBAC applied per request.

- Uses:
  - → `apiConfig` Runtime configuration, switches and secrets — Vault-encrypted connection and user credentials [in-process]
  - → `apiJiraConnector` Jira connector — Ingests a verified Jira webhook [in-process]
  - → `keboola` Keboola — Lists projects and buckets; mints project tokens [Storage API]
  - → `databricks` Databricks — Catalog discovery [Statement Execution API]
  - → `snowflake` Snowflake — Catalog discovery [DuckDB Snowflake extension]
  - → `googleWorkspace` Google Workspace — Per-user OAuth consent for BigQuery passthrough [OAuth 2.0]
  - → `appState` App state — Connections; RBAC-filtered views of system tables [SQL]
  - → `apiMcpConnector` Universal MCP connector — Introspects a derived MCP source's tools; PKCE for per-user source OAuth [in-process]
  - → `apiSharepointAccess` SharePoint read scope — Releases a removed SharePoint connection's collections and drops its access and crawl state [in-process]
- Used by:
  - ← `jira` Atlassian Jira — Signed issue webhooks [HTTPS]
  - ← `cliKnowledge` Knowledge, semantics and sources commands — Per-user data-source credentials [HTTPS]
  - ← `cliAdminData` Admin commands for data, access and the instance — Source connections [HTTPS]
  - ← `spaCatalog` Catalog, connections and docs pages — Personal source credentials [HTTPS]

##### Jira connector — `apiJiraConnector`

*Component · Python*

Webhook-driven Jira ingestion: fetches the full issue, stores raw JSON and attachments, rewrites only the affected monthly parquet under file locks and queues a deduplicated jira-refresh. Also the SLA poll and consistency check run by admin endpoints. The systemd/ and bin/ files are legacy bare-VM artifacts nothing installs.

- Uses:
  - → `jira` Atlassian Jira — Issue, comments, attachments, SLA fields and organizations [REST]
  - → `extracts` Extracts tree — Monthly issue parquet and extract.duckdb [File]
  - → `stateDisk` Instance data disk — Raw issue JSON and attachments [File]
  - → `wkRuntime` Job runtime — Queues a deduplicated jira-refresh [job queue]
  - → `appState` App state — Jira token and webhook secret from the vault [SQL]
- Used by:
  - ← `apiSourceConnections` Source connections — Ingests a verified Jira webhook [in-process]
  - ← `apiInstanceAdmin` Instance admin and operations — SLA poll and consistency check [in-process]
  - ← `gwFileIntake` File intake and previews — Jira attachment catalogue [in-process]
  - ← `wkRuntime` Job runtime — jira-refresh updates \_meta; jira-org-refresh rebuilds organizations [in-process]

#### Semantic layer

##### Semantic layer API — `apiSemanticApi`

*Component · FastAPI*

Admin CRUD over semantic models and sources (Apache Ossie documents) with public export and search, the scheduled semantic-sources refresh, Keboola semantic sync, coverage and mutes, answer feedback, the auto-draft sweep that spawns headless sessions, and semantic findings and annotations. Documents are validated before save; the sweep is Postgres-only and a no-op without a local ChatManager. Every content read serves the effective document, the stored document with its active semantic annotations applied while the semantic_annotations switch is on; an admin's finding only opens a review proposal.

- Uses:
  - → `apiSemanticEngine` Semantic layer engine — Fetches, validates, stores and projects documents; submits findings and reads effective documents [in-process]
  - → `gwChatManager` ChatManager — Auto-draft sweep runs headless sessions [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — Stores or removes a git source's access token in the vault [in-process]
  - → `appState` App state — Semantic models, sources, feedback, mutes and semantic annotations [SQL]
- Used by:
  - ← `apiWorkspaceTemplates` Workspace templates and prompts — Readable semantic models listed in CLAUDE.md [in-process]
  - ← `cliPull` Pull and distribution sync — Semantic-model bundle [HTTPS]
  - ← `cliKnowledge` Knowledge, semantics and sources commands — Semantic models, their annotations and feedback [HTTPS]
  - ← `cliAdminData` Admin commands for data, access and the instance — Semantic models, sources, coverage, feedback, findings and annotations [HTTPS]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — Semantic sources [HTTPS]
  - ← `spaImprovement` Improvement page — Semantic annotations [HTTPS]
  - ← `spaCatalog` Catalog, connections and docs pages — Semantic models [HTTPS]

##### Semantic layer engine — `apiSemanticEngine`

*Component · Python*

Fetches Ossie documents (upload, git, or a connection adapter for the Keboola Metastore, Snowflake semantic views and Databricks metric views), validates them against the pinned schema, stores them whole in semantic_models and projects metric_definitions, glossary_terms and column_metadata with a prune scoped to each source. Adapters only return documents and the importer validates and persists them; the Keboola Metastore login sync is a second writer that validates and stores its composed documents itself before projecting them. Both sync paths reconcile semantic annotations against the new document at every sync, whatever the switch (a changed base suspends one, a missing object or model orphans it, none is deleted), and project the effective document. It also holds the effective-document merge every reader goes through and the annotation review that turns an approved finding into an annotation.

- Uses:
  - → `gitHosts` Git hosts — Clones registered semantic-model repositories [git]
  - → `keboola` Keboola — Metastore semantic models, metrics and glossary [HTTPS]
  - → `snowflake` Snowflake — Semantic views [DuckDB Snowflake extension]
  - → `databricks` Databricks — Unity Catalog metric views [Statement Execution API]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Git host, scheme and token allowlists [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — A source's vault-stored access token, read on each clone while its switch is on [in-process]
  - → `appState` App state — semantic_models, their projections, semantic_annotations and semantic improvement proposals [SQL]
- Used by:
  - ← `apiSemanticApi` Semantic layer API — Fetches, validates, stores and projects documents; submits findings and reads effective documents [in-process]
  - ← `wkMemoryCapture` Corporate memory capture — Applies an approved semantic finding as a semantic annotation [in-process]

#### Knowledge and memory

##### Corporate memory and knowledge API — `apiKnowledgeApi`

*Component · FastAPI*

Corporate memory: memory domains, memory signals, the proposal review queue and memory items with their usage, moving a semantic-layer proposal to memory, open knowledge questions answered as memory signals, the items a person receives with their own dismissals and problem reports, the delivery bundle and the detection-run ledger, knowledge digests, unified /api/knowledge/search and the authoring suggestions queue. Renders the memory items that reach a caller into .claude/rules/km\_\*.md for both the laptop pull and the chat sandbox. Search resolves the caller's grants fail-closed before it fans out.

- Uses:
  - → `apiKnowledgeSearch` Knowledge search — Fans one query over collections, knowledge and tables [in-process]
  - → `wkMemoryCapture` Corporate memory capture — Proposal review, item retirement, problem reports queued for the improvement agent, moving a semantic proposal to memory and answering an open knowledge question, which queues a direct-only corporate-memory-improve run [in-process]
  - → `appState` App state — memory_items with their usage and dismissals, proposals, memory_open_questions, memory signals from problem reports and answered questions, memory domains, digests and suggestions [SQL]
  - → `apiSharepointAccess` SharePoint read scope — Gates memory and digest delivery on their sources [in-process]
- Used by:
  - ← `gwWorkspace` Workspace and profile staging — Corporate memory as .claude/rules/km\_\*.md [in-process]
  - ← `cliPull` Pull and distribution sync — Memory bundle, knowledge digests and knowledge packages [HTTPS]
  - ← `cliQuery` Query, catalog and snapshots — /api/knowledge/search [HTTPS]
  - ← `cliMcp` Stdio MCP server — knowledge_search tool [HTTPS]
  - ← `cliAdminContent` Admin commands for content and observability — Memory, memory domains and digests [HTTPS]
  - ← `spaAdminStore` Admin pages for the store and marketplaces — Studio domains, authoring suggestions and digests [HTTPS]
  - ← `spaImprovement` Improvement page — Proposals, decisions, retargeting, checks, items, item usage, memory domains and open knowledge questions [HTTPS]

##### Company decisions API — `apiDecisions`

*Component · FastAPI*

/api/decisions: the decision log of binding company decisions. Recording, confirming, superseding and retiring need a person credential and decision rights (a decision_domain grant); a decision recorded for someone else stays pending until they confirm it. Reads follow corporate memory's domain audience. GET /api/decisions/bundle serves the active decisions within a token budget (full entries, then an index) for agent rules files, and the delivery and retrieval of each decision is counted in company_decision_usage. /api/decision-requests asks for a decision: a person's request is routed to the decision owners of its domain (admins when it has none), an agent's is a draft only its person sees until they confirm it, a repeat of an open question adds a vote, and deciding records or links a decision and marks the matching open knowledge question decided. A decision can propose retiring the memory items it contradicts, which memory review approves.

- Uses:
  - → `apiRepositories` App-state repositories — company_decisions, company_decision_usage, decision_requests, decision_request_votes, memory_open_questions, improvement_proposals, resource_grants, memory_domains, users [in-process]
  - → `apiNotify` Notifications and operator mirrors — Confirmation requests, rejections, retirements, routed and drafted decision requests and their outcomes [in-process]
  - → `wkMemoryCapture` Corporate memory capture — Deciding a memory-conflict request applies or rejects its proposal in the same transaction [in-process]
- Used by:
  - ← `apiKnowledgeSearch` Knowledge search — Active decisions in the caller's audience as binding results [in-process]
  - ← `gwWorkspace` Workspace and profile staging — Active company decisions as .claude/rules/km_decisions.md [in-process]
  - ← `wkMemoryCapture` Corporate memory capture — Opens a decision request for a contradiction whose author does not own the contradicted knowledge, and closes it when the proposal is decided in memory review [in-process]
  - ← `cliPull` Pull and distribution sync — Decisions bundle, written to .claude/rules/km_decisions.md [HTTPS]
  - ← `cliKnowledge` Knowledge, semantics and sources commands — /api/decisions, /api/decision-requests [HTTPS]

##### Collections and fact graph API — `apiCollectionsApi`

*Component · FastAPI*

Collections (upload, ingest, folder reindex), the SharePoint connect wizard and extraction observability, the Graph change-notification receiver, and the fact graph and ontology builder. Explicit pilot Collections apply revision-bound reader permissions before search and direct file delivery. Cited exhaustive list, sum and join requests recheck the whole visible snapshot before release. On a process without the worker role derived-table purge and rebuild are queued, so the api plane does not write analytics.

- Uses:
  - → `apiCollectionsIngest` Collections ingestion — Ingests uploads when the process holds the worker role [in-process]
  - → `gwFileIntake` File intake and previews — Upload type allowlists [in-process]
  - → `wkRuntime` Job runtime — Queues collections-purge, corpus-extraction, facts and, for a walked drive, sp-delta and sp-content-delta jobs; a directory change notification records a directory read request and queues sp-directory-delta; an admin membership refresh marks Membership Snapshots due now and queues the users part [job queue]
  - → `wkLlmClient` LLM extraction client — Ontology drafting [in-process]
  - → `wkFacts` Fact extraction — Ontology builder impact: documents already read and their cost estimate [in-process]
  - → `sharepoint` Microsoft SharePoint — Site and drive listing; change subscriptions; live sensitivity-label probe of one file [Microsoft Graph]
  - → `analytics` Analytics plane — Purges and rebuilds derived tables when the process holds the worker role [DuckDB]
  - → `stateDisk` Instance data disk — Uploaded collection files [File]
  - → `appState` App state — Corpora, chunks, the fact graph and ontology drafts [SQL]
  - → `apiArtifactsService` Artifacts service — Publishes a Library .html or .md file as an artifact [in-process]
  - → `wkCrawler` SharePoint crawler — Graph client, subscriptions, shard preview and the source ACL ingest gate [in-process]
  - → `extracts` Extracts tree — Deletes a purged derived table's parquet and drops its view [File]
  - → `wkOrchestrator` SyncOrchestrator — Rebuilds the collection source after a purge [in-process]
  - → `apiSharepointAccess` SharePoint read scope — Scopes file lists, previews, search, folder authorization and reindex counts to what the caller may read [in-process]
- Used by:
  - ← `sharepoint` Microsoft SharePoint — Change notifications [HTTPS]
  - ← `entra` Microsoft Entra ID — Change notifications on /groups and /users (Membership Change Tracking) [HTTPS]
  - ← `wkRuntime` Job runtime — collections-purge runs the derived-table purge [in-process]
  - ← `wkDriveSync` Scheduled document sync — Purges documents removed from their source scope [in-process]
  - ← `wkCrawler` SharePoint crawler — Upserts and purges corpus file rows and sweeps fact orphans [in-process]
  - ← `wkFacts` Fact extraction — Ships facts through the facts ingest core [in-process]
  - ← `cliKnowledge` Knowledge, semantics and sources commands — Collections and the fact graph [HTTPS]
  - ← `cliMcp` Stdio MCP server — Collections tools [HTTPS]
  - ← `cliStack` Stack, library and marketplace commands — agnes library upload creates a collection and uploads its files [HTTPS]
  - ← `cliAdminData` Admin commands for data, access and the instance — SharePoint connections and extraction runs [HTTPS]
  - ← `cliAdminContent` Admin commands for content and observability — Fact graph [HTTPS]

##### Collections ingestion — `apiCollectionsIngest`

*Component · Python*

ingest_file routes one file: tabular files become parquet published atomically under extracts/collection\_\<id>/ with an extract.duckdb, a registry row and a rebuild (a collection upload or reingest instead shares one rebuild of its collection with the files queued alongside, and the file stays processing until it); prose becomes structure-aware chunks; bundles become child files; app/corpus_ingest.py creates a single-file collection from an upload. Blobs are stored content-addressed by sha256; a per-collection lease on the coordination backend serializes tabular ingests, which proceed unserialized when coordination is down.

- Uses:
  - → `wkConvert` Document conversion — Text extraction [in-process]
  - → `xlsxParser` Excel ingest parser — Reads large Excel sheets and returns typed parquet before replacing a table [subprocess, stdio, files]
  - → `wkOrchestrator` SyncOrchestrator — Rebuilds the collection's source after a tabular ingest [in-process]
  - → `extracts` Extracts tree — collection parquet and extract.duckdb [File]
  - → `stateDisk` Instance data disk — Content-addressed corpus files [File]
  - → `coordination` Coordination backend — Per-collection ingest lease [in-process or Redis]
  - → `appState` App state — corpus_files, corpus_chunks and the derived table's registry row [SQL]
- Used by:
  - ← `apiCollectionsApi` Collections and fact graph API — Ingests uploads when the process holds the worker role [in-process]
  - ← `gwChatApi` Chat API — Saves a session file or chat upload to the Library [in-process]
  - ← `wkDocumentSources` Document source synchronization — Indexes prepared document projections [in-process]
  - ← `wkRuntime` Job runtime — collections-purge re-ingests the file [in-process]
  - ← `wkRuntime` Job runtime — collections-rebuild rebuilds a collection once for the table files waiting on it [in-process]
  - ← `wkDriveSync` Scheduled document sync — Ingests prepared documents with original source links [in-process]
  - ← `wkCrawler` SharePoint crawler — Ingests the converted document [in-process]

##### Knowledge search — `apiKnowledgeSearch`

*Component · Python, Postgres FTS*

Hybrid retrieval over the caller's granted Collection chunks (lexical overlap plus optional local embeddings), unified fan-out across chunks, memory items, table cards, metrics and glossary, DuckDB full-text index maintenance, and Past Conversation Search: /api/me/conversations/search and the past_conversations_search tool rank the asking person's own plain web chat turns by BM25 over Postgres full-text matches, refused unless only that person reads the answer (their own plain web chat or token; view-as, shared, Slack, channel, scheduled and agent conversations and agent or connector credentials are refused). RBAC is the caller's job; an empty grant set returns nothing, never everything.

- Uses:
  - → `apiRepositories` App-state repositories — Candidate chunks, memory items, metrics, glossary and the asking person's past chat turns [in-process]
  - → `apiDecisions` Company decisions API — Active decisions in the caller's audience as binding results [in-process]
  - → `appState` App state — BM25 indexes on the DuckDB backend [DuckDB]
  - → `apiSharepointAccess` SharePoint read scope — Scopes chunk search and digest reads [in-process]
- Used by:
  - ← `apiRepositories` App-state repositories — BM25 indexes on the DuckDB backend [in-process]
  - ← `apiKnowledgeApi` Corporate memory and knowledge API — Fans one query over collections, knowledge and tables [in-process]
  - ← `apiWorkflows` Workflows API — Searches one pinned collection as the workflow owner for agnes.search_collection, under the owner's read scope [in-process]
  - ← `cliQuery` Query, catalog and snapshots — Reuses the server's retrieval scoring [in-process]

##### SharePoint read scope — `apiSharepointAccess`

*Component · Python*

The one place that decides which corpus files, chunks, claims and aliases a caller may read, and the one reader of the sharepoint.read_model switch. A ReadScope built from the authenticated request turns the collection grants, audience tiers and the read model into SQL that every read path applies before any cap, count or rank; in document mode a SharePoint-origin file is readable when its verified ACL Binding points at an ACL Set the reader is granted on, through their fresh Membership Snapshot, on a library whose last completed permission walk is within the staleness limit, and a collection with no readable document disappears for that reader; the readable ACL Sets are computed once per reader and cached for at most a minute, cleared through a coordination channel when a walk or a membership refresh commits. An admin whose request carries a full-access credential bypasses the check. Also holds the origin classification that marks which corpus files came from SharePoint (a light-lane job, whose completion gates the switch), and the dependency store that records which files a digest, memory revision or agent note was built from, so derived copies are readable only when their sources are.

- Uses:
  - → `appState` App state — corpus_files origin, content dependencies and the read model's inputs [SQL]
  - → `apiConfig` Runtime configuration, switches and secrets — Reads sharepoint.read_model on every call [in-process]
  - → `apiPatResolver` Caller resolution — Takes the human caller and the admin bypass from the authenticated request [in-process]
  - → `coordination` Coordination backend — Clears every replica's readable-ACL-Set cache on sp-readability-invalidate [in-process or Redis]
- Used by:
  - ← `apiSourceConnections` Source connections — Releases a removed SharePoint connection's collections and drops its access and crawl state [in-process]
  - ← `apiCollectionsApi` Collections and fact graph API — Scopes file lists, previews, search, folder authorization and reindex counts to what the caller may read [in-process]
  - ← `apiKnowledgeSearch` Knowledge search — Scopes chunk search and digest reads [in-process]
  - ← `apiKnowledgeApi` Corporate memory and knowledge API — Gates memory and digest delivery on their sources [in-process]
  - ← `apiLibraryModels` Library read models — Scopes Library counts [in-process]
  - ← `apiWeb` Web pages — Scopes page reads of files and the graph [in-process]
  - ← `apiMcp` MCP server — Scopes the graph tools [in-process]
  - ← `gwChatManager` ChatManager — Scopes chat document links and agent ingredients to the user [in-process]
  - ← `wkRuntime` Job runtime — Marks SharePoint-origin files and rechecks folder reindex caller access [in-process]
  - ← `wkCrawler` SharePoint crawler — Authorizes folder ACL roots and filters per-caller reindex outcomes [in-process]

##### Personal Knowledge Repository git — `apiKnowledgeRepositoryGit`

*Component · FastAPI, git*

git smart HTTP at /knowledge-repository.git over git http-backend, with the person's own token as the Basic password. The address names no user: it always resolves the caller's own repository, and agent, sandbox, connector and service-account tokens and view-as get 404. Before git sees a push it indexes the pack in a quarantine and refuses, with nothing written, anything but a fast-forward of main, a Local-Only Path, a secret file or a size over the limits. Once the repository has had a writer lease, it updates main only for the current lease token and generation, checked under a Postgres advisory lock keyed on the repository. The push holds that lock from the lease check until its metadata is recorded, and the first lease, the erase and Local-Only Path edits take the same lock on every replica.

- Uses:
  - → `apiKnowledgeRepository` Personal Knowledge Repository API — The caller's own repository row and Local-Only Paths [in-process]
  - → `stateDisk` Instance data disk — One bare repository per person under DATA_DIR/knowledge-repositories [git]
  - → `appState` App state — Writer lease check and the per-repository advisory lock held for the whole push [SQL]
- Used by:
  - ← `apiBroker` Secret broker — Sandbox repository route: the owner's clone and push, with the writer lease held for the run [in-process]

##### Shared With Me API — `apiSharedKnowledge`

*Component · FastAPI*

/api/v1/me/shared-knowledge: list, search and read the notes other people share with the caller from their Personal Knowledge Repositories, through RepositoryReader.shared. Admits only a named person or a member of a group the reader and owner both belong to, rechecked on every read; no admin branch. Inside chat only in a session claimed private to the reader. Rewrites links to notes the reader cannot see, and records every read and search hit, never the query.

- Uses:
  - → `appState` App state — knowledge_repository_files, \_chunks and \_links filtered by effective federation_scope; chat_sessions.shared_reads [SQL]
  - → `stateDisk` Instance data disk — Reads shared notes and live labels at the owner's latest commit [git]
- Used by:
  - ← `apiMcp` MCP server — shared_with_me, shared_knowledge_search and \_read, listed only for a caller with shared notes [HTTP]

##### Brain Score API — `apiBrainScore`

*Component · FastAPI*

/api/admin/brain-score: admin authoring of Brain Score sets, their questions with the Expected answer per Persona, and the Personas they run as; pricing, starting, cancelling and reading runs, comparing two runs, deciding an Answer changed and sending a diagnosis to Brain review; and the three read-only MCP tools that mirror the read routes. Behind the brain_score switch. Every route is admin-only and Postgres-only; an Expected answer, an answer and a diagnosis are shown only to admins who may view as that Persona. Starting a run queues the brain-score-run job.

- Uses:
  - → `appState` App state — Brain Score sets, questions, Expected answers, Personas, runs, attempts and their grades [SQL]
  - → `wkRuntime` Job runtime — Queues brain-score-run after the admin confirms the price [job queue]
- Used by:
  - ← `apiMcp` MCP server — brain_score_sets_list, brain_score_run_show and brain_score_compare over loopback with the caller's bearer, for admins [HTTP]

##### Personal Knowledge Repository API — `apiKnowledgeRepository`

*Component · FastAPI*

/api/me/knowledge-repository: create, status, delete and the person's Local-Only Paths (a server commit removes newly covered files from main); the Repository Writer Lease (acquire, renew, release, the owner's force release; the first lease turns push enforcement on for good); /api/admin/knowledge-repositories counts and sizes and the admin erase. The person's capture progress and backfill (/capture, /capture/backfill); the erase also erases the notes drawn from the repository. Owner search, read and links over the index; inside chat only in a session claimed private to the owner (conditions 1-7, its own origin list; a Slack DM reads non-private notes only), which also withholds that session from admin transcript routes and OTLP content export. Repository data is read only through RepositoryReader, which has owner, private-session, index-job and counts-only readers and no admin reader.

- Uses:
  - → `appState` App state — knowledge_repositories and knowledge_repository_leases rows [SQL]
  - → `stateDisk` Instance data disk — Creates and erases bare repositories; commits removals of Local-Only Paths [git]
  - → `wkKnowledgeRepositoryIndex` Personal Knowledge Repository index — Queues knowledge-repository-index after every change of HEAD, and the person's capture backfill [job queue]
- Used by:
  - ← `apiKnowledgeRepositoryGit` Personal Knowledge Repository git — The caller's own repository row and Local-Only Paths [in-process]
  - ← `apiIdentityApi` Users, groups and tokens API — Deleting a user erases their repository [in-process]
  - ← `apiMcp` MCP server — knowledge_repository_search, \_read and \_links, listed only where the caller may read their own repository [HTTP]
  - ← `gwChatManager` ChatManager — Renews the writer lease of a live sandbox every minute, frees one whose run ended, and does not respawn a crashed run that holds it [in-process]
  - ← `cliKnowledge` Knowledge, semantics and sources commands — agnes knowledge-repo: the caller's own repository, Local-Only Paths, writer lease, search, read and links [HTTPS]
  - ← `cliAdminContent` Admin commands for content and observability — Personal Knowledge Repository counts and erase [HTTPS]

#### Agents and MCP

##### Monitored indicators — `apiMonitoring`

*Component · FastAPI, Python*

Shared and personal indicator sets, followed priorities and saved contextual assessments through REST, Home, CLI and MCP. Existing and new Home pins select personal monitoring; unpinning stops it. Reuses Your numbers and the universal Inbox. Rechecks current audience, agent scope and source validity before serving stored evidence; acknowledgement, snooze and delivery state belong to each person and material finding revision.

- Uses:
  - → `apiRepoFactory` Repositories factory — Indicator sets, selections, evaluation fences and personal finding state [in-process]
  - → `apiAgentAuthority` Agent authority and runs — Current profile and audience reach [in-process]
  - → `wkMonitoring` Indicator evaluation — Admits durable manual evaluations [job queue]
  - → `apiNotify` Notifications and operator mirrors — Projects followed findings into the existing Inbox without private assessment text [in-process]
- Used by:
  - ← `apiMcp` MCP server — Monitoring tools and bounded initial priority digest with the caller's bearer [HTTP]
  - ← `cliAgents` Agents, chat and wallet commands — Indicator set management, evaluations and personal attention state [HTTPS]
  - ← `spaPersonal` Personal pages — Home's followed indicators, saved assessments and finding actions [HTTPS]

##### Conversational agent creation — `apiConversationalAgents`

*Component · FastAPI*

Creates a ready, selected-scope agent and its lasting conversation from the original owner’s verified human web turn. Reuses canonical agent validation, refuses inaccessible resources and unattended, delegated or shared calls, suppresses template sign-in and schedule presets, and deduplicates retries within the source message.

- Uses:
  - → `apiAgentsApi` Agent profiles API — Reuses canonical creation and scope validation without granting template credentials or schedules [in-process]
  - → `apiAgentAuthority` Agent authority and runs — Verifies the original human turn and live resource grants [in-process]
  - → `appState` App state — Agents, selected scope, main conversations and idempotency reservations [SQL]

##### Agent profiles API — `apiAgentsApi`

*Component · FastAPI*

/api/v1/agents CRUD, scope grants and agent-PAT issuance, admin actions on others' agents, instructions, per-agent credentials, execution profile, unattended tool approvals, outbound webhooks, schedules (an agent may only propose creating, changing, pausing, resuming or deleting one from the owner's live web chat with the agent_schedule_propose tool, after reading its schedules with the agent_schedule_list tool; the change happens once the owner presses the action button on the confirmation card or page, a browser-only step that refuses every sandbox credential, PAT and connector token and applies it in one transaction that checks the schedule's configuration revision), signed inbound triggers, voice settings, pausing and resuming an agent (owner; a stored pause stops its schedules, runs, chat turns and brokered model calls), the agent tasks an unattended run keeps per subject (the task_continue and agent_task_list tools, the final delivery of post_to_conversation, and the owner's list, cancel and retry), the agent's contact list (owner consent that the agent may share what it worked on with a person who can run it) and the ask_contact tool, which asks one contact a question, puts the task to wait and yields the run, with the addressee's answer route (human credential only, the question's stored state decides between answer, late answer and ignored), the agent panel's read model (what an owner, a recipient or an admin may see of an agent) and the remember tool, which with the owner's suggest action on a pending note stores explicit-capture memory signals and queues a direct improvement run. Management is owner-scoped and never accepts an agent PAT or a sandbox principal: creating, deleting and rescoping an agent and minting its PAT need an interactive session, while reads and some edits also accept the owner's user PAT. A memory write binds to the calling session, never the path id.

- Uses:
  - → `apiAgentAuthority` Agent authority and runs — Owner grants intersected with the declared scope; trigger verification [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — Agent credentials and encrypted trigger secrets [in-process]
  - → `gwAgentRuns` Agent runs — Queues agent runs for schedules and triggers [job queue]
  - → `appState` App state — Agents, scope, agent PATs, schedules, triggers, webhooks and memories [SQL]
  - → `wkMemoryCapture` Corporate memory capture — Stores explicit-capture memory signals from remember and a suggested note [in-process]
  - → `wkMemoryCapture` Corporate memory capture — Queues a direct-only corporate-memory-improve run [job queue]
  - → `apiProductEvents` Product events — Records product events [in-process]
  - → `apiPeople` People API — A Settings Change of an agent's parent agent, Unit, backup or led unit (leads_unit) is validated and applied there [in-process]
- Used by:
  - ← `clientApp` Client application — Signed trigger webhooks [HTTPS + HMAC]
  - ← `apiConversationalAgents` Conversational agent creation — Reuses canonical creation and scope validation without granting template credentials or schedules [in-process]
  - ← `apiChatClient` Chat browser client — Runnable agents and agent memories [HTTPS]
  - ← `cliAgents` Agents, chat and wallet commands — Agent profiles, triggers, memories and schedules [HTTPS]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — Agent inventory, token revocation and deletion [HTTPS]
  - ← `spaPersonal` Personal pages — Agent memories, schedules and the agent panel read model [HTTPS]

##### Standing instructions — `apiStandingInstructions`

*Component · Python*

A person's lasting preferences for one agent, behind the standing_instructions switch: the per-person store with revisions, limits and Undo, the REST routes under /api/v1/agents/{agent_id}/standing-instructions, the owner's pinned shares, and the one server-controlled capture path. A turn the person types themselves gets a capture context minted at admission (session, turn, agent, person, source message, ending with the turn); the agent's remember_standing_instruction tool only triggers a capture, and the server reads the person's own message with a small model that sees nothing else and stores the exact words of that message. One resolver produces the snapshot every reader uses, private instructions only for a run whose audience is that person: the gateway writes it into the sandbox rules at spawn and prefixes a change to the next turn, and a personal agent wake puts it in its system prompt. Personal artifact agent rules are copied in by legacy id and the rule routes refuse while it is on. Postgres-only.

- Uses:
  - → `wkLlmClient` LLM extraction client — Reads the person's own message with a small model to find the instruction [in-process]
  - → `appState` App state — standing_instructions and their revisions [SQL]
  - → `coordination` Coordination backend — Capture context of the executing turn [in-process or Redis]
  - → `apiLlmObservability` LLM observability and cost — One record per extraction call [in-process]
- Used by:
  - ← `gwChatManager` ChatManager — Mints the capture context at turn admission, writes the instructions into the sandbox rules at spawn, prefixes a change to the next turn and records /remember and /forget [in-process]
  - ← `wkPersonalAgent` Personal artifact agent — Reads the person's standing instructions for the wake's system prompt, copying the old rules in first [in-process]

##### Builder assistants — `apiBuilders`

*Component · FastAPI*

One LLM turn per request for the skill, data-package, MCP-source and semantic-model builders on a shared core: conversation in, config patch out. Model output is untrusted and passes each builder's own sanitizer before anything is applied, and each builder returns the patch to the page.

- Uses:
  - → `wkLlmClient` LLM extraction client — Builder turn on the configured provider [in-process]
  - → `apiStackApi` Stack and library API — Clamps proposed example questions to the package API's limits [in-process]
  - → `apiCatalog` Catalog and table metadata API — Reads a candidate table's RBAC-checked columns for the semantic-model builder [in-process]
  - → `apiProductEvents` Product events — Records product events [in-process]

##### Secret broker — `apiBroker`

*Component · FastAPI*

Ticket-gated /api/broker/\*: the model proxy with per-agent model pin, monthly and per-run budget and usage metering, plus optional per-request Copilot Model Tiers under current durable turn or agent-job authority, actual runner readiness, a committed selection audit and a bounded owner/reference fence while sending the body; in-process replay of agnes API, MCP and data-app calls under the ticket's real identity; git smart HTTP with the agent's credential; the sandbox repository route, which serves the session owner's own Personal Knowledge Repository in-process to a sandbox of an agent they own and takes the writer lease for the run. Credentials are injected server-side and never enter the sandbox; replay adds no privilege. A ticket-bound internal Copilot background route derives the parent actor, agent, turn and destination for admission or task updates. Background model bodies revalidate permanent lineage, fixed Opus policy, root and child limits and exact owner references, and attribute physical calls to the validated job. Ungoverned batch inference is refused before provider credentials or paid dispatch. Fast-conversation broker phases are recorded as bounded numeric timing only.

- Uses:
  - → `apiAgentAuthority` Agent authority and runs — Binds the restricted principal to every brokered request [in-process]
  - → `gwTurnHandoff` Turn handoff and model credentials — Reads the turn record; keyless upstream credentials [in-process]
  - → `gwAgentRuns` Agent runs — Admits or updates a same-profile background run; revalidates fixed worker policy and root/child budget authority before physical dispatch [in-process]
  - → `gwChatChannels` Chat Channels — Refuses a channel seat's ticket unless its turn still qualifies; mints the seat credential [in-process]
  - → `apiAppFactory` App factory and process roles — Replays agnes API and MCP calls in-process under a minted session token [ASGI]
  - → `apiDataApps` Hosted data apps — Data-app control-plane replay [in-process]
  - → `apiKnowledgeRepositoryGit` Personal Knowledge Repository git — Sandbox repository route: the owner's clone and push, with the writer lease held for the run [in-process]
  - → `apiLlmObservability` LLM observability and cost — One record per model call; scrubs relayed sandbox OTLP [in-process]
  - → `anthropic` Anthropic API — Forwards the prompt with the chat key, the main AI key when chat follows the main provider, or a federated token [HTTPS]
  - → `vertex` Google Vertex AI — Forwards the prompt with a Google access token [HTTPS]
  - → `llmDispatcher` LLM dispatcher — Forwards /v1/messages when a dispatcher is configured [HTTPS]
  - → `llmGateway` LLM gateway — Forwards Messages calls and token counts with the gateway's vault key when chat runs on a gateway [HTTPS]
  - → `openaiCompat` OpenAI-compatible endpoint — Forwards a Copilot session's chat completions with the named provider's vault key when the agent pins one of its models [HTTPS]
  - → `openaiApi` OpenAI API — Forwards a Copilot session's Responses calls with the named provider's vault key when the conversation runs on one of its models [HTTPS]
  - → `gitHosts` Git hosts — Git smart HTTP with the agent's git credential; mints a GitHub App installation token when the credential is an App [HTTPS]
  - → `otlpCollector` OTLP collector — Relays the engine sandbox's OTLP batches [HTTPS]
  - → `coordination` Coordination backend — Per-turn usage counters and the monthly budget cache [in-process or Redis]
  - → `appState` App state — Broker tickets, llm_calls, the model pin, token budget and fenced durable turn or agent-job routing authority [SQL]
  - → `apiAudit` Audit log — Commits model selections before routed attempts and bounded response identifiers and public-text digests afterward [in-process]
- Used by:
  - ← `computer` Computer — Every model call, ticket-gated [HTTP]
  - ← `sandbox` Chat sandbox — Every model call, ticket-gated [HTTP]
  - ← `gwAgentSessions` Agent sessions API — Flushes the broker usage ledger before reporting an agent's monthly usage [in-process]
  - ← `gwChatManager` ChatManager — Checks the token budget [in-process]
  - ← `gwProvider` Sandbox providers — Mints the engine session token; consumes the broker's run-budget refusal [in-process]
  - ← `wkMemoryChecks` Corporate memory checks — Check turns, drafting and grading are labelled memory_check_run, memory_check_draft and memory_check_grade so their cost lands in the ledger [in-process]

##### Agent authority and runs — `apiAgentAuthority`

*Component · Python*

An agent's effective authority per resource type from its agent_scope rows, each narrowed to its granter's current access unless an admin third party granted it, with data packages expanded live; the agent run vocabulary; the inbound trigger core (signature schemes with replay windows, filters and a sandboxed prompt template); and the agent credential vocabulary. Fail-closed, and only through the repository factory.

- Uses:
  - → `apiMcpSources` MCP sources — MCP passthrough and tool policy for agent sessions [in-process]
  - → `apiWalletAccess` Paid access adapters — Classifies wallet-access MCP sources [in-process]
  - → `appState` App state — agent_scope, data packages, collections, grants, agent_runs and credentials [SQL]
  - → `apiAccess` Access gates — Each granter's current grants and admin status [in-process]
- Used by:
  - ← `apiPatResolver` Caller resolution — Builds the AgentPrincipal intersection per request [in-process]
  - ← `apiConversationalAgents` Conversational agent creation — Verifies the original human turn and live resource grants [in-process]
  - ← `apiAgentsApi` Agent profiles API — Owner grants intersected with the declared scope; trigger verification [in-process]
  - ← `apiBroker` Secret broker — Binds the restricted principal to every brokered request [in-process]
  - ← `apiMonitoring` Monitored indicators — Current profile and audience reach [in-process]
  - ← `apiMarketplaceServer` Aggregated marketplace server — Narrows an agent caller to its scope [in-process]
  - ← `gwChatChannels` Chat Channels — The channel agent's own resolved authority [in-process]
  - ← `wkMonitoring` Indicator evaluation — Selected profile and current audience intersection [in-process]

##### MCP server — `apiMcp`

*Component · Python, MCP*

Agnes's MCP servers, SSE with a PAT at /api/mcp and Streamable HTTP with OAuth 2.1 at /api/mcp/http, sharing one foundation-tool registry, plus the per-table constrained SELECT. Foundation tools call back into REST over loopback with the caller's own Authorization header, so every RBAC decision is the REST one; the tool set is defined once and parity-tested. Compatible Streamable HTTP clients discover and read approved skill versions from the caller’s stack. A generated CLI bootstrap comes from that registry, while scoped live discovery supplies further concrete tools.

- Uses:
  - → `edgeIdentityProxy` Identity-aware edge proxy — Fetches the public signing keys [HTTPS (JWKS)]
  - → `apiMonitoring` Monitored indicators — Monitoring tools and bounded initial priority digest with the caller's bearer [HTTP]
  - → `apiAppFactory` App factory and process roles — Foundation tools call the REST API over loopback with the caller's bearer [HTTP]
  - → `apiAuthProviders` Sign-in providers — OAuth 2.1 access tokens [in-process]
  - → `apiPatResolver` Caller resolution — PAT authentication [in-process]
  - → `apiMarketplaceServer` Aggregated marketplace server — Resolves the caller's stack and reads approved skill packages [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — Checks external skill version approval on every catalog and file request [in-process]
  - → `analytics` Analytics plane — Constrained SELECT for /api/mcp/query-table [DuckDB]
  - → `apiPolicies` Table access policies — Substitutes the table's access policy in the per-table SELECT [in-process]
  - → `apiProductEvents` Product events — Records product events [in-process]
  - → `apiArtifactKnowledgeSpaces` Artifact knowledge spaces — Page, Space and agent content grant tools using the caller's bearer [HTTP]
  - → `apiDataAppViews` Agent access to data apps — data_app_agent_info, data_app_views_list, data_app_view_read and data_app_action_call over loopback [HTTP]
  - → `apiSharepointAccess` SharePoint read scope — Scopes the graph tools [in-process]
  - → `apiKnowledgeRepository` Personal Knowledge Repository API — knowledge_repository_search, \_read and \_links, listed only where the caller may read their own repository [HTTP]
  - → `apiSharedKnowledge` Shared With Me API — shared_with_me, shared_knowledge_search and \_read, listed only for a caller with shared notes [HTTP]
  - → `apiDirectory` Directory API — directory_person and directory_unit, listed only while the directory switch is on [HTTP]
  - → `apiPeople` People API — directory_search, directory_units, directory_groups, directory_group, directory_reporting_lines, directory_job_description, \_set and directory_correction_report while the people switch is on; record_help, help_records_list, help_record_decide, find_capability, capabilities_list, capability_declare and capability_confirm while the capabilities switch is on [HTTP]
  - → `apiBrainScore` Brain Score API — brain_score_sets_list, brain_score_run_show and brain_score_compare over loopback with the caller's bearer, for admins [HTTP]
- Used by:
  - ← `mcpClients` MCP client — MCP tools [Streamable HTTP + OAuth 2.1]
  - ← `edgeIdentityProxy` Identity-aware edge proxy — MCP calls with a signed identity assertion [Streamable HTTP + RS256 JWT]
  - ← `apiMcpSources` MCP sources — Registers passthrough tools [in-process]
  - ← `gwToolRuntime` Tools runtime — Calls the agent's Agnes MCP tools with the run session's credential [HTTP]

##### MCP sources — `apiMcpSources`

*Component · FastAPI, MCP*

Registration, introspection and grants of upstream MCP servers, member access, per-user secrets and outbound OAuth connect, the policy engine (grant, mutating, PII-redaction and rate-limit gates), passthrough forwarding and passthrough tools on both MCP servers; also the curated catalog of known servers and per-source reachability. A source URL is held to the MCP source URL policy (link-local, metadata, reserved and cleartext-public addresses refused, private ones allowed) at save time and, unless switched off, before each forward; mutating tools need an allow_mutating grant.

- Uses:
  - → `apiMcpConnector` Universal MCP connector — Introspects and calls upstream tools [in-process]
  - → `coordination` Coordination backend — Consumes a one-time Slack posting permit for the approved chat call [in-process or Redis]
  - → `apiMcp` MCP server — Registers passthrough tools [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — Per-user source secrets and OAuth tokens [in-process]
  - → `appState` App state — mcp_sources, tool_registry, tool grants and source status [SQL]
  - → `apiArtifactsPreparedNumbers` Prepared numbers — Switches prepared numbers off when the person disconnects a source [in-process]
- Used by:
  - ← `apiCatalog` Catalog and table metadata API — Certify and the daily certified query check fetch a query's MCP inputs as its owner through the reader-only passthrough service and the fetch engine [in-process]
  - ← `apiAgentAuthority` Agent authority and runs — MCP passthrough and tool policy for agent sessions [in-process]
  - ← `apiWorkflows` Workflows API — Reads whether a connection is enabled, granted and connected, and probes it before activation [in-process]
  - ← `apiArtifactsLiveData` Artifacts live data — Runs viewer-mode MCP tool fetches and the MCP inputs of certified query entries as the reader through the reader-only passthrough service [in-process]
  - ← `cliMcp` Stdio MCP server — Passthrough tools and the caller's own source credentials [HTTPS]
  - ← `cliAdminData` Admin commands for data, access and the instance — MCP sources and tool grants [HTTPS]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — MCP sources and tool grants [HTTPS]
  - ← `spaCatalog` Catalog, connections and docs pages — MCP sources and passthrough [HTTPS]

##### Universal MCP connector — `apiMcpConnector`

*Component · Python, MCP*

Agnes as an MCP client to registered upstream servers over pooled stdio subprocesses, streamable HTTP or SSE, with an outbound OAuth client. Materialize-mode tools write extract.duckdb and parquet; live tools are passed through. Upstream output-schema validation stays off the event loop.

- Uses:
  - → `externalMcpServers` Upstream MCP servers — Lists and calls tools [MCP over stdio, HTTP or SSE]
  - → `externalMcpServers` Upstream MCP servers — Authorization-server discovery, token exchange and refresh [OAuth 2.1]
  - → `apiEgressSafety` Egress allowlists and outbound safety — SSRF-safe client for OAuth discovery, registration and token exchange [in-process]
  - → `extracts` Extracts tree — Materialized tool results as extract.duckdb and parquet [File]
  - → `appState` App state — mcp_sources, tool_registry and per-user OAuth tokens [SQL]
  - → `keboola` Keboola — Runs keboola-mcp-server with the connection's token in its environment [MCP stdio]
  - → `packageIndex` Python package index — uv fetches the pinned keboola-mcp-server on first use [HTTPS]
- Used by:
  - ← `apiSourceConnections` Source connections — Introspects a derived MCP source's tools; PKCE for per-user source OAuth [in-process]
  - ← `apiMcpSources` MCP sources — Introspects and calls upstream tools [in-process]
  - ← `apiWorkflows` Workflows API — Sends workflow call actions (Linear, Slack) through the connected MCP source with the credential subject the authority check names [in-process]

#### Artifacts

##### Artifact knowledge spaces — `apiArtifactKnowledgeSpaces`

*Component · FastAPI, Python*

Versioned HTML or Markdown Pages inherit their parent artifact's permissions; directed Space membership connects independently permissioned artifacts without granting access. Human owners may explicitly delegate content editing to agents that retain ordinary read access, without delegating sharing or settings. Markdown pages are outlined into sections and one section can be replaced as a new full revision, and a page's inline base64 media can be converted into assets as one new revision. Page publication uses the artifact service's author and blob protocol; membership and lifecycle writes reauthorize under parent locks. Postgres-only, behind artifact_knowledge_spaces, with no live embeds. The nested Space reader rollout adds revision-checked curation, flat groups and layout, and one bounded index projection shared by effective agent reads and reader-host rendering under their respective access policies. A separate default-off Collection map projection shares occurrence-based hierarchy snapshots across REST, CLI, MCP and reader navigation; direct member titles are discoverable to the collection audience, while locked branches reveal no descendants or contents. Editors upload immutable assets (images, video, audio, files) stored once per artifact by SHA-256 under generation-fenced object keys, with a quota reserved before the upload and a grace period before an unused asset is deleted.

- Uses:
  - → `apiArtifactsService` Artifacts service — Builds and publishes page versions through the shared author and blob protocol [in-process]
  - → `apiAccess` Access gates — Current parent permissions, independent member access and human-owner delegation checks [in-process]
  - → `apiRepositories` App-state repositories — Pages, immutable revisions, Space membership, agent content editing grants and asset rows [in-process]
  - → `apiArtifactsBlobStore` Artifacts blob store — Reads additional page content; stores, range-reads and deletes content-addressed assets [in-process]
- Used by:
  - ← `apiArtifacts` Artifacts API — Composes readable pages and Space memberships into the knowledge bundle [in-process]
  - ← `apiArtifactsService` Artifacts service — Checks explicit content editing grants and publishes additional page versions [in-process]
  - ← `apiMcp` MCP server — Page, Space and agent content grant tools using the caller's bearer [HTTP]
  - ← `apiArtifactsReader` Artifacts reader host — Reads current curation and bounded hierarchy snapshots using reader-host authority; locked member metadata never grants body or descendant access [in-process]
  - ← `cliPublish` Publishing commands — Pages, Space membership and explicit owner-managed agent content editing grants [HTTPS]
  - ← `spaArtifacts` Artifacts pages — Page reading, editing and history, plus independently shared Space membership [HTTPS]

##### Render service — `apiRender`

*Component · FastAPI, Python*

/api/render-jobs and the artifact_render MCP tool, behind artifact_content_and_design_separation: queues a render of a URL or one artifact version at up to three viewports in Postgres (render_jobs, render_evidence), claims queued jobs under an advisory lock up to render.max_concurrent and runs each on a thread through the apps-runner (a busy runner puts the job back in the queue), then stores per-viewport findings and PNG screenshots bound to the target, version hash, viewport and config. A URL follows the instance's sandbox egress policy and carries no credentials; an artifact version opens through single-use render grants that the reader host checks again against the caller's current access, for an agent or shared session its re-resolved authority intersected with its queued-time scope. The opened page gets a read-only live-data token bound to the running job and the caller's authority (an agent never reads viewer-mode rows); the browser waits within the job deadline for the page's Agnes.settled() signal and the job reports live_data per viewport, counting data that did not load as a finding. With trace, the browser also lists the page's visible numbers bound to live data just before the screenshot; the job keeps only that list, and every read of the job resolves each number's raw value again under the reader's current access. Results are readable by the same caller only and deleted after render.retention_minutes. Also the preview service, behind artifact_static_previews and render.previews.enabled: a Postgres queue (artifact_previews) of head versions without an author or version picture, filled after each live publish and by render-sweep, worked one row at a time under an expiring lease by one thread per process, which skips viewer data, MCP fetches, passwords and trashed artifacts, opens the version with an identity-less single-use preview grant, keeps only a loaded, non-blank screenshot, stores it as a 1200x630 JPEG and records it as cover source rendered after re-checking every condition in one transaction. Also app screenshots, behind data_app_screenshots: a Postgres queue (data_app_screenshots) filled after a succeeded prod deployment and by render-sweep, worked by its own thread under the same one-browser-job rule, which opens the app's own subdomain with a job-bound grant cookie as a neutral viewer and stores the picture in the artifacts object store under data-app-screenshots/ after re-checking eligibility and data authority in one transaction. Postgres-only.

- Uses:
  - → `appsRunner` apps-runner — Builds the render image and runs one render job [HTTP]
  - → `appState` App state — Render jobs, findings and screenshots [SQL]
  - → `coordination` Coordination backend — Stores single-use render grants [in-process or Redis]
  - → `apiArtifactsLiveData` Artifacts live data — Reads each traced number's stored result again under the caller's current access whenever a render job with a trace is read [in-process]
  - → `appsRunner` apps-runner — Takes one artifact preview screenshot at a time and asks for a recycle after a problem [HTTP]
  - → `appsRunner` apps-runner — Takes one app screenshot at a time with a job-bound grant cookie and a ready marker [HTTP]
  - → `objectStore` Object store — Stores and deletes app screenshots under data-app-screenshots/ in the artifacts object store [S3]
- Used by:
  - ← `apiArtifactsReader` Artifacts reader host — Redeems a render grant and holds a render-bound asset token only while the job runs [in-process]
  - ← `apiArtifactsReader` Artifacts reader host — Redeems an identity-less preview grant; preview-bound data and asset tokens hold only while the preview lease does [in-process]
  - ← `apiArtifactsService` Artifacts service — Queues a preview after a live publish or head pin, and cancels previews and deletes Agnes screenshots when a password, viewer data or purge is saved [in-process]
  - ← `apiDataApps` Hosted data apps — Queues an app screenshot after a succeeded deployment, checks the job-bound screenshot grant on the app's subdomain, and reads the stored picture for cover_url [in-process]

##### Artifacts API — `apiArtifacts`

*Component · FastAPI*

Main-origin /api/artifacts: publish and versions, sharing, comments, decisions, watches, access requests, ownership offers that take effect only when the offered person accepts, administration (usage, the instance-wide overview from bounded Postgres aggregates cached 60 s per section and window, turning off one public link through the artifact service with the owner notified, requeueing at most 500 failed previews of current versions, transfer, GC trigger, store credentials, usage telemetry), whole-artifact ZIP export built from one database snapshot and verified before it is sent, whole-artifact ZIP import that a background job replays behind a visibility barrier until it completes, design systems and content systems, the web editor's private working copies of an artifact's home page or one of its pages, and the draft pages of a new document published together with it (revision-checked autosave, retry-safe publish through the artifact service, an assistant that proposes a rewrite of selected text under a per-person daily spend reservation), each person's private Recently opened history (behind artifact_recently_opened: recorded from the artifact page and the reader host only for an interactive browser sign-in, readable only by that person and their own personal artifact agent, bounded by a server retention a person can shorten), the Reader, Commenter and Editor role model, Nearby artifacts behind better_search: the artifacts, Pages or sections closest to a source, found from the stored section index with no model call, under the caller's read access, and Content review behind the same switch: clean-up signals for every artifact the caller may read and a bulk move to the trash authorized per artifact, and Sheets behind artifact_sheets (creation empty or from xlsx, and the one shared Sheet draft per Sheet with revision-checked, retry-safe writes, change polling for the browser editor, import, reset, rebase and retry-safe publication through the artifact service). Also the admin connection of Confluence for a knowledge import behind the confluence_import switch: a state-and-nonce-bound OAuth 3LO flow or an API token fallback, only for the one allowed site, tokens encrypted at rest, a write-only vault client secret, and a close that wipes the credentials and works with the switch off; it also starts the verification of an imported Space and serves its evidence. Postgres-only. Data settings change only through ArtifactsService.set_data_settings or the same gate in ArtifactsService.create, and a version's author is the publishing account.

- Uses:
  - → `wkLlmClient` LLM extraction client — Editor assistant turn on the configured provider [in-process]
  - → `apiArtifactsService` Artifacts service — Publishes, versions, comments, decisions, watches and settings; creates a Sheet and publishes its draft with the rendered page and workbook [in-process]
  - → `apiArtifactKnowledgeSpaces` Artifact knowledge spaces — Composes readable pages and Space memberships into the knowledge bundle [in-process]
  - → `wkArtifactsJobs` Artifacts maintenance jobs — Queues an admin-triggered GC [job queue]
  - → `otlpCollector` OTLP collector — Usage telemetry test send [HTTPS]
  - → `apiSearchModelClient` Search model client — Embeds a search query and re-ranks the best artifacts the caller may read [in-process]
  - → `apiSheetEngine` Sheet engine — Creates, imports, edits, reads and renders Sheet workbooks in a limited child process per operation [subprocess]
  - → `appState` App state — Artifacts tables, and the editor assistant's per-day spend reservations [SQL]
  - → `apiArtifactsBlobStore` Artifacts blob store — Uploads design-system bundle versions; probes the store; reads the evidence of an import verification [in-process]
  - → `confluence` Atlassian Confluence — OAuth consent and token exchange, accessible resources and identity, or an API token read, for the one allowed site [HTTPS]
  - → `apiArtifactsLiveData` Artifacts live data — Reads data manifests and snapshots; queues a shared refresh; summarises a version's freshness for the viewer, and per query with timing for agents; computes an agent's read or filtered run of a per-reader report through the compute core [in-process]
  - → `apiArtifactsReader` Artifacts reader host — Lists who is reading an artifact page from the live-cursor rooms and applies a reader's Show/Hide choice to their open sockets [in-process]
  - → `wkArtifactsJobs` Artifacts maintenance jobs — Suggests a summary on request, sends the telemetry test batch, reads and resets review state [in-process]
  - → `coordination` Coordination backend — One-time reader embed and editor preview codes and per-user rate windows [in-process or Redis]
  - → `apiAccess` Access gates — Owner and admin checks under the Reader, Commenter and Editor role model [in-process]
  - → `apiArtifactsPreparedNumbers` Prepared numbers — The person's consent from the artifact viewer and their list of reports kept ready [in-process]
- Used by:
  - ← `apiArtifactsReader` Artifacts reader host — Similar sections: Nearby at section level under the reader's list filters [in-process]
  - ← `apiWeb` Web pages — Artifact attention conditions for the admin dashboard Needs fixing signals [in-process]
  - ← `apiChatClient` Chat browser client — Artifact picker and comment folds [HTTPS]
  - ← `gwChatApi` Chat API — Saves a session file as an artifact [in-process]
  - ← `gwArtifactChat` Ask Agnes in artifacts — Previews comment and publish payloads [in-process]
  - ← `gwArtifactChat` Ask Agnes in artifacts — Checks the reader's role on the artifact [in-process]
  - ← `cliPublish` Publishing commands — Artifacts, design systems and content systems [HTTPS]
  - ← `cliAdminContent` Admin commands for content and observability — Artifacts administration [HTTPS]
  - ← `spaWorkflows` Workflow pages — Searches people to name as deputy or new owner [HTTPS]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — Artifacts overview, turning off a public link, retrying failed previews [HTTPS]
  - ← `spaArtifacts` Artifacts pages — Artifacts, design systems and content systems [HTTPS]
  - ← `spaPersonal` Personal pages — Personal artifact agent status, settings, digests and missed-change reports [HTTPS]

##### Workflows API — `apiWorkflows`

*Component · FastAPI*

/api/workflows: the declarative workflow language (JSON Schema, bounded expressions, agent, call, human, nested-workflow and dedupe steps joined by do, switch, fork and for), its pure validator, a BPMN 2.0 importer that turns an uploaded file into a draft and a mapping report without saving, the action contract registry (reviewed outside actions with destination fields, retry class and a schema fingerprint, checked for drift) and the workflow artifact kind: a validated definition and its digest are stored in the same transaction as the Artifact version through ArtifactsService, so saving a version never activates it. Owns the data model for activations, authority epochs, consents, deputies, runs, invocations, approvals, human tasks, receipts, budget reservations and cross-run event keys. A person's decision on a workflow approval or human task may carry an Idempotency-Key kept on the decided row, so a resend replays the recorded decision and a different answer under the same key is refused. An armed workflow also takes signed webhook deliveries from an outside system and starts a live run per accepted delivery, with its own rate limit, open-run cap and 30-day dedupe. It also holds the agnes.query and agnes.search_collection read actions, whose results reach an agent step as input, and the web.fetch read action, which reads public https pages from the domains a workflow binds and hands their text to an agent step as input. Behind the agent_workflows switch; Postgres-only.

- Uses:
  - → `apiArtifactsService` Artifacts service — Creates the workflow Artifact and its versions; the version row is written in the publish transaction [in-process]
  - → `appState` App state — Workflow definitions, activations, runs, approvals and receipts [SQL]
  - → `apiAccess` Access gates — Artifact level checks: Reader to show, Editor to save a version [in-process]
  - → `apiNotify` Notifications and operator mirrors — Tells owners, deputies and new owners about consents, deputy actions and handovers [in-process]
  - → `apiMcpSources` MCP sources — Reads whether a connection is enabled, granted and connected, and probes it before activation [in-process]
  - → `smtpRelay` SMTP relay — Sends the email of an approved email.send step in the named sender's name [SMTP]
  - → `replyMailbox` Reply mailbox — Reads the direct replies to a sent workflow email, read-only (EXAMINE, BODY.PEEK) [IMAP]
  - → `apiMcpConnector` Universal MCP connector — Sends workflow call actions (Linear, Slack) through the connected MCP source with the credential subject the authority check names [in-process]
  - → `apiQuery` Query API — Runs a workflow's fixed agnes.query statement as the workflow owner through the same catalog query path as POST /api/query, after comparing the tables it reads with the identities pinned at activation [in-process]
  - → `apiVoice` Voice calls — Places an approved phone.call through the voice service and observes, cancels and settles it until its result is published [in-process]
  - → `publicWeb` Public web sites — Reads the pages of a workflow's web.fetch step from its bound domains, over https port 443 only, through the SSRF-guarded client without credentials or cookies [HTTPS]
  - → `apiDataApps` Hosted data apps — Starts the one granted service app job of an app.run_job step with its step key link in the same transaction, observes, stops and recovers it through that link [in-process]
  - → `apiKnowledgeSearch` Knowledge search — Searches one pinned collection as the workflow owner for agnes.search_collection, under the owner's read scope [in-process]
- Used by:
  - ← `clientApp` Client application — Signed webhook deliveries that start a live workflow run [HTTPS + HMAC]
  - ← `jira` Atlassian Jira — Signed issue-created webhooks that start a live workflow run [HTTPS + HMAC]
  - ← `apiArtifactsService` Artifacts service — Pauses a trashed workflow and refuses to delete or purge what an activation pins [in-process]
  - ← `gwChatApi` Chat API — Checks the workflow designer chat's workflow and the person's Editor level when a session is created, resumed or continued [in-process]
  - ← `wkWorkflowWatcher` Workflow watcher — Validates and saves an inert draft version through the normal update path [in-process]
  - ← `spaWorkflows` Workflow pages — Workflows, their versions, readiness, activation, consents, deputies and handover [HTTPS]

##### Artifacts reader host — `apiArtifactsReader`

*Component · FastAPI*

The artifacts.host side, reached only through ArtifactsHostMiddleware: renders /p/{share_id} (and the web editor's /w/{id}/preview of one saved revision, behind a single-use code) under a sandboxed CSP with reader comments, live data and refresh, diffs, exports and design-system assets, plus reader authorization, chrome pages and the reader runtime. Author content may reach no network but its own reader host (with the embeds switch on, a page without live data or form responses may also frame two Google Sheets and Docs paths), and reader authorization never reads the main-origin cookie. With the embeds switch on, a marked YouTube, Vimeo, Loom or Figma link plays outside the sandbox through GET /\_embed/play, a public, credential-free wrapper of one validated provider player that holds no author content. With Access analytics on, a public-link load also carries the engagement script, whose purpose-only token lets the document report the time and scroll of that one load to POST /p/{share_id}/engagement. With the live cursors switch on, a signed-in reader's document carries a presence script whose purpose-only token buys a signed one-shot ticket for a WebSocket room per document version; rooms live in the memory of one process (the gateway in a role-split deployment), and access and the reader's choice are re-read every 20 seconds. Only the trusted choice page, outside the sandbox, or the artifact viewer on the main origin, under the person's own browser session, can make a reader visible. With better_search on, a signed-in reader with a grant gets a purpose-only similar-sections token in the reader menu, which lets the document ask POST /p/{share_id}/similar for sections of other artifacts similar to the section holding a selected passage, found from the stored section index with no model call, for the current version only and under that reader's read access. Collection indexes use current independently authorized members; contextual links preserve a bounded, independently authorized breadcrumb trail in an optional header. Independently versioned HTML or Markdown Pages share artifact access and have their own reader routes, without inheriting parent live-data capabilities. A reader-toggleable sidebar consumes bounded navigation metadata that is intentionally visible to authored scripts, while document bodies, live results and credentials remain outside the snapshot and retain independent gates. A separate first-party React map uses the shared diagram renderer and authorized branch continuations, without the main management shell. Stored assets are delivered through short-lived signed addresses bound to one revision and re-authorized on every request, with single byte-range support. /.well-known/apple-app-site-association names the iPhone app from the push settings, so a phone opens /p/ document links in it. A Sheet version's xlsx workbook downloads through /p/{share_id}/sheet.xlsx under the same checks as the raw download. With the artifact guests switch on, a person invited by email to one artifact signs in on chrome pages outside the sandbox with an emailed one-time code or link and gets a separate host-only guest session that never becomes a member identity and is re-checked against the invitation, the guest switches and the artifact on every request. On an artifact with form responses on, the guest chrome keeps what a guest Commenter or member types into the document's form in the browser and, under the reader's own session, in Postgres per version, page and reader, merged per field under a row lock, readable only by that reader and deleted on revocation, deactivation, purge or after a retention period. Each answer the guest chrome sends carries a random ref; the thread and a receipt keyed by reader and ref are written in one transaction, so a retried answer is saved once, an answer for a version that is no longer live is refused, and a field counts as sent when its kept value hashes to the value the reader's latest receipt saved for it.

- Uses:
  - → `apiRender` Render service — Redeems a render grant and holds a render-bound asset token only while the job runs [in-process]
  - → `apiRender` Render service — Redeems an identity-less preview grant; preview-bound data and asset tokens hold only while the preview lease does [in-process]
  - → `apiArtifactsService` Artifacts service — Audience, secrets and the design kit; renders a working-copy preview with the one Markdown render function that publishing uses, including the pinned design system's colours and bundled fonts [in-process]
  - → `apiArtifactsLiveData` Artifacts live data — Serves live data, queues a refresh and streams a per-reader open in one request [in-process]
  - → `apiArtifacts` Artifacts API — Similar sections: Nearby at section level under the reader's list filters [in-process]
  - → `apiArtifactKnowledgeSpaces` Artifact knowledge spaces — Reads current curation and bounded hierarchy snapshots using reader-host authority; locked member metadata never grants body or descendant access [in-process]
  - → `apiPatResolver` Caller resolution — Resolves the PAT a CLI or agent reader presents; checks PAT expiry and session revocation [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — push.apns team id and topic for the app association file [in-process]
  - → `objectStore` Object store — Streams head documents and, by byte range, stored assets [S3]
  - → `coordination` Coordination backend — Reader-session end markers, view-as epochs and the spending of embed, preview and live-cursor ticket codes [in-process or Redis]
  - → `appState` App state — Artifacts, comments, shares, reader sessions, the asset references of each revision, a public-link reader's visit reports, a reader's live-cursor choice, guest invitations and sign-in challenges, a reader's unsent form answers and the receipts of the answers they sent, and the guest sign-in key in the vault [SQL]
  - → `smtpRelay` SMTP relay — Guest sign-in codes and links [SMTP]
  - → `apiProductEvents` Product events — Records product events [in-process]
  - → `apiArtifactsPreparedNumbers` Prepared numbers — Hands the reader their prepared numbers, switches them off, renders the trusted consent page and keeps the result of a completed refresh [in-process]
- Used by:
  - ← `apiArtifacts` Artifacts API — Lists who is reading an artifact page from the live-cursor rooms and applies a reader's Show/Hide choice to their open sockets [in-process]
  - ← `appleAssociatedDomains` Apple associated domains CDN — Fetches the app association file, no sign-in [HTTPS]
  - ← `apiWeb` Web pages — Link-preview tags and the anonymous-read rule for a readable link [in-process]

##### Artifacts service — `apiArtifactsService`

*Component · Python*

ArtifactsService, the single place artifact state changes (publish and build, versions, diff, Markdown export, comment anchors, decisions, links, reader-host secrets, read access for Ask Agnes, and the link words of the readable link: issued with the first live head, replaced on rotation in the same transaction as the share id, reserved for good in artifact_link_words) for the REST API, the reader host, the CLI and the MCP tools; plus design-system bundle validation and atomic HTML or Markdown Page publication with an agent-readable companion; and, behind artifact_content_and_design_separation, artifact edits of an HTML home page: edit operations (today replace_text) applied to any live version and published as the new version, which change only chosen text spans, patch the companion the same way or refuse, answer with a server-made edit receipt and record it once per idempotency key in artifact_text_edits, plus a reader-level outline of a version's editable text spans; and composed artifacts: a home-page version published as design, behaviour, tagged content and static dataset parts, compiled into the same index.html with a derived reading Markdown, its parts stored by hash in the blob store and recorded per version in artifact_parts and artifact_version_parts inside the finalize transaction, block, data and part operations and take on composed versions, and an owner's look lock in artifact_look_locks enforced inside every home-page publish. A rule enforced in a router instead of here drifts across those four surfaces.

- Uses:
  - → `apiArtifactKnowledgeSpaces` Artifact knowledge spaces — Checks explicit content editing grants and publishes additional page versions [in-process]
  - → `apiWorkflows` Workflows API — Pauses a trashed workflow and refuses to delete or purge what an activation pins [in-process]
  - → `apiRender` Render service — Queues a preview after a live publish or head pin, and cancels previews and deletes Agnes screenshots when a password, viewer data or purge is saved [in-process]
  - → `apiArtifactsBlobStore` Artifacts blob store — Writes and streams version blobs; presigns raw downloads [in-process]
  - → `apiContentSystems` Content systems — Resolves and pins a version's content system [in-process]
  - → `apiArtifactsLiveData` Artifacts live data — Validates a version's queries.json at publish; runs new or changed shared-mode queries once against the row cap before writing [in-process]
  - → `apiArtifactsSharing` Artifacts sharing — Watches, grants and mention fan-out [in-process]
  - → `wkArtifactsJobs` Artifacts maintenance jobs — Queues summarize and the security review for each head version [job queue]
  - → `wkDeliveries` Outbound deliveries — Owner change webhooks [job queue]
  - → `wkLlmClient` LLM extraction client — Drafts decision suggestions [in-process]
  - → `apiNotify` Notifications and operator mirrors — Mention and decision notifications [in-process]
  - → `appState` App state — Artifacts, versions, threads, decisions, links and card thumbnail copies [SQL]
  - → `apiProductEvents` Product events — Records product events [in-process]
- Used by:
  - ← `apiCollectionsApi` Collections and fact graph API — Publishes a Library .html or .md file as an artifact [in-process]
  - ← `apiArtifacts` Artifacts API — Publishes, versions, comments, decisions, watches and settings; creates a Sheet and publishes its draft with the rendered page and workbook [in-process]
  - ← `apiArtifactKnowledgeSpaces` Artifact knowledge spaces — Builds and publishes page versions through the shared author and blob protocol [in-process]
  - ← `apiWorkflows` Workflows API — Creates the workflow Artifact and its versions; the version row is written in the publish transaction [in-process]
  - ← `apiArtifactsReader` Artifacts reader host — Audience, secrets and the design kit; renders a working-copy preview with the one Markdown render function that publishing uses, including the pinned design system's colours and bundled fonts [in-process]
  - ← `apiContentSystems` Content systems — Parses drafts with the artifact builder's Markdown parser [in-process]
  - ← `apiVoice` Voice calls — The agent reads artifacts during a call [in-process]
  - ← `apiWeb` Web pages — Artifact list, detail and content-system pages [in-process]
  - ← `gwArtifactChat` Ask Agnes in artifacts — Reads the published version to ground a selection [in-process]
  - ← `wkMonitoring` Indicator evaluation — Reads shared artifact context under the evaluation authority [in-process]
  - ← `wkPersonalAgent` Personal artifact agent — Reads the event feed and artifact text, diffs, comments and versions as the owner without admin rights [in-process]
  - ← `wkBrainPages` Brain pages — Publishes Brain Pages and Brain Spaces with origin brain (access is read live from the Brain, no shares are copied), writes the Space index and replies in comment threads as the Agnes Brain identity [in-process]
  - ← `wkArtifactsJobs` Artifacts maintenance jobs — Reads version content and records review state; creates the Sheet of an imported Confluence database [in-process]

##### Artifacts sharing — `apiArtifactsSharing`

*Component · Python*

Direct-grant diffs, the audience rule that keeps a service-account-backed artifact inside that account's groups, the check of who a share would give live data and the partial save that leaves out the others, viewer-mode author approval, access requests, mentions and reader watch channels. A grantee notification re-reads the grant first, so a revoke is never announced. With the artifact guests switch on, Editors invite, list, re-role, extend and remove guests of one artifact; the invitation email is sent only if the invitation is still live, and links the reader host's guest sign-in page.

- Uses:
  - → `apiNotify` Notifications and operator mirrors — Grantee, access-request and mention notifications [in-process]
  - → `wkDeliveries` Outbound deliveries — Watch digests and relays [job queue]
  - → `smtpRelay` SMTP relay — Grant notification and guest invitation emails [SMTP]
  - → `webhookReceivers` Webhook receivers — Signed test POST to a watch channel [HTTPS]
  - → `appState` App state — Grants, access requests, watch channels, watches and guest invitations [SQL]
  - → `wkDeliveries` Outbound deliveries — Sends grant and access-request notices to linked Telegram or Slack; delivers a watch channel's test [in-process]
- Used by:
  - ← `apiArtifactsService` Artifacts service — Watches, grants and mention fan-out [in-process]
  - ← `apiStackApi` Stack and library API — Sharing a Library item also grants artifact access [in-process]
  - ← `gwContributedChannels` Contributed channels and Collaborative Sessions — Grants and removes members' editor access to the session artifact [in-process]
  - ← `wkDeliveries` Outbound deliveries — Watch merge rules and share_notify email and chat sends [in-process]

##### Artifacts live data — `apiArtifactsLiveData`

*Component · Python, DuckDB*

Runs an artifact version's queries.json through the same catalog query path as POST /api/query: shared mode as the artifact's service account into one fenced stored snapshot, viewer mode as the reader into a per-reader cache re-checked on every serve, or, behind artifact_live_direct, as the reader straight into one streamed answer that keeps nothing on the server and shares the reader's query slots with the refresh. That direct answer comes from one compute core, the only path that runs a viewer-mode query outside the legacy refresh: it takes the caller's authenticated principal and origin, and owns the version hold, view-as and person-session rules, the request plan, budgets, admission, query slots and size limits, so a caller cannot skip a gate, and it fetches the MCP inputs of a certified query entry inside the same request and re-checks the reader's access and binding before it sends the rows, and labels each approved-metric or certified-query line with the verification a refresh would show, evaluated from evidence captured during the run against current approvals and certifications; every read and write of a per-reader cache key is counted by the consumer that made it. An agent's read or filtered run of a per-reader report (REST, CLI, MCP, chat tools) goes through the same core for the calling person and keeps nothing; Chat grounding computes the selected queries of such a report through the same core; Home pins still read the per-reader cache. Viewer-mode queries over MCP tool fetches run the fetches as the reader and their SQL in an isolated child, cached per reader, day and connection. A certified query entry runs the newest certification, or the definition its author locked. An authorization failure drops the previous rows, and so does a result over the row cap, which is an error rather than partial rows. Each query records how long the run behind its result and its latest attempt took.

- Uses:
  - → `apiQuery` Query API — run_catalog_query with RBAC, policies and engine caps [in-process]
  - → `apiRemoteEngines` Remote engines — Validates remote references in a manifest [in-process]
  - → `apiArtifactsBlobStore` Artifacts blob store — One JSON object per query for shared snapshots [in-process]
  - → `fetchSqlRunner` Artifact fetch SQL runner — Starts it per run over MCP fetches; typed rows and queries in on stdin, results out on stdout [subprocess, stdio]
  - → `wkRuntime` Job runtime — Queues artifacts-refresh [job queue]
  - → `apiMcpSources` MCP sources — Runs viewer-mode MCP tool fetches and the MCP inputs of certified query entries as the reader through the reader-only passthrough service [in-process]
  - → `coordination` Coordination backend — Viewer-mode per-reader cache, the single-flight lease of a fetch or certified input run and its progress [in-process or Redis]
  - → `appState` App state — artifact_data snapshot rows [SQL]
  - → `apiSourceAccess` BigQuery enforcement modes — Refuses passthrough BigQuery in shared mode and view-as; withholds rows the enforcement snapshot gates [in-process]
  - → `apiGrants` Grant resolution — Re-checks the viewer's table access on every serve [in-process]
  - → `apiPolicies` Table access policies — Policy revision a cached viewer result is bound to [in-process]
  - → `apiProductEvents` Product events — Records product events [in-process]
  - → `apiNotify` Notifications and operator mirrors — Tells the owner when a committed shared refresh turns a query over its row cap [in-process]
- Used by:
  - ← `apiArtifacts` Artifacts API — Reads data manifests and snapshots; queues a shared refresh; summarises a version's freshness for the viewer, and per query with timing for agents; computes an agent's read or filtered run of a per-reader report through the compute core [in-process]
  - ← `apiRender` Render service — Reads each traced number's stored result again under the caller's current access whenever a render job with a trace is read [in-process]
  - ← `apiArtifactsReader` Artifacts reader host — Serves live data, queues a refresh and streams a per-reader open in one request [in-process]
  - ← `apiArtifactsService` Artifacts service — Validates a version's queries.json at publish; runs new or changed shared-mode queries once against the row cap before writing [in-process]
  - ← `apiArtifactsPreparedNumbers` Prepared numbers — Runs a reader's refresh for a preparation through a private result cache; re-checks kept results with the serve-time checks [in-process]
  - ← `gwArtifactChat` Ask Agnes in artifacts — Reads the selected queries' results to ground a selection; computes them fresh for the reader through the compute core on a report that computes on read [in-process]
  - ← `wkRuntime` Job runtime — artifacts-refresh under a per-artifact lease [in-process]
  - ← `wkMonitoring` Indicator evaluation — Refreshes and reads authorized numeric snapshots [in-process]

##### Prepared numbers — `apiArtifactsPreparedNumbers`

*Component · Python*

Keep my numbers ready for per-reader reports (switch artifact_prepared_numbers): a reader's consent, given only in their own browser session and bound to the report's computation, data mode and the reader's sign-in; the reader's last results sealed with AES-256-GCM under a vault-wrapped key per reader, report and consent generation and kept at most 72 hours; one read route that answers only the reader's own browser session after every serve-time check; and the morning preparation, which runs the reader's refresh with the same checks through a private result cache and writes only to this store.

- Uses:
  - → `apiArtifactsLiveData` Artifacts live data — Runs a reader's refresh for a preparation through a private result cache; re-checks kept results with the serve-time checks [in-process]
  - → `appState` App state — artifact_prepared_consents and artifact_prepared_results (sealed results, wrapped keys) [SQL]
  - → `apiConfig` Runtime configuration, switches and secrets — The switch, the morning window and the vault key that wraps each data key [in-process]
- Used by:
  - ← `apiArtifactsReader` Artifacts reader host — Hands the reader their prepared numbers, switches them off, renders the trusted consent page and keeps the result of a completed refresh [in-process]
  - ← `apiArtifacts` Artifacts API — The person's consent from the artifact viewer and their list of reports kept ready [in-process]
  - ← `apiMcpSources` MCP sources — Switches prepared numbers off when the person disconnects a source [in-process]
  - ← `wkRuntime` Job runtime — artifacts-prepare (window, capacity, sweep) and artifacts-prepare-pair, one preparation at a time [in-process]

##### Artifacts blob store — `apiArtifactsBlobStore`

*Component · Python, S3*

Resolves the mandatory artifacts object store on every call (S3-compatible through the object store seam, native GCS with application default credentials, or local disk) and rebuilds the client when settings change. Never a silent no-op; only S3 can presign.

- Uses:
  - → `wkMirror` Object store and distribution mirror — ObjectStore interface and S3 client [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — Backend settings and vault-held credentials [in-process]
  - → `objectStore` Object store — Artifact blobs [S3]
  - → `gcp` Google Cloud — Artifact blobs in Cloud Storage [google-cloud-storage]
- Used by:
  - ← `apiArtifactKnowledgeSpaces` Artifact knowledge spaces — Reads additional page content; stores, range-reads and deletes content-addressed assets [in-process]
  - ← `apiArtifacts` Artifacts API — Uploads design-system bundle versions; probes the store; reads the evidence of an import verification [in-process]
  - ← `apiArtifactsService` Artifacts service — Writes and streams version blobs; presigns raw downloads [in-process]
  - ← `apiArtifactsLiveData` Artifacts live data — One JSON object per query for shared snapshots [in-process]
  - ← `wkArtifactsJobs` Artifacts maintenance jobs — Deletes and lists artifact objects; reads stored revisions and files and writes the evidence of an import verification [in-process]

##### Search model client — `apiSearchModelClient`

*Component · Python, httpx*

The embedding and re-ranking calls of artifact search. Each call runs in a separate isolated Python worker process (a small pool of idle workers kept warm) that receives the request and the API key over stdin; the caller kills the process at its deadline or when it is abandoned, and at most eight calls run at once, so a stalled model server can never hold a request or job past its budget. The key is read from the vault on every call, never placed in argv or the environment. Behind better_search.

- Uses:
  - → `searchModels` Search model server — Embedding and re-ranking requests from separate worker processes that keep their connections to the server open, killed at the call deadline [HTTPS]
  - → `appState` App state — Reads the search model API key from the vault on every call [SQL]
- Used by:
  - ← `apiArtifacts` Artifacts API — Embeds a search query and re-ranks the best artifacts the caller may read [in-process]
  - ← `wkArtifactsJobs` Artifacts maintenance jobs — Embeds heading sections of home documents and Pages for semantic search [in-process]

##### Sheet engine — `apiSheetEngine`

*Component · Python, IronCalc*

The spreadsheet engine of Sheets (IronCalc, the same version as the browser editor): creates a workbook, imports xlsx after checking the archive in the parent, applies cell inputs and the editor's opaque change bytes, reads cell ranges and renders a published version's read-only HTML and xlsx. It is never imported in the API process: every operation runs a fresh python -m src.\_sheet_engine_worker child in its own process group with a scrubbed environment, a private temp directory and memory, CPU, file-size and file-count limits (fail closed on Linux), killed at its deadline; at most sheet_calc_concurrency children run at once with a short queue, beyond that the caller gets sheet_engine_busy. Limits are read from artifacts.limits on every call.

- Uses:
  - → `sheetEngineWorker` Sheet engine worker — Starts one per operation; request and workbook in as files in a private working directory, result read back from it [subprocess, files]
- Used by:
  - ← `apiArtifacts` Artifacts API — Creates, imports, edits, reads and renders Sheet workbooks in a limited child process per operation [subprocess]
  - ← `wkArtifactsJobs` Artifacts maintenance jobs — Writes an imported Confluence database into a Sheet workbook and reads it back to verify it [subprocess]

##### Content systems — `apiContentSystems`

*Component · Python*

Versioned writing systems (purpose, method, sections, voice and style rules) shipped as starters or published as Store entities, resolved by ref to a validated, digest-checked payload and rendered into briefs and style checks.

- Uses:
  - → `apiArtifactsService` Artifacts service — Parses drafts with the artifact builder's Markdown parser [in-process]
  - → `appState` App state — Store entities a ref resolves to [SQL]
  - → `apiAccess` Access gates — Checks a Store content system is visible to the viewer [in-process]
  - → `stateDisk` Instance data disk — Reads a Store version's payload file [File]
- Used by:
  - ← `apiArtifactsService` Artifacts service — Resolves and pins a version's content system [in-process]
  - ← `apiMarketplaceApi` Marketplace and Store API — Renders content-system skills and lists available systems [in-process]
  - ← `apiStore` Store guardrails — Validates content-system payloads [in-process]

#### Marketplace, store and library

##### Stack and library API — `apiStackApi`

*Component · FastAPI*

/api/stack subscribe and unsubscribe, /api/my-stack, data-package CRUD, a reader's package access requests (url or signed webhook destination, request state, the operator's decision), recipes, /api/library, owner sharing of Library items and cover-image uploads. Library rows come only from app/library_model.py, so surfaces cannot disagree.

- Uses:
  - → `apiLibraryModels` Library read models — Library rows and stack membership [in-process]
  - → `apiArtifactsSharing` Artifacts sharing — Sharing a Library item also grants artifact access [in-process]
  - → `stateDisk` Instance data disk — Content-addressed cover images [File]
  - → `appState` App state — Packages, subscriptions, recipes and grants [SQL]
  - → `apiMarketplaceServer` Aggregated marketplace server — Granted plugins for /api/my-stack; invalidates the served marketplace cache [in-process]
  - → `apiMarketplaceApi` Marketplace and Store API — Library add and remove install Store items and curated plugins [in-process]
  - → `apiProductEvents` Product events — Records product events [in-process]
  - → `webhookReceivers` Webhook receivers — HMAC-signed access request POST to the operator's webhook, IP pinned after a public-address check [HTTPS]
- Used by:
  - ← `apiBuilders` Builder assistants — Clamps proposed example questions to the package API's limits [in-process]
  - ← `cliStack` Stack, library and marketplace commands — /api/stack, /api/library, /api/my-stack and the share targets (agnes groups list) [HTTPS]
  - ← `cliPublish` Publishing commands — Sharing [HTTPS]
  - ← `cliAdminData` Admin commands for data, access and the instance — Data packages [HTTPS]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — Data packages [HTTPS]
  - ← `spaCatalog` Catalog, connections and docs pages — Data packages, subscriptions and recipes [HTTPS]
  - ← `spaArtifacts` Artifacts pages — Sharing [HTTPS]

##### Library read models — `apiLibraryModels`

*Component · Python*

One server-side derivation per surface: build_library_model, the stack resolver, Library sharing and grants, package overviews, per-user MCP connections, agent cards and ingredients. Web pages, REST and the CLI call the same model, so a row's access state never differs between surfaces.

- Uses:
  - → `apiAccess` Access gates — Classifies the caller and checks grants [in-process]
  - → `apiGrants` Grant resolution — Table RBAC [in-process]
  - → `appState` App state — Packages, memory domains, grants, subscriptions and agents [SQL]
  - → `apiSharepointAccess` SharePoint read scope — Scopes Library counts [in-process]
- Used by:
  - ← `apiGrants` Grant resolution — Stack-gates every non-admin table check through the caller's data packages [in-process]
  - ← `apiManifest` Distribution and sync API — Which packages are in the caller's stack [in-process]
  - ← `apiStackApi` Stack and library API — Library rows and stack membership [in-process]
  - ← `apiWeb` Web pages — Library, stack, sharing, package and agent read models [in-process]

##### Marketplace and Store API — `apiMarketplaceApi`

*Component · FastAPI*

Marketplace browse over curated git marketplaces and community Store uploads, admin marketplace registration with Sync now, Store ZIP upload with guardrails, lint admin and contributed skills. Uploads are checked before promotion.

- Uses:
  - → `apiStore` Store guardrails — Upload guardrails and the background review [in-process]
  - → `apiMarketplaceServer` Aggregated marketplace server — Packages the served per-user marketplace [in-process]
  - → `wkMarketplaceSync` Marketplace sync — Sync now in the request process [in-process]
  - → `stateDisk` Instance data disk — Store entities [File]
  - → `appState` App state — Submissions, versions, installs and grants [SQL]
  - → `apiConfig` Runtime configuration, switches and secrets — Persists a marketplace's git token to the vault overlay [in-process]
  - → `apiNotify` Notifications and operator mirrors — Review verdict and verification notices to submitters and authors [in-process]
  - → `apiContentSystems` Content systems — Renders content-system skills and lists available systems [in-process]
- Used by:
  - ← `apiStackApi` Stack and library API — Library add and remove install Store items and curated plugins [in-process]
  - ← `apiWeb` Web pages — Store page visibility gate, covers and owner display [in-process]
  - ← `apiChatClient` Chat browser client — Saves a chat-built skill to the Store [HTTPS]
  - ← `wkMonitoring` Indicator evaluation — Reads authorized evaluator skill content [in-process]
  - ← `cliStack` Stack, library and marketplace commands — /api/marketplace and /api/store [HTTPS]
  - ← `cliPublish` Publishing commands — Publishes content systems as Store entities [HTTPS]
  - ← `cliAdminContent` Admin commands for content and observability — Marketplaces, store and contributed skills [HTTPS]
  - ← `spaAdminStore` Admin pages for the store and marketplaces — Store moderation, marketplaces and contributed skills [HTTPS]

##### Aggregated marketplace server — `apiMarketplaceServer`

*Component · FastAPI, git*

Serves each caller's RBAC-filtered union of registered marketplaces as /marketplace.zip and as a bare git repository at /marketplace.git (smart HTTP, PAT as the password), and resolves the served set: granted curated plugins the caller subscribed to or must carry (feature-gated built-ins only while their switch is on), plus the caller's own Store installs; an agent caller is narrowed to its scope. Content is never served unfiltered.

- Uses:
  - → `apiPatResolver` Caller resolution — PAT from HTTP Basic [in-process]
  - → `apiAgentAuthority` Agent authority and runs — Narrows an agent caller to its scope [in-process]
  - → `stateDisk` Instance data disk — Marketplace clones and the bare-repo cache [File]
  - → `appState` App state — resource_grants for plugins and Store entities; audit rows [SQL]
- Used by:
  - ← `apiMcp` MCP server — Resolves the caller's stack and reads approved skill packages [in-process]
  - ← `apiStackApi` Stack and library API — Granted plugins for /api/my-stack; invalidates the served marketplace cache [in-process]
  - ← `apiMarketplaceApi` Marketplace and Store API — Packages the served per-user marketplace [in-process]
  - ← `apiWorkspaceTemplates` Workspace templates and prompts — Lists the caller's skills into CLAUDE.md [in-process]
  - ← `gwWorkspace` Workspace and profile staging — Packages the caller's filtered marketplace for the sandbox [in-process]
  - ← `wkMonitoring` Indicator evaluation — Resolves the evaluator's currently served skill set [in-process]
  - ← `wkMarketplaceSync` Marketplace sync — Invalidates the served zip and git caches after a sync [in-process]
  - ← `cliStack` Stack, library and marketplace commands — Clone and fetch of the per-user marketplace [git smart HTTP]

##### Built-in marketplace plugins — `apiBuiltinMarketplace`

*Component · Claude Code plugins*

The bundled agnes-builtin marketplace (agnes-analyst, agnes-operator, artifact-publisher, agent-wallet, data-app-builder) seeded onto the data volume at boot. Three plugins start as required grants an admin may relax.

- Used by:
  - ← `wkMarketplaceSync` Marketplace sync — Copies the bundled marketplace onto the data volume at boot [in-process]

##### Store guardrails — `apiStore`

*Component · Python*

Store naming, categories, version and purge rules, cover image variants and the upload guardrail pipeline: inline manifest, static scan, quality and content checks, then a background LLM security review whose verdict lands in store_submissions, plus an advisory LLM craft review whose findings land in store_lint_findings. A static match blocks the upload inline, but a clean static scan is no proof of safety; the LLM verdict decides.

- Uses:
  - → `apiContentSystems` Content systems — Validates content-system payloads [in-process]
  - → `coordination` Coordination backend — Review-in-flight marker; reused dry-run verdicts and the per-user dry-run review cap [in-process or Redis]
  - → `appState` App state — Submissions, verdicts and Store entities [SQL]
  - → `wkLlmClient` LLM extraction client — LLM security review and craft review [in-process]
  - → `stateDisk` Instance data disk — Purges blocked bundles; caches cover-image variants [File]
- Used by:
  - ← `apiMarketplaceApi` Marketplace and Store API — Upload guardrails and the background review [in-process]
  - ← `apiInstanceAdmin` Instance admin and operations — Store moderation re-runs, blocked-bundle purge and stuck-review reaping [in-process]

##### Workspace templates and prompts — `apiWorkspaceTemplates`

*Component · Python, Jinja2*

Analyst-workspace bootstrap: clones, validates and zips the Initial Workspace Template (falling back to the bundled seed) and renders CLAUDE.md, setup and install prompts and their admin overrides. Admin-authored templates render only in a SandboxedEnvironment.

- Uses:
  - → `apiMarketplaceServer` Aggregated marketplace server — Lists the caller's skills into CLAUDE.md [in-process]
  - → `apiCatalog` Catalog and table metadata API — Metrics rendered into CLAUDE.md [in-process]
  - → `gitHosts` Git hosts — Clones the template repository [git]
  - → `appState` App state — Template overrides and sync state [SQL]
  - → `apiSemanticApi` Semantic layer API — Readable semantic models listed in CLAUDE.md [in-process]
- Used by:
  - ← `apiOnboarding` Onboarding and self-service API — Initial workspace template and CLAUDE.md rendering [in-process]
  - ← `gwWorkspace` Workspace and profile staging — Renders the workspace CLAUDE.md; reads the initial workspace template [in-process]
  - ← `cliConverge` Init, update and hooks — Applies the initial workspace template with the shared extract and update helpers [in-process]

#### Data apps

##### Hosted data apps — `apiDataApps`

*Component · FastAPI*

The hosted data apps control plane (deploy, readiness, app-owned tables, idle reaping), git smart HTTP for app repositories, and the /apps/\<slug> ingress that checks RBAC on every request, wakes a sleeping app and bridges HTTP and WebSocket to its container; plus the container spec, which gives an app no route out except its egress proxy. Only apps-runner touches Docker.

- Uses:
  - → `appsRunner` apps-runner — Up, stop, resume, status and logs; starts an App job run by hand [HTTP]
  - → `apiRender` Render service — Queues an app screenshot after a succeeded deployment, checks the job-bound screenshot grant on the app's subdomain, and reads the stored picture for cover_url [in-process]
  - → `dataApp` Hosted data app — Proxies /apps/\<slug> and bridges WebSockets [HTTP / WebSocket]
  - → `apiConfig` Runtime configuration, switches and secrets — App secrets [in-process]
  - → `coordination` Coordination backend — Wake lease and last-request touch [in-process or Redis]
  - → `stateDisk` Instance data disk — Bare git repositories of internal-mode apps [git]
  - → `appState` App state — Data app registry and linked apps [SQL]
  - → `apiDataAppTables` Data app tables write-back — App-owned table routes; applies the tables file on deploy [in-process]
  - → `apiDataAppViews` Agent access to data apps — Mounts the agent access routes next to the app routes [in-process]
- Used by:
  - ← `appsRunner` apps-runner — Reports data-app container lifecycle events for the audit log [HTTP]
  - ← `apiMiddleware` HTTP middleware — Rewrites \<slug>.\<subdomain> to /apps/\<slug> [in-process]
  - ← `apiBroker` Secret broker — Data-app control-plane replay [in-process]
  - ← `apiWorkflows` Workflows API — Starts the one granted service app job of an app.run_job step with its step key link in the same transaction, observes, stops and recovers it through that link [in-process]
  - ← `apiDataAppViews` Agent access to data apps — Reads the app row and its deployed version [in-process]
  - ← `cliMcp` Stdio MCP server — Data app tools [HTTPS]
  - ← `cliPublish` Publishing commands — Hosted data apps [HTTPS]
  - ← `spaCatalog` Catalog, connections and docs pages — Hosted data apps [HTTPS]

##### Agent access to data apps — `apiDataAppViews`

*Component · FastAPI*

What an agent may read of, and do through, a hosted app: the per-app opt-in with the agents allowed, the app's description and declared views read from its deployed version, one rule that picks the acting identity from the app's data identity (owner, the person asking, or a bound service account) always narrowed by the agent's own scope, and the declared actions an agent calls through Agnes with a signed viewer assertion and the identity headers the app declares, which the agent cannot set. Every read and call is audited without rows, parameters or answers.

- Uses:
  - → `apiDataApps` Hosted data apps — Reads the app row and its deployed version [in-process]
  - → `apiQuery` Query API — Runs a declared view as the principal the caller acts as, through the catalog query path [in-process]
  - → `dataApp` Hosted data app — Calls a declared action with a signed X-Agnes-Viewer assertion and the app's identity headers [HTTP]
  - → `appState` App state — Agent access state: enabled, synced description, allowed agents [SQL]
- Used by:
  - ← `apiDataApps` Hosted data apps — Mounts the agent access routes next to the app routes [in-process]
  - ← `apiNavPins` Menu pins — Reads the tabs an app declares [in-process]
  - ← `apiMcp` MCP server — data_app_agent_info, data_app_views_list, data_app_view_read and data_app_action_call over loopback [HTTP]
  - ← `cliMcp` Stdio MCP server — Data app read and action tools [HTTPS]
  - ← `cliPublish` Publishing commands — agent-info, agent-access, views and actions commands [HTTPS]
  - ← `spaCatalog` Catalog, connections and docs pages — Agent access section, and the Ask bar that reads an app through its views [HTTPS]

##### Menu pins — `apiNavPins`

*Component · FastAPI*

Per-person pins of an app or one declared tab of an app on the left menu, listed only while the person can still open the app.

- Uses:
  - → `apiDataAppViews` Agent access to data apps — Reads the tabs an app declares [in-process]
  - → `appState` App state — Pins [SQL]
- Used by:
  - ← `spaCatalog` Catalog, connections and docs pages — Menu pins [HTTPS]

##### Data app tables write-back — `apiDataAppTables`

*Component · Python, DuckDB*

App-owned tables: validates names and column types, writes parquet parts and the extract.duckdb view through atomic publish under a file lock, then records the view rebuild it owes and queues it as a data-app-tables-rebuild job instead of rebuilding in the request; an append refreshes on a debounce timer. The only data-apps module that writes parquet.

- Uses:
  - → `wkExtractContract` Extract contract and remote-attach gate — Atomic publish [in-process]
  - → `wkOrchestrator` SyncOrchestrator — Rebuilds the source a write left owed [in-process]
  - → `wkRuntime` Job runtime — Queues data-app-tables-rebuild [job queue]
  - → `extracts` Extracts tree — Parquet parts and the extract.duckdb view [File]
  - → `appState` App state — Table declarations and audit rows [SQL]
- Used by:
  - ← `apiDataApps` Hosted data apps — App-owned table routes; applies the tables file on deploy [in-process]
  - ← `wkRuntime` Job runtime — data-app-tables-rebuild runs the owed view rebuild [in-process]

#### Admin and observability

##### Instance admin and operations — `apiInstanceAdmin`

*Component · FastAPI*

The /api/admin core (server-config overlay, table registry and access-policy authoring, discovery and test-connection, Store moderation, scheduler-triggered run-\* maintenance, generic /api/jobs, admin scripts, backend state, restart and upgrade-freeze markers, and the operator's POST /auth/llm/provision, which, authenticated by the instance's bootstrap token, saves a closed set of chat.llm, ai and features keys, can turn chat on but not over an admin's saved off, and fills unset models, through the same server-config save), /api/health and the /healthz and /readyz probes, plus the read models behind the admin dashboard, usage statistics, the deployment doctor and the support bundle. Without the worker role, BigQuery materialization and other analytics rebuilds are queued, except that registering a remote Keboola row rebuilds its extract and the master views in the request; admin scripts run in a subprocess that is not a sandbox.

- Uses:
  - → `wkRuntime` Job runtime — Queues analytics-rebuild, knowledge-packaging and other registered kinds [job queue]
  - → `wkBigQuery` BigQuery connector — Discovery and test-connection [in-process]
  - → `wkKeboola` Keboola connector — Discovery, test-connection and the remote extract rebuild on register [in-process]
  - → `wkDatabricks` Databricks connector — Discovery and extract init on register [in-process]
  - → `wkSnowflake` Snowflake connector — Discovery and extract init on register [in-process]
  - → `apiJiraConnector` Jira connector — SLA poll and consistency check [in-process]
  - → `apiSessionPipeline` Session pipeline — Runs session processors on the scheduler's call [in-process]
  - → `wkKnowledgePackaging` Knowledge packaging and digests — Regenerates knowledge digests on the scheduler's call [in-process]
  - → `wkGraphRecords` Record Route sweep — Runs the Record Route sweep at an admin's request [in-process]
  - → `apiLlmObservability` LLM observability and cost — Prices token usage [in-process]
  - → `analytics` Analytics plane — Master-view rebuild after a remote Keboola registration in every role; other rebuilds only with the worker role [DuckDB]
  - → `stateDisk` Instance data disk — Server-config overlay, upgrade-freeze marker and queued backend-switch jobs [File]
  - → `appsRunner` apps-runner — Support bundle probes the sidecar [HTTP]
  - → `appState` App state — Registry, policies, jobs, usage and audit [SQL]
  - → `apiPolicies` Table access policies — Validates, probes and compiles access policies at authoring time [in-process]
  - → `apiSourceAccess` BigQuery enforcement modes — Gates registry and data-project changes on BigQuery enforcement modes [in-process]
  - → `apiStore` Store guardrails — Store moderation re-runs, blocked-bundle purge and stuck-review reaping [in-process]
  - → `wkSessionCollector` Session collector — Runs the session collector on the scheduler's call [in-process]
  - → `wkOrchestrator` SyncOrchestrator — Rebuilds the master views in the request after a remote Keboola row is registered, in every role; after a BigQuery materialization only when this process holds the worker role [in-process]
  - → `appState` App state — The admin queue counts open directory_corrections and agents whose owner was deactivated [SQL]
- Used by:
  - ← `scheduler` Scheduler — run-\* maintenance endpoints [HTTP + bearer]
  - ← `apiWeb` Web pages — Admin dashboard signals [in-process]
  - ← `apiWebAssets` Web UI static assets — Page scripts call the JSON API with the session cookie [HTTPS]
  - ← `apiPolicies` Table access policies — Runs job policy writes through the shared admin validation and revision path [in-process]
  - ← `wkRuntime` Job runtime — analytics-rebuild materializes the BigQuery extract [in-process]
  - ← `cliAdminData` Admin commands for data, access and the instance — /api/admin registry, config, jobs, processes and doctor [HTTPS]
  - ← `cliAdminContent` Admin commands for content and observability — Analytics migration and knowledge packaging [HTTPS]
  - ← `cliSupport` Status, diagnostics and issues — Health and doctor [HTTPS]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — Registry, database state and jobs [HTTPS]
  - ← `spaCatalog` Catalog, connections and docs pages — Advanced setup guide [HTTPS]

##### Vault secret endpoints — `apiVaultSecrets`

*Component · FastAPI*

Write-only PUT and DELETE plus presence-only GET for datasource credentials, the Slack bot, Jira, voice and Google Chat secrets (with a Google Chat test message to the calling admin): the paved path for a new secret. A value is never returned and never written to the audit record.

- Uses:
  - → `apiConfig` Runtime configuration, switches and secrets — Fernet-encrypted system_secrets [in-process]
  - → `appState` App state — Vault rows and audit [SQL]
  - → `googleChat` Google Chat — Test message to the calling admin: directory lookup, direct message lookup and send [HTTPS]
  - → `coordination` Coordination backend — Publishes slack-secrets-changed [in-process or Redis]
- Used by:
  - ← `cliAdminData` Admin commands for data, access and the instance — Write-only secrets [HTTPS]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — Datasource credentials [HTTPS]

##### Onboarding and self-service API — `apiOnboarding`

*Component · FastAPI*

/api/me\* (onboarding and its milestones, stats, phone enrolment), the notification inbox, the Telegram link, browser loopback CLI login, the CLI wheel and install script, the macOS app download (switch-gated, digest-qualified, baked into the image), the Cowork bundle and setup tokens, headless MCP connect, /llms.txt, the workspace CLAUDE.md, welcome and managed prompts, the initial workspace template, the connector manifest, news (sanitized admin HTML), documentation, what's new and the bundled Agnes features pages. A template clone URL is SSRF-validated before git runs.

- Uses:
  - → `apiWorkspaceTemplates` Workspace templates and prompts — Initial workspace template and CLAUDE.md rendering [in-process]
  - → `apiNotify` Notifications and operator mirrors — Notification inbox [in-process]
  - → `coordination` Coordination backend — CLI login state; the once-a-minute Refresh my access lease [in-process or Redis]
  - → `stateDisk` Instance data disk — Initial workspace settings in the overlay [File]
  - → `appState` App state — Onboarding state, prompts, notifications and setup tokens [SQL]
  - → `apiVoice` Voice calls — Phone-number enrolment call and verification [in-process]
  - → `wkRuntime` Job runtime — Refresh my access marks the caller's Membership Snapshot due now and queues the users part [job queue]
  - → `apiDirectory` Directory API — Groups the Activity center leaderboard by Unit when the directory is the source of teams [in-process]
- Used by:
  - ← `apiChatClient` Chat browser client — Telegram link during onboarding [HTTPS]
  - ← `cliAuth` Sign-in and tokens — Loopback login: /cli/auth/start and /cli/auth/exchange; /api/me; refresh my SharePoint access [HTTPS]
  - ← `cliKnowledge` Knowledge, semantics and sources commands — Documentation and the connector manifest [HTTPS]
  - ← `cliConverge` Init, update and hooks — Server-rendered CLAUDE.md, the initial workspace template, connector params, the CLI wheel, the macOS app [HTTPS]
  - ← `cliAdminContent` Admin commands for content and observability — News and UI preview feedback [HTTPS]
  - ← `cliSupport` Status, diagnostics and issues — Notifications and what's new [HTTPS]
  - ← `spaCatalog` Catalog, connections and docs pages — MCP connect, personal connections and documentation [HTTPS]
  - ← `spaPersonal` Personal pages — Notification inbox [HTTPS]

##### Usage and sessions admin API — `apiUsage`

*Component · FastAPI*

Activity timeline and facets, telemetry export, ask (text to SQL) and prune, usage summaries, adoption, session browsing, conversation facet analysis and corpus export, chat administration (readiness, LLM key, session debug and tail), OTLP ingest from analysts' Claude Code and web-chat timing. The activity timeline never includes chat message bodies.

- Uses:
  - → `apiSessionTelemetry` Session telemetry and search — OTLP ingest and session search [in-process]
  - → `wkLlmClient` LLM extraction client — Telemetry ask and facet-model resolution [in-process]
  - → `wkSessionAnalysis` Session facet analysis — Queues session-facets, session-topics-fit and route-compare [job queue]
  - → `gwChatManager` ChatManager — Chat debug, tail and kill on the local ChatManager [in-process]
  - → `otlpCollector` OTLP collector — Connection test span [HTTPS]
  - → `appState` App state — audit_log, usage, llm_calls, sessions and client telemetry [SQL]
  - → `stateDisk` Instance data disk — Reads session transcripts, tails a chat run.log, stores the chat LLM key in the env overlay [File]
  - → `apiSessionPipeline` Session pipeline — Runs the facets processor on demand; parses transcripts for the sessions browser [in-process]
  - → `apiLlmObservability` LLM observability and cost — Chat cost, OTLP export settings and test span, content-export policy [in-process]
  - → `coordination` Coordination backend — One-shot chat tail tickets [in-process or Redis]
- Used by:
  - ← `claudeCode` Claude Code workspace — OTLP logs and traces with a telemetry token [HTTPS]
  - ← `apiChatClient` Chat browser client — Posts web-chat journey timings; loads admin session transcripts [HTTPS]
  - ← `cliClients` User scope and agent-client adapters — Probes the OTLP ingest endpoint [HTTPS]
  - ← `cliAdminContent` Admin commands for content and observability — Activity, telemetry, sessions and usage [HTTPS]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — Live tail of a chat session [WebSocket]

##### Session telemetry and search — `apiSessionTelemetry`

*Component · Python*

Ingests Claude Code and Codex OTLP logs and traces from analyst machines into client_sessions (with the otlp_store_first switch on, the request only stores the batch in the telemetry inbox and the worker's ingest lane does the ingest) and backs the admin sessions browser: listing, bounded transcript search, purge of transcripts and derived rows, the conversation-export record builder and validation of telemetry text-to-SQL.

- Uses:
  - → `apiSessionPipeline` Session pipeline — Usage projection and telemetry merge [in-process]
  - → `wkSessionAnalysis` Session facet analysis — Queues client-session-projection [job queue]
  - → `wkSessionAnalysis` Session facet analysis — Queues private-session-batch-purge [job queue]
  - → `stateDisk` Instance data disk — Searches and purges session transcripts [File]
  - → `appState` App state — client_sessions and usage rows [SQL]
  - → `apiProductEvents` Product events — Records product events [in-process]
- Used by:
  - ← `apiAudit` Audit log — Retention purges session transcripts [in-process]
  - ← `apiIdentityApi` Users, groups and tokens API — Purges a deleted user's sessions, usage rows and transcripts [in-process]
  - ← `apiUsage` Usage and sessions admin API — OTLP ingest and session search [in-process]
  - ← `wkSessionAnalysis` Session facet analysis — Conversation export records, client-session projection and usage events [in-process]

##### Session pipeline — `apiSessionPipeline`

*Component · Python*

A per-processor runner over Claude Code and Codex session transcripts in /data/user_sessions that keeps one state row per processor and file, so a failing processor never blocks another: verification (corporate-memory fact detection behind a trust-boundary prompt), usage and facets. Facets also analyses Claude Code and Codex sessions received over OpenTelemetry, read from the session store; when the store holds a session, its uploaded file is not analysed again. The scheduler triggers it; session upload runs it too.

- Uses:
  - → `wkLlmClient` LLM extraction client — Verification and facet extraction [in-process]
  - → `wkSessionAnalysis` Session facet analysis — Facet decisions shared with the chat driver [in-process]
  - → `stateDisk` Instance data disk — Parses session transcripts [File]
  - → `appState` App state — Processor state, knowledge, usage, usage_turns and telemetry session events [SQL]
  - → `wkMemoryCapture` Corporate memory capture — Captures memory signals [in-process]
  - → `gwChatManager` ChatManager — Exports stale web-chat sessions to JSONL transcripts [in-process]
  - → `apiProductEvents` Product events — Records product events [in-process]
- Used by:
  - ← `apiManifest` Distribution and sync API — Runs the usage processor on an uploaded session [in-process]
  - ← `apiInstanceAdmin` Instance admin and operations — Runs session processors on the scheduler's call [in-process]
  - ← `apiUsage` Usage and sessions admin API — Runs the facets processor on demand; parses transcripts for the sessions browser [in-process]
  - ← `apiSessionTelemetry` Session telemetry and search — Usage projection and telemetry merge [in-process]

##### LLM observability and cost — `apiLlmObservability`

*Component · Python*

One record per model call fanned out to a structured log line, the Postgres llm_calls ledger and an opt-in OTLP span export; durable model-call intents are committed before routed paid dispatch and retained with their conversation independently of audit retention, plus the scrubber for relayed sandbox OTLP. Routed-turn costs join all actual calls by session and turn, deduplicate call IDs and preserve partial or unavailable accounting rather than pricing mixed usage at the last model. Prompt and completion text leave the instance only under the recorded content-export policy. llm_pricing is the price table for chat, broker and ledger costs; voice calls and graph-ingest runs still price tokens with their own tables.

- Uses:
  - → `wkAnonymize` Anonymization — Anonymizes exported content [in-process]
  - → `otlpCollector` OTLP collector — Trace export [HTTPS]
  - → `appState` App state — llm_calls ledger and conversation-owned llm_call_intents [SQL]
- Used by:
  - ← `apiAppFactory` App factory and process roles — Configures OTLP trace export [in-process]
  - ← `apiTelemetry` Metrics, logging and debug panels — OTLP export setup per entry point [in-process]
  - ← `apiStandingInstructions` Standing instructions — One record per extraction call [in-process]
  - ← `apiBroker` Secret broker — One record per model call; scrubs relayed sandbox OTLP [in-process]
  - ← `apiInstanceAdmin` Instance admin and operations — Prices token usage [in-process]
  - ← `apiUsage` Usage and sessions admin API — Chat cost, OTLP export settings and test span, content-export policy [in-process]
  - ← `gwAgentSessions` Agent sessions API — Reconciles run costs and usage from scoped physical call records [in-process]
  - ← `gwChatManager` ChatManager — Hydrates routed turns from actual call records while preserving known usage floors [in-process]
  - ← `wkPersonalAgent` Personal artifact agent — One trace per wake model call [in-process]
  - ← `wkWorkflowWatcher` Workflow watcher — One trace per explanation call [in-process]
  - ← `wkLlmClient` LLM extraction client — One trace per call [in-process]

##### Product events — `apiProductEvents`

*Component · Python*

The product-events emitter (record, called beside existing audit writes) with its closed event and attribute schema, person ids hashed and no content, written to a Postgres-only outbox under a deterministic event_id; the admin routes at /api/admin/product-events (status, send-test, export, backfill, and the receiver header and path secret as write-only vault rows); POST /api/me/product-events, on which the local MCP bridge reports the tool calls it served itself; and the ASGI middleware that captures the MCP client name at initialize. Off behind the product_events switch; on the DuckDB app-state backend the emitter does nothing and the routes answer 501.

- Uses:
  - → `appState` App state — Product events outbox, delivery state and MCP client names [SQL]
  - → `usageReceiver` Usage receiver — Test send [HTTPS]
  - → `apiConfig` Runtime configuration, switches and secrets — The switch, the settings and the receiver's vault secrets [in-process]
- Used by:
  - ← `apiAuthProviders` Sign-in providers — Records product events [in-process]
  - ← `apiIdentityApi` Users, groups and tokens API — Records product events [in-process]
  - ← `apiRepositories` App-state repositories — Records product events [in-process]
  - ← `apiAgentsApi` Agent profiles API — Records product events [in-process]
  - ← `apiBuilders` Builder assistants — Records product events [in-process]
  - ← `apiMcp` MCP server — Records product events [in-process]
  - ← `apiArtifactsReader` Artifacts reader host — Records product events [in-process]
  - ← `apiArtifactsService` Artifacts service — Records product events [in-process]
  - ← `apiArtifactsLiveData` Artifacts live data — Records product events [in-process]
  - ← `apiStackApi` Stack and library API — Records product events [in-process]
  - ← `apiSessionTelemetry` Session telemetry and search — Records product events [in-process]
  - ← `apiSessionPipeline` Session pipeline — Records product events [in-process]
  - ← `gwChatApi` Chat API — Records product events [in-process]
  - ← `gwChatManager` ChatManager — Records product events [in-process]

##### Instance mirror routes — `apiInstanceMirror`

*Component · Python*

Source side: the read-only export of settled, eligible sessions and Brain rows at /api/instance-mirror/manifest, rows, children and eligible, with explicit column lists and instance-neutral references, reached only by a service account token carrying read:instance-mirror and audited per page. Target side, under /api/admin/instance-mirror: status, run now or reset, the released sample and the write-only source token.

- Uses:
  - → `appState` App state — Reads settled, eligible sessions and Brain rows; mirror status, samples and the source token in the vault; audit [SQL]
  - → `wkRuntime` Job runtime — Queues manual runs and resets as instance-mirror-sync jobs [job queue]
- Used by:
  - ← `peerAgnes` Peer Agnes instance — A target's mirror reads export pages [HTTPS + scoped service account token]

##### Ops export admin and provisioning — `apiOpsExport`

*Component · Python*

The admin routes of the ops export (status, run now, hand setup, the write-only Storage token that also writes the opt-out) and the operator's POST /auth/ops-export/provision, authenticated by the instance's bootstrap token. Provisioning writes the destination into the instance.yaml overlay through the shared overlay writer, stores the token in the vault, enables the export only when the instance never stated a value, marks the instance provisioned and queues the first run.

- Uses:
  - → `appState` App state — Provisioning marker and run state; the Storage token in the vault; audit [SQL]
  - → `apiConfig` Runtime configuration, switches and secrets — Writes the ops_export overlay section; reads the switch and settings [in-process]
  - → `wkRuntime` Job runtime — Queues the first run and manual runs as ops-export jobs [job queue]

##### Issue reports and support mirror — `apiIssues`

*Component · FastAPI*

Report-a-problem REST with attachments, mirrored to an external tracker (while an issue triage rubric is on, only reports assigned to the support tracker, by triage against the admin rubric or by a responder's reassign), the inbound /api/support/changes receiver, the support secret endpoints, and the Issue Connector registry (/api/admin/issue-connectors) with the connector API under /api/issue-connector/v1/, which only a connector's scoped token reaches. Postgres-only; the receiver checks the push secret before it resolves any repository and answers 200 only once every change it applies is durable, and with per-change results names each change it refused and each it ignored.

- Uses:
  - → `apiNotify` Notifications and operator mirrors — Mirrors reports and comments to the tracker [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — Support intake and push secrets [in-process]
  - → `stateDisk` Instance data disk — Attachments and screenshots [File]
  - → `appState` App state — issue_reports and comments, issue_triage, issue_responder_moves and issue_triage_rubric, and the Issue Connector links, messages and feed events, which Postgres triggers write for linked reports [SQL]
  - → `wkProductJobs` Agent, support, voice and wallet jobs — Queues an issue-triage job with each new report while a rubric is on [job queue]
- Used by:
  - ← `supportTracker` Support tracker — Status changes of mirrored reports [HTTPS + shared secret]
  - ← `issueConnector` Issue Connector — Connector API calls with a token carrying write:issue-connector [HTTPS + scoped PAT]
  - ← `wkProductJobs` Agent, support, voice and wallet jobs — Applies fetched support changes through the receiver's code [in-process]
  - ← `cliMcp` Stdio MCP server — Issue tools [HTTPS]
  - ← `cliAdminData` Admin commands for data, access and the instance — Support mirror secrets [HTTPS]
  - ← `cliAdminContent` Admin commands for content and observability — Issue reports [HTTPS]
  - ← `cliSupport` Status, diagnostics and issues — Issue reports [HTTPS]
  - ← `spaPersonal` Personal pages — Issue reports [HTTPS]

##### Push devices and notification queue — `apiPushDevices`

*Component · FastAPI*

POST /api/v1/me/push-deliveries/opened records that a notification was tapped; GET /api/admin/cards/report (admin) reads chat card facts and opened deliveries. PUT/GET/DELETE /api/v1/me/push-devices, where the iPhone app registers its APNs device token with the signed-in person's own PAT (agent PATs, sessions and sandbox credentials are refused). The token is bound to the registering PAT and a binding generation, so a token that moves to another account strands the alerts queued for the old one, and revoking the PAT disables its devices; per-person caps and a registration rate limit. The APNs signing keys per environment are write-only vault rows set through /api/admin/push-secrets. enqueue writes one push_deliveries ledger row per device (unique per event and device, so a repeat never sends twice) and queues a push-deliver job after a short grace; with push.apns off, or no key for the device's environment, nothing is queued. Postgres-only.

- Uses:
  - → `appState` App state — Device bindings, delivery ledger with first opens, the chat card report and signing keys in the vault [SQL]
  - → `apiConfig` Runtime configuration, switches and secrets — push.apns settings and the push_notifications switch [in-process]
  - → `coordination` Coordination backend — Pending-card markers and the registration rate limit [in-process or Redis]
  - → `wkPush` Push delivery — Queues a push-deliver job per device [job queue]
- Used by:
  - ← `apiNotify` Notifications and operator mirrors — enqueue_push entry point for push notifications [in-process]

##### Notifications and operator mirrors — `apiNotify`

*Component · Python*

publish_notification stores an inbox row and publishes on notify:{user}, which the gateway's notifications WebSocket relays; the same component posts sync failures and issue reports to operator webhooks and mirrors reports to the external support tracker. Best-effort: a failed delivery never breaks the action that caused it.

- Uses:
  - → `apiPushDevices` Push devices and notification queue — enqueue_push entry point for push notifications [in-process]
  - → `wkPush` Push delivery — Requests a push-inbox-drain job after an Inbox change [job queue]
  - → `coordination` Coordination backend — Publishes notify:{user} [in-process or Redis]
  - → `webhookReceivers` Webhook receivers — Sync-failure and issue-report posts to operator webhooks [HTTPS]
  - → `supportTracker` Support tracker — Files reports and comments with a shared secret [HTTPS]
  - → `appState` App state — Inbox rows and delivery markers [SQL]
  - → `stateDisk` Instance data disk — Reads report files to send; stores attachments fetched from the tracker [File]
  - → `apiConfig` Runtime configuration, switches and secrets — Support intake URL, secret and cutover settings [in-process]
- Used by:
  - ← `apiDecisions` Company decisions API — Confirmation requests, rejections, retirements, routed and drafted decision requests and their outcomes [in-process]
  - ← `apiMonitoring` Monitored indicators — Projects followed findings into the existing Inbox without private assessment text [in-process]
  - ← `apiWorkflows` Workflows API — Tells owners, deputies and new owners about consents, deputy actions and handovers [in-process]
  - ← `apiArtifactsService` Artifacts service — Mention and decision notifications [in-process]
  - ← `apiArtifactsSharing` Artifacts sharing — Grantee, access-request and mention notifications [in-process]
  - ← `apiArtifactsLiveData` Artifacts live data — Tells the owner when a committed shared refresh turns a query over its row cap [in-process]
  - ← `apiMarketplaceApi` Marketplace and Store API — Review verdict and verification notices to submitters and authors [in-process]
  - ← `apiOnboarding` Onboarding and self-service API — Notification inbox [in-process]
  - ← `apiIssues` Issue reports and support mirror — Mirrors reports and comments to the tracker [in-process]
  - ← `apiWalletPayments` Agent wallet payments — Owner notices [in-process]
  - ← `apiVoice` Voice calls — Call presence notifications [in-process]
  - ← `apiPeople` People API — A help_record Needs-you item for the helped person and a directory_correction_decided update for the reporter, resolved once decided [in-process]
  - ← `gwChatManager` ChatManager — Queues a push notification when an answer completes or an approval or question is left unanswered, and a retract when that card closes; lists an open card in its sender's Needs you and closes it with the card [in-process]
  - ← `gwAgentRuns` Agent runs — Notifies the owner when a run needs attention [in-process]
  - ← `wkMonitoring` Indicator evaluation — Updates stable per-person finding notifications [in-process]
  - ← `wkRuntime` Job runtime — admin-queue-notifications, sharepoint-crawl-watch, telemetry-identity-watch and service-account-token-expiry [in-process]
  - ← `wkProductJobs` Agent, support, voice and wallet jobs — Retries undelivered support reports and comments [in-process]
  - ← `wkPersonalAgent` Personal artifact agent — In-app notification of a message the agent decided to send, or the standard mention or share notice when no agent message covered it [in-process]
  - ← `wkWorkflowWatcher` Workflow watcher — One in-app notification per person and batch [in-process]
  - ← `wkDeliveries` Outbound deliveries — In-app notifications for mentions, expiry, agent results and certified queries certified again [in-process]
  - ← `wkSessionAnalysis` Session facet analysis — Mirrors the issue reports it files for recurring tool failures [in-process]
  - ← `wkArtifactsJobs` Artifacts maintenance jobs — Notifies the author of a review verdict [in-process]

#### Wallet and voice

##### Agent wallet API — `apiWalletApi`

*Component · FastAPI*

/api/v1/wallet: x402 purchases, allowances and mandates, the finance overview, reports and export, purchased access and its tool calls, and notice settings; /api/admin/wallet: the wallet key, RPC URL and service catalog. Postgres-only; every spend is checked against mandate limits and reservations before signing.

- Uses:
  - → `apiWalletPayments` Agent wallet payments — Purchases, mandates and reconciliation [in-process]
  - → `apiWalletAccess` Paid access adapters — Purchased access and its tool calls [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — Wallet signing key and RPC URL [in-process]
  - → `appState` App state — Wallet and finance tables [SQL]
  - → `wkProductJobs` Agent, support, voice and wallet jobs — Queues wallet-catalog-sync on demand [job queue]
- Used by:
  - ← `cliAgents` Agents, chat and wallet commands — Wallet allowances, mandates, merchants and purchases [HTTPS]
  - ← `cliAdminContent` Admin commands for content and observability — Wallet administration [HTTPS]
  - ← `spaWallet` Wallet pages — /api/v1/wallet and /api/v1/wallet/finance [HTTPS]

##### Agent wallet payments — `apiWalletPayments`

*Component · Python, x402*

x402 purchases by agents inside owner mandates and per-purchase caps: fetches merchant payment requirements, checks purchase intent against the authorized task with an LLM, signs USDC authorizations with the vault operating key, reconciles on chain and notifies owners. Every refusal is a typed reason.

- Uses:
  - → `x402Network` x402 merchants and discovery — Paid requests, merchant manifests and the discovery catalog [HTTPS]
  - → `evmChain` EVM chain (Base) — Reads USDC state on Base [JSON-RPC over HTTPS]
  - → `wkLlmClient` LLM extraction client — Purchase-intent consistency check [in-process]
  - → `apiNotify` Notifications and operator mirrors — Owner notices [in-process]
  - → `coordination` Coordination backend — Manifest refetch claims [in-process or Redis]
  - → `appState` App state — Wallets, mandates, purchases and notices; the operating key [SQL]
  - → `smtpRelay` SMTP relay — Emails owner notices [SMTP]
- Used by:
  - ← `apiWalletApi` Agent wallet API — Purchases, mandates and reconciliation [in-process]
  - ← `apiWalletAccess` Paid access adapters — Purchases through the wallet service [in-process]
  - ← `gwAgentRuns` Agent runs — Spend mandates for agent runs [in-process]
  - ← `wkProductJobs` Agent, support, voice and wallet jobs — Wallet reconcile, purchased-access notices and the x402 catalog sync [in-process]

##### Paid access adapters — `apiWalletAccess`

*Component · Python*

Buys and provisions prepaid access credentials through access adapters and executes paid MCP tool calls with them over a public-only, origin-pinned transport that scrubs the credential from logs and results. The access policy re-validates the caller on every call.

- Uses:
  - → `apiWalletPayments` Agent wallet payments — Purchases through the wallet service [in-process]
  - → `x402Network` x402 merchants and discovery — Prepaid-token purchase and balance checks [HTTPS]
  - → `externalMcpServers` Upstream MCP servers — Tool calls with the purchased credential [MCP over HTTPS]
  - → `appState` App state — Access credentials and usage [SQL]
- Used by:
  - ← `apiAgentAuthority` Agent authority and runs — Classifies wallet-access MCP sources [in-process]
  - ← `apiWalletApi` Agent wallet API — Purchased access and its tool calls [in-process]
  - ← `wkProductJobs` Agent, support, voice and wallet jobs — Reconciles purchased access [in-process]

##### Voice calls — `apiVoice`

*Component · Python*

Phone and browser voice sessions with an agent: bridges resampled audio to the Gemini Live API, admits a call against instance, per-agent and per-minute limits and holds a per-call lease on its voice_calls row, verifies Twilio signatures, stores calls and transcripts and reads the Gemini and Twilio secrets from the vault on every call. It also places the calls of workflow phone.call steps: one voice_outbound_calls record per call keeps the intent before the Twilio request, binds the call SID from the correlated status callback or the stream start, enforces the daily cap and the ringing, conversation and result deadlines, and the workflow-phone-call-result job turns the transcript into the outcome, summary and quotes.

- Uses:
  - → `geminiLive` Gemini Live API — Bidirectional audio and text [WebSocket]
  - → `twilio` Twilio — Enrolment calls, workflow phone calls with their status callbacks, and hang-ups [HTTPS]
  - → `apiArtifactsService` Artifacts service — The agent reads artifacts during a call [in-process]
  - → `wkProductJobs` Agent, support, voice and wallet jobs — Queues the post-call summary and the sweep [job queue]
  - → `coordination` Coordination backend — Stop requests and call presence [in-process or Redis]
  - → `appState` App state — voice_calls, phone numbers and vault secrets [SQL]
  - → `apiNotify` Notifications and operator mirrors — Call presence notifications [in-process]
- Used by:
  - ← `apiWorkflows` Workflows API — Places an approved phone.call through the voice service and observes, cancels and settles it until its result is published [in-process]
  - ← `apiOnboarding` Onboarding and self-service API — Phone-number enrolment call and verification [in-process]
  - ← `gwVoice` Voice call endpoints — Bridges the call to a voice session [in-process]
  - ← `wkProductJobs` Agent, support, voice and wallet jobs — Voice-call lifecycle, transcript and sweep [in-process]

#### Web UI

##### Web pages — `apiWeb`

*Component · FastAPI, Jinja2*

One catch-all serves the SPA document (spa_document.html, or spa_document_bare.html for the sign-in pages) for every route record in web/pages, with the bootstrap JSON; every page is React and the API is the authority on access. Also the bundled user documentation and what's new, and the data-app waking page. The catch-all resolves the caller before it renders and labels a document load with the matched page route. Also an artifact's readable link /a/{words}: four link words resolved to the artifact, a signed-in reader redirected as /artifacts/open does, an anonymous one given a page of link-preview tags (the artifact's own only when its public link may be read anonymously, a generic card otherwise), behind a token-bucket slowdown per account and client address shared with /api/artifacts/by-code.

- Uses:
  - → `apiPatResolver` Caller resolution — Resolves the cookie session [in-process]
  - → `apiAccess` Access gates — Page gating [in-process]
  - → `apiLibraryModels` Library read models — Library, stack, sharing, package and agent read models [in-process]
  - → `apiInstanceAdmin` Instance admin and operations — Admin dashboard signals [in-process]
  - → `apiArtifacts` Artifacts API — Artifact attention conditions for the admin dashboard Needs fixing signals [in-process]
  - → `cliSharedContracts` CLI and server shared contracts — Client capability table [in-process]
  - → `appState` App state — Page data [SQL]
  - → `apiMarketplaceApi` Marketplace and Store API — Store page visibility gate, covers and owner display [in-process]
  - → `apiArtifactsService` Artifacts service — Artifact list, detail and content-system pages [in-process]
  - → `coordination` Coordination backend — Readable-link slowdown buckets [in-process or Redis]
  - → `apiArtifactsReader` Artifacts reader host — Link-preview tags and the anonymous-read rule for a readable link [in-process]
  - → `cdnjs` cdnjs — /admin/prompts links the CodeMirror editor the browser loads [HTTPS]
  - → `apiSharepointAccess` SharePoint read scope — Scopes page reads of files and the graph [in-process]
  - → `apiPeople` People API — The people route guard and whether a /people/{id} page exists [in-process]
- Used by:
  - ← `apiAppFactory` App factory and process roles — Mounts static files, the SPA shell and every REST router [in-process]
  - ← `spaShell` SPA runtime and typed API client — Bootstrap JSON (user, CSRF token, routes) and the hashed bundle [HTML + JSON]

##### Chat browser client — `apiChatClient`

*Component · TypeScript (React)*

The React chat page (web/src/features/chat) renders the chat page, history, onboarding, citations, session transcripts and voice calls in the browser. One chat WebSocket per open conversation resumes with ?last_seq, so the gateway replays exactly the missing frames.

- Uses:
  - → `gwChatApi` Chat API — Chat WebSocket with last_seq; chat REST; per-user status stream [WebSocket, HTTPS]
  - → `gwVoice` Voice call endpoints — Voice call WebSocket [WebSocket]
  - → `apiUsage` Usage and sessions admin API — Posts web-chat journey timings; loads admin session transcripts [HTTPS]
  - → `apiAgentsApi` Agent profiles API — Runnable agents and agent memories [HTTPS]
  - → `apiArtifacts` Artifacts API — Artifact picker and comment folds [HTTPS]
  - → `apiMarketplaceApi` Marketplace and Store API — Saves a chat-built skill to the Store [HTTPS]
  - → `apiOnboarding` Onboarding and self-service API — Telegram link during onboarding [HTTPS]

##### Web UI static assets — `apiWebAssets`

*Component · JavaScript, CSS*

Static assets served from /static with no CDN: design-system tokens and components, the scripts the SPA document loads (search, tour, modal, tooltips, report a problem, identity watch), artifacts pages, the one markdown sanitizer (components/markdown_safe.js), MCP source icons and vendored libraries. New styles take colours from --ds-\* tokens; some older stylesheets still hard-code hex values and legacy variables.

- Uses:
  - → `apiInstanceAdmin` Instance admin and operations — Page scripts call the JSON API with the session cookie [HTTPS]

### role: gateway — `gateway`

*Container · Python, FastAPI, Uvicorn*

Live chat and agent sessions: per-conversation executors, the turn pump, streamed frames and the Slack and voice surfaces. ChatManager exists only where the role includes gateway.

- Uses:
  - → `appsRunner` apps-runner — Creates the docker sandbox; stdin and frame stream [HTTP]
  - → `computersRunner` computers-runner — Starts the computer; runs the session; stdin and frame stream [HTTP]
  - → `appState` App state — Chat sessions, messages, agent runs and usage [SQL]
  - → `coordination` Coordination backend — Routing leases, replay streams, notification pub/sub [in-process or Redis]
  - → `httpErrorWorker` HTTP error JSON worker — Sends large error JSON and its request ID and receives the annotated bytes [stdio]
  - → `stateDisk` Instance data disk — Per-user and per-session workspaces [File]
  - → `api` role: api — In-process calls into shared api code: broker policy, artifacts, repositories [in-process]
  - → `worker` role: worker — Queues agent_response and agent_run jobs [job queue]
- Used by:
  - ← `caddy` Caddy — /api/chat/\*, /api/notifications/ws, /api/slack/\*, /api/teams/messages [HTTP]
  - ← `api` role: api — MCP tools' chat, agent and session-file calls on an instance split into processes [HTTP]

#### Session lifecycle

##### Chat API — `gwChatApi`

*Component · FastAPI, WebSocket*

The /api/chat REST and WebSocket routes (sessions, streaming, uploads, session files, citations) and the Slack HTTP events endpoint. Selected and enabled native Copilot admission on Postgres saves a user message and pending turn atomically, acknowledges the durable receipt before runner readiness, and cancels a queued turn by its exact ID. Routes that drive a live session (create, prepare, stream, kill) answer 503 chat_disabled without a local ChatManager; history reads, uploads, citations, session files and the Slack endpoints work from the repository alone.

- Uses:
  - → `gwChatManager` ChatManager — Starts sessions, sends turns, streams frames [in-process]
  - → `gwSlackBot` Slack bot — Hands signature-verified Slack events, commands and interactivity over [in-process]
  - → `coordination` Coordination backend — Join tickets; replay and inbound streams [in-process or Redis]
  - → `appState` App state — chat_sessions, chat_messages and durable pending-turn receipts [SQL]
  - → `objectStore` Object store — Reads harvested session deliverables after the sandbox is gone [S3]
  - → `apiArtifacts` Artifacts API — Saves a session file as an artifact [in-process]
  - → `stateDisk` Instance data disk — Stores chat uploads; serves session files from the user's workspace [File]
  - → `xlsxParser` Excel ingest parser — Reads large Excel uploads registered as chat workspace tables [subprocess, stdio, files]
  - → `gwReplay` Replay and inbound streams — Replays the gap since last_seq; forwards a kill to the owning replica [in-process]
  - → `gwRouting` Routing lease — Reads which replica owns a session [in-process]
  - → `gwFileIntake` File intake and previews — Upload type checks, office and deck previews, thumbnails [in-process]
  - → `gwArtifactChat` Ask Agnes in artifacts — Validates artifact bindings and grounds reader selections [in-process]
  - → `gwGrounding` Answer grounding and suggestions — Sources verdict, document links and suggested starters [in-process]
  - → `gwProvider` Sandbox providers — Lists, previews and downloads session files from the engine sandbox [in-process]
  - → `apiCollectionsIngest` Collections ingestion — Saves a session file or chat upload to the Library [in-process]
  - → `apiProductEvents` Product events — Records product events [in-process]
  - → `apiWorkflows` Workflows API — Checks the workflow designer chat's workflow and the person's Editor level when a session is created, resumed or continued [in-process]
- Used by:
  - ← `apiIdentityApi` Users, groups and tokens API — Stops a deleted user's live chat sessions before the purge [in-process]
  - ← `apiChatClient` Chat browser client — Chat WebSocket with last_seq; chat REST; per-user status stream [WebSocket, HTTPS]
  - ← `cliMcp` Stdio MCP server — chat_upload_file tool [HTTPS]
  - ← `cliAgents` Agents, chat and wallet commands — Chat uploads and sessions [HTTPS]
  - ← `spaArtifacts` Artifacts pages — Deck preview pane reads a session's deck file [HTTPS]

##### Agent sessions API — `gwAgentSessions`

*Component · FastAPI, SSE*

The agent API: POST /api/v1/agents/{slug}/responses (with the durable-runs switch on every call becomes an agent_run job through the agent_job_protocol outbox and a synchronous call waits for it; otherwise it runs on the local ChatManager or is queued as an agent_response job), multi-turn sessions streamed as AG-UI SSE, each person's private main conversation with an agent (opened, read and marked read through /api/v1/agents/{agent_id}/conversation, paged newest first, never archived or deleted), the person's topics with an agent (created, renamed, closed and reopened through /api/v1/agents/{agent_id}/topics and /api/v1/agent-threads/{session_id}) and the running agent's own post into a conversation or topic (POST /api/v1/agent-posts, idempotent through a receipt), answers to a session's approval and question cards (POST /api/v1/sessions/{id}/approvals/{request_id} and /questions/{request_id}, first answer wins, optional Idempotency-Key), run reads and attention, and the running agent's own message to another agent's conversation (POST /api/v1/agent-messages, which opens or finds the receiving conversation under the right person's identity and queues one agent-message-deliver job). A coordination lease serializes turns per session.

- Uses:
  - → `gwChatManager` ChatManager — create_session, turns and cancel [in-process]
  - → `coordination` Coordination backend — Per-session turn lease [in-process or Redis]
  - → `appState` App state — agent_runs, jobs, session artifacts, main conversations, topics and post receipts [SQL]
  - → `apiBroker` Secret broker — Flushes the broker usage ledger before reporting an agent's monthly usage [in-process]
  - → `apiLlmObservability` LLM observability and cost — Reconciles run costs and usage from scoped physical call records [in-process]
  - → `wkRuntime` Job runtime — Queues an asynchronous response as an agent_response job, and an agent message as an agent-message-deliver job [job queue]
  - → `gwAgentRuns` Agent runs — Opens and closes agent runs, dispatches durable agent jobs, runs one-shot turns through the headless and SSE sinks, validates structured output [in-process]
  - → `objectStore` Object store — Downloads a session's harvested artifacts [S3]
  - → `cliSharedContracts` CLI and server shared contracts — Transcript-part caps [in-process]
- Used by:
  - ← `clientApp` Client application — POST /api/v1/agents/{slug}/responses and sessions [HTTPS + PAT]
  - ← `cliAgents` Agents, chat and wallet commands — Responses and multi-turn sessions streamed as AG-UI SSE [HTTPS]
  - ← `spaPersonal` Personal pages — Schedule overview, agent runs and run attention [HTTPS]

##### ChatManager — `gwChatManager`

*Component · Python*

Owns every live chat and agent session on its replica: create, spawn through a sandbox provider, turn pump, seq-stamped broadcast, idle reap, takeover of a foreign session, delegation, auto-title bounded untrusted context from unseen canonical agent posts with its cursor advanced only after delivery, and the renewal of an agent conversation's or topic's sandbox between turns when its time or token limit is reached. A conversation that still carries a retired fixed-executor reference requires verified retirement before it continues on automatic model routing. Enabled Copilot workspace preparation runs in cancellation-owned workers behind a per-user gate, letting the gateway receive questions during materialization; shutdown settles started preparation before resource teardown. Its Postgres pending dispatcher rechecks current authority, claims FIFO work under the durable owner generation and never replays a claimed input; committed pending work survives disconnection and gateway replacement. Disabling admission terminalizes pending work without dispatch and preserves its history and control receipts. Ordinary providers perform no admission polling. Built only in a gateway-role process; a session's live state exists only on the replica holding its chat:{id} lease. Enabled fresh private Copilot preparation can create a zero-model-call executor before Send, deduplicate owned preparation and retire unused empty work without delaying question admission. Trusted background-job lineage selects the worker role before automatic API model choice; runtime update frames settle durable delivery receipts without granting a human witness to unattended work. A person's answer to an approval or question card goes through CardAnswers: the first answer per card reaches the runner and a later one reports already_answered, a resend with the same Idempotency-Key returns the first result and a different answer under that key is refused; it is held in the memory of the gateway that runs the chat (settled answers capped at 4096, answers in flight at 1024, answers with an unconfirmed write kept uncapped until the card or session closes), so replay holds only while the entry is remembered and a restart loses it. An answer forwarded from another gateway is checked here at the owner, which suppresses a duplicate or a changed answer, but the forwarding gateway has already answered published, so its caller never sees already_answered, a replay or a 409.

- Uses:
  - → `apiSharepointAccess` SharePoint read scope — Scopes chat document links and agent ingredients to the user [in-process]
  - → `apiStandingInstructions` Standing instructions — Mints the capture context at turn admission, writes the instructions into the sandbox rules at spawn, prefixes a change to the next turn and records /remember and /forget [in-process]
  - → `gwRouting` Routing lease — Claims, renews and releases chat:{id} [in-process]
  - → `gwReplay` Replay and inbound streams — Stamps a seq on every outbound frame [in-process]
  - → `gwProvider` Sandbox providers — Spawns, pauses, resumes and kills the session's sandbox [in-process]
  - → `gwWorkspace` Workspace and profile staging — Prepares the session workdir before spawn [in-process]
  - → `gwArtifacts` Artifact harvest — Harvests the files a turn produced [in-process]
  - → `gwGrounding` Answer grounding and suggestions — Builds the sources block from the turn's tool calls [in-process]
  - → `apiTelemetry` Metrics, logging and debug panels — Chat start-latency histograms [in-process]
  - → `gwAgentRuns` Agent runs — Records agent turns; selects trusted worker roles, routes bound task updates and orders parent Stop against its original background run [in-process]
  - → `gwTurnHandoff` Turn handoff and model credentials — Publishes the turn record; reads broker-metered usage [in-process]
  - → `apiLlmObservability` LLM observability and cost — Hydrates routed turns from actual call records while preserving known usage floors [in-process]
  - → `gwSlackBot` Slack bot — Streams a Slack-started turn back through SlackSinkBridge [in-process]
  - → `gwSlackBot` Slack bot — Streams a Teams-started turn back through TeamsSinkBridge, built from the reply origin on a forwarded message [in-process]
  - → `apiBroker` Secret broker — Checks the token budget [in-process]
  - → `appState` App state — chat_sessions, chat_messages, pending-turn dispatch claims, participants, user_workdirs, unseen agent-post cursors and one chat_card_facts row per card a person could answer [SQL]
  - → `coordination` Coordination backend — Per-user session status pub/sub, push presence for the person's open chat, and grants of one-time Slack posting permits [in-process or Redis]
  - → `apiNotify` Notifications and operator mirrors — Queues a push notification when an answer completes or an approval or question is left unanswered, and a retract when that card closes; lists an open card in its sender's Needs you and closes it with the card [in-process]
  - → `anthropic` Anthropic API — Auto-title, called directly and not through the broker [HTTPS]
  - → `llmGateway` LLM gateway — Auto-title when chat runs on a gateway [HTTPS]
  - → `vertex` Google Vertex AI — Auto-title when the chat provider is Vertex [HTTPS]
  - → `gwArtifactChat` Ask Agnes in artifacts — Enforces artifact bindings and attaches approval previews to artifact writes [in-process]
  - → `apiProductEvents` Product events — Records product events [in-process]
  - → `stateDisk` Instance data disk — Per-chat runtime generations and workspace snapshots (chat_runtime/) and native marketplace launch snapshots (native_runtime/) [File]
  - → `apiKnowledgeRepository` Personal Knowledge Repository API — Renews the writer lease of a live sandbox every minute, frees one whose run ended, and does not respawn a crashed run that holds it [in-process]
- Used by:
  - ← `apiAppFactory` App factory and process roles — Constructs ChatManager when the gateway role is enabled [in-process]
  - ← `apiSemanticApi` Semantic layer API — Auto-draft sweep runs headless sessions [in-process]
  - ← `apiUsage` Usage and sessions admin API — Chat debug, tail and kill on the local ChatManager [in-process]
  - ← `apiSessionPipeline` Session pipeline — Exports stale web-chat sessions to JSONL transcripts [in-process]
  - ← `gwChatApi` Chat API — Starts sessions, sends turns, streams frames [in-process]
  - ← `gwAgentSessions` Agent sessions API — create_session, turns and cancel [in-process]
  - ← `gwChatChannels` Chat Channels — Spawns a thread's seat and runs one turn through a buffering sink [in-process]
  - ← `gwAgentRuns` Agent runs — Attaches headless and streaming sinks for one turn [in-process]
  - ← `gwSlackBot` Slack bot — Runs a direct message or mention as a chat turn [in-process]
  - ← `wkRuntime` Job runtime — agent_response and agent-message-deliver run a turn on the live ChatManager [in-process]
  - ← `wkProductJobs` Agent, support, voice and wallet jobs — Runs the agent turn on the live ChatManager [in-process]
  - ← `wkMemoryChecks` Corporate memory checks — Runs each check attempt as a headless one-shot turn on the live ChatManager [in-process]
  - ← `wkBrainScore` Brain Score runs — Runs each answer as a headless chat session bound to the Persona on the live ChatManager, and archives it when the attempt ends [in-process]

##### Chat Channels — `gwChatChannels`

*Component · FastAPI, Python*

Team conversations with one shared agent, behind the chat_channels switch: channels, members, a fixed Channel Scope expanded once into concrete tables and collections, lasting threads and messages under /api/v1/chat-channels, and one buffered agent turn per thread. A turn runs the channel's agent in a per-thread seat, a chat session no person owns, through ChatManager under a ChannelPrincipal: the agent's own authority narrowed to the scope items every current member reaches, rebuilt from the database on every request and allowed only the read-only query, catalog and documentation routes. The answer is published once, in one transaction, after membership, reach, policy state and the turn's fence are checked again; a turn that stops qualifying is cancelled, its sandbox killed and its credential stops resolving. Seats are left out of exports, session analysis, run history and every per-person list. Each member has a read position per thread, set to every thread's last message when they join and moved by posting or by marking a thread read; unread counts follow the same visibility rule as reading, so nothing counts for a member who cannot open the thread. The same routes feed the web: the navigation rail groups a member's channels by agent, the chat page's channel view polls the thread's new messages together with the content-free state of the running turn, and the manage pages pick agents and scope from what the caller and the agent both reach.

- Uses:
  - → `gwChatManager` ChatManager — Spawns a thread's seat and runs one turn through a buffering sink [in-process]
  - → `appState` App state — chat_channels, members, scope items, threads, messages, turns and the seat session rows [SQL]
  - → `apiAccess` Access gates — Chat access and the package-aware reach of every member [in-process]
  - → `apiAgentAuthority` Agent authority and runs — The channel agent's own resolved authority [in-process]
- Used by:
  - ← `apiBroker` Secret broker — Refuses a channel seat's ticket unless its turn still qualifies; mints the seat credential [in-process]
  - ← `gwContributedChannels` Contributed channels and Collaborative Sessions — Runs on channels, threads and turns; a session is a channel with member-session threads [in-process]

##### Contributed channels and Collaborative Sessions — `gwContributedChannels`

*Component · FastAPI, Python*

Behind the channel_shared_context switch, Postgres only: members bring their own items to a channel, each running as its contributor; a conversation is promoted into a session whose invited members lend a read-only part of their harness and get a private member session. src/chat_channels/contributions.py, collaborative.py, member_sessions.py, app/api/chat_channel_contributions.py, collaborative_sessions.py, collaborative_seat.py, collaborative_artifact.py.

- Uses:
  - → `gwChatChannels` Chat Channels — Runs on channels, threads and turns; a session is a channel with member-session threads [in-process]
  - → `appState` App state — chat_channel_contributions, guard rails, invitations, member requests, tool calls and artifact grants [SQL]
  - → `gwGuardRailGate` Guard-rail decision function — Every use of a lent harness and every gated data read [in-process]
  - → `apiArtifactsSharing` Artifacts sharing — Grants and removes members' editor access to the session artifact [in-process]

##### Guard-rail decision function — `gwGuardRailGate`

*Component · Python*

Decides each use of a lent harness against the lender's guard rails before it runs: fixed rules first, then earlier answers, then the instance's own model; refuses when the model cannot answer. src/chat_channels/guard_rail_gate.py, guard_rail_classifier.py, guard_rail_drafts.py.

- Uses:
  - → `wkLlmClient` LLM extraction client — Judges a use and drafts invitation guard rails on the instance's own model [in-process]
- Used by:
  - ← `gwContributedChannels` Contributed channels and Collaborative Sessions — Every use of a lent harness and every gated data read [in-process]

##### Sharing Rules and colleagues — `gwSharingRules`

*Component · FastAPI, Python*

What a person allows their agents to share when another person's agent sends them a message, under /api/v1/me/agent-exchange-policy and /api/v1/own-sharing-rules, and the lookup of colleagues under /api/v1/colleagues. A person who set Sharing Rules names who may message them, which of their other agents the answering agent may consult and what it may share and what never, and whether every reply waits for their OK. The rules are stored in agent_exchange_policies.

- Uses:
  - → `appState` App state — agent_exchange_policies [SQL]

##### Routing lease — `gwRouting`

*Component · Python*

chat:{id} names the one gateway replica holding a session's live sandbox. Claimed on spawn and renewed on the idle-reaper heartbeat; an unreachable backend counts as a lost claim.

- Uses:
  - → `coordination` Coordination backend — Acquires, renews, reads and releases the chat:{id} lease [in-process or Redis]
- Used by:
  - ← `gwChatApi` Chat API — Reads which replica owns a session [in-process]
  - ← `gwChatManager` ChatManager — Claims, renews and releases chat:{id} [in-process]

##### Replay and inbound streams — `gwReplay`

*Component · Python*

Every outbound frame gets a monotonic seq in a bounded chat-out:{id} stream, so a reconnect with ?last_seq receives the missed frames, or a full_refresh signal once they have aged out of the 1000-frame stream. A legacy command that lands on a non-owning replica is forwarded through chat-in:{id}. For durable early admission, inbound entries are wake hints only; bounded Postgres polling recovers missed hints and the pending ledger is the dispatch authority.

- Uses:
  - → `coordination` Coordination backend — chat-out:{id} and chat-in:{id} streams [in-process or Redis]
- Used by:
  - ← `gwChatApi` Chat API — Replays the gap since last_seq; forwards a kill to the owning replica [in-process]
  - ← `gwChatManager` ChatManager — Stamps a seq on every outbound frame [in-process]

##### Notifications WebSocket — `gwNotifications`

*Component · FastAPI, WebSocket*

/api/notifications/ws: each socket subscribes to the notify:{user} channel. The route closes on a process without the gateway role.

- Uses:
  - → `coordination` Coordination backend — Subscribes to notify:{user} [in-process or Redis]

#### Sandbox and workspace

##### Sandbox providers — `gwProvider`

*Component · Python*

The SandboxProvider protocol resolves the chat provider: docker, the only one, which makes every container call through apps-runner and never touches the Docker socket. Copilot conversations and background workers use isolated native Docker runtimes. Historical gateway-executor references refuse dispatch and replacement until their original termination can be verified; they are never interpreted as Docker identities. Staging the transcript, CLI wheel and uploads is provider-agnostic. Selected fixed Copilot Docker starts may mount a captured SHA-verified CLI wheel read-only from a private instance-disk cache instead of uploading it; current history and context still precede the ready barrier. Installed-artifact validation and offline fallback remain independent.

- Uses:
  - → `appsRunner` apps-runner — up, pause, resume, rm and stdin; NDJSON frame stream; file read and write [HTTP + bearer]
  - → `stateDisk` Instance data disk — Bind-mounts the user's workspace; caches captured CLI wheel bytes for an exact read-only file mount on selected Copilot starts [File]
  - → `apiBroker` Secret broker — Mints the engine session token; consumes the broker's run-budget refusal [in-process]
- Used by:
  - ← `gwChatApi` Chat API — Lists, previews and downloads session files from the engine sandbox [in-process]
  - ← `gwChatManager` ChatManager — Spawns, pauses, resumes and kills the session's sandbox [in-process]
  - ← `gwArtifacts` Artifact harvest — Reads output files from the sandbox [in-process]

##### Workspace and profile staging — `gwWorkspace`

*Component · Python*

Seeds each user's workspace from the initial workspace template and builds per-session directories with the RBAC-filtered CLAUDE.md, marketplace plugins, corporate-memory rules, the user's memory notes, the skills catalog and agent profiles. Everything is resolved for the session's content identity, never a wider one.

- Uses:
  - → `stateDisk` Instance data disk — Per-user workspace and session directories [File]
  - → `apiWorkspaceTemplates` Workspace templates and prompts — Renders the workspace CLAUDE.md; reads the initial workspace template [in-process]
  - → `apiMarketplaceServer` Aggregated marketplace server — Packages the caller's filtered marketplace for the sandbox [in-process]
  - → `apiKnowledgeApi` Corporate memory and knowledge API — Corporate memory as .claude/rules/km\_\*.md [in-process]
  - → `apiDecisions` Company decisions API — Active company decisions as .claude/rules/km_decisions.md [in-process]
  - → `appState` App state — Agent rows for the spawn-time profile and scope [SQL]
- Used by:
  - ← `gwChatManager` ChatManager — Prepares the session workdir before spawn [in-process]

##### File intake and previews — `gwFileIntake`

*Component · Python*

Upload type allowlists for chat and collections, connector attachment catalogues, OOXML structural previews, per-slide deck images rendered with LibreOffice and cached by content hash, and image thumbnails.

- Uses:
  - → `wkConvert` Document conversion — Converts a deck to PDF with LibreOffice [in-process]
  - → `apiJiraConnector` Jira connector — Jira attachment catalogue [in-process]
  - → `stateDisk` Instance data disk — Caches rendered deck slides [File]
- Used by:
  - ← `apiCollectionsApi` Collections and fact graph API — Upload type allowlists [in-process]
  - ← `gwChatApi` Chat API — Upload type checks, office and deck previews, thumbnails [in-process]

#### Agent runs and answers

##### Agent runs — `gwAgentRuns`

*Component · Python*

Runs agents called as an API: one-shot and durable agent jobs with the agent_job_protocol outbox, a start deadline and one terminal seam for cancel and close; headless and SSE sinks over ChatManager; json_schema structured output (prompt steering plus post-validation); unattended tool approvals; owner execution profiles bounded by operator ceilings. Untrusted JSON Schemas are evaluated only in a resource-limited child process. Unpinned private fixed Copilot conversations can admit one same-profile Opus background run through a permanent PG lineage receipt whose authority and identifying text are scrubbed on chat or account deletion, retaining only an anonymized non-executable classifier, keep later task updates with confirmed or uncertain delivery, and publish one governed canonical result to the originating ordinary conversation, main conversation or topic. Parent Stop and direct run Stop preserve exact child identity; observed root and child cost floors bound each model attempt. Live rollout withdrawal defers result delivery without spending attempts, while deletion and revoked destinations are permanent refusals.

- Uses:
  - → `appState` App state — agent_runs, the agent_job_protocol outbox, execution profiles and permanent Copilot background lineage/update receipts [SQL]
  - → `wkDeliveries` Outbound deliveries — Immediately queues eligible committed background-result delivery; the periodic sweep remains recovery [job queue]
  - → `wkProductJobs` Agent, support, voice and wallet jobs — Queues agent_run jobs and bound background result publication at terminal close [job queue]
  - → `gwChatManager` ChatManager — Attaches headless and streaming sinks for one turn [in-process]
  - → `coordination` Coordination backend — Per-job pub/sub channel [in-process or Redis]
  - → `apiWalletPayments` Agent wallet payments — Spend mandates for agent runs [in-process]
  - → `gwArtifacts` Artifact harvest — Harvests a one-shot run's outputs before the sandbox pauses [in-process]
  - → `gwToolRuntime` Tools runtime — Runs a tools agent's turn without a sandbox [in-process]
  - → `wkDeliveries` Outbound deliveries — Writes webhook and relay deliveries to the outbox when a job ends [job queue]
  - → `apiNotify` Notifications and operator mirrors — Notifies the owner when a run needs attention [in-process]
  - → `wkProfiler` Data profiler — Evaluates untrusted JSON Schemas in the JSON-over-stdin subprocess runner [in-process]
- Used by:
  - ← `apiAgentsApi` Agent profiles API — Queues agent runs for schedules and triggers [job queue]
  - ← `apiBroker` Secret broker — Admits or updates a same-profile background run; revalidates fixed worker policy and root/child budget authority before physical dispatch [in-process]
  - ← `gwAgentSessions` Agent sessions API — Opens and closes agent runs, dispatches durable agent jobs, runs one-shot turns through the headless and SSE sinks, validates structured output [in-process]
  - ← `gwChatManager` ChatManager — Records agent turns; selects trusted worker roles, routes bound task updates and orders parent Stop against its original background run [in-process]
  - ← `wkRuntime` Job runtime — Closes agent_runs rows at the terminal seam [in-process]
  - ← `wkProductJobs` Agent, support, voice and wallet jobs — Agent job turns, the agent-job sweep and bounded historical scheduled-result delivery [in-process]
  - ← `wkPersonalAgent` Personal artifact agent — Opens and closes the agent run of a wake [in-process]
  - ← `wkDeliveries` Outbound deliveries — Starts an agent run for an agent watch channel [in-process]

##### Answer grounding and suggestions — `gwGrounding`

*Component · Python*

Checks what an answer claims against the tool calls in the chat: resolves document claims to RBAC-safe links, derives artifact sources, and serves suggested starters and the data overview. A declared source no tool call touched is still shown, marked unverified; the verdict is advisory and recomputed on read, never stored.

- Uses:
  - → `apiAccess` Access gates — Checks RBAC before linking a document [in-process]
  - → `apiGrants` Grant resolution — Accessible tables for the data overview [in-process]
  - → `appState` App state — table_registry, usage ranking and document rows [SQL]
  - → `apiCatalog` Catalog and table metadata API — Column schemas and accessible metric definitions for the data overview [in-process]
- Used by:
  - ← `gwChatApi` Chat API — Sources verdict, document links and suggested starters [in-process]
  - ← `gwChatManager` ChatManager — Builds the sources block from the turn's tool calls [in-process]

##### Ask Agnes in artifacts — `gwArtifactChat`

*Component · Python*

The artifact-companion profile (read-only, bound to one artifact version) and the artifact-discuss profile (unbound, or bound to an artifact and following its head): grounds a reader's text, element and region selections against the stored version, stages selection images and renders approval previews for artifact writes. A reader can discuss only what they can open.

- Uses:
  - → `apiArtifactsService` Artifacts service — Reads the published version to ground a selection [in-process]
  - → `apiArtifacts` Artifacts API — Previews comment and publish payloads [in-process]
  - → `stateDisk` Instance data disk — Writes selection images into the user's uploads directory [File]
  - → `apiArtifactsLiveData` Artifacts live data — Reads the selected queries' results to ground a selection; computes them fresh for the reader through the compute core on a report that computes on read [in-process]
  - → `apiArtifacts` Artifacts API — Checks the reader's role on the artifact [in-process]
- Used by:
  - ← `gwChatApi` Chat API — Validates artifact bindings and grounds reader selections [in-process]
  - ← `gwChatManager` ChatManager — Enforces artifact bindings and attaches approval previews to artifact writes [in-process]

##### Tools runtime — `gwToolRuntime`

*Component · Python, Pydantic AI*

Runs a turn of an agent whose runtime is tools without a sandbox, behind the inprocess_llm_runtime switch: a Pydantic AI agent in this process with no shell or files, whose only tools are the Agnes MCP tools it reaches over the internal URL with the run session's own credential, so the agent's live authority, action policy and tool-call audit stay the server's. Tools that are not read-only ask the agent's unattended approvals; the sender's chat limits admit the run; most tools load on demand through tool search; a guard on every model request applies cancel, pause, the deadline, max turns, the monthly token budget and the run budget and records llm_calls and llm_usage. Serves agent API, schedule, trigger and delegated runs; chats keep the sandbox.

- Uses:
  - → `apiMcp` MCP server — Calls the agent's Agnes MCP tools with the run session's credential [HTTP]
  - → `appState` App state — Run session messages, turn outcomes, usage and the llm_calls ledger [SQL]
  - → `anthropic` Anthropic API — Sends the agent's model requests [HTTPS]
  - → `vertex` Google Vertex AI — Sends the agent's model requests when the chat provider is Vertex [HTTPS]
- Used by:
  - ← `gwAgentRuns` Agent runs — Runs a tools agent's turn without a sandbox [in-process]
  - ← `wkMonitoring` Indicator evaluation — Selected-agent evaluation with the monitoring-only read toolset [in-process]

##### Artifact harvest — `gwArtifacts`

*Component · Python*

At turn end copies the files the agent wrote under /work/outputs in its sandbox to the object store and registers them in agent_artifacts, scoped to the session and turn. Best-effort: a no-op without an object store.

- Uses:
  - → `gwProvider` Sandbox providers — Reads output files from the sandbox [in-process]
  - → `objectStore` Object store — Uploads harvested files [S3]
  - → `appState` App state — agent_artifacts rows [SQL]
- Used by:
  - ← `gwChatManager` ChatManager — Harvests the files a turn produced [in-process]
  - ← `gwAgentRuns` Agent runs — Harvests a one-shot run's outputs before the sandbox pauses [in-process]

##### Turn handoff and model credentials — `gwTurnHandoff`

*Component · Python*

Seams the secret broker and auto-title rely on: keyless upstream credentials (Anthropic workload-identity token exchange, Google access tokens for Vertex), the per-turn record ChatManager publishes so a broker on any replica can attribute a call to the turn, and the usage and timing counters the broker writes and ChatManager drains once per turn. No credential from here may reach the sandbox.

- Uses:
  - → `anthropic` Anthropic API — Workload-identity token exchange [HTTPS]
  - → `vertex` Google Vertex AI — Google access tokens [HTTPS]
  - → `coordination` Coordination backend — Turn record and per-turn usage counters [in-process or Redis]
- Used by:
  - ← `apiBroker` Secret broker — Reads the turn record; keyless upstream credentials [in-process]
  - ← `gwChatManager` ChatManager — Publishes the turn record; reads broker-metered usage [in-process]

#### Surfaces

##### Slack bot — `gwSlackBot`

*Component · Python, Slack Bolt*

The Slack surface, running inside the gateway process: signature-verified HTTP events, slash commands and interactivity, or one Socket Mode connection held under the slack-socket-mode lease. Binds Slack users to Agnes users with a six-digit code and streams turns into threaded replies. services/teams_bot holds the Microsoft Teams bot being built behind the teams_bot switch: its settings and vault-held app password, read by the admin API, the Teams Account Link (one-time hashed codes in Postgres, confirmed through /api/teams/bind), and the messaging endpoint /api/teams/messages: Bot Framework token verification, 1:1 chats only, replies through the Bot Framework Connector with a client-credentials token; it sends an unlinked person a binding link and runs a linked person's 1:1 messages as chat turns on a teams_dm session, posting the answer back through a sink.

- Uses:
  - → `gwChatManager` ChatManager — Runs a direct message or mention as a chat turn [in-process]
  - → `slack` Slack — Threaded replies, ephemeral messages and reactions [HTTPS]
  - → `slack` Slack — Receives events over Socket Mode [WebSocket]
  - → `appState` App state — Slack binding codes and audit rows [SQL]
  - → `coordination` Coordination backend — Stores and atomically claims Slack binding codes [in-process or Redis]
  - → `msTeams` Microsoft Teams — Teams replies through the Bot Framework Connector; Bot Framework signing keys and client-credentials tokens [HTTPS]
- Used by:
  - ← `slack` Slack — Signed events, slash commands and interactivity [HTTPS]
  - ← `msTeams` Microsoft Teams — Bot Framework-signed activities on /api/teams/messages [HTTPS]
  - ← `gwChatApi` Chat API — Hands signature-verified Slack events, commands and interactivity over [in-process]
  - ← `gwChatManager` ChatManager — Streams a Slack-started turn back through SlackSinkBridge [in-process]
  - ← `gwChatManager` ChatManager — Streams a Teams-started turn back through TeamsSinkBridge, built from the reply origin on a forwarded message [in-process]

##### Voice call endpoints — `gwVoice`

*Component · FastAPI, WebSocket*

The browser voice WebSocket (/api/v1/agents/{slug}/voice, ticket-authenticated) and Twilio phone-call webhooks and media stream. Twilio signatures are validated on every webhook and stream; sockets close on a process without the gateway role.

- Uses:
  - → `apiVoice` Voice calls — Bridges the call to a voice session [in-process]
  - → `coordination` Coordination backend — Voice tickets and call leases [in-process or Redis]
  - → `appState` App state — voice_calls rows [SQL]
- Used by:
  - ← `twilio` Twilio — Call webhooks and media streams [HTTPS + WSS, signed]
  - ← `apiChatClient` Chat browser client — Voice call WebSocket [WebSocket]

### role: worker — `worker`

*Container · Python, FastAPI, Uvicorn*

Durable jobs with lease and heartbeat: the data path (connectors, orchestrator, distribution mirror), the document path and content and analytics jobs. Runs inside the app service and, with only the extraction lane, as the extraction-worker service. Some api requests also rebuild a single source.

- Uses:
  - → `appState` App state — Claims jobs; writes catalog, knowledge, facts and audit rows [SQL]
  - → `extracts` Extracts tree — Connectors write the extract.duckdb contract [File]
  - → `analytics` Analytics plane — Rebuilds master views under the rebuild mutex [DuckDB]
  - → `coordination` Coordination backend — Singleton leases for some job kinds; publishes notify:{user} [in-process or Redis]
  - → `httpErrorWorker` HTTP error JSON worker — Sends large error JSON and its request ID and receives the annotated bytes [stdio]
  - → `stateDisk` Instance data disk — Marketplace clones, packaged knowledge, collected sessions [File]
  - → `appsRunner` apps-runner — Starts, polls, stops and removes App job containers; checks the preview service and takes queued artifact preview screenshots [HTTP]
- Used by:
  - ← `api` role: api — Queues jobs [job queue]
  - ← `gateway` role: gateway — Queues agent_response and agent_run jobs [job queue]

#### Job runtime

##### Job runtime — `wkRuntime`

*Component · Python*

Durable jobs: lane slots claim with claim_next (FOR UPDATE SKIP LOCKED, a fresh lease_token per claim), heartbeat at a third of the lease, reap expired leases and drain on shutdown; a stale slot's late write is rejected by its lease_token. Lanes are heavy, light, agent, ingest and extraction, chosen with AGNES_WORKER_LANES (the ingest lane runs no jobs: its slots drain the telemetry inbox of OTLP batches stored by the receiver); a process that runs extraction also starts an implicit interactive lane for sharepoint-folder-reindex. register_all_kinds holds the handlers for about 50 job kinds; agent_response and agent_run register only where a live ChatManager exists.

- Uses:
  - → `apiSharepointAccess` SharePoint read scope — Marks SharePoint-origin files and rechecks folder reindex caller access [in-process]
  - → `appState` App state — claim_next, heartbeat, complete and fail on jobs; LISTEN agnes_jobs wakeup [SQL]
  - → `apiManifest` Distribution and sync API — data-refresh runs the \_run_sync body [in-process]
  - → `wkOrchestrator` SyncOrchestrator — analytics-rebuild, analytics-migrate, jira-refresh, ducklake-maintenance [in-process]
  - → `wkMirror` Object store and distribution mirror — distribution-mirror after every successful data-refresh [in-process]
  - → `wkDocumentSources` Document source synchronization — Runs delegated reader refresh jobs [in-process]
  - → `wkCrawler` SharePoint crawler — corpus-extraction, folder reindex, ACL sync [in-process]
  - → `wkFacts` Fact extraction — sharepoint-facts-extraction [in-process]
  - → `wkMarketplaceSync` Marketplace sync — marketplaces-sync [in-process]
  - → `wkMemoryCapture` Corporate memory capture — corporate-memory-improve [in-process]
  - → `wkMemoryChecks` Corporate memory checks — corporate-memory-check and corporate-memory-recheck, claimed only by a process that runs chat [in-process]
  - → `wkSessionCollector` Session collector — session-collector [in-process]
  - → `wkKnowledgePackaging` Knowledge packaging and digests — knowledge-packaging [in-process]
  - → `wkOntologyProposal` Ontology auto proposal — ontology-auto-proposal [in-process]
  - → `wkGraphRecords` Record Route sweep — graph-record-reconcile [in-process]
  - → `wkExtractionSweep` Graph extraction sweep — graph-extraction-sweep [in-process]
  - → `wkBrainPages` Brain pages — brain-pages-sync, brain-pages-settle and brain-pages-audit [in-process]
  - → `wkBrainTesting` Brain test cleanup — brain-test-cleanup [in-process]
  - → `wkBrainScore` Brain Score runs — brain-score-run, claimed only by a process that runs chat [in-process]
  - → `wkArtifactsJobs` Artifacts maintenance jobs — artifacts blob delete, reconcile, summarize, code-review, usage, visit-closing and thumbnail-fill jobs [in-process]
  - → `wkKnowledgeRepositoryIndex` Personal Knowledge Repository index — knowledge-repository-index [in-process]
  - → `apiArtifactsLiveData` Artifacts live data — artifacts-refresh under a per-artifact lease [in-process]
  - → `wkMonitoring` Indicator evaluation — Dispatches sweep and evaluation jobs with current lease claims [in-process]
  - → `gwAgentRuns` Agent runs — Closes agent_runs rows at the terminal seam [in-process]
  - → `gwChatManager` ChatManager — agent_response and agent-message-deliver run a turn on the live ChatManager [in-process]
  - → `apiTelemetry` Metrics, logging and debug panels — Claim, failure, duration and running-job metrics [in-process]
  - → `coordination` Coordination backend — Per-job leases such as artifacts-refresh [in-process or Redis]
  - → `wkProductJobs` Agent, support, voice and wallet jobs — agent_run, agent-job-sweep, agent-schedule-result-post, support-sync, support-pull, issue-triage and its sweep, voice and wallet jobs [in-process]
  - → `wkDeliveries` Outbound deliveries — Webhook, artifact watch, mention, expiry, agent-job-deliveries, workflow-event-deliveries, certified-query-recertified and service-problem-posts jobs [in-process]
  - → `wkPush` Push delivery — push-deliver and push-inbox-drain jobs [in-process]
  - → `wkProductEventsJobs` Product-event jobs — product-events flush, prune and backfill jobs [in-process]
  - → `wkOpsExport` Ops export job — ops-export jobs [in-process]
  - → `wkInstanceMirror` Instance mirror job — instance-mirror-sync jobs [in-process]
  - → `wkPersonalAgent` Personal artifact agent — personal-agent-provision, -sweep, -wake, -digest and -deliver jobs [in-process]
  - → `wkWorkflowWatcher` Workflow watcher — workflow-sweep counts failures, workflow-watch explains and notifies [in-process]
  - → `wkSessionAnalysis` Session facet analysis — session-facets, session-topics, session-taxonomy-name, session-failure-issues, session-data-requests, session-topic-findings, skill-draft, route-compare, conversation-export and client-session projection [in-process]
  - → `apiInstanceAdmin` Instance admin and operations — analytics-rebuild materializes the BigQuery extract [in-process]
  - → `apiCollectionsApi` Collections and fact graph API — collections-purge runs the derived-table purge [in-process]
  - → `apiDataAppTables` Data app tables write-back — data-app-tables-rebuild runs the owed view rebuild [in-process]
  - → `apiCollectionsIngest` Collections ingestion — collections-purge re-ingests the file [in-process]
  - → `apiCollectionsIngest` Collections ingestion — collections-rebuild rebuilds a collection once for the table files waiting on it [in-process]
  - → `apiJiraConnector` Jira connector — jira-refresh updates \_meta; jira-org-refresh rebuilds organizations [in-process]
  - → `apiNotify` Notifications and operator mirrors — admin-queue-notifications, sharepoint-crawl-watch, telemetry-identity-watch and service-account-token-expiry [in-process]
  - → `appsRunner` apps-runner — data-app-jobs-due starts, polls, stops and removes App job containers [HTTP]
  - → `appsRunner` apps-runner — render-sweep checks the preview service's status and takes queued artifact preview screenshots, one at a time [HTTP]
  - → `wkSpPermissions` SharePoint permission store — sp-acl-walk, sp-membership-refresh [in-process]
  - → `wkSpFreshness` SharePoint freshness — sp-delta, sp-content-delta, sp-acl-refresh, sp-reconcile, sp-freshness-dispatch, sp-directory-delta [in-process]
  - → `apiArtifactsPreparedNumbers` Prepared numbers — artifacts-prepare (window, capacity, sweep) and artifacts-prepare-pair, one preparation at a time [in-process]
- Used by:
  - ← `apiAppFactory` App factory and process roles — Starts the worker loop when the worker role is enabled [in-process]
  - ← `apiAuthProviders` Sign-in providers — An Entra sign-in with a missing or stale Membership Snapshot marks it due now and queues the users part [job queue]
  - ← `apiManifest` Distribution and sync API — Queues data-refresh [job queue]
  - ← `apiJiraConnector` Jira connector — Queues a deduplicated jira-refresh [job queue]
  - ← `apiCollectionsApi` Collections and fact graph API — Queues collections-purge, corpus-extraction, facts and, for a walked drive, sp-delta and sp-content-delta jobs; a directory change notification records a directory read request and queues sp-directory-delta; an admin membership refresh marks Membership Snapshots due now and queues the users part [job queue]
  - ← `apiArtifactsLiveData` Artifacts live data — Queues artifacts-refresh [job queue]
  - ← `apiDataAppTables` Data app tables write-back — Queues data-app-tables-rebuild [job queue]
  - ← `apiInstanceAdmin` Instance admin and operations — Queues analytics-rebuild, knowledge-packaging and other registered kinds [job queue]
  - ← `apiOnboarding` Onboarding and self-service API — Refresh my access marks the caller's Membership Snapshot due now and queues the users part [job queue]
  - ← `apiInstanceMirror` Instance mirror routes — Queues manual runs and resets as instance-mirror-sync jobs [job queue]
  - ← `apiOpsExport` Ops export admin and provisioning — Queues the first run and manual runs as ops-export jobs [job queue]
  - ← `apiPeople` People API — A Correction Report and its decision queue admin-queue-notifications [job queue]
  - ← `apiBrainScore` Brain Score API — Queues brain-score-run after the admin confirms the price [job queue]
  - ← `gwAgentSessions` Agent sessions API — Queues an asynchronous response as an agent_response job, and an agent message as an agent-message-deliver job [job queue]
  - ← `wkOrchestrator` SyncOrchestrator — Queues analytics-rebuild when the BigQuery attach URL drifts [job queue]

##### Agent, support, voice and wallet jobs — `wkProductJobs`

*Component · Python*

Handlers for agent_run (a durable agent run on the agent lane, registered only on a process with a live ChatManager) and agent-job-sweep (registered on every worker); agent-schedule-result-post, which rechecks live owner authority and publishes a saved scheduled answer into the owner main conversation without inference, with the message, sequence, privacy and permanent receipt in one transaction, coalescing an identical explicit result and deferring while disabled or paused; agent-notify-sweep, which sends the Slack direct message with a conversation title and link that an unattended agent post queued in the same transaction, from a claim-fenced outbox, retrying once and leaving a note in the conversation when the send fails or Slack is not set up; agent-task-sweep, which settles the agent tasks whose run ended (a confirmed failure is retried a bounded number of times, an unknown outcome never, a run stopped by a pause goes back to the queue without a failure), starts the next queued task of each agent in a new durable run created with its claim in one transaction, and reminds and then expires an unanswered agent question after working days in the addressee's time zone (the owner is told and the task continues without the answer); support-sync retries of the support mirror; support-pull, which fetches the support tracker's changes for an instance the tracker cannot reach and stores the cursor and the results it owes the tracker after applying them; issue-triage, which assigns a new issue report its responder once, from the report's own triage state, and sends it to the support mirror only when that responder is the support tracker, or holds it for the answer-first Issue Connector instead, issue-triage-sweep, which queues the job again for a report waiting more than ten minutes and routes an answer hold past its deadline whose timeout job was lost, issue-answer-timeout, which routes a report its answer-first connector did not answer in time, issue-answer-route, which gives a report released from an answer hold its Needs you items or sends it to the support mirror, and issue-connector-maintenance, which hourly gives the Issue Connector feed's waiting events their positions and deletes events older than seven days; voice-call-post and voice-call-sweep summaries, which also reconcile workflow phone calls, and workflow-phone-call-result, which publishes the outcome, summary and quotes of one workflow phone call; wallet-reconcile and wallet-catalog-sync.

- Uses:
  - → `gwChatManager` ChatManager — Runs the agent turn on the live ChatManager [in-process]
  - → `apiNotify` Notifications and operator mirrors — Retries undelivered support reports and comments [in-process]
  - → `supportTracker` Support tracker — Fetches support changes for an instance the tracker cannot reach (support-pull) [HTTPS + shared secret]
  - → `apiIssues` Issue reports and support mirror — Applies fetched support changes through the receiver's code [in-process]
  - → `wkLlmClient` LLM extraction client — Voice-call summary [in-process]
  - → `apiWalletAccess` Paid access adapters — Reconciles purchased access [in-process]
  - → `appState` App state — agent_job_protocol, agent_runs, historical scheduled-result messages and receipts, the agent notify outbox, agent tasks and questions, issue_triage and issue_responder_moves, the Issue Connector feed events it numbers and purges, wallet and voice call rows [SQL]
  - → `evmChain` EVM chain (Base) — Reconciles purchases against the chain [JSON-RPC over HTTPS]
  - → `x402Network` x402 merchants and discovery — Refreshes the x402 discovery catalog [HTTPS]
  - → `apiWalletPayments` Agent wallet payments — Wallet reconcile, purchased-access notices and the x402 catalog sync [in-process]
  - → `apiVoice` Voice calls — Voice-call lifecycle, transcript and sweep [in-process]
  - → `gwAgentRuns` Agent runs — Agent job turns, the agent-job sweep and bounded historical scheduled-result delivery [in-process]
  - → `slack` Slack — Direct message with a conversation title and link for an unattended agent post [HTTPS]
- Used by:
  - ← `apiIssues` Issue reports and support mirror — Queues an issue-triage job with each new report while a rubric is on [job queue]
  - ← `apiWalletApi` Agent wallet API — Queues wallet-catalog-sync on demand [job queue]
  - ← `apiVoice` Voice calls — Queues the post-call summary and the sweep [job queue]
  - ← `gwAgentRuns` Agent runs — Queues agent_run jobs and bound background result publication at terminal close [job queue]
  - ← `wkRuntime` Job runtime — agent_run, agent-job-sweep, agent-schedule-result-post, support-sync, support-pull, issue-triage and its sweep, voice and wallet jobs [in-process]

##### Personal artifact agent — `wkPersonalAgent`

*Component · Python*

Autonomous wakes of each person's personal agent behind the personal_artifact_agent switch: personal-agent-provision creates the agent and its binding, personal-agent-sweep claims one durable batch of feed events per person (positions fixed at claim, one open batch each, wake and concurrency limits), personal-agent-wake runs a bounded Messages tool loop with server-side read tools evaluated as the owner without admin rights, a durable spend reservation before every model call and no write path to artifacts or rules, and finalizes dispositions, outbox, digest, notes, the agent run and the checkpoint in one transaction, personal-agent-digest composes the once-a-day digest per local date without a model call, personal-agent-deliver rechecks access and pause before an inbox, Slack, Telegram or Google Chat send and writes the inbox entry, or with agent conversations on a post into the person's main conversation with the personal agent, together with its claim on the mention or share notice in one transaction, and the sweep, whatever the switch, sends the standard notice for a mention or share no agent message covered within five minutes. Rules are written only by the interactive MCP tools in the API.

- Uses:
  - → `anthropic` Anthropic API — Wake tool loop on Claude with SDK retries off [HTTPS]
  - → `googleChat` Google Chat — Important agent messages as direct messages, idempotent per outbox row [HTTPS]
  - → `llmGateway` LLM gateway — Wake tool loop when chat runs on a gateway [HTTPS]
  - → `vertex` Google Vertex AI — Wake tool loop on Claude on Vertex with application default credentials [HTTPS]
  - → `apiLlmObservability` LLM observability and cost — One trace per wake model call [in-process]
  - → `apiArtifactsService` Artifacts service — Reads the event feed and artifact text, diffs, comments and versions as the owner without admin rights [in-process]
  - → `apiNotify` Notifications and operator mirrors — In-app notification of a message the agent decided to send, or the standard mention or share notice when no agent message covered it [in-process]
  - → `wkDeliveries` Outbound deliveries — Slack and Telegram sends of high-importance messages [in-process]
  - → `gwAgentRuns` Agent runs — Opens and closes the agent run of a wake [in-process]
  - → `apiStandingInstructions` Standing instructions — Reads the person's standing instructions for the wake's system prompt, copying the old rules in first [in-process]
  - → `appState` App state — personal_agents, batches, intents, outbox, digest items, digests, the disposition log, missed reports, notes, rules, the spend ledger and mention and share notices [SQL]
- Used by:
  - ← `wkRuntime` Job runtime — personal-agent-provision, -sweep, -wake, -digest and -deliver jobs [in-process]
  - ← `wkWorkflowWatcher` Workflow watcher — Reuses the personal agent binding, model policy, spend reservation and model client [in-process]

##### Workflow watcher — `wkWorkflowWatcher`

*Component · Python*

Per-owner watching of workflow runs behind the agent_workflows switch: the engine queues a watch item in the same transaction as a live root run reaching failed, blocked or outcome_unknown; the workflow-sweep job counts consecutive failed runs deterministically and pauses a workflow with reason failure_threshold at watch.max_failures (default 3, reset by a success or a resume) and queues one workflow-watch job per owner whose items are older than the personal-agent batch window; the job makes one tool-less Messages call on the owner personal agent budget with the runs as untrusted data, notifies the owner and active deputies once per batch through the inbox, and may save a draft version through the normal workflow update path after code checks that bindings, consents, trigger, budget and watch are unchanged and no new action contract appears. It never activates, approves, resumes, reruns or resolves anything. Postgres-only.

- Uses:
  - → `wkPersonalAgent` Personal artifact agent — Reuses the personal agent binding, model policy, spend reservation and model client [in-process]
  - → `anthropic` Anthropic API — One tool-less explanation call per owner batch [HTTPS]
  - → `vertex` Google Vertex AI — One tool-less explanation call per owner batch on Vertex [HTTPS]
  - → `apiLlmObservability` LLM observability and cost — One trace per explanation call [in-process]
  - → `apiNotify` Notifications and operator mirrors — One in-app notification per person and batch [in-process]
  - → `apiWorkflows` Workflows API — Validates and saves an inert draft version through the normal update path [in-process]
  - → `appState` App state — Watch items, the failure streak reset, workflow pause and deputy lookups [SQL]
- Used by:
  - ← `wkRuntime` Job runtime — workflow-sweep counts failures, workflow-watch explains and notifies [in-process]

##### Outbound deliveries — `wkDeliveries`

*Component · Python, HTTPS*

One SSRF-hardened, HMAC-signed webhook transport (resolve and pin before every send) for agent and artifact webhooks, plus the agent-job-deliveries outbox with exponential backoff, the workflow-event-deliveries outbox that sends a workflow owner's signed run events (started, waiting, finished; ids, states and counts only) to the one HTTPS address the owner set, queued in the same transaction as the run change, with the same backoff and an auto-disable after repeated failures, the service-problem-posts outbox that retries an admin alert post to the instance alert webhook with the same backoff until it is delivered, dead or no longer open, artifact watch digests and relays to Slack, Telegram, Google Chat and webhook channels, the notice and webhook deliveries to owners of artifacts that use a certified query that was certified again, mention delivery and expiry reminders (to Telegram, else Slack, else Google Chat). A user-supplied URL leaves the instance only through this transport.

- Uses:
  - → `webhookReceivers` Webhook receivers — HMAC-signed POST to an owner-registered URL, IP pinned after a public-address check [HTTPS]
  - → `slack` Slack — Artifact watch digests [HTTPS]
  - → `telegram` Telegram — Artifact watch digests [HTTPS]
  - → `googleChat` Google Chat — Artifact watch answers, and expiry reminders and notices as direct messages when Telegram and Slack do not reach the person [HTTPS]
  - → `smtpRelay` SMTP relay — Mention and expiry emails [SMTP]
  - → `apiNotify` Notifications and operator mirrors — In-app notifications for mentions, expiry, agent results and certified queries certified again [in-process]
  - → `appState` App state — Delivery outbox, watch channels and agent webhooks [SQL]
  - → `coordination` Coordination backend — Content-free background-result notice on the current owner's chat status channel after canonical commit [in-process or Redis]
  - → `gwAgentRuns` Agent runs — Starts an agent run for an agent watch channel [in-process]
  - → `apiArtifactsSharing` Artifacts sharing — Watch merge rules and share_notify email and chat sends [in-process]
- Used by:
  - ← `apiCatalog` Catalog and table metadata API — Certifying a query again queues the owner notices in the certify transaction [job queue]
  - ← `apiArtifactsService` Artifacts service — Owner change webhooks [job queue]
  - ← `apiArtifactsSharing` Artifacts sharing — Watch digests and relays [job queue]
  - ← `apiArtifactsSharing` Artifacts sharing — Sends grant and access-request notices to linked Telegram or Slack; delivers a watch channel's test [in-process]
  - ← `gwAgentRuns` Agent runs — Immediately queues eligible committed background-result delivery; the periodic sweep remains recovery [job queue]
  - ← `gwAgentRuns` Agent runs — Writes webhook and relay deliveries to the outbox when a job ends [job queue]
  - ← `wkRuntime` Job runtime — Webhook, artifact watch, mention, expiry, agent-job-deliveries, workflow-event-deliveries, certified-query-recertified and service-problem-posts jobs [in-process]
  - ← `wkPersonalAgent` Personal artifact agent — Slack and Telegram sends of high-importance messages [in-process]
  - ← `wkArtifactsJobs` Artifacts maintenance jobs — Pinned-IP transport for the telemetry export [in-process]

##### Push delivery — `wkPush`

*Component · Python, HTTPS*

The push-inbox-drain job (requested two seconds after an Inbox change, and every minute) turns pending Inbox notifications into ledger rows in one transaction that skips rows another drain holds, sums up a burst per phone, and queues a silent retract for pushed rows that were read, handled or deleted (recorded by a Postgres trigger). The push-deliver job: one APNs push notification per ledger row; an Inbox alert is re-rendered at send time from fixed phrases and the title of an artifact or workflow the person can open, never the row's own text. When an approval or question card closes, or a card alert was sent after its card closed, a retract row per device that got the alert sends a background push (priority 5, agnes_kind retract with request_id and chat_id) that removes the notification. At send time it reloads the device, the registering PAT, the user and the person's access to the session, then drops the alert if the binding generation changed, the PAT was revoked or expired, the card was answered or its deadline passed, or the person has the chat open on a screen that can answer it. Answer alerts to one device and session within 30 seconds coalesce. One HTTP/2 connection pool per environment signs ES256 provider tokens with the key from the vault (cached for 50 minutes). An unregistered response disables the binding only when newer than its registration; a rate limit or a server error is deferred without spending a job attempt. The claim, the 15-second-capped HTTP call and the settle run in one transaction that holds the device row lock, so a rebind waits for the send and a send never reaches a rebound binding; each claim writes a new claim token and only the holder's settle takes effect; a delivery claimed by a worker that then died is taken over after the job lease, and the push-maintenance job (every 5 minutes) queues a job for any delivery left without one and prunes ledger rows after 30 days.

- Uses:
  - → `apns` Apple Push Notification service — One push request per device, alert or silent retract, signed with an ES256 provider token from the instance's own vault copy of the team APNs key [HTTPS]
  - → `appState` App state — Devices, delivery ledger, pending Inbox notifications, artifacts, workflows and agents for access checks, PATs, sessions and the signing keys in the vault [SQL]
  - → `coordination` Coordination backend — Reads presence and pending-card markers [in-process or Redis]
- Used by:
  - ← `apiPushDevices` Push devices and notification queue — Queues a push-deliver job per device [job queue]
  - ← `apiNotify` Notifications and operator mirrors — Requests a push-inbox-drain job after an Inbox change [job queue]
  - ← `wkRuntime` Job runtime — push-deliver and push-inbox-drain jobs [in-process]

##### Product-event jobs — `wkProductEventsJobs`

*Component · Python*

The four product-events worker jobs. product-events-flush claims a batch from the outbox and POSTs it as JSON to the receiver the operator configured (https only, SSRF-guarded, no redirects, backoff, paused after five exhausted batches with one probe an hour); product-events-prune deletes events past retention_days; product-events-unfinished-turns records a chat.answer_ended with outcome not_answered for every chat turn asked more than 30 minutes ago that never produced an answer; product-events-backfill rebuilds events from history that predates the day reporting was turned on, under the same deterministic event_id so a re-run adds nothing. The switch gates delivery as well as recording. With no receiver endpoint set, the ops export job delivers the outbox instead.

- Uses:
  - → `usageReceiver` Usage receiver — Product events as JSON batches [HTTPS]
  - → `appState` App state — Claims, sends and prunes the outbox [SQL]
  - → `apiConfig` Runtime configuration, switches and secrets — The switch, the settings and the receiver's vault secrets [in-process]
- Used by:
  - ← `wkRuntime` Job runtime — product-events flush, prune and backfill jobs [in-process]

##### Instance mirror job — `wkInstanceMirror`

*Component · Python, HTTPS*

The instance-mirror-sync worker job, enqueued by the scheduler every instance_mirror.interval_minutes once a source address and its token are set. Under an advisory lock it pages each kind of root row from the source's export from its cursor, fetches the rows' children, maps people by email (creating missing people through the first sign-in path), groups by name (creating missing ones empty), agents by owner and name and domains by slug, and upserts each page in one transaction, marking every copy with the source's instance id. Once a day it deletes copies the source no longer lists; a reset deletes every copy and copies again. Every Brain step that calls a model or reaches a person skips marked rows unless an admin released them as a sample.

- Uses:
  - → `peerAgnes` Peer Agnes instance — Pages finished sessions and Brain rows from the source's export [HTTPS + scoped service account token]
  - → `appState` App state — Upserts marked copies; cursors, the person map, run reports and released samples; deletes copies on reconcile and reset [SQL]
  - → `apiConfig` Runtime configuration, switches and secrets — The source address, interval and kinds; the source token in the vault [in-process]
- Used by:
  - ← `wkRuntime` Job runtime — instance-mirror-sync jobs [in-process]

##### Ops export job — `wkOpsExport`

*Component · Python*

The ops-export worker job, enqueued hourly by the scheduler once an instance is provisioned. A durable claim on the state row keeps two runs from overlapping and a slug recorded at provisioning must match the overlay's. A due-check (interval, slug jitter, 1 to 12 hour backoff after a failure) decides whether to run; a run reads the ops\_\* views with the application's database rights, asks the Storage API for each destination table's columns and primary key, deletes this instance's recent days from the daily tables, and uploads one gzipped CSV of every column per table to the Storage import service (https only, a keboola.com or keboola.cloud host, pinned public IP, no redirects). While product events are on and no receiver endpoint is set, a run also drains the product-events outbox into the table agnes_event: it claims a batch, uploads it, and marks the rows sent only after the import succeeded. A watermark per table keeps one failing table from stopping the others; every outcome is a structured log line.

- Uses:
  - → `keboola` Keboola — Table description, row deletes and gzipped CSV uploads of the operating aggregates [Storage API and import service, HTTPS]
  - → `appState` App state — Reads the ops\_\* views; run state and per-table watermarks; claims and marks the product-events outbox [SQL]
  - → `apiConfig` Runtime configuration, switches and secrets — The switch, the settings and the Storage token in the vault [in-process]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Pinned public address and no redirects on every Storage request [in-process]
- Used by:
  - ← `wkRuntime` Job runtime — ops-export jobs [in-process]

#### Data path

##### Keboola connector — `wkKeboola`

*Component · Python, DuckDB Keboola extension*

Pulls registered Keboola Storage tables into extracts/keboola: DuckDB extension ATTACH first, Storage API exports with signed-URL slice downloads as the fallback, skipping tables unchanged upstream and merging incremental and partitioned tables. Every output is published atomically; the Storage API clients refuse an endpoint that differs from an operator-configured Keboola endpoint pin, and with no pin any stack URL is accepted.

- Uses:
  - → `keboola` Keboola — Attaches the project and copies tables to parquet [DuckDB Keboola extension]
  - → `keboola` Keboola — Export jobs, table metadata and change detection; signed-URL slice downloads [Storage API, HTTPS]
  - → `extracts` Extracts tree — extract.duckdb (\_meta and views) and data/\*.parquet via atomic publish [File]
  - → `wkExtractContract` Extract contract and remote-attach gate — Atomic parquet publish; disarms an orphaned \_remote_attach [in-process]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Endpoint pin in the Storage API clients; config-secret allowlist [in-process]
  - → `appState` App state — table_registry, source_connections and connection secrets; sync_state [SQL]
- Used by:
  - ← `oneShotExtract` One-shot extract — Runs the extractor's standalone entry point [in-process]
  - ← `apiDuckdbSessions` DuckDB and DuckLake sessions — Per-connection attach token [in-process]
  - ← `apiManifest` Distribution and sync API — data-refresh runs the extractor in a subprocess and checks upstream change times [in-process]
  - ← `apiInstanceAdmin` Instance admin and operations — Discovery, test-connection and the remote extract rebuild on register [in-process]
  - ← `wkOrchestrator` SyncOrchestrator — Connection-scoped attach token on replay [in-process]

##### BigQuery connector — `wkBigQuery`

*Component · Python, DuckDB BigQuery extension*

The single entry point for BigQuery: config and credentials (key file, ADC through the metadata server, per-user delegated OAuth), DuckDB BigQuery sessions, dry-run cost estimates, job labels and metadata. The extractor writes remote views for remote rows and materializes registered SQL to data/\*.parquet under the per-materialize byte budget; the api role loads the same package for remote queries, so a change here changes query-time behaviour too.

- Uses:
  - → `bigquery` Google BigQuery — Attaches datasets and creates remote views [DuckDB BigQuery extension]
  - → `bigquery` Google BigQuery — Dry-run estimates and labelled Storage Read and jobs API reads [google-cloud-bigquery]
  - → `gcp` Google Cloud — ADC access token from the metadata server when no key file is set [HTTP]
  - → `apiSourceAccess` BigQuery enforcement modes — Per-user delegated credentials for passthrough reads [in-process]
  - → `extracts` Extracts tree — extract.duckdb remote views and materialized data/\*.parquet [File]
  - → `appState` App state — bq_metadata_cache and table_registry [SQL]
  - → `wkExtractContract` Extract contract and remote-attach gate — Atomic publish, connection resolution and \_remote_attach disarm [in-process]
- Used by:
  - ← `apiDuckdbSessions` DuckDB and DuckLake sessions — Attach URL, metadata token and session settings for per-read re-attach [in-process]
  - ← `apiRemoteEngines` Remote engines — BigQuery client and credentials [in-process]
  - ← `apiCatalog` Catalog and table metadata API — Labelled snapshot scans and metadata refresh [in-process]
  - ← `apiManifest` Distribution and sync API — data-refresh materializes registered BigQuery SQL [in-process]
  - ← `apiInstanceAdmin` Instance admin and operations — Discovery and test-connection [in-process]
  - ← `wkOrchestrator` SyncOrchestrator — Metadata token, attach URL and rebuild_from_registry on attach drift [in-process]

##### Databricks connector — `wkDatabricks`

*Component · Python, Statement Execution API*

A Statement Execution API client with no SDK: materializes registered SQL to parquet, runs per-query remote execution under byte_limit, binds policy parameters, probes connectivity and can ATTACH Unity Catalog (experimental). A capped remote result is refused, never returned short; the client enforces an operator-configured Databricks endpoint pin and discovery checks the ATTACH host allowlist, and with neither configured any host is accepted.

- Uses:
  - → `databricks` Databricks — Runs registered SQL and fetches Arrow results [Statement Execution API]
  - → `databricks` Databricks — Optional Unity Catalog ATTACH for local joins [DuckDB uc_catalog]
  - → `extracts` Extracts tree — data/\*.parquet and extract.duckdb remote views [File]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Host allowlist check before a token is sent [in-process]
  - → `appState` App state — table_registry and source_connections [SQL]
  - → `wkExtractContract` Extract contract and remote-attach gate — Atomic publish, connection resolution and \_remote_attach disarm [in-process]
- Used by:
  - ← `apiDuckdbSessions` DuckDB and DuckLake sessions — attach_unity_catalog [in-process]
  - ← `apiQuery` Query API — Guardrails, native rewrite and execution of Databricks remote statements [in-process]
  - ← `apiCatalog` Catalog and table metadata API — Remote schema and scan [in-process]
  - ← `apiManifest` Distribution and sync API — data-refresh materializes registered SQL on the warehouse [in-process]
  - ← `apiInstanceAdmin` Instance admin and operations — Discovery and extract init on register [in-process]
  - ← `wkOrchestrator` SyncOrchestrator — attach_unity_catalog on replay [in-process]

##### Snowflake connector — `wkSnowflake`

*Component · Python, DuckDB Snowflake extension*

Connects through DuckDB's snowflake community extension to ATTACH accounts for remote rows, materialize registered SQL to parquet, browse the catalog and read remote columns. A host outside the ATTACH host allowlist is refused before the secret is created; with no allowlist configured any host passes.

- Uses:
  - → `snowflake` Snowflake — Attaches the account and runs materialized SQL [DuckDB Snowflake extension]
  - → `extracts` Extracts tree — data/\*.parquet and extract.duckdb views [File]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Host allowlist check before the secret is created [in-process]
  - → `appState` App state — Connection secrets and table_registry [SQL]
  - → `wkExtractContract` Extract contract and remote-attach gate — Atomic publish, connection resolution and \_remote_attach disarm [in-process]
- Used by:
  - ← `apiDuckdbSessions` DuckDB and DuckLake sessions — attach_snowflake and the ADBC driver install [in-process]
  - ← `apiCatalog` Catalog and table metadata API — Remote schema [in-process]
  - ← `apiManifest` Distribution and sync API — data-refresh materializes registered Snowflake SQL [in-process]
  - ← `apiInstanceAdmin` Instance admin and operations — Discovery and extract init on register [in-process]
  - ← `wkOrchestrator` SyncOrchestrator — attach_snowflake, the ADBC driver and the connection token on replay [in-process]

##### Claude Enterprise connector — `wkClaudeEnterprise`

*Component · Python, httpx*

Pulls daily per-user token usage and engagement from the Claude Enterprise Analytics API on the sync schedule, re-pulls a trailing window because figures are revised, and materializes both to parquet. Reads the key from the connection vault slot; never ingests prompt content.

- Uses:
  - → `claudeAnalytics` Claude Enterprise Analytics API — Reads daily per-user usage and engagement [HTTPS REST]
  - → `extracts` Extracts tree — data/\*.parquet and extract.duckdb views [File]
  - → `appState` App state — Connection secrets and table_registry [SQL]
  - → `wkExtractContract` Extract contract and remote-attach gate — Atomic publish and connection resolution [in-process]

##### Scheduled document sync — `wkDriveSync`

*Component · Python, LangChain, httpx*

The document-source-sync job checks due Google Drive and Confluence Cloud service-account connections. Each source verifies its configured scope, lists documents with pagination, and prepares page or document text for Collections ingestion. A failed inventory preserves existing documents. A mass removal requires confirmation. Credentials come from the connection vault on every run.

- Uses:
  - → `googleDrive` Google Drive — Lists a folder and exports its Google Docs as text [HTTPS REST]
  - → `confluenceCloud` Confluence Cloud — Reads the configured space and its pages through the Atlassian API gateway [HTTPS REST]
  - → `apiCollectionsIngest` Collections ingestion — Ingests prepared documents with original source links [in-process]
  - → `apiCollectionsApi` Collections and fact graph API — Purges documents removed from their source scope [in-process]
  - → `appState` App state — Connection state, service credentials and document mappings [SQL]

##### SyncOrchestrator — `wkOrchestrator`

*Component · Python, DuckDB*

Scans /data/extracts, validates every source and table identifier, ATTACHes each extract.duckdb and either rebuilds server.duckdb and swaps it atomically (legacy) or copy-ingests into DuckLake, always under rebuild_mutex() (an in-process lock plus a Postgres advisory lease). Also holds the sync_state key resolver and the sync_schedule evaluator.

- Uses:
  - → `extracts` Extracts tree — Scans and attaches every extract.duckdb read-only; hashes parquet parts [DuckDB]
  - → `analytics` Analytics plane — Rebuilds master views, or copy-ingests into DuckLake [DuckDB / DuckLake]
  - → `appState` App state — sync_state, view ownership and the rebuild advisory lease [SQL]
  - → `wkExtractContract` Extract contract and remote-attach gate — Gates \_remote_attach replay on registered remote rows [in-process]
  - → `apiDuckdbSessions` DuckDB and DuckLake sessions — Takes the DuckLake writer singleton [in-process]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Extension, token and attach-host allowlists [in-process]
  - → `bigquery` Google BigQuery — Replays the BigQuery \_remote_attach during a rebuild [DuckDB BigQuery extension]
  - → `keboola` Keboola — Replays the Keboola \_remote_attach [DuckDB Keboola extension]
  - → `snowflake` Snowflake — Replays the Snowflake \_remote_attach [DuckDB Snowflake extension]
  - → `databricks` Databricks — Replays the Unity Catalog \_remote_attach [DuckDB uc_catalog]
  - → `duckdbExtensions` DuckDB extension repository — Installs community extensions named by \_remote_attach [HTTPS]
  - → `wkBigQuery` BigQuery connector — Metadata token, attach URL and rebuild_from_registry on attach drift [in-process]
  - → `wkSnowflake` Snowflake connector — attach_snowflake, the ADBC driver and the connection token on replay [in-process]
  - → `wkDatabricks` Databricks connector — attach_unity_catalog on replay [in-process]
  - → `wkKeboola` Keboola connector — Connection-scoped attach token on replay [in-process]
  - → `wkRuntime` Job runtime — Queues analytics-rebuild when the BigQuery attach URL drifts [job queue]
- Used by:
  - ← `oneShotExtract` One-shot extract — Runs one rebuild [in-process]
  - ← `apiAppFactory` App factory and process roles — Rebuilds master views before serving when AGNES_REBUILD_ON_BOOT is set and the process holds the worker role [in-process]
  - ← `apiManifest` Distribution and sync API — data-refresh rebuilds master views after extraction [in-process]
  - ← `apiCollectionsApi` Collections and fact graph API — Rebuilds the collection source after a purge [in-process]
  - ← `apiCollectionsIngest` Collections ingestion — Rebuilds the collection's source after a tabular ingest [in-process]
  - ← `apiDataAppTables` Data app tables write-back — Rebuilds the source a write left owed [in-process]
  - ← `apiInstanceAdmin` Instance admin and operations — Rebuilds the master views in the request after a remote Keboola row is registered, in every role; after a BigQuery materialization only when this process holds the worker role [in-process]
  - ← `wkRuntime` Job runtime — analytics-rebuild, analytics-migrate, jira-refresh, ducklake-maintenance [in-process]

##### Extract contract and remote-attach gate — `wkExtractContract`

*Component · Python, DuckDB*

Helpers every writer of the extract.duckdb contract uses: atomic parquet publish (temp file plus os.replace, so no reader sees a partial file), per-type validation of source_connections config, table-to-connection resolution, the gate deciding which sources may replay \_remote_attach, and cleanup of orphaned \_remote_attach rows.

- Uses:
  - → `extracts` Extracts tree — Publishes parquet atomically; removes orphaned \_remote_attach rows [File]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Pins and normalizes connection endpoints [in-process]
  - → `appState` App state — source_connections, connection secrets and remote table_registry rows [SQL]
- Used by:
  - ← `apiDuckdbSessions` DuckDB and DuckLake sessions — Replays \_remote_attach only for registered remote sources [in-process]
  - ← `apiDataAppTables` Data app tables write-back — Atomic publish [in-process]
  - ← `wkKeboola` Keboola connector — Atomic parquet publish; disarms an orphaned \_remote_attach [in-process]
  - ← `wkBigQuery` BigQuery connector — Atomic publish, connection resolution and \_remote_attach disarm [in-process]
  - ← `wkDatabricks` Databricks connector — Atomic publish, connection resolution and \_remote_attach disarm [in-process]
  - ← `wkSnowflake` Snowflake connector — Atomic publish, connection resolution and \_remote_attach disarm [in-process]
  - ← `wkClaudeEnterprise` Claude Enterprise connector — Atomic publish and connection resolution [in-process]
  - ← `wkOrchestrator` SyncOrchestrator — Gates \_remote_attach replay on registered remote rows [in-process]

##### Data profiler — `wkProfiler`

*Component · Python, DuckDB*

Per-table and per-column statistics, alerts and sample rows over the extracts tree, profiled one table per fresh subprocess during data-refresh so a large table cannot exhaust the process; the generic JSON-over-stdin subprocess runner it shares with JSON Schema evaluation; and the prompt and parse core of agnes admin autodoc-tables.

- Uses:
  - → `extracts` Extracts tree — read_parquet over data/\*.parquet [DuckDB]
  - → `appState` App state — Reads the metric-to-table map [SQL]
- Used by:
  - ← `apiCatalog` Catalog and table metadata API — Re-profiles a table on demand [in-process]
  - ← `apiManifest` Distribution and sync API — data-refresh profiles each synced table in a profiler subprocess [subprocess]
  - ← `gwAgentRuns` Agent runs — Evaluates untrusted JSON Schemas in the JSON-over-stdin subprocess runner [in-process]
  - ← `cliAdminData` Admin commands for data, access and the instance — agnes admin autodoc-tables prompt and parse core [in-process]

##### Object store and distribution mirror — `wkMirror`

*Component · Python, S3*

The vendor-neutral ObjectStore protocol with one S3-compatible implementation, and the \_mirrored.json marker index the manifest trusts before it issues a signed URL. Resolves to none, meaning app-served downloads, when signed URLs are off or no bucket is configured; it never fails a manifest build.

- Uses:
  - → `objectStore` Object store — Uploads changed parquet, reads and presigns objects, maintains \_mirrored.json [S3]
  - → `extracts` Extracts tree — Reads the parquet the manifest already serves [File]
  - → `apiConfig` Runtime configuration, switches and secrets — Distribution bucket and signed-URL mode [in-process]
- Used by:
  - ← `apiManifest` Distribution and sync API — Reads the cached \_mirrored.json index before signing a URL [in-process]
  - ← `apiArtifactsBlobStore` Artifacts blob store — ObjectStore interface and S3 client [in-process]
  - ← `wkRuntime` Job runtime — distribution-mirror after every successful data-refresh [in-process]

#### Document path

##### SharePoint crawler — `wkCrawler`

*Component · Python, Microsoft Graph*

The SharePoint document pipeline: per-drive Graph delta crawl with persisted delta links, shard planning, conversion and anonymization of each file in a memory-capped child process, ingest into corpus tables, change-notification subscriptions and completeness checks. Also mirrors item permissions into source-scoped groups and collection grants. A document that cannot be anonymized is never ingested raw, and under-sharing is surfaced, never granted silently. When the sharepoint.label_filter setting is on, it reads the Purview sensitivity label of each new or changed file before the download, skips a file carrying an excluded label, removes a stored copy and records every reading (item and label ids only) for an admin overview.

- Uses:
  - → `sharepoint` Microsoft SharePoint — Delta crawl, item download, permissions and change subscriptions [Microsoft Graph]
  - → `entra` Microsoft Entra ID — App-only token with certificate credentials [HTTPS]
  - → `wkConvert` Document conversion — Converts each file to markdown [in-process]
  - → `wkAnonymize` Anonymization — Anonymizes markdown before ingest [in-process]
  - → `apiCollectionsIngest` Collections ingestion — Ingests the converted document [in-process]
  - → `wkFacts` Fact extraction — Starts the facts pass after a crawl [in-process]
  - → `apiGrants` Grant resolution — One naming rule for mirrored Entra groups [in-process]
  - → `appState` App state — corpus_files, extraction_runs, connection state, mirrored groups and grants, sensitivity-label observations [SQL]
  - → `stateDisk` Instance data disk — Per-connection state files on the frozen DuckDB backend [File]
  - → `apiCollectionsApi` Collections and fact graph API — Upserts and purges corpus file rows and sweeps fact orphans [in-process]
  - → `apiSharepointAccess` SharePoint read scope — Authorizes folder ACL roots and filters per-caller reindex outcomes [in-process]
  - → `coordination` Coordination backend — Folder reindex Graph calls share the resource-unit budget once a permission walk has started [in-process or Redis]
  - → `wkSpPermissions` SharePoint permission store — Folder reindex hides a rewritten file's ACL Binding and writes it back unverified, requesting an sp-delta run [in-process]
- Used by:
  - ← `apiCollectionsApi` Collections and fact graph API — Graph client, subscriptions, shard preview and the source ACL ingest gate [in-process]
  - ← `wkRuntime` Job runtime — corpus-extraction, folder reindex, ACL sync [in-process]
  - ← `wkSpFreshness` SharePoint freshness — Corpus ingest and purge of changed content, Graph transport [in-process]

##### SharePoint permission store — `wkSpPermissions`

*Component · Python, Microsoft Graph, SharePoint REST*

Admin-started permission walk per drive: one Graph delta listing with the sharing Prefer values, /permissions of every item with its own permissions through $batch with per-sub-request retry, a mapper from permission entries to principals, and one commit of ACL Sets and ACL Bindings fenced on the drive lease. A self-chaining job keeps Membership Snapshots of signed-in Entra users and SharePoint site groups; a person an admin marks due now goes before everyone due on schedule, the users part asks for the next due person before each one and records the start of each attempt before its Graph calls, and it runs one at a time per connection under its own lease, not the slot shared with walks; in the document read model walks and other access reads use 90 % of the resource-unit budget so a tenth stays free for it. Every Graph and SharePoint REST call goes through one transport and a per-tenant resource-unit limiter. In the document read model the SharePoint read scope reads the store; a committed walk or membership refresh publishes an invalidation of its cache.

- Uses:
  - → `sharepoint` Microsoft SharePoint — Drive listing, item permissions, site groups and role definitions [Microsoft Graph, SharePoint REST]
  - → `entra` Microsoft Entra ID — App-only tokens; users' transitive groups, owned groups and account state [Microsoft Graph]
  - → `appState` App state — ACL Sets, ACL Bindings, drive leases, Membership Snapshots and their due-now marks [SQL]
  - → `coordination` Coordination backend — Publishes sp-readability-invalidate after a walk or membership refresh; holds the per-connection users-refresh lease [in-process or Redis]
- Used by:
  - ← `wkRuntime` Job runtime — sp-acl-walk, sp-membership-refresh [in-process]
  - ← `wkSpFreshness` SharePoint freshness — Permission reads, mapper and the fenced commit of ACL Sets and ACL Bindings [in-process]
  - ← `wkCrawler` SharePoint crawler — Folder reindex hides a rewritten file's ACL Binding and writes it back unverified, requesting an sp-delta run [in-process]

##### SharePoint freshness — `wkSpFreshness`

*Component · Python, Microsoft Graph*

Keeps a drive whose permissions have been read current. A change notification or the 5-minute dispatcher bumps the drive's requested generation, and a change notification also queues a refresh of the drive's site groups, at most one per site every 30 seconds; sp-delta reads the drive's Graph delta and applies permission changes through the ACL Set and ACL Binding store, sp-content-delta applies content changes to the corpus (honouring excluded subtrees by item ancestry) and stores the drive's folder tree, sp-acl-refresh re-reads the permissions of known ACL Sets when a delta answers 410 or an admin asks, and sp-reconcile re-checks every drive every few hours. A 410 starts a background permission re-walk while content keeps flowing. Reads are fenced on the drive lease and a completed generation; a connection's webhook secret lives in the vault once its first walk is done. In the document read model the dispatcher also starts Membership Change Tracking: sp-directory-delta reads the tenant's group and user delta feeds and marks each linked person affected due 30 seconds later, storing the marks and the cursor in one transaction; a 403 turns the feed off for an hour and a lost cursor marks everyone due. The same job keeps the connection's /groups and /users change notification subscriptions: creates them, renews them before expiry or after a reauthorization notice, re-creates them after a secret rotation, deletes leftover directory subscriptions of the connection, and the dispatcher removes them when the document read model is off.

- Uses:
  - → `sharepoint` Microsoft SharePoint — Drive delta, item permissions and change subscriptions [Microsoft Graph]
  - → `wkSpPermissions` SharePoint permission store — Permission reads, mapper and the fenced commit of ACL Sets and ACL Bindings [in-process]
  - → `wkCrawler` SharePoint crawler — Corpus ingest and purge of changed content, Graph transport [in-process]
  - → `entra` Microsoft Entra ID — Directory delta of groups and users (Membership Change Tracking), members of a changed group; /groups and /users change notification subscriptions [Microsoft Graph]
  - → `appState` App state — Drive generations, delta cursors, folder tree, ACL Sets, ACL Bindings and corpus_files; directory delta cursors and due-now marks on Membership Snapshots; the webhook secret in the vault [SQL]
  - → `coordination` Coordination backend — Publishes sp-readability-invalidate after a permission delta, refresh or reconcile [in-process or Redis]
- Used by:
  - ← `wkRuntime` Job runtime — sp-delta, sp-content-delta, sp-acl-refresh, sp-reconcile, sp-freshness-dispatch, sp-directory-delta [in-process]

##### Document source synchronization — `wkDocumentSources`

*Component · Python, HTTPS, PostgreSQL*

Worker jobs reconcile an approved source scope in the identity of one bound reader. A publication points to indexed file revisions, expires after a bounded interval and is withdrawn on credential or connection changes. Delegated SharePoint reads also bind the current Entra identity and original scope policy. Supported workbooks retain typed cell evidence. Native text can retain literal spans from an operator-approved Reviewed Evidence Manifest on the data volume. Both forms of evidence are bound to the readable revision.

- Uses:
  - → `sharepoint` Microsoft SharePoint — Reads the bound reader’s approved folder, file revisions and content [Microsoft Graph]
  - → `entra` Microsoft Entra ID — Exchanges a delegated refresh token and verifies its reader and tenant [OAuth 2.0, Microsoft Graph]
  - → `googleDrive` Google Drive — Reads a delegated reader’s Google Drive inventory, file versions and exports [HTTPS]
  - → `confluenceCloud` Confluence Cloud — Reads a delegated reader’s pages and attachment revisions [HTTPS]
  - → `domino` HCL Domino — Reads a delegated reader’s authorized view, notes and attachments [HTTPS]
  - → `wkConvert` Document conversion — Prepares authorized documents and attachments [in-process]
  - → `apiCollectionsIngest` Collections ingestion — Indexes prepared document projections [in-process]
  - → `appState` App state — Reads scoped vault secrets and publishes revision-bound reader access [SQL]
- Used by:
  - ← `wkRuntime` Job runtime — Runs delegated reader refresh jobs [in-process]

##### Document conversion — `wkConvert`

*Component · Python*

The one document-to-markdown converter behind every ingest path: Docling or markitdown for Office, LibreOffice resave for legacy formats, pypdfium2 with heading and table reconstruction for PDF, page-selective offline Docling OCR for selected scopes and vision OCR for legacy scan paths, vision transcription for images. It reports a deterministic error class rather than emitting wrong structure.

- Uses:
  - → `documentOcrRunner` Optional document OCR runner — Sends authorized PDF bytes and selected page numbers for optional instance-local CPU OCR [Unix socket]
  - → `anthropic` Anthropic API — Scan OCR and image transcription [HTTPS]
  - → `vertex` Google Vertex AI — Scan OCR and image transcription on Vertex [HTTPS]
  - → `wkAnonymize` Anonymization — Builds its LLM client through the anonymization client factory [in-process]
  - → `wkLlmClient` LLM extraction client — Model tier and Vertex settings for scan OCR and vision [in-process]
  - → `wkFacts` Fact extraction — Classifies and records provider rate-limit conditions [in-process]
- Used by:
  - ← `apiCollectionsIngest` Collections ingestion — Text extraction [in-process]
  - ← `gwFileIntake` File intake and previews — Converts a deck to PDF with LibreOffice [in-process]
  - ← `wkDocumentSources` Document source synchronization — Prepares authorized documents and attachments [in-process]
  - ← `documentOcrRunner` Optional document OCR runner — Produces digest-bound staged OCR results for offline batches [File]
  - ← `wkCrawler` SharePoint crawler — Converts each file to markdown [in-process]

##### Anonymization — `wkAnonymize`

*Component · Python*

Deterministic regex tier plus an optional LLM entity-recognition tier that replace entities with per-instance HMAC pseudonyms and unified aliases. The key is an operator-set environment variable when present (named by extraction.anonymization.hmac_key_env and checked against an allowlist), otherwise the vault row anonymization/hmac_key, provisioned once with an audit row; with a self-hosted detector configured, documents never fall back to a cloud model.

- Uses:
  - → `anthropic` Anthropic API — LLM entity detection [HTTPS]
  - → `vertex` Google Vertex AI — LLM entity detection on Vertex [HTTPS]
  - → `openaiCompat` OpenAI-compatible endpoint — Self-hosted detector endpoint [HTTPS]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Detector host and key allowlists [in-process]
  - → `apiAudit` Audit log — Audit row when the key is provisioned [in-process]
  - → `appState` App state — Reads or provisions the anonymization/hmac_key vault row [SQL]
- Used by:
  - ← `apiPolicies` Table access policies — agnes_hmac keyed by the instance anonymization key [in-process]
  - ← `apiLlmObservability` LLM observability and cost — Anonymizes exported content [in-process]
  - ← `wkCrawler` SharePoint crawler — Anonymizes markdown before ingest [in-process]
  - ← `wkConvert` Document conversion — Builds its LLM client through the anonymization client factory [in-process]
  - ← `wkFacts` Fact extraction — Builds its LLM client and retry classification through the anonymization client factory [in-process]
  - ← `wkMemoryCapture` Corporate memory capture — Redacts contact details before storing [in-process]

##### Fact extraction — `wkFacts`

*Component · Python, LLM*

The LLM stage after a crawl: each document is read once with one system prompt plus the instance ontology, over synchronous calls or Anthropic Message Batches. Results go through the same facts ingest core as the HTTP route, so audience validation and the orphan sweep cannot differ.

- Uses:
  - → `anthropic` Anthropic API — Per-document extraction; Message Batches for bulk passes [HTTPS]
  - → `vertex` Google Vertex AI — Synchronous extraction with per-connection region pinning [HTTPS]
  - → `wkLlmClient` LLM extraction client — Model tier and Vertex settings [in-process]
  - → `apiCollectionsApi` Collections and fact graph API — Ships facts through the facts ingest core [in-process]
  - → `appState` App state — Graph facts, the LLM response cache and per-connection facts state [SQL]
  - → `wkAnonymize` Anonymization — Builds its LLM client and retry classification through the anonymization client factory [in-process]
- Used by:
  - ← `apiCollectionsApi` Collections and fact graph API — Ontology builder impact: documents already read and their cost estimate [in-process]
  - ← `wkRuntime` Job runtime — sharepoint-facts-extraction [in-process]
  - ← `wkCrawler` SharePoint crawler — Starts the facts pass after a crawl [in-process]
  - ← `wkConvert` Document conversion — Classifies and records provider rate-limit conditions [in-process]

##### LLM extraction client — `wkLlmClient`

*Component · Python*

A provider-agnostic structured-extraction client built from the instance ai block: Anthropic json_schema, Claude on Vertex, or any OpenAI-compatible endpoint with a json_schema to json_object to prompt-JSON fallback, plus deadlines and tracing. The api, worker and gateway all use it, so an interface change ripples across every role.

- Uses:
  - → `anthropic` Anthropic API — Structured extraction [HTTPS]
  - → `vertex` Google Vertex AI — Claude on Vertex with application default credentials [HTTPS]
  - → `openaiCompat` OpenAI-compatible endpoint — Structured output with progressive fallback [HTTPS]
  - → `geminiApi` Google Gemini API — Gemini models on the in-process runtime, with the AI key or a named provider's key [HTTPS]
  - → `openaiApi` OpenAI API — OpenAI models on the in-process runtime, with the AI key or a named provider's key [HTTPS]
  - → `appState` App state — Reads the AI key and each named provider's key from system_secrets [SQL]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Base-URL host allowlist [in-process]
  - → `apiLlmObservability` LLM observability and cost — One trace per call [in-process]
- Used by:
  - ← `apiCollectionsApi` Collections and fact graph API — Ontology drafting [in-process]
  - ← `apiBuilders` Builder assistants — Builder turn on the configured provider [in-process]
  - ← `apiStandingInstructions` Standing instructions — Reads the person's own message with a small model to find the instruction [in-process]
  - ← `apiArtifacts` Artifacts API — Editor assistant turn on the configured provider [in-process]
  - ← `apiArtifactsService` Artifacts service — Drafts decision suggestions [in-process]
  - ← `apiStore` Store guardrails — LLM security review and craft review [in-process]
  - ← `apiUsage` Usage and sessions admin API — Telemetry ask and facet-model resolution [in-process]
  - ← `apiSessionPipeline` Session pipeline — Verification and facet extraction [in-process]
  - ← `apiWalletPayments` Agent wallet payments — Purchase-intent consistency check [in-process]
  - ← `gwGuardRailGate` Guard-rail decision function — Judges a use and drafts invitation guard rails on the instance's own model [in-process]
  - ← `wkProductJobs` Agent, support, voice and wallet jobs — Voice-call summary [in-process]
  - ← `wkConvert` Document conversion — Model tier and Vertex settings for scan OCR and vision [in-process]
  - ← `wkFacts` Fact extraction — Model tier and Vertex settings [in-process]
  - ← `wkMemoryCapture` Corporate memory capture — Signal extraction and improvement proposals [in-process]
  - ← `wkSessionAnalysis` Session facet analysis — Facet extraction, Conversation Topic naming, skill drafting and route comparison [in-process]
  - ← `wkKnowledgePackaging` Knowledge packaging and digests — Digest regeneration [in-process]
  - ← `wkBrainPages` Brain pages — Subject assignment, page writing and sentence checking, comment classification and the on-demand audit [in-process]
  - ← `wkArtifactsJobs` Artifacts maintenance jobs — Summary and code-review prompts [in-process]
  - ← `wkBrainScore` Brain Score runs — Reads an Expected answer into checks, judges an answer and diagnoses a miss, labelled brain_score in the ledger [in-process]
  - ← `cliAdminData` Admin commands for data, access and the instance — agnes admin autodoc generates table descriptions [in-process]

#### Content and analytics

##### Indicator evaluation — `wkMonitoring`

*Component · Python, LLM*

A due-set sweep first reconciles Home pins and admits scheduled evaluations; a fenced job reads metric, published Artifact or governed personal Usage numbers and audience-approved context, then runs the selected agent through an isolated read-only tools runtime without personal history, files or external tools. Atomically publishes observations, evidence and continuing findings after current source and audience checks; stale or unavailable input cannot resolve a concern.

- Uses:
  - → `apiRepoFactory` Repositories factory — Durable evaluations, observations, source proofs and finding revisions [in-process]
  - → `apiAgentAuthority` Agent authority and runs — Selected profile and current audience intersection [in-process]
  - → `gwToolRuntime` Tools runtime — Selected-agent evaluation with the monitoring-only read toolset [in-process]
  - → `apiNotify` Notifications and operator mirrors — Updates stable per-person finding notifications [in-process]
  - → `apiArtifactsLiveData` Artifacts live data — Refreshes and reads authorized numeric snapshots [in-process]
  - → `apiArtifactsService` Artifacts service — Reads shared artifact context under the evaluation authority [in-process]
  - → `apiQuery` Query API — Resolves and checks metric source dependencies [in-process]
  - → `apiMarketplaceServer` Aggregated marketplace server — Resolves the evaluator's currently served skill set [in-process]
  - → `apiMarketplaceApi` Marketplace and Store API — Reads authorized evaluator skill content [in-process]
- Used by:
  - ← `apiMonitoring` Monitored indicators — Admits durable manual evaluations [job queue]
  - ← `wkRuntime` Job runtime — Dispatches sweep and evaluation jobs with current lease claims [in-process]

##### Corporate memory capture — `wkMemoryCapture`

*Component · Python, LLM*

Corporate memory capture and review: the signal pass over analysed conversations stores memory_signals; the improvement agent, run by the hourly corporate-memory-improve job and by a direct-only run an explicit remember or suggested note queues, decides each signal under a claim lease and drains explicit-capture signals one at a time; proposal review applies improvement proposals to memory_items within the user's curated domains, automatically under the auto approval policy, and hands an admin's decision on a semantic-layer proposal to the semantic layer engine, which writes the semantic annotation in the same transaction.

- Uses:
  - → `wkLlmClient` LLM extraction client — Signal extraction and improvement proposals [in-process]
  - → `wkSessionAnalysis` Session facet analysis — Conversation records and knowledge-signal references [in-process]
  - → `wkAnonymize` Anonymization — Redacts contact details before storing [in-process]
  - → `appState` App state — memory_signals with their claim leases, improvement proposals, memory_items and detection runs [SQL]
  - → `apiSemanticEngine` Semantic layer engine — Applies an approved semantic finding as a semantic annotation [in-process]
  - → `apiDecisions` Company decisions API — Opens a decision request for a contradiction whose author does not own the contradicted knowledge, and closes it when the proposal is decided in memory review [in-process]
  - → `decisionModel` Decision model — Fast path: each new message of a person and the answer before it, to score as a correction [HTTPS]
- Used by:
  - ← `apiKnowledgeApi` Corporate memory and knowledge API — Proposal review, item retirement, problem reports queued for the improvement agent, moving a semantic proposal to memory and answering an open knowledge question, which queues a direct-only corporate-memory-improve run [in-process]
  - ← `apiDecisions` Company decisions API — Deciding a memory-conflict request applies or rejects its proposal in the same transaction [in-process]
  - ← `apiAgentsApi` Agent profiles API — Stores explicit-capture memory signals from remember and a suggested note [in-process]
  - ← `apiAgentsApi` Agent profiles API — Queues a direct-only corporate-memory-improve run [job queue]
  - ← `apiSessionPipeline` Session pipeline — Captures memory signals [in-process]
  - ← `wkRuntime` Job runtime — corporate-memory-improve [in-process]
  - ← `wkKnowledgeRepositoryIndex` Personal Knowledge Repository index — Repository-derived personal notes through the capture dispatcher (personal_repo, personal_note only) [in-process]
  - ← `wkMemoryChecks` Corporate memory checks — Reads proposals and items; an applied proposal's checks become its item's checks; a failing or stale item gets an update or retire proposal [in-process]
  - ← `wkSessionAnalysis` Session facet analysis — session-facets captures memory signals [in-process]
  - ← `wkBrainPages` Brain pages — Records item_report and explicit_capture signals for classified comments on a page and queues a direct-only improvement run; reads proposals and items [in-process]

##### Corporate memory checks — `wkMemoryChecks`

*Component · Python, LLM*

The corporate-memory-check job: drafts one or two questions, each with the claim a correct answer states and the phrases only a wrong answer contains, for each proposal addressed to everyone, in any memory domain (the check session alone, never the runner, receives the proposal's domains), runs each as a headless one-shot agent turn several times without the change and several times with it applied as a candidate overlay, has a model judge whether each answer states the claim, and marks the proposal verified or unverified, including budget_exhausted when the day's cap is spent. Runs as the memory-check-runner system identity, a member of the Everyone group with the everyone scope, never Admin; its sessions are kept out of session analysis, signals, usage and history. Runs every ten minutes on processes that run chat; request_memory_checks queues a prioritised run for named proposals. An applied proposal's checks become its item's checks. The hourly corporate-memory-recheck job re-runs each item's checks with the item as delivered, under the same identity, lock and budget: a check that stops passing opens an update proposal with the failing run as evidence, an edited approval or a withdrawn Kai note requests one sooner, and items nobody used and nothing re-verified for stale_after_days are proposed for retirement.

- Uses:
  - → `gwChatManager` ChatManager — Runs each check attempt as a headless one-shot turn on the live ChatManager [in-process]
  - → `apiBroker` Secret broker — Check turns, drafting and grading are labelled memory_check_run, memory_check_draft and memory_check_grade so their cost lands in the ledger [in-process]
  - → `wkMemoryCapture` Corporate memory capture — Reads proposals and items; an applied proposal's checks become its item's checks; a failing or stale item gets an update or retire proposal [in-process]
  - → `appState` App state — memory_checks, check evaluations and runs, the llm_calls ledger for the daily budget [SQL]
- Used by:
  - ← `wkRuntime` Job runtime — corporate-memory-check and corporate-memory-recheck, claimed only by a process that runs chat [in-process]

##### Session facet analysis — `wkSessionAnalysis`

*Component · Python, LLM*

Conversation facet extraction (deterministic facets, one structured LLM call with the transcript fenced as untrusted, reconciliation where recorded fact overrides the model) and the Postgres-only jobs around it: session-facets, session-topics fit and assign, session-taxonomy-name (one structured LLM call per new or drifted Conversation Topic, with the sampled labels fenced as untrusted, plus one grouping call that induces Conversation Categories and Themes on a first fit), session-failure-issues, session-data-requests, session-topic-findings, skill-draft, conversation-export, client-session projection, the one-job background re-projection of every telemetry session at the lowest light-lane priority, and the private-session raw-batch purge. The export advances its watermark only after a 2xx. session-failure-issues files recurring tool failures and capability gaps as issue reports, one open report per tool or gap with later failing conversations added as comments, and never as memory or skill proposals. session-data-requests adds person-started conversations stopped by missing data, with no failure signature and no Can't-Answer Report of their own, to the instance's Data Requests with only the facet label and summary, with no LLM call. session-topic-findings records Topic Findings (low success, recurring missing knowledge, repeated teaching) per active Conversation Topic and Category from node health, with no LLM call; a finding changes nothing by itself. skill-draft decides for each open low-success Topic Finding on a Topic whether its failures are procedural, by rule or with one structured LLM call that fences the sampled facets as untrusted, and when they are drafts a skill proposal (target_kind skill) for admin review, never applied automatically. route-compare replays a sample of stored facet answers on another model for a super admin and reports the agreement, the disagreeing records and the cost, with its calls recorded as shadow_compare, and never changes a stored row. session-sensitivity-rate rates conversations for sensitivity with the built-in provider or an organization-hosted sensitivity provider over HTTPS.

- Uses:
  - → `wkLlmClient` LLM extraction client — Facet extraction, Conversation Topic naming, skill drafting and route comparison [in-process]
  - → `webhookReceivers` Webhook receivers — Conversation export as NDJSON batches to an allowlisted endpoint [HTTPS]
  - → `sensitivityProvider` Sensitivity provider — Conversations to rate, with secrets masked, under the bearer token from the vault [HTTPS]
  - → `decisionModel` Decision model — Session pieces to rate for sensitivity, with secrets masked, under the bearer token from the vault [HTTPS]
  - → `appState` App state — Chat sessions and messages, facets, topics and export watermarks [SQL]
  - → `apiSessionTelemetry` Session telemetry and search — Conversation export records, client-session projection and usage events [in-process]
  - → `wkMemoryCapture` Corporate memory capture — session-facets captures memory signals [in-process]
  - → `apiNotify` Notifications and operator mirrors — Mirrors the issue reports it files for recurring tool failures [in-process]
- Used by:
  - ← `apiUsage` Usage and sessions admin API — Queues session-facets, session-topics-fit and route-compare [job queue]
  - ← `apiSessionTelemetry` Session telemetry and search — Queues client-session-projection [job queue]
  - ← `apiSessionTelemetry` Session telemetry and search — Queues private-session-batch-purge [job queue]
  - ← `apiSessionPipeline` Session pipeline — Facet decisions shared with the chat driver [in-process]
  - ← `wkRuntime` Job runtime — session-facets, session-topics, session-taxonomy-name, session-failure-issues, session-data-requests, session-topic-findings, skill-draft, route-compare, conversation-export and client-session projection [in-process]
  - ← `wkMemoryCapture` Corporate memory capture — Conversation records and knowledge-signal references [in-process]

##### Session collector — `wkSessionCollector`

*Component · Python*

Legacy session-collector job that copies home-directory transcripts into /data/user_sessions; a no-op wherever AGNES_SKIP_LEGACY_COLLECTOR=1, which the app, scheduler and extraction-worker compose services set.

- Uses:
  - → `stateDisk` Instance data disk — Copies home-directory transcripts into /data/user_sessions [File]
- Used by:
  - ← `apiInstanceAdmin` Instance admin and operations — Runs the session collector on the scheduler's call [in-process]
  - ← `wkRuntime` Job runtime — session-collector [in-process]

##### Capability evidence — `wkCapabilityEvidence`

*Component · Python*

capability-evidence, every six hours while the people switch is on: asks the receivers of work by a holder who declared a Capability, through the Inbox and at most two questions per receiver per run, proposes Capabilities from confirmed evidence grouped by Conversation Topic, and marks Capabilities stale and then retired. Reads ids, states and timestamps of existing records only, never a conversation's text, and never a private session's topic.

- Uses:
  - → `appState` App state — capabilities and capability_evidence; reads help_records, artifact_reads, agent_questions, delegations, memory items, certification requests, chat_message_feedback and session_topic_assignments; writes capability_evidence Inbox items to notifications_inbox [SQL]

##### Ontology auto proposal — `wkOntologyProposal`

*Component · Python, LLM*

ontology-auto-proposal: hourly and behind a rollout switch, at most one structured LLM call a day over newly indexed documents of Collections shared with everyone, fenced as untrusted data. Fills an empty ontology draft or adds suggested types for an admin to accept; publishes nothing.

- Uses:
  - → `anthropic` Anthropic API — One structured ontology proposal call [HTTPS]
  - → `appState` App state — Collection files and chunk text it samples, and the ontology draft it writes [SQL]
- Used by:
  - ← `wkRuntime` Job runtime — ontology-auto-proposal [in-process]

##### Graph extraction sweep — `wkExtractionSweep`

*Component · Python*

graph-extraction-sweep: every 10 minutes and only with fact extraction on, with no model call, queues fact-extraction jobs, at most two at once, for plain Collections shared with a group whose indexed files changed. Private, SharePoint-fed and managed Collections are left out.

- Uses:
  - → `appState` App state — Newest indexed change per Collection, and the job it queues [SQL]
- Used by:
  - ← `wkRuntime` Job runtime — graph-extraction-sweep [in-process]

##### Record Route sweep — `wkGraphRecords`

*Component · Python*

graph-record-reconcile: hourly, with no model call, writes tables, metrics and artifacts into the knowledge graph as Claims, read from each source's own table, and removes what has gone.

- Uses:
  - → `appState` App state — Tables, metrics and artifacts it reads, and the Claims and source anchors it writes [SQL]
- Used by:
  - ← `apiInstanceAdmin` Instance admin and operations — Runs the Record Route sweep at an admin's request [in-process]
  - ← `wkRuntime` Job runtime — graph-record-reconcile [in-process]

##### Knowledge packaging and digests — `wkKnowledgePackaging`

*Component · Python*

Builds one DuckDB file per Collection (chunks and embeddings) for the manifest and local search, backfills vectors for chunks stored without one (corpus-chunks-embed), and regenerates admin-defined digests only when their source fingerprints change.

- Uses:
  - → `wkLlmClient` LLM extraction client — Digest regeneration [in-process]
  - → `stateDisk` Instance data disk — Packaged knowledge files under DATA_DIR/knowledge [File]
  - → `appState` App state — Corpus chunks and files, file corpora and knowledge_digests [SQL]
- Used by:
  - ← `apiManifest` Distribution and sync API — Lists packaged Collection files in the manifest [in-process]
  - ← `apiInstanceAdmin` Instance admin and operations — Regenerates knowledge digests on the scheduler's call [in-process]
  - ← `wkRuntime` Job runtime — knowledge-packaging [in-process]

##### Marketplace sync — `wkMarketplaceSync`

*Component · Python, git*

Clones or fast-forwards each registered marketplace into DATA_DIR/marketplaces/\<slug>, seeds the bundled and contributed marketplaces, parses marketplace-metadata.json and mirrors its external assets. Repository tokens travel only in the git subprocess environment, never argv.

- Uses:
  - → `marketplaceRepos` Marketplace git repositories — Shallow clone or fetch and reset [git]
  - → `marketplaceRepos` Marketplace git repositories — Mirrors cover images and docs named in marketplace-metadata.json [HTTPS]
  - → `apiBuiltinMarketplace` Built-in marketplace plugins — Copies the bundled marketplace onto the data volume at boot [in-process]
  - → `apiMarketplaceServer` Aggregated marketplace server — Invalidates the served zip and git caches after a sync [in-process]
  - → `stateDisk` Instance data disk — Marketplace clones [File]
  - → `appState` App state — marketplace_registry rows and sync state [SQL]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Fetches external marketplace assets through the SSRF-safe client [in-process]
- Used by:
  - ← `apiMarketplaceApi` Marketplace and Store API — Sync now in the request process [in-process]
  - ← `wkRuntime` Job runtime — marketplaces-sync [in-process]

##### Personal Knowledge Repository index — `wkKnowledgeRepositoryIndex`

*Component · Python, git, LLM*

knowledge-repository-index: after every change of a person's repository HEAD (a push or a server commit) diffs indexed_sha..HEAD, labels each Markdown note with Scout's per-note privacy rules from the pushed privacy policy (failing closed to private), and writes its chunks, embeddings and [[wikilinks]] to an owner-only index. Never a Collection. A knowledge-repository-relabel-sweep every 15 minutes queues this job, at most 100 at a time, for repositories whose labels came from an earlier classifier, so they are relabelled without waiting for a push. Then queues knowledge-repository-capture, which reads the changed entity, topic, project and source pages through the capture reader into the owner's own Memory Notes (personal_repo, at most capture_max_per_run per push, third-party statements refused by a model check), retires notes whose page was deleted, moved out or no longer says them, and runs the person's chunked backfill.

- Uses:
  - → `stateDisk` Instance data disk — Reads each person's bare repository at HEAD [git]
  - → `appState` App state — knowledge_repository_files, \_chunks and \_links rows and indexed_sha [SQL]
  - → `wkMemoryCapture` Corporate memory capture — Repository-derived personal notes through the capture dispatcher (personal_repo, personal_note only) [in-process]
- Used by:
  - ← `apiKnowledgeRepository` Personal Knowledge Repository API — Queues knowledge-repository-index after every change of HEAD, and the person's capture backfill [job queue]
  - ← `wkRuntime` Job runtime — knowledge-repository-index [in-process]

##### Artifacts maintenance jobs — `wkArtifactsJobs`

*Component · Python*

Artifacts background work: draining the two-phase blob-deletion outbox, expiring reserved uploads and reconciling the bucket under one instance-wide lease; LLM summaries and the code review that viewer-mode live data waits on; usage telemetry export; artifact-visits-close, which every minute closes silent visits and queues their engagement webhooks; artifact-thumbs-fill, which writes the WebP card thumbnails of stored covers that have none yet; the search index job, which with better search on also splits each live head and the head of each live, non-trashed Page into heading sections and stores their embeddings, replacing an artifact's sections only when its generation is newer. The knowledge-import-sweep job hourly closes a knowledge import and wipes its Confluence credentials a fixed number of days after it was connected, whatever its activity, and deletes closed imports after the retention period, and ends an inventory whose job vanished; knowledge-import-inventory, the read-only Confluence inventory of a connected knowledge import, which in slices of a few minutes lists spaces, permissions, pages, the folders, whiteboards and databases that have pages under them, attachments through the Atlassian API for the one allowed site, commits each batch of metadata with its checkpoint under the job's lease and the import's generation, honours Retry-After by deferring, stops on cancel, close or the switch, and builds the report from the stored items; knowledge-import-run, which imports one Space of a finished inventory into owner-only artifacts: it reads the Space completely through the Atlassian API, reads every page and folder restriction and skips a restricted object and its subtree, plans nested Spaces and artifacts, previews the plan for an admin to confirm and writes no artifact until then, builds one bundle per artifact with all versions, comments and files, hands each to the artifacts importer one at a time, turns each database into a Sheet when Sheets are on, then builds the Spaces through the Spaces service, and stops on cancel, close or a switch; the same job kind also verifies an imported Space without writing any artifact: it reads the Space again through a strict reader that marks every incomplete list, compares every page, version, file, comment and link with the stored revisions and assets it reads from the artifacts store and every cell of a converted database's Sheet, keeps per-page checkpoints and stores the full check results once in the artifacts store. GC never decides a key is safe to delete, and a head version without a passing review never hands reader rows to author JavaScript., and after a sweep marks as template text every section with a near-identical copy in a configured number of other artifacts, which Nearby artifacts ignores

- Uses:
  - → `apiArtifactsBlobStore` Artifacts blob store — Deletes and lists artifact objects; reads stored revisions and files and writes the evidence of an import verification [in-process]
  - → `apiArtifactsService` Artifacts service — Reads version content and records review state; creates the Sheet of an imported Confluence database [in-process]
  - → `apiSheetEngine` Sheet engine — Writes an imported Confluence database into a Sheet workbook and reads it back to verify it [subprocess]
  - → `wkLlmClient` LLM extraction client — Summary and code-review prompts [in-process]
  - → `wkDeliveries` Outbound deliveries — Pinned-IP transport for the telemetry export [in-process]
  - → `apiNotify` Notifications and operator mirrors — Notifies the author of a review verdict [in-process]
  - → `otlpCollector` OTLP collector — Artifact usage as OTLP logs [HTTPS]
  - → `coordination` Coordination backend — artifacts-reconcile lease [in-process or Redis]
  - → `appState` App state — Blob-deletion outbox, reserved versions, counters, usage records, the search index and its heading sections, closing silent visits and their pending engagement webhooks, card thumbnail copies, knowledge import items, checkpoints, reports and credentials [SQL]
  - → `confluence` Atlassian Confluence — Read-only inventory of the one allowed site: spaces, permissions, pages, attachments, with the import's stored credential; the pages, versions, files and comments of the Space being imported; for an import verification the Space's pages, versions, files and comments again; the fields and entries of each database [HTTPS]
  - → `apiSearchModelClient` Search model client — Embeds heading sections of home documents and Pages for semantic search [in-process]
- Used by:
  - ← `apiArtifacts` Artifacts API — Queues an admin-triggered GC [job queue]
  - ← `apiArtifacts` Artifacts API — Suggests a summary on request, sends the telemetry test batch, reads and resets review state [in-process]
  - ← `apiArtifactsService` Artifacts service — Queues summarize and the security review for each head version [job queue]
  - ← `wkRuntime` Job runtime — artifacts blob delete, reconcile, summarize, code-review, usage, visit-closing and thumbnail-fill jobs [in-process]

##### Brain Score runs — `wkBrainScore`

*Component · Python*

Behind the brain_score switch: the brain-score-run job, claimed only by a process that runs chat. It plans every question as every Persona, then asks each answer as a headless chat session bound to the Persona (the Persona's data access, admin powers off, read-only, a fresh workspace purged at the end), at most a few at once and one at a time per Persona, rechecking before each attempt that the admin may still view as the Persona. It grades each answer and its path, marks an Answer changed, writes a diagnosis for each miss, and stores the score. A run reserves its cost against its budget before each attempt and stops at the budget, on cancel, when the switch goes off or when authority is lost; a reclaimed job releases the attempts left running. Postgres-only.

- Uses:
  - → `gwChatManager` ChatManager — Runs each answer as a headless chat session bound to the Persona on the live ChatManager, and archives it when the attempt ends [in-process]
  - → `wkLlmClient` LLM extraction client — Reads an Expected answer into checks, judges an answer and diagnoses a miss, labelled brain_score in the ledger [in-process]
  - → `appState` App state — Runs, attempts, grades, reserved cost and diagnoses; reads sets, questions and Expected answers [SQL]
- Used by:
  - ← `wkRuntime` Job runtime — brain-score-run, claimed only by a process that runs chat [in-process]

##### Brain pages — `wkBrainPages`

*Component*

Behind the brain_pages switch: the brain-pages-sync job (every five minutes; payloads full, reset and revert_restructure) assigns each reach's active memory items a subject, has a model write one Markdown Brain Page per subject from at least three items (fewer when one is a procedure) and check every sentence, and publishes the pages and one Brain Space per Brain (Company, or a memory domain shared with groups) as the Agnes Brain identity with origin brain, so a page never shows more than a session would receive; an item in two domains appears in both Brains and access is read live from the Brain. The brain-pages-settle job (every two minutes) classifies each comment on a Brain Space or Brain Page as a correction, new knowledge, a structure request or nothing, and replies in the thread once the proposal behind it is decided and the page has been republished. The brain-pages-audit job (run on demand, not scheduled) re-reads a sample of pages against their memory with a stronger model and queues rewrites. Comments on a Brain artifact become item_report or explicit_capture signals through the artifact comment hook; they never get owner or auto trust. Postgres-only.

- Uses:
  - → `apiArtifactsService` Artifacts service — Publishes Brain Pages and Brain Spaces with origin brain (access is read live from the Brain, no shares are copied), writes the Space index and replies in comment threads as the Agnes Brain identity [in-process]
  - → `wkMemoryCapture` Corporate memory capture — Records item_report and explicit_capture signals for classified comments on a page and queues a direct-only improvement run; reads proposals and items [in-process]
  - → `wkLlmClient` LLM extraction client — Subject assignment, page writing and sentence checking, comment classification and the on-demand audit [in-process]
  - → `appState` App state — Subjects, item assignments, restructure history, per-sentence sources, comment links and audit findings; reads memory items and proposals [SQL]
- Used by:
  - ← `wkRuntime` Job runtime — brain-pages-sync, brain-pages-settle and brain-pages-audit [in-process]

##### Brain test cleanup — `wkBrainTesting`

*Component*

The brain-test-cleanup job (daily) deletes the hidden test data of every Brain Score run past its 7-day retention: each row tagged with the run, in every table the Brain loop writes, children first; the run's brain_test_data row stays, marked deleted. Every reader of the Brain skips such rows unless that run is bound (src/brain_testing), so a test on a real instance is seen only by admins. Postgres-only.

- Uses:
  - → `appState` App state — Deletes the rows a Brain Score run tagged and marks its test data deleted [SQL]
- Used by:
  - ← `wkRuntime` Job runtime — brain-test-cleanup [in-process]

### Optional document OCR runner — `documentOcrRunner`

*Container · Python, Docling.rs, ONNX Runtime*

Isolated Docling CPU service for instance-local OCR requests. The same offline runner can process an operator-staged PDF batch with CUDA when provisioned on a GPU host. It receives PDF bytes and requested pages, and has no source credentials or publication authority.

- Uses:
  - → `wkConvert` Document conversion — Produces digest-bound staged OCR results for offline batches [File]
- Used by:
  - ← `wkConvert` Document conversion — Sends authorized PDF bytes and selected page numbers for optional instance-local CPU OCR [Unix socket]

### Scheduler — `scheduler`

*Container · Python*

No database of its own: calls /api/admin/run-\* and other REST endpoints on offset cadences with a bearer token over the compose network, reads its rows from the instance.yaml overlay and keeps only its last-run timestamps on the data disk.

- Uses:
  - → `api` role: api — Calls run-\* and other endpoints on offset cadences [HTTP + bearer]
  - → `appState` App state — Reads the support-mirror vault secrets to decide whether to schedule support-sync [SQL]
  - → `apiInstanceAdmin` Instance admin and operations — run-\* maintenance endpoints [HTTP + bearer]
  - → `stateDisk` Instance data disk — Last-run timestamps; reads the instance.yaml overlay [File]
- Used by:
  - ← `stateApplier` DB backend state applier — Recreates the scheduler after a backend switch [Docker socket]

### Schema migrator — `migrate`

*Container · Alembic*

One-shot container of the Postgres overlay that runs python -m app.db_migrate (alembic upgrade to every head) before the app and scheduler start.

- Uses:
  - → `appState` App state — alembic upgrade heads [SQL]

### DB backend state applier — `stateApplier`

*Container · bash, systemd*

Host systemd timer, every 30 s, shipped in the image under scripts/ops: brings the Postgres side-car up or down to match the target flag and, for a backend-switch job an admin queued, stops the app, runs scripts.db_state_migrator in a one-off container (Alembic upgrade, backup, copy, row-count verify, instance.yaml flip) and recreates app and scheduler.

- Uses:
  - → `stateDisk` Instance data disk — Reads the target flag and queued backend-switch jobs; writes job status, the heartbeat tick and the database block of instance.yaml [File]
  - → `appState` App state — Starts or stops the Postgres side-car [Docker socket]
  - → `appState` App state — The migrator copies app state between DuckDB and Postgres [SQL]
  - → `api` role: api — Stops and recreates the app container around a backend switch [Docker socket]
  - → `scheduler` Scheduler — Recreates the scheduler after a backend switch [Docker socket]

### Host telemetry collector — `hostCollector`

*Container · OpenTelemetry Collector, systemd*

Opt-in OpenTelemetry Collector the customer-instance module installs as a host systemd service next to the Datadog agent (otel_collector_enabled): host, container, app, Postgres, HTTP/TLS-check and heartbeat metrics plus the compose containers' and host jobs' logs, masked before they leave the host, sent to the operator's OTLP backend.

- Uses:
  - → `api` role: api — Scrapes /metrics and probes readyz and /api/health [HTTP]
  - → `appState` App state — Reads database-level statistics as the monitoring role [SQL]
  - → `stateDisk` Instance data disk — Reads the heartbeat and backup marker ages [File]
  - → `otlpBackend` OTLP backend — Sends metrics and masked logs [OTLP over gRPC]

### Database backup jobs — `dbBackupJobs`

*Container · Bash, systemd*

Host systemd timers shipped by the customer-instance module: a daily Postgres dump with a quick restore check, a scheduled full restore into a scratch database, and a 5-minute timer applying the schedules from instance.yaml; the full restore outcome stays in root-only /var/lib/agnes-db-backup on the boot disk

- Uses:
  - → `appState` App state — Dumps the database and restores it into scratch databases [Docker socket]
  - → `stateDisk` Instance data disk — Writes dated dumps; reads the backup settings in instance.yaml [Filesystem]

### DuckDB-to-Postgres copy — `dataMigrate`

*Container · Python*

One-shot container of the Postgres overlay that runs after the schema migrator on every boot: copies the frozen DuckDB app state into Postgres once, records a completion marker next to system.duckdb, and exits cleanly when there is no DuckDB file.

- Uses:
  - → `appState` App state — Reads the frozen system.duckdb app state [DuckDB]
  - → `appState` App state — Copies its rows into Postgres [SQL]
  - → `stateDisk` Instance data disk — Completion marker next to system.duckdb [File]

### One-shot extract — `oneShotExtract`

*Container · Python*

Operator-run container behind the compose extract profile (docker compose --profile extract run extract): runs the Keboola extractor's standalone entry point over the registered keboola rows, then one SyncOrchestrator rebuild, outside the job queue.

- Uses:
  - → `keboola` Keboola — Pulls the registered Keboola tables [DuckDB Keboola extension]
  - → `appState` App state — Registered keboola rows, the vault storage token when the environment has none, sync_state [SQL]
  - → `extracts` Extracts tree — Writes the Keboola extract.duckdb and parquet [File]
  - → `analytics` Analytics plane — Rebuilds the master views once [DuckDB]
  - → `wkKeboola` Keboola connector — Runs the extractor's standalone entry point [in-process]
  - → `wkOrchestrator` SyncOrchestrator — Runs one rebuild [in-process]

### apps-runner — `appsRunner`

*Container · Python*

The only container with the Docker socket mounted (host-side tooling such as the state applier drives Docker from the host): creates, wakes, sleeps and removes chat sandboxes and data-app containers under an image allowlist, with a workflow agent step's own network and egress proxy. An optional shared host memory reserve serializes admissions across native sandboxes and data apps, counting paused allocations and refusing unbounded or over-budget work. Data-app containers get fixed mounts (their config directory and a cache volume); chat-sandbox mounts are chosen by the gateway per spawn and limited only by a deny-prefix list and a mount cap. No RBAC of its own: it trusts the shared X-Runner-Token on /apps and /sandboxes.

- Uses:
  - → `sandbox` Chat sandbox — Creates, pauses, resumes and removes the container; relays stdin, the frame stream and file copies [Docker socket]
  - → `renderBrowser` Render browser — Creates the job network, runs one browser container per render from its own image, removes it, and reconciles leftovers every minute [Docker socket]
  - → `renderEgressProxy` Render egress proxy — Creates the job's egress proxy with its allowlist and removes it with the job [Docker socket]
  - → `previewBrowser` Preview browser — Creates the preview network and the long-lived preview browser, runs one screenshot per docker exec, recycles it and reconciles leftovers every minute [Docker socket]
  - → `previewEgressProxy` Preview egress proxy — Creates the preview egress proxy with the reader host or app host allowlist and removes it with the preview browser [Docker socket]
  - → `stepEgressProxy` Workflow step egress proxy — Creates the step's internal network and its egress proxy with the step's hosts, the Agnes address and the lease before the sandbox starts; removes both with the sandbox and sweeps leftovers whose sandbox is gone [Docker socket]
  - → `sandboxMetadataGuard` Sandbox metadata guard — Creates it in the sandbox's network namespace for every sandbox start, waits for its verdict and removes it [Docker socket]
  - → `api` role: api — Reports data-app container lifecycle events for the audit log [HTTP]
  - → `dataApp` Hosted data app — Creates, wakes and sleeps the container, and runs and removes the one-off containers of its jobs [Docker socket]
  - → `apiDataApps` Hosted data apps — Reports data-app container lifecycle events for the audit log [HTTP]
  - → `stateDisk` Instance data disk — Data-app config.json, live memory reserve and shared admission lock [File]
- Used by:
  - ← `api` role: api — Data-app container control [HTTP]
  - ← `gateway` role: gateway — Creates the docker sandbox; stdin and frame stream [HTTP]
  - ← `worker` role: worker — Starts, polls, stops and removes App job containers; checks the preview service and takes queued artifact preview screenshots [HTTP]
  - ← `apiRender` Render service — Builds the render image and runs one render job [HTTP]
  - ← `apiRender` Render service — Takes one artifact preview screenshot at a time and asks for a recycle after a problem [HTTP]
  - ← `apiDataApps` Hosted data apps — Up, stop, resume, status and logs; starts an App job run by hand [HTTP]
  - ← `apiRender` Render service — Takes one app screenshot at a time with a job-bound grant cookie and a ready marker [HTTP]
  - ← `apiInstanceAdmin` Instance admin and operations — Support bundle probes the sidecar [HTTP]
  - ← `gwProvider` Sandbox providers — up, pause, resume, rm and stdin; NDJSON frame stream; file read and write [HTTP + bearer]
  - ← `wkRuntime` Job runtime — data-app-jobs-due starts, polls, stops and removes App job containers [HTTP]
  - ← `wkRuntime` Job runtime — render-sweep checks the preview service's status and takes queued artifact preview screenshots, one at a time [HTTP]

### egress-proxy — `egressProxy`

*Container · Python*

Fail-closed CONNECT allowlist for docker-provider chat sandboxes in allowlist egress mode; refuses private and loopback ranges, and the sandbox reaches Agnes itself directly.

- Used by:
  - ← `sandbox` Chat sandbox — Outbound connections when the docker provider runs in allowlist egress mode [CONNECT]

### dataapps-egress-proxy — `dataAppsEgressProxy`

*Container · Python*

A second instance of the egress-proxy image on the data-apps network: any public host, private ranges and metadata endpoints refused, fail-closed when down.

- Used by:
  - ← `dataApp` Hosted data app — Every other outbound connection [CONNECT]

### Render browser — `renderBrowser`

*Container · Docker, Chromium*

One disposable container per render job from the Agnes image, which carries Chromium and Playwright, so nothing is built or pulled at render time. Sits alone on an internal network created for the job, with a read-only root, no capabilities, no mounts, CPU, memory, PID and tmpfs limits from render.browser\_\* and a hard lifetime; every navigation, redirect and subresource goes through the job's render egress proxy. Prints screenshots and load findings and exits.

- Uses:
  - → `renderEgressProxy` Render egress proxy — Every navigation, redirect and subresource [HTTP proxy, CONNECT]
- Used by:
  - ← `appsRunner` apps-runner — Creates the job network, runs one browser container per render from its own image, removes it, and reconciles leftovers every minute [Docker socket]

### Render egress proxy — `renderEgressProxy`

*Container · Python*

One disposable instance of the egress-proxy code (the apps-runner's own image) per render job, on the job's internal network and Docker's default bridge. A URL job gets the instance's sandbox egress allowlist with private, loopback and metadata addresses refused; an artifact job gets the reader host and the reader origin's port only. Metadata endpoints are always refused. Killed after the job's timeout plus a minute at the latest.

- Uses:
  - → `api` role: api — Artifact version pages and assets on the reader host, opened with a render grant [HTTPS]
- Used by:
  - ← `appsRunner` apps-runner — Creates the job's egress proxy with its allowlist and removes it with the job [Docker socket]
  - ← `renderBrowser` Render browser — Every navigation, redirect and subresource [HTTP proxy, CONNECT]

### Preview browser — `previewBrowser`

*Container · Docker, Chromium*

One long-lived container per apps-runner from the Agnes image that photographs artifact versions without a picture of their own, one after another. Its main process only sleeps; each screenshot runs the render driver as a new process with its own Chromium (docker exec under a hard timeout), with the render browser's read-only root, dropped capabilities, tmpfs and CPU, memory and PID limits, on its own internal network. Thrown away after any problem, after render.previews.recycle_after_renders screenshots or recycle_after_minutes, and started again on the next screenshot.

- Uses:
  - → `previewEgressProxy` Preview egress proxy — Every navigation, redirect and subresource [HTTP proxy, CONNECT]
- Used by:
  - ← `appsRunner` apps-runner — Creates the preview network and the long-lived preview browser, runs one screenshot per docker exec, recycles it and reconciles leftovers every minute [Docker socket]

### Preview egress proxy — `previewEgressProxy`

*Container · Python*

A long-lived instance of the egress-proxy code (the apps-runner's own image) for the preview browser, on its internal network and Docker's default bridge, allowing only the reader host and the reader origin's port. Created and thrown away together with the preview browser.

- Uses:
  - → `api` role: api — Artifact version pages, assets and shared data snapshots on the reader host, opened with an identity-less preview grant; a hosted app's own subdomain, opened with a job-bound screenshot grant cookie [HTTPS]
- Used by:
  - ← `appsRunner` apps-runner — Creates the preview egress proxy with the reader host or app host allowlist and removes it with the preview browser [Docker socket]
  - ← `previewBrowser` Preview browser — Every navigation, redirect and subresource [HTTP proxy, CONNECT]

### Workflow step egress proxy — `stepEgressProxy`

*Container · Python*

One disposable instance of the egress-proxy code (the apps-runner's own image) per workflow agent step, created before the step's sandbox starts. The sandbox sits alone on the step's own internal network and every connection it makes, Agnes API and MCP calls included, goes through this proxy, which also joins the sandbox owner network. It answers only clients from the step's network and lets through only the hosts the step's profile lists (at most 20, the same limit the workflow validator enforces) on ports 80 and 443, with private, loopback and metadata addresses refused, plus the Agnes server's own host and port. Each tunnel must open with a TLS server name equal to the host it was opened for (plain bytes only to the Agnes address), and each plain request's Host header must name its host, so an allowed name cannot front another site. When its lease ends (the step's max_run_minutes from the step session's start, two hours by default, never more than 24 hours) it refuses everything and closes open connections. Removed with the sandbox; one of the same instance whose sandbox is gone is swept when the next step network is created.

- Uses:
  - → `api` role: api — The step sandbox's Agnes API and MCP calls, to the Agnes server's own host and port only [HTTP]
  - → `publicWeb` Public web sites — Pages the step's web_fetch tool reads, only from the hosts the step lists, on ports 80 and 443 [HTTP, HTTPS]
- Used by:
  - ← `appsRunner` apps-runner — Creates the step's internal network and its egress proxy with the step's hosts, the Agnes address and the lease before the sandbox starts; removes both with the sandbox and sweeps leftovers whose sandbox is gone [Docker socket]
  - ← `sandbox` Chat sandbox — Workflow agent step: every outbound connection, Agnes API and MCP calls and the web_fetch tool's page reads included [HTTP proxy, CONNECT]

### computers-runner — `computersRunner`

*Container · Python*

The only container that talks to the host's Incus socket, in the computers compose profile: creates, starts, hibernates, resets and removes the owner Computers (a virtual machine or system container per owner, each with a home volume and the owner's shared directory), runs agent sessions inside them detached from itself, so they outlive a sidecar restart, with a frame stream and stdin, lists and writes files under /work and /home/agent, and relays the computer's screen (noVNC) and agent API. Reports readiness from the guest agent, strips the runner token from relayed requests, and confines shares to the data directory's users folder. No RBAC of its own: it trusts the shared X-Runner-Token.

- Uses:
  - → `computer` Computer — Creates, starts, hibernates, resets; exec, files, screen relay [Incus socket]
  - → `computersPool` Computers pool — Creates, snapshots, restores and removes home volumes and machines [Incus socket]
- Used by:
  - ← `api` role: api — Computer lifecycle, files, services and the screen relay [HTTP]
  - ← `gateway` role: gateway — Starts the computer; runs the session; stdin and frame stream [HTTP]
  - ← `computersHost` Computers host setup — Starts the sidecar; reads the running version and the image build files from it [Docker CLI]

### Computers host setup — `computersHost`

*Container · bash, Incus CLI*

scripts/ops/agnes-computers-host.sh, run by every auto-upgrade tick (by a cron line of its own where upgrades are manual) while features.computers_enabled is on: installs and prepares Incus, creates a missing pool on the dedicated Computers disk or recovers a btrfs pool from there after a VM replacement (a pool on the boot disk is not protected), keeps the egress rules and the computers sidecar, and builds the agnes-computer image in a detached background process when none fits the running release and cloud-init.yaml (not when computers.image pins one), then deletes the older image of that flavour.

- Uses:
  - → `computersRunner` computers-runner — Starts the sidecar; reads the running version and the image build files from it [Docker CLI]
  - → `computersPool` Computers pool — Creates it, recovers it from the dedicated disk after a VM replacement, grows it [Incus CLI, btrfs]
  - → `computer` Computer — Builds and replaces the agnes-computer image computers start from [Incus CLI]
  - → `stateDisk` Instance data disk — Reads the features and computers blocks of the instance.yaml overlay [File]

### Computer — `computer`

*Container · Incus*

Owned by a person and shared by their agents by default, with more only up to computers.max_per_owner (default 1): an Incus virtual machine or system container from the agnes-computer image with Docker, a desktop and browser, and the in-sandbox runner executing the owner's agent sessions as the agent user. Persistent: its home volume survives hibernation and Reset; Remove deletes it. Holds no model credential: model calls go through the broker.

- Uses:
  - → `computersPool` Computers pool — Its machine disk and home volume [Incus storage]
  - → `apiBroker` Secret broker — Every model call, ticket-gated [HTTP]
  - → `publicWeb` Public web sites — The agent's browser opens and drives sites, limited to the computer's allowed sites [HTTPS]
  - → `api` role: api — The saved-logins filler in the agent's browser waits for a fill request and redeems a signed single-use grant for one login [HTTP, per-computer credential]
  - → `api` role: api — The recorder in the agent's browser sends the steps of a taught task and replays test steps Agnes hands it [HTTP, per-computer credential]
  - → `api` role: api — The helper in the owner's browser sends the sites the owner signed in to after a hand back, and the helper in each agent's browser receives them [HTTP, per-computer credential]
  - → `api` role: api — The agent's browser checks whether its owner holds the screen; the agent asks for its owner's hand [HTTP via the session relay]
- Used by:
  - ← `computersRunner` computers-runner — Creates, starts, hibernates, resets; exec, files, screen relay [Incus socket]
  - ← `computersHost` Computers host setup — Builds and replaces the agnes-computer image computers start from [Incus CLI]

### Telegram bot — `telegramBot`

*Container · Python*

Long-poll bot under one telegram-poll lease: verification codes, /status and notification dispatch. It relays no chat.

- Uses:
  - → `telegram` Telegram — Long poll; sends messages [HTTPS]
  - → `coordination` Coordination backend — telegram-poll leader lease; publishes notify:{user} [in-process or Redis]
  - → `appState` App state — Resolves users and writes audit rows [SQL]
  - → `stateDisk` Instance data disk — Linked chat ids and pending verification codes as JSON [File]

### Chat sandbox — `sandbox`

*Container · Docker*

One per chat or agent session with the caller's stack materialized (skills, data, CLAUDE.md, memory), holding no model credential: model calls go through the broker. Under the docker provider its runner selects the Claude Code or Copilot SDK engine, keeps executor state on the session mount, and applies the same approval and question gates. An enabled unpinned Copilot turn can request a different Model Tier for its next call without replaying business tools; the broker chooses the permitted actual model. The runner and relay use an internal network: no egress in docker_egress_mode none (the default), egress only through the egress proxy in allowlist mode, unrestricted in open mode, never to the cloud metadata server. A workflow agent step's sandbox instead sits alone on an internal network of its own and reaches everything, Agnes included, through its step egress proxy.

- Uses:
  - → `stepEgressProxy` Workflow step egress proxy — Workflow agent step: every outbound connection, Agnes API and MCP calls and the web_fetch tool's page reads included [HTTP proxy, CONNECT]
  - → `api` role: api — Docker provider: Agnes API and MCP calls over the internal network; model calls through the broker [HTTP]
  - → `stateDisk` Instance data disk — Docker provider: the session directory and the user's workspace, bind-mounted [File]
  - → `egressProxy` egress-proxy — Outbound connections when the docker provider runs in allowlist egress mode [CONNECT]
  - → `apiBroker` Secret broker — Every model call, ticket-gated [HTTP]
  - → `cliMcp` Stdio MCP server — Runs the agnes stdio MCP server per session [stdio]
- Used by:
  - ← `appsRunner` apps-runner — Creates, pauses, resumes and removes the container; relays stdin, the frame stream and file copies [Docker socket]
  - ← `sandboxMetadataGuard` Sandbox metadata guard — Blackholes the cloud metadata routes in its network namespace, then releases its runner gate [netlink, abstract Unix socket]

### Sandbox metadata guard — `sandboxMetadataGuard`

*Container · Python*

Short-lived container from the chat sandbox image, one per docker-provider sandbox start: runs as root with only NET_ADMIN inside the sandbox's network namespace, installs blackhole routes for the cloud metadata addresses over netlink, checks that they hold, then releases the sandbox's gate so its runner starts. The sandbox is removed when it fails.

- Uses:
  - → `sandbox` Chat sandbox — Blackholes the cloud metadata routes in its network namespace, then releases its runner gate [netlink, abstract Unix socket]
- Used by:
  - ← `appsRunner` apps-runner — Creates it in the sandbox's network namespace for every sandbox start, waits for its verdict and removes it [Docker socket]

### Artifact fetch SQL runner — `fetchSqlRunner`

*Container · Python, DuckDB*

Short-lived Python child process, one per artifact live-data run over MCP fetches: started by the api with a minimal environment, its own session and resource limits (address space, CPU to the deadline, no file writes), loads the fetched rows into a fresh in-memory DuckDB with external access off and its configuration locked, runs the artifact's SELECT queries one after another and exits; killed with its process group at the deadline. Fails closed when the limits cannot be applied.

- Used by:
  - ← `apiArtifactsLiveData` Artifacts live data — Starts it per run over MCP fetches; typed rows and queries in on stdin, results out on stdout [subprocess, stdio]

### Sheet engine worker — `sheetEngineWorker`

*Container · Python, IronCalc*

Short-lived Python child process, one per Sheet operation (create, import, apply, read, render): started by the api with a minimal environment in its own session and a private working directory, held to the Sheet limits (address space sheet_calc_memory_mb, CPU sheet_calc_seconds, file size and open files), runs the IronCalc engine on the workbook and inputs it is handed as files, writes its result there and exits; its process group is killed at the deadline.

- Used by:
  - ← `apiSheetEngine` Sheet engine — Starts one per operation; request and workbook in as files in a private working directory, result read back from it [subprocess, files]

### Excel ingest parser — `xlsxParser`

*Container · Python, openpyxl, DuckDB*

Short-lived Python child process for each large worksheet read. Inspects the worksheet cells, keeps compatible column types, and hands typed parquet and the names of mixed columns back to the caller. Excel archive expansion and DuckDB memory are bounded, the parser uses a disposable working directory, each caller process runs at most two of these children at once, and the process group is killed at the deadline.

- Used by:
  - ← `apiCollectionsIngest` Collections ingestion — Reads large Excel sheets and returns typed parquet before replacing a table [subprocess, stdio, files]
  - ← `gwChatApi` Chat API — Reads large Excel uploads registered as chat workspace tables [subprocess, stdio, files]

### HTTP error JSON worker — `httpErrorWorker`

*Container · Python, AnyIO*

Reusable Python child processes that annotate Agnes-generated JSON server errors above 1 MiB. The web process passes response bytes and the resolved request ID over pipes. AnyIO starts workers on demand and terminates an active worker when its call is cancelled.

- Used by:
  - ← `api` role: api — Sends large error JSON and its request ID and receives the annotated bytes [stdio]
  - ← `gateway` role: gateway — Sends large error JSON and its request ID and receives the annotated bytes [stdio]
  - ← `worker` role: worker — Sends large error JSON and its request ID and receives the annotated bytes [stdio]
  - ← `apiMiddleware` HTTP middleware — Sends error JSON above 1 MiB with the request ID for annotation [stdio]

### Hosted data app — `dataApp`

*Container · Docker*

Analyst-authored Flask, Dash or static app next to the data, reached only through the api's RBAC-checked /apps/\<slug> proxy; wakes on request and sleeps when idle. Its jobs run as one-off containers of the same image and isolation, on a schedule or by hand, with no ports. Its only route out is its egress proxy.

- Uses:
  - → `api` role: api — Agnes API with a scoped token [HTTP]
  - → `stateDisk` Instance data disk — Reads its config.json (clone URL with token, secrets) from its bind-mounted app directory [File]
  - → `dataAppsEgressProxy` dataapps-egress-proxy — Every other outbound connection [CONNECT]
  - → `apiPolicies` Table access policies — Writes allowed policies and reads narrow mapping and group context with a run-scoped token [HTTPS]
- Used by:
  - ← `api` role: api — RBAC-checked proxy to /apps/\<slug> [HTTP / WebSocket]
  - ← `appsRunner` apps-runner — Creates, wakes and sleeps the container, and runs and removes the one-off containers of its jobs [Docker socket]
  - ← `apiDataApps` Hosted data apps — Proxies /apps/\<slug> and bridges WebSockets [HTTP / WebSocket]
  - ← `apiDataAppViews` Agent access to data apps — Calls a declared action with a signed X-Agnes-Viewer assertion and the app's identity headers [HTTP]

### Coordination backend — `coordination`

*Container · in-process | Redis*

Leases, pub/sub, streams, TTL keys and counters behind one contract. A default instance is one app process on the in-process implementation, with no Redis; in-process coordination is process-local. Redis is used only by the opt-in shapes whose processes must share it: the extraction worker lane and the mtier role-split profile, the one shipped shape with more than one web process. Job leases are not here: they live in the jobs table.

- Used by:
  - ← `api` role: api — Rate limits, caches, leases, notifications [in-process or Redis]
  - ← `gateway` role: gateway — Routing leases, replay streams, notification pub/sub [in-process or Redis]
  - ← `worker` role: worker — Singleton leases for some job kinds; publishes notify:{user} [in-process or Redis]
  - ← `telegramBot` Telegram bot — telegram-poll leader lease; publishes notify:{user} [in-process or Redis]
  - ← `apiAppFactory` App factory and process roles — slack-socket-mode leader lease; restarts Socket Mode on slack-secrets-changed [in-process or Redis]
  - ← `apiConfig` Runtime configuration, switches and secrets — Announces a rotated secret so other replicas re-read it [in-process or Redis]
  - ← `apiTelemetry` Metrics, logging and debug panels — Coordination health collector [in-process or Redis]
  - ← `apiAuthProviders` Sign-in providers — Auth rate-limit buckets [in-process or Redis]
  - ← `apiSourceAccess` BigQuery enforcement modes — Single-flight token-refresh lease [in-process or Redis]
  - ← `apiCatalog` Catalog and table metadata API — Catalog cache invalidation [in-process or Redis]
  - ← `apiCollectionsIngest` Collections ingestion — Per-collection ingest lease [in-process or Redis]
  - ← `apiStandingInstructions` Standing instructions — Capture context of the executing turn [in-process or Redis]
  - ← `apiBroker` Secret broker — Per-turn usage counters and the monthly budget cache [in-process or Redis]
  - ← `apiMcpSources` MCP sources — Consumes a one-time Slack posting permit for the approved chat call [in-process or Redis]
  - ← `apiArtifacts` Artifacts API — One-time reader embed and editor preview codes and per-user rate windows [in-process or Redis]
  - ← `apiRender` Render service — Stores single-use render grants [in-process or Redis]
  - ← `apiArtifactsReader` Artifacts reader host — Reader-session end markers, view-as epochs and the spending of embed, preview and live-cursor ticket codes [in-process or Redis]
  - ← `apiArtifactsLiveData` Artifacts live data — Viewer-mode per-reader cache, the single-flight lease of a fetch or certified input run and its progress [in-process or Redis]
  - ← `apiStore` Store guardrails — Review-in-flight marker; reused dry-run verdicts and the per-user dry-run review cap [in-process or Redis]
  - ← `apiDataApps` Hosted data apps — Wake lease and last-request touch [in-process or Redis]
  - ← `apiVaultSecrets` Vault secret endpoints — Publishes slack-secrets-changed [in-process or Redis]
  - ← `apiOnboarding` Onboarding and self-service API — CLI login state; the once-a-minute Refresh my access lease [in-process or Redis]
  - ← `apiUsage` Usage and sessions admin API — One-shot chat tail tickets [in-process or Redis]
  - ← `apiPushDevices` Push devices and notification queue — Pending-card markers and the registration rate limit [in-process or Redis]
  - ← `apiNotify` Notifications and operator mirrors — Publishes notify:{user} [in-process or Redis]
  - ← `apiWalletPayments` Agent wallet payments — Manifest refetch claims [in-process or Redis]
  - ← `apiVoice` Voice calls — Stop requests and call presence [in-process or Redis]
  - ← `apiWeb` Web pages — Readable-link slowdown buckets [in-process or Redis]
  - ← `apiSharepointAccess` SharePoint read scope — Clears every replica's readable-ACL-Set cache on sp-readability-invalidate [in-process or Redis]
  - ← `gwChatApi` Chat API — Join tickets; replay and inbound streams [in-process or Redis]
  - ← `gwAgentSessions` Agent sessions API — Per-session turn lease [in-process or Redis]
  - ← `gwChatManager` ChatManager — Per-user session status pub/sub, push presence for the person's open chat, and grants of one-time Slack posting permits [in-process or Redis]
  - ← `gwRouting` Routing lease — Acquires, renews, reads and releases the chat:{id} lease [in-process or Redis]
  - ← `gwReplay` Replay and inbound streams — chat-out:{id} and chat-in:{id} streams [in-process or Redis]
  - ← `gwNotifications` Notifications WebSocket — Subscribes to notify:{user} [in-process or Redis]
  - ← `gwAgentRuns` Agent runs — Per-job pub/sub channel [in-process or Redis]
  - ← `gwTurnHandoff` Turn handoff and model credentials — Turn record and per-turn usage counters [in-process or Redis]
  - ← `gwSlackBot` Slack bot — Stores and atomically claims Slack binding codes [in-process or Redis]
  - ← `gwVoice` Voice call endpoints — Voice tickets and call leases [in-process or Redis]
  - ← `wkRuntime` Job runtime — Per-job leases such as artifacts-refresh [in-process or Redis]
  - ← `wkPush` Push delivery — Reads presence and pending-card markers [in-process or Redis]
  - ← `wkDeliveries` Outbound deliveries — Content-free background-result notice on the current owner's chat status channel after canonical commit [in-process or Redis]
  - ← `wkSpPermissions` SharePoint permission store — Publishes sp-readability-invalidate after a walk or membership refresh; holds the per-connection users-refresh lease [in-process or Redis]
  - ← `wkSpFreshness` SharePoint freshness — Publishes sp-readability-invalidate after a permission delta, refresh or reconcile [in-process or Redis]
  - ← `wkArtifactsJobs` Artifacts maintenance jobs — artifacts-reconcile lease [in-process or Redis]
  - ← `wkCrawler` SharePoint crawler — Folder reindex Graph calls share the resource-unit budget once a permission walk has started [in-process or Redis]

### App state — `appState`

*Container · PostgreSQL | DuckDB*

Users, groups, grants, table_registry, jobs, chat, knowledge, semantic models, agents, tokens, artifacts (with receipts of text edits and media conversions, composed version parts and look locks) and audit_log. Postgres is required for any role split; the DuckDB backend is frozen.

- Used by:
  - ← `cli` agnes CLI — Break-glass, metric import and repair commands open app state directly on the server host [SQL]
  - ← `api` role: api — Reads and writes app state through the repository factory [SQL]
  - ← `gateway` role: gateway — Chat sessions, messages, agent runs and usage [SQL]
  - ← `worker` role: worker — Claims jobs; writes catalog, knowledge, facts and audit rows [SQL]
  - ← `scheduler` Scheduler — Reads the support-mirror vault secrets to decide whether to schedule support-sync [SQL]
  - ← `stateApplier` DB backend state applier — Starts or stops the Postgres side-car [Docker socket]
  - ← `stateApplier` DB backend state applier — The migrator copies app state between DuckDB and Postgres [SQL]
  - ← `migrate` Schema migrator — alembic upgrade heads [SQL]
  - ← `dataMigrate` DuckDB-to-Postgres copy — Reads the frozen system.duckdb app state [DuckDB]
  - ← `dataMigrate` DuckDB-to-Postgres copy — Copies its rows into Postgres [SQL]
  - ← `oneShotExtract` One-shot extract — Registered keboola rows, the vault storage token when the environment has none, sync_state [SQL]
  - ← `telegramBot` Telegram bot — Resolves users and writes audit rows [SQL]
  - ← `dbBackupJobs` Database backup jobs — Dumps the database and restores it into scratch databases [Docker socket]
  - ← `hostCollector` Host telemetry collector — Reads database-level statistics as the monitoring role [SQL]
  - ← `apiAppFactory` App factory and process roles — Polls process_restart_requests and signals the addressed process [SQL]
  - ← `apiConfig` Runtime configuration, switches and secrets — Fernet-encrypted system_secrets rows; first-boot seed of source_connections [SQL]
  - ← `apiMiddleware` HTTP middleware — Writes the route's declared audit action when the handler wrote none [SQL]
  - ← `apiTelemetry` Metrics, logging and debug panels — Queued-job gauge [SQL]
  - ← `apiAuthProviders` Sign-in providers — Users and Everyone membership, OAuth clients, login audit rows [SQL]
  - ← `apiGroupSync` Identity-provider group sync — Source-owned groups, memberships and sync snapshots [SQL]
  - ← `apiDirectorySync` Directory sync — directory_sync_rows, directory_people, user_org_attributes and org_sources [SQL]
  - ← `apiPatResolver` Caller resolution — Token hashes, users, session participants and agents [SQL]
  - ← `apiAccess` Access gates — user_groups, memberships and resource_grants [SQL]
  - ← `apiIdentityApi` Users, groups and tokens API — Users, groups, members, grants and tokens [SQL]
  - ← `apiRepositories` App-state repositories — Reads and writes app-state rows [SQL]
  - ← `apiAppStateSchema` App-state schema models — Pooled connections, bounded statements, advisory locks; runs the Alembic upgrade to head in-process at startup [SQL]
  - ← `apiDuckdbSessions` DuckDB and DuckLake sessions — system.duckdb on the frozen DuckDB backend [DuckDB]
  - ← `apiQuery` Query API — table_registry rows; query audit rows [SQL]
  - ← `apiRemoteEngines` Remote engines — Remote table_registry rows per engine [SQL]
  - ← `apiPolicies` Table access policies — table_registry rows, group memberships and sync_state [SQL]
  - ← `apiSourceAccess` BigQuery enforcement modes — Per-user source credentials, the enforcement snapshot and session audience [SQL]
  - ← `apiCatalog` Catalog and table metadata API — Registry, metric definitions, glossary terms, column metadata, metadata cache [SQL]
  - ← `apiManifest` Distribution and sync API — sync_state, table_registry and subscriptions [SQL]
  - ← `apiSourceConnections` Source connections — Connections; RBAC-filtered views of system tables [SQL]
  - ← `apiJiraConnector` Jira connector — Jira token and webhook secret from the vault [SQL]
  - ← `apiSemanticApi` Semantic layer API — Semantic models, sources, feedback, mutes and semantic annotations [SQL]
  - ← `apiSemanticEngine` Semantic layer engine — semantic_models, their projections, semantic_annotations and semantic improvement proposals [SQL]
  - ← `apiKnowledgeApi` Corporate memory and knowledge API — memory_items with their usage and dismissals, proposals, memory_open_questions, memory signals from problem reports and answered questions, memory domains, digests and suggestions [SQL]
  - ← `apiCollectionsApi` Collections and fact graph API — Corpora, chunks, the fact graph and ontology drafts [SQL]
  - ← `apiCollectionsIngest` Collections ingestion — corpus_files, corpus_chunks and the derived table's registry row [SQL]
  - ← `apiKnowledgeSearch` Knowledge search — BM25 indexes on the DuckDB backend [DuckDB]
  - ← `apiConversationalAgents` Conversational agent creation — Agents, selected scope, main conversations and idempotency reservations [SQL]
  - ← `apiAgentsApi` Agent profiles API — Agents, scope, agent PATs, schedules, triggers, webhooks and memories [SQL]
  - ← `apiStandingInstructions` Standing instructions — standing_instructions and their revisions [SQL]
  - ← `apiBroker` Secret broker — Broker tickets, llm_calls, the model pin, token budget and fenced durable turn or agent-job routing authority [SQL]
  - ← `apiAgentAuthority` Agent authority and runs — agent_scope, data packages, collections, grants, agent_runs and credentials [SQL]
  - ← `apiMcpSources` MCP sources — mcp_sources, tool_registry, tool grants and source status [SQL]
  - ← `apiMcpConnector` Universal MCP connector — mcp_sources, tool_registry and per-user OAuth tokens [SQL]
  - ← `apiWorkflows` Workflows API — Workflow definitions, activations, runs, approvals and receipts [SQL]
  - ← `apiSearchModelClient` Search model client — Reads the search model API key from the vault on every call [SQL]
  - ← `apiArtifacts` Artifacts API — Artifacts tables, and the editor assistant's per-day spend reservations [SQL]
  - ← `apiRender` Render service — Render jobs, findings and screenshots [SQL]
  - ← `apiArtifactsReader` Artifacts reader host — Artifacts, comments, shares, reader sessions, the asset references of each revision, a public-link reader's visit reports, a reader's live-cursor choice, guest invitations and sign-in challenges, a reader's unsent form answers and the receipts of the answers they sent, and the guest sign-in key in the vault [SQL]
  - ← `apiArtifactsService` Artifacts service — Artifacts, versions, threads, decisions, links and card thumbnail copies [SQL]
  - ← `apiArtifactsSharing` Artifacts sharing — Grants, access requests, watch channels, watches and guest invitations [SQL]
  - ← `apiArtifactsLiveData` Artifacts live data — artifact_data snapshot rows [SQL]
  - ← `apiContentSystems` Content systems — Store entities a ref resolves to [SQL]
  - ← `apiStackApi` Stack and library API — Packages, subscriptions, recipes and grants [SQL]
  - ← `apiLibraryModels` Library read models — Packages, memory domains, grants, subscriptions and agents [SQL]
  - ← `apiMarketplaceApi` Marketplace and Store API — Submissions, versions, installs and grants [SQL]
  - ← `apiMarketplaceServer` Aggregated marketplace server — resource_grants for plugins and Store entities; audit rows [SQL]
  - ← `apiStore` Store guardrails — Submissions, verdicts and Store entities [SQL]
  - ← `apiWorkspaceTemplates` Workspace templates and prompts — Template overrides and sync state [SQL]
  - ← `apiDataApps` Hosted data apps — Data app registry and linked apps [SQL]
  - ← `apiDataAppViews` Agent access to data apps — Agent access state: enabled, synced description, allowed agents [SQL]
  - ← `apiNavPins` Menu pins — Pins [SQL]
  - ← `apiDataAppTables` Data app tables write-back — Table declarations and audit rows [SQL]
  - ← `apiInstanceAdmin` Instance admin and operations — Registry, policies, jobs, usage and audit [SQL]
  - ← `apiVaultSecrets` Vault secret endpoints — Vault rows and audit [SQL]
  - ← `apiOnboarding` Onboarding and self-service API — Onboarding state, prompts, notifications and setup tokens [SQL]
  - ← `apiUsage` Usage and sessions admin API — audit_log, usage, llm_calls, sessions and client telemetry [SQL]
  - ← `apiSessionTelemetry` Session telemetry and search — client_sessions and usage rows [SQL]
  - ← `apiSessionPipeline` Session pipeline — Processor state, knowledge, usage, usage_turns and telemetry session events [SQL]
  - ← `apiLlmObservability` LLM observability and cost — llm_calls ledger and conversation-owned llm_call_intents [SQL]
  - ← `apiProductEvents` Product events — Product events outbox, delivery state and MCP client names [SQL]
  - ← `apiInstanceMirror` Instance mirror routes — Reads settled, eligible sessions and Brain rows; mirror status, samples and the source token in the vault; audit [SQL]
  - ← `apiOpsExport` Ops export admin and provisioning — Provisioning marker and run state; the Storage token in the vault; audit [SQL]
  - ← `apiIssues` Issue reports and support mirror — issue_reports and comments, issue_triage, issue_responder_moves and issue_triage_rubric, and the Issue Connector links, messages and feed events, which Postgres triggers write for linked reports [SQL]
  - ← `apiPushDevices` Push devices and notification queue — Device bindings, delivery ledger with first opens, the chat card report and signing keys in the vault [SQL]
  - ← `apiNotify` Notifications and operator mirrors — Inbox rows and delivery markers [SQL]
  - ← `apiWalletApi` Agent wallet API — Wallet and finance tables [SQL]
  - ← `apiWalletPayments` Agent wallet payments — Wallets, mandates, purchases and notices; the operating key [SQL]
  - ← `apiWalletAccess` Paid access adapters — Access credentials and usage [SQL]
  - ← `apiVoice` Voice calls — voice_calls, phone numbers and vault secrets [SQL]
  - ← `apiWeb` Web pages — Page data [SQL]
  - ← `apiSharepointAccess` SharePoint read scope — corpus_files origin, content dependencies and the read model's inputs [SQL]
  - ← `apiKnowledgeRepository` Personal Knowledge Repository API — knowledge_repositories and knowledge_repository_leases rows [SQL]
  - ← `apiKnowledgeRepositoryGit` Personal Knowledge Repository git — Writer lease check and the per-repository advisory lock held for the whole push [SQL]
  - ← `apiSharedKnowledge` Shared With Me API — knowledge_repository_files, \_chunks and \_links filtered by effective federation_scope; chat_sessions.shared_reads [SQL]
  - ← `apiDirectory` Directory API — org_sources, directory_source_rows, directory_imports, directory_admin_edits and directory_people, and the user_org_attributes read model derived from them; reads users [SQL]
  - ← `apiPeople` People API — job_descriptions, help_records, directory_corrections, agent_units, capabilities and capability_evidence; agents.parent_agent_id, agents.unit_path and agent_contacts.is_backup; reads users, agents, group members and grants [SQL]
  - ← `apiInstanceAdmin` Instance admin and operations — The admin queue counts open directory_corrections and agents whose owner was deactivated [SQL]
  - ← `apiArtifactsPreparedNumbers` Prepared numbers — artifact_prepared_consents and artifact_prepared_results (sealed results, wrapped keys) [SQL]
  - ← `apiBrainScore` Brain Score API — Brain Score sets, questions, Expected answers, Personas, runs, attempts and their grades [SQL]
  - ← `gwChatApi` Chat API — chat_sessions, chat_messages and durable pending-turn receipts [SQL]
  - ← `gwAgentSessions` Agent sessions API — agent_runs, jobs, session artifacts, main conversations, topics and post receipts [SQL]
  - ← `gwChatChannels` Chat Channels — chat_channels, members, scope items, threads, messages, turns and the seat session rows [SQL]
  - ← `gwChatManager` ChatManager — chat_sessions, chat_messages, pending-turn dispatch claims, participants, user_workdirs, unseen agent-post cursors and one chat_card_facts row per card a person could answer [SQL]
  - ← `gwWorkspace` Workspace and profile staging — Agent rows for the spawn-time profile and scope [SQL]
  - ← `gwAgentRuns` Agent runs — agent_runs, the agent_job_protocol outbox, execution profiles and permanent Copilot background lineage/update receipts [SQL]
  - ← `gwToolRuntime` Tools runtime — Run session messages, turn outcomes, usage and the llm_calls ledger [SQL]
  - ← `gwGrounding` Answer grounding and suggestions — table_registry, usage ranking and document rows [SQL]
  - ← `gwArtifacts` Artifact harvest — agent_artifacts rows [SQL]
  - ← `gwSlackBot` Slack bot — Slack binding codes and audit rows [SQL]
  - ← `gwVoice` Voice call endpoints — voice_calls rows [SQL]
  - ← `gwContributedChannels` Contributed channels and Collaborative Sessions — chat_channel_contributions, guard rails, invitations, member requests, tool calls and artifact grants [SQL]
  - ← `gwSharingRules` Sharing Rules and colleagues — agent_exchange_policies [SQL]
  - ← `wkRuntime` Job runtime — claim_next, heartbeat, complete and fail on jobs; LISTEN agnes_jobs wakeup [SQL]
  - ← `wkDocumentSources` Document source synchronization — Reads scoped vault secrets and publishes revision-bound reader access [SQL]
  - ← `wkKnowledgeRepositoryIndex` Personal Knowledge Repository index — knowledge_repository_files, \_chunks and \_links rows and indexed_sha [SQL]
  - ← `wkPush` Push delivery — Devices, delivery ledger, pending Inbox notifications, artifacts, workflows and agents for access checks, PATs, sessions and the signing keys in the vault [SQL]
  - ← `wkProductJobs` Agent, support, voice and wallet jobs — agent_job_protocol, agent_runs, historical scheduled-result messages and receipts, the agent notify outbox, agent tasks and questions, issue_triage and issue_responder_moves, the Issue Connector feed events it numbers and purges, wallet and voice call rows [SQL]
  - ← `wkPersonalAgent` Personal artifact agent — personal_agents, batches, intents, outbox, digest items, digests, the disposition log, missed reports, notes, rules, the spend ledger and mention and share notices [SQL]
  - ← `wkWorkflowWatcher` Workflow watcher — Watch items, the failure streak reset, workflow pause and deputy lookups [SQL]
  - ← `wkDeliveries` Outbound deliveries — Delivery outbox, watch channels and agent webhooks [SQL]
  - ← `wkProductEventsJobs` Product-event jobs — Claims, sends and prunes the outbox [SQL]
  - ← `wkInstanceMirror` Instance mirror job — Upserts marked copies; cursors, the person map, run reports and released samples; deletes copies on reconcile and reset [SQL]
  - ← `wkOpsExport` Ops export job — Reads the ops\_\* views; run state and per-table watermarks; claims and marks the product-events outbox [SQL]
  - ← `wkKeboola` Keboola connector — table_registry, source_connections and connection secrets; sync_state [SQL]
  - ← `wkBigQuery` BigQuery connector — bq_metadata_cache and table_registry [SQL]
  - ← `wkDatabricks` Databricks connector — table_registry and source_connections [SQL]
  - ← `wkSnowflake` Snowflake connector — Connection secrets and table_registry [SQL]
  - ← `wkClaudeEnterprise` Claude Enterprise connector — Connection secrets and table_registry [SQL]
  - ← `wkDriveSync` Scheduled document sync — Connection state, service credentials and document mappings [SQL]
  - ← `wkOrchestrator` SyncOrchestrator — sync_state, view ownership and the rebuild advisory lease [SQL]
  - ← `wkExtractContract` Extract contract and remote-attach gate — source_connections, connection secrets and remote table_registry rows [SQL]
  - ← `wkProfiler` Data profiler — Reads the metric-to-table map [SQL]
  - ← `wkSpPermissions` SharePoint permission store — ACL Sets, ACL Bindings, drive leases, Membership Snapshots and their due-now marks [SQL]
  - ← `wkSpFreshness` SharePoint freshness — Drive generations, delta cursors, folder tree, ACL Sets, ACL Bindings and corpus_files; directory delta cursors and due-now marks on Membership Snapshots; the webhook secret in the vault [SQL]
  - ← `wkCrawler` SharePoint crawler — corpus_files, extraction_runs, connection state, mirrored groups and grants, sensitivity-label observations [SQL]
  - ← `wkAnonymize` Anonymization — Reads or provisions the anonymization/hmac_key vault row [SQL]
  - ← `wkFacts` Fact extraction — Graph facts, the LLM response cache and per-connection facts state [SQL]
  - ← `wkLlmClient` LLM extraction client — Reads the AI key and each named provider's key from system_secrets [SQL]
  - ← `wkMemoryCapture` Corporate memory capture — memory_signals with their claim leases, improvement proposals, memory_items and detection runs [SQL]
  - ← `wkMemoryChecks` Corporate memory checks — memory_checks, check evaluations and runs, the llm_calls ledger for the daily budget [SQL]
  - ← `wkSessionAnalysis` Session facet analysis — Chat sessions and messages, facets, topics and export watermarks [SQL]
  - ← `wkCapabilityEvidence` Capability evidence — capabilities and capability_evidence; reads help_records, artifact_reads, agent_questions, delegations, memory items, certification requests, chat_message_feedback and session_topic_assignments; writes capability_evidence Inbox items to notifications_inbox [SQL]
  - ← `wkGraphRecords` Record Route sweep — Tables, metrics and artifacts it reads, and the Claims and source anchors it writes [SQL]
  - ← `wkExtractionSweep` Graph extraction sweep — Newest indexed change per Collection, and the job it queues [SQL]
  - ← `wkOntologyProposal` Ontology auto proposal — Collection files and chunk text it samples, and the ontology draft it writes [SQL]
  - ← `wkKnowledgePackaging` Knowledge packaging and digests — Corpus chunks and files, file corpora and knowledge_digests [SQL]
  - ← `wkMarketplaceSync` Marketplace sync — marketplace_registry rows and sync state [SQL]
  - ← `wkBrainPages` Brain pages — Subjects, item assignments, restructure history, per-sentence sources, comment links and audit findings; reads memory items and proposals [SQL]
  - ← `wkBrainTesting` Brain test cleanup — Deletes the rows a Brain Score run tagged and marks its test data deleted [SQL]
  - ← `wkArtifactsJobs` Artifacts maintenance jobs — Blob-deletion outbox, reserved versions, counters, usage records, the search index and its heading sections, closing silent visits and their pending engagement webhooks, card thumbnail copies, knowledge import items, checkpoints, reports and credentials [SQL]
  - ← `wkBrainScore` Brain Score runs — Runs, attempts, grades, reserved cost and diagnoses; reads sets, questions and Expected answers [SQL]
  - ← `cliAdminData` Admin commands for data, access and the instance — Break-glass grants, metric import and database repair on the server host [SQL]

### Extracts tree — `extracts`

*Container · Filesystem*

/data/extracts/\<source>/extract.duckdb plus data/\*.parquet: the distribution artifact and the rollback truth for both analytics backends. Written by the worker's connectors and by a few api requests (Jira webhook, collections ingest, MCP source materialization, data-app tables).

- Used by:
  - ← `caddy` Caddy — Serves whole-table parquet downloads straight from the extracts tree after forward_auth to /check-access [File]
  - ← `api` role: api — Serves the parquet downloads Caddy does not; writes Jira, collection, MCP-materialized and data-app table extracts [File]
  - ← `worker` role: worker — Connectors write the extract.duckdb contract [File]
  - ← `oneShotExtract` One-shot extract — Writes the Keboola extract.duckdb and parquet [File]
  - ← `apiDuckdbSessions` DuckDB and DuckLake sessions — Attaches each extract.duckdb read-only on the legacy read path [DuckDB]
  - ← `apiManifest` Distribution and sync API — Streams parquet downloads [File]
  - ← `apiJiraConnector` Jira connector — Monthly issue parquet and extract.duckdb [File]
  - ← `apiCollectionsApi` Collections and fact graph API — Deletes a purged derived table's parquet and drops its view [File]
  - ← `apiCollectionsIngest` Collections ingestion — collection parquet and extract.duckdb [File]
  - ← `apiMcpConnector` Universal MCP connector — Materialized tool results as extract.duckdb and parquet [File]
  - ← `apiDataAppTables` Data app tables write-back — Parquet parts and the extract.duckdb view [File]
  - ← `wkKeboola` Keboola connector — extract.duckdb (\_meta and views) and data/\*.parquet via atomic publish [File]
  - ← `wkBigQuery` BigQuery connector — extract.duckdb remote views and materialized data/\*.parquet [File]
  - ← `wkDatabricks` Databricks connector — data/\*.parquet and extract.duckdb remote views [File]
  - ← `wkSnowflake` Snowflake connector — data/\*.parquet and extract.duckdb views [File]
  - ← `wkClaudeEnterprise` Claude Enterprise connector — data/\*.parquet and extract.duckdb views [File]
  - ← `wkOrchestrator` SyncOrchestrator — Scans and attaches every extract.duckdb read-only; hashes parquet parts [DuckDB]
  - ← `wkExtractContract` Extract contract and remote-attach gate — Publishes parquet atomically; removes orphaned \_remote_attach rows [File]
  - ← `wkProfiler` Data profiler — read_parquet over data/\*.parquet [DuckDB]
  - ← `wkMirror` Object store and distribution mirror — Reads the parquet the manifest already serves [File]

### Analytics plane — `analytics`

*Container · DuckDB | DuckLake*

legacy: a file rebuilt and swapped in atomically; ducklake: catalog in Postgres (required for any role split; a single process may fall back to a DuckDB-file catalog), per-source copy-ingest, readers hold one attach and get MVCC snapshots.

- Used by:
  - ← `api` role: api — Answers read-only queries; some requests rebuild one source [DuckDB]
  - ← `worker` role: worker — Rebuilds master views under the rebuild mutex [DuckDB]
  - ← `oneShotExtract` One-shot extract — Rebuilds the master views once [DuckDB]
  - ← `apiAppFactory` App factory and process roles — Warms the DuckLake reader on api and gateway roles [DuckDB]
  - ← `apiDuckdbSessions` DuckDB and DuckLake sessions — Read-only analytics session; DuckLake reader and writer [DuckDB / DuckLake]
  - ← `apiQuery` Query API — Runs the guarded statement on the master views [DuckDB]
  - ← `apiPolicies` Table access policies — Describes policy-wrapped relations [DuckDB]
  - ← `apiCatalog` Catalog and table metadata API — Sample and schema over local views [DuckDB]
  - ← `apiCollectionsApi` Collections and fact graph API — Purges and rebuilds derived tables when the process holds the worker role [DuckDB]
  - ← `apiMcp` MCP server — Constrained SELECT for /api/mcp/query-table [DuckDB]
  - ← `apiInstanceAdmin` Instance admin and operations — Master-view rebuild after a remote Keboola registration in every role; other rebuilds only with the worker role [DuckDB]
  - ← `wkOrchestrator` SyncOrchestrator — Rebuilds master views, or copy-ingests into DuckLake [DuckDB / DuckLake]

### Computers pool — `computersPool`

*Container · Incus storage pool, btrfs*

The Incus storage pool agnes: every computer's home volume, machine disk and snapshots, and the computer images. As a btrfs pool on the dedicated Computers disk it survives a VM replacement; as a file on the boot disk it is lost with the VM.

- Used by:
  - ← `computersHost` Computers host setup — Creates it, recovers it from the dedicated disk after a VM replacement, grows it [Incus CLI, btrfs]
  - ← `computersRunner` computers-runner — Creates, snapshots, restores and removes home volumes and machines [Incus socket]
  - ← `computer` Computer — Its machine disk and home volume [Incus storage]

### Instance data disk — `stateDisk`

*Container · Filesystem*

DATA_DIR outside the extracts tree: the instance.yaml overlay and .env overlay, chat workspaces, uploaded sessions and CLAUDE.local.md, marketplace clones, Store entities, collection files, packaged knowledge data-app repositories and a private immutable CLI wheel cache.

- Used by:
  - ← `caddy` Caddy — Reads the TLS certificate and key in cert-file mode, the default [File]
  - ← `api` role: api — Config overlay, uploads, clones, collection files and queued backend-switch jobs [File]
  - ← `gateway` role: gateway — Per-user and per-session workspaces [File]
  - ← `worker` role: worker — Marketplace clones, packaged knowledge, collected sessions [File]
  - ← `stateApplier` DB backend state applier — Reads the target flag and queued backend-switch jobs; writes job status, the heartbeat tick and the database block of instance.yaml [File]
  - ← `dataMigrate` DuckDB-to-Postgres copy — Completion marker next to system.duckdb [File]
  - ← `computersHost` Computers host setup — Reads the features and computers blocks of the instance.yaml overlay [File]
  - ← `sandbox` Chat sandbox — Docker provider: the session directory and the user's workspace, bind-mounted [File]
  - ← `dataApp` Hosted data app — Reads its config.json (clone URL with token, secrets) from its bind-mounted app directory [File]
  - ← `telegramBot` Telegram bot — Linked chat ids and pending verification codes as JSON [File]
  - ← `scheduler` Scheduler — Last-run timestamps; reads the instance.yaml overlay [File]
  - ← `appsRunner` apps-runner — Data-app config.json, live memory reserve and shared admission lock [File]
  - ← `hostCollector` Host telemetry collector — Reads the heartbeat and backup marker ages [File]
  - ← `dbBackupJobs` Database backup jobs — Writes dated dumps; reads the backup settings in instance.yaml [Filesystem]
  - ← `apiConfig` Runtime configuration, switches and secrets — Reads instance.yaml and its overlay; writes the .env overlay [File]
  - ← `apiManifest` Distribution and sync API — Uploaded session transcripts and CLAUDE.local.md [File]
  - ← `apiJiraConnector` Jira connector — Raw issue JSON and attachments [File]
  - ← `apiCollectionsApi` Collections and fact graph API — Uploaded collection files [File]
  - ← `apiCollectionsIngest` Collections ingestion — Content-addressed corpus files [File]
  - ← `apiContentSystems` Content systems — Reads a Store version's payload file [File]
  - ← `apiStackApi` Stack and library API — Content-addressed cover images [File]
  - ← `apiMarketplaceApi` Marketplace and Store API — Store entities [File]
  - ← `apiMarketplaceServer` Aggregated marketplace server — Marketplace clones and the bare-repo cache [File]
  - ← `apiStore` Store guardrails — Purges blocked bundles; caches cover-image variants [File]
  - ← `apiDataApps` Hosted data apps — Bare git repositories of internal-mode apps [git]
  - ← `apiInstanceAdmin` Instance admin and operations — Server-config overlay, upgrade-freeze marker and queued backend-switch jobs [File]
  - ← `apiOnboarding` Onboarding and self-service API — Initial workspace settings in the overlay [File]
  - ← `apiUsage` Usage and sessions admin API — Reads session transcripts, tails a chat run.log, stores the chat LLM key in the env overlay [File]
  - ← `apiSessionTelemetry` Session telemetry and search — Searches and purges session transcripts [File]
  - ← `apiSessionPipeline` Session pipeline — Parses session transcripts [File]
  - ← `apiIssues` Issue reports and support mirror — Attachments and screenshots [File]
  - ← `apiNotify` Notifications and operator mirrors — Reads report files to send; stores attachments fetched from the tracker [File]
  - ← `apiKnowledgeRepositoryGit` Personal Knowledge Repository git — One bare repository per person under DATA_DIR/knowledge-repositories [git]
  - ← `apiKnowledgeRepository` Personal Knowledge Repository API — Creates and erases bare repositories; commits removals of Local-Only Paths [git]
  - ← `apiSharedKnowledge` Shared With Me API — Reads shared notes and live labels at the owner's latest commit [git]
  - ← `gwChatApi` Chat API — Stores chat uploads; serves session files from the user's workspace [File]
  - ← `gwProvider` Sandbox providers — Bind-mounts the user's workspace; caches captured CLI wheel bytes for an exact read-only file mount on selected Copilot starts [File]
  - ← `gwWorkspace` Workspace and profile staging — Per-user workspace and session directories [File]
  - ← `gwChatManager` ChatManager — Per-chat runtime generations and workspace snapshots (chat_runtime/) and native marketplace launch snapshots (native_runtime/) [File]
  - ← `gwFileIntake` File intake and previews — Caches rendered deck slides [File]
  - ← `gwArtifactChat` Ask Agnes in artifacts — Writes selection images into the user's uploads directory [File]
  - ← `wkKnowledgeRepositoryIndex` Personal Knowledge Repository index — Reads each person's bare repository at HEAD [git]
  - ← `wkCrawler` SharePoint crawler — Per-connection state files on the frozen DuckDB backend [File]
  - ← `wkSessionCollector` Session collector — Copies home-directory transcripts into /data/user_sessions [File]
  - ← `wkKnowledgePackaging` Knowledge packaging and digests — Packaged knowledge files under DATA_DIR/knowledge [File]
  - ← `wkMarketplaceSync` Marketplace sync — Marketplace clones [File]

## Analyst workstation — `workstation`

The analyst's own machine, converged by agent-client hooks rather than managed: SessionStart runs agnes update, SessionEnd runs agnes push.

- Uses:
  - → `agnes` Agnes — Pulls the RBAC-filtered manifest, and parquet when no signed URL is offered; pushes sessions, CLAUDE.local.md and telemetry
  - → `objectStore` Object store — Downloads parquet from signed URLs
  - → `keboola` Keboola — Lists Storage tables for discover-and-register
  - → `packageIndex` Python package index — Installs and upgrades the CLI's dependencies
- Used by:
  - ← `analyst` Data analyst — Works here

### agnes CLI — `cli`

*Container · Python*

pull, query, snapshot, push, stack, agent, chat, admin and the stdio MCP server. scope=auto runs locally or on the server and says which on stderr.

- Uses:
  - → `caddy` Caddy — Manifest, downloads, queries, push [HTTPS + bearer PAT]
  - → `objectStore` Object store — Downloads parquet from signed URLs, md5-verified [HTTPS]
  - → `keboola` Keboola — agnes admin discover-and-register lists Storage tables [HTTPS]
  - → `appState` App state — Break-glass, metric import and repair commands open app state directly on the server host [SQL]
  - → `objectStore` Object store — Prefers the signed URL, falls back to the app route [HTTPS]
  - → `localAnalytics` Local analytics — Rebuilds views over pulled parquet [DuckDB]
  - → `packageIndex` Python package index — uv resolves the CLI's dependencies on install and self-upgrade [HTTPS]
- Used by:
  - ← `analyst` Data analyst — Runs pull, query, snapshot and chat
  - ← `claudeCode` Claude Code workspace — Skills and hooks shell out to it
  - ← `codex` Codex workspace — Hooks shell out to it

#### Core

##### CLI core and HTTP client — `cliCore`

*Component · Python, Typer*

The Typer entry point that registers every command group, resolves the active profile (~/.config/agnes for the default one, ~/.config/agnes/profiles/\<name> for a named one; AGNES_CONFIG_DIR overrides the root) and owns the shared HTTP clients (cli/client.py and the Arrow client cli/v2_client.py). Through them the PAT goes only as Authorization: Bearer, a 502/503/504 maintenance answer is waited out only on idempotent methods, and a redirect is a hard stop; a few call sites (group refresh, telemetry probe, MCP chat upload, setup-token exchange, version probes, signed-URL fetch) open their own httpx client.

- Uses:
  - → `caddy` Caddy — Every server call: JSON REST with a bearer PAT [HTTPS]
  - → `cliSharedContracts` CLI and server shared contracts — Matches the 401 detail literals [in-process]

##### Sign-in and tokens — `cliAuth`

*Component · Python*

Browser loopback sign-in with a state-bound callback on 127.0.0.1, PAT listing and revocation, and identity commands. The loopback verifies its own state, so a forged callback cannot inject a foreign code.

- Uses:
  - → `apiOnboarding` Onboarding and self-service API — Loopback login: /cli/auth/start and /cli/auth/exchange; /api/me; refresh my SharePoint access [HTTPS]
  - → `apiIdentityApi` Users, groups and tokens API — Personal access tokens under /auth/tokens [HTTPS]
  - → `apiAuthProviders` Sign-in providers — Password login and group refresh [HTTPS]

##### CLI and server shared contracts — `cliSharedContracts`

*Component · Python*

Vocabulary the CLI and the server both import so neither side drifts: the supported AI clients and their capabilities, the launcher word, the 401 detail literals the CLI matches, and transcript-part size caps.

- Used by:
  - ← `apiPatResolver` Caller resolution — Raises the 401 literals the CLI matches [in-process]
  - ← `apiWeb` Web pages — Client capability table [in-process]
  - ← `gwAgentSessions` Agent sessions API — Transcript-part caps [in-process]
  - ← `cliCore` CLI core and HTTP client — Matches the 401 detail literals [in-process]
  - ← `cliConverge` Init, update and hooks — Client ids and the launcher word [in-process]
  - ← `cliClients` User scope and agent-client adapters — Client capability table [in-process]
  - ← `cliAgents` Agents, chat and wallet commands — Transcript-part caps [in-process]

#### Data

##### Pull and distribution sync — `cliPull`

*Component · Python, DuckDB*

agnes pull: reads the RBAC-filtered manifest, downloads only parquet whose md5 changed (signed URL first, the app route as fallback), rebuilds local DuckDB views and syncs the server-managed km\_\* and ka\_\* rule files. A dry run writes nothing, and the km\_\* namespace belongs to the server.

- Uses:
  - → `apiManifest` Distribution and sync API — GET /api/sync/manifest and /api/data/{table}; pull confirmation [HTTPS]
  - → `apiKnowledgeApi` Corporate memory and knowledge API — Memory bundle, knowledge digests and knowledge packages [HTTPS]
  - → `apiDecisions` Company decisions API — Decisions bundle, written to .claude/rules/km_decisions.md [HTTPS]
  - → `apiSemanticApi` Semantic layer API — Semantic-model bundle [HTTPS]
  - → `objectStore` Object store — Downloads a table from its signed URL, md5-verified [HTTPS]
  - → `localAnalytics` Local analytics — Stores parquet and rebuilds local views [DuckDB]
  - → `claudeCode` Claude Code workspace — Writes .claude/rules/km\_\*.md and ka\_\*.md [File]
  - → `apiCatalog` Catalog and table metadata API — Auto-snapshots access-policied tables through /api/v2/scan; agnes watch polls /api/catalog/tables [HTTPS]
- Used by:
  - ← `cliConverge` Init, update and hooks — Runs the data pull step [in-process]
  - ← `cliMcp` Stdio MCP server — pull tool runs the data pull [in-process]

##### Query, catalog and snapshots — `cliQuery`

*Component · Python, DuckDB*

agnes query, catalog, schema, describe, sample, explore, search and snapshot. scope=auto runs read-only on the local DuckDB and falls back to the server with a [scope] note; snapshots materialize filtered remote subsets locally; local runs stay read-only and are spooled as audit events for push. Also searches pulled knowledge packages with the server's retrieval code.

- Uses:
  - → `apiQuery` Query API — Server-side execution: POST /api/query [HTTPS]
  - → `apiCatalog` Catalog and table metadata API — /api/v2/scan for snapshots; schema, sample, catalog, profiles and metrics [HTTPS]
  - → `apiKnowledgeApi` Corporate memory and knowledge API — /api/knowledge/search [HTTPS]
  - → `localAnalytics` Local analytics — Read-only SELECT and local snapshots; pulled knowledge files [DuckDB]
  - → `apiKnowledgeSearch` Knowledge search — Reuses the server's retrieval scoring [in-process]
  - → `cliPush` Session and content upload — Spools local query runs as audit events [File]
- Used by:
  - ← `cliMcp` Stdio MCP server — Snapshot tools and local knowledge search [in-process]

##### Knowledge, semantics and sources commands — `cliKnowledge`

*Component · Python*

Commands over semantic models, the glossary, collections, the fact graph, in-app documentation, the memory items the user receives (list, dismiss, restore, report), the company decision log (agnes decision), the Directory and People (agnes directory: a person, a Unit, a group and the list of groups, search, the unit tree, the caller's Job Description and Correction Reports) and Help Records (agnes help-records), connector attachments and the user's own data-source credentials, plus the bundled CLI skills. Thin REST clients; collection file and job paths and documentation slugs are percent-encoded, other ids are interpolated as typed.

- Uses:
  - → `apiSemanticApi` Semantic layer API — Semantic models, their annotations and feedback [HTTPS]
  - → `apiCatalog` Catalog and table metadata API — Glossary [HTTPS]
  - → `apiCollectionsApi` Collections and fact graph API — Collections and the fact graph [HTTPS]
  - → `apiDecisions` Company decisions API — /api/decisions, /api/decision-requests [HTTPS]
  - → `apiKnowledgeRepository` Personal Knowledge Repository API — agnes knowledge-repo: the caller's own repository, Local-Only Paths, writer lease, search, read and links [HTTPS]
  - → `apiOnboarding` Onboarding and self-service API — Documentation and the connector manifest [HTTPS]
  - → `apiManifest` Distribution and sync API — Connector attachments [HTTPS]
  - → `apiSourceConnections` Source connections — Per-user data-source credentials [HTTPS]
  - → `apiDirectory` Directory API — agnes directory person and unit [HTTPS]
  - → `apiPeople` People API — agnes directory search, units, reporting-lines, job-description and correction; agnes help-records list, decide and record [HTTPS]

#### Workspace convergence

##### Init, update and hooks — `cliConverge`

*Component · Python*

agnes init, onboard, update, update-workspace, self-upgrade and desktop download (the macOS app, checksum-verified before it is saved) plus the client hook entry points: bootstrap an analyst workspace and re-converge it on every SessionStart (CLI upgrade, workspace template, hooks, status line, slash commands, marketplace, pull) under a single-instance lock. Every step is best-effort and every hook ends with '; true'; the update and push hooks run detached, the SessionStart status-line hook runs synchronously to report the previous run's problems, and third-party hooks are left untouched.

- Uses:
  - → `apiOnboarding` Onboarding and self-service API — Server-rendered CLAUDE.md, the initial workspace template, connector params, the CLI wheel, the macOS app [HTTPS]
  - → `claudeCode` Claude Code workspace — Workspace hooks, status line, slash commands and the CLAUDE.md profile block [File]
  - → `codex` Codex workspace — Re-converges the Codex workspace configuration [File]
  - → `grokBot` Grok Bot computer — Copies the marketplace skills into the Bot's skill folder and removes the ones it wrote that the person lost [File]
  - → `cliPull` Pull and distribution sync — Runs the data pull step [in-process]
  - → `cliStack` Stack, library and marketplace commands — Runs the marketplace step [in-process]
  - → `cliSharedContracts` CLI and server shared contracts — Client ids and the launcher word [in-process]
  - → `apiWorkspaceTemplates` Workspace templates and prompts — Applies the initial workspace template with the shared extract and update helpers [in-process]
  - → `cliClients` User scope and agent-client adapters — Runs the user-scope, telemetry and Codex workspace steps [in-process]
  - → `cliPush` Session and content upload — Records the content-export policy and retracts sessions marked private [in-process]
  - → `packageIndex` Python package index — uv resolves dependencies when it installs or self-upgrades the CLI [HTTPS]
- Used by:
  - ← `cliMcp` Stdio MCP server — Finds the session it serves in the Windows process table, shared with the deferred updater [in-process]

##### Session and content upload — `cliPush`

*Component · Python*

Uploads new or grown Claude Code and Codex session transcripts (JWT-shaped tokens redacted), CLAUDE.local.md and spooled local audit events. Honours the private-session list and the workspace content-export policy, where false makes push a no-op for content.

- Uses:
  - → `claudeCode` Claude Code workspace — Reads session transcripts and CLAUDE.local.md [File]
  - → `codex` Codex workspace — Reads Codex rollout files [File]
  - → `apiManifest` Distribution and sync API — POST /api/upload/sessions, local-md and audit-events [HTTPS]
- Used by:
  - ← `cliQuery` Query, catalog and snapshots — Spools local query runs as audit events [File]
  - ← `cliConverge` Init, update and hooks — Records the content-export policy and retracts sessions marked private [in-process]

##### User scope and agent-client adapters — `cliClients`

*Component · Python*

agnes global and agnes telemetry plus the client adapters for Claude Code and Codex: user-scope rails, hooks, MCP entries, plugins and OTLP export settings per client. On anything unexpected it warns and leaves the user's file untouched; Claude-owned JSON is written only through the claude CLI.

- Uses:
  - → `claudeCode` Claude Code workspace — User-scope rails, hook, MCP entry and OTLP environment [File + claude CLI]
  - → `codex` Codex workspace — config.toml with the MCP entry and OTLP exporter; hooks plugin [File + codex CLI]
  - → `apiIdentityApi` Users, groups and tokens API — Mints the telemetry token [HTTPS]
  - → `apiUsage` Usage and sessions admin API — Probes the OTLP ingest endpoint [HTTPS]
  - → `cliSharedContracts` CLI and server shared contracts — Client capability table [in-process]
- Used by:
  - ← `cliConverge` Init, update and hooks — Runs the user-scope, telemetry and Codex workspace steps [in-process]

##### Stdio MCP server — `cliMcp`

*Component · Python, MCP*

The stdio MCP server: foundation tools (catalog, query, describe, collections, issues, data apps) plus RBAC-filtered passthrough tools registered at start. Runs per session inside the chat sandbox and, through agnes global, in Claude Code; its read-only tool set is mirrored in the sandbox runner, so a tool's readOnly annotation must not change silently.

- Uses:
  - → `apiCatalog` Catalog and table metadata API — Catalog, schema and sample tools [HTTPS]
  - → `apiQuery` Query API — Query tool [HTTPS]
  - → `apiCollectionsApi` Collections and fact graph API — Collections tools [HTTPS]
  - → `apiIssues` Issue reports and support mirror — Issue tools [HTTPS]
  - → `apiDataApps` Hosted data apps — Data app tools [HTTPS]
  - → `apiDataAppViews` Agent access to data apps — Data app read and action tools [HTTPS]
  - → `apiMcpSources` MCP sources — Passthrough tools and the caller's own source credentials [HTTPS]
  - → `localAnalytics` Local analytics — Local-scope queries [DuckDB]
  - → `cliPull` Pull and distribution sync — pull tool runs the data pull [in-process]
  - → `cliQuery` Query, catalog and snapshots — Snapshot tools and local knowledge search [in-process]
  - → `apiKnowledgeApi` Corporate memory and knowledge API — knowledge_search tool [HTTPS]
  - → `gwChatApi` Chat API — chat_upload_file tool [HTTPS]
  - → `cliConverge` Init, update and hooks — Finds the session it serves in the Windows process table, shared with the deferred updater [in-process]
- Used by:
  - ← `sandbox` Chat sandbox — Runs the agnes stdio MCP server per session [stdio]

#### Content

##### Stack, library and marketplace commands — `cliStack`

*Component · Python*

agnes stack, library, marketplace, my-stack, store and refresh-marketplace: browse and subscribe the user's stack and keep a per-profile git clone of the RBAC-filtered marketplace registered in Claude Code. The PAT reaches git only through an environment-fed credential helper, never argv; the helper is scoped to the configured marketplace host and unscoped only when no host is configured.

- Uses:
  - → `apiStackApi` Stack and library API — /api/stack, /api/library, /api/my-stack and the share targets (agnes groups list) [HTTPS]
  - → `apiMarketplaceApi` Marketplace and Store API — /api/marketplace and /api/store [HTTPS]
  - → `apiMarketplaceServer` Aggregated marketplace server — Clone and fetch of the per-user marketplace [git smart HTTP]
  - → `claudeCode` Claude Code workspace — Registers the marketplace and installs plugins [claude CLI]
  - → `apiCollectionsApi` Collections and fact graph API — agnes library upload creates a collection and uploads its files [HTTPS]
- Used by:
  - ← `cliConverge` Init, update and hooks — Runs the marketplace step [in-process]

##### Agents, chat and wallet commands — `cliAgents`

*Component · Python*

agnes agent (profiles, execution profile, triggers, memories, runs, schedules), agnes chat (interactive and --jsonl) and agnes wallet. Calls the /api/v1 agent and session API plus /api/chat for chat sessions, uploads and skills; no privileged back channel.

- Uses:
  - → `apiAgentsApi` Agent profiles API — Agent profiles, triggers, memories and schedules [HTTPS]
  - → `apiMonitoring` Monitored indicators — Indicator set management, evaluations and personal attention state [HTTPS]
  - → `gwAgentSessions` Agent sessions API — Responses and multi-turn sessions streamed as AG-UI SSE [HTTPS]
  - → `gwChatApi` Chat API — Chat uploads and sessions [HTTPS]
  - → `apiWalletApi` Agent wallet API — Wallet allowances, mandates, merchants and purchases [HTTPS]
  - → `cliSharedContracts` CLI and server shared contracts — Transcript-part caps [in-process]

##### Publishing commands — `cliPublish`

*Component · Python*

agnes artifact (versions, access requests, decisions, watches), agnes workflow (dsl, validate, import-bpmn, list, show, create, update), design-system, content-system and agnes app for hosted data apps. REST clients only; authorization stays on the server.

- Uses:
  - → `apiArtifacts` Artifacts API — Artifacts, design systems and content systems [HTTPS]
  - → `apiArtifactKnowledgeSpaces` Artifact knowledge spaces — Pages, Space membership and explicit owner-managed agent content editing grants [HTTPS]
  - → `apiStackApi` Stack and library API — Sharing [HTTPS]
  - → `apiDataApps` Hosted data apps — Hosted data apps [HTTPS]
  - → `apiDataAppViews` Agent access to data apps — agent-info, agent-access, views and actions commands [HTTPS]
  - → `apiMarketplaceApi` Marketplace and Store API — Publishes content systems as Store entities [HTTPS]

#### Admin

##### Admin commands for data, access and the instance — `cliAdminData`

*Component · Python*

agnes admin for the registry, metadata, grants and groups, source connections, data packages, metrics, the semantic layer, SharePoint, Jira, support and voice secrets, the Directory (agnes admin directory: source imports, Correction Reports and agents whose owner was deactivated), SSO, service accounts, server config, MCP sources, jobs, processes, doctor and first-run setup. A few break-glass commands run on the server host straight against app state, through the repository factory.

- Uses:
  - → `apiInstanceAdmin` Instance admin and operations — /api/admin registry, config, jobs, processes and doctor [HTTPS]
  - → `apiIdentityApi` Users, groups and tokens API — Groups, grants, users, SSO and service accounts [HTTPS]
  - → `apiSourceConnections` Source connections — Source connections [HTTPS]
  - → `apiVaultSecrets` Vault secret endpoints — Write-only secrets [HTTPS]
  - → `apiManifest` Distribution and sync API — Sync trigger [HTTPS]
  - → `wkLlmClient` LLM extraction client — agnes admin autodoc generates table descriptions [in-process]
  - → `appState` App state — Break-glass grants, metric import and database repair on the server host [SQL]
  - → `apiMcpSources` MCP sources — MCP sources and tool grants [HTTPS]
  - → `apiSemanticApi` Semantic layer API — Semantic models, sources, coverage, feedback, findings and annotations [HTTPS]
  - → `apiCollectionsApi` Collections and fact graph API — SharePoint connections and extraction runs [HTTPS]
  - → `apiStackApi` Stack and library API — Data packages [HTTPS]
  - → `apiCatalog` Catalog and table metadata API — Table metadata and metric import [HTTPS]
  - → `apiIssues` Issue reports and support mirror — Support mirror secrets [HTTPS]
  - → `apiAuthProviders` Sign-in providers — First-run admin bootstrap [HTTPS]
  - → `keboola` Keboola — agnes admin discover-and-register lists Storage tables [HTTPS]
  - → `wkProfiler` Data profiler — agnes admin autodoc-tables prompt and parse core [in-process]
  - → `apiDirectory` Directory API — agnes admin directory import and sources [HTTPS]
  - → `apiPeople` People API — agnes admin directory corrections, decide and orphans [HTTPS]

##### Admin commands for content and observability — `cliAdminContent`

*Component · Python*

agnes admin for activity, analytics, artifacts, telemetry ask, conversations, knowledge digests and packaging, the fact graph, issues, marketplaces, memory domains and corporate memory, news, sessions, contributed skills, store moderation, usage and wallet. REST clients only.

- Uses:
  - → `apiUsage` Usage and sessions admin API — Activity, telemetry, sessions and usage [HTTPS]
  - → `apiKnowledgeApi` Corporate memory and knowledge API — Memory, memory domains and digests [HTTPS]
  - → `apiKnowledgeRepository` Personal Knowledge Repository API — Personal Knowledge Repository counts and erase [HTTPS]
  - → `apiArtifacts` Artifacts API — Artifacts administration [HTTPS]
  - → `apiMarketplaceApi` Marketplace and Store API — Marketplaces, store and contributed skills [HTTPS]
  - → `apiCollectionsApi` Collections and fact graph API — Fact graph [HTTPS]
  - → `apiIssues` Issue reports and support mirror — Issue reports [HTTPS]
  - → `apiInstanceAdmin` Instance admin and operations — Analytics migration and knowledge packaging [HTTPS]
  - → `apiOnboarding` Onboarding and self-service API — News and UI preview feedback [HTTPS]
  - → `apiWalletApi` Agent wallet API — Wallet administration [HTTPS]

##### Status, diagnostics and issues — `cliSupport`

*Component · Python*

agnes status, diagnose, doctor, issue, notifications and changelog: workspace health (initialized, data fresh, hooks active, sessions reaching the server), a redacted support bundle, and filing or following issue reports. status and diagnose share one definition of a locally present table.

- Uses:
  - → `apiInstanceAdmin` Instance admin and operations — Health and doctor [HTTPS]
  - → `apiIssues` Issue reports and support mirror — Issue reports [HTTPS]
  - → `apiOnboarding` Onboarding and self-service API — Notifications and what's new [HTTPS]
  - → `localAnalytics` Local analytics — Counts locally present tables [DuckDB]

### Local analytics — `localAnalytics`

*Container · DuckDB, Parquet*

DuckDB views over pulled parquet, snapshots of remote tables and pulled knowledge packages. A query that lands here costs nothing.

- Used by:
  - ← `cli` agnes CLI — Rebuilds views over pulled parquet [DuckDB]
  - ← `cliPull` Pull and distribution sync — Stores parquet and rebuilds local views [DuckDB]
  - ← `cliQuery` Query, catalog and snapshots — Read-only SELECT and local snapshots; pulled knowledge files [DuckDB]
  - ← `cliMcp` Stdio MCP server — Local-scope queries [DuckDB]
  - ← `cliSupport` Status, diagnostics and issues — Counts locally present tables [DuckDB]

### Claude Code workspace — `claudeCode`

*Container · Claude Code*

The stack materialized: skills, data, memory rules and CLAUDE.md, converged by hooks the CLI writes.

- Uses:
  - → `cli` agnes CLI — Skills and hooks shell out to it
  - → `caddy` Caddy — OTLP session telemetry [HTTPS]
  - → `apiUsage` Usage and sessions admin API — OTLP logs and traces with a telemetry token [HTTPS]
- Used by:
  - ← `analyst` Data analyst — Works here
  - ← `cliPull` Pull and distribution sync — Writes .claude/rules/km\_\*.md and ka\_\*.md [File]
  - ← `cliConverge` Init, update and hooks — Workspace hooks, status line, slash commands and the CLAUDE.md profile block [File]
  - ← `cliPush` Session and content upload — Reads session transcripts and CLAUDE.local.md [File]
  - ← `cliClients` User scope and agent-client adapters — User-scope rails, hook, MCP entry and OTLP environment [File + claude CLI]
  - ← `cliStack` Stack, library and marketplace commands — Registers the marketplace and installs plugins [claude CLI]

### Codex workspace — `codex`

*Container · OpenAI Codex CLI*

The second agent client the CLI converges: config.toml with Agnes's MCP entry and OTLP exporter, a hooks plugin and stack plugins.

- Uses:
  - → `cli` agnes CLI — Hooks shell out to it
  - → `caddy` Caddy — MCP and OTLP telemetry [HTTPS]
- Used by:
  - ← `analyst` Data analyst — Works here
  - ← `cliConverge` Init, update and hooks — Re-converges the Codex workspace configuration [File]
  - ← `cliPush` Session and content upload — Reads Codex rollout files [File]
  - ← `cliClients` User scope and agent-client adapters — config.toml with the MCP entry and OTLP exporter; hooks plugin [File + codex CLI]

### Grok Bot computer — `grokBot`

*Container · Grok Bot*

The cloud computer a Grok Bot works on. It reads skills only from its own skill folder, which the CLI fills with the skills of the person's marketplace plugins when the grok_bot_skills switch is on.

- Used by:
  - ← `analyst` Data analyst — Works here
  - ← `cliConverge` Init, update and hooks — Copies the marketplace skills into the Bot's skill folder and removes the ones it wrote that the person lost [File]

## External systems

- **Amazon Web Services** — `aws`: S3-compatible object storage for the distribution mirror and artifacts. Linked to: `agnes`.
- **Microsoft Azure** — `azure`: Can host an instance; Entra ID and Microsoft Graph. Linked to: `agnes`.
- **Google Cloud** — `gcp`: Hosts the fleet instances; BigQuery, Vertex AI, Cloud Storage and the metadata server. Linked to: `agnes`, `apiArtifactsBlobStore`, `wkBigQuery`.
- **Keboola** — `keboola`: Storage tables pulled through the DuckDB extension or Storage API exports, the Metastore semantic layer, OAuth sign-in and the Keboola MCP server. Linked to: `agnes`, `apiAuthProviders`, `apiCatalog`, `apiDuckdbSessions`, `apiMcpConnector`, `apiPatResolver`, `apiSemanticEngine`, `apiSourceConnections`, `cli`, `cliAdminData`, `oneShotExtract`, `wkKeboola`, `wkOpsExport`, `wkOrchestrator`, `workstation`.
- **Google BigQuery** — `bigquery`: Remote views through the DuckDB BigQuery extension, materialized SQL and per-user passthrough reads, under a dry-run scan cap. Linked to: `agnes`, `apiDuckdbSessions`, `apiQuery`, `apiRemoteEngines`, `apiSourceAccess`, `wkBigQuery`, `wkOrchestrator`.
- **Databricks** — `databricks`: SQL warehouse through the Statement Execution API; Unity Catalog metric views. Linked to: `agnes`, `apiDuckdbSessions`, `apiQuery`, `apiSemanticEngine`, `apiSourceConnections`, `wkDatabricks`, `wkOrchestrator`.
- **Snowflake** — `snowflake`: Attached through DuckDB's snowflake extension for remote rows and materialized SQL; semantic views. Linked to: `agnes`, `apiDuckdbSessions`, `apiQuery`, `apiSemanticEngine`, `apiSourceConnections`, `wkOrchestrator`, `wkSnowflake`.
- **Claude Enterprise Analytics API** — `claudeAnalytics`: Anthropic REST API read with an Analytics API key: per-user token usage and engagement of a Claude Enterprise organization; no prompt content. Linked to: `agnes`, `wkClaudeEnterprise`.
- **Google Drive** — `googleDrive`: Drive v3 REST API for syncing a shared folder under a service account or verifying the file inventory and revisions of an enrolled reader. Linked to: `agnes`, `wkDocumentSources`, `wkDriveSync`.
- **Atlassian Jira** — `jira`: HMAC-signed webhooks plus REST fetches, SLA polls and consistency checks. Linked to: `agnes`, `apiJiraConnector`, `apiSourceConnections`, `apiWorkflows`.
- **Microsoft SharePoint** — `sharepoint`: Per-drive Graph delta crawl with change notifications; item permissions mirrored into grants. Linked to: `agnes`, `apiCollectionsApi`, `wkCrawler`, `wkDocumentSources`, `wkSpFreshness`, `wkSpPermissions`.
- **Microsoft Entra ID** — `entra`: Single-tenant OIDC sign-in, Graph group sync at sign-in and from the Entra group source, and app-only tokens for SharePoint. Linked to: `agnes`, `apiAuthProviders`, `apiCollectionsApi`, `apiDirectorySync`, `apiGroupSync`, `apiIdentityApi`, `wkCrawler`, `wkDocumentSources`, `wkSpFreshness`, `wkSpPermissions`.
- **Google Workspace** — `googleWorkspace`: OIDC sign-in, Admin SDK group sync at sign-in and on a 15-minute staleness check, per-user OAuth for BigQuery passthrough. Linked to: `agnes`, `apiAuthProviders`, `apiDirectorySync`, `apiGroupSync`, `apiSourceAccess`, `apiSourceConnections`.
- **OIDC identity provider** — `oidcIdp`: Okta or another OIDC provider configured at runtime for sign-in; the Okta Management API for group sync. Linked to: `agnes`, `apiAuthProviders`, `apiDirectorySync`, `apiGroupSync`, `apiIdentityApi`.
- **Anthropic API** — `anthropic`: Claude models, reached through the broker or by server-side components. Linked to: `agnes`, `apiBroker`, `gwChatManager`, `gwToolRuntime`, `gwTurnHandoff`, `wkAnonymize`, `wkConvert`, `wkFacts`, `wkLlmClient`, `wkOntologyProposal`, `wkPersonalAgent`, `wkWorkflowWatcher`.
- **Google Vertex AI** — `vertex`: Claude models on Vertex with workload identity, and Gemini models for the in-process LLM runtime. Linked to: `agnes`, `apiBroker`, `gwChatManager`, `gwToolRuntime`, `gwTurnHandoff`, `wkAnonymize`, `wkConvert`, `wkFacts`, `wkLlmClient`, `wkPersonalAgent`, `wkWorkflowWatcher`.
- **Google Gemini API** — `geminiApi`: Gemini models the in-process LLM runtime reaches with the AI key. Linked to: `agnes`, `wkLlmClient`.
- **OpenAI API** — `openaiApi`: OpenAI models the in-process LLM runtime reaches with the AI key. Linked to: `agnes`, `apiBroker`, `wkLlmClient`.
- **OpenAI-compatible endpoint** — `openaiCompat`: LiteLLM, OpenRouter, vLLM or a self-hosted detector: any endpoint the LLM client or anonymization reaches by base URL. Linked to: `agnes`, `apiBroker`, `wkAnonymize`, `wkLlmClient`.
- **Search model server** — `searchModels`: Embedding and re-ranking models, typically vLLM on the instance's own network, that artifact search reaches by the URLs, or the named providers, in the search settings. Linked to: `agnes`, `apiSearchModelClient`.
- **Decision model** — `decisionModel`: A self-hosted model server with Kev's /v1/systemone API, configured per instance (decision_model.url), that answers yes/no questions about a text with a probability: the Brain fast path and session sensitivity can score with it. Linked to: `agnes`, `wkMemoryCapture`, `wkSessionAnalysis`.
- **Sensitivity provider** — `sensitivityProvider`: An organization-hosted sensitivity provider: an optional HTTPS service, configured per instance, that rates conversations for session sensitivity in place of the built-in provider. Linked to: `agnes`, `wkSessionAnalysis`.
- **LLM dispatcher** — `llmDispatcher`: Deprecated optional proxy the broker forwards /v1/messages to instead of Anthropic (LLM_DISPATCHER_URL); the LLM gateway replaces it. Linked to: `agnes`, `apiBroker`.
- **LLM gateway** — `llmGateway`: An Anthropic-compatible endpoint the instance's owner runs, such as a LiteLLM proxy, that chat sends its model calls to when chat.llm.provider is gateway. Linked to: `agnes`, `apiBroker`, `gwChatManager`, `wkPersonalAgent`.
- **Gemini Live API** — `geminiLive`: Realtime voice model for phone and browser calls. Linked to: `agnes`, `apiVoice`.
- **Object store** — `objectStore`: S3-compatible buckets: the parquet distribution mirror behind 15-minute signed URLs, artifact blobs and harvested chat files. Linked to: `agnes`, `apiArtifactsBlobStore`, `apiArtifactsReader`, `apiManifest`, `apiRender`, `cli`, `cliPull`, `gwAgentSessions`, `gwArtifacts`, `gwChatApi`, `wkMirror`, `workstation`.
- **Marketplace git repositories** — `marketplaceRepos`: Admin-registered Claude Code marketplaces cloned nightly, and the asset hosts their metadata points to. Linked to: `agnes`, `wkMarketplaceSync`.
- **Git hosts** — `gitHosts`: Customer git repositories: semantic-model sources, the initial workspace template and agents' git remotes. Linked to: `agnes`, `apiBroker`, `apiSemanticEngine`, `apiWorkspaceTemplates`.
- **DuckDB extension repository** — `duckdbExtensions`: Community and core extensions installed at startup and named by \_remote_attach. Linked to: `agnes`, `apiDuckdbSessions`, `wkOrchestrator`.
- **Public ACME CA** — `acmeCa`: The certificate authority Caddy obtains and renews TLS certificates from over ACME, unless the instance loads its own certificate. Linked to: `agnes`, `caddy`.
- **OTLP backend** — `otlpBackend`: Any OpenTelemetry backend an operator points the host collector at (Dash0, Grafana Cloud, a self-hosted collector); it receives the VM's metrics and masked logs. Linked to: `hostCollector`.
- **cdnjs** — `cdnjs`: Public CDN the browser loads the CodeMirror editor from on /admin/prompts. Linked to: `agnes`, `apiWeb`.
- **Gravatar** — `gravatar`: secure.gravatar.com: avatar images the browser requests for listed people on the admin People and Adoption pages and in a share request's member list, keyed by a SHA-256 hash of each person's email. Linked to: `agnes`, `spaAdminData`.
- **Embed providers** — `embedProviders`: YouTube (www.youtube-nocookie.com), Vimeo (player.vimeo.com), Loom (www.loom.com), Figma (embed.figma.com, www.figma.com) and Google Sheets and Docs (docs.google.com): players and documents the reader's browser frames for links an author marks as embeds, only with the artifact_embeds switch on. Linked to: `agnes`.
- **Hugging Face Hub** — `huggingFaceHub`: Model weights for the self-hosted embedder when the configured model is not baked into the image, and Docling's layout models on the -rich image. Linked to: `agnes`.
- **Python package index** — `packageIndex`: PyPI or an internal mirror: uv resolves the agnes CLI's dependencies on install and self-upgrade, and the server fetches the pinned keboola-mcp-server for Keboola MCP tools. Linked to: `agnes`, `apiMcpConnector`, `cli`, `cliConverge`, `workstation`.
- **Upstream MCP servers** — `externalMcpServers`: Admin-registered remote or stdio MCP servers whose tools Agnes materializes or passes through, and paid MCP endpoints. Linked to: `agnes`, `apiMcpConnector`, `apiWalletAccess`.
- **Slack** — `slack`: Events over HTTP or Socket Mode, threaded replies and artifact watch digests. Linked to: `agnes`, `gwSlackBot`, `wkDeliveries`, `wkProductJobs`.
- **Microsoft Teams** — `msTeams`: Bot Framework Connector: signed activities from 1:1 chats with the Teams bot, and the bot's replies. Linked to: `agnes`, `gwSlackBot`.
- **Google Chat** — `googleChat`: Chat API: direct messages from the organization's Agnes Chat app; Admin SDK Directory API: a person's Workspace user by email; OAuth token endpoint for the service account. Outbound only. Linked to: `agnes`, `apiVaultSecrets`, `wkDeliveries`, `wkPersonalAgent`.
- **Telegram** — `telegram`: Bot API: verification codes, notifications and watch digests. Linked to: `agnes`, `telegramBot`, `wkDeliveries`.
- **Twilio** — `twilio`: Phone calls: signed webhooks and media streams in, enrolment calls and workflow phone calls out. Linked to: `agnes`, `apiVoice`, `gwVoice`.
- **Apple Push Notification service** — `apns`: Delivers push notifications to the Agnes iPhone app: a fixed line and the agent's name, never message content, and silent retracts of answered cards. An APNs auth key of the Apple team that signs the app (one for both environments, or one per environment) serves every instance that pushes to that bundle ID; each instance holds its own copy in its vault with its own push.apns settings. Linked to: `agnes`, `iphoneApp`, `wkPush`.
- **SMTP relay** — `smtpRelay`: Magic links, invites and mention, expiry and grant emails. Linked to: `agnes`, `apiArtifactsReader`, `apiArtifactsSharing`, `apiAuthProviders`, `apiWalletPayments`, `apiWorkflows`, `wkDeliveries`.
- **Public web sites** — `publicWeb`: Public https pages a workflow's web.fetch step reads from the domains the workflow binds, without credentials or cookies, the pages a workflow agent step's web_fetch tool reads from the hosts the step lists, and the sites an agent's browser opens in its Computer, signed in with the Computer's own profile. Linked to: `agnes`, `apiWorkflows`, `computer`, `stepEgressProxy`.
- **Reply mailbox** — `replyMailbox`: The instance's technical IMAP mailbox that receives replies to workflow emails; Agnes reads it read-only. Linked to: `agnes`, `apiWorkflows`.
- **Webhook receivers** — `webhookReceivers`: Owner-registered agent and artifact webhooks, operator chat webhooks and the conversation-export endpoint. Linked to: `agnes`, `apiArtifactsSharing`, `apiNotify`, `apiStackApi`, `wkDeliveries`, `wkSessionAnalysis`.
- **Peer Agnes instance** — `peerAgnes`: Another Agnes instance in an instance mirror: the source a staging instance copies finished sessions and Brain knowledge from, or the target that copies them from this one. Linked to: `agnes`, `apiInstanceMirror`, `wkInstanceMirror`.
- **Support tracker** — `supportTracker`: External issue tracker that receives mirrored problem reports and pushes status changes back. Linked to: `agnes`, `apiIssues`, `apiNotify`, `wkProductJobs`.
- **Issue Connector** — `issueConnector`: A program an admin registers that carries issue reports between the instance and a chat or ticketing tool, calling the connector API with its own scoped token. Linked to: `agnes`, `apiIssues`.
- **OTLP collector** — `otlpCollector`: Admin-configured endpoint for LLM traces and artifact usage logs. Linked to: `agnes`, `apiArtifacts`, `apiBroker`, `apiLlmObservability`, `apiUsage`, `wkArtifactsJobs`.
- **Usage receiver** — `usageReceiver`: The operator-configured HTTPS endpoint product events are sent to, such as a Keboola Stream source. Linked to: `agnes`, `apiProductEvents`, `wkProductEventsJobs`.
- **EVM chain (Base)** — `evmChain`: JSON-RPC node for USDC state and wallet reconciliation. Linked to: `agnes`, `apiWalletPayments`, `wkProductJobs`.
- **x402 merchants and discovery** — `x402Network`: Merchants selling access over x402 payment headers, and the discovery catalog. Linked to: `agnes`, `apiWalletAccess`, `apiWalletPayments`, `wkProductJobs`.
- **Client application** — `clientApp`: Calls a named agent profile with a PAT, or fires a signed trigger webhook, and gets a one-shot or streamed answer. Linked to: `agnes`, `apiAgentsApi`, `apiWorkflows`, `caddy`, `gwAgentSessions`.
- **Apple associated domains CDN** — `appleAssociatedDomains`: Fetches /.well-known/apple-app-site-association from the artifacts host without credentials, caches it and gives it to iPhones that have the app, so artifact links open in it. Linked to: `agnes`, `apiArtifactsReader`, `caddy`, `iphoneApp`.
- **iPhone app** — `iphoneApp`: The native Agnes app for an iPhone: signs in through the browser approval with PKCE, holds its own PAT, chats with the user's agents and registers its APNs device token to receive push notifications. A network-free notification service extension applies each alert's badge count to a SQLite badge store in the App Group container it shares with the app (counts per push binding, no tokens), so the icon badge stays current while the app is closed. Saves artifacts with their Pages on the phone, per server and person, and shows them without a connection in a reader that can send nothing out. Linked to: `analyst`, `apns`, `appleAssociatedDomains`, `appleSpeech`, `caddy`.
- **Apple speech services** — `appleSpeech`: Apple's speech services reached from a person's iPhone, never from the Agnes server, when they dictate a message in the iPhone app: on iOS 26 or later the on-device speech model for the chosen language downloads on first use, and only after the person agrees once for that language, when the phone cannot recognise it on the device, the dictated audio goes to Apple's server speech recognition. The app keeps no audio. Linked to: `iphoneApp`.
- **Identity-aware edge proxy** — `edgeIdentityProxy`: A proxy such as Cloudflare Access in front of Agnes's MCP endpoint: signs a person in with the company identity provider, forwards each MCP call with a signed identity assertion, and publishes the public keys that verify it. Linked to: `apiMcp`, `mcpClients`.
- **MCP client** — `mcpClients`: An MCP-capable tool such as Claude Desktop or Cursor connected to Agnes's MCP server with OAuth 2.1 or a PAT. Linked to: `agnes`, `apiMcp`, `caddy`, `edgeIdentityProxy`.
- **Atlassian Confluence** — `confluence`: Cloud wiki an admin connects for a knowledge import, with OAuth 2.0 (3LO) or an API token, for one allowed site; Agnes inventories its structure, imports one Space at a time into artifacts and verifies an imported Space. Linked to: `agnes`, `apiArtifacts`, `wkArtifactsJobs`.
- **Confluence Cloud** — `confluenceCloud`: Pages and attachments in configured workspaces. Linked to: `agnes`, `wkDocumentSources`, `wkDriveSync`.
- **HCL Domino** — `domino`: Authorized Notes views, document fields and attachments exposed through Domino REST API. Linked to: `agnes`, `wkDocumentSources`.
