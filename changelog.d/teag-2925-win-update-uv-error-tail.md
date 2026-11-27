### Fixed
- **A failed Windows self-update now says why it failed.** The deferred update
  logged only the first 300 characters of uv's output, which are its progress
  lines, so the error itself was cut off and the recorded reason said only
  `rc=<n>`. `deferred-update.log` now keeps the end of uv's output without the
  progress lines, and the recorded reason, shown by `agnes version` and the
  repeated-failure warning, carries a short form of the error. A new CLI that
  fails its smoke test likewise reports the end of its error output.
