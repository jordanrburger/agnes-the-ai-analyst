aws = softwareSystem "Amazon Web Services" "S3-compatible object storage for the distribution mirror and artifacts." {
    tags "Vendor" "CloudProvider"
}

azure = softwareSystem "Microsoft Azure" "Can host an instance; Entra ID and Microsoft Graph." {
    tags "Vendor" "CloudProvider"
}

gcp = softwareSystem "Google Cloud" "Hosts the fleet instances; BigQuery, Vertex AI, Cloud Storage and the metadata server." {
    tags "Vendor" "CloudProvider"
}

keboola = softwareSystem "Keboola" "Storage tables pulled through the DuckDB extension or Storage API exports, the Metastore semantic layer, OAuth sign-in and the Keboola MCP server." {
    tags "Vendor" "DataSource"
}

bigquery = softwareSystem "Google BigQuery" "Remote views through the DuckDB BigQuery extension, materialized SQL and per-user passthrough reads, under a dry-run scan cap." {
    tags "Vendor" "DataSource"
}

databricks = softwareSystem "Databricks" "SQL warehouse through the Statement Execution API; Unity Catalog metric views." {
    tags "Vendor" "DataSource"
}

snowflake = softwareSystem "Snowflake" "Attached through DuckDB's snowflake extension for remote rows and materialized SQL; semantic views." {
    tags "Vendor" "DataSource"
}

claudeAnalytics = softwareSystem "Claude Enterprise Analytics API" "Anthropic REST API read with an Analytics API key: per-user token usage and engagement of a Claude Enterprise organization; no prompt content." {
    tags "Vendor" "DataSource"
}

googleDrive = softwareSystem "Google Drive" "Drive v3 REST API for syncing a shared folder under a service account or verifying the file inventory and revisions of an enrolled reader." {
    tags "Vendor" "DataSource"
}

jira = softwareSystem "Atlassian Jira" "HMAC-signed webhooks plus REST fetches, SLA polls and consistency checks." {
    tags "Vendor" "DataSource"
}

sharepoint = softwareSystem "Microsoft SharePoint" "Per-drive Graph delta crawl with change notifications; item permissions mirrored into grants." {
    tags "Vendor" "DataSource"
}

entra = softwareSystem "Microsoft Entra ID" "Single-tenant OIDC sign-in, Graph group sync at sign-in and from the Entra group source, and app-only tokens for SharePoint." {
    tags "Vendor" "Identity"
}

googleWorkspace = softwareSystem "Google Workspace" "OIDC sign-in, Admin SDK group sync at sign-in and on a 15-minute staleness check, per-user OAuth for BigQuery passthrough." {
    tags "Vendor" "Identity"
}

oidcIdp = softwareSystem "OIDC identity provider" "Okta or another OIDC provider configured at runtime for sign-in; the Okta Management API for group sync." {
    tags "Vendor" "Identity"
}

anthropic = softwareSystem "Anthropic API" "Claude models, reached through the broker or by server-side components." {
    tags "Vendor" "AI"
}

vertex = softwareSystem "Google Vertex AI" "Claude models on Vertex with workload identity, and Gemini models for the in-process LLM runtime." {
    tags "Vendor" "AI"
}

geminiApi = softwareSystem "Google Gemini API" "Gemini models the in-process LLM runtime reaches with the AI key." {
    tags "Vendor" "AI"
}

openaiApi = softwareSystem "OpenAI API" "OpenAI models the in-process LLM runtime reaches with the AI key." {
    tags "Vendor" "AI"
}

openaiCompat = softwareSystem "OpenAI-compatible endpoint" "LiteLLM, OpenRouter, vLLM or a self-hosted detector: any endpoint the LLM client or anonymization reaches by base URL." {
    tags "Vendor" "AI"
}

searchModels = softwareSystem "Search model server" "Embedding and re-ranking models, typically vLLM on the instance's own network, that artifact search reaches by the URLs, or the named providers, in the search settings." {
    tags "Vendor" "AI"
}

decisionModel = softwareSystem "Decision model" "A self-hosted model server with Kev's /v1/systemone API, configured per instance (decision_model.url), that answers yes/no questions about a text with a probability: the Brain fast path and session sensitivity can score with it." {
    tags "Vendor" "AI"
}

sensitivityProvider = softwareSystem "Sensitivity provider" "An organization-hosted sensitivity provider: an optional HTTPS service, configured per instance, that rates conversations for session sensitivity in place of the built-in provider." {
    tags "Vendor" "AI"
}

