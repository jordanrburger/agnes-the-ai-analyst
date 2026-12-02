# Map: One company knowledge graph across every source

## Destination

A plan-ready spec for Agnes building and maintaining one knowledge graph
automatically across structured data, unstructured documents, artifacts,
plugins and skills, and memories, at the lowest LLM cost that works, with every
existing security principle intact. Jordan's example: with a defined ontology,
each artifact publishes its entities and connections as part of publishing.

## Notes

- **Why the graph is empty today.** On the internal instance (3 Nov, profile
  `internal`, GET-only) `agnes graph type-map` shows nothing, while the catalog
  lists tables and metrics, the artifact list has 782 rows and five uploaded
  collections are visible. `claims.corpus_file_id` is required and the only
  built-in producer, `connectors/sharepoint/facts_extraction.py`, is keyed to a
  SharePoint connection. That instance has none.
- **Reaching a customer depends on the ticket 07 rerun, not on Test B.** Test B asked
  whether the graph earns its place at all. It reported "can't tell": without the
  graph, the agent passed 47 of 47 target questions on the benchmark corpus, so the
  test can't measure lift. Jordan dropped it as a condition on 4 Nov (ticket 10). No
  measurement yet shows that a graph makes agents better, so the ticket 07 rerun on
  the internal instance is the first evidence. Tickets 01, 02, 04, 05, 09, 11, 12 and
  13 are about how to build this safely. Tickets 03, 07, 08 and 10 commit real scope,
  and they are the ones to revisit if that rerun fails.
- **Starting view.** Three routes in, cheapest first: read off records (no LLM);
  declared at publish (no extra LLM call); extraction (only for prose nobody
  authored for the graph). Two ontology layers: a generic core the product ships
  plus each company's own types. Treat this as a hypothesis. Challenges so far:
  - "No extra LLM call" is not free. The publishing agent spends output tokens
    on the entries, and a person publishing through the web or CLI has no agent
    in the loop (tickets 02, 08).
  - Declared claims turn any approved publisher into a graph writer. Today
    `POST /api/graph/ingest` is admin-only (ticket 02).
  - Few artifacts would hit a publish-time route. On the internal instance 2 of 989
    came through an agent profile and 595 of the 782 this profile can read are migrated
    from Confluence, so they never fire a publish hook (ticket 11).
  - Tables and metrics are already reachable through the catalog and semantic
    tools. Copying them into the graph only pays if questions cross them with
    other sources (ticket 07).
- **Ticket 07 is ruled.** Run on the internal instance on 3 Nov: of 10 answers, 6 partly answered and 4
  failed. On 4 Nov Jordan ruled that Agnes must answer questions about real-world things across sources, so
  the build is a graph on anchored claims, not a plain lookup. Tickets 03 and 05 are now on the critical path.
- **Who holds what.**
  - The Knowledge Graph Coordinator session keeps the prune, the baseline, the
    merge tool, Test B and KG-16. Cross-document entity resolution and the shared
    ontology moved out of its plan on 3 Nov, so they are decided here (tickets 03,
    05). Ask it directly for evidence. Its state file holds customer names and
    figures that must not reach this repository.
  - Jordan ruled that the same coordinator owns exact answers from the graph, so it holds the question and the
    measure. The tool's build ticket lives on this map (ticket 14), as the Company brain coordinator recommended.
  - Rulings for Jordan go through the Company brain coordinator session, never to
    Jordan directly. `grilling` and `prototype` tickets carry a recommendation and
    stay open until he answers.
- **Document mode is ready for source anchors (ticket 13).** #6703, #6705 and #6704 have merged. #6704's switch,
  `graph_source_anchors_document_mode`, is off by default. Turning it on for an instance is Jordan's call, and only once #6705 is
  released there.
