### Fixed
- **A very large SQL statement or a one-million-row answer no longer holds up other requests for
  long.** The server hands the interpreter lock between threads every 1 ms instead of every 5 ms,
  so `/api/health` and other short requests get their turn while one heavy request is busy. A
  259 KB statement used to delay them by up to about 0.3 s; now about 0.1 s.
