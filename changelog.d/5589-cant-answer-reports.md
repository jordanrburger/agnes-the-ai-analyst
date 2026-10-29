### Added
- **Agents can say what is missing when they cannot answer.** With the new `cant_answer_reports`
  switch on, an agent in web chat, Claude Code or Codex that cannot answer because the data or a
  definition is missing files a Can't-Answer Report (MCP `report_cant_answer`, `agnes report
  cant-answer`) and tells the person it logged the gap. Missing data becomes a Data Request, one per
  missing thing, which every admin sees in their Inbox under Needs you and works on the new **Data
  requests** tab of the Improvement page (`agnes admin data-request`): resolve it as added, a
  duplicate or declined. A missing definition goes to the semantic-layer report queue. A reporter
  never learns whether anyone else asked. Off by default; Postgres only.
