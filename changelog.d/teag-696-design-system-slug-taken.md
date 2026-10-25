### Fixed
- **Creating or forking a design system onto a slug that is already taken
  answers `409 slug_taken` with "slug '<slug>' is already in use"** instead of
  the raw database error, which carried the SQL statement, the constraint name
  and the bound values. Same for `agnes design-system create`, `agnes
  design-system fork` and the MCP tools `design_system_create` and
  `design_system_fork`; any other database failure is now a plain 500.
