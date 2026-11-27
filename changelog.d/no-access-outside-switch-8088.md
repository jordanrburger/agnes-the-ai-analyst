### Fixed
- **A table you have no access to is reported as restricted whether or not access requests are on.** A query or sample on such a table now carries a restricted marker (no package, no Request access card), so the chat no longer draws a "0" and the agent no longer answers "0 rows". The `package_access_requests` switch still gates only the package lock, the Request access surfaces and the partial-access marker.
- **Agent guidance points to `agnes schema --json` for a table's `quality`.**
