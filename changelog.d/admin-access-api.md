### Added
- **Grant and revoke several resources in one request.** `POST /api/admin/grants:batch`
  takes a list of creates and deletes and applies all of them or none: a refused
  batch writes nothing and lists each refused item with its index and error code.
  Each applied item writes the same audit row as the single-grant routes, plus one
  `resource_grant.batch_applied` row. CLI: `agnes admin grant batch FILE`.
- **The access overview names each group for display.** `GET /api/admin/access-overview`
  returns `display_name` per group, with a Google-synced group's prefix and domain
  stripped on the server.
- **Start a read-only view-as session from JSON.** `POST /api/admin/view-as` does
  what the `/admin/view-as` form does (same checks, cookie and `view_as.start` audit
  row) and returns the page to open, for the React admin pages.
