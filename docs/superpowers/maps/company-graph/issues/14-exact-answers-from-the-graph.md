# 14 — How does the graph give an exact count, sum or average over what a caller can read?

Type: task
Status: open
Blocked by: —

**Slices 0 to 3 are done, so don't start anything here unasked.**
- **Slice 0:** #6564 shipped it.
- **Slice 1:** #6662 shipped the aggregate read, behind `graph.exact_answers`, off by default. #6568 shipped the narrower starting
  set it reuses.
- **Slice 2:** #6689 merged on 16 Nov, behind the same switch, `graph_exact_answers`, off by default. Jordan accepted its
  hidden-row timing that day ("Accept it, same as slice 1"), with no index. He chose it on 5 Nov ("Yes, plan it next"). The plan is
  `docs/superpowers/plans/2026-11-05-exact-answers-second-hop.md` on branch `claude/company-graph-second-hop-plan`. It adds one
  optional `via` edge type for questions 10, 11, 12 and 15, and leaves unions, negation and three hops (2, 8, 13, 14 and 16) until
  someone asks. The plan's own timing comes first, under the same 20 s stop. Jordan's part 3 ruling covers one edge type, so a
  different hidden-row cost on two types comes back to him as a new question.
- **Slice 3** (TEAG-2221): document mode was timed and the refusal lifted behind `graph_exact_answers_document_mode`, off by
  default, only under `any_evidence`. Under `all_evidence` it still refuses. See *Document mode (slice 3)* below.

The frontier query still lists this ticket, but the Company brain coordinator holds the build cards. The Knowledge Graph
Coordinator owns the question and the measure ([ticket 16](16-exact-answers-measure.md)). This map owns the tool build.

## Question

Some questions need an exact number from the graph: how many, how much in total, what's the average, which fall in a
range, broken down by what. Can the graph answer those, for each caller, without revealing anything that caller couldn't
read row by row, and within the read budget at scale?

## What main does today

Read on main at 5806ffb0e0. Nothing was run for this section.

| Gap | Where |
|---|---|
| `graph_search` and `graph_edges` stop at 100 rows, with no paging and no total. They only say that the caller's own results went over the cap (`limit_applied`, `truncated`). | `MAX_SEARCH_LIMIT`, `MAX_EDGES_LIMIT` in `src/repositories/graph_pg.py` |
| Fixed by #6564: the tool text sent agents here anyway. An instance with a saved Workspace Prompt override keeps its own text until an admin edits it, though tool descriptions still reach it. No agent has been run against the new text, and ticket 16 can't test that, because it uses no LLM. | `app/api/mcp/foundation_tools.py` |
| Added 5 Nov, on main at 980bfc586a: `graph_facets` cuts silently. `limit_per_type` caps each value list and sets no flag, so a total read from it would be short with no warning. | `facet_values` in `src/repositories/graph_pg.py` |
| `filters` are equality on the projected value, and they run after the candidate cap. There's no range filter. | `GraphRepository.search` |
| `graph_type_map` gives totals per type and nothing finer. | `graph_type_map` |
| I found no path from the SQL query surface to the graph tables, so an agent can't compute the answer there either. This comes from searching the query route, not from trying it. | `app/api/query.py`, `src/db.py` |
| Projection keeps one value per attribute, the one with the latest document date. Values from different periods collapse into one, so a total over projected values can be wrong even when every row is readable. | `_projection_cte_sql` |

## Size (4 Nov, from ticket 16)

**Ticket 16 confirms the missing piece is the read tool.** None of the 16 questions came back exact on a common subject,
while hand-written SQL over the same data matched the truth in all 64 runs. This is about four PRs and no LLM spend. It
works on claims that already exist, so it doesn't depend on the record route, and the record route doesn't depend on it.
An instance with an empty graph has nothing to aggregate.

**No migration for shapes that start from a relationship or a named node.** Ticket 16's SQL ran on main's schema and added no
indexes, though not every query plan was read. **A range filter on an attribute alone is unmeasured and may need one,** such as
every client with revenue above $100M. A search of the migrations finds no index on `attrs`, and `graph_search` with attribute
filters timed out at 20 s (question 9).

