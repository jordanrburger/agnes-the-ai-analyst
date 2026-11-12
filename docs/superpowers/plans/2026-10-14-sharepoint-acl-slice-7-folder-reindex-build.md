# Slice 7 (Folder Reindex): build plan

Issue #4184 (SharePoint document-level access, slice 7: Folder Reindex). Spec: "Slice 7" of
`2026-10-11-sharepoint-document-level-access.md`, its §2 and §2a, design v7 (O4(b), D13, §5.3 "writers without the
drive lease"). Branch `4184-sp-acl-slice-7`, base `5abb491d47`. No migration.

This plan takes over an uncommitted Codex draft in the same worktree. Each step says what the draft already does,
what is kept, and what changes.

## Decisions taken over from the draft, and the ones changed

| Topic | Draft | This plan | Why |
|---|---|---|---|
| Who may start | `ReadScope.can_open_folder` + `folders.can_open_resolved_folder` (DB ancestry, Graph `parentReference` for unseen folders) | keep the rule; one entry point: `ReadScope.can_open_folder(...)` is async and does the whole check | the draft splits the mode check over two modules and reads the ancestry twice |
| Race between a new verifier and the content write (review P1) | pre-invalidate, ingest, post-invalidate, plus a PG advisory lock that makes walk and `sp-delta` commits raise `LeaseLost` while a reindex runs | drop the lock; before the write **delete** the binding row (hidden, verifier cannot see it), after the write insert `unverified` in batches with one drive bump; keep the verifier fence `b.binding_version <= :read_version` | see "Why no lock" below; the lock would also abort `sp-delta`/walk pages on the customer instance while a reindex runs |
| Scope optional (review P2) | already required on `resolve_folder`, `resolve_link`, `run_folder_reindex`; worker builds it | keep; check every caller and test passes it | — |
| Collection mode (lead direction) | `ReadScope.folder_result_projection` keeps `path` and the recorded counters in `collection` mode | keep, simplify | one central projection, as the lead asked |
| Which files go `unverified` | every ingested file, plus renamed and failed ones | files written as new or changed, renamed/moved ones, and failed ones that already had a row; `unchanged` files keep their binding | an unchanged file's binding is still right; invalidating it would hide a readable file for no reason |
| Drive not walked yet | `invalidate_reindexed_file` does `.one()` on `sp_drives` and fails the job | no drive row: write nothing (the file has no binding and stays hidden, fail closed) | a reindex must not fail on a drive the walk has not reached |
| Crawler change | `ingestor=` parameter + moved `_ConcurrencyGovernor` line | keep only the `ingestor=` parameter; net 0 lines in `crawler.py` (§2a size check) | the governor move is churn |
| `_verify_unverified` | extra `unverified_items` query per run for the remainder | `remaining = len(items) - verified` | one query less per `sp-delta` run |

### Why no lock

The draft kept the binding `unverified` during the write, so a fresh `sp-delta` verifier could verify it mid-ingest
(review P1), and it fixed that with a lock. Plain post-write invalidation is not enough either (second opinion): an
existing file's new content would be read under its old verified binding until the `acl_cursor` catches a permission
change made together with the content change. Instead, per file:

1. **before the download**: delete the file's binding row (`sp_file_bindings`, no drive-row write). No binding =
   hidden in `document` mode, and the verifier only processes existing `unverified` rows, so it cannot touch the file.
2. write the content (crawler ingest, unchanged).
3. **after the write**, batched: insert `unverified` bindings with one drive bump (`binding_version += 1`,
   `requested_gen += 1`). A verifier that captured `read_version` earlier skips them (`b.binding_version <=
   :read_version`, kept from the draft). The `requested_gen` bump makes `sp-delta` run, which reads the `acl_cursor`
   and only then verifies.

So reindexed content is never readable under a binding older than the reindex, nothing locks out the walk or
`sp-delta`, and no schema change is needed. Residual: a permission change between step 1 and the `acl_cursor` read of
the verifying run follows the normal webhook bound (~35 s), as for every file. A failed ingest still ends in step 3
for a file that has a row (hidden until verified).

## Mode checks (§2: "the only mode checks outside ReadScope")

Folder Reindex must not change anything in `collection` mode (customer instance). Every mode decision stays inside
`ReadScope`:

- `can_open_folder` → `True` in `collection` mode, no Graph call.
- `folder_result_projection` → `collection`: `path` + recorded counters (today's answer); `document`: no path, counts
  from `scope.readable_files("f")` over the job's `file_outcomes`, `permission_check: "waiting"`.
- **Deviation to confirm:** the job-side writer must know whether to write `unverified` bindings. The worker builds a
  `ReadScope` for the requester anyway (run-time re-check), so `_reindex_async` decides once:
  `FolderReindexIngestor(...) if read_scope.sp_enforced else None`. That is one more reader of `sp_enforced` outside
  `ReadScope` beside the four of §2, found by the type checker in slice 8 like the others. Alternative: always write
  `unverified` bindings, also in `collection` mode. Rejected: on the customer instance that queues an extra `sp-delta`
  run per reindex and hides nothing, so it is a change with no use before the switch; a file reindexed in
  `collection` mode is bound by the next `acl_cursor` read or daily walk before anyone switches.

## Steps

1. **Branch hygiene.** Renamed to `4184-sp-acl-slice-7` (done). Revert the `_ConcurrencyGovernor` move in
   `connectors/sharepoint/crawler.py`.
2. **Folder gate** — `src/sharepoint_access/scope.py`, `connectors/sharepoint/access/folders.py`.
   `async ReadScope.can_open_folder(*, nearest_acl_set: Callable[[], Awaitable[int | None]])`: `collection` or admin
   bypass → `True` without calling the resolver; else `await nearest_acl_set()` and `set_id in readable_sets.set_ids`.
   The scope does no Graph I/O and imports nothing from `connectors/`. The resolver lives in `folders.py`:
   `nearest_acl_set(connection_id, drive_id, item_id, transport)` reads DB `folder_parents` + `acl_roots` first and
   walks Graph `parentReference` (`ParentSource`, its lookup/depth limits) only for folders the walk has not seen.
   Unknown root, Graph error or limit hit → `None` → refused (same 404). Remove `can_open_resolved_folder`.
3. **Resolve paths** — `connectors/sharepoint/folder_reindex.py::_authorize` calls the gate before any collection
   logic and answers `RefusalReason.NOT_FOUND` (path and pasted link alike, F05/F12). Keep the draft's required
   `read_scope`.
4. **Run-time re-check** — `app/worker/kinds.py::_run_sharepoint_folder_reindex` (keep draft: requester's scope,
   narrowed for an agent) and `_reindex_async` (keep: collection re-check + folder gate before any listing; refusal =
   `ACCESS_REVOKED`, message carries no path).
5. **Limiter** — keep `connectors/sharepoint/access/folder_transport.py` (`FolderGraphTransport`, every request
   acquires RU from `ResourceUnitLimiter`, throttles feed back). See customer impact: this is the one change in
   `collection` mode; asked below.
6. **Writes** — `FolderReindexIngestor` (in `folder_reindex.py`): per file `drop_binding(file_id)` before the write
   for new/changed/renamed files (unchanged files are skipped by the ctag match and keep their binding); records the file id of every
   new/changed, renamed, failed and removed file as it goes (no re-resolving of `stable_id`); invalidation is batched:
   `invalidate_reindexed_files(connection_id, drive_id, items)` does one drive bump (`binding_version += 1`,
   `requested_gen += 1`) and one `unnest` upsert per batch (flush every N files and in a `finally` at the end), not one
   hot `sp_drives` write per file. A batch delay does not open a window: new files have no binding until the flush,
   existing ones stay under their current verified binding as in an `sp-delta` content page. Created only when
   `read_scope.sp_enforced` (decided once in `_reindex_async`; `sp_enforced_now()` goes). `SharePointAclPgRepository`:
   `invalidate_reindexed_files` tolerates a missing drive row; `sharepoint_acl_pg.py` stays net-neutral; delete `reindex_write_guard`, `_guard_verification` (and its three calls in the walk commit, `apply_page` and `verify_unverified`),
   `_reindex_key`; keep the `read_version` fence on `_VERIFY` (make `read_version` required, the one caller passes it).
7. **Per-caller results** — keep `file_outcomes` in the job result (file ids only, no paths).
   `ReadScope.folder_result_projection(payload, result)` is the only mode decision for answers and returns the
   model's fields directly (`path` and `permission_check` only when they apply; `up_to_date_as_of` decided there
   too); the route does `FolderReindexStatus(**projection, ...)`; `folder_path_fields` and the inline
   `not scope.sp_active` checks in `collection_folder_reindex.py` go. One predicate: `sp_active` (an admin with
   `surface=all` bypass sees today's answer, as for every other read). Counts: one query with
   `count(*) FILTER (WHERE f.id = ANY(:x))` per outcome over `scope.readable_files("f")`. One helper
   `read_scope_for_job(payload)` (user scope, narrowed to the agent's authority) is used by the worker and the
   notification. `_title` split into a named and an anonymous variant.
   Old jobs without `file_outcomes`: recorded counters in `collection`, zeros in `document` (fail closed; draft does).
   Removed files: counted from `file_outcomes.files_removed` in `document` mode only if still readable — a removed
   row cannot be checked, so `document` reports 0 removed (D13: no count of a file the caller cannot prove readable).
   Library panel in `document` mode: reuse the item `folder_link_target` already resolved; DB ancestry first, Graph
   only for an unseen folder; refused → no panel.
8. **Docs** — keep draft edits to `app/user_docs/{finding-data,troubleshooting,admin-guide}.md`, MCP docstring,
   `docs/api-reference.md`, GLOSSARY ("Permission Check"), C4 model (re-run `python3 scripts/c4.py generate`),
   changelog fragment; re-read them after the code changes (lock removed, unchanged files no longer invalidated).
9. **Contract** — regenerate `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts`.
10. **Tests** (exceptions named in the PR): keep `test_folder_access_requires_its_nearest_root_not_a_direct_file_grant`
    (security, F12 logic), `test_folder_gate_and_shared_job_counts_follow_each_readers_acl_sets` (security, shared
    job), `test_legacy_folder_results_preserve_collection_counters_and_fail_closed_in_document_mode` (collection
    unchanged), `test_reindexed_binding_is_unverified_and_fences_older_permission_reads` (concurrency); rewrite
    `test_fresh_permission_verifier_cannot_publish_content_mid_reindex` for the post-write design; drop
    `test_folder_reindex_requires_an_explicit_read_scope` (type checker covers it). Run only these files plus
    `tests/test_api_collection_folder_reindex.py`, `tests/db_pg/test_sharepoint_permission_store_pg.py`,
    `tests/db_pg/test_sharepoint_predicate_pg.py`, `python3 scripts/verify_syncmap.py`.
11. **E2E on mirror-a** (own instance, own DB and DATA_DIR, `document` mode after a walk), evidence on the PR:
    - S16: `p-a-only` reindexes `A/` → 202, status, notification: counts exclude `A/unique.xlsx`, no path/name.
    - S17: `sharepoint-admin-of-testing-instance` uploads `A/new-unique-<run>.docx` (unique, `p-direct`);
      `p-a-only` reindexes `A/` → status `permission_check: waiting`; after `sp-delta`: `p-a-only` never finds it,
      `p-direct` finds it. Timings recorded.
    - F05: `p-none` pastes an org link to `B/` → same 404 body as a nonexistent folder.
    - F10: two requests within 1 s → one job id.
    - F12: `p-direct` by path and by link → 404 as nonexistent, no job row; `p-a-only` same request → 202.
    - `scripts/leak_matrix.py` for all eight personas before and after the reindex: unchanged expected sets.
    - `collection` mode: the same requests answer exactly as on `main` (diff of the JSON answers and the notification).
12. **PR** with "Customer instance impact" table; ready + auto-merge per the brief.

## Customer instance impact (expected)

| Effect | collection mode |
|---|---|
| migration | none |
| who may start, refusals, 202/409/status/notification shapes and counts | no change (projection returns today's fields) |
| OpenAPI schema | `path` becomes optional, `permission_check` added; runtime answers unchanged |
| bindings / `requested_gen` / extra `sp-delta` runs | no change (nothing written in `collection`) |
| `sp-delta` verifier | `read_version` fence; no effect without reindex invalidations |
| walk / `sp-delta` blocked by reindex | no change (draft's lock dropped) |
| Graph calls of a reindex through the RU limiter | **change**: the reindex shares the tenant RU budget (0.8 share) with walk and `sp-delta`; a large reindex can wait for RUs. Question to lead: limiter in both modes (plan text has no mode) or `document` only |

## Second opinions (2026-10-14)

- Structural review: per-file drive-row bump → batched; Graph I/O out of `ReadScope` (resolver injected); one mode
  predicate in one projection; one `read_scope_for_job`; one count query; panel reuses the resolved link. All taken.
- Gemini: post-write-only invalidation leaks new content under the old binding (taken: delete before write).
  Timing difference between "folder does not exist" (Graph 404 early) and "cannot open" (ancestry check): not taken;
  the body and status are identical (F05/F12), the caller already knows the folder exists (they pasted its link or
  read a file in it), and padding the answer adds latency for everyone. Flagged to the lead.

## Lead decisions (2026-10-14) and build notes

- Job-side `sp_enforced` read: accepted; named in the PR body as a reader beyond §2.
- Limiter: on once a Permission Walk has started for the connection (`connections_with_walk`, the slice 2/5 gate), in
  either read model; no walk (or the DuckDB backend) → today's transport. The customer instance has no walk yet.
- Removed files count 0 under the Document model: accepted.
- Timing difference between a missing and an unopenable folder: accepted as a residual risk in the PR body. The
  route is not admin-only (any reader of the Collection), so a guessed path tells such a reader whether the folder
  exists, nothing more.
- `crawler.py`: the governor stays inlined at its single use, so the `ingestor=` parameter keeps the file at net 0.
- `insert_reindexed_bindings` moves onto the shared unverified-binding helper once #4382 (D13, `corpus_id NOT NULL`)
  lands; then merge `origin/main`.