llmDispatcher = softwareSystem "LLM dispatcher" "Deprecated optional proxy the broker forwards /v1/messages to instead of Anthropic (LLM_DISPATCHER_URL); the LLM gateway replaces it." {
    tags "Vendor" "AI"
}

llmGateway = softwareSystem "LLM gateway" "An Anthropic-compatible endpoint the instance's owner runs, such as a LiteLLM proxy, that chat sends its model calls to when chat.llm.provider is gateway." {
    tags "Vendor" "AI"
}

geminiLive = softwareSystem "Gemini Live API" "Realtime voice model for phone and browser calls." {
    tags "Vendor" "AI"
}

objectStore = softwareSystem "Object store" "S3-compatible buckets: the parquet distribution mirror behind 15-minute signed URLs, artifact blobs and harvested chat files." {
    tags "Vendor" "Storage"
}

marketplaceRepos = softwareSystem "Marketplace git repositories" "Admin-registered Claude Code marketplaces cloned nightly, and the asset hosts their metadata points to." {
    tags "Vendor"
}

gitHosts = softwareSystem "Git hosts" "Customer git repositories: semantic-model sources, the initial workspace template and agents' git remotes." {
    tags "Vendor"
}

duckdbExtensions = softwareSystem "DuckDB extension repository" "Community and core extensions installed at startup and named by _remote_attach." {
    tags "Vendor"
}

acmeCa = softwareSystem "Public ACME CA" "The certificate authority Caddy obtains and renews TLS certificates from over ACME, unless the instance loads its own certificate." {
    tags "Vendor"
}

otlpBackend = softwareSystem "OTLP backend" "Any OpenTelemetry backend an operator points the host collector at (Dash0, Grafana Cloud, a self-hosted collector); it receives the VM's metrics and masked logs." {
    tags "Vendor"
}

cdnjs = softwareSystem "cdnjs" "Public CDN the browser loads the CodeMirror editor from on /admin/prompts." {
    tags "Vendor"
}

gravatar = softwareSystem "Gravatar" "secure.gravatar.com: avatar images the browser requests for listed people on the admin People and Adoption pages and in a share request's member list, keyed by a SHA-256 hash of each person's email." {
    tags "Vendor"
}

embedProviders = softwareSystem "Embed providers" "YouTube (www.youtube-nocookie.com), Vimeo (player.vimeo.com), Loom (www.loom.com), Figma (embed.figma.com, www.figma.com) and Google Sheets and Docs (docs.google.com): players and documents the reader's browser frames for links an author marks as embeds, only with the artifact_embeds switch on." {
    tags "Vendor"
}

huggingFaceHub = softwareSystem "Hugging Face Hub" "Model weights for the self-hosted embedder when the configured model is not baked into the image, and Docling's layout models on the -rich image." {
    tags "Vendor" "AI"
}

packageIndex = softwareSystem "Python package index" "PyPI or an internal mirror: uv resolves the agnes CLI's dependencies on install and self-upgrade, and the server fetches the pinned keboola-mcp-server for Keboola MCP tools." {
    tags "Vendor"
}

externalMcpServers = softwareSystem "Upstream MCP servers" "Admin-registered remote or stdio MCP servers whose tools Agnes materializes or passes through, and paid MCP endpoints." {
    tags "Vendor"
}

slack = softwareSystem "Slack" "Events over HTTP or Socket Mode, threaded replies and artifact watch digests." {
    tags "Vendor" "Messaging"
}

msTeams = softwareSystem "Microsoft Teams" "Bot Framework Connector: signed activities from 1:1 chats with the Teams bot, and the bot's replies." {
    tags "Vendor" "Messaging"
}

googleChat = softwareSystem "Google Chat" "Chat API: direct messages from the organization's Agnes Chat app; Admin SDK Directory API: a person's Workspace user by email; OAuth token endpoint for the service account. Outbound only." {
    tags "Vendor" "Messaging"
}

telegram = softwareSystem "Telegram" "Bot API: verification codes, notifications and watch digests." {
    tags "Vendor" "Messaging"
}

twilio = softwareSystem "Twilio" "Phone calls: signed webhooks and media streams in, enrolment calls and workflow phone calls out." {
    tags "Vendor" "Messaging"
}

apns = softwareSystem "Apple Push Notification service" "Delivers push notifications to the Agnes iPhone app: a fixed line and the agent's name, never message content, and silent retracts of answered cards. An APNs auth key of the Apple team that signs the app (one for both environments, or one per environment) serves every instance that pushes to that bundle ID; each instance holds its own copy in its vault with its own push.apns settings." {
    tags "Vendor" "Messaging"
}

