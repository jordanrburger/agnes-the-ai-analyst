### Added
- **Fact extraction can read a table row as a statement.** With the
  `extraction_facts_table_relationships` switch on (off by default, *Relationships
  from table rows* in Instance settings), a row that names both ends of an ontology
  relationship, such as a product and its material or a deal and its client, yields
  that relationship for every row, quoting the row as its evidence, and every
  cell naming an entity yields that entity. Before, the model kept the row's
  entities and dropped the relationship as mere co-occurrence, and sometimes
  skipped a whole table.
  The rule is driven by the ontology's relationship types, never by column names.
  `run_eval sample-extraction --table-relationships` samples it against a pinned build.
