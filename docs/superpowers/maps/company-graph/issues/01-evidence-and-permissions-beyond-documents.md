# 01 — How do evidence and permissions work beyond documents?

Type: research
Status: resolved
Blocked by: —

## Question

The graph's central rule is subject, claim, corpus file, collection, grants. How
should a claim be evidenced when its source is a table, metric, artifact, plugin
or memory, so that "no evidence you can read means you can't see it" still holds
on every read path?

## Answer

**Recommendation: anchored evidence (option C below).** Each source object gets
one hidden anchor: a `corpus_files` row in a hidden per-kind collection, with its
identity in `corpus_file_sources`. Claims keep their required `corpus_file_id`,
so the schema and every existing claim stay as they are. On each read, the
source's own read rule decides which anchors the caller may use.

The decision holds on the access reasoning. [Ticket 12](12-time-the-read-arm-at-scale.md)
then timed it on synthetic data: within budget in collection mode at 3,000 anchors, with one
document-mode failure that blocks that mode until
[ticket 13](13-anchor-only-edge-types-in-document-mode.md) is done.

### What was read and run

Read on `origin/main` at `6bca395f56`: spec §2, §3, §4, §5, §8, §11;
`docs/adr/0001-*`; `src/sharepoint_access/scope.py`; visibility SQL in
`src/repositories/graph_pg.py`; `migrations/versions/0317_node_acl_membership.py`;
`docs/sharepoint-document-access.md`; `docs/artifacts.md` Invariants;
`src/artifacts/content_access.py`; `app/artifacts/access.py`;
`src/repositories/artifacts_pg.py` (`reachable_ids_for_user`, `_reachable_sql`);
`app/auth/access.py` (`accessible_collection_ids`); `docs/RBAC.md`;
`docs/table-access-policies.md`; `src/corporate_memory/scope.py`;
`docs/corporate-memory-v2.md`; `docs/leak-matrix.md`.

Run: `agnes --profile internal graph type-map`, `collections list`, `catalog`,
`artifact list` (reads and counts only); `gh issue view` for #4341 and #4063.

Nothing was executed against a database. The claims below about SQL behaviour
come from reading the code and from SQL's null rules, not from a test.

### What the rule is today

- Almost all visibility flows through `ReadScope` (`scope.py`). `_claim_rule` is
  `corpus_id = ANY(:rs_readable)` plus the audience test, and in SharePoint
  document mode a per-file rule (`_row_file_rule`, `scope.py:410`).
- `claims.corpus_id` is denormalised because it is the visibility predicate
  (`graph_pg.py:1711`). Rollups are per collection: `graph_collection_stats`,
  `node_collection_membership`, `node_collection_acl_membership`.
- SharePoint document mode already solved "the collection grant is not the real
  rule": a collection granted to Everyone means SharePoint decides per file
  (`docs/sharepoint-document-access.md`). Anchored evidence reuses that shape.

### The options

**A. Project each source into a real collection as a document.** Write the content
to a collection, mirror the source's audience into collection grants.

**B. Generalise the evidence.** Make `corpus_file_id` and `corpus_id` nullable, add
`evidence_kind` and `evidence_id`, with a per-kind access check.

**C. Anchored evidence.** Keep the columns. Add one hidden collection per source
kind (`file_corpora.origin`, a plain string with no check constraint). Each source
object gets a `corpus_files` row with no chunks, its identity in
`corpus_file_sources` (`source_stable_id`, `source_url`, already unique per
collection). `ReadScope` gains one arm per kind: claims in that collection are
readable when their anchor's source is in the set the source's own reader returns.

**D. Virtual overlay.** Store nothing. Read tables, metrics and artifacts live at
query time and merge them into graph answers.

### Comparison

| Question | A. Project | B. Generalise | C. Anchored | D. Overlay |
|---|---|---|---|---|
| Does the rule follow the source on every read? | No. It follows a mirror of the source. | Yes, once every predicate is rewritten. | Yes. The source's reader answers on each read. | Yes. |
| Search, attribute and name oracles | Unchanged rules, but only against the mirror. | Every path rewritten. Null trap below. | Attribute filters already use filtered claims. Names need work (condition 3). | Each source needs its own search and ranking rules. |
| Unshare | Waits for the grant mirror. | Immediate. | Immediate. | Immediate. |
| Delete | Mirror must delete, or content stays searchable. | Needs a new cascade per source. | Source gone means reader omits it, so hidden at once. A sweep then removes the anchor and its claims by the existing cascade. | Nothing stored. |
| Read cost at about 3.7M claims | Readable array grows by one per artifact, on every document read too. | New predicate on all paths. | Existing arms unchanged. One added arm, plus reader queries (condition 6). Measured in ticket 12. | Union across sources inside a 20 s budget. |
| Migration | New rows, plus a grant-sync system. | Drops two `NOT NULL`, a new unique index, trigger and rollup changes. | None required: new rows only. Possibly one partial index (ticket 12). | None. |
| Behind a switch, existing claims untouched | Yes. | Risky: the read SQL changes shape. | Yes. Switch off means no arm, so the same SQL as today. | Yes. |
| On-prem parity | Same code. | Same code. | Same code, no new dependency. | Same code. |
| Typed 501 on DuckDB | Unchanged, but sync jobs need a guard. | Unchanged. | Unchanged: the graph is PG-only. The anchor writer needs a guard. | New per-source code must also refuse. |
| `leak_matrix` | Needs mirror-lag probes. | Full re-audit. | One new parity check (condition 8). | New probes per source. |
| One graph with shared entities | Yes. | Yes. | Yes. | No: no stored aliases to resolve to. |

### Why not A

Four problems, each from the code:

