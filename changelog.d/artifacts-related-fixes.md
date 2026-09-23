### Fixed
- **Query timeout on internal tables.** A statement over the internal
  `agnes_*` tables now honours the query deadline like any other catalog
  statement, and is interrupted with the same error, instead of running
  unbounded — for every caller of the shared `/api/query` execution path that
  sets a deadline.
- **Query timeouts:** a query deadline that expires just as its query
  finishes can no longer interrupt a different query that starts next on the
  same shared connection.
- **Detail pages in Dark mode.** On an instance using the default paper
  theme, a user who switched to Dark saw the side panel's section icons blown
  up to the full column width on every resource detail page (data packages,
  tables, plugins, and the rest). They now stay icon-sized in every theme.
