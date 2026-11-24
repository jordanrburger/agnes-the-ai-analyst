### Fixed
- **Session uploads no longer silently drop data after the first gzip member.**
  Upload a single gzip member with no trailing bytes; otherwise the API returns
  `400 invalid_gzip` and does not store the transcript.
