### Fixed
- **A table made from an uploaded file shows up in `GET /api/v2/catalog`, the MCP `catalog` tool and `agnes catalog` as soon as the file is indexed.**
  Deleting the file or its collection, or re-ingesting the file, is also reflected at once; before, the catalog's
  row cache served the old registry rows for up to five minutes. The same holds for tables added by
  `POST /api/admin/discover-and-register` and for a hosted data app's deleted app-owned table.
