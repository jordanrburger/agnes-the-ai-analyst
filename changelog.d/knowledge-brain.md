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
- **Decisions and decision requests share one list in Knowledge.** With the `knowledge`
  switch on, `/knowledge/decisions` groups everything by state: Agreed, In progress
  (decisions waiting for confirmation plus open requests, folded) and History (folded).
  Requests are rows in the same list ("Decision request · 3 people asked"). Search, Filter
  (Status, Area, Decided by, Kind) and Display work across both. People who can act get a
  "Needs my action" filter: decisions waiting for their confirmation and open requests in
  the areas they decide.
- **A decision or request opens in the side panel** (the selection is in the URL as `sel`).
  A decision shows its statement, why, area, who decided and when, review date, the memory
  items it settles, sources and history. A request shows its question, context, who asked,
  how many people asked and who decides it. Confirm, Reject, Reaffirm, Supersede, Retire,
  Add your vote and Decide sit in the panel by role; rows get an actions menu.
- **"Record a decision" and "Ask for a decision" in the Knowledge header.** The first shows
  only to people who hold decision rights in at least one area. The separate "Decision
  requests" button is gone.
- **"Decided by" is a person picker** on the record-a-decision and decide-a-request forms,
  defaulting to you, instead of a raw user id field. It offers only people who hold decision
  rights for the chosen Area. `GET /api/decisions/people?q=&domain_id=` backs it for people who
  hold decision rights and for admins (query trimmed to 2-64 characters, rate limited).
- **The decision forms say "Area" instead of "Domain".**
- `GET /api/decisions` and `GET /api/decision-requests` return `domain_name`; decisions also
  return `settles` and `settles_count` (the memory items the decision retires, counting
  approved and pending retirements; titles only for people who can reach the item) and requests
  return `requested_by_name` (a neutral "A colleague" for non-admins without a name),
  `decider_names` and `decider_ids`.
- **A definition opens inside Knowledge.** With the `knowledge` switch on, clicking a row on
  Definitions opens the metric, glossary term or ready answer in the side panel (the
  selection is in the URL as `sel`), and every one has a full page at
  `/knowledge/definitions/<kind>/<id>`. The panel and the page show the same content: who
  approved it and when (or "Not reviewed yet"), what it means, other names for it, how it is
  calculated with the SQL one click away, the ready answers on a metric with "Run in chat",
  the semantic model it comes from, related terms, and the data packages that use it. Rows
  get an actions menu (Open, Open full page, Ask Agnes about it). Data package pages list
  "Definitions used here" and link each to its panel.
- **Definitions has a "Needs my action" filter** for people who own a definition (and
  admins): the ones they own that are not reviewed or out of date.
- **Group definitions by semantic model.**
- **Report or ask on every Knowledge item.** With the `knowledge` switch on, the side panel and
  the item page of a definition, a decision, a decision request and a memory item get a
  "Report or ask" action. You pick what's going on (this is wrong, nobody has decided this, we
  need this defined), write an optional note, and see who it goes to before you send. A wrong report
  reaches the owner (a memory item's curators, a metric's or certified query's owner, the person
  who decided a decision). Items nobody owns go to admins, and the dialog says so. "Nobody has
  decided this" files a decision request for the area's deciders; "We need this defined" files a
  certification request, or an issue request when metric governance is off.
- `POST /api/knowledge/reports` and `GET /api/knowledge/reports/route` (behind the `knowledge`
  switch, 404 while off; people only, never agents). The first sends the report, the second
  previews who it reaches. No new tables: reports land in the existing issue, semantic feedback,
  memory report, decision request and certification request queues. At most 20 reports an hour
  per person. The new `knowledge_report` notification tells an owner what was reported and
  links to the item.
- **Memory in Knowledge lists memory items, not areas.** With the `knowledge` switch on,
  `/knowledge/memory` shows the items that reach you, grouped as In use (open) and History
  (folded: retired items and the ones you dismissed). Curators also see every item in the areas
  they curate, and admins see everything. Search, Filter (Status, Area, Mark) and Display
  (group by Status or Area, sort by recently updated or name) work like the other tabs, and
  Group by Area adds an "Open area page" link to each area.
- **Memory items carry the shared marks.** Conflict (disputed items), Out of date (failing
  checks) and Checked (verified). Ordinary unreviewed items stay unmarked.
