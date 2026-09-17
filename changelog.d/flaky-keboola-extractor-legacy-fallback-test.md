### Internal
- **`test_partial_data_write_incomplete_parquet` no longer reaches the network.**
  The test patched only the extension scan; the failed table was then queued
  for the legacy Storage-API fallback, whose real client opened an HTTPS
  connection to the placeholder URL. On a runner where that TCP connect
  stalled, the test sat until pytest-timeout and dequeued an unrelated PR
  from the merge queue. The legacy path is now mocked and forced inline,
  matching the sibling failure-mode tests.
