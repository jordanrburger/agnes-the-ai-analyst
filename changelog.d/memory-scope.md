### Changed
- **Memory items and proposals carry a Memory Scope.** The field `audience` is renamed `scope`
  (`all` or `group:<group id>` today); `audience` is still accepted and returned, with the same value,
  for one more release. A scope that does not parse, names an unknown group, or names a person or an
  agent is refused with `invalid_scope` (it was `invalid_audience`). Existing `group:<name>` values are
  rewritten to group ids, so an item approved for a group keeps reaching its members after the group
  is renamed.
