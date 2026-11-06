### Added
- **Fact extraction can read a long table in parts, so a long price list keeps
  its facts.** With the `extraction_facts_table_parts` switch on (off by
  default), a markdown table with more than `extraction.facts.table_part_rows`
  rows (default 50) or `extraction.facts.table_part_chars` characters of rows
  (default 10000) is cut into table parts, each with the document's opening text
  and the table's header row, and each table part is its own model call. The facts
  are merged under the one document, a node named in several parts once, and
  the document counts as done only when every part succeeded. Works on both
  the sync and the batch transport; the run report adds `docs_in_parts` and
  `document_parts`.
