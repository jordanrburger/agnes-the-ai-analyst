# 10 — What is the rollout order, and how does a customer get this without configuring everything?

Type: grilling
Status: resolved
Blocked by: 03, 06, 07, 08

## Question

Which route ships first, on which instance, behind which rollout switch (rule 19), and what does
a customer get with no configuration?

## Recommendation for Jordan (not a decision)

Start with the record route on the internal instance, which runs in collection mode, one rollout switch
per route, default off. Document-mode instances wait for ticket 13.
Then declared claims. Then a customer. The core ontology works with no configuration; company
types and entity lists are optional additions. Do not widen until ticket 07's questions pass and
Test B has reported.

## Update (Jordan, 5 Nov)

- **The record route goes on for the internal instance after the next weekly cut,** probably 2026.46.0 on Mon 9 Nov, unconfirmed.
  It can't turn on anywhere until a cut carries it. The checks below still don't hold up internal.
- **`<instance>`'s fixes wait for that cut too.**
- **Cost comes first.** `<instance>`'s re-extraction waits for the cheaper-model work, with no Haiku 5.5 fallback and no date.
- **#6288 keeps its place in the build order.** Running merges on `<instance>` waits until after its last planned re-extraction.
  [Ticket 17](17-reviewed-decisions-survive-re-extraction.md) asks how reviewed decisions could survive one.

## Update (6 Nov)

Ticket 13 is done, so step 5 of the order below waits only on #6704, which is still open. Until it merges, document mode
refuses anchors on main. Once it does, instances in SharePoint document mode can get source anchors through
`graph_source_anchors_document_mode`, off by default. Turn it on only once #6705 is released on that instance, one instance at a
time, by Jordan's choice. The checks before any customer still apply.

## Ruling (Jordan, 4 Nov)

**The checks below must pass before any customer gets the record route.** The internal instance does not wait for them,
so the free work can be built and measured on internal now.

**Test B is no longer a condition.** Jordan first ruled that it must report before any customer. It then reported
"can't tell": without the graph, the agent passed 47 of 47 target questions on the benchmark corpus, so that corpus
leaves no room to show lift. That is not a negative result, and it is not evidence that a graph helps. The checks below
test the record route directly.

**No measurement yet shows that a graph makes agents better, so the ticket 07 rerun on the internal instance is the
first evidence.** If that rerun fails, this map's scope gets revisited before any customer sees it.

Accepted with it as defaults:

1. **Order:**
   1. Record route on the internal instance.
   2. Organisations from an entity list, on internal.
   3. "About" links on artifacts, on internal, within ticket 02's limit. Jordan moved these up on 4 Nov, from "later".
   4. A customer running in collection mode.
   5. Instances in SharePoint document mode, once ticket 13 is done.
   6. Other declared claims and extraction, later and separately.
2. **What must pass before any customer gets it:**
   - Questions 1 to 3 of ticket 07 pass on the rerun.
   - The customer question passes once the entity list is in, including two organisations with the same name staying
     apart.
   - The source-parity check (ticket 01, condition 8) passes for a real non-admin. A paused admin does not count, because
     some paths ignore the pause.
   - Type-only graph search on a large record type stays inside the 20 s budget. A 183k-node document type is still over
     budget, taking 29 to 32 s to time out with anchored claims live, and the cause isn't diagnosed (#6552).
   - The first record claim on an instance with document claims and unbuilt stats does not change reads unexpectedly,
     because stats-backed reads switch on at that point. Tracked on #6500.
3. **One rollout switch per route**, off by default, turned on for one instance at a time (rule 19).
4. **What a customer gets with no configuration:** dependency questions about their tables, metrics, artifacts, skills
   and memory. Organisations need one setup step, an admin naming the entity list. Extraction stays off.
5. **The first customer is chosen later**, by Jordan through the Company brain coordinator, once the checks pass. A
   customer in document mode waits for ticket 13, so that ticket may decide how soon a given customer gets this.
