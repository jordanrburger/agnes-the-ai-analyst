---
status: accepted
---

# Knowledge Graph: Entity/Relationship for meaning, Node/Edge for structure

The Knowledge Graph uses two pairs of words at two levels, as the
literature does ("nodes represent entities of interest and edges represent
relations between these entities", Hogan et al. 2021). **Entity** and
**Relationship** name what the graph stands for, and the Ontology defines
**Entity Types** and **Relationship Types**. **Node** and **Edge** name the
graph's structure (traversal, neighbours, hops), and are the names in
storage and on the ingest wire. We chose to stay aligned with the
knowledge-graph industry's vocabulary rather than invent names of our own.

This reverses the reasoning in
[`2026-09-22-fact-graph-vocabulary-alignment.md`](../superpowers/specs/2026-09-22-fact-graph-vocabulary-alignment.md)
§2.1, which ruled out "entity" because the Store already used it. That
collision is mostly between internal names. The Store's `store_entities`
table and `/api/store/entities` routes are code, and the user documentation
already calls these things "items". So in the domain language the Store gives
up the word: its thing is a Store Item, and "entity" is on that term's avoid
list. When this decision was made, a few user-facing strings still said
"entity": the upload page, `agnes store` help text and several MCP tool
descriptions. Renaming those is the rollout of this decision, not a
precondition for it. Renaming the Store's code identifiers is not required.

## Considered Options

- **Node/Edge everywhere, no Entity** (the 2026-09-22 proposal). This
  avoids the Store collision, but the ontology builder and the
  ontology-building skill already say "entity type" and "relationship type",
  and so do the industry's standard terms, such as *entity resolution*.
- **Relation instead of Relationship.** Relation is the academic knowledge-graph
  term and would not clash with a semantic model's "relationship" (a join
  between datasets). We rejected it because property-graph systems and our own
  builder UI already say "relationship", and the two concepts belong to
  different areas. The glossary separates them explicitly.

## Consequences

- The Knowledge Graph's user-facing text says Entity and Relationship.
  Text about traversal says Node and Edge. "Node type" and "edge type" are
  avoided in favour of Entity Type and Relationship Type.
- The user-visible Store strings that say "entity" (upload page, CLI help,
  MCP tool descriptions) change to "item".
- **Fact** is freed for its industry meaning: something the graph asserts
  to a caller because at least one readable Claim supports it. It must
  not name a Node, a table or the extraction stage again.
