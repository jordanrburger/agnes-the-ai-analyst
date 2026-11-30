### Changed
- **A per-reader report also opens with your last numbers of its catalog queries at once.**
  The behaviour certified queries with MCP inputs got now covers queries over
  Agnes data packages: your own last good numbers show straight away, a
  refresh runs behind them when they are due, and the status bar says
  **Numbers as of** when they are older than one refresh period or from an
  earlier day. They are kept for `artifacts.limits.viewer_result_retention_s`
  (72 hours by default) except for numbers from a table with a row policy for
  you or from a report that asks the warehouse with your own account, which
  keep two refresh periods as before. Every open re-checks your access, and
  with the setting at 0 nothing changes except that numbers from an earlier
  day are not kept and are computed again when the report opens.
