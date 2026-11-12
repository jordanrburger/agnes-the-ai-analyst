# 16 — What does the exact-answers measure show?

Type: task
Status: resolved
Blocked by: —

The Knowledge Graph Coordinator ran this measure and holds its script, because the question sources are customer-adjacent.
It can rerun the script against a prototype, and a rebuild takes about 7 minutes.

## Question

Which real questions with exact answers fail on the graph today, why do they fail, and how long do the reads take at
scale?

## How it ran

A synthetic company on main at c4e0b9fdc5, built from a seeded script: 900,970 nodes, 2,434,875 edges, 3,563,317 claims, 20 collections.
True answers come from separate tables that graph reads don't use. There were 16 real questions, written generically here,
each with a common subject (thousands of rows) and a rare one (under about 120 rows). A scripted best-case plan calls the
real `GraphPgRepository` and the real output compaction. No LLM, no spend.

A plan counts as exact only if the answer equals the truth and nothing was flagged as cut.

## Results

**Today's graph tools can't give exact answers about anything common. The stored data and the permission rule both can, in
a few seconds, so the missing piece is the read tool.**

| Result | REST/CLI common | REST/CLI rare | MCP common | MCP rare |
|---|---|---|---|---|
| Exact, within 50 calls | 0 | 11 | 0 | 1 |
| Exact, but 80 calls; two of the three took about 5 min of reads | 0 | 3 | 0 | 0 |
| Stopped at the measure's 5 min cap, unfinished | 0 | 2 | 0 | 1 |
| Cut, and the tool says so | 15 | 0 | 15 | 13 |
| Timed out | 1 | 0 | 1 | 1 |

| # | Question shape | REST common | REST rare | MCP rare |
|---|---|---|---|---|
| 1 | Count clients using a tool | cut: 100 of 11,982 | exact, 2 calls | cut |
| 2 | Count across a union | cut: 200 of 11,650 | exact, 4 calls | cut |
| 3 | Average of a node attribute through an edge | cut: 24% off | exact, 2 calls | cut |
| 4 | Average price of projects using a tool | cut: 9% off | exact, 2 calls | exact, 2 calls |
| 5 | Average of an edge attribute (yearly cost) | cut: 2% off | exact, 2 calls | cut |
| 6 | Complete list | cut: 100 of 11,982 | exact, 2 calls | cut |
| 7 | Benchmark for one period | cut | exact, 80 calls | cut |
| 8 | Skill and industry intersection | cut | stopped at cap, 63 calls | stopped at cap, 62 calls |
| 9 | Filter plus relationship | timed out | exact, 2 calls | timed out |
| 10 | Group by | cut | exact, 80 calls, 293 s | cut |
| 11 | Median with a range filter through a join | cut: 17% off | exact, 2 calls | cut |
| 12 | Range filter through a join | cut: 25 of 2,429 | exact, 2 calls | cut |
| 13 | Latest, with an or and a range | cut | stopped at cap, 75 calls | cut |
| 14 | Latest across three hops, then team and documents | cut | exact, 27 calls, 114 s | cut |
| 15 | Filtered list with a reason | cut | exact, 80 calls, 287 s | cut |
| 16 | Negation | cut | exact, 28 calls, 121 s | cut |

"Off" compares the partial answer from the rows returned with the truth. Those rows aren't a random sample. Question 7's 80
calls took 7.5 s, because they don't go through the slow edge read in finding 3.

### Findings

1. **There's no route past the cap.** There's no paging, and walking clients one at a time is about 150,000 calls: over 10
   days at the 6 s read for one node below, about 42 hours on the admin path.
2. **The MCP limit is tighter than the 100-row cap.** The 20k character output limit keeps 13 of 100 rows with 11 attributes,
   30 with 2, and 47 with none, so an agent over MCP rarely sees even a rare subject whole. REST and CLI don't have this
   limit. The row width is assumed, but even bare rows don't fit.
3. **Edge reads for one node slow down as a reader's grants grow.** This means a read pinned to one node with `src_id` or
   `dst_id`, not ticket 01's anchored claims. One read of a few rows took about 1 s on the admin path, 1.5 s with 1 of 20
   collections, 3 s with 10, and 6 to 10 s with all 20 listed. The plan gathers every visible edge and checks each against
   claims (`edge_candidate_ids`), then joins down to that node (2.4M candidates, 12M buffer hits, for 18 rows). This alone is
   why the loop plans took minutes. The Knowledge Graph Coordinator is raising it as its own card. The direct SQL below
   doesn't go through this step, so its timings don't carry this cost.
4. **One wrong answer carries no flag.** Projected attributes silently return the latest period. Question 7 gave 4.61% (fiscal
   2024) when asked about fiscal 2023, 4.81%. Every other wrong partial answer at the tool level was flagged as cut.

### Which values to aggregate

**One value per fact per period.** Neither existing rule works alone:

| Case | Truth | Raw claims | Projected values | One value per fact, period filtered first |
|---|---|---|---|---|
| 20% of facts appear in two documents, a sum | 3.25B | 3.89B | 3.25B | Not reported separately |
| Three periods, a ratio | 5.07% | 5.11% | 4.71% (latest period, not stated) | 5.07% |

### Load and upper bound

