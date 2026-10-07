# Attack surface map

Where untrusted input enters Agnes, where it lands, and which end-to-end flows
deserve the closest review. It is the code-level companion to
[`SECURITY.md`](../../SECURITY.md), which states the deployment model, the
trust model, the controls and the known limitations; this page does not repeat
them. The untrusted-input rules for writing code are in
[`.claude/skills/agnes-conventions/references/security.md`](../../.claude/skills/agnes-conventions/references/security.md).

Derived from the code map of the 2026-08-26 security review; every path below
was re-checked against `main` on 2026-10-07. Paths are pointers for a reviewer,
not a claim that a deployment enables every optional feature.

**Keep it current.** A change that adds an entry point, an input surface or a
sensitive sink adds its row here in the same PR.

## Entry points

| Surface | Where it is registered or implemented |
|---|---|
| HTTP API and web UI | `app/main.py` registers the routers in `app/api/` and the HTML routes in `app/web/router.py` |
| Artifacts reader host | `app/artifacts/host_middleware.py` routes a second hostname to `app/api/artifacts_reader.py`, which serves author-supplied HTML |
| Sign-in and OAuth callbacks | `app/auth/providers/` (Google, Microsoft, Keboola, email magic link, password) |
| WebSocket and SSE | `app/api/chat.py`, `app/api/notifications_ws.py`, `app/api/agent_sessions.py` |
| MCP, remote | `app/api/mcp_http.py` (SSE), `app/api/mcp_streamable.py` (Streamable HTTP with OAuth); tools in `app/api/mcp/foundation_tools.py` and `app/api/mcp/tools_generator.py` |
| MCP, Kai engine tools | `app/api/kai.py` (`/api/kai/mcp`), reached from the default chat engine's sandbox |
| MCP, local stdio | `cli/mcp/server.py`, started by the analyst's `agnes` CLI |
| CLI | `cli/main.py` and `cli/commands/` |
| Jobs and schedules | `services/scheduler/`, `app/worker/runtime.py`, `app/worker/kinds.py` |
| Webhooks and bots | `app/api/slack.py`, `app/api/jira_webhooks.py`, `app/api/agent_webhooks.py`, `app/api/telegram.py`, `services/slack_bot/`, `services/telegram_bot/`, `services/teams_bot/` |
| Sidecars | `services/apps_runner/` (holds the Docker socket), `services/egress_proxy/` |
| Operator surfaces | `Dockerfile`, `docker-compose*.yml`, `Caddyfile`, `infra/modules/customer-instance/`, `scripts/ops/` |

## Untrusted input surfaces

| Input | Where it arrives | What it can reach |
|---|---|---|
| HTTP paths, query strings, JSON, forms, multipart | every router in `app/api/`; most exposed: `query.py`, `query_hybrid.py`, `upload.py`, `uploads.py`, `collections.py`, `chat_uploads.py`, `attachments.py`, `store.py` | SQL execution, file storage, ingestion, persisted app-state |
| WebSocket, SSE and MCP JSON-RPC frames | `app/api/chat.py`, `app/api/mcp_http.py`, `app/api/mcp_streamable.py`, `cli/mcp/server.py` | chat turns sent to the model, tool arguments, session control |
| CLI arguments and local files | `cli/`, `cli/mcp/server.py` | server APIs, the analyst's local DuckDB cache and files |
| Uploaded files and archives | `app/api/collections.py`, `app/api/chat_uploads.py`, `app/api/upload.py`, `src/ingest/` | document parsers, chunking, embeddings, registered tables |
| Third-party responses | `connectors/`, `app/auth/providers/`, `app/api/mcp_passthrough.py`, `app/api/broker.py` | identity claims, OAuth tokens, rows, tool results, model output |
| Webhook and bot payloads | `app/api/slack.py`, `app/api/jira_webhooks.py`, `services/*_bot/` | job enqueueing, extract updates, chat turns |
| Model output used as input | `app/chat/runner.py` frames consumed by `app/chat/manager.py`; provider output relayed by `app/api/broker.py` | tool dispatch, persisted transcripts, rendered HTML |
| Retrieved document text | `src/ingest/retrieval.py`, `src/knowledge_digests.py` | the model's context: indirect prompt injection |
| Configuration | `config/loader.py`, `app/instance_config.py`, `app/switches.py` | feature gates, egress policy, limits |

