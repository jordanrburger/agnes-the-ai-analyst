### Fixed
- **A slug that is already taken no longer returns the raw database error.**
  Creating or forking a design system onto a taken slug answers
  `409 slug_taken` with `slug '…' is already in use` instead of the database
  exception text, which carried the SQL statement, the constraint name and the
  bound values. This covers `agnes design-system create`, `fork` and
  `register` and the MCP tools `design_system_create` and `design_system_fork`;
  any other database failure there is now a plain 500. Approving an authoring
  suggestion (`POST /api/admin/authoring-suggestions/{sid}/approve`) whose
  data package or corporate memory domain slug is already taken answers
  `409 create_failed` with the hint `already_exists`, and any other database
  failure of that approve answers the hint `database_error`, instead of the
  same raw text. A data-package suggestion without a name or slug is refused
  with `400 invalid_payload` (as a corporate memory one already was), and its
  name and slug are stored trimmed.
