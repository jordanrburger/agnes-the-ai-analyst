### Changed
- **The catalog shows a table's quality mark.** `agnes catalog`, the MCP `catalog` tool and `GET /api/v2/catalog` carry a compact `quality` (the table's mark, the package score, grade and measurement time) for tables of packages whose report you can read, so the assistant finds the report from the catalog; the full report stays in `describe`.
- **A table you cannot query no longer shows its size.** The catalog table page and `GET /api/catalog/tables/{id}` leave out the row count and size and show that access is documentation only.
- **With access requests off, a restricted table no longer claims there is no package to request access through.** The answer simply omits the package list and tells the assistant not to send you to admin pages.
