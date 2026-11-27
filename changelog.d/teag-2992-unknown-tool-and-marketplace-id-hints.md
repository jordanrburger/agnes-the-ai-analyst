### Fixed
- **A tool name that matches no tool or tool server of the conversation is no
  longer refused as "not authorized" in a Copilot web chat.** The refusal now
  says no tool by that name exists in the session and tells the assistant to use
  a tool from the session's list, so it picks the right tool instead of telling
  the person it lacks permission.
- **A wrong marketplace id now says which ids are accepted.** When
  `agnes marketplace detail`, `add` or `remove` (and the `marketplace_detail`,
  `marketplace_add` and `marketplace_remove` tools) get a 404, the error says
  to use the id search prints as is, or `<marketplace_id>/<plugin>` for a
  Curated plugin and `<uuid>` for a Store item. The `entity_not_found` and
  `plugin_not_found` codes are unchanged.
