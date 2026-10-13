# SharePoint document-level access, slice 2: permission store and discovery — build plan

Issue #4178 (SharePoint document-level access slice 2: permission store and discovery), parent #3787, Linear TEAG-90.
Programme plan: `docs/superpowers/plans/2026-10-11-sharepoint-document-level-access.md` → *Slice 2*, §2, §2a, §3
(N1, N2, N9, O2, O3). Design v7 §3.1–§3.5 and §6; §0.1 decisions are binding. Built on slice 1
(`docs/superpowers/plans/2026-10-12-sharepoint-acl-slice-1-read-foundation.md`, PR #4216, branch
`4177-sp-acl-slice-1`, not merged yet); this branch is stacked on it and merges its new commits, never rebases.
Line numbers are from the slice 1 head `c6b70e5669`. Reviewed by a structural review and a Gemini adversarial review; valid findings are folded in.

**Goal.** Agnes knows, for every ingested SharePoint file, which ACL Set it is bound to, what that ACL Set says, and
which principals each signed-in user holds. Reads do not use any of it: `read_model=collection` behaves exactly as
today, and `document` mode keeps slice 1's blanket hide until slice 3.

**Consent (O2, decided).** Graph `Sites.Selected` with site role `read`, SharePoint `Sites.Selected` with site role
`read`, Graph `User.Read.All`. Nothing in this slice needs more; a call that answers `401`/`403` is shown on the
consent check, never retried as an error loop.

**Alembic revision:** `0280_sharepoint_permission_store`, `down_revision = "0279_sharepoint_read_foundation"`
(assigned by sp-acl-impl-lead). Before un-drafting: `git ls-tree origin/main migrations/versions/` and open PRs;
renumber if `0280` is taken. Append the id to `migrations/shipped_revision_ids.txt`.

## What the code looks like today (findings that shape the tasks)

1. **No drive or site id is stored per file.** `corpus_file_sources.source_stable_id = "graph:<driveItem id>"`
   (`crawler.py:5446`); a site scope fans out to several drives. Bindings therefore come only from the walk: an item
   the walk lists whose id matches an ingested file's stable id.
2. **Scopes** live in `source_connections.config["scopes"]` (`admin_sharepoint.py:1963-1972`); kind from the id
   (`drive_paths.scope_kind`, `:24`): `,` = site, `b!` = drive, else folder with a `drive_id` field. No site id on
   folder and drive scopes; the walk reads it from `GET /drives/{id}?$select=id,sharePointIds` (`siteId`) and the
   site's `webUrl`. The tenant's SharePoint host is stored nowhere; it comes from the site's `webUrl`.
3. **Graph client** (`connectors/sharepoint/graph_client.py`, 1,289 lines): one-shot calls, no headers parameter, no
   retry; `_graph_write` (`:1175`) normalises transport errors to `SharePointGraphError(status_code=None)`;
   `get_app_token` (`:259`) hard-codes the Graph scope; `build_client_assertion` (`:119`) is audience-independent;
   the only `$batch` is `probe_unique_permissions` (`:1011`, no sub-request retry). The real retry policy is
   `crawler.GraphTransport` (`:2729`, GET only, 429 `Retry-After`, 5xx, one 401 refresh) with `crawler.GraphAuth`
   (`:2641`, takes any `acquire` coroutine, refresh margin 300 s). `crawler._require_graph_url` (`:2610`) refuses
   non-Graph hosts. The crawler never passes `client_secret=` (an existing bug, out of scope).
4. **No cross-process limiter exists.** `app/coordination/` offers `incr(key, amount, ttl_s)` (fixed window encoded
   in the key), `kv_get/kv_set`, leases and pub/sub; backends are in-memory (per process, the default) and Redis.
5. **Jobs.** `register_kind(JobKind(...))` in `app/worker/kinds.py` (the walk on the light lane, time-sliced after slice 5's e2e showed a 45-min single-run walk starving the light lane: 50 s slices staged in `sp_walk_items`/`sp_walk_reads` with a fenced checkpoint in `sp_drives.walk_checkpoint`, revision `0281_sharepoint_walk_staging`; the membership refresh stays on the light lane as a 15-min chain that enqueues `sp-membership-part` jobs, one per site and one for due users, each time-boxed to 45 s with a cursor continuation, so a revocation through a site group is never queued behind a crawl;
   heartbeat extends the lease every lease/3, `runtime.py:616`); handlers are sync; `Deferred` re-queues; enqueue
   dedups on `idempotency_key`. Scheduler rows in `services/scheduler/__main__.py` (gate function + `_ENQUEUE_BODIES`
   + row append, see `sharepoint-origin-classify` `:649`, `:983`, `:1578`). Each kind needs a `JOB_POSTURE` entry
   (`src/audit_posture.py:2549`).
6. **Identity.** `sso.bind_external_identity` (`app/auth/providers/sso.py:339`): a different `(provider_type,
   tenant_id)` for the same email is **replaced silently** (`:396-424`, audit `sso.identity.linked` with
   `replaced_subject`); a same-tenant different `oid` is refused (`:425-437`). Table `user_external_identities`
   (PK `user_id`, unique `(provider_type, tenant_id, subject)`), repo
   `src/repositories/user_external_identities_pg.py`. Admin unlink is `DELETE /api/admin/sso/identities/{user_id}`
   (`app/api/admin_sso.py:430`). User admin routes are `app/api/users.py` (`/api/users/{id}/…`), CLI user commands
   are flat on `agnes admin` (`cli/commands/admin.py`; there is no `agnes admin user` group).
