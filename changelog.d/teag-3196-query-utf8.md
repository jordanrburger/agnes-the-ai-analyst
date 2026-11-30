### Fixed
- `agnes query` identifies the first invalid byte in non-UTF-8 SQL arguments and
  tells you to use UTF-8 instead of reporting an internal CLI error.
