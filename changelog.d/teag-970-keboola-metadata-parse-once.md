### Fixed
- **A materialized Keboola sync no longer re-reads the table metadata file for
  every table.** Each table's Keboola client parsed
  `data/metadata/table_metadata.json` again, so an instance with over a
  thousand Keboola tables parsed that file once per table and kept a core busy
  for the whole pass. The parsed file is now kept per process, keyed on its
  path, modification time and size; each client still gets its own copy.
