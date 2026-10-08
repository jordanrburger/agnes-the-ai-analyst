group "Core" {
    cliCore = component "CLI core and HTTP client" "The Typer entry point that registers every command group, resolves the active profile (~/.config/agnes for the default one, ~/.config/agnes/profiles/<name> for a named one; AGNES_CONFIG_DIR overrides the root) and owns the shared HTTP clients (cli/client.py and the Arrow client cli/v2_client.py). Through them the PAT goes only as Authorization: Bearer, a 502/503/504 maintenance answer is waited out only on idempotent methods, and a redirect is a hard stop; a few call sites (group refresh, telemetry probe, MCP chat upload, setup-token exchange, version probes, signed-URL fetch) open their own httpx client." "Python, Typer" {
        properties {
            "code" "cli/__init__.py cli/main.py cli/client.py cli/v2_client.py cli/api_paths.py cli/config.py cli/profile.py cli/auth_errors.py cli/error_render.py cli/deprecation.py cli/server_moved.py cli/maintenance.py cli/commands/__init__.py cli/commands/config.py cli/commands/profile.py cli/lib/__init__.py cli/lib/server_features.py"
        }
    }
    cliAuth = component "Sign-in and tokens" "Browser loopback sign-in with a state-bound callback on 127.0.0.1, PAT listing and revocation, and identity commands. The loopback verifies its own state, so a forged callback cannot inject a foreign code." "Python" {
        properties {
            "code" "cli/commands/auth.py cli/commands/tokens.py cli/lib/loopback.py cli/token_status.py"
        }
    }
    cliSharedContracts = component "CLI and server shared contracts" "Vocabulary the CLI and the server both import so neither side drifts: the supported AI clients and their capabilities, the launcher word, the 401 detail literals the CLI matches, and transcript-part size caps." "Python" {
        properties {
            "code" "src/clients.py src/launcher_word.py src/auth_error_literals.py src/transcript_parts.py"
        }
    }
}

group "Data" {
    cliPull = component "Pull and distribution sync" "agnes pull: reads the RBAC-filtered manifest, downloads only parquet whose md5 changed (signed URL first, the app route as fallback), rebuilds local DuckDB views and syncs the server-managed km_* and ka_* rule files. A dry run writes nothing, and the km_* namespace belongs to the server." "Python, DuckDB" {
        properties {
            "code" "cli/commands/pull.py cli/lib/pull.py cli/lib/pull_sync.py cli/commands/watch.py"
        }
    }
    cliQuery = component "Query, catalog and snapshots" "agnes query, catalog, schema, describe, sample, explore, search and snapshot. scope=auto runs read-only on the local DuckDB and falls back to the server with a [scope] note; snapshots materialize filtered remote subsets locally; local runs stay read-only and are spooled as audit events for push. Also searches pulled knowledge packages with the server's retrieval code." "Python, DuckDB" {
        properties {
            "code" "cli/commands/query.py cli/commands/snapshot.py cli/lib/snapshot.py cli/snapshot_meta.py cli/lib/query_scope.py cli/query_hints.py cli/commands/catalog.py cli/commands/schema.py cli/commands/describe.py cli/commands/sample.py cli/commands/explore.py cli/commands/search.py cli/commands/disk_info.py cli/lib/audit_spool.py src/search/local.py"
        }
    }
    cliKnowledge = component "Knowledge, semantics and sources commands" "Commands over semantic models, the glossary, collections, the fact graph, in-app documentation, connector attachments and the user's own data-source credentials, plus the bundled CLI skills. Thin REST clients; collection file and job paths and documentation slugs are percent-encoded, other ids are interpolated as typed." "Python" {
        properties {
            "code" "cli/commands/semantic_model.py cli/commands/glossary.py cli/commands/collections.py cli/commands/graph.py cli/commands/docs.py cli/commands/attachment.py cli/commands/skills.py cli/commands/connectors.py cli/commands/sources.py cli/skills/**"
        }
    }
}

group "Workspace convergence" {
    cliConverge = component "Init, update and hooks" "agnes init, onboard, update, update-workspace and self-upgrade plus the client hook entry points: bootstrap an analyst workspace and re-converge it on every SessionStart (CLI upgrade, workspace template, hooks, status line, slash commands, marketplace, pull) under a single-instance lock. Every step is best-effort and every hook ends with '; true'; the update and push hooks run detached, the SessionStart status-line hook runs synchronously to report the previous run's problems, and third-party hooks are left untouched." "Python" {
        properties {
            "code" "cli/commands/init.py cli/commands/onboard.py cli/commands/onboarded.py cli/commands/update.py cli/commands/update_workspace.py cli/commands/hook.py cli/commands/statusline.py cli/commands/self_upgrade.py cli/commands/_win_deferred_update.py cli/lib/hooks.py cli/lib/commands.py cli/lib/initial_workspace.py cli/lib/workspace_manifest.py cli/lib/workspace_resolve.py cli/lib/override.py cli/lib/shortcut.py cli/update_check.py cli/upgrade_status.py cli/win_app_control.py cli/templates/**"
        }
    }
    cliPush = component "Session and content upload" "Uploads new or grown Claude Code and Codex session transcripts (JWT-shaped tokens redacted), CLAUDE.local.md and spooled local audit events. Honours the private-session list and the workspace content-export policy, where false makes push a no-op for content." "Python" {
        properties {
            "code" "cli/commands/push.py cli/commands/mark_private.py cli/lib/content_export.py cli/lib/session_paths.py cli/lib/session_retract.py cli/lib/session_health.py cli/lib/transcript_redact.py cli/lib/upload_log.py cli/lib/push_lock.py cli/lib/private_list.py"
        }
    }
    cliClients = component "User scope and agent-client adapters" "agnes global and agnes telemetry plus the client adapters for Claude Code and Codex: user-scope rails, hooks, MCP entries, plugins and OTLP export settings per client. On anything unexpected it warns and leaves the user's file untouched; Claude-owned JSON is written only through the claude CLI." "Python" {
        properties {
            "code" "cli/commands/global_scope.py cli/lib/user_scope.py cli/clients/** cli/commands/telemetry.py cli/lib/telemetry_setup.py cli/lib/telemetry_token.py"
        }
    }
    cliMcp = component "Stdio MCP server" "The stdio MCP server: foundation tools (catalog, query, describe, collections, issues, data apps) plus RBAC-filtered passthrough tools registered at start. Runs per session inside the chat sandbox and, through agnes global, in Claude Code; its read-only tool set is mirrored in the sandbox runner, so a tool's readOnly annotation must not change silently." "Python, MCP" {
        properties {
            "code" "cli/mcp/** cli/commands/mcp.py"
        }
    }
}

