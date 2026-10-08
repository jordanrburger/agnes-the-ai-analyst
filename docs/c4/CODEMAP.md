# Agnes code map

Generated from the C4 model in this folder by `python3 scripts/c4.py generate` — do not edit by hand.
Find the element that owns a file with `python3 scripts/c4.py where <path>`, and what a
change does to the model with `python3 scripts/c4.py diff`. The model, its rules and the
commands are described in [README.md](README.md).

## People

- **Data analyst** — `analyst`: Pulls governed parquet to a laptop, works in Claude Code or Codex, publishes what they learn back as corporate memory and artifacts.
- **Business user** — `businessUser`: Asks questions in web chat, Slack, Telegram or by phone; reads artifacts and opens hosted data apps.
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
  - → `jira` Atlassian Jira — Fetches issues, SLA fields and organizations
  - → `sharepoint` Microsoft SharePoint — Delta crawl, permissions and change subscriptions
  - → `entra` Microsoft Entra ID — Signs users in; group sync; app-only Graph tokens
  - → `googleWorkspace` Google Workspace — Signs users in; group sync; passthrough OAuth
  - → `oidcIdp` OIDC identity provider — Signs users in through runtime SSO; Okta group sync
  - → `anthropic` Anthropic API — Sends prompts through the broker and server-side components
  - → `vertex` Google Vertex AI — Sends prompts, keyless
  - → `openaiCompat` OpenAI-compatible endpoint — Sends prompts to a configured base URL
  - → `llmDispatcher` LLM dispatcher — Optionally forwards model calls
  - → `geminiLive` Gemini Live API — Realtime voice sessions
  - → `objectStore` Object store — Mirrors parquet behind signed URLs; stores artifact blobs
  - → `marketplaceRepos` Marketplace git repositories — Clones registered marketplaces nightly
  - → `gitHosts` Git hosts — Clones semantic models and the workspace template; agents' git
  - → `duckdbExtensions` DuckDB extension repository — Installs DuckDB extensions
  - → `externalMcpServers` Upstream MCP servers — Materializes and passes through upstream MCP tools
  - → `slack` Slack — Socket Mode or HTTP events; replies and digests
  - → `telegram` Telegram — Notifications and verification codes
  - → `twilio` Twilio — Enrolment calls
  - → `smtpRelay` SMTP relay — Sends email
  - → `webhookReceivers` Webhook receivers — Signed webhook deliveries and conversation export
  - → `supportTracker` Support tracker — Mirrors problem reports
  - → `otlpCollector` OTLP collector — Exports LLM traces and artifact usage
  - → `evmChain` EVM chain (Base) — Reads USDC state
  - → `x402Network` x402 merchants and discovery — Buys access over x402
  - → `e2b` E2B — kai-agent sandboxes
- Used by:
  - ← `analyst` Data analyst — Pulls governed data, queries, publishes findings
  - ← `businessUser` Business user — Asks questions in chat, Slack, Telegram or by phone; reads artifacts
  - ← `administrator` Administrator — Registers sources, grants access, sets budgets, reviews the audit trail
  - ← `clientApp` Client application — Calls the agent API with a PAT; fires signed trigger webhooks
  - ← `mcpClients` MCP client — Calls Agnes's MCP server
  - ← `workstation` Analyst workstation — Pulls the RBAC-filtered manifest and parquet; pushes sessions, CLAUDE.local.md and telemetry
  - ← `jira` Atlassian Jira — Pushes issue changes as signed webhooks
  - ← `twilio` Twilio — Delivers phone calls as signed webhooks and media streams
  - ← `supportTracker` Support tracker — Pushes status changes of mirrored reports

### Caddy — `caddy`

*Container · Caddy*

