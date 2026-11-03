### Added
- **Knowledge, one place for what Agnes knows, behind a new switch (off by default).** With
  `features.knowledge_enabled` on, the menu gets a single Knowledge row that replaces Library and Decisions.
  Its home has a search that pins the matching topic and what agents use and asks Agnes when nothing matches;
  for admins and curators, a count of agreed, waiting, not reviewed, conflicting, out-of-date and ownerless
  topics that each open the filtered list; Conflicts and Out of date; a map of topics and the data they use next to
  the sources Agnes reads; and the most used topics. A topic gathers
  everything about one business concept on one page: what agents use, a side-by-side card when two items
  disagree (curators can settle it there), the definition, decisions, what Agnes learned, ready answers and the
  data that uses it; items open in a side panel on the topic. The header says who agreed it, when, and who owns
  it; what agents use names its sources, and falls back to the definition marked "Not agreed yet". Record a
  decision sits in the topic's menu and in ⌘K, opens with the area filled in, and points to an open request on
  the same question. Everything lists All, Topics, Definitions, Decisions, Memory, Data and Documents in one tab
  row; the Library's data and files become its Data and Documents tabs. ⌘K lists matching topics first.
  Old Decisions, Memory and Semantic layer index links open the matching list with their search kept. Off:
  nothing changes. Documented in `docs/feature-flags.md`.
- `GET /api/knowledge/topics` (behind the `knowledge` switch, 404 while off; people only). Topics are built once
  from every definition, decision and memory item, so everyone gets the same topic names, addresses and areas; each
  topic lists only the items the caller may see, and topics with nothing visible are left out. A measure joins its
  concept (Monthly Churn Rate under Churn), three or more definitions that share a distinctive word fold into one
  topic (Pipeline), related topics link both ways, and areas come only from the team areas used for decisions and
  memory.

### Changed
- **The map on a page no longer zooms when you scroll past it.** Zoom with its buttons or open Explore.
- **A learned item a decision replaced reads "Out of date" everywhere** in Knowledge, and Memory lists those items
  under Out of date instead of In use.
- **Curators review in Knowledge.** With the `knowledge` switch on, a memory curator approves or rejects what
  Agnes proposes right where the item lives: the Memory panel, a topic's disagreement card and the All list open
  the same review dialogs as Improvement, and new items waiting for review are listed at the top of Memory. For a
  curator who is not an admin and owns no metrics, Improvement leaves the menu and its lists open Knowledge ›
  Memory; a proposal's full review page stays one click away. Admins and metric owners keep Improvement.
- **Curators hear about waiting proposals in Inbox.** With the `knowledge` switch on, each curator gets one Needs-you
  item per area they curate, named after the proposal when only one waits, or "Data memory: 2 to review", that opens Knowledge ›
  Memory, and newly appointed curators are pointed there too. These items now run whenever Knowledge is on, not
  only with `features.memory_curator_tools`. Metric owners and instances without Knowledge keep the Improvement link.
