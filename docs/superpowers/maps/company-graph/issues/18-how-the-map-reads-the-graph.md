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

Read on main at 3ba48f05c4, and on #6411's branch for Brain's Map. The numbers come from the measure below.

**The Map doesn't load the graph. It loads a random sample.** `overview` in `web/src/features/library/knowledge.ts` reads the type
map, then the first 100 edges of each of the 8 most common edge types through `POST /api/graph/edges`. That's at most 800 edges
however large the graph is. `_edge_rows` orders them by `e.id`, and an edge id is random hex (`create_edge`), so those 100 are a
random draw.

Three things follow:

- **The sampling can make "little molecules" by itself.** On a fully connected synthetic graph, the draw shows 645 pieces, the largest
  with 13 nodes. How much of a real instance's clusters this explains hasn't been compared, and one-hop data and duplicates may be
  part of it too.
- **Browser memory isn't explained by graph size.** At most 800 edges load whatever the instance holds. The cost may be in
  rendering (`react-force-graph-2d`, `-3d`, `three`), and nobody has profiled it.
- **The type map is the slow part of opening it.** Each viewer's open computes both type counts, taking 17 to 31 s in total, while the
  8 edge reads took about 2 s (load 15 to 17). Each count has a 20 s limit (`graph.library_read_timeout_s`). If the type map fails, the
  Map fails, because `overview` only catches failed edge reads and searches. A failed edge read drops that type with no message (`noting`).
- **The edge reads take over half the pool.** They hold 8 connections at once, against a default of 15 per process. By arithmetic, two
  people opening the Map together would need 16.

| The rest of the Map | Today |
|---|---|
| Clicking a node | Reads one hop (`neighbors`, fanout 100, limit 120) for the side panel. It doesn't add those nodes to the Map. |
| The search box | `search`, 12 results, on names only. |
| Ask Agnes | `askInChat` sends the typed words as a prompt. No part of the graph goes with it. |
| Brain's Map (#6411) | Draws the same `overview` nodes under a documents layer, and links a topic to a node with the same name as "found in documents". |

## Recommendation for Jordan (not a decision)

1. **Open on something chosen, never on a sample.** Start from a seed: whatever was searched or filtered, the topic someone came
   from, or the most connected nodes if those can be precomputed. Grow by clicking, adding one node's edges to the Map. In the measure
   below, the same 800 edges grown from one busy node stay in one piece, and since #6568 a read of one node's edges took about 0.003 s
   on the synthetic graph. Remove the 8 unpinned reads on open. **Don't block the Map on the type map.** Load the counts after it's up, or
   make them cheap, and a failed count shouldn't fail the Map. What a first-time viewer sees is a design question for Zena.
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

## The measure (5 Nov)

The Knowledge Graph Coordinator ran this on its clean synthetic graph, at repository level, with a wide reader listed on all 20
collections and no LLM. It wasn't rerun here.

| View | Nodes | Edges | Pieces | Largest piece |
|---|---|---|---|---|
| What `overview` draws | 1,445 | 800 | **645** | **13** (0.9%) |
| The same nodes, with all their real edges to each other | 1,445 | 1,944 | 7 | 1,433 (99.2%) |
| The whole graph | 900,970 | 2,434,875 | 1 | all |
| The same 800 edges, grown from the busiest node, 20 per node | 748 | 800 | 1 | all |

| Reads when opening, three runs at load 15 to 17 | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| Type map | 31.5 s | 26.7 s | 17.0 s |
| 8 edge reads in parallel | 1.6 s | 1.7 s | 2.1 s |
| 4 type-only searches in parallel, limit 25 | 12.3 s | 11.8 s | 8.9 s |

`overview` only runs those searches when no edges came back, so a normal open is the first two rows.

**Limits:**
- The synthetic graph is more connected than a real one, because its hubs tie everything together, so "1 piece" flatters it.
- It's one fixed draw, since edge ids don't change. The last connectivity row was a shape check in memory, not timed as reads.
- It doesn't cover HTTP, anchors, corrections, document mode or the browser.

**Still to measure, and a customer instance needs its operator or Jordan for both:**
- **How much sampling explains on a real instance:** compare the Map's drawn pieces with the same nodes' real connections there.
- **Where browser memory goes:** profile the Map in a real browser on a large instance, in 2D and in 3D.

## What this doesn't settle

- Whether a topic belongs on the Map as a node, which depends on [ticket 19](19-topics-and-metrics.md).
- Publishing an entry with author, links and topics for every item. Tickets 01, 02 and 11 cover the links.
- Tens of millions of nodes. Nothing has been timed above about 926k nodes.
