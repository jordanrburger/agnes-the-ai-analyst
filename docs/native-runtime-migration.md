# Native runtime migration

The application release ships portable host helpers in
`/opt/agnes-host/native_runtime`. Install that directory, owned by root and
not writable by the application user, at `/opt/agnes/native_runtime` on the
host. Verify its files against the exact digest-pinned application image.
Private infrastructure supplies instance descriptors, transport, cloud snapshots
and operator approval; these helpers contain no cloud API dependency.

## Descriptor and configuration

Generate the descriptor locally from the same pinned release's hostpack, using
`configure_runtime.py descriptor --help` for its required inputs. Supply the
instance name, release manifest, tag, reviewed host Compose hashes, allocation
limits, reserves and maintenance caps explicitly. `--boot-hold-unit` is repeatable
and has no cloud-specific default; the deployment operator supplies any startup
unit that could restart writers. The generated JSON is reviewed and retained in
the private deployment repository. This command only writes a new descriptor; it
does not apply settings or contact a host. The existing invocation without
`descriptor` still emits the admin configuration patch shown below.

The descriptor binds an explicit `instance`, `application_image` digest,
`sandbox_tag`, `sandbox_count`, `sandbox_memory_bytes`, `sandbox_cpus`,
`reserve_memory_bytes`, `reserve_cpus`, and `mode` (`native` for cutover). `hostname` defaults
to `instance` and must match the host's short hostname. The release bundle
loader verifies the sandbox image bound to the application release.

Maintenance requires `dedicated_host: true`. Every active Compose container
must belong to the configured project. `owned_container_names` explicitly lists
the exact Docker names of non-Compose data apps and native sandboxes the capture
may touch; capture binds each name to its observed container ID. Undeclared
runtime containers and replaced identities block maintenance. Other non-Compose
workloads are left alone and still count toward memory admission.

Host layouts can set `capture_root` (default `/opt/agnes/native-rollouts`),
`data_root` (`/data`), `lock_root` (`/var/lock`), `compose_project` (`agnes`),
and `runtime_uid`/`runtime_gid` (`999`). Each path must be absolute. A descriptor
can supply `scheduled_units` and additional `boot_hold_units`; include any
provider-specific boot/startup unit that could restart writers. Service, socket
and timer units use the same validation in descriptor generation, maintenance
and host installation; invalid units are refused before maintenance changes. Docker's
service and socket are always held. The descriptor is immutable once a capture
starts. Keep it and retained evidence private and root-owned. The descriptor,
capture root and every ancestor must be root-owned, non-symlink paths without
group or other write permission. An application-writable `/data` parent cannot
protect root-trusted capture evidence; do not place captures or descriptors there.

Set `maintenance_memory_bytes` and `maintenance_cpus` for temporary migration
and restore-verification containers. Without them, the captured application
container must already have positive Docker memory and CPU caps. Each helper
checks live active/paused allocations plus its own cap and host reserves under
the shared admission lock before starting. Backup verification uses an isolated
disk-backed Docker volume, not a memory-backed database. A retained verification
volume requires operator recovery; the helper never deletes an unknown volume.

Before enabling the reserve, give every container in the selected topology a
persistent memory limit. The stock Compose topology includes uncapped services
such as Caddy and the Telegram bot; it cannot pass bounded admission unchanged.
Choose their limits from observed usage and the host budget, put them in an
operator-owned Compose override, and include that override in the host's existing
`COMPOSE_FILE` chain. Apply it through the normal deployment procedure and verify
the resulting Docker limits in a fresh host inventory. Reconciliation preserves
that chain and hashes its files. A transient `docker update` is insufficient:
Compose recreation must retain the same limits. Do not exempt these services
from accounting or enable the reserve before this preparation is complete.

Before stopping the API, generate a patch with `configure_runtime.py`:

```sh
python3 /opt/agnes/native_runtime/configure_runtime.py \
  --sandbox-tag 'agnes-chat-sandbox:native-<release-sha256>' \
  --count 6 --memory 2147483648 --cpus 1 \
  --reserve-memory-bytes 4294967296 > runtime-settings.yaml
agnes admin config apply runtime-settings.yaml --dry-run
agnes admin config apply runtime-settings.yaml
```

The sample resources illustrate syntax; choose allocations from host capacity
and the exact-release rehearsal. The patch is JSON, which is valid YAML.
The existing authenticated admin command applies the patch through the server's
validated, audited configuration API. The helper never writes the overlay.
It sets Docker resources, image, egress and the shared host memory reserve;
`--provider docker` (the default) also records the desired provider; use
`--provider kai-agent` only for a legacy engine that is still deployed; the
application itself no longer boots with that provider. The running process retains its
startup provider until controlled runtime reconciliation.
Maintenance verifies persisted settings rather than a provider value still
pinned in the running container's environment.

## Capture, export and proof

