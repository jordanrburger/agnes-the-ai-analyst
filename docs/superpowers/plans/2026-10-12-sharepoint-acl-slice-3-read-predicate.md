# SharePoint document-level access, slice 3: read predicate on search and collections — build plan

Issue #4179 (SharePoint document-level access slice 3: predicate on search and collections), parent #3787, Linear
TEAG-90. Programme plan: `docs/superpowers/plans/2026-10-11-sharepoint-document-level-access.md` → *Slice 3*, §2,
§2a. Design v7 §3.4, §3.5, §3.6, §3.7, §4; §0.1 decisions are binding. Stacked on slice 2 (#4178, PR #4228,
branch `4178-sp-acl-slice-2`) and slice 1 (#4177, PR #4216); merged in, never rebased. Line numbers are from the
slice 2 head `2e165986c6`.

**Goal.** In `document` mode a SharePoint-origin file, its chunks and its claims are readable when the file's
binding is verified, points at an ACL Set the reader is granted on, the drive and the set are fresh, and the site
passes its site conditions. Collections with no readable document disappear for that reader, and counts count
readable documents only (D13). `collection` mode does not change at all.

**Alembic revision:** none. `0281_sharepoint_read_predicate` was reserved for a site confirmation that the product
owner's decision on task 6 made unnecessary. The covering index already exists (`ix_sp_file_bindings_verified_set`,
0280), so programme-plan task 3 needs no migration either.

## What the code looks like today (findings that shape the tasks)

1. **The SharePoint part of `ReadScope` sits in five places** (`src/sharepoint_access/scope.py`): `file_visible`
   (:274), `readable_chunks` (:217, the `_NON_SHAREPOINT_FILE_IDS` subquery), `revealed_claim_visible` (:234, used by
   `_claim_rule` for every claim), `sp_allows_file` (:279, per id in Python) and `alias_visible` (:253, hides an
   alias whose collection holds any SharePoint file). All are `TRUE` unless `sp_active` (`sp_enforced and not
   bypass`). Replacing the first four changes every converted text surface at once.
2. **The text surfaces already go through the scope before every cap:** chunk search body, any-term, filename, count
   and embedding legs (`corpus_chunks_pg.py:519`, `:682-695`, `:769-781`, `:330`, `:354`), file list/count
   (`corpus_files_pg._source` `:156`), `match_filenames` (chat document links, `:308-337`), preview/raw/publish
   (`collections.py:2554` → `sp_allows_file`). Unscoped name lookups (`retrieval.py:933`, `:937`) only resolve ids
   that came from scoped chunks.
3. **Audience tiers on file text (H7)** are collection-level only: `_document_text_visible(caller, collection_id)`
   (`collections.py:2529`) hides text of a collection whose top class the caller does not hold; used by
   collections-search after the cap (`:588-597`), preview, raw, publish. Knowledge search has no tier check at all.
   No `audience` column on files or chunks; `src/audience_classes.py` resolves classes per collection.
4. **D13 is not built.** `GET /api/collections` (`collections.py:372`) lists every accessible collection, with no
   counts. The Library (`app/library_model.py:1625-1637`) lists owned/granted/admin rows; `file_count` is readable-only
   when `sp_active` (`count_by_corpus`, `corpus_files_pg.py:276`), fact counts too. A precedent hides an empty-for-you
   collection in the admin access projection (`app/resource_types.py:993-995`). Other non-admin collection lists:
   `artefact_access.list_candidate_collections` (`:174`), `agent_ingredients.knowledge_sources_for` (`:171`),
   `claude_md._collections_for_user` (`:347`), collection detail `GET /api/collections/{id}` (`:660`), Library detail
   routes in `app/web/router.py` (`:4173`, `:4222`, `:4274`, `:4496`). MCP `collections_list`/`collection_get`
   proxy the REST routes.
5. **Membership data** (slice 2): `sp_membership_snapshots` per user (`completed_at`, `account_enabled`,
   `generation`, members `entra_user`/`entra_group`/`m365_group_owners`/`tenant_*`), site groups in
   `sp_site_group_snapshots` (members are Entra principals, never nested site groups; `forbidden` has none). ACL Sets
   name a site group as `sp_site_group:"{site_id}|{group_id}"`. Nothing computes effective principals yet.
   `sp_drives.completed_gen`/`requested_gen` are never written; `binding_version` is the counter that moves.
