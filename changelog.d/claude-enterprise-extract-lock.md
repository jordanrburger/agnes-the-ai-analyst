### Fixed
- **Claude Enterprise usage and engagement tables refresh again while analysts are querying.**
  The connector wrote its view straight into the live `extract.duckdb`, so the
  write failed whenever a server process had the file open for reading, the whole
  data refresh failed and every retry rebuilt all views. It now edits a copy and
  swaps it in, like the other extract writers.
