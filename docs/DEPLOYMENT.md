> Companion: [docs/PLATFORM_SETUP.md](./PLATFORM_SETUP.md) is the day-2 operator playbook — marketplaces, scheduler cadence, telemetry, privacy posture, daily routine. It complements this doc rather than replacing it.

# Deployment Guide

**Runtime shape.** Every deployment path below runs Agnes as **one app process**
(`AGNES_ROLE=all`, one uvicorn worker), behind Caddy when the proxy runs
(the `tls` profile; otherwise on port 8000 directly), with the **in-memory
coordination backend and no Redis**. The shipped configurations add Redis
in two opt-in shapes only: the extraction worker lane, which adds
`extraction-worker` containers that run jobs while the web stays one
process, and the `mtier` role-split profile, the only shipped shape with
more than one web process behind the proxy. The
table and the design rule that follows from it are in
[`architecture.md` → *Runtime shape*](architecture.md#runtime-shape);
[*Multi-process*](#multi-process) below covers the two opt-in shapes.

Agnes supports two deployment paths. Pick the one that matches your use case.

## 1. Terraform — managed, multi-customer (recommended)

For Keboola-operated deployments and anyone running Agnes for multiple customers on GCP.

**Follow:** [`ONBOARDING.md`](ONBOARDING.md)

Highlights:
- Per-customer GCP project + private infra repo cloned from [`keboola/agnes-infra-template`](https://github.com/keboola/agnes-infra-template)
- Reusable Terraform module `infra/modules/customer-instance` (versioned — `infra-vX.Y.Z` tags)
- Prod + optional branch-aware dev VMs
- Persistent SSD data disk with daily snapshots
- Secret Manager for tokens (no plaintext in VM metadata)
- OS Login for SSH, dedicated VM service account with scoped `secretAccessor`
- Cron-based auto-upgrade (pulls `:stable` image digest every 5 min)
- Caddy TLS with corporate-CA or self-managed certs mounted from `/data/state/certs`; daily auto-rotation from a URL (`TLS_FULLCHAIN_URL`) with zero-downtime `SIGUSR1` reload
- Uptime check + alert policy per VM (wire a notification channel to be paged)
- Opt-in Datadog host agent (`enable_datadog`) — see [Host monitoring with Datadog](#host-monitoring-with-datadog) below
- CI/CD in the private repo: PR → `terraform plan`, merge to main → `apply-dev` auto, `apply-prod` gated by reviewer
- First-boot bootstrap via `POST /auth/bootstrap`

Target onboarding time: **< 1 hour** per customer.

### Sizing from the VM

`app_mem_limit`, `scheduler_mem_limit` and `extraction_worker_mem_limit`
(per-VM fields on `prod_instance` / `dev_instances[*]`) default to `"auto"`:
the startup script derives every container memory ceiling AND the Postgres
side-car's tuning from the VM's own `/proc/meminfo` + `nproc` on every boot,
instead of a fixed literal baked in at `terraform plan` time that never
matches a bigger or smaller `machine_type`. Re-derived on EVERY boot
(idempotent), so a VM recreate never regresses to a laptop-sized default.

| Setting | Formula |
|---|---|
| `app_mem_limit` | `clamp(RAM / 8, 4 GiB, 32 GiB)` |
| `scheduler_mem_limit` | fixed `2 GiB` |
| `extraction_worker_mem_limit` | `RAM × 0.6`, capped so app + worker + an 8 GiB headroom (Postgres + host) never exceeds the VM's actual RAM, floored at 4 GiB |
| Postgres `shared_buffers` | `25% of RAM` (or of `postgres_mem_limit` when lower), capped at `32 GiB` |
| Postgres `effective_cache_size` | `60% of RAM` |
| Postgres `work_mem` | `clamp(RAM / 512, 16 MiB, 256 MiB)` |
| Postgres `maintenance_work_mem` | `min(RAM / 16, 4 GiB)` |
| Postgres `max_wal_size` | fixed `8GB` |
| Postgres `wal_compression` | fixed `on` |
| Postgres `random_page_cost` | fixed `1.1` (every data disk is `pd-ssd`) |
| Postgres `max_parallel_workers_per_gather` | `min(4, vCPU / 8)` |
| Postgres `jit` | fixed `off` (measured slower on this app's visibility CTEs) |
| Postgres `shm_size` (Docker's `/dev/shm`) | `maintenance_work_mem + 2% of RAM`, floored at `256 MiB`: room for one parallel index build (HNSW included) on top of the earlier 2% allowance for parallel queries |
| Postgres `max_connections` | `max(100, 15 + 15 + extraction_worker_replicas × 16 + 40)` — see *Sizing an extraction instance* below |

**A bigger VM does not raise the CPU caps.** The table covers memory and
Postgres only. The container CPU caps are fixed defaults and are not derived
from `nproc`: `app_cpus` (`AGNES_APP_CPUS`) 2.0, `scheduler_cpus` 1.0 and
`extraction_worker_cpus` 2.0. After a resize to more vCPU the app still runs on
two cores, and the extra cores stay idle. Measured on a 16 vCPU instance that was
about 87 % idle: the app container, capped at 2 cores, was throttled in 7.3 % of
the periods and in 90 % of them during a burst of 240 requests; with the cap at 6
the burst was not throttled and p50 and p95 fell by about a quarter. Raise
`app_cpus` per VM and keep the sum of the CPU caps below the vCPU count, and
check `nr_throttled` in the container's `cpu.stat` afterwards. A live change is
`docker update --cpus <n> --memory <size> --memory-swap <size> agnes-app-1` plus
the same value in `/opt/agnes/.env`.

RAM matters more than vCPU for search. The vector index of the one search
index (`search_vectors`, half precision) needs about 2.6 KB per vector at 1,024
dimensions. The older artifact section index, which answers while
`artifact_search_index` is off, is full precision and measured about 8 KB per
vector (375 MB for 46,400 sections). The index must stay in the Postgres cache.
A resize re-derives only the limits set to `"auto"`; an explicit value, such as
`postgres_mem_limit` or an `app_mem_limit` set by hand, stays where it was. Raise
those before you build the index.

Set an explicit value (e.g. `app_mem_limit = "8g"`) to override `"auto"`
outright — a hand-set value always wins, same precedence as every other
per-VM field. **Live finding (TCRD-296):** a fixed 4 GiB `app_mem_limit` and
Postgres' stock defaults (`shared_buffers` 128-160 MiB, `work_mem` 4 MiB,
`effective_cache_size` 5 GiB) plus Docker's default 64 MiB `/dev/shm` on a
64-vCPU / 251 GiB VM OOM-killed the app four times serving DuckDB queries and
made every Postgres parallel worker fail with "could not resize shared
memory segment" (~2850 times in 30 minutes), killing a facts extraction job.

`postgres_mem_limit` and `caddy_mem_limit` (same per-VM objects) default to
`""`, which leaves the Postgres side-car and Caddy without a memory limit. Set
them (e.g. `postgres_mem_limit = "20g"`, `caddy_mem_limit = "256m"`) when the
instance runs with `data_apps.host_memory_reserve_bytes` above zero: that
admission check refuses every new chat sandbox and data app while any running
container has no limit. The startup script writes them to
`docker-compose.caddy-memory.yml` and `docker-compose.postgres-memory.yml`,
and the shared compose-file resolver engages each one on every boot, upgrade
tick and state-applier run. The Postgres overlay goes with the Postgres
side-car: it is engaged whenever the resolver engages
`docker-compose.postgres.yml`, including while the state-applier brings the
side-car up for a migration. On a fresh boot, an image whose resolver predates
these overlays ignores both fields and the startup script logs a warning.
Before rolling a VM that already runs with them back to such an image without
replacing it, remove both overlays from `COMPOSE_FILE` in `/opt/agnes/.env`:
the older resolver keeps them as unknown entries, and after a later move off
`side_car` the Postgres one would leave a service with no image. When
`postgres_mem_limit` is set, `shared_buffers`, `maintenance_work_mem` and
`shm_size` are sized from `min(RAM, postgres_mem_limit)` instead of total RAM
(`effective_cache_size` and `work_mem` stay on total RAM), so the fixed
allocations fit inside the limit. `work_mem` is per sort or hash operation, so
many concurrent heavy queries can still go past a tight limit; leave headroom
above `shared_buffers` + `shm_size` for them. With `""` the sizing is
unchanged.

The derivation is startup-script logic — see `agnes_auto_app_mem_limit_gb` /
`agnes_pg_shared_buffers_mb` / etc. in `infra/modules/customer-instance/
startup-script.sh.tpl` (unit-tested in `tests/test_startup_vm_sizing.py`) —
so it applies to a Terraform-provisioned VM only; the plain `docker compose`
path in the next section documents the equivalent manual step for a
self-hosted install. See *Sizing the Postgres side-car* below for the
`ALTER SYSTEM` precedence caveat and how new sizing reaches an EXISTING VM
(a recreate, not a live retune).

#### Sizing an extraction instance

`extraction_worker_replicas` (per-VM field on `prod_instance` /
`dev_instances[*]`, default `1`) runs more than one `extraction-worker`
compose replica (`docker compose up -d --scale extraction-worker=N`) — the
knob for pushing facts-extraction throughput past what a single container's
`extraction.concurrency` lane count can do. **Live finding (TCRD-296 gap
#76):** an operator ran six replicas by hand on a 64-vCPU / 252 GiB VM to
keep up with a backlog. Nothing in Terraform remembered that scale — the
next recreate silently dropped it back to one — and six replicas each sizing
a Postgres connection pool from the SAME per-process runtime hint
(`src/db_pg.py::_extraction_worker_pool_size_hint`, designed for exactly ONE
replica) exhausted the side-car's stock 100-connection cap ("FATAL: sorry,
too many clients already"), worked around by hand with `AGNES_PG_POOL_SIZE`/
`AGNES_PG_MAX_OVERFLOW` in `.env` (which — set there — also shrank the
`app`/`scheduler` pools, not just the worker's) and a manual `ALTER SYSTEM
SET max_connections`.

Raising `extraction_worker_replicas` now handles all three pieces from the
module, together:

1. **The scale itself** is threaded through every `docker compose up` that
   could otherwise recreate the stack — the boot sequence's tolerant
   extraction-worker bring-up AND the recurring `agnes-auto-upgrade` tick's
   drift-gated recreate — from the ONE `AGNES_EXTRACTION_WORKER_REPLICAS`
   value written into `.env`, so a routine recreate can never silently
   collapse it back to one container.
2. **`max_connections`** grows with it: `max(100, 15 + 15 + replicas × 16 +
   40)` — 15 each for `app`/`scheduler` (their own unchanged
   `pool_size(5) + max_overflow(10)` defaults from `src/db_pg.py`), 16 per
   extraction-worker replica (a conservative constant, not derived from
   `extraction.concurrency` — see point 3), 40 headroom for manual
   `psql`/monitoring connections. At the default of 1 replica this clamps to
   Postgres' OWN stock default (100), so nothing changes for an instance
   that never touches the field.
3. **The extraction-worker's own pool** is pinned explicitly — only when
   `extraction_worker_replicas > 1` — to `AGNES_PG_POOL_SIZE=8` /
   `AGNES_PG_MAX_OVERFLOW=8` (the same conservative constant `max_connections`
   reserved room for: 2x the default per-process hint's own sizing for ONE
   replica, `extraction.concurrency`(1) + `extraction.facts.concurrency`(3) =
   4 lanes). This override reaches ONLY the `extraction-worker` compose
   service (an additive `environment:` merge, the same mechanism the
   OpenBLAS thread-count pins use) — `app` and `scheduler` are never touched
   and keep sizing their own pools from `src/db_pg.py`'s plain defaults.

Worked example, the live 6-replica / 252 GiB VM: `max_connections = 15 + 15
+ 6 × 16 + 40 = 166`; each replica gets `AGNES_PG_POOL_SIZE=8` +
`AGNES_PG_MAX_OVERFLOW=8` (16 connections), for a worst-case total of `6 ×
16 = 96` — comfortably inside the 166 the side-car now allows.

If your own `extraction.concurrency` / `extraction.facts.concurrency`
(`instance.yaml`, runtime-editable — see *Scaling the extraction lane*
below) push a single replica's ACTUAL pool usage past 16 connections, raise
`AGNES_PG_POOL_SIZE`/`AGNES_PG_MAX_OVERFLOW` and `max_connections` by hand to
match (`ALTER SYSTEM SET max_connections = ...; SELECT pg_reload_conf();` —
`max_connections` additionally needs a full Postgres restart, not just a
reload) — the module's constant is a safe default for the common case, not a
hard ceiling.

### Sizing by document volume

What a VM needs when Collections and the knowledge graph hold many documents.
The container and Postgres limits follow from the VM (*Sizing from the VM*), so
the choice left to the operator is the machine type and the data disk.

| Documents | Database | Source files | Data disk | Machine type (vCPU / GiB) | Basis |
|---|---|---|---|---|---|
| 10k | 6 GB | 1 GB | 50 GB | `e2-standard-8` (8 / 32) | extrapolated |
| 100k | 60 GB | 12 GB | 250 GB | `e2-highmem-8` (8 / 64) | extrapolated |
| 500k | 290 GB | 60 GB | 1 TB | `n2d-highmem-16` (16 / 128) | extrapolated, near the measured volume |
| 1M | 580 GB | 120 GB | 2 TB | `n2d-highmem-32` (32 / 256) | extrapolated |

The database column assumes every document is searchable and has facts in the
graph. The data disk leaves room for local backups, for the second copy of the
database that the weekly full-restore check creates, and for a rebuild of the
largest table; a longer backup retention needs more.

**What was measured.** One instance on 2026-12-01: about 370,000 files, 19
million chunks, 30,000 files with graph facts and 1.3 million claims, a 146 GB
database on 32 vCPU / 251 GiB. Sizes are decimal GB.

| Per 100,000 documents | Value |
|---|---|
| `corpus_chunks` with its indexes (about 51 chunks per file, 6.3 KB per chunk) | 32 GB |
| `corpus_files` with its indexes | 0.4 GB |
| Graph tables, per 100,000 files with facts (4.9 KB per claim, 42 claims per file) | 21 GB |
| Everything else (run history, jobs, audit log) | about 5 GB |
| Source files on the data disk | about 12 GB |
| Extraction tokens, per 100,000 documents read | 1.14 billion in, 0.1 billion out |

Most chunks on that instance had no embedding when last counted. A full set adds about 1.5 KB per
chunk for a 384-dimension model and 4 KB for a 1,024-dimension one, plus a
vector index where pgvector is used (computed, not measured). The search index
mirror (`search_index_mirror`) is not in these sizes; its own disk guard
estimates about 14 KiB per Collection chunk.

**Load on the measured VM.** Over 14 days the CPU was busy 19 % at the 95th
percentile and memory use peaked at 24 %, with `shared_buffers` at 12 GB.
During nine days of fact extraction the `extraction-worker` containers
together used 1.8 CPU cores at the 95th percentile and
the largest worker 3 GiB of memory: extraction waits for the model, so adding
CPU does not speed it up. Its knobs are in *Sizing an extraction instance*.

**Graph reads** at 1.3 million claims, over 30 days, p50 / p95: `graph.edges`
1.8 s / 14 s, `graph.search` 0.6 s / 3.5 s, `graph.neighbors` 0.2 s / 1.3 s,
`graph.claims` 0.1 s / 0.4 s. Listing edges is the read that comes closest to
its statement timeout as a graph grows.

Not measured: WAL written by extraction, the batch transport against the
synchronous one, `graph.aggregate` latency, and any second volume.

**Check an instance against these numbers.** The script reads sizes, token
counts and read latencies, changes nothing, and marks a value more than 1.5
times the documented one as `OVER`. Below 10,000 files fixed overhead dominates
and it does not compare. File and chunk counts are Postgres estimates, so after
a bulk import run `ANALYZE corpus_files, corpus_chunks` first.

```bash
docker compose exec -T app cat /app/scripts/ops/graph_sizing_check.sql \
  | docker compose exec -T postgres psql -U agnes -d agnes
```

### Pinning the proxy and Postgres images

The reverse proxy runs `caddy:2-alpine` and every Postgres side-car (the
app-state `postgres`, plus `dispatcher-pg` where enabled)
runs `postgres:16-alpine`. To pin them by digest instead, typically to images
in a registry you control, set the module variables `caddy_image` and
`postgres_image`:

```hcl
caddy_image    = "<registry>/caddy@sha256:<digest>"
postgres_image = "<registry>/postgres:16-alpine@sha256:<digest>"
```

Each lands in `/opt/agnes/.env` as `AGNES_CADDY_IMAGE` / `AGNES_POSTGRES_IMAGE`
only when set; unset, compose keeps the literal defaults. Pins are by digest:
a value must be a lowercase Docker reference ending in `@sha256:<digest>`,
with or without a `:tag` before it, and is refused at plan time otherwise. A
tag-only reference is refused because the auto-upgrade tick would pull a moved
tag without recreating the container, so it would never be deployed. The last
path component of `postgres_image` must be exactly `postgres` (so
`<registry>/hardened-postgres@sha256:<digest>` is refused): the Datadog
Postgres check finds the side-cars by that image name.

The `postgres_image` digest must be of the Alpine variant of the official
`postgres` image, or of an image with the same `postgres` user (uid 70) and
the same entrypoint, at the major version the instance already runs. The
module creates and owns the data directories of the `postgres` and
`dispatcher-pg` side-cars as uid 70, so an image whose
`postgres` user has another uid (the Debian variants use 999) cannot open
them, and Postgres does not start on a data directory from another major
version. An existing VM picks the value up on its next recreate. On a Compose self-host, set the same two
keys in `.env`, also by digest.

The extraction lane's Redis (`extraction_worker_enabled = true`) runs
`redis:7-alpine` unless `redis_image` names a digest-pinned reference, same
grammar and digest rule as above, for example
`<registry>/redis:7.4.12-alpine@sha256:<digest>`. The module writes it into
the `docker-compose.extraction.yml` it renders, so an existing VM picks it up
on its next recreate. The image must run `redis-server` and `redis-cli` like
the official Alpine image at major version 7.

### Host monitoring with Datadog

Off by default. `enable_datadog = true` makes the module install a pinned
Datadog Agent as a **host package** on every VM in the call and render its check
configs on every boot.

**Before enabling**, create one Secret Manager secret holding a Datadog API key
for the agent, and pass its NAME (not its value):

```hcl
enable_datadog         = true
datadog_api_key_secret = "<customer>-datadog-agent-api-key"
datadog_site           = "datadoghq.com"   # must match the key's org
datadog_extra_tags     = ["repo:<your-infra-repo>"]
extra_labels           = { env = var.gcp_project_id }
```

The module grants the VM service account `secretAccessor` on exactly that
secret. The key is fetched at boot and written only into
`/etc/datadog-agent/datadog.yaml` (`root:dd-agent`, `0640`) — it never enters
`/opt/agnes/.env`, a command line, or Terraform state. Rotate it with
`gcloud secrets versions add` followed by a reboot of the VM.

What runs on the host:

| Check | What it answers |
|---|---|
| core (cpu, memory, load, uptime, io, network) | host parameters |
| `disk` | `/` and `/data` usage + inodes; a read-only `/data` remount surfaces as a failed RW check |
| `docker` + `container` | daemon up, containers running, per-compose-service uptime/cpu/memory/OOM |
| `systemd` | failed units, incl. the daily backup oneshot named by unit |
| `directory` | heartbeat ages: state applier, auto-upgrade tick, newest completed backup, watchdog signature markers |
| `http_check` | `/readyz` (status code), `/api/health` (body — that endpoint is always 200), and the port-80 ACME redirect |
| `tls` | certificate expiry for the domain and any alias |
| `postgres` | both side-cars, via Autodiscovery on the `postgres` image: liveness, connection headroom, database size, XID wraparound |
| `openmetrics` | the app's chat start latency (`agnes.chat.first_token_seconds`, `agnes.chat.model_start_seconds`) and per-endpoint HTTP latency and request counts (`agnes.http.request.duration.sum` / `.count`) and 5xx counts (`agnes.http.requests.count`) from its `/metrics`, configured by the `com.datadoghq.ad.checks` label on the `app` service in `docker-compose.yml`, so it changes with the app image (the upgrader refreshes `docker-compose.yml` from it), not with the module |

Three things to know:

- **`dd-agent` joins the `docker` group**, which is root-equivalent on this
  host — the same posture the module already accepts for `agnes-applier`. The
  rendered `datadog.yaml` turns off everything that could make that membership
  remotely reachable: remote configuration, APM, DogStatsD,
  process/container/discovery collection, runtime security, compliance, SBOM,
  image and lifecycle collection, and both inventory uploads. IPC binds to
  loopback and container env vars never become tags.
- **Container logs go to Datadog too, by default.** `container_logs_destination`
  resolves to `datadog` whenever `enable_datadog` is on, which turns on log
  collection in that same `datadog.yaml` and stops the Cloud Logging pipeline.
  That is egress, not privilege — the agent could already read the logs through
  the docker socket — but it is the setting that sends them off the host, so
  read [`datadog-logging.md`](datadog-logging.md) before enabling either.
- **It reaches a running VM only through a recreate.** The agent is installed by
  the startup script, and `metadata_startup_script` is in `ignore_changes`, so
  enabling this on a live fleet produces the IAM binding and the labels with no
  agent and no diff to show for it. Recreate the instance:
  `terraform apply -replace='module.<name>.google_compute_instance.vm["<vm>"]'`
  (~5-10 min of downtime; `/data` and the static IP survive).
- **No thresholds live on the VM.** The checks report; monitors, dashboards and
  notification targets belong in the caller's own Datadog Terraform. The
  catalogue this design assumes — which signals are paging and which are
  dashboard-only — is in
  [`superpowers/specs/2026-09-03-datadog-host-monitoring-design.md`](superpowers/specs/2026-09-03-datadog-host-monitoring-design.md).
- **The `agnes-applier` uid is reserved before the agent installs.** The
  Datadog apt package creates its own `dd-agent` system user, and on a fresh
  image `useradd --system` allocates the next free system uid — the same uid
  `agnes-applier` needs pinned so it can read `/data/state/instance.yaml`
  (#1217). The startup script now reserves `agnes-applier`'s uid as its very
  first action, before Docker or Datadog install, and Datadog's own
  `dd-agent` user is additionally pre-created at a fixed uid as a second,
  order-independent guard — so enabling this on a fresh VM cannot strand the
  applier on an unpinned uid the way it could before. See the "Reserve the
  state-applier's pinned uid" block in `startup-script.sh.tpl` and
  [`docs/postgres-cutover-runbook.md`](postgres-cutover-runbook.md) for the
  degraded-mode fallback if the uid is ever unavailable for some other
  reason.

The Postgres side-car check needs a monitoring role inside each container. A
root-owned timer (`agnes-datadog-pg-role.timer`, every 15 min) creates a
`datadog` role with `pg_monitor`, renders the check config with its password,
and re-converges after a side-car volume is recreated. Verify a VM with
`sudo datadog-agent status`. The check reports under the VM's own hostname
(`exclude_hostname: true`), not under the side-car's container IP: that IP
(`172.18.0.3`) is the same on every VM of the fleet, so series attributed to
it mixed several instances' databases. The module also renders `env:` and the
VM's tag list into the check's instance tags. Scope Postgres monitors by `env`
and tell the side-cars apart by `compose_service`.

### VM capacity during a replacement

Terraform replaces a VM by destroying it first and creating it second (the
data disk and the static IP cannot be attached to two VMs at once). When the
zone has no capacity for the new VM, the old one is already gone and the
instance stays down until someone moves it to another shape. Two pieces keep
that from happening.

**A standing reservation per VM.** `capacity_reservation = true` on
`prod_instance` or a `dev_instances` entry creates a GCE reservation
`<vm name>-<machine type>` for one VM of that shape in `zone`, with
`specific_reservation_required = true`, and points the VM's
`reservation_affinity` at it. The running VM consumes it, so it adds no cost
while the VM runs; while the VM is stopped or absent it is billed as a running
VM. A same-shape replacement keeps the capacity: the new VM takes the
reservation the old one released.

- Turning it on replaces the VM (`reservation_affinity` is ForceNew in the
  google provider). Turn it on in the same apply as a replacement you would
  run anyway, behind the guard below.
- Changing `machine_type` while it is on creates the reservation for the new
  shape and replaces the VM; the old shape's reservation is deleted in the
  same apply, after the old VM.
- Turning it off needs `-replace` of the VM in the same apply. Without it the
  apply stops when it tries to delete the reservation the VM still consumes;
  nothing is destroyed.
- Changing `zone` is outside what this covers: the zonal data disk is
  replaced with it, and neither the reservation nor the guard stops that.
  Do not run a zone move through this workflow; move a zone by hand.
- The reservation consumes CPU quota for its shape from the moment it exists.
  Changing shape needs quota for the new shape's reservation on top of the
  running VM until the apply finishes.

**The capacity guard.** `scripts/capacity-guard.sh` in the module reads the
plan and refuses to let an apply start when GCE has no capacity for a VM of
this module that the plan creates, replaces or resizes. Consumers get it with `terraform init`
under `.terraform/modules/<module name>/infra/modules/customer-instance/scripts/`.
It needs `jq` and an authenticated `gcloud` with `compute.reservations.*` on
the project (both are on GitHub-hosted Ubuntu runners). Run it around every
apply. In GitHub Actions, set the path once for the whole job, so the release
step finds it too:

```yaml
env:
  CAPACITY_GUARD: .terraform/modules/agnes/infra/modules/customer-instance/scripts/capacity-guard.sh
```

The apply step (`args` holds the job's `-var-file`/`-var`/`-replace`
arguments):

```bash
set -euo pipefail
terraform plan -input=false -out=plan.bin "${args[@]}"
terraform show -json plan.bin > plan.json
targets=$("$CAPACITY_GUARD" targets plan.json)
if [[ -n "$targets" ]]; then
  mapfile -t target_args <<<"$targets"
  terraform plan -input=false -out=reservations.bin "${args[@]}" "${target_args[@]}"
  terraform show -json reservations.bin > reservations.json
  "$CAPACITY_GUARD" only-reservations reservations.json
  terraform apply -input=false reservations.bin
  terraform plan -input=false -out=plan.bin "${args[@]}"
  terraform show -json plan.bin > plan.json
fi
"$CAPACITY_GUARD" reserve plan.json
terraform apply -input=false plan.bin
```

and a step that runs whatever happened before it (`if: always()`):

```bash
set -euo pipefail
if [[ -f plan.json ]]; then "$CAPACITY_GUARD" release plan.json; fi
```

- `targets` lists the reservations the plan creates. Applying them on their
  own, before the VM is touched, makes the new shape's capacity ours first. In
  a single apply, Terraform starts creating the reservation and destroying the
  VM in parallel. `only-reservations` refuses the targeted plan if it would
  change anything else. If GCE refuses the reservation, the targeted apply
  fails and the VM stays. On a new instance, turn `capacity_reservation` on
  only after the first apply: the reservation's targeted plan also creates
  the project, and `only-reservations` refuses it.
- `reserve` checks every VM of this module the plan creates, replaces or
  resizes. It recognises the module by its call's `source`
  (`…/infra/modules/customer-instance`), and names any other VM in the plan
  and leaves it unchecked. It also leaves unchecked a VM the plan only
  creates, replacing none, in a project not known at plan time, such as one
  the same plan creates: there is no VM to lose, and GCE cannot hold capacity
  in a project it cannot name. It refuses a replacement or resize in such a
  project. A VM
  pointing at a reservation must find it with the planned machine type. For
  a VM without one, `reserve` creates a temporary reservation
  `agnes-capacity-guard-<plan id>-<n>` of the VM's shape, which the new VM
  consumes. It refuses a VM whose reservation affinity is unknown at plan
  time or is `NO_RESERVATION`. On any failure, and on SIGINT or SIGTERM, it
  deletes what it created and exits non-zero: do not apply. A creation that
  GCE accepted but never confirmed to the script is left for `release`, which
  finds it only once GCE lists it; after an interrupted run, check again with
  the listing command below.
- `release` deletes the temporary reservations of this plan, which it finds
  by the plan id, a hash of `plan.json`. That way it never touches another
  run's reservations in the same project (two runs must not share one
  `plan.json`), and it also catches a reservation
  whose creation finished after `reserve` was interrupted. A temporary
  reservation left behind is billed as a running VM, so a failed `release`
  fails the job. If the runner is lost before `release` runs, list the
  leftovers with
  `gcloud compute reservations list --filter="name ~ ^agnes-capacity-guard-"`.

Reservations are not available for every machine type: GCE refuses some
(the A-series accelerator shapes among them), and legacy shared-core types are
reported unsupported. For such a shape the targeted apply or `reserve` fails,
and the apply does not start.

A temporary reservation is consumed automatically, so another running VM of
the same shape in the same project and zone that holds no reservation can take
it first. Only a standing reservation is exclusive to its VM.

## 2. Docker Compose — OSS self-host

For running Agnes on your own VM / bare metal without Terraform. You're responsible for provisioning and maintenance.

> Doing this for the first time on your own infrastructure? [`on-prem-deployment.md`](on-prem-deployment.md) walks the same stack as an ordered runbook — the sequence, the traps that fail silently off the managed path (the `COMPOSE_FILE` chain, `/data` ownership, TLS bring-up order), a verification checklist and an egress inventory. This section stays the reference for the compose syntax itself.

### Prerequisites

- Ubuntu 24.04 (or any Linux with Docker)
- 2 vCPU, 2 GB RAM, 30 GB SSD minimum
- Docker Engine + Compose plugin
- Public IP with ports 80/443 (if using Caddy TLS) or 8000 (plain HTTP) open
- Data-source credentials (e.g., Keboola Storage token)

### Steps

1. Clone the Agnes repository:

   ```bash
   git clone https://github.com/keboola/agnes-the-ai-analyst.git /opt/agnes
   cd /opt/agnes
   ```

2. Create `.env`:

   ```bash
   cat > .env <<EOF
   JWT_SECRET_KEY=$(openssl rand -hex 32)
   AGNES_VAULT_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
   POSTGRES_PASSWORD=$(openssl rand -hex 16)
   DATA_DIR=/data
   DATA_SOURCE=keboola
   KEBOOLA_STORAGE_TOKEN=<your-token>
   KEBOOLA_STACK_URL=<your-stack-url>
   SEED_ADMIN_EMAIL=<your-email>
   LOG_LEVEL=info
   AGNES_TAG=stable
   EOF
   chmod 600 .env
   ```

   `AGNES_VAULT_KEY` (a Fernet key: 32 random bytes, URL-safe base64) encrypts
   admin-stored secrets — datasource credentials, Slack tokens, MCP secrets —
   at rest. Without it those admin endpoints refuse writes
   (`409 vault_key_not_configured`). Keep the key stable and include it in your
   backups: losing it makes every previously stored secret undecryptable.
   (The Terraform module generates and persists this key automatically; this
   manual step matters only on self-provisioned hosts.)

   `POSTGRES_PASSWORD` is the default install's app-state Postgres side-car
   password (A1) — required by the `docker-compose.postgres.yml` overlay
   included below. A legacy DuckDB-only install (existing instances, or a
   deliberate opt-out for a new one) skips it and the overlay entirely — see
   *Legacy fallback* at the end of this section.

3. Mount a persistent disk at `/data` (optional but recommended — survives host rebuild). If you do, use the overlay:

   ```bash
   docker compose \
       -f docker-compose.yml \
       -f docker-compose.postgres.yml \
       -f docker-compose.prod.yml \
       -f docker-compose.host-mount.yml \
       -f docker-compose.postgres-host-mount.yml \
       up -d
   ```

   The last file is required whenever `docker-compose.postgres.yml` and
   `docker-compose.host-mount.yml` are combined (see its own header comment)
   — it rebinds `postgres`'s data directory and `data-migrate`'s source
   mount straight to the host `/data`, instead of the empty named volumes
   the other two overlays would otherwise leave in place. Without it,
   Postgres persistence silently reverts to a Docker-managed volume tied to
   the boot disk, and `data-migrate` reads no rows at all. Also `mkdir -p
   /data/postgres && chown -R 70:70 /data/postgres` on the host beforehand —
   customer-instance VMs get this from the Terraform startup script, but a
   self-provisioned host does not.

   Without a persistent disk (data on Docker named volume, tied to boot disk):

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.postgres.yml -f docker-compose.prod.yml up -d
   ```

   **Legacy fallback (existing installs / explicit DuckDB opt-out):** drop
   `-f docker-compose.postgres.yml` from either command above (and, in the
   persistent-disk command, also drop `-f docker-compose.postgres-host-mount.yml`
   — it references services `docker-compose.postgres.yml` defines, so
   keeping it without the postgres overlay fails compose validation) and
   don't set `POSTGRES_PASSWORD` — app-state runs on single-file DuckDB, as every
   instance did before A1. Not recommended for a new install (see
   [postgres-cutover-runbook.md](postgres-cutover-runbook.md) for why).

### Sizing the Postgres side-car

On a Terraform-provisioned VM (customer-instance module), the startup script
derives Postgres tuning and container memory ceilings from the VM's own
`/proc/meminfo` + `nproc` on every boot — see *Sizing from the VM* below.
That derivation lives in the startup script, not in the compose files
themselves, so a self-provisioned host following the steps above does not
get it automatically: `docker-compose.postgres-host-mount.yml`'s
`shared_buffers` / `effective_cache_size` / `work_mem` /
`maintenance_work_mem` / `max_parallel_workers_per_gather` / `shm_size` all
fall back to small, laptop-sized literals (`AGNES_PG_SHARED_BUFFERS:-256MB`
and friends) when the `AGNES_PG_*` env vars are unset. Export them yourself
in `.env` for a self-hosted install on real hardware, e.g.:

```bash
cat >> .env <<EOF
AGNES_PG_SHARED_BUFFERS=8192MB
AGNES_PG_EFFECTIVE_CACHE_SIZE=19660MB
AGNES_PG_WORK_MEM=64MB
AGNES_PG_MAINTENANCE_WORK_MEM=2048MB
AGNES_PG_MAX_PARALLEL_WORKERS_PER_GATHER=1
AGNES_PG_SHM_SIZE=2703m
AGNES_PG_MAX_CONNECTIONS=100
EOF
```

Running more than one `extraction-worker` container by hand (`docker compose
up -d --scale extraction-worker=N`)? Raise `AGNES_PG_MAX_CONNECTIONS`
accordingly and pin `AGNES_PG_POOL_SIZE`/`AGNES_PG_MAX_OVERFLOW` on that
service specifically (not via a top-level `.env` line, which would also
shrink `app`/`scheduler`'s pools) — see *Sizing an extraction instance*
above for the formula the Terraform module applies automatically.

**`ALTER SYSTEM` wins over these flags.** An admin who ran `ALTER SYSTEM SET
work_mem = '...'` (or any other tuning GUC) by hand on a running instance has
a `postgresql.auto.conf` in the data directory that Postgres reads AFTER the
`-c` command-line flags this overlay passes — the config-file value always
loses that precedence fight. Clear a hand-set override with `ALTER SYSTEM
RESET work_mem;` (or `RESET ALL;` to clear every hand-set GUC at once)
followed by `SELECT pg_reload_conf();`, or delete the specific `SET` line
from `postgresql.auto.conf` inside the container and reload/restart. Applies
identically to a self-hosted install and a Terraform VM.

**Existing instances only pick up new sizing at the next recreate or
`compose up`** — nothing here retunes a running `postgres` container
in-place. On a customer-instance VM, trigger it the same way as any other
startup-script change: `terraform apply -replace='module.agnes.google_compute_
instance.vm["<vm-name>"]'` (see `docs/RELEASING.md` → *Replacing a VM after a
startup-script change*). On a self-hosted install, `docker compose up -d
--force-recreate postgres` after updating `.env`.

4. Bootstrap your admin password via `POST /auth/bootstrap`:

   ```bash
   curl -X POST http://<host>:8000/auth/bootstrap \
       -H "Content-Type: application/json" \
       -d '{"email":"<your-email>","password":"<strong-password>"}'
   ```

5. Open `http://<host>:8000/login` and sign in.

### TLS (optional)

Caddy runs as the TLS terminator, and a single env var — `CADDY_TLS`, passed through from `.env` — picks the certificate regime. The Caddyfile substitutes the value as a directive, so **it must start with `tls `**:

| `CADDY_TLS` | Mode | Use it for |
|---|---|---|
| *unset* (default) | **Cert file** — Caddy serves `/data/state/certs/{fullchain,privkey}.pem`, bind-mounted read-only into the container | Corporate CA / self-managed certs (**mode B** below — what the infra repo ships) |
| `tls ops@example.com` | **Let's Encrypt** — Caddy obtains and renews over ACME; the address gets expiry / problem notices | Public-internet deployments (**mode A** below) |
| `tls internal` | **Caddy-managed self-signed** | Lab / dev only — every browser visit warns |

All three run the same `Caddyfile` and the same `tls` compose profile; nothing else in the stack changes.

#### What the mode does to the analyst install prompt

The install prompt on `/home` (and `/setup`) adapts to the served certificate on its own — there is no switch to flip. `app/web/setup_instructions.py` renders a leading **"0) Trust the Agnes TLS certificate"** step only when `app/web/tls_trust.py`'s `read_agnes_ca_pem` decides the client needs a trust bootstrap. That helper reads the fullchain at `AGNES_TLS_FULLCHAIN_PATH` (default `/data/state/certs/fullchain.pem`) and returns the PEM only when the chain cannot be proven publicly trusted:

- **Let's Encrypt (mode A)** — nothing is written to that path at all (Caddy keeps issued certs in its own storage — the `caddy_data` volume on the plain compose chain, the host directory `/data/caddy` on a Terraform-deployed VM), and a chain that *is* placed there terminates in a root `certifi` already ships. Either way the helper returns nothing and the prompt renders **without** the trust block: shorter prompt, no `SSL_CERT_FILE` / `NODE_EXTRA_CA_CERTS` exports on analyst machines.
- **Corporate CA (mode B) or self-signed** — the leaf is self-signed, or the chain terminates in a root no public trust store carries, so the PEM is inlined and the trust block is emitted automatically.

Analysts who onboarded while the instance was still private-CA keep working after a switch to Let's Encrypt: the bundle their prompt built at `~/.agnes/ca-bundle.pem` is the public roots *plus* the private CA, so it validates the new chain too. Their `SSL_CERT_FILE` / `REQUESTS_CA_BUNDLE` / `GIT_SSL_CAINFO` / `NODE_EXTRA_CA_CERTS` exports simply become unnecessary and can be dropped from their shell profile.

#### A. Public internet (Let's Encrypt)

Set the domain and the ACME contact in `.env`:

```
DOMAIN=agnes.example.com
CADDY_TLS=tls ops@example.com
```

then start with the `tls` profile (the `docker-compose.tls.yml` overlay closes host `:8000` so all traffic enters via `:443`):

```bash
docker compose \
    -f docker-compose.yml \
    -f docker-compose.prod.yml \
    -f docker-compose.tls.yml \
    --profile tls up -d
```

Prerequisites for the ACME flow — miss one and Caddy retries issuance in a loop while serving its internal self-signed cert:

- **DNS first.** An `A`/`AAAA` record for `DOMAIN` must resolve to this host's public IP *before* the first start, and stay pointed there for renewals.
- **Ports 80 and 443 reachable from the public internet.** The HTTP-01 challenge is answered on `:80`; keep `:443` open too (TLS-ALPN fallback, plus the actual service). A firewall that allows only `:443` breaks issuance.
- **Nothing else terminating TLS in front of Caddy** — no CDN or load balancer holding its own cert for `DOMAIN`, and no other process bound to `:80`/`:443` on the host.
- **`TLS_FULLCHAIN_URL` / `TLS_PRIVKEY_URL` / `TLS_CSR_SUBJECT` stay unset** — those drive mode B's rotation script, which has no role here.
- **Keep Caddy's storage across upgrades.** Issued certs and the ACME account live there; wiping it re-issues on every recreate and can hit Let's Encrypt's per-domain rate limits. On the plain compose chain above that store is the `caddy_data` volume. On a Terraform-deployed VM (`docker-compose.host-mount.yml`) it is the host directory `/data/caddy` on the data disk, which is what carries the certificate across a VM replacement — the files themselves sit one level deeper, under `/data/caddy/caddy/certificates/`, because Caddy stores below `$XDG_DATA_HOME/caddy`. Treat a compromise of the application container as eventually reaching that private key: the application's uid owns `/data`, and the owner of a directory may rename entries inside it, which is enough to carry `/data/caddy` out from behind the name-based exclusion in the boot-time `chown` and into it.
- **Pin the module before the image.** Where the Terraform module and the application image are pinned separately, take **the module first, with a VM replacement, and the image second**: the `/data/caddy` bind ships inside the image, while the handling that keeps that directory `0700 root:root` — and out of the startup script's boot-time `chown -R 999:999` — ships inside the module. The other order leaves the private keys readable by the application's uid 999 from the next *reboot* onwards, not merely the next replacement. An installation whose module and image ship together in one release carries both pins at once and cannot hit this.

##### Verification checklist — switching an existing instance to Let's Encrypt

Run these after the first `up -d` with `CADDY_TLS` set:

1. **The issuer is a public CA.** From any machine that can reach the host:

   ```bash
   echo | openssl s_client -connect agnes.example.com:443 -servername agnes.example.com 2>/dev/null \
       | openssl x509 -noout -issuer -subject -dates
   ```

   An `issuer=` naming a public CA (e.g. `O=Let's Encrypt`) plus a `notAfter` ~90 days out means issuance succeeded. Anything else — a handshake that fails outright, or an issuer naming Caddy's own local authority — means ACME did not complete: check that DNS resolves to this host and `:80` is reachable from outside, then read `docker compose logs caddy` for the challenge error.
2. **The prompt lost its trust step.** Sign in and open `/setup` (or the install-prompt CTA on `/home`): the rendered prompt must no longer start with `0) Trust the Agnes TLS certificate`, and step 1 must be the plain CLI install. If it still shows, a stale `fullchain.pem` from the previous regime is sitting at `AGNES_TLS_FULLCHAIN_PATH` — remove it (or point the var elsewhere) and reload the page.
3. **A fresh analyst machine is clean.** On a laptop with no Agnes CA exports in its shell profile, `agnes diagnose` reports healthy end to end — server reachable, catalog readable, no TLS/certificate failures — and `agnes pull` completes without `SSL_CERT_FILE` being set.

##### Custom domain: when someone else holds the DNS zone

The admin-facing walkthrough of the same move (what the DNS owner adds, what
users notice, the sign-in redirect addresses) is the user documentation page
[`admin-custom-domain`](../app/user_docs/admin-custom-domain.md), served on
every instance at `/documentation/admin-custom-domain`; send that to the
customer's IT.

A hostname on a domain the operator does not run — the customer's own domain,
say — needs nothing from its registrar and no zone credential. ACME proves
**control of the hostname**, not ownership of the domain: HTTP-01 and
TLS-ALPN-01 are answered by Caddy on `:80`/`:443`, so an `A` record pointing
the name at this host *is* the authorization. (DNS-01, the one challenge that
needs zone access, is not used; the stock `caddy` image carries no DNS-provider
module.) What the zone's owner does still decides whether the certificate
keeps renewing, so settle these with them before `DOMAIN` changes:

- **DNS-only, not proxied.** A DNS provider with a proxy mode terminates TLS at
  its edge by default, which breaks both challenges and puts a second TLS
  terminator in front of Caddy. `dig +short <host>` must return this host's
  address, not the provider's.
- **Renewal is a standing dependency.** Caddy renews ahead of expiry by
  re-running the same challenge. Repointing the record or switching the proxy
  on later breaks nothing immediately — the instance fails weeks afterwards on
  an expired certificate, which is the hardest version of the fault to trace.
  If the owner is willing, delegate the hostname's zone (`NS` for a subdomain
  is enough) to whoever operates the instance, and the dependency disappears.
- **CAA.** A CAA record on the hostname or any parent up to the registrable
  domain restricts which CAs may issue. Caddy's default issuers are Let's
  Encrypt and, when an order there fails, ZeroSSL — a transient Let's Encrypt
  error really does produce a ZeroSSL certificate. A CAA record must therefore
  allow both `letsencrypt.org` and `sectigo.com` (ZeroSSL's identifier), or
  renewal fails on whichever issuer it omits.
- **Record first, then `DOMAIN`.** If Caddy starts before the name resolves,
  its failed attempts back off, and it may not retry for an hour or more after
  the record appears. Restart the Caddy container once DNS is live rather than
  waiting — but not in a loop: Let's Encrypt allows 5 failed validations per
  hostname per account per hour.
- **A dedicated hostname, not the apex**, if hosted data apps might ever be
  served from their own subdomains. `data_apps.subdomain_base` is empty by
  default; when it is set, the recommended value is `apps.<DOMAIN>`, and the
  session cookie is scoped to that base's parent — `Domain=.<DOMAIN>`. On
  `agnes.example.com` that covers the instance and its apps; on `example.com`
  it is every host anyone ever creates under the domain. Moving off the apex
  later is another full domain migration.
- **App subdomains trust app authors with viewers' sessions.** With
  `subdomain_base` set, an app's own script can plant a second `access_token`
  cookie for a parent domain. That signs a viewer out, or into the author's
  account. With a dedicated hostname the planted session cookie reaches the
  main host through its parent domain; with an apex `DOMAIN`, it reaches only
  the other app hosts. Turn
  subdomains on only when app authors are trusted that far; see
  [Hosted Data Apps](architecture.md#hosted-data-apps) → *Session cookie on app
  subdomains*.
- **Google sign-in needs the domain verified.** The OAuth consent screen's
  *Authorized domains* must list the redirect URI's registrable domain, and
  Google's brand verification requires proving ownership of it in Search
  Console, by an Owner or Editor of the Cloud project — usually a DNS `TXT`
  record, so it is one more request to whoever holds the zone.

#### B. Corporate CA / self-managed certs

Leave `CADDY_TLS` unset — the default, and what the infra repo ships. Two bring-up flows, picked by whether `TLS_PRIVKEY_URL` is set in `.env`:

- **On-VM gen** (preferred for new deployments): leave `TLS_PRIVKEY_URL` empty. On first run, `agnes-tls-rotate.sh` generates an RSA-2048 key + CSR directly into `/data/state/certs/` using the subject string from `TLS_CSR_SUBJECT`. The key never leaves the host; the CSR (`/data/state/certs/cert.csr`) is what you submit to your corporate PKI. Until the CA signs and publishes, rotate falls back to a 30-day self-signed cert against the same key so Caddy can serve :443.
- **Pre-provisioned key** (legacy / VM-replace-resilient): set `TLS_PRIVKEY_URL=sm://<secret>` (or any supported scheme). Seed the key out-of-band before first rotate. Same real-cert fetch + self-signed fallback applies.

Both modes converge: once the CA publishes the signed chain at `TLS_FULLCHAIN_URL`, the daily rotate tick atomically swaps the fullchain in place and `SIGUSR1`-reloads Caddy. Zero key churn, zero downtime, no reload when the URL content hasn't moved.

1. Set the required env vars in `.env`:
   ```
   DOMAIN=agnes.example.com
   TLS_FULLCHAIN_URL=https://your-ca.example.com/agnes/fullchain.pem
   TLS_PRIVKEY_URL=            # empty → on-VM gen; or sm://<secret>
   TLS_CSR_SUBJECT=/C=…/ST=…/L=…/O=…/CN=agnes.example.com
   ```
2. Start with the `tls` profile + overlay (`docker-compose.tls.yml` closes host `:8000` so all traffic enters via `:443`):
   ```bash
   docker compose \
       -f docker-compose.yml \
       -f docker-compose.prod.yml \
       -f docker-compose.tls.yml \
       --profile tls up -d
   ```
3. Grab the CSR if you used on-VM gen:
   ```bash
   sudo cat /data/state/certs/cert.csr
   ```
   Submit to your corporate PKI. While waiting, Caddy is already up on :443 with the self-signed fallback.

#### Automatic rotation (mode B only)

`scripts/ops/agnes-tls-rotate.sh` is the single entry point — it handles fetch, self-signed fallback, auto-generation on missing key, atomic cert swap, and Caddy reload. Env vars it reads:

| Var | Required | Schemes | Notes |
|---|---|---|---|
| `DOMAIN` | yes | — | The hostname Caddy serves + the CN in auto-generated CSRs. |
| `TLS_FULLCHAIN_URL` | yes | `https://`, `sm://<secret>`, `gs://<obj>`, `file://` | Polled daily; rotate only reloads Caddy when the bytes change. |
| `TLS_PRIVKEY_URL` | optional | same | Empty activates on-VM gen. Set to pre-provisioned scheme (e.g. `sm://`) for VM-replace resilience. |
| `TLS_CSR_SUBJECT` | optional | — | Stamped on auto-generated CSRs. Defaults to `/CN=<DOMAIN>` if unset. Example: `/C=US/ST=Illinois/L=Chicago/O=Your Org/CN=agnes.example.com`. |

`scripts/tls-fetch.sh` at `/usr/local/bin/tls-fetch.sh` is required (generic URL fetcher used by rotate). On infra-repo-managed VMs, both scripts are installed by `startup.sh` and fired via a daily systemd timer; for manual compose deployments, copy them under `/usr/local/bin/` and wire a systemd timer (`OnBootSec=10min`, `OnUnitActiveSec=24h`, `Persistent=true`).

#### Migrating to a new domain

Changing `DOMAIN` alone makes the old hostname fail the TLS handshake the
moment Caddy reloads — old bookmarks, `agnes` CLI configs (the `server` key in
`~/.config/agnes/config.yaml`), and MCP connector URLs break with a
certificate error rather than landing on the new address. Set `DOMAIN_ALIAS`
to the hostname you are leaving and Caddy serves it too, with its own cert:

- **Browser navigation** (`GET`/`HEAD` with `Accept: text/html`) gets a notice
  page naming the new address, with an automatic forward after 15 s. A silent
  redirect would never prompt anyone to update their bookmark, so the old name
  would stay in circulation until it died. The page links to `DOMAIN`'s root
  rather than the deep path on purpose: the request URI carries a raw query
  string, and reflecting it into the HTML of a page served by the *legacy*
  origin — one browsers still hold cookies for — would be a markup-injection
  vector.
- **The MCP connector surface** (`/api/mcp/http`, `/api/mcp/sse`,
  `/api/mcp/messages/*`, the `/.well-known/oauth-*` and
  `/.well-known/openid-configuration` discovery documents) is served here
  directly instead of redirected. A cross-host redirect silently drops the
  client's `Authorization` header (Fetch standard, whatwg/fetch#1544), and
  some MCP SDKs refuse to follow a cross-origin redirect at all, so the 308
  that works for every other API call would just break the connector. Only
  the OAuth *browser* leg (`/api/mcp/http/authorize`) still 308s to `DOMAIN`:
  login, the session cookie and the consent form's same-origin check all live
  on the canonical host only, so a *new* sign-in hands the browser to `DOMAIN`
  for login and consent and the flow completes from there. The authorization *server*
  itself — issuer, token endpoint, every URL inside the discovery documents —
  stays canonical on both hostnames; only the *resource* identifier follows
  whichever hostname the client dialled.
- **Session telemetry** (`/api/otlp/*`) is passed to the app as well. The
  OTLP exporters in Claude Code and Codex do not follow redirects, so a 308
  would drop every batch from a machine still configured with the old address.
  Repoint `OTEL_EXPORTER_OTLP_ENDPOINT` (and Codex's `endpoint`) at `DOMAIN`
  anyway: the alias keeps telemetry arriving until then, it does not replace
  the change.
- **Everything else** — other API clients, the CLI, `agnes pull` — gets a
  **308** (permanent, method- and body-preserving; a 301 would turn a `POST`
  into a `GET` with the body dropped, breaking `agnes push`).

  Be clear about what that buys, though: the `agnes` CLI does **not** follow
  redirects (`cli/client.py` builds its `httpx.Client` without
  `follow_redirects`, and the parquet download path refuses them outright), and
  even a client that did would have `Authorization` stripped on a cross-host
  hop. So for the CLI the alias converts a TLS-handshake failure into a legible
  HTTP error — an improvement, but not transparent operation. **Repoint CLI
  configs at `DOMAIN`;** the alias buys time to notice, not a reprieve from the
  work.

```
DOMAIN=agnes.new.example.com
DOMAIN_ALIAS=agnes.old.example.com
SERVER_URL=https://agnes.new.example.com
```

Both DNS records must point at this host for the whole window — the alias
needs its own ACME challenge on `:80`. Drop `DOMAIN_ALIAS` once the old record
is retired; either removing the line or blanking it (`DOMAIN_ALIAS=`) is safe,
because Compose resolves an empty value to the same inert loopback address as
an absent one. Caddy cannot take both names from one variable (Caddyfile env
substitution is token-level, so `DOMAIN="a.example.com, b.example.com"` parses
as a single malformed address), which is why this is a separate knob.

The redirect is a **308**, not a 301, so `POST`/`PUT`/`PATCH` keep their method
and body — clients re-issue a 301 as a `GET` with the body dropped, which would
break `agnes push`, one of the things the "everything else" branch exists to
carry through a cutover. What a redirect cannot fix: clients strip `Authorization`
when following one to a different host, so those API callers still have to be
repointed at the new hostname. Treat that branch as a browser-grade safety net
that buys you time, not a transparent API proxy — the MCP connector surface
above is the one exception, served directly rather than redirected.

`DOMAIN_ALIAS` must differ from `DOMAIN`. Setting them equal gives Caddy two
site blocks with the same address, which it refuses to parse — taking the
primary site down on the next reload, not just the alias. Terraform rejects it
at plan time and the startup script ignores it with a warning.

The alias site carries no `tls` directive, so automatic HTTPS picks the issuer
per name — which means the legacy name gets its certificate from public ACME
even when `CADDY_TLS` points the primary site elsewhere. On a **corporate-PKI
deployment** (certs on disk, no public ACME reachability) put both names on
one SAN cert instead of setting `DOMAIN_ALIAS`.

Three things behave differently after a `DOMAIN` change and are worth checking
in the same pass — the first two must be changed immediately, the third keeps
working on its own but is worth tracking:

- **The two MCP origin pins — `AGNES_BASE_URL` (takes precedence when set)
  and `SERVER_URL`** — fix the public origin used for the MCP issuer, the
  consent form's same-origin check, magic links and the sandbox's
  `AGNES_SERVER`, and they are what activates the alias-aware metadata above.
  A stale value leaves the MCP consent POST failing its same-origin check and
  defeats the alias passthrough: the app treats the pinned origin as the
  canonical host, so a pin still naming the *old* host keeps the MCP issuer
  there and turns the alias-aware metadata into a no-op. `SERVER_URL` is
  **sticky across a reboot** — the startup script preserves an existing
  `.env` value rather than regenerating it — so after a cutover confirm every
  pin that is set already names the *new* host; only a VM recreate is
  guaranteed to pick up a change made elsewhere. `PUBLIC_URL` /
  `server.public_url` in `instance.yaml` are a *separate* setting for public
  links (Slack deep links, the `/mcp-connect` snippets, data-app URLs); update
  them too if set, but they do not stand in for the two pins above.

  `SERVER_URL` has one reader of its own: it is the **only** source of
  password-reset and account-setup links (`app/auth/providers/password.py`
  does not consult `AGNES_BASE_URL`). A stale value mails those links on the
  legacy hostname, where the browser branch above links only to the new root —
  the token is dropped, and on a password-only instance nobody can set or
  reset a password. Neither pin affects OAuth redirect URIs: every provider
  builds those from the incoming request.
- **The Google OAuth client** — add
  `https://<new-domain>/auth/google/callback` to its authorized redirect URIs
  (and the origin) *before* the cutover; adding one does not invalidate the old.
  With BigQuery passthrough on, add `https://<new-domain>/api/source-credentials/callback`
  as well (see [BigQuery passthrough](#bigquery-passthrough-per-user-google-credentials)).
  A domain new to the consent screen must be listed there first — see
  [Custom domain: when someone else holds the DNS zone](#custom-domain-when-someone-else-holds-the-dns-zone).
- **Existing MCP connectors** configured with the *old* hostname keep working
  through the passthrough above — nothing forces a reconnect. Repoint them at
  `DOMAIN` anyway before the old DNS record is retired; the alias is a bridge,
  not a permanent second name. Their tokens carry the old hostname as their
  RFC 8707 resource, which the token check accepts only while `DOMAIN_ALIAS`
  names it — retiring the alias makes those clients sign in once more (the
  refresh is refused with `invalid_grant`, which is the re-authorize signal
  every MCP client understands). One caveat: a client that already failed
  between the cutover and the release that added this passthrough may need a
  manual remove/re-add rather than just resuming on its next call — the MCP
  TypeScript SDK (the engine behind Claude clients) caches discovery state
  from its first attempt and does not re-validate `resource` against a fresh
  fetch. The liveness signal for retiring the alias is the Caddy alias's own
  access log (a site-scoped `log` directive, so `docker compose logs caddy |
  grep '"host":"<old-domain>"'` isolates it): it goes quiet once every
  connector has moved. The `resource` column of `oauth_refresh_tokens` is
  inventory, not liveness — rows are never deleted and rotation preserves the
  original value, so a query for non-revoked, unexpired refresh tokens naming
  the old hostname lists the grants that *could* still come back, not the
  ones in use.

On module-provisioned VMs `domain` / `domain_alias` are per-VM fields on
`prod_instance` / `dev_instances`, rendered only by the startup script, which is
in `ignore_changes` — the apply alone changes nothing on a running VM. Two ways
to get the change onto it:

- **Live cutover.** Edit `DOMAIN`, `DOMAIN_ALIAS`, `SERVER_URL` (and
  `AGNES_BASE_URL`, if set) in `/opt/agnes/.env`, then run
  `cd /opt/agnes && docker compose --profile tls up -d`, with the Terraform
  change landing in the same session to keep the next recreate correct. Do not
  skip `SERVER_URL`: the startup script keeps an existing value as an operator
  override on every boot, so a reboot will not correct it.
- **Recreate** (`terraform apply -replace` on the instance). `/opt/agnes` is on
  the boot disk, so `.env` is written from scratch and `SERVER_URL` is derived
  from the new `domain` — nothing to edit by hand. Caddy's storage is on the
  data disk (`/data/caddy`) and survives the replacement, but a certificate is
  issued for an exact set of identifiers and the store holds only the old
  name's, so the first start on a new name orders a new certificate anyway —
  and every name the instance lands on during the window spends one against
  that name's own rate limit. Keep recreates rare while the name is in flux.
  `deletion_protection = true` blocks the replacement, so it is off → recreate
  → on.

Either way, a post-apply health probe keyed on the domain output fails on the
apply that changes `domain`: the running VM does not serve the new name until
the `.env` edit or the recreate. That failure is expected — do not let it hold
up the recreate.

#### Artifacts reader host

The bundled `Caddyfile` has a third, optional site block for the Artifacts
reader host ([`docs/artifacts.md`](artifacts.md)). Set
`AGNES_ARTIFACTS_HOST=hub.<DOMAIN>` in `.env` and point that name's DNS
record at this host. With public ACME, Caddy obtains its own Let's Encrypt
certificate for it (HTTP-01 on `:80`, like the alias) and proxies it to the same
app. With your own CA (the corporate-PKI path, `CADDY_TLS` unset), the reader
host must be a subject alternative name of the loaded certificate:
`agnes-tls-rotate.sh` adds `AGNES_ARTIFACTS_HOST` to the CSR when it is already
in `.env` and logs an `ERROR` for a fetched fullchain that lacks a required
name; it keeps the installed certificate instead only when that one is
CA-issued, matches the key, still covers the name and stays valid for two
more days. Until a covering certificate is loaded Caddy may attempt public
ACME for the name; set the host in `.env` before the first CSR. Details,
including the full rule:
[`on-prem-deployment.md`](on-prem-deployment.md#artifacts). Unset or
empty, the block sits on an inert loopback address, like `DOMAIN_ALIAS`. The
block adds no framing or content headers — the app sets the reader host's
own. The `customer-instance` Terraform module writes the variable for you
(`artifacts_enabled`, with the prod host `artifacts.<domain>` unless
`artifacts_host` names another). Setting only `artifacts.host` in
`instance.yaml` does not reach Caddy.

#### Reverse-proxy access logs — outbound MCP OAuth callback

`GET /api/mcp/oauth-client/callback?code=…&state=…` (the outbound MCP OAuth
connect flow, 2026-07-30 spec) carries a single-use authorization code and a
signed state token in its query string. Agnes's own `uvicorn.access` logger
already strips the query string for this one path before writing a line —
but a TLS-terminating reverse proxy in front of Agnes (Caddy, nginx, an LB)
logs the request line independently and is not covered by that in-process
filter. If your proxy's access log records the full request URI, add a
path-scoped rule to drop or truncate the query string for
`/api/mcp/oauth-client/callback` the same way you would for any other
credential-bearing URL.

#### MCP SSE takes the token in the header only

The MCP SSE transport accepts the bearer token only in the `Authorization`
header. A request that carries the token as a `?token=` query parameter is
refused like an unauthenticated one (`401 no_token`): a token in a URL lands
in the access log of every intermediary that records request URIs (CWE-598).
Every connection snippet Agnes hands out on the MCP connect page sends the
header.

#### VPN/intranet-only instances — MCP connector reachability

An instance reachable only on a private network (VPN, an intranet hostname or
address) serves **in-network MCP clients normally** — the MCP endpoints
(`/api/mcp/http`, `/api/mcp/sse`) answer any request that reaches them,
authenticated the same way as everywhere else on the deployment.

The gap is **cloud-side connector clients**: a client whose connector setup
resolves the endpoint URL from outside your network (e.g. a hosted
assistant's own connector registry, configured from a browser that never
joins the VPN) cannot reach a private-network address at all — the
connection fails outright, no matter how correctly it is configured. Three
supported responses, pick one:

1. **Expose the endpoint.** Put a TLS-terminating reverse proxy in front of
   Agnes that is reachable from the public internet and authenticates the
   same way as the rest of the deployment (see [TLS](#tls-optional) above).
   This is the only way to make a cloud-side client work with full RBAC
   access as the authenticating user.
2. **Run a scoped outbound tunnel.** If exposing the whole instance is more
   than you want, run your own outbound tunnel (Agnes never owns or creates
   a Cloudflare or Tailscale account — this is an operator-side networking
   decision) that forwards only the paths you choose while the rest of the
   instance stays on the VPN. **Additive, not a replacement**: in-network
   clients keep reaching Agnes over the VPN exactly as before — the tunnel
   is a second, narrow door for the specific paths its allowlist forwards,
   not a way to route VPN traffic differently or a switch that turns the
   VPN posture off. Two options, same underlying idea — one outbound
   tunnel, a path allowlist deciding what it forwards:

   - **Option A — agent-only tunnel (recommended).** Expose only the
     agent-as-API runtime surface: `POST /api/v1/agents/{slug}/responses`
     and its session/job companions (`app/api/agent_runtime.py`,
     `app/api/agent_sessions.py`, and the "remember" tool in
     `app/api/agent_memory.py`, all mounted at `/api/v1`). That surface
     is Bearer-**PAT**-authenticated (not a browser session) and scoped to
     exactly one `'selected'`-mode agent — its effective authority is the
     intersection of the agent's declared scope and its owner's own grants,
     enforced live on every brokered request
     (`src/agent_scope_intersection.py`), so it can never exceed what the
     owner who minted the PAT could already do. Nothing under this surface
     needs `SERVER_URL`/`PUBLIC_URL`/`AGNES_BASE_URL` set — the tunnel's own
     public hostname is simply where the external caller points its `POST`;
     the agent runtime and session routers derive nothing from the
     request's public origin (contrast the MCP-OAuth issuer machinery in
     `app/auth/public_url.py`, which is unrelated to this path and does need
     the instance's public origin pinned).

     This is a plain REST endpoint, not an MCP server — it does **not**
     register as a connector in Claude Desktop or Claude.ai (their connector
     settings only speak the MCP protocol; see Option B for that). Once the
     tunnel is up and a PAT is minted, the whole integration surface is a URL
     plus a bearer token: any HTTP-capable caller — a script, a backend job,
     or a no-code automation tool's "HTTP request" node — can call it
     directly with no Agnes-side code to write.

     Deliberately **excluded** from the tunnel's allowlist, even though they
     live under the same `/api/v1/agents/*` prefix: bare agent create/list/
     get/put/delete, `/scope`, `/tokens`, `/memories*`, and `/webhooks` —
     every one of those is management-only and gated by
     `require_session_token` (`app/api/agents_admin.py`,
     `app/api/agent_webhooks.py`), which already rejects a bare PAT. The
     allowlist excludes them anyway, at the network edge, as
     defense-in-depth — a PAT that somehow reached one of these routes
     should find no route there at all, not merely a 403.

     Templates for both tunnel tools:
     [`infra/examples/vpn-agent-tunnel/`](../infra/examples/vpn-agent-tunnel/)
     (`cloudflared-ingress.yml` and `tailscale-serve.sh`, with the full path
     allowlist and the reasoning behind each exclusion in the README there).

     **Recipe:**
     1. **Inside the VPN**, the agent's owner creates a `'selected'`-mode
        agent (`/agents` builder, or `agnes agent create`) and mints a PAT
        scoped to it: `agnes agent token <slug> --name external-integration`.
        Nothing about this step touches the tunnel — the PAT is a normal
        bearer credential, just like any other.
     2. The **operator** sets up the outbound tunnel per the template that
        matches their tool, pointing its ingress/serve rules at this Agnes
        instance's local address (e.g. `http://127.0.0.1:8000`) and
        publishing a tunnel-only hostname — not the instance's internal one.
     3. The external automation calls `POST
        https://<tunnel-hostname>/api/v1/agents/<slug>/responses` with
        `Authorization: Bearer <PAT>` (plus whatever session/usage/artifact
        calls it needs from the same allowlist). Hand the automation the PAT
        only — never a management endpoint, and never a session cookie.

   - **Option B — full-connector tunnel.** For operators who want the
     complete "Claude as my assistant" experience despite being VPN-only,
     expose `/api/mcp/http*` and `/.well-known/*` instead — the same
     general, OAuth-authenticated MCP connector already documented as the
     normal manual-connector flow at `/home#connect` (any signed-in
     user, full RBAC access as that user). This is the option that actually
     shows up in Claude Desktop/Claude.ai's own connector settings (Option
     A's plain REST endpoint does not); once connected, the signed-in user
     gets Agnes's tools inside their normal chat, not a single named agent's
     persona. This is the existing connector, unchanged; a tunnel in front
     of it is the only new part, and it is a materially bigger exposure than
     Option A — every RBAC-visible resource for every user who authenticates
     through it, not one agent's scoped authority.
3. **Accept the surface doesn't apply, and hide it.** If in-network clients
   are the only ones you support and you don't want to run a tunnel either,
   set `mcp.connector_ui_enabled: false` in `instance.yaml` (or
   `AGNES_MCP_CONNECTOR_UI_ENABLED=0`) — see [`CONFIGURATION.md`](CONFIGURATION.md).
   This hides the setup for clients that reach Agnes from their vendor's
   cloud (the Claude connector for claude.ai and Claude desktop, and
   ChatGPT); the in-network setups (Claude Code, Codex, Cursor, VS Code,
   `/mcp-connect`, the CLI) stay. **UI only** — the MCP endpoints
   themselves keep serving in-network clients exactly as before; this does
   not disable the MCP protocol.

### Upgrades (manual)

The operator of the instance owns upgrade and activation. Check the instance's
actual application digest, schema, compose overlays and update owner first;
a tag in `.env` alone does not establish the running release. A sealed native
release or runtime overlay may intentionally disable the ordinary upgrade tick:
use that deployment repository's native upgrade procedure, preserving its backup
and restore gates, rather than recreating its VM or bypassing the overlay.

For ordinary releases, prepare the candidate sandbox and matching `apps-runner`
first when Docker chat is configured. The sidecar must report integer
`container_identity_protocol: 1` to the candidate gateway. Then run the candidate
image's `python -m app.db_migrate` with the deployment's Postgres connection
before replacing serving containers (the Postgres compose chain provides the
`migrate` one-shot service). Stop on any failed preparation, capability probe or
migration; an arbitrary cached sandbox or older overridden sidecar is not a
fallback. [Schema rehearsal and rollback](migrations.md#copilot-upgrade-and-rollback)
apply before upgrade even if the Copilot rollout is off.

After those preflights, the source-checkout path is:

```bash
cd /opt/agnes
git pull
docker compose -f docker-compose.yml -f docker-compose.prod.yml pull
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

For a source-less host, extract host artifacts from the same immutable image;
see the [on-prem upgrade sequence](on-prem-deployment.md#upgrades). The managed
cron path uses `agnes-auto-upgrade.sh` and the startup template in
`infra/modules/customer-instance`; it already runs candidate migrations before
serving adoption. It does not replace a deployment repository's sealed-native
upgrade procedure.

For Copilot rollout, the instance operator first deploys and checks a branch
canary, then verifies the normal development-channel adoption, and only then
advances customer release channels through their release/RC checks. A merge that
publishes the application's `:stable` build can update an instance configured to
follow that tag; it does not advance a fleet `release_channel: stable` manifest.
Branch-following test instances use the existing `follow_tag` contract, not a
manual candidate-image copy for each push. Keep these decisions in the
repository that owns the instance; changes to this reusable module do not change
external instances by themselves.

Activation uses [one validated admin save](CONFIGURATION.md#copilot-model-routing)
for the selected Docker/Copilot engine and its independent prerequisites, followed
by the existing process restart targets. Check ordinary chat, model pins,
preparation, queued Stop, background completion, live-off/re-enable and retained
usage before advancing the rollout. The rollout switch does not hide schema or
Docker transport compatibility changes.

### Health checks & external monitoring

Two health endpoints serve different audiences:

| Endpoint | Auth | Response | Use for |
|---|---|---|---|
| `GET /api/health` | None | `{"status": "ok"}` | Load balancers, Docker `healthcheck`, uptime pings |
| `GET /api/health/detailed` | Bearer token | `{"status", "version", "services": {...}}` | Dashboards, alerting rules, `agnes diagnose`/`agnes status` CLI |

The Docker Compose `healthcheck` uses the minimal endpoint (`curl -sf http://localhost:8000/api/health`). For external monitoring tools (Datadog, Prometheus, UptimeRobot, etc.) that need service-level detail (DuckDB status, sync freshness, user count), point them at `/api/health/detailed` with an `Authorization: Bearer <token>` header. With Artifacts enabled the response also carries an `artifacts_store` check (object-store reachability, a warning rather than an error when it fails; see `docs/artifacts.md` → *Store probe*). Any authenticated user can call it; a personal access token (`agnes admin create-pat`) works well for service accounts.

### Scheduler tuning

The scheduler sidecar (`services/scheduler/__main__.py`) fires periodic
HTTP calls against the main app. Job cadences are configurable via env
vars on the scheduler container:

| Env var                            | Default | Purpose                                       |
| ---------------------------------- | ------- | --------------------------------------------- |
| `SCHEDULER_DATA_REFRESH_INTERVAL`  | `900`   | seconds between `POST /api/sync/trigger`      |
| `SCHEDULER_HEALTH_CHECK_INTERVAL`  | `300`   | seconds between `GET /api/health`             |
| `SCHEDULER_SCRIPT_RUN_INTERVAL`    | `60`    | seconds between `POST /api/scripts/run-due`   |
| `SCHEDULER_TICK_SECONDS`           | `30`    | loop polling cadence; must be ≤ smallest interval above |

`/api/sync/trigger` walks `table_registry`; tables with a per-row
`sync_schedule` (`every Nm` / `every Nh` / `daily HH:MM[,...]`) are
filtered to only those due for sync since their last run. Tables without
a schedule continue to run on every tick. The marketplace job runs at
`daily 03:00` UTC and is not currently env-tunable.

`/api/scripts/run-due` walks `script_registry` and runs each deployed
script whose `schedule` says it is due. Scripts in the `running` state
are skipped on subsequent ticks until the previous run writes a terminal
status. The endpoint requires admin auth (the sidecar's
`SCHEDULER_API_TOKEN` resolves to a synthetic Admin user).

#### Caveats

- **Schedule quantization rounds up.** The schedule grammar has minute-
  level resolution. Non-multiples of 60 seconds round UP to the next
  minute (`SCHEDULER_DATA_REFRESH_INTERVAL=90` → `every 2m`, not `every 1m`)
  so a job never fires more often than configured. Sub-minute values
  clamp to `every 1m`. Use multiples of 60 for predictable cadence.
- **A crashed BackgroundTask can leave a script stuck in `last_status='running'`.**
  The next sidecar tick will skip the stuck script forever. Recovery is
  manual: open a DuckDB shell on `system.duckdb` and run
  `UPDATE script_registry SET last_status = NULL WHERE id = '<id>';`
  Auto-recovery via max-runtime detection is intentionally out of scope
  for v0; revisit if it happens in practice.

## The `-rich` image variant (office documents)

The standard image ships the `embeddings` extra: CPU-only `torch`,
sentence-transformers and scikit-learn, plus the bge-m3 and bge-small weights, baked
in under `HF_HOME=/opt/agnes-models/huggingface`. That gives hybrid
(semantic + lexical) Collections retrieval and session-analysis topic
clustering on every instance. It costs about 3.5 GB of image (bge-m3 weights are about 2.2 GB). The process
that first embeds loads the model and holds it: about 2.3 GB more memory for
bge-m3 and about 0.5 GB for bge-small, in each of the worker (topic clustering,
the backfill) and the API process (Collections search). On a CPU bge-m3 embeds about 0.6
chunks per second and bge-small about 9 (900-character chunks, one machine); a
model server set under `search.embeddings` replaces the built-in model for
artifacts and collections, and their text and search queries go to that server.
With a bge-m3 model so do the Brain's open knowledge questions, source gaps and
the memory items compared with them. Notes, session analysis and company memory search
always use the built-in model; the worker and the API process still load that
model on demand.

Chunks indexed before an instance had the extra have no vector. The
`corpus-chunks-embed` job fills them in, with no re-ingest. The scheduler
starts it every 15 minutes, and each run lasts up to a minute. While chunks
are still missing a vector, a run queues the next one as soon as it ends,
carrying on from the last chunk it reached. When a pass that began partway
through the table reaches its end, it goes back to the beginning once, so a
chunk added behind it in the meantime is not missed. The follow-up run has a lower
priority than other queued jobs, so the backfill runs back to back until
it is done and other LIGHT-lane jobs still go first. Each run holds one of
the two LIGHT-lane slots for at most about a minute.

Document search chunks indexed before chunks carried page numbers have no
page. An admin can fill them in with `POST /api/jobs` and
`{"kind": "corpus-chunks-pages"}`. The job only sets the page: it never
deletes, re-chunks or re-embeds anything, so search works unchanged while it
runs. It runs in one-minute slices on the extraction lane until it has visited
every file, and a file whose stored text no longer matches its chunks keeps no
page. It is not scheduled. A worker restart does not stop it: the queued or
interrupted slice is picked up again, so check the job list before starting
another run. Files that already have pages are never touched twice. PDFs synced from SharePoint are held back unless the
admin starts it with `{"kind": "corpus-chunks-pages", "payload":
{"scan_ocr_never_used": true}}`: a scan transcribed by scan OCR before page
numbers shipped can hold a rule line that reads as a page break, and nothing
on file says which PDFs were scans. Send that only if scan OCR has never been
switched on for this instance; a run without it reports how many PDFs it held
back. Even with it, PDFs marked as triaged transcripts, and every SharePoint
PDF while scan OCR is switched on, keep no page. The same caution applies to
re-indexing: a re-indexed SharePoint PDF keeps no page until the sync converts
it again or a confirmed run of this job fills it.

The model encodes on half the CPUs of the container it runs in, at most
four threads: one thread on the default two-CPU app container, four on a
container with eight or more. On bge-small one thread embeds about 10–20 chunks a second (bge-m3: about 0.6 on a CPU),
or roughly 36,000–72,000 an hour. So 10,000 chunks take about 10–20 minutes,
100,000 take two to three hours and a million take about a day. Four
threads are roughly twice as fast. While a backlog drains, those threads
stay busy.

One capability stays an optional extra, because it adds layout models on
top of torch:

| Extra | Without it | With it |
|---|---|---|
| `docling` | `.docx` / `.pptx` are read by markitdown from the `extraction` extra the default image ships — text and headings, tables flattened | Docling's layout-aware parsing takes precedence for office documents: tables and reading order survive |

Instances that need it run the `-rich` variant.

**Build and publish it** with the `Rich image (docling + embeddings)`
workflow (`.github/workflows/image-rich.yml`, `workflow_dispatch`). It
builds the same commit with the extras appended and publishes
`:<channel>-rich` (e.g. `stable-rich`), plus version- and SHA-pinned tags.
The workflow asserts the capabilities inside the built image before
finishing, so a variant whose extras silently failed to install cannot ship
looking identical to a working one.

Locally, the same thing:

```bash
docker build --build-arg EXTRA_EXTRAS=",docling" -t agnes:rich .
```

**Point an instance at it** by setting its image tag to `stable-rich`
(Terraform: the `image_tag` variable; Compose: the `image:` line). Nothing
else changes — same code, same schema, same configuration.

**Check which one is running:**

```bash
docker exec <container> python -c "from src.ingest.text_extract import docling_capability; \
print(docling_capability())"
```

`True` is the rich image, `False` the standard one. An
office upload is rejected only on a build with neither parser — no
`extraction` extra and no `docling` — and the rejection reason then names
both rather than leaving the operator to guess.

Every other allowlisted format is readable on **both** images: `.eml` and
`.epub` are parsed by the standard library, with no extra. `.msg` (Outlook's
binary format) is not on the upload allowlist at all — no parser for it ships
on either image, so an upload containing one is refused in the response rather
than accepted and rejected afterwards. Mail exported as `.eml` works
everywhere.

### Moving Collections to a model server

On an instance with stored built-in vectors, setting `search.embeddings.url` and
`.model` starts a fill: search keeps the built-in model until the new vectors are
there ([Configuration](CONFIGURATION.md)). For more than a million chunks:

1. Upgrade with the endpoint unset and wait until the Postgres row
   `embedding_serving` with `key = 'search'` and `model = 'builtin'` exists (any
   search or run of `corpus-chunks-embed` writes it). The instance then cannot be
   taken for one that already uses an endpoint.
2. Check that `idx_corpus_chunks_missing_embedding` exists and is valid; the
   upgrade skips it on a large table and logs the `CREATE INDEX CONCURRENTLY`
   statement. Without it the job keeps walking the whole table after the switch.
3. Plan the disk: a vector goes beside the old one where a chunk already has one,
   about 4 KB per chunk for 1024 dimensions. Old vectors are not removed after
   the switch. Keep the `search_index_mirror` switch off while an instance moves
   this way: the search index does not yet copy these vectors correctly. Nothing
   reads Collections from that index.
4. Set the endpoint. Progress is the table `embedding_fill` (`after_id` is the
   position, `found` the chunks embedded in this pass); `done` means a full pass
   found nothing left.

Rolling the application back to an earlier version after the switch makes it
embed again, in place, the chunks whose new vector is stored beside the old one.

## Which path should I pick?

| | Terraform | Docker Compose |
|---|---|---|
| Setup time | ~45 min first customer, ~15 min each subsequent | ~30 min |
| Infra-as-Code | Full (all resources in git) | Partial (compose.yml only) |
| Secret storage | GCP Secret Manager | `.env` file on host |
| Upgrades | Auto via cron, gated prod apply | Manual `docker compose pull` |
| Backups | Daily GCP snapshots, 30-day retention | You set up yourself |
| Monitoring / alerts | GCP Uptime Checks + alert policy | You set up yourself |
| TLS | Caddy + corp cert, auto-rotated from URL | Caddy + corp cert, manual or user-scripted rotation |
| Best for | Multi-tenant SaaS, production | Single-instance self-host, learning |

## Multi-process

Opt-in only. The default is one `all`-role process with the `memory`
coordination backend, and nothing in this section applies to it. Two
shapes use it: the extraction worker lane (`extraction_worker_enabled`,
where the web stays one process) and the `mtier` role-split profile
(`docker-compose.mtier.yml`, two `api` processes and a `gateway` behind
`deploy/caddy/Caddyfile.mtier`).

`AGNES_ROLE` (env or `instance.yaml::deployment.role`) selects which planes a
process serves: `api`, `gateway`, `worker`, or `all` (default — today's
single-process behavior, no new requirements).

Any multi-process topology (role split, or `UVICORN_WORKERS > 1`) must set:

- `DATABASE_URL` (or `database.backend`) — Postgres app-state,
- `JWT_SECRET_KEY` and `SESSION_SECRET` — explicit shared secrets,
- `coordination.backend: redis` — shared coordination (see the m-tier profile).

The app refuses to start otherwise, naming what is missing. Probes:
`/healthz` (liveness), `/readyz` (readiness — background write-canary with
hysteresis; point LB health checks here). `/api/health` is unchanged.
Try it: `./scripts/dev/mtier-smoke.sh`.

With hosted data apps on, something on the `agnes-dataapps-internal` network
must answer the name `app` on port 8000: app containers clone their
repository from `http://app:8000` and send their Agnes API calls there
(`src/data_apps/spec.py::AGNES_INTERNAL_URL`). A split that retires the `app`
service gives every service that runs the `api` role an `app` alias on that
network (`api` below; `api1` and `api2` under `docker-compose.mtier.yml`, where
both replicas take the alias and Docker DNS returns either):

```yaml
api:
  networks:
    agnes-dataapps-internal:
      aliases: [app]
```

Without it every deploy fails with `Could not resolve host: app`.

The `worker` role runs the durable job queue's worker runtime instead of
handling HTTP traffic: three lanes — heavy (`data-refresh`, `jira-refresh`),
light (`marketplaces-sync`, `session-collector`, `corporate-memory-improve`) and
agent (`agent_response`, four slots, so long agent turns never queue behind
scheduled maintenance) — each claim rows off the `jobs` table with a lease + retry lifecycle and
run the corresponding handler. The scheduler now enqueues these kinds via
`POST /api/jobs` and returns immediately instead of calling their HTTP
endpoint and waiting; a handful of cheap or not-yet-migrated rows still
call their endpoint synchronously (full split in
[`jobs-classification.md`](jobs-classification.md)). Inspect the queue
with `agnes admin jobs list` (`--status`/`--kind` to filter) or
`agnes admin jobs show <job_id>` for one row.

A fourth, opt-in lane — `extraction` (document extraction, part of the
SharePoint connector and off by default with it; see the `extraction:`
block in `config/instance.yaml.example` and
[`architecture.md`](architecture.md#background-jobs)) — is normally split
into its own process via the `extraction-worker` Compose service
(`docker-compose.yml`, profile `extraction-worker`, `AGNES_ROLE=worker`,
`AGNES_WORKER_LANES=extraction`). Starting that service is itself a role
split: flipping `sharepoint.enabled: true` and the Compose profile is not
sufficient on its own — the three prerequisites above (Postgres app-state,
explicit secrets, `coordination.backend: redis`) must already hold, or
`validate_deployment` refuses to boot that container exactly like any other
role-split process.

On a VM provisioned by the Terraform module
(`infra/modules/customer-instance`), none of this is assembled by hand —
the startup script owns `.env` and `COMPOSE_FILE`, so hand edits are
reverted on the next recreate. Instead set the per-instance
`extraction_worker_enabled = true` (default off). The module then renders
the Redis coordination backend, the `.env` coordination declaration, an
`AGNES_SHAREPOINT_ENABLED=1` line (the whole SharePoint connector, not just
extraction — see the migration note in
[`feature-flags.md`](feature-flags.md)), and an always-on
`extraction-worker` service into the boot path. By DEFAULT the service gets
no `image:` override at all and inherits the SAME image/tag as
`app`/`scheduler` (`AGNES_IMAGE_REPO`/`AGNES_TAG`), since the built-in
extraction pipeline needs nothing bundled that image does not already
carry — this is what keeps the worker from drifting behind the app as the
fleet auto-upgrades. The module-level `extraction_worker_image` can still
pin the worker to a DIFFERENT tag for a deliberate, temporary reason (a
canary, holding the worker back mid-rollout); leaving such a pin in place
risks the exact crash loop the default avoids once the app migrates the
database past what the pinned image's Alembic head knows — see that
variable's own description. Because these ride `.env` (env overrides
`instance.yaml` — the same posture `app/coordination/factory.py` already
uses for the coordination backend itself), the TF flag alone activates
`corpus-extraction` end to end — no applier-owned edit of `instance.yaml`
on the VM's data disk is needed for the ordinary case. The startup script
is under `lifecycle.ignore_changes`, so flipping the flag on an existing VM
takes effect only through a VM recreate (`terraform apply
-replace=<vm address>`); the Postgres app-state and explicit-secrets
prerequisites above remain yours to satisfy — on a DuckDB app-state
instance the app still refuses to boot, naming the missing piece.

(The module-level `extraction_producer_command` variable, from the retired
external-producer design, is still accepted for tfvars compatibility but is
no longer read — see its `variables.tf` description.)

If any SharePoint scope is anonymize-marked, provision the per-instance
pseudonym key **before the first run** — generation, `runtime_secret_env`
delivery, and why this key must never be rotated are in
[`anonymization.md`](anonymization.md#provisioning-the-key-on-a-deployment);
without it the `corpus-extraction` job fails cleanly, naming the missing
variable.

**Scaling the extraction lane.** `extraction.concurrency` (`instance.yaml`)
/ `AGNES_EXTRACTION_CONCURRENCY` (env, takes precedence) sizes how many
`corpus-extraction` jobs run at once — default 1, clamped to `[1, 8]`,
resolved once when the worker process starts (a change needs a worker
restart, there is no live-reload). This is parallelism ACROSS connections,
not within one: the per-connection idempotency key still guarantees at
most one in-flight job per connection, so raising `concurrency` only lets
*different* connections extract concurrently — it does not shard one large
connection into parallel chunks (that is a separate, unimplemented
direction; see the design note in the PR that introduced this setting).
Each slot is one full extraction run inside the worker process — the crawl,
the document conversion and the LLM pass all run in-process (there is no
external subprocess; the pipeline is built in) — so this is memory/CPU math,
not a free lunch: the `extraction-worker` compose service's default 4g/2cpu
(`AGNES_EXTRACTION_WORKER_MEM_LIMIT`/`AGNES_EXTRACTION_WORKER_CPUS`) is
sized for exactly ONE concurrent run. `concurrency: 3` on connections whose
runs peak around 1.2 GiB each wants roughly `AGNES_EXTRACTION_
WORKER_MEM_LIMIT=6g` (headroom over the naive 3.6 GiB, not just the raw
multiple) and `AGNES_EXTRACTION_WORKER_CPUS` raised to match — measure your
own runs' footprint rather than assuming this example holds.

`extraction.schedule` and `extraction.timeout_s` are editable from
`/admin/server-config` (or `agnes admin config export` / `apply`), reversing the
`extraction` section's original deploy-time-only stance — the connector's
own on/off state lives separately on `sharepoint.enabled`
(`AGNES_SHAREPOINT_ENABLED`), not in this section. Neither leaf carries a
deploy-time env override: the `AGNES_EXTRACTION_PRODUCER_*` locks went away
with the external producer mode they pinned (`extraction.producer.*` keys
are no longer read — see `config/instance.yaml.example`), so both are plain
writable fields on every deployment shape. The panel's read-only
"set by deployment (Terraform)" rendering and the `409
field_locked_by_deployment` refusal remain the general mechanism for any
leaf a deployment pins via an env var; no `extraction` leaf is one today.

### Public web asset delivery

Caddy serves the main site's public, hashed SPA assets from the read-only
`./static` bind mount. The application still serves HTML and answers requests
for files outside that cache, including on installations that run without
Caddy. The reader host and protected download routes keep their normal access
checks. On VM startup the publisher uses the same image as the host configuration. The auto-upgrader publishes the next image's assets before
replacing the application, keeps the previous assets for open tabs, and keeps
any assets still in use during a rolling upgrade. A Caddy restart preserves
these files on the host. If publication fails, the host detaches the cache
and the application serves its own files. If detachment fails, the host
keeps the previous release.

On an existing host, seed the cache before the first upgrade that introduces
this feature, because the currently installed auto-upgrade script has yet to
learn the publication step. For a manually upgraded Compose installation, run
the same publication step before each update. From the directory holding
`docker-compose.yml`, with the candidate image already pulled:

```bash
candidate=$(docker create "$release_image")
python3 scripts/ops/agnes_publish_spa_assets.py ./static/spa-static "$candidate" "$(docker compose ps -q app)"
docker rm "$candidate"
```

Use the publisher from the candidate image's `/opt/agnes-host/scripts/ops/`
if the host has only the Compose files. Omit the previous container argument
for a fresh setup. For separate API replicas, pass the IDs of all running API
replicas whose HTML a client may have received. Run this step before switching
the Compose image and let the publisher finish successfully. After the upgrade,
check a hashed asset from the preceding version and a new one against the
main host. Both should still answer with `200` and an immutable cache header.
Keep the `./static` directory across releases to preserve open tabs.

### Several single-process api replicas

A role split that needs more than one process for the api role runs it as
several api replicas with one uvicorn process each, not as one container with
`uvicorn --workers N`. Behind one upstream, the workers of a single container
share a listening socket and Caddy reuses its most recently used keep-alive
connections, so a few processes carry most requests and the rest idle; a
request on a busy process waits for that process's GIL after every database
round trip, so latency rises with total load even while the container has CPU
to spare. Separate replicas let Caddy choose a process per request.

- **Name the replicas `api1` … `apiN`** next to the `worker` and `gateway`
  services, as `docker-compose.mtier.yml` does. `agnes-auto-upgrade.sh` takes
  the rolling path when the compose configuration defines `worker`, `gateway`
  and at least one service named `api` followed by digits: it recreates
  `worker` and `gateway`, then each `api<N>` replica on its own, starting the
  next only after the previous one answers `/readyz`, and then converges the
  remaining services. Without that shape it recreates everything at once. On that rolling path, after the last replica is ready and before the
  remaining services, it converges each proxy (`caddy`, `caddy-mtier`) on
  its own (Compose leaves an unchanged proxy running) and waits until it
  answers its admin endpoint (`127.0.0.1:2019` inside the container, as the
  shipped Caddyfiles leave it); a proxy with the admin API turned off stops
  the rollout there.
- **Run one process per replica**: `AGNES_ROLE=api`, `UVICORN_WORKERS=1` and
  `WEB_CONCURRENCY=1` (uvicorn reads `WEB_CONCURRENCY` when `--workers` is
  absent), and drop a `--workers N` inherited from the old service's command
  or set it to `--workers 1`. Check that each container runs one serving
  process.
- **Retire the old container**: when the replicas replace an existing `api`
  service, note its container id (`docker compose ps -q api`) before changing
  the compose files. These steps are for the base `caddy` service; the
  `mtier` profile writes its replicas into `Caddyfile.mtier`, which
  `caddy-mtier` reads only at start (`--force-recreate` it after an edit).
  Retire it in this order: every replica answers
  `/readyz`, the `caddy` service was recreated with the new
  `AGNES_API_UPSTREAM` (`docker compose --profile tls up -d --no-deps caddy`;
  an auto-upgrade run includes Caddy only when the `tls` profile is set in
  `COMPOSE_PROFILES` or `certs/fullchain.pem`, `certs/privkey.pem` in the
  state directory and the Caddyfile are all non-empty, and its own Caddyfile
  comparison does not notice a change confined to `AGNES_API_UPSTREAM`), and
  each proxy handler of the running Caddy dials what it should: every API
  handler exactly the replicas, the gateway handlers the gateway, none
  `api:8000`, and the two MCP stream handlers either the `api<N>-stream`
  aliases or, with `AGNES_API_STREAM_UPSTREAM` left empty, nothing (`[]`; they
  never match then) (one line per handler:
  `docker compose exec -T caddy wget -qO- http://127.0.0.1:2019/config/ | python3 -c "$PRINT_UPSTREAMS"`
  with `PRINT_UPSTREAMS` set to the snippet below), with
  `AGNES_API_STREAM_UPSTREAM` set every address in it answers from Caddy
  (`docker compose exec -T caddy sh -c 'for a in $AGNES_API_STREAM_UPSTREAM; do wget -qO /dev/null "http://$a/readyz" || exit 1; done'`),
  then stop the
  old container (`docker stop -t 60 <id>` gives its requests up to 60 seconds
  to finish) and remove it (`docker rm <id>`). `up -d` leaves it running,
  still answering the `api` and `app` aliases with the previous image. While
  both generations run, both hold database pools, so check Postgres
  connection headroom for the overlap first.

  ```bash
  PRINT_UPSTREAMS='
  import json, sys
  def walk(o):
      if isinstance(o, dict):
          if o.get("handler") == "reverse_proxy":
              print(sorted(u["dial"] for u in o.get("upstreams", [])))
          for v in o.values():
              walk(v)
      elif isinstance(o, list):
          for v in o:
              walk(v)
  walk(json.load(sys.stdin))
  '
  ```
- **Going back to one container** is the reverse: restore the `api` service,
  `AGNES_API_UPSTREAM=api:8000` and `AGNES_API_FAIL_DURATION=0s`, set
  `AGNES_API_STREAM_UPSTREAM` to an empty value wherever it was set (the
  `caddy` service of the overlay or `.env`; on a managed VM, the source the
  overlay is rendered from, delivered as described for enabling below),
  apply,
  wait until the restored container itself is ready (`docker compose exec -T
  api curl -fsS http://127.0.0.1:8000/readyz`; the `api` alias would still
  reach the replicas), recreate the proxy if the run did not
  (`docker compose --profile tls up -d --no-deps caddy`), check that its API
  handlers dial only `api:8000` and that no handler dials an
  `api<N>-stream` address, and only then stop and remove the `api<N>`
  containers by name, which `up -d` leaves running on the `api` alias. That
  path recreates Caddy in one batch with the other changed services, so
  expect the proxy to refuse connections for several seconds.
- **List the replicas in the proxy's upstream** and turn on passive health
  checks, both on the `caddy` service:
  `AGNES_API_UPSTREAM=api1:8000 api2:8000 … apiN:8000` and
  `AGNES_API_FAIL_DURATION=3s`. Every proxy that uses `AGNES_API_UPSTREAM`
  picks the replica with the fewest requests in flight (`lb_policy
  least_conn`), and with a non-zero `AGNES_API_FAIL_DURATION` leaves out for
  that long a replica after a transport failure (a refused connection, or a
  connection reset before the response headers; an HTTP error status alone
  does not count), so a restarting replica stops drawing new requests after
  its first failure. Caddy keeps both the count and the failure per upstream
  address, so with the MCP list below a failure seen on `api<N>-stream` does
  not take `api<N>` out of the other list, and the reverse. Within `lb_try_duration` the main proxies retry on
  another replica a request of any method whose connection could not be
  opened, and a GET whose upstream failed after connecting but before the
  response headers; Caddy's load balancer does not fail a POST that was
  already sent over to another replica. The parquet
  download check and the hosted data apps proxy have no retry window. `AGNES_API_FAIL_DURATION` defaults to `0s`
  (off), and with the default single upstream `least_conn` has nothing to
  choose from, so a deployment without replicas behaves as before.
- **Give the MCP streams their own upstream list.** Caddy counts the requests
  in flight per upstream address across every proxy, and an MCP client holds
  requests to `/api/mcp/http` open for hours (Claude Code keeps `POST`s open,
  other clients a `GET` stream), each holding a count for as long as it stays
  connected. With them in the same count, a replica that has just restarted
  has none and draws a disproportionate share of the other requests until
  its clients reconnect, which can be tens of minutes. Give every replica a
  second network alias, `api<N>-stream`, on the network it shares with
  `caddy`, and apply the replicas one at a time as in a rollout so each
  picks up its alias. Before Caddy uses them, check from the running `caddy`
  container that each answers, for example
  `docker compose exec -T caddy wget -qO /dev/null http://api1-stream:8000/readyz`
  for the first, and repeat for every alias. Then set
  `AGNES_API_STREAM_UPSTREAM=api1-stream:8000 api2-stream:8000 … apiN-stream:8000`
  (one line of plain `host:port` addresses, no backticks) on the `caddy`
  service in the source the overlay is rendered from (a managed VM rewrites
  both `.env` and the rendered overlay at boot, so set and clear it there and
  deliver it with that infrastructure's own procedure for overlay changes,
  one that also survives a reboot; a change carried only by the startup
  script of `infra/modules/customer-instance` reaches a running VM only
  through a recreate, see [host monitoring](#host-monitoring-with-datadog);
  with `deletion_protection = true` that is three applies, one setting it to
  `false`, the recreate, and one setting it back to `true`, as in
  [migrating to a new domain](#migrating-to-a-new-domain)).
  The same holds for clearing it in a rollback. Recreate `caddy` if the delivery
  did not, then run both checks of the rollout above, the `/config/` command
  (both stream handlers dial the aliases) and the per-address `/readyz` loop
  from the current `caddy` container, before counting the split as on. Every request to the MCP transport then
  goes to the available replica with the fewest requests open on the stream aliases, and every other
  request routed to `AGNES_API_UPSTREAM` to the available replica with the fewest
  requests open on those addresses. A replica that has just restarted then,
  once available, draws the requests to this transport, long streams and short tool calls
  alike, until the stream-alias counts even out, so how much load still lands on it depends on how many
  MCP tool calls the deployment serves. Unset or empty,
  `AGNES_API_STREAM_UPSTREAM` turns this off and the MCP transport stays on
  `AGNES_API_UPSTREAM`, sharing its count as before.
- **Keep the internal addresses reachable.** Give every replica the network
  alias `api` on the default network, so callers that address `api:8000`
  reach a replica chosen by Docker DNS for each new connection, and `app` on
  `agnes-dataapps-internal` when hosted data apps are on (see above). The
  process that answers `app` on the default network (the gateway, in a split
  that retires `app`) keeps that alias, because the Caddy TLS check for data app hosts call `app:8000`. A scheduler whose
  `API_URL` points at `api` reaches the replicas, and its semantic auto-draft
  sweep then finds no chat manager and drafts nothing; point it at the
  gateway if that job matters. Services that waited for `api` wait for
  `api1`.
- **Divide the limits**: each replica's `cpus` and `mem_limit` is its share of
  the former single container (for example 10 replicas of 1 CPU and 2.8 GiB
  for one container of 10 CPU and 28 GiB). Each replica opens its own database
  pool with the same settings each uvicorn worker had, so in steady state the
  ceiling of Postgres connections stays the same for the same number of
  processes.
- **Metrics stay per process**: replicas are labelled by their container
  hostname and process id, as workers were.

Each long-lived request (MCP stream, server-sent events) counts as one request
in flight on its upstream address, so `least_conn` sends new requests to the
available replica with the lowest total. Without `AGNES_API_STREAM_UPSTREAM`,
a restarted replica loses its streams, so it starts with the lowest count and
draws short requests while its total stays below its peers'; with it, the
MCP transport is counted on its own addresses and the other requests are not
skewed by it. The MCP
connector at `/api/mcp/http` is stateless, so any replica serves any request.
The older SSE transport (`/api/mcp/sse` with its `/api/mcp/messages/` posts)
keeps each session in the memory of the process that opened the stream, so
the proxy sends both to the gateway upstream with the other surfaces that
must reach one process; behind `uvicorn --workers N` those posts land on a
random worker and fail with 404. A deployment with several gateway processes
needs affinity for these two paths as well. WebSockets and chat go to the gateway as
before.

### Coordination backend

`coordination.backend` (`instance.yaml`) / `AGNES_COORDINATION_BACKEND`
(env) selects the `CoordinationBackend` implementation everything above
(and several other cross-process concerns) rides on: `memory` (default)
or `redis`, pointed at `redis.url` / `AGNES_REDIS_URL`. `memory` is
process-local and is what a default one-process instance runs. `redis` is
required as soon as any process is split by role or `UVICORN_WORKERS > 1`:
the shipped extraction worker lane and `mtier` role-split profile, and any
hand-built split or multi-worker topology.
It is itself one of the three conditions `is_multi_process()` checks
(alongside a role split and `UVICORN_WORKERS > 1`), so configuring it alone
is enough to opt a topology into the multi-process startup guards even
before an actual role split.

In `redis` mode (extraction worker lane or `mtier` profile only) the backend carries:

- WS auth tickets (chat stream/join and the admin tail route) — single-use,
  60 s TTL, visible to whichever replica the client's next request lands on;
- leader leases for the Slack Socket Mode connection, the Telegram
  long-poll loop, and the paused-sandbox TTL sweep — exactly one replica
  runs each singleton consumer at a time;
- shared per-IP auth-endpoint rate limits and chat per-user hourly
  message / daily token quotas — counted once across all replicas instead
  of once per replica;
- cache-invalidation pub/sub for the v2 catalog/schema/sample TTL caches —
  every api replica drops its own stale entries on a registry change;
- operational auth codes — CLI-auth login codes and Slack binding codes —
  as `redis` KV instead of `operational.duckdb` reads/writes; and
- `.env_overlay` token reload — a rotated marketplace/template PAT or
  chat-sandbox key is written once and every api/worker/gateway replica
  picks it up via a pub/sub event (plus a periodic re-read, belt-and-braces,
  every `AGNES_STATE_CHECKPOINT_INTERVAL_S`, default 300 s).

Configuring `redis` mode also **removes `operational.duckdb` from
multi-process topologies** — it was one of only two files every replica
still opened read/write; with `redis` mode, operational codes live in
Redis instead, and no replica needs to touch that file. (`memory` mode is
unaffected: `operational.duckdb` remains the storage for CLI-auth/Slack
binding codes there.)

**Disposability invariant.** A single non-HA Redis is the supported
shape — no cluster, no sentinel, no persistence requirement. Every
consumer above is designed to recover cleanly from a Redis `FLUSHALL` (or
the instance being replaced outright): leases are re-acquired within their
TTL by whichever replica asks next; WS tickets are simply re-minted on the
client's next request; rate-limit and quota counters reset to zero (a
brief extra-generous window, never a false 429); operational codes are
gone, so an in-flight login/bind flow must be re-run from the start; and
`.env_overlay` values go stale for at most the periodic re-read interval
(`AGNES_STATE_CHECKPOINT_INTERVAL_S`, default 300 s) before every replica
converges again. Nothing durable — app state, table registry, secrets —
lives in Redis; it is purely a coordination cache. The redis-py client is
configured with bounded socket connect/read timeouts, so a hung or
unreachable Redis surfaces as a prompt `CoordinationUnavailable` (which
callers already handle — e.g. a graceful WS close with code 4503) instead
of blocking a lease-heartbeat thread indefinitely.

### DuckLake analytics backend

`analytics.backend` (`instance.yaml`) / `AGNES_ANALYTICS_BACKEND` (env) opts
an instance into `ducklake` — a DuckLake catalog replacing the rebuilt-and-
swapped `server.duckdb` file as the analytics query surface (wave-2G, WS E).
`legacy` (the current `server.duckdb` behavior) stays the zero-config
default; existing deployments are unaffected until an operator opts in.
Full architecture: [`architecture.md`](architecture.md#analytics-data-plane-legacy-vs-ducklake).

**Config:**

- `analytics.backend: ducklake` (or `AGNES_ANALYTICS_BACKEND=ducklake`).
- `ducklake.catalog_dsn` / `AGNES_DUCKLAKE_CATALOG_DSN` — a Postgres DSN
  (`postgresql://...`, the SQLAlchemy `+driver` form also accepted) for a
  shared catalog, or left unset for a DuckDB-file catalog at
  `{DATA_DIR}/analytics/catalog.ducklake` (single-process `all` mode only —
  the startup guard below refuses a file catalog on any multi-process
  topology).
- `ducklake.data_path` / `AGNES_DUCKLAKE_DATA_PATH` — where DuckLake stores
  its own data files. Defaults to `{DATA_DIR}/analytics/lake/`.
- `ducklake.snapshot_retention_days` / `AGNES_DUCKLAKE_SNAPSHOT_RETENTION_DAYS`
  — days of DuckLake snapshot history the daily maintenance job keeps before
  expiring + physically deleting the files only that snapshot referenced.
  Default 7; `0` means "no retention grace" but is floored at 1 hour
  internally (a live analyst query must never have its snapshot yanked
  out from under it mid-query — there is no hard statement timeout on
  local DuckLake queries).

**Multi-process requirement.** Any multi-process topology (role split or
`UVICORN_WORKERS > 1`) opting into `ducklake` MUST set an explicit Postgres
`ducklake.catalog_dsn` — `app/startup_guards.py::validate_deployment` refuses
to start otherwise (a DuckDB-file catalog is hard single-process: DuckDB
refuses a second same-process ATTACH of the same catalog file). The `mtier`
Compose profile (`docker-compose.mtier.yml`) demonstrates this: it flips
`analytics.backend: ducklake` with `ducklake.catalog_dsn` pointed at a
**dedicated** `agnes_ducklake` Postgres database (kept separate from the
`agnes` app-state database Alembic manages — DuckLake's `ducklake_*` catalog
tables land directly in the target database's `public` schema and would
otherwise mix with app-state tables), created via
`deploy/postgres/init-ducklake-db.sql` on first boot.

**Postgres catalog sizing.** The count is **per attach, not per process**,
and it is a pool, not a single connection (verified against DuckDB 1.5.6):

- The ATTACH itself opens exactly one libpq connection.
  `src/ducklake_session.py::_attach_ducklake` disables the postgres
  extension's per-thread connection cache to make that deterministic — with
  the cache on, an attach opened a second backend whenever DuckDB's worker
  thread ran the nested catalog attach, and a closed session's cached
  connection outlived it.
- Every further backend is a pooled connection borrowed by a transaction on
  the metadata catalog: statements running concurrently on one attach each
  borrow one for their duration. Pooled connections stay open once opened,
  until the session closes. A statement that enumerates catalogs
  (`duckdb_tables()`, `information_schema`) does not borrow one on 1.5.6. On
  1.5.2 it borrowed a second backend.
- So each `api`/`gateway` replica's long-lived reader attach settles at one
  and grows with its peak request concurrency, capped by the extension's
  `pg_pool_max_connections` (default `max(8, CPU count)`). Each `worker`
  process holds one writer attach (opened lazily on first rebuild or
  maintenance run), which rebuilds serially.

Size the catalog Postgres instance's `max_connections` for **N api/gateway
replicas × that pool cap + M worker processes**, plus normal headroom — not
per-request, and not per-uvicorn-worker beyond the one attach each role
process itself opens.

**Maintenance job.** A daily `ducklake-maintenance` job (`app/worker/kinds.py`,
LIGHT lane; see [`jobs-classification.md`](jobs-classification.md)) runs
`merge_adjacent_files` → `ducklake_expire_snapshots` (using the retention
window above) → `ducklake_cleanup_old_files` → a catalog `VACUUM`
(Postgres-catalog only — a DuckDB-file catalog has no equivalent storage
VACUUM). Mutually exclusive with any concurrent rebuild via the same
`rebuild_mutex()` lock pair `rebuild()`/`rebuild_source()` already take, so
a long rebuild can never race a catalog-wide expire/cleanup pass. No-ops
cleanly (logs, returns) if a stray/stale job runs against a
`legacy`-configured instance.

**Migrating an existing instance.** `agnes admin analytics migrate --to
ducklake` (`POST /api/admin/analytics/migrate`) validates prerequisites —
the `ducklake` extension is loadable, and (for a Postgres catalog) a real
`ATTACH` reachability probe, auto-repairing a missing catalog database with
`CREATE DATABASE` when this instance's credentials allow it, or printing the
exact command to run manually otherwise (the expected shape when adding
DuckLake to an **existing** Postgres volume — `init-ducklake-db.sql` only
ever runs against a brand-new empty volume, so a running instance's
Postgres never gets `agnes_ducklake` created for it automatically) — then
enqueues a full rebuild into DuckLake from the on-disk extracts tree
(`analytics-migrate` job, HEAVY lane). This command never flips
`analytics.backend` itself: once the job completes (`agnes admin jobs show
<job_id>`), set `analytics.backend: ducklake` on every role process and
restart — config is read once at boot. Roll back with `agnes admin
analytics migrate --to legacy`, same shape in reverse (no prerequisites to
validate); materialized-SQL tables are not re-materialized by either
direction, they follow their own scheduler cadence.

### Signed-URL distribution (object store)

`distribution.signed_urls` / `distribution.object_store.*` (`instance.yaml`)
opt an instance into mirroring distribution parquets to an S3-compatible
bucket and having `agnes pull` download directly from it via short-TTL
presigned URLs, instead of always streaming through the app server
(wave-2H, WS F). **Off by default in effect** — with no object store
configured, nothing changes: the app-served `/api/data/{id}/download` route
(behind the reverse-proxy `file_server` bypass on multi-replica setups) stays
the only download path. Full architecture:
[`architecture.md`](architecture.md#distribution-signed-url-object-store-mirror).

**Why (L-tier only).** A single app NIC serving every analyst's `agnes pull`
is the S/M-tier reality and is fine at that scale — it's what this repo's
load-testing (see the **Live verification checklist** below) actually exercises.
At L tier (many analysts, large parquets, frequent pulls) that NIC becomes
the bottleneck; moving the bytes onto object storage — built for exactly
this fan-out — offloads it. There is no reason to turn this on below that
scale.

**`[distribution]` extra.** The S3 client (`boto3`) is an optional
dependency — install with `pip install "agnes[distribution]"` (or add
`boto3>=1.34` to your own build). Without it, `object_store()` simply
returns `None` (never imported), so a base install is completely unaffected
whether or not it configures this feature.

**Config:**

- `distribution.signed_urls: auto|on|off` (default `auto`) /
  `AGNES_DISTRIBUTION_SIGNED_URLS` (env, wins over yaml). `auto` = on when
  an object store is configured below, off otherwise. `off` is an explicit
  escape hatch that forces the app-served path even with a store
  configured.
- `distribution.object_store.bucket` / `AGNES_DISTRIBUTION_OBJECT_STORE_BUCKET`
  — required to activate the feature at all; no bucket configured means no
  object store, regardless of `signed_urls` mode.
- `distribution.object_store.endpoint_url` /
  `AGNES_DISTRIBUTION_OBJECT_STORE_ENDPOINT_URL` — leave unset for real AWS
  S3, or point at any other S3-compatible endpoint (see scope below).
- `distribution.object_store.region` / `AGNES_DISTRIBUTION_OBJECT_STORE_REGION`.
- `distribution.object_store.prefix` / `AGNES_DISTRIBUTION_OBJECT_STORE_PREFIX`
  — key prefix under the bucket (default `agnes/distribution`).
- `distribution.object_store.access_key_env` /
  `distribution.object_store.secret_key_env` — the feature never reads a
  credential value directly from `instance.yaml` or a
  `..._ACCESS_KEY`/`..._SECRET_KEY` env var. These two fields instead name
  *other* environment variables that hold the actual access key / secret
  key (same `token_env` indirection used throughout the codebase, e.g.
  `src/connection_resolver.py`) — so a credential never round-trips through
  the instance.yaml editor or a config dump.

See [`config/instance.yaml.example`](../config/instance.yaml.example) for a
complete commented `distribution:` block.

**Scope: S3-compatible only, no bundled store.** One implementation
(`src/object_store.py::S3ObjectStore`), covering AWS S3, GCS's S3-interop
endpoint, SeaweedFS (Apache-2.0, self-hostable), or any other managed
S3-compatible bucket — bring your own, this repo does not ship or run one.
MinIO is explicitly **not** recommended for this role (AGPL licensing
concerns for a source-available product bundling/recommending it). Presigned
URLs are always generated by `boto3`'s battle-tested V4 signer — never
hand-rolled signing.

**How it works.** A `distribution-mirror` job (worker role, LIGHT lane) runs
after every successful sync, uploading any downloadable local/materialized
parquet whose content changed (md5-compared against the object's stamped
metadata — idempotent, skip-if-current) to
`{prefix}/{table_id}.parquet`, then writes a small marker index recording
what's currently mirrored. `GET /api/sync/manifest` adds a `signed_url` +
`signed_url_expires_at` (15-minute TTL) to a table's entry only when that
table is in the marker index with a matching md5 — an unmirrored or stale
table simply has no `signed_url`, and the client falls back transparently.
`agnes pull` prefers `signed_url` when present, fetching straight from the
bucket; on ANY failure (network error, expired/403, md5 mismatch) it falls
back to the app-served route and md5-verifies again — the same
verify-then-atomically-promote step gates both paths, so a bad or expired
signed URL never risks corrupting a local parquet.

RBAC-wise this changes nothing: a `signed_url` only ever appears on a table
entry the caller could already download via the app-served route (the same
accessible-tables gate), and the short TTL bounds how long a leaked URL
would remain useful.

### Data apps

Hosted data apps (`data_apps.enabled`, off by default) let analysts run their
own web applications next to the data — a Flask dashboard, a Dash app, a
static SPA — using the upstream `data-app-python-js` runtime image, deployed
via internal git push (or a BYO external repo), reachable at
`/apps/<slug>/` and controlled through `agnes app`, MCP tools, or the
`/apps` web UI. Full design: [`docs/superpowers/specs/2026-07-21-data-apps-design.md`](superpowers/specs/2026-07-21-data-apps-design.md); flow summary in [`architecture.md`](architecture.md#hosted-data-apps).

**Enable it:**

1. Set `data_apps.enabled: true` in `instance.yaml` (see
   `config/instance.yaml.example` for the full block — runtime image tag,
   default resource limits, per-user app quota, idle timeout, container
   hardening).
2. Generate the shared secret between the app and the `apps-runner` sidecar
   and put it in `.env`:

   ```bash
   APPS_RUNNER_TOKEN=$(openssl rand -hex 32)
   ```

3. Bring up the sidecar alongside the rest of the stack with the `apps`
   Compose profile:

   ```bash
   docker compose --profile apps up -d
   ```

**Container hardening.** Every app container runs with `cap_drop: ALL`,
`no-new-privileges` and a process ceiling (`data_apps.container_pids_limit`,
default 512); none of that needs configuration. `data_apps.container_read_only`
additionally mounts the container's root filesystem read-only, but ships **off**:
it needs a tmpfs allowlist verified against your runtime image, and the shipped
one runs nginx + supervisord, which write to `/var/run`, `/var/log` and
`/var/cache/nginx` — outside the `/tmp` + `/app` tmpfs Agnes supplies. Turn it
on only after booting your image with it and extending that list from the real
failures, or every app crash-loops.

**Jobs.** With the `data_app_jobs` switch on, an app runs the commands its
`agnes-config/jobs.json` declares in one-off containers through the same
`apps-runner`, with the same hardening and memory admission as its web
container; no other service or profile is needed. The `data-app-jobs-due`
worker job starts and reaps them every minute, so on a role split the worker
needs the app's `APPS_RUNNER_TOKEN` (and `APPS_RUNNER_URL` when the runner is
not `http://apps-runner:8600`) and a route to the runner; the shipped Compose
files give it both through `.env`. A run's time limit is enforced inside its
container as well, so a run still ends when no worker is running.

**Subdomain routing (optional).** By default apps are reached at
`/apps/<slug>/` on the main host. Setting `data_apps.subdomain_base` (e.g.
`apps.example.com`) additionally serves each app at `<slug>.apps.example.com`
— requires a wildcard DNS record and wildcard TLS. See
[`deploy/caddy/Caddyfile.apps-subdomain`](../deploy/caddy/Caddyfile.apps-subdomain)
for the Caddy snippet to append to your reverse proxy.

**Security notes:**

- The Docker socket is mounted **only** into the `apps-runner` container
  (`services/apps_runner/api.py`) — no other process touches it. The
  sidecar's API is unpublished (internal Compose network only),
  token-gated (`X-Runner-Token`), and narrow: it only ever runs the
  configured, allowlisted runtime image with fixed mounts, never an
  arbitrary image or volume. The same sidecar also serves the chat-sandbox
  API (`/sandboxes/*`, used only when `chat.provider: docker` — see
  [`cloud-chat.md`](cloud-chat.md#docker-provider-self-hosted)); it has its
  own image allowlist (`CHAT_SANDBOX_IMAGE_PREFIX`), can address only
  `agnes-chatsbx-*` containers, and validates every bind mount, so enabling
  data apps does not widen what chat can do or vice versa.
- Data access is **owner-inherited**: an app's REST calls run under a token
  scoped to the app owner's own grants (see spec §8). Granting someone
  access to view/open an *app* is therefore an act of publication — they see
  whatever data the app fetches under the owner's rights, even where their
  own grants are narrower (spec §10). Deactivating the owner revokes the
  app's token until an admin reassigns ownership.
- Every proxied request also carries a **viewer identity assertion**
  (`X-Agnes-Viewer`, always on, a signed short-lived header the app can read
  via the scaffold's `agnesViewer.ts`) so an app can personalize or gate a
  section by who is actually looking, independent of data access. Owners can
  additionally opt an app into `data_identity: viewer`
  (`PATCH /api/data-apps/{slug}`, `agnes app set-identity`, Postgres-backed
  instances only — `501` on DuckDB) so its REST calls run as **owner ∩
  viewer** instead of the owner alone, narrowing rather than widening
  access. Full design:
  [`docs/superpowers/specs/2026-09-09-data-app-viewer-identity-and-sharing-design.md`](superpowers/specs/2026-09-09-data-app-viewer-identity-and-sharing-design.md).

**Draft iteration.** A draft is a registry sibling of a prod app pinned to an
iteration branch on the *same* git repo (no second repo, no copy) — create one
with `agnes app draft create <slug> [--branch]`, iterate by pushing to the
returned `git_clone_url` (or minting a fresh one with `agnes app
git-credential <slug>`), and deploy the draft on its own branch with `agnes
app deploy <draft_slug> --mode dev`. Drafts are hidden from `agnes app list`;
promote one by merging its branch into `main` and deploying the prod app
normally, then tear the draft down with `agnes app draft delete <slug>
<draft_slug>`. This is the same lifecycle the AI-authoring flow drives end to
end via MCP tools and the built-in `dataapp-development` skill — see
[`docs/superpowers/specs/2026-07-23-data-apps-wave3-ai-authoring-design.md`](superpowers/specs/2026-07-23-data-apps-wave3-ai-authoring-design.md).

#### AI authoring — built in

**The authoring flow.** With `data_apps.enabled` on, a chat conversation builds
a hosted data app end-to-end without shell access. Nothing needs registering:
the built-in `data-app-builder` plugin is granted to Everyone and listed only
while hosted data apps are on. It carries the Agnes-specific
`agnes-data-apps-extras` skill (deploy/preview/promote tool usage, draft-branch
discipline, the `keboola-config/` scaffold contract), the `nodejs-dashboard`
scaffold inside that skill's directory, and the general `dataapp-development`
skill vendored from the MIT-licensed
[`keboola/ai-kit`](https://github.com/keboola/ai-kit) (provenance and licence in
the plugin's `README.md` and `LICENSE`). The agent copies the scaffold onto a
draft branch, `data_app_deploy(mode=dev)` boots it, and the
`agnes_data_app_preview` tool shows it live in a split-pane iframe (authorized
by a short-TTL scoped preview grant). On approval the agent merges the draft
into `main` and redeploys prod.

The plugin reaches the container sandbox and the embedded engine sandbox alike,
and an Initial Workspace Template override does not remove it: it is delivered
through the marketplace stack, not the template tree.

**An existing ai-kit registration is harmless.** An instance that already
registered `keboola/ai-kit` (`POST /api/marketplaces`, slug `ai-kit`) and
granted `ai-kit/dataapp-developer` keeps working and can keep the registration
for that marketplace's other plugins. Where a skill of the same name is
delivered by both, the built-in copy wins and the duplicate is skipped (logged
once) in both sandboxes, so the result does not depend on plugin order.

#### App-owned tables

A hosted app can declare tables and append rows to them via
`agnes app tables …` / the REST `/api/data-apps/{slug}/tables*` routes / MCP
`data_app_table*` — see [`architecture.md`](architecture.md#hosted-data-apps)
→ *App-owned tables* for the full design (storage layout, RBAC, identity,
Postgres-only posture). Nothing here needs enabling beyond `data_apps.enabled`
itself; the feature shares that flag. Nine flat integer keys under the
`data_apps:` block cap it (defaults shown, all present in
`config/instance.yaml.example`):

| Key | Default | Meaning |
|---|---|---|
| `tables_max_tables_per_app` | 20 | declared tables per app |
| `tables_max_columns_per_table` | 200 | declared columns per table |
| `tables_max_rows_per_request` | 1000 | rows per `POST .../rows` call |
| `tables_max_request_bytes` | 5242880 | 5 MiB — JSON size of one rows request |
| `tables_max_bytes_per_app` | 2147483648 | 2 GiB — soft cap on an app's total parquet bytes: an append is refused when the recorded parquet bytes of all its tables plus the JSON size of the incoming batch would exceed it (approximate by design — the batch's eventual parquet size is only known after the write) |
| `tables_inline_compact_threshold` | 256 | parts before an append triggers inline compaction |
| `tables_max_parts_per_table` | 4096 | hard cap even after inline compaction |
| `tables_compact_after_hours` | 6 | nightly sweep: merge parts older than this |
| `tables_compact_max_bytes` | 4294967296 | 4 GiB — nightly sweep candidate-set cap per table |

The scheduler runs a daily `data-app-tables-compact` job (06:15,
`POST /api/data-apps/compact-tables`) that merges old parquet parts per
table and refreshes their row/size counts — this is the same mechanism an
append triggers inline once a table crosses `tables_inline_compact_threshold`
parts, just on a fixed schedule instead of on the hot append path. See
[`jobs-classification.md`](jobs-classification.md) for where it sits among
the other scheduled jobs.

This feature is **Postgres-only** (app-state, A3 ratchet): on an instance
still running the DuckDB app-state backend, every route under
`/api/data-apps/{slug}/tables*` answers the typed
`501 requires_postgres_backend` rather than a raw error.

### Metrics (Prometheus)

Every role process exposes `GET /metrics` (`app/observability/metrics.py`)
in the standard Prometheus text exposition format — **unauthenticated,
internal-scrape-only**, the same posture as `/healthz`/`/readyz`. Put it
behind the same TLS-terminating-reverse-proxy boundary that already keeps
those two probes internal; **never expose `/metrics` on the public
internet.** Series cover HTTP requests (`agnes_http_*`), the job queue and
worker runtime (`agnes_jobs_*`, `agnes_job_*`, `agnes_worker_*`),
coordination-backend health (`agnes_coordination_*`), and readiness
(`agnes_readiness`) — full series table, label reference, and the
sum-vs-max aggregation guidance for the global-queue-depth gauges live in
[`observability.md`](observability.md) → *Prometheus `/metrics`*.

The `mtier` Compose profile wires up a working example: a `prometheus`
service (`deploy/prometheus/prometheus.yml`) scrapes all four role
containers (`api1`/`api2`/`gateway`/`worker`) at `/metrics` every 15s by
Compose DNS name, plus a `cadvisor` service
(`gcr.io/cadvisor/cadvisor`) for container-level cpu/mem/network metrics.

```bash
docker compose -f docker-compose.yml -f docker-compose.postgres.yml \
  -f docker-compose.mtier.yml --profile mtier up
# Prometheus UI/API: http://localhost:9090
# cAdvisor UI:        http://localhost:8081
```

**macOS caveat:** Docker Desktop runs the daemon inside its own hidden
Linux VM, so cAdvisor's host bind mounts (`/rootfs`, `/sys`,
`/var/lib/docker`, …) resolve to that VM's filesystem rather than the Mac
host. cAdvisor still starts and gets scraped — enough to exercise the
Prometheus wiring locally — but the reported cpu/mem/disk figures are
unreliable on macOS. Treat cAdvisor data as authoritative on Linux hosts
(customer VMs) only.

A production deployment that skips the `mtier` profile should still scrape
`/metrics` on every role instance at a similar interval — nothing about
the endpoint itself is tied to Compose.

### Ops tooling (host scripts)

The `customer-instance` Terraform module's host-side scripts (deployed to
`/usr/local/bin/` and driven by systemd timers / cron) are role-split-aware:

- **`SESSION_SECRET` provisioning.** The startup script now mints and writes
  `SESSION_SECRET` through the same dedicated-Secret-Manager-secret path it
  already used for `JWT_SECRET_KEY` (fetched fresh on every boot, no on-VM
  fallback generation). Previously only `JWT_SECRET_KEY` + `AGNES_VAULT_KEY`
  were provisioned this way, so a role-split deployment through this module
  tripped the multi-process startup guard (above), which hard-fails without
  `SESSION_SECRET` set explicitly.
- **`agnes-db-backup.sh` covers the on-VM Postgres side-car.** When
  `instance.yaml::database.backend == side_car` and the container is
  actually running, the daily backup also `pg_dump`s the control-plane DB
  into the same dated backup directory and runs a quick restore check before
  declaring success — same retention and webhook alerting as the existing
  `system.duckdb` path. DuckDB-only deployments are unaffected.
- **The Postgres dump is checked at two depths.**
  - **Daily quick check.** `pg_restore -f /dev/null` reads and decompresses the
    whole dump. A scratch database then receives the schema, indexes and every
    table's rows except those named in
    `backup.quick_check_skip_table_data` (default `corpus_chunks`) and of every
    table that references one of them through a foreign key or is a partition
    of one, directly or through other tables. These are read from the dump
    itself: its schema is first restored without rows into the scratch database,
    which is then dropped and receives the partial restore. The tables
    skipped are named in `pg-verify.log`. Until a VM runs the backup script with this
    behaviour, keep listing the referencing tables, such as `corpus_chunk_vectors`. The outcome is
    `PG_STATUS` in the dated directory.
  - **Full restore test.** `agnes-db-restore-full.service` restores the newest
    dump with `PG_STATUS=OK` completely into `agnes_backup_canary`, runs the
    sanity query and drops the database. Its schedule is
    `backup.full_restore_schedule` (default `Sun 19:00:00`, weekly). It needs
    free disk about the size of the database while it runs. The outcome and the
    last run's log are `PG_FULL_RESTORE_STATUS` and `pg-full-restore.log` in
    `/var/lib/agnes-db-backup`, which the containers cannot write to. Stopping
    the unit, as maintenance does, ends the restore inside Postgres by dropping
    its scratch database.
  - **A failed or interrupted full restore** fails
    `agnes-db-backup.service` every night until a later restore passes, and a
    retry in progress does not clear it, so the
    release checks and the existing monitor both see it. The final retention
    sweep still runs. Run another restore with
    `sudo systemctl start --no-block agnes-db-restore-full.service`. A scratch
    database left by an interrupted run is dropped by the next daily run.
    If the job cannot even write its state, for example on a full boot disk, only
    the failed unit records it, and starting a retry clears that.
  - **Schedules are systemd calendar expressions** in the VM's time zone (UTC
    unless the expression names one). `agnes-db-backup-schedule.timer` re-reads
    `backup.daily_schedule` and `backup.full_restore_schedule` every 5 minutes.
    A monitor on the backup heartbeat has to allow for a daily schedule that
    runs less often than once a day, or it reports the job as stopped.
    A value the host's systemd rejects logs a warning, the default applies and
    `agnes-db-backup-schedule.service` fails, which Datadog reports. Moving a schedule
    to a time before the next run can start a missed run straight away, because
    both timers are persistent.
- **Daily-backup retention is `retention.daily_backups_days`** (default 8,
  the number the earlier fixed `-mtime +7` sweep kept; at least 1), editable in `/admin/server-config`. It counts dated backup
  directories, the one being taken included: `1` keeps only the newest, `3`
  keeps it plus the two before it. Unlike the `retention.*_days` trail
  windows, `0` does not mean "forever"; the save refuses it.
  - **Resolution.** The job reads the key on every nightly run, with the
    same precedence as the application: the state overlay
    (`/data/state/instance.yaml`, what the admin panel writes) wins, then the
    static `/opt/agnes/config/instance.yaml` (mounted into the containers as
    `/app/config`). A value that is not a positive integer falls back to 8.
    A save applies at the next run with no restart.
  - **Order.** The sweep runs in two passes, and today's directory is never
    removed:
    1. Before the new dump and quick check, it keeps the newest `N`
       earlier backups and removes the rest. At least one earlier backup
       therefore always survives this pass, and lowering the limit on a
       nearly full disk frees space for that same night's dump.
    2. Only once the dump and the daily checks pass, it applies the limit with
       today's backup counted, keeping `N` in total. If the dump or a check
       fails, this pass is skipped, so a failed night never removes the last
       verified backup.

    Lower the limit when the dumps grow: the full restore test uses scratch
    space on the same disk and is the first thing to fail when the dumps no
    longer fit beside the database.
  - **Failure.** A sweep that cannot list the backup directory or remove a
    backup is logged as `sweep=FAILED`, fires the webhook and fails the
    unit. The backup and its verification still run.
- **`agnes-auto-upgrade.sh` does a sequential `/readyz`-gated rolling
  recreate** when it detects a role-split (m-tier) topology (dedicated
  `worker` + `gateway` services alongside at least one service named `api`
  followed by digits in the resolved compose config). Before serving adoption it prepares the required
  Docker sandbox, updates and probes `apps-runner` when Docker chat uses it,
  and runs the candidate's existing Postgres pre-migration guard. Any failed
  preparation aborts before replacing gateway/API replicas. It then recreates
  `worker`+`gateway`, followed by the `api` replicas one at a time,
  waiting for each to report `/readyz` ready before touching the next. A
  hard failure of the initial `worker`+`gateway` recreate, a replica whose
  recreate fails, or any single replica that never becomes ready within the
  bounded timeout, **aborts the
  whole rollout** (logged, non-zero exit, and a webhook alert when
  `WEBHOOK_URL` is set) without touching the
  remaining replicas, which stay on the previous image and keep serving; the
  next tick resumes the unfinished rollout of the replicas. After the last replica it
  converges the remaining services with `docker compose up -d`.
  Single-container deployments use the same applicable preparation and
  pre-migration guards before their one-shot `docker compose up -d` recreate. The script's sync-in-flight
  defer probe also now queries `GET /api/jobs?kind=data-refresh&status=running`
  (authenticated with `SCHEDULER_API_TOKEN`) alongside the existing
  `/api/sync/status` check, so it defers correctly when sync runs in a
  separate `worker` container (the jobs probe needs `SCHEDULER_API_TOKEN`,
  and the defer cap still applies). Both probes call `localhost:8000` on the
  host; when nothing answers there, as on a split whose services publish no
  host port, they fail open and the upgrade does not defer.
- **`agnes-watchdog.sh` grows the `/data` filesystem onto its device.** Raising `data_disk_gb` resizes the disk in place; on every 5-minute tick the watchdog compares the ext4 size with the device and, when the device is more than 64 MiB larger, runs `resize2fs` online (it is a no-op otherwise, and skipped when `/data` is not mounted from `/dev/disk/by-id/google-data` or the device is not ext4). A success is an info line, a failure raises `DISK-GROW` with the `disk-grow` marker. The script reaches a VM through its startup script, which the VM resource ignores after creation, so a VM created by an older module version keeps the manual `resize2fs` until it is replaced.
- **`agnes-watchdog.sh` monitors every role container**, not just a single
  hardcoded `app` — services are enumerated via `docker compose ps`
  (`app`, `worker`, `gateway`, `api<N>`; falls back to the legacy
  `agnes-app-1` name when compose can't be resolved from the working
  directory). Every existing incident signature runs per container, naming
  it in the alert, plus a new signature: coordination-backend unreachable —
  when `coordination.backend: redis` is configured, repeated
  `CoordinationUnavailable` log hits in one container within a scan window
  fires an alert. Single-container deployments are unaffected.

**Deferred: the module doesn't opt a VM into role-split by default.** These
host scripts are role-split-*ready*, but `infra/modules/customer-instance`
does not yet ship the `mtier` Compose profile as a first-class deployable
option — an operator opts a VM in manually (set `COMPOSE_FILE`/
`COMPOSE_PROFILES` in `/opt/agnes/.env` to include
`docker-compose.mtier.yml` / `mtier`), or a later change wires the module's
own variables to do it. The load-testing / smoke harness exercises the
`mtier` Compose profile directly rather than through the module.

### Live verification checklist (before production)

The checks above are covered by the bash-harness unit tests (fakes for
`docker`/`curl`/`logger`/`flock`) and are static-validated (`shellcheck`,
`bash -n`) — none of it has been exercised against a real GCE VM. Before
relying on this in production, verify live:

1. **Role-split/coordination detection needs the right working directory.**
   `agnes-watchdog.sh` and `agnes-auto-upgrade.sh` resolve topology via
   `docker compose ps` / `docker compose config --services` run from the
   directory holding `docker-compose.mtier.yml` +
   `config/instance.mtier.yaml`. Without that cwd (or the files), both
   scripts silently fall back to the single-container path — role-split and
   coordination-backend detection stay inert rather than erroring loudly.
2. **A real `pg_dump` → `pg_restore` round-trip returns 0** against the
   on-VM Postgres side-car container, not just the fake-`pg_dump`/
   fake-`psql` bash-harness stand-ins.
3. **Rolling recreate against a real Caddy load balancer** leaves an aborted
   rollout serving the *old* image on the untouched replicas — confirm via
   an actual HTTP request through Caddy, not just the transcript of `docker
   compose` invocations the harness asserts on.
4. **`/readyz` via `docker compose exec` hits the newly-created replica**,
   not a stale container from a previous recreate (compose service-name
   reuse could otherwise mask a wedged container as "ready").
5. **`GET /api/jobs?kind=data-refresh&status=running` shape** matches what
   `sync_or_refresh_busy` expects against the real endpoint (not just the
   fake `curl` stub in the bash harness) — in particular the `"id"` field
   presence used as the "busy" signal.

**Carried DuckLake load-test risks (wave-2G).** Two items the wave's own
review rounds flagged but did not close — verify under real load before
relying on the `ducklake` backend in production, not just under this repo's
unit/contract tests:

6. **Materialize-vs-rebuild ATTACH-race fallback-pass omission.** The legacy
   backend's filesystem-fallback pass (a materialized table's parquet landing
   on disk mid-rebuild, before its `table_registry` row is visible) was NOT
   ported to the DuckLake copy-ingest path (wave-2G Task 3 finding). Under
   load, a materialized-SQL job finishing while a `data-refresh`/
   `jira-refresh` rebuild is mid-flight can transiently drop that table from
   the lake until the *next* rebuild picks it back up — self-healing, but a
   query landing in that window sees a missing table where the legacy
   backend's fallback pass would have caught it. Verify the actual window
   size and any query-facing error surface under a realistic concurrent
   materialize+rebuild load pattern before trusting this on a large,
   frequently-materializing instance.
7. **Snapshot retention floor vs. real query durations.** The maintenance
   job's safety floor (`_MIN_RETENTION_FLOOR_SECONDS`, 1 hour — see
   `src/analytics_backend.py`) is a conservative guess at "longer than any
   real analytic query," not a measured one. Verify actual p99 query
   duration against the DuckLake reader plane under production-shaped load
   and confirm it stays comfortably under the floor — if a legitimate query
   ever runs longer, `ducklake_expire_snapshots`/`ducklake_cleanup_old_files`
   could physically delete a Parquet file a still-running query holds a
   reference to.
8. **Signed-URL distribution (wave-2H) is untested at real L-tier scale/
   load.** The full mirror -> manifest -> pull loop is covered end-to-end
   against an in-process fake object store
   (`tests/test_distribution_e2e_contract.py`), which proves the wiring but
   says nothing about presign latency, upload throughput, or bandwidth
   offload under concurrent multi-GB pulls against a *real* S3-compatible
   bucket. This repo's load-testing (item 1-5 above, on the dedicated
   `agnes-loadtest` topology) exercises the **S/M default** — no object
   store configured — so it says nothing about this feature either. Verify
   against a real bucket before relying on it to offload bandwidth at L
   tier.

## Cloud-chat host requirements

Agnes can serve a zero-install web chat and Slack DM bot at `/chat`.
Sessions run on the **docker** provider: a self-hosted container per session on
the host's own Docker daemon. The former embedded **kai-agent** turn engine
provider is removed; see
[`cloud-chat.md`](cloud-chat.md#removed-the-kai-agent-provider). The
`customer-instance` Terraform module no longer runs the engine: set
`chat_provider = "docker"`, and delete the `kai_agent_*` and `kai_sandbox_*`
inputs from the root module (the module-level ones are ignored for one release,
then removed). A root whose VM ran the engine keeps `kai_agent_jwt_secret` until
the apply that recreates that VM with `-replace`: the VM's old startup script
reads that secret at every boot.

**Full operator guide** — provider setup and prerequisites: [`cloud-chat.md`](cloud-chat.md)

### Agnes server floor

The Agnes server itself needs only:

- 2 GB RAM (FastAPI + ChatManager + chat_repo + WS connections)
- 1 vCPU for small teams; bump if you regularly host 50+ concurrent WS
  clients

Sandboxes run on the Agnes host itself — budget the per-sandbox bounds
(`chat.docker_mem_limit` × `chat.docker_max_total_sandboxes`) on top of
the floor above; see [`cloud-chat.md`](cloud-chat.md) → *Docker provider
(self-hosted)*.

### Multi-replica chat HA (wave-2F)

ChatManager state used to be strictly in-memory, so Agnes refused to
enable chat whenever `UVICORN_WORKERS > 1` or a role-split topology was in
play. That single-worker constraint is gone as of wave-2F: chat is allowed
on any multi-process topology once its state is coordination-backed
instead of process-local.

**Gate-lift condition.** Multi-replica/multi-worker chat requires all
three of:

- `coordination.backend: redis` (a shared, cross-process coordination
  store — see [Coordination backend](#coordination-backend) above);
- Postgres app-state (`DATABASE_URL` / `database.backend`), already
  required by `app/startup_guards.py::validate_deployment` for any
  multi-process topology; and
- explicit `JWT_SECRET_KEY` / `SESSION_SECRET` (same guard).

Under the default `coordination.backend: memory`, `chat.enabled: true`
with `UVICORN_WORKERS > 1` or a role split is still refused outright —
process-local ChatManager state can't be shared across workers, so the
refusal is unchanged there. Once `redis` is configured, the rest of the
multi-process contract above is already satisfied by construction, and
`app/main.py` starts a real `ChatManager` on every `Role.GATEWAY` process.

**What makes this safe.** Every piece of ChatManager state that used to be
a process-local Python dict now rides the coordination backend:

- **Routing leases** (`app/chat/routing.py`) — one `chat:{chat_id}` lease
  names which gateway replica currently owns a session's live sandbox/
  runner. Claimed when a session goes live, renewed on the existing
  ~60s idle-reaper heartbeat, released on teardown.
- **Frame envelope + replay** (`app/chat/frame_seq.py`,
  `app/chat/replay.py`) — every outbound frame carries a monotonic `seq`
  and is appended to a bounded `chat-out:{chat_id}` stream (`MAXLEN`
  1000). A WS reconnect sends the highest `seq` it last saw as
  `?last_seq=`; the gateway either replays the gap in order or, if the
  gap can't be confidently closed (stream reset, or the watermark evicted
  past `MAXLEN`), sends a `full_refresh` control frame and the client
  reloads persisted history instead of risking a silent gap.
- **Inbound command routing** (`app/chat/inbound.py`) — a message or
  command (`/agnes` slash command, Slack event, `kill`/`cancel`) that
  lands on a gateway which does **not** own the session's routing lease is
  published to a `chat-in:{chat_id}` coordination stream instead of
  spawning a second runner; the owning gateway's inbound-consumer task
  delivers it to the local runner in order.
- **Claim-then-respawn takeover** (`app/chat/manager.py`,
  `ChatManager.attach` / `_takeover_foreign_session`) — a WS reconnect
  landing on a gateway that doesn't own the lease steals it, destroys the
  old sandbox, spawns a fresh runner, and replays the last few user turns
  for continuity.
- **Desktop/browser notifications** absorbed into the same coordination
  fabric (per-user pub/sub channel `notify:{user}`) — see
  [`architecture.md`](architecture.md)'s Coordination Backend section.

**v1 trade-off — in-flight turn is lost on takeover.** Claim-then-respawn
is *not* a live handoff: it destroys the old sandbox and starts a fresh
one. Any turn that was in flight on the old gateway at the moment of
takeover is lost — the client sees the new runner start clean, same as a
plain process restart already implies. This is an accepted v1 limitation,
not a bug; a live cross-process handoff would need a persisted
relay-protocol-version column and is deferred (tracked as a follow-up, not
scheduled).

**Operator guidance: replicas over workers.** Prefer **N × single-worker
gateway replicas** behind a load balancer over a single gateway process
with `UVICORN_WORKERS > 1`. Each uvicorn worker is a separate OS process
with its own `ChatManager` and its own routing-lease identity
(`app.chat.routing.this_gateway_id()` is `<hostname>:<pid>` — every worker
in the same container shares the hostname but has a distinct pid, so they
still count as distinct gateways to the routing-lease mechanism). A load
balancer that round-robins across an in-process multi-worker gateway
picks a *different worker* on every reconnect with no way to prefer the
one that already owns the lease — every reconnect becomes a takeover,
needlessly losing in-flight turns. Running N replicas, each a single
worker, keeps the same total capacity but makes "the gateway that owns
this session" a property the load balancer *can* act on (see below), where
per-worker round-robin inside one process cannot.

**Load-balancer routing rule (required for role-split topologies).** Only
`Role.GATEWAY` processes construct a `ChatManager`; on api-role replicas
`app.state.chat_manager` is `None`. The load balancer must therefore route
the chat surfaces to gateway-role upstreams:

- `/api/chat/*` — the chat WebSockets (stream/join) and the session
  lifecycle REST endpoints;
- `/api/notifications/ws` — the desktop/browser notifications WS (absorbed
  into the gateway role in wave-2F);
- `/api/slack/*` — **when Slack runs in webhook mode** (Socket Mode opens
  an outbound connection from the gateway leader and needs no inbound
  route);
- `/api/teams/messages` — the Microsoft Teams bot's messaging endpoint,
  which the Bot Framework Connector calls from the internet (only once the
  Teams bot is configured); and
- `/api/v1/chat-channel-threads/*/messages` — posting into a Chat Channel
  thread, which starts the agent's turn and so needs a `ChatManager` (on an
  api replica the post is stored and answered `503 chat_disabled`);
- the agent session API — `/api/v1/agents/*/sessions` (create, what
  `agnes chat` opens) and everything under `/api/v1/sessions/*` (messages,
  approvals, questions, cancel, delete);
- the one-shot agent call — `/api/v1/agents/*/responses` — and `/api/v1/agents/*/conversation`;
- `/api/artifacts/*/action-runs/*/approval`, which resumes a paused action
  run in its session;
- `/api/artifacts/*/presence` and `/api/me/artifact-live-cursors`, the
  artifact viewer's "Reading now" roster and its Show/Hide cursor choice: both
  read or update the live-cursor rooms, which live in memory in the gateway
  process that also serves the reader host's `/p/*/presence/*`;
- the LLM broker the chat sandboxes call through
  the public host, `/api/broker/anthropic` and `/api/broker/anthropic/*`
  (it resolves the ticket's session through the `ChatManager`); the other
  broker surfaces, OTLP among them, stay on the api replicas;
- `/api/admin/semantic-auto-draft-sweep`, which runs a headless chat
  session, and the `/admin/chat` pages;
- the older MCP SSE transport, `/api/mcp/sse` and `/api/mcp/messages/*`,
  whose session lives in the memory of the process that opened the stream.

The reference `deploy/caddy/Caddyfile.mtier` implements this rule: a
path-matcher-scoped `reverse_proxy` to the `gateway` upstream placed
*before* the `api1`/`api2` catch-all (Caddy evaluates same-name directives
in order of appearance). The shipped `Caddyfile` carries the same rule
behind two environment variables the `caddy` compose service passes through
from `.env`: `AGNES_GATEWAY_UPSTREAM` for the gateway surfaces above and
`AGNES_API_UPSTREAM` for everything else (the hosted data apps site in
`deploy/caddy/Caddyfile.apps-subdomain` included), both defaulting to `app:8000`, so a
single-process deployment is unchanged and a deployment that runs a
`gateway` and an `api` service sets `AGNES_GATEWAY_UPSTREAM=gateway:8000`
and `AGNES_API_UPSTREAM=api:8000` without forking the Caddyfile. Agnes's own MCP tools call the gateway paths without Caddy, so on a process
without the gateway role they go to `server.gateway_url`
(`config/instance.mtier.yaml` sets `http://gateway:8000`); with it empty,
only `agent_ask` leaves the process, through the public URL, which then
has to be reachable from inside the instance. An optional third variable,
`AGNES_API_STREAM_UPSTREAM`, moves the MCP transport (`/api/mcp/http`) to
its own replica addresses (see the multi-replica section above); unset, it
stays on `AGNES_API_UPSTREAM`. Slack webhooks that land on an api replica anyway
do not crash: the handlers detect the missing `ChatManager` and degrade to
a **thin-producer** path — resolve/create the session row, enforce the
same sender limits, persist the user message, and publish it to the
`chat-in:{chat_id}` stream with its Slack origin so the owning gateway
re-establishes the reply sink (kills/cancels forward as `control`
entries the same way). That fallback can only *hand off*, though — a
session no gateway ever attaches has no inbound consumer to deliver to —
so treat the gateway routing rule as the reference topology and the
producer path as graceful degradation, not as an alternative.

**WebSocket affinity is recommended, not required.** Session-routing
leases plus claim-then-respawn takeover mean the chat feature is
*correct* with zero LB stickiness — any replica can serve any session,
taking over the lease as needed. But every takeover pays the v1 cost
above (fresh sandbox, lost in-flight turn), so **configuring WS/session
affinity at the load balancer** (e.g. cookie- or IP-hash-based sticky
sessions, so a client's reconnect tends to land back on the gateway that
already owns its session) meaningfully reduces how often that cost is
paid. Put plainly: **no stickiness is REQUIRED for correctness — affinity
is RECOMMENDED for UX** (fewer needless takeovers, fewer dropped in-flight
turns on an ordinary reconnect).

### Live cursors in a multi-replica deployment

Live cursors on artifact documents (switch `artifact_live_cursors`,
[`artifacts.md`](artifacts.md) → *Live cursors*) keep their rooms in the memory
of one app process; nothing about cursors goes through the coordination
backend apart from spending each one-shot ticket. A role-split deployment
therefore routes the reader host's `/p/*/presence/*` paths (ticket,
visibility, choice page and socket) to the gateway, the same way the main site
pins chat and notifications: both `Caddyfile` and
`deploy/caddy/Caddyfile.mtier` carry an `@reader_gateway` matcher in their
reader-host block. Readers only see each other when their sockets sit in the same process,
so the gateway that serves them runs one uvicorn worker. A restart closes every
cursor socket with `1012` and the readers' pages reconnect on their own.

The same matcher pins `/p/*/data/refresh` and `/p/*/data/refresh/*` to the
gateway: a per-reader refresh started with `?progressive=1` is tracked in the
memory of the process that accepted it, and the page polls that process for
each finished entry. A restart loses the run and the page starts a new one.
It also pins `/p/*/data/query`, the one streaming request a per-reader report
opens with while `artifact_live_direct` is on: its queries take the same
per-reader query slots as a refresh, and those slots are counted in the memory
of one process, so two tabs of one reader share them only on the gateway.

### Chat LLM credential failures (runbook)

When the LLM API key the chat broker uses is invalid, expired, or the account
is unfunded, chat is effectively down: the in-sandbox agent returns a synthetic
error message and the failure is otherwise opaque. Agnes classifies the failure
and surfaces it to admins so the cause is unambiguous.

**Where the signal shows up:**

- **Admin UI** — the *Cloud chat readiness* panel in **Admin → Server config**
  shows a red banner naming the exact fault:
  - *LLM key rejected* — the key is invalid, expired, or lacks permission (HTTP 401/403).
  - *LLM account unfunded* — the key is valid but the account has no credit
    ("credit balance too low", HTTP 400).
  - *LLM provider error* — network / rate-limit / provider outage.
- **API** — `GET /admin/chat/readiness` returns an `llm_runtime` object
  (`{reason, detail, status_code, at}`), or `null` when the last forward succeeded.
- **Audit log** — each failure records a `broker_llm_auth_failure` row
  (reason + status only, never the key value).

**Remediation:**

1. In **Admin → Server config → Cloud chat**, set/rotate the Anthropic key via
   the *configure secrets* field and save. This persists to the env-overlay and
   survives restarts.
2. Click **Test connection** to confirm the new key authenticates (and that the
   account is funded — an *unfunded* fault means the key is fine but the LLM
   provider account needs credit added on the provider's side).
3. The `llm_runtime` signal clears automatically on the next successful chat
   forward.

Keyless (workload-identity) auth for the LLM is out of scope here (tracked
separately); in that mode use **Test connection**, which probes the federated
token path instead of a static key.

## Artifacts

Publishing self-contained HTML/Markdown documents to a stable link (`agnes
artifact`, the `/artifacts` web section, an agent's `artifact_*` MCP
tools) is an optional, PG-only feature — off by default. It needs a blob store
and its own dedicated hostname. The store is one of three backends
(`artifacts.object_store.backend`): `local` disk, `s3` (SeaweedFS, AWS S3, Ceph
or any S3-compatible endpoint) or `gcs`; only `gcs` requires Google Cloud.
On GCP the Terraform module provisions a bucket, an HMAC key pair, and the
two Secret Manager secrets that reach the VM through the existing
`runtime_secret_env` mechanism (`artifacts_enabled = true` on
`module.customer`, reader host `artifacts.<your-domain>` unless
`artifacts_host` names another); with
`artifacts_store_backend = "gcs"` it creates no key and no secret and the
VM's service account reaches the bucket directly. Off Google
Cloud, follow the on-prem runbook:
[`on-prem-deployment.md`](on-prem-deployment.md#artifacts) (store choice,
SeaweedFS overlay, vault credentials, reader-host TLS from a corporate CA,
backups). Full enable checklist and the startup guard's failure modes are in
[`artifacts.md`](artifacts.md).

## BigQuery passthrough (per-user Google credentials)

With a BigQuery source connection, or a single table, in `passthrough`
enforcement mode, every read of those tables runs under the person's own
Google credential instead of the service identity. What it changes and every refusal it can answer:
[`source-permissions.md`](source-permissions.md). The deployment side:

- **Postgres app-state.** The feature is Postgres-only; on the DuckDB
  app-state backend its routes answer the typed `501`.
- **Redirect URI on the existing Google sign-in client.** Passthrough reuses
  `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`; there is no second client or
  secret. Add `https://<your-host>/api/source-credentials/callback` to the
  client's authorized redirect URIs, next to `/auth/google/callback` when the
  client also serves Google sign-in. Unlike
  sign-in, this URI is not taken from the incoming request: it is built from
  the instance's public URL (`PUBLIC_URL`, then `server.public_url`, then
  `AGNES_BASE_URL` / `SERVER_URL`), and with none of them set the connect flow
  answers `connect_error=public_url_unset`. That URL must name the canonical
  `DOMAIN`, not a `DOMAIN_ALIAS` name; a person who starts the connect flow on
  the alias host loses the session cookie at the callback and has to start
  again from the canonical host. A domain migration adds the new host's
  callback before the cutover, like the sign-in one.
- **A Google identity for every person who queries a passthrough table.**
  The connect step
  accepts only a Google account whose verified email equals the person's
  Agnes email and refuses any other as `identity_mismatch`: **Connect** on
  `/settings/connections` shows it, the connect offered right after sign-in
  audits it and continues to the original page unconnected (within the
  ten minutes the connect request stays valid; after that it lands on
  `/settings/connections`). This is true on
  an instance where people sign in through Entra, Okta or another single
  sign-on too: Agnes sign-in and the Google identity BigQuery checks are
  separate. Use Google Workspace or Cloud Identity users in the organization
  that owns the OAuth client's Cloud project, so the consent screen can stay
  **Internal**; a company on Microsoft 365 typically federates Cloud Identity
  with Entra, so the Google step can reuse the Microsoft sign-in. Google
  accounts outside that organization (for example a personal Google account
  created for the work address) need an **External** consent screen. In
  production that needs Google's verification for `cloud-platform.read-only`;
  in the *Testing* publishing status only the named test users (at most 100)
  can consent, and their refresh tokens expire after seven days, so they
  reconnect every week.
- **Sign-in through single sign-on, Google only for BigQuery.** The connect
  step reads `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` directly and does not
  check `auth.providers`. To keep the Google button off the login page, set
  the effective provider list explicitly (unset or empty offers
  Google sign-in once the client is configured) and leave `google` out of it, keeping whichever
  provider the instance already signs in with and adding none it does not
  offer yet: `providers: [sso, password]` under `auth:` in `instance.yaml`
  on an instance that already offers both, or `AGNES_AUTH_PROVIDERS=sso,password`
  where that override is set, since it wins (`microsoft` instead of `sso` in
  either form for the native Microsoft provider); the
  Google sign-in routes then answer `404`, and only
  `/api/source-credentials/callback` is needed on the client, not
  `/auth/google/callback`. With `google` in the effective list (or no list
  set at all), the client also exposes Google sign-in; once
  `/auth/google/callback` is registered too, that is a second door whose
  own policies
  (the consent screen's audience, `auth.allowed_domain`, any group
  restriction) decide who self-provisions, independent of who the single
  sign-on admits. A single sign-on continues into Google's consent screen
  while any BigQuery connection or table is passthrough and the person has
  no active connection; a declined offer comes back at a later sign-in, at most
  once every ten minutes in one browser session.
- **Consent screen scopes.** The connect flow asks for `openid`, `email` and
  `https://www.googleapis.com/auth/cloud-platform.read-only` with offline
  access. While any BigQuery connection or table is passthrough, Google sign-in (`/auth/google/login`) asks for the
  same data scope with offline access in the sign-in consent, so a person who
  signs in with Google is connected without a separate step. Add
  `cloud-platform.read-only` to the sign-in client's OAuth consent screen
  scopes; it is a sensitive scope, so an External consent screen needs
  Google's verification, while an Internal one (Workspace) does not. Marking
  the client Trusted (below) also keeps Workspace from blocking the extra
  scope at sign-in. When Google refuses the sign-in because of the data scope
  and redirects back with an error (`access_denied`, `admin_policy_enforced`,
  `consent_required`, `invalid_scope`), Agnes retries the sign-in once without
  it, so a misconfigured client does not lock people out of Agnes; they then
  stay unconnected until the client is fixed and they use Connect. A block
  Google shows on its own page without redirecting back cannot be retried:
  set the BigQuery connection (and any passthrough table) back to `service`
  after signing in another way, or with
  `agnes admin connection mode <id> service --confirm-widen` and an admin
  token. `bigquery.readonly` is not enough: BigQuery's v2 job methods do not
  accept it.
- **Two Google Workspace settings, both in the admin console** (menu paths
  are approximate; Google renames them):
  - **Mark the OAuth client Trusted.** Use the client ID, under Security →
    Access and data control → API controls → Manage third-party app access.
    Otherwise third-party-app policies can block or revoke the grant.
  - **Exempt it from Google Cloud session control.** Security → Access and
    data control → Google Cloud session control sets a reauthentication
    policy; tick the exemption for trusted apps (or set the policy to never
    require reauthentication). Otherwise every reauthentication interval
    ends the refresh tokens.

  Without them, people see `credential_expired` until they reconnect.
- **IAM for every person who queries.** `roles/bigquery.jobUser` and
  `roles/serviceusage.serviceUsageConsumer` on the billing project
  (`data_source.bigquery.billing_project`, or `project` when unset) plus
  read access to the data (`roles/bigquery.dataViewer` on the
  datasets or tables, or authorized views, and fine-grained or masked reader
  on any policy tags they should see). `roles/bigquery.readSessionUser` is not
  needed: results download through the BigQuery REST API, because the Storage
  Read API refuses the `cloud-platform.read-only` scope. Grant through Google
  groups rather than per person.
- **Outbound traffic.** The app server calls `oauth2.googleapis.com` (token
  exchange, refresh, revocation) and `bigquery.googleapis.com` per person
  (never `bigquerystorage.googleapis.com`: results come back through
  `jobs.query` and the REST result pages); see
  [`on-prem-deployment.md` → Appendix A](on-prem-deployment.md#appendix-a--what-leaves-your-network).
- **Topology.** Not available while the analytics backend is DuckLake with a
  DuckDB-file catalog (`409 passthrough_blocked_by_ducklake_file_catalog`);
  move the catalog to Postgres first. A connection or table cannot become
  passthrough while a `materialized` table would read as passthrough
  (`409 passthrough_blocked_by_materialized`); give such tables a `service`
  override or convert them to `remote`.

Then set the mode on the BigQuery connection in the Data tab
(`/admin/data-sources`) or with `agnes admin connection mode <id> passthrough`,
or on single tables in `/admin/tables`. No restart is needed. Switching back
to `service` is always allowed; on a connection it asks for confirmation
first, because it widens access. `data_source.bigquery.enforcement_mode` in
`instance.yaml` is retired and ignored (a leftover value logs a warning at
startup).

## Related documentation

- [`ONBOARDING.md`](ONBOARDING.md) — end-to-end Terraform onboarding checklist
- [`CONFIGURATION.md`](CONFIGURATION.md) — `instance.yaml`, env vars, per-instance config
- [`architecture.md`](architecture.md) — internal architecture (orchestrator, extractors, DB layout)
- [`QUICKSTART.md`](QUICKSTART.md) — local development setup
- [`cloud-chat.md`](cloud-chat.md) — cloud-hosted Claude Code (`/chat` + Slack)
- [`artifacts.md`](artifacts.md) — publish self-contained documents to a stable link (enable checklist, sharing, security model)
- [`source-permissions.md`](source-permissions.md) — BigQuery passthrough: reads under each person's own Google credential
- [`archive/superpowers/specs/2026-04-21-multi-customer-deployment-spec.md`](archive/superpowers/specs/2026-04-21-multi-customer-deployment-spec.md) — design rationale for the multi-customer model