Invoke `maintenance.py ACTION --capture-id ID --configuration descriptor.json`.
Keep `rehearsal.json` beside the descriptor. `record-preflight` consumes the
capacity report on standard input and binds validated rehearsal and capacity
evidence to this capture. `preflight` checks that binding.

If a stopped native capture remains in maintenance beyond the evidence freshness
window, collect fresh complete allocation and host evidence and repeat the
exact-release rehearsal validation. Do not relabel old evidence with a new time.
Keep the descriptor, release, host container topology and allocation limits
unchanged. Then explicitly refresh the existing capture:

```sh
python3 /opt/agnes/native_runtime/maintenance.py refresh-preflight \
  --capture-id '<same-capture>' --configuration '/opt/agnes/native-rollouts/descriptor.json' \
  < fresh-capacity.json
```

Keep the fresh `rehearsal.json` beside that original descriptor. Refresh checks
stopped writers, original container identities, fresh evidence, unchanged
configuration and topology, and the current full host budget under the shared
admission lock. It retains hashes of both generations of evidence. Existing
backups and import results remain subject to their original proof checks.
`record-preflight` still cannot replace evidence after maintenance starts.
Refresh refuses a resumed, switched or previously started runtime transition;
an incomplete transition requires operator recovery. Refresh can be repeated
before a transition, retaining each evidence replacement in the capture history.

1. Run `inventory` to capture every engine-backed conversation and its engine
   generation and full-history revision.
2. Run `prepare`. It verifies the pinned release bundle, serializes against
   upgrades and state changes, masks boot writers, stops application writers,
   pauses active native sandboxes and creates database backups. Every database
   dump is restored into an isolated temporary database before it counts as a
   verified backup. Take the separately managed host/data snapshot now.
3. Quiesce engine workspaces using the deployment's external transport, retain
   an independent recovery reference, and run `workspace_export.py` with
   `--source-quiesced`. Retain each archive and its manifest with a `source.json`
   receipt containing `chat_id`, `engine_chat_id`, `history_sha256`,
   `source_quiesced: true`, and `recovery_reference`.
4. Run `assemble_exports.py --instance INSTANCE --inventory inventory.json
   --exports exports --capture-id ID` to seal the index. Supply that directory
   in the maintenance capture. All candidates must have exactly one export;
   checksums, generation, history and archive entries must agree.
5. Run `import`, then `proof`. Imports refuse an active conversation lease,
   changed history, changed generation, changed manifest or incomplete export
   set. The private atomic journal supports retry against the same manifest.
   Import requires the maintenance `--capture-id` and rechecks source receipts,
   quiescence, recovery references and every archive entry even for a sealed index.
   Proof rechecks stopped writers, unchanged boot identity, verified backups,
   complete import and persisted runtime settings.
6. Only after proof and external snapshot evidence pass, run `switch`. It repeats
   fresh rehearsal validation and the complete current host allocation budget under
   the shared admission lock, then calls the installed host runtime
   reconciliation helper to activate the desired provider and restart. Keep recovery
   evidence until the continuing conversations have been checked.

`resume` is recovery on the original, unreplaced host only: it removes the boot
hold, starts the captured writers and unpauses only sandboxes paused by this
capture. Resume requires the captured application to have a recognized original
`AGNES_CHAT_PROVIDER` environment pin. An unpinned original process cannot be
proven to restart with its original provider after the desired overlay changes;
recover it explicitly instead. Resume also refuses any started/completed runtime
transition or retained pending transition record. A resumed capture is closed
and cannot authorize another cutover.
A host reboot, restarted writer or missing boot hold invalidates proof and
requires explicit operator recovery. No helper performs a production deployment
or cloud snapshot. An offline helper test does not establish live engine transfer,
release rehearsal or production readiness.

## Managed host operation

The explicit switch installs a root-owned runtime record and boot reconciliation
service under the application root. It pins the application digest and Compose
topology, preserves the existing TLS profile, and keeps the inactive engine from
restarting with Docker. Ordinary installations without this record keep their
existing startup behavior. A pending transition refuses automatic boot recovery;
an operator must inspect the retained capture before completing recovery.

Managed reconciliation creates the Compose containers without starting them,
resolves the sandbox bridge subnets, and installs source-scoped metadata drops in
the host's raw `PREROUTING` firewall before starting services. The root-owned
`runtime-control/metadata-firewall.json` preserves those subnets. A Docker service
pre-start hook restores the rules before Docker can automatically restart any
container, without depending on a running Docker daemon. Missing policy or failed
firewall installation refuses startup. Rules live in an owned chain replaced
atomically, so a retired sandbox subnet does not remain blocked when reused.
The application default network remains
outside the protected set so its cloud identity continues to work.