- **A memory item opens in the side panel** (the selection is in the URL as `sel`) with its
  statement, area, where it came from, status ("Verified on 3 Oct", "Disputed: conflicts with
  …") and, when a company decision retires it and you can see that decision, "Settled by" with
  a link to it. A conflict shows the other side. Members get Dismiss for me and Restore;
  curators and admins get Resolve or Review in Improvement and Retire; everyone gets Ask Agnes
  about it. Curators and admins with a conflict or a proposal to decide get a "Needs my action"
  filter.
- `GET /api/knowledge/memory-items` (behind the `knowledge` switch, 404 while off) returns the
  memory items the caller sees in Knowledge, with area names, conflict partners, the settling
  decision and the reviewer's open proposal. It reads through the memory reader per role, so a
  member never gets an item that does not reach them.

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
- **Knowledge uses "Agreed" and "Waiting" as row status words** instead of "Binding" and
  "Pending, not binding". The panel keeps the precise wording ("Waiting for Tomas Berg to
  confirm", "Superseded by …").
- Back links on the request pages return to Knowledge Decisions when the switch is on.
- The person picker, the "Area" wording and `/api/decisions/people` apply wherever
  `company_decisions` is on, whatever the `knowledge` switch says.
- **Definitions use three status words**: Agreed, Not reviewed and Out of date. The panel
  keeps the precise wording.
- **A glossary term that names a metric is shown inside that metric** instead of as a second
  row.
- **Owners appear by name** on metrics and ready answers (`owner.name` on the metric
  approval and certified query responses).
- **The Inbox names every kind of notification in plain words, with the `knowledge` switch on or off.** Decision, decision request,
  metric owner, certification request, memory and semantic-sync notices no longer show
  "Notification", and a "Decision waiting for your confirmation" has a Confirm button on its row
  (with the usual Undo) so you can confirm without opening the decision. These two apply whether
  or not the `knowledge` switch is on.
- **A report waits on its recipient in Knowledge.** The item's page and panel show a
  "Waiting on you" note with who reported it, what they said and the note, plus Mark resolved.
  Resolving it clears it for everyone it was sent to and tells the reporter in their Inbox
  updates. `GET /api/knowledge/reports/open` and `POST /api/knowledge/reports/{report_id}/resolution`.
- **Knowledge panels and item pages follow one layout.** Every definition, decision, decision
  request and memory panel now reads top to bottom: kind tile, title, "Kind · Area" and the status
  mark; a "Waiting on you" note when you must act; the statement in regular text size without
  repeating the title; a property list (owner, area, approved or decided by, unit, grain, source
  table, updated); then titled sections. The definition page puts the same facts in its side column
  and its title tile now shows.
- **One button in each panel bar and item header.** If you have a role action (Confirm, Decide,
  Resolve in Improvement, Reaffirm) it is the one primary button. Otherwise "Ask Agnes about it" is
  the only button. Everything else, including Add your vote and Report or ask, sits in the ⋯ menu,
  and the bar wraps instead of clipping at narrow widths. Each panel and page ends with
  "Something wrong or missing? Report or ask".
- **Definition kinds are easy to tell apart.** Metrics, terms, ready answers and semantic models
  each get their own tile colour and glyph, the kind word leads the row in a stronger weight, the
  repeated "Name — " is dropped from descriptions, "Glossary term" is now "Term", and a model named
  `sales_reporting` reads "Sales reporting".
- **Memory conflicts are obvious.** The row says "Conflicts with “<other title>”" next to the
  Conflict mark. The panel shows a "Two items disagree" note with both statements and a link to the
  other item.
- **Decision lists skip the repeated badge.** Rows no longer repeat "Agreed" or "Waiting" inside a
  list grouped by status; the badge returns when you group by something else.
- **Decision requests.** People who can decide a request are offered Decide, never Add your vote.
  "Asking: 2 people asked" became "Asked by Nora Lind and 1 other". The Inbox reason "You decide for
  this request's domain" now says "You decide for this area", and Knowledge and Inbox copy says
  "area" instead of "domain".
- **Rows and panels say who they wait on.** A decision or request that waits for you reads "Waiting on you" in the list; panels read "Waiting on Dana Novak to confirm" or "Waiting for the Sales deciders", and your own name shows as "You". History rows show Replaced, Retired or Rejected. "Resolve in Improvement" is now "Resolve conflict". Search placeholders are shorter. Item pages share the panel layout and one date format.
- **The panel menu is the same everywhere:** Open full page, Copy link, role actions, Ask Agnes, then Report or ask.
- **Report or ask** shows radio dots, hides "We need this defined" and "Nobody has decided this" on agreed items, and says "You look after this. It will be filed for the admins." when you own the item.
- A definition you can't open says "This definition doesn’t exist or you don’t have access to it."
- **Knowledge lists are tables.** Definitions, Decisions and Memory show Name, Kind or Area, Status (always), Owner or Decided by or Source, and Updated, with column headers. Kind is a chip, and Agreed reads as success. Lists group by Status by default: "Needs you" first (never folded), then Agreed, Not reviewed and Out of date for definitions, Agreed, In progress and History for decisions, and Conflicts, In use and History for memory.
- **Needs you is easy to find.** A pinned "Needs you" group heads each list, each tab shows your count, the filter is one "Needs you" checkbox, and /knowledge opens the first tab where something waits on you.
- **Search follows you across tabs.** Tabs keep the query, and an empty result says "Nothing in Definitions matches “q”" with links to the other tabs.
- **Report or ask** is in every row menu, and "This is wrong" needs a note. Deciding a request prefills the decision title from its question. The toolbar stays on one row beside an open panel.
- **One status look, fixed columns, phone rows.** Every Knowledge status draws a mark (Agreed, Not reviewed, Replaced and the rest), "Waiting on someone else" is neutral, columns share widths on all three tabs, and below 600px a row stacks its name, description and status. Needs you for a request means you are one of its routed deciders; admins act through the ⋯ menu. The one visible button is primary only when something waits on you, otherwise "Ask Agnes about it". Decisions and requests only offer "This is wrong" in Report or ask. While you search, tabs show match counts, and an empty result offers Ask Agnes when nothing matches anywhere. Your open requests get their own group after Needs you. Item pages stack their Details column in narrow panes.
- **The slimmed Library is easier to scan.** With the `knowledge` switch on, the All view shows at most five rows per kind with a "See all N" button that opens that kind's tab. A data package's side panel lists its tables. When the knowledge map is on, searching also lists matching people, clients and projects found in documents as their own group; picking one opens the map on it. On a phone, a selected item always opens full screen instead of a docked side panel.
- **Map legends work without a mouse.** On a focused legend type, Shift+Enter shows only that type, and on a
  touch screen pressing and holding a type does the same. A click still hides or shows it and a double-click
  still shows only it.
- **Brain reads are on the audit trail.** Listing Brain topics (`knowledge_topic.browse`), reading the open
  reports sent to you about an item (`knowledge_report.browse`) and searching people for the Decided by picker
  (`decision.people_search`) are now recorded.
- **Resolving a Brain report closes its issue on the record.** When a report was stored as an issue report,
  Mark resolved closes it the same way the admin issue queue does: an `issue.resolved` entry, the responders'
  Inbox items close, and the people on the issue are told. A report whose issue was already closed, or is
  tracked in an external tracker, still resolves and leaves the issue as it is.

### Fixed
- The title tile glyph on the definition page no longer renders tiny.
- The decisions header no longer shifts when your decision rights load.
- A ready answer's question no longer runs underneath its "Run in chat" button.
- "Report or ask" on a decision request page now opens its dialog.
- **Older learned items no longer drop out of Brain topics.** Topics used to see only the newest 1,000 memory
  items; they now read every item the viewer may see.
- **A conflict only admins may see no longer shows through.** It no longer marks a learned item disputed, and it
  no longer pulls the two items into one topic.
- **A renamed topic no longer gets a numbered address** (`churn-2`) that hinted at a topic the viewer cannot see;
  it joins the visible topic of the same name.
- **"Nobody has decided this" without a note no longer puts the item's name in the request question**, which
  more people can read than the item. The question reads "What applies to this <kind>?" and the name stays in
  the request's context.

### Internal
- Brain's report lookups read only open `knowledge_report` notifications, and the decisions page's lookup of the
  memory items a decision retires has an index (Alembic `0496_retire_decision_index`).
