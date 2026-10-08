group "Platform" {
    apiAppFactory = component "App factory and process roles" "create_app() and the lifespan build the one FastAPI application every role runs. Every router and middleware is mounted whatever AGNES_ROLE says; the role only gates background work (the worker loop, ChatManager, rebuild on boot). startup_guards refuses a multi-process topology without Postgres, Redis and explicit shared secrets. Also owns the package initializers of src, app/api, connectors and services." "Python, FastAPI" {
        properties {
            "code" "app/__init__.py app/main.py app/roles.py app/startup_guards.py app/process_restart_watch.py app/plugins.py app/version.py app/legacy_cli.py app/serialization.py app/file_response.py app/utils.py app/cursor.py src/process_restart.py src/__init__.py app/api/__init__.py connectors/__init__.py services/__init__.py"
        }
    }
    apiConfig = component "Runtime configuration, switches and secrets" "instance.yaml (the static file plus the admin-writable overlay, re-read when its fingerprint changes), the switch registry, branding and the Fernet system_secrets vault. A new setting or secret is read from here on every call, never from a new environment variable. config/ ships the loader, the annotated example, the workspace prompt templates and the UI-vocabulary schema." "Python" {
        properties {
            "code" "app/instance_config.py app/switches.py app/config_env_refs.py app/branding.py app/brand_assets/*.json app/support_config.py app/connections_seed.py app/connection_identity.py app/secrets.py app/secrets_vault.py app/datasource_secrets.py config/__init__.py config/loader.py config/instance.yaml.example config/.env.template config/claude_md_template.txt config/agnes_workspace_template.txt config/schemas/** config/leak-matrix.example.yaml"
        }
    }
    apiMiddleware = component "HTTP middleware" "The middleware wrapping every route on every role: request id, audit timing and fallback, security headers, the Origin and Sec-Fetch-Site CSRF gate, view-as read-only refusal, admin-gate-closed tokens, the artifacts body cap, gzip, and the data-app subdomain rewrite to /apps/<slug>. Streaming paths stay outside response buffering." "Python, Starlette" {
        properties {
            "code" "app/middleware/*.py app/data_apps_subdomain.py"
        }
    }
    apiTelemetry = component "Metrics, logging and debug panels" "The /metrics Prometheus exposition (HTTP, job queue, coordination and readiness collectors labelled by role and replica), JSON logging with request-to-job correlation, and the dev-only query panels. A collector never raises into a scrape." "Python, Prometheus" {
        properties {
            "code" "app/observability/*.py app/logging_config.py app/job_correlation.py app/debug/**"
        }
    }
    apiEgressSafety = component "Egress allowlists and outbound safety" "Allowlists for every credential-bearing egress (DuckDB extensions, token names, ATTACH hosts through is_attach_host_allowed, LLM base URLs, git hosts, config references), the DNS-pinned SSRF-safe HTTP client, URL and href policies, and secret redaction. A new outbound destination is added here, never bypassed." "Python" {
        properties {
            "code" "src/net/** src/url_safety.py src/redaction.py src/secret_masking.py src/orchestrator_security.py"
        }
    }
    apiAudit = component "Audit log" "log_safe (a never-raising audit write), the closed action CATALOG every audit string must appear in, the declared audit posture of every mutating, read and WebSocket route, request-scoped audit context and retention pruning. New audit writes go through log_safe." "Python" {
        properties {
            "code" "src/audit_*.py"
        }
    }
}

