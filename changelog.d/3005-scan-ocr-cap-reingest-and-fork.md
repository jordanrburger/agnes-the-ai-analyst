### Fixed
- **A re-ingest of a scanned PDF at the daily scan OCR spend cap keeps the text indexed before.** The file stays searchable and says that the pause happened; before, its chunks were removed and it needed another re-ingest after the day changed.
- **A forked document converter opens its own Postgres connections.** It no longer inherits the parent process's connection pool, which the converter reads when it checks the scan OCR spend cap and records model usage.
