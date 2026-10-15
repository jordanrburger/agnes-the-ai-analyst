### Added
- **Company decision log (behind the `company_decisions` switch, Postgres only).** People with
  decision rights on a memory domain (the new `decision_domain` grant, or admins) record binding
  company decisions with who decided and when, and supersede, retire or reaffirm them. A decision
  recorded in someone else's name stays pending, and binds nothing, until that person confirms it.
  Reach it with `/api/decisions`, `agnes decision …`, and the read-only MCP tools
  `decisions_list` / `decision_get`, which return only binding decisions.
