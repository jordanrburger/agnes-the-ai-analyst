### Fixed
- **`scripts/pbi_access_inventory.py` now names the warehouse tables behind parameterised Snowflake queries.**
  Navigation steps whose database or schema is a Power Query parameter (`Name = DatabaseName`) were
  skipped, so most Snowflake model tables came back without a schema or database. The parser now reads
  the parameter's value from the dataset, decodes M string escapes such as `#(lf)` before it reads a
  native query's `FROM`, and skips `/* … */` and `// …` comments. `Snowflake.Databases`'s second
  argument is reported as `warehouse`, not `database`. Each model table carries a `source_status`, and
  `summary.unresolved_tables` now counts only tables with a connector but no table name; DAX calculated
  tables and entered data are counted separately in `summary.tables_by_source_status`.
