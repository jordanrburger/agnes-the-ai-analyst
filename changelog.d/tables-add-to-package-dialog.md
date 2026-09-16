### Changed
- **Adding tables to a data package from Tables is one question now.** Tick the
  rows, press "Add to a data package…", pick a package — or type a name that no
  package has and it is created with just those tables. The old modal re-listed
  every registered table to tick again, and "+ Create new package…" opened the
  full builder drawer over it (description, status, slug, access matrix, its own
  table picker) before anything was added; a new package's description, status
  and sharing are set afterwards on its own page. Membership comes from the one
  package list (`include_table_ids=true`), so tables already in the chosen
  package are skipped and said so, and `?assign_to=<pkg>` (a package's
  "0 tables — assign some →") now names the package in a strip and pre-chooses
  it instead of opening an empty dialog.

### Fixed
- **The Tables lens shows the package right after adding to it.** The PACKAGE
  and REACHES cells are server-rendered, so the client-side repaint after an
  assign kept saying "In no package" until a manual reload; a successful add
  now reloads with its confirmation carried over.
- **Creating a data package whose slug already exists answers `409 slug_exists` on Postgres too.** The endpoint only translated DuckDB's constraint exception; on Postgres the collision surfaced as a 500 and the dialog showed a generic creation failure instead of the collision sentence.
