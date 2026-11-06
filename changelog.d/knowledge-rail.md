### Added
- **Brain, one place for what Agnes knows, behind a new switch (off by default).** With
  `features.knowledge_enabled` on, the menu gets a single Brain row (at `/knowledge`) that replaces Library and
  Decisions. Opening Brain lands on Needs review when something waits on you, and on Topics otherwise. Every Brain
  page shares one sidebar next to the main menu, with the page centred beside it: Needs review (with a count of what
  waits on you) and Map; Browse (Topics, Definitions, Decisions, Learned, Ready answers, Data packages, Documents);
  and Subjects (Finance, Sales…), each opening its topics. Definitions include the metrics and terms from semantic
  models; a definition's page and a semantic model's pages show the same sidebar. The sidebar keeps where you are in
  view, and on a phone it folds behind a button that names where you are. With the switch on, the decision, request
  and report forms say Subject where they said Area. A metric's owner approves it on its Brain page. Map shows
  topics, data packages and the people, clients and projects Agnes found in documents on one map, each layer
  switchable in Display, in 2D or 3D, and opens full screen with Explore; picking a person or client opens what
  Agnes knows about them. Needs review is a list like the others (search, filter, grouped by type) of conflicts, decisions to confirm, open questions you can
  answer, definitions you own that need a look and learned items to review. A topic gathers
  everything about one business concept on one page: what agents use, a side-by-side card when two items
  disagree (curators can settle it there), the definition, decisions, what Agnes learned, ready answers and the
  data that uses it; items open in a side panel on the topic. A breadcrumb leads back to its subject, and the
  header says who agreed it, when, and who owns it; what agents use names its sources, says agents follow it over
  what they learned or read in documents, and falls back to the definition marked "Not agreed yet". Learned items
  say who they apply to (Company or a group's name) in an Applies to column and filter on Learned and All knowledge,
  on topic pages and in the item's panel; Learned points to Settings › Memory for what Agnes remembers only for you. Record a
  decision sits in the topic's menu and in ⌘K, opens with the area filled in, and points to an open request on
  the same question. The Library's data and files open as Brain's Data packages and Documents. ⌘K lists matching topics
  first.
  Old Decisions, Memory and Semantic layer index links open the matching list with their search kept. Off:
  nothing changes. Documented in `docs/feature-flags.md`.
- `GET /api/knowledge/topics` (behind the `knowledge` switch, 404 while off; people only). Topics are grouped once from every definition, decision and memory item; each caller
  gets only what they may see: a topic lists only visible items and takes its name, address and area from them alone
  (a topic named after something hidden is renamed from what is visible), related topics name only topics the caller
  has, and topics with nothing visible are left out. A measure joins its
  concept (Monthly Churn Rate under Churn), three or more definitions that share a distinctive word fold into one
  topic (Pipeline), related topics link both ways, and areas come only from the team areas used for decisions and
  memory.

### Changed
- **Map legends are simpler.** Click a type to hide or show it, double-click it to show only that type, and Show
  all brings everything back; hiding the last visible type also shows them all again.
- **How Brain works is a short tour.** Pick a topic on the left to see a small example of it: a topic page, the
  order agents trust things in, statuses, what needs you and who an item applies to, each with a link to the place. The examples move a
  little, like Agnes reading the topic, and stay still when the system asks for reduced motion.
- **Decisions pages read more plainly, for everyone, with or without Brain.** A decision request shows who asked
  and how many others want it in one Asked by line instead of From, Asking and Domain, and its dates show the day.
  Notes say area where they said domain. On a decision, Reaffirm moves into the ⋯ menu. The Decided by picker on
  the decision form searches people with decision rights through a new `GET /api/decisions/people`.
- **Settings and other pages with a side menu centre their content.** The side menu sits next to the main menu and the
  page is centred in the space beside it instead of hugging the left.
- **The map on a page no longer zooms when you scroll past it.** Zoom with its buttons or open Explore.
- **A learned item a decision replaced reads "Out of date" everywhere** in Brain, and Learned lists those items
  under Out of date instead of In use.
- **Curators review in Brain.** With the `knowledge` switch on, a memory curator approves or rejects what
  Agnes proposes right where the item lives: the Memory panel, a topic's disagreement card and the All list open
  the same review dialogs as Improvement, and new items waiting for review are listed at the top of Memory. For a
  curator who is not an admin and owns no metrics, Improvement leaves the menu and its lists open Brain ›
  Learned; a proposal's full review page stays one click away. Admins and metric owners keep Improvement.
- **Curators hear about waiting proposals in Inbox.** With the `knowledge` switch on, each curator gets one Needs-you
  item per area they curate, named after the proposal when only one waits, or "Data memory: 2 to review", that opens Brain ›
  Learned, and newly appointed curators are pointed there too. These items now run whenever Brain is on, not
  only with `features.memory_curator_tools`. Metric owners and instances without Brain keep the Improvement link.