This covers native and local engine sandbox bridges, including configured custom
native bridges declared in Compose, and both IPv4 and IPv6 metadata destinations.
Sandbox network or subnet changes require the same explicit maintenance
reconciliation as the runtime switch. Do not change `chat.docker_network` and
restart the app independently, or remove/recreate its Docker networks while the
managed stack is running. The protection is scoped to sandbox traffic; it does
not prevent a host administrator from changing networking or firewall rules.

Managed hosts use manual application upgrades. Reconciliation installs the
guarded auto-upgrade executable before releasing scheduled units, and a systemd
condition skips the database state-applier while the managed record exists.
Consequently, database backend changes also require explicit operator maintenance;
they cannot be applied through the usual unattended state-applier on these hosts.
The managed environment file becomes root-owned and remains readable by the
original applier group. Do not remove these guards to force an update.

The runtime record lives on the host root disk. A replacement VM needs a separate
recovery plan for this record, its generated topology and persistent application
data. An in-place machine resize also needs a reviewed maintenance and resource-rebinding
procedure: boot refuses RAM or CPU resources that differ from the recorded rehearsal.
Refreshing preflight evidence cannot change those pinned resources.

## Capacity evidence and admission

The sandbox count is an explicit operator input, not a number derived from turn
latency. `capacity.py --intervals` reports turn overlap only and deliberately
emits no recommended sandbox count. Use historical demand, including the time
between a completed turn and a pause, to select a proposed limit, then prove it
with the exact native release. Parked source-provider sandboxes are historical
workspaces, not a requirement to keep that many native containers resident.
Native sandbox admission checks the configured container limit and creates its network
under one host-side lock, including when the shared memory reserve is disabled.
Native capacity reclaim removes the least-recently-paused container while
retaining its workspace and conversation history. Running and paused **native**
allocation intervals must cover the rehearsal window; keep their source records
as evidence and do not relabel turn records as allocation records.

The capacity report carries `measurement: sandbox_allocations`,
`runtime: docker`, the exact `application_image` and `sandbox_tag`,
`includes_paused: true`, `coverage_complete: true`, `source_evidence`,
`peak_allocated_sandboxes`, `allocation_intervals`, the instance identity,
collection time, window start and end, and a fresh `host_inventory`.
Each interval names `sandbox_id`, `state` (`running`, `paused` or `stopped`),
`started_at` and `ended_at`; timestamps include a timezone. The gate recomputes
the peak from these intervals. Both the running peak and the total resident peak
must equal the configured limit, and paused allocations must have been observed.
An underfilled test, an over-allocation or an E2B history report cannot qualify.
The complete rehearsal window must fall within the day before collection, and
collection within a day of validation. A 30-day native history is not required
to migrate an instance that has never run the native provider.

The inventory includes all host containers, limits and states, total host memory
and CPU count. The complete configured sandbox allowance, including paused
containers, is still charged to the RAM budget alongside every retained service
and the host reserve. Missing native rehearsal telemetry blocks cutover.

The exact-release rehearsal declares the same sandbox count, memory and CPU
limits, host memory and CPUs, and memory/CPU reserves as the descriptor. Bind
its `host_budget_sha256` to the canonical JSON output of `memory_budget`, and
`allocation_evidence_sha256` to the capacity report with only `host_inventory`
and `collected_at` excluded. Both hashes use `rehearsal_gate.digest`.
The required cases are both history/file handoffs, configured concurrent turns,
concurrent admission, unchanged disabled-provider behavior, reboot, Docker
daemon recovery, coexistence with data apps, and `paused_capacity_reclaim`.
The reclaim case fills the configured limit, pauses one chat, admits another,
then returns to the evicted chat and verifies its history and files. It must also
prove that a fully active limit refuses an additional request without evicting
active work. Every case needs a passing
result and an evidence reference; a written checklist is not execution evidence.

`data_apps.host_memory_reserve_bytes` is a live admin setting. Zero preserves
legacy admission behavior. A positive value enables a common admission check
for native sandbox creation, local engine sandbox creation/restart, and data-app
creation/replacement. It sums the limits of running, paused and restarting
containers on the daemon and refuses uncapped allocations or an over-budget
request before replacing existing work. It does not preempt workloads: existing
work retains its allocation, and a new request receives a capacity refusal.
The instance must have one apps-runner container, with a shared state directory
for its workers. Enabled admission refuses multiple active apps-runner containers. Independent runners on different state mounts and containers
started directly outside the runner are not coordinated by its admission lock.

Bundle verification checks the archive configuration digest and the loaded
execution settings and filesystem layers. When Docker's containerd image store
reports a manifest ID instead of the configuration ID, the loader streams an
image export to verify the stored configuration digest without writing another
image archive to disk. Empty Docker configuration defaults remain equivalent;
changed execution settings or layers are refused.

This reserve is not an uptime guarantee: the Docker daemon and the host remain
single failure domains. Files and database history persist independently of the
sandbox process; recovery must still be rehearsed on the exact release.
