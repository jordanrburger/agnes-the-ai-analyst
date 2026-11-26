### Changed
- **Chat answers reach for an interactive view by default (behind `chat_views`).** The agent guidance now makes a
  view the default for several figures, options to choose between, checklists, record lists, plans and timelines,
  and takes precedence over the older markdown-table advice. An answer with a view writes no answer card; a filter
  the agent chose is stated as an assumption under the answer instead.
- **One trust line per answer in the new look.** The answer card's "Based on" line and "Agnes chose" chips move
  into the sources list (a "Based on" group, the card's filters as assumptions), the line itself says how many
  assumptions were Agnes's own judgment, and it wraps cleanly on phones. Views put how figures were worked out in
  assumption lines instead of a "How these were calculated" section.
- **The same figure no longer shows twice.** If an answer still carries both a view that draws and an answer card,
  the web chat, Slack and Teams leave out the card's figure tile and keep its "Based on" line.

### Fixed
- **An empty result no longer reads as an error in a view.** A chart with no data or a checklist with nothing on it
  is left out quietly instead of "2 parts of this view couldn't be shown", and an empty table drops its search,
  copy, download and expand controls.
- **Dates, numbers and statuses in a view table stay on one line**, so rows keep an even height.
- **A query's result table or key number no longer repeats next to a view that already shows it.**
- **Slack and Teams list the answer's assumptions under a view**, so how its figures were worked out isn't lost.
- **A view with only empty parts says there's nothing to show** instead of "couldn't be drawn", an empty list keeps
  its own empty state, and a card's figure tile is only left out when the view shows figures itself.
- **A choice or a sent action in a view shows as done on any device.** "Chosen" and "Sent" now come from the
  conversation, not only from this browser, and "Chosen" follows the latest choice when you change your mind.
- **A message sent from a view carries what is selected at that moment.** It used to describe the selection from
  before the click, so changing a choice could send "picked" the old option; a choice no longer repeats itself as context.
- **Spacing in views is consistent.** List rows keep their left padding (the icon no longer touches the row's
  edge), a table's column headers line up with their values, the picked option in a comparison on a phone keeps
  its content aligned with the others (its marker sits in the gutter), and a one-row table on a phone has no
  Sort by control. When the figures don't fill the last row of their grid, the last one stretches to fill it.
- **`agnes chat` prints an interactive view as readable text** (headings, figures, tables) instead of raw JSON, with a chart's numbers as a table and code in a view's text intact.
