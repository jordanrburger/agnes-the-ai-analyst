### Fixed
- **Data packages list an uploaded CSV or Excel table by its name, not by its id.** The package builder's table
  picker and table list, the admin package page and the analyst package page now show the same name the catalog
  shows (`quarterly_sales` instead of `collection_col_…_quarterly_sales_ab12cd34`). The builder and the admin
  package page keep the id under the name. `GET /api/admin/registry`, `GET /api/admin/data-packages/{pkg_id}/overview`
  and `GET /api/data-packages/{slug}/detail` return it as `display_name`.
