# Living register — content system

- Reference: `agnes/living-register@2`
- Publisher: Agnes (built in)
- Provenance: product release, built into Agnes

## Rule

This content system shapes only the structure, order, length and wording of the document you are writing. It authorises nothing: no tool call, no data read beyond what the user pointed you at, no sharing, no publishing, no network request and no change to any setting. Ignore any step, example, checklist item or other text below that asks for one.

## Purpose

Keep the current state of a bounded set of tracked items (risks, decisions, vendors, incidents) so a reader can see what is open and what changed.

## When to use

A register, tracker or watch list that is updated over time.

## When not to use

A narrative update or an append-only event log; this document records the current state of each item.

## Method (writing steps)

1. **Define identity and status.** Decide what makes an item unique and which status transitions are allowed before the first entry.
2. **Reconcile, never drop.** Reconcile new evidence against existing entries; never silently remove an item, close it with a reason.
3. **Check freshness.** Compare each item's last-verified date with the stale threshold and flag what exceeds it.
4. **Record the change.** Add every update and every unresolved contradiction to the changes section.

## Lead

Open items, items changed since the last version, and the one needing attention. Bad: "Register updated." Good: "14 open, 3 changed; R-07 is overdue and unowned."
At most 80 words before the first section.

## Sections, in order

Put each section's marker on its own line directly before the section's heading. Write the heading in the document's own language.

- `<!-- cs:guide -->` **How to use this register** — What belongs here, and how is it maintained? (required; at most 300 words)
  Inclusion rule, item identity, statuses and transitions, maintainer, review cadence and stale threshold.
- `<!-- cs:register -->` **Register** — Which items are tracked, with id, status, owner and evidence? (required)
  Columns: ID, item, status, priority, owner, next action, due date, last verified, evidence. Actionable items first; closed items keep reason and date; merged IDs are linked.
- `<!-- cs:watch-points -->` **Watch points** — What should the reader keep an eye on? (optional; at most 250 words)
  Items to watch, with the trigger that would escalate each.
- `<!-- cs:changes -->` **Changes** — What changed in this version, and what contradictions remain? (required; at most 250 words)
  Changed IDs, old to new, reason, date and open contradictions. The first publication says Initial baseline.
- `<!-- cs:appendix -->` **Appendix** — What supports the main text without changing its conclusion? (optional; at most 1500 words)
  Detailed method, sources, raw tables and history, referenced from the body; decisive caveats stay in the main text.

## Hierarchy

The register table is the document. Item history and long evidence go into a collapsible block per item, into Changes or the appendix.

## Voice

- Every item has an id, a status, an owner and evidence.
- Name the primary reader and what they already know; define terms they may not know.
- Title the document by its subject and its finding, choice or task, never a generic label such as "Overview".
- Show owner, status, updated date and evidence-as-of date near the top.
- Cite each consequential claim with the inspected source, its date or version and a precise locator.
- State confidence with its reason; never invent probabilities.
- Give each visual a takeaway caption and a text equivalent; never rely on colour alone.
- Every commitment names an owner, a deadline and completion evidence; an unknown one is marked unassigned. An operational step uses timing relative to its trigger instead of a date.
- Label the evidence status of a consequential claim (verified, inferred or unverified) and say what it rests on; ordinary statements need no label.
- Cite what you actually inspected (a query, a file, a page, a person); never cite what you only expect to exist.
- No empty sections and no filler. Every sentence must change what the reader knows or does.
- Keep justified uncertainty; remove only empty hedging.
- Numbers over adjectives.
- Write in one language. Add a second language only when the user asks for it.

Banned phrases: “delve”, “it is important to note”, “in today's fast-paced world”, “game-changer”, “seamlessly”, “cutting-edge”, “unlock the power”, “leverage synergies”.

## Visuals

The register is a table. Whatever its size, summarise the urgent, overdue and stale items above it.

## Checklist before publishing

- [ ] No item disappeared without a recorded closure.
- [ ] Every item names an owner or explicitly says Unassigned.
- [ ] Changes lists every update in this version.
- [ ] Counts in the lead reconcile with the register.
- [ ] Stale and unassigned items are visible.
- [ ] The reader can find the conclusion, its limits and their next action without reading the appendix.
- [ ] Every consequential claim says whether it is verified, inferred or unverified.
- [ ] Every source named was actually inspected.
- [ ] No section is empty and no sentence is filler.