7. **Config.** `_KNOWN_FIELDS["sharepoint"]` (`app/api/admin.py:3487`) has `enabled` and `read_model`; nested keys
   use `{"kind": "object", "fields": {…}}`. `_validate_sharepoint_section` (`:1872`) is the hook for range and
   cross-key checks. `sharepoint` is editable through the switch registry and `live` in `_SECTION_BASELINE_EFFECT`.
8. **Guards from slice 1** (`scripts/syncmap_read_guards.py`): `sp_*` table names (taken from
   `src/models/sharepoint_access.py`) may appear only in `src/sharepoint_access/predicate.py`,
   `src/sharepoint_access/dependencies.py`, `connectors/sharepoint/access/bindings.py`,
   `connectors/sharepoint/access/memberships.py`, `src/repositories/__init__.py`, migrations, models, tests; and
   `crawler.py`, `graph_pg.py`, `admin_sharepoint.py`, `facts_extraction.py` may not grow.
9. **The connection page is Jinja**: `/admin/data-sources` (`app/web/router.py:7029`,
   `app/web/templates/admin_data_sources.html`, `app/web/static/js/admin/data_sources_page.js`). It stays Jinja
   (`docs/frontend-spa.md` → *Building a new feature while the migration is running*).

10. **Existing permission-shape code** in `connectors/sharepoint/acl_sync.py` (`classify_permissions` `:251`,
    `snapshot_principals` `:432`) maps entries to emails and ignores roles; it is retired in slice 8. The new mapper
    maps to object ids with the design §3.2 table and does not share code with it, so nothing changes in the live ACL
    sync (customer instance) and slice 8 deletes the old copy whole.

## Data model (migration 0280, models in `src/models/sharepoint_access.py`)

All tables are new, empty at creation, PG-only. Principal kinds are a closed `StrEnum PrincipalKind`
(`entra_user`, `entra_group`, `m365_group_owners`, `sp_site_group`, `tenant_members`, `tenant_all`); refs are
lower-cased GUIDs, the `sp_site_group` ref is `"{site_id}|{group_id}"`, the two tenant kinds use the tenant id.

| Table | Columns (key first) |
|---|---|
| `sp_drives` | PK `(connection_id, drive_id)`; `site_id`, `web_url` (both `NOT NULL`, read from Graph before the row is created), `content_cursor`, `acl_cursor`, `delta_status` (`never`/`running`/`ok`/`failed`), `delta_synced_at`, `content_synced_at`, `requested_gen`, `completed_gen`, `lease_epoch`, `binding_version` (bigint, 0), `walk_started_at`, `walk_finished_at`, `walk_error`, `walk_stats` (jsonb: pages, rows, distinct items, candidates, roots, permission reads, sub-request `429`s, resource units, seconds) |
| `sp_acl_sets` | PK `id` bigserial; `connection_id`, `drive_id` (composite FK → `sp_drives`), `root_item_id`, `parent_acl_set_id` (self FK, nullable, `ON DELETE SET NULL`, `NULL` for the drive root), `version` int, `principals_hash`, `status` (`ok`/`partial`/`error`), `fetched_at`, `last_attempt_at`, `last_attempt_status` (`ok`/`failed`), `error_detail`; unique `(connection_id, drive_id, root_item_id)` |
| `sp_acl_set_principals` | PK `(acl_set_id, version, principal_kind, principal_ref)`, FK `acl_set_id` cascade |
| `sp_acl_entry_exclusions` | PK `(acl_set_id, version, permission_id)`; `entry_kind`, `principal`, `reason` (`unmapped_shape`/`unknown_role`/`redeemed_link`), `redeemer_ids` jsonb. Cascade with the set. A site group with hidden membership is not an exclusion row: it is an ordinary `sp_site_group` principal whose snapshot is `forbidden` (counted by a join, task 8) |
| `sp_file_bindings` | PK `corpus_file_id` (FK `corpus_files` cascade); `connection_id`, `site_id`, `drive_id`, `item_id`, `acl_set_id` (FK), `binding_state` (`verified`/`unverified`), `binding_version`, `bound_at`; composite FK `(connection_id, drive_id)` → `sp_drives`; index `(acl_set_id, corpus_file_id) WHERE binding_state = 'verified'` (design §3.6), index `(connection_id, drive_id, item_id)` |
| `sp_site_policies` | PK `(connection_id, site_id)`; `web_url`, `restricted_access`, `restricted_discovery` (nullable bool), `status` (`ok`/`unknown`/`error`), `fetched_at`, `role_definitions_status` (`ok`/`error`), `levels_without_open_items` jsonb (names) |
| `sp_site_policy_principals` | PK `(connection_id, site_id, list, principal_kind, principal_ref)`, `list` ∈ `access_allowed`/`root_granted`. Created, written by nobody yet (deviation 5) |
| `sp_membership_snapshots` | PK `user_id` (FK `users` cascade); `tenant_id`, `object_id`, `generation`, `completed_at` (null = never complete), `account_enabled`, `user_type`, `last_attempt_at`, `last_attempt_status`, `last_error` |
| `sp_membership_snapshot_members` | PK `(user_id, generation, principal_kind, principal_ref)`, FK cascade |
| `sp_site_group_snapshots` | PK `(connection_id, site_id, group_id)`; `title`, `generation`, `status` (`ok`/`forbidden`/`error`), `completed_at`, `last_attempt_at`, `last_attempt_status`, `last_error` |
| `sp_site_group_snapshot_members` | PK `(connection_id, site_id, group_id, generation, principal_kind, principal_ref)`, FK cascade |

