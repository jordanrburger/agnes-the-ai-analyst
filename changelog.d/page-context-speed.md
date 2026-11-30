### Changed
- **An artifact page opens faster.** Its page context reuses each permission and
  group lookup within one request, counts open comments without loading the
  threads, reads only the artifact's own share grants instead of every
  artifact grant on the instance, and remembers an author's slide count per
  published version instead of downloading the document on every open.
