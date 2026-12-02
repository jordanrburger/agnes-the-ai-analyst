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

**Namesakes against registry-first (24 Nov, TEAG-2771).** This asks how often a list links an extracted name to the wrong row
when a different entity with a similar name is on it. It ran on the adversarial Test B company
(`outfitters_wide_adversarial/protocol.lock`, unchanged), synthetic data only, no LLM, with
`python -m scripts.eval.wide_company registry-namesakes`.

- **The list.** One list per type, built from the truth tables. Each row is an opaque row id and the entity's name. Every other
  entity of the type is on the list too.
- **Extracted nodes.** Each written form of the probed entity becomes one extracted node.
- **Before.** The shipped resolver, `resolution_roots` with `match_keys` and the word-order key. Each row is a node keyed by its row
  id and by its name, as on 12 Nov. The row id is an identifying attribute, so two rows never merge.
- **After.** Registry-first, assembled from shipped calls, since main doesn't have it yet:
  - #6833's `OrganisationIndex.in_entities` first, matching at `exact_core`;
  - one row: the name attaches to that row;
  - two or more rows: the name goes to review;
  - no row: the shipped resolver, with the row nodes still in its input.
- **False merge.** Any form of entity B ends up on entity A's row. Each planted pair counts twice, once in each direction.

The intervals are 95% Wilson intervals over directed pairs. Every pair was written for this set, so n is small and the rates are
not a sample of real names. The two directions of one planted pair often fail together (a legal-form pair merges both ways), so they
are not independent and each interval is narrower than it should be.

| Case | Pairs | Before | After | How "after" got there |
|---|---|---|---|---|
| A namesake alone on the list | 72 | 27 (27–49%) | 27 (27–49%) | 9 linked by the list, 21 merged into the row by a name rule (some pairs both) |
| Both namesakes on the list | 72 | 0 (0–5%) | 3 (1.4–12%) | 3 linked by the list; 6 sent to review; 66 reached their own row |
| A list row with the same `exact_core` | 9 | 9 | 9 (70–100%) | all 9 linked by the list |
| Same core across types (supplier and store) | 3 | 3 | 3 | linked by the list, only if the store mention is typed as a supplier |

What drives each number:

- **A namesake alone on the list.** The list lookup adds no false merge here. It only moves 9 of the 27 from a name rule to the
  list. The 27 come from the name rules joining an extracted name to a row node that carries its name:
  - legal form only, 6 of 6;
  - word order, 6 of 6 for organisations and 6 of 6 for products. A list row has a name and no SKU, so the SKU clash that keeps
    two products apart among extracted nodes never fires against a row.
  - initial only, 6 of 6. These are people, and ticket 06 keeps people off lists, so take them out: 21 of 54 (27–52%).
  - reused former name, 3 of 6.
- **Both namesakes on the list.** The two-row rule works for legal forms: those names went to review. All 3 false merges are a
  renamed supplier. Its former name, "Drayford & Zippers Partners", is the current name of the other supplier's row. The list holds
  only current names, so that one row matches, and the former name links to it.
- **Same `exact_core`.** This is unsafe by construction: `exact_core` is what the list matches on, so a different company whose name
  differs only by a legal form always links.
- **Values.** Every merged pair has at least one attribute where the two entities disagree, so a merge puts wrong values on the
  row's node:
  - 27 of 27 alone on the list (country, employees, tier, team, price; certifications are left out because a person can hold several);
  - 9 of 9 same core;
  - 3 of 3 both on the list.

How the list's `core_of` compares with the name rules, on 20 generated pairs per change (whole counts, so no interval):

