# SharePoint document-level access, slice 1: read foundation — build plan

Issue #4177 (SharePoint document-level access slice 1: read foundation), parent #3787, Linear TEAG-90.
Programme plan: `docs/superpowers/plans/2026-10-11-sharepoint-document-level-access.md` → *Slice 1*, §2, §2a, §5
(on `knowledge-graph-ACL` until PR #4162 merges). Design v7, §0.1 decisions are binding. Line numbers are from
`main` at `7cea7c9ea1` (2026-10-12), re-checked for this plan; the code map's numbers are older. Reviewed by a
structural review and an adversarial review (Gemini plus checks against the code); their valid findings are folded
in.

**Goal.** Every read of corpus files, chunks, claims, aliases or derived copies goes through `ReadScope` or
`manifest_readable`. In `collection` mode (the default) nothing changes. In `document` mode SharePoint-origin content
is readable only by an admin whose authenticated request carries a `surface=all` credential, until slice 3 adds the
real predicate.

**Names slice 2 depends on (fixed):** `corpus_files.sp_origin` (`non_sharepoint` | `sharepoint`),
`src/sharepoint_access/scope.py::ReadScope` with `sp_enforced`, `readable_files()`, `readable_claims()`,
`src/sharepoint_access/dependencies.py` with table `sp_content_dependencies`,
`src/sharepoint_access/manifest.py::manifest_readable`, `src/sharepoint_access/read_model.py::current()`.

**Alembic revision:** `0278_sharepoint_read_foundation` (assigned by sp-acl-impl-lead; `0273` is held by PR #4133
(corporate memory re-checks)). Before push: `git ls-tree origin/main migrations/versions/` and open PRs; renumber if
`main` moved past it.

## What the code looks like today (findings that shape the tasks)

1. **Graph reads take `caller`, not `readable`.** Public `graph_pg` read methods take `caller` and compute
   `readable = _readable_ids(caller)` (`graph_pg.py:529`), `is_admin = readable is None`,
   `_audience_context(caller, readable)` (`:544`). About 23 sites bind `:readable`, `:tiered_hidden`,
   `:audience_pairs` by hand; the predicate is applied to seven aliases (`rc`, `c`, `c2`, `c3`, `ec`, `fc`, `o`),
   some of them derived CTE rows, and once negated (`all_evidence`: `NOT EXISTS (… AND NOT <visible>)`,
   `:2589`). Python-side checks: `_shape_claim` (`:3108`), `_best_variant_predicate` (`:1943`). `graph_pg.py` is
   7,050 lines, no DuckDB twin.
2. **`revealed` skips the claim filter.** `claims()` uses `TRUE` for a revealed subject (`:3058`), the projection
   `t.revealed OR …` (`:2312`), search, node CTE, neighbors and edges include revealed subjects unconditionally
   (`:2550`, `:2575`, `:3616`, `:2761-2790`).
3. **`is_admin` is true for every admin**, `surface=stack` included, because `accessible_collection_ids` returns
   `None` for any admin. On it hang fast paths with no claim filter: `_visible_nodes_for_corpus_cte` via
   `node_collection_membership` (`:3614`), `_maintained_type_counts_for_collection` (`:4984`),
   `approximate_counts_for_collections` (Library, `app/library_model.py:1561-1572`), the `count_visible_*` methods.
4. **Corpus repos take `corpus_ids`.** Chunk legs filter `corpus_id = ANY(:corpus_ids)` with `LIMIT :rank_cap`
   inside the CTE (`corpus_chunks_pg.py:531`); `corpus_files_pg._filter_clause` (`:150`) is the one WHERE of list
   and count; `count_by_corpus` (`:251`) counts every corpus, callers filter in Python. Callers narrow the allowed
   set to the request (`collections.py:509-518`). Both repos are **frozen DuckDB↔PG pairs**
   (`src/repositories/__init__.py:636-643`).
5. **Per-file grants** let a user read one file without the collection (`_readable_file_or_404`,
   `collections.py:2573-2582`; `document_links.py` `extra_file_ids`; `file_graph_summary` `via_file_grant`,
   `:4500`; `app/web/router.py:3793`).
6. **Corpus file writes.** Crawler (`crawler.py:3560`), Folder Reindex (through the crawler) and upload
   (`collections.py:1928`, `:1978`) go through `_upsert_corpus_file` (`collections.py:1345`; match by stable id, then
   path; `update_in_place` or `add`). Direct `add` calls: bundle children (`src/ingest/bundle.py:211`, `:254`, with
   `parent_file_id`, no `corpus_file_sources` row), the storage-error reject (`collections.py:1957`) and chat
   artefacts (`app/corpus_ingest.py:87`).
7. **Identity on headless runs** arrives as an `AgentPrincipal` whose caller is the right person: schedules, "run
   now" and triggers put the owner on the session; artifact watch uses the watcher. **Slack channels bound to an
   agent run as the person who mentioned the bot** on today's `main` (`services/slack_bot/events.py:564`, `:713`),
   not as the owner as plan N4 and code map §2.8 say. No per-run special case is needed.
8. **Surface.** `src/access_policy.py:559 _is_admin_bypass` = admin and `_credential_surface == "all"`, and
   `_credential_surface` answers `all` for any dict without the key (`src/rbac.py:29`). A browser session and an
   internally loaded users row (e.g. `app/chat/manager.py:6063`) both look like that.
9. **Derived copies.** Digests have no version table (`knowledge_digests`, one row with `source_fingerprint`).
   Memory delivery rows carry `(item_id, revision)`, not the revision row id; `_select_current` is also changed by
   PR #4133. Agent memory notes are `agent_memories.id`; `app/api/kai.py:1622` has its own copy of the reader filter.
10. **Config.** `sharepoint` is in `_KNOWN_FIELDS` (`app/api/admin.py:3459`, `enabled` only), baseline effect
    `live`; no `_validate_sharepoint_section`; select switches exist (`acl_guarantee_mode`); `env_var=""` means none.
11. **Leak matrix** has no graph probes; PR #2702 (Probe the knowledge graph in the leak-matrix sweep, Jordan Burger)
    is open and unmerged since 2026-10-05. `scripts/verify_syncmap.py` is 1,314 lines.

## The `ReadScope` interface (Task 3 builds it; every other task uses only this)

A frozen value object. Repositories never read its fields; they call its methods, which emit SQL with their own
parameters (prefixed `rs_`) and return a `Sql(text, params)` pair.

| Member | What it returns |
|---|---|
| `readable_files(alias)` | derived table `(SELECT * FROM corpus_files WHERE <file rule>) AS <alias>` |
| `readable_chunks(alias)` | derived table over `corpus_chunks` with the collection filter, and the file rule as `file_id IN (…)` **only when the SharePoint part is not empty** (so `collection` mode keeps today's query) |
| `readable_claims(alias)` | derived table over `claims` with the claim rule (collection + audience as today's `_visibility_predicate`, SharePoint part as below) |
| `claim_visible(alias)` | the claim rule as a fragment, for the negated `all_evidence` check and derived CTE rows that already expose `corpus_id`, `audience`, `corpus_file_id` |
| `revealed_claim_visible(alias)` | the SharePoint part only: what a `revealed` subject still has to pass |
| `alias_visible(alias, revealed_expr)` | replaces `_alias_readable_sql` |
| `file_visible(alias)` / `sp_allows_file(file_id)` | the SharePoint part for one file, for call sites whose collection check is a per-file grant |
| `narrowed(corpus_ids)` | a scope whose collection set is the intersection (can never widen) |
| `widened_by_file_grant(corpus_id)` | widens the collection part only; the SharePoint part still applies |
| `unrestricted` | `True` only when no collection limit and no SharePoint part apply; the one key for every admin fast path (membership tables, `graph_collection_stats`, `approximate_counts_for_collections`) |
| `membership_shortcuts_valid` | `False` when the SharePoint part is not empty: per-collection membership tables cannot express per-file visibility, so `facet_*_for_collections` and the node/edge corpus CTEs scan `readable_claims` |
| `can_read_corpus(id)`, `audience_pairs` | for the two Python-side checks |
| `cache_key` | collection set, audience, mode, bypass; used by caches keyed per reader |
| `can_open_folder(...)` | stub returning the collection rule (slice 7) |
| `sp_enforced: bool` | the mode, for the residual checks only |

**The SharePoint part:** empty when `not sp_enforced` or the scope has the admin bypass; otherwise
`f.sp_origin <> 'sharepoint'` on the file (claims join `corpus_files` on `corpus_file_id` only in that case). Slice 3
replaces it with the predicate.

**Construction (bypass only from the authenticated request):**
- `get_read_scope` (FastAPI dependency, `app/auth/read_scope.py`): from the request's authenticated principal; the
  bypass is `is_admin_bypass(principal)`.
- `read_scope_for_user(user)` (in `scope.py`): for internal callers that load a user row themselves (chat manager,
  `claude_md`, agent ingredients); **never** bypasses.
- `_graph_caller` (`foundation_tools.py:1294`) uses the request form (it resolves the bearer token).
- Audience context and `accessible_collection_ids` are computed lazily (`cached_property`) so routes that never read
  the graph do not pay for them.

## Tasks

Order: 1 → 2 → 3 (interface) → 3a–3d in parallel → 4 → 5 → 6 → 7 → 8.

### Task 1. Human caller

- **New** `app/auth/human_caller.py`: `HumanCaller` (frozen: `user_id`, `email`, `agent_scope` = the agent's
  `intersection` for an agent PAT or session) and `resolve_human_caller(principal) -> HumanCaller | None`:
  - user dict (browser session, user PAT, chat/mcp-oauth JWT, data-app owner token) → that user;
  - `pat_kind == "agent_pat"` → the issuing user, `agent_scope` set;
  - `AgentPrincipal` → `caller_user_id`/`caller_email`; `None` caller → `None`;
  - `DataAppViewerPrincipal` → the viewer;
  - `SessionPrincipal`, anything else → `None`.
- `src/access_policy.py:578 _resolve_identity` calls it; where it gets `None` for an `AgentPrincipal`, it falls back
  to the owner itself (today's `:613`), visibly in that function; `SessionPrincipal` still raises.
- `src/source_access/principal.py:113 resolve_passthrough_human` calls it and keeps its own refusals on top (service
  credential incl. agent PAT, view-as, non-person, the viewer's `chat_session_id` check).
- `_is_admin_bypass` → public `is_admin_bypass` (callers `:261`, `:1638`, `tests/test_data_app_service_scope.py:385`).
- `ReadScope` holds a `SharePointReader` = the `HumanCaller` (slice 2 adds the Entra binding to it).
- **Test** (security property): `tests/test_human_caller.py`, one table-driven test over every principal kind,
  including `AgentPrincipal` with `caller_user_id=None` → `None`, a schedule-shaped session (caller = owner) and a
  watch-shaped one (caller = watcher). Existing `tests/source_access/test_principal.py`,
  `test_view_as_passthrough.py` and the access-policy tests stay green unchanged.

### Task 2. `sp_origin`, the write rule and the classification job

- **Migration** `0278_sharepoint_read_foundation.py` (also holds task 4's table): `corpus_files.sp_origin VARCHAR NOT
  NULL DEFAULT 'non_sharepoint'` (metadata-only in Postgres) and `CHECK (sp_origin IN ('non_sharepoint',
  'sharepoint')) NOT VALID` followed by `VALIDATE CONSTRAINT` (no long exclusive lock). Column in
  `src/models/collections.py:70`.
- **Write rule.** `_upsert_corpus_file` gets `sp_origin: str | None = None`; `corpus_files_pg.add` and
  `update_in_place` (`:56`, `:474`) take it, and `update_in_place` writes it only when it is `'sharepoint'`, so the
  value moves one way. `_Ingestor.ingest` (`crawler.py:3560`) passes `'sharepoint'` (Folder Reindex reaches the same
  call). Uploads pass nothing, also with caller-supplied `source_stable_ids`. Bundle children copy the parent's
  value in `src/ingest/bundle.py`. The storage-error reject and chat artefacts keep the default. DuckDB twin
  `src/repositories/corpus_files.py`: same signatures, argument accepted and ignored (parity only).
- **Classification job** `sharepoint-origin-classify` (`app/worker/kinds_sharepoint_origin.py`, registered in
  `app/worker/kinds.py`, light lane): each run sets `sp_origin='sharepoint'` on up to 5,000 rows that are either
  (a) `non_sharepoint` with a `corpus_file_sources.source_stable_id LIKE 'graph:%'` (any collection: fail closed),
  or (b) `non_sharepoint` children whose parent is `sharepoint` (repeated per run, so nested bundles converge), and
  returns `Deferred` while rows remain. No cursor state: a batch only touches unclassified rows. A
  scheduler row (every 10 minutes) exists only while `read_model` is `document`, and the handler exits at once
  unless the model is `document` or the run carries `{"requested": true}`; `_validate_sharepoint_section` enqueues
  such a run (idempotency key) when it refuses a switch because classification is pending. It keeps deferring itself
  until done, so a collection-only instance never runs it.
- **Completion is a query:** `src/sharepoint_access/origin.py::classification_pending() -> int` counts rows (a) and
  (b). It is the hard stop of task 6. A later upload with a spoofed `graph:` id is classified once the job is next started (fail
  closed).
- **Test** (data transform, security property) `tests/db_pg/test_sharepoint_origin_pg.py`: a scope collection's
  file; a file moved out of the scope collection; an upload with a fake `graph:` id (stays on write, the job
  classifies it); a crawl updating an uploaded row; an upload replacing a SharePoint file (stays `sharepoint`); an
  existing SharePoint archive's children (classified by the job).

### Task 3. `ReadScope` and the read methods

- **New** `src/sharepoint_access/read_model.py::current()`, the one reader of the switch (task 6).
- **New** `src/sharepoint_access/scope.py` with the interface above, `app/auth/read_scope.py` with `get_read_scope`.
- **3a. `corpus_chunks_pg` + twin:** `search_candidates`, `_any_term_candidates` (every leg), `search_by_filename`,
  `count_for_corpora`, `list_embeddings_for_ids`, `list_for_corpora` take `scope` instead of `corpus_ids`, read
  `scope.readable_chunks("cc")` / `readable_files("cf")` inside the CTE, before `LIMIT :rank_cap`.
  `_path_prefix_clause` reads `readable_files`. `src/ingest/retrieval.py:745 _search_with_meta`,
  `search_with_meta`, `search` (and its `filenames_for_ids`, `cf.get`) take the scope; `src/search/unified.py:37`
  follows. The DuckDB twins take the scope but use only its collection set (they import `src.sharepoint_access`;
  stated, accepted: `document` mode cannot be reached on DuckDB).
- **3b. `corpus_files_pg` + twin:** `_filter_clause`, `list_for_corpus`, `count_for_corpus`, `count_by_corpus`
  (readable-only, filtered in SQL; callers drop their Python filter), `match_filenames` (scope instead of
  `corpus_ids=None`; `extra_file_ids` pass `file_visible`), `count_under_folder`.
- **3c. `graph_pg`:** public read methods take `scope` instead of `caller`; helpers take `scope` instead of
  `is_admin, readable, tiered_hidden, audience_pairs`; `_visibility_predicate`, `_alias_readable_sql`,
  `_readable_ids`, `_audience_context` are deleted. Rewrite pattern per site kind:
  - base claim read `FROM claims c WHERE … AND <vis>` → `FROM {scope.readable_claims("c")} WHERE …`;
  - derived CTE row (`ec`, `fc`) → `AND {scope.claim_visible("ec")}` (the CTE exposes `corpus_file_id`);
  - negated `all_evidence` → `NOT EXISTS (… AND NOT {scope.claim_visible("c3")})`;
  - best variant (`FROM claims o`) → `FROM {scope.readable_claims("o")}`;
  - alias → `scope.alias_visible(...)`: today's rule in `collection` mode; in `document` mode readable only through
    a non-SharePoint collection (alias sources carry no file id until slice 4), and `revealed` does not make an
    alias visible;
  - **`revealed`** → bypasses only the collection part: every `TRUE`/`t.revealed OR` branch becomes
    `scope.revealed_claim_visible(...)`;
  - `is_admin` fast paths → `scope.unrestricted`; `facet_top_values_for_collections`,
    `facet_membership_for_collections` and the node/edge corpus CTEs use the membership tables only while
    `scope.membership_shortcuts_valid`;
  - `file_graph_summary` `via_file_grant` → `scope.widened_by_file_grant(corpus_id)`;
  - `_shape_claim` → `scope.can_read_corpus` plus the row's `sp_origin` (selected with the claim).
  `approximate_counts_for_collections` stays as it is; its callers (`app/library_model.py:1572`,
  `app/api/admin_sharepoint.py:1822`) call it only when `scope.unrestricted`. `claims_count_by_file` stays internal.
  Net line count of `graph_pg.py` must not grow (task 5). If review stalls on size, 3c becomes a second PR on top,
  with sp-acl-impl-lead's OK.
- **3d. Callers** (scope from `get_read_scope`, or `read_scope_for_user` where no request exists; `narrowed` where
  the request names collections): `app/api/collections.py` (search `:503-537`, `collection_detail_payload` `:644`,
  `list_files` `:2078`, `_readable_file_or_404` `:2543`: today's collection-or-grant check plus
  `sp_allows_file`), `app/api/knowledge_search.py:313`, `app/api/graph.py` (all routes),
  `app/api/mcp/foundation_tools.py` graph tools, `app/chat/document_links.py:138` (`read_scope_for_user` from the
  chat manager), `app/web/router.py` (`:3281`, `:3793` with `sp_allows_file`, `:3932`, `:4038`, `:4192`, `:4240`,
  `:4289`; `_cached_collection_facts_summary` adds `scope.cache_key`), `app/library_model.py` (`:313`, `:1561-1587`,
  `:1614`, `:1621`, `:1653`), `app/services/agent_ingredients.py:185`, `src/claude_md.py:367`,
  `app/services/artefact_access.py:189`, `app/api/stack.py:390`, `app/api/collection_folder_reindex.py` (`:136`,
  `:174`, `:281`), `app/api/library.py:240`.
- **Not converted** (system jobs and admin pages, N5; listed in the guard's allow-list): `src/knowledge_packaging.py`
  (slice 6a), `src/ingest/runner.py`, `src/ingest/bundle.py`, `graph_pg.ingest_batch` and write methods,
  `connectors/sharepoint/*`, `app/api/admin_extraction.py`, `app/resource_types.py` admin projections,
  `app/api/access.py:219`, `app/api/ontology.py:240`, router `:7470`, `:7870`.
- **Test** (security property) `tests/db_pg/test_sharepoint_read_scope_pg.py`: one seeded world — a SharePoint
  collection with two files (chunks, claims, aliases, one `revealed` correction on a SharePoint-only fact, one
  archive with a child), a non-SharePoint upload in the same and another collection, a per-file grant —
  parametrized over readers (collection reader, per-file grantee, `surface=stack` admin, `surface=all` admin, an
  admin via `read_scope_for_user`) and surface families (chunk search incl. filename leg, file list/count/match,
  preview gate, graph search/claims/neighbors/edges/facets/summaries, Library counts, manifest-gated readers):
  `document` mode → only the `surface=all` request admin gets SharePoint rows, the upload stays visible, the per-file
  grantee keeps the non-SharePoint file. Plus one `collection`-mode case for the per-file grantee (regression).
  Existing tests calling these methods are updated to pass a scope, not duplicated.

### Task 4. Dependency store and `manifest_readable`

- **Table** `sp_content_dependencies` (migration 0274, `src/models/sharepoint_access.py`): `id` bigserial,
  `subject_kind` (`StrEnum SubjectKind`: `digest_version`, `memory_revision`, `agent_memory`, `chat_turn`),
  `subject_id` text, `record_kind` (`legacy` | `none` | `file`), `corpus_file_id` nullable, `sha256` nullable,
  `created_at`; two partial unique indexes (`(subject_kind, subject_id) WHERE corpus_file_id IS NULL` and
  `(subject_kind, subject_id, corpus_file_id) WHERE corpus_file_id IS NOT NULL`; `NULLS NOT DISTINCT` needs
  Postgres 15).
- **Subject ids:** `digest_version` = `"{digest_id}@{source_fingerprint}"` (no version table; a regenerated digest is
  a new subject); `memory_revision` = `"{item_id}:{revision}"` (keeps PR #4133's `_select_current` untouched);
  `agent_memory` = `agent_memories.id`.
- **Migration** inserts one `legacy` row per existing digest with a fingerprint, `memory_item_revisions` row and
  `agent_memories` row (one `INSERT … SELECT` each).
- **New** `src/sharepoint_access/dependencies.py`: PG-only repo `sp_content_dependencies_pg` (`_REGISTRY` with `PG`
  only, factory `sp_content_dependencies_repo()`), `record(subject_kind, subject_id, files)` (slice 6a uses it; here
  tests) and `states_for(subject_kind, ids)`.
- **New** `src/sharepoint_access/manifest.py::manifest_readable(scope, subject_kind, ids) -> set[str]`: returns all
  ids when `not scope.sp_enforced` (residual mode check 1, one early return; no DuckDB branch needed). Otherwise:
  `legacy` → readable (N8); `none` → readable; `file` → readable when every file passes `scope.readable_files` with
  the same sha256; no record → not readable.
- **Readers that call it:** digests — `app/api/knowledge_search.py:534 _caller_can_read_digest`, `:556`, `:604`,
  `app/api/sync.py:2767`; corporate memory — `src/corporate_memory/delivery.py` `select_items` (`:189`),
  `memory_items_rows_for` (`:180`), `domain_items.py` (`:8`, `:20`, `:28`), `app/api/sync.py:2813`; agent memory —
  `app/chat/agent_profile.py:1153`, `app/api/kai.py:1622`, `app/chat/user_memory.py:216`. Not gated (internal,
  curator, admin; allow-list): `src/corporate_memory/retrieval.py:118`, `app/api/memory_review.py`,
  `withdrawal.py`, `app/api/knowledge_digests.py`.
- Chat turns get only positive marks, written in slice 6b.

### Task 5. Guards and the leak-matrix profile

- **New module** `scripts/syncmap_read_guards.py` (stdlib), called from `scripts/verify_syncmap.py`
  `collect_findings`; one table-driven checker "token outside allowed places" over added lines, matched across line
  breaks and string pieces with word boundaries, blocking, cases in `tests/test_verify_syncmap.py`:
  1. the tables `claims`, `corpus_files`, `corpus_chunks`, `corpus_file_sources`, `nodes`, `edges`, `node_aliases`,
     `node_alias_sources`, `node_collection_membership`, `edge_collection_membership`, `graph_collection_stats`,
     `node_collection_type_counts` in SQL position (`FROM`/`JOIN`), and `select(CorpusFile|CorpusChunk|Claim…)`,
     outside `src/sharepoint_access/scope.py`, `migrations/`, `tests/`, and an allow-list of `(path, function)`
     pairs for writers and the not-converted readers above (enclosing function from the AST spans the script builds);
  2. the switch name `sharepoint_read_model` / key `read_model` outside `src/sharepoint_access/read_model.py`, the
     switch declaration and `_KNOWN_FIELDS`;
  3. the `sp_*` table names (taken from the `__tablename__`s in `src/models/sharepoint_access.py`, not a pattern)
     outside `src/sharepoint_access/predicate.py`, `dependencies.py`, `connectors/sharepoint/access/bindings.py`,
     `memberships.py`, `migrations/`, `src/models/`, `tests/`;
  4. net added lines to `connectors/sharepoint/crawler.py`, `src/repositories/graph_pg.py`,
     `app/api/admin_sharepoint.py`, `connectors/sharepoint/facts_extraction.py` (plan §2a).
- **`scripts/leak_matrix.py`**: a SharePoint profile `config/leak-matrix.sharepoint.example.yaml` (eight personas
  with placeholders, the fixture inventory as expected sets per persona and surface), probes for preview, file list,
  Library counts, chat document links and the graph (search, claims, neighbors, facets). Graph probes taken over
  from PR #2702 with its author's agreement (asked through sp-acl-impl-lead), not written twice.
- **Fixture builder** moves from the validation workspace (`knowledge-graph-ACL/.scratch/validation/fixture`,
  `personas`) to `scripts/sharepoint_fixture/`, tenant-guarded (refuses a tenant other than the `--tenant` recorded
  in the fixture manifest), no tenant names or ids in code.

### Task 6. The `read_model` switch

- `app/switches.py`: `Switch(name="sharepoint_read_model", config_keys=("sharepoint","read_model"), env_var="",
  kind="select", options=("collection","document"), default="collection", effect="live", editable=True, …)`.
- `app/api/admin.py`: `_KNOWN_FIELDS["sharepoint"]["read_model"]` (select); new `_validate_sharepoint_section` wired
  in `update_server_config` (`:7533`): refuses **a change from `collection` to `document`** with `422
  sharepoint_origin_classification_pending` while `classification_pending() > 0` and with `422
  requires_postgres_backend` on DuckDB. A save that keeps `document` is never refused.
- **Test**: extend the owning server-config test: refusal, accepted switch, a save that keeps `document`.

### Task 7. Docs, changelog, glossary, C4

- `changelog.d/sharepoint-read-model.md` (`### Added`).
- `app/user_docs/admin-guide.md`: *SharePoint read model* section (both modes, the classification stop, that in this
  release `document` hides SharePoint content from everyone but an admin's browser session).
- `GLOSSARY.md`: read model, SharePoint origin, ACL set, binding (`agnes-domain-language`).
- `docs/c4/`: component `src/sharepoint_access`, `python3 scripts/c4.py generate`.
- `docs/leak-matrix.md`: the SharePoint profile.

### Task 8. End-to-end check (done-when), evidence on the PR

1. Local instance from this branch: own Postgres database and `DATA_DIR`, the validation's `start-agnes.sh`
   pattern (copied to `.scratch/e2e/`), connection `sp-crawler`, scopes `A/`, `B/`, `C/` in `manual` mode, Run A
   grants by hand, the eight personas as Agnes users with PATs; `p-admin` gets a `surface=stack` PAT and a browser
   session. Tenant needs go through `sharepoint-admin-of-testing-instance`.
2. Crawl the fixture; while the classification job is still pending, try to switch to `document` in
   `/admin/server-config` → refused; let it finish (`classification_pending() == 0`). Add one non-SharePoint upload
   readable by `p-full` and `p-none`, and one per-file grant for `p-none`.
3. `collection` mode: `leak_matrix.py` with the SharePoint profile `--json` → equals validation §2.6 Run A
   (`p-a-only` reaches `A/unique.xlsx`, `p-direct` nothing, `p-admin` everything, `p-none`/`p-link`/`p-nosso`
   nothing); the per-file grantee reads the granted file.
4. Switch to `document` in `/admin/server-config` (browser) → accepted.
5. `document` mode: leak matrix → zero SharePoint rows for every persona on every surface, `p-admin` with the
   `surface=stack` PAT too (incl. Library counts and the collection graph summary); a `revealed` correction on a
   SharePoint-only fact shows nothing; the upload is still visible to its readers; `p-admin`'s browser session
   (chrome-devtools-axi) reads search, preview and graph for the fixture files; an admin's chat answer gets no
   SharePoint document links.
6. `EXPLAIN` of chunk search and graph search in `collection` mode, before and after the branch: same plan shape.
7. `verify_syncmap.py` on a scratch commit adding `FROM claims` in `app/api/graph.py` → exit 1 with the rule;
   reverted.
8. Post the two leak-matrix outputs, the refusal answer, the `EXPLAIN` comparison and the verify output on the PR.

## Residual mode checks (for the PR description)

`sp_enforced` is read outside `ReadScope` only in: (1) `manifest_readable` for a subject with no record (this
slice); (2) the `agnes pull` package build and download (slice 6a); (3) hiding legacy alias rows without a file
(slice 4). The H2 hold in unbound channels was dropped when N4 was re-decided (#4223). Inside `ReadScope`, the mode also decides
`unrestricted` and `membership_shortcuts_valid`; repositories read those properties, never `sp_enforced`.

## Deviations from the programme plan (to agree with sp-acl-impl-lead before build)

1. `readable_files()` / `readable_claims()` emit **derived tables per alias** (`(SELECT … ) AS c`) plus a
   `claim_visible(alias)` fragment, not one `WITH readable_claims AS (…)` CTE: the graph applies the rule to seven
   aliases, to derived CTE rows and once negated, and 18 queries already have a `WITH`. Same effect (filter before
   every cap, count and rank; no caller binds parameters), no `WITH` merging.
2. `revealed` corrections and the admin fast paths are put under the scope (the programme plan does not name them;
   both leak in `document` mode otherwise).
3. The bypass comes only from the authenticated request; internal callers that load a user row never bypass.
4. Classification completion is a query, not a stored flag; the job also classifies bundle children; the switch
   validator refuses only the change to `document`.
5. Subject ids for digests and memory revisions are composite strings.
6. The `FROM` guard covers all graph and corpus tables, `JOIN` and ORM selects; the §2a size check is built here.
7. PR #2702's graph probes are taken over, not rewritten.
8. Plan N4 / code map §2.8 are stale: bound Slack channels run as the mentioner on `main`; nothing here depends on
   it.

## Risks

- **Size.** Every read method and about 30 call sites change signature; 3c alone rewrites about 23 graph sites.
  Fallback: 3c as a second PR, agreed first.
- **Query plans in `collection` mode.** Derived tables are inlined by Postgres and the SharePoint part is empty, so
  the plans should match; step 6 of the check proves it.
- **Merge conflicts** with PR #4133 on `app/worker/kinds.py` / `registry.py`: trivial, resolved on the later PR.
