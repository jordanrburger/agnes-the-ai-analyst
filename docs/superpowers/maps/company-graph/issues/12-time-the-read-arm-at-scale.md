# 12 — Does the anchored read arm stay within budget at about 3.7M claims?

Type: task
Status: resolved
Blocked by: 01

## Question

Ticket 01's read-cost column is reasoned, not measured. On a local synthetic database at that size,
with no customer data and no LLM calls, time the search, edges, neighbors and type-map queries before
and after adding the arm, for a caller with a few thousand readable anchors.

Check: plans with the arm off are unchanged; reader queries run before the read transaction; pool use
under concurrent reads; whether array or subselect form is better; lock contention from one anchor
collection per kind. If the numbers break the budget, reopen ticket 01.

## Answer

**Ticket 01 stands, with one new blocker and tighter limits.** In collection mode the arm stays
within budget at 3,000 anchors. In SharePoint document mode one case fails: `edges` on a type used
only by anchored claims, for a caller with few readable collections, took about 100 s against the
20 s budget. Document-based types were fine. So collection-mode instances can go first, and document
mode waits on [ticket 13](13-anchor-only-edge-types-in-document-mode.md).

### What this does and does not show

Everything here is **synthetic**, with an invented shape. It tests how the query behaves, and does not
predict timings on any real instance.

- **Data:** 3.7M document claims plus 310k anchored claims, 650k nodes, 1.3M edges, 300k files, 400
  collections and 25,500 anchors. Skew is invented. The largest hub has 28,543 edges. Quotes are 160
  characters.
- **Callers:** "narrow" reads 20 collections, which are the largest because of the skew. "Wide" reads
  all 400.
- **Document mode:** every document file is marked SharePoint and bound to one of 2,000 ACL sets. The
  caller holds 300 of them.
- **The arm is throwaway code.** A subclass of `ReadScope` in a scratch script added the arm to the
  claim, alias and fact rules. It was run through the real `GraphPgRepository` on the real schema
  (`alembic upgrade head`). It is not the code that would ship, and the HTTP layer was not exercised.
- **Setup:** PostgreSQL 16.11, `shared_buffers` 1 GB, on a shared laptop with other sessions running.
- **Time and load:** about 96 active minutes across the main runs, plus short diagnostics. Timers
  stop if the machine sleeps. One-minute load, sampled during the read runs, was 1.7 to 6.8, and the
  fifteen-minute average reached 9.6 around the raised-budget searches. The concurrent runs generated
  their own load of 12 to 50, so treat those as comparisons only.
- **Not timed:** readers for memory and tables. Only the artifact reader was timed.

### Reads: collection mode

Median milliseconds, arm off then arm with 3,000 anchors. Budget is 20,000 ms.

| Query | Narrow | Wide |
|---|---|---|
| Type map, nodes | 2049 → 2085 | 2158 → 2460 |
| Type map, edges | 1900 → 1934 | 1857 → 1878 |
| Search by name | 117 → 127 | 206 → 629 |
| Search, rare type | 1756 → 1839 | over budget both ways (below) |
| Edges, largest type | 559 → 576 | 581 → 602 |
| Edges with quotes | 556 → 587 | 574 → 594 |
| Edges, second hop | 1137 → 1172 | 1129 → 1139 |
| Edges, anchor-only type | 382 → 2584 | 386 → 2230 |
| Neighbors, hub, one hop | 43 → 68 | 57 → 229 |
| Neighbors, hub, two hops | 535 → 1012 | 1181 → 1543 |
| Neighbors, hub, with quotes | 145 → 190 | 163 → 216 |
| Claims on a hub | 13 → 22 | 28 → 37 |

With the arm off, an anchor-only type returns nothing, so that row compares an empty answer with a
real one rather than showing overhead.

### Reads: document mode

Same layout, 3,000 anchors.

| Query | Narrow | Wide |
|---|---|---|
| Type map, nodes | 3602 → 4049 | 4255 → 4385 |
| Type map, edges | 6111 → 6315 | 11456 → 11122 |
| Search by name | 221 → 264 | 254 → 282 |
| Edges, largest type | 608 → 642 | 634 → 643 |
| Edges with quotes | 608 → 672 | 633 → 662 |
| Edges, second hop | **1463 → 10962** | 6632 → 6661 |
| **Edges, anchor-only type** | **429 → over budget** | 10860 → 10714 |
| Neighbors, hub, one hop | 129 → 171 | 138 → 177 |
| Neighbors, hub, two hops | 782 → 1165 | 1861 → 2720 |
| Neighbors, hub, with quotes | 325 → 434 | 522 → 587 |
| Claims on a hub | 80 → 55 | 63 → 74 |

The failing case took about 97 s to 101 s with the budget raised to 120 s. Evaluating the anchor test
first did not help. Reducing to 300 anchors still took 16 s, so array size is not the cause. Three
document-based edge types (40k to 66k edges each) stayed under 1.6 s with the arm off and on.

The same query also moves a lot with the arm off when few rows match: 420 ms with 50 collections,
5.3 s with 5, and 9.1 s with 200. So the arm pushes an existing weak spot over the limit rather than
creating one. Whether options A or B would avoid it was not tested.