| Change between the two names | `core_of` collapses | List links (one-row list) | Name rules collapse |
|---|---|---|---|
| Legal form swapped (Co / Limited) | 20 | 20 | 20 |
| Group, Holding or Holdings added | 20 | 20 | 0 |
| "&" against "and" | 20 | 20 | 20 |
| Upper case and a dotted legal form ("I.N.C.") | 20 | 20 | 0 |
| One name a prefix of the other ("Stanwick", "Stanwick Yarns") | 0 | 0 | 0 |
| Two words swapped | 0 | 0 | 0 |
| Three words rotated | 0 | 0 | 20 |
| Plural | 0 | 0 | 0 |
| One letter different | 0 | 0 | 0 |
| Core under 4 characters ("Sib Company", "Sib Inc") | 20 | 0, the row is dropped from the index | 20, after falling through |

The list is looser than the name rules for "Group" or "Holdings" and for dotted forms. It is stricter for rotated words and for short
cores.

The rate that decides this is how often a real off-list name shares a core with a list row, and synthetic data can't give it.
`core_collisions(rows)` in `scripts/eval/wide_company/registry_namesakes.py` counts, for any `(row_id, name)` rows:

- cores held by two or more rows;
- names that share a core with another name;
- rows too short to index.

On the synthetic supplier list it finds 3 shared cores over 6 names: the planted legal-form pairs. It hasn't been run on a real list.

**Verdict.** Registry-first as specified is unsafe in two cases:

- a list row with the same `exact_core` as a different entity;
- an entity whose former name is another row's current name.

In both, the list links to the wrong row. For a namesake alone on the list, the list adds nothing, but a row node that carries its
name already draws 27 of 72 namesakes through the name rules. The resolver isn't changed here. CRM seeding (step 2 of TEAG-1871)
should first know the real collision rate from `core_collisions`, and should decide whether a list row can hold identifying values
or former names.

**Guards before CRM seeding (25 Nov, TEAG-2877).** The verdict above led to a build card, TEAG-2877, planned with the Knowledge
Graph Coordinator, which cleared the plan on 24 Nov. It changes no ruling above.

- **Text mentions.** A mention whose legal form differs from its row's is not linked. It goes to the organisation review's existing
  ambiguous list with the reason "legal form differs".
  - The check applies only when both names carry a legal form and the forms differ.
  - A name that differs only by group, holding or holdings counts as a differing form. Today "Acme Yarns Group" links to an
    "Acme Yarns s.r.o." row.
  - A bare "Acme Yarns" still links, and so does "Acme Yarns Inc" against a row named plain "Acme Yarns". A one-word name
    follows the shipped rule: it links when the word has a capital inside it, such as "HubSpot", or when a capitalised legal
    form follows it, so "Acme Ltd" and "Acme Group" link today.
- **Merge proposals for extracted organisations** get one of three marks:
  - "conflict": a row value disagrees with the node's;
  - "unchecked": the row has no values to compare;
  - "legal form differs".

  A proposal whose row agrees on every value it holds and on the legal form gets no mark and stays one-click. "conflict" and
  "legal form differs" lose the one-click apply. "unchecked" keeps it, as every proposal has it today.
- **One optional setting** names extra columns of the list: `graph.organisation_list_columns`, with `aliases`, `country`, `domain`
  and `registration_id`. Unset behaves exactly as today. Aliases become extra names of their row, so a reused former name matches
  two rows and goes to review.
- **Products stay off lists.**
- **A rollout switch of its own,** off by default. No migration is expected.

Not in it: automatic attach for extracted nodes (that needs a new ruling), feeding the list into extraction prompts (an LLM change,
paid to measure), and switching on `graph_record_organisations` anywhere.

**Ruling (Jordan, 25 Nov): the optional setting is accepted.** It is one key, not four, after his 12 Nov objection to another
setting, and an instance that leaves it unset behaves as before.

**The real collision rate comes first.** Before `graph_record_organisations` goes on for internal, the Knowledge Graph Coordinator
runs a free, read-only count on an instance with a list configured:

- rows sharing a core (`core_collisions`);
- proposed merges that differ from their row by legal form or group/holdings;
- text links whose name differs from the row's, with a hand-checked sample.

Jordan rules on the switch once he has that number. As of 25 Nov no instance with a list and a review the coordinator can read had
been found; internal gave it no admin read on 21 Nov.
