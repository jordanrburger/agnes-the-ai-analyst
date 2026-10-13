# SharePoint document-level access, slice 5: freshness — build plan

Issue #4181 (SharePoint document-level access, slice 5: freshness), parent #3787, Linear TEAG-90. Programme plan:
`docs/superpowers/plans/2026-10-11-sharepoint-document-level-access.md` → *Slice 5*, §2, §2a, §3 (O2). Design v7
§3.3, §5; §0.1 decisions are binding. Stacked on slice 2 (#4178, PR #4228, branch `4178-sp-acl-slice-2`), which
stands on slice 1 (#4177, PR #4216). Merges, never rebases. Line numbers are from `2e165986c6`. Reviewed by a structural review and a Gemini adversarial review;
accepted findings are folded in, rejected ones are listed at the end with the reason.

**Goal.** For every drive whose first permission walk has completed, a permission change in SharePoint reaches
`sp_file_bindings` / `sp_acl_sets` within minutes, a content change reaches the corpus within minutes, and the
freshness columns that slice 3's predicate reads (`delta_status`, `delta_synced_at`, `fetched_at`) are renewed only
when the data really is current. Reads are not touched: `collection` mode stays exactly today's rule.

**Alembic revision:** `0295_sharepoint_freshness`, `down_revision = "0287_sharepoint_walk_staging"` (assigned by
sp-acl-impl-lead). Slice 3 takes `0281` on the same parent; whichever merges second re-points its `down_revision` in a
new commit. Marker `migrations/shipped/0295_sharepoint_freshness` (empty file), `migrations/HEAD` updated.

## The gate: nothing new runs before an admin's first walk

One rule, one function: **a drive is managed** when its `sp_drives` row has `delta_synced_at IS NOT NULL` (only a
successful `commit_walk` sets it the first time). `sharepoint_acl_repo().managed_drives(connection_id)` and
`any_managed_drive()` are the only readers of that rule. Everything this slice adds acts on managed drives only:

| Behaviour | Unmanaged drive (every drive on the customer instance today) | Managed drive |
|---|---|---|
| Webhook notification | today's #3449 path, unchanged (handler cursor, `corpus-extraction`) | `requested_gen += 1`, enqueue `sp-delta` and `sp-content-delta` |
| Subscription | today's body | recreated once with `Prefer: includesecuritywebhooks` |
| Recovery dispatcher, reconcile | no scheduler row unless some drive is managed; the job skips unmanaged drives | every 5 min / every `reconcile_interval_hours` |
| Content fast path | `corpus-extraction` (crawler) | `sp-content-delta` |

So the #3449 handler cursor and held-cursor code **stay** for unmanaged drives and go in slice 8 (deviation 1).

**Gate split (agreed with sp-acl-impl-lead after the first build).** The customer's first walk runs before the switch
to `document` (§6 step 2), so `managed` alone would change live content freshness before the switch. The ACL side
(`sp-delta`, `sp-acl-refresh`, membership chain, 5-minute backstop, ACL part of the reconcile) keeps `managed`. The
content side, subscription recreation and the webhook-secret move use `content_managed = managed and
read_model.current() == "document"` (residual mode check 5 in programme plan §2; slice 8 reduces it to `managed`).
At the switch the dispatcher re-seeds `content_cursor` with `token=latest`, enqueues one catch-up
`corpus-extraction`, recreates the subscriptions with `includesecuritywebhooks` and moves the secret; on a rollback it
recreates them without the header and the #3449 cursor and crawler delta links recover through their own 410/resync
(one possibly full listing per target, no re-downloads).

## What the code looks like today (findings that shape the tasks)

1. **One fence for two writers.** `acquire_drive_lease` (`sharepoint_acl_pg.py:68`) bumps `lease_epoch`
   unconditionally and sets `delta_status='running'`; `commit_walk` fences on it. A 410 re-walk (42 min) and a 5-min
   `sp-delta` would fence each other out forever. `fail_walk` sets `delta_status='failed'`, which would hide every
   file of the drive in `document` mode after a failed **re**-walk although the bindings are still right (design §3.3
   step 4 keeps them until the staleness limit).
2. **No lease expiry column**; only the counter. "A second `sp-delta` exits while the lease is live" needs one.
3. **No parent ids are stored.** Bindings keep `item_id` only, and the walk's folder map lives in memory. Without
   parents, "re-bind a subtree" and "was this folder moved?" need a Graph enumeration per folder row, and the delta
   re-sends every ancestor folder of every change (1.67 M rows for 1.16 M items), so a move cannot be told from a
   re-sent ancestor.
4. **Webhook** (`app/api/sharepoint_webhooks.py:146-200`): the drive comes from the recorded subscription id
   (`change_scope.notification_drive_id`); the notification carries no item. Secret at `config.webhook_secret`
   (`:170`), minted by `POST …/connections/{id}/webhook` (`admin_sharepoint.py:4030-4074`) which writes the config
   wholesale and **returns the secret**.
5. **Subscriptions** (`subscriptions.py:583-697`): create body has no `Prefer`; `graph_client._graph_write`
   (`:1178`) has no headers parameter. A forced delete+recreate exists only through `_client_state_stale`
   (`:295`); dropping a record orphans the old subscription.
6. **Crawler reuse.** `crawler._process_page` (`:5953`) is the per-row ingest/rename/delete without fetching or
   persisting; `crawl_scopes` (`:9069`) shows how to build its context (`_ScopeContext`, `DriveTarget`,
   `_ConvertProcessPool`, `graph_transport`). It does not check that a row is inside the scope, and a whole-drive
   delta returns the whole drive. Its state goes through `load_state/save_state(cid, shard_key=…)`; a separate
   shard key gives a separate row that `stored_ctag_matcher` (`:1351`) already consults, so two writers never share a
   blob. Opening an `extraction_runs` row with `sweep_stale=True` would close a running crawl's row, and
   `claim_run_generation` would supersede it; neither is called.
7. **Lanes:** light has 2 slots, extraction 1 (shared with crawls and facts). Permission work must not wait behind a
   multi-hour crawl, and content work must not run conversions on the light lane.
8. **Scheduler rows** are re-derived every 60 s from gate functions (`services/scheduler/__main__.py:661`,
   `_ENQUEUE_BODIES` `:991`, append `:1574`).
9. **Guards:** `sp_*` names only in `src/repositories/sharepoint_acl_pg.py`, `sharepoint_memberships_pg.py`,
   predicate/dependencies, models, migrations, tests; `crawler.py`, `admin_sharepoint.py`, `graph_pg.py`,
   `facts_extraction.py` may not grow (net lines).

## Data model (migration 0288, models in `src/models/sharepoint_access.py`)

| Change | Why |
|---|---|
| `sp_drives` + `walk_epoch` bigint 0 | the walk's own fence (finding 1) |
| `sp_drives` + `content_lease_epoch` bigint 0, `content_completed_gen` bigint 0, `content_read_at` | the content stream's fence, generation and last read (deviation 2) |
| `sp_drives` + `acl_read_at` timestamptz | last `acl_cursor` read to its end, set on every completed round; drives the 5-min backstop |
| `sp_drives` + `acl_gap_since` timestamptz | set by an `acl_cursor` `410`, cleared by the next completed walk; while set, `delta_synced_at` is not renewed |
| `sp_drives` + `reconciled_at` timestamptz | 3 h reconcile bookkeeping |
| new `sp_drive_folders` PK `(connection_id, drive_id, item_id)`, `parent_item_id`, FK → `sp_drives` cascade | folder tree for subtree re-binds, move detection and ancestry without Graph (finding 3, deviation 3) |
| `sp_file_bindings` + `parent_item_id` | a file's folder, so a subtree re-bind is one recursive query; updated on every move |

**Two streams, one implementation.** The ACL stream (`acl_cursor`, `lease_epoch`, `completed_gen`, `acl_read_at`)
and the content stream (`content_cursor`, `content_lease_epoch`, `content_completed_gen`, `content_read_at`) share
`requested_gen`. The repository maps a `Stream` enum (`acl`, `content`) to its columns once, so lease, page commit and
round commit exist once, parameterised by stream. Slice 2's columns are reused, not duplicated in a second table.

**No lease expiry column.** "Only one job per drive and stream" comes from the job idempotency key (the fold covers
`queued` and `running`, `jobs_pg.enqueue`); the epoch only fences a worker whose job lease expired and was
re-claimed: the new run bumps the epoch, the old one's next page commit is `LeaseLost` and rolls back whole.

**`delta_status` has one writer.** `never` until the first `commit_walk`, then `ok`. Walk progress and errors live in
the `walk_*` columns only (the status page and CLI read them); `running`/`failed` are no longer written (deviation 4).

All columns nullable or with a default; `sp_drive_folders` is new and empty; no backfill. The next walk fills both.

## Module layout

| Module | Responsibility |
|---|---|
| `src/repositories/sharepoint_acl_pg.py` | sets, bindings, folder tree: `commit_walk`, `commit_acl_page`, `verify_unverified`, re-binds; one set of private appliers (`_apply_sets`, `_apply_roots`, `_apply_rebinds`, `_apply_folder_tree`) shared by the walk and page commits |
| `src/repositories/sharepoint_drive_sync_pg.py` (new, PG-only, `_REGISTRY` + `sharepoint_drive_sync_repo()`) | streams: `managed_drives`, `request_delta`, `acquire_stream(stream)`, `commit_stream_page`, `commit_stream_round`, `on_gone`, dispatcher reads; added to the `sp_tables` allow-list of `scripts/syncmap_read_guards.py`; the epoch fence `lock_fenced` moves to a small shared module both repositories import |
| `connectors/sharepoint/access/drive_sync.py` | pure, stream-generic: `next_round(requested, completed)`, `renews_synced_at(end_of_feed, gap, unverified_left)`; unit-tested without Graph |
| `connectors/sharepoint/access/acl_delta.py` | pure: one `acl_cursor` page + known roots + folder tree → `AclPagePlan` (permission reads, root changes, moves, subtree re-binds) |
| `connectors/sharepoint/access/delta_job.py` | `run_sp_delta(connection_id, drive_id)`: the thin driver (lease, gen loop, pages, verify, commit) |
| `connectors/sharepoint/access/ancestry.py` | grows: a pure core over a parent map (reusing `nearest_acl_root`) plus `ParentSource` (folder tree first, Graph `parentReference` for the rest, 50 lookups / depth 20 from `change_scope`, per-run cache): `nearest_acl_root`, `in_scope`, `left_the_scope` |
| `connectors/sharepoint/access/webhook_route.py` | `partition_by_management(cid, drive_ids) -> (managed, legacy)` and the generation path; the receiver only splits and calls |
| `connectors/sharepoint/access/acl_refresh.py` | `sp-acl-refresh`: re-read `/permissions` of a drive's sets (all, or those due), write through `_write_set` |
| `connectors/sharepoint/access/reconcile.py` | pure `plan_dispatch(drive_rows, now, settings) -> list[EnqueueIntent]`; the per-drive reconcile body |
| `connectors/sharepoint/content_delta.py` | `sp-content-delta`: plain-delta driver over `crawler._process_page`; the only new module that imports the crawler (`access/` never does); all private crawler names are imported in one adapter block of this module |
| `connectors/sharepoint/webhook_secret.py` | `webhook_secret(connection_id)` (the only reader), `set_webhook_secret`, `move_to_vault` |
| `app/worker/kinds_sharepoint_access.py` | handlers `sp-delta`, `sp-content-delta`, `sp-acl-refresh`, `sp-reconcile`, `sp-freshness-dispatch` (registered in `kinds.py` as bare `register_kind` calls) |
| `app/api/admin_sharepoint_access.py` | status additions, *refresh permissions now*, webhook secret routes |

## Tasks

Order: 1 → 2, 3, 4 in parallel → 5, 6 → 7 → 8 → 9 → 10.

### Task 1. Schema, models, repository

- `migrations/versions/0295_sharepoint_freshness.py` (the table above, `downgrade` drops in reverse), marker, HEAD.
- Models: new columns and `SpDriveFolder`.
- `SharePointDriveSyncPgRepository` (new): `managed_drives(cid)`, `any_managed_drive()`, `drive_sync(cid, did)`;
  `request_delta(cid, did) -> int | None` (`requested_gen += 1` on a managed drive only); `acquire_stream(cid, did,
  stream) -> epoch` (epoch `+= 1`); `commit_stream_page(cid, did, stream, epoch, cursor, conn)` (called inside the
  page transaction); `commit_stream_round(cid, did, stream, epoch, target_gen, *, renew_synced)` (`completed_gen`,
  `*_read_at = now` always, `delta_synced_at = now` only when `renew_synced`, ACL stream only); `on_gone(cid, did,
  stream, epoch, new_cursor)` (ACL: also `acl_gap_since = COALESCE(acl_gap_since, now)`); dispatcher reads
  `dispatch_rows()` (one row per managed drive with gens, read times, gap, walk state, `reconciled_at`).
- `SharePointAclPgRepository`, new methods: `commit_acl_page(cid, did, epoch, effects: AclPageEffects, cursor) ->
  CommitReport` — one transaction, `lock_fenced` on the ACL epoch (else `LeaseLost`, nothing written), then the
  appliers: set versions (`_write_set`), new/removed roots, re-binds (`UPDATE … WHERE acl_set_id = :old`, and child
  sets' `parent_acl_set_id`), subtree re-binds through a recursive CTE over `sp_drive_folders` and `parent_item_id`
  that also re-parents **nested ACL sets** inside the subtree, moved files' `parent_item_id`, folder tree
  upserts/deletes, `binding_version += 1`, `commit_stream_page`; `verify_unverified(cid, did, epoch, resolved)`;
  `upsert_unverified_bindings(cid, did, rows)` for files `sp-content-delta` ingested; `sets_due_refresh(cid, did,
  older_than)`; `bind_orphans` reader.
- **Slice 2 code changed (deviation 4):** `acquire_drive_lease` → `acquire_walk_lease` (`walk_epoch += 1`,
  `walk_started_at`, no `delta_status` write); `fail_walk` fences on `walk_epoch`, writes `walk_error` and
  `walk_finished_at` only; `commit_walk` fences on `walk_epoch`, writes the folder tree and `parent_item_id` through
  the shared appliers, sets `delta_status='ok'`, `acl_cursor` = the walk's start cursor,
  `content_cursor = COALESCE(content_cursor, walk's start cursor)` (the first walk seeds it, a re-walk keeps the live
  one), clears `acl_gap_since`, bumps `lease_epoch` (fences out an in-flight `sp-delta` page) and `requested_gen`
  (so `sp-delta` replays everything since the walk's start over the walk's result). The status route and CLI read
  walk state from `walk_*`.
- **Test** (contract of new PG methods, atomicity): extend `tests/db_pg/test_sharepoint_permission_store_pg.py` —
  a second `acquire_stream` fences the first (its page commit writes nothing); a root that loses its permissions
  re-binds its whole subtree, nested sets included, in one call; a walk commit during a live `sp-delta` makes the next
  page commit `LeaseLost`; a first walk seeds `content_cursor`, a re-walk keeps it.

### Task 2. `DriveSyncState` and the ACL page plan (pure)

- `drive_sync.py`: `next_round(requested, completed) -> int | None` and `renews_synced_at(end_of_feed, gap,
  unverified_left)`; the loop itself lives in the drivers.
- `acl_delta.py::plan_acl_page(rows, known_roots, folders, bindings_index) -> AclPagePlan`, design §3.3 *Invalidation*
  and plan task 2, never reading `sharedChanged`:
  - row with `shared` → permission read (its result decides: direct entry → root, new set or new version; no
    direct entry and was a root → root removed);
  - row without `shared` that is a known root → root removed: its bindings and child sets move to
    `parent_acl_set_id`;
  - folder row whose `parentReference.id` differs from `sp_drive_folders` → moved: subtree re-bind; new folder →
    added to the tree;
  - file row that is bound → re-bound to `nearest_acl_root` and its `parent_item_id` updated (a move or a no-op);
  - deleted row → folder removed from the tree (its subtree is re-bound only through later rows); a deleted root →
    root removed.
- **Test** (non-obvious logic): `tests/test_sharepoint_acl_delta_plan.py`, one table-driven test (shared → read;
  lost root; moved folder; re-sent ancestor folder that did not move → no re-bind; moved file; deleted root) and
  the two `drive_sync` predicates in the same file.

### Task 3. Ancestry resolver

- `ancestry.py`: a pure core over a parent map (`nearest_acl_root`, `in_scope(item_id, scope_folder_ids) -> bool |
  None`, `left_the_scope`) and `ParentSource(http, drive_id, folders, *, max_lookups=50, max_depth=20)` with a per-run
  cache: parents from `sp_drive_folders` first, Graph `GET /drives/{d}/items/{id}?$select=id,parentReference,root`
  for the rest (404 / other drive → gone; whole-drive scope → kept).
- `change_scope._AncestryWalker` keeps serving the old webhook path for unmanaged drives until slice 8 (deviation 1);
  `crawler._item_left_the_collection` is not touched (frozen file, still used by full crawls). The new resolver is the
  one used by every new path.
- **Test:** extend `tests/test_sharepoint_change_scope.py`'s ancestry cases to run against the new resolver too
  (same table), plus "folder tree answers without a Graph call".

### Task 4. Settings

- `src/sharepoint_access/settings.py`: `reconcile_interval_hours` (3, clamp 1–24); `REFRESH_JITTER_FRACTION = 0.2`;
  cross-key check `refresh_interval_hours × 1.2 < max_age_hours` (replaces the plain `<`), in `validate_access_patch`
  only; it runs only when the patch touches `sharepoint.access` keys, so it never refuses a save of another section
  (or of another `sharepoint` key) because of values already stored. `_KNOWN_FIELDS`, `server_config_layout.py` label, `config/instance.yaml.example`.

### Task 5. `sp-delta` (permissions, light lane)

- `delta_job.run_sp_delta(cid, did)`: managed check → `acquire_stream(acl)` → loop:
  `target = requested_gen`; read `acl_cursor` pages (`Prefer: ACL_PREFER`, `$select=DELTA_SELECT`); per page
  `plan_acl_page` → `/permissions` through `batch_get` → `map_permissions` → `commit_acl_page`; then
  `verify_unverified` (resolver over the folder tree, Graph for the rest); `commit_acl_round`; repeat while
  `requested_gen > completed_gen`; release. A page never goes through content processing.
- **`410` on `acl_cursor`** (design §3.3, four steps): enqueue `sp-acl-refresh` (all sets of the drive) and a
  one-shot `sp-membership-refresh` for the connection (site groups and users); re-seed with `token=latest` and
  `on_acl_gone`; enqueue `sp-acl-walk` (background re-enumeration, its own key); keep bindings. While
  `acl_gap_since` is set, rows of the re-seeded cursor are still processed (new files bind at once to the nearest
  known root); only `delta_synced_at` is not renewed. The walk's commit clears the gap.
- Every Graph call goes through slice 2's `AccessHttp` with the `ResourceUnitLimiter` at the full budget.
- Job kind `sp-delta`: light lane, heartbeat-protected lease, key `sp-delta:{cid}:{did}`, `retry_in_seconds=None`
  (the dispatcher recovers), `JOB_POSTURE` `job.run`. `LeaseLost` ends the job quietly.

### Task 6. `sp-content-delta` (content, extraction lane)

- `connectors/sharepoint/content_delta.py::run_content_delta(cid, did)`: managed check; a top-level crawl run in
  flight for the connection → `Deferred(+60 s)` (today's webhook does the same); `acquire_stream(content)`; loop on
  `requested_gen > content_completed_gen`; plain `content_cursor` pages through `LimitedGraphTransport`, a subclass of
  the crawler's `GraphTransport` defined in `content_delta.py` that charges the `ResourceUnitLimiter` per request
  (`ru_cost`) and reports `429`s to it, at **70 % of the budget** — the ACL reserve slice 2 deferred here (its
  deviation 7): content work waits once the minute window is 70 % full, ACL work may use all of it;
  each row routed to its scope with `ancestry.in_scope` (deepest folder scope first, excluded subtrees from
  `_excluded_path_prefixes`, zones from `_zone_routes_for_scope`), out-of-scope rows of a bound item deleted
  (`ingestor.delete`, fixes #3523), the rest through `crawler._process_page` with the context built as
  `crawl_scopes` builds it; crawl state in its own row `load_state/save_state(cid, shard_key=f"sp-delta:{did}")`; newly
  ingested files → `upsert_unverified_bindings` with `parent_item_id`, then `request_delta` so `sp-delta` verifies
  them; `commit_stream_page(content)` per page (fenced), `commit_stream_round(content)` at the end. Failed items stay
  in the job's own crawl-state row (`failed_items`, keyed by `stable_id`), which `_process_page` fills without an
  `extraction_runs` row (`run_id=None` disables recorder writes, checked in the build); the reconcile replays them; facts through
  `enqueue_facts_extraction_passes` behind the same readiness checks the crawler uses.
- **`410` on `content_cursor`:** a full listing (bare delta) through the same page path; at the end, removal by
  absence over the drive's bindings not listed, each confirmed by `ancestry.left_the_scope` (any Graph error
  keeps the item and leaves the cursor unset, so the next run lists again).
- No `extraction_runs` row, no `claim_run_generation` (finding 6). The connection page shows `content_synced_at`.
- Enqueued with `run_after` = now + 60 s and the last content run + `extraction.webhook_min_interval_s` (the existing
  key; content work only). Kind on the extraction lane, key `sp-content-delta:{cid}:{did}`, retry overrides as
  `corpus-extraction`.
- `crawler.py` is not edited.
- **Test** (data transform): `tests/db_pg/test_sharepoint_content_delta_pg.py` with a fake Graph — an in-scope new
  file is ingested and gets an `unverified` binding; a file moved out of every scope is deleted; a re-sent row with
  an unchanged cTag downloads nothing.

### Task 7. Webhook, subscriptions, secret

- **Webhook** (`app/api/sharepoint_webhooks.py`): after verification, `webhook_route.partition_by_management` splits
  the notifications by drive. Managed drives: `request_delta` and enqueue `sp-delta` (now) and `sp-content-delta`
  (min interval), inline, then `202`; audit `webhook.sharepoint_received` with `decision: "generation"`. Unmanaged
  drives keep the background #3449 path unchanged. The handler gains only the split and the call.
- **Secret** (`connectors/sharepoint/webhook_secret.py`): vault row `sharepoint/<connection_id>/webhook_secret`, read
  on every call; `webhook_secret(cid)` is the only reader (the receiver and `subscriptions._require_secret` call it).
  It answers the vault row, else the legacy `config.webhook_secret`. The receiver never writes. `move_to_vault(cid)`
  (`insert_if_absent`, then `config_patch` removing the key) runs in the walk job after a commit — so a connection's
  secret moves only once an admin has walked it; with no vault key configured it is skipped and logged once. The
  legacy fallback goes in slice 8. Writers: `POST …/connections/{id}/webhook` is **byte-for-byte today's** for a connection with no
  managed drive (config write, secret returned); for a walked connection it writes the vault and answers
  `{webhook_url, has_secret: true}` without the secret (deviation 5); new `GET …/webhook/secret` (presence)
  and `DELETE …/webhook/secret`. Callers: the receiver and `subscriptions._require_secret`. CLI `agnes admin
  sharepoint webhook-secret status|rotate|delete`; MCP `_EXEMPT` (vault write); `log_safe`; catalog entry
  `sharepoint_connection.webhook_secret_delete`; posture; API reference. The `admin_sharepoint.py` edit must not add
  net lines (the helper lives in the new module).
- **Subscriptions** (`subscriptions.py`, `graph_client.py`): `_graph_write(…, headers=None)` and
  `create_subscription(token, body, *, prefer=None)`; `subscription_spec(drive_managed) -> {prefer, security}` is the
  wanted shape, and "stale" becomes one comparison of the stored record with the spec (client-state fingerprint and
  `security`), used by both `_ensure_one_drive` and `connection_needs_renewal`, so a managed drive's legacy record is
  deleted and recreated with `Prefer: includesecuritywebhooks` and `security: true`. The recreate never
  touches `sp_drives` cursors and enqueues nothing. Trigger: the walk job calls `ensure_subscriptions` for its
  connection after a commit when the connection has subscriptions (best effort, logged), and the daily renewal sweep
  catches the rest. Status shows `security` per subscription.
- **Test:** extend `tests/test_sharepoint_webhooks.py` (a managed drive bumps the generation and enqueues both kinds,
  no Graph call; an unmanaged drive still takes the old path) and `tests/test_sharepoint_subscriptions.py` (a
  managed drive's legacy record is deleted and recreated with the header, once; an unmanaged one is untouched).
  Security property (secret): extend the mint test (vault, not config; not returned).

### Task 8. Dispatcher, reconcile, `sp-acl-refresh`

- `sp-acl-refresh` (light lane, key `sp-acl-refresh:{cid}:{did}`, payload `all: bool`): re-reads `/permissions` of the
  drive's sets (all, or `fetched_at < now − refresh_interval × (1 − jitter)`), writes through `_write_set` with an
  optimistic check on the set's version (a set changed meanwhile by `sp-delta` is skipped, not overwritten); a failed
  read keeps the version and records the attempt (F03). Admin route *refresh permissions now*
  (`POST …/access/acl-refresh`), CLI, posture, catalog.
- `sp-freshness-dispatch` (light lane, key `sp-freshness-dispatch`), every 5 min from a scheduler row whose gate is
  `use_pg() and any_managed_drive()`. It reads `dispatch_rows()` once and enqueues what the pure
  `plan_dispatch(rows, now, settings)` returns:
  1. ACL stream behind (`requested_gen > completed_gen`, or `acl_read_at` older than 5 min — the backstop, 288 reads
     per drive per day, after a `request_delta`) → `sp-delta`; content stream behind → `sp-content-delta`;
  2. `acl_gap_since` set and no walk job live → `sp-acl-walk` (a crashed `410` re-walk is restarted; the walk key
     dedups);
  3. a set older than `refresh_interval_hours` whose last attempt did not fail within 10 min (`sets_due` in
     `dispatch_rows`) → `sp-acl-refresh` (due sets, same key as before);
  4. due reconcile (`reconciled_at + reconcile_interval_hours`) → `sp-reconcile:{cid}:{did}`;
  5. per connection with a managed drive: `enqueue_membership_refresh(cid)` (same key as the chain, so it folds into
     a live chain and restarts a broken one — issue comment).
- `sp-reconcile` (light lane, per drive): content catch-up (`request_delta`, `sp-content-delta` with `retry_failed`),
  bind orphans (SharePoint
  files of the connection with no binding → `unverified` binding when the item resolves on this drive), then
  `reconciled_at`. One drive's failure does not touch another's.
- **Test** (concurrency/recovery logic): `tests/db_pg/test_sharepoint_freshness_dispatch_pg.py` — a drive behind
  gets a job; a live job is not doubled; an unmanaged drive gets nothing; a missing membership chain is restarted;
  a gap with no live walk restarts the walk. `plan_dispatch` itself is pure and covered in the same file.

### Task 9. Status page, docs, changelog, glossary, C4

- `GET …/access`: per drive `managed`, `requested_gen`/`completed_gen`/`content_completed_gen`, `acl_read_at`,
  `content_synced_at`, `acl_gap_since`, `reconciled_at`; subscriptions with `security`. Page: the existing *Document
  permissions* drawer shows them and a *Refresh permissions now* button (no new JS file, no CSS).
- `changelog.d/sharepoint-freshness.md`; `app/user_docs/admin-guide.md` (*SharePoint document permissions* → how
  changes arrive, the backstop, the 410 path and its walk, reconcile, staleness keys, webhook secret in the vault,
  instances Microsoft cannot reach run on the reconcile); `GLOSSARY.md`: **Permission Backstop**/**Reconcile** only if the status page names them (checked with
  `agnes-domain-language`); `docs/on-prem-deployment.md` (no new destination; the reconcile-only mode);
  `docs/c4/` worker component gains `sp-delta`, `sp-content-delta`, `sp-acl-refresh`, dispatcher; `python3
  scripts/c4.py generate`; API reference; OpenAPI snapshot; parity-sweep exemptions for PG-only routes.

### Task 10. End-to-end check (done-when), evidence on the PR

Environment: local instance from this branch, own Postgres DB and `DATA_DIR` (validation §1 `start-agnes.sh`),
lanes `light,extraction`, `AGNES_BASE_URL` = a public tunnel (ngrok/cloudflared) to it, webhook secret through the new
route. Connection with the O2 app (read-only), scopes `A/`, `B/`, `C/` of the fixture, crawled, first walk completed.

Asked of `sharepoint-admin-of-testing-instance` once the plan is agreed, one change at a time with a timestamp: S10,
S12 (`B/` with the read-only app), S13, S14, S15, S19, S22, S25 add/remove (and again with the subscription deleted),
S11, F09 (library-level change).

Evidence per scenario: tenant change time → webhook arrival → `sp-delta` commit → the binding / set version / snapshot
row that changed (SQL before/after) → time. Then the reader's view: **`scripts/leak_matrix.py` needs slice 3's
predicate** to show "hidden for p-direct". Until slice 3 (#4179) is merged, the matrix is run on a local
integration branch (this branch + slice 3's branch merged locally, never pushed) in `document` mode; in `collection`
mode the matrix must equal slice 2's output (no read change). Scenarios:

1. Pre-existing subscriptions (created before the walk) are recreated with `security: true` after the walk; a
   permission change on that connection arrives by webhook (time).
2. S10 within 5 min; S12 read-only: `410` → refresh of known sets applies `B/` within 5 min; the re-walk's duration
   (~45 min) and a file edited elsewhere during it searchable within 5 min; S25 within 5 min (10 min with the
   subscription deleted); S11 within 3 h (membership chain); S13, S14, S15, S19, S22 within 5 min.
3. F02/F03 with `refresh_interval_hours: 1`, `max_age_hours: 3`: Graph egress blocked for the worker (firewall rule
   on the local host); `delta_synced_at` / `fetched_at` stop renewing, attempts `failed`, last complete data kept;
   hidden at 3 h only through slice 3's predicate (integration branch).
4. F07: subscription deleted, change applied by the dispatcher/reconcile (time). F08: worker killed mid-`sp-delta`
   (and mid-`sp-acl-refresh`): recovered within 5 min; SQL shows no `verified` binding with an older
   `binding_version` than its drive's after recovery. F09: library-level change → `410` path, S06 holds afterwards.
5. `collection` mode unchanged: leak matrix equals slice 2's output; `EXPLAIN` of chunk search unchanged.

## Customer instance impact (for the PR description)

| Effect | Verdict |
|---|---|
| Migration 0288 | no change (nullable columns / defaults on new tables, one new empty table; no existing app table touched) |
| Webhook, crawler fast path, #3449 cursor | no change for an unmanaged drive (every drive until an admin's first walk); **change** after the first walk: that drive's notifications take the generation path, `corpus-extraction` is no longer enqueued by its webhook |
| Subscriptions | no change before the first walk; **change** after it: delete + recreate once with `includesecuritywebhooks` (a few seconds without a subscription per drive) |
| New jobs | no change before the first walk (no scheduler row, nothing enqueued); **change** after it: `sp-delta`, `sp-content-delta`, `sp-acl-refresh`, `sp-reconcile`, `sp-freshness-dispatch` every 5 min, 288 delta reads per drive per day; content Graph calls of `sp-content-delta` are rate-limited (70 % of the tenant budget) |
| Webhook secret | no change before the first walk (read from the config, rotate route byte-for-byte as today); **change** after the walk: the value moves to the vault (same value, same notifications) and the rotate answer no longer contains the secret |
| Server config | **change**: one new key `sharepoint.access.reconcile_interval_hours` in `/admin/server-config` (default 3, unused until a walk) — the same class as slice 2's three keys; the refresh/staleness cross-check is stricter (×1.2) and runs only on saves that touch `sharepoint.access` |
| Slice 2 walk semantics | **change** (slice 2 not yet deployed): `delta_status` is only `never`/`ok`, walk state shown from `walk_*`; the walk stores the folder tree, seeds the content cursor and recreates subscriptions; the status page and CLI change accordingly |
| Reads, query plans, counts, labels | no change |
| Crawler, scheduled crawls, `acl_sync` | no change (no edits to `crawler.py`, `acl_sync.py`) |

## Deviations from the programme plan (to agree before build)

1. **The #3449 handler cursor and the held-cursor logic stay, for unmanaged drives**, and go in slice 8 with
   `collection` mode. Removing them now would change the customer's live webhook before any walk. Likewise
   `change_scope._AncestryWalker` and `crawler._item_left_the_collection` stay for the old paths; every new path uses
   `access/ancestry.py`.
2. **Two job kinds per drive, not one:** `sp-delta` (permissions, light lane, `lease_epoch`, `completed_gen`) and
   `sp-content-delta` (content, extraction lane, `content_lease_epoch`, `content_completed_gen`), sharing
   `requested_gen`. One job would either run conversions on the light lane (2 slots) or put permission changes behind
   a multi-hour crawl or facts pass on the single extraction slot; and the minimum interval applies to content only
   (design §5.3), which maps to a later `run_after` for the content job. Each still has an exclusive, epoch-fenced
   lease; the two streams share one parameterised implementation (no parallel code), and no lease-expiry column is
   added (the job key gives exclusivity, the epoch fences a re-claimed job).
3. **The folder tree is stored** (`sp_drive_folders`, `sp_file_bindings.parent_item_id`), filled by the walk and kept by
   `sp-delta`. Plan task 2 enumerates a subtree by folder delta; with every ancestor re-sent on each change, a move
   cannot be detected without the stored parent, and re-binds become one recursive query instead of Graph pages.
4. **Slice 2's walk changes:** its own fence (`walk_epoch`); `delta_status` is written only by `commit_walk`
   (`never` → `ok`), so a failed re-walk does not hide a drive whose bindings are still right (design §3.3 step 4);
   the commit fences out a running `sp-delta`, resets `acl_cursor` to its start cursor and bumps `requested_gen`, so
   changes during a 45-minute walk are replayed over its result. Slice 3's predicate reads `delta_status = 'ok'` and
   `delta_synced_at` as before; sp-acl-impl-lead to confirm with slice 3.
5. **Webhook secret** (as agreed with sp-acl-impl-lead): the vault is the store for walked connections; the legacy
   config value is read as a fallback and moved once the connection is walked (no receiver-side write). Before a walk
   the rotate route is byte-for-byte today's; after it, it writes the vault and stops returning the secret. The
   fallback is a second source until slice 8.
6. **`sp-acl-refresh` is built here** (design §5.3 kind; F03 and F08 need it), with an optimistic per-set version
   check instead of the drive lease, so a refresh never fences out `sp-delta`.
7. **Leak-matrix evidence needs slice 3:** reader-level results are taken on a local integration of this branch and
   slice 3's; the store-level evidence (rows, versions, timings) is taken on this branch alone.
8. **Content work joins the tenant limiter through a transport subclass** in `content_delta.py`, not by editing
   `crawler.GraphTransport`; full crawls keep their own throttling until slice 8.
9. **`sp-reconcile` is a per-drive job** enqueued by the dispatcher, so the 5-minute dispatcher stays cheap.
11. **The due-set refresh runs from the dispatcher, not the reconcile (e2e F02, agreed 2026-10-13).** With the
   refresh only on the reconcile, sets went stale when refresh × 1.2 + reconcile ≥ max age, and content stayed hidden
   for up to a reconcile interval after a Graph outage (F02: 75 min). Now the dispatcher queues it and a failed ACL set
   or membership user is retried after 10 min (F02: 15 min 52 s).
10. **Crawler fast path (plan task 9) without crawler edits:** for a managed drive the fast path *is*
   `sp-content-delta`; full crawls, shards and their failed-item replay stay as they are for the reconcile and first
   load. `sp-content-delta`'s own failed items are replayed by the reconcile.

## Risks

- **Concurrent ingest** of one file by a scheduled crawl and `sp-content-delta`: the content job defers while a
  top-level crawl runs; a crawl that starts during a content run is today's crawl/Folder-Reindex race.
- **Light lane** (2 slots): a 45-minute walk plus a membership refresh can delay `sp-delta`; the dispatcher keeps
  retrying, timings recorded in the e2e run.
- **`parentReference.path`** may be absent in drive-root delta rows; scope routing is by item-id ancestry, and the
  path for zones and exclusions is computed as the crawler computes it. Checked first in the build on mirror-a.
- **Stacking:** slice 2 code is edited (deviation 4); merged, never rebased.

## Review findings not taken

- *Move the scope-context construction out of `crawl_scopes` into a public module* (structural): it edits the live
  crawl path on the customer instance; `content_delta.py` imports the private names in one adapter block instead.
- *Make `change_scope._AncestryWalker` delegate to the new resolver now* (structural): it is the customer's live
  webhook classifier; it stays untouched until slice 8.
- *A new `sp_drive_streams` table* (structural): the stream columns already exist on `sp_drives` from slice 2; a
  column map per stream gives one implementation without dead columns.
- *`sp-content-delta` must open an `extraction_runs` row for its failed items* (Gemini): failed items live in the
  crawl-state row, not in `extraction_runs`; a row with `sweep_stale` would close a running crawl's row. Checked again
  in the build.