6. **Site policies**: every row is `status='unknown'` (restricted access cannot be read with `read` consent; slice 2
   deviation 5); `levels_without_open_items` holds custom levels without "Open Items"; `sp_site_policy_principals` has
   no writer.
7. **Coordination pub/sub** pattern: `app/api/v2_catalog.py:291-314` publishes on a channel, `app/main.py:1075-1105`
   subscribes in the lifespan (`_publish=False` on receipt). The Library `collection_graph_summary` cache
   (`app/web/router.py:3984-4041`, TTL 30 s) adds `scope.cache_key` when `sp_enforced`; `cache_key` is used nowhere
   else.
8. **Guards** (`scripts/syncmap_read_guards.py`): `sp_*` names are allowed in `src/sharepoint_access/predicate.py`
   (already listed) and the two slice 2 repositories; `FROM corpus_files|claims|…` is allowed in `scope.py`, not in
   `predicate.py`. `graph_pg.py`, `crawler.py`, `admin_sharepoint.py`, `facts_extraction.py` may not grow.
9. **Connection page** (`app/web/static/js/admin/data_sources_page.js:1306`, `:1404`): per drive walk status and
   "(not fresh)", one readiness line, and the label "Reads do not use them yet". A scope whose drive was never
   walked has no `sp_drives` row and is not shown at all.

## Tasks

Order: 1, 1b → 2 → 3, 4, 5 in parallel → 6 (after sp-acl-impl-lead gives the behaviour) → 7 → 8.

### Task 1. `src/sharepoint_access/predicate.py` — readable ACL Sets

Three jobs only: principals, readable sets, the SQL fragments. The cache is task 1b.

