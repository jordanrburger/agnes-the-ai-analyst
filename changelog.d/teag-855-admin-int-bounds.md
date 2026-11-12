### Fixed
- **Admin settings now refuse values that would break a later sync.** Registering or editing a table refuses a
  negative incremental window, a maximum history outside 1 to 36500 days and an initial-load chunk below one day,
  and registering or editing an MCP tool refuses a negative rate limit, the same rule `agnes admin mcp tool register`
  already applied. Values stored earlier are kept; edit the table if one of them makes its sync fail. The API
  reference now lists the 400 answer of the artifact live-data settings and the range of their refresh interval.
