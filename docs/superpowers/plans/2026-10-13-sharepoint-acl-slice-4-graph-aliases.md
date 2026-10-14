# SharePoint document-level access, slice 4: fact graph and aliases — build plan

Issue #4180 (SharePoint document-level access, slice 4: fact graph and aliases), parent #3787, Linear TEAG-90.
Programme plan: `docs/superpowers/plans/2026-10-11-sharepoint-document-level-access.md` → *Slice 4*, §2, §2a. Design
v7 D8, O1(b), N5; §0.1 decisions are binding. Code map §2.4. Built on `origin/main` at `70f7e7efdc` (slices 1–3
merged, not stacked). Line numbers are from that commit. Reviewed before sending: Gemini (adversarial) and a
structural review; their findings are folded in.

**Goal.** In `document` mode the fact graph shows a reader only what readable documents say: an entity with no
readable claim answers `404` like an unknown id, `revealed` never makes a SharePoint-only entity exist, and every
name shown (search, entity page, Library facets, typeahead, summaries) comes from an alias a readable file
established. `collection` mode does not change.

**Alembic revision:** `0312_sharepoint_graph_aliases`, `down_revision` = `migrations/HEAD` when the file is created
(`0287_sharepoint_walk_staging` today; if slice 5's `0288` lands first, chain on it), plus
`migrations/shipped/0312_sharepoint_graph_aliases` and `migrations/HEAD`.

## What the code looks like today (findings that shape the tasks)

1. **Claims are already filtered per file.** Slice 1 moved every `graph_pg.py` read onto `ReadScope`;
   `_visibility_predicate` and `_alias_readable_sql` are gone. `scope.claim_visible` ANDs the file rule into every
   claim check (slice 3 made it real). `revealed` is evidence-qualified in `_subject_status`, `_subject_statuses`, the
   projection and the CTEs (`_revealed_with_evidence` :1833, `_revealed_or` :1840). So programme-plan task 1 is done,
   and task 2 is done except **`_node_visible_sql` (:1919, revealed branch :1950)**: in `edges()` a revealed
   SharePoint-only node passes as an edge endpoint.
2. **Aliases have no file.** `node_alias_sources` is `(type, natural_key, corpus_id)`. The only production writer is
   `ingest_batch._write_evidence` (:6104, `file_id` in scope); consolidation re-points rows by collection;
   `create_node`/`add_alias` write sources inline, called with a collection only from tests. `_resolve_alias`
   (:5381) matches the exact natural key, so a file with a claim on a node named it by one of the node's aliases.
3. **`alias_visible` in `document` mode is slice 1's stub** (`scope.py:402`): visible only through a collection with
   no SharePoint file, so every name in a SharePoint collection is hidden, readable or not.
4. **Label paths that ignore `alias_visible`:** `_facet_top_values_sql` (:3707 `q`, :3739 menu) and
   `facet_membership_for_collections` (:3902) take `MIN(natural_key)` over all aliases, and the typeahead's
   `label ILIKE :q` (:3838) can probe for a name only an unreadable file carries (H7). `file_graph_summary`'s
   sole-alias fallback (:4442) is unfiltered. The same `MIN(natural_key) … AND {alias_readable}` label query is
   duplicated in `facet_values` (:3573), `search` (:2296/:2301), `_subject_label` (:5088), `file_graph_summary`.
5. **Counts are safe in `document` mode**: every membership/stats shortcut is bypassed and counts come from
   `claim_visible`; the cost (a claims scan for Library facets/typeahead) is unmeasured on a large graph.
6. **Deletes.** File deletion cascades claims through the FK. Replacement in place deletes claims explicitly in two
   copies of the same code: `delete_claims_for_file` (:1660) and `ingest_batch` replace mode (:5855), each
   "DELETE … RETURNING → `_decrement_collection_stats_for_deleted_claims`".
7. **Guards** (`scripts/syncmap_read_guards.py`): `graph_pg.py` may not grow net; `FROM|JOIN` of graph tables only in
   `scope.py` and allow-listed `graph_pg` functions.

## Tasks

Order: 1 → 2 → 3, 4, 5 in parallel → 6 → 7 → 8.

### Task 1. Alias provenance by file (migration `0312_sharepoint_graph_aliases`)

- New table `node_alias_file_sources(type, natural_key, corpus_file_id)`, PK all three, FK `(type, natural_key)` →
  `node_aliases` `ON DELETE CASCADE`, FK `corpus_file_id` → `corpus_files.id` `ON DELETE CASCADE`, index on
  `corpus_file_id`. Model `NodeAliasFileSource` in `src/models/graph.py`. Created empty. `node_alias_sources` is
  unchanged and still written (collection mode reads it).
- **One provenance writer:** `add_alias_source(type, natural_key, corpus_id, corpus_file_id, conn)` writes both rows
  (`corpus_file_id` required); `_write_evidence` passes `file_id`. The inline `node_alias_sources` inserts in
  `create_node`/`add_alias` go; the tests that need provenance call `add_alias_source`.
- **One evidence delete:** `_delete_file_evidence(conn, file_ids)` deletes claims, decrements stats and deletes the
  files' `node_alias_file_sources` rows in the caller's transaction; `delete_claims_for_file` and replace mode both
  call it. File deletion and moves need nothing (FK cascade; the collection comes from `corpus_files`).
- Guards: the new table joins `READ_TABLES`; its writers are allow-listed (`add_alias_source`,
  `_delete_file_evidence`, the backfill repository of task 5).

### Task 2. `ReadScope` owns alias and revealed rules (`src/sharepoint_access/scope.py`)

- `alias_visible(alias, revealed_expr)` gets **one template** in both modes:
  `(<revealed> OR <file branch> OR EXISTS (node_alias_sources s WHERE match AND s.corpus_id = ANY(:rs_alias_collections)))`.
  - `collection` mode: no file branch; `rs_alias_collections` = readable collections. Same SQL as today.
  - `document` mode (`sp_active`): no revealed term; file branch = `EXISTS (node_alias_file_sources s JOIN
    corpus_files sf ON sf.id = s.corpus_file_id WHERE match AND {_collection_clause('sf.corpus_id')} AND
    {file_visible('sf')})` (the same file rule as claims; `= ANY(:rs_file_ids)` when the readable id list is small);
    `rs_alias_collections` = readable collections that hold no SharePoint file, a `cached_property` reusing the
    presence query `_with_readable_documents` runs; in `document` mode the legacy branch also requires a claim on the
    alias's node from a non-SharePoint file of that collection, so a legacy row left behind by a SharePoint file that
    moved out is not shown. A legacy row (no file) in a collection with SharePoint files is therefore hidden: this is the residual mode check "hiding legacy alias rows without a file" of programme plan §2,
    and it stays inside `ReadScope`.
  - Admin with `surface=all`: `sp_active` is false, today's rule (N5).
- `alias_label(fact_expr, revealed_expr)` returns the correlated `(SELECT MIN(a.natural_key) FROM node_aliases a
  WHERE a.fact_id = … AND <alias_visible>)`; every label site in `graph_pg.py` uses it.
- `facet_label(fact_expr)`: `alias_label` when `sp_active`, today's unfiltered `MIN` otherwise, so the Library
  facets keep today's labels in `collection` mode (Deviation 3). Slice 8 deletes it.
- `revealed_with_evidence(revealed_expr, claim_filter)` and `revealed_or(revealed_expr, alias)` move from
  `graph_pg.py` into the scope; `_subject_status`, `_subject_statuses`, the projection, the CTEs and
  `_node_visible_sql` call them (closes finding 1's gap). Guard: a raw `verdict = 'revealed'` in an added line outside
  `scope.py` and the corrections writers fails `syncmap_read_guards`.

### Task 3. Labels, typeahead, facets (`src/repositories/graph_pg.py`)

- `_facet_top_values_sql`: one shape "rank, then label the winners". The `q` branch first builds
  `matched AS (SELECT DISTINCT a.fact_id FROM node_aliases a WHERE a.natural_key ILIKE :q AND <match rule>)`, where
  the match rule is `alias_visible` in `document` mode and `TRUE` in `collection` mode (`scope.facet_alias_match`,
  same Deviation 3 rule); `counted` joins it, ranks, and `facet_label` names the top `limit_per_type`. A subject with
  no readable alias is not matched.
- `facet_membership_for_collections`: label through `facet_label`.
- `wrong`/`restricted` subjects are excluded from both through a scope-provided correction predicate in `document`
  mode only (Deviation 3).
- `file_graph_summary`: names = aliases this file established (`node_alias_file_sources.corpus_file_id = :file_id`)
  OR `alias_label`; the unfiltered sole-alias fallback query is deleted in both modes (task 5 makes the file rows
  exist for the sole-alias case it covered).
- Every other label site (`facet_values`, `search`, `_subject_label`) uses `alias_label`;
  `facet_values_for_collections` (no caller) is deleted. Net lines of `graph_pg.py` ≤ 0.

### Task 4. Per-file membership only if the latency check needs it

Measured in task 8. If Library facets or typeahead in `document` mode exceed 2× `collection` mode (median of 5) for a
broad or narrow reader, add `node_file_membership(corpus_file_id, fact_id, claims_count)` maintained by the same
`_bump/_decrement_collection_stats_impl` and read through the scope. Otherwise not built (Deviation 2).

### Task 5. Deterministic provenance backfill (no LLM)

`src/repositories/graph_alias_provenance_pg.py` (PG-only, `_REGISTRY` entry, `graph_alias_provenance_repo()`),
`backfill(corpus_ids | None) -> {collections, rows_written, unresolved}`, one transaction per collection, advisory
lock per collection, idempotent (`ON CONFLICT DO NOTHING`). Rule: for every file F in collection C with a claim on node
X (as subject, or as an endpoint of an edge claim), the candidate aliases are X's aliases that have a
`node_alias_sources` row for C. Exactly one candidate → write `(alias, F)`. More than one → `unresolved` (counted,
not written). Sound because `_resolve_alias` matches the exact natural key and alias sources are written per
accepted evidence item; it is the rule `file_graph_summary`'s sole-alias fallback already relies on, narrowed by
collection.

It writes only `node_alias_file_sources`, which `collection` mode never reads, so it runs in either mode. Entry
points beside the existing stats rebuild: `POST /api/admin/graph/alias-provenance/rebuild` in `app/api/admin_graph.py`
(`require_admin`, optional `corpus_ids`, audit `graph.alias_provenance.rebuild`, posture registered), CLI
`agnes admin graph alias-provenance rebuild`, MCP exempt (admin maintenance, as `stats rebuild`), API reference.
Rollout: run once after deploy, before the switch. `unresolved` names stay hidden in `document` mode (fail closed)
until the file is next re-extracted; the count goes on the PR from the test instance and, read-only, from the
customer instance before the switch. If it is large, an LLM re-extract for those files is a follow-up (Deviation 4).

### Task 6. Docs, changelog, glossary

`changelog.d/sharepoint-graph-aliases.md` (Added: alias provenance by document and its rebuild command; Fixed:
document-model typeahead and facet labels). `app/user_docs/admin-guide.md` SharePoint section: graph names come
from readable documents in the Document model; run the alias-provenance rebuild before switching. `docs/api-reference.md`
and the CLI docs for the new route/command. `GLOSSARY.md`: **Alias** ("from Collections they may read" → "from
Documents they may read under the Document model") and the reveal entry (a reveal does not show SharePoint-only
knowledge under the Document model). Switch-over runbook (programme plan §6) gets the rebuild step.

### Task 7. Tests (named exceptions)

Exception 2 (security property), extending `tests/db_pg/test_graph_read_pg.py` and the scope tests, `document` mode:
an alias carried only by an unreadable SharePoint file is absent from search, facets, typeahead (`q` probe) and
summaries; a revealed SharePoint-only node is not an `edges()` endpoint; deleting the only file carrying an alias
hides it while the entity stays through another file. Exception 3: the backfill rule (one candidate written, two
unresolved) and the migration up/down. `collection` mode: existing tests stay green unchanged.

### Task 8. End-to-end check (done-when), evidence on the PR

Local instance from this branch, own Postgres DB and `DATA_DIR`, mirror-a fixture after a walk, fixture ontology
with `client`, alias-provenance rebuild run, `document` mode:

- S01: `p-none` — MCP `graph_search` "Orvantis" no hit; `graph_claims`/`graph_neighbors`/`graph_edges` on its id
  (from `p-full`) answer `404` identical to a random id.
- S04: `p-none` on `/library`, typeahead "Brenm" → no "Brenmoor"; counts equal readable documents.
- S08 step 3: `p-admin` marks Orvantis `revealed`; `p-none` repeats S01, same result.
- S23: delete `B/only-kelvenna.docx` → `p-full` no longer finds "Kelvenna" in search or typeahead.
- New: an alias only one deleted file carried disappears; its entity stays through other files.
- `scripts/leak_matrix.py --config config/leak-matrix.sharepoint.example.yaml --mode document --fail-on-leak`:
  persona results with the graph probes, the facets probe extended to labels and the Library typeahead.
- Latency (median of 5): entity page (`GET /api/graph/{id}/claims` + `POST /api/graph/search`), Library knowledge
  facets, typeahead; broad and narrow reader; `document` vs `collection`; on a production-scale synthetic graph loaded
  next to slice 3's chunk data.
- `collection` mode: the same probes give the same answers before and after the branch.

## Customer instance impact (for the PR description)

| Effect | Impact |
|---|---|
| Migration 0292 | creates one empty table: no load |
| Ingest writes | one extra `INSERT … ON CONFLICT DO NOTHING` per evidence item; one extra `DELETE` per replaced file: change (small write cost), no read effect |
| Reads in `collection` mode | no change (alias rule, labels, facets, counts, plans) |
| Alias-provenance rebuild | new admin command, writes only the new table; run by an operator: change (one-off load per collection, like `stats rebuild`) |

## Deviations from the programme plan (to agree with sp-acl-impl-lead before build)

1. **Child table instead of a column and PK change on `node_alias_sources`.** A PK cannot hold a nullable column
   (legacy rows have no file), so the column form needs a surrogate key and a table rewrite on the customer
   instance; the FK cascades cover all five delete paths and moves without code; and plan task 3's "delete aliases
   left without a source" would change `collection` mode (names of deleted files disappear there too). With the child
   table an alias whose only file is gone is hidden in `document` mode and unchanged in `collection` mode.
2. **Per-file membership is conditional** on the latency check (task 4).
3. **Facet labels and `wrong`/`restricted` in Library facets change only in `document` mode.** Today's
   `collection`-mode facet labels take `MIN` over all aliases, which can show a name from a collection the caller
   cannot read (an existing cross-collection H7 leak), and ignore corrections. Fixing it in both modes is one line
   less and arguably right, but it changes the customer instance. Default in this plan: `document` mode only, via
   `facet_label`/`facet_alias_match`; say if you want it in both.
4. **Backfill is deterministic SQL, not an LLM re-extract, and it runs in either mode.** The task text says the
   legacy-alias backfill job must not run in `collection` mode; that was written for a re-extract, which rewrites
   claims. This one writes only a table `collection` mode never reads, so `collection` mode stays unchanged, and
   running it before the switch avoids a window where SharePoint entities show ids instead of names. Residue
   (several candidate aliases in one collection) stays hidden until re-extraction; an LLM re-extract for it is a
   follow-up only if the measured residue is large.

## Risks

- Alias rule cost: `EXISTS` per alias row with the file rule; the typeahead matches before it labels, so the label
  subquery runs only for the top `limit_per_type`. Measured in task 8.
- `graph_pg.py` net growth: covered by moving label and revealed SQL into the scope, one evidence-delete helper, and
  deleting `facet_values_for_collections` and the sole-alias fallback.
- The legacy branch's extra claim check costs one `EXISTS` on `claims` per legacy alias row in `document` mode;
  measured with the rest in task 8.

## Decisions (sp-acl-impl-lead, 2026-10-13) and what changed while building

- D1 child table: agreed. D2: build `node_file_membership` only if the latency check needs it; show the numbers
  either way. D3: fix in `document` mode only; the `collection`-mode leak is #4341 (Library entity facets and
  typeahead show names from unreadable collections and ignore corrections). D4: deterministic backfill, operator-run
  only, allowed in `collection` mode.
- Legacy rule, tightened after the e2e: a legacy row (no file) is shown in `document` mode only for a readable
  collection that holds no SharePoint file **and** still holds a claim on the alias's entity (own or through an
  edge). The e2e found that deleting the only SharePoint file of a collection otherwise made its legacy names visible
  again (`test_a_name_without_a_document_needs_evidence_still_in_its_collection`).
- `file_graph_summary` keeps its sole-alias fallback in both modes: it is sound (the node was named by this file, and
  `_resolve_alias` matches exact keys), and replacing it would change `collection` mode.
- No `verdict = 'revealed'` guard in `syncmap_read_guards.py`: the expressions passed to
  `scope.revealed_with_evidence` legitimately name the verdict in `graph_pg.py`; the helpers moved into the scope.
- Not built: `node_file_membership`. At mirror-a scale `document` mode is over budget on `main` already, and the
  dominant cost is the D13 readable-collection check of slice 3 (#4346), about 4 s per request; this slice adds no
  measurable cost. A per-file membership table would not remove either cost.
- No production path gives an entity a second alias (`merge_nodes` and `add_alias` have test callers only), so the
  backfill residue is about 0; the "alias only one deleted file carried" case was built by hand on the e2e instance.
- Devin review: the backfill also skips an entity that has any alias with no recorded collection (an alias written
  before collection provenance existed), because a document could have named the entity by that alias. Such pairs are
  counted as `unresolved` and stay hidden in `document` mode. A dry run is audited like a real run, with `dry_run` in
  the parameters, since the audit fallback middleware records the route either way.