### Array size and form

- **Array form, 10,000 anchors:** edges, search and type maps stayed within about 1.2× of baseline,
  apart from the anchor-only row above. Neighbors and claims reads rose up to about 3× (two-hop
  neighbors, 613 → 1942 ms).
- **Array form, 25,500 anchors:** the planner changed plan. Second-hop edges went from 1137 to 10760 ms
  for a narrow caller, and one of three wide runs hit the budget. Two-hop neighbors reached about 6×.
- **Subselect form:** worse, contrary to what I expected. Name search and anchor-only edges hit the
  budget at 25,500 anchors, and second-hop edges reached 10 s at 3,000. Rejected.

**Limit:** use the array form, proven to 10,000 readable anchors on this shape. Above that it needs
more work. For scale, the internal instance's artifact list shows 782 rows.

### Pool

Pool 5 + 10 with a 30 s wait, as in the code's defaults. "Before" resolves reader sets before the read
starts, and "lazy" resolves them on a second connection during the read.

| Threads and mix | Mode | Requests | p50 ms | Pool timeouts | Nested checkouts |
|---|---|---|---|---|---|
| 30, normal | Arm off | 249 | 927 | 0 | 0 |
| 30, normal | Before | 241 | 1186 | 0 | 0 |
| 30, normal | **Lazy** | **64** | **30046** | **41** | 12 |
| 30, with queries that time out | Arm off | 255 | 1921 | 3 | 0 |
| 30, with queries that time out | Before | 245 | 2653 | 2 | 0 |
| 30, with queries that time out | **Lazy** | **106** | **30004** | **41** | 38 |

At 15 threads lazy resolution did not fail, but its p50 doubled. This proves ticket 01's condition 6:
resolving reader sets first costs almost nothing, and not doing so exhausts the pool.

### Reader, writes and correctness

- **Artifact reader:** `reachable_ids_for_user` took 15 to 18 ms when warm, returning 3,000 or 20,000
  ids from 20,000 artifacts, with one 74 ms outlier.
- **One anchor collection per kind:** 8 writers each writing 10 claims per transaction reached 52 tx/s
  (p95 413 ms, worst 2.5 s) in one evidence collection, against 111 tx/s (p95 82 ms) across 8 document
  collections. Adding one anchor delete per second cost 176 to 194 ms per delete, with no errors. That
  is real contention, but far above any publish rate, so one collection per kind is fine.
- **The arm admits the right claims**, as a basic check rather than a leak test. An anchor-only subject
  is hidden with the arm off and visible with it. A subject on an unreadable anchor stays hidden. A
  subject with one readable and one unreadable anchor shows only the readable claim in any-evidence
  mode and is hidden in all-evidence mode.
- **Arm off:** with no anchors, the rule's SQL text was identical to stock `ReadScope`. Only the claim
  rule was compared this way.

### A baseline problem found on the way

With the arm off, search by a common type or with an attribute filter exceeded the 20 s budget, and
still had not finished at 150 s. Search by a rare type for a wide caller took about 88 s. The arm made
no difference: 88 s off, 87 s on. This may come from the invented shape, or it may be real. The
Knowledge Graph Coordinator has been told.

**Update (19 Nov, [TEAG-2225](https://linear.app/keboola/issue/TEAG-2225)).** It was real, and it had two causes. Both
are fixed without a switch, because answers are unchanged.

- **Search with an attribute filter.** The filter put every node of the type into the candidate set, with no
  limit. Visibility then ran as an unhashed scan of the evidence for each candidate, and attributes were worked out
  for every visible node before the filter applied. On main, admin did not finish in 600 s. The candidate set now
  holds only nodes that have a readable claim carrying the filtered value. Evidence that comes only through an edge is
  skipped, because a node passes a filter only on its own claims. A filtered search on the 183k-node type now
  takes 0.6 to 2.8 s for every collection-mode reader and 0.4 to 3.0 s for every document-mode reader, at load
  3 to 31. Two first reads after a long idle period took 7.7 s on main and the branch alike; run again, they took
  0.5 to 3.9 s. Main timed out on 15 of 27 collection-mode and 11 of 24 document-mode reads, and took 4.3 to
  19.6 s for the rest. Given 600 s, main still did not finish two of them. A reader who can read fewer than 1,000
  claims keeps main's plan on a type with fewer than 10,000 nodes, because there main's plan is faster.
- **Type-only search for a reader who sees little of the type.** The search checks the type's nodes one by one until
  it has a page. In document mode, a reader holding 0 or 1 permission sets timed out on a 150k or 300k-node type.
  When the reader can read at most about 50,000 claims, the search now checks only nodes that have a claim in a file
  the reader can open. It builds that set from claims and bindings, never from the collection stats, so stale stats
  cannot change it.

The same reads on the 400-collection shape here were not re-timed. Its generator was not kept, so the fix was
measured on the Knowledge Graph Coordinator's world with a 183k-node document type added.

### Reproducing

The generator and scripts were throwaway, kept out of this repository, and the database was deleted
afterwards. The Knowledge Graph Coordinator's generator was not used: it has one collection and mild
hubs, and this question depends on crossing collections and on hub nodes.