group "Identity and access" {
    apiAuthProviders = component "Sign-in providers" "Google OIDC, Microsoft Entra (single tenant enforced), runtime SSO presets (Entra, Okta, generic OIDC), email magic link, password, Keboola OAuth with multi-project provisioning, the MCP OAuth 2.1 authorization server and outbound connect state. One provisioning path and one login audit row for every provider, behind per-IP rate limits keyed on the trusted client IP." "Python, OIDC" {
        properties {
            "code" "app/auth/__init__.py app/auth/providers/*.py app/auth/router.py app/auth/_common.py app/auth/email_templates.py app/auth/login_audit.py app/auth/provisioning.py app/auth/provider_registry.py app/auth/sso_presets.py app/auth/public_url.py app/auth/rate_limit.py app/auth/client_ip.py app/auth/keboola_provisioning.py app/keboola_identity.py app/auth/oauth_connect_state.py app/auth/source_connect_state.py app/auth/mcp_oauth.py"
        }
    }
    apiGroupSync = component "Identity-provider group sync" "Mirrors identity-provider groups into user_group_members one source at a time: Google through the Admin SDK Directory with keyless domain-wide delegation, at sign-in and on a per-request staleness check at most every 15 minutes per user; Okta through its Management API on that staleness check; Entra through Graph transitiveMemberOf, only in the built-in Microsoft sign-in callback and only when auth.microsoft.group_sync_enabled is set. A source error never clears memberships, and a source never touches groups it did not create." "Python" {
        properties {
            "code" "app/auth/group_sync.py app/auth/microsoft_group_sync.py app/auth/group_resync.py app/auth/group_sources/*.py"
        }
    }
    apiPatResolver = component "Caller resolution" "Turns the caller's credential into an identity: cookie or bearer JWT or PAT by hash lookup, expiry and revocation with a first-use-from-new-IP audit, plus the scheduler secret and X-StorageApi-Token. The result is a user or a restricted SessionPrincipal, AgentPrincipal or DataAppViewerPrincipal, whose authority is rebuilt live on every request and never takes the Admin short-circuit." "Python" {
        properties {
            "code" "app/auth/dependencies.py app/auth/pat_resolver.py app/auth/jwt.py app/auth/token_hash.py app/auth/session_principal.py app/auth/session_binding.py app/auth/data_app_viewer.py app/auth/keboola_header.py app/auth/scheduler_token.py app/auth/system_users.py"
        }
    }
    apiAccess = component "Access gates" "require_admin, require_resource_access and can_access over user_groups and resource_grants with the ResourceType registry, plus admin elevation pause, read-only view-as, the human-witnessed and deny-principal guards and the auth_context classifier every page model takes. Admin short-circuits only for unrestricted humans; chat visibility needs an explicit grant." "Python" {
        properties {
            "code" "app/auth/access.py app/auth/admin_gate.py app/auth/elevation.py app/auth/view_as.py app/auth/human_witnessed.py app/auth_context.py app/resource_types.py app/chat/session_principal_guard.py"
        }
    }
    apiGrants = component "Grant resolution" "Table-grain checks (can_access_table, get_accessible_tables): restricted principals go through can_access_session; an Admin with an all-surface credential sees every table; everyone else sees only tables in a data package in their stack, plus their collections and owned data apps, and a PAT surface other than all fails closed to stack. Also the closed sets of grant scopes and sources, co-session grant intersection without the Admin short-circuit, SharePoint audience classes, and the service-account and identity naming rules." "Python" {
        properties {
            "code" "src/rbac.py src/grant_*.py src/audience_classes.py src/service_accounts.py src/user_identity.py src/entra_identity.py"
        }
    }
    apiIdentityApi = component "Users, groups and tokens API" "Groups, members and resource grants admin, /api/users, personal access tokens, service accounts, external SSO configuration, the Okta group source and the share-request queue. Membership rows carry a source so sign-in group sync cannot clobber admin-added members; SSO and Okta secrets are write-only." "FastAPI" {
        properties {
            "code" "app/api/access.py app/api/users.py app/api/tokens.py app/api/admin_service_accounts.py app/api/admin_sso.py app/api/admin_group_sources.py app/api/share_requests_admin.py app/api/_display_name.py"
        }
    }
}

group "App state" {
    apiRepoFactory = component "Repositories factory" "The _REGISTRY plus one *_repo() function per repository, resolving on every call the DuckDB or Postgres class for the active backend. A Postgres-only key on DuckDB raises RequiresPostgresBackend, answered as a typed 501. Callers reach repositories through these functions; the remaining direct instantiations are frozen by tests/test_backend_split_guard.py, and no new one may be added." "Python" {
        properties {
            "code" "src/repositories/__init__.py src/repository_errors.py src/db_state_machine.py src/db_transient.py"
        }
    }
    apiRepositories = component "App-state repositories" "Every app-state repository, one module per table family: identity and grants, the data catalog and connections, the semantic layer, knowledge and memory, marketplace and store, MCP sources, artifacts, audit and usage, jobs and notifications, chat and agents, collections and the fact graph. New ones are Postgres-only (<name>_pg.py); a method change on a frozen DuckDB and Postgres pair changes both files." "Python, SQLAlchemy, DuckDB" {
        properties {
            "code" "src/repositories/**"
        }
    }
    apiAppStateSchema = component "App-state schema models" "The pooled SQLAlchemy engine with statement timeouts, the Alembic head check and startup upgrade, cross-process advisory leases (rebuild, seed, knowledge, export) and one model module per table cluster on Base.metadata. A new app-state table is a model here plus an Alembic revision, never a src/db.py ladder step." "Python, SQLAlchemy" {
        properties {
            "code" "src/db_pg.py src/models/**"
        }
    }
    apiDuckdbSessions = component "DuckDB and DuckLake sessions" "Every DuckDB session: the frozen system.duckdb ladder, the read-only analytics reader (per-request ATTACH of extract.duckdb files on legacy, one long-lived DuckLake reader otherwise), the DuckLake writer singleton and the startup install of community extensions. The legacy read path re-attaches registered remote catalogs with LOAD only and never installs a community extension; the DuckLake reader installs ducklake and postgres when it opens." "Python, DuckDB" {
        properties {
            "code" "src/db.py src/duckdb_conn.py src/analytics_backend.py src/ducklake_session.py src/remote_extension_prewarm.py"
        }
    }
}

