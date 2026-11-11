### Added
- **A SharePoint connection can start fact extraction from a date.** With the
  `facts_extract_since` switch on, `agnes admin sharepoint facts-config
  <connection_id> --extract-since 2026-11-10` makes fact extraction read only
  documents last changed in SharePoint on or after that date. Older documents
  are not read, do not count as pending, and are reported as
  `docs_skipped_before_since`. So turning extraction on for new documents no
  longer starts on the whole backlog, oldest first. `--clear-extract-since`
  makes the older documents pending again. A trial run on named documents
  still reads them. Off by default.
