# SharePoint → knowledge graph → permissions: the current implementation

> **Superseded (2026-10-16).** This page describes the SharePoint code as of
> 2026-09-25: collection-only access and the old `access_mode: mirrored`
> mirroring (`acl_sync.py`). Document-level access has shipped since. For how
> access is decided now, freshness and the switching runbook, read
> [`sharepoint-document-access.md`](sharepoint-document-access.md). This page is
> kept as a record of the earlier state; do not rely on it for current behaviour.

What the code does today, end to end, for a SharePoint document from crawl to a
graph answer — and exactly where SharePoint's own permissions do and do not
reach. Written from the code (file:line references are to `main` as of
2026-09-25); where this page and
[`unstructured-data-permissions.md`](unstructured-data-permissions.md)
disagree, §6 lists it and the code wins.

The one-sentence summary: **the collection is the only permission unit, and
SharePoint ACLs are consulted only for scopes confirmed with
`access_mode: mirrored` — the default `manual` ignores them.**

---

## 1. Data flow, step by step

| # | Stage | Where | Tables | Gate (default) |
|---|---|---|---|---|
| 1 | Connection + app-only auth (certificate or secret, client-credentials against Graph) | `connectors/sharepoint/settings.py:196`, `connectors/sharepoint/graph_client.py:251` | `source_connections` — `config.scopes[]` carries `access_mode`, `drive_id`, `anonymize`, `audience_classes`, `excluded_subtrees`; `config.acl_zones[]` | `sharepoint.enabled` (false) |
| 2 | Delta crawl (`corpus-extraction` job; sharded above `extraction.crawler.shard_target_docs`, default 5000) | `connectors/sharepoint/crawler.py:7547 run_builtin_crawl`, `_crawl_drive :6197` | `sharepoint_connection_state` (kind `crawl`, `crawl:<shard>`), `sharepoint_crawl_items`, `extraction_runs` | manual trigger, `/extraction/run-due` schedule (empty by default), Graph webhook |
| 3 | Download → markdown (markitdown, LibreOffice rescue), optional OCR | `crawler.py:4803 _prepare_document`, `src/ingest/convert.py` | original bytes are discarded; only markdown is kept | `extraction.scan_ocr.enabled` (false) |
| 4 | Anonymization, fail-closed (`anonymize_failed` drops the document) | `crawler.py:4955`, `src/anonymization.py:1336` | — | per-scope `anonymize` |
| 5 | File + chunks, routed to the deepest active ACL zone's collection, else the scope's collection | `crawler.py:3339 _route_collection`, `app/api/collections.py:1345 _upsert_corpus_file`, `src/ingest/runner.py:83` | `corpus_files`, `corpus_file_sources` (`source_url` is never set), `corpus_file_events`, `corpus_chunks` (text, embedding, tsv) | — |
| 6 | Fact extraction: one LLM call per document, every quote checked verbatim against the chunks | `connectors/sharepoint/facts_extraction.py:5935 maybe_run_after_crawl`, `:5984 run_standalone_facts_extraction`; shipped in-process via `app/api/facts.py:776 _facts_ingest_core` | `facts`, `fact_aliases`, `fact_alias_sources(corpus_id)`, `edges`, `claims(corpus_file_id, corpus_id, quote, attrs, audience)` | `extraction.facts.enabled` **and** `facts.enabled` (both false) |
| 7 | Consolidation: end-of-pass orphan sweep; duplicate *proposals* only | `src/repositories/facts_pg.py:5007 sweep_orphans`, `:5199` | `merge_facts` / `split_fact` exist but have no production caller | — |
| 8 | Retrieval | REST `/api/facts/*` (`app/api/facts.py`), MCP `fact_*` (`app/api/mcp/foundation_tools.py:2157+`), `collections_search`, `knowledge_search` (`src/search/unified.py`), `agnes pull` (per-collection `knowledge.duckdb`, `src/knowledge_packaging.py`) | | `facts.enabled` (404 when off) |

### Worked example

`Site/Documents/Contracts/Acme.docx`, Graph delta item `X`:

1. Crawl yields `stable_id = graph:X`; the file is downloaded, converted, anonymized if the scope says so.
2. `corpus_files(id=F, corpus_id=C)`, `corpus_file_sources(F, C, graph:X, sha)`, N × `corpus_chunks(F)`,
   `sharepoint_crawl_items(conn, graph:X, ctag)`.