group "Data access and query" {
    apiQuery = component "Query API" "POST /api/query (SELECT and WITH only, per-view RBAC, access-policy substitution, remote-engine dispatch) and the admin-only hybrid query. Its guard helpers are imported by remote query, the SQL gate, artifacts live data and the worker, so a change here changes every SQL entry point; the hybrid route skips grants and policies and stays behind require_admin_all_surface." "FastAPI, DuckDB" {
        properties {
            "code" "app/api/query.py app/api/query_hybrid.py app/api/access_policy_http.py"
        }
    }
    apiSqlGate = component "SQL gate" "Parses submitted SQL with DuckDB's own parser, resolves every relation against a catalog snapshot and refuses file paths, internal extract tables, ungranted catalogs and functions outside the allowlist, failing closed with 503 when it cannot verify. Also quote_ident (the one identifier quoting), identifier validation, per-dialect lexical masking, statement deadlines and length limits; nothing builds SQL by formatting a quoted name itself." "Python" {
        properties {
            "code" "src/sql_gate/** src/query_deadline.py src/query_error_hints.py src/sql_length.py src/sql_ident.py src/sql_safe.py src/sql_masking.py src/identifier_validation.py src/duckdb_sql_lexer.py src/googlesql_lexer.py src/registry_view_name.py"
        }
    }
    apiRemoteEngines = component "Remote engines" "Detects which registered remote rows a statement names per engine (BigQuery and Databricks are registered) and refuses a statement straddling two (remote_cross_engine_unsupported) without executing anything; also the engine behind the hybrid query, which validates BigQuery sub-queries, pre-checks COUNT, fetches Arrow and joins in DuckDB." "Python" {
        properties {
            "code" "src/remote_engines.py src/remote_query.py"
        }
    }
    apiPolicies = component "Table access policies" "Binds a table's one admin-authored SQL policy to the caller's $user_email, $user_id and $user_groups; every server-side read substitutes it for the table, filtering rows and masking columns, transpiled per engine dialect. Includes the save-time validator, the no-SQL builder and the agnes_hmac function." "Python, DuckDB" {
        properties {
            "code" "src/access_policy*.py"
        }
    }
    apiSourceAccess = component "BigQuery enforcement modes" "Per connection and table BigQuery enforcement: service reads with the connection identity; passthrough reads as the asking person under their own delegated Google token, with no materialized or shared copy, no source mixing and no view-as. Dry-runs statements to collect referenced tables and refreshes delegated tokens single-flight." "Python" {
        properties {
            "code" "src/source_access/**"
        }
    }
    apiCatalog = component "Catalog and table metadata API" "/api/catalog profiles, /api/v2 catalog, schema, sample and scan (the snapshot path, Arrow IPC), metrics and column-metadata CRUD, a read-only glossary (written only by the semantic projection), and the scheduled BigQuery metadata refresh. where_validator.py is the single predicate perimeter before BigQuery; the v2 quota is per process, so caps multiply per replica." "FastAPI, Arrow" {
        properties {
            "code" "app/api/catalog.py app/api/metadata.py app/api/metrics.py app/api/glossary.py app/api/v2_catalog.py app/api/v2_schema.py app/api/v2_sample.py app/api/v2_scan.py app/api/v2_arrow.py app/api/v2_cache.py app/api/v2_quota.py app/api/where_validator.py app/api/_metadata_models.py app/api/bq_metadata_refresh.py app/api/cache_warmup.py"
        }
    }
    apiManifest = component "Distribution and sync API" "GET /api/sync/manifest (the caller's tables with sync_state md5 and optional 15-minute signed URLs), parquet download and the /check-access target of Caddy's forward_auth, sync trigger and settings, attachment download and the agnes push upload. The trigger only queues data-refresh; sync.py also holds the _run_sync body the worker executes." "FastAPI" {
        properties {
            "code" "app/api/sync.py app/api/data.py app/api/settings.py app/api/upload.py app/api/attachments.py"
        }
    }
    apiSourceConnections = component "Source connections" "Named multi-project source connections (Keboola, Databricks, Snowflake, SharePoint, MCP) with catalog browse before registering, per-user source OAuth, Keboola project import, the connector manifest, and the Jira webhook, which verifies HMAC-SHA256 before anything else. Also serves Agnes's own telemetry tables through the query plumbing with RBAC applied per request." "FastAPI" {
        properties {
            "code" "app/api/admin_source_connections.py app/api/admin_source_discovery.py app/api/source_credentials.py app/api/keboola_login_projects.py app/api/jira_webhooks.py src/connectors_manifest.py connectors/internal/**"
        }
    }
    apiJiraConnector = component "Jira connector" "Webhook-driven Jira ingestion: fetches the full issue, stores raw JSON and attachments, rewrites only the affected monthly parquet under file locks and queues a deduplicated jira-refresh. Also the SLA poll and consistency check run by admin endpoints. The systemd/ and bin/ files are legacy bare-VM artifacts nothing installs." "Python" {
        properties {
            "code" "connectors/jira/**"
        }
    }
}

group "Semantic layer" {
    apiSemanticApi = component "Semantic layer API" "Admin CRUD over semantic models and sources (Apache Ossie documents) with public export and search, the scheduled semantic-sources refresh, Keboola semantic sync, coverage and mutes, answer feedback, and the auto-draft sweep that spawns headless sessions. Documents are validated before save; the sweep is Postgres-only and a no-op without a local ChatManager." "FastAPI" {
        properties {
            "code" "app/api/semantic_models.py app/api/semantic_sources_refresh.py app/api/semantic_feedback.py app/api/semantic_layer_coverage.py app/api/keboola_semantic_layer_refresh.py app/services/semantic_model_overview.py"
        }
    }
    apiSemanticEngine = component "Semantic layer engine" "Fetches Ossie documents (upload, git, or a connection adapter for the Keboola Metastore, Snowflake semantic views and Databricks metric views), validates them against the pinned schema, stores them whole in semantic_models and projects metric_definitions, glossary_terms and column_metadata with a prune scoped to each source. Adapters only return documents and the importer validates and persists them; the Keboola Metastore login sync is a second writer that validates and stores its composed documents itself before projecting them." "Python" {
        properties {
            "code" "src/semantic/__init__.py src/semantic/adapters/** src/semantic/schema/** src/semantic/transports.py src/semantic/importer.py src/semantic/projection.py src/semantic/dialect.py src/semantic/document_validation.py src/semantic/legacy_migration.py src/semantic/refresh_guard.py src/semantic/keboola_sources.py src/metric_yaml.py src/semantic_context.py src/semantic_validation.py src/semantic_coverage.py src/semantic_autodraft.py src/semantic/coverage.py src/semantic/orphans.py src/semantic/ownership.py src/semantic/scan_scope.py src/semantic/cache_render.py src/data_semantics_scaffold.py connectors/keboola/semantic_layer.py connectors/keboola/semantic_ossie.py connectors/keboola/metastore_client.py connectors/databricks/semantic_ossie.py connectors/snowflake/semantic_ossie.py scripts/ontology/**"
        }
    }
}

