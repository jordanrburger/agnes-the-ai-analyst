### Fixed
- **Scanned PDFs whose text layer holds only page separators now go to scan OCR.** The
  near-empty check counted the `---` page separators as text, so a scan of five or more
  pages passed as "has text", stayed indexed with a few bytes and never reached OCR. The
  check now counts only real characters. Documents already indexed this way are picked up
  by a reingest (`agnes collections reingest`) or an extraction run with force reprocess.
