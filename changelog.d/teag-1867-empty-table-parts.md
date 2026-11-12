### Fixed
- **A table part that comes back empty is read again.** With the
  `extraction_facts_table_parts` switch on, a table part whose rows yield no
  fact used to pass unnoticed: in Test B, part 2 of 3 of a 110-row price list
  gave no products and lost 43 of its 46 price facts. Such a part is now read
  once more, and if it is still empty it counts as a failed fact in the run's
  report and is logged with its document and part.