TLS termination, security headers and the reverse proxy; the only listener the network reaches. In a role split it routes /api/chat/*, /api/notifications/ws and /api/slack/* to the gateway and everything else to the api; forward_auth to /check-access guards parquet downloads.

- Code: `Caddyfile` `deploy/caddy/**`
- Uses:
  - → `api` role: api — REST, web, MCP, artifacts host and /apps/<slug> [HTTP]
  - → `gateway` role: gateway — /api/chat/*, /api/notifications/ws, /api/slack/* [HTTP]
- Used by:
  - ← `businessUser` Business user — Web chat, server-rendered pages, artifacts and data apps [HTTPS]
  - ← `administrator` Administrator — /admin console [HTTPS]
  - ← `spa` Web SPA — Same-origin JSON REST [HTTPS]
  - ← `cli` agnes CLI — Manifest, downloads, queries, push [HTTPS + bearer PAT]
  - ← `claudeCode` Claude Code workspace — OTLP session telemetry [HTTPS]
  - ← `codex` Codex workspace — MCP and OTLP telemetry [HTTPS]
  - ← `clientApp` Client application — Agent API and trigger webhooks [HTTPS]
  - ← `mcpClients` MCP client — MCP over Streamable HTTP or SSE [HTTPS]
  - ← `cliCore` CLI core and HTTP client — Every server call: JSON REST with a bearer PAT [HTTPS]
  - ← `spaShell` SPA runtime and typed API client — Same-origin JSON REST with the session cookie and X-CSRF-Token [HTTPS]

### Web SPA — `spa`

*Container · React, TypeScript, Vite*

React app running in the browser for every path web/spa-routes.json marks spa: true, plus widget islands mounted in Jinja pages; built into the image and served by the api's SPA shell.

- Uses:
  - → `caddy` Caddy — Same-origin JSON REST [HTTPS]
- Used by:
  - ← `businessUser` Business user — React pages [HTTPS]
  - ← `administrator` Administrator — Admin pages [HTTPS]

#### Runtime

##### SPA runtime and typed API client — `spaShell`

*Component · React, TanStack Router, openapi-fetch*

Browser entry that reads the bootstrap JSON from the server-rendered shell, builds the file-route tree and one openapi-fetch client typed from the OpenAPI snapshot. web/spa-routes.json is the single source of truth for which paths are React, and the bootstrap JSON is the only server-to-client channel.

- Code: `web/src/main.tsx` `web/src/bootstrap.ts` `web/src/router.ts` `web/src/routePattern.ts` `web/src/routeTree.gen.ts` `web/src/routes/__root.tsx` `web/src/api/**` `web/src/components/**` `web/src/styles.css` `web/src/theme/**` `web/src/build-plugins/**` `web/spa-routes.json` `web/mirrors.json` `web/vite.config.ts` `web/package.json` `web/pnpm-lock.yaml` `web/pnpm-workspace.yaml` `web/tsconfig.json` `web/eslint.config.js` `web/.prettierrc` `web/.prettierignore` `web/.gitignore`
- Uses:
  - → `apiWeb` Web pages — Bootstrap JSON (user, CSRF token, routes) and the hashed bundle [HTML + JSON]
  - → `caddy` Caddy — Same-origin JSON REST with the session cookie and X-CSRF-Token [HTTPS]

##### Page patterns — `spaPatterns`

*Component · React*

Shared page building blocks (index, detail and form pages, dialogs, facet filters, state views, section tabs). Pages compose these instead of bespoke layouts, and styling uses --ds-* tokens only.

- Code: `web/src/patterns/**`
- Used by:
  - ← `spaWallet` Wallet pages — Page patterns [in-process]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — Page patterns [in-process]
  - ← `spaAdminStore` Admin pages for the store and marketplaces — Page patterns [in-process]
  - ← `spaCatalog` Catalog, connections and docs pages — Page patterns [in-process]
  - ← `spaArtifacts` Artifacts pages — Page patterns [in-process]
  - ← `spaPersonal` Personal pages — Page patterns [in-process]

#### Pages

##### Wallet pages — `spaWallet`

*Component · React*

The /wallet route family (overview, purchases, allowances, mandates, merchants, notices, access, reconciliation, settings) with typed clients for every /api/v1/wallet endpoint and the wallet UI kit.

- Code: `web/src/features/wallet/api/**` `web/src/features/wallet/shell/**` `web/src/features/wallet/ui/**` `web/src/features/wallet/testing/**` `web/src/features/wallet/assist/**` `web/src/features/wallet/format.ts` `web/src/features/wallet/access/**` `web/src/features/wallet/allowances/**` `web/src/features/wallet/detail/**` `web/src/features/wallet/mandates/**` `web/src/features/wallet/merchants/**` `web/src/features/wallet/notices/**` `web/src/features/wallet/overview/**` `web/src/features/wallet/purchase-detail/**` `web/src/features/wallet/purchases/**` `web/src/features/wallet/reconciliation/**` `web/src/features/wallet/settings/**` `web/src/routes/wallet/**`
- Uses:
  - → `apiWalletApi` Agent wallet API — /api/v1/wallet and /api/v1/wallet/finance [HTTPS]
  - → `spaPatterns` Page patterns — Page patterns [in-process]

##### Admin pages for data, sources, agents and tokens — `spaAdminData`

*Component · React*

React pages for sync, data packages, datasource credentials, semantic sources, MCP sources and tool grants, database state, agents, live chat sessions and tokens. Admin gating is server-side; the page only renders.

- Code: `web/src/features/admin-*/**` `web/src/features/data-package*/**` `web/src/features/datasource-credentials/**` `web/src/features/semantic-sources/**` `web/src/features/sync/**` `web/src/features/mcp-sources/**` `web/src/features/mcp-tool-grants/**` `web/src/features/tokens/**` `web/src/routes/admin/agents.tsx` `web/src/routes/admin/chat.tsx` `web/src/routes/admin/database.tsx` `web/src/routes/admin/data-packages/**` `web/src/routes/admin/datasource-credentials.tsx` `web/src/routes/admin/semantic-sources.tsx` `web/src/routes/admin/sync.tsx` `web/src/routes/admin/mcp-sources.tsx` `web/src/routes/admin/mcp-tools/**` `web/src/routes/admin/tokens.tsx`
- Uses:
  - → `apiInstanceAdmin` Instance admin and operations — Registry, database state, agents and jobs [HTTPS]
  - → `apiManifest` Distribution and sync API — Sync status and trigger [HTTPS]
  - → `apiStackApi` Stack and library API — Data packages [HTTPS]
  - → `apiMcpSources` MCP sources — MCP sources and tool grants [HTTPS]
  - → `apiVaultSecrets` Vault secret endpoints — Datasource credentials [HTTPS]
  - → `apiIdentityApi` Users, groups and tokens API — Tokens and groups [HTTPS]
  - → `apiUsage` Usage and sessions admin API — Live tail of a chat session [WebSocket]
  - → `spaPatterns` Page patterns — Page patterns [in-process]

##### Admin pages for the store and marketplaces — `spaAdminStore`

*Component · React*

React pages for store moderation, submissions and lint, studio domains and authoring suggestions, marketplaces, contributed skills and knowledge digests.

- Code: `web/src/features/store-lint/**` `web/src/features/store-moderation/**` `web/src/features/store-submission*/**` `web/src/features/studio*/**` `web/src/features/marketplaces/**` `web/src/features/contribute-skill/**` `web/src/features/knowledge-digests/**` `web/src/routes/admin/store/**` `web/src/routes/admin/studio/**` `web/src/routes/admin/marketplaces.tsx` `web/src/routes/admin/contribute-skill.tsx` `web/src/routes/admin/knowledge-digests.tsx`
- Uses:
  - → `apiMarketplaceApi` Marketplace and Store API — Store moderation, marketplaces and contributed skills [HTTPS]
  - → `apiKnowledgeApi` Corporate memory and knowledge API — Studio domains, authoring suggestions and digests [HTTPS]
  - → `apiIdentityApi` Users, groups and tokens API — Share requests and grants [HTTPS]
  - → `spaPatterns` Page patterns — Page patterns [in-process]

##### Catalog, connections and docs pages — `spaCatalog`

*Component · React*

Catalog table, package and recipe detail, semantic-layer objects, MCP connection detail and personal connections, MCP connect, advanced setup, in-app documentation, marketplace guides and the hosted data-apps index.

- Code: `web/src/features/catalog-*/**` `web/src/features/semantic-object-detail/**` `web/src/features/connection-detail/**` `web/src/features/my-connections/**` `web/src/features/mcp-connect/**` `web/src/features/setup-advanced/**` `web/src/features/documentation/**` `web/src/features/marketplace-guide/**` `web/src/features/store-examples/**` `web/src/features/data-app*/**` `web/src/routes/catalog/**` `web/src/routes/semantic-layer/**` `web/src/routes/connections/**` `web/src/routes/me/connections.tsx` `web/src/routes/mcp-connect.tsx` `web/src/routes/setup-advanced.tsx` `web/src/routes/documentation/**` `web/src/routes/marketplace/**` `web/src/routes/store/**` `web/src/routes/apps/**`
- Uses:
  - → `apiCatalog` Catalog and table metadata API — Catalog tables and samples [HTTPS]
  - → `apiStackApi` Stack and library API — Data packages, subscriptions and recipes [HTTPS]
  - → `apiSemanticApi` Semantic layer API — Semantic models [HTTPS]
  - → `apiMcpSources` MCP sources — MCP sources and passthrough [HTTPS]
  - → `apiSourceConnections` Source connections — Personal source credentials [HTTPS]
  - → `apiOnboarding` Onboarding and self-service API — MCP connect, advanced setup and documentation [HTTPS]
  - → `apiDataApps` Hosted data apps — Hosted data apps [HTTPS]
  - → `spaPatterns` Page patterns — Page patterns [in-process]

##### Artifacts pages — `spaArtifacts`

*Component · React*

Artifacts list, filters, preview and access requests, design- and content-system pages, and the deck-preview island the Jinja chat page mounts. An island entry must also be a Vite rollup input.

- Code: `web/src/features/artifact*/**` `web/src/islands/**` `web/src/routes/artifacts*.tsx` `web/src/routes/artifacts/**`
- Uses:
  - → `apiArtifacts` Artifacts API — Artifacts, sharing, design systems and content systems [HTTPS]
  - → `gwChatApi` Chat API — Deck island reads a session's deck file [HTTPS]
  - → `spaPatterns` Page patterns — Page patterns [in-process]

##### Personal pages — `spaPersonal`

*Component · React*

The caller's agent memories and memory mining, issue reports (reused by /admin/issues), the notification inbox and agent schedules and runs.

- Code: `web/src/features/user-memory/**` `web/src/features/memory-mining/**` `web/src/features/notifications/**` `web/src/features/issues/**` `web/src/features/agent-schedules/**` `web/src/routes/me/issues.tsx` `web/src/routes/me/memories.tsx` `web/src/routes/me/memory-mining.tsx` `web/src/routes/notifications.tsx` `web/src/routes/agents/**` `web/src/routes/admin/issues.tsx`
- Uses:
  - → `apiAgentsApi` Agent profiles API — Agent memories, schedules and runs [HTTPS]
  - → `apiKnowledgeApi` Corporate memory and knowledge API — Memory mining [HTTPS]
  - → `apiIssues` Issue reports and support mirror — Issue reports [HTTPS]
  - → `apiOnboarding` Onboarding and self-service API — Notification inbox [HTTPS]
  - → `spaPatterns` Page patterns — Page patterns [in-process]

### role: api — `api`

*Container · Python, FastAPI, Uvicorn*

REST routers, server-rendered pages and the MCP servers. Every router is mounted in every role; a request resolves its caller to a principal and is re-checked at every read and write.

- Uses:
  - → `dataApp` Hosted data app — RBAC-checked proxy to /apps/<slug> [HTTP / WebSocket]
  - → `appsRunner` apps-runner — Data-app container control [HTTP]
  - → `appState` App state — Reads and writes app state through the repository factory [SQL]
  - → `analytics` Analytics plane — Answers read-only queries; some requests rebuild one source [DuckDB]
  - → `extracts` Extracts tree — Serves parquet; writes Jira, collection and data-app table extracts [File]
  - → `coordination` Coordination backend — Rate limits, caches, leases, notifications [Redis]
  - → `stateDisk` Instance data disk — Config overlay, uploads, clones and collection files [File]
  - → `worker` role: worker — Queues jobs [job queue]
- Used by:
  - ← `caddy` Caddy — REST, web, MCP, artifacts host and /apps/<slug> [HTTP]
  - ← `gateway` role: gateway — In-process calls into shared api code: broker policy, artifacts, repositories [in-process]
  - ← `scheduler` Scheduler — Calls run-* and other endpoints on offset cadences [HTTP + bearer]
  - ← `sandbox` Chat sandbox — Agnes API and MCP calls; model calls through the broker [HTTP]
  - ← `dataApp` Hosted data app — Agnes API with a scoped token [HTTP]
  - ← `kaiAgent` kai-agent engine — Scoped tickets, MCP proxy and workspace tarball [HTTP]

#### Platform

##### App factory and process roles — `apiAppFactory`

*Component · Python, FastAPI*

create_app() and the lifespan build the one FastAPI application every role runs. Every router and middleware is mounted whatever AGNES_ROLE says; the role only gates background work (the worker loop, ChatManager, rebuild on boot). startup_guards refuses a multi-process topology without Postgres, Redis and explicit shared secrets.

- Code: `app/__init__.py` `app/main.py` `app/roles.py` `app/startup_guards.py` `app/process_restart_watch.py` `app/plugins.py` `app/version.py` `app/legacy_cli.py` `app/serialization.py` `app/file_response.py` `app/utils.py` `app/cursor.py` `src/process_restart.py`
- Uses:
  - → `apiMiddleware` HTTP middleware — Registers the middleware stack [in-process]
  - → `apiWeb` Web pages — Mounts static files, the SPA shell and every REST router [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — Resolves the role and loads instance.yaml at boot [in-process]
  - → `wkRuntime` Job runtime — Starts the worker loop when the worker role is enabled [in-process]
  - → `gwChatManager` ChatManager — Constructs ChatManager when the gateway role is enabled [in-process]
  - → `apiLlmObservability` LLM observability and cost — Configures OTLP trace export [in-process]
  - → `appState` App state — Polls process_restart_requests and signals the addressed process [SQL]
  - → `analytics` Analytics plane — Warms the DuckLake reader on api and gateway roles [DuckDB]
- Used by:
  - ← `apiBroker` Secret broker — Replays agnes API and MCP calls in-process under a minted session token [ASGI]
  - ← `apiMcp` MCP server — Foundation tools call the REST API over loopback with the caller's bearer [HTTP]

##### Runtime configuration, switches and secrets — `apiConfig`

*Component · Python*

instance.yaml (the static file plus the admin-writable overlay, re-read when its fingerprint changes), the switch registry, branding and the Fernet system_secrets vault. A new setting or secret is read from here on every call, never from a new environment variable. config/ ships the loader, the annotated example, the workspace prompt templates and the UI-vocabulary schema.

- Code: `app/instance_config.py` `app/switches.py` `app/config_env_refs.py` `app/branding.py` `app/brand_assets/*.json` `app/support_config.py` `app/connections_seed.py` `app/connection_identity.py` `app/secrets.py` `app/secrets_vault.py` `app/datasource_secrets.py` `config/__init__.py` `config/loader.py` `config/instance.yaml.example` `config/.env.template` `config/claude_md_template.txt` `config/agnes_workspace_template.txt` `config/schemas/**` `config/leak-matrix.example.yaml`
- Uses:
  - → `stateDisk` Instance data disk — Reads instance.yaml and its overlay; writes the .env overlay [File]
  - → `appState` App state — Fernet-encrypted system_secrets rows; first-boot seed of source_connections [SQL]
  - → `coordination` Coordination backend — Announces a rotated secret so other replicas re-read it [Redis]
- Used by:
  - ← `apiAppFactory` App factory and process roles — Resolves the role and loads instance.yaml at boot [in-process]
  - ← `apiEgressSafety` Egress allowlists and outbound safety — Which credential names are configured [in-process]
  - ← `apiIdentityApi` Users, groups and tokens API — SSO client secret and Okta key [in-process]
  - ← `apiRepositories` App-state repositories — Encrypts vault, SSO, source-credential and OAuth-token columns [in-process]
  - ← `apiSourceConnections` Source connections — Vault-encrypted connection and user credentials [in-process]
  - ← `apiAgentsApi` Agent profiles API — Agent credentials and encrypted trigger secrets [in-process]
  - ← `apiMcpSources` MCP sources — Per-user source secrets and OAuth tokens [in-process]
  - ← `apiArtifactsBlobStore` Artifacts blob store — Backend settings and vault-held credentials [in-process]
  - ← `apiDataApps` Hosted data apps — App secrets [in-process]
  - ← `apiVaultSecrets` Vault secret endpoints — Fernet-encrypted system_secrets [in-process]
  - ← `apiIssues` Issue reports and support mirror — Support intake and push secrets [in-process]
  - ← `apiWalletApi` Agent wallet API — Wallet signing key and RPC URL [in-process]
  - ← `wkMirror` Object store and distribution mirror — Distribution bucket and signed-URL mode [in-process]

##### HTTP middleware — `apiMiddleware`

*Component · Python, Starlette*

The middleware wrapping every route on every role: request id, audit timing and fallback, security headers, the Origin and Sec-Fetch-Site CSRF gate, view-as read-only refusal, admin-gate-closed tokens, the artifacts body cap, gzip, and the data-app subdomain rewrite to /apps/<slug>. Streaming paths stay outside response buffering.

- Code: `app/middleware/*.py` `app/data_apps_subdomain.py`
- Uses:
  - → `apiAccess` Access gates — Refuses every non-read under view-as [in-process]
  - → `apiPatResolver` Caller resolution — Verifies the admin-gate-closed claim [in-process]
  - → `apiDataApps` Hosted data apps — Rewrites <slug>.<subdomain> to /apps/<slug> [in-process]
  - → `apiSourceAccess` BigQuery enforcement modes — Opens a per-request enforcement snapshot [in-process]
  - → `appState` App state — Writes the route's declared audit action when the handler wrote none [SQL]
- Used by:
  - ← `apiAppFactory` App factory and process roles — Registers the middleware stack [in-process]

##### Metrics, logging and debug panels — `apiTelemetry`

*Component · Python, OpenTelemetry*

The /metrics Prometheus exposition (HTTP, job queue, coordination and readiness collectors labelled by role and replica), JSON logging with request-to-job correlation, and the dev-only query panels. A collector never raises into a scrape.

- Code: `app/observability/*.py` `app/logging_config.py` `app/job_correlation.py` `app/debug/**`
- Uses:
  - → `apiLlmObservability` LLM observability and cost — OTLP export setup per entry point [in-process]
  - → `appState` App state — Queued-job gauge [SQL]
  - → `coordination` Coordination backend — Coordination health collector [Redis]
- Used by:
  - ← `wkRuntime` Job runtime — Claim, failure, duration and running-job metrics [in-process]

##### Egress allowlists and outbound safety — `apiEgressSafety`

*Component · Python*

Allowlists for every credential-bearing egress (DuckDB extensions, token names, ATTACH hosts through is_attach_host_allowed, LLM base URLs, git hosts, config references), the DNS-pinned SSRF-safe HTTP client, URL and href policies, and secret redaction. A new outbound destination is added here, never bypassed.

- Code: `src/net/**` `src/url_safety.py` `src/redaction.py` `src/secret_masking.py` `src/orchestrator_security.py`
- Uses:
  - → `apiConfig` Runtime configuration, switches and secrets — Which credential names are configured [in-process]
- Used by:
  - ← `apiSemanticEngine` Semantic layer engine — Git host, scheme and token allowlists [in-process]
  - ← `apiMcpConnector` Universal MCP connector — SSRF-safe HTTP transport [in-process]
  - ← `wkKeboola` Keboola connector — Checks the ATTACH host allowlist before a token leaves [in-process]
  - ← `wkDatabricks` Databricks connector — Host allowlist check before a token is sent [in-process]
  - ← `wkSnowflake` Snowflake connector — Host allowlist check before the secret is created [in-process]
  - ← `wkOrchestrator` SyncOrchestrator — Extension, token and attach-host allowlists [in-process]
  - ← `wkExtractContract` Extract contract and remote-attach gate — Pins and normalizes connection endpoints [in-process]
  - ← `wkAnonymize` Anonymization — Detector host and key allowlists [in-process]
  - ← `wkLlmClient` LLM extraction client — Base-URL host allowlist [in-process]

##### Audit log — `apiAudit`

*Component · Python*

log_safe (a never-raising audit write), the closed action CATALOG every audit string must appear in, the declared audit posture of every mutating, read and WebSocket route, request-scoped audit context and retention pruning. New audit writes go through log_safe.

- Code: `src/audit_*.py`
- Uses:
  - → `apiRepositories` App-state repositories — audit_log rows [in-process]
  - → `apiSessionTelemetry` Session telemetry and search — Retention purges session transcripts [in-process]
- Used by:
  - ← `apiSourceAccess` BigQuery enforcement modes — Refresh failures and credential rejections [in-process]
  - ← `wkAnonymize` Anonymization — Audit row when the key is provisioned [in-process]

#### Identity and access

##### Sign-in providers — `apiAuthProviders`

*Component · Python, OIDC*

Google OIDC, Microsoft Entra (single tenant enforced), runtime SSO presets (Entra, Okta, generic OIDC), email magic link, password, Keboola OAuth with multi-project provisioning, the MCP OAuth 2.1 authorization server and outbound connect state. One provisioning path and one login audit row for every provider, behind per-IP rate limits keyed on the trusted client IP.

- Code: `app/auth/__init__.py` `app/auth/providers/*.py` `app/auth/router.py` `app/auth/_common.py` `app/auth/email_templates.py` `app/auth/login_audit.py` `app/auth/provisioning.py` `app/auth/provider_registry.py` `app/auth/sso_presets.py` `app/auth/public_url.py` `app/auth/rate_limit.py` `app/auth/client_ip.py` `app/auth/keboola_provisioning.py` `app/keboola_identity.py` `app/auth/oauth_connect_state.py` `app/auth/source_connect_state.py` `app/auth/mcp_oauth.py`
- Uses:
  - → `googleWorkspace` Google Workspace — OIDC sign-in; per-user data OAuth [OIDC]
  - → `entra` Microsoft Entra ID — Single-tenant OIDC [OIDC]
  - → `oidcIdp` OIDC identity provider — Runtime SSO presets [OIDC]
  - → `keboola` Keboola — OAuth sign-in, token verification and project provisioning [HTTPS]
  - → `smtpRelay` SMTP relay — Magic-link, invite and password-reset mail [SMTP]
  - → `apiGroupSync` Identity-provider group sync — Applies identity-provider groups on the sign-in callback [in-process]
  - → `appState` App state — Users and Everyone membership, OAuth clients, login audit rows [SQL]
  - → `coordination` Coordination backend — Auth rate-limit buckets [Redis]
- Used by:
  - ← `apiMcp` MCP server — OAuth 2.1 access tokens [in-process]

##### Identity-provider group sync — `apiGroupSync`

*Component · Python*

Mirrors identity-provider groups into user_group_members one source at a time: Google through the Admin SDK Directory with keyless domain-wide delegation, Entra through Graph transitiveMemberOf, Okta through its Management API. Runs at sign-in and on a per-request staleness check at most every 15 minutes per user. A source error never clears memberships, and a source never touches groups it did not create.

- Code: `app/auth/group_sync.py` `app/auth/microsoft_group_sync.py` `app/auth/group_resync.py` `app/auth/group_sources/*.py`
- Uses:
  - → `googleWorkspace` Google Workspace — Directory groups.list [HTTPS]
  - → `entra` Microsoft Entra ID — transitiveMemberOf [Microsoft Graph]
  - → `oidcIdp` OIDC identity provider — Okta users and groups [HTTPS]
  - → `appState` App state — Source-owned groups, memberships and sync snapshots [SQL]
- Used by:
  - ← `apiAuthProviders` Sign-in providers — Applies identity-provider groups on the sign-in callback [in-process]
  - ← `apiPatResolver` Caller resolution — Schedules a group resync when stale [in-process]
  - ← `apiAccess` Access gates — Self-heals a denial with a group resync [in-process]

##### Caller resolution — `apiPatResolver`

*Component · Python*

Turns the caller's credential into an identity: cookie or bearer JWT or PAT by hash lookup, expiry and revocation with a first-use-from-new-IP audit, plus the scheduler secret and X-StorageApi-Token. The result is a user or a restricted SessionPrincipal, AgentPrincipal or DataAppViewerPrincipal, whose authority is rebuilt live on every request and never takes the Admin short-circuit.

- Code: `app/auth/dependencies.py` `app/auth/pat_resolver.py` `app/auth/jwt.py` `app/auth/token_hash.py` `app/auth/session_principal.py` `app/auth/session_binding.py` `app/auth/data_app_viewer.py` `app/auth/keboola_header.py` `app/auth/scheduler_token.py` `app/auth/system_users.py` `app/services/memory_curator_profile.py`
- Uses:
  - → `apiAgentAuthority` Agent authority and runs — Builds the AgentPrincipal intersection per request [in-process]
  - → `apiGrants` Grant resolution — Owner and viewer intersection for data-app viewers [in-process]
  - → `apiGroupSync` Identity-provider group sync — Schedules a group resync when stale [in-process]
  - → `cliSharedContracts` CLI and server shared contracts — Raises the 401 literals the CLI matches [in-process]
  - → `keboola` Keboola — Verifies an X-StorageApi-Token [HTTPS]
  - → `appState` App state — Token hashes, users, session participants and agents [SQL]
- Used by:
  - ← `apiMiddleware` HTTP middleware — Verifies the admin-gate-closed claim [in-process]
  - ← `apiAccess` Access gates — Resolves the caller [in-process]
  - ← `apiMcp` MCP server — PAT authentication [in-process]
  - ← `apiArtifactsReader` Artifacts reader host — Bearer and PAT resolution for API callers [in-process]
  - ← `apiMarketplaceServer` Aggregated marketplace server — PAT from HTTP Basic [in-process]
  - ← `apiWeb` Web pages — Resolves the cookie session [in-process]

##### Access gates — `apiAccess`

*Component · Python*

require_admin, require_resource_access and can_access over user_groups and resource_grants with the ResourceType registry, plus admin elevation pause, read-only view-as, the human-witnessed and deny-principal guards and the auth_context classifier every page model takes. Admin short-circuits only for unrestricted humans; chat visibility needs an explicit grant.

- Code: `app/auth/access.py` `app/auth/admin_gate.py` `app/auth/elevation.py` `app/auth/view_as.py` `app/auth/human_witnessed.py` `app/auth_context.py` `app/resource_types.py` `app/chat/session_principal_guard.py`
- Uses:
  - → `apiPatResolver` Caller resolution — Resolves the caller [in-process]
  - → `apiGroupSync` Identity-provider group sync — Self-heals a denial with a group resync [in-process]
  - → `appState` App state — user_groups, memberships and resource_grants [SQL]
- Used by:
  - ← `apiMiddleware` HTTP middleware — Refuses every non-read under view-as [in-process]
  - ← `apiGrants` Grant resolution — Delegates every check to can_access [in-process]
  - ← `apiIdentityApi` Users, groups and tokens API — Admin and resource gates [in-process]
  - ← `apiPolicies` Table access policies — Resolves the caller principal and grants [in-process]
  - ← `apiArtifactsReader` Artifacts reader host — Owner and admin checks for manage-level actions [in-process]
  - ← `apiLibraryModels` Library read models — Classifies the caller and checks grants [in-process]
  - ← `apiWeb` Web pages — Page gating [in-process]
  - ← `gwGrounding` Answer grounding and suggestions — Checks RBAC before linking a document [in-process]

##### Grant resolution — `apiGrants`

*Component · Python*

Table-grain checks (can_access_table, get_accessible_tables, PAT surface all or stack, failing closed to stack) over can_access, the closed sets of grant scopes and sources, co-session grant intersection without the Admin short-circuit, SharePoint audience classes, and the service-account and identity naming rules.

- Code: `src/rbac.py` `src/grant_*.py` `src/audience_classes.py` `src/service_accounts.py` `src/user_identity.py` `src/entra_identity.py`
- Uses:
  - → `apiAccess` Access gates — Delegates every check to can_access [in-process]
  - → `apiLibraryModels` Library read models — Resolves stack-surface PATs to the caller's stack [in-process]
  - → `apiRepositories` App-state repositories — resource_grants, groups and memberships [in-process]
- Used by:
  - ← `apiPatResolver` Caller resolution — Owner and viewer intersection for data-app viewers [in-process]
  - ← `apiSqlGate` SQL gate — Readable-view checks [in-process]
  - ← `apiLibraryModels` Library read models — Table RBAC [in-process]
  - ← `gwGrounding` Answer grounding and suggestions — Accessible tables for the data overview [in-process]
  - ← `wkCrawler` SharePoint crawler — One naming rule for mirrored Entra groups [in-process]

##### Users, groups and tokens API — `apiIdentityApi`

*Component · FastAPI*

Groups, members and resource grants admin, /api/users, personal access tokens, service accounts, external SSO configuration, the Okta group source and the share-request queue. Membership rows carry a source so sign-in group sync cannot clobber admin-added members; SSO and Okta secrets are write-only.

- Code: `app/api/access.py` `app/api/users.py` `app/api/tokens.py` `app/api/admin_service_accounts.py` `app/api/admin_sso.py` `app/api/admin_group_sources.py` `app/api/share_requests_admin.py` `app/api/_display_name.py`
- Uses:
  - → `apiAccess` Access gates — Admin and resource gates [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — SSO client secret and Okta key [in-process]
  - → `oidcIdp` OIDC identity provider — Validates SSO discovery and tests the Okta client [HTTPS]
  - → `appState` App state — Users, groups, members, grants and tokens [SQL]
- Used by:
  - ← `cliAuth` Sign-in and tokens — Personal access tokens under /auth/tokens [HTTPS]
  - ← `cliClients` User scope and agent-client adapters — Mints the telemetry token [HTTPS]
  - ← `cliAdminData` Admin commands for data, access and the instance — Groups, grants, users, SSO and service accounts [HTTPS]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — Tokens and groups [HTTPS]
  - ← `spaAdminStore` Admin pages for the store and marketplaces — Share requests and grants [HTTPS]

#### App state

##### Repositories factory — `apiRepoFactory`

*Component · Python*

The _REGISTRY plus one *_repo() function per repository, resolving on every call the DuckDB or Postgres class for the active backend. A Postgres-only key on DuckDB raises RequiresPostgresBackend, answered as a typed 501. Callers never instantiate a repository class.

- Code: `src/repositories/__init__.py` `src/repositories/_orchestration_mixins.py` `src/repository_errors.py` `src/db_state_machine.py` `src/db_transient.py`
- Uses:
  - → `apiRepositories` App-state repositories — Constructs the class registered for the active backend [in-process]
  - → `apiAppStateSchema` App-state schema models — Postgres repositories get the SQLAlchemy engine [in-process]
  - → `apiDuckdbSessions` DuckDB and DuckLake sessions — DuckDB repositories get a system.duckdb cursor [in-process]

##### App-state repositories — `apiRepositories`

*Component · Python, SQLAlchemy, DuckDB*

Every app-state repository, one module per table family: identity and grants, the data catalog and connections, the semantic layer, knowledge and memory, marketplace and store, MCP sources, artifacts, audit and usage, jobs and notifications, chat and agents, collections and the fact graph. New ones are Postgres-only (<name>_pg.py); a method change on a frozen DuckDB and Postgres pair changes both files.

- Code: `src/repositories/**`
- Uses:
  - → `appState` App state — Reads and writes app-state rows [SQL]
  - → `apiConfig` Runtime configuration, switches and secrets — Encrypts vault, SSO, source-credential and OAuth-token columns [in-process]
  - → `apiKnowledgeSearch` Knowledge search — BM25 indexes on the DuckDB backend [in-process]
- Used by:
  - ← `apiAudit` Audit log — audit_log rows [in-process]
  - ← `apiGrants` Grant resolution — resource_grants, groups and memberships [in-process]
  - ← `apiRepoFactory` Repositories factory — Constructs the class registered for the active backend [in-process]
  - ← `apiKnowledgeSearch` Knowledge search — Candidate chunks, knowledge items, metrics and glossary [in-process]

##### App-state schema models — `apiAppStateSchema`

*Component · Python, SQLAlchemy*

The pooled SQLAlchemy engine with statement timeouts, the Alembic head check and startup upgrade, cross-process advisory leases (rebuild, seed, knowledge, export) and one model module per table cluster on Base.metadata. A new app-state table is a model here plus an Alembic revision, never a src/db.py ladder step.

- Code: `src/db_pg.py` `src/models/**`
- Uses:
  - → `appState` App state — Pooled connections, bounded statements, advisory locks [SQL]
  - → `migrate` Schema migrator — Checks and upgrades the schema at startup [Alembic]
- Used by:
  - ← `apiRepoFactory` Repositories factory — Postgres repositories get the SQLAlchemy engine [in-process]

##### DuckDB and DuckLake sessions — `apiDuckdbSessions`

*Component · Python, DuckDB*

Every DuckDB session: the frozen system.duckdb ladder, the read-only analytics reader (per-request ATTACH of extract.duckdb files on legacy, one long-lived DuckLake reader otherwise), the DuckLake writer singleton and the startup install of community extensions. The query read path never installs an extension, writes, or reaches the network beyond its registered remote catalogs.

- Code: `src/db.py` `src/duckdb_conn.py` `src/analytics_backend.py` `src/ducklake_session.py` `src/remote_extension_prewarm.py`
- Uses:
  - → `analytics` Analytics plane — Read-only analytics session; DuckLake reader and writer [DuckDB / DuckLake]
  - → `extracts` Extracts tree — Attaches each extract.duckdb read-only on the legacy read path [DuckDB]
  - → `appState` App state — system.duckdb on the frozen DuckDB backend [DuckDB]
  - → `wkExtractContract` Extract contract and remote-attach gate — Replays _remote_attach only for registered remote sources [in-process]
  - → `apiSourceAccess` BigQuery enforcement modes — Wraps the reader in the BigQuery passthrough guard [in-process]
  - → `apiPolicies` Table access policies — Registers the agnes_hmac policy function [in-process]
  - → `bigquery` Google BigQuery — Re-attaches remote catalogs per read [DuckDB BigQuery extension]
  - → `keboola` Keboola — Re-attaches remote catalogs per read [DuckDB Keboola extension]
  - → `snowflake` Snowflake — Attaches for remote rows [DuckDB Snowflake extension]
  - → `databricks` Databricks — Optional Unity Catalog ATTACH [DuckDB uc_catalog]
  - → `duckdbExtensions` DuckDB extension repository — Installs community extensions at startup [HTTPS]
- Used by:
  - ← `apiRepoFactory` Repositories factory — DuckDB repositories get a system.duckdb cursor [in-process]
  - ← `apiSqlGate` SQL gate — Catalog snapshot of local relations [in-process]
  - ← `wkOrchestrator` SyncOrchestrator — Takes the DuckLake writer singleton [in-process]

#### Data access and query

##### Query API — `apiQuery`

*Component · FastAPI, DuckDB*

POST /api/query (SELECT and WITH only, per-view RBAC, access-policy substitution, remote-engine dispatch) and the admin-only hybrid query. Its guard helpers are imported by remote query, the SQL gate, artifacts live data and the worker, so a change here changes every SQL entry point; the hybrid route skips grants and policies and stays behind require_admin_all_surface.

- Code: `app/api/query.py` `app/api/query_hybrid.py` `app/api/access_policy_http.py`
- Uses:
  - → `apiSqlGate` SQL gate — Per-view verdict for every referenced relation [in-process]
  - → `apiPolicies` Table access policies — Substitutes the table's policy [in-process]
  - → `apiRemoteEngines` Remote engines — Routes a remote statement to its one engine [in-process]
  - → `analytics` Analytics plane — Runs the guarded statement on the master views [DuckDB]
  - → `bigquery` Google BigQuery — Remote push-down under the dry-run scan cap [DuckDB BigQuery extension]
  - → `databricks` Databricks — Remote execution, byte-limited [Statement Execution API]
  - → `snowflake` Snowflake — Registry-gated sf.* paths inside DuckDB [DuckDB Snowflake extension]
  - → `appState` App state — table_registry and sync_state; query audit rows [SQL]
- Used by:
  - ← `apiCatalog` Catalog and table metadata API — Reuses the query guards and quota for sample and scan [in-process]
  - ← `apiArtifactsLiveData` Artifacts live data — run_catalog_query with RBAC, policies and engine caps [in-process]
  - ← `cliQuery` Query, catalog and snapshots — Server-side execution: POST /api/query [HTTPS]
  - ← `cliMcp` Stdio MCP server — Query tool [HTTPS]

##### SQL gate — `apiSqlGate`

*Component · Python*

Parses submitted SQL with DuckDB's own parser, resolves every relation against a catalog snapshot and refuses file paths, internal extract tables, ungranted catalogs and functions outside the allowlist, failing closed with 503 when it cannot verify. Also quote_ident (the one identifier quoting), identifier validation, per-dialect lexical masking, statement deadlines and length limits; nothing builds SQL by formatting a quoted name itself.

- Code: `src/sql_gate/**` `src/query_deadline.py` `src/query_error_hints.py` `src/sql_length.py` `src/sql_ident.py` `src/sql_safe.py` `src/sql_masking.py` `src/identifier_validation.py` `src/duckdb_sql_lexer.py` `src/googlesql_lexer.py` `src/registry_view_name.py`
- Uses:
  - → `apiDuckdbSessions` DuckDB and DuckLake sessions — Catalog snapshot of local relations [in-process]
  - → `apiGrants` Grant resolution — Readable-view checks [in-process]
- Used by:
  - ← `apiQuery` Query API — Per-view verdict for every referenced relation [in-process]
  - ← `apiRemoteEngines` Remote engines — Gates hybrid SQL; dialect masking [in-process]

##### Remote engines — `apiRemoteEngines`

*Component · Python*

Detects which registered remote rows a statement names per engine (BigQuery and Databricks are registered) and refuses a statement straddling two (remote_cross_engine_unsupported) without executing anything; also the engine behind the hybrid query, which validates BigQuery sub-queries, pre-checks COUNT, fetches Arrow and joins in DuckDB.

- Code: `src/remote_engines.py` `src/remote_query.py`
- Uses:
  - → `apiSqlGate` SQL gate — Gates hybrid SQL; dialect masking [in-process]
  - → `apiSourceAccess` BigQuery enforcement modes — Refuses passthrough BigQuery references [in-process]
  - → `wkBigQuery` BigQuery connector — Sub-query COUNT pre-check and Arrow fetch [in-process]
  - → `wkDatabricks` Databricks connector — Ships the statement to the warehouse [in-process]
  - → `appState` App state — Remote table_registry rows per engine [SQL]
- Used by:
  - ← `apiQuery` Query API — Routes a remote statement to its one engine [in-process]
  - ← `apiArtifactsLiveData` Artifacts live data — Validates remote references in a manifest [in-process]

##### Table access policies — `apiPolicies`

*Component · Python, DuckDB*

Binds a table's one admin-authored SQL policy to the caller's $user_email, $user_id and $user_groups; every server-side read substitutes it for the table, filtering rows and masking columns, transpiled per engine dialect. Includes the save-time validator, the no-SQL builder and the agnes_hmac function.

- Code: `src/access_policy*.py`
- Uses:
  - → `apiAccess` Access gates — Resolves the caller principal and grants [in-process]
  - → `wkAnonymize` Anonymization — agnes_hmac keyed by the instance anonymization key [in-process]
  - → `analytics` Analytics plane — Describes policy-wrapped relations [DuckDB]
  - → `appState` App state — table_registry rows and access_policy_revisions [SQL]
- Used by:
  - ← `apiDuckdbSessions` DuckDB and DuckLake sessions — Registers the agnes_hmac policy function [in-process]
  - ← `apiQuery` Query API — Substitutes the table's policy [in-process]

##### BigQuery enforcement modes — `apiSourceAccess`

*Component · Python*

Per connection and table BigQuery enforcement: service reads with the connection identity; passthrough reads as the asking person under their own delegated Google token, with no materialized or shared copy, no source mixing and no view-as. Dry-runs statements to collect referenced tables and refreshes delegated tokens single-flight.

- Code: `src/source_access/**`
- Uses:
  - → `bigquery` Google BigQuery — Dry-runs statements to collect referenced tables [BigQuery jobs API]
  - → `googleWorkspace` Google Workspace — Refreshes each person's delegated token [OAuth 2.0]
  - → `coordination` Coordination backend — Single-flight token-refresh lease [Redis]
  - → `apiAudit` Audit log — Refresh failures and credential rejections [in-process]
  - → `appState` App state — Per-user source credentials, the enforcement snapshot and session audience [SQL]
- Used by:
  - ← `apiMiddleware` HTTP middleware — Opens a per-request enforcement snapshot [in-process]
  - ← `apiDuckdbSessions` DuckDB and DuckLake sessions — Wraps the reader in the BigQuery passthrough guard [in-process]
  - ← `apiRemoteEngines` Remote engines — Refuses passthrough BigQuery references [in-process]
  - ← `wkBigQuery` BigQuery connector — Per-user delegated credentials for passthrough reads [in-process]

##### Catalog and table metadata API — `apiCatalog`

*Component · FastAPI, Arrow*

/api/catalog profiles, /api/v2 catalog, schema, sample and scan (the snapshot path, Arrow IPC), metrics, glossary and column-metadata CRUD, and the scheduled BigQuery metadata refresh. where_validator.py is the single predicate perimeter before BigQuery; the v2 quota is per process, so caps multiply per replica.

- Code: `app/api/catalog.py` `app/api/metadata.py` `app/api/metrics.py` `app/api/glossary.py` `app/api/v2_catalog.py` `app/api/v2_schema.py` `app/api/v2_sample.py` `app/api/v2_scan.py` `app/api/v2_arrow.py` `app/api/v2_cache.py` `app/api/v2_quota.py` `app/api/where_validator.py` `app/api/_metadata_models.py` `app/api/bq_metadata_refresh.py` `app/api/cache_warmup.py`
- Uses:
  - → `apiQuery` Query API — Reuses the query guards and quota for sample and scan [in-process]
  - → `wkBigQuery` BigQuery connector — Labelled snapshot scans and metadata refresh [in-process]
  - → `wkDatabricks` Databricks connector — Remote schema and scan [in-process]
  - → `wkSnowflake` Snowflake connector — Remote schema [in-process]
  - → `analytics` Analytics plane — Sample and schema over local views [DuckDB]
  - → `keboola` Keboola — Pushes column metadata [Storage API]
  - → `coordination` Coordination backend — Catalog cache invalidation [Redis]
  - → `appState` App state — Registry, metric definitions, glossary terms, column metadata, metadata cache [SQL]
- Used by:
  - ← `apiWorkspaceTemplates` Workspace templates and prompts — Metrics and semantic models rendered into CLAUDE.md [in-process]
  - ← `cliQuery` Query, catalog and snapshots — /api/v2/scan for snapshots; schema, sample, catalog, profiles and metrics [HTTPS]
  - ← `cliKnowledge` Knowledge, semantics and sources commands — Glossary [HTTPS]
  - ← `cliMcp` Stdio MCP server — Catalog, schema and sample tools [HTTPS]
  - ← `spaCatalog` Catalog, connections and docs pages — Catalog tables and samples [HTTPS]

##### Distribution and sync API — `apiManifest`

*Component · FastAPI*

GET /api/sync/manifest (the caller's tables with sync_state md5 and optional 15-minute signed URLs), parquet download and the /check-access target of Caddy's forward_auth, sync trigger and settings, attachment download and the agnes push upload. The trigger only queues data-refresh; sync.py also holds the _run_sync body the worker executes.

- Code: `app/api/sync.py` `app/api/data.py` `app/api/settings.py` `app/api/upload.py` `app/api/attachments.py`
- Uses:
  - → `wkRuntime` Job runtime — Queues data-refresh [job queue]
  - → `apiLibraryModels` Library read models — Which packages are in the caller's stack [in-process]
  - → `objectStore` Object store — Presigns a GET only when the mirror md5 matches sync_state [S3]
  - → `extracts` Extracts tree — Streams parquet downloads [File]
  - → `stateDisk` Instance data disk — Uploaded session transcripts and CLAUDE.local.md [File]
  - → `appState` App state — sync_state, table_registry and subscriptions [SQL]
- Used by:
  - ← `wkRuntime` Job runtime — data-refresh runs the _run_sync body [in-process]
  - ← `cliPull` Pull and distribution sync — GET /api/sync/manifest and /api/data/{table}; pull confirmation [HTTPS]
  - ← `cliKnowledge` Knowledge, semantics and sources commands — Connector attachments [HTTPS]
  - ← `cliPush` Session and content upload — POST /api/upload/sessions, local-md and audit-events [HTTPS]
  - ← `cliAdminData` Admin commands for data, access and the instance — Sync trigger [HTTPS]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — Sync status and trigger [HTTPS]

##### Source connections — `apiSourceConnections`

*Component · FastAPI*

Named multi-project source connections (Keboola, Databricks, Snowflake, SharePoint, MCP) with catalog browse before registering, per-user source OAuth, Keboola project import, the connector manifest, and the Jira webhook, which verifies HMAC-SHA256 before anything else. Also serves Agnes's own telemetry tables through the query plumbing with RBAC applied per request.

- Code: `app/api/admin_source_connections.py` `app/api/admin_source_discovery.py` `app/api/source_credentials.py` `app/api/keboola_login_projects.py` `app/api/jira_webhooks.py` `src/connectors_manifest.py` `connectors/internal/**`
- Uses:
  - → `apiConfig` Runtime configuration, switches and secrets — Vault-encrypted connection and user credentials [in-process]
  - → `apiJiraConnector` Jira connector — Ingests a verified Jira webhook [in-process]
  - → `keboola` Keboola — Lists projects and buckets; mints project tokens [Storage API]
  - → `databricks` Databricks — Catalog discovery [Statement Execution API]
  - → `snowflake` Snowflake — Catalog discovery [DuckDB Snowflake extension]
  - → `sharepoint` Microsoft SharePoint — Site split and change subscriptions [Microsoft Graph]
  - → `googleWorkspace` Google Workspace — Per-user OAuth consent for BigQuery passthrough [OAuth 2.0]
  - → `appState` App state — Connections; RBAC-filtered views of system tables [SQL]
- Used by:
  - ← `jira` Atlassian Jira — Signed issue webhooks [HTTPS]
  - ← `cliKnowledge` Knowledge, semantics and sources commands — Per-user data-source credentials [HTTPS]
  - ← `cliAdminData` Admin commands for data, access and the instance — Source connections [HTTPS]
  - ← `spaCatalog` Catalog, connections and docs pages — Personal source credentials [HTTPS]

##### Jira connector — `apiJiraConnector`

*Component · Python*

Webhook-driven Jira ingestion: fetches the full issue, stores raw JSON and attachments, rewrites only the affected monthly parquet under file locks and queues a deduplicated jira-refresh. Also the SLA poll and consistency check run by admin endpoints. The systemd/ and bin/ files are legacy bare-VM artifacts nothing installs.

- Code: `connectors/jira/**`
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

#### Semantic layer

##### Semantic layer API — `apiSemanticApi`

*Component · FastAPI*

Admin CRUD over semantic models and sources (Apache Ossie documents) with public export and search, the scheduled semantic-sources refresh, Keboola semantic sync, coverage and mutes, answer feedback, and the auto-draft sweep that spawns headless sessions. Documents are validated before save; the sweep is Postgres-only and a no-op without a local ChatManager.

- Code: `app/api/semantic_models.py` `app/api/semantic_sources_refresh.py` `app/api/semantic_feedback.py` `app/api/semantic_layer_coverage.py` `app/api/keboola_semantic_layer_refresh.py`
- Uses:
  - → `apiSemanticEngine` Semantic layer engine — Fetches, validates, stores and projects documents [in-process]
  - → `gwChatManager` ChatManager — Auto-draft sweep runs headless sessions [in-process]
  - → `appState` App state — Semantic models, sources, feedback and mutes [SQL]
- Used by:
  - ← `cliPull` Pull and distribution sync — Semantic-model bundle [HTTPS]
  - ← `cliKnowledge` Knowledge, semantics and sources commands — Semantic models and feedback [HTTPS]
  - ← `spaCatalog` Catalog, connections and docs pages — Semantic models [HTTPS]

##### Semantic layer engine — `apiSemanticEngine`

*Component · Python*

Fetches Ossie documents (upload, git, or a connection adapter for the Keboola Metastore, Snowflake semantic views and Databricks metric views), validates them against the pinned schema, stores them whole in semantic_models and projects metric_definitions, glossary_terms and column_metadata with a prune scoped to each source. Adapters only return documents; validation and persistence happen once, in the importer.

- Code: `src/semantic/__init__.py` `src/semantic/adapters/**` `src/semantic/schema/**` `src/semantic/transports.py` `src/semantic/importer.py` `src/semantic/projection.py` `src/semantic/dialect.py` `src/semantic/document_validation.py` `src/semantic/legacy_migration.py` `src/semantic/refresh_guard.py` `src/semantic/keboola_sources.py` `src/metric_yaml.py` `src/semantic_context.py` `src/semantic_validation.py` `src/semantic_coverage.py` `src/semantic_autodraft.py` `src/semantic/coverage.py` `src/semantic/orphans.py` `src/semantic/ownership.py` `src/semantic/scan_scope.py` `src/semantic/cache_render.py` `src/data_semantics_scaffold.py` `connectors/keboola/semantic_layer.py` `connectors/keboola/semantic_ossie.py` `connectors/keboola/metastore_client.py` `connectors/databricks/semantic_ossie.py` `connectors/snowflake/semantic_ossie.py` `scripts/ontology/**`
- Uses:
  - → `gitHosts` Git hosts — Clones registered semantic-model repositories [git]
  - → `keboola` Keboola — Metastore semantic models, metrics and glossary [HTTPS]
  - → `snowflake` Snowflake — Semantic views [DuckDB Snowflake extension]
  - → `databricks` Databricks — Unity Catalog metric views [Statement Execution API]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Git host, scheme and token allowlists [in-process]
  - → `appState` App state — semantic_models and their projections [SQL]
- Used by:
  - ← `apiSemanticApi` Semantic layer API — Fetches, validates, stores and projects documents [in-process]

#### Knowledge and memory

##### Corporate memory and knowledge API — `apiKnowledgeApi`

*Component · FastAPI*

Corporate memory: knowledge items, voting, governance and contradictions, memory domains, opt-in and PII-scanned memory mining, knowledge digests, unified /api/knowledge/search and the authoring suggestions queue. Renders approved items into .claude/rules/km_*.md for both the laptop pull and the chat sandbox. Search resolves the caller's grants fail-closed before it fans out.

- Code: `app/api/memory.py` `app/api/memory_*.py` `app/api/knowledge_*.py` `app/api/authoring_suggestions.py` `src/memory_rules.py` `src/memory_note_flags.py` `src/knowledge_directive_scan.py` `src/next_actions.py`
- Uses:
  - → `apiKnowledgeSearch` Knowledge search — Fans one query over collections, knowledge and tables [in-process]
  - → `wkMemoryCapture` Corporate memory capture — Collector, governance and contradiction detection [in-process]
  - → `wkLlmClient` LLM extraction client — Auto-tagging and the detector dry run [in-process]
  - → `wkAnonymize` Anonymization — Detects dialable contact details in notes [in-process]
  - → `appState` App state — knowledge_items, memory domains, digests and suggestions [SQL]
- Used by:
  - ← `gwWorkspace` Workspace and profile staging — Corporate memory as .claude/rules/km_*.md [in-process]
  - ← `cliPull` Pull and distribution sync — Memory bundle, knowledge digests and knowledge packages [HTTPS]
  - ← `cliQuery` Query, catalog and snapshots — /api/knowledge/search [HTTPS]
  - ← `cliAdminContent` Admin commands for content and observability — Memory, memory domains and digests [HTTPS]
  - ← `spaAdminStore` Admin pages for the store and marketplaces — Studio domains, authoring suggestions and digests [HTTPS]
  - ← `spaPersonal` Personal pages — Memory mining [HTTPS]

##### Collections and fact graph API — `apiCollectionsApi`

*Component · FastAPI*

Collections (upload, ingest, folder reindex), the SharePoint connect wizard and extraction observability, the Graph change-notification receiver, and the fact graph and ontology builder. On a process without the worker role derived-table purge and rebuild are queued, so the api plane does not write analytics.

- Code: `app/api/collections.py` `app/api/collection_folder_reindex.py` `app/api/graph.py` `app/api/admin_graph.py` `app/api/ontology.py` `app/api/admin_sharepoint.py` `app/api/admin_extraction.py` `app/api/sharepoint_webhooks.py` `src/facts/**`
- Uses:
  - → `apiCollectionsIngest` Collections ingestion — Ingests uploads when the process holds the worker role [in-process]
  - → `gwFileIntake` File intake and previews — Upload type allowlists [in-process]
  - → `wkRuntime` Job runtime — Queues collections-purge, corpus-extraction and facts jobs [job queue]
  - → `wkLlmClient` LLM extraction client — Ontology drafting [in-process]
  - → `sharepoint` Microsoft SharePoint — Site and drive listing; change subscriptions [Microsoft Graph]
  - → `analytics` Analytics plane — Purges and rebuilds derived tables when the process holds the worker role [DuckDB]
  - → `stateDisk` Instance data disk — Uploaded collection files [File]
  - → `appState` App state — Corpora, chunks, the fact graph and ontology drafts [SQL]
- Used by:
  - ← `sharepoint` Microsoft SharePoint — Change notifications [HTTPS]
  - ← `wkFacts` Fact extraction — Ships facts through the facts ingest core [in-process]
  - ← `cliKnowledge` Knowledge, semantics and sources commands — Collections and the fact graph [HTTPS]
  - ← `cliMcp` Stdio MCP server — Collections tools [HTTPS]
  - ← `cliAdminContent` Admin commands for content and observability — Fact graph [HTTPS]

##### Collections ingestion — `apiCollectionsIngest`

*Component · Python*

ingest_file routes one file: tabular files become parquet published atomically under extracts/collection_<id>/ with an extract.duckdb, a registry row and a rebuild; prose becomes structure-aware chunks; bundles become child files. Content-addressed storage and a per-collection lease serialize ingests.

- Code: `src/ingest/__init__.py` `src/ingest/runner.py` `src/ingest/bundle.py` `src/ingest/chunking.py` `src/ingest/tabular.py` `src/ingest/spreadsheet.py` `src/ingest/collection_lock.py` `src/ingest/member_identity.py` `src/file_storage.py`
- Uses:
  - → `wkConvert` Document conversion — Text extraction [in-process]
  - → `wkOrchestrator` SyncOrchestrator — Rebuilds the collection's source after a tabular ingest [in-process]
  - → `extracts` Extracts tree — collection parquet and extract.duckdb [File]
  - → `stateDisk` Instance data disk — Content-addressed corpus files [File]
  - → `coordination` Coordination backend — Per-collection ingest lease [Redis]
  - → `appState` App state — corpus_files, corpus_chunks and the derived table's registry row [SQL]
- Used by:
  - ← `apiCollectionsApi` Collections and fact graph API — Ingests uploads when the process holds the worker role [in-process]
  - ← `wkCrawler` SharePoint crawler — Ingests the converted document [in-process]

##### Knowledge search — `apiKnowledgeSearch`

*Component · Python, Postgres FTS*

Hybrid retrieval over the caller's granted Collection chunks (lexical overlap plus optional local embeddings), unified fan-out across chunks, knowledge items, table cards, metrics and glossary, and DuckDB full-text index maintenance. RBAC is the caller's job; an empty grant set returns nothing, never everything.

- Code: `src/ingest/retrieval.py` `src/ingest/embeddings.py` `src/search/__init__.py` `src/search/unified.py` `src/fts.py`
- Uses:
  - → `apiRepositories` App-state repositories — Candidate chunks, knowledge items, metrics and glossary [in-process]
  - → `appState` App state — BM25 indexes on the DuckDB backend [DuckDB]
- Used by:
  - ← `apiRepositories` App-state repositories — BM25 indexes on the DuckDB backend [in-process]
  - ← `apiKnowledgeApi` Corporate memory and knowledge API — Fans one query over collections, knowledge and tables [in-process]
  - ← `cliQuery` Query, catalog and snapshots — Reuses the server's retrieval scoring [in-process]

#### Agents and MCP

##### Agent profiles API — `apiAgentsApi`

*Component · FastAPI*

/api/v1/agents CRUD, scope grants and agent-PAT issuance, admin actions on others' agents, instructions, per-agent credentials, execution profile, unattended tool approvals, outbound webhooks, schedules, signed inbound triggers, voice settings and the in-sandbox remember tool. Management is owner-scoped and refuses PAT callers; a memory write binds to the calling session, never the path id.

- Code: `app/api/agents_admin.py` `app/api/admin_agents.py` `app/api/agents_builder_shared.py` `app/api/agent_instructions.py` `app/api/agent_credentials.py` `app/api/agent_execution_profile.py` `app/api/agent_tool_approvals.py` `app/api/agent_webhooks.py` `app/api/agent_schedules.py` `app/api/agent_triggers.py` `app/api/agent_voice.py` `app/api/agent_memory.py`
- Uses:
  - → `apiAgentAuthority` Agent authority and runs — Owner grants intersected with the declared scope; trigger verification [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — Agent credentials and encrypted trigger secrets [in-process]
  - → `gwAgentRuns` Agent runs — Queues agent runs for schedules and triggers [job queue]
  - → `appState` App state — Agents, scope, agent PATs, schedules, triggers, webhooks and memories [SQL]
- Used by:
  - ← `clientApp` Client application — Signed trigger webhooks [HTTPS + HMAC]
  - ← `apiBuilders` Builder assistants — Applies an agent patch through the agent validators [in-process]
  - ← `cliAgents` Agents, chat and wallet commands — Agent profiles, triggers, memories and schedules [HTTPS]
  - ← `spaPersonal` Personal pages — Agent memories, schedules and runs [HTTPS]

##### Builder assistants — `apiBuilders`

*Component · FastAPI*

One LLM turn per request for the agent, skill, data-package, MCP-source and semantic-model builders on a shared core: conversation in, sanitized config patch out. Model output is untrusted and passes the core's patch sanitization before anything is applied.

- Code: `app/api/builder_core.py` `app/api/agent_builder.py` `app/api/entity_builder.py` `app/api/package_builder.py` `app/api/mcp_builder.py` `app/api/semantic_model_builder.py`
- Uses:
  - → `wkLlmClient` LLM extraction client — Builder turn on the configured provider [in-process]
  - → `apiAgentsApi` Agent profiles API — Applies an agent patch through the agent validators [in-process]
  - → `apiStackApi` Stack and library API — Validates a package patch [in-process]

##### Secret broker — `apiBroker`

*Component · FastAPI*

Ticket-gated /api/broker/*: the model proxy with per-agent model pin, monthly and per-run budget and usage metering; in-process replay of agnes API, MCP and data-app calls under the ticket's real identity; git smart HTTP with the agent's credential; and an OTLP relay. Plus /api/kai/* for the kai-agent engine. Credentials are injected server-side and never enter the sandbox; replay adds no privilege.

- Code: `app/api/broker*.py` `app/api/kai.py`
- Uses:
  - → `apiAgentAuthority` Agent authority and runs — Binds the restricted principal to every brokered request [in-process]
  - → `gwTurnHandoff` Turn handoff and model credentials — Reads the turn record; keyless upstream credentials [in-process]
  - → `apiAppFactory` App factory and process roles — Replays agnes API and MCP calls in-process under a minted session token [ASGI]
  - → `apiDataApps` Hosted data apps — Data-app control-plane replay [in-process]
  - → `apiMcp` MCP server — Relays the kai engine's MCP requests [HTTP]
  - → `apiLlmObservability` LLM observability and cost — One record per model call; scrubs relayed sandbox OTLP [in-process]
  - → `anthropic` Anthropic API — Forwards the prompt with a server-side key or federated token [HTTPS]
  - → `vertex` Google Vertex AI — Forwards the prompt with a Google access token [HTTPS]
  - → `llmDispatcher` LLM dispatcher — Forwards /v1/messages when a dispatcher is configured [HTTPS]
  - → `gitHosts` Git hosts — Git smart HTTP with the agent's git credential [HTTPS]
  - → `otlpCollector` OTLP collector — Relays the engine sandbox's OTLP batches [HTTPS]
  - → `coordination` Coordination backend — Per-turn usage counters and the monthly budget cache [Redis]
  - → `appState` App state — Broker tickets, llm_calls, the model pin and the token budget [SQL]
- Used by:
  - ← `sandbox` Chat sandbox — Every model call, ticket-gated [HTTP]
  - ← `gwAgentSessions` Agent sessions API — Checks the monthly token budget before a run [in-process]
  - ← `gwChatManager` ChatManager — Checks the token budget; mints kai-agent engine session tokens [in-process]

##### Agent authority and runs — `apiAgentAuthority`

*Component · Python*

An agent's effective authority per resource type from its agent_scope rows, each narrowed to its granter's current access unless an admin third party granted it, with data packages expanded live; the agent run vocabulary; the inbound trigger core (signature schemes with replay windows, filters and a sandboxed prompt template); and the agent credential vocabulary. Fail-closed, and only through the repository factory.

- Code: `src/agent_scope_intersection.py` `src/agent_tool_preflight.py` `src/agent_runs.py` `src/agent_triggers.py` `src/agent_credentials.py`
- Uses:
  - → `apiMcpSources` MCP sources — MCP passthrough and tool policy for agent sessions [in-process]
  - → `apiWalletAccess` Paid access adapters — Classifies wallet-access MCP sources [in-process]
  - → `appState` App state — agent_scope, data packages, collections, grants, agent_runs and credentials [SQL]
- Used by:
  - ← `apiPatResolver` Caller resolution — Builds the AgentPrincipal intersection per request [in-process]
  - ← `apiAgentsApi` Agent profiles API — Owner grants intersected with the declared scope; trigger verification [in-process]
  - ← `apiBroker` Secret broker — Binds the restricted principal to every brokered request [in-process]
  - ← `apiMarketplaceServer` Aggregated marketplace server — Narrows an agent caller to its scope [in-process]

##### MCP server — `apiMcp`

*Component · Python, MCP*

Agnes's MCP servers, SSE with a PAT at /api/mcp and Streamable HTTP with OAuth 2.1 at /api/mcp/http, sharing one foundation-tool registry, plus the per-table constrained SELECT. Foundation tools call back into REST over loopback with the caller's own Authorization header, so every RBAC decision is the REST one; the tool set is defined once and parity-tested.

- Code: `app/api/mcp_http.py` `app/api/mcp_streamable.py` `app/api/mcp/foundation_tools.py` `app/api/mcp_per_table.py` `src/mcp_tooling.py`
- Uses:
  - → `apiAppFactory` App factory and process roles — Foundation tools call the REST API over loopback with the caller's bearer [HTTP]
  - → `apiAuthProviders` Sign-in providers — OAuth 2.1 access tokens [in-process]
  - → `apiPatResolver` Caller resolution — PAT authentication [in-process]
  - → `analytics` Analytics plane — Constrained SELECT for /api/mcp/query-table [DuckDB]
- Used by:
  - ← `mcpClients` MCP client — MCP tools [Streamable HTTP + OAuth 2.1]
  - ← `apiBroker` Secret broker — Relays the kai engine's MCP requests [HTTP]
  - ← `apiMcpSources` MCP sources — Registers passthrough tools [in-process]

##### MCP sources — `apiMcpSources`

*Component · FastAPI, MCP*

Registration, introspection and grants of upstream MCP servers, member access, per-user secrets and outbound OAuth connect, the policy engine (mutating and approval gates), passthrough forwarding and generation of passthrough tools onto both MCP servers; also the curated catalog of known servers and per-source reachability. Every upstream URL goes through the SSRF-safe client; mutating tools need an allow_mutating grant.

- Code: `app/api/admin_mcp.py` `app/api/admin_mcp_member_access.py` `app/api/mcp_user_secrets.py` `app/api/mcp_oauth_connect.py` `app/api/mcp_passthrough.py` `app/api/mcp_policy.py` `app/api/mcp/__init__.py` `app/api/mcp/tools_generator.py` `src/mcp_catalog.py` `src/mcp_catalog_data.json` `src/mcp_source_*.py` `src/mcp_tool_shape.py` `src/keboola_chat_tools.py`
- Uses:
  - → `apiMcpConnector` Universal MCP connector — Introspects and calls upstream tools [in-process]
  - → `apiMcp` MCP server — Registers passthrough tools [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — Per-user source secrets and OAuth tokens [in-process]
  - → `keboola` Keboola — Runs keboola-mcp-server with the connection's token in its environment [MCP stdio]
  - → `appState` App state — mcp_sources, tool_registry, tool grants and source status [SQL]
- Used by:
  - ← `apiAgentAuthority` Agent authority and runs — MCP passthrough and tool policy for agent sessions [in-process]
  - ← `cliMcp` Stdio MCP server — Passthrough tools and the caller's own source credentials [HTTPS]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — MCP sources and tool grants [HTTPS]
  - ← `spaCatalog` Catalog, connections and docs pages — MCP sources and passthrough [HTTPS]

##### Universal MCP connector — `apiMcpConnector`

*Component · Python, MCP*

Agnes as an MCP client to registered upstream servers over pooled stdio subprocesses, streamable HTTP or SSE, with an outbound OAuth client. Materialize-mode tools write extract.duckdb and parquet; live tools are passed through. Upstream output-schema validation stays off the event loop.

- Code: `connectors/mcp/**`
- Uses:
  - → `externalMcpServers` Upstream MCP servers — Lists and calls tools [MCP over stdio, HTTP or SSE]
  - → `externalMcpServers` Upstream MCP servers — Authorization-server discovery, token exchange and refresh [OAuth 2.1]
  - → `apiEgressSafety` Egress allowlists and outbound safety — SSRF-safe HTTP transport [in-process]
  - → `extracts` Extracts tree — Materialized tool results as extract.duckdb and parquet [File]
  - → `appState` App state — mcp_sources, tool_registry and per-user OAuth tokens [SQL]
- Used by:
  - ← `apiMcpSources` MCP sources — Introspects and calls upstream tools [in-process]

#### Artifacts

##### Artifacts API — `apiArtifacts`

*Component · FastAPI*

Main-origin /api/artifacts: publish and versions, sharing, comments, decisions, watches, access requests, administration (usage, transfer, GC trigger, store credentials, usage telemetry), design systems and content systems. Postgres-only. Data settings change only through ArtifactsService.set_data_settings, and a version's author is the publishing account.

- Code: `app/api/artifacts.py` `app/api/artifacts_models.py` `app/api/artifact_*.py` `app/api/artifacts_access_requests.py` `app/api/artifacts_admin.py` `app/api/artifacts_gc.py` `app/api/artifacts_store_credentials_admin.py` `app/api/artifacts_usage_telemetry_admin.py` `app/api/design_systems.py` `app/api/content_system*.py`
- Uses:
  - → `apiArtifactsService` Artifacts service — Every mutation [in-process]
  - → `wkArtifactsJobs` Artifacts maintenance jobs — Queues an admin-triggered GC [job queue]
  - → `otlpCollector` OTLP collector — Usage telemetry test send [HTTPS]
  - → `appState` App state — Artifacts tables [SQL]
- Used by:
  - ← `gwChatApi` Chat API — Saves a session file as an artifact [in-process]
  - ← `gwArtifactChat` Ask Agnes in artifacts — Previews comment and publish payloads [in-process]
  - ← `cliPublish` Publishing commands — Artifacts, design systems and content systems [HTTPS]
  - ← `cliAdminContent` Admin commands for content and observability — Artifacts administration [HTTPS]
  - ← `spaArtifacts` Artifacts pages — Artifacts, sharing, design systems and content systems [HTTPS]

##### Artifacts reader host — `apiArtifactsReader`

*Component · FastAPI*

The artifacts.host side, reached only through ArtifactsHostMiddleware: renders /p/{share_id} under a sandboxed CSP with reader comments, live data and refresh, diffs, exports and design-system assets, plus reader authorization, chrome pages and the reader runtime. Author content may reach no network but its own reader host, and reader authorization never reads the main-origin cookie.

- Code: `app/api/artifacts_reader.py` `app/artifacts/__init__.py` `app/artifacts/access.py` `app/artifacts/data_cors.py` `app/artifacts/headers.py` `app/artifacts/host_middleware.py` `app/artifacts/know_how.py` `app/artifacts/links_view.py` `app/artifacts/pages.py` `app/artifacts/reach_summary.py` `app/artifacts/reader_auth.py` `app/web/static/artifacts/**`
- Uses:
  - → `apiArtifactsService` Artifacts service — Audience, secrets and the design kit [in-process]
  - → `apiArtifactsLiveData` Artifacts live data — Serves live data and queues a refresh [in-process]
  - → `apiPatResolver` Caller resolution — Bearer and PAT resolution for API callers [in-process]
  - → `apiAccess` Access gates — Owner and admin checks for manage-level actions [in-process]
  - → `objectStore` Object store — Streams head documents [S3]
  - → `coordination` Coordination backend — Reader-session end markers and view-as epochs [Redis]
  - → `appState` App state — Artifacts, comments, shares and reader sessions [SQL]
- Used by:
  - ← `gwArtifactChat` Ask Agnes in artifacts — Checks the reader's role on the version [in-process]

##### Artifacts service — `apiArtifactsService`

*Component · Python*

ArtifactsService, the single place artifact state changes (publish and build, versions, diff, Markdown export, comment anchors, decisions, links, reader-host secrets, read access for Ask Agnes) for the REST API, the reader host, the CLI and the MCP tools; plus design-system bundle validation. A rule enforced in a router instead of here drifts across those four surfaces.

- Code: `src/artifacts/**`
- Uses:
  - → `apiArtifactsBlobStore` Artifacts blob store — Writes and streams version blobs; presigns raw downloads [in-process]
  - → `apiContentSystems` Content systems — Resolves and pins a version's content system [in-process]
  - → `apiArtifactsLiveData` Artifacts live data — Validates a version's queries.json at publish [in-process]
  - → `apiArtifactsSharing` Artifacts sharing — Watches, grants and mention fan-out [in-process]
  - → `wkArtifactsJobs` Artifacts maintenance jobs — Queues summarize and the security review for each head version [job queue]
  - → `wkDeliveries` Outbound deliveries — Owner change webhooks [job queue]
  - → `wkLlmClient` LLM extraction client — Drafts decision suggestions [in-process]
  - → `apiNotify` Notifications and operator mirrors — Mention and decision notifications [in-process]
  - → `appState` App state — Artifacts, versions, threads, decisions and links [SQL]
- Used by:
  - ← `apiArtifacts` Artifacts API — Every mutation [in-process]
  - ← `apiArtifactsReader` Artifacts reader host — Audience, secrets and the design kit [in-process]
  - ← `apiContentSystems` Content systems — Checks drafts against the built artifact [in-process]
  - ← `apiVoice` Voice calls — The agent reads artifacts during a call [in-process]
  - ← `gwArtifactChat` Ask Agnes in artifacts — Reads the published version to ground a selection [in-process]
  - ← `wkArtifactsJobs` Artifacts maintenance jobs — Reads version content and records review state [in-process]

##### Artifacts sharing — `apiArtifactsSharing`

*Component · Python*

Direct-grant diffs, the audience rule that keeps a service-account-backed artifact inside that account's groups, viewer-mode author approval, access requests, mentions and reader watch channels. A grantee notification re-reads the grant first, so a revoke is never announced.

- Code: `src/artifacts/grants.py` `src/artifacts/audience.py` `src/artifacts/viewer_authors.py` `src/artifacts/access_requests.py` `src/artifacts/access_request_notify.py` `src/artifacts/share_notify.py` `src/artifacts/mentions.py` `src/artifacts/watches.py`
- Uses:
  - → `apiNotify` Notifications and operator mirrors — Grantee, access-request and mention notifications [in-process]
  - → `wkDeliveries` Outbound deliveries — Watch digests and relays [job queue]
  - → `smtpRelay` SMTP relay — Grant notification emails [SMTP]
  - → `webhookReceivers` Webhook receivers — Signed test POST to a watch channel [HTTPS]
  - → `appState` App state — Grants, access requests, watch channels and watches [SQL]
- Used by:
  - ← `apiArtifactsService` Artifacts service — Watches, grants and mention fan-out [in-process]
  - ← `apiStackApi` Stack and library API — Sharing a Library item also grants artifact access [in-process]

##### Artifacts live data — `apiArtifactsLiveData`

*Component · Python, DuckDB*

Runs an artifact version's queries.json through the same catalog query path as POST /api/query: shared mode as the artifact's service account into one fenced stored snapshot, viewer mode as the reader into a per-reader cache re-checked on every serve. An authorization failure drops the previous rows.

- Code: `src/artifacts/live_data.py` `src/artifacts/queries.py` `src/artifacts/query_runner.py`
- Uses:
  - → `apiQuery` Query API — run_catalog_query with RBAC, policies and engine caps [in-process]
  - → `apiRemoteEngines` Remote engines — Validates remote references in a manifest [in-process]
  - → `apiArtifactsBlobStore` Artifacts blob store — One JSON object per query for shared snapshots [in-process]
  - → `wkRuntime` Job runtime — Queues artifacts-refresh [job queue]
  - → `coordination` Coordination backend — Viewer-mode per-reader cache [Redis]
  - → `appState` App state — artifact_data snapshot rows [SQL]
- Used by:
  - ← `apiArtifactsReader` Artifacts reader host — Serves live data and queues a refresh [in-process]
  - ← `apiArtifactsService` Artifacts service — Validates a version's queries.json at publish [in-process]
  - ← `wkRuntime` Job runtime — artifacts-refresh under a per-artifact lease [in-process]

##### Artifacts blob store — `apiArtifactsBlobStore`

*Component · Python, S3*

Resolves the mandatory artifacts object store on every call (S3-compatible through the object store seam, native GCS with application default credentials, or local disk) and rebuilds the client when settings change. Never a silent no-op; only S3 can presign.

- Code: `src/artifacts/store*.py`
- Uses:
  - → `wkMirror` Object store and distribution mirror — ObjectStore interface and S3 client [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — Backend settings and vault-held credentials [in-process]
  - → `objectStore` Object store — Artifact blobs [S3]
  - → `gcp` Google Cloud — Artifact blobs in Cloud Storage [google-cloud-storage]
- Used by:
  - ← `apiArtifactsService` Artifacts service — Writes and streams version blobs; presigns raw downloads [in-process]
  - ← `apiArtifactsLiveData` Artifacts live data — One JSON object per query for shared snapshots [in-process]
  - ← `wkArtifactsJobs` Artifacts maintenance jobs — Deletes and lists artifact objects [in-process]

##### Content systems — `apiContentSystems`

*Component · Python*

Versioned writing systems (purpose, method, sections, voice and style rules) shipped as starters or published as Store entities, resolved by ref to a validated, digest-checked payload and rendered into briefs and style checks.

- Code: `src/content_systems/**`
- Uses:
  - → `apiArtifactsService` Artifacts service — Checks drafts against the built artifact [in-process]
  - → `appState` App state — Store entities a ref resolves to [SQL]
- Used by:
  - ← `apiArtifactsService` Artifacts service — Resolves and pins a version's content system [in-process]
  - ← `apiStore` Store guardrails — Validates content-system payloads [in-process]

#### Marketplace, store and library

##### Stack and library API — `apiStackApi`

*Component · FastAPI*

/api/stack subscribe and unsubscribe, /api/my-stack, data-package CRUD, recipes, /api/library, owner sharing of Library items and cover-image uploads. Library rows come only from app/library_model.py, so surfaces cannot disagree.

- Code: `app/api/stack.py` `app/api/stack_views.py` `app/api/my_stack.py` `app/api/data_packages.py` `app/api/library.py` `app/api/recipes.py` `app/api/uploads.py` `app/api/sharing.py`
- Uses:
  - → `apiLibraryModels` Library read models — Library rows and stack membership [in-process]
  - → `apiArtifactsSharing` Artifacts sharing — Sharing a Library item also grants artifact access [in-process]
  - → `stateDisk` Instance data disk — Content-addressed cover images [File]
  - → `appState` App state — Packages, subscriptions, recipes and grants [SQL]
- Used by:
  - ← `apiBuilders` Builder assistants — Validates a package patch [in-process]
  - ← `cliStack` Stack, library and marketplace commands — /api/stack, /api/library and /api/my-stack [HTTPS]
  - ← `cliPublish` Publishing commands — Sharing [HTTPS]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — Data packages [HTTPS]
  - ← `spaCatalog` Catalog, connections and docs pages — Data packages, subscriptions and recipes [HTTPS]

##### Library read models — `apiLibraryModels`

*Component · Python*

One server-side derivation per surface: build_library_model, the stack resolver, Library sharing and grants, package overviews, per-user MCP connections, agent cards and ingredients. Web pages, REST and the CLI call the same model, so a row's access state never differs between surfaces.

- Code: `app/library_model.py` `app/agents_model.py` `app/corpus_ingest.py` `app/services/__init__.py` `app/services/stack_resolver.py` `app/services/library_grants.py` `app/services/library_sharing.py` `app/services/artefact_access.py` `app/services/package_overview.py` `app/services/data_packages_overview.py` `app/services/semantic_object_detail.py` `app/services/chat_reach.py` `app/services/agent_ingredients.py` `app/services/mcp_member_access.py` `app/services/per_user_connections.py` `app/services/admin_agents_inventory.py` `app/services/agent_activity.py`
- Uses:
  - → `apiAccess` Access gates — Classifies the caller and checks grants [in-process]
  - → `apiGrants` Grant resolution — Table RBAC [in-process]
  - → `appState` App state — Packages, memory domains, grants, subscriptions, agents and corpora [SQL]
- Used by:
  - ← `apiGrants` Grant resolution — Resolves stack-surface PATs to the caller's stack [in-process]
  - ← `apiManifest` Distribution and sync API — Which packages are in the caller's stack [in-process]
  - ← `apiStackApi` Stack and library API — Library rows and stack membership [in-process]
  - ← `apiWeb` Web pages — Library, stack, sharing, package and agent read models [in-process]

##### Marketplace and Store API — `apiMarketplaceApi`

*Component · FastAPI*

Marketplace browse over curated git marketplaces and community Store uploads, admin marketplace registration with Sync now, Store ZIP upload with guardrails, lint admin and contributed skills. Uploads are checked before promotion.

- Code: `app/api/marketplace.py` `app/api/marketplaces.py` `app/api/store.py` `app/api/store_lint_admin.py` `app/api/v2_marketplace.py` `app/api/admin_contributed_skills.py`
- Uses:
  - → `apiStore` Store guardrails — Upload guardrails and the background review [in-process]
  - → `apiMarketplaceServer` Aggregated marketplace server — Packages the served per-user marketplace [in-process]
  - → `wkMarketplaceSync` Marketplace sync — Sync now in the request process [in-process]
  - → `stateDisk` Instance data disk — Store entities [File]
  - → `appState` App state — Submissions, versions, installs and grants [SQL]
- Used by:
  - ← `cliStack` Stack, library and marketplace commands — /api/marketplace and /api/store [HTTPS]
  - ← `cliAdminContent` Admin commands for content and observability — Marketplaces, store and contributed skills [HTTPS]
  - ← `spaAdminStore` Admin pages for the store and marketplaces — Store moderation, marketplaces and contributed skills [HTTPS]

##### Aggregated marketplace server — `apiMarketplaceServer`

*Component · FastAPI, git*

Serves each caller's RBAC-filtered union of registered marketplaces as /marketplace.zip and as a bare git repository at /marketplace.git (smart HTTP, PAT as the password), and resolves which plugins and Store entities a caller or an agent may see strictly from resource_grants. Content is never served unfiltered.

- Code: `app/marketplace_server/*.py` `src/marketplace_filter.py` `src/marketplace_item_index.py` `src/plugin_components.py` `src/system_plugin_reconcile.py`
- Uses:
  - → `apiPatResolver` Caller resolution — PAT from HTTP Basic [in-process]
  - → `apiAgentAuthority` Agent authority and runs — Narrows an agent caller to its scope [in-process]
  - → `stateDisk` Instance data disk — Marketplace clones and the bare-repo cache [File]
  - → `appState` App state — resource_grants for plugins and Store entities; audit rows [SQL]
- Used by:
  - ← `apiMarketplaceApi` Marketplace and Store API — Packages the served per-user marketplace [in-process]
  - ← `apiWorkspaceTemplates` Workspace templates and prompts — Lists the caller's skills into CLAUDE.md [in-process]
  - ← `gwWorkspace` Workspace and profile staging — Packages the caller's filtered marketplace for the sandbox [in-process]
  - ← `wkMarketplaceSync` Marketplace sync — Invalidates the served zip and git caches after a sync [in-process]
  - ← `cliStack` Stack, library and marketplace commands — Clone and fetch of the per-user marketplace [git smart HTTP]

##### Built-in marketplace plugins — `apiBuiltinMarketplace`

*Component · Claude Code plugins*

The bundled agnes-builtin marketplace (agnes-analyst, agnes-operator, artifact-publisher, agent-wallet, data-app-builder) seeded onto the data volume at boot. Three plugins start as required grants an admin may relax.

- Code: `src/_builtin_marketplace/**`
- Used by:
  - ← `wkMarketplaceSync` Marketplace sync — Copies the bundled marketplace onto the data volume at boot [in-process]

##### Store guardrails — `apiStore`

*Component · Python*

Store naming, categories, version and purge rules, cover image variants and the upload guardrail pipeline: inline manifest, static scan, quality and content checks, then a background LLM security and craft review whose verdict lands in store_submissions. Static matches are signal for the reviewer, never a security gate.

- Code: `src/store_guardrails/**` `src/store_*.py` `src/images/variants.py` `src/category_icons.py`
- Uses:
  - → `apiContentSystems` Content systems — Validates content-system payloads [in-process]
  - → `anthropic` Anthropic API — LLM security and craft review [HTTPS]
  - → `vertex` Google Vertex AI — LLM review on Vertex [HTTPS]
  - → `coordination` Coordination backend — Review-in-flight marker [Redis]
  - → `appState` App state — Submissions, verdicts and Store entities [SQL]
- Used by:
  - ← `apiMarketplaceApi` Marketplace and Store API — Upload guardrails and the background review [in-process]

##### Workspace templates and prompts — `apiWorkspaceTemplates`

*Component · Python, Jinja2*

Analyst-workspace bootstrap: clones, validates and zips the Initial Workspace Template (falling back to the bundled seed) and renders CLAUDE.md, setup and install prompts and their admin overrides. Admin-authored templates render only in a SandboxedEnvironment.

- Code: `src/initial_workspace.py` `src/claude_md.py` `src/welcome_template.py` `src/prompt_render.py` `src/sanitize_news.py` `src/chat_icons.py` `src/_bundled_seed/**`
- Uses:
  - → `apiMarketplaceServer` Aggregated marketplace server — Lists the caller's skills into CLAUDE.md [in-process]
  - → `apiCatalog` Catalog and table metadata API — Metrics and semantic models rendered into CLAUDE.md [in-process]
  - → `gitHosts` Git hosts — Clones the template repository [git]
  - → `appState` App state — Template overrides and sync state [SQL]
- Used by:
  - ← `apiOnboarding` Onboarding and self-service API — Initial workspace template and CLAUDE.md rendering [in-process]
  - ← `gwWorkspace` Workspace and profile staging — Renders the workspace CLAUDE.md; reads the initial workspace template [in-process]

#### Data apps

##### Hosted data apps — `apiDataApps`

*Component · FastAPI*

The hosted data apps control plane (deploy, readiness, app-owned tables, idle reaping), git smart HTTP for app repositories, and the /apps/<slug> ingress that checks RBAC on every request, wakes a sleeping app and bridges HTTP and WebSocket to its container; plus the container spec, which gives an app no route out except its egress proxy. Only apps-runner touches Docker.

- Code: `app/api/data_apps*.py` `src/data_apps/__init__.py` `src/data_apps/spec.py` `src/data_apps/identity.py` `src/data_apps/git_repos.py` `src/data_apps/deploy_check.py` `src/data_apps/runner_client.py` `src/data_apps/description.py` `src/data_apps/external_url.py` `src/data_apps/packages.py` `src/data_apps/keboola_adapter.py` `src/data_apps/linked_projection.py`
- Uses:
  - → `appsRunner` apps-runner — Up, stop, resume, status and logs [HTTP]
  - → `dataApp` Hosted data app — Proxies /apps/<slug> and bridges WebSockets [HTTP / WebSocket]
  - → `apiConfig` Runtime configuration, switches and secrets — App secrets [in-process]
  - → `coordination` Coordination backend — Wake lease and last-request touch [Redis]
  - → `stateDisk` Instance data disk — Bare git repositories of internal-mode apps [git]
  - → `appState` App state — Data app registry and linked apps [SQL]
- Used by:
  - ← `apiMiddleware` HTTP middleware — Rewrites <slug>.<subdomain> to /apps/<slug> [in-process]
  - ← `apiBroker` Secret broker — Data-app control-plane replay [in-process]
  - ← `cliMcp` Stdio MCP server — Data app tools [HTTPS]
  - ← `cliPublish` Publishing commands — Hosted data apps [HTTPS]
  - ← `spaCatalog` Catalog, connections and docs pages — Hosted data apps [HTTPS]

##### Data app tables write-back — `apiDataAppTables`

*Component · Python, DuckDB*

App-owned tables: validates names and column types, writes parquet parts and the extract.duckdb view through atomic publish under a file lock, then rebuilds that source's views from the request process. The only data-apps module that writes parquet.

- Code: `src/data_apps/tables*.py`
- Uses:
  - → `wkExtractContract` Extract contract and remote-attach gate — Atomic publish [in-process]
  - → `wkOrchestrator` SyncOrchestrator — Rebuilds the source after a write [in-process]
  - → `extracts` Extracts tree — Parquet parts and the extract.duckdb view [File]
  - → `appState` App state — Table declarations and audit rows [SQL]

#### Admin and observability

##### Instance admin and operations — `apiInstanceAdmin`

*Component · FastAPI*

The /api/admin core (server-config overlay, table registry and access-policy authoring, discovery and test-connection, Store moderation, scheduler-triggered run-* maintenance, generic /api/jobs, admin scripts, backend state, restart and upgrade-freeze markers), /api/health and the /healthz and /readyz probes, plus the read models behind the admin dashboard, usage statistics, the deployment doctor and the support bundle. Without the worker role, analytics writes are queued; admin scripts run in a subprocess that is not a sandbox.

- Code: `app/api/admin.py` `app/api/admin_registry_models.py` `app/api/admin_bigquery_test.py` `app/api/admin_keboola_test.py` `app/api/admin_dashboard.py` `app/api/admin_doctor.py` `app/api/admin_analytics.py` `app/api/admin_processes.py` `app/api/admin_upgrade_freeze.py` `app/api/config_surface.py` `app/api/db_state.py` `app/api/setup_advanced.py` `app/api/jobs.py` `app/api/scripts.py` `app/api/health.py` `app/api/health_probes.py` `app/services/admin_dashboard.py` `app/services/usage_stats.py` `app/services/activity_summary.py` `app/services/journey.py` `app/services/instance_doctor.py` `app/services/support_bundle.py` `app/setup_advanced.md`
- Uses:
  - → `wkRuntime` Job runtime — Queues analytics-rebuild, knowledge-packaging and other registered kinds [job queue]
  - → `wkBigQuery` BigQuery connector — Discovery and test-connection [in-process]
  - → `wkKeboola` Keboola connector — Discovery and test-connection [in-process]
  - → `wkDatabricks` Databricks connector — Discovery and extract init on register [in-process]
  - → `wkSnowflake` Snowflake connector — Discovery and extract init on register [in-process]
  - → `apiJiraConnector` Jira connector — SLA poll and consistency check [in-process]
  - → `apiSessionPipeline` Session pipeline — Runs session processors on the scheduler's call [in-process]
  - → `wkKnowledgePackaging` Knowledge packaging and digests — Regenerates knowledge digests on the scheduler's call [in-process]
  - → `apiLlmObservability` LLM observability and cost — Prices token usage [in-process]
  - → `analytics` Analytics plane — Rebuilds in-process when this process also holds the worker role [DuckDB]
  - → `stateDisk` Instance data disk — Server-config overlay and upgrade-freeze marker [File]
  - → `appsRunner` apps-runner — Support bundle probes the sidecar [HTTP]
  - → `appState` App state — Registry, policies, jobs, usage and audit [SQL]
- Used by:
  - ← `scheduler` Scheduler — run-* maintenance endpoints [HTTP + bearer]
  - ← `apiWeb` Web pages — Admin dashboard signals [in-process]
  - ← `apiWebAssets` Web UI static assets — Page scripts call the JSON API with the session cookie [HTTPS]
  - ← `cliAdminData` Admin commands for data, access and the instance — /api/admin registry, config, jobs, processes and doctor [HTTPS]
  - ← `cliSupport` Status, diagnostics and issues — Health and doctor [HTTPS]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — Registry, database state, agents and jobs [HTTPS]

##### Vault secret endpoints — `apiVaultSecrets`

*Component · FastAPI*

Write-only PUT and DELETE plus presence-only GET for datasource credentials, the Slack bot, Jira and voice secrets: the paved path for a new secret. A value is never returned and never written to the audit record.

- Code: `app/api/admin_datasource_secrets.py` `app/api/admin_slack_secrets.py` `app/api/admin_jira_secrets.py` `app/api/admin_voice_secrets.py`
- Uses:
  - → `apiConfig` Runtime configuration, switches and secrets — Fernet-encrypted system_secrets [in-process]
  - → `appState` App state — Vault rows and audit [SQL]
- Used by:
  - ← `cliAdminData` Admin commands for data, access and the instance — Write-only secrets [HTTPS]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — Datasource credentials [HTTPS]

##### Onboarding and self-service API — `apiOnboarding`

*Component · FastAPI*

/api/me* (onboarding, stats, phone enrolment), the notification inbox, the Telegram link, browser loopback CLI login, the CLI wheel and install script, the Cowork bundle and setup tokens, headless MCP connect, /llms.txt, the workspace CLAUDE.md, welcome and managed prompts, the initial workspace template, the connector manifest, news, documentation and what's new. A template clone URL is SSRF-validated before git runs.

- Code: `app/api/me.py` `app/api/me_*.py` `app/api/notifications_inbox.py` `app/api/telegram.py` `app/api/ui_previews.py` `app/api/cli_auth.py` `app/api/cli_artifacts.py` `app/api/cowork_bundle.py` `app/api/mcp_connect.py` `app/api/llms_txt.py` `app/api/claude_md.py` `app/api/welcome.py` `app/api/prompts.py` `app/api/initial_workspace.py` `app/api/connectors.py` `app/api/news.py` `app/api/documentation.py` `app/api/whats_new.py`
- Uses:
  - → `apiWorkspaceTemplates` Workspace templates and prompts — Initial workspace template and CLAUDE.md rendering [in-process]
  - → `apiNotify` Notifications and operator mirrors — Notification inbox [in-process]
  - → `coordination` Coordination backend — CLI login state [Redis]
  - → `stateDisk` Instance data disk — Initial workspace settings in the overlay [File]
  - → `appState` App state — Onboarding state, prompts, notifications and setup tokens [SQL]
- Used by:
  - ← `cliAuth` Sign-in and tokens — Loopback login: /cli/auth/start and /cli/auth/exchange; /api/me [HTTPS]
  - ← `cliKnowledge` Knowledge, semantics and sources commands — Documentation and the connector manifest [HTTPS]
  - ← `cliConverge` Init, update and hooks — Server-rendered CLAUDE.md, the initial workspace template, connector params, the CLI wheel [HTTPS]
  - ← `cliSupport` Status, diagnostics and issues — Notifications and what's new [HTTPS]
  - ← `spaCatalog` Catalog, connections and docs pages — MCP connect, advanced setup and documentation [HTTPS]
  - ← `spaPersonal` Personal pages — Notification inbox [HTTPS]

##### Usage and sessions admin API — `apiUsage`

*Component · FastAPI*

Activity timeline and facets, telemetry export, ask (text to SQL) and prune, usage summaries, adoption, session browsing, conversation facet analysis and corpus export, chat administration (readiness, LLM key, session debug and tail), OTLP ingest from analysts' Claude Code and web-chat timing. The activity timeline never includes chat message bodies.

- Code: `app/api/activity.py` `app/api/observability.py` `app/api/admin_usage.py` `app/api/admin_usage_summary.py` `app/api/admin_adoption.py` `app/api/admin_reports.py` `app/api/admin_telemetry_ingest.py` `app/api/otlp.py` `app/api/admin_otlp_headers.py` `app/api/web_telemetry.py` `app/api/admin_sessions.py` `app/api/admin_user_sessions.py` `app/api/admin_session_analysis.py` `app/api/conversations_export.py` `app/api/admin_chat.py`
- Uses:
  - → `apiSessionTelemetry` Session telemetry and search — OTLP ingest and session search [in-process]
  - → `wkLlmClient` LLM extraction client — Telemetry ask and facet-model resolution [in-process]
  - → `wkSessionAnalysis` Session facet analysis — Queues session-facets and session-topics-fit [job queue]
  - → `gwChatManager` ChatManager — Chat debug, tail and kill on the local ChatManager [in-process]
  - → `otlpCollector` OTLP collector — Connection test span [HTTPS]
  - → `appState` App state — audit_log, usage, llm_calls, sessions and client telemetry [SQL]
- Used by:
  - ← `claudeCode` Claude Code workspace — OTLP logs and traces with a telemetry token [HTTPS]
  - ← `cliClients` User scope and agent-client adapters — Probes the OTLP ingest endpoint [HTTPS]
  - ← `cliAdminContent` Admin commands for content and observability — Activity, telemetry, sessions and usage [HTTPS]
  - ← `spaAdminData` Admin pages for data, sources, agents and tokens — Live tail of a chat session [WebSocket]

##### Session telemetry and search — `apiSessionTelemetry`

*Component · Python*

Ingests Claude Code and Codex OTLP logs and traces from analyst machines into client_sessions and backs the admin sessions browser: listing, bounded transcript search, purge of transcripts and derived rows, the conversation-export record builder and validation of telemetry text-to-SQL.

- Code: `src/session_telemetry/**` `src/session_listing.py` `src/session_search.py` `src/session_purge.py` `src/conversation_export.py` `src/usage_ask.py` `src/usage_events.py`
- Uses:
  - → `apiSessionPipeline` Session pipeline — Usage projection and telemetry merge [in-process]
  - → `wkSessionAnalysis` Session facet analysis — Queues client-session-projection [job queue]
  - → `stateDisk` Instance data disk — Searches and purges session transcripts [File]
  - → `appState` App state — client_sessions and usage rows [SQL]
- Used by:
  - ← `apiAudit` Audit log — Retention purges session transcripts [in-process]
  - ← `apiUsage` Usage and sessions admin API — OTLP ingest and session search [in-process]

##### Session pipeline — `apiSessionPipeline`

*Component · Python*

A per-processor runner over Claude Code and Codex session transcripts in /data/user_sessions that keeps one state row per processor and file, so a failing processor never blocks another: verification (corporate-memory fact detection behind a trust-boundary prompt), usage and facets. The scheduler triggers it; session upload runs it too.

- Code: `services/session_pipeline/**` `services/session_processors/**` `services/verification_detector/**`
- Uses:
  - → `wkLlmClient` LLM extraction client — Verification and facet extraction [in-process]
  - → `wkSessionAnalysis` Session facet analysis — Facet decisions shared with the chat driver [in-process]
  - → `stateDisk` Instance data disk — Parses session transcripts [File]
  - → `appState` App state — Processor state, knowledge, usage and usage_turns [SQL]
- Used by:
  - ← `apiInstanceAdmin` Instance admin and operations — Runs session processors on the scheduler's call [in-process]
  - ← `apiSessionTelemetry` Session telemetry and search — Usage projection and telemetry merge [in-process]

##### LLM observability and cost — `apiLlmObservability`

*Component · Python*

One record per model call fanned out to a structured log line, the Postgres llm_calls ledger and an opt-in OTLP span export, plus the scrubber for relayed sandbox OTLP. Prompt and completion text leave the instance only under the recorded content-export policy; llm_pricing is the single place token counts become USD.

- Code: `src/observability/**` `src/llm_pricing.py` `src/chat_cost.py`
- Uses:
  - → `wkAnonymize` Anonymization — Anonymizes exported content [in-process]
  - → `otlpCollector` OTLP collector — Trace export [HTTPS]
  - → `appState` App state — llm_calls ledger [SQL]
- Used by:
  - ← `apiAppFactory` App factory and process roles — Configures OTLP trace export [in-process]
  - ← `apiTelemetry` Metrics, logging and debug panels — OTLP export setup per entry point [in-process]
  - ← `apiBroker` Secret broker — One record per model call; scrubs relayed sandbox OTLP [in-process]
  - ← `apiInstanceAdmin` Instance admin and operations — Prices token usage [in-process]
  - ← `wkLlmClient` LLM extraction client — One trace per call [in-process]

##### Issue reports and support mirror — `apiIssues`

*Component · FastAPI*

Report-a-problem REST with attachments, mirrored to an external tracker, the inbound /api/support/changes receiver and the support secret endpoints. Postgres-only; the receiver checks the push secret before it resolves any repository and answers 200 only once the batch is durably applied.

- Code: `app/api/issues.py` `app/api/support.py` `app/api/admin_support_secrets.py`
- Uses:
  - → `apiNotify` Notifications and operator mirrors — Mirrors reports and comments to the tracker [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — Support intake and push secrets [in-process]
  - → `stateDisk` Instance data disk — Attachments and screenshots [File]
  - → `appState` App state — issue_reports and comments [SQL]
- Used by:
  - ← `supportTracker` Support tracker — Status changes of mirrored reports [HTTPS + shared secret]
  - ← `cliMcp` Stdio MCP server — Issue tools [HTTPS]
  - ← `cliAdminContent` Admin commands for content and observability — Issue reports [HTTPS]
  - ← `cliSupport` Status, diagnostics and issues — Issue reports [HTTPS]
  - ← `spaPersonal` Personal pages — Issue reports [HTTPS]

##### Notifications and operator mirrors — `apiNotify`

*Component · Python*

publish_notification stores an inbox row and publishes on notify:{user}, which the gateway's notifications WebSocket relays; the same component posts sync failures and issue reports to operator webhooks and mirrors reports to the external support tracker. Best-effort: a failed delivery never breaks the action that caused it.

- Code: `app/notifications.py` `app/services/admin_queue_notify.py` `app/services/agent_attention_notify.py` `app/services/issue_reply_notify.py` `app/services/issue_notifier.py` `app/services/issue_file_links.py` `app/services/sync_notifier.py` `app/services/support_sender.py`
- Uses:
  - → `coordination` Coordination backend — Publishes notify:{user} [Redis]
  - → `webhookReceivers` Webhook receivers — Sync-failure and issue-report posts to operator webhooks [HTTPS]
  - → `supportTracker` Support tracker — Files reports and comments with a shared secret [HTTPS]
  - → `appState` App state — Inbox rows and delivery markers [SQL]
- Used by:
  - ← `apiArtifactsService` Artifacts service — Mention and decision notifications [in-process]
  - ← `apiArtifactsSharing` Artifacts sharing — Grantee, access-request and mention notifications [in-process]
  - ← `apiOnboarding` Onboarding and self-service API — Notification inbox [in-process]
  - ← `apiIssues` Issue reports and support mirror — Mirrors reports and comments to the tracker [in-process]
  - ← `apiWalletPayments` Agent wallet payments — Owner notices [in-process]
  - ← `wkProductJobs` Agent, support, voice and wallet jobs — Retries undelivered support reports and comments [in-process]
  - ← `wkDeliveries` Outbound deliveries — In-app notifications for mentions, expiry and agent results [in-process]
  - ← `wkArtifactsJobs` Artifacts maintenance jobs — Notifies the author of a review verdict [in-process]

#### Wallet and voice

##### Agent wallet API — `apiWalletApi`

*Component · FastAPI*

/api/v1/wallet: x402 purchases, allowances and mandates, the finance overview, reports and export, purchased access and its tool calls, notice settings, and the admin wallet key, RPC URL and service catalog. Postgres-only; every spend is checked against mandate limits and reservations before signing.

- Code: `app/api/wallet_*.py` `app/api/admin_wallet_secrets.py`
- Uses:
  - → `apiWalletPayments` Agent wallet payments — Purchases, mandates and reconciliation [in-process]
  - → `apiWalletAccess` Paid access adapters — Purchased access and its tool calls [in-process]
  - → `apiConfig` Runtime configuration, switches and secrets — Wallet signing key and RPC URL [in-process]
  - → `appState` App state — Wallet and finance tables [SQL]
- Used by:
  - ← `cliAgents` Agents, chat and wallet commands — Wallet allowances, mandates, merchants and purchases [HTTPS]
  - ← `spaWallet` Wallet pages — /api/v1/wallet and /api/v1/wallet/finance [HTTPS]

##### Agent wallet payments — `apiWalletPayments`

*Component · Python, x402*

x402 purchases by agents inside owner mandates and per-purchase caps: fetches merchant payment requirements, checks purchase intent against the authorized task with an LLM, signs USDC authorizations with the vault operating key, reconciles on chain and notifies owners. Every refusal is a typed reason.

- Code: `src/wallet/__init__.py` `src/wallet/attention.py` `src/wallet/catalog.py` `src/wallet/chain.py` `src/wallet/control_audit.py` `src/wallet/cursor.py` `src/wallet/discovery.py` `src/wallet/funding.py` `src/wallet/intent.py` `src/wallet/limits.py` `src/wallet/mandates.py` `src/wallet/merchants.py` `src/wallet/networks.py` `src/wallet/notice_recovery.py` `src/wallet/notices.py` `src/wallet/purchase_semantics.py` `src/wallet/reconcile.py` `src/wallet/refusals.py` `src/wallet/service.py` `src/wallet/settings.py` `src/wallet/signer.py` `src/wallet/storable.py` `src/wallet/units.py` `src/wallet/x402.py`
- Uses:
  - → `x402Network` x402 merchants and discovery — Paid requests, merchant manifests and the discovery catalog [HTTPS]
  - → `evmChain` EVM chain (Base) — Reads USDC state on Base [JSON-RPC over HTTPS]
  - → `wkLlmClient` LLM extraction client — Purchase-intent consistency check [in-process]
  - → `apiNotify` Notifications and operator mirrors — Owner notices [in-process]
  - → `coordination` Coordination backend — Manifest refetch claims [Redis]
  - → `appState` App state — Wallets, mandates, purchases and notices; the operating key [SQL]
- Used by:
  - ← `apiWalletApi` Agent wallet API — Purchases, mandates and reconciliation [in-process]
  - ← `apiWalletAccess` Paid access adapters — Purchases through the wallet service [in-process]
  - ← `gwAgentRuns` Agent runs — Spend mandates for agent runs [in-process]

##### Paid access adapters — `apiWalletAccess`

*Component · Python*

Buys and provisions prepaid access credentials through access adapters and executes paid MCP tool calls with them over a public-only, origin-pinned transport that scrubs the credential from logs and results. The access policy re-validates the caller on every call.

- Code: `src/wallet/access*.py`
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

Phone and browser voice sessions with an agent: bridges resampled audio to the Gemini Live API, holds one call lease per agent, verifies Twilio signatures, stores calls and transcripts and reads the Gemini and Twilio secrets from the vault on every call.

- Code: `src/voice/**`
- Uses:
  - → `geminiLive` Gemini Live API — Bidirectional audio and text [WebSocket]
  - → `twilio` Twilio — Enrolment calls and hang-ups [HTTPS]
  - → `apiArtifactsService` Artifacts service — The agent reads artifacts during a call [in-process]
  - → `wkProductJobs` Agent, support, voice and wallet jobs — Queues the post-call summary and the sweep [job queue]
  - → `coordination` Coordination backend — Call lease and presence [Redis]
  - → `appState` App state — voice_calls, phone numbers and vault secrets [SQL]
- Used by:
  - ← `gwVoice` Voice call endpoints — Bridges the call to a voice session [in-process]

#### Web UI

##### Web pages — `apiWeb`

*Component · Jinja2, FastAPI*

Every server-rendered page (base_ds and base_page templates with page-model helpers), the SPA shell that serves the React pages listed in web/spa-routes.json and keeps the Jinja twin at /_legacy<path>, and the bundled user documentation and what's new. A page resolves its caller before it renders and never extends the legacy base.html.

- Code: `app/web/*.py` `app/web/templates/**` `app/documentation.py` `app/whats_new.py` `app/markdown_render.py` `app/user_docs/**`
- Uses:
  - → `apiPatResolver` Caller resolution — Resolves the cookie session [in-process]
  - → `apiAccess` Access gates — Page gating [in-process]
  - → `apiLibraryModels` Library read models — Library, stack, sharing, package and agent read models [in-process]
  - → `apiInstanceAdmin` Instance admin and operations — Admin dashboard signals [in-process]
  - → `cliSharedContracts` CLI and server shared contracts — Client capability table [in-process]
  - → `appState` App state — Page data [SQL]
- Used by:
  - ← `apiAppFactory` App factory and process roles — Mounts static files, the SPA shell and every REST router [in-process]
  - ← `spaShell` SPA runtime and typed API client — Bootstrap JSON (user, CSRF token, routes) and the hashed bundle [HTML + JSON]

##### Chat browser client — `apiChatClient`

*Component · JavaScript*

chat.js and its satellites render the chat page, history, onboarding, citations, session transcripts and voice calls in the browser. One chat WebSocket per open conversation resumes with ?last_seq, so the gateway replays exactly the missing frames. Markdown is rendered only through AgnesMarkdown.render.

- Code: `app/web/static/js/chat*.js` `app/web/static/js/voice_*.js` `app/web/static/js/session_transcript*.js` `app/web/static/js/suggested_questions.js` `app/web/static/js/grounded_selection.js` `app/web/static/css/chat*.css` `app/web/static/css/suggested_questions.css`
- Uses:
  - → `gwChatApi` Chat API — Chat WebSocket with last_seq; chat REST; per-user status stream [WebSocket, HTTPS]
  - → `gwVoice` Voice call endpoints — Voice call WebSocket [WebSocket]
  - → `apiWebAssets` Web UI static assets — Sanitizes markdown through markdown_safe.js [in-process]

##### Web UI static assets — `apiWebAssets`

*Component · JavaScript, CSS*

Static assets served from /static with no CDN: design-system tokens and components, page scripts (rail, admin console, artifacts pages, library, tour), the one markdown sanitizer (components/markdown_safe.js), MCP source icons and vendored libraries. Colours come only from --ds-* tokens.

- Code: `app/web/static/**`
- Uses:
  - → `apiInstanceAdmin` Instance admin and operations — Page scripts call the JSON API with the session cookie [HTTPS]
- Used by:
  - ← `apiChatClient` Chat browser client — Sanitizes markdown through markdown_safe.js [in-process]

### role: gateway — `gateway`

*Container · Python, FastAPI, Uvicorn*

Live chat and agent sessions: one sandbox per conversation, the turn pump, streamed frames and the Slack and voice surfaces. ChatManager exists only where the role includes gateway.

- Uses:
  - → `appsRunner` apps-runner — Creates the docker sandbox; stdin and frame stream [HTTP]
  - → `kaiAgent` kai-agent engine — Runs a turn on the kai-agent engine [HTTP + SSE]
  - → `appState` App state — Chat sessions, messages, agent runs and usage [SQL]
  - → `coordination` Coordination backend — Routing leases, replay streams, notification pub/sub [Redis]
  - → `stateDisk` Instance data disk — Per-user and per-session workspaces [File]
  - → `api` role: api — In-process calls into shared api code: broker policy, artifacts, repositories [in-process]
- Used by:
  - ← `caddy` Caddy — /api/chat/*, /api/notifications/ws, /api/slack/* [HTTP]

#### Session lifecycle

##### Chat API — `gwChatApi`

*Component · FastAPI, WebSocket*

The /api/chat REST and WebSocket routes (sessions, streaming and join, uploads, session files, citations, co-presence) and the Slack HTTP events endpoint. Without a local ChatManager every route answers 503 chat_disabled.

- Code: `app/api/chat.py` `app/api/chat_*.py` `app/api/slack.py`
- Uses:
  - → `gwChatManager` ChatManager — Starts sessions, sends turns, streams frames [in-process]
  - → `gwSlackBot` Slack bot — Hands signature-verified Slack events, commands and interactivity over [in-process]
  - → `coordination` Coordination backend — Join tickets; replay and inbound streams [Redis]
  - → `appState` App state — chat_sessions and chat_messages [SQL]
  - → `objectStore` Object store — Promotes session deliverables to stored files [S3]
  - → `apiArtifacts` Artifacts API — Saves a session file as an artifact [in-process]
- Used by:
  - ← `apiChatClient` Chat browser client — Chat WebSocket with last_seq; chat REST; per-user status stream [WebSocket, HTTPS]
  - ← `cliAgents` Agents, chat and wallet commands — Chat uploads and sessions [HTTPS]
  - ← `spaArtifacts` Artifacts pages — Deck island reads a session's deck file [HTTPS]

##### Agent sessions API — `gwAgentSessions`

*Component · FastAPI, SSE*

The agent API: POST /api/v1/agents/{slug}/responses (synchronous on the local ChatManager or queued as an agent_response job), multi-turn sessions streamed as AG-UI SSE, and depth-1 delegation that spawns the delegate under the original caller's identity. A coordination lease serializes turns per session.

- Code: `app/api/agent_runtime.py` `app/api/agent_sessions.py` `app/api/agent_sse.py` `app/api/agent_delegation.py`
- Uses:
  - → `gwChatManager` ChatManager — run_one_shot, create_session, handle_delegation [in-process]
  - → `wkProductJobs` Agent, support, voice and wallet jobs — Queues an asynchronous response as an agent_response job [job queue]
  - → `coordination` Coordination backend — Per-session turn lease [Redis]
  - → `appState` App state — agent_runs, jobs and session artifacts [SQL]
  - → `apiBroker` Secret broker — Checks the monthly token budget before a run [in-process]
- Used by:
  - ← `clientApp` Client application — POST /api/v1/agents/{slug}/responses and sessions [HTTPS + PAT]
  - ← `cliAgents` Agents, chat and wallet commands — Responses and multi-turn sessions streamed as AG-UI SSE [HTTPS]

##### ChatManager — `gwChatManager`

*Component · Python*

Owns every live chat and agent session on its replica: create, spawn through a sandbox provider, turn pump, seq-stamped broadcast, idle reap, takeover of a foreign session, delegation and auto-title. Built only in a gateway-role process; a session's live state exists only on the replica holding its chat:{id} lease.

- Code: `app/chat/__init__.py` `app/chat/manager.py` `app/chat/persistence.py` `app/chat/types.py` `app/chat/config.py` `app/chat/audit.py` `app/chat/auto_title.py` `app/chat/session_status.py` `app/chat/session_export.py` `app/chat/message_parts.py` `app/chat/readiness.py` `app/chat/harness.py` `app/chat/grant_seed.py` `app/chat/conversation_link.py` `app/chat/agent_display.py` `app/chat/thumbnail_gate.py` `app/chat/session_identity.py` `app/chat/copresence_summary.py`
- Uses:
  - → `gwRouting` Routing lease — Claims, renews and releases chat:{id} [in-process]
  - → `gwReplay` Replay and inbound streams — Stamps a seq on every outbound frame [in-process]
  - → `gwProvider` Sandbox providers — Spawns, pauses, resumes and kills the session's sandbox [in-process]
  - → `gwWorkspace` Workspace and profile staging — Prepares the session workdir before spawn [in-process]
  - → `gwArtifacts` Artifact harvest — Harvests the files a turn produced [in-process]
  - → `gwGrounding` Answer grounding and suggestions — Builds the sources block from the turn's tool calls [in-process]
  - → `gwAgentRuns` Agent runs — Records agent turns as agent_runs rows [in-process]
  - → `gwTurnHandoff` Turn handoff and model credentials — Publishes the turn record; reads broker-metered usage [in-process]
  - → `gwSlackBot` Slack bot — Streams a Slack-started turn back through SlackSinkBridge [in-process]
  - → `apiBroker` Secret broker — Checks the token budget; mints kai-agent engine session tokens [in-process]
  - → `appState` App state — chat_sessions, chat_messages, participants and user_workdirs [SQL]
  - → `coordination` Coordination backend — Per-user session status pub/sub [Redis]
  - → `anthropic` Anthropic API — Auto-title, called directly and not through the broker [HTTPS]
  - → `vertex` Google Vertex AI — Auto-title when the chat provider is Vertex [HTTPS]
- Used by:
  - ← `apiAppFactory` App factory and process roles — Constructs ChatManager when the gateway role is enabled [in-process]
  - ← `apiSemanticApi` Semantic layer API — Auto-draft sweep runs headless sessions [in-process]
  - ← `apiUsage` Usage and sessions admin API — Chat debug, tail and kill on the local ChatManager [in-process]
  - ← `gwChatApi` Chat API — Starts sessions, sends turns, streams frames [in-process]
  - ← `gwAgentSessions` Agent sessions API — run_one_shot, create_session, handle_delegation [in-process]
  - ← `gwAgentRuns` Agent runs — Attaches headless and streaming sinks for one turn [in-process]
  - ← `gwSlackBot` Slack bot — Runs a direct message or mention as a chat turn [in-process]
  - ← `wkRuntime` Job runtime — agent_response runs a turn on the live ChatManager [in-process]
  - ← `wkProductJobs` Agent, support, voice and wallet jobs — Runs the agent turn on the live ChatManager [in-process]

##### Routing lease — `gwRouting`

*Component · Python*

chat:{id} names the one gateway replica holding a session's live sandbox. Claimed on spawn and renewed on the idle-reaper heartbeat; an unreachable backend counts as a lost claim.

- Code: `app/chat/routing.py`
- Uses:
  - → `coordination` Coordination backend — Acquires, renews, reads and releases the chat:{id} lease [Redis]
- Used by:
  - ← `gwChatManager` ChatManager — Claims, renews and releases chat:{id} [in-process]

##### Replay and inbound streams — `gwReplay`

*Component · Python*

Every outbound frame gets a monotonic seq in a bounded chat-out:{id} stream, so a reconnect with ?last_seq receives exactly the gap. A command that lands on a non-owning replica is forwarded through chat-in:{id}.

- Code: `app/chat/replay.py` `app/chat/inbound.py` `app/chat/frame_seq.py`
- Uses:
  - → `coordination` Coordination backend — chat-out:{id} and chat-in:{id} streams [Redis]
- Used by:
  - ← `gwChatManager` ChatManager — Stamps a seq on every outbound frame [in-process]

##### Notifications WebSocket — `gwNotifications`

*Component · FastAPI, WebSocket*

/api/notifications/ws: each socket subscribes to the notify:{user} channel. The route closes on a process without the gateway role.

- Code: `app/api/notifications_ws.py`
- Uses:
  - → `coordination` Coordination backend — Subscribes to notify:{user} [Redis]

#### Sandbox and workspace

##### Sandbox providers — `gwProvider`

*Component · Python*

The SandboxProvider protocol with two engines: docker, which makes every container call through apps-runner and never touches the Docker socket, and kai-agent, the default chat provider, whose SSE stream is translated into runner frames. Staging the transcript, CLI wheel and uploads is provider-agnostic.

- Code: `app/chat/provider.py` `app/chat/docker_provider.py` `app/chat/kai_engine_provider.py` `app/chat/kai_engine_files.py` `app/chat/sandbox_runner_client.py` `app/chat/sandbox_staging.py` `app/chat/sandbox_uploads.py`
- Uses:
  - → `appsRunner` apps-runner — up, pause, resume, rm and stdin; NDJSON frame stream; file read and write [HTTP + bearer]
  - → `kaiAgent` kai-agent engine — Turns, stop, approval and sandbox file reads [HTTP + SSE, engine JWT]
  - → `stateDisk` Instance data disk — Bind-mounts the user's workspace into the docker sandbox [File]
- Used by:
  - ← `gwChatManager` ChatManager — Spawns, pauses, resumes and kills the session's sandbox [in-process]
  - ← `gwArtifactChat` Ask Agnes in artifacts — Stages selection images into the sandbox uploads [in-process]
  - ← `gwArtifacts` Artifact harvest — Reads output files from the sandbox [in-process]

##### Workspace and profile staging — `gwWorkspace`

*Component · Python*

Seeds each user's workspace from the initial workspace template and builds per-session directories with the RBAC-filtered CLAUDE.md, marketplace plugins, corporate-memory rules, the user's memory notes, the skills catalog and agent profiles. Everything is resolved for the session's content identity, never a wider one.

- Code: `app/chat/workdir.py` `app/chat/workspace_prompt.py` `app/chat/marketplace_payload.py` `app/chat/memory_rules.py` `app/chat/user_memory.py` `app/chat/user_memory_rules.py` `app/chat/skills_catalog.py` `app/chat/profiles.py` `app/chat/profile_context.py` `app/chat/agent_profile.py`
- Uses:
  - → `stateDisk` Instance data disk — Per-user workspace and session directories [File]
  - → `apiWorkspaceTemplates` Workspace templates and prompts — Renders the workspace CLAUDE.md; reads the initial workspace template [in-process]
  - → `apiMarketplaceServer` Aggregated marketplace server — Packages the caller's filtered marketplace for the sandbox [in-process]
  - → `apiKnowledgeApi` Corporate memory and knowledge API — Corporate memory as .claude/rules/km_*.md [in-process]
  - → `appState` App state — Agent rows for the spawn-time profile and scope [SQL]
- Used by:
  - ← `gwChatManager` ChatManager — Prepares the session workdir before spawn [in-process]

##### File intake and previews — `gwFileIntake`

*Component · Python*

Upload type allowlists for chat and collections, connector attachment catalogues, OOXML structural previews, per-slide deck images rendered with LibreOffice and cached by content hash, and image thumbnails.

- Code: `src/corpus_allowlist.py` `src/attachment_sources.py` `src/chat_upload_types.py` `src/office_preview.py` `src/deck_preview.py` `src/images/__init__.py` `src/images/thumbnail.py`
- Uses:
  - → `wkConvert` Document conversion — Converts a deck to PDF with LibreOffice [in-process]
  - → `apiJiraConnector` Jira connector — Jira attachment catalogue [in-process]
- Used by:
  - ← `apiCollectionsApi` Collections and fact graph API — Upload type allowlists [in-process]

#### Agent runs and answers

##### Agent runs — `gwAgentRuns`

*Component · Python*

Runs agents called as an API: one-shot and durable agent jobs with the agent_job_protocol outbox, a start deadline and one terminal seam for cancel and close; headless and SSE sinks over ChatManager; json_schema structured output (prompt steering plus post-validation); unattended tool approvals; owner execution profiles bounded by operator ceilings. Untrusted JSON Schemas are evaluated only in a resource-limited child process.

- Code: `app/chat/agent_jobs.py` `app/chat/agent_job_turns.py` `app/chat/agent_outcome.py` `app/chat/agent_run_*.py` `app/chat/agent_start_deadline.py` `app/chat/agent_usage.py` `app/chat/headless.py` `app/chat/streaming_sink.py` `app/chat/structured_output.py` `app/chat/tool_approvals.py` `app/agent_execution_policy.py` `app/agent_run_access.py` `src/_subprocess_runner.py` `src/schema_evaluation.py` `src/_schema_eval_worker.py`
- Uses:
  - → `appState` App state — agent_runs, the agent_job_protocol outbox and execution profiles [SQL]
  - → `wkProductJobs` Agent, support, voice and wallet jobs — Queues agent_run jobs [job queue]
  - → `gwChatManager` ChatManager — Attaches headless and streaming sinks for one turn [in-process]
  - → `coordination` Coordination backend — Per-job pub/sub channel [Redis]
  - → `apiWalletPayments` Agent wallet payments — Spend mandates for agent runs [in-process]
- Used by:
  - ← `apiAgentsApi` Agent profiles API — Queues agent runs for schedules and triggers [job queue]
  - ← `gwChatManager` ChatManager — Records agent turns as agent_runs rows [in-process]
  - ← `wkRuntime` Job runtime — Closes agent_runs rows at the terminal seam [in-process]
  - ← `wkProfiler` Data profiler — Runs each profile through the JSON-over-stdin subprocess runner [in-process]

##### Answer grounding and suggestions — `gwGrounding`

*Component · Python*

Checks what an answer claims against the tool calls the turn actually ran: resolves document claims to RBAC-safe links, derives artifact sources, and serves suggested starters, memory follow-ups and the data overview. Nothing the turn did not run is shown as a source.

- Code: `app/chat/sources.py` `app/chat/artifact_sources.py` `app/chat/document_links.py` `app/chat/suggestions.py` `app/chat/next_actions_memory.py` `app/chat/data_overview.py` `app/chat/data_overview_source.py`
- Uses:
  - → `apiAccess` Access gates — Checks RBAC before linking a document [in-process]
  - → `apiGrants` Grant resolution — Accessible tables for the data overview [in-process]
  - → `appState` App state — table_registry, usage ranking and document rows [SQL]
- Used by:
  - ← `gwChatManager` ChatManager — Builds the sources block from the turn's tool calls [in-process]

##### Ask Agnes in artifacts — `gwArtifactChat`

*Component · Python*

The artifact-companion and artifact-discuss profiles, each bound to one artifact version: grounds a reader's text, element and region selections against the stored version, stages selection images and renders approval previews for artifact writes. A reader can discuss only what they can open.

- Code: `app/chat/artifact_companion.py` `app/chat/artifact_chat.py` `app/chat/artifact_attachments.py` `app/chat/artifact_selection*.py` `app/chat/approval_preview.py`
- Uses:
  - → `apiArtifactsReader` Artifacts reader host — Checks the reader's role on the version [in-process]
  - → `apiArtifactsService` Artifacts service — Reads the published version to ground a selection [in-process]
  - → `gwProvider` Sandbox providers — Stages selection images into the sandbox uploads [in-process]
  - → `apiArtifacts` Artifacts API — Previews comment and publish payloads [in-process]

##### Artifact harvest — `gwArtifacts`

*Component · Python*

At turn end copies the files the agent wrote in its sandbox to the object store and registers them in agent_artifacts, scoped to the session and turn. Best-effort: a no-op without an object store.

- Code: `app/chat/artifact_harvest.py`
- Uses:
  - → `gwProvider` Sandbox providers — Reads output files from the sandbox [in-process]
  - → `objectStore` Object store — Uploads harvested files [S3]
  - → `appState` App state — agent_artifacts rows [SQL]
- Used by:
  - ← `gwChatManager` ChatManager — Harvests the files a turn produced [in-process]

##### Turn handoff and model credentials — `gwTurnHandoff`

*Component · Python*

Seams the secret broker and auto-title rely on: keyless upstream credentials (Anthropic workload-identity token exchange, Google access tokens for Vertex) and the per-turn record and usage counters ChatManager publishes, so a broker on any replica can meter the turn. No credential from here may reach the sandbox.

- Code: `app/auth/wif.py` `app/auth/vertex_gcp.py` `app/chat/turn_usage.py` `app/chat/turn_context.py`
- Uses:
  - → `anthropic` Anthropic API — Workload-identity token exchange [HTTPS]
  - → `vertex` Google Vertex AI — Google access tokens [HTTPS]
  - → `coordination` Coordination backend — Turn record and per-turn usage counters [Redis]
- Used by:
  - ← `apiBroker` Secret broker — Reads the turn record; keyless upstream credentials [in-process]
  - ← `gwChatManager` ChatManager — Publishes the turn record; reads broker-metered usage [in-process]

#### Surfaces

##### Slack bot — `gwSlackBot`

*Component · Python, Slack Bolt*

The Slack surface, running inside the gateway process: signature-verified HTTP events, slash commands and interactivity, or one Socket Mode connection held under the slack-socket-mode lease. Binds Slack users to Agnes users with a six-digit code and streams turns into threaded replies. services/teams_bot holds a Bot Framework verifier no runtime code imports.

- Code: `services/slack_bot/**` `services/teams_bot/**`
- Uses:
  - → `gwChatManager` ChatManager — Runs a direct message or mention as a chat turn [in-process]
  - → `slack` Slack — Threaded replies, ephemeral messages and reactions [HTTPS]
  - → `slack` Slack — Receives events over Socket Mode [WebSocket]
  - → `appState` App state — Slack binding codes and audit rows [SQL]
  - → `coordination` Coordination backend — slack-socket-mode leader lease [Redis]
- Used by:
  - ← `gwChatApi` Chat API — Hands signature-verified Slack events, commands and interactivity over [in-process]
  - ← `gwChatManager` ChatManager — Streams a Slack-started turn back through SlackSinkBridge [in-process]

##### Voice call endpoints — `gwVoice`

*Component · FastAPI, WebSocket*

The browser voice WebSocket (/api/v1/agents/{slug}/voice, ticket-authenticated) and Twilio phone-call webhooks and media stream. Twilio signatures are validated on every webhook and stream; sockets close on a process without the gateway role.

- Code: `app/api/voice_*.py`
- Uses:
  - → `apiVoice` Voice calls — Bridges the call to a voice session [in-process]
  - → `coordination` Coordination backend — Voice tickets and call leases [Redis]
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
  - → `coordination` Coordination backend — Per-job leases [Redis]
  - → `stateDisk` Instance data disk — Marketplace clones, packaged knowledge, collected sessions [File]
- Used by:
  - ← `api` role: api — Queues jobs [job queue]

#### Job runtime

##### Job runtime — `wkRuntime`

*Component · Python*

Durable jobs: lane slots claim with claim_next (FOR UPDATE SKIP LOCKED, a fresh lease_token per claim), heartbeat at a third of the lease, reap expired leases and drain on shutdown; a stale slot's late write is rejected by its lease_token. Lanes are heavy, light, agent and extraction; AGNES_WORKER_LANES picks which a process runs. register_all_kinds holds the thin handlers for about 50 job kinds; agent_response and agent_run register only where a live ChatManager exists.

- Code: `app/worker/__init__.py` `app/worker/runtime.py` `app/worker/registry.py` `app/worker/wakeup.py` `app/worker/kinds.py`
- Uses:
  - → `appState` App state — claim_next, heartbeat, complete and fail on jobs; LISTEN agnes_jobs wakeup [SQL]
  - → `apiManifest` Distribution and sync API — data-refresh runs the _run_sync body [in-process]
  - → `wkOrchestrator` SyncOrchestrator — analytics-rebuild, analytics-migrate, jira-refresh, ducklake-maintenance [in-process]
  - → `wkMirror` Object store and distribution mirror — distribution-mirror after every successful data-refresh [in-process]
  - → `wkCrawler` SharePoint crawler — corpus-extraction, folder reindex, ACL sync [in-process]
  - → `wkFacts` Fact extraction — sharepoint-facts-extraction [in-process]
  - → `wkMarketplaceSync` Marketplace sync — marketplaces-sync [in-process]
  - → `wkMemoryCapture` Corporate memory capture — corporate-memory [in-process]
  - → `wkSessionCollector` Session collector — session-collector [in-process]
  - → `wkKnowledgePackaging` Knowledge packaging and digests — knowledge-packaging [in-process]
  - → `wkArtifactsJobs` Artifacts maintenance jobs — artifacts blob delete, reconcile, summarize, code-review and usage jobs [in-process]
  - → `apiArtifactsLiveData` Artifacts live data — artifacts-refresh under a per-artifact lease [in-process]
  - → `gwAgentRuns` Agent runs — Closes agent_runs rows at the terminal seam [in-process]
  - → `gwChatManager` ChatManager — agent_response runs a turn on the live ChatManager [in-process]
  - → `apiTelemetry` Metrics, logging and debug panels — Claim, failure, duration and running-job metrics [in-process]
  - → `coordination` Coordination backend — Per-job leases such as artifacts-refresh [Redis]
- Used by:
  - ← `apiAppFactory` App factory and process roles — Starts the worker loop when the worker role is enabled [in-process]
  - ← `apiManifest` Distribution and sync API — Queues data-refresh [job queue]
  - ← `apiJiraConnector` Jira connector — Queues a deduplicated jira-refresh [job queue]
  - ← `apiCollectionsApi` Collections and fact graph API — Queues collections-purge, corpus-extraction and facts jobs [job queue]
  - ← `apiArtifactsLiveData` Artifacts live data — Queues artifacts-refresh [job queue]
  - ← `apiInstanceAdmin` Instance admin and operations — Queues analytics-rebuild, knowledge-packaging and other registered kinds [job queue]

##### Agent, support, voice and wallet jobs — `wkProductJobs`

*Component · Python*

Handlers for agent_run (a durable agent run on the agent lane) and agent-job-sweep, which only a worker that also runs the gateway role registers; support-sync retries of the support mirror; voice-call-post and voice-call-sweep summaries; wallet-reconcile and wallet-catalog-sync.

- Code: `app/worker/kinds_agent_run.py` `app/worker/kinds_support_sync.py` `app/worker/kinds_voice.py` `app/worker/kinds_wallet_*.py`
- Uses:
  - → `gwChatManager` ChatManager — Runs the agent turn on the live ChatManager [in-process]
  - → `apiNotify` Notifications and operator mirrors — Retries undelivered support reports and comments [in-process]
  - → `wkLlmClient` LLM extraction client — Voice-call summary [in-process]
  - → `apiWalletAccess` Paid access adapters — Reconciles purchased access [in-process]
  - → `appState` App state — agent_job_protocol, agent_runs, wallet and voice call rows [SQL]
  - → `evmChain` EVM chain (Base) — Reconciles purchases against the chain [JSON-RPC over HTTPS]
  - → `x402Network` x402 merchants and discovery — Refreshes the x402 discovery catalog [HTTPS]
- Used by:
  - ← `apiVoice` Voice calls — Queues the post-call summary and the sweep [job queue]
  - ← `gwAgentSessions` Agent sessions API — Queues an asynchronous response as an agent_response job [job queue]
  - ← `gwAgentRuns` Agent runs — Queues agent_run jobs [job queue]

##### Outbound deliveries — `wkDeliveries`

*Component · Python, HTTPS*

One SSRF-hardened, HMAC-signed webhook transport (resolve and pin before every send) for agent and artifact webhooks, plus the agent-job-deliveries outbox with exponential backoff, artifact watch digests and relays to Slack, Telegram and webhook channels, mention delivery and expiry reminders. A user-supplied URL leaves the instance only through this transport.

- Code: `app/chat/webhook_delivery.py` `app/artifacts/watch_delivery.py` `app/worker/kinds_artifact_expiry.py` `app/worker/kinds_artifact_mentions.py` `app/worker/kinds_agent_job_deliveries.py`
- Uses:
  - → `webhookReceivers` Webhook receivers — HMAC-signed POST to an owner-registered URL, IP pinned after a public-address check [HTTPS]
  - → `slack` Slack — Artifact watch digests [HTTPS]
  - → `telegram` Telegram — Artifact watch digests [HTTPS]
  - → `smtpRelay` SMTP relay — Mention and expiry emails [SMTP]
  - → `apiNotify` Notifications and operator mirrors — In-app notifications for mentions, expiry and agent results [in-process]
  - → `appState` App state — Delivery outbox, watch channels and agent webhooks [SQL]
- Used by:
  - ← `apiArtifactsService` Artifacts service — Owner change webhooks [job queue]
  - ← `apiArtifactsSharing` Artifacts sharing — Watch digests and relays [job queue]
  - ← `wkArtifactsJobs` Artifacts maintenance jobs — Pinned-IP transport for the telemetry export [in-process]

#### Data path

##### Keboola connector — `wkKeboola`

*Component · Python, DuckDB Keboola extension*

Pulls registered Keboola Storage tables into extracts/keboola: DuckDB extension ATTACH first, Storage API exports with signed-URL slice downloads as the fallback, skipping tables unchanged upstream and merging incremental and partitioned tables. Every output is published atomically and credentials go only to allowlisted hosts.

- Code: `connectors/keboola/**`
- Uses:
  - → `keboola` Keboola — Attaches the project and copies tables to parquet [DuckDB Keboola extension]
  - → `keboola` Keboola — Export jobs, table metadata and change detection; signed-URL slice downloads [Storage API, HTTPS]
  - → `extracts` Extracts tree — extract.duckdb (_meta and views) and data/*.parquet via atomic publish [File]
  - → `wkExtractContract` Extract contract and remote-attach gate — Atomic publish and connection resolution [in-process]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Checks the ATTACH host allowlist before a token leaves [in-process]
  - → `appState` App state — table_registry, source_connections and connection secrets; sync_state [SQL]
- Used by:
  - ← `apiInstanceAdmin` Instance admin and operations — Discovery and test-connection [in-process]

##### BigQuery connector — `wkBigQuery`

*Component · Python, DuckDB BigQuery extension*

The single entry point for BigQuery: config and credentials (key file, ADC through the metadata server, per-user delegated OAuth), DuckDB BigQuery sessions, dry-run cost estimates, job labels and metadata. The extractor writes remote views without downloading data; the api role loads the same package for remote queries, so a change here changes query-time behaviour too.

- Code: `connectors/bigquery/**`
- Uses:
  - → `bigquery` Google BigQuery — Attaches datasets and creates remote views [DuckDB BigQuery extension]
  - → `bigquery` Google BigQuery — Dry-run estimates and labelled Storage Read and jobs API reads [google-cloud-bigquery]
  - → `gcp` Google Cloud — ADC access token from the metadata server when no key file is set [HTTP]
  - → `apiSourceAccess` BigQuery enforcement modes — Per-user delegated credentials for passthrough reads [in-process]
  - → `extracts` Extracts tree — extract.duckdb with remote views [File]
  - → `appState` App state — bq_metadata_cache and table_registry [SQL]
- Used by:
  - ← `apiRemoteEngines` Remote engines — Sub-query COUNT pre-check and Arrow fetch [in-process]
  - ← `apiCatalog` Catalog and table metadata API — Labelled snapshot scans and metadata refresh [in-process]
  - ← `apiInstanceAdmin` Instance admin and operations — Discovery and test-connection [in-process]

##### Databricks connector — `wkDatabricks`

*Component · Python, Statement Execution API*

A Statement Execution API client with no SDK: materializes registered SQL to parquet, runs per-query remote execution under byte_limit, binds policy parameters, probes connectivity and can ATTACH Unity Catalog (experimental). A capped remote result is refused, never returned short, and credentials go only to allowlisted hosts.

- Code: `connectors/databricks/**`
- Uses:
  - → `databricks` Databricks — Runs registered SQL and fetches Arrow results [Statement Execution API]
  - → `databricks` Databricks — Optional Unity Catalog ATTACH for local joins [DuckDB uc_catalog]
  - → `extracts` Extracts tree — data/*.parquet and extract.duckdb remote views [File]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Host allowlist check before a token is sent [in-process]
  - → `appState` App state — table_registry and source_connections [SQL]
- Used by:
  - ← `apiRemoteEngines` Remote engines — Ships the statement to the warehouse [in-process]
  - ← `apiCatalog` Catalog and table metadata API — Remote schema and scan [in-process]
  - ← `apiInstanceAdmin` Instance admin and operations — Discovery and extract init on register [in-process]

##### Snowflake connector — `wkSnowflake`

*Component · Python, DuckDB Snowflake extension*

Connects through DuckDB's snowflake community extension to ATTACH accounts for remote rows, materialize registered SQL to parquet, browse the catalog and read remote columns. Every secret passes the host allowlist before it is created.

- Code: `connectors/snowflake/**`
- Uses:
  - → `snowflake` Snowflake — Attaches the account and runs materialized SQL [DuckDB Snowflake extension]
  - → `extracts` Extracts tree — data/*.parquet and extract.duckdb views [File]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Host allowlist check before the secret is created [in-process]
  - → `appState` App state — Connection secrets and table_registry [SQL]
- Used by:
  - ← `apiCatalog` Catalog and table metadata API — Remote schema [in-process]
  - ← `apiInstanceAdmin` Instance admin and operations — Discovery and extract init on register [in-process]

##### SyncOrchestrator — `wkOrchestrator`

*Component · Python, DuckDB*

Scans /data/extracts, validates every source and table identifier, ATTACHes each extract.duckdb and either rebuilds server.duckdb and swaps it atomically (legacy) or copy-ingests into DuckLake, always under rebuild_mutex() (an in-process lock plus a Postgres advisory lease). Also holds the sync_state key resolver and the sync_schedule evaluator.

- Code: `src/orchestrator.py` `src/scheduler.py` `src/sync_state_key.py`
- Uses:
  - → `extracts` Extracts tree — Scans and attaches every extract.duckdb read-only; hashes parquet parts [DuckDB]
  - → `analytics` Analytics plane — Rebuilds master views, or copy-ingests into DuckLake [DuckDB / DuckLake]
  - → `appState` App state — sync_state, view ownership and the rebuild advisory lease [SQL]
  - → `wkExtractContract` Extract contract and remote-attach gate — Gates _remote_attach replay on registered remote rows [in-process]
  - → `apiDuckdbSessions` DuckDB and DuckLake sessions — Takes the DuckLake writer singleton [in-process]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Extension, token and attach-host allowlists [in-process]
  - → `bigquery` Google BigQuery — Replays the BigQuery _remote_attach during a rebuild [DuckDB BigQuery extension]
  - → `keboola` Keboola — Replays the Keboola _remote_attach [DuckDB Keboola extension]
  - → `snowflake` Snowflake — Replays the Snowflake _remote_attach [DuckDB Snowflake extension]
  - → `databricks` Databricks — Replays the Unity Catalog _remote_attach [DuckDB uc_catalog]
  - → `duckdbExtensions` DuckDB extension repository — Installs community extensions named by _remote_attach [HTTPS]
- Used by:
  - ← `apiCollectionsIngest` Collections ingestion — Rebuilds the collection's source after a tabular ingest [in-process]
  - ← `apiDataAppTables` Data app tables write-back — Rebuilds the source after a write [in-process]
  - ← `wkRuntime` Job runtime — analytics-rebuild, analytics-migrate, jira-refresh, ducklake-maintenance [in-process]

##### Extract contract and remote-attach gate — `wkExtractContract`

*Component · Python, DuckDB*

Helpers every writer of the extract.duckdb contract uses: atomic parquet publish (temp file plus os.replace, so no reader sees a partial file), per-type validation of source_connections config, table-to-connection resolution, the gate deciding which sources may replay _remote_attach, and cleanup of orphaned _remote_attach rows.

- Code: `src/parquet_publish.py` `src/connection_resolver.py` `src/connection_specs.py` `src/remote_attach_gate.py` `src/remote_attach_cleanup.py`
- Uses:
  - → `extracts` Extracts tree — Publishes parquet atomically; removes orphaned _remote_attach rows [File]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Pins and normalizes connection endpoints [in-process]
  - → `appState` App state — source_connections, connection secrets and remote table_registry rows [SQL]
- Used by:
  - ← `apiDuckdbSessions` DuckDB and DuckLake sessions — Replays _remote_attach only for registered remote sources [in-process]
  - ← `apiDataAppTables` Data app tables write-back — Atomic publish [in-process]
  - ← `wkKeboola` Keboola connector — Atomic publish and connection resolution [in-process]
  - ← `wkOrchestrator` SyncOrchestrator — Gates _remote_attach replay on registered remote rows [in-process]

##### Data profiler — `wkProfiler`

*Component · Python, DuckDB*

Per-table and per-column statistics, alerts and sample rows over the extracts tree, one table per fresh subprocess during data-refresh so a large table cannot exhaust the worker; also the prompt and parse core of agnes admin autodoc-tables.

- Code: `src/profiler.py` `src/_profiler_worker.py` `src/table_autodoc.py`
- Uses:
  - → `extracts` Extracts tree — read_parquet over data/*.parquet [DuckDB]
  - → `gwAgentRuns` Agent runs — Runs each profile through the JSON-over-stdin subprocess runner [in-process]
  - → `appState` App state — Metric-to-table map and table profiles [SQL]

##### Object store and distribution mirror — `wkMirror`

*Component · Python, S3*

The vendor-neutral ObjectStore protocol with one S3-compatible implementation, and the _mirrored.json marker index the manifest trusts before it issues a signed URL. Resolves to none, meaning app-served downloads, when signed URLs are off or no bucket is configured; it never fails a manifest build.

- Code: `src/object_store.py` `src/distribution.py`
- Uses:
  - → `objectStore` Object store — Uploads changed parquet, reads and presigns objects, maintains _mirrored.json [S3]
  - → `extracts` Extracts tree — Reads the parquet the manifest already serves [File]
  - → `apiConfig` Runtime configuration, switches and secrets — Distribution bucket and signed-URL mode [in-process]
- Used by:
  - ← `apiArtifactsBlobStore` Artifacts blob store — ObjectStore interface and S3 client [in-process]
  - ← `wkRuntime` Job runtime — distribution-mirror after every successful data-refresh [in-process]

#### Document path

##### SharePoint crawler — `wkCrawler`

*Component · Python, Microsoft Graph*

The SharePoint document pipeline: per-drive Graph delta crawl with persisted delta links, shard planning, conversion and anonymization of each file in a memory-capped child process, ingest into corpus tables, change-notification subscriptions and completeness checks. Also mirrors item permissions into source-scoped groups and collection grants. A document that cannot be anonymized is never ingested raw, and under-sharing is surfaced, never granted silently.

- Code: `connectors/sharepoint/**`
- Uses:
  - → `sharepoint` Microsoft SharePoint — Delta crawl, item download, permissions and change subscriptions [Microsoft Graph]
  - → `entra` Microsoft Entra ID — App-only token with certificate credentials [HTTPS]
  - → `wkConvert` Document conversion — Converts each file to markdown [in-process]
  - → `wkAnonymize` Anonymization — Anonymizes markdown before ingest [in-process]
  - → `apiCollectionsIngest` Collections ingestion — Ingests the converted document [in-process]
  - → `wkFacts` Fact extraction — Starts the facts pass after a crawl [in-process]
  - → `apiGrants` Grant resolution — One naming rule for mirrored Entra groups [in-process]
  - → `appState` App state — corpus_files, extraction_runs, connection state, mirrored groups and grants [SQL]
  - → `stateDisk` Instance data disk — Per-connection state files on the frozen DuckDB backend [File]
- Used by:
  - ← `wkRuntime` Job runtime — corpus-extraction, folder reindex, ACL sync [in-process]

##### Document conversion — `wkConvert`

*Component · Python*

The one document-to-markdown converter behind every ingest path: Docling or markitdown for Office, LibreOffice resave for legacy formats, pypdfium2 with heading and table reconstruction for PDF, LLM OCR for scans without a text layer, vision transcription for images. It reports a deterministic error class rather than emitting wrong structure.

- Code: `src/ingest/convert.py` `src/ingest/pdf_structure.py` `src/ingest/scan_ocr.py` `src/ingest/vision.py` `src/ingest/text_extract.py` `src/ingest/confluence.py`
- Uses:
  - → `anthropic` Anthropic API — Scan OCR and image transcription [HTTPS]
  - → `vertex` Google Vertex AI — Scan OCR and image transcription on Vertex [HTTPS]
  - → `wkAnonymize` Anonymization — Builds its LLM client through the anonymization client factory [in-process]
- Used by:
  - ← `apiCollectionsIngest` Collections ingestion — Text extraction [in-process]
  - ← `gwFileIntake` File intake and previews — Converts a deck to PDF with LibreOffice [in-process]
  - ← `wkCrawler` SharePoint crawler — Converts each file to markdown [in-process]

##### Anonymization — `wkAnonymize`

*Component · Python*

Deterministic regex tier plus an optional LLM entity-recognition tier that replace entities with per-instance HMAC pseudonyms and unified aliases. The key is the vault row anonymization/hmac_key, provisioned once with an audit row; with a self-hosted detector configured, documents never fall back to a cloud model.

- Code: `src/anonymization*.py`
- Uses:
  - → `anthropic` Anthropic API — LLM entity detection [HTTPS]
  - → `vertex` Google Vertex AI — LLM entity detection on Vertex [HTTPS]
  - → `openaiCompat` OpenAI-compatible endpoint — Self-hosted detector endpoint [HTTPS]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Detector host and key allowlists [in-process]
  - → `apiAudit` Audit log — Audit row when the key is provisioned [in-process]
  - → `appState` App state — Reads or provisions the anonymization/hmac_key vault row [SQL]
- Used by:
  - ← `apiPolicies` Table access policies — agnes_hmac keyed by the instance anonymization key [in-process]
  - ← `apiKnowledgeApi` Corporate memory and knowledge API — Detects dialable contact details in notes [in-process]
  - ← `apiLlmObservability` LLM observability and cost — Anonymizes exported content [in-process]
  - ← `wkCrawler` SharePoint crawler — Anonymizes markdown before ingest [in-process]
  - ← `wkConvert` Document conversion — Builds its LLM client through the anonymization client factory [in-process]
  - ← `wkMemoryCapture` Corporate memory capture — Redacts contact details before storing [in-process]

##### Fact extraction — `wkFacts`

*Component · Python, LLM*

The LLM stage after a crawl: each document is read once with one system prompt plus the instance ontology, over synchronous calls or Anthropic Message Batches. Results go through the same facts ingest core as the HTTP route, so audience validation and the orphan sweep cannot differ.

- Code: `connectors/sharepoint/facts_extraction.py` `connectors/sharepoint/facts_prompt.py`
- Uses:
  - → `anthropic` Anthropic API — Per-document extraction; Message Batches for bulk passes [HTTPS]
  - → `vertex` Google Vertex AI — Synchronous extraction with per-connection region pinning [HTTPS]
  - → `wkLlmClient` LLM extraction client — Model tier and Vertex settings [in-process]
  - → `apiCollectionsApi` Collections and fact graph API — Ships facts through the facts ingest core [in-process]
  - → `appState` App state — Graph facts, the LLM response cache and per-connection facts state [SQL]
- Used by:
  - ← `wkRuntime` Job runtime — sharepoint-facts-extraction [in-process]
  - ← `wkCrawler` SharePoint crawler — Starts the facts pass after a crawl [in-process]

##### LLM extraction client — `wkLlmClient`

*Component · Python*

A provider-agnostic structured-extraction client built from the instance ai block: Anthropic json_schema, Claude on Vertex, or any OpenAI-compatible endpoint with a json_schema to json_object to prompt-JSON fallback, plus deadlines and tracing. The api, worker and gateway all use it, so an interface change ripples across every role.

- Code: `connectors/llm/**`
- Uses:
  - → `anthropic` Anthropic API — Structured extraction [HTTPS]
  - → `vertex` Google Vertex AI — Claude on Vertex with application default credentials [HTTPS]
  - → `openaiCompat` OpenAI-compatible endpoint — Structured output with progressive fallback [HTTPS]
  - → `apiEgressSafety` Egress allowlists and outbound safety — Base-URL host allowlist [in-process]
  - → `apiLlmObservability` LLM observability and cost — One trace per call [in-process]
- Used by:
  - ← `apiKnowledgeApi` Corporate memory and knowledge API — Auto-tagging and the detector dry run [in-process]
  - ← `apiCollectionsApi` Collections and fact graph API — Ontology drafting [in-process]
  - ← `apiBuilders` Builder assistants — Builder turn on the configured provider [in-process]
  - ← `apiArtifactsService` Artifacts service — Drafts decision suggestions [in-process]
  - ← `apiUsage` Usage and sessions admin API — Telemetry ask and facet-model resolution [in-process]
  - ← `apiSessionPipeline` Session pipeline — Verification and facet extraction [in-process]
  - ← `apiWalletPayments` Agent wallet payments — Purchase-intent consistency check [in-process]
  - ← `wkProductJobs` Agent, support, voice and wallet jobs — Voice-call summary [in-process]
  - ← `wkFacts` Fact extraction — Model tier and Vertex settings [in-process]
  - ← `wkMemoryCapture` Corporate memory capture — Catalog refresh, signal extraction, tagging and contradiction detection [in-process]
  - ← `wkSessionAnalysis` Session facet analysis — Facet extraction [in-process]
  - ← `wkKnowledgePackaging` Knowledge packaging and digests — Digest regeneration [in-process]
  - ← `wkArtifactsJobs` Artifacts maintenance jobs — Summary and code-review prompts [in-process]
  - ← `cliAdminData` Admin commands for data, access and the instance — agnes admin autodoc generates table descriptions [in-process]

#### Content and analytics

##### Corporate memory capture — `wkMemoryCapture`

*Component · Python, LLM*

Corporate memory capture: the signal pass over analysed conversations that stores memory_signals, and the corporate-memory job that sends every user's CLAUDE.local.md plus the existing catalog to one LLM call that must preserve item ids, then tags, resolves entities, scores confidence and applies the approval mode.

- Code: `src/corporate_memory/**` `src/memory_detection_logging.py` `services/corporate_memory/**` `app/worker/kinds_corporate_memory.py`
- Uses:
  - → `wkLlmClient` LLM extraction client — Catalog refresh, signal extraction, tagging and contradiction detection [in-process]
  - → `wkSessionAnalysis` Session facet analysis — Conversation records and knowledge-signal references [in-process]
  - → `wkAnonymize` Anonymization — Redacts contact details before storing [in-process]
  - → `stateDisk` Instance data disk — Uploaded CLAUDE.local.md files and refresh hashes [File]
  - → `appState` App state — knowledge_items, memory_signals and detection runs [SQL]
- Used by:
  - ← `apiKnowledgeApi` Corporate memory and knowledge API — Collector, governance and contradiction detection [in-process]
  - ← `wkRuntime` Job runtime — corporate-memory [in-process]

##### Session facet analysis — `wkSessionAnalysis`

*Component · Python, LLM*

Conversation facet extraction (deterministic facets, one structured LLM call with the transcript fenced as untrusted, reconciliation where recorded fact overrides the model) and the Postgres-only jobs around it: session-facets, session-topics fit and assign, conversation-export, client-session projection and next-action mining. The export advances its watermark only after a 2xx.

- Code: `src/session_analysis/**` `app/worker/kinds_session_facets.py` `app/worker/kinds_session_topics.py` `app/worker/kinds_conversation_export.py` `app/worker/kinds_client_session_projection.py` `app/worker/kinds_next_action_mining.py`
- Uses:
  - → `wkLlmClient` LLM extraction client — Facet extraction [in-process]
  - → `webhookReceivers` Webhook receivers — Conversation export as NDJSON batches to an allowlisted endpoint [HTTPS]
  - → `appState` App state — Chat sessions and messages, facets, topics and export watermarks [SQL]
- Used by:
  - ← `apiUsage` Usage and sessions admin API — Queues session-facets and session-topics-fit [job queue]
  - ← `apiSessionTelemetry` Session telemetry and search — Queues client-session-projection [job queue]
  - ← `apiSessionPipeline` Session pipeline — Facet decisions shared with the chat driver [in-process]
  - ← `wkMemoryCapture` Corporate memory capture — Conversation records and knowledge-signal references [in-process]

##### Session collector — `wkSessionCollector`

*Component · Python*

Legacy session-collector job that copies home-directory transcripts into /data/user_sessions; a no-op wherever AGNES_SKIP_LEGACY_COLLECTOR=1, which every compose service sets.

- Code: `services/session_collector/**`
- Uses:
  - → `stateDisk` Instance data disk — Copies home-directory transcripts into /data/user_sessions [File]
- Used by:
  - ← `wkRuntime` Job runtime — session-collector [in-process]

##### Knowledge packaging and digests — `wkKnowledgePackaging`

*Component · Python*

Builds one DuckDB file per Collection (chunks and embeddings) for the manifest and local search, regenerates admin-defined digests only when their source fingerprints change, and derives which connected system a Collection mirrors.

- Code: `src/knowledge_packaging.py` `src/knowledge_digests.py` `src/collection_sources.py`
- Uses:
  - → `wkLlmClient` LLM extraction client — Digest regeneration [in-process]
  - → `stateDisk` Instance data disk — Packaged knowledge files under DATA_DIR/knowledge [File]
  - → `appState` App state — Corpus chunks and files, knowledge_digests and source_connections [SQL]
- Used by:
  - ← `apiInstanceAdmin` Instance admin and operations — Regenerates knowledge digests on the scheduler's call [in-process]
  - ← `wkRuntime` Job runtime — knowledge-packaging [in-process]

##### Marketplace sync — `wkMarketplaceSync`

*Component · Python, git*

Clones or fast-forwards each registered marketplace into DATA_DIR/marketplaces/<slug>, seeds the bundled and contributed marketplaces, parses marketplace-metadata.json and mirrors its external assets. Repository tokens travel only in the git subprocess environment, never argv.

- Code: `src/marketplace.py` `src/marketplace_asset_*.py` `src/marketplace_metadata*.py` `src/marketplace_urls.py` `src/marketplace_listing.py` `src/skill_contribution.py`
- Uses:
  - → `marketplaceRepos` Marketplace git repositories — Shallow clone or fetch and reset [git]
  - → `marketplaceRepos` Marketplace git repositories — Mirrors cover images and docs named in marketplace-metadata.json [HTTPS]
  - → `apiBuiltinMarketplace` Built-in marketplace plugins — Copies the bundled marketplace onto the data volume at boot [in-process]
  - → `apiMarketplaceServer` Aggregated marketplace server — Invalidates the served zip and git caches after a sync [in-process]
  - → `stateDisk` Instance data disk — Marketplace clones [File]
  - → `appState` App state — marketplace_registry rows and sync state [SQL]
- Used by:
  - ← `apiMarketplaceApi` Marketplace and Store API — Sync now in the request process [in-process]
  - ← `wkRuntime` Job runtime — marketplaces-sync [in-process]

##### Artifacts maintenance jobs — `wkArtifactsJobs`

*Component · Python*

Artifacts background work: draining the two-phase blob-deletion outbox, expiring reserved uploads and reconciling the bucket under one instance-wide lease; LLM summaries and the code review that viewer-mode live data waits on; usage telemetry export. GC never decides a key is safe to delete, and a head version without a passing review never hands reader rows to author JavaScript.

- Code: `src/artifacts/gc.py` `src/artifacts/summaries.py` `src/artifacts/code_review*.py` `src/artifacts/usage_telemetry.py`
- Uses:
  - → `apiArtifactsBlobStore` Artifacts blob store — Deletes and lists artifact objects [in-process]
  - → `apiArtifactsService` Artifacts service — Reads version content and records review state [in-process]
  - → `wkLlmClient` LLM extraction client — Summary and code-review prompts [in-process]
  - → `wkDeliveries` Outbound deliveries — Pinned-IP transport for the telemetry export [in-process]
  - → `apiNotify` Notifications and operator mirrors — Notifies the author of a review verdict [in-process]
  - → `otlpCollector` OTLP collector — Artifact usage as OTLP logs [HTTPS]
  - → `coordination` Coordination backend — artifacts-reconcile lease [Redis]
  - → `appState` App state — Blob-deletion outbox, reserved versions, counters and usage records [SQL]
- Used by:
  - ← `apiArtifacts` Artifacts API — Queues an admin-triggered GC [job queue]
  - ← `apiArtifactsService` Artifacts service — Queues summarize and the security review for each head version [job queue]
  - ← `wkRuntime` Job runtime — artifacts blob delete, reconcile, summarize, code-review and usage jobs [in-process]

### Scheduler — `scheduler`

*Container · Python*

No state of its own: calls /api/admin/run-* and other REST endpoints on offset cadences with a bearer token over the compose network.

- Code: `services/scheduler/**`
- Uses:
  - → `api` role: api — Calls run-* and other endpoints on offset cadences [HTTP + bearer]
  - → `apiInstanceAdmin` Instance admin and operations — run-* maintenance endpoints [HTTP + bearer]

### Schema migrator — `migrate`

*Container · Alembic*

One-shot containers that run alembic upgrade head and the DuckDB-to-Postgres copy before the app and scheduler start.

- Code: `migrations/**`
- Uses:
  - → `appState` App state — alembic upgrade head; DuckDB-to-Postgres copy [SQL]
- Used by:
  - ← `apiAppStateSchema` App-state schema models — Checks and upgrades the schema at startup [Alembic]

### apps-runner — `appsRunner`

*Container · Python*

The only process holding the Docker socket: creates, wakes, sleeps and removes chat sandboxes and data-app containers under an image allowlist with fixed mounts, and serves the E2B-compatible sandbox gateway for kai-agent. No RBAC of its own; it trusts its bearer token.

- Code: `services/apps_runner/**`
- Uses:
  - → `sandbox` Chat sandbox — Creates and destroys the container [Docker socket]
  - → `dataApp` Hosted data app — Creates, wakes and sleeps the container [Docker socket]
- Used by:
  - ← `api` role: api — Data-app container control [HTTP]
  - ← `gateway` role: gateway — Creates the docker sandbox; stdin and frame stream [HTTP]
  - ← `kaiAgent` kai-agent engine — E2B-compatible sandbox gateway when sandboxes run locally [HTTP]
  - ← `apiDataApps` Hosted data apps — Up, stop, resume, status and logs [HTTP]
  - ← `apiInstanceAdmin` Instance admin and operations — Support bundle probes the sidecar [HTTP]
  - ← `gwProvider` Sandbox providers — up, pause, resume, rm and stdin; NDJSON frame stream; file read and write [HTTP + bearer]

### egress-proxy — `egressProxy`

*Container · Python*

Fail-closed CONNECT allowlist for chat sandboxes that refuses private and loopback ranges; the sandbox reaches Agnes itself directly.

- Code: `services/egress_proxy/**`
- Used by:
  - ← `sandbox` Chat sandbox — Every other outbound connection [CONNECT]

### dataapps-egress-proxy — `dataAppsEgressProxy`

*Container · Python*

A second instance of the egress-proxy image on the data-apps network: any public host, private ranges and metadata endpoints refused, fail-closed when down.

- Used by:
  - ← `dataApp` Hosted data app — Every other outbound connection [CONNECT]

### Telegram bot — `telegramBot`

*Container · Python*

Long-poll bot under one telegram-poll lease: verification codes, /status and notification dispatch. It relays no chat.

- Code: `services/telegram_bot/**`
- Uses:
  - → `telegram` Telegram — Long poll; sends messages [HTTPS]
  - → `coordination` Coordination backend — telegram-poll leader lease [Redis]
  - → `appState` App state — Verification codes and notification state [SQL]

### Chat sandbox — `sandbox`

*Container · Docker*

One per chat or agent session with the caller's stack materialized (skills, data, CLAUDE.md, memory). Runs the in-sandbox runner and relay, reaches Agnes directly and every other host only through the egress proxy, and holds no credential: model calls go through the broker.

- Code: `app/chat/runner.py` `app/chat/relay.py` `app/initial_workspace_default/**`
- Uses:
  - → `api` role: api — Agnes API and MCP calls; model calls through the broker [HTTP]
  - → `egressProxy` egress-proxy — Every other outbound connection [CONNECT]
  - → `apiBroker` Secret broker — Every model call, ticket-gated [HTTP]
  - → `cliMcp` Stdio MCP server — Runs the agnes stdio MCP server per session [stdio]
- Used by:
  - ← `appsRunner` apps-runner — Creates and destroys the container [Docker socket]

### kai-agent engine — `kaiAgent`

*Container · Node.js, external image*

External turn engine deployed next to Agnes and the default chat provider: its own agent loop and conversation store, calling back into Agnes with scoped tickets. services/kai_engine_stub is a development stand-in.

- Code: `services/kai_engine_stub/**`
- Uses:
  - → `api` role: api — Scoped tickets, MCP proxy and workspace tarball [HTTP]
  - → `appsRunner` apps-runner — E2B-compatible sandbox gateway when sandboxes run locally [HTTP]
  - → `e2b` E2B — Remote microVM sandboxes [HTTPS]
- Used by:
  - ← `gateway` role: gateway — Runs a turn on the kai-agent engine [HTTP + SSE]
  - ← `gwProvider` Sandbox providers — Turns, stop, approval and sandbox file reads [HTTP + SSE, engine JWT]

### Hosted data app — `dataApp`

*Container · Docker*

Analyst-authored Flask, Dash or static app next to the data, reached only through the api's RBAC-checked /apps/<slug> proxy; wakes on request and sleeps when idle. Its only route out is its egress proxy.

- Uses:
  - → `api` role: api — Agnes API with a scoped token [HTTP]
  - → `dataAppsEgressProxy` dataapps-egress-proxy — Every other outbound connection [CONNECT]
- Used by:
  - ← `api` role: api — RBAC-checked proxy to /apps/<slug> [HTTP / WebSocket]
  - ← `appsRunner` apps-runner — Creates, wakes and sleeps the container [Docker socket]
  - ← `apiDataApps` Hosted data apps — Proxies /apps/<slug> and bridges WebSockets [HTTP / WebSocket]

### Coordination backend — `coordination`

*Container · Redis | in-process*

Leases, pub/sub, streams, TTL keys and counters behind one contract with Redis and in-process implementations; Redis is what makes a role split and multi-replica chat possible. Job leases are not here: they live in the jobs table.

- Code: `app/coordination/**`
- Used by:
  - ← `api` role: api — Rate limits, caches, leases, notifications [Redis]
  - ← `gateway` role: gateway — Routing leases, replay streams, notification pub/sub [Redis]
  - ← `worker` role: worker — Per-job leases [Redis]
  - ← `telegramBot` Telegram bot — telegram-poll leader lease [Redis]
  - ← `apiConfig` Runtime configuration, switches and secrets — Announces a rotated secret so other replicas re-read it [Redis]
  - ← `apiTelemetry` Metrics, logging and debug panels — Coordination health collector [Redis]
  - ← `apiAuthProviders` Sign-in providers — Auth rate-limit buckets [Redis]
  - ← `apiSourceAccess` BigQuery enforcement modes — Single-flight token-refresh lease [Redis]
  - ← `apiCatalog` Catalog and table metadata API — Catalog cache invalidation [Redis]
  - ← `apiCollectionsIngest` Collections ingestion — Per-collection ingest lease [Redis]
  - ← `apiBroker` Secret broker — Per-turn usage counters and the monthly budget cache [Redis]
  - ← `apiArtifactsReader` Artifacts reader host — Reader-session end markers and view-as epochs [Redis]
  - ← `apiArtifactsLiveData` Artifacts live data — Viewer-mode per-reader cache [Redis]
  - ← `apiStore` Store guardrails — Review-in-flight marker [Redis]
  - ← `apiDataApps` Hosted data apps — Wake lease and last-request touch [Redis]
  - ← `apiOnboarding` Onboarding and self-service API — CLI login state [Redis]
  - ← `apiNotify` Notifications and operator mirrors — Publishes notify:{user} [Redis]
  - ← `apiWalletPayments` Agent wallet payments — Manifest refetch claims [Redis]
  - ← `apiVoice` Voice calls — Call lease and presence [Redis]
  - ← `gwChatApi` Chat API — Join tickets; replay and inbound streams [Redis]
  - ← `gwAgentSessions` Agent sessions API — Per-session turn lease [Redis]
  - ← `gwChatManager` ChatManager — Per-user session status pub/sub [Redis]
  - ← `gwRouting` Routing lease — Acquires, renews, reads and releases the chat:{id} lease [Redis]
  - ← `gwReplay` Replay and inbound streams — chat-out:{id} and chat-in:{id} streams [Redis]
  - ← `gwNotifications` Notifications WebSocket — Subscribes to notify:{user} [Redis]
  - ← `gwAgentRuns` Agent runs — Per-job pub/sub channel [Redis]
  - ← `gwTurnHandoff` Turn handoff and model credentials — Turn record and per-turn usage counters [Redis]
  - ← `gwSlackBot` Slack bot — slack-socket-mode leader lease [Redis]
  - ← `gwVoice` Voice call endpoints — Voice tickets and call leases [Redis]
  - ← `wkRuntime` Job runtime — Per-job leases such as artifacts-refresh [Redis]
  - ← `wkArtifactsJobs` Artifacts maintenance jobs — artifacts-reconcile lease [Redis]

### App state — `appState`

*Container · PostgreSQL | DuckDB*

Users, groups, grants, table_registry, jobs, chat, knowledge, semantic models, agents, tokens, artifacts and audit_log. Postgres is required for any role split; the DuckDB backend is frozen.

- Used by:
  - ← `api` role: api — Reads and writes app state through the repository factory [SQL]
  - ← `gateway` role: gateway — Chat sessions, messages, agent runs and usage [SQL]
  - ← `worker` role: worker — Claims jobs; writes catalog, knowledge, facts and audit rows [SQL]
  - ← `migrate` Schema migrator — alembic upgrade head; DuckDB-to-Postgres copy [SQL]
  - ← `telegramBot` Telegram bot — Verification codes and notification state [SQL]
  - ← `apiAppFactory` App factory and process roles — Polls process_restart_requests and signals the addressed process [SQL]
  - ← `apiConfig` Runtime configuration, switches and secrets — Fernet-encrypted system_secrets rows; first-boot seed of source_connections [SQL]
  - ← `apiMiddleware` HTTP middleware — Writes the route's declared audit action when the handler wrote none [SQL]
  - ← `apiTelemetry` Metrics, logging and debug panels — Queued-job gauge [SQL]
  - ← `apiAuthProviders` Sign-in providers — Users and Everyone membership, OAuth clients, login audit rows [SQL]
  - ← `apiGroupSync` Identity-provider group sync — Source-owned groups, memberships and sync snapshots [SQL]
  - ← `apiPatResolver` Caller resolution — Token hashes, users, session participants and agents [SQL]
  - ← `apiAccess` Access gates — user_groups, memberships and resource_grants [SQL]
  - ← `apiIdentityApi` Users, groups and tokens API — Users, groups, members, grants and tokens [SQL]
  - ← `apiRepositories` App-state repositories — Reads and writes app-state rows [SQL]
  - ← `apiAppStateSchema` App-state schema models — Pooled connections, bounded statements, advisory locks [SQL]
  - ← `apiDuckdbSessions` DuckDB and DuckLake sessions — system.duckdb on the frozen DuckDB backend [DuckDB]
  - ← `apiQuery` Query API — table_registry and sync_state; query audit rows [SQL]
  - ← `apiRemoteEngines` Remote engines — Remote table_registry rows per engine [SQL]
  - ← `apiPolicies` Table access policies — table_registry rows and access_policy_revisions [SQL]
  - ← `apiSourceAccess` BigQuery enforcement modes — Per-user source credentials, the enforcement snapshot and session audience [SQL]
  - ← `apiCatalog` Catalog and table metadata API — Registry, metric definitions, glossary terms, column metadata, metadata cache [SQL]
  - ← `apiManifest` Distribution and sync API — sync_state, table_registry and subscriptions [SQL]
  - ← `apiSourceConnections` Source connections — Connections; RBAC-filtered views of system tables [SQL]
  - ← `apiJiraConnector` Jira connector — Jira token and webhook secret from the vault [SQL]
  - ← `apiSemanticApi` Semantic layer API — Semantic models, sources, feedback and mutes [SQL]
  - ← `apiSemanticEngine` Semantic layer engine — semantic_models and their projections [SQL]
  - ← `apiKnowledgeApi` Corporate memory and knowledge API — knowledge_items, memory domains, digests and suggestions [SQL]
  - ← `apiCollectionsApi` Collections and fact graph API — Corpora, chunks, the fact graph and ontology drafts [SQL]
  - ← `apiCollectionsIngest` Collections ingestion — corpus_files, corpus_chunks and the derived table's registry row [SQL]
  - ← `apiKnowledgeSearch` Knowledge search — BM25 indexes on the DuckDB backend [DuckDB]
  - ← `apiAgentsApi` Agent profiles API — Agents, scope, agent PATs, schedules, triggers, webhooks and memories [SQL]
  - ← `apiBroker` Secret broker — Broker tickets, llm_calls, the model pin and the token budget [SQL]
  - ← `apiAgentAuthority` Agent authority and runs — agent_scope, data packages, collections, grants, agent_runs and credentials [SQL]
  - ← `apiMcpSources` MCP sources — mcp_sources, tool_registry, tool grants and source status [SQL]
  - ← `apiMcpConnector` Universal MCP connector — mcp_sources, tool_registry and per-user OAuth tokens [SQL]
  - ← `apiArtifacts` Artifacts API — Artifacts tables [SQL]
  - ← `apiArtifactsReader` Artifacts reader host — Artifacts, comments, shares and reader sessions [SQL]
  - ← `apiArtifactsService` Artifacts service — Artifacts, versions, threads, decisions and links [SQL]
  - ← `apiArtifactsSharing` Artifacts sharing — Grants, access requests, watch channels and watches [SQL]
  - ← `apiArtifactsLiveData` Artifacts live data — artifact_data snapshot rows [SQL]
  - ← `apiContentSystems` Content systems — Store entities a ref resolves to [SQL]
  - ← `apiStackApi` Stack and library API — Packages, subscriptions, recipes and grants [SQL]
  - ← `apiLibraryModels` Library read models — Packages, memory domains, grants, subscriptions, agents and corpora [SQL]
  - ← `apiMarketplaceApi` Marketplace and Store API — Submissions, versions, installs and grants [SQL]
  - ← `apiMarketplaceServer` Aggregated marketplace server — resource_grants for plugins and Store entities; audit rows [SQL]
  - ← `apiStore` Store guardrails — Submissions, verdicts and Store entities [SQL]
  - ← `apiWorkspaceTemplates` Workspace templates and prompts — Template overrides and sync state [SQL]
  - ← `apiDataApps` Hosted data apps — Data app registry and linked apps [SQL]
  - ← `apiDataAppTables` Data app tables write-back — Table declarations and audit rows [SQL]
  - ← `apiInstanceAdmin` Instance admin and operations — Registry, policies, jobs, usage and audit [SQL]
  - ← `apiVaultSecrets` Vault secret endpoints — Vault rows and audit [SQL]
  - ← `apiOnboarding` Onboarding and self-service API — Onboarding state, prompts, notifications and setup tokens [SQL]
  - ← `apiUsage` Usage and sessions admin API — audit_log, usage, llm_calls, sessions and client telemetry [SQL]
  - ← `apiSessionTelemetry` Session telemetry and search — client_sessions and usage rows [SQL]
  - ← `apiSessionPipeline` Session pipeline — Processor state, knowledge, usage and usage_turns [SQL]
  - ← `apiLlmObservability` LLM observability and cost — llm_calls ledger [SQL]
  - ← `apiIssues` Issue reports and support mirror — issue_reports and comments [SQL]
  - ← `apiNotify` Notifications and operator mirrors — Inbox rows and delivery markers [SQL]
  - ← `apiWalletApi` Agent wallet API — Wallet and finance tables [SQL]
  - ← `apiWalletPayments` Agent wallet payments — Wallets, mandates, purchases and notices; the operating key [SQL]
  - ← `apiWalletAccess` Paid access adapters — Access credentials and usage [SQL]
  - ← `apiVoice` Voice calls — voice_calls, phone numbers and vault secrets [SQL]
  - ← `apiWeb` Web pages — Page data [SQL]
  - ← `gwChatApi` Chat API — chat_sessions and chat_messages [SQL]
  - ← `gwAgentSessions` Agent sessions API — agent_runs, jobs and session artifacts [SQL]
  - ← `gwChatManager` ChatManager — chat_sessions, chat_messages, participants and user_workdirs [SQL]
  - ← `gwWorkspace` Workspace and profile staging — Agent rows for the spawn-time profile and scope [SQL]
  - ← `gwAgentRuns` Agent runs — agent_runs, the agent_job_protocol outbox and execution profiles [SQL]
  - ← `gwGrounding` Answer grounding and suggestions — table_registry, usage ranking and document rows [SQL]
  - ← `gwArtifacts` Artifact harvest — agent_artifacts rows [SQL]
  - ← `gwSlackBot` Slack bot — Slack binding codes and audit rows [SQL]
  - ← `gwVoice` Voice call endpoints — voice_calls rows [SQL]
  - ← `wkRuntime` Job runtime — claim_next, heartbeat, complete and fail on jobs; LISTEN agnes_jobs wakeup [SQL]
  - ← `wkProductJobs` Agent, support, voice and wallet jobs — agent_job_protocol, agent_runs, wallet and voice call rows [SQL]
  - ← `wkDeliveries` Outbound deliveries — Delivery outbox, watch channels and agent webhooks [SQL]
  - ← `wkKeboola` Keboola connector — table_registry, source_connections and connection secrets; sync_state [SQL]
  - ← `wkBigQuery` BigQuery connector — bq_metadata_cache and table_registry [SQL]
  - ← `wkDatabricks` Databricks connector — table_registry and source_connections [SQL]
  - ← `wkSnowflake` Snowflake connector — Connection secrets and table_registry [SQL]
  - ← `wkOrchestrator` SyncOrchestrator — sync_state, view ownership and the rebuild advisory lease [SQL]
  - ← `wkExtractContract` Extract contract and remote-attach gate — source_connections, connection secrets and remote table_registry rows [SQL]
  - ← `wkProfiler` Data profiler — Metric-to-table map and table profiles [SQL]
  - ← `wkCrawler` SharePoint crawler — corpus_files, extraction_runs, connection state, mirrored groups and grants [SQL]
  - ← `wkAnonymize` Anonymization — Reads or provisions the anonymization/hmac_key vault row [SQL]
  - ← `wkFacts` Fact extraction — Graph facts, the LLM response cache and per-connection facts state [SQL]
  - ← `wkMemoryCapture` Corporate memory capture — knowledge_items, memory_signals and detection runs [SQL]
  - ← `wkSessionAnalysis` Session facet analysis — Chat sessions and messages, facets, topics and export watermarks [SQL]
  - ← `wkKnowledgePackaging` Knowledge packaging and digests — Corpus chunks and files, knowledge_digests and source_connections [SQL]
  - ← `wkMarketplaceSync` Marketplace sync — marketplace_registry rows and sync state [SQL]
  - ← `wkArtifactsJobs` Artifacts maintenance jobs — Blob-deletion outbox, reserved versions, counters and usage records [SQL]
  - ← `cliAdminData` Admin commands for data, access and the instance — Break-glass grants, metric import and database repair on the server host [SQL]

### Extracts tree — `extracts`

*Container · Filesystem*

/data/extracts/<source>/extract.duckdb plus data/*.parquet: the distribution artifact and the rollback truth for both analytics backends. Written by the worker's connectors and by a few api requests (Jira webhook, collections ingest, data-app tables).

- Used by:
  - ← `api` role: api — Serves parquet; writes Jira, collection and data-app table extracts [File]
  - ← `worker` role: worker — Connectors write the extract.duckdb contract [File]
  - ← `apiDuckdbSessions` DuckDB and DuckLake sessions — Attaches each extract.duckdb read-only on the legacy read path [DuckDB]
  - ← `apiManifest` Distribution and sync API — Streams parquet downloads [File]
  - ← `apiJiraConnector` Jira connector — Monthly issue parquet and extract.duckdb [File]
  - ← `apiCollectionsIngest` Collections ingestion — collection parquet and extract.duckdb [File]
  - ← `apiMcpConnector` Universal MCP connector — Materialized tool results as extract.duckdb and parquet [File]
  - ← `apiDataAppTables` Data app tables write-back — Parquet parts and the extract.duckdb view [File]
  - ← `wkKeboola` Keboola connector — extract.duckdb (_meta and views) and data/*.parquet via atomic publish [File]
  - ← `wkBigQuery` BigQuery connector — extract.duckdb with remote views [File]
  - ← `wkDatabricks` Databricks connector — data/*.parquet and extract.duckdb remote views [File]
  - ← `wkSnowflake` Snowflake connector — data/*.parquet and extract.duckdb views [File]
  - ← `wkOrchestrator` SyncOrchestrator — Scans and attaches every extract.duckdb read-only; hashes parquet parts [DuckDB]
  - ← `wkExtractContract` Extract contract and remote-attach gate — Publishes parquet atomically; removes orphaned _remote_attach rows [File]
  - ← `wkProfiler` Data profiler — read_parquet over data/*.parquet [DuckDB]
  - ← `wkMirror` Object store and distribution mirror — Reads the parquet the manifest already serves [File]

### Analytics plane — `analytics`

*Container · DuckDB | DuckLake*

legacy: a file rebuilt and swapped in atomically; ducklake: catalog in Postgres, per-source copy-ingest, readers hold one attach and get MVCC snapshots.

- Used by:
  - ← `api` role: api — Answers read-only queries; some requests rebuild one source [DuckDB]
  - ← `worker` role: worker — Rebuilds master views under the rebuild mutex [DuckDB]
  - ← `apiAppFactory` App factory and process roles — Warms the DuckLake reader on api and gateway roles [DuckDB]
  - ← `apiDuckdbSessions` DuckDB and DuckLake sessions — Read-only analytics session; DuckLake reader and writer [DuckDB / DuckLake]
  - ← `apiQuery` Query API — Runs the guarded statement on the master views [DuckDB]
  - ← `apiPolicies` Table access policies — Describes policy-wrapped relations [DuckDB]
  - ← `apiCatalog` Catalog and table metadata API — Sample and schema over local views [DuckDB]
  - ← `apiCollectionsApi` Collections and fact graph API — Purges and rebuilds derived tables when the process holds the worker role [DuckDB]
  - ← `apiMcp` MCP server — Constrained SELECT for /api/mcp/query-table [DuckDB]
  - ← `apiInstanceAdmin` Instance admin and operations — Rebuilds in-process when this process also holds the worker role [DuckDB]
  - ← `wkOrchestrator` SyncOrchestrator — Rebuilds master views, or copy-ingests into DuckLake [DuckDB / DuckLake]

### Instance data disk — `stateDisk`

*Container · Filesystem*

DATA_DIR outside the extracts tree: the instance.yaml overlay and .env overlay, chat workspaces, uploaded sessions and CLAUDE.local.md, marketplace clones, Store entities, collection files, packaged knowledge and data-app repositories.

- Used by:
  - ← `api` role: api — Config overlay, uploads, clones and collection files [File]
  - ← `gateway` role: gateway — Per-user and per-session workspaces [File]
  - ← `worker` role: worker — Marketplace clones, packaged knowledge, collected sessions [File]
  - ← `apiConfig` Runtime configuration, switches and secrets — Reads instance.yaml and its overlay; writes the .env overlay [File]
  - ← `apiManifest` Distribution and sync API — Uploaded session transcripts and CLAUDE.local.md [File]
  - ← `apiJiraConnector` Jira connector — Raw issue JSON and attachments [File]
  - ← `apiCollectionsApi` Collections and fact graph API — Uploaded collection files [File]
  - ← `apiCollectionsIngest` Collections ingestion — Content-addressed corpus files [File]
  - ← `apiStackApi` Stack and library API — Content-addressed cover images [File]
  - ← `apiMarketplaceApi` Marketplace and Store API — Store entities [File]
  - ← `apiMarketplaceServer` Aggregated marketplace server — Marketplace clones and the bare-repo cache [File]
  - ← `apiDataApps` Hosted data apps — Bare git repositories of internal-mode apps [git]
  - ← `apiInstanceAdmin` Instance admin and operations — Server-config overlay and upgrade-freeze marker [File]
  - ← `apiOnboarding` Onboarding and self-service API — Initial workspace settings in the overlay [File]
  - ← `apiSessionTelemetry` Session telemetry and search — Searches and purges session transcripts [File]
  - ← `apiSessionPipeline` Session pipeline — Parses session transcripts [File]
  - ← `apiIssues` Issue reports and support mirror — Attachments and screenshots [File]
  - ← `gwProvider` Sandbox providers — Bind-mounts the user's workspace into the docker sandbox [File]
  - ← `gwWorkspace` Workspace and profile staging — Per-user workspace and session directories [File]
  - ← `wkCrawler` SharePoint crawler — Per-connection state files on the frozen DuckDB backend [File]
  - ← `wkMemoryCapture` Corporate memory capture — Uploaded CLAUDE.local.md files and refresh hashes [File]
  - ← `wkSessionCollector` Session collector — Copies home-directory transcripts into /data/user_sessions [File]
  - ← `wkKnowledgePackaging` Knowledge packaging and digests — Packaged knowledge files under DATA_DIR/knowledge [File]
  - ← `wkMarketplaceSync` Marketplace sync — Marketplace clones [File]

## Analyst workstation — `workstation`

The analyst's own machine, converged by agent-client hooks rather than managed: SessionStart runs agnes update, SessionEnd runs agnes push.

- Uses:
  - → `agnes` Agnes — Pulls the RBAC-filtered manifest and parquet; pushes sessions, CLAUDE.local.md and telemetry
- Used by:
  - ← `analyst` Data analyst — Works here

### agnes CLI — `cli`

*Container · Python*

pull, query, snapshot, push, stack, agent, chat, admin and the stdio MCP server. scope=auto runs locally or on the server and says which on stderr.

- Uses:
  - → `caddy` Caddy — Manifest, downloads, queries, push [HTTPS + bearer PAT]
  - → `objectStore` Object store — Prefers the signed URL, falls back to the app route [HTTPS]
  - → `localAnalytics` Local analytics — Rebuilds views over pulled parquet [DuckDB]
- Used by:
  - ← `analyst` Data analyst — Runs pull, query, snapshot and chat
  - ← `claudeCode` Claude Code workspace — Skills and hooks shell out to it
  - ← `codex` Codex workspace — Hooks shell out to it

#### Core

##### CLI core and HTTP client — `cliCore`

*Component · Python, Typer*

The Typer entry point that registers every command group, resolves the active profile (~/.config/agnes/<profile>) and owns the one HTTP client. It sends the PAT only as Authorization: Bearer, retries 502/503/504 only on idempotent methods and never follows redirects, because httpx would drop the header on a cross-origin hop.

- Code: `cli/__init__.py` `cli/main.py` `cli/client.py` `cli/v2_client.py` `cli/api_paths.py` `cli/config.py` `cli/profile.py` `cli/auth_errors.py` `cli/error_render.py` `cli/deprecation.py` `cli/server_moved.py` `cli/maintenance.py` `cli/commands/__init__.py` `cli/commands/config.py` `cli/commands/profile.py` `cli/lib/__init__.py` `cli/lib/server_features.py`
- Uses:
  - → `caddy` Caddy — Every server call: JSON REST with a bearer PAT [HTTPS]

##### Sign-in and tokens — `cliAuth`

*Component · Python*

Browser loopback sign-in with a state-bound callback on 127.0.0.1, PAT listing and revocation, and identity commands. The loopback verifies its own state, so a forged callback cannot inject a foreign code.

- Code: `cli/commands/auth.py` `cli/commands/tokens.py` `cli/lib/loopback.py` `cli/token_status.py`
- Uses:
  - → `apiOnboarding` Onboarding and self-service API — Loopback login: /cli/auth/start and /cli/auth/exchange; /api/me [HTTPS]
  - → `apiIdentityApi` Users, groups and tokens API — Personal access tokens under /auth/tokens [HTTPS]

##### CLI and server shared contracts — `cliSharedContracts`

*Component · Python*

Vocabulary the CLI and the server both import so neither side drifts: the supported AI clients and their capabilities, the launcher word, the 401 detail literals the CLI matches, and transcript-part size caps.

- Code: `src/clients.py` `src/launcher_word.py` `src/auth_error_literals.py` `src/transcript_parts.py`
- Used by:
  - ← `apiPatResolver` Caller resolution — Raises the 401 literals the CLI matches [in-process]
  - ← `apiWeb` Web pages — Client capability table [in-process]

#### Data

##### Pull and distribution sync — `cliPull`

*Component · Python, DuckDB*

agnes pull: reads the RBAC-filtered manifest, downloads only parquet whose md5 changed (signed URL first, the app route as fallback), rebuilds local DuckDB views and syncs the server-managed km_* and ka_* rule files. A dry run writes nothing, and the km_* namespace belongs to the server.

- Code: `cli/commands/pull.py` `cli/lib/pull.py` `cli/lib/pull_sync.py` `cli/commands/watch.py`
- Uses:
  - → `apiManifest` Distribution and sync API — GET /api/sync/manifest and /api/data/{table}; pull confirmation [HTTPS]
  - → `apiKnowledgeApi` Corporate memory and knowledge API — Memory bundle, knowledge digests and knowledge packages [HTTPS]
  - → `apiSemanticApi` Semantic layer API — Semantic-model bundle [HTTPS]
  - → `objectStore` Object store — Downloads a table from its signed URL, md5-verified [HTTPS]
  - → `localAnalytics` Local analytics — Stores parquet and rebuilds local views [DuckDB]
  - → `claudeCode` Claude Code workspace — Writes .claude/rules/km_*.md and ka_*.md [File]
- Used by:
  - ← `cliConverge` Init, update and hooks — Runs the data pull step [in-process]

##### Query, catalog and snapshots — `cliQuery`

*Component · Python, DuckDB*

agnes query, catalog, schema, describe, sample, explore, search and snapshot. scope=auto runs read-only on the local DuckDB and falls back to the server with a [scope] note; snapshots materialize filtered remote subsets locally; local runs stay read-only and are spooled as audit events for push. Also searches pulled knowledge packages with the server's retrieval code.

- Code: `cli/commands/query.py` `cli/commands/snapshot.py` `cli/lib/snapshot.py` `cli/snapshot_meta.py` `cli/lib/query_scope.py` `cli/query_hints.py` `cli/commands/catalog.py` `cli/commands/schema.py` `cli/commands/describe.py` `cli/commands/sample.py` `cli/commands/explore.py` `cli/commands/search.py` `cli/commands/disk_info.py` `cli/lib/audit_spool.py` `src/search/local.py`
- Uses:
  - → `apiQuery` Query API — Server-side execution: POST /api/query [HTTPS]
  - → `apiCatalog` Catalog and table metadata API — /api/v2/scan for snapshots; schema, sample, catalog, profiles and metrics [HTTPS]
  - → `apiKnowledgeApi` Corporate memory and knowledge API — /api/knowledge/search [HTTPS]
  - → `localAnalytics` Local analytics — Read-only SELECT and local snapshots; pulled knowledge files [DuckDB]
  - → `apiKnowledgeSearch` Knowledge search — Reuses the server's retrieval scoring [in-process]
  - → `cliPush` Session and content upload — Spools local query runs as audit events [File]

##### Knowledge, semantics and sources commands — `cliKnowledge`

*Component · Python*

Commands over semantic models, the glossary, collections, the fact graph, in-app documentation, connector attachments and the user's own data-source credentials, plus the bundled CLI skills. Thin REST clients that percent-encode every caller-supplied path id.

- Code: `cli/commands/semantic_model.py` `cli/commands/glossary.py` `cli/commands/collections.py` `cli/commands/graph.py` `cli/commands/docs.py` `cli/commands/attachment.py` `cli/commands/skills.py` `cli/commands/connectors.py` `cli/commands/sources.py` `cli/skills/**`
- Uses:
  - → `apiSemanticApi` Semantic layer API — Semantic models and feedback [HTTPS]
  - → `apiCatalog` Catalog and table metadata API — Glossary [HTTPS]
  - → `apiCollectionsApi` Collections and fact graph API — Collections and the fact graph [HTTPS]
  - → `apiOnboarding` Onboarding and self-service API — Documentation and the connector manifest [HTTPS]
  - → `apiManifest` Distribution and sync API — Connector attachments [HTTPS]
  - → `apiSourceConnections` Source connections — Per-user data-source credentials [HTTPS]

#### Workspace convergence

##### Init, update and hooks — `cliConverge`

*Component · Python*

agnes init, onboard, update, update-workspace and self-upgrade plus the client hook entry points: bootstrap an analyst workspace and re-converge it on every SessionStart (CLI upgrade, workspace template, hooks, status line, slash commands, marketplace, pull) under a single-instance lock. Every step is best-effort, hooks run detached and end with '; true', and third-party hooks are left untouched.

- Code: `cli/commands/init.py` `cli/commands/onboard.py` `cli/commands/onboarded.py` `cli/commands/update.py` `cli/commands/update_workspace.py` `cli/commands/hook.py` `cli/commands/statusline.py` `cli/commands/self_upgrade.py` `cli/commands/_win_deferred_update.py` `cli/lib/hooks.py` `cli/lib/commands.py` `cli/lib/initial_workspace.py` `cli/lib/workspace_manifest.py` `cli/lib/workspace_resolve.py` `cli/lib/override.py` `cli/lib/shortcut.py` `cli/update_check.py` `cli/upgrade_status.py` `cli/win_app_control.py` `cli/templates/**`
- Uses:
  - → `apiOnboarding` Onboarding and self-service API — Server-rendered CLAUDE.md, the initial workspace template, connector params, the CLI wheel [HTTPS]
  - → `claudeCode` Claude Code workspace — Workspace hooks, status line, slash commands and the CLAUDE.md profile block [File]
  - → `codex` Codex workspace — Re-converges the Codex workspace configuration [File]
  - → `cliPull` Pull and distribution sync — Runs the data pull step [in-process]
  - → `cliStack` Stack, library and marketplace commands — Runs the marketplace step [in-process]

##### Session and content upload — `cliPush`

*Component · Python*

Uploads new or grown Claude Code and Codex session transcripts (JWT-shaped tokens redacted), CLAUDE.local.md and spooled local audit events. Honours the private-session list and the workspace content-export policy, where false makes push a no-op for content.

- Code: `cli/commands/push.py` `cli/commands/mark_private.py` `cli/lib/content_export.py` `cli/lib/session_paths.py` `cli/lib/session_retract.py` `cli/lib/session_health.py` `cli/lib/transcript_redact.py` `cli/lib/upload_log.py` `cli/lib/push_lock.py` `cli/lib/private_list.py`
- Uses:
  - → `claudeCode` Claude Code workspace — Reads session transcripts and CLAUDE.local.md [File]
  - → `codex` Codex workspace — Reads Codex rollout files [File]
  - → `apiManifest` Distribution and sync API — POST /api/upload/sessions, local-md and audit-events [HTTPS]
- Used by:
  - ← `cliQuery` Query, catalog and snapshots — Spools local query runs as audit events [File]

##### User scope and agent-client adapters — `cliClients`

*Component · Python*

agnes global and agnes telemetry plus the client adapters for Claude Code and Codex: user-scope rails, hooks, MCP entries, plugins and OTLP export settings per client. On anything unexpected it warns and leaves the user's file untouched; Claude-owned JSON is written only through the claude CLI.

- Code: `cli/commands/global_scope.py` `cli/lib/user_scope.py` `cli/clients/**` `cli/commands/telemetry.py` `cli/lib/telemetry_setup.py` `cli/lib/telemetry_token.py`
- Uses:
  - → `claudeCode` Claude Code workspace — User-scope rails, hook, MCP entry and OTLP environment [File + claude CLI]
  - → `codex` Codex workspace — config.toml with the MCP entry and OTLP exporter; hooks plugin [File + codex CLI]
  - → `apiIdentityApi` Users, groups and tokens API — Mints the telemetry token [HTTPS]
  - → `apiUsage` Usage and sessions admin API — Probes the OTLP ingest endpoint [HTTPS]

##### Stdio MCP server — `cliMcp`

*Component · Python, MCP*

The stdio MCP server: foundation tools (catalog, query, describe, collections, issues, data apps) plus RBAC-filtered passthrough tools registered at start. Runs per session inside the chat sandbox and, through agnes global, in Claude Code; its read-only tool set is mirrored in the sandbox runner, so a tool's readOnly annotation must not change silently.

- Code: `cli/mcp/**` `cli/commands/mcp.py`
- Uses:
  - → `apiCatalog` Catalog and table metadata API — Catalog, schema and sample tools [HTTPS]
  - → `apiQuery` Query API — Query tool [HTTPS]
  - → `apiCollectionsApi` Collections and fact graph API — Collections tools [HTTPS]
  - → `apiIssues` Issue reports and support mirror — Issue tools [HTTPS]
  - → `apiDataApps` Hosted data apps — Data app tools [HTTPS]
  - → `apiMcpSources` MCP sources — Passthrough tools and the caller's own source credentials [HTTPS]
  - → `localAnalytics` Local analytics — Local-scope queries [DuckDB]
- Used by:
  - ← `sandbox` Chat sandbox — Runs the agnes stdio MCP server per session [stdio]

#### Content

##### Stack, library and marketplace commands — `cliStack`

*Component · Python*

agnes stack, library, marketplace, my-stack, store and refresh-marketplace: browse and subscribe the user's stack and keep a per-profile git clone of the RBAC-filtered marketplace registered in Claude Code. The PAT reaches git only through a host-scoped credential helper, never argv.

- Code: `cli/commands/stack.py` `cli/commands/library.py` `cli/commands/marketplace.py` `cli/commands/my_stack.py` `cli/commands/store.py` `cli/commands/refresh_marketplace.py` `cli/lib/marketplace.py` `cli/lib/automode.py`
- Uses:
  - → `apiStackApi` Stack and library API — /api/stack, /api/library and /api/my-stack [HTTPS]
  - → `apiMarketplaceApi` Marketplace and Store API — /api/marketplace and /api/store [HTTPS]
  - → `apiMarketplaceServer` Aggregated marketplace server — Clone and fetch of the per-user marketplace [git smart HTTP]
  - → `claudeCode` Claude Code workspace — Registers the marketplace and installs plugins [claude CLI]
- Used by:
  - ← `cliConverge` Init, update and hooks — Runs the marketplace step [in-process]

##### Agents, chat and wallet commands — `cliAgents`

*Component · Python*

agnes agent (profiles, execution profile, triggers, memories, runs, schedules), agnes chat (interactive and --jsonl) and agnes wallet. A pure /api/v1 caller with no privileged back channel.

- Code: `cli/commands/agent.py` `cli/commands/agent_profile.py` `cli/commands/agent_trigger.py` `cli/commands/chat.py` `cli/commands/chat_jsonl.py` `cli/commands/wallet.py` `cli/tool_preflight_text.py`
- Uses:
  - → `apiAgentsApi` Agent profiles API — Agent profiles, triggers, memories and schedules [HTTPS]
  - → `gwAgentSessions` Agent sessions API — Responses and multi-turn sessions streamed as AG-UI SSE [HTTPS]
  - → `gwChatApi` Chat API — Chat uploads and sessions [HTTPS]
  - → `apiWalletApi` Agent wallet API — Wallet allowances, mandates, merchants and purchases [HTTPS]

##### Publishing commands — `cliPublish`

*Component · Python*

agnes artifact (versions, access requests, decisions, watches), design-system, content-system and agnes app for hosted data apps. REST clients only; authorization stays on the server.

- Code: `cli/commands/artifact*.py` `cli/commands/design_system.py` `cli/commands/content_system.py` `cli/commands/data_apps.py`
- Uses:
  - → `apiArtifacts` Artifacts API — Artifacts, design systems and content systems [HTTPS]
  - → `apiStackApi` Stack and library API — Sharing [HTTPS]
  - → `apiDataApps` Hosted data apps — Hosted data apps [HTTPS]

#### Admin

##### Admin commands for data, access and the instance — `cliAdminData`

*Component · Python*

agnes admin for the registry, metadata, grants and groups, source connections, data packages, metrics, the semantic layer, SharePoint, Jira, support and voice secrets, SSO, service accounts, server config, MCP sources, jobs, processes, doctor and first-run setup. A few break-glass commands run on the server host straight against app state, through the repository factory.

- Code: `cli/commands/admin.py` `cli/commands/admin_connection.py` `cli/commands/admin_data_package.py` `cli/commands/admin_metrics.py` `cli/commands/admin_semantic.py` `cli/commands/admin_sharepoint.py` `cli/commands/admin_jira.py` `cli/commands/admin_group_source.py` `cli/commands/admin_sso.py` `cli/commands/admin_service_account.py` `cli/commands/admin_config.py` `cli/commands/admin_autodoc.py` `cli/commands/db.py` `cli/commands/admin_jobs.py` `cli/commands/admin_process.py` `cli/commands/admin_doctor.py` `cli/commands/admin_mcp.py` `cli/commands/admin_support.py` `cli/commands/admin_voice.py` `cli/commands/setup.py`
- Uses:
  - → `apiInstanceAdmin` Instance admin and operations — /api/admin registry, config, jobs, processes and doctor [HTTPS]
  - → `apiIdentityApi` Users, groups and tokens API — Groups, grants, users, SSO and service accounts [HTTPS]
  - → `apiSourceConnections` Source connections — Source connections [HTTPS]
  - → `apiVaultSecrets` Vault secret endpoints — Write-only secrets [HTTPS]
  - → `apiManifest` Distribution and sync API — Sync trigger [HTTPS]
  - → `wkLlmClient` LLM extraction client — agnes admin autodoc generates table descriptions [in-process]
  - → `appState` App state — Break-glass grants, metric import and database repair on the server host [SQL]

##### Admin commands for content and observability — `cliAdminContent`

*Component · Python*

agnes admin for activity, analytics, artifacts, telemetry ask, conversations, knowledge digests and packaging, the fact graph, issues, marketplaces, memory domains and corporate memory, news, sessions, contributed skills, store moderation, usage and wallet. REST clients only.

- Code: `cli/commands/admin_activity.py` `cli/commands/admin_analytics.py` `cli/commands/admin_artifacts.py` `cli/commands/admin_ask.py` `cli/commands/admin_conversations.py` `cli/commands/admin_digest.py` `cli/commands/admin_graph.py` `cli/commands/admin_issue.py` `cli/commands/admin_knowledge_packaging.py` `cli/commands/admin_marketplace.py` `cli/commands/admin_memory_domain.py` `cli/commands/admin_news.py` `cli/commands/admin_sessions.py` `cli/commands/admin_skills.py` `cli/commands/admin_store.py` `cli/commands/admin_ui_preview.py` `cli/commands/admin_usage.py` `cli/commands/admin_wallet.py` `cli/commands/memory_admin.py`
- Uses:
  - → `apiUsage` Usage and sessions admin API — Activity, telemetry, sessions and usage [HTTPS]
  - → `apiKnowledgeApi` Corporate memory and knowledge API — Memory, memory domains and digests [HTTPS]
  - → `apiArtifacts` Artifacts API — Artifacts administration [HTTPS]
  - → `apiMarketplaceApi` Marketplace and Store API — Marketplaces, store and contributed skills [HTTPS]
  - → `apiCollectionsApi` Collections and fact graph API — Fact graph [HTTPS]
  - → `apiIssues` Issue reports and support mirror — Issue reports [HTTPS]

##### Status, diagnostics and issues — `cliSupport`

*Component · Python*

agnes status, diagnose, doctor, issue, notifications and changelog: workspace health (initialized, data fresh, hooks active, sessions reaching the server), a redacted support bundle, and filing or following issue reports. status and diagnose share one definition of a locally present table.

- Code: `cli/commands/diagnose.py` `cli/commands/doctor.py` `cli/commands/issue.py` `cli/commands/status.py` `cli/commands/notifications.py` `cli/commands/changelog.py` `cli/issue_render.py` `cli/issue_status_filter.py` `cli/lib/local_tables.py` `cli/lib/jira_partition_check.py`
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
  - ← `claudeCode` Claude Code workspace — Queries what was pulled [DuckDB]
  - ← `cliPull` Pull and distribution sync — Stores parquet and rebuilds local views [DuckDB]
  - ← `cliQuery` Query, catalog and snapshots — Read-only SELECT and local snapshots; pulled knowledge files [DuckDB]
  - ← `cliMcp` Stdio MCP server — Local-scope queries [DuckDB]
  - ← `cliSupport` Status, diagnostics and issues — Counts locally present tables [DuckDB]

### Claude Code workspace — `claudeCode`

*Container · Claude Code*

The stack materialized: skills, data, memory rules and CLAUDE.md, converged by hooks the CLI writes.

- Uses:
  - → `cli` agnes CLI — Skills and hooks shell out to it
  - → `localAnalytics` Local analytics — Queries what was pulled [DuckDB]
  - → `caddy` Caddy — OTLP session telemetry [HTTPS]
  - → `apiUsage` Usage and sessions admin API — OTLP logs and traces with a telemetry token [HTTPS]
- Used by:
  - ← `analyst` Data analyst — Works here
  - ← `cliPull` Pull and distribution sync — Writes .claude/rules/km_*.md and ka_*.md [File]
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

## External systems

- **Amazon Web Services** — `aws`: S3-compatible object storage for the distribution mirror and artifacts. Linked to: `agnes`.
- **Microsoft Azure** — `azure`: Can host an instance; Entra ID and Microsoft Graph. Linked to: `agnes`.
- **Google Cloud** — `gcp`: Hosts the fleet instances; BigQuery, Vertex AI, Cloud Storage and the metadata server. Linked to: `agnes`, `apiArtifactsBlobStore`, `wkBigQuery`.
- **Keboola** — `keboola`: Storage tables pulled through the DuckDB extension or Storage API exports, the Metastore semantic layer, OAuth sign-in and the Keboola MCP server. Linked to: `agnes`, `apiAuthProviders`, `apiCatalog`, `apiDuckdbSessions`, `apiMcpSources`, `apiPatResolver`, `apiSemanticEngine`, `apiSourceConnections`, `wkKeboola`, `wkOrchestrator`.
- **Google BigQuery** — `bigquery`: Remote views through the DuckDB BigQuery extension, materialized SQL and per-user passthrough reads, under a dry-run scan cap. Linked to: `agnes`, `apiDuckdbSessions`, `apiQuery`, `apiSourceAccess`, `wkBigQuery`, `wkOrchestrator`.
- **Databricks** — `databricks`: SQL warehouse through the Statement Execution API; Unity Catalog metric views. Linked to: `agnes`, `apiDuckdbSessions`, `apiQuery`, `apiSemanticEngine`, `apiSourceConnections`, `wkDatabricks`, `wkOrchestrator`.
- **Snowflake** — `snowflake`: Attached through DuckDB's snowflake extension for remote rows and materialized SQL; semantic views. Linked to: `agnes`, `apiDuckdbSessions`, `apiQuery`, `apiSemanticEngine`, `apiSourceConnections`, `wkOrchestrator`, `wkSnowflake`.
- **Atlassian Jira** — `jira`: HMAC-signed webhooks plus REST fetches, SLA polls and consistency checks. Linked to: `agnes`, `apiJiraConnector`, `apiSourceConnections`.
- **Microsoft SharePoint** — `sharepoint`: Per-drive Graph delta crawl with change notifications; item permissions mirrored into grants. Linked to: `agnes`, `apiCollectionsApi`, `apiSourceConnections`, `wkCrawler`.
- **Microsoft Entra ID** — `entra`: Single-tenant OIDC sign-in, Graph group sync and app-only tokens for SharePoint. Linked to: `agnes`, `apiAuthProviders`, `apiGroupSync`, `wkCrawler`.
- **Google Workspace** — `googleWorkspace`: OIDC sign-in, Admin SDK group sync at sign-in and on a 15-minute staleness check, per-user OAuth for BigQuery passthrough. Linked to: `agnes`, `apiAuthProviders`, `apiGroupSync`, `apiSourceAccess`, `apiSourceConnections`.
- **OIDC identity provider** — `oidcIdp`: Okta or another OIDC provider configured at runtime for sign-in; the Okta Management API for group sync. Linked to: `agnes`, `apiAuthProviders`, `apiGroupSync`, `apiIdentityApi`.
- **Anthropic API** — `anthropic`: Claude models, reached through the broker or by server-side components. Linked to: `agnes`, `apiBroker`, `apiStore`, `gwChatManager`, `gwTurnHandoff`, `wkAnonymize`, `wkConvert`, `wkFacts`, `wkLlmClient`.
- **Google Vertex AI** — `vertex`: Claude models on Vertex with workload identity. Linked to: `agnes`, `apiBroker`, `apiStore`, `gwChatManager`, `gwTurnHandoff`, `wkAnonymize`, `wkConvert`, `wkFacts`, `wkLlmClient`.
- **OpenAI-compatible endpoint** — `openaiCompat`: LiteLLM, OpenRouter, vLLM or a self-hosted detector: any endpoint the LLM client or anonymization reaches by base URL. Linked to: `agnes`, `wkAnonymize`, `wkLlmClient`.
- **LLM dispatcher** — `llmDispatcher`: Optional proxy the broker forwards /v1/messages to instead of Anthropic. Linked to: `agnes`, `apiBroker`.
- **Gemini Live API** — `geminiLive`: Realtime voice model for phone and browser calls. Linked to: `agnes`, `apiVoice`.
- **Object store** — `objectStore`: S3-compatible buckets: the parquet distribution mirror behind 15-minute signed URLs, artifact blobs and harvested chat files. Linked to: `agnes`, `apiArtifactsBlobStore`, `apiArtifactsReader`, `apiManifest`, `cli`, `cliPull`, `gwArtifacts`, `gwChatApi`, `wkMirror`.
- **Marketplace git repositories** — `marketplaceRepos`: Admin-registered Claude Code marketplaces cloned nightly, and the asset hosts their metadata points to. Linked to: `agnes`, `wkMarketplaceSync`.
- **Git hosts** — `gitHosts`: Customer git repositories: semantic-model sources, the initial workspace template and agents' git remotes. Linked to: `agnes`, `apiBroker`, `apiSemanticEngine`, `apiWorkspaceTemplates`.
- **DuckDB extension repository** — `duckdbExtensions`: Community and core extensions installed at startup and named by _remote_attach. Linked to: `agnes`, `apiDuckdbSessions`, `wkOrchestrator`.
- **Upstream MCP servers** — `externalMcpServers`: Admin-registered remote or stdio MCP servers whose tools Agnes materializes or passes through, and paid MCP endpoints. Linked to: `agnes`, `apiMcpConnector`, `apiWalletAccess`.
- **Slack** — `slack`: Events over HTTP or Socket Mode, threaded replies and artifact watch digests. Linked to: `agnes`, `gwSlackBot`, `wkDeliveries`.
- **Telegram** — `telegram`: Bot API: verification codes, notifications and watch digests. Linked to: `agnes`, `telegramBot`, `wkDeliveries`.
- **Twilio** — `twilio`: Phone calls: signed webhooks and media streams in, enrolment calls out. Linked to: `agnes`, `apiVoice`, `gwVoice`.
- **SMTP relay** — `smtpRelay`: Magic links, invites and mention, expiry and grant emails. Linked to: `agnes`, `apiArtifactsSharing`, `apiAuthProviders`, `wkDeliveries`.
- **Webhook receivers** — `webhookReceivers`: Owner-registered agent and artifact webhooks, operator chat webhooks and the conversation-export endpoint. Linked to: `agnes`, `apiArtifactsSharing`, `apiNotify`, `wkDeliveries`, `wkSessionAnalysis`.
- **Support tracker** — `supportTracker`: External issue tracker that receives mirrored problem reports and pushes status changes back. Linked to: `agnes`, `apiIssues`, `apiNotify`.
- **OTLP collector** — `otlpCollector`: Admin-configured endpoint for LLM traces and artifact usage logs. Linked to: `agnes`, `apiArtifacts`, `apiBroker`, `apiLlmObservability`, `apiUsage`, `wkArtifactsJobs`.
- **EVM chain (Base)** — `evmChain`: JSON-RPC node for USDC state and wallet reconciliation. Linked to: `agnes`, `apiWalletPayments`, `wkProductJobs`.
- **x402 merchants and discovery** — `x402Network`: Merchants selling access over x402 payment headers, and the discovery catalog. Linked to: `agnes`, `apiWalletAccess`, `apiWalletPayments`, `wkProductJobs`.
- **E2B** — `e2b`: Remote microVM sandboxes the kai-agent engine can run turns in. Linked to: `agnes`, `kaiAgent`.
- **Client application** — `clientApp`: Calls a named agent profile with a PAT, or fires a signed trigger webhook, and gets a one-shot or streamed answer. Linked to: `agnes`, `apiAgentsApi`, `caddy`, `gwAgentSessions`.
- **MCP client** — `mcpClients`: An MCP-capable tool such as Claude Desktop or Cursor connected to Agnes's MCP server with OAuth 2.1 or a PAT. Linked to: `agnes`, `apiMcp`, `caddy`.
