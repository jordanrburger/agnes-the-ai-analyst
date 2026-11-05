# 18 — How should the Map read the graph as it grows?

Type: grilling
Status: open
Blocked by: —

**For Jordan, Zena and Michal when they talk next. Don't pick this up from the frontier unasked.** It comes from Jordan's call
with Zena on 5 Nov.

## Question

Instances may reach millions of nodes, and today's Map already feels heavy and shows small unconnected clusters. Four things
need deciding:

1. What does the Map open on, and how does it grow?
2. When someone types "projects with this tool", what read filters the Map without opening a chat?
3. What does Ask Agnes hand the agent from the part of the graph in view?
4. How does the Map stay honest about how the graph got filled?

## What main does today

Read on main at 3ba48f05c4, and on #6411's branch for Brain's Map. Nothing was run, so nothing here is timed.

**The Map doesn't load the graph. It loads a random sample.** `overview` in `web/src/features/library/knowledge.ts` reads the type
map, then the first 100 edges of each of the 8 most common edge types through `POST /api/graph/edges`. That's at most 800 edges
however large the graph is. `_edge_rows` orders them by `e.id`, and an edge id is random hex (`create_edge`), so those 100 are a
random draw.

Three things follow:

- **Part of the "little molecules" may come from the sampling.** A random 100 edges out of thousands rarely touch each other, so
  even a well-connected graph would draw as small pieces. Real one-hop data and duplicates may also be part of it. This hasn't been
  measured, so it comes first (below).
- **Browser memory isn't explained by graph size.** At most 800 edges load whatever the instance holds. The cost may be in
  rendering (`react-force-graph-2d`, `-3d`, `three`), and nobody has profiled it.
- **Opening the Map takes the slow path.** The type map plus up to 8 parallel unpinned edge reads run for each viewer, against a default
  pool of 15 connections per process. Those reads start from every edge. #6568's session measured `count_visible_edges_by_type` at
  about 5.2 s for a wide reader, and unpinned `edges` in document mode timing out at 20 s. `overview` catches a failed read, so a
  type can go missing from the Map with no message (`noting`).

| The rest of the Map | Today |
|---|---|
| Clicking a node | Reads one hop (`neighbors`, fanout 100, limit 120) for the side panel. It doesn't add those nodes to the Map. |
| The search box | `search`, 12 results, on names only. |
| Ask Agnes | `askInChat` sends the typed words as a prompt. No part of the graph goes with it. |
| Brain's Map (#6411) | Draws the same `overview` nodes under a documents layer, and links a topic to a node with the same name as "found in documents". |

## Recommendation for Jordan (not a decision)

1. **Open on something chosen, never on a sample.** Show type counts from the type map, which are already computed, plus a seed:
   whatever was searched or filtered, the topic someone came from, or the most connected nodes if those can be precomputed. Grow
   by clicking, adding one node's edges to the Map. Since #6568 a read of one node's edges took about 0.003 s on the synthetic graph.
   Remove the 8 unpinned reads on open. What a first-time viewer sees is a design question for Zena.
2. **Filter with ticket 14's read, not a new one.** Slice 1's request already says "this type, through this edge, to this node":
   `edge_type`, `src_type`, `dst_id`, plus range filters and paged rows, under one visibility gate and a limit on how many run at
   once. "Projects with this tool" is one hop. A third read would be a third copy of that gate. The Map needs nodes and edges to
   draw, capped, so add a result shape, not a read. It keeps that read's count, which gives an exact "showing N of M" over what the
   caller can read. The type map's totals can't supply M for a filter, and the Map doesn't need sums or averages. This has to wait
   until slice 1 merges.
3. **Start with a structured filter, not free text.** Type, relationship and node, each offered from what the caller can see, with no
   LLM call. Free text needs a model to turn words into that request, which adds a cost per keystroke or query. If Jordan wants free
   text, it comes second, and it should go through the same request so it can't reach anything more.
4. **Ask Agnes passes a reference, not data.** Hand the agent the filter and the node ids in view, and let it read through its own
   tools under its own scope. An agent's rights can be narrower than the person's, so what the page shows mustn't be copied into its
   context. It also keeps the prompt small: listing 11,982 rows over MCP took about 334,000 tokens.
5. **Show how the graph got filled.** Label nodes by what they came from (record, document, author), using the citation labels
   tickets 01 and 02 already define, and fix "found in documents" for nodes that didn't come from documents. The record route gives
   the first real test on internal after the next weekly cut.

## Measure first, at no LLM cost

- **Is it the sampling?** On a synthetic graph, compare the number of connected pieces in `overview`'s 800 random edges with the same
  nodes' real connections. The Knowledge Graph Coordinator holds that graph. If a well-connected graph draws as small pieces, then
  sampling is a large part of the problem, and it's a cheap one to fix.
- **What does opening the Map cost?** Time `overview` as a wide reader on that graph, and how many connections it holds.
- **Where does browser memory go?** Profile the Map in a real browser on a large instance, in 2D and in 3D. A customer instance needs its
  operator or Jordan to do this.

## What this doesn't settle

- Whether a topic belongs on the Map as a node, which depends on [ticket 19](19-topics-and-metrics.md).
- Publishing an entry with author, links and topics for every item. Tickets 01, 02 and 11 cover the links.
- Tens of millions of nodes. Nothing has been timed above about 926k nodes.
