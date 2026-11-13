### Fixed
- **The coverage check flags far fewer non-facts on real documents.** Behind the
  default-off `extraction_facts_coverage_manifest` switch, spreadsheet cell
  references such as `$AB$73` no longer count as amounts, and two capitalised
  words joined by a comma count as a person only when one of them is part of a
  kept name. Tables made mostly of numbers and empty cells are recorded as data
  exports and their rows are not flagged; empty rows are never flagged; and a
  row that names one kept fact beside only short marks counts as kept.
