### Fixed
- **A tool name that does not exist is no longer refused as "not authorized"
  in a Copilot web chat.** The refusal now says no tool by that name exists in
  the session and points the assistant to `agnes_tools_search`, so it looks the
  right tool up instead of telling the person it lacks permission.
- **A wrong marketplace id now says which ids are accepted.** When
  `agnes marketplace detail`, `add` or `remove` (and the `marketplace_detail`,
  `marketplace_add` and `marketplace_remove` tools) get a 404, the error names
  the accepted forms: `flea-<uuid>` or `<uuid>` for a Flea Market item,
  `<marketplace_id>/<plugin>` for a Curated plugin. The `entity_not_found` and
  `plugin_not_found` codes are unchanged.
