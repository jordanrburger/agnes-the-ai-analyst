### Fixed
- **A table made from an uploaded file names its collection, not the collection's internal id.**
  The description of a newly uploaded table now reads
  `Uploaded file sales in collection Q3 contracts` instead of
  `... in collection col_1e0d32cc951f8020`, with line breaks and other control
  characters in the collection's name shown as spaces. Renaming the collection
  updates the generated descriptions of its uploaded tables; a description an
  admin has edited is left as it is. Tables uploaded before this release keep
  their description until the file is uploaded again or the collection is renamed.
