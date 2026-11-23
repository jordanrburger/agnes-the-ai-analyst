### Fixed
- **Scanned PDFs whose text layer holds only page separators now go to scan OCR.** The
  near-empty check counted the `---` page separators as text, so a scan of five or more
  pages passed as "has text", stayed indexed with a few bytes and never reached OCR. The
  check now counts only real characters, and a scan whose OCR returns no text on any page
  is recorded as empty instead of being indexed as separators. Documents already indexed
  this way are re-converted by an extraction run with force reprocess; a collection reingest
  only re-reads the stored Markdown and does not.