1. **Collection grants cannot express artifact access.** `_reachable_sql` reads
   `resource_grants`, `artifact_grants`, `artifact_user_grants` and instance
   visibility, plus owner and trashed status. Per-person grants have no collection
   equivalent.
2. **Agents break.** For an agent or co-session, `accessible_collection_ids`
   returns its live intersection unmodified. An agent scoped to an artifact holds
   it under the `artifact` key (`restricted_principal_scope`), not under
   collections, so it would lose the evidence.
3. **Per-collection cost.** The docstring of `approximate_counts_for_collections`
   records 250 to 316 s on a live instance with about 390 collections. The internal
   instance lists 782 artifacts.
4. **Content leaks sideways.** Real collection files reach the Library, chat tools,
   search and `agnes pull` knowledge artifacts (`docs/RBAC.md`). Hiding them from
   all of those is the same work as C, plus a second copy of the text.

It also contradicts source-permissions ticket 13: Agnes would be checking a copy
of a rule that lives in the same Postgres.

### Why not B

B is the honest data model, and C does not rule it out later. It costs too much
for what it adds now:

- `graph_pg.py` mentions `corpus_id` 311 times and `corpus_file_id` 110 times. The
  triggers in migration 0317, the rollups, the alias tables, the functional unique
  index and `sharepoint_collection_consolidation_pg.py` all assume both exist.
- **A null can fail open.** All-evidence mode uses
  `NOT EXISTS (... WHERE NOT (vis))` (`graph_pg.py:1883`) and `bool_and(vis)`
  (`scope.py:532`). If `vis` is null for a null `corpus_id`, then `NOT (vis)` is
  null too, the row is not counted as unreadable, and `bool_and` skips nulls. A
  subject with an unreadable source claim would then pass. Fixing it means touching
  every predicate, and a miss is a leak rather than a gap. Under C every column
  stays non-null, so this cannot arise.

### Why not D

Type-map, search and edges would union N sources inside the existing 20 s budget.
There would also be no stored aliases, so an entity list cannot resolve to anything
and the result is several graphs side by side.

### Conditions if C is built

These are what make the recommendation safe. Each one came from reading a path that
would otherwise leak or break.

1. **Strip anchor collections from the normal readable set** in
   `_unwidened_collection_ids`, and refuse grants on them. Otherwise an admin grant
   to Everyone makes the first arm admit all their claims and skips the source check.
2. **Fail closed in the reader.** A reader that raises returns nothing, and an unknown
   kind returns nothing. Claims stay hidden.
3. **Names follow the file, not the collection.** In collection mode `alias_visible`
   checks `node_alias_sources` per collection (`scope.py:467`). For anchors that would
   show an artifact's entity name to anyone who can read any artifact. Anchor
   collections must use `node_alias_file_sources` per file, as the SharePoint branch
   already does (`scope.py:477`).
4. **Close #4341 first** (still open). In collection mode `facet_labels` and
   `facet_withheld` apply no rule (`scope.py:555`, `scope.py:563`). Once an entity has
   evidence from two sources, a facet label could come from the unreadable one. This
   is an existing bug that becomes worse here.
5. **The admin shortcut must ask every reader.** `unrestricted` and `admin_fast_path`
   return true when collections are `None`. With super admin mode on, an admin has no
   readership on someone else's private artifact (`docs/RBAC.md`). Keep the shortcut
   only when every kind's reader also answers "all".
6. **Protect the connection pool.** `_execute` opens its own connection when
   `conn` is `None`. Resolve reader sets before the read transaction starts, so one
   request never waits on a second connection while holding the first. Ticket 12 measured
   both: resolving first costs almost nothing, and resolving during the read exhausted the
   pool at 30 threads.
7. **Include reader sets in `cache_key`** (`scope.py:213`), or a cached result computed
   for one caller reaches another. Also add the third branch to `fact_claim_visible` in
   document mode, next to the audience branch, since membership rows alone will not
   admit anchors.
8. **Extend `leak_matrix` with a source-parity check.** The HTTP probes already work
   for any subject. Add `fact_subjects[].source`, and for each persona compare reading
   the source directly with reading the subject: a persona refused the source must get
   a 404 on a subject evidenced only by it. Run it before and after an unshare, because
   the sweep itself only reads.
9. **Hide anchors from listings.** There are 33 references that list or select from
   `file_corpora` and 13 modules that query `corpus_files` directly. A miss shows up only
   for admins, since non-admins hold no grant, so the failure is contained, but a repo
   default must change on both the DuckDB and Postgres sides (rule 8).

### Costs and risks to accept

- **A misleading name.** A row called `corpus_files` that is not a file. The glossary and
  ticket 09 should say what an anchor is.
- **Writer contention.** Deleting a file takes an exclusive lock on its collection
  (`ncam_file_deleting`, migration 0317), and claim inserts take it shared. With one
  anchor collection per kind, an anchor delete briefly blocks that kind's inserts. Ticket 12
  measured this as well above any publish rate.
- **A limit on readable anchors.** The array form is proven to 10,000 per caller on the
  synthetic shape. At 25,500 the planner changed plan (ticket 12).
- **Table evidence stops at the table.** Policies do not reach the graph (spec §2), so an
  anchor can only say "may read this table". Row values are ticket 06.
- **Copies stay a known gap.** An artifact made from a restricted document has its own
  audience (`docs/sharepoint-document-access.md`, Known gaps, #4063). Its claims would
  follow that audience. See ticket 02.

### What this ticket did not check

The readers for metrics, plugins, skills, agents, people and groups were not read.
Artifact, memory and table readers were read only far enough to confirm a usable rule
exists; memory also needs its SharePoint dependency check. Ticket 11 covers this.
