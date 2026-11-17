### Fixed
- **`agnes pull` no longer slows down for everyone after a materialized BigQuery table is registered.**
  While some BigQuery tables read as each person, a materialized table with no record of the tables
  it was built from (every materialized table before its first successful run) is judged by the
  tables its query names. Agnes parsed that query again on every request that asked, including
  every sync manifest for every caller, so a handful of such tables with long queries added a
  fixed cost to each pull. The table names a query refers to are now remembered for as long as the
  query text stays the same.
