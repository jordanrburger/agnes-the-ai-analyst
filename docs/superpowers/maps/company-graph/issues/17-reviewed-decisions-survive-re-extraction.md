# 17 — How do reviewed graph decisions survive re-extraction?

Type: research
Status: open
Blocked by: —

Design this with [ticket 05](05-entity-resolution-across-sources.md). Its entity list already solves the first half for
listed organisations, because a row id doesn't change when a model does. This ticket covers everything else. The Knowledge
Graph Coordinator holds the test results behind #6288, so ask it for evidence.

## Question

A person decides that two names are one entity, or that one name covers two different entities. Where should that decision
live so that it survives re-extraction? The direction is a decision kept by name, outside the nodes, and applied on ingest.

## Why this matters

A merge is remembered only as alias rows on a live node. #6288 tested what happens by running `ingest_batch` in replace mode
on real Postgres with different payloads, simulating a model change. It didn't run a real extraction or a real model. These are
scenario outcomes from one test per case, not counts at scale, read from that PR and the Knowledge Graph Coordinator's relay of
it at 5c0ac010d9. They weren't rerun here.

| After re-extraction | What happens |
|---|---|
| Same names, new quotes | The merge holds. Both spellings land on the canonical node, and an edge keeps its id and takes the new claim. |
| A new spelling | It becomes a new node. The old merge holds, and a fresh plan proposes the new node for review. |
| The entity is left out of every re-extracted document | **The merge is lost.** The orphan sweep deletes the node and its aliases, and a later extraction naming both spellings creates two nodes. |
| Undo, canonical node still there | Names move back and old claims count as gone. New claims naming the merged spelling stay on the canonical node. |
| Undo, canonical node gone | Refused with `409 node_not_found`. |
| Separation, when the model reuses the old fused name | **The split is lost.** Claims return to the original, the new node is swept, and the moved alias goes with it. |

**Repeated review is a cost that isn't in anyone's numbers.** Each model or prompt change can send people back through
reviews they've already done, and cheaper extraction makes those changes more likely.

#6288's place in the build order doesn't change. Only running merges on `<instance>` waits, until after its last planned
re-extraction, which is #6288's own rule.

## What main does today

Read on main at 980bfc586a. Nothing was run.

**`corrections` is the closest thing, and it might be a start.** Each row snapshots a subject's names in `natural_keys`: a
node's aliases, or an edge's `[src_key, type, dst_key]`. The row outlives the subject, and when ingest mints a new node or edge,
`_reattach_correction` repoints an orphaned correction whose snapshot matches. The spec's reason is that a legal hold mustn't
vanish because a document was briefly missing. Nobody has tested this across a re-extraction.

It doesn't fit as it stands:

- **It holds a verdict on one subject, not a relation.** `wrong`, `restricted` and `revealed` say what to do with a subject.
  "One entity" and "two entities" are about a pair of names.
- **It doesn't change where a name resolves.** It repoints a verdict after a node is minted, and only if the old subject is gone,
  so a surviving duplicate never triggers it. A merge decision has to apply before a duplicate is minted, in `_resolve_alias`,
  whether or not either node is still live.
- **It has no negative rule.** "These two are different" has to stop a merge at resolution, and nothing there does that.
- **It only matches exact names.** A new spelling still gets past it.

**Starting view, not a decision:** keep decisions in a record of their own and reuse the idea: the name snapshot, the GIN index and
the ingest hook. The Knowledge Graph Coordinator reached the same view from reading the code. Nothing has been run. The two have
to agree, because #6288 refuses a merge when the nodes' correction verdicts differ.

## What to settle

1. **Where decisions live,** in `corrections` or a table of their own.
2. **What "two entities" does on ingest.** This is the hard part. If a model reuses one name for both, a decision by name can't
   tell which mention is which, and ticket 05 keeps LLMs out of resolution. The likely answer matches ticket 05's rule: link to
   neither and put it on the review list. Say what happens to the claims in the meantime.
3. **New spellings.** Whether a decision reaches `exact_core` matches, or stays exact and asks for review. Ticket 05 prefers an
   unlinked mention to a wrong one, because a wrong merge gives wrong answers and a missed one gives incomplete answers.
4. **Which wins.** One rule for when a decision and an entity-list row disagree.
5. **Names that outlive their source.** A decision keeps a name after its document is gone, while #6288 deliberately removes
   retained quotes with their document. `natural_keys` is returned only on the admin surface today. Say what a purge does to a
   decision (ticket 09), and show a name never reaches a caller who can't read a source (ticket 01, condition 3).
6. **Undo and contradictions.** How this meets #6288's merge log and its newest-first undo, and what happens when a new
   decision contradicts an old one.
7. **The proof, with no paid run.** Repeat #6288's simulated model change: the two lost decisions in the table above should survive,
   and undo should still work once the canonical node has gone. Count how many reviews this saves on a realistic set of names, so
   the cost has a number.