Replacement is atomic everywhere: a new version or generation is inserted, the parent row is updated to point at
it, older rows are deleted, in one transaction. A failed read never touches the last complete version; it only sets
`last_attempt_*` (design §3.2 v7, §3.5).

## Module layout

| Module | Responsibility |
|---|---|
| `src/repositories/sharepoint_acl_pg.py` | PG repo for `sp_drives`, ACL Sets, principals, exclusions, bindings: `acquire_drive_lease`, `commit_walk`, `fail_walk`, status readers |
| `src/repositories/sharepoint_memberships_pg.py` | PG repo for membership and site-group snapshots and site policies |
| `connectors/sharepoint/access/http.py` | the one HTTP transport of the access package: token cache per audience, `request(method, url, headers, json)`, host allow-list (Graph; the site's `*.sharepoint.com` host), `429`/`503` `Retry-After` and 5xx retry, one `401` refresh, limiter hook |
| `connectors/sharepoint/access/rate_limit.py` | `ResourceUnitLimiter`, `ru_cost(method, url)` |
| `connectors/sharepoint/graph_batch.py` | `$batch` over `http.py` with per-sub-request retry |
| `connectors/sharepoint/sp_rest.py` | SharePoint REST calls over `http.py` |
| `connectors/sharepoint/access/principals.py` | the pure mapper of design §3.2 |
| `connectors/sharepoint/access/enumerate.py` | the delta enumeration → `DriveInventory` |
| `connectors/sharepoint/access/ancestry.py` | `AncestryIndex.nearest_acl_root` over the inventory (pure) |
| `connectors/sharepoint/access/bind_plan.py` | pure: inventory + ACL roots + ingested ids → ACL Set tree, bindings, orphan sets |
| `connectors/sharepoint/access/walk.py` | orchestration only: lease → cursors → enumerate → `$batch` permissions → map → `commit_walk` |
| `connectors/sharepoint/access/memberships.py` | user and site refresh (Graph, SharePoint REST, role definitions, site policy) → snapshot repo |
| `app/worker/kinds_sharepoint_access.py` | job handlers `sp-acl-walk`, `sp-membership-refresh` |
| `app/api/admin_sharepoint_access.py` | connection access status, triggers, consent check |
| `src/sharepoint_access/settings.py` | typed reader of `sharepoint.access` |

The slice 1 guard's `sp_tables` allow-list swaps `connectors/sharepoint/access/bindings.py` and `memberships.py` for
the two repositories (deviation 1), so four files still name `sp_*` tables and the O3 move stays small.

## Tasks

Order: 1 → 2, 3, 4 in parallel → 5, 6 in parallel → 7, 8 in parallel → 9 → 10.

### Task 1. Schema, models, repositories

- **Migration** `migrations/versions/0280_sharepoint_permission_store.py`: the tables above, `CHECK` constraints for
  every enum, `downgrade` drops in reverse. No backfill; the only FKs to existing tables (`corpus_files`, `users`)
  are declared on the new tables, so no existing table is rewritten or locked for long.
- **Models** in `src/models/sharepoint_access.py` (one class per table, `__table_args__` mirroring the migration),
  `PrincipalKind` and the status enums beside them.
- **`src/repositories/sharepoint_acl_pg.py`** (`SharePointAclPgRepository`):
  - `ensure_drive(connection_id, drive_id, site_id, web_url)`, `acquire_drive_lease(...) → epoch` (`lease_epoch += 1`,
    `delta_status='running'`);
  - `commit_walk(connection_id, drive_id, epoch, result: WalkResult) → CommitReport`: one transaction; first
    `SELECT … FOR UPDATE` on the drive row and a check of `lease_epoch = epoch` (else `LeaseLost`, nothing written);
    then ACL Sets in top-down order (parents before children, `parent_acl_set_id` set in the same pass), principals and
    exclusions of every set whose hash changed (new version, old rows deleted), `fetched_at` of unchanged sets,
    `last_attempt_*` of sets whose read failed (complete version kept; a set with no complete version → `partial`),
    bindings (`verified`, new `binding_version`), bindings of this drive whose item was not listed → `unverified`,
    orphan sets deleted, both cursors, `delta_status='ok'`, `delta_synced_at`, `binding_version += 1`, stats. The
    report lists the sets whose version changed (for the log lines);
  - `fail_walk(connection_id, drive_id, epoch, error)`: fenced the same way, a lost lease is a no-op;
  - readers for the status page: `drive_status`, `acl_counts`, `exclusion_counts`, `hidden_membership_entries`
    (principals of kind `sp_site_group` ⋈ `sp_site_group_snapshots.status='forbidden'`), `binding_counts`, and
    `unbound_sharepoint_files(collection_ids)` (`sp_origin='sharepoint'` with no binding, slice 1's unanchored files
    among them).
- **`src/repositories/sharepoint_memberships_pg.py`** (`SharePointMembershipsPgRepository`):
  `replace_user_snapshot`, `record_user_attempt_failed`, `drop_user_snapshot(user_id)`, `users_due(tenant_id,
  older_than)` (bound users with no snapshot or an older one), `replace_site_group_snapshot`,
  `record_site_group_attempt`, `upsert_site_policy`, readers `user_snapshot`, `snapshot_counts`, `site_group_status`.
- `_REGISTRY` entries with only `PG`; factories `sharepoint_acl_repo()`, `sharepoint_memberships_repo()`; DuckDB
  answers `RequiresPostgresBackend` (501). `scripts/syncmap_read_guards.py` `sp_tables` allow-list: swap the two
  connector paths for the two repository files.
- **Test** (contract of new PG repos, atomicity): `tests/db_pg/test_sharepoint_permission_store_pg.py` — a stale
  epoch's `commit_walk` and `fail_walk` change nothing; a version bumps only when the hash differs and old principal
  rows go; a failed read keeps the complete version and its `fetched_at`; a child set committed with its parent in
  one call satisfies the FK.

### Task 2. Transport and `$batch`

- `connectors/sharepoint/graph_client.py`: `get_app_token(…, scope=GRAPH_SCOPE)`, a new keyword with today's default;
  no other change.
- **New** `connectors/sharepoint/access/http.py`: `AccessHttp(settings, limiter)` — an `httpx.AsyncClient` shared per
  run; `token(audience)` cached and refreshed 5 minutes before expiry (the 45-minute walk); `request(method, url, *,
  headers=None, json=None)` with the host allow-list (Graph host, or the `*.sharepoint.com` host taken from the site's
  `webUrl`; anything else refused); `429`/`503` honour `Retry-After` (cap 300 s, 8 attempts), 5xx exponential
  backoff, one `401` refresh; transport errors normalised to `SharePointGraphError(status_code=None)`; every request is
  charged to the limiter through `ru_cost(method, url)` and every `429` reported to it. The crawler keeps its own
  `GraphTransport` until slice 5 moves content work onto the limiter; this slice does not touch `crawler.py`.
- **New** `connectors/sharepoint/graph_batch.py`: `batch_get(http, paths) -> dict[path, (status, body)]` — 20
  sub-requests per `POST /$batch`; a sub-request `429`/`503` is re-queued and the next envelope waits for the largest
  `Retry-After` of the batch; a sub-response with `@odata.nextLink` is followed with a GET; a sub-request still failing
  after 8 attempts returns its status (the walk marks that set's read failed, never the job).
- **Test** (non-obvious logic): `tests/test_sharepoint_graph_batch.py` with `httpx.MockTransport` — half the
  sub-requests answer `429` with `Retry-After` and succeed on retry; a `nextLink` is followed; a sub-request that keeps
  failing returns its status without raising.

### Task 3. Rate limiter and settings

- **New** `src/sharepoint_access/settings.py`: `AccessSettings` and `access_settings()`, read on every call through
  `get_value("sharepoint", "access", <key>)`: `rate_limit_ru_per_minute` (default 1,000, clamp 60–100,000),
  `refresh_interval_hours` (default 2, clamp 1–24), `max_age_hours` (default 24, clamp 1–72);
  `validate_access_patch(prospective) -> list[str]` (ranges; refresh interval below the staleness limit).
- `app/api/admin.py`: `_KNOWN_FIELDS["sharepoint"]["access"]` (`kind: object`, three `int` fields with hints);
  `_validate_sharepoint_section` calls `validate_access_patch` on the prospective config (422
  `sharepoint_access_invalid`). `app/api/server_config_layout.py` labels; `config/instance.yaml.example` commented
  block.
- **New** `connectors/sharepoint/access/rate_limit.py`: `ru_cost(method, url)` (`/permissions` 5, delta and list
  pages 2, `$batch` = 5 per sub-request, others 1); `ResourceUnitLimiter(tenant_id, client_id)`:
  - `acquire(units)` waits until the minute window has room: counter
    `coordination().incr(f"sp-ru:{tenant}:{client}:{minute}", amount=units, ttl_s=120)`;
  - `on_throttle(retry_after_s)`: `kv_set(f"sp-ru-pause:{tenant}:{client}", now + retry_after_s)` and
    `kv_set(f"sp-ru-throttled:{tenant}:{client}", now)`; `acquire` first waits out a pause set by any process;
  - budget = `rate × factor(now − last_throttled)` (0.5 within the first minute after a `429`, back to 1.0 linearly
    over 10 minutes), computed on read, so there is no read-modify-write across processes.
  - Across processes on Redis; per process on the in-memory backend (a single-process instance), stated in the user
    docs. The reserve for ACL work against content work comes with slice 5, when content work first uses the limiter
    (deviation 7).
- **Test** (non-obvious logic): `tests/test_sharepoint_rate_limit.py`, memory backend and a fake clock — a burst
  above the budget waits for the next window; a pause set by `on_throttle` blocks a second limiter instance; the
  budget recovers after a `429`.

### Task 4. SharePoint REST client and principal mapper

- **New** `connectors/sharepoint/sp_rest.py`: `SpRest(http, site_web_url)`; certificate token for
  `https://<host>/.default` (a client-secret connection raises `SpRestUnavailable("certificate_required")`);
  `Accept: application/json;odata=nometadata`. Calls: `site_groups()`
  (`_api/web/sitegroups?$select=Id,Title,OnlyAllowMembersViewMembership`), `group_members(group_id)`
  (`_api/web/sitegroups({id})/users?$select=Id,LoginName,PrincipalType,AadObjectId`; `403` → `Forbidden`, no raise),
  `role_definitions()` (`_api/web/roledefinitions?$select=Name,BasePermissions,RoleTypeKind,Hidden`).
- **New** `connectors/sharepoint/access/principals.py`, a pure function over the entries only, exactly the table of
  design §3.2 (v6/v7): `map_permissions(entries, *, tenant_id, site_id) -> MappedAcl(principals, exclusions,
  has_direct_entry)`:
  - `grantedToV2.user.id` (incl. the site-admin `owner` entry, N2) → `entra_user`; `grantedToV2.group.id` →
    `entra_group`; `grantedToV2.siteGroup.id` → `sp_site_group` (always written; whether its members are readable is
    the site-group snapshot's business);
  - `siteUser` with the Everyone claim → `tenant_all`, the `spo-grid-all-users/<tid>` claim → `tenant_members`, a
    `…federateddirectoryclaimprovider|<gid>_o` claim → `m365_group_owners`;
  - `application` → nothing, no exclusion; a link with scope `organization` or `anonymous` → nothing, plus an
    exclusion `redeemed_link` with the redeemer ids when `grantedToIdentitiesV2` lists people (N1); a link with scope
    `users` → each `grantedToIdentitiesV2[].user.id` as `entra_user`;
  - roles: only `read`, `write`, `owner` grant; any other role list → exclusion `unknown_role` (N9; custom levels are
    flagged per site by task 6, plan §1);
  - anything else → exclusion `unmapped_shape` (N9);
  - `has_direct_entry` = any entry without the `inheritedFrom` **key** (key presence, design §3.3).
  - `map_site_group_members(users, tenant_id)`: `PrincipalType` 1 with `AadObjectId.NameId` → `entra_user`; 4 with a
    `c:0t.c|tenant|<gid>` or `c:0o.c|federateddirectoryclaimprovider|<gid>` login → `entra_group` (`<gid>_o` →
    `m365_group_owners`); the two Everyone claims → `tenant_all` / `tenant_members`; anything else skipped and logged.
- **Test** (data transform): `tests/test_sharepoint_principals.py`, one table-driven test over every row of design
  §3.2 plus the site-group member shapes, inputs from the validation's saved `/permissions` shapes, scrubbed of names
  and ids, under `tests/fixtures/sharepoint_permissions/`.

### Task 5. The first walk (`sp-acl-walk`)

- **New** `connectors/sharepoint/access/enumerate.py`: `enumerate_drive(http, drive_id, ingested_item_ids) ->
  DriveInventory` — `root/delta?$select=id,parentReference,shared,folder,file,deleted,root&$top=999` with
  `Prefer: hierarchicalsharing, deltashowsharingchanges, deltashowremovedasdeleted, deltatraversepermissiongaps`;
  keeps folders' parents, the ids of rows with `shared`, parents of files whose id is in `ingested_item_ids`, and the
  root id; rows deduplicated by id; the root row must carry `shared`, else `EnumerationInvalid` (positive control).
- **New** `connectors/sharepoint/access/ancestry.py`: `AncestryIndex(inventory)`, `nearest_acl_root(item_id,
  roots)` — a pure lookup; an unresolved chain answers `None` (the file stays unbound). A full drive enumeration lists
  every folder, so no Graph fallback is needed here; the fallback and the replacement of `change_scope._AncestryWalker`
  and `crawler._item_left_the_collection` come with slice 5, which changes their callers (deviation 2).
- **New** `connectors/sharepoint/access/bind_plan.py`: pure `plan_bindings(inventory, acl_roots, ingested) ->
  (sets_tree, bindings, orphan_root_ids)`; `acl_roots` = the drive root plus every `shared` row whose `/permissions`
  has a direct entry; `sets_tree` gives each root its nearest ancestor root (drive root: none); `ingested` maps item id
  → corpus file ids (every corpus file sharing the stable id in the connection's collections).
- **New** `connectors/sharepoint/access/walk.py`: `run_walk(connection_id, drive_id)`:
  1. drive's `siteId`/`webUrl` from Graph (`GET /drives/{id}?$select=id,webUrl,sharePointIds`), `ensure_drive`,
     `acquire_drive_lease` → epoch;
  2. `content_cursor` (plain `root/delta?token=latest`) and `acl_cursor` (same with the four `Prefer` values) taken
     **before** the enumeration, held in memory;
  3. `enumerate_drive` with the ingested item ids of the connection (`corpus_file_sources` of its scope and zone
     collections, loaded once; a `sharepoint` file without an anchor is never matched and stays unbound, counted on
     the status page);
  4. `/permissions` of every `shared` row through `batch_get`; `map_permissions` per root;
  5. `plan_bindings`, then one `commit_walk` with the `WalkResult` (sets, mapped ACLs, failed reads, bindings, seen
     item ids, cursors, stats);
  6. for every set version in the `CommitReport`, one log line per exclusion (N9: site id, drive id, item id,
     permission id, entry kind, principal, reason; N1: plus link scope and redeemer ids);
  7. afterwards enqueue `sp-membership-refresh` for the connection (site groups and role definitions of the site).
  An exception → `fail_walk` (fenced); the last complete data stays. `LeaseLost` ends the job without retry.
- **Job kind** `sp-acl-walk` in `app/worker/kinds_sharepoint_access.py`, registered in `app/worker/kinds.py`: light
  lane, heartbeat-protected lease, `retry_in_seconds=None`, idempotency key `sp-acl-walk:{connection_id}:{drive_id}`,
  `JOB_POSTURE` `job.run`; the sync handler runs the async walk with `asyncio.run`. A crashed walk is started again by
  the admin; there is no partial resume.
- **Which drives:** `drives_for_connection(connection)` in `connectors/sharepoint/drive_paths.py` beside `scope_kind`:
  drive scopes → the drive; folder scopes → their `drive_id`; site scopes → the site's document libraries.
- **Started only by an admin** (task 8). No scheduler row for walks in this slice (deviation 3).
- **Test** (non-obvious logic): `tests/test_sharepoint_bind_plan.py` (pure: a drive with root, a unique folder, a
  unique file under an inheriting folder, an inheriting file, an unlisted bound file → sets tree, bindings, orphans)
  and `tests/db_pg/test_sharepoint_walk_pg.py` against a fake Graph (one end-to-end walk; a missing `shared` on the
  root fails the walk and keeps the earlier data; a second walk with one principal removed bumps exactly that set's
  version).

### Task 6. Membership snapshots (`sp-membership-refresh`)

- **New** `connectors/sharepoint/access/memberships.py`:
  - `refresh_user(http, user)`: Graph `GET /users/{oid}?$select=id,accountEnabled,userType`,
    `/users/{oid}/transitiveMemberOf/microsoft.graph.group?$select=id`,
    `/users/{oid}/ownedObjects/microsoft.graph.group?$select=id` (all pages; any failure →
    `record_user_attempt_failed`, the complete snapshot stays); members: `entra_user` (the oid itself),
    `entra_group` per transitive group, `m365_group_owners` per owned group, and, for an enabled `Member` account,
    `tenant_members` and `tenant_all` (guests get neither: the tenant setting that gives guests the Everyone claim is
    not read in this slice, which fails closed, design §3.2); `account_enabled` and `user_type` on the row; ids only,
    lower-cased (design §6). A disabled account is stored with no members.
  - `refresh_site(http, connection_id, site_id, web_url)`: every site group's members through `sp_rest` (`403` →
    `forbidden`, no members; one log line per ACL principal naming that group, with the ids the N9 line needs, the
    first time it turns `forbidden`), role definitions → `levels_without_open_items` (custom levels: `RoleTypeKind =
    0`, not hidden, with `ViewListItems` and without `OpenItems`), and the site policy row with `status='unknown'`
    (deviation 5).
- **Job kind** `sp-membership-refresh` (payload `{connection_id}`, key `sp-membership-refresh:{connection_id}`):
  refreshes the connection's sites, then every user returned by `users_due(tenant, older_than=refresh_interval)` —
  users with an Entra OIDC `user_external_identities` row in the connection's tenant and no snapshot or an older one.
  One shape, no fan-out mode.
- **Self-chaining, no scheduler row** (as built, sp-acl-impl-lead's call): a completed walk enqueues
  `sp-membership-refresh` for its connection; every run returns `Deferred(+15 min)`, so the same job (same id and key)
  re-queues itself and the chain cannot double. A newly bound user gets a snapshot within 15 minutes, every snapshot is
  renewed every `refresh_interval_hours`, and `sso.py` gets no SharePoint code. An admin's *refresh memberships now*
  runs a one-shot job (`once: true`, its own key). A broken chain (worker crash) is repaired by slice 5's recovery
  dispatcher; until then the admin re-runs the walk or the one-shot refresh.
- **Test** (data transform, atomicity): `tests/db_pg/test_sharepoint_memberships_pg.py` with a fake Graph and fake
  SharePoint REST — a complete snapshot replaces the old one; a failed second page keeps the old generation and marks
  the attempt `failed`; a `403` group is `forbidden` with no members; a disabled account has no members; a guest has no
  tenant claim.

### Task 7. Identity hardening

- `app/auth/providers/sso.py:396-424`: a sign-in whose email maps to a user already bound to another tenant **of the
  same `provider_type`** is **refused** (as built, sp-acl-impl-lead's call: a change of protocol, e.g. Okta to Entra,
  keeps today's replace; only the generic SSO provider binds identities, Google/Keboola/email/`microsoft` never do) with `sso_identity_conflict` (the existing code, no new login copy) and
  an audit row `sso.identity.conflict` (new catalog entry); nothing is replaced. `preview_binding` (`:475`) mirrors it.
- **Relink** = `POST /api/users/{user_id}/identity-relink` in `app/api/users.py` (`require_admin`): unlinks the
  binding, drops the user's membership snapshot, audit `user.identity_relink` through `log_safe`, posture in
  `src/audit_posture.py`. The next Entra sign-in binds afresh. The existing `DELETE /api/admin/sso/identities/{user_id}`
  also drops the snapshot. CLI `agnes admin relink-identity <email>` (`cli/commands/admin.py`, next to `deactivate`).
  Triple-surface `_EXEMPT` under *admin credential-provisioning writes*.
- **Test** (security property): extend the owning test of `bind_external_identity` with the cross-tenant refusal;
  extend the users-route test with "relink drops binding and snapshot".

### Task 8. Connection access status (API, CLI, page)

- **New** `app/api/admin_sharepoint_access.py` (router `/api/admin/sharepoint`, `require_admin`, the same
  `sharepoint.enabled` dependency as `admin_sharepoint.py`), registered in `app/main.py`:
  - `GET /connections/{id}/access`: per drive the walk status, `delta_synced_at`, last stats and error; ACL Sets by
    status; files bound / unverified; ignored entries (N9: exclusions plus hidden-membership principals); files with
    redeemed organization links and distinct redeemers (N1); site groups `ok`/`forbidden`/`error`; sites with custom
    levels without "Open Items"; membership snapshots complete / failed / older than `max_age_hours`; readiness:
    `classification_pending()`, every drive walked and fresh, and the `sharepoint` files with no binding (slice 1's
    unanchored files among them; they stay hidden in `document` mode).
  - `POST /connections/{id}/access/walk` (`202`, job ids), `POST /connections/{id}/access/membership-refresh`.
  - `POST /connections/{id}/access/consent-check`: live read-only probes, each `ok` or its status — Graph site read,
    Graph `/permissions` on the drive root, Graph `transitiveMemberOf` of a bound user (skipped when none), SharePoint
    REST `sitegroups`. Not stored.
  - Audit posture for all four; catalog entries `sharepoint.access_walk_requested`,
    `sharepoint.membership_refresh_requested`; the GETs `read` posture.
  - CLI `agnes admin sharepoint access status|walk|membership-refresh|consent-check` in a new
    `cli/commands/admin_sharepoint_access.py`, registered into the existing `agnes admin sharepoint` group. MCP:
    `_EXEMPT` under *operator security-posture diagnostics* for status and consent check; the two triggers like the
    existing `…/acl-sync` trigger (`_EXEMPT`, admin job trigger). `docs/api-reference.md`; OpenAPI snapshot.
- **Page:** a *Document permissions* drawer and two buttons (*Read permissions now*, *Check consent*) in the Access
  panel of `app/web/static/js/admin/data_sources_page.js` (as built: `.claude/rules/frontend-mirrors.md` forbids a new
  global JS file), existing helpers and `ds.*` classes, no new CSS.
- PG-only routes go into `_PG_ONLY_ROUTE_EXEMPTIONS` of `tests/db_pg/test_get_status_parity_sweep.py` and
  `test_mutation_status_parity_sweep.py`; otherwise verified end to end (task 10).

### Task 9. Docs, changelog, glossary, C4

- `changelog.d/sharepoint-permission-store.md` (`### Added`: permission walk, membership snapshots, connection
  status, consent check; `### Changed`: a Microsoft sign-in bound to another tenant is refused instead of replacing the
  link; an admin relinks).
- `app/user_docs/admin-guide.md`: *SharePoint document permissions* — what the walk reads, the consent (O2), the
  three settings, the status numbers (N1, N9), relink, the limiter on single-process vs Redis instances, and that
  reads do not use any of it yet.
- `GLOSSARY.md`: drop *(not built yet)* from **ACL Set** and **ACL Binding**; add **Membership Snapshot** and
  **Permission Walk** (`agnes-domain-language`).
- `docs/on-prem-deployment.md` Appendix A: SharePoint REST (`<tenant>.sharepoint.com`) as an outbound destination.
- `docs/c4/`: worker component *SharePoint permission store* (walk, membership refresh) with relationships to
  SharePoint (Graph, SharePoint REST), Entra (Graph directory) and app state; `apiSharepointAccess` description
  updated; `python3 scripts/c4.py generate`.

### Task 10. End-to-end check (done-when), evidence on the PR

Environment: local instance from this branch, its own Postgres database and `DATA_DIR` (`.scratch/e2e/start-agnes.sh`,
the validation pattern), worker lanes `light,extraction`.

Needed from `sharepoint-admin-of-testing-instance` (asked once the plan is agreed): an app with exactly the O2
consent (Graph `Sites.Selected` + SharePoint `Sites.Selected` + Graph `User.Read.All`; `research-delta-spboth` has
these) granted site role `read` on `mirror-a`; the fixture in its inventory state; the personas' Entra object ids (their
`user_external_identities` rows are created from them on the local instance, `p-nosso` gets none); `p-link`'s
redemption of `B/linked.docx`'s organization link and the hidden-membership site group on `C/c-notes.docx` (S27, S28
data part); later, with no walk running, removal of `e2e-p-direct` from `A/unique.xlsx`.

1. Connection with the O2 app, scopes `A/`, `B/`, `C/`, crawl the fixture, slice 1 classification finished.
2. Consent check → all four `ok`. Post the answer.
3. Start the walk; time it (target about 45 min); status afterwards: 472 ACL Sets `ok` (471 until `C/c-notes.docx` got unique permissions for S28 on 2026-10-12), 0 `partial`; `walk_stats`
   (pages, rows, candidates, sub-request `429` share below 5 %, no job failure from them).
4. Bindings: SQL over `sp_file_bindings` ⋈ `sp_acl_sets` for the fixture files equals the inventory (`B/*` → the `B/`
   root, `A/unique.xlsx` → its own root, `B/linked.docx` → its own root, the rest → the drive root); `p-link`'s oid is
   not among the principals of `B/linked.docx`'s set.
5. Snapshots: after `sp-membership-refresh`, a script in `.scratch/e2e/` compares each persona's snapshot with Graph
   `transitiveMemberOf` and with the site Members group read through SharePoint REST → equal for all eight
   (`p-disabled` disabled with no members, `p-nosso` no snapshot).
6. N1 / N9: the status counts one file with a redeemed link and one redeemer, and one ignored entry (the hidden group);
   the two log lines with their ids. Post them.
7. With no walk running, `e2e-p-direct` is removed from `A/unique.xlsx`; the next walk changes exactly that set's
   version (SQL before/after).
8. Reads unchanged: `scripts/leak_matrix.py` with the SharePoint profile equals slice 1's outputs in `collection` mode
   and in `document` mode (zero SharePoint rows except the `surface=all` admin); `EXPLAIN` of chunk search unchanged.
9. A bind from another tenant (the bind function called on the local instance) is refused; `agnes admin
   relink-identity` drops the binding and the snapshot.

Plan task 10 (consent check on the customer's tenant from a staging instance) is not part of this PR; it is listed as
a follow-up for sp-acl-impl-lead.

## Customer instance impact (for the PR description)

| Effect | Verdict |
|---|---|
| Migration 0280 | no change (new empty tables, no backfill, no existing table rewritten) |
| New jobs | no change: `sp-acl-walk` runs only when an admin starts it; `sp-membership-refresh` has no scheduler row until a walk completed |
| Crawler, webhook, ACL sync | no change (no edits to `crawler.py`, `acl_sync.py`, `change_scope.py`, `sharepoint_webhooks.py`) |
| Reads, query plans, counts, labels | no change (nothing reads the new tables) |
| Server config | **change**: three new `sharepoint.access` keys in `/admin/server-config` (defaults, unused until a walk) |
| Connection page | **change**: a *Document permissions* panel on SharePoint connections, saying no walk has run |
| Admin API and CLI | **change**: new admin-only routes (`/api/admin/sharepoint/connections/{id}/access*`, `/api/users/{id}/identity-relink`) and CLI commands |
| SSO sign-in | **change**, edge case: a user whose stored Entra link is from another tenant or provider is refused instead of silently relinked; on a single-tenant instance it does not fire |
| Admin unlink | no change in effect (it also drops a snapshot, and none exist) |

## Deviations from the programme plan (to agree with sp-acl-impl-lead before build)

1. **Repositories in `src/repositories/sharepoint_acl_pg.py` and `sharepoint_memberships_pg.py`**, not in
   `connectors/sharepoint/access/bindings.py` and `memberships.py` as §2a names: one tuple in the slice 1 guard swaps
   the two paths, so four files still name `sp_*` tables, and `connectors/sharepoint/access/` keeps only logic.
2. **No Graph fallback in `ancestry.py` yet, and the old walkers stay**: `change_scope._AncestryWalker` and
   `crawler._item_left_the_collection` serve the live webhook and crawler; slice 5 changes those callers anyway.
3. **Walks are started by an admin only, and membership refresh waits for a completed walk**, so nothing runs on the
   customer instance before someone starts it (and before its consent exists). Background re-enumeration is slice 5.
4. **A separate transport for the access package** (`connectors/sharepoint/access/http.py`), not a reuse of
   `crawler.GraphTransport`: that class is tied to the crawl (`CrawlStats`, crawl errors, Graph-only host check) and
   lives in the frozen 9.8k-line crawler. Slice 5 moves content work onto the new transport and the limiter.
5. **Site policies:** the table and the role-definition flag are written; restricted site access is stored as
   `status='unknown'`, because it cannot be read app-only with `read` (design §6, §9). The design says an unknown
   status hides the site (§3.4). Built as written in slice 3, that hides every SharePoint file on a tenant whose policy
   cannot be read — the first customer's case. Flagged now so the product owner decides before slice 3. The admin
   confirmation of a custom level without "Open Items" (plan §1) belongs with the predicate (slice 3); this slice reads
   and shows the flag.
6. **N1 and N9 as rows** (`sp_acl_entry_exclusions`) plus a join for hidden-membership groups, not counters, so the
   counts can be recomputed and debugged; log lines once per set version (and once when a group turns `forbidden`).
7. **Rate limiter**: fixed budget with a shared pause and a decay after `429`; the reserve for ACL work against content
   work comes with slice 5 (no content caller yet). `reconcile_interval_hours` also waits for slice 5.
8. **The mapper follows the design table strictly**: a `siteUser` with an M365 *members* claim or a bare user login is
   `unmapped_shape` (grants nobody, counted), not guessed.
9. **Relink** is `POST /api/users/{id}/identity-relink` with the flat CLI `agnes admin relink-identity` (there is no
   `agnes admin user` group).
10. **First-sign-in refresh comes from the self-chaining 15-minute refresh** over users without a fresh snapshot, not
    from a hook in the SSO sign-in or a scheduler row, so `sso.py` gets no SharePoint code and nothing runs before a
    walk.
11. **The Entra binding on `ReadScope` moves to slice 3** with its first reader (the slice 1 plan named it for
    slice 2); this slice does not touch `scope.py`.
12. **No partial resume** of a walk after a worker crash.

## Risks

- **Memory of the walk:** folders' parents (about 190 k on mirror-a) plus ingested files are kept in memory, not the
  1.16 M files; measured during the e2e run. `commit_walk` writes 472 sets and the bindings in one transaction.
- **Graph `read`-consent drift** (design §6 caveat): `/permissions` under `read` is observed, not documented. The
  consent check shows it; a narrowed answer makes sets `partial` (fail closed once slice 3 reads them).
- **Job lease for 45 minutes:** the heartbeat extends a 300 s lease; a lost lease makes `commit_walk` refuse.
- **Stacking on slice 1:** merged, never rebased; the guard allow-list edit (deviation 1) touches a slice 1 file.
