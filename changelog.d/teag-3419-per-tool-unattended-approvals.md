### Fixed
- **A per-tool unattended approval now covers a connected tool on the Docker
  engine.** Runs name such a tool `<connection>_<tool>`, and only the
  `<connection>.<tool>` form matched, so a run stopped on the first tool
  approved with `tool:<id>`. The same names now also get the read-only skip,
  pass the schedule tool check, and **Allow tool** on a stopped run in the
  Inbox and on its run card saves the tool's approval instead of opening a
  chat request.
