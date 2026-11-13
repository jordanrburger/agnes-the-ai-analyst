### Added
- **Extraction records what each document said that it didn't keep.** With the
  `extraction_facts_coverage_manifest` switch on, every extracted document gets
  a coverage manifest: table rows no kept fact ties, and amounts, ids and
  person names no kept fact holds. It stores positions and counts only, never
  the document's text, costs no model call, and is readable only by someone
  who can read the document. The run report counts documents flagged, rows
  untied and flags by kind, and the extraction page shows them next to the
  facts count. On a 5,000-document test company it points at 97.8% of the
  missing facts the test questions need, flagging about 1% of the text.