group "Content" {
    cliStack = component "Stack, library and marketplace commands" "agnes stack, library, marketplace, my-stack, store and refresh-marketplace: browse and subscribe the user's stack and keep a per-profile git clone of the RBAC-filtered marketplace registered in Claude Code. The PAT reaches git only through an environment-fed credential helper, never argv; the helper is scoped to the configured marketplace host and unscoped only when no host is configured." "Python" {
        properties {
            "code" "cli/commands/stack.py cli/commands/library.py cli/commands/marketplace.py cli/commands/my_stack.py cli/commands/store.py cli/commands/refresh_marketplace.py cli/lib/marketplace.py cli/lib/automode.py"
        }
    }
    cliAgents = component "Agents, chat and wallet commands" "agnes agent (profiles, execution profile, triggers, memories, runs, schedules), agnes chat (interactive and --jsonl) and agnes wallet. Calls the /api/v1 agent and session API plus /api/chat for chat sessions, uploads and skills; no privileged back channel." "Python" {
        properties {
            "code" "cli/commands/agent.py cli/commands/agent_profile.py cli/commands/agent_trigger.py cli/commands/chat.py cli/commands/chat_jsonl.py cli/commands/wallet.py cli/tool_preflight_text.py"
        }
    }
    cliPublish = component "Publishing commands" "agnes artifact (versions, access requests, decisions, watches), design-system, content-system and agnes app for hosted data apps. REST clients only; authorization stays on the server." "Python" {
        properties {
            "code" "cli/commands/artifact*.py cli/commands/design_system.py cli/commands/content_system.py cli/commands/data_apps.py"
        }
    }
}

group "Admin" {
    cliAdminData = component "Admin commands for data, access and the instance" "agnes admin for the registry, metadata, grants and groups, source connections, data packages, metrics, the semantic layer, SharePoint, Jira, support and voice secrets, SSO, service accounts, server config, MCP sources, jobs, processes, doctor and first-run setup. A few break-glass commands run on the server host straight against app state, through the repository factory." "Python" {
        properties {
            "code" "cli/commands/admin.py cli/commands/admin_connection.py cli/commands/admin_data_package.py cli/commands/admin_metrics.py cli/commands/admin_semantic.py cli/commands/admin_sharepoint.py cli/commands/admin_jira.py cli/commands/admin_group_source.py cli/commands/admin_sso.py cli/commands/admin_service_account.py cli/commands/admin_config.py cli/commands/admin_autodoc.py cli/commands/db.py cli/commands/admin_jobs.py cli/commands/admin_process.py cli/commands/admin_doctor.py cli/commands/admin_mcp.py cli/commands/admin_support.py cli/commands/admin_voice.py cli/commands/setup.py cli/commands/admin_kai.py"
        }
    }
    cliAdminContent = component "Admin commands for content and observability" "agnes admin for activity, analytics, artifacts, telemetry ask, conversations, knowledge digests and packaging, the fact graph, issues, marketplaces, memory domains and corporate memory, news, sessions, contributed skills, store moderation, usage and wallet. REST clients only." "Python" {
        properties {
            "code" "cli/commands/admin_activity.py cli/commands/admin_analytics.py cli/commands/admin_artifacts.py cli/commands/admin_ask.py cli/commands/admin_conversations.py cli/commands/admin_digest.py cli/commands/admin_graph.py cli/commands/admin_issue.py cli/commands/admin_knowledge_packaging.py cli/commands/admin_marketplace.py cli/commands/admin_memory_domain.py cli/commands/admin_news.py cli/commands/admin_sessions.py cli/commands/admin_skills.py cli/commands/admin_store.py cli/commands/admin_ui_preview.py cli/commands/admin_usage.py cli/commands/admin_wallet.py cli/commands/memory_admin.py"
        }
    }
    cliSupport = component "Status, diagnostics and issues" "agnes status, diagnose, doctor, issue, notifications and changelog: workspace health (initialized, data fresh, hooks active, sessions reaching the server), a redacted support bundle, and filing or following issue reports. status and diagnose share one definition of a locally present table." "Python" {
        properties {
            "code" "cli/commands/diagnose.py cli/commands/doctor.py cli/commands/issue.py cli/commands/status.py cli/commands/notifications.py cli/commands/changelog.py cli/issue_render.py cli/issue_status_filter.py cli/lib/local_tables.py cli/lib/jira_partition_check.py"
        }
    }
}