| Slice | What it does | Size |
|---|---|---|
| 0 | Fix the tool text. `graph_search` and `graph_edges` stop calling themselves the tool for aggregation, and `graph_edges` stops saying it lists every relationship. Say that a projected value is the latest document date's, and that `graph_claims` holds the others. | Small, one PR. It can ship on its own now, because it corrects agents today. |
| 1 | The aggregate read: count, sum, average, median, min and max, range filters and group-by, on one type and through one hop. One value per fact per period, rows paged, REST, CLI and MCP, behind a rollout switch, and all three parts of the proof. | The largest. Most of the work is the gate and the proof, not the arithmetic. |
| 2 | A bounded second hop, as Jordan chose on 5 Nov: one optional `via` edge type for questions 10, 11, 12 and 15, which each need two edge types. Question 15 also needs named attributes on rows. | Medium. Built in its own PR, timed first; Jordan rules on its hidden-row timing. |
| Later | Three hops, unions and negation, for questions 2, 8, 13, 14 and 16. Held until someone asks. | Not sized. |
| 3 | Time document mode, then either turn it on or say it waits for ticket 13. | Small to time. Its result decides the rest. |

**Slice 1 is done when** the Knowledge Graph Coordinator's plan harness, run against the tool, gives the true answer for
questions 1, 3, 4, 5, 6, 7 and 9, on common and rare subjects, for a wide and a narrow reader, over REST and MCP, each inside
20 s, with anchored claims in the data and the anchored arm on. Ticket 16 had neither. This table first put 11 questions in
slice 1. Checking the harness's truth SQL showed that 10, 11, 12 and 15 can't be answered through one hop on that graph, so the
brain coordinator set the bar at these 7 on 5 Nov. Jordan decides slices 2 and 3 from slice 1's report. Document mode is added
to that run in slice 3.

**Where that stands (5 Nov).** With 10,038 corrections live, 84 of 84 answers were exact on the 7 questions. One read timed out at
20 s once, on a first touch of its data, and didn't reproduce in 5 cold attempts, 2 of them replays of the original order. A cold
cache adds about 6 s to that read. A cold read during a load spike is plausible and not proved. The numbers are in #6662.

Asked "Does the one unexplained miss over 20 s fail the done bar?", Jordan answered "Note it, mark ready" on 5 Nov. So it stands as a
named limit, not a failed bar and not an explained one: a read can refuse at 20 s with no number, and the cause is unproved.

**Slice 2 is done when** the same harness gives the true answer for questions 10, 11, 12 and 15, on common and rare subjects,
for a wide and a narrow reader, over REST and MCP, each inside 20 s, with slice 1's seven questions still exact.

**Where slice 2 stood before merging (5 Nov).** One extra edge type, through the same gate and pin, under the same switch. Every bar shape
finished under 20 s for 1, 5 and 20 of 20 collections, at load 7.5 to 34. Hidden rows change no answer, flag or cursor. Hidden
second-hop edges at a node the reader can see add time: about 0.5 s per 100k at one tool, where `edges()` with
`extend_edge_type` adds about 0.34 s. That was a new timing signal, and Jordan accepted it on 16 Nov. The numbers are in #6689.
The harness on the final commit gave 48 of 48 exact for questions 10, 11, 12 and 15, and 84 of 84 for slice 1's seven, over repo, REST and MCP, plus 42 of 42 checks on far nodes seen only through an edge. The slowest call was 16 s, on question 10 common at load 24. Whole-type by whole-type second hops (`worked_on` via `for_client`) time out at 20 s and are refused with no number. A second
hop that starts from the end `src_id` or `dst_id` already pins is refused, since every subject would share that node.

### The biggest risk: nothing has timed the full gate

Ticket 16's direct SQL timings apply `claim_visible` only, with no anchored claims in the data. Three costs would come on top:
corrections, withheld subjects and endpoint gates; the anchored arm of `claim_visible`, as ticket 12 timed it; and the unpinned
start below. So **slice 1 starts by timing the slowest shapes with all of them on**, and stops and reports if they go over 20 s.
Its numbers go in its own PR.

- **Reuse the gate.** `_visible_nodes_for_corpus_cte` and `_visible_edges_for_corpus_cte` already take `all_collections=True` and
  back `count_visible_nodes_by_type` and `count_visible_edges_by_type`. A second copy of this gate is how the two drift, as those
  docstrings say.
- **Use #6568's `pin` to narrow where the edge helper starts.** It's a `SELECT` of edge ids that leaves the gate unchanged. Any new
  selection goes in `src/sharepoint_access/scope.py`, where `edges_at_nodes` builds the one-node form, because
  `scripts/syncmap_read_guards.py` blocks a new `edges` read elsewhere and fails any net growth in `graph_pg.py`.
