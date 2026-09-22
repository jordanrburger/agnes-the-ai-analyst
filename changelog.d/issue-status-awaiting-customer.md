### Added
- **A mirrored report can now say support is waiting on *you*.** The external
  support tracker can push a third status, `awaiting_customer`, and
  `/me/issues` badges it **Waiting for you** (**Waiting on reporter** in the
  admin queue) instead of the flat "Open" every unresolved report used to
  share. `agnes issue list`, `agnes admin issue list` and the issue MCP tools
  accept it as a filter, as does `GET /api/issues/mine?status=`.

### Changed
- **"Open" now means every report that is not resolved**, on both issue pages
  and as the CLI/MCP default (`--status active`). The list filters on exact
  equality, so leaving the default on the literal `open` would have hidden the
  new state on the one screen its reporter opens to find out whether anyone
  has answered. Ask for `--status open` explicitly to get only that status.
  A CLI pointed at an instance that predates this asks again as `open` rather
  than failing, which selects the same rows there.