3. Extraction emits `organization:acme` → `facts(Fa)`, `fact_aliases(organization, acme → Fa)`,
   `fact_alias_sources(…, C)`, `claims(fact_id=Fa, corpus_file_id=F, corpus_id=C, quote="…Acme s.r.o.…", audience=NULL)`.
4. A user asks in chat; the agent calls `fact_search("acme")`. The repository keeps only claims whose
   `corpus_id ∈ accessible_collection_ids(user)` (`facts_pg.py:1877 _visibility_predicate`, `:499 _readable_ids`).
5. `fact_claims(Fa)` returns the quote plus document name/path (no link — `source_url` is null).

---

## 2. The permission model as coded

- **Collection, not file.** Chunks and claims carry the file's `corpus_id` (copied at ingest, `facts_pg.py:5951` —
  the ingest request cannot set it). Facts and edges have no ACL of their own; their visibility is derived from
  readable claims.
- **`facts.visibility_mode = any_evidence`** (default): an entity is visible when *any* of its claims is readable
  (`facts_pg.py:1950 _subject_status`); attributes and claim lists are projected from readable claims only. Entity
  *existence* therefore crosses collections by design. `all_evidence` requires every claim to be readable.
- **Alias visibility** follows `fact_alias_sources.corpus_id` (`facts_pg.py:1920`).
- **Who reads a collection**: groups with a `resource_grants` row on it, its `created_by`, and `Admin`
  (`app/auth/access.py:891 accessible_collection_ids`). Grants are additive; there is no deny.

### SharePoint ACL mirroring (`connectors/sharepoint/acl_sync.py`)

Per scope, `access_mode`:

- **`manual`** — the default (`app/api/admin_sharepoint.py:289`, bulk `:413`). SharePoint ACLs are **not consulted**.
  An `acl_snapshot:<scope>` row is still written (`_store_acl_snapshot :558`), but nothing reads it for enforcement.
- **`mirrored`** (requires `drive_id`) — the `sharepoint-acl-sync` job, every `acl_sync.interval_hours` (4), reads the
  **scope root's** `/permissions` (`graph_client.py:990`) and each group's `transitiveMembers` (`:999`) with the
  app-only credential, then writes groups `entra:<oid>` / `sp-direct:<scope>` (membership source `sharepoint_sync`)
  and collection grants (`_reconcile_grants :1135`). SharePoint members are matched to Agnes users **by email,
  case-insensitively**; unmatched ones grant nobody and are counted.
- **Subtree sweep** (`sharepoint-subtree-sweep`, daily 07:00, guarded by `acl_sync.sweep_interval_days`): reads
  `hasUniqueRoleAssignments` under mirrored scope roots (`graph_client.py:876`). A broken-inheritance folder becomes
  a **zone** (its own collection with its own mirrored grants); a uniquely-permissioned **file is excluded** from
  the corpus — not restricted, dropped (and retroactively purged). The crawler and `ingest_gate.py` honor the
  exclusions fail-closed (`crawler.py:3004`).

Principals:

| on the scope root | honored |
|---|---|
| Entra security / M365 group | yes → `entra:<oid>`, transitive members |
| user granted directly | yes → `sp-direct:<scope>` |
| SharePoint site group | only if mapped in `config.acl_site_group_map` (`acl_sync.py:828`) |
| any sharing link, guest (`#EXT#`), application, user with no email | no — counted, not granted |

Staleness (`acl_sync.guarantee_mode`, default `must_not`): after `acl_sync.max_stale_hours` (72) without a
successful run, every mirrored grant on the connection is suspended (`_handle_staleness :1199`). `should_not`
keeps them.

### Audience classes

Two detail levels inside one collection, configured per scope through the API only. The built-in extraction
**never tags claims** with an audience (`facts_extraction.py:3375`, deliberate). Under `must_not`, untagged claims in
a tiered collection are hidden from everyone but admins (`facts_pg.py:514 _audience_context`) — so enabling tiers
on a built-in-extracted collection today makes its whole graph admin-only.

---

## 3. What has to be true for mirroring to work

1. Postgres app-state backend (facts and SharePoint state are PG-only; DuckDB answers 501).
2. `sharepoint.enabled`, `facts.enabled`, `extraction.facts.enabled` on; the scheduler sidecar running.
3. Each scope confirmed/switched to `access_mode: mirrored` with a `drive_id`
   (`agnes admin sharepoint scope set-mode <id> --all --mode mirrored`, or `PATCH …/scopes/bulk`).
