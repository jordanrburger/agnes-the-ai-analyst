### Added
- **People hear back on the data they reported missing.** With the `cant_answer_reports` switch on,
  `agnes report cant-answer-list` (MCP `cant_answer_reports_list`, `GET /api/cant-answer-reports`)
  lists the Can't-Answer Reports filed for you and what became of each. When an admin adds or declines
  a Data Request, everyone who reported it gets one notification in their own words, with the admin's
  note; a request closed as a duplicate sends none. The agent's workspace prompt now tells it to file a
  report when the data or a definition is missing and to say it did.
