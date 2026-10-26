### Fixed
- **A data package's Library detail lists an uploaded CSV or Excel table by its name, not by its id.**
  `agnes library show data_package <id>` now lists each table by the name the catalog and the package pages show,
  with its id when the two differ and its sync state, instead of only counting the tables. `GET /api/library/data_package/{id}`
  (and so `agnes library show --json` and the `library_show` MCP tool), `GET /api/data-packages/{slug}` and
  `GET /api/admin/data-packages/{pkg_id}` return that name as each table's `display_name` and sort by it.
