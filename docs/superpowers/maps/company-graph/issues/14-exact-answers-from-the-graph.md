# 14 — How does the graph give an exact count, sum or average over what a caller can read?

Type: task
Status: open
Blocked by: the Knowledge Graph Coordinator's measure (see Results)

**Don't size or start this yet.** The Knowledge Graph Coordinator owns the question and the measure. This map owns the
tool build. The ticket's size depends on the measure's results.

## Question

Some questions need an exact number from the graph: how many, how much in total, what's the average, which fall in a
range, broken down by what. Can the graph answer those, for each caller, without revealing anything that caller couldn't
read row by row, and within the read budget at scale?

## What main does today

Read on main at 5806ffb0e0. Nothing was run for this section.

| Gap | Where |
|---|---|
| `graph_search` and `graph_edges` stop at 100 rows, with no paging and no total. They only say that the caller's own results went over the cap (`limit_applied`, `truncated`). | `MAX_SEARCH_LIMIT`, `MAX_EDGES_LIMIT` in `src/repositories/graph_pg.py` |
| The tool text sends agents here anyway: `graph_search` says to use it first for aggregation questions, before any SQL, and `graph_edges` says it lists every relationship and is the tool for aggregation. | `app/api/mcp/foundation_tools.py` |
| `filters` are equality on the projected value, and they run after the candidate cap. There's no range filter. | `GraphRepository.search` |
| `graph_type_map` gives totals per type and nothing finer. | `graph_type_map` |
| I found no path from the SQL query surface to the graph tables, so an agent can't compute the answer there either. This comes from searching the query route, not from trying it. | `app/api/query.py`, `src/db.py` |
| Projection keeps one value per attribute, the one with the latest document date. Values from different periods collapse into one, so a total over projected values can be wrong even when every row is readable. | `_projection_cte_sql` |

## What this should deliver

A permission-filtered aggregate read:

- Count, sum, average, median, min and max, group-by and range filters, over visible nodes and edges, through at least
  one join.
- It returns the result and the rows behind it, so a person or agent can check the number.
- It sits behind a rollout switch, off by default (rule 19), with an authorization policy and an audit posture (rule 7),
  and it changes REST, CLI and MCP together (rule 8).
- The tool text above changes in the same PR, so it stops promising what the row-capped reads can't do.

### Questions the build has to settle

- **Which value gets aggregated.** Projected values collapse periods. Aggregating claims instead counts one fact once per
  document. The tool needs a stated rule, including what a `conflicted` value does to a total.
- **What an incomplete answer looks like.** An exact tool that hits a limit has to refuse or say so. It must never return
  a partial total as if it were complete.

## The visibility gate

This is the hard part. An aggregate must not reveal anything the caller couldn't read row by row, including through small
groups or repeated narrowing.

The rule: compute only over the set the caller can already read. Don't compute a total first and filter it afterwards.
Follow the read rules as they stand, including `graph.visibility_mode` and corrections.

Proof, on the leak matrix (`scripts/leak_matrix.py`, `tests/db_pg/test_leak_matrix_facts_pg.py`), for personas that
include a real non-admin (a paused admin doesn't count, as in ticket 10):

1. **Same as reading the rows.** For each persona and query, the aggregate equals the same calculation done over the rows
   that persona gets from the row reads.
2. **Hidden rows change nothing.** Add rows the persona can't read, including rows that would land in a group of one, and
   the persona's answer stays identical. That covers small groups and repeated narrowing, because no answer depends on
   anything hidden.
3. **Limits don't depend on hidden rows.** A truncation flag, refusal or error reflects only the caller's own set, as the
   current read flags do. A timeout caused by the size of hidden data is a possible signal, and nothing has tested it.

## Budget

- It has to fit the 20 s statement budget (`_STATEMENT_TIMEOUT_MS`) at millions of claims, in collection mode and document
  mode. Ticket 12 shows document mode is where reads break: `edges` on an anchor-only type took about 100 s.
- `_AGGREGATE_STATEMENT_TIMEOUT_MS` is 5 s for per-page-view reads, because scans over all claims once starved the shared
  Postgres pool. A new tool that scans at this scale carries the same risk. The build has to say how many can run at once
  and what protects the pool.
- If reads on document-mode instances need ticket 13's fix first, this ticket says so once the measure reports.

## Results

Waiting on the Knowledge Graph Coordinator: about 15 real questions with known answers, on a synthetic graph at scale, with
no LLM spend. Per-question verdicts and timings go here, in the form ticket 07 uses. The questions are written generically.
Customer names and their own questions stay in that coordinator's state folder.

## Not in this ticket

Attributes on relationships and number typing are a separate question, held by
[ticket 15](15-relationship-attributes-and-number-typing.md). This ticket doesn't assume they exist. It should still work
on the attributes the graph already has.