- `effective_principals(user_id, *, now, max_age) -> Principals(members: tuple[Principal, ...], expires_at,
  empty_reason: str | None)`: one query over `sp_membership_snapshots` ⋈ `user_external_identities` (the binding
  must still exist and name the snapshot's tenant and object id). Empty with a reason when: no row / no identity,
  `completed_at IS NULL`, `now - completed_at > max_age`, `account_enabled IS NOT TRUE`. Members are the current
  generation's rows plus every `sp_site_group:"{site}|{group}"` whose snapshot is `ok`, complete and fresh and lists
  one of the user's principals. `expires_at` is the earliest `completed_at + max_age` of the user snapshot and each
  contributing site-group snapshot (derived freshness = minimum).
- `readable_sp_sets(user_id, *, now) -> ReadableSets(set_ids: tuple[int, ...], digest: str, expires_at)`: the
  sets-first form of design §3.6: `sp_acl_sets s ⋈ sp_drives d`, `s.status='ok'`, `now - s.fetched_at <= max_age`,
  `d.delta_synced_at IS NOT NULL AND now - d.delta_synced_at <= max_age` (a committed walk decides, whatever
  `delta_status` is now; deviation 9), `EXISTS` a principal of the set's current `version` among the
  effective principals (bound as two arrays, `unnest`), and the site passes `site_condition_sql()` (task 6).
  `expires_at` = minimum of the principals' expiry and every included set's and drive's freshness end.
- `file_readable_sql(file_col, sets) -> Sql` and `row_file_readable_sql(file_id_col, sets) -> Sql`: the only
  fragments that name `sp_file_bindings`: `{col} IN (SELECT b.corpus_file_id FROM sp_file_bindings b WHERE
  b.binding_state = 'verified' AND b.acl_set_id = ANY(:rs_sp_sets))` (the covering partial index). Empty sets →
  `FALSE`. `collections_with_readable_sp_file_sql(sets)` for D13 (task 3), driven from the bindings index.
- A reader with no `HumanCaller` (system job with no user, `SessionPrincipal`) reads no SharePoint file.
- **Test** (security property, non-obvious logic): new `tests/db_pg/test_sharepoint_predicate_pg.py`, one seeded
  store, table-driven: direct user grant; grant through an Entra group; through a site group whose member is that
  Entra group; `tenant_members` for a member and not for a guest; disabled account; never-complete and stale user
  snapshot; stale site-group snapshot (that path only); stale drive; a walk running and a failed walk on a fresh
  drive (still readable); stale set; `partial` set; unverified binding; identity unlinked after the snapshot.
  Expected: the readable file ids.

### Task 1b. `src/sharepoint_access/readability_cache.py`

- `readable_sets_for(user_id) -> ReadableSets`: process-local LRU (bounded, e.g. 2,048 entries) keyed by `(user_id,
  max_age)`; an entry lives until `min(now + 60 s, expires_at)`. The 60 s bound is the security limit.
- `invalidate()` clears it; `publish_invalidation()` additionally publishes on coordination channel
  `sp-readability-invalidate` (programme plan: invalidated through pub/sub). The subscriber is registered in the
  `app/main.py` lifespan (the `v2_catalog` cache-invalidate pattern, `CoordinationUnavailable` caught). Publishers
  are the callers, not `src/`: the job handlers in `app/worker/kinds_sharepoint_access.py` after a walk commit and a
  membership refresh, the relink/unlink routes, task 6's confirmation routes.

### Task 2. `ReadScope` uses the predicate (one place)

In `src/sharepoint_access/scope.py`:

- `ReadScope` gains `readable_sets` (`cached_property`, from task 1b, computed once per request and only when
  `sp_active`).
- Two named rules: `file_visible(alias)` = `({alias}.sp_origin <> 'sharepoint' OR {file_readable_sql})` and
  `_row_file_rule(file_id_col)` = `{col} IN (SELECT id FROM corpus_files WHERE sp_origin <> 'sharepoint') OR
  {row_file_readable_sql}` for chunks and claims. `readable_chunks` and `revealed_claim_visible` use the second.
  `sp_allows_file` becomes `SELECT 1 FROM corpus_files f WHERE f.id = :id AND {file_visible('f')}`, so the rule lives
  only in SQL. `bypass` and `collection` mode keep returning `TRUE`, so the emitted SQL in `collection` mode is
  byte-identical to today's.
- **Collection grant for SharePoint files** (deviation 1): a SharePoint file still needs its collection to be
  readable (intersection). The design's "collection grant only when an admin restricted the collection" is expressed
  as: an unrestricted SharePoint collection is granted to `Everyone`.
- **Audience (H7, deviation 2)**: when `sp_active`, `readable_chunks` (text only, not `readable_files`, so lists,
  counts and D13 are not narrowed beyond SharePoint) excludes `text_withheld_collections`: one new function
  `src/audience_classes.py::text_withheld_collection_ids(caller, ids)` (tiered collections whose top class the caller
  does not hold; admin → none), which `_document_text_visible` also calls, so the rule exists once. Collections
  search then gets no post-cap drops in `document` mode; the post-filter at `collections.py:588-597` stays for
  `collection` mode.
- `cache_key` adds `readable_sets.digest` when `sp_active`, so the Library summary cache keys on readability
  (programme plan: "keys on its generation or goes"). A walk that moves bindings without changing the reader's sets
  is seen after the summary cache's 30 s TTL (inside the 60 s bound).
- `alias_visible` is not changed (slice 4: alias provenance by file). Claims follow the file rule through
  `revealed_claim_visible`, so graph claims of readable SharePoint files become visible here; the graph checks (S01,
  S04, aliases, facets) are slice 4's.

### Task 3. D13: collections a reader cannot read from disappear

**One choke point: `ReadScope.accessible_collection_ids`** (structural review). When `sp_active`, the
`cached_property` takes `_unwidened_collection_ids` (for a non-bypass admin, `None` becomes the full id list) and
drops every collection that holds files but no readable file, then adds `extra_corpora` (per-file grants stay). One
query: candidate ids `unnest(:ids)` kept when `EXISTS` a non-SharePoint file, or `EXISTS` a verified binding in the
reader's sets whose file is in it (`collections_with_readable_sp_file_sql`, driven from the bindings index, so a
narrow reader is cheap), or `NOT EXISTS` any file (an empty collection reveals nothing and its owner must still
upload into it). `collection` mode: unchanged (`sp_active` false).

