caddy = container "Caddy" "TLS termination, security headers and the reverse proxy, started by the tls compose profile. While it runs it is the only listener the network reaches, because the TLS overlay publishes the app's port 8000 on the host loopback only, for the host telemetry collector; a plain-HTTP instance without it serves clients straight from the app on port 8000, with no Caddy headers or Caddy-served downloads. In a role split it routes the surfaces that need a chat manager or one process (chat, notifications, Slack, Teams, the agent session API, the legacy MCP SSE transport) to the gateway and everything else to the api, choosing among several api replicas the one with the fewest requests in flight; forward_auth to /check-access guards parquet downloads." "Caddy" {
    tags "Infrastructure"
}

spa = container "Web SPA" "React app running in the browser for every path web/pages marks spa: true, plus the Space map entry the Artifacts reader host links; built into the image and served by the api's SPA shell." "React, TypeScript, Vite" {
    !include ../l3/spa/components.dsl
}

api = container "role: api" "REST routers, server-rendered pages and the MCP servers. Every router is mounted in every role; a request resolves its caller to a principal and is re-checked at every read and write." "Python, FastAPI, Uvicorn" {
    !include ../l3/api/components.dsl
}

gateway = container "role: gateway" "Live chat and agent sessions: per-conversation executors, the turn pump, streamed frames and the Slack and voice surfaces. ChatManager exists only where the role includes gateway." "Python, FastAPI, Uvicorn" {
    !include ../l3/gateway/components.dsl
}

worker = container "role: worker" "Durable jobs with lease and heartbeat: the data path (connectors, orchestrator, distribution mirror), the document path and content and analytics jobs. Runs inside the app service and, with only the extraction lane, as the extraction-worker service. Some api requests also rebuild a single source." "Python, FastAPI, Uvicorn" {
    !include ../l3/worker/components.dsl
}

documentOcrRunner = container "Optional document OCR runner" "Isolated Docling CPU service for instance-local OCR requests. The same offline runner can process an operator-staged PDF batch with CUDA when provisioned on a GPU host. It receives PDF bytes and requested pages, and has no source credentials or publication authority." "Python, Docling.rs, ONNX Runtime" {
    tags "Infrastructure"
}

scheduler = container "Scheduler" "No database of its own: calls /api/admin/run-* and other REST endpoints on offset cadences with a bearer token over the compose network, reads its rows from the instance.yaml overlay and keeps only its last-run timestamps on the data disk." "Python" {
    tags "Infrastructure"
}

migrate = container "Schema migrator" "One-shot container of the Postgres overlay that runs python -m app.db_migrate (alembic upgrade to every head) before the app and scheduler start." "Alembic" {
    tags "Infrastructure"
}

stateApplier = container "DB backend state applier" "Host systemd timer, every 30 s, shipped in the image under scripts/ops: brings the Postgres side-car up or down to match the target flag and, for a backend-switch job an admin queued, stops the app, runs scripts.db_state_migrator in a one-off container (Alembic upgrade, backup, copy, row-count verify, instance.yaml flip) and recreates app and scheduler." "bash, systemd" {
    tags "Infrastructure"
}

hostCollector = container "Host telemetry collector" "Opt-in OpenTelemetry Collector the customer-instance module installs as a host systemd service next to the Datadog agent (otel_collector_enabled): host, container, app, Postgres, HTTP/TLS-check and heartbeat metrics plus the compose containers' and host jobs' logs, masked before they leave the host, sent to the operator's OTLP backend." "OpenTelemetry Collector, systemd" {
    tags "Infrastructure"
}

dbBackupJobs = container "Database backup jobs" "Host systemd timers shipped by the customer-instance module: a daily Postgres dump with a quick restore check, a scheduled full restore into a scratch database, and a 5-minute timer applying the schedules from instance.yaml; the full restore outcome stays in root-only /var/lib/agnes-db-backup on the boot disk" "Bash, systemd" {
    tags "Infrastructure"
}

