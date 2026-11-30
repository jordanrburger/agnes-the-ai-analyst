### Changed
- **BREAKING** **MCP `skills` is a searchable index that reaches every skill.** It
  used to return every skill's full instructions in one result, and on a large
  marketplace skills that did not fit were left out without being named. It
  now returns each skill's name, plugin, marketplace, label and description,
  with `query` to find skills by keyword, `plugin_name` and `marketplace_id`
  filters, and `next_cursor` paging, so `skills(query=...)` finds a skill in
  one call and `skill_read` reads it. Where `skill_read` is off, each entry
  still carries the skill's instructions in `body`.