- **Pool:** 16 concurrent aggregates ran with no errors. Median was 0.26 s for one tool and 3.0 s across all clients by
  industry. Name search slowed from 0.17 s to 0.53 s. This used a private 20-connection pool, so it doesn't reproduce
  starvation of the app's shared pool.
- **Direct SQL, the upper bound for a tool:** hand-written per question, using the real `claim_visible` rule. All 64 runs (32
  question-subject pairs, wide and narrow reader) matched the truth, and the slowest question took 3.1 s. The slowest
  whole-graph group-by took a median of 5.1 s for a reader listed on all 20 collections and 0.5 s for one on 10. **Treat that
  5.1 s as unreliable.** The rerun below took 0.59 s on the same query, which #6568 doesn't change, so the first number was
  probably a cold cache or machine load.

### Ticket 14's visibility proof, as far as it can be run

- **Part 1 works in SQL.** The aggregate equals the same sum over that reader's rows, in all 32 narrow runs against the truth
  tables.
- **Part 2 works in SQL.** A new hidden edge and a hidden higher value on a visible edge both left the narrow reader's count
  and average unchanged, while the wide reader's moved.
- **Part 3 can't be tested until a tool exists,** because the SQL has no limits. Small-group inference isn't tested.

### Relationship attributes (ticket 15)

A free proof with a scripted extractor shows storage needs no product change. A note in the relationship's `ai_context`
already reaches the prompt through `render_ontology`, and edge claims keep their `attrs`, returned by `graph_edges`. Two
limits: nothing coerces types (`$90,000` and `FY22` stayed strings), and two years on one edge come back as `conflicted` when
claims have no document date, or collapse to the latest when they do.

### Limits of this evidence

- Synthetic and clean: one node per entity, no duplicates, no extraction errors. This is the best case. Real counts will be
  further off until entities resolve.
- The plans were scripted by someone who knows the schema, so a real agent would do no better.
- Collection mode only. Document mode wasn't measured, and ticket 12 says it's where reads break.
- The direct SQL applies `claim_visible` only, not corrections, withheld subjects or endpoint gates, so it isn't the whole
  visibility gate.
- No anchored claims. The data has no anchor collections and the scopes had `anchors=None`, so the anchored arm of
  `claim_visible` wasn't live, and no timing here carries its cost.
- The direct SQL added no indexes to main's schema, though not every query plan was read. Every direct query starts from an
  edge type or a named node, so a range filter on an attribute alone is unmeasured.
- Repository level, not HTTP, and without the content markers, which would make MCP rows slightly wider.
- A shared laptop, fsync off, load between 3 and 7 during the plan runs, so treat timings as comparisons.

### Rerun after #6568 (5 Nov)

**#6568 made rare-subject plans hundreds of times faster, but no answer changed for common subjects, so the gap is still the read
tool.** The Knowledge Graph Coordinator reran the same graph script and 16 questions on main at 62d428f432, at repository level, in
collection mode.

| Result | REST common | REST rare | MCP common | MCP rare |
|---|---|---|---|---|
| Exact, within 50 calls | 0 | 11 (was 11) | 0 | 1 (was 1) |
| Exact, about 80 calls | 0 | 4 (was 3) | 0 | 0 |
| Unfinished | 0 | 1 (was 2) | 0 | 0 (was 1) |
| Cut, and the tool says so | 15 | 0 | 15 | 14 (was 13) |
| Timed out | 1 | 0 | 1 | 1 |

| Rare question, REST | Before: calls, read time | After: calls, read time |
|---|---|---|
| 10, group by | 80, 293 s | 80, 0.59 s |
| 15, filtered list with a reason | 80, 287 s | 80, 0.31 s |
| 14, latest across three hops | 27, 114 s | 27, 0.30 s |
| 16, negation | 28, 121 s | 28, 0.33 s |
| 13, latest with an or and a range | stopped at 5 min | 81, 0.48 s, now exact |
| 8, skill and industry intersection | stopped at 5 min, 63 calls | stopped at a 400-call limit in 2.7 s, unfinished |

- **Speed was the only thing #6568 could change,** so every read limit stands. Question 13 moved only because it can now finish.
- **Question 8 now shows a real cap.** It reaches a person with more than 100 rows, which the slowness was hiding. On MCP it now
  reports cut after 356 calls, because the output limit cuts rows first.
- **Question 9 still times out** on attribute-filtered `graph_search`, common on both routes and rare on MCP. #6568 doesn't touch
  that read.
- **Direct SQL:** 64 of 64 matched the truth again, and the slowest question took 2.0 s, with load rising near the end.
- **16 concurrent aggregates:** no errors, a median of 0.19 s for one tool and 2.6 s across all clients by industry, with name
  search at 0.25 to 0.37 s. The limit is the same as before: a private pool, not the app's shared one.

This rerun doesn't cover the full visibility gate or anchored claims. Ticket 14's slice 1 measures those.

### What was checked here

This map's session didn't rerun the measure. It checked the limits named above against main at d856f61127, by reading the
code: `MAX_SEARCH_LIMIT` and `MAX_EDGES_LIMIT` are 100, `_STATEMENT_TIMEOUT_MS` is 20 s, `_AGGREGATE_STATEMENT_TIMEOUT_MS` is
5 s, and `DEFAULT_SEARCH_MAX_CHARS` is 20k and reaches the graph tools through `compact_listing` and `compact_graph_result`.
The counts in the first table add up against the second.