dataMigrate = container "DuckDB-to-Postgres copy" "One-shot container of the Postgres overlay that runs after the schema migrator on every boot: copies the frozen DuckDB app state into Postgres once, records a completion marker next to system.duckdb, and exits cleanly when there is no DuckDB file." "Python" {
    tags "Infrastructure"
}

oneShotExtract = container "One-shot extract" "Operator-run container behind the compose extract profile (docker compose --profile extract run extract): runs the Keboola extractor's standalone entry point over the registered keboola rows, then one SyncOrchestrator rebuild, outside the job queue." "Python" {
    tags "Infrastructure"
}

appsRunner = container "apps-runner" "The only container with the Docker socket mounted (host-side tooling such as the state applier drives Docker from the host): creates, wakes, sleeps and removes chat sandboxes and data-app containers under an image allowlist, with a workflow agent step's own network and egress proxy, and serves the E2B-compatible sandbox gateway for kai-agent. An optional shared host memory reserve serializes admissions across native sandboxes, local engine sandboxes and data apps, counting paused allocations and refusing unbounded or over-budget work. Data-app containers get fixed mounts (their config directory and a cache volume); chat-sandbox mounts are chosen by the gateway per spawn and limited only by a deny-prefix list and a mount cap. No RBAC of its own: it trusts the shared X-Runner-Token on /apps and /sandboxes and the X-API-KEY gateway key on /e2b." "Python" {
    tags "Infrastructure"
}

egressProxy = container "egress-proxy" "Fail-closed CONNECT allowlist for docker-provider chat sandboxes in allowlist egress mode; refuses private and loopback ranges, and the sandbox reaches Agnes itself directly." "Python" {
    tags "Infrastructure"
}

dataAppsEgressProxy = container "dataapps-egress-proxy" "A second instance of the egress-proxy image on the data-apps network: any public host, private ranges and metadata endpoints refused, fail-closed when down." "Python" {
    tags "Infrastructure"
}

renderBrowser = container "Render browser" "One disposable container per render job from the Agnes image, which carries Chromium and Playwright, so nothing is built or pulled at render time. Sits alone on an internal network created for the job, with a read-only root, no capabilities, no mounts, CPU, memory, PID and tmpfs limits from render.browser_* and a hard lifetime; every navigation, redirect and subresource goes through the job's render egress proxy. Prints screenshots and load findings, or for read aloud the page's visible text blocks, and exits." "Docker, Chromium" {
    tags "Ephemeral"
}

renderEgressProxy = container "Render egress proxy" "One disposable instance of the egress-proxy code (the apps-runner's own image) per render job, on the job's internal network and Docker's default bridge. A URL job gets the instance's sandbox egress allowlist with private, loopback and metadata addresses refused; an artifact job gets the reader host and the reader origin's port only. Metadata endpoints are always refused. Killed after the job's timeout plus a minute at the latest." "Python" {
    tags "Ephemeral"
}

previewBrowser = container "Preview browser" "One long-lived container per apps-runner from the Agnes image that photographs artifact versions without a picture of their own, one after another. Its main process only sleeps; each screenshot runs the render driver as a new process with its own Chromium (docker exec under a hard timeout), with the render browser's read-only root, dropped capabilities, tmpfs and CPU, memory and PID limits, on its own internal network. Thrown away after any problem, after render.previews.recycle_after_renders screenshots or recycle_after_minutes, and started again on the next screenshot." "Docker, Chromium" {
    tags "Infrastructure"
}

previewEgressProxy = container "Preview egress proxy" "A long-lived instance of the egress-proxy code (the apps-runner's own image) for the preview browser, on its internal network and Docker's default bridge, allowing only the reader host and the reader origin's port. Created and thrown away together with the preview browser." "Python" {
    tags "Infrastructure"
}

