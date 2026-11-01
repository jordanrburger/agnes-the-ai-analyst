### Added

- Artifacts: collection breadcrumbs in an optional header, a compact card overview, and HTML Pages with their own reader links, version history and Markdown representation for agents.

### Fixed

- HTML Pages retain their format when HTML editing is disabled; collection Pages use the collection's navigation preference independently of the document menu.

### Internal

- Postgres migration `0457_artifact_navigation_pages` adds collection navigation preferences and Page source metadata, and extends the collection layout constraint.
