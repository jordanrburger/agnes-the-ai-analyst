# 15 — Should the ontology declare attributes on relationships, and number types?

Type: grilling
Status: open
Blocked by: 14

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

`prompt_fingerprint` hashes the prompt, including `render_ontology`'s output, so changing what that function prints marks
every document stale until ticket 04's recommended fix ships. Ruling 3 of ticket 08 says an ontology edit stops
re-extracting everything, and #6500 still lists that work as not done. So this ticket waits for that fix, or it pays for a
full re-read.

It also touches ticket 03 (the core ontology) and ticket 04 (how a new attribute reaches documents already read). Claims
already extracted won't gain relationship attributes without a new pass, and ticket 08 makes any such pass an admin's
choice with the cost shown.

## How to decide

Wait for ticket 14's results. If the questions that fail do so only because the tool is missing, this can stay small or be
closed. If they fail because the numbers were never extracted, or were extracted as text, this ticket decides how they get
in.
