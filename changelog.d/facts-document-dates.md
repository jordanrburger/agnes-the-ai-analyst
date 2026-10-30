### Fixed
- **SharePoint facts are dated again.** Every claim a facts pass writes now
  carries a `document_date`: the date in the document's path or filename
  (`202605_Project …`, `2026-05-14`, `20260514`), or else the day SharePoint
  last modified the file. Crawls record that modified time for every file,
  unchanged ones included, and `agnes admin sharepoint extract <id> --resync`
  backfills it for files ingested earlier without downloading them. Until now
  every claim had no date, so the "latest date wins" rule for conflicting
  attributes never applied. See `docs/sharepoint-extraction.md`.