group "Knowledge and memory" {
    apiKnowledgeApi = component "Corporate memory and knowledge API" "Corporate memory: knowledge items, voting, governance and contradictions, memory domains, opt-in and PII-scanned memory mining, knowledge digests, unified /api/knowledge/search and the authoring suggestions queue. Renders approved items into .claude/rules/km_*.md for both the laptop pull and the chat sandbox. Search resolves the caller's grants fail-closed before it fans out." "FastAPI" {
        properties {
            "code" "app/api/memory.py app/api/memory_*.py app/api/knowledge_*.py app/api/authoring_suggestions.py src/memory_rules.py src/memory_note_flags.py src/knowledge_directive_scan.py src/next_actions.py"
        }
    }
    apiCollectionsApi = component "Collections and fact graph API" "Collections (upload, ingest, folder reindex), the SharePoint connect wizard and extraction observability, the Graph change-notification receiver, and the fact graph and ontology builder. On a process without the worker role derived-table purge and rebuild are queued, so the api plane does not write analytics." "FastAPI" {
        properties {
            "code" "app/api/collections.py app/api/collection_folder_reindex.py app/api/graph.py app/api/admin_graph.py app/api/ontology.py app/api/admin_sharepoint.py app/api/admin_extraction.py app/api/sharepoint_webhooks.py src/facts/** src/collection_sources.py"
        }
    }
    apiCollectionsIngest = component "Collections ingestion" "ingest_file routes one file: tabular files become parquet published atomically under extracts/collection_<id>/ with an extract.duckdb, a registry row and a rebuild; prose becomes structure-aware chunks; bundles become child files; app/corpus_ingest.py creates a single-file collection from an upload. Blobs are stored content-addressed by sha256; a per-collection lease on the coordination backend serializes tabular ingests, which proceed unserialized when coordination is down." "Python" {
        properties {
            "code" "src/ingest/__init__.py src/ingest/runner.py src/ingest/bundle.py src/ingest/chunking.py src/ingest/tabular.py src/ingest/spreadsheet.py src/ingest/collection_lock.py src/ingest/member_identity.py src/file_storage.py app/corpus_ingest.py"
        }
    }
    apiKnowledgeSearch = component "Knowledge search" "Hybrid retrieval over the caller's granted Collection chunks (lexical overlap plus optional local embeddings), unified fan-out across chunks, knowledge items, table cards, metrics and glossary, and DuckDB full-text index maintenance. RBAC is the caller's job; an empty grant set returns nothing, never everything." "Python, Postgres FTS" {
        properties {
            "code" "src/ingest/retrieval.py src/ingest/embeddings.py src/search/__init__.py src/search/unified.py src/fts.py"
        }
    }
}

