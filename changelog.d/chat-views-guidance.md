### Changed
- **Chat answers reach for an interactive view by default (behind `chat_views`).** The agent guidance now makes a
  view the default for several figures, options to choose between, checklists, record lists, plans and timelines,
  and takes precedence over the older markdown-table advice. An answer with a view writes no answer card; a filter
  the agent chose is stated as an assumption under the answer instead.
- **The same figure no longer shows twice.** If an answer still carries both a view that draws and an answer card,
  the web chat, Slack and Teams leave out the card's figure tile and keep its "Based on" line.

### Fixed
- **`agnes chat` prints an interactive view as readable text** (headings, figures, tables) instead of raw JSON.