Everything that reads the scope's collection set then gets D13 by itself: `_collection_clause`, `can_read_corpus`,
`cache_key`, every scoped count, the Library routes that take `get_read_scope`. The remaining sites swap
`accessible_collection_ids(user)` for the scope's set (one line each, no new branch):

- `GET /api/collections` (`collections.py:372`, hence MCP `collections_list`) and `_accessible_corpus_ids`
  (`:356`, used by collections search and its hint count, and by `knowledge_search.py:315`);
- `GET /api/collections/{id}` and `/{id}/files`: a read-only dependency `require_collection_read` (collection
  access **and** `scope.can_read_corpus`, 404 like a missing collection), so upload and grant paths keep
  `require_collection_access` untouched; MCP `collection_get` proxies them;
- Library rows in `build_library_model` (`app/library_model.py:1625-1637`: the row filter adds
  `_facts_scope.can_read_corpus`), Library peek/matching-files/detail/facts (`app/web/router.py:4173`, `:4222`,
  `:4274`, `:4496`: `scope.can_read_corpus` next to the existing `can_access_collection`);
- `artefact_access.list_candidate_collections` (`:174`), `agent_ingredients.knowledge_sources_for` (`:171`),
  `claude_md._collections_for_user` (`:347`): they already build `file_count_scope`, which now carries the set;
- `app/resource_types.py:993-995` drops its own copy of the rule and reads the scope.

Known unscoped readers (unchanged, listed so the change size is visible): `retrieval.py:933/937` resolve names only
for ids from scoped chunks; `count_for_corpus` (packaging, slice 6a); the sync manifest (slice 6a).
- **Test** (security property): extend `tests/db_pg/test_sharepoint_read_scope_pg.py` with a D13 case: a reader of
  one file in collection A and none in B sees A with count 1 and not B on the collections list and the Library model;
  `collection` mode lists both.

### Task 4. Text surfaces, end to end

No new code expected beyond tasks 2 and 3 (finding 2); this task proves it and fixes any gap in place:
knowledge search (all legs; MCP `knowledge_search` proxies REST), collections search, collection detail, file list
and count, preview, raw, publish, chat document links (`match_filenames`; per-file grants keep `file_visible`).
`scripts/leak_matrix.py`'s SharePoint profile gets the `document` expectations of the inventory (task 7 step 1).

### Task 5. Readiness on the connection page

- `app/api/admin_sharepoint_access.py` `GET …/access`: each drive row gets `ready` (`delta_synced_at` set and within `max_age`);
  scopes whose drive has no `sp_drives` row are listed as `not walked` (folder and drive scopes carry the drive id;
  a site scope with no walked drive shows as one `not walked` row); readiness adds
  `files_hidden_not_ready` (SharePoint files whose binding is missing, unverified, or on a drive or set that is not
  fresh; a new `sharepoint_acl_pg.hidden_file_count(connection_id, max_age)`) and keeps `unbound_sharepoint_files`.
- `data_sources_page.js`: per drive *ready* / *not ready* (with the reason), the not-walked scopes, the hidden-files
  count; the label "Reads do not use them yet" becomes "In the document read model only files on ready drives are
  shown". Existing helpers and `ds.*` classes only.
- CLI `agnes admin sharepoint access status` prints the new fields; `docs/api-reference.md`.

### Task 6. Site conditions (decided by the product owner, 2026-10-12, through sp-acl-impl-lead)

As built: an unread site policy (`status` other than `ok`, or no row) counts as **not restricted**; a policy read as
`ok` that restricts the site is applied (§3.6 principal rules). No admin confirmation, no storage, no migration
(`0281` not used). Warnings where an admin picks SharePoint scopes (scope step of the connection wizard) and next to
the `read_model` switch in `/admin/server-config` (help, option label, `_KNOWN_FIELDS` hint, switch description):
Agnes does not enforce restricted site access or restricted content discovery; confirm with the tenant's IT that
neither is used before the switch. Admin guide, design §3.4 / D15 and programme plan §6 step 4 updated. Custom
permission levels without "Open Items" (product owner, 2026-10-13, option B): the same treatment. The site is not
hidden; the connection panel, the wizard scope step and the `read_model` help, hint and switch description warn that
Graph may report such a level as `read` and its holders may then read the content. Programme plan §1 and §6 step 4
and design §3.4 / §9 updated. No storage, audit, migration or CLI.