group "Agents and MCP" {
    apiAgentsApi = component "Agent profiles API" "/api/v1/agents CRUD, scope grants and agent-PAT issuance, admin actions on others' agents, instructions, per-agent credentials, execution profile, unattended tool approvals, outbound webhooks, schedules, signed inbound triggers, voice settings and the remember tool. Management is owner-scoped and never accepts an agent PAT or a sandbox principal: creating, deleting and rescoping an agent and minting its PAT need an interactive session, while reads and some edits also accept the owner's user PAT. A memory write binds to the calling session, never the path id." "FastAPI" {
        properties {
            "code" "app/api/agents_admin.py app/api/admin_agents.py app/api/agents_builder_shared.py app/api/agent_instructions.py app/api/agent_credentials.py app/api/agent_execution_profile.py app/api/agent_tool_approvals.py app/api/agent_webhooks.py app/api/agent_schedules.py app/api/agent_triggers.py app/api/agent_voice.py app/api/agent_memory.py app/chat/user_memory.py"
        }
    }
    apiBuilders = component "Builder assistants" "One LLM turn per request for the agent, skill, data-package, MCP-source and semantic-model builders on a shared core: conversation in, config patch out. Model output is untrusted and passes each builder's own sanitizer before anything is applied; only the agent builder writes, through update_agent, and the others return the patch to the page." "FastAPI" {
        properties {
            "code" "app/api/builder_core.py app/api/agent_builder.py app/api/entity_builder.py app/api/package_builder.py app/api/mcp_builder.py app/api/semantic_model_builder.py"
        }
    }
    apiBroker = component "Secret broker" "Ticket-gated /api/broker/*: the model proxy with per-agent model pin, monthly and per-run budget and usage metering; in-process replay of agnes API, MCP and data-app calls under the ticket's real identity; git smart HTTP with the agent's credential; and an OTLP relay. Plus /api/kai/* for the kai-agent engine. Credentials are injected server-side and never enter the sandbox; replay adds no privilege." "FastAPI" {
        properties {
            "code" "app/api/broker*.py app/api/kai.py"
        }
    }
    apiAgentAuthority = component "Agent authority and runs" "An agent's effective authority per resource type from its agent_scope rows, each narrowed to its granter's current access unless an admin third party granted it, with data packages expanded live; the agent run vocabulary; the inbound trigger core (signature schemes with replay windows, filters and a sandboxed prompt template); and the agent credential vocabulary. Fail-closed, and only through the repository factory." "Python" {
        properties {
            "code" "src/agent_scope_intersection.py src/agent_tool_preflight.py src/agent_runs.py src/agent_triggers.py src/agent_credentials.py"
        }
    }
    apiMcp = component "MCP server" "Agnes's MCP servers, SSE with a PAT at /api/mcp and Streamable HTTP with OAuth 2.1 at /api/mcp/http, sharing one foundation-tool registry, plus the per-table constrained SELECT. Foundation tools call back into REST over loopback with the caller's own Authorization header, so every RBAC decision is the REST one; the tool set is defined once and parity-tested." "Python, MCP" {
        properties {
            "code" "app/api/mcp_http.py app/api/mcp_streamable.py app/api/mcp/foundation_tools.py app/api/mcp_per_table.py src/mcp_tooling.py"
        }
    }
    apiMcpSources = component "MCP sources" "Registration, introspection and grants of upstream MCP servers, member access, per-user secrets and outbound OAuth connect, the policy engine (grant, mutating, PII-redaction and rate-limit gates), passthrough forwarding and passthrough tools on both MCP servers; also the curated catalog of known servers and per-source reachability. A source URL is held to the MCP source URL policy (link-local, metadata, reserved and cleartext-public addresses refused, private ones allowed) at save time and, unless switched off, before each forward; mutating tools need an allow_mutating grant." "FastAPI, MCP" {
        properties {
            "code" "app/api/admin_mcp.py app/api/admin_mcp_member_access.py app/api/mcp_user_secrets.py app/api/mcp_oauth_connect.py app/api/mcp_passthrough.py app/api/mcp_policy.py app/api/mcp/__init__.py app/api/mcp/tools_generator.py src/mcp_catalog.py src/mcp_catalog_data.json src/mcp_source_*.py src/mcp_tool_shape.py src/keboola_chat_tools.py app/services/mcp_member_access.py"
        }
    }
    apiMcpConnector = component "Universal MCP connector" "Agnes as an MCP client to registered upstream servers over pooled stdio subprocesses, streamable HTTP or SSE, with an outbound OAuth client. Materialize-mode tools write extract.duckdb and parquet; live tools are passed through. Upstream output-schema validation stays off the event loop." "Python, MCP" {
        properties {
            "code" "connectors/mcp/**"
        }
    }
}

group "Artifacts" {
    apiArtifacts = component "Artifacts API" "Main-origin /api/artifacts: publish and versions, sharing, comments, decisions, watches, access requests, administration (usage, transfer, GC trigger, store credentials, usage telemetry), design systems and content systems, and the Reader, Commenter and Editor role model. Postgres-only. Data settings change only through ArtifactsService.set_data_settings, and a version's author is the publishing account." "FastAPI" {
        properties {
            "code" "app/api/artifacts.py app/api/artifacts_models.py app/api/artifact_*.py app/api/artifacts_access_requests.py app/api/artifacts_admin.py app/api/artifacts_gc.py app/api/artifacts_store_credentials_admin.py app/api/artifacts_usage_telemetry_admin.py app/api/design_systems.py app/api/content_system*.py app/artifacts/access.py app/artifacts/links_view.py app/artifacts/reach_summary.py"
        }
    }
    apiArtifactsReader = component "Artifacts reader host" "The artifacts.host side, reached only through ArtifactsHostMiddleware: renders /p/{share_id} under a sandboxed CSP with reader comments, live data and refresh, diffs, exports and design-system assets, plus reader authorization, chrome pages and the reader runtime. Author content may reach no network but its own reader host, and reader authorization never reads the main-origin cookie." "FastAPI" {
        properties {
            "code" "app/api/artifacts_reader.py app/artifacts/__init__.py app/artifacts/data_cors.py app/artifacts/headers.py app/artifacts/host_middleware.py app/artifacts/know_how.py app/artifacts/pages.py app/artifacts/reader_auth.py app/web/static/artifacts/**"
        }
    }
    apiArtifactsService = component "Artifacts service" "ArtifactsService, the single place artifact state changes (publish and build, versions, diff, Markdown export, comment anchors, decisions, links, reader-host secrets, read access for Ask Agnes) for the REST API, the reader host, the CLI and the MCP tools; plus design-system bundle validation. A rule enforced in a router instead of here drifts across those four surfaces." "Python" {
        properties {
            "code" "src/artifacts/**"
        }
    }
    apiArtifactsSharing = component "Artifacts sharing" "Direct-grant diffs, the audience rule that keeps a service-account-backed artifact inside that account's groups, viewer-mode author approval, access requests, mentions and reader watch channels. A grantee notification re-reads the grant first, so a revoke is never announced." "Python" {
        properties {
            "code" "src/artifacts/grants.py src/artifacts/audience.py src/artifacts/viewer_authors.py src/artifacts/access_requests.py src/artifacts/access_request_notify.py src/artifacts/share_notify.py src/artifacts/mentions.py src/artifacts/watches.py"
        }
    }
    apiArtifactsLiveData = component "Artifacts live data" "Runs an artifact version's queries.json through the same catalog query path as POST /api/query: shared mode as the artifact's service account into one fenced stored snapshot, viewer mode as the reader into a per-reader cache re-checked on every serve. An authorization failure drops the previous rows." "Python, DuckDB" {
        properties {
            "code" "src/artifacts/live_data.py src/artifacts/queries.py src/artifacts/query_runner.py"
        }
    }
    apiArtifactsBlobStore = component "Artifacts blob store" "Resolves the mandatory artifacts object store on every call (S3-compatible through the object store seam, native GCS with application default credentials, or local disk) and rebuilds the client when settings change. Never a silent no-op; only S3 can presign." "Python, S3" {
        properties {
            "code" "src/artifacts/store*.py"
        }
    }
    apiContentSystems = component "Content systems" "Versioned writing systems (purpose, method, sections, voice and style rules) shipped as starters or published as Store entities, resolved by ref to a validated, digest-checked payload and rendered into briefs and style checks." "Python" {
        properties {
            "code" "src/content_systems/**"
        }
    }
}

