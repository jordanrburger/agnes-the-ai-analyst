### Added
- **Admins can keep SharePoint folders out of the fact graph and remove what
  they already contributed.** With the `facts_exclude_paths` switch on (off by
  default), `agnes admin sharepoint facts-config <id> --exclude-path '<glob>'`
  sets per-connection globs, matched case-insensitively against each
  document's whole path, whose documents every facts-extraction pass skips
  (`docs_skipped_excluded` in the pass report). They stay searchable as text.
  `agnes admin sharepoint facts-prune-excluded <id> [--dry-run]`
  (`POST /api/admin/sharepoint/connections/{id}/facts/prune-excluded`) deletes
  the claims those documents already produced, in resumable batches, then
  removes the nodes and edges left without evidence; collections another
  connection also routes into are left alone. Meant for folders such as
  diligence data rooms, whose third-party customer lists and contracts
  otherwise become clients, people and tools in the graph. See
  `docs/sharepoint-extraction.md`.
