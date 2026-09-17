### Changed

- **Add data source wizard: nothing is copied or shared until you say so.** The
  step-2 Keboola table picker now registers rows as **live** (`remote`) by
  default — queries go straight to Keboola Storage and nothing syncs to the
  server; `materialized` and `local` stay one click away on every row. Step 3
  opens with **no package**: the registered tables wait in a holding tray until
  you make one, and a package **cannot be created without a name** (the "New
  package" placeholder is gone, and the create button says which package still
  needs one). Previously, connecting a project and clicking through put every
  selected table on the server and bundled all of them into a single package
  called "New package". The browse-and-register panel on an existing
  connection's card is unchanged and still defaults to `materialized`.