group "Marketplace, store and library" {
    apiStackApi = component "Stack and library API" "/api/stack subscribe and unsubscribe, /api/my-stack, data-package CRUD, recipes, /api/library, owner sharing of Library items and cover-image uploads. Library rows come only from app/library_model.py, so surfaces cannot disagree." "FastAPI" {
        properties {
            "code" "app/api/stack.py app/api/stack_views.py app/api/my_stack.py app/api/data_packages.py app/api/library.py app/api/recipes.py app/api/uploads.py app/api/sharing.py"
        }
    }
    apiLibraryModels = component "Library read models" "One server-side derivation per surface: build_library_model, the stack resolver, Library sharing and grants, package overviews, per-user MCP connections, agent cards and ingredients. Web pages, REST and the CLI call the same model, so a row's access state never differs between surfaces." "Python" {
        properties {
            "code" "app/library_model.py app/agents_model.py app/services/__init__.py app/services/stack_resolver.py app/services/library_grants.py app/services/library_sharing.py app/services/artefact_access.py app/services/package_overview.py app/services/data_packages_overview.py app/services/semantic_object_detail.py app/services/chat_reach.py app/services/agent_ingredients.py app/services/per_user_connections.py app/services/admin_agents_inventory.py app/services/agent_activity.py"
        }
    }
    apiMarketplaceApi = component "Marketplace and Store API" "Marketplace browse over curated git marketplaces and community Store uploads, admin marketplace registration with Sync now, Store ZIP upload with guardrails, lint admin and contributed skills. Uploads are checked before promotion." "FastAPI" {
        properties {
            "code" "app/api/marketplace.py app/api/marketplaces.py app/api/store.py app/api/store_lint_admin.py app/api/v2_marketplace.py app/api/admin_contributed_skills.py"
        }
    }
    apiMarketplaceServer = component "Aggregated marketplace server" "Serves each caller's RBAC-filtered union of registered marketplaces as /marketplace.zip and as a bare git repository at /marketplace.git (smart HTTP, PAT as the password), and resolves the served set: granted curated plugins the caller subscribed to or must carry (feature-gated built-ins only while their switch is on), plus the caller's own Store installs; an agent caller is narrowed to its scope. Content is never served unfiltered." "FastAPI, git" {
        properties {
            "code" "app/marketplace_server/*.py src/marketplace_filter.py src/marketplace_item_index.py src/plugin_components.py src/system_plugin_reconcile.py"
        }
    }
    apiBuiltinMarketplace = component "Built-in marketplace plugins" "The bundled agnes-builtin marketplace (agnes-analyst, agnes-operator, artifact-publisher, agent-wallet, data-app-builder) seeded onto the data volume at boot. Three plugins start as required grants an admin may relax." "Claude Code plugins" {
        properties {
            "code" "src/_builtin_marketplace/**"
        }
    }
    apiStore = component "Store guardrails" "Store naming, categories, version and purge rules, cover image variants and the upload guardrail pipeline: inline manifest, static scan, quality and content checks, then a background LLM security review whose verdict lands in store_submissions, plus an advisory LLM craft review whose findings land in store_lint_findings. A static match blocks the upload inline, but a clean static scan is no proof of safety; the LLM verdict decides." "Python" {
        properties {
            "code" "src/store_guardrails/** src/store_*.py src/images/variants.py src/category_icons.py"
        }
    }
    apiWorkspaceTemplates = component "Workspace templates and prompts" "Analyst-workspace bootstrap: clones, validates and zips the Initial Workspace Template (falling back to the bundled seed) and renders CLAUDE.md, setup and install prompts and their admin overrides. Admin-authored templates render only in a SandboxedEnvironment." "Python, Jinja2" {
        properties {
            "code" "src/initial_workspace.py src/claude_md.py src/welcome_template.py src/prompt_render.py src/chat_icons.py src/_bundled_seed/**"
        }
    }
}

