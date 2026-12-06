### Changed
- **A refused BigQuery path says when the table is one Data Package away.** While BigQuery passthrough is on, a
  statement that names a table by its path is refused when that table is not in your stack. The refusal now
  names the table and the Data Package you can add, with the `agnes stack add data_package` command, the same
  advice a query by the catalog name gives. A table you could not add is still never named.
