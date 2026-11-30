### Changed
- **A per-reader report shows its numbers right after a refresh.** When a
  reader refreshes a report whose data runs as each reader, the refresh answer
  now carries every result exactly as the report would read it one by one, so
  the page no longer fetches each number again. A result too large for one
  answer, or one the reader may not see, is still read on its own.