group "Data apps" {
    apiDataApps = component "Hosted data apps" "The hosted data apps control plane (deploy, readiness, app-owned tables, idle reaping), git smart HTTP for app repositories, and the /apps/<slug> ingress that checks RBAC on every request, wakes a sleeping app and bridges HTTP and WebSocket to its container; plus the container spec, which gives an app no route out except its egress proxy. Only apps-runner touches Docker." "FastAPI" {
        properties {
            "code" "app/api/data_apps*.py src/data_apps/__init__.py src/data_apps/spec.py src/data_apps/identity.py src/data_apps/git_repos.py src/data_apps/deploy_check.py src/data_apps/runner_client.py src/data_apps/description.py src/data_apps/external_url.py src/data_apps/packages.py src/data_apps/keboola_adapter.py src/data_apps/linked_projection.py"
        }
    }
    apiDataAppTables = component "Data app tables write-back" "App-owned tables: validates names and column types, writes parquet parts and the extract.duckdb view through atomic publish under a file lock, then rebuilds that source's views from the request process. The only data-apps module that writes parquet." "Python, DuckDB" {
        properties {
            "code" "src/data_apps/tables*.py"
        }
    }
}

group "Admin and observability" {
    apiInstanceAdmin = component "Instance admin and operations" "The /api/admin core (server-config overlay, table registry and access-policy authoring, discovery and test-connection, Store moderation, scheduler-triggered run-* maintenance, generic /api/jobs, admin scripts, backend state, restart and upgrade-freeze markers), /api/health and the /healthz and /readyz probes, plus the read models behind the admin dashboard, usage statistics, the deployment doctor and the support bundle. Without the worker role, analytics writes are queued; admin scripts run in a subprocess that is not a sandbox." "FastAPI" {
        properties {
            "code" "app/api/admin.py app/api/admin_registry_models.py app/api/admin_bigquery_test.py app/api/admin_keboola_test.py app/api/admin_dashboard.py app/api/admin_doctor.py app/api/admin_analytics.py app/api/admin_processes.py app/api/admin_upgrade_freeze.py app/api/config_surface.py app/api/db_state.py app/api/setup_advanced.py app/api/jobs.py app/api/scripts.py app/api/health.py app/api/health_probes.py app/services/admin_dashboard.py app/services/usage_stats.py app/services/activity_summary.py app/services/instance_doctor.py app/services/support_bundle.py app/setup_advanced.md"
        }
    }
    apiVaultSecrets = component "Vault secret endpoints" "Write-only PUT and DELETE plus presence-only GET for datasource credentials, the Slack bot, Jira and voice secrets and the kai-agent engine's E2B key: the paved path for a new secret. A value is never returned and never written to the audit record." "FastAPI" {
        properties {
            "code" "app/api/admin_datasource_secrets.py app/api/admin_slack_secrets.py app/api/admin_jira_secrets.py app/api/admin_voice_secrets.py app/api/admin_kai_e2b_key.py app/kai_e2b_key.py"
        }
    }
    apiOnboarding = component "Onboarding and self-service API" "/api/me* (onboarding and its milestones, stats, phone enrolment), the notification inbox, the Telegram link, browser loopback CLI login, the CLI wheel and install script, the Cowork bundle and setup tokens, headless MCP connect, /llms.txt, the workspace CLAUDE.md, welcome and managed prompts, the initial workspace template, the connector manifest, news (sanitized admin HTML), documentation and what's new. A template clone URL is SSRF-validated before git runs." "FastAPI" {
        properties {
            "code" "app/api/me.py app/api/me_*.py app/api/notifications_inbox.py app/api/telegram.py app/api/ui_previews.py app/api/cli_auth.py app/api/cli_artifacts.py app/api/cowork_bundle.py app/api/mcp_connect.py app/api/llms_txt.py app/api/claude_md.py app/api/welcome.py app/api/prompts.py app/api/initial_workspace.py app/api/connectors.py app/api/news.py app/api/documentation.py app/api/whats_new.py src/sanitize_news.py app/services/journey.py"
        }
    }
    apiUsage = component "Usage and sessions admin API" "Activity timeline and facets, telemetry export, ask (text to SQL) and prune, usage summaries, adoption, session browsing, conversation facet analysis and corpus export, chat administration (readiness, LLM key, session debug and tail), OTLP ingest from analysts' Claude Code and web-chat timing. The activity timeline never includes chat message bodies." "FastAPI" {
        properties {
            "code" "app/api/activity.py app/api/observability.py app/api/admin_usage.py app/api/admin_usage_summary.py app/api/admin_adoption.py app/api/admin_reports.py app/api/admin_telemetry_ingest.py app/api/otlp.py app/api/admin_otlp_headers.py app/api/web_telemetry.py app/api/admin_sessions.py app/api/admin_user_sessions.py app/api/admin_session_analysis.py app/api/conversations_export.py app/api/admin_chat.py"
        }
    }
    apiSessionTelemetry = component "Session telemetry and search" "Ingests Claude Code and Codex OTLP logs and traces from analyst machines into client_sessions and backs the admin sessions browser: listing, bounded transcript search, purge of transcripts and derived rows, the conversation-export record builder and validation of telemetry text-to-SQL." "Python" {
        properties {
            "code" "src/session_telemetry/** src/session_listing.py src/session_search.py src/session_purge.py src/conversation_export.py src/usage_ask.py src/usage_events.py"
        }
    }
    apiSessionPipeline = component "Session pipeline" "A per-processor runner over Claude Code and Codex session transcripts in /data/user_sessions that keeps one state row per processor and file, so a failing processor never blocks another: verification (corporate-memory fact detection behind a trust-boundary prompt), usage and facets. The scheduler triggers it; session upload runs it too." "Python" {
        properties {
            "code" "services/session_pipeline/** services/session_processors/** services/verification_detector/** app/services/memory_curator_profile.py"
        }
    }
    apiLlmObservability = component "LLM observability and cost" "One record per model call fanned out to a structured log line, the Postgres llm_calls ledger and an opt-in OTLP span export, plus the scrubber for relayed sandbox OTLP. Prompt and completion text leave the instance only under the recorded content-export policy. llm_pricing is the price table for chat, broker and ledger costs; voice calls and graph-ingest runs still price tokens with their own tables." "Python" {
        properties {
            "code" "src/observability/** src/llm_pricing.py src/chat_cost.py"
        }
    }
    apiIssues = component "Issue reports and support mirror" "Report-a-problem REST with attachments, mirrored to an external tracker, the inbound /api/support/changes receiver and the support secret endpoints. Postgres-only; the receiver checks the push secret before it resolves any repository and answers 200 only once the batch is durably applied." "FastAPI" {
        properties {
            "code" "app/api/issues.py app/api/support.py app/api/admin_support_secrets.py"
        }
    }
    apiNotify = component "Notifications and operator mirrors" "publish_notification stores an inbox row and publishes on notify:{user}, which the gateway's notifications WebSocket relays; the same component posts sync failures and issue reports to operator webhooks and mirrors reports to the external support tracker. Best-effort: a failed delivery never breaks the action that caused it." "Python" {
        properties {
            "code" "app/notifications.py app/services/admin_queue_notify.py app/services/agent_attention_notify.py app/services/issue_reply_notify.py app/services/issue_notifier.py app/services/issue_file_links.py app/services/sync_notifier.py app/services/support_sender.py"
        }
    }
}

