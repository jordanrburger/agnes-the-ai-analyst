# SharePoint extraction: from zero to the first crawl

The one place that walks an operator end to end: enable the connector,
connect a tenant, run the first crawl, verify what happened, then turn on
the optional LLM stages. Every step below links the reference doc that owns
its details — this page is the ORDER and the checklist, not a second copy of
those details.

The pipeline this activates (all in-process, no external producer):

```
Graph delta crawl → convert to markdown → anonymize (per scope) → ingest
into collections → (optional) facts extraction into the knowledge graph
```

## 0. Prerequisites

- **A deployment that can run the extraction worker lane.** On a Terraform
  VM: `extraction_worker_enabled = true` (plus its multi-process
  prerequisites — Postgres app-state, Redis coordination; the module
  renders all of it). Details: [`DEPLOYMENT.md`](DEPLOYMENT.md) →
  *extraction lane*. On plain Compose: the `extraction-worker` profile.
- **The standard app image** — since 2026-09 it already carries the
  converter backends (`extraction` extra). Bare-metal pip installs need
  `pip install 'agnes[extraction]'`; a missing extra is refused up front
  with `409 extraction_dependencies_missing`, never a crawl that fails on
  every file. Legacy Office/OpenDocument files (`.doc`/`.rtf`/`.odt`,
  `.ppt`/`.odp`, `.xls`/`.ods`/`.xlsb`/`.xlsm`) are pre-converted through
  headless LibreOffice before the markitdown route — the standard image
  bundles `libreoffice-core`/`-writer`/`-calc`/`-impress`; a bare-metal
  install additionally needs the `soffice` binary on `PATH`, or those
  specific suffixes fail conversion (`MissingConversionDependency`) while
  every other format keeps working. A plain `.xlsx`/`.pptx`/`.docx` that
  markitdown itself rejects (a real share of them do — 723 of 1 162
  markitdown "could not convert" failures on one live crawl were `.xlsx`)
  gets a RESCUE CHAIN instead of an immediate `convert_failed`: one
  LibreOffice resave-and-retry, then (still failing) a LibreOffice-produced
  CSV for spreadsheets or PDF-then-text for decks/documents. Which rung
  rescued a document, if any, shows up per-run in `conversion_rescued`
  (`{libreoffice_resave, csv_fallback, pdf_fallback}` counts) and in the
  live checkpoint's per-file `activity.recent` detail. A large `.xlsx`
  (over 10 MB) skips markitdown entirely and streams through openpyxl
  directly instead, capped at the same per-document character limit so a
  multi-million-row workbook stops reading early rather than timing out —
  and the per-document conversion budget itself scales with input size
  (base 300s + 20s/MB, capped at 1800s) rather than the flat ceiling every
  file used to share, fixing the timeouts a population of large (~15 MB
  average) spreadsheets used to hit.
- **An Entra app registration** for the tenant: certificate (default) or
  client secret, with admin consent granted. This is the one step Agnes
  cannot do for you. Agnes makes the certificate itself: the wizard's
  **Generate certificate** (or `agnes admin sharepoint certificate generate
  <connection-id>`, `POST /api/admin/sharepoint/connections/{id}/certificate`)
  creates an RSA 2048 key and a two-year self-signed certificate, stores both
  write-only in the connection's vault slot and hands out only the public
  `.cer` for IT to upload. It works before the tenant and client IDs exist,
  so no one runs openssl or holds a private key outside the server.
- Nothing to prepare for the anonymization key: it provisions itself from
  the server vault on first use ([`anonymization.md`](anonymization.md) →
  *The key: nothing to configure*).

## 1. Enable the connector

One switch: `sharepoint.enabled: true` in `/admin/server-config` (or
`AGNES_SHAREPOINT_ENABLED=1`; the Terraform flag sets it for you). It gates
the wizard, every `/api/admin/sharepoint/*` route, crawling, webhooks and
ACL mirroring together — there are no other flags to find
([`feature-flags.md`](feature-flags.md), migration note).

## 2. Connect the tenant

`/admin/data-sources` → add SharePoint → the connect wizard: tenant id,
client id, a generated or uploaded certificate or a client secret, then pick scopes (sites / document
libraries / folders). Per scope, two decisions that matter later:

- **anonymize** — this scope's documents are pseudonymized BEFORE anything
  is stored, fail-closed ([`anonymization.md`](anonymization.md)).