### Task 7. Docs, changelog, glossary, C4

- `changelog.d/sharepoint-read-predicate.md` (`### Added`: the document read model now reads SharePoint permissions
  for search and collections; collections without a readable document are hidden in that mode; readiness on the
  connection page; site confirmation if task 6).
- `app/user_docs/admin-guide.md` *SharePoint read model* and *SharePoint document permissions*: what `document` mode
  now shows, the Everyone-grant rule for unrestricted SharePoint collections, readiness, site confirmation, that graph
  entities and Library facets follow in a later release.
- `GLOSSARY.md`: **Effective Principals**, **Readable ACL Set** if user-visible (`agnes-domain-language`).
- `docs/c4/`: `src/sharepoint_access` component now uses the permission store; `python3 scripts/c4.py generate`.

### Task 8. End-to-end check (done-when), evidence on the PR

Environment: local instance from this branch, own Postgres database and `DATA_DIR` (`.scratch/e2e/start-agnes.sh`),
the slice 2 connection with the O2 app, the fixture crawled, classification finished, slice 2's walk and membership
refresh completed; personas as Agnes users with `user_external_identities` rows (`p-nosso` without); collections A,
B, C granted to `Everyone` (deviation 1); one non-SharePoint upload.

1. `scripts/leak_matrix.py` with the SharePoint profile, `document` expectations from the inventory: `p-full` A, B,
   C files except `A/unique.xlsx`; `p-a-only` `A/*` except `unique.xlsx` and `C/*`; `p-direct` only
   `A/unique.xlsx`; `p-link` none (S07); `p-none`, `p-nosso` (F01), `p-disabled` (disabled account) none;
   `p-admin` browser session everything, `p-admin` `surface=stack` PAT none (S08 text). Probes: knowledge search,
   collections search, file list and count, preview, raw, chat document links (S03, S06, S21). Output posted.
2. D13: per persona `GET /api/collections` and the Library (`/api/library`) list only collections with a readable
   document (or no file at all), and file counts equal the inventory (`p-a-only`: A 3, C 1, no B; `p-direct`: A 1
   only; `p-none`: no SharePoint collection).
3. `collection` mode on the same instance: leak matrix equals slice 2's `collection` output (no change).
4. Not-ready drive: a second scope whose drive has not been walked; the connection page shows it *not ready* and its
   files are hidden for every non-bypass persona in `document` mode (screenshot plus API).
5. Freshness: set `max_age_hours` to 1 and back-date the drive's `delta_synced_at` by SQL; the files disappear within
   60 s without a restart.
6. Latency: rebuild the validation's benchmark database (`sp_bench`, mirror-a shape, about 2.9 M chunks, script from
   `knowledge-graph-ACL/.scratch/validation/scripts/b1_prepare.py`, loaded into the Alembic-head schema) in my own database;
   time `retrieval.search_with_meta` for a common term in `collection` mode (today) and in `document` mode for a
   broad (member) and a narrow (`p-direct`-like) reader; expect ≤ 2×. Production scale (12.7 M) is re-measured on the
   customer's data before the switch (programme plan). Database dropped afterwards.
7. `EXPLAIN` of chunk search in `collection` mode before and after the branch: same plan.
8. Site conditions (task 6): unconfirmed site → everything hidden; confirmed → step 1 holds.

## Customer instance impact (for the PR description)

| Effect | Verdict |
|---|---|
| Reads, query plans, counts, collection lists, labels in `collection` mode | no change (every new branch is under `sp_active`) |
| Migration | none (0281 not used) |
| Jobs | no change (no new job; the walk and refresh publish an invalidation, nobody reads it in `collection` mode) |
| Connection page | **change**: readiness per drive and the not-walked scopes in the *Document permissions* drawer |
| Admin API and CLI | **change**: new readiness fields; confirmation routes and commands (task 6) |
| Coordination | **change**: one new pub/sub channel subscribed at start-up (no messages until a walk runs) |
| Postgres settings | no change in `collection` mode; at the switch to `document`, search raises `work_mem` to 16 MB locally |

