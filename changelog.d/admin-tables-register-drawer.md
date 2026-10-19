### Added
- The new `/admin/tables` page can register tables from a side panel: pick a
  Keboola connection, tick tables in its bucket tree, add an optional folder and
  description, and register them all in one step. The page is still staged; the
  current page keeps its own register form.

### Internal
- `GET /api/admin/discover-tables`, `POST /api/admin/register-table` and
  `GET /api/admin/source-connections/{id}/tables` now declare typed response
  models, so the OpenAPI schema and the generated web client describe them.