- **A pin only helps a small selection.** Unpinned reads and the counts still start from every edge, and `edges` has no index
  leading with `type`. As measured by #6568's session and not rerun here, a pinned read fell from about 3.5 s to 0.003 s in
  collection mode and from 13.5 s to 0.035 s in document mode, while `count_visible_edges_by_type` stayed at about 5.2 s, and
  unpinned `edges` in document mode with one permission set still times out at 20 s.
- **The node rule isn't one rule.** `search` accepts a subject's own claims or those of a non-withheld incident edge, while
  `_visible_nodes_for_corpus_cte` requires evidence of its own, per the comment in `count_visible_edges_by_type`. Part 1 of the
  proof compares the aggregate with the row reads, so the tool has to use the rule of the read it's compared with.

### Answers to the questions this ticket asked

These are proposals for the build. Ticket 16 settles the first one's core, and the rest follow from it.

- **Which value gets aggregated: one value per fact per period, filtered to the period first, over the claims the caller can
  read.** Raw claims overcounted a sum by 20%. Projected values gave the latest period without saying so.
- **Where a period comes from.** A period is an attribute on the claim, such as a year, and the caller names it. It isn't the
  document date, since a document dated in one year can report another. Matching is exact, so `FY22` and `2022` stay different
  until ticket 15 says otherwise.
- **No period named, or two values for one fact and period.** That fact is left out of the number and counted as `conflicted`
  in the answer. The tool doesn't pick the latest or average them. Ticket 16 didn't test two documents disagreeing, so slice 1
  adds that case.
- **Values that aren't numbers.** Ticket 16 shows `$90,000` stays a string. Only values that parse as plain numbers count. The
  rest are left out and counted as `unparsed`, and the tool doesn't guess at currencies. That count is what could reopen ticket 15.
- **What an incomplete answer looks like.** The answer always carries the `conflicted` and `unparsed` counts next to the number.
  If the read can't finish, it refuses, and it never returns a partial total.
- **What "exact" means.** Exact over what this caller can read, and the answer says so. This matters most for negation: "clients
  not using this tool" can include one whose use sits in a document the caller can't read. The result doesn't leak that, but it
  also isn't the company's true number. The `query` and `describe` tools already tell agents the same for a scoped table (`row_scope`).

### Rows are paged, not exempt from the 20k limit

The limit exists because a 52k character search result was refused by the chat engine, leaving a turn that had found the answer
unable to use it (`src/mcp_tooling.py`). Exempting this tool would bring that back. So the number and its counts always arrive,
outside anything the limit can cut, and rows come in pages with a stable order.

At 13 to 47 rows per MCP call, 11,982 rows is 255 calls or more. So a complete list of thousands of rows isn't a job for MCP:
the tool gives the number and the first page, and points to REST or CLI for the rest. Whether a chat agent has a route to those
was for slice 1 to check. The `docker` provider's sandbox has the `agnes` CLI. The docs describe `kai-agent`, the default engine,
as reaching Agnes through MCP only, which wasn't tested, so an agent there is probably left with paging. Slice 1 measured that
through the real tool: 11,982 rows took 137 pages, 204 s and about 565,000 tokens, more than a model's context. So past three pages
the answer says so on its first page and tells the agent to report the number. A complete long list in default chat stays an open gap.

## What this should deliver

A permission-filtered aggregate read:

- Count, sum, average, median, min and max, group-by and range filters, over visible nodes and edges, through up to three
  hops, plus negation.
- It returns the result and the rows behind it, so a person or agent can check the number.
- It sits behind a rollout switch, off by default (rule 19), with an authorization policy and an audit posture (rule 7),
  and it changes REST, CLI and MCP together (rule 8).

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

Ticket 16 ran parts 1 and 2 in hand-written SQL against `claim_visible`, and both held. That shows the rule works, not that a
tool obeys it, so the tool still has to pass all three. Part 3 and small groups are untested.

The leak matrix has no `edges` probe, so the read needs its own. #6568's check is the model: 1,728 pinned reads through the real
`edges()`, comparing main's code with the branch field by field.

### Part 3's ruling (5 Nov)

