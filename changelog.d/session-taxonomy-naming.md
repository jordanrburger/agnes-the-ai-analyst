### Added
- **Conversation Topics get names, Categories and Themes.** When topic clustering is on, each new
  or shifted Conversation Topic is now named by the instance's LLM after every regrouping, and placed
  under a Conversation Category and a Conversation Theme. The first run groups every Topic in one
  call. Later runs reuse the existing Categories and Themes, and add at most three Categories and
  one Theme per run. Naming waits while conversations are still being embedded, makes at most 200
  calls per run, and is configured under `session_analysis.taxonomy` in `/admin/server-config`. The
  taxonomy is not shown on the topics page yet.