group "Wallet and voice" {
    apiWalletApi = component "Agent wallet API" "/api/v1/wallet: x402 purchases, allowances and mandates, the finance overview, reports and export, purchased access and its tool calls, and notice settings; /api/admin/wallet: the wallet key, RPC URL and service catalog. Postgres-only; every spend is checked against mandate limits and reservations before signing." "FastAPI" {
        properties {
            "code" "app/api/wallet_*.py app/api/admin_wallet_secrets.py"
        }
    }
    apiWalletPayments = component "Agent wallet payments" "x402 purchases by agents inside owner mandates and per-purchase caps: fetches merchant payment requirements, checks purchase intent against the authorized task with an LLM, signs USDC authorizations with the vault operating key, reconciles on chain and notifies owners. Every refusal is a typed reason." "Python, x402" {
        properties {
            "code" "src/wallet/__init__.py src/wallet/attention.py src/wallet/catalog.py src/wallet/chain.py src/wallet/control_audit.py src/wallet/cursor.py src/wallet/discovery.py src/wallet/funding.py src/wallet/intent.py src/wallet/limits.py src/wallet/mandates.py src/wallet/merchants.py src/wallet/networks.py src/wallet/notice_recovery.py src/wallet/notices.py src/wallet/purchase_semantics.py src/wallet/reconcile.py src/wallet/refusals.py src/wallet/service.py src/wallet/settings.py src/wallet/signer.py src/wallet/storable.py src/wallet/units.py src/wallet/x402.py"
        }
    }
    apiWalletAccess = component "Paid access adapters" "Buys and provisions prepaid access credentials through access adapters and executes paid MCP tool calls with them over a public-only, origin-pinned transport that scrubs the credential from logs and results. The access policy re-validates the caller on every call." "Python" {
        properties {
            "code" "src/wallet/access*.py"
        }
    }
    apiVoice = component "Voice calls" "Phone and browser voice sessions with an agent: bridges resampled audio to the Gemini Live API, admits a call against instance, per-agent and per-minute limits and holds a per-call lease on its voice_calls row, verifies Twilio signatures, stores calls and transcripts and reads the Gemini and Twilio secrets from the vault on every call." "Python" {
        properties {
            "code" "src/voice/**"
        }
    }
}

group "Web UI" {
    apiWeb = component "Web pages" "Every server-rendered page (base_ds and base_page templates with page-model helpers), the SPA shell that serves the React pages listed in web/spa-routes.json and keeps the Jinja twin at /_legacy<path>, and the bundled user documentation and what's new. A page resolves its caller before it renders; new pages never extend the legacy base.html, which only the password-flow notice page still uses." "Jinja2, FastAPI" {
        properties {
            "code" "app/web/*.py app/web/templates/** app/documentation.py app/whats_new.py app/markdown_render.py app/user_docs/**"
        }
    }
    apiChatClient = component "Chat browser client" "chat.js and its satellites render the chat page, history, onboarding, citations, session transcripts and voice calls in the browser. One chat WebSocket per open conversation resumes with ?last_seq, so the gateway replays exactly the missing frames. Markdown is rendered only through AgnesMarkdown.render." "JavaScript" {
        properties {
            "code" "app/web/static/js/chat*.js app/web/static/js/voice_*.js app/web/static/js/session_transcript*.js app/web/static/js/suggested_questions.js app/web/static/js/grounded_selection.js app/web/static/css/chat*.css app/web/static/css/suggested_questions.css"
        }
    }
    apiWebAssets = component "Web UI static assets" "Static assets served from /static with no CDN: design-system tokens and components, page scripts (rail, admin console, artifacts pages, library, tour), the one markdown sanitizer (components/markdown_safe.js), MCP source icons and vendored libraries. New styles take colours from --ds-* tokens; some older stylesheets still hard-code hex values and legacy variables." "JavaScript, CSS" {
        properties {
            "code" "app/web/static/**"
        }
    }
}
