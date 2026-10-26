### Fixed
- **A very large SQL statement or a one-million-row answer holds up other requests for less
  time.** The server now asks a busy thread to give up the interpreter lock after 1 ms instead of
  5 ms, so `/api/health` and other short requests get their turn sooner while one heavy request
  runs Python code. On a test machine a 259 KB statement delayed them by up to about 0.3 s before
  and about 0.1 s now. Time a request spends inside a single native call (for example DuckDB
  releasing a large result) is not shortened.
