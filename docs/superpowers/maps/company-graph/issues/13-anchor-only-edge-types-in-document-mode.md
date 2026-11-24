# 13 — How do `edges` reads on anchor-only types fit the budget in document mode?

Type: task
Status: resolved
Blocked by: 12

## Question

[Ticket 12](12-time-the-read-arm-at-scale.md) measured about 100 s against a 20 s budget for `edges` on
a relationship type used only by anchored claims, in SharePoint document mode, for a caller with few
readable collections, on synthetic data. Second-hop edges for the same caller went from 1.5 s to 11 s.

Document-mode instances cannot get source evidence until this fits. Options to try, none tested yet:
read anchored and document evidence as two separate queries and merge them; or start from the type's
edges rather than from all edge memberships.

Re-time on the ticket 12 shape. Check first that the generator's anchor-only type is realistic. Ticket 03's core
relationships all come from records, so they are likely to be anchor-only unless a company's extraction also produces
them. That would make this the common case rather than an edge case.

## Answer

**It fits, with one change to `edges` and one named limit.** The change: a read of one relationship type starts from
that type's own candidates and checks endpoints only on edges the reader can see. After it, no `edges` shape
passes 12 s for any reader, with anchors on, hidden or off, and the ones that failed take 2 to 10 s. The named limit is the edge type map for readers who
can open almost everything, and it has nothing to do with anchors. Anchors in document mode then ship behind their own
switch, with ticket 01 condition 7 done in the same change.

### What this does and does not show

Everything is **synthetic**. It shows how the queries behave, not timings on any real instance.

- **Data:** the Knowledge Graph Coordinator's world with the document-mode seed from the pinned-edges fix: 900,970
  nodes, 2.43M edges, 3.56M claims and 9,345 corrections, including `revealed`, in 20 collections. Every one of the
  300,000 files is SharePoint and bound to one of 1,940 permission sets, 97 per collection. The anchored copy adds
  25,500 source records with about 306,000 anchored claims on `uses` (about 280,000 edges) and `computed_from`
  (about 1,000).
- **Readers:** 1, 10, 97, 485, 970, 1,843 and 1,940 permission sets, all 20 collections listed. Anchors are off (no
  anchor rows), hidden (the switch refusing, as today), on (3,000 readable anchor files) or all readable. Anchors
  were turned on only in the timing script, with a fixed anchor gate.
- **Setup:** PostgreSQL 16.11, `shared_buffers` 1 GB, on a shared laptop. The product's statement bounds applied:
  20 s for `edges`, 20 s per Library statement. Load is logged next to every run. Clean runs were at a one-minute
  load of 2 to 12. An earlier pass at load 13 to 58 pushed type-only search and the aggregates over 20 s for the
  widest readers, so headroom is thin on a busy host.
- **Not timed:** a real permission lookup (sets were fixed), the HTTP layer, and the second hop of #6689.

### Main, document mode, anchors on

Seconds, clean run at load 2 to 11.

| Read | 1 set | 97 sets | All 1,940 sets | All sets, anchors hidden |
|---|---|---|---|---|
| `edges` `uses`, unpinned | 1.7 | 2.2 | over budget | over budget |
| `edges` `computed_from`, unpinned | 2.4 | 2.5 | over budget | 2.1 |
| `edges` `uses`, pinned (src, dst, second hop) | 0.03 to 0.05 | 0.03 to 0.05 | 0.07 to 0.11 | 0.04 |
| Type map, nodes | 1.4 | 1.7 | 10.2 | 9.5 |
| Type map, edges | 4.2 | 4.4 | over budget | over budget |
| Search, `type=artifact` | 3.3 | 3.3 | 9.1 | 1.8 |
| Search, `type=table` | 3.1 | 3.1 | 9.1 | 0.8 |
| Exact answers, count `uses` | 0.6 | 0.7 | 5.5 | 1.2 |
| Exact answers, count of `artifact` nodes | 0.3 | 0.3 | 3.3 | 3.3 |
| Exact answers, count `led` (document type) | 0.3 | 3.0 | 6.9 | 7.1 |

Both failures also happen with anchors hidden, so anchors do not cause them. Where anchors add the most is type-only
search on an anchor-only node type for the widest readers: about 1 to 2 s becomes about 9 to 11 s.

### Why `edges` was slow

An unpinned `edges` read checked visibility for every edge in the graph (2.66M probes into `claims` and the
SharePoint binding table, 264 s uncapped) and kept the requested type only at the end. With many permission sets
the planner also ran both endpoint visibility checks on every edge of the type before its own evidence, which costs
about the square of a hub's degree when the reader can see few of them.

### Options tried

All against the same data, with local overrides in the timing script.

- **Pin by type alone:** fixes small types (`computed_from`: over budget to 0.4 s), but a wide reader who sees none of
  a large type still times out, and a large document type slows from 0.6 s to 2.7 s.
