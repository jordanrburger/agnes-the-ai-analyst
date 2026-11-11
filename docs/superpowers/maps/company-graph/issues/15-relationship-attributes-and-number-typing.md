# 15 — Should the ontology declare attributes on relationships, and number types?

Type: grilling
Status: open
Blocked by: —

**Don't pick this up from the frontier.** No ticket blocks it now, so the frontier query lists it, but it waits on three things
outside this map. See the ruling below. Ticket 04's fix has shipped, and ticket 14 no longer holds up the trial.

## Ruling (Jordan, 5 Nov)

- **Yes to capturing yearly cost and year on `<instance>`'s 50-document trial,** after its upgrade. This is case 3 below, on a
  small run rather than the whole corpus.
- **`<instance>`'s full re-extraction waits for the cheaper-model work,** with no Haiku 5.5 fallback and no date.
- **The upgrade waits for the next weekly cut,** probably 2026.46.0 on Mon 9 Nov, unconfirmed.

So this ticket waits on, in order:

1. **The cut reaching `<instance>`.**
2. **The trial,** which the Knowledge Graph Coordinator runs and reports here as counts only:
   - how many of the 50 documents gave a yearly cost or year on a tool relationship
   - how many of those values are numbers rather than text like `$90,000`
   - conflicts on one relationship
   - tokens per document and retries
3. **The re-extraction that fills the values, and ticket 14's slice 1,** whose `unparsed` and `conflicted` counts decide between case 1
   and case 2 for those attributes. Slices 2 and 3 of ticket 14 don't need to finish first.

**The trial only shows the fields can be captured.** Fifty documents show the mechanism works, not how often costs appear, and the
sample leaves out data rooms, where most financials sit. No agent can total those values until step 3. What the trial can settle is
whether the note goes into the edit before `<instance>`'s re-extraction, and whether it's enough without coercion.

## Question

An exact total needs numbers the graph can trust, and some numbers belong to a relationship, such as a cost and a year on
"this client uses that tool". Should the ontology declare attributes on relationships and tell the model an attribute's
type? And what does that cost?

## What main does today

Read on main at 5806ffb0e0. Nothing was run.

- **Storage already has a place.** A claim can sit on an edge and carry `attrs`, and `graph_edges` returns `attrs` on each
  edge (`add_claim`, `graph_edges`).
- **The model is never told.** `render_ontology` (`connectors/sharepoint/facts_ontology.py`) lists attribute names under
  entity types only. A relationship line carries its name, its endpoints and any `ai_context`. No type information appears
  anywhere in that text, so `datatype` doesn't reach the model.

## Why this isn't free

`prompt_fingerprint` hashes the prompt, including `render_ontology`'s output, so changing what that function prints changes
the fingerprint. Since https://github.com/keboola/agnes-the-ai-analyst/pull/6508 that marks nothing stale: `is_up_to_date`
only compares the model and fingerprint in a run an admin starts. Nothing re-reads until then. A re-read covers every
document, not just those the change affects, and a trial covers only the documents it names.

It also touches ticket 03 (the core ontology) and ticket 04 (how a new attribute reaches documents already read). Claims
already extracted won't gain relationship attributes without a new pass, and ticket 08 makes any such pass an admin's
choice with the cost shown.

## Recommendation for Jordan (not a decision)

1. **If the questions fail only because the tool is missing,** close this ticket and change nothing in the ontology.
2. **If they fail because the numbers were never extracted, or were extracted as text,** declare types and relationship
   attributes only for what those questions need, and fill them through an admin-approved run with the cost shown
   (ticket 08).
3. **If an instance is already due a paid re-extraction before then,** that run is the one case worth deciding early,
   because adding these later probably means a second paid pass. Decide it as a go or no-go on that run, with its cost.

### What ticket 16 changes (4 Nov)

**Case 1 is the likely answer on clean data, but this ticket stays open, because real data could still make it case 2.**

- **For case 1:** on the synthetic graph, the only thing missing was the tool. A scripted extractor also stored relationship
  attributes with no product change: a note in the relationship's `ai_context` reaches the prompt, and edge claims keep `attrs`.
- **For case 2:** that extractor was scripted, so nothing shows a real model fills these in. Types aren't coerced either, so
  `$90,000` and `FY22` stayed strings, and ticket 14 would count them as `unparsed`.
- **That route isn't free.** An `ai_context` note starts no spend by itself, but claims already extracted gain nothing until
  an admin starts a re-read, and that covers every document. On an instance already due a re-extraction, the note goes in with
  the edit before that run, so it adds no extra read.

**What decides it:** the share of values ticket 14 reports as `unparsed` or `conflicted` on a real instance. If it's small, close
this as case 1. If it's large, go to case 2 for those attributes.