Asked "Accept the hidden-row timing as a known limit and continue?", Jordan answered: "Accept, keep going". He ruled knowing the
aggregate costs more than `edges()` on the same hidden rows. Whole-type edge reads did 7 to 9% more buffer work with 1M more hidden
edges, where `edges()` stayed flat. The aggregate reads the whole set and `edges()` stops at 101 rows, and nothing has split out
how much of the difference that explains.

**So part 3 isn't passed outright.** What held: no answer, flag or cursor depended on hidden rows in 18 comparisons, and a type
that doesn't exist, one with only hidden edges and an empty visible set gave identical answers. What didn't: a reader who can
read part of a type can estimate hidden volume from timing, through the aggregate and through `edges()`. A timeout can depend on
hidden data in principle. When one fires, the caller gets a refusal with the same wording whatever caused it, never a partial total.

## Budget

- It has to fit the 20 s statement budget (`_STATEMENT_TIMEOUT_MS`) at millions of claims. The tool gets that budget, not the
  5 s one: `_AGGREGATE_STATEMENT_TIMEOUT_MS` is for reads that run on every page view, and whole-type reads with the full gate
  can pass 5 s.
- **The longer budget makes the pool the main risk.** Scans over all claims once starved the shared Postgres pool. The default
  pool is 5 connections plus 10 overflow per process (`src/db_pg.py`), so the 16 concurrent aggregates ticket 16 ran would take
  all of it. They ran on a private pool of 20, so ticket 16 doesn't show this is safe. So `graph.aggregate_max_concurrent`
  (rule 5) limits how many run at once per process, with a clear "busy" answer past it instead of a queue.
- **Slice 1 set that limit to 4, on a 5 + 10 pool with wide readers on the slowest shapes.** At load 5 to 10, 8 at once had a p95 of
  7.3 s, with no timeouts and no wait for a connection. With 16 CPU burners added, at load 60 to 76, 4 at once peaked at 16.8 s and
  name lookups stayed near 1 s. 8 at once wasn't run at that load. 4 is the most measured under 20 s there, and it leaves 11 of the
  15 connections for everything else.
- **Document mode is measured (slice 3).** It fits under `any_evidence` and breaks under `all_evidence`. See below.

## Document mode (slice 3)

Timed on 18 Nov on the ticket 12 world in document mode, at main 725d93957d's read code, synthetic data only:
- 926,470 nodes, 2.7M edges and about 3.95M claims, with 1,940 permission sets;
- 10% non-SharePoint files and 2% unverified bindings;
- 14.0% of nodes with claims under more than one set, and 9.05% with values that depend on the reader;
- 3,000 readable anchors and about 10k corrections.

Readers held all 20 collections plus 1, 5, 20 or all sets, or none (non-SharePoint files only).

- **Exact.** The aggregate gave the true answer in 217 of 220 runs, against a claim-level truth: a claim is readable when its
  collection is granted and its file is non-SharePoint or verified-bound to a held set. That covers all 11 bar questions,
  common and rare, both visibility modes and five readers. None was wrong. The other 3 timed out.
- **`any_evidence` fits.** Every shape finished under 20 s on a repeat. At load 22 to 31, while two other cards built the same
  world, three first reads for the one-set reader timed out (questions 1, 9 and 10, common). After a Postgres restart at load
  13 to 15 they took 16.6 s or less, then about 3 s warm. That's a cold first read, a named limit as in slice 1. The quiet
  re-time is in the slice's PR.
- **`all_evidence` breaks** for a reader who can open most documents: questions 9, 10 and 15 (common) time out at load 6 to
  8. The cause and what would fix it are in [ticket 13](13-anchor-only-edge-types-in-document-mode.md), update of 18 Nov.
  So the switch answers only while `graph.visibility_mode` is `any_evidence`, read on every call. Under `all_evidence` it
  refuses with its own message.
- **The proof** runs for a real non-admin in document mode in `tests/db_pg/test_leak_matrix_facts_pg.py`. Hidden rows are
  files in a set the reader doesn't hold, in the same collection. They include a mixed-ACL subject, a value only another
  set's file gives, a group of one and an unverified binding. Part 1 compares against the row reads, part 2 checks that
  answers, flags and cursors stay identical, and part 3's limits come from the same comparison. A forced timeout refuses
  with no number.

## Not in this ticket

Attributes on relationships and number typing are a separate question, held by
[ticket 15](15-relationship-attributes-and-number-typing.md). This ticket doesn't assume they exist. It should still work
on the attributes the graph already has. Slow edge reads for one node (ticket 16's finding 3) were fixed by #6568.
