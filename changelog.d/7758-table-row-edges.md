### Added
- **Fact extraction can turn table rows into relationships more reliably, and ask again about a table it
  barely read.** Two switches, both off by default. `extraction_facts_table_row_edges` revises the
  table row rule: a relationship type that records something negative or not adopted is used only when
  the text says so, and a row whose entity types have exactly one other fitting relationship type
  states it. `extraction_facts_table_reask` asks once more about a table part, or a short table, whose
  reply ties under half the rows that can state a fact. It is capped per document and per pass, and the
  run report counts `table_parts_reasked` and `table_reasks_capped`.
