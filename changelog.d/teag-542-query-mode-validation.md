### Fixed
- **Registering or editing a table refuses an unknown query mode.**
  `POST /api/admin/register-table` and `PUT /api/admin/registry/{table_id}`
  (`agnes admin register-table`, `agnes admin update-table --query-mode`,
  `admin_register_table`) stored any `query_mode` value, so a typo such as
  `bogus` showed up in the catalog as the table's mode. They now answer 422
  naming the allowed values `local`, `remote` and `materialized`.