- **access mode** — mirrored ACLs vs. open ([`RBAC.md`](RBAC.md) → "SharePoint
  ACL mirroring" for exactly what a mirrored scope honors, and the
  permission-zone notes in [`architecture.md`](architecture.md)). Mirroring
  honors WHO has access, never WHAT they may do with it: Agnes is a
  read-only consumer of SharePoint content, so a Graph role (`read`/`write`/
  `owner`) is never read — every honored principal simply gets read access.
  **Mirrored mode is retired for new scopes** (#4176): switching a scope to
  it removed every file of the scope (the unique-permission probe answered
  "unknown" for every item, #3633), and switching back did not restore them.
  Asking for `mirrored` on a scope that is not already mirrored answers
  `409 mirrored_mode_retired`; a scope already mirrored keeps working and can
  be switched to `manual` with `agnes admin sharepoint scope set-mode <id>
  --all|--scope <source_scope_id> --mode manual`. The broken-inheritance
  subtree sweep no longer runs (no schedule, `POST …/subtree-sweep` answers
  `409 subtree_sweep_retired`, a queued job is a no-op); exclusions it
  already recorded stay on their scopes. SharePoint document-level
  access (#3787) replaces mirroring.
- **site groups** (Owners/Members/Visitors, or a custom one) are not
  enumerable through the app-only Graph surface the connector uses, so a
  mirrored scope granting one honors nobody by default — map it to one or
  more existing Agnes groups with `agnes admin sharepoint acl
  map-site-group <id> --site-group "<name>" --group <agnes_group_id>` (or the
  source card's Access panel → **Map site groups…** form), see
  [`RBAC.md`](RBAC.md) → "SharePoint ACL mirroring".

### SharePoint permissions as metadata vs. mirrored access

The `sharepoint-acl-sync` job (every few hours, `acl_sync.interval_hours` —
see "Keeping a site current" below) captures a **permissions snapshot** for
EVERY scope, regardless of `access_mode` — who SharePoint itself reports can
see that folder. This is purely informational metadata: capturing it never
changes what Agnes grants. Only a scope confirmed with `access_mode
=mirrored` also reconciles a real Agnes grant from the same read (the
"Connect the tenant" section above). A `manual` scope gets a snapshot and
nothing else.

The distinction matters for one Entra permission specifically:
**`GroupMember.Read.All`** (transitive membership expansion — resolving an
Entra security/M365 group's members into individual Agnes accounts) is only
ever needed for a `mirrored` scope's grant reconciliation. The snapshot
itself only needs `Sites.FullControl.All`/`Sites.Selected` (already required
to read `.../permissions` at all) — it lists the group as a principal
without expanding its membership, so an instance that captures snapshots on
every scope but has never turned on `GroupMember.Read.All` sees every scope's
principals just fine.

Read a connection's captured snapshot with `agnes admin sharepoint
acl-snapshot <id>` (`--scopes` for the per-scope principal list, `--json`
for the raw shape) or `GET /api/admin/sharepoint/connections/{id}/
acl-snapshot` — the source card's **SharePoint permissions** row shows the
same connection-wide aggregate (distinct Entra groups, distinct site groups,
how many scopes carry an organization-wide sharing link, how many name an
individual person) with a **View** disclosure for the per-scope detail. A
scope-managed collection's own page also shows a one-line "In SharePoint,
this folder is visible to: …" note (admin only) when a snapshot exists for
its scope. PG-only (A3 ratchet — `sharepoint_connection_state`): on a
DuckDB-backed instance the sync still runs (grant mirroring is unaffected),
it simply captures no snapshot, and the read routes answer a typed `501`.

## 3. Sanity-check the anonymization on YOUR documents

Before any crawl: source card → ▸ **Settings & defaults** → **Effective
configuration** → **Preview redaction**. Paste a sample or upload one real
file — the panel shows the converted markdown and the redacted version
side by side, with per-kind counts. Nothing you preview is stored. If your
corpus has vocabulary of its own (codenames, partners), add
`extraction.anonymization.custom_terms` first and preview again.

## 4. First crawl — one folder, small limits

Source card → **Run now ▾**: start with a small per-run time limit under
**Advanced** and default concurrency. The run appears live on the card
(the header's live line, and the Runs panel below it); its History drawer
shows counters (new / changed / unchanged / skipped with reasons),
per-stage token usage, and — on interruption — whether the state is
resumable (`timeout` and `throttled` resume from persisted state; the
next run picks up where this one stopped).

Verify: the scope's collection holds the documents, skips are explainable
(oversize, unconvertible, lock files), and for an anonymize-marked scope a
spot-check shows pseudonyms, not names.

## 5. Scale up

- `extraction.schedule` — the instance-wide recurring sweep (empty =
  manual only).
- `extraction.crawler.concurrency` (default 6) — files pipelined per delta
  page; the crawl backs off on tenant throttling by itself (AIMD) and
  reports it. Per-run override in the Run-now options. No separate knob to
  raise: if the container's own memory limit cannot sustain the resolved
  cap — several crawl jobs can share one worker's EXTRACTION lane, each
  with its own convert pool — the run's effective cap is clamped down
  automatically (never up) from the container's cgroup limit and the
  worker's own lane count, at roughly 2 GB reserved per in-flight file. The
  run's `concurrency.source` reports `"memory_budget"` when this fired, next
  to `"config"`/`"payload"`/`"adaptive"`.
- **Large sites shard themselves automatically** (2026-09-03
  auto-parallel-crawl design) — an admin never has to split a site by hand
  and merge the results back afterwards. When a connection's estimated
  document total is over `extraction.crawler.shard_target_docs` (default
  5000; `0` disables sharding entirely — every site crawls sequentially,
  today's pre-2026-09 behaviour, and is what a DuckDB-backed instance
  always does — this feature is PG-only, A3 ratchet), the very next
  `POST …/extract` becomes a short PLANNER instead of crawling itself: it
  packs the site into K shards, one held back as a "remainder" shard for
  loose root files and anything created after planning, opens ONE parent
  `extraction_runs` row, and enqueues K `corpus-extraction-shard` child
  jobs — each with its OWN convert pool, its OWN per-delta-unit crawl
  state, and its OWN run row — that write into the connection's EXISTING
  collection. No clone, no consolidate, one connection to watch.

  **Sizing signals, cheapest first (2026-09-04 finding #65).** A live
  388-scope connection sharing one drive once drove Graph Search into a
  sustained 429 storm at planning time — 20+ minutes with no run row and
  no log line, degrading to a zero-balanced plan. The planner now tries,
  in order, for each top-level folder: **(a)** a caller-supplied count from
  `corpus_files` — a whole-drive scope whose collection already holds
  indexed documents gets its per-folder counts from ONE grouped query, no
  Graph call at all; **(b)** `folder.childCount` from the SAME listing
  call that discovers the folder in the first place (no extra round trip);
  **(c)** Graph Search — the LAST resort, only for a folder with neither,
  at concurrency 2 (was 8) and bounded by a shared wall-clock search
  budget (120s default) after which any still-unresolved folder just takes
  childCount (even 0) instead of queuing another Search call. Every
  folder/shard records which signal sized it
  (`known`/`child_count`/`search`/`none`) so the UI can say "≈" honestly
  per shard, not just for the plan as a whole. If the budget runs out with
  NO usable signal anywhere, planning gives up cleanly and the run falls
  back to the inline crawl instead of enqueueing a plan balanced on
  nothing but a 429 storm — the report on that (now closed) planning row
  names `mode: "inline (planner fallback)"` and why.

  **Folder scopes are sized from what the crawler already holds under
  them, and small shards are bundled (#2954).** A folder scope used to be compared against its
  whole drive's total, so on a large drive holding hundreds of folder
  scopes none looked small: every one was split into packed folder shards
  plus a remainder. One such connection planned 996 shards for an
  incremental run of 982 changed documents, and at a few minutes of fixed
  cost per shard the run took most of a day. Now:
  - A folder scope is planned from the number of files the crawler already
    holds a cTag for under it. That count is summed over every target the
    last persisted plan gave the scope, so it works when many scopes share
    one collection. If it fits under `shard_target_docs`, the scope gets
    one whole-subtree shard, with no listing or Search call. A scope with
    no crawl history falls back to the Graph sizing.
  - Every single-target shard with a sized estimate (a small scope's whole
    subtree, or a split scope's packed folder) is then packed with others
    into bundles of at most `shard_target_docs` expected documents and 25
    targets each. Each target keeps its own scope (collection, filter,
    exclusions) and its own crawl-state row, so bundling never moves a
    cursor.
  - Remainder shards, and shards of unknown size, are never bundled. If a
    scope is removed after planning, its bundle skips it (reported under
    `scope_errors`) and still crawls the other scopes.
  - `shard_target_docs` is therefore also the lever for how many jobs an
    incremental run fans out to: raising it packs more small scopes into
    each job.
  - A shard that ingested nothing no longer queues a streamed facts pass.
  - The connection-level cTag seed (what the crawler recorded before
    sharding) is kept after a sharded run rather than cleared. A file
    matched through it is copied into its target's own row. Clearing the
    seed made the next bare walk (a re-plan, a 410, `resync`) download and
    convert again every file last seen before sharding.

  An existing connection keeps reusing its persisted plan. Trigger one run
  with `force_replan` after upgrading to adopt the new planning. A scope
  that was split before is now one whole-subtree target, keyed on the
  scope's own root, which is the key its old remainder shard already
  used. It therefore resumes from the remainder's cursor rather than
  walking the subtree from scratch. On that re-plan it also inherits the
  retired packed targets' per-file state (cTags and retry entries), so a
  later deletion of a file a packed folder used to own is still applied.

  **Visibility from the first second.** The parent `extraction_runs` row
  opens with `phase="planning"` BEFORE any Graph call — the fleet
  dashboard and source card show "planning k/N folders" (checkpointed as
  folders resolve, logged at INFO every 50) instead of nothing for the
  whole planning window, which used to be silent.

  **The plan is persisted and reused.** A re-trigger reuses the
  connection's LAST persisted plan — starting children within seconds —
  unless the confirmed scope SET changed since it was built, `resync` is
  set (which also drops every cursor), or `force_replan` is set (the
  targeted "re-balance the shards" control that touches NO cursor —
  `agnes admin sharepoint extract <id> --replan` / `POST …/extract
  {"force_replan": true}`).

  Preview what a trigger would plan right now, without triggering
  anything (and without consulting the persisted plan — a preview always
  computes fresh): `GET /api/admin/sharepoint/connections/{id}/shard-plan
  [?min_modified=YYYY-MM-DD]` (`agnes admin sharepoint shard-plan
  <connection_id> [--min-modified YYYY-MM-DD] [--json]`), or the source
  card's **Parallel crawl — preview shards…** control. Response:
  `{mode: "inline"|"sharded", target_docs, signal, shards: [{drive_id,
  index, label, signal, expected, targets_count}], loose_root_files}` —
  `expected` is a live count, always shown "≈", never exact.
  - `index` numbers the shards of that FRESH plan. It matches the
    persisted plan's numbering only when the next trigger re-plans
    (`force_replan`, `resync`, or a changed scope set).
  - To re-run a shard of the plan a run actually used (`POST …/extract
    {"shards": [i]}`), take its index from that run's
    `GET …/extraction/status` shard list, not from a preview.

  **Per-site operator controls fan out to every shard unchanged:**
  - `resync` drops every shard's cursor AND the persisted plan itself, so
    the next trigger both re-enumerates from scratch and re-plans fresh.
  - `force_replan` drops only the persisted plan, without touching any
    cursor — for re-balancing shards after the site's own shape changed
    enough that the old grouping no longer fits well.
  - `force_reprocess` / `retry_failed` / `retry_empty` / `concurrency` /
    `timeout_s` on `POST …/extract` fan out to every child as-is —
    `retry_failed`/`retry_empty` replay each shard's OWN backlog (scoped
    by its own delta-unit keys, never another shard's), and `timeout_s`
    bounds each CHILD independently, not the run as a whole.
  - `POST …/extraction/stop` sets ONE cooperative flag; every child stops
    at its own next checkpoint boundary.
  - `shards: [i, ...]` (1-based) on `POST …/extract` re-runs only the
    named shard indices from the connection's LAST persisted plan —
    opening a fresh parent run scoped to just those shards, never
    re-planning — the supported replacement for "re-run one clone" below.
  - `409 extraction_already_running` while the site's TOP-LEVEL run row is
    still `running` — a sharded site's run is not "done" until its LAST
    child finishes, even though the triggering job (the planner) itself
    finished the moment it enqueued the children.

  **Observability**: the fleet dashboard and the source card's Run row
  both gain a "k/K shards" badge/line for a sharded site, and a per-shard
  breakdown (label, outcome, absolute files done/seen, the live "≈"
  expected count, checkpoint age, a stuck flag, and any error) — a shard
  CHILD never appears as its own row anywhere; only the parent (planner)
  run does.

  **Migrating an instance with manual split connections** (the pre-2026-09
  workflow below): nothing breaks on upgrade — each clone auto-shards on
  its own if it is itself large, and the original connection's whole-drive
  cursor seeds its own remainder shard, so re-ingesting nothing is a no-op.
  To fold everything back onto one connection: delete the clone
  connections (their scopes go with them), `POST …/collections/consolidate`
  on the original to fold the now-orphaned per-folder collections into its
  own, then `POST …/extract` — the planner shards it automatically and
  already-ingested documents upsert to a no-op on `(collection,
  stable_id)`. To keep every part's crawl/facts progress instead of
  re-downloading, fold with `POST …/connections/{id}/splits/merge` (below)
  FIRST — it unions each sibling's scopes and progress onto the target —
  then trigger the target.

- **Manual multi-connection split (deprecated).** `GET …/split-plan`
  (`agnes admin sharepoint split-plan`) / `POST …/splits` (`agnes admin
  sharepoint split`) — the pre-2026-09 way to parallelize a big crawl by
  hand: clone the connection N times (`POST …/clone` / `agnes admin
  sharepoint connection clone <connection_id> --name <name>` — a sibling
  wired to the SAME tenant/client identity and certificate/client-secret,
  with zero scopes) and bulk-confirm each clone's slice of the site's
  top-level folders as scopes (`POST …/scopes/bulk` or `agnes admin
  sharepoint scope bulk-add <connection_id> --path "Folder A" --path
  "Folder B/Sub" [--drive-id <id>]`, or `--paths-file split.json`), all
  routed to ONE shared collection by default (`--collection-id <id>` /
  `--collection-name <name>` for an explicit target, mutually exclusive
  with each other and with `--per-folder-collections`, which restores the
  OLD one-collection-per-folder default). Superseded by automatic sharding
  above for its original purpose (parallelizing one big crawl) — kept as a
  migration-window escape hatch only: `POST …/splits` answers with a
  `Deprecation: true` response header, and both endpoints are slated for
  removal after one release. `GET …/split-plan`'s response gains one
  ADDITIVE field, `mode` (the SAME verdict `shard-plan` would give this
  connection right now — an informational hint, `null` if it could not be
  computed). `409 split_exists` refuses a repeat `POST …/splits` under
  names that already exist. The SharePoint connection card's legacy split
  panel (▸ Settings & defaults → Legacy tools → **Split into N connections
  (deprecated)…**, behind **Preview shards…**) still previews and applies
  it from the browser.

  **Already split without the shared-collection option?** `POST
  …/connections/{id}/collections/consolidate` or `agnes admin sharepoint
  collections consolidate <connection_id> --target-name <name> |
  --target-collection-id <id> [--execute]` folds a connection's per-scope
  collections into one target after the fact — a dry-run preview (the
  default) lists what would be folded and how many files, `--execute`
  performs the real merge (files/chunks/claims re-pointed, grants unioned,
  emptied sources soft-deleted). Also reachable from the source card's
  overflow menu (**Consolidate collections…**, an inline drawer row).
  `--site` (`include_split_siblings: true`) widens the fold to every OTHER
  connection FROM THE SAME `POST …/splits` call — one call instead of
  repeating this once per part with the same target; refused with `409
  sibling_crawl_running` if a family member's crawl is currently queued or
  running. PG-only (A3 ratchet).

  **Merging the parts back into one CONNECTION** (a step further than
  folding collections above — this also unions the crawl/facts progress,
  so the merged connection resumes incrementally instead of re-downloading
  the site). Once a split site no longer needs to run in parallel — or a
  site was split by hand into several sibling connections and it is time
  to fold it back — `POST …/connections/{id}/splits/merge` or `agnes admin
  sharepoint split-merge <target_id> --sibling <id>... | --all-siblings
  --target-collection-id <id> | --target-name <name> [--execute]` (source
  card overflow menu → **Merge split parts back into this source…**) is
  the REVERSE of the split above: it moves every sibling's scopes onto the
  target (deduped by `(source_scope_id, drive_id)`), unions each sibling's
  crawl state (delta-link cursors, cTags, the failed/empty-document
  backlogs) and facts state (the extraction ledger) onto the target's own,
  folds every involved scope collection into one target collection (the
  SAME repository `collections/consolidate` uses — never reimplemented),
  and re-points each sibling's run history onto the target. `--all-siblings`
  folds in every OTHER connection named like this one's own split family
  (the `"<source name> — part i/n"` convention `POST …/splits` already
  establishes); `--sibling <id>` (repeatable) names siblings explicitly —
  the only form that works for a site split by hand under different
  names. Refused (`409`, nothing touched) while any involved connection
  has a running crawl/facts job, while a sibling carries ACL-mirroring
  permission zones or a mirrored-scope audience mapping different from the
  target's own, or while a scope collection being folded is still
  referenced by a connection OUTSIDE the merge group. Siblings are marked
  merged-away (their scopes cleared) rather than deleted — their
  credentials are left untouched; remove a merged-away sibling later with
  the ordinary `DELETE /api/admin/source-connections/{id}` if it is no
  longer needed. Dry-run by default. PG-only (A3 ratchet).
- **"Modified since" age filter — a SCOPE's own setting (TCRD-296 gap
  #80), with a connection-wide default.** A backfill run only needs files
  modified on/after a cutoff date instead of re-walking a whole
  multi-year corpus, and different scopes on the same connection
  routinely need different cutoffs (a fresh site vs. a decade-old
  archive) — so `min_modified` lives on the scope itself, not only on the
  connection:
  - **Set it where the scope is defined**: the connect wizard's Share
    step (a date input per scope row, pre-filled from the scope's own
    current value), `POST …/scopes` (`ConfirmScopeBody.min_modified`) for
    one scope, or `POST …/scopes/bulk`
    (`agnes admin sharepoint scope bulk-add <connection_id> --path <p>
    --min-modified YYYY-MM-DD`) as a bulk default for every scope that
    call creates. `agnes admin sharepoint scope list <connection_id>`
    shows each scope's EFFECTIVE filter — its own override, or
    `(default)` when it is inheriting the connection's.
  - **A scope with no override of its own inherits the connection-wide
    default** — `extraction.crawl.min_modified`, set (or cleared) via
    `PATCH …/extraction/crawl-config` (`agnes admin sharepoint
    crawl-config <connection_id> --min-modified YYYY-MM-DD` / `--clear`)
    or the "Crawl filter (default)" control on the source card, next to
    "Facts policy". This is exactly what every scope did before the
    per-scope field existed — an instance that never sets a per-scope
    override sees no behavior change at all.
  - An item with no modified timestamp is always kept (never silently
    dropped), regardless of which level the effective cutoff came from.
  - **Widening a scope's filter (its own, or the connection default it
    inherits) after that scope has already been crawled needs a
    "Re-enumerate from scratch" run afterwards** — the delta cursor has
    already moved past whatever the old, narrower cutoff skipped, and a
    plain re-crawl only walks changes since the last cursor, not the
    files the old filter excluded.
- Webhooks for near-real-time updates: mint the secret
  (`POST …/webhook`), then `POST …/subscriptions/ensure` — Agnes owns the
  Graph subscription lifecycle including renewals
  ([`api-reference.md`](api-reference.md) → *Graph subscription
  lifecycle*). Requires a public HTTPS origin (`AGNES_BASE_URL`).
  A notification is answered `202` immediately and handled afterwards. A
  drive-level notification does not name the changed item, so Agnes reads the
  drive's delta from a per-drive cursor kept in `config.extraction.webhook_delta_cursors`
  (separate from the crawler's own cursors) and starts a crawl only when the
  changed items sit under a scope folder at any depth: ancestry is resolved
  from the delta itself and, for what it does not list, by walking
  `parentReference.id` upward with bounded Graph lookups (at most 50 lookups
  and 20 levels per drive per notification). A change is out of scope only when
  the walk reaches the drive root without meeting a scope folder. A whole-drive
  scope, a site scope, a scope without a `drive_id`, an empty delta, an expired
  or missing cursor, an ancestry the walk cannot resolve (a lookup cap, a Graph
  error, a deleted parent) and any Graph failure cannot be ruled out, so they
  start a crawl as before. Only a notification whose `subscriptionId` is one
  Agnes recorded for the connection names a drive; the notification's own
  `resource` is never trusted. An item moved out of a scope folder is not
  recognised by the filter; the next crawl that does run (a later in-scope
  change or the scheduled sweep) removes it.
  A change that arrives while a crawl of the connection is still running is
  not marked as handled: the drive cursor is held (the audit row shows
  `cursor_held: true`), so the next notification re-reads the same delta and
  starts a crawl once that one has finished, and the scheduled sweep covers it
  otherwise. On a sharded site the crawl counts as running until its last shard
  finishes, even though the planner job ended long before; no job is queued
  then, and the audit row names the running crawl's `run_id`. A run row left
  `running` with no shard job queued or running does not block: the webhook
  queues a crawl, which closes the abandoned row when it starts. A change that arrives while a crawl is only queued is
  covered by that crawl, which reads current state when it starts.
  Webhook-triggered crawls of one connection are spaced at least
  `extraction.webhook_min_interval_s` seconds apart (default 300; `0` keeps only
  the 60 s debounce), measured from when the previous webhook-started crawl
  actually finished (or started, while it runs) when that is later than its
  scheduled start, or from when the connection's last crawl finished as a
  whole, its last shard included and whether it succeeded or failed, when
  that is later still. A crawl inside the interval is deferred to its end, not
  dropped. A webhook dispatch does not touch `config.extraction.last_run_at`, so
  it never pushes the scheduled sweep back. The `webhook.sharepoint_received`
  audit row records `subscription_ids`, `resources`, `change_types`, the
  `decision` (`in_scope`, `out_of_scope`, `unknown` or `unmanaged_drive`), its `reasons` and `cursor_held`;
  an `unmanaged_drive` row carries `drive_ids` instead of `reasons` and `cursor_held`.
  On a connection in document mode that already has a managed drive, a notification for a drive that has no first
  load yet queues no crawl at all: it is recorded as `unmanaged_drive` with the drive ids, because a crawl of the
  whole connection to load one library is what stalls the drives that are already in sync.

### Keeping a site current

Two independent switches decide whether — and how often — a connection is
swept automatically:

1. **The instance-wide switch, `extraction.schedule`, turns the sweep ON at
   all.** Empty (the default) means manual-only: `POST …/extraction/run-due`
   never fires, because the scheduler never registers the row that would call
   it (`services/scheduler/__main__.py`). Set it to any cadence in this
   grammar — `"every 15m"`/`"every 1h"`, `"daily HH:MM[,HH:MM,...]"` (UTC), or
   `"cron <5-field expr>"` (UTC) — and the sweep starts polling every
   SharePoint connection on that cadence, checked independently against each
   connection's own last-run stamp. Set it in `instance.yaml` /
   `/admin/server-config`, not only in `SCHEDULER_EXTRACTION_SCHEDULE`: that
   env var registers the scheduler row, but `run-due` itself reads the yaml
   value and answers `no_schedule_configured` without it.
2. **A connection's own `extraction.crawl.schedule` (D.16) narrows —  it
   never widens — what the sweep does for THAT connection**, once the
   instance-wide switch above has turned the sweep on at all:
   - `"instance"` (the default, same as leaving it unset) — follow
     `extraction.schedule` exactly as every connection did before this
     override existed.
   - `"off"` — never picked up by the sweep, however often it polls; the
     connection is only crawled by an explicit `POST …/extract` (or a manual
     "Run now ▾" click on the card).
   - Any other value — the SAME cadence grammar `extraction.schedule` itself
     uses (`"every 6h"`, `"daily 03:00"`, `"cron 0 3 * * *"`, …) — REPLACES
     the instance-wide cadence for this one connection's own due-check. A
     connection with its own interval is evaluated against its own clock,
     independent of every other connection's cadence.

   Set (or clear) it with `PATCH …/extraction/crawl-config`
   (`agnes admin sharepoint crawl-config <connection_id> --schedule
   {off|instance|<cadence>}`) — the SAME endpoint and the SAME source-card
   control ("Crawl schedule & filter") the `min_modified` age filter above
   lives on; the two fields are independent (setting one does not disturb
   the other, as long as the caller re-sends the other's current value —
   both the CLI and the card panel already do this for you).

**The catch: a per-connection interval is only as fine-grained as the sweep's
own poll cadence.** If the instance-wide switch polls once a day (`"daily
03:00"`) but one connection sets its own `"every 6h"`, that connection is
still only actually EVALUATED when the sweep runs — once a day — so it fires
at most once a day in practice, not every 6 hours. For a connection that
genuinely needs a tighter cadence than its siblings, set the instance-wide
switch to the TIGHTEST cadence any connection needs and let the coarser
connections either follow it (`"instance"`) or set their own wider interval
(which is honored exactly, since polling more often than needed is free —
`is_table_due` just says "not yet").

Both the source card and the fleet dashboard (`/admin/extraction`) show a
best-effort **"Next run"** hint per connection — `None`/"not scheduled" for
an `"off"` connection or whenever the instance-wide switch itself has no
cadence configured (the sweep is not running at all, so there is nothing to
estimate). It is a display estimate only; the actual due-check re-evaluates
fresh on every sweep tick.

### Files deleted in SharePoint

A crawl with a stored delta link learns about a deleted file from the
`deleted` row Graph sends, and removes the document. A listing that starts
without a delta link (the first crawl, a resync, `force_reprocess`, the
restart after `410 Gone`) gets no such rows: it lists only what exists now.
When that listing reaches its delta link, the crawler compares it with the
Collection and removes, through the same delete path, every document the
target owns that the listing did not return. The run report counts them as
`reconciled_deleted` (#3536).

- **What a target owns.** A folder target owns the documents under its
  folder. A drive target owns the whole drive, minus the root folders of the
  other Scopes (of any connection) that feed the same Collection from the
  same drive. A shard owns its root, minus the roots of its sibling shards.
- **Graph confirms each removal.** Before removing a candidate, the
  crawler reads the item once (`GET /drives/{drive}/items/{id}`). The
  document is removed when the item is gone (`404`), sits on another drive,
  or no longer lies under the root folder of any Scope that feeds the
  Collection. That last check walks the item's parent folders by id, so a
  renamed Scope root never misleads it; an item whose parent Graph does not
  name is kept, and each folder is looked up at most once per target. A file moved to another folder the
  same Collection is fed from (a sibling shard's folder, another Scope's
  folder) is kept, and the crawl that lists its new place updates its path.
  This costs one call per candidate plus one per parent level when the file
  still exists, and candidates are rare.
- **Root paths.** Each folder Scope row stores the drive-relative path of its
  root folder as `rel_root`. The crawler writes it on every crawl of its
  connection, so a renamed root is picked up at the next crawl. The
  reconcile reads the other Scopes' roots from there, with no Graph call.
- **Nothing is removed** when the listing was stopped, timed out, failed or
  was refused access; when the target's own Scope no longer feeds the
  Collection by the end of the listing; for a document written after the
  listing began; when
  a folder target's folder moved during the listing; for an anonymised or a
  site Scope; when the same Collection is also fed from another drive, by a
  whole-drive Scope on the same drive, or by a folder Scope with no stored
  `rel_root` yet; and for documents routed to a Permission Zone Collection.
  Each skip logs a warning that names the target.
- **A resync interrupted after its first page** resumes from the saved
  `nextLink` and does not reconcile; the next full listing does.
- **A reconcile that does not finish** (stopped, timed out, a Graph or
  database error) drops the target's new delta link before the error goes up,
  so the next crawl lists the target in full again and reconciles it then.
  The deadline and the Stop request are checked before every candidate.
- **After the upgrade that brought this**, documents whose deletes were lost
  earlier disappear at the next resync of each connection, once every
  connection that feeds the same Collection has crawled at least once (that
  crawl stores its Scopes' `rel_root`).

### Registering sites by API

A tenant that grants the app one site at a time (`Sites.Selected`) cannot let
Agnes find the sites it was granted: Graph's site search and `getAllSites`
need `Sites.Read.All`, and reading a site's grants needs
`Sites.FullControl.All`. The client's own onboarding script tells Agnes
instead, with a token that can only manage one connection's sites. Behind
`features.sharepoint_site_registration`, off by default.

**Setting it up (admin).**

1. Create a service account (`agnes admin service-account create`).
2. Name it as a Site registrar on the connection, with the groups each new
   site's collection is granted:
   `agnes admin sharepoint site registration <connection-id> --service-account <id> --group <group-id>`
   (`PUT /api/admin/sharepoint/connections/{id}/site-registration`). The call
   replaces both lists; the groups apply to sites registered from then on.
3. Mint its token on **Admin → Users**: the service account's **Mint token**
   dialog has the kind **SharePoint site registration** while the switch is
   on, listing the connections that name the account. It calls
   `POST /api/admin/sharepoint/connections/{id}/site-registration/tokens`
   (`{"service_account_id": "...", "expires_in_days": 90}`), which needs an
   interactive admin session like every route that mints a durable token, so
   `agnes admin sharepoint site token` works only from a session, not a PAT.
   The token carries only `write:sharepoint-sites:<connection-id>`, works on
   that one connection's sites routes, and is refused everywhere
   else.

**What the token does.** All three routes also accept an admin.

- `POST /api/sharepoint/connections/{id}/sites` with `{"site_url": "..."}`
  resolves the site with Graph. A refusal (403 or 404) answers
  `409 site_not_granted`, so the token can never reach a site the app is not
  granted. A connection with no existing preset group answers
  `409 no_preset_groups`: a site only admins could see is never created. A
  new site becomes a site Scope (every library on the site) with its own
  collection, named after the site and granted to the preset groups, and
  answers `201`; a site
  that is already a Scope on the connection answers `200` and changes
  nothing. No crawl starts: the next scheduled run (`POST /extraction/run-due`)
  crawls it.
- `DELETE /api/sharepoint/connections/{id}/sites?site_url=...` (or
  `?site_id=...`) removes a site registered through this API and purges it.
  It makes no Graph call, so it works after the grant is gone.
- `GET /api/sharepoint/connections/{id}/sites` lists the sites registered
  through this API.

**The purge.** Removing a site deletes its Scope, revokes every grant on its
collection and soft-deletes it, then deletes each of its files through the
same path a single-file delete uses: the text, chunks, blobs, derived tables,
and the claims on it, followed by the fact-graph sweep of subjects left with
no claims. It also drops the crawl's delta links and retry queues for the
site's libraries, so the site crawls in full if it is registered again. A
site whose collection another Scope also feeds is refused
(`409 site_collection_shared`) rather than purged in part. A purged site that
is registered again gets a fresh collection; only a collection that was never
purged (a site unticked in the wizard) is re-adopted.

Each site gets its own collection rather than sharing one: the crawler stores
documents by their path inside a library, and a collection holds one document
per path, so two sites' `Proposal.docx` at their library roots would replace
each other in a shared collection.

A crawl that is running when a site is removed can still write a few of the
site's documents afterwards. Each purged collection is therefore listed in
the connection's crawl state for seven days, and every crawl of the
connection purges whatever reached it since.

**Revoked grants.** When a crawl cannot reach a registered site, it looks the
site up again by its URL with a fresh token. Only a 403 or 404 from that
lookup purges the site, the same way as removing it. A timeout, a 5xx, a
throttled call, a token failure or a lookup that succeeds keeps the site and
its documents, and the next crawl tries again. If every registered site on
the connection is refused in the same run (and there is more than one), the
crawl purges none of them and records `sharepoint_site.revoked_purge_held`:
that pattern points at the app's consent or credentials, not at single
grants. The run report lists what it purged, held and kept under
`site_purges`.

Sites an admin confirmed in the wizard are not affected: a revoked grant on
them is still only recorded in `scope_errors`.

### Folder Reindex (any reader, one folder)

A reader of a Collection can reindex one of its folders from the Library
(`/library/{slug}?q=<folder>`), with `agnes collections reindex-folder`, or
through the `collection_folder_reindex` MCP tool (#3622). It is the answer to
"I just uploaded files and the background sync has not picked them up", and it
works while the connection's crawl is running, queued or hung.

- **What runs.** A `sharepoint-folder-reindex` job lists the folder with
  Graph folder delta, without a stored delta link, and sends each item through
  the crawler's own per-file pipeline (`crawl_subtree`, the same seam shard
  children use). A file counts as unchanged when any crawl state row of the
  connection (the connection-level row or a shard's own row) stores its
  current cTag; those rows are read, never written. A file only a reindex
  indexed has no stored cTag, so the next reindex downloads it again until a
  crawl records it. Because the listing is complete and bare, the deletion reconcile
  above removes the folder's documents whose files are gone.
- **What it never touches.** The connection's crawl state (delta links,
  cTags, failed-item backlog), its `extraction_runs` rows, its run
  generation and its stop flag. The next crawl downloads the reindexed files
  once more, finds the same content hash and does nothing with them.
- **Where it runs.** On the `interactive` worker lane: two slots that every
  process serving the `extraction` lane spawns by itself. There is no
  `AGNES_WORKER_LANES` token for it and no compose change; only the
  folder-reindex kind may use it, so a hung crawl or a busy LIGHT lane never
  delays a reindex. A process that does not serve `extraction` does not run
  it, and the Library offers the button only when `sharepoint.enabled` is on
  and the converter dependencies are installed.
- **Dedupe and limits.** The idempotency key is
  `sharepoint-folder-reindex:{connection}:{folder_item_id}`, so repeated
  clicks share one job. A Library page opened while a reindex of that exact
  folder is queued or running gets its job id and follows it, so a reload
  keeps the progress. The job stops after `extraction.folder_reindex_timeout_s`
  (default 900 seconds, 60 to 86400, admin-editable in `/admin/server-config`),
  not the crawl's `extraction.timeout_s`. Above 5,000 and
  50,000 indexed files under the folder, the request is refused with
  `409 folder_is_large` until it carries `confirm_large: true`: the Library
  asks the person when they click the button, the CLI needs `--yes`, and the
  MCP tool tells the agent to ask the user before it calls again.
- **Who may ask.** Any reader of the Collection, for a folder the Collection
  already shows, inside its own Scope or Permission Zone, and only when the
  caller can read every Collection the folder's files are routed to. Every
  refusal answers the same `404 folder_not_reindexable`; the reason is logged.
  An agent principal is authorized through its own effective scope for every
  destination, and the audit record names the agent; when the job starts, the
  agent's authority is resolved again. The request is audited as
  `collection.folder_reindex_requested`. When the job starts it checks again:
  the folder must still be at the requested path, route to the same
  Collections, and the requester must still read all of them; otherwise the
  job fails with `folder_moved`, `destinations_changed` or `access_revoked`.
  A reader can tell from the answer (202 or 404) whether a folder they see
  holds a Permission Zone they cannot read; nothing else about it is revealed.
- **From a pasted link.** A SharePoint URL (address bar, library view or
  "Copy link") is accepted instead of a path, in the Library search box, the
  CLI and the MCP tool. Its host must be the host of a drive feeding the
  Collection (checked with `GET /drives/{id}?$select=webUrl` before the link
  is sent anywhere); Graph `/shares/u!{base64url}/driveItem` then resolves it
  to the folder, which needs no indexed file yet. The same Scope, Zone and
  destination checks apply, and every refusal is still the same 404.
- **Which Scope.** The folder maps to the Scope whose stored `rel_root` holds
  it (the deeper one wins when two do), with no Graph call; one call then
  finds the folder's item id. A stale `rel_root` is refreshed from Graph and
  the lookup retried once. A pasted link picks the Scope the same way, among
  every connection's Scopes on the link's drive, and runs through the
  connection that owns it. A folder that only a site Scope feeds is not
  offered: the site's drives are not enumerated yet (#3864).
- **New items with their own permissions** are treated as the crawl treats
  them: the reindex applies the Scope's `excluded_subtrees` and does not probe
  new items itself. The planned probe waits on #3633 (Graph rejects the
  unique-permission probe the subtree sweep uses).
- **"Files up to date as of".** The later of two starts: the latest
  top-level `extraction_runs` row of the folder's connection that ended
  `done`, reported no `scope_errors` entry for the folder's Scope and is not
  a partial shard rerun (`report.partial_shard_rerun`, written when an admin
  re-runs selected shards); and the latest `done` reindex of this folder or a
  folder above it, in this Collection, with no failed files.
- **Facts.** With `extraction.facts.stream_every` above 0, the reindex
  queues the same streamed facts pass a crawl does at its end, so facts follow
  even while the crawl is hung. With it at 0 (the default), facts for the
  reindexed files come with the next crawl's chained facts pass.
- **Permission Zones inside the folder.** New and changed files inside a Zone
  are routed to the Zone's Collection, but a file deleted inside a Zone is not
  removed by the reindex; the full listing does not remove it either yet
  (#3536).
- **Notification.** When the job finishes or fails, the person who asked
  (for an agent request, the person driving the agent) gets an inbox
  notification of kind `folder_reindex` with the counts or a plain reason,
  linking back to the folder in the Library. The worker sends it only once
  the job row is final (`done`, or `failed` with no retry left, including a
  job the lease reaper finalizes), never for an attempt that will be
  retried. A request deduplicated onto a running job does not add its
  caller: the notice goes to whoever started the job.

## 6. Optional LLM stages (cost switches; scan OCR is on where a model credential exists)

| Stage | Switch | What it buys | Cost order |
|---|---|---|---|
| LLM name detection | `extraction.anonymization.detector: "llm"` | recall on names regex can't pattern-match | ~$5 / 1 000 docs (Haiku) |
| Scan OCR | `extraction.scan_ocr.enabled` (default on with a model credential) | text from image-only PDFs | about $0.001 / page at Haiku 5.5 list price (about 2.2k image tokens in, 1.5k out; triaged — see below) |
| Facts extraction | `extraction.facts.enabled` (+ `graph.enabled`) | knowledge-graph facts with verbatim evidence | ~$0.05 / doc (Haiku), measured live — see `config/instance.yaml.example`'s `facts` block |

Scan OCR also reads an image-only PDF uploaded to a collection, with the
same settings, triage and cost. For an upload the path patterns below match the
file name, as an upload has no folder path.

**Scan OCR triages a document before paying to transcribe all of it**
(`extraction.scan_ocr.triage`, on by default once `scan_ocr.enabled` is —
`triage.enabled: false` restores the old all-or-nothing behaviour, byte for
byte). Two stages, cheapest first:

1. **Metadata rules, no model call.** `skip_path_patterns` /
   `full_path_patterns` (case-insensitive substring or glob against the
   document's path — e.g. `"Tax Returns"` to skip, `"Data Room/*Contract*"`
   to always transcribe in full; a `full_path_patterns` match always wins),
   `max_size_mb` / `max_pages_for_preview` (skip a document too large or too
   long), and `min_pages` (a document this short just gets transcribed in
   full — triaging it costs about the same as skipping it).
2. **A `preview_pages`-page preview (default 5) + one classification call**,
   for anything the rules above left undecided: the preview pages transcribe
   exactly like any other page, then ONE extra text-only call (never the
   page images again) returns `{doc_type, language, scan_quality, continue,
   reason}` via a strict tool-use schema. `continue: true` is the only thing
   that pays for the rest of the document (up to `max_pages`, appended to
   the preview); a malformed or missing verdict is always treated as
   `continue: false` ("triage_unparseable"), never a guessed yes.

A document that stops after the preview still keeps those pages and a
one-line marker (`<!-- scan_ocr: preview N of M pages; triage: <doc_type>;
continue=<bool>; reason=… -->`) so it stays searchable and identifiable —
unless `preview_pages: 0`, which reproduces the pre-triage "empty" outcome
(no text at all) for a document a rule already decided to skip. **Cost
model**: a `skip`/`triage`-stopped document costs `preview_pages` page-calls
(≈5 × the per-page price above) instead of up to `max_pages`; only a
`continue: true` verdict (or an explicit `full_path_patterns` match) pays
the full bill. The run report's new `scan_ocr` block —
`{previewed, continued, stopped, pages_transcribed, stop_reasons: {…}}` —
is what an operator reads to see the split; `ocr_usage` (tokens/cost) keeps
working unchanged alongside it.

#### Sizing the bill before switching scan OCR on

Two numbers decide whether the spend is worth approving, and both are
already recorded on the instance before OCR has ever run:

1. **The backlog** — every document that converted with no text and sits in
   a connection's `convert_empty` backlog. `retry-empty` replays all of it
   the moment OCR is on, so this is a one-off bill.
2. **The run-rate** — how many such documents arrive per day, from when each
   backlog entry was first seen. This is the ongoing bill.

`scripts/scan_ocr_backlog_report.py` reports both, per connection, without
writing anything:

```bash
# through the admin API (backlog per connection; run-rate from the window's run reports)
AGNES_ADMIN_TOKEN=... python scripts/scan_ocr_backlog_report.py --base-url https://<host>

# through the database (first-seen run-rate, a per-day histogram and size buckets)
DATABASE_URL=postgresql://... python scripts/scan_ocr_backlog_report.py --json report.json
```

The API path only issues `GET`s. The database path starts every transaction
read-only (`default_transaction_read_only` as a libpq startup option) and
issues only `SELECT`s; for a hard guarantee give it a read-only role. Secrets
stay off argv: `--token` takes `env:NAME` only and `--dsn` refuses a literal
that embeds a password (`env:NAME` or `DATABASE_URL`). Connection names are
hashed unless `--no-redact` is passed, and document paths are never printed.

The two sources measure the run-rate differently. The database path reads the
`first_seen_at` each backlog entry was recorded with, so it is the number of
*new* empty-text documents per day. The admin API has no first-seen date to
offer, so that path counts the `convert_empty` outcomes in the run reports
whose run started inside the window — a document re-crawled by a `resync`
counts once per run — and the report says so under its RUN-RATE line. Both
are honest lower bounds where the data is capped, and the report marks them
with `≥`: each crawl-state kind of a connection (the connection-level
`crawl` state, plus one per delta unit on a sharded site) holds at most
5 000 backlog entries (the oldest are evicted), and the API's backlog count
covers the connection-level state only, so a sharded site is sized through
the database, the API's window reads at most 500 runs, and a run's
itemised failure list is cut at 5 000. A document that later converted with
text leaves the backlog, so the database run-rate is new demand net of what
a re-crawl already resolved; a connection whose breakdown cannot be read is
reported as unknown and left out of the totals rather than counted as zero.

Page counts do not exist before OCR has run, so pages are estimated from file
size (`--bytes-per-page`, default 100 kB) when the backlog entry carries one
and from `--pages-per-doc` (default 10) otherwise; `--input-tokens-per-page`
and `--output-tokens-per-page` are the per-page token assumptions. Prices
come from the table `/admin/usage` bills with (`src/llm_pricing.py`) for a
Haiku-class and a Sonnet-class model, plus any `--model` you name, as a
**floor** (triage on, every document stops after `preview_pages`) and a
**ceiling** (every document transcribed up to `max_pages`). The real bill
lands between the two; the first day's `scan_ocr` block in the run report
(`continued` vs `stopped`) says where. Plug the report's numbers into
`backlog pages × price per page` once and `daily pages × price per page`
ongoing.

**A document that converted with no text is not a permanent dead end.**
Every `convert_empty` outcome (typically an unreadable scan, most often
because scan OCR was off when it was crawled) is recorded in the
connection's persisted crawl state as it is encountered; turning
`extraction.scan_ocr.enabled` on does nothing for documents already crawled,
since Graph's delta feed never re-offers an unchanged item on its own.
`POST …/connections/{id}/extraction/retry-empty`
(`agnes admin sharepoint retry-empty <connection_id>`) re-queues exactly
that backlog for another conversion pass, before the connection's ordinary
incremental crawl — see [`api-reference.md`](api-reference.md) for the exact
contract. The same replay is also available as `retry_empty: true` on the
main `POST …/connections/{id}/extract` (`agnes admin sharepoint extract
<connection_id> --retry-empty`), so the source card's `Run now ▾` popover
can combine it with `resync`/`retry_failed`/`force_reprocess` in one
request instead of a second call — the standalone `retry-empty` route is
unchanged and still works on its own.

**Every reprocessing action an operator needed the shell for is a button**
(TCRD-296 synthesis). Besides the empty-conversion backlog above, a
connection also keeps a `failed_items` backlog — every convert-stage
failure (a conversion crash, a transient download error), including ones
already given up on after repeated attempts — replayed by `POST
…/connections/{id}/extract` with `{"retry_failed": true}`
(`agnes admin sharepoint extract <connection_id> --retry-failed`) BEFORE
the run's ordinary incremental delta walk. A SharePoint content-delta run
(document mode) stops that replay after `extraction.retry_replay_budget_s`
(900 s by default) and reads the feed; the next replay starts with the
files tried longest ago. The source card's **Not
indexed** panel shows one action per non-zero category (`Retry failed`,
`Retry with OCR`); its own **Run now ▾** popover offers `Retry files that
failed (N)`/`Retry files that came back empty (N)` as checkboxes
combinable with `resync`/`force_reprocess` in one request; `N` is read
from `GET …/extraction/status`'s
`failed_items_count`/`empty_items_count` — the persisted backlog sizes,
never a client-side guess. The fleet table at `/admin/extraction`, one
screen down, still shows the same two numbers per connection. A plain
`Run now ▾` click with no options ticked is the "Re-run" case — the same
trigger a scheduled sweep or `agnes admin sharepoint extract
<connection_id>` would use. Every button is a thin wrapper over the
routes documented here and in [`api-reference.md`](api-reference.md) —
nothing new is introduced at the protocol level, only a door that does
not require a terminal.

**The source card reads run state in its header, not only "Healthy".** A
one-word state chip (`Running` · `Stalled` · `Failed` · `Queued` ·
`Paused — provider limit` · `Needs attention` · `Up to date` · `Never
run` · `Certificate expired`, folded in that severity order) sits beside
five absolute numbers (Indexed, Not indexed, Facts, Shared with, Spent)
and a live line while a run is going (`N of ≈ M files · rate files/min ·
about ETA left`, or `Extracting facts · N of M` during the facts phase).
The Indexed tile follows the status poll's connection-wide
`indexed_documents`, and the Runs panel's row is the **Latest run**, named
by its kind (`crawl`, a retry, a forced reprocess, a full re-crawl — the
status payload's per-run `trigger`) with the connection's own indexed total
beside it: after a targeted retry its counters describe that one run, not
the connection. The Facts panel's "Rejected facts (last pass)" reads the
newest facts-ingest run report touching THIS connection's own scope
collections (`graph_ingest_runs_repo().latest_for_corpus_ids_by_key`),
never the newest run on the instance.
The live line's rate reads `GET …/extraction/status`'s `files_per_min`
(the fleet view's own windowed-rate computation, `_files_per_min`); the
`Queued` rung reads the new `crawl_job` field — the queued/running
`corpus-extraction` job, mirroring the existing `facts_job` — so a
connection with a job waiting for a free worker slot no longer reads
"never run" until the run actually starts. `agnes admin connection
rename <id> <name>` is the CLI counterpart to the card's overflow-menu
`Rename…` item.

**Documents that never convert stop costing a full attempt (2026-09-04
finding #66).** A live crawl found a folder of hundreds of spreadsheets that
had failed conversion identically on every previous pass — each one still
walked the whole rescue chain under the size-aware conversion budget on
every replay, holding conversion children for minutes and dropping page
throughput from ~70k items/h to ~100 items per 10 minutes. Every
`failed_items` entry now keeps a closed-vocabulary `error_class`
(`markitdown_reject`, `libreoffice_no_output`, `pdfium_error`, `timeout`,
`memory_kill`, `worker_crash`, `ingest_error`, `download_error`, `other`)
alongside its attempt count and last error text. A document whose most
recent failure is DETERMINISTIC (`markitdown_reject`, `libreoffice_no_output`,
`pdfium_error`, or `ingest_error` against unchanged content) and has already
failed twice is skipped WITHOUT a download on later runs — counted as
`skipped_doomed` in the run report, the source card's Run row ("N doomed
skipped (force reprocess to retry)"), the fleet totals line, and
`agnes admin sharepoint runs`. `download_error` and `other` are ENVIRONMENTAL,
never a property of the document, and stay retryable forever. The escape
hatch is the same one every other cTag-based skip in this module already has:
`force_reprocess: true` attempts a doomed item anyway, and a genuine content
change (a new cTag) always gets fresh attempts regardless of history. The
conversion rescue chain itself is also gated: when LibreOffice's own re-save
fails (a corrupt/unopenable source, a timeout, or a signal kill), the CSV/PDF
fallback — which would reach the identical LibreOffice mechanism on the
identical bytes — is skipped rather than retried, and which rung actually
stopped the chain is named in the recorded error.

**A document that repeatedly crashes or times out the converter is doomed
too, at a higher bar (TCRD-296 gap #74).** A resync of a 282k-document site
spent its first hours replaying 253 previously-failed documents in one
folder — 162 `worker_crash` (the same workbook SIGKILLed by the memory guard
every time), 71 `timeout` (the same files hit the time budget every run), 16
`libreoffice_no_output` — at roughly 5 documents per 10 minutes, and because
these files never get a cTag, every future crawl or resync re-downloaded and
re-converted them again for nothing. `timeout`, `memory_kill` and
`worker_crash` stay OUT of the deterministic set above (a busy host is not a
property of the file), but the SAME file crashing or timing out the
converter three times running, against an UNCHANGED cTag, is skipped WITHOUT
a download exactly like a deterministic reject — one extra attempt above the
deterministic threshold, since a crash or timeout is more plausibly a
one-off. The recorded reason names which rule fired: `doomed` for a
deterministic reject, `doomed_after_repeated_<class>` (e.g.
`doomed_after_repeated_worker_crash`) for this rule, in both the per-run
`skipped_doomed_items` and the standing `retry_backlog.doomed_sample` — so an
operator reading the run report or the fleet view can tell "the bytes are
rejected" from "this keeps crashing the converter" apart. The same
`force_reprocess`/new-cTag escape hatches apply. `retry_failed` alone does
NOT replay an already-doomed item under either rule — only `force_reprocess`
does — so a plain "Retry failed" click never re-burns hours replaying the
same doomed documents; combine it with "Re-process everything" to force them.

**A download that never finishes fails one document, never the shard
(`extraction.crawler.item_timeout_s`).** The per-item time bound used to cover
only the conversion child, and the download's own 120 s timeout applies per
read, so a response that kept trickling bytes held its item forever: the shard
sat on a single file for hours with no checkpoint while its job kept
heartbeating, the parent run could never finalize, and a webhook-triggered
crawl was refused as long as that run stayed open. The same setting now also
caps each item's whole download, retries and backoff included, at the
size-scaled conversion budget (`item_timeout_s` + 20 s per MB, capped at
30 minutes). When it expires the download is cancelled and its temp file
removed, the item is counted as a `download_failed` error and stays in the
retry backlog with `error_class: download_error` (which never becomes doomed),
and the shard moves on and checkpoints. `0` disables the bound.

The bound stops at the download on purpose. Hashing, conversion, anonymization
and ingest run synchronously, on a worker thread or on the crawl's own thread
at concurrency 1, and a thread cannot be cancelled, only abandoned. An
abandoned thread would keep its conversion slot's pipe, could still write a
document after a later delete of the same item, and would leave a delete
unconfirmed while the delta cursor moved past it. Conversion keeps its own
bound, the child-process kill described above.

**A resync or an admin-requested backlog replay is consumed once per job,
not once per byte-identical payload.** A worker recreated mid-run reclaims
the job and re-dispatches the SAME payload — including `resync: true` or
`retry_failed: true` — to `run_builtin_crawl`. Before this fix, a reclaimed
`resync` dropped the delta links the interrupted first attempt had already
progressed past, restarting the whole enumeration from zero on every
reclaim; a reclaimed `retry_failed`/`retry_empty` redid the entire extra
backlog pass the same way. Each of these one-shot payload flags now records
which `job_id` last actually applied it and is a no-op on a second call
naming that SAME job — a reclaim resumes from whatever the interrupted
attempt already persisted. A genuinely fresh trigger (a different `job_id`,
or a manual call this repo has no way to identify as a reclaim) always
applies, exactly as before.

**A transient database hiccup mid-crawl no longer costs the whole run
(TCRD-296 C.11).** The ingest step (storing the converted document and
handing it to the chunker) retries a closed family of infrastructure
faults — a connection-pool wait timeout, a dropped/reset connection, a
deadlock, a serialization failure — up to 5 times with a jittered
exponential backoff (1s → 16s) before counting the document as failed.
Anything else (a bad row, a bad statement, a genuine `ingest_file`
rejection) still fails on the first attempt, exactly as before; the retry
is scoped to infrastructure noise, never a document-content problem.
Should every retry be exhausted, the document lands in the same
`failed_items` backlog `--retry-failed` above replays.

**A database wait cannot hold a shard on one document
(`extraction.crawler.item_timeout_s`).** Every Postgres transaction the
crawl's ingest, rename and delete steps open runs with `SET LOCAL
lock_timeout` and `SET LOCAL statement_timeout` at `item_timeout_s` (300 s by
default, `0` disables). A lock wait on `corpus_files` or a statement that
runs past the bound is cancelled by the server. Its transaction rolls back,
so nothing is half-written. An ingest then fails as `ingest_failed` and stays
in the retry backlog with `error_class: other`, which never becomes doomed,
because a database wait says nothing about the document itself. Like every
class, it is given up after five failed attempts and stays visible as
`given_up`, and "Retry failed" (`retry_failed: true`) replays it. A rename is skipped and checked again next run. A
delete fails its shard rather than advancing past an unconfirmed delete.
Cancellation (`57014`) and lock-timeout (`55P03`) errors are not in the
transient family above, so they are not retried within the run. Waiting for
a pooled connection happens before a transaction begins, so it is bounded
by the pool's own checkout timeout (30 s by default), not by this setting. The
bound is a cap on each statement, not a deadline for the whole document: time
an item spends outside the database (converting, embedding a large document's
chunks) does not shrink the time its later statements are allowed. It is a
per-call context (`src.db_pg.capped_statements`), so no other
Postgres caller in the process is affected. On the DuckDB app-state backend
it has no effect.

All three can run against a self-hosted OpenAI-compatible endpoint instead
of the Anthropic API — globally (`ai.provider: openai_compat` + `ai.base_url`,
see the `ai` block in [`config/instance.yaml.example`](../config/instance.yaml.example))
or per stage (`extraction.facts.provider`, `extraction.scan_ocr.provider`,
`extraction.anonymization.provider`), e.g. the NER detector local while facts
stay hosted.

Facts extraction normally runs as the tail of a crawl (`corpus-extraction`),
so a document only gets a model call once it has been crawled and ingested
in the SAME run. To (re)build the graph over a corpus that is already
indexed — after turning `extraction.facts.enabled` on for the first time
over an existing connection — trigger it on its own, with its own wall-clock budget
(`extraction.facts.run_timeout_s`, independent of the crawl's own
`extraction.timeout_s`): source card → **Run a facts pass** (next to
**Run extraction now**; disabled, with the reason, while either switch is
off), `POST /api/admin/sharepoint/connections/{id}/facts-extract`, or
`agnes admin sharepoint facts-extract <connection_id>` (`--doc-id` narrows
it to one document, e.g. to test a prompt change cheaply; `--timeout-s`
overrides the budget for that one run). The pass is incremental — indexed
documents without up-to-date facts — so it is safe to repeat, and it runs
alongside a crawl; while one is queued or running the card's Run row says
so and the button is locked.

**A re-read is explicit.** A pass reads a document that is new, or whose content
or document date changed. A changed ontology, prompt (admin override or shipped
default) or model reaches those documents only; the ledger's `model` and
`prompt_fingerprint` are compared only in a run an admin starts. Existing
ledgers need no migration: the fingerprint's inputs did not change, and a normal
pass does not compare them.

| Change | Documents already read |
|---|---|
| Attribute added or removed | Stay. New and changed documents get it. |
| Description or rule line reworded, prompt edited | Stay. Offered as a re-read, because it could shift what is extracted. |
| New Entity Type or Relationship Type | Stay, and were not read for the new type. Offered as a re-read, with the count and cost. |
| Type removed | Stay. Re-reading adds nothing; new documents stop producing it, and its existing Claims remain. |
| Model changed, or the default moved at an upgrade | Stay. New and changed documents use the new model. |
| Default prompt changed in a release | Stay. A better default reaches them only through a re-read. |

One exception: a document the model found nothing in (ledger status
`empty_reply`) is read again by the next normal pass once the model or the
prompt fingerprint differs, and an ontology change changes the fingerprint.

The source card and `GET …/extraction/status` show the standing count
(`facts_older_version_documents`). Edit responses carry it too: `reread_notice`
on `POST /api/admin/semantic-models`, `POST /api/admin/ontology/drafts/{id}/save`
and `PUT /api/admin/prompts/facts-extraction`, and `warnings` on `POST
/api/admin/server-config` when the resolved model changes. To re-read,
`agnes admin sharepoint facts-extract <id> --reread`: the API answers `409
facts_reread_confirmation_required` with `documents`, `estimated_cost_usd` and
`cost_basis`, and starts only when the same count comes back as
`confirm_documents`. It needs `extraction.facts.enabled`.

**A trial on named documents needs no switch.** `--doc-id` runs with
`extraction.facts.enabled` off, turns on no chaining, runs as one job, and reads
only named documents inside the connection's collections and scope. It compares
the model and fingerprint, so a prompt test reads the document. `graph.enabled`
is still required. A confirmed re-read and a trial each write
`sharepoint_facts.extraction_triggered` with `mode`, `documents`,
`estimated_cost_usd` and `cost_basis`.

**Every route into extraction has the same two limits**, checked in
`run_facts_extraction`: the scheduled sweep, webhook crawls, manual runs,
retry-empty, a sharded crawl's parent, streamed passes and folder reindexes.

- `extraction.facts.max_documents_per_pass` (default 1000, 0 = off, read on
  every pass) limits one pass. Past it the pass stops with `interrupted_reason:
  document_limit` and `documents_left`, and does not continue. A pass that timed
  out continues with what is left of its limit; a fan-out splits the limit
  across its partitions and does not continue while a limit is set. A confirmed
  re-read uses its confirmed count instead and runs as one job, which continues
  after a timeout until that count is used up, so every confirmed document gets
  read. It reads more slowly than a fan-out. A re-read or a trial refuses with
  `409 facts_extraction_already_running` while any pass for the connection is
  queued or running, because a whole-ledger save would overwrite a partition's
  progress. A batch pass that used up its limit and timed out continues only to
  collect what it submitted. A corpus trigger that arrives during a trial or
  re-read dedupes onto it and reads nothing new, and status says so
  (`facts_pass_skipped`) until the next corpus pass starts. Nothing is recorded
  while `extraction.facts.enabled` is off, because no corpus pass could run.
- The `extraction_facts_spend_cap` switch and
  `extraction.facts.daily_spend_cap_usd` cap one UTC day across the instance.
  The figure is `llm_calls` for workload `extraction`, purposes
  `facts_extraction`, `facts_retry`, `facts_batch` and `facts_second_pass`,
  checked at most every 5
  seconds. At the cap in-flight calls finish, the pass completes with
  `interrupted_reason: spend_cap`, manual triggers answer `409
  facts_spend_cap_reached` and streamed enqueues skip; nothing restarts by
  itself. If the ledger cannot be read, or the amount is not a usable number, the pass stops with
  `spend_cap_unreadable`. With no amount set the cap is 50 US dollars a day; an
  amount of 0 caps nothing, and `facts_spend_cap.status` says `no_cap_set`. It can overshoot by the calls in
  flight, and batch results count only once collected, so the document limit is
  what bounds a batch pass.

**A pass continues itself until the ledger is done.** A single pass over a
large backlog can exceed `run_timeout_s` — it stops between documents
(`interrupted: timeout`), never mid-document, and whatever it already
extracted is shipped either way. When it stops that way with documents
still pending, the worker automatically enqueues the next pass on the same
connection (same idempotency key, so a manual "Run a facts pass" click
never races it), 30 seconds out, carrying over the same `--doc-id`/
`--timeout-s` the stopped pass ran with. It never continues after a stop,
a permanent provider error, or once the backlog is actually empty, and it
caps at 48 consecutive continuations per connection (an operator needs to
re-trigger by hand past that, which is itself a sign something upstream —
throughput, quota, a stuck document — needs a look). The source card's
facts line and `agnes admin sharepoint runs` both show how many documents
are still pending and whether a pass is currently chasing them ("N pending
· continuing" vs. "N pending · not running") — the second phrase is the
one that means an operator should intervene.

### Long tables in parts

One call per document caps a document's facts at what fits in one reply
(16,000 output tokens). A price list of a few hundred rows needs more than
that, so the reply is cut off or the model stops early, and most rows
produce no facts. Extraction reads such a table in parts:

- A markdown table with more than `extraction.facts.table_part_rows` rows
  (default 50), or more than `extraction.facts.table_part_chars` characters
  of rows (default 10000), is cut into table parts, each a run of rows. Text before the table
  goes with the first table part and text after it with the last.
- Every table part after the first starts with the document's opening text (what
  comes before its first table, up to 1,500 characters) and then the table's
  header row and separator, all copied from the document, so each call knows
  whose table it is and what the columns are. The metadata row says which part
  it is (`"part": "2 of 5"`). The system prompt is the same block for every call,
  so the prompt cache can serve it; on Haiku 5.5 each part read about 1,800
  system-prompt tokens from the cache.
- Each part is checked against the whole document's text, so a quote of a
  row or of the header passes the verbatim gate in any part.
- The facts of all parts are merged under the one document. A node that
  several parts name comes back once, by its id, with the evidence of every
  part; an edge is merged the same way by its endpoints and type.
- Each part has its own response-cache entry and its own corrective retry. A
  reply cut off at the output limit is counted per part
  (`facts_replies_truncated`).
- A table part whose rows yield no fact is a failure the reply doesn't
  announce: no truncation, no failed quote, just no facts. A part counts as
  empty when none of its facts quotes text that is in one of its own rows
  and nowhere else in the part. A name the opening text, the header or the
  text after the table also carries doesn't count as row evidence, and only
  facts that pass the quote check count. Each part is judged on its own
  facts, never on another part's, and on its final facts, after any
  corrective retry, so a part that retry fills is not reported empty. An empty part is
  read once more, with a note that its rows are data, as an ordinary sync
  call in either transport. If it is still empty, the run report counts it
  in `table_parts_empty`, the document's state entry lists it under
  `empty_parts`, and the pass logs the document and the part. It is not a
  failed quote, because a table nothing in the ontology covers (a rota, a
  lookup list) is empty for a good reason, and the document still counts
  as done. The retry costs at most one extra call per part. The retry follows `extraction.facts.retry_mode`: `off` turns it off
  too. The retry's reply has its own response-cache entry, next to each
  part's.
- The document is done only when every part's call succeeded. A part that
  fails fails the document (sync transport, where the parts that did answer
  stay in the response cache for the next pass) or sends the whole document
  back for another batch attempt (batch transport).

- The run report counts `docs_in_parts` and `document_parts`; the usage and
  cost cover every part, and `documents` still counts the document once.
  Each part's `llm_calls` row carries the document's id.

Both keys are read on every pass. A table split by ingest's chunk windows is
still found, because the split works on lines. A document whose one table
yields more than 5,000 claims is still refused by the ingest claim cap.

### Relationships stated by table rows

A table states facts row by row, but a row puts two names side by side
without a sentence between them, so the prompt's co-occurrence rule (two
names together state no relationship) made the model emit the entities of a
row and drop the relationship between them. A spec sheet with a
`| Product | Material |` table came back as product and material nodes with
no edge. The `extraction_facts_table_relationships` switch (off by default,
`extraction.facts.table_relationships_enabled`) adds one rule to the system
prompt, after the extraction rules and before the ontology:

- The model reads every table to its last row. Without the rule it skipped
  some tables entirely: in Test B, 9 of 1,300 spec sheets came back with
  the product and no material at all. Every cell naming an entity of an
  ontology entity type yields that node, in every row.
- When a row names an entity of a relationship type's source type and, in
  another cell, one of its target type, and the column headers fit that
  relationship, the row states it: the model emits the edge for every such
  row, and one edge per entity when a cell names several.
- The rule names no column and no type. It points at the ontology's own
  `relationship types:` list, where every type is rendered as
  `name: source -> target`, so it applies to whatever an instance's ontology
  relates: a deal and its client, an engagement and its people, a contract
  and its supplier.
- The quote is the row, verbatim, from its first cell's text through the
  last cell the edge needs, `|` separators as they appear (the leading `|` is
  trimmed before the quote check). Over 240 characters, the quote is the span
  from one endpoint's cell to the other's. The verbatim gate is unchanged.
- The relationship type is the one whose name and description say what the
  header says. A header naming a former, proposed, alternative, competing or
  compared value states a relationship only when the ontology has a type for
  exactly that; the model never falls back to the closest type.

The rule is part of the system prompt, so it applies with an admin prompt
override too, and switching it changes the prompt fingerprint: new and
changed documents get it, and documents already done are read again only by
a run an admin starts. The switch is read on every pass.

#### The revised table row rule

With the rule above on, Test B's two builds still lost 709 table facts. The
cached replies showed why: the ontology there has two relationship types
between a product and a material, one for the adopted material and one for
a material trialled and not adopted. A `| Product | Material |` header names
neither, and "never fall back to the closest type" left the model no
sanctioned choice. It emitted no edge on 108 and 121 sheets, every one of them
without trial wording, and typed every row as the not-adopted type on others.

The `extraction_facts_table_row_edges` switch (off by default,
`extraction.facts.table_row_edges_enabled`) replaces that rule with a revised
one, whether or not `extraction_facts_table_relationships` is on:

- A column header that names only the kind of entity its column holds fits
  every relationship type between those entity types.
- A relationship type that records something negative, ended, trialled,
  rejected, former, replaced, proposed, alternative, competing or compared is
  used for a row only when the row, its header or the document's own words
  about that row say exactly that.
- Setting those aside, when exactly one relationship type joins the row's
  entity types, the row states it. When two or more remain, such as a
  project's lead and a project's members, and the header does not choose,
  the model emits no edge, as before.

Off, the prompt and its fingerprint are byte-identical to before.

#### Short table replies asked again

A table part whose reply was not empty but covered 1 of its 50 rows was never
asked again, and a table too short to split had no check at all. The
`extraction_facts_table_reask` switch (off by default,
`extraction.facts.table_reask_enabled`)
widens the empty-part retry:

- A table can state a fact when its header names, by the ontology's own type
  and attribute names, the source and target entity types of a relationship
  type, or an entity type and one of its attributes. Other tables are never
  the reason for a re-ask.
- A row is tied when one kept fact names two of its cells, as the coverage
  manifest measures it, so an entity with its attribute value ties a row as
  an edge does.
- A part whose reply ties under half the rows of those tables (and at least
  two rows) is asked once more, with a note saying how many rows yielded
  facts. A document whose tables fit in one part is checked the same way: its
  first call is the same message with the same cache key, and nothing more
  is sent unless the check fires. A document long enough for the empty reply
  guard keeps that guard instead.
- At most `extraction.facts.table_reask_max_per_document` (default 2) parts
  of a document and `extraction.facts.table_reask_max_per_run` (default 200)
  parts of a pass are asked again, and every call counts toward the pass's
  own spend limits. The run report counts `table_parts_reasked` and
  `table_reasks_capped`.

The read-only coverage replay estimates the re-ask rate of a corpus before
the switch is turned on: `python -m scripts.eval.coverage_check replay
--table-reask` adds a `table_reask_dry_run` block to its summary.

### Attribute types and allowed values

The ontology block of the prompt used to list a type's attributes by name
only (`attrs: priority, channel, resolution`), so attributes that differ
only in their allowed values looked alike to the model. With the
`extraction_facts_attribute_detail` switch on (off by default,
`extraction.facts.attribute_detail_enabled`, read on every pass), each
attribute gets its own line with its type, its allowed values and its
description:

```
  - ticket: A support request
      attrs:
        - priority (string; one of: low | medium | high | urgent): Priority set by the support desk
        - channel (string; one of: email | phone | chat | portal)
```

- The type is the attribute's datatype, or the ontology's own type name when
  it has no datatype equivalent. The allowed values are the attribute's
  `enum`, or the list its `vocab: <name>` names under the ontology's
  `controlled_vocabularies` (the importer copies that list onto the
  attribute). The description is the attribute's own `description`, which
  the importer now keeps.
- A vocabulary shown at an attribute leaves the "conventions and rules"
  block, so its values are not sent twice; a vocabulary no attribute names
  stays there.
- A relationship type's attributes get the same lines under it. An
  attribute the ontology marks `list: true` reads `tags (list of string, as
  a JSON array)`, which asks the model for a JSON array.
- The builder's dry run uses the same per-attribute line.
- At ingest each attribute value outside its allowed values is kept and
  counted under `facts_off_vocabulary` in the run report, keyed
  `Type.attribute`; a JSON-array value is counted element by element.
  Matching ignores case and surrounding whitespace.

Switching it changes the prompt fingerprint. New and changed documents get
the new prompt; documents already done are read again only by a run an
admin starts. With the switch off the prompt and its fingerprint are the
same as before, byte for byte.

### Coverage manifest

Nothing used to record what a document said that extraction didn't keep. A
fact the model never emitted, or one the quote check dropped, left no trace:
`facts_quotes_dropped` counts refused quotes, but not which row or sentence
lost its fact, and a fact the model withdrew on its corrective retry was
counted nowhere. The `extraction_facts_coverage_manifest` switch (off by
default, `extraction.facts.coverage_manifest_enabled`, read for every
document) records a coverage manifest for each document a pass extracts.

The manifest is computed in `connectors/sharepoint/facts_coverage.py` from
three inputs: the text the model was sent (the document's chunks joined, cut
to what the pass sent), and the document's final kept nodes and edges. It is
computed once both transports have finished every retry and part, at the
point where the document is handed to ingest. It needs no model call and no
ontology, so it costs nothing and runs the same way on-prem.

- The text is cut into units: markdown table rows, table headers, headings
  and sentences. Each kept quote is located in the text, and a unit is
  *quoted* when a kept quote overlaps it.
- **`table_row`**: a table row no kept fact *ties*, meaning no edge, and no
  node with an attribute beyond its name, quotes the row and names two of
  its cells. A row quoted only by a node still counts.
- **`amount`**: a currency amount, a percentage, "x out of y" or a number
  with a unit that matches no kept attribute value.
- **`id`**: an id-like code (`P-0110`, `IR-2021-0186`) that is the slug or
  value of no kept claim.
- **`person`**: an initial or reversed name form ("C. Eriksen", "Kovac,
  Stefan") in no kept name or quote. Western name forms only.
- Per table it records rows, rows quoted, rows tied, column count and a
  layout fingerprint: a hash of the column count and the normalised header.
- For a document read in [table parts](#long-tables-in-parts) it also records
  each part's rows and rows tied. A part none of whose rows is tied is
  counted in `coverage_parts_untied`. Every part counted in
  `table_parts_empty` (no fact quotes its rows) is also untied. A part whose
  rows are quoted only by nodes is untied but not empty.

The manifest is stored in the Postgres-only `extraction_coverage` table,
keyed by connection, document, content hash and job. Storing a document's
manifest deletes its older ones in the same transaction, so the table holds
one row per connection and document, however often it is re-extracted. It
holds counts and,
for each flag, its kind and character offsets (the flagged span and its
unit) only, never copied text, so a restricted document's content can't
leak through it. The repository refuses a flag with any other field. A read
of one document's manifest goes through the same document access rule as
its files (`ReadScope.readable_files`): a caller who can't read the document
gets nothing. The row has an empty `second_pass` column for a later targeted
second pass over the flagged units.

The run report gains `coverage_docs`, `coverage_docs_flagged`,
`coverage_rows_untied`, `coverage_parts_untied`, `coverage_flags_by_kind`
and `coverage_failures`. They are `null` when the switch was off for the
whole pass. A manifest that can't be computed or stored is logged and
counted in `coverage_failures`; it never fails or holds up the document. The admin extraction
page shows documents flagged and rows untied beside the facts count.

On Test B (5,000 synthetic documents), the four kinds flag 1,768 units in
828 documents, about 1% of the text, and cover 97.8% of the missing facts
the cases need, at about 83% precision against an incomplete truth file.
On a real corpus, tables that merge cells, have no header or spill across
pages will tie rows less well. The manifest finds only what is missing,
never a wrong value.

### Coverage second pass

The coverage manifest says where a first pass left something unkept; the
`extraction_facts_coverage_second_pass` switch (off by default,
`extraction.facts.coverage_second_pass_enabled`) acts on it. After a
document's first pass, every retry and table part included, the manifest is
computed on its kept claims. When it flags table rows or amounts, the pass
makes one more model call for the document, with the same system prompt and
ontology. The call carries:

- the document's opening, up to 1,500 characters;
- for each flagged table row, the table's header row and the row itself;
- each sentence holding a flagged amount;
- the claims already kept for those lines (the claims quoting them, and the
  nodes their cells name), without their evidence, so the model reuses their
  ids and adds rather than repeats.

A document's units go in calls, in document order, and a document gets at
most 10 calls. A call takes units until their estimated output would pass
three quarters of the reply allowance (12,000 of 16,000 tokens, so about 31
table rows), and never more than 40. Each call carries the same system prompt and
opening, the header of each table its rows come from, and the claims kept for
its own units. Id and person-name flags are not sent.

Routing an amount: the unit's entity types are those of the kept nodes that
quote it or whose name it contains. When it has such types and none of them
can hold the amount, no call can store it. A type holds an amount through an
attribute whose name or description fits (a currency amount needs a price,
cost, budget, sales or value attribute; a percentage a share or rate; "x out
of y" a rating or score; any other number a count or measure), or through a
relationship whose description says it carries such an attribute, as
`supplies` carries a yearly cost. The amount is recorded as an **ontology-gap
candidate** for ontology review instead. An amount on a unit with no such
types is sent.

The reply passes the same quote check as the first pass: the deterministic
quote repair runs, and whatever is still not verbatim is dropped and counted.
There is no corrective retry. Kept facts merge with the document's by
identity, as table parts do, so a node repeated with a new attribute gains
it. The merged claims then go through the usual fold: off-ontology types are
dropped, citations are set and the facts are shipped to ingest. The stored
coverage manifest is computed on the merged claims, so it shows what is
still missing after the second pass.

The call is synchronous on both transports. On the sync transport it runs in
the worker that extracted the document; on the batch transport it runs as the
document's batch result is accepted. Second-pass replies are not cached.

**Spend.** The second pass runs only while
`extraction.facts.coverage_second_pass_max_usd` is above 0. It is the most
one pass may spend on second-pass calls, read at the start of every pass.
The cap holds on actual spend: before each call starts, the pass reserves the
most that call could cost, its input counted at one token a character (the
dense-table rate) plus the full output allowance, and once
the call returns the reservation is replaced by the cost its usage records. A
document whose reservation would take spend past the cap is skipped
(`skipped_cap`). The reported estimate prices output by unit kind, about 180
tokens a call plus 380 a table row and 90 per other unit, measured on Test B
where an answered price-list row ran about 380 tokens. Calls are recorded in `llm_calls`
as purpose `facts_second_pass`, priced through `src/llm_pricing.py`, and
count toward the daily spend cap (`extraction_facts_spend_cap`) like every
other extraction call.

**State.** Each document's second pass is recorded in its state entry and,
when the coverage manifest is on, in the manifest row's `second_pass`
column: status (`not_needed`, `done` when at least one call returned,
otherwise the first call's `skipped_cap`, `skipped_deadline` or `failed`),
calls planned and done, units sent as offsets, every unit not sent as offsets
with its reason (`call_limit`, `skipped_cap`, `skipped_deadline`, `failed`,
or `truncated` for a unit no fact quotes in a reply cut off at the output
allowance, whose complete lines are still gated and kept), cost, nodes and edges added, facts given new attributes, quotes
dropped, and the ontology-gap candidates as offsets plus the quoting node
types. No document text is stored. A failed call keeps
the first pass's facts, never fails the document and is counted in
`failed_calls`; with no usage returned it charges nothing to the cap. The run report gains a
`coverage_second_pass` block with the cap, spend, documents by status and
the same totals, including the units not sent and the failed calls; it is `null` when the switch
is off.

On Test B (5,000 synthetic documents) the 828 flagged documents become 671
calls over 1,345 units, two long price lists taking two calls each (the
largest call is estimated at 11,960 output tokens), and 387
amount flags become ontology-gap candidates, 385 of them store sales and
ratings the `store` type cannot hold. The free estimate is about $0.44 a run
synchronously on Haiku 5.5; two paid runs cost $0.21 each.
`python -m scripts.eval.coverage_check second-pass --dry-run` rebuilds those
requests from a pinned build and prints the estimate.

### Empty replies on long documents

The model sometimes answers a long, dense document with the `NODES` and
`EDGES` headings and nothing under them. Taken as a result, that reply marks
the document done with no facts, is cached for every later pass at the same
version, and, because ingest replaces a document's claims, deletes the facts
an earlier pass found on every copy of the document. The
extraction treats it as a failure instead:

- A reply whose facts name nothing beyond the document's own node, on a
  document of at least `extraction.facts.empty_reply_min_chars` characters
  sent (default 10000), is an empty reply. A cached empty reply counts too.
- The empty reply is not cached and the document is not shipped, so its
  existing claims stay.
- The document is read once more in sections cut at paragraph or line
  boundaries, never inside a line: up to `extraction.facts.table_part_rows`
  lines and `extraction.facts.table_part_chars` characters a section, so a
  long list of short lines is cut as small as a markdown table would be.
  Every section after the first starts with the document's opening text (up
  to 1,500 characters and a quarter of a section, stopping at the first
  table) and, when it continues a markdown table, the table's header row. The metadata row says which section it is. This works for any
  long document, tables or not, and uses the table parts' machinery: each
  section has its own cache entry, gate and corrective retry, and the facts
  are merged under the one document.
- Facts from the sections make the document done as usual. Still none: the
  ledger status is `empty_reply` (with `attempts`) and the existing claims
  stay. A later pass reads the document again only once its content, the
  model or the prompt changes, so a document that truly states nothing is not
  paid for on every pass. Its claims from before stay until then, even when
  they came from an older version of the document.
- The run report counts `empty_replies`, `empty_replies_rescued` and
  `empty_replies_still_empty`.

On the batch transport the sections are read with synchronous calls when the
initial batch result is collected, priced at the synchronous rate; with the
pass deadline already gone the document is left `empty_reply` for the next
pass. The coverage second pass does not run on a document still empty. A
document already read in table parts is not checked, because each of its
calls covers only a part.

The default threshold is one section's character budget, the default of
`extraction.facts.table_part_chars`. Below it a document fits one section by
size, though more than 50 lines still split it, and the guard leaves it alone:
a short document with no facts more likely states none. Above it a split costs
about one more read of the document. The number follows the rescue, not a
benchmark; dense text has come back empty from well under 20,000 characters.

### Parallel passes (TCRD-296 gap #67)


A facts pass used to take ONE advisory lock per CONNECTION — fine for
several small connections, but a live incident merged seven parallel
SharePoint connections into one and watched throughput fall from ~11,800
documents/hour (seven passes in parallel) to ~1,400/hour (one lock, one
pass): a 62k-document backlog went from a manageable few hours to a ~45-hour
crawl.

**A trigger now fans out into several PARTITIONS of one connection's own
pass**, instead of requiring several connections to get parallelism. Every
trigger surface — the source card's **Run a facts pass** / `POST
…/facts-extract` / `agnes admin sharepoint facts-extract`, the crawl's own
streamed enqueue (`extraction.facts.stream_every`), and a timed-out
generation's self-continuation — goes through the same fan-out
(`connectors.sharepoint.facts_extraction.enqueue_facts_extraction_passes`):

- **Count.** `min(extraction.facts.concurrency_passes` (default 4, `/admin/
  server-config` → Extraction → Facts, `agnes admin server-config`),
  `ceil(pending_documents / 2000))` — never more partitions than the
  backlog actually justifies, and never fewer than the config ceiling
  allows. A backlog small enough to resolve to 1 enqueues exactly today's
  single job, same idempotency key, same payload shape — nothing about a
  connection with a modest backlog changes.
- **Assignment.** Each partition owns a STABLE, disjoint slice of the
  connection's documents — `hash(corpus_file_id) % count` — so re-running
  the same `count` later reproduces the identical split, and every document
  is planned by exactly one partition, never zero or two.
- **Jobs and locks.** Each partition is its OWN `sharepoint-facts-extraction`
  job (payload gains `{"partition": {"index", "count"}}`, idempotency key
  `sharepoint-facts-extraction:{connection_id}:{index}/{count}`) — its own
  worker-lane slot, its own non-blocking lock, so distinct partitions of the
  SAME connection never contend with each other, and two identical
  fan-outs still dedupe cleanly (a second trigger with the same backlog is
  a no-op, same as before). A partitioned run also forces the sync
  transport regardless of `extraction.facts.transport` — the Batches API's
  resume scan is not yet partition-safe.
- **Ledger.** The shared per-document state
  (`sharepoint_connection_state`, `kind='facts'`) is written with a
  per-document Postgres `jsonb` MERGE
  (`connectors.sharepoint.state_store.merge_docs`) instead of a
  whole-payload overwrite, so two partitions persisting DIFFERENT documents
  at the same time never clobber each other's progress — the bug a naive
  "just enqueue several jobs" fix would have reproduced.
- **Once-per-connection bookkeeping.** The end-of-pass orphan sweep
  (#2220) and the decision whether to plan the NEXT generation
  (self-continuation, above) both run exactly once PER CONNECTION — on
  whichever partition happens to finish last, mirroring the automatic
  parallel crawl's "the last child finalizes the parent" rule — never once
  per partition.
- **`facts reset --no-claims` refuses while ANY partition is running**, not
  just a single whole-connection lock — the same `409
  facts_extraction_running` an operator already sees today, now covering
  every partition.

**Where it surfaces.** The source card's facts line, the `/admin/
extraction` fleet table, and `agnes admin sharepoint runs` all gain an
additive throughput line once more than one partition is involved — "3/4
passes running, 1,400 docs/h, ETA ~40m" — computed from documents ingested
in the trailing 10 minutes (`graph_ingest_runs`) for the connection's own
collections. A connection whose backlog never needs more than one partition
shows nothing extra.

### Scan OCR daily spend cap (TEAG-3005)

`extraction.scan_ocr.daily_spend_cap_usd` caps what scan OCR may spend in one UTC
day. The figure is the sum of `llm_calls` for workload `ocr`, purposes `scan_ocr`
and `scan_ocr_retry` (the page transcriptions and the triage call), read at most
every 5 seconds, and on every document once today's spend passes 80% of the cap. An empty value means 25 US dollars; `0` means no scan OCR; a value
that is not a number of 0 or more stops scan OCR until it is fixed, and so does a
ledger that cannot be read, so a failure never turns into unlimited spend. The
check is made before each document, so documents already in flight finish and the
overshoot is bounded by the crawl's parallel documents.

At the cap the run pauses the way a permanent provider refusal does: no render and
no call for the rest of the run, every skipped document lands in the ordinary
`convert_empty` backlog, never `convert_failed`, and `extraction/retry-empty`
replays it. The pause is reported as `daily_spend_cap` (or
`daily_spend_cap_unreadable`) in the run's `scan_ocr` block. It does not record a
fleet-level `provider_limit` condition: that condition also holds back fact
extraction, which the OCR cap must not do. An
interactive upload that hits the cap fails with the cap message, since an upload
has no backlog to replay from. The cap needs the Postgres app-state backend. On DuckDB
scan OCR is not capped while the setting is empty, and stops with
`daily_spend_cap_unreadable` once an amount is set, since a cap that cannot be
enforced must not read as one.

### Provider limits (TCRD-296 synthesis F.25)

A live incident hit two shapes of "the provider will refuse EVERY call, not
just this one": an Anthropic workspace exhausting its on-demand usage limit
(a 400 whose message names a reset date), and a Vertex Claude quota bucket
with NO allocation at all for a region×model pair (a 429 that retrying the
SAME region reproduces identically). Before this classification existed,
both looked identical to any other model-call failure and FAILED THE JOB,
while the crawl's `extraction.facts.stream_every` trigger kept enqueueing a
fresh pass every threshold — 161 failed job rows overnight in the incident
this closes, with no single place saying "facts are paused because the
provider refuses."

**Classification.** `connectors.sharepoint.facts_extraction.
classify_provider_limit_error` recognizes a closed set of three reasons —
`workspace_limit`, `quota_exceeded`, `billing_disabled` — by message content
(neither provider exposes a distinct exception type or status code for
"the account is out of usage" versus "this one request was malformed").
This is deliberately DISTINCT from an ordinary transient 429/5xx, which the
existing AIMD/backoff retry already absorbs: a non-retryable-shaped error
(the Anthropic 400 case) classifies immediately, before any retry is
attempted; a retryable-shaped 429 (the Vertex quota case) is classified only
once every retry attempt has failed identically — telling a structural
zero-allocation bucket apart from an ordinary saturated-but-recoverable rate
limit.

**A hit ends the pass CLEANLY, not with a failed job.** The pass reports
`interrupted: true, interrupted_reason: "provider_limit"` and completes
normally — same posture as a `timeout` interruption — rather than raising
and failing the job. It also persists a fleet-level condition
(`extraction_conditions_repo()`, Postgres-only — see `docs/migrations.md`):
`{reason, provider, model, region, message, first_seen, last_seen,
retry_after_s}`. Fleet-level, not per-connection: the underlying refusal is
account/workspace/region-scoped, never tied to one SharePoint connection.

**The crawl's own streamed trigger backs off while a condition is active.**
`extraction.facts.stream_every`'s enqueue
(`crawler._enqueue_streamed_facts_pass`) checks
`streamed_pass_suppressed_by_provider_limit()` before enqueueing and skips
while a condition is still within its cooldown — the provider's own
`Retry-After` when given, else a 30-minute default. The self-continuation
chain (`maybe_continue_pass`, above) needs no separate check: it only ever
continues on `interrupted_reason == "timeout"`, and a provider-limit stop
always reports `"provider_limit"` instead, so it simply resets and stops on
its own. **The manual trigger (`POST …/facts-extract`,
`agnes admin sharepoint facts-extract`) is deliberately NEVER suppressed** —
an operator who just fixed the underlying limit should not have to wait out
the cooldown to prove it, and a pass for that provider completing WITHOUT
hitting a refusal is exactly what clears the condition for everyone else.

**Where it surfaces.** `GET /api/admin/sharepoint/extraction/runs` (the
fleet endpoint) gains a top-level `conditions[]` array — the `/admin/
extraction` fleet page renders it as a banner ("Facts extraction paused:
`<provider>` `<model>` in `<region>` — `<message>`; retrying after
`<time>`"), and `agnes admin sharepoint runs` prints the same line in the
terminal. Each connection's own `GET …/extraction/status` gains
`provider_limit` (the active condition, if any, matching THAT connection's
resolved facts provider) — the source card's facts line renders it as
"paused: provider limit" in place of the ordinary "N pending · continuing/
not running" wording. Every one of these surfaces lists only a condition
that still suppresses work — uncleared AND within its cooldown, the same
test the streamed trigger applies. An uncleared row past its cooldown
pauses nothing, so it is not shown; it stays in the table as a record until
a clean pass for its provider clears it. A condition written by scan OCR (below) carries an
`ocr_`-prefixed `reason` (`ocr_workspace_limit`, `ocr_http_400`, …) — the
only thing distinguishing it from a facts-authored row in that shared,
kindless table — and every rendering surface reads that prefix to say "OCR
extraction paused" instead of "Facts extraction paused".

**Which provider each stage uses.** Scan OCR and the built-in LLM name
detector (`extraction.anonymization.detector: "llm"`) resolve their
provider through the SAME ladder facts extraction does, not independently:
an explicit per-stage setting (`extraction.scan_ocr.provider` /
`extraction.anonymization.provider`, both `inherit` by default) wins first;
otherwise `extraction.facts.provider`; otherwise this instance's own
`ai.provider`; and only once none of those resolve to Vertex does a static
`ANTHROPIC_API_KEY`/`LLM_API_KEY` apply. This closes TCRD-296 gap #68: an
instance that had migrated chat and facts extraction to Vertex but still
had a stale `ANTHROPIC_API_KEY` in the environment (an exhausted workspace)
found scan OCR alone still building an Anthropic client against it — every
scanned page failing `BadRequestError` for the whole crawl. One line is
logged per run naming the resolved provider/model/region the first time
scan OCR builds a client.

**Scan OCR joins the provider-limit mechanism too**, with one difference
from the facts pass: scan OCR has no per-document failure mode a 400/401/403
could legitimately mean (a page image is never "too long" the way a prompt
can be), so ANY 400/401/403 — not only one `classify_provider_limit_error`
recognizes by message — counts as permanent, immediately, with no retry.
After the FIRST such refusal in a run, scan OCR pauses itself: no further
page render, no further provider call, for the rest of the run. Documents
reached after the pause — and the very document that discovered it — return
empty exactly as they would with `extraction.scan_ocr.enabled: false`, so
they land in the ordinary `convert_empty` backlog (never `convert_failed`)
and `POST …/extraction/retry-empty` replays them once an operator fixes the
provider. The run report's `scan_ocr` block gains `disabled_reason`/
`provider_error` alongside its triage counters, and the SAME fleet-level
condition mechanism above is written (`ocr_`-prefixed reason) so the pause
is visible fleet-wide, not just in that one crawl's own report. The first
scan-OCR call a provider answers in a run that has not paused itself clears
the `ocr_`-prefixed conditions for that provider, so an OCR condition does
not wait for a facts pass that may never run on an instance whose facts
stage is idle. A 429
`classify_provider_limit_error` recognizes as `quota_exceeded` still gets
its full retry ladder first — same as the facts pass — since a 429 is
retryable-SHAPED and might be a transient spike rather than a zero-
allocation bucket.

**Region×model matrix validation** (live finding (b) — Vertex quotas are
per REGION and per MODEL: a project running Sonnet outside `global` answers
429 on every call, even a 5-token one, because it has no regional bucket at
all; Haiku's region buckets can also saturate at peak, a genuine capacity
limit rather than a missing bucket). `VERTEX_REGION_MODEL_MATRIX` in
`connectors/sharepoint/facts_extraction.py` documents the known-good
pairings (`haiku: global, us-east5, europe-west1`; `sonnet: global`); both
`POST /api/admin/server-config` (the `extraction.facts.vertex_region`
instance-level setting) and `PATCH …/extraction/facts-config` (a per-
connection override) refuse an undocumented region×model pairing with a
`422` naming the mismatch, instead of letting every pass discover it live.
A model tier the matrix does not name (`opus`, or a future tier) is treated
as unconstrained — a known-bad-combination guardrail, not a closed
allowlist.

Each document's request is kept under a token budget
(`extraction.facts.max_prompt_tokens`, default 150 000, hard-ceilinged at
190 000 regardless of what is configured) on top of the flat character
pre-cap (`extraction.facts.max_doc_chars`, default 120 000): a dense
document (a converted spreadsheet, CSV, or EDI-shaped export) is truncated
further and counted in `docs_truncated`; a binary/decode-garbage document
(a failed conversion) is skipped outright and counted in
`docs_skipped_garbled_text`; a dense document too large even at the token
budget is skipped rather than shipping a meaningless head, counted in
`docs_skipped_too_large_tabular`. A model call that fails PERMANENTLY for
one document's own request (most commonly a 400 "prompt is too long") is
counted in `facts_failed`/`facts_failed_reasons` and the pass continues
with the next document — it never aborts the whole run.

**What a facts-ledger `"done"` entry means, and what it does not (TCRD-296
gap #62).** Each document's per-connection facts state (`docs_state`,
keyed by `corpus_files.id`) is written `status: "done"` once the pass
extracted its facts — never once its evidence actually landed in the fact
graph, which happens in a LATER step (the batch's ingest call, possibly
several documents later). A `"done"` entry is what `is_up_to_date` treats
as current forever, so a document whose batch was refused, or whose
citation the ingest gate rejected/deferred, previously stayed `"done"`
with zero claims — invisible to every later pass, since nothing revisits
an already-`"done"` entry. Two things now keep this honest:

- **Cache citation.** The response cache (lever B above) keys on the
  CONVERTED markdown's content hash, while the model cites `doc_id` (the
  SOURCE document's identity) in its evidence. Two documents that convert
  to byte-identical markdown but differ in their source bytes share a
  cache row, and a naive replay would still cite the FIRST document. Every
  evidence entry is now rewritten to the document actually being
  processed right after the reply is parsed — the run report's
  `facts_evidence_doc_id_rewritten` counts how often this fired, whether
  the mis-citation came from a cache hit or the model itself.
- **Ledger correction.** The pass now reconciles each document's ledger
  entry against what its batch's ingest call actually reported: a refused
  batch downgrades its documents' entries to a bounded-retry status
  (`ingest_refused`) rather than leaving them `"done"`; a document whose
  own evidence contributed zero claims despite extracting facts is marked
  `no_claims` the same way; either status is retried automatically by the
  next pass (cache-served, so the retry costs no extra model call), up to
  a small bounded number of attempts before giving up with a terminal
  `"failed"` entry. A TCRD-241 duplicate copy — a byte-identical file whose
  claims all land on a SIBLING `corpus_files` row (the loader's
  deterministic winner-pick) — is the one legitimate zero-claims case: it
  stays `"done"`, with a `claims_on_file_id` marker pointing at the winner,
  so a coverage report can tell "duplicate" from "genuinely missing".

**The orphan sweep runs once per pass, not once per batch (TCRD-296
C.12).** A pass ships its extracted facts in several batches, and each
batch's ingest call ends by sweeping subjects (facts/edges) left with zero
claims — normal hygiene after a replace-mode re-extraction drops a stale
claim. With several passes running in parallel (e.g. a whole-site crawl
split into per-scope connections), sweeping after every BATCH let one
pass's sweep catch a SIBLING pass's just-created, not-yet-evidenced
subject before that pass's own later batch attached its claim — a live
30-minute window saw 75,447 subjects deleted against 10,784 created, ~13%
of documents failing to ingest on a foreign-key violation. A pass's
batches now all skip their own sweep and the pass runs it itself exactly
ONCE at the end, under the same 15-minute grace period (a subject younger
than that is never swept, however orphaned it looks) and the same
serializing advisory lock (at most one pass's sweep touches the database
at a time; a pass that cannot acquire it skips its own sweep for a sibling
pass's to cover) the per-batch sweep already used. The run report's
`orphans_swept` (and `orphans_sweep_skipped`, true when a concurrent
pass held the lock) shows the count; the fleet view at `/admin/extraction`
notes it next to a finished pass's facts count when non-zero.

**Recovering the historical backlog.** The two fixes above only prevent
this from happening on a FRESH pass. A document whose ledger entry an
OLDER, pre-fix pass already wrote `"done"` with zero claims needs a
one-time reset: `POST /api/admin/sharepoint/connections/{id}
/facts/reset-no-claims` (`agnes admin sharepoint facts reset --no-claims
<connection_id> [--dry-run]`) checks every such candidate against the real
fact graph and either leaves it alone (already has a claim), backfills
`claims_on_file_id` (a duplicate copy whose sibling carries the claim), or
removes the ledger entry so the next pass re-extracts it (genuinely
missing). `--dry-run` computes and reports the same counts without writing
anything. Refuses with `409 facts_extraction_running` while a
facts-extraction pass — chained or standalone — holds the connection's
facts-pass lock, since that pass upserts the whole ledger payload on its
own schedule.

**Concurrent batches share exact-key Entities.** Creating a previously
unknown natural-key alias takes a transaction-scoped lock and repeats the
lookup after acquiring it. Concurrent batches therefore reuse the Node
created for that key; an existing alias needs no creation lock. Each
`ingest_batch` Relationship transaction resolves its two endpoints in sorted
identifier order, then restores the original direction, so reciprocal
Relationships between new endpoints do not acquire those locks in reverse
order. This does not merge existing duplicates or match spelling variants.
The ordering guarantee covers this ingestion path, not every multi-alias
writer in the graph.

**Starting fact extraction from a date.** Fact extraction reads every
pending document of a connection, oldest first: a document never extracted
counts as pending as well as one that changed. So turning extraction on for
a connection with a large indexed backlog reads that backlog before it
reaches new documents. With the `facts_extract_since` switch on, `agnes
admin sharepoint facts-config <connection_id> --extract-since 2026-11-10`
keeps documents last changed in SharePoint before that date out of every
pass, the crawl's chained pass, a streamed pass and a manual one alike.
They are counted as `docs_skipped_before_since` in the pass report, are not
counted as pending, and get no entry in the facts ledger. A document with
no known change date is held back too. A trial run on named documents
still reads them. `--clear-extract-since` removes the date, and the held-back
documents are pending again on the next pass.

**Keeping folders out of the fact graph.** Some folders hold documents
that are not the organization's own, such as a diligence data room, whose
customer lists and contracts would otherwise turn into clients, people and
tools. With the `facts_exclude_paths` switch on, `agnes admin sharepoint
facts-config <connection_id> --exclude-path '*/data room/*'` (repeatable;
the list replaces the stored one, `--clear-exclude-paths` removes it) keeps
every matching document out of fact extraction; the documents stay
searchable as text. Patterns are globs matched case-insensitively against
the whole stored path: `*` is any run of characters, `/` included, and `?`
one character. On a collection marked anonymize that is the anonymized path.
Excluded documents are counted as `docs_skipped_excluded` in the pass report
and marked `skipped-excluded` in the facts ledger, so they stop counting as
pending; removing the pattern brings them back on the next pass. A new exclusion does not remove
what those documents already contributed: `agnes admin sharepoint
facts-prune-excluded <connection_id> --dry-run` counts it, and the same
command without `--dry-run` deletes those claims in batches, then removes
the nodes and edges left without evidence. It can be stopped and run again,
and the dry run's counts are what the real run deletes. The command waits up
to 600 seconds for each request, and a smaller `--batch` makes each request
shorter. A request that timed out may still be running on the server, so before
running the command again, repeat the dry run until its `claims` count stops
falling. A run overlapping a request still in progress is untested.

Every pass walks each collection its connection routes into, so with two
connections on one collection a file excluded by only one of them is still
extracted by the other. A prune therefore removes a file's evidence from a
shared collection only when every connection routing into it excludes the
file: at least one pattern from each must match. A collection where another
connection has no exclude paths can match nothing, and the response counts it
as `shared_collections_skipped`, which is what a dry run reporting zero files
usually means. Set the patterns on each connection first. The command refuses
while a facts pass or a submitted batch is in progress for any connection
feeding a collection it would prune.

A prune does not always clear every claim from excluded files. Byte-identical
copies in one collection share a document id, and their claims all sit on one
copy: indexed first, then the lowest file id. When that copy is excluded and
another copy is not, and that copy is indexed or already extracted, its claims are the kept copy's only evidence. Deleting them
would lose that evidence for good: the kept copy's ledger entry stays `done`,
later passes skip it, and `reset-no-claims` does not pick it up. So the prune
leaves such a file in place on purpose and reports it as `files_kept_for_copy`
and `claims_kept_for_copy`, in a dry run and on the final call. Both read the
facts ledger. The real run imports a connection's legacy ledger file into
Postgres first; a dry run reads that file without importing it, so it writes
nothing and the two count the same. These facts can
keep citing the excluded path, and a re-extraction of the kept copy after a model
or prompt change lands on the excluded file again. Once every copy is excluded,
or the kept copy is gone or was never extracted and is not indexed, the next
prune removes the claims, because such a copy will be extracted on its own once
it is indexed.

**Rehearsing a prune.** `scripts/ops/facts_prune_rehearsal.py` runs the same
selection, delete and sweep code against a scratch database restored from a
dump, without the app or connection config, and prints wall time and counts:

```bash
python3 scripts/ops/facts_prune_rehearsal.py --dsn "$SCRATCH_DSN" --corpus-id <collection> \
  --exclude-path '*/data room/*' [--apply] [--batch 2000] [--sweep-limit 20000] [--json report.json]
```

Without `--apply` it only counts, in a read-only transaction. It refuses a
database named `agnes`, the production default. It takes one pattern list, so
it matches a prune exactly when every connection on the collection holds those
patterns; with differing lists, it counts more than the real prune would.

Its counts include `files_kept_for_copy` and `claims_kept_for_copy`. It refuses
when `corpus_file_sources` has no rows, because the selection depends on it.
Restore `sharepoint_connection_state` too: without the facts ledger in it, a copy
that is being re-indexed does not count as kept, and the rehearsal counts more
claims to delete than the real prune.

Restore the whole schema first, then the data of the tables below. A plain
`pg_dump -t` leaves out the trigger functions, so the `claims` triggers would
not restore and the delete would look faster than it is:

```bash
pg_dump --schema-only --no-owner --no-privileges "$SOURCE_DSN" | psql "$SCRATCH_DSN"
pg_dump --data-only --disable-triggers \
  -t corpus_files -t corpus_file_sources -t sharepoint_connection_state -t sp_file_bindings -t claims -t nodes -t edges \
  -t node_aliases -t node_alias_sources -t node_alias_file_sources \
  -t node_collection_membership -t edge_collection_membership \
  -t node_collection_type_counts -t graph_collection_stats \
  -t node_collection_acl_membership \
  "$SOURCE_DSN" | psql "$SCRATCH_DSN"
```

A prune writes eleven of these and reads `corpus_files`, `corpus_file_sources`
and `sp_file_bindings`. `--disable-triggers` needs a
superuser on the scratch database. Without it the restore fails: the `claims`
trigger cannot find its helper functions under `pg_dump`'s empty search path, and
`sp_file_bindings` references `sp_drives` and `sp_acl_sets`, which are not dumped.
`source_connections` stays empty, because the script takes its patterns as
arguments.

The nightly `agnes-postgres.dump` from `agnes-db-backup.sh` works too: it is a
custom-format dump of the whole database, so the same list applies at restore
time, with no change to the running instance. It needs disk for the whole dump,
not just these tables:

```bash
pg_restore --schema-only --no-owner --no-privileges -d "$SCRATCH_DSN" agnes-postgres.dump
pg_restore --data-only --disable-triggers -t corpus_files -t corpus_file_sources [...] \
  -d "$SCRATCH_DSN" agnes-postgres.dump
```

Dump every table whole. The orphan sweep covers the entire graph, so a partial
`claims` would make it delete nodes and edges that still have evidence.

**Dated claims.** Every claim a pass writes carries a `document_date`, which
the graph's "latest date wins" attribute rule and the newest-first evidence
order read. It comes from the document's path first: the filename, then each
folder up from it, is searched for a full date (`2026-05-14`, `20260514`,
`2026_05_14`) or a year and month (`202605_Project …`, `2026-05`, read as the
first of that month); an impossible date is ignored. When no path segment
carries one, the date is the day SharePoint last modified the file
(`lastModifiedDateTime`), which every crawl records per file in
`corpus_file_sources.source_modified_at`, including on files whose content
has not changed. Files ingested before that column existed get their modified
time on the next crawl that lists them; `agnes admin sharepoint extract
<connection_id> --resync` lists every file again without downloading any.
Claims written before this change keep no date until their documents are
extracted again.

**Only the ontology's types reach the graph.** Before a document's facts
are sent to ingest, every node whose type is not one of the ontology's
entity types, every edge whose type is not one of its relationship types,
and every edge whose endpoint id starts with a type the ontology does not
have (`for_client:acme`, which ingest would otherwise create as a node of
type `for_client`) is dropped and counted as `facts_dropped_off_ontology`
in the pass report. The extraction prompt already asks for this; the check
makes it hold when the model ignores it.

A node whose id prefix
spells its own type with other separators or case
(`product-category:rain-shell` on a `product_category` node) is kept: its
id is rewritten to `product_category:rain-shell` before the check, the
reply's edges to the old id follow it, and the pass report counts the
rewritten ids as `facts_ids_canonicalised`. A node whose type is not an
ontology type, or whose prefix is a different word, is still dropped.

## Parent folder suggestion

One scope per subfolder never reaches a subfolder created later; a scope on
the parent folder does, since a folder scope crawls its whole subtree and
the remainder shard picks up anything created after planning. With the
`sharepoint_parent_scope_proposal` rollout switch on, Agnes suggests the
parent when three or more, and at least half, of its subfolders are scopes
and neither the parent nor any folder above it is a scope:

- The connect flow's Scope step adds a note per such parent, from the
  folders the tree has loaded, with **Use … instead** (confirms the
  parent, anonymized when any of the subfolder scopes was, then removes the
  subfolder scopes) and **Not now**.
- `POST …/scopes/bulk` returns `parent_scope_proposals` for the parents of
  the paths it created or skipped, and `agnes admin sharepoint scope
  bulk-add` prints each as a suggestion line.

Nothing is confirmed automatically. Nested scopes are not deduplicated by
the shard planner, so a parent added next to its subfolder scopes crawls
those subfolders twice until the subfolder scopes are removed; the connect
flow's swap removes them, and the CLI suggestion says to.

## Verifying completeness

"Did we really get everything?" is a live Graph Search count compared
against the corpus, not a guess: **Completeness** in the source card's
extraction drawer (or `/admin/extraction`'s own per-row button) shows, per
confirmed scope — and, for a connection with exactly ONE whole-drive scope,
per top-level folder under it — `expected` (Graph Search's own document
count, narrowed to convertible formats and to the crawl's own
`min_modified` cutoff), `indexed`/`rejected` (from the corpus), and the
crawl's own recorded reasons for anything missing: `failed`, `empty`,
`skipped_unsupported`, `oversize`. `gap = expected - indexed - failed -
empty - skipped_unsupported - oversize`, and each row's `status` is:

- **complete** — indexed already covers expected, nothing to explain.
- **accounted** — some documents are missing from the index, but every one
  of them has a recorded reason (failed, converted empty, an unsupported
  type, or over the size cap).
- **missing** — an unexplained gap remains after every known reason is
  applied. This is the row worth investigating first.
- **unknown** — `expected` itself could not be resolved (a scope that spans
  a whole SharePoint SITE across several drives has no single count to
  compare against) — never rendered as 0, which would read as "everything
  is missing" when the truth is "unmeasured".

Rows are sortable by `gap` (click the column header, or in the CLI they are
sorted descending by default) so the worst-looking scope/folder is always
the first thing an admin sees. The check fans out one Graph Search call per
scope/folder, so its answer is cached for 10 minutes — a **Recount** button
(`?refresh=true`) bypasses the cache for a fresh read. Running it while a
crawl is active still answers, just labeled `provisional: true` — a
snapshot mid-crawl, not a settled number. `agnes admin sharepoint
completeness <connection_id> [--min-modified YYYY-MM-DD] [--refresh]
[--json]` is the same check from a terminal.

**Uncovered folders.** The crawler, the delta walk and webhooks only
see items inside a confirmed scope. A connection confirmed as many folder
scopes under one parent (one scope per customer folder, say) never crawls a
folder created next to them later. The report lists such folders as
`uncovered_folders`: for each parent that holds two or more folder scopes and
is not inside a scope itself, every child folder that is not a scope. Add the
ones you want as scopes; exclude paths do not help, because they only apply
to fact extraction, not to the crawl.

Answers on both app-state backends (crawl state, `corpus_files` and the job
queue are all backend-agnostic — unlike run history above, this does NOT
need Postgres). See `connectors/sharepoint/completeness.py`'s module
docstring for the exact attribution rules behind each reason count on a
multi-scope connection.

**Search region.** An app-only Graph Search call must name the tenant's
own data location (`region`: `NAM`, `EUR`, `APC`, `GBR`, …) — any other
value is a 400. Nothing on the connection records it: the first count for
a tenant tries `NAM`, and a 400 that names the valid region
(`Only valid regions are EUR.`) is retried once with it; the learned
region is then cached per tenant for the life of the process, and a
tenant's concurrent first counts wait on one of them learning it rather
than each spending a rejected request. When a multi-geo tenant's
rejection lists several regions, every one is searched and the counts
summed: a site lives in exactly one region and the query is scoped to
its path, so the other regions answer 0. Known limit: a multi-geo tenant
whose regions include `NAM` has `NAM` accepted outright, so its other
regions are never named and a site outside `NAM` still counts 0. The same
count feeds the site-split planner's folder balancing, so both
`expected` here and a split plan's per-folder sizes are right for a
tenant outside North America. Before this, the region was pinned to
`NAM`, and since a failed count reads as `0` rather than raising, every
other tenant silently got `expected: 0` and a split plan balanced on
nothing. A tenant still logging `sharepoint search document-count
failed: HTTP 400` after that retry has a rejection that names no region,
which the log line quotes in full.

**Known gap:** `expected`'s `min_modified` narrowing uses the connection's
own resolved cutoff (or the `--min-modified`/`?min_modified=` override)
uniformly across every scope's row — it does not yet read a scope's OWN
filter (TCRD-296 gap #80) the way an actual triggered crawl does. A scope
with its own, DIFFERENT cutoff can show an `expected` count that does not
match what that scope's next crawl will actually attempt; the crawl itself
still applies the correct, scope-resolved filter regardless of what this
report estimated.

## Watching several connections at once

Running crawl + facts over more than one connection (several tenants, or
several scopes split into separate connections) is one screen:
`/admin/extraction` (the **All connections** button in any SharePoint
source card's Run row on `/admin/data-sources`) — one row per connection with its phase, files
done/seen, a derived files/min, the facts pass's own done/pending counts,
token spend and estimated cost, and how old its last checkpoint is. A run
still marked `running` whose checkpoint has gone stale past
`extraction.stall_after_s` (default 900s/15min, admin-editable in
`/admin/server-config` → Extraction → Stall threshold) is reported as
`outcome: "stalled"` — the SAME word and the SAME threshold the fleet row's
"Stuck?" badge uses, so the two can never disagree. Defaults to connections
with a run active right now (`?active=1`); `?all=1` broadens to every
connection, idle ones included. `agnes admin sharepoint runs [--all]
[--json] [--watch]` is the same view from a terminal — `--watch` refreshes
every 10s, for an operator watching an overnight run over SSH with no
browser open. Both read `GET /api/admin/sharepoint/extraction/runs`,
PG-only like the rest of run observability (see the troubleshooting row
below). A small strip above the table — printed as a `Jobs — …` line from
the CLI — shows queued-vs-running counts per worker lane
(`corpus-extraction`, `sharepoint-facts-extraction`), independent of the
`active`/`all` scope: a lane with jobs queued and NONE running is flagged
(every worker slot busy elsewhere, or none configured for it) — the one
signal a connection stuck at "queued" forever has no `extraction_runs` row
to show any other way. Each row also carries its own "Retry failed (N)"/
"Retry empty (N)"/"Re-run" buttons, unchanged by the source card's own
restructure into panels — the fleet table is a different page.

### Cancelling a run Stop can't reach

A crawl loop that is genuinely stuck (not merely slow) never notices the
cooperative Stop button either — nothing yields, so the flag it sets is
never polled. For exactly that case, both the fleet table (every
`running`/`stalled` row) and the SharePoint source card's Run row (once it
reads `stalled`) offer a **Cancel run** button behind a confirm dialog —
`agnes admin sharepoint runs cancel <run_id>` does the same from a
terminal. Unlike Stop, cancel does not wait on the crawl: it force-finalizes
the owning job (`status: failed`, `error: cancelled_by_admin`, its lease
released — this is also what stops the worker's own lease-renewal loop) and
closes the run row `interrupted` immediately — for a sharded run, together
with every queued or running shard job and child run of that run, so a shard
stuck in one file cannot keep blocking the next crawl — while still setting the same
cooperative flag Stop does in case the loop is merely slow and can still
exit cleanly on its own. Whatever the run had ingested up to its last
checkpoint is kept and counted resumable, exactly like a normal stop.

## Troubleshooting quick table

| Symptom | Meaning | Fix |
|---|---|---|
| `409 feature_disabled` on admin routes | connector off | step 1 |
| `409 extraction_dependencies_missing` | converter backends missing (bare install) | `pip install 'agnes[extraction]'` |
| run ends `interrupted / timeout` | hit its time ceiling | fine — rerun resumes; raise `timeout_s` |
| run ends `interrupted / throttled` | tenant 429 budget exhausted | rerun later; lower concurrency |
| run ends `failed` with `CrawlInvariantViolated: Graph returned a file with neither cTag nor eTag` | Microsoft Graph sent a file without a change tag; the crawler cannot track its later delete, so it stops instead of indexing it untracked. Every later run of that connection (or shard) fails the same way until the item changes | report it with the run's error text (it names the item id and its keys, never the content); nothing in the instance config switches the check off |
| documents in `anonymize_failed` | fail-closed drop | check key status + detector availability; preview the file (step 3) |
| run history says "needs a Postgres backend" | `extraction_runs` is PG-only | run state needs Postgres app-state; config/preview still work |
| a facts pass fails with "prompt is too long" | one document's request exceeded the model's context window | fixed automatically going forward (token-safe bound + per-document failure); a still-oversized/garbled document is skipped and counted, never retried |
| run shows `outcome: "stalled"` and Stop doesn't help | crawl loop stuck, never polling the stop flag | **Cancel run** on the fleet table / source card (or `agnes admin sharepoint runs cancel <run_id>`) force-closes it |
| a renamed/moved file's path went stale in Collections | fixed — a rename/move with unchanged content (same cTag/eTag) now updates the stored path in place, counted `renamed` in the run report, no re-download | nothing to do; visible from the next crawl onward |
| `.xlsx`/`.pptx`/`.docx` still lands in `convert_failed` after the rescue chain | every rung failed (message names each rung's own last error) | check `soffice` is on `PATH` (bare-metal); a genuinely corrupt source file has nowhere left to go |
