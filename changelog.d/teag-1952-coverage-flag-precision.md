### Fixed
- **The coverage check flags far fewer non-facts on real documents.** Behind the
  default-off `extraction_facts_coverage_manifest` switch, spreadsheet cell
  references such as `$AB$73` no longer count as amounts, and two capitalised
  words joined by a comma count as a person only when one of them is part of a
  kept name. A table made mostly of numbers and empty cells is recorded as a data
  export and gets no table-row flags (amounts and ids in it are still checked);
  empty rows are never flagged; and a row that names one kept fact beside only
  short marks counts as kept when that fact holds every amount in the row.