- **Materialise the edge gate:** the endpoint checks still run on edges the reader cannot see.
- **Select visible edges first, then check endpoints:** fixes the empty case, but checks endpoints on every visible
  edge, so a large document type reaches 17 to 19 s.
- **Shipped:** start from `edges_of_type_candidates` (readable collections, readable anchor collections and readable
  anchor files, the candidates slice 1's exact answers already use); select the visible edges of the type in a
  materialised step; check endpoints lazily in id order so `LIMIT` stops early. As a test override, every `edges` shape
  was at most 4.7 s for every reader at load about 2.5. In the shipped code, over 2,387 reads compared with main, the
  slowest was 11.2 s at load 5 to 12. Reading the two kinds of evidence as two queries and merging them was not needed:
  per-kind candidates do the same in one query.
- **Only where it helps:** the new plan runs only for an unpinned read under the SharePoint read model. In collection
  mode it made wide readers slower (summed over a run, 31 s became 76 s), because nearly every edge is visible there
  and the old plan's `LIMIT` already stops early. So collection mode, pinned reads and the second hop keep the old SQL.
- **Behind a switch:** in document mode with anchors off, the new plan makes a wide reader's read of a large type
  they mostly can see slower: the Map overview's 8 parallel reads went from about 1 s to about 6 to 9 s for readers
  with 970 or more sets. It fixes the case where a reader sees few edges of a large type, for example an endpoint
  filter that matches nothing (64.6 s on main, 7.6 s with it). That case is common with anchor-only types and rare
  without them, so `graph_type_first_edges` keeps it off by default, and anchors in document mode turn it on.

### Anchor-only types are the common case

All seven record relationships on `main` come only from records (`CORE_EDGE_TYPES`, enforced by
`refuse_off_core_relationship`). Document extraction renders only the company's own ontology and never writes the
`kind:id:` keys record nodes carry. So record edges stay anchor-only even when a company relationship has the same
name. To count them on a real instance, an operator runs, read-only:

```sql
SELECT e.type, count(*) AS edges,
       count(*) FILTER (WHERE NOT EXISTS (SELECT 1 FROM claims c WHERE c.edge_id = e.id
                                          AND NOT starts_with(c.corpus_id, 'anchor_'))) AS anchor_only
FROM edges e
WHERE EXISTS (SELECT 1 FROM claims c WHERE c.edge_id = e.id AND starts_with(c.corpus_id, 'anchor_'))
GROUP BY 1 ORDER BY 2 DESC;
```

### Shipped reads in document mode today, anchors off

Seconds, one run each at load 8 to 12. The type-map route runs both statements one after the other. The Map overview
reads the type map, then `edges` for its 8 largest relationship types in parallel.

| Reader | Type map nodes | Type map edges | Type-map route | Facets | 8 `edges`, worst | Map overview |
|---|---|---|---|---|---|---|
| 1 set | 1.2 | 4.3 | 5.5 | 1.7 | 1.9 | 9.2 |
| 10 sets, spread | 6.5 | 10.3 | 16.8 | 8.3 | 2.9 | 20.1 |
| 97 sets | 1.5 | 3.7 | 5.1 | 3.8 | 1.1 | 7.5 |
| 485 sets | 3.4 | 9.7 | 13.1 | 7.7 | 0.5 | 14.2 |
| 970 sets | 8.7 | 12.2 | 20.9 | 15.5 | 0.5 | 21.8 |
| 1,843 sets | 10.0 | 17.2 | 27.2 | over budget | 0.6 | 28.1 |
| All 1,940 sets | 9.6 | 17.9 | 27.5 | over budget | 0.5 | 28.6 |

- **`edges` is not the slow shipped read today.** In this world every document type spans every collection, so a wide
  reader sees plenty of each type. The `edges` failure needs many permission sets and few visible edges of a large
  type: common with anchor-only types, rare without them.
- **Facets** time out from 1,843 sets, and the **type map** route and Map overview take 21 to 29 s for readers who can
  open half or more. Each statement stays under its own bound, but nothing bounds the route as a whole.
- **With the anchored graph,** hidden or on, the edges type map passes 20 s for the widest reader, so the Map overview
  fails at its first step. Readable anchors add little to these surfaces; the extra rows do it.

### Named limits

- **The edge type map for readers who can open almost everything.** It checks every edge's own evidence against the
  reader's permission sets, because edges have no equivalent of `node_collection_acl_membership`. That likely fix is
  a migration, so it is not part of this ticket.
- **Facets in document mode for wide readers** time out today without anchors. Not diagnosed here.
- **Exact answers keep refusing in document mode.** Slice 1's shapes measured at most 7 s at low load, but the
  second hop (#6689) was not timed, so lifting the refusal is ticket 14's slice 3.

**Update (6 Nov).** #6705 fixed the first two limits without a migration. Its one set-based selection of readable edges,
shared by the edge count, node evidence and facets, kept facets at no more than 12.1 s and the Map's whole opening at no more
than 10.9 s for every reader shape, anchors on or off, at load 9.7 to 15.8 on synthetic data. Edges and nodes admitted matched
the current gate exactly in 16 of 16 runs.

**Update (18 Nov, ticket 14 slice 3, TEAG-2221).** Exact answers now run in document mode behind
`graph_exact_answers_document_mode`, but only under `any_evidence`. Under `all_evidence` they still refuse, because
`node_visible`'s `all_evidence` branch doesn't fit for a reader who can open most documents. It is the one read that broke:

- **What it does.** A node passes only if every relevant claim is readable: its own claims and those of every incident
  edge that isn't withheld. A reader who can open almost everything rarely fails early, so every relevant claim of every
  endpoint is read, and each pays the per-file rule as two correlated probes, `corpus_files` and then `sp_file_bindings`
  with `acl_set_id = ANY` over the reader's sets.
- **Measured.** On the ticket 12 world with 1,940 sets, 10% non-SharePoint files, 2% unverified bindings, 14% mixed-ACL
  nodes and 9% reader-dependent values, a reader holding every set timed out at 20 s on exact-answer questions 9, 10 and
  15 at load 6 to 8. `EXPLAIN ANALYZE` of question 9 took 47.8 s, 44 s of it in `visible_endpoints`, about 300,000 file
  probes over 23,422 endpoints. The same query in collection mode took 8.1 s.
- **A plan choice adds to it.** Postgres planned the withheld-edge check inside the incident-edge claims as a hash anti
  join that scans `corrections` once per endpoint, about 28 s of the 44. Hashing that list once (`e1.id NOT IN (...)`)
  brought question 9 to 35.8 s, so it doesn't fix the read. It isn't shipped.
- **`node_collection_acl_membership` doesn't fix it.** It covers a node's own claims, and `all_evidence` needs the
  incident edges' claims too.
- **What would fix it.** A read key per claim or per file that the rule compares in place, or an ACL membership table for
  edges. Either is a migration, so it needs its own decision.

**What's merged and what isn't:**
- **#6703** (`graph.type_first_edges`, off by default) has merged.
- **#6704** (`graph_source_anchors_document_mode`, off by default) has merged too. With it off, `src/source_anchors.py` still
  hides anchored claims from everyone in document mode.
- **The order to turn them on:** #6704's switch turns the type-first read on with it, and its text says to leave it off until
  #6705 is released. Turning it on for an instance is Jordan's call.

**Collection mode:** an endpoint-filtered `edges` read in collection mode (`led`, person to engagement) took about 29 s for a
reader on one collection. #6713, merged on 6 Nov, extends the type-first read to collection mode for readers who lack a collection and for record
types. On synthetic data its answers matched main on all 2,955 reads, and that read fell to about 1 to 3 s. Readers who can
open almost everything pay 2.3 to 4.7 s on some reads main answers in under 0.5 s, and one read that matches nothing stays at
about 29 s. Choosing the plan by how selective the filter is would fix both, and that follow-up is recorded on #6500.

**Update (19 Nov, [TEAG-2225](https://linear.app/keboola/issue/TEAG-2225)).** The read that matches nothing is fixed. When
an endpoint type is given and no edge of the type has it, one check over `edges` finds that out first. The read then returns
an empty page and skips the gate. When an edge matches, the check stops at the first one: at most 5 ms, or 155 ms on a cold
first call. When none does, it reads the whole table: 0.2 to 1.3 s on 3.18M edges. `covers` and `worked_on` to a client
went from 3 s to a timeout, to about 1 s, for every reader including admin. `uses` from a table went from 0.4 to 14 s to under
0.6 s. Readers who see nothing pay for the check: those two reads went from 0.02 s to about 1 s for them.

Choosing the plan by selectivity was tried as a 2 s probe of main's walk, and dropped. It won on `worked_on` (3.5 to 6.4 s
down to about 1 s), but readers of half the collections or more paid the 2 s wherever the walk lost: `covers` contract to
engagement went from 8.2 to 20.7 s. So near-wide readers keep the 2.3 to 4.7 s cost, and main's plan choice stands.

### How many permission sets a real reader holds

A permission set is one list of principals, shared by every document that list covers. The synthetic shape is
invented: 97 even sets per collection. In a real tenant, a few broad sets inherited at site level usually cover most
files, and many small sets cover files with their own permissions. So a broadly permissioned employee can read most
content while holding far fewer than every set. Cost tracks how much a reader can see more than the number of sets.
The 10-set reader spread across collections is also slow. For real numbers an operator runs, read-only:
`SELECT status, count(*) FROM sp_acl_sets GROUP BY 1`, files per set from `sp_file_bindings`, and
`len(readable_sets_for(user_id).set_ids)` for a few typical users in the app container.

### Reproducing

The world and seed scripts are the Knowledge Graph Coordinator's, kept out of this repository. The timing and
comparison scripts were throwaway.
