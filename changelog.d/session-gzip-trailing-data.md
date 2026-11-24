### Fixed
- **Session uploads no longer silently drop data after the first gzip member.**
  Within the upload size limits, trailing bytes (including a second member)
  cause `400 invalid_gzip` instead of storing a partial transcript.
