### Fixed
- **The catalog no longer says a collection table is already local when it is not.** A table made from a spreadsheet
  or CSV in a collection is downloaded by `agnes pull` only when a data package in your stack holds it, but
  `agnes catalog --json` and the MCP catalog told agents to query every such table locally. For the others,
  `fetch_via` now says server-side only and `server_only` is `true`.

### Changed
- **`agnes stack list` shows the collections you added to your Stack**, as type `collection`; `--type collection`
  lists only them. `agnes stack collections add` now says that adding downloads nothing, and
  `agnes stack add|remove collection` points to `agnes stack collections add|remove`.
