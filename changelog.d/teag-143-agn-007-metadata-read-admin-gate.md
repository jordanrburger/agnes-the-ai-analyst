### Fixed
- `GET /api/admin/metadata/{table_id}` now requires an admin, like the `POST` routes beside
  it. Previously any signed-in user could read the per-column metadata of any registered
  table, including tables outside their stack. A non-admin now gets `403 Admin access
  required`. Analysts keep reading column descriptions through `GET /api/v2/schema/{table}`,
  which checks table access, and `agnes schema <table>`.
- `GET /api/v2/schema/{table}` now keeps the admin-written column descriptions for a
  non-admin reading a table with an access policy. The policy-filtered column list used to
  return every visible column with an empty description; a column the policy hides stays
  out of the response together with its description.
- Saving column metadata through `POST /api/admin/metadata/{table_id}` now refreshes that
  table's cached schema on every replica, so `GET /api/v2/schema/{table}` shows the new
  descriptions at once instead of up to an hour later.
