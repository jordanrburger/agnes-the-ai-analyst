### Fixed
- **A table part that comes back empty is read again.** With the
  `extraction_facts_table_parts` switch on, a table part whose rows yield no
  fact used to pass unnoticed: in Test B, part 2 of 3 of a 110-row price list
  gave no products and lost 43 of its 46 price facts. Such a part is now read
  once more, at most once per part. If it is still empty, the run report counts
  it in `table_parts_empty` and the pass logs its document and part; it is not
  counted as a failed quote.
