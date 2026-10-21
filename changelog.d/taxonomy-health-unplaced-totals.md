### Fixed
- **Taxonomy health totals now add up from Topics to Categories.** At Category and Theme
  level, `GET /api/admin/session-analysis/taxonomy/health` returns an
  `unplaced` row for the conversations whose Topic has no Conversation
  Category. Before, those conversations were dropped, so the Category and
  Theme totals came out lower than the Topic total.
