# 03 — What is in the core ontology, and how do company ontologies extend it?

Type: grilling
Status: open
Blocked by: —

## Question

What entity and relationship types does the product ship, and how does a company add its
own, including TEAG-621 (per-collection ontology)? `render_ontology` already takes several
models (spec §11).

## Recommendation for Jordan (not a decision)

Ship a small core with only product concepts: table, metric, artifact, skill, agent,
person, team, document. No customer vocabulary. A company's types live in its own semantic
model and may refer to core types but not redefine them. Treat per-collection ontology as a
filter on which company types apply, not a separate graph, so entities still resolve across
collections.

Person and team can be core types, but [ticket 11](11-source-readers-for-remaining-kinds.md) found no rule
that lets a non-admin list people or see who is in a group. So recommend neither gets an anchor or membership
edges: a person or team is named only through an object the caller can already read.
