### Added
- The `/agents` Boundaries panel again warns when an agent's data includes a table with an access policy, and now
  also when it includes SharePoint collections: a schedule, *Run now* or an inbound trigger runs the agent with the
  owner's access, so it sees only the rows the owner can see, and all documents of a SharePoint collection (only
  the documents the owner can open in SharePoint while `sharepoint.read_model: document` is on). `agnes agent show`
  prints the same list and the agent API carries it as `sharepoint_collections_in_scope` (`documents`: `all` or
  `readable`). The notice a bound Slack channel posts in a new thread also names the SharePoint collections in the
  agent's scope, with the same "all documents in the collection" / "only the documents you can open in SharePoint"
  wording; it applies to the person who mentioned the bot.

### Changed
- `agnes agent show` uses the same warning wording as the Boundaries panel and no longer says a bound Slack channel
  answers with the owner's access: every mention runs as the person who mentioned the bot.

### Internal
- Every chat turn now records which SharePoint documents reached it (the `chat_turn` records of
  `sp_content_dependencies`): one row when the turn opens, one per SharePoint document a tool result returns,
  written before the response leaves the server, plus the documents behind corporate memory and agent memory the
  sandbox received and behind another session's files it downloaded. A delegated agent's documents are added to
  the delegating turn. A turn whose record could not be written is marked `unknown` and stays so. While SharePoint
  document-level access is on, a chat request whose SharePoint content cannot be recorded at all answers
  `503 turn_marks_unavailable`, and such a delegation answers `degraded` (`sp_marks_unavailable`). Alembic revision
  `0311_sharepoint_chat_marks` widens the record kinds with `unknown`.
