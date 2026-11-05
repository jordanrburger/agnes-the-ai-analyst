### Changed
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

### Fixed
- The title tile glyph on the definition page no longer renders tiny.
- The decisions header no longer shifts when your decision rights load.
- A ready answer's question no longer runs underneath its "Run in chat" button.
- "Report or ask" on a decision request page now opens its dialog.