## Sensitive sinks

| Sink | Where | Why it matters |
|---|---|---|
| SQL execution | `app/api/query.py`, `app/api/query_hybrid.py`, `src/remote_engines.py`, `connectors/databricks/remote.py`, `src/ducklake_session.py` | runs caller SQL locally or on a customer warehouse; cost and row-policy boundary |
| Filesystem and object storage | `src/file_storage.py`, `src/object_store.py`, `src/parquet_publish.py`, `app/chat/artifact_harvest.py`, `src/data_apps/git_repos.py` | path containment, size, overwrite |
| Process and container execution | `app/chat/runner.py`, `app/chat/docker_provider.py`, `services/apps_runner/` | starts agent sandboxes and data-app containers |
| Network egress | `app/api/broker.py`, `app/api/mcp_passthrough.py`, `connectors/`, `services/egress_proxy/` | sends credentials and data out of the instance |
| Secrets | `app/secrets.py`, `app/datasource_secrets.py`, `app/api/admin_datasource_secrets.py`, `app/api/mcp_user_secrets.py`, `app/auth/` | decrypts and relays credentials |
| HTML rendering | `app/web/templates/`, `app/web/static/js/`, `app/api/artifacts_reader.py` | stored XSS; the one sanitizer is `app/web/static/js/components/markdown_safe.js`; artifact HTML is author-supplied and isolated on its own host |
| Dynamic dispatch | `app/api/mcp/tools_generator.py` | builds callables from upstream tool schemas |
| Model tool dispatch | `app/chat/runner.py`, `app/chat/relay.py`, `app/api/mcp/foundation_tools.py`, `app/api/agent_runtime.py` | what an agent may do on the caller's behalf |

## Critical flows

1. **Analyst SQL.** `app/api/query.py` → access and policy checks → `src/remote_engines.py` → local DuckDB or a remote engine. Review: authorization per table, identifier and SQL validation, engine choice, row policies, result size and cost caps.
2. **Agent chat and tool use.** `app/api/chat.py` or `app/api/agent_runtime.py` → `app/chat/manager.py`, then the engine `chat.provider` selects. Default (`kai-agent`): `app/chat/kai_engine_provider.py` → Kai engine; its tool calls come back through `app/api/kai.py` (`/api/kai/mcp`). Docker provider: `app/chat/docker_provider.py` → `services/apps_runner/` → `app/chat/runner.py` → `app/chat/relay.py` → `app/api/broker.py` → LLM provider, with tools through the in-sandbox `agnes` CLI or MCP → `app/api/mcp/foundation_tools.py`. Review, for both engines: ticket and token scope, sandbox mounts and egress, prompt injection, tool approval, credential relay.
3. **Remote MCP and upstream tools.** client → `app/api/mcp_streamable.py` (OAuth access token or PAT) or `app/api/mcp_http.py` (SSE; its own middleware accepts a session JWT, a PAT or an MCP OAuth token) → `app/api/mcp/foundation_tools.py`, or `app/api/mcp/tools_generator.py` → `app/api/mcp_policy.py` → `app/api/mcp_passthrough.py` → upstream server. Review: that both auth stacks apply the same checks (revocation, expiry, audience), grant intersection, upstream URL policy, argument validation, output size.
4. **Document to retrieval.** multipart → `app/api/collections.py` → `src/file_storage.py` → `src/ingest/runner.py` → chunks and embeddings → `src/ingest/retrieval.py`. Review: size and type limits, parser safety, path containment, provider egress, cleanup on failure, retrieval isolation.
5. **External event to data or chat.** `app/api/slack.py`, `app/api/jira_webhooks.py` or a bot service → signature check → `connectors/jira/` or chat dispatch → jobs → `app/worker/`. Review: signature, replay and deduplication, durable hand-off before acknowledging, concurrent writes, retries.
