### Added
- **Session analysis can separate automated conversations from people's.** With
  the `session_analysis_started_by` switch on (off by default), **Started by**
  splits the page into People, Automated and API, and **Person** and **Agent**
  filter the tiles, trend, Themes, Categories and the list. It reads the agent
  runs already recorded for each conversation, so it costs no AI call and covers
  existing rows. The Conversation Taxonomy table, Topics, tools and Audit still
  count every conversation, and say so while a filter is on. See
  `docs/session-analysis.md`.
