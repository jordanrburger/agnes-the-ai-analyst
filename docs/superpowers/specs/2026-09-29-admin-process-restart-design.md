# Admin-triggered restart of Agnes's own processes

Status: implemented with this spec (2026-09-29).

## Problem

Two recoveries on a customer instance (2026-09-26..29) waited on someone with
VM or fleet access (`keboola/agnes-fleet`), although nothing about them needed
host privilege:

1. **Scheduler rows are read once.** `services/scheduler/__main__.py::run`
   calls `build_jobs()` once before its loop, so a save to
   `extraction.schedule`, `session_analysis.*`, `support.retry_interval` (and
   anything else feeding `build_jobs()`) registers nothing until the scheduler
   restarts. `/admin/server-config` says so (`sections_effect: restart`, PR
   #2953 for `extraction`), but the admin cannot act on it.
2. **A hung handler holds a lane until the process dies.** Two
   `corpus-extraction-shard` jobs hung inside one file each, kept heartbeating
   (the heartbeat is an asyncio task, the handler a thread), and every later
   crawl refused to start (`connectors/sharepoint/crawler.py::_shard_children_still_live`
   → `_PreviousRunStillDraining`). PR #3029 makes "Cancel run" cascade to the
   shard jobs, but Python cannot kill a thread: the lane slot stays occupied
   until the worker process restarts.

Both are "restart one of Agnes's own processes", which an instance admin
should be able to do from the admin UI and the CLI.

## What restarts processes today

Every Agnes process runs as PID 1 of its own container with a restart policy
that restarts it when it exits on its own:

| Process | Where | Command | Restart policy |
|---|---|---|---|
| `app` (roles `all`) | `docker-compose.yml` | `uvicorn app.main:app` (image `CMD`, no init) | `unless-stopped` |
| `scheduler` | `docker-compose.yml` | `python -m services.scheduler` | `unless-stopped` |
| `extraction-worker` (role `worker`, lane `extraction`) | `docker-compose.yml`, VM overlay `docker-compose.extraction.yml` (startup script) | uvicorn | `unless-stopped` (inherited) |
| `api1`/`api2`/`gateway`/`worker` | `docker-compose.mtier.yml` | uvicorn (`extends: app`) | `unless-stopped` (inherited) |

`unless-stopped` restarts a container whose main process exits with any code,
unless an operator stopped it. The container is not stopped by the process
exiting on its own, so a process that exits is brought back by Docker, with
the same image, env and volumes, the same way a crash is. Kubernetes'
default `restartPolicy: Always` behaves the same. The VM's watchdog
(`infra/modules/customer-instance/files/agnes-watchdog.sh`) reports every
`RestartCount` increase as `RESTARTS[<container>]`, so an admin restart is
visible on the host too (as an informational alert, which is correct: a
process did restart).

## Options considered

**(a) Cooperative restart signal, answered by a clean self-exit.** The API
records a restart request; each process polls for requests addressed to it
and, on a match, shuts itself down gracefully; the container's restart policy
brings it back. The API process gets no new privilege: it writes one row.

**(b) The `services/apps_runner` sidecar**, which alone holds the Docker
socket. It could `docker restart <container>`. Rejected: it is deployed only
when data apps, docker chat or the kai sandbox gateway is on, so most
instances do not run it; its API is token-gated but deliberately dumb and
container-name-agnostic, so teaching it to restart *Agnes's own* containers
widens the Docker-socket blast radius from "the app containers it created" to
"the control plane", and it would need the compose project's container names,
which differ between S-tier and m-tier.

**(c) A host-side unit** (a systemd path/timer on the VM that watches a flag
file on `/data` and runs `docker compose restart`). Rejected for now: it only
works on the Terraform-module VM (not compose on a laptop, not Kubernetes),
it reaches customer VMs only when the fleet adopts a new infra tag, and it
still needs a flag written by the app.

**Chosen: (a).** It works on every deployment shape whose supervisor restarts
an exited process, needs no infra change, and the only new capability given to
the API process is "insert a row".

## Design

### Signal: a Postgres table, polled

`process_restart_requests` (Postgres-only, Alembic `0174`, A3 ratchet):

| column | |
|---|---|
| `id` | `BIGSERIAL` — monotonic, the "generation" every process compares against |
| `target` | `scheduler` \| `worker` \| `api` \| `gateway` |
| `lane` | nullable; only with `target=worker`: `heavy` \| `light` \| `extraction` |
| `requested_by` | the admin's user id |
| `requested_at` | `now()` (database clock — no skew between hosts) |
| `acks` | `JSONB` list of `{process_id, roles, lanes, outcome, at}` appended by each process that answered |

Why a table, not the coordination backend: the in-memory backend is
per-process, so it cannot reach the scheduler or a second container on the
default single-process deployment, and Redis is ephemeral (`--save ""`), so a
request would vanish on a Redis restart. The table is also the history the
admin UI shows. On the frozen DuckDB app-state backend the feature fails clean
(`501 requires_postgres_backend`) — a DuckDB instance is single-process by
construction (`app/startup_guards.py`), and its operator restarts with
`docker compose restart`.

**App processes** (api/gateway/worker, any combination) run one
`process-restart-watch` task from the lifespan, next to the canary. At start it
reads `max(id)` as its baseline — any request older than the process is
already satisfied by the process having started. Every 10 s it reads rows with
`id > baseline`, and for the first that matches it, acks and restarts.
Non-matching rows advance the baseline.

A process **matches** a request when:

- `target` is one of the process's active roles (`app.roles.active_roles()`;
  the single-process `all` has all three), and
