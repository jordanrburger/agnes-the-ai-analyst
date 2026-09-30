### Changed
- Rebuilt `/admin/mcp-tools/{id}/grants` as a React page (composed from the
  shared index-page patterns), fixing a bug where the page's checkbox state
  always showed "nothing granted" because it called a grants endpoint that
  never existed. Group access, filtering and revoke-confirmation are
  unchanged.
