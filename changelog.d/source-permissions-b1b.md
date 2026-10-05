### Changed
- **BigQuery dataset metadata tables `__TABLES__` and `__TABLES_SUMMARY__`
  are refused like `INFORMATION_SCHEMA`.** While any BigQuery table reads as
  passthrough, a hybrid `register_bq` sub-query or a materialized table's SQL
  that names one, or that BigQuery reports reading one, is refused
  `passthrough_path_unsupported`: they list passthrough tables' names, sizes
  and row counts.
- **A service-identity BigQuery statement larger than 256 KiB is refused**
  `passthrough_path_unsupported` ("too large to verify") while any table reads
  as passthrough, before Agnes parses it or sends it to BigQuery.

### Fixed
- **Checking a long chain of common table expressions no longer takes
  seconds.** The service-statement check resolved each table name against
  every enclosing `WITH` clause again, so a 4,000-CTE statement took about
  7 s before any refusal or dry run; it now takes well under a second.
