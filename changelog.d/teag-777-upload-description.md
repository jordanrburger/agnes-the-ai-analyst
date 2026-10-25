### Fixed
- **A table made from an uploaded file names its collection, not the collection's internal id.**
  The description of a newly uploaded CSV, TSV, Parquet or Excel table now reads
  `Uploaded file sales in collection Q3 contracts` instead of
  `... in collection col_1e0d32cc951f8020`, and renaming the collection updates
  the descriptions of its uploaded tables. Tables uploaded before this release keep
  their description until the file is uploaded again or the collection is renamed.
