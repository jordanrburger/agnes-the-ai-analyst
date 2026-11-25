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
- **`agnes chat` prints an interactive view as readable text** (headings, figures, tables) instead of raw JSON.