stepEgressProxy = container "Workflow step egress proxy" "One disposable instance of the egress-proxy code (the apps-runner's own image) per workflow agent step, created before the step's sandbox starts. The sandbox sits alone on the step's own internal network and every connection it makes, Agnes API and MCP calls included, goes through this proxy, which also joins the sandbox owner network. It answers only clients from the step's network and lets through only the hosts the step's profile lists (at most 20, the same limit the workflow validator enforces) on ports 80 and 443, with private, loopback and metadata addresses refused, plus the Agnes server's own host and port. Each tunnel must open with a TLS server name equal to the host it was opened for (plain bytes only to the Agnes address), and each plain request's Host header must name its host, so an allowed name cannot front another site. When its lease ends (the step's max_run_minutes from the step session's start, two hours by default, never more than 24 hours) it refuses everything and closes open connections. Removed with the sandbox; one of the same instance whose sandbox is gone is swept when the next step network is created." "Python" {
    tags "Ephemeral"
}

computersRunner = container "computers-runner" "The only container that talks to the host's Incus socket, in the computers compose profile: creates, starts, hibernates, resets and removes the owner Computers (a virtual machine or system container per owner, each with a home volume and the owner's shared directory), runs agent sessions inside them detached from itself, so they outlive a sidecar restart, with a frame stream and stdin, lists and writes files under /work and /home/agent, and relays the computer's screen (noVNC) and agent API. Reports readiness from the guest agent, strips the runner token from relayed requests, and confines shares to the data directory's users folder. No RBAC of its own: it trusts the shared X-Runner-Token." "Python" {
    tags "Infrastructure"
}

computersHost = container "Computers host setup" "scripts/ops/agnes-computers-host.sh, run by every auto-upgrade tick while features.computers_enabled is on: installs and prepares Incus, keeps the egress rules and the computers sidecar, and builds the agnes-computer image in a detached background process when none fits the running release and cloud-init.yaml (not when computers.image pins one), then deletes the older image of that flavour." "bash, Incus CLI" {
    tags "Infrastructure"
}

computer = container "Computer" "Owned by a person and shared by their agents by default, with more only up to computers.max_per_owner (default 1): an Incus virtual machine or system container from the agnes-computer image with Docker, a desktop and browser, and the in-sandbox runner executing the owner's agent sessions as the agent user. Persistent: its home volume survives hibernation and Reset; Remove deletes it. Holds no model credential: model calls go through the broker." "Incus" {
    tags "Ephemeral"
}

telegramBot = container "Telegram bot" "Long-poll bot under one telegram-poll lease: verification codes, /status and notification dispatch. It relays no chat." "Python" {
    tags "Infrastructure"
}

sandbox = container "Chat sandbox" "One per chat or agent session with the caller's stack materialized (skills, data, CLAUDE.md, memory), holding no model credential: model calls go through the broker. Under the docker provider its runner selects the Claude Code or Copilot SDK engine, keeps executor state on the session mount, and applies the same approval and question gates. An enabled unpinned Copilot turn can request a different Model Tier for its next call without replaying business tools; the broker chooses the permitted actual model. An optional fixed lightweight conversation contract uses a separate model ticket, retains native adaptive history and asks the broker for disabled physical thinking without inline tier changes. Fast conversations open scoped HTTP MCP on demand and register concrete discovered tools through the existing approval gate. The runner and relay use an internal network: no egress in docker_egress_mode none (the default), egress only through the egress proxy in allowlist mode, unrestricted in open mode, never to the cloud metadata server. A workflow agent step's sandbox instead sits alone on an internal network of its own and reaches everything, Agnes included, through its step egress proxy. Under the default kai-agent provider the engine drives it on a non-internal network or as an E2B microVM, with direct internet egress." "Docker" {
    tags "Ephemeral"
}

sandboxMetadataGuard = container "Sandbox metadata guard" "Short-lived container from the chat sandbox image, one per docker-provider sandbox start: runs as root with only NET_ADMIN inside the sandbox's network namespace, installs blackhole routes for the cloud metadata addresses over netlink, checks that they hold, then releases the sandbox's gate so its runner starts. The sandbox is removed when it fails." "Python" {
    tags "Ephemeral"
}

fetchSqlRunner = container "Artifact fetch SQL runner" "Short-lived Python child process, one per artifact live-data run over MCP fetches: started by the api with a minimal environment, its own session and resource limits (address space, CPU to the deadline, no file writes), loads the fetched rows into a fresh in-memory DuckDB with external access off and its configuration locked, runs the artifact's SELECT queries one after another and exits; killed with its process group at the deadline. Fails closed when the limits cannot be applied." "Python, DuckDB" {
    tags "Ephemeral"
}

