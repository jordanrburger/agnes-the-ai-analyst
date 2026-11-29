# Load testing a live instance

Three scripts under [`../scripts/stress/`](../scripts/stress/) measure what a room full
of people actually experiences: provision throwaway identities, drive them through a
journey over the same WebSocket a browser uses, and capture the server-side evidence the
dashboards cannot see. A fourth loads the session telemetry receiver
([OTLP ingest load](#otlp-ingest-load)), and a campaign harness around it measures a
production shape under a realistic mix ([OTLP capacity campaign](#otlp-capacity-campaign)).

```
provision.py   N identities + a group + its grants, and the teardown that revokes them
runner.py      N concurrent virtual users through a journey, one JSONL row per phase
watch.py       live container logs + cgroup CPU throttling over SSH, and the abort
otlp_ingest.py open-loop OTLP logs/traces load at a target rate, one JSONL row per 10 s
campaign/      OTLP + heavy queries + MCP streams + optional restart on a production shape
```

The journey is a YAML file you supply, so nothing here carries a question, a corpus or a
customer — point it at any instance.

## Why the client half is the point

An instance's own metrics can say the host was idle and the database was bored while
every person in the room stared at a blank screen. Time to first frame is only
measurable from the client, and it is the number that decides whether a demo goes well.

Three timings per turn, and they answer different questions — conflating them is the
single easiest way to misread a run:

| | what it measures |
|---|---|
| `ready_ms` | the manager seated your socket. **Not** the sandbox becoming usable — the spawn path returns without awaiting the runner, so this lands under a second even on a cold session and carries no information about spawn cost. |
| `first_activity_ms` | the agent's first frame of any kind (tool call, token, message). **The blank-screen wait, and the only timing containing the sandbox spawn.** Use this as the latency metric. |
| `first_token_ms` | the first token of prose. On a turn that searches before it speaks, this trails `first_activity` by however long the tool work took — so it tracks the *question's* depth as much as the system's speed. Never read it as latency. |
| `done_ms` | the whole turn. Dominated by how many tools the agent chose to call; not a load indicator. |

A run measured with `first_token_ms` will report a follow-up turn as five times slower
than a cold one and conclude the wrong thing.

## Provisioning identities

`provision.py` prefers **service accounts** — they need no login provider, they can never
hold an interactive session, they can never join Admin, and deactivating one revokes
every PAT it holds in a single call.

```bash
export AGNES_ADMIN_TOKEN="$(cat /path/to/token)"

python scripts/stress/provision.py create \
    --base-url https://<host> --count 20 --state /path/identities.json
```

The admin token must be an **interactive session JWT** (the browser's `access_token`
cookie), not a PAT: minting a durable credential is session-token-only by design. It is
read from `$AGNES_ADMIN_TOKEN` or `--admin-token-file` and is **deliberately not
accepted as a command-line value** — argv is readable by every process on the host for
as long as the call runs, and this is the one credential that can mint others.

On a build without the service-account route, `--identity-kind user` creates ordinary
password users instead. Read the trade-off before using it: these accounts *can* sign in.
The script narrows the exposure — addresses land in a `.invalid` domain (RFC 2606, no
mail, and it can never appear in an SSO allowlist), the password exists only inside the
function that mints the PAT and is never stored, and nothing is emailed: an admin-set
password is refused by `/auth/token` until rotated, so the script signs in once through
`/auth/password/login/web`, takes the reset token from its redirect and chooses the final
password through `/auth/password/reset/confirm`. These calls and `/auth/token` are paced
under the endpoints' own rate limits.

The state file holds raw PATs. It is written `0600` and never echoed.

### Grants are not isolation

A new identity joins `Everyone` automatically, so it inherits whatever `Everyone` can
reach — on a populated instance that is the real corpus. The dedicated group is an
explicit, revocable membership set, **not** a boundary. Which means:

> **An active load identity is an account with live access to production data.** Teardown
> deactivating them is the security step, not housekeeping. Run it even when a run aborts.

```bash
python scripts/stress/provision.py teardown \
    --base-url https://<host> --state /path/identities.json \
    --purge-identities --purge-group

python scripts/stress/provision.py verify \
    --base-url https://<host> --identity-kind user
```

`--purge-group` deletes the group **only if this run created it**. A group adopted by
name is left alone, grants and all: reusing one across a ramp is convenient, but the id
in the state file may belong to somebody else.

`verify` re-reads the server's own listing rather than the state file, so it also catches
an identity an interrupted earlier run left behind.

## The journey

```yaml
name: example
steps:
  - {phase: dashboard,      kind: http, method: GET, path: /}
  - {phase: catalog,        kind: http, method: GET, path: /catalog}
  - {phase: session_create, kind: chat_open, surface: web}
  - {phase: turn_cold,      kind: turn, text: "a question that needs retrieval"}
  - {phase: turn_warm,      kind: turn, text: "a follow-up"}
  - {phase: detach,         kind: ws_close}
  - {phase: idle,           kind: sleep, seconds: 90}   # > idle_grace_seconds
  - {phase: reattach,       kind: chat_reopen}
  - {phase: turn_resumed,   kind: turn, text: "one more"}
  - {phase: close,          kind: ws_close}
```

Step kinds: `http`, `chat_open`, `chat_reopen`, `turn`, `ws_close`, `sleep`.

The three-turn shape exists to produce three different `first_activity_ms` numbers from
one journey — cold spawn, warm follow-up on the same socket, and a resume after the
sandbox has paused. The idle must exceed `chat.idle_grace_seconds` (default 60 s) or the
last turn measures a warm one again.

## Running a wave

One invocation is **one** concurrency step. A ramp is several invocations with a look at
the results in between; that pause is the whole value of ramping.

```bash
python scripts/stress/runner.py \
    --base-url https://<host> \
    --identities /path/identities.json \
    --journey /path/journey.yaml \
    --users 20 --stagger 30 --step-label ramp20 \
    --abort-file /path/ABORT \
    --out /path/ramp20.jsonl --verbose
```

`--stagger` spreads the cohort's starts over that many seconds. It matters more than it
looks: **the constraint a load test finds is usually the arrival rate, not the user
count.** Keep it constant across a ramp or the waves are not comparable.

Output is JSONL (one row per phase) plus `<out>.manifest.json` carrying the run's UTC
window — use that window to scope dashboard queries to the wave.

`--dry-run` validates the journey and the identity count without touching the network.

### Reading the results

- **The output file must not already exist.** The manifest summarises only the rows the
  current invocation produced, so appending to a previous run would leave the data and
  its summary describing different things, with nothing in either saying so.
- **The tokens are bound to the host they were minted for.** A state file naming a
  different instance is refused rather than presented to it (`--allow-host-mismatch`
  overrides, deliberately awkwardly).
- **A journey that reached its last step is not a success.** A failed turn is recorded
  and the journey walks on, so `outcomes[].completed` is false whenever any phase
  errored. Check `summary.errors`, never the wall clock alone.
- **`seq_gap` must be 0.** Non-zero means frames were dropped between server and client.
- **Cross-talk is checked on the frame envelope** (`id = "{chat_id}:{seq}"`), not on
  answer text, so it holds for real questions with no injected marker.
- Error names are assigned where the evidence exists: `concurrency_cap`,
  `budget_exhausted`, `chat_access_denied`, `chat_disabled`, `pool_exhausted`,
  `frame_error`, `first_token_timeout`, `turn_timeout`, `stream_broken`, `truncated`.

## Watching the server

Two things a load run needs that no dashboard provides.

**The application log.** A connection-pool exhaustion (`QueuePool limit of size N
overflow M`) is a ceiling *inside* one process: the database never looks busy and the
host never looks loaded, so the only place it is ever stated is the app's own log.

**CPU throttling, fresh.** A container against its `cpus:` cap is throttled by the kernel
long before any host metric moves — and the quota is enforced **per 100 ms period, not
per minute**, so a container can average a third of its cap for a minute while being
throttled solid for a second inside it. A metrics backend sampling every 60 s cannot see
that burst. This reads the cgroup's own `cpu.stat` once a second.

```bash
python scripts/stress/watch.py \
    --ssh "<ssh command prefix taking a remote command as its last argument>" \
    --service app \
    --out-dir /path/run-dir \
    --warn-throttle 0.25 --abort-throttle 0.80 --abort-consecutive 10 \
    --abort-file /path/ABORT --duration 2700
```

`--ssh` is the command prefix (`ssh host`, `gcloud compute ssh … --command`, anything
that takes a remote command last), so the deployment's coordinates stay in your shell and
out of this repo. `--service` is repeatable — **watch every service that can hold the
evidence.** An agent-engine failure is stated in the engine's log, not the app's.

The streams reconnect on their own, resuming the log from the last timestamp received
rather than from the live tail — the gap during a disconnect is exactly where a
saturation event hides. A tunnel that drops mid-wave otherwise takes the rest of that
wave's record with it, and it will drop. If a stream cannot be reopened at all, the
watcher says so loudly and exits non-zero: a run whose capture died must not be
mistaken for a clean one.

### The abort

The abort is a file: `watch.py` writes it, `runner.py --abort-file` sees it between steps
and stops starting new work. Never inside a turn — cutting a turn mid-stream would record
a truncation the server never caused; the point is to stop *adding* load. A stale abort
file refuses to start a run.

Set the throttle threshold from a measurement, not a guess: sample the idle baseline and
a single-user run first, then put the abort several times above the longest sustained
run a single user produces.

Deliberately **two** levels, because a ramp exists to *find* saturation: `--warn-throttle`
prints and never stops; `--abort-throttle` stops. A `QueuePool` line aborts by default —
once seen, more load only repeats it.

## OTLP ingest load

`otlp_ingest.py` measures the session telemetry receiver (`POST /api/otlp/v1/logs` and
`/traces`) the way Claude Code's OpenTelemetry exporter loads it: OTLP http/protobuf
bodies that take the real ingest path and land as sessions. Only ever against a
disposable test instance; `--base-url` must be an origin only (no path, query or
credentials); the script refuses any host other than `localhost`
unless `--i-know-this-is-not-production` is given,
requires `--allow-host` to equal the target host, and waits 5 s after printing the
target.

**Tokens.** Each virtual user sends with a telemetry token, the same kind
`agnes telemetry enable` mints through `POST /auth/tokens/telemetry`. Mint them for
throwaway person accounts on the test instance with `provision.py`:

```bash
export AGNES_ADMIN_TOKEN="$(cat /path/to/admin-session-jwt)"
python scripts/stress/provision.py create \
    --base-url https://<test-host> --identity-kind user --token-kind telemetry \
    --count 20 --state /path/otlp-identities.json
```

Person accounts rather than service accounts: a service account's token takes the
shared-credential ingest path (ownership from the batch's e-mail claims), which is not
what an analyst's machine exercises. The state file is the `--tokens` input; a text
file with one token per line also works. Tokens are never printed. With more
`--virtual-users` than tokens, tokens are shared round-robin (one person, several
sessions).

**Teardown, in this order.** With store-first ingest (`otlp_store_first`) a `200`
only means the batch is in the inbox, and the drain discards rows whose account no
longer exists, so purging right after a saturated run corrupts the server-side
measurements:

1. `provision.py teardown --state ...` deactivates the accounts. Their tokens stop
   working but are only suspended: reactivating an account revives its telemetry
   token, which has no expiry.
2. Wait until `GET /api/admin/telemetry/ingest` reports no pending rows, and capture
   the server-side measurements.
3. `provision.py teardown --state ... --purge-identities --purge-group` deletes the
   accounts, which revokes their tokens.

**A ramp.** One invocation can hold several steps; each runs for `--step-seconds`
at its rate in requests per minute:

```bash
python scripts/stress/otlp_ingest.py \
    --base-url https://<test-host> --allow-host <test-host> \
    --i-know-this-is-not-production \
    --tokens /path/otlp-identities.json --virtual-users 200 \
    --steps 1900,3800,5700 --step-seconds 300 \
    --out /path/otlp-ramp.jsonl
```

Every flag can also come from `--profile` (JSON or YAML, flag names with
underscores); the command line wins.

- **Open loop.** Arrivals are scheduled by the clock (`--arrival poisson` or
  `uniform`), whatever the server answers. An arrival that finds `--max-in-flight`
  requests open is dropped and counted as `dropped_at_cap`, and `schedule_lag_max_ms`
  shows a client that fell behind, so a saturated client is visible, not hidden.
- **Retries like the exporter.** With `--retry` (default) a `429`/`502`/`503`/`504`
  is retried, honouring `Retry-After`, with backoff from 1 s by 1.5x up to 5 s, at
  most `--max-attempts` 5 within `--retry-budget-seconds` 25
  (`OTEL_EXPORTER_OTLP_TIMEOUT`), a wall-clock deadline over every attempt and wait;
  then the batch is lost. Attempts and batches are
  counted separately: delivered first try, delivered after retry, lost (with the
  reason), dropped at cap.
- **Payloads.** Sessions of `user_prompt`, `api_request`, `assistant_response`,
  `tool_result` log events and `claude_code.tool`, `tool.execution`, `llm_request`
  and `interaction` spans, with increasing `event.sequence` and timestamps, the
  resource and scope names of a captured Claude Code export, `X-Agnes-Folder`, and
  tool ids shared between a session's logs and traces as the real exporter sends
  them (at most `--max-untraced-tools` per virtual user wait for their trace; the
  run row counts what overflowed). Body size is drawn per signal from
  `--logs-body-quantiles` / `--traces-body-quantiles`, `quantile:bytes` knots joined
  log-linearly, so a heavy tail can be expressed. The defaults and the
  `--logs-share` of 0.553 were measured on a busy instance (10 minutes of
  traffic): p50, p90, p95, p99 and max are measured, the 0 and 0.1 knots are
  assumed (the median mirrored against p90), and the knot just below p99 is fitted
  so the mean matches the measured one. Records per batch follow the size
  (`--bytes-per-record`, capped at `--max-records` 512, the OpenTelemetry batch
  processor's default, plus the `interaction` spans that close finished turns in a
  traces batch), so a large body is many records rather than padding. `--gzip` is off by default, as the
  exporter compresses only with `OTEL_EXPORTER_OTLP_COMPRESSION=gzip`.
- **Output.** JSONL: one `window` row per `--window-seconds` (attempts, batches,
  status counts, `503` reasons from the body, `Retry-After` values, latency
  p50/p95/p99/max, in-flight max, lost and dropped batches, target and achieved
  rate; an attempt counts in the window it was sent in, its answer in the window it
  arrived in; empty windows are written too, windows after the last step are
  `phase: drain`, and the last window carries its real length), then a `run` row and
  one `step_summary` row per step; the same per-step table is printed. A step
  summary counts the batches that arrived in that step, wherever their attempts and
  answers landed in time, so a retry or a slow answer that crosses into the next
  step stays with its batch's step while the window rows place it by time. Window
  latencies are exact; step latencies come from 1 % log buckets, so a step
  percentile is the bucket's upper bound, at most 1 % above the true value, except
  that anything under 0.01 ms reports as 0.01 ms (`latency_ms.exact` says which).
  Each step runs for exactly its configured length: a client that falls so far
  behind that a step's arrivals are still due at its end skips them and counts them
  as `scheduler_dropped`. The run row carries a fresh `run_id`; session, trace, tool
  and message ids are drawn from it, so a repeat with the same `--seed` keeps the
  arrival schedule (and, when nothing is dropped at the cap or by the scheduler,
  the payload sequence) but lands as new sessions (the server keeps an already-stored
  event key and skips the insert and the projection work, so reused ids would make
  a repeat cheaper than the first run).
- **Verdict.** Every attempt ends in an HTTP status or a label: `read_timeout` and
  `deadline_awaiting_response` (the request was sent and the attempt's share of the
  export deadline ran out waiting for the answer) are receiver timeouts;
  `write_timeout`, `pool_timeout` and `deadline_before_response` (the deadline ran
  out while waiting for a connection or uploading) are client-side timeouts;
  connection resets and other transport failures keep their httpx name. Per window
  and step: `refused_share` is `429`/`503` over HTTP answers; `timeout_share` is
  receiver timeouts over finished attempts; `unserved_share` is every finished
  attempt without a `2xx` (refusals, other `5xx`, receiver timeouts, resets) over
  finished attempts, client-side timeouts excluded; `client_timeout_share` reports
  those apart. A step is `client_limited` (`CLIENT-LIMITED` in the table) when
  arrivals were dropped at the cap or by the scheduler, or `client_timeout_share`
  exceeds `--max-client-timeout-share` (0.1 %). The exit code is `3` when the run is
  not a receiver measurement: any `3xx`, any `4xx` other than `429`, a connect error
  or connect timeout (`--connect-timeout`, 5 s), no HTTP answer at all (including a
  run that sent nothing), a client-side error such as a bad token, or a
  client-limited step. Otherwise it is `2` when a step's `refused_share` or
  `unserved_share` exceeds `--max-refused-share`, else `0`. Ctrl-C (or SIGTERM) stops new arrivals, cancels open
  requests and counts their batches as `interrupted`, writes the remaining windows,
  then the run and step-summary rows with `interrupted: true`, and exits `130`;
  before the first request it exits `130` with no rows, and a signal while the
  final rows are being written is ignored so they complete.
- **Server side.** `GET /api/admin/telemetry/health` and
  `GET /api/admin/telemetry/ingest` show what landed and what waits in the inbox;
  requests carry the user agent `agnes-otlp-loadgen/1` (`--user-agent`), so access
  logs and the rejected-token ledger tell them apart from real exporters.

## OTLP capacity campaign

`otlp_ingest.py` alone answers "how many OTLP requests a minute does this receiver
take". A capacity verdict for a production shape needs more: the api replicas busy
with the CPU an analyst population spends, the in-flight MCP streams that pin
connections to replicas, and, for a change to restarts or routing, a replica restart
in the middle of the load. The campaign harness under
[`../scripts/stress/campaign/`](../scripts/stress/campaign/) runs that mix on a pair of
disposable hosts and collects three independent records of every run.

```
replica_overlay.py       compose overlay: N single-process api replicas, gateway, workers,
                         redis, Caddy least_conn plus the separate MCP stream pool
concurrent_load.py       heavy-queries (CPU-heavy /api/query, open loop) and mcp-streams
                         (held GET /api/mcp/http streams, reopened after a random wait)
container_sampler.py     on the target: per-container cgroup CPU, throttling, memory, OOM
                         and restarts, plus Caddy's per-upstream in-flight counts
caddy_log.py             non-2xx answers from the Caddy log, per line or per minute
analyze_run.py           one JSON summary per run directory
campaign/env.sh          the connection settings every campaign script reads
campaign/prepare.sh      copy the tools, build the generator venv, reshape the target
campaign/provision.sh    create, deactivate and purge the load identities
campaign/run.sh          one run: streams, OTLP, heavy queries, optional restart, collect
campaign/on_target/*.sh  run on the target as root: setup and restore, switches, the
                         admin session token, admin API calls, ledger dump, health polls
```

Only ever against disposable instances, and one campaign at a time per host pair:
`run.sh` takes a lock directory on the generator (released only by the run that owns
it, after collection) and refuses to start while another run holds it. Each run also
reserves `runs/<name>` on the generator and `<state dir>/runs/<name>` on the target and
refuses a name used before. Every script refuses to start with a required setting missing; nothing in the
repository names a host.

### Provision the target and the generator

Two hosts, in the same region and different zones:

- **Target**: an instance big enough for the shape under test, with its own Postgres
  app-state (`docker-compose.postgres.yml` or a variant defining `postgres`, `migrate`
  and `data-migrate` in `COMPOSE_FILE`: every service the overlay adds waits for those
  jobs and gets the app-state `DATABASE_URL`). The reference campaigns used an `n2-standard-16` with 10 api replicas.
  Start it as an ordinary single-container instance with nothing that adds load or cost
  of its own: no release channel or auto-upgrade (the build is pinned by `prepare.sh`),
  no chat or model access, no metrics agent.
- **Generator**: a separate VM (the reference campaigns used an `e2-standard-8`) with
  Python 3.11+ and outbound HTTPS to the target. If it was created from the same
  instance module, stop its own Agnes containers first so they do not compete for CPU.

On Keboola's fleet both are ordinary instance definitions in agnes-fleet: see the
`chore(instances)` pull requests keboola/agnes-fleet#876, #895 and #898 for a target
and generator pair (`release_channel = "none"`, `auto_upgrade = false`, no Vertex, no
Datadog agent, `capacity_reservation` on the target) and the follow-up pull requests
that removed them. Outside the fleet any two VMs with Docker and SSH work.

### Configure

Copy `campaign/stress.env.example` outside the repository, fill it in and export it
(`set -a; . /path/stress.env; set +a`). The connection settings:

| Variable | Meaning |
|---|---|
| `STRESS_TARGET_SSH`, `STRESS_GENERATOR_SSH` | command prefix that runs a remote command given as its last argument (`ssh host`, `gcloud compute ssh … --command`), as in `watch.py --ssh`; stdin must reach the remote command |
| `STRESS_TARGET_HOST` | the target's public host name, without a port; must equal `DOMAIN` in the target's `.env` |
| `STRESS_TARGET_APP_DIR` | the compose directory on the target (`/opt/agnes` on a VM) |
| `STRESS_TARGET_STATE_DIR` | a root-only directory on the target for the backup of the original files, the admin session token and the samplers' output |
| `STRESS_REMOTE_DIR` | work directory under the login home on both hosts (a plain name) |
| `STRESS_RUNS_DIR` | local directory that receives one subdirectory per run |

`prepare.sh` also needs `STRESS_IMAGE_REPO`, `STRESS_REPLICAS`, `STRESS_DATA_MOUNT`
(`/data:/data` on a VM with the host-mount overlay, `data:/data` with the named volume),
`STRESS_REDIS_IMAGE` (from a registry the target may pull from),
`STRESS_PG_MAX_CONNECTIONS` (for all replicas together; only the host-mount Postgres
overlay reads it, and setup fails when `SHOW max_connections` is lower) and
`STRESS_ADMIN_TOKEN_HOURS`;
`provision.sh create` needs `STRESS_TELEMETRY_IDENTITIES` and `STRESS_PAT_IDENTITIES`.

### Prepare

```bash
scripts/stress/campaign/prepare.sh <image-tag> otlp_store_first otlp_grouped_drain telemetry_health
scripts/stress/campaign/provision.sh create
```

`prepare.sh <tag> [switch ...]`:

1. Copies `otlp_ingest.py`, `provision.py` and `concurrent_load.py` to the generator
   and installs httpx, PyYAML, opentelemetry-proto and protobuf there in a venv, pinned
   to the versions in `uv.lock`.
2. Copies the target scripts, `container_sampler.py`, `caddy_log.py` and the overlay
   from `replica_overlay.py` to the target, and runs `on_target/setup_target.sh`: backs up
   `.env`, `Caddyfile`, the compose files and the instance overlay once (staged, then
   marked complete), pulls `<repo>:<tag>`, installs that
   image's compose files and Caddyfile (the one with the stream pool), sets
   `AGNES_IMAGE_REPO`, `AGNES_TAG`, Redis coordination and `AGNES_PG_MAX_CONNECTIONS`,
   adds the overlay to `COMPOSE_FILE`, removes the standalone app container, brings the
   stack up with `--profile tls` and turns on the named switches.
   The saved instance overlay (`instance.yaml`) lets restoring put the original switch
   values back.
3. Mints a short-lived admin session token for the seed admin inside the api container
   (`on_target/mint_admin.sh`, written `0600` to the state directory, never printed) and
   fails unless `/api/health` answers 200 within 30 tries 10 s apart (each try may
   wait up to 10 s).

`provision.sh create` copies that token to the generator through a local `0600`
temporary file for the length of the call (both copies are removed when it exits, also
on failure) and creates two sets of identities with `provision.py`: person accounts with
telemetry tokens (`telemetry.json`, the OTLP senders, prefix `stresstele`) and service
accounts with PATs (`pats.json`, the heavy queries and MCP streams, prefix `stresspat`).
Any failing `provision.py` call makes the script fail. Every use of the admin token
(prepare, provision, the health poller, admin API calls) first checks that
`STRESS_TARGET_HOST` is the target's own `DOMAIN` from its `.env`, so a configuration
left pointing at another instance never receives this target's token.

### Run

```bash
scripts/stress/campaign/run.sh steady-a 3750 2100
scripts/stress/campaign/run.sh restart-admin-a 3750 1800 admin:api@480
scripts/stress/campaign/run.sh restart-one-a 3750 2520 container:api3@720
```

`run.sh <name> <otlp-per-minute> <load-seconds> [restart]` starts a Caddy log follower
(so log rotation cannot drop the early minutes), the container sampler and the health
poller on the target and checks that they run and the poller got a valid answer, opens the MCP
streams and waits until the generator reports all of them open with a 2xx answer
(read from a tick at most a minute old; `STRESS_STREAM_WAIT_SECONDS`, 180, then the
run aborts), starts the OTLP generator for
warm-up plus load seconds (a multiple of 60, the window length) and the heavy queries for
the same time. The restart is `none` (default), `container:<service>@<s>` (`docker compose
restart` of one service) or `admin:<target>@<s>` (`POST /api/admin/processes/restart`,
what an admin's **Restart processes** does), `<s>` seconds after the warm-up (at least
240 s after it and 240 s before the end of a load of at least 480 s; a steady run needs
300 s; when the launches have overrun the restart time by more than 30 s the run aborts,
and the restart time used is the one in the timeline, so both comparison
windows hold whole generator windows; numbers without leading zeros); a refused
restart (a non-2xx answer such as the cooldown's 429, or a failed compose restart) aborts
the run, and an accepted one records its request id. After the load it stops the side
load, waits for the generator's exit status and for in-flight work to settle, and
collects everything into `$STRESS_RUNS_DIR/<name>/`, then writes `analysis.json`. Run
names must be new. Ctrl-C stops this run's generators and target monitors. `run.sh`
exits with `otlp_ingest.py`'s own exit code when that is not 0 (`2` over the refusal
threshold, `3` not a receiver measurement), else non-zero when the analysis is
incomplete.

Tunables, from the environment, with the reference campaigns' values as defaults:
`STRESS_WARMUP_SECONDS` 120, `STRESS_VIRTUAL_USERS` 250, `STRESS_BYTES_PER_RECORD`
4000, `STRESS_STREAMS` 600 (0 turns them off), `STRESS_HEAVY_RATE` 330 per minute (0
turns them off), `STRESS_HEAVY_ROWS` 100,000,000, `STRESS_SAMPLER_SECONDS` 10 (at most 30),
`STRESS_HEALTH_SECONDS` 60, `STRESS_SETTLE_SECONDS` 90, `STRESS_STREAM_WAIT_SECONDS`
180, `STRESS_DETACH_SECONDS` 20 (how long a detaching remote start may take). The first line of `timeline.txt` records the
values a run used.

**Calibrate the mix before trusting a verdict.** The heavy queries stand in for the CPU
real traffic spends on the replicas; size them from the production instance's per-replica
CPU (the reference mix put each 1-CPU replica at about 0.68 cores and ~45 % of CFS periods
throttled). The stream count matters as much: post-restart refusals under the old routing
reproduced with 60 streams per replica and not with 40.

### What each record measures

Three records of the same run, because each one misses something the others see:

| Record | File | Sees | Misses |
|---|---|---|---|
| Client | `otlp.jsonl`, `heavy.jsonl`, `mcp.jsonl` | what a sender experiences: every status, latency, retries, lost batches, timeouts, stream drops | where a failure came from |
| Caddy log | `caddy-non200.txt`, `caddy-summary.txt` | every non-2xx answer on `/api/otlp` and `/api/query` (detail file), including the 502/503 Caddy writes itself when no replica takes the request, and all access entries per minute (summary totals) | which process wrote an error |
| Outcome ledger | `ledger.csv` (`otlp_outcome_minutes`) | the application's own verdict per minute and replica: accepted, busy, client gone, slot wait | requests that never reached a replica |

Beside them: `sampler.jsonl` (container CPU, throttling, memory, OOM, restarts, Caddy
in-flight per upstream), `health.jsonl` and `health-1h.json` (drain lag, sessions behind,
failed drain jobs, slot utilisation, the store-first inbox's pending rows, oldest
pending age and failed rows), `replica-status.txt`, `containers-before.txt` /
`containers-after.txt` (including the OOM count from `dmesg`), `upstreams-before.json`,
`replicas.txt` (container to host name, the ledger's replica key), and for an admin
restart `restarts.json` and `restart-log.txt` (each replica's restart and wait lines).

### Reading the results

`analyze_run.py <run-dir> ...` prints one JSON object per run. Load minutes are the whole
minutes after warm-up; with a restart they split into the ten minutes before the restart
minute and every minute from it, without one into the first and last 15 minutes.

- **Refused share comes from the ledger** (`ledger_*.refused_pct`, `worst_minute_pct`),
  counted as telemetry health counts it: busy, database unavailable, inbox full, client
  gone, too large, undecodable; `failed` is reported apart. Hold it against the target for
  the whole run and for the worst minute.
- **Then look for what the ledger cannot see**: `caddy.gateway_errors_by_minute` counts
  the 502/503/504 access-log answers per path class in the load minutes. A refusal the application wrote is
  in both records, so OTLP 5xx well in excess of the ledger's refusals and failures
  around the same minutes are a reason to read `caddy-non200.txt` and Caddy's error
  lines: a cluster in the restart minute usually means replicas left the pool together,
  and isolated 503s with an empty body and `Retry-After: 1` look like Caddy's error page
  on `/api/otlp`. The per-minute counts alone do not prove which process wrote a
  response.
- **Client-side loss is not server-side loss**: `gen_*.lost_batches` counts batches the
  client never saw delivered after the exporter's retries. The ledger's
  `client_gone_stored` and `client_gone_lost` count requests where the receiver itself
  saw the client leave, stored or not (`client_gone_lost` also counts handlers cancelled
  by a shutdown, so it rises during a restart without any client leaving); an answer lost after the receiver recorded
  `accepted` shows in neither. Which client-lost batches landed can only be settled by
  matching batch identities against the stored events. `gen_step_summary.batches` splits delivery into
  first try, after retry, lost, dropped at the cap and dropped by the scheduler. A step marked
  `client_limited` measured the generator, not the target.
- **Latency must not grow with time**: compare `gen_before` with `gen_after` (p95 and p99
  minute medians and maxima) and `heavy_before` with `heavy_after`.
- **No hidden damage**: `containers.*` shows OOM kills and observed restarts (0 outside
  the planned restart; counters are summed per container lifetime, so a restarted
  replica's CPU is not double-counted (the time between its last sample and the restart
  is lost, so cores are a sampled estimate), but an OOM kill just before a restart can be
  missed, so
  `oom_kill_events` is a lower bound: check `containers-after.txt` and `dmesg` when a
  replica restarted unplanned; a run without a planned restart is incomplete when an
  api replica was seen not running), cores and throttled share per replica, memory growth;
  `drain` shows whether ingest kept up: the inbox (`inbox_pending_rows_max`,
  `inbox_oldest_pending_age_s_max`, `inbox_failed_rows_max`) for store-first ingest, the
  projection (`behind_any` false, no failed jobs), and no `failed_polls` (health) or
  `inbox_failed_polls` (ingest status).
- **`complete` must be true** (ledger rows, generator windows in every comparison
  window and its summary, the Caddy summary, container samples, valid health and inbox
  polls, sampler rows covering the load for every running measured container with
  readable cgroup counters, OTLP access entries in the Caddy summary for every load
  minute, heavy-query minutes with successful queries for at least 90 % of
  the load, MCP stream ticks covering the whole load with at least 95 % of the configured
  streams open until the restart (`open_ok_min_in_load` shows the drop after it), and
  for an admin restart of `api` a `restarting` acknowledgement from as many processes as
  the compose set has api replicas, for any other target at least one; `restart_acks`
  lists them all) and `t0_source` should be `generator`. Generator windows
  run on the generator's clock, so a comparison window uses only the generator windows
  wholly inside its minutes.
- **After a restart**: `replica_share_after_pct` shows how quickly the restarted replicas
  took their share again; `restart_acks` (for the accepted request id only) and
  `restart_log` show whether replicas restarted together or one after another.

Repeat each variant at least twice and compare like with like: the same build line, the
same mix, the same restart minute.

### Reference results

From the campaigns that sized the OTLP receiver for a production instance (10
single-process api replicas at 1 CPU / 6 GiB, gateway, worker 3 CPU, worker-light,
Redis, Postgres app-state, Caddy `least_conn` with the separate MCP stream pool,
`otlp_store_first` and `otlp_grouped_drain` on), each with 250 virtual users on 100
telemetry tokens, 4,000 bytes per record, 330 heavy queries a minute and 600 MCP streams:

| Run | Load minutes | Refused (ledger) | Caddy 503 on OTLP | Lost batches | OTLP p95 / p99 (minute medians) | Heavy p50 / p95 |
|---|---|---|---|---|---|---|
| 3,750/min steady, two runs | 34 each | 0 | 1, 2 | 0 | 43-66 ms / 81-88 ms | 1.04-1.07 s / 2.55-2.73 s |
| 3,750/min, one replica restarted (`docker restart`) at minute 12 | 41 | 0 | 1 | 0 | 56 ms / 84-85 ms, before and after | 1.10 s / 2.60 s |
| 3,750/min, admin restart of all api processes at minute 8, before the fix: all replicas at once | 30 | 574 (worst minute 13.9 %) | 966 | 691 | | |
| the same after keboola/agnes-the-ai-analyst#8485: one replica at a time over 10 minutes | 30 | 1-7 (client gone) | 1-3 | 1-7 | 95-151 ms p95 over the run | |

Replicas ran at 0.67-0.69 cores and 0.82 GiB each, throttled in 42-48 % of periods, with
no OOM kill; the drain held a ~30 s lag under load and caught up within 3 minutes after
it. Earlier campaigns on the same harness compared Caddy routing policies: random
routing removed post-restart refusals but raised steady-state OTLP p95 from ~40 ms to
~450 ms, while the separate MCP stream pool (#8154) kept both at the `least_conn`
baseline. Related fixes: #7796 (store-first ingest and grouped drain), #7883 (api
replicas), #8154 (MCP stream pool), #8485 (Restart processes one replica at a time).

### Tear down

1. `provision.sh deactivate` once the last run is collected.
2. Wait until `GET /api/admin/telemetry/ingest` reports no pending rows
   (`source scripts/stress/campaign/env.sh; target_sudo admin_api.sh "$STRESS_TARGET_HOST" GET /api/admin/telemetry/ingest`).
3. `provision.sh purge` deletes the person accounts (which revokes their telemetry
   tokens) and the groups the runs created. The service accounts can only be
   deactivated: their PATs stop working while the account is inactive and expire one
   day after minting (`provision.py --token-ttl-days`), but a later `provision.sh
   create` adopts the same `stresspat` accounts and reactivates them, so a PAT copied
   from an earlier campaign works again until it expires.
4. Destroy both hosts (on the fleet, a pull request that deletes the two instance
   files). `on_target/restore_target.sh` instead puts the target back: the saved instance
   overlay, `.env`, Caddyfile and exactly the backed-up compose files, then deletes the
   admin session token and retires the backup. Use it only when the original image can
   run on the schema the tested image migrated Postgres to; otherwise destroy the target.

## Cost and blast radius

Every turn is a real LLM call against the instance's configured provider, billed
wherever that provider bills. A three-turn journey ran roughly $1.20 in one measured
deployment; a 40-user wave is 120 turns. Estimate before a ramp, and check
`chat.daily_anthropic_spend_usd` and `chat.rate_messages_per_hour` on the target — a run
that trips a limit measures the limit, not the system.

Announce the window. This is real load on a real instance, and other people's sessions
are in the measurement whether you account for them or not.
