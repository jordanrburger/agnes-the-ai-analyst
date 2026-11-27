### Changed
- **BREAKING** **MCP `skills` is a searchable index that reaches every skill.** It
  used to return every skill's full instructions in one result and dropped
  most skills on a large marketplace without naming them. It now returns
  each skill's name, plugin, marketplace, label and description, with
  `query` to find skills by keyword, `plugin_name` and `marketplace_id`
  filters, and `next_cursor` paging, so an agent finds any skill in one call
  and reads it with `skill_read`. Where `skill_read` is off, each entry still
  carries the skill's instructions in `body`.
