### Fixed
- When `agnes query` would send a non-UTF-8 SQL argument to the server, it
  reports the first invalid byte and tells you to use UTF-8 instead of reporting
  an internal CLI error.
