### Added
- **A read-only report sizes the scan-OCR bill before the switch is flipped.**
  `scripts/scan_ocr_backlog_report.py` reads an instance through the admin
  API or a read-only database connection and reports the two numbers a spend
  approval needs: the `convert_empty` backlog `retry-empty` would replay once
  (per connection, with size buckets as a proxy for pages) and the daily
  run-rate of new empty-text documents, each priced from the same table
  `/admin/usage` bills with, as a triage floor and a full-transcription
  ceiling. See `docs/sharepoint-extraction.md` → *Sizing the bill before
  switching scan OCR on*.