- `lane` is unset, or the process is a worker running that lane
  (`app.worker.runtime.selected_lanes()`).

So on a single-process instance `worker`, `api` and `gateway` all restart the
one `app` process, and `worker` + `lane=extraction` restarts only the
`extraction-worker` container when one runs.

**The scheduler** is a DB-less HTTP clock (it reaches the app only through
`API_URL` with `SCHEDULER_API_TOKEN`), so it polls
`GET /api/admin/processes/restart-signal?target=scheduler&after=<baseline>`
once per tick (default 30 s). It takes its baseline *before* `build_jobs()`,
so a save followed by a restart request can never be read by a scheduler that
then ignores the request. If the API is unreachable at boot, the first
successful poll sets the baseline — but first honours the newest scheduler
request if no scheduler has acked it and it is no older than this process
(120 s clock-skew tolerance), so a request made during the outage is not
swallowed. When a newer
request exists it acks through
`POST /api/admin/processes/restarts/{id}/ack` and exits.

### How a process restarts itself

- **uvicorn processes**: `os.kill(os.getpid(), SIGTERM)` — the exact signal
  `docker stop` sends — so the existing graceful path runs unchanged: uvicorn
  stops accepting, finishes in-flight requests (including the one that asked,
  when this process is a target), the lifespan shutdown pauses chat sandboxes
  and drains the worker (`AGNES_WORKER_DRAIN_TIMEOUT_S`, default 45 s:
  handlers that finish are finalized with their own `lease_token`, the rest
  are abandoned to lease expiry). uvicorn then re-raises SIGTERM, so the
  process ends with status 143 without joining a handler thread that never
  returns — which is what frees the lane in the motivating incident. A daemon
  backstop calls `os._exit(75)` if the graceful path itself has not finished
  after `drain timeout + 15 s` (60 s by default, the containers'
  `stop_grace_period`): under `docker stop` a SIGKILL would arrive then, and a
  self-exit has none coming. Forked conversion children die with the
  container's PID 1. All three behaviours were checked against real uvicorn
  while building this (clean exit, a hung executor thread, a stalled lifespan
  shutdown).
- **scheduler**: stops its tick loop, waits up to 30 s for in-flight job
  calls, records the start time of any still running as their `last_run` (the
  app is already executing them; re-firing on boot would duplicate work), then
  `os._exit(75)` — non-zero, so an `on-failure` policy restarts it too. Its
  60 s startup grace applies on the way back up, as after any restart.

Net effect, seen from inside the process: identical to
`docker compose restart <service>`.

### Safety

