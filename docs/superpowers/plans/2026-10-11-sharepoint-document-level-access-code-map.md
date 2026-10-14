# Code map: SharePoint document-level access (companion of the 2026-10-11 implementation plan)

Tree: branch `knowledge-graph-ACL` at `e9492a3dcf` (main merged, main tip `6e78da5240`). Read-only survey, 2026-10-10.
Design: `docs/superpowers/specs/2026-09-30-sharepoint-document-level-access-design.md` (v5), with **O1 = (b)**: an entity
with no readable source does not exist for the caller (D8 stands).

Conventions: paths relative to repo root; line numbers are current; "~" = inferred, not verified by reading/running.
Size: S < 50 lines, M < 300, L more. Spot-checked directly: `acl_sync.py:450`, `corpus_chunks_pg.py:531`,
`graph_pg.py:1900`, `crawler.py:5412`, `:6630`, `agent_memory.py:312`, migration head `0264`, `0079` unique constraint,
deletion of `kinds_next_action_mining.py` and `knowledge_pg.py`.

## 0. Headline findings (things that change the plan, not just line numbers)

1. **None of §3.3 exists.** No `sp_drives`, `sp_acl_sets`, `sp_acl_set_principals`, `sp_file_bindings`, `sp_site_policies*`,
   `corpus_files.sp_origin`, `node_alias_sources.corpus_file_id`, `principal_identities`, `mirrored_acl`, `requested_gen`,
   `lease_epoch`, Graph rate limiter, or any `Prefer` header / `$select` in `connectors/sharepoint/`. The source-native
   PRs (#3427–#3430) left only a human-caller resolver and patterns, **no identity store / snapshot engine / ACL mirror**,
   so O3 (b) has no store to build on — it is all new (L).
2. **Folder Reindex is merged** (#3643, #3651, #3653), the design still calls it open. It authorizes per collection and
   counts every file (D13 conflict). O4(a) has three gaps: a brand-new folder has 0 readable docs; reindexed files land
   `unverified` so "new/changed" counts are counts nobody can read; a second requester joins the first job via the
   idempotency key and sees its counts. Only **one** MCP tool exists (`collection_folder_reindex`), not two.
3. **Corporate memory was rebuilt** (M2–M7: #3862, #3874, #3961, #3959, #4021, #4022, #4046, switch #3827). H3's
   citations are gone (`app/worker/kinds_next_action_mining.py` deleted in 2e57ccf4e0; `knowledge_items` dropped by
   migration `0263`, `src/repositories/knowledge_pg.py` deleted). New facts: proposals can **auto-apply**
   (`src/corporate_memory/policy.py:22-46`), default audience is `all`, and nothing in `src/corporate_memory` carries
   `corpus_file` provenance. The D14/H3 manifest must target `memory_signals` → `improvement_proposal_evidence` →
   `memory_item_revisions`.
4. **No drive id is stored per file.** `corpus_file_sources.source_stable_id = "graph:{item.id}"`; drive comes from the
   scope only for drive/folder scopes. **Site scopes cannot be backfilled from stored data** — §7's backfill line is wrong
   for them; bindings must come from the delta walk. Also the upload API accepts caller-supplied `source_stable_ids`, so
   `graph:` is spoofable as an origin marker.
5. **No transaction seam for "chunks + binding in one transaction".** File upsert (`app/api/collections.py:1345`), chunk
   delete/add (`src/ingest/runner.py:102`, `:124`) are separate repo calls/connections. New boundary needed (L).
6. **Identity:** `user_external_identities` already has `UNIQUE(provider_type, tenant_id, subject)` (oid column is named
   `subject`). Gap: a sign-in from a **different tenant/provider silently replaces** the binding (`sso.py:391-418`) — must
   become refuse or audited relink + snapshot drop.
7. **Unattended runs today act as the agent owner**: scheduled runs, inbound webhook triggers, manual "run now" of a
   schedule (`app/api/agent_schedules.py:461-470, 531-532, 628-640`; `app/api/agent_triggers.py:781-850`). Under D16 they
   must read no SharePoint. (Corrected 2026-10-12: Slack channels bound to an agent run as the mentioner, not the
   owner; see §2.9.)
8. **Surfaces missing from §4:** collection-derived SQL tables (xlsx/csv → `table_registry`, visible via
   `src/rbac.py:384-387` on collection grant); `agnes pull` memory bundles (`app/api/sync.py:2813`); agent output file
   links (#3582, `app/auth/agent_file_link.py`); admin SharePoint wizard (`tree`, `tree/search`, shard/split plan) which
   by nature shows names (D2 needs an explicit exception); `/api/graph/ingest-runs` `review_items[]` with claim values;
   `/admin/data-sources` resolving doc ids to file names; `GET /api/admin/source-connections/{id}` raw config paths.
9. **Two/three cursors per drive today**: crawl `delta_links` per target (`drive_id` or `drive_id:folder_item_id`) in
   `state_store`, per-shard rows, plus webhook `config.extraction.webhook_delta_cursors`. "One cursor per drive" removes
   folder-delta targets and the shard planner on the fast path.
10. **Stale design claims:** ACL interval is *not* read once at scheduler start (scheduler re-derives rows every 60 s,
    `services/scheduler/__main__.py:1563-1577`); `_graph_get` transport errors are not swallowed but **escape** (only
    `SharePointGraphError` is caught, so the whole ACL job fails before `_handle_staleness`); the webhook secret mint is at
    `admin_sharepoint.py:4007-4053` (`:671` is only the server-written-keys list).
11. **Env-var config that violates the runtime-config rule** (touch only if the plan edits them):
    `AGNES_SP_SUBSCRIPTION_DAYS`, `AGNES_SP_SUBSCRIPTION_RENEW_WITHIN_HOURS` (`subscriptions.py:171-198`),
    `AGNES_EXTRACTION_CONCURRENCY` (`app/worker/runtime.py:306`), `AGNES_ACL_SYNC_INTERVAL_HOURS`
    (`scheduler/__main__.py:406`), `SCHEDULER_EXTRACTION_SCHEDULE` (:372), `SCHEDULER_SUBSCRIPTION_RENEWAL_SCHEDULE`
    (:742), `AGNES_ACL_GUARANTEE_MODE`.

Recurring theme: **no repo or retrieval call carries the caller's identity** — only corpus-id lists. Threading the human
caller down to SQL is the first enabling change for every surface.

---

## 1. Read-path authorization

| Symbol | file:line | Today | Design change | Size |
|---|---|---|---|---|
| `accessible_collection_ids` | `app/auth/access.py:1005-1036` | `get_accessible_ids(COLLECTION)`; **admin → `None` at :1020-1021** ("all"); restricted Principal → granted set only (:1022); user → grants ∪ owned (cap 100k). | Stays a container check. Every caller that treats `None` as "no filter" must still apply the SP predicate (D2). | S here, L across callers |
| `can_access_collection` | `app/auth/access.py:974-993` | admin / grant / owner. | Container check only; SP files need the per-file predicate on top. | S |
| `require_collection_access` | `app/auth/access.py:~1095` | Route dependency, admin short-circuit. | D13: 404 when caller reads 0 docs of an SP collection. | M |
| `_document_text_visible` (audience tier) | `app/api/collections.py:2518-2540` | Collection-grained; admin bypass at :2535-2536. | No admin bypass for SP-bound; fold into per-file check. | S |
| `_readable_file_or_404` | `app/api/collections.py:2543-2580` | Collection access OR Principal holding it OR **per-file `CORPUS_FILE` grant** (:2573-2580). | Natural home of `can_read_file`. Per-file grant must not widen SP-bound files. | M |
| Admin gate context var (#3893) | `app/auth/admin_gate.py` (`run_with_gate_state`, `is_admin_closed_subject`); honoured at `access.py:584`, `:615` | Closes admin god-mode per transport for agent runs. | ~ Possible seam for D2, but subject-scoped to the owner; not the human-caller rule. | — |
| Human-caller resolution (paved) | `src/access_policy.py:578-625` `_resolve_identity`; `src/source_access/principal.py:120-141` `resolve_passthrough_human` | Maps principal → (user_id, email, groups): `AgentPrincipal` → caller; viewer for data-app; refuses `SessionPrincipal`; `resolve_passthrough_human` refuses agent PAT. Owner fallback at `access_policy.py:613`. | Lift into one "SharePoint identity of this principal" helper: `AgentPrincipal` → `caller_user_id` (never owner, fail closed if None); `agent_pat` → issuer narrowed by agent scope; system/scheduler → none. | M |

**Callers of `accessible_collection_ids`:**

| Surface | file:line | Purpose |
|---|---|---|
| Collections REST | `app/api/collections.py:363` (`_accessible_corpus_ids` :354-367) | Shared resolver; reused by `/api/collections/search` (:510), `/api/knowledge/search` (`knowledge_search.py:311-313`), pull manifest (`sync.py:2739-2745`) |
| Collections REST | `app/api/collections.py:375` | `GET /api/collections` |
| Chat | `app/chat/document_links.py:112` (+ per-file grants :114-119) | Citation filename match |
| Web Library | `app/web/router.py:3268` | `/library/facets/{facet}` typeahead |
| Agents | `app/services/agent_ingredients.py:171` (+ `count_by_corpus` :185) | Agent builder collection list with counts |
| Agents | `app/services/agent_recipient_reach.py:68` | Recipient reach of shared agent ingredients |
| Workspace prompt | `src/claude_md.py:353` (+ counts :367) | Collections and counts in generated CLAUDE.md |
| Tables RBAC | `src/rbac.py:384-387` `_acc_cols` | Collection-derived SQL tables (**not in §4**) |
| Graph | `src/repositories/graph_pg.py:536-538` `_readable_ids` (14 sites) | All fact-graph reads |

`can_access_collection` / `require_collection_access` also at: `collections.py` (13×), `app/web/router.py:3803, 4217,
4266, 4301, 4538`, `app/api/collection_folder_reindex.py:217, 247, 338`, `knowledge_search.py:471`, `ontology.py:261`,
`stack.py:327`, `app/worker/kinds.py:1923`.

---

## 2. Enforcement surfaces (§4)

### 2.1 Knowledge search (REST + MCP) — the "before the cap" points

| Item | file:line | Today | Where the predicate goes | Size |
|---|---|---|---|---|
| `search_candidates` | `src/repositories/corpus_chunks_pg.py:513-536` | CTE `matched`: `WHERE corpus_id = ANY(:corpus_ids) AND tsvector @@ … {scope_sql} LIMIT :rank_cap` (**cap at :531**), then `ranked … LIMIT :limit` (:535). | **Inside `matched`, next to `{scope_sql}` (:530), before `LIMIT :rank_cap`.** Template: `_path_prefix_clause` (:569-599) already emits `file_id IN (SELECT … FROM corpus_files …)`; add a sibling `_sp_read_clause`. | M |
| `_any_term_candidates` | `corpus_chunks_pg.py:601-720` | Per-term legs `LIMIT :per_term` (:677-683) + fill leg `LIMIT :limit` (:688-694). | Same fragment in **every leg** (next to `{scope_sql} {exclude_leg_sql}` at :681, :692). | S |
| `search_by_filename` | `corpus_chunks_pg.py:722-784` | `corpus_files cf JOIN corpus_chunks cc … ILIKE … {scope_sql} ORDER BY … LIMIT :limit` (:776-782). | Predicate on `cf.id` in that WHERE. | S |
| `count_for_corpora` | `corpus_chunks_pg.py:325-340` | Raw `COUNT(*)`; used only for `SearchQueryTooBroad` 422 `chunk_count`. | Readable-only count, or drop the number (D13). | S |
| `list_embeddings_for_ids` | `corpus_chunks_pg.py:342-357` | Chunk ids from already-filtered shortlist. | Safe once candidates filtered; add defensive predicate per §4 "every embedding fetch". | S |
| Retrieval orchestration | `src/ingest/retrieval.py:745-975` `_search_with_meta`; public `search_with_meta` :978, `search` :992 | Cap `min(max_candidate_chunks, search_max_chunks)` :826; body :827; filename :837; count :863; embeddings :885; `filenames_for_ids` ~:920-935. Takes corpus ids only. (#3785 wrapped it in a token memo; no semantic change.) | Thread the human caller through to repo calls. | M |
| Dead-ish caller | `src/search/unified.py:37-40` `_chunk_search` | Used only when `chunk_hits is None`; sole caller `knowledge_search.py:409` always passes hits. | Remove or add user. | S |
| `/api/collections/search` | `app/api/collections.py:454-627` | `search_with_meta(allowed, …)` :525; **audience tier applied after the k-limit** (:581-591, short results); `searched_collections` :625. | Tier + SP predicate into SQL; count only collections with ≥1 readable doc. | M |
| `/api/knowledge/search` | `app/api/knowledge_search.py:273-465` | `search_with_meta` :328; **no `_document_text_visible` at all (H7 confirmed)**; `searched_collections` :461; memory leg :397-405. | Predicate + tier. | S-M |
| MCP | `app/api/mcp/foundation_tools.py:1938` `collections_search`, :2040 `knowledge_search` | HTTP wrappers (:2031, :2082). | Inherit. | — |
| DuckDB sibling | `src/repositories/corpus_chunks.py` (registry `src/repositories/__init__.py:636`, frozen pair) | — | ~ Fail closed / typed 501 for SP. | S |

### 2.2 Collections (`app/api/collections.py`) and Library

| Item | file:line | Today | Design change | Size |
|---|---|---|---|---|
| Collection list | :370-377 (`_collection_out` :171-200, no counts) | Grant filter. | Hide collections with 0 readable docs (D13, §3.7). | M |
| Collection detail | :654-674 → `collection_detail_payload` :628-651 (`list_for_corpus` :644, `count_for_corpus` :645) | Unfiltered list + count; reused by `build_library_detail`. | Predicate on both. | S |
| File list | :2041-2090 (`count_for_corpus` :2078, `list_for_corpus` :2079) | Both build WHERE via `CorpusFilesPgRepository._filter_clause` (`src/repositories/corpus_files_pg.py:150-167`). | **Single insertion point `_filter_clause`** covers list + count before LIMIT/OFFSET. | S |
| Preview | :2712-2870 (`_readable_file_or_404` :2749; tier :2767; text `list_text_for_file` :2709) | Returns `filename`/`size_bytes` before the tier check. | `can_read_file` → 404, not metadata-only. | S |
| Raw | :2871-2925 (:2891, tier :2892) | — | Same gate. | S |
| Publish file as artifact | :2928-2995 (:2956, :2957) | — | Same gate (D17 allows the copy). | S |
| Move | :2147-2315 (target check :2188; into source-managed refused :2198-2200) | **Move out allowed**; repoints chunks/claims `corpus_id`. `corpus_file_sources.corpus_id` unchanged (`corpus_files_pg.py:450-457`). | `sp_origin` on the file survives; predicate keyed on file. | M |
| Source-managed refusal | `source_managing_connection` :1575-1633, `_refuse_source_managed` :1635; used :1758-1760 (upload), :929-931 (PATCH), :2198 (move) | Derived from `config.scopes[].collection_id`; unticking a scope makes it ordinary. | Not an origin marker → `sp_origin` needed. | — |
| Upload accepts `source_stable_ids` | :1671, :1714-1733 | Caller can put `graph:…` on an ordinary upload. | Set `sp_origin` only in crawler + folder-reindex writer; classify legacy `graph:` rows outside scope/zone collections as `sharepoint_pending`. | M |
| `count_by_corpus` (unfiltered GROUP BY) | `src/repositories/corpus_files_pg.py:251`; consumers `app/library_model.py:1577, 1643`, `agent_ingredients.py:185`, `src/claude_md.py:367`, `app/services/artefact_access.py:189`, `app/resource_types.py:761, 986` (:792 previews filenames to admins) | Counts all files. | Readable-only (D13); admin views D2. | M |
| Web Library routes | `app/web/router.py:4178` peek (:4220), :4226 matching-files (:4269), :4275 `/library/{slug}` (:4327, :4355), :3780 `_resolve_library_file`, :4495 facts | — | Same `_filter_clause` predicate. | M |
| Admin graph dry-run doc text | `app/api/ontology.py:245-266` | Admin reads full chunk text. | D2: predicate. | S |
| Admin grant picker | `app/api/access.py:217-226` `_search_corpus_files` | Searches **all** filenames. | D2. | S |
| Stack add | `app/api/stack.py:343` | First filename + count. | Predicate. | S |
| MCP | `foundation_tools.py:1799` `collections_list`, :1831 `collection_get` (#3650 paging), :3522 `collection_file_read`, :3570, :3592, :3641 | HTTP wrappers. | Inherit. | — |
| Collection-derived SQL tables | `collections.py` `_purge_derived_tabular_rows` :676+; visibility `src/rbac.py:374-387` | xlsx/csv uploads become `table_registry` rows under a collection grant. ~ H6 says SP files are stored as `.md`, so SP spreadsheets should not take this branch — verify before deciding. | Add a §4 row (or confirm H6 closes it). | S-M |

### 2.3 Chat document links

| Item | file:line | Today | Change | Size |
|---|---|---|---|---|
| `resolve_document_matches` | `app/chat/document_links.py:73-150` (ACL :108-138) → `corpus_files_repo().match_filenames` (`corpus_files_pg.py:279-335`, ranked `LIMIT`) | Admin `None` = all; per-file grants added. | Predicate in `match_filenames` WHERE before LIMIT; no admin bypass; grants don't add SP files. | S-M |
| Callers | `app/chat/manager.py:61/~5961`, `app/api/chat.py:42/2642`, `app/api/chat_citation.py:480-540` (`_document` returns filename, path, collection, size, ambiguous candidates) | — | Inherit; candidates readable only. | — |
| #3927 chat file routes | `app/api/chat_session_files.py:1014-1935` | Session/sandbox files, gated by `require_chat_access`. | ~ Not corpus; relevant only to D19. | — |

### 2.4 Fact graph (`src/repositories/graph_pg.py`) — O1(b)

Single choke point: **`_visibility_predicate(column, is_admin)` at :1900** (`corpus_id = ANY(:readable)` + audience tier;
admin → `TRUE`). Every claims CTE it reads selects only `corpus_id, audience`, never `corpus_file_id`. Change = take the
claim alias, add `c.corpus_file_id` per-file predicate for SP-origin files (also for admins), add `corpus_file_id` to every
CTE. Node labels have no stored canonical name: `MIN(natural_key)` / `ORDER BY natural_key LIMIT 1` over `node_aliases`.

| Method | Line | Today | Predicate placement / note | Size |
|---|---|---|---|---|
| `_readable_ids`, `_audience_context` | :529, :544 | Collection set; `None` = admin. | Sibling resolving readable SP files for the human caller. | M |
| `_visibility_predicate` | :1900 | See above. | Add file predicate keyed on `sp_origin`; no admin bypass. | M |
| `_alias_readable_sql` | :1956 | Alias visible if revealed or any `node_alias_sources.corpus_id` readable; admin `TRUE`. | Readable via `node_alias_sources.corpus_file_id`; legacy collection-only rows for SP collections hidden; `revealed` OR not for SP aliases. | M |
| `_subject_status` / `_is_visible` | :1986 / :2063 | One query → withheld/revealed/has_claim_visibility; missing = unreadable → `SubjectNotFound` (404). `revealed` alone makes visible. | Predicate inside `relevant_claims` (:2019-2037). `revealed` must not make an SP-only entity exist (D8). | S |
| `_node_visible_sql` / `_subject_statuses` | :2068 / :2104 (CTE :2083-2089, :2125-2141) | Inline/batched forms. | Same. | S |
| `_projection_cte_sql` / `_project_subjects` | :2177 / :2270 (`t.revealed OR …` ~:2312) | Attributes, aliases, `claim_count` from visible claims; revealed projects all. | Predicate in `counted_claims`; drop `revealed OR` for SP claims. After truncation, no cap issue. | S |
| `search` | :2343 | Candidate CTE over readable aliases `LIMIT candidate_cap+1`; `n_candidates` count; `results LIMIT limit+1`. | In candidate `alias_readable` (before cap and count), `counted_claims`, `endpoint_claims`, `all_evidence` c3. | M |
| `neighbors` | :2689 (fanout `LIMIT` :2790; depth probe :2912) | Root via `_subject_status`; per-hop `EXISTS(claims … vis)`. | `vis` in both EXISTS before fanout LIMIT. | S |
| `claims` | :2996 (`LIMIT :fetch_cap` :3070) | Revealed → clause `TRUE`. | Predicate before cap; revealed still filters SP claims. | S |
| `_shape_claim` | :3094 | Python `is_admin or corpus_id in readable`; revealed+unreadable returns attrs/`corpus_file_id`/date with quote blanked. | Per-file readable set; unreadable SP claim never returned. | S |
| `_inline_claims` | :3133 (`WHERE t.revealed OR vis` :3188) | `rn <= window`. | Before `ROW_NUMBER`. | S |
| `edges` / `_edge_rows` | :3236 / :3397 (`LIMIT` :3456) | `edge_visible` CTE + `src_ok`/`dst_ok`. | Through CTE; already before LIMIT. | S |
| `_visible_nodes_for_corpus_cte` | :3482 | From `node_collection_membership` (per collection) or claims fallback; admin short-circuit. | Per-collection membership can't express per-file; SP collections need claims scan or per-file stats. | L |
| `_visible_edges_for_corpus_cte` | :4221 | Same with `edge_collection_membership`. | Same. | M |
| `count_visible_nodes_by_type` / `_edges_by_type` | :3672 / :3708 | COUNT over CTE. | Predicate inside CTE. | S |
| `facet_values` | :3767 (`MIN` :3822) | `/api/graph/facets`; `limit_per_type` in Python. | `readable_claims` + labels from readable-file aliases. | S |
| `facet_values_for_collections` | :3855 (`MIN` :3913) | ~ No live caller. | Fix or delete. | S |
| `_facet_top_values_sql` | :3936 (`q` branch `MIN` :3967; menu :3999) | **H7 leak (1)**: `MIN(natural_key)` over ALL aliases. | Readable labels; typeahead `ILIKE` on readable labels before `ROW_NUMBER <= limit`. | M |
| `facet_top_values_for_collections` | :4011 | Scoped by `corpus_ids`; `node_collection_membership.documents_count`; no tiers, no corrections. | Readable claims with tiers + `wrong`/`restricted` before rank/limit; loses 2026-09-03 perf fix → needs new cheap path (~ per-file membership). | L |
| `facet_membership_for_collections` | :4134 (`MIN` :4156) | Plain claims join, no visibility/corrections/provenance. | Full predicate. | M |
| `count_visible_nodes_for_collection(s)` / edges | :4170 / :4183 / :4324 | COUNT over corpus CTE (edges ~ no caller). | Follows CTE. | S |
| `approximate_counts_for_collections` | :4349 | Admin-only, `graph_collection_stats` or GROUP BY, no visibility. | Can't serve SP under D2. | M |
| `claims_count_by_file` | :4422 | Internal (facts extraction). | No change. | — |
| `file_graph_summary` | :4453 (`via_file_grant` widening :4500; sole-alias fallback `HAVING COUNT(*)=1` :4715; `LIMIT fetch_cap` :4759) | — | Predicate in `file_claims`, `other_rows`; replace `via_file_grant` widening. | M |
| `collection_graph_summary` | :4886 (admin `_maintained_type_counts_for_collection` :4850; `sv_candidates` EXISTS without visibility, `LIMIT 50` ~:5034, re-checked :5344-5377; labels :5097; attrs :5125) | — | Admin fast path can't serve SP; ~ minor shortfall oracle at `LIMIT 50`. | M |
| `_review_items_for_corpus`, `_single_valued_review_items_for_corpus`, `_subject_label` | :5231, :5308, :5407 | Re-check via `_subject_status`. | Follows helpers. | S |
| `natural_keys_for` | :5550 | Unchecked; stored into `corrections.natural_keys` (admin). | D2 admin view. | S |

**Schema** (`src/models/graph.py`): `claims` :109 has `corpus_file_id` NOT NULL, FK `corpus_files` ON DELETE CASCADE
(:142), indexed. `nodes` :31, `node_aliases` :49, `edges` :95, `corrections` :160 — no file id. **`node_alias_sources` :73
— PK `(type, natural_key, corpus_id)`, no `corpus_file_id`.** `graph_ingest_runs` :183 — `corpus_ids` JSONB + GIN (#3872,
migration `0230`). Per-collection stats tables: `src/models/graph_collection_stats.py:38/51/65/74`. Migrations: `0076`,
`0084` (alias sources + collection backfill), `0085`, `0086`, `0105`, `0111`, `0165` (rename + compat view
`fact_alias_sources` with explicit column list :130; dropped by `0166` cleanup). Adding `corpus_file_id` also needs PK
change, `scripts/migrate_duckdb_to_pg/__init__.py:166`, and the consolidation upsert.

**Alias writes** (insert-only, `ON CONFLICT DO NOTHING`, per collection): `create_node` :907, `add_alias` :947,
`add_alias_source` :970, `ingest_batch._write_evidence` :6273 (loop :6426-6436, `frow` = file row, file id in scope).
Rewritten by `src/repositories/sharepoint_collection_consolidation_pg.py:~182`. `reassign_file_corpus` :1768 moves claims,
not alias sources. Rows shrink **only by cascade** when `sweep_orphans` (:5443) deletes a node.

**Delete/replace paths that do not touch `node_alias_sources`** (each needs `DELETE … WHERE corpus_file_id` + orphan-alias
delete in the same transaction as the claims delete — M-L total):
`collections.py:1345 _upsert_corpus_file` → `_purge_children_and_content` :1167 → `_purge_facts_claims_for_replaced_file`
:1127 → `graph_pg.delete_claims_for_file` :1722 → `_sweep_facts_orphans_after_delete` :1082; crawler replace
(`crawler.py:3527` same path); crawler delete `crawler.py:3610` → `_purge_file_row`; hand delete `collections.py:2315`,
`:2346`, collection delete :1071; `src/ingest/bundle.py:291`; ingest replace mode `graph_pg.py:~6186`.

**Callers:** REST `app/api/graph.py` — `GET /facets` :137, `/type-map` :169, `POST /search` :199, `/neighbors` :253,
`/edges` :291, `GET /{id}/claims` :340, corrections `PUT`/`DELETE` :903/:947, `GET /corrections` :966, `GET /ingest-runs`
:991 (admin; returns `review_items[]` with claim values, `claims_rejected[].node_id/doc_id`), legacy `/api/facts/*` :1041.
MCP `foundation_tools.py` via `_graph_caller` :1290 (may yield `AgentPrincipal` → must use human caller): `graph_search`
:3685, `graph_type_map` :3771, `graph_facets` :3807, `graph_neighbors` :3844, `graph_edges` :3932, `graph_claims` :4026.
CLI `cli/commands/graph.py` (REST). Library: `app/library_model.py:311`, :1547-1611 (own `_visible_ids`; admin →
`approximate_counts_for_collections` :1562; others :1565; facets :1604, :1611); `app/api/library.py:240`;
`app/web/router.py:3233` typeahead (~:3272, admin passes `None`), :3919 `file_graph_summary`, :4025
`collection_graph_summary` with TTL cache keyed `(corpus_id, user_id, offset, corpus_graph_version)` (~:3991-4002) —
**not invalidated on ACL change** (violates §3.6 cache rule).

**Corrections:** stored in `corrections` (`subject_kind, subject_id`, verdict `wrong|restricted|revealed`), written
`graph_pg.py:1816`, `:1857`, admin-only. `wrong`/`restricted` not applied in `facet_top_values_for_collections` /
`facet_membership_for_collections` (H7). `revealed` widens: (1) visible with no readable claim; (2) projects all
attrs/aliases; (3) `claims()`/`_inline_claims` return every claim with attrs; (4) **`_reattach_correction` :5587 moves an
orphaned `revealed` onto a newly minted subject with the same natural key**, so a later SP extraction inherits it. Fix:
predicate on SP-bound claims/aliases regardless of `revealed` (S-M).

Test `tests/db_pg/test_graph_read_pg.py:561` `test_s6_nonexistent_and_unreadable_ids_404_identically` stays as written
under O1(b). PR #2752 (fragmentation report) changes no read path; `scripts/facts_fragmentation_report.py` reads all aliases
unfiltered (operator tool).

### 2.5 Maintained digests

| Item | file:line | Today | Change | Size |
|---|---|---|---|---|
| Prompt build | `src/knowledge_digests.py:187-220` `_build_prompt` | **Previous `output_md` fed forward (:198-200)** + every chunk of every source corpus (`_list_chunks` :138-141, :203-207); char budget truncates :208-209. | Per-version dependency manifest `(corpus_file_id, sha256)`; no feed-forward across removed dependency; rebuild when source set shrinks. | M |
| Fingerprint | :169-180 | md5(instructions + per-corpus fingerprint). | Derive from manifest. | S |
| Pass budget (#3914) | :223-333 (budget :269-277, `extract_json(timeout_s=…)` :312, `set_generated` :322) | Timeout only. | Manifest write next to `set_generated`. | — |
| Reader routes | `app/api/knowledge_search.py:519-538` `_caller_can_read_digest` (admin short-circuit), :541-586 `GET /digests`, :589-637 `GET /digests/{id}/content` | Digest grant only. | + caller reads every dependency, else 404 (D14); no admin bypass. | M |
| Admin CRUD | `app/api/knowledge_digests.py:240` (280-char preview), :282 (full `output_md`), :250/:295/:335; MCP `foundation_tools.py:6733+` (registered :968-974) | Admin sees text. | D2: hide `output_md` unless admin reads deps. | S |
| Manifest entry | `app/api/sync.py:2767-2810` `_digest_entries` | Grant filter. | Same check + D7. | S |
| Storage | `knowledge_digests` is a **frozen DuckDB/PG pair** (`src/repositories/__init__.py:725`) | — | ~ Put manifest in a new PG-only table to avoid DuckDB stubs. | S |

### 2.6 Corporate memory (rebuilt; behind `corporate_memory_v2`)

| Stage | file:line | Today | Change | Size |
|---|---|---|---|---|
| Storage | `src/models/memory_items.py:25-90` (`memory_items`, `memory_item_revisions` with audience default `'all'`, `memory_item_domains`, `memory_item_usage`); repo `src/repositories/memory_items_pg.py` (`list_active_for_delivery` :278) | — | New `memory_item_dependencies(item_id, revision, corpus_file_id, sha256)` filled in `review.py:_apply` (:84-127). | M |
| Auto-apply | `src/corporate_memory/policy.py:22-46`; called `improvement_agent.py:108`, applied `review.py:238-250` | `approval_policy: auto` + ≥`min_distinct_users` (2), or `trust_upstream_approval` + Kai `approved_upstream`. | H3's "always pending" no longer true; manifest must exist before auto-apply. | S |
| Signals: session analysis | `app/worker/kinds_session_facets.py:661, 673`; `services/session_processors/facets.py:367, 398` → `src/corporate_memory/capture.py:92` → `signal_pass.py:182` → `memory_signals` (`src/models/memory_signals.py:12`) | Chat corpus feeds only message `content`, not tool outputs (`kinds_session_facets.py:337-341`); ~ assistant text can restate SP facts. | Attach SP files behind evidence turns (per-turn mark, §2.10) to the signal. | M |
| Signals: in-chat capture (M5a) | `src/corporate_memory/explicit_capture.py:67-93`; `app/api/agent_memory.py:173-226` | Direct signal with turn. | Copy turn's SP manifest. | S |
| Signals: Kai notes (M5b) | `src/corporate_memory/external_kb.py:75-195` via `app/api/semantic_sources_refresh.py:93` | External KB. | ~ No SP origin. | — |
| Proposal evidence | `src/models/improvement_proposals.py:12, 42`; `improvement_agent.py:54-66`; admin review `app/api/memory_review.py:253-392` (shows quotes) | — | Union of signal manifests onto proposal; admin quotes = H4 residual. | M |
| Delivery funnel | `src/corporate_memory/delivery.py`: `admits` :39, `_people_behind` :122 (owner ∩ caller groups for `AgentPrincipal`), `audience_for` :136/:139 (admin `domain_ids=None`), `select_items` :166, `agent_bundle` :174, `domain_bundle` :203 | — | **Read-time check here**: drop item unless every manifest file is in `readable_sp_files(caller)` with matching sha. Caller only, never owner. | M |
| Bypassing readers | `src/corporate_memory/domain_items.py:8-35` (used by `app/library_model.py:2242`, `app/web/router.py:4612`, `app/api/stack_views.py:326, 413`, `app/api/memory_domains.py:182, 256`, `app/services/data_packages_overview.py:159`, `app/services/agent_ingredients.py:145`, `app/resource_types.py:508`); pull `app/api/sync.py:2813-2835` `_memory_items_domains_section` | `audience=None` skips `admits()`; counts reveal items. | Same predicate (D13). | S-M |
| Injection surfaces | `app/chat/memory_rules.py:38-110` (called `manager.py:3751`, `:4064`); Kai tarball `app/api/kai.py:1455-1482`; `app/main.py:2185`; `GET /api/memory/bundle` `app/api/memory.py:74-140`; search leg `src/corporate_memory/search.py:39` | All via funnel. | Covered by funnel; leak test each. | — |
| Possible hook | `src/corporate_memory/withdrawal.py` `withdraw_evidence` | — | ~ Could withdraw SP-dependent evidence. | — |

Next-action mining: **deleted** (2e57ccf4e0). `POST accept_next_action` (`app/api/chat.py:1767`) records only a usage
event; `src/next_actions.py` is a leftover helper. H3 mining row can be dropped from §4.

### 2.7 Agent memory notebooks

| Item | file:line | Today | Change | Size |
|---|---|---|---|---|
| Write | `app/api/agent_memory.py:227-346`; status :312 `"pending" if scope == ORGANIZATION_SCOPE or mode != "auto" else "active"`; `source_turn_id`/`source_message_id` :313-325 only while turn open | auto → active immediately (H7 leak 2). | New `agent_memory_dependencies(memory_id, corpus_file_id, sha256)` from the turn's SP set; ~ session-wide set if no turn. | M |
| Load (native) | `app/chat/agent_profile.py:1116-1146` `_rendered_memories_with_count` (`list_active` :1127), `render_memories` :1148, `materialize_memories` :1164; called `manager.py:4048-4050` | Every active note to every session. | **Single check point**: pass human caller, filter by manifest before `select_in_budget`. | M |
| Load (Kai) | `app/api/kai.py:1350`, :1615-1627 | No caller. | Same filter. | S |
| Owner views / counts | `app/chat/user_memory.py:216-221`; `app/api/agents_admin.py:1694-1706`, routes :1738-1869 | ~ Owner sees notes other callers wrote. | Filter or mark hidden. | S |
| Repo/model | `src/repositories/agent_memories_pg.py:77`; `src/models/agents.py:239-244` | — | Manifest table + model. | S |

### 2.8 Shared agents, delegation, run identity (D16, §3.1)

| Item | file:line | Today | Change | Size |
|---|---|---|---|---|
| `AgentPrincipal` | `app/auth/session_principal.py:33-80` | `intersection` from owner/granter; `caller_user_id`/`caller_email` = turn driver. | SP principals from `caller_*` only; fail closed if None. | S |
| Construction | `app/auth/pat_resolver.py:500-562` (`agent_session`), `app/chat/session_identity.py:43-106`, `app/api/agent_tool_approvals.py:97` | Caller from stored session row. | Source of truth; no change. | — |
| PAT entry | `app/auth/dependencies.py:298` `get_current_user` → :404 → `pat_resolver.py:371` `resolve_token_to_user` | `pat`/`agent_pat` → user in `sub`. | — | — |
| Agent PAT | `pat_resolver.py:670-675, 712`; path-only limits :60-76; scope applied by runtime `app/api/agent_runtime.py:303, 384, 421` | Issuer's full identity, `pat_kind='agent_pat'`. | D16: issuer narrowed by agent scope — predicate uses this dict + scope. | S |
| `resolve_agent_authority` | `src/agent_scope_intersection.py:416` (`_owned_collection_ids` :256) | Collection reach from owner. | Extra restriction only. | S |
| Delegation | `app/chat/manager.py:7983` `handle_delegation` | Child runs as original caller (good). | ~ Propagate B's turn SP marks into A's turn. | S |
| Scheduled runs | `app/api/agent_schedules.py:628-640, 531-532` | **Enqueued as owner**, no PAT. | D16 → no SP. **Decision needed.** | S |
| Manual "run now" | `agent_schedules.py:461-470` | Runs as owner even if someone else clicked (`triggered_by_user_id` recorded). | Clicker or none — decide. | S |
| Inbound webhook triggers | `app/api/agent_triggers.py:781-850` | HMAC sender, **as owner**. | No SP. | S |
| Runtime API runs | `agent_runtime.py:927, 1011, 1197` | `owner_email` is actually the caller. | Correct. | — |
| Artifact watch delivery | `app/artifacts/watch_delivery.py:80-130` | Runs agent as the watcher, no PAT. | ~ As that user, or deny — decide. | S |
| #3858 instruction artifact | `src/voice/instructions.py:92-153` `_read_as_owner` | Owner identity for artifact content only. | D17, no change; only owner-identity read path. | — |
| Share previews (#3477/#3882) | `app/services/agent_recipient_reach.py:65-68`; `agent_share_preview.py:399-447` | Per collection. | §3.7: ≥1 readable doc. | S |

### 2.9 Slack / Telegram channel answers (N4; H2 dropped)

Corrected 2026-10-12: N4 (A) keeps today's behaviour, so the only change is the thread notice row.

| Item | file:line | Today | Change | Size |
|---|---|---|---|---|
| Public reply | `services/slack_bot/sink.py:114-137` (`post_thread_reply_with_blocks` :127, `send_thread_reply` :137); attached `events.py:846-873` (`is_dm=False`) | Each frame posted as it arrives. | Buffer when turn has SP mark; private choice to asker. | M |
| Mention handler | `services/slack_bot/events.py:540` `_handle_mention`; binding lookup :605-608 | — | — | — |
| Identity | `events.py` `create_session(user_email=<mentioner>, agent_id=<bound agent>)`; one session per person per thread; `src/access_policy.py::_resolve_identity` binds `caller_user_id` | Every channel = the mentioner, narrowed by the agent's scope when bound. | None (N4). | — |
| Thread notice | `events.py` `_notify_policied_scope` | Names policied tables in a bound agent's scope. | Also name SharePoint collections in scope. | S |
| DM | `events.py:396`, :472 | Private. | None. | — |
| Ephemeral | `services/slack_bot/sender.py:60` `send_ephemeral_to_user` | Text only. | Add blocks. | S |
| Share flow | `blocks.py:77` `share_to_channel_blocks`; `interactivity.py:45` `store_share_answer`, :134 `_on_share` | **Dormant** (no production caller, :35-37), process-local dict. | Shared store + wiring; "post without details" = LLM rewrite. | M |
| Telegram | `services/telegram_bot/bot.py:197-225`; `Surface` has no Telegram (`app/chat/types.py:36-41`) | Commands + notifications only; no group chat surface. | H2 Telegram part has no code to change today. | — |

### 2.10 Past chat transcripts (D19) — per-turn SP mark

| Item | file:line | Today | Change | Size |
|---|---|---|---|---|
| Fresh-sandbox restore | `app/chat/manager.py:5241-5300` `_build_restore_context` (used :5582, staging :5550) | User/assistant `content` only, capped; no tool results. | Skip turns whose SP deps the caller can't read. | S |
| Live / resumed sandbox | `manager.py:4615` `_resume_live`, :4728-4800 `_resume_from_row`; LLM via `app/api/broker.py:1568` | Claude Code re-sends its own transcript incl. `tool_result`. | ~ Force fresh spawn with filtered restore context when any earlier dep became unreadable (broker can't map tool_use → files). | M |
| Kai engine | `app/chat/kai_engine_provider.py:314`, :1615-1627 | External history. | New engine session with filtered seed. | M |
| Per-turn mark | `chat_turns` (`src/models/chat_turns.py:25-67`, #3937, migration `0250`); `chat_messages.parts` (`src/models/chat.py:144-175`); open turn `app/chat/turn_context.py:124` `read_turn` | No SP mark. | ~ New PG table `(chat_id, turn_id, corpus_file_id, sha256)` written at the predicate funnel. Feeds memories, delegation. | M |
| Display-only reuse | `manager.py:5950-5960` | `sources_verdict` chips. | None. | — |

### 2.11 `agnes pull` packages / `knowledge.duckdb`

| Item | file:line | Today | Change | Size |
|---|---|---|---|---|
| Build | `src/knowledge_packaging.py:212-290` `build_artifact(corpus_id)`; `run_packaging_pass` :329-430 (job `knowledge-packaging`); fingerprint :183-201 | **One shared `{corpus_id}.duckdb` per collection**, all chunks + embeddings (`chunks` table :243-249). No digests inside. | `laptop_distribution=false`: exclude SP-bound files. `true`: per-user package + manifest = new build path. | L |
| Manifest | `app/api/sync.py:2715-2729`, `_chunk_artifact_entries` :2730-2764, `_digest_entries` :2767-2810, memory domains :2813-2835 | Collection grants; no tier, no per-file. | Filter by setting + predicate. | M |
| Download | `app/api/knowledge_search.py:467-516` `GET /api/knowledge/artifacts/{corpus_id}/download` | `require_collection_access`; streams file; ETag = mtime; **no tier (H7)**. | 403 for SP when off; download-time re-check when on. | M |
| Offline reader | `src/search/local.py:75`, `cli/mcp/server.py:421`, `cli/lib/pull.py` | Laptop ranking. | Client must delete revoked packages (D7 residual test). ~ Reuse source-native pull-side deletion (`src/source_access/stored_results.py`). | M |

### 2.12 Folder Reindex (merged #3643, #3651, #3653) — O4(a) + D13

| Part | file:line | Today | Change | Size |
|---|---|---|---|---|
| POST `/api/collections/{id}/folder-reindex` | `app/api/collection_folder_reindex.py:226-327`; `require_collection_access` :247; co-session 403 :253; `_requester` :205-218; uniform 404 `folder_not_reindexable` :221-223; idempotency per connection+folder :290-306; audit :307 | Collection-level auth. | Helper "caller reads ≥1 doc under `rel_path`" (agent: own scope); same 404 otherwise. | M |
| `files_in_folder`, size level | same file :276-289 (409 `folder_is_large`), :321-327, :107-112, thresholds :38-40; `corpus_files_pg.py:216` `count_under_folder` (DuckDB twin `corpus_files.py:191`) | Counts every row. | Readable-only count for output; keep real count internal for the size guard. | M |
| Availability | :121-137 `folder_reindex_available` / `reindexable_folder` | ≈ folder exists. | ≥1 readable doc. | S |
| Library panel | :159-182; `app/web/router.py:4276`, :4306-4310, :4457-4458; template `app/web/templates/library_detail.html:152-158, 373-399, 896-1012` | path, up-to-date-as-of, count, size. | No panel when 0 readable. | S-M |
| "Up to date as of" | `connectors/sharepoint/folder_reindex.py:161-169` → `jobs_pg.py:378` `latest_clean_folder_job_start`, `extraction_runs_pg.py:790` | `files_failed=0` includes unreadable (~ small leak). | Gate. | S |
| GET status | `collection_folder_reindex.py:330-366` | Any collection reader reads any job's counts. | Same gate; readable-only or none. Handles shared-job gap (c). | M |
| Run-time re-check | `app/worker/kinds.py:1907-1923`; `folder_reindex.py:457-458` (`ACCESS_REVOKED`), :262-263 | Must read every destination collection incl. nested zones. | "Still reads ≥1 doc"; keep `DESTINATIONS_CHANGED`. | M |
| Pasted link | `folder_reindex.py:299-311` host check, :314 `share_token`, :318-327 `_drive_host`, :330-341 app-only `/shares/{token}/driveItem`, :344-419 `resolve_link` (all connections, deepest scope, 502 on outage); page :140-156 | App-only then collection check. | Readable gate after resolve, same 404. Gap (a): brand-new folder. | S-M |
| Job | `folder_reindex.py:432-483` `_reindex_async`, :486-502; `empty_crawl_state()` :462; no-op `save_for` :479; `crawler.crawl_subtree` :8865 (cTag seed :8909, `min_modified` :8885, anonymised :8905, exclusions :8900-8906, zones :8907); Graph via `graph_transport_for` :172-173; `_counts` :422-429 | Throwaway state, no lease/cursor/run row. | Write `unverified` bindings + `requested_gen += 1`; limiter via `graph_transport_for`. | M (+ L deps) |
| Notification | `app/services/folder_reindex_notify.py:23-27` `_counts_text`, :30-36 `_title` (folder path + failed count), :61-84; called `app/worker/runtime.py:521-525` (+ :844, :885, :1030, :1254, :1268); `web/src/features/notifications/kinds.ts:33` | new/removed/unchanged/failed counts, folder `rel_path`, no file names. | Readable-only; drop or defer "new" (gap b). | S-M |
| Lane / kind | `app/worker/registry.py:37-38` (`interactive`, `INTERACTIVE_KINDS`, enforced :164-166); kind `kinds.py:2743-2751` | — | Unchanged. | — |
| CLI | `cli/commands/collections.py:592-652` (help :603 "any reader of the collection") | — | Wording. | S |
| MCP | `foundation_tools.py:3591-3638` `collection_folder_reindex` (docstring :3618 "works for a brand-new folder"); `src/mcp_tooling.py:906`; audit posture `src/audit_posture.py:533, 1585, 2575, 2636`; event `src/audit_events.py:1513` | One tool. | Docstring. | S |
| User docs | `app/user_docs/finding-data.md:86-99`; `notifications.md:12, 117`; `troubleshooting.md:148` | "reading the collection is enough". | Rewrite in same PR. | S |
| Tests | `tests/test_api_collection_folder_reindex.py`, `test_sharepoint_folder_reindex.py`, `test_library_folder_reindex_panel.py`, `test_mcp_folder_reindex_tool.py`, `tests/e2e/ui/test_library_folder_reindex_ui.py`, `db_pg/test_corpus_files_contract.py`, `db_pg/test_jobs_contract.py` | — | — | — |

### 2.13 Logs, audit, telemetry, exports, artifacts, admin

| Place | file:line | Note |
|---|---|---|
| Conversation export incl. tool outputs (#3813) | `src/conversation_export.py:217-232`, :547-571; gate `app/worker/kinds_conversation_export.py:288, 600` | H5 (admin's choice; doc + hint) |
| Span content | `src/observability/llm_tracing.py:255-276` | H5 |
| SP extraction prompts to spans | `connectors/sharepoint/facts_extraction.py:2803, 2829, 5496, 5503` | H5 |
| Session-analysis prompt | `src/session_analysis/prompt.py:68-75`, :216-250 | H4 residual |
| Audit rows | `collections.py:987, 1863, 2995`; `knowledge_search.py:500, 617`; `acl_sync.py:934-2018`; `collection_folder_reindex.py:307` | Clean (ids/counts) |
| App logs with paths | `connectors/sharepoint/crawler.py:5031, 5036, 5052, 5062` (~21 lines); some in `facts_extraction.py`, `graph_client.py`, `src/ingest/convert.py` | Residual or redact (§4 "logs" row) |
| Artifacts | `collections.py:2928-2995` publish (gate becomes predicate; D17); `src/artifacts/live_data.py:1-40` (shared mode runs SQL as admin-managed `data_identity_user_id`) | ~ Exception: admin-only internal tables `agnes_facts_ingest_runs` (`connectors/internal/access.py:317-345`, `claims_rejected`/`review_items` JSON) and `agnes_extraction_runs` (:245) may expose claim text through a shared-mode artifact if the identity is an admin — unverified |
| Agent output file links (#3582) | `app/auth/agent_file_link.py` (TTL 60 s–24 h, `agent_runtime.file_link_ttl_s`) | New egress, not in §4; ~ D17-like, decide |

**Admin SharePoint surfaces returning document-derived data** (all `require_admin`; router also needs `sharepoint.enabled`
at `admin_sharepoint.py:255`). Total to make operational-only: **L**, plus a decision on the wizard.

| Route | file:line | Fields |
|---|---|---|
| `GET …/connections/{id}/tree` | `app/api/admin_sharepoint.py:1379` | live folder and file names (`graph_client.py:405/726`) — wizard, D2 exception needed |
| `GET …/tree/search` | :1610 | `display_path`, site names |
| `GET …/acl-snapshot?scopes=true` | :1690 | paths, principal names |
| `GET …/scopes` | :1746 (`_scope_out` :984-1050, `_zone_out` :1082) | `display_path`, `excluded_subtrees[].path` (paths of uniquely permissioned files) |
| `GET …/shard-plan`, `…/split-plan` | :3123 (→ `crawler.py:9416`), :3179 | folder/file names |
| consolidate / splits / merge / scopes bulk / clone | :2700 / :3290 / :3642 / :2158 / :2545 | ~ names |
| `GET …/connections/{id}/changes` | :5171 (:5249-5251) | item names, paths |
| `GET …/extraction/runs/{run_id}` | `app/api/admin_extraction.py:2723` (~:3425-3445) | error/failed/skipped paths, reasons |
| `GET …/extraction/completeness`, `…/breakdown` | `admin_extraction.py:3295` (→ `completeness.py:137/339/384`), :3667 | scope/folder labels, ~ reasons |
| `GET /api/graph/ingest-runs` | `app/api/graph.py:991` (`graph_pg.py:6650-6715`, `6316-6530`) | `review_items[]` claim values, node ids |
| `GET /api/admin/source-connections/{id}` + list | `app/api/admin_source_connections.py:1249`, :1147 | raw config paths |
| `/admin/data-sources` | `app/web/router.py:6998`; `_resolve_sharepoint_rejection_doc_labels` :7666, :7950-7976; `_sharepoint_pipeline_cell` :7759; JS `app/web/static/js/admin/data_sources_extraction_observability.js:528-565` | doc id → file name + collection |
| Operational only (OK) | runs list/status `admin_extraction.py:1099, 2687, 1988`; facts-graph-counts `admin_sharepoint.py:1773` (`approximate_counts_for_collections` :1822); #3325 connection totals | counts |

---

## 3. SharePoint connector

### 3.1 `connectors/sharepoint/crawler.py` (9528 lines)

| Item | file:line | Today | Design needs | Size |
|---|---|---|---|---|
| Targets | `DriveTarget` :3003-3024 (`state_key` :3016-3018 = `drive_id` or `drive_id:folder_item_id`); `_drive_targets` :3089-3112 | Drive → `/root/delta`; folder → `/items/{id}/delta`; site → list drives. | One target per drive (`sp_drives`); folder scopes become filters over drive delta. | M |
| Delta loop | `_crawl_drive` :6360-6627 (start :6429-6431; deltaLink persisted after rows/cTags :6584-6599) | Sequential pages. | `$select` incl. `shared`, 4 Prefer values; cursor + `completed_gen` in `sp_drives` fenced on `lease_epoch`; gen loop. | L |
| Prefer headers | none; `GraphTransport.get_json` :2754 has no headers param | — | Add headers param here and in `graph_client.get_drive_delta_page`. | S |
| 410 Gone | raise :2817; handled :6506-6526 | Drop link, resync once, second 410 re-raises. | Same on `sp_drives` + mark drive stale. | S |
| 403/404 drive | :6527-6543 | Skip + `permission_skips`. | Keep; ~ don't advance cursor. | S |
| State store | `load_state`/`save_state` :1145-1383 → `state_store.get/put` (`connectors/sharepoint/state_store.py:147`, `:211`); `sharepoint_connection_state` (hot blob) + `sharepoint_crawl_items` (migration `0110`) | `delta_links`, `last_run`, `shard_plan`, cTags, failed/empty items. | `delta_links` → `sp_drives`; ~ cTags stay. | M |
| Resync | `_apply_resync` :7830-7896 | Wipes `delta_links`, `failed_items`. | Wipe `sp_drives` cursors. | S |
| `excluded_subtrees` | `_ExclusionIndex` / `_excluded_path_prefixes` :3117-3163 (read :3130; short-circuit :3128); applied `_process_item` :5439-5444; merge :3166-3183; called :7503, :8900 | Missing/empty = nothing excluded (fail-open). | Becomes "in a scope?" filter incl. permission-only items; fail-open moot (unbound = hidden). | S-M |
| Lease | `_RunRecorder` :1398; `claim_run_generation` :661; `_state_lock` :1169 (process-local) | **No per-drive lease**; only the job lease. | `lease_epoch` + fenced writes, new. | L |
| Removal by absence (#3626) | ids :6489-6491, :6549-6550; gate :6610; `_reconcile_unlisted_documents` :6679-6777 (skips anonymised/site :6697; candidates :6733; delete :6757-6768; error drops deltaLink :6771-6776); `resolve_ownership` `listing_reconcile.py:45-60` | Collection's `graph:` rows older than listing start, not listed. | Key on binding `(drive_id, item_id)`; revisit anonymised/site skips. | M |
| `_item_left_the_collection` | :6630-6676 | 404 / other drive → gone; whole drive fed → keep; parent walk (max 64, memoised). | Moves into `access/ancestry.py` (`left_the_scope`), keyed on the binding; the crawler copy is deleted. | S |
| Tagless abort (#3599) | `CrawlInvariantViolated` :591; message :5353-5370; raise :5470-5472; `_ABORT_SEVERITY` :5901 | Raised after file/exclusion/age filters, before routing. ~ Unchanged-cTag item goes to "already seen/rename" :5482-5521. | Branch permission-only items off before it. | S |
| `item_timeout_s` (#3475/#3496) | `_item_timeout_seconds` :6873-6884 (default :361, 0 disables); download :5340-5350; convert :5021-5022; `_within_item_db_bound` :3452-3461; outcome :5770-5779 | — | Timeout leaves binding `unverified`; one `SET LOCAL` once chunks+binding share a transaction. | S-M |
| `source_stable_id` | :5412 (`GRAPH_STABLE_ID_PREFIX` `listing_reconcile.py:9`) → `_Ingestor.ingest` :3486 → `_upsert_corpus_file` (`collections.py:1345`) → `corpus_file_sources.upsert` (:1458-1464) | Not drive-qualified. | Binding carries drive id. | S |
| Ingest funnel (`sp_origin` + binding write point) | `_Ingestor.ingest` :3486-3567 (`_ingest_with_retry` :3658; off-loop :5740); cTag committed after :5794-5799; PG-only check `crawler.py:3476-3483` | Nothing records origin. | Set `sp_origin` + binding here, one transaction (see §0.5). | L |
| Zone routing | `_zone_routes_for_scope` :3354-3394; `_route_collection` :3434-3449 (called :5468); deletes :3423-3431 | Deepest zone else scope collection. | Containers only (§3.7); retire later. | L to remove |
| Anonymised scopes | `_anonymize_identity` :4833; `_prepare_document` :4920 | Excluded from reconcile. | Keep; settle reconcile. | S |
| Sharding | `run_builtin_crawl` :7897 → `_plan_or_run_inline` :8299-8553 → `shard_plan.compute_shard_plan` :542 / `plan_shards` :223 → `_enqueue_shard_plan` :8590 (kind `corpus-extraction-shard`, key :8738) → `run_shard_crawl` :8766 / `crawl_subtree` :8865 → `_finalize_site_run` :9315 | Webhook goes through planner. | `sp-delta` per drive replaces planner on fast path; folder shards incompatible with one cursor per drive. | L (mostly deletion) |
| Facts chained in crawl | `maybe_run_facts_extraction` :7292-7352, called :7586-7588 → `facts_extraction.maybe_run_after_crawl` :5951; sharded :9358-9366; streamed `_maybe_stream_facts_extraction` :6570/:7248, `_enqueue_streamed_facts_pass` :7154 | Runs inside crawl. | Only enqueue `sharepoint-facts-extraction`. | S-M |
| Failed-item backlog | `_note_retry` :5123-5191; caps :227 (5000), :467 (5 attempts); `_retry_failed_items` :6120-6236, called at start of every `_crawl_drive` :6441-6458 (webhook runs too) | — | Move replay to reconcile; key by drive. | M |
| Concurrency / throttling | `_ConcurrencyGovernor` :5809 (AIMD per crawl); `_process_page` :5911; `GraphTransport` :2702-2830 (429 `Retry-After` `_retry_after` :2733, `GraphThrottled` :587, 5xx retry, 401 refresh); `GraphAuth` :2615 | Per process/run. | Through per-tenant limiter. | M |
| Ingest gate | — | **The crawler never calls `ingest_gate`.** | — | — |

### 3.2 `connectors/sharepoint/acl_sync.py` (2118 lines) — to be replaced

| Item | file:line | Today | Fate | Size |
|---|---|---|---|---|
| Source tags | :149-160 (`ACL_SYNC_SENTINEL`, `ACL_SYNC_GRANT_SOURCE="sharepoint_acl_sync"`, `ACL_SYNC_SOURCE="sharepoint_sync"`); `sp-direct:<scope>` groups :194 | — | Cleanup keys (delete tagged rows only; never `entra:<oid>`). | S |
| Server-written keys | :162-172 | `acl_sync_last_run`, `…_last_success_at`, `acl_sweep_last_run`, `acl_sweep_last_full`, `acl_zones` | Sweep keys go; `acl_zones` stays with zones. | S |
| `classify_permissions` | :251-354 | Email match (also `siteUser` via `loginName`); site groups only via admin map; links/guests/apps dropped; **roles ignored**. | New mapper to 6 principal kinds by oid; read-role filter; `grantedToIdentitiesV2`; unmapped → partial. | M |
| **`inheritedFrom` bug** | **:450** `"inherited" if perm.get("inheritedFrom") else "direct"` | `{}` is falsy → inherited labelled direct. | `"inheritedFrom" in perm`; this is ACL-root signal 1. | S |
| ACL snapshot | :383-614 (`_store_acl_snapshot` :548, `_snapshot_scope` :591) | Informational; write errors swallowed. | Superseded by `sp_acl_sets`. | M removal |
| Scope selection | :617-662 | Only `mirrored` scopes. | Drop `access_mode`. | M |
| Zone rows | :665-684 (also used by `ingest_gate.py:45, 100`, `folder_reindex.py:14, 115`, `crawler.py:112, 3377`) | — | Containers only. | S |
| Job entry | `run_acl_sync` :687-753, `_run_acl_sync_async` :756-784, `_sync_connection` :787-963 (one token, no refresh :808-811; sweep :1655-1659) | — | Replace by `sp-acl-refresh` + membership jobs. | L |
| Membership | `_sync_scope` :1033-1067 (`ensure(entra_group_name(oid))` :1036-1040 → transitive members → mail/UPN match :1056-1063 → `replace_group_members_for_source`) | Shares `entra:<oid>` group rows with sign-in sync. | Per-user snapshots by `(tid, oid)`, atomic, generation + status. | L |
| Failed membership read | :1047-1053; success advance :899-900, :927-928 | `stale=True`, `ok` stays true, `last_success_at` advances. | Keep old snapshot, mark `failed`, hide. | M |
| Direct users | :1069-1084 | `sp-direct:<scope>` by email. | `entra_user` principals. | S removal |
| Site groups | :1086-1090, :297-305; `site_group_map.py:1-59` | Admin name→group map only. | `sp_site_group` via SharePoint REST (cert). | S + L |
| Zone creation | `_create_zone_collection` :1321-1344; `_reconcile_zones` :1548-1628 | Grant-less collection per probe-flagged folder. | Stop. | M |
| Grant reconcile | `_reconcile_grants` :1125-1195 | Diffs sentinel grants. | Irrelevant; tag cleanup. | S |
| Staleness | `_handle_staleness` :1198-1235 (`guarantee_mode` :1208, `max_stale_hours` :1211); `_suspend_connection_grants` :1238-1256 | must_not only; deletes grants after 72 h; never runs on transport error. | Read-time freshness. | M |
| Sweep cadence | :1272, :1278 (fallback 7), :1284-1291, :1294-1311 | — | Remove. | S |
| Drive/site-scope 400 | `_sweep_scope` :1508-1535 → `_walk_subtree_sweep` :1410 (`rel_root` skipped :1520-1524, caught :1534) | Always errors. | Gone with sweep. | S |
| Probe unknown → excluded | :1416-1453 | Probe always `None` (#3633). | Remove. | M |
| Sweep truncation | :1281 (200 000), **:1404-1406**; persisted :1689-1695; `last_full` :1734-1735 | Partial list = success (fail-open). | Removed. | S |
| Content purge | `_sweep_connection` :1737-1748 → `_cleanup_connection_content` :1803-2033 (anonymised twins :1761) | — | ~ Reuse teardown for zone retirement. | L removal |
| Sweep job | `run_subtree_sweep` :2036-2118 | — | Remove kind + row + trigger. | S |

Revocation gap confirmed: `src/repositories/user_group_members_pg.py:193-236` `replace_group_members_for_source` deletes
by source then inserts `ON CONFLICT (user_id, group_id) DO NOTHING`; PK `(user_id, group_id)` (`src/models/rbac.py:122`)
excludes `source`, so the first writer owns the row. Predicate must never read `user_group_members`.

### 3.3 `connectors/sharepoint/graph_client.py` (1289 lines)

| Item | file:line | Today | Needs | Size |
|---|---|---|---|---|
| Client/timeouts | :54-55; `_http_client` :86-90 | New `AsyncClient` per call; no pooling/retry. | Shared client + limiter. | S |
| Token | `get_app_token` :259-304 (scope hard-coded Graph `.default` :269, :276); `build_client_assertion` :119; `_x5t_thumbprint` :108 | App-only, cert or secret; no cache/refresh. `settings.py:56-60` notes REST refuses secrets. | Audience param for SP REST (cert only); refresh for long jobs (reuse `crawler.GraphAuth` :2615). | M |
| `_graph_get` | :307-320 | Non-200 → `SharePointGraphError`; **transport errors escape**; no 429/5xx retry. | Normalise like `_graph_write` (:1194-1199); retry + limiter, or reuse `GraphTransport`. | M |
| Pagination | `_graph_get_all_pages` :1108-1122 | All-or-raise. | Already complete-only; add page cost accounting. | S |
| `list_item_children` | :726-745 | Sweep entry, 400 on drive id. | Unused. | — |
| `probe_unique_permissions` | :1011-1100 (`$batch` envelope :1056-1100, cap 20 :1008); callers `acl_sync.py:1416`, wizard badge `admin_sharepoint.py:786` | Always `None`. | Remove; reuse `$batch` envelope. | M |
| `list_item_permissions` | :1125-1131 | Unbatched, paged, per scope root. | Batched (20/POST), per-item status, sub-request 429, ~ `nextLink` in sub-responses. | M |
| `list_group_transitive_members` | :1134-1146 | Users only, `$select=id,mail,userPrincipalName`. | Per-user `transitiveMemberOf`/`ownedObjects`/`accountEnabled`. | M |
| Writes / subscriptions | `_graph_write` :1175-1216; `create_subscription`/renew/delete :1219-1254 | No headers param. | Headers for `includesecuritywebhooks`. | S |
| Delta | `get_drive_delta_page` :1275-1281 (`token=latest` when link None); `get_drive_item` :1284-1289 | Plain. | Prefer + `$select=shared`; `token=latest` seeds cursor. | M |
| Rate limiter | none in repo for Graph (only `app/auth/rate_limit.py` etc.) | ACL/wizard fail on first 429. | Per-tenant, cross-process (~ `app/coordination/`), reserved ACL capacity. | L |
| SharePoint REST client | none | — | New (site groups, site policy). | L |

### 3.4 `ingest_gate.py`, `change_scope.py`

| Item | file:line | Today | Needs | Size |
|---|---|---|---|---|
| `connectors/sharepoint/ingest_gate.py` (160 lines) | `_scope_exclusions` :60, `source_acl_index_for_collection` :85, `source_acl_refusal` :146; switch check :94; callers `app/api/collections.py:1848` (upload), `app/api/graph.py:568` (facts ingest) | Refuses uploads/facts into excluded subtrees or foreign zones for mirrored/zone collections. | ~ Superseded by bindings + `sp_origin` (upload = `non_sharepoint`); retire with zones. | S |
| `connectors/sharepoint/change_scope.py` (226 lines) | `CURSORS_KEY` :20, `MAX_DELTA_PAGES=5` :21, `MAX_ANCESTOR_LOOKUPS=50` :22, `MAX_ANCESTOR_DEPTH=20` :23; `stored_cursors` :41, `notification_drive_id` :49, `_AncestryWalker` :64-113, `classify_items` :116, `_drive_scope_split` :141, `_read_delta` :162, `_reseed` :178, `assess_drive` :187, `combine` :220; sole caller `sharepoint_webhooks.py:55` | Per-drive verdict from own cursor; whole-drive scope → in_scope; site scope / no `drive_id` → unknown; missing cursor/410/>5 pages → reseed. | Walker and its limits move into `access/ancestry.py` (one resolver for bindings, removal by absence and Folder Reindex); `classify_items` and `_drive_scope_split` serve `sp-delta` with per-item verdicts + per-run cache; delete cursor parts and `assess_drive`. | M |

### 3.5 Webhook and subscriptions

| Item | file:line | Today | Needs | Size |
|---|---|---|---|---|
| Receiver | `app/api/sharepoint_webhooks.py:139-192` (validation :148; 1 MiB :93; secret `config.webhook_secret` :163; `clientState` compare :114; BackgroundTask :166-171) | 202 then background. | Vault secret per call; inline `requested_gen += 1` + enqueue `sp-delta`. | S |
| Background decision | `_handle_verified_notifications` :311-350; `_assess_notifications` :267; `_persist_cursors` :286 (held cursor); `_shard_crawl_still_live` :353; `_dispatch_extraction` :362-389 (enqueue :378); `_earliest_run_after` :251; constants :82-85; min interval `get_value` :206-214; keys :89-90; readiness `_extraction_readiness` (`admin_sharepoint.py:1201`), early return :317-319 | — | Mostly delete; min interval into `sp-delta` (content only); keep audit + readiness. | M (deletion) |
| Subscription create | `connectors/sharepoint/subscriptions.py:583` `_ensure_one_drive`; body :660-669 (`changeType: "updated"` :663, `/drives/{id}/root`) | No Prefer. | `includesecuritywebhooks`; seed `sp_drives` cursor; ~ one-time re-create via fingerprint bump. | S |
| Lifecycle | `ensure_subscriptions` :440; renew `graph_client.py:1233`; rotation delete+recreate :595-606 (`client_state_fingerprint` :276, `_client_state_stale` :295); `config.webhook_subscriptions` :110; lifetime :119, :123; env overrides :171-198; `_require_secret` :408-416 | — | `_require_secret` → vault. | S-M |
| Secret storage | mint `admin_sharepoint.py:4007-4053` (`token_hex(32)` into config :4040, **returned to admin**); server-written list :668-675 | Connection config. | Vault `sharepoint/<cid>/webhook_secret`, write-only PUT/DELETE + presence GET, `log_safe`, CLI, `_EXEMPT` no MCP; migrate values; mint on connect. | M |
| Admin routes | `POST …/subscriptions/ensure` :4205; `DELETE …/subscriptions` :4287; `POST /subscriptions/run-due` :4328 | — | Ensure on connect. | S |
| Renewal schedule | scheduler row `sharepoint-subscriptions-renew` `services/scheduler/__main__.py:1336-1345`; `_subscription_renewal_schedule` :742 (default `daily 04:30` :720) | HTTP POST to run-due; only when webhook on. | No change. | — |

### 3.6 Jobs, lanes, scheduler

Lanes `app/worker/registry.py:23-38` (`heavy`, `light`, `extraction`, `agent`, `interactive`); retry overrides :138-142
(25 attempts for `corpus-extraction`, `-shard`, `sharepoint-facts-extraction`). Kinds in `app/worker/kinds.py` ~:2320-2960.
Dedup: `src/repositories/jobs_pg.py` `enqueue` (docstring :111-112) — `ON CONFLICT (idempotency_key) WHERE status IN
('queued','running')` on partial index `idx_jobs_idem` (design's `:185-186` moved). Stays unchanged.

| Kind | Registered | Lane | Enqueued by / key | Design |
|---|---|---|---|---|
| `corpus-extraction` | `kinds.py:2727` | extraction | key `_extraction_idempotency_key` (`admin_sharepoint.py:1251`); scheduled `_dispatch_extraction_if_due` :1316/:1357, `apply_split` :3517, manual :4651, retry-empty :4733, webhook `sharepoint_webhooks.py:378` | Becomes reconcile/full crawl (L) |
| `corpus-extraction-shard` | :2755 | extraction | `crawler.py:8733`, key `…:{cid}:{gen}:{index}` | ~ Reconcile only |
| `sharepoint-folder-reindex` | :2743-2751 | interactive | `folder_reindex.py:22` | + `requested_gen` (S) |
| `sharepoint-acl-sync` | :2774 (handler :1927) | light, retry 300 s | scheduler row `sharepoint-acl` :1118-1136 (body :871); manual :4789, key :4755 | Split into `sp-acl-refresh`, `sp-membership-refresh` (L) |
| `sharepoint-subtree-sweep` | :2783 (handler :1939) | light | row `daily 07:00` :1137-1159 (body :876); manual :4842, key :4804 | Remove (S) |
| `sharepoint-facts-extraction` | :2799 | extraction | `facts_extraction.enqueue_facts_extraction_passes` :6193 (key :6107); manual `admin_sharepoint.py:4992`; streamed from crawler | Own job only (M) |
| `sp-delta`, `sp-acl-walk`, `sp-acl-refresh`, `sp-membership-refresh` | — | — | — | New (L) |

Scheduler: `extraction-run-due` row `services/scheduler/__main__.py:1314-1323` → `admin_sharepoint.py:5095`
`run_due_extraction`, exists only when `_extraction_schedule` (:372, default `""`) is set → becomes 3 h reconcile. Rows
re-derived every 60 s (:1563-1577). **5-min recovery dispatcher row does not exist** (new, S-M). No SharePoint jitter
exists (only bq-metadata :798).

EXTRACTION slot count: `_extraction_concurrency` `app/worker/runtime.py:283-320` (env `AGNES_EXTRACTION_CONCURRENCY` :306
first, then `extraction.concurrency` :308; default 1 :188; clamp 1-24 :206-207), resolved **once at `worker_loop` start**
(:1312-1331, pool :1317-1319). `_SECTION_BASELINE_EFFECT` marks `extraction` `live`, which is wrong for this key. Runtime
setting = M (pool at clamp max + live check before claim).

---

## 4. Identity

| Item | file:line | Today | Design needs | Size |
|---|---|---|---|---|
| Claims | `app/auth/providers/sso.py:278-296` `evaluate_claims` | Reads `oid`/`tid`, lower-cases, refuses missing `tid`; `tid` checked only when configured tenant is a GUID. Issuer presets (:299) store `iss`/`sub` in same columns. | Lookup must filter `provider_type='entra_oidc'`; lower-case Graph oids before joins. ~ Guests keyed by resource tenant (single-tenant app), not verified live. | S |
| Binding | `sso.py:336-452` `bind_external_identity`; race `_resolve_link_race` :455 | Same tenant + different subject → `sso_identity_conflict` (:420-433). **Different provider/tenant → replaced automatically** (:391-418, audit `sso.identity.linked` with `replaced_subject`). | Refuse, or audited relink that drops snapshots + cache. | S |
| Table | `migrations/versions/0079_sso_login.py:58-75`; ORM `src/models/sso.py:77-79` | `user_id` PK (one binding per user), `provider_type`, `subject` (= oid), `tenant_id`, `email_at_link`, `linked_at`, `last_login_at`; **UNIQUE `(provider_type, tenant_id, subject)`** (:74). | Matches §3.1; no change. | — |
| Repo | `src/repositories/user_external_identities_pg.py:41-189` (registry `__init__.py:711`, PG-only, `RequiresPostgresBackend`) | `get_by_user_id`, `get_by_subject`, `link`, `unlink`, `list_page`. Model check: `app/auth/group_resync.py:448-453`. | `effective_principals` reads via `get_by_user_id`. | S |
| Unlink | `app/api/admin_sso.py:430-435` `DELETE /api/admin/sso/identities/{user_id}` | Hard delete (audited); no relink; next sign-in rebinds. | Also drop snapshots + invalidate cache. | S |
| Account merge | none (`users_pg.py:93` only reports case-variant duplicates) | — | Nothing. | — |
| Microsoft provider | `app/auth/providers/microsoft.py:285-350` | `ensure_user(email)` + `apply_user_groups`; no tid/oid. | No SP access through it (doc/UI hint). | S docs |
| Group naming | `src/entra_identity.py:21` `entra_group_name` | `entra:{oid}`. | — | — |
| Microsoft group sync | `app/auth/microsoft_group_sync.py:219-257` `_ensure_entra_group`, :275-349 `apply_user_groups` | Replaces only `source='microsoft_sync'`; failure keeps old. | Unaffected; never delete these groups. | — |
| SP ACL sync membership | `acl_sync.py:1035-1122` (see §3.2) | Same `entra:<oid>` rows, `source='sharepoint_sync'`. | Retire; tag cleanup. | M |
| Source-native helpers | `src/source_access/principal.py:28-60` (read actor / view-as), :120-141; `src/repositories/source_enforcement_snapshot_pg.py:27-40`, `src/source_access/modes.py:414-465`, :865 (epoch-invalidated cache, one global advisory lock `src/db_pg.py:1151-1164`); `src/source_access/refusals.py` | — | ~ Patterns only; per-drive fencing is new (M). | — |

---

## 5. Provenance

| Item | file:line | Today | Note |
|---|---|---|---|
| `corpus_files` | ORM `src/models/collections.py:71-99` (not in `src/db_pg.py`); migrations `0029`, `0035`, `0044` | Unique `(corpus_id, path)`; `processing_status` pending/processing/indexed/needs_review/rejected; **no origin column**. Frozen pair (`__init__.py:632`). | `sp_origin` via Alembic; DuckDB stubs for method parity (precedent `sync_state.key_kind`, migration `0129`, `src/repositories/sync_state.py:83-95`). S-M |
| `corpus_chunks` | `src/models/collections.py:102-163`; index `idx_corpus_chunks_file_id` in `migrations/versions/0098_corpus_chunks_file_id_index.py:43-47` | No FK `file_id → corpus_files`. | Join supported as design assumes. |
| `corpus_file_sources` | `src/models/collections.py:166-192`; migration `0075` | PG-only; PK `corpus_file_id` (cascade); unique `(corpus_id, source_stable_id)`; `source_url` never written; **no drive column**; `corpus_id` not updated on move. | `item_id` source for backfill. |
| `file_corpora` | `src/models/collections.py:46-68` | Only `origin` (uploaded/generated); no SP/zone flag; source-managed computed from config (`src/collection_sources.py`, `collections.py:1575`). | No column needed. |
| Scope config | `source_connections.config` JSON (`src/models/connections.py:18-31`): `scopes[]`, `acl_zones[]`; scope shape `admin_sharepoint.py:1974-1984`; zones `acl_sync.py:659-684` | Kind (`connectors/sharepoint/drive_paths.py:24-29`): id with `,` = site; `b!…` = drive; else folder (row has `drive_id`). Site expands at crawl (`crawler.py:3084-3111`). Also `folder_reindex.py:155` `scope_drive_id`. | — |
| File → (drive, item) today | — | `item_id` = stable id minus `graph:`; `drive_id` from scope whose `collection_id` = `corpus_file_sources.corpus_id` — works for drive/folder scopes, **not site scopes**. ~ `sharepoint_crawl_items.kind = "crawl:<drive>"` is a hint only. | Site-scope backfill from delta walk (M). |
| #3922 SR-M25 | `src/ingest/runner.py` (`_set_unsearchable_status` ~:146-162) | Sets `processing` first; deletes chunks on terminal unsearchable outcomes unless superseded; failed delete → `needs_review`/`chunk_cleanup_failed`. Status/chunk races left to #3926. | Binding write must respect the superseded-run check. |

---

## 6. Config surfaces

Server-config wiring is still in `app/api/admin.py` (#3852 added `app/api/server_config_layout.py`; #3832 added
`_KEY_EFFECT`).

| Item | file:line |
|---|---|
| `_STATIC_EDITABLE_SECTIONS` | `admin.py:2532` (`extraction` :2550); `sharepoint`/`acl_sync` editable via switch registry (`_EDITABLE_SECTIONS` :2680) |
| `_SECTION_BASELINE_EFFECT` | `admin.py:2786` (`sharepoint` :2807, `acl_sync` :2808, `extraction` :2809, all `live`) |
| `_KEY_EFFECT` | `admin.py:2832` (only `chat.*`) |
| `_KNOWN_FIELDS` | `admin.py:3089` (`sharepoint` only `enabled` :3338; `acl_sync` :4297-4340; `extraction` from :4342) |
| Panel labels | `server_config_layout.py:248` `FIELDS` (`sharepoint.enabled` :364; `acl_sync.*` :1050/1063/1072/1081; `extraction.crawler.*` :1125-1151; `webhook_min_interval_s` :1178); guard `tests/test_server_config_layout.py` |
| Save route | `admin.py:7155` `update_server_config`; per-section validators :7203-7280 |
| Cross-field validation spot | inside save lock: `_validate_sink_values_in_patch` :7327, `prospective = _effective_config_after(...)` :7339 — **no existing cross-key check**; "refresh + jitter < max age" goes here (M) |
| Range validators | `_validate_extraction_section` :2215 (webhook range :2106-2107); `_validate_retention_section` :1037 (`_KNOWN_FIELDS` has no min/max) |
| Retirement | `_RETIRED_CONFIG_KEYS` :7040, `_validate_retired_keys_in_patch` :7061 (called :7203) |
| Env locks | `_EXTRACTION_ENV_LOCKS` :2093 |

| Key | Defined | Read (when) | Fate |
|---|---|---|---|
| `sharepoint.enabled` | switch `app/switches.py:1168` | `admin_sharepoint.py:245`, `kinds.py:1873/1899/1910/2007`, `subscriptions.py:399/822`, `ingest_gate.py:94`, `app/auth/access.py:832`, scheduler :736 (per call) | Keep |
| `acl_sync.guarantee_mode` | `switches.py:1210-1228` (+ env `AGNES_ACL_GUARANTEE_MODE`) | `acl_sync.py:1208`, `admin_sharepoint.py:1902`, **`graph_pg.py:571` (tier hiding)** | Superseded; graph use needs own decision (M) |
| `acl_sync.max_stale_hours` (72) | `switches.py:1229-1242` | `acl_sync.py:1211` | → `sharepoint.access.max_age_hours` (different meaning) |
| `acl_sync.interval_hours` (4) | `switches.py:1244-1257` | `scheduler/__main__.py:406-425` (env first; re-read every 60 s) | Superseded |
| `acl_sync.sweep_interval_days` (1; code fallback 7) | `switches.py:1297-1313` | `acl_sync.py:1287` | Superseded + 07:00 row |
| scope `access_mode` | `source_connections.config.scopes[].access_mode` (not instance.yaml); written `admin_sharepoint.py:289, 413, 434, 1957, 2348, 2374, 2455` | `acl_sync.py` ~620, `admin_sharepoint.py:2854, 3585`, `_scope_out` :1024 | Superseded (M-L: wizard, bulk PATCH, CLI) |
| `extraction.webhook_min_interval_s` | `_KNOWN_FIELDS` ~4414; range 0-86400 | `sharepoint_webhooks.py:206-214` (per call) | Keep (content only); **missing from `instance.yaml.example`** |
| `extraction.crawler.item_timeout_s` | **not in `_KNOWN_FIELDS`** (panel can't edit) | `crawler.py:6873-6884` (per call) | Keep; declare it (S) |
| `extraction.schedule` | `_KNOWN_FIELDS` :4343 | `scheduler/__main__.py:372-403` (env first), `admin_sharepoint.py:1311`, `web/router.py:8027` | Reconcile driver |
| `extraction.concurrency` | `_KNOWN_FIELDS` ~4357 | `runtime.py:283-320` (once) | Make runtime (M) |
| New `sharepoint.access` section (`max_age_hours`, `refresh_interval_hours`, `reconcile_interval_hours`, `rate_limit_ru_per_minute`) | — | — | Add to `_KNOWN_FIELDS` + `FIELDS` (S); `_validate_sharepoint_section` with 1-72 clamp + `prospective` cross-check (M); `laptop_distribution` is not added (design §7) |
| `sharepoint.read_model` (v7; replaces the v5 `read_gate`) | — | — | A plain `Switch` (`collection`/`document`, no env var); `_validate_sharepoint_section` refuses `document` until the origin classification has finished (plan §2) (S) |

`config/instance.yaml.example`: `sharepoint.enabled` :1535-1536; `extraction` :1586 (concurrency :1606, schedule :1622,
timeout_s :1632, `crawler.item_timeout_s` :1722); commented `acl_sync` block :2288 (says `interval_hours` "read at startup",
stale). `connectors/sharepoint/settings.py` holds credentials only.

---

## 7. Alembic and §3.3 tables

- **Head moves; do not take a number from this map.** On 2026-10-11 the single head was
  `0264_memory_external_signals`; on 2026-10-12 `main` was at `0272_memory_open_questions`. Each slice reads the head
  on `main` when it is built. Numbers repeat in the folder (0098, 0131, 0165), so check `down_revision`, not the
  file prefix, and re-check at merge time.
- New revision ids must be appended to `migrations/shipped_revision_ids.txt` (`tests/test_alembic_revision_ratchet.py`).
- `src/db_pg.py:518` `assert_pg_at_head` (:565-610): an older image refuses to boot on a schema ahead of it (bypass only
  `AGNES_SKIP_PG_REVISION_CHECK`). (The v5 "rollback below Release A" marker is no longer needed: design §7 v7.)
- **No §3.3 table/column exists** (grep of `.py`/`.sql` for `sp_drives`, `sp_acl_sets`, `sp_acl_set_principals`,
  `sp_file_bindings`, `sp_site_polic*`, `sp_origin`, `principal_identities`, `mirrored_acl`: no hits; the last two appear
  only in `docs/superpowers/specs/2026-09-30-source-native-permissions-design.md:80, :121`). `node_alias_sources` has no
  `corpus_file_id`.
- Backends: `RequiresPostgresBackend` `src/repository_errors.py:26`, raised `src/repositories/__init__.py:1132`, 501 in
  `app/main.py:3942`; recipe `docs/migrations.md:322-400`. Frozen pairs touched: `file_corpora` (:628), `corpus_files`
  (:632), `corpus_chunks` (:636), `knowledge_digests` (:725), `agents`. PG-only already: `corpus_file_sources` (:642),
  `corpus_file_events`, `graph` (:652), `graph_ingest_runs`, `user_external_identities` (:711), `sharepoint_*` (:897-928).
  ~ SP content can't be ingested on DuckDB (crawler needs PG-only `corpus_file_sources_repo()`, `crawler.py:3476-3483`).
  New 501 routes go into `_PG_ONLY_ROUTE_EXEMPTIONS` in `tests/db_pg/test_get_status_parity_sweep.py` and
  `test_mutation_status_parity_sweep.py`.

---

## 8. Changes on main since `9bcc331e83` that touch the design

| PR | Title | Effect |
|---|---|---|
| #3643 | #3622 Library: reindex one SharePoint folder on demand (slice 1) | **Merged** (design says open). Endpoint, `count_under_folder`, `crawl_subtree` (`crawler.py:8865`), kind, interactive lane. See §2.12. |
| #3651 | #3622 Folder Reindex from a pasted SharePoint link; agents through their own scope (slice 2) | Merged. App-only `/shares` resolution across connections, agent scope auth. |
| #3653 | #3622 Notify the person who started a folder reindex when it finishes (slice 3) | Merged. Counts in notification (D13). |
| #3862, #3874, #3961, #3959, #4021, #4022, #4046, #3827, #3879, #3649, #3854 | Corporate memory M2a–M7 (item store, improvement agent, delivery, delete legacy, in-chat capture, Kai notes, v2 switch) | H3 premise replaced: next-action mining deleted; `knowledge_items` dropped (`0263`); auto-apply policy; audience default `all`; new delivery funnel `src/corporate_memory/delivery.py`. See §2.6. |
| #3477, #3882, #3981, #3891 | Shared agents (TEAG-292): owners share agents; "Shared with you"; follow-ups | More shared-agent surfaces; reach computed per collection (`agent_recipient_reach.py`). |
| #3893 | Effective toolset for agents on the kai engine (V13 PR 2a) | Adds `app/auth/run_identity.py`, `app/auth/admin_gate.py` (per-transport admin gate). ~ Possible D2 seam, owner-scoped. |
| #3858 | Fix: read an agent's instruction artifact with its owner's access | Owner-identity read, artifact only (D17). |
| #3582 | TEAG-234: reach agent output files from any run | New bearer file link — egress not in §4. |
| #3937, #4003, #3897 | Chat durable turns (V15) | `chat_turns` table (migration `0250`) — natural home for per-turn SP marks (D19). |
| #3813 | Chat transcript export keeps tool results | Export now carries tool outputs (H5). |
| #3785 | Tokenize each candidate chunk once per knowledge search | `search_with_meta` wraps `_search_with_meta`; predicate goes in the latter. No semantic change. |
| #3914 | SR-M24: bound each knowledge digest LLM call by the remaining pass budget | Timeout only; digest still concatenates all chunks + previous output; route lines moved (`knowledge_search.py:589`, :541). |
| #3922 | SR-M25: clear a file's chunks when ingest ends rejected, needs_review or pending | Chunk lifecycle; binding writes must respect superseded-run check. |
| #3927 | Chat access check on file routes, safe upload names, glossary scope, … | Session-file routes gated by chat access; adds `glossary_visible` to unified search. Not corpus. |
| #3650 | fix(mcp): collection_get returns no files for a large mirrored collection | MCP `collection_get` paging; inherits REST predicate. |
| #3872 | feat(graph): GIN index on graph_ingest_runs.corpus_ids | Operational; no access change. |
| #2752 | Measure fact-graph fragmentation before rebuilding entity resolution | Operator script reads all aliases unfiltered; no read-path change. |
| #3325 | fix(sharepoint): source card reads connection totals, not the latest run | Admin counts only (allowed). |
| #3852, #3832 | Server config redesign; restart effect per changed key | New layout file `server_config_layout.py` + `_KEY_EFFECT`; core wiring still `admin.py`. |
| #3842 | SR-L14: log only the error type when a sign-in callback fails | `sso.py`/`microsoft.py` logging only. |
| #3979 | Semantic annotations, slice 1 | `facts_extraction.py` reads semantic rows; no access change. |
| #3691 | Convert unreadable Office uploads to PDF in a background job | ~ New upload conversion path; uploads stay `non_sharepoint`. |

Moved design references: `app/auth/access.py:900-929` → `:1005-1036`; `crawler.py:3121-3126` → `:3117-3163` (read
:3130); `:5334` → `:5412`; `:6625` → `:6630`; `acl_sync.py:1395` → `:1404-1406`; `admin_sharepoint.py:671` (secret) →
`:4007-4053`; `jobs_pg.py:185-186` → `:111-112`; `knowledge_digests.py:205-208` → `:187-207`;
`knowledge_search.py:580` → `:589`; `graph_pg.py:945` → `:907/:947/:970`; facet lines → `:3936`, `:3967`, `:3999`,
`:4011`, `:4134`, `:4156`; `agent_memory.py:256` → `:312`; `agent_profile.py:1074-1097` → `:1116-1146`;
`manager.py:3254` → `:4048-4050`. Still valid: `acl_sync.py:450`, `:1428-1453`; `graph_client.py:307-320`, `:1011`;
`change_scope.py:20-21`; `sharepoint_webhooks.py:82-85`; `subscriptions.py:663`; `graph_pg.py:1986`;
`tests/db_pg/test_graph_read_pg.py:561`; `sso.py` binding (now `:336-452`).

## 9. Decisions this map surfaces (not in O1–O4)

1. Scheduled agent runs, webhook triggers and "run now" act as the agent owner today → under D16 they read no SharePoint?
   Who is the identity of a "run now" clicked by a non-owner? Artifact-watch runs?
2. Slack channels bound to an agent: (corrected 2026-10-12) they already run as the mentioner; N4 keeps it.
3. Admin SharePoint wizard (tree, search, shard/split plans) needs names to work — explicit D2 exception or redesign.
4. `acl_sync.guarantee_mode` is read by `graph_pg.py:571` for tier hiding — what replaces it.
5. Folder Reindex O4(a) gaps: brand-new folder; `unverified` new files in counts; shared job counts.
6. Corporate memory auto-apply: must a SharePoint-dependent proposal ever auto-apply?
7. D19 for live sandboxes: forcing a fresh spawn is the only practical filter.
8. Agent output file links (#3582) and collection-derived SQL tables: add §4 rows or confirm out of scope.
9. Cross-tenant re-sign-in silently replaces the identity binding today.