smtpRelay = softwareSystem "SMTP relay" "Magic links, invites and mention, expiry and grant emails." {
    tags "Vendor" "Messaging"
}

publicWeb = softwareSystem "Public web sites" "Public https pages a workflow's web.fetch step reads from the domains the workflow binds, without credentials or cookies, the pages a workflow agent step's web_fetch tool reads from the hosts the step lists, and the sites an agent's browser opens in its Computer, signed in with the Computer's own profile." {
    tags "Vendor"
}

replyMailbox = softwareSystem "Reply mailbox" "The instance's technical IMAP mailbox that receives replies to workflow emails; Agnes reads it read-only." {
    tags "Vendor" "Messaging"
}

webhookReceivers = softwareSystem "Webhook receivers" "Owner-registered agent and artifact webhooks, operator chat webhooks and the conversation-export endpoint." {
    tags "Vendor"
}

peerAgnes = softwareSystem "Peer Agnes instance" "Another Agnes instance in an instance mirror: the source a staging instance copies finished sessions and Brain knowledge from, or the target that copies them from this one." {
    tags "Vendor"
}

supportTracker = softwareSystem "Support tracker" "External issue tracker that receives mirrored problem reports and pushes status changes back." {
    tags "Vendor"
}

issueConnector = softwareSystem "Issue Connector" "A program an admin registers that carries issue reports between the instance and a chat or ticketing tool, calling the connector API with its own scoped token." {
    tags "Vendor"
}

otlpCollector = softwareSystem "OTLP collector" "Admin-configured endpoint for LLM traces and artifact usage logs." {
    tags "Vendor"
}

usageReceiver = softwareSystem "Usage receiver" "The operator-configured HTTPS endpoint product events are sent to, such as a Keboola Stream source." {
    tags "Vendor"
}

evmChain = softwareSystem "EVM chain (Base)" "JSON-RPC node for USDC state and wallet reconciliation." {
    tags "Vendor"
}

x402Network = softwareSystem "x402 merchants and discovery" "Merchants selling access over x402 payment headers, and the discovery catalog." {
    tags "Vendor"
}

clientApp = softwareSystem "Client application" "Calls a named agent profile with a PAT, or fires a signed trigger webhook, and gets a one-shot or streamed answer." {
    tags "Vendor"
}

appleAssociatedDomains = softwareSystem "Apple associated domains CDN" "Fetches /.well-known/apple-app-site-association from the artifacts host without credentials, caches it and gives it to iPhones that have the app, so artifact links open in it." {
    tags "Vendor"
}

iphoneApp = softwareSystem "iPhone app" "The native Agnes app for an iPhone: signs in through the browser approval with PKCE, holds its own PAT, chats with the user's agents and registers its APNs device token to receive push notifications. A network-free notification service extension applies each alert's badge count to a SQLite badge store in the App Group container it shares with the app (counts per push binding, no tokens), so the icon badge stays current while the app is closed. Saves artifacts with their Pages on the phone, per server and person, and shows them without a connection in a reader that can send nothing out." {
    tags "Vendor"
}

appleSpeech = softwareSystem "Apple speech services" "Apple's speech services reached from a person's iPhone, never from the Agnes server, when they dictate a message in the iPhone app: on iOS 26 or later the on-device speech model for the chosen language downloads on first use, and only after the person agrees once for that language, when the phone cannot recognise it on the device, the dictated audio goes to Apple's server speech recognition. The app keeps no audio." {
    tags "Vendor"
}

edgeIdentityProxy = softwareSystem "Identity-aware edge proxy" "A proxy such as Cloudflare Access in front of Agnes's MCP endpoint: signs a person in with the company identity provider, forwards each MCP call with a signed identity assertion, and publishes the public keys that verify it." {
    tags "Vendor"
}

mcpClients = softwareSystem "MCP client" "An MCP-capable tool such as Claude Desktop or Cursor connected to Agnes's MCP server with OAuth 2.1 or a PAT." {
    tags "Vendor"
}

confluence = softwareSystem "Atlassian Confluence" "Cloud wiki an admin connects for a knowledge import, with OAuth 2.0 (3LO) or an API token, for one allowed site; Agnes inventories its structure, imports one Space at a time into artifacts and verifies an imported Space." {
    tags "Vendor" "DataSource"
}

confluenceCloud = softwareSystem "Confluence Cloud" "Pages and attachments in configured workspaces." {
    tags "Vendor" "DataSource"
}

domino = softwareSystem "HCL Domino" "Authorized Notes views, document fields and attachments exposed through Domino REST API." {
    tags "Vendor" "DataSource"
}