## Deviations from the programme plan (to agree with sp-acl-impl-lead before build)

1. **SharePoint files keep the collection grant (intersection).** Design §3.6 says a SharePoint file needs the
   collection grant only when an admin restricted the collection; no such "restricted" flag exists. Built as: always
   needed, and an unrestricted SharePoint collection is granted to `Everyone`. Narrower, never wider, no new concept;
   on the customer instance every user already reads every ingested document. The e2e grants A, B, C to `Everyone`.
2. **H7 (audience tiers in knowledge search) only in `document` mode.** Doing it in `collection` mode changes search
   results on the customer instance (if it uses audience classes), which the slice rule forbids. It lands with the
   switch.
3. **Readable sets are computed first and bound as an array** (`acl_set_id = ANY(:rs_sp_sets)`) instead of a SQL
   function `readable_sp_sets(:user)`: one query per reader per minute, the per-file SQL stays one indexed `IN`, and
   the cache holds the result. Same shape as the validation's sets-first benchmark.
4. **The cache is cleared whole on any invalidation**, keyed by user and `max_age`, entry life `min(60 s, earliest
   input expiry)`; not keyed by snapshot generation and binding version (those change only together with an
   invalidation). Its own module (`readability_cache.py`); publishers are the `app/` callers.
5. **Graph claims follow the file rule from this slice** (the scope is one place); aliases, facets and entity
   existence stay slice 4's. Graph probes are not part of this slice's check.
6. **D13 keeps empty collections visible** (no file at all): needed so an owner can upload into a new collection;
   reveals no document.
7. **Latency measured at mirror-a shape (2.9 M chunks), not 12.7 M**: the production-scale database was dropped
   (13 GB); the programme plan already re-measures on the customer's data before the switch.
8. **`agnes pull` / `knowledge.duckdb`** stay as today (slice 6a), so H7 there is not in this slice.
9. **Drive freshness is `delta_synced_at` only** (agreed with sp-acl-impl-lead and slice 5, 2026-10-12): ready =
   a walk has committed (`delta_synced_at IS NOT NULL`), fresh = within `max_age`. `delta_status` is not read, so a
   running or failed re-walk (slice 2 writes `running`/`failed`) does not hide a drive, as v7 requires.
10. **D13 lives in `ReadScope.accessible_collection_ids`**, not in a helper called at each list surface; the
    collection detail routes get a read-only dependency so write paths are untouched.

11. **Query shape is chosen per reader** (found at mirror-a scale, 2.9 M chunks; the plain `IN … OR IN …` form ran
    for more than 10 minutes because a 650 k-row subplan cannot be hashed). When the reader's readable file ids (their
    non-SharePoint files in readable collections plus files bound to a readable ACL Set) number at most
    `MAX_FILE_ID_ARRAY` (100 000), they are loaded once per request and bound as an array, so Postgres combines the
    full-text bitmap with the `file_id` index. Above that, the relation is a `UNION ALL` of a semi-join on
    `sp_file_bindings.acl_set_id = ANY(:sets)` (covering index) and the reader's non-SharePoint file ids (disjoint).
    Claims and single-file checks use a per-row `EXISTS`. Numbers on the PR.
12. **Search raises `work_mem` to 16 MB locally in `document` mode** (`SET LOCAL` through `set_config`, only when the
    server value is lower; agreed with sp-acl-impl-lead): on stock Postgres (4 MB) readers above the id cap took
    12–17 s. `collection` mode sends nothing extra. `docs/on-prem-deployment.md` says so.

## Risks

- **Array size for a broad reader**: hundreds of set ids (471 on mirror-a). Bound once; measured in step 6.
- **First request after invalidation** recomputes sets (one query); measured in step 6.
- **Slice 5 not built yet**: walks are admin-started, so 24 h after the last walk every drive is stale and `document`
  mode hides everything. Expected; `document` is not switched on before slice 7.