readAloudEngine = container "Read-aloud voice engine" "zonos3-server, a C++ binary built into the image from Zyphra's ZONOS3 (MIT code, Apache-2.0 model weights): one child process per artifact-read-aloud-render job, at most one per instance (a file lock in DATA_DIR), started by the worker at low CPU priority, listening on 127.0.0.1 only. It loads the ZONOS3-Mini model from DATA_DIR/read_aloud/models, takes each part's text with the voice's reference codes over HTTP, returns WAV, and is stopped when the job ends." "C++, ggml" {
    tags "Ephemeral"
}

sheetEngineWorker = container "Sheet engine worker" "Short-lived Python child process, one per Sheet operation (create, import, apply, read, render): started by the api with a minimal environment in its own session and a private working directory, held to the Sheet limits (address space sheet_calc_memory_mb, CPU sheet_calc_seconds, file size and open files), runs the IronCalc engine on the workbook and inputs it is handed as files, writes its result there and exits; its process group is killed at the deadline." "Python, IronCalc" {
    tags "Ephemeral"
}

kaiAgent = container "kai-agent engine" "External turn engine deployed next to Agnes and the default chat provider: its own agent loop and conversation store, calling back into Agnes with scoped tickets. services/kai_engine_stub is a development stand-in." "Node.js, external image" {
    tags "Infrastructure"
}

dataApp = container "Hosted data app" "Analyst-authored Flask, Dash or static app next to the data, reached only through the api's RBAC-checked /apps/<slug> proxy; wakes on request and sleeps when idle. Its jobs run as one-off containers of the same image and isolation, on a schedule or by hand, with no ports. Its only route out is its egress proxy." "Docker" {
    tags "Ephemeral"
}

coordination = container "Coordination backend" "Leases, pub/sub, streams, TTL keys and counters behind one contract. A default instance is one app process on the in-process implementation, with no Redis; in-process coordination is process-local. Redis is used only by the opt-in shapes whose processes must share it: the extraction worker lane and the mtier role-split profile, the one shipped shape with more than one web process. Job leases are not here: they live in the jobs table." "in-process | Redis" {
    tags "Infrastructure"
}

appState = container "App state" "Users, groups, grants, table_registry, jobs, chat, knowledge, semantic models, agents, tokens, artifacts (with receipts of text edits and media conversions, composed version parts and look locks) and audit_log. Postgres is required for any role split; the DuckDB backend is frozen." "PostgreSQL | DuckDB" {
    tags "Datastore"
}

extracts = container "Extracts tree" "/data/extracts/<source>/extract.duckdb plus data/*.parquet: the distribution artifact and the rollback truth for both analytics backends. Written by the worker's connectors and by a few api requests (Jira webhook, collections ingest, MCP source materialization, data-app tables)." "Filesystem" {
    tags "Datastore"
}

analytics = container "Analytics plane" "legacy: a file rebuilt and swapped in atomically; ducklake: catalog in Postgres (required for any role split; a single process may fall back to a DuckDB-file catalog), per-source copy-ingest, readers hold one attach and get MVCC snapshots." "DuckDB | DuckLake" {
    tags "Datastore"
}

stateDisk = container "Instance data disk" "DATA_DIR outside the extracts tree: the instance.yaml overlay and .env overlay, chat workspaces, uploaded sessions and CLAUDE.local.md, marketplace clones, Store entities, collection files, packaged knowledge data-app repositories and a private immutable CLI wheel cache." "Filesystem" {
    tags "Datastore"
}

nativeRuntimeHost = container "Native runtime host operations" "Operator-invoked portable migration with quiescence, verified backups, complete workspace import and controlled provider reconciliation. An explicitly migrated dedicated host restores its pinned topology through a boot service and root-controlled records; ordinary instances retain their existing startup and upgrade path." "Python, systemd, Docker CLI" {
    tags "Infrastructure"
}
