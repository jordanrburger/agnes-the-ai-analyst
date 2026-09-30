### Added
- **Artifacts keep a decision record.** An Editor records what was decided on
  an artifact (title, statement, rationale, outcome accepted/rejected/deferred,
  who decided and when, the version and the comments it came from) in a new
  **Decisions** card next to Versions, instead of burying it in a version note.
  Everyone who can open the artifact sees the decisions; only Editors write
  them, also after the artifact is Final. A newer accepted decision can
  replace an older one, which then shows as superseded. A source comment the
  viewer may not see shows as unavailable while the decision stays readable.
  **Suggest from a version** drafts candidate decisions with the server-side
  model from what changed, the version note and the resolved comments; nothing
  is saved until an Editor accepts a draft. REST `/api/artifacts/{id}/decisions*`,
  CLI `agnes artifact decision list|add|update|delete|suggest`, MCP
  `artifact_decisions`, `artifact_decision_add`, `artifact_decision_update`,
  `artifact_decision_delete` and `artifact_decision_suggest`. Always on, no
  switch. Postgres-only (migration `0181`).
