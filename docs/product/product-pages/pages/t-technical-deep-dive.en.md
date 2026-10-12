# Technical deep dive

> How Agnes is built, how its parts talk to each other, and where you plug in. Written for engineers and hackathon teams: load the Markdown source of this page into your coding agent before you build against or extend Agnes.

**How to read this page.** Written as of 2026-10-09; paths, routes, CLI verbs and MCP tool names were checked against commit `9010741966`. Code moves: have your agent verify a path before relying on it. File paths are relative to the repository root. `<your-agnes>` stands for your instance host; `$PAT` for a personal access token. Status badges: **Available** (on by default, may still need prerequisites), **Admin turns on** (shipped, off by default), **Experimental**.

For a single component, `python3 scripts/c4.py show <id>` prints what it does, what it uses and what uses it (ids such as `api`, `gateway`, `worker`, `scheduler`, `appState`, `coordination`). The model behind it is `docs/c4/MODEL.md`.

---

## 0. Start here

### Feature internals index

This page covers the shared machinery. Each feature page carries its own builder half with the internals specific to that feature; start there when you work on one feature.

| Feature page | What its builder half covers | Where to start in code |
|---|---|---|
| [Chat with Agnes → How it works](p01-ask-agnes#how) | one chat turn end to end, the broker, shared chats (co-drive) and their access intersection, a REST example | `app/chat/manager.py`, `app/api/chat.py` |
| [Company data and access → How it works](p02-trusted-data#how) | the extract.duckdb contract, query modes, per-engine cost guards, server-only tables and filtered snapshots | `src/orchestrator.py`, `src/remote_engines.py`, `app/api/query.py` |
| [Metrics and business definitions → How it works](p03-trusted-numbers#how) | semantic-layer projections, query validation and its advisory warnings, source adapters | `src/semantic/`, `src/semantic/adapters/`, `src/semantic_validation.py` |
| [Company knowledge → How it works](p04-company-knowledge#how) | the two memory stores, the two corporate-memory generations, memory mining, document collections, knowledge-graph extraction, SharePoint | `src/corporate_memory/`, `app/api/collections.py`, `app/api/graph.py`, `app/api/memory_mining.py`, `connectors/sharepoint/` |
| [Agents that work for you → How it works](p05-agents#how) | effective authority, run records and end reasons, start deadline, durable runs, delegation, signed triggers, setup switches | `app/api/agent_runtime.py`, `src/agent_runs.py`, `app/api/agent_triggers.py` |
| [Publish and collaborate → How it works](p06-artifacts#how) | versions and the head, the reader host, live data, comments, forms and agents, switches | `src/artifacts/service.py`, `app/api/artifacts*.py` |
| [Data apps → How it works](p07-data-apps#how) | registry and deploy, per-app subdomain isolation, owner and viewer data identity, app-owned tables | `src/data_apps/`, `services/apps_runner/`, `app/api/data_apps*.py` |
| [Skills and plugins → How it works](p08-skills-and-plugins#how) | marketplace sources, one marketplace per person, the Library model, Store review states | `app/library_model.py`, `app/api/store.py`, `src/marketplace.py` |
| [Connect your own tools → How it works](p09-your-tools#how) | the MCP connector, the CLI, Claude Code and Codex setup, outbound traffic | `app/api/mcp/foundation_tools.py`, `cli/` |
| [Governance, privacy and cost → How it works](p10-governance#how) | identity and access, restricted agent identity, table access policies, the broker, audit records, memory mining controls | `app/auth/access.py`, `src/access_policy.py`, `src/audit_events.py`, `app/api/broker.py` |
| [Agents that can pay → How it works](p11-agent-wallet#how) | the payment protocol, brokered purchases, wallet limits, the ledger, Purchased Access | `src/wallet/`, `src/repositories/wallet_pg.py` |

### Two ways to hack

| | **Build against Agnes** | **Change Agnes itself** |
|---|---|---|
| What you make | a script, client, bot, MCP-driven workflow, artifact or data app that uses a running instance | a new connector, endpoint, job, page or feature inside this repository |
| You need | an instance URL, an account on it, and a personal access token (PAT) | a clone of the repository, Docker (or Python 3.11+), and Postgres for any new app state |
| Surfaces | REST `/api/*`, agent API `/api/v1/*`, MCP `/api/mcp/http`, CLI `agnes`, artifacts, data apps (section 7) | everything in sections 1–9, plus the house rules in section 10 |
| House rules | none — you are a client | all of them (section 10), enforced in review and CI |
| Start with | the starter project below | `docs/local-development.md`, then the starter project against your local instance |

**Building against Agnes.** Ask an admin for an account, sign in in the browser once, create a token (see the starter project), and point the CLI at the instance with `AGNES_SERVER` and `AGNES_TOKEN`. What you can reach is exactly what your groups are granted (section 8).

**Changing Agnes itself.** `make local-dev` starts the Docker stack with `LOCAL_DEV_MODE=1`: you are signed in as `dev@localhost`, an admin, with no `.env`, OAuth or SMTP needed (`docs/local-development.md`). That stack keeps app state in the frozen DuckDB backend, so Postgres-only features (artifacts, agent runs, anything new) answer `501 requires_postgres_backend`. For those, run on Postgres: the default `docker compose up` includes the Postgres side-car once `POSTGRES_PASSWORD` is set in `.env` (`docs/QUICKSTART.md` → Docker Deployment), or set `DATABASE_URL` for a native `uvicorn app.main:app --reload`. For a native setup install `uv pip install ".[dev,server,extraction,session-analysis]"` in a venv (`CLAUDE.md` → Development). Before you push, run only the impacted test lane; CI runs the rest.

### Setup documents

All paths exist at commit `9010741966`:

- `docs/local-development.md` — `make local-dev`, the dev-mode auth bypass, what is not mocked.
- `docs/QUICKSTART.md` — native setup, Docker with Postgres, the analyst CLI flow.
- `docs/HEADLESS_USAGE.md` — personal access tokens for scripts and CI, `agnes auth status` / `whoami`.
- `docs/api-reference.md` — the REST reference (the live one is at `/docs` on any instance).
- `CONTRIBUTING.md` — the sync-map: which surfaces must change together, test lanes.
- `CLAUDE.md` — the house rules and the development commands.

### Starter project: call an agent from a script

**What you build.** A shell script that asks one of your agents a question over the agent API and then reads back the recorded run. Nothing in the repository changes; it runs against any instance where the prerequisites hold, including a local one.

**Prerequisites.**

| Need | Status on a default instance | How to get it | If missing |
|---|---|---|---|
| Instance URL and a browser sign-in | — | ask your admin | — |
| Agent profiles (`agent_profiles`) | Available (on) | an operator kill switch, not editable in `/admin/server-config` | every `/api/v1/agents*` call: `403 {"kind": "agent_profiles_disabled"}` |
| Cloud chat (`chat.enabled`) | Admin turns on | admin, `/admin/server-config`; takes effect after a restart. The chat provider (`kai-agent` by default, or `docker`) and an AI provider key are set up by your operator | `503 chat_disabled` |
| A Cloud chat grant | none by default (admins pass) | admin grants resource `chat` / `chat` to one of your groups at `/admin/access` | `403 chat_access_denied` |
| Postgres app state | default for new Docker installs | operator | the answer still comes back, but no run is recorded (`run_id` absent, `/runs` unavailable) |
| A full-surface personal access token | — | `/me/profile` → **Personal Authentication Tokens**; the token is shown once | `401` |

Token notes: `POST /auth/tokens` (and therefore `agnes auth token create`) needs an interactive sign-in, so a CLI that is itself signed in with a PAT gets `403 interactive_session_required`; create the token in the browser. `agnes auth login` stores a stack-surface token, which is enough for reading agents and asking them but not for changing an agent's settings.

**Step 1 — create the agent.** At `/agents`, create an agent (for example "Hello agent") with a short instruction. Creating an agent needs an interactive sign-in; with a PAT, `POST /api/v1/agents` answers `403 interactive_session_required`.

**Step 2 — find its slug.**

```bash
export AGNES=https://<your-agnes>
export PAT=<your-token>
curl -s -H "Authorization: Bearer $PAT" "$AGNES/api/v1/agents" | jq '.data[] | {id, slug, name}'
```

Expected: `{"data": [{"id": "…", "slug": "hello-agent", "name": "Hello agent", …}], "has_more": false, "next_cursor": null}`. A slug is unique per owner; a clashing name gets `-2`, `-3` appended.

**Step 3 — ask it.**

```bash
curl -s -X POST "$AGNES/api/v1/agents/hello-agent/responses" \
  -H "Authorization: Bearer $PAT" -H 'Content-Type: application/json' \
  -H "Idempotency-Key: starter-$(date +%s)" \
  -d '{"input": "In one sentence, what can you help me with?", "timeout_s": 120}'
```

Expected `200`:

```json
{"answer": "…", "session_id": "…", "response_id": "…", "usage": {…}, "agent_config_hash": "…", "request_id": "…"}
```

`timeout_s` is clamped to 1–600 seconds (default 120). If the turn outlasts it, you get `202 {"job_id": "…", "run_id": "…"}` instead; the turn keeps running, and `GET $AGNES/api/v1/jobs/<job_id>` returns `{"id", "status", "result", "error", "session_id", "created_at", "finished_at"}` with `status` moving `queued` → `in_progress` → `completed` or `failed`. Send `"background": true` to get the `202` straight away.

**Step 4 — inspect the run.**

```bash
curl -s -H "Authorization: Bearer $PAT" "$AGNES/api/v1/agents/hello-agent/runs?limit=1" | jq '.data[0]'
```

Expected: a run with `"id": "run_…"`, `"trigger_kind": "api"` (any PAT call is `api`), `"status": "succeeded"`, plus `session_id`, `usage`, `cost_usd`, `started_at`, `finished_at`, `duration_ms`. `GET …/runs/<run_id>` adds the `prompt`. CLI equivalents: `agnes agent ask hello-agent "…"`, `agnes agent runs hello-agent`, `agnes agent run show hello-agent <run_id>`.

**Two errors you will meet.**

- `403 {"detail": {"code": "chat_access_denied"}}` — your groups have no Cloud chat grant. A token cannot fix it; ask an admin for the `chat` grant.
- `503 {"detail": {"code": "chat_disabled"}}` — Cloud chat is off on the process that took the call. An admin turns on `chat.enabled` and the instance restarts.

Also possible: `404 agent_not_found` (wrong slug, or an agent that is neither yours nor shared with you), `429 concurrency_cap` (too many open sessions), `409 idempotency_key_in_flight` (the same `Idempotency-Key` is still running).

**Verify.** The run appears in `/agents` under the agent's **Runs**, and the call is in the audit log as `agent.invoke`.

**Clean up.** Delete the agent at `/agents` (deleting needs an interactive sign-in; it also revokes the agent's tokens). Revoke the token at `/me/profile` or with `agnes auth token revoke <name>`.

**Variation: an agent token.** To give a client only this agent's authority, set all four of the agent's scope modes (plugins, connections, tables, memory) to `selected`, then issue an agent PAT from a signed-in browser session: `POST /api/v1/agents/{agent_id}/tokens` with `{"name": "…", "expires_in_days": 30}` returns the token once. An agent PAT reaches only `/api/v1/agents/`, `/api/v1/sessions/`, `/api/v1/jobs/` and a few wallet routes, and only its own agent (`403 agent_pat_wrong_agent` otherwise). Issuance for an `all`-mode agent answers `403 agent_not_selected_mode`.

---

## 1. System context

Agnes is a self-hosted AI harness that sits between an organization's data sources and LLM providers on one side, and people, agents and client applications on the other. It extracts data into DuckDB, governs who may see what, runs sandboxed agent sessions with no credentials inside the sandbox, and exposes everything through REST, MCP, a CLI and web pages.

```diagram
title: Who reaches Agnes
kind: context
nodes: Analyst (CLI + Claude Code); Business user or administrator (browser); MCP clients; Client application (PAT + webhooks); Slack / Telegram / Jira / Twilio; Agnes (Caddy, api, gateway, worker, scheduler)
edges: Analyst -> Agnes (Caddy, api, gateway, worker, scheduler): manifest, parquet, query (PAT); Business user or administrator -> Agnes (Caddy, api, gateway, worker, scheduler): web UI, chat (cookie); MCP clients -> Agnes (Caddy, api, gateway, worker, scheduler): /api/mcp/http or /api/mcp/sse; Client application -> Agnes (Caddy, api, gateway, worker, scheduler): /api/v1 agent API; Slack / Telegram / Jira / Twilio -> Agnes (Caddy, api, gateway, worker, scheduler): signed webhooks, bots
caption: Everything enters through one image over HTTPS: analysts with a PAT, browsers with a session cookie, MCP clients over /api/mcp/http (OAuth) or /api/mcp/sse (PAT).
```

```diagram
title: What runs beside Agnes
kind: context
nodes: Agnes (Caddy, api, gateway, worker, scheduler); Chat runtime (kai-agent turn engine (E2B-backed sandbox) or Docker); Postgres (app state); Redis (coordination); Extracts + analytics DuckDB/DuckLake; Object store (S3-compatible)
edges: Agnes (Caddy, api, gateway, worker, scheduler) -> Chat runtime: spawn per session; Chat runtime -> Agnes (Caddy, api, gateway, worker, scheduler): broker, tickets only; Agnes (Caddy, api, gateway, worker, scheduler) -> Postgres: app state (SQL); Agnes (Caddy, api, gateway, worker, scheduler) -> Redis: leases, pub/sub, tickets; Agnes (Caddy, api, gateway, worker, scheduler) -> Extracts + analytics: rebuild views; Agnes (Caddy, api, gateway, worker, scheduler) -> Object store: parquet mirror, artifact blobs
caption: The sandbox reaches the outside world only through the broker.
```

```diagram
title: What Agnes reaches outside
kind: context
nodes: Agnes (Caddy, api, gateway, worker, scheduler); Data sources (Keboola, BigQuery, Databricks, Snowflake, SharePoint, Jira, upstream MCP servers); LLM providers (Anthropic, Vertex, OpenAI-compatible); Identity providers (Google, Microsoft Entra, OIDC); Marketplace git repos
edges: Agnes (Caddy, api, gateway, worker, scheduler) -> Data sources: extracts, remote queries; Agnes (Caddy, api, gateway, worker, scheduler) -> LLM providers: broker injects real key; Agnes (Caddy, api, gateway, worker, scheduler) -> Identity providers: sign-in, group sync; Agnes (Caddy, api, gateway, worker, scheduler) -> Marketplace git repos: nightly clone
caption: Data, models and identities stay behind Agnes; connectors extract or run remote queries, and the broker adds the real model key.
```

Two facts shape everything below. First, **one image, one entrypoint** (FastAPI/Uvicorn, `app/main.py`) serves every role. Second, the same code runs on the managed cloud fleet and on a customer's own infrastructure (on-prem parity), so every platform dependency goes through a portable seam: Postgres, the `instance.yaml` overlay, the vault, S3-compatible object storage (`src/object_store.py`), the coordination backend (`app/coordination/`) and the provider-agnostic LLM client (`connectors/llm/`).

## 2. One image, three roles

`AGNES_ROLE` (comma-separable) picks which planes a process runs: `api`, `gateway`, `worker`, or all three (the default). See `app/roles.py` (`Role` enum: `api`, `gateway`, `worker`).

- **Every router and middleware is mounted in every role.** The role gates background work only: the worker loop runs in `worker`; the `ChatManager` (live chat and agent sessions) is built in `gateway`; the notifications WebSocket answers only on `gateway`.
- **api** — REST routers, server-rendered pages, the React SPA shell (`app/web/spa.py`, routes in `web/spa-routes.json`), the MCP servers, the Artifacts reader host, the data-app proxy (each app is served on its own subdomain; serving it at `/apps/<slug>` on the main origin is refused by default, see section 7).
- **gateway** — `ChatManager` (`app/chat/manager.py`), the turn pump, WebSocket/SSE frames, Slack and voice.
- **worker** — durable jobs with lease and heartbeat (section 5). A second compose service, `extraction-worker`, is the same worker with only the `extraction` lane.
- **scheduler** — `services/scheduler/__main__.py`, a sidecar with no database access. It calls REST (`POST /api/jobs`, `/api/admin/run-*`, `/api/v1/agents/run-due`) on cadences, authenticated by `SCHEDULER_API_TOKEN`.
- **apps-runner** — `services/apps_runner/`, the only container with the Docker socket. It creates, wakes and sleeps data-app containers and, with the Docker chat provider, chat sandboxes.

```diagram
title: Request routing between roles
kind: layers
nodes: Caddy; scheduler; api replicas; gateway; apps-runner
edges: Caddy -> gateway: chat, notifications, Slack; Caddy -> api replicas: everything else; scheduler -> api replicas: REST on cadence; gateway -> apps-runner: sandboxes (Docker provider)
caption: Caddy sends /api/chat/*, /api/notifications/ws and /api/slack/* to the gateway and everything else to the api replicas. The scheduler only calls REST.
```

```diagram
title: Coordination between roles
kind: layers
nodes: api replicas; gateway; worker (and extraction-worker); Postgres (job queue); Redis (coordination)
edges: api replicas -> Postgres: enqueue job + NOTIFY; gateway -> Postgres: enqueue agent jobs; worker -> Postgres: claim, heartbeat; api replicas -> Redis: tickets, pub/sub; gateway -> Redis: lease chat:{id}, chat-out; worker -> Redis: notify:{user}
caption: Workers claim jobs with SKIP LOCKED; the gateway holds a routing lease per chat and writes the chat-out stream. A single process runs all three roles with in-memory coordination; the role split adds Redis, Postgres and Caddy routing by path.
```

**Topologies.** Single process (`docker-compose.yml`: `app` with all roles + `scheduler`, optional `caddy`, `extraction-worker`, `apps-runner`, egress proxies, `telegram-bot`) uses in-memory coordination. `docker-compose.postgres.yml` adds Postgres and a one-shot `migrate`. The role split (`docker-compose.mtier.yml`) runs two api replicas, a gateway, a worker, Redis and Caddy (`deploy/caddy/Caddyfile.mtier` routes `/api/chat/*`, `/api/notifications/ws` and `/api/slack/*` to the gateway). `app/startup_guards.py` refuses a multi-process topology unless app state is in Postgres, shared secrets are explicit and coordination is Redis.

## 3. Data plane

### The extract.duckdb contract

Every data source produces the same output, and that is the whole connector contract:

```
/data/extracts/{source_name}/
├── extract.duckdb     ← _meta table + views
└── data/*.parquet     ← local and materialized tables only
```

`_meta(table_name, description, rows, size_bytes, extracted_at, query_mode)` is required. An optional `_remote_attach(alias, extension, url, token_env)` table lets remote views reference a DuckDB extension (BigQuery, Keboola); credentials are never stored in the file. Source names must be safe identifiers (no hyphens).

### Query modes

| `query_mode` | Where the data lives | Who executes |
|---|---|---|
| `local` | parquet on the server and on the analyst's laptop | local DuckDB after `agnes pull` |
| `materialized` | server-produced parquet from admin-registered SQL | same as local |
| `remote` | stays upstream (BigQuery, Databricks, Snowflake) | per query, upstream, with an engine-specific guard |

These three are the only query modes. How a `local` table gets updated is a separate question: batch pulls on a schedule (Keboola), or webhooks that rewrite parquet incrementally (Jira writes its tables as `local`, `connectors/jira/extract_init.py`, then calls `rebuild_source`).

`server_only=true` is an independent flag: the table is queryable server-side and its shared table file is never distributed. `agnes pull` may still download a caller-filtered snapshot of an eligible policy-protected table, size-capped (`cli/lib/pull.py`).

**Remote engines.** `src/remote_engines.py` decides which engine runs a remote statement and refuses one that straddles two (`remote_cross_engine_unsupported`). BigQuery has a dry-run scan cap and push-down (`app/api/query.py`); Databricks has no dry-run, so it caps returned bytes and refuses a capped result (`connectors/databricks/remote.py`).

### Sync flow

```diagram
title: Data sync: refresh
kind: layers
nodes: Scheduler or admin; jobs table; worker (heavy lane); Connector; Extracts tree; SyncOrchestrator; Analytics (DuckDB or DuckLake)
edges: Scheduler or admin -> jobs table: data-refresh job; jobs table -> worker (heavy lane): NOTIFY agnes_jobs, claim; worker (heavy lane) -> Connector: extract; Connector -> Extracts tree: extract.duckdb + parquet, atomic; worker (heavy lane) -> SyncOrchestrator: rebuild() under mutex; SyncOrchestrator -> Analytics: ATTACH, views, md5
caption: Sync is a queued job: POST /api/jobs or /api/sync/trigger queues data-refresh. Connectors publish atomically; the orchestrator ATTACHes extracts read-only, builds master views and records md5 in sync_state.
```

```diagram
title: Data sync: serving
kind: layers
nodes: worker; Analytics (DuckDB or DuckLake); Object store mirror; /api/query; /api/sync/manifest; agnes pull (laptop)
edges: worker -> Object store mirror: distribution-mirror (light lane); Analytics -> /api/query: SQL, RBAC + policies; Analytics -> /api/sync/manifest: md5 per table; /api/sync/manifest -> agnes pull (laptop): changed parquet only
caption: Server-side SQL reads one set of views under RBAC and policies; analysts download only what changed.
```

- `POST /api/sync/trigger` only queues `data-refresh`; the worker runs it.
- `SyncOrchestrator` (`src/orchestrator.py`): `rebuild()` scans the extracts tree, ATTACHes each `extract.duckdb` read-only, creates master views and updates `sync_state`; `rebuild_source(name)` does one source (Jira webhook, MCP materialization). Concurrency: an in-process lock plus a Postgres advisory lease.
- Analytics backend: `legacy` (rebuild a temp DuckDB and swap it atomically) or `ducklake` (catalog in Postgres, copy-ingest per source).
- Distribution: `GET /api/sync/manifest` returns the caller's tables (RBAC and data-package filtered) with md5 hashes and, when the mirror has the object, short-lived signed URLs. `agnes pull` downloads changed parquet and rebuilds local views. Behind Caddy, parquet is served straight from disk after a `forward_auth` call to `GET /api/data/{table_id}/check-access`.
- Server-side query: `POST /api/query` with `{"sql": "...", "limit": 1000}`. SELECT-only, table RBAC by name scan, row/column access policies substituted per caller.

## 4. App state

- **Postgres is canonical.** The DuckDB app-state backend (`system.duckdb`) is frozen: existing DuckDB↔Postgres repository pairs are maintained until deleted, but nothing new is added there. Analytics DuckDB, `extract.duckdb` and DuckDB extensions are unaffected.
- **Backend selection**: `DATABASE_URL` set → Postgres (SQLAlchemy 2.0, engine in `src/db_pg.py`, models in `src/models/`); unset → DuckDB.
- **Repository factory**: `src/repositories/__init__.py` holds a declarative `_REGISTRY`; callers always use factories such as `users_repo()`, `jobs_repo()`, `agents_repo()`, `audit_repo()`. Never instantiate a repository directly (guarded by `tests/test_backend_split_guard.py`).
- **New app-state feature recipe**: (1) SQLAlchemy model and `Base.metadata` in `src/db_pg.py`; (2) an Alembic revision in `migrations/versions/` (its id appended to `migrations/shipped_revision_ids.txt`); (3) `src/repositories/<name>_pg.py` only; (4) a Postgres-only `_REGISTRY` entry; (5) on a DuckDB instance, resolving that repository raises `RequiresPostgresBackend`, which the app turns into `501 {"error": "requires_postgres_backend"}`. Full recipe: `docs/migrations.md`.
- **Migrations** run in-process at startup and in the one-shot `migrate` container.
- **What lives there**: users, groups, members, grants, table registry, sync state, jobs, chat sessions and messages, agents and their scope, runs, triggers, webhooks and memories, PAT hashes, broker tickets, LLM usage ledgers, artifacts, MCP sources and tool registry, data apps, the vault (`system_secrets`), the audit log.

## 5. Async: jobs, lanes, scheduler, coordination

### Durable job queue

The `jobs` table is the queue (`jobs_repo()`). A worker claims with `SELECT … FOR UPDATE SKIP LOCKED` and gets a fresh lease token; it heartbeats; a reaper reclaims expired leases, and a stale slot's late write is rejected by the token. On Postgres, an enqueue issues `NOTIFY agnes_jobs` and workers `LISTEN` (`app/worker/wakeup.py`); polling remains the floor. A handler is a plain synchronous callable run in a thread; it receives the payload and returns `None` or a result dict; an exception becomes a retry up to the kind's `max_attempts`. Kinds are registered in `app/worker/kinds.py::register_all_kinds()` as `JobKind` entries (`app/worker/registry.py`).

```diagram
title: Job queue and lanes
kind: flow
nodes: api (POST /api/jobs, /api/sync/trigger); gateway (agent_response, agent_run); scheduler; jobs table (Postgres); heavy lane (1); light lane (2); agent lane (4); extraction lane (1–24); interactive lane (2)
edges: api -> jobs table: enqueue + NOTIFY; gateway -> jobs table: agent jobs; scheduler -> api: REST on cadence; jobs table -> heavy lane: data-refresh, jira-refresh, analytics-rebuild; jobs table -> light lane: distribution-mirror, marketplaces-sync, webhook and artifact deliveries, corporate-memory; jobs table -> agent lane: agent_response, agent_run; jobs table -> extraction lane: corpus-extraction, sharepoint-facts-extraction; jobs table -> interactive lane: sharepoint-folder-reindex
caption: One table, several lanes with fixed concurrency, so a long extraction never starves a webhook delivery.
```

Lanes (`app/worker/runtime.py`, chosen with `AGNES_WORKER_LANES`): `heavy` (concurrency 1), `light` (2), `agent` (4), `extraction` (default 1, clamp 1–24). Default lanes are heavy, light and agent. Starting the extraction lane also adds an `interactive` lane (2). Agent kinds register only in a process that also runs a `ChatManager`.

Enqueue by hand (admin): `POST /api/jobs` with `{"kind": "...", "payload": {...}, "idempotency_key": "..."}` → 202; `GET /api/jobs/{id}`; CLI `agnes admin jobs enqueue|list|show`; MCP `admin_job_enqueue`, `admin_jobs_list`, `admin_job_get`. An unknown kind answers 400 listing the registered kinds. `agent_run` cannot be enqueued this way — start it through the agent API.

### Coordination backend

`app/coordination/base.py::CoordinationBackend` with two implementations: in-memory (default, single process) and Redis (`coordination.backend` / `AGNES_COORDINATION_BACKEND`). Primitives: TTL key-value (`kv_set`, `kv_get`, `kv_delete` — get-and-delete gives single-use tickets), counters (`incr`), leases (`lease_acquire`, `lease_renew`, `lease_release`) and pub/sub (`publish`, `subscribe`) plus bounded streams. Job leases are not here; they live in the `jobs` table.

Keys you will meet: `chat:{id}` (which gateway replica owns a live session), `chat-out:{id}` (frame replay stream), `chat-in:{id}` (commands forwarded to the owning replica), `notify:{user}` (notification fan-out), leader leases for the Telegram poller and Slack Socket Mode, broker per-turn counters and the monthly budget cache.

### Notifications

Producers call `app/notifications.py::publish_notification(user, payload)`. It persists an inbox row and publishes on `notify:{user}`. Consumers: the WebSocket `/api/notifications/ws` (gateway role only; first message authenticates), REST `GET /api/notifications`, `GET /api/notifications/unread-count`, `POST /api/notifications/read-all`, `POST /api/notifications/{id}/read`, MCP `notifications_list`, CLI `agnes notifications`, plus Telegram, Slack and email channels.

## 6. Agent runtime

**Status.** Agent profiles: **Available** (`agent_profiles` defaults on; an operator kill switch, not editable in `/admin/server-config`). Cloud chat itself: **Admin turns on** (`chat.enabled` defaults off; the default provider is `kai-agent`); running an agent needs it. Inbound triggers: **Admin turns on** (`agents.inbound_triggers.enabled`; set up by your operator, not editable in `/admin/server-config`).

### Agent profiles

A named, scoped agent layered over its owner's own stack. Builder page `/agents`, CLI `agnes agent …`, management API under `/api/v1/agents` (`app/api/agents_admin.py`). Authentication differs per operation:

| Operation | Route | Accepted credential | Who |
|---|---|---|---|
| List agents | `GET /api/v1/agents` | session, or a user PAT (full- or stack-surface) | own and shared agents |
| Read one agent | `GET /api/v1/agents/{agent_id}` | session, or a user PAT (full- or stack-surface) | owner, grantee (read), admin (read) |
| Create | `POST /api/v1/agents` | interactive session only | any user |
| Update settings | `PUT /api/v1/agents/{agent_id}` | session, or a full-surface user PAT | owner |
| Replace scope grants | `PUT /api/v1/agents/{agent_id}/scope` | interactive session only | owner |
| Issue an agent PAT | `POST /api/v1/agents/{agent_id}/tokens` | interactive session only | owner; all four scope modes must be `selected` |
| Delete | `DELETE /api/v1/agents/{agent_id}` | interactive session only | owner; the default agent cannot be deleted |
| Admin delete | `DELETE /api/admin/agents/{agent_id}` (`app/api/admin_agents.py`) | admin | any agent except the default agent and platform (system-owned) agents |
| Admin revoke tokens | `POST /api/admin/agents/{agent_id}/revoke-tokens` | admin | any agent |

An agent PAT and every restricted principal are refused on all of the management routes above. A non-owner who is not an admin or grantee gets `404`, so an agent's existence is never leaked. An admin may read a foreign agent but gets `403` on changing it or issuing its token; the exceptions are a few admin-manageable system profiles. Session-only routes answer a PAT with `403 interactive_session_required`.

Effective authority = owner's grants ∩ agent scope, enforced on every request through a restricted `AgentPrincipal` (`app/auth/session_principal.py`, resolver `src/agent_scope_intersection.py::resolve_agent_authority`). The details, including the one exception, are in section 8.

### Chat turn lifecycle

```diagram
title: Chat turn (web chat)
kind: sequence
nodes: Browser; api/gateway; Coordination (Redis); ChatManager; Sandbox (runner + relay); Broker; LLM provider; Agnes REST/MCP (in-process)
edges: Browser -> api/gateway: POST /api/chat/sessions; api/gateway -> ChatManager: create session row; Browser -> api/gateway: POST /api/chat/sessions/{id}/ticket; api/gateway -> Coordination (Redis): single-use ticket (kv_set); Browser -> ChatManager: WS /api/chat/sessions/{id}/stream?ticket=&last_seq=; ChatManager -> Coordination (Redis): consume ticket, claim lease chat:{id}; ChatManager -> Sandbox (runner + relay): stage workspace, spawn, push broker tickets; Browser -> ChatManager: user_msg frame; Sandbox (runner + relay) -> Broker: POST /api/broker/anthropic (ticket); Broker -> LLM provider: model pin + budget check, real key injected; Sandbox (runner + relay) -> Broker: /api/broker/agnes-mcp or agnes-api (tool call); Broker -> Agnes REST/MCP (in-process): replay under fresh identity JWT, RBAC live; ChatManager -> Coordination (Redis): frames with seq into chat-out:{id}; ChatManager -> Browser: token, tool_call, tool_result, done
caption: The browser never talks to the sandbox; the sandbox never holds a credential; every tool call is replayed through Agnes's own routes as the session's identity.
```

1. `POST /api/chat/sessions` writes the `chat_sessions` row (RBAC and concurrency checks).
2. `POST /api/chat/sessions/{id}/ticket` stores a single-use WebSocket ticket in coordination.
3. The browser opens `WS /api/chat/sessions/{id}/stream?ticket=…&last_seq=N`. The `ChatManager` takes the routing lease `chat:{id}`, stages the workspace for the session's identity (RBAC-filtered `CLAUDE.md`, the user's stack plugins, corporate memory as `.claude/rules/km_*.md`, memory notes, the agent profile), spawns the sandbox and pushes broker tickets into the in-sandbox relay.
4. Client frame `user_msg` → message persisted → the runner calls the LLM through the broker.
5. Tool calls go through the broker to Agnes's own REST/MCP; approvals surface as `approval_request` frames and come back as `approval_decision`.
6. Frames get monotonic sequence numbers and go into `chat-out:{id}`; a reconnect with `last_seq` receives the gap or a full refresh.
7. After `done`: assistant message persisted, usage drained into session cost, artifacts harvested (clients fetch them; there is no artifact event in the stream).

Providers (`chat.provider`): `kai-agent` (default; an external turn engine, `app/chat/kai_engine_provider.py`) or `docker` (`app/chat/docker_provider.py` with the in-sandbox `app/chat/runner.py`).

### Broker and credential flow

```diagram
title: Broker and credential flow
kind: flow
nodes: ChatManager; Ticket store (chat_broker_tickets); Sandbox relay (loopback); Broker /api/broker/*; Agent policy (model pin, budget); Vault + config; LLM provider; Agnes app (in-process ASGI replay)
edges: ChatManager -> Ticket store: mint opaque tickets per scope (sha256 stored); ChatManager -> Sandbox relay: push tickets over stdin; Sandbox relay -> Broker /api/broker/*: request + ticket; Broker /api/broker/* -> Agent policy: check_model, check_budget; Broker /api/broker/* -> Vault + config: resolve real key; Broker /api/broker/* -> LLM provider: forward with key; Broker /api/broker/* -> Agnes app: agnes-api / agnes-mcp / agnes-foundation replay as minted identity
caption: The sandbox holds only revocable, scoped tickets; keys stay server-side and policy is checked before forwarding.
```

Broker routes (`app/api/broker.py`, prefix `/api/broker`): `/anthropic[/{subpath}]` (LLM), `/agnes-api`, `/agnes-mcp`, `/agnes-foundation` (an envelope replayed in-process against the same FastAPI app under a freshly minted identity JWT, so RBAC and access policies apply live), `/data-apps`, `/otlp/v1/{signal}`, plus a git broker. Tickets are random strings; only their sha256 is stored, TTL defaults to 3600 s, they are revoked on resume or kill. Policy (`app/api/broker_agent_policy.py`): a pinned model outside the allowed set → `403 model_not_allowed`; a spent monthly token budget → `429 budget_exhausted`.

Sandbox egress (`chat.docker_egress_mode`): `none` by default, `allowlist` through the fail-closed egress proxy, or `open` as an explicit operator choice.

### Agent run lifecycle

Every agent execution gets one row in `agent_runs` (Postgres only; vocabulary in `src/agent_runs.py`, repository `src/repositories/agent_runs_pg.py`). `trigger_kind` says what started it: `manual`, `chat`, `schedule`, `webhook` (inbound triggers and artifact watches), `api`. `delegation` is reserved: a delegated child session records no run today.

**States.** `queued` (opened at dispatch) → `running` (claimed) → one terminal state: `succeeded`, `failed`, `needs_attention` (an answer was produced, but the run auto-denied at least one tool call nobody could approve), `cancelled`. `needs_input` and `expired` are in the vocabulary and every read surface can show them, but at this commit no code path writes them. A finished run also gets an `end_reason` derived from its status and error (`completed`, `not_started`, `waiting_for_input`, `cancelled`, `timed_out`, `budget_exhausted`, `max_turns`, `context_exhausted`, `error`, `refused`, `interrupted`, `unknown`, …; full list `src/agent_runs.py::END_REASONS`).

**Two execution paths.** By default, a background API call, a schedule, a trigger or a watch enqueues an `agent_response` job on the agent lane (concurrency 4 per worker); the worker opens a headless session and waits for the answer, up to 30 minutes by default. With the switch `agent_job_durable_runs` on (default **off**, admin-editable, live; needs Postgres and chat on), the same producers create a durable `agent_run` job instead: the worker only dispatches the turn to a gateway and frees its slot, and the gateway hosting the session completes the job when the turn ends (`app/worker/kinds_agent_run.py`, `app/chat/agent_jobs.py`). Turn it on only once every gateway and worker runs a release that consumes `agent_run` jobs.

**Start deadline.** A queued run that has waited longer than `agents.run_start_deadline_seconds` (default 900 s, i.e. 15 minutes; `0` turns the check off; editable in `/admin/server-config`) since it was accepted is not started: the job fails with `start_deadline_passed`, and the run's `end_reason` is `not_started` (`app/chat/agent_start_deadline.py`). Both paths check it when the job is claimed; the durable path checks again after the session is created and kills that session.

**Cancel.** With the switch `agent_run_cancel` on (default **off**, admin-editable; Postgres): `POST /api/v1/agent-runs/{run_id}/cancel`, CLI `agnes agent run cancel <run_id>`, MCP `agent_run_cancel`. Allowed for the person who started the run, the agent's owner for runs under the owner's own permissions, and an admin; anyone else and any agent credential get `404 run_not_found`. Answers: `200 stopped` (never handed to a runner, closed), `202 requested` (a stop was signalled; reported confirmed only on evidence), `200 already_cancelled`, `409 run_already_finished`, `409 run_is_chat_turn` (use Stop in the conversation), `409 feature_disabled` while the switch is off.

**Records and transcripts.** `GET /api/v1/agents/{slug}/runs`, `…/runs/{run_id}`, `…/runs/{run_id}/transcript`; CLI `agnes agent runs <slug>`, `agnes agent run show <slug> <run_id> [--transcript]`; MCP `agent_runs`, `agent_run_get`, `agent_run_transcript`. On a shared agent, other people's runs come back with `content_withheld: true` and their transcripts answer `403 run_transcript_forbidden`.

**Concurrency caps.** Per person: `chat.concurrency_per_user` live sessions (default 3), counted against the identity the run executes as, so a schedule counts against its owner. A queued run that hits the cap fails with `concurrency_cap` and is not retried; a synchronous call answers `429 concurrency_cap`. Per gateway process, durable runs admit at most 8 active turns and defer the rest by 5 seconds. Per worker, the agent lane runs 4 jobs at once. Per agent, up to 20 schedules.

### How agents communicate

There is **no message bus** between agents. Agents coordinate through these explicit mechanisms, each with its own identity rule:

| Mechanism | Entry | Who it runs as |
|---|---|---|
| **Delegation** (mid-turn, depth 1) | in-sandbox tool `delegate_to_agent` → `POST /api/v1/agents/{slug}/delegate` `{"message": "..."}` → `ChatManager.handle_delegation` | the **original caller**, never either agent's owner |
| **Agent API** | `POST /api/v1/agents/{slug}/responses`, AG-UI sessions | the API caller (user PAT) or the agent itself (agent PAT, own agent only) |
| **Triggers** | `POST /api/v1/triggers/{trigger_id}/fire` (signed; verifiers `agnes`, `github`, `linear`) | the agent's owner |
| **Schedules** | `/api/v1/agents/{slug}/schedules`, swept by the scheduler via `POST /api/v1/agents/run-due` | the agent's owner |
| **Watches** | an artifact watch channel with `target_kind` `agent` starts a run of that agent on change (`src/artifacts/watches.py`; needs chat on) | an agent the channel's owner may run |
| **Outbound webhooks** | `/api/v1/agents/{slug}/webhooks`, events `job.completed`, `job.failed`, header `x-agnes-signature` (HMAC of the body) | — (delivery) |
| **Notifications** | `publish_notification` → `notify:{user}` | — (to people, not agents) |

Shared state (artifacts and their comments and decisions, corporate memory, data-app tables) is the asynchronous medium between them.

```diagram
title: Agent delegation
kind: sequence
nodes: Caller (user); Agent A session; Sandbox A; Delegation endpoint; ChatManager; Agent B child session
edges: Caller (user) -> Agent A session: message; Sandbox A -> Delegation endpoint: delegate_to_agent(slug=B, message); Delegation endpoint -> ChatManager: handle_delegation(caller identity); ChatManager -> Agent B child session: create_session(user=caller, agent=B, depth=1); Agent B child session -> ChatManager: answer; ChatManager -> Sandbox A: {status: ok|denied|degraded, answer}; Agent A session -> Caller (user): final answer
caption: B runs with B's scope intersected with the caller's grants; row-level policies bind to the caller; a child cannot delegate again.
```

Delegation guards: one delegation per turn, a child session cannot delegate (`delegation_depth`), the target must be an agent the caller may run (owned or granted through `ResourceType.AGENT`), budget and concurrency caps apply, and the call returns a status instead of raising. It is a sandbox-internal RPC by design: there is no CLI or MCP "delegate" command.

An agent PAT may call only its own agent: using it against another agent's `/responses` returns `403 agent_pat_wrong_agent`. Agent PATs are limited to `/api/v1/agents/`, `/api/v1/sessions/`, `/api/v1/jobs/` and a few wallet routes (`app/auth/pat_resolver.py`).

### When an unattended run needs a person

A run started by the agent API (one-shot or AG-UI session), a schedule, a trigger or a watch has `Surface.API`: no client that can show an approve/deny card is ever attached. `ChatManager._resolve_if_unattended` (`app/chat/manager.py`) answers such requests at once instead of waiting:

- **Approval request (`approval_request`).** If the agent's owner pre-approved the tool, the card is answered `allow`. Pre-approvals: `GET|PUT /api/v1/agents/{agent_id}/tool-approvals` (setting them needs an interactive session and the owner), CLI `agnes agent approvals list|set`, keys `tool:<id>`, `source:<id>`, `agnes:<tool>` (`app/chat/tool_approvals.py`). A pre-approval skips only the card; grants, mutating checks and the connection scope still apply. Plan approvals and artifact conversations are never auto-approved. Otherwise the request is denied with the decision `unattended`, the agent is told the action needs a person and that it should ask the caller to do it or to use a chat session, and an audit row `chat.approval_decision` is written. The turn goes on.
- **Question (`question_request`).** Answered `unattended` at once, with no answer; the agent continues without one. No run parks waiting for a reply today (`needs_input` is not written).
- **Outcome.** A run that would close `succeeded` after one or more auto-denials closes `needs_attention` instead, with `attention_reason` naming the count and the first denied tool. A run that already failed keeps `failed`.

**Where it surfaces.** On the run record for every trigger kind. Only for **schedule** runs that nobody started by hand (not Run now) and whose schedule still exists, a `failed` or `needs_attention` run also reaches the owner: the rail attention badge, the **Needs you** filter and panel on `/agents/schedules`, `GET /api/v1/agent-runs/attention` (`agnes agent runs --attention`), and one notification of kind `agent_schedule_attention` for the first asking run of that schedule (`app/services/agent_attention_notify.py`). Dismiss (`POST /api/v1/agent-runs/attention/acknowledge` or `…/runs/{run_id}/acknowledge`) or a later successful run of the schedule clears it. Trigger, watch and API runs are not in the badge and send no notification: read their run history, or subscribe an outbound webhook to `job.completed` / `job.failed`.

**Attended surfaces are different.** In web chat or Slack the request stays pending for up to `chat.approval_timeout_seconds` (default 300 s), so a browser that attaches in time (for example through Slack's "Continue on web") can answer it. On timeout the agent is told the person stepped away and ends its turn.

## 7. Integration surfaces

| Surface | Entry file(s) | Auth | Minimal call |
|---|---|---|---|
| REST | routers in `app/api/`, registered in `app/main.py`; reference at `/docs`, `docs/api-reference.md` | PAT (`Authorization: Bearer`) or session cookie + CSRF | `curl -H "Authorization: Bearer $PAT" https://<your-agnes>/api/v2/catalog` |
| Query | `app/api/query.py` | PAT | `curl -X POST -H "Authorization: Bearer $PAT" -H 'Content-Type: application/json' -d '{"sql":"SELECT 1","limit":10}' https://<your-agnes>/api/query` |
| MCP (Streamable HTTP) | `app/api/mcp_streamable.py`, tools in `app/api/mcp/foundation_tools.py` | OAuth 2.1 + PKCE, or a PAT as bearer | connector URL `https://<your-agnes>/api/mcp/http`; tools `catalog`, `schema`, `describe`, `query`, `whoami` |
| MCP (SSE) | `app/api/mcp_http.py` | PAT | `https://<your-agnes>/api/mcp/sse` with `Authorization: Bearer $PAT` |
| CLI | `cli/main.py`, `cli/commands/` | PAT (`AGNES_SERVER`, `AGNES_TOKEN`) | `agnes catalog`, `agnes query "SELECT …"`, `agnes pull` |
| Agent API | `app/api/agent_runtime.py` | user PAT or agent PAT | `curl -X POST -H "Authorization: Bearer $PAT" -H 'Content-Type: application/json' -d '{"input":"Summarize Q3","timeout_s":120}' https://<your-agnes>/api/v1/agents/<slug>/responses` |
| AG-UI SSE | `app/api/agent_sessions.py`, `app/api/agent_sse.py` | user PAT or agent PAT | see below |
| Webhooks in | `app/api/agent_triggers.py`, `app/api/jira_webhooks.py`, `app/api/slack.py` | signature per sender | `POST /api/v1/triggers/{trigger_id}/fire` |
| Webhooks out | `app/api/agent_webhooks.py`, `app/api/artifacts.py`, `app/chat/webhook_delivery.py` | HMAC header to the receiver | `POST /api/v1/agents/{slug}/webhooks`, `POST /api/artifacts/{id}/webhooks` |
| Connectors | `connectors/<name>/extractor.py` | upstream credential | produce `extract.duckdb` + `_meta` |
| Marketplace | `app/marketplace_server/` | PAT | `GET /marketplace.zip`, `/marketplace.git/*` |
| Artifacts | `app/api/artifacts.py`, `app/api/artifacts_reader.py`, `app/web/static/artifacts/agnes-artifact.js` | PAT / reader link | `agnes artifact create --html page.html --title "…"` |
| Data apps | `app/api/data_apps*.py`, `services/apps_runner/` | PAT; viewer identity headers | `agnes app create`, `PUT /api/data-apps/{slug}/tables/{table}` |

**Tokens.** Create a PAT at `/me/profile` → **Personal Authentication Tokens**, or with `POST /auth/tokens` (`app/api/tokens.py`; interactive session only; the token is returned once). `agnes auth token create --name ci --ttl 90d --raw` (max 365 days) calls the same route, so it works only where the CLI holds an interactive session; a PAT gets `403 interactive_session_required`. A PAT has a surface: `all` (the default for tokens you create) or `stack` (what `agnes auth login` stores). Session-only routes include token creation and the agent operations marked so in section 6; check the route's dependency before assuming a PAT works.

**REST.** Swagger at `/docs`, ReDoc at `/redoc`; the OpenAPI snapshot is CI-enforced. Add an endpoint as a new `APIRouter` in `app/api/<name>.py`, register it in `app/main.py`, gate it with `Depends(require_admin)` or `Depends(require_resource_access(ResourceType.X, "{path}"))`, and declare its audit posture.

**MCP.** Both transports serve the same foundation tools from one registry, and each tool calls REST over loopback with the caller's bearer, so RBAC is identical. Tool families include catalog/query, `agent_ask` + `agent_job_get`, `artifact_*`, `data_app_*`, `knowledge_search`, `notifications_list`, `admin_*`. Admins can also register upstream MCP servers (`/api/admin/mcp-sources`) in `passthrough` mode (tools served live) or `materialize` mode (results land as tables). `agnes mcp` runs a local stdio MCP server.

**AG-UI SSE (multi-turn agent sessions).**

```
SID=$(curl -s -X POST -H "Authorization: Bearer $PAT" \
  https://<your-agnes>/api/v1/agents/<slug>/sessions | jq -r .session_id)
curl -N -X POST -H "Authorization: Bearer $PAT" -H 'Content-Type: application/json' \
  -d '{"input":"hi"}' https://<your-agnes>/api/v1/sessions/$SID/messages
```

Events: `RUN_STARTED`, `TEXT_MESSAGE_CONTENT` (delta), `TEXT_MESSAGE_END`, `TOOL_CALL_START`, `TOOL_CALL_END`, `APPROVAL_REQUEST`, `QUESTION_REQUEST`, `RUN_FINISHED`, `RUN_ERROR`. Other routes: `GET /api/v1/sessions/{id}`, `POST …/cancel`, `POST …/approvals/{request_id}`, `POST …/questions/{request_id}`, `GET …/artifacts`. A second turn while one runs returns `409 turn_in_flight`; a client disconnect does not cancel the turn. `agnes chat <slug>` is a terminal client over the same API.

**Agent API, one shot.** `/responses` accepts `input`, `background`, `timeout_s`, `metadata` and `response_format` (`{"type": "json_schema", "schema": {…}}`), and an `Idempotency-Key` header. A long run degrades to a job you poll with `GET /api/v1/jobs/{job_id}` (MCP `agent_job_get`). CLI: `agnes agent ask <slug> "<prompt>"`.

**Artifacts** (**Admin turns on**, Postgres only). HTML or Markdown published on a dedicated reader host with versions, sharing, comments and webhooks. Create: `POST /api/artifacts` (`title`, `html` or `markdown`, `markdown_source`, `visibility`, `queries`, …) or `agnes artifact create --html … --markdown-source …`; MCP `artifact_create`. Live data: a version carries named SELECT queries; the page reads them with the injected helper — `Agnes.data(name)`, `Agnes.refresh()`, `Agnes.onData(cb)`, `Agnes.bind(el, name, key)` — and, when form responses are on, `Agnes.respond({title, body})`. Data mode `shared` runs as a service account and stores a snapshot; `viewer` runs as the reader, so access policies bind to them.

**Data apps** (**Admin turns on**). Flask, Dash or static apps in containers, reached only through the RBAC-checked proxy (`app/api/data_apps_proxy.py`), woken on request. Users open the app's own URL on an isolated subdomain (`data_apps.subdomain_base`); serving an app on the main origin is refused unless it is the in-chat preview or the operator explicitly allows same-origin serving. The app receives a signed `X-Agnes-Viewer` identity header; opt-in viewer mode adds a token whose queries run as owner ∩ viewer. App-owned tables: `PUT /api/data-apps/{slug}/tables/{table}`, `POST …/rows`, `DELETE`; MCP `data_app_table_*`; CLI `agnes app …`.

**Marketplace.** Admins register Claude Code marketplace git repos; a nightly job clones them; Agnes re-serves one RBAC-filtered marketplace at `GET /marketplace.zip` and `/marketplace.git/*`. Built-in plugins live in `src/_builtin_marketplace/plugins/`.

## 8. Security model

- **Groups and grants** (`docs/RBAC.md`): `user_groups` (system groups `Admin` — short-circuits every check — and `Everyone`), `user_group_members(user_id, group_id, source)` (source separates admin-added from IdP-synced members), `resource_grants(group, resource_type, resource_id)`. No hierarchy, no negative grants; access is the union over groups. Table visibility flows through data packages. Add a resource type by extending the `ResourceType` enum and registering a `ResourceTypeSpec` in `app/resource_types.py` — no migration.
- **Access policies** (**Admin turns on**, `access_policies.enabled`; `src/access_policy.py`): one SQL SELECT per table that never leaves the server (`remote` or `server_only`), substituted on every server-side read, with `$user_email`, `$user_id`, `$user_groups` bound to the caller.
- **Who sees what** — one model, five cases:
  - **Your own access.** The union of what your groups are granted: people → groups → grants. Artifacts can additionally be shared with named people (`artifact_user_grants`).
  - **An agent** (`AgentPrincipal`). Owner's current explicit grants ∩ the agent's scope, so it works within its owner's access and may be narrowed further. Never the Admin short-circuit, even when the owner is an admin. One exception: an item a *different* admin grants to the agent directly (`agent_scope.granted_by` ≠ owner) is the agent's own authority and may exceed what the owner holds. When the owner shares the agent (a `ResourceType.AGENT` grant), colleagues run it with the agent's owner-derived authority, while row-level access policies bind to the person actually asking (`caller_user_id` / `caller_email`), so each person sees their own rows. A delegated child session runs as the original caller.
  - **A shared chat** (`SessionPrincipal`, co-drive). The intersection of all live participants' grants (`chat_session_participants` with `left_at IS NULL`), never any one person's full set.
  - **A data app.** Owner mode (the default, "sharing is publication"): the container queries with the owner's token, so viewers see what the owner's access allows. Viewer mode (`data_identity = 'viewer'`, `DataAppViewerPrincipal`): owner ∩ viewer, row-level policies bind to the viewer, and no internal-table carve-out.
  - **Admin powers over agents.** Owners configure; an admin can read any agent, delete it and revoke its tokens (section 6).

  All restricted principals are rebuilt on every request; the JWT carries no grants, so a revoked grant takes effect on the next call.
- **Audit posture**: every route declares a cataloged audit action or an exempt reason (`src/audit_posture.py`, `src/audit_events.py`); writes go through `log_safe` and never fail the request; secrets never enter audit rows. Unified timeline: `GET /api/admin/activity`.
- **Sandbox and egress**: no credentials in the sandbox; Docker sandboxes run non-root with all capabilities dropped and resource limits; egress `none` by default. Data apps reach out only through their own egress proxy. Artifact pages run in a CSP sandbox and reach only the reader host. Outbound webhooks are HTTPS-only with resolve-and-pin SSRF protection. Trigger payloads are fenced as untrusted content before they reach a prompt.
- **Untrusted input playbook**: `.claude/skills/agnes-conventions/references/security.md` — quote SQL identifiers, sanitize markdown through the one sanitizer, sandbox Jinja, contain file paths, never put secrets on argv or in URLs.

## 9. Configuration

- **Settings**: `config/instance.yaml` plus an admin overlay in the state directory, deep-merged per leaf and re-read when the overlay changes. Code reads `get_value("section", "key", default=...)` (`app/instance_config.py`) inside the function that uses it, on every call. Admins edit at `/admin/server-config`; a new key is declared in `_KNOWN_FIELDS` in `app/api/admin.py`.
- **Switches**: `app/switches.py::SWITCHES` — name, config keys, kind, default, effect (live, restart, deploy). New user-visible features default off. See `docs/feature-flags.md`.
- **Secrets**: the vault, `system_secrets` rows named `<feature>/<name>`, Fernet-encrypted with `AGNES_VAULT_KEY`, read with `system_secrets_repo().get(...)` on every call (`None` = feature off), set through a write-only admin endpoint (template: `app/api/admin_slack_secrets.py`).
- **Tier 0 (environment)**, only values needed before the store opens: `DATA_DIR`/`STATE_DIR`/`CONFIG_DIR`, `DATABASE_URL`, `AGNES_VAULT_KEY`, `AGNES_OAUTH_ENC_KEY`, `AGNES_ROLE`/`AGNES_WORKER_LANES`, `AGNES_COORDINATION_BACKEND`/`AGNES_REDIS_URL`, `JWT_SECRET_KEY`/`SESSION_SECRET`, `AGNES_BOOTSTRAP_TOKEN`.
- Footgun: an environment variable that pins a value shadows the admin UI.

## 10. Hackathon starter

Each idea names the extension point, where to start reading, and the house rules that apply. Rules shorthand: **PG** = new app state is Postgres-only (Alembic + `_pg.py` repository + factory); **NC** = no comments in added code; **RC** = settings in the `instance.yaml` overlay, secrets in the vault, read per call, no new env var; **OP** = on-prem parity, no new cloud-provider service; **CL** = a `changelog.d/<slug>.md` fragment; **T** = tests for new logic (run only the impacted lane locally).

1. **A new data connector** (for example an HTTP API or an operational database).
   Extension point: the extract.duckdb contract. Start from `connectors/keboola/extractor.py` (batch pull) or `connectors/bigquery/extractor.py` (remote), `.claude/skills/agnes-connectors/SKILL.md`, `src/orchestrator.py` (read, do not change). Write `_meta` correctly and add a fixture test that asserts it. Rules: RC (upstream credentials in the vault), OP, NC, T, CL.

2. **An event-driven agent** (a GitHub or Linear event wakes an agent, which publishes a summary artifact and calls a webhook when done).
   Extension point: inbound triggers + outbound agent webhooks + artifacts, no core change needed. Start from `app/api/agent_triggers.py`, `src/agent_triggers.py` (`VERIFIERS`), `app/api/agent_webhooks.py`, `docs/agent-recipes/`. A new sender = a new verifier in `src/agent_triggers.py`. Rules: untrusted-input fencing stays, RC for any shared secret, NC, T, CL.

3. **A live dashboard with a feedback form** as an artifact.
   Extension point: artifact live data and forms. Start from `docs/artifacts.md`, the built-in `artifact-publisher` plugin skills, `app/web/static/artifacts/agnes-artifact.js` (`Agnes.data`, `Agnes.bind`, `Agnes.respond`). No server code required; if you extend the helper, keep it reaching only the reader host. Rules: viewer mode needs an approved live-data author; data settings change only through `ArtifactsService.set_data_settings`.

4. **A new capability across REST, CLI and MCP** (for example a "data quality check" resource).
   Extension point: an endpoint + CLI command + foundation MCP tool. Start from `app/api/` (any small router), `cli/commands/`, `app/api/mcp/foundation_tools.py`, `app/resource_types.py` if it needs its own grants, and the sync-map in `CONTRIBUTING.md`. Rules: PG, audit posture + catalog entry, API reference entry, smoke coverage, NC, RC, T, CL.

5. **An external client on the agent API** (an IDE extension, a chat-tool bot, a mobile client).
   Extension point: AG-UI SSE sessions and `/responses`, outside the repository. Start from `app/api/agent_sessions.py`, `app/api/agent_sse.py`, `docs/cli-chat-jsonl.md`, and `agnes chat` as a reference client. Use an agent PAT so the client can reach nothing beyond that agent's scope. Rules apply only if you change Agnes itself.

6. **A data app with write-back** (a planning or annotation tool whose edits become queryable tables).
   Extension point: hosted data apps + app-owned tables. Start from `.claude/rules/hosted-data-apps.md`, `src/data_apps/`, `app/api/data_apps_tables.py`, the built-in `data-app-builder` plugin. Rules: data apps reach the network only through their egress proxy; PG; NC; T; CL.

7. **A new background job** (for example a nightly digest that notifies owners).
   Extension point: a `JobKind` in `app/worker/kinds.py`, a lane choice, a scheduler row in `services/scheduler/__main__.py::build_jobs()`, notification via `publish_notification`. Rules: handlers are synchronous and idempotent (retries happen), PG for any new state, RC for the cadence and limits, NC, T, CL.

### Rules of the road for contributors

- **On-prem parity**: a new dependency on a cloud provider's own service needs approval first; use the portable seams.
- **No comments in code**: added lines carry no comments; the why goes in the PR description. Docstrings that become OpenAPI, MCP tool or `--help` text are fine.
- **Runtime-resolved config and secrets**: overlay key or switch for settings, vault row for secrets, read on every call; no new env var, Terraform variable or `.env` line.
- **Postgres-first**: no new DuckDB app-state repository or schema step; reach repositories only through `*_repo()` factories.
- **Existing code is not precedent**: a neighbour that breaks a rule is the thing to migrate, not the pattern to copy (`REVIEW.md` → Paved paths).
- **Web pages**: Jinja pages extend `base_page.html` or `base_ds.html` with `--ds-*` tokens; new pages are React (`web/`, `docs/frontend-spa.md`).
- **Changelog**: user-visible change → one `changelog.d/<slug>.md` fragment; never edit `CHANGELOG.md`.
- **Tests**: run only the impacted lane locally (`pytest tests/ connectors/ --lane impacted`); CI runs the rest. Never build the app per test — use the `shared_app` fixture.
- **No customer-specific content** in anything that ships in the image.
- **Glossary**: name user-visible concepts with the terms in `GLOSSARY.md`.

### Load this into your agent

Give your coding agent this page's Markdown source plus, from the repository: `CLAUDE.md`, `docs/c4/MODEL.md`, `REVIEW.md`, `CONTRIBUTING.md` (sync-map), the setup documents in section 0, and the skill for the area you touch (`.claude/skills/agnes-conventions/`, `agnes-connectors`, `agnes-rbac`, `agnes-orchestrator`). Tell it: "This page was checked against commit 9010741966; verify every path against the current code before using it, and follow the house rules in section 10."

<!-- checked against commit 9010741966 (2026-10-09). sources: docs/product/product-pages/REVISION-1.md; docs/product/product-pages/research/astra-review-1.md; docs/local-development.md; docs/QUICKSTART.md; docs/HEADLESS_USAGE.md; app/api/admin_agents.py (admin delete, revoke-tokens); app/auth/dependencies.py (require_session_token, require_session_or_user_pat); app/auth/access.py (require_agent_profiles_enabled); app/auth/session_principal.py; src/data_apps/identity.py; app/api/data_apps_proxy.py (same-origin refusal); connectors/jira/extract_init.py (query_mode local); cli/lib/pull.py (policy auto-snapshot); src/agent_runs.py (run statuses); app/resource_types.py (CHAT); app/user_docs/agents.md; app/user_docs/connect-your-tools.md; docs/product/product-pages/research/km-technical.md; docs/c4/MODEL.md (scripts/c4.py show worker); CLAUDE.md; app/roles.py; app/main.py (MCP mounts L3494-3548, marketplace L3727); app/startup_guards.py; deploy/caddy/Caddyfile.mtier; app/worker/runtime.py (lanes L174-222); app/worker/registry.py; app/worker/kinds.py; app/worker/wakeup.py; src/repositories/jobs_pg.py; app/api/jobs.py; app/coordination/base.py; app/notifications.py; app/api/notifications_inbox.py; app/api/notifications_ws.py; app/switches.py (chat, data_apps, artifacts, agent_profiles, agent_inbound_triggers, access_policies); app/chat/config.py; app/chat/manager.py (handle_delegation L7731); app/api/agent_delegation.py; app/api/agent_runtime.py (responses L501, agent_pat_wrong_agent, jobs L2575); app/api/agent_sessions.py; app/api/agent_sse.py; app/api/agent_triggers.py (public /api/v1/triggers); src/agent_triggers.py; app/api/agent_schedules.py (run-due); app/api/agent_webhooks.py; app/chat/webhook_delivery.py; app/api/agents_admin.py; app/auth/pat_resolver.py; app/auth/access.py; src/agent_scope_intersection.py; app/api/broker.py; app/api/broker_agent_policy.py; src/repositories/ticket.py; app/api/query.py; app/api/v2_catalog.py; app/api/sync.py; app/api/data.py; app/api/tokens.py; cli/commands/tokens.py; cli/commands/agent.py; cli/commands/artifact.py; cli/commands/admin_jobs.py; cli/main.py; app/api/mcp_http.py; app/api/mcp/foundation_tools.py; app/api/artifacts.py; app/web/static/artifacts/agnes-artifact.js; src/artifacts/watches.py; app/api/data_apps_tables.py; app/marketplace_server/router.py; services/scheduler/__main__.py; migrations/; app/chat/agent_start_deadline.py; app/worker/kinds_agent_run.py; app/chat/agent_jobs.py; app/chat/agent_job_turns.py; app/chat/agent_run_close.py; src/repositories/agent_runs_pg.py; app/chat/tool_approvals.py; app/api/agent_tool_approvals.py; app/chat/runner.py (unattended copy); app/services/agent_attention_notify.py -->