- **Supervisor check.** A process restarts only when it can tell something
  will start it again: it is PID 1, i.e. the main process of its container
  (every Agnes image runs its process as PID 1 with no init), whose exit the
  restart policy answers. Otherwise it acks with outcome
  `skipped_unsupervised` and keeps running — `uvicorn` on a laptop, or a test
  run, is never stopped by a button. The UI shows the outcome per process.
- **Never mid-response.** The request handler only inserts a row and answers
  `202`. Restarting is always done later by the target's own watcher, through
  uvicorn's graceful shutdown, which completes in-flight requests — including
  the one that asked, when the API process is itself a target.
- **Cooldown.** One request per `(target, lane)` per 120 s; a second one is
  `429 restart_cooldown` with `Retry-After`. The check and the insert run under
  one transaction-scoped advisory lock, so two concurrent clicks cannot both
  pass. There is no loop to protect against: a process honours only requests
  newer than its own start.
- **Admin only.** `require_admin` on every route; the scheduler's synthetic
  admin reaches the signal and ack routes the same way it reaches every other
  scheduler route.
- **Audit.** `process.restart.request` (written by the handler through
  `log_safe`, with `target`, `lane`, `request_id`) and
  `process.restart.ack` (the scheduler's ack). App processes record their ack
  in the row, not the audit log — they are not acting for a user and the row
  already names the requester. The list and signal reads are
  `exempt:ui_support` / `exempt:noise` (no data content; the signal is a
  30 s poll).
- **Confirm step.** The web control opens a confirm dialog naming what
  restarts, and, when the target includes the process serving the page, that
  the page will be unavailable for up to about a minute. The CLI asks unless
  `--yes`.
- **Draining** is the existing shutdown drain, not a new one. Its limits are
  documented, not hidden: a job abandoned mid-flight is re-claimed after its
  lease expires if attempts remain, so for a hung job the order is
  *Cancel run* (PR #3029) first, then restart the worker.

### Role-split versus single-process

| Target | Single-process (`all`) | Role-split (m-tier, or `app` + `extraction-worker`) |
|---|---|---|
| `scheduler` | the scheduler container | same |
| `worker` | the `app` process — web UI down while it restarts | every worker process; with `lane`, only those running it |
| `api` | the `app` process | every `api` replica, within one poll interval of each other |
| `gateway` | the `app` process | the gateway (chat sessions pause and resume, as on a deploy) |

The response to the request says whether the process that served it is a
target (`affects_serving_process`) so the UI can warn before and explain after.

### Surfaces

| Surface | |
|---|---|
| `POST /api/admin/processes/restart` | `{target, lane?}` → `202 {request, affects_serving_process}` |
| `GET /api/admin/processes/restarts` | recent requests with acks + this process's roles/lanes |
| `GET /api/admin/processes/restart-signal` | scheduler poll: `{latest_id, pending}` |
| `POST /api/admin/processes/restarts/{id}/ack` | scheduler ack |
| CLI | `agnes admin process restart <target> [--lane] [--yes] [--json]`, `agnes admin process restarts [--limit] [--json]` |
| Web | "Processes" card on `/admin/server-config`; after a save whose effect is `restart`, the banner offers "Restart scheduler now" (or the API) for the sections that need it |
| MCP | none — `_EXEMPT` in the triple-surface guard: an operator recovery action, never an agent's |

`POST /api/admin/server-config` gains `restart_targets` (which processes a
`restart`-effect section needs bounced — `scheduler` for
`session_analysis`/`support`/`extraction`, `api` for `chat`/`auth`/`server`/
`corporate_memory`, both for `data_source`, `scheduler` for `acl_sync`, whose
`interval_hours` switch is restart-effect; `telegram` has none this feature
can restart). The page offers a button per target. When the page's process
serves every role, api/gateway collapse into one "Restart the app" button,
but a `worker` target stays a worker restart so it also reaches a dedicated
extraction worker beside the all-role app.

## Out of scope

- Restarting the Telegram/Slack bot, `apps-runner`, Postgres, Redis or Caddy.
- Rolling (one-replica-at-a-time) API restarts.
- Hot-reloading the scheduler's `build_jobs()` without a restart — worth doing,
  and it would retire the `restart` classification of the scheduler-fed
  sections, but it is a separate change to the scheduler's loop.
