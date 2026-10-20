### Internal
- **The `suite-cost` CI check charges an edited test file only what the edit
  added.** Its partial-clone checkout could not fetch the base version of a
  test file, the read failed silently, and every edited existing file was
  charged its whole recorded cost as if it were new. The job now checks out
  every blob, still without persisting credentials, and
  `scripts/ci/suite_cpu_ratchet.py` fails with the path and ref when a blob
  that exists at a ref cannot be read instead of treating it as absent.