4. Admin-written grants on mirrored collections removed — they are additive and the sync never touches them.
5. The Entra app has full control on the connected sites (`Sites.Selected` with FullControl, or
   `Sites.FullControl.All`) for `/permissions` and the unique-permission probe, **plus application
   `GroupMember.Read.All`**. Read-only `Sites.Selected` is enough to crawl, not to mirror. Microsoft sign-in and
   login-time group sync are **not** required.
6. Every SharePoint user who should see anything has an Agnes account under the same email; site groups in use are
   mapped via `acl_site_group_map`.

---

## 4. Gaps in the guarantee "never surface knowledge a user cannot open in SharePoint"

Even with every precondition met:

- **Granularity.** Only the scope root and broken-inheritance folders are expressed. Item-level sharing — the common
  ad-hoc pattern — leads to *exclusion*, so the knowledge is lost for everyone rather than restricted to the right
  people. Sharing links are never honored.
- **Revocation lag.** Root permission change: ≤ 4 h. New unique-permission file or folder: served to the scope's
  audience until the next daily sweep. Failed syncs: up to `max_stale_hours` (72) + interval before suspension.
  No Graph sharing-change signal is used (neither `Prefer: deltashowsharingchanges` nor `includesecuritywebhooks`).
- **Failed group expansion is sticky.** A `transitiveMembers` error keeps the previous membership and marks the scope
  `stale`, not failed, so the `must_not` suspension never fires for it (`acl_sync.py:1055`).
- **Login-time memberships** (`microsoft_sync`) refresh only when that user signs in with Microsoft.
- **Creator ownership.** A scope collection's `created_by` is the confirming admin (`admin_sharepoint.py:1108`), who
  keeps access through the ownership rule regardless of SharePoint.
- **Alias leftovers.** `fact_alias_sources` is not cleaned when claims are deleted (`delete_claims_for_file`,
  `facts_pg.py:1699`) or moved (`reassign_file_corpus`, `:1745`); a name taken from a purged or re-zoned document can
  still show to readers of the old collection while the fact stays visible through other evidence.
- **Not tier-aware.** `/api/knowledge/search`, MCP `knowledge_search` and `agnes pull` filter by collection only
  (matters once audience tiers are used).
- **Deliberate bypasses.** Admin `revealed` corrections return attributes across collections; admin-added grants;
  `include_excluded_subtrees` (honored by the crawler without re-checking the mode, `crawler.py:3025`).
- **Freeze when off.** With `sharepoint.enabled=false` the sync no-ops and existing mirrored grants stay as they were
  — no staleness suspension.
- **Derived copies** (chat transcripts, corporate memory, digests, artifacts) are outside the source ACL entirely.

---

## 5. Verifying a deployment

- `GET /api/admin/sharepoint/connections` — every scope's `access_mode`, `drive_id`, `audience_classes`; the
  connection's `acl_sync_last_run`, `acl_sync_last_success_at`, `acl_zones`, `acl_site_group_map`.
- `agnes admin sharepoint acl-snapshot <id>` — which principal kinds actually sit on each scope root (captured for
  `manual` scopes too — the cheap way to size a switch to `mirrored`).
- `/admin/server-config` — `facts.*`, `acl_sync.*`, `auth.*`.
- `/admin/access` — grants per collection, and "Simulate a person".
- [`scripts/leak_matrix.py`](leak-matrix.md) — what each persona's credential actually reads.

---

## 6. Where the documentation and the code disagree

| doc says | code does |
|---|---|
| `unstructured-data-permissions.md` §6: login-time Entra sync and ACL mirroring use separate group rows | both key the group `entra:<oid>` (`src/entra_identity.py:21`, `app/auth/microsoft_group_sync.py:232`) |
| same doc §7: SharePoint site groups are never mirrored | mirrored when mapped in `acl_site_group_map` (`acl_sync.py:828`) |
| same doc §4: claims are tagged with an audience at index time; re-index to retag | the built-in pipeline never tags (`facts_extraction.py:3375`); only an external `POST /api/facts/ingest` producer can |
| `acl_sync.py:61` "weekly" sweep, fallback 7 days | switch default is 1 day |
| `acl_sync.py:1041` "no scope row carries a drive_id" | `drive_id` is required for mirrored scopes |
| `ingest_gate.py:4-9` external-producer env handoff | removed |
| scheduler / worker-runtime docstrings mention `extraction.enabled` | retired in favor of `sharepoint.enabled` (`app/instance_config.py:3215`) |