- **Exact answers (ticket 14): slices 0, 1 and 2 are done.** Slice 1 answered all 84 runs of its 7 questions exactly. Slice 2, a
  bounded second hop for questions 10, 11, 12 and 15, which customers asked for directly, merged on 16 Nov (#6689) with 48 of 48
  exact. Both sit behind `graph_exact_answers`, off by default. Slice 3 is undecided. The frontier query lists ticket 14, but nobody should pick it up
  unasked.
- **Rulings on order (Jordan, 5 Nov)** are in ticket 10: the record route waits for the next weekly cut, and `<instance>`'s
  re-extraction waits for the cheaper-model work.
- **Ticket 15 is partly ruled** and waits on `<instance>`'s trial, not on a ticket, so the frontier query lists it, but nobody
  should pick it up unasked.
- **For the next record-route PR.** A title starting with `[`, like `[DRAFT] ...`, fails `_is_meaningful_quote`, so `src/record_route.py`
  makes no node for it. That's 1 of the 798 artifact titles one internal credential can read. The rule makes sense for a quote,
  and less so for a record's title.
- **Asks from Jordan's call with Zena (5 Nov), none a ruling.** Nothing on topics, types or names was settled, and if #6411's design
  conflicts with these, its merge doesn't wait.
  - **How the Map reads the graph** is ticket 18: what it opens on, filtering it, what Ask Agnes hands over, and showing how the graph
    got filled. It found that the Map draws a random sample of edges, which turns a fully connected synthetic graph into 645 pieces.
  - **Whether a metric is a topic** is ticket 19.
  - **Publishing.** Every artifact, memory and other item should publish an entry with its links, author and topics. Tickets 01, 02
    and 11 cover part of this, and topics are the new piece.
  - **Tables and metrics in the graph.** Jordan sees this as what joins structured and unstructured data, which fits the record
    route. His motivating question is lookalike clients and what they pay.
  - **Fill and view are separate today.** Jordan sees the Map as disconnected from how the graph gets filled. The largest instance's
    graph reads as small unconnected clusters. The Map's sampling can do that to a connected graph (ticket 18), but how much of it
    explains that instance hasn't been compared. One-hop data and duplicates may be part of it too.
- **CRM seeding waits on guards and a real count (25 Nov).** The namesake test (TEAG-2771) showed list-first matching is unsafe in
  two cases, so TEAG-2877 adds guards first (ticket 05). The real collision rate, a free read-only count, decides when
  `graph_record_organisations` goes on for internal. It needs an instance with a list configured and a review the Knowledge Graph
  Coordinator can read, which it hadn't found on 25 Nov.
- **Ticket 20 builds the common-word gate** and waits on legal clearing wordfreq's licence, not on a ticket, so the frontier
  query lists it, but nobody should pick it up before legal answers.
- **Tickets 18 and 19 wait for that conversation.** They carry recommendations for when Jordan, Zena and Michal talk next, so the frontier
  query lists them, but nobody should pick them up unasked.
- **Related work.** The [source-permissions map](../source-permissions/map.md)
  already ruled that a derived artifact is "checked at every read, never frozen"
  ([its ticket 13](../source-permissions/issues/13-derived-artifact-labels.md)).
  Ticket 01 here follows that.
- **Skills and docs.** `ontology-building`, `agnes-rbac`, `agnes-connectors`,
  `agnes-domain-language` (a new user-visible word goes in `GLOSSARY.md`);
  `docs/leak-matrix.md`; the spec
  `docs/superpowers/specs/2026-08-27-fact-graph-over-collections-design.md`.
- **Limits on this map.** Docs only. No product code, migrations, paid runs or
  LLM calls over real data. A customer instance is written `<instance>`.

## Decisions so far

- [01 — How do evidence and permissions work beyond documents?](issues/01-evidence-and-permissions-beyond-documents.md) — Recommended: anchored evidence. Each source object gets a hidden anchor row, so `claims` and existing claims stay as they are, and the source's own read rule decides on every read.
- [02 — Does the verbatim gate apply to declared and record evidence?](issues/02-declared-and-record-evidence-trust.md) — Recommended: the declared route ships second and narrow: "this artifact is about that entity", no attributes, no entity-to-entity. Jordan moved these "about" links up to right after organisations (ticket 10). On 9 Nov he replaced them with artifact mentions of organisations, labelled as mentions, because neither keywords nor text gives a real "about" link. A curated list gave 99% right company but low recall. On 13 Nov Jordan chose the whole CRM table with a common-word gate instead: 98.7% right with no list, vendor links kept as mentions. Its word list, wordfreq, needs a legal check before it's built in. A gate that reads common words from the instance's own text needs no list, at 97.3% right, mostly lost to one first name. Graph tool results need untrusted marking first.
- [03 — What is in the core ontology?](issues/03-core-ontology-and-company-extension.md) — Ruled by Jordan: a small core of product objects plus organisation. Customer, vendor and partner are company relationships, not types. People and teams are named only through objects the caller can read.
- [04 — How does adding a type avoid re-extracting everything?](issues/04-adding-a-type-without-reextraction.md) — Records, entity lists and memory are free. Since #6508 an ontology edit marks nothing stale, and a re-read is a choice an admin makes.
- [05 — How do entities resolve across sources?](issues/05-entity-resolution-across-sources.md) — Ruled by Jordan: organisations merge automatically only through an admin-named entity list, keyed by row id. Since 13 Nov that list is the whole CRM account table behind a common-word gate. Ambiguous names stay unlinked for review, and existing duplicates use the reviewed merge in PR #6288. A namesake test (TEAG-2771, #8190) found the list links to the wrong row when an off-list organisation shares a row's core name, or a former name is another row's current name, so guards come first: TEAG-2877, with one optional setting for extra list columns that Jordan accepted on 25 Nov.
- [06 — What stays out of the shared graph?](issues/06-what-stays-out-of-the-shared-graph.md) — Ruled by Jordan: personal memory, chats and sensitive categories stay out. Table rows enter only as names and ids from an admin-named entity list on a table with no access policy.
- [07 — Which questions must the graph answer first, and how do we measure that?](issues/07-first-questions-and-how-to-measure.md) — Ruled by Jordan: Agnes must answer questions about real-world things, such as customers, across sources. Record route first, on anchored claims from the start. The measure is the five questions rerun. Rerun of questions 1 to 3 on 9 Nov: 2 of 6 pass and 4 partly as first worded. Jordan then narrowed questions 1 and 2 to what records hold, which makes it 4 of 6; question 2 still needs answers to say data apps are unknown.
- [08 — What is the token budget model?](issues/08-token-budget-model.md) — Ruled by Jordan: records never call a model. Extraction is off by default, an admin approves each run with the cost shown, and a daily cap applies. A failed question only makes a suggestion.
- [09 — What updates or removes evidence when a source changes?](issues/09-maintenance-per-route.md) — One reconcile sweep per source kind, comparing a hash of the source's fields with its anchor, plus direct hooks for purge, retirement and deletion. Unshare and trash write nothing.
- [10 — What is the rollout order?](issues/10-rollout-order-and-defaults.md) — Ruled by Jordan: internal first, and the record route went on there on 6 Nov. Organisation nodes merged on 9 Nov (#6833), off by default; rerun the live leak check on the merged code before turning them on anywhere. Before any customer gets it, the ticket 07 rerun and a source-parity check as a real non-admin must pass. Test B reported "can't tell" and is no longer a condition. Artifact mentions of organisations come after organisations, replacing "about" links (ticket 02).
- [11 — Does each remaining source kind have a read rule an anchor can use?](issues/11-source-readers-for-remaining-kinds.md) — Tables, metrics, semantic relationships, plugins, plugin skills, agents and memory can; Store items need their rule moved out of a route. People and groups should not be kinds. Artifact-to-table links are clean but reach only 16 of 989 artifacts on internal.
- [12 — Does the read arm stay within budget at about 3.7M claims?](issues/12-time-the-read-arm-at-scale.md) — On synthetic data: yes in collection mode at 3,000 anchors, array form proven to 10,000, reader sets must resolve before the read. One document-mode failure, now ticket 13.
- [13 — How do `edges` reads on anchor-only types fit the budget in document mode?](issues/13-anchor-only-edge-types-in-document-mode.md) — On synthetic data: they fit once a read of one type starts from that type's own edges (#6703). Facets and the type map fit after #6705. Anchors in document mode come behind their own switch, off by default, since #6704.
- [16 — What does the exact-answers measure show?](issues/16-exact-answers-measure.md) — On synthetic data: 0 of 16 questions came back exact on a common subject, while hand-written SQL matched the truth in all 64 runs. The missing piece is the read tool (ticket 14), using one value per fact per period.

## Not yet specified

- How a claim from a non-document source reads as a citation in chat, CLI and the
  graph page, and what the glossary calls it.
- Which surfaces change: REST, CLI, MCP and web chat for declaring or inspecting
  source evidence (rule 8), and what the analyst prompt tells agents.
- How this meets the one data-access gateway of source-permissions ticket 16, if
  that gets built.
- What a customer on SharePoint document mode sees when one entity has both
  SharePoint and source evidence.
- Whether the graph page needs a way to filter or label by route.

## Out of scope

- A second graph store or a graph database. The destination is one graph on the
  existing tables.
- The prune, baseline, merge tool, Test B and KG-16. The Knowledge Graph
  Coordinator owns them.
- Bulk extraction of every document as the way in. At about $0.02 to $0.05 per
  document, one customer's 316k pending documents would cost about $6.8k.
