# 05 — How do entities resolve across sources, using an entity list?

Type: research
Status: resolved
Blocked by: 01, 03

## Question

Rows of a table an admin names as an entity list could give extraction canonical entities to
resolve to, a general version of the hand-made list one customer uses in its prompt. How does
a record, a declared claim and an extracted claim end up on the same node?

Moved here from the Knowledge Graph Coordinator's plan on 3 Nov. Ask that session for its
evidence on split entities and the merge tool, and build on its reviewed merge rather than
duplicating it. Do not copy its customer names or figures here.

Check how the list's rows are themselves evidenced and permissioned (ticket 06), and whether
an entity's name shown to a caller can come from a list they cannot read.

## Answer

### What was read

On `origin/main` at `2dd0c9305c`: `src/facts/resolution.py` (tiers and legal-form tokens) and
`GraphPgRepository.merge_nodes` and `split_node` in `src/repositories/graph_pg.py`. Also the body of draft PR
#6288, the reviewed merge. Nothing was run.

### How resolution works today

A node's identity is `<type>:<slug>`, and two mentions with the same slug become one node with no check.
`resolution.py` only measures fragmentation. Its strongest tier, `exact_core`, drops legal forms such as `ltd`,
`inc` and `group`, so "Acme Ltd" and "Acme Inc" share a core name. On main, `merge_nodes` drops every edge of the
merged node through the cascade, and nothing calls it. PR #6288 fixes that and adds a reviewed merge, a durable
undo (newest first) and separation, as admin REST and CLI, with no MCP tool, behind `graph_merge_tools`. It is a
draft waiting for a migration slot.

### What a wrong merge costs

Take a UK customer, Acme Ltd, and a US vendor, Acme Inc, merged into one organisation:

- **Wrong facts that look right.** A question about the customer returns the vendor's invoices. Where the two
  disagree on a value, the latest document date wins.
- **Wrong counts.** Totals and rankings include the other company.
- **No widening.** Visibility is decided per claim and per alias, so a merge changes nothing about who sees what.
  PR #6288 tests this in both collection and document mode.

A missed merge leaves the same customer under two nodes, so an answer is incomplete but not wrong. Resolution
should prefer leaving a mention unlinked to guessing.

## Ruling (Jordan, 4 Nov)

**Organisations merge automatically only through an entity list an admin names.**

- Each list row is one organisation node, keyed by the row's id, so two organisations with the same name and two
  ids stay apart.
- A mention links to a row only when exactly one row matches at `exact_core`. When two rows match, it links to
  neither and goes on a review list.
- Names with no row do not become organisation nodes on the record route. Admins see them as names seen but not
  on the list.
- Undo for a list-made link is correcting the row, after which claims re-derive on the next sync.

This costs one setup step per instance: organisations need a list. The rest of the core works with no
configuration.

Accepted with it as defaults:

1. Only nodes of the same type merge, as `merge_nodes` already enforces.
2. A caller sees a name only from a source they can read. A name only the list holds stays hidden from someone who
   cannot read that table (ticket 01, condition 3).
3. Merging existing duplicates uses PR #6288's reviewed merge, built on rather than duplicated, and never an agent
   tool. This ticket's build depends on #6288 landing.
4. No LLM in resolution. Telling namesakes apart from context waits with extraction, which is held.
5. The list follows ticket 06: admin-named, on a table with no access policy, and only names and ids enter.

**Follow-up (5 Nov).** A reviewed merge outside the list doesn't always survive re-extraction, so
[ticket 17](17-reviewed-decisions-survive-re-extraction.md) asks how to keep those decisions by name.

**How the ruling applies to extracted nodes (7 Nov, TEAG-1538).** An organisation node extracted from documents is never merged into
its list row automatically, because correcting the row could not undo that merge. When exactly one row matches it at `exact_core`,
the list proposes a reviewed merge through #6288, and an admin applies it. Extracted names with no row are the names seen but not
on the list. Automatic merging would need a new ruling from Jordan.

**Rulings (Jordan, 9 Nov).**
- **The entity list is curated:** customers, open opportunities and churned accounts, minus vendors, measured read-only first. On
  internal, of 32 right links over skills and memory, 28 named a tool, vendor or competitor the CRM also holds as an account, so the
  whole account table would give a graph of mostly vendors. The setting names a table, not a query, so a filtered table has to exist.
  Customers that are also vendors drop off it, and that cost is part of the measurement.
- **List row ids can outlive removal after a reviewed merge,** as a named limit until a customer list. They stay in `node_aliases`,
  `corrections.natural_keys` and the merge log, are never returned to readers once #6945 lands, and no command erases them. This
  needs revisiting before any customer's list goes in.

**Objection to the curated list (Jordan, 12 Nov).** He didn't want another setting or a hand-built list, so the whole CRM table with a
common-word gate was measured instead. It matches the curated list's precision with lower recall, and keeps vendor links (ticket 02).
This isn't a new ruling. The curated definition above stands until Jordan rules on the gate, and the gate's word list needs a legal check.

**Ruling (Jordan, 13 Nov): the gate replaces the curated list.** The entity list is the whole CRM account table, named by the existing
`graph.organisation_list_table`, with the common-word gate on one-word names (ticket 02). The curated definition in the 9 Nov ruling no
longer applies: no filtered table is needed, and customers that are also vendors stay on. The rest of the 4 Nov ruling holds, so a
name two rows match still links to neither and goes to review. The 9 Nov limit on list row ids still stands.

**Registry-first on Test B (12 Nov, TEAG-1871).** A list of suppliers and stores, keyed by row id, was tested against #7212 at
`eda0b1eecb`, on synthetic data with no LLM. With #7212's identifying attributes and any_evidence, 1 supplier split is left, and the list
removes it only when the row's node is also keyed by its name. Without that, opaque row ids add 38 store splits. Under all_evidence, the
list closes supplier splits only by merging across collections, which lowers what each persona can see. With reconcile alone, every
supplier split is a former name, which an ontology alias closes and a current-name list doesn't. No run merged wrongly, but the test
never put a namesake alone on the list, so it says nothing about safety.
