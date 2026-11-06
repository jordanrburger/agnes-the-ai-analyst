# 03 — What is in the core ontology, and how do company ontologies extend it?

Type: grilling
Status: resolved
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

## Ruling (Jordan, 4 Nov)

**Organisation is a core type.** After the ticket 07 ruling, questions about customers have to work with no
configuration, so the core cannot leave organisations to each company. Customer, vendor and partner are not
types. They are relationships a company adds, so one organisation can be both a customer and a vendor. Project
stays a company type.

Accepted with it as defaults:

1. **Core types:** table, metric, artifact, skill, agent, document, person, team, organisation.
2. **Core relationships, all from records with no LLM:** artifact *uses* table; metric *computed from* table;
   skill, memory or document *mentions* any entity; artifact *about* an entity; object *owned by* person.
3. **People and teams** are named only through an object the caller can already read. They get no anchors and
   no membership edges, so the graph is no way to list people or see who is in a team.
4. **Company types** may refer to core types but not redefine them. A per-collection ontology (TEAG-621) is a
   filter on which company types apply, not a separate graph, so entities still resolve across collections.
5. **Stays out:** personal memory and chats, sensitive categories, and table rows apart from names in an
   admin-named entity list on a table with no access policy (ticket 06).
6. **The internal instance goes first.** Instances in SharePoint document mode wait on ticket 13 (ticket 10).
